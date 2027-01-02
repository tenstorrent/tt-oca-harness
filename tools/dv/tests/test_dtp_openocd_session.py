# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Unit tests for the release check, the log parser and the Tcl scripts of an OpenOCD session.

The scripts run in ``tclsh`` on stand-ins for the commands of OpenOCD, so these tests need no
OpenOCD and no simulator.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "hw/sys/dtp/dv/cocotb/env"))

from dtp_openocd_session import (  # noqa: E402
    OPENOCD_DIR,
    OPENOCD_RELEASE,
    OcdLog,
    parse_log,
    require_openocd_release,
)

SBCS_VERSION = 1 << 29
SBCS_BUS_ERROR = 2 << 12
SBCS_SBERROR_BITS = (1, 2, 4)
SBCS_BUSY_ERROR = 1 << 22
SBCS_BUSY = 1 << 21
TCLSH_TIMEOUT_S = 30

# sbcs starts with the value under test, and a 1 written to a bit of sbbusyerror or sberror
# clears that bit. The first access to sbdata0 after a read of sbcs reads 0x11, and any other
# one 0x0. Every other register reads 0x11.
RISCV_STAND_IN = """
set SBDATA0 0x0
proc riscv { command address args } {
    if { $address == 0x3c } {
        set value $::SBDATA0
        set ::SBDATA0 0x0
        return $value
    }
    if { $address != 0x38 } {
        return 0x11
    }
    if { $command eq "dmi_read" } {
        set ::SBDATA0 0x11
    } else {
        set cleared [expr { [lindex $args 0] & ((1 << 22) | (7 << 12)) }]
        set ::SBCS [format 0x%08x [expr { $::SBCS & ~$cleared }]]
    }
    return $::SBCS
}
"""
# The OpenOCD commands of the bridge setup. The port commands print their argument.
SETUP_STAND_INS = """
proc gdb_port { state } { puts "gdb_port $state" }
proc tcl_port { state } { puts "tcl_port $state" }
proc telnet_port { state } { puts "telnet_port $state" }
proc reset_config { option } { }
proc jtag { subcommand args } { }
proc target { subcommand args } { }
"""
# The other OpenOCD commands that the session script calls.
SESSION_STAND_INS = """
proc echo { text } { puts $text }
proc init { } { }
proc poll { state } { }
proc shutdown { } { }
proc irscan { tap instruction } { }
proc drscan { tap length value } { return 00007071 }
proc chiplet.bridge { subcommand } { return 0 }
"""
# Each access procedure with the fields that it gives after the sbcs value: for a clean
# access, and for an access that ends with an error.
ACCESSES = {
    "j2a_sba_write 0x0 0x1000 2 0x0 0x11": ("1", "1"),
    "j2a_sba_read 0x0 0x1000 2": ("1 0x0 0x11", "1 0x0 0x11"),
    "j2a_sba_load 0x0 0x1000 2 {0x0 0x11 0x0 0x11}": ("2", "0"),
    "j2a_sba_verify 0x0 0x1000 2 {0x0 0x11 0x0 0x11}": ("2 0x11", "0 0x11"),
    "j2a_sba_verify 0x0 0x1000 2 {0x0 0x12 0x0 0x11}": ("1 0x11", "0 0x11"),
}

# The scan chain lines of OpenOCD 0.12.0 on a TAP with IDCODE 0x9d7b1bcb and a 6-bit instruction
# register, without the decoded IDCODE fields.
CHAIN_IDCODE = 0x9D7B_1BCB
CHAIN_FOUND = (
    "Info : 75 6 core.c:1133 jtag_examine_chain_display(): "
    "JTAG tap: chiplet.ptap tap/device found: 0x9d7b1bcb"
)
CHAIN_IR_CAPTURE = "Debug: 80 7 core.c:1422 jtag_validate_ircapture(): chiplet.ptap: IR capture "
CHAIN_BYPASSED = (
    "Warn : 81 7 core.c:1577 jtag_init_inner(): Bypassing JTAG setup events due to errors"
)
WRONG_IDCODE_FAULTS = [
    "Warn : 76 6 core.c:1133 jtag_examine_chain_display(): "
    "JTAG tap: chiplet.ptap       UNEXPECTED: 0x9d7b1bcb",
    "Error: 77 6 core.c:1133 jtag_examine_chain_display(): "
    "JTAG tap: chiplet.ptap  expected 1 of 1: 0x9d7b0bcb",
    "Error: 78 6 core.c:1554 jtag_init_inner(): Trying to use configured scan chain anyway...",
]
SHORT_IR_FAULT = (
    "Error: 78 3 core.c:1432 jtag_validate_ircapture(): "
    "IR capture error at bit 5, saw 0x41 not 0x...3"
)
# Warnings that a session with a correct scan chain can have.
OTHER_WARNINGS = [
    "Warn : 60 2 core.c:1678 jtag_init(): 'srst_nogate' reset_config option is required",
    "Warn : 61 2 core.c:260 jtag_tap_by_string(): Specify TAP 'chiplet.ptap' by name, not number 0",
    "Warn : 56 2 adapter.c:142 adapter_init(): An adapter speed is not selected",
    "Warn : 95 4 target.c:802 target_examine(): target chiplet.bridge examination failed",
]


class OpenocdReleaseTest(unittest.TestCase):
    """Which version lines the release check accepts."""

    def test_release_is_accepted(self) -> None:
        require_openocd_release(f"Open On-Chip Debugger {OPENOCD_RELEASE}")
        require_openocd_release(f"Open On-Chip Debugger {OPENOCD_RELEASE} (2026-01-02-03:04)")

    def test_other_version_is_an_error_that_names_it(self) -> None:
        for version in ("0.11.0", "0.12.0+dev-00559-ge02f6c1b9", "0.12.01", "10.12.0"):
            line = f"Open On-Chip Debugger {version}"
            with self.subTest(version=version), self.assertRaises(RuntimeError) as caught:
                require_openocd_release(line)
            self.assertIn(line, str(caught.exception))


class ScanChainLogTest(unittest.TestCase):
    """What the parser reports for the scan chain of a correct setup and of wrong setups."""

    def parse(self, *lines: str) -> OcdLog:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "openocd.log"
            path.write_text("\n".join(lines) + "\n")
            return parse_log(path)

    def test_correct_setup_has_no_fault(self) -> None:
        log = self.parse(CHAIN_FOUND, CHAIN_IR_CAPTURE + "0x01", *OTHER_WARNINGS)
        self.assertEqual(log.ptap_idcode, CHAIN_IDCODE)
        self.assertEqual(log.ptap_ir_capture, 0x01)
        self.assertEqual(log.chain_faults, [])

    def test_wrong_idcode_is_a_fault(self) -> None:
        log = self.parse(
            CHAIN_FOUND, *WRONG_IDCODE_FAULTS, CHAIN_IR_CAPTURE + "0x01", CHAIN_BYPASSED
        )
        self.assertEqual(log.chain_faults, [*WRONG_IDCODE_FAULTS, CHAIN_BYPASSED])

    def test_short_ir_length_is_a_fault(self) -> None:
        log = self.parse(CHAIN_FOUND, CHAIN_IR_CAPTURE + "0x01", SHORT_IR_FAULT, CHAIN_BYPASSED)
        self.assertEqual(log.chain_faults, [SHORT_IR_FAULT, CHAIN_BYPASSED])

    def test_long_ir_length_shows_only_in_the_ir_capture(self) -> None:
        log = self.parse(CHAIN_FOUND, CHAIN_IR_CAPTURE + "0x41")
        self.assertEqual(log.ptap_ir_capture, 0x41)
        self.assertEqual(log.chain_faults, [])

    def test_chain_that_was_not_scanned_has_no_values(self) -> None:
        log = self.parse(*OTHER_WARNINGS)
        self.assertIsNone(log.ptap_idcode)
        self.assertIsNone(log.ptap_ir_capture)


def run_tcl(sbcs: int, *lines: str) -> subprocess.CompletedProcess[str]:
    """Run ``lines`` in ``tclsh`` after the access procedures, with ``sbcs`` in the register."""
    script = "\n".join(
        [
            f"set SBCS 0x{sbcs:08x}",
            "set J2A_ADDR_WIDTH 32",
            "set J2A_SBA_POLLS 4",
            RISCV_STAND_IN,
            f"source {{{OPENOCD_DIR / 'dtp_jtag2axi_sba.tcl'}}}",
            *lines,
        ]
    )
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "test.tcl"
        path.write_text(script + "\n")
        return subprocess.run(
            ["tclsh", str(path)],
            check=False,
            text=True,
            capture_output=True,
            timeout=TCLSH_TIMEOUT_S,
        )


@unittest.skipUnless(shutil.which("tclsh"), "needs tclsh")
class BridgeSetupTest(unittest.TestCase):
    """The setup lets two OpenOCD processes run on one host."""

    def test_server_ports_are_disabled(self) -> None:
        completed = run_tcl(
            SBCS_VERSION,
            SETUP_STAND_INS,
            "set J2A_IDCODE 0x1",
            "set J2A_IRLEN 6",
            "set J2A_DTMCS_IR 0x1f",
            "set J2A_DMI_IR 0x20",
            f"source {{{OPENOCD_DIR / 'dtp_jtag2axi.cfg'}}}",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            sorted(completed.stdout.splitlines()),
            ["gdb_port disabled", "tcl_port disabled", "telnet_port disabled"],
        )


@unittest.skipUnless(shutil.which("tclsh"), "needs tclsh")
class SbaProcedureTest(unittest.TestCase):
    """The result of each access procedure for the errors that sbcs can hold."""

    def run_access(self, access: str, sbcs: int) -> tuple[str, str]:
        """Return the error code of ``access``, ``NONE`` without an error, and its result."""
        completed = run_tcl(
            sbcs,
            "set error_code NONE",
            f"if {{ [catch {{ {access} }} result options] }} {{",
            "    set error_code [dict get $options -errorcode]",
            "}",
            "puts $error_code",
            "puts $result",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        error_code, result = completed.stdout.splitlines()
        return error_code, result

    def test_clean_access_returns_its_result(self) -> None:
        for access, (fields, _) in ACCESSES.items():
            with self.subTest(access=access):
                error_code, result = self.run_access(access, SBCS_VERSION)
                self.assertEqual(error_code, "NONE")
                self.assertEqual(result, f"0x{SBCS_VERSION:08x} {fields}")

    def test_failed_access_raises_an_error_with_its_result(self) -> None:
        errors = {bit << 12: f"sberror {bit}, sbbusyerror 0" for bit in SBCS_SBERROR_BITS}
        errors[SBCS_BUSY_ERROR] = "sberror 0, sbbusyerror 1"
        for access, (_, fields) in ACCESSES.items():
            for error, description in errors.items():
                with self.subTest(access=access, error=description):
                    sbcs = SBCS_VERSION | error
                    error_code, message = self.run_access(access, sbcs)
                    self.assertEqual(error_code, f"J2A_SBA 0x{sbcs:08x} {fields}")
                    self.assertIn(description, message)


@unittest.skipUnless(shutil.which("tclsh"), "needs tclsh")
class SessionScriptTest(unittest.TestCase):
    """What the session script does with an access that raises an error."""

    def run_session(self, sbcs: int) -> subprocess.CompletedProcess[str]:
        return run_tcl(
            sbcs,
            SESSION_STAND_INS,
            "set J2A_TIMEOUT_S 1",
            "set J2A_DTMCS_IR 0x1f",
            "set J2A_PLAN { {write 0x0 0x1000 2 0x0 0x11} {read 0x0 0x1000 2} }",
            f"source {{{OPENOCD_DIR / 'dtp_jtag2axi_session.tcl'}}}",
        )

    def test_access_error_is_reported_and_cleared(self) -> None:
        for error in (SBCS_BUS_ERROR, SBCS_BUSY_ERROR, SBCS_BUS_ERROR | SBCS_BUSY_ERROR):
            with self.subTest(error=f"0x{error:08x}"):
                sbcs = SBCS_VERSION | error
                completed = self.run_session(sbcs)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(
                    completed.stdout.splitlines()[-4:],
                    [
                        f"J2A_OCD WRITE 0 0x{sbcs:08x} 1",
                        f"J2A_OCD CLEARED 0 0x{SBCS_VERSION:08x}",
                        f"J2A_OCD READ 1 0x{SBCS_VERSION:08x} 1 0x0 0x11",
                        "J2A_OCD DONE 2",
                    ],
                )

    def test_other_error_stops_the_session_and_names_its_origin(self) -> None:
        completed = self.run_session(SBCS_VERSION | SBCS_BUSY)
        self.assertNotEqual(completed.returncode, 0)
        self.assertNotIn("DONE", completed.stdout)
        self.assertIn("sbbusy still 1 after 4 sbcs reads", completed.stderr)
        self.assertIn("j2a_sba_wait", completed.stderr)


if __name__ == "__main__":
    unittest.main()
