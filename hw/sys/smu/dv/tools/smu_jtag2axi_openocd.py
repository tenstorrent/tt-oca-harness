#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Validate OpenOCD on the JTAG2AXI bridges of an SMU build, through any OpenOCD adapter.

    python3 hw/sys/smu/dv/tools/smu_jtag2axi_openocd.py \\
        --adapter-config adapter.cfg --idcode 0x00000001 \\
        --tck-khz 1000 5000 10000 --memory-base 0xC0068000 --output-dir out

One OpenOCD process runs for each bridge and each TCK rate, with the setup of the DTP
Programmer's Guide. Each process checks the scan chain, the failed examine, DTMCS and
``sbcs``, and then runs a seeded plan of System Bus Accesses:

* SMC fabric: a write and a read at each access size in memory and in one register, and a
  block that is loaded and read back. ``--fabric-disabled`` expects a bus error instead.
* SMC OTP and SEP OTP: reads of the shadow map, and with ``--write-otp`` writes.
  ``--otp-policy restricted`` expects a bus error where the life-cycle state refuses JTAG.

The run overwrites the memory from ``--memory-base`` (``MATRIX_BYTES`` and the block after
them) and CPU_CTRL SCRATCH[12]. ``results.json`` records the OpenOCD version, the
configuration files, the TCK rates, every check, and the Run-Test/Idle delay that OpenOCD's
busy recovery settled on. The exit status is 0 when every check passed, 1 when one failed,
and 2 for a usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import subprocess
import sys
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DV_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = DV_ROOT.parents[3]
for import_root in (DV_ROOT / "cocotb/seq_lib", REPO_ROOT / "hw/sys/dtp/dv/cocotb/env"):
    if str(import_root) not in sys.path:
        sys.path.insert(0, str(import_root))

from dtp_openocd_session import (  # noqa: E402
    OPENOCD_DIR,
    OPENOCD_SCRIPTS,
    OcdAccess,
    OcdBlock,
    OcdBridge,
    OcdLog,
    openocd_command,
    openocd_version,
    parse_log,
    write_params,
)
from dtp_types import (  # noqa: E402
    DTP_EXPECTED_DTMCS,
    DTP_IR_CAPTURE_PATTERN,
    DTP_IR_WIDTH,
    JTAG2AXI_TARGETS,
    unpack_dtmcs,
    unpack_sbcs,
)
from smu_addr_map import c_header_u32, smc_addr, smc_indexed_addr  # noqa: E402

SEP_ADDR_H = REPO_ROOT / "hw/sys/sep/regs/gen/c/sep_addr.h"

# The boot ROMs and the BL1s do not use SCRATCH[12], so a run keeps their status registers.
SMC_SCRATCH = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", 12)
SMC_PUBLIC_IDENTITY = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_JTAG_PUBLIC_IDENTITY_BASE_ADDR"
)
SMC_OTP_SPARE = smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", 1)
SEP_OTP_LC_STATE = c_header_u32(
    SEP_ADDR_H, "SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LC_STATE_BASE_ADDR"
)
SEP_OTP_SPARE = c_header_u32(SEP_ADDR_H, "SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SPARE0_BASE_ADDR")

FABRIC = "smc_axi"
SMC_OTP = "smc_otp"
SEP_OTP = "sep_otp"
BRIDGES = (FABRIC, SMC_OTP, SEP_OTP)

SIZE_4_BYTES = 2
SIZE_8_BYTES = 3
BEAT_BYTES = 8
# One beat for each access size.
MATRIX_BYTES = (SIZE_8_BYTES + 1) * BEAT_BYTES

# sbcs.sberror of an access that the subordinate answered with an error.
SBERROR_BUS = 2
# Read data of an access that the eFuse JTAG policy refuses.
OTP_REFUSED_DATA = 0xBADC_AB1E

RESULTS_NAME = "results.json"

EXIT_FAILED = 1
EXIT_USAGE = 2


class UsageError(Exception):
    """The options cannot give a valid run."""


@dataclass(frozen=True)
class Step:
    """One planned access and how it must end."""

    access: OcdAccess | OcdBlock
    is_refused: bool = False
    is_data_checked: bool = True


@dataclass(frozen=True)
class Check:
    """One comparison of what OpenOCD reported with what the build must give."""

    name: str
    observed: dict[str, Any]
    expected: dict[str, Any]

    @property
    def passed(self) -> bool:
        return self.observed == self.expected


@dataclass(frozen=True)
class SessionResult:
    """The verdict and the measurements of one OpenOCD process."""

    bridge: str
    tck_khz: int | None
    is_tck_set_by_adapter: bool
    settled_delay: int
    busy_backoffs: list[int]
    log_path: str
    checks: list[Check]
    steps: list[Step]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)


def write_step(addr: int, size: int, data: int, *, is_refused: bool = False) -> Step:
    return Step(OcdAccess(read=False, addr=addr, size=size, data=data), is_refused)


def read_step(addr: int, size: int, data: int | None, *, is_refused: bool = False) -> Step:
    """A read that must return ``data``, or any data when ``data`` is ``None``."""
    access = OcdAccess(read=True, addr=addr, size=size, data=data or 0)
    return Step(access, is_refused, is_data_checked=data is not None)


def size_mask(size: int) -> int:
    return (1 << (8 << size)) - 1


def lane_steps(rng: random.Random, addr: int, beat_size: int, size: int) -> Iterator[Step]:
    """Fill one beat, write the complement at ``size`` in a random lane, and read both back."""
    fill = rng.getrandbits(8 << beat_size)
    offset = rng.randrange(0, 1 << beat_size, 1 << size)
    lane_mask = size_mask(size) << (8 * offset)
    merged = fill ^ lane_mask
    value = (merged >> (8 * offset)) & size_mask(size)
    yield write_step(addr, beat_size, fill)
    yield write_step(addr + offset, size, value)
    yield read_step(addr, beat_size, merged)
    yield read_step(addr + offset, size, value)


def block_steps(addr: int, elements: tuple[int, ...]) -> Iterator[Step]:
    yield Step(OcdBlock(verify=False, addr=addr, size=SIZE_8_BYTES, elements=elements))
    yield Step(OcdBlock(verify=True, addr=addr, size=SIZE_8_BYTES, elements=elements))


def image_elements(image: bytes) -> tuple[int, ...]:
    """``image`` as little-endian 8-byte elements, with zeros after its last byte."""
    padded = image.ljust(-(-len(image) // BEAT_BYTES) * BEAT_BYTES, b"\0")
    return tuple(
        int.from_bytes(padded[start : start + BEAT_BYTES], "little")
        for start in range(0, len(padded), BEAT_BYTES)
    )


def fabric_plan(rng: random.Random, memory_base: int, image: bytes) -> list[Step]:
    steps: list[Step] = []
    for size in range(SIZE_8_BYTES + 1):
        steps += lane_steps(rng, memory_base + size * BEAT_BYTES, SIZE_8_BYTES, size)
    # SCRATCH holds 32 bits, so its largest access is 4 bytes.
    for size in range(SIZE_4_BYTES + 1):
        steps += lane_steps(rng, SMC_SCRATCH, SIZE_4_BYTES, size)
    steps += block_steps(memory_base + MATRIX_BYTES, image_elements(image))
    return steps


def disabled_fabric_plan(rng: random.Random) -> list[Step]:
    """A disabled bridge ends every access with a bus error."""
    return [
        write_step(SMC_SCRATCH, SIZE_4_BYTES, rng.getrandbits(32), is_refused=True),
        read_step(SMC_SCRATCH, SIZE_4_BYTES, None, is_refused=True),
    ]


def otp_plan(
    rng: random.Random, bridge: str, *, is_restricted: bool, can_write: bool
) -> list[Step]:
    spare = SMC_OTP_SPARE if bridge == SMC_OTP else SEP_OTP_SPARE
    pattern = rng.getrandbits(32)
    refused_data = OTP_REFUSED_DATA if is_restricted else None
    steps: list[Step] = []
    if bridge == SMC_OTP:
        # The policy admits this read in every life-cycle state.
        steps.append(read_step(SMC_PUBLIC_IDENTITY, SIZE_4_BYTES, None))
    else:
        steps.append(
            read_step(SEP_OTP_LC_STATE, SIZE_4_BYTES, refused_data, is_refused=is_restricted)
        )
    steps.append(read_step(spare, SIZE_4_BYTES, refused_data, is_refused=is_restricted))
    if can_write:
        steps.append(write_step(spare, SIZE_4_BYTES, pattern, is_refused=is_restricted))
        if not is_restricted:
            steps.append(read_step(spare, SIZE_4_BYTES, pattern))
    return steps


def plan_for(args: argparse.Namespace, bridge: str, rng: random.Random) -> list[Step]:
    if bridge == FABRIC and args.fabric_disabled:
        steps = disabled_fabric_plan(rng)
    elif bridge == FABRIC:
        image = args.image.read_bytes() if args.image else rng.randbytes(args.block_bytes)
        steps = fabric_plan(rng, args.memory_base, image)
    else:
        steps = otp_plan(
            rng,
            bridge,
            is_restricted=args.otp_policy == "restricted",
            can_write=args.write_otp,
        )
    steps += [
        read_step(addr, SIZE_4_BYTES, data) for name, addr, data in args.expect if name == bridge
    ]
    return steps


def step_check(index: int, step: Step, log: OcdLog) -> Check:
    """Compare the report of one access with its plan."""
    access = step.access
    if isinstance(access, OcdBlock):
        kind = "verify" if access.verify else "load"
    else:
        kind = "read" if access.read else "write"
    name = f"{index} {kind} 0x{access.addr:x} size {1 << access.size}"
    fields = log.access_report().get(index)
    if fields is None:
        return Check(name, {"reported": False}, {"reported": True})
    sbcs = unpack_sbcs(int(fields[0], 0))
    observed: dict[str, Any] = {"sberror": sbcs["sberror"], "sbbusyerror": sbcs["sbbusyerror"]}
    expected: dict[str, Any] = {
        "sberror": SBERROR_BUS if step.is_refused else 0,
        "sbbusyerror": 0,
    }
    if step.is_refused:
        cleared = {int(entry[0]): int(entry[1], 0) for entry in log.report("CLEARED")}
        observed["sberror_after_clear"] = (
            unpack_sbcs(cleared[index])["sberror"] if index in cleared else None
        )
        expected["sberror_after_clear"] = 0
    if isinstance(access, OcdBlock):
        observed["elements"] = int(fields[1])
        expected["elements"] = len(access.elements)
        if access.verify:
            observed["sbaddress0"] = int(fields[2], 0)
            expected["sbaddress0"] = access.end & 0xFFFF_FFFF
    elif access.read and step.is_data_checked:
        data = (int(fields[2], 0) << 32) | int(fields[3], 0)
        observed["data"] = f"0x{data & size_mask(access.size):x}"
        expected["data"] = f"0x{access.data:x}"
    return Check(name, observed, expected)


def session_checks(
    log: OcdLog, *, returncode: int | None, step_count: int, idcode: int
) -> list[Check]:
    """The process, the scan chain, and the failed examine."""
    done = log.report("DONE")
    examined = log.report("EXAMINED")
    return [
        Check(
            "session",
            {
                "returncode": returncode,
                "accesses": int(done[0][0]) if done else None,
                "unexpected_errors": log.unexpected_errors,
            },
            {"returncode": 0, "accesses": step_count, "unexpected_errors": []},
        ),
        Check(
            "scan chain",
            {
                "idcode": log.ptap_idcode,
                "ir_capture": log.ptap_ir_capture,
                "faults": log.chain_faults,
            },
            {"idcode": idcode, "ir_capture": DTP_IR_CAPTURE_PATTERN, "faults": []},
        ),
        Check(
            "examine",
            {
                "was_examined": examined[0][0] if examined else None,
                "failure_logged": log.examine_failure,
            },
            {"was_examined": "0", "failure_logged": True},
        ),
    ]


def geometry_checks(bridge: str, log: OcdLog) -> list[Check]:
    """The two registers that publish the geometry of the bridge."""
    target = JTAG2AXI_TARGETS[bridge]
    dtmcs = log.report("DTMCS")
    dtmcs_fields = unpack_dtmcs(int(dtmcs[0][0], 16)) if dtmcs else {}
    expected_dtmcs = unpack_dtmcs(DTP_EXPECTED_DTMCS)
    # dmistat reports the last operation, not the geometry.
    dtmcs_fields.pop("dmistat", None)
    expected_dtmcs.pop("dmistat")
    sbcs = log.report("SBCS")
    sbcs_fields = unpack_sbcs(int(sbcs[0][0], 0)) if sbcs else {}
    geometry = {"sbasize": target.addr_width}
    for size in range(SIZE_8_BYTES + 1):
        geometry[f"sbaccess{8 << size}"] = int(size <= target.data_size)
    observed_geometry = {name: sbcs_fields.get(name) for name in geometry}
    return [
        Check("dtmcs", dtmcs_fields, expected_dtmcs),
        Check("sbcs geometry", observed_geometry, geometry),
    ]


def run_openocd(command: list[str], out_path: Path, timeout_s: float) -> int | None:
    """Run OpenOCD and return its exit status, or ``None`` when the time bound stopped it."""
    with out_path.open("w") as out:
        try:
            result = subprocess.run(
                command, check=False, stdout=out, stderr=subprocess.STDOUT, timeout=timeout_s
            )
        except subprocess.TimeoutExpired:
            return None
    return result.returncode


def run_session(
    args: argparse.Namespace, bridge: str, tck_khz: int | None, rng: random.Random
) -> SessionResult:
    steps = plan_for(args, bridge, rng)
    target = JTAG2AXI_TARGETS[bridge]
    stem = f"{bridge}_{tck_khz}khz" if tck_khz else bridge
    params = args.output_dir / f"{stem}_params.tcl"
    write_params(
        params,
        OcdBridge(
            idcode=args.idcode,
            ir_length=args.ir_length,
            dtmcs_ir=int(target.dtmcs_instr),
            dmi_ir=int(target.dmi_instr),
            addr_width=target.addr_width,
        ),
        [step.access for step in steps],
    )
    if tck_khz:
        params.write_text(f"adapter speed {tck_khz}\n" + params.read_text())
    log_path = args.output_dir / f"{stem}.log"
    # OpenOCD appends to a log file that exists.
    log_path.write_text("")
    command = openocd_command(args.openocd, [*args.adapter_config, params], log_path)
    returncode = run_openocd(command, args.output_dir / f"{stem}.out", args.session_timeout_s)
    log = parse_log(log_path)
    checks = session_checks(log, returncode=returncode, step_count=len(steps), idcode=args.idcode)
    checks += geometry_checks(bridge, log)
    checks += [step_check(index, step, log) for index, step in enumerate(steps)]
    return SessionResult(
        bridge=bridge,
        tck_khz=log.adapter_khz or tck_khz,
        is_tck_set_by_adapter=log.adapter_khz is not None,
        settled_delay=log.settled_delay,
        busy_backoffs=log.busy_backoffs,
        log_path=str(log_path),
        checks=checks,
        steps=steps,
    )


def tck_summary(results: Sequence[SessionResult]) -> dict[str, dict[str, int | None]]:
    """The lowest settled delay of each bridge and the highest passing TCK rate that gives it."""
    summary: dict[str, dict[str, int | None]] = {}
    for bridge in dict.fromkeys(result.bridge for result in results):
        passing = [result for result in results if result.bridge == bridge and result.passed]
        if not passing:
            continue
        lowest_delay = min(result.settled_delay for result in passing)
        rates = [
            result.tck_khz
            for result in passing
            if result.settled_delay == lowest_delay and result.tck_khz is not None
        ]
        summary[bridge] = {
            "lowest_settled_delay": lowest_delay,
            "highest_tck_khz_at_that_delay": max(rates, default=None),
        }
    return summary


def report_session(result: SessionResult) -> None:
    verdict = "PASS" if result.passed else "FAIL"
    source = "set by the adapter" if result.is_tck_set_by_adapter else "as stated"
    print(
        f"{verdict} {result.bridge} tck_khz={result.tck_khz} ({source}) "
        f"settled_delay={result.settled_delay} checks={len(result.checks)} log={result.log_path}",
        flush=True,
    )
    for check in result.checks:
        if not check.passed:
            print(
                f"  FAIL {check.name}: expected={check.expected} observed={check.observed}",
                flush=True,
            )


def session_record(result: SessionResult) -> dict[str, Any]:
    record = asdict(result)
    record["passed"] = result.passed
    record["checks"] = [{**asdict(check), "passed": check.passed} for check in result.checks]
    return record


def script_digests() -> dict[str, str]:
    """The SHA-256 of each Tcl script by its path in the repository."""
    digests = {}
    for script in OPENOCD_SCRIPTS:
        path = OPENOCD_DIR / script
        digests[str(path.relative_to(REPO_ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


def write_results(
    args: argparse.Namespace, version: str, results: Sequence[SessionResult], path: Path
) -> None:
    record = {
        "passed": all(result.passed for result in results),
        "openocd_version": version,
        "adapter_configs": {str(config): config.read_text() for config in args.adapter_config},
        "script_sha256": script_digests(),
        "seed": args.seed,
        "tck_summary": tck_summary(results),
        "sessions": [session_record(result) for result in results],
    }
    path.write_text(json.dumps(record, indent=2) + "\n")


def integer(text: str) -> int:
    """An ``argparse`` type that takes decimal and ``0x`` numbers."""
    return int(text, 0)


def expectation(text: str) -> tuple[str, int, int]:
    """Parse ``BRIDGE:ADDRESS=VALUE``."""
    bridge, _, access = text.partition(":")
    addr, _, value = access.partition("=")
    if bridge not in BRIDGES or not value:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not BRIDGE:ADDRESS=VALUE with a bridge of {', '.join(BRIDGES)}"
        )
    return bridge, integer(addr), integer(value)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate OpenOCD on the JTAG2AXI bridges of an SMU build."
    )
    parser.add_argument(
        "--adapter-config",
        type=Path,
        nargs="+",
        required=True,
        help="OpenOCD files that select the adapter. If the chain holds more TAPs than the "
        "primary TAP, they also declare it, with the primary TAP named chiplet.ptap",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help=f"logs and {RESULTS_NAME}. Give each run its own directory",
    )
    parser.add_argument(
        "--idcode", type=integer, required=True, help="IDCODE of the build's primary TAP"
    )
    parser.add_argument(
        "--ir-length",
        type=int,
        default=DTP_IR_WIDTH,
        help="instruction register length of the primary TAP (default: %(default)s)",
    )
    parser.add_argument(
        "--openocd", default=shutil.which("openocd"), help="OpenOCD executable (default: on PATH)"
    )
    parser.add_argument(
        "--bridge",
        nargs="+",
        choices=BRIDGES,
        default=list(BRIDGES),
        help="bridges to run (default: all)",
    )
    parser.add_argument(
        "--tck-khz",
        type=int,
        nargs="+",
        help="TCK rates to run. For an adapter without speed control, give the one rate that "
        "the transactor runs at (default: the adapter configuration's rate)",
    )
    parser.add_argument(
        "--memory-base",
        type=integer,
        help="8-byte aligned SMC memory address that the fabric plan overwrites from",
    )
    parser.add_argument(
        "--block-bytes",
        type=int,
        default=256,
        help="size of the random block to load and verify (default: %(default)s)",
    )
    parser.add_argument(
        "--image", type=Path, help="binary file to load and verify in place of the random block"
    )
    parser.add_argument(
        "--fabric-disabled",
        action="store_true",
        help="the life-cycle state disables the SMC fabric bridge: expect bus errors",
    )
    parser.add_argument(
        "--otp-policy",
        choices=("unrestricted", "restricted"),
        default="unrestricted",
        help="eFuse JTAG policy of the life-cycle state: unrestricted in TEST_DEV and "
        "RMA_CHIPLET, restricted in every other state (default: %(default)s)",
    )
    parser.add_argument(
        "--write-otp",
        action="store_true",
        help="also write a spare word of each OTP shadow map; no fuse is programmed",
    )
    parser.add_argument(
        "--expect",
        type=expectation,
        nargs="+",
        default=[],
        metavar="BRIDGE:ADDRESS=VALUE",
        help="4-byte words that must read back with these values, for example from the eFuse "
        "image of the build",
    )
    parser.add_argument(
        "--seed", type=int, default=1, help="seed of the plan (default: %(default)s)"
    )
    parser.add_argument(
        "--session-timeout-s",
        type=float,
        default=3600,
        help="wall-clock bound of each OpenOCD process (default: %(default)s)",
    )
    return parser.parse_args(argv)


def require_usable(args: argparse.Namespace) -> None:
    if not args.openocd or not shutil.which(args.openocd):
        raise UsageError(
            f"no OpenOCD executable at {args.openocd}: install OpenOCD or give --openocd"
        )
    needs_memory = FABRIC in args.bridge and not args.fabric_disabled
    if needs_memory and args.memory_base is None:
        raise UsageError("the fabric plan overwrites SMC memory: give --memory-base")
    if needs_memory and args.memory_base % BEAT_BYTES:
        raise UsageError(f"--memory-base 0x{args.memory_base:x} is not 8-byte aligned")
    if args.block_bytes <= 0:
        raise UsageError(f"--block-bytes {args.block_bytes} is not a positive size")
    for path in (*args.adapter_config, *([args.image] if args.image else [])):
        if not path.is_file():
            raise UsageError(f"{path} is not a file")
    if args.image and args.image.stat().st_size == 0:
        raise UsageError(f"--image {args.image} is empty")
    for bridge, addr, _ in args.expect:
        if bridge not in args.bridge:
            raise UsageError(
                f"--expect {bridge}:0x{addr:x} names a bridge that --bridge leaves out"
            )
        if bridge == FABRIC and args.fabric_disabled:
            raise UsageError(
                f"--expect {bridge}:0x{addr:x} reads through the bridge that --fabric-disabled "
                "declares disabled: remove one of the two options"
            )


def run(args: argparse.Namespace) -> bool:
    require_usable(args)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path = args.output_dir / RESULTS_NAME
    # A run that breaks off must not leave the record of an earlier run.
    results_path.unlink(missing_ok=True)
    version = openocd_version(args.openocd)
    print(version, flush=True)
    rng = random.Random(args.seed)
    results: list[SessionResult] = []
    for tck_khz in args.tck_khz or [None]:
        for bridge in args.bridge:
            result = run_session(args, bridge, tck_khz, rng)
            report_session(result)
            results.append(result)
            if len(args.tck_khz or []) > 1 and not result.is_tck_set_by_adapter:
                raise UsageError(
                    f"OpenOCD did not set TCK (see {result.log_path}): set the rate in the "
                    "transactor and run this tool one time for each rate"
                )
    for bridge, summary in tck_summary(results).items():
        print(f"{bridge}: {summary}")
    write_results(args, version, results, results_path)
    print(f"results: {results_path}")
    return all(result.passed for result in results)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        passed = run(args)
    except UsageError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE
    return 0 if passed else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
