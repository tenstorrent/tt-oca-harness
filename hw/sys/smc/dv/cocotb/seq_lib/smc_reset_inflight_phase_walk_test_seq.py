# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every reset kind asserted in every phase of every in-flight operation, one pass per cell.

Specs: hw/sys/smc/doc/clk_rst.adoc (Reset Architecture; Power-Good and Cold Reset; Primary and
Warm Reset), hw/sys/smc/regs/blocks/reset_unit/reset_unit.rdl, cpu_ctrl/cpu_ctrl.rdl,
misc_wrap/misc_wrap.rdl and scratch/scratch.rdl.

`smc_reset_mid_transaction_rand_test_seq` draws the reset kind, the operation and the assertion
cycle. This sequence walks them: the cool pin, the FLR cool reset and the cold reset against an SPM
burst write, an SPM burst read, a DMA copy and a zeroer job, and the SEP watchdog against the two
engines, each before the address handshake, in the data phase and awaiting the response; plus the
SPM bursts whose response returned before the assertion, for the three kinds the watchdog is not
one of. The watchdog never meets an SPM operation: a watchdog warm reset with an SPM access in
flight leaves the cluster boundary unanswering until a primary reset.

The bench holds the operation in its phase by withholding a handshake it owns, so the phase does
not depend on a cycle count: READY or the response of the SYS_OUT responder for an engine, WVALID,
BREADY or RREADY of the SEP_IN manager for an SPM burst. The data phase of a read or a write is held
after its first accepted beat. An SPM address is held off by register
accesses of the same AXI ID whose responses the manager does not take: the fabric bounds the
transactions of one ID, so the next address waits. The withheld handshake is given back once the
primary or the warm reset is low. `_PhaseTracker` follows the handshakes and freezes when a reset
source falls; every pass requires the frozen operation and phase to be the cell's.

Each pass runs the drawn leaf's checkers, then starts an operation of the same kind and requires it
to do what its registers ask. After a primary reset that is the interrupted operation started again.
The watchdog does not reset the engines, so there it is a second job after the interrupted one. No
data the interrupted operation can have left satisfies the compare: an SPM burst is written again
with every bit inverted, since the SPM keeps its contents through a reset, and an engine's
destination is filled with other data first.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, with_timeout
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp

from ._one_shot import _OneShot
from .smc_addr_map import SPM_MEMORY_BASE, SPM_MEMORY_SIZE, smc_indexed_addr
from .smc_dma_sanity_test_seq import DMA_CTRL_DONE_0
from .smc_reset_mid_transaction_rand_test_seq import (
    DMA_LENGTH,
    FUSE_SENSE_BOUND,
    OP_JOIN_NS,
    SPM_BEATS,
    SPM_OPS,
    SPM_WINDOW,
    STEPS,
    WINDOW,
    ZEROER_SIZE,
    _Pass,
    _pattern,
    _SepInWatch,
    smc_reset_mid_transaction_rand_test_seq,
)

BEFORE, DATA, AWAITING, COMPLETED = "before", "data", "awaiting", "completed"
PHASES = (BEFORE, DATA, AWAITING)
PRIMARY_WALK = ("COOL", "FLR", "COLD")
ENGINE_OPS = ("DMA", "ZEROER")

# The walk draws no scenario: this constant fixes the register patterns, holds and FLR counters.
PATTERN_SEED = 0x4E5F

# One write burst of the zeroer (256 beats of 8 bytes). A longer job puts its next burst's address
# out while the responses are withheld, and so never leaves the data phase.
ZEROER_ONE_BURST = 0x800

# Passes share eight address slots; no two adjacent passes use the same one.
ADDR_SLOTS = 8
FILL_ADDR = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", 1)
FILL_ID = 5
FILL_OFFERED = 64
# clk_smc_i rises
STALL_RISES = 64
PHASE_STABLE = 32
PHASE_BOUND = 8_192
RELEASE_PAUSE_BOUND = 4_096
ENGINE_DONE_BOUND = 20_000
RERUN = "CHK-RMT-OP-RERUN"


def walk_cells() -> list[tuple[str, str, str]]:
    """(kind, operation, phase) of every pass.

    A watchdog pass is followed by a primary-reset pass, so nothing an interrupted engine left in
    the fabric reaches a second watchdog pass.
    """
    primary = [(k, op, ph) for op in SPM_OPS + ENGINE_OPS for ph in PHASES for k in PRIMARY_WALK]
    primary += [(k, op, COMPLETED) for op in SPM_OPS for k in PRIMARY_WALK]
    cells = []
    for op in ENGINE_OPS:
        for ph in PHASES:
            cells += [("WDT", op, ph), primary.pop(0)]
    return cells + primary


class _PhaseTracker:
    """Operation in flight and its phase, from the SEP_IN and SYS_OUT handshakes.

    Read at every `clk_smc_i` rise. `snap` is the state at the last rise at which the four reset
    sources, the primary reset and the warm reset were all high.
    """

    def __init__(self) -> None:
        self.snap: tuple[str, str] | None = None
        self.frozen = False
        self.stable = 0
        self.addr_pending = False
        self.sep_aw = self.sep_ar = 0
        self.stall_aw = self.stall_ar = 0
        self.on_first_r = self.on_first_w = self.on_first_out_w = None
        self.sep_w = self.out_w = 0
        self._clear()

    def _clear(self) -> None:
        self.wr_act = self.wr_wdone = self.wr_cmpl = False
        self.rd_act = self.rd_beat = self.rd_cmpl = False
        self.out_ar = self.out_w_owed = self.out_b = 0
        self.out_r_mid = self.out_w_mid = False

    @staticmethod
    def _bit(sig) -> bool:
        value = sig.value
        return value.is_resolvable and int(value) == 1

    @staticmethod
    def _in_spm(sig) -> bool:
        value = sig.value
        return value.is_resolvable and (
            SPM_MEMORY_BASE <= int(value) < SPM_MEMORY_BASE + SPM_MEMORY_SIZE
        )

    def _step_spm(self, dut) -> tuple[bool, bool]:
        bit = self._bit
        aw_v, ar_v = bit(dut.s_axi_awvalid), bit(dut.s_axi_arvalid)
        aw_acc = aw_v and bit(dut.s_axi_awready)
        ar_acc = ar_v and bit(dut.s_axi_arready)
        self.sep_aw += aw_acc
        self.sep_ar += ar_acc
        self.stall_aw = self.stall_aw + 1 if aw_v and not aw_acc else 0
        self.stall_ar = self.stall_ar + 1 if ar_v and not ar_acc else 0
        aw_pend = aw_v and self._in_spm(dut.s_axi_awaddr)
        ar_pend = ar_v and self._in_spm(dut.s_axi_araddr)
        w_acc = bit(dut.s_axi_wvalid) and bit(dut.s_axi_wready)
        w_last = w_acc and bit(dut.s_axi_wlast)
        self.sep_w += w_acc
        if w_acc and self.on_first_w is not None:
            self.on_first_w()
            self.on_first_w = None
        if self.wr_act and bit(dut.s_axi_bvalid) and bit(dut.s_axi_bready):
            self.wr_act, self.wr_wdone, self.wr_cmpl = False, False, True
        elif w_last and (self.wr_act or aw_pend):
            self.wr_wdone = True
        if aw_pend:
            self.wr_cmpl = False
            self.wr_act = self.wr_act or aw_acc
        if self.rd_act and bit(dut.s_axi_rvalid) and bit(dut.s_axi_rready):
            if not self.rd_beat and self.on_first_r is not None:
                self.on_first_r()
            self.rd_beat = True
            if bit(dut.s_axi_rlast):
                self.rd_act, self.rd_beat, self.rd_cmpl = False, False, True
        if ar_pend:
            self.rd_cmpl = False
            if ar_acc:
                self.rd_act, self.rd_beat = True, False
        return aw_pend, ar_pend

    def _step_out(self, ifc) -> None:
        bit = self._bit
        aw_v, ar_v = bit(ifc.awvalid), bit(ifc.arvalid)
        aw_acc = aw_v and bit(ifc.awready)
        ar_acc = ar_v and bit(ifc.arready)
        self.addr_pending = (aw_v and not aw_acc) or (ar_v and not ar_acc)
        w_acc = bit(ifc.wvalid) and bit(ifc.wready)
        w_last = w_acc and bit(ifc.wlast)
        self.out_w += w_acc
        if w_acc and self.on_first_out_w is not None:
            self.on_first_out_w()
            self.on_first_out_w = None
        r_acc = bit(ifc.rvalid) and bit(ifc.rready)
        r_last = r_acc and bit(ifc.rlast)
        b_acc = bit(ifc.bvalid) and bit(ifc.bready)
        self.out_ar = max(self.out_ar + ar_acc - r_last, 0)
        self.out_w_owed = max(self.out_w_owed + aw_acc - w_last, 0)
        self.out_b = max(self.out_b + w_last - b_acc, 0)
        if r_acc:
            self.out_r_mid = not r_last
        if w_acc:
            self.out_w_mid = not w_last

    def _now(self, dut, aw_pend: bool, ar_pend: bool) -> tuple[str, str] | None:
        if self.wr_act:
            return "SPM_WRITE", AWAITING if self.wr_wdone else DATA
        if aw_pend:
            return "SPM_WRITE", BEFORE
        if self.rd_act:
            return "SPM_READ", DATA if self.rd_beat else AWAITING
        if ar_pend:
            return "SPM_READ", BEFORE
        for op, busy in (("DMA", dut.tb_dma_busy), ("ZEROER", dut.tb_zeroer_busy)):
            if self._bit(busy):
                if self.out_w_mid or self.out_w_owed or self.out_r_mid:
                    return op, DATA
                return op, AWAITING if self.out_ar or self.out_b else BEFORE
        if self.wr_cmpl:
            return "SPM_WRITE", COMPLETED
        if self.rd_cmpl:
            return "SPM_READ", COMPLETED
        return None

    def text(self) -> str:
        return (
            f"now {self.snap} for {self.stable} rises; SEP_IN AW/AR accepted "
            f"{self.sep_aw}/{self.sep_ar}, W beats accepted {self.sep_w}, stalled {self.stall_aw}/{self.stall_ar}; SYS_OUT read "
            f"bursts {self.out_ar}, write beats accepted {self.out_w}, write data owed {self.out_w_owed}, responses owed "
            f"{self.out_b}, address pending {self.addr_pending}"
        )

    async def run(self) -> None:
        dut = cocotb.top
        sources = (
            dut.rst_cold_ni,
            dut.rst_cool_ni,
            dut.tb_rst_cool_from_flr,
            dut.tb_sep_wdt_reset_n,
        )
        resets = (dut.rst_primary_smc_clk_no, dut.tb_rst_warm_smc_clk_n)
        while True:
            await RisingEdge(dut.clk_smc_i)
            await ReadOnly()
            if not all(self._bit(s) for s in sources + resets):
                self.frozen = True
                return
            pend = self._step_spm(dut)
            self._step_out(dut.u_output_axi_if)
            now = self._now(dut, *pend)
            self.stable = self.stable + 1 if now == self.snap else 0
            self.snap = now


class smc_reset_inflight_phase_walk_test_seq(smc_reset_mid_transaction_rand_test_seq):
    """One pass per reset kind, operation and phase, each held in its phase to the assertion."""

    def __init__(self, name: str = "smc_reset_inflight_phase_walk_test_seq") -> None:
        super().__init__(name, seed=PATTERN_SEED)
        self.cells = walk_cells()
        self.phase: dict[int, str] = {}
        self.fill: dict[str, int] = {}
        self.tracker: _PhaseTracker | None = None
        self.held: list = []
        self.seen: list[tuple[str, str, str]] = []
        self.write_beats: dict[int, int] = {}
        self.texts[RERUN] = []

    # -- draw -------------------------------------------------------------

    def _draw(self) -> None:
        for n, (kind, op, phase) in enumerate(self.cells):
            p = self._draw_pass(n, kind, (op,))
            p.delay = 1
            self.passes.append(p)
            self.phase[n] = phase
        cocotb.log.info(
            "WALK: %d passes: %s",
            len(self.passes),
            "; ".join(f"{self._draw_text(p)} phase={self.phase[p.index]}" for p in self.passes),
        )

    def _base(self, p: _Pass) -> int:
        return WINDOW + (p.index % ADDR_SLOTS) * 0x8000

    @staticmethod
    def _spm_addr(p: _Pass) -> int:
        return SPM_WINDOW + (p.index % ADDR_SLOTS) * 0x100

    # -- holds ------------------------------------------------------------

    def _sep_in(self, channel: str):
        return self.env.sys_axi_agent.driver.axi.driver.channels[channel]

    def _hold(self, *channels) -> None:
        for chan in channels:
            chan.pause = True
            self.held.append(chan)

    def _unhold(self) -> None:
        for chan in self.held:
            chan.pause = False
        self.held.clear()

    def _spm_item(self, name: str, op: SmcSysAxiOp, p: _Pass, again: bool = False) -> SmcSysAxiItem:
        item = SmcSysAxiItem(name)
        item.op, item.addr, item.length, item.beats = op, self._spm_addr(p), 8, SPM_BEATS
        item.wdata = int.from_bytes(self._spm_bytes(p, again), "little")
        return item

    def _spm_bytes(self, p: _Pass, again: bool = False) -> bytes:
        """The burst's data; `again` inverts it for the burst after the reset."""
        addr = self._spm_addr(p)
        flip = (p.index & 0xFF) ^ (0xFF if again else 0)
        return bytes(_pattern(addr + i) ^ flip for i in range(8 * SPM_BEATS))

    @staticmethod
    def _fill_items(op: SmcSysAxiOp, count: int) -> list[SmcSysAxiItem]:
        items = []
        for n in range(count):
            item = SmcSysAxiItem(f"fill_{op.value}_{n}")
            item.op, item.addr, item.length, item.axi_id = op, FILL_ADDR, 8, FILL_ID
            items.append(item)
        return items

    def _start_group(self, name: str, items: list[SmcSysAxiItem]):
        group = SmcSysAxiGroupItem(name, items)
        return cocotb.start_soon(
            _OneShot(group, f"{name}_os").start(self.env.sys_axi_agent.sequencer)
        )

    def _track(self) -> _PhaseTracker:
        self.tracker = _PhaseTracker()
        cocotb.start_soon(self.tracker.run())
        return self.tracker

    async def _rises_until(self, label: str, cond, bound: int, text) -> None:
        clk = cocotb.top.clk_smc_i
        for n in range(bound + 1):
            if cond():
                self.waits.append(f"{label}={n}/{bound} clk_smc_i")
                return
            await RisingEdge(clk)
        raise AssertionError(f"{label}: not reached within {bound} clk_smc_i rises: {text()}")

    async def _measure_fill(self) -> None:
        """Accesses of one ID the SEP_IN port accepts while the manager takes no response."""
        for op, channel in (
            (SmcSysAxiOp.WRITE, "b_ready_delay"),
            (SmcSysAxiOp.READ, "r_ready_delay"),
        ):
            t = self._track()
            self._hold(self._sep_in(channel))
            items = self._fill_items(op, FILL_OFFERED)
            task = self._start_group(f"measure_{op.value}", items)
            write = op is SmcSysAxiOp.WRITE
            await self._rises_until(
                f"fill_{op.value}_stall",
                lambda: (t.stall_aw if write else t.stall_ar) >= STALL_RISES,
                PHASE_BOUND,
                t.text,
            )
            count = t.sep_aw if write else t.sep_ar
            self._unhold()
            await with_timeout(task, OP_JOIN_NS, "ns")
            self.waits.append(f"fill_{op.value}_join<={OP_JOIN_NS} ns")
            bad = [i.get_name() for i in items if i.resp_code != 0]
            assert not bad, f"{op.value} fill accesses without OKAY after the hold: {bad}"
            assert 0 < count < FILL_OFFERED, f"{op.value}: {count} of {FILL_OFFERED} accepted"
            self.fill[op.value] = count
        cocotb.log.info(
            "SEP_IN accepts %d writes / %d reads of one AXI ID with their responses withheld",
            self.fill["write"],
            self.fill["read"],
        )

    # -- pass -------------------------------------------------------------

    async def _launch(self, p: _Pass):
        phase = self.phase[p.index]
        t = self._track()
        if p.op in ENGINE_OPS:
            driver = self.cfg.sys_out_mem.driver
            if phase == BEFORE:
                # The fabric may send write data ahead of its address: withhold both.
                self._hold(
                    driver.read_if.ar_channel,
                    driver.write_if.aw_channel,
                    driver.write_if.w_channel,
                )
            elif phase == DATA:
                t.on_first_out_w = lambda: self._hold(driver.write_if.w_channel)
            elif p.op == "DMA":
                self._hold(driver.read_if.r_channel)
            else:
                p.zeroer_size = ZEROER_ONE_BURST
                self._hold(driver.write_if.b_channel)
            return await super()._launch(p)
        op = SmcSysAxiOp.WRITE if p.op == "SPM_WRITE" else SmcSysAxiOp.READ
        write = op is SmcSysAxiOp.WRITE
        item = self._spm_item(f"P{p.index}_{p.op}", op, p)
        items = [item]
        response = self._sep_in("b_ready_delay" if write else "r_ready_delay")
        if phase == BEFORE:
            self._hold(response)
            items = self._fill_items(op, self.fill[op.value]) + items
            item.axi_id = FILL_ID
        elif phase == AWAITING:
            self._hold(response)
        elif phase == DATA and write:
            t.on_first_w = lambda: self._hold(self._sep_in("w_delay"))
        elif phase == DATA:
            t.on_first_r = lambda: self._hold(response)
        for it in items:
            it.allow_reset_abort = it.allow_timeout = it.allow_error = phase != COMPLETED
        p.fate_item = item
        p.watch = _SepInWatch(write)
        p.watch_task = cocotb.start_soon(p.watch.run())
        return self._start_group(f"P{p.index}_op", items)

    async def _release_holds(self) -> None:
        """Give the withheld handshakes back once the primary or the warm reset is low."""
        dut = cocotb.top
        resets = (dut.rst_primary_smc_clk_no, dut.tb_rst_warm_smc_clk_n)
        await self._rises_until(
            "holds_released",
            lambda: any(int(s.value) == 0 for s in resets),
            RELEASE_PAUSE_BOUND,
            self.tracker.text,
        )
        self._unhold()

    async def _inject(self, p: _Pass) -> None:
        t, want = self.tracker, (p.op, self.phase[p.index])
        await self._rises_until(
            f"P{p.index}_phase",
            lambda: (
                t.snap == want
                and t.stable >= PHASE_STABLE
                and (want[1] != BEFORE or p.op in SPM_OPS or t.addr_pending)
            ),
            PHASE_BOUND,
            lambda: f"{p.cell()}: want {want}: {t.text()}",
        )
        held = cocotb.start_soon(self._release_holds())
        await super()._inject(p)
        await held
        assert t.frozen and t.snap == want, (
            f"{p.cell()}: at the source's fall the operation was {t.snap}, want {want}: {t.text()}"
        )
        if want[1] == DATA and p.op != "SPM_READ":
            beats = t.sep_w if p.op == "SPM_WRITE" else t.out_w
            assert beats > 0, f"{p.cell()}: no write beat accepted before the reset: {t.text()}"
            self.write_beats[p.index] = beats
        self.seen.append((p.kind, *want))
        cocotb.log.info("P%d %s held in %s/%s: %s", p.index, p.kind, *want, t.text())

    async def _recover(self, p: _Pass) -> None:
        await super()._recover(p)
        if p.op in SPM_OPS:
            text = await self._rerun_spm(p)
        else:
            text = await self._rerun_engine(p)
        self.texts[RERUN].append(f"P{p.index} {p.kind}/{p.op}/{self.phase[p.index]}: {text}")

    async def _rerun_spm(self, p: _Pass) -> str:
        want = self._spm_bytes(p, again=True)
        for op in (SmcSysAxiOp.WRITE, SmcSysAxiOp.READ):
            item = self._spm_item(f"P{p.index}_again_{op.value}", op, p, again=True)
            await self.start_item(item)
            await self.finish_item(item)
            assert item.resp_code == 0, (
                f"{RERUN} {p.cell()}: SPM burst {op.value} after the reset: response "
                f"{item.resp_code}, want OKAY"
            )
        got = int(item.rdata).to_bytes(len(want), "little")
        assert got == want, f"{RERUN} {p.cell()}: SPM read {got.hex()}, wrote {want.hex()}"
        return f"SPM wrote and read {len(want)} inverted bytes"

    async def _rerun_engine(self, p: _Pass) -> str:
        p.zeroer_size = ZEROER_SIZE
        await super()._launch(p)
        sig = cocotb.top.tb_dma_busy if p.op == "DMA" else cocotb.top.tb_zeroer_busy
        await self._rises_until(
            f"{RERUN} {p.cell()}: P{p.index}_again_idle",
            lambda: int(sig.value) == 0,
            ENGINE_DONE_BOUND,
            lambda: f"{p.op} still busy",
        )
        responder, base = self.cfg.sys_out_mem, self._base(p)
        if p.op == "DMA":
            done = await self._rd(f"P{p.index}_AGAIN_DONE", DMA_CTRL_DONE_0)
            assert done == p.dma_id, f"{RERUN} {p.cell()}: DONE_0 {done}, want id {p.dma_id}"
            got = bytes(responder.read(base + 0x2000, DMA_LENGTH))
            want = bytes(_pattern(base + i) for i in range(DMA_LENGTH))
            what = f"DMA id {p.dma_id} copied"
        else:
            got = bytes(responder.read(base + 0x4000, ZEROER_SIZE))
            want = bytes(ZEROER_SIZE)
            what = "zeroer cleared"
        bad = [i for i, (a, b) in enumerate(zip(got, want)) if a != b]
        assert not bad, f"{RERUN} {p.cell()}: {len(bad)} bytes wrong, first at offset {bad[0]}"
        await self._pass_all(p, False)
        return f"{what} {len(want)} bytes"

    # -- body -------------------------------------------------------------

    async def body(self) -> None:
        await self.wait_fuse_sense_done(FUSE_SENSE_BOUND)
        await self._measure_fill()
        await ClockCycles(cocotb.top.clk_smc_i, 8)
        try:
            await super().body()
        finally:
            self._unhold()

    def _check_pass_set(self) -> None:
        ran = [(p.kind, p.op, self.phase[p.index]) for p in self.passes]
        assert ran == self.cells, f"passes {ran}, want {self.cells}"

    def _print_checkers(self) -> None:
        super()._print_checkers()
        parts = self.texts[RERUN]
        assert len(parts) == len(self.cells), f"{RERUN}: {len(parts)} of {len(self.cells)} passes"
        cocotb.log.info("%s: %s", RERUN, "; ".join(parts))

    def _nonvac(self) -> None:
        order = [(s, i) for s, i, _ in self.stamps]
        want = [("S1", -1)] + [(s, p.index) for p in self.passes for s in STEPS]
        assert order == want, f"step order {order}"
        stamps = [ps for _, _, ps in self.stamps]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"stamps not increasing {stamps}"
        assert self.seen == self.cells, f"cells at the assertion {self.seen}, want {self.cells}"
        assert len(set(self.seen)) == len(self.seen) == 48, f"{len(set(self.seen))} distinct cells"
        writes = [n for n, c in enumerate(self.cells) if c[2] == DATA and c[1] != "SPM_READ"]
        assert sorted(self.write_beats) == writes, f"write beats {self.write_beats}, want {writes}"
        paired = [c for c in self.seen if c[0] == "WDT" and c[1] in SPM_OPS]
        assert not paired, f"watchdog x SPM pass ran: {paired}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence S1 < (S2 < S3 < S4 < S5 < S6) x %d; operation and phase at "
            "the last clk_smc_i rise before each source fell, %d distinct cells: %s; write beats "
            "accepted before the reset in the data phase of a write, per pass: %s",
            len(self.passes),
            len(set(self.seen)),
            ", ".join("/".join(c) for c in self.seen),
            self.write_beats,
        )
