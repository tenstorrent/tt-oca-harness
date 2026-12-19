# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The DMA register block merging a sub-word write, at every writable register.

The block takes AXI4-Lite and turns each write strobe into a bit enable over its
byte lane: a field bit changes only under an enabled lane, and no write is
answered with an error. Each writable register therefore takes:

1. a full-width read, which records what the register holds;
2. a two-byte write of 0xBEEF over the upper half, answered OKAY, then a read
   that must hold the upper pattern in the writable bits of lanes 2-3 and the
   recorded word everywhere else;
3. a two-byte write of 0xC0DE over the lower half, answered OKAY, then a read
   that must also hold the lower pattern in the writable bits of lanes 0-1;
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
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_csr_seq_utils import PAIR_HI_WORD, PAIR_LO_WORD, SmcCsrSeq
from .smc_rdl_regmap import RdlReg, rdl_register, rdl_registers_under

#: Patterns differ from each other and from anything a descriptor holds, so a
#: lane that landed in the wrong half, or not at all, shows in the readback.
_UPPER_PATTERN = 0xBEEF
_LOWER_PATTERN = 0xC0DE
_HALF_BYTES = 2
_HALF_MASK = 0xFFFF

_ACCESSES_PER_REGISTER = 7
_PAIR_ACCESSES = 12
# Writable dma_ctrl registers the generated map declares. The literal access floor of the test
# file (``min_csr_accesses``) already fails a run on a map that lost one; this floor fails
# before the sweep is counted and names the number of registers. A larger map passes.
_MIN_WRITABLE_REGISTERS = 19


def _merged(word: int, rw_mask: int, offset: int, pattern: int) -> int:
    lanes = (_HALF_MASK << (offset * 8)) & rw_mask
    return (word & ~lanes) | ((pattern << (offset * 8)) & lanes)


class smc_dma_reg_byte_lane_merge_test_seq(SmcCsrSeq):
    """Merge a sub-word write into every writable DMA register."""

    def __init__(self, name: str = "smc_dma_reg_byte_lane_merge_test_seq") -> None:
        super().__init__(name)
        self.registers_checked = 0
        self.upper_lanes_changed = 0
        self.lower_lanes_changed = 0

    async def _half_write(self, label: str, addr: int, pattern: int) -> None:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = _HALF_BYTES
        item.wdata = pattern
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code == 0, (
            f"{label} @ 0x{addr:08x}: a {_HALF_BYTES}-byte write was answered with "
            f"resp={item.resp_code}; the block merges a sub-word write and never errors one"
        )

    async def _half_leg(self, reg: RdlReg, word: int, offset: int, pattern: int, tag: str) -> int:
        expected = _merged(word, reg.rw_mask, offset, pattern)
        await self._half_write(f"{reg.path}:{tag}", reg.addr + offset, pattern)
        got = await self.csr_read(
            f"{reg.path}:{tag}_readback", reg.addr, expected=expected, length=reg.width_bytes
        )
        assert got == expected, (
            f"{reg.path} @ 0x{reg.addr:08x} held 0x{word:08x}; a {_HALF_BYTES}-byte write of "
            f"0x{pattern:04x} at +{offset} should read 0x{expected:08x} (writable bits "
            f"0x{reg.rw_mask:08x}) and read 0x{got:08x}"
        )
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
            upper = await self._half_leg(reg, held, _HALF_BYTES, _UPPER_PATTERN, "upper")
            lower = await self._half_leg(reg, upper, 0, _LOWER_PATTERN, "lower")
            self.upper_lanes_changed += upper != held
            self.lower_lanes_changed += lower != upper
            await self.csr_write(f"{reg.path}:restore", reg.addr, held, length=reg.width_bytes)
            await self.csr_read(
                f"{reg.path}:restored", reg.addr, expected=held, length=reg.width_bytes
            )
            self.registers_checked += 1

        assert self.upper_lanes_changed and self.lower_lanes_changed, (
            f"of {len(registers)} registers, {self.upper_lanes_changed} changed under the "
            f"upper-half write and {self.lower_lanes_changed} under the lower-half write; "
            f"every leg wrote back what the register held, so it proved no merge"
        )
        pair_addr = await self.csr_pair_non_modifiable(
            "dma_ctrl/DST_ADDRESS_LO", "dma_ctrl/DST_ADDRESS_HI"
        )
        self.assert_all_reachable(
            len(registers) * _ACCESSES_PER_REGISTER + _PAIR_ACCESSES, "DMA_REG_BYTE_LANE"
        )
        cocotb.log.info(
            "CHK-DMA-REG-BYTE-LANE-MERGE: at each of %d writable DMA registers (min=%d) a two-byte "
            "write over the upper half and then the lower half was answered OKAY and read "
            "back with exactly the writable bits of its enabled lanes replaced and every "
            "other bit as it was (%d register(s) changed under the upper write, %d under "
            "the lower)",
            self.registers_checked,
            _MIN_WRITABLE_REGISTERS,
            self.upper_lanes_changed,
            self.lower_lanes_changed,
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
