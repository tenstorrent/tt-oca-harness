# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An alias-remap region marked valid, and its attributes held across a write.

This leaf sets both attribute bits on one region, writes the other half of
the register with a four-byte write, and requires both bits to still be set.
This compare does not decide how a narrow write is treated: it holds for a
block that ignores a write narrower than its access width and for one that
applies it per byte lane, and fails only if a lane the write does not strobe
changes. No document states which of the first two `REGION_ATTRS` does.

**The region cannot match an address, by its own reset.** `alias_remap.rdl`
makes `REGION_END` "End of remap region (non-inclusive)", and the generated map
gives both `REGION_START` and `REGION_END` the reset `0x0`. A region whose end
is non-inclusive and equal to its start contains no address at all, so this
leaf **never writes either of them**: it leaves the window empty and touches
only `REGION_ATTRS`.

**The offset is zero at the moment `valid` is set.** `REGION_ATTRS.offset` is
"added to bits [55:12] of the input address when it falls within the remap
region", and the guard read requires it at its reset of zero. A later 64-bit
write stores a non-zero offset; the empty window is what keeps that offset from
applying to any address.

**Nothing else is remapping.** All eight regions are read first and every one
must have `valid` clear, so the region this leaf marks valid is the only one in
the block, and no rule of somebody else's can be what the readbacks below
report.

The sequence then sets `cacheable` and `valid` together, reads the register
back as a guard before depending on it, writes **only the low half** of the
register with 0 -- the half bits [31:12] of `offset` occupy, with the byte
lanes of `cacheable` and `valid` deasserted -- and requires both attribute bits
to still be set and the offset to remain zero.

**A write shown to land is a 64-bit write.** `alias_remap.rdl` declares
`REGION_ATTRS` with `regwidth = 64; accesswidth = 64` and makes `offset` [55:12]
`sw = rw`. The sequence writes the whole register once, with both attribute
bits and a non-zero offset, and requires the offset to read back as written
with both attribute bits set. A dropped write would leave the offset at zero.

**What a four-byte write does to `offset` is logged, not graded.** A second
low-half write carries a non-zero word, and the register read after it is
printed without a compare. The RDL declares a 64-bit access width and no
document states what a write narrower than that does to a field of
`REGION_ATTRS`: for the remap tables `hw/sys/smc/doc/memmap.adoc` (Generated
Register Blocks) speaks of byte strobes only for bits that belong to no field.
`REGION_ATTRS` is then restored to its reset and read back.
"""

from __future__ import annotations

import cocotb

from .smc_addr_map import (
    ALIAS_REMAP_ATTRS_CACHEABLE,
    ALIAS_REMAP_ATTRS_OFFSET,
    ALIAS_REMAP_ATTRS_VALID,
    smc_addr,
    smc_indexed_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq

_ATTRS = "SMC_TOP_SMC_ALIAS_REMAP_WRAP_ALIAS_REMAP_REGION_REGION_ATTRS_BASE_ADDR"
_ATTRS_NUM = "SMC_TOP_SMC_ALIAS_REMAP_WRAP_ALIAS_REMAP_REGION_REGION_ATTRS_NUM"
_START = "SMC_TOP_SMC_ALIAS_REMAP_WRAP_ALIAS_REMAP_REGION_REGION_START_BASE_ADDR"
_END = "SMC_TOP_SMC_ALIAS_REMAP_WRAP_ALIAS_REMAP_REGION_REGION_END_BASE_ADDR"

# The region this leaf marks valid: the last one, which leaves every
# lower-numbered region untouched for anything that ranks them.
_REGION = 7

# Both attribute bits, and the half of the register they do not occupy.
_ATTR_BITS = ALIAS_REMAP_ATTRS_CACHEABLE | ALIAS_REMAP_ATTRS_VALID
_LOW_HALF = 0xFFFF_FFFF

# The offset of the 64-bit write. `alias_remap.rdl` makes `offset` [55:12]
# `sw = rw` in a register of `accesswidth = 64`, so the field has to read this
# value back; bits [11:0] carry no field and are written 0.
_FULL_OFFSET = 0x00A5_C3C3_3C3C_3000

# The word of the four-byte write whose effect is logged and not graded. Its
# bits [31:12] differ from those of `_FULL_OFFSET`, so the logged readback tells
# a low half that took the word from one that kept its value.
_LOW_PATTERN = 0x5A5A_5000

_ACCESSES = 8 + 2 + 4 + 2 + 2 + 2 + 2 + 2


class smc_alias_remap_region_attrs_test_seq(SmcCsrSeq):
    """Mark one empty alias-remap region valid and hold its attributes."""

    def __init__(self, name: str = "smc_alias_remap_region_attrs_test_seq") -> None:
        super().__init__(name)
        self.regions_checked = 0
        self.attrs_held = 0
        self.attrs_at_reset = 0
        self.offset_landed = 0

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        count = smc_addr(_ATTRS_NUM)
        assert _REGION < count, f"the map declares {count} regions, so there is no {_REGION}"
        assert ALIAS_REMAP_ATTRS_OFFSET & _LOW_HALF, (
            "the offset field does not reach the low half of the register, so a write of "
            "that half would not be the write this leaf needs"
        )
        assert _FULL_OFFSET and _FULL_OFFSET & ~ALIAS_REMAP_ATTRS_OFFSET == 0, (
            f"the offset 0x{_FULL_OFFSET:016x} of the 64-bit write has bits outside the "
            f"offset field (0x{ALIAS_REMAP_ATTRS_OFFSET:x}), so its readback would not be "
            f"the written value"
        )
        assert (_FULL_OFFSET ^ _LOW_PATTERN) & ALIAS_REMAP_ATTRS_OFFSET & _LOW_HALF, (
            "the four-byte word equals the low half of the 64-bit offset, so the logged "
            "readback could not tell whether the low half took it"
        )
        assert _ATTR_BITS & _LOW_HALF == 0, (
            f"the attribute bits 0x{_ATTR_BITS:x} reach the low half of the register, so "
            f"the write below would select their lanes instead of leaving them alone"
        )

        # Nothing else may be remapping, or a readback here could be its doing.
        for region in range(count):
            addr = smc_indexed_addr(_ATTRS, region)
            word = await self.csr_read(f"ATTRS{region}_IDLE", addr, length=8)
            assert word & ALIAS_REMAP_ATTRS_VALID == 0, (
                f"alias-remap region {region} reads 0x{word:016x} with valid already set "
                f"before this leaf wrote anything"
            )
            self.regions_checked += 1

        # The window is left at its reset, which is empty: `alias_remap.rdl`
        # makes REGION_END non-inclusive and both registers reset to zero.
        attrs = smc_indexed_addr(_ATTRS, _REGION)
        start = await self.csr_read("REGION_START", smc_indexed_addr(_START, _REGION), length=8)
        end = await self.csr_read("REGION_END", smc_indexed_addr(_END, _REGION), length=8)
        assert start == end, (
            f"alias-remap region {_REGION} spans 0x{start:x} to 0x{end:x}; this leaf marks "
            f"it valid only because a non-inclusive end equal to its start contains no "
            f"address, and that is no longer true"
        )

        # First with both attribute bits at their reset of 0. A four-byte write
        # at the low half leaves their lanes deasserted and they have to stay
        # clear; one at the upper half selects their lanes and writes 0 into
        # them, which is also what they already hold. Neither can open a remap:
        # `valid` stays 0 throughout.
        for tag, addr in (("ATTRS_RESET_LOW", attrs), ("ATTRS_RESET_UPPER", attrs + 4)):
            await self.csr_write(tag, addr, 0, length=4)
            word = await self.csr_read(f"{tag}_RB", attrs, length=8)
            assert word & _ATTR_BITS == 0, (
                f"REGION_ATTRS reads 0x{word:016x} after a four-byte write of 0 with "
                f"cacheable and valid at their reset; both have to still read 0"
            )
        self.attrs_at_reset = 2

        await self.csr_write("ATTRS_SET", attrs, _ATTR_BITS, length=8)
        guard = await self.csr_read("ATTRS_SET_RB", attrs, length=8)
        assert guard & _ATTR_BITS == _ATTR_BITS, (
            f"REGION_ATTRS reads 0x{guard:016x} after cacheable and valid were written; "
            f"both have to read back before anything can depend on them"
        )
        assert guard & ALIAS_REMAP_ATTRS_OFFSET == 0, (
            f"REGION_ATTRS reads 0x{guard:016x} with a non-zero offset; this leaf leaves "
            f"it at its reset so the remap adds nothing"
        )

        # The low half only: the byte lanes of cacheable and valid are
        # deasserted. The compare below holds for a block that ignores this
        # write and for one that applies it per byte lane; it fails only if a
        # lane the write does not strobe changes.
        await self.csr_write("ATTRS_LOW_HALF", attrs, 0, length=4)
        held = await self.csr_read("ATTRS_HELD", attrs, length=8)
        assert held & _ATTR_BITS == _ATTR_BITS, (
            f"REGION_ATTRS reads 0x{held:016x} after a four-byte write of its low half; "
            f"that write did not select the lanes cacheable and valid sit in, so both have "
            f"to still be set"
        )
        assert held & ALIAS_REMAP_ATTRS_OFFSET == 0, (
            f"REGION_ATTRS reads 0x{held:016x}; the low-half write carried zero, so the "
            f"offset has to remain zero"
        )
        self.attrs_held = 2

        # A write shown to land. alias_remap.rdl declares REGION_ATTRS with
        # `regwidth = 64; accesswidth = 64` and `offset` [55:12] `sw = rw`, so one
        # 64-bit write of both attribute bits and a non-zero offset has to read
        # back whole. A dropped write would leave the offset at the zero the read
        # above required. The window is empty, so the offset applies to no address.
        await self.csr_write("ATTRS_FULL", attrs, _ATTR_BITS | _FULL_OFFSET, length=8)
        full = await self.csr_read("ATTRS_FULL_RB", attrs, length=8)
        assert full & ALIAS_REMAP_ATTRS_OFFSET == _FULL_OFFSET, (
            f"REGION_ATTRS reads 0x{full:016x} after a 64-bit write of "
            f"0x{_ATTR_BITS | _FULL_OFFSET:016x}; offset [55:12] is sw = rw in a register of "
            f"accesswidth 64 (alias_remap.rdl), so the field has to read 0x{_FULL_OFFSET:x}"
        )
        assert full & _ATTR_BITS == _ATTR_BITS, (
            f"REGION_ATTRS reads 0x{full:016x} after a 64-bit write of "
            f"0x{_ATTR_BITS | _FULL_OFFSET:016x}; cacheable and valid were written set in the "
            f"same word, so both have to read set"
        )
        self.offset_landed = 1

        # Observation, not graded. alias_remap.rdl declares a 64-bit access width
        # and no document states what a narrower write does to a field of
        # REGION_ATTRS (for the remap tables hw/sys/smc/doc/memmap.adoc, Generated
        # Register Blocks, speaks of byte strobes only for bits that belong to no
        # field), so the register read after this four-byte write is printed and
        # nothing is required of it.
        await self.csr_write("ATTRS_NARROW_OBS", attrs, _LOW_PATTERN, length=4)
        seen = await self.csr_read("ATTRS_NARROW_OBS_RB", attrs, length=8)
        cocotb.log.info(
            "REGION_ATTRS narrow-write observation, not graded (no document defines a write "
            "narrower than accesswidth 64): held 0x%016x, a four-byte write of 0x%08x to the "
            "low half, then read 0x%016x",
            full,
            _LOW_PATTERN,
            seen,
        )

        await self.csr_write("ATTRS_RESTORE", attrs, 0, length=8)
        restored = await self.csr_read("ATTRS_RESTORE_RB", attrs, length=8, expected=0)
        assert restored == 0, (
            f"REGION_ATTRS reads 0x{restored:016x} after being restored; its RDL reset is 0"
        )

        assert self.regions_checked == count, (
            f"{self.regions_checked} of {count} regions checked idle"
        )
        assert self.accesses >= _ACCESSES, (
            f"the sequence issued {self.accesses} SEP_IN accesses, fewer than {_ACCESSES}"
        )
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, "no scoreboard on this sequence's env"

        cocotb.log.info(
            "CHK-ALIAS-REMAP-ATTRS-RETAIN: all %d alias-remap regions read with valid "
            "clear; on region %d cacheable and valid first held their reset of 0 across "
            "four-byte writes at each half of the register, and were then marked set over "
            "a window its own reset leaves empty, with the remap offset at zero, and "
            "survived a four-byte write of the half they do not occupy; a 64-bit write of "
            "both bits with offset field value 0x%x then read back whole, before the register "
            "was restored to its reset and read back",
            self.regions_checked,
            _REGION,
            _FULL_OFFSET,
        )
