# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_dtp_jtag_chain_length_test - IR and DR chain length with the debug TAPs in the chain."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_dtp_jtag_chain_length_test_seq import SmuDtpJtagChainLengthSeq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_dtp_jtag_chain_length_test(smu_base_test):
    """Every IR and DR scan has the length the JTAG documents give its chain."""

    async def run_scenario(self) -> None:
        self.logger.info(
            "DUT_TAG=WRAPPER smu_dtp_jtag_chain_length_test SEP=1 PTAP + STAP chain + debug TAPs"
        )
        await SmuDtpJtagChainLengthSeq(self).run()
