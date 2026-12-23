#!/usr/bin/env python3
"""check_alert_for_floor.py — Alert `for` floor: a tenant alert waits at least 1m, one that reads a tenant threshold at least 2m (#5089).

WHY: `for: 15s` or `30s` is one or two samples at the usual scrape
intervals, so a single slow scrape or a one-sample spike notifies. The floor
is a rule over the packs instead of a number chosen per alert, so a new alert
cannot bring the short wait back.

RULE (tenant rule packs, `_lib_consumer_read.tenant_rule_pack_files`, read
the way Prometheus' rule loader reads them):
  - an alert that reads a tenant threshold (`tenant(_version)?:alert_threshold:*`,
    directly or through recording rules) has `for` >= 2m;
  - any other alert has `for` >= 1m; no `for` counts as 0.
  Which alerts read a threshold is decided by check_critical_tier_twins, not
  a second time here; a rule that compares with `user_threshold` itself,
  without that record, is judged as any other alert. The compiled custom-alerts pack is left out: a tenant
  chooses `for` there.

Exemptions (lint-policy.md §5): an alert whose condition is already an event
or a window, so that waiting only delays the notification, takes an entry in
lint-exemptions.toml with ``lint = "alert-for-floor"``, the pack's path and a
``match`` that is a substring of the reported finding: ``- alert: <name>`` or
the alert's ``summary``. Every pack is read whole on every run, so an entry
for an alert that meets the floor is stale and fails the run.

Lint class: (b), see docs/internal/lint-policy.md §2.

Usage:   python3 scripts/tools/lint/check_alert_for_floor.py [--ci]
Exit:    0 clean | 1 findings or a stale exemption (with --ci) | 2 caller error
         (a rule file Prometheus would not load, no da-read, an unreadable
         lint-exemptions.toml, a threshold reference that cannot be judged)
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
import _lib_consumer_read  # noqa: E402
import check_critical_tier_twins as twins  # noqa: E402
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]

FLOOR_SECONDS = 60
THRESHOLD_FLOOR_SECONDS = 120

_UNIT_SECONDS = {"y": 365 * 86400, "w": 7 * 86400, "d": 86400, "h": 3600, "m": 60,
                 "s": 1, "ms": 0.001}
_DURATION = re.compile(r"(\d+)(ms|[ywdhms])")


def seconds(duration: "str | None") -> float:
    """A `for` as Prometheus' rule loader prints it, in seconds; None is 0."""
    text = str(duration or "0s")
    if text == "0":
        return 0
    if not re.fullmatch(f"(?:{_DURATION.pattern})+", text):
        raise ValueError(f"not a Prometheus duration: {text!r}")
    return sum(int(n) * _UNIT_SECONDS[u] for n, u in _DURATION.findall(text))


def scope_files() -> list[Path]:
    """The rule packs judged: the tenant packs that are written by hand."""
    packs = _lib_consumer_read.tenant_rule_pack_files(
        REPO_ROOT / _lib_consumer_read.RULE_PACKS.directory)
    return [Path(p) for p in packs
            if _lib_consumer_read.RULE_PACKS.member(p) not in _lib_consumer_read.COMPILED_PACKS]


def in_exemption_scope(rel: str) -> bool:
    """Whether this lint reads *rel*: ``scope_files``, nothing else."""
    return (REPO_ROOT / rel).resolve() in {p.resolve() for p in scope_files()}


def finding_text(rule: "twins.Rule") -> str:
    """What an exemption's ``match`` is looked up in."""
    return f"- alert: {rule.name}\n{rule.annotations.get('summary', '')}"


def below_floor(rules: "list[twins.Rule]") -> "list[tuple[twins.Rule, int, bool]]":
    """(alert, its floor in seconds, reads a threshold) for each alert under it."""
    ix = twins.Index(rules)
    if ix.problems:
        raise ValueError("; ".join(ix.problems))
    out = []
    for r in ix.alerts():
        reads = bool(ix.tiers(r))
        floor = THRESHOLD_FLOOR_SECONDS if reads else FLOOR_SECONDS
        if seconds(r.for_) < floor:
            out.append((r, floor, reads))
    return out


def main() -> int:
    try_utf8_stdout()
    ap = ToolArgumentParser(description=i18n_text(
        "告警 `for` 下限：租戶告警至少 1m，讀租戶門檻的至少 2m（#5089）",
        "Alert `for` floor: a tenant alert waits at least 1m, one that reads a "
        "tenant threshold at least 2m (#5089)"))
    ap.add_argument("--ci", action="store_true",
                    help=i18n_text("有任何違規即 exit 1", "exit 1 on any violation"))
    args = ap.parse_args()

    try:
        exemptions = LintExemptions("alert-for-floor", scope="full")
        read = {p.resolve().relative_to(REPO_ROOT).as_posix() for p in scope_files()}
        short = [f for f in below_floor(twins.collect_rules(REPO_ROOT)) if f[0].file in read]
    except (ExemptionFileError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except _lib_consumer_read.ConsumerReadError as e:
        print(f"ERROR: {_lib_consumer_read.error_text(e)}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    findings = [f for f in short if not exemptions.exempt(f[0].file, finding_text(f[0]))]
    for r, floor, reads in findings:
        what = "reads a tenant threshold" if reads else "is a tenant alert"
        print(f"{r.file}: {r.name}: `for: {r.for_ or '0s'}` — it {what}, so it waits at "
              f"least {floor // 60}m", file=sys.stderr)
    if findings:
        print("\nRaise `for`. If the condition is already an event or a window, so that\n"
              "waiting only delays the notification, add an entry to lint-exemptions.toml\n"
              "(lint = \"alert-for-floor\", path, match, reason; lint-policy.md §5).",
              file=sys.stderr)
    stale = exemptions.unmatched(read)
    if stale:
        print(stale_message(stale), file=sys.stderr)
    if findings or stale:
        return EXIT_VIOLATION if args.ci else EXIT_OK
    print(f"OK: every alert of {len(read)} tenant rule packs meets the `for` floor "
          f"({len(exemptions.used)} exempted)")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
