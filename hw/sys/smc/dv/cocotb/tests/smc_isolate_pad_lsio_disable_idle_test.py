# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The isolate pin request reads the idle level while `DATA_CTRL.lsio_disable` blocks its pad."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_isolate_pad_lsio_disable_idle_test_seq import (
    smc_isolate_pad_lsio_disable_idle_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_isolate_pad_lsio_disable_idle_test(smc_base_test):
    """PINEN[3] set and the pad high: the request is 1, 0 with lsio_disable set, 1 again."""

    required_evidence = (
        "CHK-ISOLATE-PAD-LSIO-DISABLE-IDLE",
        "CHK-ISOLATE-PAD-LSIO-FOLLOWS",
    )
    min_evidence = 2

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_isolate_pad_lsio_disable_idle_test_seq(
            "smc_isolate_pad_lsio_disable_idle_test_seq"
        )
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert seq.legs == 2, f"{seq.legs} of 2 legs completed"
