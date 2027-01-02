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

The OpenOCD executable comes from ``DTP_OPENOCD``, else from ``PATH``. The checks read its log
messages, so the test fails before the first session if OpenOCD is not release 0.12.0.

Each negative knob makes the run fail. ``DTP_J2A_OCD_NEGATIVE=1`` expects the target examined.
``DTP_J2A_OCD_IDCODE_NEGATIVE=1`` sets up OpenOCD with a wrong IDCODE, and
``DTP_J2A_OCD_IRLEN_NEGATIVE=<bits>`` with a wrong instruction register length.
"""

from __future__ import annotations

import os
import random
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from cocotb.utils import get_sim_time
from env.dtp_dv_cfg import DTP_DEFAULT_IDCODE
from env.dtp_openocd_session import (
    OcdAccess,
    OcdBridge,
    OcdLog,
    openocd_command,
    openocd_version,
    parse_log,
    require_openocd_release,
    write_params,
)
from env.dtp_remote_bitbang import DtpRemoteBitbangServer, DtpRemoteBitbangStats
from env.dtp_types import (
    DTP_EXPECTED_DTMCS,
    DTP_IR_CAPTURE_PATTERN,
    DTP_IR_WIDTH,
    JTAG2AXI_TARGETS,
    unpack_dtmcs,
    unpack_sbcs,
)
from ocah_lib import OcahKnobError, OcahKnobs

from .dtp_jtag2axi_base_test_seq import SBA_POLLS, dtp_jtag2axi_base_test_seq

CHAIN_CHECK_ID = "CHK-J2A-OCD-CHAIN"
EXAMINE_CHECK_ID = "CHK-J2A-OCD-EXAMINE"
DTMCS_CHECK_ID = "CHK-J2A-OCD-DTMCS"
BUSY_CHECK_ID = "CHK-J2A-OCD-BUSY"
SESSION_CHECK_ID = "CHK-J2A-OCD-SESSION"
OCD_NEGATIVE_KNOB = "DTP_J2A_OCD_NEGATIVE"
IDCODE_NEGATIVE_KNOB = "DTP_J2A_OCD_IDCODE_NEGATIVE"
IRLEN_NEGATIVE_KNOB = "DTP_J2A_OCD_IRLEN_NEGATIVE"
OPENOCD_ENV = "DTP_OPENOCD"

# The lowest bit of the part number in an IDCODE.
IDCODE_PART_LSB = 1 << 12

# Wall-clock bounds, in seconds: OpenOCD's connection, each wait for its next command, and
# its exit after the session.
ACCEPT_TIMEOUT_S = 60
IDLE_TIMEOUT_S = 300
EXIT_TIMEOUT_S = 60


@dataclass
class OcdSession:
    """What one OpenOCD process did: its exit status, its pin activity and its log."""

    returncode: int
    stats: DtpRemoteBitbangStats
    sim_time_ns: float
    log_path: Path
    log: OcdLog


class dtp_jtag2axi_openocd_test_seq(dtp_jtag2axi_base_test_seq):
    """One OpenOCD session per bridge, in a seeded order, each with a seeded access plan."""

    async def body(self) -> None:
        self.log_banner("JTAG2AXI OpenOCD sessions")
        openocd = os.environ.get(OPENOCD_ENV) or shutil.which("openocd")
        if not openocd:
            raise RuntimeError(f"no OpenOCD executable: set {OPENOCD_ENV} or put openocd on PATH")
        version = openocd_version(openocd)
        self.log.info("OPENOCD version: %s", version)
        require_openocd_release(version)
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

    def bridge_setup(self, target: str) -> OcdBridge:
        """The setup of ``target``, with a wrong scan chain when a negative knob asks for it."""
        cfg = self.target_cfg(target)
        idcode = DTP_DEFAULT_IDCODE
        if OcahKnobs.is_set(IDCODE_NEGATIVE_KNOB):
            idcode ^= IDCODE_PART_LSB
            self.log.warning(
                "NEGATIVE VALIDATION: %s with IDCODE 0x%08x in the setup", CHAIN_CHECK_ID, idcode
            )
        ir_length = DTP_IR_WIDTH
        if OcahKnobs.has_value(IRLEN_NEGATIVE_KNOB):
            ir_length = OcahKnobs.get_int(IRLEN_NEGATIVE_KNOB, DTP_IR_WIDTH)
            if ir_length == DTP_IR_WIDTH:
                raise OcahKnobError(
                    f"{IRLEN_NEGATIVE_KNOB} must be a wrong IR length, got the correct {ir_length}"
                )
            self.log.warning(
                "NEGATIVE VALIDATION: %s with IR length %d in the setup", CHAIN_CHECK_ID, ir_length
            )
        return OcdBridge(
            idcode=idcode,
            ir_length=ir_length,
            dtmcs_ir=int(cfg.dtmcs_instr),
            dmi_ir=int(cfg.dmi_instr),
            addr_width=cfg.addr_width,
        )

    def session_dir(self) -> Path:
        directory = Path.cwd() / "openocd" / self.get_name()
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    async def run_session(self, openocd: str, target: str, plan: list[OcdAccess]) -> OcdSession:
        """Serve one OpenOCD process on ``target`` with ``plan`` and collect its report."""
        directory = self.session_dir()
        server = DtpRemoteBitbangServer(
            self.cfg.tb_if.jtag, tck_period_ns=self.cfg.jtag_period_ns, log=self.log
        )
        adapter = directory / f"{target}_adapter.cfg"
        adapter.write_text(server.adapter_config())
        params = directory / f"{target}_params.tcl"
        write_params(params, self.bridge_setup(target), plan)
        log_path = directory / f"{target}.log"
        command = openocd_command(openocd, [adapter, params], log_path)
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
        return OcdSession(
            returncode=returncode,
            stats=stats,
            sim_time_ns=get_sim_time("ns") - start_ns,
            log_path=log_path,
            log=parse_log(log_path),
        )

    def judge(self, target: str, plan: list[OcdAccess], session: OcdSession) -> None:
        evidence = self.target_evidence(target)
        log = session.log
        ctx = f"{self.get_name()} target={target} log={session.log_path}"
        self.log_summary(
            f"{target} OpenOCD session",
            returncode=session.returncode,
            tck_cycles=session.stats.tck_cycles,
            busy_captures=log.busy_captures,
            busy_backoffs=log.busy_backoffs,
        )
        self.judge_chain(target, log, ctx)
        done = log.report("DONE")
        self.check_equal(
            evidence,
            SESSION_CHECK_ID,
            {
                "returncode": session.returncode,
                "quit": session.stats.quit,
                "done": done[0][0] if done else None,
                "unexpected_errors": log.unexpected_errors,
            },
            {
                "returncode": 0,
                "quit": True,
                "done": str(len(plan)),
                "unexpected_errors": [],
            },
            context=f"{ctx} session",
        )
        examined = log.report("EXAMINED")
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
                "failure_logged": log.examine_failure,
            },
            {"was_examined": expect_examined, "failure_logged": True},
            context=f"{ctx} examine",
        )
        dtmcs = int(log.report("DTMCS")[0][0], 16)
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
            log.busy_captures > 0 and len(log.busy_backoffs) > 0,
            context=f"{ctx} busy captures={log.busy_captures} backoffs={log.busy_backoffs}",
        )
        self.judge_accesses(target, plan, session, ctx)

    def judge_chain(self, target: str, log: OcdLog, ctx: str) -> None:
        """Compare the scan chain that OpenOCD found with the primary TAP."""
        self.check_equal(
            self.target_evidence(target),
            CHAIN_CHECK_ID,
            {
                "idcode": log.ptap_idcode,
                "ir_capture": log.ptap_ir_capture,
                "faults": log.chain_faults,
            },
            {"idcode": DTP_DEFAULT_IDCODE, "ir_capture": DTP_IR_CAPTURE_PATTERN, "faults": []},
            context=f"{ctx} scan chain",
        )

    def judge_accesses(
        self, target: str, plan: list[OcdAccess], session: OcdSession, ctx: str
    ) -> None:
        evidence = self.target_evidence(target)
        reported = session.log.access_report()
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
