# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ROM words read byte-reversed while `SMC_CONFIG.rom_flip_endianness` is 1, unchanged while 0.

Sources: `hw/sys/smc/doc/rom.adoc` (Hardware Configuration and Integrity), `smc_efuse_map.rdl`
(`SMC_CONFIG`).

The eFuse image is written into the run directory during ``build_phase``: `SMC_CONFIG` is 1
(only the ROM endianness bit), every other field and LOCKS are 0.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import cocotb
import pyuvm
from seq_lib.smc_efuse_image_pattern_test_seq import REGIONS, load_image
from seq_lib.smc_rom_flip_endianness_test_seq import smc_rom_flip_endianness_test_seq
from smc_base_test import smc_base_test

_EFUSE_DIR = Path(__file__).resolve().parents[2] / "efuse_preload"

_CONFIG_TEMPLATE = """\
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

[LOCKS]
    write_locked = "False"
    read_locked = "False"
    [LOCKS.fields.lock_entries]
    value = 0x0

[JTAG_PUBLIC_IDENTITY]
    write_locked = "False"
    read_locked = "False"
    [JTAG_PUBLIC_IDENTITY.fields.value]
    value = 0x0

[I2C_I3C_ID]
    write_locked = "False"
    read_locked = "False"
    [I2C_I3C_ID.fields.interface_id]
    value = 0x0

[SMC_CONFIG]
    write_locked = "False"
    read_locked = "False"
    [SMC_CONFIG.fields.smc_config]
    value = 0x1

[OCCP_TRANSPORT_TIMEOUT]
    write_locked = "False"
    read_locked = "False"
    [OCCP_TRANSPORT_TIMEOUT.fields.transport_timeout]
    value = 0x0

[SPARE]
    write_locked = "False"
    read_locked = "False"
    [SPARE.fields.spare_data]
    value = 0x0
"""


def write_flip_image() -> Path:
    """Render the leaf's image at the path ``+smc_efuse_hex`` names."""
    plusarg = cocotb.plusargs.get("smc_efuse_hex")
    assert plusarg is not None, "the leaf's testlist entry must name +smc_efuse_hex"
    hex_path = Path(str(plusarg))
    assert not hex_path.is_absolute(), (
        f"+smc_efuse_hex={plusarg} is absolute; this leaf writes the image it senses, "
        "so the plusarg must name a file in the run directory"
    )
    hex_path = Path.cwd() / hex_path
    config = hex_path.with_suffix(".toml")
    config.write_text(_CONFIG_TEMPLATE, encoding="utf-8")
    cmd = [
        sys.executable,
        str(_EFUSE_DIR / "generate_efuse_preload.py"),
        str(config),
        "--output_file",
        str(hex_path),
    ]
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        raise AssertionError(
            f"eFuse image generation failed:\n  {exc.cmd}\n"
            f"  stdout: {exc.stdout}\n  stderr: {exc.stderr}"
        ) from exc
    cocotb.log.info("%s", result.stdout.strip())
    return hex_path


@pyuvm.test()
class smc_rom_flip_endianness_test(smc_base_test):
    """Fuse-sensed 1, written 0 and written 1: the ROM words follow the endianness bit."""

    required_evidence = (
        "CHK-NONVAC",
        "CHK-ROM-FLIP-CLEAR-PASSTHROUGH",
        "CHK-ROM-FLIP-FUSE-SENSED",
        "CHK-ROM-FLIP-SBA",
        "CHK-ROM-FLIP-SET-REVERSED",
    )
    min_evidence = 5

    auto_protocol_vip = False

    run_written_file_plusargs = ("smc_efuse_hex",)

    def build_phase(self) -> None:
        super().build_phase()
        self.image = load_image(write_flip_image())

    async def run_scenario(self) -> None:
        seq = smc_rom_flip_endianness_test_seq("smc_rom_flip_endianness_test_seq")
        cfg = {r.name: r for r in REGIONS}["SMC_CONFIG"].first_word
        seq.fuse_config = self.image.words[cfg] | (self.image.words[cfg + 1] << 32)
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
