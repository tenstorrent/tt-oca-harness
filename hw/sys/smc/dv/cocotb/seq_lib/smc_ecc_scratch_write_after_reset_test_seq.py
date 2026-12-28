# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A scratchpad write after an uncore reset raises no `cluster_ded`.

port_table.adoc, `smc_ras_o`: "an uncorrectable scratchpad read asserts it until
a later read of the same scratchpad bank returns a word without an uncorrectable
error". clk_rst.adoc: `cluster_uncore_reset_n` resets the uncore of the generated
cluster. So after an uncore reset, and until the next scratchpad read,
`cluster_ded` is low, whatever the bank read before the reset.

With the four cores held, a word of bank 0 is read over SEP_IN with two stored
bits flipped, which raises `cluster_ded` and leaves an uncorrectable word as the
last one the bank returned. The uncore is reset, which drops `cluster_ded`. One
full 8-byte write to the bank follows, with no scratchpad read since the reset:
`cluster_ded` must stay low. A read then returns the word written.

DOES NOT DEFEND: banks 1 to 31 (the poke reaches bank 0 alone under Verilator),
or the value the bank read registers start from at power-up, which the bench
fixes at 0.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from .smc_addr_map import SPM_MEMORY_BASE, cpu_ctrl_u32
from .smc_ecc_poke_utils import ecc_controls_must_have_failed, ecc_poke, ecc_poke_idle
from .smc_ecc_scratch_bank_ded_test_seq import (
    _TWO_BIT_MASK,
    CORE_RESET_N,
    RESET_CTRL,
    offset_of,
    smc_ecc_scratch_bank_ded_test_seq,
    word_of,
)
from .smc_scratch_residency_utils import scratch_banks_read, snapshot_scratch_bank_reads
from .smc_spm_bank_formula_test_seq import entry_of

UNCORE_RESET_N = cpu_ctrl_u32("CPU_CTRL__RESET_CTRL__UNCORE_RESET_N_N0_SCAN_bm")
_BANK = 0
_LEVEL_BOUND = 2000


class smc_ecc_scratch_write_after_reset_test_seq(smc_ecc_scratch_bank_ded_test_seq):
    """Leave an uncorrectable word in a bank's read path, reset the uncore, then write."""

    def __init__(self, name: str = "smc_ecc_scratch_write_after_reset_test_seq") -> None:
        super().__init__(name)
        self.write_checked = False

    async def _wait_level(self, probe: str, want: int) -> None:
        dut = cocotb.top
        for _ in range(_LEVEL_BOUND):
            if int(getattr(dut, probe).value) == want:
                return
            await ClockCycles(dut.clk_smc_i, 1)
        raise AssertionError(f"{probe} did not read {want} within {_LEVEL_BOUND} clk_smc_i cycles")

    async def body(self) -> None:
        dut = cocotb.top
        await self.wait_fuse_sense_done()
        ecc_poke_idle()
        offset = offset_of(_BANK)
        addr = SPM_MEMORY_BASE + offset
        word = word_of(_BANK)

        resets_released = int(dut.tb_cpu_core_resets_n.value)
        reset_ctrl = await self.csr_read("RESET_CTRL_SAVE", RESET_CTRL, length=8)
        held = reset_ctrl & ~CORE_RESET_N
        await self.csr_write("RESET_CTRL_HOLD_CORES", RESET_CTRL, held, length=8)
        await self._wait_core_resets(0, "cores held")
        try:
            await self.csr_write("SPM_WRITE", addr, word, length=8)
            await ecc_poke(
                _TWO_BIT_MASK, bank=_BANK, entry=entry_of(offset), phase="SCRATCH_TWO_BITS"
            )
            await self._read_bank(_BANK, "TWO_BITS", allow_error=True)
            await self._ded_level(1, _BANK, "TWO_BITS")

            await self.csr_write("UNCORE_HOLD", RESET_CTRL, held & ~UNCORE_RESET_N, length=8)
            await self._wait_level("tb_cpu_uncore_reset_n", 0)
            await self._ded_level(0, _BANK, "UNCORE_HELD")
            await self.csr_write("UNCORE_RELEASE", RESET_CTRL, held, length=8)
            await self._wait_level("tb_cpu_uncore_reset_n", 1)
            await self._wait_level("tb_cpu_cluster_isolate", 0)

            before = snapshot_scratch_bank_reads()
            await self.csr_write("SPM_WRITE_AFTER_RESET", addr, ~word & (2**64 - 1), length=8)
            await self._ded_level(0, _BANK, "WRITE_AFTER_RESET")
            touched = scratch_banks_read(before, snapshot_scratch_bank_reads())
            assert not touched, f"the write after the reset came with bank reads {touched}"

            item = await self._read_bank(_BANK, "WRITTEN")
            assert item.rdata == ~word & (2**64 - 1), (
                f"bank {_BANK}: read 0x{item.rdata:016x} after the reset, wrote "
                f"0x{~word & (2**64 - 1):016x}"
            )
            await self._ded_level(0, _BANK, "WRITTEN")
        finally:
            await self.csr_write("RESET_CTRL_RESTORE", RESET_CTRL, reset_ctrl, length=8)
        await self._wait_core_resets(resets_released, "cores released")
        self.write_checked = True
        cocotb.log.info(
            "CHK-ECC-SCRATCH-WRITE-NO-DED: a two-bit error read from scratch bank %d raised "
            "cluster_ded, an uncore reset dropped it, and a full 8-byte write to the bank with "
            "no scratchpad read since the reset left it 0; the word written read back",
            _BANK,
        )
        ecc_controls_must_have_failed()
