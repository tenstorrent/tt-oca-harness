# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG2AXI bridges with clk_i stopped while TCK runs.

A pass runs two cases in a seeded order.

* operation: on each bridge, in a seeded order, a seeded DMI read or write of
  sbaddress0, with clk_i stopped either before its Update-DR or within
  DTP_DMI_BUSY_TCK TCK cycles after it, seeded. With TCK running, DMI scans
  probe the operation, each a seeded number of TCK cycles from the settle
  bound to the bench's idle cycles after the last scan. With clk_i stopped
  before the update, every probe finds the operation in progress: the capture
  of a read reads busy, and every update sets the sticky busy status, which
  the next capture shows. With clk_i stopped after the update, one probe finds
  the operation in progress or complete. clk_i then runs again, and after the
  bench's idle cycles a capture shows the operation's address and data, with
  the sticky status the probes left. A dmireset or an op-3 update, seeded,
  clears it, a read of sbaddress0 returns the value the operation left, and a
  bus write and a bus read reach the port.
* reset_release: the bridge reset asserted with clk_i running or stopped,
  seeded, and released with clk_i stopped. With TCK running, every bridge's
  TCK side leaves reset after DTP_J2A_RESET_SYNC_TCK TCK edges and its clk_i
  side stays in reset. On a seeded bridge, a DMI write of dmactive then stays
  in progress through seeded probes as in the operation case. When clk_i runs
  again, every clk_i side leaves reset after DTP_J2A_RESET_SYNC_TCK clk_i
  edges, the write completes, and once the sticky status clears the bridge
  reads dmactive 1. Every bridge then reaches its port.

Every probe shifts the address and data the operation completes with, and op
0, so an update that finds the operation complete loads the same fields. No
bus access is outstanding while clk_i is stopped. ``CHK-J2A-CLK-STOP``
judges the probes, the completion, the recovery and both releases, and
``CHK-RESET-COUNT`` the one bridge reset assertion the reset_release case
drives. The SV twin is seq_lib/dtp_jtag2axi_clock_stop_test_seq.svh.
"""

from __future__ import annotations

import random

from env.dtp_types import (
    DMI_LEN,
    DTP_DMI_BUSY_TCK,
    DTP_DMI_SETTLE_TCK,
    DTP_J2A_RESET_SYNC_TCK,
    JTAG2AXI_TARGETS,
    DtpDmiOp,
    DtpDmiStatus,
    DtpDmReg,
    pack_dmi,
    pack_sbcs,
    unpack_dmi,
    unpack_dtmcs,
)
from ocah_lib import OcahKnobError, OcahKnobs

from .dtp_jtag2axi_base_test_seq import DTMCS_DMIRESET, dtp_jtag2axi_base_test_seq

CLK_STOP_CHECK_ID = "CHK-J2A-CLK-STOP"
CLK_STOP_NEGATIVE_KNOB = "DTP_J2A_CLK_STOP_NEGATIVE"
# The parts of CHK-J2A-CLK-STOP that DTP_J2A_CLK_STOP_NEGATIVE=<part> corrupts: the status
# the capture after clk_i runs again shows, the status of each probe with clk_i stopped, or
# the clk_i-side resets, expected released before clk_i runs.
CLK_STOP_NEGATIVE_RESUME = 1
CLK_STOP_NEGATIVE_PROBE = 2
CLK_STOP_NEGATIVE_RELEASE = 3
CASES = ("operation", "reset_release")
# Most probes while clk_i is stopped before the update.
STOPPED_PROBES_MAX = 3
# Most clk_i cycles the bridge reset stays asserted before clk_i stops, and TCK
# cycles it stays asserted with clk_i stopped.
RESET_HOLD_CLK_MAX = 8
RESET_HOLD_TCK_MAX = 8
# Most TCK cycles past the synchronizer depth that TCK runs after the release
# before the first scan.
RELEASE_TCK_MARGIN_MAX = 16
ALL_BRIDGES = (1 << len(JTAG2AXI_TARGETS)) - 1
_OK = DtpDmiStatus.SUCCESS
_BUSY = DtpDmiStatus.BUSY
_SBADDRESS0 = int(DtpDmReg.SBADDRESS0)
_DMCONTROL = int(DtpDmReg.DMCONTROL)
_DMACTIVE = 0x1


class dtp_jtag2axi_clock_stop_test_seq(dtp_jtag2axi_base_test_seq):
    """DMI operations and the bridge reset release with clk_i stopped, on every bridge."""

    async def body(self) -> None:
        if self.negative_part > CLK_STOP_NEGATIVE_RELEASE:
            raise OcahKnobError(
                f"{CLK_STOP_NEGATIVE_KNOB}={self.negative_part}: the parts are 1 (resume), "
                "2 (probe), and 3 (release)"
            )
        self.log_banner("JTAG2AXI bridges with clk_i stopped")
        await self.enable_all_debug()
        await self.reset_tap()
        rng = self.rng("clock_stop")
        cases = list(CASES)
        rng.shuffle(cases)
        for case in cases:
            if case == "operation":
                await self.operation_case(rng)
            else:
                await self.reset_release_case(rng)
        self.log_summary(
            f"clk_i stopped at TCK {self.cfg.jtag_period_ns} ns, "
            f"clk_i {self.cfg.sys_clk_period_ns} ns",
            order=" ".join(cases),
            settle_tck=self.settle_tck,
            idle_tck=self.cfg.idle_tck,
        )

    @property
    def settle_tck(self) -> int:
        """The TCK cycles after which an operation is complete with clk_i running."""
        return DTP_DMI_SETTLE_TCK * self.cfg.dmi_clock_scale

    @property
    def negative_part(self) -> int:
        """The part of ``CHK-J2A-CLK-STOP`` that ``DTP_J2A_CLK_STOP_NEGATIVE`` corrupts; 0 is
        none."""
        return OcahKnobs.get_int(CLK_STOP_NEGATIVE_KNOB, 0)

    # --- cases ---------------------------------------------------------------
    async def operation_case(self, rng: random.Random) -> None:
        """On each bridge, a read or a write of sbaddress0 with clk_i stopped before or after
        its update; it completes when clk_i runs again, and the bridge recovers."""
        targets = list(JTAG2AXI_TARGETS)
        rng.shuffle(targets)
        for target in targets:
            read = bool(rng.getrandbits(1))
            stop_first = bool(rng.getrandbits(1))
            ctx = (
                f"{target}.operation.{'read' if read else 'write'}"
                f".{'stop_first' if stop_first else 'update_first'}"
            )
            stored = await self.set_sbaddress0(target, rng, ctx=ctx)
            await self.select_dmi(target)
            if read:
                data = rng.getrandbits(32)
                result = stored
            else:
                data = self.random_sbaddress0(target, rng)
                result = data
            op = DtpDmiOp.READ if read else DtpDmiOp.WRITE
            loaded = (_SBADDRESS0, result)
            if stop_first:
                await self.cfg.tb_if.stop_clk()
            await self.dmi_raw(
                target, _SBADDRESS0, data, op, status=_OK, expect=(_SBADDRESS0, stored), context=ctx
            )
            if stop_first:
                await self.stopped_probes(target, rng, loaded, read=read, ctx=ctx)
            else:
                update_tck = rng.randrange(DTP_DMI_BUSY_TCK)
                stopped_tck = rng.randint(self.settle_tck, self.cfg.idle_tck)
                self.log_step(
                    ctx,
                    "clk_i stops %d TCK after the update, probe %d TCK after the stop",
                    update_tck,
                    stopped_tck,
                )
                await self.run_test_idle(update_tck)
                await self.cfg.tb_if.stop_clk()
                await self.run_test_idle(stopped_tck)
                await self.probe(loaded)
            await self.resume(target, rng, loaded, busy=stop_first, ctx=ctx)
            value = await self.dmi_read(target, DtpDmReg.SBADDRESS0, context=f"{ctx}.after")
            self.record_fields(
                target, CLK_STOP_CHECK_ID, [("sbaddress0", value, result)], context=ctx
            )
            for port_read in (False, True):
                await self.port_access(
                    target, rng, read=port_read, check_id=CLK_STOP_CHECK_ID, ctx=ctx
                )

    async def reset_release_case(self, rng: random.Random) -> None:
        """The bridge reset released with clk_i stopped: the TCK sides leave reset and the
        clk_i sides do not until clk_i runs; a dmactive write on a seeded bridge waits for
        them, and every bridge then reaches its port."""
        tb_if = self.cfg.tb_if
        targets = list(JTAG2AXI_TARGETS)
        rng.shuffle(targets)
        judged = targets[0]
        stop_first = bool(rng.getrandbits(1))
        ctx = f"{judged}.reset_release.{'stop_first' if stop_first else 'reset_first'}"
        errors = tb_if.sample("j2a_release_err_count")
        assertions = tb_if.sample("j2a_rst_assert_count")
        await self.release_reset_with_clk_stopped(rng, stop_first=stop_first, ctx=ctx)
        self.check_reset_counted(
            "j2a_rst_assert_count",
            assertions,
            tb_if.sample("j2a_rst_assert_count"),
            f"{ctx}.bridge_reset",
        )
        self.record_fields(
            judged,
            CLK_STOP_CHECK_ID,
            self.release_fields(clk_released=False, errors=errors),
            context=f"{ctx}.tck_released",
        )
        loaded = (_DMCONTROL, _DMACTIVE)
        await self.select_dmi(judged)
        await self.dmi_raw(judged, *loaded, DtpDmiOp.WRITE, status=_OK, expect=(0, 0), context=ctx)
        await self.stopped_probes(judged, rng, loaded, read=False, ctx=ctx)
        await self.resume(judged, rng, loaded, busy=True, ctx=ctx)
        self.record_fields(
            judged,
            CLK_STOP_CHECK_ID,
            self.release_fields(clk_released=True, errors=errors),
            context=f"{ctx}.clk_released",
        )
        dmcontrol = await self.dmi_read(judged, DtpDmReg.DMCONTROL, context=f"{ctx}.after")
        self.record_fields(
            judged, CLK_STOP_CHECK_ID, [("dmactive", dmcontrol & _DMACTIVE, 1)], context=ctx
        )
        for target in targets:
            if target != judged:
                await self.activate_dm(target)
            await self.port_access(
                target,
                rng,
                read=bool(rng.getrandbits(1)),
                check_id=CLK_STOP_CHECK_ID,
                ctx=f"{target}.reset_release",
            )

    # --- building blocks -------------------------------------------------------
    async def release_reset_with_clk_stopped(
        self, rng: random.Random, *, stop_first: bool, ctx: str
    ) -> None:
        """Assert the system reset and stop clk_i in the order `stop_first` names, hold the
        reset for a seeded TCK count, then release it and run TCK past the bridge reset
        synchronizer with clk_i stopped."""
        tb_if = self.cfg.tb_if
        hold_clk = 0
        if stop_first:
            await tb_if.stop_clk()
            tb_if.sys_rst_n.value = 0
        else:
            tb_if.sys_rst_n.value = 0
            hold_clk = rng.randint(1, RESET_HOLD_CLK_MAX)
            await self.wait_sys_cycles(hold_clk)
            await tb_if.stop_clk()
        hold_tck = rng.randint(1, RESET_HOLD_TCK_MAX)
        margin_tck = rng.randint(1, RELEASE_TCK_MARGIN_MAX)
        self.log_step(
            ctx,
            "reset held %d clk_i cycles before the stop and %d TCK after it, "
            "then %d TCK past the synchronizer",
            hold_clk,
            hold_tck,
            margin_tck,
        )
        await self.run_test_idle(hold_tck)
        tb_if.sys_rst_n.value = 1
        await self.run_test_idle(DTP_J2A_RESET_SYNC_TCK + margin_tck)

    async def set_sbaddress0(self, target: str, rng: random.Random, *, ctx: str) -> int:
        """Activate the Debug Module and write a seeded sbaddress0 after an sbcs write that
        clears sbreadonaddr, so no read starts; returns the value written."""
        await self.activate_dm(target)
        await self.dmi_write(
            target,
            DtpDmReg.SBCS,
            pack_sbcs(sbaccess=self.target_cfg(target).data_size),
            context=f"{ctx}.sbcs",
        )
        value = self.random_sbaddress0(target, rng)
        await self.dmi_write(target, DtpDmReg.SBADDRESS0, value, context=f"{ctx}.setup")
        return value

    async def stopped_probes(
        self, target: str, rng: random.Random, loaded: tuple[int, int], *, read: bool, ctx: str
    ) -> None:
        """Probe an operation started with clk_i stopped a seeded number of times, each a
        seeded number of TCK cycles after the last scan: every capture reads busy, except the
        first capture of a write, which reads 0. The probes load ``loaded``, the address and
        data the operation completes with."""
        for index in range(rng.randint(1, STOPPED_PROBES_MAX)):
            wait_tck = rng.randint(self.settle_tck, self.cfg.idle_tck)
            self.log_step(
                f"{ctx}.probe{index}", "%d TCK after the last scan, clk_i stopped", wait_tck
            )
            await self.run_test_idle(wait_tck)
            status = await self.probe(loaded)
            expected = _BUSY if read or index > 0 else _OK
            if self.negative_part == CLK_STOP_NEGATIVE_PROBE:
                expected = _OK if expected is _BUSY else _BUSY
            self.record_fields(
                target,
                CLK_STOP_CHECK_ID,
                [("status", int(status), int(expected))],
                context=f"{ctx}.probe{index}",
            )

    async def probe(self, loaded: tuple[int, int]) -> DtpDmiStatus:
        """A DMI scan whose update is op 0 of ``loaded``, the address and data the operation
        completes with; the status it captured. The reference models judge the capture."""
        item = await self.shift_dr(pack_dmi(*loaded, DtpDmiOp.NOP), DMI_LEN)
        _, _, status = unpack_dmi(item.result)
        return DtpDmiStatus(status)

    async def resume(
        self,
        target: str,
        rng: random.Random,
        completed: tuple[int, int],
        *,
        busy: bool,
        ctx: str,
    ) -> None:
        """Run clk_i again; after the bench's idle cycles a capture shows ``completed`` with
        the sticky busy status when ``busy``, and a seeded dmireset or op-3 update clears it.
        With ``busy``, the DTMCS scan that writes dmireset reads that status in dmistat.
        """
        dmireset = bool(rng.getrandbits(1))
        self.log_step(
            ctx, "clk_i runs again; %s clears the status", "dmireset" if dmireset else "op 3"
        )
        self.cfg.tb_if.resume_clk()
        await self.run_test_idle()
        op = DtpDmiOp.NOP if dmireset else DtpDmiOp.CLEAR
        item = await self.shift_dr(pack_dmi(*completed, op), DMI_LEN)
        address, data, status = unpack_dmi(item.result)
        expected_status = _OK if self.negative_part == CLK_STOP_NEGATIVE_RESUME else _BUSY
        fields = [("address", address, completed[0]), ("data", data, completed[1])]
        if busy:
            fields.append(("status", status, int(expected_status)))
        self.record_fields(target, CLK_STOP_CHECK_ID, fields, context=f"{ctx}.completed")
        if dmireset:
            dtmcs = await self.read_tdr(self.target_cfg(target).dtmcs_reg, DTMCS_DMIRESET)
            if busy:
                self.record_fields(
                    target,
                    CLK_STOP_CHECK_ID,
                    [("dmistat", unpack_dtmcs(dtmcs)["dmistat"], int(expected_status))],
                    context=f"{ctx}.dmireset",
                )
        await self.dtmcs_scan(target, 0, status=_OK, context=f"{ctx}.recovered")

    def release_fields(self, *, clk_released: bool, errors: int) -> list[tuple[str, int, int]]:
        """Every bridge's TCK side out of reset after the synchronizer's depth of TCK edges,
        its clk_i side out of reset after that depth of clk_i edges once ``clk_released`` and
        in reset otherwise, with no change of either that breaks a reset rule since the count
        ``errors``."""
        tb_if = self.cfg.tb_if
        expect_clk_released = clk_released or self.negative_part == CLK_STOP_NEGATIVE_RELEASE
        fields = [
            ("arst_tck_n", tb_if.sample("j2a_arst_tck_n"), ALL_BRIDGES),
            (
                "arst_clk_n",
                tb_if.sample("j2a_arst_clk_n"),
                ALL_BRIDGES if expect_clk_released else 0,
            ),
            ("errors", tb_if.sample("j2a_release_err_count") - errors, 0),
        ]
        tck_edges = tb_if.sample("j2a_tck_release_edges")
        clk_edges = tb_if.sample("j2a_clk_release_edges")
        for name, cfg in JTAG2AXI_TARGETS.items():
            shift = 8 * cfg.reset_arm_bit
            fields.append(
                (f"{name}.tck_edges", (tck_edges >> shift) & 0xFF, DTP_J2A_RESET_SYNC_TCK)
            )
            if clk_released:
                fields.append(
                    (f"{name}.clk_edges", (clk_edges >> shift) & 0xFF, DTP_J2A_RESET_SYNC_TCK)
                )
        return fields
