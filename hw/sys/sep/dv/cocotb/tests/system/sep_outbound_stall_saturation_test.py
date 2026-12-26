# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Outbound target stall, hold-then-release and outstanding-limit saturation.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+sep_outbound_depth=64``. DIRECTED with seed-drawn delays.

Contract (``hw/sys/sep/doc/fabric.adoc``, "Fabric Topology", "Transaction
Routing", "Filtering and Protection"; ``hw/sys/sep/doc/cpu.adoc``, LSU master
and AxPROT table; ``hw/sys/sep/doc/dma.adoc``, master path): the CPU LSU (the
TB master on ``s_axi``) and the Secure DMA (programmed over that master) issue
to one outbound window while the responder (``tb/sep_outbound_mbx.sv``) delays
AW, W and AR READY, delays or holds B and R VALID, and is then released; the
outbound path stops accepting at a finite count and every request completes
after the release. No specification states the outstanding limit of the local
crossbar or of the outbound chain, so no count is compared: the stop is a
control of the leaf (the hold and drain checks need a request held at a stop),
and the counts are logged. The SMN inbound master (``m_axi``) issues toward
the same window alongside them; it has no route to the outbound port, so its
accesses are the stimulus of one no-path check and never contend at the port.

Stimulus only through the two TB masters, the DMA CSRs and the responder top
ports (``smn_outbound_resp_hold_i``, ``smn_outbound_ready_stall_i``); the PR-OUT
and PR-OUT-RSP taps, the master handshakes and the DMA STATUS reads are
observation only. The responder queues ``+sep_outbound_depth`` write bursts,
pending B responses and reads, which the leaf requires to be at least the
requests it issues in one hold, so every finite stop it grades at the port is
the DUT's, not the responder's. The LSU master stops at the same count whether
or not the port accepts, so at the pins the stop of the outbound chain is not
separable from a stop upstream of it: the stop is the control CTRL-CHAIN-STOP, and
the drain of the chain and the LSU and DMA admission of the three-initiator hold at
that stop are graded by CHK-CHAIN-DRAIN; the SMN inbound row and the chain stop
summary of that hold are logged as INFO-CHAIN-HELD.

The SMN inbound master has no route to the outbound port:
``hw/sys/sep/doc/fabric.adoc`` (Fabric Topology) states that the peripheral crossbar
answers any inbound address at or above ``0x4000_0000`` with DECERR, and the
outbound window lies above it. Every access that master issues, in every phase,
is stimulus of the one no-path check CHK-SYSIF-NO-OUTBOUND-PATH; no other
checker counts it. Inbound filter entry 0 admits those accesses (their window,
AxUSER source ID and NS), and the PR-INFLT tap (the request out of the inbound
filter) shows each of them, so the DECERR comes from the routing decode past
the filter and not from the filter.

The LSU stall clocks that CTRL-OUT-STOP, CTRL-XBAR-HELD-STOP and CTRL-CHAIN-STOP
read count only clocks on which the ``s_axi`` request on offer is an LSU outbound
request (AXI ID 1 or above, address in the LSU slot); any other stall clock on
that bus, such as one of the DMA CSR accesses on ID 0, is logged apart as
``stall_other_cycles``.

Printed as measured and never compared: the limit counts, the delay range, and
the acceptance point of a request the filters answer themselves. The completion
latency has no upper bound; CHK-DELAYS grades only its lower bound.

Controls (printed as ``CTRL-<NAME> seen: <fields>``; an absent control prints
``CTRL-MISSING <NAME>`` and fails the leaf, because the checks after it would
grade nothing). Each is a stimulus-reach condition, not a contract: no
specification states the outstanding limit, so a DUT that accepts all 40
requests is not wrong, but this leaf cannot hold a request at its stop.
  CTRL-OUT-STOP     for writes and for reads, the LSU master stalls (AW or AR
                    stall cycles > 0) with fewer than its 40 issued requests
                    accepted. The accepted count is logged (INFO-LIMIT).
  CTRL-READY-STOP   with AW, W and AR READY held low at the outbound port, the
                    leaf issues four LSU writes, then four LSU reads: at
                    least one of the four is accepted at the LSU master, and
                    the port shows VALID on each stalled channel and takes no
                    AW, W or AR beat, so an accepted request waits in the
                    outbound path. The accepted count is logged. The drain
                    of all four is graded by CHK-OUT-DRAIN.
                    ``+sep_neg_out_ready_stop`` (scratch runs only) leaves
                    READY high, and this control must then be absent.
  CTRL-OUT-HOLD     in each of the two LSU-and-DMA write sessions, at the end
                    of the hold window and before the release, the port has
                    accepted at least one LSU write and at least one DMA
                    write and has returned no B beat, so a write of each
                    waits for its response.
                    ``+sep_neg_out_hold`` (scratch runs only) releases one B
                    beat before the count, and this control must then be
                    absent.
  CTRL-XBAR-HELD-STOP
                    the one extra LSU write of a held session at that count
                    stalls and is not accepted before a release; in the DMA
                    session, the DMA port AW count is above 0 and below the
                    job's writes, and does not change over one more window
                    before the release.
  CTRL-CHAIN-STOP   the same stop with the DMA and the SMN inbound master
                    issuing alongside, for writes, for reads, and for the
                    writes-and-reads hold; in each of these sessions the DMA
                    port count of the session's DMA channel (AW for writes,
                    AR for reads) is above 0 at the stop; in the
                    writes-and-reads hold, both AW and AR are at the stop; in
                    the three-initiator hold, the same DMA condition. The
                    port totals are logged (INFO-CHAIN-LIMIT).
                    ``+sep_neg_out_both=wr`` or ``=rd`` (scratch runs only)
                    issues one LSU write or one LSU read in the
                    writes-and-reads hold, so that channel is not at the
                    stop, and this control must then be absent.

Checkers (printed as ``CHK-<NAME>: <fields>`` after the exact comparison and
``CHK-<NAME> PASS`` once every comparison of that checker is done):
  CHK-DELAYS        zero-delay baseline, one-channel and all-channel delays;
                    in each one-channel leg the LSU and DMA latency exceeds
                    the baseline by at least the drawn delay;
                    in the all-channel leg every AW, W and AR READY stall the
                    leaf draws meets a request at the port (PR-OUT VALID
                    without READY on at least one clock per channel).
                    Control (CTRL-DELAYS-HOLD-MET, else CTRL-MISSING): in
                    the all-channel leg at least one clock of the drawn B/R
                    hold has a request accepted at PR-OUT with no response
                    there yet. The leg primes the hold: until that clock is
                    seen, a clock that ends with a request pending raises the
                    hold for the next clock.
  CHK-HOLD-DRAIN    requests accepted in a hold, no response in it, drain.
  CHK-OUT-DRAIN     every session at the stop of CTRL-OUT-STOP or
                    CTRL-READY-STOP, and the two LSU-and-DMA write sessions
                    (without and with the SMN inbound master) at
                    CTRL-OUT-HOLD, drain: each issued request completes after
                    the release and nothing deadlocks.
  CHK-XBAR-HELD     the request held at CTRL-XBAR-HELD-STOP completes; the
                    LSU's held request and the DMA's next write are each
                    admitted within the bounded one-beat releases.
  CHK-XBAR-POSTDRAIN fresh transactions after the saturation drains.
  CHK-CHAIN-DRAIN   with the DMA and the SMN inbound master issuing
                    alongside, every session at CTRL-CHAIN-STOP drains,
                    including the writes-and-reads hold; in the
                    three-initiator hold at the stop, the LSU's held request
                    and the DMA's next write are each admitted within the
                    bounded one-beat releases.
  CHK-SAT-B-COUNT, CHK-SAT-R-COUNT
                    exactly one B per accepted write, the beats of each
                    accepted read, and none after the idle window: the B
                    and R totals at PR-OUT against its accepted AW and AR
                    counts, the per-initiator RLAST counts, and the LSU
                    master pin B and R counts against its accepted requests.
  CHK-SYSIF-NO-OUTBOUND-PATH
                    every access of the SMN inbound master answers DECERR with
                    one B or its R beats, and none reaches PR-OUT. Attribution:
                    each of them leaves the inbound filter (one PR-INFLT AW per
                    write and one AR per read, each at an address of the SMN
                    slot), so the filter admitted it and the DECERR is the
                    decode's.
  CHK-ATTR-USER     over the whole PR-OUT window from bring-up to the end of
                    the leaf, every LSU and DMA request the leaf issues (every
                    phase, not only the hold sessions) matches exactly one
                    PR-OUT request at its address, and no PR-OUT request is
                    left unmatched: graded == issued, none lost, none extra.
                    Each matched request has AxLEN 0, AxPROT bits 0 and 2 as
                    issued with NS 1, and AxUSER[3:0] equal to SEP's ID, 0xF;
                    AxUSER[3:0] is the same on every request of the leaf,
                    although the LSU alternates two distinct non-zero values,
                    as sampled at the ``s_axi`` handshake: the SMU path sets
                    SEP's ID. AxUSER[11:4] of every matched request is 0,
                    although the LSU issues it non-zero. A hold session also
                    fails its own checker on such a request.
  CTRL-ATTR-LSU-USER
                    each LSU request carries its drawn AxUSER at the
                    ``s_axi`` handshake, once per request.
  CHK-SAT-SRC-ID    that AxUSER[3:0] equals SEP's ID, 0xF
                    (``doc/integrator/src/smu-composition.adoc``, SEP row), and
                    AxUSER[11:4] is 0 (reserved, driven as 0 on
                    ``smu_axi_out``, ``smu-composition.adoc:237-238``); the
                    line gives the values seen and the request count.

Bench guards, not counted as checks (a failed guard fails the leaf):
  GUARD-NONVAC      the ordered fence of the phases (bench sequencing, no
                    DUT claim).
  GUARD-TIMEOUT-PATHS
                    each bounded wait (a transaction, a DMA DONE wait, a
                    one-beat release loop) logs its bound and raises on
                    expiry; every one has a measured use and each use is
                    within its bound. Fixed windows (the hold and idle
                    windows, a delayed release) cannot expire and are logged
                    as INFO-WAIT only.

A row of a checker that the leg cannot grade (a sysif access that never reaches
the port, the DMA stall at a held crossbar stop) is logged as
``INFO-BLOCKED CHK-<NAME> reason=<r>`` and earns no credit.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time
from env.sep_axi_chan_mon import SepAxUserMon
from env.sep_fabric_common import SepSrcIdGrade, draw_src_users
from env.sep_fabric_tap import SepFabricTap
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from seq_lib.sep_outbound_contention_seq import (
    DMA_DST,
    DMA_PROT,
    DMA_SRC,
    IDLE_CLOCKS,
    INITS,
    LSU_PROT,
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    SYS_PROT,
    DmaJob,
    OutboundLeaf,
    PinWatch,
    PortStall,
    ResponderDelay,
    Txn,
    out_prot,
    port_view,
    run_all,
)
from seq_lib.sep_outbound_stall_seq import CH_MASK, Meter, RespCtl, altered_requests

TEST = "sep_outbound_stall_saturation_test"

DEPTH_PLUSARG = "sep_outbound_depth"
WINDOW = 256
LSU_ISSUE = 40
# Requests issued in each READY-stall session (a stimulus choice; no count is compared).
READY_ISSUE = 4
NEG_READY_STOP = "sep_neg_out_ready_stop"
NEG_BOTH = "sep_neg_out_both"
NEG_HOLD = "sep_neg_out_hold"
DMA_WORDS = 16
ONE_RELEASE_WAIT = 48
MAX_ID = 7
# SMN inbound accesses of the baseline, channel, all-channel and hold phases.
SYSIF_ISSUE_FLOOR = 13

FENCE = (
    "BRINGUP_DONE",
    "BASELINE",
    "CHANNEL_DELAYS",
    "ALL_DELAYED",
    "HOLD_RELEASED",
    "MST_LIMIT",
    "SLV_LIMIT",
    "LIMIT_HELD",
    "CHAIN_LIMIT",
    "BOTH_LIMITS",
    "POST_DRAIN",
)
CHECKS = (
    "CHK-DELAYS",
    "CHK-HOLD-DRAIN",
    "CHK-OUT-DRAIN",
    "CHK-XBAR-HELD",
    "CHK-XBAR-POSTDRAIN",
    "CHK-CHAIN-DRAIN",
    "CHK-SAT-B-COUNT",
    "CHK-SAT-R-COUNT",
    "CHK-SYSIF-NO-OUTBOUND-PATH",
    "CHK-ATTR-USER",
)
# Guards on the bench's own sequencing and wait bounds, with no DUT claim.
GUARDS = ("GUARD-NONVAC", "GUARD-TIMEOUT-PATHS")


class _Cfg:
    """The seed-drawn knobs."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.lsu_users = draw_src_users(rng)
        lsu_ids = {u & 0xF for u in self.lsu_users}
        self.sys_user = rng.choice([u for u in range(1, 16) if u not in lsu_ids])
        self.delay_max = rng.randrange(8, 33)
        self.p_stall = (rng.randrange(20, 51), rng.randrange(20, 51), rng.randrange(20, 51))
        self.p_hold = rng.randrange(3, 11)
        self.hold_max = rng.randrange(4, 17)
        self.depth = int(cocotb.plusargs.get(DEPTH_PLUSARG, 0))

    def draw_lines(self) -> list[str]:
        return [
            f"responder_depth={self.depth} (+{DEPTH_PLUSARG}) hold_demand={LSU_ISSUE + DMA_WORDS}",
            f"lsu_users=0x{self.lsu_users[0]:03x},0x{self.lsu_users[1]:03x} "
            f"lsu_prot=0b{LSU_PROT:03b}",
            f"sysif_user={self.sys_user} sysif_prot=0b{SYS_PROT:03b}",
            f"one_channel_delay_cycles=1..{self.delay_max}",
            f"all_channels ready_stall_percent aw={self.p_stall[0]} w={self.p_stall[1]} "
            f"ar={self.p_stall[2]} resp_hold_percent={self.p_hold} hold_max_clocks={self.hold_max}",
            f"observation_window_clocks={WINDOW} lsu_issue={LSU_ISSUE} dma_words={DMA_WORDS}",
        ]


@pyuvm.test()
class sep_outbound_stall_saturation_test(OutboundLeaf, sep_base_test):
    """Delays, hold-then-release and limit saturation toward the outbound port."""

    required_evidence = CHECKS + ("CHK-SAT-SRC-ID",)

    @staticmethod
    def _now_ps() -> int:
        return int(get_sim_time("ps"))

    # ---- stimulus builders -------------------------------------------------------------
    def _txn(self, init: str, op: str, axi_id: int) -> Txn:
        c = self.c
        self.n_made += 1
        wdata = b""
        if op == "wr":
            wdata = b"".join(self.rng.getrandbits(32).to_bytes(4, "little") for _ in range(2))
        addr = self.layout.alloc(init, 8)
        user = c.lsu_users[len(self.lsu_issued) % 2] if init == "lsu" else c.sys_user
        if init == "lsu":
            self.lsu_issued[addr] = user
            self.lsu_drawn.setdefault(addr, []).append(user)
        t = Txn(
            init=init,
            op=op,
            addr=addr,
            beats=1,
            axi_id=axi_id,
            user=user,
            prot=LSU_PROT if init == "lsu" else SYS_PROT,
            wdata=wdata,
            name=f"{init}_{op}_{self.n_made}",
        )
        self._note_issue(init, op, [t.addr])
        return t

    def _job(self, write: bool, words: int) -> DmaJob:
        self.n_jobs += 1
        mem = (DMA_SRC if write else DMA_DST) + (self.n_jobs % 4) * 0x40
        job = DmaJob(
            write=write,
            words=words,
            out_addr=self.layout.alloc("dma", 4 * words),
            mem_addr=mem,
            data=[self.rng.getrandbits(32) | 1 for _ in range(words)] if write else [],
            name=f"dma_{'wr' if write else 'rd'}_{self.n_jobs}",
        )
        self._note_issue("dma", job.op, [job.out_addr + 4 * i for i in range(words)])
        return job

    def _note_issue(self, init: str, op: str, addrs: list[int]) -> None:
        self.issued_all.setdefault((init, op), []).extend(addrs)
        sess = self.cur
        if sess is not None:
            sess.issued.setdefault((init, op), []).extend(addrs)

    def _pin(self, init: str) -> PinWatch:
        return self.pin_s if init == "lsu" else self.pin_m

    async def _run_t(self, t: Txn) -> Txn:
        return await self.tr.run_txn(t, watch=self._pin(t.init))

    async def _run_t_held(self, t: Txn) -> AssertionError | None:
        """One access of a hold session; its failure is returned for the drain to report."""
        try:
            await self._run_t(t)
        except AssertionError as exc:
            return exc
        return None

    async def _dma_start(self, job: DmaJob) -> None:
        await self.tr.dma_prepare(job)
        await self.tr.dma_go(job)

    async def _dma_finish(self, job: DmaJob, chk: str) -> None:
        """Wait for DONE, clear it and take the copied words; grades the job for ``chk``."""
        self._wait_bound("dma_done", f"status_polls={self.tr.dma.done_bound(4 * job.words)}")
        await self.tr.dma_wait(job)
        await self.tr.dma_finish(job)
        if job.status_done != 1 or job.status_error != 0 or job.done_after_clear != 0:
            self._fail(
                chk,
                f"job={job.name} done={job.status_done} status_err={job.status_error} "
                f"done_after_clear={job.done_after_clear}",
            )
        if not job.write and job.got != job.expected_words():
            self._fail(chk, f"wrong_target job={job.name}")

    def _check_txn(self, t: Txn, chk: str) -> None:
        if t.init == "sysif":
            self._check_sysif_txn(t)
            return
        if not t.done:
            self._fail(chk, f"txn={t.name} not complete")
        if t.resp != RESP_OKAY:
            self._fail(chk, f"txn={t.name} resp={t.resp} not OKAY")
        if t.op == "rd" and tuple(t.words) != t.expected_words():
            self._fail(chk, f"wrong_target txn={t.name} addr=0x{t.addr:x}")

    def _check_sysif_txn(self, t: Txn) -> None:
        """One SMN inbound access: answered DECERR, counted once."""
        chk = "CHK-SYSIF-NO-OUTBOUND-PATH"
        if not t.done:
            self._fail(chk, f"txn={t.name} not complete")
        if t.resp != RESP_DECERR:
            self._fail(chk, f"txn={t.name} resp={t.resp} not DECERR")
        self.sys_checked.add(t.name)

    # ---- one transaction on a quiet path --------------------------------------------------
    async def _lone(
        self, init: str, op: str, chk: str, *, chan: str = "none", delay: int = 0, lead: int = 0
    ):
        """One access of one initiator; the stall or hold of ``chan`` is raised at its start."""
        meter = Meter(self)
        self._wait_bound("txn", f"axi_timeout_ns={self.tr.timeout_ns}")
        rel = None
        job = t = None
        if init == "dma":
            job = self._job(op == "wr", 1)
            await self.tr.dma_prepare(job)
        else:
            t = self._txn(init, op, 1)

        def arm() -> None:
            nonlocal rel
            if chan == "none":
                return
            if chan in CH_MASK:
                self.ctl.stall(CH_MASK[chan])
            else:
                self.ctl.hold(True)
            self._wait_window(
                "delay_release", f"cycles=baseline+delay (<= {self.c.delay_max}+path)"
            )
            rel = cocotb.start_soon(self.ctl.release_after(lead + delay))

        if init == "dma":
            ri = len(self.rsp.beats)
            arm()
            await self.tr.dma_go(job)
            await self._dma_finish(job, chk)
            beats = [b for b in self.rsp.beats[ri:] if b.ch == ("b" if job.write else "r")]
            if not beats:
                self._fail(chk, f"dma response never seen at PR-OUT-RSP chan={chan}")
            lat = (beats[-1].t_ps - job.t0_ps) / 1000.0
        else:
            arm()
            await self._run_t(t)
            self._check_txn(t, chk)
            lat = t.latency_ns
        if rel is not None:
            await rel
        self.ctl.clear()
        snap = meter.read()
        return SimpleNamespace(
            lat=lat,
            resp=(RESP_OKAY if job.status_error == 0 else RESP_SLVERR) if init == "dma" else t.resp,
            done=int(job.done if init == "dma" else t.done),
            reached=snap["port"][init]["aw"] + snap["port"][init]["ar"] > 0,
        )

    def _delays_line(self, chan, delay, init, op, lat, base, done, total, reached) -> None:
        line = (
            f"chan={chan} delay_cycles={delay} init={init} latency_ns={lat:.1f} "
            f"baseline_ns={base:.1f} completed={done}/{total} op={op} reached={int(reached)}"
        )
        if init == "sysif" and not reached:
            self._blocked_row("CHK-DELAYS", "no_outbound_path", line)
        else:
            self._line("CHK-DELAYS", line)

    async def _s2_baseline(self) -> None:
        chk = "CHK-DELAYS"
        for init in INITS:
            for op in ("wr", "rd"):
                r = await self._lone(init, op, chk)
                if init != "sysif" and (r.resp != RESP_OKAY or not r.reached):
                    self._fail(chk, f"baseline init={init} op={op} resp={r.resp}")
                self.base[(init, op)] = r.lat
                self._delays_line("none", 0, init, op, r.lat, r.lat, r.done, 1, r.reached)
        self._fence("BASELINE")

    async def _s3_channels(self) -> None:
        chk = "CHK-DELAYS"
        period = self.cfg.sys_clk_period_ns
        for chan, op in (("aw", "wr"), ("w", "wr"), ("ar", "rd"), ("b", "wr"), ("r", "rd")):
            for init in INITS:
                d = self.rng.randrange(1, self.c.delay_max + 1)
                base = self.base[(init, op)]
                lead = math.ceil(base / period)
                r = await self._lone(init, op, chk, chan=chan, delay=d, lead=lead)
                grade = init != "sysif" or r.reached
                if grade and r.lat - base < d * period:
                    self._fail(
                        chk,
                        f"chan={chan} init={init} delay_cycles={d} latency_ns={r.lat:.1f} "
                        f"baseline_ns={base:.1f} period_ns={period}: the delay never reached "
                        "the path",
                    )
                if not grade:
                    self.logger.info(
                        "INFO-SYSIF-DELAY: chan=%s init=sysif reached=0 no_outbound_path=1", chan
                    )
                self._delays_line(chan, d, init, op, r.lat, base, r.done, 1, r.reached)
        self._fence("CHANNEL_DELAYS")

    async def _s4_all(self) -> None:
        c = self.c
        chk = "CHK-DELAYS"
        self._wait_bound("txn", f"axi_timeout_ns={self.tr.timeout_ns}")
        delay = ResponderDelay(
            SepSeededRng(c.seed ^ 0x5EED5),
            c.p_stall,
            c.p_hold,
            c.hold_max,
            prime=True,
            prime_hold=True,
        )
        lsu = [self._txn("lsu", op, 1 + k) for k, op in enumerate(("wr", "wr", "rd", "rd"))]
        sysif = [self._txn("sysif", op, 1 + k) for k, op in enumerate(("wr", "wr", "rd", "rd"))]
        jobs = [self._job(True, 2), self._job(False, 2)]

        async def dma_seq() -> None:
            for j in jobs:
                await self._dma_start(j)
                await self._dma_finish(j, chk)

        meter = Meter(self)
        pstall = PortStall().start()
        delay.start()
        try:
            await run_all(
                [
                    run_all([self._run_t(t) for t in lsu]),
                    run_all([self._run_t(t) for t in sysif]),
                    dma_seq(),
                ]
            )
        finally:
            delay.stop()
            pstall.stop()
        for entry in pstall.xz:
            self._fail(chk, entry)
        measured = pstall.snap()
        for ch, p in zip(("aw", "w", "ar"), c.p_stall):
            if p and measured[ch] == 0:
                self._fail(
                    chk,
                    f"chan=all drawn READY stall not exercised ch={ch} port_stall_{ch}=0 "
                    f"ready_stall_percent={c.p_stall}",
                )
        port_stall = sum(measured.values())
        snap = meter.read()
        reach = {i: snap["port"][i]["aw"] + snap["port"][i]["ar"] > 0 for i in INITS}
        for t in lsu + sysif:
            self._check_txn(t, chk)
        for init, items in (("lsu", lsu), ("sysif", sysif)):
            if any(not t.done for t in items):
                self._fail(chk, f"chan=all init={init} transaction without response")
            self._delays_line(
                "all",
                port_stall,
                init,
                "mix",
                max(t.latency_ns for t in items),
                max(self.base[(init, "wr")], self.base[(init, "rd")]),
                sum(1 for t in items if t.done),
                len(items),
                reach[init],
            )
        self._delays_line(
            "all",
            port_stall,
            "dma",
            "mix",
            max(j.latency_ns for j in jobs),
            max(self.base[("dma", "wr")], self.base[("dma", "rd")]),
            sum(1 for j in jobs if j.done),
            len(jobs),
            reach["dma"],
        )
        self.logger.info(
            "DELAYS %s port_stall_aw=%d port_stall_w=%d port_stall_ar=%d "
            "(PR-OUT VALID without READY) hold_drive_clocks=%d hold_met_clocks=%d",
            delay.describe(),
            measured["aw"],
            measured["w"],
            measured["ar"],
            delay.hold_clocks,
            delay.hold_met_clocks,
        )
        self._ctrl(
            "DELAYS-HOLD-MET",
            delay.hold_met_clocks > 0,
            f"n={delay.hold_met_clocks} hold_drive_clocks={delay.hold_clocks} "
            f"resp_hold_percent={c.p_hold} (hold clocks with a PR-OUT request outstanding)",
        )
        self._pass(chk)
        self._fence("ALL_DELAYED")

    # ---- hold sessions ---------------------------------------------------------------------
    async def _open(self, name: str, *, lsu_w=0, lsu_r=0, sys_w=0, sys_r=0, dma=None):
        s = SimpleNamespace(
            name=name,
            txns=[],
            tasks=[],
            job=None,
            issued={},
            demand=0,
            next_id={("lsu", "wr"): 1, ("lsu", "rd"): 1, ("sysif", "wr"): 1, ("sysif", "rd"): 1},
        )
        self.cur = s
        s.meter = Meter(self)
        s.t_open_ps = self._now_ps()
        self.ctl.hold(True)
        if dma is not None:
            s.job = self._job(dma[0] == "wr", dma[1])
            await self._dma_start(s.job)
            s.demand += dma[1]
        for init, op, n in (
            ("lsu", "wr", lsu_w),
            ("lsu", "rd", lsu_r),
            ("sysif", "wr", sys_w),
            ("sysif", "rd", sys_r),
        ):
            self._launch(s, init, op, n)
        return s

    def _launch(self, s, init: str, op: str, n: int) -> list:
        made = []
        for _ in range(n):
            ident = (s.next_id[(init, op)] - 1) % MAX_ID + 1
            s.next_id[(init, op)] += 1
            t = self._txn(init, op, ident)
            s.txns.append(t)
            s.tasks.append(cocotb.start_soon(self._run_t_held(t)))
            if init == "lsu":
                s.demand += 1
            made.append(t)
        return made

    async def _window(self, s, chk: str) -> dict:
        """Two observation windows under the hold; the accepted counts stop rising by the second."""
        self._wait_window("hold_window", f"clocks={2 * WINDOW}")
        await ClockCycles(self.dut_clk, WINDOW)
        a = s.meter.read()
        await ClockCycles(self.dut_clk, WINDOW)
        b = s.meter.read()
        self._check_pin_xz(chk, chk)
        if Meter.key(a) != Meter.key(b):
            self._fail(
                chk,
                f"session={s.name} accepted counts still rising after {WINDOW} clocks "
                f"{Meter.key(a)} -> {Meter.key(b)}",
            )
        return b

    async def _drain(self, s, chk: str, *, release: bool = True):
        """Single release of the hold; every transaction of the session must complete.

        The drained count covers the LSU and DMA transactions; the SMN inbound ones
        are checked by CHK-SYSIF-NO-OUTBOUND-PATH.
        """
        t_rel = self._now_ps()
        if release:
            self.ctl.hold(False)
        fails = []
        for task in s.tasks:
            exc = await task
            if exc is not None:
                fails.append(str(exc))
        if s.job is not None and not fails:
            try:
                await self._dma_finish(s.job, chk)
            except AssertionError as exc:
                fails.append(str(exc))
        graded = [t for t in s.txns if t.init != "sysif"]
        total = len(graded) + (1 if s.job is not None else 0)
        done = sum(1 for t in graded if t.done) + (1 if s.job is not None and s.job.done else 0)
        if fails or done != total:
            self._fail(
                chk,
                f"session={s.name} drained={done}/{total} deadlock=1 detail={fails[:1]}",
            )
        for t in s.txns:
            self._check_txn(t, chk)
        t_last = max([t.t1_ps for t in s.txns] + ([s.job.t1_ps] if s.job is not None else []))
        self._check_session_requests(s, chk)
        self.cur = None
        return done, total, max(0.0, (t_last - t_rel) / 1000.0)

    def _expect_prot(self) -> dict:
        return {"lsu": out_prot(LSU_PROT), "dma": out_prot(DMA_PROT)}

    def _issued_user(self) -> dict:
        """AxUSER issued per LSU address, as sampled at the ``s_axi`` handshake.
        No probe shows the DMA master's AxUSER, so its addresses have none."""
        return {a: self.lsu_mon.first(a) for a in self.lsu_drawn}

    def _check_session_requests(self, s, chk: str) -> None:
        beats = self.out.beats[s.meter.out0 :]
        reached = sum(
            1
            for b in beats
            if b.ch in ("aw", "ar") and self.layout.owner(b.fields.get("addr")) == "sysif"
        )
        if reached:
            self._fail(
                "CHK-SYSIF-NO-OUTBOUND-PATH", f"session={s.name} sysif requests at PR-OUT={reached}"
            )
        issued = {k: v for k, v in s.issued.items() if k[0] != "sysif"}
        alt, miss = altered_requests(
            self.layout,
            beats,
            issued,
            self._expect_prot(),
            SepSrcIdGrade("SAT-SESSION"),
            self._issued_user(),
        )
        if alt or miss:
            self._fail(chk, f"session={s.name} altered={alt} lost={miss} at PR-OUT")

    # ---- S5 ------------------------------------------------------------------------------------
    async def _s5_hold_drain(self) -> None:
        chk = "CHK-HOLD-DRAIN"
        for name, kw, want in (
            ("hold_writes", {"lsu_w": 1, "sys_w": 1, "dma": ("wr", 1)}, 2),
            ("hold_reads", {"lsu_r": 1, "sys_r": 1, "dma": ("rd", 1)}, 2),
        ):
            s = await self._open(name, **kw)
            snap = await self._window(s, chk)
            acc = snap["port_aw"] + snap["port_ar"]
            resp = (
                snap["port_b"] + snap["port_r"] + snap["mst"]["lsu"]["b"] + snap["mst"]["lsu"]["r"]
            )
            if resp:
                self._fail(chk, f"session={name} responses_in_hold={resp}")
            if acc != want:
                self._fail(
                    chk,
                    f"session={name} accepted_in_hold={acc} want={want} per_init="
                    f"{ {i: snap['port'][i] for i in INITS} }",
                )
            sys_resp = snap["mst"]["sysif"]["b"] + snap["mst"]["sysif"]["r"]
            self.logger.info(
                "INFO-HOLD-SYSIF: session=%s sysif_decerr_in_hold=%d no_outbound_path=1 "
                "(the DECERR of the inbound path is not held by the responder)",
                name,
                sys_resp,
            )
            done, total, to_last = await self._drain(s, chk)
            self._line(
                chk,
                f"accepted_in_hold={acc} responses_in_hold={resp} "
                f"responses_after_release={done}/{total} release_to_last_ns={to_last:.1f} "
                f"session={name}",
            )
        self._pass(chk)
        self._fence("HOLD_RELEASED")

    # ---- S6, S7 --------------------------------------------------------------------------------
    def _ctrl(self, name: str, cond: bool, line: str) -> None:
        """Log one control; an absent control fails the leaf (the checks after it need it)."""
        self.logger.info("CTRL-%s %s: %s", name, "seen" if cond else "absent", line)
        if not cond:
            msg = f"CTRL-MISSING {name}: seed={self.c.seed} {line}"
            self.logger.error(msg)
            raise AssertionError(msg)

    async def _s6_mst(self) -> None:
        chk = "CHK-OUT-DRAIN"
        res = {}
        for op, kw in (("wr", {"lsu_w": LSU_ISSUE}), ("rd", {"lsu_r": LSU_ISSUE})):
            s = await self._open(f"mst_{op}", **kw)
            snap = await self._window(s, chk)
            m = snap["mst"]["lsu"]
            ch = "aw" if op == "wr" else "ar"
            acc, stall, other = m[ch], m[f"{ch}_stall"], m[f"{ch}_stall_other"]
            self._ctrl(
                "OUT-STOP",
                stall > 0 and acc < LSU_ISSUE,
                f"session={s.name} accepted={acc} issued={LSU_ISSUE} "
                f"stall_cycles={stall} stall_other_cycles={other}",
            )
            self.logger.info(
                "INFO-LIMIT: mst_%s_accepted_before_stall=%d stall_cycles=%d "
                "stall_other_cycles=%d port_accepted=%d (value logged: the stop of the "
                "outbound path at the LSU master; no specification states its count)",
                op,
                acc,
                stall,
                other,
                snap["port_aw"] + snap["port_ar"],
            )
            res[op] = acc
            self.drain_acc.append(await self._drain(s, chk))
        self.mst_n = res["wr"]
        self.mst_n_rd = res["rd"]
        await self._ready_stop(chk)
        self._fence("MST_LIMIT")

    async def _ready_stop(self, chk: str) -> None:
        """LSU requests wait behind an outbound port that holds READY low."""
        neg = NEG_READY_STOP in cocotb.plusargs
        if neg:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s leaves READY high; CTRL-READY-STOP must be absent",
                NEG_READY_STOP,
            )
        for op, chans, kw in (
            ("wr", ("aw", "w"), {"lsu_w": READY_ISSUE}),
            ("rd", ("ar",), {"lsu_r": READY_ISSUE}),
        ):
            self.ctl.stall(0 if neg else sum(CH_MASK.values()))
            pstall = PortStall().start()
            s = await self._open(f"ready_{op}", **kw)
            snap = await self._window(s, chk)
            pstall.stop()
            for entry in pstall.xz:
                self._fail(chk, entry)
            stall = pstall.snap()
            acc, port = snap["mst"]["lsu"][chans[0]], snap["port"]["lsu"][chans[0]]
            port_w = sum(1 for b in self.out.beats[s.meter.out0 :] if b.ch == "w")
            self._ctrl(
                "READY-STOP",
                acc > 0 and port == 0 and port_w == 0 and all(stall[ch] > 0 for ch in chans),
                f"session={s.name} lsu_accepted={acc} issued={READY_ISSUE} port_accepted={port} "
                f"port_w={port_w} " + " ".join(f"port_stall_{ch}={stall[ch]}" for ch in chans),
            )
            self.ctl.stall(0)
            self.drain_acc.append(await self._drain(s, chk))

    async def _s7_slv(self) -> None:
        chk = "CHK-OUT-DRAIN"
        neg = NEG_HOLD in cocotb.plusargs
        if neg:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s releases one B beat in the hold; CTRL-OUT-HOLD must be absent",
                NEG_HOLD,
            )
        slv_lsu = max(1, self.mst_n // 2)
        for name, kw in (
            ("slv_from_2", {"lsu_w": slv_lsu, "dma": ("wr", DMA_WORDS)}),
            ("slv_from_3", {"lsu_w": slv_lsu, "dma": ("wr", DMA_WORDS), "sys_w": slv_lsu}),
        ):
            s = await self._open(name, **kw)
            snap = await self._window(s, chk)
            if neg:
                await self.ctl.release_one(self.rsp)
                snap = s.meter.read()
            acc = snap["port_aw"]
            sys_n = snap["mst"]["sysif"]["aw"]
            self.logger.info(
                "INFO-SYSIF-REACH: session=%s sysif_port_accepted=%d sysif_master_aw=%d reached=0 "
                "no_outbound_path=1 (observation only)",
                name,
                snap["port"]["sysif"]["aw"],
                sys_n,
            )
            self.logger.info(
                "INFO-LIMIT: session=%s accepted_at_port=%d demand=%d per_init=%s "
                "(value logged: the LSU and DMA total at the port; the DMA issues one "
                "write at a time on its held B, so this stop is the DMA's issue policy, not "
                "a slave-port limit)",
                name,
                acc,
                slv_lsu + DMA_WORDS,
                {i: snap["port"][i]["aw"] for i in INITS},
            )
            port = snap["port"]
            self._ctrl(
                "OUT-HOLD",
                port["lsu"]["aw"] > 0 and port["dma"]["aw"] > 0 and snap["port_b"] == 0,
                f"session={name} lsu_port_aw={port['lsu']['aw']} dma_port_aw={port['dma']['aw']} "
                f"port_b={snap['port_b']}",
            )
            self.drain_acc.append(await self._drain(s, chk))
        done = sum(d[0] for d in self.drain_acc)
        total = sum(d[1] for d in self.drain_acc)
        self._emit(
            chk,
            f"mst_wr_accepted_before_stall={self.mst_n} "
            f"mst_rd_accepted_before_stall={self.mst_n_rd} issued={LSU_ISSUE} "
            f"drained={done}/{total} deadlock=0",
        )
        self._fence("SLV_LIMIT")

    # ---- S8 ------------------------------------------------------------------------------------
    async def _release_until(self, s, ok_fn, chk: str, what: str) -> tuple[int, int]:
        """Release one beat per channel at a time until ``ok_fn`` holds.

        One response beat per channel leaves per release, so the releases are
        bounded by the responses session ``s`` can have queued: the requests the
        port has accepted in it. Returns (releases used, response beats that
        left). Fails ``chk`` when ``ok_fn`` still does not hold at that bound.
        """
        snap = s.meter.read()["port"]
        polls = max(1, sum(snap[i]["aw"] + snap[i]["ar"] for i in INITS))
        self._wait_bound(
            "one_release",
            f"releases=port_requests_of_session wait_clocks={ONE_RELEASE_WAIT} each",
        )
        beats = 0
        for k in range(1, polls + 1):
            got = await self.ctl.release_one(self.rsp)
            beats += got
            await ClockCycles(self.dut_clk, ONE_RELEASE_WAIT)
            if ok_fn():
                self._wait_used("one_release", k, polls)
                return k, beats
            if not got:
                self.logger.info("INFO-RELEASE: release=%d no response beat left", k)
        self._fail(
            chk,
            f"TIMEOUT wait=one_release {what} not admitted after {polls} releases "
            f"released_beats={beats}",
        )
        raise AssertionError("unreachable")

    async def _held(self, name: str, *, lsu_w=0, dma_words=0, sys_w=0, graded: bool) -> None:
        """One hold at the stop of CTRL-OUT-STOP with one extra request per initiator.

        The LSU and DMA admission rows are graded lines of CHK-XBAR-HELD, and of
        CHK-CHAIN-DRAIN in the three-initiator session; the SMN inbound row and
        the chain stop summary are logged.
        """
        chk = "CHK-XBAR-HELD" if graded else "CHK-CHAIN-DRAIN"
        kw = {"lsu_w": lsu_w, "sys_w": sys_w}
        if dma_words:
            kw["dma"] = ("wr", dma_words)
        s = await self._open(name, **kw)
        before = await self._window(s, chk)
        n_out = len(self.out.beats)
        issued_before = {k: list(v) for k, v in s.issued.items()}
        alt_before, _ = altered_requests(
            self.layout,
            self.out.beats[s.meter.out0 : n_out],
            issued_before,
            self._expect_prot(),
            SepSrcIdGrade("SAT-HELD"),
            self._issued_user(),
        )
        rows = []
        if lsu_w:
            extra = self._launch(s, "lsu", "wr", 1)
            await ClockCycles(self.dut_clk, WINDOW)
            now = s.meter.read()
            self._check_pin_xz(chk, chk)
            stall = now["mst"]["lsu"]["aw_stall"] - before["mst"]["lsu"]["aw_stall"]
            other = now["mst"]["lsu"]["aw_stall_other"] - before["mst"]["lsu"]["aw_stall_other"]
            self._ctrl(
                "XBAR-HELD-STOP" if graded else "CHAIN-STOP",
                stall > 0 and now["mst"]["lsu"]["aw"] == before["mst"]["lsu"]["aw"],
                f"session={name} init=lsu stall_cycles={stall} stall_other_cycles={other} "
                f"accepted_before={before['mst']['lsu']['aw']} "
                f"accepted_now={now['mst']['lsu']['aw']}",
            )
            self.logger.info(
                "INFO-HELD-STALL: session=%s init=lsu stall_cycles=%d stall_other_cycles=%d",
                name,
                stall,
                other,
            )
            rel = await self._release_until(
                s,
                lambda: s.meter.read()["mst"]["lsu"]["aw"] > before["mst"]["lsu"]["aw"],
                chk,
                f"session={name} init=lsu held request",
            )
            rows.append(("lsu", stall, rel, extra))
        if dma_words:
            base_aw = s.meter.read()["port"]["dma"]["aw"]
            await ClockCycles(self.dut_clk, WINDOW)
            held_aw = s.meter.read()["port"]["dma"]["aw"]
            self._ctrl(
                "XBAR-HELD-STOP" if graded else "CHAIN-STOP",
                held_aw == base_aw and 0 < base_aw < dma_words,
                f"session={name} init=dma accepted_before={base_aw} accepted_now={held_aw} "
                f"job_writes={dma_words}",
            )
            rel = await self._release_until(
                s,
                lambda: s.meter.read()["port"]["dma"]["aw"] > base_aw,
                chk,
                f"session={name} init=dma next write",
            )
            rows.append(("dma", "n/a:stall_src_not_observable_at_a_pin", rel, None))
        if sys_w:
            extra = self._launch(s, "sysif", "wr", 1)
            await ClockCycles(self.dut_clk, WINDOW)
            now = s.meter.read()
            stall = now["mst"]["sysif"]["aw_stall"] - before["mst"]["sysif"]["aw_stall"]
            rows.append(("sysif", stall, (-1, 0), extra))
        done, total, _ = await self._drain(s, chk)
        for init, stall, (releases, beats), extra in rows:
            if init == "sysif":
                self.logger.info(
                    "INFO-SYSIF-REACH: session=%s reached=0 no_outbound_path=1 (observation only)",
                    name,
                )
                comp = int(all(t.done for t in extra))
                note = " reached=0"
            elif init == "dma":
                comp = int(s.job.done)
                note = ""
                if not comp:
                    self._fail(chk, f"session={name} init=dma job never completed")
            else:
                comp = int(all(t.done for t in extra))
                note = ""
                if not comp:
                    self._fail(chk, f"session={name} init=lsu held request never completed")
            line = (
                f"init={init} stall_cycles={stall} earlier_altered={alt_before} "
                f"releases_to_admit={releases} released_beats={beats} completed={comp} "
                f"session={name} drained={done}/{total}{note}"
            )
            if init != "sysif":
                self._line(chk, line)
            elif graded:
                self._blocked_row(chk, "no_outbound_path", line)
            else:
                self._info_row("CHAIN-HELD", line)
        if not graded:
            self._info_row(
                "CHAIN-HELD",
                f"session={name} port_accepted_writes={before['port_aw']} "
                f"responder_wr_limit={self.c.depth} (the chain stop is the LSU master stop; "
                "the chain limit is not separable at the pins)",
            )

    async def _s8_held(self) -> None:
        n = max(1, self.mst_n)
        await self._held("xbar_held_lsu", lsu_w=n, graded=True)
        await self._held("xbar_held_dma", dma_words=DMA_WORDS, graded=True)
        await self._held("xbar_held_sysif", sys_w=n, graded=True)
        await self._held("chain_held", lsu_w=n, dma_words=DMA_WORDS, sys_w=n, graded=False)
        self._pass("CHK-XBAR-HELD")
        self._fence("LIMIT_HELD")

    # ---- S9, S10 -------------------------------------------------------------------------------
    async def _s9_chain(self) -> None:
        chk = "CHK-CHAIN-DRAIN"
        acc = {}
        done = total = 0
        demand = LSU_ISSUE + DMA_WORDS
        lsu_acc = {}
        for op, kw in (
            ("write", {"lsu_w": LSU_ISSUE, "dma": ("wr", DMA_WORDS), "sys_w": LSU_ISSUE}),
            ("read", {"lsu_r": LSU_ISSUE, "dma": ("rd", DMA_WORDS), "sys_r": LSU_ISSUE}),
        ):
            s = await self._open(f"chain_{op}", **kw)
            snap = await self._window(s, chk)
            n = snap["port_aw"] if op == "write" else snap["port_ar"]
            # The stop is a control read at the LSU master: it stalls with fewer
            # than its LSU_ISSUE requests accepted. No specification states the
            # limit, so neither that count nor the port total is compared.
            m = snap["mst"]["lsu"]
            ch = "aw" if op == "write" else "ar"
            m_acc, m_stall, m_other = m[ch], m[f"{ch}_stall"], m[f"{ch}_stall_other"]
            dma_n = snap["port"]["dma"][ch]
            self._ctrl(
                "CHAIN-STOP",
                m_stall > 0 and m_acc < LSU_ISSUE and dma_n > 0,
                f"session={s.name} lsu_accepted_{op}={m_acc} issued={LSU_ISSUE} "
                f"stall_cycles={m_stall} stall_other_cycles={m_other} dma_port_{ch}={dma_n}",
            )
            acc[op] = n
            lsu_acc[op] = (m_acc, m_stall)
            self.logger.info(
                "INFO-CHAIN-LIMIT: %s_accepted=%d demand=%d per_init=%s "
                "lsu_stall_other_cycles=%d (the port count is printed, not compared)",
                op,
                n,
                demand,
                {i: snap["port"][i] for i in INITS},
                m_other,
            )
            d, t, _ = await self._drain(s, chk)
            done += d
            total += t
        self._line(
            chk,
            f"lsu_accepted_write={lsu_acc['write'][0]} lsu_stall_write={lsu_acc['write'][1]} "
            f"lsu_accepted_read={lsu_acc['read'][0]} lsu_stall_read={lsu_acc['read'][1]} "
            f"lsu_issued={LSU_ISSUE} chain_accepted_write={acc['write']} "
            f"chain_accepted_read={acc['read']} drained={done}/{total} deadlock=0 "
            f"responder_wr_limit={self.c.depth} responder_rd_limit={self.c.depth} "
            "responder_limit_reached=0 chain_stop_cause=not_separable_from_xbar",
        )
        self._fence("CHAIN_LIMIT")

    async def _s10_both(self) -> None:
        chk = "CHK-CHAIN-DRAIN"
        neg = cocotb.plusargs.get(NEG_BOTH, "off")
        if neg not in ("off", "wr", "rd"):
            raise AssertionError(f"+{NEG_BOTH}={neg}: want wr or rd")
        if neg != "off":
            self.logger.info(
                "INFO-NEG-CONTROL: +%s=%s issues one LSU %s; CTRL-CHAIN-STOP must be absent",
                NEG_BOTH,
                neg,
                neg,
            )
        issued = {ch: 1 if neg == op else LSU_ISSUE for ch, op in (("aw", "wr"), ("ar", "rd"))}
        s = await self._open(
            "both",
            lsu_w=issued["aw"],
            lsu_r=issued["ar"],
            sys_w=LSU_ISSUE,
            sys_r=LSU_ISSUE,
            dma=("wr", DMA_WORDS),
        )
        snap = await self._window(s, chk)
        m = snap["mst"]["lsu"]
        # Each channel is at the stop only while it stalls with requests still unaccepted.
        both = all(m[f"{ch}_stall"] > 0 and m[ch] < n for ch, n in issued.items())
        stalls = f"lsu_stall_write={m['aw_stall']} lsu_stall_read={m['ar_stall']}"
        other = m["aw_stall_other"] + m["ar_stall_other"]
        dma_aw = snap["port"]["dma"]["aw"]
        self._ctrl(
            "CHAIN-STOP",
            both and dma_aw > 0,
            f"session=both lsu_accepted_write={m['aw']} lsu_accepted_read={m['ar']} "
            f"issued_write={issued['aw']} issued_read={issued['ar']} {stalls} "
            f"stall_other_cycles={other} dma_port_aw={dma_aw}",
        )
        done, total, to_last = await self._drain(s, chk)
        self._info_row(
            "BOTH-LIMITS",
            f"xbar_reached={int(both)} {stalls} "
            f"stall_other_cycles={other} chain_reached=not_separable_from_xbar "
            f"port_aw={snap['port_aw']} "
            f"port_ar={snap['port_ar']} responder_wr_limit={self.c.depth} "
            f"responder_rd_limit={self.c.depth} drained={done}/{total} "
            f"release_to_last_ns={to_last:.1f} deadlock=0 (the LSU master stall is "
            "CTRL-CHAIN-STOP and the drain is graded by CHK-CHAIN-DRAIN; the chain limit is "
            "not separable at the pins)",
        )
        self._pass(chk)
        self._fence("BOTH_LIMITS")

    # ---- S11 -----------------------------------------------------------------------------------
    async def _s11_post(self) -> None:
        chk = "CHK-XBAR-POSTDRAIN"
        resp = {}
        lats = []
        for init in INITS:
            for op in ("wr", "rd"):
                r = await self._lone(init, op, chk)
                key = f"{init}_{'w' if op == 'wr' else 'r'}"
                if init == "sysif":
                    self._blocked_row(
                        chk, "no_outbound_path", f"{key}={r.resp} reached={int(r.reached)}"
                    )
                    continue
                if r.resp != RESP_OKAY:
                    self._fail(chk, f"init={init} op={op} resp={r.resp}")
                resp[key] = r.resp
                lats.append(r.lat)
        base = max(self.base.values())
        self._emit(
            chk,
            " ".join(f"{k}={v}" for k, v in resp.items())
            + f" latency_ns={max(lats):.1f} baseline_ns={base:.1f}",
        )
        self._fence("POST_DRAIN")

    async def _final_accounting(self) -> None:
        bchk, rchk = "CHK-SAT-B-COUNT", "CHK-SAT-R-COUNT"
        self.ctl.clear()
        idle = (self.rsp.mark(), self.pin_s.mark(), self.pin_m.mark())
        await ClockCycles(self.dut_clk, IDLE_CLOCKS)
        self._wait_window("idle_window", f"clocks={IDLE_CLOCKS}")
        ps, pm = self.pin_s.since(idle[1]), self.pin_m.since(idle[2])
        rsp_idle = self.rsp.beats[idle[0] :]
        extra_b = sum(1 for b in rsp_idle if b.ch == "b") + ps["b"] + pm["b"]
        extra_r = sum(1 for b in rsp_idle if b.ch == "r") + ps["r"] + pm["r"]

        self._check_pin_xz(bchk, rchk)
        whole = port_view(self.layout, self.out.beats[self.m0[0] :], self.rsp.beats[self.m0[1] :])
        ws, wm = self.pin_s.since(self.m0[2]), self.pin_m.since(self.m0[3])
        iss = {k: len(v) for k, v in self.issued_all.items()}
        if whole.unknown:
            self._fail(bchk, f"x_or_z_beats={whole.unknown}")
        lsu_aw, lsu_ar = whole.n_req("lsu", "wr"), whole.n_req("lsu", "rd")
        dma_aw, dma_ar = whole.n_req("dma", "wr"), whole.n_req("dma", "rd")
        sys_aw, sys_ar = whole.n_req("sysif", "wr"), whole.n_req("sysif", "rd")
        if (lsu_aw, lsu_ar) != (iss.get(("lsu", "wr"), 0), iss.get(("lsu", "rd"), 0)):
            self._fail(bchk, f"lsu requests at PR-OUT {lsu_aw}/{lsu_ar} != issued {iss}")
        if (dma_aw, dma_ar) != (iss.get(("dma", "wr"), 0), iss.get(("dma", "rd"), 0)):
            self._fail(bchk, f"dma requests at PR-OUT {dma_aw}/{dma_ar} != issued {iss}")
        port_wr = len([r for r in whole.reqs if r.kind == "wr"])
        if ws["b"] != lsu_aw:
            self._fail(bchk, f"lsu_aw={lsu_aw} lsu_b={ws['b']}")
        if whole.b_total != port_wr:
            self._fail(bchk, f"port_b={whole.b_total} port_aw={port_wr}")
        if extra_b:
            self._fail(bchk, f"extra_b_after_idle={extra_b}")
        self._emit(
            bchk,
            f"lsu_aw={lsu_aw} lsu_b={ws['b']} dma_aw={dma_aw} port_aw={port_wr} "
            f"port_b={whole.b_total} extra_b_after_idle={extra_b}",
        )
        if ws["r"] != lsu_ar:
            self._fail(rchk, f"lsu_ar={lsu_ar} lsu_r={ws['r']}")
        if ws["rlast"] != lsu_ar:
            self._fail(rchk, f"rlast={ws['rlast']} reads={lsu_ar}")
        if (
            whole.rlast_ok["lsu"] != lsu_ar
            or whole.rlast_ok["dma"] != dma_ar
            or whole.r_total != lsu_ar + dma_ar
        ):
            self._fail(rchk, f"rlast_ok_port={whole.rlast_ok} r_total={whole.r_total}")
        if extra_r:
            self._fail(rchk, f"extra_r_after_idle={extra_r}")
        self._emit(
            rchk,
            f"lsu_ar={lsu_ar} lsu_r={ws['r']} dma_ar={dma_ar} port_r={whole.r_total} "
            f"rlast_ok_port={whole.rlast_ok} extra_r_after_idle={extra_r}",
        )

        chk = "CHK-SYSIF-NO-OUTBOUND-PATH"
        sys_w, sys_r = iss.get(("sysif", "wr"), 0), iss.get(("sysif", "rd"), 0)
        sys_issued = sys_w + sys_r
        if sys_aw + sys_ar:
            self._fail(chk, f"sysif requests at PR-OUT aw={sys_aw} ar={sys_ar}")
        if sys_issued < SYSIF_ISSUE_FLOOR or len(self.sys_checked) != sys_issued:
            self._fail(
                chk,
                f"issued={sys_issued} floor={SYSIF_ISSUE_FLOOR} decerr={len(self.sys_checked)}",
            )
        if wm["b"] != sys_w or wm["r"] != sys_r or wm["rlast"] != sys_r:
            self._fail(
                chk,
                f"sysif_b={wm['b']} writes={sys_w} sysif_r={wm['r']} rlast={wm['rlast']} "
                f"reads={sys_r}",
            )
        # The filter admitted every SMN inbound access: one PR-INFLT AW per
        # write and one AR per read, each in the SMN slot of the page.
        inflt_aw = [b for b in self.inflt.beats if b.ch == "aw"]
        inflt_ar = [b for b in self.inflt.beats if b.ch == "ar"]
        off_slot = [b.fmt() for b in inflt_aw + inflt_ar if self.layout.owner(b.addr) != "sysif"]
        if len(inflt_aw) != sys_w or len(inflt_ar) != sys_r or off_slot:
            self._fail(
                chk,
                f"inbound filter output (PR-INFLT) aw={len(inflt_aw)} writes={sys_w} "
                f"ar={len(inflt_ar)} reads={sys_r} off_slot={off_slot[:3]}: the DECERR "
                "is not shown to come from the routing decode past the filter",
            )
        self._emit(
            chk,
            f"issued={sys_issued} floor={SYSIF_ISSUE_FLOOR} decerr={len(self.sys_checked)} "
            f"reached_pr_out={sys_aw + sys_ar} inflt_aw={len(inflt_aw)} "
            f"inflt_ar={len(inflt_ar)} b_at_master={wm['b']} writes={sys_w} "
            f"r_at_master={wm['r']} rlast={wm['rlast']} reads={sys_r}",
        )

    def _chk_attr_user(self) -> None:
        """CHK-ATTR-USER over every LSU and DMA request the leaf issued.

        The whole PR-OUT window is matched against the full issued set: each
        issued request needs one PR-OUT request at its address, and a PR-OUT
        request at no issued address, or a duplicate past the number of times
        its address was issued, counts as altered, so graded == issued holds
        only for an exact match.
        """
        self.lsu_mon.stop()
        self.lsu_mon.check(self.logger, "ATTR-LSU-USER", self.lsu_drawn, self.c.seed)
        g = self.src_grade
        chk = "CHK-ATTR-USER"
        issued = {k: v for k, v in self.issued_all.items() if k[0] in ("lsu", "dma")}
        n_issued = sum(len(v) for v in issued.values())
        beats = self.out.beats[self.m0[0] :]
        alt, miss = altered_requests(
            self.layout, beats, issued, self._expect_prot(), g, self._issued_user()
        )
        graded = len(g.observed)
        if alt or miss or graded != n_issued:
            self._fail(
                chk,
                f"graded={graded} issued={n_issued} altered={alt} lost={miss} over the whole "
                "PR-OUT window",
            )
        why = g.finish(min_nonzero_issued=2)
        if why is not None:
            self._fail("CHK-ATTR-USER", why)
        self.logger.info("%s", g.chk_line(min_nonzero_issued=2))
        c = self.c
        self._emit(
            "CHK-ATTR-USER",
            f"lsu_users_drawn=0x{c.lsu_users[0]:03x},0x{c.lsu_users[1]:03x} "
            f"graded={graded} issued={n_issued} altered={alt} lost={miss} "
            f"{g.summary()}",
        )

    # ---- scenario --------------------------------------------------------------------------------
    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.c = c = _Cfg(seed)
        self.rng = SepSeededRng(seed ^ 0x0C0FFEE)
        self.n_made = self.n_jobs = 0
        self.lsu_issued: dict[int, int] = {}
        self.lsu_drawn: dict[int, list[int]] = {}
        self.src_grade = SepSrcIdGrade("SAT")
        self.sys_checked: set[str] = set()
        self.cur = None
        self.base: dict = {}
        self.issued_all: dict = {}
        self.drain_acc: list = []
        self.logger.info("SEED seed=%d", seed)
        for line in c.draw_lines():
            self.logger.info("DRAW %s", line)
        if c.depth < LSU_ISSUE + DMA_WORDS:
            raise AssertionError(
                f"SETUP responder_depth={c.depth} below the {LSU_ISSUE + DMA_WORDS} requests of "
                f"one hold: run with +{DEPTH_PLUSARG}={LSU_ISSUE + DMA_WORDS} or more"
            )

        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        self.ctl = RespCtl()
        await self.bench_start()
        self.lsu_mon = SepAxUserMon().start()
        # PR-INFLT: the request out of the inbound filter. Only the SMN inbound
        # master passes the inbound filter, so every beat here is one of its
        # accesses that the filter admitted.
        self.inflt = SepFabricTap("PR-INFLT").start()
        await ClockCycles(self.dut_clk, 4)
        self.m0 = (self.out.mark(), self.rsp.mark(), self.pin_s.mark(), self.pin_m.mark())
        self._fence("BRINGUP_DONE")

        await self._s2_baseline()
        await self._s3_channels()
        await self._s4_all()
        await self._s5_hold_drain()
        await self._s6_mst()
        await self._s7_slv()
        await self._s8_held()
        await self._s9_chain()
        await self._s10_both()
        await self._s11_post()
        await self._final_accounting()
        self._chk_attr_user()

        await self.inflt.stop()
        await self.bench_stop()
        self._check_fence(FENCE)
        self._emit_timeout_paths(
            f"txn_bound_ns={self.tr.timeout_ns} window_clocks={WINDOW} "
            f"idle_clocks={IDLE_CLOCKS} dma_polls_max={self.tr.dma_polls_max}"
        )
        self._require_guards(GUARDS)
        self.result_pass(TEST, seed, len(CHECKS))
