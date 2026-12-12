# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP_NMI_VEC on the ROM's cold path (rom.adoc SEP-ROM-CPU-200).

``SEP_NMI_VEC`` and its lock reset only with the whole SEP, so a CPU-only reset hands the
ROM whatever a previous stage left there. On its cold path the ROM points the vector at
``rom_nmi_halt`` before its first other store, reads it back, and leaves it unlocked; a
locked vector halts the ROM without a write. ``+nmi_reentry_case`` selects the case:

* ``locked``: a locked vector halts ``0x0F01A006``, and the vector is not written;
* ``stale_unlocked``: an unlocked vector a previous stage left is replaced;
* ``nmi_on_cold_path``: an NMI raised during the inbound close pass halts ``0x0F01A007``
  and never reaches the vector the previous stage left;
* ``vector_rewritten``: an inbound write rewrites the vector during the close pass and an NMI
  follows; the PMP fences fault the fetch, ``trap_vector_early`` halts, and the halt is
  terminal (SEP-ROM-CPU-210);
* ``clean``: after a full reset the ROM leaves the vector at ``rom_nmi_halt``, unlocked.

The vector is checked when the run reaches the C runtime; nothing in the C part of the
ROM writes it.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_manifest_mutate import rom_err_word
from rom_fw.sep_warm_dispatch_base import (
    RANGE_BASE,
    RANGE_END,
    SLOT_POISON,
    STATUS_GENERAL_EXCEPTION,
    VERDICT_FAIL,
    Epoch,
    hx,
    sep_warm_dispatch_base,
)

# Inside ICCM, so a vector left there is one a previous stage could have used.
_STALE_VECTOR = RANGE_BASE + 0x300
_RESET_VECTOR = 0xC000_0100
# VeeR EL2 needs the NMI input asserted for at least two clocks.
_NMI_PULSE_CYCLES = 4
_MCAUSE_INSN_ACCESS_FAULT = 1

_CASES = ("locked", "stale_unlocked", "nmi_on_cold_path", "vector_rewritten", "clean")


@pyuvm.test()
class sep_rom_nmi_vector_reentry_test(sep_warm_dispatch_base):
    """Leave SEP_NMI_VEC as a previous stage would and grade the ROM's handling."""

    seed = None

    def _vector(self) -> tuple[int, int]:
        dut = cocotb.top
        return self.rd(dut.nmi_vec_probe_o), self.rd(dut.nmi_vec_lock_probe_o)

    def _assert_rom_owns_vector(self, what: str) -> None:
        vec, lock = self._vector()
        want = self.syms["rom_nmi_halt"]
        assert (vec, lock) == (want, 0), (
            f"{what}: SEP_NMI_VEC 0x{vec:08x} lock {lock}; the ROM leaves rom_nmi_halt "
            f"0x{want:08x}, unlocked"
        )

    async def run_scenario(self) -> None:
        name = cocotb.plusargs.get("nmi_reentry_case")
        assert name in _CASES, f"+nmi_reentry_case={name!r}; expected one of {_CASES}"
        self.logger.info("CHK-CASE: NMI vector reentry case %s", name)
        first = await self.start_reentry()
        await getattr(self, f"_run_{name}")(first)

    async def _run_clean(self, first: Epoch) -> None:
        await self.expect_checks_passed(first, "full reset")
        self._assert_rom_owns_vector("full reset")
        self.logger.info("CHK-NMI-REENTRY-CLEAN PASS: SEP_NMI_VEC = rom_nmi_halt, unlocked")

    async def _run_locked(self, first: Epoch) -> None:
        dut = cocotb.top
        writes: list[int] = []

        async def count_vector_writes() -> None:
            while True:
                await ClockCycles(dut.clk_i, 1)
                if self.rd(dut.nmi_vec_aw_o):
                    writes.append(self._mon.cycle)

        cocotb.start_soon(count_vector_writes())
        ep = await self.seed_and_reset(nmi=(_RESET_VECTOR, True))
        await self.expect_reset_check_halt(
            ep, rom_err_word("ROM_ERR_NMI_VECTOR_UNVERIFIED_CODE"), "locked vector"
        )
        assert self._vector() == (_RESET_VECTOR, 1), (
            f"SEP_NMI_VEC/lock read {self._vector()} after the halt, not the locked "
            f"0x{_RESET_VECTOR:08x}"
        )
        assert not [c for c in writes if c >= ep.start], (
            f"the ROM wrote SEP_NMI_VEC at cycles {writes} although it was locked"
        )
        self.logger.info(
            "CHK-NMI-REENTRY-LOCKED PASS: halt 0x%08x, vector left at 0x%08x, no write",
            rom_err_word("ROM_ERR_NMI_VECTOR_UNVERIFIED_CODE"),
            _RESET_VECTOR,
        )

    async def _run_stale_unlocked(self, first: Epoch) -> None:
        dut = cocotb.top
        seen: list[int] = []

        async def watch_vector_writes() -> None:
            while True:
                await ClockCycles(dut.clk_i, 1)
                if self.rd(dut.nmi_vec_aw_o):
                    seen.append(self._mon.cycle)

        cocotb.start_soon(watch_vector_writes())
        ep = await self.seed_and_reset(nmi=(_STALE_VECTOR, False))
        await self.expect_checks_passed(ep, "stale unlocked vector")
        # The write probe must see the ROM's write, or its silence in `locked` would prove
        # nothing.
        assert [c for c in seen if c >= ep.start], "no SEP_NMI_VEC write seen after the reset"
        self._assert_rom_owns_vector("stale unlocked vector")
        self.logger.info(
            "CHK-NMI-REENTRY-STALE PASS: 0x%08x replaced by rom_nmi_halt, unlocked",
            _STALE_VECTOR,
        )

    async def _wait_for_close_pass(self, ep: Epoch) -> None:
        lo, hi = self.syms["inbound_rules_close"], self.syms["dma_requiesce"]
        await self.wait_for(
            lambda: any(lo <= pc < hi for pc in ep.pcs),
            f"a retirement in the close pass [0x{lo:08x}, 0x{hi:08x})",
            self.RUNTIME_INIT_LIMIT,
        )

    async def _pulse_nmi(self) -> None:
        dut = cocotb.top
        dut.nmi_force_i.value = 1
        await ClockCycles(dut.clk_i, _NMI_PULSE_CYCLES)
        dut.nmi_force_i.value = 0

    async def _run_nmi_on_cold_path(self, first: Epoch) -> None:
        lo = self.syms["inbound_rules_close"]
        ep = await self.seed_and_reset(nmi=(_STALE_VECTOR, False))
        await self._wait_for_close_pass(ep)
        await self._pulse_nmi()
        await self.expect_reset_check_halt(
            ep, rom_err_word("ROM_ERR_UNEXPECTED_NMI_CODE"), "NMI on the cold path"
        )
        assert _STALE_VECTOR not in ep.pcs, (
            f"the CPU retired at the vector the previous stage left, 0x{_STALE_VECTOR:08x}"
        )
        nmi_halt = self.syms["rom_nmi_halt"]
        assert nmi_halt in ep.pcs, (
            f"rom_nmi_halt 0x{nmi_halt:08x} never retired; PCs after the close pass: "
            f"{hx(sorted(pc for pc in ep.pcs if pc >= lo))[:16]}"
        )
        self.logger.info(
            "CHK-NMI-REENTRY-COLD-PATH PASS: NMI in the close pass went to rom_nmi_halt "
            "0x%08x, not 0x%08x",
            nmi_halt,
            _STALE_VECTOR,
        )

    async def _run_vector_rewritten(self, first: Epoch) -> None:
        dut = cocotb.top
        iccm: list[tuple[int, int]] = []

        async def watch_iccm() -> None:
            while True:
                await ClockCycles(dut.clk_i, 1)
                if self.rd(dut.cpu_trace_valid_o):
                    pc = self.rd(dut.cpu_trace_addr_o)
                    if RANGE_BASE <= pc < RANGE_END:
                        iccm.append((pc, self.rd(dut.dbg_cpu_trace_exc_o)))

        ep = await self.seed_and_reset()
        await self._wait_for_close_pass(ep)
        cocotb.start_soon(watch_iccm())
        await self.deposit_nmi_vec(_STALE_VECTOR, False)
        await self._pulse_nmi()
        what = "NMI through a rewritten vector"
        await self.wait_for(
            lambda: VERDICT_FAIL in ep.vals(ep.verdict),
            f"FAIL verdict 0x{VERDICT_FAIL:08x} after the NMI ({what})",
            self.RUNTIME_INIT_LIMIT,
        )
        quiesce = await self.observe_quiesce(STATUS_GENERAL_EXCEPTION)
        st = ep.vals(ep.status)
        assert not self.platform_check_words(ep), (
            f"{what}: cold_scratch[1] went {hx(st)}; the NMI must precede the step that "
            f"checks the vector"
        )
        exc = st[st.index(STATUS_GENERAL_EXCEPTION) :] if STATUS_GENERAL_EXCEPTION in st else []
        # mtval and mepc are both the vector, and the epoch records only changes.
        assert exc[1:] == [_MCAUSE_INSN_ACCESS_FAULT, _STALE_VECTOR, STATUS_GENERAL_EXCEPTION], (
            f"{what}: trap_vector_early reported {hx(exc)}; expected an instruction access "
            f"fault (mcause {_MCAUSE_INSN_ACCESS_FAULT}) at 0x{_STALE_VECTOR:08x}"
        )
        assert iccm == [(_STALE_VECTOR, 1)], (
            f"{what}: ICCM trace entries (pc, exception) {[(hex(p), e) for p, e in iccm]}; "
            f"expected only the faulted fetch at 0x{_STALE_VECTOR:08x}"
        )
        assert ep.vals(ep.verdict) == [VERDICT_FAIL], (
            f"{what}: cold_scratch[0] went {hx(ep.vals(ep.verdict))}, not one FAIL verdict"
        )
        assert ep.vals(ep.cold7) == [SLOT_POISON], (
            f"{what}: cold_scratch[7] went {hx(ep.vals(ep.cold7))}; trap_vector_early must "
            f"poison it once with 0x{SLOT_POISON:08x}"
        )
        assert ep.dccm_first is None, f"{what}: DCCM access at cycle {ep.dccm_first}"
        self.assert_hung(quiesce, STATUS_GENERAL_EXCEPTION)
        lo, hi = self.syms["trap_vector_early"], self.syms["trap_vector"]
        assert quiesce["pcs"] and all(lo <= pc < hi for pc in quiesce["pcs"]), (
            f"{what}: the spin PCs {hx(sorted(quiesce['pcs']))} are outside "
            f"trap_vector_early [0x{lo:08x}, 0x{hi:08x})"
        )
        await self.expect_halt_is_final(STATUS_GENERAL_EXCEPTION, what)
        self.logger.info(
            "CHK-NMI-REENTRY-REWRITTEN PASS: NMI through 0x%08x faulted into "
            "trap_vector_early, slot poisoned, halt final",
            _STALE_VECTOR,
        )
