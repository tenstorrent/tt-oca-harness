#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Write checked changes to org Project 291.

project-291-write.yml runs this script two times:
  --check   Before the token exists. Checks the input only, makes no request, and writes
            the output count=<number of changes>. A bad input stops the job here.
  --apply   With the token. Checks the input again in the same way, then writes.

The input comes from the agentic curator (an AI). Treat it as untrusted. It reaches this
script only through environment variables. The check is the real control:
- the input is one JSON list (strict JSON: no duplicate keys, no NaN), at most
  MAX_INPUT_BYTES bytes and at most MAX_CHANGES entries;
- each entry is an object with the keys "number", and optionally "field" and "value"
  (both or neither). No other key. So an entry cannot name a node id, a repository,
  a project or an owner;
- "number" is a whole number: an issue or pull request number of THIS repository;
- "field" is a field name of project.fields in .github/issue-taxonomy.yml, and "value"
  is one of the values listed there for that field (exact match);
- narrower than the taxonomy, as the curator text says: never the field "Target release"
  (DENIED_FIELDS), never "Curation state" = "Locked" (DENIED_VALUES). People set these;
- the same field of the same item gets one value only.
When one entry fails, the whole input is refused and nothing is written.

What --apply does, on Project 291 only (fixed in project_291_board.py):
- each number is read from this repository (by repository node id). A number that is not
  an OPEN issue or pull request of this repository is skipped, also an issue that was
  moved to another repository;
- an item whose "Curation state" on the board is "Locked" now is skipped. When the board
  has no field "Curation state" with the option "Locked" (for example after a rename),
  the run stops before any write (exit 7);
- an item that is not on the board is added, unless its timeline shows that a person
  removed it from Project 291, or it is on the board as archived;
- a field is set only when it is EMPTY on the board now (the item is read again right
  before each write), and only to an option that the board field has today. It never
  creates a field or an option, never changes a value that is set, never removes an item
  and never touches an archived item.
  Limit: the GitHub API has no write that is conditional on the current value. A value
  that a person or another client sets in the short time between that read and the write
  is overwritten. The script reads the item again just before each write to keep that
  time short. The sweep cannot do this: it shares
  the concurrency group of the write job.
- at most MAX_WRITES writes (adds plus field writes) per run; the rest waits for a
  later run.

Guard (same as the sweep): an add must answer with a NEW item; the first field write is
read back. If not, the run stops (exit 8).

Logs: totals only. Never an item number, a field value or input text.

Environment:
  PROJECT_291_CHANGES  The input `changes` of the workflow (a JSON list as text).
  PROJECT_291_PAYLOAD  The input `payload` of the workflow (the gh-aw envelope, a JSON
                       object). Used only when PROJECT_291_CHANGES is empty, or to check
                       that both say the same.
  GH_TOKEN             --apply only. Token with organization_projects write, and issues
                       and pull_requests read on this repository.
  GITHUB_OUTPUT        --check only. Set by the runner.

Exit codes: 0 done; 1 internal error; 2 bad setup or auth error; 3 rate limit;
4 network or server error; 5 GraphQL error or too many write errors; 6 the repository
or the board cannot be read; 7 the board is not the expected one; 8 guard; 9 the input
is refused.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import project_291_board as board

USER_AGENT = "tt-oca-harness-project-291-write"

MAX_INPUT_BYTES = 65_536
MAX_CHANGES = 150
MAX_WRITES = 200
MAX_NUMBER = 9_999_999
MAX_WRITE_ERRORS = 3
WRITE_INTERVAL_SECONDS = 1.0
READ_BACK_WAIT_SECONDS = 2.0
# An item that the add mutation returns must be newer than this, else it existed.
NEW_ITEM_TOLERANCE = timedelta(minutes=5)
ENTRY_KEYS = frozenset({"number", "field", "value"})
# Narrower than the taxonomy (curator text: "Never set Target release", "Skip Curation
# state = Locked"). A person sets these; the AI never does.
DENIED_FIELDS = frozenset({"Target release"})
DENIED_VALUES = frozenset({("Curation state", "Locked")})
LOCK_FIELD, LOCK_VALUE = "Curation state", "Locked"

GUARD_ADVICE = " No further write in this run. Tell OSPO (open an OSPO ticket)."


class Change(NamedTuple):
    number: int
    field: str | None
    value: str | None


# ---------------------------------------------------------------------------
# The input check (no network). Messages never repeat input text.
# ---------------------------------------------------------------------------


def refuse(reason: str):
    raise board.BoardStop(board.EXIT_INPUT, f"input refused: {reason}. Nothing was written.")


def _no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _no_constant(_name):
    raise ValueError("NaN or Infinity")


def strict_json(text: str, what: str):
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        refuse(f"{what} is not strict JSON")


def _list_from_text(text: str, what: str) -> list:
    value = strict_json(text, what)
    if not isinstance(value, list):
        refuse(f"{what} is not a JSON list")
    return value


def check_entries(raw: list, taxonomy: dict[str, list[str]]) -> list[Change]:
    if len(raw) > MAX_CHANGES:
        refuse(f"more than {MAX_CHANGES} changes")
    seen: dict[tuple[int, str | None], str | None] = {}
    result: list[Change] = []
    for index, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            refuse(f"entry {index} is not a JSON object")
        if not set(entry) <= ENTRY_KEYS or "number" not in entry:
            refuse(f'entry {index} must have "number" and no key other than "field" and "value"')
        number = entry["number"]
        if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= MAX_NUMBER:
            refuse(f"entry {index}: number is not an issue or pull request number")
        if ("field" in entry) != ("value" in entry):
            refuse(f'entry {index}: "field" and "value" come together or not at all')
        field = value = None
        if "field" in entry:
            field, value = entry["field"], entry["value"]
            if not isinstance(field, str) or field not in taxonomy:
                refuse(f"entry {index}: field is not a project field of .github/issue-taxonomy.yml")
            if not isinstance(value, str) or value not in taxonomy[field]:
                refuse(f"entry {index}: value is not a value of that field in the taxonomy")
            if field in DENIED_FIELDS or (field, value) in DENIED_VALUES:
                refuse(f"entry {index}: only a person sets this field or value")
        key = (number, field)
        if key in seen:
            if seen[key] != value:
                refuse(f"entry {index}: a second, different value for one field of one item")
            continue
        seen[key] = value
        result.append(Change(number, field, value))
    return result


def parse_input(changes_text: str | None, payload_text: str | None, taxonomy) -> list[Change]:
    """The checked changes. Empty inputs: no change. Any fault: BoardStop(EXIT_INPUT)."""
    changes_text = changes_text or ""
    payload_text = payload_text or ""
    for name, text in (("changes", changes_text), ("payload", payload_text)):
        if len(text.encode("utf-8")) > MAX_INPUT_BYTES:
            refuse(f"input {name} is longer than {MAX_INPUT_BYTES} bytes")
    from_changes = _list_from_text(changes_text, "input changes") if changes_text.strip() else None
    from_payload = None
    if payload_text.strip():
        envelope = strict_json(payload_text, "input payload")
        if not isinstance(envelope, dict):
            refuse("input payload is not a JSON object")
        if "changes" in envelope:
            value = envelope["changes"]
            if isinstance(value, str):
                from_payload = _list_from_text(value, "payload changes") if value.strip() else []
            elif isinstance(value, list):
                from_payload = value
            else:
                refuse("payload changes is not a JSON list")
    if from_changes is not None and from_payload is not None and from_changes != from_payload:
        refuse("input changes and payload changes differ")
    raw = from_changes if from_changes is not None else from_payload
    if raw is None:
        return []
    return check_entries(raw, taxonomy)


def group_by_number(changes: list[Change]) -> dict[int, list[Change]]:
    """Input order of first appearance. Field entries only; an entry without field asks
    only for the add."""
    groups: dict[int, list[Change]] = {}
    for change in changes:
        groups.setdefault(change.number, [])
        if change.field is not None:
            groups[change.number].append(change)
    return groups


# ---------------------------------------------------------------------------
# Board state of one item. Copies of the sweep's rules.
# ---------------------------------------------------------------------------


def _connection_ok(value, need_nodes: bool = True) -> bool:
    if not isinstance(value, dict) or board.count_of(value.get("totalCount")) is None:
        return False
    return not need_nodes or isinstance(value.get("nodes"), list)


def _field_values_ok(item: dict) -> bool:
    values = item.get("fieldValues")
    return (
        isinstance(values, dict)
        and isinstance(values.get("nodes"), list)
        and isinstance(values.get("pageInfo"), dict)
        and all(node is None or isinstance(node, dict) for node in values["nodes"])
    )


def target_shape_ok(target, number: int) -> bool:
    """True when an issue or pull request answer has every part the write reads."""
    if not isinstance(target, dict):
        return False
    if not isinstance(target.get("id"), str) or target.get("number") != number:
        return False
    if not isinstance(target.get("state"), str):
        return False
    if board.count_of((target.get("repository") or {}).get("databaseId")) is None:
        return False
    for key in ("removed", "projectItems"):
        if not _connection_ok(target.get(key)):
            return False
    for node in target["projectItems"]["nodes"]:
        if node is None:
            continue  # board_state answers "unknown" for it
        if not isinstance(node, dict) or not isinstance(node.get("isArchived"), bool):
            return False
        if not _field_values_ok(node):
            return False
    return True


def item_shape_ok(item) -> bool:
    """True when a board item answer has every part the write step reads."""
    return (
        isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and isinstance(item.get("isArchived"), bool)
        and isinstance(item.get("project"), dict)
        and _field_values_ok(item)
    )


def removed_from_board(target: dict) -> bool:
    """True when the timeline shows a removal from Project 291, or cannot rule one out."""
    removed = target.get("removed")
    if not _connection_ok(removed):
        return True
    nodes = removed["nodes"]
    if removed["totalCount"] > len(nodes):
        return True
    for node in nodes:
        project = (node or {}).get("project")
        if not isinstance(project, dict) or project.get("id") == board.PROJECT_ID:
            return True
    return False


def board_state(target: dict) -> tuple[str, dict | None]:
    """("none" | "found" | "archived" | "unknown", item)."""
    items = target.get("projectItems")
    if not _connection_ok(items):
        return "unknown", None
    nodes = items["nodes"]
    if items["totalCount"] > len(nodes):
        return "unknown", None
    for node in nodes:
        if not isinstance(node, dict):
            return "unknown", None
        project = node.get("project")
        if not isinstance(project, dict) or not isinstance(project.get("id"), str):
            return "unknown", None
        if project["id"] == board.PROJECT_ID:
            if node.get("isArchived"):
                return "archived", node
            if ((node.get("fieldValues") or {}).get("pageInfo") or {}).get("hasNextPage"):
                return "unknown", None
            return "found", node
    return "none", None


def current_options(item: dict) -> dict[str, str]:
    """Single-select values on a board item: field id -> option id."""
    found = {}
    for value in (item.get("fieldValues") or {}).get("nodes") or []:
        if not value:
            continue
        field_id = (value.get("field") or {}).get("id")
        if field_id and value.get("optionId"):
            found[field_id] = value["optionId"]
    return found


# ---------------------------------------------------------------------------
# Queries. Only two mutations exist in this file: add an item, set a single-select value.
# ---------------------------------------------------------------------------

_TARGET_PARTS = """
          id
          number
          state
          repository { databaseId }
          removed: timelineItems(itemTypes: [REMOVED_FROM_PROJECT_V2_EVENT], first: 20) {
            totalCount
            nodes { ... on RemovedFromProjectV2Event { project { id } } }
          }
          projectItems(first: 20, includeArchived: true) {
            totalCount
            nodes {
              id
              isArchived
              project { id }
              fieldValues(first: 50) {
                pageInfo { hasNextPage }
                nodes {
                  ... on ProjectV2ItemFieldSingleSelectValue {
                    optionId
                    field { ... on ProjectV2SingleSelectField { id } }
                  }
                }
              }
            }
          }
"""

RESOLVE_QUERY = (
    """
query($repo: ID!, $number: Int!) {
  node(id: $repo) {
    ... on Repository {
      databaseId
      issueOrPullRequest(number: $number) {
        ... on Issue {"""
    + _TARGET_PARTS
    + """        }
        ... on PullRequest {"""
    + _TARGET_PARTS
    + """        }
      }
    }
  }
  rateLimit { remaining resetAt }
}
"""
)

ITEM_QUERY = """
query($item: ID!) {
  node(id: $item) {
    ... on ProjectV2Item {
      id
      isArchived
      project { id }
      fieldValues(first: 50) {
        pageInfo { hasNextPage }
        nodes {
          ... on ProjectV2ItemFieldSingleSelectValue {
            optionId
            field { ... on ProjectV2SingleSelectField { id } }
          }
        }
      }
    }
  }
}
"""

ADD_MUTATION = """
mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) {
    item { id createdAt isArchived project { id } }
  }
}
"""

SET_MUTATION = """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {projectId: $project, itemId: $item, fieldId: $field,
                                        value: {singleSelectOptionId: $option}}) {
    projectV2Item { id }
  }
}
"""


def resolve(client, number: int) -> dict | None:
    """The issue or pull request `number` of this repository, or None when there is none."""
    data = client.post(RESOLVE_QUERY, {"repo": board.REPOSITORY_NODE_ID, "number": number})
    errors = data.get("errors")
    if errors and not (isinstance(errors, list) and all(number_not_found(err) for err in errors)):
        board.stop_on_errors(data, "reading an item of this repository")
    node = (data.get("data") or {}).get("node")
    if not node:
        raise board.BoardStop(
            board.EXIT_UNREADABLE, "this repository cannot be read with this token"
        )
    if node.get("databaseId") != board.REPOSITORY_ID:
        raise board.BoardStop(board.EXIT_UNREADABLE, "the repository answer does not match its id")
    board.check_rate(data)
    target = node.get("issueOrPullRequest")
    if target is None:
        return None  # no issue or pull request of this repository has this number
    if not target_shape_ok(target, number):
        raise board.BoardStop(
            board.EXIT_GRAPHQL, "an item answer lacks the expected structure; stopped"
        )
    return target


def number_not_found(err) -> bool:
    """The one error that means "this repository has no issue or pull request with it"."""
    return (
        isinstance(err, dict)
        and err.get("type") == "NOT_FOUND"
        and err.get("path") == ["node", "issueOrPullRequest"]
    )


def read_item(client, item_id: str) -> dict:
    data = client.post(ITEM_QUERY, {"item": item_id})
    board.stop_on_errors(data, "reading a board item")
    node = (data.get("data") or {}).get("node")
    if not node:
        raise board.BoardStop(board.EXIT_GRAPHQL, "a board item cannot be read")
    if not item_shape_ok(node):
        raise board.BoardStop(
            board.EXIT_GRAPHQL, "a board item answer lacks the expected structure; stopped"
        )
    return node


def write(client, query: str, variables: dict) -> tuple[dict | None, str | None]:
    """(data, None) on success; (None, error types) for a write error that is skipped."""
    data = client.post(query, variables, retry_server_errors=False)
    errors = data.get("errors")
    if errors:
        if not isinstance(errors, list):
            errors = [errors]
        if board.is_rate_limited(errors):
            raise board.BoardStop(
                board.EXIT_RATE_LIMIT, "GraphQL RATE_LIMITED on a write. Stopped."
            )
        return None, board.error_summary(errors)
    return data.get("data") or {}, None


# ---------------------------------------------------------------------------
# The run.
# ---------------------------------------------------------------------------


LOCK_MISSING = (
    'the board has no single-select field "Curation state" with the option "Locked", so a'
    " Locked item cannot be seen. No write was made. Tell OSPO (open an OSPO ticket)."
)


def check_lock_field(catalog: dict[str, dict]) -> None:
    """Fail closed: without the Locked option on the board, no write at all."""
    field = catalog.get(LOCK_FIELD)
    if not field or not field["options"].get(LOCK_VALUE):
        raise board.BoardStop(board.EXIT_BOARD, LOCK_MISSING)


def locked(item: dict, catalog: dict[str, dict]) -> bool:
    """True when the board item has "Curation state" = "Locked" now."""
    check_lock_field(catalog)
    field = catalog[LOCK_FIELD]
    return current_options(item).get(field["id"]) == field["options"][LOCK_VALUE]


COUNTERS = (
    "items",
    "items_added",
    "items_on_board",
    "items_not_found",
    "items_other_repository",
    "items_not_open",
    "items_locked",
    "items_archived",
    "items_removed_by_person",
    "items_unknown_state",
    "fields_set",
    "fields_already_set",
    "fields_not_on_board",
    "fields_skipped",
    "errors",
    "writes",
    "left_for_next_run",
)


def run(client, changes: list[Change], taxonomy, out=print, sleep=None, now=None, cap=MAX_WRITES):
    sleep = sleep or time.sleep
    clock = now or (lambda: datetime.now(timezone.utc))
    tally = dict.fromkeys(COUNTERS, 0)
    groups = group_by_number(changes)
    tally["items"] = len(groups)
    checked = {"first_set": False}
    code = board.EXIT_OK

    def pause() -> None:
        if tally["writes"]:
            sleep(WRITE_INTERVAL_SECONDS)

    def write_error(error: str) -> None:
        tally["errors"] += 1
        out(f"Write error {tally['errors']} of at most {MAX_WRITE_ERRORS}: {error}")
        if tally["errors"] >= MAX_WRITE_ERRORS:
            raise board.BoardStop(
                board.EXIT_GRAPHQL,
                f"{MAX_WRITE_ERRORS} write errors in this run; stopped. The work before them is done.",
            )

    def add(target: dict) -> str | None:
        pause()
        tally["writes"] += 1
        started = clock()
        data, error = write(
            client, ADD_MUTATION, {"project": board.PROJECT_ID, "content": target["id"]}
        )
        if error:
            write_error(error)
            return None
        item = (data.get("addProjectV2ItemById") or {}).get("item") or {}
        if (item.get("project") or {}).get("id") != board.PROJECT_ID or not item.get("id"):
            raise board.BoardStop(
                board.EXIT_GUARD,
                "GUARD: the add answer is not an item of Project 291." + GUARD_ADVICE,
            )
        created = board.parse_time(item.get("createdAt"))
        if created is None or created < started - NEW_ITEM_TOLERANCE or item.get("isArchived"):
            raise board.BoardStop(
                board.EXIT_GUARD,
                "GUARD: the board already held an item that this run read as missing, so the reads"
                " of this run cannot be trusted." + GUARD_ADVICE,
            )
        tally["items_added"] += 1
        return item["id"]

    def set_field(item_id: str, field: dict, option_id: str) -> bool:
        """False after a write error (the rest of that item is skipped)."""
        pause()
        fresh = read_item(client, item_id)
        if (fresh.get("project") or {}).get("id") != board.PROJECT_ID:
            raise board.BoardStop(
                board.EXIT_GUARD, "GUARD: a board item belongs to another project." + GUARD_ADVICE
            )
        if (
            fresh["isArchived"]
            or fresh["fieldValues"]["pageInfo"].get("hasNextPage")
            or locked(fresh, catalog)
        ):
            tally["fields_skipped"] += 1  # archived, not fully readable, or Locked meanwhile
            return True
        if current_options(fresh).get(field["id"]):
            tally["fields_already_set"] += 1
            return True
        tally["writes"] += 1
        variables = {
            "project": board.PROJECT_ID,
            "item": item_id,
            "field": field["id"],
            "option": option_id,
        }
        data, error = write(client, SET_MUTATION, variables)
        if error:
            write_error(error)
            return False
        answer = (data.get("updateProjectV2ItemFieldValue") or {}).get("projectV2Item")
        if not isinstance(answer, dict) or not answer.get("id"):
            raise board.BoardStop(
                board.EXIT_GRAPHQL, "a write answer lacks the expected structure; stopped"
            )
        tally["fields_set"] += 1
        if not checked["first_set"]:
            sleep(READ_BACK_WAIT_SECONDS)
            try:
                back = read_item(client, item_id)
            except board.BoardStop:
                raise board.BoardStop(
                    board.EXIT_GUARD,
                    "GUARD: the first field write of this run cannot be read back." + GUARD_ADVICE,
                )
            if current_options(back).get(field["id"]) != option_id:
                raise board.BoardStop(
                    board.EXIT_GUARD,
                    "GUARD: the board does not show the first field value this run wrote."
                    + GUARD_ADVICE,
                )
            checked["first_set"] = True
        return True

    try:
        catalog = board.read_catalog(client, set(taxonomy)) if groups else {}
        if groups:
            check_lock_field(catalog)  # before any read of an item and any write
        for number, entries in groups.items():
            wanted = []
            for change in entries:
                field = catalog.get(change.field)
                if not field or change.value not in field["options"]:
                    tally["fields_not_on_board"] += 1  # never create a field or an option
                    continue
                wanted.append((field, field["options"][change.value]))
            if tally["writes"] >= cap:
                tally["left_for_next_run"] += 1  # items not worked on, for a later run
                continue
            target = resolve(client, number)
            if target is None:
                tally["items_not_found"] += 1
                continue
            if target["repository"]["databaseId"] != board.REPOSITORY_ID:
                tally["items_other_repository"] += 1  # moved to another repository
                continue
            if target["state"] != "OPEN":
                tally["items_not_open"] += 1  # closed or merged: the curator skips it
                continue
            state, item = board_state(target)
            if state == "unknown":
                tally["items_unknown_state"] += 1
                continue
            if state == "archived":
                tally["items_archived"] += 1
                continue
            if state == "none":
                if removed_from_board(target):
                    tally["items_removed_by_person"] += 1
                    continue
                item_id = add(target)
                if item_id is None:
                    continue
            elif locked(item, catalog):
                tally["items_locked"] += 1
                continue
            else:
                tally["items_on_board"] += 1
                item_id = item["id"]
            for field, option_id in wanted:
                if tally["writes"] >= cap:
                    tally["left_for_next_run"] += 1
                    break
                if not set_field(item_id, field, option_id):
                    break
    except board.BoardStop as stop:
        out(f"STOP: {stop.message}")
        code = stop.code
    out(
        "SUMMARY "
        + " ".join([f"exit={code}", f"cap={cap}"] + [f"{k}={tally[k]}" for k in COUNTERS])
    )
    return code


# ---------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    def out(line: str) -> None:
        print(line, flush=True)

    if len(argv) != 1 or argv[0] not in ("--check", "--apply"):
        out("STOP: use --check or --apply")
        return board.EXIT_SETUP
    try:
        taxonomy = board.load_taxonomy()
        changes = parse_input(
            os.environ.get("PROJECT_291_CHANGES"), os.environ.get("PROJECT_291_PAYLOAD"), taxonomy
        )
        numbers = len({change.number for change in changes})
        if argv[0] == "--check":
            output = os.environ.get("GITHUB_OUTPUT", "")
            if not output:
                out("STOP: GITHUB_OUTPUT is not set")
                return board.EXIT_SETUP
            board.write_output(output, "count", str(len(changes)))
            out(f"CHECK passed: changes={len(changes)} items={numbers}")
            return board.EXIT_OK
        token = os.environ.get("GH_TOKEN", "")
        if not token:
            out("STOP: GH_TOKEN is empty")
            return board.EXIT_SETUP
        return run(board.GitHubClient(token, USER_AGENT), changes, taxonomy, out=out)
    except board.BoardStop as stop:
        out(f"STOP: {stop.message}")
        return stop.code
    except Exception as err:  # noqa: BLE001 - never print a traceback (it can hold input text)
        out(f"STOP: internal error {type(err).__name__}")
        return board.EXIT_INTERNAL


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
