# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Local-master alias remap: region boundary classes, AxCACHE override, valid gate.

RANDCFG. The seed draws one alias region ``k``, a start page ``S``, a page
count (2 to 5) and so the non-inclusive end ``E``, an offset ``O`` (bits
55:12, bit 32 set, no carry out of bit 55), a ``cacheable`` value ``c`` and an
incoming AxCACHE ``a`` (AXI4 encodings 0x0, 0x2, 0x3, 0xF, ``a`` != ``c``). The
region lies in the SMU window above 0x8000_1000, so a miss reaches the outbound
filter at its own address, and a hit, which the offset moves to an address at
or above 0x1_0000_0000, reaches it at the translated address.

Model (``hw/ip/axi_alias_remap/regs/gen/adoc/alias_remap.adoc``,
``region_start``, ``region_end``, ``region_attrs``; ``hw/sys/sep/doc/fabric.adoc``,
"Address Remapping"):

* hit when the region is valid and ``S <= src < E`` (``end_addr`` non-inclusive);
* a hit adds the offset to address bits [55:12]:
  ``((src >> 12) + (O >> 12)) << 12 | src[11:0]``, and replaces all four AxCACHE
  bits with ``cacheable``;
* a miss keeps the address and AxCACHE.

Address anchor: the outbound filter (``hw/ip/axi_filter/doc/index.adoc``,
"Address Range Granule", "Blocked Transactions"). One outbound entry over the
8-byte granule of one address admits a request at that address (the outbound
responder answers OKAY) and refuses every other address with DECERR. Each
class probe runs twice: with the entry over the translated granule and with
the entry over the source granule. A hit is admitted only by the first and a
miss only by the second.

AxCACHE anchor: PR-ALIAS, the input and output requests of the alias remap
(observation tap). The output AxCACHE equals ``c`` on a hit and equals the
input AxCACHE of the same request on a miss. X or Z fails (VCS).

Checkers:
  CHK-ALIAS-CLASS  per class, direction and run (valid 1 and valid 0): the
                   admitted address of the pair of probes is the model address.
  CHK-ALIAS-CACHE  per probe: the AxCACHE at the alias remap output.
  CTRL-ALIAS-CACHE-IN per probe: the AxCACHE at the alias remap input equals
                   the issued AxCACHE, so each override cell runs on a drawn
                   input that differs from ``c`` and each miss cell on its
                   issued input (stimulus control; no spec states the
                   LSU-to-remap pass-through).
  CHK-ALIAS-OVERLAP with a second valid region over the same pages, whose
                   offset differs in bit 33 and whose index the seed draws
                   above or below ``k``, a read of the middle page leaves the
                   remap at the address of the lower-numbered region:
                   ``hw/ip/axi_alias_remap/regs/alias_remap.rdl:42`` "When more
                   than one valid region contains the address, the
                   lowest-numbered region applies."
  CTRL-ALIAS-RAND   stimulus completeness: at least one hit, one miss and one
                   AxCACHE override ran (no DUT claim).

Two entries run this module. ``sep_fabric_alias_remap_attr_rand_test`` runs
every leg except the local alias base leg and grades the checkers above. The
``_local_base`` entry (``+sep_alias_leg=local_base``) runs only the local alias
base leg after bring-up and grades CHK-ALIAS-LOCAL-BASE.

CHK-ALIAS-LOCAL-BASE (``hw/sys/sep/doc/cpu.adoc``, "Firmware can move the
alias window"; ``hw/sys/sep/doc/fabric.adoc``, the secure DMA master passes a
local alias remap that rewrites the window at ``SEP_LOCAL_BASE_ADDR`` to
``0x1000_0000``; ``sep_cpu_ctrl.rdl`` SEP_LOCAL_BASE_ADDR, legal values
0xD000_0000 to 0xFFFF_FFFF, a multiple of 4 KiB with bits [11:0] read as zero
and ignoring writes): ``SEP_LOCAL_BASE_ADDR`` takes two seeded legal bases that
are not 16 MiB aligned. Bits [31:24] are drawn from 0xD0 to 0xFE, bits [23:0]
of the first written base are a seeded value r and of the second r XOR
0xFF_FFFF, so every bit of [23:12] moves both ways across the two bases and the
restore. The held base is the written base with bits [11:0] cleared. For each
base the LSU reads the register back on its field bits, stages 16 seeded SRAM bytes,
and fills an 8-byte SRAM destination with the complement of the expected
bytes. A secure DMA copy of 8 one-byte beats (TRANSFER_WIDTH 1 byte, one GO)
from ``held + o + s`` (``o`` a seeded 8-byte-aligned SRAM offset, ``s`` a seeded
byte skew) to the plain destination reaches DONE with ERROR 0, and the LSU
read of the destination equals staged bytes ``s`` to ``s + 7``: the remap sent
the source to SEP-local ``0x1000_0000 + o + s``. DONE is then W1C-cleared and
reads 0. The register is restored to its RDL reset at the end. The LSU
splice of this run mode joins after the CPU alias remaps, so the DMA master is
the master whose remap is graded. Bits [31:30] are 1 in every legal base, so
they do not move. Every graded access and every write whose effect is graded
carries the VeeR LSU attributes (AxPROT 0b001, SEP source ID, AxREGION address
bits [31:28], AxCACHE 0xF on a 64-bit access and 0 on a 32-bit one, per
``hw/sys/sep/doc/cpu.adoc``; WUSER = SEP source ID on a write is bench shaping
with no specification source): the SRAM staging and destination accesses, the
SEP_LOCAL_BASE_ADDR writes and read-backs (one 64-bit access each, as the RDL
``accesswidth`` is 64, with the 64-bit attributes), the STATUS read after DONE
and the STATUS W1C write and read. The secure DMA register
programming and the bounded DONE poll are set-up traffic and use the bench
default attributes.

INFO-ALIAS-OUT-CACHE (``chk=CHK-ALIAS-CACHE``): per OKAY probe, the address and
AxCACHE at the alias remap output, which CHK-ALIAS-CACHE grades, and at PR-OUT,
which is not graded: ``hw/sys/sep/doc/fabric.adoc`` (Transaction Routing) states
that the SMU-aperture path sets the source ID and NS and names no AxCACHE
carriage on that path.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_common import (
    FILTER_ADDR_MASK,
    RESP_DECERR,
    RESP_OKAY,
    SEP_SOURCE_ID,
    granule8,
    lsu_attrs,
    outbound_ns,
)
from env.sep_fabric_common import resp_name as _rname
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_field_compare import field_compare
from env.sep_filter_model import FilterEntry
from env.sep_lcc_golden import LCC_FEAT_CTRL
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import (
    SEP_CPU_CTRL,
    SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0,
    sep_reg,
    sym,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_dma_ops import (
    ST_DONE,
    STATUS,
    DmaStatus,
    SepDmaOps,
    dma_asid_codes,
    dma_width_codes,
)
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_ATTRS,
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_START,
    ALIAS_STRIDE,
    OUTFILT_ENTRIES,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank

# The 56-bit filter address field (START_ADDR / END_ADDR).
ADDR_MASK: int = FILTER_ADDR_MASK
TEST = "sep_fabric_alias_remap_attr_rand_test"

_META = SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0
# One region per SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP instance of the generated map.
N_REGIONS = sum(
    1
    for k in range(64)
    if hasattr(
        sep_reg, f"SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_{k}__REG_MAP_BASE_ADDR"
    )
)
PAGE = 0x1000
START_FIELD = _META.field_mask("REGION_REGION_START", "start_addr")
END_FIELD = _META.field_mask("REGION_REGION_END", "end_addr")
OFFSET_FIELD = _META.field_mask("REGION_REGION_ATTRS", "offset")
CACHE_FIELD = _META.field_mask("REGION_REGION_ATTRS", "cacheable")
CACHE_LSB = _META.field_lsb("REGION_REGION_ATTRS", "cacheable")
VALID_FIELD = _META.field_mask("REGION_REGION_ATTRS", "valid")
ATTRS_FIELDS = OFFSET_FIELD | CACHE_FIELD | VALID_FIELD

# The SMU window at its reset aperture (sep_cpu_ctrl.adoc, SMU_GLOBAL_BASE_ADDR
# and SMU_REGION_SIZE). The test never writes the aperture registers.
SMU_LO = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
SMU_HI = SMU_LO + SEP_CPU_CTRL.reset("SMU_REGION_SIZE") - 1
# The bench outbound responder decodes stores to the first SMU page, so the
# regions start one page above the window base.
REGION_FLOOR = SMU_LO + 0x1000

CACHE_VALUES = (0x0, 0x2, 0x3, 0xF)


def miss_cache(cacheable: int) -> int:
    """A non-zero AxCACHE for a fixed miss cell that differs from ``cacheable``:
    0xF, or 0x3 when ``cacheable`` is 0xF. A miss output that drops the input to
    0 or applies ``cacheable`` shows on it on every seed."""
    return 0x3 if cacheable == 0xF else 0xF


CLASSES = ("below", "start", "mid", "end_m1", "end", "above")
# AxPROT of every probe: data, non-secure, unprivileged. The SMU path replaces
# AxPROT[1] with the inverse of address bit 55, so each outbound entry takes the
# NS of the address it covers.
PROBE_PROT = 0b010


# CHK-ALIAS-LOCAL-BASE. The window at SEP_LOCAL_BASE_ADDR reaches SEP-local
# 0x1000_0000, the SRAM base (memory_map.adoc, SEP Local Alias row).
# +sep_alias_leg value that selects the local alias base entry.
LOCAL_BASE_LEG = "local_base"
LOCAL_BASE_REG = SEP_CPU_CTRL.addr("SEP_LOCAL_BASE_ADDR")
LOCAL_BASE_MASK = SEP_CPU_CTRL.mask("SEP_LOCAL_BASE_ADDR")
LOCAL_BASE_RESET = SEP_CPU_CTRL.reset("SEP_LOCAL_BASE_ADDR")
LOCAL_TARGET = 0x1000_0000
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
LOW24 = 0xFF_FFFF
# SEP_LOCAL_BASE_ADDR is a multiple of 4 KiB (sep_cpu_ctrl.rdl description), taken
# from the text and not the generated field mask.
LOCAL_BASE_GRANULE = 0x1000
# Bits [31:24] of a drawn base: 0xD0 is the legal floor, 0xFE keeps base + o + s + 8
# below 2^32 for every SRAM offset, so the copy stays inside the window.
BASE_TOP_LO, BASE_TOP_HI = 0xD0, 0xFE
_LOCAL_BASE_SALT = 0x4C42_4153
# Secure DMA: ADDR_SPACE_ID OT_ADDR selects the internal host port, and
# TRANSFER_WIDTH ONE_BYTE moves one byte per beat, so any address is aligned.
DMA_ASID = dma_asid_codes()["OT_ADDR"]
DMA_WIDTH_BYTE = dma_width_codes()["ONE_BYTE"]
COPY_BYTES = 8
LSU_PROT = 0b001


def lsu_kwargs(addr: int, size: int, write: bool = False) -> dict:
    """SepAxiAccessSeq arguments for one access shaped as the VeeR LSU issues it.

    hw/sys/sep/doc/cpu.adoc:76-93: AxPROT 0b001, SEP's source ID and one beat;
    the other attributes, WUSER on a write included, come from ``lsu_attrs``.
    """
    return {
        "length": 1 << size,
        "size": size,
        "prot": LSU_PROT,
        "user": SEP_SOURCE_ID,
        "attrs": lsu_attrs(addr, size, write=write),
    }


def translate(src: int, offset: int) -> int:
    """``((src >> 12) + (O >> 12)) << 12 | src[11:0]`` (alias_remap.adoc, offset)."""
    return ((((src >> 12) + (offset >> 12)) << 12) | (src & (PAGE - 1))) & ADDR_MASK


class _Cfg:
    """Seed-drawn configuration of the leaf (single source of truth)."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.region = rng.randrange(N_REGIONS)
        self.pages = rng.randrange(2, 6)
        # Page S-1 at or above 0x8000_1000 and the page above E inside the SMU window.
        lo = (REGION_FLOOR + PAGE) // PAGE
        hi = (SMU_HI + 1) // PAGE - self.pages - 2
        self.start = rng.randrange(lo, hi + 1) * PAGE
        self.end = self.start + self.pages * PAGE
        # Offset: bits [55:12], bit 32 set, and the page sum of every probed
        # source keeps bit 32 set and stays below 2^56. [31:12] is drawn small
        # enough that no source page carries out of bit 31.
        top_src_page = (self.end + PAGE) >> 12
        lo_max = (1 << 20) - 1 - top_src_page
        o_lo = rng.randrange(0, lo_max + 1)
        o_hi = rng.randrange(0, (1 << 23) - 1)  # bits [55:33]; not all ones
        self.offset = (o_hi << 33) | (1 << 32) | (o_lo << 12)
        assert self.offset & OFFSET_FIELD == self.offset
        pair = rng.choice([(c, a) for c in CACHE_VALUES for a in CACHE_VALUES if c != a])
        self.cacheable, self.axcache = pair
        self.entry = rng.randrange(OUTFILT_ENTRIES)
        self.dir_first_write = bool(rng.getrandbits(1))
        self.wbytes = [rng.getrandbits(8) for _ in range(64)]
        self._wi = 0
        for cls in CLASSES:
            src = self.src(cls)
            t = translate(src, self.offset)
            if t < (1 << 32) or t > ADDR_MASK:
                raise RuntimeError(f"class {cls}: translated 0x{t:x} is not in [2^32, 2^56)")
            if src < REGION_FLOOR or src > SMU_HI:
                raise RuntimeError(f"class {cls}: source 0x{src:x} leaves the SMU window")
        # A second region over the same pages with an offset that differs in
        # bit 33 only, so both translations stay in [2^32, 2^56).
        others = [r for r in range(N_REGIONS) if r != self.region]
        self.overlap_region = rng.choice(others) if others else None
        self.overlap_offset = self.offset ^ (1 << 33)

    def src(self, cls: str) -> int:
        return {
            "below": self.start - 1,
            "start": self.start,
            "mid": self.start + PAGE,
            "end_m1": self.end - 1,
            "end": self.end,
            "above": self.end + PAGE,
        }[cls]

    def hit(self, cls: str, valid: bool) -> bool:
        return valid and self.start <= self.src(cls) < self.end

    def wbyte(self) -> int:
        b = self.wbytes[self._wi % len(self.wbytes)]
        self._wi += 1
        return b

    def dirs(self) -> tuple[bool, bool]:
        return (True, False) if self.dir_first_write else (False, True)

    def summary(self) -> str:
        return (
            f"seed={self.seed} region={self.region} S=0x{self.start:x} E=0x{self.end:x} "
            f"pages={self.pages} O=0x{self.offset:014x} c=0x{self.cacheable:x} "
            f"a=0x{self.axcache:x} entry={self.entry}"
        )


class _AliasRegion(SepAxiRegDriver):
    """Program and read back one alias region on its RDL field bits."""

    _DRIVER_TAG = "ALIASREG"
    _AXI_SIZE = 2

    async def _wr64(self, addr: int, v: int) -> None:
        await self._wr(addr, v & 0xFFFF_FFFF)
        await self._wr(addr + 4, (v >> 32) & 0xFFFF_FFFF)

    async def _rd64(self, addr: int) -> int:
        return await self._rd(addr) | (await self._rd(addr + 4) << 32)

    async def program(self, k: int, start: int, end: int, attrs: int, tag: str) -> None:
        base = ALIAS_BASE + k * ALIAS_STRIDE
        await self._wr64(base + ALIAS_START, start)
        await self._wr64(base + ALIAS_END, end)
        await self._wr64(base + ALIAS_ATTRS, attrs)
        for name, off, want, mask in (
            ("region_start", ALIAS_START, start, START_FIELD),
            ("region_end", ALIAS_END, end, END_FIELD),
            ("region_attrs", ALIAS_ATTRS, attrs, ATTRS_FIELDS),
        ):
            fc = field_compare(await self._rd64(base + off), want, mask)
            line = f"region={k} {tag} {name} {fc.fields()}"
            assert fc.ok, f"CTRL-ALIAS-READBACK FAIL: {line}"
            self.log.info("CTRL-ALIAS-READBACK LOG: %s", line)


def attrs_word(offset: int, cacheable: int, valid: bool) -> int:
    return (
        (offset & OFFSET_FIELD)
        | ((cacheable << CACHE_LSB) & CACHE_FIELD)
        | (VALID_FIELD if valid else 0)
    )


@pyuvm.test()
class sep_fabric_alias_remap_attr_rand_test(sep_base_test):
    """Alias remap boundary classes, AxCACHE override and valid gate."""

    @property
    def required_evidence(self) -> tuple[str, ...]:
        if self._leg() == LOCAL_BASE_LEG:
            return ("CHK-ALIAS-LOCAL-BASE",)
        return ("CHK-ALIAS-CLASS", "CHK-ALIAS-CACHE", "CHK-ALIAS-OVERLAP")

    @staticmethod
    def _leg() -> str:
        return cocotb.plusargs.get("sep_alias_leg", "")

    async def _probe(
        self,
        addr: int,
        *,
        write: bool,
        cache: int,
        expect_okay: bool,
        region: int | None = None,
    ) -> tuple[int, object, object]:
        """One 1-byte LSU probe (AxSIZE 0, AxLEN 0). Returns (resp, in beat, out beat).

        ``region``: the AxREGION of the probe; the agent default when None."""
        mi, mo, mp = self.tap_in.mark(), self.tap_out.mark(), self.tap_pr_out.mark()
        if not expect_okay:
            self.env.axi_monitor.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            "alias_probe",
            op=SepAxiOp.WRITE if write else SepAxiOp.READ,
            addr=addr,
            wdata=self.tcfg.wbyte() if write else 0,
            length=1,
            size=0,
            expect_error=not expect_okay,
            prot=PROBE_PROT,
            attrs={"cache": cache} if region is None else {"cache": cache, "region": region},
        )
        await self.start_seq(seq)
        if not expect_okay and seq.resp_code != RESP_DECERR:
            self.env.axi_monitor.release_expected_decerr(1)
        ch = "aw" if write else "ar"
        ins = [b for b in self.tap_in.since(mi, ch) if b.addr == addr]
        outs = self.tap_out.since(mo, ch)
        assert len(ins) == 1, (
            f"PR-ALIAS input shows {len(ins)} {ch} request(s) at 0x{addr:x}, expected 1"
        )
        assert len(outs) >= 1, f"PR-ALIAS output shows no {ch} request for 0x{addr:x}"
        # The output beat of this request is the first output beat at or after
        # the input handshake (the remap holds one request at a time per channel).
        out = next((b for b in outs if b.t_ps >= ins[0].t_ps), None)
        assert out is not None, (
            f"PR-ALIAS output shows no {ch} request at or after the input handshake "
            f"for 0x{addr:x} (t_in={ins[0].t_ps} ps)"
        )
        if seq.resp_code == RESP_OKAY:
            pr = next((b for b in self.tap_pr_out.since(mp, ch) if b.t_ps >= out.t_ps), None)
            self.logger.info(
                "INFO-ALIAS-OUT-CACHE dir=%s src=0x%x alias_out_addr=%s alias_out_cache=%s "
                "pr_out_addr=%s pr_out_cache=%s chk=CHK-ALIAS-CACHE",
                "W" if write else "R",
                addr,
                _hx(out.addr),
                _hx(out.cache),
                _hx(pr.addr) if pr is not None else "none",
                _hx(pr.cache) if pr is not None else "none",
            )
        return seq.resp_code, ins[0], out

    async def _overlap_probe(self, alias: _AliasRegion) -> None:
        """Two valid regions over the same pages with different offsets: one read.

        CHK-ALIAS-OVERLAP: the alias remap output carries one AR at the source
        translated by the offset of the lower-numbered region, and the read is
        OKAY. The only filter entry covers that translation, so a read remapped
        by the other region's offset is refused with DECERR.
        """
        cfg = self.tcfg
        k2 = cfg.overlap_region
        if k2 is None:
            raise AssertionError(
                f"CHK-ALIAS-OVERLAP FAIL: the map has {N_REGIONS} alias region(s); the leg needs two"
            )
        mid = cfg.src("mid")
        await alias.program(
            k2,
            cfg.start,
            cfg.end,
            attrs_word(cfg.overlap_offset, cfg.cacheable, True),
            "overlap",
        )
        low_offset = cfg.offset if cfg.region < k2 else cfg.overlap_offset
        want = translate(mid, low_offset)
        await self.filt.program(cfg.entry, self._entry(want))
        mo = self.tap_out.mark()
        self.env.axi_monitor.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            "alias_overlap",
            op=SepAxiOp.READ,
            addr=mid,
            length=1,
            size=0,
            allow_ungraded_read_resp=True,
            prot=PROBE_PROT,
            attrs={"cache": cfg.axcache},
        )
        await self.start_seq(seq)
        if seq.resp_code != RESP_DECERR:
            self.env.axi_monitor.release_expected_decerr(1)
        outs = self.tap_out.since(mo, "ar")
        line = (
            f"region_a={cfg.region} offset_a=0x{cfg.offset:014x} region_b={k2} "
            f"offset_b=0x{cfg.overlap_offset:014x} src=0x{mid:x} "
            f"alias_out_addr={','.join(_hx(b.addr) for b in outs) or 'none'} n_out={len(outs)} "
            f"expect=0x{want:x} (region {min(cfg.region, k2)}) "
            f"resp={_rname(seq.resp_code)} expect_resp=OKAY"
        )
        assert [b.addr for b in outs] == [want] and seq.resp_code == RESP_OKAY, (
            f"CHK-ALIAS-OVERLAP FAIL: {line}"
        )
        self.logger.info("CHK-ALIAS-OVERLAP PASS: %s", line)
        # Clear valid first: a valid region with START 0 covers this register block.
        await alias._wr64(ALIAS_BASE + k2 * ALIAS_STRIDE + ALIAS_ATTRS, 0)
        await alias.program(k2, 0, 0, 0, "overlap_clear")

    async def _class_pair(self, cls: str, *, write: bool, valid: bool, cache: int) -> None:
        """Steps 5 to 7 of one class and direction."""
        cfg = self.tcfg
        src = cfg.src(cls)
        pred = translate(src, cfg.offset)
        hit = cfg.hit(cls, valid)
        d = "W" if write else "R"
        filt = self.filt
        e = cfg.entry

        # Entry over the translated granule.
        await filt.program(e, self._entry(pred))
        open_graded_window(TEST, self.logger)
        r_t, in_t, out_t = await self._probe(src, write=write, cache=cache, expect_okay=hit)
        close_graded_window(self.logger)
        # Entry over the source granule.
        await filt.program(e, self._entry(src))
        open_graded_window(TEST, self.logger)
        r_s, in_s, out_s = await self._probe(src, write=write, cache=cache, expect_okay=not hit)
        close_graded_window(self.logger)

        want_t = RESP_OKAY if hit else RESP_DECERR
        want_s = RESP_DECERR if hit else RESP_OKAY
        line = (
            f"region={cfg.region} valid={int(valid)} class={cls} dir={d} src=0x{src:x} "
            f"predicted=0x{pred:x} hit={int(hit)} hit_addr_resp={_rname(r_t)} "
            f"src_addr_resp={_rname(r_s)}"
        )
        assert r_t == want_t and r_s == want_s, f"CHK-ALIAS-CLASS FAIL: {line}"
        self.logger.info("CHK-ALIAS-CLASS PASS: %s", line)
        self.n_hit += int(hit)
        self.n_miss += int(not hit)
        for beat_in, beat_out in ((in_t, out_t), (in_s, out_s)):
            self._check_cache(beat_in, beat_out, hit=hit, write=write, issued=cache)

    def _entry(self, addr: int) -> FilterEntry:
        lo, hi = granule8(addr)
        return FilterEntry(
            start=lo,
            end=hi,
            enabled=True,
            read_allowed=True,
            write_allowed=True,
            allow_ns=bool(outbound_ns("smu", addr)),
            allow_burst=False,
            src_id=0,
        )

    def _check_cache(self, beat_in, beat_out, *, hit: bool, write: bool, issued: int) -> None:
        cfg = self.tcfg
        ci, co = beat_in.cache, beat_out.cache
        line = (
            f"region={cfg.region} dir={'W' if write else 'R'} cache_issued=0x{issued:x} "
            f"cache_remap_in={_hx(ci)} cache_remap_out={_hx(co)} "
            f"expect={'0x%x' % cfg.cacheable if hit else _hx(ci)} hit={int(hit)}"
        )
        assert ci is not None and co is not None, f"CHK-ALIAS-CACHE FAIL: X/Z AxCACHE: {line}"
        assert ci == issued, f"CTRL-ALIAS-CACHE-IN FAIL: remap input differs from issued: {line}"
        self.n_cache_in += 1
        want = cfg.cacheable if hit else ci
        assert co == want, f"CHK-ALIAS-CACHE FAIL: {line}"
        if hit and (ci ^ cfg.cacheable) != 0xF:
            line += " bin=none(input does not differ from cacheable on all four bits)"
        self.logger.info("CHK-ALIAS-CACHE PASS: %s", line)
        if hit:
            self.n_override += 1

    async def _mem64(self, op: SepAxiOp, addr: int, data: int = 0) -> int:
        """One 64-bit LSU access of SRAM; it must answer OKAY."""
        seq = SepAxiAccessSeq(
            f"alias_mem_{op.value}",
            op=op,
            addr=addr,
            wdata=data,
            **lsu_kwargs(addr, 3, op is SepAxiOp.WRITE),
        )
        await self.start_seq(seq)
        assert seq.resp_code == RESP_OKAY, (
            f"CHK-ALIAS-LOCAL-BASE FAIL: SRAM {op.value} 0x{addr:08x} resp={_rname(seq.resp_code)}"
        )
        return seq.rdata

    async def _lsu_reg(self, op: SepAxiOp, addr: int, data: int = 0, size: int = 2) -> int:
        """One LSU-shaped register access of ``1 << size`` bytes; it must answer OKAY."""
        seq = SepAxiAccessSeq(
            f"alias_reg_{op.value}",
            op=op,
            addr=addr,
            wdata=data,
            **lsu_kwargs(addr, size, op is SepAxiOp.WRITE),
        )
        await self.start_seq(seq)
        assert seq.resp_code == RESP_OKAY, (
            f"CHK-ALIAS-LOCAL-BASE FAIL: {op.value} 0x{addr:08x} resp={_rname(seq.resp_code)}"
        )
        return seq.rdata & ((1 << (8 << size)) - 1)

    async def _lsu32(self, op: SepAxiOp, addr: int, data: int = 0) -> int:
        return await self._lsu_reg(op, addr, data)

    # sep_cpu_ctrl.rdl: SEP_LOCAL_BASE_ADDR has accesswidth = 64.
    async def _local_base_wr(self, v: int) -> None:
        await self._lsu_reg(SepAxiOp.WRITE, LOCAL_BASE_REG, v, size=3)

    async def _local_base_rd(self) -> int:
        return await self._lsu_reg(SepAxiOp.READ, LOCAL_BASE_REG, size=3)

    async def _local_base_leg(self) -> None:
        """CHK-ALIAS-LOCAL-BASE: secure DMA copies through two moved local bases."""
        rng = SepSeededRng(self.random_seed() ^ _LOCAL_BASE_SALT)
        r = rng.getrandbits(24)
        ops = SepDmaOps(self)
        await ops.program_range(SRAM_BASE, SRAM_BASE + SRAM_SIZE - 1, valid=True)
        await ops.set_asid(DMA_ASID, DMA_ASID)
        await ops.clean_state()
        lines = []
        for low in (r, r ^ LOW24):
            base = (rng.randrange(BASE_TOP_LO, BASE_TOP_HI + 1) << 24) | low
            await self._local_base_wr(base)
            fc = field_compare(await self._local_base_rd(), base, LOCAL_BASE_MASK)
            assert fc.ok, f"CHK-ALIAS-LOCAL-BASE FAIL: SEP_LOCAL_BASE_ADDR read-back {fc.fields()}"
            src_off = rng.randrange(0, SRAM_SIZE // 2 - 16, 8)
            dst_off = rng.randrange(SRAM_SIZE // 2, SRAM_SIZE - 8, 8)
            skew = rng.randrange(0, 8)
            staged = rng.getrandbits(128).to_bytes(16, "little")
            want = int.from_bytes(staged[skew : skew + COPY_BYTES], "little")
            await self._mem64(
                SepAxiOp.WRITE, SRAM_BASE + src_off, int.from_bytes(staged[:8], "little")
            )
            await self._mem64(
                SepAxiOp.WRITE, SRAM_BASE + src_off + 8, int.from_bytes(staged[8:], "little")
            )
            await self._mem64(SepAxiOp.WRITE, SRAM_BASE + dst_off, want ^ ((1 << 64) - 1))
            held = base & ~(LOCAL_BASE_GRANULE - 1)
            src = held + (SRAM_BASE - LOCAL_TARGET) + src_off + skew
            assert src + COPY_BYTES <= 1 << 32
            await ops.program_transfer(
                src=src,
                dst=SRAM_BASE + dst_off,
                total=COPY_BYTES,
                chunk=COPY_BYTES,
                width_enc=DMA_WIDTH_BYTE,
            )
            await ops.go()
            await ops.run_to_done(COPY_BYTES, max_go=1, tag=" local-base")
            done = DmaStatus(await self._lsu32(SepAxiOp.READ, STATUS))
            got = await self._mem64(SepAxiOp.READ, SRAM_BASE + dst_off)
            await self._lsu32(SepAxiOp.WRITE, STATUS, ST_DONE)
            cleared = DmaStatus(await self._lsu32(SepAxiOp.READ, STATUS))
            line = (
                f"base=0x{base:08x} held=0x{held:08x} src=0x{src:08x} local=0x{SRAM_BASE + src_off + skew:08x} "
                f"dst=0x{SRAM_BASE + dst_off:08x} {done.fmt()} dst_data=0x{got:016x} "
                f"expected=0x{want:016x} done_after_w1c={cleared.done}"
            )
            assert done.done and not done.error and got == want and not cleared.done, (
                f"CHK-ALIAS-LOCAL-BASE FAIL: {line}"
            )
            lines.append(line)
        await self._local_base_wr(LOCAL_BASE_RESET)
        fc = field_compare(await self._local_base_rd(), LOCAL_BASE_RESET, LOCAL_BASE_MASK)
        assert fc.ok, f"CHK-ALIAS-LOCAL-BASE FAIL: restore read-back {fc.fields()}"
        assert len(lines) == 2, f"CHK-ALIAS-LOCAL-BASE FAIL: {len(lines)} copies, expected 2"
        self.logger.info(
            "CHK-ALIAS-LOCAL-BASE PASS: 2 copies through moved SEP_LOCAL_BASE_ADDR values "
            "reached SEP-local 0x1000_0000 + offset, restore 0x%x read back; [%s]",
            LOCAL_BASE_RESET,
            "] [".join(lines),
        )

    async def run_scenario(self) -> None:
        self.tcfg = cfg = _Cfg(self.random_seed())
        self.logger.info("INFO-CFG alias remap attr: %s", cfg.summary())
        self.n_hit = self.n_miss = self.n_override = self.n_cache_in = 0

        # Step 1.
        await self.bring_up_no_cpu()
        if self._leg() == LOCAL_BASE_LEG:
            await self._local_base_leg()
            return
        feat = 0
        for half in (0, 1):
            rd = SepAxiAccessSeq(
                "feat_ctrl_rd", op=SepAxiOp.READ, addr=LCC_FEAT_CTRL + 4 * half, length=4, size=2
            )
            await self.start_seq(rd)
            feat |= (rd.rdata & 0xFFFF_FFFF) << (32 * half)
        self.logger.info("INFO-FEAT-CTRL value=0x%016x", feat)

        self.tap_in = SepFabricTap("PR-ALIAS-IN").start()
        self.tap_out = SepFabricTap("PR-ALIAS-OUT").start()
        self.tap_pr_out = SepFabricTap("PR-OUT").start()
        self.filt = SepFilterBank(self, "out")
        alias = _AliasRegion(self)
        k = cfg.region

        # Steps 2 to 8: valid region, the six classes, read and write.
        await alias.program(
            k, cfg.start, cfg.end, attrs_word(cfg.offset, cfg.cacheable, True), "valid"
        )
        for cls in CLASSES:
            for write in cfg.dirs():
                await self._class_pair(cls, write=write, valid=True, cache=cfg.axcache)
        await self._overlap_probe(alias)

        # Step 9: AxCACHE corners on the middle-page hit probe.
        mid = cfg.src("mid")
        for c, a in ((0xF, 0x0), (0x0, 0xF)):
            await alias.program(
                k, cfg.start, cfg.end, attrs_word(cfg.offset, c, True), f"corner_c{c:x}"
            )
            await self.filt.program(cfg.entry, self._entry(translate(mid, cfg.offset)))
            saved = cfg.cacheable
            cfg.cacheable = c
            for write in cfg.dirs():
                open_graded_window(TEST, self.logger)
                resp, bi, bo = await self._probe(mid, write=write, cache=a, expect_okay=True)
                close_graded_window(self.logger)
                assert resp == RESP_OKAY, (
                    f"CHK-ALIAS-CLASS FAIL: corner c=0x{c:x} a=0x{a:x} mid hit resp={_rname(resp)}"
                )
                self._check_cache(bi, bo, hit=True, write=write, issued=a)
            cfg.cacheable = saved

        # Step 10: byte E miss probe keeps AxCACHE, with the drawn ``a`` and then
        # with the fixed non-zero miss_cache(c).
        await alias.program(
            k, cfg.start, cfg.end, attrs_word(cfg.offset, cfg.cacheable, True), "miss_cache"
        )
        end_b = cfg.src("end")
        await self.filt.program(cfg.entry, self._entry(end_b))
        for cache in (cfg.axcache, miss_cache(cfg.cacheable)):
            for write in cfg.dirs():
                open_graded_window(TEST, self.logger)
                resp, bi, bo = await self._probe(end_b, write=write, cache=cache, expect_okay=True)
                close_graded_window(self.logger)
                assert resp == RESP_OKAY, (
                    f"CHK-ALIAS-CLASS FAIL: byte E miss cache=0x{cache:x} resp={_rname(resp)}"
                )
                self._check_cache(bi, bo, hit=False, write=write, issued=cache)

        # Step 10b: a miss probe 256 MiB or more from the region, with address bit 29
        # set and the AxREGION the VeeR LSU drives, address bits [31:28]
        # (hw/sys/sep/doc/cpu.adoc:121-125), so AxREGION[1] is 1 on every seed.
        far = (mid ^ (1 << 28)) | (1 << 29)
        await self.filt.program(cfg.entry, self._entry(far))
        for write in cfg.dirs():
            open_graded_window(TEST, self.logger)
            resp, bi, bo = await self._probe(
                far, write=write, cache=cfg.axcache, expect_okay=True, region=far >> 28
            )
            close_graded_window(self.logger)
            assert resp == RESP_OKAY, (
                f"CHK-ALIAS-CLASS FAIL: region-bit-29 miss 0x{far:08x} resp={_rname(resp)}"
            )
            self._check_cache(bi, bo, hit=False, write=write, issued=cfg.axcache)
            self.logger.info(
                "CHK-ALIAS-CLASS PASS: region=%d valid=1 class=far dir=%s src=0x%08x "
                "axregion=0x%x resp=OKAY at the source address",
                cfg.region,
                "W" if write else "R",
                far,
                far >> 28,
            )

        # Step 11: valid-clear run, the six classes, read and write.
        await alias.program(
            k, cfg.start, cfg.end, attrs_word(cfg.offset, cfg.cacheable, False), "valid_clear"
        )
        for cls in CLASSES:
            for write in cfg.dirs():
                await self._class_pair(cls, write=write, valid=False, cache=cfg.axcache)

        # Step 12: valid-clear with cacheable 0xF on every region over the same
        # pages, middle page, AxCACHE 0x0 and then the fixed non-zero
        # miss_cache(0xF). No region is valid, so each region's valid gate keeps
        # the address and AxCACHE of the probe.
        for r in range(N_REGIONS):
            await alias.program(
                r, cfg.start, cfg.end, attrs_word(cfg.offset, 0xF, False), "valid_clear_cF"
            )
        await self.filt.program(cfg.entry, self._entry(mid))
        for cache in (0x0, miss_cache(0xF)):
            for write in cfg.dirs():
                open_graded_window(TEST, self.logger)
                resp, bi, bo = await self._probe(mid, write=write, cache=cache, expect_okay=True)
                close_graded_window(self.logger)
                assert resp == RESP_OKAY, (
                    f"CHK-ALIAS-CLASS FAIL: valid-clear cacheable 0xF mid miss cache=0x{cache:x} "
                    f"resp={_rname(resp)}"
                )
                self._check_cache(bi, bo, hit=False, write=write, issued=cache)

        # Step 13: restore.
        for r in range(N_REGIONS):
            await alias.program(r, 0, 0, 0, "restore")
        await self.filt.restore_reset(cfg.entry)
        await self.tap_in.stop()
        await self.tap_out.stop()
        await self.tap_pr_out.stop()

        assert self.n_cache_in >= 1, "CTRL-ALIAS-CACHE-IN FAIL: no AxCACHE probe ran"
        self.logger.info(
            "CTRL-ALIAS-CACHE-IN PASS: probes=%d; the remap input AxCACHE equals the issued "
            "AxCACHE on every probe",
            self.n_cache_in,
        )
        line = (
            f"seed={cfg.seed} hits={self.n_hit} misses={self.n_miss} "
            f"cache_override={self.n_override}"
        )
        assert self.n_hit >= 1 and self.n_miss >= 1 and self.n_override >= 1, (
            f"CTRL-ALIAS-RAND FAIL: {line}"
        )
        self.logger.info("CTRL-ALIAS-RAND LOG: %s", line)


def _hx(v) -> str:
    return "X" if v is None else f"0x{v:x}"
