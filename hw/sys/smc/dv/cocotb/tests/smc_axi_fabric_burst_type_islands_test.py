# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
# DV-TESTCASE-CONTRACT: TC_M4 ANCHOR: smc_axi_fabric_burst_type_islands_test
# DV-TESTCASE-CONTRACT-REVISION: 7 RECORD-SHA256: c0279dbbe76f70b88efefa4463e5094e13fbdcb3bfd2b8e1ea3dba5e672c3af9
# DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smc/dv/ai/dv_vplan_gen/SMC_AXI_FAB_VPLAN_DETAIL.md @ artifact_revision 3 ENV: cocotb
"""INCR bursts at the SMC register islands and FIXED, WRAP and INCR bursts at the scratchpad.

Drives, from SEP_IN, SYS_IN and JTAG_IN, INCR bursts at the 64-bit islands behind the
AXI-to-AXI-Lite conversion (alias remap slot 2, the base-config hang-detector window,
CPU-control SCRATCH), the 32-bit islands behind the 64-to-32-bit downsizer (misc scratch words,
reset-unit FLR counters), a GPIO slot bank and an alias-remap slot edge, partial-strobe writes
to 32-bit pairs, the three burst types at the scratchpad RAM, an INCR write to the scratchpad
ROM, the island extent edges, the scratchpad and CPU-control rule ends and
the inbound window end at the reset REGION_SIZE and at REGION_SIZE=0x400, recovered by a
primary reset through the cool pin. Protocol, out-of-footprint registers, strobed lanes and a
LOCAL_BASE liveness read are graded from a passive per-port handshake sampler; responses and
landings the specification leaves open are OBS lines.

Run (VCS: the X-hygiene and data-known rules of the AXI checkers grade on VCS only):
    python3 tools/dv/run_dv.py --dut smc --items smc_axi_fabric_burst_type_islands_test --tool vcs
"""

from __future__ import annotations

import pyuvm
from seq_lib._one_shot import _OneShot
from seq_lib.smc_axi_fabric_burst_type_islands_test_seq import (
    smc_axi_fabric_burst_type_islands_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_axi_fabric_burst_type_islands_test(smc_base_test):
    """Grade INCR bursts at the register islands and edges and scratchpad bursts on all ports."""

    required_evidence = (
        "CHK-BT-EXTENTEDGE",
        "CHK-BT-GPIO",
        "CHK-BT-ISLAND32",
        "CHK-BT-ISLAND64",
        "CHK-BT-REGIONEDGE",
        "CHK-BT-RULEEDGE",
        "CHK-BT-SLOTEDGE",
        "CHK-BT-SPM",
        "CHK-BT-STRB-UPPER",
        "CHK-NONVAC",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 11

    async def run_scenario(self) -> None:
        seq = smc_axi_fabric_burst_type_islands_test_seq("burst_type_islands_seq")

        async def dispatch_reset(item):
            await _OneShot(item, "reset_os").start(self.env.reset_agent.sequencer)

        seq.dispatch_reset = dispatch_reset
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        seq.log_timeout_paths()
        seq.nonvac_fence()
        seq.raise_findings()
