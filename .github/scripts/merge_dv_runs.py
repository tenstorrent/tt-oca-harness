#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""
Merge the run trees of a test group that regress.yml splits over several jobs.

A hosted job ends at six hours, so a long group runs as parts, one job and one
labelled artifact each. The dashboard reads one run tree per DUT; this script
builds that tree from the parts:

    merge_dv_runs.py --testlist T --group G --output OUT PART_DIR...

Each PART_DIR is one extracted artifact. The parts must be runs of one commit
and one tool in the same run_dir, and their tests must be the tests of G, each
in exactly one part. Anything else is an error and writes no result.json. A part
that failed or was interrupted is merged as it is: the merged status is the worst
one, and a leaf that did not run keeps the merged run incomplete.

The merged tree is laid out as run_dv.py writes it. Leaf directories sit at the
top; the files every part has (stages/, results/, result.json) move to
stages/<part label>/, and the paths in the merged records follow them.

    merge_dv_runs.py --check --testlist T --group G --dut D --workflow W

checks, without a run, that the parts partition G, that every tier of the
workflow W runs each part of G once for the DUT D, and that the weekly tier has
the job that merges them under the names the dashboard looks for. A part of G is
a testlist group named G_<number>.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

# Most severe first, as run_dv.py aggregates stage statuses.
SEVERITY = ("ERROR", "TIMEOUT", "FAIL", "UNKNOWN", "PASS")
# What must be equal in every part for the parts to be one run.
IDENTITY = (
    "schema_version",
    "flow",
    "kind",
    "framework",
    "tool",
    "tool_version",
    "executor",
    "git",
    "run_dir",
)
SHARED = ("stages", "results", "result.json")
REGRESSION = Path("stages") / "regress" / "regression.json"


class MergeError(Exception):
    """The parts do not make up one run of the group."""


def load_groups(testlist: Path) -> dict[str, list[str]]:
    with testlist.open("rb") as handle:
        return {group["name"]: group["tests"] for group in tomllib.load(handle)["groups"]}


def group_parts(groups: dict[str, list[str]], group: str) -> list[str]:
    return [name for name in groups if re.fullmatch(re.escape(group) + r"_\d+", name)]


def check_partition(expected: list[str], parts: dict[str, list[str]]) -> None:
    """Every expected test is in exactly one part, and no part has another test."""
    owner: dict[str, str] = {}
    problems = []
    for name, tests in parts.items():
        for test in tests:
            if test in owner:
                problems.append(f"{test} is in {owner[test]} and {name}")
            owner[test] = name
    problems += [f"{test} is in no part" for test in expected if test not in owner]
    problems += [
        f"{test} of {owner[test]} is not in the group" for test in set(owner) - {*expected}
    ]
    if problems:
        raise MergeError("; ".join(sorted(problems)))


def workflow_rows(workflow: str, dut: str) -> dict[str, list[tuple[str, str]]]:
    """(items, label) of the DUT's matrix rows, for each job that has a matrix."""
    rows: dict[str, list[tuple[str, str]]] = {}
    for job in re.split(r"(?m)^  (?=[a-z][\w-]*:$)", workflow)[1:]:
        entries = re.split(r"(?m)^          - (?=dut:)", job)[1:]
        for entry in entries:
            # A row ends at the first line that is indented less than its keys.
            row = re.split(r"(?m)^(?! {12})", entry[entry.index("\n") + 1 :])[0]
            row = entry[: entry.index("\n") + 1] + row
            found = re.findall(r"(?m)^ *([\w-]+): *([^#\n]*?) *$", row)
            fields = {key: value.strip("\"'") for key, value in found}
            if fields["dut"] == dut:
                rows.setdefault(job.split(":")[0], []).append(
                    (fields["items"], fields.get("label", ""))
                )
    return rows


def workflow_jobs(workflow: str) -> dict[str, str]:
    """The text of each job by its key, without comment lines."""
    text = re.sub(r"(?m)^ *#.*\n", "", workflow)
    blocks = re.split(r"(?m)^  (?=[a-z][\w-]*:$)", text)[1:]
    return {block.split(":")[0]: block for block in blocks}


def check_merge_job(workflow: str, dut: str, group: str) -> None:
    """The weekly tier publishes the merged parts under the names dashboard.yml reads.

    Without this job, or under another job name, the dashboard expects no result of
    the DUT and publishes the week without it and without an error.
    """
    name = f"verilator-weekly ({dut})"
    artifact = f"dv-run-{dut}-verilator-weekly"
    jobs = [job for job in workflow_jobs(workflow).values() if f"    name: {name}\n" in job]
    if len(jobs) != 1:
        raise MergeError(f"{len(jobs)} jobs are named {name}, not one")
    steps = re.split(r"(?m)^      - ", jobs[0])
    # In step order: what each step has to hold.
    needed = (
        ("download", "actions/download-artifact@", f"pattern: {artifact}-{group}_*\n"),
        ("merge", "merge_dv_runs.py", f"--group {group} "),
        ("upload", "actions/upload-artifact@", f"name: {artifact}\n"),
        ("gate", "jq -e", '.status == "PASS" and .tests.completed == true'),
    )
    order = []
    for step, marker, text in needed:
        found = [i for i, body in enumerate(steps) if marker in body and text in body]
        if len(found) != 1:
            raise MergeError(f"{name}: no single {step} step with `{text.strip()}`")
        order += found
    if order != sorted(order):
        raise MergeError(f"{name}: the steps are not in the order download, merge, upload, gate")
    if (
        "needs: [tier, verilator-weekly]\n" not in jobs[0]
        or "    if: always() && needs.tier.outputs.tier == 'weekly'\n" not in jobs[0]
    ):
        raise MergeError(f"{name}: does not run after the weekly rows whatever they ended with")
    if "continue-on-error" in jobs[0]:
        raise MergeError(f"{name}: a failed step does not fail the job")


def check(testlist: Path, group: str, dut: str, workflow: Path) -> str:
    groups = load_groups(testlist)
    with testlist.open("rb") as handle:
        tests = {test["name"] for test in tomllib.load(handle).get("tests", [])}
    names = group_parts(groups, group)
    if not names:
        raise MergeError(f"{testlist}: no part of {group}")
    check_partition(groups[group], {name: groups[name] for name in names})
    text = workflow.read_text(encoding="utf-8")
    tiers = workflow_rows(text, dut)
    if not tiers:
        raise MergeError(f"{workflow}: no row runs {dut}")
    jobs = workflow_jobs(text)
    for tier, rows in tiers.items():
        # Without it every row uploads its artifact under the same name.
        if "          label: ${{ matrix.label || '' }}\n" not in jobs[tier]:
            raise MergeError(f"{tier}: the label of a row does not reach the run step")
        unknown = [items for items, _ in rows if items not in groups and items not in tests]
        labels = [label for _, label in rows]
        if unknown or len({*labels}) != len(labels):
            raise MergeError(
                f"{tier}: the {dut} rows are {rows}, with an unknown group or test "
                "or with one label twice"
            )
        # Another row may run tests outside the group. Its label keeps its artifact
        # apart from the merged one and from the parts the merge job downloads.
        parts = [
            (items, label)
            for items, label in rows
            if not label
            or label.startswith(f"{group}_")
            or {*groups.get(items, [items])} & {*groups[group]}
        ]
        if sorted(parts) != sorted((name, name) for name in names):
            raise MergeError(f"{tier}: the {dut} rows are {parts}, not {names} labelled alike")
    check_merge_job(text, dut, group)
    return f"{group}: {len(groups[group])} tests in {len(names)} parts, run by {', '.join(tiers)}"


def move_shared_paths(value: Any, run_dir: str, label: str) -> Any:
    """Point every path under a shared directory of the run at the part's own copy."""
    if isinstance(value, dict):
        return {key: move_shared_paths(item, run_dir, label) for key, item in value.items()}
    if isinstance(value, list):
        return [move_shared_paths(item, run_dir, label) for item in value]
    if isinstance(value, str):
        return re.sub(
            re.escape(run_dir) + r"/(stages|results)/",
            lambda match: (
                f"{run_dir}/stages/{label}/" + ("results/" if match.group(1) == "results" else "")
            ),
            value,
        )
    return value


def test_names(record: dict[str, Any]) -> list[str]:
    """The tests a run selected, with those it skipped for a recorded reason."""
    names = [str(item).split("@")[0] for item in record.get("items") or []]
    for skipped in (record.get("selection") or {}).values():
        names += [
            str(entry.get("item") if isinstance(entry, dict) else entry).split("@")[0]
            for entry in skipped
        ]
    return list(dict.fromkeys(names))


def merge_tests(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for summary in summaries:
        for key, value in summary.items():
            if type(value) is int:
                merged[key] = merged.get(key, 0) + value
    merged["completed"] = all(summary.get("completed") is True for summary in summaries)
    total = merged.get("total", 0)
    # An incomplete run has no pass rate, as in run_dv.py.
    merged["pass_rate"] = (
        round(merged["passing"] / total, 4) if merged["completed"] and total else None
    )
    return merged


def merge_progress(records: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The merged checkpoint of the parts that did not finish, None when all did."""
    if not any("progress" in record for record in records):
        return None
    merged: dict[str, Any] = {"state": "interrupted", "sequence": 0, "updated_at": ""}
    for record in records:
        tests = record["tests"]
        progress = record.get("progress") or {
            "expected_count": tests["leaves_planned"],
            "completed_count": tests["leaves_run"],
        }
        for key in ("expected", "completed", "active", "missing", "interrupted"):
            count = f"{key}_count"
            merged[count] = merged.get(count, 0) + int(progress.get(count) or 0)
        for key in ("active", "missing", "interrupted"):
            merged[key] = merged.get(key, []) + (progress.get(key) or [])
        for key in ("sequence", "updated_at"):
            merged[key] = max(merged[key], progress.get(key) or merged[key])
    return merged


def merge_buckets(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        for bucket in record.get("failure_buckets") or []:
            key = (str(bucket.get("kind")), str(bucket.get("signature")))
            if key not in grouped:
                grouped[key] = dict(bucket)
                continue
            entry = grouped[key]
            entry["count"] += bucket["count"]
            entry["affected"] = (entry.get("affected") or []) + (bucket.get("affected") or [])
            entry["examples"] = ((entry.get("examples") or []) + (bucket.get("examples") or []))[:5]
    return sorted(
        grouped.values(), key=lambda b: (-b["count"], str(b.get("kind")), str(b.get("signature")))
    )


def merge_common(records: list[dict[str, Any]]) -> dict[str, Any]:
    """The fields the run record and the regression record share."""
    merged = dict(records[0])
    worst = min(records, key=lambda record: SEVERITY.index(record["status"]))
    merged["status"] = worst["status"]
    merged["exit_code"] = worst["exit_code"]
    merged["generated_at"] = max(record["generated_at"] for record in records)
    merged["tests"] = merge_tests([record["tests"] for record in records])
    for key in ("progress", "interruption"):
        merged.pop(key, None)
    progress = merge_progress(records)
    if progress:
        merged["progress"] = progress
    interruption = next((r["interruption"] for r in records if r.get("interruption")), None)
    if interruption:
        merged["interruption"] = interruption
    cli = {**(merged.get("overrides") or {}).get("cli", {})}
    cli["items"] = [record["label"] for record in records]
    merged["overrides"] = {**(merged.get("overrides") or {}), "cli": cli}
    return merged


def merge_results(group: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    merged = merge_common(records)
    merged["label"] = group
    merged["items"] = [item for record in records for item in record.get("items") or []]
    merged["stages"] = [stage for record in records for stage in record.get("stages") or []]
    targets: dict[str, Any] = {}
    for record in records:
        for name, target in (record.get("targets") or {}).items():
            kept = targets.setdefault(name, target)
            if SEVERITY.index(target["status"]) < SEVERITY.index(kept["status"]):
                targets[name] = target
    merged["targets"] = targets
    # The tests each part skipped, by reason; absent when no part skipped any.
    skipped: dict[str, list[Any]] = {}
    for record in records:
        for reason, entries in (record.get("selection") or {}).items():
            skipped[reason] = skipped.get(reason, []) + entries
    if skipped:
        merged["selection"] = skipped
    merged["parts"] = [
        {key: record.get(key) for key in ("label", "status", "tests")} for record in records
    ]
    return merged


def merge_regressions(records: list[dict[str, Any]]) -> dict[str, Any]:
    merged = merge_common(records)
    merged.pop("label")
    # The parts run side by side.
    merged["duration_sec"] = max(record.get("duration_sec") or 0 for record in records)
    for key in ("jobs", "failed_tests", "flaky_tests", "rerun_commands"):
        merged[key] = [entry for record in records for entry in record.get(key) or []]
    merged["failure_buckets"] = merge_buckets(records)
    expanded = [
        item for r in records for item in (r.get("selection") or {}).get("expanded_items") or []
    ]
    merged["selection"] = {
        **(merged.get("selection") or {}),
        "requested_items": [record["label"] for record in records],
        "expanded_items": expanded,
        "expanded_count": len(expanded),
    }
    run_dir = merged["run_dir"]
    merged["artifacts"] = {
        "regression_json": f"{run_dir}/{REGRESSION.as_posix()}",
        "result_json": f"{run_dir}/result.json",
    }
    return merged


def read_part(part: Path) -> dict[str, Any]:
    path = part / "result.json"
    if not path.is_file():
        raise MergeError(f"{part} has no result.json")
    return json.loads(path.read_text(encoding="utf-8"))


def merge(testlist: Path, group: str, parts: list[Path], output: Path) -> dict[str, Any]:
    groups = load_groups(testlist)
    records = [read_part(part) for part in parts]
    labels = [record["label"] for record in records]
    if sorted(labels) != sorted(group_parts(groups, group)):
        raise MergeError(f"the parts are {labels}, not {group_parts(groups, group)}")
    for key in IDENTITY:
        values = [record.get(key) for record in records]
        if any(value != values[0] for value in values):
            raise MergeError(f"the parts differ in {key}: {values}")
    if any((record.get("coverage") or {}).get("enabled") for record in records):
        raise MergeError("a part collected coverage; coverage databases are not merged here")
    check_partition(groups[group], dict(zip(labels, map(test_names, records), strict=True)))
    if output.exists():
        raise MergeError(f"{output} exists")

    run_dir = records[0]["run_dir"]
    regressions = []
    for part, record, label in zip(parts, records, labels, strict=True):
        own = output / "stages" / label
        own.mkdir(parents=True)
        for entry in sorted(part.iterdir()):
            if entry.name == "stages":
                shutil.copytree(entry, own, dirs_exist_ok=True)
            elif entry.is_dir():
                shutil.copytree(entry, (own if entry.name in SHARED else output) / entry.name)
            else:
                shutil.copy2(entry, own / entry.name)
        if (part / REGRESSION).is_file():
            regression = json.loads((part / REGRESSION).read_text(encoding="utf-8"))
            regressions.append({**move_shared_paths(regression, run_dir, label), "label": label})
    moved = [move_shared_paths(r, run_dir, label) for r, label in zip(records, labels, strict=True)]
    # The collector takes the leaves from regression.json when there is one, so a record
    # that lacks a part would hide that part's leaves; result.json always has them all.
    if len(regressions) == len(parts):
        path = output / REGRESSION
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(merge_regressions(regressions), indent=2) + "\n")
    result = merge_results(group, moved)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").strip().splitlines()[0])
    parser.add_argument("--testlist", type=Path, required=True)
    parser.add_argument("--group", required=True)
    parser.add_argument("--check", action="store_true", help="check the split, merge nothing")
    parser.add_argument("--dut", help="with --check: the DUT whose rows run the parts")
    parser.add_argument("--workflow", type=Path, help="with --check: the workflow file")
    parser.add_argument("--output", type=Path, help="directory of the merged run tree")
    parser.add_argument("parts", type=Path, nargs="*", help="run tree of each part")
    args = parser.parse_args(argv)
    if args.check and not (args.dut and args.workflow):
        parser.error("--check needs --dut and --workflow")
    if not args.check and not (args.output and args.parts):
        parser.error("a merge needs --output and the run trees")
    try:
        if args.check:
            print(check(args.testlist, args.group, args.dut, args.workflow))
        else:
            result = merge(args.testlist, args.group, args.parts, args.output)
            tests = result["tests"]
            print(
                f"{args.group}: {result['status']}, {tests['passing']} of "
                f"{tests['leaves_planned']} leaves passed, {tests['leaves_run']} ran"
            )
    except (MergeError, KeyError, ValueError, OSError) as exc:
        print(f"::error::{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
