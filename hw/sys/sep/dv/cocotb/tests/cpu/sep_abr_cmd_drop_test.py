# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The ML-DSA verify driver refuses a verify whose command never reached Adams Bridge.

``+sep_abr_cmd_drop`` holds the accelerator's decoded ML-DSA command at NONE, so
every command write is dropped while ZEROIZE and every register write still land:
what an instruction-skip glitch on the command store produces. The
abr_mldsa87_verify_test firmware then runs only its genuine case. The accelerator
never preloads ``MLDSA_VERIFY_RES`` with the inverted c~, so the driver must stop at
its preload check with ``ABR_DRV_ERR_STATE`` before it streams any word, and the
firmware must complete with FAIL. A PASS line would mean the driver trusted a verify
that never ran.

The refused line must carry ``status=-7 stage=6 written=0`` and ``verdict=inv``.
``status`` and ``stage`` name the preload failure, and ``written=0`` holds because
the preload check comes before any word streams
(hw/sys/sep/bootrom/prod/doc/abr-mldsa-driver.adoc failure table and sequence).
``verdict=inv`` is the inverted pass token: the document says a signature is valid
only when the verdict word equals the pass token, and ``ABR_DRV_OK`` alone is not
evidence. No document states ``early``, ``inv``, ``nz`` or ``done`` at an early
return, so they are logged only.

The case runs from the same image as sep_abr_mldsa87_verify_test, with its case
mask patched to the genuine case alone.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import cocotb
import pyuvm
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dtcm_param_patch import patch_param_block
from sep_base_test import sep_base_test
from sep_reg_meta import sym

_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_NAME = "abr_mldsa87_verify_test"
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", _FW_NAME)
_ITCM_HEX = os.path.join(_FW_DIR, f"{_FW_NAME}.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, f"{_FW_NAME}.dtcm.hex")

_CASE_PARAM_MAGIC = 0xAB2D5A87
_GENUINE_ONLY = 1 << 1

_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
_MAX_RUN_CYCLES = 10_000_000
_NO_BOOT_CYCLES = 80_000
_PROGRESS_EVERY = 500_000

# ABR_DRV_ERR_STATE (-7) at ABR_DRV_STAGE_PRELOAD (6) with no byte streamed, then the
# diagnostic fields, then the verdict word the driver returned.
_REFUSED_PREFIX = "case 1 genuine: FAIL status=-7 stage=6 written=0"
_REFUSED_LINE = re.compile(
    re.escape(_REFUSED_PREFIX) + r" early=(\S+) inv=(\S+) nz=(\S+) done=(\S+) verdict=(\S+)$",
    re.MULTILINE,
)
_ACCEPTED_LINE = "case 1 genuine: PASS"


@pyuvm.test()
class sep_abr_cmd_drop_test(sep_base_test):
    """A dropped ML-DSA command is refused at the preload check, never accepted."""

    build_env = False
    required_evidence = ("CHK-FW-CONSOLE", "CHK-ABR-REFUSED-VERDICT", "CHK-FW-DONE-FAIL")

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)

    async def run_scenario(self) -> None:
        # Without the plusarg the command lands, the genuine case passes, and the
        # run fails for a reason that says nothing about a dropped command.
        assert cocotb.plusargs.get("sep_abr_cmd_drop") is not None, (
            "+sep_abr_cmd_drop is not set: the command would land and this testcase "
            "would prove nothing about a command that never reached the accelerator"
        )
        dtcm_hex = os.path.join(os.getcwd(), f"{_FW_NAME}.genuine_only.dtcm.hex")
        patch_param_block(
            _DTCM_HEX, dtcm_hex, _CASE_PARAM_MAGIC, [_CASE_PARAM_MAGIC, _GENUINE_ONLY]
        )

        self.sb.expected_line = _REFUSED_PREFIX
        self.sb.expect_fw_pass = False
        await self.boot_firmware(
            self.sb,
            _ITCM_HEX,
            dtcm_hex,
            rst_vec=_ICCM_BASE >> 1,
            max_run_cycles=_MAX_RUN_CYCLES,
            no_boot_cycles=_NO_BOOT_CYCLES,
            progress_every=_PROGRESS_EVERY,
        )
        # boot_firmware grades only a PASS; this test expects a refusal, so it grades
        # the console itself.
        console = self.sb.console_text()
        assert _ACCEPTED_LINE not in console, (
            "CHK-FW-CONSOLE FAIL: the driver accepted a verify whose command was dropped"
        )
        refused = _REFUSED_LINE.search(console)
        assert refused, (
            f"CHK-FW-CONSOLE FAIL: firmware console has no line {_REFUSED_PREFIX!r} "
            "followed by the diagnostic and verdict fields"
        )
        self.logger.info(
            "CHK-FW-CONSOLE PASS: the dropped command was refused at the preload check "
            "(status=-7 stage=6 written=0)"
        )
        early, inv, nz, done, verdict = refused.groups()
        assert verdict == "inv", (
            f"CHK-ABR-REFUSED-VERDICT FAIL: verdict={verdict}, expected inv (the inverted "
            "pass token) on a refused verify"
        )
        self.logger.info(
            "CHK-ABR-REFUSED-VERDICT PASS: verdict=inv, the driver returned the inverted "
            "pass token with the refusal"
        )
        self.logger.info(
            "INFO-ABR-EARLY-DIAG: early=%s inv=%s nz=%s done=%s (not graded)",
            early,
            inv,
            nz,
            done,
        )
        # The scoreboard only forbids a PASS here; this test also requires the
        # firmware to report completion, so a hang after the case line fails.
        assert self.sb.fw_done, (
            "CHK-FW-DONE-FAIL FAIL: firmware never signaled completion after the refusal"
        )
        assert not self.sb.fw_pass, (
            "CHK-FW-DONE-FAIL FAIL: firmware signaled PASS on a dropped ML-DSA command"
        )
        self.logger.info(
            "CHK-FW-DONE-FAIL PASS: firmware completed with FAIL (fw_done=%d fw_pass=%d)",
            int(self.sb.fw_done),
            int(self.sb.fw_pass),
        )
