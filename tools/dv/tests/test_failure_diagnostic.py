# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Unit tests for the failure reason a failed simulation leaf prints ahead of its log tail.

Each leaf runs through `run_stage` with a patched simulator call that writes the fixture log
and returns the fixture exit code, and is graded by the checked-in `uvm-log` or
`cocotb-default` policy. Expected lines come from the fixtures and the leaf log on disk.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests
"""

import io
import os
import re
import shutil
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import NamedTuple
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runlib import stages  # noqa: E402
from runlib.config import load_simulators  # noqa: E402
from runlib.logparse import validate_parser_registry  # noqa: E402
from runlib.models import Dut, StageResult, StageTimeoutError, TestCatalog, TestEntry  # noqa: E402
from runlib.ui import Console  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOL = "vcs"
TAIL_LINES = 40

UVM_ERROR = (
    "UVM_ERROR /tb/env/sb.sv(214) @ 1500000: uvm_test_top.env.sb [wdt_csr_chk] "
    "wdt_csr mismatch: expected 0x1, observed 0x0"
)
# End-of-run property statistics, enough to push every UVM_ERROR line out of the log tail.
COVER_STATS = [
    f"cover tb_top.u_dut.cp_wdt_{index:02d}: 120 attempts, 4 matches" for index in range(45)
]
COCOTB_MESSAGE = "AssertionError: wdt_csr read 0x0, expected 0x1"
COCOTB_LOG = (
    "     0.00ns INFO     cocotb.regression  running t_a (1/1)\n"
    "  1500.00ns WARNING  cocotb.regression  t_a failed\n"
    "TESTS=1 PASS=0 FAIL=1 SKIP=0\n"
)
COCOTB_XML = (
    '<?xml version="1.0"?><testsuites><testsuite name="s" tests="1">'
    '<testcase classname="t_a" name="t_a" time="0.1">'
    f'<failure message="{COCOTB_MESSAGE}"/></testcase></testsuite></testsuites>\n'
)
STAMP_RE = re.compile(r"^\d{2}:\d{2}:\d{2} ")


def uvm_log(*errors: str) -> str:
    """A UVM run whose errors come early and whose property statistics fill its end."""
    lines = [
        "UVM_INFO @ 0: reporter [RNTST] Running test t_a...",
        *errors,
        "--- UVM Report Summary ---",
        f"UVM_ERROR :    {len(errors)}",
        "UVM_FATAL :    0",
        *COVER_STATS,
    ]
    return "\n".join(lines) + "\n"


def fixture_flow(root: Path, framework: str, raw: dict) -> Dut:
    return Dut(
        name="fixture",
        kind="sim",
        description="failure diagnostic fixture",
        framework=framework,
        visibility="public",
        runnability="runnable",
        license="Apache-2.0",
        root="dut",
        default_tool=TOOL,
        tools=[TOOL],
        path=root / "dut" / "fixture_sim_cfg.toml",
        raw=raw,
        frameworks=[framework],
        default_framework=framework,
    )


def expected_block(ui: str, reason: str, messages: list[str]) -> list[str]:
    if ui == "pretty":
        return ["", f"Failure reason: {reason}", *(f"  {message}" for message in messages)]
    return [f"{'failure':<10} messages={len(messages)} reason={reason}", *messages]


def expected_tail(ui: str, log_path: Path) -> list[str]:
    """The tail of the leaf log on disk, in the form the runner prints it."""
    lines = log_path.read_text(encoding="utf-8").splitlines()[-TAIL_LINES:]
    if ui == "pretty":
        return ["", f"Failure log tail: {log_path}", *(f"  {line}" for line in lines)]
    return [f"{'failure':<10} log_tail={log_path} lines={len(lines)}", *lines]


def block_openers(ui: str, lines: list[str]) -> list[str]:
    opener = "Failure reason: " if ui == "pretty" else f"{'failure':<10} messages="
    return [line for line in lines if line.startswith(opener)]


def contains_run(lines: list[str], run: list[str]) -> bool:
    return any(lines[start : start + len(run)] == run for start in range(len(lines)))


class Leaf(NamedTuple):
    result: StageResult
    # Console lines, with the plain UI's time stamps removed.
    lines: list[str]
    log: Path


class FailureDiagnosticBeforeTail(unittest.TestCase):
    """A failed `sim` leaf names the parser's reason and failure messages before its log tail."""

    @classmethod
    def setUpClass(cls):
        cls.policies = validate_parser_registry(REPO_ROOT)
        cls.simulators = load_simulators(REPO_ROOT)

    def run_leaf(
        self,
        log: str,
        *,
        ui: str = "plain",
        return_code: int = 0,
        framework: str = "uvm",
        results_xml: str | None = None,
        timeout: str | None = None,
        entry: TestEntry | None = None,
        quiet: bool = False,
        verbose: bool = False,
    ) -> Leaf:
        """Run `t_a`, whose simulator writes `log` and `results_xml` and exits `return_code`.

        `timeout` is the message of a `StageTimeoutError` the simulator raises after its log.
        """
        root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)

        def simulate(leaf_dir: Path, log_path: Path) -> int:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(log, encoding="utf-8")
            if results_xml is not None:
                (leaf_dir / "results").mkdir(parents=True, exist_ok=True)
                (leaf_dir / "results" / "results.xml").write_text(results_xml, encoding="utf-8")
            if timeout is not None:
                raise StageTimeoutError(timeout)
            return return_code

        if framework == "uvm":
            # vcs_sim(flow, root, sim_cfg, catalog, item, args, item_dir, log_path, ...)
            kind, resolver, paths = "vcs_sim", "_vcs_resolve_build", slice(6, 8)
            build = {"target_name": "default", "build_dir": root / "model", "fingerprint": "f00d"}
        else:
            # cocotb_sim(flow, root, sim_cfg, catalog, item, args, tool, item_dir, log_path, ...)
            kind, resolver, paths = "cocotb_sim", "_cocotb_build_info", slice(7, 9)
            build = {
                "target_name": "default",
                "sim_build": root / "model",
                "fingerprint": "f00d",
                "filelist": None,
            }
        raw = {"native": {"stages": {"sim": {"kind": kind}}}}
        flow = fixture_flow(root, framework, raw)
        catalog = TestCatalog(
            path=None, groups={}, tests={"t_a": entry or TestEntry(name="t_a", module="t_a")}
        )
        stream = io.StringIO()
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            console = Console(ui, quiet=quiet, verbose=verbose, stream=stream)
        args = Namespace(
            dry_run=False,
            quiet=quiet,
            verbose=verbose,
            timeout=None,
            ui=ui,
            seed=None,
            sim_jobs=1,
            cov=False,
            waves=None,
            rebuild=False,
            run_mode=None,
            _ui_console=console,
        )
        with (
            mock.patch.object(stages, kind, side_effect=lambda *a, **_: simulate(*a[paths])),
            mock.patch.object(stages, resolver, return_value=build),
            mock.patch.object(stages, "_sim_test_args", return_value=[]),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            result = stages.run_stage(
                flow,
                root,
                raw,
                catalog,
                "sim",
                "t_a",
                args,
                TOOL,
                root / "run",
                self.simulators,
                self.policies,
            )
        lines = stream.getvalue().splitlines()
        if ui == "plain":
            lines = [STAMP_RE.sub("", line) for line in lines]
        return Leaf(result, lines, root / str(result.log))

    def assert_graded(
        self,
        result: StageResult,
        *,
        status: str,
        reason: str,
        return_code: int,
        source: str | None,
        bucket: str,
    ) -> None:
        self.assertEqual(result.status, status)
        self.assertEqual(result.reason, reason)
        self.assertEqual(result.return_code, return_code)
        self.assertEqual(result.parser and result.parser["status_source"], source)
        self.assertEqual(
            [(b["kind"], b["signature"]) for b in result.failure_buckets or []],
            [(bucket, reason[:120])],
        )

    def assert_block_before_tail(
        self, leaf: Leaf, ui: str, reason: str, messages: list[str]
    ) -> None:
        block = expected_block(ui, reason, messages)
        self.assertEqual(block_openers(ui, leaf.lines), [block[0 if ui == "plain" else 1]])
        self.assertTrue(
            contains_run(leaf.lines, block + expected_tail(ui, leaf.log)),
            "\n".join(leaf.lines),
        )

    def test_a_uvm_error_above_the_tail_shows_before_it_in_both_uis(self):
        for ui in ("pretty", "plain"):
            with self.subTest(ui=ui):
                leaf = self.run_leaf(uvm_log(UVM_ERROR), ui=ui)
                reason = f"fail pattern matched: {UVM_ERROR}"
                self.assert_graded(
                    leaf.result,
                    status="FAIL",
                    reason=reason,
                    return_code=0,
                    source="log_pattern",
                    bucket="sim_failure",
                )
                self.assertNotIn(UVM_ERROR, expected_tail("plain", leaf.log))
                self.assert_block_before_tail(leaf, ui, reason, [UVM_ERROR])

    def test_a_cocotb_failure_message_absent_from_the_log_shows_before_the_tail(self):
        leaf = self.run_leaf(COCOTB_LOG, ui="pretty", framework="cocotb", results_xml=COCOTB_XML)
        reason = "1 testcase failure/error node(s)"
        self.assert_graded(
            leaf.result,
            status="FAIL",
            reason=reason,
            return_code=0,
            source="structured_result",
            bucket="sim_failure",
        )
        self.assertNotIn(COCOTB_MESSAGE, leaf.log.read_text(encoding="utf-8"))
        self.assert_block_before_tail(leaf, "pretty", reason, [COCOTB_MESSAGE])

    def test_more_than_five_failure_messages_show_the_first_five_in_log_order(self):
        # Log order is neither time nor text order, so a sorted cap shows other messages.
        errors = [
            f"UVM_ERROR @ {index}000: uvm_test_top.env.sb [chk_{index}] mismatch {index}"
            for index in (4, 7, 1, 6, 2, 5, 3)
        ]
        leaf = self.run_leaf(uvm_log(*errors))
        reason = f"fail pattern matched: {errors[0]}"
        self.assert_graded(
            leaf.result,
            status="FAIL",
            reason=reason,
            return_code=0,
            source="log_pattern",
            bucket="sim_failure",
        )
        self.assert_block_before_tail(leaf, "plain", reason, errors[:5])

    def test_a_non_zero_exit_shows_its_uvm_errors_before_the_tail(self):
        errors = [UVM_ERROR, UVM_ERROR.replace("1500000", "1600000")]
        leaf = self.run_leaf(uvm_log(*errors), return_code=3)
        reason = "process exited 3"
        self.assert_graded(
            leaf.result,
            status="FAIL",
            reason=reason,
            return_code=3,
            source="return_code",
            bucket="sim_failure",
        )
        self.assert_block_before_tail(leaf, "plain", reason, errors)

    def test_no_parsed_diagnostic_a_timeout_or_an_expected_failure_print_only_the_tail(self):
        timeout = "`simv` exceeded timeout of 5s"
        mismatch = f"expected to fail (a filed defect) but failed for another reason: {UVM_ERROR}"
        scenarios = {
            "crash": (
                dict(log="simv: segmentation fault\n" + "\n".join(COVER_STATS), return_code=139),
                dict(
                    status="FAIL",
                    reason="process exited 139",
                    return_code=139,
                    source="return_code",
                    bucket="sim_failure",
                ),
            ),
            "timeout": (
                dict(log=uvm_log(UVM_ERROR), timeout=timeout),
                dict(
                    status="TIMEOUT",
                    reason=timeout,
                    return_code=124,
                    source=None,
                    bucket="timeout",
                ),
            ),
            "expect_fail": (
                dict(
                    log=uvm_log(UVM_ERROR),
                    entry=TestEntry(
                        name="t_a",
                        module="t_a",
                        expect_fail="a filed defect",
                        expect_fail_match="^UVM_FATAL",
                    ),
                ),
                dict(
                    status="FAIL",
                    reason=mismatch,
                    return_code=0,
                    source="log_pattern",
                    bucket="expected_fail_mismatch",
                ),
            ),
        }
        for name, (run, graded) in scenarios.items():
            for ui in ("pretty", "plain"):
                with self.subTest(scenario=name, ui=ui):
                    leaf = self.run_leaf(ui=ui, **run)
                    self.assert_graded(leaf.result, **graded)
                    self.assertEqual(block_openers(ui, leaf.lines), [])
                    self.assertTrue(
                        contains_run(leaf.lines, expected_tail(ui, leaf.log)),
                        "\n".join(leaf.lines),
                    )

    def test_quiet_and_verbose_print_neither_the_reason_nor_the_tail(self):
        reason = f"fail pattern matched: {UVM_ERROR}"
        log_lines = set(uvm_log(UVM_ERROR).splitlines()) - {""}
        stage_done = {
            "pretty": re.compile(r"^  sim:t_a +FAIL +\d+\.\ds$"),
            "plain": re.compile(r"^stage +done name=sim item=t_a status=FAIL "),
        }
        for ui in ("pretty", "plain"):
            for flag in (None, "quiet", "verbose"):
                with self.subTest(ui=ui, flag=flag):
                    flags = {flag: True} if flag else {}
                    leaf = self.run_leaf(uvm_log(UVM_ERROR), ui=ui, **flags)
                    self.assert_graded(
                        leaf.result,
                        status="FAIL",
                        reason=reason,
                        return_code=0,
                        source="log_pattern",
                        bucket="sim_failure",
                    )
                    if flag is None:
                        # The same leaf without either flag prints its tail to this capture.
                        self.assertTrue(contains_run(leaf.lines, expected_tail(ui, leaf.log)))
                        continue
                    if flag == "quiet":
                        self.assertEqual(leaf.lines, [])
                    else:
                        self.assertTrue(any(stage_done[ui].match(line) for line in leaf.lines))
                    self.assertEqual(block_openers(ui, leaf.lines), [])
                    tail_header = expected_tail(ui, leaf.log)[0 if ui == "plain" else 1]
                    self.assertNotIn(tail_header, leaf.lines)
                    self.assertEqual([line for line in leaf.lines if line.strip() in log_lines], [])


if __name__ == "__main__":
    unittest.main()
