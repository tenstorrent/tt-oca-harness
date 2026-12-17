# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""eFuse program x write-lock matrix config (spare/test field only).

Every invocation walks unlocked-program then write-lock-reject on **each** of
SPARE0..SPARE7, in order. Never LC_STATE. Lock slot n owns write-lock at bit 2n
of the 96-bit LOCKS+LOCKS_SPARE vector (``hw/sys/sep/doc/otp_fuse_controller.adoc``:
``LOCKS`` slots 0–31, ``LOCKS_SPARE`` slots 32–42). Spare k is slot 33+k, so
its write-lock is vector bit (33+k)*2. ``LOCKS`` is OTP word 0 of the generated
map, so a vector bit is also the OTP bit that the walk programs to set the lock.
The same slot map lives in ``env/sep_locked_field_irq.py``, which takes the
spare count from the generated eFuse map.

Walking all eight spares in order makes the slot numbering falsifiable and the
walk a containment proof: spare k+1 is programmed after spare k is locked, so a
lock that reaches beyond its own slot fails the next iteration.

Only the bit offsets within each spare stay seed-selected; which spares are
visited does not depend on the seed. The offsets of spare 7 cover all 192 bits of
slot 40, ``SPARE7`` and then ``SPARE7_HI``.
"""

from __future__ import annotations

from env.sep_efuse_image import SepEfuseImage
from env.sep_locked_field_irq import SPARE_COUNT, spare_slot_fields, spare_write_lock_bit
from env.sep_seeded_rng import SepSeededRng


def spare_field_name(spare_idx: int) -> str:
    return f"SPARE{spare_idx}"


def field_bit_addr(field_name: str, bit_offset: int) -> int:
    """Global OTP bit index of ``field_name[bit_offset]``."""
    fld = SepEfuseImage.field(field_name)
    nbits = fld.n_words * 32
    if not 0 <= bit_offset < nbits:
        raise ValueError(f"{field_name} bit {bit_offset} out of range 0..{nbits - 1}")
    return fld.word * 32 + bit_offset


def spare_slot_bits(spare_idx: int) -> int:
    """Bits under the lock slot of spare ``spare_idx``, over ``spare_slot_fields``."""
    return sum(SepEfuseImage.field(f).n_words * 32 for f in spare_slot_fields(spare_idx))


def spare_slot_bit_addr(spare_idx: int, bit_offset: int) -> int:
    """Global OTP bit index of bit ``bit_offset`` of the slot span of spare ``spare_idx``."""
    for f in spare_slot_fields(spare_idx):
        nbits = SepEfuseImage.field(f).n_words * 32
        if bit_offset < nbits:
            return field_bit_addr(f, bit_offset)
        bit_offset -= nbits
    raise ValueError(f"spare {spare_idx} slot bit out of range 0..{spare_slot_bits(spare_idx) - 1}")


class SepEfuseSpareCell:
    """One spare's program / lock / reject addresses."""

    def __init__(self, spare_idx: int, program_bit: int, reject_bit: int) -> None:
        self.spare_idx = spare_idx
        self.field = spare_field_name(spare_idx)
        self.fields = list(spare_slot_fields(spare_idx))
        self.program_bit = program_bit
        self.reject_bit = reject_bit
        self.lock_bit = spare_write_lock_bit(spare_idx)
        self.program_addr = spare_slot_bit_addr(spare_idx, program_bit)
        self.reject_addr = spare_slot_bit_addr(spare_idx, reject_bit)
        assert self.field != "LC_STATE"
        locks = SepEfuseImage.field("LOCKS")
        if locks.word != 0:
            raise ValueError(
                f"LOCKS is OTP word {locks.word}, not 0: lock-vector bit {self.lock_bit} "
                "is not the OTP bit that sets the write-lock"
            )

    def summary(self) -> str:
        return (
            f"{self.field} program_bit={self.program_bit} "
            f"reject_bit={self.reject_bit} write_lock_otp_bit={self.lock_bit}"
        )


class SepEfuseProgramLockCfg:
    """Single source of truth for the spare-field lock x program walk."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed)
        self.cells: list[SepEfuseSpareCell] = []
        for spare_idx in range(SPARE_COUNT):
            nbits = spare_slot_bits(spare_idx)
            program_bit = rng.randrange(nbits)
            reject_bit = rng.randrange(nbits)
            if reject_bit == program_bit:
                reject_bit = (program_bit + 1) % nbits
            self.cells.append(SepEfuseSpareCell(spare_idx, program_bit, reject_bit))

    @property
    def fields(self) -> list[str]:
        return [f for c in self.cells for f in c.fields]

    def summary(self) -> str:
        return f"seed={self.seed} spares={SPARE_COUNT} " + "; ".join(
            c.summary() for c in self.cells
        )


def _selftest() -> None:
    assert spare_write_lock_bit(0) == 66
    # Slot 40, the last spare slot in otp_fuse_controller.adoc.
    assert spare_write_lock_bit(7) == 80
    fld = SepEfuseImage.field("SPARE0")
    assert field_bit_addr("SPARE0", 0) == fld.word * 32
    cfg = SepEfuseProgramLockCfg(1)
    assert SPARE_COUNT == 8, f"walk covers {SPARE_COUNT} spares, spec gives SPARE0..SPARE7"
    # Every spare is visited, whatever the seed -- that is the point of the walk.
    assert [c.spare_idx for c in cfg.cells] == list(range(SPARE_COUNT))
    assert cfg.fields == [f"SPARE{i}" for i in range(SPARE_COUNT)] + ["SPARE7_HI"]
    # Slot 40 is 192 bits: offset 128 is bit 0 of SPARE7_HI, 191 its last bit.
    assert spare_slot_bits(7) == 192 and spare_slot_bits(0) == 256
    hi = SepEfuseImage.field("SPARE7_HI")
    assert spare_slot_bit_addr(7, 128) == hi.word * 32
    assert spare_slot_bit_addr(7, 191) == hi.word * 32 + 63
    for c in cfg.cells:
        assert c.program_bit != c.reject_bit
        assert "LC_STATE" not in c.field
    # Each spare owns a distinct write-lock bit.
    assert len({c.lock_bit for c in cfg.cells}) == SPARE_COUNT


_selftest()
