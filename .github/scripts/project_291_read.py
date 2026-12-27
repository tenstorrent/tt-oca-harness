#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Read org Project 291 and give the board state as plain text to the job output `board`.

project-291-read.yml runs this script. The agentic curator puts the text into its prompt.

What it reads, with a read-only token:
- every item of Project 291 (also archived ones): item type, issue or pull request
  number, state, repository id, and the values of the single-select fields that
  .github/issue-taxonomy.yml names (project.fields);
- the open issues and the open pull requests of this repository, with the timeline
  events "removed from a project".

What it passes on: by default ONLY open issues and open pull requests of this
repository (tenstorrent/tt-oca-harness). Items of other repositories are never passed
on, and the log shows no count of them. The one switch that widens this is PASS_ON_ALL_BOARD_ITEMS below.
The text holds numbers, the item type and board field values only: no title, no body,
no login, no repository name, no URL.

The text becomes part of the agent prompt. The curator prints its prompt to the run log
and uploads it as an artifact, and this repository is public. So all text that this
script passes on is public.

Size: the text is at most MAX_OUTPUT_BYTES. When the full text is longer, the script
leaves out the oldest entries with an empty field first, says so in the last line, and
the log shows cut=<count>. A left-out entry is listed only by a later run whose text is
short enough, for example after listed items have all fields set or are closed. Until
then the oldest entries stay out.

Logs: totals only. Never a number, a field value or a repository name.

Environment:
  GH_TOKEN      Token with organization_projects read, and issues and pull_requests
                read on this repository.
  GITHUB_OUTPUT Set by the runner. The script appends the output `board`.

Exit codes: 0 done; 1 internal error; 2 bad setup or auth error; 3 rate limit;
4 network or server error; 5 GraphQL error or unexpected answer; 6 the repository or
the board cannot be read; 7 the board is not the expected one.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone

import project_291_board as board

# THE SWITCH (open point, not decided). False: pass on only the open issues and open pull
# requests of this repository. True: also pass on the open items of the other repositories
# on Project 291 that this token can read, as "repository_id=<id>". With True, their
# numbers and field values become public (run log, step summary and artifacts of the
# curator). Change it only after an OSPO decision.
PASS_ON_ALL_BOARD_ITEMS = False

# The job output goes into the prompt through an environment variable of a gh-aw step.
# Linux allows about 128 KiB for one variable; the job output limit is 1 MB. 60,000 bytes
# keeps a wide margin and is about 15,000 tokens of prompt.
MAX_OUTPUT_BYTES = 60_000

USER_AGENT = "tt-oca-harness-project-291-read"
PAGE_SIZE = 100
MAX_PAGES = 100  # 10,000 board items, and 10,000 open issues or pull requests
MAX_VALUE_CHARS = 40
TYPE_WORD = {"ISSUE": "issue", "PULL_REQUEST": "pr"}
LOG_KEYS = frozenset(
    {
        "own_on_board",
        "own_closed_on_board",
        "open_items",
        "archived",
        "not_on_board",
        "removed_by_person",
    }
)

BOARD_QUERY = """
query($project: ID!, $cursor: String, $first: Int!) {
  node(id: $project) {
    ... on ProjectV2 {
      number
      items(first: $first, after: $cursor, archivedStates: [ARCHIVED, NOT_ARCHIVED]) {
        pageInfo { hasNextPage endCursor }
        nodes {
          isArchived
          type
          content {
            ... on Issue { number state repository { databaseId } }
            ... on PullRequest { number state repository { databaseId } }
          }
          fieldValues(first: 50) {
            pageInfo { hasNextPage }
            nodes {
              ... on ProjectV2ItemFieldSingleSelectValue {
                name
                field { ... on ProjectV2SingleSelectField { name } }
              }
            }
          }
        }
      }
    }
  }
  rateLimit { remaining resetAt }
}
"""

_OPEN_TEMPLATE = """
query($repo: ID!, $cursor: String, $first: Int!) {
  node(id: $repo) {
    ... on Repository {
      databaseId
      list: CONNECTION(states: [OPEN], first: $first, after: $cursor,
                       orderBy: {field: CREATED_AT, direction: ASC}) {
        pageInfo { hasNextPage endCursor }
        nodes {
          number
          removed: timelineItems(itemTypes: [REMOVED_FROM_PROJECT_V2_EVENT], first: 20) {
            totalCount
            nodes { ... on RemovedFromProjectV2Event { project { id } } }
          }
        }
      }
    }
  }
  rateLimit { remaining resetAt }
}
"""
OPEN_ISSUES_QUERY = _OPEN_TEMPLATE.replace("CONNECTION", "issues")
OPEN_PULLS_QUERY = _OPEN_TEMPLATE.replace("CONNECTION", "pullRequests")

CONTROL = re.compile(r"[\x00-\x1f\x7f|]")


# ---------------------------------------------------------------------------
# Pure logic (unit tested).
# ---------------------------------------------------------------------------


def clean_value(value) -> str:
    """A board value as one short line. Empty or not a string: '-'."""
    if not isinstance(value, str):
        return "-"
    text = " ".join(CONTROL.sub(" ", value).split())[:MAX_VALUE_CHARS]
    return text or "-"


def removed_from_board(removed) -> bool:
    """True when the timeline shows a removal from Project 291, or cannot rule one out.
    Same rule as the sweep."""
    if not isinstance(removed, dict) or board.count_of(removed.get("totalCount")) is None:
        return True
    nodes = removed.get("nodes")
    if not isinstance(nodes, list) or removed["totalCount"] > len(nodes):
        return True
    for node in nodes:
        project = node.get("project") if isinstance(node, dict) else None
        if not isinstance(project, dict) or project.get("id") == board.PROJECT_ID:
            return True
    return False


def item_values(item: dict, field_names: list[str]) -> dict[str, str]:
    """Single-select values of a board item, for the taxonomy field names only."""
    values: dict[str, str] = {}
    for node in (item.get("fieldValues") or {}).get("nodes") or []:
        if not isinstance(node, dict):
            continue
        name = (node.get("field") or {}).get("name")
        if name in field_names and name not in values:
            values[name] = clean_value(node.get("name"))
    return values


def classify(items: list[dict], open_issues: dict, open_pulls: dict, field_names: list[str]):
    """
    items: board items. open_issues / open_pulls: number -> removed-from-board flag.
    Returns (state, counts). state holds the rows that may be passed on.
    """
    counts = {
        "board_items": len(items),
        "own_on_board": 0,
        "own_closed_on_board": 0,
        "other_items": 0,
        "other_passed": 0,
    }
    open_kind = {n: "issue" for n in open_issues}
    open_kind.update({n: "pr" for n in open_pulls})
    on_board: dict[int, dict] = {}
    archived: set[int] = set()
    other_rows: list[tuple[int, int, str, dict]] = []
    for item in items:
        content = item.get("content")
        kind = TYPE_WORD.get(item.get("type"))
        if not isinstance(content, dict) or kind is None:
            counts["other_items"] += 1  # draft, redacted or unreadable
            continue
        repo = (content.get("repository") or {}).get("databaseId")
        number = board.count_of(content.get("number"))
        if number is None:
            counts["other_items"] += 1
            continue
        if repo != board.REPOSITORY_ID:
            counts["other_items"] += 1
            if (
                PASS_ON_ALL_BOARD_ITEMS
                and isinstance(repo, int)
                and content.get("state") == "OPEN"
                and not item.get("isArchived")
            ):
                counts["other_passed"] += 1
                other_rows.append((repo, number, kind, item_values(item, field_names)))
            continue
        if open_kind.get(number) != kind:
            counts["own_closed_on_board"] += 1  # closed or merged: the curator skips it
            continue
        if number in on_board or number in archived:
            continue  # the same item twice: keep the first
        counts["own_on_board"] += 1
        if item.get("isArchived"):
            archived.add(number)
        else:
            on_board[number] = item_values(item, field_names)
    missing = sorted(
        (n for n in open_kind if n not in on_board and n not in archived), reverse=True
    )
    removed = {**open_issues, **open_pulls}
    state = {
        "open_total": len(open_kind),
        "kind": open_kind,
        "on_board": on_board,
        "archived": sorted(archived, reverse=True),
        "add": [n for n in missing if not removed[n]],
        "removed": [n for n in missing if removed[n]],
        "other_rows": sorted(other_rows, key=lambda r: (r[0], -r[1])),
    }
    return state, counts


def row(prefix: str, values: dict[str, str], field_names: list[str]) -> str:
    return prefix + " | " + " | ".join(values.get(name, "-") for name in field_names)


def render(state: dict, field_names: list[str], read_at: datetime, limit: int | None = None):
    """(text, cut). The text is at most `limit` bytes (UTF-8); default MAX_OUTPUT_BYTES."""
    limit = MAX_OUTPUT_BYTES if limit is None else limit
    kind = state["kind"]
    incomplete = []
    complete = []
    for number in sorted(state["on_board"], reverse=True):
        values = state["on_board"][number]
        if all(values.get(name, "-") != "-" for name in field_names):
            complete.append(row(f"#{number} {kind[number]}", values, field_names))
        else:
            incomplete.append(row(f"#{number} {kind[number]}", values, field_names))
    other = [
        row(f"repository_id={repo} #{number} {word}", values, field_names)
        for repo, number, word, values in state["other_rows"]
    ]
    scope = (
        "open issues and open pull requests of tenstorrent/tt-oca-harness, and the open items"
        " of other repositories that this token can read"
        if PASS_ON_ALL_BOARD_ITEMS
        else "open issues and open pull requests of tenstorrent/tt-oca-harness only"
    )
    head = [
        f"Project 291 board state, read at {board.iso(read_at)} by project-291-read.yml.",
        f"Scope: {scope}.",
        f"Open items: {state['open_total']}. On the board: {len(state['on_board'])}."
        f" Archived on the board: {len(state['archived'])}."
        f" Not on the board: {len(state['add']) + len(state['removed'])}.",
        "Row form: #<number> <issue|pr> | " + " | ".join(field_names) + '. "-" means empty.',
    ]
    # (title, entries, separator). Each list is newest first. Rows are cut from the end.
    sections = [
        ("Not on the board", [f"#{n} {kind[n]}" for n in state["add"]], ", "),
        (
            "Not on the board; a person removed them from it, so the write workflow does not"
            " add them again",
            [f"#{n} {kind[n]}" for n in state["removed"]],
            ", ",
        ),
        ("On the board, at least one field empty", incomplete, "\n"),
        ("On the board, every field set", complete, "\n"),
        (
            "On the board but archived; the write workflow leaves them alone",
            [f"#{n}" for n in state["archived"]],
            " ",
        ),
    ]
    cut_order = [2, 3, 4, 1, 0]
    if PASS_ON_ALL_BOARD_ITEMS:
        sections.insert(3, ("Open items of other repositories on the board", other, "\n"))
        cut_order = [3, 2, 4, 5, 1, 0]
    partial: set[int] = set()

    def build(cut: int) -> str:
        lines = list(head)
        for index, (title, entries, sep) in enumerate(sections):
            shown = f"{title}; partial list" if index in partial else title
            lines.append("")
            lines.append(f"{shown} ({len(entries)} listed):")
            lines.append(sep.join(entries) if entries else "none")
        if cut:
            lines.append("")
            lines.append(
                f"Size limit: {cut} more entries (the oldest) are not listed. A later run"
                " lists them when its text is short enough."
            )
        return "\n".join(lines)

    cut = 0
    text = build(cut)
    for index in cut_order:
        entries = sections[index][1]
        while entries and len(text.encode("utf-8")) > limit:
            entries.pop()
            cut += 1
            partial.add(index)
            text = build(cut)
    if len(text.encode("utf-8")) > limit:
        raise board.BoardStop(board.EXIT_INTERNAL, "the board text does not fit the size limit")
    return text, cut


# ---------------------------------------------------------------------------
# Reads.
# ---------------------------------------------------------------------------


def _next_cursor(page: dict, cursor: str | None, what: str) -> str:
    next_cursor = page.get("endCursor")
    if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
        raise board.BoardStop(board.EXIT_GRAPHQL, f"{what}: paging error; stopped")
    return next_cursor


def read_board(client) -> list[dict]:
    items: list[dict] = []
    cursor = None
    for _ in range(MAX_PAGES):
        data = client.post(
            BOARD_QUERY, {"project": board.PROJECT_ID, "cursor": cursor, "first": PAGE_SIZE}
        )
        board.stop_on_errors(data, "reading the board items")
        node = (data.get("data") or {}).get("node")
        board.check_board_number(node)
        connection = node.get("items")
        if (
            not isinstance(connection, dict)
            or not isinstance(connection.get("nodes"), list)
            or not isinstance(connection.get("pageInfo"), dict)
            or not isinstance(connection["pageInfo"].get("hasNextPage"), bool)
        ):
            raise board.BoardStop(
                board.EXIT_GRAPHQL, "the board items answer lacks the expected structure; stopped"
            )
        for item in connection["nodes"]:
            if not isinstance(item, dict):
                raise board.BoardStop(
                    board.EXIT_GRAPHQL, "a board item answer lacks the expected structure; stopped"
                )
            values = item.get("fieldValues")
            if not isinstance(values, dict) or not isinstance(values.get("pageInfo"), dict):
                raise board.BoardStop(
                    board.EXIT_GRAPHQL, "a board item answer lacks the expected structure; stopped"
                )
            if values["pageInfo"].get("hasNextPage"):
                raise board.BoardStop(
                    board.EXIT_BOARD, "a board item has more than 50 field values; stopped"
                )
            items.append(item)
        board.check_rate(data)
        if not connection["pageInfo"]["hasNextPage"]:
            return items
        cursor = _next_cursor(connection["pageInfo"], cursor, "the board items")
    raise board.BoardStop(
        board.EXIT_BOARD, f"the board has more than {MAX_PAGES * PAGE_SIZE} items; stopped"
    )


def read_open(client, query: str, what: str) -> dict[int, bool]:
    """number -> removed-from-board flag, for the open issues or pull requests of this repository."""
    found: dict[int, bool] = {}
    cursor = None
    for _ in range(MAX_PAGES):
        data = client.post(
            query, {"repo": board.REPOSITORY_NODE_ID, "cursor": cursor, "first": PAGE_SIZE}
        )
        board.stop_on_errors(data, f"reading the open {what}")
        node = (data.get("data") or {}).get("node")
        if not node:
            raise board.BoardStop(
                board.EXIT_UNREADABLE, f"the open {what} cannot be read with this token"
            )
        if node.get("databaseId") != board.REPOSITORY_ID:
            raise board.BoardStop(
                board.EXIT_UNREADABLE, f"the open {what}: the answer does not match its id"
            )
        connection = node.get("list")
        if (
            not isinstance(connection, dict)
            or not isinstance(connection.get("nodes"), list)
            or not isinstance(connection.get("pageInfo"), dict)
            or not isinstance(connection["pageInfo"].get("hasNextPage"), bool)
        ):
            raise board.BoardStop(
                board.EXIT_GRAPHQL,
                f"the open {what}: an answer lacks the expected structure; stopped",
            )
        for entry in connection["nodes"]:
            number = (
                board.count_of((entry or {}).get("number")) if isinstance(entry, dict) else None
            )
            if number is None:
                raise board.BoardStop(
                    board.EXIT_GRAPHQL,
                    f"the open {what}: an answer lacks the expected structure; stopped",
                )
            found[number] = removed_from_board(entry.get("removed"))
        board.check_rate(data)
        if not connection["pageInfo"]["hasNextPage"]:
            return found
        cursor = _next_cursor(connection["pageInfo"], cursor, f"the open {what}")
    raise board.BoardStop(
        board.EXIT_GRAPHQL, f"more than {MAX_PAGES * PAGE_SIZE} open {what}; stopped"
    )


def run(client, field_names: list[str], out=print, now=None):
    """(exit code, text or None). Prints totals only."""
    clock = now or (lambda: datetime.now(timezone.utc))
    counts: dict[str, int] = {}
    text = None
    cut = 0
    code = board.EXIT_OK
    try:
        read_at = clock()
        items = read_board(client)  # checks the board id and number on each page
        open_issues = read_open(client, OPEN_ISSUES_QUERY, "issues")
        open_pulls = read_open(client, OPEN_PULLS_QUERY, "pull requests")
        overlap = set(open_issues) & set(open_pulls)
        if overlap:
            raise board.BoardStop(
                board.EXIT_GRAPHQL, "an issue and a pull request have the same number; stopped"
            )
        state, counts = classify(items, open_issues, open_pulls, field_names)
        text, cut = render(state, field_names, read_at)
        counts.update(
            {
                "open_items": state["open_total"],
                "archived": len(state["archived"]),
                "not_on_board": len(state["add"]),
                "removed_by_person": len(state["removed"]),
            }
        )
    except board.BoardStop as stop:
        out(f"STOP: {stop.message}")
        code = stop.code
        text = None
    size = len(text.encode("utf-8")) if text is not None else 0
    # Counts of this repository only. No count of items of other repositories, and no
    # total of the board, from which that count would follow.
    shown = sorted(key for key in counts if key in LOG_KEYS)
    parts = [f"exit={code}"] + [f"{key}={counts[key]}" for key in shown]
    parts += [f"bytes={size}", f"limit={MAX_OUTPUT_BYTES}", f"cut={cut}"]
    out("SUMMARY " + " ".join(parts))
    if cut:
        out(
            f"::warning::the board text is longer than {MAX_OUTPUT_BYTES} bytes; {cut} entries were left out"
        )
    return code, text


def main() -> int:
    def out(line: str) -> None:
        print(line, flush=True)

    token = os.environ.get("GH_TOKEN", "")
    output = os.environ.get("GITHUB_OUTPUT", "")
    if not token:
        out("STOP: GH_TOKEN is empty")
        return board.EXIT_SETUP
    if not output:
        out("STOP: GITHUB_OUTPUT is not set")
        return board.EXIT_SETUP
    try:
        field_names = list(board.load_taxonomy())
        code, text = run(board.GitHubClient(token, USER_AGENT), field_names, out=out)
        if code == board.EXIT_OK and text is not None:
            board.write_output(output, "board", text)
        return code
    except board.BoardStop as stop:
        out(f"STOP: {stop.message}")
        return stop.code
    except Exception as err:  # noqa: BLE001 - never print a traceback (it can hold item data)
        out(f"STOP: internal error {type(err).__name__}")
        return board.EXIT_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
