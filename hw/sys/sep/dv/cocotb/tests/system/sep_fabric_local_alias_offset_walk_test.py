# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every local-master alias-remap region with full-width offsets and drawn bounds.

RANDCFG. The CPU-LSU source beat is a staged CSR word in the inbound-filter
bank page (a pure-RW START_ADDR low word of the last inbound entry, which stays
disabled). For each of the N_REGIONS alias regions:

  * Hit. The region starts at the source page and its offset sends the beat to a
    seed-chosen 56-bit target T at or above EXTERNAL_TO_CHIPLET_BASE_ADDR, so
    the beat leaves on the SMU path through the block-by-default outbound
    filter. Only the outbound entry under test is enabled, holding the one
    granule at T: an OKAY shows the beat reached T exactly, and the next beat
    (next granule) answers DECERR. The region runs offset O, then ~O.
  * Miss. A region that starts above the source page (start S, then ~S) does
    not translate: the read answers OKAY with the staged value. A region that
    starts at the source page and ends there (END = source page, valid set,
    offset ~O) does not translate either, so the END compare decides a beat.
  * Valid clear. The hit bounds with valid=0 do not translate either.
  * Inverted. A valid region whose END is below its START does not translate
    (``hw/ip/axi_alias_remap/regs/alias_remap.rdl:32``: "A region whose end is
    at or below its start contains no address and never remaps"). Two forms
    per region, each placed so that a wrap-around compare would admit the
    source page: START at the source page with END drawn below the programmed
    banks, and START drawn above the source page with END drawn between the
    source page and START. The offset is ~O, whose target the outbound entry
    still admits, so a translated beat returns the responder's data.

So every offset bit takes a 0->1 and a 1->0 step and decides where the beat
lands. START and END are graded at the drawn bounds only: START at the source
page (hit) and at S and ~S above it (miss), END at E and ~E above the source
page (hit) and at the source page (miss). Each START and END bit takes both
values in the readback, but no single START or END bit is shown to decide a
response.

The rewrite is ``{offset[55:12] + addr[55:12], addr[11:0]}`` with the page sum
modulo 2^44, so a carry out of bit 55 is discarded
(``hw/ip/axi_alias_remap/regs/alias_remap.rdl:42``); the region matches when
start <= addr < end (end is non-inclusive).

Carry. One region's offset sends the source page to the cold scratch page, a
page below it, so the page sum carries out of bit 55. With the carry discarded
the beat goes to the cold scratch page plus the source's low 12 bits, an
unbacked word of the Reserved row of the scratch page past the two banks
(0x108020C0-0x10802FFF); every
address below 0x1_0000_0000 returns to the peripheral crossbar
(``hw/sys/sep/doc/fabric.adoc:192-193``), whose ``SEP_LOCAL`` initiator uses the same
decode as inbound traffic (``fabric.adoc:145-147``). The memory map gives that span
DECERR, 0xBADCAB1E (``hw/sys/sep/regs/include/sep_memory_map.rdl:13,17``,
``OCAH_SEP_DECERR`` as the gap response; the response is the inbound
answer, ``hw/sys/sep/doc/memory_map.adoc:71-74``). The expected row and cell come
from the generated memory map (``env/sep_decode_resp.py``).

no_cpu, +skip_fuse_sense.

Checkers:
  CHK-ALIAS-WALK-READBACK  alias START/END/ATTRS and the outbound entry read
                           back as programmed (56 bits).
  CHK-ALIAS-WALK-HIT       the translated beat answers OKAY in the one
                           granule at T, and DECERR one granule up.
  CHK-ALIAS-WALK-HIT-WR    a write to the source address in a live region
                           answers OKAY, leaves on PR-OUT with AWADDR = T and
                           leaves the staged word unchanged; the write one
                           granule up answers DECERR with no PR-OUT AW.
  CHK-ALIAS-WALK-MISS      a region above the source page, or one whose END
                           is the source page, leaves the beat untranslated:
                           OKAY with the staged value.
  CHK-ALIAS-WALK-VALID     valid=0 leaves the beat untranslated: OKAY with the
                           staged value.
  CHK-ALIAS-WALK-INVERTED  a valid region with END below START, in both forms,
                           leaves the beat untranslated: OKAY with the staged
                           value.
  CHK-ALIAS-CARRY          the carry read leaves the alias remap (PR-ALIAS-OUT)
                           with ARADDR equal to the target with the carry
                           discarded, answers DECERR with 0xBADCAB1E, and no
                           AR leaves on PR-OUT.
"""

from __future__ import annotations

import pyuvm
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import expected_unbacked
from env.sep_fabric_common import outbound_ns
from env.sep_fabric_tap import SepFabricTap
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_ATTRS,
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_END_RESET,
    ALIAS_START,
    ALIAS_STRIDE,
    FILTER_START_ADDR,
    FILTER_STRIDE,
    INFILT_BASE,
    OUTFILT_BASE,
)
from seq_lib.sep_fabric_entry_walk_seq import (
    ADDR_MASK,
    GRANULE_BYTES,
    SepFilterEntryWalker,
    exact_window,
)
from seq_lib.sep_fabric_local_alias_seq import (
    ADDEND_MASK,
    END_MASK,
    IDX_START,
    N_REGIONS,
    OFFSET_MASK,
    PAGE,
    START_MASK,
    VALID_HI,
    remapped_addr,
)
from seq_lib.sep_inbound_filter_rule_seq import INFILT_N_ENTRIES, RESP_DECERR, RESP_OKAY
from seq_lib.sep_outbound_remap_seq import OUTFILT_N_ENTRIES

# hw/sys/sep/doc/fabric.adoc (route demux): any address at or above
# 0x1_0000_0000 goes to the outbound mux, which feeds the outbound filter.
CHIPLET_BASE = 0x1_0000_0000
PG_MASK = ADDEND_MASK  # page-number field [55:12]
SRC_ADDR = INFILT_BASE + (INFILT_N_ENTRIES - 1) * FILTER_STRIDE + FILTER_START_ADDR
SRC_PAGE = SRC_ADDR & ~(PAGE - 1)
SRC_PG = SRC_PAGE >> IDX_START
if OUTFILT_N_ENTRIES < N_REGIONS:
    raise RuntimeError(f"{OUTFILT_N_ENTRIES} outbound entries < {N_REGIONS} alias regions")
if ((SRC_ADDR + GRANULE_BYTES) & ~(PAGE - 1)) != SRC_PAGE:
    raise RuntimeError("the neighbour beat leaves the source page")
if (OUTFILT_BASE & ~(PAGE - 1)) == SRC_PAGE:
    raise RuntimeError("the outbound filter bank shares the source page")
if max(ALIAS_BASE, OUTFILT_BASE) & ~(PAGE - 1) >= SRC_PAGE:
    raise RuntimeError("a programmed bank sits at or above the source page")
# Lowest page of the programmed banks: an inverted region at the source page
# ends below it, so a wrap-around compare that admits every page below END
# cannot move a bank write and the miss shows on the source beat itself.
BANK_PG = min(ALIAS_BASE, OUTFILT_BASE) >> IDX_START
if BANK_PG < 2:
    raise RuntimeError("no page below the programmed banks for an inverted END")
_ = sym("SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0__REG_MAP_BASE_ADDR")


class SepAliasRegionDriver(SepAxiRegDriver):
    """CPU-LSU driver for one alias region: write all three registers and read back."""

    _DRIVER_TAG = "ALIASWALK"

    def __init__(self, test) -> None:
        super().__init__(test)
        self.readbacks = 0

    async def _w64(self, addr: int, val: int) -> None:
        await self._wr(addr, val & 0xFFFF_FFFF)
        await self._wr(addr + 4, (val >> 32) & 0xFFFF_FFFF)

    async def _r64(self, addr: int) -> int:
        lo = await self._rd(addr)
        hi = await self._rd(addr + 4)
        return (hi << 32) | lo

    async def program(self, region: int, start: int, end: int, offset: int, valid: bool) -> None:
        base = ALIAS_BASE + region * ALIAS_STRIDE
        attrs = (offset & OFFSET_MASK) | ((VALID_HI << 32) if valid else 0)
        want = {
            ALIAS_START: start & START_MASK,
            ALIAS_END: end & END_MASK,
            ALIAS_ATTRS: attrs,
        }
        # Disable first, so no half-written window translates a beat.
        await self._w64(base + ALIAS_ATTRS, 0)
        await self._w64(base + ALIAS_START, want[ALIAS_START])
        await self._w64(base + ALIAS_END, want[ALIAS_END])
        await self._w64(base + ALIAS_ATTRS, attrs)
        for off, val in want.items():
            got = await self._r64(base + off)
            assert got == val, (
                f"CHK-ALIAS-WALK-READBACK FAIL: alias r{region} +0x{off:x} read "
                f"0x{got:016x}, want 0x{val:016x}"
            )
            self.readbacks += 1


class _Plan:
    """Seed-derived values for one region (single source of truth)."""

    def __init__(self, rng: SepSeededRng, region: int) -> None:
        self.region = region
        self.entry = region
        while True:
            t_pg = rng.randrange(CHIPLET_BASE >> IDX_START, PG_MASK + 1)
            addend = (t_pg - SRC_PG) & PG_MASK
            t2_pg = (SRC_PG + (~addend & PG_MASK)) & PG_MASK
            if t2_pg >= (CHIPLET_BASE >> IDX_START):
                break
        self.o1 = addend << IDX_START
        self.o2 = (~addend & PG_MASK) << IDX_START
        self.t1 = remapped_addr(self.o1, SRC_ADDR)
        self.t2 = remapped_addr(self.o2, SRC_ADDR)
        # Hit bounds: start = src page < end, with END and ~END both above it.
        # Start cannot go lower: a live window also translates every CPU-LSU
        # beat to the pages below the source page, and the alias and outbound
        # filter banks this test programs sit there. The miss cells grade START
        # at S and ~S.
        self.hit_start = SRC_PAGE
        self.hit_end = rng.randrange(SRC_PG + 1, PG_MASK - SRC_PG) << IDX_START
        # Miss bounds: start S and ~S both above the source page.
        lo = SRC_PG + 1
        self.miss_start = rng.randrange(lo, PG_MASK - lo + 1) << IDX_START
        self.rng = rng

    def summary(self) -> str:
        return (
            f"r{self.region}: O1=0x{self.o1:014x} T1=0x{self.t1:014x} "
            f"O2=0x{self.o2:014x} T2=0x{self.t2:014x} hit=0x{self.hit_start:014x}.."
            f"0x{self.hit_end:014x}/~end miss=0x{self.miss_start:014x}/~"
        )


@pyuvm.test()
class sep_fabric_local_alias_offset_walk_test(sep_base_test):
    """All alias regions: full-width offsets and drawn bounds, graded on live beats."""

    required_evidence = (
        "CHK-ALIAS-WALK-READBACK",
        "CHK-ALIAS-WALK-HIT",
        "CHK-ALIAS-WALK-HIT-WR",
        "CHK-ALIAS-WALK-MISS",
        "CHK-ALIAS-WALK-VALID",
        "CHK-ALIAS-WALK-INVERTED",
        "CHK-ALIAS-CARRY",
    )

    async def _read(self, addr: int, *, deny: bool) -> tuple[int, int]:
        if deny:
            self.env.axi_monitor.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            "aliaswalk_rd", op=SepAxiOp.READ, addr=addr, length=4, size=2, expect_error=deny
        )
        await self.start_seq(seq)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF

    async def _carry_read(self, addr: int) -> tuple[int, int, int]:
        """One LSU read that may answer an error: (resp, rdata, PR-OUT AR count)."""
        mark = self.tap_out.mark()
        self.env.axi_monitor.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            "aliaswalk_obs_rd",
            op=SepAxiOp.READ,
            addr=addr,
            length=4,
            size=2,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(seq)
        if seq.resp_code != RESP_DECERR:
            self.env.axi_monitor.release_expected_decerr(1)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF, self.tap_out.count(mark, "ar")

    async def _hit(self, p: _Plan, target: int, win) -> None:
        resp, _ = await self._read(SRC_ADDR, deny=False)
        assert resp == RESP_OKAY, (
            f"CHK-ALIAS-WALK-HIT FAIL: r{p.region} read 0x{SRC_ADDR:08x} -> target "
            f"0x{target:014x}, window 0x{win[0]:014x}..0x{win[1]:014x} resp={resp}, want OKAY"
        )
        resp, _ = await self._read(SRC_ADDR + GRANULE_BYTES, deny=True)
        assert resp == RESP_DECERR, (
            f"CHK-ALIAS-WALK-HIT FAIL: r{p.region} neighbour 0x{SRC_ADDR + GRANULE_BYTES:08x} "
            f"-> 0x{target + GRANULE_BYTES:014x} resp={resp}, want DECERR"
        )

    async def _write(self, addr: int, wdata: int, *, deny: bool) -> tuple[int, list]:
        """One LSU write: (resp, PR-OUT AW addresses since the write began)."""
        mark = self.tap_out.mark()
        if deny:
            self.env.axi_monitor.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            "aliaswalk_wr",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=wdata,
            length=4,
            size=2,
            expect_error=deny,
        )
        await self.start_seq(seq)
        return seq.resp_code, self.tap_out.addrs(mark, "aw")

    async def _hit_write(self, p: _Plan, target: int, staged: int) -> None:
        # AWADDR on PR-OUT is the rewrite {offset[55:12] + addr[55:12], addr[11:0]}
        # (hw/ip/axi_alias_remap/regs/alias_remap.rdl:42), the address the outbound
        # filter checks (hw/sys/sep/doc/fabric.adoc, Address Remapping).
        want = target
        resp, addrs = await self._write(SRC_ADDR, ~staged & 0xFFFF_FFFF, deny=False)
        shown = [hex(a) if a is not None else "X" for a in addrs]
        assert resp == RESP_OKAY and addrs == [want], (
            f"CHK-ALIAS-WALK-HIT-WR FAIL: r{p.region} write 0x{SRC_ADDR:08x} resp={resp} "
            f"PR-OUT aw={shown}, want OKAY and one AW at 0x{want:014x}"
        )
        resp, addrs = await self._write(SRC_ADDR + GRANULE_BYTES, staged, deny=True)
        assert resp == RESP_DECERR and not addrs, (
            f"CHK-ALIAS-WALK-HIT-WR FAIL: r{p.region} neighbour write "
            f"0x{SRC_ADDR + GRANULE_BYTES:08x} -> 0x{target + GRANULE_BYTES:014x} resp={resp} "
            f"PR-OUT aw={len(addrs)}, want DECERR and none"
        )

    async def _untranslated(self, chk: str, p: _Plan, staged: int) -> None:
        resp, data = await self._read(SRC_ADDR, deny=False)
        assert resp == RESP_OKAY and data == staged, (
            f"{chk} FAIL: r{p.region} read 0x{SRC_ADDR:08x} resp={resp} data=0x{data:08x}, "
            f"want OKAY and the staged 0x{staged:08x} (untranslated)"
        )

    async def run_scenario(self) -> None:
        rng = SepSeededRng(self.random_seed())
        # START_ADDR low word: >= 8 so it never shares the reset END granule.
        staged = (rng.getrandbits(32) | 0x8) & 0xFFFF_FFF8
        plans = [_Plan(rng, r) for r in range(N_REGIONS)]
        self.logger.info(
            "INFO-CFG alias walk: %d regions, src=0x%08x staged=0x%08x",
            len(plans),
            SRC_ADDR,
            staged,
        )
        await self.bring_up_no_cpu()
        alias = SepAliasRegionDriver(self)
        outf = SepFilterEntryWalker(
            self, bank_base=OUTFILT_BASE, bank="OUTFILT", n_entries=OUTFILT_N_ENTRIES
        )
        await alias._wr(SRC_ADDR, staged)
        got = await alias._rd(SRC_ADDR)
        assert got == staged, f"staged 0x{SRC_ADDR:08x}=0x{got:08x} != 0x{staged:08x}"
        counts = dict.fromkeys(
            ("HIT", "HIT_WR", "MISS", "END_MISS", "VALID", "INV_LOW", "INV_HIGH"), 0
        )
        self.tap_out = SepFabricTap("PR-OUT").start()

        for p in plans:
            r, e = p.region, p.entry
            for target, offset, end in (
                (p.t1, p.o1, p.hit_end),
                (p.t2, p.o2, ~p.hit_end & ADDR_MASK),
            ):
                win = exact_window(target)
                await outf.program_window(e, *win)
                await outf.check_window(e, "alias-exact")
                await outf.set_enabled(e, True, ns=outbound_ns("smu", target))
                await alias.program(r, p.hit_start, end, offset, True)
                await self._hit(p, target, win)
                counts["HIT"] += 1
                await self._hit_write(p, target, staged)
                counts["HIT_WR"] += 1

            await alias.program(r, p.hit_start, ~p.hit_end & ADDR_MASK, p.o2, False)
            await self._untranslated("CHK-ALIAS-WALK-VALID", p, staged)
            counts["VALID"] += 1

            # END miss: START == END == source page and valid is set; the source
            # address is at END (non-inclusive), so only the END compare keeps
            # the beat local. A translated beat lands at T2, which the outbound entry still
            # admits, and returns the responder's data, not the staged word.
            await alias.program(r, p.hit_start, SRC_PAGE, p.o2, True)
            await self._untranslated("CHK-ALIAS-WALK-MISS", p, staged)
            counts["END_MISS"] += 1

            for s in (p.miss_start, ~p.miss_start & START_MASK):
                assert (s >> IDX_START) > SRC_PG
                end = p.rng.randrange(s >> IDX_START, PG_MASK + 1) << IDX_START
                await alias.program(r, s, end, p.o2, True)
                await self._untranslated("CHK-ALIAS-WALK-MISS", p, staged)
                counts["MISS"] += 1

            # Inverted: END below START, valid set. The outbound entry still
            # admits T2, so a beat translated by ~O returns the responder's data.
            inv_end = p.rng.randrange(1, BANK_PG) << IDX_START
            inv_hi_start_pg = p.rng.randrange(SRC_PG + 2, PG_MASK + 1)
            inv_hi_end = p.rng.randrange(SRC_PG + 1, inv_hi_start_pg) << IDX_START
            for key, s, end in (
                ("INV_LOW", p.hit_start, inv_end),
                ("INV_HIGH", inv_hi_start_pg << IDX_START, inv_hi_end),
            ):
                assert end < s
                self.logger.info(
                    "INFO-ALIAS-INVERTED r%d form=%s start=0x%014x end=0x%014x src=0x%08x",
                    r,
                    key,
                    s,
                    end,
                    SRC_ADDR,
                )
                await alias.program(r, s, end, p.o2, True)
                await self._untranslated("CHK-ALIAS-WALK-INVERTED", p, staged)
                counts[key] += 1

            await alias.program(r, 0, ALIAS_END_RESET, 0, False)
            await outf.restore(e)
            self.logger.info("INFO-PLAN alias %s", p.summary())

        # Hit whose target page sits below the source page: the page sum
        # carries out of bit 55 and is discarded. The target page is the cold
        # scratch page and the low 12 bits keep the source offset, so the
        # target is an unbacked word of the Reserved row above the scratch banks.
        p = plans[0]
        tgt_pg = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR") >> IDX_START
        carry_off = ((tgt_pg - SRC_PG) & PG_MASK) << IDX_START
        tgt = remapped_addr(carry_off, SRC_ADDR)
        exp = expected_unbacked(tgt, "r")
        if exp.row != "Reserved":
            raise RuntimeError(f"carry target 0x{tgt:x} is in row {exp.row}, not Reserved")
        await alias.program(p.region, p.hit_start, p.hit_end, carry_off, True)
        tap_alias = SepFabricTap("PR-ALIAS-OUT").start()
        amark = tap_alias.mark()
        resp, data, n_out = await self._carry_read(SRC_ADDR)
        alias_ar = tap_alias.addrs(amark, "ar")
        await tap_alias.stop()
        shown = [hex(a) if a is not None else "X" for a in alias_ar]
        line = (
            f"region={p.region} offset=0x{carry_off:014x} src=0x{SRC_ADDR:08x} "
            f"target=0x{tgt:014x} row={exp.row} alias_out_ar={shown} resp={resp} "
            f"rdata=0x{data:08x} pr_out_ar={n_out} "
            f"expect=[0x{tgt:x}]/{exp.resp}/0x{exp.rdata:08x}/pr_out_ar=0"
        )
        assert (alias_ar, resp, data, n_out) == ([tgt], exp.resp, exp.rdata, 0), (
            f"CHK-ALIAS-CARRY FAIL: {line}"
        )
        self.logger.info("CHK-ALIAS-CARRY PASS: %s", line)
        await alias.program(p.region, 0, ALIAS_END_RESET, 0, False)
        await self.tap_out.stop()

        n = len(plans)
        self.logger.info(
            "CHK-ALIAS-WALK-READBACK PASS: %d alias register readbacks over %d regions and "
            "%d outbound-filter readbacks match",
            alias.readbacks,
            n,
            outf.readbacks,
        )
        self.logger.info(
            "CHK-ALIAS-WALK-HIT PASS: %d translated beats landed in the one granule at T "
            "(OKAY) and missed it one granule up (DECERR)",
            counts["HIT"],
        )
        self.logger.info(
            "CHK-ALIAS-WALK-HIT-WR PASS: %d writes in live regions answered OKAY with one "
            "PR-OUT AW at T and kept the staged word (0x%08x); the writes one granule up "
            "answered DECERR with no PR-OUT AW",
            counts["HIT_WR"],
            staged,
        )
        self.logger.info(
            "CHK-ALIAS-WALK-MISS PASS: %d regions above the source page and %d regions "
            "ending at the source page (END=0x%014x) left the beat untranslated "
            "(staged 0x%08x)",
            counts["MISS"],
            counts["END_MISS"],
            SRC_PAGE,
            staged,
        )
        self.logger.info(
            "CHK-ALIAS-WALK-VALID PASS: %d regions with valid clear left the beat untranslated",
            counts["VALID"],
        )
        if counts["INV_LOW"] == 0 or counts["INV_HIGH"] == 0:
            msg = (
                f"CHK-ALIAS-WALK-INVERTED FAIL: inv_low={counts['INV_LOW']} "
                f"inv_high={counts['INV_HIGH']}, want both > 0"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CHK-ALIAS-WALK-INVERTED PASS: inv_low=%d inv_high=%d valid regions with END below "
            "START left the beat untranslated (staged 0x%08x)",
            counts["INV_LOW"],
            counts["INV_HIGH"],
            staged,
        )
