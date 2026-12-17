# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC CPU ROM init files that the SMC and SMU pre-sim hooks stage.

``hw/sys/smc/dv/cocotb/dv_sim_prestage.py`` and ``hw/sys/smu/dv/cocotb_wrapper/
dv_sim_prestage.py`` write the init file of each SMC CPU ROM before the simulator
starts. These tests run each hook's ``stage()`` with no simulator and check the staged
files against expected word arrays built here, not by the hooks' parser:

* ``$readmemh`` and ``$readmemb`` sources expand with address records, comments and
  zero padding to the ROM depth, and a word past the depth or wider than 64 bits fails;
* with no selector ``u_dut`` gets all zeros and the dual ``u_bfm`` the ``u_dut`` image;
* the record names each source and the sha256 of the source and of the staged file;
* a selector naming a missing or unreadable file fails with no staged file;
* the selector check fails a leaf whose simulator selectors differ from the record.

Each hook loads under its own module name, so neither ``python_root`` joins
``sys.path``. Run from the repository root:

    python3 -m unittest discover tools/dv/tests -p 'test_smc_rom_prestage.py'
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SMC_HOOK = ROOT / "hw" / "sys" / "smc" / "dv" / "cocotb" / "dv_sim_prestage.py"
SMU_HOOK = ROOT / "hw" / "sys" / "smu" / "dv" / "cocotb_wrapper" / "dv_sim_prestage.py"
ROM_INIT = ROOT / "hw" / "sys" / "smc" / "dv" / "cocotb" / "smc_rom_init.py"

# The SMC boot ROM holds 128 KiB as 64-bit words (hw/sys/smc/doc/cpu.adoc, rom.adoc).
WIDTH = 64
DEPTH = 128 * 1024 * 8 // WIDTH


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smc_hook = _load("_test_smc_dv_sim_prestage", SMC_HOOK)
smu_hook = _load("_test_smu_dv_sim_prestage", SMU_HOOK)
rom_init = _load("_test_smc_rom_init", ROM_INIT)


def _flat(words: list[int]) -> str:
    return "".join(f"{w:016x}\n" for w in words)


def _staged_words(path: Path) -> list[int]:
    lines = path.read_text(encoding="ascii").splitlines()
    return [int(line, 16) for line in lines]


class _Leaf(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name) / "leaf"
        self.root = Path(tmp.name) / "repo"
        self.cwd.mkdir()
        self.root.mkdir()

    def stage(self, hook, sim_args):
        with redirect_stdout(io.StringIO()) as out:
            hook.stage("t", 1, self.cwd, sim_args=sim_args, root=str(self.root))
        return out.getvalue()

    def assert_nothing_staged(self) -> None:
        names = ("smc_rom_init.hex", "smc_bfm_rom_init.hex", "smc_rom_init.sha256")
        self.assertEqual([n for n in names if (self.cwd / n).exists()], [])


class TestExpansion(_Leaf):
    def test_readmemh_address_records_comments_and_zero_padding(self) -> None:
        (self.cwd / "img.rom.hex").write_text(
            "// header\n0000000000000013\n/* skipped\n ffff */ 1_0\n@100\nDEADBEEF00000001\n"
            "@3fff ffffffffffffffff\n",
            encoding="ascii",
        )
        self.stage(smc_hook, ["+smc_rom_image=img.rom.hex"])
        want = [0] * DEPTH
        want[0], want[1], want[0x100], want[0x3FFF] = 0x13, 0x10, 0xDEADBEEF00000001, (1 << 64) - 1
        self.assertEqual(_staged_words(self.cwd / "smc_rom_init.hex"), want)

    def test_readmemb_bin64(self) -> None:
        lines = [f"{(i * 0x0101010101010101) & ((1 << 64) - 1):064b}" for i in range(3)]
        (self.cwd / "prod_rom.bin64").write_text(
            "\n".join(lines) + "\n@10\n101\n", encoding="ascii"
        )
        self.stage(smc_hook, ["+smc_rom_image=prod_rom.bin64"])
        want = [0] * DEPTH
        want[0:3] = [0, 0x0101010101010101, 0x0202020202020202]
        want[0x10] = 5
        self.assertEqual(_staged_words(self.cwd / "smc_rom_init.hex"), want)

    def test_word_past_depth_fails_with_nothing_staged(self) -> None:
        (self.cwd / "big.hex").write_text("@3fff\n1\n2\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "past the ROM depth"):
            self.stage(smc_hook, ["+smc_rom_image=big.hex"])
        self.assert_nothing_staged()

    def test_word_wider_than_64_bits_fails_with_nothing_staged(self) -> None:
        (self.cwd / "wide.hex").write_text("1" + "0" * 16 + "\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "wider than 64 bits"):
            self.stage(smu_hook, ["+smc_rom_image=wide.hex"])
        self.assert_nothing_staged()

    def test_non_word_token_fails_with_nothing_staged(self) -> None:
        for name, token in (("prefixed.hex", "0x13"), ("prefixed.bin64", "0b101")):
            with self.subTest(name=name):
                (self.cwd / name).write_text(token + "\n", encoding="ascii")
                with self.assertRaisesRegex(ValueError, "is not a base-"):
                    self.stage(smc_hook, [f"+smc_rom_image={name}"])
                self.assert_nothing_staged()


class TestDefaults(_Leaf):
    def test_no_selector_stages_all_zero_dut_and_bfm(self) -> None:
        self.stage(smc_hook, ["+smc_efuse_hex=x.hex"])
        for name in ("smc_rom_init.hex", "smc_bfm_rom_init.hex"):
            self.assertEqual(_staged_words(self.cwd / name), [0] * DEPTH, name)

    def test_bfm_defaults_to_dut_image(self) -> None:
        (self.cwd / "dut.hex").write_text("@2\nabc\n", encoding="ascii")
        self.stage(smc_hook, ["+smc_rom_image=dut.hex"])
        want = [0] * DEPTH
        want[2] = 0xABC
        self.assertEqual(_staged_words(self.cwd / "smc_bfm_rom_init.hex"), want)
        self.assertEqual(_staged_words(self.cwd / "smc_rom_init.hex"), want)

    def test_bfm_selector_is_independent(self) -> None:
        (self.cwd / "dut.hex").write_text("1\n", encoding="ascii")
        (self.cwd / "bfm.rom.hex").write_text("2\n", encoding="ascii")
        self.stage(smc_hook, ["+smc_rom_image=dut.hex", "+smc_bfm_rom_image=bfm.rom.hex"])
        self.assertEqual(_staged_words(self.cwd / "smc_rom_init.hex")[0], 1)
        self.assertEqual(_staged_words(self.cwd / "smc_bfm_rom_init.hex")[0], 2)

    def test_smu_hook_stages_only_the_dut_file(self) -> None:
        self.stage(smu_hook, [])
        self.assertEqual(_staged_words(self.cwd / "smc_rom_init.hex"), [0] * DEPTH)
        self.assertFalse((self.cwd / "smc_bfm_rom_init.hex").exists())

    def test_last_selector_wins_and_relative_falls_back_to_root(self) -> None:
        (self.root / "a.hex").write_text("a\n", encoding="ascii")
        (self.root / "b.hex").write_text("b\n", encoding="ascii")
        (self.cwd / "b.hex").write_text("c\n", encoding="ascii")
        self.stage(smc_hook, ["+smc_rom_image=b.hex", "+smc_rom_image=a.hex"])
        self.assertEqual(_staged_words(self.cwd / "smc_rom_init.hex")[0], 0xA)
        self.stage(smc_hook, ["+smc_rom_image=b.hex"])
        self.assertEqual(_staged_words(self.cwd / "smc_rom_init.hex")[0], 0xC)


class TestRecord(_Leaf):
    def test_record_names_sources_and_digests(self) -> None:
        dut = self.cwd / "dut.hex"
        dut.write_text("5\n", encoding="ascii")
        out = self.stage(smc_hook, ["+smc_rom_image=dut.hex"])
        record = (self.cwd / "smc_rom_init.sha256").read_text(encoding="ascii").splitlines()
        self.assertEqual(len(record), 2)
        want_staged = [5] + [0] * (DEPTH - 1)
        for line, (inst, selector, staged) in zip(
            record,
            (("u_dut", "dut.hex", "smc_rom_init.hex"), ("u_bfm", "-", "smc_bfm_rom_init.hex")),
        ):
            fields = dict(tok.split("=", 1) for tok in line.split())
            self.assertEqual(fields["instance"], inst)
            self.assertEqual(fields["selector"], selector)
            self.assertEqual(fields["source"], str(dut))
            self.assertEqual(fields["source_sha256"], hashlib.sha256(dut.read_bytes()).hexdigest())
            self.assertEqual(fields["staged"], staged)
            self.assertEqual(
                fields["staged_sha256"], hashlib.sha256(_flat(want_staged).encode()).hexdigest()
            )
            self.assertEqual(
                fields["staged_sha256"],
                hashlib.sha256((self.cwd / staged).read_bytes()).hexdigest(),
            )
            self.assertIn(f"ROM-IMAGE {line}", out)

    def test_zero_default_records_no_source(self) -> None:
        self.stage(smu_hook, [])
        fields = dict(
            tok.split("=", 1)
            for tok in (self.cwd / "smc_rom_init.sha256").read_text(encoding="ascii").split()
        )
        self.assertEqual(
            (fields["selector"], fields["source"], fields["source_sha256"]), ("-", "-", "-")
        )


class TestBadSelector(_Leaf):
    def test_missing_selector_file_fails_with_nothing_staged(self) -> None:
        self.stage(smc_hook, [])
        with self.assertRaisesRegex(FileNotFoundError, r"\+smc_bfm_rom_image=gone.rom.hex"):
            self.stage(smc_hook, ["+smc_bfm_rom_image=gone.rom.hex"])
        self.assert_nothing_staged()

    def test_directory_selector_fails_with_nothing_staged(self) -> None:
        (self.cwd / "dir.hex").mkdir()
        with self.assertRaisesRegex(FileNotFoundError, r"\+smc_rom_image=dir.hex"):
            self.stage(smu_hook, ["+smc_rom_image=dir.hex"])
        self.assert_nothing_staged()

    def test_unreadable_selector_file_fails_with_nothing_staged(self) -> None:
        (self.cwd / "img.hex").write_text("1\n", encoding="ascii")
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(FileNotFoundError, "denied"):
                self.stage(smc_hook, ["+smc_rom_image=img.hex"])
        self.assert_nothing_staged()


class TestSelectorCheck(_Leaf):
    def test_matching_selectors_pass(self) -> None:
        (self.cwd / "dut.hex").write_text("1\n", encoding="ascii")
        self.stage(smc_hook, ["+smc_rom_image=dut.hex"])
        lines = rom_init.check_record(
            {"smc_rom_image": "dut.hex"}, self.cwd, rom_init.SMC_INSTANCES
        )
        self.assertEqual(len(lines), 2)

    def test_selector_the_hook_did_not_see_fails(self) -> None:
        self.stage(smc_hook, [])
        with self.assertRaisesRegex(AssertionError, "selector mismatch: u_dut"):
            rom_init.check_record({"smc_rom_image": "x.hex"}, self.cwd, rom_init.SMC_INSTANCES)

    def test_recorded_selector_the_leaf_lacks_fails(self) -> None:
        (self.cwd / "bfm.hex").write_text("1\n", encoding="ascii")
        self.stage(smc_hook, ["+smc_bfm_rom_image=bfm.hex"])
        with self.assertRaisesRegex(AssertionError, "selector mismatch: u_bfm"):
            rom_init.check_record({}, self.cwd, rom_init.SMC_INSTANCES)

    def test_absent_record_fails(self) -> None:
        with self.assertRaisesRegex(AssertionError, "is absent"):
            rom_init.check_record({}, self.cwd, rom_init.SMU_INSTANCES)


if __name__ == "__main__":
    unittest.main()
