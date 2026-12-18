# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The CLA global clock-halt request is held until the SMC primary reset.

`hw/sys/smc/doc/dfd.adoc` (the paragraph on `xtrig_clk_halt_mask`): "A
halt-clock action sets a request that is held until the SMC primary reset:
`CDbgEapStatus`, `EnableEap`, `EnableCla` and `DisableGlobalClockHalt` do not
release it, and the mask and `tdr_dbg_ctrl_clock_stop_en_i` gate the output
without clearing it." The same paragraph gives the mask: bit 0 of
`xtrig_clk_halt_mask` masks the halt-clock output.

The leaf fires the clock-halt action, then takes each of the four named
controls away in turn and requires the request to read 1 after every one.
Every `CDbgClaCtrlStatus` write is read back and its `EnableCla`, `EnableEap`
and `DisableGlobalClockHalt` bits compared with the written ones, and the
`CDbgNode0Eap0` write that drops the action is read back the same way
(`dfd_cla.rdl`: these fields are `sw = rw`), so a sample is taken with the
control it names removed. The leaf clears the mask and requires 0, sets it
again and requires 1, which is the gate that does not clear. It then applies
the SMC primary reset through the cool-reset pin (`clk_rst.adoc`: the filtered
pin request feeds the primary reset), writes the mask bit, the pair and the
control word of the last hold sample again, reads each back, and requires 0:
`DEBUG_CTRL`, `CDbgNode0Eap0` and `CDbgClaCtrlStatus` hold the same values at
the two samples. `CDbgEapStatus`, the fourth register the leaf writes, takes
only the W2C write; `Node0Eap0` reads 0 after that write and at the sample
after the reset.

The action that raises the request is found by walking `Action0` upward from
0, and the first code that raises it has to be 1, the clock-halt code of
`dfd.adoc` Action Codes (`CHK-CLA-ACTION-CODE`).

The request is observed on the wrapper's `halt_clock_global_or_o` with
`DEBUG_CTRL.xtrig_clk_halt_mask` bit 0 set and `tdr_dbg_ctrl_clock_stop_en_i`
low. With the request held and the mask set, the leaf then drives the enable
from `tb_tdr_dbg_ctrl_clock_stop_en` midway between two `clk_smc_i` rising
edges. The same paragraph of `dfd.adoc` synchronizes the enable into
`clk_smc_i` and registers the clocks-stopped output there, so a change of the
enable reaches the output on the fourth `clk_smc_i` rising edge after it. The
leaf requires the output to read the old value until that edge and the new one
from it, for a rise, a fall and a second rise, with the request held
throughout. After the first rise PLIC source 321 (raw bit 320, `interrupts.adoc`)
has to read pending (`CHK-CLA-CLOCK-STOP-EN-SYNC`). The enable and the mask are
cleared at the end.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env.smc_reset_item import SmcResetItem, SmcResetOp

from .smc_cla_regmap import cla_field
from .smc_dfd_cla_action_seq_utils import (
    ACTION_CLOCK_HALT,
    SAMPLE_CYCLES,
    SmcDfdClaActionSeq,
)
from .smc_dfd_trace_accumulator_fill_test_seq import dfd_register, pack_fields
from .smc_reset_seq_base import SmcResetSeqBase

CHK_HOLD = "CHK-CLA-CLOCK-HALT-HOLD"
CHK_MASK = "CHK-CLA-CLOCK-HALT-MASK-GATE"
CHK_RESET = "CHK-CLA-CLOCK-HALT-PRIMARY-RESET"
CHK_EN_SYNC = "CHK-CLA-CLOCK-STOP-EN-SYNC"
# dfd.adoc: the enable reaches the clocks-stopped output on this clk_smc_i
# rising edge after it changes.
_EN_SYNC_EDGE = 4
_PENDING_POLLS = 4
# dfx_ctrl_status.rdl DEBUG_CTRL.xtrig_clk_halt_mask: bit 0 passes the halt request.
_HALT_MASK_LOWEST = 0x1
# clk_ref_i edges. The assert bound exceeds the cool reset's 32-sample
# de-glitch window; the release bound covers the release and warm re-release.
_COOL_ASSERT_BOUND_REF = 400
_COOL_RELEASE_BOUND_REF = 4000
# The four controls dfd.adoc names as not releasing the request, in the order
# the leaf takes them away.
_HOLD_PHASES = (
    "action_dropped",
    "after_w2c",
    "after_eap_disable",
    "after_global_halt_disable",
    "after_cla_disable",
)


class smc_dfd_cla_clock_halt_hold_test_seq(SmcResetSeqBase, SmcDfdClaActionSeq):
    """Fire the clock-halt action, remove each control, gate with the mask, reset."""

    def __init__(self, name: str = "smc_dfd_cla_clock_halt_hold_test_seq") -> None:
        super().__init__(name)
        self.dispatch_reset = None
        self.held: dict[str, int] = {}
        self.ctrl_readbacks = 0
        self.pair_readbacks = 0

    async def _dispatch_reset_item(self, item: SmcResetItem) -> None:
        await self.dispatch_reset(item)

    async def _await_level(self, signal: str, want: int, bound: int, label: str) -> None:
        sig = getattr(cocotb.top, signal)
        last: int | None = None
        for _ in range(bound):
            value = sig.value
            last = int(value) if value.is_resolvable else None
            if last == want:
                return
            await RisingEdge(cocotb.top.clk_ref_i)
        raise AssertionError(
            f"{label}: {signal} never reached {want} within {bound} clk_ref_i edges "
            f"(last={'X/Z' if last is None else last})"
        )

    async def _sample(self, phase: str) -> tuple[int, int]:
        await ClockCycles(cocotb.top.clk_smc_i, SAMPLE_CYCLES)
        status = await self._status_bit(f"stop_{phase}")
        stopped = self._pin("tb_cla_halt_clock_global")
        line = (
            f"OBS-CLA-CLOCK-HALT phase={phase} status={status} stopped={stopped} "
            f"clock_stop_o={self._pin('tb_cla_clock_stop')}"
        )
        cocotb.log.info(line)
        self.samples.append(line)
        return status, stopped

    async def _hold_sample(self, phase: str) -> int:
        """Sample after one control was taken away; the request has to read 1."""
        status, stopped = await self._sample(phase)
        assert stopped == 1, (
            f"{CHK_HOLD} FAIL: halt_clock_global_or_o={stopped} at {phase}; dfd.adoc holds the "
            f"request until the SMC primary reset ({'; '.join(self.samples)})"
        )
        self.held[phase] = stopped
        return status

    async def _mask(self, value: int, label: str) -> None:
        """Write DEBUG_CTRL with force_clk_en and the mask, and read the word back."""
        debug_ctrl = dfd_register("dfx_ctrl/DEBUG_CTRL")
        values = {"force_clk_en": 1, "xtrig_clk_halt_mask": value}
        await self._write(debug_ctrl, values, label)
        got = await self._read(debug_ctrl, f"{label}_rb")
        want = pack_fields(debug_ctrl, values)
        assert got == want, (
            f"DEBUG_CTRL reads 0x{got:x} after 0x{want:x} was written ({label}); both fields "
            f"are sw=rw in dfx_ctrl_status.rdl"
        )

    async def _fields_readback(self, reg, want: dict[str, int], label: str) -> None:
        """Read `reg` and compare the named fields; dfd_cla.rdl gives each `sw = rw`."""
        word = await self._read(reg, f"{label}_rb")
        got = {}
        for name in want:
            field = cla_field(reg, name)
            got[name] = (word & field.mask) >> field.offset
        assert got == want, (
            f"{reg.path} reads {got} (word 0x{word:x}) after {want} was written ({label}); "
            f"the fields are sw = rw in dfd_cla.rdl"
        )

    async def _ctrl_set(
        self, enable_cla: int, enable_eap: int, global_halt_disable: int, label: str
    ) -> None:
        """Write CDbgClaCtrlStatus and read the three control bits back as written."""
        await self._write_ctrl(enable_cla, enable_eap, global_halt_disable, label)
        await self._fields_readback(
            self._ctrl(),
            {
                "EnableCla": enable_cla,
                "EnableEap": enable_eap,
                "DisableGlobalClockHalt": global_halt_disable,
            },
            label,
        )
        self.ctrl_readbacks += 1

    async def _pair_set(self, action: int, op: int, label: str) -> None:
        """Write CDbgNode0Eap0 with the action on a quiet relation and read it back."""
        await self._quiet(action, op, label)
        await self._fields_readback(self._eap(), {"Action0": action, "LogicalOp": op}, label)
        self.pair_readbacks += 1

    async def _enable_step(self, value: int) -> list[int]:
        """Drive the enable on a clk_smc_i falling edge; sample the output per edge."""
        await FallingEdge(cocotb.top.clk_smc_i)
        cocotb.top.tb_tdr_dbg_ctrl_clock_stop_en.value = value
        await ReadOnly()
        trace = [self._pin("tb_cla_clock_stop")]
        for _ in range(_EN_SYNC_EDGE + 2):
            await RisingEdge(cocotb.top.clk_smc_i)
            await ReadOnly()
            trace.append(self._pin("tb_cla_clock_stop"))
            assert self._pin("tb_cla_halt_clock_global") == 1, (
                f"{CHK_EN_SYNC} FAIL: halt_clock_global_or_o fell with the enable at {value}; "
                f"dfd.adoc: the enable gates the output without clearing the request"
            )
        want = [1 - value] * _EN_SYNC_EDGE + [value] * 3
        line = f"OBS-CLA-CLOCK-STOP-EN enable={value} clock_stop_o per edge={trace}"
        cocotb.log.info(line)
        self.samples.append(line)
        assert trace == want, (
            f"{CHK_EN_SYNC} FAIL: tb_cla_clock_stop read {trace} from the enable change to "
            f"clk_smc_i rising edge {_EN_SYNC_EDGE + 2} after the enable went to {value}, want "
            f"{want}; dfd.adoc synchronizes the enable into clk_smc_i and registers the output"
        )
        return trace

    async def _cool_reset(self) -> None:
        await self._send(SmcResetOp.COOL_RST_LO, item_name="cool_rst_lo")
        await self._await_level("rst_primary_smc_clk_no", 0, _COOL_ASSERT_BOUND_REF, "ASSERT")
        await self._send(SmcResetOp.COOL_RST_HI, item_name="cool_rst_hi")
        await self._await_level("rst_primary_smc_clk_no", 1, _COOL_RELEASE_BOUND_REF, "RELEASE")
        await self._await_level("tb_rst_warm_smc_clk_n", 1, _COOL_RELEASE_BOUND_REF, "RELEASE_WARM")
        await self.wait_fuse_sense_done()

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        await self._mask(_HALT_MASK_LOWEST, "halt_mask")
        await self._write(self._eap(), {}, "reset")
        await self._ctrl_set(1, 1, 0, "arm")
        armed = await self._sample("armed")
        assert armed == (0, 0), f"status={armed[0]} stopped={armed[1]} before the fire, want 0 0"
        action, activating, quiet = await self._discover(
            "tb_cla_halt_clock_global", "stop", ACTION_CLOCK_HALT
        )
        fired = await self._sample("fired")
        assert fired == (1, 1), (
            f"clock-halt action {action} with LogicalOp {activating}: status={fired[0]} "
            f"stopped={fired[1]} after the fire, want both 1"
        )

        # The four controls of dfd.adoc, taken away one at a time.
        await self._pair_set(action, quiet, "quiet")
        await self._hold_sample("action_dropped")
        await self._w2c("once")
        status = await self._hold_sample("after_w2c")
        assert status == 0, (
            f"CDbgEapStatus.Node0Eap0 still 1 after the W2C with the pair quiet (op {quiet})"
        )
        await self._ctrl_set(1, 0, 0, "eap_off")
        await self._hold_sample("after_eap_disable")
        await self._ctrl_set(1, 0, 1, "global_halt_disabled")
        await self._hold_sample("after_global_halt_disable")
        await self._ctrl_set(0, 0, 1, "cla_off")
        await self._hold_sample("after_cla_disable")
        assert tuple(self.held) == _HOLD_PHASES and all(self.held.values()), self.held
        assert (self.ctrl_readbacks, self.pair_readbacks) == (4, 1), (
            f"{self.ctrl_readbacks} CDbgClaCtrlStatus and {self.pair_readbacks} CDbgNode0Eap0 "
            f"read-backs before the hold verdict, want 4 and 1"
        )
        cocotb.log.info(
            "%s PASS: halt_clock_global_or_o read 1 after the clock-halt action dropped, after "
            "the W2C cleared CDbgEapStatus.Node0Eap0, after EnableEap was cleared, after "
            "DisableGlobalClockHalt was set and after EnableCla was cleared; CDbgNode0Eap0 and "
            "each of the %d CDbgClaCtrlStatus writes read back with the written Action0, "
            "LogicalOp, EnableCla, EnableEap and DisableGlobalClockHalt (%s)",
            CHK_HOLD,
            self.ctrl_readbacks,
            "; ".join(self.samples),
        )

        # The mask gates the output and does not clear the request.
        await self._mask(0, "halt_unmask")
        _, gated = await self._sample("mask_cleared")
        await self._mask(_HALT_MASK_LOWEST, "halt_mask_again")
        _, passed = await self._sample("mask_set_again")
        assert (gated, passed) == (0, 1), (
            f"{CHK_MASK} FAIL: halt_clock_global_or_o read {gated} with xtrig_clk_halt_mask bit 0 "
            f"clear and {passed} with it set again, want 0 then 1"
        )
        cocotb.log.info(
            "%s PASS: halt_clock_global_or_o read 0 with xtrig_clk_halt_mask bit 0 clear and 1 "
            "with it set again; DEBUG_CTRL read back as written both times",
            CHK_MASK,
        )

        # The enable, driven between clk_smc_i edges, reaches the output only
        # through the synchronizer and the output register.
        assert self._pin("tb_cla_clock_stop") == 0, "clocks-stopped output 1 with the enable low"
        await self._enable_step(1)
        pending = 0
        for _ in range(_PENDING_POLLS):
            pending = self._pin("tb_plic_pending_321")
            if pending == 1:
                break
            await RisingEdge(cocotb.top.clk_smc_i)
            await ReadOnly()
        assert pending == 1, (
            f"{CHK_EN_SYNC} FAIL: tb_plic_pending_321 still {pending} {_PENDING_POLLS} clk_smc_i "
            f"edges after the clocks-stopped output rose"
        )
        await self._enable_step(0)
        await self._enable_step(1)
        cocotb.log.info(
            "%s PASS: with the request held and xtrig_clk_halt_mask bit 0 set, the "
            "clocks-stopped output followed each enable change driven between clk_smc_i edges "
            "on clk_smc_i rising edge %d after it, for a rise, a fall and a second rise, and "
            "PLIC source 321 read pending after the first rise (%s)",
            CHK_EN_SYNC,
            _EN_SYNC_EDGE,
            "; ".join(self.samples[-3:]),
        )
        await FallingEdge(cocotb.top.clk_smc_i)
        cocotb.top.tb_tdr_dbg_ctrl_clock_stop_en.value = 0

        # The SMC primary reset, then the mask, the pair and the control word of
        # the last hold sample, each read back.
        await self._cool_reset()
        await self._mask(_HALT_MASK_LOWEST, "halt_mask_after_reset")
        await self._pair_set(action, quiet, "quiet_after_reset")
        await self._ctrl_set(0, 0, 1, "cla_off_after_reset")
        low = 0
        for _ in range(SAMPLE_CYCLES):
            await ClockCycles(cocotb.top.clk_smc_i, 1)
            low += self._pin("tb_cla_halt_clock_global") == 0
        status, stopped = await self._sample("after_primary_reset")
        assert (low, status, stopped) == (SAMPLE_CYCLES, 0, 0), (
            f"{CHK_RESET} FAIL: after the SMC primary reset, with xtrig_clk_halt_mask bit 0, "
            f"the pair and the control word of the last hold sample, halt_clock_global_or_o "
            f"read 0 on {low} of {SAMPLE_CYCLES} cycles, then status={status} stopped={stopped}; "
            f"want {SAMPLE_CYCLES}, 0 and 0"
        )
        cocotb.log.info(
            "%s PASS: after the SMC primary reset halt_clock_global_or_o read 0 on %d of %d "
            "cycles with xtrig_clk_halt_mask bit 0, CDbgNode0Eap0 and the control word under "
            "which it read 1 before the reset, each written again and read back",
            CHK_RESET,
            low,
            SAMPLE_CYCLES,
        )
        await self._mask(0, "halt_unmask_end")
