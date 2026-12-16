# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The drain state of the SEP host isolate units, on the SEP=1 wrapper.

Bring-up, the aperture and the system-bus transport are those of
``smu_sep_reset_inflight_test``: TEST_DEV posture, the SEP debug module's system bus writes
SW_RESET_N, ``ext_in`` carries the reads into the crypto windows.

``hw/sys/sep/doc/reset_controller.adoc`` (software reset sequence): a 0 bit makes the domain
request isolation; "Each isolate unit drains its accepted transactions, then reports isolated";
"Once all of the domain's paths report isolated, the domain's reset asserts"; new transactions
on an isolated path complete SLVERR with read data 0x1501A7ED in each 32-bit word; the 1 write
releases reset and isolation together.

``smu_sep_reset_inflight_test`` does not reach that drain state: with RREADY held low its reads
leave the unit before the 0 write (plan card 214). Here RREADY stays high and eight reads per
domain are kept outstanding without a gap while the 0 write travels over the debug bus, so the
isolation request rises with reads accepted by the unit and not yet answered.

Observed, all under ``smu_scope`` and sampled once per ``clk_smu_i`` (the SEP runs on it):

* the domain's host bit of the Reset Controller isolation request, its host and Key Manager
  bits of the isolation acknowledge, and its bit of the sequenced reset (ports of
  ``sep_reset_ctrl``);
* the read-pending counter of the domain's host isolate unit. This is an implementation fact,
  not a specified interface (``pending_ar_q`` of ``axi_lite_isolate`` and, for Adams Bridge,
  ``axi_isolate``); it is what tells the drain state from the isolating state.

S1  SETUP: aperture, egress filter, SW_RESET_N precondition read, then the scratch-SRAM zeroing
    wait of ``smu_sep_reset_inflight_test`` S2.
S2  DRAIN, per domain (OTBN, AES, HMAC, KMAC, Adams Bridge): eight reads kept outstanding; the
    system-bus 0 write; each read stream stops after its third isolation response;
    SW_RESET_N read back; the 1 write; SW_RESET_N read back; one fresh read.
    GUARD-ISODRAIN-REACHED is a stimulus guard, not a DUT requirement: the counter is above
    zero on the first sample with the request high, and it rose while the reads ran. The
    guard line logs how many samples from the launch of the 0 write to the request rise had
    the counter above zero.
    CHK-ISODRAIN-HOLD: on every sample from the request rise to the first sample with the
    counter at zero, the host acknowledge is 0 and the sequenced reset is 1.
    CHK-ISODRAIN-ORDER: the host acknowledge, then both acknowledges, then the reset: the
    reset is first seen low no earlier than the first sample with both acknowledges high.
    CHK-ISODRAIN-RESP: every read completes OKAY or SLVERR; every OKAY read returns the data
    of the first OKAY read of the cell; within one stream no OKAY follows an SLVERR; an SLVERR
    read carries the isolation word in its high word, and in its low word either the isolation
    word or, for OTBN, AES, HMAC and KMAC and on the first SLVERR of a stream only, the low
    word of the OKAY data. The host path of those four narrows a 64-bit read to two 32-bit
    reads before the unit (an implementation fact), so the two word reads of one read can
    meet the unit on either side of the isolation: read from that structure, the low word
    is then drained and the high word is a new transaction. The run cannot show it: the
    register at the read address reads 0x00000000 in those four domains, so the low word
    of the second form is 0x00000000 and a zero lane looks the same. The Adams Bridge path
    has no width conversion ahead of its unit, so the second form fails there. The
    document does not state the response of such a read at ``ext_in``; the leaf logs the
    count as OBS-ISODRAIN-SPLIT and does not compare it. Last term: the answers with data
    seen at ``ext_in`` from the request rise on are at least the counter at the rise, in the
    unit of that counter. For OTBN, AES, HMAC and KMAC the counter counts word reads, so
    the answers are twice the OKAY R handshakes plus the split reads. The Adams Bridge
    counter counts whole reads, so the answers are the OKAY R handshakes. The term is
    necessary, not sufficient: reads that left the unit before the rise are also handed
    over after it.
    CHK-ISODRAIN-RELEASE: SW_RESET_N reads back with the bit 0 and then 1; after the 1 write
    the request and the host acknowledge are 0 and the reset is 1; the fresh read is OKAY.
    The Key Manager stays in its software reset (SW_RESET_N bit 0 at its reset value 0), and
    the Key Manager domain isolates its path to every engine, so the Key Manager path
    acknowledge of each domain is 1 before, through and after its cell (logged with the
    guard). The domain's reset therefore waits on the host path alone in this leaf.
S3  TIMEOUT: every wait is bounded and logged with its bound, the cycles used and its last
    state; the sites per kind are compared with the step list. An expired wait on the
    ``ext_in`` side of a cell (a level, the streams, the fresh read) is recorded and the cell
    is still graded, so a read lost to an early reset fails HOLD by name; the expiry itself
    fails CHK-ISODRAIN-TIMEOUT-PATHS.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_sep_isolate_drain_test --target compile_smu_chiplet
"""

from __future__ import annotations

from collections import Counter

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, with_timeout
from ocah_axi_vip import RESP_OKAY, RESP_SLVERR, resp_name

from seq_lib.smu_compose_helpers import hier, sample
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import smu_dtp_sep_dm_dmi_test_seq
from seq_lib.smu_sep_reset_inflight_test_seq import (
    DOMAINS,
    EXT_IN_BOUND,
    ISO_PENDING_PATH,
    ISO_REQ_FIELDS,
    ISO_REQ_PATH,
    ISO_WORD,
    RESET_LEVEL_BOUND,
    SRAM_ZERO_MARGIN,
    SRAM_ZERO_WORDS,
    SWRST_FIELD_MASK,
    SWRST_LOCAL,
    SWRST_POR,
    _hex_lanes,
    _site_plan,
    smu_sep_reset_inflight_test_seq,
)
from seq_lib.smu_tb_pins import smu_scope

# Ports of sep_reset_ctrl next to the isolation request: the per-path acknowledge (same layout
# as the request, sep_pkg::sep_crypto_isolate_t) and the sequenced resets
# (sep_pkg::sep_sw_rst_t, whose bit order is that of SW_RESET_N).
_RESET_CTRL = ISO_REQ_PATH.rsplit(".", 1)[0]
ISO_ACK_PATH = f"{_RESET_CTRL}.sep_crypto_isolated_i"
GATED_RST_PATH = f"{_RESET_CTRL}.sep_crypto_gated_rst_no"

# Eight read streams, one ARID each; none is used by smu_sep_reset_inflight_test.
PUMP_IDS = tuple(range(0x28, 0x30))
# Reads a stream still issues after its first isolation response.
PUMP_AFTER_ISO = 2
# OKAY reads the streams must have completed, with the unit's counter seen above zero, before
# the 0 write is started.
PUMP_WARM_READS = 2 * len(PUMP_IDS)
PUMP_WARM_BOUND = 4000
# A stream that never sees an isolation response stops here: the cell then fails its checks.
PUMP_MAX_READS = 4000
RELEASE_BOUND = 4000
# Domains whose host path narrows a 64-bit read to two 32-bit reads before the isolate unit
# (axi_dw_converter and axi_to_axi_lite in sep_crypto_axi_interconnect); only there can one
# read have a word on either side of the isolation. Adams Bridge has a 64-bit unit.
SPLIT_DOMAINS = ("otbn", "aes", "hmac", "kmac")
FENCE = ("SETUP", "DRAIN")
CELL_SITES = Counter(sba_busy=4, ext_in=1, pump=1, level=3)


def _bit(field: str) -> int:
    return len(ISO_REQ_FIELDS) - 1 - ISO_REQ_FIELDS.index(field)


class smu_sep_isolate_drain_test_seq(smu_sep_reset_inflight_test_seq):
    """SW_RESET_N written with reads accepted by the domain's host isolate unit and unanswered."""

    def __init__(self, test) -> None:
        super().__init__(test)
        self.trace: list[tuple[int, int, int, int, int]] | None = None
        self.trace_r: list[tuple[int, int, int]] = []
        self.trace_cyc = 0
        self._probe = None
        self.cells: dict[str, dict] = {}

    # ---- the per-cycle record ------------------------------------------------------------

    async def _trace(self) -> None:
        """One record per clk_smu_i while a cell is open: the request, the two acknowledges,
        the reset and the counter, plus every pump R handshake at ext_in."""
        dut = self.dut
        while True:
            await RisingEdge(dut.clk_smu_i)
            self.trace_cyc += 1
            if self._probe is None:
                continue
            req, ack, rst, pend, host, km, rst_bit = self._probe
            req_v = sample(req, ISO_REQ_PATH)
            ack_v = sample(ack, ISO_ACK_PATH)
            self.trace.append(
                (
                    self.trace_cyc,
                    (req_v >> host) & 1,
                    ((ack_v >> host) & 1) | (((ack_v >> km) & 1) << 1),
                    (sample(rst, GATED_RST_PATH) >> rst_bit) & 1,
                    sample(pend, "pending_ar_q"),
                )
            )
            if sample(dut.ext_in_rvalid, "ext_in_rvalid") and sample(
                dut.ext_in_rready, "ext_in_rready"
            ):
                rid = sample(dut.ext_in_rid, "ext_in_rid")
                if rid in PUMP_IDS:
                    self.trace_r.append((self.trace_cyc, rid, sample(dut.ext_in_rresp, "rresp")))

    @staticmethod
    def _levels(rec) -> tuple[int, int, int]:
        """The request, the host acknowledge and the reset of one record."""
        return rec[1], rec[2] & 1, rec[3]

    def _last(self) -> str:
        if not self.trace:
            return "no sample"
        _, req, ack, rst, pend = self.trace[-1]
        return f"req={req} ack_host={ack & 1} ack_km={ack >> 1} rst_n={rst} pending={pend}"

    def _expired(self, kind: str, label: str, bound: int, used: int, last: str) -> None:
        """An expired ext_in-side wait of a cell is recorded and the cell is still graded: a
        read lost to an early reset must fail HOLD by name, not only end the run on the wait.
        CHK-ISODRAIN-TIMEOUT-PATHS fails on every wait recorded here."""
        soft, self.soft = self.soft, True
        try:
            self._site(kind, label, bound, used, last, True)
        finally:
            self.soft = soft

    async def _level(self, label: str, bound: int, reached) -> bool:
        """A bounded wait on the per-cycle record; an expiry is recorded with the last sample."""
        used = 0
        while not reached():
            if used >= bound:
                self._expired("level", label, bound, used, self._last())
                return False
            used += 1
            await RisingEdge(self.dut.clk_smu_i)
        self._site("level", label, bound, used, self._last(), False)
        return True

    # ---- the read streams ----------------------------------------------------------------

    async def _stream(self, local: int, ident: int, out: list, state: dict) -> None:
        after_iso = 0
        while not state["stop"] and len(out) < PUMP_MAX_READS:
            rec = self._start(write=False, local=local, nbytes=8, ident=ident)
            try:
                await with_timeout(rec["event"].wait(), round(EXT_IN_BOUND * self.period), "ns")
            except Exception:  # noqa: BLE001 -- a read that never answers is counted and graded
                out.append((-1, ()))
                state["hung"] += 1
                return
            resp, lanes = self._collect(rec)
            out.append((resp, lanes))
            if resp == RESP_OKAY:
                state["okay"] += 1
            else:
                after_iso += 1
                if after_iso > PUMP_AFTER_ISO:
                    return

    # ---- S2 ------------------------------------------------------------------------------

    async def _cell(self, jtag, dom: str, bit: int, local: int) -> None:
        zero = SWRST_POR & ~(1 << bit)
        scope = smu_scope(self.dut)
        self.trace = []
        self.trace_r = []
        self._probe = (
            hier(scope, ISO_REQ_PATH),
            hier(scope, ISO_ACK_PATH),
            hier(scope, GATED_RST_PATH),
            hier(scope, ISO_PENDING_PATH[dom]),
            _bit(f"host_{dom}"),
            _bit(f"km_{dom}"),
            bit,
        )
        await self._sb_target(jtag, "w", SWRST_LOCAL)
        state = {"stop": False, "hung": 0, "okay": 0}
        outs: dict[int, list] = {ident: [] for ident in PUMP_IDS}
        tasks = [
            cocotb.start_soon(self._stream(local, ident, outs[ident], state)) for ident in PUMP_IDS
        ]
        try:
            await self._level(
                f"{dom}_warm",
                PUMP_WARM_BOUND,
                lambda: state["okay"] >= PUMP_WARM_READS and any(rec[4] for rec in self.trace),
            )
            warm_end = self.trace_cyc
            await self._sb_launch(jtag, zero)
            err = await self._sb_status(jtag, await self._sb_poll(jtag, f"{dom}_wr0"))
            if err:
                raise AssertionError(f"system-bus SW_RESET_N 0x{zero:02x} sberror={err}")
            await self._level(
                f"{dom}_reset_low",
                RESET_LEVEL_BOUND,
                lambda: bool(self.trace) and self.trace[-1][3] == 0,
            )
            start = self.cyc
            used = 0
            while not all(task.done() for task in tasks) and used < EXT_IN_BOUND:
                used += 1
                await RisingEdge(self.dut.clk_smu_i)
            done = all(task.done() for task in tasks)
            last = f"streams done={sum(task.done() for task in tasks)}/{len(tasks)} "
            last += f"hung={state['hung']}"
            if done and not state["hung"]:
                self._site("pump", f"{dom}_streams", EXT_IN_BOUND, self.cyc - start, last, False)
            else:
                self._expired("pump", f"{dom}_streams", EXT_IN_BOUND, self.cyc - start, last)
        finally:
            state["stop"] = True
            for task in tasks:
                if not task.done():
                    task.cancel()
        held = await self._swrst_rd(jtag, f"{dom}_rd0")
        cut = len(self.trace)
        await self._swrst(jtag, SWRST_POR, f"{dom}_wr1")
        await self._level(
            f"{dom}_release",
            RELEASE_BOUND,
            lambda: self._levels(self.trace[-1]) == (0, 0, 1),
        )
        released = await self._swrst_rd(jtag, f"{dom}_rd1")
        soft, self.soft = self.soft, True
        try:
            fresh, _ = await self._rd(local, f"{dom}_fresh_rd")
        finally:
            self.soft = soft
        level_after = self._levels(self.trace[-1])
        self._probe = None
        self._grade(dom, bit, warm_end, cut, outs, state, (held, released, level_after, fresh))

    def _grade(self, dom, bit, warm_end, cut, outs, state, release) -> None:
        trace = self.trace[:cut]
        before = [rec for rec in trace if rec[0] <= warm_end]
        peak_before = max((rec[4] for rec in before), default=0)
        req_before = max((rec[1] for rec in before), default=1)
        km_before = sorted({rec[2] >> 1 for rec in before})
        after = [rec for rec in trace if rec[0] > warm_end]
        rise = next((i for i, rec in enumerate(after) if rec[1]), None)
        tag = dom.upper()
        if rise is None:
            self._guard_fail(
                f"GUARD-ISODRAIN-REACHED: the {dom} isolation request never rose after the 0 "
                "write; nothing to grade"
            )
            return
        rise_cyc, _, _, _, pend_rise = after[rise]
        busy_write = sum(1 for rec in after[:rise] if rec[4])
        tail = after[rise:]
        zero_i = next((i for i, rec in enumerate(tail) if rec[4] == 0), len(tail))
        drain = tail[:zero_i]
        ack_host = next((rec[0] for rec in tail if rec[2] & 1), None)
        ack_all = next((rec[0] for rec in tail if rec[2] == 3), None)
        rst_low = next((rec[0] for rec in tail if rec[3] == 0), None)
        zero_cyc = tail[zero_i][0] if zero_i < len(tail) else None
        self._log(
            f"GUARD-ISODRAIN-REACHED: dom={dom} request before the 0 write={req_before} "
            f"Key Manager path acknowledge before the 0 write={km_before} "
            f"counter peak before the 0 write={peak_before} samples from the launch of the 0 "
            f"write to the request rise with the counter above zero={busy_write} of {rise} "
            "counter on the first sample with "
            f"the request high={pend_rise} drain samples={len(drain)} "
            f"(rise@{rise_cyc} zero@{zero_cyc} ack_host@{ack_host} ack_all@{ack_all} "
            f"reset_low@{rst_low}, trace cycles)"
        )
        reached = req_before == 0 and peak_before > 0 and pend_rise > 0
        if not reached:
            self._guard_fail(
                f"GUARD-ISODRAIN-REACHED: the {dom} isolation request rose with no read "
                f"pending in the host isolate unit (request before={req_before} counter peak "
                f"before={peak_before} counter at the rise={pend_rise}): the cell did not reach "
                "the drain state; a stimulus fault, not an isolation fault"
            )
        self.cells[dom] = {"reached": reached, "drain": len(drain), "pending": pend_rise}
        bad_ack = sum(1 for rec in drain if rec[2] & 1)
        bad_rst = sum(1 for rec in drain if rec[3] == 0)
        self._verdict(
            f"CHK-ISODRAIN-{tag}-HOLD",
            f"CHK-ISODRAIN-{tag}-HOLD: {len(drain)} samples from the request rise with reads "
            f"pending in the unit (counter {pend_rise} at the rise): host acknowledge 0 and "
            "sequenced reset 1 on each",
            (bad_ack, bad_rst, len(drain) > 0),
            (0, 0, True),
        )
        ordered = (
            None not in (zero_cyc, ack_host, ack_all, rst_low)
            and zero_cyc <= ack_host <= ack_all <= rst_low
        )
        self._verdict(
            f"CHK-ISODRAIN-{tag}-ORDER",
            f"CHK-ISODRAIN-{tag}-ORDER: counter zero, host acknowledge, both acknowledges, "
            f"reset low at trace cycles {zero_cyc}, {ack_host}, {ack_all}, {rst_low}",
            ordered,
            True,
        )
        reads = [r for out in outs.values() for r in out]
        okay = [lanes for resp, lanes in reads if resp == RESP_OKAY]
        iso = [lanes for resp, lanes in reads if resp == RESP_SLVERR]
        other = [resp_name(resp) for resp, _ in reads if resp not in (RESP_OKAY, RESP_SLVERR)]
        reordered = 0
        for out in outs.values():
            resps = [resp for resp, _ in out]
            if RESP_SLVERR in resps and RESP_OKAY in resps[resps.index(RESP_SLVERR) :]:
                reordered += 1
        iso_pos = Counter()
        split = late_split = bad_lanes = 0
        low_ok = okay[0][0] if okay else None
        for out in outs.values():
            errs = [lanes for resp, lanes in out if resp == RESP_SLVERR]
            for pos, lanes in enumerate(errs):
                iso_pos[(pos, _hex_lanes(lanes))] += 1
                if lanes == (ISO_WORD, ISO_WORD):
                    continue
                if dom in SPLIT_DOMAINS and lanes == (low_ok, ISO_WORD):
                    split += 1
                    late_split += pos > 0
                else:
                    bad_lanes += 1
        iso_pos = sorted(iso_pos.items())
        okay_after = sum(
            1 for cyc, _, resp in self.trace_r if cyc >= rise_cyc and resp == RESP_OKAY
        )
        # The unit's counter counts what reaches the unit: word reads behind the width
        # conversion, whole reads on the 64-bit Adams Bridge path.
        if dom in SPLIT_DOMAINS:
            answered, unit = 2 * okay_after + split, "word reads"
        else:
            answered, unit = okay_after, "reads"
        self._log(
            f"OBSERVATION S2 {dom} reads={len(reads)} OKAY={len(okay)} SLVERR={len(iso)} "
            f"other={other} hung={state['hung']} OKAY R handshakes at ext_in from the request "
            f"rise on={okay_after} OKAY data={[hex(x) for x in okay[0]] if okay else None} "
            f"SLVERR data by position in the stream={iso_pos}"
        )
        self._log(
            f"OBS-ISODRAIN-SPLIT: dom={dom} reads answered SLVERR with the low word equal to "
            f"the OKAY data and the high word 0x{ISO_WORD:08X}={split} of {len(iso)} SLVERR "
            "reads; recorded, the count is not compared"
        )
        self._verdict(
            f"CHK-ISODRAIN-{tag}-RESP",
            f"CHK-ISODRAIN-{tag}-RESP: {len(reads)} reads in {len(outs)} streams all completed, "
            f"{len(okay)} OKAY with one data value, {len(iso)} SLVERR with 0x1501A7ED in the "
            f"high word and in the low word of all but {split} (low word the OKAY data, first "
            f"SLVERR of its stream), no OKAY after an SLVERR in a stream; {answered} {unit} "
            f"answered with data from the request rise on against a counter of "
            f"{pend_rise} at the rise",
            (
                state["hung"],
                other,
                len(set(okay)) == 1,
                bool(iso),
                bad_lanes,
                late_split,
                reordered,
                answered >= pend_rise,
            ),
            (0, [], True, True, 0, 0, 0, True),
        )
        held, released, level_after, fresh = release
        zero_value = SWRST_POR & ~(1 << bit) & SWRST_FIELD_MASK
        self._verdict(
            f"CHK-ISODRAIN-{tag}-RELEASE",
            f"CHK-ISODRAIN-{tag}-RELEASE: SW_RESET_N read back 0x{zero_value:02X} then "
            f"0x{SWRST_POR:02X}; request 0, host acknowledge 0 and reset 1 after the 1 write; "
            "fresh read OKAY",
            (held, released, level_after, fresh),
            ((0, zero_value), (0, SWRST_POR), (0, 0, 1), RESP_OKAY),
        )

    async def _drain(self, jtag) -> None:
        self._enter("DRAIN", "S2", "five domains: reads pending in the unit at the 0 write")
        if sample(self.dut.sep_reset_n_o, "sep_reset_n_o") != 1:
            raise AssertionError("S2 needs sep_reset_n_o released before the SRAM zeroing wait")
        await ClockCycles(self.dut.clk_smu_i, SRAM_ZERO_WORDS + SRAM_ZERO_MARGIN)
        for dom, bit, local in DOMAINS:
            await self._cell(jtag, dom, bit, local)
        self.steps["S2"] = True

    # ---- S3 ------------------------------------------------------------------------------

    async def _finish(self) -> None:
        self.step = "S3"
        for rec in self.sites:
            self._log(
                f"TIMEOUT-PATH {rec['step']} {rec['kind']} {rec['label']}: bound={rec['bound']} "
                f"used={rec['used']} {'EXPIRED' if rec['expired'] else 'ok'} last={rec['last']}"
            )
        plan = {
            "S1": _site_plan()["S1"],
            "S2": Counter({k: v * len(DOMAINS) for k, v in CELL_SITES.items()}),
        }
        observed = {
            step: Counter(r["kind"] for r in self.sites if r["step"] == step and r["kind"] != "dmi")
            for step in plan
        }
        mismatched = {
            step: (dict(observed[step]), dict(plan[step]))
            for step in plan
            if observed[step] != plan[step]
        }
        expired = sum(rec["expired"] for rec in self.sites)
        self._verdict(
            "CHK-ISODRAIN-TIMEOUT-PATHS",
            f"CHK-ISODRAIN-TIMEOUT-PATHS: {len(self.sites)} waits, none expired (bound, used, "
            "last state per site), sites per step and kind as the step list",
            (expired, mismatched),
            (0, {}),
        )
        reached = {dom: cell["reached"] for dom, cell in self.cells.items()}
        stamps = [self.terms.get(t, [None, 0]) for t in FENCE]
        times = [s[0] for s in stamps]
        ordered = all(t is not None for t in times) and times == sorted(times)
        self._log(
            f"OBSERVATION CHK-ISODRAIN-NONVAC cells={self.cells} "
            f"terms={[(t, s) for t, s in zip(FENCE, stamps)]}"
        )
        self._verdict(
            "CHK-ISODRAIN-NONVAC",
            f"CHK-ISODRAIN-NONVAC: SETUP < DRAIN < PASS; the drain state reached in "
            f"{sum(reached.values())} of {len(DOMAINS)} domains",
            (ordered, reached, all(n > 0 for _, n in stamps)),
            (True, {dom: True for dom, _, _ in DOMAINS}, True),
        )
        if self.failures:
            raise AssertionError(f"{len(self.failures)} checker compare(s) failed: {self.failures}")
        self.done = True

    async def run(self) -> None:
        await smu_dtp_sep_dm_dmi_test_seq.run(self)
        assert self.s1_ok and self.s2_ok and self.s3_ok, "SEP debug bring-up incomplete"
        jtag = self.jtag
        tap = cocotb.start_soon(self._tap())
        trace = cocotb.start_soon(self._trace())
        try:
            await self._s1_setup(jtag)
            await self._drain(jtag)
            await self._finish()
        finally:
            tap.cancel()
            trace.cancel()
