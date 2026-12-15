# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Scratchpad SECDED on each of the 32 banks, read over SEP_IN.

cpu.adoc, "Memory System": "Local SRAM/Scratchpad, 1 MiB (32 banks), shared
local memory; SECDED ECC", with bank = 4 * offset[19:17] + offset[7:6] and
entry = {offset[16:8], offset[5:3]}. port_table.adoc, `smc_ras_o`: "`cluster_ded`
is not held: ... an uncorrectable scratchpad read asserts it until a later read
of the same scratchpad bank returns a word without an uncorrectable error".

For each bank, with the four cores held, a word is written over SEP_IN (the
DUT's own encoder builds the codeword) and four reads of it follow:

* clean: the word reads back, `cluster_ded` is low;
* one stored bit flipped (the macro word is seen to differ in that bit before
  the read): the same word reads back, `cluster_ded` stays low;
* the word written again and two bits of the codeword flipped: `cluster_ded`
  rises and holds;
* both bits flipped back: the word reads back and `cluster_ded` falls.

The bank read counter of the bound model must advance for the poked bank alone
on each read, so the read is known to have reached the poked macro.

DOES NOT DEFEND: the response code or data of the uncorrectable read (no
document states them; they are logged), or a correctable-error report (the
scratchpad has none at this boundary).
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import SPM_MEMORY_BASE, cpu_ctrl_u32, smc_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_ecc_poke_utils import (
    POKE_SCRATCH,
    ecc_controls_must_have_failed,
    ecc_poke,
    ecc_poke_idle,
)
from .smc_scratch_residency_utils import scratch_banks_read, snapshot_scratch_bank_reads
from .smc_spm_bank_formula_test_seq import BANKS, bank_of, entry_of

RESET_CTRL = smc_addr("SMC_TOP_SMC_CPU_CTRL_RESET_CTRL_BASE_ADDR")
CORE_RESET_N = sum(
    cpu_ctrl_u32(f"CPU_CTRL__RESET_CTRL__CORE{i}_RESET_N_N0_SCAN_bm") for i in range(4)
)
_CORES_HELD_BOUND = 200
# cluster_ded_o is a flop of the cluster's error outputs; the bound covers the
# flop and the read's own return path with margin.
_DED_EDGE_BOUND = 256
# How long the level is watched after it settles, on both sides of the edge.
_DED_HOLD_CYCLES = 64
# The two flipped bits: both in the low byte of the 64 data bits of the
# 72-bit codeword, so the pair is a double error in one codeword.
_ONE_BIT_MASK = 0b01
_TWO_BIT_MASK = 0b11


def offset_of(bank: int) -> int:
    """A scratchpad byte offset in `bank`, at an entry that differs per bank."""
    return ((bank // 4) << 17) | ((bank + 1) << 8) | ((bank % 4) << 6) | ((bank % 8) << 3)


def word_of(bank: int) -> int:
    return (0xECC0 << 48) | (offset_of(bank) << 16) | (0xA5 ^ bank)


class smc_ecc_scratch_bank_ded_test_seq(SmcCsrSeq):
    """Flip one bit, then two, in a stored codeword of every scratch bank."""

    def __init__(self, name: str = "smc_ecc_scratch_bank_ded_test_seq") -> None:
        super().__init__(name)
        self.rows: list[tuple[int, int, int, int | None]] = []

    async def _wait_core_resets(self, want: int, label: str) -> None:
        dut = cocotb.top
        for _ in range(_CORES_HELD_BOUND):
            await ClockCycles(dut.clk_smc_i, 1)
            if int(dut.tb_cpu_core_resets_n.value) == want:
                return
        raise AssertionError(
            f"{label}: tb_cpu_core_resets_n did not read 0x{want:x} within {_CORES_HELD_BOUND} "
            f"clk_smc_i cycles (last 0x{int(dut.tb_cpu_core_resets_n.value):x})"
        )

    async def _peek(self, offset: int) -> int:
        """Data bits [63:0] of the macro word behind `offset`, without a bus read."""
        dut = cocotb.top
        dut.tb_cpu_scratch_peek_offset.value = offset
        await ClockCycles(dut.clk_smc_i, 2)
        return int(dut.tb_cpu_scratch_peek_data.value)

    async def _read_bank(self, bank: int, label: str, *, allow_error: bool = False):
        """One SEP_IN read of the bank's word; only that bank's read counter may move."""
        item = SmcSysAxiItem(f"rd_SPM_BANK{bank}_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = SPM_MEMORY_BASE + offset_of(bank)
        item.length = 8
        item.allow_error = allow_error
        before = snapshot_scratch_bank_reads()
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        touched = scratch_banks_read(before, snapshot_scratch_bank_reads())
        assert set(touched) == {bank}, (
            f"bank {bank} {label}: the read at offset 0x{offset_of(bank):x} advanced bank read "
            f"counters {touched}, expected bank {bank} alone"
        )
        return item

    async def _ded_level(self, want: int, bank: int, label: str) -> int:
        """Wait for live cluster_ded to read `want`, then require it to hold."""
        dut = cocotb.top
        clk = dut.clk_smc_i
        waited = 0
        while int(dut.tb_cluster_ded.value) != want:
            assert waited < _DED_EDGE_BOUND, (
                f"bank {bank} {label}: cluster_ded did not read {want} within "
                f"{_DED_EDGE_BOUND} clk_smc_i cycles of the read"
            )
            await ClockCycles(clk, 1)
            waited += 1
        for held in range(_DED_HOLD_CYCLES):
            await ClockCycles(clk, 1)
            assert int(dut.tb_cluster_ded.value) == want, (
                f"bank {bank} {label}: cluster_ded left {want} after {held + 1} cycles "
                "with no scratchpad read in between"
            )
        return waited

    async def body(self) -> None:
        dut = cocotb.top
        await self.wait_fuse_sense_done()
        ecc_poke_idle()
        assert {bank_of(offset_of(b)) for b in range(BANKS)} == set(range(BANKS)), (
            "the per-bank offsets do not land one in each bank"
        )

        resets_released = int(dut.tb_cpu_core_resets_n.value)
        reset_ctrl = await self.csr_read("RESET_CTRL_SAVE", RESET_CTRL, length=8)
        await self.csr_write(
            "RESET_CTRL_HOLD_CORES", RESET_CTRL, reset_ctrl & ~CORE_RESET_N, length=8
        )
        await self._wait_core_resets(0, "cores held")
        try:
            assert int(dut.tb_cluster_ded_seen.value) == 0, (
                "cluster_ded was already seen before any stored word was flipped"
            )
            for bank in range(BANKS):
                offset = offset_of(bank)
                entry = entry_of(offset)
                word = word_of(bank)
                await self.csr_write(
                    f"SPM_BANK{bank}_WRITE", SPM_MEMORY_BASE + offset, word, length=8
                )

                item = await self._read_bank(bank, "CLEAN")
                assert item.rdata == word, (
                    f"bank {bank}: clean read 0x{item.rdata:016x}, wrote 0x{word:016x}"
                )
                await self._ded_level(0, bank, "CLEAN")

                await ecc_poke(
                    _ONE_BIT_MASK,
                    target=POKE_SCRATCH,
                    bank=bank,
                    entry=entry,
                    phase="SCRATCH_ONE_BIT",
                )
                stored = await self._peek(offset)
                assert stored == word ^ _ONE_BIT_MASK, (
                    f"bank {bank} entry {entry}: the macro word reads 0x{stored:016x} after the "
                    f"one-bit flip, expected 0x{word ^ _ONE_BIT_MASK:016x} (the flip did not "
                    "land, so the read below would show no correction)"
                )
                item = await self._read_bank(bank, "ONE_BIT")
                assert item.rdata == word, (
                    f"bank {bank} entry {entry}: with one stored bit flipped the read returned "
                    f"0x{item.rdata:016x}, not the 0x{word:016x} written (not corrected)"
                )
                await self._ded_level(0, bank, "ONE_BIT")

                # The word is written again, so the two flips below land in a
                # fresh codeword whatever the one-bit read left in the macro.
                await self.csr_write(
                    f"SPM_BANK{bank}_REWRITE", SPM_MEMORY_BASE + offset, word, length=8
                )
                await ecc_poke(
                    _TWO_BIT_MASK,
                    target=POKE_SCRATCH,
                    bank=bank,
                    entry=entry,
                    phase="SCRATCH_TWO_BITS",
                )
                item = await self._read_bank(bank, "TWO_BITS", allow_error=True)
                rise = await self._ded_level(1, bank, "TWO_BITS")
                resp, rdata = item.resp_code, item.rdata

                await ecc_poke(_TWO_BIT_MASK, target=POKE_SCRATCH, bank=bank, entry=entry)
                item = await self._read_bank(bank, "RESTORED")
                assert item.rdata == word, (
                    f"bank {bank} entry {entry}: after both bits were flipped back the read "
                    f"returned 0x{item.rdata:016x}, not 0x{word:016x}"
                )
                await self._ded_level(0, bank, "RESTORED")
                self.rows.append((bank, entry, rise, resp))
                cocotb.log.info(
                    "scratch bank %d entry %d: two-bit read resp=%s rdata=0x%x (not specified, "
                    "measured); cluster_ded rose %d cycles after the read",
                    bank,
                    entry,
                    resp,
                    rdata if rdata is not None else 0,
                    rise,
                )
        finally:
            await self.csr_write("RESET_CTRL_RESTORE", RESET_CTRL, reset_ctrl, length=8)
        await self._wait_core_resets(resets_released, "cores released")

        assert [row[0] for row in self.rows] == list(range(BANKS)), (
            f"banks covered {[row[0] for row in self.rows]}, expected 0..{BANKS - 1}"
        )
        cocotb.log.info(
            "CHK-ECC-SCRATCH-BANK-SEC: on each of %d scratch banks a SEP_IN read of a word with "
            "one stored bit flipped (seen in the macro word) returned the word written and "
            "cluster_ded held 0 for %d "
            "cycles; only the poked bank's read counter advanced",
            len(self.rows),
            _DED_HOLD_CYCLES,
        )
        cocotb.log.info(
            "CHK-ECC-SCRATCH-BANK-DED: on each of %d scratch banks a SEP_IN read of a word with "
            "two stored bits flipped raised cluster_ded, which held for %d cycles and fell "
            "after a read of the same bank with both bits flipped back (bank, entry, cycles to "
            "rise): %s",
            len(self.rows),
            _DED_HOLD_CYCLES,
            ", ".join(f"({b}, {e}, {r})" for b, e, r, _ in self.rows),
        )
        ecc_controls_must_have_failed()
