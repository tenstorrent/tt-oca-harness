# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""One OpenOCD process on one JTAG2AXI bridge: its access plan, command line and log.

The Tcl scripts in ``hw/sys/dtp/dv/openocd`` run the plan and report each result as a log
line. This module writes the parameters that they read and parses the log that they leave.
It imports neither cocotb nor a DTP module, so a host tool can use it without a simulator.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "OCD_SBA_POLLS",
    "OPENOCD_DIR",
    "OPENOCD_RELEASE",
    "OPENOCD_SCRIPTS",
    "OcdAccess",
    "OcdBlock",
    "OcdBridge",
    "OcdLog",
    "openocd_command",
    "openocd_version",
    "parse_log",
    "require_openocd_release",
    "write_params",
]

OPENOCD_DIR = Path(__file__).resolve().parents[2] / "openocd"
OPENOCD_SCRIPTS = ("dtp_jtag2axi.cfg", "dtp_jtag2axi_sba.tcl", "dtp_jtag2axi_session.tcl")
# The release whose log messages the patterns below are validated with.
OPENOCD_RELEASE = "0.12.0"
# sbcs reads an OpenOCD access makes before the session fails. A bench that bounds the reads
# of each access itself needs a bound below this one.
OCD_SBA_POLLS = 64
# Wall-clock bound, in seconds, of each Debug Module poll OpenOCD times.
COMMAND_TIMEOUT_S = 600
VERSION_TIMEOUT_S = 30

MASK32 = 0xFFFF_FFFF

# The log lines of an examine that halts the always-unavailable hart (0.12.0) or reports
# it unavailable (later releases).
EXAMINE_FAILURE = re.compile(r"failed to halt during examine|\bunavailable\.")
# An error of the failed examine comes from the riscv target. At debug level each line names
# its source file.
EXAMINE_ERROR = re.compile(r"Error: \d+ \d+ riscv[\w-]*\.c:")
REPORT = re.compile(r"J2A_OCD (.*)$")
# The new Run-Test/Idle count after each busy status, as 0.12.0 and later releases log it.
BUSY_BACKOFF = re.compile(r"(?:dmi_busy_delay=|DM access delay is set to )(\d+)")
BUSY_CAPTURE = re.compile(r"@[0-9a-f]{2} -> b ")
PTAP_FOUND = re.compile(r"chiplet\.ptap\s+tap/device found: (0x[0-9a-f]+)")
PTAP_IR_CAPTURE = re.compile(r"chiplet\.ptap: IR capture (0x[0-9a-f]+)")
# A warning or an error of the functions that compare the scan chain with the setup. OpenOCD
# continues after a mismatch.
CHAIN_FAULT = re.compile(
    r"^(?:Warn |Error): \d+ \d+ core\.c:\d+ "
    r"jtag_(?:examine_chain\w*|validate_ircapture|init_inner)\("
)
ADAPTER_SPEED = re.compile(r"clock speed (\d+) kHz")


def _words(value: int) -> list[str]:
    """The high and the low 32 bits of ``value``, as the Tcl procedures take them."""
    return [f"0x{value >> 32:x}", f"0x{value & MASK32:x}"]


@dataclass(frozen=True)
class OcdAccess:
    """One planned System Bus Access. ``data`` is a write's data, or what a read returns."""

    read: bool
    addr: int
    size: int
    data: int

    def tcl(self) -> str:
        words = ["read" if self.read else "write", *_words(self.addr), str(self.size)]
        if not self.read:
            words += _words(self.data)
        return "{" + " ".join(words) + "}"


@dataclass(frozen=True)
class OcdBlock:
    """A block write of ``elements``, or a block read that is compared with them.

    Each element has ``1 << size`` bytes.
    """

    verify: bool
    addr: int
    size: int
    elements: tuple[int, ...]

    @property
    def end(self) -> int:
        return self.addr + (len(self.elements) << self.size)

    def tcl(self) -> str:
        words = ["verify" if self.verify else "load", *_words(self.addr), str(self.size)]
        for element in self.elements:
            words += _words(element)
        return "{" + " ".join(words) + "}"


@dataclass(frozen=True)
class OcdBridge:
    """How OpenOCD reaches one bridge: the primary TAP and the bridge's instruction pair."""

    idcode: int
    ir_length: int
    dtmcs_ir: int
    dmi_ir: int
    addr_width: int


@dataclass(frozen=True)
class OcdLog:
    """What one OpenOCD process wrote to its log.

    Two setup errors of the last TAP in the chain give no ``chain_faults``. With an IR length
    that is too long, the bits after the instruction register read 1, as OpenOCD expects after
    the last TAP, and only ``ptap_ir_capture`` shows the error. An expected IDCODE of 0 accepts
    every TAP.
    """

    reports: list[list[str]]
    ptap_idcode: int | None
    ptap_ir_capture: int | None
    chain_faults: list[str]
    examine_failure: bool
    busy_backoffs: list[int]
    busy_captures: int
    unexpected_errors: list[str]
    adapter_khz: int | None

    def report(self, kind: str) -> list[list[str]]:
        """The fields of each ``kind`` line, in log order."""
        return [fields[1:] for fields in self.reports if fields[0] == kind]

    def access_report(self) -> dict[int, list[str]]:
        """The fields of each access line by the access's index in the plan."""
        kinds = ("WRITE", "READ", "LOAD", "VERIFY")
        return {int(fields[1]): fields[2:] for fields in self.reports if fields[0] in kinds}

    @property
    def settled_delay(self) -> int:
        """The Run-Test/Idle count after the last busy status. OpenOCD starts at 0."""
        return self.busy_backoffs[-1] if self.busy_backoffs else 0


def write_params(path: Path, bridge: OcdBridge, plan: Sequence[OcdAccess | OcdBlock]) -> None:
    """Write the Tcl variables that the scripts read."""
    lines = [
        f"set J2A_IDCODE 0x{bridge.idcode:08x}",
        f"set J2A_IRLEN {bridge.ir_length}",
        f"set J2A_DTMCS_IR 0x{bridge.dtmcs_ir:02x}",
        f"set J2A_DMI_IR 0x{bridge.dmi_ir:02x}",
        f"set J2A_ADDR_WIDTH {bridge.addr_width}",
        f"set J2A_SBA_POLLS {OCD_SBA_POLLS}",
        f"set J2A_TIMEOUT_S {COMMAND_TIMEOUT_S}",
        "set J2A_PLAN {",
        *(f"    {access.tcl()}" for access in plan),
        "}",
    ]
    path.write_text("\n".join(lines) + "\n")


def openocd_command(openocd: str, configs: Sequence[Path], log_path: Path) -> list[str]:
    """The command that runs one session. ``configs`` select the adapter and set the plan."""
    command = [openocd, "-d3", "-l", str(log_path)]
    for config in (*configs, *(OPENOCD_DIR / script for script in OPENOCD_SCRIPTS)):
        command += ["-f", str(config)]
    return command


def openocd_version(openocd: str) -> str:
    """The first line of ``openocd --version``. The log file does not hold it."""
    result = subprocess.run(
        [openocd, "--version"],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=VERSION_TIMEOUT_S,
    )
    return result.stdout.splitlines()[0]


def require_openocd_release(version: str) -> None:
    """Raise an error unless ``version``, the line of ``openocd_version``, names the release.

    A development build has a suffix, such as ``0.12.0+dev``, and can log other messages.
    """
    if OPENOCD_RELEASE not in version.split():
        raise RuntimeError(
            f"OpenOCD reports version {version!r}, and the log checks need release "
            f"{OPENOCD_RELEASE}: install that release or select it"
        )


def _reports(lines: Sequence[str]) -> list[list[str]]:
    """The words of each line that the session script reported."""
    reports = []
    for line in lines:
        # At debug level the log also shows each echo command before its output.
        if "command - echo" in line:
            continue
        match = REPORT.search(line)
        if match:
            reports.append(match.group(1).split())
    return reports


def _first_hex(pattern: re.Pattern[str], text: str) -> int | None:
    """The hexadecimal number in the first match of ``pattern``, or ``None`` without a match."""
    match = pattern.search(text)
    return int(match.group(1), 16) if match else None


def _unexpected_errors(examine_lines: Sequence[str], session_lines: Sequence[str]) -> list[str]:
    errors = []
    for line in examine_lines:
        if "Error:" in line and not EXAMINE_ERROR.search(line):
            errors.append(line)
    errors += [line for line in session_lines if "Error:" in line]
    return errors


def parse_log(log_path: Path) -> OcdLog:
    """Parse the log of one session.

    Every error line is unexpected, except the errors of the riscv target up to the end of
    examine.
    """
    lines = log_path.read_text(errors="replace").splitlines()
    text = "\n".join(lines)
    examined_at = len(lines)
    for index, line in enumerate(lines):
        if "J2A_OCD EXAMINED" in line:
            examined_at = index
            break
    speeds = ADAPTER_SPEED.findall(text)
    return OcdLog(
        reports=_reports(lines),
        ptap_idcode=_first_hex(PTAP_FOUND, text),
        ptap_ir_capture=_first_hex(PTAP_IR_CAPTURE, text),
        chain_faults=[line for line in lines if CHAIN_FAULT.search(line)],
        examine_failure=bool(EXAMINE_FAILURE.search("\n".join(lines[:examined_at]))),
        busy_backoffs=[int(value) for value in BUSY_BACKOFF.findall(text)],
        busy_captures=len(BUSY_CAPTURE.findall(text)),
        unexpected_errors=_unexpected_errors(lines[:examined_at], lines[examined_at:]),
        adapter_khz=int(speeds[-1]) if speeds else None,
    )
