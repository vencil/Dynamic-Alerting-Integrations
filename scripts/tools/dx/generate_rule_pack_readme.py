#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generate rule-packs/README.md from actual YAML rule pack files.

The pack table is derived: rule counts from the YAML files, names and exporter
links from pack-catalog.yaml. The prose lives in README_TEMPLATE below, the
exporters a multi-node deployment needs in EXPORTER_COUNTS.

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
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "ops"))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_paths import classify_path  # noqa: E402  (#3276)
from _lib_io import (  # noqa: E402  (#3981: the committed README is a repo artifact)
    exit_on_output_write_error, write_repo_artifact)
import _lib_consumer_read  # noqa: E402  (#3206: rule files as Prometheus reads them)
import _lib_pack_catalog  # noqa: E402  (required packs are not optional)
import _registry_lib as registry_lib  # noqa: E402  (which packs a tenant runs an exporter for)
# The metadata annotation templates' one spelling (#3483): the example below must
# match what check_metadata_annotations enforces on the real packs.
from check_metadata_annotations import METADATA_ANNOTATIONS  # noqa: E402

# Repo root = FOUR parents up (scripts/tools/dx/<file> → dx → tools → scripts →
# repo). The original default used three (→ the non-existent scripts/rule-packs/),
# which made both `make generate-rule-pack-readme` and the validate_all `--check`
# drift gate error out (FileNotFoundError → exit 2): a silently dead gate.
DEFAULT_RULE_PACKS_DIR = Path(__file__).resolve().parents[3] / _lib_consumer_read.RULE_PACKS.directory


def generate_table_rows(rule_packs_dir: Path) -> Tuple[List[Dict], int, int]:
    """
    Scan rule-packs directory and generate table rows.

    Returns:
        (list_of_rows, total_records, total_alerts)
    """
    # The compiled packs (custom-alerts) are tenant-authored, not platform
    # coverage: left out as every pack count leaves them out (COMPILED_PACKS).
    # #3471: the rule packs are the one declaration's (rule-pack-*.yaml|yml;
    # an undeclared YAML beside them raises `SourcesUnlisted`, named).
    yaml_files = [f for f in _lib_consumer_read.rule_pack_files(rule_packs_dir)
                  if _lib_consumer_read.RULE_PACKS.member(f) not in _lib_consumer_read.COMPILED_PACKS]

    if not yaml_files:
        raise FileNotFoundError(f"No rule pack YAML files found in {rule_packs_dir}")

    rows = []
    total_records = 0
    total_alerts = 0

    # #3206 (ADR-203 §12): the packs are read the way Prometheus' rule loader
    # reads them (`da-read prometheus-rules`, one run for all). A pack the
    # loader refuses raises `RuleFilesRefused` — it used to be a warning and
    # a row of zeros.
    rule_files = _lib_consumer_read.prometheus_rule_files(yaml_files)
    for yaml_file, rule_file in zip(yaml_files, rule_files):
        # Extract name from filename: rule-pack-mariadb.yaml -> MariaDB
        pack_name = _lib_consumer_read.RULE_PACKS.member(yaml_file)
        records, alerts = _lib_consumer_read.rule_counts(rule_file.groups)
        total_records += records
        total_alerts += alerts

        rows.append({
            "pack": pack_name,
            "file": yaml_file.name,
            "records": records,
            "alerts": alerts,
        })

    return rows, total_records, total_alerts


# The page, prose included. Only the names in single braces are derived;
# literal braces are doubled.
README_TEMPLATE = """---
title: "Rule Packs — 預先寫好的 Prometheus 規則"
tags: [overview, introduction]
audience: [all]
lang: zh
---
# Rule Packs — 預先寫好的 Prometheus 規則

> 一個 Rule Pack 是一種服務（MariaDB、Kafka、Kubernetes…）的整套告警規則。租戶只填閾值，不用寫 PromQL。

| 你想要 | 看這裡 |
|---|---|
| 查每條告警的意思與處理方式 | [告警參考](ALERT-REFERENCE.md) |
| 設定閾值 | [租戶入門](../docs/getting-started/for-tenants.md) |
| 填表自訂告警 | [recipe 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md) |
| 知道這些規則怎麼運作 | [Rule Pack 設計](../docs/design/rule-packs.md) |

## 有哪些 Rule Pack

{table}

- **Oracle、DB2**：query-exporter 要跑的查詢在 `exporters/oracle.yaml`、`exporters/db2.yaml`。
- **ClickHouse**：用內建的 `/metrics`，不是 clickhouse_exporter（指標名不同）。
- **RabbitMQ**：用內建 plugin，需開 `prometheus.return_per_object_metrics = true`；不支援已停止維護的 kbudde/rabbitmq_exporter。

### 一個叢集要接幾個 exporter

接少了，沒接到的節點沒有資料，多半也不報錯。「實測」欄是「有」的，量過少接時會漏掉什麼；「—」的是依 exporter 的設計寫的，沒有量過。少接時會告警的那幾種，同租戶有資料庫連不上時可能暫時不響，恢復後才響。

{exporter_counts}

參考部署會載入全部的 pack。沒有對應 exporter 的 pack 算不出資料，所以不會觸發；之後裝上 exporter、設好閾值就生效，不必改 Prometheus 設定。

## 部署

本目錄的 `rule-pack-<pack>.yaml` 是唯一的來源，部署用的檔案都由它產生，不要手改。

| 部署方式 | 交付物 | 怎麼產生 |
|---|---|---|
| Helm chart [`rule-packs`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/rule-packs/README.md)（接上你自己的 Prometheus） | 同下面兩種物件，由 `mode` 選；chart 帶的是 ConfigMap 檔的副本 | `make rulepack-configmaps` |
| ConfigMap（`k8s/03-monitoring/` 的參考部署） | 每個 pack 一個 ConfigMap `prometheus-rules-<pack>`，檔案是 `k8s/03-monitoring/configmap-rules-<pack>.yaml` | `make rulepack-configmaps` |
| Prometheus Operator | 每個 pack 一份 PrometheusRule `da-rule-pack-<pack>` | `da-tools operator-generate` |

為什麼分兩條路徑、每個 pack 各自一份，見 [ADR-403](../docs/adr/403-operator-native-integration-path.md)。

用 ConfigMap 時要知道：

- **檔案怎麼分**：不含告警的 group 進 `<pack>-recording.yml`，含告警的進 `<pack>-alert.yml`，都掛在 `/etc/prometheus/rules/`。
- **更新不必重啟**：參考部署的 config-reloader 看到檔案變了就重新載入；你的 Prometheus 沒有 reloader 時，照[整合指南](../docs/integration/byo-prometheus-integration.md)步驟 3 的最後一步手動重新載入。主設定 `prometheus.yml` 以 `subPath` 掛載，改它才要重啟 Pod。
- **語法錯誤會影響全部**：任何一個規則檔有錯時，Prometheus 起不來；已在執行的則拒絕整批更新，所有 pack 停在上一次成功載入的版本。
- **新增 pack**：在 `deployment-prometheus.yaml` 的 `rules` volume 加一個來源；漏掛由 `check_configmap_mount_completeness.py` 擋下。
- **租戶自訂告警**：不在本 repo 出貨，由 `make configmap-assemble` 從你的 conf.d 編成 ConfigMap `prometheus-rules-custom-alerts`。

## 停用一個 pack

用 chart 安裝的，把它列進 `disabledPacks`，見 [chart 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/rule-packs/README.md)；直接刪物件，下次升級又會裝回來。用參考部署的，刪掉它的 ConfigMap 即可，Prometheus 照常執行。

兩種都會影響**所有租戶**；只想關某個租戶的告警，改那個租戶的閾值設定。參考部署的指令：

```bash
kubectl delete cm prometheus-rules-mongodb -n monitoring               # 停用
kubectl apply -f k8s/03-monitoring/configmap-rules-mongodb.yaml        # 恢復
```

⛔ {required} 不能停用：少了它們，靜默模式與 exporter 失聯這類告警會無聲消失，所以缺了其中任何一個，Prometheus 的 Pod 就起不來。

## 自己寫一個 Rule Pack

先看 [recipe](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md) 能不能滿足；不行再照這個結構寫。三段依序是：把原始指標整理成每租戶一個值、取出閾值、比較兩者。不讀租戶閾值的 pack 沒有第二段。

```yaml
groups:
  - name: <db>-normalization
    rules:
      - record: tenant:<metric>:<function>   # sum/max/rate5m
        expr: ...

  - name: <db>-threshold-normalization
    rules:
      - record: tenant:alert_threshold:<metric>
        expr: max by(tenant) (user_threshold{{component="<component>", metric="<metric>", severity="warning"}})

  - name: <db>-alerts
    rules:
      - alert: <AlertName>
        expr: |
          (
            tenant:<metric>:<function> > on(tenant) group_left tenant:alert_threshold:<metric>
          )
          unless on(tenant)
          (user_state_filter{{filter="maintenance"}} == 1)
        labels:
          severity: warning
          maintenance: mute   # 必填：mute｜page；上面的維護條件由 generate_rulepack_derived.py 依它寫入
        annotations:
{annotations}
```

- **`annotations` 照抄**：它在告警觸發時查出租戶的 runbook、負責人與等級。租戶沒填 `_metadata` 時是空字串，告警照常觸發。不要改成 `{{{{ $labels.runbook_url }}}}` 之類的寫法，告警上沒有這些 label；路由請依 `tenant`，不要依這三項。
- **不要把 `tenant_metadata_info` join 進 `expr`**：那會讓它們變成告警身分的一部分，改一次 metadata 就會讓 `for:` 重新計時（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)）。
- **`absent()` 只用在一定存在的目標**：指標不存在時它就會觸發。要監看租戶的 exporter，用 `liveness` pack 的 `TenantExporterAbsent`，它只看在 `_expected_exporters` 宣告過的租戶。
"""


# How many exporters a multi-node deployment needs, per pack: (how many, what
# to know, whether leaving nodes out was measured). One row per pack whose
# exporter a tenant runs (the registry's `presence:`); a pack without a row, or
# a row without a pack, fails the generator.
EXPORTER_COUNTS: Dict[str, Tuple[str, str, bool]] = {
    "mariadb": ("每台一個", "主庫與每個副本、Galera 的每個節點都要，並指向節點本身，不要指向共用的 Service 或 VIP。"
                "Galera 少接 2 台以上會告警；只少一台時不會，因為分不出是不是 garbd 仲裁節點；exporter 指向 Service 或 VIP 時也不一定會響。同租戶另有用它的資料複製出來的 Galera（兩者叢集 ID 相同）時，少接可能不響。主從少接時沒有量過，也不告警", True),
    "postgresql": ("每台一個", "主庫與每個 standby 都要", False),
    "redis": ("每台一個", "主從與 Cluster 的每個節點都要。接 Cluster 的其中一台只看得到它自己的記憶體與連線數，"
              "加 `--is-cluster` 也一樣。Sentinel 另外各接一個。Cluster 少接時會告警，但同租戶有多個 Cluster、漏接的比例加起來剛好是（或接近）整數時不會，例如三個 3 節點的各漏一台；"
              "節點和它的 exporter 一起停機時也會告警，先確認再處理；"
              "換掉節點後要執行 `CLUSTER FORGET`，否則會一直告警，跨多個 K8s 叢集的 Cluster 也會。主從少接不告警", True),
    "mongodb": ("每台一個", "replica set 的每個成員都要，連線字串只寫一台並加 `directConnection=true`；"
                "列出多台時 `mongodb_up` 是 0。arbiter 不用接。少接時會告警，但所有 exporter 的帳號都缺 `clusterMonitor` 時看不出來。"
                "sharded cluster 的每個 shard 與 config server 都照 replica set 接；mongos 也各接一個，"
                "沒接時 mongos 停機沒有告警。同時停兩個以上的 mongos 會被當成整個 shard 停機", True),
    "elasticsearch": ("整個叢集一個", "要加 `--es.all`，少了它只看得到回應的那一台。`--es.uri` 指向叢集的 Service，"
                      "不要指單一節點，否則那台停掉時整個叢集都沒資料", True),
    "oracle": ("每個 instance、每個 PDB 各一個", "RAC 要在 DSN 加 `&instance_name=` 固定到 instance，只寫 `service_name` 時 "
               "listener 會任選一台；用兩個單機資料庫模擬量過，真的 RAC 沒有。要看全機上限再加一個連 CDB root 的，"
               "但它看不到 PDB 的 tablespace，不能取代 PDB 的。做法見 `exporters/oracle.yaml` 開頭", True),
    "db2": ("每個 member 一個", "DPF（分區資料庫）用環境變數 `DB2NODE` 指定 member，只改連線字串無效；"
            "pureScale 沒有量過。做法見 `exporters/db2.yaml` 開頭", True),
    "clickhouse": ("不用裝，每台都要抓", "每台的 `/metrics` 只有它自己的資料", False),
    "kafka": ("整個叢集一個", "每個 broker 各寫一個 `--kafka.server`；只寫一台也看得到整個叢集，"
              "但那台停掉時 exporter 重啟會起不來", True),
    "rabbitmq": ("不用裝，每台都要抓", "queue 的資料只在它的 leader 所在的那台，漏抓一台就看不到那台上的 queue。漏抓時會告警", True),
    "jvm": ("不用裝，每個程序都要抓", "每個 JVM 程序的 `/metrics` 只有它自己的資料", False),
    "nginx": ("每台一個", "`stub_status` 只有那一台的資料", False),
    "blackbox": ("一個就夠", "一個 exporter 可以探測多個網址，每個網址是一個抓取目標", False),
}


def render_exporter_counts() -> str:
    """The table of `EXPORTER_COUNTS`, in catalog order."""
    catalog = _lib_pack_catalog.load_pack_catalog()["packs"]
    kinds = {name for name, meta in registry_lib.committed_registry_doc()["packs"].items()
             if meta.get("presence")}
    if set(EXPORTER_COUNTS) != kinds:
        raise ValueError(
            "EXPORTER_COUNTS must have one row per registry pack with presence: — missing "
            f"{sorted(kinds - set(EXPORTER_COUNTS))}, not such a pack {sorted(set(EXPORTER_COUNTS) - kinds)}")
    lines = ["| Rule Pack | 要幾個 | 注意 | 實測 |", "|---|---|---|---|"]
    for name, entry in catalog.items():
        if name in EXPORTER_COUNTS:
            count, note, measured = EXPORTER_COUNTS[name]
            lines.append(f"| {entry['label']} | {count} | {note} | {'有' if measured else '—'} |")
    return "\n".join(lines)


def render_pack_table(rows: List[Dict], total_records: int, total_alerts: int) -> str:
    """One row per pack: catalog label and exporter links, counted rules.

    A pack the catalog does not name (a detached --rule-packs-dir) is listed
    under its own name.
    """
    catalog = _lib_pack_catalog.load_pack_catalog()["packs"]
    order = {name: i for i, name in enumerate(catalog)}
    lines = ["| Rule Pack | 資料來源 | 規則檔 | Recording | Alert |",
             "|---|---|---|---|---|"]
    for row in sorted(rows, key=lambda r: (order.get(r["pack"], len(order)), r["pack"])):
        entry = catalog.get(row["pack"], {})
        docs = entry.get("exporter_docs") or {}
        source = "、".join(f"[{n}]({u})" for n, u in docs.items()) or entry.get("exporter_short", "")
        lines.append(f"| {entry.get('label', row['pack'])} | {source} | `{row['file']}` "
                     f"| {row['records']} | {row['alerts']} |")
    lines.append(f"| **合計** | | | **{total_records}** | **{total_alerts}** |")
    return "\n".join(lines)


def generate_readme_content(rows: List[Dict], total_records: int, total_alerts: int) -> str:
    """The full README.md: `README_TEMPLATE` with its derived parts filled in."""
    required = [name for name, entry in _lib_pack_catalog.load_pack_catalog()["packs"].items()
                if entry["required"]]
    return README_TEMPLATE.format(
        table=render_pack_table(rows, total_records, total_alerts),
        exporter_counts=render_exporter_counts(),
        required="、".join(f"`{n}`" for n in required),
        annotations="\n".join(f'          {label}: "{tpl}"'
                              for label, tpl in METADATA_ANNOTATIONS.items()),
    )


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
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    except _lib_consumer_read.ConsumerReadError as e:
        print(f"Error: rule files: {_lib_consumer_read.error_text(e)}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    try:
        generated_content = generate_readme_content(rows, total_records, total_alerts)
    except ValueError as e:   # EXPORTER_COUNTS and the registry disagree
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_VIOLATION)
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
