#!/usr/bin/env python3
"""check_eslint_suppressions.py — the portal ESLint ratchets may only go down (#4292, #4404, #4887).

The portal's ratcheted ESLint rules (tools/portal/eslint-rules/; which
rules is ``ratchet-rules.json`` alone) report raw palette classes,
hardcoded hex colors, hardcoded px in style objects and the saturated
error/warning token used as text in the portal source.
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
  a rename is a removal plus an introduction) is a note: the
  ratchet-rules.json diff is where that is reviewed.
* No suppressions file at the base (the change that introduces it): nothing
  to compare, a note. A rule not in the base's ratchet-rules.json (the
  change that introduces that rule; a base without the file ratchets only
  da/no-tailwind-palette) is its own baseline: its counts are listed with a
  note, not compared.
* A rise is a note, not a finding, when the file's BASE text, linted with
  this change's rules, already has at least that many reports: the change
  widened the rule and the count is old code under the new rule (#4476).

A count is one number per file and rule, so removing one report and adding
another in the same file keeps it. So every changed file is also linted at
the base and at the head (this change's rules, ESLint's Node API) and its
reports no directive suppressed are compared per rule by message, as a
multiset: a message the head has and the base does not FAILS (exit 1). A
message names the value (the class, the hex, the px and its property), not
the position, so the same value moved within the file is not caught (#4476).

A deliberate line takes ``eslint-disable-next-line da/<rule> -- <reason>``.
Every report such a directive suppresses, in every file ESLint lints under
tools/portal (tracked, or untracked and not ignored), is recorded by file,
rule and message in the directive baseline
(``tools/portal/eslint-directive-baseline.json``, written by
``make eslint-suppressions``; the shape of PHPStan's baseline). The tree
must match it exactly, so it FAILS (exit 1) on a suppressed report the
baseline does not have (a new directive, more reports on an exempted line,
a value swapped on one, a file renamed into the lint scope) and on a
baseline entry no directive suppresses any more. A new exemption is
reviewed as the directive and the baseline line in the same diff (#4887:
no PR-description release).

Exit: 0 nothing grew, 1 a count rose, another rule is suppressed, a new
report, or the directive baseline is out of step, 2 no verdict (git, a
JSON file, ratchet-rules.json, or the ESLint listing failed).

Usage:
    python3 scripts/tools/lint/check_eslint_suppressions.py [--diff-base REF]
    python3 scripts/tools/lint/check_eslint_suppressions.py --write-baseline
"""
from __future__ import annotations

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
import _lib_input  # noqa: E402
import _lib_output  # noqa: E402
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lint_helpers import (  # noqa: E402
    DiffBaseMissingError,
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
#: The ratcheted rules. The working tree's copy: eslint.config.mjs and the
#: lister read the same.
RATCHET_REL = f"{PORTAL_REL}/eslint-rules/ratchet-rules.json"
RATCHET_JSON = REPO_ROOT / RATCHET_REL
#: Every report a directive suppresses, by file, rule and message (#4887).
BASELINE_REL = f"{PORTAL_REL}/eslint-directive-baseline.json"

Suppressions = Dict[str, Dict[str, int]]
Baseline = Dict[str, Dict[str, List[str]]]


class NoVerdict(Exception):
    """git, a JSON file, ratchet-rules.json, or the ESLint listing failed:
    exit 2."""


#: The ratchet of a base that has no ratchet-rules.json. Historical, not a
#: second list of today's rules: before #4404 the file did not exist and the
#: palette rule was the only ratcheted rule. It keeps a diff against such a
#: base comparing the palette rule instead of treating it as introduced.
LEGACY_RATCHET = frozenset({"da/no-tailwind-palette"})

_RULE = re.compile(r"da/[a-z0-9-]+")


def parse_ratchet(raw: str, where: str, *, at_base: bool = False) -> frozenset:
    """The rule names from ratchet-rules.json text: ``{"rules": ["da/<name>",
    ...]}``; NoVerdict when it is not that shape (eslint.config.mjs refuses
    it too). A base from before #4887 has ``{"rules": {"da/<name>": {"bypass":
    ...}}}``; ``at_base`` reads its keys."""
    try:
        rules = json.loads(raw).get("rules")
    except (json.JSONDecodeError, AttributeError) as exc:
        raise NoVerdict(f"{where}: {exc}") from exc
    if at_base and isinstance(rules, dict):
        rules = list(rules)
    if not isinstance(rules, list) or not rules:
        raise NoVerdict(f"{where}: \"rules\" must be a non-empty list of da/<name>")
    if not all(isinstance(r, str) and _RULE.fullmatch(r) for r in rules):
        raise NoVerdict(f"{where}: every rule must be a da/<name> string: {rules!r}")
    if len(set(rules)) != len(rules):
        raise NoVerdict(f"{where}: a rule is listed twice")
    return frozenset(rules)


def load_ratchet(path: Path | None = None) -> frozenset:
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


def read_base_rules(base: str) -> frozenset:
    """The rules ratcheted at ``base``: its ratchet-rules.json, or
    LEGACY_RATCHET when the file is not there. A rule ratcheted at the head
    but not here is introduced by this change: its counts are the baseline
    being set, so they are listed, not compared. A rule ratcheted here but
    not at the head is removed (or renamed) by this change: see
    removed_rules()."""
    rel = RATCHET_REL
    listed = _git_ok(["ls-tree", "-z", "--name-only", base, "--", rel])
    if not listed.stdout.strip("\0"):
        return LEGACY_RATCHET
    shown = _git_ok(["show", f"{base}:{rel}"], binary=True)
    try:
        raw = shown.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NoVerdict(f"{base}:{rel}: not UTF-8: {exc}") from exc
    return parse_ratchet(raw, f"{base}:{rel}", at_base=True)


def removed_rules(rules, base_rules, label: str) -> None:
    """A rule ratcheted at the base and not at the head takes its whole
    ratchet with it (its suppressions and directives can then go too), and a
    rename is a removal plus an introduction. Each is a note: the
    ratchet-rules.json diff is the change a reviewer approves (#4887)."""
    for rule in sorted(set(base_rules) - set(rules)):
        print(f"note: {rule} is ratcheted at {label} but not in {RATCHET_REL}: this change "
              "removes (or renames) its ratchet.")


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
    return _lint(items)


def _lint(items: List[Dict]) -> Dict[str, Dict]:
    """The lister's result per key for ``[{key, filePath, text}]``;
    NoVerdict when it did not run or could not parse a text."""
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise NoVerdict(f"{node.reason}; the ESLint listing did not run")
    result = _lib_engine.run(node, "eslint-directives", [str(LISTER)],
                             stdin_text=json.dumps(items), timeout=300,
                             cwd=str(REPO_ROOT / PORTAL_REL),
                             expect={"keys": [i["key"] for i in items]})
    if isinstance(result, _lib_engine.NoVerdict):
        raise NoVerdict(f"{result.message()}\nthe ESLint listing did not run")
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


def tree_files() -> List[str]:
    """Every file under tools/portal a commit could carry (tracked, or
    untracked and not ignored) that is there in the working tree. Which of
    them ESLint lints is the lister's answer, not decided here."""
    proc = _git_ok(["ls-files", "-z", "--cached", "--others", "--exclude-standard",
                    "--", *SCOPE_ROOTS])
    return sorted({p for p in proc.stdout.split("\0") if p and (REPO_ROOT / p).is_file()})


def tree_exemptions() -> Baseline:
    """``{portal path: {rule: [message, ...]}}``: every report of a ratcheted
    rule an ``eslint-disable-next-line`` directive suppresses, in every file
    of tree_files() ESLint lints, messages sorted (a multiset)."""
    items = []
    for rel in tree_files():
        try:
            raw = (REPO_ROOT / rel).read_bytes()
        except OSError as exc:
            raise NoVerdict(f"cannot read {rel}: {exc}") from exc
        items.append({"key": rel, "filePath": _portal_key(rel), "text": _utf8_or_none(raw)})
    out: Baseline = {}
    if not items:
        return out
    for rel, r in sorted(_lint(items).items()):
        if r["skipped"]:
            continue
        for d in r["directives"]:
            out.setdefault(_portal_key(rel), {}).setdefault(d["rule"], []).extend(d["messages"])
    for rules in out.values():
        for msgs in rules.values():
            msgs.sort()
    return out


def render_baseline(tree: Baseline) -> str:
    """The baseline's one text: paths and rules sorted, messages sorted."""
    ordered = {p: {r: sorted(tree[p][r]) for r in sorted(tree[p])} for p in sorted(tree)}
    return _lib_exitcodes.encode_json(ordered) + "\n"


def read_baseline(path: Path | None = None) -> Baseline:
    """The directive baseline; NoVerdict when it is missing or not
    ``{path: {rule: [message, ...]}}``."""
    path = REPO_ROOT / BASELINE_REL if path is None else path
    try:
        data = _lib_input.decode_bytes(path.read_bytes(), fmt="json", name=BASELINE_REL)
    except FileNotFoundError as exc:
        raise NoVerdict(f"{BASELINE_REL} is missing: run `make eslint-suppressions`") from exc
    except (OSError, _lib_input.DocumentError) as exc:
        raise NoVerdict(f"cannot read {BASELINE_REL}: {exc}") from exc
    if not (isinstance(data, dict)
            and all(isinstance(k, str) and isinstance(rules, dict) and rules
                    and all(isinstance(r, str) and isinstance(m, list) and m
                            and all(isinstance(x, str) for x in m)
                            for r, m in rules.items())
                    for k, rules in data.items())):
        raise NoVerdict(f"{BASELINE_REL}: not an object of {{path: {{rule: [message, ...]}}}}")
    return data


def baseline_findings(tree: Baseline, baseline: Baseline) -> List[str]:
    """One line per suppressed report the baseline does not record, and per
    baseline entry no directive suppresses (both by file, rule and
    message, as a multiset)."""
    out: List[str] = []
    for path in sorted(set(tree) | set(baseline)):
        have, want = tree.get(path, {}), baseline.get(path, {})
        for rule in sorted(set(have) | set(want)):
            h, w = Counter(have.get(rule, [])), Counter(want.get(rule, []))
            for m in sorted((h - w).elements()):
                out.append(f"{path}: {rule} exempted by a directive, not in the baseline: {m}")
            for m in sorted((w - h).elements()):
                out.append(f"{path}: {rule} in the baseline, no directive exempts it: {m}")
    return out


def _report_baseline(drift: List[str]) -> None:
    for line in drift:
        print(f"  {line}")
    print(f"\n✗ {len(drift)} directive exemption(s) out of step with {BASELINE_REL}.\n"
          "A deliberate `// eslint-disable-next-line da/<rule> -- <reason>` is recorded there:\n"
          "run `make eslint-suppressions` and commit the baseline with the directive, so the\n"
          "exemption is reviewed in the diff (#4887; ADR-500). Untracked files that git\n"
          "does not ignore count too: commit them with the baseline, or the check fails in CI.\n")


def main(argv: List[str] | None = None) -> int:
    parser = _lib_exitcodes.ToolArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--diff-base", default=None,
                        help="Base ref (default: LINT_DIFF_BASE / GITHUB_BASE_REF / origin/main merge base).")
    parser.add_argument("--write-baseline", action="store_true",
                        help=f"Rewrite {BASELINE_REL} from the working tree and exit "
                             "(make eslint-suppressions).")
    args = parser.parse_args(argv)

    if args.write_baseline:
        try:
            text = render_baseline(tree_exemptions())
            _lib_output.write_repo_artifact(REPO_ROOT / BASELINE_REL, text)
        except (NoVerdict, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        print(f"wrote {BASELINE_REL}")
        return EXIT_OK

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
        baseline = read_baseline()  # before the lint: a bad baseline is rc 2 at once
        drift = baseline_findings(tree_exemptions(), baseline)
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
        reports = new_reports(by_key, base_rules)
    except NoVerdict as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    removed_rules(rules, base_rules, label)
    if drift:
        _report_baseline(drift)

    if base_supp is None:
        print(f"note: {SUPPRESSIONS_REL} does not exist at {label}; nothing to compare "
              "(the change that introduces it).")
        return EXIT_VIOLATION if drift else EXIT_OK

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
        return EXIT_VIOLATION if drift else EXIT_OK
    for line in findings:
        print(f"  {line}")
    print(f"\n✗ {len(findings)} ESLint suppression finding(s) against {label}.\n"
          "New reports are blocked: use a --da-* token, or\n"
          "`// eslint-disable-next-line da/<rule> -- <reason>` on a deliberate line\n"
          f"(recorded in {BASELINE_REL} by `make eslint-suppressions`). Do not absorb\n"
          "them with `--suppress-rule`; after a rename, re-run `make eslint-suppressions`\n"
          "(the old key maps to the new one here).")
    return EXIT_VIOLATION


if __name__ == "__main__":
    _lib_exitcodes.run(main)
