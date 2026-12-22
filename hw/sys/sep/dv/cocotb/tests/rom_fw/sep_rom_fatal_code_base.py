# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Base of the leaves that grade a Boot ROM fatal halt, and of the demotion-refusal leaves.

rom.adoc, Failure Convergence ([S30]), SEP-ROM-RETRY-050: "Every fatal path in the ROM shall
converge in a single failure routine (`rom_err_fail`) that (a) records the error code in
`bl0_state.error_code`, (b) writes the encoded `ERROR` status to `cold_scratch[1]`,
(c) writes the FAIL verdict (`0xDEADBEEF`) to `cold_scratch[0]`, and (d) parks in `wfi`. The
ROM never silently resets or falls through on failure".

rom.adoc, Encoding: "STATUS_ENCODE(type, value) = (type & 0xFF) << 24 // message type
| (SEP_STATUS_ID) << 16 // 1 = BL0, 2 = BL1 | (value & 0xFFFF) // SEP_MSG_* code".
tbl:status_types: "`ERROR` `0x0F` Fatal; last word before the ROM parks." and "`INFO_EXT`
`0x81` 16-bit payload word following the preceding status".

rom.adoc, Fatal ROM Error Codes: "The ROM core's own codes, listed in `include/errors.h`, keep
the upper half zero, so `rom_err_fail()` also posts them to `cold_scratch[1]` as an ERROR
status".

SEP-ROM-STAT-010: the producer "shall degrade gracefully on an invalid ring (report
`STATUS_REPORTING_INVALID` on the scratch channel; never write outside the window; never disable
reporting on a possibly-transient error)". The bench's ring is invalid, so every ring insert is
followed by that word.

A fatal leaf grades five items of the outcome of its code X (tbl:rom_err) after its fault:

* (1) CHK-FATAL-STATUS: the word 0x0F01 followed by X reaches cold_scratch[1] after the fault, and
  only STATUS_REPORTING_INVALID words follow it there.
  CHK-FATAL-ERROR-WORDS: every other ERROR word of the run is STATUS_REPORTING_INVALID or a
  failure code that tbl:stage_trace lists for the failing stage (``allowed_error_words()``).
* (2) CHK-FATAL-VERDICT: cold_scratch[0] reads 0xDEADBEEF after that word.
* (3) CHK-FATAL-WFI: a wfi retires after the store of the verdict.
  CHK-FATAL-HALT: for HALT_WINDOW clk_i cycles after that store no cold_scratch[0] or
  cold_scratch[1] write other than STATUS_REPORTING_INVALID, no console output, and retired PCs
  that span at most HALT_PC_SPAN bytes. A probe change lags its store, so status words, verdict
  changes and console lines count from the verdict store's own change on the probe.
  CTRL-HALT-WINDOW-LIVE: the record covers the whole window and the window holds retirements.
* (4) CHK-NO-HANDOFF, CHK-NO-PMP-WRITE, CHK-NO-RESET: after the fault no retirement outside the
  Boot ROM, no mret, no PMP CSR write and no retirement of the reset entry.
  CTRL-ITEM4-RECORD-LIVE: the same record holds the cold rule set's PMP CSR writes, the boot's
  reset entry and the park's retirements.
* (5) CHK-FATAL-ERROR-CODE: bl0_state.error_code reads X. ITEM5_ALWAYS grades it, for a failing
  check at or after [S17], which follows [S10]. ITEM5_AFTER_S10 grades it only when a
  BL0_STATE_INIT word precedes the fault on cold_scratch[1] and logs it as OBS otherwise; the
  order of [S10] and [S14] is disputed. ITEM5_OBS logs it as OBS: status-errors.adoc records the
  code only "When `bl0_state` is initialized", and [S10] follows [S04].

Not graded: whether the ERROR word is the literal last cold_scratch[1] word under the bench's
invalid ring; the ``after=`` field of CHK-FATAL-STATUS records the words that follow it. The
halt window is a DV observation parameter, not a contract bound.

SEP_MSG holds the values of the registry that rom.adoc includes and names as the only source of
the numbers (hw/sys/sep/doc/gen/status_values.adoc). A status name is matched on the BL0 id and
the code of any type but INFO_EXT, unless tbl:stage_trace states the type. Stimulus sites come
from the image the run loads (+sep_boot_rom_image) and its symbol list.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env import sep_rv32_asm as asm
from env.sep_chk_log import SepChkLog
from env.sep_rom_observer import Retire, SepRomObserver
from env.sep_rv32_trace_decode import (
    CSR_PMPCFG0,
    INSN_MRET,
    OP_LOAD,
    OP_LUI,
    OP_OP_IMM,
    OP_STORE,
    decode_csr,
    funct3,
    imm_i,
    is_store,
    opcode,
    rd_of,
    rs1_of,
)
from env.sep_seeded_rng import SepSeededRng
from rom_fw.sep_rom_gate_ledger_base import (
    OP_BRANCH,
    PMP_CSR_LAST,
    ROM_HI,
    SCRATCH_STATUS,
    LedgerObserver,
    RomImage,
    sep_rom_gate_ledger_base,
)
from rom_fw.sep_rom_observe_base import ROM_BASE, RUN_PULSE_CYCLES
from rom_fw.sep_rom_stack_top_base import bl0_error_code
from sep_reg_meta import RegBlock, sym

HALT_WINDOW = 20_000
HALT_PC_SPAN = 64
# Retirements kept from the verdict store on: the window, at most one per clock, and the
# post-window steps of the HMAC-timeout leaf.
TAIL_CAP = 4 * HALT_WINDOW
OUTSIDE_CAP = 32
INSN_WFI = 0x1050_0073
VERDICT_FAIL = 0xDEAD_BEEF
SCRATCH_VERDICT = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_0__REG_ADDR")
RESET_ENTRY = ROM_BASE
_WORD = 0xFFFF_FFFF

# tbl:status_types, and SEP_STATUS_ID of BL0.
WARN, ERROR, DEBUG, INFO_EXT = 0x08, 0x0F, 0x80, 0x81
BL0 = 1
# hw/sys/sep/doc/gen/status_values.adoc, the registry rom.adoc includes.
SEP_MSG = {
    "INVALID_MANIFEST_HASH": 0x0013,
    "CHECK_MANIFEST_HASH": 0x004C,
    "RECORD_MEASUREMENT": 0x0051,
    "MANIFEST_VALIDATED": 0x0053,
    "STATUS_REPORTING_INVALID": 0x0079,
    "CRYPTO_INIT_CHECK": 0x0204,
    "DMA_INIT_CHECK": 0x0205,
    "VALIDATE_CHECK": 0x0207,
    "BL0_STATE_INIT": 0x0209,
    "RUNTIME_INIT_OK": 0x0211,
    "MANIFEST_LOAD_START": 0x0212,
    "FUSE_SECRETS_LOCK": 0x021B,
    "FUSE_SECRETS_NOT_LOCKED": 0x021D,
    "HMAC_FIFO_TIMEOUT": 0x022A,
}
SRI = "STATUS_REPORTING_INVALID"

ITEM5_ALWAYS = "always"
ITEM5_AFTER_S10 = "after-s10"
ITEM5_OBS = "obs"

_HMAC = RegBlock("HMAC")
HMAC_INTR_STATE = _HMAC.addr("INTR_STATE")
HMAC_DONE = 1 << _HMAC.field_lsb("INTR_STATE", "hmac_done")
HMAC_STATUS = _HMAC.addr("STATUS")
HMAC_IDLE = 1 << _HMAC.field_lsb("STATUS", "hmac_idle")
HMAC_FIFO_LO = sym("HMAC_MSG_FIFO_MEM_BASE_ADDR")
HMAC_FIFO_HI = HMAC_FIFO_LO + sym("HMAC_MSG_FIFO_MEM_SIZE")
STALL_PORT = "hmac_fifo_drain_stall_i"


def status_word(kind: int, name: str) -> int:
    return (kind << 24) | (BL0 << 16) | SEP_MSG[name]


def fatal_word(code: int) -> int:
    return (ERROR << 24) | (BL0 << 16) | code


def is_msg(word: int | None, name: str) -> bool:
    """word is the BL0 status SEP_MSG[name] of any type but INFO_EXT."""
    return (
        word is not None
        and word >> 24 != INFO_EXT
        and (word >> 16) & 0xFF == BL0
        and word & 0xFFFF == SEP_MSG[name]
    )


def msg_times(statuses, name: str) -> list[int]:
    return [t for t, w in statuses if is_msg(w, name)]


def first_msg_t(statuses, name: str) -> int | None:
    return next(iter(msg_times(statuses, name)), None)


# tbl:stage_trace, [S27]: "`RECORD_MEASUREMENT` → `INFO_EXT` (slot 1)".
SLOT1_WORD = (INFO_EXT << 24) | (BL0 << 16) | 1


def slot1_enrolled_t(statuses) -> int | None:
    """Time of the INFO_EXT slot-1 word that follows a RECORD_MEASUREMENT word."""
    prev = None
    for t, w in statuses:
        if is_msg(w, SRI):
            continue
        if w == SLOT1_WORD and is_msg(prev, "RECORD_MEASUREMENT"):
            return t
        prev = w
    return None


def hx(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


def ps(t: int | float | None) -> int:
    return -1 if t is None else int(t)


# -- the record a fatal leaf grades ----------------------------------------------------------


@dataclass(frozen=True)
class FatalRecord:
    """What items (1), (2), (3) and (5) read; built from the observer, or by hand in a self-test."""

    fault_t: int | None
    statuses: tuple[tuple[int, int], ...]
    verdicts: tuple[tuple[int, int], ...]
    console: tuple[tuple[int, str], ...]
    tail: tuple[Retire, ...]  # every retirement from the first cold_scratch[0] store on
    clk_ps: float
    last_cycle: int
    error_code: int | None


@dataclass(frozen=True)
class Item4Record:
    """What item (4) reads: retirements outside the Boot ROM, SYSTEM retirements (mret and CSR
    writes), retirements of the reset entry, and the park's retirements."""

    outside: tuple[Retire, ...]
    system: tuple[Retire, ...]
    resets: tuple[Retire, ...]
    park: tuple[Retire, ...]


EMPTY_ITEM4 = Item4Record((), (), (), ())


def window_of(rec: FatalRecord) -> list[Retire]:
    """Retirements of the halt window: after the verdict store, within HALT_WINDOW cycles."""
    if not rec.tail:
        return []
    start = rec.tail[0].cycle
    return [r for r in rec.tail[1:] if r.cycle - start <= HALT_WINDOW]


def _pmp_write(r: Retire) -> bool:
    op = decode_csr(r.insn)
    return (
        not (r.exc or r.interrupt)
        and op is not None
        and op.writes
        and CSR_PMPCFG0 <= op.csr <= PMP_CSR_LAST
    )


def grade_fatal(
    chk,
    rec: FatalRecord,
    *,
    code: int,
    allowed: tuple[str, ...],
    item5: str,
    window: list[Retire],
    item4: Item4Record,
) -> None:
    """Grade items (1) to (5) of the fatal outcome with code X = code."""
    word = fatal_word(code)
    fault_t = rec.fault_t

    def after_fault(t: int) -> bool:
        return fault_t is not None and t > fault_t

    status_t = next((t for t, w in rec.statuses if w == word and after_fault(t)), None)
    later = [w for t, w in rec.statuses if status_t is not None and t > status_t]
    chk.ok(
        "FATAL-STATUS",
        status_t is not None and all(is_msg(w, SRI) for w in later),
        word=hx(word),
        fault_ps=ps(fault_t),
        status_ps=ps(status_t),
        after=[hx(w) for w in later[:8]],
    )
    errors = [w for _, w in rec.statuses if w >> 24 == ERROR and w != word]
    unlisted = sorted({w for w in errors if not any(is_msg(w, n) for n in allowed)})
    chk.ok(
        "FATAL-ERROR-WORDS",
        not unlisted,
        allowed=list(allowed),
        error_words=len(errors),
        unlisted=[hx(w) for w in unlisted[:8]],
    )

    verdict_t = next(
        (t for t, v in rec.verdicts if v == VERDICT_FAIL and status_t is not None and t > status_t),
        None,
    )
    final = rec.verdicts[-1][1] if rec.verdicts else None
    chk.ok(
        "FATAL-VERDICT",
        verdict_t is not None and final == VERDICT_FAIL,
        verdict_ps=ps(verdict_t),
        final=hx(final),
    )

    store = rec.tail[0] if rec.tail else None
    wfi = [r for r in window if r.insn == INSN_WFI and not (r.exc or r.interrupt)]
    chk.ok(
        "FATAL-WFI",
        store is not None and bool(wfi),
        verdict_store_pc=hx(store.pc if store else None),
        verdict_store_ps=ps(store.t_ps if store else None),
        wfi_retired=len(wfi),
        wfi_pc=hx(wfi[0].pc if wfi else None),
    )

    own = next(((t, v) for t, v in rec.verdicts if store is not None and t >= store.t_ps), None)
    probe_t = own[0] if own is not None and own[1] == store.mem_data else None
    start_t = probe_t if probe_t is not None else (store.t_ps if store else None)
    end_t = start_t + HALT_WINDOW * rec.clk_ps if store else None

    def in_window(t: int) -> bool:
        return store is not None and start_t < t <= end_t

    writes = [
        r
        for r in window
        if is_store(r.insn)
        and r.mem_addr in (SCRATCH_VERDICT, SCRATCH_STATUS)
        and not (r.mem_addr == SCRATCH_STATUS and is_msg(r.mem_data, SRI))
    ]
    moved = [w for t, w in rec.statuses if in_window(t) and not is_msg(w, SRI)]
    verdict_changes = [v for t, v in rec.verdicts if in_window(t)]
    lines = [line for t, line in rec.console if in_window(t)]
    pcs = [r.pc for r in window]
    span = max(pcs) - min(pcs) if pcs else 0
    chk.ok(
        "FATAL-HALT",
        store is not None
        and not writes
        and not moved
        and not verdict_changes
        and not lines
        and span <= HALT_PC_SPAN,
        window_cycles=HALT_WINDOW,
        scratch_writes=[f"{hx(r.pc)}->{hx(r.mem_addr)}" for r in writes[:4]],
        status_changes=[hx(w) for w in moved[:4]],
        verdict_changes=[hx(v) for v in verdict_changes[:4]],
        console_lines=len(lines),
        pc_span=span,
        pc_lo=hx(min(pcs) if pcs else None),
    )
    chk.ctrl(
        "HALT-WINDOW-LIVE",
        store is not None and bool(window) and rec.last_cycle - store.cycle >= HALT_WINDOW,
        window_retired=len(window),
        recorded_cycles=(rec.last_cycle - store.cycle) if store else -1,
    )

    outside = [r for r in item4.outside if after_fault(r.t_ps)]
    mrets = [
        r
        for r in item4.system
        if r.insn == INSN_MRET and not (r.exc or r.interrupt) and after_fault(r.t_ps)
    ]
    chk.ok(
        "NO-HANDOFF",
        fault_t is not None and not outside and not mrets,
        outside_rom=[hx(r.pc) for r in outside[:4]],
        mret_retired=len(mrets),
    )
    pmp = [r for r in item4.system if _pmp_write(r)]
    pmp_after = [r for r in pmp if after_fault(r.t_ps)]
    chk.ok(
        "NO-PMP-WRITE",
        fault_t is not None and not pmp_after,
        pmp_writes_after_fault=[
            f"{hx(r.pc)}:0x{decode_csr(r.insn).csr:03x}" for r in pmp_after[:4]
        ],
    )
    resets_after = [r for r in item4.resets if after_fault(r.t_ps)]
    chk.ok(
        "NO-RESET",
        fault_t is not None and not resets_after,
        reset_entry=hx(RESET_ENTRY),
        reset_entry_after_fault=[ps(r.t_ps) for r in resets_after[:4]],
    )
    cold = [r for r in pmp if not after_fault(r.t_ps)]
    booted = [r for r in item4.resets if not after_fault(r.t_ps)]
    chk.ctrl(
        "ITEM4-RECORD-LIVE",
        bool(cold) and bool(booted) and bool(item4.park),
        cold_pmp_writes=len(cold),
        boot_reset_entry=len(booted),
        park_retired=len(item4.park),
    )

    s10 = [
        t for t in msg_times(rec.statuses, "BL0_STATE_INIT") if fault_t is not None and t < fault_t
    ]
    if item5 == ITEM5_ALWAYS or (item5 == ITEM5_AFTER_S10 and s10):
        chk.ok(
            "FATAL-ERROR-CODE",
            rec.error_code == code,
            error_code=hx(rec.error_code),
            expect=hx(code),
            bl0_state_init_before_fault=bool(s10),
        )
    else:
        chk.obs(
            "FATAL-ERROR-CODE",
            error_code=hx(rec.error_code),
            bl0_state_init_before_fault=bool(s10),
            graded="0",
        )


# -- observation -----------------------------------------------------------------------------


class _PortWatch(SepRomObserver):
    """Takes the port watch as ``ports``, since LedgerObserver's ``watch`` is its PC set."""

    def __init__(self, test, *, ports: tuple[str, ...] = (), **kwargs) -> None:
        super().__init__(test, watch=ports, **kwargs)


class FatalObserver(LedgerObserver, _PortWatch):
    """LedgerObserver that also keeps the park and every retirement outside the Boot ROM.

    ``tail`` holds every retirement from the first store to cold_scratch[0] on, up to TAIL_CAP;
    ``outside`` the latest OUTSIDE_CAP retirements outside the Boot ROM, so the last one is kept.
    """

    def __init__(self, test, watch: set[int], sample=None, **kwargs) -> None:
        super().__init__(test, watch, sample=sample, **kwargs)
        self.tail: list[Retire] = []
        self.outside: deque[Retire] = deque(maxlen=OUTSIDE_CAP)
        self.first_clock: tuple[int, int] | None = None
        self.last_clock: tuple[int, int] | None = None

    def record(self, t, pc, insn, exc, ecause, interrupt) -> Retire:
        r = super().record(t, pc, insn, exc, ecause, interrupt)
        if self.first_clock is None:
            self.first_clock = (self.cycle, t)
        self.last_clock = (self.cycle, t)
        if not ROM_BASE <= pc < ROM_HI:
            self.outside.append(r)
        if self.tail:
            if len(self.tail) < TAIL_CAP:
                self.tail.append(r)
        elif is_store(insn) and r.mem_addr == SCRATCH_VERDICT and not (exc or interrupt):
            self.tail.append(r)
        return r

    @property
    def clk_ps(self) -> float:
        if self.first_clock is None or self.last_clock is None:
            return 0.0
        (c0, t0), (c1, t1) = self.first_clock, self.last_clock
        return (t1 - t0) / (c1 - c0) if c1 > c0 else 0.0

    def window_done(self) -> bool:
        return bool(self.tail) and self.cycle >= self.tail[0].cycle + HALT_WINDOW + 2


class DemoteMonitor:
    """Every change of the DEMOTE probes, (t_ps, state_1, lock_1, state_2, lock_2), and the time
    of every sample with an unknown bit.

    Each state probe carries the differential rails {~demote, demote}. The monitor starts after
    the first retirement, so an unknown bit is a defect of the record, not a reset value.
    """

    def __init__(self, test) -> None:
        self._test = test
        self.changes: list[tuple[int, int, int, int, int]] = []
        self.unknown: list[int] = []
        self._task = None

    def start(self) -> DemoteMonitor:
        self._task = cocotb.start_soon(self._run())
        return self

    def sample(self) -> tuple[int, int, int, int] | None:
        dut, rd = cocotb.top, self._test.rd
        try:
            return (
                rd(dut.lcc_demote_state_1_probe_o),
                rd(dut.lcc_demote_lock_1_probe_o),
                rd(dut.lcc_demote_state_2_probe_o),
                rd(dut.lcc_demote_lock_2_probe_o),
            )
        except AssertionError:
            return None

    def record(self, t_ps: int) -> None:
        cur = self.sample()
        if cur is None:
            self.unknown.append(t_ps)
        elif not self.changes or cur != self.changes[-1][1:]:
            self.changes.append((t_ps, *cur))

    async def _run(self) -> None:
        while True:
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            self.record(int(get_sim_time("ps")))


def grade_demote(chk, mon: DemoteMonitor) -> None:
    """The DEMOTE_1 history of a refused primary and a booting backup."""
    changes = mon.changes
    demoted = [(t, s) for t, s, *_ in changes if demote_of(s) != 0]
    chk.ok(
        "NO-DEMOTION",
        bool(changes) and not demoted and not mon.unknown,
        samples=len(changes),
        demote_1_not_zero=[f"{t}:0b{s:02b}" for t, s in demoted[:4]],
        unknown_ps=mon.unknown[:4],
    )
    end = changes[-1] if changes else None
    chk.ok(
        "DEMOTE1-END-STATE",
        end is not None and demote_of(end[1]) == 0 and end[2] == 1,
        demote_1=f"0b{end[1]:02b}" if end else "none",
        lock_1=end[2] if end else -1,
    )
    chk.ctrl(
        "DEMOTE-TAP-LIVE",
        bool(changes) and changes[0][1:] == (0b10, 0, 0b10, 0) and len(changes) >= 2,
        first=[f"0b{v:02b}" for v in changes[0][1:]] if changes else [],
        changes=len(changes),
    )
    if end is not None:
        chk.info("DEMOTE2-END", demote_2=f"0b{end[3]:02b}", lock_2=end[4])


def demote_of(rails: int) -> int | None:
    """demote from the rails {~demote, demote}; None for rails that are not complementary."""
    return {0b10: 0, 0b01: 1}.get(rails)


# -- stimulus sites in the loaded image ------------------------------------------------------


@dataclass(frozen=True)
class RuntimeInitSites:
    """The reset stub's C-runtime set-up and the runtime check of rom_main ([S04])."""

    copy_store: int  # store of the .data copy loop
    clear_store: int  # store of the .bss clear loop
    init_ok: int  # the stub's RUNTIME_INIT_OK store to cold_scratch[1]
    data_load: int  # rom_main's load of g_data_init
    bss_load: int  # rom_main's load of g_bss_zero


def runtime_init_sites(img: RomImage) -> RuntimeInitSites:
    calls = img.calls("rom_main")
    assert len(calls) == 1, f"rom_main is called from {[hex(c) for c in calls]}"
    lo, _ = img.func(img.owner(calls[0]))
    stub = img.scan_range(lo, calls[0])
    data, bss = img.syms["g_data_init"], img.syms["g_bss_zero"]
    load_src = img.syms["__data_load_start"] + data - img.syms["__data_start"]
    src = [i.pc for i in stub if opcode(i.word) == OP_LOAD and i.mem == load_src]
    assert len(src) == 1, f"the .data copy loads 0x{load_src:08x} at {[hex(p) for p in src]}"
    copy = [i.pc for i in stub if i.pc > src[0] and opcode(i.word) == OP_STORE and i.mem == data]
    clear = [i.pc for i in stub if opcode(i.word) == OP_STORE and i.mem == bss and i.value == 0]
    ok_word = status_word(DEBUG, "RUNTIME_INIT_OK")
    init_ok = [
        i.pc
        for i in stub
        if opcode(i.word) == OP_STORE and i.mem == SCRATCH_STATUS and i.value == ok_word
    ]
    main = img.scan("rom_main")
    loads = {
        a: [i.pc for i in main if opcode(i.word) == OP_LOAD and i.mem == a] for a in (data, bss)
    }
    assert copy and len(clear) == 1 and len(init_ok) == 1, (
        f"stub sites: copy {copy}, clear {clear}, RUNTIME_INIT_OK {init_ok}"
    )
    assert all(len(v) == 1 for v in loads.values()), f"rom_main sentinel loads: {loads}"
    return RuntimeInitSites(copy[0], clear[0], init_ok[0], loads[data][0], loads[bss][0])


@dataclass(frozen=True)
class HmacWait:
    """The HMAC completion wait: its entry, its INTR_STATE and STATUS reads and its poll bound."""

    entry: int
    intr_load: int
    reg: int  # destination register of the INTR_STATE read
    status_load: int
    status_reg: int
    bound_lui: int
    bound_addi: int
    bound_reg: int
    bound: int  # the bound the loaded image sets


def hmac_wait(img: RomImage) -> HmacWait:
    name = "wait_for_completion"
    lo, hi = img.func(name)
    body = img.scan_range(lo, hi)
    loads = [i for i in body if opcode(i.word) == OP_LOAD and i.mem == HMAC_INTR_STATE]
    assert len(loads) == 1, f"{name} reads INTR_STATE at {[hex(i.pc) for i in loads]}"
    status = [i for i in body if opcode(i.word) == OP_LOAD and i.mem == HMAC_STATUS]
    assert len(status) == 1, f"{name} reads STATUS at {[hex(i.pc) for i in status]}"
    # The poll loop's back edge returns to the INTR_STATE read.
    back = [i for i in body if opcode(i.word) == OP_BRANCH and i.target == loads[0].pc]
    assert len(back) == 1, f"{name} branches to its INTR_STATE read at {[hex(i.pc) for i in back]}"
    reg = rs1_of(back[0].word)
    head = [i for i in body if i.pc < back[0].target and rd_of(i.word) == reg]
    lui = [i for i in head if opcode(i.word) == OP_LUI]
    addi = [
        i
        for i in head
        if opcode(i.word) == OP_OP_IMM and funct3(i.word) == 0 and rs1_of(i.word) == reg
    ]
    assert len(lui) == 1 and len(addi) == 1, f"{name}: bound set-up {lui} {addi}"
    bound = wait_bound(lui[0].word, addi[0].word)
    return HmacWait(
        lo,
        loads[0].pc,
        rd_of(loads[0].word),
        status[0].pc,
        rd_of(status[0].word),
        lui[0].pc,
        addi[0].pc,
        reg,
        bound,
    )


def wait_ends(reads, lo: int, hi: int | None) -> list[int]:
    """Times in (lo, hi) of the completion wait's reads that end it: hmac_done or hmac_idle set.

    ``reads`` holds (time, value, bit) for each INTR_STATE read (bit HMAC_DONE) and STATUS read
    (bit HMAC_IDLE) of the wait.
    """
    return [
        t for t, v, bit in reads if v is not None and v & bit and t > lo and (hi is None or t < hi)
    ]


def log_fifo_timeout(chk, statuses, after: int | None) -> None:
    """OBS of the HMAC_FIFO_TIMEOUT words after ``after``, a disputed report of a stalled engine."""
    words = [
        (t, w)
        for t, w in statuses
        if after is not None and t > after and is_msg(w, "HMAC_FIFO_TIMEOUT")
    ]
    chk.obs(
        "HMAC-FIFO-TIMEOUT",
        words=[hx(w) for _, w in words[:4]],
        count=len(words),
        first_ps=ps(words[0][0] if words else None),
    )


def wait_bound(lui: int, addi: int) -> int:
    """The constant a lui/addi pair loads."""
    return ((lui & 0xFFFF_F000) + imm_i(addi)) & _WORD


def rom_read32(addr: int) -> int:
    """The 32-bit word at addr as the Boot ROM macro holds it now."""
    off = addr - ROM_BASE
    word = int(cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem[off // 8].value)
    return (word >> (32 * (off // 4 % 2))) & _WORD


def image_bytes(img: RomImage, lo: int, hi: int) -> bytes:
    blob = bytearray()
    for i in range((lo - ROM_BASE) // 8, (hi - ROM_BASE + 7) // 8):
        blob += img.words.get(i, 0).to_bytes(8, "little")
    off = (lo - ROM_BASE) % 8
    return bytes(blob[off : off + hi - lo])


def find_all(img: RomImage, needle: bytes) -> list[int]:
    blob = image_bytes(img, ROM_BASE, ROM_BASE + 8 * (max(img.words) + 1))
    out, at = [], blob.find(needle)
    while at >= 0:
        out.append(ROM_BASE + at)
        at = blob.find(needle, at + 1)
    return out


# -- the fatal base --------------------------------------------------------------------------


class sep_rom_fatal_code_base(sep_rom_gate_ledger_base):
    """Bring-up, observation and fatal grading for the leaves of one ROM fatal code.

    A leaf sets ``code`` (tbl:rom_err) and ``item5``, applies its fault in ``inject()``, grades
    its fault-took-effect check and positive control in ``grade()``, and calls
    ``grade_fatal(obs, chk, fault_t)`` with the time its defect entered the state the ROM checks.
    """

    code: int = 0
    item5: str = ITEM5_ALWAYS
    max_run_cycles = 4_000_000
    observer_kwargs = {**sep_rom_gate_ledger_base.observer_kwargs, "ports": (STALL_PORT,)}

    # -- hooks a leaf or a control overrides -----------------------------------------------

    def allowed_error_words(self) -> tuple[str, ...]:
        """ERROR words other than the fatal word that the failing stage may report."""
        return (SRI,)

    def window_retires(self, rec: FatalRecord) -> list[Retire]:
        return window_of(rec)

    def item4_record(self, obs: FatalObserver) -> Item4Record:
        return Item4Record(
            outside=tuple(obs.outside),
            system=tuple(r for r in obs.retires if decode_csr(r.insn) or r.insn == INSN_MRET),
            resets=tuple(obs.at(RESET_ENTRY)),
            park=tuple(obs.tail),
        )

    # -- set-up ----------------------------------------------------------------------------

    @property
    def wait(self) -> HmacWait:
        if not hasattr(self, "_wait"):
            self._wait = hmac_wait(self.img)
        return self._wait

    @property
    def sites(self) -> RuntimeInitSites:
        if not hasattr(self, "_sites"):
            self._sites = runtime_init_sites(self.img)
        return self._sites

    def watch_set(self) -> set[int]:
        w = self.wait
        return super().watch_set() | {RESET_ENTRY, w.entry, w.intr_load, w.status_load}

    def sample_regs(self) -> dict[int, tuple[int, ...]]:
        w = self.wait
        return super().sample_regs() | {w.intr_load: (w.reg,), w.status_load: (w.status_reg,)}

    def done(self, obs: FatalObserver) -> bool:
        return obs.window_done()

    async def run_scenario(self) -> None:
        self.chk = SepChkLog(self, self.get_type_name(), self.random_seed())
        rom_hex = cocotb.plusargs.get("sep_boot_rom_image")
        self.img = RomImage(rom_hex)
        self.log_image_identity("boot_rom", rom_hex)
        self.write_efuse_image(self.build_efuse_image())
        self.obs = FatalObserver(
            self, self.watch_set(), sample=self.sample_regs(), **self.observer_kwargs
        ).start()
        stim = cocotb.start_soon(self.inject(self.obs))
        await self.bring_up_cpu_boot(ROM_BASE >> 1, run_pulse_cycles=RUN_PULSE_CYCLES)
        reached = await self.obs.run_until(self.done, self.max_run_cycles)
        stim.cancel()
        await self.obs.stop()
        await self.before_grade(self.obs)
        self.chk.ctrl("RUN-REACHED", reached, cycles=self.obs.cycle, retired=self.obs.retired)
        self.grade(self.obs, self.chk)
        self.chk.finish()

    # -- stimulus helpers ------------------------------------------------------------------

    @property
    def rng(self) -> SepSeededRng:
        """The leaf's seeded choices; each leaf logs what it drew."""
        if not hasattr(self, "_rng"):
            self._rng = SepSeededRng(self.random_seed())
        return self._rng

    async def patch_word(self, addr: int, xor: int) -> tuple[int, int, int]:
        """XOR ``xor`` into the ROM word at addr; (before, after, time) as the macro holds it."""
        before = rom_read32(addr)
        await self.patch({addr: before ^ xor})
        return before, rom_read32(addr), int(get_sim_time("ps"))

    async def wait_status(self, obs: FatalObserver, name: str, after: int = -1) -> int:
        """Time of the first status SEP_MSG[name] on cold_scratch[1] after ``after``."""
        while True:
            t = next((t for t, w in obs.status if t > after and is_msg(w, name)), None)
            if t is not None:
                return t
            await RisingEdge(cocotb.top.clk_i)

    async def set_stall(self, level: int) -> None:
        getattr(cocotb.top, STALL_PORT).value = level
        self.chk.info("HMAC-DRAIN-STALL", level=level, at_ps=int(get_sim_time("ps")))

    @property
    def stall_log(self) -> list[tuple[int, int]]:
        """(time, level) of each change of the stall input as the observer samples it."""
        return list(self.obs.watched.get(STALL_PORT, ()))

    def bound_edits(self, bound: int) -> dict[int, int]:
        """The completion wait's poll bound set to ``bound`` in the loaded image."""
        w = self.wait
        hi, lo = asm._hi_lo(bound)
        return {
            w.bound_lui: asm.lui(w.bound_reg, hi),
            w.bound_addi: asm.addi(w.bound_reg, w.bound_reg, lo),
        }

    # -- grading helpers -------------------------------------------------------------------

    def wait_reads(self, obs: FatalObserver, after: int) -> list[tuple[int, int | None, int]]:
        """(time, value, bit) of each INTR_STATE and STATUS read of the completion wait after
        ``after``; the bit, hmac_done or hmac_idle, ends the wait when it reads set."""
        w = self.wait
        bits = {w.intr_load: (w.reg, HMAC_DONE), w.status_load: (w.status_reg, HMAC_IDLE)}
        return [
            (r.t_ps, regs.get(bits[r.pc][0]), bits[r.pc][1])
            for r, regs in obs.samples
            if r.pc in bits and r.t_ps > after
        ]

    def completions(self, obs: FatalObserver, lo: int, hi: int | None) -> list[int]:
        """Times in (lo, hi) of the reads that ended the completion wait."""
        return wait_ends(self.wait_reads(obs, lo), lo, hi)

    def fifo_writes(self, obs: FatalObserver, after: int) -> list[Retire]:
        """Stores to the HMAC message FIFO window that retired after ``after``."""
        return [
            r
            for r in obs.retires
            if r.t_ps > after
            and is_store(r.insn)
            and r.mem_addr is not None
            and HMAC_FIFO_LO <= r.mem_addr < HMAC_FIFO_HI
        ]

    def stall_level_at(self, t: int) -> int:
        level = 0
        for at, v in self.stall_log:
            if at <= t:
                level = v
        return level

    def stall_drops(self, lo: int, hi: int | None = None) -> list[int]:
        return [at for at, v in self.stall_log if v == 0 and lo < at and (hi is None or at < hi)]

    def fatal_record(self, obs: FatalObserver, fault_t: int | None) -> FatalRecord:
        return FatalRecord(
            fault_t=fault_t,
            statuses=tuple(obs.status),
            verdicts=tuple(obs.verdict),
            console=tuple(obs.console),
            tail=tuple(obs.tail),
            clk_ps=obs.clk_ps,
            last_cycle=obs.cycle,
            error_code=bl0_error_code(),
        )

    def fatal_t(self, obs: FatalObserver) -> int | None:
        return obs.status_t(fatal_word(self.code))

    def grade_fatal(self, obs: FatalObserver, chk, fault_t: int | None) -> None:
        rec = self.fatal_record(obs, fault_t)
        grade_fatal(
            chk,
            rec,
            code=self.code,
            allowed=self.allowed_error_words(),
            item5=self.item5,
            window=self.window_retires(rec),
            item4=self.item4_record(obs),
        )


# -- the demotion-refusal base ---------------------------------------------------------------


class sep_rom_demotion_refusal_base(sep_rom_gate_ledger_base):
    """SPI boot of two slots: a primary that carries a demotion directive and fails one
    validation step, and a backup that carries none.

    rom.adoc SEP-ROM-DEM-010: "Demotion directives shall be honored only from a *validated*
    manifest (manifest hash always; plus signature when secure boot is active)."
    SEP-ROM-DEM-030: "If bit 0 is clear, the ROM shall write `DEMOTE_1` with `demote = 0,
    lock = 1`, closing the register in the non-demoted state — *unless* the manifest states a
    BL2 demotion request, meaning `BL2_DEMOTION_VALID` **and** `BL2_DEMOTION_ENABLE` (bits 3:2)
    are both set."
    SEP-ROM-RETRY-010: "with the strap clear, primary (`0x1000`) then backup (`0x41000`)".

    The leaf stages the primary in ``stage()`` and grades its refusal step in ``grade_refusal()``;
    the base grades the staged directive, the backup boot and the DEMOTE_1 history.
    """

    efuse_from_preload = True
    max_run_cycles = 9_000_000
    preload = ""  # file name of the eFuse preload the testlist entry passes
    sboot_dis = 0  # the SBOOT_DIS value that preload burns

    def build_efuse_image(self):
        from env.sep_efuse_image import SBOOT_DIS_MASK

        image = super().build_efuse_image()
        path = str(cocotb.plusargs.get("sep_efuse_preload") or "")
        sboot = image.field_int("SBOOT_DIS") & SBOOT_DIS_MASK
        self.chk.ctrl(
            "EFUSE-STIMULUS",
            path.endswith("/" + self.preload) and sboot == self.sboot_dis,
            preload=path,
            lc_raw=f"0x{image.lc_raw():x}",
            sboot_dis=sboot,
        )
        return image

    def stage(self, buf: bytearray) -> None:
        raise NotImplementedError

    def check_staged(self, chk, shipped: bytes, buf: bytes) -> None:
        raise NotImplementedError

    def grade_refusal(self, obs, chk, attempts: list[list[tuple[int, int]]]) -> None:
        raise NotImplementedError

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        from env import sep_manifest_mutate as mm

        shipped = bytes(buf)
        for slot in ("primary", "backup"):
            mm.verify_layout(buf, slot)
        self.stage(buf)
        self._directives = {s: mm.demotion_control(buf, s) for s in ("primary", "backup")}
        for slot in ("primary", "backup"):
            self.chk.info(f"STAGED-{slot.upper()}", manifest=mm.describe(buf, slot))
        self.check_staged(self.chk, shipped, bytes(buf))
        return buf

    @staticmethod
    def staged_outside(shipped: bytes, buf: bytes) -> list[int]:
        """Flash offsets the staging changed outside the primary's demotion and hash fields."""
        from env import sep_manifest_mutate as mm

        base = mm.slot_base("primary")
        fields = (
            range(base + mm.OFF_DEMOTION_CONTROL, base + mm.OFF_DEMOTION_CONTROL + 2),
            range(base + mm.OFF_MANIFEST_HASH, base + mm.OFF_MANIFEST_HASH + mm.HASH_FIELD_SIZE),
        )
        return [
            i
            for i, (a, b) in enumerate(zip(shipped, buf, strict=True))
            if a != b and not any(i in f for f in fields)
        ]

    async def inject(self, obs) -> None:
        while not obs.retired:
            await RisingEdge(cocotb.top.clk_i)
        self.demote = DemoteMonitor(self).start()

    def attempts(self, obs) -> list[list[tuple[int, int]]]:
        """cold_scratch[1] words of each slot attempt, each opened by MANIFEST_LOAD_START."""
        out: list[list[tuple[int, int]]] = []
        for t, w in obs.status:
            if is_msg(w, "MANIFEST_LOAD_START"):
                out.append([])
            if out:
                out[-1].append((t, w))
        return out

    def grade(self, obs, chk) -> None:
        from env import sep_manifest_mutate as mm

        bits = mm.DEMOTION_BITS
        prim, back = self._directives["primary"], self._directives["backup"]
        bl1 = (1 << bits["BL1_DEMOTION_VALID"]) | (1 << bits["BL1_DEMOTION_ENABLE"])
        bl2 = (1 << bits["BL2_DEMOTION_VALID"]) | (1 << bits["BL2_DEMOTION_ENABLE"])
        chk.ok(
            "STAGED-DIRECTIVE",
            prim & bl1 == bl1 and back & bl1 == 0 and back & bl2 != bl2,
            primary=f"0x{prim:04x}",
            backup=f"0x{back:04x}",
        )

        attempts = self.attempts(obs)
        chk.info(
            "ATTEMPTS",
            words=[[hx(w) for _, w in a if not is_msg(w, SRI)][:12] for a in attempts],
        )
        self.grade_refusal(obs, chk, attempts)

        backup = attempts[1] if len(attempts) > 1 else []
        validated = [t for t, w in backup if is_msg(w, "MANIFEST_VALIDATED")]
        chk.ok(
            "BACKUP-BOOTED",
            len(attempts) == 2 and bool(validated) and obs.verdict_pass() is True,
            attempts=len(attempts),
            backup_validated_ps=ps(validated[0] if validated else None),
            verdict=hx(obs.verdict[-1][1] if obs.verdict else None),
        )

        grade_demote(chk, self.demote)
