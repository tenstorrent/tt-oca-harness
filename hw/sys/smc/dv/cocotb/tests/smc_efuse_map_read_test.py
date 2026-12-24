# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC_EFUSE_MAP direct read over SEP_IN AXI."""

from __future__ import annotations

from pathlib import Path

import cocotb
import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_efuse_image_pattern_test_seq import load_image
from seq_lib.smc_efuse_map_read_test_seq import (
    EFUSE_MAP_READS,
    IMAGE_WORDS,
    smc_efuse_map_read_test_seq,
)
from smc_base_test import smc_base_test


def write_image() -> Path:
    """Write the leaf's fuse image at the path ``+smc_efuse_hex`` names."""
    plusarg = cocotb.plusargs.get("smc_efuse_hex")
    assert plusarg is not None, "the leaf's testlist entry must name +smc_efuse_hex"
    hex_path = Path(str(plusarg))
    assert not hex_path.is_absolute(), (
        f"+smc_efuse_hex={plusarg} is absolute; this leaf writes the image it senses, "
        "so the plusarg must name a file in the run directory"
    )
    hex_path = Path.cwd() / hex_path
    hex_path.write_text("".join(f"{word:08x}\n" for word in IMAGE_WORDS), encoding="utf-8")
    return hex_path


@pyuvm.test()
class smc_efuse_map_read_test(smc_base_test):
    """Read the SMC_EFUSE_MAP words and compare each against its expected word."""

    required_evidence = ("CHK-EFUSE-MAP-READ",)
    min_evidence = 1

    auto_protocol_vip = False

    run_written_file_plusargs = ("smc_efuse_hex",)

    def build_phase(self) -> None:
        super().build_phase()
        self.image = load_image(write_image())

    async def run_scenario(self) -> None:
        seq = smc_efuse_map_read_test_seq("smc_efuse_map_read_test_seq")
        seq.image = self.image
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert "CHK-EFUSE-MAP-READ" in seq.chk_seen, (
            f"missing CHK evidence token: CHK-EFUSE-MAP-READ (seen={sorted(seq.chk_seen)})"
        )
        await self.record_protocol_vip(
            SmcProtocolVipKind.EFUSE,
            type(self).__name__,
            # Directed stimulus floor: every compared SMC_EFUSE_MAP row.
            # Taken from the seq-lib table, not from `seq.accesses`.
            min_csr_accesses=len(EFUSE_MAP_READS),
            csr_accesses=seq.accesses,
            proxy=False,
            # Transport/decode claim over the named 256 B map fields, not
            # the window as a whole and not fuse programming.
            details=(
                "SMC_EFUSE_MAP direct read: LOCKS lo/hi, JTAG_PUBLIC_IDENTITY, "
                "SMC_CONFIG, OCCP_TRANSPORT_TIMEOUT, I2C_I3C_ID[0:8], SPARE[0:1] "
                "compared against the image the leaf writes and its lock bit "
                "(transport proof; eFuse bank is the DV model)"
            ),
        )
