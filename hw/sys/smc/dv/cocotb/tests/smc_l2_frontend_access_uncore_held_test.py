# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
# DV-TESTCASE-CONTRACT: TC_M1 ANCHOR: smc_l2_frontend_access_uncore_held_test
# DV-TESTCASE-CONTRACT-REVISION: 3 RECORD-SHA256: cace4d476c9292638a8e626e9e36e90fe43393d6b34dde3847fcd5adfe25b342
# DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smc/dv/ai/dv_vplan_gen/SMC_AXI_FAB_VPLAN_DETAIL.md @ artifact_revision 3 ENV: cocotb
"""L2-frontend requests from SYS_IN, SEP_IN and JTAG_IN while a software uncore reset holds the cluster.

A drained RESET_CTRL uncore reset from SEP_IN, CPU_CTRL accesses while running and held,
scratchpad and boot-ROM reads and scratchpad writes presented during a hold (no response for a
counted window, completion after the release), the RESET_TIMEOUT read and the RESET_CTRL
release write of the manager that holds no request (both complete with the other managers'
requests held), the cluster-side VALIDs of both isolation blocks on every edge of the hold,
and fresh INCR bursts afterwards. Graded from a passive per-port handshake sampler and, for
the cluster-side VALID levels cpu.adoc states, from the tb_top taps; the values no document
states (the READY edge of a blocked request at an inbound port, the release timing and
completion bound of a blocked request, whether scratchpad contents survive a software uncore
reset, the MMIO block's R and B VALIDs into the cluster, and whether a manager's own held
request stalls its CPU-control accesses) are OBS lines.

Run (VCS: the X-hygiene and data-known rules of the AXI checkers grade on VCS only):
    python3 tools/dv/run_dv.py --dut smc --items smc_l2_frontend_access_uncore_held_test --tool vcs
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_l2_frontend_access_uncore_held_test_seq import (
    smc_l2_frontend_access_uncore_held_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_l2_frontend_access_uncore_held_test(smc_base_test):
    """Grade the L2-frontend boundary and the CPU-control path across a drained uncore reset."""

    required_evidence = (
        "CHK-CPU-CTRL-FREE-MANAGER",
        "CHK-FRONTPORT-CTRL",
        "CHK-ISO-BLOCK-NO-RESPONSE",
        "CHK-ISO-DRAIN-APPLIED",
        "CHK-ISO-RECONNECT",
        "CHK-NONVAC",
        "CHK-OBS-FRONTPORT-WHILE-BLOCKED",
        "CHK-OBS-ISO-RECONNECT",
        "CHK-OBS-ISO-VALIDS-CLUSTER",
        "CHK-OBS-ISO-VALIDS-ISOLATE",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 11

    async def run_scenario(self) -> None:
        seq = smc_l2_frontend_access_uncore_held_test_seq("l2_frontend_access_uncore_held_seq")
        try:
            await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        except BaseException:
            seq.log_timeout_paths()
            seq.nonvac_fence()
            raise
        seq.log_timeout_paths()
        seq.nonvac_fence()
        seq.raise_findings()
