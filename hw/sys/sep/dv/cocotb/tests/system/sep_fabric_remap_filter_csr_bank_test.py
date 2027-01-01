# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fabric remap and filter CSR banks: field R/W, 64-bit upper words, a write-once lock, RO width.

Combined-per-group CSR sweep over the SEP System-block fabric banks on the CPU-LSU
AXI master (no_cpu): local-master alias-remap, AP/STEE output-remap, and the
inbound/outbound filter config banks. Proves field R/W + 64-bit upper-word access +
the FILTER write-once-set lock (FILTER_CONFIG locked[63]) + the RO data_bus_width
field. Every word the field sweep writes is read first, and the value of its
first write differs from that observed pre-write value, so the readback of that
write shows a change of DUT state on every seed; the alias START_lo write is
also confined to its field.
The alias-remap REGION_ATTRS valid[63] is plain R/W (clearable), not woset; only
the filter locked bit is woset (CHK-VALID-RW vs CHK-WOSET). Last, every entry of
both filter banks is locked (CHK-LOCK-ALL) and a cold reset that asserts
sep_reset_n returns each FILTER_CONFIG to its RDL reset value and accepts writes
again (CHK-LOCK-RESET). Before the woset leg, every register block of the four
banks takes a write and a read issued together, after a lone write (pair a) and
after a lone read (pair b), with AR held 0, 1, 2 and 3 cycles after AW and W,
then two writes issued back to back (CHK-CSR-CONC-RW): every response is OKAY,
a concurrent read of a register no access in flight writes returns its last
write, and each written register reads back its last write. Alias-remap and
filter blocks run on the LSU master with the two accesses on different 8-byte
words; each AP and STEE region is one 8-byte word and runs on the SMN-inbound
master through an inbound filter window, where the same-word concurrent read
returns the value before the write in flight or the value of that write (which
one is logged, INFO-CSR-CONC-RD). Each AP and STEE word then reads its RDL reset
after a restore write. CTRL-CSR-CONC-OVERLAP proves at the master port
that each pair was outstanding together and that AR rose at its offset. Before
the lock, one single-beat LSU read of each of an AP region, a STEE region and
the SMU aperture leaves on PR-OUT with the 56-bit address read, and one
single-beat write and read reach the SMC aperture, each at its own address
(CHK-OUT-ONEBEAT, CHK-SMC-ONEBEAT). This entry does
not prove remap translation or outbound-filter drop.

First, while every remap region is at its RDL reset (valid 0), each REGION_ATTRS
lo word of the 16 alias, 16 AP and 16 STEE regions takes a drawn value, a 1-byte
read at byte offset 1 returns byte 1 of that value, the 32-bit readback returns
the value, and the word is written back to its pre-write value (CHK-REMAP-BYTE;
CTRL-READ-BYTE-AR shows each read at the master port with AxSIZE 0).
After the field sweep, inbound filter entry 0 FILTER_CONFIG src_id bit 1 is
written to 1 and then to 0, the other RW fields kept, and each readback returns
the written RW fields (CHK-INFILT-SRCID).

Distinct from sep_address_map_test (which only reads alias/AP remap words for
decode reachability -- no field R/W, no 64-bit upper word, no woset, no filter
banks) and from sep_fabric_inbound_filter_rule_matrix_test, which grades the
inbound filter verdicts with real PROD fuse sense; this entry grades no filter
verdict.

Run mode: no_cpu with +skip_fuse_sense, +axi_sva_need_smn and +axi_sva_need_smc.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_axi_agent import SepAxiOp
from env.sep_bh_smc import drive_bh_smc
from env.sep_fabric_common import SEP_SOURCE_ID
from env.sep_fabric_tap import AXPROT_LSU, start_taps, stop_taps
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_filter_model import ADDR_MASK
from sep_base_test import sep_base_test
from sep_reg_meta import INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0, SEP_CPU_CTRL, RegBlock
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_csr_conc_rw_seq import (
    SepCsrConcRw,
    ext_window,
    fabric_ext_blocks,
    fabric_lsu_blocks,
)
from seq_lib.sep_ext_sideband_seq import open_ext_window
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_ATTRS,
    ALIAS_ATTRS_MASK,
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_END_MASK,
    ALIAS_END_RESET,
    ALIAS_REGIONS,
    ALIAS_START,
    ALIAS_START_HI_MASK,
    ALIAS_START_MASK,
    ALIAS_STRIDE,
    AP_BASE,
    CLOCK_GATE_UNGATE,
    DBW_LSB,
    DBW_MASK,
    DBW_RO_VAL,
    F_GROUP_ID_LSB,
    F_GROUP_ID_WIDTH,
    F_SRC_ID_LSB,
    FILTER_CFG_LO_FIELDS,
    FILTER_CONFIG,
    FILTER_END_ADDR,
    FILTER_RW_MASK,
    FILTER_START_ADDR,
    FILTER_STRIDE,
    INFILT_BASE,
    INFILT_ENTRIES,
    OUTFILT_BASE,
    OUTFILT_ENTRIES,
    REMAP_ATTRS,
    REMAP_OFFSET_LO_MASK,
    REMAP_REGIONS,
    REMAP_RW_HI_MASK,
    REMAP_STRIDE,
    RESP_OKAY,
    RESP_SLVERR,
    STEE_BASE,
    WOSET_HI_BIT,
    SepFabricCsrBank,
    SepFabricCsrCfg,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter
from seq_lib.sep_outbound_remap_seq import (
    AP_REGION_BASE,
    IDX_START,
    N_REGIONS,
    STEE_REGION_BASE,
)

TEST = "sep_fabric_remap_filter_csr_bank_test"

# FILTER_CONFIG reset value of each filter bank, from that bank's own RDL instance
# (filter_ctrl.rdl FILTER_CONFIG field resets), as (lo word, hi word).
_INFILT_CFG_RESET = INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.reset("FILTER_CONFIG")
_OUTFILT_CFG_RESET = RegBlock("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_").reset("FILTER_CONFIG")

# The single-beat outbound accesses before the lock. The SMC aperture is a bench
# choice: BH-SMC (env/sep_bh_smc.py) answers it, and it sits clear of the SMU
# window and the AP and STEE regions. The SMU aperture is at its RDL reset.
SMC_BASE = 0x4000_0000
SMC_SIZE = 0x0100_0000
SMC_WORD = SMC_BASE + 0x100
SMC_MARKER = 0x5A3C_A5C3
SMU_BASE = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
SMU_SIZE = SEP_CPU_CTRL.reset("SMU_REGION_SIZE")
SMU_WORD = SMU_BASE + 0x100
REMAP_ATTRS_RESET = RegBlock("OUTPUT_REMAP").reset("REGION_REGION_ATTRS")
IN_REGION = 0x100
SMC_FUSE_STATUS = SEP_CPU_CTRL.addr("SMC_FUSE_SENSE_STATUS")
SMC_FUSE_DONE = SEP_CPU_CTRL.field_mask("SMC_FUSE_SENSE_STATUS", "smc_fuse_sense_done")
_FUSE_POLL_MAX = 400
_FUSE_POLL_GAP = 50


def _addr_text(addrs: list[int | None]) -> str:
    """Tap addresses as hex text; an address with an X or Z bit prints X."""
    return ",".join("X" if a is None else f"0x{a:014x}" for a in addrs)


@pyuvm.test()
class sep_fabric_remap_filter_csr_bank_test(sep_base_test):
    """Each written word reads back and changes; FILTER_CONFIG.locked is write-once; width is RO 3.

    Randomized (SepFabricCsrCfg): which alias-remap region (R/W vs valid), AP/STEE
    region, and filter entry (fields vs the permanent woset lock) are exercised, plus
    masked-random field values. The R/W / 64-bit / woset / RO contract is fixed.
    """

    required_evidence = (
        "CHK-NONVAC",
        "CHK-ALIAS-RW",
        "CHK-AP-STEE-RW",
        "CHK-INFILT-CFG",
        "CHK-OUTFILT-CFG",
        "CHK-RO",
        "CHK-BANK-INDEP",
        "CHK-CSR-CONC-RW",
        "CHK-VALID-RW",
        "CHK-WOSET",
        "CHK-LOCK-ALL",
        "CHK-LOCK-RESET",
        "CHK-OUT-ONEBEAT",
        "CHK-SMC-ONEBEAT",
        "CHK-REMAP-BYTE",
        "CHK-INFILT-SRCID",
    )

    async def run_scenario(self) -> None:
        self.cfg_csr = SepFabricCsrCfg(self.random_seed())
        self.logger.info("CSR-bank config: %s", self.cfg_csr.summary())
        drive_bh_smc(SMC_BASE, SMC_SIZE)
        await self.bring_up_no_cpu()
        self.fab = SepFabricCsrBank(self)

        gate = await self.fab.ungate_clocks()
        assert gate == CLOCK_GATE_UNGATE, (
            f"CLOCK_GATE_CTRL ungate readback 0x{gate:08x} != 0x{CLOCK_GATE_UNGATE:08x}"
        )
        self.logger.info("fabric clocks ungated (CLOCK_GATE_CTRL=0x%08x)", gate)

        await self._chk_remap_byte_reads()
        await self._chk_alias_rw_and_nonvac()
        await self._chk_ap_stee_rw()
        await self._chk_filter_cfg_and_ro()
        await self._chk_infilt_srcid()
        await self._chk_bank_independence()
        await self._chk_csr_conc_rw()
        await self._chk_woset()
        await self._chk_lock_all_then_reset()

    async def _chk_remap_byte_reads(self) -> None:
        """CHK-REMAP-BYTE: a 1-byte read at offset 1 of each remap REGION_ATTRS lo word."""
        c = self.cfg_csr
        n = 0
        for bank, base, stride, attrs, regions in (
            ("alias", ALIAS_BASE, ALIAS_STRIDE, ALIAS_ATTRS, ALIAS_REGIONS),
            ("AP", AP_BASE, REMAP_STRIDE, REMAP_ATTRS, REMAP_REGIONS),
            ("STEE", STEE_BASE, REMAP_STRIDE, REMAP_ATTRS, REMAP_REGIONS),
        ):
            for i in range(regions):
                addr = base + i * stride + attrs
                w = c.byte_words[bank][i]
                pre = await self.fab.read32(addr)
                await self.fab._wr(addr, w)
                open_graded_window(TEST, self.logger)
                got = await self.fab.read_byte(addr + 1)
                word = await self.fab.read32(addr)
                close_graded_window(self.logger)
                want = (w >> 8) & 0xFF
                line = f"{bank} r{i} ATTRS_lo=0x{w:08x} byte1=0x{got:02x} word=0x{word:08x}"
                assert got == want, f"CHK-REMAP-BYTE FAIL: {line} expected byte1 0x{want:02x}"
                assert word == w, f"CHK-REMAP-BYTE FAIL: {line} expected word 0x{w:08x}"
                await self.fab._wr(addr, pre)
                back = await self.fab.read32(addr)
                assert back == pre, (
                    f"CHK-REMAP-BYTE FAIL: {bank} r{i} restore read 0x{back:08x} != 0x{pre:08x}"
                )
                self.logger.info("CHK-REMAP-BYTE PASS: %s restored=0x%08x", line, back)
                n += 1
        assert n == ALIAS_REGIONS + 2 * REMAP_REGIONS, f"CHK-REMAP-BYTE FAIL: {n} regions read"

    async def _chk_infilt_srcid(self) -> None:
        """CHK-INFILT-SRCID: inbound entry 0 FILTER_CONFIG src_id bit 1 written 1, then 0.

        Each write changes the bit from the value read before it, so a dropped
        write fails. When the bit already reads 1, a write that clears it comes
        first.
        """
        addr = INFILT_BASE + FILTER_CONFIG
        bit = 1 << (F_SRC_ID_LSB + 1)
        pre = await self.fab.read32(addr) & FILTER_CFG_LO_FIELDS
        writes = ([pre & ~bit] if pre & bit else []) + [pre | bit, pre & ~bit]
        prev = pre
        for step, w in enumerate(writes):
            await self.fab._wr(addr, w)
            open_graded_window(TEST, self.logger)
            rb = await self.fab.read32(addr)
            close_graded_window(self.logger)
            line = f"e0 step={step} before=0x{prev:08x} wrote=0x{w:08x} read=0x{rb:08x}"
            assert (prev ^ w) & bit, f"CHK-INFILT-SRCID FAIL: {line} does not change src_id[1]"
            assert rb & FILTER_RW_MASK == w, f"CHK-INFILT-SRCID FAIL: {line}"
            self.logger.info("CHK-INFILT-SRCID PASS: %s src_id[1]=%d", line, (rb & bit) != 0)
            prev = rb & FILTER_RW_MASK

    async def _chk_bank_independence(self) -> None:
        """CHK-BANK-INDEP over every R/W word of every alias and filter entry.

        Runs before the woset leg: locking a filter entry freezes its words, so a
        locked entry would fail the readback for a reason that is not an aliasing
        defect.
        """
        count, mismatches = await self.fab.bank_field_walk()
        # The expected total is the plan's number, written out: a walk that
        # covered fewer words would otherwise pass on whatever it reached. The
        # entry counts (16 alias, 16 + 32 filter) come from the register export;
        # the words per entry are the walk's own choice of R/W words, not an RDL
        # count: REGION_START lo/hi, REGION_END lo/hi, REGION_ATTRS lo/hi per
        # alias region, and FILTER_CONFIG lo, START_ADDR lo/hi, END_ADDR lo/hi per
        # filter entry.
        assert count == 336, (
            f"CHK-BANK-INDEP FAIL: the walk covered {count} words, not the 336 "
            f"it plans (16 alias x 6 words + 48 filter entries x 5 words)"
        )
        assert not mismatches, (
            f"CHK-BANK-INDEP FAIL: {len(mismatches)} of {count} bank words did not "
            f"hold their own value; first: {mismatches[0]}"
        )
        self.logger.info(
            "CHK-BANK-INDEP PASS: %d R/W words across all 16 alias regions, 16 "
            "inbound and 32 outbound filter entries each held their own "
            "bank-and-index-derived pattern",
            count,
        )

    async def _chk_csr_conc_rw(self) -> None:
        """CHK-CSR-CONC-RW on every alias-remap, AP, STEE, outbound and inbound filter block.

        Runs before the woset leg: a locked filter entry answers writes with
        SLVERR. The AP and STEE blocks are driven from m_axi through inbound
        filter entry 0, which is disabled again afterwards; their REGION_ATTRS
        low words then return to the RDL reset, which GUARD-ONEBEAT reads later.
        Opening and closing the m_axi window clears every inbound FILTER_CONFIG
        lo word, so the leg writes back the words the bank walk left there:
        CHK-LOCK-ALL needs a non-reset word in every entry.
        """
        conc = SepCsrConcRw(self, self.random_seed())
        lsu_blocks = fabric_lsu_blocks()
        ext_blocks = fabric_ext_blocks()
        # The plan's block count, written out: 16 alias regions, 32 outbound and
        # 16 inbound filter entries, 16 AP and 16 STEE regions.
        assert (len(lsu_blocks), len(ext_blocks)) == (64, 32), (
            f"CHK-CSR-CONC-RW FAIL: {len(lsu_blocks)} LSU and {len(ext_blocks)} m_axi "
            f"blocks, not the 64 and 32 the leg plans"
        )
        for blk in lsu_blocks:
            await conc.run_block(blk)
        cfg_lo = [INFILT_BASE + k * FILTER_STRIDE + FILTER_CONFIG for k in range(INFILT_ENTRIES)]
        held = [await self.fab.read32(addr) for addr in cfg_lo]
        lo, hi = ext_window(ext_blocks)
        await open_ext_window(self, lo, hi, write=True)
        try:
            for blk in ext_blocks:
                await conc.run_block(blk)
        finally:
            await SepInboundFilter(self).disable_all()
        await conc.restore(ext_blocks)
        for k, (addr, word) in enumerate(zip(cfg_lo, held)):
            await self.fab._wr(addr, word)
            back = await self.fab.read32(addr)
            assert back == word, (
                f"CHK-CSR-CONC-RW FAIL: infilt[{k}] FILTER_CONFIG lo read 0x{back:08x} "
                f"after writing back 0x{word:08x}"
            )
        conc.summary(len(lsu_blocks) + len(ext_blocks))

    async def _rw_word(
        self, chk: str, label: str, addr: int, pattern: int, mask: int
    ) -> tuple[str, int]:
        """Grade one written word: exact readback and a change from the pre-write value.

        ``rw_changed`` reads the word before the write and writes a value that
        differs from it under ``mask``, so a register that ignores the write
        fails here on every seed, including a seed whose pattern equals the
        reset value. Returns "pre->readback" for the caller's PASS line, and the
        value written.
        """
        pre, wrote, rb = await self.fab.rw_changed(addr, pattern, mask)
        # Whole-word compare: bits outside ``mask`` are reserved and read 0.
        assert rb == wrote, (
            f"{chk} FAIL: {label} wrote 0x{wrote:08x} (pre-write 0x{pre:08x}), read back 0x{rb:08x}"
        )
        assert rb & mask != pre & mask, (
            f"{chk} FAIL: {label} readback 0x{rb:08x} equals its pre-write value "
            f"0x{pre:08x} under mask 0x{mask:08x} -- the write did not change "
            f"observable state"
        )
        return f"0x{pre:08x}->0x{rb:08x}", wrote

    async def _chk_alias_rw_and_nonvac(self) -> None:
        """CHK-ALIAS-RW + CHK-NONVAC on the seeded alias-remap region (no woset touched)."""
        c = self.cfg_csr
        r = ALIAS_BASE + c.alias_rw_region * ALIAS_STRIDE
        start_lo, start_hi = r + ALIAS_START, r + ALIAS_START + 4
        end_lo = r + ALIAS_END
        attrs_lo = r + ALIAS_ATTRS

        # CHK-NONVAC: the START_lo readback differs from the value the register held
        # before the write (an observation of the DUT, not a property of the written
        # value), and the neighbour END_lo still holds its reset value (a field-bleed
        # fails the neighbour).
        start_lo_obs, _ = await self._rw_word(
            "CHK-NONVAC",
            f"alias r{c.alias_rw_region} START_lo",
            start_lo,
            c.start_lo,
            ALIAS_START_MASK,
        )
        neighbor = await self.fab.read32(end_lo)
        assert neighbor == ALIAS_END_RESET, (
            f"CHK-NONVAC FAIL: alias END_lo neighbor changed to 0x{neighbor:08x} after "
            f"START_lo write (not confined); expected its reset value 0x{ALIAS_END_RESET:08x}"
        )
        self.logger.info(
            "CHK-NONVAC PASS: alias r%d START_lo %s (observed change), neighbor END_lo 0x%08x",
            c.alias_rw_region,
            start_lo_obs,
            neighbor,
        )

        # CHK-ALIAS-RW: 64-bit START upper word (addr[55:32]=hi[23:0]; hi[31:24] reserved
        # read 0) + END (4KB-aligned) + ATTRS remap offset. Each word reads back what
        # was written and differs from its observed pre-write value.
        obs = []
        for label, addr, pattern, mask in (
            ("START_hi", start_hi, c.start_hi, ALIAS_START_HI_MASK),
            ("END_lo", end_lo, c.end_lo, ALIAS_END_MASK),
            ("ATTRS_lo", attrs_lo, c.attrs_lo, ALIAS_ATTRS_MASK),
        ):
            got, _ = await self._rw_word(
                "CHK-ALIAS-RW", f"alias r{c.alias_rw_region} {label}", addr, pattern, mask
            )
            obs.append(f"{label} {got}")
        self.logger.info(
            "CHK-ALIAS-RW PASS: alias r%d REGION_START/END/ATTRS R/W + 64-bit upper word, "
            "each changed from its pre-write value: %s",
            c.alias_rw_region,
            ", ".join(obs),
        )

    async def _chk_ap_stee_rw(self) -> None:
        """CHK-AP-STEE-RW: AP and STEE output-remap (seeded region) attrs R/W (CSR layer).

        After the last write all four words are read again. Then each word is written
        again with its own value and all four are read after each of these writes, so a
        write that changes another of the four words fails. The four values are non-zero
        and differ in the bits that both words of REGION_ATTRS implement, so a copy of
        one word into another, or a cleared word, cannot read as the value written.
        """
        c = self.cfg_csr
        common = REMAP_OFFSET_LO_MASK & REMAP_RW_HI_MASK
        step = common & -common
        used = {0}
        obs, words = [], []
        for name, base, region, plo, phi in (
            ("AP", AP_BASE, c.ap_region, c.ap_lo, c.ap_hi),
            ("STEE", STEE_BASE, c.stee_region, c.stee_lo, c.stee_hi),
        ):
            r = base + region * REMAP_STRIDE
            lo, hi = r + REMAP_ATTRS, r + REMAP_ATTRS + 4
            for label, addr, pattern, mask in (
                ("ATTRS_lo", lo, plo, REMAP_OFFSET_LO_MASK),  # offset lo word
                ("ATTRS_hi", hi, phi, REMAP_RW_HI_MASK),  # offset hi word + valid
            ):
                while pattern & common in used:
                    pattern = (pattern + step) & mask
                used.add(pattern & common)
                got, wrote = await self._rw_word(
                    "CHK-AP-STEE-RW", f"{name} r{region} remap {label}", addr, pattern, mask
                )
                obs.append(f"{name} {label} {got}")
                words.append((f"{name} r{region} remap {label}", addr, wrote))
        line = ", ".join(f"{label}=0x{wrote:08x}" for label, _, wrote in words)
        assert len({0, *(wrote & common for _, _, wrote in words)}) == len(words) + 1, (
            f"CTRL-MISSING AP-STEE-DISTINCT: {line} are not non-zero and distinct "
            f"under mask 0x{common:08x}"
        )
        self.logger.info("CTRL-AP-STEE-DISTINCT seen: %s under mask 0x%08x", line, common)
        for again in (None, *words):
            after = "the four writes"
            if again is not None:
                await self.fab._wr(again[1], again[2])
                after = f"the second write of {again[0]}"
            held = []
            for label, addr, wrote in words:
                rb = await self.fab.read32(addr)
                assert rb == wrote, (
                    f"CHK-AP-STEE-RW FAIL: {label} reads 0x{rb:08x} after {after}, "
                    f"wrote 0x{wrote:08x}"
                )
                held.append(f"{label}=0x{rb:08x}")
        self.logger.info(
            "CHK-AP-STEE-RW PASS: AP r%d + STEE r%d output-remap CSRs R/W (64-bit), "
            "each changed from its pre-write value: %s; all four read again after the four writes "
            "and after a second write of each: %s",
            c.ap_region,
            c.stee_region,
            ", ".join(obs),
            ", ".join(held),
        )

    async def _chk_filter_cfg_and_ro(self) -> None:
        """CHK-INFILT-CFG + CHK-OUTFILT-CFG + CHK-RO on the seeded fields entry (not locked).

        The R/W fields take the drawn word and then its complement, so each field bit
        stores a 1 and a 0 whatever value the seed draws for it.
        """
        c = self.cfg_csr
        for name, base, entry in (
            ("INFILT", INFILT_BASE, c.infilt_fields_entry),
            ("OUTFILT", OUTFILT_BASE, c.outfilt_fields_entry),
        ):
            cfg_lo = base + entry * FILTER_STRIDE + FILTER_CONFIG
            chk = f"CHK-{name}-CFG"
            pre, wrote, rb = await self.fab.rw_changed(
                cfg_lo, c.filter_pattern, FILTER_CFG_LO_FIELDS
            )
            rw = rb & FILTER_RW_MASK
            assert rw == wrote, (
                f"{chk} FAIL: e{entry} FILTER_CONFIG RW fields: wrote 0x{wrote:08x} "
                f"(pre-write 0x{pre:08x}), read 0x{rw:08x}"
            )
            assert rw != pre & FILTER_RW_MASK, (
                f"{chk} FAIL: e{entry} FILTER_CONFIG RW fields read 0x{rw:08x}, equal to "
                f"the pre-write value -- the write did not change observable state"
            )
            dbw = (rb >> DBW_LSB) & DBW_MASK
            assert dbw == DBW_RO_VAL, (
                f"{chk} FAIL: e{entry} data_bus_width read {dbw} != {DBW_RO_VAL}"
            )
            _, inv, rb2 = await self.fab.rw_changed(
                cfg_lo, wrote ^ FILTER_CFG_LO_FIELDS, FILTER_CFG_LO_FIELDS
            )
            assert rb2 & FILTER_RW_MASK == inv, (
                f"{chk} FAIL: e{entry} FILTER_CONFIG complement: wrote 0x{inv:08x}, "
                f"read 0x{rb2 & FILTER_RW_MASK:08x}"
            )
            dbw2 = (rb2 >> DBW_LSB) & DBW_MASK
            assert dbw2 == DBW_RO_VAL, (
                f"{chk} FAIL: e{entry} data_bus_width after the complement read {dbw2} "
                f"!= {DBW_RO_VAL}"
            )
            self.logger.info(
                "%s PASS: e%d FILTER_CONFIG 0x%08x->0x%08x->0x%08x, RW fields "
                "(rd/wr/en/ns/burst/src_id/group_id) read back the written 0x%08x and "
                "its complement 0x%08x; data_bus_width %d, %d",
                chk,
                entry,
                pre,
                rb,
                rb2,
                wrote,
                inv,
                dbw,
                dbw2,
            )
            await self._chk_ro(name, entry, cfg_lo)
        self.logger.info("CHK-RO PASS: data_bus_width reads 3 and ignores writes (both filters)")

    async def _chk_ro(self, name: str, entry: int, cfg_lo: int) -> None:
        """CHK-RO: data_bus_width reads 3 before and after a write of another value.

        The same write inverts every bit of the R/W group_id field, and every R/W
        field must read back as written, so a write that does not land fails. Two
        passes. The first runs with the coverage window closed. The second runs only after the first passed; its window is
        open only over that write and the read after it.
        """
        for graded in (False, True):
            await self._ro_pass(name, entry, cfg_lo, graded=graded)

    async def _ro_pass(self, name: str, entry: int, cfg_lo: int, *, graded: bool) -> None:
        """One CHK-RO write: data_bus_width and group_id both inverted in the same
        word.

        data_bus_width is RO with value 3 and group_id is R/W
        (``hw/ip/axi_filter/regs/filter_ctrl.rdl:48``, ``:65``), so the read-back
        holds 3 and the written R/W fields: the changed group_id shows that this
        write reached the register. The entry is then written back to its
        pre-write value (CTRL-RO-RESTORE).
        """
        tag = "graded" if graded else "first"
        before = await self.fab.read32(cfg_lo)
        orig = (before >> DBW_LSB) & DBW_MASK
        if orig != DBW_RO_VAL:
            raise AssertionError(
                f"CHK-RO FAIL: {name} e{entry} pass={tag} data_bus_width read {orig} "
                f"before the write, expected {DBW_RO_VAL} (FILTER_CONFIG 0x{before:08x})"
            )
        # group_id is read-write with no effect in SEP (filter_ctrl.rdl group_id),
        # so the same write inverts it to show that the write landed.
        grp_mask = ((1 << F_GROUP_ID_WIDTH) - 1) << F_GROUP_ID_LSB
        wrote = before ^ (DBW_MASK << DBW_LSB) ^ grp_mask
        if graded:
            open_graded_window(TEST, self.logger)
        try:
            await self.fab._wr(cfg_lo, wrote)
            word = await self.fab.read32(cfg_lo)
            after = (word >> DBW_LSB) & DBW_MASK
            landed = (
                f"{name} e{entry} pass={tag} group_id wrote "
                f"{(wrote & grp_mask) >> F_GROUP_ID_LSB} read {(word & grp_mask) >> F_GROUP_ID_LSB} "
                f"(wrote 0x{wrote:08x}, read 0x{word:08x})"
            )
            if (word ^ wrote) & grp_mask:
                self.logger.error("CTRL-MISSING RO-WRITE-LANDED: %s", landed)
                raise AssertionError(f"CTRL-MISSING RO-WRITE-LANDED: {landed}")
            self.logger.info("CTRL-RO-WRITE-LANDED seen: %s", landed)
            if after != DBW_RO_VAL:
                raise AssertionError(
                    f"CHK-RO FAIL: {name} e{entry} pass={tag} data_bus_width read {after} "
                    f"after a write of {(wrote >> DBW_LSB) & DBW_MASK}, expected "
                    f"{DBW_RO_VAL} (wrote 0x{wrote:08x}, read 0x{word:08x})"
                )
            if (word & FILTER_CFG_LO_FIELDS) != (wrote & FILTER_CFG_LO_FIELDS):
                raise AssertionError(
                    f"CHK-RO FAIL: {name} e{entry} pass={tag} R/W fields read "
                    f"0x{word & FILTER_CFG_LO_FIELDS:08x} after a write of "
                    f"0x{wrote & FILTER_CFG_LO_FIELDS:08x} (group_id inverted, "
                    f"pre-write 0x{before & FILTER_CFG_LO_FIELDS:08x}) -- the write did not land"
                )
        finally:
            if graded:
                close_graded_window(self.logger)
        gmask = (1 << F_GROUP_ID_WIDTH) - 1
        await self.fab._wr(cfg_lo, before)
        restored = await self.fab.read32(cfg_lo)
        line = (
            f"{name} e{entry} pass={tag} wrote=0x{before:08x} "
            f"read=0x{restored:08x} field_mask=0x{FILTER_CFG_LO_FIELDS:08x}"
        )
        # Same text as SepChkLog.ctrl(): the later legs see the entry as the
        # CFG check left it, so a missing restore fails the leaf.
        if (restored & FILTER_CFG_LO_FIELDS) != (before & FILTER_CFG_LO_FIELDS):
            self.logger.error("CTRL-MISSING RO-RESTORE: %s", line)
            raise AssertionError(f"CTRL-MISSING RO-RESTORE: {line}")
        self.logger.info("CTRL-RO-RESTORE seen: %s", line)
        if restored != before:
            raise AssertionError(
                f"CHK-RO FAIL: {name} e{entry} pass={tag} FILTER_CONFIG restore wrote "
                f"0x{before:08x} read 0x{restored:08x}"
            )
        self.logger.info(
            "CHK-RO PASS: %s e%d pass=%s data_bus_width %d before, wrote %d (FILTER_CONFIG "
            "0x%08x), read %d (FILTER_CONFIG 0x%08x); group_id %d -> %d read %d, R/W fields "
            "read back as written",
            name,
            entry,
            tag,
            orig,
            (wrote >> DBW_LSB) & DBW_MASK,
            wrote,
            after,
            word,
            (before >> F_GROUP_ID_LSB) & gmask,
            (wrote >> F_GROUP_ID_LSB) & gmask,
            (word >> F_GROUP_ID_LSB) & gmask,
        )

    async def _chk_woset(self) -> None:
        """CHK-VALID-RW + CHK-WOSET on region/entry 1 (woset locks are permanent -> last).

        Per filter_ctrl.rdl (FILTER_CONFIG.locked), woset is the FILTER FILTER_CONFIG[63]
        (locked) bit only; the alias-remap REGION_ATTRS valid[63] bit is plain R/W
        (set sticks, clear works), which this test confirms as a distinct contract.
        woset_probe returns (after_set, after_clear): (1,1)=woset, (1,0)=RW.
        """
        # CHK-VALID-RW: alias-remap (seeded valid-region) REGION_ATTRS valid (bit 63 =
        # hi bit 31) is R/W (set->1, then clear succeeds with OKAY -> 0). Distinct region
        # from the R/W walk so neither disturbs the other.
        cfg = self.cfg_csr
        attrs_hi = ALIAS_BASE + cfg.alias_valid_region * ALIAS_STRIDE + ALIAS_ATTRS + 4
        s, c, r = await self.fab.woset_probe(attrs_hi, WOSET_HI_BIT)
        assert s == 1 and c == 0, (
            f"alias r{cfg.alias_valid_region} valid expected R/W: after_set={s} after_clear={c} (want 1/0)"
        )
        assert r == RESP_OKAY, f"alias valid clear write resp={r}, expected OKAY (RW, not locked)"
        self.logger.info(
            "CHK-VALID-RW PASS: alias r%d REGION_ATTRS valid bit is R/W (set->1, clear->0)",
            cfg.alias_valid_region,
        )

        # CHK-WOSET: inbound + outbound filter FILTER_CONFIG[63] locked is write-once-set
        # (seeded lock entry, DISTINCT from the field-R/W entry; the lock is permanent so
        # this is last). The set sticks, the clear-attempt write completes SLVERR and the
        # bit stays 1. The bit staying 1 shows the woset storage; the SLVERR on the clear
        # write shows the lock steers the hi-word write away. While the lock
        # is set, a write to the FILTER_CONFIG lo word (the R/W rule fields), START_ADDR
        # and END_ADDR also completes SLVERR and leaves the word unchanged. Source:
        # filter_ctrl.rdl FILTER_CONFIG.locked and hw/ip/axi_filter/doc/index.adoc
        # ("Locking a Filter Entry").
        # Every locked write runs and is logged before any code is graded, so a
        # wrong code on one register does not hide the response of the others.
        fails: list[str] = []
        for name, base, entry in (
            ("INFILT", INFILT_BASE, cfg.infilt_lock_entry),
            ("OUTFILT", OUTFILT_BASE, cfg.outfilt_lock_entry),
        ):
            entry_base = base + entry * FILTER_STRIDE
            cfg_hi = entry_base + FILTER_CONFIG + 4
            s, c, r = await self.fab.woset_probe(cfg_hi, WOSET_HI_BIT)
            assert s == 1 and c == 1, (
                f"{name} e{entry} FILTER_CONFIG locked woset: after_set={s} after_clear={c} (want 1/1)"
            )
            resps = [("FILTER_CONFIG hi", r)]
            for reg, off, flip in (
                # Flip every writable lo-word field (read_allowed, write_allowed,
                # entry_enabled, allow_ns, src_id, group_id, allow_burst); the RO
                # data_bus_width is outside the mask. An accepted write reads back
                # changed.
                ("FILTER_CONFIG lo", FILTER_CONFIG, FILTER_RW_MASK),
                # Flip 4 KB-aligned address bits: START/END store them for any
                # granule, so an accepted write would read back changed.
                ("START_ADDR", FILTER_START_ADDR, 0x0000_F000),
                ("END_ADDR", FILTER_END_ADDR, 0x0000_F000),
            ):
                before, after, wr = await self.fab.locked_write_probe(entry_base + off, flip)
                self.logger.info(
                    "CHK-WOSET %s e%d locked %s wrote 0x%08x: word 0x%08x -> 0x%08x",
                    name,
                    entry,
                    reg,
                    (before ^ flip) & 0xFFFF_FFFF,
                    before,
                    after,
                )
                resps.append((reg, wr))
                if after != before:
                    fails.append(
                        f"{name} e{entry} locked {reg} moved: 0x{before:08x} -> 0x{after:08x}"
                    )
            for reg, code in resps:
                self.logger.info(
                    "CHK-WOSET %s e%d locked %s write resp=%d (spec SLVERR=%d)",
                    name,
                    entry,
                    reg,
                    code,
                    RESP_SLVERR,
                )
                if code != RESP_SLVERR:
                    fails.append(
                        f"{name} e{entry} locked {reg} write resp={code}, expected SLVERR "
                        f"({RESP_SLVERR}): a write to a locked entry goes to the AXI error "
                        "subordinate"
                    )
        assert not fails, "CHK-WOSET FAIL: " + "; ".join(fails)
        self.logger.info(
            "CHK-WOSET PASS (INFILT e%d, OUTFILT e%d locked): set sticks; the "
            "FILTER_CONFIG hi clear write completes SLVERR; writes to the FILTER_CONFIG "
            "lo word, START_ADDR and END_ADDR complete SLVERR and leave the word "
            "unchanged",
            cfg.infilt_lock_entry,
            cfg.outfilt_lock_entry,
        )

    async def _chk_lock_all_then_reset(self) -> None:
        """CHK-LOCK-ALL + CHK-LOCK-RESET over every entry of both filter banks.

        Sets FILTER_CONFIG.locked on every entry, reads each back locked, then
        applies a cold reset. FILTER_CONFIG.locked is woset and software cannot
        clear it (filter_ctrl.rdl FILTER_CONFIG.locked); the filter CSRs are system
        peripherals on sep_reset_n, which cold reset asserts
        (hw/sys/sep/doc/clk_rst.adoc, boot-qualified SEP reset row). After the
        reset every FILTER_CONFIG word reads its RDL reset value, locked=0
        included, and a write to a formerly locked entry completes OKAY and lands.
        """
        cfg = self.cfg_csr
        lock = 1 << WOSET_HI_BIT
        entries = [
            (name, k, base + k * FILTER_STRIDE, reset)
            for name, base, count, reset in (
                ("INFILT", INFILT_BASE, INFILT_ENTRIES, _INFILT_CFG_RESET),
                ("OUTFILT", OUTFILT_BASE, OUTFILT_ENTRIES, _OUTFILT_CFG_RESET),
            )
            for k in range(count)
        ]
        woset_locked = {("INFILT", cfg.infilt_lock_entry), ("OUTFILT", cfg.outfilt_lock_entry)}

        # The outbound accesses run first: their filter pair must be written
        # while the entries still accept writes.
        await self._onebeat_outbound()

        # Lock step. Only the two CHK-WOSET entries may already be locked: every
        # other entry has reset locked=0 and no earlier leg sets it.
        found_locked = set()
        for name, k, entry, _ in entries:
            hi = entry + FILTER_CONFIG + 4
            cur = await self.fab.read32(hi)
            if cur & lock:
                found_locked.add((name, k))
            else:
                await self.fab._wr(hi, cur | lock)
        fails: list[str] = []
        if found_locked != woset_locked:
            fails.append(
                f"entries locked before this leg {sorted(found_locked)}, expected only the "
                f"CHK-WOSET entries {sorted(woset_locked)}"
            )
        for name, k, entry, reset in entries:
            lo = await self.fab.read32(entry + FILTER_CONFIG)
            hi = await self.fab.read32(entry + FILTER_CONFIG + 4)
            if (hi >> WOSET_HI_BIT) & 1 != 1:
                fails.append(f"{name} e{k} FILTER_CONFIG hi 0x{hi:08x}: locked != 1")
            # The reset readback below can only fail if the entry holds a
            # non-reset value now; the bank walk left one in every entry.
            if lo & FILTER_CFG_LO_FIELDS == reset & FILTER_CFG_LO_FIELDS:
                fails.append(
                    f"{name} e{k} FILTER_CONFIG lo 0x{lo:08x} already equals its reset "
                    "value before the reset"
                )
        assert not fails, "CHK-LOCK-ALL FAIL: " + "; ".join(fails)
        self.logger.info(
            "CHK-LOCK-ALL PASS: %d filter entries (%d inbound, %d outbound) read "
            "FILTER_CONFIG.locked=1; %d newly locked, %d already locked by CHK-WOSET; "
            "every FILTER_CONFIG lo word differs from its reset value",
            len(entries),
            INFILT_ENTRIES,
            OUTFILT_ENTRIES,
            len(entries) - len(found_locked),
            len(found_locked),
        )

        # Cold reset through rst_ni; sep_reset_n must be low at the hold end.
        por = await self.pulse_rst_ni()
        held = por["sep_reset_n_at_hold_end"]
        assert held == 0, (
            f"CHK-LOCK-RESET FAIL: dbg_sep_reset_n_o={held} at the end of the rst_ni "
            "hold, expected 0: cold reset asserts sep_reset_n"
        )
        self.logger.info(
            "CHK-LOCK-RESET cold reset: dbg_sep_reset_n_o=%d at the rst_ni hold end, "
            "released after %d clocks",
            held,
            por["release_clks"],
        )

        for name, k, entry, reset in entries:
            lo = await self.fab.read32(entry + FILTER_CONFIG)
            hi = await self.fab.read32(entry + FILTER_CONFIG + 4)
            want_lo, want_hi = reset & 0xFFFF_FFFF, reset >> 32
            if (lo, hi) != (want_lo, want_hi):
                fails.append(
                    f"{name} e{k} FILTER_CONFIG read 0x{hi:08x}_{lo:08x}, RDL reset "
                    f"0x{want_hi:08x}_{want_lo:08x}"
                )
        assert not fails, "CHK-LOCK-RESET FAIL: " + "; ".join(fails[:8])
        self.logger.info(
            "CHK-LOCK-RESET PASS: after the cold reset all %d filter entries read "
            "FILTER_CONFIG = RDL reset (inbound 0x%016x, outbound 0x%016x), locked=0",
            len(entries),
            _INFILT_CFG_RESET,
            _OUTFILT_CFG_RESET,
        )

        # A formerly locked entry accepts a write again: OKAY (the strict write
        # raises otherwise) and the written fields read back.
        obs = []
        for name, base, k in (
            ("INFILT", INFILT_BASE, cfg.infilt_lock_entry),
            ("OUTFILT", OUTFILT_BASE, cfg.outfilt_lock_entry),
        ):
            pre, wrote, rb = await self.fab.rw_changed(
                base + k * FILTER_STRIDE + FILTER_CONFIG, cfg.filter_pattern, FILTER_CFG_LO_FIELDS
            )
            assert rb & FILTER_CFG_LO_FIELDS == wrote, (
                f"CHK-LOCK-RESET FAIL: {name} e{k} FILTER_CONFIG lo after the reset: wrote "
                f"0x{wrote:08x} (pre-write 0x{pre:08x}), read 0x{rb:08x}, expected fields "
                f"0x{wrote:08x}"
            )
            obs.append(f"{name} e{k} 0x{pre:08x}->0x{rb:08x}")
        self.logger.info(
            "CHK-LOCK-RESET PASS: formerly locked entries accept a FILTER_CONFIG write "
            "after the cold reset (OKAY, fields read back): %s",
            ", ".join(obs),
        )

    async def _onebeat_lsu(
        self, op: SepAxiOp, addr: int, wdata: int = 0
    ) -> tuple[SepAxiAccessSeq, list]:
        """One single-beat 4-byte LSU access with LSU attributes.

        AxLEN 0, INCR, lock 0, qos 0, AxUSER = SEP's ID, AxREGION = addr[31:28],
        AxPROT 0b001 (AXPROT_LSU), AxCACHE 0b0000, ID 0. The addresses used lie
        outside region 12. crt0 sets every other region side-effect in mrac, so the
        LSU drives AxCACHE 0b0000 on them (hw/sys/sep/doc/cpu.adoc, LSU AxCACHE).
        Returns the sequence and the (rresp, rid, rlast) of every R beat the s_axi
        monitor saw during the access.
        """
        mon = self.env.axi_monitor
        seq = SepAxiAccessSeq(
            f"onebeat_{op.value}",
            op=op,
            addr=addr,
            wdata=wdata,
            length=4,
            size=2,
            user=SEP_SOURCE_ID,
            axi_id=0,
            prot=AXPROT_LSU,
            attrs={"region": (addr >> 28) & 0xF, "lock": 0, "qos": 0, "cache": 0b0000},
        )
        mon.start_beat_capture()
        await self.start_seq(seq)
        mon.take_beat_capture()
        return seq, list(mon.last_beat_detail)

    async def _onebeat_outbound(self) -> None:
        """CHK-OUT-ONEBEAT + CHK-SMC-ONEBEAT: single-beat accesses on every outbound route.

        Routes (hw/sys/sep/doc/fabric.adoc, "Transaction Routing"): the SMC
        aperture goes to sep_ext_to_smc_axi_req_o without the outbound filter;
        the SMU aperture and the AP and STEE regions leave on the SMN outbound
        port through the outbound filter. One enabled outbound pair over the
        whole 56-bit range, allow_ns 0 and 1, src_id 0 (wildcard), admits every
        one of them (hw/ip/axi_filter/doc/index.adoc, "Match, Then Permit").
        The AP and STEE regions used hold their RDL reset REGION_ATTRS, valid 0,
        so the address leaves unchanged (output_remap.rdl REGION_ATTRS.valid);
        the SMU path does not translate. With smn_outbound_rd_addr_data_i = 1
        the outbound responder returns {~a, a} for the 8-byte-aligned address a
        (tb/sep_outbound_mbx.sv header), so a 4-byte read of an 8-byte-aligned
        word returns a[31:0]. The PR-OUT tap shows all 56 address bits. BH-SMC
        returns the bytes written (tb/sep_smc_route_mem.sv header).
        """
        cfg = self.cfg_csr
        dut = cocotb.top

        # Guards: the regions used and the SMU pair hold their RDL reset values.
        ap_r = (cfg.ap_region + 1) % N_REGIONS
        stee_r = (cfg.stee_region + 1) % N_REGIONS
        guard: list[str] = []
        for name, base, r in (("AP", AP_BASE, ap_r), ("STEE", STEE_BASE, stee_r)):
            a = base + r * REMAP_STRIDE + REMAP_ATTRS
            got = await self.fab.read32(a) | (await self.fab.read32(a + 4) << 32)
            if got != REMAP_ATTRS_RESET:
                guard.append(f"{name} r{r} REGION_ATTRS 0x{got:016x} != 0x{REMAP_ATTRS_RESET:016x}")
        smu_base_reg = SEP_CPU_CTRL.addr("SMU_GLOBAL_BASE_ADDR")
        smu = (
            await self.fab.read32(smu_base_reg) | (await self.fab.read32(smu_base_reg + 4) << 32),
            await self.fab.read32(SEP_CPU_CTRL.addr("SMU_REGION_SIZE")),
        )
        if smu != (SMU_BASE, SMU_SIZE & 0xFFFF_FFFF):
            guard.append(
                f"SMU base/size 0x{smu[0]:016x}/0x{smu[1]:08x} != RDL reset "
                f"0x{SMU_BASE:016x}/0x{SMU_SIZE & 0xFFFF_FFFF:08x}"
            )
        assert not guard, "GUARD-ONEBEAT FAIL: " + "; ".join(guard)

        outf = SepFilterBank(self, "out")
        pair = tuple(i for i in range(OUTFILT_ENTRIES) if i != cfg.outfilt_lock_entry)[:2]
        await outf.program_pair(pair, 0, ADDR_MASK)

        for n in range(1, _FUSE_POLL_MAX + 1):
            if await self.fab.read32(SMC_FUSE_STATUS) & SMC_FUSE_DONE:
                break
            await ClockCycles(dut.clk_i, _FUSE_POLL_GAP)
        else:
            raise AssertionError(
                f"GUARD-ONEBEAT FAIL: smc_fuse_sense_done still 0 after {_FUSE_POLL_MAX} reads"
            )

        dut.smn_outbound_rd_addr_data_i.value = 1
        await ClockCycles(dut.clk_i, 1)
        on = self.rd(dut.smn_outbound_rd_addr_data_i)
        assert on == 1, f"GUARD-ONEBEAT FAIL: smn_outbound_rd_addr_data_i={on}, expected 1"
        self.logger.info(
            "GUARD-ONEBEAT PASS: AP r%d and STEE r%d REGION_ATTRS = RDL reset 0x%016x, SMU "
            "base/size 0x%016x/0x%08x at RDL reset, outbound pair e%d/e%d over the 56-bit "
            "range, SMC fuse sense done after %d reads, smn_outbound_rd_addr_data_i=%d",
            ap_r,
            stee_r,
            REMAP_ATTRS_RESET,
            *smu,
            pair[0],
            pair[1],
            n,
            on,
        )

        taps = start_taps("PR-OUT", "PR-SMC")
        try:
            obs = []
            for name, addr in (
                ("AP", AP_REGION_BASE + ap_r * (1 << IDX_START) + IN_REGION),
                ("STEE", STEE_REGION_BASE + stee_r * (1 << IDX_START) + IN_REGION),
                ("SMU", SMU_WORD),
            ):
                mark = taps["PR-OUT"].mark()
                seq, beats = await self._onebeat_lsu(SepAxiOp.READ, addr)
                ar_addrs = taps["PR-OUT"].addrs(mark, "ar")
                seen = _addr_text(ar_addrs)
                want = addr & ~0x7 & 0xFFFF_FFFF
                got = seq.rdata & 0xFFFF_FFFF
                assert seq.resp_code == RESP_OKAY and got == want and ar_addrs == [addr], (
                    f"CHK-OUT-ONEBEAT FAIL: {name} read 0x{addr:08x} resp={seq.resp_code} "
                    f"(want {RESP_OKAY}) rdata=0x{got:08x} (want 0x{want:08x}) PR-OUT "
                    f"ARADDR=[{seen}] (want one, 0x{addr:014x})"
                )
                self._onebeat_rlast(name, beats)
                obs.append(f"{name} 0x{addr:08x}->0x{got:08x} ARADDR={seen}")
            self.logger.info(
                "CHK-OUT-ONEBEAT PASS: single-beat reads answer OKAY with the responder's "
                "address word and leave once on the SMN outbound port at the address read: %s",
                ", ".join(obs),
            )

            smc = taps["PR-SMC"]
            mark = smc.mark()
            wr, _ = await self._onebeat_lsu(SepAxiOp.WRITE, SMC_WORD, SMC_MARKER)
            aws, ws = smc.addrs(mark, "aw"), smc.since(mark, "w")
            lasts = [b.fields.get("last") for b in ws]
            assert len(ws) == 1 and lasts[0] == 1, (
                f"CTRL-ONEBEAT-LAST FAIL: SMC write W beats={len(ws)} WLAST={lasts} on "
                "sep_ext_to_smc_axi_req_o, expected one beat with WLAST=1"
            )
            self.logger.info(
                "CTRL-ONEBEAT-LAST SMC write: one W beat with WLAST=%d on sep_ext_to_smc_axi_req_o",
                lasts[0],
            )
            mark = smc.mark()
            rd, beats = await self._onebeat_lsu(SepAxiOp.READ, SMC_WORD)
            ars = smc.addrs(mark, "ar")
            self._onebeat_rlast("SMC", beats)
            got = rd.rdata & 0xFFFF_FFFF
            ok = (
                wr.resp_code == RESP_OKAY
                and rd.resp_code == RESP_OKAY
                and aws == [SMC_WORD]
                and ars == [SMC_WORD]
                and got == SMC_MARKER
            )
            assert ok, (
                f"CHK-SMC-ONEBEAT FAIL: write resp={wr.resp_code} read resp={rd.resp_code} "
                f"(want {RESP_OKAY}), PR-SMC AWADDR=[{_addr_text(aws)}] "
                f"ARADDR=[{_addr_text(ars)}] (want one each, 0x{SMC_WORD:014x}), "
                f"read 0x{got:08x} (want 0x{SMC_MARKER:08x})"
            )
            self.logger.info(
                "CHK-SMC-ONEBEAT PASS: single-beat write and read of 0x%08x answer OKAY, "
                "reach sep_ext_to_smc_axi once each at AWADDR=%s ARADDR=%s, and the read "
                "returns the written 0x%08x",
                SMC_WORD,
                _addr_text(aws),
                _addr_text(ars),
                got,
            )
        finally:
            dut.smn_outbound_rd_addr_data_i.value = 0
            await stop_taps(taps)

    def _onebeat_rlast(self, name: str, beats: list) -> None:
        """CTRL-ONEBEAT-LAST: the single R beat of a read carries RLAST."""
        lasts = [b[2] for b in beats]
        assert len(beats) == 1 and lasts[0] == 1, (
            f"CTRL-ONEBEAT-LAST FAIL: {name} read R beats={len(beats)} RLAST={lasts} on "
            "s_axi, expected one beat with RLAST=1"
        )
        self.logger.info("CTRL-ONEBEAT-LAST %s read: one R beat with RLAST=%d", name, lasts[0])
