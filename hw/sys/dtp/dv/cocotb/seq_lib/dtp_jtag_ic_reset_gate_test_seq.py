# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for dtp_jtag_ic_reset_gate_test."""

from __future__ import annotations

import random
from collections.abc import Mapping

from env.dtp_dbg_disable import DBG_DISABLE_FIELDS, format_dbg_disable, full_dbg_disable
from env.dtp_dv_cfg import DTP_IC_RESET_EXT_GATE, DTP_IC_RESET_SMC_GATE

from .dtp_debug_tdr_base_test_seq import (
    DBG_PIN_CHECK_ID,
    DBG_TDR_CHECK_ID,
    IC_RESET_GATE_CHECK_ID,
    IC_RESET_PORTS,
    dtp_debug_tdr_base_test_seq,
)

# The levels that gate an IC_RESET override in the bench configuration.
GATING_LEVELS: frozenset[str] = frozenset(
    {"stap_sep"} | ({"stap_smc"} if DTP_IC_RESET_SMC_GATE else set()) | DTP_IC_RESET_EXT_GATE
)


class dtp_jtag_ic_reset_gate_test_seq(dtp_debug_tdr_base_test_seq):
    """Check the lifecycle gate of the IC_RESET overrides in the default build.

    Each level vector is judged twice: in the time step that drives it, before
    any TCK or clk_i edge, because the gate has no flop and no synchronizer;
    and again after the vector settles through the synchronizers of the other
    paths. A closed gate leaves ``.val``, the TDR and its capture alone, so
    an override acts again when its level opens, with no new TDR write.
    ``sep_dmi_core_enable_o`` is 1 at every level vector in this build.
    """

    def directed_level_vectors(self) -> list[dict[str, int]]:
        """Each gating level alone, every gating level, every other level, and every level."""
        vectors = [full_dbg_disable({name: 1}) for name in sorted(GATING_LEVELS)]
        vectors.append(full_dbg_disable(dict.fromkeys(GATING_LEVELS, 1)))
        others = [name for name in DBG_DISABLE_FIELDS if name not in GATING_LEVELS]
        vectors.append(full_dbg_disable(dict.fromkeys(others, 1)))
        vectors.append(full_dbg_disable(dict.fromkeys(DBG_DISABLE_FIELDS, 1)))
        return vectors

    async def check_gate_outputs(
        self,
        reset_enable: Mapping[str, int],
        reset_control: Mapping[str, int],
        levels: Mapping[str, int],
        *,
        context: str,
    ) -> None:
        """Sample the slice outputs and ``sep_dmi_core_enable`` and record them."""
        item = await self.sample_observables()
        expected = self.expected_ic_reset_outputs(reset_enable, reset_control, levels)
        for name, value in expected.items():
            self.family_check(
                IC_RESET_GATE_CHECK_ID, name, item.signals[name], value, context=context
            )
        self.family_check(
            DBG_PIN_CHECK_ID,
            "sep_dmi_core_enable",
            item.signals["sep_dmi_core_enable"],
            1,
            context=context,
        )

    async def apply_levels(
        self,
        levels: Mapping[str, int],
        reset_enable: Mapping[str, int],
        reset_control: Mapping[str, int],
        *,
        context: str,
    ) -> None:
        """Drive a level vector and judge the outputs before and after it settles."""
        self.log.info("Drive dbg_disable %s", format_dbg_disable(levels))
        await self.wait_sys_falling_edge()
        self.cfg.tb_if.set_dbg_disable_vector(levels)
        await self.check_gate_outputs(
            reset_enable, reset_control, levels, context=f"{context} in the drive time step"
        )
        await self.wait_dbg_disable_sync()
        await self.check_gate_outputs(
            reset_enable, reset_control, levels, context=f"{context} after settling"
        )

    async def check_tdr_unchanged(self, written: int, *, context: str) -> None:
        """Read IC_RESET back, writing the same image, and record it against ``written``."""
        observed = await self.read_ic_reset(shift_value=written)
        self.family_check(
            DBG_TDR_CHECK_ID, "IC_RESET under the levels", observed, written, context=context
        )

    async def check_directed_vectors(
        self,
        vectors: list[dict[str, int]],
        reset_enable: dict[str, int],
        reset_control: dict[str, int],
        written: int,
    ) -> None:
        """Close each vector over the written image, read IC_RESET back, and reopen."""
        all_open = full_dbg_disable({})
        for idx, levels in enumerate(vectors, start=1):
            context = f"directed#{idx} {format_dbg_disable(levels)}"
            self.log_iteration(idx, len(vectors), "%s", context)
            await self.apply_levels(levels, reset_enable, reset_control, context=context)
            await self.check_tdr_unchanged(written, context=context)
            await self.apply_levels(
                all_open, reset_enable, reset_control, context=f"{context} reopened"
            )

    async def run_random_iterations(
        self,
        rng: random.Random,
        reset_enable: dict[str, int],
        reset_control: dict[str, int],
    ) -> None:
        """Write seeded random images and drive random level vectors in random order.

        ``reset_enable`` and ``reset_control`` are the image IC_RESET holds at
        the start. A vector driven before the write is judged with the image
        it replaces.
        """
        for idx in range(1, self.random_count + 1):
            next_enable = {name: rng.randint(0, 1) for name in IC_RESET_PORTS}
            next_control = {name: rng.randint(0, 1) for name in IC_RESET_PORTS}
            levels = {name: rng.randint(0, 1) for name in DBG_DISABLE_FIELDS}
            levels_first = rng.randint(0, 1) == 1
            context = (
                f"random#{idx} enable={next_enable} control={next_control} "
                f"levels_first={int(levels_first)} {format_dbg_disable(levels)}"
            )
            self.log_iteration(idx, self.random_count, "%s", context)
            if levels_first:
                await self.apply_levels(levels, reset_enable, reset_control, context=context)
            reset_enable, reset_control = next_enable, next_control
            written = await self.write_ic_reset(
                reset_hold=1, reset_enable=reset_enable, reset_control=reset_control
            )
            await self.wait_sys_cycles()
            if not levels_first:
                await self.apply_levels(levels, reset_enable, reset_control, context=context)
            await self.check_gate_outputs(
                reset_enable, reset_control, levels, context=f"{context} after the write"
            )
            await self.check_tdr_unchanged(written, context=context)

    async def body(self) -> None:
        self.log_banner("IC_RESET Override Gate")
        await self.attach_family_checker(
            {IC_RESET_GATE_CHECK_ID, DBG_TDR_CHECK_ID, DBG_PIN_CHECK_ID}
        )
        rng = self.rng("ic_reset_gate")
        all_open = full_dbg_disable({})
        default_enable = dict.fromkeys(IC_RESET_PORTS, 1)
        default_control = dict.fromkeys(IC_RESET_PORTS, 1)

        self.log_step(1, "Reset the TAP, open every level, and override every slice")
        await self.reset_to_tlr()
        await self.apply_levels(all_open, default_enable, default_control, context="after reset")
        reset_enable = dict.fromkeys(IC_RESET_PORTS, 0)
        reset_control = dict.fromkeys(IC_RESET_PORTS, 0)
        written = await self.write_ic_reset(
            reset_hold=1, reset_enable=reset_enable, reset_control=reset_control
        )
        await self.wait_sys_cycles()
        await self.check_gate_outputs(
            reset_enable, reset_control, all_open, context="overrides written"
        )

        self.log_step(2, "Close the directed level vectors, each followed by every level open")
        vectors = self.directed_level_vectors()
        await self.check_directed_vectors(vectors, reset_enable, reset_control, written)

        self.log_step(3, "Run seeded random images and level vectors in random order")
        await self.run_random_iterations(rng, reset_enable, reset_control)

        self.log_step(4, "Open every level and restore the IC_RESET default")
        await self.write_ic_reset(
            reset_hold=1, reset_enable=default_enable, reset_control=default_control
        )
        await self.apply_levels(all_open, default_enable, default_control, context="restored")

        self.log_summary(
            "IC_RESET gate complete",
            gating_levels=",".join(sorted(GATING_LEVELS)),
            directed_vectors=len(vectors),
            random_iterations=self.random_count,
        )
        await self.finalize_family_checker()
