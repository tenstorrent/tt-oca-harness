# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Unit tests for the OpenOCD runner of the SMU's JTAG2AXI bridges.

``fake_openocd.py`` takes the place of OpenOCD and of the build. It runs the plan on a memory
model and writes the log lines that the Tcl scripts write, so these tests need no OpenOCD and
no simulator. Each fault that it can inject must turn the check that targets it red.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[2]
FAKE_OPENOCD = TESTS_DIR / "fake_openocd.py"
RUNNER = REPO_ROOT / "hw/sys/smu/dv/tools/smu_jtag2axi_openocd.py"
# The indices of the SMC SCRATCH registers that the boot ROMs use.
BOOT_SCRATCH_H = REPO_ROOT / "hw/sys/sep/bootrom/prod/include/sep_smc_interface.h"

_SPEC = importlib.util.spec_from_file_location("smu_jtag2axi_openocd", RUNNER)
assert _SPEC is not None and _SPEC.loader is not None
runner = importlib.util.module_from_spec(_SPEC)
# dataclasses looks the module up by name while it runs.
sys.modules[_SPEC.name] = runner
_SPEC.loader.exec_module(runner)

IDCODE = 0x1234_5679


class RunnerTest(unittest.TestCase):
    """The runner's verdict, record and exit status for one build model."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.output_dir = self.directory / "out"

    def run_runner(self, *options: str, **model: Any) -> tuple[int, dict[str, Any]]:
        """Run the runner on a build ``model`` and return its exit status and record."""
        openocd = self.directory / "openocd"
        openocd.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_OPENOCD}" "$@"\n')
        openocd.chmod(0o755)
        adapter = self.directory / "adapter.cfg"
        adapter.write_text(f"# model {json.dumps({'idcode': IDCODE, **model})}\n")
        argv = [
            *("--adapter-config", str(adapter)),
            *("--openocd", str(openocd)),
            *("--output-dir", str(self.output_dir)),
            *("--idcode", hex(IDCODE)),
            *("--memory-base", "0xC0068000"),
            *options,
        ]
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            with contextlib.redirect_stderr(stdout):
                status = runner.main(argv)
        self.stdout = stdout.getvalue()
        results = self.output_dir / "results.json"
        return status, json.loads(results.read_text()) if results.exists() else {}

    def failed_checks(self, record: dict[str, Any]) -> set[str]:
        """The names of the failed checks. An access is named by its kind alone."""
        names = set()
        for session in record["sessions"]:
            for check in session["checks"]:
                if not check["passed"]:
                    first, _, rest = check["name"].partition(" ")
                    names.add(rest.split()[0] if first.isdigit() else check["name"])
        return names

    def test_open_build_passes_on_every_bridge(self) -> None:
        status, record = self.run_runner("--write-otp")
        self.assertEqual(status, 0, self.stdout)
        self.assertTrue(record["passed"])
        self.assertEqual(record["openocd_version"], "Fake OpenOCD 1.0")
        self.assertEqual(
            [session["bridge"] for session in record["sessions"]], list(runner.BRIDGES)
        )

    def test_plan_leaves_the_boot_registers(self) -> None:
        indices = re.findall(r"#define SMC_SCRATCH_\w+_IDX (\d+)", BOOT_SCRATCH_H.read_text())
        self.assertIn("15", indices)
        boot_registers = {
            runner.smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", int(index))
            for index in indices
        }
        _, record = self.run_runner("--bridge", "smc_axi")
        planned = {step["access"]["addr"] for step in record["sessions"][0]["steps"]}
        self.assertIn(runner.SMC_SCRATCH, planned)
        self.assertEqual(planned & boot_registers, set())

    def test_restricted_build_passes_when_expected(self) -> None:
        status, _ = self.run_runner(
            *("--fabric-disabled", "--otp-policy", "restricted", "--write-otp"),
            fabric_disabled=True,
            otp_restricted=True,
        )
        self.assertEqual(status, 0, self.stdout)

    def test_restricted_build_fails_when_expected_open(self) -> None:
        status, record = self.run_runner(fabric_disabled=True, otp_restricted=True)
        self.assertEqual(status, 1)
        self.assertEqual(self.failed_checks(record), {"write", "read", "load", "verify"})

    def test_open_build_fails_when_expected_restricted(self) -> None:
        status, record = self.run_runner(
            "--fabric-disabled", "--otp-policy", "restricted", "--write-otp"
        )
        self.assertEqual(status, 1)
        self.assertEqual(self.failed_checks(record), {"write", "read"})

    def test_each_fault_fails_its_check(self) -> None:
        faults = {
            "exit_status": ("session", 3),
            "drop_done": ("session", True),
            "late_error": ("session", True),
            "setup_error": ("session", True),
            "found_idcode": ("scan chain", 0x1),
            "ir_capture": ("scan chain", 0x41),
            "was_examined": ("examine", 1),
            "drop_examine_failure": ("examine", True),
            "dtmcs": ("dtmcs", 0x0000_5071),
            "sbcs_geometry": ("sbcs geometry", 0x2004_0404),
            "stuck_data_bit": ("read", 0),
            "busy_error": ("write", True),
            "increment_factor": ("verify", 2),
            "drop_load_element": ("verify", 3),
        }
        for fault, (check, value) in faults.items():
            with self.subTest(fault=fault):
                status, record = self.run_runner("--bridge", "smc_axi", **{fault: value})
                self.assertEqual(status, 1, self.stdout)
                self.assertIn(check, self.failed_checks(record))

    def test_setup_error_fails_the_chain_check(self) -> None:
        _, record = self.run_runner("--bridge", "smc_axi", setup_error=True)
        self.assertEqual(self.failed_checks(record), {"session", "scan chain"})

    def test_session_that_hangs_fails(self) -> None:
        status, record = self.run_runner(
            *("--bridge", "smc_otp", "--session-timeout-s", "1"), hang_s=30
        )
        self.assertEqual(status, 1)
        self.assertIn("session", self.failed_checks(record))

    def test_broken_run_leaves_no_earlier_record(self) -> None:
        self.run_runner("--bridge", "smc_otp")
        self.assertTrue((self.output_dir / "results.json").exists())
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_runner("--bridge", "smc_otp", "--openocd", str(shutil.which("false")))
        self.assertFalse((self.output_dir / "results.json").exists())

    def test_error_that_does_not_clear_fails(self) -> None:
        status, record = self.run_runner(
            *("--bridge", "smc_axi", "--fabric-disabled"),
            fabric_disabled=True,
            sticky_error=True,
        )
        self.assertEqual(status, 1)
        self.assertEqual(self.failed_checks(record), {"write", "read"})

    def test_expected_word_is_compared(self) -> None:
        address = hex(runner.SMC_PUBLIC_IDENTITY)
        for value, expected_status in (("0x0", 0), ("0x1", 1)):
            with self.subTest(value=value):
                status, _ = self.run_runner(
                    "--bridge", "smc_otp", "--expect", f"smc_otp:{address}={value}"
                )
                self.assertEqual(status, expected_status, self.stdout)

    def test_image_is_loaded_with_zero_padding(self) -> None:
        image = self.directory / "image.bin"
        image.write_bytes(bytes(range(1, 11)))
        status, record = self.run_runner("--bridge", "smc_axi", "--image", str(image))
        self.assertEqual(status, 0, self.stdout)
        blocks = [
            step["access"]["elements"]
            for step in record["sessions"][0]["steps"]
            if "elements" in step["access"]
        ]
        self.assertEqual(blocks, [[0x0807_0605_0403_0201, 0x0A09]] * 2)

    def test_tck_summary_gives_highest_rate_at_lowest_delay(self) -> None:
        status, record = self.run_runner(
            *("--bridge", "smc_otp", "--tck-khz", "1000", "4000", "20000"),
            delay_by_khz={"1000": 4, "4000": 4, "20000": 9},
        )
        self.assertEqual(status, 0, self.stdout)
        self.assertEqual(
            record["tck_summary"],
            {"smc_otp": {"lowest_settled_delay": 4, "highest_tck_khz_at_that_delay": 4000}},
        )

    def test_rate_sweep_needs_an_adapter_that_sets_tck(self) -> None:
        status, _ = self.run_runner(
            "--bridge", "smc_otp", "--tck-khz", "1000", "4000", ignores_speed=True
        )
        self.assertEqual(status, runner.EXIT_USAGE)
        self.assertIn("one time for each rate", self.stdout)

    def test_single_rate_is_recorded_as_stated(self) -> None:
        status, record = self.run_runner(
            "--bridge", "smc_otp", "--tck-khz", "1000", ignores_speed=True
        )
        self.assertEqual(status, 0, self.stdout)
        self.assertEqual(record["sessions"][0]["tck_khz"], 1000)
        self.assertFalse(record["sessions"][0]["is_tck_set_by_adapter"])

    def test_record_identifies_the_scripts(self) -> None:
        _, record = self.run_runner("--bridge", "smc_otp")
        for script, digest in record["script_sha256"].items():
            content = (REPO_ROOT / script).read_bytes()
            self.assertEqual(digest, hashlib.sha256(content).hexdigest())
        self.assertEqual(len(record["script_sha256"]), 3)

    def test_unusable_options_are_refused(self) -> None:
        empty_image = self.directory / "empty.bin"
        empty_image.write_bytes(b"")
        for options in (
            ("--memory-base", "0xC0068004"),
            ("--block-bytes", "0"),
            ("--image", str(self.directory / "missing.bin")),
            ("--image", str(empty_image)),
            ("--bridge", "smc_axi", "--expect", "sep_otp:0x10=0x99"),
            ("--fabric-disabled", "--expect", "smc_axi:0xC0068000=0x99"),
            ("--openocd", str(self.directory / "missing_openocd")),
        ):
            with self.subTest(options=options):
                status, _ = self.run_runner(*options)
                self.assertEqual(status, runner.EXIT_USAGE)


if __name__ == "__main__":
    unittest.main()
