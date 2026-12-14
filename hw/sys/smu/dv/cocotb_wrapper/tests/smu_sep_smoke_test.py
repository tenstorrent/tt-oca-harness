# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Real SEP RTL boot-readiness smoke under the OSS SMU wrapper."""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import Timer
from env.smu_boot_scoreboard import SmuSepBootScoreboard
from seq_lib.smu_sep_smoke_seq import SmuSepSmokeSeq, verdict_words
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_sep_smoke_test(smu_base_test):
    """Require real SEP reset, boot-ROM fetch, ICCM execution, DCCM stores, and the
    firmware's own PASS verdict in DCCM."""

    #: Stamped by the boot scoreboard's verdict, which run_scenario finalizes
    #: so the base test's evidence gate can read them.
    required_evidence = ("SEP_BOOT_ROM_OK", "SEP_ICCM_OK", "SEP_DCCM_WRITE_OK", "CHK-NONVAC")

    async def bring_up(self) -> None:
        # The TB loads the TCM images at time zero, before cocotb starts the clocks. 1 ns
        # later the SEP has not been released (bring_up Step 3), so the verdict words hold
        # only what the loaded image gives them. The capture runs beside bring_up so the
        # reset timeline does not move.
        self.verdict_before_release = None
        cocotb.start_soon(self._capture_verdict_before_release())
        await super().bring_up()

    async def _capture_verdict_before_release(self) -> None:
        await Timer(1, "ns")
        self.verdict_before_release = verdict_words(cocotb.top)

    def build_phase(self) -> None:
        super().build_phase()
        self.scoreboard = SmuSepBootScoreboard("sep_boot_scoreboard", self)

    async def run_scenario(self) -> None:
        await SmuSepSmokeSeq(self, self.scoreboard).run()
        self.scoreboard.finalize()
