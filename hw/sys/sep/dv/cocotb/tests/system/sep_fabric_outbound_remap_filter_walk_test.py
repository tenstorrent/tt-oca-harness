# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every AP/STEE output-remap region and every outbound-filter entry, full width.

RANDCFG. Each of the 2 x N_REGIONS remap regions is paired with its own
outbound-filter entry (AP region r -> entry r, STEE region r -> entry
N_REGIONS + r). For each pair the test runs two phases with offsets O and ~O,
so the remapped target X sits below 2^55 in phase 1 and at or above 2^55 in
phase 2, and every offset, START_ADDR and END_ADDR bit takes both a 0->1 and a
1->0 step. Every outbound beat is a CPU-LSU read of the region's local window
(the outbound responder ``tb/sep_outbound_mbx.sv`` answers OKAY at any
address).

The outbound filter blocks by default, and only the entry under test is
enabled. So the response of each read shows where the remapped beat landed:
an OKAY means the beat's 56-bit address is inside the programmed window, and
a DECERR means it is outside. Remap and filter grade each other; a wrong upper
offset bit, or a wrong upper compare bit, changes the response.

Burst leg (after the walk, every region with valid 0, so a beat keeps its
own address X). Two passes. Pass p sets FILTER_CONFIG.allow_burst on one half
of the 32 outbound entries and clears it on the other; pass 1 swaps the
halves, so every entry holds allow_burst 0 and 1 in turn (a readback control,
not a graded response). Two seeded entries over the 4 KB page of X decide the
graded responses of a pass: d0 from the allow_burst 0 half and d1 from the
allow_burst 1 half, read and write allowed, src_id 0; the other entries stay
disabled. The leg ends with every entry at its RDL reset. The
expected response comes from ``env/sep_filter_model.py``
(``hw/ip/axi_filter/doc/index.adoc``, "Match, Then Permit": an entry matches a
burst only with allow_burst 1, a failed match falls through, the
lowest-numbered match wins, and no match blocks on the SEP outbound instance,
"Instances"). In pass 0 d0 < d1, so the burst falls through d0 to d1; in
pass 1 d1 < d0, so d1 is the lowest match.

The LSU splice stands in as the burst initiator: the System Interface, the
only SEP initiator that may issue bursts, has no path to the System Periph
target, so it does not reach the outbound filter
(``hw/sys/sep/doc/fabric.adoc:37-39``, ``:72-75``, ``:179-191``). A RED on
CHK-WALK-BURST-DENY or CHK-WALK-BURST-ALLOW therefore needs triage of the
splice path to the filter before a filter defect is claimed.

no_cpu, +skip_fuse_sense: remap and the outbound filter do not depend on
sense; the outbound filter skip is tied off in RTL.

Checkers:
  CHK-WALK-READBACK  each programmed START/END (56 bits), FILTER_CONFIG and
                     remap ATTRS (offset[55:0] + valid) reads back as the
                     readback model says.
  CHK-WALK-ALLOW     a random 56-bit window that holds X answers OKAY.
  CHK-WALK-EXACT     the one granule that holds X answers OKAY, and the
                     neighbour beat (next granule, same region) answers DECERR.
                     In phase 1 a write of 0 follows each of these reads at the
                     same address and must answer the same way, so every entry
                     also admits and refuses a write.
  CHK-WALK-ABOVE     START = ~start of the ALLOW window (> X) answers DECERR.
  CHK-WALK-BELOW     END = ~end of the ALLOW window (< X) answers DECERR.
  CHK-WALK-BIT       for every address bit k above the granule and for each
                     bound, a window where that bound's bit k alone decides
                     the response for a phase-2 beat of the region (the beat
                     is chosen per bit among the region's beats): a compare
                     that ignores bit k of either bound flips the answer.
                     Every such window is read back (CHK-WALK-READBACK).
  CHK-WALK-PASSTHRU  with valid cleared, the exact granule at the beat's own
                     (untranslated) address answers OKAY, and the granule at
                     the translated address answers DECERR: the beat passes
                     through with its address unchanged.
  CHK-WALK-BURST-DENY  with only d0 enabled, a 2-beat INCR read answers
                     DECERR on both R beats with RLAST on the last beat only,
                     and a 2-beat INCR write answers BRESP DECERR (index.adoc,
                     "Blocked Transactions"; every beat of a burst is returned,
                     Arm IHI 0022 Issue L A3.1.2, A3.2.2 and A5.1.1). Four
                     bursts: AR and AW in each pass.
  CHK-WALK-BURST-ALLOW with d1 also enabled, the same bursts answer OKAY on
                     every beat. Four bursts.
  Reach lines that FAIL the test: CTRL-WALK-BURST-HALF (allow_burst of all 32
  entries reads back as the pass plans), CTRL-WALK-BURST-SINGLE (a single
  read and write at X answer OKAY through d0, so the d0 window is live when
  the burst is refused), CTRL-WALK-BURST-STIM (per burst, the master pins
  carry AxLEN 1, AxSIZE 3, INCR at X; PASS line "pass <p> <AR|AW>
  addr=0x.. len=1 size=3 burst=INCR") and CTRL-WALK-BURST-RESTORE (after the leg,
  FILTER_CONFIG, START_ADDR and END_ADDR of all 32 entries read back as their
  RDL reset).
  Negative controls: +sep_walk_burst_ctrl=deny_ar|deny_aw|allow_ar|allow_aw
  changes the stimulus of that check on that channel in pass 0, before its
  burst, and keeps the expected response. deny_*: d0 is set to allow_burst 1,
  so the burst matches d0 and answers OKAY where CHK-WALK-BURST-DENY wants
  DECERR. allow_*: d1 is disabled, so the burst matches nothing and answers
  DECERR where CHK-WALK-BURST-ALLOW wants OKAY. The filter-model sanity check
  of that burst is skipped and logged as INFO-NEG-CONTROL.

FCOV: the owner window of this leaf
(``sep_remap_output_offset_cg.cp_valid0_passthru``) is open only for the
CHK-WALK-PASSTHRU read at the beat's own address, one read per pair, after the
remap region and the filter entry are programmed and read back. It closes
after that read is graded, or before its FAIL raises. The sampler takes the
read only when the PR-OUT address equals the issued address while the region
``valid`` is 0 and the read completes OKAY, the response CHK-WALK-PASSTHRU
grades, so it samples only a read that passes the check.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_common import outbound_ns, outbound_user
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_filter_model import GRANULE_4K, TERM_BURST, FilterEntry
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0
from seq_lib.sep_axi_access_seq import (
    SepAxiAccessSeq,
    capture_addr_handshake,
    take_handshake,
)
from seq_lib.sep_fabric_csr_bank_seq import (
    AP_BASE,
    F_ALLOW_BURST,
    FILTER_CFG_LO_FIELDS,
    OUTFILT_BASE,
    STEE_BASE,
)
from seq_lib.sep_fabric_entry_walk_seq import (
    ADDR_MASK,
    ADDR_W,
    GRANULE_BYTES,
    SepFilterEntryWalker,
    SepRemapRegionDriver,
    bit_legs,
    containing_window,
    exact_window,
    granule,
)
from seq_lib.sep_fabric_filter_bank_seq import END_RESET, START_RESET, SepFilterBank
from seq_lib.sep_inbound_filter_rule_seq import AXI_BURST_INCR
from seq_lib.sep_outbound_remap_seq import (
    AP_REGION_BASE,
    IDX_START,
    N_REGIONS,
    OUTFILT_N_ENTRIES,
    RESP_DECERR,
    RESP_OKAY,
    STEE_REGION_BASE,
    remap_access_addr,
    remap_probe_seq,
    remapped_addr,
)

TEST = "sep_fabric_outbound_remap_filter_walk_test"

# clk_i edges the window stays open after a passing read, so the close never
# falls in the clock of the read completion that the sampler counts.
WINDOW_HOLD_CYCLES = 2

_REGION_SPAN = 1 << IDX_START

# Burst leg. Its seed stream is apart from the pair draws, so they keep their
# seed mapping.
_BURST_SALT = 0x4255_5253_5457
BURST_BEATS = 2
# AxSIZE 3: 8-byte beats, the 64-bit data bus of the SEP outbound filter
# (hw/ip/axi_filter/doc/index.adoc, "Instances").
BURST_SIZE = 3
BURST_BYTES = BURST_BEATS << BURST_SIZE
# Negative controls: +sep_walk_burst_ctrl=<deny|allow>_<ar|aw> changes the
# filter programming before that burst, so its check must FAIL.
BURST_CTRL_PLUSARG = "sep_walk_burst_ctrl"
BURST_CTRLS = ("deny_ar", "deny_aw", "allow_ar", "allow_aw")
# RDL reset of the FILTER_CONFIG RW fields (both banks share the layout).
FILTER_CFG_RESET = (
    INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.reset32("FILTER_CONFIG") & FILTER_CFG_LO_FIELDS
)
TOP_BIT = 1 << (ADDR_W - 1)
if OUTFILT_N_ENTRIES < 2 * N_REGIONS:
    raise RuntimeError(
        f"{OUTFILT_N_ENTRIES} outbound entries cannot pair with 2 x {N_REGIONS} remap regions"
    )


class _Pair:
    """One region/entry pair and its seed-derived values (single source of truth)."""

    def __init__(self, rng: SepSeededRng, bank: str, region: int) -> None:
        self.bank = bank
        self.region = region
        self.csr_base = AP_BASE if bank == "AP" else STEE_BASE
        self.entry = region if bank == "AP" else N_REGIONS + region
        region_base = AP_REGION_BASE if bank == "AP" else STEE_REGION_BASE
        # 8-byte aligned, not the last granule, so the neighbour stays in-region.
        self.intra = rng.randrange(0, _REGION_SPAN - GRANULE_BYTES, GRANULE_BYTES)
        self.access = remap_access_addr(region_base, region, self.intra)
        self.neighbour = remap_access_addr(region_base, region, self.intra + GRANULE_BYTES)
        self.o1 = rng.getrandbits(ADDR_W) & ~TOP_BIT & ADDR_MASK
        self.o2 = ~self.o1 & ADDR_MASK
        self.region_base = region_base
        # Beats of the same region whose intra offset differs in one bit, so
        # bit_legs can pick, per address bit, a beat where that bit decides.
        self.probe_intras = [self.intra] + [
            self.intra ^ (1 << b)
            for b in range(GRANULE_BYTES.bit_length() - 1, IDX_START)
            if (self.intra ^ (1 << b)) < _REGION_SPAN
        ]
        self.rng = rng

    def target(self, offset: int) -> int:
        return remapped_addr(offset, self.intra)

    def probes(self, offset: int) -> list[tuple[int, int]]:
        """(local access address, remapped target) for every probe beat."""
        return [
            (remap_access_addr(self.region_base, self.region, i), remapped_addr(offset, i))
            for i in self.probe_intras
        ]

    def tag(self) -> str:
        return f"{self.bank} r{self.region}/entry {self.entry}"


@pyuvm.test()
class sep_fabric_outbound_remap_filter_walk_test(sep_base_test):
    """All remap regions x their outbound entries, offsets and bounds at full width."""

    async def _access(self, addr: int, *, deny: bool, write: bool) -> int:
        if deny:
            self.env.axi_monitor.arm_expected_decerr(1)
        seq = remap_probe_seq(addr, expect_error=deny, write=write)
        await self.start_seq(seq)
        return seq.resp_code

    async def _expect(
        self,
        chk: str,
        pair: _Pair,
        addr: int,
        x: int,
        win,
        *,
        deny: bool,
        graded: bool = False,
        write: bool = False,
    ) -> None:
        """Read ``addr``, or write 0 to it, and grade its response.

        ``graded`` opens the owner window right before the read; it closes
        after a pass, or before the FAIL raises.
        """
        if graded:
            open_graded_window(TEST, self.logger)
        resp = await self._access(addr, deny=deny, write=write)
        want = RESP_DECERR if deny else RESP_OKAY
        if resp != want:
            close_graded_window(self.logger)
            raise AssertionError(
                f"{chk} FAIL: {pair.tag()} {'write' if write else 'read'} 0x{addr:08x} "
                f"(target 0x{x:014x}) with window "
                f"0x{win[0]:014x}..0x{win[1]:014x} resp={resp}, want {want}"
            )
        if graded:
            await ClockCycles(cocotb.top.clk_i, WINDOW_HOLD_CYCLES)
            close_graded_window(self.logger)

    async def _burst(self, addr: int, *, write: bool):
        """One INCR burst of BURST_BEATS beats at ``addr``; the test grades the reply.

        Returns the sequence, the (RRESP, RID, RLAST) of each R beat on the bus
        (read), and the address handshake on the master pins.
        """
        mon = self.env.axi_monitor
        # A credit for every DECERR the burst can carry, so a DECERR reaches the
        # graded compare instead of failing first in the bus monitor.
        credits = 1 if write else BURST_BEATS
        mon.arm_expected_decerr(credits)
        hs = cocotb.start_soon(capture_addr_handshake("aw" if write else "ar"))
        if not write:
            mon.start_beat_capture()
        seq = SepAxiAccessSeq(
            "walk_burst_wr" if write else "walk_burst_rd",
            op=SepAxiOp.WRITE if write else SepAxiOp.READ,
            addr=addr,
            length=BURST_BYTES,
            size=BURST_SIZE,
            burst=AXI_BURST_INCR,
            allow_unverified_write_resp=write,
            allow_ungraded_read_resp=not write,
        )
        await self.start_seq(seq)
        beats: list = []
        if write:
            used = int(seq.resp_code == RESP_DECERR)
        else:
            mon.take_beat_capture()
            beats = list(mon.last_beat_detail)
            used = sum(1 for b in beats if b[0] == RESP_DECERR)
        mon.release_expected_decerr(max(0, credits - used))
        return seq, beats, take_handshake(hs)

    async def _grade_burst(
        self, chk: str, want: int, pas: int, addr: int, verdict, *, write: bool
    ) -> None:
        """Send one burst and grade its reply against ``want``.

        Write: BRESP. Read: BURST_BEATS R beats, each with RRESP ``want`` and
        RLAST on the last beat only.
        """
        ch = "aw" if write else "ar"
        seq, beats, hs = await self._burst(addr, write=write)
        want_hs = {
            "addr": addr,
            "len": BURST_BEATS - 1,
            "size": BURST_SIZE,
            "burst": AXI_BURST_INCR,
        }
        if hs != want_hs:
            raise AssertionError(
                f"CTRL-WALK-BURST-STIM FAIL: pass {pas} {ch.upper()} pins carried {hs}, "
                f"expected {want_hs}"
            )
        self.logger.info(
            "CTRL-WALK-BURST-STIM PASS: pass %d %s addr=0x%08x len=%d size=%d burst=INCR",
            pas,
            ch.upper(),
            hs["addr"],
            hs["len"],
            hs["size"],
        )
        if seq.timed_out:
            raise AssertionError(
                f"{chk} FAIL: pass {pas} {ch.upper()} burst 0x{addr:08x}: the "
                f"{'B' if write else 'R'} handshake did not retire in the AXI timeout"
            )
        if write:
            got = seq.resp_code
            ok = got == want
            shown = f"BRESP={got}"
        else:
            got = [(b[0], b[2]) for b in beats]
            exp = [(want, int(i == BURST_BEATS - 1)) for i in range(BURST_BEATS)]
            ok = got == exp
            shown = f"R beats (rresp, rid, rlast)={beats}"
        line = (
            f"pass {pas} {ch.upper()} AxLEN={BURST_BEATS - 1} at 0x{addr:08x} "
            f"{verdict.summary()} want={want} {shown}"
        )
        if not ok:
            raise AssertionError(f"{chk} FAIL: {line}")
        self.logger.info("%s PASS: %s", chk, line)

    async def _arm_burst_ctrl(
        self,
        ctrl: str | None,
        kind: str,
        pas: int,
        write: bool,
        bank: SepFilterBank,
        d0: int,
        d1: int,
    ) -> bool:
        """Apply the negative control of ``kind`` on this channel in pass 0.

        deny: d0 gets allow_burst 1, so the burst matches d0. allow: d1 is
        disabled, so the burst matches nothing. Returns True when armed.
        """
        ch = "aw" if write else "ar"
        if pas != 0 or ctrl != f"{kind}_{ch}":
            return False
        if kind == "deny":
            await bank.set_allow_burst(d0, True)
            change = f"d0={d0} set to allow_burst 1, the burst matches d0"
        else:
            await bank.set_enabled(d1, False)
            change = f"d1={d1} disabled, the burst matches no entry"
        self.logger.info(
            "INFO-NEG-CONTROL seed=%d plusarg=%s=%s chk=CHK-WALK-BURST-%s: %s %s; "
            "filter-model sanity check of this burst skipped",
            self.random_seed(),
            BURST_CTRL_PLUSARG,
            ctrl,
            kind.upper(),
            ch.upper(),
            change,
        )
        return True

    async def _burst_leg(self) -> dict[str, int]:
        """Burst refusal and admission on the outbound filter.

        Pass p sets allow_burst on one half of the entries and clears it on
        the other; pass 1 swaps the halves, and the readback of all 32 entries
        is a reach control. Two seeded entries decide the graded responses of a
        pass: d0 (allow_burst 0) and d1 (allow_burst 1), both over the 4 KB
        page of X, read and write allowed. The other entries stay disabled.
        The leg ends with every entry at its RDL reset.
        """
        ctrl = cocotb.plusargs.get(BURST_CTRL_PLUSARG)
        if ctrl is not None and ctrl not in BURST_CTRLS:
            raise ValueError(f"+{BURST_CTRL_PLUSARG}={ctrl}: expected one of {BURST_CTRLS}")
        rng = SepSeededRng(self.random_seed() ^ _BURST_SALT)
        bank = SepFilterBank(self, "out")
        n = bank.n
        half = n // 2
        halves = (range(0, half), range(half, n))
        if _REGION_SPAN % BURST_BYTES:
            raise RuntimeError(f"region span 0x{_REGION_SPAN:x} is not a whole number of bursts")
        region = rng.randrange(N_REGIONS)
        intra = rng.randrange(0, _REGION_SPAN, BURST_BYTES)
        # Every remap region has valid 0 here, so the beat keeps its own address
        # (CHK-WALK-PASSTHRU).
        x = remap_access_addr(AP_REGION_BASE, region, intra)
        page = x & ~(GRANULE_4K - 1)
        if x % BURST_BYTES or (x - page) + BURST_BYTES > GRANULE_4K:
            raise RuntimeError(f"burst at 0x{x:08x} crosses a 4 KB page")
        ns = outbound_ns("ap", x)
        user = outbound_user("ap")
        counts = {"DENY": 0, "ALLOW": 0}

        for pas in range(2):
            on_half, off_half = halves[1 - pas], halves[pas]
            mask = 0
            for i in range(n):
                cfg = await bank.set_allow_burst(i, i in on_half)
                if cfg & F_ALLOW_BURST:
                    mask |= 1 << i
            want_mask = sum(1 << i for i in on_half)
            if mask != want_mask:
                raise AssertionError(
                    f"CTRL-WALK-BURST-HALF FAIL: pass {pas} allow_burst read back "
                    f"0x{mask:08x}, want 0x{want_mask:08x}"
                )
            self.logger.info(
                "CTRL-WALK-BURST-HALF PASS: pass %d allow_burst read back 0x%08x on %d entries",
                pas,
                mask,
                n,
            )
            d0 = off_half[rng.randrange(len(off_half))]
            d1 = on_half[rng.randrange(len(on_half))]
            for idx, burst_on, enabled in ((d0, False, True), (d1, True, False)):
                await bank.program(
                    idx,
                    FilterEntry(
                        start=page,
                        end=page | (GRANULE_4K - 1),
                        enabled=enabled,
                        read_allowed=True,
                        write_allowed=True,
                        allow_ns=bool(ns),
                        allow_burst=burst_on,
                        src_id=0,
                    ),
                )
            self.logger.info(
                "burst leg pass %d: X=0x%08x (AP r%d) page=0x%08x d0=%d (allow_burst 0) "
                "d1=%d (allow_burst 1)",
                pas,
                x,
                region,
                page,
                d0,
                d1,
            )

            # Only d0 is enabled. A single beat matches it; a burst fails its
            # burst term and matches nothing.
            for write in (False, True):
                v = bank.model.verdict(x, write=write, prot1=ns, user=user, axlen=0)
                if not (v.allowed and v.winner == d0):
                    raise RuntimeError(f"burst leg: single beat {v.summary()}, want winner d0={d0}")
                resp = await self._access(x, deny=False, write=write)
                if resp != RESP_OKAY:
                    raise AssertionError(
                        f"CTRL-WALK-BURST-SINGLE FAIL: pass {pas} {'write' if write else 'read'} "
                        f"0x{x:08x} with only d0={d0} enabled resp={resp}, want {RESP_OKAY}"
                    )
            self.logger.info(
                "CTRL-WALK-BURST-SINGLE PASS: pass %d single read and write at 0x%08x OKAY "
                "through d0=%d",
                pas,
                x,
                d0,
            )
            for write in (False, True):
                armed = await self._arm_burst_ctrl(ctrl, "deny", pas, write, bank, d0, d1)
                v = bank.model.verdict(x, write=write, prot1=ns, user=user, axlen=BURST_BEATS - 1)
                terms = bank.model.entries[d0].failed_terms(
                    x, prot1=ns, user=user, axlen=BURST_BEATS - 1
                )
                if not armed and (v.reason != "no_match" or terms != [TERM_BURST]):
                    raise RuntimeError(f"burst leg deny: {v.summary()} d0 terms={terms}")
                await self._grade_burst("CHK-WALK-BURST-DENY", RESP_DECERR, pas, x, v, write=write)
                counts["DENY"] += 1

            # d1 joins. The burst falls through d0 (pass 0, d0 < d1) or meets d1
            # first (pass 1, d1 < d0); either way d1 is its only match.
            await bank.set_enabled(d1, True)
            for write in (False, True):
                armed = await self._arm_burst_ctrl(ctrl, "allow", pas, write, bank, d0, d1)
                v = bank.model.verdict(x, write=write, prot1=ns, user=user, axlen=BURST_BEATS - 1)
                if not armed and not (v.allowed and v.winner == d1 and v.fallthrough == (d0 < d1)):
                    raise RuntimeError(f"burst leg allow: {v.summary()}, want winner d1={d1}")
                await self._grade_burst("CHK-WALK-BURST-ALLOW", RESP_OKAY, pas, x, v, write=write)
                counts["ALLOW"] += 1

            await bank.restore_reset(d0)
            await bank.restore_reset(d1)

        await self._burst_restore(bank)
        return counts

    async def _burst_restore(self, bank: SepFilterBank) -> None:
        """Put every outbound entry back to its RDL reset and read it back exactly.

        ``program`` clears FILTER_CONFIG before it writes the range, so the
        range is written under ``allow_burst`` 0 (8-byte granule). START 0 and
        END 7 then lie in one granule and read back as written, whatever 4 KB
        write-back an earlier ``allow_burst`` 1 left in END
        (``hw/ip/axi_filter/regs/filter_ctrl.rdl``, START_ADDR and END_ADDR).
        """
        bad = []
        for i in range(bank.n):
            await bank.program(i, FilterEntry(start=START_RESET, end=END_RESET), check=False)
            cfg, s, e = await bank.read_entry(i)
            got = (cfg & FILTER_CFG_LO_FIELDS, s, e)
            if got != (FILTER_CFG_RESET, START_RESET, END_RESET):
                bad.append(f"entry {i} cfg=0x{got[0]:08x} start=0x{s:014x} end=0x{e:014x}")
        line = (
            f"{bank.n} outbound entries, want cfg=0x{FILTER_CFG_RESET:08x} "
            f"start=0x{START_RESET:014x} end=0x{END_RESET:014x}"
        )
        if bad:
            raise AssertionError(f"CTRL-WALK-BURST-RESTORE FAIL: {line}; {'; '.join(bad)}")
        self.logger.info("CTRL-WALK-BURST-RESTORE PASS: %s read back exactly", line)

    async def run_scenario(self) -> None:
        try:
            await self._walk()
        finally:
            close_graded_window(self.logger)

    async def _walk(self) -> None:
        rng = SepSeededRng(self.random_seed())
        pairs = [_Pair(rng, b, r) for b in ("AP", "STEE") for r in range(N_REGIONS)]
        self.logger.info(
            "outbound walk: %d pairs, IDX_START=%d, granule=%d",
            len(pairs),
            IDX_START,
            GRANULE_BYTES,
        )
        await self.bring_up_no_cpu()
        filt = SepFilterEntryWalker(
            self, bank_base=OUTFILT_BASE, bank="OUTFILT", n_entries=OUTFILT_N_ENTRIES
        )
        remap = SepRemapRegionDriver(self)
        counts = dict.fromkeys(("ALLOW", "EXACT", "ABOVE", "BELOW", "BIT", "PASSTHRU"), 0)

        for p in pairs:
            e = p.entry
            # Phase 1: offset O1 (bit 55 clear), so X1 < 2^55.
            x1 = p.target(p.o1)
            assert x1 < TOP_BIT, f"{p.tag()} X1 0x{x1:014x} is not below the top address bit"
            await remap.program(p.csr_base, p.region, p.o1, True)
            allow = containing_window(p.rng, x1)
            await filt.program_window(e, *allow)
            win = await filt.check_window(e, "allow-1")
            await filt.set_enabled(e, True, ns=outbound_ns(p.bank.lower(), x1))
            await self._expect("CHK-WALK-ALLOW", p, p.access, x1, win, deny=False)
            await self._expect("CHK-WALK-ALLOW", p, p.access, x1, win, deny=False, write=True)

            ex = exact_window(x1)
            await filt.program_window(e, *ex)
            win = await filt.check_window(e, "exact-1")
            await self._expect("CHK-WALK-EXACT", p, p.access, x1, win, deny=False)
            await self._expect("CHK-WALK-EXACT", p, p.access, x1, win, deny=False, write=True)
            nx = p.target(p.o1) + GRANULE_BYTES
            assert granule(nx) != granule(x1)
            await self._expect("CHK-WALK-EXACT", p, p.neighbour, nx, win, deny=True)
            await self._expect("CHK-WALK-EXACT", p, p.neighbour, nx, win, deny=True, write=True)

            above_start = ~allow[0] & ADDR_MASK
            above = (above_start, p.rng.randrange(above_start, ADDR_MASK + 1))
            assert granule(above[0]) > granule(x1)
            await filt.program_window(e, *above)
            win = await filt.check_window(e, "above-1")
            await self._expect("CHK-WALK-ABOVE", p, p.access, x1, win, deny=True)

            # Phase 2: offset O2 = ~O1 (bit 55 set), so X2 >= 2^55.
            x2 = p.target(p.o2)
            assert x2 >= TOP_BIT, f"{p.tag()} X2 0x{x2:014x} is not at or above the top address bit"
            await remap.program(p.csr_base, p.region, p.o2, True)
            allow2 = containing_window(p.rng, x2)
            await filt.program_window(e, *allow2)
            win = await filt.check_window(e, "allow-2")
            await filt.set_enabled(e, True, ns=outbound_ns(p.bank.lower(), x2))
            await self._expect("CHK-WALK-ALLOW", p, p.access, x2, win, deny=False)

            below_end = ~allow2[1] & ADDR_MASK
            below = (p.rng.randrange(0, below_end + 1), below_end)
            assert granule(below[1]) < granule(x2)
            await filt.program_window(e, *below)
            win = await filt.check_window(e, "below-2")
            await self._expect("CHK-WALK-BELOW", p, p.access, x2, win, deny=True)

            ex2 = exact_window(x2)
            await filt.program_window(e, *ex2)
            win = await filt.check_window(e, "exact-2")
            await self._expect("CHK-WALK-EXACT", p, p.access, x2, win, deny=False)

            probes = p.probes(p.o2)
            for k, field, bwin, bit_allow, i in bit_legs([x for _, x in probes]):
                acc, x = probes[i]
                await filt.program_window(e, *bwin)
                bwin = await filt.check_window(e, f"bit{k}-{field}")
                await self._expect(
                    f"CHK-WALK-BIT k={k} {field}", p, acc, x, bwin, deny=not bit_allow
                )
                counts["BIT"] += 1

            # valid=0: the beat keeps its local address. The granule at X2
            # misses it; the granule at its own address admits it.
            await remap.program(p.csr_base, p.region, p.o2, False)
            assert granule(p.access) != granule(x2)
            await filt.program_window(e, *ex2)
            win = await filt.check_window(e, "passthru-x2")
            await self._expect("CHK-WALK-PASSTHRU", p, p.access, p.access, win, deny=True)
            own = exact_window(p.access)
            await filt.program_window(e, *own)
            win = await filt.check_window(e, "passthru-own")
            await filt.set_enabled(e, True, ns=outbound_ns(p.bank.lower(), p.access))
            await self._expect(
                "CHK-WALK-PASSTHRU", p, p.access, p.access, win, deny=False, graded=True
            )

            await filt.restore(e)
            await remap.program(p.csr_base, p.region, 0, False)
            counts["ALLOW"] += 3
            counts["EXACT"] += 5
            counts["ABOVE"] += 1
            counts["BELOW"] += 1
            counts["PASSTHRU"] += 2
            self.logger.info(
                "pair %s: O1=0x%014x X1=0x%014x O2=0x%014x X2=0x%014x "
                "allow1=0x%014x..0x%014x above=0x%014x.. below=..0x%014x",
                p.tag(),
                p.o1,
                x1,
                p.o2,
                x2,
                allow[0],
                allow[1],
                above[0],
                below[1],
            )

        n = len(pairs)
        self.logger.info(
            "CHK-WALK-READBACK PASS: %d filter readbacks over %d entries and %d remap ATTRS "
            "readbacks over %d regions match the 56-bit model",
            filt.readbacks,
            n,
            remap.readbacks,
            n,
        )
        self.logger.info(
            "CHK-WALK-ALLOW PASS: %d accesses in wide windows holding X answered OKAY",
            counts["ALLOW"],
        )
        self.logger.info(
            "CHK-WALK-EXACT PASS: %d exact-granule accesses (OKAY at X, DECERR at the neighbour)",
            counts["EXACT"],
        )
        self.logger.info(
            "CHK-WALK-ABOVE PASS: %d windows with START above X answered DECERR",
            counts["ABOVE"],
        )
        self.logger.info(
            "CHK-WALK-BELOW PASS: %d windows with END below X answered DECERR", counts["BELOW"]
        )
        self.logger.info(
            "CHK-WALK-BIT PASS: %d single-bit windows (bits %d..%d of START and END on every "
            "entry) decided the response",
            counts["BIT"],
            GRANULE_BYTES.bit_length() - 1,
            ADDR_W - 1,
        )
        self.logger.info(
            "CHK-WALK-PASSTHRU PASS: %d reads with valid clear (OKAY at the untranslated "
            "address, DECERR at the translated one)",
            counts["PASSTHRU"],
        )

        burst = await self._burst_leg()
        if burst != {"DENY": 4, "ALLOW": 4}:
            raise AssertionError(f"burst leg graded {burst}, want 4 DENY and 4 ALLOW bursts")
        self.logger.info(
            "CHK-WALK-BURST-DENY PASS: %d bursts (AR and AW, both halves) with only the "
            "allow_burst 0 entry over X answered DECERR on every beat",
            burst["DENY"],
        )
        self.logger.info(
            "CHK-WALK-BURST-ALLOW PASS: %d bursts with the allow_burst 1 entry also over X "
            "answered OKAY on every beat",
            burst["ALLOW"],
        )
