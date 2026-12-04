# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU prestage: the SEP boot ROM init file.

``hw/sys/smu/dv/cocotb_wrapper/dv_sim_prestage.py`` writes the image that
``+sep_boot_rom_image`` selects to the SEP boot ROM init file in the sim directory
before the simulator starts, and records the source and staged sha256. These tests
hold that contract with no simulator:

* the staged file is the memory the source describes under ``$readmemh`` rules,
  one word per line for all 8192 72-bit words of the ROM;
* a test with no selector gets zero data words with valid parity;
* the record holds the sha256 of the source and of the staged file;
* a selector with no value, or one that names no file, raises and leaves no
  staged file.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests -p 'test_smu_sep_boot_rom_prestage.py'
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
_HOOK = ROOT / "hw" / "sys" / "smu" / "dv" / "cocotb_wrapper" / "dv_sim_prestage.py"
# The SEP hook has the same module name, so this one loads under its own.
_SPEC = importlib.util.spec_from_file_location("smu_dv_sim_prestage", _HOOK)
H = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(H)

DEPTH = 8192
ZERO_WORD = "ff" + "0" * 16
ITEM = "smu_sep_boot_rom_prestage_unit"


def _stage(cwd: Path, sim_args: list[str]) -> None:
    with redirect_stdout(io.StringIO()):
        H.stage(ITEM, 1, cwd, sim_args=sim_args)


class SmuSepBootRomStageTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cwd = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _staged(self) -> list[str]:
        return (self.cwd / H.SEP_BOOT_ROM_INIT_FILE).read_text().splitlines()

    def _assert_staged(self, want: list[str]) -> None:
        # assertEqual's diff of two full-depth images takes hours, so report the first wrong word.
        got = self._staged()
        self.assertEqual(len(got), len(want))
        wrong = [(i, g, w) for i, (g, w) in enumerate(zip(got, want)) if g != w]
        self.assertEqual(wrong[:1], [], f"{len(wrong)} staged words differ")

    def _record(self) -> dict[str, str]:
        text = (self.cwd / H.SEP_BOOT_ROM_RECORD_FILE).read_text()
        return dict(tok.split("=", 1) for tok in text.split())

    def _source(self, text: str, name: str = "img.hex") -> list[str]:
        (self.cwd / name).write_text(text)
        return [f"{H.SEP_BOOT_ROM_SELECTOR}={name}"]

    def _plant_stale_outputs(self) -> None:
        (self.cwd / H.SEP_BOOT_ROM_INIT_FILE).write_text("stale\n")
        (self.cwd / H.SEP_BOOT_ROM_RECORD_FILE).write_text("stale\n")

    def _assert_nothing_staged(self) -> None:
        self.assertFalse((self.cwd / H.SEP_BOOT_ROM_INIT_FILE).exists())
        self.assertFalse((self.cwd / H.SEP_BOOT_ROM_RECORD_FILE).exists())

    def test_tb_names_the_staged_init_file(self) -> None:
        tb = (ROOT / "hw" / "sys" / "smu" / "dv" / "tb" / "tb_wrapper_top.sv").read_text()
        self.assertIn(f'localparam string SepBootRomInitFile = "{H.SEP_BOOT_ROM_INIT_FILE}";', tb)

    def test_no_selector_stages_zero_data_words(self) -> None:
        self._plant_stale_outputs()
        _stage(self.cwd, ["+other=1"])
        self._assert_staged([ZERO_WORD] * DEPTH)
        record = self._record()
        self.assertEqual(record["source"], "none")
        self.assertEqual(record["words"], str(DEPTH))

    def test_selected_image_expands_to_full_depth(self) -> None:
        text = "// header\nff1111111111111111\n@0010\nffaaaaaaaaaaaaaaaa ffbbbbbbbbbbbbbbbb\n"
        _stage(self.cwd, self._source(text))
        want = [ZERO_WORD] * DEPTH
        want[0] = "ff1111111111111111"
        want[0x10] = "ffaaaaaaaaaaaaaaaa"
        want[0x11] = "ffbbbbbbbbbbbbbbbb"
        self._assert_staged(want)

    def test_last_selector_wins(self) -> None:
        self._source("ff2222222222222222\n", "second.hex")
        args = self._source("ff1111111111111111\n", "first.hex") + [
            f"{H.SEP_BOOT_ROM_SELECTOR}=second.hex"
        ]
        _stage(self.cwd, args)
        self.assertEqual(self._staged()[0], "ff2222222222222222")

    def test_record_holds_source_and_staged_digests(self) -> None:
        text = "@00000002\n0123456789abcdef\n"
        _stage(self.cwd, self._source(text))
        record = self._record()
        self.assertEqual(record["source"], str(self.cwd / "img.hex"))
        self.assertEqual(record["source_sha256"], hashlib.sha256(text.encode()).hexdigest())
        staged = (self.cwd / H.SEP_BOOT_ROM_INIT_FILE).read_bytes()
        self.assertEqual(record["staged_sha256"], hashlib.sha256(staged).hexdigest())
        self.assertEqual(record["staged"], H.SEP_BOOT_ROM_INIT_FILE)

    def test_selector_without_value_raises_and_stages_nothing(self) -> None:
        for arg in (H.SEP_BOOT_ROM_SELECTOR, f"{H.SEP_BOOT_ROM_SELECTOR}="):
            with self.subTest(arg=arg):
                self._plant_stale_outputs()
                with self.assertRaisesRegex(FileNotFoundError, "names no image file"):
                    _stage(self.cwd, [arg])
                self._assert_nothing_staged()

    def test_missing_selector_file_raises_and_stages_nothing(self) -> None:
        self._plant_stale_outputs()
        with self.assertRaisesRegex(FileNotFoundError, "is not a file"):
            _stage(self.cwd, [f"{H.SEP_BOOT_ROM_SELECTOR}=absent.hex"])
        self._assert_nothing_staged()

    def test_word_past_depth_raises_and_stages_nothing(self) -> None:
        with self.assertRaisesRegex(ValueError, "past the ROM depth"):
            _stage(self.cwd, self._source("@00001fff\n1\n2\n"))
        self._assert_nothing_staged()


if __name__ == "__main__":
    unittest.main()
