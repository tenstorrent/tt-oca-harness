# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared scaffolding for the warm-reset dispatch legs of ``vector.S``.

``vector.S`` reads ``cold_scratch[7]`` before it touches DCCM or any fuse and takes one
of four legs:

* A: zero -> ``cold_boot``;
* B: below ``WARM_HANDLER_ICCM_BASE`` and outside the SEP SRAM window -> ``warm_reset_hang``;
* C: at or above ``WARM_HANDLER_ICCM_END`` -> ``warm_reset_hang``;
* D: inside a permitted window -> status ``WARM_RESET_JUMP``, then ``jr t1``.

Subclasses cover leg B (``sep_warm_reset_below_range_hang_test``), leg A
(``sep_warm_reset_unarmed_cold_boot_test``) and leg D into a non-instruction
(``sep_warm_reset_bad_target_exception_test``). ``sep_warm_reset_invalid_hang_test``
(leg C) and ``sep_scratch_7_test`` (leg D) do not use this base.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_efuse_image import LC_TEST_DEV, SepEfuseImage
from env.sep_rom_console import log_scratch_cold, rom_console_task
from sep_base_test import sep_base_test
from sep_reg_meta import sym

_SEP_ROOT = str(Path(__file__).resolve().parents[4])
# The dispatch runs before any transport is selected, so the SPI build variant
# is irrelevant.
_FW_DIR = os.path.join(_SEP_ROOT, "bootrom", "prod", "build")
_ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")

# These bounds must match WARM_HANDLER_ICCM_BASE and WARM_HANDLER_ICCM_END in
# vector.S.
RANGE_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
RANGE_END = RANGE_BASE + sym("SEP_ICCM_MEM_SIZE")

# cold_scratch[1] status words, all from vector.S / status_values.h.
STATUS_WARM_HANG = 0x0F01_0069  # ERROR + SEP_MSG_WARM_RESET_HANG
STATUS_WARM_JUMP = 0x0101_0068  # INFO  + SEP_MSG_WARM_RESET_JUMP
STATUS_GENERAL_EXCEPTION = 0x0F01_0028  # ERROR + SEP_MSG_GENERAL_EXCEPTION
STATUS_BOOTROM_START = 0x8001_0044
STATUS_PRESTART_DONE = 0x8001_0056
# DEBUG + SEP_MSG_RUNTIME_INIT_OK: vector.S has scrubbed DCCM and set up .data/.bss.
STATUS_RUNTIME_INIT_OK = 0x8001_0211
# ERROR words in the A (platform checks) area: every reset-entry halt is one of these.
RESET_CHECK_ERROR_MASK = 0xFFFF_F000
RESET_CHECK_ERROR_AREA = 0x0F01_A000

# cold_scratch[0] terminal verdict written by trap_vector_early, and by every C
# failure path through errors.h.
VERDICT_FAIL = 0xDEAD_BEEF

# The out-of-range value the ROM leaves in cold_scratch[7]: the warm path writes it before
# the jump, the cold path after its reset-entry checks.
SLOT_POISON = 0xFFFF_FFFF

# Same halt shape as the MEM_REPAIR gate: `wfi; j back`, two instructions.
QUIESCE_CYCLES = 2_000
QUIESCE_PC_SPAN_MAX = 64

WORD = 0xFFFF_FFFF

# `sw zero, 0(t0)`: the DCCM scrub store of vector.S, the cold boot's first DCCM access.
SW_ZERO_T0 = 0x0002_A023

# Bounds on event waits, not settle times.
HANDSHAKE_LIMIT = 64
RESET_EDGE_LIMIT = 4_096
# wdt_rst_ni_i stays low this many clk_i cycles after sep_cpu_reset_n falls.
WARM_HOLD_CYCLES = 4


@dataclass(frozen=True)
class InboundRule:
    """One inbound filter rule as a previous stage left it."""

    index: int
    enabled: bool = True
    locked: bool = False
    start: int = 0
    end: int = (1 << 56) - 1
    read: bool = True
    write: bool = True

    @property
    def cfg(self) -> int:
        """The tb's runtime_inbound_rule_cfg_i: {locked, write, read, enabled}."""
        return (
            (int(self.locked) << 3)
            | (int(self.write) << 2)
            | (int(self.read) << 1)
            | int(self.enabled)
        )


def hx(values) -> list[str]:
    return [hex(v) for v in values]


def rom_symbols(build_dir: str, names) -> dict[str, int]:
    """Addresses of ``names`` from the ROM's ``boot_rom.sym``; every name must be there."""
    path = os.path.join(build_dir, "boot_rom.sym")
    out: dict[str, int] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == 3:
                out[parts[2]] = int(parts[0], 16)
    missing = [name for name in names if name not in out]
    assert not missing, f"{path} has no {missing}; rebuild the production ROM"
    return out


@dataclass
class Epoch:
    """One run of the CPU between two sep_cpu_reset_n edges.

    The sequences hold (cycle, value) for every change after the reset release; the
    ``*_start`` values are what the register held at the release.
    """

    index: int
    start: int
    status_start: int
    cold7_start: int
    verdict_start: int
    status: list[tuple[int, int]] = field(default_factory=list)
    cold7: list[tuple[int, int]] = field(default_factory=list)
    verdict: list[tuple[int, int]] = field(default_factory=list)
    first_pc: int | None = None
    # PC -> cycle of its first retirement.
    pcs: dict[int, int] = field(default_factory=dict)
    last_pc: int | None = None
    retired: int = 0
    dccm_first: int | None = None
    scrub_pc: int | None = None
    fall: int | None = None
    pc_at_fall: int | None = None

    @staticmethod
    def vals(seq: list[tuple[int, int]]) -> list[int]:
        return [v for _, v in seq]


class EpochMonitor:
    """Sample the scratch words, the trace port and the resets on every clk_i edge."""

    def __init__(self, test: sep_warm_dispatch_base, cold_lo: int, cold_hi: int) -> None:
        self._test = test
        self._cold_lo = cold_lo
        self._cold_hi = cold_hi
        self.cycle = 0
        self.epochs: list[Epoch] = []
        self.retired_in_reset = 0
        self.sep_reset_low = 0
        self.cold_reset_low = 0

    async def run(self) -> None:
        dut = cocotb.top
        rd = self._test.rd
        prev_cpu_rst = 0
        while True:
            await RisingEdge(dut.clk_i)
            self.cycle += 1
            if rd(dut.rst_ni, allow_unknown=True) != 1:
                if self.epochs:
                    self.cold_reset_low += 1
                prev_cpu_rst = 0
                continue
            cpu_rst = rd(dut.sep_cpu_reset_n_o)
            if not cpu_rst:
                if prev_cpu_rst and self.epochs:
                    ep = self.epochs[-1]
                    ep.fall = self.cycle
                    ep.pc_at_fall = ep.last_pc
                if self.epochs:
                    self.retired_in_reset += rd(dut.cpu_trace_valid_o)
                    self.sep_reset_low += 1 - rd(dut.dbg_sep_reset_n_o)
                prev_cpu_rst = 0
                continue
            probe = rd(dut.scratch_cold_probe_o)
            status = (probe >> 32) & WORD
            cold7 = (probe >> 224) & WORD
            verdict = probe & WORD
            if not prev_cpu_rst:
                self.epochs.append(Epoch(len(self.epochs), self.cycle, status, cold7, verdict))
            prev_cpu_rst = 1
            ep = self.epochs[-1]
            for seq, start, value in (
                (ep.status, ep.status_start, status),
                (ep.cold7, ep.cold7_start, cold7),
                (ep.verdict, ep.verdict_start, verdict),
            ):
                if value != (seq[-1][1] if seq else start):
                    seq.append((self.cycle, value))
            if rd(dut.cpu_trace_valid_o):
                # cpu_trace_addr_o is already a byte PC.
                pc = rd(dut.cpu_trace_addr_o)
                insn = rd(dut.cpu_trace_insn_o)
                ep.retired += 1
                ep.last_pc = pc
                ep.pcs.setdefault(pc, self.cycle)
                if ep.first_pc is None:
                    ep.first_pc = pc
                if (
                    ep.scrub_pc is None
                    and insn == SW_ZERO_T0
                    and self._cold_lo <= pc < self._cold_hi
                ):
                    ep.scrub_pc = pc
            if ep.dccm_first is None and rd(dut.dbg_dccm_active_o):
                ep.dccm_first = self.cycle

    def summary(self) -> str:
        if not self.epochs:
            return "the CPU never left reset"
        ep = self.epochs[-1]
        last = "none" if ep.last_pc is None else hex(ep.last_pc)
        return (
            f"epoch {ep.index}: cold_scratch[1] {hx(ep.vals(ep.status))} from "
            f"0x{ep.status_start:08x}, cold_scratch[7] {hx(ep.vals(ep.cold7))} from "
            f"0x{ep.cold7_start:08x}, retired {ep.retired}, last PC {last}"
        )


class sep_warm_dispatch_base(sep_base_test):
    """Bring the ROM up to the warm-dispatch decision and sample the outcome."""

    build_env = False
    rom_build_dir = _FW_DIR

    # Subclass contract.
    #   seed: what +sep_cold_scratch7 must carry, or None for "not armed at all"
    #         (the register's cold reset value of 0, which is leg A's stimulus).
    seed: int | None = None
    max_run_cycles = 400_000
    progress_every = 50_000
    #   stage_tcm: pulse tcm_load_i, which loads sep_itcm.hex/sep_dtcm.hex AND
    #         writes every ICCM/DCCM row with valid ECC. The warm dispatch itself
    #         needs neither -- the ROM runs from Boot ROM and the decision is made
    #         before DCCM is touched -- but sep_itcm.hex is the ROM's own .text,
    #         so staging it leaves a COPY OF THE ROM sitting in ICCM. Any test
    #         whose subject is what the ICCM target contains must turn this off.
    stage_tcm = True

    async def bring_up_to_dispatch(self) -> list[str]:
        """Stage the ROM, check the stimulus, and release the core.

        Returns the console sink. It stays empty on every leg that stops before
        the C runtime, which is itself evidence -- ``simputs()`` needs C.
        """
        dut = cocotb.top

        # Guard the stimulus before anything downstream can describe the wrong
        # run. A missing or mismatched deposit silently turns every leg into
        # leg A, and leg A's own expectations would then be met for the wrong
        # reason.
        seeded = cocotb.plusargs.get("sep_cold_scratch7")
        if self.seed is None:
            assert seeded is None, (
                f"+sep_cold_scratch7={seeded} is set, but this test needs "
                f"cold_scratch[7] at its cold reset value of 0 to drive the beqz "
                f"early-out"
            )
            self.logger.info(
                "CHK-STIMULUS-HANDLER PASS: cold_scratch[7] left unarmed (reset value 0)"
            )
        else:
            assert seeded is not None, (
                "+sep_cold_scratch7 is not set: cold_scratch[7] would read 0, the "
                "ROM would take the beqz early-out to cold_boot, and this test's "
                "leg would not be exercised at all"
            )
            assert int(str(seeded), 16) == self.seed, (
                f"+sep_cold_scratch7={seeded} does not match the address this test "
                f"checks for (0x{self.seed:08x})"
            )
            assert self.seed != SLOT_POISON, (
                f"the seed must differ from the ROM's own poison "
                f"0x{SLOT_POISON:08x}, or a run that reached cold_boot would leave the "
                f"same value and CHK-SEED could not tell the two apart"
            )
            self.logger.info(
                "CHK-STIMULUS-HANDLER: cold_scratch[7] seed = 0x%08x",
                self.seed,
            )

        efuse_img = SepEfuseImage()
        efuse_img.set_lc_state(LC_TEST_DEV)
        self.write_efuse_image(efuse_img)

        console: list[str] = []
        self.console_task = cocotb.start_soon(rom_console_task(self.logger, sink=console))

        hook = None
        if self.stage_tcm:
            for src, dst in (
                (os.path.join(self.rom_build_dir, "boot_rom.itcm.hex"), "sep_itcm.hex"),
                (os.path.join(self.rom_build_dir, "boot_rom.dtcm.hex"), "sep_dtcm.hex"),
            ):
                if not os.path.isfile(src):
                    raise FileNotFoundError(f"ROM image not found: {src}")
                self.log_image_identity(dst, src)
                shutil.copyfile(src, os.path.join(os.getcwd(), dst))

            async def _load_tcm() -> None:
                dut.tcm_load_i.value = 1
                await RisingEdge(dut.clk_i)
                await RisingEdge(dut.clk_i)
                dut.tcm_load_i.value = 0

            hook = _load_tcm
        else:
            self.logger.info(
                "TCM staging skipped: ICCM keeps its default fill, so the warm "
                "target holds no instruction"
            )

        await self.bring_up_cpu_boot(
            _ROM_BASE >> 1,
            pre_reset_hook=hook,
            run_pulse_cycles=40,
        )
        return console

    async def sample_until(self, stop_status: int | None, stop_cold7: int | None = None) -> dict:
        """Sample cold_scratch[1]/[7] and the trace port until ``stop_status``
        appears in cold_scratch[1] or ``stop_cold7`` in cold_scratch[7].

        Both registers are sampled every cycle and recorded on change, so the
        caller gets the ORDER of the words the ROM wrote, not just the final
        resting value -- which is what distinguishes "reached the hang" from
        "passed through on the way to somewhere else".
        """
        dut = cocotb.top
        status_seq: list[int] = []
        cold7_seq: list[int] = []
        verdict_seq: list[int] = []
        last_status = None
        last_cold7 = None
        last_verdict = None
        stopped = False
        retired = 0
        last_log = 0

        for cycle in range(self.max_run_cycles):
            await RisingEdge(dut.clk_i)
            probe = self.rd(dut.scratch_cold_probe_o)
            status = (probe >> 32) & 0xFFFF_FFFF
            if status != last_status:
                last_status = status
                status_seq.append(status)
            cold7 = (probe >> 224) & 0xFFFF_FFFF
            if cold7 != last_cold7:
                last_cold7 = cold7
                cold7_seq.append(cold7)
            # cold_scratch[0] is the verdict channel: trap_vector_early and every
            # C failure path write TEST_FAIL_CODE here.
            verdict = probe & 0xFFFF_FFFF
            if verdict != last_verdict:
                last_verdict = verdict
                verdict_seq.append(verdict)
            if self.rd(dut.cpu_trace_valid_o):
                retired += 1
            if (stop_status is not None and status == stop_status) or (
                stop_cold7 is not None and cold7 == stop_cold7
            ):
                stopped = True
                self.logger.info(
                    "stop at cycle %d: status=0x%08x cold7=0x%08x", cycle, status, cold7
                )
                break
            if cycle - last_log >= self.progress_every:
                last_log = cycle
                self.logger.info(
                    "warm dispatch poll cyc=%d status=0x%08x cold7=0x%08x retired=%d",
                    cycle,
                    status,
                    cold7,
                    retired,
                )

        log_scratch_cold(self.logger)
        self.logger.info("cold_scratch[1] sequence: %s", [hex(v) for v in status_seq])
        self.logger.info("cold_scratch[7] sequence: %s", [hex(v) for v in cold7_seq])
        return {
            "status_seq": status_seq,
            "cold7_seq": cold7_seq,
            "verdict_seq": verdict_seq,
            "stopped": stopped,
            "retired": retired,
        }

    async def observe_quiesce(self, resting_status: int) -> dict:
        """After a terminal status, prove the core actually STOPPED.

        The spin keeps retiring, so instruction volume proves nothing; PC
        LOCALITY is the evidence. Code that continued into cold_boot would walk
        hundreds of addresses.
        """
        dut = cocotb.top
        post_pcs: set[int] = set()
        moved = False
        for _ in range(QUIESCE_CYCLES):
            await RisingEdge(dut.clk_i)
            if self.rd(dut.cpu_trace_valid_o):
                # cpu_trace_addr_o is already a byte PC (tb_top drives it from
                # trace_rv_i_address_ip); do not shift it.
                post_pcs.add(self.rd(dut.cpu_trace_addr_o))
            if ((self.rd(dut.scratch_cold_probe_o) >> 32) & 0xFFFF_FFFF) != resting_status:
                moved = True
        span = (max(post_pcs) - min(post_pcs)) if post_pcs else 0
        return {"pcs": post_pcs, "span": span, "moved": moved}

    def assert_hung(self, quiesce: dict, resting_status: int) -> None:
        """The shared shape of a `warm_reset_hang` verdict."""
        assert not quiesce["moved"], (
            f"cold_scratch[1] moved on from 0x{resting_status:08x} within "
            f"{QUIESCE_CYCLES} cycles: the ROM reported the reject and carried on"
        )
        assert quiesce["pcs"], (
            f"core retired nothing in the {QUIESCE_CYCLES} cycles after the "
            f"terminal status; expected the `wfi; j` spin"
        )
        assert quiesce["span"] <= QUIESCE_PC_SPAN_MAX, (
            f"after the terminal status the PC covered {quiesce['span']} bytes "
            f"across {len(quiesce['pcs'])} addresses "
            f"({[hex(p) for p in sorted(quiesce['pcs'])]}); a hung ROM spins "
            f"inside {QUIESCE_PC_SPAN_MAX} bytes"
        )
        self.logger.info(
            "CHK-HANG PASS: cold_scratch[1] held 0x%08x while the PC spun across %d "
            "byte(s) at %s for %d cycles",
            resting_status,
            quiesce["span"],
            [hex(p) for p in sorted(quiesce["pcs"])],
            QUIESCE_CYCLES,
        )

    def cold7(self) -> int:
        return (self.rd(cocotb.top.scratch_cold_probe_o) >> 224) & WORD

    async def wait_for(self, cond, what: str, limit: int) -> None:
        clk = cocotb.top.clk_i
        for _ in range(limit):
            if cond():
                return
            await RisingEdge(clk)
        assert cond(), f"{what} did not happen within {limit} clk_i cycles; {self._mon.summary()}"

    async def runtime_write_cold7(self, value: int) -> None:
        """Arm cold_scratch[7] through the tb deposit handshake and read it back."""
        dut = cocotb.top
        mon = self._mon
        assert self.rd(dut.runtime_cold_scratch7_ack_o) == 0, (
            "runtime_cold_scratch7_ack_o is high before the request; the deposit handshake "
            "is not idle"
        )
        before = self.cold7()
        assert before != value, (
            f"cold_scratch[7] already holds 0x{value:08x}; the readback could not show "
            f"that the deposit took"
        )
        requested = mon.cycle
        dut.runtime_cold_scratch7_wdata_i.value = value
        dut.runtime_cold_scratch7_we_i.value = 1
        await self.wait_for(
            lambda: self.rd(dut.runtime_cold_scratch7_ack_o) == 1,
            "runtime_cold_scratch7_ack_o rise",
            HANDSHAKE_LIMIT,
        )
        acked = mon.cycle
        readback = self.cold7()
        # tb_top deposits in place under Verilator, and holds a force for one clk_i
        # before the ack elsewhere.
        latency = 1 if cocotb.SIM_NAME.lower().startswith("verilator") else 2
        assert acked - requested == latency, (
            f"runtime_cold_scratch7_ack_o rose {acked - requested} clk_i cycles after the request; "
            f"the deposit contract on {cocotb.SIM_NAME} is {latency}"
        )
        dut.runtime_cold_scratch7_we_i.value = 0
        await self.wait_for(
            lambda: self.rd(dut.runtime_cold_scratch7_ack_o) == 0,
            "runtime_cold_scratch7_ack_o fall after the request dropped",
            HANDSHAKE_LIMIT,
        )
        assert readback == value, (
            f"cold_scratch[7] read 0x{readback:08x} at the deposit ack, not 0x{value:08x}; "
            f"the tb deposit does not reach the slot the ROM reads"
        )
        self.logger.info(
            "CHK-RUNTIME-WARM-DEPOSIT PASS: cold_scratch[7] 0x%08x -> 0x%08x, ack %d clk_i "
            "after the request, readback 0x%08x, ack dropped with the request",
            before,
            value,
            acked - requested,
            readback,
        )

    async def pulse_cpu_warm_reset(self) -> None:
        """Pulse wdt_rst_ni_i alone through one sep_cpu_reset_n fall and rise."""
        dut = cocotb.top
        mon = self._mon
        prev = mon.epochs[-1]
        n = len(mon.epochs)
        dut.wdt_rst_ni_i.value = 0
        await self.wait_for(
            lambda: prev.fall is not None,
            "sep_cpu_reset_n_o fall after wdt_rst_ni_i went low",
            RESET_EDGE_LIMIT,
        )
        await ClockCycles(dut.clk_i, WARM_HOLD_CYCLES)
        dut.wdt_rst_ni_i.value = 1
        await self.wait_for(
            lambda: len(mon.epochs) > n,
            "sep_cpu_reset_n_o rise after wdt_rst_ni_i was released",
            RESET_EDGE_LIMIT,
        )

    async def _handshake(self, we, ack, what: str) -> None:
        """Raise ``we`` and drop it once the tb acknowledges; the data pins are already set."""
        dut = cocotb.top
        assert self.rd(ack) == 0, f"{what} ack is high before the request; the handshake is busy"
        we.value = 1
        await self.wait_for(lambda: self.rd(ack) == 1, f"{what} ack rise", HANDSHAKE_LIMIT)
        we.value = 0
        await self.wait_for(lambda: self.rd(ack) == 0, f"{what} ack fall", HANDSHAKE_LIMIT)
        await RisingEdge(dut.clk_i)

    async def deposit_inbound_rule(self, rule: InboundRule) -> None:
        """Write one inbound filter rule's storage, as a previous stage would leave it."""
        dut = cocotb.top
        dut.runtime_inbound_rule_idx_i.value = rule.index
        dut.runtime_inbound_rule_cfg_i.value = rule.cfg
        dut.runtime_inbound_rule_start_i.value = rule.start
        dut.runtime_inbound_rule_end_i.value = rule.end
        await self._handshake(
            dut.runtime_inbound_rule_we_i,
            dut.runtime_inbound_rule_ack_o,
            f"inbound rule {rule.index} deposit",
        )
        bit = 1 << rule.index
        enabled = bool(self.rd(dut.inbound_rule_enabled_o) & bit)
        locked = bool(self.rd(dut.inbound_rule_locked_o) & bit)
        assert (enabled, locked) == (rule.enabled, rule.locked), (
            f"rule {rule.index} reads enabled={enabled} locked={locked} after the deposit, "
            f"not enabled={rule.enabled} locked={rule.locked}"
        )

    async def deposit_nmi_vec(self, vec: int, lock: bool) -> None:
        """Write SEP_NMI_VEC and its lock, as a previous stage would leave them."""
        dut = cocotb.top
        dut.runtime_nmi_vec_i.value = vec
        dut.runtime_nmi_vec_lock_i.value = int(lock)
        await self._handshake(dut.runtime_nmi_vec_we_i, dut.runtime_nmi_vec_ack_o, "NMI vector")
        got = (self.rd(dut.nmi_vec_probe_o), self.rd(dut.nmi_vec_lock_probe_o))
        assert got == (vec & ~1, int(lock)), (
            f"SEP_NMI_VEC/lock read 0x{got[0]:08x}/{got[1]} after the deposit, not "
            f"0x{vec & ~1:08x}/{int(lock)}"
        )

    async def seed_and_reset(self, nmi: tuple[int, bool] | None = None) -> Epoch:
        """Leave the NMI vector as a previous stage would, then raise a CPU reset.

        The slot is deposited 0, so the ROM takes its cold path with whatever the caller has
        deposited in place. Returns the new CPU run.
        """
        if nmi is not None:
            await self.deposit_nmi_vec(*nmi)
        if self.cold7() != 0:
            await self.runtime_write_cold7(0)
        n = len(self._mon.epochs)
        await self.pulse_cpu_warm_reset()
        return self._mon.epochs[n]

    # ---- Reset-entry checks: a CPU reset that keeps the filter, DMA and NMI vector ----

    # The symbols every reset-entry run needs; the step labels are looked up by the
    # leg that uses them.
    RESET_ENTRY_SYMBOLS = ("_start", "cold_boot", "trap_vector_early")
    # Bound on one ROM run from reset release to RUNTIME_INIT_OK. The 128 KiB DCCM scrub
    # before it is 32 Ki three-instruction iterations, about 530 K clk_i cycles; an event
    # wait, not a settle time.
    RUNTIME_INIT_LIMIT = 1_500_000

    async def start_reentry(self) -> Epoch:
        """Cold boot the ROM with the slot unarmed and wait for its DCCM scrub.

        The scrub stores only to DCCM, so a CPU reset there leaves no LSU transaction
        outstanding. Returns the first CPU run.
        """
        assert cocotb.plusargs.get("sep_cold_scratch7") is None, (
            "+sep_cold_scratch7 is set: the reset-entry tests start from an unarmed slot"
        )
        self.syms = rom_symbols(self.rom_build_dir, self.RESET_ENTRY_SYMBOLS)
        assert self.syms["_start"] == _ROM_BASE, (
            f"ROM _start 0x{self.syms['_start']:08x} is not the Boot ROM base 0x{_ROM_BASE:08x}"
        )
        self._mon = EpochMonitor(self, self.syms["cold_boot"], self.syms["trap_vector_early"])
        cocotb.start_soon(self._mon.run())
        self._console = await self.bring_up_to_dispatch()
        await self.wait_for(
            lambda: self._mon.epochs and self._mon.epochs[0].scrub_pc is not None,
            "the DCCM scrub of the first cold boot",
            self.RUNTIME_INIT_LIMIT,
        )
        return self._mon.epochs[0]

    @staticmethod
    def platform_check_words(ep: Epoch) -> list[int]:
        """The ERROR words of the A area (platform checks) the run wrote."""
        return [
            w for w in ep.vals(ep.status) if w & RESET_CHECK_ERROR_MASK == RESET_CHECK_ERROR_AREA
        ]

    async def expect_checks_passed(self, ep: Epoch, what: str) -> None:
        """The run passed the reset-entry checks and reached the C runtime."""
        await self.wait_for(
            lambda: STATUS_RUNTIME_INIT_OK in ep.vals(ep.status),
            f"RUNTIME_INIT_OK 0x{STATUS_RUNTIME_INIT_OK:08x} after the reset ({what})",
            self.RUNTIME_INIT_LIMIT,
        )
        st = ep.vals(ep.status)
        assert not self.platform_check_words(ep), (
            f"{what}: cold_scratch[1] took a reset-entry halt word in {hx(st)}"
        )
        assert st.index(STATUS_BOOTROM_START) < st.index(STATUS_RUNTIME_INIT_OK), (
            f"{what}: BOOTROM_START did not precede RUNTIME_INIT_OK in {hx(st)}"
        )
        assert not ep.verdict, f"{what}: cold_scratch[0] went {hx(ep.vals(ep.verdict))}"
        assert ep.vals(ep.cold7) and ep.vals(ep.cold7)[0] == SLOT_POISON, (
            f"{what}: cold_scratch[7] went {hx(ep.vals(ep.cold7))}; the cold path poisons it "
            f"after the checks"
        )

    async def expect_reset_check_halt(self, ep: Epoch, word: int, what: str) -> None:
        """The run halted in reset_check_halt with ``word``, before any DCCM access."""
        await self.wait_for(
            lambda: word in ep.vals(ep.status),
            f"halt word 0x{word:08x} after the reset ({what})",
            self.RUNTIME_INIT_LIMIT,
        )
        quiesce = await self.observe_quiesce(word)
        st = ep.vals(ep.status)
        assert self.platform_check_words(ep) == [word], (
            f"{what}: cold_scratch[1] went {hx(st)}; expected the one halt word 0x{word:08x}"
        )
        # The PMP fences go in before the checks; the C runtime starts only after them.
        assert STATUS_PRESTART_DONE in st and st.index(STATUS_PRESTART_DONE) < st.index(word), (
            f"{what}: PRESTART_DONE does not precede the halt in {hx(st)}; the PMP fences "
            f"must be in place before the reset-entry checks"
        )
        assert STATUS_RUNTIME_INIT_OK not in st, (
            f"{what}: RUNTIME_INIT_OK in {hx(st)}; the ROM went past its reset-entry checks"
        )
        assert ep.vals(ep.verdict) == [VERDICT_FAIL], (
            f"{what}: cold_scratch[0] went {hx(ep.vals(ep.verdict))}, not one FAIL verdict"
        )
        assert ep.dccm_first is None, (
            f"{what}: DCCM access at cycle {ep.dccm_first} before the halt"
        )
        assert ep.vals(ep.cold7) == [SLOT_POISON], (
            f"{what}: cold_scratch[7] went {hx(ep.vals(ep.cold7))}; the halt must poison it "
            f"once with 0x{SLOT_POISON:08x}"
        )
        self.assert_hung(quiesce, word)
        lo, hi = self.syms["reset_check_halt"], self.syms["rom_nmi_halt"]
        assert quiesce["pcs"] and all(lo <= pc < hi for pc in quiesce["pcs"]), (
            f"{what}: the spin PCs {hx(sorted(quiesce['pcs']))} are outside reset_check_halt "
            f"[0x{lo:08x}, 0x{hi:08x})"
        )
        assert not self._console, f"{what}: the ROM printed {self._console} before the halt"
        await self.expect_halt_is_final(word, what)

    async def expect_halt_is_final(self, word: int, what: str) -> None:
        """A CPU-only reset after the halt hangs in warm_reset_hang and keeps the halt record."""
        prev = self._mon.epochs[-1]
        await self.pulse_cpu_warm_reset()
        ep = self._mon.epochs[prev.index + 1]
        lo, hi = self.syms["warm_reset_hang"], self.syms["cold_boot"]
        await self.wait_for(
            lambda: any(lo <= pc < hi for pc in ep.pcs),
            f"a retirement in warm_reset_hang [0x{lo:08x}, 0x{hi:08x}) after the second reset",
            self.RUNTIME_INIT_LIMIT,
        )
        quiesce = await self.observe_quiesce(word)
        assert (ep.status_start, ep.verdict_start, ep.cold7_start) == (
            word,
            VERDICT_FAIL,
            SLOT_POISON,
        ), (
            f"{what}: after the second reset cold_scratch[1]/[0]/[7] held "
            f"{hx([ep.status_start, ep.verdict_start, ep.cold7_start])}; the halt record must "
            f"survive a CPU-only reset"
        )
        assert not ep.status and not ep.verdict and not ep.cold7, (
            f"{what}: the second run wrote cold_scratch[1] {hx(ep.vals(ep.status))}, "
            f"[0] {hx(ep.vals(ep.verdict))}, [7] {hx(ep.vals(ep.cold7))}; warm_reset_hang must "
            f"keep the halt record"
        )
        assert ep.dccm_first is None, f"{what}: the second run touched DCCM at {ep.dccm_first}"
        self.assert_hung(quiesce, word)
        assert all(lo <= pc < hi for pc in quiesce["pcs"]), (
            f"{what}: after the second reset the spin PCs {hx(sorted(quiesce['pcs']))} are "
            f"outside warm_reset_hang [0x{lo:08x}, 0x{hi:08x}); the halt was retried"
        )
        self.logger.info("CHK-HALT-FINAL PASS (%s): second reset hung keeping 0x%08x", what, word)
