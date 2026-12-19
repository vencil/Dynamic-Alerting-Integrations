#!/usr/bin/env python3
"""Session guard (action `skill`): one JSON line per skill invocation.

Why
---
`quarterly-audit-sop.md` retires any local skill with two quarters of zero
triggers, and until now "zero" was unmeasurable — nothing recorded whether a
skill was ever invoked. This ledger is the local measurement. It is written
by the harness, not by the model, so a skill listed here was really loaded.

What it reads from a call: the skill name, plus session / prompt ids. The
Claude Code side of it (`tool_name == "Skill"`, `tool_input.skill`) is in
`_claude_code.py`; the wiring is pinned by `check_session_guard_liveness.py`.

Ledger
------
Path: `$VIBE_SKILL_USAGE_LOG` / `%LOCALAPPDATA%\\vibe\\skill-usage.log` /
`$XDG_CACHE_HOME/vibe/skill-usage.log` / `~/.cache/vibe/skill-usage.log`
(`_guardlib.resolve_log_path`; `/dev/null` or `NUL` disables). Past
`_guardlib.LOG_MAX_BYTES` it rotates to `skill-usage.log.1`, and `--stats`
reads both, so a quarter of history survives the cap.
Fields: ts / session_id / prompt_id / skill / cwd / repo_root / pid. The
skill's `args` are deliberately NOT recorded: the ledger exists to count
triggers, and args are free-form user text with no place in a durable log.

Failure policy: never blocks. Any error → stderr warning, exit 0.

Manual use
----------
    bash scripts/session-guards/run-hooks.sh skill_usage.py --stats
    bash scripts/session-guards/run-hooks.sh skill_usage.py --stats --json --since-days 90
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402
import _lib_exitcodes  # noqa: E402  (#3579: the run() exit, under the hook protocol)
_lib_exitcodes.use_hook_protocol()  # a crash or a failed write never blocks (exit 1)

TAG = "skill-usage"
LOG_ENV = "VIBE_SKILL_USAGE_LOG"
LOG_NAME = "skill-usage.log"


def record(call: gl.Call, *, pid: int) -> dict | None:
    """The ledger line for one call, or None when it is not a skill load."""
    if call.action != gl.ACTION_SKILL or not call.skill:
        return None
    return {
        "ts": gl.utc_now_iso(),
        "session_id": call.session_id,
        "prompt_id": call.prompt_id,
        "skill": call.skill,
        "cwd": call.cwd or "",
        "repo_root": call.project_dir,
        "pid": pid,
    }


def read_ledger(path: Path) -> list[dict]:
    """Every parsable line with a skill name, the rotated half included (the
    quarterly audit reads two quarters back)."""
    return [r for r in gl.read_jsonl(path) if isinstance(r.get("skill"), str)]


def handle(call: gl.Call) -> gl.Outcome:
    entry = record(call, pid=os.getpid())
    if entry is not None:
        gl.append_jsonl(gl.log_path(LOG_ENV, LOG_NAME), entry, tag=TAG)
    return gl.ALLOW


def summarize(rows: list[dict], *, since: _dt.datetime | None = None) -> dict:
    """Per-skill counts / sessions / first / last, optionally after `since`."""
    per: dict[str, dict] = defaultdict(lambda: {
        "count": 0, "sessions": set(), "first": None, "last": None})
    for row in rows:
        ts = row.get("ts") or ""
        if since is not None:
            try:
                when = _dt.datetime.fromisoformat(ts)
            except ValueError:
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=_dt.timezone.utc)
            if when < since:
                continue
        s = per[row["skill"]]
        s["count"] += 1
        if row.get("session_id"):
            s["sessions"].add(row["session_id"])
        if s["first"] is None or ts < s["first"]:
            s["first"] = ts
        if s["last"] is None or ts > s["last"]:
            s["last"] = ts
    return {
        name: {"count": v["count"], "sessions": len(v["sessions"]),
               "first": v["first"], "last": v["last"]}
        for name, v in sorted(per.items())
    }


def _print_stats(summary: dict, *, path: Path, as_json: bool) -> None:
    if as_json:
        print(json.dumps({"log": str(path), "skills": summary}, ensure_ascii=False, indent=2))
        return
    print(f"skill-usage ledger: {path}")
    if not summary:
        print("  (no records)")
        return
    width = max(len(k) for k in summary)
    print(f"  {'skill':<{width}}  count  sessions  last")
    for name, s in summary.items():
        print(f"  {name:<{width}}  {s['count']:>5}  {s['sessions']:>8}  {s['last'] or '-'}")


def main(argv: list[str] | None = None) -> int:
    gl.try_utf8_stdout()
    parser = argparse.ArgumentParser(description="Skill telemetry hook / ledger stats.")
    parser.add_argument("--stats", action="store_true", help="summarize the ledger and exit")
    parser.add_argument("--json", action="store_true", help="with --stats: JSON output")
    parser.add_argument("--since-days", type=int, default=None,
                        help="with --stats: only count records newer than N days")
    args = parser.parse_args(argv)

    if args.stats:
        path = gl.log_path(LOG_ENV, LOG_NAME)
        since = None
        if args.since_days is not None:
            since = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=args.since_days)
        _print_stats(summarize(read_ledger(path), since=since), path=path, as_json=args.json)
        return 0

    import _claude_code
    return _claude_code.run_single(handle, TAG)


if __name__ == "__main__":
    _lib_exitcodes.run(main)
