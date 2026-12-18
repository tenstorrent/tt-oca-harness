# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP address-map classification for AXI response expectations.

``may_complete(addr)`` is true only when ``_MAP_ROWS`` (plus derived holes)
allocates that address. A reserved row, and a gap inside a coarse window
with no detailed row, must not return OKAY. The refusal flavour is unnamed.
"""

from __future__ import annotations

from dataclasses import dataclass

from sep_decode_resp import sep_map_row, sep_map_rows, sep_memory_map
from sep_reg_meta import indexed_block_count, sep_reg, sym

# A row at least this wide is a container the detailed rows carve up, not an
# allocation in its own right.
_COARSE_SPAN = 0x0100_0000

_RSV = "_RSV_"


@dataclass(frozen=True)
class SpecRegion:
    """One DV-owned memory-map row. ``end_addr`` is inclusive."""

    base: int
    end_addr: int
    unit: str
    desc: str

    @property
    def reserved(self) -> bool:
        return self.unit == _RSV

    def contains(self, addr: int) -> bool:
        return self.base <= addr <= self.end_addr


def _block_span(stem: str) -> tuple[int, int]:
    """(base, end_inclusive) of one generated register block or register array.

    ``stem`` names a ``<stem>_REG_MAP_BASE_ADDR`` / ``_SIZE`` pair in the
    generated SystemRDL export (``hw/sys/sep/regs/gen/py/sep_reg.py``), or an
    RDL array ``<stem>_0_`` ... ``<stem>_<n-1>_``. An array spans all ``n``
    elements at the array stride, so the padding after each element belongs to
    the array.
    """
    if hasattr(sep_reg, f"{stem}_REG_MAP_BASE_ADDR"):
        base = sym(f"{stem}_REG_MAP_BASE_ADDR")
        return base, base + sym(f"{stem}_REG_MAP_SIZE") - 1
    count = indexed_block_count(stem)
    base = sym(f"{stem}_0__REG_MAP_BASE_ADDR")
    if count == 1:
        return base, base + sym(f"{stem}_0__REG_MAP_SIZE") - 1
    stride = sym(f"{stem}_1__REG_MAP_BASE_ADDR") - base
    for k in range(count):
        if sym(f"{stem}_{k}__REG_MAP_BASE_ADDR") != base + k * stride:
            raise RuntimeError(f"{stem}: array element {k} is not at the array stride")
    return base, base + count * stride - 1


def _mem_span(stem: str) -> tuple[int, int]:
    """(base, end_inclusive) of a generated memory, ``<stem>_MEM_BASE_ADDR`` / ``_SIZE``."""
    base = sym(f"{stem}_MEM_BASE_ADDR")
    return base, base + sym(f"{stem}_MEM_SIZE") - 1


def _aperture(base_sym: str) -> tuple[int, int]:
    """(base, end_inclusive) of the memory-map row that starts at register symbol ``base_sym``.

    The base is the generated register export's value; the end is that row's
    aperture end in the generated memory map, which may lie past the decoded
    registers.
    """
    base = sym(base_sym)
    row = sep_map_row(base)
    if row.base != base:
        raise RuntimeError(f"{base_sym} 0x{base:08x} is not the start of map row {row.unit}")
    return row.base, row.end


def _map_label_span(label: str) -> tuple[int, int]:
    """(base, end_inclusive) of the generated memory-map row named ``label``."""
    rows = [r for r in sep_map_rows() if r.unit == label]
    if len(rows) != 1:
        raise RuntimeError(f"sep_memory_map.py: {len(rows)} rows named {label}")
    return rows[0].base, rows[0].end


_LOGICAL = "sep-cpu-logical"


def _gen_span(key: str, view: str = "sep-components") -> tuple[int, int]:
    """(base, end_inclusive) of the row ``key`` in a view of the generated memory map."""
    rows = [r for r in sep_memory_map.VIEWS[view]["rows"] if r["key"] == key]
    if len(rows) != 1:
        raise RuntimeError(f"sep_memory_map.py: {len(rows)} rows keyed {key} in {view}")
    return rows[0]["base"], rows[0]["end"]


def _reserved(key: str, view: str = "sep-components") -> tuple[int, int, str, str]:
    """The generated reserved row ``key`` as a refusal row."""
    return (*_gen_span(key, view), _RSV, "Reserved")


def _rdl_window_rows(
    base: int, end_addr: int, blocks: tuple[tuple[str, str, str], ...]
) -> tuple[tuple[int, int, str, str], ...]:
    """Rows for one memory-map window whose units are generated RDL blocks.

    Each block row spans that block's decoded extent in the register export.
    Every span inside [``base``, ``end_addr``] that no block owns is a reserved
    row: no RDL block claims it, so an access there must be refused.
    """
    spans = sorted((*_block_span(stem), unit, desc) for stem, unit, desc in blocks)
    rows: list[tuple[int, int, str, str]] = []
    cursor = base
    for lo, hi, unit, desc in spans:
        if lo < cursor or hi > end_addr:
            raise RuntimeError(
                f"{unit} 0x{lo:08x}-0x{hi:08x} overlaps a neighbour or leaves "
                f"window 0x{base:08x}-0x{end_addr:08x}"
            )
        if lo > cursor:
            rows.append((cursor, lo - 1, _RSV, "Reserved (no RDL block)"))
        rows.append((lo, hi, unit, desc))
        cursor = hi + 1
    if cursor <= end_addr:
        rows.append((cursor, end_addr, _RSV, "Reserved (no RDL block)"))
    return tuple(rows)


def _page_rows(stem: str, unit: str, desc: str) -> tuple[tuple[int, int, str, str], ...]:
    """Rows for a unit alone in its page: its decoded extent, then a reserved row.

    The page bounds are the unit's row in the generated memory map
    (``hw/sys/sep/regs/gen/py/sep_memory_map.py``).
    """
    page = sep_map_row(sym(f"{stem}_REG_MAP_BASE_ADDR"))
    return _rdl_window_rows(page.base, page.end, ((stem, unit, desc),))


# The dual scratch register banks, the OTP wrapper and the System Bus I/F blocks:
# each window holds several RDL blocks with reserved space between them, so its
# rows come from the export. The window bounds are the generated map rows.
_SRB_ROWS = _rdl_window_rows(
    *_gen_span("main:sep_scratch_wrap"),
    (
        ("SEP_SCRATCH_WRAP_SCRATCH_COLD", "SRB cold", "Cold-reset scratch register bank"),
        ("SEP_SCRATCH_WRAP_SCRATCH_WARM", "SRB warm", "Warm-reset scratch register bank"),
    ),
)
_OTP_ROWS = _rdl_window_rows(
    *_gen_span("main:sep_efuse_wrap"),
    (
        ("SEP_EFUSE_WRAP_SEP_EFUSE_MAP", "OTP shadow", "eFuse shadow map"),
        (
            "SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL",
            "OTP interface",
            "eFuse command and status registers",
        ),
        ("SEP_EFUSE_WRAP_EFUSE_MMR", "OTP MMR", "eFuse security-token registers"),
    ),
)


_SYS_ROWS = _rdl_window_rows(
    _gen_span("main:axil_mailbox")[0],
    _gen_span("main:sep_cpu_ctrl")[1],
    (
        ("AXIL_MAILBOX", "SYS mailbox", "Mailbox pairs"),
        (
            "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP",
            "SYS alias remap",
            "Local master alias remap",
        ),
        ("SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP", "SYS AP remap", "AP output remap"),
        ("SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP", "SYS STEE remap", "STEE output remap"),
        ("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", "SYS outbound filter", "Outbound filter control"),
        ("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", "SYS inbound filter", "Inbound filter control"),
        ("SEP_CPU_CTRL", "SYS CPU control", "SEP CPU control and interrupt registers"),
    ),
)

# From the SEP address map in hw/sys/sep/doc/memory_map.adoc (its layout is
# hw/sys/sep/regs/sep.rdl:54-167 and hw/sys/sep/regs/include/sep_cpu_logical.rdl:22-35,
# its aperture sizes hw/sys/sep/regs/include/sep_memory_map.rdl). Inclusive ends.
# Reserved rows use _RSV_.
# (base, end_inclusive, unit, desc)
_MAP_ROWS = (
    # Coarse CPU view, from the sep-cpu-logical view of the generated map.
    (
        *_gen_span("logical:external_region", _LOGICAL),
        "External",
        "External to chiplet, but not in SMU (SMC, DTP, etc).",
    ),
    (
        *_gen_span("logical:sep_local", _LOGICAL),
        "SEP Local",
        "SEP Local resources (DMA, Crypto, etc)",
    ),
    # memory_map.adoc gives SEP External an adopter-defined response, so the map
    # does not require a refusal there.
    (
        *_gen_span("logical:sep_external", _LOGICAL),
        "SEP External",
        "SEP external address map (eFuse SHIM control and execute-in-place window)",
    ),
    (*_gen_span("logical:smc", _LOGICAL), "SMC", "SMC Resources"),
    (*_gen_span("logical:smu", _LOGICAL), "SMU", "SMU Resources (DTP, etc)"),
    (
        *_gen_span("logical:sep_cpu_resources", _LOGICAL),
        "SEP CPU Resources",
        "EL2 Veer Resources (DCCM, ICCM, PIC)",
    ),
    (
        *_gen_span("logical:sep_local_alias", _LOGICAL),
        "SEP Local Alias",
        "Corresponds to 0x1000_0000 - 0x4000_0000",
    ),
    # CPU TCM detail.
    (*_mem_span("SEP_ICCM"), "ICCM", "Tightly Coupled Instruction SRAM"),
    (*_mem_span("SEP_DCCM"), "DCCM", "Tightly Coupled Data SRAM"),
    _reserved("reserved_C0060000", "sep-cpu-resources"),
    (*_aperture("PIC_REG_MAP_BASE_ADDR"), "PIC", "Interrupt controller for El2 CPU"),
    _reserved("reserved_C0088000", "sep-cpu-resources"),
    # SEP-local detail.
    (*_mem_span("SEP_SRAM"), "SRAM", "Scratch SRAM"),
    (*_mem_span("SEP_BOOT_ROM"), "ROM", "BL0 immutable instruction memory"),
    _reserved("reserved_10050000"),
    (*_aperture("SECURE_DMA_REG_MAP_BASE_ADDR"), "DMA", "DMA CSR"),
    (*_aperture("WDT_TIMER_REG_MAP_BASE_ADDR"), "WDT", "Watchdog Timer"),
    *_SRB_ROWS,
    *_page_rows(
        "SEP_RESET_CTRL",
        "RST_CTRL",
        "SEP Reset Controller (software reset for KM, the crypto accelerators and the TRNG)",
    ),
    _reserved("reserved_10804000"),
    (*_aperture("OTBN_REG_MAP_BASE_ADDR"), "OTBN", "Public Key processor memory and CSR"),
    _reserved("reserved_1090C000"),
    (*_aperture("AES_REG_MAP_BASE_ADDR"), "AES", "Block Cipher"),
    (*_aperture("HMAC_REG_MAP_BASE_ADDR"), "HMAC-SHA2", "Hash / MAC"),
    (*_aperture("KMAC_REG_MAP_BASE_ADDR"), "KMAC-SHA3", "Hash / MAC"),
    *_page_rows("EDN", "EDN", "Entropy Distribution Network"),
    *_page_rows("CSRNG", "CSRNG", "Deterministic Random Bit Generator"),
    (*_aperture("ENTROPY_SOURCE_REG_MAP_BASE_ADDR"), "ESRC", "Entropy Source"),
    (*_aperture("TRNG_REG_MAP_BASE_ADDR"), "TRNG", "External TRNG CSR passthrough"),
    (*_aperture("SEP_LIFECYCLE_CTRL_REG_MAP_BASE_ADDR"), "LC", "Life Cycle Controller"),
    _reserved("reserved_10919000"),
    (*_aperture("KM_MAILBOX_SEP_REG_MAP_BASE_ADDR"), "KM", "Key Manager"),
    _reserved("reserved_10921000"),
    *_OTP_ROWS,
    _reserved("reserved_10931000"),
    (
        *_aperture("ABR_REG_MAP_BASE_ADDR"),
        "ABR",
        "Adams Bridge post-quantum accelerator (ML-DSA-87 / ML-KEM-1024) CSR aperture",
    ),
    _reserved("reserved_1094D000"),
    (
        *_aperture("ENTROPY_POOL_REG_MAP_BASE_ADDR"),
        "EPOOL",
        "Entropy Pool FIFO (read-only drain; writes return SLVERR). Filled by native EDN.",
    ),
    _reserved("reserved_10951000"),
    *_SYS_ROWS,
    _reserved("reserved_10A32000"),
    *_page_rows("SPI_CONTROLLER", "SPI", "SPI Host"),
    (
        *_map_label_span("ap_region"),
        "AP Remap Region",
        "Write to this region to be routed to the AP remapper",
    ),
    (
        *_map_label_span("stee_region"),
        "STEE Remap Region",
        "Write to this region to be routed to the STEE remapper",
    ),
    _reserved("reserved_12000000"),
)


def spec_regions() -> tuple[SpecRegion, ...]:
    """Every allocation row, finest first."""
    rows = [SpecRegion(*row) for row in _MAP_ROWS]
    for r in rows:
        if r.end_addr < r.base:
            raise RuntimeError(
                f"memory-map row runs backwards: 0x{r.base:08x}-0x{r.end_addr:08x} ({r.unit})"
            )
    rows.extend(_hole_regions(rows))
    return tuple(sorted(rows, key=lambda r: (r.end_addr - r.base, r.base)))


def _hole_regions(rows: list[SpecRegion]) -> list[SpecRegion]:
    """A gap inside a coarse window with no detailed row is reserved.

    A reserved row of any width is a detailed row, so no hole repeats its span.
    """
    coarse = [r for r in rows if (r.end_addr - r.base) >= _COARSE_SPAN]
    holes: list[SpecRegion] = []
    for parent in coarse:
        inner = sorted(
            (
                r
                for r in rows
                if r is not parent
                and r.base >= parent.base
                and r.end_addr <= parent.end_addr
                and ((r.end_addr - r.base) < _COARSE_SPAN or r.reserved)
            ),
            key=lambda r: r.base,
        )
        if not inner:
            continue
        cursor = parent.base
        for r in inner:
            if r.base > cursor:
                holes.append(
                    SpecRegion(
                        cursor,
                        r.base - 1,
                        _RSV,
                        f"described by no detailed row inside {parent.unit}",
                    )
                )
            cursor = max(cursor, r.end_addr + 1)
        if cursor <= parent.end_addr:
            holes.append(
                SpecRegion(
                    cursor,
                    parent.end_addr,
                    _RSV,
                    f"described by no detailed row inside {parent.unit}",
                )
            )
    return holes


def region_of(addr: int, regions=None) -> SpecRegion | None:
    """The spec row covering ``addr``, or None when no row describes it."""
    for r in regions if regions is not None else spec_regions():
        if r.contains(addr):
            return r
    return None


def may_complete(addr: int, regions=None) -> bool:
    """True when the map allocates ``addr``. False: the fabric must refuse."""
    r = region_of(addr, regions)
    return r is not None and not r.reserved


def _selftest() -> None:
    regions = spec_regions()
    # Inside the SRB, OTP and SYS windows, no RDL block owns these spans
    # (hw/sys/sep/regs/gen/py/sep_reg.py bases and sizes), so none may complete.
    for lo, hi in (
        (0x1080_2040, 0x1080_207F),
        (0x1080_20C0, 0x1080_2FFF),
        (0x1093_0C00, 0x1093_FFFF),
        (0x10A1_0280, 0x10A1_02FF),
        (0x10A1_0380, 0x10A1_FFFF),
        (0x10A2_0400, 0x10A2_0FFF),
        (0x10A2_1200, 0x10A2_FFFF),
        (0x10A3_2000, 0x10A3_FFFF),
    ):
        for a in (lo, hi & ~0x3):
            assert not may_complete(a, regions), f"0x{a:08x} has no RDL block but reads allocated"
    for unit, stem in (
        ("SRB cold", "SEP_SCRATCH_WRAP_SCRATCH_COLD"),
        ("SRB warm", "SEP_SCRATCH_WRAP_SCRATCH_WARM"),
        ("OTP MMR", "SEP_EFUSE_WRAP_EFUSE_MMR"),
        ("SYS CPU control", "SEP_CPU_CTRL"),
    ):
        hit = region_of(sym(f"{stem}_REG_MAP_BASE_ADDR"), regions)
        assert hit is not None and hit.unit == unit, f"{stem} base -> {hit}"
    infilt = region_of(
        sym("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_15__REG_MAP_BASE_ADDR") + 0x18, regions
    )
    assert infilt is not None and infilt.unit == "SYS inbound filter", f"array padding -> {infilt}"
    assert len(regions) >= 25, f"only {len(regions)} memory-map rows after holes"

    assert may_complete(0x1080_0000, regions), "DMA CSR base read as unallocated"
    sram = region_of(0x1001_0000, regions)
    assert sram is not None and sram.unit == "SRAM", f"0x10010000 -> {sram}"
    # The SRAM row must span the generated SystemRDL memory, so a map edit that
    # shrinks or grows either side fails here instead of in the refuse walk.
    assert sram.base == sym("SEP_SRAM_MEM_BASE_ADDR"), f"{sram}"
    assert sram.end_addr + 1 - sram.base == sym("SEP_SRAM_MEM_SIZE"), f"{sram}"
    assert may_complete(0x1080_1FFF, regions), "WDT window top read as unallocated"
    assert not may_complete(0x1080_3008, regions), "reset-ctrl gap read as allocated"
    assert not may_complete(0x1092_1000, regions), "KM reserved gap read as allocated"
    for stem in ("EDN", "CSRNG", "SPI_CONTROLLER"):
        top = sym(f"{stem}_REG_MAP_BASE_ADDR") + sym(f"{stem}_REG_MAP_SIZE")
        assert may_complete(top - 4, regions), f"{stem} last register read as unallocated"
        assert not may_complete(top, regions), f"{stem} past-extent word read as allocated"
    assert not may_complete(0x10B0_1000, regions), "Reserved row past SPI read as allocated"
    assert not may_complete(0x10FF_0000, regions), "SEP-local hole read as allocated"

    dma = region_of(0x1080_0000, regions)
    assert dma is not None and dma.unit == "DMA", f"0x10800000 -> {dma}"
    assert dma.base == 0x1080_0000 and dma.end_addr == 0x1080_0FFF, f"{dma}"

    from sep_spec_tables import window

    alias = window("SEP Local Alias")
    hit = region_of(alias.base, regions)
    assert hit is not None and hit.unit == "SEP Local Alias"
    assert hit.base == alias.base and hit.end_addr == alias.end - 1
    for name in ("ABR", "EPOOL", "AP Remap Region", "STEE Remap Region"):
        w = window(name)
        hit = region_of(w.base, regions)
        assert hit is not None and hit.unit == name, f"{name} -> {hit}"
        assert hit.base == w.base and hit.end_addr == w.end, f"{name} {hit} vs {w}"


_selftest()
