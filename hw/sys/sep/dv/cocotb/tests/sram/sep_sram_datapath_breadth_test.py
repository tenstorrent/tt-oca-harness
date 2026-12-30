# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every SRAM byte lane, data pattern, boundary word and address bit reads back exactly.

Exercises the external scratch SRAM (0x1000_0000, 256 KiB) over the CPU-LSU AXI splice
(no_cpu) beyond the smoke (a single 64-bit R/W + one 32-bit partial).

The testlist entry passes ``+sep_sram_hex=sep_sram_preload.hex``: the bench loads that
committed image into the SRAM macro on the falling ``clk_i`` edge after the SRAM reset
zeroing ends (``tb/tb_top.sv``, ``backdoor_sram_image_load``).
Word w of the image is ``preload_word(w)``: an address tag (0x5A, w, ~w) when w % 4 is 0,
a walking one and a walking zero at bit (w >> 2) % 64 when w % 4 is 1 and 2, and a
checkerboard (0xAAAA or 0x5555 by bit 2 of w) when w % 4 is 3. The leaf reads every word
before it writes any word.

`[RANDCFG]` -- ``SepSramBreadthCfg`` is the single source of truth for both the
DUT programming and the golden expectations. Required coverage is walked
deterministically so one seed never skips a cell; only legal knobs are
seed-randomized:
  * deterministic required cells: all 36 contiguous WSTRB masks (all 8 one-hot
    lanes + every contiguous multi-byte run); the required data patterns
    (0xAAAA/0x5555, walking one, walking zero, one fixed mixed word); the
    base + top-valid boundary words; a sequential window of >= 4 words.
  * randomized legal knobs: WSTRB mask order, the SRAM region offsets, the
    init/new/pattern data values, the sequential-window length, plus a few extra
    random data patterns -- all masked so they read back exactly.

This leaf drives single-beat accesses only. INCR bursts are
sep_sram_inbound_burst_attr_test, and refused FIXED/WRAP bursts are
sep_sram_burst_type_test. WSTRB=0x00 and non-contiguous WSTRB masks (e.g. 0x05)
are not walked here: cocotbext-axi derives the strobe from addr+length
(contiguous only), and this master has no explicit-strobe write. CHK-SRAM-STRB
in sep_sram_axi_shape_matrix_test grades them, 0x00 included, on the inbound
master.

Checks (each logs a positive PASS line; CHK-SRAM-MACRO-MAP grades the SRAM macro
request tap, the others value-compare an exact read-back against the cfg golden):
  CHK-SRAM-PRELOAD-RD: the staged image equals ``preload_word`` for every word; then
                 each of the SRAM words (the generated SRAM size over the word size)
                 is read once, before any write, with one 8-byte single-beat read on
                 the CPU-LSU master (up to seven outstanding, ARID 1 to 7). Every
                 read answers OKAY with 8 bytes equal to ``preload_word`` of its
                 word. Control CTRL-SRAM-PRELOAD: the read of word 0 returns
                 ``preload_word(0)``, which differs from the zero default fill of the
                 bench, so the image landed.
  CHK-WSTRB    : every contiguous WSTRB mask changes only its byte lanes; all
                 neighbor lanes preserved (independent ``apply_wstrb`` golden).
  CHK-PATTERN  : each cfg data pattern reads back exactly: 0xAAAA/0x5555, a
                 walking one and a walking zero over all 64 bit positions, and
                 seed-random extras.
  CHK-BOUNDARY : the base word and the top valid word R/W read back exactly.
  CHK-SEQ      : a run of consecutive single-beat 64-bit words, per-word integrity.
  CHK-NONVAC   : two addresses hold complementary written values, so a
                 stuck read path fails.
  CHK-ADDR-LINES: the base word, a word at every power-of-two offset up to
                 half the generated SRAM size, and the top word each hold their
                 own value after all are written, so every SRAM address bit
                 selects distinct storage; the offsets at or above 0x1_0000
                 are the upper 192 KiB of the 256 KiB SRAM.
  CHK-SRAM-MACRO-MAP: every single-beat SRAM access after the preload read makes the SRAM macro
                 requests of its kind (PR-SRAM-MACRO tap, sampled after ReadOnly),
                 all at ``addr`` = the AXI byte offset from the SRAM base divided by
                 the word size and truncated to the word count: a read makes one
                 request with ``we`` 0; a write whose strobe covers all 8 bytes makes
                 one request with ``we`` 1 and the whole ``wmask`` set; a write with
                 a narrower strobe is a read-modify-write and makes a ``we`` 0 request
                 followed by a ``we`` 1 request with the whole ``wmask`` set
                 (``hw/ip/memory_interface/README.adoc``, ECC). The leaf grades the
                 requests as soon as the access completes, before the read-back
                 checks of that access, and requires at least one graded
                 read-modify-write.

Run mode: no_cpu with +skip_fuse_sense (SRAM reached via the xbar sram port; no OTP read).

The graded window (owner code of this test) is open around the checks. After
CHK-PATTERN passes, the leaf writes each pattern class it graded (0xAAAA, 0x5555,
walking one, walking zero, the fixed word, seed random) to the pass label of
``sep_sram_access_cg.cp_pattern_class``; after CHK-ADDR-LINES passes, each
address-line class (base word, offset 2^k, top word) to the pass label of
``cp_addr_line_class`` (``set_sram_access_pass``).
"""

from __future__ import annotations

from collections import deque

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge, with_timeout
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_sram_access_pass
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_sram_breadth_seq import (
    SEP_SRAM_BASE,
    SEP_SRAM_SIZE,
    WALKING_ONE_PATTERNS,
    WALKING_ZERO_PATTERNS,
    SepSramBreadth,
    SepSramBreadthCfg,
)

TEST = "sep_sram_datapath_breadth_test"

# Pass-label cells of sep_sram_access_cg.cp_pattern_class: the fixed patterns by
# value, then the walks; any other graded word is seed random.
PATTERN_CELL = {
    0xAAAA_AAAA_AAAA_AAAA: 0,
    0x5555_5555_5555_5555: 1,
    **dict.fromkeys(WALKING_ONE_PATTERNS, 2),
    **dict.fromkeys(WALKING_ZERO_PATTERNS, 3),
    0xDEAD_BEEF_CAFE_BABE: 4,
}
PATTERN_RANDOM_CELL = 5
# Pass-label cells of cp_addr_line_class: base word 0, offset 2^k cell k, top word 18.
ADDR_LINE_BASE_CELL = 0
ADDR_LINE_TOP_CELL = 18

# SRAM macro geometry from the generated memory map: one macro word per SRAM
# memory word, and one macro address per word of the aperture.
SRAM_WORD_BYTES = sym("SEP_SRAM_MEM_WORD_REG_WIDTH") // 8
SRAM_WORDS = SEP_SRAM_SIZE // SRAM_WORD_BYTES

MASK64 = (1 << 64) - 1
# Preload read: s_axi carries a 3-bit ID; IDs 1 to 7 give seven reads in flight.
PRELOAD_IDS = range(1, 8)
# Environment choice (logged): completion bound of one preload read.
PRELOAD_ACCESS_NS = 50_000


def preload_word(w: int) -> int:
    """Word ``w`` of the committed preload image ``sep_sram_preload.hex``."""
    c, k = w & 3, (w >> 2) & 63
    if c == 0:
        return (0x5A << 56) | (w << 32) | (~w & 0xFFFF_FFFF)
    if c == 1:
        return 1 << k
    if c == 2:
        return MASK64 ^ (1 << k)
    return 0x5555_5555_5555_5555 if (w >> 2) & 1 else 0xAAAA_AAAA_AAAA_AAAA


def macro_word(addr: int) -> int:
    """Golden macro ``addr``: the byte offset from the SRAM base over the word size,
    truncated to the word count."""
    return ((addr - SEP_SRAM_BASE) // SRAM_WORD_BYTES) % SRAM_WORDS


# Every macro write sets the whole ``wmask``; the tap carries its 64 data bits.
FULL_STRB = (1 << SRAM_WORD_BYTES) - 1
FULL_WMASK = MASK64


class SepSramMacroMapped(SepSramBreadth):
    """SepSramBreadth that grades the SRAM macro requests of every access.

    Each access must make the golden request sequence on the PR-SRAM-MACRO tap:
    a read one ``we`` 0 request, a full-strobe write one ``we`` 1 request, and a
    partial-strobe write a ``we`` 0 request then a ``we`` 1 request; every
    ``we`` 1 request has the whole ``wmask``. A mismatch raises
    CHK-SRAM-MACRO-MAP FAIL as soon as the access completes.
    """

    def __init__(self, test, cfg: SepSramBreadthCfg, tap: SepFabricTap) -> None:
        super().__init__(test, cfg)
        self.tap = tap
        self.writes = 0
        self.reads = 0
        self.words: set[int] = set()
        self.rmw_writes = 0
        self.rmw_strbs: set[int] = set()

    async def _graded(self, what: str, access, wes: tuple[int, ...], word: int):
        mark = self.tap.mark()
        result = await access
        # The requests precede the AXI response; one more edge lets the tap
        # sample the edge on which the response completed.
        await RisingEdge(cocotb.top.clk_i)
        reqs = self.tap.since(mark, "req")
        want = ", ".join(
            f"we={we} addr=0x{word:x}" + (f" wmask=0x{FULL_WMASK:016x}" if we else "") for we in wes
        )
        got = ", ".join(b.fmt() for b in reqs) or "none"
        ok = len(reqs) == len(wes) and all(
            b.we == we and b.addr == word and (not we or b.wmask == FULL_WMASK)
            for b, we in zip(reqs, wes)
        )
        if not ok:
            raise AssertionError(
                f"CHK-SRAM-MACRO-MAP FAIL: {what} made {len(reqs)} macro requests "
                f"({got}); want {want}"
            )
        self.words.add(word)
        return result

    async def write(self, addr: int, data: int, length: int = 8) -> None:
        lane = (addr - SEP_SRAM_BASE) % SRAM_WORD_BYTES
        assert lane + length <= SRAM_WORD_BYTES, (
            f"CHK-SRAM-MACRO-MAP FAIL: write @0x{addr:08x} len{length} is not one beat"
        )
        strb = ((1 << length) - 1) << lane
        rmw = strb != FULL_STRB
        await self._graded(
            f"write @0x{addr:08x} len{length} strb=0x{strb:02x}",
            super().write(addr, data, length),
            (0, 1) if rmw else (1,),
            macro_word(addr),
        )
        self.writes += 1
        if rmw:
            self.rmw_writes += 1
            self.rmw_strbs.add(strb)

    async def read(self, addr: int, length: int = 8) -> int:
        result = await self._graded(
            f"read @0x{addr:08x} len{length}", super().read(addr, length), (0,), macro_word(addr)
        )
        self.reads += 1
        return result


@pyuvm.test()
class sep_sram_datapath_breadth_test(sep_base_test):
    """Each RANDCFG cell (strobe, pattern, boundary, sequence, address line) reads back exactly."""

    async def run_scenario(self) -> None:
        self.scfg = SepSramBreadthCfg(self.random_seed())
        self.logger.info("SRAM-breadth config: %s", self.scfg.summary())
        await self.bring_up_no_cpu()
        await self._chk_preload()
        self.macro_tap = SepFabricTap("PR-SRAM-MACRO").start()
        self.sram = SepSramMacroMapped(self, self.scfg, self.macro_tap)
        open_graded_window(TEST, self.logger)
        await self._chk_wstrb()
        await self._chk_pattern()
        await self._chk_boundary()
        await self._chk_seq()
        await self._chk_nonvac()
        await self._chk_addr_lines()
        await self._chk_sram_macro_map()
        close_graded_window(self.logger)
        self.logger.info(
            "SRAM datapath breadth PASS: SRAM datapath breadth verified "
            "(preload / wstrb / pattern / boundary / seq / nonvac / addr lines)"
        )

    def _check_preload_image(self) -> None:
        """The staged image file equals ``preload_word`` for every SRAM word."""
        path = cocotb.plusargs.get("sep_sram_hex")
        if not path:
            raise AssertionError("CHK-SRAM-PRELOAD-RD FAIL: no +sep_sram_hex plusarg")
        with open(path) as fh:
            words = [int(t, 16) for t in (ln.strip() for ln in fh) if t and not t.startswith("//")]
        bad = [w for w, v in enumerate(words) if v != preload_word(w)]
        if len(words) != SRAM_WORDS or bad:
            raise AssertionError(
                f"CHK-SRAM-PRELOAD-RD FAIL: image {path} holds {len(words)} words "
                f"(want {SRAM_WORDS}); {len(bad)} differ from preload_word, first "
                + ", ".join(f"w{w}=0x{words[w]:016x}" for w in bad[:4])
            )

    async def _chk_preload(self) -> None:
        """Read every SRAM word once, before any write, and compare with the image."""
        self._check_preload_image()
        self.suppress_host_axi_transaction_info()
        axi = self.env.axi_agent.driver.axi
        n_ids = len(PRELOAD_IDS)
        inflight: deque = deque()
        bad: list[str] = []
        first = None

        async def retire() -> None:
            nonlocal first
            w, ev = inflight.popleft()
            addr = SEP_SRAM_BASE + w * SRAM_WORD_BYTES
            try:
                await with_timeout(ev.wait(), PRELOAD_ACCESS_NS, "ns")
            except Exception as exc:
                raise AssertionError(
                    f"CHK-SRAM-PRELOAD-RD FAIL: read @0x{addr:08x} did not complete "
                    f"within {PRELOAD_ACCESS_NS} ns"
                ) from exc
            raw = ev.data
            rd = bytes(getattr(raw, "data", b"") or b"")
            code = worst_resp(getattr(raw, "resp", None))
            got = int.from_bytes(rd, "little") if len(rd) == SRAM_WORD_BYTES else None
            exp = preload_word(w)
            if w == 0:
                first = got
                if got != exp:
                    raise AssertionError(
                        f"CTRL-SRAM-PRELOAD FAIL: word 0 @0x{addr:08x} read "
                        f"{'none' if got is None else f'0x{got:016x}'} resp={code}, "
                        f"want image word 0x{exp:016x} (default fill 0x0)"
                    )
                self.logger.info(
                    "CTRL-SRAM-PRELOAD PASS: word 0 @0x%08x read 0x%016x = image word, "
                    "default fill 0x0, so the image landed",
                    addr,
                    got,
                )
            if code != 0 or got != exp:
                bad.append(
                    f"@0x{addr:08x} resp={code} read="
                    f"{'none' if got is None else f'0x{got:016x}'} want 0x{exp:016x}"
                )

        for w in range(SRAM_WORDS):
            if len(inflight) == n_ids:
                await retire()
            addr = SEP_SRAM_BASE + w * SRAM_WORD_BYTES
            ev = axi.init_read(address=addr, length=SRAM_WORD_BYTES, arid=PRELOAD_IDS[w % n_ids])
            inflight.append((w, ev))
        while inflight:
            await retire()
        if bad:
            raise AssertionError(
                f"CHK-SRAM-PRELOAD-RD FAIL: {len(bad)} of {SRAM_WORDS} words: " + "; ".join(bad[:8])
            )
        self.logger.info(
            "CHK-SRAM-PRELOAD-RD PASS: words=%d reads=%d mismatches=0 resp=OKAY "
            "outstanding<=%d ids=%d..%d first=0x%016x before any write "
            "(image = preload_word, access bound %d ns)",
            SRAM_WORDS,
            SRAM_WORDS,
            n_ids,
            PRELOAD_IDS[0],
            PRELOAD_IDS[-1],
            first,
            PRELOAD_ACCESS_NS,
        )

    async def _sram_pass(self, point: int, cells) -> None:
        """Write each cell to the pass label, hold it two clocks, then write 0."""
        clk = cocotb.top.clk_i
        for cell in sorted(set(cells)):
            await RisingEdge(clk)
            set_sram_access_pass(point, cell, self.logger)
            await ClockCycles(clk, 2)
            set_sram_access_pass(0, log=self.logger)

    async def _chk_sram_macro_map(self) -> None:
        sram = self.sram
        await self.macro_tap.stop()
        if sram.writes == 0 or sram.reads == 0 or sram.rmw_writes == 0:
            raise AssertionError(
                f"CHK-SRAM-MACRO-MAP FAIL: graded writes={sram.writes} reads={sram.reads} "
                f"rmw_writes={sram.rmw_writes}; each must be non-zero"
            )
        self.logger.info(
            "CHK-SRAM-MACRO-MAP PASS: macro_reqs=%d writes=%d reads=%d distinct_words=%d "
            "rmw_writes=%d rmw_strbs=%d (addr = byte offset / %d; read: we=0; full-strobe "
            "write: we=1; partial-strobe write: we=0 then we=1; every write wmask full)",
            sram.writes + sram.rmw_writes + sram.reads,
            sram.writes,
            sram.reads,
            len(sram.words),
            sram.rmw_writes,
            len(sram.rmw_strbs),
            SRAM_WORD_BYTES,
        )

    async def _chk_wstrb(self) -> None:
        cfg = self.scfg
        addr = cfg.base_addr + cfg.wstrb_offset
        for idx, (offset, length) in enumerate(cfg.wstrb_specs):
            mask = ((1 << length) - 1) << offset
            # A length-L write carries exactly L bytes (mask the seed data to L bytes
            # so wdata.to_bytes(L) does not overflow); the same value feeds the golden.
            wr_data = cfg.wstrb_newdata[idx] & ((1 << (8 * length)) - 1)
            # Re-init the whole word, then a single WSTRB-masked write of its bytes.
            await self.sram.write(addr, cfg.wstrb_init, length=8)
            await self.sram.write(addr + offset, wr_data, length=length)
            rb = await self.sram.read(addr, length=8)
            exp = SepSramBreadth.apply_wstrb(cfg.wstrb_init, wr_data, offset, length)
            assert rb == exp, (
                f"CHK-WSTRB mask 0x{mask:02x} (off {offset} len {length}): "
                f"0x{rb:016x} != 0x{exp:016x} (only those lanes should change)"
            )
        self.logger.info(
            "CHK-WSTRB PASS: all %d contiguous WSTRB masks change only their byte "
            "lanes (neighbors preserved, apply_wstrb golden) @0x%08x",
            len(cfg.wstrb_specs),
            addr,
        )

    async def _chk_pattern(self) -> None:
        cfg = self.scfg
        addr = cfg.base_addr + cfg.pattern_offset
        walked = set(WALKING_ONE_PATTERNS) | set(WALKING_ZERO_PATTERNS)
        missing = walked - set(cfg.pattern_values)
        assert not missing, (
            f"CHK-PATTERN FAIL: {len(missing)} walking-one/zero words are not in the pattern set"
        )
        for p in cfg.pattern_values:
            await self.sram.write(addr, p, length=8)
            rb = await self.sram.read(addr, length=8)
            assert rb == p, f"CHK-PATTERN 0x{p:016x} readback 0x{rb:016x}"
        self.logger.info(
            "CHK-PATTERN PASS: %d 64-bit data patterns read back exactly @0x%08x, "
            "including a walking one (%d positions) and a walking zero (%d positions)",
            len(cfg.pattern_values),
            addr,
            len(WALKING_ONE_PATTERNS),
            len(WALKING_ZERO_PATTERNS),
        )
        await self._sram_pass(
            3, (PATTERN_CELL.get(p, PATTERN_RANDOM_CELL) for p in cfg.pattern_values)
        )

    async def _chk_boundary(self) -> None:
        base, top = self.scfg.boundary_addrs
        bval = 0x0BAD_C0DE_F00D_1234
        tval = 0xCAFE_F00D_1234_5678
        await self.sram.write(base, bval, length=8)
        await self.sram.write(top, tval, length=8)
        rb_b = await self.sram.read(base, length=8)
        rb_t = await self.sram.read(top, length=8)
        assert rb_b == bval, f"CHK-BOUNDARY base 0x{rb_b:016x} != 0x{bval:016x}"
        assert rb_t == tval, f"CHK-BOUNDARY top@0x{top:08x} 0x{rb_t:016x} != 0x{tval:016x}"
        self.logger.info(
            "CHK-BOUNDARY PASS: base 0x%08x and top valid word 0x%08x R/W exact", base, top
        )

    async def _chk_seq(self) -> None:
        cfg = self.scfg
        addr0 = cfg.base_addr + cfg.seq_offset
        words = [
            (cfg.seq_seed + (i << 4) + i) & 0xFFFF_FFFF_FFFF_FFFF for i in range(cfg.seq_words)
        ]
        for i, w in enumerate(words):
            await self.sram.write(addr0 + 8 * i, w, length=8)
        for i, w in enumerate(words):
            rb = await self.sram.read(addr0 + 8 * i, length=8)
            assert rb == w, f"CHK-SEQ word {i} @0x{addr0 + 8 * i:08x} 0x{rb:016x} != 0x{w:016x}"
        self.logger.info(
            "CHK-SEQ PASS: %d consecutive single-beat 64-bit words write->read match @0x%08x",
            cfg.seq_words,
            addr0,
        )

    async def _chk_nonvac(self) -> None:
        cfg = self.scfg
        wr_addr = cfg.base_addr + cfg.nonvac_wr_offset
        rd_addr = cfg.base_addr + cfg.nonvac_rd_offset
        # Both addresses are written, with complementary patterns, and both are read
        # back and value-checked. Comparing a written address against an unwritten one
        # would not catch the stuck read path this names: the unwritten word holds its
        # power-up content, which can differ from the written pattern while the
        # datapath returns a constant. Two written values that must differ from each
        # other cannot be satisfied by a constant.
        other_pattern = (~cfg.nonvac_pattern) & ((1 << 64) - 1)
        await self.sram.write(wr_addr, cfg.nonvac_pattern, length=8)
        await self.sram.write(rd_addr, other_pattern, length=8)
        got_wr = await self.sram.read(wr_addr, length=8)
        got_rd = await self.sram.read(rd_addr, length=8)
        assert got_wr == cfg.nonvac_pattern, (
            f"CHK-NONVAC @0x{wr_addr:08x} read 0x{got_wr:016x} != written "
            f"0x{cfg.nonvac_pattern:016x}"
        )
        assert got_rd == other_pattern, (
            f"CHK-NONVAC @0x{rd_addr:08x} read 0x{got_rd:016x} != written "
            f"0x{other_pattern:016x} -- a stuck read path returns the same value for "
            f"both addresses"
        )
        self.logger.info(
            "CHK-NONVAC PASS: two addresses hold complementary values "
            "(0x%016x / 0x%016x), so the read path is not a stuck constant",
            got_wr,
            got_rd,
        )

    async def _chk_addr_lines(self) -> None:
        cfg = self.scfg
        pairs = list(zip(cfg.addr_line_offsets, cfg.addr_line_values))
        for off, val in pairs:
            await self.sram.write(cfg.base_addr + off, val, length=8)
        bad = []
        for off, val in pairs:
            got = await self.sram.read(cfg.base_addr + off, length=8)
            if got != val:
                bad.append(f"+0x{off:05x} read 0x{got:016x} want 0x{val:016x}")
        assert not bad, "CHK-ADDR-LINES FAIL: " + "; ".join(bad)
        upper = [off for off in cfg.addr_line_offsets if off >= 0x1_0000]
        assert upper, "CHK-ADDR-LINES FAIL: no offset reached the upper 192 KiB"
        self.logger.info(
            "CHK-ADDR-LINES PASS: %d words at +0 / power-of-two offsets / top of "
            "the 0x%x-byte SRAM hold distinct values; upper-SRAM offsets %s",
            len(pairs),
            cfg.size,
            ", ".join(f"+0x{off:05x}" for off in upper),
        )
        top = cfg.size - SRAM_WORD_BYTES
        cells = {0: ADDR_LINE_BASE_CELL, top: ADDR_LINE_TOP_CELL}
        await self._sram_pass(
            4, (cells.get(off, off.bit_length() - 1) for off in cfg.addr_line_offsets)
        )
