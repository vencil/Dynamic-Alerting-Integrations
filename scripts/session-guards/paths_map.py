#!/usr/bin/env python3
"""Session guard (actions `command` / `write` / `edit`): path-triggered guidance.

Why
---
Nested `CLAUDE.md` files only fire when a file under them is *Read*; a Bash
command that edits the same file triggers nothing (TRK-380 measured it). This
hook closes that gap for Claude Code and, more importantly, reads the same
`.agents/paths-map.json` that `gen_agent_adapters.py` projects into Cursor's
`paths:` frontmatter and Copilot's `applyTo` — one map, three vendors.

What it does
------------
1. Collect candidate paths from the call: the file path of a write / edit,
   and every token of a command that exists on disk (relative to the call's
   `cwd`, or absolute). Existence is the filter
   that keeps `origin/main` and `--tb=short` out; a path that a command is
   about to *create* is therefore invisible here (Write covers the common
   case).
2. Make each candidate repo-relative. The repo root of a path is the nearest
   ancestor holding `.git` (a directory for the main checkout, a file for a
   worktree), so an edit inside `vibe-wt/impl-x/helm/...` matches `helm/**`
   exactly like one inside the main checkout does.
3. Match against every entry's globs; each entry is injected as
   context at most **once per session per tool class** (once for a command,
   once for a write / edit; marker in the harness scratchpad dir), so
   the map costs tokens once or twice, not on every tool call, and a
   read-only `cat` does not spend the injection the later `Edit` is for.
   A directory token (`ls helm`) matches `helm/**` like a file under it.
4. For a command, also search the whole command string with each regex of the
   map's top-level `commands` list (a rebase, a branch deletion, opening a
   PR — moments no path marks). Each command entry fires at most once per
   session. Claude-only: the other vendors' projections have no such
   trigger. The hook runs *before* the command, so a note phrases its advice
   as "after this, run X".

The marker is read, merged and replaced atomically (`_guardlib.replace_text`):
two calls of one session racing can at worst both inject an entry, never
corrupt the marker into "nothing has fired" for the rest of the session.

Failure policy: never blocks. An unreadable map is reported once per session
as context (fail-loud, like run-hooks.sh does for a missing interpreter) — a
silent skip here is the #824 failure shape.

Manual use
----------
    bash scripts/session-guards/run-hooks.sh paths_map.py --match helm/values.yaml CHANGELOG.md
    bash scripts/session-guards/run-hooks.sh paths_map.py --validate
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402
import _lib_exitcodes  # noqa: E402  (#3579: the run() exit, under the hook protocol)
_lib_exitcodes.use_hook_protocol()  # a crash or a failed write never blocks (exit 1)
from _paths_map_schema import (  # noqa: E402,F401  (shared with gen_agent_adapters)
    MapError, _check_read_and_note, validate_commands, validate_map)

TAG = "paths-map"
MAP_REL = ".agents/paths-map.json"
EDIT_ACTIONS = (gl.ACTION_WRITE, gl.ACTION_EDIT)
LOAD_ERROR_ID = "__load_error__"


# ---------------------------------------------------------------------------
# Map
# ---------------------------------------------------------------------------

def load_all(path: Path) -> tuple[list[dict], list[dict]]:
    """(entries, commands) of a valid map, or raise MapError."""
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise MapError(f"cannot read {path}: {exc}") from exc
    return validate_map(data), validate_commands(data)


def load_map(path: Path) -> list[dict]:
    return load_all(path)[0]


# ---------------------------------------------------------------------------
# Glob matching (repo-relative POSIX paths)
# ---------------------------------------------------------------------------

def glob_to_regex(pattern: str) -> re.Pattern:
    """`**` spans directories, `*` / `?` stay inside one segment.

    `a/**/b` also matches `a/b` (zero directories), the gitignore / Cursor /
    Copilot reading of `**`, so the three projections agree on what a glob
    covers.
    """
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern.startswith("**", i):
                i += 2
                if i < n and pattern[i] == "/":
                    out.append("(?:.*/)?")
                    i += 1
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def matches(rel_path: str, patterns: list[str]) -> str | None:
    """The first pattern that matches, or None."""
    for pat in patterns:
        if glob_to_regex(pat).match(rel_path):
            return pat
    return None


# ---------------------------------------------------------------------------
# Candidate paths
# ---------------------------------------------------------------------------

def _norm(p: str) -> str:
    return p.replace("\\", "/")


def repo_root_of(abs_path: Path) -> Path | None:
    """Nearest ancestor that holds `.git` (dir or worktree file), else None."""
    start = abs_path if abs_path.is_dir() else abs_path.parent
    for cand in (start, *start.parents):
        if (cand / ".git").exists():
            return cand
    return None


def to_repo_relative(token: str, cwd: str | None) -> str | None:
    """Repo-relative POSIX path for an existing file/dir token, else None."""
    raw = _norm(token.strip().strip("'\""))
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        if not cwd:
            return None
        p = Path(cwd) / raw
    try:
        if not p.exists():
            return None
        p = p.resolve()
        is_dir = p.is_dir()
    except OSError:
        return None
    root = repo_root_of(p)
    if root is None:
        return None
    try:
        rel = _norm(str(p.relative_to(root)))
    except ValueError:
        return None
    if rel == ".":
        return None
    # A directory is written as `helm/` so that `helm/**` covers "the whole
    # directory" the way it covers any file inside it.
    return rel + "/" if is_dir else rel


def bash_tokens(command: str) -> list[str]:
    """Tokens that could be paths: shell words, plus the value side of `k=v`."""
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        words = command.split()
    out: list[str] = []
    for w in words:
        out.append(w)
        if "=" in w:
            out.append(w.split("=", 1)[1])
    return out


def tool_class(action: str) -> str | None:
    """`edit` for writes and edits, `bash` for commands, else None."""
    if action in EDIT_ACTIONS:
        return "edit"
    if action == gl.ACTION_COMMAND:
        return "bash"
    return None


def candidate_paths(call: gl.Call) -> list[str]:
    cands: list[str] = []
    if call.action in EDIT_ACTIONS:
        if call.path:
            rel = to_repo_relative(call.path, call.cwd)
            if rel is None:
                # A file about to be created: fall back to the path relative
                # to cwd's repo, without requiring existence.
                rel = _relative_without_existence(call.path, call.cwd)
            if rel:
                cands.append(rel)
    elif call.action == gl.ACTION_COMMAND:
        for tok in bash_tokens(call.command):
            rel = to_repo_relative(tok, call.cwd)
            if rel:
                cands.append(rel)
    # de-dup, keep order
    seen: set[str] = set()
    return [c for c in cands if not (c in seen or seen.add(c))]


def _relative_without_existence(fp: str, cwd: str | None) -> str | None:
    p = Path(_norm(fp))
    if not p.is_absolute():
        if not cwd:
            return _norm(str(p))
        p = Path(cwd) / p
    # Nearest ancestor that exists: a Write may create several directories.
    anchor = p.parent
    while not anchor.exists() and anchor.parent != anchor:
        anchor = anchor.parent
    root = repo_root_of(anchor) if anchor.exists() else None
    if root is None:
        return None
    try:
        return _norm(str(p.resolve().relative_to(root.resolve())))
    except (ValueError, OSError):
        return None


# ---------------------------------------------------------------------------
# Rendering + once-per-session
# ---------------------------------------------------------------------------

def render_hit(entry: dict, rel_path: str, pattern: str) -> str:
    reads = "；".join(
        f"{r['file']} §{r['section']}" if r.get("section") else r["file"]
        for r in entry.get("read") or []
    )
    lines = [f"[{TAG}] `{rel_path}` 命中 `{pattern}`（{entry['id']}）"]
    if reads:
        lines.append(f"  先讀：{reads}")
    lines.append(f"  約束：{entry['note']}")
    return "\n".join(lines)


def marker_path(call: gl.Call) -> Path:
    return call.state_dir() / f"vibe-paths-map.{gl.sid_digest(call.session_id or 'nosession')}.json"


def load_fired(marker: Path) -> set[str]:
    """Keys already injected this session, as `<entry id>:<tool class>`.

    Keyed per tool class on purpose: a read-only `cat helm/values.yaml` must
    not spend the one injection the later `Edit` of that file is meant to get.
    So an entry can fire at most twice per session — once for a command, once
    for an edit.
    """
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        return set(x for x in data if isinstance(x, str)) if isinstance(data, list) else set()
    except (OSError, ValueError):
        return set()


def save_fired(marker: Path, fired: set[str]) -> None:
    """Merge *fired* into the marker and replace it atomically: what another
    call of this session saved since our read is kept, not overwritten."""
    try:
        gl.replace_text(marker, json.dumps(sorted(fired | load_fired(marker))))
    except OSError as exc:
        print(f"[{TAG}] warning: could not write marker {marker}: {exc}", file=sys.stderr)


def fired_key(entry_id: str, klass: str) -> str:
    return f"{entry_id}:{klass}"


def select_hits(entries: list[dict], paths: list[str], fired: set[str],
                klass: str = "edit") -> list[tuple[dict, str, str]]:
    """(entry, path, pattern) for every entry some path matches that has not
    yet fired for this tool class."""
    hits: list[tuple[dict, str, str]] = []
    for entry in entries:
        if fired_key(entry["id"], klass) in fired:
            continue
        for rel in paths:
            pat = matches(rel, entry["paths"])
            if pat:
                hits.append((entry, rel, pat))
                break
    return hits


COMMAND_CLASS = "cmd"  # fired-key class for command entries: once per session each


def select_command_hits(commands: list[dict], command: str,
                        fired: set[str]) -> list[tuple[dict, str]]:
    """(command entry, matched text) for every entry whose pattern occurs in
    `command` and that has not fired yet this session."""
    hits: list[tuple[dict, str]] = []
    if not command:
        return hits
    for c in commands:
        if fired_key(c["id"], COMMAND_CLASS) in fired:
            continue
        m = re.search(c["pattern"], command)
        if m:
            hits.append((c, m.group(0)))
    return hits


def render_command_hit(entry: dict, matched: str) -> str:
    reads = "；".join(
        f"{r['file']} §{r['section']}" if r.get("section") else r["file"]
        for r in entry.get("read") or []
    )
    lines = [f"[{TAG}] 指令 `{matched}` 命中（{entry['id']}）"]
    if reads:
        lines.append(f"  先讀：{reads}")
    lines.append(f"  約束：{entry['note']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

DEFAULT_MAP = gl.repo_root_from(__file__) / MAP_REL


def handle(call: gl.Call, map_path: Path = DEFAULT_MAP) -> gl.Outcome:
    klass = tool_class(call.action)
    if klass is None:
        return gl.ALLOW
    marker = marker_path(call)
    fired = load_fired(marker)
    try:
        entries, commands = load_all(map_path)
    except MapError as exc:
        print(f"[{TAG}] warning: {exc}", file=sys.stderr)
        if LOAD_ERROR_ID in fired:
            return gl.ALLOW
        save_fired(marker, {LOAD_ERROR_ID})
        return gl.Outcome(context=(
            f"[{TAG}] WARNING: {MAP_REL} unreadable — path-triggered guidance is "
            f"OFF for this session ({exc}). Fix the map; the pre-commit gate "
            f"`session-guard-liveness-check` validates it."))
    paths = candidate_paths(call)
    hits = select_hits(entries, paths, fired, klass) if paths else []
    cmd_hits = select_command_hits(commands, call.command, fired) if klass == "bash" else []
    if not hits and not cmd_hits:
        return gl.ALLOW
    new = {fired_key(entry["id"], klass) for entry, _rel, _pat in hits}
    new |= {fired_key(entry["id"], COMMAND_CLASS) for entry, _m in cmd_hits}
    save_fired(marker, new)
    return gl.Outcome(context="\n".join([render_hit(e, rel, pat) for e, rel, pat in hits]
                                        + [render_command_hit(e, m) for e, m in cmd_hits]))


def main(argv: list[str] | None = None) -> int:
    gl.try_utf8_stdout()
    parser = argparse.ArgumentParser(description="Path-triggered guidance hook.")
    parser.add_argument("--map", default=None, help=f"map file (default <repo>/{MAP_REL})")
    parser.add_argument("--validate", action="store_true", help="validate the map and exit (rc 1 on error)")
    parser.add_argument("--match", nargs="*", default=None,
                        help="print the entries these repo-relative paths hit, then exit")
    parser.add_argument("--match-command", nargs="*", default=None,
                        help="print the command entries these Bash commands hit, then exit")
    args = parser.parse_args(argv)

    map_path = Path(args.map) if args.map else DEFAULT_MAP

    if args.validate or args.match is not None or args.match_command is not None:
        try:
            entries, commands = load_all(map_path)
        except MapError as exc:
            print(f"[{TAG}] INVALID: {exc}", file=sys.stderr)
            return 1
        if args.validate:
            print(f"[{TAG}] ok: {len(entries)} entries, {len(commands)} commands in {map_path}")
            return 0
        if args.match_command is not None:
            for cmd in args.match_command:
                chit = select_command_hits(commands, cmd, set())
                for entry, m in chit:
                    print(render_command_hit(entry, m))
                if not chit:
                    print(f"[{TAG}] `{cmd}`: no command entry")
            return 0
        for rel in args.match:
            hit = select_hits(entries, [_norm(rel)], set())
            for entry, path, pat in hit:
                print(render_hit(entry, path, pat))
            if not hit:
                print(f"[{TAG}] `{rel}`: no entry")
        return 0

    import functools
    import _claude_code
    return _claude_code.run_single(functools.partial(handle, map_path=map_path), TAG)


if __name__ == "__main__":
    _lib_exitcodes.run(main)
