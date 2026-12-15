# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A WDT bark fires the NMI into the handler at SEP_NMI_VEC, and SEP_NMI_VEC locks sticky.

OCAH provenance: ``sep_nmi_sanity_test`` checks the NMI vector, lock and
watchdog-bark delivery.

The nmi_sanity firmware checks the NMI mechanism on bare ``sep``: trampoline alignment,
SEP_NMI_VEC reset default / writeback / sticky lock, and that a WDT bark fires the NMI into the
registered handler (hw/sys/sep/rtl/sep.sv connects ``nmi_int_i`` to ``intr_wdog_timer_bark``
and ``nmi_vec_i`` to the SEP_NMI_VEC output), with no testbench injection.
fw/startup/crt0.s emits PASS/FAIL magic from the error count, which the boot
scoreboard gates on; a wedged NMI path reports FAIL or stalls into the scoreboard timeout.

The firmware CHK-LOCK compares the read-back after the post-lock store with the
value before it, so a store that never reaches the register would also pass. The
host therefore grades the store on the PR-LSU-XBAR tap (``env/sep_fabric_tap.py``):

  CTRL-LOCK-WRITE : after the AW to SEP_NMI_VEC_LOCK, an AW to the SEP_NMI_VEC
                    word with its W beat on the low 32-bit lane (WSTRB 0x0F) and
                    a B response; else CTRL-MISSING and the leaf fails. The tap
                    carries no W data, so the stored value is not graded here.

No fuse data is read, so the testlist entry uses ``+skip_fuse_sense``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pyuvm
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_fabric_tap import SepFabricTap, write_pairs
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym

_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "nmi_sanity_test")
_ITCM_HEX = os.path.join(_FW_DIR, "nmi_sanity_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "nmi_sanity_test.dtcm.hex")

_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
# Boot + register checks + a few WDT bark ticks (~20 us sim); the run loop
# early-exits on fw_done so this is an upper bound.
_MAX_RUN_CYCLES = 2_000_000
_NO_BOOT_CYCLES = 80_000
_PROGRESS_EVERY = 5_000
_BANNER = "SEP NMI sanity test"
_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
_NMI_VEC = _CPU_CTRL.addr("SEP_NMI_VEC")
_NMI_VEC_LOCK = _CPU_CTRL.addr("SEP_NMI_VEC_LOCK")
# The LSU port is 64 bits wide: a 32-bit store to the low word of a doubleword
# carries WSTRB 0x0F.
_LOW_WORD_STRB = 0x0F


@pyuvm.test()
class sep_nmi_sanity_test(sep_base_test):
    """The NMI vector CSR and the WDT bark -> NMI path pass their firmware checks."""

    build_env = False
    # The firmware runs every graded check and reports the result as its
    # completion verdict, so that verdict is this leaf's own evidence.
    required_evidence = ("CHK-FW-MBX-PASS",)

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)

    async def run_scenario(self) -> None:
        self.sb.expected_line = _BANNER
        lsu_tap = SepFabricTap("PR-LSU-XBAR")

        async def _start_tap() -> None:
            # The CPU is released; the tap records every LSU access of the firmware.
            lsu_tap.start()

        await self.boot_firmware(
            self.sb,
            _ITCM_HEX,
            _DTCM_HEX,
            rst_vec=_ICCM_BASE >> 1,
            max_run_cycles=_MAX_RUN_CYCLES,
            no_boot_cycles=_NO_BOOT_CYCLES,
            progress_every=_PROGRESS_EVERY,
            after_bring_up_hook=_start_tap,
        )
        await lsu_tap.stop()
        self._grade_lock_write(lsu_tap)

    def _grade_lock_write(self, tap: SepFabricTap) -> None:
        """CTRL-LOCK-WRITE: the post-lock store to SEP_NMI_VEC reached the fabric."""
        pairs = write_pairs(tap)
        wbeats = tap.since(0, "w")
        if len(wbeats) != len(pairs) or any(aw.len != 0 for aw, _ in pairs):
            raise AssertionError(
                f"CTRL-MISSING LOCK-WRITE: {len(pairs)} AW and {len(wbeats)} W beats on "
                "PR-LSU-XBAR, or a burst AW; the W beat of a store cannot be matched to its AW"
            )
        lock_idx = [
            i
            for i, (aw, _) in enumerate(pairs)
            if aw.addr is not None and (aw.addr & ~7) == (_NMI_VEC_LOCK & ~7)
        ]
        if not lock_idx:
            raise AssertionError(
                f"CTRL-MISSING LOCK-WRITE: no AW to SEP_NMI_VEC_LOCK 0x{_NMI_VEC_LOCK:08x}"
            )
        after = [
            i
            for i in range(lock_idx[0] + 1, len(pairs))
            if pairs[i][0].addr is not None and (pairs[i][0].addr & ~7) == (_NMI_VEC & ~7)
        ]
        if not after:
            raise AssertionError(
                "CTRL-MISSING LOCK-WRITE: no AW to SEP_NMI_VEC "
                f"0x{_NMI_VEC:08x} after the lock write"
            )
        aw, b = pairs[after[0]]
        strb = wbeats[after[0]].strb
        if strb != _LOW_WORD_STRB or b is None or b.resp is None:
            raise AssertionError(
                f"CTRL-MISSING LOCK-WRITE: store to 0x{aw.addr:08x} after the lock has "
                f"wstrb={strb} b={'none' if b is None else b.resp}, expected wstrb=0x0f "
                "and a known B"
            )
        self.logger.info(
            "CTRL-LOCK-WRITE PASS: awaddr=0x%08x after lock awaddr=0x%08x wstrb=0x%02x "
            "bresp=0b%s (the store that CHK-LOCK grades as ignored)",
            aw.addr,
            pairs[lock_idx[0]][0].addr,
            strb,
            format(b.resp, "02b"),
        )
