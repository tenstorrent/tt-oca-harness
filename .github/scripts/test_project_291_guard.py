# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""
Unit tests for project_291_guard.py. No network.

The tests that read real YAML need `ruby` (on the GitHub-hosted Ubuntu runner it is
there); without it they are skipped.

Run from this folder: python3 -m unittest test_project_291_guard
"""

import copy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import project_291_guard as guard

HAS_RUBY = shutil.which("ruby") is not None
READ_USES = "./.github/workflows/project-291-read.yml"
WRITE_USES = "./.github/workflows/project-291-write.yml"
ID = {"contents": "read", "id-token": "write"}


def step_job(permissions=None, **extra):
    job = {"runs-on": "ubuntu-latest", "steps": [{"run": "true"}]}
    if permissions is not None:
        job["permissions"] = permissions
    job.update(extra)
    return job


def sweep_doc():
    return {
        "true": {"schedule": [{"cron": "4 * * * *"}]},
        "permissions": {},
        "jobs": {"sweep": step_job(ID)},
    }


def called_doc(job_name):
    return {
        "on": {"workflow_call": {}},
        "permissions": {},
        "jobs": {job_name: step_job(ID, environment=f"board-{job_name}")},
    }


def curator_doc(with_calls=False):
    jobs = {
        "activation": step_job({"contents": "read"}),
        "agent": step_job({"contents": "read", "issues": "read"}),
        "detection": step_job({}),
        "safe_outputs": step_job({"issues": "write", "pull-requests": "write"}),
        "conclusion": step_job({"issues": "write"}),
    }
    if with_calls:
        jobs["board-read"] = {"uses": READ_USES, "permissions": dict(ID)}
        # As gh-aw makes it: the union of the caller's and the worker's permissions.
        jobs["call-project-291-write"] = {
            "needs": ["safe_outputs"],
            "if": "needs.safe_outputs.outputs.call_workflow_name == 'project-291-write'",
            "uses": WRITE_USES,
            "with": {
                "changes": "${{ fromJSON(needs.safe_outputs.outputs.call_workflow_payload).changes }}"
            },
            "secrets": "inherit",
            "permissions": {
                "actions": "read",
                "contents": "read",
                "copilot-requests": "write",
                "id-token": "write",
                "issues": "read",
                "pull-requests": "read",
            },
        }
    return {
        "name": "OCAH Project Curator",
        "true": {"schedule": [], "workflow_dispatch": {}},
        "permissions": {},
        "jobs": jobs,
    }


def doc_yml(schedule=False):
    events = {"push": {}, "workflow_run": {}}
    if schedule:
        events["schedule"] = [{"cron": "0 0 * * *"}]
    return {
        "true": events,
        "permissions": {"contents": "write"},
        "jobs": {"deploy": step_job({"pages": "write", "id-token": "write"})},
    }


def world(with_calls=False):
    docs = {
        "project-291-sweep.yml": sweep_doc(),
        "project-291-read.yml": called_doc("read"),
        "project-291-write.yml": called_doc("write"),
        "ocah-project-curator.lock.yml": curator_doc(with_calls),
        "doc.yml": doc_yml(),
        "lint.yml": {"on": ["push"], "jobs": {"lint": step_job({"contents": "read"})}},
    }
    return {name: {"ok": doc} for name, doc in docs.items()}


def doc_of(docs, name):
    return docs[name]["ok"]


class AllowedPlaces(unittest.TestCase):
    def test_before_the_team_change_passes(self):
        self.assertEqual(guard.check(world(with_calls=False)), [])

    def test_after_the_team_change_passes(self):
        self.assertEqual(guard.check(world(with_calls=True)), [])

    def test_calling_jobs_without_id_token_pass(self):
        docs = world(with_calls=True)
        for name in guard.CALLING_JOBS:
            doc_of(docs, "ocah-project-curator.lock.yml")["jobs"][name]["permissions"] = {
                "contents": "read"
            }
        self.assertEqual(guard.check(docs), [])

    def test_doc_yml_may_hold_it_without_schedule(self):
        self.assertEqual(guard.check(world()), [])

    def test_id_token_none_and_read_all_are_not_grants(self):
        docs = world()
        doc_of(docs, "lint.yml")["jobs"]["a"] = step_job({"id-token": "none"})
        doc_of(docs, "lint.yml")["jobs"]["b"] = step_job("read-all")
        self.assertEqual(guard.check(docs), [])


class Findings(unittest.TestCase):
    def assert_finding(self, docs, *parts):
        findings = guard.check(docs)
        self.assertTrue(
            any(all(part in line for part in parts) for line in findings),
            f"no finding with {parts}: {findings}",
        )

    def test_agent_job_with_id_token(self):
        docs = world(with_calls=True)
        doc_of(docs, "ocah-project-curator.lock.yml")["jobs"]["agent"]["permissions"][
            "id-token"
        ] = "write"
        self.assert_finding(docs, "ocah-project-curator.lock.yml", "job agent")

    def test_calling_job_with_steps(self):
        docs = world(with_calls=True)
        doc_of(docs, "ocah-project-curator.lock.yml")["jobs"]["board-read"]["steps"] = [
            {"run": "x"}
        ]
        self.assert_finding(docs, "job board-read", "may only call")

    def test_calling_job_with_runs_on(self):
        docs = world(with_calls=True)
        doc_of(docs, "ocah-project-curator.lock.yml")["jobs"]["board-read"]["runs-on"] = (
            "ubuntu-latest"
        )
        self.assert_finding(docs, "job board-read", "may only call")

    def test_calling_job_that_calls_another_file(self):
        docs = world(with_calls=True)
        jobs = doc_of(docs, "ocah-project-curator.lock.yml")["jobs"]
        jobs["board-read"]["uses"] = WRITE_USES
        self.assert_finding(docs, "job board-read", "may only call")
        jobs["board-read"]["uses"] = "./.github/workflows/other.yml"
        self.assert_finding(docs, "job board-read", "may only call")
        jobs["board-read"]["uses"] = "someone/else/.github/workflows/project-291-read.yml@main"
        self.assert_finding(docs, "job board-read", "may only call")

    def test_calling_job_with_another_name(self):
        docs = world(with_calls=True)
        jobs = doc_of(docs, "ocah-project-curator.lock.yml")["jobs"]
        jobs["board_read"] = jobs.pop("board-read")
        self.assert_finding(docs, "job board_read holds id-token: write")

    def test_calling_jobs_only_in_the_curator_lock_file(self):
        docs = world(with_calls=True)
        other = copy.deepcopy(doc_of(docs, "ocah-project-curator.lock.yml"))
        docs["discussion-task-miner.lock.yml"] = {"ok": other}
        self.assert_finding(docs, "discussion-task-miner.lock.yml", "job board-read")

    def test_top_level_grant(self):
        docs = world()
        doc_of(docs, "ocah-project-curator.lock.yml")["permissions"] = {"id-token": "write"}
        self.assert_finding(docs, "ocah-project-curator.lock.yml", "top level")

    def test_top_level_grant_reaches_jobs_without_permissions(self):
        docs = world()
        doc_of(docs, "lint.yml")["permissions"] = "write-all"
        self.assert_finding(docs, "lint.yml", "top level")
        self.assertFalse(any("job lint" in f for f in guard.check(docs)))  # own permissions
        del doc_of(docs, "lint.yml")["jobs"]["lint"]["permissions"]
        self.assert_finding(docs, "lint.yml: job lint holds")

    def test_write_all_and_unknown_forms(self):
        for value in (
            "write-all",
            "${{ inputs.perms }}",
            ["id-token"],
            True,
            {"id-token": "${{ x }}"},
        ):
            docs = world()
            doc_of(docs, "lint.yml")["jobs"]["lint"]["permissions"] = value
            self.assert_finding(docs, "lint.yml: job lint holds")

    def test_key_case_and_spaces(self):
        docs = world()
        doc_of(docs, "lint.yml")["jobs"]["lint"]["permissions"] = {" ID-Token ": "write"}
        self.assert_finding(docs, "lint.yml: job lint holds")

    def test_sweep_file_second_job(self):
        docs = world()
        doc_of(docs, "project-291-sweep.yml")["jobs"]["extra"] = step_job(ID)
        self.assert_finding(docs, "project-291-sweep.yml: job extra holds")

    def test_sweep_job_must_run_steps(self):
        docs = world()
        doc_of(docs, "project-291-sweep.yml")["jobs"]["sweep"] = {
            "uses": "./x.yml",
            "permissions": ID,
        }
        self.assert_finding(docs, "project-291-sweep.yml: job sweep must run steps")

    def test_update_workflows_may_hold_it_in_job_update_only(self):
        for name in guard.UPDATE_FILES:
            docs = world()
            docs[name] = {"ok": {"on": {"schedule": []}, "jobs": {"update": step_job(ID)}}}
            self.assertEqual(guard.check(docs), [])
            doc_of(docs, name)["jobs"]["extra"] = step_job(ID)
            self.assert_finding(docs, f"{name}: job extra holds")
            docs = world()
            docs[name] = {"ok": {"on": {"schedule": []}, "jobs": {"update": step_job(ID)}}}
            doc_of(docs, name)["jobs"]["update"] = {"uses": "./x.yml", "permissions": ID}
            self.assert_finding(docs, f"{name}: job update must run steps")

    def test_called_file_with_another_trigger(self):
        for name in ("project-291-read.yml", "project-291-write.yml"):
            docs = world()
            doc_of(docs, name)["on"]["schedule"] = [{"cron": "0 * * * *"}]
            self.assert_finding(docs, name, "only trigger")
            docs = world()
            doc_of(docs, name)["on"] = "workflow_dispatch"
            self.assert_finding(docs, name, "only trigger")

    def test_called_file_with_a_second_job(self):
        docs = world()
        doc_of(docs, "project-291-read.yml")["jobs"]["more"] = step_job()
        self.assert_finding(docs, "project-291-read.yml", "exactly one job")

    def test_called_file_job_renamed(self):
        docs = world()
        jobs = doc_of(docs, "project-291-write.yml")["jobs"]
        jobs["other"] = jobs.pop("write")
        self.assert_finding(docs, "project-291-write.yml", "exactly one job")
        self.assert_finding(docs, "project-291-write.yml: job other holds")

    def test_called_file_job_must_run_steps(self):
        docs = world()
        doc_of(docs, "project-291-read.yml")["jobs"]["read"] = {
            "uses": "./.github/workflows/x.yml",
            "permissions": ID,
        }
        self.assert_finding(docs, "project-291-read.yml: job read must run steps")

    def test_doc_yml_schedule(self):
        docs = world()
        docs["doc.yml"] = {"ok": doc_yml(schedule=True)}
        self.assert_finding(docs, "doc.yml", "schedule")

    def test_on_key_twice_is_not_a_known_form(self):
        docs = world()
        doc_of(docs, "doc.yml")["on"] = {"schedule": []}  # both "true" and "on"
        self.assert_finding(docs, "doc.yml", "schedule")
        docs = world()
        doc_of(docs, "project-291-read.yml")["true"] = {"schedule": []}
        self.assert_finding(docs, "project-291-read.yml", "only trigger")

    def test_unreadable_file_and_jobs(self):
        docs = world()
        docs["bad.yml"] = {"error": "Psych::SyntaxError"}
        self.assert_finding(docs, "bad.yml", "cannot be read")
        docs = world()
        docs["list.yml"] = {"ok": ["a"]}
        self.assert_finding(docs, "list.yml", "not a workflow mapping")
        docs = world()
        doc_of(docs, "lint.yml")["jobs"] = ["x"]
        self.assert_finding(docs, "lint.yml", "jobs cannot be read")
        docs = world()
        doc_of(docs, "lint.yml")["jobs"]["odd"] = "text"
        self.assert_finding(docs, "lint.yml", "job odd cannot be read")


class Loader(unittest.TestCase):
    def test_ruby_missing_fails_closed(self):
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError()):
            docs = guard.load_workflows([Path("/x/a.yml")])
        self.assertIn("error", docs["a.yml"])
        self.assertTrue(guard.check(docs))

    def test_ruby_bad_exit_fails_closed(self):
        done = subprocess.CompletedProcess([], 1, stdout="", stderr="")
        with mock.patch.object(subprocess, "run", return_value=done):
            docs = guard.load_workflows([Path("/x/a.yml")])
        self.assertTrue(guard.check(docs))

    def test_no_files(self):
        self.assertEqual(guard.load_workflows([]), {})

    def test_a_key_twice_in_the_json_from_ruby_fails_closed(self):
        # Two YAML keys that load as one JSON key: the last would win without the check.
        text = (
            '{"/x/a.yml": {"ok": {"on": "push", "jobs": {"a": {"runs-on": "x",'
            ' "permissions": {"id-token": "write"}, "permissions": {}}}}}}'
        )
        done = subprocess.CompletedProcess([], 0, stdout=text, stderr="")
        with mock.patch.object(subprocess, "run", return_value=done):
            docs = guard.load_workflows([Path("/x/a.yml")])
        self.assertEqual(docs, {"a.yml": {"error": "no JSON from ruby"}})
        self.assertTrue(guard.check(docs))


@unittest.skipUnless(HAS_RUBY, "ruby is not installed")
class RealYaml(unittest.TestCase):
    """The same YAML reader as on the runner (Ruby's Psych)."""

    def check_texts(self, texts):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for name, text in texts.items():
                path = Path(folder) / name
                path.write_text(text, encoding="utf-8")
                paths.append(path)
            return guard.check(guard.load_workflows(sorted(paths)))

    def test_the_workflow_files_of_this_branch_pass(self):
        paths = sorted(p for p in guard.WORKFLOWS.iterdir() if p.suffix in (".yml", ".yaml"))
        docs = guard.load_workflows(paths)
        self.assertTrue(all("ok" in entry for entry in docs.values()), docs)
        self.assertEqual(guard.check(docs), [])

    def test_this_branch_plus_the_two_calling_jobs_passes(self):
        """The curator lock file after the team's change, as gh-aw v0.86.2 would make it."""
        paths = sorted(p for p in guard.WORKFLOWS.iterdir() if p.suffix in (".yml", ".yaml"))
        docs = guard.load_workflows(paths)
        lock = docs["ocah-project-curator.lock.yml"]["ok"]
        calls = curator_doc(with_calls=True)["jobs"]
        for name in guard.CALLING_JOBS:
            self.assertNotIn(name, lock["jobs"])  # not there before the team's change
            lock["jobs"][name] = copy.deepcopy(calls[name])
        self.assertEqual(guard.check(docs), [])
        lock["jobs"]["agent"]["permissions"]["id-token"] = "write"
        self.assertTrue(guard.check(docs))

    def test_yaml_forms(self):
        read = (
            "on:\n  workflow_call:\npermissions: {}\njobs:\n  read:\n    runs-on: x\n"
            "    permissions: {contents: read, id-token: write}\n    steps: [{run: 'true'}]\n"
        )
        self.assertEqual(self.check_texts({"project-291-read.yml": read}), [])
        quoted_on = read.replace("on:\n", '"on":\n')
        self.assertEqual(self.check_texts({"project-291-read.yml": quoted_on}), [])
        anchor = (
            "on: push\nx-perm: &p\n  id-token: write\njobs:\n  a:\n    runs-on: x\n"
            "    permissions: *p\n    steps: [{run: 'true'}]\n"
        )
        # Anchors are refused (see test_anchors_and_aliases_are_findings).
        self.assertTrue(any("an anchor or alias" in f for f in self.check_texts({"o.yml": anchor})))
        merge = (
            "on: push\nx-perm: &p\n  id-token: write\njobs:\n  a:\n    runs-on: x\n"
            "    permissions:\n      <<: *p\n      contents: read\n    steps: [{run: 'true'}]\n"
        )
        # Any merge key is now refused, so it cannot hide or add a grant.
        self.assertTrue(
            any("the merge key <<" in f for f in self.check_texts({"other.yml": merge}))
        )
        quoted = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    permissions:\n      'id-token': \"write\"\n"
        )
        self.assertTrue(any("job a holds" in f for f in self.check_texts({"other.yaml": quoted})))
        date = "on: push\nx: 2026-11-08\njobs:\n  a:\n    runs-on: x\n    steps: []\n"
        self.assertEqual(self.check_texts({"other.yml": date}), [])

    def test_a_key_twice_is_a_finding(self):
        # The YAML reader alone would keep only the second `permissions` (no id-token).
        twice_in_job = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    permissions:\n      id-token: write\n"
            "    permissions:\n      contents: read\n    steps: [{run: 'true'}]\n"
        )
        findings = self.check_texts({"other.yml": twice_in_job})
        self.assertTrue(
            any("other.yml: the file cannot be read (a key is twice" in f for f in findings)
        )
        twice_top = "on: push\njobs: {}\njobs:\n  a: {runs-on: x, steps: []}\n"
        findings = self.check_texts({"other.yml": twice_top})
        self.assertTrue(any("a key is twice" in f for f in findings))
        flow = "on: push\njobs: {a: {runs-on: x, permissions: {id-token: write, id-token: none}}}\n"
        self.assertTrue(any("a key is twice" in f for f in self.check_texts({"o.yml": flow})))

    def test_an_alias_key_is_a_finding(self):
        # Without the check, the alias key replaces the grant: the job reads as contents: read.
        probe = (
            "on: push\nx: &k permissions\njobs:\n  a:\n    runs-on: x\n"
            "    permissions: {id-token: write}\n    *k : {contents: read}\n    steps: []\n"
        )
        findings = self.check_texts({"other.yml": probe})
        self.assertTrue(
            any("a mapping key that is not plain text" in f for f in findings), findings
        )

    def test_a_merge_key_is_a_finding(self):
        # Without the check, the merge wins: the job reads as contents: read.
        probe = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    permissions: {id-token: write}\n"
            "    <<: {permissions: {contents: read}}\n    steps: []\n"
        )
        findings = self.check_texts({"other.yml": probe})
        self.assertTrue(any("the merge key <<" in f for f in findings), findings)
        top = "<<: {jobs: {}}\non: push\njobs:\n  a: {runs-on: x, steps: []}\n"
        self.assertTrue(any("the merge key <<" in f for f in self.check_texts({"t.yml": top})))

    def test_a_key_in_another_letter_case_is_a_finding(self):
        texts = {
            "p.yml": "on: push\njobs:\n  a: {runs-on: x, Permissions: {id-token: write}, steps: []}\n",
            "i.yml": "on: push\njobs:\n  a: {runs-on: x, permissions: {ID-Token: write}, steps: []}\n",
            "j.yml": "on: push\nJobs:\n  a: {runs-on: x, permissions: {id-token: write}, steps: []}\n",
            "o.yml": "ON: push\njobs:\n  a: {runs-on: x, steps: []}\n",
        }
        findings = self.check_texts(texts)
        for name, word in (("p", "permissions"), ("i", "id-token"), ("j", "jobs"), ("o", "on")):
            self.assertTrue(
                any(
                    f.startswith(f"{name}.yml:") and f"letter case from {word}" in f
                    for f in findings
                ),
                (name, findings),
            )

    def test_other_keys_the_guard_reads_in_another_letter_case(self):
        base = "on: push\njobs:\n  a: {runs-on: x, steps: []}\n"
        texts = {
            "u.yml": base.replace("steps: []", "Uses: ./x.yml"),
            "s.yml": base.replace("steps", "STEPS"),
            "r.yml": base.replace("runs-on", "Runs-On"),
            "c.yml": base.replace("on: push", "on: {Schedule: []}"),
            "w.yml": base.replace("on: push", "on: {Workflow_Call: {}}"),
        }
        findings = self.check_texts(texts)
        for name in texts:
            self.assertTrue(
                any(f.startswith(f"{name}:") and "letter case" in f for f in findings),
                (name, findings),
            )

    def test_a_tagged_key_is_a_finding(self):
        # Without the check, !!binary decodes to "permissions" and the last key wins: the
        # job reads as contents: read.
        probe = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    permissions: {id-token: write}\n"
            "    !!binary cGVybWlzc2lvbnM= : {contents: read}\n    steps: []\n"
        )
        findings = self.check_texts({"other.yml": probe})
        self.assertTrue(any("an explicit tag" in f for f in findings), findings)
        str_key = "on: push\njobs:\n  a: {runs-on: x, !!str permissions: {}, steps: []}\n"
        findings = self.check_texts({"other.yml": str_key})
        self.assertTrue(any("an explicit tag" in f for f in findings), findings)

    def test_a_tagged_value_is_a_finding(self):
        texts = {
            "v.yml": "on: push\njobs:\n  a: {runs-on: x, permissions: !!str write-all}\n",
            "m.yml": "on: push\njobs: !!map\n  a: {runs-on: x, steps: []}\n",
            "q.yml": "on: push\njobs:\n  a: {runs-on: x, steps: !!seq []}\n",
            "l.yml": "on: push\njobs:\n  a: {runs-on: x, steps: [], x: !local v}\n",
        }
        findings = self.check_texts(texts)
        for name in texts:
            self.assertTrue(
                any(f.startswith(f"{name}:") and "an explicit tag" in f for f in findings),
                (name, findings),
            )

    def test_a_yes_key_cannot_hide_the_doc_schedule(self):
        # Without the check, `on` and `yes` both load as true; the last one hides the schedule.
        probe = (
            'on:\n  schedule:\n    - cron: "0 0 * * *"\nyes: push\njobs:\n'
            "  a: {runs-on: x, permissions: {id-token: write}, steps: []}\n"
        )
        findings = self.check_texts({"doc.yml": probe})
        self.assertTrue(any("the key yes" in f for f in findings), findings)

    def test_boolean_like_plain_keys_are_findings(self):
        words = ["yes", "no", "true", "false", "off", "y", "n", "null"]
        words += ["Yes", "NO", "True", "FALSE", "Off", "Y", "N", "Null", "oN"]
        texts = {
            f"w{index}.yml": f"on: push\njobs:\n  a: {{runs-on: x, steps: []}}\n{word}: x\n"
            for index, word in enumerate(words)
        }
        findings = self.check_texts(texts)
        for name in texts:
            self.assertTrue(
                any(f.startswith(f"{name}: the file cannot be read") for f in findings),
                (name, findings),
            )
        deep = "on: push\njobs:\n  a: {runs-on: x, steps: [], permissions: {No: write}}\n"
        self.assertTrue(any("the key No" in f for f in self.check_texts({"d.yml": deep})))

    def test_a_quoted_true_key_cannot_stand_in_for_on(self):
        # Without the check, "true" and `on` are the same JSON key; the last one wins.
        probe = 'on:\n  schedule: []\n"true": push\njobs: {}\n'
        findings = self.check_texts({"doc.yml": probe})
        self.assertTrue(any("the key true" in f for f in findings), findings)
        alone = "'True': workflow_call\njobs:\n  read: {runs-on: x, steps: []}\n"
        findings = self.check_texts({"project-291-read.yml": alone})
        self.assertTrue(any("the key true" in f for f in findings), findings)

    def test_quoted_words_are_plain_text(self):
        text = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    steps: []\n"
            "    with: {'yes': 1, \"no\": 2, 'off': 3, \"null\": 4, 'y': 5}\n"
        )
        self.assertEqual(self.check_texts({"other.yml": text}), [])

    def test_keys_that_do_not_load_as_their_own_text_are_findings(self):
        # Without the check, :permissions loads as the symbol "permissions" and wins.
        symbol = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    permissions: {id-token: write}\n"
            "    :permissions : {contents: read}\n    steps: []\n"
        )
        texts = {
            "s.yml": symbol,
            "i.yml": 'on: push\njobs:\n  1: {runs-on: x, steps: []}\n  "1": {runs-on: x}\n',
            "f.yml": "on: push\njobs:\n  a: {runs-on: x, steps: []}\n1.5: x\n",
            "t.yml": "on: push\njobs:\n  a: {runs-on: x, steps: []}\n~: x\n",
            "e.yml": "on: push\njobs:\n  a: {runs-on: x, steps: []}\n: x\n",
            "d.yml": "on: push\njobs:\n  a: {runs-on: x, steps: []}\n2026-12-17: x\n",
        }
        findings = self.check_texts(texts)
        for name in texts:
            self.assertTrue(
                any(f.startswith(f"{name}: the file cannot be read") for f in findings),
                (name, findings),
            )
        self.assertTrue(any(f.startswith("s.yml:") and "its own text" in f for f in findings))

    def test_a_block_scalar_key_is_a_finding(self):
        text = "on: push\njobs:\n  a:\n    runs-on: x\n    ? |-\n      permissions\n    : {}\n"
        findings = self.check_texts({"other.yml": text})
        self.assertTrue(any("not plain text" in f for f in findings), findings)

    def test_a_key_with_an_edge_space_is_a_finding(self):
        text = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    permissions: {contents: read}\n"
            '    "permissions ": {id-token: write}\n    steps: []\n'
        )
        findings = self.check_texts({"other.yml": text})
        self.assertTrue(any("a space at its start or end" in f for f in findings), findings)

    def test_escaped_and_quoted_forms_of_one_key_are_twice(self):
        text = (
            "on: push\njobs:\n  a:\n    runs-on: x\n    permissions: {id-token: write}\n"
            '    "perm\\x69ssions": {contents: read}\n    steps: []\n'
        )
        findings = self.check_texts({"other.yml": text})
        self.assertTrue(any("a key is twice" in f for f in findings), findings)
        on_twice = "on: push\n'on': {schedule: []}\njobs: {}\n"
        findings = self.check_texts({"doc.yml": on_twice})
        self.assertTrue(any("a key is twice" in f for f in findings), findings)

    def test_anchors_and_aliases_are_findings(self):
        # No workflow file uses them. A name defined twice: Psych takes the last
        # definition (contents: read), another reader could take the first.
        twice = (
            "on: push\nx1: &p {id-token: write}\nx2: &p {contents: read}\njobs:\n  a:\n"
            "    runs-on: x\n    permissions: *p\n    steps: [{run: 'true'}]\n"
        )
        texts = {
            "twice.yml": twice,
            "value.yml": (
                "on: push\nx-perm: &p {contents: read}\njobs:\n  a:\n    runs-on: x\n"
                "    permissions: *p\n    steps: [{run: 'true'}]\n"
            ),
            "unused.yml": "on: push\njobs:\n  a: &j {runs-on: x, steps: []}\n",
        }
        findings = self.check_texts(texts)
        for name in texts:
            self.assertTrue(
                any(f.startswith(f"{name}:") and "an anchor or alias" in f for f in findings),
                (name, findings),
            )

    def test_a_symbol_value_is_a_finding(self):
        # Without the check, :none and :read-all load as "none" and "read-all".
        texts = {
            "i.yml": "on: push\njobs:\n  a: {runs-on: x, permissions: {id-token: :none}}\n",
            "r.yml": "on: push\njobs:\n  a: {runs-on: x, permissions: :read-all}\n",
            "t.yml": "on: push\npermissions: :read-all\njobs:\n  a: {runs-on: x, steps: []}\n",
            "e.yml": "on: push\njobs:\n  a: {runs-on: x, steps: [], env: {X: :y}}\n",
        }
        findings = self.check_texts(texts)
        for name in texts:
            self.assertTrue(
                any(f.startswith(f"{name}: the file cannot be read") for f in findings),
                (name, findings),
            )

    def test_values_the_guard_reads_must_load_as_their_own_text(self):
        base = "on: push\njobs:\n  a: {runs-on: x, steps: []}\n"
        lock = "ocah-project-curator.lock.yml"
        texts = {
            "id.yml": base.replace("steps: []", "permissions: {id-token: no}"),
            "nul.yml": base.replace("steps: []", "permissions: {id-token: ~}"),
            "all.yml": base.replace("steps: []", "permissions: yes"),
            "top.yml": "on: push\npermissions: {contents: 1}\njobs: {}\n",
            "on.yml": base.replace("on: push", "on: [push, 1]"),
            "one.yml": base.replace("on: push", "on: off"),
            lock: "on: push\njobs:\n  board-read: {uses: 1, permissions: {id-token: write}}\n",
        }
        findings = self.check_texts(texts)
        for name in texts:
            self.assertTrue(
                any(f.startswith(f"{name}:") and "not read as its own text" in f for f in findings),
                (name, findings),
            )

    def test_quoted_and_other_values_still_work(self):
        text = (
            "on: ['push', \"workflow_dispatch\"]\npermissions: {}\njobs:\n  a:\n"
            "    runs-on: x\n    timeout-minutes: 15\n    permissions: {contents: 'read'}\n"
            "    steps: [{uses: x/y@v1, with: {persist-credentials: false, depth: 2}}]\n"
        )
        self.assertEqual(self.check_texts({"other.yml": text}), [])

    def test_a_second_document_is_a_finding(self):
        two = (
            "on: push\njobs:\n  a: {runs-on: x, steps: []}\n---\n"
            "on: push\njobs:\n  b: {runs-on: x, permissions: {id-token: write}, steps: []}\n"
        )
        findings = self.check_texts({"other.yml": two})
        self.assertTrue(any("not exactly one YAML document" in f for f in findings))
        self.assertTrue(
            any("not exactly one YAML document" in f for f in self.check_texts({"e.yml": ""}))
        )

    def test_the_same_key_in_two_mappings_is_fine(self):
        text = (
            "on: push\njobs:\n  a: {runs-on: x, permissions: {contents: read}, steps: []}\n"
            "  b: {runs-on: x, permissions: {contents: read}, steps: []}\n"
        )
        self.assertEqual(self.check_texts({"other.yml": text}), [])

    def test_broken_yaml_is_a_finding(self):
        findings = self.check_texts({"bad.yml": "on: [push\njobs: {"})
        self.assertTrue(any("bad.yml: the file cannot be read" in f for f in findings))


if __name__ == "__main__":
    unittest.main()
