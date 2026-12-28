# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Full writes that set and restore a field, W1C fields held across a zero, and zero writes.

`I2C_CTRL.SMBUS_EN` (three instances) and I2C0 `SMBUS_CTRL.SMBALERT` must read
back a full-width set and restore. Six I2C0 `INTR_STATE` events and the log
engine's `LOG_FETCH_ERR` are raised through `INTR_TEST`; each must survive a
write of zero and clear on a one. Zero writes to log-engine `INTR_TEST`, OCTS
`TIMER_START` and telemetry `INTR_STATUS` must change nothing. OCTS
`CREDIT_EXPIRED` reads 0 before and after a write of 0 with `STATUS.MODE` read
PRIMARY, and I2C0 `TARGET_NACK_COUNT` reads 0 at idle.
Telemetry `TX_FLUSH` must stay set across a full-width rewrite of 1 while AFREADY
is held low. The response to each byte write and what it leaves are logged.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_regblock_partial_write_test_seq import (
    NUM_I2C_CTRL,
    smc_regblock_partial_write_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_regblock_partial_write_test(smc_base_test):
    """Set and restore writes read back; zero writes leave W1C fields and triggers alone."""

    required_evidence = (
        "CHK-REGBLOCK-DOCUMENTED-WRITE",
        "CHK-REGBLOCK-SET-RESTORE",
        "CHK-REGBLOCK-W1C-HOLD",
        "CHK-REGBLOCK-ZERO-WRITE",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_regblock_partial_write_test_seq("smc_regblock_partial_write_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert seq.restored == NUM_I2C_CTRL + 1, f"{seq.restored} set and restore legs checked"
        assert seq.w1c_held == 2, f"{seq.w1c_held} W1C holds checked"
        assert seq.zero_writes == 3, f"{seq.zero_writes} zero writes checked"
        assert seq.documented == 3, f"{seq.documented} documented-effect accesses checked"
