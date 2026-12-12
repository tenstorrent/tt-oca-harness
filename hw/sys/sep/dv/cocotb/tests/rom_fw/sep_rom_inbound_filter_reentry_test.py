# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Inbound filter rules left by a previous stage, met by the ROM after a CPU-only reset.

Each case cold boots the production ROM, deposits inbound filter rule storage through the
testbench while the ROM runs its DCCM scrub, deposits ``cold_scratch[7]`` = 0, and pulses
``wdt_rst_ni_i`` alone. The filter keeps its state across that reset, so the second ROM
run meets the rules on its cold path (rom.adoc SEP-ROM-CPU-180):

* every enabled, unlocked rule reads disabled before the ROM's first DCCM access, and the
  run reaches the C runtime;
* an enabled, locked rule halts the ROM with ``0x0F01A1ii`` (the first such index), after
  the unlocked rules are closed;
* a rule that stays enabled after the close pass halts with ``0x0F01A2ii``.

``+inbound_reentry_case`` selects the case. ``glitched_read`` makes the first of the two
close-pass reads of rule 8 return it disabled; ``stuck`` holds rule 2's enable at 1.
``clean`` seeds nothing and checks that the ROM writes no filter register.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env.sep_manifest_mutate import rom_err_word
from rom_fw.sep_warm_dispatch_base import InboundRule, hx, sep_warm_dispatch_base

_LOCKED = "ROM_ERR_INBOUND_RULE_LOCKED_BASE"
_STUCK = "ROM_ERR_INBOUND_RULE_STUCK_BASE"


@dataclass(frozen=True)
class _Case:
    rules: tuple[InboundRule, ...] = ()
    # Halt code macro and rule index, or None when the run must pass the checks.
    halt: tuple[str, int] | None = None
    # Rules that must read disabled when the ROM first touches DCCM, or at the halt.
    closed: tuple[int, ...] = ()
    hold: int = 0
    glitch: int = 0


def _open(i: int) -> InboundRule:
    return InboundRule(i)


def _locked(i: int, enabled: bool = True) -> InboundRule:
    return InboundRule(i, enabled=enabled, locked=True)


_CASES = {
    "open_unlocked": _Case((_open(1),), closed=(1,)),
    "last_rule": _Case((_open(15),), closed=(15,)),
    "several_open": _Case((_open(0), _open(7), _open(15)), closed=(0, 7, 15)),
    "locked": _Case((_locked(5),), halt=(_LOCKED, 5)),
    "locked_and_open": _Case((_open(3), _locked(9)), halt=(_LOCKED, 9), closed=(3,)),
    "two_locked": _Case((_locked(4), _locked(11)), halt=(_LOCKED, 4)),
    "locked_disabled": _Case((_locked(6, enabled=False),)),
    "stuck": _Case((_open(2),), halt=(_STUCK, 2), hold=1 << 2),
    "glitched_read": _Case((_open(8),), closed=(8,), glitch=1 << 8),
    "clean": _Case(),
}


@pyuvm.test()
class sep_rom_inbound_filter_reentry_test(sep_warm_dispatch_base):
    """Seed inbound rules, raise a CPU-only reset, and grade the ROM's cold path."""

    seed = None

    async def run_scenario(self) -> None:
        name = cocotb.plusargs.get("inbound_reentry_case")
        assert name in _CASES, f"+inbound_reentry_case={name!r}; expected one of {sorted(_CASES)}"
        case = _CASES[name]
        dut = cocotb.top
        self.logger.info("CHK-CASE: inbound reentry case %s: %s", name, case)

        await self.start_reentry()
        for rule in case.rules:
            await self.deposit_inbound_rule(rule)
        # After the deposits: a deposit releases its force, which would drop the hold.
        dut.inbound_rule_hold_enabled_i.value = case.hold
        dut.inbound_rule_glitch_read_i.value = case.glitch
        writes: list[int] = []

        async def count_filter_writes() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                if self.rd(dut.inbound_rule_aw_o):
                    writes.append(self._mon.cycle)

        cocotb.start_soon(count_filter_writes())
        ep = await self.seed_and_reset()

        if case.halt is None:
            await self.wait_for(
                lambda: ep.dccm_first is not None,
                "the first DCCM access after the reset",
                self.RUNTIME_INIT_LIMIT,
            )
            at_dccm = self.rd(dut.inbound_rule_enabled_o)
            await self.expect_checks_passed(ep, name)
        else:
            macro, index = case.halt
            await self.expect_reset_check_halt(ep, rom_err_word(macro, index), name)
            at_dccm = self.rd(dut.inbound_rule_enabled_o)

        for i in case.closed:
            assert not at_dccm & (1 << i), (
                f"rule {i} reads enabled (inbound_rule_enabled_o 0x{at_dccm:04x}) when the ROM "
                f"first touched DCCM or halted; the close pass must disable it"
            )
        if case.hold:
            assert at_dccm & case.hold, "the held enable was released before the check"
        if case.glitch:
            fired = self.rd(dut.inbound_rule_glitch_fired_o)
            assert fired & case.glitch, (
                f"inbound_rule_glitch_fired_o 0x{fired:04x}: the armed read of the rule never "
                f"happened, so the case proved nothing about a glitched read"
            )
        run_writes = [c for c in writes if c >= ep.start]
        if name == "clean":
            assert not run_writes, (
                f"the ROM wrote the inbound filter at cycles {writes}; with every rule "
                f"disabled the checks only read"
            )
        elif case.closed:
            # The write probe must see the close-pass writes, or its silence in `clean`
            # would prove nothing.
            assert run_writes, "no inbound filter write seen although the ROM closed a rule"
        self.logger.info(
            "CHK-INBOUND-REENTRY-%s PASS: status %s, rules enabled at the check 0x%04x",
            name.upper().replace("_", "-"),
            hx(ep.vals(ep.status)),
            at_dccm,
        )
