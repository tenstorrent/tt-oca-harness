# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP committed boot images: each matches the source it is generated from.

Two committed images feed the SEP CPU boot tests directly, so nothing in a
simulation regenerates them. These tests run with no simulator:

* ``hw/sys/sep/dv/tb/efuse_preloads/sep_efuse_lc_test_dev.hex`` is byte-equal to
  the ``--emit`` output of ``sep_generate_efuse_preload.py`` for
  ``efuse_configurations/sep_efuse_lc_test_dev.toml``;
* ``hw/sys/sep/dv/cocotb/tests/sep_boot_rom_iccm_jump.hex`` holds one Boot ROM
  word, ``lui t0, <ICCM base>`` then ``jalr x0, 0(t0)``, with its byte parity.
  The instructions are encoded here from the RISC-V base ISA U-type and I-type
  field layout, the ICCM base comes from the generated register map and the
  parity from ``sep_rom_image.rom_word_with_parity``.

A mutated copy of each image must fail its check, so a check that compares
nothing cannot pass.

Run from the repository root:

    python3 -m unittest tools/dv/tests/test_sep_committed_boot_images.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DV = ROOT / "hw" / "sys" / "sep" / "dv"
ENV = DV / "cocotb" / "env"
if str(ENV) not in sys.path:
    sys.path.insert(0, str(ENV))

from sep_reg_meta import sym  # noqa: E402
from sep_rom_image import rom_word_with_parity  # noqa: E402

GENERATOR = ENV / "sep_generate_efuse_preload.py"
PRELOAD_TOML = DV / "tb" / "efuse_preloads" / "efuse_configurations" / "sep_efuse_lc_test_dev.toml"
PRELOAD_HEX = DV / "tb" / "efuse_preloads" / "sep_efuse_lc_test_dev.hex"
JUMP_HEX = DV / "cocotb" / "tests" / "sep_boot_rom_iccm_jump.hex"

# RISC-V base ISA (RV32I) opcodes and the register number of t0.
OP_LUI = 0b0110111
OP_JALR = 0b1100111
X0, T0 = 0, 5
ROM_WORD_DIGITS = 18  # 72-bit ROM macro word: 8 parity bits above 64 data bits


def u_type(opcode: int, rd: int, imm20: int) -> int:
    """imm[31:12] | rd[11:7] | opcode[6:0]."""
    return ((imm20 & 0xF_FFFF) << 12) | (rd << 7) | opcode


def i_type(opcode: int, rd: int, funct3: int, rs1: int, imm12: int) -> int:
    """imm[31:20] | rs1[19:15] | funct3[14:12] | rd[11:7] | opcode[6:0]."""
    return ((imm12 & 0xFFF) << 20) | (rs1 << 15) | (funct3 << 12) | (rd << 7) | opcode


def expected_jump_word() -> int:
    base = sym("SEP_ICCM_MEM_BASE_ADDR")
    if base & 0xFFF:
        raise AssertionError(f"ICCM base 0x{base:08x} is not 4 KiB aligned; lui cannot reach it")
    lui = u_type(OP_LUI, T0, base >> 12)
    jalr = i_type(OP_JALR, X0, 0, T0, 0)
    return rom_word_with_parity((jalr << 32) | lui)


def jump_hex_problems(path: Path) -> list[str]:
    """Differences between the ROM image at ``path`` and the expected jump word."""
    words = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("//")
    ]
    if len(words) != 1:
        return [f"{path.name}: {len(words)} data words, expect 1"]
    word = words[0]
    if len(word) != ROM_WORD_DIGITS:
        return [f"{path.name}: word '{word}' has {len(word)} digits, expect {ROM_WORD_DIGITS}"]
    got, want = int(word, 16), expected_jump_word()
    if got != want:
        return [f"{path.name}: word 0x{got:018x}, expect 0x{want:018x}"]
    return []


def preload_problems(path: Path) -> list[str]:
    """Differences between ``path`` and the generator's ``--emit`` output for the TOML."""
    with tempfile.TemporaryDirectory() as tmp:
        run = subprocess.run(
            [
                sys.executable,
                str(GENERATOR),
                "--emit",
                str(PRELOAD_TOML),
                "--output-dir",
                tmp,
            ],
            cwd=DV,
            capture_output=True,
            text=True,
            check=False,
        )
        if run.returncode != 0:
            return [f"generator exit {run.returncode}: {run.stdout}{run.stderr}"]
        emitted = Path(tmp) / f"{PRELOAD_TOML.stem}.hex"
        if not emitted.is_file():
            return [f"generator wrote no {emitted.name}"]
        if emitted.read_bytes() != path.read_bytes():
            return [f"{path.name} differs from the --emit output of {PRELOAD_TOML.name}"]
    return []


class CommittedBootImageTest(unittest.TestCase):
    def test_lc_test_dev_preload_matches_toml(self) -> None:
        self.assertEqual(preload_problems(PRELOAD_HEX), [])

    def test_lc_test_dev_preload_check_fails_on_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / PRELOAD_HEX.name
            lines = PRELOAD_HEX.read_text(encoding="utf-8").splitlines(keepends=True)
            first = lines[0].rstrip("\n")
            lines[0] = f"{int(first, 16) ^ 1:0{len(first)}x}\n"
            copy.write_text("".join(lines), encoding="utf-8")
            self.assertNotEqual(preload_problems(copy), [])

    def test_iccm_jump_word(self) -> None:
        self.assertEqual(jump_hex_problems(JUMP_HEX), [])

    def test_iccm_jump_check_fails_on_drift(self) -> None:
        text = JUMP_HEX.read_text(encoding="utf-8")
        word = f"{expected_jump_word():018x}"
        self.assertIn(word, text)
        flips = {
            "data": f"{expected_jump_word() ^ 1:018x}",
            "parity": f"{expected_jump_word() ^ (1 << 64):018x}",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for what, bad in flips.items():
                copy = Path(tmp) / f"{what}_{JUMP_HEX.name}"
                copy.write_text(text.replace(word, bad), encoding="utf-8")
                self.assertNotEqual(jump_hex_problems(copy), [], what)
            extra = Path(tmp) / f"extra_{JUMP_HEX.name}"
            shutil.copy(JUMP_HEX, extra)
            with extra.open("a", encoding="utf-8") as f:
                f.write(f"{word}\n")
            self.assertNotEqual(jump_hex_problems(extra), [])


if __name__ == "__main__":
    unittest.main()
