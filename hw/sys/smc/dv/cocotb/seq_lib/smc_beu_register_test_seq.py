# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smc_beu_register_test: BEU register map behaviour over the Debug Module system bus.

Sources: hw/sys/smc/regs/blocks/bus_error_unit/bus_error_unit.rdl, hw/sys/smc/doc/interrupts.adoc,
doc/programmer/src/smc-programming.adoc, hw/sys/smc/doc/memmap.adoc (the bus-error units lie
above the fixed 16 MiB local window), hw/sys/smc/doc/cpu.adoc (Debug Module system bus access).

The bus-error units are not reachable from the inbound AXI ports, so the registers are read and
written from inside the cluster, through the Debug Module's system bus access.
"""

from __future__ import annotations

import cocotb
from cocotb.utils import get_sim_time

from .smc_addr_map import REGION_SIZE_RESET, smc_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_dm_sba_utils import OPEN_WAITS, SBBUSY_BOUND, SmcDmSba

FUSE_SENSE_MAX_CYCLES = 200_000
REGION_SIZE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
BEU_COUNT = 4
BEU_REGS = ("CAUSE", "PHYS_ADDR", "ENABLE", "PLIC_ENABLE", "ACCRUED_ENABLE", "LOCAL_ENABLE")
ENABLE_RESET = 0xE6
DEFINED_BITS = (1, 2, 5, 6, 7)
DEFINED_MASK = sum(1 << b for b in DEFINED_BITS)
ENABLE_REGS = ("ENABLE", "PLIC_ENABLE", "LOCAL_ENABLE")
ALL_ONES_64 = 0xFFFF_FFFF_FFFF_FFFF
CAUSE_VALUES = (0, 1, 2, 3, 5, 6, 7)
CAUSE_UNDEFINED = 4
PHYS_BITS = 56
PHYS_DISTINCT = 0x0012_3456_789A_BC00
PHYS_ALL_ONES = 0x00FF_FFFF_FFFF_FFFF
STEP_ORDER = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S7R")
FENCE_TERMS = {
    "S1": "BRINGUP_DONE",
    "S2": "SYSTEM_BUS_PATH_OPEN",
    "S3": "RESETS_COMPARED",
    "S4": "ENABLE_BITS_COMPARED",
    "S5": "ACCRUED_COMPARED",
    "S6": "CAUSE_COMPARED",
    "S7": "PHYS_ADDR_COMPARED",
    "S7R": "REGISTERS_RESTORED",
}
CHK_ORDER = (
    ("CHK-BEUREG-RESET", "S3"),
    ("CHK-BEUREG-BITS", "S4"),
    ("CHK-BEUREG-ACCRUED", "S5"),
    ("CHK-BEUREG-CAUSE", "S6"),
    ("CHK-BEUREG-PHYS", "S7"),
    ("CHK-TIMEOUT-PATHS", "S7R"),
)


# Every BEU access is a Debug Module system bus access over JTAG (about 2.7 s of simulator wall
# time each). BEU 0 is written with the other three instances compared after every write. BEUs 1
# to 3 are compared with the others only at the writes that expose every bit: after the first two
# single-bit writes of ENABLE (the others hold 0xE6, and each defined bit is 0 in one of the two
# writes), after the all-ones write of PLIC_ENABLE and LOCAL_ENABLE (the others hold 0), and in a
# PHYS_ADDR sweep after the complement of the distinct value and after the distinct value (see
# _phys_sweep).
FULL_CROSS_CHECK_BEU = 0
# ENABLE single-bit writes of BEUs 1 to 3 after which the other instances are compared.
ENABLE_CROSS_BITS = DEFINED_BITS[:2]
# The 56 walking ones of PHYS_ADDR run on BEU 0 here; smc_beu_register_phys_walk_test runs them on
# BEUs 1 to 3. Here BEUs 1 to 3 take all ones and their distinct value back.
PHYS_WALK_BEUS = (FULL_CROSS_CHECK_BEU,)
PHYS_PATTERNS = tuple(1 << b for b in range(PHYS_BITS)) + (PHYS_ALL_ONES,)
# Accesses of one PHYS_ADDR sweep: a write and a read per pattern, then the complement of the
# distinct value and the distinct value, each written, read and followed by the other three
# instances read.
PHYS_SWEEP_ACCESSES = 2 * len(PHYS_PATTERNS) + 2 * (2 + 3)
# System bus accesses the sequence issues: S3 24, S4 3 * (29 + 3 * 17) + 3 * 2 * 3 = 258, S5 6,
# S6 72, S7 8 + (124 + 57 * 3) + 3 * 12 = 339, S7R 8.
SBA_ACCESS_FLOOR = 24 + 258 + 6 + 72 + 339 + 8


def _beu_addr(n: int, reg: str) -> int:
    return smc_addr(f"SMC_TOP_SMC_CLUSTER_CORE{n}_BEU_{reg}_BASE_ADDR")


class smc_beu_register_test_seq(SmcCsrSeq):
    """Drive the four BEU register blocks over the system bus and compare by readback."""

    def __init__(self, name: str = "smc_beu_register_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: set[str] = set()
        self._stamps: list[tuple[str, int]] = []
        self._chk_order: list[tuple[str, int]] = []
        self._waits: list[tuple[str, str, str]] = []
        self._last_access = "none"
        self._sba: SmcDmSba | None = None

    def _stamp(self, step: str) -> None:
        self._stamps.append((step, int(get_sim_time("ps"))))

    def _chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self._chk_order.append((chk_id, len(self._stamps)))
        self.chk_seen.add(chk_id)

    async def _read(self, name: str, addr: int, length: int = 8) -> int:
        assert self._sba is not None, "system bus path not open"
        value = await self._sba.read(name, addr, length)
        self._last_access = self._sba.last
        return value

    async def _write(self, name: str, addr: int, data: int, length: int = 8) -> None:
        assert self._sba is not None, "system bus path not open"
        await self._sba.write(name, addr, data, length)
        self._last_access = self._sba.last

    async def _read_expect(self, name: str, addr: int, expected: int, mask: int = ALL_ONES_64):
        got = await self._read(name, addr)
        assert got & mask == expected & mask, (
            f"{name}@0x{addr:08x} read 0x{got:x} expected 0x{expected:x} (mask 0x{mask:x})"
        )
        return got

    async def _others_unchanged(self, reg: str, n: int, expected: list[int]) -> None:
        """Read ``reg`` of every BEU but ``n`` and compare with its last written value."""
        for other in range(BEU_COUNT):
            if other != n:
                await self._read_expect(
                    f"BEU{other}_{reg}_UNCHANGED_BY_{n}", _beu_addr(other, reg), expected[other]
                )

    async def _phys_sweep(
        self, n: int, patterns: tuple[int, ...], distinct: list[int], expected: list[int]
    ) -> None:
        """Write and read back each pattern in PHYS_ADDR of BEU ``n``, then the complement of its
        distinct value, then its distinct value.

        After every write to BEU ``FULL_CROSS_CHECK_BEU`` the other instances are compared. For
        every BEU they are also compared after the complement and after the distinct value. A
        bit of BEU ``n``'s write that also lands in another instance shows up at one of those
        two points: where the two distinct values hold the same bit, the complement differs
        from the other instance's bit; where they differ, the distinct value does.
        """
        addr = _beu_addr(n, "PHYS_ADDR")
        for pattern in patterns:
            await self._write(f"BEU{n}_PHYS_0x{pattern:x}", addr, pattern)
            await self._read_expect(f"BEU{n}_PHYS_0x{pattern:x}_RB", addr, pattern)
            expected[n] = pattern
            if n == FULL_CROSS_CHECK_BEU:
                await self._others_unchanged("PHYS_ADDR", n, expected)
        complement = PHYS_ALL_ONES ^ distinct[n]
        await self._write(f"BEU{n}_PHYS_COMPLEMENT", addr, complement)
        await self._read_expect(f"BEU{n}_PHYS_COMPLEMENT_RB", addr, complement)
        expected[n] = complement
        await self._others_unchanged("PHYS_ADDR", n, expected)
        await self._write(f"BEU{n}_PHYS_DISTINCT_AGAIN", addr, distinct[n])
        await self._read_expect(f"BEU{n}_PHYS_DISTINCT_AGAIN_RB", addr, distinct[n])
        expected[n] = distinct[n]
        await self._others_unchanged("PHYS_ADDR", n, expected)

    async def body(self) -> None:
        dut = cocotb.top
        axi_bound = self.cfg.axi_timeout_ns

        # S1
        await self.wait_fuse_sense_done(FUSE_SENSE_MAX_CYCLES)
        sense = int(dut.tb_fuse_sense_done.value)
        assert sense == 1, "tb_fuse_sense_done low after the wait returned"
        self._waits.append(
            (
                "fuse_sense_done",
                f"{FUSE_SENSE_MAX_CYCLES}cyc(enforced-by=seq_lib/smc_base_test_seq.py)",
                f"tb_fuse_sense_done={sense}",
            )
        )
        self._stamp("S1")

        # S2
        await self.csr_read("REGION_SIZE_FIXED", REGION_SIZE, expected=REGION_SIZE_RESET)
        self._sba = SmcDmSba(self, "smc_beu_register_sba")
        await self._sba.open()
        self._stamp("S2")

        # S3
        phys_saved = []
        for n in range(BEU_COUNT):
            await self._read_expect(f"BEU{n}_ENABLE_RESET", _beu_addr(n, "ENABLE"), ENABLE_RESET)
            for reg in ("PLIC_ENABLE", "LOCAL_ENABLE", "ACCRUED_ENABLE", "CAUSE"):
                await self._read_expect(f"BEU{n}_{reg}_RESET", _beu_addr(n, reg), 0)
            phys_saved.append(await self._read(f"BEU{n}_PHYS_ADDR_SAVE", _beu_addr(n, "PHYS_ADDR")))
        self._stamp("S3")
        self._chk(
            "CHK-BEUREG-RESET",
            f"BEU 0..{BEU_COUNT - 1} ENABLE read 0x{ENABLE_RESET:016x}; PLIC_ENABLE, LOCAL_ENABLE, "
            "ACCRUED_ENABLE and CAUSE read 0 (the 0x0 reads are reset-equal under 2-state "
            "Verilator); PHYS_ADDR has no reset value (not specified, measured) read "
            f"{[hex(p) for p in phys_saved]}",
        )

        # S4
        cur = {reg: [ENABLE_RESET if reg == "ENABLE" else 0] * BEU_COUNT for reg in ENABLE_REGS}
        reserved_seen: dict[str, set[int]] = {reg: set() for reg in ENABLE_REGS}
        bit_cells = 0
        for reg in ENABLE_REGS:
            for n in range(BEU_COUNT):
                addr = _beu_addr(n, reg)
                for bit in DEFINED_BITS:
                    await self._write(f"BEU{n}_{reg}_BIT{bit}", addr, 1 << bit)
                    got = await self._read_expect(
                        f"BEU{n}_{reg}_BIT{bit}_RB", addr, 1 << bit, DEFINED_MASK
                    )
                    reserved_seen[reg].add(got & ~DEFINED_MASK)
                    cur[reg][n] = got
                    if n == FULL_CROSS_CHECK_BEU or (reg == "ENABLE" and bit in ENABLE_CROSS_BITS):
                        await self._others_unchanged(reg, n, cur[reg])
                    bit_cells += 1
                await self._write(f"BEU{n}_{reg}_ONES", addr, ALL_ONES_64)
                got = await self._read(f"BEU{n}_{reg}_ONES_RB", addr)
                reserved_seen[reg].add(got & ~DEFINED_MASK)
                assert got & DEFINED_MASK == DEFINED_MASK, (
                    f"BEU{n} {reg} defined bits after all-ones write: 0x{got:x}"
                )
                cur[reg][n] = got
                # PLIC_ENABLE and LOCAL_ENABLE of the others hold 0, so a defined bit of the
                # ones that also landed on another instance fails here. ENABLE of the others
                # holds 0xE6, which the ones match; its single-bit writes are compared above.
                if n != FULL_CROSS_CHECK_BEU:
                    await self._others_unchanged(reg, n, cur[reg])
                restore = ENABLE_RESET if reg == "ENABLE" else 0
                await self._write(f"BEU{n}_{reg}_RESTORE", addr, restore)
                cur[reg][n] = await self._read_expect(f"BEU{n}_{reg}_RESTORE_RB", addr, restore)
        self._stamp("S4")
        self._chk(
            "CHK-BEUREG-BITS",
            f"defined bits {list(DEFINED_BITS)} of ENABLE, PLIC_ENABLE and LOCAL_ENABLE read back "
            f"as written alone on each of {BEU_COUNT} BEUs ({bit_cells} cells); the other three "
            f"instances unchanged after every write to BEU {FULL_CROSS_CHECK_BEU}, and for each "
            f"other BEU after its ENABLE writes of bits {list(ENABLE_CROSS_BITS)} and its "
            "PLIC_ENABLE and LOCAL_ENABLE all-ones writes; reserved bits readbacks (not "
            "specified, measured) "
            f"{ {r: sorted(hex(v) for v in s) for r, s in reserved_seen.items()} }",
        )

        # S5
        addr = _beu_addr(0, "ACCRUED_ENABLE")
        await self._write("ACCRUED_0x22", addr, 0x22)
        await self._read_expect("ACCRUED_0x22_RB", addr, 0x22)
        await self._write("ACCRUED_0x84", addr, 0x84)
        await self._read_expect("ACCRUED_0x84_RB", addr, 0x84)
        await self._write("ACCRUED_ZERO", addr, 0)
        await self._read_expect("ACCRUED_ZERO_RB", addr, 0)
        self._stamp("S5")
        self._chk(
            "CHK-BEUREG-ACCRUED",
            "BEU0 ACCRUED_ENABLE read 0x22 after a write of 0x22, 0x84 after a write of 0x84 "
            "(replaced, not merged 0xa6) and 0 after a write of 0",
        )

        # S6
        for value in CAUSE_VALUES:
            for n in range(BEU_COUNT):
                await self._write(f"BEU{n}_CAUSE_{value}", _beu_addr(n, "CAUSE"), value)
                await self._read_expect(f"BEU{n}_CAUSE_{value}_RB", _beu_addr(n, "CAUSE"), value)
        undefined = []
        for n in range(BEU_COUNT):
            await self._write(f"BEU{n}_CAUSE_4", _beu_addr(n, "CAUSE"), CAUSE_UNDEFINED)
            undefined.append(await self._read(f"BEU{n}_CAUSE_4_RB", _beu_addr(n, "CAUSE")))
        for n in range(BEU_COUNT):
            await self._write(f"BEU{n}_CAUSE_REARM", _beu_addr(n, "CAUSE"), 0)
            await self._read_expect(f"BEU{n}_CAUSE_REARM_RB", _beu_addr(n, "CAUSE"), 0)
        self._stamp("S6")
        self._chk(
            "CHK-BEUREG-CAUSE",
            f"CAUSE read back each written value {list(CAUSE_VALUES)} on every BEU and 0 after the "
            f"re-arm write; the readback of {CAUSE_UNDEFINED} (not specified, measured) per BEU is "
            f"{[hex(u) for u in undefined]}",
        )

        # S7
        distinct = [PHYS_DISTINCT | n for n in range(BEU_COUNT)]
        for n in range(BEU_COUNT):
            await self._write(f"BEU{n}_PHYS_DISTINCT", _beu_addr(n, "PHYS_ADDR"), distinct[n])
        for n in range(BEU_COUNT):
            await self._read_expect(
                f"BEU{n}_PHYS_DISTINCT_RB", _beu_addr(n, "PHYS_ADDR"), distinct[n]
            )
        expected = list(distinct)
        for n in range(BEU_COUNT):
            patterns = PHYS_PATTERNS if n in PHYS_WALK_BEUS else (PHYS_ALL_ONES,)
            await self._phys_sweep(n, patterns, distinct, expected)
        self._stamp("S7")
        self._chk(
            "CHK-BEUREG-PHYS",
            f"PHYS_ADDR of each BEU read back the distinct value {[hex(d) for d in distinct]} "
            f"and 0x{PHYS_ALL_ONES:x} exactly, BEU {list(PHYS_WALK_BEUS)} also all {PHYS_BITS} "
            f"walking-one bits; the other instances unchanged after every write to BEU "
            f"{FULL_CROSS_CHECK_BEU} and, for every BEU, after the complement of its distinct value "
            "and after its distinct value written back (the walking ones of BEUs 1 to 3: "
            "smc_beu_register_phys_walk_test)",
        )

        # S7R
        for n in range(BEU_COUNT):
            await self._write(f"BEU{n}_PHYS_RESTORE", _beu_addr(n, "PHYS_ADDR"), phys_saved[n])
            await self._read_expect(
                f"BEU{n}_PHYS_RESTORE_RB", _beu_addr(n, "PHYS_ADDR"), phys_saved[n]
            )
        await self.csr_read("REGION_SIZE_END", REGION_SIZE, expected=REGION_SIZE_RESET)
        self._waits.append(("sep_in_access", f"{axi_bound}ns", f"{self.accesses} accesses"))
        self._waits.append(
            (
                "system_bus_access",
                f"{SBBUSY_BOUND}sbcs-reads",
                f"{self._sba.accesses} accesses, at most {self._sba.max_polls} reads; "
                f"last {self._last_access}",
            )
        )
        self._waits.append(("debug_module_bringup", OPEN_WAITS, "open returned"))
        assert self._sba.accesses == SBA_ACCESS_FLOOR, (
            f"{self._sba.accesses} system bus accesses issued, the scenario has {SBA_ACCESS_FLOOR}"
        )
        self._stamp("S7R")

        self.assert_all_reachable(self.accesses, "BEU")
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: %d bounded waits: %s",
            len(self._waits),
            " ".join(f"{n}={b} last={s}" for n, b, s in self._waits),
        )
        self._chk_order.append(("CHK-TIMEOUT-PATHS", len(self._stamps)))
        self.chk_seen.add("CHK-TIMEOUT-PATHS")
        self._fence()

    def _fence(self) -> None:
        steps = [s for s, _ in self._stamps]
        assert tuple(steps) == STEP_ORDER, f"step order {steps}"
        times = [t for _, t in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"stamps not increasing {times}"
        order = [c for c, _ in self._chk_order]
        assert order == [c for c, _ in CHK_ORDER], f"checker order {order}"
        for chk_id, n_stamps in self._chk_order:
            step = dict(CHK_ORDER)[chk_id]
            assert n_stamps == STEP_ORDER.index(step) + 1, f"{chk_id} printed before {step}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; checker lines %s; stamps %s",
            " < ".join(FENCE_TERMS[s] for s in steps),
            ",".join(order),
            ",".join(f"{s}={t}ps" for s, t in self._stamps),
        )
        self.chk_seen.add("CHK-NONVAC")
