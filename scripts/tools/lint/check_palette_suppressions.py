#!/usr/bin/env python3
"""check_palette_suppressions.py — the palette ratchet may only go down (#4292).

ESLint's rule ``da/no-tailwind-palette`` (tools/portal/eslint-rules/) reports
every raw Tailwind palette class in the portal source, and ESLint's bulk
suppressions (``tools/portal/eslint-suppressions.json``) hold the per-file
counts that are tolerated. ESLint fails a file above its count and a file
below it (left-over suppressions). What ESLint does not stop is rewriting the
suppressions with ``--suppress-rule`` so a new class is absorbed. This check
stops that: it compares the suppressions file with the one at the diff base
and fails when any file's count rose.

* A file renamed since the base (``git diff --name-status -M -z``) is
  compared with its old key; a file with no base entry counts 0.
* Only ``da/no-tailwind-palette`` may be bulk-suppressed: any other rule in
  the file is a finding.
* No suppressions file at the base (the change that introduces it): nothing
  to compare, exit 0 with a note.
* Only the JSON files are compared; no JavaScript is read for the verdict.

It also FAILS (exit 1) on every changed file whose exemptions grew against
the base: more palette reports suppressed by an
``eslint-disable-next-line da/no-tailwind-palette -- <reason>`` directive
than the base text has (as ESLint reports them in ``suppressedMessages``,
linting the base text and the head text), or a new reason. Each such file is
listed as ``file:line -- reason (N 個)``. Counting reports, not directives,
catches classes added on an already exempted line, a directive moved to a
line with more classes, and one directive over a multi-line template
literal. A renamed file's base text is linted under its old path, so a
file renamed into the lint scope (from tests/, or from a suffix ESLint does
not lint) starts from 0. A trade within one file (one exempted line loses a class, another
gains one) keeps the total and is not caught.

An exemption that is meant to be there is let through by the PR body
(docs/internal/lint-policy.md §4), read from --pr-body-file or $PR_BODY:

    bypass-lint: palette-exemption
    reason: <why these exemptions are legitimate>

The bypass covers only the exemption growth: exit 0, the listing and the
reason are printed. A suppressions count that rose still fails.

Exit: 0 nothing grew (or only exemptions, bypassed), 1 a count rose, another
rule is suppressed, or exemptions grew without a bypass, 2 no verdict (git,
the JSON, or the directive listing failed).

Usage:
    python3 scripts/tools/lint/check_palette_suppressions.py [--diff-base REF]
        [--pr-body-file PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import _lib_engine  # noqa: E402
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lint_helpers import (  # noqa: E402
    DiffBaseMissingError,
    parse_bypass_tag,
    resolve_diff_base_labeled,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
PORTAL_REL = "tools/portal"
SUPPRESSIONS_REL = f"{PORTAL_REL}/eslint-suppressions.json"
RULE = "da/no-tailwind-palette"
#: The tree whose changes are looked at. Which of those files the rule lints
#: is NOT decided here: the Node lister asks ESLint (isPathIgnored and the
#: config for the file), so there is no second copy of eslint.config.mjs's scope.
SCOPE_ROOTS = (PORTAL_REL,)
LISTER = REPO_ROOT / PORTAL_REL / "eslint-rules" / "list-palette-directives.mjs"
#: The lint-name a PR body names to let exemption growth through (lint-policy §4).
BYPASS_NAME = "palette-exemption"

Suppressions = Dict[str, Dict[str, int]]


class NoVerdict(Exception):
    """git, a suppressions file, or the directive listing failed: exit 2."""


def _git(args: List[str], *, binary: bool = False) -> subprocess.CompletedProcess:
    # -c core.quotePath=false keeps non-ASCII names readable; -z output is
    # unquoted anyway. diff.* config (mnemonicPrefix, noprefix, relative) does
    # not reach --name-status -z output, and --no-relative pins the paths.
    cmd = ["git", "-c", "core.quotePath=false", *args]
    try:
        if binary:
            return subprocess.run(cmd, capture_output=True, cwd=str(REPO_ROOT), timeout=60)
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="strict", cwd=str(REPO_ROOT), timeout=60)
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError) as exc:
        raise NoVerdict(f"git {' '.join(args[:2])} failed: {exc}") from exc


def _git_ok(args: List[str], **kw) -> subprocess.CompletedProcess:
    proc = _git(args, **kw)
    if proc.returncode != 0:
        err = proc.stderr if isinstance(proc.stderr, str) else proc.stderr.decode("utf-8", "replace")
        raise NoVerdict(f"git {' '.join(args)} failed (rc {proc.returncode}): {err.strip()}")
    return proc


def parse_suppressions(raw: str, where: str) -> Suppressions:
    """``{portal-relative path: {rule: count}}``; NoVerdict when the text is
    not ESLint's suppressions shape."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise NoVerdict(f"{where}: not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise NoVerdict(f"{where}: not an object of {{file: {{rule: {{count}}}}}}")
    out: Suppressions = {}
    for path, rules in data.items():
        if not isinstance(rules, dict):
            raise NoVerdict(f"{where}: {path!r} is not an object of rules")
        out[path] = {}
        for rule, entry in rules.items():
            count = entry.get("count") if isinstance(entry, dict) else None
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise NoVerdict(f"{where}: {path!r} {rule!r} has no non-negative integer count")
            out[path][rule] = count
    return out


def read_head(path: Path | None = None) -> Suppressions:
    path = REPO_ROOT / SUPPRESSIONS_REL if path is None else path
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise NoVerdict(f"cannot read {SUPPRESSIONS_REL}: {exc}") from exc
    return parse_suppressions(raw, SUPPRESSIONS_REL)


def read_base(base: str) -> Suppressions | None:
    """The suppressions at ``base``, or None when the file is not there."""
    _git_ok(["rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"])
    listed = _git_ok(["ls-tree", "-z", "--name-only", base, "--", SUPPRESSIONS_REL])
    if not listed.stdout.strip("\0"):
        return None
    shown = _git_ok(["show", f"{base}:{SUPPRESSIONS_REL}"], binary=True)
    try:
        raw = shown.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NoVerdict(f"{base}:{SUPPRESSIONS_REL}: not UTF-8: {exc}") from exc
    return parse_suppressions(raw, f"{base}:{SUPPRESSIONS_REL}")


def changes(base: str) -> List[Tuple[str, str | None, str | None]]:
    """``(status, old repo path, new repo path)`` for every file under the
    lint scope that differs from ``base`` (working tree), renames paired by
    ``git diff --name-status -M -z``. A copy is new content: no old path."""
    proc = _git_ok(["diff", "--name-status", "-M", "-z", "--no-ext-diff",
                    "--no-textconv", "--no-relative", base, "--", *SCOPE_ROOTS])
    fields = proc.stdout.split("\0")
    out: List[Tuple[str, str | None, str | None]] = []
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i][:1]
        if status in ("R", "C"):
            if i + 2 >= len(fields):
                raise NoVerdict("git diff --name-status -z: truncated rename record")
            old, new = fields[i + 1], fields[i + 2]
            out.append(("R", old, new) if status == "R" else ("A", None, new))
            i += 3
        else:
            if i + 1 >= len(fields):
                raise NoVerdict("git diff --name-status -z: truncated record")
            path = fields[i + 1]
            if status == "D":
                out.append(("D", path, None))
            elif status == "A":
                out.append(("A", None, path))
            else:
                out.append((status, path, path))
            i += 2
    return out


def _portal_key(repo_path: str) -> str:
    return repo_path[len(PORTAL_REL) + 1:] if repo_path.startswith(PORTAL_REL + "/") else repo_path


def compare(head: Suppressions, base: Suppressions,
            renames: Dict[str, str]) -> List[str]:
    """One line per finding: a rule other than RULE is suppressed, or a
    file's RULE count is above its base count (through ``renames``, head key
    -> base key; no base entry is 0)."""
    findings: List[str] = []
    for path in sorted(head):
        for rule, count in sorted(head[path].items()):
            if rule != RULE:
                findings.append(f"{path}: {rule} is bulk-suppressed ({count}); only "
                                f"{RULE} may be — fix those reports instead")
                continue
            old = renames.get(path, path)
            before = base.get(old, {}).get(RULE, 0)
            if count > before:
                via = f" (renamed from {old})" if old != path else ""
                findings.append(f"{path}{via}: {RULE} count rose {before} -> {count} "
                                f"against the diff base")
    return findings


def _utf8_or_none(raw: bytes) -> str | None:
    """The text, or None when it is not UTF-8: a binary file outside the lint
    scope is fine; ESLint (the lister) refuses one that is in scope."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def list_directives(base: str, chg: List[Tuple[str, str | None, str | None]]) -> List[Dict]:
    """Changed files whose exemptions grew against the base: more palette
    reports suppressed by a directive than the base text has, or a reason the
    base does not have (multiset). ``[{path, base, head, entries: [(line,
    reason, count)]}]``, entries being every head directive of that file —
    counting reports, not directives, catches classes added on an already
    exempted line and one directive covering a multi-line template."""
    items: List[Dict] = []
    for status, old, new in chg:
        # Every changed file under tools/portal goes to the lister; ESLint
        # answers which of them it lints (the rest come back "skipped").
        if not new or not new.startswith(PORTAL_REL + "/"):
            continue
        try:
            head_raw = (REPO_ROOT / new).read_bytes()
        except FileNotFoundError:
            continue  # deleted in the working tree but not in the index
        except OSError as exc:
            raise NoVerdict(f"cannot read {new}: {exc}") from exc
        items.append({"key": f"head:{new}", "filePath": _portal_key(new),
                      "text": _utf8_or_none(head_raw)})
        if old is not None and status != "A" and old.startswith(PORTAL_REL + "/"):
            shown = _git_ok(["show", f"{base}:{old}"], binary=True)
            # Linted under the OLD path: the base side counts only what the
            # rule linted at the base. A file renamed into the scope (from
            # tests/, or from a suffix ESLint does not lint) comes back
            # "skipped" and counts 0, so its exemptions all count as new.
            items.append({"key": f"base:{new}", "filePath": _portal_key(old),
                          "text": _utf8_or_none(shown.stdout)})
    if not any(k["key"].startswith("head:") for k in items):
        return []
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise NoVerdict(f"{node.reason}; the directive listing did not run")
    result = _lib_engine.run(node, "palette-directives", [str(LISTER)],
                             stdin_text=json.dumps(items), timeout=300,
                             cwd=str(REPO_ROOT / PORTAL_REL),
                             expect={"keys": [i["key"] for i in items]})
    if isinstance(result, _lib_engine.NoVerdict):
        raise NoVerdict(f"{result.message()}\nthe directive listing did not run")
    by_key = {r["key"]: r for r in result.data}
    fatal = [f"{k}: {r['fatal']}" for k, r in by_key.items() if r["fatal"]]
    if fatal:
        raise NoVerdict("eslint could not parse " + "; ".join(fatal))
    out: List[Dict] = []
    for key in sorted(k for k in by_key if k.startswith("head:")):
        if by_key[key]["skipped"]:
            continue
        path = key[len("head:"):]
        head_d = by_key[key]["directives"]
        base_r = by_key.get(f"base:{path}")
        base_d = [] if base_r is None or base_r["skipped"] else base_r["directives"]
        head_n = sum(d["count"] for d in head_d)
        base_n = sum(d["count"] for d in base_d)
        new_reason = Counter(d["reason"] for d in head_d) - Counter(d["reason"] for d in base_d)
        if head_n > base_n or new_reason:
            out.append({"path": path, "base": base_n, "head": head_n,
                        "entries": [(d["line"], d["reason"], d["count"])
                                    for d in sorted(head_d, key=lambda d: d["line"])]})
    return out


def _read_pr_body(pr_body_file: str | None) -> str | None:
    """Read PR body from --pr-body-file or $PR_BODY env var."""
    if pr_body_file:
        try:
            return Path(pr_body_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            print(f"WARN: cannot read --pr-body-file {pr_body_file}: {e}", file=sys.stderr)
    return os.environ.get("PR_BODY") or None


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--diff-base", default=None,
                        help="Base ref (default: LINT_DIFF_BASE / GITHUB_BASE_REF / origin/main merge base).")
    parser.add_argument("--pr-body-file", default=None,
                        help=f"File holding the PR body (default: $PR_BODY); a "
                             f"`bypass-lint: {BYPASS_NAME}` block there lets exemption growth through.")
    args = parser.parse_args(argv)

    try:
        base, label = resolve_diff_base_labeled(args.diff_base)
    except DiffBaseMissingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    try:
        head = read_head()
        base_supp = read_base(base)
        chg = changes(base)
        added = list_directives(base, chg)
    except NoVerdict as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    exemptions_fail = False
    if added:
        print(f"palette reports suppressed by {RULE} directives grew against {label}:")
        for entry in added:
            print(f"  {entry['path']}: {entry['base']} -> {entry['head']} suppressed")
            for line, reason, count in entry["entries"]:
                print(f"    {entry['path']}:{line}  -- {reason} ({count} 個)")
        bypass_reason = parse_bypass_tag(_read_pr_body(args.pr_body_file), BYPASS_NAME)
        if bypass_reason:
            print(f"\n⚠️  BYPASSED via PR body (bypass-lint: {BYPASS_NAME}): {bypass_reason}\n"
                  f"   {len(added)} file(s) above are author-acknowledged; a reviewer must "
                  "confirm each exemption.")
        else:
            exemptions_fail = True
            print(f"\n✗ {len(added)} file(s) with more palette exemptions than {label}.\n"
                  "Use a --da-color-* token instead. If the exemption is deliberate, add to the\n"
                  "PR description (docs/internal/lint-policy.md §4):\n"
                  f"    bypass-lint: {BYPASS_NAME}\n"
                  "    reason: <why these exemptions are legitimate>")
        print()

    if base_supp is None:
        print(f"note: {SUPPRESSIONS_REL} does not exist at {label}; nothing to compare "
              "(the change that introduces it).")
        return EXIT_VIOLATION if exemptions_fail else EXIT_OK

    renames = {_portal_key(new): _portal_key(old)
               for status, old, new in chg if status == "R" and old and new}
    findings = compare(head, base_supp, renames)
    total = sum(r.get(RULE, 0) for r in head.values())
    if not findings:
        print(f"✓ palette suppressions: no file above {label} ({total} suppressed).")
        return EXIT_VIOLATION if exemptions_fail else EXIT_OK
    for line in findings:
        print(f"  {line}")
    print(f"\n✗ {len(findings)} palette suppression finding(s) against {label}.\n"
          "New raw Tailwind palette classes are blocked: use a --da-color-* token,\n"
          f"or `// eslint-disable-next-line {RULE} -- <reason>` on a deliberate line\n"
          f"(with `bypass-lint: {BYPASS_NAME}` in the PR body, docs/internal/lint-policy.md §4).\n"
          "Do not absorb them with `--suppress-rule`; after a rename, re-run\n"
          "`make palette-suppressions` (the old key maps to the new one here).")
    return EXIT_VIOLATION


if __name__ == "__main__":
    _lib_exitcodes.run(main)
