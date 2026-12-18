# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""sep_debug gates the inbound filter: external AXI gets DECERR in PROD and OKAY in PROD_DBG_1.

OCAH provenance: ``sep_lcc_uvm_inbound_filter_gating_test`` checks
lifecycle-controlled inbound-filter gating.

Proves that ``feat_ctrl.sep_debug`` gates the SEP inbound filter:
external AXI is BLOCKED in PROD (sep_debug=0, filter active) and ALLOWED in
PROD_DBG_1 (sep_debug=1, filter bypassed). The allow/refuse rule and the DECERR
response come from the specification, as set out in the contract of
``seq_lib/sep_lcc_inbound_filter_gating_seq.py`` (``lifecycle_controller.adoc``
feature-control-vector-definition for SEP_DBG = FEAT_CTRL[0]; ``fabric.adoc``
sep-traffic-filter-decode for the bypass; ``hw/ip/axi_filter/doc/index.adoc``
axi-traffic-filter-blocked for DECERR):

    eFuse OTP (LC_STATE=PROD) --sense--> LCC --FEAT_CTRL[0]=SEP_DBG-->
        inbound filter bypass --gates--> smn_inbound external AXI

Run mode: ``no_cpu`` with REAL fuse sense (no ``+skip_fuse_sense``). A custom OTP
image with LC_STATE constrained to PROD (random elsewhere, distinct non-zero
SIP_DIS/SYS_DIS so feat_ctrl is non-vacuous) is sensed into the LCC. PROD ->
PROD_DBG_1 is then a single DEMOTE_1 frontdoor CSR write (DEMOTE_LOCK_1=0 at
reset) -- no firmware needed, so the whole flow is CPU-held-off.

Two masters (both real DUT ports, no backdoor):
  * CONTROL = CPU-LSU (``s_axi``, no inbound filter): reads FEAT_CTRL (exact 64-bit
    golden value-check via the scoreboard) and writes DEMOTE_1.
  * EXTERNAL = SMN-inbound (``m_axi``): the filtered path; the probe at FEAT_CTRL
    is blocked (PROD) / allowed (PROD_DBG_1).

Checkers (each logs positive evidence):
  * CHK-PROD-FEAT  FEAT_CTRL == golden(PROD), sep_debug==0 (scoreboard value-check).
  * CHK-PROD-BLOCK external probe blocked with the specific DECERR response
    (resp=3); a timeout is a wedge and fails the test.
  * CHK-DEMOTE-INDEP  DEMOTE_2 alone opens DBG_2 and leaves DBG_1 (and sep_debug)
    closed; the external probe still answers DECERR.
  * CHK-DEMOTE     DEMOTE_1.demote write -> read-back == 1.
  * CHK-DBG-FEAT   FEAT_CTRL == golden(PROD_DBG_1), sep_debug==1 (scoreboard).
  * CHK-DBG-ALLOW  external probe reads BOTH FEAT_CTRL halves OKAY and returns
    the distinctive golden value 0xf000f000_f000f003 (proves the external path
    actually reached the LCC, not merely returned OKAY/all-ones).
  * CHK-IDENTITY   external access follows sep_debug: blocked@0, allowed@1 -- the
    frontdoor (FEAT_CTRL[0]) identity with the filter skip.
  * CHK-NONVAC     both block and allow outcomes observed (the A->B transition is
    real, not a single stuck state).
  * CHK-LCC-HS-READ / CHK-LCC-HS-WRITE  with the filter bypassed, six external
    FEAT_CTRL reads with RREADY held and six DEMOTE writes of the demote bit with
    BREADY held all complete OKAY after the release; the reads return the golden
    and both DEMOTE registers still read demote 1, lock 0 (demote is
    write-1-to-set). CTRL-LCC-HS-RHOLD / -BHOLD show a response waited on the
    held READY.
  * CHK-LCC-HS-WLEAD  a DEMOTE_1 write with AW paused behind W completes OKAY with
    one AW handshake and leaves the register unchanged (AXI IHI 0022 A3.3.1 allows
    W before AW). CTRL-LCC-HS-AWPAUSE shows no AW handshake in the paused window.
  * CHK-DBG-REACH  with the filter bypassed, an external write and read-back of a
    Scratch SRAM word return OKAY and the written value, and the control bus
    reads the same value: the port reaches a unit the connectivity matrix
    connects to it.
  * CHK-DBG-UNREACHABLE with the filter still bypassed, an external read and
    write of the first and last word of the Boot ROM, Reset Ctrl, ICCM, DCCM,
    PIC, AP remap and STEE remap regions each return DECERR, and the refused
    write to SW_RESET_N leaves it unchanged on the control bus. The filter is
    not in the path, so the refusal is the fabric's: ``fabric.adoc``
    [[sep-axi-connectivity]] gives the System Interface initiator no path to
    these units, and ``memory_map.adoc:108-112`` (Units Unreachable from the
    Inbound Port) states that they answer DECERR to any external access.

FEAT_CTRL is read frontdoor against the 64-bit lifecycle golden. A blocked
external read must return DECERR; an allowed external read must return the
LCC's distinctive FEAT_CTRL value. sep_debug is driven deterministically
between probes.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_lcc_golden import (
    DBG1_MASK,
    DBG2_MASK,
    LC_PROD,
    LCC_DEMOTE_1,
    LCC_DEMOTE_2,
    feat_ctrl_expected,
    lc_state_name,
)
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_inbound_filter_rule_seq import ext_read_seq, ext_write_seq
from seq_lib.sep_lcc_inbound_filter_gating_seq import (
    DEMOTE_BIT,
    DEMOTE_LOCK_BIT,
    INBOUND_REACHABLE_SRAM,
    INBOUND_UNREACHABLE,
    LCC_FEAT_CTRL,
    RESP_DECERR,
    SepExtAxiProbeSeq,
    SepLccDemoteSeq,
    SepLccFeatCtrlCheckSeq,
)
from seq_lib.sep_sw_reset_seq import SEP_RESET_CTRL_SW_RESET_N, SW_RESET_N_BIT

_MAX_SENSE_CYCLES = 20_000

# Distinct non-zero disable vectors so the decoded FEAT_CTRL is a non-trivial
# value in BOTH states (guards the golden checks against a vacuous all-zero pass).
# DBG_1 bits 0 (sep_debug) and 1 (chiplet_dbg) are LEFT ENABLED in both
# vectors. Under the per-group decode a PROD demotion only relaxes its debug group to
# honour SIP_DIS|SYS_DIS; it does not force the group open. A vector that
# disables sep_debug would make this test's own property unreachable: DEMOTE_1 would
# be honoured correctly and sep_debug would still read 0. Every other DIS bit stays
# set, so the value remains distinctive rather than all-ones.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0C
_SYS_DIS = 0x00FF_00FF_00FF_00FC

# Handshake leg: requests issued on the external master while its RREADY or
# BREADY is held, more than the two the register block keeps in flight, so
# later requests queue at the block's AXI-Lite port.
_HS_REQUESTS = 6
_HS_FILL_CAP = 2000
_HS_DRAIN_CAP = 20000
# Clocks the external AW channel stays paused after its W is offered.
_HS_W_LEAD = 64

# Distinctive Scratch SRAM pattern for the reachable control: neither zero (the
# power-up fill) nor all-ones.
_SRAM_PATTERN = 0xA5C3_3C5A


@pyuvm.test()
class sep_lcc_uvm_inbound_filter_gating_test(sep_base_test):
    """sep_debug gates the SEP inbound filter: external AXI blocked/allowed."""

    async def _ctl_read(self, addr: int) -> int:
        seq = SepAxiAccessSeq("ctl_rd", op=SepAxiOp.READ, addr=addr, length=4, size=2)
        await self.start_seq(seq)
        assert seq.resp_code == 0 and not seq.timed_out, (
            f"control-bus read 0x{addr:08x} resp={seq.resp_code} timed_out={seq.timed_out}"
        )
        return seq.rdata & 0xFFFF_FFFF

    def _hs_ctrl(self, name: str, seen: bool, line: str) -> None:
        if not seen:
            self.logger.error("CTRL-MISSING %s: %s", name, line)
            raise AssertionError(f"CTRL-MISSING {name}: {line}")
        self.logger.info("CTRL-%s seen: %s", name, line)

    def _hs_chk(self, name: str, ok: bool, line: str) -> None:
        assert ok, f"CHK-{name} FAIL: {line}"
        self.logger.info("CHK-%s PASS: %s", name, line)

    async def _hs_wait(self, evs, what: str) -> None:
        for _ in range(_HS_DRAIN_CAP):
            if all(ev.is_set() for ev in evs):
                return
            await RisingEdge(cocotb.top.clk_i)
        done = sum(1 for ev in evs if ev.is_set())
        raise AssertionError(
            f"GUARD-LCC-HS-LIVE FAIL: {what}: {done}/{len(evs)} completed "
            f"within {_HS_DRAIN_CAP} clocks"
        )

    async def _check_lcc_handshake(self, feat_dbg: int) -> None:
        """CHK-LCC-HS-READ / -WRITE / -WLEAD: the LCC register block under backpressure.

        With the filter bypassed the external master reaches the lifecycle
        controller registers. Six reads with RREADY held and six writes with
        BREADY held exceed the two transactions the register block keeps in
        flight, so requests queue at its AXI-Lite port. Every read returns the
        FEAT_CTRL golden. Every write sets DEMOTE_n.demote, which is already set
        and is write-1-to-set (sep_lifecycle_ctrl.rdl), so the register is
        unchanged: demote reads 1 and lock reads 0.
        """
        drv = self.env.ext_axi_agent.driver.axi.driver
        mon = SepAxiChanMon("m_axi").start()
        hold = SepAxiReadyHold(self, "m_axi")
        exp = {LCC_FEAT_CTRL: feat_dbg & 0xFFFF_FFFF, LCC_FEAT_CTRL + 4: feat_dbg >> 32}
        rd_addrs = [LCC_FEAT_CTRL + 4 * (k % 2) for k in range(_HS_REQUESTS)]
        wr_addrs = [(LCC_DEMOTE_1, LCC_DEMOTE_2)[k % 2] for k in range(_HS_REQUESTS)]
        try:
            # ---- reads with RREADY held ----
            r_wait0 = mon.waiting_clocks("r")
            evs = await self.run_held_response_set(
                mon,
                hold,
                "r",
                lambda: [drv.init_read(a, 4, arid=k, size=2) for k, a in enumerate(rd_addrs)],
                fill_cap=_HS_FILL_CAP,
                queue_clocks=_HS_FILL_CAP // 8,
                drain_cap=_HS_DRAIN_CAP,
                guard="GUARD-LCC-HS-LIVE",
            )
            r_wait = mon.waiting_clocks("r") - r_wait0
            self._hs_ctrl("LCC-HS-RHOLD", r_wait > 0, f"rvalid-without-rready clocks={r_wait}")
            bad = []
            for a, ev in zip(rd_addrs, evs):
                resp = worst_resp(ev.data.resp)
                got = int.from_bytes(bytes(ev.data.data), "little") & 0xFFFF_FFFF
                if resp != 0 or got != exp[a]:
                    bad.append(f"0x{a:08x} resp={resp} read 0x{got:08x} want 0x{exp[a]:08x}")
            self._hs_chk(
                "LCC-HS-READ",
                not bad,
                f"{len(evs)} FEAT_CTRL reads with RREADY held {r_wait} clocks return OKAY "
                f"and the golden" + (": " + "; ".join(bad) if bad else ""),
            )

            # ---- writes with BREADY held ----
            b_wait0 = mon.waiting_clocks("b")
            evs = await self.run_held_response_set(
                mon,
                hold,
                "b",
                lambda: [
                    drv.init_write(a, DEMOTE_BIT.to_bytes(4, "little"), awid=k, size=2)
                    for k, a in enumerate(wr_addrs)
                ],
                fill_cap=_HS_FILL_CAP,
                queue_clocks=_HS_FILL_CAP // 8,
                drain_cap=_HS_DRAIN_CAP,
                guard="GUARD-LCC-HS-LIVE",
            )
            b_wait = mon.waiting_clocks("b") - b_wait0
            self._hs_ctrl("LCC-HS-BHOLD", b_wait > 0, f"bvalid-without-bready clocks={b_wait}")
            bresp = [worst_resp(ev.data.resp) for ev in evs]
            regs = {a: await self._ctl_read(a) for a in (LCC_DEMOTE_1, LCC_DEMOTE_2)}
            want = DEMOTE_BIT
            ok = all(r == 0 for r in bresp) and all(
                v & (DEMOTE_BIT | DEMOTE_LOCK_BIT) == want for v in regs.values()
            )
            self._hs_chk(
                "LCC-HS-WRITE",
                ok,
                f"{len(evs)} DEMOTE writes with BREADY held {b_wait} clocks: bresp={bresp}, "
                + ", ".join(f"0x{a:08x}=0x{v:08x}" for a, v in regs.items())
                + f", want demote|lock=0x{want:x}",
            )

            # ---- W offered before AW ----
            aw = drv.channels["aw_delay"]
            m0 = mon.mark()
            aw.pause = True
            try:
                ev = drv.init_write(LCC_DEMOTE_1, DEMOTE_BIT.to_bytes(4, "little"), awid=0, size=2)
                await ClockCycles(cocotb.top.clk_i, _HS_W_LEAD)
                w_lead, aw_lead = mon.count(m0, "w"), mon.count(m0, "aw")
                self._hs_ctrl(
                    "LCC-HS-AWPAUSE",
                    aw_lead == 0,
                    f"w={w_lead} aw={aw_lead} after {_HS_W_LEAD} clocks",
                )
            finally:
                aw.pause = False
            await self._hs_wait([ev], "W-lead write")
            self.logger.info(
                "INFO-LCC-HS-WLEAD W handshake before AW at the m_axi pins: %s",
                w_lead > 0,
            )
            resp = worst_resp(ev.data.resp)
            aw_n = mon.count(m0, "aw")
            v = await self._ctl_read(LCC_DEMOTE_1)
            self._hs_chk(
                "LCC-HS-WLEAD",
                resp == 0 and aw_n == 1 and v & (DEMOTE_BIT | DEMOTE_LOCK_BIT) == DEMOTE_BIT,
                f"write with AW held {_HS_W_LEAD} clocks behind W: bresp={resp}, aw={aw_n}, "
                f"DEMOTE_1=0x{v:08x}, want demote|lock=0x{DEMOTE_BIT:x}",
            )
        finally:
            hold.release_all()
            drv.channels["aw_delay"].pause = False
            await mon.stop()

    async def _check_dbg_reach(self) -> None:
        """CHK-DBG-REACH / CHK-DBG-UNREACHABLE at sep_debug=1 (filter bypassed)."""
        # ---- CHK-DBG-REACH: a connected unit answers on the same port ----
        wr = ext_write_seq(INBOUND_REACHABLE_SRAM, _SRAM_PATTERN)
        await self.start_ext_seq(wr)
        rd = ext_read_seq(INBOUND_REACHABLE_SRAM)
        await self.start_ext_seq(rd)
        ctl = await self._ctl_read(INBOUND_REACHABLE_SRAM)
        assert (
            wr.resp_code == 0
            and rd.resp_code == 0
            and (rd.rdata & 0xFFFF_FFFF) == _SRAM_PATTERN
            and ctl == _SRAM_PATTERN
        ), (
            f"CHK-DBG-REACH FAIL: external write/read of Scratch SRAM 0x"
            f"{INBOUND_REACHABLE_SRAM:08x} answered wr={wr.resp_code} rd={rd.resp_code} "
            f"rdata=0x{rd.rdata & 0xFFFF_FFFF:08x}, control bus reads 0x{ctl:08x}; "
            f"expected OKAY and 0x{_SRAM_PATTERN:08x}"
        )
        self.logger.info(
            "CHK-DBG-REACH PASS: external write+read of Scratch SRAM 0x%08x OKAY, "
            "0x%08x read back on both the external port and the control bus",
            INBOUND_REACHABLE_SRAM,
            _SRAM_PATTERN,
        )

        # ---- CHK-DBG-UNREACHABLE: units with no inbound path ----
        rst_before = await self._ctl_read(SEP_RESET_CTRL_SW_RESET_N)
        # Toggle the OTBN reset bit: a write that lands moves the readback.
        rst_poke = rst_before ^ (1 << SW_RESET_N_BIT["otbn"])
        fails: list[str] = []
        for unit, addr in INBOUND_UNREACHABLE:
            rd = ext_read_seq(addr)
            await self.start_ext_seq(rd)
            wdata = rst_poke if addr == SEP_RESET_CTRL_SW_RESET_N else _SRAM_PATTERN
            wr = ext_write_seq(addr, wdata)
            await self.start_ext_seq(wr)
            self.logger.info(
                "INFO-INBOUND-UNREACHABLE %s 0x%08x: read resp=%d rdata=0x%08x, write resp=%d",
                unit,
                addr,
                rd.resp_code,
                rd.rdata & 0xFFFF_FFFF,
                wr.resp_code,
            )
            if rd.resp_code != RESP_DECERR or rd.timed_out:
                fails.append(f"{unit} read 0x{addr:08x} resp={rd.resp_code}")
            if wr.resp_code != RESP_DECERR or wr.timed_out:
                fails.append(f"{unit} write 0x{addr:08x} resp={wr.resp_code}")
        rst_after = await self._ctl_read(SEP_RESET_CTRL_SW_RESET_N)
        if rst_after != rst_before:
            fails.append(
                f"refused external write moved SW_RESET_N 0x{rst_before:08x}->0x{rst_after:08x}"
            )
        assert not fails, (
            "CHK-DBG-UNREACHABLE FAIL: with the inbound filter bypassed, the SMN inbound "
            "port must get DECERR at every unit fabric.adoc [[sep-axi-connectivity]] "
            "does not connect to it (memory_map.adoc:108-112): " + "; ".join(fails)
        )
        self.logger.info(
            "CHK-DBG-UNREACHABLE PASS: %d external reads and %d writes over %d units "
            "(%s) returned DECERR with the filter bypassed; SW_RESET_N held 0x%08x",
            len(INBOUND_UNREACHABLE),
            len(INBOUND_UNREACHABLE),
            len({u for u, _a in INBOUND_UNREACHABLE}),
            ", ".join(dict.fromkeys(u for u, _a in INBOUND_UNREACHABLE)),
            rst_before,
        )

    async def run_scenario(self) -> None:
        # Real-sense a PROD OTP image (random elsewhere, pinned disable vectors).
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        assert image.lc_raw() == LC_PROD, "test bug: image LC_STATE is not PROD"
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        # Every scoreboard judgment from here on backs the closing PASS line.
        scenario_mark = self.sb_mark()
        self.logger.info(
            "sensed OTP LC_STATE=%s; SIP_DIS=0x%016x SYS_DIS=0x%016x",
            lc_state_name(image.lc_raw()),
            _SIP_DIS,
            _SYS_DIS,
        )

        # security_disable asserts only after a SEC_DIS token match, which this
        # no-token PROD flow never performs; the golden takes the observed value and
        # the exact 64-bit FEAT_CTRL compare below guards it.
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1

        # ---- PROD: sep_debug=0, inbound filter active -> external blocked ----
        feat_prod = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=sec_dis)
        ctl_prod = SepLccFeatCtrlCheckSeq(feat_prod)
        mark = self.sb_mark()
        await self.start_seq(ctl_prod)
        self.assert_sb_judged(mark, "CHK-PROD-FEAT")
        assert ctl_prod.feat_ctrl == feat_prod, (
            f"CHK-PROD-FEAT FAIL: FEAT_CTRL=0x{ctl_prod.feat_ctrl:016x} "
            f"!= golden 0x{feat_prod:016x}"
        )
        assert ctl_prod.sep_debug == 0, (
            f"PROD sep_debug must be 0, got {ctl_prod.sep_debug} "
            f"(FEAT_CTRL=0x{ctl_prod.feat_ctrl:016x})"
        )
        self.logger.info(
            "CHK-PROD-FEAT PASS: FEAT_CTRL=0x%016x == golden, sep_debug=0",
            ctl_prod.feat_ctrl,
        )

        # allow_timeout=False: a blocked access must return DECERR, the response
        # the specification assigns to a blocked transaction (axi_filter
        # index.adoc, axi-traffic-filter-blocked) -- not a timeout (a wedge) and
        # not SLVERR. A timeout raises in the driver and fails the test.
        probe_prod = SepExtAxiProbeSeq(LCC_FEAT_CTRL)
        await self.start_ext_seq(probe_prod)
        assert not probe_prod.resp_ok, (
            f"PROD: external AXI must be BLOCKED but got OKAY rdata=0x{probe_prod.rdata:08x}"
        )
        assert probe_prod.resp_code == RESP_DECERR, (
            f"PROD: external AXI must be blocked with DECERR (resp={RESP_DECERR}), "
            f"got resp={probe_prod.resp_code} (timed_out={probe_prod.timed_out})"
        )
        self.logger.info(
            "CHK-PROD-BLOCK PASS: external AXI @0x%08x blocked with DECERR (resp=%d)",
            LCC_FEAT_CTRL,
            probe_prod.resp_code,
        )

        # ---- CHK-DEMOTE-INDEP: DEMOTE_2 alone must open DBG_2 and NOT DBG_1 ----
        #
        # DEMOTE_1 acts only on DBG_1 [23:0] and DEMOTE_2 only on DBG_2 [47:24]. The
        # demote field is onwrite=woset (sep_lifecycle_ctrl.rdl), so DEMOTE_2 must be
        # written first to show one group opening without the other. sep_debug is in
        # DBG_1, so it stays 0 and the external port stays blocked.
        demote2 = SepLccDemoteSeq(group=2)
        mark = self.sb_mark()
        await self.start_seq(demote2)
        self.assert_sb_judged(mark, "CHK-DEMOTE-INDEP DEMOTE_2 readback")
        assert demote2.demote == 1, f"DEMOTE_2.demote read back {demote2.demote}, expected 1"

        feat_d2 = feat_ctrl_expected(
            LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, demote_2=1, sec_dis=sec_dis
        )
        ctl_d2 = SepLccFeatCtrlCheckSeq(feat_d2)
        mark = self.sb_mark()
        await self.start_seq(ctl_d2)
        self.assert_sb_judged(mark, "CHK-DEMOTE-INDEP")
        assert ctl_d2.sep_debug == 0, (
            f"DEMOTE_2 alone must NOT open sep_debug (a DBG_1 bit), got "
            f"{ctl_d2.sep_debug} (FEAT_CTRL=0x{ctl_d2.feat_ctrl:016x}) -- the two demote "
            f"registers are not independent"
        )
        assert (ctl_d2.feat_ctrl & DBG1_MASK) == 0, (
            f"DEMOTE_2 alone opened DBG_1 bits [23:0]=0x{ctl_d2.feat_ctrl & DBG1_MASK:06x}, "
            f"expected 0 -- demotion is not per-group"
        )
        assert ctl_d2.feat_ctrl & DBG2_MASK, (
            f"DEMOTE_2 did not open any DBG_2 bit [47:24]=0x"
            f"{(ctl_d2.feat_ctrl & DBG2_MASK) >> 24:06x} -- the write had no effect"
        )
        self.logger.info(
            "CHK-DEMOTE-INDEP PASS: DEMOTE_2 alone opened DBG_2 and left DBG_1 closed "
            "(sep_debug=0), so the two demote registers act per-group"
        )

        probe_d2 = SepExtAxiProbeSeq(LCC_FEAT_CTRL)
        await self.start_ext_seq(probe_d2)
        assert probe_d2.resp_code == RESP_DECERR, (
            f"DEMOTE_2 alone must leave the inbound filter active (sep_debug=0), but the "
            f"external probe returned resp={probe_d2.resp_code}"
        )
        self.logger.info(
            "CHK-DEMOTE-INDEP PASS: external AXI still DECERR under DEMOTE_2 alone "
            "(filter follows DBG_1, not DBG_2)"
        )

        # ---- flip PROD -> PROD_DBG_1 via DEMOTE_1 ----
        demote = SepLccDemoteSeq(group=1)
        mark = self.sb_mark()
        await self.start_seq(demote)
        self.assert_sb_judged(mark, "CHK-DEMOTE")
        assert demote.demote == 1, f"DEMOTE_1.demote read back {demote.demote}, expected 1"
        self.logger.info("CHK-DEMOTE PASS: DEMOTE_1.demote write -> read-back == 1")

        # ---- PROD_DBG_1: sep_debug=1, inbound filter skipped -> external allowed ----
        # demote_2 stays 1: the field is write-once-set, so the golden must carry both.
        feat_dbg = feat_ctrl_expected(
            LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=1, demote_2=1, sec_dis=sec_dis
        )
        ctl_dbg = SepLccFeatCtrlCheckSeq(feat_dbg)
        mark = self.sb_mark()
        await self.start_seq(ctl_dbg)
        self.assert_sb_judged(mark, "CHK-DBG-FEAT")
        assert ctl_dbg.feat_ctrl == feat_dbg, (
            f"CHK-DBG-FEAT FAIL: FEAT_CTRL=0x{ctl_dbg.feat_ctrl:016x} != golden 0x{feat_dbg:016x}"
        )
        assert ctl_dbg.sep_debug == 1, (
            f"PROD_DBG_1 sep_debug must be 1, got {ctl_dbg.sep_debug} "
            f"(FEAT_CTRL=0x{ctl_dbg.feat_ctrl:016x})"
        )
        self.logger.info(
            "CHK-DBG-FEAT PASS: FEAT_CTRL=0x%016x == golden, sep_debug=1",
            ctl_dbg.feat_ctrl,
        )

        # Read both FEAT_CTRL halves over the external master. Only the lo word is
        # graded as the distinctive value: it is ~(SIP_DIS|SYS_DIS) over both debug
        # groups = 0xf000f003 -- neither all-ones nor zero, so a dummy responder or
        # any unrelated OKAY slave fails it, and matching it proves the external
        # read actually reached the LCC FEAT_CTRL register. The hi word carries part
        # of DBG_2 and Function, and is compared to the same golden.
        exp_lo = feat_dbg & 0xFFFF_FFFF
        exp_hi = (feat_dbg >> 32) & 0xFFFF_FFFF
        probe_lo = SepExtAxiProbeSeq(LCC_FEAT_CTRL)
        await self.start_ext_seq(probe_lo)
        probe_hi = SepExtAxiProbeSeq(LCC_FEAT_CTRL + 4)
        await self.start_ext_seq(probe_hi)
        assert probe_lo.resp_ok and probe_hi.resp_ok, (
            "PROD_DBG_1: external AXI must be ALLOWED but was blocked "
            f"(lo resp={probe_lo.resp_code} timed_out={probe_lo.timed_out}; "
            f"hi resp={probe_hi.resp_code} timed_out={probe_hi.timed_out})"
        )
        assert probe_lo.rdata == exp_lo and probe_hi.rdata == exp_hi, (
            f"PROD_DBG_1 external FEAT_CTRL read=0x{probe_hi.rdata:08x}_{probe_lo.rdata:08x} "
            f"!= control/golden 0x{exp_hi:08x}_{exp_lo:08x} (external path did not reach the LCC)"
        )
        self.logger.info(
            "CHK-DBG-ALLOW PASS: external AXI OKAY, FEAT_CTRL=0x%08x_%08x == golden "
            "(lo word 0x%08x is distinctive -> external read reached the LCC)",
            probe_hi.rdata,
            probe_lo.rdata,
            exp_lo,
        )

        await self._check_lcc_handshake(feat_dbg)
        await self._check_dbg_reach()

        # ---- SEP_DBG identity + non-vacuity ----
        assert (not probe_prod.resp_ok) and probe_lo.resp_ok, (
            "CHK-NONVAC: did not observe BOTH a blocked (PROD, DECERR) and an "
            "allowed (PROD_DBG_1, OKAY) external access"
        )
        self.logger.info(
            # The evidence is the external access flipping from DECERR to OKAY
            # across the sep_debug change, a behavioural claim; no internal
            # filter net is sampled.
            "CHK-IDENTITY PASS: external inbound access follows feat_ctrl.sep_debug "
            "(blocked@sep_debug=0 -> allowed@sep_debug=1)"
        )
        self.logger.info("CHK-NONVAC PASS: PROD blocked + PROD_DBG_1 allowed both observed")
        self.assert_sb_judged(scenario_mark, "SEP LCC inbound-filter-gating")
        self.logger.info("SEP LCC inbound-filter-gating test PASS")
