# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""
Unit tests for project_291_read.py. No network.

Run from this folder: python3 -m unittest test_project_291_read
"""

import os
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import project_291_board as board
import project_291_read as read

NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
FIELD_NAMES = list(board.taxonomy_fields())
OTHER_REPO = 111111111  # a made-up id of another repository
# Distinctive values: none of them may ever reach the text or a log line.
PRIVATE_VALUE = "ZZPRIVATEVALUE"
PRIVATE_NUMBER = 98765


def values(**named):
    nodes = [
        {"name": value, "field": {"name": name.replace("_", " ")}} for name, value in named.items()
    ]
    nodes.append({})  # a value of another field type
    return {"pageInfo": {"hasNextPage": False}, "nodes": nodes}


def item(number, kind="ISSUE", repo=board.REPOSITORY_ID, state="OPEN", archived=False, **named):
    return {
        "isArchived": archived,
        "type": kind,
        "content": {"number": number, "state": state, "repository": {"databaseId": repo}},
        "fieldValues": values(**named),
    }


def removed(*projects):
    return {"totalCount": len(projects), "nodes": [{"project": {"id": p}} for p in projects]}


FULL = {
    "Workstream": "RTL",
    "Subsystem": "SMC",
    "Component": "General",
    "Target_release": "Future",
    "Priority": "P2",
    "Curation_state": "Managed",
}


class FakeClient:
    def __init__(self, items=None, issues=None, pulls=None, page=100):
        self.items = items or []
        self.issues = issues or {}  # number -> removed connection
        self.pulls = pulls or {}
        self.page = page
        self.calls = []
        self.number = 291
        self.repo_id = board.REPOSITORY_ID
        self.errors = None
        self.fixed_cursor = None

    def post(self, query, variables, retry_server_errors=True):
        name = {
            read.BOARD_QUERY: "board",
            read.OPEN_ISSUES_QUERY: "issues",
            read.OPEN_PULLS_QUERY: "pulls",
        }[query]
        self.calls.append((name, variables))
        if self.errors:
            return {"errors": self.errors}
        rate = {"remaining": 4000, "resetAt": "x"}
        cursor = variables["cursor"]
        start = int(cursor) if cursor and cursor.isdigit() else (self.page if cursor else 0)
        if name == "board":
            self.assert_fixed_board(variables)
            chunk = self.items[start : start + self.page]
            more = start + self.page < len(self.items)
            cursor = self.fixed_cursor or str(start + self.page)
            return {
                "data": {
                    "node": {
                        "number": self.number,
                        "items": {
                            "pageInfo": {"hasNextPage": more, "endCursor": cursor},
                            "nodes": chunk,
                        },
                    },
                    "rateLimit": rate,
                }
            }
        source = self.issues if name == "issues" else self.pulls
        numbers = sorted(source)
        chunk = numbers[start : start + self.page]
        more = start + self.page < len(numbers)
        return {
            "data": {
                "node": {
                    "databaseId": self.repo_id,
                    "list": {
                        "pageInfo": {"hasNextPage": more, "endCursor": str(start + self.page)},
                        "nodes": [{"number": n, "removed": source[n]} for n in chunk],
                    },
                },
                "rateLimit": rate,
            }
        }

    @staticmethod
    def assert_fixed_board(variables):
        assert variables["project"] == board.PROJECT_ID


def run(client, limit=None):
    lines = []
    if limit is None:
        code, text = read.run(client, FIELD_NAMES, out=lines.append, now=lambda: NOW)
    else:
        with mock.patch.object(read, "MAX_OUTPUT_BYTES", limit):
            code, text = read.run(client, FIELD_NAMES, out=lines.append, now=lambda: NOW)
    return code, text, lines


def standard_client():
    items = [
        item(10, **FULL),
        item(11, Workstream="DV", Subsystem="SEP"),
        item(12, kind="PULL_REQUEST", Workstream="INFRA"),
        item(13, archived=True, **FULL),
        item(14, state="CLOSED", **FULL),  # closed: not passed on
        item(PRIVATE_NUMBER, repo=OTHER_REPO, Workstream=PRIVATE_VALUE),
        {"isArchived": False, "type": "REDACTED", "content": None, "fieldValues": values()},
        {"isArchived": False, "type": "DRAFT_ISSUE", "content": {}, "fieldValues": values()},
    ]
    issues = {
        10: removed(),
        11: removed(),
        13: removed(),
        20: removed(),
        21: removed(board.PROJECT_ID),
    }
    pulls = {12: removed(), 30: removed("PVT_other")}
    return FakeClient(items, issues, pulls)


class TextTests(unittest.TestCase):
    def test_sections_and_rows(self):
        code, text, _ = run(standard_client())
        self.assertEqual(code, 0)
        self.assertIn(
            "Open items: 7. On the board: 3. Archived on the board: 1. Not on the board: 3.", text
        )
        self.assertIn("Not on the board (2 listed):\n#30 pr, #20 issue", text)
        self.assertIn("does not add them again (1 listed):\n#21 issue", text)
        self.assertIn("#12 pr | INFRA | - | - | - | - | -", text)
        self.assertIn("#11 issue | DV | SEP | - | - | - | -", text)
        self.assertIn(
            "On the board, every field set (1 listed):\n"
            "#10 issue | RTL | SMC | General | Future | P2 | Managed",
            text,
        )
        self.assertIn("archived; the write workflow leaves them alone (1 listed):\n#13", text)
        self.assertNotIn("#14", text)

    def test_every_listed_locked_item_shows_locked(self):
        items = [
            item(1, Curation_state="Locked"),
            item(2, **{**FULL, "Curation_state": "Locked"}),
        ]
        _, text, _ = run(FakeClient(items, {1: removed(), 2: removed()}))
        self.assertIn("#1 issue | - | - | - | - | - | Locked", text)
        self.assertIn("#2 issue | RTL | SMC | General | Future | P2 | Locked", text)

    def test_field_order_follows_the_taxonomy(self):
        _, text, _ = run(standard_client())
        self.assertIn("Row form: #<number> <issue|pr> | " + " | ".join(FIELD_NAMES), text)
        self.assertEqual(
            FIELD_NAMES,
            [
                "Workstream",
                "Subsystem",
                "Component",
                "Target release",
                "Priority",
                "Curation state",
            ],
        )

    def test_other_repositories_are_never_passed_on_by_default(self):
        self.assertFalse(read.PASS_ON_ALL_BOARD_ITEMS)
        code, text, lines = run(standard_client())
        self.assertEqual(code, 0)
        for bad in (PRIVATE_VALUE, str(PRIVATE_NUMBER), str(OTHER_REPO), "repository_id"):
            self.assertNotIn(bad, text)
            self.assertNotIn(bad, "\n".join(lines))
        # No count of items of other repositories, and no board total it follows from.
        self.assertNotIn("other_", lines[-1])
        self.assertNotIn("board_items", lines[-1])
        self.assertIn("own_on_board=4", lines[-1])  # 3 on the board plus 1 archived

    def test_the_switch_widens_to_other_repositories(self):
        with mock.patch.object(read, "PASS_ON_ALL_BOARD_ITEMS", True):
            code, text, lines = run(standard_client())
        self.assertEqual(code, 0)
        self.assertIn(f"repository_id={OTHER_REPO} #{PRIVATE_NUMBER} issue | {PRIVATE_VALUE}", text)
        self.assertNotIn(PRIVATE_VALUE, "\n".join(lines))

    def test_fields_not_in_the_taxonomy_are_not_shown(self):
        client = FakeClient([item(5, Workstream="RTL", Status="Done")], {5: removed()})
        _, text, _ = run(client)
        self.assertNotIn("Done", text)

    def test_values_are_one_short_line(self):
        self.assertEqual(read.clean_value("a|b\nc\x00d"), "a b c d")
        self.assertEqual(read.clean_value("x" * 99), "x" * read.MAX_VALUE_CHARS)
        self.assertEqual(read.clean_value(None), "-")
        self.assertEqual(read.clean_value("  "), "-")

    def test_removed_rule_fails_closed(self):
        self.assertFalse(read.removed_from_board(removed("PVT_other")))
        self.assertTrue(read.removed_from_board(removed(board.PROJECT_ID)))
        self.assertTrue(read.removed_from_board({"totalCount": 3, "nodes": []}))
        self.assertTrue(read.removed_from_board({"totalCount": 1, "nodes": [{"project": None}]}))
        self.assertTrue(read.removed_from_board(None))

    def test_text_holds_no_title_body_login_or_url(self):
        _, text, _ = run(standard_client())
        self.assertNotIn("http", text)
        self.assertNotIn("@", text)


class SizeTests(unittest.TestCase):
    def big_client(self, count):
        items = [item(n, Workstream="RTL") for n in range(1, count + 1)]
        items += [item(n, **FULL) for n in range(count + 1, count + 201)]
        issues = {n: removed() for n in range(1, count + 201)}
        issues.update({n: removed() for n in range(count + 201, count + 251)})  # not on board
        return FakeClient(items, issues, page=100)

    def test_fits_without_cut(self):
        code, text, lines = run(self.big_client(300))
        self.assertEqual(code, 0)
        self.assertLessEqual(len(text.encode("utf-8")), read.MAX_OUTPUT_BYTES)
        self.assertIn("cut=0", lines[-1])

    def test_cut_keeps_the_newest_and_says_so(self):
        code, text, lines = run(self.big_client(1500), limit=20_000)
        self.assertEqual(code, 0)
        self.assertLessEqual(len(text.encode("utf-8")), 20_000)
        self.assertIn("#1500 issue | RTL", text)  # the newest incomplete row stays
        self.assertNotIn("\n#1 issue | RTL", text)  # the oldest goes first
        self.assertIn("partial list", text)
        self.assertRegex(
            text,
            r"Size limit: \d+ more entries \(the oldest\) are not listed\. A later run lists them",
        )
        self.assertIn("#1700", text)  # the list of complete items stays
        self.assertIn("#1750 issue", text)  # not on the board stays
        cut = int(re.search(r"cut=(\d+)", lines[-2]).group(1))
        self.assertGreater(cut, 0)
        self.assertTrue(lines[-1].startswith("::warning::"))

    def test_the_default_limit_holds_a_large_board(self):
        code, text, _ = run(self.big_client(3000))
        self.assertEqual(code, 0)
        self.assertLessEqual(len(text.encode("utf-8")), read.MAX_OUTPUT_BYTES)


class StopTests(unittest.TestCase):
    def test_wrong_board_number(self):
        client = standard_client()
        client.number = 290
        code, text, lines = run(client)
        self.assertEqual(code, board.EXIT_BOARD)
        self.assertIsNone(text)

    def test_wrong_repository(self):
        client = standard_client()
        client.repo_id = OTHER_REPO
        code, text, _ = run(client)
        self.assertEqual(code, board.EXIT_UNREADABLE)
        self.assertIsNone(text)

    def test_graphql_error_prints_types_only(self):
        client = standard_client()
        client.errors = [{"type": "FORBIDDEN", "message": PRIVATE_VALUE}]
        code, text, lines = run(client)
        self.assertEqual(code, board.EXIT_GRAPHQL)
        self.assertNotIn(PRIVATE_VALUE, "\n".join(lines))
        self.assertIn("types=FORBIDDEN", "\n".join(lines))

    def test_paging(self):
        client = standard_client()
        client.page = 3
        code, text, _ = run(client)
        self.assertEqual(code, 0)
        self.assertGreater(len([c for c in client.calls if c[0] == "board"]), 1)
        self.assertIn("#11 issue | DV", text)

    def test_paging_error(self):
        client = standard_client()
        client.page = 3
        client.fixed_cursor = "same"
        client.items = client.items * 3
        code, _, _ = run(client)
        self.assertEqual(code, board.EXIT_GRAPHQL)

    def test_more_field_values_than_one_page(self):
        client = standard_client()
        client.items[0]["fieldValues"]["pageInfo"]["hasNextPage"] = True
        code, _, _ = run(client)
        self.assertEqual(code, board.EXIT_BOARD)


class LogTests(unittest.TestCase):
    def test_log_holds_totals_only(self):
        code, text, lines = run(standard_client())
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("SUMMARY exit=0 "))
        self.assertNotIn("#", lines[0])
        for value in ("RTL", "SMC", "Managed", "INFRA"):
            self.assertNotIn(value, lines[0])


class MainTests(unittest.TestCase):
    def test_no_token(self):
        with (
            mock.patch.dict(os.environ, {"GH_TOKEN": "", "GITHUB_OUTPUT": "x"}),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(read.main(), board.EXIT_SETUP)
        printed.assert_called_once_with("STOP: GH_TOKEN is empty", flush=True)

    def test_output_is_written_with_a_delimiter(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "out"
            env = {"GH_TOKEN": "ghs_FAKEtokenFORtestsONLY", "GITHUB_OUTPUT": str(output)}
            with (
                mock.patch.dict(os.environ, env),
                mock.patch.object(board, "GitHubClient", lambda token, agent: standard_client()),
                mock.patch("builtins.print"),
            ):
                self.assertEqual(read.main(), 0)
            written = output.read_text(encoding="utf-8")
        match = re.match(r"board<<(EOF_[0-9a-f]{32})\n(.*)\n\1\n\Z", written, re.DOTALL)
        self.assertIsNotNone(match)
        self.assertIn("#11 issue | DV | SEP", match.group(2))

    def test_no_output_when_the_read_stops(self):
        client = standard_client()
        client.number = 1
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "out"
            env = {"GH_TOKEN": "ghs_FAKEtokenFORtestsONLY", "GITHUB_OUTPUT": str(output)}
            with (
                mock.patch.dict(os.environ, env),
                mock.patch.object(board, "GitHubClient", lambda token, agent: client),
                mock.patch("builtins.print"),
            ):
                self.assertEqual(read.main(), board.EXIT_BOARD)
            self.assertFalse(output.exists())


class SourceTests(unittest.TestCase):
    def test_the_read_script_has_no_mutation(self):
        source = Path(read.__file__).read_text(encoding="utf-8")
        self.assertNotIn("mutation", source)

    def test_board_and_repository_are_constants(self):
        self.assertEqual(board.PROJECT_NUMBER, 291)
        self.assertEqual(board.REPOSITORY_ID, 1172837287)


if __name__ == "__main__":
    unittest.main()
