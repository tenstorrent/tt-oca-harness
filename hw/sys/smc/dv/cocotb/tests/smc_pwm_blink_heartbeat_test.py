# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smc_pwm_blink_heartbeat_test: PWM blink and heartbeat, pulse by pulse, on GPIO pads 59-62.

The seed draws the settings. Tokens, in the order the sequence must emit them:
  CHK-PWM-MOD-NEIGHBOURS  ten strobed writes to BLINK_PARAM_0, one of them with no byte lane
                          enabled, and two ALERT_TEST writes leave every other register's pattern.
  CHK-PWM-MOD-BLINK       each channel blinks from A to a larger and to a smaller B: A for X+1
                          pulses, B for Y+1 pulses.
  CHK-PWM-MOD-HEARTBEAT   each channel's heartbeat goes from A up and down to B and back in steps
                          of Y+1, one step every X+1 pulses.
  CHK-PWM-MOD-PHASE       with blink or heartbeat on, each channel's leading edge lies its phase
                          delay from that of channel 0.
  CHK-PWM-MOD-CONSTANT    every pulse is at A with BLINK_EN 0, HTBT_EN 0 or 1, and in a heartbeat
                          whose A and B are equal.
  CHK-PWM-MOD-OFF         a channel with PWM_EN 0 and BLINK_EN 1 holds its INVERT idle level.
Logged and not compared: OBS-PWM-STROBE, the answer to each strobed write and the word it
leaves, and OBS-PWM-HEARTBEAT-ENDS, heartbeats whose last step passes B or the 16-bit range.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_pwm_blink_heartbeat_test_seq import CHK_ORDER, smc_pwm_blink_heartbeat_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_pwm_blink_heartbeat_test(smc_base_test):
    """Program PWM blink and heartbeat over SEP_IN and grade every pulse on pads 59-62."""

    required_evidence = tuple(sorted(CHK_ORDER))
    min_evidence = len(CHK_ORDER)

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_pwm_blink_heartbeat_test_seq("pwm_blink_seq", seed=self.random_seed())
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        missing = set(CHK_ORDER) - set(seq.chk_seen)
        assert not missing, f"missing CHK tokens {sorted(missing)} (seen={seq.chk_seen})"
