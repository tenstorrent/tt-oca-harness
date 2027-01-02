# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP stays reachable through the IC_RESET sep_reset_n override before sense.

RANDCFG: the seed draws the image fields other than ``LC_STATE`` (PROD), ``SIP_DIS``
and ``SYS_DIS``, which are fixed; every graded golden depends only on those three.
Real fuse sense (no ``+skip_fuse_sense``). No token match. At the SEP boundary
the ``sep_reset_n`` override selects the JTAG value in place of the sense-gated
reset (hw/sys/sep/doc/reset_controller.adoc:45-46, :53); the token-match gate of the
override is the ``stap_sep`` level in the SMU, outside SEP
(reset_controller.adoc:176-181; hw/sys/dtp/doc/clk_rst.adoc:114-120). Before
sensing completes the lifecycle state is INVALID, so feature control stays
closed (hw/sys/sep/doc/lifecycle_controller.adoc:147-148).

The stimulus is ``jtag_ic_reset_reg`` driving the SEP reset-control port.
The port programmed is ``sep_reset_n`` from the integrator SEP-slice table.
The TAP instruction that selects this TDR is outside this DUT. The per-port
override pins stay 0, so a probe that rises is the register's output.

``SW_RESET_N`` sits in the ``sep_reset_n`` domain. After the TDR enables the
override with the reset value released, a read returns the register's reset
default while sensing is still open. The reset stays released up to the
Update-DR that restores the TDR enable, and that Update-DR holds the reset
again; both are graded on the reset probes. Feature control stays the
withheld profile. After sensing completes with the override off, the reset
releases, the same read returns the reset default again, and FEAT_CTRL reads
the PROD golden of the pinned image, so the withheld read is not a register
stuck at zero.

In the same released window, with sensing still open, a 64-bit read of
``SEP_FUSE_SENSE_STATUS`` answers OKAY and its ``sep_fuse_sense_done`` field
reads 0 (CHK-SENSE-STATUS-PRE,
hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:257-261: the field
indicates the SEP fuse sense status). Sense done reads 0 before and after the
read; otherwise the window closed and the check reports WINDOW-CLOSED. After
sensing completes, the same read answers OKAY and the field reads 1
(CHK-SENSE-STATUS-LIVE, same RDL lines), so the 0 is not a field stuck at zero.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_efuse_image import SEP_FUSE_SENSE_STATUS
from env.sep_fabric_common import RESP_OKAY
from env.sep_ic_reset_tdr import IC_RESET_IDLE, SepIcResetTdr, port_index, tdr_word
from env.sep_lcc_golden import LC_PROD, feat_ctrl_expected
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccFeatCtrlCheckSeq
from seq_lib.sep_sw_reset_seq import (
    SEP_RESET_CTRL_SW_RESET_N,
    SW_RESET_N_RESET_DEFAULT,
)

_MAX_SENSE_CYCLES = 20_000
_SENSE_DONE_MASK = SEP_CPU_CTRL.field_mask("SEP_FUSE_SENSE_STATUS", "sep_fuse_sense_done")
# hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:257-261: the field shows the
# SEP fuse sense status. The polarity comes from the field name sep_fuse_sense_done
# and its reset value 0, so it reads 0 while sensing runs and 1 after sense-done.
_SENSE_RUNNING_FIELD = 0
_SENSE_COMPLETE_FIELD = _SENSE_DONE_MASK
_RESET_SYNC_CYCLES = 32
# hw/sys/sep/doc/lifecycle_controller.adoc: INVALID feature-control profile
# before sensing completes.
_WITHHELD_LC = 0xF
# Fixed disable vectors, so the sensed PROD FEAT_CTRL is a known non-zero word.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF
_SEP_RESET_N = ("sep_reset_n",)
_SEP_RESET_N_PORT = port_index("sep_reset_n")


@pyuvm.test()
class sep_sec_dis_reset_reach_test(sep_base_test):
    """An IC_RESET TDR write reaches SW_RESET_N before fuse sensing finishes."""

    required_evidence = (
        "CHK-TDR-IDLE",
        "CHK-TDR-CAPTURE",
        "CHK-TDR-CTRL",
        "CHK-TDR-RELEASE",
        "CHK-REACH",
        "CHK-SENSE-STATUS-PRE",
        "CHK-FEAT-CLOSED",
        "CHK-TDR-REHOLD",
        "CHK-SENSE-RELEASE",
        "CHK-SENSE-REACH",
        "CHK-SENSE-STATUS-LIVE",
        "CHK-FEAT-SENSED",
    )

    def _require_sense_open(self, label: str) -> None:
        dut = cocotb.top
        assert not self.rd_known(dut.sep_fuse_sense_done_o), (
            f"{label} WINDOW-CLOSED: sense finished before this check. "
            "This is not the contract failing -- rerun; if it repeats, move the check earlier"
        )
        assert self.rd(dut.ext_boot_seq_done_i), (
            f"{label} WINDOW-CLOSED: ext_boot_seq_done_i is 0, so sense is not the only held term"
        )

    def _probes(self) -> tuple[int, int]:
        dut = cocotb.top
        return (
            self.rd_known(dut.sep_cpu_reset_n_o),
            self.rd_known(dut.dbg_sep_reset_n_o),
        )

    async def _wait_probes(self, want: int, label: str) -> None:
        dut = cocotb.top
        for _ in range(_RESET_SYNC_CYCLES):
            await RisingEdge(dut.clk_i)
            self._require_sense_open(label)
            if self._probes() == (want, want):
                return
        cpu_rst, fabric_rst = self._probes()
        raise AssertionError(
            f"{label} FAIL: sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst} "
            f"want {want}/{want} within {_RESET_SYNC_CYCLES} cycles"
        )

    async def _hold_probes(self, want: int, label: str) -> None:
        """Both probes read ``want`` on every edge of the release bound.

        CHK-TDR-RELEASE requires a release within the same bound, so a step
        that released the reset shows inside this window.
        """
        dut = cocotb.top
        for cycle in range(1, _RESET_SYNC_CYCLES + 1):
            await RisingEdge(dut.clk_i)
            self._require_sense_open(label)
            cpu_rst, fabric_rst = self._probes()
            assert (cpu_rst, fabric_rst) == (want, want), (
                f"{label} FAIL: sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst} "
                f"at cycle {cycle} of {_RESET_SYNC_CYCLES}, want {want}/{want} throughout"
            )

    async def _watch_level(self, want: int, updates: int, label: str, action: str) -> int:
        """Both probes read ``want`` on every clk_i edge up to Update-DR number
        ``updates`` from the call. Returns the edges watched.

        The watch ends at the rise of the update strobe. The TDR outputs move on the
        TCK fall after it, so the change that this Update-DR makes is never sampled.
        """
        dut = cocotb.top
        edges = seen = last = 0
        while True:
            await RisingEdge(dut.clk_i)
            update = self.rd_known(dut.jtag_ic_reset_update_en_i)
            seen += int(update == 1 and last == 0)
            last = update
            if seen == updates:
                return edges
            self._require_sense_open(label)
            cpu_rst, fabric_rst = self._probes()
            assert (cpu_rst, fabric_rst) == (want, want), (
                f"{label} FAIL: sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst} "
                f"at edge {edges} before the Update-DR that {action}, want {want}/{want}"
            )
            edges += 1

    async def _wait_sense_release(self, label: str) -> tuple[int, int]:
        """Started while sensing is open: both probes read 0 on every edge before
        sense-done and 1 within the release bound after it. Returns the edges watched
        before sense-done and the edges from sense-done to the release."""
        dut = cocotb.top
        held = 0
        while not self.rd_known(dut.sep_fuse_sense_done_o):
            assert self._probes() == (0, 0), (
                f"{label} FAIL: sep_cpu_reset_n_o/dbg_sep_reset_n_o="
                f"{self._probes()} before sense-done with the TDR override off, want 0/0"
            )
            held += 1
            await RisingEdge(dut.clk_i)
        assert held, f"{label} WINDOW-CLOSED: sense finished before the watch started"
        for cycles in range(1, _RESET_SYNC_CYCLES + 1):
            await RisingEdge(dut.clk_i)
            if self._probes() == (1, 1):
                return held, cycles
        cpu_rst, fabric_rst = self._probes()
        raise AssertionError(
            f"{label} FAIL: after sense-done sep_cpu_reset_n_o={cpu_rst} "
            f"dbg_sep_reset_n_o={fabric_rst} for {_RESET_SYNC_CYCLES} edges, want 1/1"
        )

    def _pins_stay_clear(self, label: str) -> None:
        dut = cocotb.top
        ovrd = self.rd_known(dut.jtag_sep_reset_n_ovrd_i)
        val = self.rd_known(dut.jtag_sep_reset_n_val_i)
        en = self.rd_known(dut.jtag_ic_reset_tdr_en_i)
        assert ovrd == 0 and val == 0 and en == 1, (
            f"{label} FAIL: path is not the TDR "
            f"(jtag_sep_reset_n_ovrd_i={ovrd} jtag_sep_reset_n_val_i={val} tdr_en={en})"
        )

    async def _read_sw_reset(self, label: str) -> int:
        seq = SepAxiAccessSeq(
            "sw_reset_n_reach",
            op=SepAxiOp.READ,
            addr=SEP_RESET_CTRL_SW_RESET_N,
            size=2,
            expected=SW_RESET_N_RESET_DEFAULT,
        )
        await self.start_seq(seq)
        cpu_rst, fabric_rst = self._probes()
        got = seq.rdata & 0xFFFF_FFFF
        assert seq.resp_ok and not seq.timed_out and got == SW_RESET_N_RESET_DEFAULT, (
            f"{label} FAIL: SW_RESET_N @0x{SEP_RESET_CTRL_SW_RESET_N:08x} "
            f"resp_ok={int(seq.resp_ok)} timed_out={int(seq.timed_out)} "
            f"rdata=0x{got:08x} want AXI OKAY 0x{SW_RESET_N_RESET_DEFAULT:08x}"
        )
        assert cpu_rst == 1 and fabric_rst == 1, (
            f"{label} FAIL: probes {cpu_rst}/{fabric_rst} during the OKAY read, want 1/1"
        )
        return got

    async def _read_sense_status(self, name: str) -> tuple[bool, int, str]:
        """One 64-bit read of SEP_FUSE_SENSE_STATUS: (completed with OKAY, the
        ``sep_fuse_sense_done`` field, the log text). A read that does not answer
        within the AXI bound reports ``timed_out=1`` and is not OKAY."""
        seq = SepAxiAccessSeq(
            name,
            op=SepAxiOp.READ,
            addr=SEP_FUSE_SENSE_STATUS,
            length=8,
            size=3,
            allow_ungraded_read_resp=True,
            allow_timeout=True,
        )
        await self.start_seq(seq)
        cpu_rst, fabric_rst = self._probes()
        rdata = seq.rdata & ((1 << 64) - 1)
        field = rdata & _SENSE_DONE_MASK
        msg = (
            f"SEP_FUSE_SENSE_STATUS @0x{SEP_FUSE_SENSE_STATUS:08x} resp={seq.resp_code} "
            f"timed_out={int(seq.timed_out)} rdata=0x{rdata:016x} field=0x{field:x} "
            f"sense_done={self.rd_known(cocotb.top.sep_fuse_sense_done_o)} "
            f"sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst}"
        )
        return not seq.timed_out and seq.resp_code == RESP_OKAY, field, msg

    async def _check_sense_status_pre(self) -> None:
        """CHK-SENSE-STATUS-PRE: SEP_FUSE_SENSE_STATUS read while sensing runs.

        The TDR keeps ``sep_reset_n`` released and no token is presented, so the
        read reaches ``sep_cpu_ctrl`` while the sense is still in progress. The
        ``sep_fuse_sense_done`` field indicates the SEP fuse sense status
        (sep_cpu_ctrl.rdl:257-261), so with sense open it reads 0.
        """
        label = "CHK-SENSE-STATUS-PRE"
        self._require_sense_open(label)
        okay, field, msg = await self._read_sense_status("sense_status_pre")
        self._require_sense_open(label)
        want = _SENSE_RUNNING_FIELD
        assert okay and field == want, (
            f"{label} FAIL: {msg}; want resp=OKAY field=0x{want:x} while sense runs"
        )
        self.logger.info("%s PASS: %s", label, msg)

    async def _check_sense_status_live(self) -> None:
        """CHK-SENSE-STATUS-LIVE: SEP_FUSE_SENSE_STATUS read after sense-done.

        The ``sep_fuse_sense_done`` field indicates the SEP fuse sense status
        (sep_cpu_ctrl.rdl:257-261), so with sense done it reads 1. It shows that the
        read of CHK-SENSE-STATUS-PRE can return a 1.
        """
        label = "CHK-SENSE-STATUS-LIVE"
        okay, field, msg = await self._read_sense_status("sense_status_live")
        want = _SENSE_COMPLETE_FIELD
        assert okay and field == want, (
            f"{label} FAIL: {msg}; want resp=OKAY field=0x{want:x} after sense-done"
        )
        self.logger.info("%s PASS: %s", label, msg)

    async def run_scenario(self) -> None:
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.release_no_cpu_reset()
        self._require_sense_open("CHK-TDR-IDLE")
        cpu_rst, fabric_rst = self._probes()
        assert cpu_rst == 0 and fabric_rst == 0, (
            f"CHK-TDR-IDLE FAIL: probes {cpu_rst}/{fabric_rst} before the TDR, want 0/0"
        )

        tdr = SepIcResetTdr(self.rd_known)
        watch = cocotb.start_soon(self._watch_level(0, 2, "CHK-TDR-RELEASE", "clears reset_enable"))
        await tdr.reset_and_select()
        self._require_sense_open("CHK-TDR-IDLE")
        await self._hold_probes(0, "CHK-TDR-IDLE")
        self._pins_stay_clear("CHK-TDR-IDLE")
        self.logger.info(
            "CHK-TDR-IDLE PASS: TDR selected at its reset value, "
            "sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0 for %d cycles, override pins 0",
            _RESET_SYNC_CYCLES,
        )

        # reset_control first, with reset_enable still at its reset 1, so the
        # mux select does not move on this Update-DR. The next Capture-DR reads
        # the written word back.
        ctrl_word = tdr_word(hold=_SEP_RESET_N)
        captured = await tdr.capture_shift_update(ctrl_word)
        self._require_sense_open("CHK-TDR-CAPTURE")
        idle = IC_RESET_IDLE
        assert captured == idle, (
            f"CHK-TDR-CAPTURE FAIL: shifted-out 0x{captured:x} want 0x{idle:x} "
            "(the TDR reset value)"
        )
        self.logger.info(
            "CHK-TDR-CAPTURE PASS: shifted-out 0x%x (reset_hold and every "
            "reset_enable/reset_control at 1)",
            captured,
        )
        await self._hold_probes(0, "CHK-TDR-CTRL")

        # The shift register now holds a word other than the written one, so only a
        # Capture-DR that loads the updated TDR returns the written word.
        decoy = IC_RESET_IDLE
        shifted_out = await tdr.shift_only(decoy)
        # The shift stage held the written word, so a full shift of the decoy moves
        # that word out and leaves the decoy in its place.
        line = f"shifted_out=0x{shifted_out:x} want 0x{ctrl_word:x} decoy=0x{decoy:x}"
        assert shifted_out == ctrl_word, f"CTRL-MISSING TDR-DECOY-SHIFT: {line}"
        self.logger.info("CTRL-TDR-DECOY-SHIFT seen: %s", line)
        readback = await tdr.capture_shift_update(tdr_word(apply=_SEP_RESET_N))
        held_edges = await watch
        self._require_sense_open("CHK-TDR-CTRL")
        assert decoy != ctrl_word and readback == ctrl_word, (
            f"CHK-TDR-CTRL FAIL: Capture-DR after the reset_control[{_SEP_RESET_N_PORT}]=0 "
            f"Update-DR and a shift of 0x{decoy:x} with no update shifted out "
            f"0x{readback:x}, want the written 0x{ctrl_word:x}"
        )
        self.logger.info(
            "CHK-TDR-CTRL PASS: Update-DR of reset_control[%d]=0 with reset_enable[%d]=1 "
            "leaves sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0 for %d cycles; "
            "after a shift of 0x%x with no update, Capture-DR reads back 0x%x (written 0x%x)",
            _SEP_RESET_N_PORT,
            _SEP_RESET_N_PORT,
            _RESET_SYNC_CYCLES,
            decoy,
            readback,
            ctrl_word,
        )
        self._require_sense_open("CHK-TDR-RELEASE")
        await self._wait_probes(1, "CHK-TDR-RELEASE")
        watch = cocotb.start_soon(
            self._watch_level(1, 1, "CHK-TDR-REHOLD", "restores reset_enable")
        )
        self._pins_stay_clear("CHK-TDR-RELEASE")
        self.logger.info(
            "CHK-TDR-RELEASE PASS: TDR reset_enable[%d]=0 reset_control[%d]=1 "
            "sep_cpu_reset_n_o=1 dbg_sep_reset_n_o=1 sense_done=0, override pins 0 "
            "after 0/0 on %d edges up to the release Update-DR",
            _SEP_RESET_N_PORT,
            _SEP_RESET_N_PORT,
            held_edges,
        )

        got = await self._read_sw_reset("CHK-REACH")
        self._require_sense_open("CHK-REACH")
        self.logger.info(
            "CHK-REACH PASS: SW_RESET_N @0x%08x AXI OKAY rdata=0x%08x "
            "while sense_done=0 and sep_reset_n is released by the TDR",
            SEP_RESET_CTRL_SW_RESET_N,
            got,
        )

        await self._check_sense_status_pre()

        self._require_sense_open("CHK-FEAT-CLOSED")
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        feat = feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=0)
        ctl = SepLccFeatCtrlCheckSeq(feat)
        mark = self.sb_mark()
        await self.start_seq(ctl)
        self._require_sense_open("CHK-FEAT-CLOSED")
        assert sec_dis == 0 and ctl.feat_ctrl == feat, (
            f"CHK-FEAT-CLOSED FAIL: sec_dis={sec_dis} FEAT_CTRL=0x{ctl.feat_ctrl:016x} "
            f"want 0 / 0x{feat:016x}"
        )
        self.assert_sb_judged(mark, "CHK-FEAT-CLOSED")
        self.logger.info(
            "CHK-FEAT-CLOSED PASS: sense_done=0 sec_dis=0 FEAT_CTRL=0x%016x",
            ctl.feat_ctrl,
        )

        await tdr.capture_shift_update(IC_RESET_IDLE)
        released_edges = await watch
        self._require_sense_open("CHK-TDR-REHOLD")
        await self._wait_probes(0, "CHK-TDR-REHOLD")
        self._pins_stay_clear("CHK-TDR-REHOLD")
        self.logger.info(
            "CHK-TDR-REHOLD PASS: TDR reset_enable restored, "
            "sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0 sense_done=0 "
            "after 1/1 on %d edges up to the re-hold Update-DR",
            released_edges,
        )

        release = cocotb.start_soon(self._wait_sense_release("CHK-SENSE-RELEASE"))
        await self.wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES, sram_init=False)
        held, cycles = await release
        self.logger.info(
            "CHK-SENSE-RELEASE PASS: with the TDR override off, sep_cpu_reset_n_o=0 "
            "dbg_sep_reset_n_o=0 on %d edges before sense-done, both 1 %d edges after it",
            held,
            cycles,
        )

        got = await self._read_sw_reset("CHK-SENSE-REACH")
        self.logger.info(
            "CHK-SENSE-REACH PASS: SW_RESET_N @0x%08x AXI OKAY rdata=0x%08x "
            "after sense-done with the TDR override off",
            SEP_RESET_CTRL_SW_RESET_N,
            got,
        )

        await self._check_sense_status_live()

        withheld = feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=0)
        sensed = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, sec_dis=0)
        assert sensed != withheld, (
            f"test bug: sensed PROD golden 0x{sensed:016x} equals the withheld golden, "
            "so CHK-FEAT-SENSED could not tell them apart"
        )
        ctl = SepLccFeatCtrlCheckSeq(sensed)
        mark = self.sb_mark()
        await self.start_seq(ctl)
        assert ctl.feat_ctrl == sensed, (
            f"CHK-FEAT-SENSED FAIL: FEAT_CTRL=0x{ctl.feat_ctrl:016x} after sense-done, "
            f"want the PROD golden 0x{sensed:016x}"
        )
        self.assert_sb_judged(mark, "CHK-FEAT-SENSED")
        self.logger.info(
            "CHK-FEAT-SENSED PASS: after sense-done FEAT_CTRL=0x%016x, the PROD golden; "
            "the same read returned the withheld 0x%016x while sensing was open",
            ctl.feat_ctrl,
            withheld,
        )
