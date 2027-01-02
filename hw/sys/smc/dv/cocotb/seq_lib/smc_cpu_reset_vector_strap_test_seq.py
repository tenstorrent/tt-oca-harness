# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
# DV-TESTCASE-CONTRACT: SMC_CPU_RVS ANCHOR: smc_cpu_reset_vector_strap_test
# DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smc/dv/docs/SMC_VPLAN.adoc section 630 `smc_cpu_reset_vector_strap_test` ENV: cocotb
"""Boot address straps and the RESET_VECTOR write lock.

Valid selects the strapped vector or 0xC0040000 for every core; RESET_VECTOR_LOCK freezes every
RESET_VECTOR until a primary reset clears it.

Sources: hw/sys/smc/doc/cpu.adoc (Reset and Boot), hw/sys/smc/regs/blocks/cpu_ctrl/cpu_ctrl.rdl
(RESET_VECTOR, RESET_VECTOR_LOCK, DUMMY_ROM_*), doc/integrator/src/smu-smc.adoc (boot address
straps).

The strapped vector S is the DUMMY_ROM_0 park loop, so the cores run without a firmware image.
The default D is the generated RESET_VECTOR reset value. Every leg runs to the end and records
its compare; the sequence fails at the end, listing every mismatch, so one run reports them all.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from env.smc_reset_item import SmcResetItem, SmcResetOp

from .smc_addr_map import cpu_ctrl_u32, smc_addr, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_reset_seq_base import SmcResetSeqBase

CORES = 4
HISTORY = 8
VECTOR_BITS = 56
VECTOR_MASK = (1 << VECTOR_BITS) - 1
PC_MASK = 0xFFFF_FFFF
STRAP_VECTOR = smc_addr("SMC_TOP_SMC_CPU_CTRL_DUMMY_ROM_0_BASE_ADDR")
DEFAULT_VECTOR = cpu_ctrl_u32("CPU_CTRL__RESET_VECTOR__VECTOR_reset")
LOCK_ADDR = smc_addr("SMC_TOP_SMC_CPU_CTRL_RESET_VECTOR_LOCK_BASE_ADDR")
LOCK_BIT = cpu_ctrl_u32("CPU_CTRL__RESET_VECTOR_LOCK__RESET_VECTOR_LOCK_bm")
LOCK_RESET = cpu_ctrl_u32("CPU_CTRL__RESET_VECTOR_LOCK__RESET_VECTOR_LOCK_reset")
# The park loop: auipc, addi, csrw mtvec, li, csrc mie, wfi, j wfi. With mie cleared, wfi never
# returns, so a core stops on the wfi, or on the csrc if wfi does not reach writeback.
PARK_STOPS = (STRAP_VECTOR + 0x10, STRAP_VECTOR + 0x14)
WRITTEN_VECTOR = STRAP_VECTOR + 8
HALF_WRITE_UPPER = 0x0000_0001
# S with every bit inverted, so that S and this vector together drive each strap bit to 0 and to 1.
COMPLEMENT_VECTOR = ~STRAP_VECTOR & VECTOR_MASK

# Strap changes land this many clk_smc_i rises before the cool-reset pin releases.
STRAP_SETUP_RISES = 16
COOL_ASSERT_BOUND_REF = 400
COOL_RELEASE_BOUND_REF = 4000
WARM_ASSERT_BOUND = 300
WARM_RELEASE_BOUND = 20_000
WARM_HOLD_RISES = 64
PARK_POLLS = 200


CHECKS = (
    "CHK-CPU-RVS-VALID0-DEFAULT",
    "CHK-CPU-RVS-VALID1-READ",
    "CHK-CPU-RVS-VALID1-FETCH",
    "CHK-CPU-RVS-HALF-MERGE",
    "CHK-CPU-RVS-WARM-WRITTEN",
    "CHK-CPU-RVS-WARM-UNWRITTEN",
    "CHK-CPU-RVS-PRIMARY-RESTORE",
    "CHK-CPU-RVS-RESELECT",
    "CHK-CPU-RVS-LOCK-STRAP",
    "CHK-CPU-RVS-LOCK-WRITE0",
    "CHK-CPU-RVS-LOCK-WRITTEN",
    "CHK-CPU-RVS-LOCK-WARM",
    "CHK-CPU-RVS-LOCK-PRIMARY-CLEAR",
    "CHK-CPU-RVS-COMPLEMENT-UNUSED",
    "CHK-CPU-RVS-COMPLEMENT-SELECT",
    "CHK-CPU-RVS-COMPLEMENT-RETURN",
)


def _rv_addr(core: int) -> int:
    return smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_RESET_VECTOR_BASE_ADDR", core)


def _wb_pc_addr(core: int, entry: int) -> int:
    return smc_indexed_addr(f"SMC_TOP_SMC_CPU_CTRL_WB_PC_CORE{core}_BASE_ADDR", entry)


def _boot_path(start: int, stop: int) -> list[int]:
    return list(range(start, stop + 4, 4))


def _shift_in(history: list[int], path: list[int]) -> list[int]:
    """The WB_PC history after `path` retires: newest first, a repeat of the newest not added."""
    out = list(history)
    for pc in path:
        if out[0] != pc:
            out = [pc, *out[:-1]]
    return out


def _hex(values) -> str:
    return "[" + " ".join(f"0x{v:x}" for v in values) + "]"


class smc_cpu_reset_vector_strap_test_seq(SmcResetSeqBase, SmcCsrSeq):
    """Walk strap legs (a)-(f), lock legs (g)-(j) and complement legs (k)-(m) of the contract."""

    ASSERT_BOUND_REF_CYCLES = COOL_ASSERT_BOUND_REF
    RELEASE_BOUND_REF_CYCLES = COOL_RELEASE_BOUND_REF

    def __init__(self, name: str = "smc_cpu_reset_vector_strap_test_seq") -> None:
        super().__init__(name)
        self.dispatch_reset = None
        self.mismatches: list[str] = []

    async def _dispatch_reset_item(self, item: SmcResetItem) -> None:
        await self.dispatch_reset(item)

    def _check(self, chk_id: str, ok: bool, detail: str) -> None:
        if ok:
            cocotb.log.info("%s: %s", chk_id, detail)
        else:
            cocotb.log.error("MISMATCH %s: %s", chk_id, detail)
            self.mismatches.append(f"{chk_id}: {detail}")

    @staticmethod
    def _level(name: str) -> int:
        value = getattr(cocotb.top, name).value
        assert value.is_resolvable, f"{name} is not resolvable: {value}"
        return int(value)

    async def _await_level(self, name: str, want: int, bound: int, clock: str) -> None:
        for _ in range(bound):
            if self._level(name) == want:
                return
            await RisingEdge(getattr(cocotb.top, clock))
        raise AssertionError(f"{name} did not reach {want} within {bound} {clock} rises")

    def _core_vectors(self) -> list[int]:
        value = cocotb.top.tb_cpu_core_reset_vector.value
        assert value.is_resolvable, f"core_reset_vector_o is not resolvable: {value}"
        packed = int(value)
        return [(packed >> (VECTOR_BITS * core)) & VECTOR_MASK for core in range(CORES)]

    def _drive_straps(self, valid: int, vector: int) -> None:
        cocotb.top.tb_core_reset_vector_strap_valid.value = valid
        cocotb.top.tb_core_reset_vector_strap.value = vector

    async def _read_vectors(self, label: str) -> list[int]:
        return [
            await self.csr_read(f"{label}_RESET_VECTOR{core}", _rv_addr(core), length=8)
            for core in range(CORES)
        ]

    async def _read_history(self, core: int, label: str) -> list[int]:
        return [
            await self.csr_read(
                f"{label}_WB_PC_CORE{core}_{entry}", _wb_pc_addr(core, entry), length=8
            )
            & PC_MASK
            for entry in range(HISTORY)
        ]

    async def _await_parked(self, core: int, label: str) -> list[int] | None:
        """The core's WB_PC history once it stops in the park loop; None if it never does."""
        previous = None
        for _ in range(PARK_POLLS):
            history = await self._read_history(core, label)
            if history[0] in PARK_STOPS and history == previous:
                return history
            previous = history
        cocotb.log.error(
            "%s: core %d never stopped in the park loop; last WB_PC history %s",
            label,
            core,
            _hex(previous),
        )
        return None

    async def _read_lock(self, label: str) -> int:
        return await self.csr_read(f"{label}_RESET_VECTOR_LOCK", LOCK_ADDR, length=8) & LOCK_BIT

    async def _write_locked(self, label: str) -> None:
        """A full write to RESET_VECTOR[1] and an upper-half write to RESET_VECTOR[2]."""
        await self.csr_write(f"{label}_RESET_VECTOR1", _rv_addr(1), WRITTEN_VECTOR, length=8)
        await self.csr_write(
            f"{label}_RESET_VECTOR2_HI", _rv_addr(2) + 4, HALF_WRITE_UPPER, length=4
        )

    async def _warm_reset(self) -> list[int]:
        """Hold the SEP watchdog warm reset; return core_reset_vector_o while it is asserted."""
        cocotb.top.tb_sep_wdt_reset_n.value = 0
        await self._await_level("tb_rst_warm_smc_clk_n", 0, WARM_ASSERT_BOUND, "clk_smc_i")
        await ClockCycles(cocotb.top.clk_smc_i, WARM_HOLD_RISES)
        warm_outs = self._core_vectors()
        cocotb.top.tb_sep_wdt_reset_n.value = 1
        await self._await_level("tb_rst_warm_smc_clk_n", 1, WARM_RELEASE_BOUND, "clk_smc_i")
        return warm_outs

    async def _cool_reset(self, label: str, straps: tuple[int, int] | None = None) -> None:
        """Pulse the cool-reset pin; drive new straps while primary reset is held."""
        await self._send(SmcResetOp.COOL_RST_LO, item_name=f"{label}_cool_lo")
        await self._await_level("rst_primary_smc_clk_no", 0, COOL_ASSERT_BOUND_REF, "clk_ref_i")
        if straps is not None:
            self._drive_straps(*straps)
        await ClockCycles(cocotb.top.clk_smc_i, STRAP_SETUP_RISES)
        assert self._level("rst_primary_smc_clk_no") == 0, f"{label}: primary reset left early"
        await self._send(SmcResetOp.COOL_RST_HI, item_name=f"{label}_cool_hi")
        await self._await_level("rst_primary_smc_clk_no", 1, COOL_RELEASE_BOUND_REF, "clk_ref_i")
        await self.wait_fuse_sense_done()

    async def body(self) -> None:
        s, d = STRAP_VECTOR, DEFAULT_VECTOR
        assert s != d, "the strapped vector must differ from the default"
        assert int(cocotb.top.tb_core_reset_vector_strap_valid.value) == 0
        assert int(cocotb.top.tb_core_reset_vector_strap.value) == s
        await self.wait_fuse_sense_done()

        # (a) Cold reset with valid=0 and a non-default vector.
        reads = await self._read_vectors("A")
        outs = self._core_vectors()
        self._check(
            "CHK-CPU-RVS-VALID0-DEFAULT",
            reads == [d] * CORES and outs == [d] * CORES,
            f"valid=0 vector=0x{s:x}: RESET_VECTOR {_hex(reads)}, core_reset_vector_o "
            f"{_hex(outs)}, expected 0x{d:x} on every core",
        )

        # (b) Cool reset with valid=1.
        await self._cool_reset("B", (1, s))
        reads = await self._read_vectors("B")
        self._check(
            "CHK-CPU-RVS-VALID1-READ",
            reads == [s] * CORES,
            f"valid=1 vector=0x{s:x}: RESET_VECTOR {_hex(reads)}, expected 0x{s:x} on every core",
        )
        parked = [await self._await_parked(core, "B") for core in range(CORES)]
        self._check(
            "CHK-CPU-RVS-VALID1-FETCH",
            all(
                h is not None and h == _shift_in([0] * HISTORY, _boot_path(s, h[0])) for h in parked
            ),
            "WB_PC histories after the cool reset "
            + " ".join(f"core{core}={_hex(h or [])}" for core, h in enumerate(parked))
            + f"; expected each to be the park loop retired from 0x{s:x}",
        )

        # (c) A write to the upper half of RESET_VECTOR[2] keeps the lower half.
        rv2 = _rv_addr(2)
        await self.csr_write("C_RESET_VECTOR2_HI", rv2 + 4, HALF_WRITE_UPPER, length=4)
        merged = await self.csr_read("C_RESET_VECTOR2", rv2, length=8)
        out2 = self._core_vectors()[2]
        want = (HALF_WRITE_UPPER << 32) | (s & PC_MASK)
        self._check(
            "CHK-CPU-RVS-HALF-MERGE",
            merged == want and out2 == want,
            f"upper-half write 0x{HALF_WRITE_UPPER:x}: RESET_VECTOR[2] 0x{merged:x}, "
            f"core_reset_vector_o[2] 0x{out2:x}, expected 0x{want:x}",
        )
        await self.csr_write("C_RESET_VECTOR2_RESTORE", rv2, s, length=8)

        # (d) A written vector survives a warm reset; an unwritten core keeps the strap.
        await self.csr_write("D_RESET_VECTOR0", _rv_addr(0), WRITTEN_VECTOR, length=8)
        before = {core: await self._read_history(core, "D_PRE") for core in (0, 1)}
        warm_outs = await self._warm_reset()
        reads = await self._read_vectors("D")
        after = {core: await self._await_parked(core, "D") for core in (0, 1)}

        def _warm_fetch(core: int, start: int) -> bool:
            if after[core] is None:
                return False
            return after[core] == _shift_in(before[core], _boot_path(start, after[core][0]))

        self._check(
            "CHK-CPU-RVS-WARM-WRITTEN",
            reads[0] == WRITTEN_VECTOR and _warm_fetch(0, WRITTEN_VECTOR),
            f"core 0 written 0x{WRITTEN_VECTOR:x}: after the warm reset RESET_VECTOR[0] "
            f"0x{reads[0]:x}, WB_PC {_hex(before[0])} -> {_hex(after[0] or [])}, expected the "
            f"written vector read back and the loop retired from it",
        )
        self._check(
            "CHK-CPU-RVS-WARM-UNWRITTEN",
            reads[1] == s and _warm_fetch(1, s) and warm_outs == [s] * CORES,
            f"core 1 unwritten: during the warm reset core_reset_vector_o {_hex(warm_outs)}; "
            f"after it RESET_VECTOR[1] 0x{reads[1]:x}, WB_PC {_hex(before[1])} -> "
            f"{_hex(after[1] or [])}; expected 0x{s:x} on every output during the warm reset, "
            "read back on core 1 and the loop retired from it",
        )

        # (e) A cool reset with the straps unchanged returns every register to the strap.
        await self._cool_reset("E")
        restored = await self._read_vectors("E")
        outs = self._core_vectors()
        self._check(
            "CHK-CPU-RVS-PRIMARY-RESTORE",
            restored == [s] * CORES and outs == [s] * CORES,
            f"after the cool reset RESET_VECTOR {_hex(restored)}, core_reset_vector_o "
            f"{_hex(outs)}, expected 0x{s:x} on every core",
        )

        # (f) valid=0 under a held cool reset reselects the default.
        await self._cool_reset("F", (0, s))
        reads = await self._read_vectors("F")
        outs = self._core_vectors()
        self._check(
            "CHK-CPU-RVS-RESELECT",
            restored == [s] * CORES and reads == [d] * CORES and outs == [d] * CORES,
            f"valid 1->0 under the cool reset, vector held at 0x{s:x}: RESET_VECTOR "
            f"{_hex(restored)} -> {_hex(reads)}, core_reset_vector_o {_hex(outs)}, expected "
            f"0x{s:x} on every core before and 0x{d:x} after",
        )

        # (g) The lock set before any write freezes the strap-selected value; writing 0 keeps it.
        await self._cool_reset("G", (1, s))
        lock_clear = await self._read_lock("G_PRE")
        await self.csr_write("G_LOCK", LOCK_ADDR, LOCK_BIT, length=8)
        lock = await self._read_lock("G")
        await self._write_locked("G")
        reads = await self._read_vectors("G")
        outs = self._core_vectors()
        self._check(
            "CHK-CPU-RVS-LOCK-STRAP",
            lock_clear == LOCK_RESET
            and lock == LOCK_BIT
            and reads == [s] * CORES
            and outs == [s] * CORES,
            f"lock 0x{lock_clear:x} -> 0x{lock:x} before any RESET_VECTOR write, then a full write "
            f"of 0x{WRITTEN_VECTOR:x} to [1] and 0x{HALF_WRITE_UPPER:x} to the upper half of [2]: "
            f"RESET_VECTOR {_hex(reads)}, core_reset_vector_o {_hex(outs)}, expected lock "
            f"0x{LOCK_RESET:x} -> 0x{LOCK_BIT:x} and 0x{s:x} on every core",
        )
        await self.csr_write("G_LOCK_ZERO", LOCK_ADDR, 0, length=8)
        lock = await self._read_lock("G_ZERO")
        await self.csr_write("G_RESET_VECTOR3", _rv_addr(3), WRITTEN_VECTOR, length=8)
        rv3 = await self.csr_read("G_RESET_VECTOR3", _rv_addr(3), length=8)
        self._check(
            "CHK-CPU-RVS-LOCK-WRITE0",
            lock == LOCK_BIT and rv3 == s,
            f"write 0 to the lock: lock 0x{lock:x}, then RESET_VECTOR[3] written 0x{WRITTEN_VECTOR:x} "
            f"reads 0x{rv3:x}, expected lock 0x{LOCK_BIT:x} and 0x{s:x}",
        )

        # (h) The lock set after a write freezes the written value.
        await self._cool_reset("H")
        await self.csr_write("H_RESET_VECTOR0", _rv_addr(0), WRITTEN_VECTOR, length=8)
        await self.csr_write("H_LOCK", LOCK_ADDR, LOCK_BIT, length=8)
        await self.csr_write("H_RESET_VECTOR0_FULL", _rv_addr(0), s, length=8)
        await self.csr_write("H_RESET_VECTOR0_HI", _rv_addr(0) + 4, HALF_WRITE_UPPER, length=4)
        await self._write_locked("H")
        reads = await self._read_vectors("H")
        outs = self._core_vectors()
        frozen = [WRITTEN_VECTOR] + [s] * (CORES - 1)
        self._check(
            "CHK-CPU-RVS-LOCK-WRITTEN",
            reads == frozen and outs == frozen,
            f"RESET_VECTOR[0] written 0x{WRITTEN_VECTOR:x}, lock set, then full and upper-half "
            f"writes to [0], [1] and [2]: RESET_VECTOR {_hex(reads)}, core_reset_vector_o "
            f"{_hex(outs)}, expected {_hex(frozen)}",
        )

        # (i) A warm reset keeps the lock and the locked value; core 0 boots from it.
        before = await self._await_parked(0, "I_PRE")
        warm_outs = await self._warm_reset()
        lock = await self._read_lock("I")
        await self.csr_write("I_RESET_VECTOR0", _rv_addr(0), s, length=8)
        reads = await self._read_vectors("I")
        after = await self._await_parked(0, "I")
        fetched = (
            before is not None
            and after is not None
            and after == _shift_in(before, _boot_path(WRITTEN_VECTOR, after[0]))
        )
        self._check(
            "CHK-CPU-RVS-LOCK-WARM",
            lock == LOCK_BIT and reads == frozen and fetched and warm_outs == [s] * CORES,
            f"during the warm reset core_reset_vector_o {_hex(warm_outs)}; after it lock "
            f"0x{lock:x}, RESET_VECTOR after a write of 0x{s:x} to [0] {_hex(reads)}, core 0 WB_PC "
            f"{_hex(before or [])} -> {_hex(after or [])}; expected 0x{s:x} on every output during the "
            f"warm reset, lock 0x{LOCK_BIT:x}, {_hex(frozen)} and the loop retired from "
            f"0x{WRITTEN_VECTOR:x}",
        )

        # (j) A cool reset clears the lock and returns every register to the strap.
        await self._cool_reset("J")
        lock = await self._read_lock("J")
        restored = await self._read_vectors("J")
        outs = self._core_vectors()
        await self.csr_write("J_RESET_VECTOR0", _rv_addr(0), WRITTEN_VECTOR, length=8)
        rv0 = await self.csr_read("J_RESET_VECTOR0", _rv_addr(0), length=8)
        await self.csr_write("J_RESET_VECTOR0_RESTORE", _rv_addr(0), s, length=8)
        self._check(
            "CHK-CPU-RVS-LOCK-PRIMARY-CLEAR",
            lock == LOCK_RESET
            and restored == [s] * CORES
            and outs == [s] * CORES
            and rv0 == WRITTEN_VECTOR,
            f"after the cool reset lock 0x{lock:x}, RESET_VECTOR {_hex(restored)}, "
            f"core_reset_vector_o {_hex(outs)}, then RESET_VECTOR[0] written "
            f"0x{WRITTEN_VECTOR:x} reads 0x{rv0:x}; expected lock 0x{LOCK_RESET:x}, 0x{s:x} on "
            f"every core and the write landing",
        )

        # (k) valid=0 with the complement of S: the vector is unused and D is selected.
        c = COMPLEMENT_VECTOR
        await self._cool_reset("K", (0, c))
        reads = await self._read_vectors("K")
        outs = self._core_vectors()
        self._check(
            "CHK-CPU-RVS-COMPLEMENT-UNUSED",
            reads == [d] * CORES and outs == [d] * CORES,
            f"valid=0 vector=0x{c:x}: RESET_VECTOR {_hex(reads)}, core_reset_vector_o "
            f"{_hex(outs)}, expected 0x{d:x} on every core",
        )

        # (l) valid=1 with the complement of S. It is no memory address, so no fetch is graded.
        # RESET_VECTOR reads the strapped address and core_reset_vector_o supplies it; a core ignores
        # bit 0 only when it starts (cpu.adoc, Reset and Boot), so all 56 bits are compared.
        await self._cool_reset("L", (1, c))
        reads = await self._read_vectors("L")
        outs = self._core_vectors()
        self._check(
            "CHK-CPU-RVS-COMPLEMENT-SELECT",
            reads == [c] * CORES and outs == [c] * CORES,
            f"valid=1 vector=0x{c:x}: RESET_VECTOR {_hex(reads)}, core_reset_vector_o "
            f"{_hex(outs)}, expected 0x{c:x} on every core",
        )

        # (m) valid=1 back to S: every bit returns.
        await self._cool_reset("M", (1, s))
        reads = await self._read_vectors("M")
        outs = self._core_vectors()
        self._check(
            "CHK-CPU-RVS-COMPLEMENT-RETURN",
            reads == [s] * CORES and outs == [s] * CORES,
            f"valid=1 vector 0x{c:x} -> 0x{s:x}: RESET_VECTOR {_hex(reads)}, "
            f"core_reset_vector_o {_hex(outs)}, expected 0x{s:x} on every core",
        )

        self.assert_all_reachable(self.accesses, "CPU_CTRL")
        assert not self.mismatches, (
            f"{len(self.mismatches)} strap check(s) failed:\n  " + "\n  ".join(self.mismatches)
        )
