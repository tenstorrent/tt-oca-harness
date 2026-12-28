# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_xbar_self_route_smc_test - the SMC's own aperture: local as issued, DECERR when remapped.

The crossbar routing table of hw/sys/smu/doc/index.adoc ("AXI Crossbar")
gives the smc_out row's SMC-aperture cell DECERR. The SMC input fabric
(hw/sys/smc/doc/fabric.adoc) sends an internal initiator's global-window
address to the local fabric, so a request issued into the window does not
leave on smc_out; an M-mode or Xvisor output remap region whose offset lies
in the SMC aperture translates a request after that decision, and the request
leaves on smc_out and gets the crossbar's DECERR. The JTAG2AXI bridge, the SMC
master the bench drives, writes and reads GLOBAL_BASE plus the VERSION_LO
offset with the aperture at its reset values: both answer SUCCESS, the read
returns the VERSION_LO reset value, and the crossbar's smc_out port and the
smc_in, sep_in and ext_out taps do not move. With M-mode remap region 0 valid
at offset GLOBAL_BASE, a write and read at the M-mode window base plus the
same offset each cross the crossbar's smc_out port once and return DECERR at
the bridge's port into the SMC, and the smc_in, sep_in and ext_out taps do not
move. A local-alias VERSION_LO read, an egress round trip outside both
apertures and a round trip at the window address with the region cleared are
the controls.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_xbar_self_route_smc_test --tool verilator
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_xbar_self_route_smc_test_seq import smu_xbar_self_route_smc_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_xbar_self_route_smc_test(smu_base_test):
    """The global window served locally and an M-mode remap into it answered DECERR."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info("DUT_TAG=WRAPPER smu_xbar_self_route_smc_test SEP=1 JTAG2AXI")
        seq = smu_xbar_self_route_smc_test_seq(self)
        await seq.run()
        assert seq.done, "SMC global-window and remap scenario incomplete"
