#!/usr/bin/env python3
"""runtime_audit.py — Git rule-packs ↔ Prometheus runtime reconciliation (#747).

The genuinely-missing reconciliation leg: a READ-ONLY, on-demand hard
comparison between the rules DECLARED in Git (``rule-packs/rule-pack-*.yaml``)
and the rules Prometheus has actually LOADED (``GET /api/v1/rules``).

Why this exists (and why it is NOT a controller)
-------------------------------------------------
#747 set out to give orphan detection an active reconciliation instead of
relying on metric-observed signals (a ``version_orphaned`` sentinel was
planned in #423 but never built). The design converged (see
docs/custom-rule-governance.md §7.1 "Runtime 對帳邊界") on the repo's
established silent-failure idiom — same as #631 (phantom reload), #643
(silent parse fail), #652 (cardinality truncation):

    detect → report (exit code / metric) → a HUMAN decides.

Explicitly REJECTED: self-healing / a standing reconciliation Operator. A
controller with cluster write authority (a) reintroduces the rejected
machine-writes-human-plane antipattern and (b) becomes a 4th stateful SoT
that itself drifts/OOMs — the observer-paradox recursed one level up.

So this tool is a read-only diagnostic *button*, not a daemon:
  - incident-response: ``da-tools runtime-audit --prometheus http://localhost:9090``
    (via ``kubectl port-forward`` / ``exec`` — zero new infra)
  - CI / scheduled gate: add ``--ci`` (exit 1 on drift)
  - offline / unit-test: ``--runtime-json fixture.json`` (no live cluster)

What it catches (that existing signals are blind to)
----------------------------------------------------
``/api/v1/rules`` reports per-rule ``health`` + ``lastError``, so the audit is
a hard load-state comparison, not a soft "does a series exist" inference:

  MISSING    declared in Git, absent in runtime  → reload fail / projected-
             volume lag / hand-deleted configmap. (gates in --ci)
  UNHEALTHY  loaded but health == "err"           → rule evaluates with an
             error (lastError); series-observation cannot tell this apart
             from "metric legitimately absent". (gates in --ci) NOTE: a
             transient "unknown" health — a rule that loaded but has not
             evaluated yet (e.g. just after a reload) — is deliberately NOT
             flagged, to avoid false-positives on a freshly-reloaded server.
  ORPHAN     loaded but no longer declared in Git → stale rule survives in
             the cluster (the #747 core case). Scoped to DECLARED groups so
             unrelated infra rules are not flagged. (warn; --strict-orphan
             promotes to a --ci gate)

Scope (MVP — kept deliberately narrow)
--------------------------------------
- Two-way: Git rule-pack files ↔ Prometheus runtime. The intermediate
  ConfigMap/projected-volume leg is phase-2 (Git↔ConfigMap PR-time drift is
  already a hard CI gate: the ci.yml "Rule-pack configmap drift" step).
- Presence + health only. ``expr`` drift is phase-2: Prometheus reformats
  expressions on load, so a naive string compare false-positives; doing it
  right needs PromQL-aware normalization.

Known limitations (honest boundaries — not claimed away)
--------------------------------------------------------
- ``declared`` = every ``rule-pack-*.yaml`` in ``--rule-packs-dir``. Platform
  packs can be SELECTIVELY enabled (projected-volume ``optional``); a
  deployment that loads only a subset will see the disabled packs reported as
  MISSING. Lever: point ``--rule-packs-dir`` at only the enabled packs. (The
  ORPHAN direction is unaffected — it is scoped to declared groups.)
- ``declared`` includes the platform pack (``rule-pack-platform.yaml``, #1595).
  Under the Prometheus Operator, ``operator-generate`` emits it without the
  rules whose metric source a kube-prometheus-stack install lacks (#1595 D1b;
  it names them on stderr and in the PrometheusRule's
  ``dynamic-alerting.io/operator-excluded-rules`` annotation), so exactly
  those rules are reported MISSING there: they really are not running.
- Rule identity is ``(group, name)``. A pathological same-group collision
  (a ``record:`` and an ``alert:`` sharing one name in one group) is not
  distinguished; conventional naming (``level:metric:op`` vs ``CamelCase``)
  makes this effectively impossible in practice, so it is documented, not
  guarded.
- Single Prometheus endpoint per run. A sharded / federated topology
  (rule-pack-split edge vs central) requires pointing ``--prometheus`` at the
  instance that actually loads the packs in ``--rule-packs-dir``.

Usage:
    da-tools runtime-audit --prometheus http://localhost:9090
    da-tools runtime-audit --prometheus URL --ci          # CI/scheduled gate
    da-tools runtime-audit --prometheus URL --strict-orphan
    da-tools runtime-audit --runtime-json rules.json      # offline (fixture)
    da-tools runtime-audit --prometheus URL --json        # machine-readable

Exit codes (canonical, see scripts/tools/_lib_exitcodes.py):
    0  clean (or findings present but not in --ci mode)
    1  drift found AND --ci (MISSING/UNHEALTHY always; ORPHAN if --strict-orphan)
    2  caller error — cannot reach Prometheus / no runtime source / bad input
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import lookup  # noqa: E402  (the one text-table lookup)
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_validation import url_type  # noqa: E402
from _lib_prometheus import QueryError, prometheus_rules, rules_groups  # noqa: E402
import _lib_consumer_read  # noqa: E402  (#3206: rule packs as Prometheus reads them)
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, CallerError, Report)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_input  # noqa: E402  (#3462: what --rule-packs-dir selects)

# Finding categories.
MISSING = "MISSING"
UNHEALTHY = "UNHEALTHY"
ORPHAN = "ORPHAN"

# i18n strings.
STRINGS = {
    "title": {
        "zh": "Dynamic Alerting — Runtime 規則對帳 (#747)",
        "en": "Dynamic Alerting — Runtime Rule Audit (#747)",
    },
    "result": {
        "zh": "結果",
        "en": "Result",
    },
    "clean": {
        "zh": "已一致 — 每條宣告規則皆已載入且健康",
        "en": "in sync — every declared rule loaded and healthy",
    },
    "missing_d": {
        "zh": "Git 已宣告但 Prometheus 未載入",
        "en": "declared in Git but NOT loaded in Prometheus",
    },
    "unhealthy_d": {
        "zh": "已載入但評估出錯",
        "en": "loaded but evaluating with an error",
    },
    "orphan_d": {
        "zh": "已載入但 Git 不再宣告（孤兒殘留）",
        "en": "loaded but no longer declared in Git (stale)",
    },
    "cat_missing": {
        "zh": "缺漏",
        "en": "MISSING",
    },
    "cat_unhealthy": {
        "zh": "不健康",
        "en": "UNHEALTHY",
    },
    "cat_orphan": {
        "zh": "孤兒",
        "en": "ORPHAN",
    },
    "summary": {
        "zh": "{m} 缺漏, {u} 不健康, {o} 孤兒 "
              "（宣告 {d} 條, runtime {r} 條, 宣告群組 {g} 個）",
        "en": "{m} missing, {u} unhealthy, {o} orphan "
              "({d} declared, {r} runtime, {g} declared groups)",
    },
    "err_no_source": {
        "zh": "未提供 runtime 來源：請給 --prometheus URL 或 --runtime-json FILE",
        "en": "no runtime source: pass --prometheus URL or --runtime-json FILE",
    },
    "err_prom": {
        "zh": "Prometheus 查詢失敗",
        "en": "Prometheus query failed",
    },
    "err_runtime_json": {
        "zh": "無法讀取 --runtime-json 檔",
        "en": "cannot read --runtime-json file",
    },
    "err_rule_packs_unlisted": {
        "zh": "rule-packs 目錄有 rule pack 宣告蓋不住、或讀不了的項目",
        "en": "rule-packs dir holds entries the rule-pack declaration "
              "does not cover, or that cannot be read",
    },
    "err_parse": {
        "zh": "輸入格式錯誤",
        "en": "malformed input",
    },
    "cli_desc": {
        "zh": "唯讀 Git rule-packs ↔ Prometheus runtime 對帳 (#747)",
        "en": "Read-only Git rule-packs ↔ Prometheus runtime reconciliation (#747)",
    },
    "cli_src_group": {
        "zh": "runtime 來源（擇一必填）",
        "en": "runtime source (one required)",
    },
    "h_rule_packs_dir": {
        "zh": "rule pack YAML 檔目錄（預設 rule-packs）",
        "en": "Directory with rule pack YAML files (default: rule-packs)",
    },
    "h_prometheus": {
        "zh": "Prometheus API URL，例如 http://localhost:9090",
        "en": "Prometheus API URL, e.g. http://localhost:9090",
    },
    "h_runtime_json": {
        "zh": "已存的 /api/v1/rules JSON 回應路徑（離線 / fixture）",
        "en": "Path to a saved /api/v1/rules JSON response (offline / fixtures)",
    },
    "h_strict_orphan": {
        "zh": "將 ORPHAN（孤兒殘留規則）也視為 --ci 閘門失敗",
        "en": "Treat ORPHAN (stale loaded rule) as a --ci gate failure too",
    },
    "h_json": {
        "zh": "以 JSON 輸出結果",
        "en": "Output results as JSON",
    },
    "h_ci": {
        "zh": "偵測到漂移即 exit 1（MISSING/UNHEALTHY；加 --strict-orphan 含 ORPHAN）",
        "en": "Exit 1 if drift is found (MISSING/UNHEALTHY; ORPHAN with --strict-orphan)",
    },
}


def i18n(key: str, lang: str = "en") -> str:
    return lookup(STRINGS, key, lang)


class Finding:
    """A single reconciliation finding (a rule that is out of sync)."""

    def __init__(self, category: str, group: str, name: str,
                 rule_type: str = "", detail: str = ""):
        self.category = category   # MISSING | UNHEALTHY | ORPHAN
        self.group = group
        self.name = name
        self.rule_type = rule_type
        self.detail = detail

    def key(self) -> str:
        return f"{self.group}/{self.name}"

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "group": self.group,
            "name": self.name,
            "type": self.rule_type,
            "detail": self.detail,
        }


# ---------------------------------------------------------------------------
# Pure functions — no I/O, no network. These are the unit-tested core.
# ---------------------------------------------------------------------------

def parse_declared_rules(
    rule_pack_paths: list[Path],
) -> dict[tuple[str, str], dict[str, str]]:
    """Parse declared rules from rule-pack YAML files.

    Returns a map keyed by ``(group_name, rule_name)`` → ``{"type": ...}``.
    ``rule_name`` is the ``alert:`` or ``record:`` value. The packs are read
    the way Prometheus' rule loader reads them (#3206, ADR-203 §12:
    ``da-read prometheus-rules``, one run for all) — the same loader whose
    runtime answer this audit compares against. Raises ValueError naming a
    pack the loader refuses (or when da-read cannot be had) so the caller
    can map it to a caller-error exit.
    """
    declared: dict[tuple[str, str], dict[str, str]] = {}
    try:
        rule_files = _lib_consumer_read.prometheus_rule_files(list(rule_pack_paths))
    except _lib_consumer_read.ConsumerReadError as exc:
        raise ValueError(exc.detail()) from exc
    for path, rule_file in zip(rule_pack_paths, rule_files):
        doc = rule_file.documents[0]
        # Fail loud on a structurally-wrong top-level `groups:` (e.g.
        # `groups: "foo"` or `groups: 123`) rather than iterating a string
        # into a cryptic AttributeError. Mirrors rule_pack_diff.py's validation
        # and dev-rule #5 (fail-loud). --rule-packs-dir accepts any directory,
        # so this input is not fully trusted. (CodeRabbit PR #780.)
        groups = doc.get("groups")
        if groups is not None and not isinstance(groups, list):
            raise ValueError(
                f"{path}: top-level 'groups:' must be a list, "
                f"got {type(groups).__name__}")
        for group in groups or []:
            if not isinstance(group, dict):
                continue
            gname = group.get("name", "")
            for rule in group.get("rules") or []:
                if not isinstance(rule, dict):
                    continue
                if "alert" in rule:
                    name, rtype = rule["alert"], "alerting"
                elif "record" in rule:
                    name, rtype = rule["record"], "recording"
                else:
                    continue
                declared[(gname, name)] = {"type": rtype}
    return declared


def parse_runtime_rules(
    api_json: dict[str, Any],
) -> dict[tuple[str, str], dict[str, str]]:
    """Parse loaded rules from a Prometheus ``/api/v1/rules`` JSON response.

    Returns a map keyed by ``(group_name, rule_name)`` →
    ``{"type", "health", "lastError"}``. Raises ValueError on a malformed /
    non-success response.
    """
    try:
        # #3133: the one reading of a /api/v1/rules answer; ``data: null`` or
        # a group of the wrong type used to read as "no rule loaded".
        return _runtime_from_groups(rules_groups(api_json))
    except QueryError as exc:
        raise ValueError(str(exc)) from exc


def _runtime_from_groups(
    groups: list[dict[str, Any]],
) -> dict[tuple[str, str], dict[str, str]]:
    """The :func:`parse_runtime_rules` map of ``data.groups`` already checked
    by ``_lib_prometheus.rules_groups``."""
    runtime: dict[tuple[str, str], dict[str, str]] = {}
    for group in groups:
        gname = group.get("name", "")
        for rule in group.get("rules", []):
            name = rule.get("name", "")
            if not name:
                continue
            runtime[(gname, name)] = {
                "type": rule.get("type", ""),
                "health": rule.get("health", "unknown"),
                "lastError": rule.get("lastError", ""),
            }
    return runtime


def diff_rules(
    declared: dict[tuple[str, str], dict[str, str]],
    runtime: dict[tuple[str, str], dict[str, str]],
) -> list[Finding]:
    """Reconcile declared vs runtime rules. Pure — the heart of the audit.

    - MISSING:   declared key absent from runtime.
    - UNHEALTHY: key in both, runtime health != "ok".
    - ORPHAN:    runtime key absent from declared, BUT only within a group
                 that IS declared — so unrelated infra rule groups loaded in
                 the same Prometheus are not falsely flagged.
    """
    findings: list[Finding] = []
    declared_groups = {g for (g, _n) in declared}

    for (g, n), meta in sorted(declared.items()):
        rt = runtime.get((g, n))
        if rt is None:
            findings.append(Finding(MISSING, g, n, meta["type"]))
        elif rt.get("health") == "err":
            # Only a CONFIRMED evaluation error gates. `health == "unknown"`
            # is transient — a rule that loaded but has not completed its
            # first evaluation yet (e.g. moments after a reload) reports
            # "unknown"; flagging it would false-positive a freshly-reloaded
            # Prometheus. Distinguishing "stuck unknown" from "transient
            # unknown" needs lastEvaluation timestamps (phase-2).
            findings.append(Finding(
                UNHEALTHY, g, n, rt.get("type", meta["type"]),
                detail=(rt.get("lastError") or "health=err"),
            ))

    for (g, n), rt in sorted(runtime.items()):
        if g in declared_groups and (g, n) not in declared:
            findings.append(Finding(ORPHAN, g, n, rt.get("type", "")))

    return findings


# ---------------------------------------------------------------------------
# Auditor — thin I/O shell around the pure core.
# ---------------------------------------------------------------------------

class RuntimeAuditor:
    def __init__(self, args):
        self.args = args
        self.lang = detect_cli_lang()
        self.findings: list[Finding] = []
        self.caller_error: Optional[str] = None
        self.declared_count = 0
        self.runtime_count = 0
        self.declared_group_count = 0

    def _load_declared(self) -> Optional[dict]:
        # #3462: what --rule-packs-dir selects (`_lib_input`, the rule-pack
        # declaration): not there, no directory, unlistable, or no rule pack
        # — given or the default — is a caller error that says which. It was
        # one line, "not found or empty", for all of them.
        try:
            paths = _lib_input.selected(self.args, "rule_packs_dir", lang=self.lang)
        except CallerError as exc:
            self.caller_error = str(exc)
            return None
        except _lib_consumer_read.ConsumerReadError as exc:
            # Not "not found or empty": the directory is there, and holds
            # an undeclared YAML or an entry that cannot be read.
            self.caller_error = (f"{i18n('err_rule_packs_unlisted', self.lang)}: "
                                 f"{_lib_consumer_read.error_text(exc)}")
            return None
        try:
            declared = parse_declared_rules(paths)
        except ValueError as exc:
            self.caller_error = f"{i18n('err_parse', self.lang)}: {exc}"
            return None
        self.declared_count = len(declared)
        self.declared_group_count = len({g for (g, _n) in declared})
        return declared

    def _load_runtime(self) -> Optional[dict]:
        if self.args.runtime_json is not None:  # '' is given: refused, named (#3797)
            # #3415 / #3445: the path and the content judged by the lib —
            # never cut, the flag and the path named (content that was not
            # UTF-8 was a traceback).
            try:
                raw = _lib_input.document(self.args, "runtime_json", lang=self.lang)
            except CallerError as exc:
                self.caller_error = f"{i18n('err_runtime_json', self.lang)}: {exc}"
                return None
        elif self.args.prometheus:
            try:
                runtime = _runtime_from_groups(prometheus_rules(self.args.prometheus))
            except QueryError as exc:
                self.caller_error = f"{i18n('err_prom', self.lang)}: {str(exc)[:120]}"
                return None
            self.runtime_count = len(runtime)
            return runtime
        else:
            self.caller_error = i18n("err_no_source", self.lang)
            return None
        try:
            runtime = parse_runtime_rules(raw)
        except ValueError as exc:
            self.caller_error = f"{i18n('err_parse', self.lang)}: {exc}"
            return None
        self.runtime_count = len(runtime)
        return runtime

    def run(self) -> None:
        declared = self._load_declared()
        if declared is None:
            return
        runtime = self._load_runtime()
        if runtime is None:
            return
        self.findings = diff_rules(declared, runtime)

    # -- reporting --

    def _counts(self) -> tuple[int, int, int]:
        m = sum(1 for f in self.findings if f.category == MISSING)
        u = sum(1 for f in self.findings if f.category == UNHEALTHY)
        o = sum(1 for f in self.findings if f.category == ORPHAN)
        return m, u, o

    def print_human_report(self) -> None:
        print(f"\n=== {i18n('title', self.lang)} ===")
        if self.caller_error:
            print(f"  ✗ {self.caller_error}")
            return
        if not self.findings:
            print(f"  ✓ {i18n('clean', self.lang)}")
        else:
            cat_meta = {
                MISSING: ("✗", "cat_missing", "missing_d"),
                UNHEALTHY: ("✗", "cat_unhealthy", "unhealthy_d"),
                ORPHAN: ("⚠", "cat_orphan", "orphan_d"),
            }
            for cat in (MISSING, UNHEALTHY, ORPHAN):
                items = [f for f in self.findings if f.category == cat]
                if not items:
                    continue
                glyph, label_k, desc_k = cat_meta[cat]
                print(f"\n  {glyph} {i18n(label_k, self.lang)} "
                      f"({i18n(desc_k, self.lang)}):")
                for f in items:
                    suffix = f" — {f.detail}" if f.detail else ""
                    print(f"      {f.key()} [{f.rule_type}]{suffix}")
        m, u, o = self._counts()
        print(f"\n  {i18n('result', self.lang)}: " + i18n("summary", self.lang).format(
            m=m, u=u, o=o, d=self.declared_count, r=self.runtime_count,
            g=self.declared_group_count,
        ))

    def json_document(self) -> dict:
        """The --json document (run() encodes it, #3216)."""
        m, u, o = self._counts()
        report = {
            "findings": [f.to_dict() for f in self.findings],
            "summary": {
                "missing": m, "unhealthy": u, "orphan": o,
                "declared": self.declared_count,
                "runtime": self.runtime_count,
                "declared_groups": self.declared_group_count,
            },
        }
        return report

    def exit_code(self) -> int:
        if self.caller_error:
            return EXIT_CALLER_ERROR
        if not self.args.ci:
            return EXIT_OK
        m, u, o = self._counts()
        gating = m + u + (o if self.args.strict_orphan else 0)
        return EXIT_VIOLATION if gating > 0 else EXIT_OK


#: --runtime-json: a saved ``/api/v1/rules`` answer, a JSON object (#3445).
RUNTIME_DOCUMENT = _lib_input.Document("json", dict)


def build_parser() -> argparse.ArgumentParser:
    """The runtime-audit parser (--rule-packs-dir declared with `_lib_input`)."""
    # Help text responds to DA_LANG (dev-rules §9 bilingual-help contract).
    # epilog keeps the English design-rationale docstring (supplementary
    # appendix); the description + option help are what switch language.
    lang = detect_cli_lang()
    parser = ToolArgumentParser(
        description=i18n("cli_desc", lang),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    _lib_input.add_input(
        parser, "--rule-packs-dir", select=_lib_consumer_read.RULE_PACKS,
        empty=_lib_input.EMPTY_REFUSED, default="rule-packs",
        absent_default=_lib_input.ABSENT_REFUSED,
        help=i18n("h_rule_packs_dir", lang),
    )
    src = parser.add_argument_group(i18n("cli_src_group", lang))
    src.add_argument("--prometheus", type=url_type(empty="refuse"),  # #3528
                     help=i18n("h_prometheus", lang))
    _lib_input.add_input(src, "--runtime-json", decode=RUNTIME_DOCUMENT,
                         help=i18n("h_runtime_json", lang))
    parser.add_argument(
        "--strict-orphan", action="store_true",
        help=i18n("h_strict_orphan", lang),
    )
    add_json_arg(parser, i18n("h_json", lang))
    parser.add_argument("--ci", action="store_true", help=i18n("h_ci", lang))
    return parser


def main():
    try_utf8_stdout()
    args = build_parser().parse_args()

    auditor = RuntimeAuditor(args)
    auditor.run()

    if args.json:
        if auditor.caller_error:
            # #3617: no audit, no answer — the cause on stderr, stdout empty
            # (it was a {"error": …} document).
            raise CallerError(auditor.caller_error)
        return Report(auditor.json_document(), auditor.exit_code())  # #3216: run() encodes it
    auditor.print_human_report()

    sys.exit(auditor.exit_code())


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
