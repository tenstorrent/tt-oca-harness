#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared code of project_291_read.py and project_291_write.py.

Project 291 of the organization and this repository are fixed here, by node id and
number. No input, variable or payload can change them.

This file imports nothing from project_291_sweep.py, so that the sweep can be removed
without a change here. Some parts are copies of the sweep; they say so.

Logs: this repository is public, so its run logs are public. Error messages hold only an
HTTP status code, GraphQL error type names and fixed text: never GitHub's message text, a
URL, a query, variables or an answer body. The token is only sent in the Authorization
header and is never printed.
"""

from __future__ import annotations

import http.client
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

GRAPHQL_URL = "https://api.github.com/graphql"

# Org Project 291 (tenstorrent). Each script checks that this id answers with this number.
PROJECT_ID = "PVT_kwDOA9MHEM4BQ_VB"
PROJECT_NUMBER = 291

# tenstorrent/tt-oca-harness (public), by id and node id. Ids also survive a rename.
REPOSITORY_ID = 1172837287
REPOSITORY_NODE_ID = "R_kgDORegTpw"

TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "issue-taxonomy.yml"

MIN_RATE_REMAINING = 500
HTTP_TIMEOUT_SECONDS = 60
SERVER_RETRY_WAITS = (5, 15)

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_SETUP = 2
EXIT_RATE_LIMIT = 3
EXIT_SERVER = 4
EXIT_GRAPHQL = 5
EXIT_UNREADABLE = 6
EXIT_BOARD = 7
EXIT_GUARD = 8
EXIT_INPUT = 9


class BoardStop(Exception):
    """Stop the run with an exit code. The message never holds item data or input text."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def parse_time(text: str | None) -> datetime | None:
    if not text:
        return None
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def count_of(value) -> int | None:
    """An int, else None. bool is not a count."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


# ---------------------------------------------------------------------------
# The taxonomy file. Copy of project_291_sweep.taxonomy_fields (same rules as
# ingest_github._taxonomy_from_simple_yaml). PyYAML is not on the runner by default.
# ---------------------------------------------------------------------------


def taxonomy_fields(path: Path = TAXONOMY_PATH) -> dict[str, list[str]]:
    """project.fields of .github/issue-taxonomy.yml: field name -> allowed values, in order."""
    text = path.read_text(encoding="utf-8")
    fields: dict[str, list[str]] = {}
    current: str | None = None
    in_fields = False
    in_pool = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("  reviewer_pool:"):
            in_pool = True
            in_fields = False
            continue
        if in_pool:
            if line.startswith("    - "):
                continue
            if line and not line.startswith("    "):
                in_pool = False
        if line.startswith("  fields:"):
            in_fields = True
            continue
        if in_fields and line and not line.startswith(" "):
            in_fields = False
            current = None
            continue
        if (
            in_fields
            and line.startswith("    ")
            and not line.startswith("      ")
            and line.endswith(":")
        ):
            current = line.strip()[:-1]
            fields[current] = []
            continue
        if in_fields and current and line.startswith("      - "):
            fields[current].append(line[len("      - ") :].strip())
    return fields


def load_taxonomy(path: Path = TAXONOMY_PATH) -> dict[str, list[str]]:
    try:
        fields = taxonomy_fields(path)
    except OSError:
        raise BoardStop(EXIT_SETUP, ".github/issue-taxonomy.yml cannot be read")
    if not fields or not all(fields.values()):
        raise BoardStop(EXIT_SETUP, ".github/issue-taxonomy.yml has no usable project.fields list")
    return fields


# ---------------------------------------------------------------------------
# Answers and errors. Copies of the sweep's rules.
# ---------------------------------------------------------------------------

ERROR_TYPE = re.compile(r"^[A-Z][A-Z_]{0,39}$")


def error_summary(errors: list) -> str:
    """Count and type names only: GitHub's messages can name items or repositories."""
    types = set()
    for err in errors:
        value = err.get("type") if isinstance(err, dict) else None
        types.add(value if isinstance(value, str) and ERROR_TYPE.match(value) else "OTHER")
    return f"{len(errors)} error(s), types={','.join(sorted(types))}"


def is_rate_limited(errors: list) -> bool:
    return any(isinstance(err, dict) and err.get("type") == "RATE_LIMITED" for err in errors)


def stop_on_errors(data: dict, what: str) -> None:
    errors = data.get("errors")
    if errors:
        if not isinstance(errors, list):
            errors = [errors]
        if is_rate_limited(errors):
            raise BoardStop(
                EXIT_RATE_LIMIT, "GraphQL RATE_LIMITED. Stopped; the next run continues."
            )
        raise BoardStop(EXIT_GRAPHQL, f"GraphQL error {what}: {error_summary(errors)}")


def check_rate(data: dict) -> None:
    rate = (data.get("data") or {}).get("rateLimit")
    remaining = count_of(rate.get("remaining")) if isinstance(rate, dict) else None
    if remaining is None:
        raise BoardStop(EXIT_GRAPHQL, "an answer lacks the expected structure; stopped")
    if remaining < MIN_RATE_REMAINING:
        raise BoardStop(
            EXIT_RATE_LIMIT,
            f"GraphQL budget low (remaining={remaining}). Stopped; the next run continues.",
        )


# ---------------------------------------------------------------------------
# GitHub client. Copy of project_291_sweep.GitHubClient.
# ---------------------------------------------------------------------------


class GitHubClient:
    def __init__(self, token: str, user_agent: str, sleep=None, urlopen=None):
        self._token = token
        self._user_agent = user_agent
        self._sleep = sleep or time.sleep
        self._urlopen = urlopen or urllib.request.urlopen

    def post(self, query: str, variables: dict, retry_server_errors: bool = True) -> dict:
        body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
        return self._send(GRAPHQL_URL, "POST", body, retry_server_errors)

    def _send(self, url: str, method: str, body: bytes | None, retry: bool) -> dict:
        waits = list(SERVER_RETRY_WAITS) if retry else []
        while True:
            request = urllib.request.Request(url, data=body, method=method)
            request.add_header("Authorization", f"bearer {self._token}")
            request.add_header("Accept", "application/json")
            request.add_header("User-Agent", self._user_agent)
            if body is not None:
                request.add_header("Content-Type", "application/json")
            try:
                with self._urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
                    data = json.loads(response.read().decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("answer is not a JSON object")
                return data
            except urllib.error.HTTPError as err:
                # Only the status code and fixed text are printed. GitHub's message is read
                # only to see a rate limit; it is never printed (it could repeat a request).
                status = int(err.code)
                headers = err.headers or {}
                limited = _says_rate_limit(err)
                if headers.get("Retry-After") or status == 429 or limited:
                    raise BoardStop(
                        EXIT_RATE_LIMIT,
                        f"rate limit (HTTP {status}). Stopped; the next run continues.",
                    )
                if status in (401, 403):
                    raise BoardStop(EXIT_SETUP, f"auth error (HTTP {status})")
                if status == 404:
                    raise BoardStop(EXIT_UNREADABLE, "HTTP 404: not found or no access")
                if status >= 500 and waits:
                    self._sleep(waits.pop(0))
                    continue
                raise BoardStop(EXIT_SERVER, f"HTTP {status}")
            except (OSError, http.client.HTTPException, ValueError) as err:
                # OSError includes URLError, ConnectionError, TimeoutError and ssl.SSLError.
                if waits:
                    self._sleep(waits.pop(0))
                    continue
                raise BoardStop(EXIT_SERVER, f"network or answer error: {type(err).__name__}")


def _says_rate_limit(err: urllib.error.HTTPError) -> bool:
    """True when GitHub's message mentions a rate limit. The message is never printed."""
    try:
        data = json.loads(err.read().decode("utf-8"))
        return "rate limit" in str(data.get("message", "")).lower()
    except Exception:
        return False


# ---------------------------------------------------------------------------
# The board's single-select fields.
# ---------------------------------------------------------------------------

CATALOG_QUERY = """
query($project: ID!) {
  node(id: $project) {
    ... on ProjectV2 {
      number
      fields(first: 100) {
        pageInfo { hasNextPage }
        nodes { ... on ProjectV2SingleSelectField { id name dataType options { id name } } }
      }
    }
  }
  rateLimit { remaining resetAt }
}
"""


def check_board_number(node) -> None:
    if not node:
        raise BoardStop(EXIT_UNREADABLE, "the board cannot be read with this token; stopped")
    if node.get("number") != PROJECT_NUMBER:
        raise BoardStop(EXIT_BOARD, "the board id does not belong to Project 291; stopped")


def read_catalog(client, names) -> dict[str, dict]:
    """Single-select fields of Project 291 whose name is in `names`: name -> {id, options}."""
    data = client.post(CATALOG_QUERY, {"project": PROJECT_ID})
    stop_on_errors(data, "reading the board fields")
    node = (data.get("data") or {}).get("node")
    check_board_number(node)
    fields = node.get("fields")
    if (
        not isinstance(fields, dict)
        or not isinstance(fields.get("pageInfo"), dict)
        or not isinstance(fields.get("nodes"), list)
    ):
        raise BoardStop(EXIT_BOARD, "the board answer lacks the expected structure; stopped")
    if fields["pageInfo"].get("hasNextPage"):
        raise BoardStop(EXIT_BOARD, "the board field list is longer than one page; stopped")
    catalog = {}
    for field in fields["nodes"]:
        if not field or field.get("dataType") != "SINGLE_SELECT" or not field.get("name"):
            continue
        if field["name"] not in names:
            continue
        options = field.get("options")
        if (
            not isinstance(field.get("id"), str)
            or not isinstance(options, list)
            or not all(
                isinstance(opt, dict)
                and isinstance(opt.get("id"), str)
                and isinstance(opt.get("name"), str)
                for opt in options
            )
        ):
            raise BoardStop(EXIT_BOARD, "the board answer lacks the expected structure; stopped")
        catalog[field["name"]] = {
            "id": field["id"],
            "options": {opt["name"]: opt["id"] for opt in options},
        }
    check_rate(data)
    return catalog


# ---------------------------------------------------------------------------
# Job output.
# ---------------------------------------------------------------------------


def write_output(path: str, name: str, value: str) -> None:
    """Append name=value to $GITHUB_OUTPUT. A multi-line value gets a random delimiter."""
    if "\n" not in value and "\r" not in value:
        text = f"{name}={value}\n"
    else:
        while True:
            delimiter = f"EOF_{secrets.token_hex(16)}"
            if delimiter not in value:
                break
        text = f"{name}<<{delimiter}\n{value}\n{delimiter}\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(text)
