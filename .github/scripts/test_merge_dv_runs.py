# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""
Unit tests for merge_dv_runs.py, and the check of the smu split itself. No network.

Run from anywhere: python3 .github/scripts/test_merge_dv_runs.py
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import merge_dv_runs as merger

REPO = Path(__file__).resolve().parents[2]
SMU_TESTLIST = REPO / "hw/sys/smu/dv/testlists/all.toml"
REGRESS = REPO / ".github/workflows/regress.yml"
RUN_DIR = "build/ci/runs/smu/verilator/weekly/1"
TESTLIST = """
[[tests]]
name = "a"
[[tests]]
name = "x"
[[groups]]
name = "g"
tests = ["a", "b", "c"]
[[groups]]
name = "g_1"
tests = ["a"]
[[groups]]
name = "g_2"
tests = ["c", "b"]
[[groups]]
name = "g_other"
tests = ["a"]
[[groups]]
name = "apart"
tests = ["x"]
"""
WORKFLOW = """
jobs:
  nightly:
    strategy:
      matrix:
        include:
          - dut: smu
            # items: hosted
            items: g_1
            label: g_1
          - dut: smc
            items: all
          - dut: smu
            items: g_2
            label: g_2
    steps:
      - name: Run
        with:
          dut: ${{ matrix.dut }}
          label: ${{ matrix.label || '' }}
          items: ${{ matrix.items }}
  weekly-smu:
    name: verilator-weekly (smu)
    needs: [tier, verilator-weekly]
    if: always() && needs.tier.outputs.tier == 'weekly'
    steps:
      - uses: actions/download-artifact@v4
        with:
          pattern: dv-run-smu-verilator-weekly-g_*
      - run: merge_dv_runs.py --group g --output merged parts/*
      - uses: actions/upload-artifact@v4
        with:
          name: dv-run-smu-verilator-weekly
      - run: |
          jq -e '.status == "PASS" and .tests.completed == true' merged/result.json
"""


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        self.testlist = self.root / "all.toml"
        self.testlist.write_text(TESTLIST)

    def part(self, label: str, leaves: dict[str, str], **fields: object) -> Path:
        """A run tree as run_dv.py writes it, one seed per leaf."""
        part = self.root / "parts" / label
        jobs = []
        for test, status in leaves.items():
            leaf = f"{test}@t/seed_1/attempt_0"
            write_json(part / leaf / "result.json", {"status": status})
            jobs.append(
                {
                    "item": f"{test}@t",
                    "status": status,
                    "log": f"{RUN_DIR}/{leaf}/logs/{test}.log",
                    "result_json": f"{RUN_DIR}/{leaf}/result.json",
                }
            )
        build = part / "stages" / "hdl_compile" / "logs" / "hdl_compile.log"
        build.parent.mkdir(parents=True)
        build.write_text(label)
        passing = sum(status == "PASS" for status in leaves.values())
        record = {
            "schema_version": 1,
            "flow": "smu",
            "tool": "verilator",
            "git": {"commit": "abc"},
            "run_dir": RUN_DIR,
            "label": label,
            "status": min(leaves.values(), key=merger.SEVERITY.index),
            "exit_code": 0 if passing == len(leaves) else 1,
            "generated_at": f"2026-01-0{label[-1]}T00:00:00+00:00",
            "tests": {
                "total": len(leaves),
                "passing": passing,
                "leaves_planned": len(leaves),
                "leaves_run": len(leaves),
                "completed": True,
                "pass_rate": passing / len(leaves),
            },
            **fields,
        }
        buckets = [
            {"kind": "k", "signature": "s", "count": 1, "affected": [job], "examples": []}
            for job in jobs
            if job["status"] != "PASS"
        ]
        stages = [{"name": "hdl_compile", "log": f"{RUN_DIR}/stages/hdl_compile/logs/x.log"}]
        write_json(
            part / "result.json",
            {
                **record,
                "items": [job["item"] for job in jobs],
                "stages": stages + [{"name": "sim", **job} for job in jobs],
                "targets": {"t": {"status": "PASS"}},
            },
        )
        write_json(
            part / merger.REGRESSION,
            {**{k: v for k, v in record.items() if k != "label"}, "jobs": jobs}
            | {"failure_buckets": buckets, "duration_sec": 10.0 * len(leaves)},
        )
        return part

    def merge(self, *parts: Path) -> dict:
        return merger.merge(self.testlist, "g", list(parts), self.root / "merged")

    def assert_refused(self, message: str, *parts: Path) -> None:
        with self.assertRaisesRegex(merger.MergeError, message):
            self.merge(*parts)
        self.assertFalse((self.root / "merged").exists())


class MergeTest(Case):
    def test_whole_run(self) -> None:
        result = self.merge(
            self.part("g_1", {"a": "PASS"}), self.part("g_2", {"c": "PASS", "b": "PASS"})
        )
        self.assertEqual((result["status"], result["exit_code"]), ("PASS", 0))
        self.assertEqual(result["label"], "g")
        self.assertEqual(result["items"], ["a@t", "c@t", "b@t"])
        self.assertEqual(
            result["tests"],
            {
                "total": 3,
                "passing": 3,
                "leaves_planned": 3,
                "leaves_run": 3,
                "completed": True,
                "pass_rate": 1.0,
            },
        )
        self.assertEqual(result["generated_at"], "2026-01-02T00:00:00+00:00")
        self.assertNotIn("progress", result)
        written = json.loads((self.root / "merged" / "result.json").read_text())
        self.assertEqual(written, result)

    def test_every_recorded_path_resolves_to_its_own_part(self) -> None:
        self.merge(self.part("g_1", {"a": "PASS"}), self.part("g_2", {"c": "PASS", "b": "PASS"}))
        merged = self.root / "merged"
        result = json.loads((merged / "result.json").read_text())
        logs = [s["log"] for s in result["stages"] if s["name"] == "hdl_compile"]
        self.assertEqual(logs, [f"{RUN_DIR}/stages/g_{i}/hdl_compile/logs/x.log" for i in (1, 2)])
        for i in (1, 2):
            log = merged / "stages" / f"g_{i}" / "hdl_compile" / "logs" / "hdl_compile.log"
            self.assertEqual(log.read_text(), f"g_{i}")
        jobs = json.loads((merged / merger.REGRESSION).read_text())["jobs"]
        self.assertEqual([job["item"] for job in jobs], ["a@t", "c@t", "b@t"])
        for job in jobs:
            self.assertTrue((merged / job["result_json"].removeprefix(RUN_DIR + "/")).is_file())

    def test_red_part_makes_the_run_red(self) -> None:
        result = self.merge(
            self.part("g_1", {"a": "FAIL"}), self.part("g_2", {"c": "TIMEOUT", "b": "PASS"})
        )
        self.assertEqual((result["status"], result["exit_code"]), ("TIMEOUT", 1))
        self.assertEqual(result["tests"]["pass_rate"], 0.3333)
        regression = json.loads((self.root / "merged" / merger.REGRESSION).read_text())
        self.assertEqual([b["count"] for b in regression["failure_buckets"]], [2])
        self.assertEqual(len(regression["failure_buckets"][0]["affected"]), 2)
        self.assertEqual(regression["duration_sec"], 20.0)

    def test_interrupted_part_keeps_the_run_incomplete(self) -> None:
        tests = {
            "total": 1,
            "passing": 1,
            "leaves_planned": 2,
            "leaves_run": 1,
            "completed": False,
            "pass_rate": None,
        }
        progress = {
            "state": "interrupted",
            "sequence": 4,
            "updated_at": "2026",
            "expected_count": 2,
            "completed_count": 1,
            "missing_count": 1,
            "missing": [{"item": "b@t"}],
        }
        result = self.merge(
            self.part("g_1", {"a": "PASS"}),
            self.part(
                "g_2",
                {"c": "PASS", "b": "PASS"},
                status="ERROR",
                exit_code=2,
                tests=tests,
                progress=progress,
                interruption={"kind": "signal"},
            ),
        )
        self.assertEqual((result["status"], result["exit_code"]), ("ERROR", 2))
        self.assertIs(result["tests"]["completed"], False)
        self.assertIsNone(result["tests"]["pass_rate"])
        self.assertEqual(result["tests"]["leaves_planned"], 3)
        self.assertEqual(result["progress"]["expected_count"], 3)
        self.assertEqual(result["progress"]["completed_count"], 2)
        self.assertEqual(result["progress"]["missing"], [{"item": "b@t"}])
        self.assertEqual(result["interruption"], {"kind": "signal"})

    def test_part_without_regression_record_keeps_its_leaves(self) -> None:
        first = self.part("g_1", {"a": "PASS"})
        (first / merger.REGRESSION).unlink()
        result = self.merge(first, self.part("g_2", {"c": "PASS", "b": "PASS"}))
        self.assertFalse((self.root / "merged" / merger.REGRESSION).exists())
        self.assertEqual(sum(s["name"] == "sim" for s in result["stages"]), 3)

    def test_missing_part(self) -> None:
        self.assert_refused("the parts are", self.part("g_1", {"a": "PASS"}))

    def test_part_without_result(self) -> None:
        second = self.part("g_2", {"c": "PASS", "b": "PASS"})
        (second / "result.json").unlink()
        self.assert_refused("no result.json", self.part("g_1", {"a": "PASS"}), second)

    def test_other_commit(self) -> None:
        self.assert_refused(
            "differ in git",
            self.part("g_1", {"a": "PASS"}),
            self.part("g_2", {"c": "PASS", "b": "PASS"}, git={"commit": "def"}),
        )

    def test_other_tool(self) -> None:
        self.assert_refused(
            "differ in tool:",
            self.part("g_1", {"a": "PASS"}),
            self.part("g_2", {"c": "PASS", "b": "PASS"}, tool="other"),
        )

    def test_other_tool_version(self) -> None:
        self.assert_refused(
            "differ in tool_version:",
            self.part("g_1", {"a": "PASS"}),
            self.part("g_2", {"c": "PASS", "b": "PASS"}, tool_version="other"),
        )

    def test_part_that_ran_fewer_tests(self) -> None:
        self.assert_refused(
            "b is in no part", self.part("g_1", {"a": "PASS"}), self.part("g_2", {"c": "PASS"})
        )

    def test_recorded_skip_counts_as_selected(self) -> None:
        result = self.merge(
            self.part("g_1", {"a": "PASS"}),
            self.part("g_2", {"c": "PASS"}, selection={"skipped_wrong_tool": ["b"]}),
        )
        self.assertEqual(result["selection"], {"skipped_wrong_tool": ["b"]})

    def test_skips_of_every_part_are_kept(self) -> None:
        self.testlist.write_text(TESTLIST.replace('["a"', '["a", "d"').replace('"c"]', '"c", "d"]'))
        result = self.merge(
            self.part(
                "g_1",
                {"a": "PASS"},
                selection={"skipped_wrong_tool": ["d"], "skipped_excluded": []},
            ),
            self.part("g_2", {"c": "PASS"}, selection={"skipped_wrong_tool": ["b"]}),
        )
        self.assertEqual(
            result["selection"], {"skipped_wrong_tool": ["d", "b"], "skipped_excluded": []}
        )

    def test_no_skip_no_selection(self) -> None:
        result = self.merge(
            self.part("g_1", {"a": "PASS"}), self.part("g_2", {"c": "PASS", "b": "PASS"})
        )
        self.assertNotIn("selection", result)

    def test_coverage_is_refused(self) -> None:
        self.assert_refused(
            "coverage",
            self.part("g_1", {"a": "PASS"}, coverage={"enabled": True}),
            self.part("g_2", {"c": "PASS", "b": "PASS"}),
        )


class CheckTest(Case):
    def check(self, workflow: str = WORKFLOW) -> str:
        path = self.root / "regress.yml"
        path.write_text(workflow)
        return merger.check(self.testlist, "g", "smu", path)

    def assert_check_fails(self, message: str, workflow: str = WORKFLOW) -> None:
        with self.assertRaisesRegex(merger.MergeError, message):
            self.check(workflow)

    def test_partition(self) -> None:
        self.assertEqual(self.check(), "g: 3 tests in 2 parts, run by nightly")

    def test_testlist_faults(self) -> None:
        for old, new, message in (
            ('["c", "b"]', '["c"]', "b is in no part"),
            ('["c", "b"]', '["c", "b", "a"]', "a is in g_1 and g_2"),
            ('["c", "b"]', '["c", "b", "d"]', "d of g_2 is not in the group"),
        ):
            with self.subTest(message):
                self.testlist.write_text(TESTLIST.replace(old, new))
                self.assert_check_fails(message)

    def test_workflow_faults(self) -> None:
        for old, new in (
            ("items: g_2", "items: g"),
            ("label: g_2", "label: g_1"),
            ("            label: g_2\n", ""),
            ("- dut: smc\n            items: all", "- dut: smu\n            items: g"),
        ):
            with self.subTest(new):
                self.assertIn(old, WORKFLOW)
                self.assert_check_fails("nightly: the smu rows", WORKFLOW.replace(old, new))

    def test_label_that_does_not_reach_the_run(self) -> None:
        real = REGRESS.read_text(encoding="utf-8")
        line = "          label: ${{ matrix.label || '' }}\n"
        start = real.index("\n  verilator-weekly:\n")
        broken = {
            "verilator-nightly": real[:start].replace(line, "") + real[start:],
            "verilator-weekly": real[:start] + real[start:].replace(line, ""),
        }
        path = self.root / "regress.yml"
        for tier, workflow in broken.items():
            with self.subTest(tier):
                self.assertNotEqual(workflow, real)
                path.write_text(workflow)
                with self.assertRaisesRegex(merger.MergeError, f"{tier}: the label of a row"):
                    merger.check(SMU_TESTLIST, "hosted", "smu", path)

    def test_row_outside_the_group(self) -> None:
        def with_row(items: str, label: str) -> str:
            row = f"          - dut: smu\n            items: {items}\n{label}"
            return WORKFLOW.replace("    steps:\n", row + "    steps:\n", 1)

        own = "            label: apart\n"
        for items in ("apart", "x"):
            self.assertIn("in 2 parts", self.check(with_row(items, own)))
        for items, label in (
            ("apart", ""),
            ("apart", "            label: g_3\n"),
            ("g_other", own),
            ("a", own),
            ("'g'", own),
            ("[apart]", own),
            ("apart*", own),
            ("apart", '            label: "g_3"\n'),
            ("apart", "            label: g_2\n"),
            ("apart", own + "          - dut: smu\n            items: x\n" + own),
        ):
            with self.subTest(items=items, label=label):
                self.assert_check_fails("nightly: the smu rows", with_row(items, label))

    def test_merge_job_faults(self) -> None:
        real = REGRESS.read_text(encoding="utf-8")
        merger.check_merge_job(real, "smu", "hosted")
        job = real[real.index("  verilator-weekly-smu:") :]
        gate = job[job.index("      # After the upload") :]
        upload = job[job.index("      - name: Upload the merged") : job.index(gate)]
        artifact = "dv-run-smu-verilator-weekly"
        for fault, broken, message in (
            ("no job", "", "0 jobs are named"),
            ("job name", job.replace("(smu)", "(smu all)"), "0 jobs are named"),
            ("pattern", job.replace("weekly-hosted_*", "weekly-host_*"), "download step"),
            ("other group", job.replace("--group hosted", "--group smoke"), "merge step"),
            ("artifact", job.replace(f"name: {artifact}\n", f"name: {artifact}-all\n"), "upload"),
            ("no gate", job.replace(gate, ""), "gate step"),
            ("weak gate", job.replace(" and .tests.completed == true", ""), "gate step"),
            ("gate first", job.replace(upload + gate, gate + "\n" + upload), "order"),
            ("not always", job.replace("always() && ", ""), "whatever they ended with"),
            ("other tier", job.replace("== 'weekly'", "== 'nightly'"), "whatever they ended with"),
            (
                "soft gate",
                job.replace(
                    "        run: |\n          jq",
                    "        continue-on-error: true\n        run: |\n          jq",
                ),
                "does not fail the job",
            ),
        ):
            with self.subTest(fault):
                self.assertNotEqual(broken, job)
                with self.assertRaisesRegex(merger.MergeError, message):
                    merger.check_merge_job(real.replace(job, broken), "smu", "hosted")

    def test_smu_split(self) -> None:
        tiers = merger.workflow_rows(REGRESS.read_text(encoding="utf-8"), "smu")
        self.assertEqual(list(tiers), ["verilator-nightly", "verilator-weekly"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = merger.main(
                ["--check", "--testlist", str(SMU_TESTLIST), "--group", "hosted"]
                + ["--dut", "smu", "--workflow", str(REGRESS)]
            )
        self.assertEqual(status, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
