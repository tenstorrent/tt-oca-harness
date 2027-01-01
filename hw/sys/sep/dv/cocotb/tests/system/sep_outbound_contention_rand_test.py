# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""CPU LSU and Secure DMA toward the outbound port under randomized target delays.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+sep_outbound_depth=64``. RANDCFG.

Contract (``hw/sys/sep/doc/fabric.adoc``, "Fabric Topology", "Transaction
Routing", "Filtering and Protection"; ``hw/sys/sep/doc/cpu.adoc``, LSU master
and AxPROT table; ``hw/sys/sep/doc/dma.adoc``, master path): the CPU LSU (the
TB master on ``s_axi``) and the Secure DMA (programmed over that master) each
issue to one outbound window, singly and at the same time, while the responder
(``tb/sep_outbound_mbx.sv``) stalls AW, W and AR READY and holds B and R VALID
from a seeded stream. The SMN inbound master (``m_axi``, through the inbound
filter) issues toward the same window alongside them; it has no route to the
outbound port, so its accesses are the stimulus of one no-path check and never
contend at the port.

The LSU, the DMA and the SMN inbound master each own a slot of the outbound
page, so a PR-OUT request is attributed to its initiator by address; the
responder answers in request order, so a PR-OUT-RSP beat is attributed to the
initiator of the request it answers by order. The responder returns ``{~a, a}``
as read data (``smn_outbound_rd_addr_data_i``), so every read carries data of
its own address. The seed draws the delay profile, the two AxUSER values of the
LSU (12 bits, ``[11:4]`` non-zero, ``[3:0]`` distinct and neither 0 nor SEP's
ID 0xF; the LSU alternates them), the AxUSER of the System Interface, the transaction counts, the start offsets, the read and
write mix and the burst length. Each concurrent phase opens with the hold up
for a bounded lead (the start-offset range plus the DMA programming latency).
The hold stays up after the lead until the port has accepted a request of each
of the LSU and the DMA that the phase runs, at most ``OVERLAP_HOLD`` clocks, so
the hold meets a pending response, and the two are outstanding at the port
together where both run, whatever READY stall the seed draws; the responder
queues 64 of each, so every stop in a lead is the DUT's.

The SMN inbound master has no route to the outbound port:
``hw/sys/sep/doc/fabric.adoc`` (Fabric Topology) states that the peripheral crossbar
answers any inbound address at or above ``0x4000_0000`` with DECERR, and the
outbound window lies above it. Every access that master issues, in every phase,
is stimulus of the one no-path check CHK-SYSIF-NO-OUTBOUND-PATH; no other
checker counts it. Inbound filter entry 0 admits those accesses (their window,
AxUSER source ID and NS), and the PR-INFLT tap (the request out of the inbound
filter) shows each of them, so the DECERR comes from the routing decode past
the filter and not from the filter.

A PR-OUT request outside the three slots of the page has no initiator; any such
request fails the checker of its phase and CHK-SYSIF-NO-OUTBOUND-PATH, so a
request the DUT leaks or adds at another address cannot drop out of the
per-initiator counts.

Printed as measured and never compared: the completion order of same-ID
writes, the completion latency of each phase, the value of the outbound ID
(CHK-ID-ORDER grades that the same-ID reads share one), the AxID of LSU and DMA
requests outstanding at the port together (INFO-ATTR-ID-SHARE; no spec sentence
states whether they must differ), and the acceptance point of a request the
filters answer themselves.

Checkers (printed as ``CHK-<NAME>: <fields>`` after the exact comparison and
``CHK-<NAME> PASS`` once every comparison of that checker is done):
  CHK-LSU-PATH, CHK-DMA-PATH
                    the LSU and the DMA alone: one request per access at
                    PR-OUT, AxLEN 0 for a single beat, one B or ARLEN+1 R
                    beats with RLAST on the last, DMA STATUS DONE then cleared,
                    and no PR-OUT request outside the slots of the page.
  CHK-SYSIF-NO-OUTBOUND-PATH
                    every single and burst access of the SMN inbound master
                    answers DECERR with one B or its R beats, DECERR on every
                    R beat at the master pins and RLAST on the last, and none
                    reaches PR-OUT (no request in the SMN slot and no request
                    outside the slots). Attribution: each of them leaves the
                    inbound filter (one PR-INFLT AW per write and one AR per
                    read, each at an address of the SMN slot), so the filter
                    admitted it and the DECERR is the decode's.
  CHK-CONC-ALL      every transaction of every initiator completes in the
                    write, read, mixed and pair phases, and in each of those
                    phases each READY channel with a drawn stall percent that
                    carries a request at the port stalled at least one beat
                    there (each phase holds its first beat by construction).
                    In each of them the response hold is up in at least one
                    clock in which a request accepted at the port has no
                    response yet (``hold_met_clocks``, from the hold the bench
                    drives). The drawn holds are logged only.
  CHK-ID-ORDER      same-ID reads, two or more outstanding at the port at
                    once, come back in the PR-OUT-RSP order. The LSU master
                    AR handshakes of the read phase all carry the drawn ID,
                    one per read (``pin_ar_ids``), and the LSU reads at PR-OUT
                    all carry one ID (``port_ar_ids``): the outbound mux widens
                    the ID (``hw/sys/sep/doc/fabric.adoc:193-194``), and the
                    bits an interconnect adds are unique to the master port
                    (IHI 0022E A5.3.5).
                    ``cross_initiator_confusions`` repeats CHK-RESP-ROUTE,
                    which compares every LSU read word first and grades the
                    routing.
  CHK-B-COUNT, CHK-R-COUNT
                    exactly one B per accepted write, exactly its beats per
                    accepted read, and none after the idle window. The LSU B
                    and R counts are taken at the LSU master; the DMA B count
                    is taken at the DMA master (``dma_axi_req_probe_o``): per
                    DMA job, per phase and over the run up to the forward
                    legs (CHK-FWD-DMA-COUNT counts those), one B handshake per
                    AW handshake of the DMA, and over the run at least as many
                    DMA master AWs as DMA AWs at the port. The DMA R count is
                    taken at the DMA master too (``dma_resp_r_hs_o``): per DMA
                    job, per phase and over the run, the R handshakes equal the
                    sum of AxLEN + 1 over the DMA master AR handshakes, one
                    RLAST per AR, at least as many master ARs as DMA ARs at
                    the port, and none after the idle window. The port counts
                    (``dma_port_b``, ``dma_port_r``) and the destination data
                    of each DMA read stay graded. Each phase with DMA jobs logs
                    a CHK-B-COUNT and a CHK-R-COUNT line with its master counts
                    and the number of jobs whose own counts matched
                    (``per_job_b_ok``; ``per_job_r_ok`` covers the R count and
                    the RLAST count of each job).
  CHK-RESP-ROUTE    every response reaches the initiator that issued it.
                    ``b_to_dma`` is the DMA master B count over its AW count;
                    ``r_to_dma`` the DMA master R count over the beats its ARs
                    ask for; ``r_words_dma`` the DMA read words equal to the
                    expected word at the destination over the DMA read words.
  CHK-ATTR-USER     AxUSER[3:0] of every LSU and DMA request at PR-OUT before
                    the forward legs (CHK-FWD-ATTR grades those) is known, is
                    not OTHERS (0) and is the same on every request,
                    although the LSU issues two distinct non-zero values, as
                    sampled at the ``s_axi`` handshake: the SMU path sets
                    SEP's ID. AxUSER[11:4] of every such request is 0,
                    although the LSU issues it non-zero.
  CTRL-ATTR-LSU-USER
                    each LSU request carries its drawn AxUSER at the
                    ``s_axi`` handshake, once.
  CHK-ATTR-SRC-ID   that AxUSER[3:0] equals SEP's ID, 0xF
                    (``doc/integrator/src/smu-composition.adoc``, SEP row), and
                    AxUSER[11:4] is 0 (reserved, driven as 0 on
                    ``smu_axi_out``, ``smu-composition.adoc:237-238``); the
                    line gives the values seen and the request count.
  CHK-ATTR-PROT     AxPROT of the same requests: bits 0 and 2 as issued, NS 1
                    (the inverse of address bit 55).
  CHK-LSU-DMA-OVERLAP
                    in the write, read, mixed and LSU+DMA pair phases, each, at
                    least one LSU request and one DMA request outstanding at
                    the port at once (one line per phase, and the run total);
                    whether such a pair shares an AxID is logged only. The two
                    pairs with the SMN inbound master have one initiator at
                    the port.

Bench guards, not counted as checks (a failed guard fails the leaf):
  GUARD-NONVAC      the ordered fence of the phases (bench sequencing, no
                    DUT claim).
  GUARD-TIMEOUT-PATHS
                    the transaction wait and the DMA DONE wait each log their
                    bound and raise on expiry; each has a measured use and
                    each use is within its bound. The opening hold of a
                    concurrent phase ends at its bound without a raise;
                    CHK-CONC-ALL and CHK-LSU-DMA-OVERLAP grade what it met.
                    Fixed windows cannot expire and are logged as INFO-WAIT
                    only.
  GUARD-FWD-LIVE    each wait for the accesses of the forward legs ends within
                    FWD_DRAIN clocks; one line gives the number of waits and
                    the longest.

Forward legs, after the idle window, with the delay stream stopped and the
responder READY stall and response hold driven directly (``_fwd_legs`` states
each contract). The LSU accesses use distinct IDs, at most four in flight:
  CTRL-FWD-STALL, CHK-FWD-STALL
                    an ID-1 outbound access with AW (AR) READY held low at the
                    responder, then ID-2 and ID-3 accesses to two scratch
                    words, each offered or taken at ``s_axi`` before the
                    release: one response per request with its own ID, code and
                    data, the ID-1 response only after the release, the AW and
                    the W beat of the store at PR-OUT, and the readback.
  CTRL-FWD-COLL, CHK-FWD-COLL
                    three held outbound responses released with a gap before
                    the last one while one SEP SRAM access is in flight, at
                    skews aimed per kind with the measured latencies, in a
                    seeded order: data, codes and the SRAM readback.
  CTRL-FWD-DMA-CONC, CHK-FWD-DMA, CHK-FWD-DMA-LSU
                    the Secure DMA, programmed from the LSU, reads one
                    outbound word on its own master while the responder holds
                    AR READY low, and ID-1 to ID-3 LSU loads follow it, each
                    offered or taken at ``s_axi`` before the release: DMA
                    STATUS, the RW1C clear, the destination word and the LSU
                    loads (``_fwd_dma_run`` states each contract).
  CTRL-FWD-ORDER-RD, CHK-FWD-ORDER-RD, CTRL-FWD-ORDER-WR, CHK-FWD-ORDER-WR
                    the Secure DMA reads (writes) one outbound word
                    while the responder holds R (B) VALID; an ID-0 LSU access
                    to a cold scratch register, another port of the system
                    peripherals, and ID-1 to ID-3 LSU accesses to outbound words
                    are issued while the DMA access is open:
                    responses per ID, scratch and outbound data, the PR-OUT ARs
                    of the reads, the PR-OUT W beats of the stores and DMA STATUS
                    (``_fwd_order_run`` states each contract). Whether the LSU accesses wait for
                    the DMA response is logged only (OBS-FWD-ORDER-HOLD).
  CHK-FWD-ATTR, CHK-FWD-DMA-COUNT
                    over all forward legs: AxUSER and AxPROT of every request
                    at PR-OUT, and the B and R handshakes of the Secure DMA
                    (``_fwd_port_grade`` states each contract).
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_chan_mon import SepAxUserMon
from env.sep_dma_tap import SepDmaTap
from env.sep_fabric_common import SepSrcIdGrade, draw_src_users, lsu_kw
from env.sep_fabric_tap import SepFabricTap
from env.sep_ready_watch import SepReadyWatch, sample_level
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import iter_register_walk
from seq_lib.sep_dma_ops import (
    CONTROL,
    ERROR_CODE,
    RANGE_BASE,
    RANGE_LIMIT,
    RANGE_VALID,
    SECURE_DMA,
    ST_BUSY,
    ST_CLEAN_W1C,
    ST_DONE,
    ST_ERROR,
    STATUS,
    XFER_REGS,
    addr_cfg,
    control_word,
    transfer_width_word,
)
from seq_lib.sep_outbound_contention_seq import (
    DMA_DST,
    DMA_PROT,
    DMA_SRC,
    IDLE_CLOCKS,
    IN_ENTRY,
    INITS,
    LSU_PROT,
    MAGIC_WORDS,
    MIN_ID,
    OUT_ENTRY,
    RESP_DECERR,
    RESP_OKAY,
    SRAM_BASE,
    SYS_PROT,
    DmaJob,
    OutboundLeaf,
    PortStall,
    ResponderDelay,
    Txn,
    id_overlap,
    max_outstanding,
    out_prot,
    port_view,
    r_lane32,
    r_word,
    run_all,
)
from seq_lib.sep_reg_bit_bash_seq import touch_write_value, write_mask

TEST = "sep_outbound_contention_rand_test"

DMA_STAGE_BYTES = 0x100
# Clocks from a GO write to the DMA request at the port, with margin; the hold
# lead of a concurrent phase is the start-offset range plus this.
DMA_GO_LEAD = 40
# Most clocks the hold waits for the first LSU and the first DMA request of a
# phase at the port; below the bounds of the transaction and DMA DONE waits.
OVERLAP_HOLD = 2000

# The forward legs after the attribute and idle phase. The LSU keeps its own
# issue shape (``lsu_kw``): IDs 0..3, distinct while in flight, at most four in
# flight, RREADY and BREADY high.
FWD_HOLD = 400
FWD_LEAD = 24
FWD_DRAIN = 20000
FWD_OUT_N = 3
FWD_SRAM = SRAM_BASE + 0x0003_0800
# A collision trial releases FWD_OUT_N held responses: all but the last in
# consecutive clocks, then FWD_GAP clocks of hold, then the last one (at
# skew 0 all in consecutive clocks). A skew is the clock, after the first
# outbound response at the pins, at which the SRAM response is due there.
# FWD_SKEWS starts 2 clocks before the first outbound response and ends 2 clocks
# after the last one.
FWD_GAP = 4
FWD_SKEWS = tuple(range(-2, FWD_OUT_N + FWD_GAP + 2))
# The skews aimed to meet the control: 1 to FWD_GAP + 1 (``_fwd_collide``).
FWD_COLL_MIN = FWD_GAP + 1
# smn_outbound_ready_stall_i bits: [0] holds AW READY low, [2] AR READY.
STALL_AW = 0b001
STALL_AR = 0b100
FWD_CHECKS = (
    "CHK-FWD-STALL",
    "CHK-FWD-COLL",
    "CHK-FWD-DMA",
    "CHK-FWD-DMA-LSU",
    "CHK-FWD-ORDER-RD",
    "CHK-FWD-ORDER-WR",
    "CHK-FWD-ATTR",
    "CHK-FWD-DMA-COUNT",
)
# Salt of the forward legs' seed stream, apart from the other streams here.
_FWD_SALT = 0x4657_444F
# Salt of the DMA forward leg's seed stream.
_FWD_DMA_SALT = 0x4657_444D
# STATUS reads of the DMA forward leg's wait for DONE or ERROR.
FWD_DMA_POLLS = 400
# Salt of the ID-order forward leg's seed stream.
_FWD_ORDER_SALT = 0x4657_4F52

FENCE = (
    "BRINGUP_DONE",
    "LSU_SINGLES",
    "DMA_SINGLES",
    "SYSIF_SINGLES",
    "SYSIF_BURSTS",
    "WRITES_3WAY",
    "READS_3WAY",
    "MIX_3WAY",
    "PAIRS",
    "ID_ORDER",
    "ATTR_AND_IDLE",
)
CHECKS = (
    "CHK-LSU-PATH",
    "CHK-DMA-PATH",
    "CHK-SYSIF-NO-OUTBOUND-PATH",
    "CHK-CONC-ALL",
    "CHK-ID-ORDER",
    "CHK-B-COUNT",
    "CHK-R-COUNT",
    "CHK-RESP-ROUTE",
    "CHK-ATTR-USER",
    "CHK-ATTR-PROT",
    "CHK-LSU-DMA-OVERLAP",
)
# Guards on the bench's own sequencing and wait bounds, with no DUT claim.
GUARDS = ("GUARD-NONVAC", "GUARD-TIMEOUT-PATHS", "GUARD-FWD-LIVE")


class _Cfg:
    """The seed-drawn knobs."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.lsu_users = draw_src_users(rng)
        lsu_ids = {u & 0xF for u in self.lsu_users}
        self.sys_user = rng.choice([u for u in range(1, 16) if u not in lsu_ids])
        self.p_stall = (rng.randrange(0, 41), rng.randrange(0, 41), rng.randrange(0, 41))
        self.p_hold = rng.randrange(0, 9)
        self.hold_max = rng.randrange(2, 25)
        self.n_single = rng.randrange(3, 7)
        self.n_sys_single = rng.randrange(3, 7)
        self.burst_max = rng.randrange(3, 9)
        self.n_bursts = rng.randrange(2, 4)
        self.n_conc = rng.randrange(2, 5)
        self.n_dma_jobs = rng.randrange(1, 3)
        self.offset_max = rng.randrange(8, 49)
        self.same_id_n = rng.randrange(3, 6)
        self.same_id = rng.randrange(1, 8)
        self.hold_lead = self.offset_max + DMA_GO_LEAD

    def delays(self) -> str:
        return (
            f"aw{self.p_stall[0]}/w{self.p_stall[1]}/ar{self.p_stall[2]}"
            f"/hold{self.p_hold}x{self.hold_max}"
        )

    def draw_lines(self) -> list[str]:
        return [
            f"lsu_users=0x{self.lsu_users[0]:03x},0x{self.lsu_users[1]:03x} "
            f"lsu_prot=0b{LSU_PROT:03b}",
            f"sysif_user={self.sys_user} sysif_prot=0b{SYS_PROT:03b}",
            f"ready_stall_percent aw={self.p_stall[0]} w={self.p_stall[1]} ar={self.p_stall[2]}",
            f"resp_hold_percent={self.p_hold} hold_max_clocks={self.hold_max}",
            f"singles lsu={self.n_single} sysif={self.n_sys_single}",
            f"bursts count={self.n_bursts} max_beats={self.burst_max}",
            f"concurrent per_initiator={self.n_conc} dma_jobs={self.n_dma_jobs}",
            f"start_offset_max_clocks={self.offset_max} hold_lead_clocks={self.hold_lead}",
            f"same_id={self.same_id} outstanding={self.same_id_n}",
        ]


def _setfmt(vals) -> str:
    return "{" + ",".join(str(v) for v in sorted(set(vals))) + "}"


def _listfmt(vals) -> str:
    return "[" + ",".join(str(v) for v in vals) + "]"


class _DmaRWatch:
    """R handshakes at the DMA master, from ``dma_resp_r_hs_o``.

    Bit 0 is RVALID, bit 1 RREADY and bit 2 RLAST of the DMA master response
    (tb/sep_tb_signal_list.svh). ``last`` holds the RLAST bit of each handshake in
    clock order; ``xz`` holds each sample whose RVALID or RREADY, or the RLAST of
    a handshake, is X or Z.
    """

    def __init__(self) -> None:
        self.last: list[int] = []
        self.xz: list[str] = []
        self._task = None

    def start(self) -> "_DmaRWatch":
        if self._task is None:
            self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def mark(self) -> int:
        return len(self.last)

    def window(self, m0: int, m1: int | None = None) -> list[int]:
        return self.last[m0:m1]

    async def _run(self) -> None:
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            hs = dut.dma_resp_r_hs_o.value.binstr
            if hs[-1] not in "01" or hs[-2] not in "01":
                self.xz.append(hs)
            elif hs[-2:] == "11":
                if hs[0] not in "01":
                    self.xz.append(hs)
                else:
                    self.last.append(int(hs[0]))


def _r_want(ar) -> int | None:
    """R beats the DMA master AR handshakes ask for (AxLEN + 1 each); None on an unknown AxLEN."""
    if any(a.len is None for a in ar):
        return None
    return sum(a.len + 1 for a in ar)


def _unattributed(view) -> str:
    """The PR-OUT requests of ``view`` outside every slot, for a fail message."""
    off = [r for r in view.reqs if r.init is None]
    return "; ".join(
        f"{r.kind} id={r.id} addr={'x' if r.addr is None else hex(r.addr)}" for r in off[:4]
    )


@pyuvm.test()
class sep_outbound_contention_rand_test(OutboundLeaf, sep_base_test):
    """LSU, Secure DMA and SMN inbound master toward the outbound port, singly and together."""

    required_evidence = CHECKS + FWD_CHECKS + ("CHK-ATTR-SRC-ID",)

    # ---- stimulus builders -----------------------------------------------------
    def _words(self, n: int) -> list[int]:
        out = []
        while len(out) < n:
            w = self.rng.getrandbits(32)
            if w not in MAGIC_WORDS:
                out.append(w)
        return out

    def _txn(self, init: str, op: str, *, beats: int = 1, axi_id: int | None = None) -> Txn:
        c = self.c
        self.n_made += 1
        if axi_id is None:
            axi_id = self.rng.randrange(1, 8)
        wdata = b""
        if op == "wr":
            wdata = b"".join(w.to_bytes(4, "little") for w in self._words(2 * beats))
        addr = self.layout.alloc(init, 8 * beats)
        user = c.lsu_users[len(self.lsu_issued) % 2] if init == "lsu" else c.sys_user
        if init == "lsu":
            self.lsu_issued[addr] = user
        return Txn(
            init=init,
            op=op,
            addr=addr,
            beats=beats,
            axi_id=axi_id,
            user=user,
            prot=LSU_PROT if init == "lsu" else SYS_PROT,
            wdata=wdata,
            name=f"{init}_{op}_{self.n_made}",
        )

    def _job(self, write: bool) -> DmaJob:
        self.n_jobs += 1
        slot = (self.n_jobs * 16) % DMA_STAGE_BYTES
        mem = (DMA_SRC if write else DMA_DST) + slot
        return DmaJob(
            write=write,
            words=1,
            out_addr=self.layout.alloc("dma", 4),
            mem_addr=mem,
            data=self._words(1) if write else [],
            name=f"dma_{'wr' if write else 'rd'}_{self.n_jobs}",
        )

    def _ops(self, kind: str, n: int) -> list[str]:
        if kind == "w":
            return ["wr"] * n
        if kind == "r":
            return ["rd"] * n
        ops = [self.rng.choice(["wr", "rd"]) for _ in range(n)]
        if len(set(ops)) == 1 and n > 1:
            ops[-1] = "rd" if ops[0] == "wr" else "wr"
        return ops

    def _plan(self, kind: str, inits) -> dict:
        plan: dict = {}
        for init in inits:
            if init == "dma":
                plan[init] = [self._job(op == "wr") for op in self._ops(kind, self.c.n_dma_jobs)]
            else:
                txns = [self._txn(init, op) for op in self._ops(kind, self.c.n_conc)]
                if init == "lsu" and kind == "w" and "dma" in inits:
                    # The LSU port takes four writes of one AxID in flight, then holds every
                    # later AW until a response. The DMA GO is such an AW, and the phase holds
                    # the responses until the DMA request is at the port.
                    if len(txns) >= 4 and len({t.axi_id for t in txns}) == 1:
                        txns[-1].axi_id = txns[-1].axi_id % 7 + 1
                plan[init] = txns
        return plan

    # ---- observation helpers ---------------------------------------------------------
    def _dump(self, name: str, marks) -> None:
        """The PR-OUT, PR-OUT-RSP and TB-master handshakes of a phase that did not complete."""
        for tap, mark in ((self.out, marks[0]), (self.rsp, marks[1])):
            for b in tap.beats[mark:]:
                self.logger.info("DUMP phase=%s tap=%s t_ps=%d %s", name, tap.name, b.t_ps, b.fmt())
        for pw, mark in ((self.pin_s, marks[2]), (self.pin_m, marks[3])):
            for k, label in enumerate(("aw", "b", "ar", "r")):
                for x in getattr(pw, label)[mark[k] :]:
                    self.logger.info("DUMP phase=%s bus=%s %s %s", name, pw.bus, label, x)

    def _stall_str(self) -> str:
        """Measured VALID-without-READY clocks at PR-OUT and hold clocks since the phase began."""
        s0, h0, hm0 = self._stall0
        s1 = self.pstall.snap()
        return (
            f"port_stall_aw={s1['aw'] - s0['aw']} port_stall_w={s1['w'] - s0['w']} "
            f"port_stall_ar={s1['ar'] - s0['ar']} hold_clocks={self.delay.hold_clocks - h0} "
            f"hold_met_clocks={self.delay.hold_met_clocks - hm0}"
        )

    def _marks(self):
        return (
            self.out.mark(),
            self.rsp.mark(),
            self.pin_s.mark(),
            self.pin_m.mark(),
            self.dma_tap.mark(),
            self.dma_r.mark(),
        )

    # ---- one phase -------------------------------------------------------------------
    async def _init_task(self, init, items, *, serial: bool, spread: int, watch) -> None:
        rng = self.rng
        if init == "dma":
            for k, job in enumerate(items):
                if k:
                    await self.tr.dma_prepare(job)
                delay = rng.randrange(0, spread + 1) if (k == 0 and spread) else 0
                m, rm = self.dma_tap.mark(), self.dma_r.mark()
                await self.tr.dma_run(job, delay=delay)
                await self.tr.dma_finish(job)
                ev = self.dma_tap.since(m)
                r = self.dma_r.window(rm)
                self.dma_job_hs[job.name] = (len(ev.aw), len(ev.b), ev.ar, r)
            return
        if serial:
            for t in items:
                delay = rng.randrange(0, spread + 1) if spread else 0
                await self.tr.run_txn(t, delay=delay, watch=watch)
            return
        coros = [
            self.tr.run_txn(t, delay=(rng.randrange(0, spread + 1) if spread else 0), watch=watch)
            for t in items
        ]
        await run_all(coros)

    async def _hold_to_overlap(self, mark, want: set[str]) -> None:
        """Keep the response hold up until the port has accepted a request of each of ``want``.

        After ``OVERLAP_HOLD`` clocks the hold falls anyway; CHK-CONC-ALL and
        CHK-LSU-DMA-OVERLAP grade what the hold met.
        """
        for _ in range(OVERLAP_HOLD):
            self.delay.hold_for(2)
            await RisingEdge(self.dut_clk)
            if want <= {self.layout.owner(a) for a in self.out.addrs(mark)}:
                return

    async def _run_phase(
        self, name: str, plan: dict, *, serial: bool = False, spread=None, hold_lead: int = 0
    ):
        spread = self.c.offset_max if spread is None else spread
        self._wait_bound("txn", f"axi_timeout_ns={self.tr.timeout_ns}")
        self._wait_bound(
            "dma_done", f"status_polls={self.tr.dma.done_bound(4)} (size scaled, one word)"
        )
        marks = self._marks()
        self._stall0 = (
            self.pstall.snap(),
            self.delay.hold_clocks,
            self.delay.hold_met_clocks,
        )
        jobs = plan.get("dma", [])
        if jobs:
            await self.tr.dma_prepare(jobs[0])
        if hold_lead:
            self.delay.hold_for(hold_lead)
        coros = []
        for init in INITS:
            if init not in plan:
                continue
            watch = self.pin_s if init == "lsu" else self.pin_m
            coros.append(
                self._init_task(init, plan[init], serial=serial, spread=spread, watch=watch)
            )
        want = {init for init in ("lsu", "dma") if plan.get(init)}
        if hold_lead and want:
            coros.append(self._hold_to_overlap(marks[0], want))
        try:
            await run_all(coros)
        except AssertionError:
            self._dump(name, marks)
            raise
        await ClockCycles(self.dut_clk, 4)
        view = port_view(self.layout, self.out.since(marks[0]), self.rsp.since(marks[1]))
        return view, marks

    # ---- accounting ---------------------------------------------------------------------
    def _account(self, chk: str, name: str, plan: dict, view, marks) -> dict:
        """Exact comparison of one phase; returns the counts it graded.

        ``chk`` is the checker of the phase and takes the request-side
        comparisons; a B or R count mismatch goes to CHK-B-COUNT or
        CHK-R-COUNT and read data of another address to CHK-RESP-ROUTE. The
        SMN inbound accesses of the phase are graded here by their no-path
        form only: DECERR at the master, nothing at PR-OUT.
        """
        bchk, rchk, route = "CHK-B-COUNT", "CHK-R-COUNT", "CHK-RESP-ROUTE"
        self._check_pin_xz(bchk, rchk)
        pins = {"lsu": self.pin_s.since(marks[2]), "sysif": self.pin_m.since(marks[3])}
        st: dict = {}
        if view.unknown:
            self._fail(chk, f"phase={name} x_or_z_beats={view.unknown}")
        if view.unattributed:
            self._fail(
                chk,
                f"phase={name} {view.unattributed} PR-OUT request(s) outside the slots of "
                f"the page: {_unattributed(view)}",
            )
        for init in ("lsu", "sysif"):
            txns = plan.get(init, [])
            wr = [t for t in txns if t.op == "wr"]
            rd = [t for t in txns if t.op == "rd"]
            p = pins[init]
            acc_wr = wr if init == "lsu" else [t for t in wr if t.resp == RESP_OKAY]
            acc_rd = rd if init == "lsu" else [t for t in rd if t.resp == RESP_OKAY]
            s = {
                "wr": len(wr),
                "rd": len(rd),
                "acc_wr": len(acc_wr),
                "acc_rd": len(acc_rd),
                "aw": view.n_req(init, "wr"),
                "ar": view.n_req(init, "rd"),
                "w": view.w_by_init[init],
                "b_port": view.b_by_init[init],
                "r_port": view.r_beats_by_init[init],
                "b_master": p["b"],
                "r_master": p["r"],
                "rlast": p["rlast"],
                "r_master_beats": sum(len(t.words) for t in rd),
                "self_wr": len(wr) - len(acc_wr),
                "self_rd": len(rd) - len(acc_rd),
                "self_rd_beats": sum(len(t.words) for t in rd if t.resp != RESP_OKAY),
                "lens_w": view.lens(init, "wr"),
                "lens_r": view.lens(init, "rd"),
            }
            st[init] = s
            if not txns:
                continue
            if init == "lsu":
                bad = [t for t in txns if t.resp != RESP_OKAY]
                if bad:
                    self._fail(
                        chk, f"phase={name} init=lsu non_okay txn={bad[0].name} resp={bad[0].resp}"
                    )
            else:
                nchk = "CHK-SYSIF-NO-OUTBOUND-PATH"
                ctx = f"phase={name} init=sysif"
                if s["aw"] + s["ar"]:
                    self._fail(nchk, f"{ctx} request reached PR-OUT aw={s['aw']} ar={s['ar']}")
                notdec = [t for t in txns if t.resp != RESP_DECERR]
                if notdec:
                    self._fail(
                        nchk,
                        f"{ctx} answered {len(txns) - len(notdec)} of {len(txns)} with DECERR; "
                        f"first other txn={notdec[0].name} resp={notdec[0].resp}",
                    )
                if s["b_master"] != len(wr):
                    self._fail(nchk, f"{ctx} B at master {s['b_master']} != {len(wr)}")
                beats = sum(t.beats for t in rd)
                if s["r_master"] != beats or s["rlast"] != len(rd):
                    self._fail(
                        nchk, f"{ctx} R beats {s['r_master']}/{beats} rlast {s['rlast']}/{len(rd)}"
                    )
                badr = [(k, r) for k, r in enumerate(p["r_resp"]) if r != RESP_DECERR]
                if badr:
                    self._fail(
                        nchk,
                        f"{ctx} {len(badr)} of {s['r_master']} R beats not DECERR, "
                        f"first beat={badr[0][0]} resp={badr[0][1]} want={RESP_DECERR}",
                    )
                short = [t for t in rd if len(t.words) != t.beats]
                if short:
                    self._fail(
                        nchk,
                        f"{ctx} read txn={short[0].name} returned {len(short[0].words)} beats "
                        f"for {short[0].beats}",
                    )
                n = self.sys_neg
                n["issued"] += len(txns)
                n["decerr"] += len(txns) - len(notdec)
                n["writes"] += len(wr)
                n["reads"] += len(rd)
                n["beats"] += beats
                continue
            ctx = f"phase={name} init={init}"
            if view.addrs(init, "wr") != sorted(t.addr for t in acc_wr):
                self._fail(chk, f"{ctx} write request missing or seen twice at PR-OUT")
            if view.addrs(init, "rd") != sorted(t.addr for t in acc_rd):
                self._fail(chk, f"{ctx} read request missing or seen twice at PR-OUT")
            single_w = [t for t in acc_wr if t.beats == 1]
            if any(v != 0 for v in s["lens_w"]) and len(single_w) == len(acc_wr):
                self._fail(chk, f"{ctx} AxLEN not 0 on AW {s['lens_w']}")
            if any(v != 0 for v in s["lens_r"]) and all(t.beats == 1 for t in acc_rd):
                self._fail(chk, f"{ctx} AxLEN not 0 on AR {s['lens_r']}")
            if s["w"] != view.req_beats(init, "wr"):
                self._fail(chk, f"{ctx} W beats {s['w']} != AW beats")
            if init == "lsu" and s["w"] != len(acc_wr):
                self._fail(chk, f"{ctx} W beats {s['w']} != writes {len(acc_wr)}")
            if s["b_master"] != len(wr):
                self._fail(bchk, f"{ctx} B at master {s['b_master']} != writes {len(wr)}")
            if s["b_port"] != len(acc_wr):
                self._fail(bchk, f"{ctx} B at port {s['b_port']} != accepted {len(acc_wr)}")
            if s["r_master"] != s["r_master_beats"]:
                self._fail(
                    rchk,
                    f"{ctx} R beats at master {s['r_master']} != beats returned "
                    f"{s['r_master_beats']}",
                )
            if s["rlast"] != len(rd):
                self._fail(rchk, f"{ctx} RLAST count {s['rlast']} != reads {len(rd)}")
            want_r = sum(t.beats for t in acc_rd) if init == "lsu" else view.req_beats(init, "rd")
            if s["r_port"] != want_r:
                self._fail(rchk, f"{ctx} R beats at port {s['r_port']} != accepted beats {want_r}")
            if view.rlast_ok[init] != len(acc_rd):
                self._fail(rchk, f"{ctx} RLAST misplaced at port")
            for t in acc_rd:
                if len(t.words) != t.beats or tuple(t.words) != t.expected_words():
                    got = _listfmt(f"0x{w:x}" for w in t.words)
                    want = _listfmt(f"0x{w:x}" for w in t.expected_words())
                    self._fail(
                        route,
                        f"{ctx} wrong_target txn={t.name} addr=0x{t.addr:x} got={got} want={want}",
                    )
            s["non_okay"] = sum(1 for t in txns if t.resp != RESP_OKAY)
        jobs = plan.get("dma", [])
        nw = sum(j.words for j in jobs if j.write)
        nr = sum(j.words for j in jobs if not j.write)
        tap = self.dma_tap.since(marks[4])
        r_m = self.dma_r.window(marks[5])
        d = {
            "wr": nw,
            "rd": nr,
            "aw": view.n_req("dma", "wr"),
            "ar": view.n_req("dma", "rd"),
            "w": view.w_by_init["dma"],
            "b_port": view.b_by_init["dma"],
            "r_port": view.r_beats_by_init["dma"],
            "aw_master": len(tap.aw),
            "b_master": len(tap.b),
            "ar_master": len(tap.ar),
            "r_master": len(r_m),
            "rlast_master": sum(r_m),
            "r_master_want": _r_want(tap.ar) or 0,
            "lens_w": view.lens("dma", "wr"),
            "lens_r": view.lens("dma", "rd"),
            "got_ok": sum(
                1 for j in jobs if not j.write for a, b in zip(j.got, j.expected_words()) if a == b
            ),
        }
        st["dma"] = d
        if jobs:
            ctx = f"phase={name} init=dma"
            want_w = sorted(j.out_addr + 4 * i for j in jobs if j.write for i in range(j.words))
            want_r = sorted(j.out_addr + 4 * i for j in jobs if not j.write for i in range(j.words))
            if view.addrs("dma", "wr") != want_w or view.addrs("dma", "rd") != want_r:
                self._fail(
                    chk,
                    f"{ctx} request missing or seen twice at PR-OUT aw={d['aw']}/{nw} "
                    f"ar={d['ar']}/{nr}",
                )
            if any(v != 0 for v in d["lens_w"] + d["lens_r"]):
                self._fail(chk, f"{ctx} AxLEN not 0 {d['lens_w']} {d['lens_r']}")
            if d["w"] != nw:
                self._fail(chk, f"{ctx} W {d['w']} != writes {nw}")
            if d["b_port"] != nw:
                self._fail(bchk, f"{ctx} B {d['b_port']} != writes {nw}")
            if d["b_master"] != d["aw_master"]:
                self._fail(
                    bchk,
                    f"{ctx} dma_master_aw={d['aw_master']} dma_master_b={d['b_master']}",
                )
            if d["r_port"] != nr or view.rlast_ok["dma"] != nr:
                self._fail(rchk, f"{ctx} R {d['r_port']} / RLAST != reads {nr}")
            want_r_phase = _r_want(tap.ar)
            if (
                want_r_phase is None
                or d["r_master"] != want_r_phase
                or d["rlast_master"] != d["ar_master"]
            ):
                self._fail(
                    rchk,
                    f"{ctx} dma_master_ar={d['ar_master']} dma_master_r={d['r_master']} "
                    f"want_r={want_r_phase} dma_master_rlast={d['rlast_master']}",
                )
            job_ok = {"b": 0, "r": 0}
            for j in jobs:
                aw_m, b_m, ar_j, r_j = self.dma_job_hs[j.name]
                if aw_m == 0 or b_m != aw_m:
                    self._fail(bchk, f"{ctx} job={j.name} dma_master_aw={aw_m} dma_master_b={b_m}")
                job_ok["b"] += 1
                want = _r_want(ar_j)
                if not ar_j or want is None or len(r_j) != want or sum(r_j) != len(ar_j):
                    self._fail(
                        rchk,
                        f"{ctx} job={j.name} dma_master_ar={len(ar_j)} dma_master_r={len(r_j)} "
                        f"want_r={want} dma_master_rlast={sum(r_j)}",
                    )
                job_ok["r"] += 1
                if j.status_done != 1 or j.status_error != 0 or j.done_after_clear != 0:
                    self._fail(
                        chk,
                        f"{ctx} job={j.name} done={j.status_done} status_error={j.status_error} "
                        f"done_after_clear={j.done_after_clear}",
                    )
                if not j.write and j.got != j.expected_words():
                    self._fail(
                        route,
                        f"{ctx} wrong_target job={j.name} got={_listfmt(hex(x) for x in j.got)} "
                        f"want={_listfmt(hex(x) for x in j.expected_words())}",
                    )
            self._line(
                bchk,
                f"{ctx} dma_master_aw={d['aw_master']} dma_master_b={d['b_master']} "
                f"dma_port_b={d['b_port']} jobs={len(jobs)} per_job_b_ok={job_ok['b']}",
            )
            self._line(
                rchk,
                f"{ctx} dma_master_ar={d['ar_master']} dma_master_r={d['r_master']} "
                f"want_r={want_r_phase} dma_master_rlast={d['rlast_master']} "
                f"dma_port_r={d['r_port']} jobs={len(jobs)} per_job_r_ok={job_ok['r']}",
            )
        n_aw = len([r for r in view.reqs if r.kind == "wr"])
        beats_aw = sum((r.length or 0) + 1 for r in view.reqs if r.kind == "wr")
        beats_ar = sum((r.length or 0) + 1 for r in view.reqs if r.kind == "rd")
        totals = (
            f"phase={name} port totals aw={n_aw} w={view.w_total}/{beats_aw} "
            f"b={view.b_total} r={view.r_total}/{beats_ar}"
        )
        if view.w_total != beats_aw:
            self._fail(chk, totals)
        if view.b_total != n_aw or view.b_unmatched:
            self._fail(bchk, totals)
        if view.r_total != beats_ar or view.r_unmatched:
            self._fail(rchk, totals)
        lat = [t.latency_ns for init in ("lsu", "sysif") for t in plan.get(init, [])]
        lat += [j.latency_ns for j in jobs]
        st["max_latency_ns"] = max(lat) if lat else 0.0
        return st

    def _tally(self, st: dict) -> None:
        for init, s in st.items():
            if not isinstance(s, dict):
                continue
            t = self.tot[init]
            for k, v in s.items():
                if isinstance(v, int):
                    t[k] = t.get(k, 0) + v

    # ---- phases -------------------------------------------------------------------------
    async def _s2_lsu(self) -> None:
        c = self.c
        chk = "CHK-LSU-PATH"
        plan = {
            "lsu": [self._txn("lsu", "wr") for _ in range(c.n_single)]
            + [self._txn("lsu", "rd") for _ in range(c.n_single)]
        }
        view, marks = await self._run_phase("lsu_alone", plan, serial=True)
        st = self._account(chk, "lsu_alone", plan, view, marks)
        self._tally(st)
        s = st["lsu"]
        self._emit(
            chk,
            f"wr_aw={s['aw']} wr_w={s['w']} wr_b={s['b_master']} rd_ar={s['ar']} "
            f"rd_r={s['r_master']} rlast={s['rlast']} awlen={_setfmt(s['lens_w'])} "
            f"arlen={_setfmt(s['lens_r'])} delays={c.delays()} {self._stall_str()}",
        )
        self._fence("LSU_SINGLES")

    async def _s3_dma(self) -> None:
        chk = "CHK-DMA-PATH"
        rows = []
        for write in (True, False):
            job = self._job(write)
            plan = {"dma": [job]}
            view, marks = await self._run_phase("dma_alone", plan, serial=True, spread=0)
            st = self._account(chk, "dma_alone", plan, view, marks)
            self._tally(st)
            rows.append((job, st["dma"]))
        (wj, ws), (rj, rs) = rows
        done = {wj.status_done, rj.status_done}
        err = {wj.status_error, rj.status_error}
        clr = {wj.done_after_clear, rj.done_after_clear}
        self._emit(
            chk,
            f"wr_aw={ws['aw']} wr_b={ws['b_port']} rd_ar={rs['ar']} rd_r={rs['r_port']} "
            f"awlen={_setfmt(ws['lens_w'])} arlen={_setfmt(rs['lens_r'])} "
            f"status_done={_setfmt(done)} status_error={_setfmt(err)} "
            f"done_after_clear={_setfmt(clr)}",
        )
        self._fence("DMA_SINGLES")

    async def _s4_sysif(self) -> None:
        c = self.c
        chk = "CHK-SYSIF-NO-OUTBOUND-PATH"
        plan = {
            "sysif": [self._txn("sysif", "wr") for _ in range(c.n_sys_single)]
            + [self._txn("sysif", "rd") for _ in range(c.n_sys_single)]
        }
        view, marks = await self._run_phase("sysif_alone", plan, serial=True)
        st = self._account(chk, "sysif_alone", plan, view, marks)
        self._tally(st)
        s = st["sysif"]
        self._info_row(
            "SYSIF-SINGLE",
            f"wr_issued={s['wr']} b={s['b_master']} rd_issued={s['rd']} r={s['r_master']} "
            f"rlast={s['rlast']} resp={_setfmt(t.resp for t in plan['sysif'])} "
            f"reached_pr_out={s['aw'] + s['ar']} port_unattributed={view.unattributed}",
        )
        self._fence("SYSIF_SINGLES")

    async def _s5_bursts(self) -> None:
        c = self.c
        chk = "CHK-SYSIF-NO-OUTBOUND-PATH"
        wr = [
            self._txn("sysif", "wr", beats=self.rng.randrange(2, c.burst_max + 1))
            for _ in range(c.n_bursts)
        ]
        rd = [
            self._txn("sysif", "rd", beats=self.rng.randrange(2, c.burst_max + 1))
            for _ in range(c.n_bursts)
        ]
        plan = {"sysif": wr + rd}
        view, marks = await self._run_phase("sysif_bursts", plan, serial=True)
        rlast_pos = []
        for t in rd:
            flags = [x[4] for x in self.pin_m.r if t.c0 < x[0] <= t.c1]
            rlast_pos.append(flags.index(1) if 1 in flags else -1)
            if len(flags) != t.beats or flags != [0] * (t.beats - 1) + [1]:
                self._fail(
                    chk, f"read burst txn={t.name} beats={t.beats} rlast_flags={_listfmt(flags)}"
                )
        st = self._account(chk, "sysif_bursts", plan, view, marks)
        self._tally(st)
        s = st["sysif"]
        self._info_row(
            "SYSIF-BURST",
            f"wr_len={_listfmt(t.beats - 1 for t in wr)} b={s['b_master']} "
            f"rd_len={_listfmt(t.beats - 1 for t in rd)} r_beats={s['r_master']} "
            f"rlast_pos={_listfmt(rlast_pos)} resp={_setfmt(t.resp for t in wr + rd)} "
            f"reached_pr_out={s['aw'] + s['ar']}",
        )
        self._fence("SYSIF_BURSTS")

    def _conc_line(self, phase: str, plan: dict, st: dict, pairs: int, extra: str) -> None:
        chk = "CHK-CONC-ALL"

        def done(init):
            items = plan.get(init, [])
            return f"{sum(1 for x in items if x.done)}/{len(items)}"

        for init in plan:
            if not plan[init] or any(not x.done for x in plan[init]):
                self._fail(chk, f"phase={phase} init={init} transaction without response")
        self._line(
            chk,
            f"phase={phase} lsu_done={done('lsu')} dma_done={done('dma')} "
            f"sysif_done_decerr={done('sysif')} overlap_pairs={pairs} "
            f"max_latency_ns={st['max_latency_ns']:.1f} timeout_ns={self.tr.timeout_ns} "
            f"hold_lead_clocks={self.c.hold_lead} {self._stall_str()}{extra}",
        )
        self.max_lat = max(self.max_lat, st["max_latency_ns"])

    def _check_phase_stall(self, phase: str, marks) -> None:
        """Each drawn READY stall met a request, and the response hold a pending response."""
        s0 = self._stall0[0]
        s1 = self.pstall.snap()
        for ch, p in zip(("aw", "w", "ar"), self.c.p_stall):
            if p and self.out.count(marks[0], ch) and s1[ch] == s0[ch]:
                self._fail(
                    "CHK-CONC-ALL",
                    f"phase={phase} drawn READY stall not exercised ch={ch} "
                    f"port_requests_{ch}={self.out.count(marks[0], ch)} port_stall_{ch}=0 "
                    f"ready_stall_percent={self.c.p_stall}",
                )
        reqs = sum(self.out.count(marks[0], ch) for ch in ("aw", "ar"))
        if reqs and self.delay.hold_met_clocks == self._stall0[2]:
            self._fail(
                "CHK-CONC-ALL",
                f"phase={phase} response hold met no pending response "
                f"port_requests={reqs} {self._stall_str()}",
            )

    async def _conc(self, phase: str, kind: str, inits=INITS, extra: str = ""):
        plan = self._plan(kind, inits)
        self.delay.reprime()
        view, marks = await self._run_phase(f"conc_{phase}", plan, hold_lead=self.c.hold_lead)
        self._check_phase_stall(phase, marks)
        st = self._account("CHK-CONC-ALL", f"conc_{phase}", plan, view, marks)
        self._tally(st)
        pairs, _, _ = id_overlap(view, "CHK-CONC-ALL")
        if "lsu" in inits and "dma" in inits:
            chk = "CHK-LSU-DMA-OVERLAP"
            line = (
                f"phase={phase} lsu_dma_outstanding_pairs={pairs} "
                f"hold_lead_clocks={self.c.hold_lead}"
            )
            if pairs == 0:
                self._fail(chk, f"{line}: no LSU and DMA request overlapped at the port")
            self._line(chk, line)
        self._conc_line(phase, plan, st, pairs, extra)
        return plan, st

    def _route_row(self, st_w: dict, st_r: dict) -> None:
        sw, sr = st_w, st_r
        wrong = 0
        parts = []
        for init in INITS:
            if init == "dma":
                bn, bd = sw["dma"]["b_master"], sw["dma"]["aw_master"]
                rn, rd = sr["dma"]["r_master"], sr["dma"]["r_master_want"]
            else:
                bn, bd = sw[init]["b_master"], sw[init]["acc_wr"] + sw[init]["self_wr"]
                rn = sr[init]["r_master"]
                rd = sr[init]["r_port"] + sr[init]["self_rd_beats"]
                if init == "sysif":
                    parts.append(f"b_to_{init}=n/a r_to_{init}=n/a no_outbound_path=1")
                    continue
            wrong += abs(bn - bd) + abs(rn - rd)
            parts.append(f"b_to_{init}={bn}/{bd} r_to_{init}={rn}/{rd}")
            if init == "dma":
                words_ok, words = sr["dma"]["got_ok"], sr["dma"]["rd"]
                wrong += words - words_ok
                parts.append(f"r_words_dma={words_ok}/{words}")
        if wrong:
            self._fail("CHK-RESP-ROUTE", " ".join(parts) + f" wrong_target={wrong}")
        self._line("CHK-RESP-ROUTE", " ".join(parts) + " wrong_target=0")

    def _check_delays_exercised(self) -> None:
        """Each drawn READY stall met a request at the port, else the delay claim is vacuous."""
        c = self.c
        for entry in self.pstall.xz:
            self._fail("CHK-CONC-ALL", entry)
        snap = self.pstall.snap()
        for ch, p in zip(("aw", "w", "ar"), c.p_stall):
            if p and snap[ch] == 0:
                self._fail(
                    "CHK-CONC-ALL",
                    f"drawn READY stall not exercised ch={ch} port_stall_{ch}=0 "
                    f"ready_stall_percent={c.p_stall}",
                )

    async def _s6_to_s9(self) -> None:
        _, st_w = await self._conc("w", "w")
        self._fence("WRITES_3WAY")
        _, st_r = await self._conc("r", "r")
        self._route_row(st_w, st_r)
        self._fence("READS_3WAY")
        await self._conc("mix", "mix")
        self._fence("MIX_3WAY")
        for a, b in (("lsu", "dma"), ("lsu", "sysif"), ("dma", "sysif")):
            await self._conc("pair", "mix", (a, b), extra=f" pair={a}+{b}")
        self._check_delays_exercised()
        self._pass("CHK-CONC-ALL")
        self._fence("PAIRS")

    async def _same_id(self, inits: tuple, op: str):
        c = self.c
        plan = {i: [self._txn(i, op, axi_id=c.same_id) for _ in range(c.same_id_n)] for i in inits}
        view, marks = await self._run_phase(
            f"same_id_{op}", plan, spread=0, hold_lead=self.c.hold_lead
        )
        st = self._account("CHK-ID-ORDER", f"same_id_{op}", plan, view, marks)
        self._tally(st)
        return plan, view, marks, st

    async def _s10_id_order(self) -> None:
        c = self.c
        chk = "CHK-ID-ORDER"
        for inits in (("lsu",), ("lsu", "sysif")):
            plan_r, view_r, marks_r, _ = await self._same_id(inits, "rd")
            rd_end = self.pin_s.mark()
            plan_w, _, _, _ = await self._same_id(inits, "wr")
            pm = marks_r[2]
            pin_ar_ids = [
                x[1]
                for x in self.pin_s.ar[pm[2] : rd_end[2]]
                if x[1] is not None and x[1] >= MIN_ID["s_axi"]
            ]
            port_ar_ids = [r.id for r in view_r.reqs if r.init == "lsu" and r.kind == "rd"]
            ids = f"pin_ar_ids={_listfmt(pin_ar_ids)} port_ar_ids={_listfmt(port_ar_ids)}"
            if (
                len(pin_ar_ids) != c.same_id_n
                or set(pin_ar_ids) != {c.same_id}
                or len(port_ar_ids) != c.same_id_n
                or len(set(port_ar_ids)) != 1
                or None in port_ar_ids
            ):
                self._fail(
                    chk, f"id={c.same_id} inits={'+'.join(inits)} same_id_n={c.same_id_n} {ids}"
                )
            pin_data = self.pin_s.since(pm)["r_data"]
            port_data = view_r.r_data_by_init["lsu"]
            match = sum(1 for a, b in zip(pin_data, port_data) if a == b)
            if len(pin_data) != len(port_data) or match != len(port_data):
                self._fail(
                    chk,
                    f"id={c.same_id} init=lsu master_r={_listfmt(hex(x) for x in pin_data)} "
                    f"port_r={_listfmt(hex(x) for x in port_data)}",
                )
            other = {
                r_word(t.addr + 8 * k)
                for i2 in inits
                if i2 != "lsu"
                for t in plan_r[i2]
                for k in range(t.beats)
            }
            conf = sum(1 for t in plan_r["lsu"] for w in t.words if w in other)
            if conf:
                self._fail(chk, f"id={c.same_id} cross_initiator_confusions={conf}")
            depth = max_outstanding(
                [r for r in view_r.reqs if r.init == "lsu" and r.kind == "rd"], chk
            )
            if depth < 2:
                self._fail(
                    chk,
                    f"id={c.same_id} inits={'+'.join(inits)} "
                    f"same_id_reads_outstanding_max={depth}: no two same-ID reads were "
                    "outstanding at the port at once, so their order is not exercised",
                )
            self._info_row(
                "ID-ORDER",
                f"id={c.same_id} inits={'+'.join(inits)} writes_completion_index="
                + _listfmt(sorted(range(len(plan_w["lsu"])), key=lambda i: plan_w["lsu"][i].c1))
                + " (the completion order of same-ID writes is printed, not compared)",
            )
            self._line(
                chk,
                f"id={c.same_id} inits={'+'.join(inits)} {ids} "
                f"reads_in_order={match}/{len(port_data)} "
                f"same_id_reads_outstanding_max={depth} "
                f"distinct_r_words={len(set(port_data))} cross_initiator_confusions={conf}",
            )
        self._pass(chk)
        self._fence("ID_ORDER")

    # ---- final accounting -----------------------------------------------------------------
    async def _s11_attr_idle(self) -> None:
        c = self.c
        self.delay.stop()
        idle = (
            self.rsp.mark(),
            self.pin_s.mark(),
            self.pin_m.mark(),
            self.dma_tap.mark(),
            self.dma_r.mark(),
        )
        await ClockCycles(self.dut_clk, IDLE_CLOCKS)
        self._wait_window("idle_window", f"clocks={IDLE_CLOCKS}")
        rsp_idle = self.rsp.since(idle[0])
        extra_b = sum(1 for b in rsp_idle if b.ch == "b")
        extra_r = sum(1 for b in rsp_idle if b.ch == "r")
        ps, pm = self.pin_s.since(idle[1]), self.pin_m.since(idle[2])
        extra_b += ps["b"] + pm["b"] + len(self.dma_tap.since(idle[3]).b)
        extra_r += ps["r"] + pm["r"] + len(self.dma_r.window(idle[4]))

        whole = port_view(self.layout, self.out.since(self.m0[0]), self.rsp.since(self.m0[1]))
        reqs = [r for r in whole.reqs if r.init is not None]
        exp_p = {"lsu": out_prot(LSU_PROT), "dma": out_prot(DMA_PROT), "sysif": SYS_PROT}
        seen_u = {i: [] for i in INITS}
        seen_p = {i: [] for i in INITS}
        cross_p = 0
        # The SMU path sets SEP's ID: the grade is 0xF on every request, with
        # AxUSER[11:4] 0, and a replacement visible over the two LSU values
        # sampled at the s_axi handshake (SepSrcIdGrade). No probe shows the
        # DMA master's AxUSER, so its requests carry no issued value.
        self.lsu_mon.stop()
        self.lsu_mon.check(
            self.logger,
            "ATTR-LSU-USER",
            {a: [u] for a, u in self.lsu_issued.items()},
            c.seed,
        )
        grade = SepSrcIdGrade("ATTR")
        for r in reqs:
            if r.unknown:
                self._fail("CHK-ATTR-USER", f"X/Z on a PR-OUT request addr=0x{r.addr or 0:x}")
            seen_u[r.init].append(r.user)
            seen_p[r.init].append(r.prot)
            ep = exp_p[r.init]
            others_p = {exp_p[i] for i in INITS if i != r.init}
            if r.prot != ep and r.prot in others_p:
                cross_p += 1
            if r.init in ("lsu", "dma"):
                issued = self.lsu_mon.first(r.addr) if r.init == "lsu" else None
                why = grade.note(r.user, issued)
                if why is not None:
                    self._fail(
                        "CHK-ATTR-USER",
                        f"init={r.init} addr=0x{r.addr or 0:x} user_seen={r.user} "
                        f"user_issued={issued}: {why}",
                    )
        for init in ("lsu", "dma"):
            if any(p != exp_p[init] for p in seen_p[init]):
                self._fail(
                    "CHK-ATTR-PROT",
                    f"init={init} prot_seen={_setfmt(seen_p[init])} want=0b{exp_p[init]:03b}",
                )
        for init in ("lsu", "dma"):
            if not seen_u[init]:
                self._fail("CHK-ATTR-USER", f"init={init} no request at PR-OUT")
        why = grade.finish(min_nonzero_issued=2)
        if why is not None:
            self._fail(
                "CHK-ATTR-USER",
                f"{why}; lsu_user_seen={_setfmt(seen_u['lsu'])} "
                f"dma_user_seen={_setfmt(seen_u['dma'])}",
            )
        if cross_p:
            self._fail("CHK-ATTR-PROT", f"crossings={cross_p}")
        self.logger.info("%s", grade.chk_line(min_nonzero_issued=2))
        self._emit(
            "CHK-ATTR-USER",
            f"lsu_users_drawn=0x{c.lsu_users[0]:03x},0x{c.lsu_users[1]:03x} {grade.summary()}",
        )

        def pf(vals):
            return "{" + ",".join(f"0b{p:03b}" for p in sorted(set(vals))) + "}"

        lsu_aw = sorted({r.prot for r in reqs if r.init == "lsu" and r.kind == "wr"})
        lsu_ar = sorted({r.prot for r in reqs if r.init == "lsu" and r.kind == "rd"})
        dma_aw = sorted({r.prot for r in reqs if r.init == "dma" and r.kind == "wr"})
        dma_ar = sorted({r.prot for r in reqs if r.init == "dma" and r.kind == "rd"})
        self._emit(
            "CHK-ATTR-PROT",
            f"lsu_awprot={pf(lsu_aw)} lsu_arprot={pf(lsu_ar)} dma_awprot={pf(dma_aw)} "
            f"dma_arprot={pf(dma_ar)} crossings={cross_p}",
        )
        pairs, collisions, ids = id_overlap(whole, "CHK-LSU-DMA-OVERLAP")
        idline = (
            f"lsu_dma_outstanding_pairs={pairs} lsu_ids={_setfmt(ids['lsu'])} "
            f"dma_ids={_setfmt(ids['dma'])} hold_lead_clocks={c.hold_lead}"
        )
        if pairs == 0:
            self._fail(
                "CHK-LSU-DMA-OVERLAP",
                f"{idline}: no LSU request and DMA request were outstanding at the port at "
                "once, so the concurrent-initiator contract is not exercised",
            )
        # No spec sentence states whether concurrent LSU and DMA requests carry
        # distinct AxIDs after the outbound ID widening; logged only.
        self._info_row(
            "ATTR-ID-SHARE",
            f"lsu_dma_outstanding_pairs={pairs} same_id_pairs={collisions} "
            f"lsu_ids={_setfmt(ids['lsu'])} dma_ids={_setfmt(ids['dma'])} "
            f"ids_in_both={_setfmt(ids['lsu'] & ids['dma'])}",
        )
        self._emit("CHK-LSU-DMA-OVERLAP", idline)
        self._pass("CHK-RESP-ROUTE")

        self._check_pin_xz("CHK-B-COUNT", "CHK-R-COUNT")
        whole_s, whole_m = self.pin_s.since(self.m0[2]), self.pin_m.since(self.m0[3])
        t = self.tot
        lsu_aw, lsu_ar_n = whole.n_req("lsu", "wr"), whole.n_req("lsu", "rd")
        dma_aw_n, dma_ar_n = whole.n_req("dma", "wr"), whole.n_req("dma", "rd")
        dt = self.dma_tap.between(self.m0[4], idle[3])
        dma_aw_m, dma_b_m = len(dt.aw), len(dt.b)
        dr = self.dma_r.window(self.m0[5], idle[4])
        dma_ar_m, dma_r_m, dma_rlast_m = len(dt.ar), len(dr), sum(dr)
        dma_r_want = _r_want(dt.ar)
        if whole_s["b"] != lsu_aw or whole.b_by_init["lsu"] != lsu_aw:
            self._fail("CHK-B-COUNT", f"lsu_aw={lsu_aw} lsu_b={whole_s['b']}")
        if whole.b_by_init["dma"] != dma_aw_n:
            self._fail("CHK-B-COUNT", f"dma_aw={dma_aw_n} dma_port_b={whole.b_by_init['dma']}")
        if dma_b_m != dma_aw_m or dma_aw_m < dma_aw_n:
            self._fail("CHK-B-COUNT", f"dma_master_aw={dma_aw_m} dma_master_b={dma_b_m}")
        if whole.b_total != len([r for r in whole.reqs if r.kind == "wr"]):
            self._fail("CHK-B-COUNT", f"port_b={whole.b_total}")
        if extra_b:
            self._fail("CHK-B-COUNT", f"extra_b_after_idle={extra_b}")
        self._emit(
            "CHK-B-COUNT",
            f"lsu_aw={lsu_aw} lsu_b={whole_s['b']} dma_aw={dma_aw_n} "
            f"dma_port_b={whole.b_by_init['dma']} dma_master_aw={dma_aw_m} "
            f"dma_master_b={dma_b_m} extra_b_after_idle={extra_b}",
        )
        reads_issued = t["lsu"].get("rd", 0)
        if whole_s["r"] != whole.r_beats_by_init["lsu"] or whole.r_beats_by_init["lsu"] != sum(
            (r.length or 0) + 1 for r in whole.reqs if r.init == "lsu" and r.kind == "rd"
        ):
            self._fail("CHK-R-COUNT", f"lsu_ar={lsu_ar_n} lsu_r={whole_s['r']}")
        if whole.r_beats_by_init["dma"] != dma_ar_n:
            self._fail(
                "CHK-R-COUNT", f"dma_ar={dma_ar_n} dma_port_r={whole.r_beats_by_init['dma']}"
            )
        if (
            dma_r_want is None
            or dma_r_m != dma_r_want
            or dma_rlast_m != dma_ar_m
            or dma_ar_m < dma_ar_n
            or self.dma_r.xz
        ):
            self._fail(
                "CHK-R-COUNT",
                f"dma_master_ar={dma_ar_m} dma_master_r={dma_r_m} want_r={dma_r_want} "
                f"dma_master_rlast={dma_rlast_m} xz={self.dma_r.xz[:4]}",
            )
        if whole_s["rlast"] != reads_issued:
            self._fail("CHK-R-COUNT", f"rlast_ok={whole_s['rlast']} reads={reads_issued}")
        if extra_r:
            self._fail("CHK-R-COUNT", f"extra_r_after_idle={extra_r}")
        self._emit(
            "CHK-R-COUNT",
            f"lsu_ar={lsu_ar_n} lsu_r={whole_s['r']} dma_ar={dma_ar_n} "
            f"dma_port_r={whole.r_beats_by_init['dma']} dma_master_ar={dma_ar_m} "
            f"dma_master_r={dma_r_m} want_r={dma_r_want} dma_master_rlast={dma_rlast_m} "
            f"rlast_ok={whole_s['rlast']} extra_r_after_idle={extra_r}",
        )

        chk = "CHK-SYSIF-NO-OUTBOUND-PATH"
        n = self.sys_neg
        floor = 2 * c.n_sys_single + 2 * c.n_bursts
        reached = whole.n_req("sysif", "wr") + whole.n_req("sysif", "rd")
        if reached:
            self._fail(chk, f"sysif requests at PR-OUT={reached}")
        if whole.unattributed:
            self._fail(
                chk,
                f"{whole.unattributed} PR-OUT request(s) outside the slots of the page: "
                f"{_unattributed(whole)}",
            )
        if n["issued"] < floor or n["decerr"] != n["issued"]:
            self._fail(chk, f"issued={n['issued']} floor={floor} decerr={n['decerr']}")
        # The filter admitted every SMN inbound access: one PR-INFLT AW per
        # write and one AR per read, each in the SMN slot of the page.
        inflt_aw = [b for b in self.inflt.beats if b.ch == "aw"]
        inflt_ar = [b for b in self.inflt.beats if b.ch == "ar"]
        off_slot = [b.fmt() for b in inflt_aw + inflt_ar if self.layout.owner(b.addr) != "sysif"]
        if len(inflt_aw) != n["writes"] or len(inflt_ar) != n["reads"] or off_slot:
            self._fail(
                chk,
                f"inbound filter output (PR-INFLT) aw={len(inflt_aw)} writes={n['writes']} "
                f"ar={len(inflt_ar)} reads={n['reads']} off_slot={off_slot[:3]}: the DECERR "
                "is not shown to come from the routing decode past the filter",
            )
        if (
            whole_m["b"] != n["writes"]
            or whole_m["r"] != n["beats"]
            or whole_m["rlast"] != n["reads"]
        ):
            self._fail(
                chk,
                f"sysif_b={whole_m['b']} writes={n['writes']} sysif_r={whole_m['r']} "
                f"beats={n['beats']} rlast={whole_m['rlast']} reads={n['reads']}",
            )
        self._emit(
            chk,
            f"issued={n['issued']} floor={floor} decerr={n['decerr']} reached_pr_out={reached} "
            f"outside_slots={whole.unattributed} "
            f"inflt_aw={len(inflt_aw)} inflt_ar={len(inflt_ar)} "
            f"b_at_master={whole_m['b']} writes={n['writes']} r_at_master={whole_m['r']} "
            f"beats={n['beats']} r_beats_decerr={whole_m['r_resp'].count(RESP_DECERR)} "
            f"rlast={whole_m['rlast']} reads={n['reads']}",
        )
        self._fence("ATTR_AND_IDLE")

    # ---- forward legs: responder READY stall and LSU response collision ----
    @staticmethod
    def _lsu_kw(addr: int, write: bool = False) -> dict:
        return lsu_kw(addr, LSU_PROT, write)

    async def _fwd_wait(self, evs, what: str) -> int:
        for n in range(FWD_DRAIN):
            if all(ev.is_set() for ev in evs):
                self.fwd_used.append(n)
                return n
            await RisingEdge(self.dut_clk)
        if all(ev.is_set() for ev in evs):
            self.fwd_used.append(FWD_DRAIN)
            return FWD_DRAIN
        done = sum(1 for ev in evs if ev.is_set())
        msg = f"{what}: {done}/{len(evs)} completed in {FWD_DRAIN} clocks"
        self.logger.error("GUARD-FWD-LIVE FAIL: %s", msg)
        raise AssertionError(f"GUARD-FWD-LIVE FAIL: {msg}")

    def _fwd_fail(self, chk: str, msg: str) -> None:
        self.logger.error("%s FAIL: %s", chk, msg)
        raise AssertionError(f"{chk} FAIL: {msg}")

    def _fwd_missing(self, name: str, msg: str) -> None:
        self.logger.error("CTRL-MISSING %s: %s", name, msg)
        raise AssertionError(f"CTRL-MISSING {name}: {msg}")

    def _fwd_hold(self, on: bool) -> None:
        cocotb.top.smn_outbound_resp_hold_i.value = int(on)

    def _fwd_stall(self, bits: int) -> None:
        cocotb.top.smn_outbound_ready_stall_i.value = bits

    def _fwd_not_at_pins(self, ch: str, c0: int, want: list[tuple[int, int]]) -> list[str]:
        """The (ID, address) pairs of ``want`` that ``s_axi`` neither offers nor takes after c0."""
        pin = self.pin_s
        seen = {x[1:] for x in (*getattr(pin, ch), *getattr(pin, f"{ch}_stalls")) if x[0] > c0}
        return [f"ID-{i} 0x{a:08x}" for i, a in want if (i, a) not in seen]

    async def _fwd_window(self, valid) -> int:
        """Wait FWD_HOLD clocks; return the clocks ``valid`` reads 1."""
        n = 0
        for _ in range(FWD_HOLD):
            await RisingEdge(self.dut_clk)
            n += str(valid.value) == "1"
        return n

    @staticmethod
    def _lane(data: int, addr: int) -> int:
        return (data >> (32 * ((addr >> 2) & 1))) & 0xFFFF_FFFF

    async def _fwd_read(self, drv, addr: int) -> tuple[int, int]:
        ev = drv.init_read(addr, 4, arid=0, **self._lsu_kw(addr))
        await self._fwd_wait([ev], f"read 0x{addr:08x}")
        return int(ev.data.resp), int.from_bytes(bytes(ev.data.data), "little") & 0xFFFF_FFFF

    @staticmethod
    def _fwd_scratch() -> list:
        """The writable registers of the cold scratch block."""
        return [
            i
            for i in iter_register_walk().regs
            if i.block == "SEP_SCRATCH_WRAP_SCRATCH_COLD" and write_mask(i)
        ]

    async def _fwd_legs(self, seed: int) -> None:
        """Requests queued behind a stalled subordinate, and response collisions at the LSU port.

        CTRL-FWD-STALL: with the responder holding AW (AR) READY low, an
        ID-1 access to the outbound window, then ID-2 and ID-3 accesses to two
        SEP scratch words. Over the FWD_HOLD-clock window, at least four times
        the lone scratch latency, PR-OUT shows AW (AR) VALID and no handshake
        of the outbound access, and each scratch access is offered or taken at
        ``s_axi`` before the release. The scratch responses in the window are
        logged as INFO-FWD-HOL and not graded: AXI does not order different
        IDs.
        CHK-FWD-STALL: every request gets one response with its own ID
        (IHI 0022E A5.1), all OKAY (A3.4.4). The ID-1 response comes after the
        release: the access carries AxCACHE 0b0000 (Device Non-bufferable), so its response
        comes from the final destination (IHI 0022E A4.4.1), which does not
        respond before it accepts the address (A3.3.1). The ID-2 and ID-3
        responses can come in the stall. The store shows one AW and one W beat
        at PR-OUT, with its data and the strobes of its four bytes
        (``hw/sys/sep/doc/fabric.adoc:186-194``). The ID-1 read returns the
        outbound word ({~a, a} of its address, the responder's read data) and
        the ID-2 and ID-3 reads the scratch values; each scratch word reads
        back the value written to it.
        CTRL-FWD-COLL: three held outbound reads (writes) are released, the
        last one after FWD_GAP more clocks of hold, while one SEP SRAM read
        (write) is in flight, issued so that its response is due at the skew;
        for reads and for writes, in at least FWD_COLL_MIN trials the SRAM R
        (B) handshake at the LSU pins falls between the first and the last
        outbound one.
        CHK-FWD-COLL: every read of the trials, the calibration trial included,
        returns its own word with OKAY and every write answers OKAY; the SRAM
        word reads back its last value.
        """
        rng = SepSeededRng(seed ^ _FWD_SALT)
        self.delay.stop()
        drv = self.env.axi_agent.driver.axi.driver
        scratch = self._fwd_scratch()
        regs = rng.sample(scratch, 2)
        vals = [touch_write_value(i.reset, write_mask(i), rng) for i in regs]
        skews = list(FWD_SKEWS)
        rng.shuffle(skews)
        self.logger.info(
            "FWD config: seed=%d scratch=%s skews=%s sram=0x%08x",
            seed,
            [i.name for i in regs],
            skews,
            FWD_SRAM,
        )
        await self._fwd_stall_leg(drv, regs, vals)
        await self._fwd_collide(drv, skews, rng)

    async def _fwd_stall_leg(self, drv, regs, vals) -> None:
        pin = self.pin_s
        ev = drv.init_read(regs[0].addr, 4, arid=0, **self._lsu_kw(regs[0].addr))
        lone = await self._fwd_wait([ev], "lone scratch read")
        if lone * 4 > FWD_HOLD:
            self._fwd_missing("FWD-STALL", f"lone scratch read {lone} clocks, hold {FWD_HOLD}")
        bad: list[str] = []
        for kind in ("b", "r"):
            out_addr = self.layout.alloc("lsu", 8)
            if kind == "b":
                ch, bits, valid = "aw", STALL_AW, cocotb.top.pr_out_awvalid_o
            else:
                ch, bits, valid = "ar", STALL_AR, cocotb.top.pr_out_arvalid_o
            m, mo, c0 = pin.mark(), self.out.mark(), pin.cycles
            self._fwd_stall(bits)
            try:
                if kind == "b":
                    evs = [
                        drv.init_write(
                            out_addr,
                            ~out_addr & 0xFFFF_FFFF,
                            awid=1,
                            **self._lsu_kw(out_addr, write=True),
                        )
                    ]
                else:
                    evs = [drv.init_read(out_addr, 4, arid=1, **self._lsu_kw(out_addr))]
                await ClockCycles(self.dut_clk, FWD_LEAD)
                for axi_id, info, v in ((2, regs[0], vals[0]), (3, regs[1], vals[1])):
                    if kind == "b":
                        evs.append(
                            drv.init_write(
                                info.addr, v, awid=axi_id, **self._lsu_kw(info.addr, write=True)
                            )
                        )
                    else:
                        evs.append(
                            drv.init_read(info.addr, 4, arid=axi_id, **self._lsu_kw(info.addr))
                        )
                waiting = await self._fwd_window(valid)
                early = out_addr in self.out.addrs(mo, ch)
                in_stall = pin.b[m[1] :] if kind == "b" else pin.r[m[3] :]
                held = len(in_stall)
                own_early = [x[:3] for x in in_stall if x[1] == 1]
                late = self._fwd_not_at_pins(ch, c0, [(2, regs[0].addr), (3, regs[1].addr)])
            finally:
                self._fwd_stall(0)
            await self._fwd_wait(evs, f"{kind} stall set")
            await ClockCycles(self.dut_clk, 4)
            self._check_pin_xz("CHK-FWD-STALL", "CHK-FWD-STALL")
            line = (
                f"kind={kind} PR-OUT {ch}valid clocks in the stall={waiting} outbound {ch} "
                f"handshake in the stall={early} follow-on {ch} at s_axi before the release="
                f"{2 - len(late)}/2 not_at_s_axi={late} window={FWD_HOLD} lone={lone}"
            )
            if waiting == 0 or early or late:
                self._fwd_missing("FWD-STALL", line)
            self.logger.info("CTRL-FWD-STALL seen: %s", line)
            self.logger.info(
                "INFO-FWD-HOL kind=%s scratch responses at the pins in the %d-clock stall=%d",
                kind,
                FWD_HOLD,
                held,
            )
            if own_early:
                bad.append(f"{kind}: ID-1 response before the release {own_early}")
            if kind == "b":
                aws = self.out.since(mo, "aw")
                ws = self.out.since(mo, "w")
                store = f"aw={[b.fmt() for b in aws]} w={[b.fmt() for b in ws]}"
                want_w = (~out_addr & 0xFFFF_FFFF, 0xF << (4 * ((out_addr >> 2) & 1)))
                got_w = [
                    (None if b.data is None else self._lane(b.data, out_addr), b.strb) for b in ws
                ]
                if [b.addr for b in aws] != [out_addr] or got_w != [want_w]:
                    bad.append(
                        f"b: PR-OUT {store}, want one aw 0x{out_addr:08x} and one w "
                        f"data 0x{want_w[0]:08x} strb 0x{want_w[1]:02x}"
                    )
            rsp = pin.b[m[1] :] if kind == "b" else pin.r[m[3] :]
            if sorted(x[1] for x in rsp) != [1, 2, 3] or any(x[2] != RESP_OKAY for x in rsp):
                bad.append(f"{kind}: responses {[(x[1], x[2]) for x in rsp]}, want IDs 1..3 OKAY")
            elif kind == "r":
                plan = {
                    1: (out_addr, r_lane32(out_addr), 0xFFFF_FFFF),
                    2: (regs[0].addr, vals[0], write_mask(regs[0])),
                    3: (regs[1].addr, vals[1], write_mask(regs[1])),
                }
                for x in rsp:
                    addr, want, mask = plan[x[1]]
                    got = None if x[3] is None else self._lane(x[3], addr)
                    if got is None or (got & mask) != (want & mask):
                        bad.append(f"r: ID-{x[1]} data {got} want 0x{want:08x}")
        for info, v in zip(regs, vals):
            resp, got = await self._fwd_read(drv, info.addr)
            if resp != RESP_OKAY or (got & write_mask(info)) != (v & write_mask(info)):
                bad.append(f"{info.name} resp={resp} read 0x{got:08x} want 0x{v:08x}")
        if bad:
            self._fwd_fail("CHK-FWD-STALL", "; ".join(bad[:6]))
        self.logger.info(
            "CHK-FWD-STALL PASS: one OKAY response per request on IDs 1..3, no ID-1 response "
            "before the release (b, r), own read data (outbound word, scratch values); store at "
            "PR-OUT %s; %d scratch words hold their values",
            store,
            len(regs),
        )

    async def _fwd_collide(self, drv, skews, rng) -> None:
        """The collision trials (CTRL-FWD-COLL and CHK-FWD-COLL of ``_fwd_legs``).

        Per kind, a lone SRAM access gives the clocks from its issue to its
        response at the LSU pins, and a trial without an SRAM access gives the
        clocks from the release to each outbound response there. A skew trial
        issues the SRAM access so that its response is due ``skew`` clocks
        after the first outbound one. At skew 1 it can meet the second outbound
        response: whichever goes first, the other goes in the gap. At skews 2
        to FWD_GAP + 1 it is due in the gap. So FWD_COLL_MIN skews per kind are
        aimed to meet the control. The aim uses the measured latencies, so a
        trial can miss. A tie with the first or the last outbound response
        (skews 0 and FWD_GAP + 2) can also meet the control, and counts.
        """
        pin = self.pin_s
        sram_lat = {}
        for kind in ("b", "r"):
            m, issue = pin.mark(), pin.cycles
            ev, val = self._fwd_sram(drv, kind, rng)
            await self._fwd_wait([ev], f"{kind} lone SRAM access")
            await ClockCycles(self.dut_clk, 4)
            rsp = pin.b[m[1] :] if kind == "b" else pin.r[m[3] :]
            if not rsp:
                self._fwd_missing("FWD-COLL", f"{kind}: no response of the lone SRAM access")
            sram_lat[kind] = rsp[0][0] - issue
            if kind == "b":
                sram_val = val
        bad: list[str] = []
        hits = {"r": {}, "b": {}}
        out_at = {}
        hold_at = {0: False, FWD_OUT_N - 1: True, FWD_OUT_N - 1 + FWD_GAP: False}
        trials = 0
        for kind in ("r", "b"):
            for skew in [None, *skews]:
                addrs = [self.layout.alloc("lsu", 8) for _ in range(FWD_OUT_N)]
                m = pin.mark()
                self._fwd_hold(True)
                await ClockCycles(self.dut_clk, 2)
                if kind == "r":
                    evs = [
                        drv.init_read(a, 4, arid=1 + k, **self._lsu_kw(a))
                        for k, a in enumerate(addrs)
                    ]
                else:
                    evs = [
                        drv.init_write(
                            a, rng.getrandbits(32), awid=1 + k, **self._lsu_kw(a, write=True)
                        )
                        for k, a in enumerate(addrs)
                    ]
                await ClockCycles(self.dut_clk, FWD_LEAD * 2)
                # Clock 0 is the release; the SRAM access can go before it.
                issue_at = 0 if skew is None else out_at[kind][0] + skew - sram_lat[kind]
                first = min(0, issue_at)
                release = pin.cycles - first
                sram_ev = None
                # At skew 0 a third response is queued right behind the collision.
                holds = {0: False} if skew == 0 else hold_at
                for t in range(first, max(*hold_at, issue_at) + 1):
                    if t in holds:
                        self._fwd_hold(holds[t])
                    if skew is not None and t == issue_at:
                        sram_ev = self._fwd_sram(drv, kind, rng)
                    await RisingEdge(self.dut_clk)
                all_evs = evs + ([sram_ev[0]] if sram_ev else [])
                await self._fwd_wait(all_evs, f"{kind} collision trial skew={skew}")
                await ClockCycles(self.dut_clk, 4)
                self._check_pin_xz("CHK-FWD-COLL", "CHK-FWD-COLL")
                rsp = pin.b[m[1] :] if kind == "b" else pin.r[m[3] :]
                out_c = [x[0] for x in rsp if x[1] in (1, 2, 3)]
                want_n = FWD_OUT_N + int(sram_ev is not None)
                if any(x[2] != RESP_OKAY for x in rsp) or len(rsp) != want_n:
                    bad.append(f"{kind} skew={skew}: responses {[(x[1], x[2]) for x in rsp]}")
                if skew is None:
                    if not out_c:
                        self._fwd_missing(
                            "FWD-COLL", f"{kind}: calibration saw no outbound response"
                        )
                    out_at[kind] = [c - release for c in out_c]
                else:
                    trials += 1
                    sram_c = [x[0] for x in rsp if x[1] == 0]
                    hits[kind][skew] = int(
                        len(out_c) == FWD_OUT_N
                        and bool(sram_c)
                        and out_c[0] < sram_c[0] < out_c[-1]
                    )
                if kind == "r":
                    for x in rsp:
                        if x[1] in (1, 2, 3):
                            a = addrs[x[1] - 1]
                            want = r_lane32(a)
                        else:
                            a, want = FWD_SRAM, sram_val
                        got = None if x[3] is None else self._lane(x[3], a)
                        if got != want:
                            bad.append(f"r skew={skew} id={x[1]} data {got} want 0x{want:08x}")
                elif sram_ev is not None:
                    sram_val = sram_ev[1]
        resp, got = await self._fwd_read(drv, FWD_SRAM)
        if resp != RESP_OKAY or got != sram_val:
            bad.append(f"SRAM 0x{FWD_SRAM:08x} resp={resp} read 0x{got:08x} want 0x{sram_val:08x}")
        n_hit = {kind: sum(h.values()) for kind, h in hits.items()}
        line = (
            f"trials={trials} r_interleaved={n_hit['r']} b_interleaved={n_hit['b']} "
            f"min={FWD_COLL_MIN} r_hits_per_skew={dict(sorted(hits['r'].items()))} "
            f"b_hits_per_skew={dict(sorted(hits['b'].items()))} sram_lat={sram_lat} "
            f"out_at={out_at} skews={list(skews)}"
        )
        if min(n_hit.values()) < FWD_COLL_MIN:
            self._fwd_missing("FWD-COLL", line)
        self.logger.info("CTRL-FWD-COLL seen: %s", line)
        if bad:
            self._fwd_fail("CHK-FWD-COLL", "; ".join(bad[:6]))
        self.logger.info(
            "CHK-FWD-COLL PASS: %d collision trials, every read returned its own word with OKAY, "
            "every write OKAY, SRAM holds 0x%08x",
            trials,
            sram_val,
        )

    def _fwd_sram(self, drv, kind: str, rng):
        """Issue one ID-0 access to the SRAM word; return (event, written value)."""
        if kind == "r":
            return drv.init_read(FWD_SRAM, 4, arid=0, **self._lsu_kw(FWD_SRAM)), None
        v = rng.getrandbits(32)
        return drv.init_write(FWD_SRAM, v, awid=0, **self._lsu_kw(FWD_SRAM, write=True)), v

    # ---- forward leg: the Secure DMA as a fifth initiator behind the hold ----
    async def _lsu_acc(self, drv, write: bool, addr: int, data: int = 0) -> tuple[int, int]:
        """One LSU-shaped ID-0 access, bounded; returns (resp, read data)."""
        if write:
            ev = drv.init_write(addr, data, awid=0, **self._lsu_kw(addr, write=True))
        else:
            ev = drv.init_read(addr, 4, arid=0, **self._lsu_kw(addr))
        await self._fwd_wait([ev], f"{'write' if write else 'read'} 0x{addr:08x}")
        rdata = 0 if write else int.from_bytes(bytes(ev.data.data), "little") & 0xFFFF_FFFF
        return int(ev.data.resp), rdata

    async def _lsu_csr(self, drv, addr: int, data: int) -> None:
        resp, _ = await self._lsu_acc(drv, True, addr, data)
        if resp != RESP_OKAY:
            self._fwd_fail("CHK-FWD-DMA", f"CSR write 0x{addr:08x} resp={resp}")

    async def _fwd_dma_leg(self, run) -> None:
        """Await the DMA forward leg ``run``; then stall and hold off and STATUS clear."""
        drv = self.env.axi_agent.driver.axi.driver
        failed = True
        try:
            await run
            failed = False
        finally:
            self._fwd_stall(0)
            self._fwd_hold(False)
            try:
                resp, _ = await self._lsu_acc(drv, True, STATUS, ST_CLEAN_W1C)
            except AssertionError:
                if not failed:
                    raise
            else:
                if not failed and resp != RESP_OKAY:
                    self._fwd_fail("CHK-FWD-DMA", f"STATUS clean write resp={resp}")

    async def _fwd_dma_setup(self, drv, src: int, dst: int) -> None:
        """Clear STATUS, open the enabled memory range and program one 4-byte transfer.

        GUARD-FWD-DMA-RANGE: the range covers the whole 32-bit space with
        RANGE_VALID set, and the read-back covers ``src`` and ``dst``.
        """
        await self._lsu_csr(drv, STATUS, ST_CLEAN_W1C)
        valid = SECURE_DMA.field_mask("RANGE_VALID", "range_valid")
        await self._lsu_csr(drv, RANGE_BASE, 0)
        await self._lsu_csr(drv, RANGE_LIMIT, 0xFFFF_FFFF)
        await self._lsu_csr(drv, RANGE_VALID, valid)
        rb = [await self._lsu_acc(drv, False, a) for a in (RANGE_BASE, RANGE_LIMIT, RANGE_VALID)]
        lo, hi = min(src, dst), max(src, dst) + 3
        line = (
            f"resp={[r for r, _ in rb]} base=0x{rb[0][1]:08x} limit=0x{rb[1][1]:08x} "
            f"valid=0x{rb[2][1]:08x} covers 0x{lo:08x}..0x{hi:08x}"
        )
        if (
            any(r != RESP_OKAY for r, _ in rb)
            or not rb[2][1] & valid
            or rb[0][1] > lo
            or rb[1][1] < hi
        ):
            self.logger.error("GUARD-FWD-DMA-RANGE FAIL: %s", line)
            raise AssertionError(f"GUARD-FWD-DMA-RANGE FAIL: {line}")
        self.logger.info("GUARD-FWD-DMA-RANGE seen: %s", line)
        xfer = {
            "SRC_ADDR_LO": src,
            "SRC_ADDR_HI": 0,
            "DST_ADDR_LO": dst,
            "DST_ADDR_HI": 0,
            "TOTAL_DATA_SIZE": 4,
            "CHUNK_DATA_SIZE": 4,
            "TRANSFER_WIDTH": transfer_width_word(2),
            "SRC_CONFIG": addr_cfg(True, False),
            "DST_CONFIG": addr_cfg(True, False),
        }
        for name in XFER_REGS:
            await self._lsu_csr(drv, SECURE_DMA.addr(name), xfer[name])

    async def _fwd_dma_poll(self, drv) -> tuple[int, int]:
        """(resp, STATUS) after DONE, ERROR or a non-OKAY read, or after FWD_DMA_POLLS reads."""
        resp, st = RESP_OKAY, 0
        for _ in range(FWD_DMA_POLLS):
            resp, st = await self._lsu_acc(drv, False, STATUS)
            if resp != RESP_OKAY or st & (ST_DONE | ST_ERROR):
                break
        return resp, st

    async def _fwd_dma_done(self, drv, st_resp: int, st: int) -> list[str]:
        """Grade the last poll read, ERROR_CODE and the RW1C clear of DONE; return the failures."""
        bad: list[str] = []
        done, err = int(bool(st & ST_DONE)), int(bool(st & ST_ERROR))
        if st_resp != RESP_OKAY or done != 1 or err != 0:
            bad.append(
                f"STATUS resp={st_resp} 0x{st:08x} done={done} error={err} "
                f"want resp={RESP_OKAY} done=1 error=0"
            )
        resp, code = await self._lsu_acc(drv, False, ERROR_CODE)
        if resp != RESP_OKAY or code != 0:
            bad.append(f"ERROR_CODE resp={resp} 0x{code:08x} want 0")
        await self._lsu_csr(drv, STATUS, ST_DONE)
        resp, st1 = await self._lsu_acc(drv, False, STATUS)
        if resp != RESP_OKAY or st1 & (ST_DONE | ST_BUSY):
            bad.append(f"STATUS after the RW1C write resp={resp} 0x{st1:08x}, DONE or BUSY not 0")
        return bad

    async def _fwd_dma_run(self, seed: int) -> None:
        """The Secure DMA reads a stalled outbound word and LSU loads follow it.

        CTRL-FWD-DMA-CONC: with the responder holding AR READY low, CONTROL.GO
        is written from the LSU and PR-OUT shows AR VALID, the DMA's read of
        its source; the LSU then loads one outbound word on ID 1 and two
        scratch words on IDs 2 and 3. Over the FWD_HOLD-clock window PR-OUT
        shows AR VALID and no AR handshake of the DMA source or the LSU
        outbound word, and PR-OUT-RSP no R beat, and each load is offered or
        taken at ``s_axi`` before the release; after the release PR-OUT shows
        both AR handshakes. The scratch responses in the window are
        logged as INFO-FWD-DMA-HOL and not graded.
        CHK-FWD-DMA: after the release every STATUS read of the poll answers
        OKAY (IHI 0022 A3.4.4), the last one reads DONE 1 and ERROR 0, and
        ERROR_CODE reads 0 (``hw/sys/sep/doc/dma.adoc``, Completion
        Reporting); the RW1C write of DONE reads back DONE 0 and BUSY 0; the
        destination SRAM word holds the responder word of the source address
        ({~a, a}, ``docs/SEP_TB_ARCH.adoc``).
        CHK-FWD-DMA-LSU: one OKAY response per load with its own ID (IHI 0022E
        A5.1): the ID-1 load returns the outbound word, the ID-2 and ID-3 loads
        their scratch values.
        GUARD-FWD-DMA-RANGE: the leg programs the enabled memory range to the
        whole 32-bit space with RANGE_VALID set, and the read-back covers the
        source and destination words (``secure_dma.rdl``,
        ``ENABLED_MEMORY_RANGE_BASE``, ``ENABLED_MEMORY_RANGE_LIMIT`` inclusive,
        ``RANGE_VALID``).
        """
        rng = SepSeededRng(seed ^ _FWD_DMA_SALT)
        drv = self.env.axi_agent.driver.axi.driver
        scratch = self._fwd_scratch()
        regs = rng.sample(scratch, 2)
        vals = [touch_write_value(i.reset, write_mask(i), rng) for i in regs]
        dst = DMA_DST + 16 * rng.randrange(0, DMA_STAGE_BYTES // 16)
        lsu_out = self.layout.alloc("lsu", 8)
        dma_out = self.layout.alloc("dma", 4)
        src = dma_out
        self.logger.info(
            "FWD-DMA config: seed=%d scratch=%s dst=0x%08x lsu_out=0x%08x dma_out=0x%08x",
            seed,
            [i.name for i in regs],
            dst,
            lsu_out,
            dma_out,
        )
        want_dst = r_lane32(dma_out)
        for info, v in zip(regs, vals):
            await self._lsu_csr(drv, info.addr, v)
        await self._lsu_csr(drv, dst, ~want_dst & 0xFFFF_FFFF)
        await self._fwd_dma_setup(drv, src, dst)

        pin = self.pin_s
        valid = cocotb.top.pr_out_arvalid_o
        m, mo, mr, c0 = pin.mark(), self.out.mark(), self.rsp.mark(), pin.cycles
        self._fwd_stall(STALL_AR)
        try:
            await self._lsu_csr(drv, CONTROL, control_word(initial=1, go=1))
            go_seen = False
            for _ in range(FWD_DRAIN):
                if str(valid.value) == "1":
                    go_seen = True
                    break
                await RisingEdge(self.dut_clk)
            evs = [drv.init_read(lsu_out, 4, arid=1, **self._lsu_kw(lsu_out))]
            for axi_id, info in ((2, regs[0]), (3, regs[1])):
                evs.append(drv.init_read(info.addr, 4, arid=axi_id, **self._lsu_kw(info.addr)))
            waiting = await self._fwd_window(valid)
            early = [a for a in (src, lsu_out) if a in self.out.addrs(mo, "ar")]
            out_r = self.rsp.count(mr, "r")
            held = len(pin.r[m[3] :])
            late = self._fwd_not_at_pins(
                "ar", c0, [(1, lsu_out), (2, regs[0].addr), (3, regs[1].addr)]
            )
        finally:
            self._fwd_stall(0)
        await self._fwd_wait(evs, "DMA leg LSU loads")
        self._check_pin_xz("CHK-FWD-DMA-LSU", "CHK-FWD-DMA-LSU")
        st_resp, st = await self._fwd_dma_poll(drv)
        out_ar = self.out.addrs(mo, "ar")
        line = (
            f"PR-OUT arvalid after GO={go_seen} arvalid clocks in the stall={waiting} "
            f"ar handshakes in the stall={[hex(a) for a in early]} PR-OUT-RSP r in the stall="
            f"{out_r} loads at s_axi before the release={3 - len(late)}/3 not_at_s_axi={late} "
            f"ar after the release lsu_out={lsu_out in out_ar} dma_src={src in out_ar} "
            f"window={FWD_HOLD}"
        )
        if (
            not go_seen
            or waiting == 0
            or early
            or out_r != 0
            or late
            or lsu_out not in out_ar
            or src not in out_ar
        ):
            self._fwd_missing("FWD-DMA-CONC", line)
        self.logger.info("CTRL-FWD-DMA-CONC seen: %s", line)
        self.logger.info(
            "INFO-FWD-DMA-HOL scratch responses at the pins in the %d-clock stall=%d",
            FWD_HOLD,
            held,
        )

        bad = await self._fwd_dma_done(drv, st_resp, st)
        resp, got = await self._lsu_acc(drv, False, dst)
        if resp != RESP_OKAY or got != want_dst:
            bad.append(f"dst 0x{dst:08x} resp={resp} read 0x{got:08x} want 0x{want_dst:08x}")
        if bad:
            self._fwd_fail("CHK-FWD-DMA", "; ".join(bad))
        self.logger.info(
            "CHK-FWD-DMA PASS: STATUS resp=%d done=1 error=0, ERROR_CODE 0, DONE and BUSY read 0 "
            "after the RW1C write, dst 0x%08x holds 0x%08x (responder word of 0x%08x)",
            st_resp,
            dst,
            want_dst,
            dma_out,
        )

        rsp = [x for x in pin.r[m[3] :] if x[1] in (1, 2, 3)]
        plan = {
            1: (lsu_out, r_lane32(lsu_out), 0xFFFF_FFFF),
            2: (regs[0].addr, vals[0], write_mask(regs[0])),
            3: (regs[1].addr, vals[1], write_mask(regs[1])),
        }
        bad = []
        if sorted(x[1] for x in rsp) != [1, 2, 3] or any(x[2] != RESP_OKAY for x in rsp):
            bad.append(f"responses {[(x[1], x[2]) for x in rsp]}, want IDs 1..3 OKAY")
        else:
            for x in rsp:
                addr, want, mask = plan[x[1]]
                got = None if x[3] is None else self._lane(x[3], addr)
                if got is None or (got & mask) != (want & mask):
                    bad.append(f"id={x[1]} 0x{addr:08x} data {got} want 0x{want:08x}")
        if bad:
            self._fwd_fail("CHK-FWD-DMA-LSU", "; ".join(bad))
        self.logger.info(
            "CHK-FWD-DMA-LSU PASS: one OKAY response per load on IDs 1..3 with its own data "
            "(outbound word, scratch values)"
        )

    # ---- forward leg: LSU accesses while a DMA access to another port is open ----
    async def _fwd_order_run(self, seed: int) -> None:
        """LSU accesses issued while a DMA access to another port is open.

        With the responder holding R (B) VALID, the DMA reads (writes) one
        outbound word; once its request is past PR-OUT, the LSU issues an
        ID-0 access to a cold scratch register, a different port of the system
        peripherals, and ID-1 to ID-3 accesses to three outbound words. The
        responder hold stays on for FWD_HOLD clocks after the LSU accesses. The
        read half runs first, then the write half.

        CTRL-FWD-ORDER-RD (-WR): PR-OUT shows the DMA request once in the
        window and, up to DMA DONE, no beat outside this leg: no request of the
        other direction, no W beat in the read half and no address other than
        the DMA word and the three outbound words. PR-OUT-RSP shows no B or R
        beat up to the end of the FWD_HOLD window, so the DMA access is open
        for the whole window; in the window the ID-0 LSU access handshakes at
        ``s_axi`` and at least one LSU request handshakes at the request input
        of the system peripherals (``pr_alias_in_*``); no watched bit reads X or
        Z.
        OBS-FWD-ORDER-HOLD: the READY level of that input before the LSU
        accesses and at the window end, and the LSU requests at PR-OUT and the
        LSU responses in the window. No specification text states whether an
        LSU access waits for an open DMA access to another port.
        CHK-FWD-ORDER-RD: each of IDs 0 to 3 gets one OKAY R
        (IHI 0022E A5.1, A5.3.1); the ID-0 load returns the scratch value under its write
        mask (``hw/sys/sep/regs/blocks/sep_scratch/sep_scratch.rdl``), the ID-1
        to ID-3 loads the responder word of their address ({~a, a},
        ``docs/SEP_TB_ARCH.adoc``); PR-OUT shows one AR per outbound load and
        one for the DMA read;
        every STATUS read of the poll answers OKAY (IHI 0022 A3.4.4) and the
        last one reads DONE 1 and ERROR 0, ERROR_CODE 0 and the RW1C write of
        DONE reads back DONE 0 and BUSY 0 (``hw/sys/sep/doc/dma.adoc``,
        Completion Reporting); the destination SRAM word holds the responder
        word of the source.
        CHK-FWD-ORDER-WR: each of IDs 0 to 3 gets one OKAY B;
        the scratch register reads back the stored value under its write mask;
        on PR-OUT the W beat of each LSU store and of the DMA write carries
        the stored word on the lanes of its address, all four strobes set; the
        DMA STATUS checks as for the read half.
        The clocks from the LSU accesses to READY low and the READY-low clocks
        in the window are logged only (INFO-FWD-ORDER).
        """
        rng = SepSeededRng(seed ^ _FWD_ORDER_SALT)
        drv = self.env.axi_agent.driver.axi.driver
        top = cocotb.top
        scratch = self._fwd_scratch()
        for write in (False, True):
            ch, half = ("aw", "WR") if write else ("ar", "RD")
            reg = rng.choice(scratch)
            mask = write_mask(reg)
            val = touch_write_value(reg.reset, mask, rng)
            outs = [self.layout.alloc("lsu", 8) for _ in range(3)]
            data = [rng.getrandbits(32) for _ in outs]
            dma_out = self.layout.alloc("dma", 4)
            sram = (DMA_SRC if write else DMA_DST) + 16 * rng.randrange(0, DMA_STAGE_BYTES // 16)
            word = rng.getrandbits(32) if write else r_lane32(dma_out)
            src, dst = (sram, dma_out) if write else (dma_out, sram)
            self.logger.info(
                "FWD-ORDER config: half=%s scratch=%s val=0x%08x outs=%s data=%s dma_src=0x%08x "
                "dma_dst=0x%08x dma_word=0x%08x",
                half,
                reg.name,
                val,
                [hex(a) for a in outs],
                [hex(d) for d in data] if write else "na",
                src,
                dst,
                word,
            )
            if write:
                await self._lsu_csr(drv, reg.addr, (val ^ mask) & 0xFFFF_FFFF)
                await self._lsu_csr(drv, sram, word)
            else:
                await self._lsu_csr(drv, reg.addr, val)
                await self._lsu_csr(drv, sram, ~word & 0xFFFF_FFFF)
            await self._fwd_dma_setup(drv, src, dst)

            pin = self.pin_s
            valid = getattr(top, f"pr_alias_in_{ch}valid_o")
            ready = getattr(top, f"pr_alias_in_{ch}ready_o")
            watch = SepReadyWatch(valid, ready)
            mo, mr = self.out.mark(), self.rsp.mark()
            self._fwd_hold(True)
            try:
                await self._lsu_csr(drv, CONTROL, control_word(initial=1, go=1))
                n_go = await self._fwd_wait_for(lambda: dma_out in self.out.addrs(mo, ch))
                pre = await sample_level(ready)
                m = pin.mark()
                watch.start()
                if write:
                    evs = [drv.init_write(reg.addr, val, awid=0, **self._lsu_kw(reg.addr, True))]
                    evs += [
                        drv.init_write(a, d, awid=1 + k, **self._lsu_kw(a, write=True))
                        for k, (a, d) in enumerate(zip(outs, data))
                    ]
                else:
                    evs = [drv.init_read(reg.addr, 4, arid=0, **self._lsu_kw(reg.addr))]
                    evs += [
                        drv.init_read(a, 4, arid=1 + k, **self._lsu_kw(a))
                        for k, a in enumerate(outs)
                    ]
                await ClockCycles(self.dut_clk, FWD_HOLD)
                end_ready = await sample_level(ready)
                low_clk = watch.first_low
                held = watch.handshakes
                low = watch.low
                out_ax = self.out.addrs(mo, ch)
                out_rsp = self.rsp.count(mr)
                pin_rsp = len(pin.b[m[1] :] if write else pin.r[m[3] :])
                lsu_ax = pin.aw[m[0] :] if write else pin.ar[m[2] :]
                id0_taken = any(x[1] == 0 and x[2] == reg.addr for x in lsu_ax)
            finally:
                self._fwd_hold(False)
            try:
                await self._fwd_wait(evs, f"ID-order {half} LSU accesses")
                await ClockCycles(self.dut_clk, 4)
                end = pin.mark()
                self._check_pin_xz(f"CHK-FWD-ORDER-{half}", f"CHK-FWD-ORDER-{half}")
                st_resp, st = await self._fwd_dma_poll(drv)
            finally:
                watch.stop()
            stray = [
                b.fmt()
                for b in self.out.since(mo)
                if (b.ch == "w" and not write)
                or (b.ch != "w" and (b.ch != ch or b.addr not in (dma_out, *outs)))
            ]
            out_hex = ["X" if a is None else hex(a) for a in out_ax]
            line = (
                f"half={half} PR-OUT {ch} of the DMA after GO={n_go is not None} "
                f"{ch}ready before={pre} at the window end={end_ready} "
                f"ID-0 {ch} taken at s_axi={id0_taken} lsu {ch} at the input={held} "
                f"PR-OUT {ch} before the release={out_hex} "
                f"outside the leg={stray} PR-OUT-RSP={out_rsp} pin responses={pin_rsp} "
                f"unknown={watch.unknown} window={FWD_HOLD}"
            )
            if (
                n_go is None
                or pre not in ("0", "1")
                or out_ax.count(dma_out) != 1
                or stray
                or out_rsp
                or not id0_taken
                or not held
                or watch.unknown
            ):
                self._fwd_missing(f"FWD-ORDER-{half}", line)
            self.logger.info("CTRL-FWD-ORDER-%s seen: %s", half, line)
            self.logger.info(
                "OBS-FWD-ORDER-HOLD half=%s %sready before=%s at the window end=%s "
                "LSU requests at PR-OUT in the window=%d LSU responses in the window=%d: no "
                "specification text states whether an LSU access waits for an open DMA access "
                "to another port",
                half,
                ch,
                pre,
                end_ready,
                sum(a in outs for a in out_ax),
                pin_rsp,
            )
            self.logger.info(
                "INFO-FWD-ORDER half=%s clocks from the LSU accesses to READY low=%s "
                "READY-low clocks in the window=%d",
                half,
                low_clk,
                low,
            )
            chk = f"CHK-FWD-ORDER-{half}"
            bad = await self._fwd_dma_done(drv, st_resp, st)
            if write:
                bad += self._fwd_order_wr(m, end, mo, reg, val, outs, data, dma_out, word)
                resp, got = await self._fwd_read(drv, reg.addr)
                if resp != RESP_OKAY or (got & mask) != (val & mask):
                    bad.append(f"{reg.name} resp={resp} read 0x{got:08x} want 0x{val:08x}")
            else:
                bad += self._fwd_order_rd(m, end, mo, reg, val, outs, dma_out)
                resp, got = await self._lsu_acc(drv, False, sram)
                if resp != RESP_OKAY or got != word:
                    bad.append(f"dst 0x{sram:08x} resp={resp} read 0x{got:08x} want 0x{word:08x}")
            if bad:
                self._fwd_fail(chk, "; ".join(bad[:6]))
            self.logger.info(
                "%s PASS: one OKAY %s per ID 0..3 with its own data "
                "(scratch %s, outbound words); DMA STATUS resp=%d done=1 error=0, ERROR_CODE 0, "
                "cleared; DMA word 0x%08x; PR-OUT %s per outbound address=%s beats=%s",
                chk,
                "B" if write else "R",
                reg.name,
                st_resp,
                word,
                ch,
                [self.out.addrs(mo, ch).count(a) for a in (*outs, dma_out)],
                [b.fmt() for b in self.out.since(mo)],
            )

    async def _fwd_wait_for(self, cond) -> int | None:
        """Clocks until ``cond()`` holds, or None after FWD_DRAIN clocks."""
        for n in range(FWD_DRAIN):
            if cond():
                return n
            await RisingEdge(self.dut_clk)
        return FWD_DRAIN if cond() else None

    def _fwd_order_rd(self, m, end, mo, reg, val: int, outs: list[int], dma_out: int) -> list[str]:
        """The R of each ID-order load and the PR-OUT AR of each outbound read."""
        rsp = self.pin_s.r[m[3] : end[3]]
        if sorted(x[1] for x in rsp) != [0, 1, 2, 3] or any(x[2] != RESP_OKAY for x in rsp):
            return [f"R {[(x[1], x[2]) for x in rsp]}, want IDs 0..3 OKAY"]
        plan = {0: (reg.addr, val, write_mask(reg))}
        plan.update({1 + k: (a, r_lane32(a), 0xFFFF_FFFF) for k, a in enumerate(outs)})
        bad = []
        for x in rsp:
            addr, want, mask = plan[x[1]]
            got = None if x[3] is None else self._lane(x[3], addr)
            if got is None or (got & mask) != (want & mask):
                bad.append(f"R id={x[1]} 0x{addr:08x} data {got} want 0x{want:08x}")
        ars = self.out.addrs(mo, "ar")
        for addr in (*outs, dma_out):
            if ars.count(addr) != 1:
                bad.append(f"PR-OUT ar 0x{addr:08x} seen {ars.count(addr)} times, want 1")
        return bad

    def _fwd_order_wr(self, m, end, mo, reg, val, outs, data, dma_out, word) -> list[str]:
        """The B of each ID-order store and the PR-OUT W beat of each outbound store."""
        rsp = self.pin_s.b[m[1] : end[1]]
        if sorted(x[1] for x in rsp) != [0, 1, 2, 3] or any(x[2] != RESP_OKAY for x in rsp):
            return [f"B {[(x[1], x[2]) for x in rsp]}, want IDs 0..3 OKAY"]
        aws = self.out.addrs(mo, "aw")
        ws = self.out.since(mo, "w")
        bad = []
        if len(aws) != len(ws):
            return [f"PR-OUT aw={len(aws)} w={len(ws)} beats, want one W per AW"]
        for addr, want in [*zip(outs, data), (dma_out, word)]:
            if aws.count(addr) != 1:
                bad.append(f"PR-OUT aw 0x{addr:08x} seen {aws.count(addr)} times, want 1")
                continue
            w = ws[aws.index(addr)]
            lane = (addr >> 2) & 1
            got = None if w.data is None else self._lane(w.data, addr)
            strb = None if w.strb is None else (w.strb >> (4 * lane)) & 0xF
            if got != want or strb != 0xF:
                bad.append(f"PR-OUT W 0x{addr:08x} data {got} strb {strb} want 0x{want:08x} 0xf")
        return bad

    # ---- forward legs: attributes and DMA response counts at the end ----
    def _fwd_port_grade(self, marks) -> None:
        """The attributes and the DMA response counts of every forward leg since ``marks``.

        CHK-FWD-ATTR: every AW and AR at PR-OUT is in the LSU or the DMA slot
        and has no X or Z field; AxUSER[3:0] is SEP's ID 0xF and AxUSER[11:4]
        is 0 (``doc/integrator/src/smu-composition.adoc``, SEP row and the
        reserved bits); AxPROT bits 0 and 2 are as issued and NS is 1. At
        least one read and one write of each of the two masters is graded. The
        LSU issues AxUSER 0xF here, so a lost ID fails and a pass-through of
        the LSU value does not; CHK-ATTR-USER shows the replacement.
        CHK-FWD-DMA-COUNT: at the DMA master one B per AW, AxLEN + 1 R beats
        and one RLAST per AR (IHI 0022E A3.4.4, A3.4.1, A3.2.2); at the port one
        B per DMA AW and the beats of each DMA AR, and no more DMA requests than
        the master issued.
        """
        view = port_view(self.layout, self.out.since(marks[0]), self.rsp.since(marks[1]))
        want = {"lsu": out_prot(LSU_PROT), "dma": out_prot(DMA_PROT)}
        grade = SepSrcIdGrade("FWD-ATTR")
        bad: list[str] = []
        for q in view.reqs:
            req = f"init={q.init} {q.kind} addr={'X' if q.addr is None else hex(q.addr)}"
            if q.init not in want:
                bad.append(f"{req} outside the LSU and DMA slots")
                continue
            why = grade.note(q.user)
            if why is not None:
                bad.append(f"{req}: {why}")
            if q.prot != want[q.init]:
                got = "X" if q.prot is None else f"0b{q.prot:03b}"
                bad.append(f"{req}: AxPROT={got} want 0b{want[q.init]:03b}")
            if q.unknown:
                bad.append(f"{req}: X or Z field")
        seen = {f"{i}_{kind}": view.n_req(i, kind) for i in want for kind in ("wr", "rd")}
        if not all(seen.values()):
            bad.append("a master has no graded read or write")
        if bad:
            self._fwd_fail("CHK-FWD-ATTR", f"requests={seen} " + "; ".join(bad[:6]))
        self.logger.info(
            "CHK-FWD-ATTR PASS: requests=%s src_id=0x%x user_11_4=0x0 lsu_prot=0b%s dma_prot=0b%s",
            seen,
            grade.value(),
            f"{want['lsu']:03b}",
            f"{want['dma']:03b}",
        )

        ev, last = self.dma_tap.since(marks[4]), self.dma_r.window(marks[5])
        n_aw, n_ar, want_r = len(ev.aw), len(ev.ar), _r_want(ev.ar)
        p_aw, p_ar, p_beats = seen["dma_wr"], seen["dma_rd"], view.req_beats("dma", "rd")
        p_b, p_r = view.b_by_init["dma"], view.r_beats_by_init["dma"]
        line = (
            f"dma_master_aw={n_aw} dma_master_b={len(ev.b)} dma_master_ar={n_ar} "
            f"dma_master_r={len(last)} want_r={want_r} dma_master_rlast={sum(last)} "
            f"dma_aw={p_aw} dma_port_b={p_b} dma_ar={p_ar} dma_port_r={p_r} "
            f"want_port_r={p_beats} xz={self.dma_r.xz[:4]}"
        )
        if (
            len(ev.b) != n_aw
            or len(last) != want_r
            or sum(last) != n_ar
            or n_aw < p_aw
            or n_ar < p_ar
            or p_b != p_aw
            or p_r != p_beats
            or self.dma_r.xz
        ):
            self._fwd_fail("CHK-FWD-DMA-COUNT", line)
        self.logger.info("CHK-FWD-DMA-COUNT PASS: %s", line)

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.c = c = _Cfg(seed)
        self.rng = SepSeededRng(seed ^ 0x0C0FFEE)
        self.n_made = self.n_jobs = 0
        self.lsu_issued: dict[int, int] = {}
        self.max_lat = 0.0
        self.fwd_used: list[int] = []
        self.sys_neg = {"issued": 0, "decerr": 0, "writes": 0, "reads": 0, "beats": 0}
        self.tot = {i: {} for i in INITS}
        self.logger.info("SEED seed=%d", seed)
        for line in c.draw_lines():
            self.logger.info("DRAW %s", line)

        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        failed = True
        try:
            await self.bench_start()
            await self._scenario(seed)
            failed = False
        finally:
            await self._close_windows(failed)
        self._require_guards(GUARDS)
        self.result_pass(TEST, seed, len(CHECKS) + len(FWD_CHECKS))

    async def _close_windows(self, failed: bool) -> None:
        """Disable the outbound and inbound filter entries the bench enabled."""
        try:
            for bank, idx in (("obank", OUT_ENTRY), ("ibank", IN_ENTRY)):
                if hasattr(self, bank):
                    await getattr(self, bank).set_enabled(idx, False)
        except Exception as exc:
            if not failed:
                raise
            self.logger.error("closing filter disable failed after an earlier failure: %r", exc)

    async def _scenario(self, seed: int) -> None:
        c = self.c
        self.lsu_mon = SepAxUserMon().start()
        # PR-INFLT: the request out of the inbound filter. Only the SMN inbound
        # master passes the inbound filter, so every beat here is one of its
        # accesses that the filter admitted.
        self.inflt = SepFabricTap("PR-INFLT").start()
        # The DMA master request, its B handshakes and its R handshakes (CHK-B-COUNT,
        # CHK-R-COUNT, CHK-RESP-ROUTE).
        self.dma_tap = SepDmaTap().start()
        self.dma_r = _DmaRWatch().start()
        self.dma_job_hs: dict[str, tuple] = {}
        self.delay = ResponderDelay(
            SepSeededRng(seed ^ 0x5EED5), c.p_stall, c.p_hold, c.hold_max, prime=True
        )
        self.pstall = PortStall().start()
        self._stall0 = (self.pstall.snap(), 0, 0)
        self.delay.start()
        await ClockCycles(self.dut_clk, 4)
        self.m0 = self._marks()
        self.logger.info("DELAYS %s", self.delay.describe())
        self._fence("BRINGUP_DONE")

        await self._s2_lsu()
        await self._s3_dma()
        await self._s4_sysif()
        await self._s5_bursts()
        await self._s6_to_s9()
        await self._s10_id_order()
        await self._s11_attr_idle()
        fwd = self._marks()
        await self._fwd_legs(seed)
        await self._fwd_dma_leg(self._fwd_dma_run(seed))
        await self._fwd_dma_leg(self._fwd_order_run(seed))
        self._fwd_port_grade(fwd)
        self._guard_seen(
            "GUARD-FWD-LIVE",
            f"waits={len(self.fwd_used)} closest_use={max(self.fwd_used)}/limit={FWD_DRAIN}",
        )

        self.logger.info(
            "INFO-DELAYS-MEASURED port_stall=%s resp_stall_clocks=%s hold_clocks=%d",
            self.pstall.snap(),
            self.delay.stall_clocks,
            self.delay.hold_clocks,
        )
        self.pstall.stop()
        await self.inflt.stop()
        await self.dma_tap.stop()
        self.dma_r.stop()
        await self.bench_stop()
        self._check_fence(FENCE)
        self._emit_timeout_paths(
            f"txn_bound_ns={self.tr.timeout_ns} idle_clocks={IDLE_CLOCKS} "
            f"max_latency_ns={self.max_lat:.1f} dma_polls_max={self.tr.dma_polls_max}"
        )
