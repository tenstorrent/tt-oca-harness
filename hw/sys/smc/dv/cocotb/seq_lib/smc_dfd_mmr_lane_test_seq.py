# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Byte-write the DST, DST-sink and funnel MMRs, and touch their unmapped offsets.

Every address, field position, width, reset value and software-access type
comes from the generated register map through :mod:`seq_lib.smc_rdl_regmap`.
The vendored RTL is not a source for any value this sequence programs or
compares against.

The other DFD MMR leaves write whole registers. This sequence covers four parts
of the write and read decode of the DST, DST-sink and funnel blocks:

* **Byte writes.** A one-byte store covers only part of a register's 4-byte
  lane. Every register of the three blocks except the sink's RAM data port takes
  one: the low byte is written with its complement. No document gives the
  response to such a store or its effect on the bytes it does not cover, so
  both are logged. The register is then written back whole, and its
  software-writable bits have to read the value written.
* **Unmapped offsets.** The RDL leaves holes inside each block's register
  range. Offsets in each block's hole are read and written: one each in the DST
  and sink blocks, and in the funnel block the four words at the offsets the
  sink block gives its window start and limit registers. Each access has
  to complete, a read of an unmapped offset has to return 0 in every bit, as
  any bit no field occupies does, and the registers on either side of the hole
  have to hold their values across the write. The DST offset chosen is the
  offset of the sink's RAM data port in its own block, so a read there has to
  be decoded as an ordinary register read rather than a RAM read.
* **Past the window.** The SMC's local crossbar decodes the DFD port to the
  generated SMC_CLA size and sends every address above it to the error slave.
  A read and a write at the first word past that window and at the last word
  of the unmapped gap above it have to answer DECERR, and none of the swept
  registers may move.
* **Full width.** The sink's ScratchLo/ScratchHi pair takes a 64-bit read and
  write with AxCACHE 0, which reach the 32-bit DFD port as two 32-bit accesses
  each: the read has to return the two words loaded before it, and the write
  has to land each word in its register.
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import generated_decoded_extent, smc_addr, smc_deadspace_ranges
from .smc_csr_seq_utils import PAIR_HI_WORD, PAIR_LO_WORD, SmcCsrSeq
from .smc_rdl_regmap import RdlReg, rdl_registers_under

_CLA_ADDRMAP = "smc_cla"
_BLOCKS = ("dst", "dst_sink", "funnel")
# Registers of the three blocks the byte sweep leaves out: the sink's RAM data
# port, whose read has a side effect on the RAM read side. Everything else the
# generated map declares in the three blocks is swept. Each name has to be a
# register of one of the three blocks: a name the map does not have would leave
# nothing out, and the register it once meant would be swept.
_NOT_SWEPT = ("Trdstramdata",)
# Swept DST, DST-sink and funnel registers the generated map declares. The literal access floor
# of the test file (``min_csr_accesses``) already fails a run on a map that lost one; this floor
# fails before the sweep is counted and names the number of registers. A larger map passes.
_MIN_SWEPT = 23
# Unmapped offsets, relative to each block's first register: inside the hole
# between the DST's last low register and its trace configuration register,
# inside the hole between the sink's implementation and window registers, and
# the four words of the funnel's hole that sit where the sink's window start
# and limit registers sit in the sink block. The DST one is the sink's RAM data
# port offset.
_UNMAPPED = {"dst": (0x40,), "dst_sink": (0x8,), "funnel": (0x10, 0x14, 0x18, 0x1C)}
_BYTE_MASK = 0xFF
_AXI_RESP_DECERR = 3
# The DFD port's window is the generated SMC_CLA block: base and size from
# smc_addr.h, cross-checked against the decoded extent of the generated memory
# map.
_CLA_BASE = smc_addr("SMC_TOP_SMC_CLA_BASE_ADDR")
_CLA_END = _CLA_BASE + smc_addr("SMC_TOP_SMC_CLA_SIZE")
assert generated_decoded_extent(_CLA_ADDRMAP) == smc_addr("SMC_TOP_SMC_CLA_SIZE")


def _gap_above_cla() -> tuple[int, int]:
    """The unmapped ``[base, end)`` gap that starts where the SMC_CLA window ends."""
    for lo, hi in smc_deadspace_ranges():
        if lo == _CLA_END:
            return lo, hi
    raise AssertionError(
        f"no unmapped gap starts at the SMC_CLA window end 0x{_CLA_END:08x} in the generated map"
    )


def _writable_mask(reg: RdlReg) -> int:
    mask = 0
    for field in reg.fields:
        if field.access == "read-write":
            mask |= field.mask
    return mask


def _block_of(reg: RdlReg) -> str:
    return reg.path.split("/")[1].split("[", 1)[0]


@lru_cache(maxsize=1)
def _block_registers() -> dict[str, tuple[RdlReg, ...]]:
    found: dict[str, dict[str, RdlReg]] = {b: {} for b in _BLOCKS}
    for reg in rdl_registers_under(_CLA_ADDRMAP):
        block = _block_of(reg)
        if block in found:
            found[block].setdefault(reg.path.rsplit("/", 1)[1], reg)
    return {b: tuple(sorted(r.values(), key=lambda x: x.addr)) for b, r in found.items()}


@lru_cache(maxsize=1)
def _swept() -> tuple[RdlReg, ...]:
    declared = {r.path.rsplit("/", 1)[1] for b in _BLOCKS for r in _block_registers()[b]}
    stale = sorted(set(_NOT_SWEPT) - declared)
    assert not stale, (
        f"registers named as not swept that the generated map does not declare in "
        f"{list(_BLOCKS)}: {', '.join(stale)}"
    )
    regs = tuple(
        r
        for b in _BLOCKS
        for r in _block_registers()[b]
        if r.path.rsplit("/", 1)[1] not in _NOT_SWEPT
    )
    assert len(regs) >= _MIN_SWEPT, (
        f"the generated map carries {len(regs)} registers to sweep across {list(_BLOCKS)}, "
        f"fewer than the {_MIN_SWEPT} this sweep was written against"
    )
    return regs


class smc_dfd_mmr_lane_test_seq(SmcCsrSeq):
    """Byte-write every DST, sink and funnel MMR, and touch each block's unmapped offsets."""

    def __init__(self, name: str = "smc_dfd_mmr_lane_test_seq") -> None:
        super().__init__(name)
        self.byte_written = 0
        self.byte_dropped = 0
        self.byte_taken = 0
        self.unmapped: dict[str, tuple[int, int, int]] = {}
        self.past_window: dict[int, tuple[int, int]] = {}
        self.value_checks = 0
        self.byte_resps: Counter[int] = Counter()
        self.byte_spread: list[str] = []

    @staticmethod
    def _word_mask(reg: RdlReg) -> int:
        return (1 << (reg.width_bytes * 8)) - 1

    async def _read(self, reg: RdlReg, label: str) -> int:
        word = await self.csr_read(f"{reg.path}:{label}", reg.addr, length=reg.width_bytes)
        return word & self._word_mask(reg)

    async def _access(self, op: SmcSysAxiOp, name: str, addr: int, data: int = 0) -> SmcSysAxiItem:
        """One 4-byte access that may complete with an error response."""
        item = SmcSysAxiItem(f"{'rd' if op is SmcSysAxiOp.READ else 'wr'}_{name}")
        item.op = op
        item.addr = addr
        item.length = 4
        item.wdata = data
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        return item

    async def _byte_write(self, reg: RdlReg) -> None:
        before = await self._read(reg, "before")
        low = (before & _BYTE_MASK) ^ _BYTE_MASK
        self.byte_resps[await self.csr_write_observed(f"{reg.path}:byte", reg.addr, low, 1)] += 1
        self.byte_written += 1
        after = await self._read(reg, "after")
        writable_low = _writable_mask(reg) & _BYTE_MASK
        if (after ^ before) & ~_BYTE_MASK:
            self.byte_spread.append(f"{reg.path} 0x{before:x} to 0x{after:x}")
        if (after & writable_low) == (before & writable_low):
            self.byte_dropped += 1
        else:
            self.byte_taken += 1
        await self.csr_write(f"{reg.path}:restore", reg.addr, before, length=reg.width_bytes)
        restored = await self._read(reg, "restore_rb")
        mask = _writable_mask(reg)
        assert restored & mask == before & mask, (
            f"{reg.path} @ 0x{reg.addr:08x}: written back whole to 0x{before:x}, its "
            f"software-writable bits read 0x{restored & mask:x}"
        )
        self.value_checks += 1

    async def _unmapped(self, block: str, offset: int) -> None:
        regs = _block_registers()[block]
        base = regs[0].addr
        addr = base + offset
        assert all(r.addr != addr for r in regs), (
            f"offset 0x{offset:x} of {block} is a declared register in the generated map, "
            f"not a hole"
        )
        below = max((r for r in regs if r.addr < addr), key=lambda r: r.addr)
        above = min((r for r in regs if r.addr > addr), key=lambda r: r.addr)
        held = {r.path: await self._read(r, "hole_before") for r in (below, above)}
        rd = await self._access(SmcSysAxiOp.READ, f"{block}_hole", addr)
        if rd.resp_code == 0:
            assert rd.rdata == 0, (
                f"{block} unmapped offset 0x{offset:x} (0x{addr:08x}) read back "
                f"0x{rd.rdata:x}; no field occupies it, so every bit has to read 0"
            )
        wr = await self._access(SmcSysAxiOp.WRITE, f"{block}_hole", addr, 0xFFFFFFFF)
        for reg in (below, above):
            now = await self._read(reg, "hole_after")
            assert now == held[reg.path], (
                f"{reg.path} @ 0x{reg.addr:08x} read 0x{held[reg.path]:x} before and 0x{now:x} "
                f"after an all-ones write to the {block} unmapped offset 0x{addr:08x}"
            )
        self.unmapped[f"{block}+0x{offset:x}"] = (addr, rd.resp_code, wr.resp_code)
        self.value_checks += 3

    async def _snapshot_blocks(self, label: str) -> dict[str, int]:
        return {r.path: await self._read(r, label) for r in _swept()}

    async def _past_window(self) -> None:
        """Read and write past the SMC_CLA window; the crossbar's error slave answers."""
        gap_lo, gap_hi = _gap_above_cla()
        before = await self._snapshot_blocks("past_before")
        for addr in (gap_lo, gap_hi - 4):
            rd = await self._access(SmcSysAxiOp.READ, f"past_{addr:x}", addr)
            wr = await self._access(SmcSysAxiOp.WRITE, f"past_{addr:x}", addr, 0xFFFFFFFF)
            assert (rd.resp_code, wr.resp_code) == (_AXI_RESP_DECERR, _AXI_RESP_DECERR), (
                f"0x{addr:08x}, past the SMC_CLA window ending 0x{_CLA_END:08x}, answered "
                f"read resp={rd.resp_code} and write resp={wr.resp_code}; the crossbar decodes "
                f"no block there, so both have to be DECERR"
            )
            self.past_window[addr] = (rd.resp_code, wr.resp_code)
        after = await self._snapshot_blocks("past_after")
        moved = {p: (hex(before[p]), hex(after[p])) for p in before if before[p] != after[p]}
        assert not moved, f"registers moved across the accesses past the SMC_CLA window: {moved}"
        self.value_checks += 2

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        regs = _swept()
        for reg in regs:
            await self._byte_write(reg)
        assert self.byte_written == len(regs), (
            f"the byte sweep wrote {self.byte_written} of the {len(regs)} writable registers"
        )
        cocotb.log.info(
            "CHK-DFD-MMR-BYTE: every one of the %d DST, DST-sink and funnel registers (min=%d) "
            "other than "
            "the "
            "sink's RAM data port was sent a one-byte write of its low byte's complement, "
            "then written back whole, and its writable bits read the value written back",
            len(regs),
            _MIN_SWEPT,
        )
        cocotb.log.info(
            "OBS-DFD-MMR-BYTE: not compared: %d registers kept their writable low bits and %d "
            "changed them; responses %s; another byte moved in: %s",
            self.byte_dropped,
            self.byte_taken,
            ", ".join(f"resp {r} on {n} writes" for r, n in sorted(self.byte_resps.items())),
            "; ".join(self.byte_spread) or "none",
        )

        for block in _BLOCKS:
            for offset in _UNMAPPED[block]:
                await self._unmapped(block, offset)
        cocotb.log.info(
            "CHK-DFD-MMR-UNMAPPED: unmapped offsets of each block were read and written "
            "(%s, as address and read/write response codes); every access completed, a read "
            "that completed without error returned 0, and the registers on either side of "
            "each hole held their values across an all-ones write",
            {b: f"0x{a:08x} rd={r} wr={w}" for b, (a, r, w) in self.unmapped.items()},
        )

        await self._past_window()
        cocotb.log.info(
            "CHK-DFD-MMR-PAST-WINDOW: a read and an all-ones write at the first word past the "
            "SMC_CLA window and at the last word of the unmapped gap above it answered DECERR "
            "(%s, as read/write response codes), and none of the %d swept registers moved",
            {f"0x{a:08x}": f"rd={r} wr={w}" for a, (r, w) in self.past_window.items()},
            len(_swept()),
        )

        pair_addr = await self.csr_pair_non_modifiable(
            "smc_cla/dst_sink/ScratchLo", "smc_cla/dst_sink/ScratchHi"
        )
        cocotb.log.info(
            "CHK-DFD-MMR-FULL-WIDTH-NONMOD: a 64-bit AxCACHE 0 read of the sink's "
            "ScratchLo/ScratchHi at 0x%08x answered OKAY with the two words 32-bit writes had loaded "
            "(0x%08x low, 0x%08x high), a 64-bit AxCACHE 0 write of them swapped landed each "
            "in the other register, and the pair was restored",
            pair_addr,
            PAIR_LO_WORD,
            PAIR_HI_WORD,
        )
