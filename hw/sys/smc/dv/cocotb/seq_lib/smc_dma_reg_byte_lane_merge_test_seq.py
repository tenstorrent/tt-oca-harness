# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Full-width and half-register writes at every writable DMA register.

The fields written here are ``sw=rw`` in the register description, ``dma_ctrl.rdl`` of
the vendored iDMA overlay; the full-width compares rest on that. No .adoc file or
register description states the answer to a half-register write here. ``CHANGELOG.md``,
DMA control interface, is the only text that does. Each writable register takes:

1. a full-width read, which records what the register holds;
2. a full-width write of 0xBEEFC0DE, then a read that must hold the pattern in
   the writable bits and the recorded word everywhere else;
3. a two-byte write of the complemented pattern over the upper half, then one
   over the lower half; each must answer OKAY, and the read after it must hold
   the complement in the writable bits of the written half and the earlier word
   everywhere else;
4. a full-width write of the recorded word and a read that must return it.

Step 4 leaves the descriptor state as the sequence found it. No transfer is
started: the launch is a read of a `NEXT_ID` register, which is read-only and
outside the writable set, and the leaf reads nothing else.

The DST_ADDRESS_LO/HI pair then takes a 64-bit read and write with AxCACHE 0,
which reach the 32-bit block as two 32-bit accesses each: the read must return
the two words loaded before it, and the write must land each word in its
register.
"""

from __future__ import annotations

import cocotb

from .smc_csr_seq_utils import PAIR_HI_WORD, PAIR_LO_WORD, SmcCsrSeq
from .smc_rdl_regmap import RdlReg, rdl_register, rdl_registers_under

#: Each byte differs from the other three and from anything a descriptor holds,
#: so a byte that landed on the wrong lane, or not at all, shows in the readback.
_PATTERN = 0xBEEF_C0DE
_HALF_BYTES = 2
_HALF_MASK = 0xFFFF

_ACCESSES_PER_REGISTER = 9
_PAIR_ACCESSES = 12
# Writable dma_ctrl registers the generated map declares. The literal access floor of the test
# file (``min_csr_accesses``) already fails a run on a map that lost one; this floor fails
# before the sweep is counted and names the number of registers. A larger map passes.
_MIN_WRITABLE_REGISTERS = 19


class smc_dma_reg_byte_lane_merge_test_seq(SmcCsrSeq):
    """Write every writable DMA register full width and by halves, and read each write back."""

    def __init__(self, name: str = "smc_dma_reg_byte_lane_merge_test_seq") -> None:
        super().__init__(name)
        self.registers_checked = 0
        self.registers_changed = 0
        self.halves_changed = 0

    async def _merge_half(self, reg: RdlReg, offset: int, before: int, tag: str) -> int:
        """Write one half with the complemented pattern; return the merged word read back."""
        half = (~_PATTERN >> (offset * 8)) & _HALF_MASK
        taken = reg.rw_mask & (_HALF_MASK << (offset * 8))
        want = (before & ~taken) | (~_PATTERN & taken)
        label = f"{reg.path}:{tag}"
        resp = await self.csr_write_observed(label, reg.addr + offset, half, _HALF_BYTES)
        assert resp == 0, (
            f"{label}: a two-byte write at 0x{reg.addr + offset:08x} answered resp={resp}; the "
            f"DMA control interface merges a sub-word write and answers OKAY"
        )
        got = await self.csr_read(f"{label}_readback", reg.addr, length=reg.width_bytes)
        assert got == want, (
            f"{reg.path} @ 0x{reg.addr:08x} held 0x{before:08x}; a two-byte write of "
            f"0x{half:04x} at offset {offset} should merge to 0x{want:08x} (writable bits of "
            f"that half 0x{taken:08x}) and reads 0x{got:08x}"
        )
        self.halves_changed += want != before
        return got

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        registers = [
            rdl_register(reg.path) for reg in rdl_registers_under("dma_ctrl") if reg.rw_mask
        ]
        assert len(registers) >= _MIN_WRITABLE_REGISTERS, (
            f"the generated map gives {len(registers)} dma_ctrl registers a writable field, "
            f"fewer than the {_MIN_WRITABLE_REGISTERS} this sweep was written against; the "
            f"access floor of the test file would fail the same run later, without the count"
        )
        assert all(reg.width_bytes == 2 * _HALF_BYTES for reg in registers), (
            "a writable DMA register is not 32 bits wide, so its halves are not two bytes"
        )

        for reg in registers:
            held = await self.csr_read(f"{reg.path}:held", reg.addr, length=reg.width_bytes)
            expected = (held & ~reg.rw_mask) | (_PATTERN & reg.rw_mask)
            await self.csr_write(f"{reg.path}:pattern", reg.addr, _PATTERN, length=reg.width_bytes)
            got = await self.csr_read(
                f"{reg.path}:pattern_readback",
                reg.addr,
                expected=expected,
                length=reg.width_bytes,
            )
            assert got == expected, (
                f"{reg.path} @ 0x{reg.addr:08x} held 0x{held:08x}; a write of 0x{_PATTERN:08x} "
                f"should read 0x{expected:08x} (writable bits 0x{reg.rw_mask:08x}) and read "
                f"0x{got:08x}"
            )
            self.registers_changed += got != held
            got = await self._merge_half(reg, _HALF_BYTES, got, "upper")
            await self._merge_half(reg, 0, got, "lower")
            await self.csr_write(f"{reg.path}:restore", reg.addr, held, length=reg.width_bytes)
            await self.csr_read(
                f"{reg.path}:restored", reg.addr, expected=held, length=reg.width_bytes
            )
            self.registers_checked += 1

        assert self.registers_changed == len(registers), (
            f"{self.registers_changed} of {len(registers)} registers changed under the pattern "
            f"write; the others already held it, so their readback proves nothing"
        )
        pair_addr = await self.csr_pair_non_modifiable(
            "dma_ctrl/DST_ADDRESS_LO", "dma_ctrl/DST_ADDRESS_HI"
        )
        self.assert_all_reachable(
            len(registers) * _ACCESSES_PER_REGISTER + _PAIR_ACCESSES, "DMA_REG_BYTE_LANE"
        )
        cocotb.log.info(
            "CHK-DMA-REG-BYTE-LANE-MERGE: a two-byte write over each half of %d writable DMA "
            "registers answered OKAY and replaced the writable bits of that half only; %d of "
            "the %d half writes changed the word, the others met a half with no writable bit",
            self.registers_checked,
            self.halves_changed,
            2 * self.registers_checked,
        )
        cocotb.log.info(
            "CHK-DMA-REG-FULL-WRITE: each of %d writable DMA registers (min=%d) read back a "
            "full-width write of 0x%08x in its writable bits and its earlier word elsewhere, and "
            "each changed",
            self.registers_checked,
            _MIN_WRITABLE_REGISTERS,
            _PATTERN,
        )
        cocotb.log.info(
            "CHK-DMA-REG-BYTE-LANE-RESTORE: every one of the %d registers took a full-width "
            "write of the word it held before the leg and read that word back",
            self.registers_checked,
        )
        cocotb.log.info(
            "CHK-DMA-REG-FULL-WIDTH-NONMOD: a 64-bit AxCACHE 0 read of DST_ADDRESS_LO/HI "
            "at 0x%08x answered OKAY with the two words 32-bit writes had loaded "
            "(0x%08x low, 0x%08x high), a 64-bit AxCACHE 0 write of them swapped landed each "
            "in the other register, and the pair was restored",
            pair_addr,
            PAIR_LO_WORD,
            PAIR_HI_WORD,
        )
