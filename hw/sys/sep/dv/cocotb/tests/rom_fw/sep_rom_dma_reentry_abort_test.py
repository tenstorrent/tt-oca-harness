# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The secure DMA across a CPU-only reset (rom.adoc SEP-ROM-CPU-170 and -190).

A CPU-only reset leaves the secure DMA running and its enabled range as they were. On its
cold path the ROM aborts the engine and waits until it is drained -- ``STATUS.aborted``
set with ``busy`` clear on two reads, and ``CONTROL.go`` clear -- before it touches DCCM,
and again after it closes the inbound filter. At [S20] it checks the enabled range by
read-back. ``+dma_reentry_case`` selects the case:

* ``dccm``: an inbound master programs a long copy into DCCM through an open inbound rule,
  and the CPU reset lands while it runs. No DMA W beat is accepted after ``aborted`` sets,
  ``aborted`` sets before the ROM's first DCCM access, and the run reaches the C runtime;
* ``rom_transfer``: the reset lands while the first DMA transfer of the ROM's own boot
  runs; the same checks;
* ``timeout``: ``aborted`` cannot set, so the first quiesce halts ``0x0F01A003``;
* ``reabort_timeout``: ``aborted`` cannot set from the second quiesce on, which halts
  ``0x0F01A004``;
* ``range``: a locked range other than the whole address space halts ``0x0F01A005`` at
  [S20].
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.sep_axi_agent import SepAxiAgent, SepAxiOp
from env.sep_axi_monitor import SepAxiMonitor
from env.sep_dma_tap import SepDmaTap
from env.sep_manifest_mutate import rom_err_word
from rom_fw.sep_warm_dispatch_base import (
    STATUS_RUNTIME_INIT_OK,
    VERDICT_FAIL,
    Epoch,
    InboundRule,
    hx,
    sep_warm_dispatch_base,
)
from sep_reg_meta import RegBlock, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

_DMA = RegBlock("SECURE_DMA")
_DMA_BASE = sym("SECURE_DMA_REG_MAP_BASE_ADDR")
_DMA_LAST = _DMA_BASE + sym("SECURE_DMA_REG_MAP_SIZE") - 1
_DCCM_BASE = sym("SEP_DCCM_MEM_BASE_ADDR")
_SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")

# Long enough to be running when the reset lands: 8 Ki beats of 4 bytes.
_COPY_BYTES = 0x8000
_COPY_DST = _DCCM_BASE + 0x8000
_ASID_INTERNAL = 0x77
_WIDTH_WORD = 0x2
# A range a previous stage could lock: SEP SRAM only. It equals the window of the SEP SRAM
# zero fill, so a build that clears SRAM at [S15] accepts it there and still reaches [S20].
_LOCKED_RANGE = (_SRAM_BASE, _SRAM_BASE + sym("SEP_SRAM_MEM_SIZE") - 1)

_BUSY_LIMIT = 4_000
_BOOT_DMA_LIMIT = 3_000_000
# A full run to [S20] includes the cold path's C start-up; an event wait, not a settle time.
_S20_LIMIT = 2_000_000

_CASES = ("dccm", "rom_transfer", "timeout", "reabort_timeout", "range")


@pyuvm.test()
class sep_rom_dma_reentry_abort_test(sep_warm_dispatch_base):
    """Leave the DMA running or locked, raise a CPU-only reset, grade the ROM."""

    seed = None

    def build_phase(self) -> None:
        super().build_phase()
        # The CPU owns the CPU-LSU port; the SMN-inbound master programs the DMA.
        self.ext_agent = SepAxiAgent("ext_axi_agent", self)
        self.ext_agent.axi_prefix = "m_axi"
        self.ext_monitor = SepAxiMonitor("ext_axi_monitor", self)
        self.ext_monitor.bus_prefix = "m_axi"

    async def _ext_write(self, reg: str, value: int) -> None:
        seq = SepAxiAccessSeq(
            f"dma_{reg.lower()}",
            op=SepAxiOp.WRITE,
            addr=_DMA.addr(reg),
            wdata=value,
            length=4,
            size=2,
            prot=0,
        )
        await seq.start(self.ext_agent.sequencer)

    async def _open_dma_window(self) -> None:
        await self.deposit_inbound_rule(InboundRule(0, start=_DMA_BASE, end=_DMA_LAST))

    async def run_scenario(self) -> None:
        name = cocotb.plusargs.get("dma_reentry_case")
        assert name in _CASES, f"+dma_reentry_case={name!r}; expected one of {_CASES}"
        self.logger.info("CHK-CASE: DMA reentry case %s", name)
        self.tap = SepDmaTap().start()
        first = await self.start_reentry()
        await getattr(self, f"_run_{name}")(first)

    async def _wait_busy(self, limit: int, what: str) -> None:
        await self.wait_for(lambda: self.tap.level("busy") == 1, what, limit)

    async def _grade_drain(self, ep: Epoch, pulse_mark, what: str) -> None:
        """No W beat after ABORTED, ABORTED before the ROM's first DCCM use, then the C runtime.

        The ROM's first DCCM use is the retirement of the DCCM scrub store. The DMA reaches
        DCCM through the core's DMA port, so a DCCM access probe cannot tell the two apart.
        """
        await self.wait_for(
            lambda: ep.scrub_pc is not None,
            "the ROM's DCCM scrub after the reset",
            self.RUNTIME_INIT_LIMIT,
        )
        dccm_mark = self.tap.mark()
        await self.expect_checks_passed(ep, what)
        ev = self.tap.since(pulse_mark)
        aborted = ev.rises("aborted")
        assert aborted, f"{what}: STATUS.aborted never set after the reset"
        drained = aborted[0]
        late = [b.clk for b in ev.w if b.clk > drained]
        assert not late, (
            f"{what}: DMA W beats accepted at tap clocks {late[:8]} after ABORTED set at "
            f"{drained}; the engine was not drained"
        )
        assert drained < dccm_mark.clk, (
            f"{what}: ABORTED set at tap clock {drained}, after the ROM's first DCCM store "
            f"at {dccm_mark.clk}"
        )
        self.logger.info(
            "CHK-DMA-REENTRY-%s PASS: %d W beats after the reset, the last at %s; ABORTED at "
            "%d, first ROM DCCM store at %d; RUNTIME_INIT_OK reached",
            what.upper().replace(" ", "-"),
            len(ev.w),
            ev.last_beat_clk(),
            drained,
            dccm_mark.clk,
        )

    async def _run_dccm(self, first: Epoch) -> None:
        await self._open_dma_window()
        for reg, value in (
            ("ENABLED_MEMORY_RANGE_BASE", 0),
            ("ENABLED_MEMORY_RANGE_LIMIT", 0xFFFF_FFFF),
            ("RANGE_VALID", 1),
            ("SRC_ADDR_LO", _SRAM_BASE),
            ("SRC_ADDR_HI", 0),
            ("DST_ADDR_LO", _COPY_DST),
            ("DST_ADDR_HI", 0),
            ("ADDR_SPACE_ID", _ASID_INTERNAL),
            ("TRANSFER_WIDTH", _WIDTH_WORD),
            ("SRC_CONFIG", _DMA.field_mask("SRC_CONFIG", "increment")),
            ("DST_CONFIG", _DMA.field_mask("DST_CONFIG", "increment")),
            ("CHUNK_DATA_SIZE", _COPY_BYTES),
            ("TOTAL_DATA_SIZE", _COPY_BYTES),
            (
                "CONTROL",
                _DMA.field_mask("CONTROL", "go") | _DMA.field_mask("CONTROL", "initial_transfer"),
            ),
        ):
            await self._ext_write(reg, value)
        await self._wait_busy(_BUSY_LIMIT, "DMA BUSY after the inbound GO")
        pulse_mark = self.tap.mark()
        ep = await self.seed_and_reset()
        await self._grade_drain(ep, pulse_mark, "dccm")

    async def _run_rom_transfer(self, first: Epoch) -> None:
        await self.wait_for(
            lambda: STATUS_RUNTIME_INIT_OK in first.vals(first.status),
            "RUNTIME_INIT_OK of the first cold boot",
            self.RUNTIME_INIT_LIMIT,
        )
        await self._wait_busy(_BOOT_DMA_LIMIT, "a ROM DMA transfer in the first boot")
        pulse_mark = self.tap.mark()
        ep = await self.seed_and_reset()
        await self._grade_drain(ep, pulse_mark, "rom transfer")

    async def _run_timeout(self, first: Epoch) -> None:
        cocotb.top.dma_aborted_hold_low_i.value = 1
        ep = await self.seed_and_reset()
        await self.expect_reset_check_halt(
            ep, rom_err_word("ROM_ERR_DMA_ABORT_TIMEOUT_CODE"), "abort timeout"
        )
        self.logger.info("CHK-DMA-REENTRY-TIMEOUT PASS: first quiesce timed out")

    async def _run_reabort_timeout(self, first: Epoch) -> None:
        dut = cocotb.top
        lo, hi = self.syms["inbound_rules_close"], self.syms["dma_requiesce"]
        ep = await self.seed_and_reset()
        # The first quiesce has passed by the close pass; the second has not started.
        await self.wait_for(
            lambda: any(lo <= pc < hi for pc in ep.pcs),
            f"a retirement in the close pass [0x{lo:08x}, 0x{hi:08x})",
            self.RUNTIME_INIT_LIMIT,
        )
        dut.dma_aborted_hold_low_i.value = 1
        await self.expect_reset_check_halt(
            ep, rom_err_word("ROM_ERR_DMA_REABORT_TIMEOUT_CODE"), "re-abort timeout"
        )
        self.logger.info("CHK-DMA-REENTRY-REABORT-TIMEOUT PASS: second quiesce timed out")

    async def _run_range(self, first: Epoch) -> None:
        await self._open_dma_window()
        base, limit = _LOCKED_RANGE
        for reg, value in (
            ("ENABLED_MEMORY_RANGE_BASE", base),
            ("ENABLED_MEMORY_RANGE_LIMIT", limit),
            ("RANGE_VALID", 1),
            # RANGE_REGWEN is write-0-to-clear: the range stays locked until a full reset.
            ("RANGE_REGWEN", 0),
        ):
            await self._ext_write(reg, value)
        ep = await self.seed_and_reset()
        word = rom_err_word("ROM_ERR_DMA_RANGE_UNVERIFIED_CODE")
        await self.wait_for(
            lambda: word in ep.vals(ep.status),
            f"halt word 0x{word:08x} at [S20]",
            _S20_LIMIT,
        )
        quiesce = await self.observe_quiesce(word)
        self.assert_hung(quiesce, word)
        st = ep.vals(ep.status)
        assert STATUS_RUNTIME_INIT_OK in st, f"the halt came before the C runtime: {hx(st)}"
        assert self.platform_check_words(ep) == [word], (
            f"cold_scratch[1] went {hx(st)}; expected one platform-check word 0x{word:08x}"
        )
        assert ep.vals(ep.verdict) == [VERDICT_FAIL], (
            f"cold_scratch[0] went {hx(ep.vals(ep.verdict))}, not one FAIL verdict"
        )
        self.logger.info(
            "CHK-DMA-REENTRY-RANGE PASS: locked range 0x%08x..0x%08x halted 0x%08x at [S20]",
            base,
            limit,
            word,
        )
