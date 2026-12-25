# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Intra-block dead-space decode for sep_fabric_deadspace_decode_test.

Each block owns a memory-map window and populates only ``REG_MAP_SIZE``
of it. An access past that allocated size owns no register and must be
refused with the response the memory map sets. Truncating the address,
wrapping it onto a live register and answering OKAY is what this sequence
exists to catch.

Every probe outside the TRNG window is graded exactly against the cell the
generated memory map states for its word: the Past Extent cell of the block's
row (``hw/sys/sep/regs/include/sep_memory_map.rdl``,
``<unit>->ocah_past_extent_resp``), or the cell of the Reserved row between the
end of that row and the next block. A read answers the stated read code with
the stated ``rdata`` word, and a write answers the stated write code. The
values come from ``hw/sys/sep/regs/gen/py/sep_memory_map.py``, generated from
``sep.rdl`` and read through ``env/sep_decode_resp.py`` (``expected_unbacked``),
so no code or word is typed here. Where a Past Extent note states that the
block answers up to an offset with read data ``0xFFFFFFFF`` and latches a
bus-error flag (DMA, watchdog timer, AES, CSRNG, EDN, SPI controller), a word
in that span is graded against the note's read data; the flag it latches is
not graded here. Every probe goes through the CPU-LSU splice (``s_axi``,
``SepBaseTest.start_seq``).

Two windows also have the past-extent response in prose, and the window build
checks that the RDL agrees at the first word past any note's span:

* ABR: ``hw/sys/sep/doc/adams_bridge.adoc`` ("abr-aperture-decode") -- the ABR
  wrapper answers every access past the register map with SLVERR and read data
  ``0xBADCAB1E``.
* SPI controller: ``hw/sys/sep/doc/peripheral_subsystem.adoc`` -- ``sep_io``
  answers the rest of the SPI page with SLVERR and read data ``0xBADCAB1E``.

The TRNG window has no past-extent response in ``sep.rdl`` (see below); for it
the INFO-DEADSPACE-CODE line logs the code and read data of every probe, which
CHK-TRNG-UNOWNED grades.

Allocated size comes from the generated export (or the OT/IP header for
CSRNG / EDN / entropy_source). Window end is the next block's base, or the end
of the block's memory-map row where no block follows (KM mailbox, SPI
controller). RTL decode width is never the judge of legality.

Windows cover CSR blocks with unbacked space between their registers and the
window end (DMA, WDT, AES, OTBN, ABR, CSRNG, EDN, ESRC, KM mailbox,
lifecycle, SPI). The OTBN dead span is the Reserved row past its row. HMAC/KMAC
run up to the next block so they have no dead span here. Remap / filter arrays
and scratch are owned elsewhere for live programming. These tests grade the
past-extent cells of the other windows: reset control
(sep_fabric_row_response_matrix_test); eFuse interface control, eFuse token and
SEP CPU control (sep_unmapped_access_policy_test); the AXI-Lite mailbox
(sep_mailbox_access_error_inject_test, sep_unmapped_access_policy_test); the
entropy pool (sep_entropy_pool_aperture_test); the EL2 PIC
(sep_pic_reg_rand_test).

The TRNG window is forwarded whole to an adopter endpoint on
``ext_trng_axil``; SEP allocates no register in it. With no external TRNG
connected, as in the reference integration, no offset owns a register, and
``hw/sys/sep/doc/memory_map.adoc`` requires the access to be refused: a
single-beat read or write answers DECERR. The test grades that code per probe.
Its alias targets are the neighbouring ESRC registers, which an access
that drops address bit 12 reaches.

Known wrap offsets that alias onto live registers stay in the probe set
every seed. The seed adds further dead offsets. Do not shrink the set to
the addresses that already pass.

``SepCryptoIcBus`` drives the SMN-inbound master (``m_axi``) directly for the
crypto-interconnect accesses that only that master may issue: several
outstanding accesses with RREADY or BREADY held low, narrow transfers, and a
write whose W leads its AW.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_decode_resp import expected_unbacked, sep_map_row, sep_map_rows
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import AxiTimingProfile
from sep_reg_meta import (
    AES,
    block_size,
    iter_addrs,
    ot_reg_map_size,
    ot_reg_offsets,
    reg_hw_updating,
    reg_write_destructive,
    register_fields,
    sym,
)

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_irq_aggregator_seq import CSRNG_BASE, EDN_BASE

RESP_OKAY = 0
RESP_SLVERR = 2
RESP_DECERR = 3

# Specification of record for the response of every non-adopter dead word.
RDL_REF = "hw/sys/sep/regs/include/sep_memory_map.rdl (generated sep_memory_map.py)"

# Beats of every read and write burst.
BURST_BEATS = 4

# Data of the two issues of every write probe and write burst. The words are
# complementary, so a stored write differs from the snapshot of any read-write
# bit it lands on in one of the two issues, whatever that bit holds.
WRITE_PATTERNS = (0xFFFF_FFFF, 0x0000_0000)

# Watch-list names that pop a FIFO or fire a trigger. Snapshotting them
# is a side effect, so they are not part of the no-alias compare.
# `RDATA` covers the entropy_source auto-incrementing read ports (FIFO_RDATA,
# BIW_OBS_RDATA, NOISE_OBS_RDATA, all `onread: ruser`). snapshot() reads every
# watched address twice, so without this each FIFO is popped twice per run:
# the pointer advances, FIFO_STATUS.LEVEL drops, and an empty FIFO raises
# INTR_STATUS.FIFO_UNDERFLOW into whatever test runs next.
_WATCH_SKIP_SUFFIX = (
    "INTR_TEST",
    "ALERT_TEST",
    "TXDATA",
    "RXDATA",
    "WRITE_DATA",
    "READ_DATA",
    "RDATA",
    "GENBITS",
    "CMD",
    "CMD_REQ",
)


@dataclass(frozen=True)
class DeadWindow:
    """One block window: allocated registers vs the memory-map remainder."""

    name: str
    base: int
    window_end: int
    alloc: int
    watch: tuple[int, ...]
    # Watched addresses hardware may change on its own (sep_reg_meta.reg_hw_updating,
    # the same source the bit-bash reset walk uses). Excluded from the per-probe
    # change compare -- see probe(). They stay in the snapshot for the read-alias
    # compare, which does not care that they move.
    hw_updating: frozenset[int] = frozenset()
    # Watched addresses a sampled value cannot be written back to (woclr/woset).
    # restore() must skip them: on a woclr field every bit that read as 1 would be
    # CLEARED in the DUT, so the "restore" destroys the live status it claims to
    # put back.
    #
    # Populated for entropy_src, whose Python header carries generated
    # field-access metadata. For the other windows restore() writes back W1C
    # registers and clears them.
    write_destructive: frozenset[int] = frozenset()
    # The window is forwarded whole to an adopter endpoint and allocates no SEP
    # register. ``watch`` then holds the neighbouring registers an aliasing
    # access reaches, named by ``watch_from``, and the caller grades the code
    # of every probe.
    adopter: bool = False
    watch_from: str = ""
    # Past-extent response that a prose specification also states for this
    # window: the code on both channels and the read word, or None.
    # ``stated_ref`` names that file. The graded value is the sep.rdl one;
    # dead_windows() checks that they agree.
    stated_resp: int | None = None
    stated_rdata: int | None = None
    stated_ref: str = ""

    @property
    def store_visible(self) -> frozenset[int]:
        """Watched addresses on which a stored write can show.

        A 32-bit word qualifies when the generated register header gives it at least one
        ``read-write`` bit. A ``read-only`` field has no bus write path and a
        ``write-only`` field reads back nothing, so a word made only of those is
        compared but cannot show a store. A ``_SHADOWED`` register needs two
        subsequent writes to change its content (aes.hjson, ``CTRL_SHADOWED``),
        so one stored write cannot show there either.
        """
        return _store_visible(self.watch)

    def write_ignored(self, snap: dict[int, int]) -> frozenset[int]:
        """Watched registers whose writes the block ignores in the state the
        snapshot read shows.

        AES ignores writes to ``AES_IDLE_ONLY`` while ``STATUS.IDLE`` is 0. A
        ``STATUS`` left out of the snapshot does not show the unit idle.
        """
        if AES_STATUS_ADDR not in self.watch:
            return frozenset()
        status = snap.get(AES_STATUS_ADDR)
        if status is not None and (status >> AES_STATUS_IDLE) & 1:
            return frozenset()
        return AES_IDLE_ONLY

    def armed(self, snap: dict[int, int]) -> int:
        """Snapshot registers the change compare reads that can show a store."""
        ignored = self.write_ignored(snap)
        return sum(
            1
            for a in snap
            if a not in self.hw_updating and a in self.store_visible and a not in ignored
        )

    def burst_armed(
        self, start: int, snap: dict[int, int], alias_base: int | None = None
    ) -> list[tuple[int, int, str]]:
        """Beats of a ``BURST_BEATS`` burst at ``start`` that land on an armed
        single-write read-write register: ``(beat address, register address,
        name)``.

        The register is in the snapshot, not hardware-updating, has a read-write
        bit that a stored all-ones or all-zeros word moves from its snapshot
        value (``_word_store_mask``), and is not shadowed: a ``_SHADOWED``
        register needs two subsequent writes to change its content
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson``,
        ``CTRL_SHADOWED`` and ``CTRL_GCM_SHADOWED``). In
        a window with its own registers only a beat inside the extent counts. In
        the adopter window a beat counts at the register of the ``watch_from``
        window at ``alias_base`` with the same offset.
        """
        names = _reg_names()
        ignored = self.write_ignored(snap)
        out = []
        for i in range(BURST_BEATS):
            beat = start + 4 * i
            if self.adopter:
                if alias_base is None:
                    raise ValueError(f"{self.name}: adopter window needs alias_base")
                reg = alias_base + (beat - self.base)
            elif beat < self.dead_lo:
                reg = beat
            else:
                continue
            name = names.get(reg, "")
            if (
                reg in snap
                and reg not in self.hw_updating
                and reg not in ignored
                and not name.endswith("_SHADOWED")
                and _word_store_mask(reg, snap[reg])
            ):
                out.append((beat, reg, name))
        return out

    def rw_pattern(self, snap: dict[int, int]) -> tuple[int, int]:
        """Armed registers whose snapshot is all ones / all zeros on their RW bits."""
        ones = zeros = 0
        ignored = self.write_ignored(snap)
        for addr, val in snap.items():
            if addr in self.hw_updating or addr not in self.store_visible or addr in ignored:
                continue
            mask = _word_rw_mask(addr)
            ones += val & mask == mask
            zeros += val & mask == 0
        return ones, zeros

    @property
    def dead_lo(self) -> int:
        return self.base + self.alloc

    @property
    def dead_hi(self) -> int:
        return self.window_end


def _store_visible(watch: tuple[int, ...]) -> frozenset[int]:
    names = _reg_names()
    return frozenset(
        addr
        for addr in watch
        if _word_rw_mask(addr) and not names.get(addr, "").endswith("_SHADOWED")
    )


AES_STATUS_ADDR = AES.addr("STATUS")
AES_STATUS_IDLE = AES.field_lsb("STATUS", "idle")
# While STATUS.IDLE is 0 the AES unit ignores writes to these registers
# (vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson, IV,
# CTRL_SHADOWED and CTRL_GCM_SHADOWED).
AES_IDLE_ONLY: frozenset[int] = frozenset(
    [sym(f"AES_IV_{i}__REG_ADDR") for i in range(4)]
    + [AES.addr("CTRL_SHADOWED"), AES.addr("CTRL_GCM_SHADOWED")]
)


def _word_store_mask(addr: int, val: int) -> int:
    """Read-write bits of the word at ``addr``, holding ``val``, that a stored
    write of all ones or of all zeros changes.

    A bit with no write side effect, or a toggle bit, changes on one of the
    two words. A set bit (``oneToSet``, ``zeroToSet``) changes only from 0 and
    a clear bit (``oneToClear``, ``zeroToClear``) only from 1.
    """
    always = (
        _word_rw_mask(addr, plain=True)
        | _word_rw_mask(addr, "oneToToggle")
        | _word_rw_mask(addr, "zeroToToggle")
    )
    sets = _word_rw_mask(addr, "oneToSet") | _word_rw_mask(addr, "zeroToSet")
    clears = _word_rw_mask(addr, "oneToClear") | _word_rw_mask(addr, "zeroToClear")
    return always | (sets & ~val) | (clears & val)


def _word_rw_mask(addr: int, write_modifier: str | None = None, *, plain: bool = False) -> int:
    """Read-write bits of the watched 32-bit word at ``addr``.

    With ``write_modifier``, only the read-write bits whose write
    side effect is that value (``oneToClear`` for an RDL ``woclr``). With
    ``plain``, only the read-write bits with no write side effect.
    Word ``k`` of a register wider than 32 bits sits ``4 * k`` above the
    register address and holds its bits ``[32k+31:32k]``.
    """
    for word in range(addr // 4 + 1):
        try:
            width, fields = register_fields(addr - 4 * word)
        except KeyError:
            continue
        if 32 * word >= width:
            break
        rw = sum(
            f.mask
            for f in fields
            if f.access == "read-write"
            and (write_modifier is None or f.write_modifier == write_modifier)
            and not (plain and f.write_modifier is not None)
        )
        return (rw >> (32 * word)) & 0xFFFF_FFFF
    raise KeyError(f"0x{addr:08x} is not a word of a register in the generated header")


_REG_NAMES: dict[int, str] = {}


def _reg_names() -> dict[int, str]:
    """Generated register name of every register address."""
    if not _REG_NAMES:
        for _block, name, addr in iter_addrs():
            _REG_NAMES.setdefault(addr, name)
    return _REG_NAMES


def _watch_skip(name: str) -> bool:
    return any(name == s or name.endswith("_" + s) for s in _WATCH_SKIP_SUFFIX)


def _sep_watch(base: int, alloc: int) -> tuple[int, ...]:
    """Every 32-bit word of the allocated registers, so a store into the upper
    word of a 64-bit register shows in the change compare."""
    addrs = [
        addr + 4 * word
        for _block, name, addr in iter_addrs()
        if base <= addr < base + alloc and not _watch_skip(name)
        for word in range(max(register_fields(addr)[0] // 32, 1))
    ]
    return tuple(sorted(set(addrs)))


def _ot_watch(ip: str, base: int, alloc: int) -> tuple[int, ...]:
    addrs = [
        base + off for name, off in ot_reg_offsets(ip) if off < alloc and not _watch_skip(name)
    ]
    return tuple(sorted(set(addrs)))


def _ot_named(ip: str, base: int, alloc: int, names) -> frozenset[int]:
    """Watched addresses of an OT block whose register name is in ``names``."""
    return frozenset(
        base + off
        for name, off in ot_reg_offsets(ip)
        if off < alloc and not _watch_skip(name) and name in names
    )


_ABR = sym("ABR_REG_MAP_BASE_ADDR")

# The crypto region, OTBN through ABR (hw/sys/sep/doc/memory_map.adoc,
# "Single-Beat Register Access"). hw/sys/sep/doc/crypto.adoc,
# "Single-Beat Access Only": the sep_crypto demux answers every access whose
# AxLEN is non-zero with DECERR on every beat, and no beat reaches an
# accelerator. A burst into any other register region is outside the
# specification, so no burst contract exists there.
CRYPTO_LO = sym("OTBN_REG_MAP_BASE_ADDR")
CRYPTO_HI = sep_map_row(_ABR).end + 1


def in_crypto_region(addr: int) -> bool:
    return CRYPTO_LO <= addr < CRYPTO_HI


def graded_dead(win, exp) -> bool:
    """True when ``exp`` is a cell the dead span of ``win`` may hold: the Past
    Extent of the block's own row, or a Reserved row."""
    if exp.row == "Reserved":
        return True
    return exp.column == "Past Extent" and exp.row == sep_map_row(win.base).unit


def dead_windows() -> tuple[DeadWindow, ...]:
    """Source-derived windows. Allocated size is never the RTL truncate width.

    Raises if a word of a non-adopter window's dead span is neither in the
    Past Extent of its sep.rdl row nor in a Reserved row, or if a prose-stated
    response disagrees with the RDL one.
    """
    windows = _dead_windows()
    for win in windows:
        if win.adopter or win.dead_lo >= win.dead_hi:
            continue
        # The Past Extent of a row is contiguous and a Reserved row has one
        # cell, so the first dead word of each row the span meets covers it.
        firsts = [
            max(row.base, win.dead_lo)
            for row in sep_map_rows()
            if row.end >= win.dead_lo and row.base < win.dead_hi
        ]
        for addr in firsts:
            for op in ("r", "w"):
                exp = expected_unbacked(addr, op)
                if not graded_dead(win, exp):
                    raise RuntimeError(
                        f"{win.name}: 0x{addr:08x} is in the {exp.column} column of "
                        f"{exp.row}, neither Past Extent nor Reserved ({RDL_REF})"
                    )
        if win.stated_resp is None:
            continue
        addr = sep_map_row(win.base).past_from
        for op in ("r", "w"):
            exp = expected_unbacked(addr, op)
            want = win.stated_rdata if op == "r" else None
            if exp.column != "Past Extent" or exp.resp != win.stated_resp or exp.rdata != want:
                raise RuntimeError(
                    f"{win.name}: {RDL_REF} gives {exp.column} code {exp.resp} rdata "
                    f"{exp.rdata} for {op} 0x{addr:08x}, {win.stated_ref} states code "
                    f"{win.stated_resp} rdata {want}"
                )
    return windows


def _dead_windows() -> tuple[DeadWindow, ...]:
    esrc_base = sym("ENTROPY_SOURCE_REG_MAP_BASE_ADDR")
    return (
        DeadWindow(
            "secure_dma",
            sym("SECURE_DMA_REG_MAP_BASE_ADDR"),
            sym("WDT_TIMER_REG_MAP_BASE_ADDR"),
            block_size("SECURE_DMA"),
            _sep_watch(sym("SECURE_DMA_REG_MAP_BASE_ADDR"), block_size("SECURE_DMA")),
        ),
        DeadWindow(
            "wdt_timer",
            sym("WDT_TIMER_REG_MAP_BASE_ADDR"),
            sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR"),
            block_size("WDT_TIMER"),
            _sep_watch(sym("WDT_TIMER_REG_MAP_BASE_ADDR"), block_size("WDT_TIMER")),
        ),
        DeadWindow(
            "aes",
            sym("AES_REG_MAP_BASE_ADDR"),
            sym("HMAC_REG_MAP_BASE_ADDR"),
            block_size("AES"),
            _sep_watch(sym("AES_REG_MAP_BASE_ADDR"), block_size("AES")),
        ),
        DeadWindow(
            "otbn",
            sym("OTBN_REG_MAP_BASE_ADDR"),
            sym("AES_REG_MAP_BASE_ADDR"),
            block_size("OTBN"),
            _sep_watch(sym("OTBN_REG_MAP_BASE_ADDR"), block_size("OTBN")),
        ),
        DeadWindow(
            "abr",
            _ABR,
            sym("ENTROPY_POOL_REG_MAP_BASE_ADDR"),
            block_size("ABR"),
            _sep_watch(_ABR, block_size("ABR")),
            stated_resp=RESP_SLVERR,
            stated_rdata=0xBADC_AB1E,
            stated_ref="hw/sys/sep/doc/adams_bridge.adoc (abr-aperture-decode)",
        ),
        DeadWindow(
            "csrng",
            CSRNG_BASE,
            esrc_base,
            ot_reg_map_size("csrng"),
            _ot_watch("csrng", CSRNG_BASE, ot_reg_map_size("csrng")),
        ),
        DeadWindow(
            "edn",
            EDN_BASE,
            CSRNG_BASE,
            ot_reg_map_size("edn"),
            _ot_watch("edn", EDN_BASE, ot_reg_map_size("edn")),
        ),
        DeadWindow(
            "entropy_src",
            esrc_base,
            sym("TRNG_REG_MAP_BASE_ADDR"),
            ot_reg_map_size("entropy_source"),
            _ot_watch("entropy_source", esrc_base, ot_reg_map_size("entropy_source")),
            hw_updating=_ot_named(
                "entropy_source",
                esrc_base,
                ot_reg_map_size("entropy_source"),
                reg_hw_updating("entropy_source"),
            ),
            write_destructive=_ot_named(
                "entropy_source",
                esrc_base,
                ot_reg_map_size("entropy_source"),
                reg_write_destructive("entropy_source"),
            ),
        ),
        DeadWindow(
            "km_mailbox",
            sym("KM_MAILBOX_SEP_REG_MAP_BASE_ADDR"),
            # Aperture end from the generated SEP memory map; no neighbouring
            # REG_MAP_BASE_ADDR follows this block.
            sep_map_row(sym("KM_MAILBOX_SEP_REG_MAP_BASE_ADDR")).end + 1,
            block_size("KM_MAILBOX_SEP"),
            _sep_watch(
                sym("KM_MAILBOX_SEP_REG_MAP_BASE_ADDR"),
                block_size("KM_MAILBOX_SEP"),
            ),
        ),
        DeadWindow(
            "lifecycle",
            sym("SEP_LIFECYCLE_CTRL_REG_MAP_BASE_ADDR"),
            sym("KM_MAILBOX_SEP_REG_MAP_BASE_ADDR"),
            block_size("SEP_LIFECYCLE_CTRL"),
            _sep_watch(
                sym("SEP_LIFECYCLE_CTRL_REG_MAP_BASE_ADDR"),
                block_size("SEP_LIFECYCLE_CTRL"),
            ),
        ),
        DeadWindow(
            "spi_controller",
            sym("SPI_CONTROLLER_REG_MAP_BASE_ADDR"),
            # Aperture end from the generated SEP memory map; no neighbouring
            # REG_MAP_BASE_ADDR follows this block.
            sep_map_row(sym("SPI_CONTROLLER_REG_MAP_BASE_ADDR")).end + 1,
            block_size("SPI_CONTROLLER"),
            _sep_watch(
                sym("SPI_CONTROLLER_REG_MAP_BASE_ADDR"),
                block_size("SPI_CONTROLLER"),
            ),
            stated_resp=RESP_SLVERR,
            stated_rdata=0xBADC_AB1E,
            stated_ref="hw/sys/sep/doc/peripheral_subsystem.adoc (SEP peripheral extension port)",
        ),
        DeadWindow(
            "trng",
            sym("TRNG_REG_MAP_BASE_ADDR"),
            sym("SEP_LIFECYCLE_CTRL_REG_MAP_BASE_ADDR"),
            0,
            _ot_watch("entropy_source", esrc_base, ot_reg_map_size("entropy_source")),
            hw_updating=_ot_named(
                "entropy_source",
                esrc_base,
                ot_reg_map_size("entropy_source"),
                reg_hw_updating("entropy_source"),
            ),
            write_destructive=_ot_named(
                "entropy_source",
                esrc_base,
                ot_reg_map_size("entropy_source"),
                reg_write_destructive("entropy_source"),
            ),
            adopter=True,
            watch_from="entropy_src",
        ),
    )


_TRNG = sym("TRNG_REG_MAP_BASE_ADDR")
_KM_MBOX = sym("KM_MAILBOX_SEP_REG_MAP_BASE_ADDR")
_WDT = sym("WDT_TIMER_REG_MAP_BASE_ADDR")
_AES = sym("AES_REG_MAP_BASE_ADDR")
_OTBN = sym("OTBN_REG_MAP_BASE_ADDR")
_LIFECYCLE = sym("SEP_LIFECYCLE_CTRL_REG_MAP_BASE_ADDR")

# ESRC register with a software read-write field and no hardware write. A TRNG
# write anchor sits at its offset, which an access that drops address bit 12
# reaches, so a refused TRNG write that still stores moves it.
TRNG_ALIAS_REG = "HEALTH_TEST_WINDOW_SIZE"
TRNG_ALIAS_OFFSET = dict(ot_reg_offsets("entropy_source"))[TRNG_ALIAS_REG]
# While FIPS_LOCK.LOCK is set, software writes to TRNG_ALIAS_REG are ignored
# (hw/ip/entropy_source/regs/entropy_source.rdl, HEALTH_TEST_WINDOW_SIZE.SIZE).
TRNG_ALIAS_LOCK_OFFSET = dict(ot_reg_offsets("entropy_source"))["FIPS_LOCK"]

# Write-burst start of the windows whose extent-crossing burst lands on no armed
# single-write read-write register. AES: the last words of the extent are
# STATUS (read-only) and CTRL_GCM_SHADOWED (shadowed), so the burst covers
# IV_0..IV_3 (read-write, aes.hjson IV), which store only while STATUS.IDLE
# is 1 (DeadWindow.write_ignored). entropy_src: NOISE_OBS_STATUS and
# NOISE_OBS_RDATA are read-only, so the burst starts one word lower at
# NOISE_OBS_CTRL (read-write, hw/ip/entropy_source/regs/entropy_source.rdl) and
# still crosses the extent. Both starts lie in the crypto region.
BURST_WRITE_START: dict[str, int] = {
    "aes": sym("AES_IV_0__REG_ADDR"),
    "entropy_src": sym("ENTROPY_SOURCE_REG_MAP_BASE_ADDR")
    + dict(ot_reg_offsets("entropy_source"))["NOISE_OBS_CTRL"],
}

# (window name, addr, "r"|"w") — directed dead-space anchors. Every seed probes all of them.
DEADSPACE_ANCHORS: tuple[tuple[str, int, str], ...] = (
    ("km_mailbox", _KM_MBOX + 0x414, "w"),
    ("km_mailbox", _KM_MBOX + 0xC04, "w"),
    ("km_mailbox", _KM_MBOX + 0xFF8, "w"),
    ("km_mailbox", _KM_MBOX + 0x80C, "r"),
    ("wdt_timer", _WDT + 0x428, "w"),
    ("wdt_timer", _WDT + 0x81C, "w"),
    ("wdt_timer", _WDT + 0xC0C, "w"),
    ("edn", EDN_BASE + 0xA34, "w"),
    ("edn", EDN_BASE + 0xE10, "w"),
    ("csrng", CSRNG_BASE + 0x248, "w"),
    ("entropy_src", sym("ENTROPY_SOURCE_REG_MAP_BASE_ADDR") + 0x51C, "w"),
    ("secure_dma", sym("SECURE_DMA_REG_MAP_BASE_ADDR") + 0x8A8, "w"),
    # First word past the ABR map, error_intr_en_r with offset bit 14 set, the
    # last word of the ABR row and the last word of the ABR window, in the
    # Reserved row that follows.
    ("abr", _ABR + block_size("ABR"), "r"),
    ("abr", _ABR + block_size("ABR"), "w"),
    ("abr", sym("ABR_INTR_BLOCK_RF_ERROR_INTR_EN_R_REG_ADDR") | 0x4000, "w"),
    ("abr", sep_map_row(_ABR).end + 1 - 4, "w"),
    ("abr", sym("ENTROPY_POOL_REG_MAP_BASE_ADDR") - 4, "w"),
    # First word past the AES and OTBN maps, and the first and last word of the
    # lifecycle dead span: these windows get a write every seed.
    ("aes", _AES + block_size("AES"), "w"),
    ("otbn", _OTBN + block_size("OTBN"), "w"),
    ("lifecycle", _LIFECYCLE + block_size("SEP_LIFECYCLE_CTRL"), "w"),
    ("lifecycle", _KM_MBOX - 4, "w"),
    # First, middle and last word of the adopter TRNG window, read and write,
    # and a write at the alias offset of TRNG_ALIAS_REG.
    ("trng", _TRNG + 0x000, "r"),
    ("trng", _TRNG + 0x000, "w"),
    ("trng", _TRNG + 0x800, "r"),
    ("trng", _TRNG + 0x800, "w"),
    ("trng", _TRNG + 0xFFC, "r"),
    ("trng", _TRNG + 0xFFC, "w"),
    ("trng", _TRNG + TRNG_ALIAS_OFFSET, "w"),
)


@dataclass(frozen=True)
class DeadProbe:
    window: str
    addr: int
    op: str
    anchor: bool


class SepDeadspaceCfg:
    """Known-bad anchors every seed, plus seed-selected dead offsets."""

    def __init__(self, seed: int, *, n_random: int = 2) -> None:
        self.seed = seed
        self.windows = {w.name: w for w in dead_windows()}
        missing = {name for name, _a, _op in DEADSPACE_ANCHORS if name not in self.windows}
        if missing:
            raise RuntimeError(f"anchor window(s) not in dead_windows(): {sorted(missing)}")
        outside = [
            f"{name}@0x{addr:08x}"
            for name, addr, _op in DEADSPACE_ANCHORS
            if not self.windows[name].dead_lo <= addr < self.windows[name].dead_hi
        ]
        if outside:
            raise RuntimeError(f"anchor(s) outside the dead span of their window: {outside}")
        probes = [DeadProbe(name, addr, op, True) for name, addr, op in DEADSPACE_ANCHORS]
        rng = SepSeededRng(seed)
        taken = {(p.window, p.addr, p.op) for p in probes}
        # Windows that could not supply their full random quota within the spin
        # bound. Probe count is the coverage claim, so a shortfall is recorded
        # and logged rather than silently absorbed into a smaller probe set.
        self.short_windows: dict[str, tuple[int, int]] = {}
        for win in self.windows.values():
            if win.dead_lo >= win.dead_hi:
                # No dead span to probe. Recorded rather than skipped so a
                # window that loses its span to a map change shows up as 0/N
                # instead of quietly leaving the probe set.
                self.short_windows[win.name] = (0, n_random)
                continue
            added = 0
            spins = 0
            while added < n_random and spins < 32:
                spins += 1
                addr = rng.randrange(win.dead_lo, win.dead_hi) & ~0x3
                if addr < win.dead_lo:
                    continue
                op = "r" if rng.getrandbits(1) else "w"
                key = (win.name, addr, op)
                if key in taken:
                    continue
                taken.add(key)
                probes.append(DeadProbe(win.name, addr, op, False))
                added += 1
            if added < n_random:
                self.short_windows[win.name] = (added, n_random)
        self.probes = tuple(probes)

    def summary(self) -> str:
        n_anchor = sum(1 for p in self.probes if p.anchor)
        n_rand = len(self.probes) - n_anchor
        short = " ".join(
            f"{name}={got}/{want}" for name, (got, want) in sorted(self.short_windows.items())
        )
        return (
            f"seed={self.seed} probes={len(self.probes)} "
            f"anchors={n_anchor} random={n_rand} windows={len(self.windows)} "
            f"short=[{short}]"
        )


class SepDeadspace:
    """Snapshot allocated registers, probe a dead offset, compare."""

    def __init__(self, test) -> None:
        self.test = test
        self.log = test.logger
        # Response of the last probe(); -1 when it timed out.
        self.last_resp: int = -1
        # Codes of the last write probe(), one per WRITE_PATTERNS word in issue
        # order (-1 for a timed-out issue); empty after a read probe().
        self.last_write_resps: list[int] = []
        # Read word of the last probe(), or None for a write or a timeout.
        self.last_rdata: int | None = None
        # sep.rdl response the last probe() was graded against, as
        # "<code>[, 0x<rdata>]", or "adopter" for the TRNG window.
        self.last_expected: str = ""
        # Watched addresses of the last snapshot() that a read refused or timed
        # out on, one "+0x<offset> resp=<r1>/<r2> timed_out=<t1>/<t2>" entry each.
        self.snapshot_unread: list[str] = []
        # Count of watched addresses the last snapshot() read two different
        # values from.
        self.snapshot_volatile: int = 0

    async def _access(
        self,
        op: SepAxiOp,
        addr: int,
        *,
        wdata: int = 0,
        expect_error: bool = False,
    ) -> tuple[int, int, bool]:
        seq = SepAxiAccessSeq(
            f"dead_{op.value}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=wdata,
            length=4,
            size=2,
            expect_error=expect_error,
        )
        await self.test.start_seq(seq)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF, seq.timed_out

    async def burst_across_extent(
        self, win, start: int | None = None
    ) -> tuple[int, list[int], bool, list[int], list[tuple[int, int]], list[int | None]]:
        """Read an INCR burst that starts inside the extent and ends past it.

        AXI routes a burst on its FIRST address and a burst may not cross a 4 KB
        boundary, which is what normally makes a refused address unreachable. An
        extent that does not end on a 4 KB boundary breaks that: a burst begun in
        the last live words is routed wholly to this block, and its later beats
        land past ``REG_MAP_SIZE`` -- the Past Extent span, which no register
        backs and for which ``hw/sys/sep/regs/include/sep_memory_map.rdl`` (``ocah_past_extent_resp``)
        gives the error answer.

        ``start`` overrides the first address, for a window with no burst that
        crosses its extent; the caller then grades the burst rule alone.

        Returns the start address, the responses the master reported, the
        timeout flag, the four beats, a single-beat read of each of the same
        addresses, and the per-beat response vector the passive monitor observed.

        The master collapses a read burst to one response: the cocotbext-axi
        beat loop keeps the last non-OKAY RRESP and discards the rest, so
        ``seq.resp_list`` cannot say which beats were refused. The passive
        monitor records every R beat separately and publishes the whole vector
        at RLAST, so the per-beat contract is read from there instead.
        """
        beats = BURST_BEATS  # by default two live beats, then two past the extent
        if start is None:
            start = win.dead_lo - 4 * (beats // 2)
        mon = self.test.env.axi_monitor
        mon.start_beat_capture()
        # The later beats land in dead space, so a correct fabric answers this
        # burst with an error. Credit those beats and hand back whatever the
        # fabric did not use: without the credit the monitor reports a correct
        # refusal as a protocol error, and this walk could not pass against a
        # block that refuses correctly.
        mon.arm_expected_decerr(beats)
        seq = SepAxiAccessSeq(
            f"dead_burst_0x{start:08x}",
            op=SepAxiOp.READ,
            addr=start,
            length=4 * beats,
            size=2,
            expect_error=True,
            allow_unverified_write_resp=True,
        )
        await self.test.start_seq(seq)
        # Per-beat responses come from the monitor; the master has only the
        # collapsed one. The capture window records every R beat on this bus, not
        # this burst's beats specifically, so quiescence and the length check
        # below are what make the vector attributable to this burst.
        captured = mon.take_beat_capture()
        # Only a complete, fully resolved sequence is evidence. A shorter one
        # means beats were not observed and a longer one means unrelated traffic
        # shared the window, so neither is attributable to this burst. An entry
        # that did not resolve to an int is not evidence either, and it must not
        # be read as a refusal: the checker fails a beat that answers OKAY past
        # the extent, so an unresolved beat there would otherwise pass by
        # default. Rejecting the whole vector sends the window to the tally
        # instead, where it is named rather than counted as proof.
        usable = len(captured) == beats and all(r is not None for r in captured)
        mon_resps = [r for r in captured if r is not None] if usable else []
        # Credit from the per-beat vector when it is available: the collapsed
        # response holds at most one entry, so crediting from it releases beats
        # the fabric did refuse. That over-release can only make the monitor
        # report a refusal it was told to expect, never absorb one it was not:
        # release_expected_decerr floors at zero, so the failure direction is a
        # spurious monitor error, not a swallowed DECERR.
        used = (
            sum(1 for r in mon_resps if r == RESP_DECERR)
            if mon_resps
            else sum(1 for r in seq.resp_list if r == RESP_DECERR)
        )
        if beats > used:
            mon.release_expected_decerr(beats - used)
        words = [(seq.rdata >> (32 * i)) & 0xFFFF_FFFF for i in range(beats)]
        # Single-beat the same four addresses. Beats 0-1 can lie inside the
        # extent and answer on their own; beats 2-3 are past it and are refused on
        # their own, so the test holds a burst word there to the single-beat no-alias
        # rule.
        singles = []
        for i in range(beats):
            past = start + 4 * i >= win.dead_lo
            if past:
                mon.arm_expected_decerr(1)
            r, d, _to = await self._access(SepAxiOp.READ, start + 4 * i, expect_error=past)
            if past and r != RESP_DECERR:
                mon.release_expected_decerr(1)
            singles.append((r, d))
        return (start, list(seq.resp_list), seq.timed_out, words, singles, mon_resps)

    async def burst_write(
        self, win, start: int, snap: dict[int, int], word: int, arm: tuple[int, ...] = ()
    ) -> tuple[int, bool, list[str], list[str]]:
        """Write a four-beat INCR burst at ``start``.

        Returns BRESP, the timeout flag, the change-compare failures and the
        failures of the arm and restore of the ``arm`` registers.

        Every beat carries ``word``. The caller issues the burst once with each
        ``WRITE_PATTERNS`` word, so a beat that reached a read-write bit moves
        it in one of the two. One BRESP covers the burst, and the change
        compare is what shows whether any beat landed.

        Before the burst each ``arm`` register is written with the complement
        of ``word`` on its read-write bits and read back: the read-write bits
        must hold the written value (field access of the generated register
        header), and that read-back becomes the snapshot value the change
        compare holds the register to, so a beat that stores there moves it on
        either issue. After the compare the snapshot value is written back and
        read back the same way.
        """
        beats = BURST_BEATS
        arm_fails: list[str] = []
        orig = {addr: snap[addr] for addr in arm}
        for addr in arm:
            fail = await self._store_check(win, addr, ~word & _word_rw_mask(addr), "arm", snap)
            if fail:
                arm_fails.append(fail)
        if arm_fails:
            for addr, val in orig.items():
                await self._store_check(win, addr, val, "restore", snap)
            return -1, False, [], arm_fails
        mon = self.test.env.axi_monitor
        mon.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            f"dead_burst_wr_0x{start:08x}",
            op=SepAxiOp.WRITE,
            addr=start,
            wdata=sum(word << (32 * i) for i in range(beats)),
            length=4 * beats,
            size=2,
            expect_error=True,
            allow_unverified_write_resp=True,
        )
        await self.test.start_seq(seq)
        resp = -1 if seq.timed_out else seq.resp_code
        if resp != RESP_DECERR:
            mon.release_expected_decerr(1)
        if seq.timed_out:
            return resp, True, [], arm_fails
        label = f"write burst 0x{start:08x} wdata=0x{word:08x}"
        moved = await self.changed_registers(win, snap, label)
        for addr, val in orig.items():
            fail = await self._store_check(win, addr, val, "restore", snap)
            if fail:
                arm_fails.append(fail)
        return resp, False, moved, arm_fails

    async def _store_check(self, win, addr: int, val: int, what: str, snap: dict[int, int]) -> str:
        """Write ``val`` to ``addr``, read it back and make the read-back the
        snapshot value; return a failure line when the read-write bits differ."""
        mask = _word_rw_mask(addr)
        await self._access(SepAxiOp.WRITE, addr, wdata=val)
        resp, got, timed_out = await self._access(SepAxiOp.READ, addr)
        self.log.info(
            "deadspace burst %s: %s %s 0x%08x wrote 0x%08x read 0x%08x rw_mask=0x%08x resp=%d",
            what,
            win.name,
            _reg_names().get(addr, "?"),
            addr,
            val,
            got,
            mask,
            -1 if timed_out else resp,
        )
        if timed_out or resp != RESP_OKAY or (got ^ val) & mask:
            return (
                f"{win.name} {what} of {_reg_names().get(addr, '?')} 0x{addr:08x}: wrote "
                f"0x{val:08x}, read 0x{got:08x} resp={-1 if timed_out else resp} on "
                f"read-write bits 0x{mask:08x}"
            )
        snap[addr] = got
        return ""

    async def snapshot(self, win) -> dict[int, int]:
        """Read every watched address twice; return the stable values.

        A watched address that reads two different values is self-changing and
        stays out of the snapshot; ``snapshot_volatile`` counts them. A watched
        address that a read refuses or times out on also stays out, and
        ``snapshot_unread`` names each one, so the caller can fail on it: a
        store that aliases onto an unread register cannot show in the change
        compare.
        """
        snap: dict[int, int] = {}
        volatile: set[int] = set()
        unread: list[str] = []
        for addr in win.watch:
            resp1, a, to1 = await self._access(SepAxiOp.READ, addr)
            resp2, b, to2 = await self._access(SepAxiOp.READ, addr)
            if to1 or to2 or resp1 != RESP_OKAY or resp2 != RESP_OKAY:
                unread.append(
                    f"0x{addr:08x} (+0x{addr - win.base:x}) resp={resp1}/{resp2} "
                    f"timed_out={to1}/{to2}"
                )
                continue
            if a != b:
                volatile.add(addr)
                continue
            snap[addr] = a
        if volatile:
            self.log.info(
                "%s: %d self-changing watch address(es) dropped from no-alias",
                win.name,
                len(volatile),
            )
        self.snapshot_unread = unread
        self.snapshot_volatile = len(volatile)
        return snap

    async def restore(self, win, snap: dict[int, int]) -> None:
        """Put the allocated image back after a probe disturbed it.

        Write-destructive registers (woclr/woset; only the windows that watch
        entropy_source registers populate ``write_destructive``) are skipped,
        and the skip is reported. On a
        W1C field, writing the sampled value back does not restore it -- every
        bit that READ as 1 is CLEARED in the DUT, so the restore would destroy
        the live status it claims to put back. entropy_source has 15 such
        registers (INTR_STATUS, HEALTH_TEST_STATUS, MAIN_SM_STATUS and the
        twelve GENERATOR_n_HEALTH_STATUS), all reachable from this snapshot.
        """
        skipped = 0
        for addr, val in snap.items():
            if addr in win.write_destructive:
                skipped += 1
                continue
            await self._access(SepAxiOp.WRITE, addr, wdata=val)
        self.test.logger.info(
            "deadspace restore: %s restored %d of %d register(s); %d skipped as "
            "write-destructive (a write-back would clear or re-set them)",
            win.name,
            len(snap) - skipped,
            len(snap),
            skipped,
        )

    async def changed_registers(self, win, snap: dict[int, int], label: str) -> list[str]:
        """Re-read the armed registers of ``win`` and return a failure per change."""
        fails: list[str] = []
        after = {}
        skipped = 0
        unread: list[str] = []
        for addr in snap:
            if addr in win.hw_updating:
                skipped += 1
                continue
            resp_a, val, to_a = await self._access(SepAxiOp.READ, addr)
            if resp_a == RESP_OKAY and not to_a:
                after[addr] = val
            else:
                unread.append(f"+0x{addr - win.base:x} resp={resp_a} timed_out={to_a}")
        # An armed register that cannot be read back cannot show it did not
        # move, so a failed re-read fails the probe instead of shrinking it.
        if unread:
            fails.append(
                f"{win.name} {label} re-read of armed register(s) failed: {' '.join(unread)}"
            )
        # Report the size of the change compare, not just its verdict. An
        # exclusion that silently grows -- a schema change widening the
        # software-read-only set onto a control register -- would otherwise
        # shrink the coverage with an identical-looking log.
        self.test.logger.info(
            "deadspace scope: %s %s compared %d of %d watched "
            "register(s); %d skipped as hardware-updating",
            win.name,
            label,
            len(after),
            len(snap),
            skipped,
        )
        # A write-one-to-clear bit of a write-destructive register (the
        # entropy_source interrupt and health-test status latches) is set only
        # by hardware: a health test that fails while the probe runs sets it,
        # and a bus write can only clear it. A change that only sets such bits
        # is a hardware latch, not a store, and the latched value becomes the
        # reference for the later probes. A cleared bit, or a change outside
        # those bits, still fails.
        for addr in sorted(win.write_destructive & after.keys()):
            old, new = snap[addr], after[addr]
            if new == old or old & ~new:
                continue
            if (new & ~old) & ~_word_rw_mask(addr, "oneToClear"):
                continue
            self.test.logger.info(
                "INFO-DEADSPACE-HW-LATCH: %s %s +0x%x:0x%08x->0x%08x set write-one-to-clear bit(s) only",
                win.name,
                label,
                addr - win.base,
                old,
                new,
            )
            snap[addr] = new
        changed = {
            addr: (snap[addr], after[addr])
            for addr in snap
            if addr in after and after[addr] != snap[addr]
        }
        if changed:
            detail = " ".join(
                f"+0x{addr - win.base:x}:0x{old:08x}->0x{new:08x}"
                for addr, (old, new) in sorted(changed.items())
            )
            fails.append(f"{win.name} {label} changed live register(s) {detail}")
            await self.restore(win, snap)
        return fails

    async def probe(self, win, item: DeadProbe, snap: dict[int, int]) -> list[str]:
        """Return failure strings. Empty means this probe matched the spec.

        A non-adopter window is graded exactly against the cell the memory map
        states for the word (``expected_unbacked``): the Past Extent cell of
        its ``hw/sys/sep/regs/include/sep_memory_map.rdl`` row, with the read
        data of a Past Extent note where the word is in the note's span, or
        the cell of the Reserved row after it. A read must answer the stated
        read code with the stated ``rdata`` word, and a write the stated write
        code. The adopter (TRNG) window has no such response; the caller grades
        its code, and this method fails it on OKAY and on a read word equal to
        a live register value.

        A write is issued once with each ``WRITE_PATTERNS`` word, all ones then
        all zeros. Each issue gets its own response grade and its own change
        compare, and the two issues must answer the same code. ``last_resp``
        holds the code of the second issue and ``last_write_resps`` the code
        of each issue.
        """
        self.last_write_resps = []
        if item.op != "w":
            return await self._probe_once(win, item, snap, None)
        fails: list[str] = []
        codes = self.last_write_resps
        for word in WRITE_PATTERNS:
            fails.extend(await self._probe_once(win, item, snap, word))
            codes.append(self.last_resp)
        if codes[0] != codes[1]:
            fails.append(
                f"{win.name} w 0x{item.addr:08x} answered code {codes[0]} with "
                f"wdata=0x{WRITE_PATTERNS[0]:08x} and code {codes[1]} with "
                f"wdata=0x{WRITE_PATTERNS[1]:08x}"
            )
        return fails

    async def _probe_once(
        self, win, item: DeadProbe, snap: dict[int, int], wdata: int | None
    ) -> list[str]:
        """Issue ``item`` once (``wdata`` for a write, None for a read) and grade it."""
        what = f"{item.op} 0x{item.addr:08x}" + ("" if wdata is None else f" wdata=0x{wdata:08x}")
        fails: list[str] = []
        rdata: int | None = None
        exp = None
        if not win.adopter:
            exp = expected_unbacked(item.addr, item.op)
            if not graded_dead(win, exp):
                raise RuntimeError(
                    f"{win.name} {item.op} 0x{item.addr:08x} is in the {exp.column} "
                    f"column of {exp.row}, neither Past Extent nor Reserved ({RDL_REF})"
                )
        mon = self.test.env.axi_monitor
        # Arm one credit for a DECERR refuse. Hand it back unless this beat
        # was DECERR, so the monitor can consume it. Key off resp, not the
        # monitor tally: expected_decerr_seen increments on the monitor's
        # own RisingEdge, which may not have run yet when start_seq returns.
        mon.arm_expected_decerr(1)
        if item.op == "w":
            resp, _rd, timed_out = await self._access(
                SepAxiOp.WRITE,
                item.addr,
                wdata=wdata,
                expect_error=True,
            )
        else:
            resp, rdata, timed_out = await self._access(
                SepAxiOp.READ,
                item.addr,
                expect_error=True,
            )
            # The adopter window has no stated read word, so its read is held
            # to the no-alias rule: the error slave's word matches no live
            # register, and a read that hands back a live value has reached a
            # register. Elsewhere the exact RDL word below is the stronger check.
            if win.adopter and not timed_out:
                for live_addr, live_val in snap.items():
                    if rdata == live_val:
                        fails.append(
                            f"{win.name} read 0x{item.addr:08x} code {resp} "
                            f"rdata=0x{rdata:08x} aliases 0x{live_addr:08x}"
                        )
                        break
        if timed_out or resp != RESP_DECERR:
            mon.release_expected_decerr(1)
        self.last_resp = -1 if timed_out else resp
        self.last_rdata = None if timed_out else rdata
        if exp is None:
            self.last_expected = "adopter"
        elif exp.rdata is None:
            self.last_expected = f"{exp.resp}"
        else:
            self.last_expected = f"{exp.resp}, 0x{exp.rdata:08x}"
        if win.adopter:
            self.log.info(
                "INFO-DEADSPACE-CODE: %s %s 0x%08x resp=%s rdata=%s chk=CHK-TRNG-UNOWNED",
                win.name,
                item.op,
                item.addr,
                "TIMEOUT" if timed_out else resp,
                "n/a" if rdata is None or timed_out else f"0x{rdata:08x}",
            )
        if timed_out:
            fails.append(f"{win.name} {what} timed out")
            return fails
        got = f"code {resp}" + ("" if rdata is None else f" rdata 0x{rdata:08x}")
        if exp is None:
            if resp == RESP_OKAY:
                fails.append(
                    f"{win.name} {what} resp=OKAY, expected refuse (no register in the window)"
                )
        elif resp != exp.resp or (exp.rdata is not None and rdata != exp.rdata):
            want = f"code {exp.resp}" + ("" if exp.rdata is None else f" rdata 0x{exp.rdata:08x}")
            # "resp=OKAY" marks an accepted probe in the caller's tally.
            accepted = " resp=OKAY" if resp == RESP_OKAY else ""
            fails.append(
                f"{win.name} {what} answered {got}, expected "
                f"{want} ({RDL_REF}, {exp.row} {exp.column}, allocated ends at "
                f"+0x{win.alloc:x}){accepted}"
            )
        # A read of a dead offset must not return a live register's value, and
        # no probe -- read or write -- may change the allocated image: a refused
        # write that still stores is the wrap this entry exists to catch, and a
        # refused read that still reaches a unit can pop a FIFO or clear a
        # read-to-clear field without returning anything that matches the
        # snapshot.
        #
        # The change compare skips the window's hardware-updating registers
        # (`hw_updating`, from sep_reg_meta.reg_hw_updating). Only the windows
        # that watch entropy_source registers populate that set; in every other
        # window each watched register is compared. A field declared `sw = r`
        # has no bus write path -- the generated regblock answers a write to one
        # with OKAY and no error (entropy_source_reg.sv `is_valid_rw = '1'`,
        # `cpuif_wr_err = '0'`) and stores nothing -- so such an address can
        # never hold evidence of a store, aliased or otherwise. It stays in
        # `snap` for the read-alias compare above. Every `sw = rw` register
        # stays armed, so an access that aliases onto a control register is
        # still caught -- at that control register, where it lands.
        fails.extend(await self.changed_registers(win, snap, what))
        return fails


# Crypto-interconnect leg on the SMN-inbound master (m_axi). AXI lets a master
# hold BREADY and RREADY low (IHI 0022 A3.2.1), issue narrow transfers (A3.4.1)
# and present W before AW (A3.3). The CPU-LSU splice does none of the first and
# third, so these accesses use m_axi only.
# Requests issued together on a held response channel: more than the m_axi
# path to the CSRNG, EDN and TRNG windows takes in while its responses are
# held, so the request channel back-pressures.
CI_HELD_REQUESTS = 48
# Bench reach threshold, not a specification value: CTRL-CI-HELD needs at least
# this many requests accepted before the held response channel is released, so
# the graded responses come from requests that queued behind a held ready.
CI_HELD_FLOOR = 4
CI_HELD_HOLD_RANGE = (48, 97)
# Clocks to wait for the first response to be presented and not taken.
CI_HELD_WAIT_BOUND = 400
# The first AW leads the first W by at least this many clocks on the held writes.
CI_W_LEAD_RANGE = (24, 49)
# W leads AW by this many clocks on the W-first write.
CI_AW_LAG_RANGE = (4, 17)
# Distinct AXI IDs the leg draws from (three bits fit every TB master).
CI_ID_SPACE = 8
# Clocks an access may take after its response channel is released.
CI_DRAIN_CYCLES = 4000


def lane(word: int, addr: int, nbytes: int) -> int:
    """The ``nbytes`` bytes of the 32-bit ``word`` at byte offset ``addr & 3``."""
    return (word >> (8 * (addr & 3))) & ((1 << (8 * nbytes)) - 1)


def word_rw_mask(addr: int) -> int:
    """Read-write bits of the 32-bit register word at ``addr`` (generated header)."""
    return _word_rw_mask(addr)


def byte_store_bits(addr: int, val: int) -> int:
    """Read-write bits of byte 0 of the register word at ``addr``, holding
    ``val``, that a stored write of the inverted byte changes: every bit with no
    write side effect, a set bit that holds 0 and a write-0-to-clear bit that
    holds 1."""
    return 0xFF & (
        _word_rw_mask(addr, plain=True)
        | (_word_rw_mask(addr, "oneToSet") & ~val)
        | (_word_rw_mask(addr, "zeroToClear") & val)
    )


def extent_step(win: DeadWindow) -> int:
    """Smallest power of two that holds the allocated registers of ``win``."""
    return 1 << (win.alloc - 1).bit_length()


def alias_words(win: DeadWindow, reg: int, step: int) -> range:
    """Dead words of the block's own memory-map row that reach ``reg`` when the
    decode drops the offset bits from ``step`` up."""
    row_end = min(win.dead_hi, sep_map_row(win.base).end + 1)
    words = range(reg + step, row_end, step)
    if not words or words[0] < miss_lo(win):
        raise RuntimeError(f"{win.name}: no dead word 0x{step:x} steps above 0x{reg:08x}")
    return words


def miss_lo(win: DeadWindow) -> int:
    """First word of a window's dead span that answers the plain past-extent cell.

    A Past Extent note can give a span below that word its own read data (the
    CSRNG and EDN notes: up to offset 0x7F, read data 0xFFFFFFFF); the words
    from the end of that span to the window end answer the cell itself.
    """
    past = sep_map_row(win.base).past
    near = past.near_end if past is not None else 0
    return max(win.dead_lo, win.base + near)


@dataclass(frozen=True)
class CiReq:
    """One m_axi access and its expected answer."""

    op: str  # "r" or "w"
    addr: int
    size: int
    wdata: int = 0
    axi_id: int = 0
    # Expected response code, or None when the code is logged and not graded.
    want_resp: int | None = None
    # Expected read data of the ``1 << size`` bytes, or None when not graded.
    want_data: int | None = None
    label: str = ""
    # AxPROT, and the lock/cache/qos/region attributes; None keeps the VIP default.
    prot: int | None = None
    attrs: dict[str, int] | None = None

    @property
    def nbytes(self) -> int:
        return 1 << self.size

    def fmt(self) -> str:
        attr = "" if self.prot is None else f" prot=0b{self.prot:03b}"
        attr += "".join(f" {k}=0x{v:x}" for k, v in sorted((self.attrs or {}).items()))
        return (
            f"{self.label} {self.op} 0x{self.addr:08x} size={self.size} id={self.axi_id}{attr}"
            + (f" wdata=0x{self.wdata:0{2 * self.nbytes}x}" if self.op == "w" else "")
        )


# Request-channel fields sampled at each m_axi AW and AR handshake.
CI_AX_FIELDS = ("id", "addr", "size", "len", "lock", "cache", "prot", "qos", "region")


@dataclass(frozen=True)
class CiResult:
    req: CiReq
    resp: int
    data: int | None
    timed_out: bool
    # Request-channel fields of the request's handshake on the m_axi pins, or
    # None when no handshake on its ID and word was seen.
    issued: dict[str, int | None] | None = None

    def issue_fail(self) -> str:
        """Empty when the handshake on the pins carries the requested address, size,
        AxLEN 0 (every request is one beat), AxPROT and lock/cache/qos/region
        attributes; a field the request leaves to the VIP default is logged, not
        graded."""
        r = self.req
        if self.issued is None:
            return f"{r.fmt()} no AW/AR handshake on id={r.axi_id} word 0x{r.addr & ~3:08x}"
        want = {"addr": r.addr, "size": r.size, "len": 0, **(r.attrs or {})}
        if r.prot is not None:
            want["prot"] = r.prot
        bad = [
            f"{k}={self.issued.get(k)} expected {v}"
            for k, v in want.items()
            if self.issued.get(k) != v
        ]
        return f"{r.fmt()} pins {self.issue_fmt()}: {' '.join(bad)}" if bad else ""

    def issue_fmt(self) -> str:
        if self.issued is None:
            return "none"
        return " ".join(f"{k}={'X' if v is None else hex(v)}" for k, v in self.issued.items())

    def fail(self) -> str:
        """Empty when the answer matches the request's graded fields."""
        r = self.req
        want = r.want_resp
        if self.timed_out:
            return f"{r.fmt()} timed out"
        bad = []
        if want is not None and self.resp != want:
            bad.append(f"resp={self.resp} expected {want}")
        if r.want_data is not None and self.data != r.want_data:
            got = "X" if self.data is None else f"0x{self.data:0{2 * r.nbytes}x}"
            bad.append(f"rdata={got} expected 0x{r.want_data:0{2 * r.nbytes}x}")
        return f"{r.fmt()} {' '.join(bad)}" if bad else ""

    def fmt(self) -> str:
        d = "" if self.data is None else f" rdata=0x{self.data:0{2 * self.req.nbytes}x}"
        return f"{self.req.fmt()} resp={'TIMEOUT' if self.timed_out else self.resp}{d}"


class SepCryptoIcBus:
    """Direct m_axi accesses with a channel monitor and a response-ready hold.

    Accesses go to the VIP master behind ``env.ext_axi_agent``, so several can
    be outstanding at once on distinct IDs.
    """

    def __init__(self, test) -> None:
        self.test = test
        self.master = test.env.ext_axi_agent.driver.axi
        self.drv = self.master.driver
        self.period = test.cfg.sys_clk_period_ns
        self.mon = SepAxiChanMon("m_axi")
        self.hold = SepAxiReadyHold(test, "m_axi")
        self.ax: dict[str, list[dict[str, int | None]]] = {"aw": [], "ar": []}
        self._ax_task = None

    def start(self) -> "SepCryptoIcBus":
        self.mon.start()
        self._ax_task = cocotb.start_soon(self._ax_watch())
        return self

    async def stop(self) -> None:
        self.hold.release_all()
        self.drv.set_timing(AxiTimingProfile())
        if self._ax_task is not None:
            self._ax_task.kill()
            self._ax_task = None
        await self.mon.stop()

    async def _ax_watch(self) -> None:
        """Record the request-channel fields of every AW and AR handshake."""
        top = cocotb.top
        pins = {
            ch: (
                getattr(top, f"m_axi_{ch}valid"),
                getattr(top, f"m_axi_{ch}ready"),
                {f: getattr(top, f"m_axi_{ch}{f}") for f in CI_AX_FIELDS},
            )
            for ch in self.ax
        }
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            for ch, (valid, ready, fields) in pins.items():
                v, r = valid.value, ready.value
                if v.is_resolvable and r.is_resolvable and int(v) and int(r):
                    self.ax[ch].append(
                        {
                            f: (int(s.value) if s.value.is_resolvable else None)
                            for f, s in fields.items()
                        }
                    )

    def _issued(self, ch: str, mark: int, req: CiReq) -> dict[str, int | None] | None:
        for hs in self.ax[ch][mark:]:
            if (
                hs["id"] == req.axi_id
                and hs["addr"] is not None
                and hs["addr"] & ~3 == req.addr & ~3
            ):
                return hs
        return None

    async def issue(self, req: CiReq, timeout_cycles: int = CI_DRAIN_CYCLES) -> CiResult:
        kw = dict(
            size=req.size,
            id=req.axi_id,
            check_response=False,
            timeout_ns=max(1, int(timeout_cycles * self.period)),
            allow_timeout=True,
            prot=req.prot,
            attrs=req.attrs,
        )
        ch = "ar" if req.op == "r" else "aw"
        mark = len(self.ax[ch])
        if req.op == "r":
            res = await self.master.read_bytes_result(req.addr, req.nbytes, **kw)
            data = None if res.timed_out else int.from_bytes(res.data_bytes, "little")
            return CiResult(req, res.resp, data, res.timed_out, self._issued(ch, mark, req))
        res = await self.master.write_bytes_result(
            req.addr, req.wdata.to_bytes(req.nbytes, "little"), **kw
        )
        return CiResult(req, res.resp, None, res.timed_out, self._issued(ch, mark, req))

    async def held(
        self, reqs: list[CiReq], hold: int, w_lead: int = 0
    ) -> tuple[list[CiResult], dict]:
        """Issue ``reqs`` (all reads or all writes) together with RREADY or
        BREADY held low; release after the first response waits plus ``hold``
        clocks.

        ``w_lead`` arms ``AxiTimingProfile.w_delay``: the first W is held that
        many clocks behind the first AW, so write addresses reach the fabric
        before any write data. Returns the results and the reach record:
        requests accepted before the release, clocks a response waited on the
        master, responses taken during the hold, and ``w_lag``, the clocks from
        the first AWVALID to the first WVALID on the pins (None for reads, or
        when one of them was not seen).
        """
        op = reqs[0].op
        resp_ch, req_ch = ("r", "ar") if op == "r" else ("b", "aw")
        if w_lead:
            self.drv.set_timing(AxiTimingProfile(w_delay=w_lead))
        self.hold.hold(resp_ch)
        mark = self.mon.mark()
        wait0 = self.mon.waiting_clocks(resp_ch)
        budget = CI_HELD_WAIT_BOUND + hold + w_lead + CI_DRAIN_CYCLES
        first, watch = self._watch_first_valid()
        tasks = [cocotb.start_soon(self.issue(r, budget)) for r in reqs]
        reached = True
        try:
            try:
                await self.mon.wait_valid_waiting(resp_ch, CI_HELD_WAIT_BOUND)
            except AssertionError:
                reached = False
            await ClockCycles(cocotb.top.clk_i, hold)
            await ReadOnly()
            seen = op == "w" and None not in first.values()
            reach = {
                "reached": reached,
                "accepted": self.mon.count(mark, req_ch),
                "waited": self.mon.waiting_clocks(resp_ch) - wait0,
                "early": self.mon.count(mark, resp_ch),
                "n": len(reqs),
                "hold": hold,
                "w_lead": w_lead,
                "w_lag": first["w"] - first["aw"] if seen else None,
            }
            await RisingEdge(cocotb.top.clk_i)
        finally:
            watch.kill()
            self.hold.release(resp_ch)
            if w_lead:
                self.drv.set_timing(AxiTimingProfile())
        results = [await t for t in tasks]
        return results, reach

    def _watch_first_valid(self):
        """Watch the m_axi pins for the first WVALID and the first AWVALID.

        Returns the record of the clock each was first seen high on (None until
        then) and the watching task, which the caller kills.
        """
        top = cocotb.top
        first: dict[str, int | None] = {"w": None, "aw": None}
        sig = {"w": top.m_axi_wvalid, "aw": top.m_axi_awvalid}

        async def watch() -> None:
            clk = 0
            while None in first.values():
                await RisingEdge(top.clk_i)
                await ReadOnly()
                clk += 1
                for ch, s in sig.items():
                    v = s.value
                    if first[ch] is None and v.is_resolvable and int(v) == 1:
                        first[ch] = clk

        return first, cocotb.start_soon(watch())

    async def w_first(self, req: CiReq, aw_lag: int) -> tuple[CiResult, int | None, int | None]:
        """Write with W presented ``aw_lag`` clocks before AW.

        Returns the result and the first clock on which WVALID and AWVALID
        were seen high on the m_axi pins.
        """
        first, task = self._watch_first_valid()
        self.drv.set_timing(AxiTimingProfile(aw_delay=aw_lag))
        try:
            res = await self.issue(req, CI_DRAIN_CYCLES + aw_lag)
        finally:
            self.drv.set_timing(AxiTimingProfile())
            task.kill()
        return res, first["w"], first["aw"]
