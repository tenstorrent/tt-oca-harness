# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG2AXI bridges driven by OpenOCD at the DMI level.

On each bridge, in a seeded order, one OpenOCD process runs the Programmer's Guide setup
(``hw/sys/dtp/dv/openocd``) over the bench's ``remote_bitbang`` server. OpenOCD examines
the target at init and fails, because examine halts the hart and the bridge's one hart is
always unavailable. It then reads DTMCS with ``irscan`` and ``drscan`` and runs a seeded
plan of System Bus Accesses through ``riscv dmi_write`` and ``riscv dmi_read``: at each
access size the bridge supports, one write, and one full-beat write followed by a read
inside that beat. OpenOCD starts with no Run-Test/Idle cycles between DMI scans, so its
first scans find operations in progress and its busy recovery, ``dmireset`` and a longer
Run-Test/Idle, has to complete them.

The OpenOCD executable comes from ``DTP_OPENOCD``, else from ``PATH``.
``DTP_J2A_OCD_NEGATIVE=1`` expects the target examined, so the run must fail.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from cocotb.utils import get_sim_time
from env.dtp_dv_cfg import DTP_DEFAULT_IDCODE
from env.dtp_remote_bitbang import DtpRemoteBitbangServer, DtpRemoteBitbangStats
from env.dtp_types import (
    DTP_EXPECTED_DTMCS,
    JTAG2AXI_TARGETS,
    unpack_dtmcs,
    unpack_sbcs,
)
from ocah_lib import OcahKnobs

from .dtp_jtag2axi_base_test_seq import SBA_POLLS, dtp_jtag2axi_base_test_seq

EXAMINE_CHECK_ID = "CHK-J2A-OCD-EXAMINE"
DTMCS_CHECK_ID = "CHK-J2A-OCD-DTMCS"
BUSY_CHECK_ID = "CHK-J2A-OCD-BUSY"
SESSION_CHECK_ID = "CHK-J2A-OCD-SESSION"
OCD_NEGATIVE_KNOB = "DTP_J2A_OCD_NEGATIVE"
OPENOCD_ENV = "DTP_OPENOCD"

OPENOCD_DIR = Path(__file__).resolve().parents[2] / "openocd"
OPENOCD_SCRIPTS = ("dtp_jtag2axi.cfg", "dtp_jtag2axi_sba.tcl", "dtp_jtag2axi_session.tcl")
# sbcs reads an OpenOCD access makes before the session fails. Above SBA_POLLS, so the
# bound is judged per access under CHK-AXI-COMPLETION.
OCD_SBA_POLLS = 64
# Wall-clock bounds, in seconds: OpenOCD's connection, each wait for its next command, each
# Debug Module poll it times, and its exit after the session.
ACCEPT_TIMEOUT_S = 60
IDLE_TIMEOUT_S = 300
COMMAND_TIMEOUT_S = 600
EXIT_TIMEOUT_S = 60
# The log lines of an examine that halts the always-unavailable hart (0.12.0) or reports
# it unavailable (later releases).
EXAMINE_FAILURE = re.compile(r"failed to halt during examine|\bunavailable\.")
REPORT = re.compile(r"J2A_OCD (.*)$")
# The new Run-Test/Idle count after each busy status, as 0.12.0 and later releases log it.
BUSY_BACKOFF = re.compile(r"(?:dmi_busy_delay=|DM access delay is set to )(\d+)")
BUSY_CAPTURE = re.compile(r"@[0-9a-f]{2} -> b ")


@dataclass(frozen=True)
class OcdAccess:
    """One planned System Bus Access. ``data`` is a write's data, or what a read returns."""

    read: bool
    addr: int
    size: int
    data: int

    def tcl(self) -> str:
        kind = "read" if self.read else "write"
        words = [kind, f"0x{self.addr >> 32:x}", f"0x{self.addr & 0xFFFF_FFFF:x}", str(self.size)]
        if not self.read:
            words += [f"0x{self.data >> 32:x}", f"0x{self.data & 0xFFFF_FFFF:x}"]
        return "{" + " ".join(words) + "}"


@dataclass
class OcdSession:
    """What one OpenOCD process reported, from its exit status and log."""

    returncode: int
    stats: DtpRemoteBitbangStats
    sim_time_ns: float
    log_path: Path
    reports: list[list[str]]
    examine_failure: bool
    busy_backoffs: list[int]
    busy_captures: int
    late_errors: list[str]
    version: str

    def report(self, kind: str) -> list[list[str]]:
        return [fields[1:] for fields in self.reports if fields[0] == kind]


class dtp_jtag2axi_openocd_test_seq(dtp_jtag2axi_base_test_seq):
    """One OpenOCD session per bridge, in a seeded order, each with a seeded access plan."""

    async def body(self) -> None:
        self.log_banner("JTAG2AXI OpenOCD sessions")
        openocd = os.environ.get(OPENOCD_ENV) or shutil.which("openocd")
        if not openocd:
            raise RuntimeError(f"no OpenOCD executable: set {OPENOCD_ENV} or put openocd on PATH")
        await self.enable_all_debug()
        targets = list(JTAG2AXI_TARGETS)
        rng = self.rng("openocd")
        rng.shuffle(targets)
        for target in targets:
            plan = self.plan(target, rng)
            await self.reset_tap()
            for access in plan:
                if not access.read:
                    offset = access.addr % self.target_cfg(target).beat_bytes
                    self.scoreboard_arm_strobes(
                        target,
                        self.full_wstrb(access.size) << offset,
                        access.addr,
                        context=f"{self.get_name()} openocd write",
                    )
            ports = {name: self.port_history(name).counts() for name in JTAG2AXI_TARGETS}
            session = await self.run_session(openocd, target, plan)
            await self.reset_tap()
            self.judge(target, plan, session)
            writes = sum(not access.read for access in plan)
            ports[target] = (ports[target][0] + writes, ports[target][1] + len(plan) - writes)
            for name, counts in ports.items():
                self._check_bus_counts(name, counts, context=f"{self.get_name()} after {target}")

    def plan(self, target: str, rng: random.Random) -> list[OcdAccess]:
        """At each access size in a seeded order, a write in one beat and, in another, a
        full-beat write and a read at a seeded offset inside it. No two beats share a
        responder slot, so each write's bytes stay in place until the bench reads them."""
        cfg = self.target_cfg(target)
        sizes = list(range(cfg.data_size + 1))
        rng.shuffle(sizes)
        slots: set[int] = set()

        def fresh_beat() -> int:
            while True:
                beat = self.random_target_addr(target, rng)
                slot = self.target_slot(target, beat)
                if slot not in slots:
                    slots.add(slot)
                    return beat

        plan: list[OcdAccess] = []
        for size in sizes:
            offset = rng.randrange(0, cfg.beat_bytes, 1 << size)
            beat = fresh_beat()
            word = self.sized_word(rng, size, self.memory_word(target, beat + offset, size))
            plan.append(OcdAccess(read=False, addr=beat + offset, size=size, data=word))
            offset = rng.randrange(0, cfg.beat_bytes, 1 << size)
            beat = fresh_beat()
            fill = self.random_distinct_word(
                rng, target, self.memory_word(target, beat, cfg.data_size)
            )
            plan.append(OcdAccess(read=False, addr=beat, size=cfg.data_size, data=fill))
            word = (fill >> (8 * offset)) & self.data_mask(size)
            plan.append(OcdAccess(read=True, addr=beat + offset, size=size, data=word))
        return plan

    def session_dir(self) -> Path:
        directory = Path.cwd() / "openocd" / self.get_name()
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    async def run_session(self, openocd: str, target: str, plan: list[OcdAccess]) -> OcdSession:
        """Serve one OpenOCD process on ``target`` with ``plan`` and collect its report."""
        cfg = self.target_cfg(target)
        directory = self.session_dir()
        server = DtpRemoteBitbangServer(
            self.cfg.tb_if.jtag, tck_period_ns=self.cfg.jtag_period_ns, log=self.log
        )
        params = directory / f"{target}_params.tcl"
        params.write_text(
            "\n".join(
                [
                    f"set J2A_PORT {server.port}",
                    f"set J2A_IDCODE 0x{DTP_DEFAULT_IDCODE:08x}",
                    f"set J2A_DTMCS_IR 0x{int(cfg.dtmcs_instr):02x}",
                    f"set J2A_DMI_IR 0x{int(cfg.dmi_instr):02x}",
                    f"set J2A_ADDR_WIDTH {cfg.addr_width}",
                    f"set J2A_SBA_POLLS {OCD_SBA_POLLS}",
                    f"set J2A_TIMEOUT_S {COMMAND_TIMEOUT_S}",
                    "set J2A_PLAN {",
                    *(f"    {access.tcl()}" for access in plan),
                    "}",
                    "",
                ]
            )
        )
        log_path = directory / f"{target}.log"
        command = [openocd, "-d3", "-l", str(log_path), "-f", str(params)]
        for script in OPENOCD_SCRIPTS:
            command += ["-f", str(OPENOCD_DIR / script)]
        self.log.info("OPENOCD %s: %s", target, " ".join(command))
        start_ns = get_sim_time("ns")
        with (directory / f"{target}.out").open("w") as out:
            process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT)
            try:
                stats = await server.serve(
                    accept_timeout_s=ACCEPT_TIMEOUT_S, idle_timeout_s=IDLE_TIMEOUT_S
                )
            finally:
                server.close()
                try:
                    returncode = process.wait(timeout=EXIT_TIMEOUT_S)
                except subprocess.TimeoutExpired:
                    process.kill()
                    returncode = process.wait()
        return self.parse_log(returncode, stats, get_sim_time("ns") - start_ns, log_path)

    @staticmethod
    def parse_log(
        returncode: int, stats: DtpRemoteBitbangStats, sim_time_ns: float, log_path: Path
    ) -> OcdSession:
        lines = log_path.read_text(errors="replace").splitlines()
        # At debug level the log also shows each echo command before its output.
        reports = [
            match.group(1).split()
            for line in lines
            if "command - echo" not in line and (match := REPORT.search(line))
        ]
        examined_at = next(
            (index for index, line in enumerate(lines) if "J2A_OCD EXAMINED" in line), len(lines)
        )
        text = "\n".join(lines)
        return OcdSession(
            returncode=returncode,
            stats=stats,
            sim_time_ns=sim_time_ns,
            log_path=log_path,
            reports=reports,
            examine_failure=bool(EXAMINE_FAILURE.search("\n".join(lines[:examined_at]))),
            busy_backoffs=[int(value) for value in BUSY_BACKOFF.findall(text)],
            busy_captures=len(BUSY_CAPTURE.findall(text)),
            late_errors=[line for line in lines[examined_at:] if "Error:" in line],
            version=next((line for line in lines if "Open On-Chip Debugger" in line), "unknown"),
        )

    def judge(self, target: str, plan: list[OcdAccess], session: OcdSession) -> None:
        evidence = self.target_evidence(target)
        ctx = f"{self.get_name()} target={target} log={session.log_path}"
        self.log_summary(
            f"{target} OpenOCD session",
            version=session.version,
            returncode=session.returncode,
            tck_cycles=session.stats.tck_cycles,
            busy_captures=session.busy_captures,
            busy_backoffs=session.busy_backoffs,
        )
        done = session.report("DONE")
        self.check_equal(
            evidence,
            SESSION_CHECK_ID,
            {
                "returncode": session.returncode,
                "quit": session.stats.quit,
                "done": done[0][0] if done else None,
                "errors_after_examine": session.late_errors,
            },
            {"returncode": 0, "quit": True, "done": str(len(plan)), "errors_after_examine": []},
            context=f"{ctx} session",
        )
        examined = session.report("EXAMINED")
        expect_examined = "1" if OcahKnobs.is_set(OCD_NEGATIVE_KNOB) else "0"
        if expect_examined == "1":
            self.log.warning(
                "NEGATIVE VALIDATION: %s expects the target examined", EXAMINE_CHECK_ID
            )
        self.check_equal(
            evidence,
            EXAMINE_CHECK_ID,
            {
                "was_examined": examined[0][0] if examined else None,
                "failure_logged": session.examine_failure,
            },
            {"was_examined": expect_examined, "failure_logged": True},
            context=f"{ctx} examine",
        )
        dtmcs = int(session.report("DTMCS")[0][0], 16)
        geometry = {key: value for key, value in unpack_dtmcs(dtmcs).items() if key != "dmistat"}
        expected = {
            key: value
            for key, value in unpack_dtmcs(DTP_EXPECTED_DTMCS).items()
            if key != "dmistat"
        }
        self.check_equal(evidence, DTMCS_CHECK_ID, geometry, expected, context=f"{ctx} DTMCS")
        self.check_true(
            evidence,
            BUSY_CHECK_ID,
            session.busy_captures > 0 and len(session.busy_backoffs) > 0,
            context=f"{ctx} busy captures={session.busy_captures} backoffs={session.busy_backoffs}",
        )
        self.judge_accesses(target, plan, session, ctx)

    def judge_accesses(
        self, target: str, plan: list[OcdAccess], session: OcdSession, ctx: str
    ) -> None:
        evidence = self.target_evidence(target)
        reported = {int(fields[0]): fields[1:] for fields in session.report("WRITE")}
        reported |= {int(fields[0]): fields[1:] for fields in session.report("READ")}
        for index, access in enumerate(plan):
            fields = reported[index]
            sbcs = unpack_sbcs(int(fields[0], 0))
            access_ctx = (
                f"{ctx} access={index} read={access.read} addr=0x{access.addr:x} size={access.size}"
            )
            self.check_equal(
                evidence,
                SESSION_CHECK_ID,
                {"sberror": sbcs["sberror"], "sbbusyerror": sbcs["sbbusyerror"]},
                {"sberror": 0, "sbbusyerror": 0},
                context=f"{access_ctx} sbcs",
            )
            polls = int(fields[1])
            self.check_completed(
                target,
                polls <= SBA_POLLS,
                timeout_ns=session.sim_time_ns,
                context=f"{access_ctx} sbcs polls={polls} bound={SBA_POLLS}",
            )
            if access.read:
                rdata = (int(fields[2], 0) << 32) | int(fields[3], 0)
                self.check_bridge_rdata(
                    target, rdata & self.data_mask(access.size), access.data, context=access_ctx
                )
        for access in plan:
            if not access.read:
                self.check_target_word(
                    target, access.addr, access.data, size=access.size, context=f"{ctx} write"
                )
