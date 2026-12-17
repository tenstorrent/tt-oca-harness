# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP prestage: the boot ROM init file.

``hw/sys/sep/dv/cocotb/dv_sim_prestage.py`` writes the image that
``+sep_boot_rom_image`` selects, or the committed stub, to the boot ROM init file
in the sim directory before the simulator starts, and records the source and
staged sha256. These tests hold that contract with no simulator:

* the staged file is the memory the source describes under ``$readmemh`` rules,
  one word per line for all 8192 72-bit words of the ROM (64 KiB of data and the parity bytes);
* a word past the ROM depth or wider than 72 bits is rejected;
* a test with no selector gets the committed stub;
* the record holds the sha256 of the source and of the staged file;
* a selector that names a missing or unreadable file raises and leaves no
  staged file.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests -p 'test_sep_boot_rom_prestage.py'
"""

from __future__ import annotations

import builtins
import hashlib
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
COCOTB = ROOT / "hw" / "sys" / "sep" / "dv" / "cocotb"
for p in (str(COCOTB / "env"), str(COCOTB)):
    if p not in sys.path:
        sys.path.insert(0, p)

import dv_sim_prestage as H  # noqa: E402

DEPTH = 8192
ZERO_WORD = 0xFF << 64
STUB = COCOTB / "tests" / "sep_boot_rom.hex"
ITEM = "sep_boot_rom_prestage_unit"


def _stage(cwd: Path, sim_args: list[str]) -> bool:
    with redirect_stdout(io.StringIO()):
        return H.stage(ITEM, 1, cwd, sim_args=sim_args)


def _staged(cwd: Path) -> list[str]:
    return (cwd / H.BOOT_ROM_INIT_FILE).read_text().splitlines()


def _flat(words: dict[int, int]) -> list[str]:
    return [f"{words.get(i, ZERO_WORD):018x}" for i in range(DEPTH)]


class BootRomStageTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cwd = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _source(self, text: str, name: str = "img.hex") -> list[str]:
        (self.cwd / name).write_text(text)
        return [f"{H.BOOT_ROM_SELECTOR}={name}"]

    def _assert_nothing_staged(self) -> None:
        self.assertFalse((self.cwd / H.BOOT_ROM_INIT_FILE).exists())
        self.assertFalse((self.cwd / H.BOOT_ROM_RECORD_FILE).exists())

    def test_word_past_depth_or_wider_than_width_is_rejected(self) -> None:
        cases = {
            "past the ROM depth": "@00001fff\n1\n2\n",
            "wider than 72 bits": "@00000004\n1" + "0" * 18 + "\n",
        }
        for message, text in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    _stage(self.cwd, self._source(text))
                self._assert_nothing_staged()

    def test_address_records_and_comments_expand_with_zero_padding(self) -> None:
        text = (
            "// SPDX-License-Identifier: Apache-2.0\n"
            "ff1111111111111111 ff22_2222_2222_2222_22\n"
            "/* ff3333333333333333\n   ff4444444444444444 */\n"
            "@00000010 // jump\n"
            "ffaaaaaaaaaaaaaaaa\n"
            "@1fff\n"
            "ffffffffffffffffff\n"
        )
        _stage(self.cwd, self._source(text))
        want = {
            0x0000: 0xFF_1111_1111_1111_1111,
            0x0001: 0xFF_2222_2222_2222_2222,
            0x0010: 0xFF_AAAA_AAAA_AAAA_AAAA,
            0x1FFF: (1 << 72) - 1,
        }
        self.assertEqual(_staged(self.cwd), _flat(want))

    def test_no_selector_stages_the_committed_stub(self) -> None:
        stub = [
            int(tok, 16)
            for line in STUB.read_text().splitlines()
            if not line.startswith("//")
            for tok in line.split()
        ]
        self.assertFalse(_stage(self.cwd, []))
        self.assertEqual(_staged(self.cwd), _flat(dict(enumerate(stub))))
        record = (self.cwd / H.BOOT_ROM_RECORD_FILE).read_text()
        self.assertIn(f"source={STUB.resolve()} ", record)

    def test_record_holds_source_and_staged_digests(self) -> None:
        text = "@00000002\n0123456789abcdef\n"
        _stage(self.cwd, self._source(text))
        record = (self.cwd / H.BOOT_ROM_RECORD_FILE).read_text().split()
        fields = dict(tok.split("=", 1) for tok in record)
        self.assertEqual(fields["source_sha256"], hashlib.sha256(text.encode()).hexdigest())
        staged = (self.cwd / H.BOOT_ROM_INIT_FILE).read_bytes()
        self.assertEqual(fields["staged_sha256"], hashlib.sha256(staged).hexdigest())
        self.assertEqual(fields["staged"], H.BOOT_ROM_INIT_FILE)

    def _plant_stale_outputs(self) -> None:
        (self.cwd / H.BOOT_ROM_INIT_FILE).write_text("stale\n")
        (self.cwd / H.BOOT_ROM_RECORD_FILE).write_text("stale\n")

    def test_missing_selector_file_raises_and_stages_nothing(self) -> None:
        self._plant_stale_outputs()
        with self.assertRaises(FileNotFoundError):
            _stage(self.cwd, [f"{H.BOOT_ROM_SELECTOR}=absent.hex"])
        self._assert_nothing_staged()

    def test_unreadable_selector_file_raises_and_stages_nothing(self) -> None:
        (self.cwd / "a_dir").mkdir()
        self._plant_stale_outputs()
        with self.assertRaises(OSError):
            _stage(self.cwd, [f"{H.BOOT_ROM_SELECTOR}=a_dir"])
        self._assert_nothing_staged()

        args = self._source("0\n", "locked.hex")
        locked = self.cwd / "locked.hex"
        real_open = builtins.open

        def deny(file, *a, **kw):
            if Path(file) == locked:
                raise PermissionError(13, "Permission denied", str(file))
            return real_open(file, *a, **kw)

        self._plant_stale_outputs()
        with mock.patch("builtins.open", deny), self.assertRaises(PermissionError):
            _stage(self.cwd, args)
        self._assert_nothing_staged()


if __name__ == "__main__":
    unittest.main()
