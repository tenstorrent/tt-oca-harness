# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""L1 cache parity and SECDED errors, read from the bus error units and cluster_ded.

cpu.adoc, "Memory System": "L1 I-Cache per core ... tag/data parity", "L1
D-Cache per core ... tag/data SECDED ECC". cpu.adoc, "Bus Error Reporting":
each core's BEU "reports errors seen by that core's L1 caches: instruction-cache
correctable errors, ..., data-cache correctable errors, data-cache uncorrectable
errors"; "A data-cache tag error is reported on the access that reads the tag. A
data-cache data error is reported only when the line that holds it leaves the
cache dirty ... A data error in a clean line, correctable or uncorrectable, is
repaired without a report: the cache invalidates the line and fetches it again,
no BEU event accrues, `CAUSE` and `PHYS_ADDR` are not captured, and
`cluster_ded` is not asserted"; "`ENABLE` selects events that capture `CAUSE`
and `PHYS_ADDR` while `CAUSE` is zero. Instruction-cache correctable errors
capture a physical address of zero. The register named `ACCRUED_ENABLE` is
instead sticky event status".
bus_error_unit.rdl gives the event numbers (read here from the generated
header): 2 instruction-cache correctable, 6 data-cache correctable, 7 data-cache
uncorrectable. port_table.adoc, `smc_ras_o`:
"`cluster_ded` is not held: an uncorrectable data-cache tag access or writeback
beat asserts it for one cycle", and the scratchpad is its only other source.

`REGION_SIZE` is fixed at 16 MiB (smc_base_config.rdl), so SEP_IN cannot reach
the BEUs; each core reads its own. The four cores run `ecc_load_loop` from the
scratchpad. Every pass of its loop stores to one scratchpad word and loads the
next one (so the core keeps one I-cache region in use and a D-cache line of its
own in use and dirty: a data-cache data error is reported on the writeback of
the line), reads the core's BEU and publishes it in CPU_CTRL scratch registers
that SEP_IN reads. No store writes the loaded word: a store writes the whole
codeword, which erases a flip that lands after the store has read the word.

    lui  t0, 0xc0061; slli t0, t0, 32; srli t0, t0, 32   # the word the loop stores to
    lui  s0, 0xc0039; slli s0, s0, 32; srli s0, s0, 32   # CPU_CTRL
    lui  s1, 0xc8010; slli s1, s1, 32; srli s1, s1, 32   # BEU of core 0
    csrr a0, mhartid
    slli a1, a0, 12;  add s1, s1, a1                     # BEU of this core
    slli a1, a0, 3;   add s2, s0, a1
    slli a1, a0, 6;   add t0, t0, a1                     # one cache line per core
    addi s3, zero, 0
    ld   s4, 0xe8(s0)                                    # SCRATCH[13]: nonzero = load only
  loop:
    bnez s4, load
    sw   s3, 0(t0)                                       # keeps the D-cache line dirty
  load:
    lw   t2, 8(t0)                                       # the D-cache load
    addi s3, s3, 1
    ld   a2, 0x20(s1); ld a3, 0x00(s1); ld a4, 0x08(s1)  # ACCRUED_ENABLE, CAUSE, PHYS_ADDR
    slli a3, a3, 8;   or a2, a2, a3
    slli a3, s3, 16;  or a2, a2, a3
    sd   a2, 0xa0(s2)                                    # SCRATCH[4 + core]: count, CAUSE, accrued
    sd   a4, 0xc0(s2)                                    # SCRATCH[8 + core]: PHYS_ADDR[31:0]
    ld   a5, 0xe0(s0)                                    # SCRATCH[12]: clear request
    beqz a5, loop
    sd   zero, 0x20(s1)                                  # clear ACCRUED_ENABLE
    addi a6, zero, 0x7c0; sd a6, 0x08(s1)                # PHYS_ADDR sentinel
    sd   zero, 0x00(s1)                                  # clear CAUSE
    j    loop

The image is the 64-bit words of that program, each with the scratchpad's
check byte. A stored bit (or two) is flipped in every word of a cache array, of
every core or of one; the values graded are the BEU registers each core read
back and the wrapper's `cluster_ded`. The loop count in the published word shows
the core was still running when a value was read.

Where a flip goes is bench stimulus, not an expected value, and no document
gives it. A cache row holds two codewords; the codeword width is taken from the
memory wrapper's interface types (`chipyard_4core_mem_pkg`, data width over
write-mask width, read through `tb_cpu_ecc_poke_codeword_bits`). Only the
documented effect is graded: one flipped bit must give the correctable event and
two the uncorrectable one. Every array has a one-bit phase, so a width that put
both flips in one codeword would show as an uncorrectable event (SECDED) or as
no event (parity) and fail. Which data bank belongs to which core is not
documented either: the one-bank phase requires one BEU to report per bank and
four different BEUs over the four banks, and logs the pairing as observed.

Dirty and clean lines: `smc_ecc_dcache_secded_beu_test` grades the reported
dirty-line case, `smc_ecc_dcache_clean_line_sec_beu_test` the unreported
clean-line repair.

DOES NOT DEFEND: the BEU interrupt outputs, `PHYS_ADDR` of a data-cache event
(logged, no document states it), the BEU `ENABLE` reset value (the capture of
`CAUSE` depends on it, but it is not read), the data a core loads after an
uncorrectable error, or an uncorrectable data error in a clean line (stated by
cpu.adoc, not flipped here).
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import SPM_MEMORY_BASE, beu_u32, smc_addr, smc_indexed_addr
from .smc_cpu_vip_utils import (
    CPU_RESET_VECTOR_SCRATCH,
    _hold_cpu_boot_plusarg,
    _release_held_cpu_boot,
)
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_ecc_poke_utils import (
    POKE_ALL_BANKS,
    POKE_ALL_ENTRIES,
    POKE_DCACHE_DATA,
    POKE_DCACHE_TAG,
    POKE_ICACHE_DATA,
    POKE_ICACHE_TAG,
    POKE_ROM,
    POKE_SCRATCH,
    ecc_codeword_bits,
    ecc_control,
    ecc_controls_must_have_failed,
    ecc_poke,
    ecc_poke_idle,
)
from .smc_scratch_residency_utils import snapshot_scratch_bank_reads
from .smc_spm_bank_formula_test_seq import bank_of, entry_of

ROM_BASE = smc_addr("SMC_TOP_SPM_ROM_MEMORY_BASE_ADDR")
CORE_COUNT = 4
# CPU_CTRL scratch registers the load loop uses (see the listing above).
_STATUS_REG = 4
_PHYS_REG = 8
_CLEAR_REG = 12
_LOAD_ONLY_REG = 13
# Event numbers from the RDL-generated header; an event is also its bit in
# ACCRUED_ENABLE and the other enable registers.
EVT_ICACHE_CORRECTABLE = beu_u32("BUS_ERROR_UNIT__ENABLE__ICACHE_CORRECTABLE_bp")
EVT_DCACHE_CORRECTABLE = beu_u32("BUS_ERROR_UNIT__ENABLE__DCACHE_CORRECTABLE_bp")
EVT_DCACHE_UNCORRECTABLE = beu_u32("BUS_ERROR_UNIT__ENABLE__DCACHE_UNCORRECTABLE_bp")
# The PHYS_ADDR value the loop writes on a clear, which no capture produces.
PHYS_SENTINEL = 0x7C0

# The scratchpad word of core 0 that the loop stores to; core n's is one 64-byte
# line further per core, so (cpu.adoc bank formula) it lies in scratch bank n.
_LOOP_WORD_OFFSET = 0x1000
# A scratchpad word no core uses, for the planted double error of a control.
_PLANT_OFFSET = 0x2000
ONE_BIT = 0b01
TWO_BITS = 0b11

_BOOT_BOUND_CYCLES = 400_000
_LOOP_SETTLE_CYCLES = 4_000
_EVENT_POLLS = 8
_EVENT_POLL_GAP_CYCLES = 500
_QUIET_CYCLES = 20_000
# One 64-byte D-cache line (cpu.adoc: 4 KiB, 32 sets x 2 ways) in 8-byte scratchpad words.
CLEAN_LINE_REFILL_READS = 64 // 8


def _scratch(index: int) -> int:
    return smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", index)


class _SmcL1CacheBeuSeq(SmcCsrSeq):
    """Boot the load loop, baseline the four BEUs, then flip cache words."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.chk_seen: set[str] = set()
        self.ded_cycles = 0
        self.codeword_bits: dict[int, int] = {}

    def _chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self.chk_seen.add(chk_id)

    async def _count_ded_cycles(self) -> None:
        """Count the clk_smc_i cycles on which live cluster_ded reads 1 (it is not held)."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_smc_i)
            if dut.tb_cluster_ded.value.is_resolvable and int(dut.tb_cluster_ded.value):
                self.ded_cycles += 1

    async def _status(self, n: int, label: str) -> tuple[int, int, int]:
        """Core `n`'s published (loop count, CAUSE, ACCRUED_ENABLE)."""
        word = await self.csr_read(
            f"CORE{n}_BEU_STATUS_{label}", _scratch(_STATUS_REG + n), length=8
        )
        return (word >> 16) & 0xFFFF, (word >> 8) & 0xFF, word & 0xFF

    async def _phys(self, n: int, label: str) -> int:
        return await self.csr_read(f"CORE{n}_BEU_PHYS_{label}", _scratch(_PHYS_REG + n), length=8)

    async def _live_status(self, n: int, label: str) -> tuple[int, int]:
        """(CAUSE, ACCRUED_ENABLE) of core `n`, from a pass of the loop later than the call."""
        clk = cocotb.top.clk_smc_i
        first, _, _ = await self._status(n, f"{label}_COUNT")
        for _ in range(_EVENT_POLLS):
            await ClockCycles(clk, _EVENT_POLL_GAP_CYCLES)
            count, cause, accrued = await self._status(n, label)
            if count != first:
                return cause, accrued
        raise AssertionError(
            f"core {n} {label}: the loop count stayed {first} over {_EVENT_POLLS} reads; the "
            "core no longer runs the load loop"
        )

    async def _poke_both_codewords(
        self, target: int, mask: int, phase: str, *, bank: int = POKE_ALL_BANKS
    ) -> None:
        """Flip `mask` in each of the two codewords of every row of `target`.

        `bank` is one bank (one core's array) or every bank. A row is two
        codewords of `codeword_bits[target]` bits, so a flip at bit 0 and one
        at that width put one in each.
        """
        for bit in (0, self.codeword_bits[target]):
            await ecc_poke(
                mask, target=target, bank=bank, entry=POKE_ALL_ENTRIES, bit=bit, phase=phase
            )

    async def _plant_ded(self, name: str) -> None:
        """Control `PLANT_DED_<name>`: a real scratchpad double error, read over SEP_IN."""
        if not ecc_control(f"PLANT_DED_{name}"):
            return
        addr = SPM_MEMORY_BASE + _PLANT_OFFSET
        await self.csr_write(f"PLANT_DED_{name}_WRITE", addr, 0x5A5A_0000_A5A5_0000, length=8)
        await ecc_poke(
            TWO_BITS,
            target=POKE_SCRATCH,
            bank=bank_of(_PLANT_OFFSET),
            entry=entry_of(_PLANT_OFFSET),
        )
        # The response of an uncorrectable scratchpad read is not specified.
        item = SmcSysAxiItem(f"rd_PLANT_DED_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = 8
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        await ClockCycles(cocotb.top.clk_smc_i, _EVENT_POLL_GAP_CYCLES)

    async def _boot_and_baseline(self, *, load_only: bool = False) -> None:
        dut = cocotb.top
        clk = dut.clk_smc_i
        assert "smc_scratch_ram_hex" in cocotb.plusargs and _hold_cpu_boot_plusarg(), (
            "the L1 cache error leaves need +smc_hold_cpu_boot and +smc_scratch_ram_hex "
            "(the load loop the caches serve)"
        )
        ecc_poke_idle()
        for target in (POKE_ICACHE_DATA, POKE_ICACHE_TAG, POKE_DCACHE_DATA, POKE_DCACHE_TAG):
            self.codeword_bits[target] = await ecc_codeword_bits(target)
        ecc_poke_idle()
        cocotb.log.info(
            "codeword widths from the memory wrapper interface types: I-cache data %d, "
            "I-cache tag %d, D-cache data %d, D-cache tag %d",
            *(
                self.codeword_bits[t]
                for t in (POKE_ICACHE_DATA, POKE_ICACHE_TAG, POKE_DCACHE_DATA, POKE_DCACHE_TAG)
            ),
        )
        cocotb.start_soon(self._count_ded_cycles())
        await ClockCycles(clk, 2)
        # Read once by each core before its loop: nonzero makes the loop load only.
        await self.csr_write("LOOP_LOAD_ONLY", _scratch(_LOAD_ONLY_REG), int(load_only), length=8)
        mode = await self.csr_read("LOOP_LOAD_ONLY_RB", _scratch(_LOAD_ONLY_REG), length=8)
        assert mode == int(load_only), f"loop mode register read {mode}, wrote {int(load_only)}"
        scratch_base = int(dut.tb_cpu_scratch_read_count.value)
        await _release_held_cpu_boot(self, CPU_RESET_VECTOR_SCRATCH)
        waited = 0
        while int(dut.tb_cpu_scratch_read_count.value) == scratch_base:
            assert waited < _BOOT_BOUND_CYCLES, (
                f"no scratch read within {_BOOT_BOUND_CYCLES} cycles of the boot release: "
                "the cores never fetched the load loop"
            )
            await ClockCycles(clk, 1)
            waited += 1
        await ClockCycles(clk, _LOOP_SETTLE_CYCLES)
        await self._expect_quiet("BASE")
        assert int(dut.tb_cluster_ded_seen.value) == 0, (
            "cluster_ded was already seen after a boot with no flipped word"
        )

    async def _expect_quiet(self, label: str) -> None:
        for n in range(CORE_COUNT):
            cause, accrued = await self._live_status(n, label)
            assert accrued == 0 and cause == 0, (
                f"BEU{n} {label}: ACCRUED_ENABLE 0x{accrued:x} CAUSE {cause} with no flipped "
                "word in a cache this core is using"
            )

    async def _arm(self, label: str) -> None:
        """Have every core clear its BEU event state and plant the PHYS_ADDR sentinel."""
        clk = cocotb.top.clk_smc_i
        await self.csr_write(f"BEU_CLEAR_REQ_{label}", _scratch(_CLEAR_REG), 1, length=8)
        for n in range(CORE_COUNT):
            for _ in range(_EVENT_POLLS):
                await ClockCycles(clk, _EVENT_POLL_GAP_CYCLES)
                _, cause, accrued = await self._status(n, f"{label}_ARM")
                phys = await self._phys(n, f"{label}_ARM")
                if (cause, accrued, phys) == (0, 0, PHYS_SENTINEL):
                    break
            else:
                raise AssertionError(
                    f"core {n} {label}: after the clear request the BEU reads CAUSE {cause} "
                    f"ACCRUED_ENABLE 0x{accrued:x} PHYS_ADDR 0x{phys:x}, expected 0, 0 and the "
                    f"sentinel 0x{PHYS_SENTINEL:x}"
                )
        await self.csr_write(f"BEU_CLEAR_DONE_{label}", _scratch(_CLEAR_REG), 0, length=8)
        # Every core passes its clear-request read at least once more.
        await ClockCycles(clk, _LOOP_SETTLE_CYCLES)

    async def _expect_event(self, n: int, event: int, label: str) -> int:
        """Require `event` accrued on BEU `n` and captured in CAUSE; return PHYS_ADDR.

        Other accrued bits are logged, not graded: no document says an event comes alone.
        """
        clk = cocotb.top.clk_smc_i
        cause = accrued = 0
        for _ in range(_EVENT_POLLS):
            cause, accrued = await self._live_status(n, label)
            if accrued & (1 << event):
                break
            await ClockCycles(clk, _EVENT_POLL_GAP_CYCLES)
        assert accrued & (1 << event), (
            f"BEU{n} {label}: ACCRUED_ENABLE 0x{accrued:x} after {_EVENT_POLLS} reads, expected "
            f"event {event} (bit 0x{1 << event:x})"
        )
        if accrued != 1 << event:
            cocotb.log.info(
                "OBS-BEU-OTHER-EVENTS: BEU%d %s ACCRUED_ENABLE 0x%x holds bits beside event %d "
                "(not specified, measured)",
                n,
                label,
                accrued,
                event,
            )
        assert cause == event, f"BEU{n} {label}: CAUSE {cause}, expected {event}"
        return await self._phys(n, label)

    async def _expect_no_recurrence(self, label: str) -> None:
        """After a clear, no BEU may report again: the flipped word was repaired."""
        await self._arm(f"{label}_CLR")
        await ClockCycles(cocotb.top.clk_smc_i, _QUIET_CYCLES)
        await self._expect_quiet(f"{label}_QUIET")


class smc_ecc_icache_parity_beu_test_seq(_SmcL1CacheBeuSeq):
    """I-cache data and tag parity errors: BEU event 2, address zero, no cluster DED."""

    def __init__(self, name: str = "smc_ecc_icache_parity_beu_test_seq") -> None:
        super().__init__(name)

    async def body(self) -> None:
        dut = cocotb.top
        await self._boot_and_baseline()

        for target, chk, what in (
            (POKE_ICACHE_DATA, "CHK-ICACHE-DATA-PARITY-BEU", "data"),
            (POKE_ICACHE_TAG, "CHK-ICACHE-TAG-PARITY-BEU", "tag"),
        ):
            await self._arm(what.upper())
            refills_before = int(dut.tb_cpu_scratch_read_count.value)
            await self._poke_both_codewords(target, ONE_BIT, f"ICACHE_{what.upper()}")
            for n in range(CORE_COUNT):
                phys = await self._expect_event(n, EVT_ICACHE_CORRECTABLE, what.upper())
                assert phys == 0, (
                    f"BEU{n} PHYS_ADDR 0x{phys:x} after an I-cache {what} parity error, expected "
                    f"a captured zero (sentinel 0x{PHYS_SENTINEL:x})"
                )
            refills = int(dut.tb_cpu_scratch_read_count.value) - refills_before
            assert refills > 0, (
                f"no scratch read after the I-cache {what} flip: the line was not refetched"
            )
            await self._expect_no_recurrence(what.upper())
            self._chk(
                chk,
                f"one bit flipped in both codewords of every I-cache {what} row of the four "
                f"cores: each of {CORE_COUNT} BEUs accrued event {EVT_ICACHE_CORRECTABLE}, "
                f"captured CAUSE {EVT_ICACHE_CORRECTABLE} and PHYS_ADDR 0 over a sentinel; "
                f"{refills} scratch reads refilled the lines and no BEU reported again in "
                f"{_QUIET_CYCLES} cycles after a clear",
            )

        await self._plant_ded("ICACHE")
        ded_seen = int(dut.tb_cluster_ded_seen.value)
        assert ded_seen == 0, "cluster_ded asserted on an I-cache parity error"
        self._chk(
            "CHK-ICACHE-PARITY-NO-DED",
            "sticky cluster_ded stayed 0 from cold reset across the I-cache data and tag "
            "parity errors the four BEUs reported",
        )

        # ROM: port_table.adoc names the sources of cluster_ded and the ROM is
        # not one. The read-back of the flipped word only shows the flip landed
        # and the word was read; it is a guard, not a graded value.
        before = await self.csr_read("ROM_WORD0", ROM_BASE, length=8)
        await ecc_poke(TWO_BITS, target=POKE_ROM, entry=0, phase="ROM")
        after = await self.csr_read("ROM_WORD0_FLIPPED", ROM_BASE, length=8)
        assert after == before ^ TWO_BITS, (
            f"ROM word 0 read 0x{after:016x} after two stored bits were flipped, expected "
            f"0x{before ^ TWO_BITS:016x} (0x{before:016x} with bits [1:0] inverted)"
        )
        await ecc_poke(TWO_BITS, target=POKE_ROM, entry=0)
        restored = await self.csr_read("ROM_WORD0_RESTORED", ROM_BASE, length=8)
        assert restored == before, f"ROM word 0 read 0x{restored:016x} after the restore"
        await ClockCycles(dut.clk_smc_i, _EVENT_POLL_GAP_CYCLES)
        beu = [await self._live_status(n, "ROM") for n in range(CORE_COUNT)]
        await self._plant_ded("ROM")
        ded_seen = int(dut.tb_cluster_ded_seen.value)
        assert ded_seen == 0, "cluster_ded asserted on a read of a flipped ROM word"
        self._chk(
            "CHK-ROM-FLIP-NO-DED",
            f"sticky cluster_ded stayed 0 across a SEP_IN read of ROM word 0 with two stored "
            f"bits flipped (poke-landed guard: read 0x{before:016x}, then 0x{after:016x}); the "
            f"four BEUs' (CAUSE, ACCRUED_ENABLE) after it, not specified, measured: {beu}",
        )
        ecc_controls_must_have_failed()


class smc_ecc_dcache_secded_beu_test_seq(_SmcL1CacheBeuSeq):
    """D-cache single and double errors: BEU events 6 and 7, cluster DED on 7 only."""

    def __init__(self, name: str = "smc_ecc_dcache_secded_beu_test_seq") -> None:
        super().__init__(name)

    async def _flip_and_expect(self, target: int, mask: int, event: int, label: str):
        """Flip in every core's array, then require `event` on the four BEUs.

        Returns (PHYS_ADDR list, DED cycles).
        """
        await self._arm(label)
        ded_before = self.ded_cycles
        await self._poke_both_codewords(target, mask, f"DCACHE_{label}")
        phys = [await self._expect_event(n, event, label) for n in range(CORE_COUNT)]
        return phys, self.ded_cycles - ded_before

    async def body(self) -> None:
        dut = cocotb.top
        await self._boot_and_baseline()

        # One data bank at a time. cpu.adoc: a BEU "reports errors seen by that
        # core's L1 caches", so one bank's flips must reach one BEU, and the
        # four banks four different BEUs. Which BEU answers for which bank is
        # logged, not compared against an expected pairing.
        phys = []
        owners = []
        ded_before = self.ded_cycles
        for bank in range(CORE_COUNT):
            label = f"DATA_SEC{bank}"
            await self._arm(label)
            writes_before = int(dut.tb_cpu_scratch_write_count.value)
            await self._poke_both_codewords(POKE_DCACHE_DATA, ONE_BIT, "DCACHE_DATA_SEC", bank=bank)
            if ecc_control("EXTRA_DCACHE_CORE"):
                await self._poke_both_codewords(
                    POKE_DCACHE_DATA, ONE_BIT, "DCACHE_DATA_SEC", bank=(bank + 1) % CORE_COUNT
                )
            reporters: list[int] = []
            for _ in range(_EVENT_POLLS):
                await ClockCycles(dut.clk_smc_i, _EVENT_POLL_GAP_CYCLES)
                status = [await self._live_status(n, label) for n in range(CORE_COUNT)]
                reporters = [n for n, (_, accrued) in enumerate(status) if accrued]
                if reporters:
                    break
            assert reporters, (
                f"D-cache data bank {bank} {label}: no BEU accrued an event in {_EVENT_POLLS} "
                f"rounds of reads, expected event {EVT_DCACHE_CORRECTABLE} on one"
            )
            await ClockCycles(dut.clk_smc_i, _LOOP_SETTLE_CYCLES)
            status = [await self._live_status(n, f"{label}_ALL") for n in range(CORE_COUNT)]
            reporters = [n for n, (cause, accrued) in enumerate(status) if accrued or cause]
            assert len(reporters) == 1, (
                f"BEUs {reporters} hold an event after a flip in D-cache data bank {bank} alone "
                f"(CAUSE, ACCRUED_ENABLE per BEU: {status}), expected one BEU"
            )
            owner = reporters[0]
            owners.append(owner)
            phys.append(await self._expect_event(owner, EVT_DCACHE_CORRECTABLE, label))
            writes = int(dut.tb_cpu_scratch_write_count.value) - writes_before
            cocotb.log.info(
                "OBS-DCACHE-BANK-CORE: core %d, dirty line: one bit flipped in both codewords of "
                "every row of D-cache data bank %d gave BEU%d ACCRUED_ENABLE 0x%x, CAUSE %d, "
                "PHYS_ADDR 0x%x; %d scratchpad write beats since the flip",
                owner,
                bank,
                owner,
                status[owner][1],
                status[owner][0],
                phys[-1],
                writes,
            )
            await self._expect_no_recurrence(label)
        assert sorted(owners) == list(range(CORE_COUNT)), (
            f"the four one-bank flips were reported by BEUs {owners}, expected four different BEUs"
        )
        self._chk(
            "CHK-DCACHE-SEC-BEU",
            f"one bit flipped in both codewords of every row of one D-cache data bank, in a "
            f"dirty line, one bank at a time: a BEU accrued event {EVT_DCACHE_CORRECTABLE} and "
            f"captured CAUSE {EVT_DCACHE_CORRECTABLE} on each of {CORE_COUNT} flips; no BEU "
            f"reported again in {_QUIET_CYCLES} cycles after a clear; PHYS_ADDR (not "
            f"specified, measured) {[hex(p) for p in phys]}",
        )
        self._chk(
            "CHK-DCACHE-SEC-PER-CORE",
            f"each of the {CORE_COUNT} one-bank flips left an event on one BEU and "
            f"ACCRUED_ENABLE 0, CAUSE 0 on the three others, and the four flips were reported "
            f"by four different BEUs (bank order, observed): {owners}",
        )

        await self._plant_ded("DCACHE_SEC")
        ded = self.ded_cycles - ded_before
        ded_seen = int(dut.tb_cluster_ded_seen.value)
        assert ded == 0 and ded_seen == 0, (
            f"cluster_ded asserted on a correctable D-cache data error ({ded} cycles, sticky "
            f"{ded_seen})"
        )
        self._chk(
            "CHK-DCACHE-SEC-NO-DED",
            "cluster_ded read 0 on every cycle and sticky cluster_ded stayed 0 from cold reset "
            "across the correctable D-cache data errors the four BEUs reported",
        )

        phys, ded = await self._flip_and_expect(
            POKE_DCACHE_TAG, TWO_BITS, EVT_DCACHE_UNCORRECTABLE, "TAG_DED"
        )
        assert ded > 0, (
            "cluster_ded never read 1 after the uncorrectable D-cache tag errors the BEUs reported"
        )
        # The tag flips must be gone before the data flips, or a leftover tag
        # error could supply the event the next phase waits for.
        await self._expect_no_recurrence("TAG_DED")
        self._chk(
            "CHK-DCACHE-TAG-DED",
            f"two bits flipped in both codewords of every D-cache tag row of the four cores: "
            f"each of {CORE_COUNT} BEUs accrued event {EVT_DCACHE_UNCORRECTABLE} and "
            f"captured CAUSE {EVT_DCACHE_UNCORRECTABLE}, and cluster_ded read 1 on {ded} cycles; "
            f"no BEU reported again in {_QUIET_CYCLES} cycles after a clear; PHYS_ADDR (not "
            f"specified, measured) {[hex(p) for p in phys]}",
        )

        phys, ded = await self._flip_and_expect(
            POKE_DCACHE_DATA, TWO_BITS, EVT_DCACHE_UNCORRECTABLE, "DATA_DED"
        )
        assert ded > 0, (
            "cluster_ded never read 1 after the uncorrectable D-cache data errors the BEUs reported"
        )
        self._chk(
            "CHK-DCACHE-DATA-DED",
            f"two bits flipped in both codewords of every D-cache data row of the four cores: "
            f"each of {CORE_COUNT} BEUs accrued event {EVT_DCACHE_UNCORRECTABLE} and "
            f"captured CAUSE {EVT_DCACHE_UNCORRECTABLE}, and cluster_ded read 1 on {ded} cycles; "
            f"PHYS_ADDR (not specified, measured) {[hex(p) for p in phys]}",
        )
        # Last: one bit in every tag codeword. A row the two-bit tag phase left
        # unread still holds that flip; this flip takes one of its two bits
        # back, so every row then holds a one-bit error. The data rows must be
        # quiet first, or a leftover data error could supply the event.
        await self._expect_no_recurrence("DATA_DED")
        tag_ded_before = self.ded_cycles
        tag_phys, _ = await self._flip_and_expect(
            POKE_DCACHE_TAG, ONE_BIT, EVT_DCACHE_CORRECTABLE, "TAG_SEC"
        )
        await self._expect_no_recurrence("TAG_SEC")
        tag_ded = self.ded_cycles - tag_ded_before
        assert tag_ded == 0, (
            f"cluster_ded read 1 on {tag_ded} cycles after one-bit D-cache tag flips, expected none"
        )
        self._chk(
            "CHK-DCACHE-TAG-SEC-BEU",
            f"one bit flipped in both codewords of every D-cache tag row of the four cores: "
            f"each of {CORE_COUNT} BEUs accrued event {EVT_DCACHE_CORRECTABLE} and captured "
            f"CAUSE {EVT_DCACHE_CORRECTABLE}, and cluster_ded read 1 on no cycle since the flip; "
            f"no BEU reported again in {_QUIET_CYCLES} cycles after a clear; PHYS_ADDR (not "
            f"specified, measured) {[hex(p) for p in tag_phys]}",
        )
        ecc_controls_must_have_failed()


class smc_ecc_dcache_clean_line_sec_beu_test_seq(_SmcL1CacheBeuSeq):
    """A correctable D-cache data error in a line the core only loads: one refill, no write,
    no BEU event, no cluster_ded."""

    def __init__(self, name: str = "smc_ecc_dcache_clean_line_sec_beu_test_seq") -> None:
        super().__init__(name)

    async def body(self) -> None:
        dut = cocotb.top
        clk = dut.clk_smc_i
        core = 0
        line_bank = bank_of(_LOOP_WORD_OFFSET + core * 0x40)
        store_loop = ecc_control("STORE_DCACHE_CLEAN_SEC")
        await self._boot_and_baseline(load_only=not store_loop)
        await self._arm("CLEAN_SEC")
        writes_before = int(dut.tb_cpu_scratch_write_count.value)
        reads_before = snapshot_scratch_bank_reads()[line_bank]
        ded_before = self.ded_cycles
        if not ecc_control("SKIP_DCACHE_CLEAN_SEC"):
            await self._poke_both_codewords(
                POKE_DCACHE_DATA, ONE_BIT, "DCACHE_CLEAN_SEC", bank=core
            )
        await ClockCycles(clk, _QUIET_CYCLES)
        reads_at_window_end = snapshot_scratch_bank_reads()[line_bank]
        refill_reads = reads_at_window_end - reads_before
        write_beats_since_flip = int(dut.tb_cpu_scratch_write_count.value) - writes_before
        await ClockCycles(clk, _QUIET_CYCLES)
        reads_after_refill = snapshot_scratch_bank_reads()[line_bank] - reads_at_window_end
        status = [await self._live_status(n, "CLEAN_SEC") for n in range(CORE_COUNT)]
        phys = [await self._phys(n, "CLEAN_SEC") for n in range(CORE_COUNT)]
        ded = self.ded_cycles - ded_before
        ded_seen = int(dut.tb_cluster_ded_seen.value)
        cocotb.log.info(
            "core %d, clean line: one bit flipped in both codewords of every row of D-cache data "
            "bank %d; %d reads of scratch bank %d (the line's) and %d scratchpad write beats in "
            "%d cycles since the flip, %d reads of that bank in the next %d cycles; (CAUSE, "
            "ACCRUED_ENABLE) per BEU %s, PHYS_ADDR per BEU %s; cluster_ded read 1 on %d cycles "
            "since the flip, sticky %d",
            core,
            core,
            refill_reads,
            line_bank,
            write_beats_since_flip,
            _QUIET_CYCLES,
            reads_after_refill,
            _QUIET_CYCLES,
            status,
            [hex(p) for p in phys],
            ded,
            ded_seen,
        )
        reporting_beus = [
            f"BEU{n} ACCRUED_ENABLE 0x{accrued:x} CAUSE {cause} PHYS_ADDR 0x{phys[n]:x}"
            for n, (cause, accrued) in enumerate(status)
            if accrued or cause or phys[n] != PHYS_SENTINEL
        ]
        assert not reporting_beus and ded == 0 and ded_seen == 0, (
            f"CHK-DCACHE-CLEAN-LINE-SEC-NO-EVENT FAIL: {reporting_beus}; cluster_ded read 1 on "
            f"{ded} cycles since the flip, sticky {ded_seen}; expected every BEU at "
            f"ACCRUED_ENABLE 0, CAUSE 0, PHYS_ADDR 0x{PHYS_SENTINEL:x} and no cluster_ded after "
            "a correctable error in a clean D-cache line"
        )
        self._chk(
            "CHK-DCACHE-CLEAN-LINE-SEC-NO-EVENT",
            f"one bit flipped in a clean D-cache line of core {core}: each of {CORE_COUNT} BEUs "
            f"read ACCRUED_ENABLE 0 and CAUSE 0 from a later loop pass and kept the PHYS_ADDR "
            f"sentinel 0x{PHYS_SENTINEL:x}, and cluster_ded read 1 on no cycle since the flip",
        )
        assert (
            write_beats_since_flip == 0
            and refill_reads == CLEAN_LINE_REFILL_READS
            and reads_after_refill == 0
        ), (
            f"CHK-DCACHE-CLEAN-LINE-REFILL FAIL: {write_beats_since_flip} scratchpad write beats "
            f"and {refill_reads} reads of scratch bank {line_bank} in {_QUIET_CYCLES} cycles "
            f"since the flip, then {reads_after_refill} reads in the next {_QUIET_CYCLES}; "
            f"expected no write (the line is clean), one line refill of "
            f"{CLEAN_LINE_REFILL_READS} reads, then none"
        )
        self._chk(
            "CHK-DCACHE-CLEAN-LINE-REFILL",
            f"no scratchpad write and {refill_reads} reads of scratch bank {line_bank} (one "
            f"line) in {_QUIET_CYCLES} cycles after the flip, then no read of that bank in the "
            f"next {_QUIET_CYCLES}: the core refetched the clean line once",
        )
        ecc_controls_must_have_failed()
