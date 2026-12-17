# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The STOP the I2C0 controller makes when its enable is cleared mid-transaction.

Once parked with the format FIFO spent, once halted on the NACK of an address
nobody answers, and at each point of a transfer "Clearing CTRL.ENABLEHOST" in
`hw/ip/i2c/doc/index.adoc` covers: inside a written or read byte, after a NACK,
parked with the target transmitting, and before a START or repeated START. The
read-address clears run again with the enable set back inside the byte the
target then sends, which the controller must still NACK before its STOP.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_i2c_controller_disable_stop_test_seq import (
    smc_i2c_controller_disable_stop_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_i2c_controller_disable_stop_test(smc_base_test):
    """Clear CTRL.ENABLEHOST parked, halted on a NACK, and at each point of a transfer."""

    required_evidence = (
        "CHK-I2C-CTRL-DISABLE-STOP-HALTED",
        "CHK-I2C-CTRL-DISABLE-STOP-IDLE",
        "CHK-I2C-CTRL-DISABLE-STOP-MID-READ",
        "CHK-I2C-CTRL-DISABLE-STOP-MID-WRITE",
        "CHK-I2C-CTRL-DISABLE-STOP-NACK-TAIL",
        "CHK-I2C-CTRL-DISABLE-STOP-PRE-START",
        "CHK-I2C-CTRL-DISABLE-STOP-RCONT-READ",
        "CHK-I2C-CTRL-DISABLE-STOP-READ-ADDR",
        "CHK-I2C-CTRL-DISABLE-STOP-READ-REENABLE",
        "CHK-I2C-CTRL-DISABLE-STOP-RESTART",
        "CHK-I2C-CTRL-DISABLE-STOP-STOP-ENTRY",
    )
    min_evidence = 11

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_i2c_controller_disable_stop_test_seq("i2c_controller_disable_stop_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
