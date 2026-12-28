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
- update-integration-filelists.yml, update-container-deps.yml and update-contributors.yml:
  job `update`. These weekly workflows sign in for the role update-pr only;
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
check, because each key, and each value it reads, must load as exactly its own text:

- more than one YAML document;
- an explicit tag on any key or value (for example `!!binary`, `!!str`);
- a mapping key that is not plain or quoted text (an alias `*k`, a sequence or mapping
  key, a block scalar key);
- the merge key `<<`;
- a key with a space at its start or end;
- a key that differs only in letter case from a key this guard reads: `on`, `jobs`,
  `permissions`, `id-token`, `uses`, `steps`, `runs-on`, `schedule`, `workflow_call`;
- a plain key yes, no, true, false, on, off, y, n or null in any letter case (only the
  plain key `on` is accepted), and the key text "true" in any style;
- a plain key that YAML reads as something other than its own text (a number, a date, a
  symbol such as `:permissions`, null);
- a key twice in one mapping, in the YAML or in the JSON from Ruby;
- an anchor or an alias anywhere (`&name`, `*name`): a name can be defined twice;
- a value the guard reads (a trigger of `on`, a value of `permissions`, `uses`) that YAML
  reads as something other than its own text (a boolean, null, a number);
- a symbol value anywhere (for example `:none`): the load fails.

None of the workflow files uses these forms.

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
UPDATE_FILES = (
    "update-integration-filelists.yml",
    "update-container-deps.yml",
    "update-contributors.yml",
)
STEP_JOBS = {
    SWEEP_FILE: "sweep",
    READ_FILE: "read",
    WRITE_FILE: "write",
    **{name: "update" for name in UPDATE_FILES},
}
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
# last of two equal keys, resolve an alias key, apply a merge key and decode a tagged key
# (!!binary) silently. The rule: each key must load as exactly its own text.
#
# How `on` is read: Psych reads YAML 1.1. There the plain words yes, no, true, false, on
# and off (any letter case) are booleans, and some YAML readers also read y and n so.
# GitHub reads the key `on` as the text "on". Psych reads the plain key `on` as true, which
# is the key "true" in the JSON below, and the Python part reads "true" as `on`. So the
# plain key `on` in lower case is the only such word that is accepted. The other words are
# refused as plain keys, and the key text "true" is refused in every style.
# The keys the Python part reads. A letter-case variant of one could be the same key for a
# reader that ignores case.
WATCHED = %w[on jobs permissions id-token uses steps runs-on schedule workflow_call]
WORDS = %w[yes no true false on off y n null]
KEY_STYLES = [
  Psych::Nodes::Scalar::PLAIN,
  Psych::Nodes::Scalar::SINGLE_QUOTED,
  Psych::Nodes::Scalar::DOUBLE_QUOTED,
]
def key_problem(node)
  return "an explicit tag (for example !!binary)" if node.respond_to?(:tag) && node.tag
  if node.is_a?(Psych::Nodes::Mapping)
    seen = {}
    node.children.each_slice(2) do |key, value|
      return "a mapping key that is not plain text" unless key.is_a?(Psych::Nodes::Scalar)
      return "an explicit tag (for example !!binary)" if key.tag
      return "a mapping key that is not plain text" unless KEY_STYLES.include?(key.style)
      text = key.value
      plain = key.style == Psych::Nodes::Scalar::PLAIN
      return "the merge key <<" if text == "<<"
      return "a key with a space at its start or end" if text != text.strip
      if WATCHED.include?(text.downcase) && !WATCHED.include?(text)
        return "a key that differs only in letter case from #{text.downcase}"
      end
      unless plain && text == "on"
        if plain && WORDS.include?(text.downcase)
          return "the key #{text}, which YAML can read as true, false or null"
        end
        return "the key true, which the guard reads as on" if text.downcase == "true"
        loaded = Psych::Visitors::ToRuby.create.accept(key)
        return "a key that YAML does not read as its own text" unless loaded == text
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

# No workflow file uses anchors or aliases. A name can be defined twice, and readers
# differ on which definition an alias takes, so both are refused everywhere.
def anchor_problem(node)
  return "an anchor or alias (&name, *name)" if node.is_a?(Psych::Nodes::Alias)
  return "an anchor or alias (&name, *name)" if node.respond_to?(:anchor) && node.anchor
  (node.children || []).each do |child|
    found = anchor_problem(child)
    return found if found
  end
  nil
end

# The scalar values the Python part compares must load as exactly their own text:
# the triggers of `on`, every value of `permissions` (top level and job), and `uses`.
VALUE_PROBLEM = "a value the guard reads that YAML does not read as its own text"
def own_text?(node)
  return true unless node.is_a?(Psych::Nodes::Scalar)  # other forms: Python fails closed
  Psych::Visitors::ToRuby.create.accept(node) == node.value
end

def permission_problem(node)
  return VALUE_PROBLEM unless own_text?(node)
  return nil unless node.is_a?(Psych::Nodes::Mapping)
  node.children.each_slice(2) { |_, value| return VALUE_PROBLEM unless own_text?(value) }
  nil
end

def value_problem(root)
  return nil unless root.is_a?(Psych::Nodes::Mapping)
  root.children.each_slice(2) do |key, value|
    case key.value
    when "on"
      items = value.is_a?(Psych::Nodes::Sequence) ? value.children : [value]
      items.each { |item| return VALUE_PROBLEM unless own_text?(item) }
    when "permissions"
      found = permission_problem(value)
      return found if found
    when "jobs"
      next unless value.is_a?(Psych::Nodes::Mapping)
      value.children.each_slice(2) do |_, job|
        next unless job.is_a?(Psych::Nodes::Mapping)
        job.children.each_slice(2) do |job_key, job_value|
          if job_key.value == "permissions"
            found = permission_problem(job_value)
            return found if found
          elsif job_key.value == "uses"
            return VALUE_PROBLEM unless own_text?(job_value)
          end
        end
      end
    end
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
    elsif (problem = key_problem(stream) || anchor_problem(stream) ||
                     value_problem(stream.children[0].children[0]))
      out[path] = { "error" => problem }
    else
      # No Symbol: a value such as :none would load as "none". It now fails the load.
      doc = YAML.safe_load(text, permitted_classes: [Date, Time], aliases: false)
      out[path] = { "ok" => doc }
    end
  rescue Exception => e
    out[path] = { "error" => e.class.name }
  end
end
puts JSON.generate(out)
"""


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    """A JSON object, or ValueError when a key is twice in it (two YAML keys, one JSON key)."""
    answer = dict(pairs)
    if len(answer) != len(pairs):
        raise ValueError("a key is twice in one JSON object")
    return answer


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
        answer = json.loads(done.stdout, object_pairs_hook=unique_keys)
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
