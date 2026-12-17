# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smc_beu_register_phys_walk_test: PHYS_ADDR walking ones of BEUs 1 to 3.

Sources: hw/sys/smc/regs/blocks/bus_error_unit/bus_error_unit.rdl (PHYS_ADDR, 56 bits),
hw/sys/smc/doc/memmap.adoc (the bus-error units lie above the fixed 16 MiB local window),
hw/sys/smc/doc/cpu.adoc (Debug Module system bus access).

smc_beu_register_test walks PHYS_ADDR of BEU 0 only: every BEU access is a Debug Module system
bus access over JTAG, about 2.7 s of simulator wall time each, and the four walks together take
too long for one leaf. This leaf walks each of the 56 bits and all ones through PHYS_ADDR of
BEUs 1 to 3, every pattern read back exactly. After each BEU's sweep the complement of its
distinct value and then its distinct value are written back, and after each of the two the
PHYS_ADDR of the other three instances is compared with their last values, so a bit of the
sweep's writes that also landed in another instance fails at one of them.
"""

from __future__ import annotations

import cocotb
from cocotb.utils import get_sim_time

from .smc_addr_map import REGION_SIZE_RESET
from .smc_beu_register_test_seq import (
    BEU_COUNT,
    FULL_CROSS_CHECK_BEU,
    FUSE_SENSE_MAX_CYCLES,
    PHYS_ALL_ONES,
    PHYS_BITS,
    PHYS_DISTINCT,
    PHYS_PATTERNS,
    PHYS_SWEEP_ACCESSES,
    REGION_SIZE,
    _beu_addr,
    smc_beu_register_test_seq,
)
from .smc_dm_sba_utils import OPEN_WAITS, SBBUSY_BOUND, SmcDmSba

WALK_BEUS = tuple(n for n in range(BEU_COUNT) if n != FULL_CROSS_CHECK_BEU)
# Save reads 4, distinct writes and reads 8, one sweep per walked BEU, restores 8.
SBA_ACCESSES = BEU_COUNT + 2 * BEU_COUNT + len(WALK_BEUS) * PHYS_SWEEP_ACCESSES + 2 * BEU_COUNT
STEP_ORDER = ("S1", "S2", "S3", "S4", "S4R")
FENCE_TERMS = {
    "S1": "BRINGUP_DONE",
    "S2": "SYSTEM_BUS_PATH_OPEN",
    "S3": "DISTINCT_COMPARED",
    "S4": "PHYS_WALKS_COMPARED",
    "S4R": "REGISTERS_RESTORED",
}
CHK_ORDER = (
    ("CHK-BEUPHYS-DISTINCT", "S3"),
    ("CHK-BEUPHYS-WALK", "S4"),
    ("CHK-TIMEOUT-PATHS", "S4R"),
)


class smc_beu_register_phys_walk_test_seq(smc_beu_register_test_seq):
    """Walk PHYS_ADDR of BEUs 1 to 3 over the system bus and compare by readback."""

    def __init__(self, name: str = "smc_beu_register_phys_walk_test_seq") -> None:
        super().__init__(name)

    async def body(self) -> None:
        dut = cocotb.top
        axi_bound = self.cfg.axi_timeout_ns

        # S1
        await self.wait_fuse_sense_done(FUSE_SENSE_MAX_CYCLES)
        sense = int(dut.tb_fuse_sense_done.value)
        assert sense == 1, "tb_fuse_sense_done low after the wait returned"
        self._waits.append(
            (
                "fuse_sense_done",
                f"{FUSE_SENSE_MAX_CYCLES}cyc(enforced-by=seq_lib/smc_base_test_seq.py)",
                f"tb_fuse_sense_done={sense}",
            )
        )
        self._stamp("S1")

        # S2
        await self.csr_read("REGION_SIZE_FIXED", REGION_SIZE, expected=REGION_SIZE_RESET)
        self._sba = SmcDmSba(self, "smc_beu_register_phys_walk_sba")
        await self._sba.open()
        self._stamp("S2")

        # S3
        phys_saved = [
            await self._read(f"BEU{n}_PHYS_ADDR_SAVE", _beu_addr(n, "PHYS_ADDR"))
            for n in range(BEU_COUNT)
        ]
        distinct = [PHYS_DISTINCT | n for n in range(BEU_COUNT)]
        for n in range(BEU_COUNT):
            await self._write(f"BEU{n}_PHYS_DISTINCT", _beu_addr(n, "PHYS_ADDR"), distinct[n])
        for n in range(BEU_COUNT):
            await self._read_expect(
                f"BEU{n}_PHYS_DISTINCT_RB", _beu_addr(n, "PHYS_ADDR"), distinct[n]
            )
        self._stamp("S3")
        self._chk(
            "CHK-BEUPHYS-DISTINCT",
            f"PHYS_ADDR of each BEU read back its distinct value {[hex(d) for d in distinct]}; "
            f"the values before (no reset value, measured) {[hex(p) for p in phys_saved]}",
        )

        # S4
        expected = list(distinct)
        for n in WALK_BEUS:
            await self._phys_sweep(n, PHYS_PATTERNS, distinct, expected)
        self._stamp("S4")
        self._chk(
            "CHK-BEUPHYS-WALK",
            f"PHYS_ADDR of BEUs {list(WALK_BEUS)} read back all {PHYS_BITS} walking-one bits and "
            f"0x{PHYS_ALL_ONES:x} exactly; after each BEU's sweep the complement of its distinct "
            "value and its distinct value read back, and after each the other three instances "
            "read their last values",
        )

        # S4R
        for n in range(BEU_COUNT):
            await self._write(f"BEU{n}_PHYS_RESTORE", _beu_addr(n, "PHYS_ADDR"), phys_saved[n])
            await self._read_expect(
                f"BEU{n}_PHYS_RESTORE_RB", _beu_addr(n, "PHYS_ADDR"), phys_saved[n]
            )
        await self.csr_read("REGION_SIZE_END", REGION_SIZE, expected=REGION_SIZE_RESET)
        self._waits.append(("sep_in_access", f"{axi_bound}ns", f"{self.accesses} accesses"))
        self._waits.append(
            (
                "system_bus_access",
                f"{SBBUSY_BOUND}sbcs-reads",
                f"{self._sba.accesses} accesses, at most {self._sba.max_polls} reads; "
                f"last {self._last_access}",
            )
        )
        self._waits.append(("debug_module_bringup", OPEN_WAITS, "open returned"))
        assert self._sba.accesses == SBA_ACCESSES, (
            f"{self._sba.accesses} system bus accesses issued, the scenario has {SBA_ACCESSES}"
        )
        self._stamp("S4R")

        self.assert_all_reachable(self.accesses, "BEU")
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: %d bounded waits: %s",
            len(self._waits),
            " ".join(f"{n}={b} last={s}" for n, b, s in self._waits),
        )
        self._chk_order.append(("CHK-TIMEOUT-PATHS", len(self._stamps)))
        self.chk_seen.add("CHK-TIMEOUT-PATHS")
        self._walk_fence()

    def _walk_fence(self) -> None:
        steps = [s for s, _ in self._stamps]
        assert tuple(steps) == STEP_ORDER, f"step order {steps}"
        times = [t for _, t in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"stamps not increasing {times}"
        order = [c for c, _ in self._chk_order]
        assert order == [c for c, _ in CHK_ORDER], f"checker order {order}"
        for chk_id, n_stamps in self._chk_order:
            step = dict(CHK_ORDER)[chk_id]
            assert n_stamps == STEP_ORDER.index(step) + 1, f"{chk_id} printed before {step}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; checker lines %s; stamps %s at %d ps",
            " < ".join(FENCE_TERMS[s] for s in steps),
            ",".join(order),
            ",".join(f"{s}={t}ps" for s, t in self._stamps),
            int(get_sim_time("ps")),
        )
        self.chk_seen.add("CHK-NONVAC")
