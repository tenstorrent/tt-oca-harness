# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fixtures for the Verilator warning classes the DV builds make fatal or waive.

The native profile makes MODDUP fatal, as VCS rejects a design unit declared twice
(Error-[MPD]), and `generate_filelist` waives it only for the Bender source a stub
shadows. It makes MULTIDRIVEN fatal, as VCS (Error-[ICPD]) and Xcelium (*E,MULAXX) reject
two always_ff blocks writing one variable, and waives it only per file and variable. The
Verilator cases run where `verilator` is on PATH.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests
"""

import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runlib import stages  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILE = REPO_ROOT / "hw/common/dv/configs/profiles/native.toml"
RUN_DV_DOC = REPO_ROOT / "tools/dv/doc/run-dv.adoc"
WNO = re.compile(r'"-Wno-([A-Za-z0-9_]+)"')
VLT_RULE = re.compile(r"lint_off\s+-rule\s+([A-Za-z0-9_]+)")


def profile_verilator_flags() -> list[str]:
    profile = tomllib.loads(PROFILE.read_text(encoding="utf-8"))
    target = profile["target_defaults"]["default"]
    return stages._verilator_target_flags(REPO_ROOT, target)


def dv_waiver_files() -> list[Path]:
    """The DV run configurations and the checked-in Verilator configs of the DV trees."""
    try:
        listed = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "*.toml", "*.vlt"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise unittest.SkipTest(f"git ls-files unavailable: {exc}") from exc
    keep = []
    for rel in listed:
        if rel.endswith("_sim_cfg.toml") or rel.startswith("hw/common/dv/configs/"):
            keep.append(REPO_ROOT / rel)
        elif rel.endswith(".vlt") and not rel.startswith("vendor/") and "/dv/" in rel:
            keep.append(REPO_ROOT / rel)
    return keep


class ProfileAndConfigs(unittest.TestCase):
    def test_the_native_profile_makes_moddup_fatal(self):
        flags = profile_verilator_flags()
        self.assertIn("-Werror-MODDUP", flags)
        self.assertNotIn("-Wno-MODDUP", flags)

    def test_the_native_profile_makes_multidriven_fatal(self):
        flags = profile_verilator_flags()
        self.assertIn("-Werror-MULTIDRIVEN", flags)
        self.assertNotIn("-Wno-MULTIDRIVEN", flags)

    def test_the_profile_configuration_files_exist(self):
        configs = [flag for flag in profile_verilator_flags() if flag.endswith(".vlt")]
        self.assertTrue(configs)
        for config in configs:
            self.assertTrue(Path(config).is_file(), config)

    def test_every_multidriven_waiver_names_one_file_and_message(self):
        configs = [Path(f) for f in profile_verilator_flags() if f.endswith(".vlt")]
        for path in [*dv_waiver_files(), *configs]:
            text = path.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn("-Wno-MULTIDRIVEN", text, path)
            for line in text.splitlines():
                if VLT_RULE.search(line) and "MULTIDRIVEN" in line:
                    self.assertRegex(line, r' -file "[^"]*\.s?vh?" -match "[^"]+"', path)

    def test_no_dv_config_waives_moddup(self):
        for path in dv_waiver_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            codes = set(WNO.findall(text)) | set(VLT_RULE.findall(text))
            self.assertNotIn("MODDUP", codes, f"{path.relative_to(REPO_ROOT)} waives MODDUP")

    def test_run_dv_names_every_class_a_dv_config_waives(self):
        doc = RUN_DV_DOC.read_text(encoding="utf-8")
        for path in dv_waiver_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            for code in set(WNO.findall(text)) | set(VLT_RULE.findall(text)):
                if code != "fatal" and f"`{code}`" not in doc:
                    self.fail(f"{path.relative_to(REPO_ROOT)} waives {code}; run-dv.adoc omits it")


class StubFixture(unittest.TestCase):
    """A Bender filelist naming `rtl/m.sv` and `rtl/other.sv`, and a stub `stubs/m.sv`."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        files = {
            "stubs/m.sv": "module m;\nendmodule\n",
            "stubs/n.sv": "module n;\nendmodule\n",
            "rtl/m.sv": "module m;\nendmodule\n",
            "rtl/other.sv": "module other;\nendmodule\n",
            "tb/other_copy.sv": "module other;\nendmodule\n",
            "tb/top.sv": "module top;\n  m u_m ();\n  other u_other ();\nendmodule\n",
        }
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.bender_text = "".join(f"{self.root / rel}\n" for rel in ("rtl/m.sv", "rtl/other.sv"))

    def generate(self, tool: str, *, stubs: list[str], sources: tuple[str, ...] = ()) -> list[str]:
        """Run `generate_filelist` for `tool` and return the compile filelist's lines."""
        build = {
            "filelist": "build/compile.f",
            "bender_filelist": "build/bender.f",
            "bender_targets": [],
            "stubs": stubs,
            "sources": list(sources),
            "top_file": "tb/top.sv",
        }
        flow = SimpleNamespace(raw={"build": build}, path=self.root / "fixture_sim_cfg.toml")

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["bender", "script"]:
                kwargs["stdout"].write(self.bender_text)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        logs = self.root / "logs"
        with mock.patch.object(stages.subprocess, "run", side_effect=fake_run):
            rc = stages.generate_filelist(
                flow,
                self.root,
                {"build": build},
                False,
                logs / "flist.log",
                logs / "flist.sh",
                logs / "flist.env",
                True,
                tool=tool,
            )
        self.assertEqual(rc, 0)
        return (self.root / "build/compile.f").read_text(encoding="utf-8").splitlines()


class GenerateFilelist(StubFixture):
    def test_verilator_lists_a_waiver_for_each_shadowed_bender_source(self):
        lines = self.generate("verilator", stubs=["stubs/m.sv", "stubs/n.sv"])
        waiver = self.root / "build/compile.vlt"
        self.assertEqual(lines[0], str(waiver))
        self.assertEqual(
            waiver.read_text(encoding="utf-8"),
            f'`verilator_config\nlint_off -rule MODDUP -file "{self.root / "rtl/m.sv"}"\n',
        )
        self.assertLess(
            lines.index(str(self.root / "stubs/m.sv")),
            lines.index(f"-f {self.root / 'build/bender.f'}"),
        )

    def test_a_stub_that_shadows_nothing_needs_no_waiver(self):
        lines = self.generate("verilator", stubs=["stubs/n.sv"])
        self.assertFalse([line for line in lines if line.endswith(".vlt")])

    def test_vcs_drops_the_shadowing_stub_and_lists_no_waiver(self):
        lines = self.generate("vcs", stubs=["stubs/m.sv", "stubs/n.sv"])
        self.assertNotIn(str(self.root / "stubs/m.sv"), lines)
        self.assertIn(str(self.root / "stubs/n.sv"), lines)
        self.assertFalse([line for line in lines if line.endswith(".vlt")])


@unittest.skipUnless(shutil.which("verilator"), "verilator is not on PATH")
class VerilatorRejectsDuplicates(StubFixture):
    """The native profile's Verilator flags over a generated compile filelist."""

    def lint(self, **generate_kwargs) -> subprocess.CompletedProcess:
        self.generate("verilator", **generate_kwargs)
        return subprocess.run(
            [
                "verilator",
                "--lint-only",
                *profile_verilator_flags(),
                "--top-module",
                "top",
                "-f",
                str(self.root / "build/compile.f"),
            ],
            cwd=self.root,
            capture_output=True,
            text=True,
        )

    def assert_moddup(self, proc: subprocess.CompletedProcess) -> None:
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("%Error-MODDUP", proc.stdout + proc.stderr)

    def test_a_stub_shadowing_its_bender_source_builds(self):
        proc = self.lint(stubs=["stubs/m.sv"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_a_bender_source_listed_again_fails(self):
        self.assert_moddup(self.lint(stubs=[], sources=("rtl/other.sv",)))

    def test_a_second_file_declaring_a_module_fails(self):
        self.assert_moddup(self.lint(stubs=[], sources=("tb/other_copy.sv",)))

    def test_the_shadowed_source_listed_again_fails(self):
        self.assert_moddup(self.lint(stubs=["stubs/m.sv"], sources=("rtl/m.sv",)))


class VerilatorTargetFlags(unittest.TestCase):
    def test_repo_root_names_the_repository(self):
        target = {"tools": {"verilator": {"flags": ["-Wno-fatal", "{repo_root}/x/w.vlt"]}}}
        self.assertEqual(
            stages._verilator_target_flags(Path("/repo"), target), ["-Wno-fatal", "/repo/x/w.vlt"]
        )


# Two processes writing `q`: the forms VCS and Xcelium reject.
MULTIPLE_DRIVERS = {
    "two_always_ff": "  always_ff @(posedge c1) q <= a;\n  always_ff @(posedge c2) q <= b;\n",
    "always_comb_and_always_ff": "  always_comb q = a;\n  always_ff @(posedge c1) q <= b;\n",
}


@unittest.skipUnless(shutil.which("verilator"), "verilator is not on PATH")
class VerilatorRejectsMultipleDrivers(unittest.TestCase):
    """The native profile's Verilator flags over a module writing one variable twice."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def lint(self, body: str, *configs: Path) -> subprocess.CompletedProcess:
        top = self.root / "t.sv"
        ports = "input logic c1, input logic c2, input logic a, input logic b, output logic q"
        top.write_text(f"module t ({ports});\n{body}endmodule\n", encoding="utf-8")
        argv = ["verilator", "--lint-only", *profile_verilator_flags(), *map(str, configs)]
        return subprocess.run(
            [*argv, "--top-module", "t", str(top)],
            cwd=self.root,
            capture_output=True,
            text=True,
        )

    def test_each_rejected_form_fails(self):
        for name, body in MULTIPLE_DRIVERS.items():
            with self.subTest(form=name):
                proc = self.lint(body)
                self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn("%Error-MULTIDRIVEN", proc.stdout + proc.stderr)

    def test_a_waiver_naming_the_file_and_variable_builds(self):
        waiver = self.root / "w.vlt"
        waiver.write_text(
            '`verilator_config\nlint_off -rule MULTIDRIVEN -file "*/t.sv" -match "*\'q\'*"\n',
            encoding="utf-8",
        )
        proc = self.lint(MULTIPLE_DRIVERS["two_always_ff"], waiver)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
