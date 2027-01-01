# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_ic_reset_smc_multi_domain_test - IC_RESET SMC multi-domain.

Exercises SMC fuse/warm/cool/cold IC_RESET ports one at a time and checks
hierarchical jtag_smc_reset_ctrl ovrd/val fields for mutual exclusion.

Port map on the wrapper: EXT@0, the SEP ports, then SMC fuse, warm, cool, cold
(SMU_IC_RESET_SMC_*_PORT in smu_jtag_helpers, offset by the SEP slice width).

Must FAIL if wrong port toggles wrong reset domain.

The fuse and warm legs follow the IC_RESET caution of
doc/programmer/src/dtp-programming.adoc: "The SMC fuse and warm overrides
reset the SMC CPU cluster without the drain of its AXI boundary. [...]
Alternatively, assert the cool or cold override before you release the fuse
or warm override." Each of those legs asserts the cool override while its own
override is still held. The fuse and warm overrides are gated by the stap_smc
debug level, which a primary reset closes with no clock edge ("Gated Ports" in
the same document), so the cool reset itself takes the gated override off the
SMC port. The leaf then writes its own pair back to reset_enable=1 while cool
still holds the level closed, so the pair does not act again when the level
opens, and releases cool. The
harts' MMIO reads to 0x0 (the leaf stages the all-zero SMC ROM) stay
outstanding at the fuse or warm reset edge, and the cool leg's primary reset
retires them before the cluster leaves reset, so smc_cpu_mmio_epoch_sva grades
the documented order (SMC_MMIO_STALE_RESPONSE_AFTER_CLUSTER_RESET) and
smu_smc_mmio_reset_fcov sees the fuse and warm read cells cleared by the
primary reset.

While cool holds the level closed, the SMC port reads 0 whatever the TDR
holds, so the write-back is graded from the IC_RESET readback over JTAG
("The IC_RESET readback shows the written value, not its effect", same
section). After the last leg the leaf waits until the SMC primary reset is
released and every debug level is open, then checks the four SMC override
ports idle and the TDR at its default: a pair still held would act again at
that point. Each leg writes the whole TDR, so the end state covers every leg.
The leaf adds no scan between a leg's default write and the next leg, so the
timing of the legs is that of the plain one-domain-at-a-time sequence.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from seq_lib.smu_jtag_helpers import (
    SMU_IC_RESET_DEFAULT,
    SMU_IC_RESET_SMC_COLD_PORT,
    SMU_IC_RESET_SMC_COOL_PORT,
    SMU_IC_RESET_SMC_FUSE_PORT,
    SMU_IC_RESET_SMC_WARM_PORT,
    make_smu_jtag_tap,
    pack_ic_reset_ports,
    read_smc_reset_ctrl_bit,
)
from smu_base_test import smu_base_test


def _sample(signal, name: str) -> int:
    val = signal.value
    if not val.is_resolvable:
        raise AssertionError(f"X/Z sample on {name}: {val}")
    return int(val)


# Overrides that reset the SMC CPU cluster without draining its AXI boundary;
# each is released only while the cool override is held (see the docstring).
_CLUSTER_ONLY_PORTS = (SMU_IC_RESET_SMC_FUSE_PORT, SMU_IC_RESET_SMC_WARM_PORT)

# Bound on the wait for the debug levels to reopen after the last leg.
_LEVEL_OPEN_TIMEOUT_CYCLES = 200_000


async def _read_ic_reset_tdr(jtag, written: int) -> int:
    """Read the IC_RESET TDR, shifting in the value just written.

    The DR scan updates the TDR with the shifted value, so shifting in the
    expected value leaves a correct TDR unchanged.
    """
    return int(await jtag.read("IC_RESET", shift_value=written))


# (port, ovrd leaf, val leaf) under u_dut.jtag_smc_reset_ctrl
_DOMAINS = (
    (SMU_IC_RESET_SMC_FUSE_PORT, "fuse_reset_n_ovrd", "fuse_reset_n_val"),
    (SMU_IC_RESET_SMC_WARM_PORT, "warm_reset_n_ovrd", "warm_reset_n_val"),
    (SMU_IC_RESET_SMC_COOL_PORT, "cool_reset_n_ovrd", "cool_reset_n_val"),
    (SMU_IC_RESET_SMC_COLD_PORT, "cold_reset_n_ovrd", "cold_reset_n_val"),
)


@pyuvm.test()
class smu_ic_reset_smc_multi_domain_test(smu_base_test):
    """IC_RESET one-domain-at-a-time with mutual exclusion."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        dut = cocotb.top
        sb = self.env.scoreboard

        jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await self.cfg.reset_done.wait()
        await jtag.reset_tap()
        await ClockCycles(dut.clk_smu_i, 8)

        # Idle: all SMC ovrd bits clear.
        for _, ovrd_name, _ in _DOMAINS:
            sb.expect_eq(
                f"idle {ovrd_name}",
                read_smc_reset_ctrl_bit(dut, ovrd_name),
                0,
            )

        for port, ovrd_name, val_name in _DOMAINS:
            pattern = pack_ic_reset_ports(
                reset_hold=1,
                port_enable={port: 0},
                port_control={port: 0},
            )
            await jtag.write("IC_RESET", pattern)
            await ClockCycles(dut.clk_smu_i, 16)

            sb.expect_eq(
                f"{ovrd_name} asserted",
                read_smc_reset_ctrl_bit(dut, ovrd_name),
                1,
            )
            sb.expect_eq(
                f"{val_name} asserted low",
                read_smc_reset_ctrl_bit(dut, val_name),
                0,
            )

            # Mutual exclusion: other domains idle.
            for other_port, other_ovrd, _ in _DOMAINS:
                if other_port == port:
                    continue
                sb.expect_eq(
                    f"{other_ovrd} idle while {ovrd_name}",
                    read_smc_reset_ctrl_bit(dut, other_ovrd),
                    0,
                    evidence="IC_RESET_DOMAIN_EXCL",
                )

            # TB cold mirror only tracks cold domain.
            if port == SMU_IC_RESET_SMC_COLD_PORT:
                sb.expect_eq(
                    "TB smc cold ovrd",
                    _sample(dut.jtag_ic_reset_smc_ovrd, "jtag_ic_reset_smc_ovrd"),
                    1,
                )
                sb.expect_eq(
                    "TB smc cold ctrl_n",
                    _sample(dut.jtag_ic_reset_smc_ctrl_n, "jtag_ic_reset_smc_ctrl_n"),
                    0,
                )

            if port in _CLUSTER_ONLY_PORTS:
                # Documented order: cool asserted before this override is
                # released, so the primary reset retires the cluster's
                # outstanding MMIO reads before the cluster restarts.
                await jtag.write(
                    "IC_RESET",
                    pack_ic_reset_ports(
                        reset_hold=1,
                        port_enable={port: 0, SMU_IC_RESET_SMC_COOL_PORT: 0},
                        port_control={port: 0, SMU_IC_RESET_SMC_COOL_PORT: 0},
                    ),
                )
                await ClockCycles(dut.clk_smu_i, 16)
                sb.expect_eq(
                    f"cool_reset_n_ovrd asserted before {ovrd_name} release",
                    read_smc_reset_ctrl_bit(dut, "cool_reset_n_ovrd"),
                    1,
                )
                # dtp-programming.adoc, "Gated Ports": a primary reset closes
                # the stap_smc level that gates this override, with no clock
                # edge, so the cool reset takes it off the SMC port at once.
                sb.expect_eq(
                    f"{ovrd_name} gated off under cool",
                    read_smc_reset_ctrl_bit(dut, ovrd_name),
                    0,
                    evidence="IC_RESET_GATED_UNDER_COOL",
                )
                # Same section: a held pair acts again when the level opens,
                # so write it back to reset_enable=1 while cool still holds
                # the level closed.
                cool_only = pack_ic_reset_ports(
                    reset_hold=1,
                    port_enable={SMU_IC_RESET_SMC_COOL_PORT: 0},
                    port_control={SMU_IC_RESET_SMC_COOL_PORT: 0},
                )
                await jtag.write("IC_RESET", cool_only)
                await ClockCycles(dut.clk_smu_i, 16)
                # The port is gated while cool holds the level closed, so the
                # write-back is graded from the TDR readback.
                sb.expect_eq(
                    f"IC_RESET readback: {ovrd_name} pair cleared under cool",
                    await _read_ic_reset_tdr(jtag, cool_only),
                    cool_only,
                    evidence="IC_RESET_PAIR_WRITE_BACK",
                )
                sb.expect_eq(
                    f"cool_reset_n_ovrd held at {ovrd_name} pair clear",
                    read_smc_reset_ctrl_bit(dut, "cool_reset_n_ovrd"),
                    1,
                )

            await jtag.write("IC_RESET", SMU_IC_RESET_DEFAULT)
            await ClockCycles(dut.clk_smu_i, 16)
            sb.expect_eq(
                f"{ovrd_name} released",
                read_smc_reset_ctrl_bit(dut, ovrd_name),
                0,
            )
            if port in _CLUSTER_ONLY_PORTS:
                sb.expect_eq(
                    f"cool_reset_n_ovrd released after {ovrd_name}",
                    read_smc_reset_ctrl_bit(dut, "cool_reset_n_ovrd"),
                    0,
                )

        # Final idle check: wait until the SMC primary reset is released and
        # every debug level is open (lcc_dbg_disable_o 0), so a pair still
        # held in the TDR would act on its port again.
        for waited in range(0, _LEVEL_OPEN_TIMEOUT_CYCLES, 16):
            rst_n = _sample(dut.obs_smc_rst_n_o, "obs_smc_rst_n_o")
            dbg_disable = _sample(dut.lcc_dbg_disable_o, "lcc_dbg_disable_o")
            if rst_n == 1 and dbg_disable == 0:
                break
            await ClockCycles(dut.clk_smu_i, 16)
        else:
            raise AssertionError(
                f"levels not open {_LEVEL_OPEN_TIMEOUT_CYCLES} clk_smu_i cycles after the "
                f"last leg: obs_smc_rst_n_o={rst_n} lcc_dbg_disable_o=0x{dbg_disable:x}"
            )
        await ClockCycles(dut.clk_smu_i, 16)
        self.logger.info(
            "IC_RESET final idle: SMC primary reset released and levels open after %d "
            "clk_smu_i cycles",
            waited,
        )
        sb.expect_eq(
            "final idle: obs_smc_rst_n_o",
            _sample(dut.obs_smc_rst_n_o, "obs_smc_rst_n_o"),
            1,
        )
        sb.expect_eq(
            "final idle: lcc_dbg_disable_o",
            _sample(dut.lcc_dbg_disable_o, "lcc_dbg_disable_o"),
            0,
        )
        for _, ovrd_name, _ in _DOMAINS:
            sb.expect_eq(
                f"final idle {ovrd_name}",
                read_smc_reset_ctrl_bit(dut, ovrd_name),
                0,
                evidence="IC_RESET_FINAL_IDLE",
            )
        sb.expect_eq(
            "IC_RESET readback: final default",
            await _read_ic_reset_tdr(jtag, SMU_IC_RESET_DEFAULT),
            SMU_IC_RESET_DEFAULT,
            evidence="IC_RESET_FINAL_IDLE",
        )

        self.logger.info("smu_ic_reset_smc_multi_domain_test: 4 domains OK")
