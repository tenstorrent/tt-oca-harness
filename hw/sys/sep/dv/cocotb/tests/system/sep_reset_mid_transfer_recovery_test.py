# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Cold reset with an access outstanding, and with fuse sensing in progress.

``rst_ni`` is the one SEP reset that may assert on any cycle:
``doc/integrator/src/smu-sep.adoc`` (Clock and Reset Requirements) gives it
asynchronous assertion, and ``hw/sys/sep/doc/clk_rst.adoc`` (Reset
Architecture) makes it the reset of the whole subsystem. Every ``SW_RESET_N``
domain isolates and drains its paths before its reset asserts
(``hw/sys/sep/doc/reset_controller.adoc``), so no software reset is used here,
and no software reset can reach the in-flight cases this test grades.

Phase A walks one read-write probe register on each converted register port
the CPU-LSU master reaches (``seq_lib/sep_reset_mid_transfer_seq.PROBES``),
``EFUSE_BANK_INIT_TIME`` of the eFuse shim control block in the SEP external
window (``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl``), whose register
resets on ``rst_ni``, and ``START_ADDR`` of the last outbound filter entry
(``hw/ip/axi_filter/regs/filter_ctrl.rdl``), which stays disabled. For
each probe and each of read and write it first runs the probe access with no
reset to measure the response window W: the cycles from the last request
handshake to the response handshake on ``s_axi``. It then lands ``rst_ni`` at
each offset ``reset_offsets(W)`` inside that window and grades the recovery.
Offset 0 lands half a cycle after the clock edge that transfers the last
request beat; the last offset lands half a cycle before the response handshake
shows on the pins.

Phase C lands ``rst_ni`` while the secure DMA runs a memory copy. A copy
with no reset measures the busy window: the falling ``clk_i`` edges that read
``dma_busy_probe_o`` (an approved monitor probe, docs/SEP_TB_ARCH.adoc) high.
The GO write goes out on the VIP master with its own AXI ID, so a reset that
lands before its response abandons it. The reset then lands on every edge of
that window, offset 0 on the first one, so it meets each request, wait and
response state of the DMA host bridge. After
each reset the DMA registers read their RDL reset values and a fresh copy
completes.

Phase B lands ``rst_ni`` while fuse sensing runs, at every early cycle and at
points across the measured sense time. Offset k falls after k rising ``clk_i``
edges from the release; offset 0 falls a quarter period after the release,
before the first rising edge. It grades that each ``rst_ni`` returns
the shadow registers to their reset value, and that the next sense completes
and fills them with the staged image.

Checks:
  CHK-PROBE-LIVE   with no reset, the probe access completes OKAY: a read
                   returns the value written before it, a write reads back.
                   So each probe is a real access, and its window is measured.
  CHK-ARM          before each landing the probe holds a written value that is
                   not its RDL reset, so CHK-RESET-VALUE can fail.
  CHK-MIDFLIGHT    at every landing the request handshake has completed (the
                   reset comes after the edge that transfers the beat); at
                   least one landing per probe and op comes before the response
                   is accepted, and for each such landing the master abandons
                   the access (its completion carries no response). A landing
                   that comes after the response beat is logged and grades
                   recovery only.
  CHK-RESET-VALUE  the first read after the reset returns OKAY and the RDL
                   reset value of the probe, within half the AXI timeout.
  CHK-RECOVER      a write after the reset reads back exactly, OKAY; the write
                   and the read each answer within half the AXI timeout.
  CHK-NO-STALE     no R or B beat with the abandoned access's ID appears after
                   the reset.
  CTRL-DMA-MIDFLIGHT  every Phase C landing finds ``dma_busy_probe_o`` high
                   when the reset asserts, so the copy is in flight. The
                   measured window is at least four cycles (two reads and two
                   writes, one request at a time), and each of shards 2 to 4
                   lands at least one reset.
  CHK-DMA-RESET-VALUE  after each Phase C reset, the first DMA register reads
                   return OKAY and the RDL reset value of ``SRC_ADDR_LO``,
                   ``DST_ADDR_LO``, ``TOTAL_DATA_SIZE``, ``ENABLED_MEMORY_RANGE_LIMIT`` and
                   ``RANGE_VALID``; the copy before the reset programmed values
                   that differ from them (``hw/sys/sep/doc/clk_rst.adoc``, Reset
                   Architecture: ``rst_ni`` resets the whole subsystem).
  CHK-DMA-RECOVER  after each Phase C reset, a reprogrammed copy reaches
                   DONE with ERROR 0, the destination equals the source, and
                   DONE reads 0 after its write-1-to-clear
                   (``hw/sys/sep/doc/dma.adoc``).
  CHK-SHADOW-CLEAR  with ``rst_ni`` low, every shadow word reads its RDL reset
                   value (``efuse_shadow_probe_o``), both after a completed sense
                   and with sense-done low. For the LC_STATE word that is the
                   INVALID hold that ``hw/sys/sep/doc/otp_fuse_controller.adoc``
                   (Fuse Sensing and Boot Sequencing) gives before sensing
                   completes; the shadow path carries it as a complementary code
                   (``hw/sys/sep/doc/lifecycle_controller.adoc``, Lifecycle
                   States), ``{~4'b1111, 4'b1111}``. The staged image differs from the
                   reset value in at least one word, so a shadow that keeps its
                   value through the reset fails this check. At least one reset
                   with sense-done low must find shadow words the partial sense
                   wrote, or the check fails as vacuous.
  CHK-SENSE-RESTART  a reset that lands with sense-done low is followed by a
                   sense that completes, and the sensed shadow matches the
                   staged image (the base-class compare after sense-done). The
                   shadow read its reset value before that sense, so the match
                   comes from words the restarted sense wrote.

The Phase C copy and its recovery copy are SRAM to SRAM through the internal
host port (``ADDR_SPACE_ID`` 7, ``hw/sys/sep/doc/dma.adoc``), two 4-byte
beats each. Each Phase C reset restarts the SRAM initialization, and the
recovery copy waits for it.

Shards (``env/sep_shard.py``): ``+sep_shard=1`` runs Phase A and Phase B.
``+sep_shard=2``, ``3`` and ``4`` each calibrate the Phase C window and run
Phase C at the offsets ``d`` with ``d % 3 == shard - 2``, so the three shards
together land ``rst_ni`` on every offset of the window. Without the plusarg the
leaf runs every phase and every offset.

no_cpu, real fuse sense with the committed default preload
(``+sep_efuse_preload``). Randomization: the armed, in-flight and post-reset
data values come from the run seed (``SepSeededRng``); the probes, ops and
offsets are walked on every seed.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import (
    ClockCycles,
    FallingEdge,
    RisingEdge,
    SimTimeoutError,
    Timer,
    with_timeout,
)
from cocotb.utils import get_sim_time
from env.sep_efuse_image import (
    LC_WORD_IDX,
    NUM_FUSE_WORDS,
    SHADOW_BASE,
    WORD_BITS,
)
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym, word_reset
from seq_lib.sep_dma_ops import (
    CONTROL,
    SECURE_DMA,
    ST_DONE,
    STATUS,
    SepDmaOps,
    SepMemWords,
    control_word,
)
from seq_lib.sep_reset_mid_transfer_seq import (
    PROBE_ID,
    PROBES,
    ResetProbe,
    SepResetProbeDriver,
    other_value,
    reset_offsets,
    watch_stale,
)

_RESP_OKAY = 0
# Dense part of the sense sweep: every cycle from the rst_ni release edge.
_SENSE_DENSE = 32
_SENSE_SPREAD = 8
_MAX_SENSE_CYCLES = 20_000
# rst_ni low time for every reset this test lands, in clk_i cycles.
_HOLD = 20
# clk_wdt_i period in clk_i periods. A watchdog threshold write returns on
# clk_i, then prim_reg_cdc holds the register busy until the pulse
# synchronizer finishes on clk_wdt_i, and the next access waits for that. At
# the 200 kHz default one probe access outlasts the AXI timeout; eight core
# periods keeps it inside, as in sep_reg_bit_bash_rand_test.
_WDT_CLK_RATIO = 8

# Phase C copy: SRAM to SRAM through the internal host port, two 4-byte beats.
_SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
_SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
_DMA_SRC = _SRAM_BASE + 0x100
_DMA_DST = _SRAM_BASE + 0x200
_DMA_WORDS = 2
# The DMA has one read or one write request outstanding at a time
# (README.md and doc/theory_of_operation.md in vendor/lowRISC/opentitan/upstream/hw/ip/dma):
# a read and a write per word, each at least one clock.
_DMA_MIN_WINDOW = 2 * _DMA_WORDS
_DMA_ASID = 0x7
_DMA_WIDTH_WORD = 2
_DMA_BUSY_BOUND = 2_000
# DMA registers graded at their RDL reset after each Phase C reset.
_DMA_RESET_REGS = (
    "SRC_ADDR_LO",
    "DST_ADDR_LO",
    "TOTAL_DATA_SIZE",
    "ENABLED_MEMORY_RANGE_LIMIT",
    "RANGE_VALID",
)

_PHASE_C_EVIDENCE = ("CHK-DMA-RESET-VALUE", "CHK-DMA-RECOVER")
# Phase C offsets are dealt round-robin over shards 2 to 1 + _DMA_SHARDS.
_DMA_SHARDS = 3
SHARD_EVIDENCE = {
    1: (
        "CHK-PROBE-LIVE",
        "CHK-ARM",
        "CHK-MIDFLIGHT",
        "CHK-RESET-VALUE",
        "CHK-RECOVER",
        "CHK-NO-STALE",
        "CHK-SHADOW-CLEAR",
        "CHK-SENSE-RESTART",
    ),
    **{2 + k: _PHASE_C_EVIDENCE for k in range(_DMA_SHARDS)},
}

_EFUSE_SHIM = RegBlock("SEP_EXTERNAL_EFUSE_SHIM_CTRL")
_OUT_FILTER = RegBlock("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_31_")
# START_ADDR is graded from its granule bits up: the entry rounds the address bits
# inside one granule, and the reset END_ADDR is the last byte of the first granule.
_OUT_FILTER_GRANULE = _OUT_FILTER.reset32("END_ADDR") + 1
_PROBES: tuple[ResetProbe, ...] = PROBES + (
    ResetProbe(
        "efuse_shim",
        _EFUSE_SHIM.addr("EFUSE_BANK_INIT_TIME"),
        _EFUSE_SHIM.reset32("EFUSE_BANK_INIT_TIME"),
        _EFUSE_SHIM.mask32("EFUSE_BANK_INIT_TIME"),
    ),
    ResetProbe(
        "outbound_filter",
        _OUT_FILTER.addr("START_ADDR"),
        _OUT_FILTER.reset32("START_ADDR"),
        _OUT_FILTER.mask32("START_ADDR") & ~(_OUT_FILTER_GRANULE - 1),
    ),
)


def _shadow_reset_words() -> list[int]:
    """Reset value of each shadow word, from the RDL.

    The ``lc_state`` reset is the pre-sense INVALID hold, ``{~4'b1111, 4'b1111}``.
    """
    return [word_reset(SHADOW_BASE + 4 * i) for i in range(NUM_FUSE_WORDS)]


def _shadow_words() -> list[int | None]:
    """Each word of ``efuse_shadow_probe_o``; None for a word with an X or Z bit."""
    value = cocotb.top.efuse_shadow_probe_o.value
    if value.is_resolvable:
        flat = int(value)
        return [(flat >> (WORD_BITS * i)) & 0xFFFF_FFFF for i in range(NUM_FUSE_WORDS)]
    bits = str(value)
    n = len(bits)
    out: list[int | None] = []
    for i in range(NUM_FUSE_WORDS):
        chunk = bits[n - WORD_BITS * (i + 1) : n - WORD_BITS * i]
        out.append(int(chunk, 2) if set(chunk) <= {"0", "1"} else None)
    return out


@pyuvm.test()
class sep_reset_mid_transfer_recovery_test(sep_base_test):
    """A cold reset mid-access or mid-sense leaves every path usable."""

    required_evidence = (
        "CHK-PROBE-LIVE",
        "CHK-ARM",
        "CHK-MIDFLIGHT",
        "CHK-RESET-VALUE",
        "CHK-RECOVER",
        "CHK-NO-STALE",
        "CHK-DMA-RESET-VALUE",
        "CHK-DMA-RECOVER",
        "CHK-SHADOW-CLEAR",
        "CHK-SENSE-RESTART",
    )

    async def run_scenario(self) -> None:
        shard = sep_shard(self, SHARD_EVIDENCE)
        self.rng = SepSeededRng(self.random_seed())
        self.cfg.wdt_clk_period_ns = _WDT_CLK_RATIO * self.cfg.sys_clk_period_ns
        self.logger.info(
            "WDT sim-timing knob: clk_wdt=%s ns (%dx core)",
            self.cfg.wdt_clk_period_ns,
            _WDT_CLK_RATIO,
        )
        self.write_efuse_image(self.select_efuse_image())
        await self.bring_up_no_cpu(max_cycles=_MAX_SENSE_CYCLES)
        self.drv = SepResetProbeDriver(self)
        # The last probe draws after Phase C, so the Phase C data of a seed does not
        # depend on it.
        total = 0
        if shard in (None, 1):
            total += await self._walk_probes(_PROBES[:-1])
        if shard != 1:
            await self._dma_walk(None if shard is None else shard - 2)
        if shard in (None, 1):
            total += await self._walk_probes(_PROBES[-1:])
            self.logger.info(
                "Phase A PASS: %d resets landed mid-access over %d probes x 2 ops",
                total,
                len(_PROBES),
            )
            await self._sense_restart()

    async def _walk_probes(self, probes: tuple[ResetProbe, ...]) -> int:
        """Walk both ops of each probe; return the resets landed mid-access."""
        total = 0
        for probe in probes:
            for op in ("read", "write"):
                total += await self._walk(probe, op)
        return total

    async def _calibrate(self, probe, op: str) -> int:
        """Run the probe access with no reset; return its response window."""
        arm = other_value(self.rng, probe.mask, (probe.reset,))
        await self.drv.write(probe, arm)
        # The same accesses come before the probe access as in ``_land``, so the
        # measured window is the window of a landing.
        await self.drv.read(probe)
        value = other_value(self.rng, probe.mask, (probe.reset, arm))
        ev, watch = await self.drv.run_probe(probe, op, value, land_at=None)
        await with_timeout(ev.wait(), 10_000, "ns")
        code = worst_resp(getattr(ev.data, "resp", None))
        assert code == _RESP_OKAY and watch.resp_code == _RESP_OKAY, (
            f"CHK-PROBE-LIVE FAIL: {probe.name} {op} @0x{probe.addr:08x} resp={code} "
            f"(pins {watch.resp_code}) with no reset, expected OKAY"
        )
        if op == "write":
            await self.drv.commit(probe, value)
        if op == "read":
            raw = bytes(getattr(ev.data, "data", b""))
            got = int.from_bytes(raw[:4], "little") & probe.mask
            want = arm
        else:
            got = await self.drv.read(probe)
            want = value
        assert got == want, (
            f"CHK-PROBE-LIVE FAIL: {probe.name} {op} @0x{probe.addr:08x} returned "
            f"0x{got:08x}, expected 0x{want:08x}"
        )
        window = watch.resp - watch.anchor
        self.logger.info(
            "CHK-PROBE-LIVE PASS: %s %s @0x%08x OKAY value=0x%08x; request handshake "
            "at cycle %d, response at cycle %d, window %d cycles",
            probe.name,
            op,
            probe.addr,
            got,
            watch.anchor,
            watch.resp,
            window,
        )
        return window

    async def _walk(self, probe, op: str) -> int:
        """Land rst_ni at every offset inside this probe's response window."""
        window = await self._calibrate(probe, op)
        offsets = reset_offsets(window)
        arms: list[int] = []
        resets: list[int] = []
        posts: list[int] = []
        late: list[int] = []
        for d in offsets:
            arm, rv, post, outstanding = await self._land(probe, op, d)
            arms.append(arm)
            resets.append(rv)
            posts.append(post)
            if not outstanding:
                late.append(d)
        n = len(offsets)
        mid = [d for d in offsets if d not in late]
        assert mid, (
            f"CHK-MIDFLIGHT FAIL: {probe.name} {op}: the response beat the reset at "
            f"every offset {offsets}; no reset landed with the access outstanding"
        )
        self.logger.info(
            "CHK-ARM PASS: %s %s: %d landings armed with a non-reset value "
            "(first 0x%08x, last 0x%08x; RDL reset 0x%08x)",
            probe.name,
            op,
            n,
            arms[0],
            arms[-1],
            probe.reset & probe.mask,
        )
        self.logger.info(
            "CHK-MIDFLIGHT PASS: %s %s: rst_ni asserted at offsets %s of the "
            "%d-cycle calibrated window after the request handshake and before the "
            "response; the master abandoned all %d of those accesses. Offsets %s "
            "came after the response and grade recovery only",
            probe.name,
            op,
            mid,
            window,
            len(mid),
            late,
        )
        self.logger.info(
            "CHK-RESET-VALUE PASS: %s %s: %d post-reset reads OKAY, all 0x%08x == RDL reset 0x%08x",
            probe.name,
            op,
            n,
            resets[0],
            probe.reset & probe.mask,
        )
        self.logger.info(
            "CHK-RECOVER PASS: %s %s: %d post-reset writes read back OKAY "
            "(first 0x%08x, last 0x%08x)",
            probe.name,
            op,
            n,
            posts[0],
            posts[-1],
        )
        self.logger.info(
            "CHK-NO-STALE PASS: %s %s: no R/B beat with ID %d after any of %d resets",
            probe.name,
            op,
            PROBE_ID,
            n,
        )
        return len(mid)

    async def _land(self, probe, op: str, d: int) -> tuple[int, int, int, bool]:
        """Arm, start the probe access, land rst_ni ``d`` cycles in, grade recovery.

        The last value is True when the reset landed with the access outstanding.
        A probe whose latency crosses a clock-domain synchronizer can answer
        earlier than its calibrated window; the reset then lands just after
        the response, and the landing grades recovery only.
        """
        top = cocotb.top
        tag = f"{probe.name} {op} offset {d}"
        expect_reset = probe.reset & probe.mask
        arm = other_value(self.rng, probe.mask, (probe.reset,))
        await self.drv.write(probe, arm)
        armed = await self.drv.read(probe)
        assert armed == arm, (
            f"CHK-ARM FAIL: {tag}: probe read 0x{armed:08x} after writing 0x{arm:08x}"
        )
        value = other_value(self.rng, probe.mask, (probe.reset, arm))
        ev, watch = await self.drv.run_probe(probe, op, value, land_at=d)
        assert watch.anchor is not None, (
            f"CHK-MIDFLIGHT FAIL: {tag}: no request handshake before the reset"
        )
        outstanding = watch.resp is None
        top.rst_ni.value = 0
        stop = [False]
        stale: list[tuple[str, int]] = []
        stale_task = cocotb.start_soon(watch_stale(stop, stale))
        await self.resense(hold_cycles=_HOLD, max_cycles=_MAX_SENSE_CYCLES, sram_init=False)
        self.env.axi_monitor.forget_pending_reads(PROBE_ID)
        if outstanding:
            assert ev.is_set() and ev.data is None, (
                f"CHK-MIDFLIGHT FAIL: {tag}: the master holds a response "
                f"({getattr(ev.data, 'resp', None)}) for an access the reset abandoned"
            )
        else:
            # The pins carry the verdict: the reset one half-cycle after the
            # response edge can flush the master's record of it.
            assert watch.resp_code == _RESP_OKAY, (
                f"CHK-PROBE-LIVE FAIL: {tag}: the access answered before the reset "
                f"with resp={watch.resp_code} on s_axi, expected OKAY"
            )
        rv = await self._first_read(probe, tag)
        assert rv == expect_reset, (
            f"CHK-RESET-VALUE FAIL: {tag}: post-reset read 0x{rv:08x}, RDL reset "
            f"0x{expect_reset:08x}"
        )
        post = other_value(self.rng, probe.mask, (probe.reset,))
        await self._recover_access(self.drv.write(probe, post), f"{tag}: post-reset write", probe)
        rb = await self._recover_access(
            self.drv.read(probe), f"{tag}: read after the post-reset write", probe
        )
        assert rb == post, (
            f"CHK-RECOVER FAIL: {tag}: post-reset write 0x{post:08x} read back 0x{rb:08x}"
        )
        stop[0] = True
        await stale_task
        await FallingEdge(top.clk_i)
        assert not stale, (
            f"CHK-NO-STALE FAIL: {tag}: beat(s) {stale} with the abandoned ID "
            f"{PROBE_ID} appeared after the reset"
        )
        return arm, rv, post, outstanding

    async def _dma_program(self, ops: SepDmaOps, mem: SepMemWords) -> list[int]:
        """Program the Phase C copy up to its GO write; returns the source words."""
        src = [self.rng.getrandbits(32) for _ in range(_DMA_WORDS)]
        await mem.fill(_DMA_SRC, src)
        await mem.fill(_DMA_DST, [~w & 0xFFFF_FFFF for w in src])
        await ops.program_range(_SRAM_BASE, _SRAM_BASE + _SRAM_SIZE - 1, valid=True)
        await ops.set_asid(_DMA_ASID, _DMA_ASID)
        await ops.clean_state()
        await ops.program_transfer(
            src=_DMA_SRC,
            dst=_DMA_DST,
            total=4 * _DMA_WORDS,
            chunk=4 * _DMA_WORDS,
            width_enc=_DMA_WIDTH_WORD,
        )
        return src

    async def _dma_go(self, tag: str):
        """Write GO and return on offset 0 of the busy window.

        Offset 0 is the first falling ``clk_i`` edge that reads
        ``dma_busy_probe_o`` high. The write goes to the VIP master with
        ``PROBE_ID``, so a reset before its response abandons it. Returns its
        completion event and the falling edges from the issue to offset 0.
        """
        top = cocotb.top
        assert self.rd_known(top.dma_busy_probe_o) == 0, (
            f"CTRL-DMA-MIDFLIGHT FAIL: {tag}: dma_busy_probe_o is high before the GO write"
        )
        ev = self.env.axi_agent.driver.axi.init_write(
            address=CONTROL,
            data=control_word(initial=1, go=1).to_bytes(4, "little"),
            size=2,
            awid=PROBE_ID,
        )
        for edges in range(1, _DMA_BUSY_BOUND + 1):
            await FallingEdge(top.clk_i)
            if self.rd_known(top.dma_busy_probe_o) == 1:
                return ev, edges
        raise AssertionError(
            f"CTRL-DMA-MIDFLIGHT FAIL: {tag}: dma_busy_probe_o stayed low for "
            f"{_DMA_BUSY_BOUND} cycles after the GO write"
        )

    async def _dma_copy(self, ops: SepDmaOps, mem: SepMemWords, tag: str) -> None:
        """Run one Phase C copy with no reset and grade it (CHK-DMA-RECOVER)."""
        src = await self._dma_program(ops, mem)
        await ops.go()
        await self._dma_check_copy(ops, mem, src, tag)

    async def _dma_walk(self, part: int | None) -> None:
        """Land rst_ni on every cycle of a DMA copy's busy window.

        With ``part`` set, land only on the offsets ``d`` with
        ``d % _DMA_SHARDS == part``.
        """
        top = cocotb.top
        ops = SepDmaOps(self)
        mem = SepMemWords(self)
        src = await self._dma_program(ops, mem)
        go, rise = await self._dma_go("calibration")
        for window in range(1, _DMA_BUSY_BOUND + 1):
            await FallingEdge(top.clk_i)
            if self.rd_known(top.dma_busy_probe_o) == 0:
                break
        else:
            raise AssertionError(
                f"CTRL-DMA-MIDFLIGHT FAIL: calibration: dma_busy_probe_o stayed high for "
                f"{_DMA_BUSY_BOUND} cycles"
            )
        assert window >= _DMA_MIN_WINDOW, (
            f"CTRL-DMA-MIDFLIGHT FAIL: calibration: busy window {window} cycles, minimum "
            f"{_DMA_MIN_WINDOW}: {_DMA_WORDS} reads and {_DMA_WORDS} writes, one at a time"
        )
        await with_timeout(go.wait(), self.cfg.axi_timeout_ns, "ns")
        code = worst_resp(getattr(go.data, "resp", None))
        assert code == _RESP_OKAY, f"CHK-DMA-RECOVER FAIL: calibration: GO write resp={code}"
        await self._dma_check_copy(ops, mem, src, "calibration")
        offsets = list(range(window))
        landed = offsets if part is None else offsets[part::_DMA_SHARDS]
        assert landed, (
            f"CTRL-DMA-MIDFLIGHT FAIL: part {part} lands no reset in the {window}-cycle busy window"
        )
        expect = {n: SECURE_DMA.reset32(n) & SECURE_DMA.mask32(n) for n in _DMA_RESET_REGS}
        abandoned: list[int] = []
        for d in landed:
            tag = f"dma copy offset {d}"
            await self._dma_program(ops, mem)
            go, _edges = await self._dma_go(tag)
            for _ in range(d):
                await FallingEdge(top.clk_i)
            assert self.rd_known(top.dma_busy_probe_o) == 1, (
                f"CTRL-DMA-MIDFLIGHT FAIL: {tag}: dma_busy_probe_o is low at the landing "
                f"(calibrated window {window} cycles); the reset does not meet the copy"
            )
            if not go.is_set():
                abandoned.append(d)
            top.rst_ni.value = 0
            await self.resense(hold_cycles=_HOLD, max_cycles=_MAX_SENSE_CYCLES)
            for name, want in expect.items():
                got = await self._dma_first_read(ops, name, tag)
                assert got == want, (
                    f"CHK-DMA-RESET-VALUE FAIL: {tag}: {name} read 0x{got:08x}, RDL reset "
                    f"0x{want:08x}"
                )
            await self._dma_copy(ops, mem, tag)
        self.logger.info(
            "CTRL-DMA-MIDFLIGHT PASS: rst_ni landed at offsets %s of the %d-cycle busy "
            "window (busy rises %d cycles after the GO write issue and falls %d cycles "
            "later); all %d landings found dma_busy_probe_o high; at offsets %s the GO "
            "write had no response yet",
            landed,
            window,
            rise,
            window,
            len(landed),
            abandoned,
        )
        self.logger.info(
            "CHK-DMA-RESET-VALUE PASS: after each of %d resets %s read OKAY at their "
            "RDL reset values %s",
            len(landed),
            ", ".join(_DMA_RESET_REGS),
            ", ".join(f"0x{v:08x}" for v in expect.values()),
        )
        self.logger.info(
            "CHK-DMA-RECOVER PASS: after each of %d resets a %d-word SRAM copy reached "
            "DONE with ERROR 0, the destination matched the source, and DONE cleared on W1C",
            len(landed),
            _DMA_WORDS,
        )

    async def _dma_check_copy(
        self, ops: SepDmaOps, mem: SepMemWords, src: list[int], tag: str
    ) -> None:
        """Grade a started copy at DONE (CHK-DMA-RECOVER), then clear DONE."""
        res = await ops.run_to_done(4 * _DMA_WORDS, max_go=1, tag=f" {tag}")
        st = res.status
        assert st.done and not st.error, f"CHK-DMA-RECOVER FAIL: {tag}: {st.fmt()}"
        got = await mem.read(_DMA_DST, _DMA_WORDS)
        assert got == src, (
            f"CHK-DMA-RECOVER FAIL: {tag}: destination {[hex(w) for w in got]}, "
            f"source {[hex(w) for w in src]}"
        )
        await ops.wr(STATUS, ST_DONE)
        after = await ops.read_status()
        assert not after.done, (
            f"CHK-DMA-RECOVER FAIL: {tag}: DONE still 1 after its W1C ({after.fmt()})"
        )

    async def _dma_first_read(self, ops: SepDmaOps, name: str, tag: str) -> int:
        """First DMA register read after the reset, bounded like ``_first_read``."""
        bound_ns = self.cfg.axi_timeout_ns // 2
        addr = SECURE_DMA.addr(name)
        try:
            raw = await with_timeout(cocotb.start_soon(ops.rd(addr)), bound_ns, "ns")
        except SimTimeoutError:
            raise AssertionError(
                f"CHK-DMA-RESET-VALUE FAIL: {tag}: {name} read @0x{addr:08x} got no "
                f"response within {bound_ns} ns"
            ) from None
        except AssertionError as exc:
            raise AssertionError(f"CHK-DMA-RESET-VALUE FAIL: {tag}: {name}: {exc}") from exc
        return raw & SECURE_DMA.mask32(name)

    async def _first_read(self, probe, tag: str) -> int:
        """First probe read after the reset, bounded inside the driver's AXI timeout.

        A path the reset left waiting for a lost response never answers. The
        bound is half the per-access AXI timeout, so that wedge fails here by
        name before the driver times out.
        """
        bound_ns = self.cfg.axi_timeout_ns // 2
        try:
            return await with_timeout(cocotb.start_soon(self.drv.read(probe)), bound_ns, "ns")
        except SimTimeoutError:
            raise AssertionError(
                f"CHK-RESET-VALUE FAIL: {tag}: post-reset read @0x{probe.addr:08x} got "
                f"no response within {bound_ns} ns"
            ) from None
        except AssertionError as exc:
            raise AssertionError(f"CHK-RESET-VALUE FAIL: {tag}: post-reset read: {exc}") from exc

    async def _recover_access(self, access, what: str, probe):
        """Run one CHK-RECOVER access, bounded like ``_first_read``."""
        bound_ns = self.cfg.axi_timeout_ns // 2
        try:
            return await with_timeout(cocotb.start_soon(access), bound_ns, "ns")
        except SimTimeoutError:
            raise AssertionError(
                f"CHK-RECOVER FAIL: {what} @0x{probe.addr:08x} got no response within {bound_ns} ns"
            ) from None
        except AssertionError as exc:
            raise AssertionError(f"CHK-RECOVER FAIL: {what}: {exc}") from exc

    async def _sense_cycles(self) -> int:
        """Pulse rst_ni and count clk_i edges from release to sense-done."""
        top = cocotb.top
        top.rst_ni.value = 0
        await ClockCycles(top.clk_i, _HOLD)
        top.rst_ni.value = 1
        for cycle in range(1, _MAX_SENSE_CYCLES + 1):
            await RisingEdge(top.clk_i)
            if self.rd_known(top.sep_fuse_sense_done_o):
                return cycle
        raise AssertionError("CHK-SENSE-RESTART FAIL: sense-done never asserted")

    async def _reset_and_check_clear(self, tag: str) -> int:
        """Assert rst_ni, hold it, and grade every shadow word against its reset value.

        Leaves rst_ni low. Returns the number of shadow words the reset changed.
        """
        top = cocotb.top
        before = _shadow_words()
        top.rst_ni.value = 0
        await ClockCycles(top.clk_i, _HOLD)
        await FallingEdge(top.clk_i)
        got = _shadow_words()
        bad = [i for i in range(NUM_FUSE_WORDS) if got[i] != self._shadow_reset[i]]
        if bad:
            i = bad[0]
            seen = "X/Z" if got[i] is None else f"0x{got[i]:08x}"
            raise AssertionError(
                f"CHK-SHADOW-CLEAR FAIL: {tag}: {len(bad)} shadow word(s) not at reset "
                f"with rst_ni low; first word {i} reads {seen}, reset "
                f"0x{self._shadow_reset[i]:08x}"
            )
        return sum(1 for i in range(NUM_FUSE_WORDS) if before[i] != got[i])

    async def _restarted_sense(self, tag: str) -> None:
        """Release rst_ni (low on entry) and let the next sense complete and compare."""
        try:
            await self.resense(hold_cycles=1, max_cycles=_MAX_SENSE_CYCLES, sram_init=False)
        except AssertionError as exc:
            raise AssertionError(f"CHK-SENSE-RESTART FAIL: {tag}: {exc}") from exc

    async def _sense_restart(self) -> None:
        """Land rst_ni while fuse sensing runs; the next sense must complete."""
        top = cocotb.top
        self._shadow_reset = _shadow_reset_words()
        image = self._efuse_compare_image
        differ = [i for i in range(NUM_FUSE_WORDS) if image.shadow_word(i) != self._shadow_reset[i]]
        assert differ, (
            "CHK-SHADOW-CLEAR FAIL: the staged image equals the shadow reset value in "
            "every word, so no reset can be seen to clear the shadow"
        )
        sense = await self._sense_cycles()
        await self._restarted_sense("sense after the timing pulse")
        offsets = sorted(
            set(range(min(_SENSE_DENSE, sense - 1)))
            | {sense * j // _SENSE_SPREAD for j in range(1, _SENSE_SPREAD)}
            | {sense - 2}
        )
        full: list[int] = []
        mid: list[int] = []
        high_ps: list[int] = []
        period_ps = round(1000 * self.cfg.sys_clk_period_ns)
        for k in offsets:
            full.append(await self._reset_and_check_clear(f"offset {k}, after a completed sense"))
            top.rst_ni.value = 1
            released = get_sim_time("ps")
            if k:
                await ClockCycles(top.clk_i, k)
                await FallingEdge(top.clk_i)
            else:
                await Timer(period_ps // 4, "ps")
            high_ps.append(round(get_sim_time("ps") - released))
            assert high_ps[-1] == k * period_ps if k else 0 < high_ps[-1] < period_ps // 2, (
                f"CHK-SENSE-RESTART FAIL: offset {k}: rst_ni was high for {high_ps[-1]} ps, "
                f"clk_i period {period_ps} ps"
            )
            assert not self.rd_known(top.sep_fuse_sense_done_o), (
                f"CHK-SENSE-RESTART FAIL: sense-done already high {k} cycles after "
                f"release; the sense takes {sense} cycles"
            )
            mid.append(await self._reset_and_check_clear(f"offset {k}, sense-done low"))
            await self._restarted_sense(f"sense after the reset at offset {k}")
        written = [k for k, n in zip(offsets, mid) if n > 0]
        assert written, (
            f"CHK-SHADOW-CLEAR FAIL: vacuous: at none of the {len(offsets)} resets with "
            f"sense-done low had the partial sense written a shadow word, so no reset "
            f"was seen to clear a word the restarted sense had loaded"
        )
        self.logger.info(
            "CHK-SHADOW-CLEAR PASS: at %d resets after a completed sense and %d with "
            "sense-done low, all %d shadow words read their reset value with rst_ni "
            "low (LC_STATE word 0x%08x); the staged image differs from reset in %d "
            "words; the reset after a completed sense changed %d..%d words; at %d of "
            "the resets with sense-done low the partial sense had written words that "
            "the reset returned to reset, %d..%d words (most at offset %d)",
            len(full),
            len(mid),
            NUM_FUSE_WORDS,
            self._shadow_reset[LC_WORD_IDX],
            len(differ),
            min(full),
            max(full),
            len(written),
            min(mid),
            max(mid),
            offsets[mid.index(max(mid))],
        )
        self.logger.info(
            "CHK-SENSE-RESTART PASS: sense takes %d cycles from rst_ni release; rst_ni "
            "landed with sense-done low at %d offsets %s (rst_ni high for %s ps, clk_i "
            "period %d ps), and every following sense "
            "started from the reset shadow and completed with all %d words matching "
            "the staged image",
            sense,
            len(offsets),
            offsets,
            high_ps,
            period_ps,
            NUM_FUSE_WORDS,
        )
