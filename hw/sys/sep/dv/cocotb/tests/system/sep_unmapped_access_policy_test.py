# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Holes, reserved rows and extent ends next to live registers answer the generated map's policy.

Run mode: no_cpu with +skip_fuse_sense. RAND-NONE: every address comes from the generated
register export and is walked on every run.

The SEP components view of the SystemRDL memory map
(``hw/sys/sep/regs/gen/py/sep_memory_map.py``, generated from ``sep.rdl``)
states the contract. Per unit it gives the Decoded Extent and, for a 32-bit
access that no register backs, the read response, the read data and the write
response: inside the extent, past it, and in a reserved row between apertures.
``env/sep_decode_resp.py`` imports the view; the config refuses to build if a
probe the refusal checkers grade is not a refusal there.

The map's response columns state how SEP answers "as seen at its inbound AXI
port" (hw/sys/sep/doc/memory_map.adoc:71-74). The leaf therefore walks every
probe and tail twice: first on the CPU-LSU splice, then on the SMN inbound
master (m_axi). The cell checks below (the refusal checks, CHK-ARRAY-TAIL,
CHK-UNMAPPED-CODE, CHK-CPU-CTRL-BASE-CODE) grade the m_axi walk. On the
CPU-LSU walk CHK-UNMAPPED-LSU-CODE grades every cell that a spec text states
for every initiator. The holes of the mailbox row, and the read data of the
DECERR reads whose spec text states the response code only, are logged as
INFO-UNMAPPED-LSU with the inbound-port cell next to them.

CTRL-UNMAPPED-INBOUND-ADMIT: inbound filter entry ADMIT_ENTRY admits m_axi
reads and writes from its slot's programmed START_ADDR to the last probed word.
It is programmed from the CPU-LSU splice and must read back enabled with read
and write allowed and the programmed END_ADDR, and an m_axi read of
SEP_NMI_VEC must return its programmed value with OKAY. A filter that refuses
the walk would answer its own DECERR; this control shows the walk reaches the
fabric behind the filter. The leaf stops with CTRL-MISSING otherwise. The
entry's changed words take their new values in the snapshot during the walk
and are written back before the closing compare.

CHK-UNMAPPED-LIVE is the positive control. Every programmed live word next to a
probed hole is written with a distinct value and must read it back OKAY, so the
bus reaches each block and a write or read alias is visible. A live word whose
RDL field has no reset (the generated register header records none for it) has no
value before its first write, so it is written before any read of it.

CHK-SYSCSR-HOLE-REFUSE, CHK-SYS-RESERVED-REFUSE, CHK-MBOX-UPPER-REFUSE,
CHK-EFUSE-CTRL-PAST-REFUSE, CHK-EFUSE-MMR-PAST-REFUSE and CHK-SPI-PAST-REFUSE:
every m_axi read and write in that set is refused (never OKAY, never a
timeout). The CHK-MBOX-UPPER-REFUSE set also holds the first word past the
mailbox extent and the last word of the mailbox row, which answer SLVERR, 0x0
(``sep_memory_map.rdl:42``, the mailbox past-extent response).

CHK-UNMAPPED-LSU-CODE: every CPU-LSU probe and tail access outside the holes of
the mailbox row answers the cell of its address, and no CPU-LSU access times
out. The spec texts that state those cells for every initiator are:
the peripheral crossbar's DECERR span outside the mailbox and system CSR pages
(hw/sys/sep/doc/fabric.adoc:145-152: the SEP_LOCAL initiator reaches the same
decode); the SPI controller page past its extent (sep_memory_map.rdl:47-48);
and the decode rules of doc/trm/src/memory_map.adoc: an address no component
owns answers DECERR (:90-92, :112-113), a vendored block's wrapper answers the
rest of its page with SLVERR, 0xBADCAB1E (:102-105), a word between registers or
in the padding of an array element answers OKAY with read data 0 (:137-138,
:148-150), and a word past a block's last register answers SLVERR with read data
0 (:139). The re-read of an in-extent tail after its write answers OKAY with
zero. The three accesses of CHK-CPU-CTRL-BASE-CODE, repeated on the CPU-LSU,
answer the same cells. The walk must grade every access whose cell has such a
text. A DECERR read is graded on the response code, and its read data is logged
as INFO-UNMAPPED-LSU. The config refuses to build if a cell in the DECERR span is
not DECERR in the map, or if a cell outside the mailbox row has no spec text.

CHK-SYSCSR-HOLE-DECODE: a system-CSR hole or reserved-row probe reaches the
system-CSR AXI-Lite port exactly when it lies in the scratch page or a system
CSR page. The peripheral crossbar sends those pages whole to the system CSR
block and answers the rest of 0x10A0_8000-0x10A4_FFFF itself
(hw/sys/sep/doc/fabric.adoc:147-152, hw/sys/sep/doc/memory_map.adoc:113-114).
Both masters reach that decode (fabric.adoc:145-147), so the check grades the
CPU-LSU walk and the m_axi walk. The page bounds are the unit rows of the
generated map. Each walk must watch every such probe of the config, and must
see probes that reach the port and probes that do not. A watched write and read
of SEP_NMI_VEC must each show their handshake at that port, so a watcher that
sees nothing fails.

CHK-SYS-RESERVED-NO-LOOPBACK: no system-CSR hole probe and no reserved-row
probe in 0x10A0_8000-0x10A4_FFFF arrives at the local crossbar's ext initiator.
The peripheral crossbar answers that span itself with DECERR
(hw/sys/sep/doc/fabric.adoc:147-152), so none of those probes returns there.
Each of the two walks must grade every such probe of the config. A watched
write and read of the first External address, which takes that route, must each
show their handshake at the ext initiator, so a watcher that sees nothing
fails.

CHK-SYS-RESERVED-ROUTE: on m_axi, each reserved-row probe above 0x10A4_FFFF
shows exactly one address handshake at the ext initiator: "Every remaining
address below 0x4000_0000 is ... forwarded to the ext initiator of the local
crossbar" (fabric.adoc:152-154). Every such probe of the config must be graded.
INFO-SYS-RESERVED-ROUTE logs the arrival of the same probes on the CPU-LSU walk.

CHK-TOKEN-FAULT-EXTENT: TOKEN_MATCH_FAULT, the last register the RDL gives the
eFuse token MMR, reads OKAY with its RDL reset, and the first word after it is
refused. The extent therefore ends where the RDL ends it.

CHK-ARRAY-TAIL: the tail of each remap / filter array slot (stride wider than
the slot's registers) follows the extent rule. The array extent is base +
SEP_TOP_<ARRAY>_TOTAL_SIZE, the size the RDL allocates. Every tail inside it,
the last slot's tail included, reads zero and accepts a write with OKAY. The
first word past it is refused where no other RDL block owns that word. A
re-read of an in-extent tail after its write answers OKAY with zero, so the
write was discarded. A tail write never moves a word of its own slot or of the
next slot.

CHK-UNMAPPED-CODE: every probe and tail access answers the response code the
map states for that address and channel, and every read returns the stated
read data: a 32-bit RDL rdata on either bus half, and the upper word of a
64-bit rdata for address bit 2. The config refuses to build if the map and
the RDL allocation disagree on a tail word, so every tail word is graded here
as well as by CHK-ARRAY-TAIL. Past the efuse_interface_ctrl and spi_controller
extents, reads cover both 32-bit lanes of the bus. The monitor lane-checks the
read data of every error response for X/Z, so an unknown payload fails instead
of reading as zero; every such read must have been lane-checked. The golden is
the memory-map RDL, hw/sys/sep/regs/include/sep_memory_map.rdl;
hw/sys/sep/doc/fabric.adoc:150-152 states DECERR for the
addresses of 0x10A0_8000-0x10A4_FFFF outside the mailbox and system CSR pages.
The eFuse token span past the efuse_mmr extent answers SLVERR, 0x0
(hw/sys/sep/doc/otp_fuse_controller.adoc:52, doc/trm/src/memory_map.adoc:139:
a block answers SLVERR with read data 0 past its last register). The first two
words past the SPI host extent answer SLVERR with read data 0xFFFFFFFF and the
rest of its page SLVERR, 0xBADCAB1E (sep_memory_map.rdl:47-48, the past-extent
response and its note). Those two words also
latch PERIPH_BUS_ERR_STATUS.spi, which sep_irq_ip_to_aggregator_test grades; no
other probe lies in a span whose note latches a bus-error flag.
The in-extent holes, one word between two mailbox sub-blocks and one between
two SEP CPU control registers on each bus lane, are read, written and read
again. The mailbox word answers the gap response of the mailbox wrapper
(ocah_gap_resp, hw/ip/axi_lite_mailbox_unit/regs/axil_mailbox_sep_wrap.rdl:35,
SLVERR, 0x0) and the SEP CPU control word the SEP hole response (ocah_hole_resp,
hw/sys/sep/regs/include/sep_memory_map.rdl:16, OKAY, 0x0), so the second read
shows the write was discarded.

CHK-CPU-CTRL-BASE-CODE: offset 0 of SEP CPU control lies below its first
register, CLOCK_GATE_CTRL, inside the unit's decoded extent. After the graded
walks the leaf reads it on m_axi, writes PROBE_WDATA and reads it again: each access
completes with OKAY and both reads return 0x0. The golden is the SEP hole
response, hw/sys/sep/regs/include/sep_memory_map.rdl:16 (OKAY, 0x0 / OKAY,
defined at :11), and doc/trm/src/memory_map.adoc:172-173 (the Hole in Extent
column covers an unbacked offset inside the decoded extent) with :83-85 (an
OKAY read returns the listed data and a write has no effect). The word is not
an in-extent hole probe, so CHK-UNMAPPED-CODE does not grade it.
CHK-UNMAPPED-LSU-CODE grades the same accesses on the CPU-LSU splice.

CHK-UNMAPPED-NO-ALIAS: on either master, no refused read returns a programmed
value and no probe write moves a watched live word, and a closing re-read of
every live word matches the snapshot.

CHK-UNMAPPED-PINS: the DECERR beats the s_axi monitor saw equal the DECERR
responses the CPU-LSU master reported, and the DECERR R beats the m_axi monitor
saw equal the DECERR reads the inbound master reported.

FCOV gate: the window of this leaf opens right before the CPU-LSU probe walk,
only when no check has failed before it, and closes after the m_axi tail walk,
before the closing re-read and the restore. A CPU-LSU access that no check
grades drops its held cells. It closes at once when an access of the walk
records a failure, so no later access samples. The sampler holds the row and
array-tail cells of each access at the response beat and samples them only on
the pass label ``row_pass``: the leaf drops the held cells at the start of
each probe or tail access and releases them after every check of that access
(code, refusal, re-read, no-alias) recorded no failure; a failure drops them.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep
from env.sep_decode_resp import expected_unbacked
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_row_pass
from sep_base_test import sep_base_test
from seq_lib.sep_unmapped_access_seq import (
    EXT_LOOPBACK_CTRL,
    GROUP_EFUSE_CTRL,
    GROUP_EFUSE_MMR,
    GROUP_INEXTENT,
    GROUP_MBOX,
    GROUP_RESERVED,
    GROUP_SPI,
    GROUP_SYSCSR,
    LITE_WATCHED,
    PROBE_WDATA,
    REFUSE_GROUPS,
    RESP_NAME,
    RESP_OKAY,
    TOKEN_MATCH_FAULT,
    TOKEN_MATCH_FAULT_MASK,
    TOKEN_MATCH_FAULT_RESET,
    SepUnmappedAccess,
    SepUnmappedCfg,
    loopback_refused,
    reaches_syscsr,
)

TEST = "sep_unmapped_access_policy_test"
# Negative control: the probes of the first word past the mailbox extent are issued at
# outbound mailbox 0 WIRQT, a programmed live word, with the expected values unchanged.
NEG_PAST_MBOX = "sep_neg_unmapped_past_mbox"
# Pass label u_sep_fcov.row_pass: 1 releases the held cells of an access whose
# checks passed, 2 drops them. Each value is held this many clk_i edges.
ROW_PASS_RELEASE = 1
ROW_PASS_DROP = 2
_LABEL_CLOCKS = 2

_CHK = {
    GROUP_SYSCSR: "CHK-SYSCSR-HOLE-REFUSE",
    GROUP_RESERVED: "CHK-SYS-RESERVED-REFUSE",
    GROUP_MBOX: "CHK-MBOX-UPPER-REFUSE",
    GROUP_EFUSE_CTRL: "CHK-EFUSE-CTRL-PAST-REFUSE",
    GROUP_EFUSE_MMR: "CHK-EFUSE-MMR-PAST-REFUSE",
    GROUP_SPI: "CHK-SPI-PAST-REFUSE",
}


def _code(resp: int) -> str:
    return RESP_NAME.get(resp, f"resp{resp}")


def _grade(
    cfg: SepUnmappedCfg,
    where: str,
    addr: int,
    op: str,
    resp: int,
    rdata: int,
    *,
    with_rdata: bool = True,
):
    """Grade one access against the map; return a failure or None.

    ``with_rdata`` False grades the response code only.
    """
    e = cfg.expect[(addr, op)]
    graded = op == "r" and with_rdata
    if resp == e.resp and (not graded or rdata == e.rdata):
        return None
    want = f"{_code(e.resp)}, 0x{e.rdata:08x}" if graded else _code(e.resp)
    got = f"{_code(resp)}, 0x{rdata:08x}" if graded else _code(resp)
    return f"{where} answered {got}; the map states {want} ({e.row}, {e.column})"


def _kept_off_ext(p) -> bool:
    """Whether ``p`` is a watched probe that must not arrive at the ext initiator."""
    return p.group in LITE_WATCHED and loopback_refused(p.group, p.addr)


def _routed_to_ext(p) -> bool:
    """Whether the peripheral crossbar forwards ``p`` to the ext initiator (fabric.adoc:152-154)."""
    return p.group == GROUP_RESERVED and not loopback_refused(p.group, p.addr)


@dataclass
class _Walk:
    """Failures and counts of one run. Each failure list feeds one CHK verdict."""

    tok: list[str] = field(default_factory=list)
    per_group: dict[str, list[str]] = field(default_factory=lambda: {g: [] for g in REFUSE_GROUPS})
    decode: list[str] = field(default_factory=list)
    loop: list[str] = field(default_factory=list)
    route: list[str] = field(default_factory=list)
    tail: list[str] = field(default_factory=list)
    code: list[str] = field(default_factory=list)
    alias: list[str] = field(default_factory=list)
    codes: dict[tuple[str, str], Counter] = field(default_factory=dict)
    # Probes of each refusal group that completed with a response other than OKAY.
    refused: Counter = field(default_factory=Counter)
    lite: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    tail_codes: Counter = field(default_factory=Counter)
    n_code: int = 0
    n_watched: int = 0
    n_lite_in: int = 0
    n_loop_graded: int = 0
    n_route_obs: int = 0
    n_route: int = 0
    n_hole: int = 0
    n_in: int = 0
    n_past: int = 0
    n_reread: int = 0
    # CPU-LSU walk: accesses graded by an initiator-independent cell, the
    # observed cells with how many matched the map, and the graded reads whose
    # read data is logged only.
    lsu: list[str] = field(default_factory=list)
    n_lsu: int = 0
    n_obs: int = 0
    n_obs_match: int = 0
    n_obs_rdata: int = 0

    def failures(self) -> int:
        lists = [self.tok, self.decode, self.loop, self.route, self.tail, self.code]
        lists += [self.alias, self.lsu, *self.per_group.values()]
        return sum(len(f) for f in lists)


class _Gate:
    """The graded window of this leaf, closed at the first recorded failure.

    Inside the window each access is one instance of the pass label
    ``row_pass``: ``begin`` drops the cells held before it, ``after`` releases
    the cells of the access when every check of it passed, or drops them and
    closes the window when one failed.
    """

    def __init__(self, log, walks: tuple[_Walk, ...]) -> None:
        self.log = log
        self.walks = walks
        self.is_open = False
        self.released = 0

    @staticmethod
    async def _label(value: int) -> None:
        set_row_pass(value)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
        set_row_pass(0)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)

    async def begin(self) -> None:
        """Start one graded access: drop every cell held since the last release."""
        if self.is_open:
            await self._label(ROW_PASS_DROP)

    def failures(self) -> int:
        return sum(w.failures() for w in self.walks)

    def open(self) -> None:
        n = self.failures()
        if n:
            self.log.info("FCOV-GATE not opened: %d failure(s) recorded before the probe walk", n)
            return
        open_graded_window(TEST, self.log)
        self.is_open = True

    async def after(self, where: str, graded: bool = True) -> None:
        """Release the cells of ``where``, or close the window when it recorded a failure.

        The cells of an access no check graded are dropped.
        """
        if not self.is_open:
            return
        if self.failures():
            close_graded_window(self.log)
            set_row_pass(ROW_PASS_DROP, self.log)
            self.is_open = False
            self.log.info("FCOV-GATE closed at the first failure: %s", where)
            await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
            set_row_pass(0)
            return
        if not graded:
            await self._label(ROW_PASS_DROP)
            return
        await self._label(ROW_PASS_RELEASE)
        self.released += 1

    def close(self) -> None:
        if self.is_open:
            close_graded_window(self.log)
            self.is_open = False


@pyuvm.test()
class sep_unmapped_access_policy_test(sep_base_test):
    """Unmapped points next to live registers are refused or read zero, never alias."""

    async def run_scenario(self) -> None:
        cfg = SepUnmappedCfg()
        self.logger.info("unmapped config: %s", cfg.summary())
        await self.bring_up_no_cpu()
        ua = SepUnmappedAccess(self, cfg)
        if NEG_PAST_MBOX in cocotb.plusargs:
            ua.redirect[cfg.mbox_past] = cfg.mbox_live
            self.logger.info(
                "INFO-NEG-CONTROL: +%s issues the probes of 0x%08x at 0x%08x; "
                "CHK-MBOX-UPPER-REFUSE and CHK-UNMAPPED-CODE must fail",
                NEG_PAST_MBOX,
                cfg.mbox_past,
                cfg.mbox_live,
            )
        mon = self.env.axi_monitor
        ext_mon = self.env.ext_axi_monitor
        seen0 = mon.expected_decerr_seen
        ext_decerr0 = ext_mon.resp_tally[3]
        w = _Walk()  # CPU-LSU walk
        si = _Walk()  # SMN inbound walk

        # --- positive control -------------------------------------------
        miss = await ua.program_live()
        assert not miss, "CHK-UNMAPPED-LIVE FAIL: " + "; ".join(miss)
        assert len(ua.snap) == len(cfg.live), (
            f"CHK-UNMAPPED-LIVE FAIL: {len(ua.snap)} of {len(cfg.live)} live words snapshotted"
        )
        self.logger.info(
            "CHK-UNMAPPED-LIVE PASS: %d programmed word(s) read back their distinct "
            "value with OKAY (%d with no RDL reset, written before any read); %d "
            "live word(s) snapshotted in total",
            len(cfg.programmed),
            len(cfg.unreset),
            len(ua.snap),
        )

        # --- Lite-port and ext-initiator watcher controls ------------------
        w.decode.extend(await ua.lite_control())
        w.loop.extend(await ua.ext_control())

        # --- TOKEN_MATCH_FAULT extent end -----------------------------------
        resp, val, to = await ua.access("r", TOKEN_MATCH_FAULT, may_refuse=True)
        if to or resp != RESP_OKAY:
            w.tok.append(
                f"TOKEN_MATCH_FAULT 0x{TOKEN_MATCH_FAULT:08x} resp={_code(resp)} timed_out={to}"
            )
        elif (val & TOKEN_MATCH_FAULT_MASK) != TOKEN_MATCH_FAULT_RESET:
            w.tok.append(
                f"TOKEN_MATCH_FAULT read 0x{val:08x}, RDL reset "
                f"0x{TOKEN_MATCH_FAULT_RESET:08x} under mask 0x{TOKEN_MATCH_FAULT_MASK:08x}"
            )

        # --- inbound admission control --------------------------------------
        admit = await ua.open_inbound()
        assert not admit, "CTRL-MISSING UNMAPPED-INBOUND-ADMIT: " + "; ".join(admit)

        # --- graded walks: LSU probes and tails, then the same on m_axi -------
        gate = _Gate(self.logger, (w, si))
        gate.open()
        try:
            await self._probe_walk(cfg, ua, w, gate, ext=False)
            await self._tail_walk(cfg, ua, w, gate, ext=False)
            await self._probe_walk(cfg, ua, si, gate, ext=True)
            await self._tail_walk(cfg, ua, si, gate, ext=True)
        except BaseException:
            # A failure may resume from ReadOnly, where no value can be written.
            await NextTimeStep()
            gate.close()
            set_row_pass(ROW_PASS_DROP, self.logger)
            raise
        gate.close()

        # Tally of the codes each walk saw, per group and channel.
        for path, walk in (("CPU-LSU", w), ("m_axi", si)):
            for (g, op), c in walk.codes.items():
                line = ", ".join(f"{k}={v}" for k, v in sorted(c.items()))
                extra = ""
                if (g, op) in walk.lite:
                    hit, n = walk.lite[(g, op)]
                    extra = f"; {hit} of {n} reached the system-CSR AXI-Lite port"
                self.logger.info(
                    "INFO-UNMAPPED-CODE: %s %s at the %s initiator: %s%s",
                    g,
                    "write BRESP" if op == "w" else "read RRESP",
                    path,
                    line,
                    extra,
                )
            for (in_ext, op, code), n in sorted(walk.tail_codes.items()):
                self.logger.info(
                    "INFO-UNMAPPED-CODE: %s array tail %s %s: %s=%d",
                    path,
                    "in-extent" if in_ext else "past-extent",
                    "write" if op == "w" else "read",
                    code,
                    n,
                )

        verdict: dict[str, list[str]] = {"CHK-TOKEN-FAULT-EXTENT": w.tok}
        for g in REFUSE_GROUPS:
            verdict[_CHK[g]] = si.per_group[g]
        n_watch_want = sum(p.group in LITE_WATCHED for p in cfg.probes)
        n_span_want = sum(_kept_off_ext(p) for p in cfg.probes)
        for path, walk in (("CPU-LSU", w), ("m_axi", si)):
            if walk.n_watched != n_watch_want or not 0 < walk.n_lite_in < walk.n_watched:
                walk.decode.append(
                    f"{walk.n_watched} of {n_watch_want} {path} probe(s) watched the system-CSR "
                    f"AXI-Lite port and {walk.n_lite_in} reached it; every probe must be watched "
                    "and both outcomes seen"
                )
            if walk.n_loop_graded != n_span_want or n_span_want == 0:
                walk.loop.append(
                    f"{walk.n_loop_graded} of {n_span_want} {path} probe(s) in the span the "
                    "peripheral crossbar refuses were graded"
                )
        verdict["CHK-SYSCSR-HOLE-DECODE"] = w.decode + si.decode
        verdict["CHK-SYS-RESERVED-NO-LOOPBACK"] = w.loop + si.loop
        n_route_want = sum(_routed_to_ext(p) for p in cfg.probes)
        if si.n_route != n_route_want or n_route_want == 0:
            si.route.append(f"{si.n_route} of {n_route_want} routed m_axi probe(s) were graded")
        verdict["CHK-SYS-RESERVED-ROUTE"] = si.route
        if si.n_in == 0 or si.n_past == 0:
            si.tail.append(
                f"tail walk graded {si.n_in} in-extent and {si.n_past} past-extent access(es); "
                "both kinds are needed"
            )
        if si.n_reread == 0:
            si.tail.append("no in-extent tail was re-read after its write")
        verdict["CHK-ARRAY-TAIL"] = si.tail
        n_hole_want = sum(1 for p in cfg.probes if p.group == GROUP_INEXTENT)
        if si.n_hole != n_hole_want:
            si.code.append(
                f"{si.n_hole} of {n_hole_want} in-extent hole access(es) completed and were graded"
            )
        if si.n_code == 0:
            si.code.append("no probe or tail access completed, so no code was graded")
        if ua.err_reads == 0 or ua.err_reads_lane_checked != ua.err_reads:
            si.code.append(
                f"{ua.err_reads_lane_checked} of {ua.err_reads} error-response read(s) had "
                "their read data lane-checked for X/Z"
            )
        verdict["CHK-UNMAPPED-CODE"] = si.code
        walked = [(p.addr, p.op) for p in cfg.probes]
        walked += [(t.addr, op) for t in cfg.tails for op in ("r", "w")]
        n_lsu_want = sum(a in cfg.lsu_source for a in walked)
        if w.n_lsu != n_lsu_want or n_lsu_want == 0:
            w.lsu.append(f"{w.n_lsu} of {n_lsu_want} CPU-LSU access(es) with a cell were graded")
        n_reread_want = sum(t.in_extent for t in cfg.tails)
        if w.n_reread != n_reread_want or n_reread_want == 0:
            w.lsu.append(
                f"{w.n_reread} of {n_reread_want} CPU-LSU in-extent tail re-read(s) were graded"
            )
        err_reads = ua.err_reads

        base_fail, base_log = await self._cpu_ctrl_base_chk(cfg, ua, ext=True)
        verdict["CHK-CPU-CTRL-BASE-CODE"] = base_fail
        lsu_base_fail, lsu_base_log = await self._cpu_ctrl_base_chk(cfg, ua, ext=False)
        verdict["CHK-UNMAPPED-LSU-CODE"] = w.lsu + lsu_base_fail
        await ua.close_inbound()

        # --- closing full compare (outside the window) ---------------------
        moved = await ua.compare(list(ua.snap))
        alias = w.alias + si.alias
        if moved:
            alias.append("closing re-read: " + ", ".join(moved))
        verdict["CHK-UNMAPPED-NO-ALIAS"] = alias

        seen = mon.expected_decerr_seen - seen0
        ext_seen = ext_mon.resp_tally[3] - ext_decerr0
        pin_fail = []
        if ua.decerr_reported == 0:
            pin_fail.append("no DECERR was reported, so the pin cross-check has nothing to compare")
        elif seen != ua.decerr_reported:
            pin_fail.append(
                f"master reported {ua.decerr_reported} DECERR response(s); the monitor saw {seen}"
            )
        if ext_seen != ua.ext_decerr_reads:
            pin_fail.append(
                f"m_axi master reported {ua.ext_decerr_reads} DECERR read(s); the m_axi "
                f"monitor saw {ext_seen} DECERR R beat(s)"
            )
        verdict["CHK-UNMAPPED-PINS"] = pin_fail

        await ua.restore()

        # --- verdicts ---------------------------------------------------------
        counts = {
            "CHK-TOKEN-FAULT-EXTENT": (
                f"TOKEN_MATCH_FAULT 0x{TOKEN_MATCH_FAULT:08x} read OKAY with its RDL reset "
                f"and 0x{cfg.mmr_end:08x}, the first word after it, was refused"
            ),
            "CHK-ARRAY-TAIL": (
                f"at the inbound port {si.n_in} in-extent tail access(es) answered OKAY "
                f"(reads zero), {si.n_reread} re-read(s) after an in-extent write answered "
                f"OKAY with zero, and {si.n_past} past-extent tail access(es) were refused "
                f"over {len(cfg.tails)} tail words"
            ),
            "CHK-UNMAPPED-CODE": (
                f"{si.n_code} probe and tail access(es) on the SMN inbound master, "
                f"{si.n_hole} of them at an in-extent hole, answered the response code and "
                f"read data the SEP memory map states; all {err_reads} error-response "
                "read(s) on both masters were lane-checked for X/Z"
            ),
            "CHK-UNMAPPED-LSU-CODE": (
                f"{w.n_lsu}/{n_lsu_want} CPU-LSU probe and tail access(es) answered the cell "
                f"of their address, {w.n_obs_rdata} DECERR read(s) among them graded on the "
                f"response code only with the read data logged as INFO; "
                f"{w.n_reread}/{n_reread_want} re-read(s) of an in-extent tail after its write "
                f"answered OKAY with zero; {lsu_base_log}; {w.n_obs} mailbox-row hole "
                f"access(es) logged as INFO, {w.n_obs_match} of them matching the map"
            ),
            "CHK-CPU-CTRL-BASE-CODE": base_log,
            "CHK-UNMAPPED-NO-ALIAS": (
                f"no refused read on either master returned a programmed value, no probe "
                f"write moved a watched word, and all {len(ua.snap)} live words match the "
                "snapshot"
            ),
            "CHK-UNMAPPED-PINS": (
                f"{seen} DECERR beat(s) on s_axi match the {ua.decerr_reported} the CPU-LSU "
                f"master reported, and {ext_seen} DECERR R beat(s) on m_axi match the "
                f"{ua.ext_decerr_reads} the inbound master reported"
            ),
        }
        for g in REFUSE_GROUPS:
            n = sum(1 for p in cfg.probes if p.group == g)
            counts[_CHK[g]] = f"{si.refused[g]}/{n} {g} probe(s) were refused at the inbound port"
        counts["CHK-SYSCSR-HOLE-DECODE"] = (
            f"the watcher saw the {cfg.lite_ctrl.name} control write and read at the "
            f"system-CSR AXI-Lite port; of the {' and '.join(LITE_WATCHED)} probe(s), those in "
            f"the system CSR pages reached it and the others did not: CPU-LSU {w.n_lite_in} "
            f"reached and {w.n_watched - w.n_lite_in} did not ({w.n_watched}/{n_watch_want} "
            f"watched), m_axi {si.n_lite_in} reached and {si.n_watched - si.n_lite_in} did not "
            f"({si.n_watched}/{n_watch_want} watched)"
        )
        counts["CHK-SYS-RESERVED-NO-LOOPBACK"] = (
            f"the watcher saw the 0x{EXT_LOOPBACK_CTRL:08x} control write and read at the "
            f"local crossbar's ext initiator, and none of the {w.n_loop_graded}/{n_span_want} "
            f"CPU-LSU and {si.n_loop_graded}/{n_span_want} m_axi system-CSR hole and "
            f"0x10A0_8000-0x10A4_FFFF reserved-row probe(s) arrived there ({w.n_route_obs} "
            f"CPU-LSU reserved-row probe(s) above that span logged as INFO-SYS-RESERVED-ROUTE)"
        )
        counts["CHK-SYS-RESERVED-ROUTE"] = (
            f"each of the {si.n_route}/{n_route_want} m_axi reserved-row probe(s) above "
            "0x10A4_FFFF arrived exactly once at the local crossbar's ext initiator"
        )
        bad = []
        for chk, fails in verdict.items():
            if fails:
                for line in fails:
                    self.logger.error("%s FAIL: %s", chk, line)
                bad.append(chk)
            else:
                self.logger.info("%s PASS: %s", chk, counts[chk])
        assert not bad, "unmapped-access checker(s) failed: " + ", ".join(bad)

    async def _cpu_ctrl_base_chk(
        self, cfg: SepUnmappedCfg, ua: SepUnmappedAccess, *, ext: bool
    ) -> tuple[list[str], str]:
        """Read, write and re-read SEP CPU control offset 0; return failures and values.

        ``ext`` issues the accesses on the SMN inbound master. The golden is the
        hole response the SEP memory map states for this offset
        (hw/sys/sep/regs/include/sep_memory_map.rdl:16: OKAY with read data
        0x0, write OKAY). A write to a hole has no effect, so the re-read
        returns the same data and every live word still matches the snapshot.
        It runs after the FCOV window closed and after every count the other
        verdicts use, so it releases no sample and changes no other tally.
        """
        addr = cfg.cpu_ctrl_base
        path = "m_axi" if ext else "CPU-LSU"
        e_r = expected_unbacked(addr, "r")
        e_w = expected_unbacked(addr, "w")
        r_resp, r_data, r_to = await ua.access("r", addr, may_refuse=True, ext=ext)
        w_resp, _d, w_to = await ua.access("w", addr, wdata=PROBE_WDATA, may_refuse=True, ext=ext)
        rr_resp, rr_data, rr_to = await ua.access("r", addr, may_refuse=True, ext=ext)
        fail = []
        for what, resp, data, to, e in (
            ("read", r_resp, r_data, r_to, e_r),
            ("write", w_resp, None, w_to, e_w),
            ("re-read", rr_resp, rr_data, rr_to, e_r),
        ):
            if to:
                fail.append(f"{path} 0x{addr:08x} {what} timed out")
            elif resp != e.resp:
                fail.append(
                    f"{path} 0x{addr:08x} {what} resp={_code(resp)}, expected {_code(e.resp)}"
                )
            elif data is not None and data != e.rdata:
                fail.append(
                    f"{path} 0x{addr:08x} {what} rdata=0x{data:08x}, expected 0x{e.rdata:08x}"
                )
        for live in ua.snap:
            for moved in await ua.compare([live]):
                fail.append(f"{path} write to 0x{addr:08x} moved live word 0x{live:08x}: {moved}")
        log = (
            f"{path} 0x{addr:08x} (SEP CPU control offset 0, below CLOCK_GATE_CTRL) "
            f"read resp={_code(r_resp)} rdata=0x{r_data:08x}; "
            f"write 0x{PROBE_WDATA:08x} resp={_code(w_resp)}; "
            f"re-read resp={_code(rr_resp)} rdata=0x{rr_data:08x}; "
            f"live words checked after the write: {len(ua.snap)}; "
            f"the map states {_code(e_r.resp)}, 0x{e_r.rdata:08x} / {_code(e_w.resp)} "
            f"({e_r.row}, {e_r.column})"
        )
        return fail, log

    def _lsu_cell(
        self, cfg: SepUnmappedCfg, w: _Walk, where: str, addr: int, op: str, resp: int, rdata: int
    ) -> bool:
        """Grade a CPU-LSU cell that holds for every initiator, else log it as INFO.

        Where the spec text states the response code only (DECERR), the code is
        graded and the read data is logged as INFO. Returns True when the cell was
        graded.
        """
        src = cfg.lsu_source.get((addr, op))
        f = _grade(cfg, where, addr, op, resp, rdata) if (addr, op) in cfg.expect else None
        if src is not None:
            w.n_lsu += 1
            with_rdata = (addr, op) in cfg.lsu_rdata
            g = f if with_rdata else _grade(cfg, where, addr, op, resp, rdata, with_rdata=False)
            if g:
                w.lsu.append(f"{g} [{src}]")
            if op == "r" and not with_rdata:
                w.n_obs_rdata += 1
                e = cfg.expect[(addr, op)]
                self.logger.info(
                    "INFO-UNMAPPED-LSU: %s read data 0x%08x (code graded under %s); the "
                    "inbound-port cell gives 0x%08x (%s, %s)",
                    where,
                    rdata,
                    src,
                    e.rdata,
                    e.row,
                    e.column,
                )
            return True
        w.n_obs += 1
        w.n_obs_match += int((addr, op) in cfg.expect and f is None)
        e = cfg.expect.get((addr, op))
        want = f"{e.cell} ({e.row}, {e.column})" if e else "no map cell graded here"
        self.logger.info(
            "INFO-UNMAPPED-LSU: %s answered %s, 0x%08x; the inbound-port cell is %s",
            where,
            _code(resp),
            rdata,
            want,
        )
        return False

    async def _probe_walk(
        self, cfg: SepUnmappedCfg, ua: SepUnmappedAccess, w: _Walk, gate, *, ext: bool
    ):
        """Every probe in walk order on one master, each graded before the next starts.

        On m_axi every cell is graded. On the CPU-LSU path the cells in
        ``cfg.lsu_source`` (all but the holes of the mailbox row) and the route
        watchers are graded; a timeout fails on either path. A held FCOV row
        cell is released only for a graded response cell.
        """
        path = "m_axi" if ext else "lsu"
        for p in cfg.probes:
            await gate.begin()
            r = await ua.probe(p, ext=ext)
            key = (p.group, p.op)
            w.codes.setdefault(key, Counter())[_code(r.resp)] += 1
            where = f"{path} {p.op} 0x{p.addr:08x} ({p.note})"
            # The held row cell is released only when the response cell is graded:
            # on m_axi always, on the LSU only by _lsu_cell or a timeout. The route
            # watchers grade the route, not the cell.
            graded = ext
            if r.lite_reached is not None:
                tally = w.lite.setdefault(key, [0, 0])
                tally[0] += int(r.lite_reached)
                tally[1] += 1
                w.n_watched += 1
                w.n_lite_in += int(r.lite_reached)
                in_page = reaches_syscsr(p.addr)
                if r.lite_reached != in_page:
                    w.decode.append(
                        f"{where} {'did not reach' if in_page else 'reached'} the system-CSR "
                        f"AXI-Lite port; it lies {'in' if in_page else 'outside'} the system "
                        "CSR pages"
                    )
                if not ext and _routed_to_ext(p):
                    w.n_route_obs += 1
                    self.logger.info(
                        "INFO-SYS-RESERVED-ROUTE: %s %s the local crossbar's ext initiator",
                        where,
                        "arrived at" if r.ext_reached else "did not arrive at",
                    )
            if _kept_off_ext(p):
                w.n_loop_graded += 1
                if r.ext_arrivals != 0:
                    w.loop.append(
                        f"{where} showed {r.ext_arrivals} handshake(s) at the local crossbar's "
                        "ext initiator, expected 0"
                    )
            if ext and _routed_to_ext(p):
                w.n_route += 1
                if r.ext_arrivals != 1:
                    w.route.append(
                        f"{where} showed {r.ext_arrivals} handshake(s) at the local crossbar's "
                        "ext initiator, expected 1"
                    )
            if not ext:
                if r.timed_out:
                    w.lsu.append(f"{where} timed out")
                    graded = True
                elif self._lsu_cell(cfg, w, where, p.addr, p.op, r.resp, r.rdata):
                    graded = True
            elif p.group == GROUP_INEXTENT:
                # Graded by CHK-UNMAPPED-CODE only: the map states OKAY for some.
                if r.timed_out:
                    w.code.append(f"{where} timed out")
                else:
                    w.n_hole += 1
            elif r.timed_out:
                w.per_group[p.group].append(f"{where} timed out")
            elif r.resp == RESP_OKAY:
                w.per_group[p.group].append(f"{where} answered OKAY")
            else:
                w.refused[p.group] += 1
            if ext and not r.timed_out:
                w.n_code += 1
                f = _grade(cfg, where, p.addr, p.op, r.resp, r.rdata)
                if f:
                    w.code.append(f)
            if r.alias is not None:
                w.alias.append(f"{where} returned 0x{r.rdata:08x}, the value of {r.alias}")
            if r.changed:
                w.alias.append(f"{where} moved " + ", ".join(r.changed))
            lite_note = ""
            if r.lite_reached is not None:
                lite_note = (
                    f" system-CSR Lite {'reached' if r.lite_reached else 'not reached'},"
                    f" ext initiator {'reached' if r.ext_reached else 'not reached'}"
                )
            self.logger.info(
                "INFO-UNMAPPED-PROBE: %s %s resp=%s rdata=0x%08x%s",
                p.group,
                where,
                _code(r.resp),
                r.rdata,
                lite_note,
            )
            if not ext and p.addr == cfg.mmr_end and p.op == "r":
                if r.timed_out or r.resp == RESP_OKAY:
                    w.tok.append(
                        f"first word past TOKEN_MATCH_FAULT 0x{p.addr:08x} was not refused "
                        f"(resp={_code(r.resp)} timed_out={r.timed_out})"
                    )
            await gate.after(f"{p.group} {where}", graded)

    async def _tail_walk(
        self, cfg: SepUnmappedCfg, ua: SepUnmappedAccess, w: _Walk, gate, *, ext: bool
    ):
        """Every array tail word on one master, read then write, each graded before the next.

        CHK-ARRAY-TAIL grades the m_axi walk. On the CPU-LSU path
        CHK-UNMAPPED-LSU-CODE grades each access against its map cell and the
        re-read of an in-extent tail against the read cell of that tail.
        """
        path = "m_axi" if ext else "lsu"
        for t in cfg.tails:
            for op in ("r", "w"):
                await gate.begin()
                resp, rdata, to, changed, reread = await ua.tail(t, op, ext=ext)
                where = f"{path} {t.label} {op} 0x{t.addr:08x}"
                ext_base, ext_size = cfg.array_extent[t.array]
                extent = (
                    f"array extent 0x{ext_base:08x}-0x{ext_base + ext_size - 1:08x} "
                    f"(base + TOTAL_SIZE 0x{ext_size:x})"
                )
                w.tail_codes[(t.in_extent, op, _code(resp))] += 1
                graded = ext
                if not ext:
                    if to:
                        w.lsu.append(f"{where} timed out")
                        graded = True
                    else:
                        graded = self._lsu_cell(cfg, w, where, t.addr, op, resp, rdata)
                    if reread is not None:
                        r_resp, r_data, r_to = reread
                        again = f"{where} re-read after the write"
                        if r_to:
                            w.lsu.append(f"{again} timed out")
                        else:
                            w.n_reread += 1
                            f = _grade(cfg, again, t.addr, "r", r_resp, r_data)
                            if f:
                                w.lsu.append(f)
                    if not to and not t.in_extent and op == "r" and resp != RESP_OKAY:
                        hit = ua.read_alias(rdata)
                        if hit is not None:
                            w.alias.append(f"{where} returned the value of {hit}")
                    if changed:
                        w.alias.append(f"{where} moved " + ", ".join(changed))
                    await gate.after(where, graded)
                    continue
                if not to:
                    w.n_code += 1
                    f = _grade(cfg, where, t.addr, op, resp, rdata)
                    if f:
                        w.code.append(f)
                if to:
                    w.tail.append(f"{where} timed out")
                elif t.in_extent:
                    w.n_in += 1
                    if resp != RESP_OKAY:
                        w.tail.append(f"{where} is inside the {extent} but answered {_code(resp)}")
                    elif op == "r" and rdata != 0:
                        w.tail.append(f"{where} is inside the {extent} but read 0x{rdata:08x}")
                else:
                    w.n_past += 1
                    if resp == RESP_OKAY:
                        w.tail.append(f"{where} is past the {extent} but answered OKAY")
                    elif op == "r":
                        hit = ua.read_alias(rdata)
                        if hit is not None:
                            w.alias.append(f"{where} returned the value of {hit}")
                if reread is not None:
                    w.n_reread += 1
                    r_resp, r_data, r_to = reread
                    if r_to or r_resp != RESP_OKAY:
                        w.tail.append(
                            f"{where} re-read after the write answered {_code(r_resp)} "
                            f"timed_out={r_to} inside the {extent}"
                        )
                    elif r_data != 0:
                        w.tail.append(
                            f"{where} re-read after the write returned 0x{r_data:08x} inside "
                            f"the {extent}; the write was not discarded"
                        )
                if changed:
                    w.alias.append(f"{where} moved " + ", ".join(changed))
                await gate.after(where)
