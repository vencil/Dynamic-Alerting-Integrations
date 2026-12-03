#!/usr/bin/env python3
"""check_metric_dictionary.py — Metric Dictionary 自動驗證

交叉驗證 metric-dictionary.yaml 與 Rule Pack 的契約，違反一律是 error：
  1. `golden_rule` 必填（#4451），必須是 rule pack 裡存在的告警，而且必須讀
     字典鍵（直接讀，或經 recording rule 讀；#4479）。migrate 遇到只讀這個
     指標的告警就不遷移，改叫使用者靠這條黃金規則——它不看這個指標，就是
     把客戶的告警丟掉。
  2. `rule_pack` 必須是 `golden_rule` 所在的 pack（#4479）。
  3. `maps_to` 是租戶閾值 key（issue 1196）：必須有 rule pack 告警讀它，
     `golden_rule` 必須是其中之一。migrate 把它原樣告訴使用者，錯了就是在教
     錯的設定。
  字典鍵因 1 必然是 pack 讀的名稱；pack 讀的名稱是否真的存在，pack 有
  `exporters:` 時由 check_exporter_capture.py 對釘住版本的真實抓取核對。
  pack 讀、字典沒收的指標不報：migrate 對它照常遷移，不丟任何告警。

用法:
    python3 scripts/tools/lint/check_metric_dictionary.py [--ci] [--json]
"""

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Set

import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
# #4064: the dictionary is read as every other reader of it reads it
# (`load_yaml_file`: a key given twice is an error, naming the file).
from _lib_io import exit_on_yaml_file_error, load_yaml_file  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
import _lib_consumer_read  # noqa: E402  (#3206: rule files as Prometheus reads them)
sys.path.insert(0, os.path.join(str(_THIS_DIR), "..", "ops"))
import _threshold_alerts  # noqa: E402  (rule pack 讀者索引，issue 1196)
import _registry_lib  # noqa: E402  (pack 的 metric_prefixes，#4479)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent

METRIC_DICT = REPO_ROOT / "scripts" / "tools" / "metric-dictionary.yaml"
# #3471: the directories and which files there are rule files are the one
# declaration (`_lib_consumer_read.RULE_SOURCES`).
RULE_PACKS_DIR = REPO_ROOT / _lib_consumer_read.RULE_PACKS.directory
K8S_RULES_DIR = REPO_ROOT / _lib_consumer_read.CONFIGMAP_RULES.directory


def load_dictionary_metrics(path: Path) -> Set[str]:
    """Load metric names from metric-dictionary.yaml.

    The dictionary maps legacy_metric → {maps_to, golden_rule, rule_pack}.
    We extract both the legacy metric keys and the maps_to values.
    """
    if not path.is_file():
        return set()

    data = load_yaml_file(path)
    if not isinstance(data, dict):
        return set()

    metrics = set()
    for legacy_key, info in data.items():
        metrics.add(legacy_key)
        if isinstance(info, dict) and "maps_to" in info:
            metrics.add(info["maps_to"])

    return metrics


def extract_rule_pack_metrics(rule_packs_dir: Path,
                               k8s_dir: Path,
                               refused: "List[str] | None" = None) -> Dict[str, Set[str]]:
    """Extract metric names used in Rule Pack YAML files.

    Returns dict mapping pack_name → set of metric names.
    Scans both rule-packs/ source and k8s/ ConfigMaps, each rule file read
    the way Prometheus' rule loader reads it (#3206, ADR-036 §12: one
    `da-read prometheus-rules` run for the packs, one for the ConfigMaps,
    whose outer layer is read the way kubectl reads it). A rule file the
    loader refuses is appended to *refused* (``<file>: <reason>``) — or,
    without that list, raises ``RuleFilesRefused``.
    """
    packs: Dict[str, Set[str]] = {}
    exprs: List[tuple] = []

    def _extract_from_rules(rules_data, pack_name):
        packs.setdefault(pack_name, set())
        if not rules_data or "groups" not in rules_data:
            return
        for group in rules_data["groups"]:
            for rule in group.get("rules", []):
                expr = rule.get("expr", "")
                if isinstance(expr, str) and expr:
                    exprs.append((pack_name, expr))

    results = []
    # rule-packs/ directory
    packs_src = _lib_consumer_read.RULE_PACKS
    if rule_packs_dir.is_dir():
        files = packs_src.files_in(rule_packs_dir)
        results += [(packs_src.member(f), rf) for f, rf in zip(
            files, _lib_consumer_read.prometheus_rule_file_results(files))]

    # k8s/ ConfigMaps
    cms_src = _lib_consumer_read.CONFIGMAP_RULES
    if k8s_dir.is_dir():
        files = cms_src.files_in(k8s_dir)
        results += [(cms_src.member(rf.manifest), rf)
                    for rf in _lib_consumer_read.manifest_rule_file_results(files)
                    if rf.kind == "ConfigMap"]

    bad = [rf for _name, rf in results if rf.problem is not None]
    if bad and refused is None:
        raise _lib_consumer_read.RuleFilesRefused([rf for _n, rf in results])
    for rf in bad:
        refused.append(f"{rf.path}: {rf.problem}")
    for name, rf in results:
        if rf.problem is None:
            _extract_from_rules(rf.documents[0], name)
    # #4150: the metrics an expression reads are Prometheus' parse tree's —
    # a lowercase-only token regex less a hand list of function names missed
    # every ClickHouse* metric and counted label values.
    for (name, _), names in zip(exprs, _lib_consumer_read.promql_metric_names([e for _, e in exprs])):
        if isinstance(names, _lib_consumer_read.InputRefused):
            raise names  # a rule file Prometheus loaded parses; never reached
        packs[name].update(names)

    return packs


def rule_pack_alerts() -> Dict[str, Dict[str, Set[str]]]:
    """{告警名: {pack: 它讀的指標名}}，rule-packs/ 照 Prometheus 的 rule loader
    讀出來的（#4357：不掃 YAML 原文——flow mapping、帶引號的名稱讀錯，註解與
    block scalar 裡的 ``- alert:`` 文字讀成告警）。經 recording rule 讀的，算
    成那條 recording rule（同一個 pack 檔的，遞移）讀的指標，record 名本身不算
    （#4479）。loader 拒收任何一個 pack 時丟 ``RuleFilesRefused``。"""
    # #3471: the rule packs are the one declaration's; the registry beside
    # them is declared no rule file and holds no alert.
    src = _lib_consumer_read.RULE_PACKS
    paths = src.files_in(RULE_PACKS_DIR) if RULE_PACKS_DIR.is_dir() else []
    rules = [(src.member(path), kind, str(rule[kind]), str(rule.get("expr", "")))
             for path, rule_file in zip(paths, _lib_consumer_read.prometheus_rule_files(paths))
             for group in rule_file.groups
             for rule in group.get("rules") or []
             if isinstance(rule, dict)
             for kind in ("alert", "record") if kind in rule]
    # #4150: what an expression reads is its parse tree's, in one da-read run
    reads = _lib_consumer_read.promql_metric_names([r[3] for r in rules], raise_refused=True)
    # a record is followed within its own pack's file only: that file's rules
    # are what the pack's exporter capture checks (check_exporter_capture
    # `pack_reads`), so a name reached through another pack's record would be
    # a key no capture holds to its exporter
    records: Dict[str, Dict[str, List[List[str]]]] = {}
    for (pack, kind, name, _), names in zip(rules, reads):
        if kind == "record":
            records.setdefault(pack, {}).setdefault(name, []).append(names)

    def raw(own, names, seen) -> Set[str]:
        out: Set[str] = set()
        for name in names:
            if name in own and name not in seen:
                seen.add(name)
                for body in own[name]:
                    out |= raw(own, body, seen)
            elif name not in own:
                out.add(name)
        return out

    alerts: Dict[str, Dict[str, Set[str]]] = {}
    for (pack, kind, name, _), names in zip(rules, reads):
        if kind == "alert":
            alerts.setdefault(name, {}).setdefault(pack, set()).update(
                raw(records.get(pack, {}), names, set()))
    return alerts


_READERS_INDEX: "Dict[tuple, dict]" = {}


def alerts_reading_key(key: str):
    """讀 ``key`` 的告警，掃的是本 lint 的 RULE_PACKS_DIR（含經由 recording rule
    間接讀，規則同 `_threshold_alerts.build_index`）。沒有 rule pack 時回 None。

    索引對同一組 pack 只建一次：rule pack 經 da-read 讀（#3206），一次讀全部，
    不是每個 key 一個子行程。"""
    packs = (tuple(_lib_consumer_read.RULE_PACKS.files_in(RULE_PACKS_DIR))
             if RULE_PACKS_DIR.is_dir() else ())
    if not packs:
        return None
    if packs not in _READERS_INDEX:
        _READERS_INDEX[packs] = _threshold_alerts.build_index(list(packs))
    return _READERS_INDEX[packs].get(key, ())


def check_dictionary_contract(dict_data, alerts, readers_of, prefixes=None) -> List[Dict]:
    """golden_rule／rule_pack／maps_to 的契約，違反一律是 error。*alerts* 是
    ``rule_pack_alerts()`` 的形狀：{告警名: {pack: 它讀的指標名}}；*prefixes*
    是 {pack: metric_prefixes}，預設取 registry 的。"""
    if prefixes is None:
        prefixes = _registry_lib.pack_metric_prefixes()
    every_prefix = tuple(p for ps in prefixes.values() for p in ps)
    issues: List[Dict] = []
    if not isinstance(dict_data, dict):
        return issues
    for metric, info in sorted(dict_data.items()):
        if not isinstance(info, dict):
            continue
        key = info.get("maps_to")
        golden = info.get("golden_rule")
        if not golden:
            # #4451: migrate_rule acts on an entry only through its
            # golden_rule; one without is reference text no reader acts on,
            # and three of the ten such entries named metrics the pinned
            # exporters do not serve.
            issues.append({"severity": "error", "check": "no-golden-rule", "metric": metric,
                           "message": (f"'{metric}' 沒有 golden_rule：migrate 只依 golden_rule 行動，"
                                       f"沒有的條目不改變任何輸出——刪掉它")})
            continue
        readers = None
        if key:
            readers = readers_of(key)
            if readers is None:
                issues.append({"severity": "error", "check": "readers-unknown",
                               "metric": metric,
                               "message": f"'{metric}': 找不到 rule pack，無法判定 maps_to '{key}' 的讀者"})
                continue
            if not readers:
                issues.append({"severity": "error", "check": "unread-key", "metric": metric,
                               "message": (f"'{metric}' 的 maps_to '{key}' 沒有任何 rule pack 告警讀"
                                           f"（照設等於設了不生效的 key）；固定判斷的黃金規則請寫 maps_to: null")})
        if golden not in alerts:
            issues.append({"severity": "error", "check": "missing-golden-rule", "metric": metric,
                           "message": f"'{metric}' 的 golden_rule '{golden}' 不是 rule pack 裡存在的告警"})
            continue
        packs = alerts[golden]
        pack = info.get("rule_pack")
        if pack not in packs:
            # #4479: rule_pack is where migrate tells the user the golden rule is
            issues.append({"severity": "error", "check": "wrong-rule-pack", "metric": metric,
                           "message": (f"'{metric}' 的 rule_pack '{pack}' 不是 golden_rule "
                                       f"'{golden}' 所在的 pack（{', '.join(sorted(packs))}）")})
        elif not metric.startswith(prefixes.get(pack) or every_prefix):
            # #4479: the exporter capture holds a pack's reads to its exporter
            # only under the pack's metric_prefixes (`_judged`); a platform
            # family a golden rule also reads (user_threshold) is no
            # exporter's metric and no legacy rule's
            issues.append({"severity": "error", "check": "not-an-exporter-metric",
                           "metric": metric,
                           "message": (f"'{metric}' 不在 {pack} pack 的 metric_prefixes 下"
                                       f"（{', '.join(prefixes.get(pack) or every_prefix)}）："
                                       f"不是 exporter 的指標，Exporter Capture 不核對它")})
        elif metric not in packs[pack]:
            # #4479: migrate drops a legacy alert that reads only this metric,
            # and names this golden rule as what watches it instead
            issues.append({"severity": "error", "check": "golden-rule-ignores-metric",
                           "metric": metric,
                           "message": (f"golden_rule '{golden}' 不讀 '{metric}'（它讀 "
                                       f"{', '.join(sorted(packs[pack])) or '沒有指標'}）："
                                       f"migrate 會丟掉只讀這個指標的告警、說它由 '{golden}' 涵蓋"
                                       f"——把鍵改成它讀的名稱，或刪掉這個條目")})
        if readers and golden not in readers:
            issues.append({"severity": "error", "check": "golden-rule-ignores-key",
                           "metric": metric,
                           "message": (f"'{metric}' 的 golden_rule '{golden}' 不讀 maps_to '{key}'"
                                       f"（讀它的是 {', '.join(readers)}）")})
    return issues


@exit_on_yaml_file_error  # #4064: an unreadable dictionary → rc 2, the file named
def main():
    try_utf8_stdout()
    parser = argparse.ArgumentParser(
        description="Metric Dictionary 自動驗證")
    parser.add_argument("--ci", action="store_true",
                        help="CI 模式: 有 error 時 exit 1")
    parser.add_argument("--json", action="store_true",
                        help="JSON 格式輸出")
    args = parser.parse_args()

    if not METRIC_DICT.is_file():
        print(f"WARNING: metric-dictionary.yaml 不存在: {METRIC_DICT}",
              file=sys.stderr)
        sys.exit(EXIT_OK)

    dict_metrics = load_dictionary_metrics(METRIC_DICT)
    refused: List[str] = []
    try:
        rule_pack_metrics = extract_rule_pack_metrics(RULE_PACKS_DIR, K8S_RULES_DIR, refused)
        issues = []
        # #3206: a rule file Prometheus' rule loader refuses is an error that
        # names it — its metrics are not counted around it.
        for line in refused:
            issues.append({
                "severity": "error",
                "check": "rule-file-refused",
                "message": f"Prometheus' rule loader refuses {line}",
            })
        all_rp_metrics = set()
        for metrics in rule_pack_metrics.values():
            all_rp_metrics.update(metrics)

        dict_data = load_yaml_file(METRIC_DICT) or {}
        issues += check_dictionary_contract(dict_data, rule_pack_alerts(), alerts_reading_key)
    except _lib_consumer_read.ConsumerReadError as exc:
        # no da-read / da-crdecode (or a pack refused while indexing readers)
        print(f"ERROR: rule files: {_lib_consumer_read.error_text(exc)}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    errors = [i for i in issues if i["severity"] == "error"]
    warnings = [i for i in issues if i["severity"] == "warning"]

    status = EXIT_VIOLATION if args.ci and errors else EXIT_OK
    if args.json:
        return Report({
            "check": "metric-dictionary",
            "dictionary_entries": len(dict_metrics),
            "rule_pack_metrics": len(all_rp_metrics),
            "rule_packs_scanned": len(rule_pack_metrics),
            "issues": issues,
            "summary": {"errors": len(errors), "warnings": len(warnings)},
        }, status)  # #3216: run() encodes it
    else:
        print(f"Metric Dictionary: {len(dict_metrics)} 條目")
        print(f"Rule Pack metrics: {len(all_rp_metrics)} 個（"
              f"掃描 {len(rule_pack_metrics)} 個 pack）")
        print()

        if not issues:
            print("✓ Metric Dictionary 與 Rule Pack 使用完全一致。")
        else:
            for issue in issues:
                icon = "✗" if issue["severity"] == "error" else "⚠"
                print(f"  {icon} [{issue['check']}] {issue['message']}")
            print()
            print(f"總計: {len(errors)} 錯誤, {len(warnings)} 警告")

    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
