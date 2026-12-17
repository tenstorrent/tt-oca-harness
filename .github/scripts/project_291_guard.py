#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Guard of the Project 291 sweep: which jobs may hold id-token: write.

project-291-sweep.yml runs this script before its Vault step. Any scheduled job on main
with id-token: write can ask for the sweep's token, so the sweep runs only when the
workflow files hold id-token: write in these places and nowhere else:

- project-291-sweep.yml: job `sweep`;
- project-291-read.yml: job `read`, the one job of that file. The file has only the
  trigger workflow_call;
- project-291-write.yml: job `write`, the one job of that file. The file has only the
  trigger workflow_call;
- ocah-project-curator.lock.yml: only job `board-read`, which only calls
  ./.github/workflows/project-291-read.yml, and job `call-project-291-write`, which only
  calls ./.github/workflows/project-291-write.yml (`uses:`, no steps). The guard passes
  also when these two jobs are not there yet, or when they hold no id-token: write;
- doc.yml: any job, as before, but doc.yml must have no schedule trigger.

No workflow other than doc.yml may grant id-token: write at the top level of the file.

How a job holds it: its own `permissions` give id-token: write or write-all; or it has
no `permissions` and the top level of the file gives it. A form the guard does not know
(for example an expression) counts as a grant. A job with no `permissions` at any level
gets the default permissions of the repository. This case is not checked, the same as in
the grep guard before this one.

How the files are read: Ruby's YAML library (Psych), which is part of Ruby on the
GitHub-hosted Ubuntu runner, turns each file into JSON. Python has no YAML library on
the runner by default. Nothing is installed. A file that cannot be read counts as a
finding (fail closed). So does a file with a form that could hide a grant from this
check: more than one YAML document; a key twice in one mapping; a mapping key that is not
plain text (for example an alias `*k`); the merge key `<<`; or a key that differs only in
letter case from `on`, `jobs`, `permissions` or `id-token`. None of the workflow files
uses these forms.

Exit codes: 0 pass; 1 a finding (the sweep must not run).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"

SWEEP_FILE = "project-291-sweep.yml"
READ_FILE = "project-291-read.yml"
WRITE_FILE = "project-291-write.yml"
CURATOR_LOCK = "ocah-project-curator.lock.yml"
DOC_FILE = "doc.yml"

# file -> the only jobs that may hold id-token: write
STEP_JOBS = {SWEEP_FILE: "sweep", READ_FILE: "read", WRITE_FILE: "write"}
# job of the curator lock file -> the only workflow it may call
CALLING_JOBS = {
    "board-read": f"./.github/workflows/{READ_FILE}",
    "call-project-291-write": f"./.github/workflows/{WRITE_FILE}",
}
CALLED_ONLY_FILES = (READ_FILE, WRITE_FILE)

# Psych reads YAML 1.1, so a bare `on` key becomes the boolean true ("true" in JSON).
RUBY_TO_JSON = r"""
require "json"
require "yaml"
require "date"
# The first form that could hide a grant from the check, or nil. safe_load would keep the
# last of two equal keys, resolve an alias key and apply a merge key silently.
WATCHED = %w[on jobs permissions id-token]
def key_problem(node)
  if node.is_a?(Psych::Nodes::Mapping)
    seen = {}
    node.children.each_slice(2) do |key, value|
      return "a mapping key that is not plain text" unless key.is_a?(Psych::Nodes::Scalar)
      text = key.value
      return "the merge key <<" if text == "<<"
      if WATCHED.include?(text.downcase) && !WATCHED.include?(text)
        return "a key that differs only in letter case from #{text.downcase}"
      end
      return "a key is twice in one mapping" if seen.key?(text)
      seen[text] = true
      found = key_problem(value)
      return found if found
    end
    return nil
  end
  (node.children || []).each do |child|
    found = key_problem(child)
    return found if found
  end
  nil
end

out = {}
ARGV.each do |path|
  begin
    text = File.read(path)
    stream = Psych.parse_stream(text)
    if stream.children.size != 1
      out[path] = { "error" => "not exactly one YAML document" }
    elsif (problem = key_problem(stream))
      out[path] = { "error" => problem }
    else
      doc = YAML.safe_load(text, permitted_classes: [Date, Time, Symbol], aliases: true)
      out[path] = { "ok" => doc }
    end
  rescue Exception => e
    out[path] = { "error" => e.class.name }
  end
end
puts JSON.generate(out)
"""


def load_workflows(paths: list[Path]) -> dict[str, dict]:
    """file name -> {"ok": document} or {"error": reason}."""
    if not paths:
        return {}
    try:
        done = subprocess.run(
            ["ruby", "-e", RUBY_TO_JSON, *[str(p) for p in paths]],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        return {p.name: {"error": f"ruby cannot run ({type(err).__name__})"} for p in paths}
    if done.returncode != 0:
        return {p.name: {"error": f"ruby exit {done.returncode}"} for p in paths}
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        return {p.name: {"error": "no JSON from ruby"} for p in paths}
    return {
        p.name: answer.get(str(p), {"error": "not read"})
        if isinstance(answer, dict)
        else {"error": "bad answer"}
        for p in paths
    }


def triggers(doc: dict) -> set[str] | None:
    """Event names of the `on` key, or None when the form is not known."""
    keys = [key for key in ("on", "true") if key in doc]
    if len(keys) != 1:
        return None
    value = doc[keys[0]]
    if isinstance(value, str):
        return {value}
    if isinstance(value, list) and all(isinstance(event, str) for event in value):
        return set(value)
    if isinstance(value, dict):
        return set(value)
    return None


def grants_id_token(permissions) -> bool:
    """True when this `permissions` value gives id-token: write, or has a form not known."""
    if isinstance(permissions, str):
        return permissions.strip() != "read-all"
    if isinstance(permissions, dict):
        for key, value in permissions.items():
            if str(key).strip().lower() != "id-token":
                continue
            if not (isinstance(value, str) and value.strip().lower() in ("none", "read")):
                return True
        return False
    return True  # a list, a number, a boolean: not a known form


def holders(doc: dict) -> tuple[bool, list[str], list[str]]:
    """(top level grants it, jobs that hold it, problems of form)."""
    problems: list[str] = []
    top = "permissions" in doc and grants_id_token(doc["permissions"])
    jobs = doc.get("jobs")
    if not isinstance(jobs, dict):
        problems.append("its jobs cannot be read")
        return top, [], problems
    found = []
    for name, job in jobs.items():
        if not isinstance(job, dict):
            problems.append(f"job {name} cannot be read")
            continue
        if "permissions" in job:
            holds = grants_id_token(job["permissions"])
        else:
            holds = top
        if holds:
            found.append(str(name))
    return top, found, problems


def check(docs: dict[str, dict]) -> list[str]:
    """Findings, one line each. Empty: the sweep may run."""
    findings: list[str] = []
    for name in sorted(docs):
        entry = docs[name]
        if "ok" not in entry:
            findings.append(f"{name}: the file cannot be read ({entry.get('error', 'unknown')})")
            continue
        doc = entry["ok"]
        if not isinstance(doc, dict):
            findings.append(f"{name}: the file is not a workflow mapping")
            continue
        events = triggers(doc)
        if name == DOC_FILE:
            if events is None or "schedule" in events:
                findings.append(f"{name}: it must have no schedule trigger")
            continue  # doc.yml holds id-token: write on purpose
        top, found, problems = holders(doc)
        findings.extend(f"{name}: {problem}" for problem in problems)
        if top:
            findings.append(f"{name}: the top level grants id-token: write")
        jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
        if name in CALLED_ONLY_FILES:
            if events != {"workflow_call"}:
                findings.append(f"{name}: workflow_call must be its only trigger")
            if list(jobs) != [STEP_JOBS[name]]:
                findings.append(f"{name}: it must have exactly one job, {STEP_JOBS[name]}")
        for job_name in found:
            job = jobs.get(job_name)
            if name in STEP_JOBS and job_name == STEP_JOBS[name]:
                if "uses" in job:
                    findings.append(f"{name}: job {job_name} must run steps, not call a workflow")
                continue
            if name == CURATOR_LOCK and job_name in CALLING_JOBS:
                if job.get("uses") != CALLING_JOBS[job_name] or "steps" in job or "runs-on" in job:
                    findings.append(
                        f"{name}: job {job_name} may only call {CALLING_JOBS[job_name]} (uses:, no steps)"
                    )
                continue
            findings.append(f"{name}: job {job_name} holds id-token: write")
    return findings


def main() -> int:
    paths = sorted(p for p in WORKFLOWS.iterdir() if p.is_file() and p.suffix in (".yml", ".yaml"))
    findings = check(load_workflows(paths))
    for line in findings:
        print(f"::error::{line}")
    if findings:
        print(
            "::error::an id-token: write grant was found outside the allowed jobs; the sweep does"
            " not run. Fix that file, or ask OSPO (open an OSPO ticket)."
        )
        return 1
    print(f"Guard passed: {len(paths)} workflow files checked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
