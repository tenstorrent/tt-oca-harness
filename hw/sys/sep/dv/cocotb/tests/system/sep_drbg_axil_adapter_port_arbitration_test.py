# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every legal AW/W/AR ordering at a drbg_axil64_lane_adapter port.

Run mode: no_cpu with +skip_fuse_sense. AW, W and AR are independent AXI channels
(IHI 0022 A3.3). In idle the adapter accepts each write half independently
until that half is pending, and accepts a read only when neither write half
is pending. Both accesses must retire under every ordering.

The fabric-driven leaves (`sep_drbg_axil_concurrent_*`) reach the DUT's own
adapters but can present only one of the three orderings -- the crossbar
delivers W a cycle after AW and re-serializes to that order whatever the
master does, which `CHK-CONCURRENT-CAL` measures on both sides. This leaf
drives a TB-owned second instance of the same module at its port, so all
three orderings are presentable to the cycle, and the vehicle's own reset
keeps cells independent.

Division of labour: this leaf grades the module's arbitration,
the fabric-driven leaves grade the SEP integration. Neither substitutes for
the other, and this one does not claim the integration.

CHK-PORT-ANCHOR: a plain read of the live CSRNG lane answers OKAY before the
vehicle is touched. This proves that the DUT lane is out of reset, and it gives
the scoreboard (fed from the AXI agent) a transaction, without which the
scoreboard refuses a pass.

CHK-PORT-CONTROL: a lone write, a lone read, and a write whose AW and W are
separated by the same gap the overlap cells use, all retire and answer OKAY.
The gapped leg is what excludes the channel separation itself as the cause of
an overlap-cell failure; without it that exclusion would rest on reading the
RTL. Both halves matter: an access the adapter rejects as unsupported is
answered SLVERR straight out of ST_IDLE with nothing forwarded, and retires
just as promptly as a real one, so the response code is what shows the
forwarding leg is alive. Without the controls every ordering would report as
stalled on a broken driver.

CHK-PORT-STIM: the ordering the port actually presented, read off
`tbadp_chan_o`, not the offsets requested. In `aw-then-ar` and `w-then-ar` the
cell must also reach the half-committed state: a cycle with AR valid, one write
half handshaken and the other pending. A cell that misses either is a stimulus
failure and is reported as one, not scored as coverage.

CHK-PORT-PROGRESS: both accesses retire -- BVALID and RVALID both seen.
The check is a bounded cycle count plus the longest run of
held-valids-with-no-ready, so a hang that `ASSERT_KNOWN` would miss still
fails the leaf.

The legs below drive the port from this module, one cycle at a time: inputs
change on the falling edge of `clk_i` and every pin is sampled after
`ReadOnly`.

CHK-PORT-LANE: seeded 4-byte-aligned addresses over the full 32-bit space and
seeded 64-bit write data, each address with its complement and each data word
with its complement, in both lanes. Every write answers OKAY and every read
answers OKAY with the downstream word in the lane address bit [2] selects and
zero in the other lane (hw/ip/drbg/doc/architecture.adoc:81-84, 88).

CHK-PORT-HOLD: on each of those accesses RREADY or BREADY is held low for a
seeded number of cycles after VALID. VALID stays high and the response stays
unchanged until the handshake (AMBA IHI 0022 A3.2.1).

CHK-PORT-PENDING: a second AW presented while the first AW is pending, and a
second W presented while the first W is pending. The second half is not
accepted until the first write's other half has been accepted
(architecture.adoc:90), and both writes answer OKAY. CTRL-PORT-PENDING-REACH
counts the idle cycles in which the second half was valid and refused.

CHK-PORT-RESET-QUIET and CHK-PORT-RESET-RECOVER: the vehicle reset is asserted
in the one cycle the adapter is in each of read-request, read-wait,
write-request and write-wait. CTRL-PORT-RESET-REACH names the cycle from the
forwarded valids and the channel readys. While reset is low the adapter drives
RVALID, BVALID and its forwarded valids low (AMBA IHI 0022 A3.1.2). After
release, an access of the same kind answers OKAY with the right lane data. The
fate of the aborted access is logged as INFO-PORT-RESET-ABORT: no source states
it.

CHK-PORT-DS-RESP, CHK-PORT-DS-DATA and CHK-PORT-DS-STALL: the AXI-Lite-32
responder behind the vehicle answers OKAY, DECERR, SLVERR and OKAY in turn to
one write and one read each, with seeded read data, seeded AxPROT on the
64-bit request, and seeded READY stalls on the forwarded request (AW and W
READY both low; AR READY low). A forwarded access returns the downstream response
(architecture.adoc:88): each write answers the BRESP and each read the RRESP
the responder gave, and an OKAY read returns the responder word in the lane
address bit [2] selects with zero in the other lane (architecture.adoc:83-84).
The forwarded request stays valid, with its AxPROT unchanged, in every stalled
cycle and leaves after the one cycle its READYs are high (AMBA IHI 0022
A3.2.1; one downstream slot, architecture.adoc:89). CTRL-PORT-DS-REACH names
the READY mask of each forwarded-request cycle. No source states the AxPROT
of the forwarded request or the read data of an error read:
INFO-PORT-DS-PROT and INFO-PORT-DS-ERRDATA log them. One write each runs with
only AW READY low and with only W READY low. The bench responder takes a
write only when AW and W handshake in the same cycle, so these cells grade
nothing: INFO-PORT-DS-SPLIT logs the READY mask of each forwarded-request
cycle, the AW and W handshakes, whether a response came and its code.

"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import axi_lane_strobe
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_axi_concurrent_rw_seq import LANE_ADDRS
from seq_lib.sep_drbg_adapter_port_seq import (
    AR_READY,
    AR_VALID,
    AW_READY,
    AW_VALID,
    GAP_CYCLES,
    ORDER_NAMES,
    PORT_ORDERS,
    READY_BITS,
    RESP_OKAY,
    RETIRE_TIMEOUT_CYCLES,
    W_READY,
    W_VALID,
    AdapterPortVehicle,
)

# AXI SLVERR, the adapter's own reject code (architecture.adoc:87).
RESP_SLVERR = 2
# AXI DECERR, answered only by the vehicle's downstream responder here.
RESP_DECERR = 3

# The word the vehicle's 32-bit responder returns on every read
# (hw/sys/sep/dv/tb/tb_top.sv, the `tbadp_rsp32` responder). It is TB stimulus:
# a forwarded read returns it in the selected lane (architecture.adoc:83-84, 88).
RESPONDER_RDATA = 0xA5A5_1234

ADDR_ALIGNED_MASK = 0xFFFF_FFFC
DATA64_MASK = (1 << 64) - 1

# Upper bound of the seeded RREADY/BREADY hold, in cycles.
MAX_READY_HOLD = 8

# Cycles from the start of an aborted access to the state the reset targets. A
# request leaves idle on its first edge, so each target state lies within a
# few cycles.
RESET_REACH_CYCLES = 16
RESET_HOLD_CYCLES = 3
# Cycles watched after reset release, with RREADY and BREADY high, before the
# recovery access starts.
RESET_QUIET_CYCLES = 8

# (target state, access kind). The four states that last one cycle each with
# the always-ready responder behind the vehicle.
RESET_TARGETS = (
    ("read_req", "read"),
    ("read_wait", "read"),
    ("write_req", "write"),
    ("write_wait", "write"),
)

# Downstream codes in turn: each RRESP and BRESP bit goes 0 -> 1 -> 0. EXOKAY
# is not legal: no master here issues an exclusive access.
DS_CODES = (RESP_OKAY, RESP_DECERR, RESP_SLVERR, RESP_OKAY)
# READY stall masks of the downstream responder (tbadp32_ready_stall_i: bit 0
# AW READY, bit 1 W READY, bit 2 AR READY low), one per forwarded-request cycle
# before the cycle with every READY high.
DS_STALLS = {"write": (0b011,), "read": (0b100, 0b100)}
# Split write stalls: one of AW READY and W READY low. The bench responder
# takes a write only on a joint AW and W handshake, so these cells are logged
# (INFO-PORT-DS-SPLIT) and never graded.
DS_SPLIT_STALLS = (0b001, 0b010)
# tbadp_fwd_o bit of the forwarded request of each kind.
DS_FWD_BIT = {"write": 0b01, "read": 0b10}
DS_MON_CYCLES = RETIRE_TIMEOUT_CYCLES + 16


@pyuvm.test()
class sep_drbg_axil_adapter_port_arbitration_test(sep_base_test):
    """Under all three AW/W/AR orderings at the lane adapter's port, both accesses retire."""

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()

        # Anchor on the real DUT before touching the vehicle. Two reasons:
        # the scoreboard is fed from the AXI agent and a leaf that drove only
        # the TB vehicle would end with no positive evidence and could never
        # report a pass; and it confirms the DUT lane this module is
        # instantiated for is actually alive, so a green result here cannot
        # come from a design that never came out of reset.
        anchor = SepAxiAccessSeq(
            "tbadp_anchor_read",
            op=SepAxiOp.READ,
            addr=LANE_ADDRS["csrng"][0],
            length=4,
            size=2,
        )
        await self.start_seq(anchor)
        assert anchor.resp_code == RESP_OKAY, (
            f"CHK-PORT-ANCHOR FAIL: a plain read of the live CSRNG lane at "
            f"0x{LANE_ADDRS['csrng'][0]:08x} answered resp={anchor.resp_code}; "
            f"the DUT is not up, so nothing this leaf observes on the vehicle "
            f"would say anything about the design"
        )
        self.logger.info(
            "CHK-PORT-ANCHOR PASS: live CSRNG lane read 0x%08x = 0x%x (OKAY)",
            LANE_ADDRS["csrng"][0],
            anchor.rdata & 0xFFFFFFFF,
        )

        veh = AdapterPortVehicle()

        # Control first: a lone write and a lone read must retire. A vehicle
        # that cannot complete an access on its own would report every
        # ordering as stalled and imitate the defect exactly, so the stall
        # cells below are only evidence once this passes.
        ctl = await veh.run_control()
        for half, obs in ctl.items():
            assert not obs["x_cycles"], (
                f"CHK-PORT-CONTROL FAIL: the lone {half} saw X or Z on the adapter port "
                f"channel probe ({veh.summary(obs)}), so its handshakes are not known"
            )
            assert obs["retired"], (
                f"CHK-PORT-CONTROL FAIL: the lone {half} did not retire at the "
                f"adapter port ({veh.summary(obs)}); with no channel overlap "
                f"nothing gates it, so the vehicle or the responder behind the "
                f"adapter is broken and the overlap cells below would prove "
                f"nothing"
            )
        # Retiring is not enough. An access the adapter rejects as unsupported
        # is answered SLVERR out of ST_IDLE with nothing forwarded, and retires
        # just as promptly -- so a control that only watched the valid would
        # accept a dead forwarding path. The response code is what separates
        # them, and OKAY can only come from the far side.
        for half, key in (
            ("write", "b_resp"),
            ("read", "r_resp"),
            ("gapped-write", "b_resp"),
        ):
            assert ctl[half][key] == RESP_OKAY, (
                f"CHK-PORT-CONTROL FAIL: the lone {half} retired with "
                f"resp={ctl[half][key]}, not OKAY ({veh.summary(ctl[half])}); "
                f"the adapter answered from its own reject path instead of "
                f"forwarding, so this control does not show the forwarding leg "
                f"is alive and the overlap cells below would prove nothing"
            )
        self.logger.info(
            "CHK-PORT-CONTROL PASS: lone write retired (%s); lone read retired "
            "(%s); gapped write, AW then W %d cycles later and no AR, retired "
            "(%s) -- so the channel separation the overlap cells use is not "
            "itself what stalls them",
            veh.summary(ctl["write"]),
            veh.summary(ctl["read"]),
            GAP_CYCLES,
            veh.summary(ctl["gapped-write"]),
        )

        fails: list[str] = []
        stim_fails: list[str] = []
        covered: list[str] = []
        arbitration_covered: list[str] = []

        for order, aw_off, w_off, ar_off in PORT_ORDERS:
            obs = await veh.run_order(order, aw_off, w_off, ar_off)
            summary = veh.summary(obs)

            if obs["presented"] != order or obs["x_cycles"]:
                stim_fails.append(
                    f"[{order}] port presented {obs['presented']} with "
                    f"{obs['x_cycles']} X/Z cycles for offsets "
                    f"aw+{aw_off} w+{w_off} ar+{ar_off}; {summary}"
                )
                self.logger.error("CHK-PORT-STIM FAIL: %s", stim_fails[-1])
                continue
            self.logger.info("CHK-PORT-STIM OK: %s presented at the port; %s", order, summary)

            if not obs["retired"]:
                fails.append(
                    f"[{order}] the write and/or the read did not retire within "
                    f"the bound: the port held its valids for "
                    f"{obs['max_stall_run']} consecutive cycles with aw_ready, "
                    f"w_ready and ar_ready ALL low, so no channel could retire "
                    f"and neither side may deassert VALID (AMBA IHI 0022 "
                    f"A3.2.1); {summary}"
                )
                self.logger.error("CHK-PORT-PROGRESS FAIL: %s", fails[-1])
                continue
            if obs["b_resp"] != RESP_OKAY or obs["r_resp"] != RESP_OKAY:
                fails.append(
                    f"[{order}] both accesses retired but a response was not "
                    f"OKAY (b_resp={obs['b_resp']} r_resp={obs['r_resp']}); "
                    f"{summary}"
                )
                self.logger.error("CHK-PORT-PROGRESS FAIL: %s", fails[-1])
                continue

            hs = obs["hs"]
            if any(hs[ch] is None for ch in ("aw", "w", "ar")):
                fails.append(
                    f"[{order}] response retired without all three recorded handshakes; {summary}"
                )
                self.logger.error("CHK-PORT-ARBITRATION FAIL: %s", fails[-1])
                continue
            # The rule in every ordering: AR is never accepted while one write
            # half has handshaken and the other is still pending, i.e. in the
            # cycles after the first write handshake up to the second.
            first_w, last_w = min(hs["aw"], hs["w"]), max(hs["aw"], hs["w"])
            if first_w < hs["ar"] <= last_w:
                fails.append(
                    f"[{order}] AR handshook at cycle {hs['ar']} while a write half "
                    f"was pending (AW={hs['aw']} W={hs['w']}); {summary}"
                )
                self.logger.error("CHK-PORT-ARBITRATION FAIL: %s", fails[-1])
                continue
            if order not in ("aw-then-ar", "w-then-ar"):
                arbitration_covered.append(order)
                self.logger.info(
                    "CHK-PORT-ARBITRATION OK: %s accepted no AR while a write half was "
                    "pending (AW=%d W=%d AR=%d)",
                    order,
                    hs["aw"],
                    hs["w"],
                    hs["ar"],
                )
            if order in ("aw-then-ar", "w-then-ar"):
                # The cell grades the half-committed state: AR valid while one
                # write half has handshaken and the other is still pending. That
                # state spans cycles first_w+1 .. last_w, so it exists only if
                # the halves handshook in different cycles and AR went valid by
                # last_w. A cell that never reached it is a stimulus miss.
                if not (first_w < last_w and obs["valid"]["ar"] <= last_w):
                    stim_fails.append(
                        f"[{order}] the half-committed state was not reached: "
                        f"AR valid at cycle {obs['valid']['ar']}, write halves "
                        f"handshook at AW={hs['aw']} W={hs['w']}, so no cycle "
                        f"had AR valid with one half accepted and the other "
                        f"pending; {summary}"
                    )
                    self.logger.error("CHK-PORT-STIM FAIL: %s", stim_fails[-1])
                    continue
                self.logger.info(
                    "CHK-PORT-STIM OK: %s reached the half-committed state "
                    "(AR valid=%d, first write half hs=%d, second hs=%d)",
                    order,
                    obs["valid"]["ar"],
                    first_w,
                    last_w,
                )
                # AR arrives while the leading half is pending and must wait
                # for both.
                if hs["ar"] <= max(hs["aw"], hs["w"]):
                    fails.append(
                        f"[{order}] AR handshook at cycle {hs['ar']} before both "
                        f"write halves were accepted (AW={hs['aw']} W={hs['w']}); "
                        f"{summary}"
                    )
                    self.logger.error("CHK-PORT-ARBITRATION FAIL: %s", fails[-1])
                    continue
                arbitration_covered.append(order)
                self.logger.info(
                    "CHK-PORT-ARBITRATION OK: %s held AR until both write halves "
                    "handshook (AW=%d W=%d AR=%d)",
                    order,
                    hs["aw"],
                    hs["w"],
                    hs["ar"],
                )

            covered.append(order)
            self.logger.info(
                "CHK-PORT-PROGRESS OK: %s retired both accesses with OKAY; %s",
                order,
                summary,
            )

        # A stimulus miss is reported before a DUT verdict: a cell that never
        # presented its ordering says nothing about the arbitration either way,
        # and must not be absorbed into a pass or a fail.
        assert not stim_fails, (
            f"CHK-PORT-STIM FAIL: {len(stim_fails)} ordering(s) were not "
            f"presented at the port, so the arbitration contract was not "
            f"exercised for them: {'; '.join(stim_fails)}"
        )
        self.logger.info(
            "CHK-PORT-STIM PASS: all %d ordering(s) presented at the port: %s; "
            "aw-then-ar and w-then-ar reached the half-committed state",
            len(ORDER_NAMES),
            ", ".join(ORDER_NAMES),
        )

        if fails:
            raise AssertionError(
                f"CHK-PORT-PROGRESS FAIL: {len(fails)} of {len(ORDER_NAMES)} "
                f"legal channel ordering(s) stalled the adapter or answered "
                f"non-OKAY: {'; '.join(fails)}"
            )
        assert len(covered) == len(ORDER_NAMES), (
            f"CHK-PORT-PROGRESS FAIL: covered {len(covered)} of "
            f"{len(ORDER_NAMES)} ordering(s): {covered}"
        )
        assert set(arbitration_covered) == set(ORDER_NAMES), (
            "CHK-PORT-ARBITRATION FAIL: read-acceptance ordering covered "
            f"{arbitration_covered}, expected every ordering {list(ORDER_NAMES)}"
        )
        self.logger.info(
            "CHK-PORT-ARBITRATION PASS: no AR accepted while a write half was pending in "
            "%s; in aw-then-ar and w-then-ar AR followed both write-half handshakes",
            ", ".join(ORDER_NAMES),
        )
        self.logger.info(
            "CHK-PORT-PROGRESS PASS: %d/%d ordering(s) retired both accesses with OKAY (%s)",
            len(covered),
            len(ORDER_NAMES),
            ", ".join(covered),
        )

        await self._run_seeded_legs(veh)

    async def _run_seeded_legs(self, veh: AdapterPortVehicle) -> None:
        rng = SepSeededRng(self.random_seed())
        addr = rng.getrandbits(32) & ADDR_ALIGNED_MASK
        data = rng.getrandbits(64)
        # Each value with its complement drives every address bit above [1:0]
        # and every data bit to both 1 and 0 on every seed.
        addrs = (addr, addr ^ ADDR_ALIGNED_MASK)
        data_words = (data, data ^ DATA64_MASK)
        self.logger.info(
            "INFO-PORT-RAND: seed=%d addr=0x%08x/0x%08x data=0x%016x/0x%016x",
            self.random_seed(),
            addrs[0],
            addrs[1],
            data_words[0],
            data_words[1],
        )
        await self._lane_leg(veh, rng, addrs, data_words)
        await self._pending_leg(veh, rng)
        await self._reset_leg(veh, rng)
        await self._downstream_leg(veh, rng)

    async def _lane_leg(
        self,
        veh: AdapterPortVehicle,
        rng: SepSeededRng,
        addrs: tuple[int, int],
        data_words: tuple[int, int],
    ) -> None:
        # architecture.adoc:81-82 (write forwarded), :83-84 (read lane, other
        # lane zero), :88 (the downstream response, OKAY from the responder).
        accesses = [("write", a, d) for a in addrs for d in data_words]
        accesses += [("read", a, None) for a in addrs]
        holds = []
        for kind, a, dt in accesses:
            hold = rng.randrange(1, MAX_READY_HOLD + 1)
            holds.append(hold)
            if kind == "write":
                obs = await self._run_cell(
                    veh, aw=[(0, a)], w=[(0, dt, axi_lane_strobe(a))], hold=hold
                )
                what = f"write addr=0x{a:08x} data=0x{dt:016x}"
                ch = "b"
            else:
                obs = await self._run_cell(veh, ar=[(0, a)], hold=hold)
                what = f"read addr=0x{a:08x}"
                ch = "r"
            if not obs["done"]:
                raise AssertionError(
                    f"CHK-PORT-LANE FAIL: {what} did not retire within "
                    f"{RETIRE_TIMEOUT_CYCLES} cycles; {self._cell_summary(obs)}"
                )
            resp = obs[ch][0]["payload"][0]
            if resp != RESP_OKAY:
                raise AssertionError(
                    f"CHK-PORT-LANE FAIL: {what} answered resp={resp}, expected "
                    f"{RESP_OKAY}: an aligned single-lane access is forwarded and "
                    f"returns the downstream response; {self._cell_summary(obs)}"
                )
            lane_txt = ""
            if kind == "read":
                rdata = obs["r"][0]["payload"][1]
                exp = self._lane_rdata(a)
                if rdata != exp:
                    raise AssertionError(
                        f"CHK-PORT-LANE FAIL: {what} returned RDATA=0x{rdata:016x}, "
                        f"expected 0x{exp:016x}: the downstream word in the lane "
                        f"address bit [2] selects and zero in the other lane"
                    )
                lane_txt = f" RDATA=0x{rdata:016x}"
            self.logger.info("CHK-PORT-LANE OK: %s answered resp=%d%s", what, resp, lane_txt)
            self._check_hold(obs, ch, hold, what)
        self.logger.info(
            "CHK-PORT-LANE PASS: %d writes (each address with each data word) and "
            "%d reads at 0x%08x and 0x%08x answered OKAY, reads in the lane address "
            "bit [2] selects with the other lane zero",
            len(addrs) * len(data_words),
            len(addrs),
            addrs[0],
            addrs[1],
        )
        self.logger.info(
            "CHK-PORT-HOLD PASS: %d responses held their VALID and payload through "
            "seeded READY-low holds %s",
            len(accesses),
            holds,
        )

    def _check_hold(self, obs: dict, ch: str, hold: int, what: str) -> None:
        """AMBA IHI 0022 A3.2.1: VALID stays high, and the payload stable, until the handshake."""
        last = obs[ch][0]
        held = last["held"]
        ref = last["payload"]
        if obs["dropped"] or len(held) != hold or any(p != ref for p in held):
            raise AssertionError(
                f"CHK-PORT-HOLD FAIL: {what}: {ch.upper()}READY held low for {hold} "
                f"cycle(s); held samples {held}, handshake sample {last['payload']}, "
                f"dropped={obs['dropped']}; VALID must stay high and the response "
                f"unchanged until the handshake"
            )
        self.logger.info(
            "CHK-PORT-HOLD OK: %s: %sVALID high for %d cycle(s) with %sREADY low, "
            "response %s unchanged at the handshake",
            what,
            ch.upper(),
            hold,
            ch.upper(),
            last["payload"],
        )

    async def _pending_leg(self, veh: AdapterPortVehicle, rng: SepSeededRng) -> None:
        # architecture.adoc:90: a write half is accepted when that half is not
        # already pending. The leading half's second beat is presented right
        # after the first beat's handshake and held; the trailing half arrives
        # GAP_CYCLES later.
        for name, lead, trail in (("aw-aw-then-w", "aw", "w"), ("w-w-then-aw", "w", "aw")):
            a = [rng.getrandbits(32) & ADDR_ALIGNED_MASK for _ in range(2)]
            dt = [rng.getrandbits(64) for _ in range(2)]
            offs = {lead: (0, 0), trail: (GAP_CYCLES, GAP_CYCLES)}
            obs = await self._run_cell(
                veh,
                aw=[(offs["aw"][i], a[i]) for i in range(2)],
                w=[(offs["w"][i], dt[i], axi_lane_strobe(a[i])) for i in range(2)],
            )
            what = f"[{name}] addr=0x{a[0]:08x},0x{a[1]:08x}"
            if not obs["done"]:
                raise AssertionError(
                    f"CHK-PORT-PENDING FAIL: {what}: the two writes did not retire "
                    f"within {RETIRE_TIMEOUT_CYCLES} cycles; {self._cell_summary(obs)}"
                )
            refused = obs[f"{lead}_refused_idle"]
            if refused == 0:
                raise AssertionError(
                    f"CTRL-PORT-PENDING-REACH FAIL: {what}: no idle cycle had the "
                    f"second {lead.upper()} valid while the first was pending, so "
                    f"the case was not presented; {self._cell_summary(obs)}"
                )
            self.logger.info(
                "CTRL-PORT-PENDING-REACH OK: %s: second %s valid and refused in %d idle cycle(s)",
                what,
                lead.upper(),
                refused,
            )
            lead2, trail1 = obs["hs"][lead][1], obs["hs"][trail][0]
            if not lead2 > trail1:
                raise AssertionError(
                    f"CHK-PORT-PENDING FAIL: {what}: second {lead.upper()} handshook "
                    f"at cycle {lead2}, first {trail.upper()} at {trail1}; the second "
                    f"{lead.upper()} must wait until the first is no longer pending"
                )
            resps = [b["payload"][0] for b in obs["b"]]
            if resps != [RESP_OKAY, RESP_OKAY]:
                raise AssertionError(
                    f"CHK-PORT-PENDING FAIL: {what}: write responses {resps}, "
                    f"expected two of {RESP_OKAY}; {self._cell_summary(obs)}"
                )
            self.logger.info(
                "CHK-PORT-PENDING OK: %s: second %s handshook at cycle %d after the "
                "first %s at %d; responses %s",
                what,
                lead.upper(),
                lead2,
                trail.upper(),
                trail1,
                resps,
            )
            # Whether the second half may be accepted while the first write
            # still holds the downstream slot is not stated (architecture.adoc:89-90).
            self.logger.info(
                "INFO-PORT-PENDING-SLOT: %s: first write BVALID handshake at cycle %d, "
                "second %s handshake at cycle %d chk=CHK-PORT-PENDING",
                what,
                obs["b"][0]["cycle"],
                lead.upper(),
                lead2,
            )
        self.logger.info(
            "CHK-PORT-PENDING PASS: aw-aw-then-w and w-w-then-aw held the second "
            "write half until the first was no longer pending, and both writes "
            "answered OKAY"
        )

    async def _reset_leg(self, veh: AdapterPortVehicle, rng: SepSeededRng) -> None:
        quiet_graded: list[str] = []
        for target, kind in RESET_TARGETS:
            a = rng.getrandbits(32) & ADDR_ALIGNED_MASK
            dt = rng.getrandbits(64)
            ab = await self._abort_at(veh, target, kind, a, dt)
            pre = ab["pre"]
            self.logger.info(
                "CTRL-PORT-RESET-REACH OK: %s %s addr=0x%08x: reset asserted in the "
                "cycle whose sample shows fwd=0b%s chan=0b%s r_valid=%d b_valid=%d "
                "(states seen %s)",
                target,
                kind,
                a,
                format(pre["fwd"], "02b"),
                format(pre["chan"], "06b"),
                pre["r_valid"],
                pre["b_valid"],
                "->".join(ab["trace"]),
            )
            # AMBA IHI 0022 A3.1.2: during reset a slave interface drives RVALID
            # and BVALID low and a master interface drives its request valids low.
            quiet = all(
                s["r_valid"] == 0 and s["b_valid"] == 0 and s["fwd"] == 0 for s in ab["in_reset"]
            )
            if not quiet:
                raise AssertionError(
                    f"CHK-PORT-RESET-QUIET FAIL: {target}: samples while reset is low "
                    f"{[(s['r_valid'], s['b_valid'], s['fwd']) for s in ab['in_reset']]} "
                    f"as (r_valid, b_valid, fwd); all must be 0"
                )
            # The check can fail only where a valid was high in the cycle the
            # reset asserted; elsewhere the samples are logged, not graded.
            live = bool(pre["fwd"] or pre["r_valid"] or pre["b_valid"])
            if live:
                quiet_graded.append(target)
            self.logger.info(
                "CHK-PORT-RESET-QUIET %s: %s: RVALID, BVALID and the forwarded "
                "valids low in all %d samples while reset is low",
                "OK" if live else "not graded (no valid high at reset)",
                target,
                len(ab["in_reset"]),
            )
            after = ab["after"]
            self.logger.info(
                "INFO-PORT-RESET-ABORT: %s: in %d cycles after release with READY "
                "high, r_valid seen %d, b_valid seen %d, forwarded valids seen %d; "
                "readys (AR, W, AW) at the end 0b%s",
                target,
                len(after),
                sum(s["r_valid"] for s in after),
                sum(s["b_valid"] for s in after),
                sum(1 for s in after if s["fwd"]),
                format((after[-1]["chan"] & READY_BITS) >> 3, "03b"),
            )
            ra = rng.getrandbits(32) & ADDR_ALIGNED_MASK
            if kind == "read":
                obs = await self._run_cell(veh, ar=[(0, ra)], fresh=False)
                what, ch = f"read addr=0x{ra:08x}", "r"
            else:
                rdt = rng.getrandbits(64)
                obs = await self._run_cell(
                    veh, aw=[(0, ra)], w=[(0, rdt, axi_lane_strobe(ra))], fresh=False
                )
                what, ch = f"write addr=0x{ra:08x} data=0x{rdt:016x}", "b"
            if not obs["done"]:
                raise AssertionError(
                    f"CHK-PORT-RESET-RECOVER FAIL: {target}: the {what} after release "
                    f"did not retire within {RETIRE_TIMEOUT_CYCLES} cycles; "
                    f"{self._cell_summary(obs)}"
                )
            resp = obs[ch][0]["payload"][0]
            lane_txt = ""
            ok = resp == RESP_OKAY
            if kind == "read":
                rdata = obs["r"][0]["payload"][1]
                ok = ok and rdata == self._lane_rdata(ra)
                lane_txt = f" RDATA=0x{rdata:016x} (expected 0x{self._lane_rdata(ra):016x})"
            if not ok:
                raise AssertionError(
                    f"CHK-PORT-RESET-RECOVER FAIL: {target}: the {what} after release "
                    f"answered resp={resp} (expected {RESP_OKAY}){lane_txt}"
                )
            self.logger.info(
                "CHK-PORT-RESET-RECOVER OK: %s: the %s after release answered resp=%d%s",
                target,
                what,
                resp,
                lane_txt,
            )
        names = ", ".join(t for t, _k in RESET_TARGETS)
        if not quiet_graded:
            raise AssertionError(
                "CHK-PORT-RESET-QUIET FAIL: no reset target had a valid high when "
                "the reset asserted, so no target graded the check"
            )
        self.logger.info(
            "CHK-PORT-RESET-QUIET PASS: reset in %s drove RVALID, BVALID and the "
            "forwarded valids low (graded on %d of %d targets)",
            ", ".join(quiet_graded),
            len(quiet_graded),
            len(RESET_TARGETS),
        )
        self.logger.info(
            "CHK-PORT-RESET-RECOVER PASS: after reset in %s the next access of the "
            "same kind answered OKAY with the right lane data",
            names,
        )

    async def _downstream_leg(self, veh: AdapterPortVehicle, rng: SepSeededRng) -> None:
        d = veh.dut
        prot = rng.getrandbits(3)
        word = rng.getrandbits(32)
        self.logger.info(
            "INFO-PORT-DS-RAND: AxPROT=0b%s/0b%s downstream word=0x%08x/0x%08x codes=%s",
            format(prot, "03b"),
            format(prot ^ 0b111, "03b"),
            word,
            word ^ 0xFFFF_FFFF,
            list(DS_CODES),
        )
        graded = {"resp": 0, "data": 0, "stall": 0}
        for i, code in enumerate(DS_CODES):
            # Each value alternates with its complement, so every AxPROT and
            # read-data bit goes to 1 and back to 0 on every seed.
            p = prot ^ (0b111 * (i & 1))
            wd = word ^ (0xFFFF_FFFF * (i & 1))
            for kind in ("write", "read"):
                lane = (i + (kind == "read")) & 1
                a = (rng.getrandbits(32) & ADDR_ALIGNED_MASK & ~0x4) | (lane << 2)
                stalls = DS_STALLS[kind]
                d.tbadp_aw_prot_i.value = p
                d.tbadp_ar_prot_i.value = p
                d.tbadp32_bresp_i.value = code
                d.tbadp32_rresp_i.value = code
                d.tbadp32_rdata_en_i.value = 1
                d.tbadp32_rdata_i.value = wd
                d.tbadp32_ready_stall_i.value = stalls[0]
                mon = cocotb.start_soon(self._ds_monitor(kind, stalls))
                if kind == "write":
                    dt = rng.getrandbits(64)
                    obs = await self._run_cell(veh, aw=[(0, a)], w=[(0, dt, axi_lane_strobe(a))])
                    what, ch = f"write addr=0x{a:08x} data=0x{dt:016x}", "b"
                else:
                    obs = await self._run_cell(veh, ar=[(0, a)])
                    what, ch = f"read addr=0x{a:08x}", "r"
                await FallingEdge(d.clk_i)
                reqs = take_handshake(mon)
                self._ds_idle(d)
                what = f"{what} AxPROT=0b{p:03b} downstream code={code}"
                self._ds_check(kind, what, obs, reqs, DS_STALLS[kind], p)
                graded["stall"] += 1
                resp = obs[ch][0]["payload"][0]
                exp = code
                if resp != exp:
                    raise AssertionError(
                        f"CHK-PORT-DS-RESP FAIL: {what} answered resp={resp}, expected "
                        f"{exp}: a forwarded access returns the downstream response; "
                        f"{self._cell_summary(obs)}"
                    )
                graded["resp"] += 1
                lane_txt = ""
                if kind == "read":
                    rdata = obs["r"][0]["payload"][1]
                    exp_data = wd << (32 * lane)
                    if code == RESP_OKAY:
                        if rdata != exp_data:
                            raise AssertionError(
                                f"CHK-PORT-DS-DATA FAIL: {what} returned RDATA=0x{rdata:016x}, "
                                f"expected 0x{exp_data:016x}: the downstream word in the "
                                f"lane address bit [2] selects and zero in the other lane"
                            )
                        graded["data"] += 1
                        lane_txt = f" RDATA=0x{rdata:016x}"
                    else:
                        self.logger.info(
                            "INFO-PORT-DS-ERRDATA: %s: RDATA=0x%016x (downstream word "
                            "0x%08x in lane %d would read 0x%016x)",
                            what,
                            rdata,
                            wd,
                            lane,
                            wd << (32 * lane),
                        )
                self.logger.info("CHK-PORT-DS-RESP OK: %s answered resp=%d%s", what, resp, lane_txt)
        self._ds_idle(d)
        await self._ds_split_cells(veh, rng, prot, word)
        self.logger.info(
            "CHK-PORT-DS-RESP PASS: %d forwarded accesses answered the downstream "
            "code (OKAY, DECERR, SLVERR, OKAY for each kind)",
            graded["resp"],
        )
        self.logger.info(
            "CHK-PORT-DS-DATA PASS: %d OKAY reads returned the downstream word 0x%08x "
            "or its complement in the lane address bit [2] selects, other lane zero",
            graded["data"],
            word,
        )
        self.logger.info(
            "CHK-PORT-DS-STALL PASS: %d forwarded requests stayed valid with AxPROT "
            "unchanged through every READY stall and left after the handshake cycle",
            graded["stall"],
        )

    async def _ds_split_cells(
        self, veh: AdapterPortVehicle, rng: SepSeededRng, prot: int, word: int
    ) -> None:
        """One write per split READY mask; logs what the adapter forwards, grades nothing."""
        d = veh.dut
        for stall in DS_SPLIT_STALLS:
            a = rng.getrandbits(32) & ADDR_ALIGNED_MASK
            dt = rng.getrandbits(64)
            d.tbadp_aw_prot_i.value = prot
            d.tbadp32_rdata_i.value = word
            d.tbadp32_ready_stall_i.value = stall
            mon = cocotb.start_soon(self._ds_monitor("write", (stall,)))
            obs = await self._run_cell(veh, aw=[(0, a)], w=[(0, dt, axi_lane_strobe(a))])
            await FallingEdge(d.clk_i)
            reqs = take_handshake(mon) or []
            self._ds_idle(d)
            b = obs["b"][0]["payload"][0] if obs["b"] else None
            self.logger.info(
                "INFO-PORT-DS-SPLIT: write addr=0x%08x with %s READY low: forwarded-request "
                "READY masks %s, AW handshakes %d, W handshakes %d, retired=%s, BRESP=%s",
                a,
                "AW" if stall == 0b001 else "W",
                [format(m, "03b") for m, _p in reqs],
                len(obs["hs"]["aw"]),
                len(obs["hs"]["w"]),
                obs["done"],
                "none" if b is None else b,
            )

    def _ds_check(
        self,
        kind: str,
        what: str,
        obs: dict,
        reqs: list | None,
        stalls: tuple,
        prot: int,
    ) -> None:
        """Grade the forwarded request of one downstream cell (AMBA IHI 0022 A3.2.1)."""
        if not obs["done"] or reqs is None:
            raise AssertionError(
                f"CHK-PORT-DS-STALL FAIL: {what} did not retire within "
                f"{RETIRE_TIMEOUT_CYCLES} cycles (forwarded cycles {reqs}); "
                f"{self._cell_summary(obs)}"
            )
        masks = [m for m, _p in reqs]
        want_masks = list(stalls) + [0]
        if masks != want_masks:
            raise AssertionError(
                f"CTRL-PORT-DS-REACH FAIL: {what}: READY masks in the forwarded-request "
                f"cycles {[format(m, '03b') for m in masks]}, expected "
                f"{[format(m, '03b') for m in want_masks]}"
            )
        self.logger.info(
            "CTRL-PORT-DS-REACH OK: %s: forwarded-request cycles carried READY stall "
            "masks %s, then all READYs high",
            what,
            [format(m, "03b") for m in stalls],
        )
        n_exp = len(stalls) + 1
        prots = {pr for _m, pr in reqs}
        if len(reqs) != n_exp or len(prots) != 1:
            raise AssertionError(
                f"CHK-PORT-DS-STALL FAIL: {what}: forwarded request valid for "
                f"{len(reqs)} cycle(s), expected {n_exp} ({len(stalls)} stalled and the "
                f"handshake cycle); forwarded AxPROT values {sorted(prots)}"
            )
        fwd_prot = prots.pop()
        fwd_prot = (fwd_prot >> 3) if kind == "read" else (fwd_prot & 0b111)
        self.logger.info(
            "CHK-PORT-DS-STALL OK: %s: forwarded request valid for %d cycle(s), AxPROT steady",
            what,
            len(reqs),
        )
        self.logger.info(
            "INFO-PORT-DS-PROT: %s: issued AxPROT=0b%s, forwarded AxPROT=0b%s",
            what,
            format(prot, "03b"),
            format(fwd_prot, "03b"),
        )

    async def _ds_monitor(self, kind: str, stalls: tuple) -> list:
        """READY mask and {ar.prot, aw.prot} of each cycle the forwarded request is valid.

        Forwarded-request cycle ``k`` carries ``stalls[k]``, or 0 once the list
        is spent: the mask is driven on the falling edge inside that cycle, so
        it is the READY mask at the rising edge that ends it.
        """
        d = cocotb.top
        bit = DS_FWD_BIT[kind]
        reqs: list = []
        for _ in range(DS_MON_CYCLES):
            await RisingEdge(d.clk_i)
            await ReadOnly()
            if self.rd(d.tbadp_fwd_o) & bit:
                k = len(reqs)
                mask = stalls[k] if k < len(stalls) else 0
                reqs.append((mask, self.rd(d.tbadp_fwd_prot_o)))
                await FallingEdge(d.clk_i)
                d.tbadp32_ready_stall_i.value = mask
            elif reqs:
                return reqs
        return reqs

    @staticmethod
    def _ds_idle(d) -> None:
        """Return the responder controls and request AxPROT to their defaults."""
        for pin in (
            "tbadp_aw_prot_i",
            "tbadp_ar_prot_i",
            "tbadp32_ready_stall_i",
            "tbadp32_bresp_i",
            "tbadp32_rresp_i",
            "tbadp32_rdata_en_i",
            "tbadp32_rdata_i",
        ):
            getattr(d, pin).value = 0

    async def _abort_at(
        self,
        veh: AdapterPortVehicle,
        target: str,
        kind: str,
        addr: int,
        data: int,
    ) -> dict:
        """Start one access and assert the vehicle reset mid-cycle in ``target``."""
        d = veh.dut
        await veh.reset()
        await FallingEdge(d.clk_i)
        if kind == "read":
            d.tbadp_ar_addr_i.value = addr
            d.tbadp_ar_valid_i.value = 1
        else:
            d.tbadp_aw_addr_i.value = addr
            d.tbadp_w_data_i.value = data
            d.tbadp_w_strb_i.value = axi_lane_strobe(addr)
            d.tbadp_aw_valid_i.value = 1
            d.tbadp_w_valid_i.value = 1
        trace: list[str] = []
        prev = "idle"
        pre = None
        for _ in range(RESET_REACH_CYCLES):
            await RisingEdge(d.clk_i)
            await ReadOnly()
            s = self._sample()
            state = self._port_state(s, prev)
            trace.append(state)
            if state == target:
                pre = s
                break
            prev = state
            await FallingEdge(d.clk_i)
            if state != "idle":
                self._drop_valids(d)
        if pre is None:
            self._drop_valids(d)
            raise AssertionError(
                f"CTRL-PORT-RESET-REACH FAIL: the {kind} never showed the {target} "
                f"signature within {RESET_REACH_CYCLES} cycles; states seen {trace}"
            )
        await FallingEdge(d.clk_i)
        d.tbadp_rst_ni_i.value = 0
        self._drop_valids(d)
        await ReadOnly()
        in_reset = [self._sample()]
        for _ in range(RESET_HOLD_CYCLES):
            await RisingEdge(d.clk_i)
            await ReadOnly()
            in_reset.append(self._sample())
        await FallingEdge(d.clk_i)
        d.tbadp_rst_ni_i.value = 1
        after = []
        for _ in range(RESET_QUIET_CYCLES):
            await RisingEdge(d.clk_i)
            await ReadOnly()
            after.append(self._sample())
        await RisingEdge(d.clk_i)
        return {"pre": pre, "trace": trace, "in_reset": in_reset, "after": after}

    @staticmethod
    def _port_state(s: dict, prev: str) -> str:
        """Name the adapter state from its pins: forwarded valids, response valids, readys.

        ``tbadp_fwd_o`` is {forwarded ARVALID, forwarded AWVALID | WVALID}. A
        cycle with every channel ready low and nothing valid, right after a
        request cycle, is that request's wait cycle.
        """
        if s["fwd"] & 0b10:
            return "read_req"
        if s["fwd"] & 0b01:
            return "write_req"
        if s["r_valid"]:
            return "read_resp"
        if s["b_valid"]:
            return "write_resp"
        if not s["chan"] & READY_BITS:
            return {"read_req": "read_wait", "write_req": "write_wait"}.get(prev, "busy")
        return "idle"

    def _sample(self) -> dict:
        d = cocotb.top
        return {
            "chan": self.rd(d.tbadp_chan_o),
            "fwd": self.rd(d.tbadp_fwd_o),
            "b_valid": self.rd(d.tbadp_b_valid_o),
            "r_valid": self.rd(d.tbadp_r_valid_o),
            "b_resp": self.rd(d.tbadp_b_resp_o),
            "r_resp": self.rd(d.tbadp_r_resp_o),
            "r_data": self.rd(d.tbadp_r_data_o),
        }

    @staticmethod
    def _drop_valids(d) -> None:
        d.tbadp_aw_valid_i.value = 0
        d.tbadp_w_valid_i.value = 0
        d.tbadp_ar_valid_i.value = 0

    @staticmethod
    def _lane_rdata(addr: int) -> int:
        lane = (addr >> 2) & 1
        return RESPONDER_RDATA << (32 * lane)

    @staticmethod
    def _cell_summary(obs: dict) -> str:
        return f"hs={obs['hs']} b={obs['b']} r={obs['r']} dropped={obs['dropped']}"

    async def _run_cell(
        self,
        veh: AdapterPortVehicle,
        *,
        aw: list = (),
        w: list = (),
        ar: list = (),
        hold: int = 0,
        fresh: bool = True,
    ) -> dict:
        """Drive queued beats at the vehicle port; never raises.

        ``aw`` holds (offset, addr), ``w`` (offset, data, strb), ``ar``
        (offset, addr). A beat goes valid at its offset, or right after the
        previous beat on its channel handshakes if that is later, and stays
        valid until its own handshake. RREADY and BREADY stay low for ``hold``
        cycles of each response's VALID. ``fresh`` resets the vehicle first.
        """
        d = veh.dut
        if fresh:
            await veh.reset()
        queues = {"aw": list(aw), "w": list(w), "ar": list(ar)}
        want = {"b": min(len(aw), len(w)), "r": len(ar)}
        obs: dict = {
            "hs": {"aw": [], "w": [], "ar": []},
            "b": [],
            "r": [],
            "dropped": [],
            "aw_refused_idle": 0,
            "w_refused_idle": 0,
            "done": False,
        }
        held: dict = {"b": [], "r": []}
        for cyc in range(RETIRE_TIMEOUT_CYCLES):
            await FallingEdge(d.clk_i)
            heads = {ch: q[0] if q and q[0][0] <= cyc else None for ch, q in queues.items()}
            d.tbadp_aw_valid_i.value = int(heads["aw"] is not None)
            if heads["aw"] is not None:
                d.tbadp_aw_addr_i.value = heads["aw"][1]
            d.tbadp_w_valid_i.value = int(heads["w"] is not None)
            if heads["w"] is not None:
                d.tbadp_w_data_i.value = heads["w"][1]
                d.tbadp_w_strb_i.value = heads["w"][2]
            d.tbadp_ar_valid_i.value = int(heads["ar"] is not None)
            if heads["ar"] is not None:
                d.tbadp_ar_addr_i.value = heads["ar"][1]
            d.tbadp_b_ready_i.value = int(len(held["b"]) >= hold)
            d.tbadp_r_ready_i.value = int(len(held["r"]) >= hold)
            await ReadOnly()
            s = self._sample()
            chan = s["chan"]
            for ch, vbit, rbit in (
                ("aw", AW_VALID, AW_READY),
                ("w", W_VALID, W_READY),
                ("ar", AR_VALID, AR_READY),
            ):
                if heads[ch] is not None and chan & vbit and chan & rbit:
                    obs["hs"][ch].append(cyc)
                    queues[ch].pop(0)
            # Idle with one write half pending: that half's ready is low and
            # the other half's ready is high (busy states hold all readys low).
            if chan & AW_VALID and not chan & AW_READY and chan & W_READY:
                obs["aw_refused_idle"] += 1
            if chan & W_VALID and not chan & W_READY and chan & AW_READY:
                obs["w_refused_idle"] += 1
            for ch, payload in (("b", (s["b_resp"],)), ("r", (s["r_resp"], s["r_data"]))):
                if s[f"{ch}_valid"]:
                    if len(held[ch]) >= hold:
                        obs[ch].append({"cycle": cyc, "payload": payload, "held": held[ch]})
                        held[ch] = []
                    else:
                        held[ch].append(payload)
                elif held[ch]:
                    obs["dropped"].append(
                        f"{ch.upper()}VALID fell at cycle {cyc} after {len(held[ch])} held cycle(s)"
                    )
                    held[ch] = []
            await RisingEdge(d.clk_i)
            if (
                not any(queues.values())
                and len(obs["b"]) >= want["b"]
                and len(obs["r"]) >= want["r"]
            ):
                obs["done"] = True
                break
        await FallingEdge(d.clk_i)
        self._drop_valids(d)
        d.tbadp_b_ready_i.value = 1
        d.tbadp_r_ready_i.value = 1
        return obs
