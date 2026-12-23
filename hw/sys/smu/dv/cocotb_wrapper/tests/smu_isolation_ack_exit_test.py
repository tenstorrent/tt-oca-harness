# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_isolation_ack_exit_test - the isolation acknowledges at the SMU boundary.

Steps S1-S4, checkers CHK-SMU-ISO-ACK-EARLY-EXIT, CHK-SMU-ISO-ACK-TIMEOUT-CAPTURE and
CHK-SMU-ISO-ACK-HELD-LANE.
Spec: hw/sys/smc/doc/clk_rst.adoc (Isolation Sequence and Cool Reset, Timing and Recovery),
hw/sys/smu/doc/port_table.adoc (isolate_req_ack_i, isolate_req_o).
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_isolation_ack_exit_test_seq import smu_isolation_ack_exit_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_isolation_ack_exit_test(smu_base_test):
    """An acknowledged isolation sequence ends early; one with a lane missing times out."""

    async def run_scenario(self) -> None:
        await smu_isolation_ack_exit_test_seq(self).run()
