# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""
Unit tests for project_291_write.py. No network.

Run from this folder: python3 -m unittest test_project_291_write
"""

import ast
import json
import os
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import project_291_board as board
import project_291_write as write

NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
TAX = board.taxonomy_fields()
FAKE_TOKEN = "ghs_FAKEtokenFORtestsONLY0123456789"
# Distinctive input text: it may never reach a log line.
SECRET_TEXT = "ZZSECRETINPUT"

FIELDS = {
    "Workstream": ("F_WS", ["RTL", "DV", "INFRA", "BOARDONLY"]),
    "Subsystem": ("F_SS", ["OCAH", "SEP", "SMC"]),
    "Component": ("F_CC", ["General", "KM"]),
    "Curation state": ("F_CS", ["Managed", "Needs review", "Locked"]),
    # "Priority" and "Target release" are not on this fake board.
}


def option_id(field, value):
    return f"O_{field}_{value}"


def board_item(item_id, values=None, archived=False, project=board.PROJECT_ID, more=False):
    nodes = [
        {"optionId": option_id(n, v), "field": {"id": FIELDS[n][0]}}
        for n, v in (values or {}).items()
    ]
    nodes.append({})
    return {
        "id": item_id,
        "isArchived": archived,
        "project": {"id": project},
        "fieldValues": {"pageInfo": {"hasNextPage": more}, "nodes": nodes},
    }


def target(number, items=(), removed=(), state="OPEN", repo=board.REPOSITORY_ID):
    return {
        "id": f"I_{number}",
        "number": number,
        "state": state,
        "repository": {"databaseId": repo},
        "removed": {"totalCount": len(removed), "nodes": [{"project": {"id": p}} for p in removed]},
        "projectItems": {"totalCount": len(items), "nodes": list(items)},
    }


class FakeClient:
    """Answers the write script's queries. Any other query fails the test."""

    def __init__(self, targets=None):
        self.targets = targets or {}  # number -> target
        self.items = {}  # item id -> board item (the board's truth)
        for tgt in self.targets.values():
            for node in tgt["projectItems"]["nodes"]:
                self.items[node["id"]] = node
        self.calls = []
        self.number = 291
        self.repo_id = board.REPOSITORY_ID
        self.add_answer = None
        self.set_fail = False
        self.read_back = None
        self.item_reads = 0
        self.not_found_path = ["node", "issueOrPullRequest"]

    def post(self, query, variables, retry_server_errors=True):
        name = {
            board.CATALOG_QUERY: "catalog",
            write.RESOLVE_QUERY: "resolve",
            write.ITEM_QUERY: "item",
            write.ADD_MUTATION: "add",
            write.SET_MUTATION: "set",
        }[query]
        self.calls.append((name, variables))
        rate = {"remaining": 4000, "resetAt": "x"}
        if name in ("add", "set") or name == "catalog":
            assert variables["project"] == board.PROJECT_ID
        if name == "catalog":
            nodes = [
                {
                    "id": fid,
                    "name": fname,
                    "dataType": "SINGLE_SELECT",
                    "options": [{"id": option_id(fname, v), "name": v} for v in values],
                }
                for fname, (fid, values) in FIELDS.items()
            ]
            return {
                "data": {
                    "node": {
                        "number": self.number,
                        "fields": {"pageInfo": {"hasNextPage": False}, "nodes": nodes},
                    },
                    "rateLimit": rate,
                }
            }
        if name == "resolve":
            assert variables["repo"] == board.REPOSITORY_NODE_ID
            found = self.targets.get(variables["number"])
            answer = {
                "data": {
                    "node": {"databaseId": self.repo_id, "issueOrPullRequest": found},
                    "rateLimit": rate,
                }
            }
            if found is None:
                answer["errors"] = [
                    {"type": "NOT_FOUND", "path": self.not_found_path, "message": SECRET_TEXT}
                ]
            return answer
        if name == "item":
            self.item_reads += 1
            if self.read_back is not None and self.item_reads >= 2:
                return {"data": {"node": self.read_back}}
            return {"data": {"node": self.items.get(variables["item"])}}
        if name == "add":
            answer = self.add_answer or {
                "id": f"NEW_{variables['content']}",
                "createdAt": "2026-12-17T12:00:00Z",
                "isArchived": False,
                "project": {"id": board.PROJECT_ID},
            }
            self.items.setdefault(answer["id"], board_item(answer["id"]))
            return {"data": {"addProjectV2ItemById": {"item": answer}}}
        if self.set_fail:
            return {"errors": [{"type": "FORBIDDEN", "message": SECRET_TEXT}]}
        self.items[variables["item"]]["fieldValues"]["nodes"].append(
            {"optionId": variables["option"], "field": {"id": variables["field"]}}
        )
        return {
            "data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": variables["item"]}}}
        }

    def names(self):
        return [call[0] for call in self.calls]


def changes(*entries):
    return write.parse_input(json.dumps(list(entries)), "", TAX)


def run(client, items, cap=write.MAX_WRITES):
    lines = []
    code = write.run(
        client, items, TAX, out=lines.append, sleep=lambda s: None, now=lambda: NOW, cap=cap
    )
    return code, lines


def summary(lines):
    return dict(part.split("=", 1) for part in lines[-1].split()[1:])


class InputTests(unittest.TestCase):
    def refused(self, changes_text, payload_text=""):
        with self.assertRaises(board.BoardStop) as caught:
            write.parse_input(changes_text, payload_text, TAX)
        self.assertEqual(caught.exception.code, board.EXIT_INPUT)
        self.assertNotIn(SECRET_TEXT, caught.exception.message)
        return caught.exception.message

    def test_good_input(self):
        got = changes(
            {"number": 12, "field": "Workstream", "value": "RTL"},
            {"number": 12, "field": "Curation state", "value": "Needs review"},
            {"number": 13},
        )
        self.assertEqual(
            got,
            [
                write.Change(12, "Workstream", "RTL"),
                write.Change(12, "Curation state", "Needs review"),
                write.Change(13, None, None),
            ],
        )

    def test_the_taxonomy_is_the_allow_list(self):
        self.assertEqual(
            list(TAX),
            [
                "Workstream",
                "Subsystem",
                "Component",
                "Target release",
                "Priority",
                "Curation state",
            ],
        )
        for field, values in TAX.items():
            if field in write.DENIED_FIELDS:
                continue
            for value in values:
                if (field, value) in write.DENIED_VALUES:
                    continue
                self.assertEqual(
                    changes({"number": 1, "field": field, "value": value})[0].value, value
                )

    def test_empty_input_means_no_change(self):
        self.assertEqual(write.parse_input("", "", TAX), [])
        self.assertEqual(write.parse_input(None, None, TAX), [])
        self.assertEqual(write.parse_input("[]", "", TAX), [])
        self.assertEqual(write.parse_input("", '{"aw_context": "{}"}', TAX), [])

    def test_not_a_list(self):
        self.refused('{"number": 1}')
        self.refused('"[]"')
        self.refused("[1, 2]")

    def test_not_strict_json(self):
        self.refused("[{'number': 1}]")
        self.refused('[{"number": NaN}]')
        self.refused('[{"number": 1, "number": 2}]')
        self.refused(f"[{SECRET_TEXT}]")
        self.refused("[" * 5000 + "]" * 5000)

    def test_size_and_count(self):
        many = json.dumps([{"number": n} for n in range(1, write.MAX_CHANGES + 2)])
        self.assertIn(f"more than {write.MAX_CHANGES}", self.refused(many))
        self.assertEqual(
            len(changes(*[{"number": n} for n in range(1, write.MAX_CHANGES + 1)])),
            write.MAX_CHANGES,
        )
        self.refused(json.dumps([{"number": 1}]) + " " * write.MAX_INPUT_BYTES)
        self.refused("", " " * (write.MAX_INPUT_BYTES + 1))

    def test_numbers_only(self):
        for bad in (
            "I_kwDOabc",
            "12",
            12.0,
            True,
            0,
            -3,
            write.MAX_NUMBER + 1,
            None,
            [12],
            {"n": 12},
        ):
            self.refused(json.dumps([{"number": bad}]))
        self.refused(json.dumps([{"field": "Workstream", "value": "RTL"}]))

    def test_no_other_key(self):
        for key in ("id", "node_id", "content_id", "repository", "target_repo", "project", "item"):
            self.refused(json.dumps([{"number": 1, key: SECRET_TEXT}]))

    def test_field_and_value_from_the_taxonomy_only(self):
        self.refused(json.dumps([{"number": 1, "field": "Status", "value": "Done"}]))
        self.refused(json.dumps([{"number": 1, "field": "workstream", "value": "RTL"}]))
        self.refused(json.dumps([{"number": 1, "field": "Workstream", "value": "rtl"}]))
        self.refused(json.dumps([{"number": 1, "field": "Workstream", "value": SECRET_TEXT}]))
        self.refused(json.dumps([{"number": 1, "field": "Workstream", "value": ["RTL"]}]))
        self.refused(json.dumps([{"number": 1, "field": "Workstream"}]))
        self.refused(json.dumps([{"number": 1, "value": "RTL"}]))

    def test_only_a_person_sets_target_release_and_locked(self):
        for value in TAX["Target release"]:
            self.refused(json.dumps([{"number": 1, "field": "Target release", "value": value}]))
        self.refused(json.dumps([{"number": 1, "field": "Curation state", "value": "Locked"}]))
        self.assertEqual(write.DENIED_FIELDS, {"Target release"})
        self.assertEqual(write.DENIED_VALUES, {("Curation state", "Locked")})
        self.assertEqual(
            len(changes({"number": 1, "field": "Curation state", "value": "Managed"})), 1
        )

    def test_one_value_per_field_and_item(self):
        self.refused(
            json.dumps(
                [
                    {"number": 1, "field": "Workstream", "value": "RTL"},
                    {"number": 1, "field": "Workstream", "value": "DV"},
                ]
            )
        )
        same = changes(
            {"number": 1, "field": "Workstream", "value": "RTL"},
            {"number": 1, "field": "Workstream", "value": "RTL"},
        )
        self.assertEqual(len(same), 1)

    def test_payload_envelope(self):
        entries = [{"number": 7, "field": "Subsystem", "value": "SEP"}]
        as_text = json.dumps({"changes": json.dumps(entries), "aw_context": "{}"})
        as_list = json.dumps({"changes": entries, "aw_context": "{}"})
        expected = [write.Change(7, "Subsystem", "SEP")]
        self.assertEqual(write.parse_input("", as_text, TAX), expected)
        self.assertEqual(write.parse_input("", as_list, TAX), expected)
        self.assertEqual(write.parse_input(json.dumps(entries), as_text, TAX), expected)

    def test_payload_faults(self):
        entries = [{"number": 7, "field": "Subsystem", "value": "SEP"}]
        other = [{"number": 8, "field": "Subsystem", "value": "SEP"}]
        self.assertIn("differ", self.refused(json.dumps(entries), json.dumps({"changes": other})))
        self.refused("", "[]")
        self.refused("", json.dumps({"changes": 5}))
        self.refused("", json.dumps({"changes": "not json"}))
        self.refused("", json.dumps({"changes": [{"number": "I_x"}]}))


class RunTests(unittest.TestCase):
    def test_add_and_fill_empty_fields_only(self):
        client = FakeClient(
            {
                5: target(5),  # not on the board
                6: target(6, [board_item("IT6", {"Workstream": "DV"})]),  # Workstream is set
            }
        )
        items = changes(
            {"number": 5, "field": "Workstream", "value": "RTL"},
            {"number": 6, "field": "Workstream", "value": "RTL"},
            {"number": 6, "field": "Subsystem", "value": "SMC"},
        )
        code, lines = run(client, items)
        self.assertEqual(code, 0)
        counts = summary(lines)
        self.assertEqual(counts["items_added"], "1")
        self.assertEqual(counts["items_on_board"], "1")
        self.assertEqual(counts["fields_set"], "2")
        self.assertEqual(counts["fields_already_set"], "1")
        sets = [c[1] for c in client.calls if c[0] == "set"]
        self.assertEqual(
            [(s["item"], s["field"], s["option"]) for s in sets],
            [
                ("NEW_I_5", "F_WS", option_id("Workstream", "RTL")),
                ("IT6", "F_SS", option_id("Subsystem", "SMC")),
            ],
        )
        self.assertEqual(
            client.items["IT6"]["fieldValues"]["nodes"][0]["optionId"],
            option_id("Workstream", "DV"),
        )

    def test_add_only_entry(self):
        client = FakeClient({5: target(5), 6: target(6, [board_item("IT6")])})
        code, lines = run(client, changes({"number": 5}, {"number": 6}))
        self.assertEqual(code, 0)
        self.assertEqual(client.names().count("add"), 1)
        self.assertNotIn("set", client.names())

    def test_never_creates_a_field_or_an_option(self):
        client = FakeClient({5: target(5, [board_item("IT5")])})
        # Priority is in the taxonomy but not on this board; SPEC is not a board option.
        items = changes(
            {"number": 5, "field": "Priority", "value": "P1"},
            {"number": 5, "field": "Workstream", "value": "SPEC"},
        )
        code, lines = run(client, items)
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["fields_not_on_board"], "2")
        self.assertNotIn("set", client.names())

    def test_archived_item_is_left_alone(self):
        client = FakeClient({5: target(5, [board_item("IT5", archived=True)])})
        code, lines = run(client, changes({"number": 5, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["items_archived"], "1")
        self.assertEqual(client.names(), ["catalog", "resolve"])

    def test_removed_item_is_not_added_again(self):
        client = FakeClient({5: target(5, removed=[board.PROJECT_ID])})
        code, lines = run(client, changes({"number": 5, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["items_removed_by_person"], "1")
        self.assertNotIn("add", client.names())

    def test_item_on_another_project_only_is_added(self):
        client = FakeClient(
            {5: target(5, [board_item("OTHER", project="PVT_other")], removed=["PVT_other"])}
        )
        code, lines = run(client, changes({"number": 5}))
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["items_added"], "1")

    def test_locked_item_is_left_alone(self):
        client = FakeClient({5: target(5, [board_item("IT5", {"Curation state": "Locked"})])})
        items = changes(
            {"number": 5, "field": "Workstream", "value": "RTL"},
            {"number": 5, "field": "Curation state", "value": "Managed"},
        )
        code, lines = run(client, items)
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["items_locked"], "1")
        self.assertEqual(client.names(), ["catalog", "resolve"])

    def test_no_locked_option_on_the_board_stops_before_any_write(self):
        for renamed in ("field", "option"):
            client = FakeClient({5: target(5)})
            fields = dict(FIELDS)
            if renamed == "field":
                fields["Curation status"] = fields.pop("Curation state")
            else:
                fields["Curation state"] = ("F_CS", ["Managed", "Needs review", "Frozen"])
            with mock.patch.dict(FIELDS, fields, clear=True):
                code, lines = run(
                    client, changes({"number": 5, "field": "Workstream", "value": "RTL"})
                )
            self.assertEqual(code, board.EXIT_BOARD, renamed)
            self.assertEqual(client.names(), ["catalog"], renamed)
            self.assertIn(
                'no single-select field "Curation state" with the option "Locked"', lines[0]
            )
            self.assertIn("writes=0", lines[-1])

    def test_locked_meanwhile_is_skipped(self):
        client = FakeClient({5: target(5, [board_item("IT5")])})
        client.items["IT5"] = board_item(
            "IT5", {"Curation state": "Locked"}
        )  # set before the write
        code, lines = run(client, changes({"number": 5, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["fields_skipped"], "1")
        self.assertNotIn("set", client.names())

    def test_closed_or_merged_item_is_skipped(self):
        for state in ("CLOSED", "MERGED"):
            client = FakeClient({5: target(5, state=state), 6: target(6)})
            code, lines = run(client, changes({"number": 5}, {"number": 6}))
            self.assertEqual(code, 0)
            self.assertEqual(summary(lines)["items_not_open"], "1")
            self.assertEqual(summary(lines)["items_added"], "1")
            self.assertEqual([c[1]["content"] for c in client.calls if c[0] == "add"], ["I_6"])

    def test_moved_issue_is_skipped_and_the_run_goes_on(self):
        client = FakeClient({5: target(5, repo=111111111), 6: target(6)})
        items = changes(
            {"number": 5, "field": "Workstream", "value": "RTL"},
            {"number": 6, "field": "Workstream", "value": "RTL"},
        )
        code, lines = run(client, items)
        self.assertEqual(code, 0)
        counts = summary(lines)
        self.assertEqual(counts["items_other_repository"], "1")
        self.assertEqual(counts["items_added"], "1")
        self.assertEqual(counts["fields_set"], "1")

    def test_answer_without_state_or_repository_stops(self):
        for key in ("state", "repository"):
            tgt = target(5)
            del tgt[key]
            client = FakeClient({5: tgt})
            self.assertEqual(run(client, changes({"number": 5}))[0], board.EXIT_GRAPHQL)

    def test_unknown_board_state_is_skipped(self):
        tgt = target(5, [board_item("IT5")])
        tgt["projectItems"]["totalCount"] = 30
        client = FakeClient({5: tgt})
        code, lines = run(client, changes({"number": 5, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["items_unknown_state"], "1")
        self.assertNotIn("set", client.names())

    def test_number_not_in_this_repository(self):
        client = FakeClient({})
        code, lines = run(client, changes({"number": 404, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["items_not_found"], "1")
        self.assertNotIn(SECRET_TEXT, "\n".join(lines))

    def test_other_not_found_errors_stop(self):
        client = FakeClient({})
        client.not_found_path = ["node"]
        code, lines = run(client, changes({"number": 404}))
        self.assertEqual(code, board.EXIT_GRAPHQL)
        self.assertNotIn(SECRET_TEXT, "\n".join(lines))

    def test_wrong_repository_or_board_stops(self):
        client = FakeClient({5: target(5)})
        client.repo_id = 111111111  # a made-up id of another repository
        self.assertEqual(run(client, changes({"number": 5}))[0], board.EXIT_UNREADABLE)
        client = FakeClient({5: target(5)})
        client.number = 290
        code, _ = run(client, changes({"number": 5}))
        self.assertEqual(code, board.EXIT_BOARD)
        self.assertEqual(client.names(), ["catalog"])

    def test_guard_on_an_old_item(self):
        client = FakeClient({5: target(5)})
        client.add_answer = {
            "id": "OLD",
            "createdAt": "2026-10-01T00:00:00Z",
            "isArchived": False,
            "project": {"id": board.PROJECT_ID},
        }
        code, lines = run(client, changes({"number": 5, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, board.EXIT_GUARD)
        self.assertNotIn("set", client.names())

    def test_guard_on_the_first_read_back(self):
        client = FakeClient({5: target(5, [board_item("IT5")])})
        client.read_back = board_item("IT5")  # the board does not show the value
        code, _ = run(client, changes({"number": 5, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, board.EXIT_GUARD)

    def test_field_set_meanwhile_is_skipped(self):
        client = FakeClient({5: target(5, [board_item("IT5")])})
        client.items["IT5"] = board_item("IT5", {"Workstream": "DV"})  # set between read and write
        code, lines = run(client, changes({"number": 5, "field": "Workstream", "value": "RTL"}))
        self.assertEqual(code, 0)
        self.assertEqual(summary(lines)["fields_already_set"], "1")
        self.assertNotIn("set", client.names())

    def test_cap(self):
        client = FakeClient({n: target(n) for n in range(1, 6)})
        items = changes(
            *[{"number": n, "field": "Workstream", "value": "RTL"} for n in range(1, 6)]
        )
        code, lines = run(client, items, cap=3)
        self.assertEqual(code, 0)
        counts = summary(lines)
        self.assertEqual(counts["writes"], "3")
        self.assertEqual(client.names().count("add") + client.names().count("set"), 3)
        self.assertEqual(counts["left_for_next_run"], "4")

    def test_write_errors_stop_after_three(self):
        client = FakeClient({n: target(n, [board_item(f"IT{n}")]) for n in range(1, 6)})
        client.set_fail = True
        items = changes(
            *[{"number": n, "field": "Workstream", "value": "RTL"} for n in range(1, 6)]
        )
        code, lines = run(client, items)
        self.assertEqual(code, board.EXIT_GRAPHQL)
        self.assertEqual(client.names().count("set"), 3)
        self.assertNotIn(SECRET_TEXT, "\n".join(lines))

    def test_log_holds_totals_only(self):
        client = FakeClient({1234: target(1234)})
        code, lines = run(
            client, changes({"number": 1234, "field": "Workstream", "value": "INFRA"})
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertNotIn("1234", lines[0])
        self.assertNotIn("INFRA", lines[0])

    def test_no_change_no_request(self):
        client = FakeClient({})
        code, _ = run(client, [])
        self.assertEqual(code, 0)
        self.assertEqual(client.calls, [])


class MainTests(unittest.TestCase):
    def main(self, args, env):
        printed = []
        with (
            mock.patch.dict(os.environ, env, clear=False),
            mock.patch("builtins.print", lambda line, flush=False: printed.append(line)),
        ):
            code = write.main(args)
        return code, printed

    def test_check_makes_no_request_and_writes_the_count(self):
        entries = json.dumps([{"number": 3, "field": "Workstream", "value": "RTL"}, {"number": 4}])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "out"
            env = {
                "PROJECT_291_CHANGES": entries,
                "PROJECT_291_PAYLOAD": "",
                "GITHUB_OUTPUT": str(output),
                "GH_TOKEN": "",
            }
            with mock.patch.object(board, "GitHubClient", side_effect=AssertionError("no client")):
                code, printed = self.main(["--check"], env)
            self.assertEqual(code, 0)
            self.assertEqual(output.read_text(encoding="utf-8"), "count=2\n")
        self.assertEqual(printed, ["CHECK passed: changes=2 items=2"])

    def test_check_refuses_bad_input_without_echo(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "out"
            env = {
                "PROJECT_291_CHANGES": json.dumps([{"number": SECRET_TEXT}]),
                "PROJECT_291_PAYLOAD": "",
                "GITHUB_OUTPUT": str(output),
            }
            code, printed = self.main(["--check"], env)
            self.assertFalse(output.exists())
        self.assertEqual(code, board.EXIT_INPUT)
        self.assertNotIn(SECRET_TEXT, "\n".join(printed))

    def test_apply_needs_a_token(self):
        env = {"PROJECT_291_CHANGES": "[]", "PROJECT_291_PAYLOAD": "", "GH_TOKEN": ""}
        self.assertEqual(self.main(["--apply"], env)[0], board.EXIT_SETUP)

    def test_apply_checks_the_input_again(self):
        env = {
            "PROJECT_291_CHANGES": '[{"number": "x"}]',
            "PROJECT_291_PAYLOAD": "",
            "GH_TOKEN": FAKE_TOKEN,
        }
        with mock.patch.object(board, "GitHubClient", side_effect=AssertionError("no client")):
            code, printed = self.main(["--apply"], env)
        self.assertEqual(code, board.EXIT_INPUT)
        self.assertNotIn(FAKE_TOKEN, "\n".join(printed))

    def test_apply_runs(self):
        client = FakeClient({3: target(3)})
        client.add_answer = {  # main() uses the real clock
            "id": "NEW_3",
            "createdAt": board.iso(datetime.now(timezone.utc)),
            "isArchived": False,
            "project": {"id": board.PROJECT_ID},
        }
        env = {
            "PROJECT_291_CHANGES": json.dumps(
                [{"number": 3, "field": "Workstream", "value": "RTL"}]
            ),
            "PROJECT_291_PAYLOAD": "",
            "GH_TOKEN": FAKE_TOKEN,
        }
        with (
            mock.patch.object(board, "GitHubClient", lambda token, agent: client),
            mock.patch.object(write.time, "sleep", lambda s: None),
        ):
            code, printed = self.main(["--apply"], env)
        self.assertEqual(code, 0)
        self.assertIn("fields_set=1", printed[-1])

    def test_bad_mode(self):
        self.assertEqual(self.main([], {})[0], board.EXIT_SETUP)
        self.assertEqual(self.main(["--write"], {})[0], board.EXIT_SETUP)


class SourceTests(unittest.TestCase):
    def test_only_two_mutations(self):
        source = Path(write.__file__).read_text(encoding="utf-8")
        found = re.findall(r"\b(\w+)\(input:", source)
        self.assertEqual(
            sorted(set(found)), ["addProjectV2ItemById", "updateProjectV2ItemFieldValue"]
        )
        for forbidden in (
            "createProjectV2Field",
            "deleteProjectV2Item",
            "archiveProjectV2Item",
            "clearProjectV2",
        ):
            self.assertNotIn(forbidden, source)
        shared = Path(board.__file__).read_text(encoding="utf-8")
        self.assertNotIn("mutation", shared)

    def test_no_import_of_the_sweep(self):
        """The sweep can be removed later without a change to these scripts."""
        import project_291_read as read

        for module in (write, board, read):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    names.add(node.module or "")
            self.assertNotIn("project_291_sweep", names)
            self.assertNotIn("ingest_github", names)


if __name__ == "__main__":
    unittest.main()
