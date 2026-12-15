# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fixtures for the filelist check the Verilator DV builds run before verilating.

Verilator resolves a module or interface that no listed file declares by searching the
`+incdir` directories, while VCS and Xcelium compile only the files a filelist names. The check
runs slang over the build's filelist and fails on every design unit slang cannot resolve. The
slang cases run where `slang` is on PATH, the Verilator cases where `verilator` is.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests
"""

import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runlib import filelist_units, stages  # noqa: E402
from runlib.cli import parse_args  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
SLANG = shutil.which("slang")
# Each kind of design unit: its name, its declaration, and a use of it inside module `t`.
UNITS = {
    "module": ("leaf", "module leaf;\nendmodule\n", "  leaf u_leaf ();\n"),
    "interface": (
        "leaf_if",
        "interface leaf_if;\n  logic a;\nendinterface\n",
        "  leaf_if u_if ();\n",
    ),
    "package": (
        "leaf_pkg",
        "package leaf_pkg;\n  localparam int W = 4;\nendpackage\n",
        "  logic [leaf_pkg::W-1:0] w;\n",
    ),
}


class SlangArgv(unittest.TestCase):
    def test_only_the_defines_and_include_directories_of_the_build_carry_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            flist = Path(tmp) / "files.f"
            flist.write_text("/x/t.sv\n")
            build_args = ["--timing", "-Wno-fatal", "+define+A", "-DB=1", "-I/x/i", "--assert"]
            build_args += ["-CFLAGS", "-DC", "-f", str(flist)]
            argv = filelist_units.slang_argv("slang", build_args, flist, "t")
        self.assertEqual(
            argv[argv.index("--top") :],
            ["--top", "t", "+define+A", "+define+B=1", "+incdir+/x/i", "/x/t.sv"],
        )

    def test_the_filelist_entries_follow_the_leading_sources_without_its_verilator_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            flist = Path(tmp) / "files.f"
            flist.write_text("/x/files.vlt\n+incdir+/x/inc\n-f /x/bender.f\n/x/t.sv\n")
            argv = filelist_units.slang_argv("slang", [], flist, "t", ["/u/uvm_pkg.sv"])
        self.assertEqual(
            argv[argv.index("--top") + 2 :],
            ["/u/uvm_pkg.sv", "+incdir+/x/inc", "-f", "/x/bender.f", "/x/t.sv"],
        )


class IncdirFixture(unittest.TestCase):
    """A top module `t` that uses one unit whose file sits in an `+incdir` directory."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "inc").mkdir()

    def filelist(self, kind: str, *, listed: bool) -> Path:
        name, declaration, use = UNITS[kind]
        unit = self.dir / "inc" / f"{name}.sv"
        unit.write_text(declaration)
        top = self.dir / "t.sv"
        top.write_text(f"module t;\n{use}endmodule\n")
        vlt = self.dir / "files.vlt"
        vlt.write_text("`verilator_config\n")
        lines = [
            str(vlt),
            f"+incdir+{self.dir / 'inc'}",
            *([str(unit)] if listed else []),
            str(top),
        ]
        flist = self.dir / "files.f"
        flist.write_text("\n".join(lines) + "\n")
        return flist


@unittest.skipUnless(SLANG, "slang is not on PATH")
class SlangRejectsUnlistedUnits(IncdirFixture):
    def unresolved(self, kind: str, *, listed: bool, top: str = "t") -> list[str]:
        flist = self.filelist(kind, listed=listed)
        return filelist_units.unresolved_units(
            filelist_units.slang_argv(SLANG, [], flist, top), self.dir
        )

    def test_a_module_found_only_through_incdir_fails(self):
        self.assertEqual(
            self.unresolved("module", listed=False), ["t.sv:2:3: error: unknown module 'leaf'"]
        )

    def test_an_interface_found_only_through_incdir_fails(self):
        self.assertEqual(
            self.unresolved("interface", listed=False),
            ["t.sv:2:3: error: unknown module 'leaf_if'"],
        )

    def test_a_package_found_only_through_incdir_fails(self):
        self.assertRegex(
            "\n".join(self.unresolved("package", listed=False)),
            r"^t\.sv:2:\d+: error: unknown class or package 'leaf_pkg'$",
        )

    def test_every_unit_the_filelist_lists_passes(self):
        for kind in UNITS:
            with self.subTest(kind=kind):
                self.assertEqual(self.unresolved(kind, listed=True), [])

    def test_a_slang_failure_without_a_diagnostic_raises(self):
        with self.assertRaises(RuntimeError):
            self.unresolved("module", listed=True, top="missing")

    def test_the_build_check_fails_and_logs_the_unit(self):
        log = io.StringIO()
        with redirect_stdout(io.StringIO()):
            rc = stages._check_filelist_units(
                SimpleNamespace(ui="plain"),
                self.dir,
                [],
                self.filelist("module", listed=False),
                "t",
                log,
            )
        self.assertEqual(rc, 1)
        self.assertIn("t.sv:2:3: error: unknown module 'leaf'", log.getvalue())


class BuildCheck(IncdirFixture):
    def test_the_check_is_skipped_without_slang(self):
        out = io.StringIO()
        with mock.patch.object(stages.shutil, "which", return_value=None), redirect_stdout(out):
            rc = stages._check_filelist_units(
                SimpleNamespace(ui="plain"),
                self.dir,
                [],
                self.filelist("module", listed=False),
                "t",
                io.StringIO(),
            )
        self.assertEqual(rc, 0)
        self.assertIn("slang is not on PATH", out.getvalue())

    def test_the_cocotb_build_stops_before_it_loads_the_runner(self):
        args = parse_args(["--dut", "dtp", "--framework", "cocotb", "--tool", "verilator"])
        info = {
            "build": {},
            "target_name": "default",
            "options": {},
            "build_args": [],
            "filelist": self.filelist("module", listed=False),
            "top_module": "t",
            "sim_build": self.dir / "build",
            "rebuild": True,
            "rebuild_reason": "",
            "wave_format": "",
        }
        with (
            mock.patch.object(stages, "_cocotb_build_info", return_value=info),
            mock.patch.object(stages, "_check_filelist_units", return_value=1) as check,
            mock.patch.object(stages, "get_cocotb_runner") as runner,
            redirect_stdout(io.StringIO()),
        ):
            rc = stages.cocotb_build(
                None,
                REPO_ROOT,
                {},
                None,
                args,
                "verilator",
                self.dir,
                self.dir / "build.log",
                self.dir / "build.sh",
                self.dir / "build.env",
            )
        self.assertEqual(rc, 1)
        check.assert_called_once()
        runner.assert_not_called()

    def test_the_uvm_build_stops_before_it_verilates(self):
        args = parse_args(["--dut", "dtp", "--framework", "uvm", "--tool", "verilator"])
        uvm_src = self.dir / "uvm"
        info = {
            "uvm_src": uvm_src,
            "build_dir": self.dir / "build",
            "build_args": [],
            "coverage_args": [],
            "top": "t",
            "model": self.dir / "build" / "Vt",
            "filelist": self.filelist("module", listed=False),
            "options": {},
            "verilator_cfg": {},
        }
        with (
            mock.patch.object(stages, "_verilator_uvm_resolve_build", return_value=info),
            mock.patch.object(stages, "_check_filelist_units", return_value=1) as check,
            mock.patch.object(stages, "_run_elaboration") as elaborate,
        ):
            rc = stages.verilator_uvm_build(
                None,
                REPO_ROOT,
                {},
                args,
                self.dir / "build.log",
                self.dir / "build.sh",
                self.dir / "build.env",
            )
        self.assertEqual(rc, 1)
        self.assertEqual(
            check.call_args.args[-1], [f"+incdir+{uvm_src}", str(uvm_src / "uvm_pkg.sv")]
        )
        elaborate.assert_not_called()


@unittest.skipUnless(shutil.which("verilator"), "verilator is not on PATH")
class VerilatorSearchesIncdir(IncdirFixture):
    def lint(self, kind: str) -> subprocess.CompletedProcess[str]:
        flist = self.filelist(kind, listed=False)
        argv = [
            "verilator",
            "--lint-only",
            "--timing",
            "-sv",
            "--top-module",
            "t",
            "-f",
            str(flist),
        ]
        return subprocess.run(argv, cwd=self.dir, capture_output=True, text=True, check=False)

    def test_verilator_builds_a_module_found_only_through_incdir(self):
        proc = self.lint("module")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_verilator_builds_an_interface_found_only_through_incdir(self):
        proc = self.lint("interface")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_verilator_rejects_a_package_found_only_through_incdir(self):
        proc = self.lint("package")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("leaf_pkg", proc.stderr)


if __name__ == "__main__":
    unittest.main()
