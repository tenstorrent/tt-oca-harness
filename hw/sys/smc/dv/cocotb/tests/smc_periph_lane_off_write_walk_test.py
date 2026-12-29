# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smc_periph_lane_off_write_walk_test: writes with no byte lane on, on every peripheral instance.

Tokens, in the order the sequence must emit them:
  CHK-LANE-OFF-<block>   GPIO, I2C, I2C-CTRL, UART, LOG-ENGINE, TELEMETRY, EFUSE: every target
                         register reads back its set, clear and restored words, each written with
                         all four lanes on, and another register of the block keeps its word
                         through both lane-off writes to the target and the restore.
  CHK-LANE-OFF-RESTORE   every GPIO interface reads its reset words at the end and
                         CLOCK_GATE_CONTROL reads the word saved at the start.
Logged and not compared: OBS-LANE-OFF-<block>, the response to each lane-off write and the word
the target then reads; no document gives either for these blocks.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_periph_lane_off_write_walk_test_seq import (
    CHK_ORDER,
    smc_periph_lane_off_write_walk_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_periph_lane_off_write_walk_test(smc_base_test):
    """Lane-off writes over SEP_IN to the controls of every peripheral instance."""

    required_evidence = tuple(sorted(CHK_ORDER))
    min_evidence = len(CHK_ORDER)

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_periph_lane_off_write_walk_test_seq()
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        missing = set(CHK_ORDER) - set(seq.chk_seen)
        assert not missing, f"missing CHK tokens {sorted(missing)} (seen={seq.chk_seen})"
