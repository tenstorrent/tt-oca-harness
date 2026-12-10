# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ABR accesses of every size, offset and strobe pattern follow the adams_bridge.adoc rules.

no_cpu / +skip_fuse_sense. s_axi, one access at a time through the SEP AXI
sequencer, so the SEP scoreboard grades every response as well.

``hw/sys/sep/doc/adams_bridge.adoc`` ``[[abr-access-size]]`` states the rules:

* A 32-bit access reads or writes one register.
* A 64-bit access at an 8-byte-aligned address is carried out as two 32-bit
  accesses to the two registers it covers, low address first. A 64-bit access
  whose address has bit 2 set reaches only the upper register.
* Each word of a write is taken by its own strobe. A word whose strobe is empty
  is not written, so a 64-bit write that strobes one word writes that word
  alone, with OKAY. A word whose strobe is partial is not written, and the
  access is answered with SLVERR; in a 64-bit write the other word is still
  written when its strobe is full.
* A narrow read is performed as a read of the whole register that contains it.
  Only the bytes it names are returned; the other byte lanes read as zero.

``abr_top`` ties the register block's byte enables high and the ABR AHB slave
interface (``abr_ahb_slv_sif``) zero-extends a narrow write, so a partial write
that got through would overwrite the rest of the register. Every refused write
therefore targets a register primed with a value that has a set bit in every
byte it holds, and writes the complement: a write that lands on any byte
changes the readback.

Narrow reads, and 64-bit reads at addr[2]=1, are graded on the whole 64-bit R
beat that ``AbrBusWatch`` records on the ``s_axi`` pins as well as through the
VIP result, so a byte lane outside the access that is not zero fails.

Reads are graded on the identity words. Their values are not given by the RDL
or any SEP document, so ``CHK-ABR-ID-REF`` first reads each word alone at
AxSIZE=2 and every later read is compared against that capture.
``CHK-ABR-SIZE-RD32`` also grades a 32-bit read against a golden the read does
not supply: the two event counters ``error_internal_intr_count_r`` and
``notif_cmd_done_intr_count_r`` (``sw = rw``, ``integration/rdl/sep/abr_reg.rdl``
lines 624-654) are written at AxSIZE=2 with two distinct seeded values, and each
32-bit read must return the value of its own register, so a read of the wrong
register or a dead read path fails. Only that check releases the ``rd32`` cell. Writes use the
``global_intr_en_r`` / ``error_intr_en_r`` pair, the one 8-byte granule with a
read-write register in each half, and the 32-bit ``error_internal_intr_count_r``
counter, whose upper neighbour owns no register. Every register written here is
restored to the value it held on entry.

``[[abr-aperture-decode]]`` states how the ABR aperture decodes past the
register map: the map ends 4 bytes past the last register ``abr_reg.rdl``
places, and the ABR wrapper refuses every access past that end. The SEP
memory map (``hw/sys/sep/regs/gen/py/sep_memory_map.py``, read through
``env/sep_decode_resp.py``) states the response for a word access there, and
``CHK-ABR-UNPOP-RD`` / ``-WR`` grade against it. ``CHK-ABR-UNPOP-PARTIAL``
requires a partial-word write there to be refused with the map's write code;
where the map answers a word write OKAY the write reaches ABR, and a partial
strobe is refused with SLVERR (``[[abr-access-size]]``). The probes are the
directed end words, the high-bit mirrors of the graded registers that fall past
the end, and seeded dead words. Every live register is primed with a nonzero
value first, and each dead word is written with all ones and then with zero, so a
read that aliases returns data and a write that aliases moves a readback.

Inside the extent, ``[[abr-aperture-decode]]`` states that a malformed register
address returns no bus error. ``CHK-ABR-INMAP-HOLE`` reads and writes, at
AxSIZE=2, the counter's upper neighbour and one seeded word that no generated
ABR register address or memory window owns. The response codes and the read
data are the SEP memory map's "Hole in Extent" cell of the ABR row. A write
there must leave every graded register unchanged.

``CHK-ABR-AHB-HRESP`` grades the AHB-lite bus into ``abr_top`` on every access
of the leaf: "ABR never drives ``hresp`` to error" (``adams_bridge.adoc``
lines 104-105), so the bench count of clocks with ``hresp`` high
(``abr_ahb_err_count_o``) does not move across any access, the refused ones
included. Control ``CTRL-ABR-AHB-TAP``: each full-word access with an OKAY
response at a word that an ABR register or memory window owns raises the
bench transfer count (``abr_ahb_xfer_count_o``) by at least 1, so the tap
watches a live bus. ``INFO-ABR-AHB-RESP`` logs, per access, the transfer count
and the wait clocks (``abr_ahb_wait_count_o``) it added: no text states the
wait states of an ABR access.

``CHK-ABR-NAME0-WRITE`` grades a write at offset 0x0 of the aperture, the
read-only ``MLDSA_NAME0`` (``abr_reg.rdl`` lines 36-44, ``sw = r``). The
offset lies inside the extent, so the wrapper forwards it to ABR
(``[[abr-aperture-decode]]``), and a 32-bit access writes one register
(``[[abr-access-size]]``) with no permission check and no ``hresp`` error. One
32-bit full-strobe write of the complement of the identity read just before it
must answer OKAY, and ``MLDSA_NAME0`` must then read back that identity. The
write runs after the graded window closes, so it credits no ``x_abr_access``
cell.

FCOV: the graded window of this test opens right before the first graded read
and closes after ``CHK-ABR-INMAP-HOLE``, or at the first failing check. Each
check that passes writes the ``x_abr_access`` cells it graded to the
``crypto_bus_pass`` label (``env/sep_fcov_gate.py``); the sampler samples a
cell only when its label bit rises inside the window.

RANDCFG: the data values, two dead word offsets and one in-extent hole come
from the run seed; every size, offset and strobe pattern is walked on every
seed.
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_decode_resp import Expected, expected_unbacked, sep_map_row
from env.sep_fcov_gate import (
    CRYPTO_BUS_PASS_ABR_ACCESS,
    close_graded_window,
    open_graded_window,
    set_crypto_bus_pass,
)
from env.sep_reg_meta import sep_reg, sym
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import abr_offsets, window
from sep_base_test import sep_base_test
from seq_lib.sep_abr_bus_seq import (
    ERROR_COUNT,
    ERROR_INTR_EN,
    GLOBAL_INTR_EN,
    IDENTITY_PAIRS,
    IDENTITY_WORDS,
    NOTIF_COUNT,
    NOTIF_INTR_EN,
    RESP_DECERR,
    RESP_NAME,
    RESP_OKAY,
    RESP_SLVERR,
    RW_WORDS,
    AbrAccess,
    AbrBusWatch,
    AbrWord,
    SepAbrBus,
    identity_bytes,
)

BUS = "s_axi"
TEST = "sep_abr_access_size_test"

# Value of each x_abr_access bin (sep_crypto_bus_access_cg in
# cov/sv/sep_fcov.sv). Cell v passes on bit CRYPTO_BUS_PASS_ABR_ACCESS + v of
# the crypto_bus_pass label.
X_ABR_ACCESS: dict[str, int] = {
    "rd32": 0,
    "wr32": 1,
    "rd64_aligned": 2,
    "rd64_bit2": 3,
    "rd_narrow_b": 4,
    "rd_narrow_h": 5,
    "wr64_full": 6,
    "wr64_one_word": 7,
    "wr_partial_slverr": 8,
    "wr64_mixed": 9,
    "past_extent_rd": 10,
    "past_extent_wr": 11,
    "past_extent_partial_wr": 12,
    "inmap_hole_rd": 13,
    "inmap_hole_wr": 14,
}

# Clock edges the pass label is held, so the sampler sees each bit rise while
# the graded window is open.
LABEL_HOLD_CYCLES = 2

# Bound, in system clocks, on the watch recording the R beat of a read that
# has already returned.
BEAT_WAIT_CYCLES = 4

# Partial-word strobes within one 32-bit word as (byte offset, byte count,
# AxSIZE). The VIP derives WSTRB from address and length: bytes 0..3 alone,
# the two halfwords, and the two three-byte runs.
PARTIAL_RUNS: tuple[tuple[int, int, int], ...] = (
    (0, 1, 0),
    (1, 1, 0),
    (2, 1, 0),
    (3, 1, 0),
    (0, 2, 1),
    (2, 2, 1),
    (0, 3, 2),
    (1, 3, 2),
)


ABR_BASE = window("ABR").base
ABR_WINDOW_SIZE = window("ABR").size
# End of the register map abr_reg.rdl places: 4 bytes past its highest register.
ABR_MAP_END = max(abr_offsets().values()) + 4
if ABR_MAP_END != sep_map_row(ABR_BASE).extent:
    raise RuntimeError(
        f"abr_reg.rdl map ends at +0x{ABR_MAP_END:x}; the SEP memory map's ABR extent is "
        f"0x{sep_map_row(ABR_BASE).extent:x}"
    )
# A decode that drops this offset bit folds the window above 0xC000 onto the
# populated map, so a graded register at or above 0x8000 can have a mirror past
# the end.
_MIRROR_BIT = 0x4000


def _dead_words() -> tuple[int, ...]:
    """Directed unpopulated word addresses past the map end, every seed."""
    ends = (ABR_MAP_END, ABR_MAP_END + 4, ABR_WINDOW_SIZE - 4)
    graded = [w.addr - ABR_BASE for w in (*RW_WORDS, *IDENTITY_WORDS)]
    mirrors = sorted(
        {
            off | _MIRROR_BIT
            for off in graded
            if ABR_MAP_END <= (off | _MIRROR_BIT) < ABR_WINDOW_SIZE
        }
    )
    return tuple(ABR_BASE + off for off in (*ends, *mirrors))


DEAD_WORDS = _dead_words()
# Partial-word strobes past the map end: a byte, a halfword and a three-byte run.
DEAD_PARTIAL: tuple[tuple[int, int, int], ...] = ((0, 1, 0), (2, 2, 1), (1, 3, 2))


def _owned_words() -> frozenset[int]:
    """Every word that a generated ABR register address or memory window names."""
    names = vars(sep_reg)
    owned = {sym(n) for n in names if n.startswith("ABR_") and n.endswith("_REG_ADDR")}
    for n in names:
        if n.startswith("ABR_") and n.endswith("_MEM_BASE_ADDR"):
            base = sym(n)
            owned.update(range(base, base + sym(n.removesuffix("BASE_ADDR") + "SIZE"), 4))
    return frozenset(owned)


# Words inside the register map extent that no register or memory owns.
OWNED_WORDS = _owned_words()
INMAP_HOLES: tuple[int, ...] = tuple(
    a for a in range(ABR_BASE, ABR_BASE + ABR_MAP_END, 4) if a not in OWNED_WORDS
)
# The upper neighbour of the 32-bit counter (graded every seed) and the words
# the seed draws one hole from.
INMAP_COUNTER_HOLE = ERROR_COUNT.addr + 4
INMAP_DRAW: tuple[int, ...] = tuple(a for a in INMAP_HOLES if a != INMAP_COUNTER_HOLE)
MLDSA_NAME0 = IDENTITY_WORDS[0]


def _strobe(addr: int, nbytes: int) -> int:
    """WSTRB on the 64-bit bus for ``nbytes`` at ``addr``."""
    return ((1 << nbytes) - 1) << (addr & 7)


def _in_lanes(addr: int, value: int) -> int:
    """The 64-bit R beat that carries ``value`` at ``addr`` and zero on every other lane."""
    return value << (8 * (addr & 7))


def _unbacked(addr: int, op: str) -> Expected:
    """The SEP memory map's response for a word ``op`` ("r" | "w") on the word at ``addr``."""
    return expected_unbacked(addr & ~0x3, op)


def _partial_resp(addr: int) -> int:
    """The response to a partial-word write at ``addr``.

    Where the map answers a word write OKAY, the write reaches ABR and the
    partial strobe is refused with SLVERR ([[abr-access-size]]). Elsewhere the
    access is refused before ABR with the map's write code.
    """
    code = _unbacked(addr, "w").resp
    return RESP_SLVERR if code == RESP_OKAY else code


def _beat_txt(beat: int | None) -> str:
    if beat is None:
        return "no single R beat recorded"
    if beat < 0:
        return "R beat X/Z"
    return f"R beat 0x{beat:016x}"


def _selftest() -> None:
    strobes = {_strobe(off, n) for off, n, _size in PARTIAL_RUNS}
    assert strobes == {0x1, 0x2, 0x4, 0x8, 0x3, 0xC, 0x7, 0xE}, strobes
    assert _strobe(ERROR_INTR_EN.addr, 4) == 0xF0
    assert _strobe(GLOBAL_INTR_EN.addr, 7) == 0x7F
    assert _strobe(GLOBAL_INTR_EN.addr + 2, 6) == 0xFC
    assert _in_lanes(0x1094_000D, 0xA5) == 0x0000_A500_0000_0000
    assert all(ABR_BASE + ABR_MAP_END <= a < ABR_BASE + ABR_WINDOW_SIZE for a in DEAD_WORDS)
    assert len(DEAD_WORDS) == len(set(DEAD_WORDS)) and len(DEAD_WORDS) > 3
    assert all(_unbacked(a, "r").column == "Past Extent" for a in DEAD_WORDS)
    assert INMAP_COUNTER_HOLE in INMAP_HOLES and INMAP_DRAW
    assert all(_unbacked(a, "r").column == "Hole in Extent" for a in INMAP_HOLES)
    assert not {w.addr for w in (*RW_WORDS, *IDENTITY_WORDS)} & set(INMAP_HOLES)
    assert MLDSA_NAME0.name == "MLDSA_NAME0" and MLDSA_NAME0.addr == ABR_BASE


_selftest()


class SepAbrAccessSizeCfg:
    """RANDCFG: the data values each write uses. Coverage is fixed."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        # A value with a set bit in every byte, so a write that lands on any
        # byte of the register moves it.
        self.count_prime = 0
        while any(((self.count_prime >> (8 * i)) & 0xFF) in (0x00, 0xFF) for i in range(4)):
            self.count_prime = rng.getrandbits(32)
        self.count_words = [rng.getrandbits(32) for _ in range(4)]
        self.upper_junk = rng.getrandbits(32) | 1
        # Two seeded dead words past the map end, distinct from the directed set.
        self.dead_rand: list[int] = []
        while len(self.dead_rand) < 2:
            addr = ABR_BASE + (rng.randrange(ABR_MAP_END, ABR_WINDOW_SIZE) & ~0x3)
            if addr not in DEAD_WORDS and addr not in self.dead_rand:
                self.dead_rand.append(addr)
        # One seeded in-extent word that no register or memory owns.
        self.inmap_hole: int = rng.choice(INMAP_DRAW)
        # CHK-ABR-SIZE-RD32: two distinct non-zero values for the two counters.
        self.rd32_words: list[int] = []
        while len(self.rd32_words) < 2:
            w = rng.getrandbits(32)
            if w and w not in self.rd32_words:
                self.rd32_words.append(w)

    def summary(self) -> str:
        return (
            f"seed={self.seed} count_prime=0x{self.count_prime:08x} "
            f"count_words={[hex(w) for w in self.count_words]} "
            f"dead_rand={[hex(a) for a in self.dead_rand]} "
            f"inmap_hole=0x{self.inmap_hole:08x} "
            f"rd32_words={[hex(w) for w in self.rd32_words]}"
        )


@pyuvm.test()
class sep_abr_access_size_test(sep_base_test):
    """ABR 64-bit, narrow and partial-strobe accesses follow [[abr-access-size]]."""

    required_evidence = (
        "CHK-ABR-ID-REF",
        "CHK-ABR-SIZE-RD32",
        "CHK-ABR-SIZE-RD64",
        "CHK-ABR-SIZE-RD64-UNALIGNED",
        "CHK-ABR-SIZE-RD-NARROW",
        "CHK-ABR-SIZE-WR32",
        "CHK-ABR-SIZE-WR64-FULL",
        "CHK-ABR-SIZE-WR64-LO",
        "CHK-ABR-SIZE-WR64-HI",
        "CHK-ABR-SIZE-WR32-HI",
        "CHK-ABR-SIZE-WR-PARTIAL",
        "CHK-ABR-SIZE-WR64-MIXED",
        "CHK-ABR-SIZE-RD-NARROW-RW",
        "CHK-ABR-UNPOP-RD",
        "CHK-ABR-UNPOP-WR",
        "CHK-ABR-UNPOP-PARTIAL",
        "CHK-ABR-INMAP-HOLE",
        "CHK-ABR-SIZE-RESTORE",
        "CHK-ABR-NAME0-WRITE",
        "CHK-ABR-AHB-HRESP",
    )

    async def _name0_write(self) -> None:
        # --- CHK-ABR-NAME0-WRITE ----------------------------------------------
        reg = MLDSA_NAME0
        before = await self._rd(reg.addr)
        assert before.resp == RESP_OKAY and before.data == reg.value, (
            f"CHK-ABR-NAME0-WRITE FAIL: identity read of {reg.name} at 0x{reg.addr:08x} "
            f"returned {before.resp_name} 0x{before.data:08x}, expected OKAY with the "
            f"captured 0x{reg.value:08x}"
        )
        data = ~before.data & 0xFFFF_FFFF
        wr = await self._wr(reg.addr, data)
        after = await self._rd(reg.addr)
        line = (
            f"resp={wr.resp_name} before=0x{before.data:08x} wdata=0x{data:08x} "
            f"after={after.resp_name} 0x{after.data:08x}"
        )
        assert wr.resp == RESP_OKAY and after.resp == RESP_OKAY and after.data == before.data, (
            f"CHK-ABR-NAME0-WRITE FAIL: 32-bit full-strobe write at offset 0x0 ({reg.name}, "
            f"0x{reg.addr:08x}): {line}; expected B OKAY and the identity unchanged"
        )
        self.logger.info(
            "CHK-ABR-NAME0-WRITE PASS: a 32-bit full-strobe write at offset 0x0 reaches the "
            "read-only %s, answers OKAY and leaves its value unchanged: %s",
            reg.name,
            line,
        )

    async def _passed(self, *cells: str) -> None:
        """Write the x_abr_access cells a passed check graded to crypto_bus_pass.

        Called only after the PASS line of that check. One clk_i edge first,
        so the sampler has marked the cell of the last graded access as seen.
        The bits are then held for LABEL_HOLD_CYCLES clk_i edges, so each one
        rises while the graded window is open, and go back to 0 for the next
        check.
        """
        mask = 0
        for name in cells:
            mask |= 1 << (CRYPTO_BUS_PASS_ABR_ACCESS + X_ABR_ACCESS[name])
        await RisingEdge(self.clk)
        set_crypto_bus_pass(mask, self.logger)
        await ClockCycles(self.clk, LABEL_HOLD_CYCLES)
        set_crypto_bus_pass(0, self.logger)
        await RisingEdge(self.clk)

    def _ahb_counts(self) -> tuple[int, int, int]:
        """The bench AHB counters into ``abr_top``: transfers, wait clocks, error clocks."""
        top: Any = cocotb.top
        return (
            self.rd(top.abr_ahb_xfer_count_o),
            self.rd(top.abr_ahb_wait_count_o),
            self.rd(top.abr_ahb_err_count_o),
        )

    async def _one(self, acc: AbrAccess, expect: int) -> AbrAccess:
        """Issue ``acc``, tolerating exactly one monitor DECERR when ``expect`` is DECERR.

        Grades CHK-ABR-AHB-HRESP and CTRL-ABR-AHB-TAP on the access and logs
        INFO-ABR-AHB-RESP.
        """
        mon = self.env.axi_monitor
        if expect == RESP_DECERR:
            mon.arm_expected_decerr(1)
        x0, w0, e0 = self._ahb_counts()
        acc = await self.abr.one(acc, refused=expect != RESP_OKAY)
        if expect == RESP_DECERR and acc.resp != RESP_DECERR:
            mon.release_expected_decerr(1)
        x1, w1, e1 = self._ahb_counts()
        what = f"addr=0x{acc.addr:08x} {acc.op} bytes={acc.nbytes} size={acc.size}"
        self.logger.info(
            "INFO-ABR-AHB-RESP %s resp=%s xfer_delta=%d wait_clocks=%d",
            what,
            acc.resp_name,
            x1 - x0,
            w1 - w0,
        )
        if e1 != e0:
            raise AssertionError(
                f"CHK-ABR-AHB-HRESP FAIL: {what} hresp_err_clocks={e1 - e0} "
                f"transfers={x1 - x0}, expected 0 (ABR never drives hresp to error)"
            )
        self._ahb_accesses += 1
        if (
            acc.resp == RESP_OKAY
            and acc.nbytes in (4, 8)
            and acc.addr % 4 == 0
            and acc.addr in OWNED_WORDS
        ):
            if x1 - x0 < 1:
                raise AssertionError(
                    f"CTRL-MISSING ABR-AHB-TAP: {what} xfer_delta={x1 - x0}, "
                    "expected >= 1 for a full-word access"
                )
            self._ahb_live += 1
        return acc

    async def _rd(
        self, addr: int, nbytes: int = 4, size: int = 2, *, expect: int = RESP_OKAY
    ) -> AbrAccess:
        acc = await self._one(AbrAccess(BUS, "rd", addr, nbytes, size), expect)
        self.logger.info("INFO-ABR-SIZE %s", acc.describe())
        return acc

    async def _wr(
        self, addr: int, data: int, nbytes: int = 4, size: int = 2, *, expect: int = RESP_OKAY
    ) -> AbrAccess:
        acc = await self._one(AbrAccess(BUS, "wr", addr, nbytes, size, wdata=data), expect)
        self.logger.info("INFO-ABR-SIZE %s strb=0x%02x", acc.describe(), _strobe(addr, nbytes))
        return acc

    async def _rd_beat(
        self, addr: int, nbytes: int, size: int, *, expect: int = RESP_OKAY
    ) -> tuple[AbrAccess, int | None]:
        """A read, and the whole 64-bit R beat the ``s_axi`` pins carried for it."""
        rec = self.watch.rec[BUS]
        seen = len(rec.r)
        acc = await self._rd(addr, nbytes=nbytes, size=size, expect=expect)
        # The test can resume on the R handshake edge before the watch has
        # recorded that edge.
        for _ in range(BEAT_WAIT_CYCLES):
            if len(rec.r) > seen:
                break
            await RisingEdge(self.clk)
        beats = rec.r[seen:]
        return acc, beats[0][3] if len(beats) == 1 else None

    async def _word(self, reg: AbrWord, *, chk: str) -> int:
        acc = await self._rd(reg.addr)
        assert acc.resp == RESP_OKAY, (
            f"{chk} FAIL: readback of {reg.name} returned {acc.resp_name}, expected OKAY"
        )
        data: int = acc.data
        return data

    async def _set(self, reg: AbrWord, value: int, *, chk: str) -> None:
        """Write one register at full width and require it to read back; ``chk``
        names the checker a mismatch fails."""
        acc = await self._wr(reg.addr, value)
        got = await self._word(reg, chk=chk)
        assert acc.resp == RESP_OKAY and got == value & reg.mask, (
            f"{chk} FAIL: {reg.name}: 32-bit write of 0x{value:08x} answered {acc.resp_name} and read "
            f"back 0x{got:08x}, expected 0x{value & reg.mask:08x}"
        )

    async def run_scenario(self) -> None:
        cfg = SepAbrAccessSizeCfg(self.random_seed())
        self.logger.info("abr access size: %s", cfg.summary())
        await self.bring_up_no_cpu()
        self._ahb_accesses = 0
        self._ahb_live = 0
        self.abr = SepAbrBus(self)
        await self.abr.capture_identity(BUS, lambda acc: self._one(acc, RESP_OKAY))
        top: Any = cocotb.top
        self.clk = top.clk_i
        self.watch = AbrBusWatch((BUS,))
        self.watch.start()

        try:
            entry = {
                reg.addr: await self._word(reg, chk="CHK-ABR-SIZE-RESTORE") for reg in RW_WORDS
            }
            self.logger.info(
                "INFO-ABR-SIZE entry values: %s",
                " ".join(f"{r.name}=0x{entry[r.addr]:08x}" for r in RW_WORDS),
            )

            # Graded window: from the first graded read to the end of
            # CHK-ABR-INMAP-HOLE. A failing check raises, and the finally
            # below closes the window before any later clock edge.
            open_graded_window(TEST, self.logger)
            await self._reads(cfg)
            await self._full_word_writes(cfg)
            await self._wide_writes(cfg)
            await self._partial_writes(cfg)
            await self._narrow_rw_reads(cfg)
            primes = await self._unpopulated(cfg)
            await self._inmap_holes(cfg, primes)
        finally:
            close_graded_window(self.logger)
            self.watch.stop()

        await self._name0_write()

        # --- CHK-ABR-SIZE-RESTORE ---------------------------------------------
        for reg in RW_WORDS:
            await self._set(reg, entry[reg.addr], chk="CHK-ABR-SIZE-RESTORE")
        self.logger.info(
            "CHK-ABR-SIZE-RESTORE PASS: %d registers read back their entry values",
            len(RW_WORDS),
        )

        # --- CHK-ABR-AHB-HRESP ------------------------------------------------
        if not self._ahb_live:
            raise AssertionError(
                f"CTRL-MISSING ABR-AHB-TAP: no full-word access raised the transfer count "
                f"over {self._ahb_accesses} accesses"
            )
        self.logger.info(
            "CTRL-ABR-AHB-TAP seen: %d full-word accesses each raised the transfer count",
            self._ahb_live,
        )
        self.logger.info(
            "CHK-ABR-AHB-HRESP PASS: %d accesses, the hresp error count did not move",
            self._ahb_accesses,
        )

    async def _reads(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-RD32 ------------------------------------------------
        for w in IDENTITY_WORDS:
            acc = await self._rd(w.addr)
            assert acc.resp == RESP_OKAY and acc.data == w.value, (
                f"CHK-ABR-SIZE-RD32 FAIL: {w.name} returned {acc.resp_name} "
                f"0x{acc.data:08x}, expected 0x{w.value:08x}"
            )
        # The golden of the counter reads is the value written, not a read: each
        # counter holds its own seeded value, and the two values differ.
        counters = (ERROR_COUNT, NOTIF_COUNT)
        for reg, value in zip(counters, cfg.rd32_words, strict=True):
            acc = await self._wr(reg.addr, value)
            assert acc.resp == RESP_OKAY, (
                f"CHK-ABR-SIZE-RD32 FAIL: 32-bit write of 0x{value:08x} to {reg.name} "
                f"answered {acc.resp_name}"
            )
        got: list[int] = []
        for reg, value in zip(counters, cfg.rd32_words, strict=True):
            acc = await self._rd(reg.addr)
            got.append(acc.data)
            assert acc.resp == RESP_OKAY and acc.data == value & reg.mask, (
                f"CHK-ABR-SIZE-RD32 FAIL: 32-bit read of {reg.name} returned "
                f"{acc.resp_name} 0x{acc.data:08x}, expected the written 0x{value & reg.mask:08x}"
            )
        self.logger.info(
            "CHK-ABR-SIZE-RD32 PASS: %d identity words each read their captured value at "
            "AxSIZE=2; %s read 0x%08x and %s read 0x%08x at AxSIZE=2, the values written to "
            "them",
            len(IDENTITY_WORDS),
            ERROR_COUNT.name,
            got[0],
            NOTIF_COUNT.name,
            got[1],
        )
        await self._passed("rd32")

        # --- CHK-ABR-SIZE-RD64 ------------------------------------------------
        pairs = list(IDENTITY_PAIRS)
        for lo, hi in pairs:
            acc = await self._rd(lo.addr, nbytes=8, size=3)
            want = (hi.value << 32) | lo.value
            assert acc.resp == RESP_OKAY and acc.data == want, (
                f"CHK-ABR-SIZE-RD64 FAIL: 64-bit read at {lo.name} returned "
                f"{acc.resp_name} 0x{acc.data:016x}, expected {{{hi.name},{lo.name}}} "
                f"= 0x{want:016x}"
            )
        self.logger.info(
            "CHK-ABR-SIZE-RD64 PASS: %d 64-bit reads each returned {high word, low word} "
            "of the two registers they cover",
            len(pairs),
        )
        await self._passed("rd64_aligned")

        # --- CHK-ABR-SIZE-RD64-UNALIGNED --------------------------------------
        # AxSIZE=3 at an address with addr[2]=1: the transfer covers one
        # register, the upper half of the granule.
        for _lo, hi in pairs:
            acc, beat = await self._rd_beat(hi.addr, nbytes=4, size=3)
            want_beat = _in_lanes(hi.addr, hi.value)
            assert acc.resp == RESP_OKAY and acc.data == hi.value and beat == want_beat, (
                f"CHK-ABR-SIZE-RD64-UNALIGNED FAIL: AxSIZE=3 read at {hi.name} "
                f"(0x{hi.addr:08x}) returned {acc.resp_name} 0x{acc.data:08x} in "
                f"{_beat_txt(beat)}, expected 0x{hi.value:08x} in R beat 0x{want_beat:016x}"
            )
        self.logger.info(
            "CHK-ABR-SIZE-RD64-UNALIGNED PASS: %d AxSIZE=3 reads starting at the upper "
            "word returned that word, with the lower four byte lanes of the R beat zero",
            len(pairs),
        )
        await self._passed("rd64_bit2")

        # --- CHK-ABR-SIZE-RD-NARROW -------------------------------------------
        cells = 0
        for lo, _hi in pairs[:2]:
            for size, nbytes in ((0, 1), (1, 2)):
                for off in range(0, 8, nbytes):
                    addr = lo.addr + off
                    acc, beat = await self._rd_beat(addr, nbytes, size)
                    want = identity_bytes(addr, nbytes)
                    want_beat = _in_lanes(addr, want)
                    assert acc.resp == RESP_OKAY and acc.data == want and beat == want_beat, (
                        f"CHK-ABR-SIZE-RD-NARROW FAIL: {nbytes}-byte read at 0x{addr:08x} "
                        f"returned {acc.resp_name} 0x{acc.data:0{2 * nbytes}x} in "
                        f"{_beat_txt(beat)}, expected 0x{want:0{2 * nbytes}x} in R beat "
                        f"0x{want_beat:016x}"
                    )
                    cells += 1
        self.logger.info(
            "CHK-ABR-SIZE-RD-NARROW PASS: %d byte and halfword reads over the ML-DSA "
            "NAME and VERSION granules each returned the addressed bytes, with every other "
            "byte lane of the R beat zero",
            cells,
        )
        await self._passed("rd_narrow_b", "rd_narrow_h")

    async def _full_word_writes(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-WR32 ------------------------------------------------
        # Each register walked to its all-ones mask and back to zero, so a
        # register that stores nothing cannot pass.
        for reg in (GLOBAL_INTR_EN, ERROR_INTR_EN):
            await self._set(reg, reg.mask, chk="CHK-ABR-SIZE-WR32")
            await self._set(reg, 0, chk="CHK-ABR-SIZE-WR32")
        for word in cfg.count_words:
            await self._set(ERROR_COUNT, word, chk="CHK-ABR-SIZE-WR32")
        self.logger.info(
            "CHK-ABR-SIZE-WR32 PASS: 32-bit writes land on %s, %s and %s",
            GLOBAL_INTR_EN.name,
            ERROR_INTR_EN.name,
            ERROR_COUNT.name,
        )
        await self._passed("wr32")

    async def _pair(self, *, chk: str) -> tuple[int, int]:
        acc = await self._rd(GLOBAL_INTR_EN.addr, nbytes=8, size=3)
        assert acc.resp == RESP_OKAY, (
            f"{chk} FAIL: 64-bit read of the pair returned {acc.resp_name}, expected OKAY"
        )
        return acc.data & 0xFFFF_FFFF, acc.data >> 32

    async def _wide_writes(self, cfg: SepAbrAccessSizeCfg) -> None:
        lo_reg, hi_reg = GLOBAL_INTR_EN, ERROR_INTR_EN
        base = lo_reg.addr

        # --- CHK-ABR-SIZE-WR64-FULL -------------------------------------------
        await self._set(lo_reg, 0, chk="CHK-ABR-SIZE-WR64-FULL")
        await self._set(hi_reg, 0, chk="CHK-ABR-SIZE-WR64-FULL")
        acc = await self._wr(base, (hi_reg.mask << 32) | lo_reg.mask, nbytes=8, size=3)
        lo = await self._word(lo_reg, chk="CHK-ABR-SIZE-WR64-FULL")
        hi = await self._word(hi_reg, chk="CHK-ABR-SIZE-WR64-FULL")
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-FULL")
        assert acc.resp == RESP_OKAY and (lo, hi) == (lo_reg.mask, hi_reg.mask) == pair, (
            f"CHK-ABR-SIZE-WR64-FULL FAIL: 64-bit write of {{0x{hi_reg.mask:x},"
            f"0x{lo_reg.mask:x}}} at 0x{base:08x} answered {acc.resp_name}; words read "
            f"back lo=0x{lo:08x} hi=0x{hi:08x}, 64-bit read {pair}"
        )
        # The counter's upper neighbour owns no register: its half of the beat
        # is discarded and it reads zero, while the low half lands whole.
        acc = await self._wr(
            ERROR_COUNT.addr, (cfg.upper_junk << 32) | cfg.count_prime, nbytes=8, size=3
        )
        cnt = await self._word(ERROR_COUNT, chk="CHK-ABR-SIZE-WR64-FULL")
        wide = await self._rd(ERROR_COUNT.addr, nbytes=8, size=3)
        assert acc.resp == RESP_OKAY and cnt == cfg.count_prime and wide.data == cnt, (
            f"CHK-ABR-SIZE-WR64-FULL FAIL: 64-bit write of 0x{cfg.count_prime:08x} to "
            f"{ERROR_COUNT.name} answered {acc.resp_name}; counter reads 0x{cnt:08x}, "
            f"64-bit read 0x{wide.data:016x}"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-FULL PASS: a full-strobe 64-bit write lands both words of "
            "the %s/%s pair, and all 32 bits of the low word on %s",
            lo_reg.name,
            hi_reg.name,
            ERROR_COUNT.name,
        )
        await self._passed("wr64_full", "rd64_aligned")

        # --- CHK-ABR-SIZE-WR64-LO ---------------------------------------------
        # AxSIZE=3, WSTRB=0x0F: the upper word's half of the split beat has no
        # byte enabled and must complete without touching that register.
        acc = await self._wr(base, 0, nbytes=4, size=3)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-LO")
        assert acc.resp == RESP_OKAY and pair == (0, hi_reg.mask), (
            f"CHK-ABR-SIZE-WR64-LO FAIL: AxSIZE=3 WSTRB=0x0F write of 0 answered "
            f"{acc.resp_name}; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}, expected "
            f"lo=0 hi=0x{hi_reg.mask:x}"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-LO PASS: AxSIZE=3 WSTRB=0x0F wrote %s alone, OKAY, %s unchanged",
            lo_reg.name,
            hi_reg.name,
        )
        await self._passed("wr64_one_word", "rd64_aligned")

        # --- CHK-ABR-SIZE-WR64-HI ---------------------------------------------
        await self._set(lo_reg, lo_reg.mask, chk="CHK-ABR-SIZE-WR64-HI")
        acc = await self._wr(hi_reg.addr, 0, nbytes=4, size=3)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-HI")
        assert acc.resp == RESP_OKAY and pair == (lo_reg.mask, 0), (
            f"CHK-ABR-SIZE-WR64-HI FAIL: AxSIZE=3 WSTRB=0xF0 write of 0 at "
            f"0x{hi_reg.addr:08x} answered {acc.resp_name}; pair reads lo=0x{pair[0]:x} "
            f"hi=0x{pair[1]:x}, expected lo=0x{lo_reg.mask:x} hi=0"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-HI PASS: AxSIZE=3 WSTRB=0xF0 wrote %s alone, OKAY, %s unchanged",
            hi_reg.name,
            lo_reg.name,
        )
        await self._passed("rd64_aligned")

        # --- CHK-ABR-SIZE-WR32-HI ---------------------------------------------
        acc = await self._wr(hi_reg.addr, hi_reg.mask, nbytes=4, size=2)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR32-HI")
        assert acc.resp == RESP_OKAY and pair == (lo_reg.mask, hi_reg.mask), (
            f"CHK-ABR-SIZE-WR32-HI FAIL: AxSIZE=2 WSTRB=0xF0 write at 0x{hi_reg.addr:08x} "
            f"answered {acc.resp_name}; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}"
        )
        await self._wr(hi_reg.addr, 0, nbytes=4, size=2)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR32-HI")
        assert pair == (lo_reg.mask, 0), (
            f"CHK-ABR-SIZE-WR32-HI FAIL: clearing {hi_reg.name} left pair {pair}"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR32-HI PASS: AxSIZE=2 writes at addr[2]=1 (WSTRB=0xF0) set and "
            "cleared %s, OKAY, %s unchanged",
            hi_reg.name,
            lo_reg.name,
        )
        await self._passed("wr32", "rd64_aligned")

    async def _partial_writes(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-WR-PARTIAL ------------------------------------------
        # (register, primed value, data written): the complement of the prime
        # on every byte, so a partial write that reached the register moves it.
        targets = (
            (GLOBAL_INTR_EN, GLOBAL_INTR_EN.mask, 0),
            (ERROR_INTR_EN, ERROR_INTR_EN.mask, 0),
            (ERROR_COUNT, cfg.count_prime, ~cfg.count_prime & 0xFFFF_FFFF),
        )
        cells = 0
        for reg, prime, data in targets:
            await self._set(reg, prime, chk="CHK-ABR-SIZE-WR-PARTIAL")
            for off, nbytes, size in PARTIAL_RUNS:
                addr = reg.addr + off
                chunk = (data >> (8 * off)) & ((1 << (8 * nbytes)) - 1)
                acc = await self._wr(addr, chunk, nbytes=nbytes, size=size, expect=RESP_SLVERR)
                got = await self._word(reg, chk="CHK-ABR-SIZE-WR-PARTIAL")
                assert acc.resp == RESP_SLVERR and got == prime, (
                    f"CHK-ABR-SIZE-WR-PARTIAL FAIL: {nbytes}-byte write at 0x{addr:08x} "
                    f"(WSTRB=0x{_strobe(addr, nbytes):02x}) answered {acc.resp_name}, "
                    f"expected SLVERR; {reg.name} reads 0x{got:08x}, primed 0x{prime:08x}"
                )
                cells += 1
        self.logger.info(
            "CHK-ABR-SIZE-WR-PARTIAL PASS: %d partial-word writes (8 strobe patterns on "
            "each of %d registers, both halves of the granule) answered SLVERR and left "
            "the register unchanged",
            cells,
            len(targets),
        )
        await self._passed("wr_partial_slverr")

        # --- CHK-ABR-SIZE-WR64-MIXED ------------------------------------------
        # A 64-bit beat whose strobe covers one word whole and the other in
        # part: two 32-bit accesses, low first. The whole word lands, the
        # partial one is refused, and the one response is the error.
        lo_reg, hi_reg = GLOBAL_INTR_EN, ERROR_INTR_EN
        await self._set(lo_reg, 0, chk="CHK-ABR-SIZE-WR64-MIXED")
        await self._set(hi_reg, hi_reg.mask, chk="CHK-ABR-SIZE-WR64-MIXED")
        acc = await self._wr(lo_reg.addr, lo_reg.mask, nbytes=7, size=3, expect=RESP_SLVERR)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-MIXED")
        assert acc.resp == RESP_SLVERR and pair == (lo_reg.mask, hi_reg.mask), (
            f"CHK-ABR-SIZE-WR64-MIXED FAIL: WSTRB=0x7F write answered {acc.resp_name}, "
            f"expected SLVERR; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}, expected "
            f"lo=0x{lo_reg.mask:x} (whole word written) hi=0x{hi_reg.mask:x} (refused)"
        )
        await self._set(lo_reg, lo_reg.mask, chk="CHK-ABR-SIZE-WR64-MIXED")
        acc = await self._wr(lo_reg.addr + 2, 0, nbytes=6, size=3, expect=RESP_SLVERR)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-MIXED")
        assert acc.resp == RESP_SLVERR and pair == (lo_reg.mask, 0), (
            f"CHK-ABR-SIZE-WR64-MIXED FAIL: WSTRB=0xFC write answered {acc.resp_name}, "
            f"expected SLVERR; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}, expected "
            f"lo=0x{lo_reg.mask:x} (refused) hi=0 (whole word written)"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-MIXED PASS: WSTRB=0x7F and 0xFC each wrote the whole word "
            "they cover, left the partial word unchanged, and answered SLVERR"
        )
        await self._passed("wr64_mixed", "rd64_aligned")

    async def _narrow_rw_reads(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-RD-NARROW-RW ----------------------------------------
        await self._set(ERROR_COUNT, cfg.count_prime, chk="CHK-ABR-SIZE-RD-NARROW-RW")
        cells = 0
        for size, nbytes in ((0, 1), (1, 2)):
            for off in range(0, 4, nbytes):
                addr = ERROR_COUNT.addr + off
                acc, beat = await self._rd_beat(addr, nbytes, size)
                want = (cfg.count_prime >> (8 * off)) & ((1 << (8 * nbytes)) - 1)
                want_beat = _in_lanes(addr, want)
                assert acc.resp == RESP_OKAY and acc.data == want and beat == want_beat, (
                    f"CHK-ABR-SIZE-RD-NARROW-RW FAIL: {nbytes}-byte read at +{off} of "
                    f"{ERROR_COUNT.name} returned {acc.resp_name} 0x{acc.data:x} in "
                    f"{_beat_txt(beat)}, expected 0x{want:x} in R beat 0x{want_beat:016x}"
                )
                cells += 1
        self.logger.info(
            "CHK-ABR-SIZE-RD-NARROW-RW PASS: %d byte and halfword reads of %s = 0x%08x "
            "returned the addressed bytes, with every other byte lane of the R beat zero",
            cells,
            ERROR_COUNT.name,
            cfg.count_prime,
        )
        await self._passed("rd_narrow_b", "rd_narrow_h")

    async def _live_image(self, primes: dict[int, int], *, chk: str) -> list[str]:
        """Every graded register against its primed or captured value."""
        moved = []
        for reg in RW_WORDS:
            got = await self._word(reg, chk=chk)
            if got != primes[reg.addr]:
                moved.append(f"{reg.name} 0x{primes[reg.addr]:08x}->0x{got:08x}")
        for w in IDENTITY_WORDS:
            got = await self._word(w, chk=chk)
            if got != w.value:
                moved.append(f"{w.name} 0x{w.value:08x}->0x{got:08x}")
        return moved

    async def _unpopulated(self, cfg: SepAbrAccessSizeCfg) -> dict[int, int]:
        """Unpopulated offsets past the register map, per [[abr-aperture-decode]]."""
        dead = (*DEAD_WORDS, *cfg.dead_rand)
        # Prime every read-write register with a value that has a set bit in
        # every byte it holds, so an aliased read returns data and an aliased
        # write that lands on any byte moves it. The _set readbacks are the
        # live control: the same registers accept a word write here.
        primes = {
            GLOBAL_INTR_EN.addr: GLOBAL_INTR_EN.mask,
            ERROR_INTR_EN.addr: ERROR_INTR_EN.mask,
            NOTIF_INTR_EN.addr: NOTIF_INTR_EN.mask,
            ERROR_COUNT.addr: cfg.count_prime,
            NOTIF_COUNT.addr: ~cfg.count_prime & 0xFFFF_FFFF,
        }
        for reg in RW_WORDS:
            await self._set(reg, primes[reg.addr], chk="CHK-ABR-UNPOP-RD")
        self.logger.info(
            "INFO-ABR-UNPOP live control: %d read-write registers primed and read back; "
            "probing %d dead words past +0x%x (%s)",
            len(RW_WORDS),
            len(dead),
            ABR_MAP_END,
            " ".join(f"0x{a:08x}" for a in dead),
        )

        # --- CHK-ABR-UNPOP-RD -------------------------------------------------
        stated: set[str] = set()
        for addr in dead:
            exp = _unbacked(addr, "r")
            stated.add(exp.cell)
            refused = exp.resp != RESP_OKAY
            acc, beat = await self._rd_beat(addr, 4, 2, expect=exp.resp)
            # The map states every lane of an OKAY beat (zero) but only the
            # addressed word of a refused one.
            assert acc.resp == exp.resp and acc.data == exp.rdata and (refused or beat == 0), (
                f"CHK-ABR-UNPOP-RD FAIL: 32-bit read at unpopulated 0x{addr:08x} returned "
                f"{acc.resp_name} 0x{acc.data:08x} in {_beat_txt(beat)}; the SEP memory map "
                f"states {exp.cell} ({exp.row}, {exp.column})"
            )
        self.logger.info(
            "CHK-ABR-UNPOP-RD PASS: %d 32-bit reads past the register map answered as the "
            "SEP memory map states (%s), while every read-write register held a nonzero value",
            len(dead),
            "; ".join(sorted(stated)),
        )
        await self._passed("past_extent_rd")

        # --- CHK-ABR-UNPOP-WR -------------------------------------------------
        for addr in dead:
            exp_wr, exp_rd = _unbacked(addr, "w"), _unbacked(addr, "r")
            # All ones moves a counter primed with no 0xFF byte; zero moves an
            # enable register primed with its whole mask.
            acc = await self._wr(addr, 0xFFFF_FFFF, expect=exp_wr.resp)
            back = await self._rd(addr, expect=exp_rd.resp)
            zero = await self._wr(addr, 0, expect=exp_wr.resp)
            moved = await self._live_image(primes, chk="CHK-ABR-UNPOP-WR")
            assert (
                acc.resp == exp_wr.resp
                and back.resp == exp_rd.resp
                and back.data == exp_rd.rdata
                and zero.resp == exp_wr.resp
            ), (
                f"CHK-ABR-UNPOP-WR FAIL: word writes of 0xffffffff and 0x0 at unpopulated "
                f"0x{addr:08x} answered {acc.resp_name} and {zero.resp_name}, and the word "
                f"reads back {back.resp_name} 0x{back.data:08x}; the SEP memory map states "
                f"{exp_wr.cell} ({exp_wr.row}, {exp_wr.column})"
            )
            assert not moved, (
                f"CHK-ABR-UNPOP-WR FAIL: word writes at unpopulated 0x{addr:08x} moved "
                f"live register(s): {', '.join(moved)}"
            )
        self.logger.info(
            "CHK-ABR-UNPOP-WR PASS: all-ones and zero word writes at %d words past the register "
            "map answered and read back as the SEP memory map states, and left all %d read-write and %d identity "
            "registers unchanged",
            len(dead),
            len(RW_WORDS),
            len(IDENTITY_WORDS),
        )
        await self._passed("past_extent_wr", "past_extent_rd")

        # --- CHK-ABR-UNPOP-PARTIAL --------------------------------------------
        fails: list[str] = []
        codes: set[int] = set()
        cells = 0
        for base in (ABR_BASE + ABR_MAP_END, ABR_BASE + ABR_WINDOW_SIZE - 4):
            for off, nbytes, size in DEAD_PARTIAL:
                addr = base + off
                want = _partial_resp(addr)
                codes.add(want)
                acc = await self._wr(
                    addr, (1 << (8 * nbytes)) - 1, nbytes=nbytes, size=size, expect=want
                )
                moved = await self._live_image(primes, chk="CHK-ABR-UNPOP-PARTIAL")
                cells += 1
                self.logger.info(
                    "INFO-ABR-UNPOP-PARTIAL %d-byte write at 0x%08x WSTRB=0x%02x -> %s",
                    nbytes,
                    addr,
                    _strobe(addr, nbytes),
                    acc.resp_name,
                )
                if acc.resp != want:
                    fails.append(
                        f"{nbytes}-byte write at 0x{addr:08x} "
                        f"(WSTRB=0x{_strobe(addr, nbytes):02x}) answered {acc.resp_name}, "
                        f"expected {RESP_NAME.get(want, str(want))}"
                    )
                if moved:
                    fails.append(f"{nbytes}-byte write at 0x{addr:08x} moved {', '.join(moved)}")
        assert not fails, (
            "CHK-ABR-UNPOP-PARTIAL FAIL: adams_bridge.adoc [[abr-aperture-decode]] refuses a "
            "partial-word write past the register map: " + "; ".join(fails)
        )
        self.logger.info(
            "CHK-ABR-UNPOP-PARTIAL PASS: %d partial-word writes past the register map "
            "were refused with %s and left every graded register unchanged",
            cells,
            "/".join(sorted(RESP_NAME.get(c, str(c)) for c in codes)),
        )
        await self._passed("past_extent_partial_wr")
        return primes

    async def _inmap_holes(self, cfg: SepAbrAccessSizeCfg, primes: dict[int, int]) -> None:
        """In-extent words that no register or memory owns, per [[abr-aperture-decode]]."""
        # --- CHK-ABR-INMAP-HOLE -----------------------------------------------
        # hw/sys/sep/doc/adams_bridge.adoc:112-113: a malformed ABR register
        # address inside the extent returns no bus error. The response codes
        # and the read data (0x0) are the default hole response of the SEP
        # register description, hw/sys/sep/regs/include/sep_memory_map.rdl:11,16
        # (ocah_hole_resp, which the abr lines :38-39 do not override), read through
        # env/sep_decode_resp.py. Each word is read, written with all ones and read
        # back (no storage at the word), written with zero (an aliased write
        # clears bits of a primed register), and every graded
        # register is read against its primed or captured value. Positive
        # probe: one AW handshake at the word on the s_axi pins per write.
        rec = self.watch.rec[BUS]
        lines: list[str] = []
        for addr in (INMAP_COUNTER_HOLE, cfg.inmap_hole):
            exp_rd, exp_wr = _unbacked(addr, "r"), _unbacked(addr, "w")
            want_beat = _in_lanes(addr, exp_rd.rdata)
            rd, beat = await self._rd_beat(addr, 4, 2, expect=exp_rd.resp)
            aw_mark = len(rec.aw)
            wr_ones = await self._wr(addr, 0xFFFF_FFFF, expect=exp_wr.resp)
            back = await self._rd(addr, expect=exp_rd.resp)
            wr_zero = await self._wr(addr, 0, expect=exp_wr.resp)
            aw_hits = sum(1 for _cyc, _id, a in rec.aw[aw_mark:] if a == addr)
            moved = await self._live_image(primes, chk="CHK-ABR-INMAP-HOLE")
            line = (
                f"0x{addr:08x}: rd {rd.resp_name} 0x{rd.data:08x} {_beat_txt(beat)}; "
                f"wr 0xffffffff {wr_ones.resp_name}; readback {back.resp_name} "
                f"0x{back.data:08x}; wr 0x0 {wr_zero.resp_name}; aw_seen={aw_hits}; "
                f"moved={moved or 'none'}"
            )
            assert (
                rd.resp == exp_rd.resp
                and rd.data == exp_rd.rdata
                and beat == want_beat
                and wr_ones.resp == exp_wr.resp
                and back.resp == exp_rd.resp
                and back.data == exp_rd.rdata
                and wr_zero.resp == exp_wr.resp
                and aw_hits == 2
                and not moved
            ), (
                f"CHK-ABR-INMAP-HOLE FAIL: {line}; the SEP memory map states {exp_rd.cell} "
                f"(sep_memory_map.rdl:11,16, {exp_rd.row}, {exp_rd.column}), R beat "
                f"0x{want_beat:016x}, two AW handshakes, no graded register moved"
            )
            lines.append(line)
        self.logger.info(
            "CHK-ABR-INMAP-HOLE PASS: AxSIZE=2 accesses at %d in-extent words no register "
            "or memory owns answered as the SEP memory map states (%s, sep_memory_map.rdl:11,16) "
            "and moved no graded register: %s",
            len(lines),
            _unbacked(INMAP_COUNTER_HOLE, "r").cell,
            " | ".join(lines),
        )
        await self._passed("inmap_hole_rd", "inmap_hole_wr")
