#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generate rule-packs/README.md from actual YAML rule pack files.

This tool auto-generates the Rule Pack table by scanning YAML files,
extracting rule counts, and generating markdown documentation.

Usage:
    python3 generate_rule_pack_readme.py                  # Dry-run (stdout)
    python3 generate_rule_pack_readme.py --update         # Write to rule-packs/README.md
    python3 generate_rule_pack_readme.py --check          # CI mode (exit 1 if drift)
"""

import os
import sys
from pathlib import Path
from typing import Dict, List, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "lint"))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_paths import classify_path  # noqa: E402  (#3276)
from _lib_io import (  # noqa: E402  (#3981: the committed README is a repo artifact)
    exit_on_output_write_error, write_repo_artifact)
import _lib_consumer_read  # noqa: E402  (#3206: rule files as Prometheus reads them)
from validate_docs_versions import count_rule_packs  # noqa: E402
# The metadata annotation templates' one spelling (#3483): the example below must
# match what check_leftouterjoin_enrichment enforces on the real packs.
from check_leftouterjoin_enrichment import METADATA_ANNOTATIONS  # noqa: E402
from _lib_versions import read_platform_version  # noqa: E402  (#4251: frontmatter version)

# Repo root = FOUR parents up (scripts/tools/dx/<file> → dx → tools → scripts →
# repo). The original default used three (→ the non-existent scripts/rule-packs/),
# which made both `make generate-rule-pack-readme` and the validate_all `--check`
# drift gate error out (FileNotFoundError → exit 2): a silently dead gate.
DEFAULT_RULE_PACKS_DIR = Path(__file__).resolve().parents[3] / _lib_consumer_read.RULE_PACKS.directory


def _rule_counts(groups: list) -> Tuple[int, int]:
    """(recording_rules_count, alert_rules_count) in *groups*."""
    record_count = 0
    alert_count = 0
    for group in groups:
        for rule in group.get("rules") or []:
            if "record" in rule:
                record_count += 1
            elif "alert" in rule:
                alert_count += 1
    return record_count, alert_count


def generate_table_rows(rule_packs_dir: Path) -> Tuple[List[Dict], int, int]:
    """
    Scan rule-packs directory and generate table rows.

    Returns:
        (list_of_rows, total_records, total_alerts)
    """
    # #741 S3b: exclude the tenant-authored custom-alerts deployed pack from the
    # platform rule-pack README table / counts (not platform coverage). Shared
    # exclusion set, consistent with generate_rule_pack_stats.py / validate_docs_versions.py.
    _EXCLUDE = {"custom-alerts"}
    # #3471: the rule packs are the one declaration's (rule-pack-*.yaml|yml;
    # an undeclared YAML beside them raises `SourcesUnlisted`, named).
    yaml_files = [f for f in _lib_consumer_read.rule_pack_files(rule_packs_dir)
                  if _lib_consumer_read.RULE_PACKS.member(f) not in _EXCLUDE]

    if not yaml_files:
        raise FileNotFoundError(f"No rule pack YAML files found in {rule_packs_dir}")

    rows = []
    total_records = 0
    total_alerts = 0

    # #3206 (ADR-036 §12): the packs are read the way Prometheus' rule loader
    # reads them (`da-read prometheus-rules`, one run for all). A pack the
    # loader refuses raises `RuleFilesRefused` — it used to be a warning and
    # a row of zeros.
    rule_files = _lib_consumer_read.prometheus_rule_files(yaml_files)
    for yaml_file, rule_file in zip(yaml_files, rule_files):
        # Extract name from filename: rule-pack-mariadb.yaml -> MariaDB
        pack_name = _lib_consumer_read.RULE_PACKS.member(yaml_file)
        display_name = pack_name.replace("-", " ").title()

        # Special cases for acronyms
        display_name = display_name.replace("Jvm", "JVM").replace("Db2", "DB2")

        records, alerts = _rule_counts(rule_file.groups)
        total = records + alerts

        total_records += records
        total_alerts += alerts

        rows.append({
            "name": display_name,
            "file": yaml_file.name,
            "records": records,
            "alerts": alerts,
            "total": total,
        })

    return rows, total_records, total_alerts


def generate_readme_content(rows: List[Dict], total_records: int, total_alerts: int,
                            pack_count: int) -> str:
    """
    Generate the full README.md content with header, table, and footer.

    `pack_count` is the prose pack-count (number of preloaded platform rule
    packs; see the derivation in main()). It is derived by the caller rather
    than hardcoded so the header / "Dynamic Runbook Injection" prose can't go
    stale as packs are added.
    """
    # Build table header
    lines = []
    lines.append("---")
    lines.append('title: "Rule Packs — 模組化 Prometheus 規則"')
    lines.append("tags: [overview, introduction]")
    lines.append("audience: [all]")
    lines.append(f"version: {read_platform_version()}")
    lines.append("lang: zh")
    lines.append("---")
    lines.append("# Rule Packs — 模組化 Prometheus 規則")
    lines.append("")
    lines.append("> 讀租戶閾值的 Rule Pack 由三件套組成：Normalization Recording Rules + Threshold Normalization + Alert Rules；不讀租戶閾值的 pack 沒有 Threshold Normalization。")
    lines.append(f"> **所有 {pack_count} 個 Rule Pack 已透過 Projected Volume 架構預載入 Prometheus 中** (分散於 `configmap-rules-*.yaml`)。")
    lines.append("> 未部署 exporter 的 pack 不會產生 metrics，因此 alert 不會誤觸發 (near-zero cost)。")
    lines.append(">")
    # MkDocs-relative paths: rule_packs_bridge.py copies this file to
    # docs/rule-packs/README.md at build time, so `../X.md` resolves to
    # docs/X.md. These are intentionally allowlisted in .doclinkignore
    # (check_doc_links.py traverses from the repo-root rule-packs/ dir where
    # they look broken). Do NOT "fix" to ../README.md / ../docs/X.md — that
    # breaks `mkdocs build --strict` (→ docs/docs/X.md, which does not exist).
    lines.append("> **其他文件：** [Home](../index.md) (概覽) · [Migration Guide](../migration-guide.md) (遷移指南) · [Architecture & Design](../architecture-and-design.md) (技術深度)")
    lines.append("")
    lines.append("## 支援的整合 (Supported Integrations)")
    lines.append("")

    # Table header
    lines.append("| Rule Pack | File | Recording Rules | Alert Rules | Total |")
    lines.append("|-----------|------|-----------------|-------------|-------|")

    # Table rows
    for row in rows:
        lines.append(
            f"| {row['name']} | {row['file']} | {row['records']} | {row['alerts']} | {row['total']} |"
        )

    # Summary row
    lines.append(f"| **TOTAL** | | **{total_records}** | **{total_alerts}** | **{total_records + total_alerts}** |")
    lines.append("")

    # Architecture section
    lines.append("## 架構說明")
    lines.append("")
    lines.append("每個 Rule Pack 擁有獨立的 ConfigMap (`k8s/03-monitoring/configmap-rules-*.yaml`)，")
    lines.append("透過 Kubernetes **Projected Volume** 統一掛載至 Prometheus 的 `/etc/prometheus/rules/`。")
    lines.append("各團隊 (DBA, K8s Infra, Search) 可獨立維護自己的 ConfigMap，不會產生 PR 衝突。")
    lines.append("此目錄 (`rule-packs/`) 保留各 pack 的獨立 YAML 作為**權威參考 (canonical source)**，")
    lines.append("方便查閱各 pack 的完整結構和 PromQL 表達式。")
    lines.append("")
    lines.append("### 為什麼全部預載？")
    lines.append("")
    lines.append("- **成本**: 沒有對應 metric 的 recording rule 會回傳空結果集，CPU 額外開銷 < 0.1%，evaluation 時間幾乎無增長。")
    lines.append("- **簡化**: 新增 exporter 後只需配置 `_defaults.yaml` + tenant YAML，不需修改 Prometheus 設定。")
    # #3682: no per-pack enumeration here — a hand-written list of which packs
    # use absent() went stale the moment a pack changed (it still named
    # mariadb after its absent() rule was removed), and this generator does
    # not read the platform pack that lives only under k8s/.
    lines.append("- **安全**: 唯一的風險是 `absent()`：它在 metric 不存在時就觸發，所以只適合監看一定會被 scrape 的目標（例如 platform pack 監看 threshold-exporter 自己）。租戶 exporter 的存活不用 `absent()`，改由 `TenantExporterAbsent` 逐租戶判斷，只納管在 `_expected_exporters` 宣告了 exporter kind 的租戶；條目寫成 `kind@cluster` 時逐叢集判斷——只在 exporter 的存在序列帶 `da_cluster` 的地方成立；序列沒有 `da_cluster` 時，該租戶這一種只要有一個 exporter 在回應，它宣告的每個叢集都算存在（見 liveness pack 的檔頭）。")
    lines.append("")
    lines.append("### 動態卸載 (optional: true)")
    lines.append("")
    lines.append("所有 Rule Pack 在 Projected Volume 中均設定 `optional: true`，這代表：")
    lines.append("")
    lines.append("- **卸載不崩潰**: 刪除任何 Rule Pack 的 ConfigMap（`kubectl delete cm prometheus-rules-<type> -n monitoring`）後，Prometheus **不會 Crash**，只是對應的規則消失。")
    lines.append("- **適用場景**: 大型客戶可能有自己的規則體系，需要關閉平台的黃金標準 Rule Pack，改用 `custom_` 前綴的遷移規則或完全自訂的規則。")
    lines.append("- **重新載入**: 重新 `kubectl apply` 對應的 ConfigMap YAML 即可恢復。Prometheus 的 `--web.enable-lifecycle` 端點或 SHA-256 hash 偵測會自動觸發重載。")
    lines.append("")
    lines.append("```bash")
    lines.append("# 卸載 MongoDB Rule Pack（不影響其他 pack 和 Prometheus 運行）")
    lines.append("kubectl delete cm prometheus-rules-mongodb -n monitoring")
    lines.append("")
    lines.append("# 驗證 Prometheus 正常")
    lines.append("kubectl logs -n monitoring deploy/prometheus --tail=5")
    lines.append("")
    lines.append("# 恢復")
    lines.append("kubectl apply -f k8s/03-monitoring/configmap-rules-mongodb.yaml")
    lines.append("```")
    lines.append("")
    lines.append("## 自訂 Rule Pack")
    lines.append("")
    lines.append("每個 Rule Pack 遵循統一結構：")
    lines.append("")
    lines.append("```yaml")
    lines.append("groups:")
    lines.append("  # 1. Normalization Recording Rules")
    lines.append("  - name: <db>-normalization")
    lines.append("    rules:")
    lines.append("      - record: tenant:<metric>:<function>   # sum/max/rate5m")
    lines.append("        expr: ...")
    lines.append("")
    lines.append("  # 2. Threshold Normalization")
    lines.append("  - name: <db>-threshold-normalization")
    lines.append("    rules:")
    lines.append("      - record: tenant:alert_threshold:<metric>")
    lines.append("        expr: max by(tenant) (user_threshold{component=\"<component>\", metric=\"<metric>\", severity=\"warning\"})")
    lines.append("")
    lines.append("  # 3. Alert Rules (使用 group_left + unless maintenance；metadata 只在 annotations)")
    lines.append("  - name: <db>-alerts")
    lines.append("    rules:")
    lines.append("      - alert: <AlertName>")
    lines.append("        expr: |")
    lines.append("          (")
    lines.append("            tenant:<metric>:<function> > on(tenant) group_left tenant:alert_threshold:<metric>")
    lines.append("          )")
    lines.append("          unless on(tenant)")
    lines.append("          (user_state_filter{filter=\"maintenance\"} == 1)")
    lines.append("        labels:")
    lines.append("          severity: warning")
    lines.append("          maintenance: mute   # 必填：mute｜page；上面兩行維護條件由 generate_rulepack_derived.py 依它寫入")
    lines.append("        annotations:")
    for label, tpl in METADATA_ANNOTATIONS.items():
        lines.append(f"          {label}: \"{tpl}\"")
    lines.append("```")
    lines.append("")
    lines.append("### Dynamic Runbook Injection")
    lines.append("")
    lines.append("租戶 metadata（runbook_url、owner、tier）來自 threshold-exporter 依租戶 `_metadata` 輸出的 `tenant_metadata_info`（值永遠為 1）。告警**不 join** 這個指標，而是在 annotations 裡用上面那個查詢樣板讀出來（`check_leftouterjoin_enrichment.py` 鎖定唯一寫法，並擋下任何 metadata join）。租戶沒有 `_metadata` 時樣板輸出空字串，告警照常觸發。")
    lines.append("")
    lines.append("為什麼不 join（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)）：join 會把 metadata 變成告警 label、也就是告警身分的一部分。threshold-exporter 跑多個副本、各自 reload（每隔 reloadInterval 檢查、ConfigMap 由各節點 kubelet 各自同步），改 metadata 後一兩分鐘內兩個副本會送出不同的值；join 每次評估可能挑到不同的那筆（VictoriaMetrics 的 `topk` 平手時就會），label 一變告警身分就變、`for:` 重來，該租戶在空窗內不觸發。放在 annotation 裡，空窗內頂多顯示其中一個副本的值，告警身分與觸發都不受影響。")
    lines.append("")
    lines.append("內建 Rule Pack 帶 metadata 的告警都用這個樣板；**自訂 Rule Pack 也請照用**，不要用 `{{ $labels.runbook_url }}` 之類的 label 參照——告警上已沒有這些 label。依 runbook_url／owner／tier label 路由的 Alertmanager 設定要改成依 tenant 路由。")
    lines.append("")
    lines.append("## Exporter 文件連結")
    lines.append("")
    lines.append("- **mysqld_exporter**: https://github.com/prometheus/mysqld_exporter")
    lines.append("- **redis_exporter**: https://github.com/oliver006/redis_exporter")
    lines.append("- **mongodb_exporter**: https://github.com/percona/mongodb_exporter")
    lines.append("- **elasticsearch_exporter**: https://github.com/prometheus-community/elasticsearch_exporter")
    lines.append("- **query-exporter** (Oracle, DB2; queries in `exporters/oracle.yaml`, `exporters/db2.yaml`): https://github.com/albertodonato/query-exporter")
    lines.append("- **ClickHouse 內建 /metrics**：沒有獨立 exporter（本 pack 讀的指標名不是 clickhouse_exporter 的）")
    lines.append("- **kafka_exporter**: https://github.com/danielqsj/kafka-exporter")
    lines.append("- **RabbitMQ 內建 rabbitmq_prometheus plugin**：沒有獨立 exporter，需開 `prometheus.return_per_object_metrics = true`（kbudde/rabbitmq_exporter 已 EOL，不支援）")
    lines.append("- **kube-state-metrics**: https://github.com/kubernetes/kube-state-metrics")

    return "\n".join(lines) + "\n"


def count_preloaded_packs(rule_packs_dir: Path) -> int:
    """Prose pack-count: the platform's preloaded rule packs.

    ⛔ #1451: delegates to `validate_docs_versions.count_rule_packs`, the same
    counter the README badge is written and checked with. This used to count
    the configmaps itself (missing any rule-pack-*.yaml without a configmap)
    and, with no k8s tree beside `rule_packs_dir`, fell back to a different
    set that approximated the right number by counting custom-alerts in place
    of `platform`.

    Raises FileNotFoundError when that k8s tree is missing (a
    `--rule-packs-dir` pointed at a detached copy): the count reads the
    configmap copies beside the packs as well, and refuses to count without
    them.
    """
    k8s_rules_dir = rule_packs_dir.parent / _lib_consumer_read.CONFIGMAP_RULES.directory
    # #3276: the shared judgement of a path derived from --rule-packs-dir —
    # one under a parent the caller cannot enter is named, not a traceback.
    problem = classify_path(k8s_rules_dir, "dir", lang="en")
    if problem is not None:
        raise FileNotFoundError(
            f"{problem.message} — the pack count needs {k8s_rules_dir} beside "
            f"{rule_packs_dir} (it reads the configmap copies too)")
    return count_rule_packs(rule_packs_dir, k8s_rules_dir)["pack_count"]


def _readme_path(rule_packs_dir: Path) -> Path:
    """The README this tool owns, beside the rule packs it describes."""
    return rule_packs_dir / "README.md"


@exit_on_output_write_error
def main():
    """CLI entry point: Generate rule-packs/README.md from actual YAML rule pack files."""
    parser = ToolArgumentParser(
        description="Auto-generate rule-packs/README.md from YAML files"
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Write to rule-packs/README.md (default: dry-run to stdout)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="CI mode: compare current vs generated, exit 1 if drift",
    )
    parser.add_argument(
        "--rule-packs-dir",
        type=Path,
        default=DEFAULT_RULE_PACKS_DIR,
        help="Path to rule-packs directory",
    )

    args = parser.parse_args()

    # #3276: the shared judgement of a caller-given path — a glob of a
    # directory the caller cannot enter finds nothing, which read as "no rule
    # pack YAML files".
    problem = classify_path(args.rule_packs_dir, "dir", lang="en", flag="--rule-packs-dir")
    if problem is not None:
        print(f"Error: {problem.message}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    try:
        rows, total_records, total_alerts = generate_table_rows(args.rule_packs_dir)
        pack_count = count_preloaded_packs(args.rule_packs_dir)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    except _lib_consumer_read.ConsumerReadError as e:
        print(f"Error: rule files: {_lib_consumer_read.error_text(e)}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    generated_content = generate_readme_content(rows, total_records, total_alerts, pack_count)
    readme_path = _readme_path(args.rule_packs_dir)

    if args.check:
        # Read current README and compare
        try:
            with open(readme_path, encoding="utf-8") as f:
                current_content = f.read()
        except IOError as e:
            print(f"Error: Failed to read {readme_path}: {e}", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)

        if current_content != generated_content:
            print(
                f"Error: {readme_path} is out of sync with rule pack YAML files.",
                file=sys.stderr,
            )
            print(
                "Run: python3 scripts/tools/dx/generate_rule_pack_readme.py --update",
                file=sys.stderr,
            )
            sys.exit(EXIT_VIOLATION)
        else:
            print(f"OK: {readme_path} is in sync.", file=sys.stderr)
            sys.exit(EXIT_OK)

    elif args.update:
        # #3981: through the artifact entry — atomic, LF on every platform
        # (a regen on the Windows host matches `*.md eol=lf`), and a target
        # that is not a regular file is refused before it is opened (a FIFO
        # there used to hang this run). A failure is rc 2, named, by
        # `exit_on_output_write_error` on `main`.
        write_repo_artifact(readme_path, generated_content)
        print(f"Updated {readme_path}", file=sys.stderr)

    else:
        # Default: dry-run (print to stdout)
        print(generated_content)


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
