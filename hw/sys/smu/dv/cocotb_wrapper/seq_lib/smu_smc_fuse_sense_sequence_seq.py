# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_smc_fuse_sense_sequence_test.

SMU-FUSE-SENSE.S1 and .S3 on the wrapper (its single profile elaborates SEP=1),
with the run mode leaving
+skip_fuse_sense unset so the SMC eFuse bank model supplies the sensed data.
The observers are armed before bring-up; this sequence scores what they
recorded: smc_fuse_sense_done_o rises once, after the SMC primary reset released
and after eFuse read traffic appeared at the SMU boundary, and
smc_fuse_reset_n_delayed_o releases at least 16 clk_smu after that rise rather
than with the cold reset.

Sources of the last compare: the fuse reset "releases once fuse sensing
completes, the qualified ``ext_boot_seq_done_i`` is set and any boot stall ends",
and drives smc_fuse_reset_n_delayed_o (``hw/sys/smc/doc/clk_rst.adoc``, "Reset
Architecture"); that output comes "16 SMC clock pipeline stages after the fuse
reset" (``hw/sys/smu/doc/port_table.adoc``). ``clk_smc_i`` is SMU ``clk_smu_i``
(``doc/integrator/src/smu-composition.adoc``). smc_fuse_sense_done_o indicates
when the sensing completes (``doc/integrator/src/smu-smc.adoc``). The documents
time the eFuse controller's signal: fuse_sense_done rises one cycle after the
sense FSM moves to ST_FINISHED (the same file, "Fuse sensing protocol", and
``hw/sys/sep/doc/otp_fuse_controller.adoc``, "Fuse Sensing and Boot Sequencing").
None says whether a stage lies between that signal and the SMU pin, so the pin
is the start point.
The leaf drives no JTAG fuse-reset override, which would release the output
without the sense.

The count is the clk_smu rising edges after the one on which
smc_fuse_sense_done_o rises, up to and including the one on which
smc_fuse_reset_n_delayed_o rises. The documents give the parts of the path: the
eFuse controller releases its reset "two ``clk_i`` cycles after fuse sense
completes" (``hw/ip/efuse/doc/architecture.adoc``), ``smc_reset_sync`` has four
stages (``clk_rst.adoc``, "Reset Synchronization"), and the output adds 16. Their
sum is 22, counted from the controller's signal. The bound is the 16 stages of the
port_table.adoc row alone, because a stage between that signal and the
smc_fuse_sense_done_o pin would shorten the count at the pins. So a path up to 6
cycles short passes, for example one without the four-stage synchronizer. The
count is logged. The sense duration depends on the eFuse model and is logged.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from seq_lib.smu_compose_helpers import sample

SENSE_BOUND_CYCLES = 200_000
DELAY_BOUND_CYCLES = 20_000
POLL_CYCLES = 64
SETTLE_CYCLES = 8
# hw/sys/smu/doc/port_table.adoc, smc_fuse_reset_n_delayed_o: "16 SMC clock pipeline stages after
# the fuse reset".
FUSE_RESET_DELAY_STAGES = 16


class smu_smc_fuse_sense_sequence_seq:
    """SMC fuse-sense completion and the delayed fuse reset that follows it."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.sb = test.env.scoreboard
        self.probe = test.fuse_probe

    async def run(self) -> None:
        dut = self.dut
        sb = self.sb
        probe = self.probe
        await self.test.cfg.reset_done.wait()
        await ClockCycles(dut.clk_smu_i, SETTLE_CYCLES)

        sb.expect_eq("SEP=1 build profile", sample(dut.sep_enabled_o, "sep_enabled_o"), 1)
        sb.expect_true(
            "this run mode leaves +skip_fuse_sense unset, so the sense is the DUT's",
            "skip_fuse_sense" not in cocotb.plusargs,
        )

        t_done = await probe.wait_for_rise(
            "smc_fuse_sense_done_o",
            dut.clk_smu_i,
            timeout_cycles=SENSE_BOUND_CYCLES,
            step_cycles=POLL_CYCLES,
        )
        t_delayed = await probe.wait_for_rise(
            "smc_fuse_reset_n_delayed_o",
            dut.clk_smu_i,
            timeout_cycles=DELAY_BOUND_CYCLES,
            step_cycles=POLL_CYCLES,
        )
        await ClockCycles(dut.clk_smu_i, SETTLE_CYCLES)
        probe.stop()

        t_smc_rst = probe.last_rise("rst_primary_smc_clk_n_o")
        t_cold = probe.last_rise("rst_cold_n_o")
        first_req = probe.first_req_ps["smc_efuse_shim"]
        req_pulses = probe.req_pulses["smc_efuse_shim"]
        resp_words = probe.resp_words["smc_efuse_shim"]
        self.log.info(
            "rst_cold_n_o rose at %d ps, rst_primary_smc_clk_n_o at %d ps, "
            "smc_fuse_sense_done_o at %d ps, smc_fuse_reset_n_delayed_o at %d ps",
            t_cold,
            t_smc_rst,
            t_done,
            t_delayed,
        )
        self.log.info(
            "SMC eFuse shim boundary traffic: %d read command(s) from %s ps, "
            "%d response word(s); rises smc_fuse_sense_done_o=%s smc_fuse_reset_n_delayed_o=%s",
            req_pulses,
            first_req,
            resp_words,
            probe.rises["smc_fuse_sense_done_o"],
            probe.rises["smc_fuse_reset_n_delayed_o"],
        )

        delay = round((t_delayed - t_done) / (self.test.cfg.smu_clk_period_ns * 1000))
        self.log.info(
            "OBSERVATION smc_fuse_reset_n_delayed_o rose %d clk_smu after smc_fuse_sense_done_o",
            delay,
        )

        # SMU-FUSE-SENSE.S1
        sb.expect_eq(
            "smc_fuse_sense_done_o rises once and stays asserted",
            len(probe.rises["smc_fuse_sense_done_o"]),
            1,
            evidence="CHK-SMU-FUSE-SENSE-S1",
        )
        sb.expect_true(
            "smc_fuse_sense_done_o asserts after the SMC primary reset released",
            t_done > t_smc_rst,
            evidence="CHK-SMU-FUSE-SENSE-S1",
        )
        sb.expect_true(
            "an eFuse read command reached the SMU boundary before smc_fuse_sense_done_o",
            first_req is not None and first_req < t_done,
            evidence="CHK-SMU-FUSE-SENSE-S1",
        )
        sb.expect_true(
            "eFuse response words streamed back before smc_fuse_sense_done_o",
            resp_words > 0,
            evidence="CHK-SMU-FUSE-SENSE-S1",
        )
        sb.expect_eq(
            "smc_fuse_sense_done_o is asserted at the end of the sense",
            sample(dut.smc_fuse_sense_done_o, "smc_fuse_sense_done_o"),
            1,
            evidence="CHK-SMU-FUSE-SENSE-S1",
        )

        # SMU-FUSE-SENSE.S3
        sb.expect_eq(
            "smc_fuse_reset_n_delayed_o releases once",
            len(probe.rises["smc_fuse_reset_n_delayed_o"]),
            1,
            evidence="CHK-SMU-FUSE-SENSE-S3",
        )
        sb.expect_true(
            f"smc_fuse_reset_n_delayed_o releases at least {FUSE_RESET_DELAY_STAGES} clk_smu "
            f"after smc_fuse_sense_done_o asserts ({delay} clk_smu)",
            delay >= FUSE_RESET_DELAY_STAGES,
            evidence="CHK-SMU-FUSE-SENSE-S3",
        )
        sb.expect_true(
            "smc_fuse_reset_n_delayed_o releases after the cold reset, not with it",
            t_delayed > t_cold,
            evidence="CHK-SMU-FUSE-SENSE-S3",
        )
