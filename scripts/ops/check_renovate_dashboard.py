"""Did this Renovate run bring the Dependency Dashboard up to date? (#5170)

Renovate logs a failed dashboard write as a warning and still exits 0, so a
token that lost the Issues permission leaves the dashboard stale under green
runs. This reads the run's own log file (`LOG_FILE`: one JSON record per line,
debug level) and asks for proof, not only for the absence of the warning: after
Renovate says it is ensuring the dashboard, the log must say how that ended.
A renamed message, or a run that never got that far, is then red too instead
of passing unseen.

The messages are Renovate's (lib/workers/repository/dependency-dashboard.ts and
`ensureIssue` in lib/modules/platform/github/index.ts). If a new Renovate words
them differently, the run turns red and says which one is missing: update the
constants below.

Exit codes: 0 the dashboard is up to date (or this was a dry run) · 1 it is
not, or the log does not say · 2 the log is missing, empty or not JSON records.

Usage:
  python3 scripts/ops/check_renovate_dashboard.py "$LOG_FILE"
"""
from __future__ import annotations

import json
import os
import sys

sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))
from _lib_compat import workflow_command  # noqa: E402  (#4626)

FAILED = "Could not ensure issue"
STARTED = "Ensuring Dependency Dashboard"
UP_TO_DATE = frozenset({
    "Issue created",
    "Issue updated",
    "Issue is open and up to date - nothing to do",
    "No changes to dependency dashboard issue needed",
    "DRY-RUN: Would ensure Dependency Dashboard",
})


class Unreadable(Exception):
    """The log cannot answer the question."""


def read_messages(path: str) -> list[str]:
    """The `msg` of every record of the log at *path*, in order."""
    messages = []
    try:
        with open(path, encoding="utf-8") as fh:
            for number, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                record = json.loads(line)
                if not isinstance(record, dict) or not isinstance(record.get("msg"), str):
                    raise Unreadable(f"{path}:{number}: not a Renovate log record")
                messages.append(record["msg"])
    except OSError as exc:
        raise Unreadable(f"no log to read: {exc}") from exc
    except ValueError as exc:   # JSONDecodeError and UnicodeDecodeError
        raise Unreadable(f"{path} is not one JSON record per line: {exc}") from exc
    if not messages:
        raise Unreadable(f"{path} is empty")
    return messages


def verdict(messages: list[str]) -> tuple[bool, str]:
    """(up to date?, why)."""
    if FAILED in messages:
        return False, (f"Renovate logged {FAILED!r}: the Dependency Dashboard was not "
                       "written, usually because the token may not write issues")
    if STARTED not in messages:
        return False, (f"Renovate never logged {STARTED!r}: the run ended before the "
                       "Dependency Dashboard, or this Renovate words it differently")
    for message in messages[messages.index(STARTED) + 1:]:
        if message in UP_TO_DATE:
            return True, message
    return False, (f"after {STARTED!r} the log names no outcome this check knows: the "
                   "dashboard was not written, or this Renovate words it differently")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: check_renovate_dashboard.py LOG_FILE", file=sys.stderr)
        return 2
    try:
        ok, why = verdict(read_messages(argv[0]))
    except Unreadable as exc:
        workflow_command("error", exc, title="Renovate log unreadable")
        return 2
    if not ok:
        workflow_command("error", f"{why} ({os.path.basename(__file__)})",
                         title="Dependency Dashboard not up to date")
        return 1
    print(f"Dependency Dashboard: {why}")
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
