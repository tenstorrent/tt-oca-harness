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
                )
                # Same section: a held pair acts again when the level opens,
                # so write it back to reset_enable=1 while cool still holds
                # the level closed.
                await jtag.write(
                    "IC_RESET",
                    pack_ic_reset_ports(
                        reset_hold=1,
                        port_enable={SMU_IC_RESET_SMC_COOL_PORT: 0},
                        port_control={SMU_IC_RESET_SMC_COOL_PORT: 0},
                    ),
                )
                await ClockCycles(dut.clk_smu_i, 16)
                sb.expect_eq(
                    f"{ovrd_name} pair cleared under cool",
                    read_smc_reset_ctrl_bit(dut, ovrd_name),
                    0,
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

        self.logger.info("smu_ic_reset_smc_multi_domain_test: 4 domains OK")
