#!/usr/bin/env python3
"""check_eslint_suppressions.py — the portal ESLint ratchets may only go down (#4292, #4404).

The portal's ratcheted ESLint rules (tools/portal/eslint-rules/; which
rules, and each one's bypass lint-name, is ``ratchet-rules.json`` alone)
report raw palette classes, hardcoded hex colors, hardcoded px in style
objects and the saturated error/warning token used as text in the portal
source.
ESLint's bulk suppressions (``tools/portal/eslint-suppressions.json``) hold
the per-file, per-rule counts that are tolerated. ESLint fails a file above
its count and a file below it (left-over suppressions). What ESLint does not
stop is rewriting the suppressions with ``--suppress-rule`` so a new report
is absorbed. This check stops that: it compares the suppressions file with
the one at the diff base and fails when any file's count of any rule rose.

* Each rule is counted on its own: a drop in one rule does not pay for a
  rise in another.
* A file renamed since the base (``git diff --name-status -M -z``) is
  compared with its old key; a file with no base entry counts 0.
* Only the rules in ratchet-rules.json may be bulk-suppressed: any other
  rule in the file is a finding.
* A rule ratcheted at the base and not at the head (removed, or renamed:
  a rename is a removal plus an introduction) fails unless the PR body
  carries the bypass lint-name the BASE's ratchet-rules.json gives it.
* No suppressions file at the base (the change that introduces it): nothing
  to compare, exit 0 with a note. A rule not in the base's
  ratchet-rules.json (the change that introduces that rule; a base without
  the file ratchets only da/no-tailwind-palette) is its own baseline: its
  counts and exemptions are listed with a note, not compared.
* A rise is a note, not a finding, when the file's BASE text, linted with
  this change's rules, already has at least that many reports: the change
  widened the rule and the count is old code under the new rule (#4476).

A count is one number per file and rule, so removing one report and adding
another in the same file keeps it. So every changed file is also linted at
the base and at the head (this change's rules, ESLint's Node API) and its
reports no directive suppressed are compared per rule by message, as a
multiset: a message the head has and the base does not FAILS (exit 1), no
bypass. A message names the value (the class, the hex, the px and its
property), not the position, so the same value moved within the file is
not caught (#4476).

It also FAILS (exit 1) on every changed file whose exemptions of a rule grew
against the base: more reports of that rule suppressed by an
``eslint-disable-next-line da/<rule> -- <reason>`` directive than the base
text has (as ESLint reports them in ``suppressedMessages``, linting the base
text and the head text), a new reason for that rule, or a suppressed report
whose message the base does not have (a value swapped on an exempted line).
Each such file is
listed per rule as ``file:line -- reason (N 個)``. Counting reports, not
directives, catches reports added on an already exempted line, a directive
moved to a line with more reports, and one directive over a multi-line
template literal. A renamed file's base text is linted under its old path,
so a file renamed into the lint scope (from tests/, or from a suffix ESLint
does not lint) starts from 0. The same value moved between exempted lines
of one file and rule keeps both the total and the messages and is not
caught.

An exemption that is meant to be there is let through by the PR body
(docs/internal/lint-policy.md §4), read from --pr-body-file or $PR_BODY,
with the lint-name ratchet-rules.json gives that rule (one per rule, so a
bypass names the kind of exemption it vouches for):

    bypass-lint: <the rule's "bypass" in ratchet-rules.json>
    reason: <why these exemptions are legitimate>

A bypass covers only that rule's exemption growth: the listing and the
reason are printed. A suppressions count that rose still fails.

Exit: 0 nothing grew (or only exemptions / a removed rule, each bypassed), 1 a
count rose, another rule is suppressed, a ratcheted rule was removed, or a
rule's exemptions grew without its bypass, 2 no verdict (git, the JSON, ratchet-rules.json, or the directive
listing failed).

Usage:
    python3 scripts/tools/lint/check_eslint_suppressions.py [--diff-base REF]
        [--pr-body-file PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import re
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
#: The tree whose changes are looked at. Which of those files a rule lints
#: is NOT decided here: the Node lister asks ESLint (isPathIgnored and the
#: config for the file), so there is no second copy of eslint.config.mjs's scope.
SCOPE_ROOTS = (PORTAL_REL,)
_RULES_DIR = REPO_ROOT / PORTAL_REL / "eslint-rules"
LISTER = _RULES_DIR / "list-suppressed-directives.mjs"
#: The ratcheted rules and each one's bypass lint-name (lint-policy §4).
#: The working tree's copy: eslint.config.mjs and the lister read the same.
RATCHET_REL = f"{PORTAL_REL}/eslint-rules/ratchet-rules.json"
RATCHET_JSON = REPO_ROOT / RATCHET_REL

Suppressions = Dict[str, Dict[str, int]]


class NoVerdict(Exception):
    """git, a suppressions file, ratchet-rules.json, or the directive
    listing failed: exit 2."""


#: The ratchet of a base that has no ratchet-rules.json. Historical, not a
#: second list of today's rules: before #4404 the file did not exist and the
#: palette rule, with its #4435 bypass name, was the only ratcheted rule. It
#: keeps a diff against such a base comparing (and guarding the removal of)
#: the palette rule instead of treating it as introduced.
LEGACY_RATCHET = {"da/no-tailwind-palette": "palette-exemption"}


def parse_ratchet(raw: str, where: str) -> Dict[str, str]:
    """``{rule: bypass lint-name}`` from ratchet-rules.json text; NoVerdict
    when it is not that shape (the lister would refuse it too)."""
    try:
        rules = json.loads(raw).get("rules")
    except (json.JSONDecodeError, AttributeError) as exc:
        raise NoVerdict(f"{where}: {exc}") from exc
    if not isinstance(rules, dict) or not rules:
        raise NoVerdict(f"{where}: \"rules\" must be a non-empty object")
    out: Dict[str, str] = {}
    for rule, entry in rules.items():
        bypass = entry.get("bypass") if isinstance(entry, dict) else None
        if not re.fullmatch(r"da/[a-z0-9-]+", rule) or not isinstance(bypass, str) \
                or not re.fullmatch(r"[a-z0-9-]+", bypass):
            raise NoVerdict(f"{where}: {rule!r} needs a da/<name> key and a [a-z0-9-] bypass")
        out[rule] = bypass
    if len(set(out.values())) != len(out):
        raise NoVerdict(f"{where}: two rules share a bypass lint-name")
    return out


def load_ratchet(path: Path | None = None) -> Dict[str, str]:
    """The working tree's ratchet-rules.json (what eslint.config.mjs and the
    lister read)."""
    path = RATCHET_JSON if path is None else path
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise NoVerdict(f"cannot read {path.name}: {exc}") from exc
    return parse_ratchet(raw, path.name)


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


def read_base_rules(base: str) -> Dict[str, str]:
    """The ratchet at ``base`` (``{rule: bypass lint-name}``): its
    ratchet-rules.json, or LEGACY_RATCHET when the file is not there. A rule
    ratcheted at the head but not here is introduced by this change: its
    counts and exemptions are the baseline being set, so they are listed, not
    compared. A rule ratcheted here but not at the head is removed (or
    renamed) by this change: see removed_rules()."""
    rel = RATCHET_REL
    listed = _git_ok(["ls-tree", "-z", "--name-only", base, "--", rel])
    if not listed.stdout.strip("\0"):
        return dict(LEGACY_RATCHET)
    shown = _git_ok(["show", f"{base}:{rel}"], binary=True)
    try:
        raw = shown.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NoVerdict(f"{base}:{rel}: not UTF-8: {exc}") from exc
    return parse_ratchet(raw, f"{base}:{rel}")


def removed_rules(rules: Dict[str, str], base_rules: Dict[str, str], label: str,
                  pr_body: str | None) -> bool:
    """A rule ratcheted at the base and not at the head takes its whole
    ratchet with it (its suppressions and directives can then go too), and a
    rename is a removal plus an introduction. Print each; True when one has no
    bypass of the lint-name the BASE gives it (the head no longer has one)."""
    failed = False
    for rule in sorted(set(base_rules) - set(rules)):
        name = base_rules[rule]
        print(f"{rule} is ratcheted at {label} but not in {RATCHET_REL}: this change removes "
              "(or renames) its ratchet.")
        reason = parse_bypass_tag(pr_body, name)
        if reason:
            print(f"⚠️  BYPASSED via PR body (bypass-lint: {name}): {reason}\n"
                  "   a reviewer must confirm the rule may leave the ratchet.\n")
            continue
        failed = True
        print(f"✗ removing a ratcheted rule needs, in the PR description "
              f"(docs/internal/lint-policy.md §4):\n    bypass-lint: {name}\n"
              "    reason: <why this rule leaves the ratchet>\n")
    return failed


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


def rises(head: Suppressions, base: Suppressions, renames: Dict[str, str],
          rules, base_rules=None) -> Tuple[List[str], List[Tuple[str, str, str, int, int]]]:
    """``(findings, rises)``: a finding per rule not in ``rules`` that is
    suppressed, and ``(head key, base key, rule, before, count)`` per file
    whose count of a rule is above its base count of that same rule
    (through ``renames``, head key -> base key; no base entry is 0). A rule
    not in ``base_rules`` (default: all of ``rules``) is introduced by this
    change and not compared."""
    findings: List[str] = []
    out: List[Tuple[str, str, str, int, int]] = []
    allowed = ", ".join(sorted(rules))
    base_rules = rules if base_rules is None else base_rules
    for path in sorted(head):
        for rule, count in sorted(head[path].items()):
            if rule not in rules:
                findings.append(f"{path}: {rule} is bulk-suppressed ({count}); only "
                                f"{allowed} may be — fix those reports instead")
                continue
            if rule not in base_rules:
                continue
            old = renames.get(path, path)
            before = base.get(old, {}).get(rule, 0)
            if count > before:
                out.append((path, old, rule, before, count))
    return findings, out


def compare(head: Suppressions, base: Suppressions, renames: Dict[str, str], rules,
            base_rules=None, base_text_counts: Dict[str, Counter] | None = None,
            notes: List[str] | None = None, changed=frozenset()) -> List[str]:
    """One line per finding: a rule not in ``rules`` is suppressed, or a
    file's count of a rule is above its base count of that same rule (see
    rises()). A rise is not a finding when the file's BASE text, linted with
    this change's rules (``base_text_counts``, by repo path), already has at
    least that many reports: the rule itself was widened by this change, and
    the new count is the old code under the new rule (#4476). It is listed
    in ``notes`` for a reviewer instead. A changed file's reports with a
    value the base does not have are caught by new_reports() whatever the
    counts say; a value the base already has, moved within a changed file
    (``changed``: repo paths), cannot be told from the widening, and the
    note says so instead of calling it old code."""
    findings, rose = rises(head, base, renames, rules, base_rules)
    base_text_counts = base_text_counts or {}
    for path, old, rule, before, count in rose:
        via = f" (renamed from {old})" if old != path else ""
        had = base_text_counts.get(f"{PORTAL_REL}/{path}", Counter()).get(rule, 0)
        if count <= had:
            if notes is not None and f"{PORTAL_REL}/{path}" in changed:
                notes.append(f"{path}{via}: {rule} count rose {before} -> {count}, no more than "
                             f"the base text has under this change's rules ({had}); the file "
                             "changed, and a value the base has moved within it cannot be told "
                             "apart: check its diff")
            elif notes is not None:
                notes.append(f"{path}{via}: {rule} count rose {before} -> {count}; the file did "
                             f"not change and its text already has {had} under this change's "
                             "rules (rule widened, not new code)")
            continue
        findings.append(f"{path}{via}: {rule} count rose {before} -> {count} "
                        f"against the diff base")
    return findings


def _utf8_or_none(raw: bytes) -> str | None:
    """The text, or None when it is not UTF-8: a binary file outside the lint
    scope is fine; ESLint (the lister) refuses one that is in scope."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def lint_texts(base: str, chg: List[Tuple[str, str | None, str | None]]) -> Dict[str, Dict]:
    """Lint each file of ``chg`` as it is in the working tree (``head:<new>``)
    and as it was at ``base`` (``base:<new>``, under its old path), with the
    working tree's rules; the lister's result per key. A file the working
    tree no longer has, or that has no old path, has no such key."""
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
            # rules linted at the base. A file renamed into the scope (from
            # tests/, or from a suffix ESLint does not lint) comes back
            # "skipped" and counts 0, so its exemptions all count as new.
            items.append({"key": f"base:{new}", "filePath": _portal_key(old),
                          "text": _utf8_or_none(shown.stdout)})
    if not any(k["key"].startswith("head:") for k in items):
        return {}
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise NoVerdict(f"{node.reason}; the directive listing did not run")
    result = _lib_engine.run(node, "eslint-directives", [str(LISTER)],
                             stdin_text=json.dumps(items), timeout=300,
                             cwd=str(REPO_ROOT / PORTAL_REL),
                             expect={"keys": [i["key"] for i in items]})
    if isinstance(result, _lib_engine.NoVerdict):
        raise NoVerdict(f"{result.message()}\nthe directive listing did not run")
    by_key = {r["key"]: r for r in result.data}
    fatal = [f"{k}: {r['fatal']}" for k, r in by_key.items() if r["fatal"]]
    if fatal:
        raise NoVerdict("eslint could not parse " + "; ".join(fatal))
    return by_key


def _sides(by_key: Dict[str, Dict]):
    """``(path, head result, base result or None)`` for every linted head
    text; a base the rules skip (renamed into the scope) is None."""
    for key in sorted(k for k in by_key if k.startswith("head:")):
        if by_key[key]["skipped"]:
            continue
        path = key[len("head:"):]
        base_r = by_key.get(f"base:{path}")
        yield path, by_key[key], (None if base_r is None or base_r["skipped"] else base_r)


def directive_growth(by_key: Dict[str, Dict]) -> List[Dict]:
    """Changed files whose exemptions of a rule grew against the base: more
    reports of that rule suppressed by a directive than the base text has, a
    reason for that rule the base does not have, or a suppressed report the
    base does not have (by its message: one exempted value swapped for
    another, #4476) — each a multiset.
    ``[{path, rule, base, head, entries: [(line, reason, count)]}]``, one per
    file and rule, entries being every head directive of that file and rule
    — counting reports, not directives, catches reports added on an already
    exempted line and one directive covering a multi-line template."""
    out: List[Dict] = []
    for path, head_r, base_r in _sides(by_key):
        head_all = head_r["directives"]
        base_all = [] if base_r is None else base_r["directives"]
        for rule in sorted({d["rule"] for d in head_all}):
            head_d = [d for d in head_all if d["rule"] == rule]
            base_d = [d for d in base_all if d["rule"] == rule]
            head_n = sum(d["count"] for d in head_d)
            base_n = sum(d["count"] for d in base_d)
            new_reason = Counter(d["reason"] for d in head_d) - Counter(d["reason"] for d in base_d)
            new_value = (Counter(m for d in head_d for m in d["messages"])
                         - Counter(m for d in base_d for m in d["messages"]))
            if head_n > base_n or new_reason or new_value:
                out.append({"path": path, "rule": rule, "base": base_n, "head": head_n,
                            "entries": [(d["line"], d["reason"], d["count"])
                                        for d in sorted(head_d, key=lambda d: d["line"])],
                            "new": sorted(new_value.elements())})
    return out


def new_reports(by_key: Dict[str, Dict], base_rules) -> List[str]:
    """One finding per report of a rule (ratcheted at the base) that a
    changed file has and its base text does not, compared by message per
    file and rule (#4476). The suppressions count is one number per file and
    rule, so a report removed in one place pays for a different one added in
    another; the message names the value (the class, the hex, the px and its
    property), so that swap is caught. The same value moved within the file
    keeps its message and is not."""
    findings: List[str] = []
    for path, head_r, base_r in _sides(by_key):
        base_all = [] if base_r is None else base_r["reports"]
        for rule in sorted({p["rule"] for p in head_r["reports"]} & set(base_rules)):
            added = (Counter(p["message"] for p in head_r["reports"] if p["rule"] == rule)
                     - Counter(p["message"] for p in base_all if p["rule"] == rule))
            for message in sorted(added.elements()):
                findings.append(f"{path}: new {rule} report not in the diff base: {message}")
    return findings


def base_report_counts(by_key: Dict[str, Dict]) -> Dict[str, Counter]:
    """``{repo path: Counter(rule -> reports)}`` of each linted file's BASE
    text under the working tree's rules (the reports no directive
    suppressed)."""
    out: Dict[str, Counter] = {}
    for path, _head_r, base_r in _sides(by_key):
        out[path] = Counter(p["rule"] for p in ([] if base_r is None else base_r["reports"]))
    return out


def list_directives(base: str, chg: List[Tuple[str, str | None, str | None]]) -> List[Dict]:
    """directive_growth() of the changed files (see lint_texts)."""
    return directive_growth(lint_texts(base, chg))


def _read_pr_body(pr_body_file: str | None) -> str | None:
    """Read PR body from --pr-body-file or $PR_BODY env var."""
    if pr_body_file:
        try:
            return Path(pr_body_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            print(f"WARN: cannot read --pr-body-file {pr_body_file}: {e}", file=sys.stderr)
    return os.environ.get("PR_BODY") or None


def _report_exemptions(added: List[Dict], rules: Dict[str, str], base_rules,
                       label: str, pr_body: str | None) -> bool:
    """Print each rule's exemption growth; True when a rule's growth has no
    bypass of its own lint-name in the PR body. A rule not ratcheted at the
    base is introduced by this change: its exemptions are listed as the
    baseline and do not fail."""
    failed = False
    for rule in sorted({a["rule"] for a in added}):
        grown = [a for a in added if a["rule"] == rule]
        name = rules.get(rule)
        print(f"{rule} reports suppressed by directives grew against {label}:")
        for entry in grown:
            print(f"  {entry['path']}: {entry['base']} -> {entry['head']} suppressed")
            for line, reason, count in entry["entries"]:
                print(f"    {entry['path']}:{line}  -- {reason} ({count} 個)")
            for message in entry.get("new", []):
                print(f"    not exempted at the base: {message}")
        if rule not in base_rules:
            print(f"\nnote: {rule} is not ratcheted at {label} (this change introduces it);\n"
                  "   the exemptions above are its baseline. A reviewer must confirm each one.\n")
            continue
        bypass_reason = parse_bypass_tag(pr_body, name) if name else None
        if bypass_reason:
            print(f"\n⚠️  BYPASSED via PR body (bypass-lint: {name}): {bypass_reason}\n"
                  f"   {len(grown)} file(s) above are author-acknowledged; a reviewer must "
                  "confirm each exemption.")
        else:
            failed = True
            print(f"\n✗ {len(grown)} file(s) with more {rule} exemptions than {label}.\n"
                  "Use a --da-* token instead. If the exemption is deliberate, add to the\n"
                  "PR description (docs/internal/lint-policy.md §4):\n"
                  f"    bypass-lint: {name}\n"
                  "    reason: <why these exemptions are legitimate>")
        print()
    return failed


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--diff-base", default=None,
                        help="Base ref (default: LINT_DIFF_BASE / GITHUB_BASE_REF / origin/main merge base).")
    parser.add_argument("--pr-body-file", default=None,
                        help="File holding the PR body (default: $PR_BODY); a "
                             "`bypass-lint: <rule's lint-name>` block there (ratchet-rules.json) "
                             "lets that rule's exemption growth through.")
    args = parser.parse_args(argv)

    try:
        base, label = resolve_diff_base_labeled(args.diff_base)
    except DiffBaseMissingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    try:
        rules = load_ratchet()
        base_rules = read_base_rules(base)
        head = read_head()
        base_supp = read_base(base)
        chg = changes(base)
        renames = {_portal_key(new): _portal_key(old)
                   for status, old, new in chg if status == "R" and old and new}
        # A file whose count rose but whose text did not change is linted
        # too: its base text under this change's rules tells a widened rule
        # from a hand-edited count.
        changed = {new for _s, _o, new in chg if new}
        # (No base suppressions: nothing is compared, so nothing to excuse.)
        _f, rose = rises(head, base_supp, renames, rules, base_rules) \
            if base_supp is not None else ([], [])
        extra = sorted({f"{PORTAL_REL}/{p}" for p, _o, _r, _b, _c in rose} - changed)
        extra_chg: List[Tuple[str, str | None, str | None]] = []
        for p in extra:
            if not (REPO_ROOT / p).is_file():
                continue
            at_base = _git_ok(["ls-tree", "-z", "--name-only", base, "--", p]).stdout.strip("\0")
            # Not at the base (an untracked file): nothing to excuse the rise with.
            extra_chg.append(("M", p, p) if at_base else ("A", None, p))
        by_key = lint_texts(base, chg + extra_chg)
        added = directive_growth(by_key)
        reports = new_reports(by_key, base_rules)
    except NoVerdict as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    pr_body = _read_pr_body(args.pr_body_file)
    exemptions_fail = bool(added) and _report_exemptions(
        added, rules, base_rules, label, pr_body)
    exemptions_fail = removed_rules(rules, base_rules, label, pr_body) or exemptions_fail

    if base_supp is None:
        print(f"note: {SUPPRESSIONS_REL} does not exist at {label}; nothing to compare "
              "(the change that introduces it).")
        return EXIT_VIOLATION if exemptions_fail else EXIT_OK

    notes: List[str] = []
    findings = compare(head, base_supp, renames, rules, base_rules,
                       base_report_counts(by_key), notes, changed) + reports
    if notes:
        print("note: counts that rose no higher than the base text's own reports under this "
              "change's rules (a widened rule); they are the new baseline. A reviewer must "
              "confirm:")
        for line in notes:
            print(f"  {line}")
    for rule in sorted(set(rules) - set(base_rules)):
        n = sum(c.get(rule, 0) for c in head.values())
        print(f"note: {rule} is not ratcheted at {label} (this change introduces it); "
              f"its {n} suppression(s) are the baseline, not compared.")
    totals = ", ".join(f"{r} {sum(c.get(r, 0) for c in head.values())}" for r in sorted(rules))
    if not findings:
        print(f"✓ ESLint suppressions: no file above {label} ({totals}).")
        return EXIT_VIOLATION if exemptions_fail else EXIT_OK
    for line in findings:
        print(f"  {line}")
    print(f"\n✗ {len(findings)} ESLint suppression finding(s) against {label}.\n"
          "New reports are blocked: use a --da-* token, or\n"
          "`// eslint-disable-next-line da/<rule> -- <reason>` on a deliberate line\n"
          "(with that rule's `bypass-lint:` name from ratchet-rules.json in the PR body,\n"
          "docs/internal/lint-policy.md §4). Do not absorb them with `--suppress-rule`;\n"
          "after a rename, re-run `make eslint-suppressions` (the old key maps to the new one here).")
    return EXIT_VIOLATION


if __name__ == "__main__":
    _lib_exitcodes.run(main)
