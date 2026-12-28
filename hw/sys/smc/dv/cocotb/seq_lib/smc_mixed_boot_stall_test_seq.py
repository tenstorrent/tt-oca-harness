# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO pad57 stall then JTAG override. Sticky cannot re-assert until primary reset.

The fuse-reset gate is sampled on `tb_fuse_reset_n` (`smc_fuse_reset_n_delayed_o`).
`clk_rst.adoc` (Reset Architecture): `fuse_reset_n` "releases once fuse sensing completes, the
qualified `ext_boot_seq_done_i` is set and any boot stall ends". With the stall held by pad 57
alone, fuse sense done at 1 and the bench driving `ext_boot_seq_done_i` at 1 from time 0, the
delayed fuse reset and the warm reset must read 0 and the primary reset 1 on every edge of a
window. The JTAG override then ends the stall and changes nothing else; the delayed fuse reset
must still be 0 on the edge the combined stall first reads 0 and must rise within a bound after
it. The qualified `ext_boot_seq_done_i` is not a bench signal: that it is set in the window
is taken from the release, which follows the end of the stall with that input unchanged.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from .smc_addr_map import smc_addr
from .smc_csr_seq_utils import SmcCsrSeq

# prim_sync3 (3) -> two-sample release (1) -> sticky flop (1). Fail-closed stay window.
_LOCKOUT_CYCLES = 16
# Edges of the fuse-gate window under the stall, taken after fuse sense done reads 1. The
# 16-stage delay of smc_fuse_reset_n_delayed_o (port_table.adoc) is a fraction of it.
_GATE_WINDOW_CYCLES = 256
# From the edge the combined stall first reads 0 to tb_fuse_reset_n at 1. No document gives a
# latency; the lower bound is the 16-stage delay, the upper bound is a liveness ceiling.
_FUSE_DELAY_STAGES = 16
_FUSE_RELEASE_BOUND_CYCLES = 64
_SENSE_BOUND_CYCLES = 200_000
SCRATCH_COLD_WARM_0 = smc_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_WARM_BASE_ADDR")


class smc_mixed_boot_stall_test_seq(SmcCsrSeq):
    """GPIO pad 57 asserts the combined stall; JTAG ovrd val=0 releases; val=1 does not re-stall."""

    def __init__(self, name: str = "smc_mixed_boot_stall_test_seq") -> None:
        super().__init__(name)
        self.gpio_gate_ok = False
        self.fuse_held_edges = 0
        self.fuse_release_edges: int | None = None
        self.ovrd_release_ok = False
        self.val1_lockout_ok = False
        self.ovrd_drop_ok = False

    async def _wait_pin(self, sig, expect: int, label: str, bound: int) -> None:
        clk = cocotb.top.clk_smc_i
        last = None
        for _ in range(bound):
            if sig.value.is_resolvable and int(sig.value) == expect:
                return
            last = sig.value
            await RisingEdge(clk)
        raise AssertionError(f"{label}: last={last} want={expect} after {bound} smc clocks")

    async def _gate_window(self, dut) -> int:
        """Every edge of the window: stall held, sense done, primary released, fuse reset low."""
        names = (
            "tb_boot_stall_combined_o",
            "tb_fuse_sense_done",
            "rst_primary_smc_clk_no",
            "tb_fuse_reset_n",
            "tb_rst_warm_smc_clk_n",
        )
        want = (1, 1, 1, 0, 0)
        for cycle in range(_GATE_WINDOW_CYCLES):
            await RisingEdge(dut.clk_smc_i)
            values = [getattr(dut, name).value for name in names]
            assert all(v.is_resolvable for v in values), (
                f"FUSE_HELD: unresolvable sample at edge {cycle}: "
                f"{dict(zip(names, map(str, values)))}"
            )
            got = tuple(int(v) for v in values)
            assert got == want, (
                f"FUSE_HELD: edge {cycle} of {_GATE_WINDOW_CYCLES} with the stall held by pad 57 "
                f"read {dict(zip(names, got))}, expected {dict(zip(names, want))}"
            )
        return _GATE_WINDOW_CYCLES

    async def _stay(self, dut, combined_expect: int, label: str) -> None:
        clk = dut.clk_smc_i
        for cycle in range(_LOCKOUT_CYCLES):
            await RisingEdge(clk)
            if int(dut.tb_hold_cpu_boot.value) != 1:
                raise AssertionError(f"{label}: pad hold dropped at {cycle}")
            if not dut.tb_gpio_pad57.value.is_resolvable:
                raise AssertionError(f"{label}: pad57 unresolvable at {cycle}")
            if int(dut.tb_gpio_pad57.value) != 1:
                raise AssertionError(f"{label}: pad57 not high at {cycle}")
            if not dut.tb_boot_stall_combined_o.value.is_resolvable:
                raise AssertionError(f"{label}: combined unresolvable at {cycle}")
            if int(dut.tb_boot_stall_combined_o.value) != combined_expect:
                raise AssertionError(
                    f"{label}: combined={int(dut.tb_boot_stall_combined_o.value)} "
                    f"want={combined_expect} at {cycle}"
                )

    async def body(self) -> None:
        dut = cocotb.top
        assert int(dut.tb_hold_cpu_boot.value) == 1, (
            "+smc_hold_cpu_boot required so pad 57 is held from t=0"
        )

        await self._wait_pin(dut.tb_boot_stall_combined_o, 1, "HOLD_COMBINED", 2000)
        assert int(dut.tb_boot_stall_jtag_ovrd_i.value) == 0, (
            "JTAG ovrd active; GPIO-alone not proven"
        )
        self.gpio_gate_ok = True
        cocotb.log.info(
            "CHK-MIXED-BOOT-STALL-GPIO: combined=1 ovrd=0 pad57 held (GPIO-alone stall)"
        )

        # The two other terms of the fuse-reset release: fuse sense done, and the bench's
        # ext_boot_seq_done_i, which is 1 from time 0 unless +smc_hold_ext_boot is given.
        await self._wait_pin(dut.tb_fuse_sense_done, 1, "SENSE_DONE", _SENSE_BOUND_CYCLES)
        assert int(dut.tb_hold_ext_boot.value) == 0, (
            "tb_hold_ext_boot is 1: ext_boot_seq_done_i is held 0, so a low fuse reset would "
            "not show the stall gate"
        )
        self.fuse_held_edges = await self._gate_window(dut)
        assert int(dut.tb_boot_stall_jtag_ovrd_i.value) == 0, "JTAG ovrd active in the window"
        cocotb.log.info(
            "CHK-MIXED-BOOT-STALL-FUSE-HELD: tb_fuse_reset_n=0 and tb_rst_warm_smc_clk_n=0 on "
            "%d of %d clk_smc_i edges with combined=1, tb_fuse_sense_done=1, "
            "rst_primary_smc_clk_no=1, tb_hold_ext_boot=0 and ovrd=0",
            self.fuse_held_edges,
            _GATE_WINDOW_CYCLES,
        )

        dut.tb_boot_stall_jtag_val_i.value = 0
        dut.tb_boot_stall_jtag_ovrd_i.value = 1
        await self._wait_pin(dut.tb_boot_stall_combined_o, 0, "OVRD_COMBINED", 2000)
        assert int(dut.tb_hold_cpu_boot.value) == 1, "pad hold dropped during JTAG ovrd"
        self.ovrd_release_ok = True
        cocotb.log.info("CHK-MIXED-BOOT-STALL-OVRD: ovrd=1 val=0 combined=0 pad57 held")

        frst_at_fall = dut.tb_fuse_reset_n.value
        assert frst_at_fall.is_resolvable and int(frst_at_fall) == 0, (
            f"FUSE_RELEASE: tb_fuse_reset_n={frst_at_fall} on the edge the combined stall first "
            "read 0; the delayed fuse reset did not wait for the end of the stall"
        )
        rise = None
        for cycle in range(1, _FUSE_RELEASE_BOUND_CYCLES + 1):
            await RisingEdge(dut.clk_smc_i)
            value = dut.tb_fuse_reset_n.value
            if value.is_resolvable and int(value) == 1:
                rise = cycle
                break
        assert rise is not None, (
            f"FUSE_RELEASE: tb_fuse_reset_n={dut.tb_fuse_reset_n.value} "
            f"{_FUSE_RELEASE_BOUND_CYCLES} clk_smc_i edges after the combined stall read 0"
        )
        assert rise >= _FUSE_DELAY_STAGES, (
            f"FUSE_RELEASE: tb_fuse_reset_n rose {rise} edges after the combined stall read 0, "
            f"sooner than its {_FUSE_DELAY_STAGES}-stage delay"
        )
        assert int(dut.tb_fuse_sense_done.value) == 1 and int(dut.tb_hold_ext_boot.value) == 0
        self.fuse_release_edges = rise
        cocotb.log.info(
            "CHK-MIXED-BOOT-STALL-FUSE-RELEASE: tb_fuse_reset_n was 0 on the edge combined first "
            "read 0 and rose %d clk_smc_i edges later (delay %d stages, bound %d); the JTAG "
            "override was the only input changed",
            rise,
            _FUSE_DELAY_STAGES,
            _FUSE_RELEASE_BOUND_CYCLES,
        )

        # With pad57 held, the GPIO stall holds combined at 1 before the release
        # and the sticky lockout holds it at 0 after it, so val=1 cannot be shown
        # to re-assert a stall: this leg checks the lockout only.
        dut.tb_boot_stall_jtag_val_i.value = 1
        await self._stay(dut, combined_expect=0, label="VAL1")
        self.val1_lockout_ok = True
        cocotb.log.info(
            "CHK-MIXED-BOOT-STALL-VAL1: after the ovrd release, driving val=1 for "
            "%d cycles did not re-stall -- the release is sticky. This does NOT "
            "claim val=1 asserts a stall; that direction is unreachable here.",
            _LOCKOUT_CYCLES,
        )

        dut.tb_boot_stall_jtag_val_i.value = 0
        dut.tb_boot_stall_jtag_ovrd_i.value = 0
        await self._stay(dut, combined_expect=0, label="DROP")
        self.ovrd_drop_ok = True
        cocotb.log.info("CHK-MIXED-BOOT-STALL-DROP: combined stayed 0 after ovrd drop")

        await self.wait_fuse_sense_done()
        got = await self.csr_read("SCRATCH_COLD_WARM_0", SCRATCH_COLD_WARM_0, expected=0)
        cocotb.log.info("CHK-MIXED-BOOT-STALL-WARM: SCRATCH_COLD_WARM_0=0x%x", got)
        cocotb.log.info(
            "CHK-MIXED-BOOT-STALL-BASIC: gpio=%s ovrd=%s val1=%s drop=%s",
            self.gpio_gate_ok,
            self.ovrd_release_ok,
            self.val1_lockout_ok,
            self.ovrd_drop_ok,
        )
