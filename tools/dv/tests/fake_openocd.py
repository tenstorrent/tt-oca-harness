#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A stand-in for OpenOCD on a JTAG2AXI bridge, for test_smu_jtag2axi_openocd.py.

    python3 fake_openocd.py -d3 -l LOG -f adapter.cfg -f params.tcl ...

It reads the plan from the parameter file, runs it on a memory model, and writes the log lines
that OpenOCD and the scripts in ``hw/sys/dtp/dv/openocd`` write. A ``# model {...}`` line of
the adapter configuration gives the state of the build and the fault to inject.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

VERSION = "Fake OpenOCD 1.0"

IR_CAPTURE = 0b01
DTMCS = 0x0000_7071
FABRIC_DMI_IR = 0x20
SBCS_VERSION = 1 << 29
SBCS_BUS_ERROR = 2 << 12
SBCS_BUSY_ERROR = 1 << 22
REFUSED_DATA = 0xBADC_AB1E
# The word that the SMC port of the eFuse JTAG policy admits in every state.
PUBLIC_IDENTITY = 0xC000_7810
SETUP_ERROR = "Error: 40 9 core.c:1431 jtag_validate_ircapture(): IR capture error at bit 6"
EXAMINE_ERROR = (
    "Error: 90 12 riscv-013.c:1725 examine(): Fatal: Hart 0 failed to halt during examine()"
)
LATE_ERROR = "Error: 95 13 riscv-013.c:700 dmi_op(): Failed DMI read"


class Bridge:
    """The memory behind one bridge and the errors it answers with."""

    def __init__(self, model: dict[str, Any], dmi_ir: int) -> None:
        self.model = model
        self.is_fabric = dmi_ir == FABRIC_DMI_IR
        self.memory: dict[int, int] = {}

    def is_refused(self, addr: int) -> bool:
        if self.is_fabric:
            return bool(self.model.get("fabric_disabled"))
        return bool(self.model.get("otp_restricted")) and addr != PUBLIC_IDENTITY

    def write(self, addr: int, size: int, data: int) -> None:
        for offset, byte in enumerate(data.to_bytes(1 << size, "little")):
            self.memory[addr + offset] = byte

    def read(self, addr: int, size: int) -> int:
        data = bytes(self.memory.get(addr + offset, 0) for offset in range(1 << size))
        value = int.from_bytes(data, "little")
        stuck_bit = self.model.get("stuck_data_bit")
        return value if stuck_bit is None else value | 1 << stuck_bit


def join(high: str, low: str) -> int:
    return int(high, 0) << 32 | int(low, 0)


def halves(value: int) -> str:
    return f"0x{value >> 32:x} 0x{value & 0xFFFF_FFFF:x}"


def block_elements(words: Sequence[str]) -> list[int]:
    return [join(words[index], words[index + 1]) for index in range(0, len(words), 2)]


def run_access(bridge: Bridge, access: Sequence[str]) -> str:
    """Run one access of the plan and return the fields that the session script reports."""
    kind, addr, size = access[0], join(access[1], access[2]), int(access[3])
    data = access[4:]
    is_refused = bridge.is_refused(addr)
    errors = SBCS_BUS_ERROR if is_refused else 0
    if bridge.model.get("busy_error"):
        errors |= SBCS_BUSY_ERROR
    sbcs = f"0x{SBCS_VERSION | errors:08x}"
    if kind == "write":
        if not is_refused:
            bridge.write(addr, size, join(data[0], data[1]))
        return f"{sbcs} 1"
    if kind == "read":
        value = REFUSED_DATA if is_refused else bridge.read(addr, size)
        return f"{sbcs} 1 {halves(value)}"
    elements = block_elements(data)
    if is_refused:
        return f"{sbcs} 0" if kind == "load" else f"{sbcs} 0 0x{addr & 0xFFFF_FFFF:x}"
    step = (1 << size) * bridge.model.get("increment_factor", 1)
    if kind == "load":
        for index, element in enumerate(elements):
            if index != bridge.model.get("drop_load_element"):
                bridge.write(addr + index * step, size, element)
        return f"{sbcs} {len(elements)}"
    matching = sum(
        bridge.read(addr + index * step, size) == element for index, element in enumerate(elements)
    )
    end = addr + len(elements) * step
    return f"{sbcs} {matching} 0x{end & 0xFFFF_FFFF:x}"


def tcl_number(text: str, name: str) -> int:
    match = re.search(rf"^set {name} (\S+)$", text, re.MULTILINE)
    if match is None:
        raise ValueError(f"the parameter file does not set {name}")
    return int(match.group(1), 0)


def session_log(model: dict[str, Any], params: str) -> list[str]:
    """The log of one session on the build that ``model`` describes."""
    speed = re.search(r"^adapter speed (\d+)$", params, re.MULTILINE)
    khz = speed.group(1) if speed else "100"
    lines = ["Debug: startup"]
    if model.get("ignores_speed"):
        lines.append("Info : This adapter doesn't support configurable speed")
    else:
        lines.append(f"Info : clock speed {khz} kHz")
    idcode = model.get("found_idcode", model["idcode"])
    lines.append(f"Info : JTAG tap: chiplet.ptap tap/device found: 0x{idcode:08x} (mfr: 0x0)")
    lines.append(f"Debug: chiplet.ptap: IR capture 0x{model.get('ir_capture', IR_CAPTURE):02x}")
    for delay in range(1, model.get("delay_by_khz", {}).get(khz, 4) + 1):
        lines.append(f"Debug: dtmcontrol_idle=7, dmi_busy_delay={delay}, ac_busy_delay=0")
    if model.get("setup_error"):
        lines.append(SETUP_ERROR)
    if not model.get("drop_examine_failure"):
        lines.append(EXAMINE_ERROR)
    lines.append(f"J2A_OCD EXAMINED {model.get('was_examined', 0)}")
    lines.append(f"J2A_OCD DTMCS 0x{model.get('dtmcs', DTMCS):08x}")
    # sbasize, and one sbaccess bit for each access size up to the data width.
    addr_width = tcl_number(params, "J2A_ADDR_WIDTH")
    bridge = Bridge(model, tcl_number(params, "J2A_DMI_IR"))
    access_sizes = 0b1111 if bridge.is_fabric else 0b0111
    geometry = SBCS_VERSION | addr_width << 5 | access_sizes
    lines.append(f"J2A_OCD SBCS 0x{model.get('sbcs_geometry', geometry):08x}")
    if model.get("late_error"):
        lines.append(LATE_ERROR)
    plan = params[params.index("set J2A_PLAN {") :]
    accesses = [match.split() for match in re.findall(r"^\s+\{(.*)\}$", plan, re.MULTILINE)]
    for index, access in enumerate(accesses):
        fields = run_access(bridge, access)
        lines.append(f"J2A_OCD {access[0].upper()} {index} {fields}")
        if int(fields.split()[0], 0) & SBCS_BUS_ERROR:
            remaining = SBCS_BUS_ERROR if model.get("sticky_error") else 0
            lines.append(f"J2A_OCD CLEARED {index} 0x{SBCS_VERSION | remaining:08x}")
    if not model.get("drop_done"):
        lines.append(f"J2A_OCD DONE {len(accesses)}")
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stand-in for OpenOCD on a JTAG2AXI bridge.")
    parser.add_argument("--version", action="store_true", help="print the version")
    parser.add_argument("-d", dest="debug_level", help="debug level, ignored")
    parser.add_argument("-l", dest="log", type=Path, help="log file")
    parser.add_argument("-f", dest="files", type=Path, action="append", help="configuration file")
    args = parser.parse_args(argv)
    if args.version:
        # OpenOCD prints its version on stderr.
        print(VERSION, file=sys.stderr)
        return 0
    adapter, params = (path.read_text() for path in args.files[:2])
    model = json.loads(adapter.partition("# model ")[2])
    args.log.write_text("\n".join(session_log(model, params)) + "\n")
    time.sleep(model.get("hang_s", 0))
    return int(model.get("exit_status", 0))


if __name__ == "__main__":
    raise SystemExit(main())
