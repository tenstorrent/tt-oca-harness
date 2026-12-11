# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Bus error unit access through the Debug Module while its core is held in reset.

Each core's BEU sits in that core's tile, so it is in the core's reset domain. While a
core is held in reset the cluster denies accesses to the core's tile with an error
response instead of letting them wait for a tile that cannot answer (cpu.adoc, Core
and Uncore Reset).

`REGION_SIZE` is read-only at 16 MiB, so the BEU window lies above the inbound
aperture and SEP_IN cannot reach it (memmap.adoc). The BEUs are accessed through the
Debug Module's system bus access, which enters the cluster through `fbus` and uses
its interconnect and reset conditions (cpu.adoc, Debug). Each core is held in reset
alone through `RESET_CTRL.coreN_reset_n_n0_scan`, and the hold is confirmed on the
cluster's core reset pins. A read and a write of that core's BEU `ENABLE` must each
end with `sbcs.sberror` 7, the code RISC-V External Debug Support 0.13.2 section 3.12.22
gives an access that failed for a reason other than a timeout, a bad address, alignment
or size (here the cluster's error response), and the next core's BEU `ENABLE` must still
read its reset value with `sberror` 0. Once
the core is released, its BEU `ENABLE` must read its reset value with `sberror` 0
again.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from .smc_addr_map import REGION_SIZE_RESET, cpu_ctrl_u32, smc_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_dm_sba_utils import OPEN_WAITS, SBBUSY_BOUND, SmcDmSba

RESET_CTRL = smc_addr("SMC_TOP_SMC_CPU_CTRL_RESET_CTRL_BASE_ADDR")
REGION_SIZE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
CORE_N = tuple(
    cpu_ctrl_u32(f"CPU_CTRL__RESET_CTRL__CORE{core}_RESET_N_N0_SCAN_bm") for core in range(4)
)
CORE_COUNT = 4
ALL_CORES = 0b1111
ENABLE_RESET = 0xE6
# RISC-V External Debug Support 0.13.2, 3.12.22 (sbcs.sberror): 7 is "other", the code of a
# system bus access the bus answered with an error.
SBERROR_OTHER = 7
# bus_error_unit.h: a defined ENABLE bit. The core reset clears the held core's own BEU, so a
# denied write that landed there cannot be seen after the release; a write misrouted to the next
# core's BEU shows in that BEU's read (0x02 against the reset 0xE6).
ENABLE_PATTERN = 0x02
_WORD = 8
_PIN_BOUND = 256
# 4 released reads, 4 x (denied read, denied write, other read, read after release).
SBA_ACCESSES = CORE_COUNT + CORE_COUNT * 4


def beu_enable(core: int) -> int:
    return smc_addr(f"SMC_TOP_SMC_CLUSTER_CORE{core}_BEU_ENABLE_BASE_ADDR")


class smc_beu_access_core_reset_test_seq(SmcCsrSeq):
    """Access each core's BEU through the Debug Module with that core held in reset."""

    def __init__(self, name: str = "smc_beu_access_core_reset_test_seq") -> None:
        super().__init__(name)
        self.completed: list[int] = []
        self.denied_errors: dict[str, int] = {}
        self._sba: SmcDmSba | None = None

    @staticmethod
    def _core_resets_n() -> int:
        value = cocotb.top.tb_cpu_core_resets_n.value
        assert value.is_resolvable, f"tb_cpu_core_resets_n is not resolvable: {value}"
        return int(value)

    async def _await_core_resets_n(self, want: int, when: str) -> None:
        for _ in range(_PIN_BOUND):
            if self._core_resets_n() == want:
                return
            await RisingEdge(cocotb.top.clk_smc_i)
        raise AssertionError(
            f"tb_cpu_core_resets_n read 0b{self._core_resets_n():04b}, not 0b{want:04b}, "
            f"within {_PIN_BOUND} cycles {when}"
        )

    async def _read_enable(self, name: str, core: int) -> None:
        assert self._sba is not None, "system bus path not open"
        got = await self._sba.read(name, beu_enable(core), _WORD)
        assert got == ENABLE_RESET, (
            f"{name}: BEU {core} ENABLE read 0x{got:x}, expected 0x{ENABLE_RESET:x}"
        )

    async def _denied(self, name: str, core: int, write: bool) -> int:
        assert self._sba is not None, "system bus path not open"
        if write:
            error = await self._sba.try_write(name, beu_enable(core), ENABLE_PATTERN, _WORD)
        else:
            _value, error = await self._sba.try_read(name, beu_enable(core), _WORD)
        assert error == SBERROR_OTHER, (
            f"{name}: BEU {core} ENABLE {'write' if write else 'read'} with core {core} held "
            f"in reset ended with sberror {error}, expected {SBERROR_OTHER} (the cluster denies "
            f"it with an error response): {self._sba.last}"
        )
        self.denied_errors[name] = error
        return error

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        ctrl = await self.csr_read("RESET_CTRL_IDLE", RESET_CTRL, length=8)
        all_core_n = CORE_N[0] | CORE_N[1] | CORE_N[2] | CORE_N[3]
        assert ctrl & all_core_n == all_core_n, (
            f"RESET_CTRL 0x{ctrl:x}: every core is expected released at idle"
        )
        await self._await_core_resets_n(ALL_CORES, "at idle")

        await self.csr_read("REGION_SIZE_FIXED", REGION_SIZE, expected=REGION_SIZE_RESET)
        self._sba = SmcDmSba(self, "smc_beu_access_core_reset_sba")
        await self._sba.open()
        # open() releases the Debug Module reset; every core stays released.
        ctrl = await self.csr_read("RESET_CTRL_DEBUG_OPEN", RESET_CTRL, length=8)
        assert ctrl & all_core_n == all_core_n, (
            f"RESET_CTRL 0x{ctrl:x} after the Debug Module release: every core is expected released"
        )
        await self._await_core_resets_n(ALL_CORES, "after the Debug Module release")

        for core in range(CORE_COUNT):
            await self._read_enable(f"BEU{core}_RELEASED", core)
        cocotb.log.info(
            "CHK-BEU-ACCESS-CORES-RELEASED: with every core released, BEU 0..%d ENABLE read "
            "0x%x with sberror 0",
            CORE_COUNT - 1,
            ENABLE_RESET,
        )

        for core in range(CORE_COUNT):
            other = (core + 1) % CORE_COUNT
            tag = f"CORE{core}"
            await self.csr_write(f"{tag}_HOLD", RESET_CTRL, ctrl & ~CORE_N[core], length=8)
            await self._await_core_resets_n(ALL_CORES & ~(1 << core), f"after holding core {core}")
            rd_error = await self._denied(f"{tag}_BEU_RD", core, write=False)
            wr_error = await self._denied(f"{tag}_BEU_WR", core, write=True)
            await self._read_enable(f"{tag}_OTHER_BEU{other}", other)
            cocotb.log.info(
                "CHK-BEU-ACCESS-CORE-RESET-%s: with core reset pins 0b%s, a read and a write of "
                "BEU %d ENABLE ended with sberror %d and %d (error response), and BEU %d ENABLE "
                "read 0x%x with sberror 0",
                tag,
                f"{self._core_resets_n():04b}",
                core,
                rd_error,
                wr_error,
                other,
                ENABLE_RESET,
            )
            await self.csr_write(f"{tag}_RELEASE", RESET_CTRL, ctrl, length=8)
            await self._await_core_resets_n(ALL_CORES, f"after releasing core {core}")
            await self._read_enable(f"{tag}_BEU_AFTER", core)
            cocotb.log.info(
                "CHK-BEU-ACCESS-CORE-RELEASED-%s: after core %d was released, BEU %d ENABLE "
                "read 0x%x with sberror 0",
                tag,
                core,
                core,
                ENABLE_RESET,
            )
            self.completed.append(core)

        await self.csr_read("REGION_SIZE_END", REGION_SIZE, expected=REGION_SIZE_RESET)
        await self.csr_read("RESET_CTRL_RESTORE_RB", RESET_CTRL, length=8, expected=ctrl)
        assert self._sba.accesses == SBA_ACCESSES, (
            f"{self._sba.accesses} system bus accesses issued, the scenario has {SBA_ACCESSES}"
        )
        cocotb.log.info(
            "INFO-WAIT: core reset pins bound %d cycles; system bus %d accesses, "
            "sbbusy bound %d sbcs reads, at most %d used; Debug Module open %s",
            _PIN_BOUND,
            self._sba.accesses,
            SBBUSY_BOUND,
            self._sba.max_polls,
            OPEN_WAITS,
        )
