# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Base of the leaves that make the Boot ROM trap after [S17] and grade the C trap path.

rom.adoc, Trap Handling:

    [SEP-ROM-CPU-070] Any trap taken during ROM execution is fatal: the trap vector shall
    capture `mcause`/`mepc`/`mtval`/`mstatus`, report them through the debug console, encode an
    `ERROR` status into `cold_scratch[1]` and the FAIL verdict (`0xDEADBEEF`) into
    `cold_scratch[0]`, and hang in `wfi`. The ROM shall never attempt to resume from a trap.

rom.adoc, Status and POST Codes:

    |`ERROR` |`0x0F` |Fatal; last word before the ROM parks.

    |Status scratch |`cold_scratch[1]` |Every `STATUS_OUT()` word, including `DEBUG`. Always-on;
    the last value identifies the current/failing stage.

A leaf replaces two instructions at the entry of rom_manifest_boot, a C function of [S23], once
DMA_INIT_OK ([S20]) is on the console, so the edit lands after the [S17] self-hash and after
`trap_vector` is written to mtvec. The edited instructions hold every address they use. Expected
values come from CPU-070, the SEP TRM's access-fault causes (1 fetch, 5 load, 7 store;
hw/sys/sep/doc/interrupts.adoc), the status registry (hw/sys/sep/doc/gen/status_values.adoc)
and, for `MV=` and `MS=` only, the RISC-V privileged architecture: on an access fault `mtval` is
zero or the faulting address, and a trap taken into machine mode sets `mstatus.MPP` (bits 12:11)
to the previous mode and `mstatus.MPIE` (bit 7) to the previous `MIE`, so 3 and 0 in a ROM that
runs in machine mode with `MIE` clear (SEP-ROM-PMP-020, SEP-ROM-CPU-050).

* CTRL-TRAP-VECTOR-INSTALLED: the last mtvec write before the trap is `trap_vector`.
* CHK-FAULT-TOOK-EFFECT: each edited instruction retired as its replacement, or the faulting
  one trapped as it, after DMA_INIT_OK and before any PMP write after the cold rule set.
* CHK-TRAP, CHK-TRAP-HANDLER-REPORT, CHK-TRAP-ERROR-STATUS and CHK-TRAP-FAIL-VERDICT
  (sep_rom_gate_ledger_base.grade_trap): one trap with the leaf's cause at its PC, `TRAP H0`,
  `MC=` and `PC=`, the ERROR status SEP_MSG_GENERAL_EXCEPTION written after the trap, before the
  verdict and last, and the FAIL verdict.
* CHK-TRAP-CSR-REPORT: after `PC=` the console shows `MV=` with 0 or the faulting address, then
  `MS=` with MPP 3 and MPIE 0.
* CHK-TRAP-WFI: a `wfi` retires after the store of the FAIL verdict.
* CHK-TRAP-HALTED: from one observer store lag after that `wfi` to 20,000 clk_i cycles plus two
  store lags after it, cold_scratch[0], cold_scratch[1] and the console do not change and the
  retired PCs span at most 64 bytes; the line fails when the run ends before the window does or
  the kept record is truncated.
* CHK-TRAP-NO-MRET: no mret retires after the trap; the line fails when the kept record is
  truncated.
* CHK-TRAP-RETIRE-SET: every retirement after the trap lies in trap_vector, trap_handler_c, or a
  copy of simputs, simputshex32, get_bl0_state, rom_test_fail, status_ring_buffer_insert or of
  a function they call, placed by the loaded image's symbols.
* CHK-TRAP-VECTOR-ENTRY: the first retirement after the trap is the entry of trap_vector, not
  trap_vector_early.

Observations: OBS-TRAP-TVAL (the trace record's tval beside `MV=`), OBS-STATUS-BEFORE-TRAP (the
last cold_scratch[1] word before the trap) and OBS-STATUS-AFTER-VERDICT (the cold_scratch[1]
words after the FAIL verdict: on the bench's invalid ring, the STATUS_REPORTING_INVALID report
the handler's ring offer leaves).

DV shortcut: the ROM bit-flip hook edits the image the self-hash already checked.

Not graded: `bl0_state.error_code`, which no document assigns a trap; the guard of the handler's
ring offer, since no leaf traps before the C runtime init or inside the offer; the console
lines after `MS=` and the release build's console; the window from PMP programming to [S17];
SMU-BOOT-OBS-010's failing stage beyond the trap status word; and, on the bench's invalid ring,
the trap's ring entry.
"""

from __future__ import annotations

import re

import cocotb
from env.sep_chk_log import SepChkLog
from env.sep_rom_observer import STORE_LAG_MAX_CYCLES, Retire
from env.sep_rv32_trace_decode import (
    CSR_MTVEC,
    INSN_MRET,
    OP_JAL,
    OP_JALR,
    is_store,
    opcode,
)
from rom_fw.sep_rom_gate_ledger_base import (
    AFTER_S17_LINE,
    CSR_PMPCFG0,
    PMP_CSR_LAST,
    ROM_HI,
    STATUS_PRESTART_DONE,
    VERDICT_FAIL,
    LedgerObserver,
    RomImage,
    sep_rom_gate_ledger_base,
)
from rom_fw.sep_rom_observe_base import ROM_BASE, RUN_PULSE_CYCLES
from sep_reg_meta import sym

SCRATCH_VERDICT = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_0__REG_ADDR")
INSN_WFI = 0x1050_0073
CAUSE_LOAD_ACCESS = 5
CAUSE_STORE_ACCESS = 7
HALT_CYCLES = 20_000
HALT_PC_SPAN = 64
MSTATUS_MPP = 3 << 11
MSTATUS_MPIE = 1 << 7
# Retirements kept after the trap; a passing run keeps about the halt window's worth.
AFTER_TRAP_CAP = 200_000
TRAP_PATH = ("trap_vector", "trap_handler_c")
TRAP_HELPERS = (
    "simputs",
    "simputshex32",
    "get_bl0_state",
    "rom_test_fail",
    "status_ring_buffer_insert",
)
_CSR_LINE = re.compile(r"^(mv|ms)=0x([0-9a-f]{8})$")


def hex32(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


def lui_offset(addr: int) -> tuple[int, int]:
    """(lui immediate, signed 12-bit offset) whose sum is addr."""
    hi = ((addr + 0x800) >> 12) & 0xFFFFF
    lo = (addr - (hi << 12)) & 0xFFF
    return hi, lo - 0x1000 if lo & 0x800 else lo


def function_spans(img: RomImage, names: tuple[str, ...], *, callees: bool) -> set[tuple[int, int]]:
    """[start, end) of every copy of the named functions, and with callees of all they call."""
    starts = sorted({a for addrs in img.all.values() for a in addrs if ROM_BASE <= a < ROM_HI})

    def span(pc: int) -> tuple[int, int]:
        lo = max(a for a in starts if a <= pc)
        return lo, next((a for a in starts if a > lo), ROM_HI)

    todo = [span(a) for n in names for a in img.all.get(n, ()) if ROM_BASE <= a < ROM_HI]
    spans: set[tuple[int, int]] = set()
    while todo:
        lo, hi = todo.pop()
        if (lo, hi) in spans:
            continue
        spans.add((lo, hi))
        for i in img.scan_range(lo, hi) if callees else ():
            out = i.target is not None and not lo <= i.target < hi
            if opcode(i.word) in (OP_JAL, OP_JALR) and out and ROM_BASE <= i.target < ROM_HI:
                todo.append(span(i.target))
    return spans


class TrapObserver(LedgerObserver):
    """LedgerObserver that also keeps every retirement from the first trap on.

    It notes the trace tval of that trap, the first store to cold_scratch[0] after it and the
    first wfi after that store, and calls the leaf's on_trap() as the trap retires.
    """

    def __init__(self, test, watch: set[int], **kwargs) -> None:
        super().__init__(test, watch, **kwargs)
        self.after_trap: list[Retire] = []
        self.truncated = False
        self.tval: int | None = None
        self.verdict_store: Retire | None = None
        self.park: Retire | None = None

    def record(self, t, pc, insn, exc, ecause, interrupt) -> Retire:
        r = super().record(t, pc, insn, exc, ecause, interrupt)
        if not self.traps:
            return r
        if not self.after_trap:
            self.tval = self._test.rd(cocotb.top.cpu_trace_tval_o, allow_unknown=True)
            self._test.on_trap(self)
        if len(self.after_trap) < AFTER_TRAP_CAP:
            self.after_trap.append(r)
        else:
            self.truncated = True
        quiet = not (exc or interrupt)
        if self.verdict_store is None:
            if quiet and is_store(insn) and r.mem_addr == SCRATCH_VERDICT:
                self.verdict_store = r
        elif self.park is None and quiet and insn == INSN_WFI:
            self.park = r
        return r


class sep_rom_trap_fatal_base(sep_rom_gate_ledger_base):
    """Edit, run past the halt window and grade; a leaf gives the edit and its expected trap."""

    cause: int
    max_run_cycles = 4_000_000

    def edits(self) -> dict[int, int]:
        """ROM instructions to replace, by PC."""
        raise NotImplementedError

    def trap_pc(self) -> int:
        """PC the trap is expected at."""
        raise NotImplementedError

    def fault_addr(self) -> int:
        """Address the faulting access reaches: a fetch target or a load or store address."""
        raise NotImplementedError

    def site(self) -> int:
        return self.img.syms["rom_manifest_boot"]

    def prepare(self) -> None:
        """Bench set-up before reset release; none by default."""

    def on_trap(self, obs: TrapObserver) -> None:
        """Called as the trap retires; none by default."""

    def extra_watch(self) -> set[int]:
        return set(self.edits())

    async def inject(self, obs: LedgerObserver) -> None:
        await self.wait_line(obs, AFTER_S17_LINE)
        await self.patch(self.edits())

    def done(self, obs: TrapObserver) -> bool:
        return (
            obs.park is not None
            and obs.cycle >= obs.park.cycle + HALT_CYCLES + 2 * STORE_LAG_MAX_CYCLES
        )

    async def run_scenario(self) -> None:
        self.chk = SepChkLog(self, self.get_type_name(), self.random_seed())
        rom_hex = cocotb.plusargs.get("sep_boot_rom_image")
        self.img = RomImage(rom_hex)
        self.log_image_identity("boot_rom", rom_hex)
        self.write_efuse_image(self.build_efuse_image())
        self.prepare()
        self.obs = TrapObserver(self, self.watch_set(), **self.observer_kwargs).start()
        stim = cocotb.start_soon(self.inject(self.obs))
        await self.bring_up_cpu_boot(ROM_BASE >> 1, run_pulse_cycles=RUN_PULSE_CYCLES)
        reached = await self.obs.run_until(self.done, self.max_run_cycles)
        stim.cancel()
        await self.obs.stop()
        self.chk.ctrl("RUN-REACHED", reached, cycles=self.obs.cycle, retired=self.obs.retired)
        self.grade(self.obs, self.chk)
        self.chk.finish()

    # -- grading ---------------------------------------------------------------

    def edit_times(self, obs: TrapObserver) -> dict[int, int | None]:
        """Time each edited instruction first retired, or trapped, as its replacement."""
        times = {}
        for pc, word in self.edits().items():
            hits = self.retired_as(obs, pc, word)
            if pc == self.trap_pc():
                hits = [r for r in obs.traps if r.pc == pc and r.insn == word]
            times[pc] = min((r.t_ps for r in hits), default=None)
        return times

    def grade(self, obs: TrapObserver, chk) -> None:
        trap = obs.traps[0] if obs.traps else None
        t_trap = trap.t_ps if trap is not None else None
        tv = self.img.syms["trap_vector"]
        mtvec = [r for r in obs.csr_writes(CSR_MTVEC) if t_trap is not None and r.t_ps < t_trap]
        chk.ctrl(
            "TRAP-VECTOR-INSTALLED",
            bool(mtvec) and mtvec[-1].csr_value == tv,
            last_mtvec=hex32(mtvec[-1].csr_value) if mtvec else "none",
            trap_vector=hex32(tv),
        )
        self.grade_took_effect(obs, chk)
        self.grade_trap(obs, chk, cause=self.cause, pc=self.trap_pc(), last_of_run=True)
        self.grade_csr_report(obs, chk, trap)
        self.grade_halt_window(obs, chk)
        self.grade_retire_set(obs, chk)
        before = [w for t, w in obs.status if t_trap is not None and t < t_trap]
        chk.obs("STATUS-BEFORE-TRAP", last=hex32(before[-1] if before else None))
        fail = next(
            (t for t, v in obs.verdict if t_trap is not None and t > t_trap and v == VERDICT_FAIL),
            None,
        )
        chk.obs(
            "STATUS-AFTER-VERDICT",
            words=[hex32(w) for t, w in obs.status if fail is not None and t > fail],
        )

    def grade_took_effect(self, obs: TrapObserver, chk) -> None:
        t_line = obs.line_t(AFTER_S17_LINE)
        prestart = obs.status_t(STATUS_PRESTART_DONE)
        late = [
            r.t_ps
            for r in obs.csr_writes(CSR_PMPCFG0, PMP_CSR_LAST)
            if prestart is not None and r.t_ps >= prestart
        ]
        release_t = min(late, default=None)
        times = self.edit_times(obs)
        chk.ok(
            "FAULT-TOOK-EFFECT",
            t_line is not None
            and all(t is not None and t > t_line for t in times.values())
            and (release_t is None or all(t < release_t for t in times.values() if t)),
            after_line_ps=t_line if t_line is not None else -1,
            edits={hex32(pc): hex32(word) for pc, word in self.edits().items()},
            retired_ps={hex32(pc): t if t is not None else -1 for pc, t in times.items()},
            first_pmp_write_after_prestart_ps=release_t if release_t is not None else -1,
        )

    def grade_csr_report(self, obs: TrapObserver, chk, trap: Retire | None) -> None:
        lines = [line.strip().lower() for t, line in obs.console if trap and t >= trap.t_ps]
        pc_line = f"pc=0x{trap.pc:08x}" if trap is not None else "?"
        tail = lines[lines.index(pc_line) + 1 :] if pc_line in lines else []
        got = {}
        for line in tail:
            m = _CSR_LINE.match(line)
            if m and m.group(1) not in got and (m.group(1) == "mv" or "mv" in got):
                got[m.group(1)] = int(m.group(2), 16)
        mv, ms = got.get("mv"), got.get("ms")
        chk.ok(
            "TRAP-CSR-REPORT",
            mv in (0, self.fault_addr())
            and ms is not None
            and ms & MSTATUS_MPP == MSTATUS_MPP
            and not ms & MSTATUS_MPIE,
            mv=hex32(mv),
            mv_allowed=["0x00000000", hex32(self.fault_addr())],
            ms=hex32(ms),
            mpp=(ms & MSTATUS_MPP) >> 11 if ms is not None else -1,
            mpie=(ms & MSTATUS_MPIE) >> 7 if ms is not None else -1,
        )
        chk.obs("TRAP-TVAL", trace_tval=hex32(obs.tval), mv=hex32(mv))

    def grade_halt_window(self, obs: TrapObserver, chk) -> None:
        park, store = obs.park, obs.verdict_store
        chk.ok(
            "TRAP-WFI",
            park is not None,
            verdict_store_pc=hex32(store.pc if store else None),
            verdict_store_ps=store.t_ps if store else -1,
            wfi_pc=hex32(park.pc if park else None),
            wfi_ps=park.t_ps if park else -1,
        )
        clk_ps = int(round(self.cfg.sys_clk_period_ns * 1000))
        lag = STORE_LAG_MAX_CYCLES
        lo = park.cycle + lag if park else None
        hi = park.cycle + HALT_CYCLES + 2 * lag if park else None
        t_lo = park.t_ps + lag * clk_ps if park else None
        t_hi = park.t_ps + (HALT_CYCLES + 2 * lag) * clk_ps if park else None

        def moved(records: list) -> list:
            return [v for t, v in records if park and t_lo <= t <= t_hi]

        pcs = [r.pc for r in obs.after_trap if park and lo <= r.cycle <= hi]
        span = max(pcs) - min(pcs) if pcs else 0
        chk.ok(
            "TRAP-HALTED",
            park is not None
            and obs.cycle >= hi
            and not obs.truncated
            and span <= HALT_PC_SPAN
            and not moved(obs.status)
            and not moved(obs.verdict)
            and not moved(obs.console),
            window_cycles=f"{lo}..{hi}" if park else "none",
            observed_to_cycle=obs.cycle,
            truncated=obs.truncated,
            retired_in_window=len(pcs),
            pc_span=span,
            pcs=[hex32(p) for p in sorted(set(pcs))[:8]],
            status_changes=[hex32(w) for w in moved(obs.status)],
            verdict_changes=[hex32(w) for w in moved(obs.verdict)],
            console=moved(obs.console)[:4],
        )

    def grade_retire_set(self, obs: TrapObserver, chk) -> None:
        after = obs.after_trap[1:]
        mret = [r for r in after if r.insn == INSN_MRET and not (r.exc or r.interrupt)]
        chk.ok(
            "TRAP-NO-MRET",
            bool(obs.after_trap) and not mret and not obs.truncated,
            mret_pcs=[hex32(r.pc) for r in mret[:4]],
            truncated=obs.truncated,
        )
        spans = function_spans(self.img, TRAP_PATH, callees=False)
        spans |= function_spans(self.img, TRAP_HELPERS, callees=True)
        outside = [r for r in after if not any(lo <= r.pc < hi for lo, hi in spans)]
        chk.ok(
            "TRAP-RETIRE-SET",
            bool(after) and not outside and not obs.truncated,
            retired_after_trap=len(after),
            truncated=obs.truncated,
            functions=sorted({self.img.owner(lo) for lo, _ in spans}),
            outside=[f"{hex32(r.pc)}:{self.img.owner(r.pc)}" for r in outside[:4]],
        )
        entry = after[0].pc if after else None
        chk.ok(
            "TRAP-VECTOR-ENTRY",
            entry == self.img.syms["trap_vector"],
            first_after_trap=hex32(entry),
            trap_vector=hex32(self.img.syms["trap_vector"]),
            trap_vector_early=hex32(self.img.syms.get("trap_vector_early")),
        )
