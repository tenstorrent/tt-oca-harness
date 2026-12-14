# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""REGION_SIZE is fixed at 16 MiB; the PLIC, CLINT and bus-error units answer DECERR inbound.

``memmap.adoc`` (SMC Address Space Layout, SMC Component Address Map) and
``interrupts.adoc`` (Interrupt Controller Address Map) place the PLIC at
``BASE + 0x400_0000``, the CLINT at ``BASE + 0x800_0000`` and the four
bus-error units at ``BASE + 0x801_0000 + N * 0x1000``. ``smc_base_config.rdl``
makes ``REGION_SIZE`` read-only at 16 MiB (``0x0100_0000``): it sizes both the
local and the global aperture, and an inbound access at or above
``BASE + REGION_SIZE`` answers DECERR.

The sequence reads ``REGION_SIZE`` and a local-window register at their
generated resets, writes 256 MiB to ``REGION_SIZE`` -- a size whose aperture
would contain the whole documented map up to ``BASE + 0x801_3FFF`` -- and
requires the register to read 16 MiB afterwards. With that write issued it
reads and writes the three windows from SEP_IN:

* PLIC: ``PRIORITY[1]``, ``CORE0_MEIP_ENABLE[0]`` and the PLIC word at the
  watchdog CMP's window offset are read and must answer DECERR; a write to
  ``PRIORITY[1]`` must answer DECERR.
* CLINT: ``MSIP_0`` and ``MTIMECMP_0`` are read and must answer DECERR; a
  write to ``MSIP_0`` must answer DECERR.
* BEU: the four ``ENABLE`` registers are read and must answer DECERR; a write
  to core 0's must answer DECERR.

A local-window register and ``REGION_SIZE`` are read at their generated resets
afterwards, so the local aperture is shown alive after the refused accesses.

Every probe is an address of the local-alias copy (``LOCAL_BASE`` + offset);
the global copy and the first word above the 16 MiB limit are not driven here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    LOCAL_BASE_RESET,
    REGION_SIZE_RESET,
    smc_addr,
    smc_indexed_addr,
)
from .smc_decode_probe_utils import AXI_RESP_DECERR, SmcDecodeProbeSeq

_SMC_REG_PY = Path(__file__).resolve().parents[3] / "regs" / "gen" / "py"
if str(_SMC_REG_PY) not in sys.path:
    sys.path.insert(0, str(_SMC_REG_PY))

from smc_reg import WDT_CMP_REG_DEFAULT  # noqa: E402

REGION_SIZE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
# 256 MiB is the smallest power of two whose aperture would reach the last
# address memmap.adoc lists (the top of the timer / bus-error region at
# BASE + 0x801_3FFF), so a write that landed would bring every probed word
# below into the aperture.
REGION_SIZE_256M = 0x1000_0000
LOCAL_BASE = LOCAL_BASE_RESET
SPEC_MAP_TOP_OFFSET = 0x0801_3FFF
assert REGION_SIZE_256M > SPEC_MAP_TOP_OFFSET
assert REGION_SIZE_RESET <= SPEC_MAP_TOP_OFFSET

WDT0_CMP = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_CMP_BASE_ADDR")
WDT_CMP_WINDOW_OFFSET = WDT0_CMP - LOCAL_BASE

PLIC_BASE = smc_addr("SMC_TOP_SMC_CLUSTER_PLIC_BASE_ADDR")
PLIC_PRIORITY_1 = smc_indexed_addr("SMC_TOP_SMC_CLUSTER_PLIC_PRIORITY_BASE_ADDR", 1)
PLIC_CORE0_ENABLE_0 = smc_indexed_addr("SMC_TOP_SMC_CLUSTER_PLIC_CORE0_MEIP_ENABLE_BASE_ADDR", 0)
# The PLIC word at the watchdog CMP's window offset: the address a local-alias
# fold of the low 24 bits would land on WDT0 CMP.
PLIC_WORD_AT_WDT_CMP_OFFSET = PLIC_BASE + WDT_CMP_WINDOW_OFFSET
# plic.h: PRIORITY.VALUE is 3 bits, so the pattern has to fit in it.
_PRIORITY_PATTERN = 0x5

CLINT_MSIP_0 = smc_indexed_addr("SMC_TOP_SMC_CLUSTER_CLINT_MSIP_BASE_ADDR", 0)
CLINT_MTIMECMP_0 = smc_indexed_addr("SMC_TOP_SMC_CLUSTER_CLINT_MTIMECMP_BASE_ADDR", 0)
# clint.h: MSIP.VALUE is 1 bit.
_MSIP_PATTERN = 0x1

BEU_ENABLE = tuple(
    smc_addr(f"SMC_TOP_SMC_CLUSTER_CORE{core}_BEU_ENABLE_BASE_ADDR") for core in range(4)
)
# bus_error_unit.h: ENABLE has six implemented bits below 0x100.
_BEU_PATTERN = 0x02

# (label, address, read length) of every word read above the aperture.
DECERR_READS: tuple[tuple[str, int, int], ...] = (
    ("PLIC_PRIORITY_1", PLIC_PRIORITY_1, 4),
    ("PLIC_CORE0_ENABLE_0", PLIC_CORE0_ENABLE_0, 4),
    ("PLIC_WORD_AT_WDT_CMP_OFFSET", PLIC_WORD_AT_WDT_CMP_OFFSET, 4),
    ("CLINT_MSIP_0", CLINT_MSIP_0, 4),
    ("CLINT_MTIMECMP_0", CLINT_MTIMECMP_0, 8),
    *((f"BEU{core}_ENABLE", addr, 4) for core, addr in enumerate(BEU_ENABLE)),
)
# (label, address, data) of every write issued above the aperture.
REFUSED_WRITES: tuple[tuple[str, int, int], ...] = (
    ("PLIC_PRIORITY_1", PLIC_PRIORITY_1, _PRIORITY_PATTERN),
    ("CLINT_MSIP_0", CLINT_MSIP_0, _MSIP_PATTERN),
    ("BEU0_ENABLE", BEU_ENABLE[0], _BEU_PATTERN),
)
for _label, _addr, _len in DECERR_READS:
    assert _addr >= LOCAL_BASE + REGION_SIZE_RESET, (_label, hex(_addr))
    assert _addr < LOCAL_BASE + REGION_SIZE_256M, (_label, hex(_addr))

# 2 reset reads, the REGION_SIZE write and its readback, 9 reads and 3 writes
# above the aperture, 2 closing reads.
EXPECTED_ACCESSES = 4 + len(DECERR_READS) + len(REFUSED_WRITES) + 2
# REGION_SIZE three times and WDT0 CMP twice, each against its generated reset.
EXPECTED_VALUE_CHECKS = 5


class smc_region_size_plic_clint_beu_decode_test_seq(SmcDecodeProbeSeq):
    """REGION_SIZE ignores a 256 MiB write; PLIC / CLINT / BEU answer DECERR inbound."""

    def __init__(self, name: str = "smc_region_size_plic_clint_beu_decode_test_seq") -> None:
        super().__init__(name)
        self.value_checks_measured = 0
        self.region_size_write_resp: int | None = None
        self.region_size_after_write: int | None = None
        self.decerr_reads: dict[str, int] = {}
        self.refused_writes: dict[str, int] = {}

    async def _reset_region_size(self) -> None:
        """REGION_SIZE reads its generated reset; the local window answers below it."""
        await self.read_reset("REGION_SIZE_AT_RESET", REGION_SIZE, REGION_SIZE_RESET, length=8)
        await self.read_reset("WDT0_CMP_LOCAL", WDT0_CMP, WDT_CMP_REG_DEFAULT)
        self.close_cell(
            "region-size-reset-16mib",
            f"REGION_SIZE read its generated reset {REGION_SIZE_RESET:#x} and WDT0 CMP inside "
            f"that aperture read its generated reset 0x{WDT_CMP_REG_DEFAULT:x}",
        )

    async def _write_region_size(self) -> None:
        """A 256 MiB write leaves REGION_SIZE at 16 MiB; its response is recorded."""
        item = SmcSysAxiItem("wr_REGION_SIZE_256M")
        item.op = SmcSysAxiOp.WRITE
        item.addr = REGION_SIZE
        item.length = 8
        item.wdata = REGION_SIZE_256M
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, "the REGION_SIZE write returned no response code"
        self.region_size_write_resp = item.resp_code
        self.region_size_after_write = await self.read_reset(
            "REGION_SIZE_AFTER_WRITE", REGION_SIZE, REGION_SIZE_RESET, length=8
        )
        assert self.region_size_after_write == REGION_SIZE_RESET, (
            f"REGION_SIZE reads 0x{self.region_size_after_write:x} after the write of "
            f"{REGION_SIZE_256M:#x}; the register is read-only at {REGION_SIZE_RESET:#x}"
        )
        self.close_cell(
            "region-size-write-ignored",
            f"a write of {REGION_SIZE_256M:#x} (write_resp={self.region_size_write_resp}, "
            f"recorded) left REGION_SIZE reading {self.region_size_after_write:#x}",
        )

    async def _above_aperture(self) -> None:
        for label, addr, length in DECERR_READS:
            self.decerr_reads[label] = await self.read_decerr(label, addr, length=length)
        for label, addr, data in REFUSED_WRITES:
            resp = await self.write_expect_error(f"{label}_WRITE", addr, data)
            assert resp == AXI_RESP_DECERR, (
                f"{label} write @ 0x{addr:08x} above the aperture answered resp={resp}, "
                f"expected DECERR"
            )
            self.refused_writes[label] = resp

        def _reads(prefix: str) -> str:
            return ", ".join(
                f"{label} @0x{addr:08x}"
                for label, addr, _len in DECERR_READS
                if label.startswith(prefix)
            )

        self.close_cell(
            "plic-inbound-decerr",
            f"reads of {_reads('PLIC')} answered DECERR and the PRIORITY[1] write was refused "
            f"(resp={self.refused_writes['PLIC_PRIORITY_1']})",
        )
        self.close_cell(
            "clint-inbound-decerr",
            f"reads of {_reads('CLINT')} answered DECERR and the MSIP_0 write was refused "
            f"(resp={self.refused_writes['CLINT_MSIP_0']})",
        )
        for core, addr in enumerate(BEU_ENABLE):
            self.close_cell(
                f"beu{core}-inbound-decerr",
                f"the read of core {core} BEU ENABLE @0x{addr:08x} answered DECERR",
            )
        self.close_cell(
            "beu-write-refused",
            f"the write to core 0 BEU ENABLE @0x{BEU_ENABLE[0]:08x} was refused "
            f"(resp={self.refused_writes['BEU0_ENABLE']})",
        )

    async def _local_window_alive(self) -> None:
        await self.read_reset("WDT0_CMP_AFTER", WDT0_CMP, WDT_CMP_REG_DEFAULT)
        await self.read_reset("REGION_SIZE_AFTER", REGION_SIZE, REGION_SIZE_RESET, length=8)
        self.close_cell(
            "local-window-after",
            f"WDT0 CMP read its generated reset 0x{WDT_CMP_REG_DEFAULT:x} and REGION_SIZE read "
            f"{REGION_SIZE_RESET:#x} after the refused accesses",
        )

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        sb = self.env.scoreboard
        value_checks_before = sb.sys_axi_value_checks_seen
        self.env.axi_monitor.expected_decerr_addrs.update(
            {addr for _label, addr, _len in DECERR_READS}
            | {addr for _label, addr, _data in REFUSED_WRITES}
        )

        await self._reset_region_size()
        await self._write_region_size()
        await self._above_aperture()
        await self._local_window_alive()

        self.value_checks_measured = sb.sys_axi_value_checks_seen - value_checks_before
        assert self.value_checks_measured >= EXPECTED_VALUE_CHECKS, (
            f"scoreboard booked {self.value_checks_measured} exact-value compares, expected at "
            f"least {EXPECTED_VALUE_CHECKS}"
        )
        assert self.accesses == EXPECTED_ACCESSES, (
            f"{self.accesses} accesses issued, the scenario has {EXPECTED_ACCESSES}"
        )
        self.report_cells("CHK-REGION-SIZE-PLIC-CLINT-BEU")
        cocotb.log.info(
            "CHK-REGION-SIZE-PLIC-CLINT-BEU-DECODE: REGION_SIZE read 0x%x after a write of 0x%x "
            "(write_resp=%d, recorded); %d reads above the aperture answered DECERR and %d writes "
            "were refused; %d cells closed over %d accesses with %d scoreboard exact-value "
            "compares (floor %d)",
            self.region_size_after_write,
            REGION_SIZE_256M,
            self.region_size_write_resp,
            len(self.decerr_reads),
            len(self.refused_writes),
            len(self.cells),
            self.accesses,
            self.value_checks_measured,
            EXPECTED_VALUE_CHECKS,
        )
