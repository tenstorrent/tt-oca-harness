# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Unmapped-access policy points for sep_unmapped_access_policy_test.

The SEP components' view of the SystemRDL memory map
(``hw/sys/sep/regs/gen/py/sep_memory_map.py``, read through
``env/sep_decode_resp.py``) states, per unit, its Decoded Extent and how a
32-bit access that no register backs answers: one response for a hole inside
the extent, one for the rest of the aperture, and one for a reserved row
between apertures. Each response gives the read response, the read data and
the write response.

This module builds the address sets that sit next to live registers but own
none, and that no other leaf probes:

* system-CSR holes: the unbacked words of the scratch, remap, filter and SEP
  CPU control pages next to their registers, and the reserved words between
  those pages;
* the reserved row above SEP CPU control, walked one 64 KiB page at a time;
* the span of the mailbox row past the mailbox extent (first word past the
  extent, last word of the row), and the reserved row above the mailbox pages,
  one mailbox image up;
* the space past each eFuse sibling block (interface control, token MMR);
* the space past the SPI host extent, to the end of its aperture: the first two
  words lie in the span the SPI controller answers itself (the Past Extent
  note of its row), the rest past it;
* holes inside an extent: two words between two mailbox sub-blocks and two
  words between SEP CPU control registers, one on each bus lane, each read,
  written and read again;
* the tail of every remap and filter array slot, where the slot stride is
  wider than the slot's registers, and the first word past each filter array.

An array's extent is ``SEP_TOP_<ARRAY>_TOTAL_SIZE`` from the generated
``hw/sys/sep/regs/gen/c/sep_addr.h``: the RDL allocates the whole stride to
every slot, the last one included, so every slot tail is inside the extent and
reads zero with OKAY. The array's Decoded Extent in the map must equal that
size.

``sep_memory_map.rdl`` sets ``ocah_full_stride_extent`` on these arrays, so the map's
Decoded Extent is the full allocation and the map states OKAY with zero for
every tail. The config refuses to build if the map and the RDL allocation
disagree on a tail word, so every tail is graded against the map.

Every other probe and tail access carries the response the map states for it
(``SepUnmappedCfg.expect``). The config refuses to build if a refusal-group
probe is not a refusal in the map, so each refusal checker grades a contract the
map states.

Every base, size and offset comes from the generated SystemRDL export
(``hw/sys/sep/regs/gen/py/sep_reg.py`` through ``sep_reg_meta``). A dead
address is a neighbouring RDL base plus a size or offset from the same export.
Alias candidates are a live register's address plus the next power of two at
or above its block's extent: that is where a decoder that drops the upper
address bits would land. RTL decode tables are never read.

The live words this module programs are the positive control: a write that
lands and reads back proves the bus reaches that block, and a distinct value
in each word is what makes a write alias or a read alias visible.

A live word is read before its write, so the closing restore can write the
pre-test value back. A word with a field that has no RDL reset (the eFuse token
input words, ``hw/ip/efuse/regs/efuse_mmr.rdl`` RMA_TOKEN_I and
SEC_DISABLE_TOKEN_I) has no value before its first write, so it is written
first and is not restored. The generated register header states which fields carry a
reset (``sep_reg_meta.word_has_unreset_field``); the generated ``_REG_DEFAULT``
reads 0 for a field without one and is not used for this.

The map's response columns state how SEP answers "as seen at its inbound AXI
port" (``hw/sys/sep/doc/memory_map.adoc:71-74``), so the leaf grades every
probe and tail cell on the SMN inbound master (m_axi). One inbound filter
entry, ``ADMIT_ENTRY``, admits that master to every probed address; it is
programmed from the CPU-LSU splice, which the filter does not see. On the
CPU-LSU path the leaf grades the same cells, response code and read data, each
under a spec text that holds for every initiator (``lsu_spec_source``).
"""

from __future__ import annotations

from dataclasses import dataclass

from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import (
    Expected,
    expected_unbacked,
    logical_region,
    sep_map_row,
    sep_memory_map,
)
from env.sep_spec_tables import mailbox_depth
from sep_reg_meta import (
    EFUSE_INTERFACE_CTRL,
    EFUSE_MMR,
    INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0,
    SEP_CPU_CTRL,
    RegBlock,
    block_names,
    block_size,
    indexed_block_count,
    iter_register_fields,
    register_fields,
    sep_addr_define,
    sym,
    word_has_unreset_field,
)

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_END_MASK,
    ALIAS_REGIONS,
    AP_BASE,
    F_ALLOW_NS,
    F_ENTRY_ENABLED,
    F_READ_ALLOWED,
    F_WRITE_ALLOWED,
    FILTER_CONFIG,
    FILTER_END_ADDR,
    FILTER_START_ADDR,
    FILTER_STRIDE,
    INFILT_BASE,
    INFILT_ENTRIES,
    OUTFILT_BASE,
    OUTFILT_ENTRIES,
    REMAP_ATTRS,
    REMAP_OFFSET_LO_MASK,
    REMAP_REGIONS,
    STEE_BASE,
)

# AMBA AXI4 (IHI 0022) response codes.
RESP_OKAY = 0
RESP_SLVERR = 2
RESP_DECERR = 3
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}

# Data every probe write carries. Bit 31 is clear so an aliased write cannot set
# a filter FILTER_CONFIG.locked or a remap REGION_ATTRS.valid (both bit 31 of a
# hi word); bits 27 and 28 are clear so it cannot set the eFuse program or read
# enable; bit 4 is clear so it cannot set a filter entry_enabled. The config
# checks that the value differs from every programmed live word as a full word,
# not under each word's mask. An alias onto a word whose mask hides every
# differing bit is not seen.
PROBE_WDATA = 0x4141_4140

# Reserved-row walk granularity. A DV stimulus spacing, not a register value.
PAGE = 0x1_0000

# The peripheral crossbar answers every address of this span outside the
# mailbox and system CSR pages with DECERR, for its inbound and its SEP_LOCAL
# initiator alike (hw/sys/sep/doc/fabric.adoc:145-152).
PERIPH_DECERR_SPAN = (0x10A0_8000, 0x10A4_FFFF)

# The inbound filter entry that admits the SMN inbound master to the probes.
# Its START_ADDR keeps the programmed live value of that slot, which lies
# below every probe, so only END_ADDR and FILTER_CONFIG change.
ADMIT_ENTRY = INFILT_ENTRIES - 1


def _pow2_ceil(n: int) -> int:
    return 1 << (n - 1).bit_length()


def _slot_base(prefix: str, i: int) -> int:
    return sym(f"{prefix}_{i}__REG_MAP_BASE_ADDR")


def _slot_size(prefix: str, i: int) -> int:
    return block_size(f"{prefix}_{i}_")


def _scratch_count(bank: str) -> int:
    """How many SCRATCH_<n> registers the export gives ``bank``, from 0 up."""
    n = 0
    while True:
        try:
            sym(f"{bank}_SCRATCH_{n}__REG_ADDR")
        except KeyError:
            return n
        n += 1


@dataclass(frozen=True)
class LiveWord:
    """A live 32-bit word. ``value`` None means snapshot-only (read-only)."""

    name: str
    addr: int
    value: int | None = None


@dataclass(frozen=True)
class Probe:
    group: str
    addr: int
    op: str  # "r" | "w"
    note: str


@dataclass(frozen=True)
class TailWord:
    """One word of an array slot tail (past the slot's registers, before the next
    slot), or the first word past the array aperture."""

    array: str
    slot: int
    addr: int
    in_extent: bool
    # Live words the no-alias compare re-reads after a write to this tail:
    # this slot and the next one.
    neighbours: tuple[int, ...]
    label: str


# Refusal groups, in walk order. The names appear in the log.
GROUP_SYSCSR = "system_csr_hole"
GROUP_RESERVED = "sys_reserved_row"
GROUP_MBOX = "mailbox_upper_half"
GROUP_EFUSE_CTRL = "efuse_ctrl_past_extent"
GROUP_EFUSE_MMR = "efuse_mmr_past_extent"
GROUP_SPI = "spi_host_past_extent"
REFUSE_GROUPS = (
    GROUP_SYSCSR,
    GROUP_RESERVED,
    GROUP_MBOX,
    GROUP_EFUSE_CTRL,
    GROUP_EFUSE_MMR,
    GROUP_SPI,
)
# Holes inside a unit's Decoded Extent. The map states OKAY with zero for some of
# them, so no refusal checker grades this group: CHK-UNMAPPED-CODE grades it on
# m_axi and CHK-UNMAPPED-LSU-CODE on the CPU-LSU splice.
GROUP_INEXTENT = "in_extent_hole"
# Groups whose probes are watched at the system-CSR AXI-Lite port and at the
# local crossbar's ext initiator. The peripheral crossbar sends the scratch page
# and each system CSR page whole to the system CSR block, answers the rest of
# 0x10A0_8000-0x10A4_FFFF itself with DECERR, and forwards other addresses below
# 0x4000_0000 to the ext initiator (hw/sys/sep/doc/fabric.adoc:147-154,
# hw/sys/sep/doc/memory_map.adoc:113-115).
LITE_WATCHED = (GROUP_SYSCSR, GROUP_RESERVED)


def loopback_refused(group: str, addr: int) -> bool:
    """Whether a watched probe at ``addr`` must not reach the ext initiator.

    The peripheral crossbar answers 0x10A0_8000-0x10A4_FFFF itself
    (hw/sys/sep/doc/fabric.adoc:148-152), so a system-CSR hole or a reserved
    address in that span never returns to the ext initiator. It forwards every
    remaining address below 0x4000_0000 there (fabric.adoc:152-154).
    """
    lo, hi = PERIPH_DECERR_SPAN
    return group == GROUP_SYSCSR or lo <= addr <= hi


# The pages the peripheral crossbar sends whole to the system CSR block, as the
# unit rows of the generated map (sep-components view keys).
SYSCSR_PAGE_KEYS = (
    "main:sep_scratch_wrap",
    "main:sep_remap_wrap",
    "main:outbound_filter_ctrl_wrap",
    "main:inbound_filter_ctrl_wrap",
    "main:sep_cpu_ctrl",
)


def _syscsr_pages() -> tuple[tuple[int, int], ...]:
    """``(base, end)`` of each page in ``SYSCSR_PAGE_KEYS``, from the generated map."""
    rows = {r["key"]: r for r in sep_memory_map.VIEWS["sep-components"]["rows"]}
    return tuple((rows[k]["base"], rows[k]["end"]) for k in SYSCSR_PAGE_KEYS)


SYSCSR_PAGES = _syscsr_pages()


def reaches_syscsr(addr: int) -> bool:
    """Whether the peripheral crossbar sends ``addr`` to the system CSR block."""
    return any(base <= addr <= end for base, end in SYSCSR_PAGES)


# Read data of the SLVERR that a vendored block's wrapper gives for the rest of
# its 4 KiB page (doc/trm/src/memory_map.adoc:102-105, Address Ownership).
WRAPPER_PAST_RDATA = 0xBADCAB1E


MAILBOX_BASE = sym("AXIL_MAILBOX_REG_MAP_BASE_ADDR")

# The RDL text that gives a DECERR cell its read data, for the address and for no
# single initiator: the memory map, and the remap page for the gaps of that page.
_DECERR_RDATA_SRC = "sep_memory_map.rdl:4-5, 13, 17"
_DECERR_RDATA_SRC_REMAP = "sep_remap_wrap.rdl:24, 27"


def lsu_spec_source(addr: int, e: Expected, group: str | None) -> str | None:
    """The spec text that states the cell of ``addr`` for the CPU-LSU path too, or None.

    The map cells are the inbound-port view. The decode rules of the TRM
    (doc/trm/src/memory_map.adoc, Address Ownership and Responses Inside a
    Window) describe the component that answers, so they hold for every
    initiator, as does the peripheral crossbar's DECERR span. The mailbox
    interface chapter gives the result of any access to an unmapped offset of a
    mailbox aperture as the SEP map cell, which the mailbox RDL states, and local
    masters reach the mailboxes through the same decode as the inbound port
    (hw/sys/sep/doc/fabric.adoc:145-149). The read data of a DECERR cell is the
    ``rdata`` of the RDL response, which the RDL states for the address.
    """
    lo, hi = PERIPH_DECERR_SPAN
    if lo <= addr <= hi and not reaches_syscsr(addr):
        return f"fabric.adoc:145-152, {_DECERR_RDATA_SRC}"
    if sep_map_row(addr).base == MAILBOX_BASE:
        return "interface.adoc:56, axil_mailbox.rdl:261-262, axil_mailbox_sep_wrap.rdl:35"
    if group == GROUP_SPI:
        return "peripheral_subsystem.adoc:43-45, doc/trm/src/memory_map.adoc:158-161"
    if e.resp == RESP_SLVERR and e.column == "Past Extent":
        if e.rdata == WRAPPER_PAST_RDATA:
            return "doc/trm/src/memory_map.adoc:102-105"
        if not e.rdata:
            return "doc/trm/src/memory_map.adoc:139"
    if e.resp == RESP_OKAY and not e.rdata:
        return "doc/trm/src/memory_map.adoc:137-138, 148-150"
    if e.resp == RESP_DECERR:
        if group == GROUP_RESERVED:
            return f"doc/trm/src/memory_map.adoc:90-92, {_DECERR_RDATA_SRC}"
        base, end = SYSCSR_PAGES[SYSCSR_PAGE_KEYS.index("main:sep_remap_wrap")]
        src = _DECERR_RDATA_SRC_REMAP if base <= addr <= end else _DECERR_RDATA_SRC
        return f"doc/trm/src/memory_map.adoc:112-113, {src}"
    return None


# First word of the External row of the SEP CPU logical map. The local crossbar
# sends it to sep_system_peripherals, whose peripheral crossbar forwards an
# address outside the mailbox and system CSR windows to the local crossbar's
# ext initiator (hw/sys/sep/doc/fabric.adoc). It is the ext-initiator watcher's
# control.
EXT_LOOPBACK_CTRL = logical_region("logical:external_region")[0]

# TOKEN_MATCH_FAULT, the last RDL register of the eFuse token MMR.
TOKEN_MATCH_FAULT = EFUSE_MMR.addr("TOKEN_MATCH_FAULT")
TOKEN_MATCH_FAULT_MASK = EFUSE_MMR.mask32("TOKEN_MATCH_FAULT")
TOKEN_MATCH_FAULT_RESET = EFUSE_MMR.reset32("TOKEN_MATCH_FAULT")

_ARRAYS = (
    (
        "local_master_alias_remap_ctrl",
        "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP",
        ALIAS_REGIONS,
    ),
    ("outbound_filter_ctrl", "OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", OUTFILT_ENTRIES),
    ("inbound_filter_ctrl", "INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", INFILT_ENTRIES),
)


def _rdl_owner(addr: int) -> str | None:
    """The RDL block (other than the top map) whose extent holds ``addr``."""
    for b in block_names():
        if b.rstrip("_") == "SEP_TOP":
            continue
        base = sym(f"{b}_REG_MAP_BASE_ADDR")
        if base <= addr < base + sym(f"{b}_REG_MAP_SIZE"):
            return b
    return None


class SepUnmappedCfg:
    """Directed probe set and live-word set. Built from the register export only."""

    def __init__(self) -> None:
        self.live: list[LiveWord] = []
        self.probes: list[Probe] = []
        self.tails: list[TailWord] = []
        # array name -> (base, TOTAL_SIZE) from sep_addr.h
        self.array_extent: dict[str, tuple[int, int]] = {}
        # (addr, op) -> the response the map states
        self.expect: dict[tuple[int, str], Expected] = {}
        # Live words with a field that has no RDL reset: written before the
        # first read, never pre-read or restored.
        self.unreset: frozenset[int] = frozenset()
        self._build_arrays()
        self._build_syscsr()
        self._build_reserved_row()
        self._build_mailbox()
        self._build_efuse()
        self._build_spi()
        self._build_inextent()
        self._self_check()

    # --- remap / filter arrays --------------------------------------------
    def _build_arrays(self) -> None:
        start_mask = INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask32("START_ADDR")
        for name, prefix, count in _ARRAYS:
            bases = [_slot_base(prefix, i) for i in range(count)]
            sizes = [_slot_size(prefix, i) for i in range(count)]
            stride = bases[1] - bases[0]
            if any(b2 - b1 != stride for b1, b2 in zip(bases, bases[1:])):
                raise RuntimeError(f"{name}: slot stride is not uniform in the export")
            for suffix, want in (("NUM", count), ("STRIDE", stride)):
                got = sep_addr_define(f"SEP_TOP_{prefix}_{suffix}")
                if got != want:
                    raise RuntimeError(
                        f"{name}: sep_addr.h {suffix}=0x{got:x} but the Python export "
                        f"gives 0x{want:x}"
                    )
            total = sep_addr_define(f"SEP_TOP_{prefix}_TOTAL_SIZE")
            if bases[-1] + stride > bases[0] + total:
                raise RuntimeError(f"{name}: the last slot stride ends past TOTAL_SIZE 0x{total:x}")
            row = sep_map_row(bases[0])
            if row.base != bases[0] or row.extent != total:
                raise RuntimeError(
                    f"{name}: map row {row.unit} at 0x{row.base:08x} has Decoded Extent "
                    f"0x{row.extent:x}, not the array base 0x{bases[0]:08x} + TOTAL_SIZE 0x{total:x}"
                )
            extent_end = bases[0] + total
            self.array_extent[name] = (bases[0], total)
            slot_words = [tuple(range(b, b + s, 4)) for b, s in zip(bases, sizes)]
            for i, base in enumerate(bases):
                # One distinct, non-zero programmed word per slot. The alias
                # remap uses REGION_END (4 KB-aligned, valid stays clear); the
                # filters use START_ADDR (entry_enabled stays clear).
                if prefix == "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP":
                    addr = base + ALIAS_END
                    value = ((0x40 + i) << 12) & ALIAS_END_MASK
                else:
                    addr = base + FILTER_START_ADDR
                    tag = (
                        0x0080_0000
                        if prefix == "OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL"
                        else 0x0090_0000
                    )
                    value = (tag | (i << 12)) & start_mask
                self.live.append(LiveWord(f"{name}[{i}]", addr, value))
                for w in slot_words[i]:
                    if w != addr:
                        self.live.append(LiveWord(f"{name}[{i}]+0x{w - base:x}", w))
                neigh = slot_words[i] + (slot_words[i + 1] if i + 1 < count else ())
                for t in range(base + sizes[i], base + stride, 4):
                    self.tails.append(
                        TailWord(name, i, t, t < extent_end, neigh, f"{name}[{i}] tail")
                    )
            # The first word past the array aperture. It is a refusal point only
            # where no other RDL block owns it: the word past the alias-remap
            # array is SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP[0], a live word.
            ap_end = bases[0] + total
            if _rdl_owner(ap_end) is None:
                self.tails.append(
                    TailWord(
                        name,
                        count,
                        ap_end,
                        False,
                        slot_words[-1],
                        f"{name} first word past base + TOTAL_SIZE",
                    )
                )

    # --- system-CSR holes ---------------------------------------------------
    def _build_syscsr(self) -> None:
        g = GROUP_SYSCSR
        ap_last = REMAP_REGIONS - 1
        ap_end = _slot_base("SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP", ap_last) + _slot_size(
            "SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP", ap_last
        )
        stee_end = _slot_base(
            "SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP", ap_last
        ) + _slot_size("SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP", ap_last)
        remap_img = ALIAS_BASE + _pow2_ceil(stee_end - ALIAS_BASE)
        out_last = OUTFILT_ENTRIES - 1
        out_img = OUTFILT_BASE + _pow2_ceil(
            _slot_base("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", out_last)
            + _slot_size("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", out_last)
            - OUTFILT_BASE
        )
        in_last = INFILT_ENTRIES - 1
        in_img = INFILT_BASE + _pow2_ceil(
            _slot_base("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", in_last)
            + _slot_size("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", in_last)
            - INFILT_BASE
        )
        cpu_base = sym("SEP_CPU_CTRL_REG_MAP_BASE_ADDR")
        cpu_size = block_size("SEP_CPU_CTRL")
        nmi_off = SEP_CPU_CTRL.offset("SEP_NMI_VEC")
        self.cpu_img = cpu_base + _pow2_ceil(cpu_size)

        # Live words next to these holes: the first and last AP / STEE entry
        # and SEP_NMI_VEC. The alias-remap and filter slot words come from
        # _build_arrays.
        for label, base, value in (
            ("ap_output_remap[0]", AP_BASE, 0x00A5_A000),
            (
                f"ap_output_remap[{ap_last}]",
                _slot_base("SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP", ap_last),
                0x00C7_C000,
            ),
            ("stee_output_remap[0]", STEE_BASE, 0x00B6_B000),
            (
                f"stee_output_remap[{ap_last}]",
                _slot_base("SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP", ap_last),
                0x00D8_D000,
            ),
        ):
            self.live.append(LiveWord(label, base + REMAP_ATTRS, value & REMAP_OFFSET_LO_MASK))
        # SEP_NMI_VEC is also the Lite-port watcher's control word.
        self.lite_ctrl = LiveWord(
            "sep_cpu_ctrl.SEP_NMI_VEC",
            cpu_base + nmi_off,
            0x1357_9BDE & SEP_CPU_CTRL.mask32("SEP_NMI_VEC"),
        )
        self.live.append(self.lite_ctrl)

        # Scratch banks: the first and last SCRATCH word of each bank. A bank's
        # extent is its RDL size, so the word one extent up from SCRATCH_0 is
        # the first word past that bank.
        cold = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD")
        warm = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_WARM")
        cold_base = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR")
        warm_base = sym("SEP_SCRATCH_WRAP_SCRATCH_WARM_REG_MAP_BASE_ADDR")
        cold_end = cold_base + block_size("SEP_SCRATCH_WRAP_SCRATCH_COLD")
        warm_end = warm_base + block_size("SEP_SCRATCH_WRAP_SCRATCH_WARM")
        scratch_img = cold_base + _pow2_ceil(warm_end - cold_base)
        scratch_last = _scratch_count("SEP_SCRATCH_WRAP_SCRATCH_COLD") - 1
        if _scratch_count("SEP_SCRATCH_WRAP_SCRATCH_WARM") - 1 != scratch_last:
            raise RuntimeError("cold and warm scratch banks differ in SCRATCH count")
        for label, blk, reg, value in (
            ("sep_scratch_wrap.scratch_cold.SCRATCH_0", cold, "SCRATCH_0_", 0x5C01_D000),
            (
                f"sep_scratch_wrap.scratch_cold.SCRATCH_{scratch_last}",
                cold,
                f"SCRATCH_{scratch_last}_",
                0x5C01_D0F7,
            ),
            ("sep_scratch_wrap.scratch_warm.SCRATCH_0", warm, "SCRATCH_0_", 0x5CA2_3000),
            (
                f"sep_scratch_wrap.scratch_warm.SCRATCH_{scratch_last}",
                warm,
                f"SCRATCH_{scratch_last}_",
                0x5CA2_30F7,
            ),
        ):
            self.live.append(LiveWord(label, blk.addr(reg), value & blk.mask32(reg)))

        for addr, note in (
            (ap_end, "first word past the AP output-remap array"),
            (STEE_BASE - 4, "last word before the STEE output-remap array"),
            (stee_end, "first word past the STEE output-remap array"),
            (remap_img + ALIAS_END, "alias-remap slot 0 REGION_END, one remap-group image up"),
            (OUTFILT_BASE - 4, "last word before the outbound filter array"),
            (out_img + FILTER_START_ADDR, "outbound filter slot 0 START_ADDR, one array image up"),
            (INFILT_BASE - 4, "last word before the inbound filter array"),
            (in_img + FILTER_START_ADDR, "inbound filter slot 0 START_ADDR, one array image up"),
            (cpu_base - 4, "last word before SEP CPU control"),
            (cpu_base + cpu_size, "first word past the SEP CPU control extent"),
            (self.cpu_img + nmi_off, "SEP_NMI_VEC, one SEP CPU control image up"),
            (cold_end, "cold scratch SCRATCH_0, one bank extent up"),
            (warm_base - 4, "last word before the warm scratch bank"),
            (warm_end, "warm scratch SCRATCH_0, one bank extent up"),
            (scratch_img - 4, "last word below one scratch-pair image up"),
            (scratch_img, "cold scratch SCRATCH_0, one scratch-pair image up"),
        ):
            for op in ("r", "w"):
                self.probes.append(Probe(g, addr, op, note))

    # --- reserved row above SEP CPU control --------------------------------
    def _build_reserved_row(self) -> None:
        # The SystemRDL memory map (hw/sys/sep/regs/gen/py/sep_memory_map.py)
        # marks everything from the end of the SEP CPU control aperture up to
        # the external IO bridge as one reserved row. Walk it one 64 KiB page at
        # a time, first and last word of each page. The row starts inside a page,
        # so the first step covers the part of that page the row owns.
        g = GROUP_RESERVED
        row_end = sym("SPI_CONTROLLER_REG_MAP_BASE_ADDR")
        first = self.cpu_img
        while first < row_end:
            last = (first | (PAGE - 1)) - 3
            for addr in (first, last):
                for op in ("r", "w"):
                    self.probes.append(Probe(g, addr, op, f"reserved page 0x{first:08x}"))
            first = last + 4

    # --- mailbox upper half ------------------------------------------------
    def _build_mailbox(self) -> None:
        g = GROUP_MBOX
        mb_base = sym("AXIL_MAILBOX_REG_MAP_BASE_ADDR")
        upper = mb_base + _pow2_ceil(block_size("AXIL_MAILBOX"))
        upper_end = ALIAS_BASE  # next RDL block after the reserved row
        n_in = indexed_block_count("AXIL_MAILBOX_INBOUND_MAILBOX")
        out0 = RegBlock("AXIL_MAILBOX_OUTBOUND_MAILBOX_0")
        in_last = RegBlock(f"AXIL_MAILBOX_INBOUND_MAILBOX_{n_in - 1}")
        in_last_off = sym(f"AXIL_MAILBOX_INBOUND_MAILBOX_{n_in - 1}_REG_MAP_BASE_ADDR") - mb_base
        wirqt = out0.offset("WIRQT")
        rirqt = out0.offset("RIRQT")
        status = out0.offset("STATUS")
        # A threshold at or above MailboxDepth reads back as MailboxDepth - 1
        # (axil_mailbox.rdl WIRQT / RIRQT), so each value stays below the depth
        # and reads back as written.
        thresholds = (5, 3, 6)
        assert all(0 < t < mailbox_depth() - 1 for t in thresholds)
        self.live.extend(
            (
                LiveWord("outbound_mailbox[0].WIRQT", out0.addr("WIRQT"), thresholds[0]),
                LiveWord("outbound_mailbox[0].RIRQT", out0.addr("RIRQT"), thresholds[1]),
                LiveWord(
                    f"inbound_mailbox[{n_in - 1}].WIRQT",
                    in_last.addr("WIRQT"),
                    thresholds[2],
                ),
            )
        )
        # Every mailbox STATUS, snapshot only: a write that aliases onto any
        # WRITE_DATA pushes that FIFO and moves its STATUS.
        n_out = indexed_block_count("AXIL_MAILBOX_OUTBOUND_MAILBOX")
        for kind, n in (("OUTBOUND", n_out), ("INBOUND", n_in)):
            for i in range(n):
                blk = RegBlock(f"AXIL_MAILBOX_{kind}_MAILBOX_{i}")
                self.live.append(
                    LiveWord(f"{kind.lower()}_mailbox[{i}].STATUS", blk.addr("STATUS"))
                )
        # The mailbox row ends at the end of its aperture, past the mailbox extent;
        # the map states its own response for that span.
        mb_end = mb_base + block_size("AXIL_MAILBOX")
        row_last = sep_map_row(mb_end).end + 1 - 4
        self.mbox_past = mb_end
        self.mbox_live = out0.addr("WIRQT")
        for addr, ops, note in (
            (mb_end, ("r", "w"), "first word past the mailbox extent"),
            (row_last, ("r", "w"), "last word of the mailbox row"),
            (upper, ("r", "w"), "outbound mailbox 0 WRITE_DATA, one mailbox image up"),
            (upper + wirqt, ("r", "w"), "outbound mailbox 0 WIRQT, one mailbox image up"),
            (upper + rirqt, ("r", "w"), "outbound mailbox 0 RIRQT, one mailbox image up"),
            (upper + status, ("r",), "outbound mailbox 0 STATUS, one mailbox image up"),
            (
                upper + in_last_off + wirqt,
                ("r", "w"),
                f"inbound mailbox {n_in - 1} WIRQT, one mailbox image up",
            ),
            (upper + (upper_end - upper) // 2, ("r", "w"), "middle of the reserved row"),
            (upper_end - 4, ("r", "w"), "last word of the reserved row"),
        ):
            for op in ops:
                self.probes.append(Probe(g, addr, op, note))

    # --- eFuse siblings ----------------------------------------------------
    def _build_efuse(self) -> None:
        ctrl_base = sym("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_REG_MAP_BASE_ADDR")
        ctrl_end = ctrl_base + block_size("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL")
        mmr_base = sym("SEP_EFUSE_WRAP_EFUSE_MMR_REG_MAP_BASE_ADDR")
        mmr_end = mmr_base + block_size("SEP_EFUSE_WRAP_EFUSE_MMR")
        # The two siblings sit in equal windows in the generated map, so the
        # spacing of their bases is the window size of each.
        window = mmr_base - ctrl_base
        rto = EFUSE_INTERFACE_CTRL.offset("EFUSE_READ_REQ_TIMEOUT")
        tok0 = EFUSE_MMR.offset("RMA_SIP_TOKEN_I_0_")
        tok_last = EFUSE_MMR.offset("SEC_DISABLE_TOKEN_I_7_")
        self.live.extend(
            (
                LiveWord(
                    "efuse_interface_ctrl.EFUSE_READ_REQ_TIMEOUT",
                    EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_REQ_TIMEOUT"),
                    0x0246_8ACE & EFUSE_INTERFACE_CTRL.mask32("EFUSE_READ_REQ_TIMEOUT"),
                ),
                LiveWord(
                    "efuse_interface_ctrl.EFUSE_PROGRAM_REQ_TIMEOUT",
                    EFUSE_INTERFACE_CTRL.addr("EFUSE_PROGRAM_REQ_TIMEOUT"),
                    0x0135_79BC & EFUSE_INTERFACE_CTRL.mask32("EFUSE_PROGRAM_REQ_TIMEOUT"),
                ),
                LiveWord(
                    "efuse_mmr.RMA_SIP_TOKEN_I[0]",
                    mmr_base + tok0,
                    0xC0FF_EE11 & EFUSE_MMR.mask32("RMA_TOKEN_I"),
                ),
                LiveWord(
                    "efuse_mmr.SEC_DISABLE_TOKEN_I[7]",
                    mmr_base + tok_last,
                    0x7E57_0B1D & EFUSE_MMR.mask32("SEC_DISABLE_TOKEN_I"),
                ),
                LiveWord("efuse_mmr.TOKEN_MATCH_FAULT", TOKEN_MATCH_FAULT),
            )
        )
        # The map states a refusal for every word of each sibling's window past
        # its registers. An image probe is a live word plus the next power of two
        # at or above the extent, inside that window: a decoder that drops the
        # address bits above the extent returns the live word there.
        ctrl_img = _pow2_ceil(block_size("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL"))
        mmr_img = _pow2_ceil(block_size("SEP_EFUSE_WRAP_EFUSE_MMR"))
        # The map states one read word past this extent. Probe both 32-bit lanes of
        # the 64-bit bus: the first word past the extent, and the first word past
        # it with the other value of address bit 2.
        ctrl_other = ctrl_end + 4
        for addr, note in (
            (ctrl_end, "first word past the efuse_interface_ctrl extent"),
            (ctrl_other, "second word past the efuse_interface_ctrl extent (other bus lane)"),
            (ctrl_base + ctrl_img + rto, "EFUSE_READ_REQ_TIMEOUT, one extent image up"),
            (ctrl_base + window // 2 + rto, "EFUSE_READ_REQ_TIMEOUT, half a window up"),
            (ctrl_base + window - 4, "last word of the efuse_interface_ctrl window"),
        ):
            for op in ("r", "w"):
                self.probes.append(Probe(GROUP_EFUSE_CTRL, addr, op, note))
        # The token window past the efuse_mmr extent, 0x1093_0474 to 0x1093_07FF,
        # answers SLVERR with read data 0x0 (hw/sys/sep/doc/otp_fuse_controller.adoc:51-52,
        # the MMR block past its last register; doc/trm/src/memory_map.adoc:139);
        # expected_unbacked() reads it from the "past efuse_mmr registers" hole
        # response of the generated memory map.
        for addr, note in (
            (mmr_end, "first word past the efuse_mmr extent (after TOKEN_MATCH_FAULT)"),
            (mmr_base + mmr_img + tok0, "RMA_SIP_TOKEN_I[0], one extent image up"),
            (mmr_base + window // 2 + tok_last, "SEC_DISABLE_TOKEN_I[7], half a window up"),
            (mmr_base + window - 4, "last word of the efuse_mmr window"),
        ):
            for op in ("r", "w"):
                self.probes.append(Probe(GROUP_EFUSE_MMR, addr, op, note))
        self.mmr_end = mmr_end

    # --- SPI host past its extent ---------------------------------------
    def _build_spi(self) -> None:
        spi = RegBlock("SPI_CONTROLLER")
        base = sym("SPI_CONTROLLER_REG_MAP_BASE_ADDR")
        end = base + block_size("SPI_CONTROLLER")
        aperture = sep_map_row(base).end + 1 - base
        csid = spi.offset("CSID")
        configopts = spi.offset("CONFIGOPTS")
        # CSID only selects a chip select when a command is issued, and this leaf
        # issues none, so a distinct value there has no side effect.
        self.live.extend(
            (
                LiveWord("spi_controller.CSID", spi.addr("CSID"), 0x0000_5A5A & spi.mask32("CSID")),
                LiveWord("spi_controller.CONFIGOPTS", spi.addr("CONFIGOPTS")),
            )
        )
        self.spi_note_words = {end, end + 4}
        img = _pow2_ceil(block_size("SPI_CONTROLLER"))
        for addr, note in (
            (end, "first word past the spi_controller extent"),
            (end + 4, "second word past the spi_controller extent (other bus lane)"),
            (base + img + csid, "CSID, one extent image up"),
            (base + aperture // 2 + configopts, "CONFIGOPTS, half an aperture up"),
            (base + aperture - 4, "last word of the spi_controller aperture"),
        ):
            for op in ("r", "w"):
                self.probes.append(Probe(GROUP_SPI, addr, op, note))

    # --- holes inside an extent ------------------------------------------
    def _build_inextent(self) -> None:
        # The mailbox word between two sub-blocks answers the mailbox wrapper
        # gap response (ocah_gap_resp,
        # hw/ip/axi_lite_mailbox_unit/regs/axil_mailbox_sep_wrap.rdl:35,
        # SLVERR, 0x0 / SLVERR). The SEP CPU control word answers the SEP hole
        # response (ocah_hole_resp, hw/sys/sep/regs/include/sep_memory_map.rdl:16,
        # OKAY, 0x0 / OKAY). Each word is read, written with PROBE_WDATA and
        # read again; the second read shows the write was discarded. Each unit
        # is probed on both 32-bit lanes of the bus.
        g = GROUP_INEXTENT
        out0 = "AXIL_MAILBOX_OUTBOUND_MAILBOX_0"
        out0_end = sym(f"{out0}_REG_MAP_BASE_ADDR") + block_size(out0)
        in0_base = sym("AXIL_MAILBOX_INBOUND_MAILBOX_0_REG_MAP_BASE_ADDR")
        clr = SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_CLEAR")
        clr_end = clr + register_fields(clr)[0] // 8
        ver = SEP_CPU_CTRL.addr("SEP_VERSION_ID")
        for addr, note in (
            (out0_end, "first word past outbound mailbox 0, before inbound mailbox 0"),
            (in0_base - 4, "last word before inbound mailbox 0 (other bus lane)"),
            (clr_end, "first word past PERIPH_BUS_ERR_CLEAR"),
            (ver - 4, "last word before SEP_VERSION_ID (other bus lane)"),
        ):
            for op in ("r", "w", "r"):
                self.probes.append(Probe(g, addr, op, note))
        # Offset 0 of SEP CPU control lies below its first register,
        # CLOCK_GATE_CTRL. hw/sys/sep/regs/include/sep_memory_map.rdl:16
        # states the hole response (OKAY, 0x0 / OKAY). The leaf grades it as
        # CHK-CPU-CTRL-BASE-CODE outside the graded walk.
        self.cpu_ctrl_base = sym("SEP_CPU_CTRL_REG_MAP_BASE_ADDR")

    def _self_check(self) -> None:
        backed = {
            a + 4 * i for a, width, _f in iter_register_fields() for i in range(max(1, width // 32))
        }
        for p in self.probes:
            e = self.expect[(p.addr, p.op)] = expected_unbacked(p.addr, p.op)
            if e.latch and p.addr not in self.spi_note_words:
                raise RuntimeError(f"{_probe_desc(p)}: the map states it also latches {e.latch}")
            if p.group == GROUP_INEXTENT:
                if e.column != "Hole in Extent" or p.addr in backed:
                    raise RuntimeError(
                        f"{_probe_desc(p)}: map column {e.column} ({e.row}), register-backed "
                        f"{p.addr in backed}; the group needs an unbacked word inside an extent"
                    )
                if p.op == "r" and e.rdata != 0:
                    raise RuntimeError(
                        f"{_probe_desc(p)}: the map states read data 0x{e.rdata:08x}"
                    )
                continue
            if e.resp == RESP_OKAY:
                raise RuntimeError(
                    f"{p.group} probe {p.op} 0x{p.addr:08x} ({p.note}): the map states "
                    f"OKAY ({e.row}, {e.column}), so it is not a refusal point"
                )
        for t in self.tails:
            for op in ("r", "w"):
                e = expected_unbacked(t.addr, op)
                ok_zero = e.resp == RESP_OKAY and not e.rdata
                if t.in_extent != ok_zero:
                    where = "inside" if t.in_extent else "past"
                    raise RuntimeError(
                        f"{t.label} {op} 0x{t.addr:08x} is {where} the RDL allocation but the "
                        f"map states {e.cell!r} ({e.row}, {e.column})"
                    )
                self.expect[(t.addr, op)] = e
        addrs = [w.addr for w in self.live]
        if len(addrs) != len(set(addrs)):
            raise RuntimeError("a live word is listed twice")
        self.unreset = frozenset(a for a in addrs if word_has_unreset_field(a))
        for w in self.live:
            if w.addr in self.unreset and w.value is None:
                raise RuntimeError(
                    f"{w.name} 0x{w.addr:08x}: a field has no RDL reset, so a "
                    "snapshot-only read of it has no defined value"
                )
        values = [w.value for w in self.live if w.value is not None]
        if any(v == 0 for v in values) or len(values) != len(set(values)):
            raise RuntimeError(
                "programmed live values must be non-zero and distinct, or a read "
                "alias cannot be told from a refusal"
            )
        for w in self.live:
            if w.value is not None and (w.value ^ PROBE_WDATA) == 0:
                raise RuntimeError(f"{w.name}: probe data equals the programmed value")
        live = set(addrs)
        for p in self.probes:
            if p.addr in live:
                raise RuntimeError(f"probe 0x{p.addr:08x} ({p.note}) is a live word")
        for g in (*REFUSE_GROUPS, GROUP_INEXTENT):
            ops = {p.op for p in self.probes if p.group == g}
            if ops != {"r", "w"}:
                raise RuntimeError(f"{g}: both channels must be probed, got {sorted(ops)}")
        hole_units = {sep_map_row(p.addr).unit for p in self.probes if p.group == GROUP_INEXTENT}
        if len(hole_units) != 2:
            raise RuntimeError(f"{GROUP_INEXTENT}: two units must be probed, got {hole_units}")
        for unit in hole_units:
            lanes = {
                p.addr & 0x4
                for p in self.probes
                if p.group == GROUP_INEXTENT and p.op == "r" and sep_map_row(p.addr).unit == unit
            }
            if lanes != {0, 4}:
                raise RuntimeError(f"{GROUP_INEXTENT} {unit}: reads must cover both bus lanes")
        for p in self.probes:
            if p.group != GROUP_INEXTENT or p.op != "w":
                continue
            later = self.probes[self.probes.index(p) + 1 :]
            if not any(q.addr == p.addr and q.op == "r" for q in later):
                raise RuntimeError(f"{_probe_desc(p)}: no read follows the write")
        watched = {reaches_syscsr(p.addr) for p in self.probes if p.group in LITE_WATCHED}
        if watched != {False, True}:
            raise RuntimeError(
                "the watched probes must include words inside and outside the system CSR pages"
            )
        for g in (GROUP_EFUSE_CTRL, GROUP_SPI):
            lanes = {p.addr & 0x4 for p in self.probes if p.group == g and p.op == "r"}
            if lanes != {0, 4}:
                raise RuntimeError(f"{g}: reads must cover both 32-bit lanes of the bus")
        # TOKEN_MATCH_FAULT is the last word the RDL gives the token MMR.
        if TOKEN_MATCH_FAULT + 4 != self.mmr_end:
            raise RuntimeError(
                f"TOKEN_MATCH_FAULT 0x{TOKEN_MATCH_FAULT:08x} is not the last word of "
                f"the efuse_mmr extent (ends 0x{self.mmr_end - 1:08x})"
            )
        self._build_lsu_sources()
        self._build_admit()

    def _build_lsu_sources(self) -> None:
        """``lsu_source[(addr, op)]``: the spec text that grades the cell on the CPU-LSU path.

        A cell with no such text stops the build. A cell in the peripheral crossbar's
        DECERR span must be DECERR in the map, or the map and fabric.adoc
        disagree and the leaf refuses to build.
        """
        groups = {p.addr: p.group for p in self.probes}
        self.lsu_source: dict[tuple[int, str], str] = {}
        lo, hi = PERIPH_DECERR_SPAN
        for (addr, op), e in self.expect.items():
            src = lsu_spec_source(addr, e, groups.get(addr))
            if src is None:
                raise RuntimeError(
                    f"{op} 0x{addr:08x}: no spec text states {e.cell!r} ({e.row}, "
                    f"{e.column}) for the CPU-LSU path"
                )
            if lo <= addr <= hi and not reaches_syscsr(addr) and e.resp != RESP_DECERR:
                raise RuntimeError(
                    f"{op} 0x{addr:08x}: fabric.adoc states DECERR, the map states "
                    f"{e.cell!r} ({e.row}, {e.column})"
                )
            self.lsu_source[(addr, op)] = src

    def _build_admit(self) -> None:
        """The window of ``ADMIT_ENTRY``: from its slot's programmed START_ADDR to the
        last probed word, every address below 0x4000_0000 (memory_map.adoc:115-117)."""
        start = next(
            w.value
            for w in self.live
            if w.addr == INFILT_BASE + ADMIT_ENTRY * FILTER_STRIDE + FILTER_START_ADDR
        )
        addrs = [p.addr for p in self.probes] + [t.addr for t in self.tails]
        addrs.append(self.cpu_ctrl_base)
        end = max(addrs) & ~0x7
        if start > min(addrs) or end >= 0x4000_0000:
            raise RuntimeError(
                f"inbound admit window 0x{start:08x}..0x{end | 0x7:08x} does not hold every "
                f"probe 0x{min(addrs):08x}..0x{max(addrs):08x} below 0x4000_0000"
            )
        self.admit_start = start
        self.admit_end = end

    @property
    def probe_watch(self) -> list[int]:
        """Words re-read after each probe write: every programmed word, plus the
        snapshot-only words outside the arrays. The remaining array slot words
        are covered by the tail walk and by the closing full compare."""
        in_arrays = {w for t in self.tails for w in t.neighbours}
        return [w.addr for w in self.live if w.value is not None or w.addr not in in_arrays]

    @property
    def programmed(self) -> list[LiveWord]:
        return [w for w in self.live if w.value is not None]

    def summary(self) -> str:
        per = " ".join(
            f"{g}={sum(1 for p in self.probes if p.group == g)}"
            for g in (*REFUSE_GROUPS, GROUP_INEXTENT)
        )
        n_in = sum(1 for t in self.tails if t.in_extent)
        return (
            f"inbound-admit=entry{ADMIT_ENTRY}:0x{self.admit_start:08x}.."
            f"0x{self.admit_end | 0x7:08x} "
            f"live={len(self.live)} programmed={len(self.programmed)} "
            f"no-rdl-reset={len(self.unreset)} "
            f"probes={len(self.probes)} [{per}] tails={len(self.tails)} "
            f"(in-extent={n_in}, past-extent={len(self.tails) - n_in})"
        )


def _probe_desc(p: Probe) -> str:
    """``group op 0xaddr (note)`` of a probe, for a config error."""
    return f"{p.group} probe {p.op} 0x{p.addr:08x} ({p.note})"


@dataclass
class ProbeResult:
    probe: Probe
    resp: int
    rdata: int
    timed_out: bool
    # Whether a system-CSR AXI-Lite handshake carried the probe's 8-byte word, and
    # the addresses of all handshakes there during the access: on the probe's own
    # address channel (AW of a write, AR of a read) and on the opposite one.
    lite_reached: bool | None = None
    lite_addrs: tuple[int, ...] = ()
    lite_other: tuple[int, ...] = ()
    ext_reached: bool | None = None
    # Handshakes at the ext initiator during the access at any address, on AR and AW
    # together, and their addresses on the own and on the opposite channel.
    ext_arrivals: int | None = None
    ext_addrs: tuple[int, ...] = ()
    ext_other: tuple[int, ...] = ()
    alias: str | None = None
    changed: tuple[str, ...] = ()


class SepUnmappedAccess:
    """Drive the probes and the live-word snapshot for the unmapped-access leaf."""

    def __init__(self, test, cfg: SepUnmappedCfg) -> None:
        self.test = test
        self.cfg = cfg
        self.log = test.logger
        self.snap: dict[int, int] = {}
        self.pre: dict[int, int] = {}
        self.names = {w.addr: w.name for w in cfg.live}
        self.decerr_reported = 0
        # DECERR reads the SMN inbound master reported.
        self.ext_decerr_reads = 0
        # Error-response reads, and how many of them the monitor lane-checked.
        self.err_reads = 0
        self.err_reads_lane_checked = 0
        # Negative-control address substitution: probe address -> issued address.
        self.redirect: dict[int, int] = {}
        self._admit_orig: dict[int, int] = {}

    async def access(
        self, op: str, addr: int, *, wdata: int = 0, may_refuse: bool, ext: bool = False
    ) -> tuple[int, int, bool]:
        """One 32-bit single. ``may_refuse`` grades the response here, not in the scoreboard.

        ``ext`` issues it on the SMN inbound master (m_axi) instead of the
        CPU-LSU splice. On the LSU a DECERR credit is armed around every such
        access and handed back unless a DECERR beat consumed it, the way the
        dead-space probe does it; the m_axi monitor does not fail on DECERR.
        """
        env = self.test.env
        mon = env.ext_axi_monitor if ext else env.axi_monitor
        axi_op = SepAxiOp.WRITE if op == "w" else SepAxiOp.READ
        kwargs = {}
        check_err_lanes = may_refuse and op == "r"
        if may_refuse and not ext:
            mon.arm_expected_decerr(1)
        if may_refuse:
            if op == "w":
                kwargs["allow_unverified_write_resp"] = True
            else:
                kwargs["allow_ungraded_read_resp"] = True
        seq = SepAxiAccessSeq(
            f"unmapped_{op}_0x{addr:08x}",
            op=axi_op,
            addr=addr,
            wdata=wdata,
            length=4,
            size=2,
            **kwargs,
        )
        checked0 = mon.r_beats_lane_checked
        if check_err_lanes:
            # Lane-check the read data of an error response for X/Z too, because
            # the caller grades that data.
            mon.open_error_rdata_window()
        try:
            if ext:
                await self.test.start_ext_seq(seq)
            else:
                await self.test.start_seq(seq)
        finally:
            if check_err_lanes:
                mon.close_error_rdata_window()
        if check_err_lanes and not seq.timed_out and seq.resp_code != RESP_OKAY:
            self.err_reads += 1
            if mon.r_beats_lane_checked > checked0:
                self.err_reads_lane_checked += 1
        if ext:
            if op == "r" and not seq.timed_out and seq.resp_code == RESP_DECERR:
                self.ext_decerr_reads += 1
        elif may_refuse:
            if seq.timed_out or seq.resp_code != RESP_DECERR:
                mon.release_expected_decerr(1)
            else:
                self.decerr_reported += 1
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF, seq.timed_out

    def _admit_words(self) -> tuple[int, int, int, int]:
        """START_ADDR hi, END_ADDR lo and hi, FILTER_CONFIG lo of ``ADMIT_ENTRY``."""
        slot = INFILT_BASE + ADMIT_ENTRY * FILTER_STRIDE
        return (
            slot + FILTER_START_ADDR + 4,
            slot + FILTER_END_ADDR,
            slot + FILTER_END_ADDR + 4,
            slot + FILTER_CONFIG,
        )

    async def open_inbound(self) -> list[str]:
        """Admit the SMN inbound master to every probe through ``ADMIT_ENTRY``.

        The entry is programmed from the CPU-LSU splice. Its START_ADDR keeps
        the slot's programmed live value. The words it changes are re-read and
        the snapshot takes their new values, so a probe write that moves one is
        still seen. Returns CTRL-MISSING reasons: the entry must read back
        enabled with read and write allowed and the programmed END_ADDR, a
        programmed system-CSR word must read back its value through m_axi, and
        every higher-priority entry (0 to ``ADMIT_ENTRY`` - 1; the lowest
        matching entry wins) must read back disabled or with a range that does
        not overlap the window.
        """
        cfg = self.cfg
        words = self._admit_words()
        self._admit_orig = {a: self.snap[a] for a in words if a in self.snap}
        # allow_ns matches the m_axi default AxPROT (non-secure); src_id 0 matches all.
        cfg_word = F_ENTRY_ENABLED | F_ALLOW_NS | F_READ_ALLOWED | F_WRITE_ALLOWED
        fails: list[str] = []
        for addr, data in zip(words, (0, cfg.admit_end, 0, cfg_word)):
            resp, _d, to = await self.access("w", addr, wdata=data, may_refuse=False)
            if to or resp != RESP_OKAY:
                fails.append(f"admit word 0x{addr:08x} write resp={resp} timed_out={to}")
        for addr in words:
            resp, val, to = await self.access("r", addr, may_refuse=False)
            if to or resp != RESP_OKAY:
                fails.append(f"admit word 0x{addr:08x} read resp={resp} timed_out={to}")
                continue
            if addr in self.snap:
                self.snap[addr] = val
            if addr == words[1] and (val & ~0x7) != cfg.admit_end:
                fails.append(f"END_ADDR read 0x{val:08x}, programmed 0x{cfg.admit_end:08x}")
            if addr == words[3] and (val & cfg_word) != cfg_word:
                fails.append(f"FILTER_CONFIG read 0x{val:08x}, programmed 0x{cfg_word:08x}")
        win_lo, win_hi = cfg.admit_start, cfg.admit_end | 0x7
        shadow: list[str] = []
        for e in range(ADMIT_ENTRY):
            slot = INFILT_BASE + e * FILTER_STRIDE
            got: dict[int, int] = {}
            for off in (
                FILTER_CONFIG,
                FILTER_START_ADDR,
                FILTER_START_ADDR + 4,
                FILTER_END_ADDR,
                FILTER_END_ADDR + 4,
            ):
                r, v, t = await self.access("r", slot + off, may_refuse=False)
                if t or r != RESP_OKAY:
                    fails.append(f"entry {e} word +0x{off:02x} read resp={r} timed_out={t}")
                    break
                got[off] = v
            if len(got) < 5 or not got[FILTER_CONFIG] & F_ENTRY_ENABLED:
                continue
            lo = (got[FILTER_START_ADDR] | got[FILTER_START_ADDR + 4] << 32) & ~0x7
            hi = (got[FILTER_END_ADDR] | got[FILTER_END_ADDR + 4] << 32) | 0x7
            shadow.append(f"{e}:0x{lo:x}..0x{hi:x}")
            if lo <= win_hi and hi >= win_lo:
                fails.append(
                    f"entry {e} is enabled (FILTER_CONFIG 0x{got[FILTER_CONFIG]:08x}) on "
                    f"0x{lo:x}..0x{hi:x}, which overlaps the admit window and takes priority"
                )
        w = cfg.lite_ctrl
        resp, val, to = await self.access("r", w.addr, may_refuse=True, ext=True)
        if to or resp != RESP_OKAY or val != w.value:
            fails.append(
                f"m_axi read of {w.name} 0x{w.addr:08x} answered resp={RESP_NAME.get(resp, resp)} "
                f"rdata=0x{val:08x} timed_out={to}; programmed 0x{w.value:08x}"
            )
        self.log.info(
            "CTRL-UNMAPPED-INBOUND-ADMIT %s: entry %d admits m_axi r+w on 0x%08x..0x%08x; "
            "m_axi read of %s answered resp=%s rdata=0x%08x; enabled higher-priority "
            "entries, none overlapping: [%s]",
            "PASS" if not fails else "FAIL",
            ADMIT_ENTRY,
            win_lo,
            win_hi,
            w.name,
            RESP_NAME.get(resp, resp),
            val,
            " ".join(shadow),
        )
        return fails

    async def close_inbound(self) -> None:
        """Write the pre-test words of ``ADMIT_ENTRY`` back, FILTER_CONFIG first,
        and return their snapshot to those values."""
        for addr in reversed(self._admit_words()):
            if addr in self._admit_orig:
                await self.access("w", addr, wdata=self._admit_orig[addr], may_refuse=False)
                self.snap[addr] = self._admit_orig[addr]

    async def lite_control(self) -> list[str]:
        """Watch one write and one read of a programmed system-CSR word.

        Each must show its handshake at the system-CSR AXI-Lite port, so a
        watcher that sees nothing cannot pass CHK-SYSCSR-HOLE-DECODE. The write
        carries the word's programmed value, so the snapshot holds.
        """
        w = self.cfg.lite_ctrl
        fails: list[str] = []
        for op in ("w", "r"):
            task, lite = self.test.watch_sys_csr_lite(write=op == "w")
            try:
                resp, _d, to = await self.access(op, w.addr, wdata=w.value, may_refuse=False)
            finally:
                task.kill()
            where = f"control {op} {w.name} 0x{w.addr:08x}"
            if to or resp != RESP_OKAY:
                fails.append(f"{where} resp={resp} timed_out={to}")
            elif not any((a & ~0x7) == (w.addr & ~0x7) for a in lite):
                fails.append(f"{where} was not seen at the system-CSR AXI-Lite port")
        return fails

    async def ext_control(self) -> list[str]:
        """Watch one write and one read of ``EXT_LOOPBACK_CTRL``.

        Each must show its handshake at the local crossbar's ext initiator, so a
        watcher that sees nothing cannot pass CHK-SYS-RESERVED-NO-LOOPBACK. The
        response is not graded: the contract here is the route only.
        """
        fails: list[str] = []
        for op in ("w", "r"):
            task, ext = self.test.watch_xbar_ext_in(write=op == "w")
            try:
                resp, _d, to = await self.access(
                    op, EXT_LOOPBACK_CTRL, wdata=PROBE_WDATA, may_refuse=True
                )
            finally:
                task.kill()
            where = f"control {op} 0x{EXT_LOOPBACK_CTRL:08x}"
            self.log.info(
                "INFO-UNMAPPED-EXT-CONTROL: %s resp=%s timed_out=%s; %d handshake(s) at the ext initiator",
                where,
                RESP_NAME.get(resp, resp),
                to,
                len(ext),
            )
            if to:
                fails.append(f"{where} timed out")
            elif not any((a & ~0x7) == (EXT_LOOPBACK_CTRL & ~0x7) for a in ext):
                fails.append(f"{where} was not seen at the local crossbar's ext initiator")
        return fails

    async def program_live(self) -> list[str]:
        """Write every programmed word, then snapshot every live word.

        A word with an RDL reset is read first, for the restore. A word in
        ``cfg.unreset`` is written with no read before it.

        Returns failure strings. A programmed word must read back its value
        exactly and with OKAY; a snapshot-only word must read OKAY.
        """
        fails: list[str] = []
        reached: set[int] = set()
        for w in self.cfg.live:
            if w.addr in self.cfg.unreset:
                self.log.info(
                    "INFO-UNMAPPED-LIVE: %s 0x%08x has a field with no RDL reset; it is "
                    "written before its first read and is not restored",
                    w.name,
                    w.addr,
                )
            else:
                resp, val, to = await self.access("r", w.addr, may_refuse=False)
                if to or resp != RESP_OKAY:
                    fails.append(f"{w.name} 0x{w.addr:08x} pre-read resp={resp} timed_out={to}")
                    continue
                self.pre[w.addr] = val
            if w.value is not None:
                resp, _d, to = await self.access("w", w.addr, wdata=w.value, may_refuse=False)
                if to or resp != RESP_OKAY:
                    fails.append(f"{w.name} 0x{w.addr:08x} write resp={resp} timed_out={to}")
                    continue
            reached.add(w.addr)
        for w in self.cfg.live:
            if w.addr not in reached:
                continue
            resp, val, to = await self.access("r", w.addr, may_refuse=False)
            if to or resp != RESP_OKAY:
                fails.append(f"{w.name} 0x{w.addr:08x} read-back resp={resp} timed_out={to}")
                continue
            if w.value is not None and val != w.value:
                fails.append(
                    f"{w.name} 0x{w.addr:08x} read back 0x{val:08x}, programmed 0x{w.value:08x}"
                )
                continue
            self.snap[w.addr] = val
        return fails

    async def compare(self, addrs) -> list[str]:
        """Re-read ``addrs`` and name every word that moved or could not be read."""
        out: list[str] = []
        for addr in addrs:
            if addr not in self.snap:
                continue
            resp, val, to = await self.access("r", addr, may_refuse=False)
            name = self.names.get(addr, f"0x{addr:08x}")
            if to or resp != RESP_OKAY:
                out.append(f"{name} re-read resp={resp} timed_out={to}")
            elif val != self.snap[addr]:
                out.append(f"{name} 0x{self.snap[addr]:08x}->0x{val:08x}")
        return out

    def read_alias(self, rdata: int) -> str | None:
        """Name the programmed word whose value a read returned, if any."""
        for w in self.cfg.programmed:
            if self.snap.get(w.addr) == rdata:
                return w.name
        return None

    async def probe(self, p: Probe, *, ext: bool = False) -> ProbeResult:
        """Issue ``p`` and, for a watched group, record both address channels at both ports.

        The watch ends with the access, so it holds no handshake of the re-reads
        that follow a write probe.
        """
        watched = p.group in LITE_WATCHED
        watches = []
        if watched:
            own = p.op == "w"
            for watch in (self.test.watch_sys_csr_lite, self.test.watch_xbar_ext_in):
                watches += [watch(write=own), watch(write=not own)]
        try:
            addr = self.redirect.get(p.addr, p.addr)
            resp, rdata, to = await self.access(
                p.op, addr, wdata=PROBE_WDATA, may_refuse=True, ext=ext
            )
        finally:
            for task, _seen in watches:
                task.kill()
        res = ProbeResult(p, resp, rdata, to)
        if watched:
            res.lite_addrs, res.lite_other, res.ext_addrs, res.ext_other = (
                tuple(seen) for _task, seen in watches
            )
            res.lite_reached = any((a & ~0x7) == (p.addr & ~0x7) for a in res.lite_addrs)
            res.ext_arrivals = len(res.ext_addrs) + len(res.ext_other)
            res.ext_reached = bool(res.ext_addrs)
        if p.op == "r" and not to:
            res.alias = self.read_alias(rdata)
        if p.op == "w":
            res.changed = tuple(await self.compare(self.cfg.probe_watch))
        return res

    async def tail(
        self, t: TailWord, op: str, *, ext: bool = False
    ) -> tuple[int, int, bool, tuple[str, ...], tuple[int, int, bool] | None]:
        """One access to a tail word.

        After a write, re-read the words of this slot and of the next slot. After
        a write inside the array extent, also re-read the tail word itself and
        return that ``(resp, rdata, timed_out)``: the extent rule discards the
        write, so the re-read must answer OKAY with zero.
        """
        resp, rdata, to = await self.access(op, t.addr, wdata=PROBE_WDATA, may_refuse=True, ext=ext)
        changed: tuple[str, ...] = ()
        reread: tuple[int, int, bool] | None = None
        if op == "w":
            changed = tuple(await self.compare(t.neighbours))
            if t.in_extent:
                reread = await self.access("r", t.addr, may_refuse=True, ext=ext)
        return resp, rdata, to, changed, reread

    async def restore(self) -> None:
        """Write back the pre-test value of every programmed word that has one.

        A word in ``cfg.unreset`` has no pre-test value and is left as written.
        """
        for w in self.cfg.programmed:
            if w.addr in self.pre:
                await self.access("w", w.addr, wdata=self.pre[w.addr], may_refuse=False)
