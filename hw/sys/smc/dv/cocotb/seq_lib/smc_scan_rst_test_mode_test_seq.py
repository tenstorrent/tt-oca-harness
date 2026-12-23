# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""`scan_rst_ni` takes over the reset outputs in test mode and is ignored outside it.

`hw/sys/smc/doc/clk_rst.adoc` (Reset Unit): in test mode, `scan_rst_ni` replaces the stretched
powergood, the de-glitched cold reset, the stretched watchdog reset and every synchroniser
output. `hw/sys/smc/doc/port_table.adoc`: `test_en_i` selects `scan_rst_ni` in the reset
synchronizers and reset bypass muxes; `scan_rst_ni` is the active-low scan reset that bypasses
the reset synchronizers during DFT, tied 1 when unused.

The five reset outputs the reset agent samples are replaced ones:
`powergood_stable_o`, `rst_cold_stable_ref_clk_no`, `rst_primary_ref_clk_no`,
`rst_primary_smc_clk_no` and `rst_wdt_smc_clk_no`. `clk_rst.adoc` also has `scan_rst_ni`
replace `smc_fuse_reset_n_delayed_o`; the same-instant samples below grade it with the five.
The bench drives `scan_rst_ni` from
`tb_scan_rst_ni` and `test_en_i` from `tb_test_en_i`. `test_en_i` changes only while the cold
reset pad is asserted, as in the functional mission.

* Functional mode: `scan_rst_ni` low for a window leaves all five outputs released and a
  written scratch word in place.
* Test mode, cold reset pad held low throughout: with `scan_rst_ni` high the five outputs are
  released although the pad is low; `scan_rst_ni` low asserts all five; high releases them
  again. Each change is graded twice. One simulator time step after the pin changes, before any
  further clock edge, all five outputs already read the new level: the replacement is a mux,
  and a release through one of the four-stage synchronisers of `clk_rst.adoc` (Reset
  Synchronization) needs four edges of its clock, a release through the cold-reset filter and
  extension (Power-Good and Cold Reset) 255 reference cycles. The scoreboard handshake then
  matches at the first `clk_ref_i` edge (`SCAN_BOUND_REF_CYCLES`).
* Back in functional mode with the pad still low, the cold reset is asserted again; the pad
  release then brings the SMC up and the scratch word reads its reset value.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, Timer
from cocotb.utils import get_sim_time
from env.smc_reset_item import RESET_SAMPLE_FIELDS, SmcResetOp

from .smc_addr_map import smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_reset_seq_base import SmcResetSeqBase

#: `clk_ref_i` edges the scoreboard handshake may take to see the five outputs follow
#: `scan_rst_ni` or `test_en_i` in test mode. Derivation: `clk_rst.adoc` has `scan_rst_ni` replace
#: every synchroniser output, and `port_table.adoc` has it bypass the synchronisers, so the path
#: from the pin to an output holds no flop and the output follows in the same instant. The
#: handshake samples once before the pin write lands and then once per `clk_ref_i` edge, so its
#: first possible match is edge 1; a path through a four-stage synchroniser on `clk_ref_i` matches
#: at edge 4 at the earliest. The synchronisers on faster clocks are excluded by the same-instant
#: sample of `_instant`, which allows no clock edge at all.
SCAN_BOUND_REF_CYCLES = 1
#: The five reset outputs of the DUT, in `RESET_SAMPLE_FIELDS` order.
RESET_OUTPUTS = (
    "powergood_stable_o",
    "rst_cold_stable_ref_clk_no",
    "rst_primary_ref_clk_no",
    "rst_primary_smc_clk_no",
    "rst_wdt_smc_clk_no",
)
#: `smc_fuse_reset_n_delayed_o`, which `clk_rst.adoc` also has `scan_rst_ni` replace. The
#: scoreboard does not sample it, so only `_instant` grades it.
FUSE_DELAYED_OUTPUT = "tb_fuse_reset_n"
#: Width of every "stays there" window, two cold-reset filter lengths.
HOLD_REF_CYCLES = 64
FUSE_BOUND_CYCLES = 200_000
SCRATCH = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 0)
SCRATCH_PATTERN = 0x5CA9_A11E
SCRATCH_RESET = 0x0


def _all(level: int) -> dict[str, int]:
    """The same expected level on all five reset outputs."""
    return {f"expect_{field}": level for field in RESET_SAMPLE_FIELDS}


class smc_scan_rst_test_mode_test_seq(SmcResetSeqBase, SmcCsrSeq):
    """Drive `scan_rst_ni` in functional and in test mode and grade the five reset outputs."""

    def __init__(self, name: str = "smc_scan_rst_test_mode_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: set[str] = set()

    async def _dispatch_reset_item(self, item) -> None:
        await self.dispatch_reset(item)

    def _chk(self, token: str, text: str) -> None:
        cocotb.log.info("%s: %s", token, text)
        self.chk_seen.add(token)

    @staticmethod
    def _pins() -> str:
        dut = cocotb.top
        return (
            f"test_en_i={int(dut.tb_test_en_i.value)} scan_rst_ni={int(dut.tb_scan_rst_ni.value)} "
            f"rst_cold_ni={int(dut.rst_cold_ni.value)}"
        )

    async def _instant(self, label: str, level: int) -> str:
        """All five outputs and the delayed fuse reset read `level` one time step after the
        caller's pin write.

        No clock period fits in one step, so a level that needed a clock edge to travel is still
        the old one here. The delayed fuse reset comes from a 16-stage `clk_smc_i` pipe, so
        without a bypass it would hold its old level here.
        """
        dut = cocotb.top
        start = get_sim_time("step")
        await Timer(1, "step")
        elapsed = get_sim_time("step") - start
        assert elapsed == 1, f"{label}: {elapsed} steps passed, the sample is not same-instant"
        values = {}
        for name in (*RESET_OUTPUTS, FUSE_DELAYED_OUTPUT):
            value = getattr(dut, name).value
            assert value.is_resolvable, f"{label}: {name} unresolvable: {value}"
            values[name] = int(value)
        wrong = {name: got for name, got in values.items() if got != level}
        assert not wrong, (
            f"{label}: one time step after the pin change ({self._pins()}) these reset outputs "
            f"did not read {level}: {wrong}; the scan reset path must hold no flop"
        )
        return (
            f"{label}: all five and {FUSE_DELAYED_OUTPUT} == {level} at +1 step "
            f"({get_sim_time('ns')}ns)"
        )

    async def body(self) -> None:
        dut = cocotb.top
        try:
            await self._stimulus()
        finally:
            # A failure anywhere above must not leave the DUT in test mode or under reset for
            # the base test's teardown.
            dut.tb_test_en_i.value = 0
            dut.tb_scan_rst_ni.value = 1
            await self._send(SmcResetOp.COLD_RST_HI)

    async def _stimulus(self) -> None:
        dut = cocotb.top
        for port in ("tb_test_en_i", "tb_scan_rst_ni"):
            assert hasattr(dut, port), f"missing TB port {port}"
        assert int(dut.tb_test_en_i.value) == 0 and int(dut.tb_scan_rst_ni.value) == 1, self._pins()

        # ---- Functional mode: scan_rst_ni is not selected. ----
        await self._wait_released("ENTRY_RELEASED")
        await self.wait_fuse_sense_done(FUSE_BOUND_CYCLES)
        await self.csr_write("SCRATCH_WR", SCRATCH, SCRATCH_PATTERN)
        await self.csr_read("SCRATCH_RB", SCRATCH, expected=SCRATCH_PATTERN)
        dut.tb_scan_rst_ni.value = 0
        ignored = await self._hold_raw("FUNCTIONAL_SCAN_LOW", hold=HOLD_REF_CYCLES, **_all(1))
        functional_pins = self._pins()
        assert int(dut.tb_test_en_i.value) == 0 and int(dut.tb_scan_rst_ni.value) == 0, (
            f"the functional window must run with test_en_i=0 and scan_rst_ni=0: {functional_pins}"
        )
        dut.tb_scan_rst_ni.value = 1
        await ClockCycles(dut.clk_ref_i, 2)
        kept = await self.csr_read("SCRATCH_AFTER_SCAN_LOW", SCRATCH, expected=SCRATCH_PATTERN)
        self._chk(
            "CHK-SCAN-RST-FUNCTIONAL-IGNORED",
            f"{functional_pins} for {ignored.hold_samples} clk_ref_i samples: all five reset "
            f"outputs stayed 1 at every sample ({ignored}); SCRATCH_COLD[0] still read "
            f"0x{kept:08x} afterwards",
        )

        # ---- Enter test mode under the cold reset; the pad stays low until the end. ----
        await self._send(SmcResetOp.COLD_RST_LO)
        await self._wait_state(
            "COLD_ASSERT",
            expect_powergood_stable=1,
            expect_rst_cold_stable_ref_clk_n=0,
            expect_rst_primary_ref_clk_n=0,
            expect_rst_primary_smc_clk_n=0,
            expect_left_stable=True,
        )
        dut.tb_test_en_i.value = 1
        instants = [await self._instant("TEST_EN_RISE", 1)]
        entered = await self._wait_state(
            "TEST_MODE_SCAN_HIGH", bound=SCAN_BOUND_REF_CYCLES, **_all(1)
        )
        replace_pins = self._pins()
        held = await self._hold_raw("TEST_MODE_COLD_PAD_LOW", hold=HOLD_REF_CYCLES, **_all(1))
        self._chk(
            "CHK-SCAN-RST-REPLACES-COLD",
            f"{replace_pins}: the cold reset pad was low and the cold-stable and primary resets "
            f"asserted when test_en_i rose; {instants[0]}; the handshake matched after "
            f"{entered.wait_ref_cycles} clk_ref_i (bound {SCAN_BOUND_REF_CYCLES}) and all five "
            f"stayed 1 at all {held.hold_samples} samples with the pad still low ({held})",
        )

        # ---- Test mode: scan_rst_ni asserts and releases all five outputs. ----
        dut.tb_scan_rst_ni.value = 0
        instants.append(await self._instant("SCAN_RST_FALL", 0))
        asserted = await self._wait_state(
            "TEST_MODE_SCAN_LOW", bound=SCAN_BOUND_REF_CYCLES, **_all(0)
        )
        assert_pins = self._pins()
        low = await self._hold_raw("TEST_MODE_SCAN_LOW_HELD", hold=HOLD_REF_CYCLES, **_all(0))
        dut.tb_scan_rst_ni.value = 1
        instants.append(await self._instant("SCAN_RST_RISE", 1))
        released = await self._wait_state(
            "TEST_MODE_SCAN_RELEASE", bound=SCAN_BOUND_REF_CYCLES, **_all(1)
        )
        high = await self._hold_raw("TEST_MODE_SCAN_HIGH_HELD", hold=HOLD_REF_CYCLES, **_all(1))
        self._chk(
            "CHK-SCAN-RST-DRIVES-RESETS",
            f"{assert_pins}: {instants[1]}; the handshake matched after "
            f"{asserted.wait_ref_cycles} clk_ref_i (bound {SCAN_BOUND_REF_CYCLES}) and all five "
            f"read 0 at all {low.hold_samples} samples ({low}); scan_rst_ni=1: {instants[2]}, "
            f"with no clock edge for a synchroniser stage to use; the handshake matched after "
            f"{released.wait_ref_cycles} clk_ref_i (bound {SCAN_BOUND_REF_CYCLES}) and all five "
            f"read 1 at all {high.hold_samples} samples ({high})",
        )

        # ---- Leave test mode: the pad, still low, owns the resets again. ----
        dut.tb_test_en_i.value = 0
        back = await self._wait_state(
            "FUNCTIONAL_COLD_ASSERT",
            expect_powergood_stable=1,
            expect_rst_cold_stable_ref_clk_n=0,
            expect_rst_primary_ref_clk_n=0,
            expect_rst_primary_smc_clk_n=0,
            expect_left_stable=True,
        )
        exit_pins = self._pins()
        await self._send(SmcResetOp.COLD_RST_HI)
        await self._wait_released("COLD_RELEASE")
        await self.wait_fuse_sense_done(FUSE_BOUND_CYCLES)
        after = await self.csr_read("SCRATCH_AFTER_RESET", SCRATCH, expected=SCRATCH_RESET)
        self._chk(
            "CHK-SCAN-RST-EXIT-FUNCTIONAL",
            f"{exit_pins}: with test_en_i back at 0 and scan_rst_ni 1 the cold-stable and primary "
            f"resets read 0 after {back.wait_ref_cycles} clk_ref_i ({back}); the pad release "
            f"brought all five back to 1 and SCRATCH_COLD[0] read 0x{after:08x} (reset "
            f"0x{SCRATCH_RESET:08x}, 0x{SCRATCH_PATTERN:08x} was written before); bounded waits: "
            f"{'; '.join(self._timeout_paths)}",
        )
