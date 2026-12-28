#!/usr/bin/env python3
"""lint_custom_rules.py — Custom Rule deny-list linter。

掃描 Prometheus rule YAML 檔案，檢查是否違反平台治理規範：
  1. 禁止使用高成本 PromQL 函式 (predict_linear 等；名字須是 Prometheus 認得的，#4099)
  2. 每條 alert 的結果保留 tenant（preserved_labels，依 Prometheus 語法樹判定；#4098）
  3. 強制要求 tenant label
  4. 限制 range vector duration
  5. 租戶隔離：路徑給的規則檔放在 <目錄>/<租戶>/，只讀、只寫該租戶（isolated_label；#4136）
  6. 不寫 da_migrated label：只有 migrate-rule 的 migrated 告警寫它（#4355）

平台 COMPILED pack（如 rule-pack-custom-alerts.yaml，帶 GENERATED 檔頭）可由
policy 的 `file_overrides` 取得逐檔豁免（例如 forecast recipe 的 predict_linear），
其餘檢查照跑；缺 GENERATED 標記時豁免不生效並回報 ERROR。

用法:
  # 掃描 custom rule 目錄
  python3 scripts/tools/ops/lint_custom_rules.py rule-packs/custom/

  # 掃描指定檔案（所在目錄名即所屬租戶）
  python3 scripts/tools/ops/lint_custom_rules.py rule-packs/custom/db-a/rules.yaml

  # 使用自訂 policy 檔
  python3 scripts/tools/ops/lint_custom_rules.py rule-packs/custom/ --policy .github/custom-rule-policy.yaml

  # CI 模式 (非零退出碼)
  python3 scripts/tools/ops/lint_custom_rules.py rule-packs/custom/ --ci

  # 目錄裡混有不是 rule file 的 YAML：以 --exclude 排除（可重複）
  python3 scripts/tools/ops/lint_custom_rules.py my-rules/ --exclude 'templates/*'

  # rule-packs 目錄：依宣告（rule-pack-*.yaml|yml）取檔，不手寫 --exclude
  python3 scripts/tools/ops/lint_custom_rules.py --rule-pack-dir rule-packs/ --ci

讀哪些檔由路徑決定（#3426）：檔案照給的讀，目錄遞迴取 *.yaml／*.yml，減去
--exclude 符合的。選到的每個檔都必須是 rule file 或 ConfigMap／PrometheusRule
manifest，否則以讀者理由回報 ERROR，不會當成「沒有 rule」略過。
--ci 下一個檔都沒選到是呼叫端錯誤（rc 2，#3462）；不帶 --ci 時只印提示、rc 0。

參考: docs/custom-rule-governance.md
"""

import copy
import os
import re
import sys
from pathlib import Path


_THIS_DIR = os.path.dirname(os.path.abspath(__file__))

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_validation import am_duration_seconds  # noqa: E402  (#4061: Prometheus' ParseDuration)
from _lib_validation import is_valid_tenant_id  # noqa: E402  (#4136: a tenant directory's name)
from _lib_compat import find_project_root  # noqa: E402
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, die_caller_error  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import exit_on_yaml_file_error  # noqa: E402
import _lib_consumer_read  # noqa: E402  (#3206: rule files as Prometheus reads them)
import _lib_input  # noqa: E402  (#3462: the one wording of "selected nothing")
import _threshold_alerts  # noqa: E402  (#4098: the rule packs this layout ships)
import _lib_parse_cache  # noqa: E402  (--config-dir is judged by declared_trees)
import _lib_tenant_values  # noqa: E402  (--config-dir: each tenant's namespaces)
import _lib_metric_sources  # noqa: E402  (#4137: what the scrape says about tenant)
from _lib_label import safe_label  # noqa: E402
from _grar_routes import MIGRATED_LABEL, MIGRATED_VALUE  # noqa: E402  (#4355: the one spelling)

# ---------------------------------------------------------------------------
# The built-in policy (used when no policy file is provided)
# ---------------------------------------------------------------------------
#: ⛔ THE built-in policy is a file, not a dict here (#4099): the repo's own
#: lint policy, .github/custom-rule-policy.yaml, which the da-tools image
#: ships beside this module (SHIPS_WITH below). It was written three
#: times — this module, that file, the docs' copy — and `holt_winters`, gone in
#: Prometheus 3, outlived the rename in all three. The docs include the file
#: (pymdownx.snippets); gen_recipe_contract.py writes its compiled-pack
#: `max_range_duration` line. Its per-file override for the platform-COMPILED
#: pack is honored only when the file header carries the GENERATED marker
#: (missing marker → ERROR), and only the listed keys are overridden; CI
#: separately drift-checks the pack via compile_custom_alerts.py --check.
BUILTIN_POLICY_NAME = "custom-rule-policy.yaml"
#: What the da-tools image ships beside this module (scripts/tools/lint/
#: _shipped_set.py reads it): the built-in policy; without it
#: lint refuses to run (builtin_policy_missing) rather than lint by nothing.
SHIPS_WITH = (".github/custom-rule-policy.yaml",)
_BUILTIN_POLICY_IN_REPO = (".github", BUILTIN_POLICY_NAME)
_BUILTIN_POLICY: "dict | None" = None


def builtin_policy_path() -> "Path | None":
    """The built-in policy file in THIS layout: beside this module (the
    image), else under this tree's root (``find_project_root``); None when
    neither has it."""
    flat = Path(_THIS_DIR) / BUILTIN_POLICY_NAME
    if flat.is_file():
        return flat
    root = find_project_root(Path(_THIS_DIR))
    if root is not None and (root.joinpath(*_BUILTIN_POLICY_IN_REPO)).is_file():
        return root.joinpath(*_BUILTIN_POLICY_IN_REPO)
    return None


def builtin_policy() -> dict:
    """The built-in policy, as written in its file (``builtin_policy_path``),
    read once. ⛔ A missing or unreadable file is a CallerError naming it —
    never a lint by no policy at all."""
    global _BUILTIN_POLICY
    if _BUILTIN_POLICY is None:
        path = builtin_policy_path()
        if path is None:
            raise _lib_exitcodes.CallerError(
                f"the built-in policy {BUILTIN_POLICY_NAME} is in neither {_THIS_DIR} nor "
                f"{'/'.join(_BUILTIN_POLICY_IN_REPO)} of this tree: give a --policy that "
                f"sets every key ({', '.join(sorted(POLICY_KEYS))}), or reinstall da-tools",
                "builtin_policy_missing")
        # the one decoding of a policy document, a --policy's (_lib_input)
        try:
            data = _lib_input.decode_bytes(path.read_bytes(), fmt="yaml", name=str(path))
        except (OSError, _lib_input.DocumentError) as exc:
            raise _lib_exitcodes.CallerError(
                f"the built-in policy {path} cannot be read: {exc}", "builtin_policy_missing")
        if not isinstance(data, dict):
            raise _lib_exitcodes.CallerError(
                f"the built-in policy {path} is not a mapping", "builtin_policy_missing")
        _BUILTIN_POLICY = data
    return copy.deepcopy(_BUILTIN_POLICY)


# A file_overrides entry with require_generated_marker only applies when this
# token appears in the file's first few lines (compile_custom_alerts._render
# writes "# GENERATED from ... — DO NOT EDIT." into the header block).
GENERATED_MARKER = "GENERATED"
GENERATED_MARKER_SCAN_LINES = 10

# An override may relax ONLY these policy keys. The deny-list's structural
# integrity checks (preserved labels, required labels, group interval)
# must NEVER be disable-able via a per-file override, even for a compiled pack —
# those guard against compiler bugs, not just tenant misuse. Anything outside
# this set in an override's `policy` block is refused when the policy is
# loaded (#3977), so a stray or malicious `required_labels: []` cannot widen
# the exemption.
OVERRIDABLE_POLICY_KEYS = frozenset({"denied_functions", "max_range_duration"})


def _string_list_problem(value) -> "str | None":
    """Why *value* is not a list of non-empty strings (a ``denied_functions``),
    or None. A string is no list: it was matched character by character."""
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        return "must be a list of non-empty strings"
    return None


def duration_seconds(value) -> "float | None":
    """Seconds of the Prometheus duration *value* (``90m``, ``1h30m``, ``2w``),
    or None when Prometheus' ``model.ParseDuration`` refuses it (#4061: the
    one grammar of every duration this lint reads — policy values, ranges,
    group intervals; ``_lib_validation.am_duration_seconds``, pinned to Go by
    tests/shared/am_duration_matrix.json). Only a str is a duration: an
    unquoted ``5`` has no unit."""
    return am_duration_seconds(value) if isinstance(value, str) else None


def _label_problem(value) -> "str | None":
    """Why *value* is not a label name (an ``isolated_label``), or None."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", value):
        return "must be a label name such as tenant"
    return None


def _duration_problem(value) -> "str | None":
    """Why *value* is not a positive Prometheus duration (``90m``, ``1h30m``),
    or None. ⛔ One the checks cannot read (``banana``, ``0s``, ``1.5h``, an
    unquoted ``5``) turned the check off for the files it covered (#3977,
    #4061)."""
    if not duration_seconds(value):
        return "must be a positive Prometheus duration such as 90m or 1h30m"
    return None


#: How each policy value is judged — top level (#4061) and an override's
#: (#3977). ⛔ The one definition: a value none of these reads as it is
#: meant (a string where a list is, ``banana`` for a duration) turned its
#: check off, or crashed the run.
POLICY_VALUE_PROBLEMS = {
    "denied_functions": _string_list_problem,
    "preserved_labels": _string_list_problem,
    "required_labels": _string_list_problem,
    "isolated_label": _label_problem,
    "max_range_duration": _duration_problem,
    "max_evaluation_interval": _duration_problem,
}
assert set(POLICY_VALUE_PROBLEMS) >= OVERRIDABLE_POLICY_KEYS

#: The keys of the custom-rule lint policy (#3797): the values judged above
#: and the per-file overrides. ⛔ Defined by what this module reads, not by
#: the built-in policy's file (#4099): a --policy, the built-in one included,
#: with any other key is refused — the deployment policy's keys
#: (allowed_domains …) in this file were silently unused, and a misspelt key
#: here silently linted by the default.
POLICY_KEYS = frozenset(POLICY_VALUE_PROBLEMS) | {"file_overrides"}

#: Keys this policy had and no longer reads, with what replaced them: a
#: policy carrying one is refused naming the replacement (#4098), not with
#: the bare "no key" a typo gets.
RETIRED_POLICY_KEYS = {
    "denied_patterns": (
        "denied_patterns was removed (#4098): it matched text, which `=~'.*'` or "
        "`without(tenant, b)` walked past. Its tenant-isolation check is "
        "preserved_labels (every alert's result keeps the labels listed, judged "
        "on Prometheus' parse tree); its `=~\".*\"` selects what the selector "
        "without that matcher selects, so it guarded nothing. Delete the key."),
}

#: The keys of a ``file_overrides`` entry (``path`` required).
OVERRIDE_ENTRY_KEYS = ("path", "require_generated_marker", "policy")


def file_overrides_problems(overrides) -> "list[str]":
    """Every way *overrides* (a policy's ``file_overrides``) is not what
    ``resolve_file_policy`` reads (#3977): a list of mappings, each with a
    non-empty ``path`` (no two alike), ``require_generated_marker`` a bool
    when given, ``policy`` a mapping of OVERRIDABLE_POLICY_KEYS with values
    as POLICY_VALUE_PROBLEMS judges them. ⛔ Judged whether or not a file
    matches: an unknown key was silent, a disallowed one a finding only on a
    matching file, a non-mapping entry skipped, a list ``policy`` a crash."""
    if not isinstance(overrides, list):
        return [f"file_overrides must be a list of entries, not {type(overrides).__name__}"]
    out, seen = [], set()
    for i, entry in enumerate(overrides):
        at = f"file_overrides[{i}]"
        if not isinstance(entry, dict):
            out.append(f"{at} must be a mapping, not {type(entry).__name__}")
            continue
        unknown = sorted(safe_label(str(k)) for k in entry if k not in OVERRIDE_ENTRY_KEYS)
        if unknown:
            out.append(f"{at} has no key(s) {', '.join(unknown)} "
                       f"(an entry has {', '.join(OVERRIDE_ENTRY_KEYS)})")
        path = entry.get("path")
        if not isinstance(path, str) or not path:
            out.append(f"{at}.path must be a non-empty string")
        elif path in seen:
            out.append(f"{at}.path {safe_label(path)} is given twice: the first entry would "
                       "shadow this one")
        else:
            # an earlier entry whose path this one ends with matches this
            # one's files first (_override_path_matches) — and the reverse
            for other in sorted(seen):
                if path.endswith("/" + other) or other.endswith("/" + path):
                    out.append(f"{at}.path {safe_label(path)} and {safe_label(other)} "
                               "can match the same file: which entry applies would "
                               "depend on their order")
            seen.add(path)
        if not isinstance(entry.get("require_generated_marker", True), bool):
            out.append(f"{at}.require_generated_marker must be true or false")
        ov_policy = entry.get("policy", {})
        if not isinstance(ov_policy, dict):
            out.append(f"{at}.policy must be a mapping, not {type(ov_policy).__name__}")
            continue
        disallowed = sorted(safe_label(str(k)) for k in ov_policy
                            if k not in OVERRIDABLE_POLICY_KEYS)
        if disallowed:
            out.append(f"{at}.policy may only relax "
                       f"{', '.join(sorted(OVERRIDABLE_POLICY_KEYS))}, not "
                       f"{', '.join(disallowed)}")
        for key in sorted(OVERRIDABLE_POLICY_KEYS & set(ov_policy)):
            why = POLICY_VALUE_PROBLEMS[key](ov_policy[key])
            if why:
                out.append(f"{at}.policy.{key} {why}")
    return out


# ---------------------------------------------------------------------------
# Lint checks
# ---------------------------------------------------------------------------
class LintResult:
    """Single lint finding."""

    def __init__(self, filepath, rule_name, line_hint, severity, message):
        self.filepath = filepath
        self.rule_name = rule_name
        self.line_hint = line_hint
        self.severity = severity  # "ERROR" or "WARN"
        self.message = message

    def __str__(self):
        loc = f"{self.filepath}"
        if self.line_hint:
            loc += f":{self.line_hint}"
        name = f" [{self.rule_name}]" if self.rule_name else ""
        return f"{self.severity}: {loc}{name} - {self.message}"


def _ms(seconds) -> int:
    """A duration's seconds (``duration_seconds``, Prometheus' ParseDuration:
    whole milliseconds) as whole milliseconds, to compare with da-read's
    ``window_ms`` without float rounding (#4080)."""
    return round(seconds * 1000)


def lint_expr(expr, policy, filepath, rule_name, reading=None):
    """Check a PromQL expr string against policy. Returns list of LintResult.

    *reading* is the expression's ``_lib_consumer_read.promql_reads`` entry
    (``lint_file`` reads a file's expressions in one call); read here when not
    given. ⛔ Ranges and function names are Prometheus' reading of the
    expression, never its text (#4080): a regex did not see ``[1w]``,
    ``[1h30m]``, ``[(30d)]``, a subquery or ``topk by (a) (…)``, and saw
    ``[2h]`` in a label value."""
    results = []
    if not expr:
        return results
    if reading is None:
        reading = _lib_consumer_read.promql_reads([expr])[0]
    if reading["problem"] is not None:
        results.append(LintResult(
            filepath, rule_name, None, "ERROR",
            f"Prometheus cannot evaluate the expression: {reading['problem']}"
        ))

    # Check denied functions: a function or an aggregation, by name
    denied = set(policy.get("denied_functions", []))
    for name in dict.fromkeys(c["name"] for c in reading["calls"]):
        if name in denied:
            results.append(LintResult(
                filepath, rule_name, None, "ERROR",
                f"denied function '{name}' in expr"
            ))

    # Check the window each selector reads: its range plus the subqueries
    # around it (#4080; offset and the lookback delta only move it)
    max_range = policy.get("max_range_duration")
    if max_range:
        max_secs = duration_seconds(max_range)
        if max_secs:
            for sel in reading["selectors"]:
                if sel["window_ms"] <= _ms(max_secs):
                    continue
                parts = ""
                if sel["subqueries"]:
                    parts = (" (" + " + ".join(
                        [f"range {sel['range']}"] * bool(sel["range_ms"])
                        + [f"subquery {d}" for d in sel["subqueries"]]) + ")")
                results.append(LintResult(
                    filepath, rule_name, None, "ERROR",
                    f"selector {sel['selector']} reads [{sel['window']}]{parts}, "
                    f"exceeds max allowed [{max_range}]"
                ))

    return results


def _copies_own_value(value, label) -> bool:
    """Whether the alert label value *value* is the template that copies the
    series' own *label* (``{{ $labels.tenant }}``, ``{{ .Labels.tenant }}``,
    with or without spaces or trim markers)."""
    return re.fullmatch(r"\{\{-?\s*(?:\$labels|\.Labels)\.%s\s*-?\}\}" % re.escape(label),
                        value) is not None


def preserved_label_targets(alerts, policy, filepath):
    """Which of *alerts* (``[(rule_name, expr, labels)]``) need the label
    flow of which preserved label, and the findings no flow is needed for
    (#4098). By the alert's own value of the label: none, or the template
    copying the series' own value → the result must keep it (judged by
    ``lint_preserved``); a literal (a single-tenant rule, or "" for none) →
    the alert sets it whatever the result holds, nothing to judge; any other
    template → an ERROR, it writes the label from something else.
    Returns ({label: [(rule_name, expr)]}, [LintResult])."""
    targets, results = {}, []
    for label in policy.get("preserved_labels", []):
        for name, expr, labels in alerts:
            value = (labels or {}).get(label)
            if value is None or (isinstance(value, str) and _copies_own_value(value, label)):
                targets.setdefault(label, []).append((name, expr))
            elif isinstance(value, str) and "{{" in value:
                results.append(LintResult(
                    filepath, name, None, "ERROR",
                    f"label '{label}' is a template that does not copy the series' own "
                    f"'{label}' ({{{{ $labels.{label} }}}}): it writes the label from something "
                    f"else, so the alert can reach another {label}"))
    return targets, results


def lint_preserved(targets, records, filepath, flow_of=None):
    """ERRORs for the alerts of *targets* (``preserved_label_targets``) whose
    result does not keep the label, read on Prometheus' parse tree (``da-read
    promql-label-flow``, following *records* — the recording rules of the
    run, ``{name: [{"expr", "labels"}]}``). *flow_of(label, exprs, records)*
    defaults to ``_lib_metric_sources.label_flow`` (what the scrape says
    about the label, #4137). ⛔ "unknown" is an
    ERROR too: a check that passes what it cannot prove is fail-open."""
    if flow_of is None:
        flow_of = _lib_metric_sources.label_flow
    results = []
    for label, rules in targets.items():
        verdicts = flow_of(label, [e for _, e in rules], records)
        for (name, _), v in zip(rules, verdicts):
            if v["result"] == "dropped":
                results.append(LintResult(
                    filepath, name, None, "ERROR",
                    f"the result drops label '{label}' (an aggregation without it, "
                    f"without({label}), a one-to-one match not on it, a function with no "
                    f"labels, a metric scraped without it — kube-state-metrics', "
                    f"Prometheus' or Alertmanager's own, `up` or `go_*` of a job other than "
                    f"the tenant exporters'…), so the alert's {label} is empty: keep "
                    f"'{label}' in every aggregation and match, and copy it from namespace "
                    f"(label_replace) or select the tenant exporters' job"))
            elif v["result"] != "kept":
                results.append(LintResult(
                    filepath, name, None, "ERROR",
                    f"cannot prove the result keeps label '{label}' (a label_replace or "
                    f"group_left that writes it from another series, a recording rule — "
                    f"its name has a colon — neither in this run nor in a shipped rule pack, "
                    f"a metric name that is not an equality): keep '{label}' from the series "
                    f"it was read from, and lint the rule files it reads together with it"))
    return results


# ---------------------------------------------------------------------------
# Tenant isolation of tenant-authored rules (#4136)
# ---------------------------------------------------------------------------
#: Where a scan path's file says whose it is: ``<scan dir>/<tenant>/…`` (the
#: init-generated CI lints ``rule-packs/custom/``), or a file given by path,
#: its directory's name.
TENANT_LAYOUT = "<scan dir>/<tenant>/<file>.yaml"


def author_tenant(filepath, targets):
    """→ (tenant, None) or (None, why): the tenant whose rule file *filepath*
    is, by where it sits under the scan *targets* (``TENANT_LAYOUT``). ⛔ The
    directory is the only identity: the lint does not know who wrote a file,
    so the directory says whose series it may read and whom it may alert."""
    real = os.path.realpath(filepath)
    # The deepest target holding the file decides (#4136 review): with
    # overlapping targets the verdict must not hang on their order.
    holding = []
    for target in targets:
        root = os.path.realpath(target)
        if real == root:
            holding.append((len(root), target, None))
        elif os.path.isdir(root):
            rel = os.path.relpath(real, root)
            if rel != os.curdir and rel.split(os.sep)[0] != os.pardir:
                holding.append((len(root), target, Path(rel).parts))
    if not holding:
        return None, f"is under none of the scan paths ({TENANT_LAYOUT})"
    _, target, parts = max(holding, key=lambda h: h[0])
    if parts is None:
        tenant = Path(real).parent.name
    elif len(parts) < 2:
        return None, (f"sits directly in {safe_label(target)}: a tenant's rule file goes in "
                      f"{TENANT_LAYOUT}, the directory naming the tenant whose series it reads")
    else:
        tenant = parts[0]
    if not is_valid_tenant_id(tenant):
        return None, (f"its tenant directory {safe_label(tenant)} is no tenant id: a tenant's rule "
                      f"file goes in {TENANT_LAYOUT}")
    return tenant, None


def tenant_namespaces_of(args):
    """→ a function: tenant → the namespaces that are its own (ADR-402), None
    for "the one named like it". Without --config-dir always None. With it,
    what threshold-exporter serves (``_lib_tenant_values.load_served_facts``);
    a tenant the conf.d does not declare has the namespace of its name, unless
    that one is another tenant's. The tree is judged as every tool's --config-dir is
    (``_lib_parse_cache.declared_trees``)."""
    if args.config_dir is None:
        return lambda tenant: None
    with _lib_parse_cache.session():
        [config_dir] = _lib_parse_cache.declared_trees(args, "config_dir", lang="en")
        facts = _lib_tenant_values.load_served_facts(config_dir).tenants
    taken = {ns for f in facts.values() for ns in f.namespaces}

    def of(tenant):
        if tenant in facts:
            return facts[tenant].namespaces
        return () if tenant in taken else None
    return of


def _names_only(matcher, names):
    """Whether *matcher* lets through only *names*: an equality on one, or a
    regex that is an alternation of them as text. A namespace's name (a
    DNS-1123 label) holds no regex operator, so the text is the match."""
    values = ([matcher["value"]] if matcher["type"] == "=" else
              matcher["value"].split("|") if matcher["type"] == "=~" else [])
    return bool(values) and set(values) <= set(names)


def _pin(matchers, label, aliases, tenant, namespaces):
    """→ (pinned, other): whether a selector's *matchers* select only
    *tenant*'s series — an equality on *label*, or an alias matched to
    *namespaces* alone with *label* matched to "" (a series with both labels,
    not equal, would pass the alias alone) — and the other tenant an equality
    names, if any."""
    eq = {(m["name"], m["value"]) for m in matchers if m["type"] == "="}
    others = sorted(v for n, v in eq if n == label and v not in (tenant, ""))
    if others:
        return False, others[0]
    if (label, tenant) in eq:
        return True, None
    return (any(m["name"] in aliases and _names_only(m, namespaces) for m in matchers)
            and (label, "") in eq), None


def _pins_a_label_its_series_lack(node, label, tenant, own_records):
    """#4275: whether a selector pins *label* to *tenant* on a raw metric
    whose series carry no *label* at all (``_lib_metric_sources.
    tenant_presence`` "without": kube-state-metrics, Prometheus' and
    Alertmanager's own series — jobs that write no tenant). Such a pin
    selects nothing. Only for the tenant label, which that table models; not
    for a name with a colon (a recording rule's, by Prometheus' naming rule:
    an exporter's metric has none) nor for a record of the same file."""
    metric = node.get("name") or next(
        (m["value"] for m in node["matchers"] if m["name"] == "__name__" and m["type"] == "="),
        None)
    if (label != _lib_metric_sources.TENANT_LABEL or not metric or ":" in metric
            or metric in own_records):
        return False
    if not any(m["name"] == label and m["type"] == "=" and m["value"] == tenant
               for m in node["matchers"]):
        return False
    return _lib_metric_sources.tenant_presence(metric) == "without"


def _string_of(node):
    """The value of a string operand, through the parentheses Prometheus
    strips from a call's arguments and an aggregation's parameter
    (`label_replace(x, ("tenant"), …)`, #4136 review); None for anything else."""
    while isinstance(node, dict) and node.get("kind") == "paren":
        node = node.get("expr")
    return node.get("value") if isinstance(node, dict) and node.get("kind") == "string" else None


def _written_labels(node):
    """The label names one parse-tree node writes from something other than
    the series it reads: ``label_replace`` / ``label_join``'s destination,
    ``count_values``' label, the labels ``group_left`` / ``group_right``
    copy. Shared by ``isolation_problems`` and ``migrated_label_problems``."""
    kind = node["kind"]
    if kind == "call" and node["name"] in ("label_replace", "label_join") and len(node["args"]) > 1:
        return [_string_of(node["args"][1])]
    if kind == "aggregate" and node["op"] == "count_values":
        return [_string_of(node["param"])]
    if kind == "binary" and node["matching"] is not None:
        return list(node["matching"]["include"])
    return []


def isolation_problems(rules, tenant, label, filepath, shapes_of=None, flow_of=None,
                       namespaces=None):
    """ERRORs (and WARNs) for the rules of *tenant*'s rule file (#4136):
    *rules* are ``(rule_name, is_record, expr, labels)`` — labels as
    Prometheus writes them, the group's then the rule's. A rule may read only
    *tenant*'s series and write only *tenant* as *label*:

    * every selector matches *label* to *tenant* by equality, or a
      ``LABEL_ALIASES`` alias to the tenant's *namespaces* with *label* ``=""``
      — any other regex, a negation or no matcher read other tenants' series.
      *namespaces* (ADR-402): the namespaces that are the tenant's, the one
      named like it when None;
    * *label* written in ``labels:`` is *tenant* (an alias the pin accepts,
      one of *namespaces*), or, on an alert, the template copying the series' own — a
      recording rule's labels are no template (Prometheus writes the text);
    * nothing writes *label* or an alias from anything else
      (``label_replace`` / ``label_join`` into it, ``count_values`` into it,
      ``group_left`` / ``group_right`` copying it) — an alias written so would
      reach the tenant who pins it;
    * a WARN for a record whose series carry no *label* (its own ``labels:``
      do not set it): a pinned reference to it selects nothing, so the rule
      reading it never fires.

    Read on Prometheus' parse tree (``promql_shape``, *shapes_of*), records
    by ``_lib_metric_sources.label_flow`` (*flow_of*)."""
    shapes_of = shapes_of or _lib_consumer_read.promql_shape
    flow_of = flow_of or _lib_metric_sources.label_flow
    aliases = _lib_consumer_read.LABEL_ALIASES.get(label, ())
    # Written from anything else, a label-flow alias reaches the tenant too.
    guarded = (label, *_lib_consumer_read.LABEL_FLOW_ALIASES.get(label, ()))
    whose = f"{safe_label(tenant)}'s rule file (the tenant its directory names)"
    results = []
    namespaces = (tenant,) if namespaces is None else tuple(namespaces)
    # What to write instead, for the messages below. A tenant without a
    # namespace has no such form.
    wanted = (f'="{namespaces[0]}"' if len(namespaces) == 1 else f'=~"{"|".join(namespaces)}"')
    alias_names = "/".join(aliases) or "an alias"
    by_alias = f'{alias_names}{wanted} with {label}=""' if namespaces else None
    judged = [r for r in rules if r[2]]
    own_records = {n for n, is_record, _, _ in rules if is_record}
    trees = shapes_of([e for _, _, e, _ in judged]) if judged else []
    for (name, _, expr, labels), tree in zip(judged, trees):
        for node in _lib_consumer_read.shape_nodes(tree):
            kind = node["kind"]
            if kind == "selector":
                pinned, other = _pin(node["matchers"], label, aliases, tenant, namespaces)
                spelled = expr.encode("utf-8")[node["start"]:node["end"]].decode("utf-8", "replace")
                if other is not None:
                    results.append(LintResult(filepath, name, None, "ERROR",
                        f"selector {spelled} reads {label} {safe_label(other)}'s series in {whose}"))
                elif not pinned:
                    results.append(LintResult(filepath, name, None, "ERROR",
                        f"selector {spelled} can read every {label}'s series: match "
                        f"{label}=\"{tenant}\" by equality"
                        + (f" (or {by_alias})" if by_alias else "")))
                elif _pins_a_label_its_series_lack(node, label, tenant, own_records):
                    results.append(LintResult(filepath, name, None, "ERROR",
                        f"selector {spelled} pins {label}=\"{tenant}\", but the metric's series "
                        f"carry no {label} (the job that scrapes them writes none): it selects "
                        f"nothing, so the rule never fires (under absent(), always does). If its "
                        f"series name a {alias_names} (kube-state-metrics' namespaced objects), "
                        + (f"match {by_alias}" if by_alias else
                           f"the platform has to declare one as the tenant's "
                           f"(`namespace_tenants:` in the conf.d)")
                        + f"; if not (Prometheus' or "
                        f"Alertmanager's own series, a node's), it is no tenant's to read"))
                continue
            for w in sorted(set(_written_labels(node)) & set(guarded)):
                what = node.get("name") or node.get("op") or "the join"
                results.append(LintResult(filepath, name, None, "ERROR",
                    f"{what} writes {w} from something other than the series read: "
                    f"{whose} keeps the {w} of the series it selects"))
    for name, is_record, _, labels in judged:
        for key in guarded:
            value = (labels or {}).get(key)
            # `partition_tenant` holds a tenant ID too: only the aliases are namespaces.
            own = namespaces if key in aliases else [tenant]
            if value is None or value in own or (
                    not is_record and isinstance(value, str) and _copies_own_value(value, key)):
                continue
            own_text = " or ".join(own) or f"no {key}"
            remedy = (f"write {own_text}" if is_record else
                      f"write {own_text} or {{{{ $labels.{key} }}}}")
            results.append(LintResult(filepath, name, None, "ERROR",
                f"label {key} is {safe_label(str(value))} in {whose}: {remedy}"
                + (" (a recording rule's labels are written as text, not a template)"
                   if is_record and isinstance(value, str) and "{{" in value else "")))
    records = [(n, e) for n, is_record, e, lbls in judged
               if is_record and label not in (lbls or {})]
    if records:
        for (name, _), v in zip(records, flow_of(label, [e for _, e in records], None)):
            if v["result"] == "dropped":
                results.append(LintResult(filepath, name, None, "WARN",
                    f"its series carry no {label}: a reference pinned to {label}=\"{tenant}\" "
                    f"selects nothing, so a rule reading it never fires"))
    return results


def shipped_pack_paths(linted=()):
    """The tenant rule packs this layout ships (``_threshold_alerts.
    find_rule_pack_paths``: beside this module in the image, ``rule-packs/``
    in the repo), less the declared platform packs and the files of the run
    (*linted*). Their recording rules are what a custom rule may read without
    them being linted with it (#4098: the generated CI lints
    ``rule-packs/custom/`` alone, and its rules read ``tenant:…`` records)."""
    seen = {os.path.realpath(f) for f in linted}
    return [str(p) for p in _threshold_alerts.find_rule_pack_paths()
            if not _lib_consumer_read.is_platform_pack(_lib_consumer_read.RULE_PACKS.member(p))
            and os.path.realpath(p) not in seen]


def context_records(linted_rule_files, linted=()):
    """The recording rules the preserved-label check follows: those of the
    run (*linted_rule_files*, ``RuleFile``s) and of the shipped tenant packs
    not in it (``shipped_pack_paths``)."""
    shipped = shipped_pack_paths(linted)
    extra = [rf for rfs in read_rule_files(shipped).values() for rf in rfs] if shipped else []
    return rule_records(list(linted_rule_files) + extra)


def rule_records(rule_files):
    """The recording rules of *rule_files* (``RuleFile``s, the ones
    Prometheus would load) as label flow reads them: ``{name: [{"expr",
    "labels"}]}``, the labels Prometheus writes — the group's, then the
    rule's (which win)."""
    out = {}
    for rf in rule_files:
        if rf.problem is not None:
            continue
        for g in rf.groups:
            if not isinstance(g, dict):
                continue
            for r in g.get("rules") or []:
                if isinstance(r, dict) and "record" in r:
                    out.setdefault(r["record"], []).append(
                        {"expr": r.get("expr", ""),
                         "labels": {**(g.get("labels") or {}), **(r.get("labels") or {})}})
    return out


def lint_labels(labels, policy, filepath, rule_name, is_recording):
    """Check that required labels are present (for alert rules only)."""
    results = []
    if is_recording:
        return results  # Recording rules 不強制 label

    required = policy.get("required_labels", [])
    existing = set((labels or {}).keys())

    for req in required:
        if req not in existing:
            results.append(LintResult(
                filepath, rule_name, None, "ERROR",
                f"missing required label '{req}'"
            ))

    return results


def migrated_expression_problems(rules, filepath, shapes_of=None):
    """ERRORs for an expression that writes ``MIGRATED_LABEL`` (#4355):
    ``label_replace`` / ``label_join`` into it, ``count_values`` into it,
    ``group_left`` / ``group_right`` copying it (``_written_labels``).
    *rules* are ``(rule_name, expr)``. An ERROR with or without *migrated*:
    migrate-rule writes the label in ``labels:`` only, and refuses an
    expression that keeps it. Every expression is read on Prometheus' parse
    tree (``promql_shape``, *shapes_of*), not filtered on its text first: a
    PromQL string escape (``"\\x64a_migrated"``) names the label without
    the text holding it."""
    judged = [(n, e) for n, e in rules if isinstance(e, str)]
    if not judged:
        return []
    shapes_of = shapes_of or _lib_consumer_read.promql_shape
    results = []
    for (name, _expr), tree in zip(judged, shapes_of([e for _, e in judged])):
        for node in _lib_consumer_read.shape_nodes(tree):
            if MIGRATED_LABEL in _written_labels(node):
                what = node.get("name") or node.get("op") or "the join"
                results.append(LintResult(
                    filepath, name, None, "ERROR",
                    f"{what} writes '{MIGRATED_LABEL}' into the result: only migrate-rule "
                    f"writes it, as {MIGRATED_LABEL}={MIGRATED_VALUE} in a migrated alert's "
                    "labels; every other platform route and every inhibit source exclude "
                    "it, so a rule writing it would leave the platform's routing; remove it"))
    return results


def migrated_label_problems(labels, filepath, rule_name, is_recording, migrated):
    """ERRORs for a rule that writes ``MIGRATED_LABEL`` in its labels (#4355;
    an expression writing it: ``migrated_expression_problems``). Every
    platform route but the migrated-alerts one and every inhibit source
    exclude it, so a rule writing it leaves the custom isolation, the
    sentinel sink and the inhibit sources. Only migrate-rule's own alerts
    (*migrated*: its self-lint) write it, with ``MIGRATED_VALUE``."""
    if MIGRATED_LABEL not in (labels or {}):
        return []
    value = str(labels[MIGRATED_LABEL])
    if migrated and not is_recording and value == MIGRATED_VALUE:
        return []
    return [LintResult(
        filepath, rule_name, None, "ERROR",
        f"label '{MIGRATED_LABEL}' (here {safe_label(value)}) is written only by "
        f"migrate-rule, as {MIGRATED_LABEL}={MIGRATED_VALUE} on a migrated alert: "
        "every other platform route and every inhibit source exclude it, so a rule "
        "writing it would leave the platform's routing; remove it")]


def lint_group_interval(interval, policy, filepath, group_name):
    """Check evaluation_interval against policy max."""
    results = []
    max_interval = policy.get("max_evaluation_interval")
    if not max_interval or not interval:
        return results

    max_secs = duration_seconds(max_interval)
    actual_secs = duration_seconds(interval)
    if max_secs and actual_secs and actual_secs > max_secs:
        results.append(LintResult(
            filepath, f"group:{group_name}", None, "WARN",
            f"evaluation_interval '{interval}' exceeds recommended max '{max_interval}'"
        ))
    return results


#: #4275: the annotations every Tier 3 alert names its owner and its expiry
#: in, with the governance section that asks for each. Annotations, not
#: labels: a label is part of the alert's identity, so renewing an expiry or
#: handing a rule over would resolve every firing alert of it and fire it
#: again, its `for:` restarted.
GOVERNANCE_ANNOTATIONS = (("owner", "§3"), ("expiry", "§5"))
_EXPIRY_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _is_date(value) -> bool:
    import datetime
    if not isinstance(value, str) or not _EXPIRY_DATE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def governance_problems(labels, annotations, filepath, rule_name):
    """ERRORs for a Tier 3 alert's owner and expiry (#4275): each an
    annotation, present and not empty, not a label; the expiry a calendar
    date written YYYY-MM-DD.

    ⛔ The expiry is not compared with today: the same commit would lint
    green one day and red the next, and the CI that runs this lint runs only
    when a rule file changes — on the day a rule expires nothing runs, and
    the next unrelated change is the one that goes red. What happens at the
    date is the rule's own business (an "expiring" alert beside it)."""
    labels = labels or {}
    annotations = annotations or {}
    results = []
    for key, section in GOVERNANCE_ANNOTATIONS:
        if key in labels:
            results.append(LintResult(filepath, rule_name, None, "ERROR",
                f"'{key}' is a label: move it to annotations — a label is part of the "
                f"alert's identity, so changing it resolves the alert and fires it again "
                f"(its for: restarted) (governance {section})"))
        elif not str(annotations.get(key) or "").strip():
            results.append(LintResult(filepath, rule_name, None, "ERROR",
                f"Tier 3 alert needs an '{key}' annotation (governance {section})"))
    expiry = annotations.get("expiry")
    if "expiry" not in labels and str(expiry or "").strip() and not _is_date(expiry):
        results.append(LintResult(filepath, rule_name, None, "ERROR",
            f"expiry {safe_label(str(expiry))} is not a calendar date written YYYY-MM-DD"))
    return results


# ---------------------------------------------------------------------------
# File processing
# ---------------------------------------------------------------------------
def read_rule_files(files):
    """{path: [RuleFile, ...]} — the rule files each of *files* hands to
    Prometheus, as Prometheus loads them: `_lib_consumer_read.rule_files_in`
    (#3426) — plain rule files, ConfigMaps' values and PrometheusRules'
    `spec`. Every file given is one the caller chose to lint (`--exclude`
    leaves the others out): a file that is neither a manifest nor a rule
    file (a recipe, the registry beside the packs) is a RuleFile with
    ``unread`` set and its readers' reason; a rule file the loader refuses
    one with the loader's reason — both ERRORs in `lint_file`, never
    skipped. Raises ``_lib_consumer_read.ConsumerReadError`` when a binary
    cannot be had."""
    return _lib_consumer_read.rule_files_in(files, keep_refusals=True)


def lint_file(filepath, policy, rule_files=None, *, flag=None, selected=False, records=None,
              tenant=None, migrated=False, namespaces=None):
    """Lint a single YAML rule file (or a ConfigMap holding rule files).
    *rule_files* is its reading from ``read_rule_files``; read here when not
    given. *records* are the recording rules the preserved-label check
    follows (``context_records``); this file's and the shipped packs' when
    not given. *tenant*: the file is that tenant's rule file (``author_tenant``),
    judged by ``isolation_problems``, with the tenant's *namespaces*; None for
    a declared rule pack.
    *migrated*: the file is migrate-rule's own output (its self-lint), whose
    alerts write ``MIGRATED_LABEL`` (``migrated_label_problems``).
    Returns (list of LintResult, rule_count).

    *selected*: the file was selected from a declared input (`_lib_input`:
    ``--rule-pack-dir``, named by *flag*, or the scan paths, a positional
    with no flag to name, #3901): its bytes are read as `_lib_input` reads a
    selected file — gone or unreadable since the input was judged is a
    refusal naming it, rc 2 with or without ``--ci`` (#3724), not one ERROR
    among the results. Content that is not UTF-8 stays this file's ERROR:
    what is linted is the file's content."""
    results = []
    rule_count = 0
    try:
        if selected or flag is not None:
            content = _lib_input.read_bytes(filepath, flag=flag, lang="en").decode("utf-8")
        else:
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
    except (OSError, UnicodeDecodeError) as e:
        # ⛔ #1618: `UnicodeDecodeError` is a ValueError, NOT an OSError, so
        # the bare `except OSError` here did not see it and one non-UTF-8
        # file (cp950 bytes in a .yaml) escaped as a traceback with 0 bytes
        # of stdout — every OTHER file's findings were lost with it. Now it
        # is one ERROR LintResult for THAT file (per-file quarantine, #1008
        # style); under `--ci` that ERROR still fails the run.
        results.append(LintResult(filepath, None, None, "ERROR", f"cannot read file: {e}"))
        return results, rule_count

    # Per-file overrides (platform-compiled packs; policy `file_overrides`)
    policy, override_results = resolve_file_policy(filepath, content, policy)
    results.extend(override_results)

    # #3206: the file is read the way Prometheus loads it — a plain rule file
    # by its rule loader, a ConfigMap (data: key: |) or PrometheusRule the
    # way kubectl reads it and each data value / its `spec` by the rule
    # loader. A file or data value the loader refuses is an ERROR naming it,
    # with the loader's reason; it is never skipped (a ConfigMap value with
    # a `groups:` key that did not parse used to be dropped silently). #3426:
    # a file that is no manifest and no rule file is an ERROR too — which
    # files are linted is the caller's choice, by path (`--exclude`).
    if rule_files is None:
        rule_files = read_rule_files([filepath])[filepath]
    groups = []
    for rf in rule_files:
        if rf.problem is not None:
            where = f" (data key {rf.key!r})" if rf.key is not None else ""
            if rf.unread:
                msg = (f"no reader reads it as a manifest or a rule file: {rf.problem} "
                       f"({_lib_consumer_read.EXCLUDE_HINT})")
            else:
                msg = f"Prometheus' rule loader refuses it{where}: {rf.problem}"
            results.append(LintResult(filepath, None, None, "ERROR", msg))
            continue
        groups.extend(rf.groups)

    if not groups:
        return results, rule_count

    # #4080: every expression of the file read by Prometheus in one call
    exprs = [rule.get("expr", "") for group in groups if isinstance(group, dict)
             for rule in group.get("rules", []) if isinstance(rule, dict)]
    readings = iter(_lib_consumer_read.promql_reads([e for e in exprs if e]))
    alerts = []
    isolated = []

    for group in groups:
        if not isinstance(group, dict):
            continue
        group_name = group.get("name", "<unnamed>")

        # Check group interval
        interval = group.get("interval")
        if interval:
            results.extend(lint_group_interval(interval, policy, filepath, group_name))

        for rule in group.get("rules", []):
            if not isinstance(rule, dict):
                continue
            rule_count += 1

            # Determine rule name and type
            rule_name = rule.get("alert") or rule.get("record") or "<unnamed>"
            is_recording = "record" in rule
            expr = rule.get("expr", "")
            labels = rule.get("labels", {})

            # Core checks
            results.extend(lint_expr(expr, policy, filepath, rule_name,
                                     next(readings) if expr else None))
            results.extend(lint_labels(labels, policy, filepath, rule_name, is_recording))
            results.extend(migrated_label_problems(
                {**(group.get("labels") or {}), **(labels or {})}, filepath, rule_name,
                is_recording, migrated))
            isolated.append((rule_name, is_recording, expr,
                             {**(group.get("labels") or {}), **(labels or {})}))
            if not is_recording and expr:
                # The labels Prometheus writes on the alert: the group's,
                # then the rule's (rules/manager.go), each a template.
                alerts.append((rule_name, expr,
                               {**(group.get("labels") or {}), **(labels or {})}))

            # Governance (#4275): a tenant's Tier 3 alert names its owner and
            # expiry, as annotations. Not a rule pack's (--rule-pack-dir
            # selects the shipped packs: none is Tier 3), nor a file no tenant
            # directory holds. The group's labels count: Prometheus writes
            # them on the alert too.
            if not is_recording and tenant is not None:
                results.extend(governance_problems(
                    {**(group.get("labels") or {}), **(labels or {})},
                    rule.get("annotations"), filepath, rule_name))

    # #4355: no expression writes the migrated label, migrated file or not
    results.extend(migrated_expression_problems(
        [(n, e) for n, _r, e, _l in isolated], filepath))

    # #4136: a tenant's rule file reads and writes only that tenant
    if tenant is not None:
        results.extend(isolation_problems(isolated, tenant, policy["isolated_label"], filepath,
                                          namespaces=namespaces))

    # #4098: every alert's result keeps the preserved labels (records are
    # followed, not judged themselves: one is read by the alerts that read it)
    targets, found = preserved_label_targets(alerts, policy, filepath)
    results.extend(found)
    if targets:
        results.extend(lint_preserved(
            targets, context_records(rule_files, [filepath]) if records is None else records,
            filepath))

    return results, rule_count


# ---------------------------------------------------------------------------
# Policy loading
# ---------------------------------------------------------------------------
def _override_path_matches(norm, ov_path):
    """True iff `norm` is the override's canonical path, anchored at the TOP of
    the scanned tree — NOT merely a suffix.

    The override path (e.g. ``rule-packs/rule-pack-custom-alerts.yaml``) is
    repo-root-relative, and CI runs the linter from the repo root, so a
    legitimate hit is either an exact match (CI) or the canonical path under an
    absolute prefix that does NOT itself re-enter the scanned tree (local /
    tmp invocations). A bare suffix match would let a tenant smuggle a file at
    a NESTED path like ``rule-packs/custom/rule-packs/rule-pack-custom-alerts.yaml``
    into the exemption — the recursive scan descends into it, the drift gate
    (compile_custom_alerts --check) only inspects the single canonical path, so
    nothing else would catch it. Rejecting any prefix that re-introduces the
    override's anchor directory closes that hole while still allowing an
    absolute `/tmp/.../rule-packs/<file>` prefix.
    """
    if norm == ov_path:
        return True
    suffix = "/" + ov_path
    if not norm.endswith(suffix):
        return False
    prefix = norm[: -len(suffix)]
    anchor = ov_path.split("/", 1)[0]            # e.g. "rule-packs"
    return anchor not in prefix.split("/")


def resolve_file_policy(filepath, content, policy):
    """Resolve the effective policy for one file (per-file overrides).

    Returns (effective_policy, list of LintResult). A matching override whose
    GENERATED-marker requirement fails yields an ERROR and the base policy —
    fail loud: either the pack was hand-authored at a platform path or the
    policy entry is stale. ⛔ *policy* must be ``load_policy``'s: its
    file_overrides were judged there (``file_overrides_problems``, #3977) and
    are read here as judged — a malformed one handed in directly raises.
    """
    norm = Path(filepath).as_posix()
    for override in policy.get("file_overrides", []):
        ov_path = override["path"]
        if not _override_path_matches(norm, ov_path):
            continue
        if override.get("require_generated_marker", True):
            head = content.splitlines()[:GENERATED_MARKER_SCAN_LINES]
            if not any(GENERATED_MARKER in line for line in head):
                return policy, [LintResult(
                    filepath, None, None, "ERROR",
                    f"file_overrides entry for '{ov_path}' requires a "
                    f"{GENERATED_MARKER} header marker but none was found in "
                    f"the first {GENERATED_MARKER_SCAN_LINES} lines — "
                    "hand-authored files are fully linted"
                )]
        effective = policy.copy()
        effective.update(override.get("policy", {}))
        return effective, []
    return policy, []


#: --policy: the custom-rule lint policy, a YAML mapping merged over the
#: built-in one. An empty (or null) document reads as no override, declared
#: here (`empty_is`), as the old ``or {}`` did — but that ``or {}`` also read
#: ``[]``, ``0`` and ``""`` as no override and linted against the built-in
#: policy at rc 0 (#3445): any top level that is not a mapping is rc 2 now,
#: named, as is a path or content that cannot be read.
POLICY_DOCUMENT = _lib_input.Document("yaml", dict, empty_is=dict)


def load_policy(custom, path=None):
    """The policy to lint against: the built-in policy (the DEFAULT, not a
    fallback for a broken ``--policy``) with *custom* — the parsed
    --policy (``_lib_input.document``), None when not given — merged over it.

    ⛔ #1556: the previous version warned on stderr and carried on with the
    built-in policy, so `lint --policy <typo>` linted against different rules
    than the operator asked for and still exited 0. A warning nobody reads in
    CI is not a control. dev-rules #13 files "檔案/路徑不存在" and
    "malformed 輸入" under EXIT_CALLER_ERROR. #3445: the reading is
    ``_lib_input.document``'s — ``''`` (an unset shell variable) is supplied
    and refused there, never taken for "not given".
    """
    if custom is not None:
        retired = [RETIRED_POLICY_KEYS[k] for k in sorted(RETIRED_POLICY_KEYS) if k in custom]
        if retired:
            raise _lib_exitcodes.CallerError(
                f"--policy {safe_label(path)}: " + " ".join(retired), "policy_unknown_key")
        unknown = sorted(safe_label(str(k)) for k in custom if k not in POLICY_KEYS)
        if unknown:
            from _grar_validate import POLICY_KEYS as deployment_keys  # noqa: PLC0415
            deploy = [k for k in unknown if k in deployment_keys]
            hint = (f" {', '.join(deploy)} belong{'s' if len(deploy) == 1 else ''} to the "
                    "deployment policy: give that file to `--policy` of validate-config "
                    "or generate-routes, and this one to `validate-config --lint-policy`."
                    if deploy else "")
            raise _lib_exitcodes.CallerError(
                f"--policy {safe_label(path)}: the custom-rule lint policy has no key(s) "
                f"{', '.join(unknown)} "
                f"(it has {', '.join(sorted(POLICY_KEYS))}).{hint}", "policy_unknown_key")
    # A fresh copy of the built-in policy (builtin_policy deep-copies: a
    # caller appending to a nested list must not reach the cached one, #1616),
    # its keys judged like a --policy's: the file is the default, not code.
    # A --policy that sets every key needs no built-in one (#4099 review: it
    # was read, and refused when missing, under a complete --policy too).
    if custom is not None and POLICY_KEYS <= set(custom):
        merged = copy.deepcopy(custom)
    else:
        merged = builtin_policy()
    unknown = sorted(safe_label(str(k)) for k in merged if k not in POLICY_KEYS)
    missing = sorted(POLICY_KEYS - set(merged))
    if unknown or missing:
        raise _lib_exitcodes.CallerError(
            f"the built-in policy {builtin_policy_path()}: "
            + "; ".join([f"has no key(s) {', '.join(unknown)}"] * bool(unknown)
                        + [f"lacks {', '.join(missing)}"] * bool(missing)), "policy_invalid")
    if custom is not None:
        merged.update(custom)   # custom overrides defaults, key by key
    # #4061 / #3977: every value read below is judged here, the built-in
    # ones too — matched or not, the same answer.
    problems = [f"{key} {why}" for key, judge in POLICY_VALUE_PROBLEMS.items()
                for why in [judge(merged[key])] if why]
    problems += file_overrides_problems(merged["file_overrides"])
    if problems:
        source = f"--policy {safe_label(path)}" if custom is not None else "the built-in policy"
        raise _lib_exitcodes.CallerError(f"{source}: " + "; ".join(problems), "policy_invalid")
    return merged


def denied_function_problems(policy, names_of=None) -> "list[str]":
    """Every ``denied_functions`` entry of *policy* (top level and each
    ``file_overrides[].policy``) that no rule can call (#4099): a name the
    rule loader's parser does not accept as a function or an aggregation
    (``_lib_consumer_read.promql_names``) — a typo, ``holt_winters`` (gone in
    Prometheus 3), an experimental function the deployed Prometheus does not
    enable. ⛔ Such a deny denied nothing, silently. Judged once the run lints
    a file (it asks da-read); *names_of* defaults to ``promql_names``."""
    where = [("denied_functions", n) for n in policy.get("denied_functions", [])]
    for i, ov in enumerate(policy.get("file_overrides", [])):
        where += [(f"file_overrides[{i}].policy.denied_functions", n)
                  for n in (ov.get("policy") or {}).get("denied_functions", [])]
    if not where:
        return []
    verdicts = (names_of or _lib_consumer_read.promql_names)([n for _, n in where])
    return [f"{key} has {safe_label(name)!r}, which no rule can call: Prometheus' parser "
            f"(as it loads rule files, no experimental features) has no function or "
            f"aggregation of that name" for (key, name), ok in zip(where, verdicts) if not ok]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def collect_files(paths, exclude=()):
    """The files to lint: `_lib_consumer_read.files_to_read` (#3426) — a
    file as given, a directory's *.yaml / *.yml recursively, less the ones
    an *exclude* pattern matches."""
    return _lib_consumer_read.files_to_read(paths, exclude)


@exit_on_yaml_file_error  # a conf.d file --config-dir cannot use → rc 2, named
@_lib_tenant_values.exit_on_served_values_error  # --config-dir: da-guard missing or failing → rc 2
@_lib_parse_cache.exit_on_parse_tree_error  # --config-dir: no usable parse-tree → rc 2
def main():
    """CLI entry point: Custom Rule deny-list linter。."""
    try_utf8_stdout()
    parser = _lib_exitcodes.ToolArgumentParser(
        description=i18n_text(
            "檢查自訂的 Prometheus 規則檔是否符合平台政策",
            "Check custom Prometheus rule files against the platform policy")
    )
    # #3901: the scan targets are a declared input — each a file or a
    # directory, judged once by `selected` (below): not there, '' (an unset
    # shell variable: never the current directory), a parent that cannot be
    # entered, an entry that cannot be chosen are rc 2 naming the path, the
    # same with and without --ci (#1618: `lint /typo/dir --ci` was a clean
    # scan). Targets that are there and hold no YAML are a no-op without
    # --ci and a caller error with it (#3462: EMPTY_ALLOWED, judged below).
    _lib_input.add_input(
        parser, "paths", select=_lib_consumer_read.FILES_TO_READ, many=True,
        empty=_lib_input.EMPTY_ALLOWED,
        remedy="Do not drop the path to clear this — an absent target is not a clean one.",
        metavar="PATH", help=i18n_text(
            "規則檔或目錄，可給多個。目錄底下照 <目錄>/<租戶>/ 放",
            "Rule files or directories, one or more. In a directory, files go "
            "in <directory>/<tenant>/")
    )
    # #3755: what --rule-pack-dir selects is declared (`_lib_input`, the
    # rule-pack declaration RULE_PACKS) and judged once by `selected`: not
    # there, no directory or unlistable is rc 2 naming the flag. An empty
    # selection is a run over nothing as this tool reads it (EMPTY_ALLOWED):
    # an advisory note at rc 0, a caller error under --ci (below).
    _lib_input.add_input(
        parser, "--rule-pack-dir", select=_lib_consumer_read.RULE_PACKS,
        empty=_lib_input.EMPTY_ALLOWED, metavar="DIR",
        help=i18n_text(
            "改為檢查 rule-packs 目錄裡的 Rule Pack。不能與路徑或 "
            "--exclude 一起用",
            "Check the Rule Packs in a rule-packs directory instead. Not with "
            "paths or --exclude")
    )
    _lib_input.add_input(
        parser, "--policy", decode=POLICY_DOCUMENT,
        metavar="FILE", help=i18n_text(
            "自己的政策檔，逐鍵蓋過內建政策（預設：內建政策）",
            "Your own policy file; each key replaces the built-in one (default:"
            " the built-in policy)")
    )
    _lib_input.add_input(
        parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
        empty=_lib_input.EMPTY_REFUSED, metavar="DIR", help=i18n_text(
            "conf.d 目錄，用來查租戶有哪些 namespace。租戶的 namespace 與租戶 ID "
            "不同名時要給（預設：同名）。不能與 --rule-pack-dir 一起用",
            "The conf.d directory, to look up each tenant's namespaces. Needed "
            "when a tenant's namespace is not named like its ID (default: the "
            "same name). Not with --rule-pack-dir")
    )
    parser.add_argument(
        "--ci", action="store_true",
        help=i18n_text(
            "有 ERROR 時結束碼是 1，一個檔都沒選到時是 2。沒帶時兩者都"
            "是 0",
            "Exit 1 on an ERROR and 2 when no file is selected. Without it both"
            " exit 0")
    )
    parser.add_argument(
        "--exclude", action="append", default=[], metavar="GLOB",
        help=i18n_text(
            "不讀符合的檔，可重複指定。不含 / 時比對檔名，含 / 時比對相對於"
            "所給目錄的路徑",
            "Skip matching files; repeatable. Without a / it matches file "
            "names, with a / the path relative to the directory given")
    )
    parser.add_argument(
        "--migrated", action="store_true",
        help=i18n_text(
            "檢查的是 migrate 的產出，告警可以帶 da_migrated。"
            "不能與 --rule-pack-dir 一起用",
            "The files are output of migrate, whose alerts may carry "
            "da_migrated. Not with --rule-pack-dir")
    )
    args = parser.parse_args()
    if (args.rule_pack_dir is None) == (not args.paths):
        die_caller_error("give scan paths or --rule-pack-dir DIR (exactly one of them)")
    if args.rule_pack_dir is not None and args.exclude:
        die_caller_error("--exclude does not go with --rule-pack-dir: the rule packs are "
                         "declared by _lib_consumer_read.rule_pack_files, not by patterns")
    if args.rule_pack_dir is not None and args.migrated:
        die_caller_error("--migrated does not go with --rule-pack-dir: a rule pack is no "
                         "migrate-rule output")

    if args.rule_pack_dir is not None and args.config_dir is not None:
        die_caller_error("--config-dir does not go with --rule-pack-dir: a rule pack is no "
                         "tenant's, so no namespace of one is asked for")

    # ⛔ Do not drop --policy to clear a refusal here — that silently lints
    # against the built-in policy instead of yours.
    policy = load_policy(_lib_input.document(args, "policy", lang="en"), args.policy)

    # #3426: which files are linted is a declaration by path — the rule
    # packs of a rule-packs directory (RULE_PACKS, the one declaration), or
    # the targets less `--exclude`. An entry that cannot be chosen (an
    # undeclared YAML beside the packs, a dangling symlink), and an
    # `--exclude` that leaves nothing, are caller errors, named.
    try:
        if args.rule_pack_dir is not None:
            # #3755: the one judgement and the one listing of the directory
            # (`_lib_input.selected`; a CallerError is rc 2 naming the flag).
            # #1595 D1a: the custom-rule policy (required `tenant` label, the
            # tenant-isolation deny-list) governs TENANT packs. A declared
            # platform pack (`PLATFORM_PACKS`) watches the platform and has no
            # tenant by design, so it is not this policy's to judge.
            files = [str(f) for f in _lib_input.selected(args, "rule_pack_dir", lang="en")
                     if not _lib_consumer_read.is_platform_pack(
                         _lib_consumer_read.RULE_PACKS.member(f))]
        else:
            # #3901: the one judgement of the scan targets, and their files.
            files = _lib_input.selected(args, "paths", lang="en", exclude=args.exclude)
    except _lib_consumer_read.InputRefused as exc:
        label = ("--rule-pack-dir: " if args.rule_pack_dir is not None else "")
        die_caller_error(f"ERROR: {label}{_lib_consumer_read.error_text(exc)}")

    if not files:
        # #3462: under --ci a run that selected no file is a caller error, not
        # a pass — `lint <dir with no YAML> --ci` was rc 0, a governance gate
        # green over nothing (owner, 2026-11-02). Without --ci it stays the
        # advisory note below, rc 0.
        if args.ci:
            if args.rule_pack_dir is not None:
                label = f"--rule-pack-dir {safe_label(args.rule_pack_dir)}"
                wanted = (f"{_lib_consumer_read.RULE_PACKS.wanted}, less the declared "
                          "platform packs")
            else:
                label = ", ".join(safe_label(p) for p in args.paths)
                wanted = _lib_consumer_read.FILES_TO_READ_WANTED
            raise _lib_input.refuse_empty(label, wanted, lang="en")
        print("No YAML files found under: "
              + ", ".join(repr(p) for p in (args.paths or [args.rule_pack_dir])))
        sys.exit(EXIT_OK)

    # #4099: a deny of a name no rule can call denies nothing — judged now
    # that a file is linted (it asks da-read), before any is read
    try:
        names = denied_function_problems(policy)
    except _lib_consumer_read.ConsumerReadError as exc:
        die_caller_error(f"ERROR: denied_functions: {_lib_consumer_read.error_text(exc)}")
    if names:
        source = (f"--policy {safe_label(args.policy)}" if args.policy is not None
                  else "the built-in policy")
        raise _lib_exitcodes.CallerError(f"{source}: " + "; ".join(names), "policy_invalid")

    namespaces_of = tenant_namespaces_of(args)
    all_results = []
    files_checked = 0
    rules_checked = 0

    try:
        readings = read_rule_files(files)
    except _lib_consumer_read.ConsumerReadError as exc:
        die_caller_error(f"ERROR: rule files: {_lib_consumer_read.error_text(exc)}")
    # #4098: an alert may read a record of another file of the run, or of a
    # rule pack this layout ships
    try:
        records = context_records([rf for f in files for rf in readings[f]], files)
    except _lib_consumer_read.ConsumerReadError as exc:
        die_caller_error(f"ERROR: shipped rule packs: {_lib_consumer_read.error_text(exc)}")

    for filepath in files:
        # #4136: a scan path's file is a tenant's (TENANT_LAYOUT); a declared
        # rule pack (--rule-pack-dir) is the platform's, read by every tenant
        tenant = None
        if args.rule_pack_dir is None:
            tenant, why = author_tenant(filepath, args.paths)
            if why is not None:
                all_results.append(LintResult(filepath, None, None, "ERROR", why))
        try:
            results, count = lint_file(
                filepath, policy, readings[filepath],
                flag="--rule-pack-dir" if args.rule_pack_dir is not None else None,
                selected=True, records=records, tenant=tenant, migrated=args.migrated,
                namespaces=None if tenant is None else namespaces_of(tenant))
        except _lib_consumer_read.ConsumerReadError as exc:
            # #4080: da-read cannot read the file's expressions (missing,
            # older than lint, a fault): the reader's problem, named — no
            # traceback read as a defect of lint
            die_caller_error(f"ERROR: {safe_label(filepath)}: expressions: "
                             f"{_lib_consumer_read.error_text(exc)}")
        all_results.extend(results)
        files_checked += 1
        rules_checked += count

    # Output
    errors = [r for r in all_results if r.severity == "ERROR"]
    warns = [r for r in all_results if r.severity == "WARN"]

    for r in all_results:
        print(str(r))

    print()
    print(f"Scanned {files_checked} file(s), {rules_checked} rule(s).")
    print(f"  Errors: {len(errors)}  Warnings: {len(warns)}")

    if not errors and not warns:
        print("  ✅ All checks passed.")

    if args.ci and errors:
        sys.exit(EXIT_VIOLATION)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
