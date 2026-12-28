# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Reads that find the I2C0 controller's receive FIFO full.

A hold with SCL low, the last byte held before its NACK, chained read entries,
a stretch and a bus timeout armed across a hold, and the enable cleared during a
hold.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_i2c_controller_rx_hold_test_seq import smc_i2c_controller_rx_hold_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_i2c_controller_rx_hold_test(smc_base_test):
    """Six reads longer than the receive FIFO against the bench EEPROM target."""

    required_evidence = (
        "CHK-I2C-CTRL-RX-HOLD",
        "CHK-I2C-CTRL-RX-HOLD-BUS-TIMEOUT",
        "CHK-I2C-CTRL-RX-HOLD-DISABLE",
        "CHK-I2C-CTRL-RX-HOLD-LAST",
        "CHK-I2C-CTRL-RX-HOLD-RCONT",
        "CHK-I2C-CTRL-RX-HOLD-STRETCH-TIMEOUT",
    )
    min_evidence = 6

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_i2c_controller_rx_hold_test_seq("i2c_controller_rx_hold_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
