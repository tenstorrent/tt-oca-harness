# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An alias-remap region marked valid, and its attributes held across a write.

`REGION_ATTRS` retains a field a write does not select. This leaf sets both
attribute bits on one region and then writes the other half of the register,
which is what puts that contract to the test.

**The region cannot match an address, by its own reset.** `alias_remap.rdl`
makes `REGION_END` "End of remap region (non-inclusive)", and the generated map
gives both `REGION_START` and `REGION_END` the reset `0x0`. A region whose end
is non-inclusive and equal to its start contains no address at all, so this
leaf **never writes either of them**: it leaves the window empty and touches
only `REGION_ATTRS`.

**The offset is zero when `valid` is set.** `REGION_ATTRS.offset` is "added to
bits [55:12] of the input address when it falls within the remap region", and
the guard read requires it at its reset of zero. The low-half write that
follows stores a non-zero offset; the empty window is what keeps that offset
from applying to any address.

**Nothing else is remapping.** All eight regions are read first and every one
must have `valid` clear, so the region this leaf marks valid is the only one in
the block, and no rule of somebody else's can be what the readbacks below
report.

The sequence then sets `cacheable` and `valid` together, reads the register
back as a guard before depending on it, writes **only the low half** of the
register with a non-zero pattern -- the half bits [31:12] of `offset` occupy,
with the byte lanes of `cacheable` and `valid` deasserted -- and requires the
pattern to read back in `offset` (`alias_remap.rdl`: `offset` [55:12] is
`sw = rw`), so the write is shown to land, with both attribute bits still set,
which is the retain behaviour of a field the write did not select.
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

# The word of the low-half write. `alias_remap.rdl` makes `offset` [55:12]
# `sw = rw`, so bits [31:12] of this word have to read back in the field; bits
# [11:0] carry no field and are written 0.
_LOW_PATTERN = 0x5A5A_5000

_ACCESSES = 8 + 2 + 4 + 2 + 2 + 2


class smc_alias_remap_region_attrs_test_seq(SmcCsrSeq):
    """Mark one empty alias-remap region valid and hold its attributes."""

    def __init__(self, name: str = "smc_alias_remap_region_attrs_test_seq") -> None:
        super().__init__(name)
        self.regions_checked = 0
        self.attrs_held = 0
        self.attrs_at_reset = 0

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        count = smc_addr(_ATTRS_NUM)
        assert _REGION < count, f"the map declares {count} regions, so there is no {_REGION}"
        assert ALIAS_REMAP_ATTRS_OFFSET & _LOW_HALF, (
            "the offset field does not reach the low half of the register, so a write of "
            "that half would not be the write this leaf needs"
        )
        low_offset = _LOW_PATTERN & ALIAS_REMAP_ATTRS_OFFSET
        assert low_offset == _LOW_PATTERN, (
            f"the low-half pattern 0x{_LOW_PATTERN:08x} has bits outside the offset field "
            f"(0x{ALIAS_REMAP_ATTRS_OFFSET:x}), so its readback would not be the written word"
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
        # deasserted, so a field that retains has to keep its value across this
        # write. The word is not zero, so the offset readback shows the write
        # landed: a dropped write would leave the offset at the zero the guard
        # read required. The window is empty, so the offset applies to no address.
        await self.csr_write("ATTRS_LOW_HALF", attrs, _LOW_PATTERN, length=4)
        held = await self.csr_read("ATTRS_HELD", attrs, length=8)
        assert held & ALIAS_REMAP_ATTRS_OFFSET == low_offset, (
            f"REGION_ATTRS reads 0x{held:016x} after a four-byte write of 0x{_LOW_PATTERN:08x} "
            f"to its low half; offset [55:12] is sw = rw (alias_remap.rdl), so the field has "
            f"to read 0x{low_offset:x}, with the bits above the written half still zero"
        )
        assert held & _ATTR_BITS == _ATTR_BITS, (
            f"REGION_ATTRS reads 0x{held:016x} after a four-byte write of its low half; "
            f"that write did not select the lanes cacheable and valid sit in, so both have "
            f"to still be set"
        )
        self.attrs_held = 2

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
            "survived a four-byte write of 0x%08x to the half they do not occupy, which read "
            "back as offset 0x%x, before the register was restored to its reset and read back",
            self.regions_checked,
            _REGION,
            _LOW_PATTERN,
            low_offset,
        )
