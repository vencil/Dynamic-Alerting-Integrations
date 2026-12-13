# da-tools (v2.9.0)

<!-- 標題版號 = 最後 released tag；下一版 in-flight feature 在內文以 inline 版號標記。
     Release wrap 切各線 tag 時，本標題 + VERSION 檔 + 下方版號表跟著批次同步 bump。 -->

> 💡 **想快速把這個元件跑起來？** → **[app/QUICKSTART.md](app/QUICKSTART.md)**（`docker run` 對 fixture 跑 da-guard、≤2 分鐘看到 CI 紅字攔截）。本篇 README 是完整子命令 / 客戶旅程 **參考（Reference）**。

> **核心 component** — 一顆 Alpine Python image，把 Dynamic Alerting 平台所需的驗證 / 遷移 / 治理 CLI 工具裝在一起，**無需 clone repo、無需安裝 Python 依賴**，docker pull 即用。Platform Engineer / SRE、Domain Expert、Tenant 三種角色共用入口（各角色上手指南見 §2）。
>
> **Companion 文件：** [interactive-tools.md](../../docs/interactive-tools.md) · [cli-reference.md](../../docs/cli-reference.md) · [cheat-sheet.md](../../docs/cheat-sheet.md) · [BYOP integration guide](../../docs/integration/byo-prometheus-integration.md) · [Shadow Monitoring SOP](../../docs/shadow-monitoring-sop.md) · [architecture-and-design](../../docs/architecture-and-design.md)

---

## 1. What & Why

- **Input** — Prometheus HTTP API（可攜式工具）、`conf.d/` YAML（檔案系統工具）、CSV/JSON spec（規則 / mapping 等）；透過 `docker run -v` 掛載
- **Output** — stdout 表格 / Markdown 報告 / JSON（`--json` 結構化）；部分工具寫檔（合併後的 alertmanager.yml、ConfigMap、scaffold 結果）
- **Why container-bundled** — 1) 客戶現場常無 Python ≥3.12，**避開 dependency hell**；2) 整合本 repo 編的 Go binary（清單見 §6.2），air-gapped 環境一顆 image 就夠；3) `tools/v*` tag 與平台版號脫鉤，工具迭代不影響 helm chart
- **Why one CLI, not a pile of binaries** — 客戶旅程是連續的（discover → onboard → validate → cutover → operate → tune → migrate），分散成幾十個獨立 binary 反而難記；統一 `da-tools <cmd>` 入口配 `--help` 自我描述
- **不做的事** — 不執行 PromQL 查詢以外的 alerting reconcile（交給 `threshold-exporter`）；不 hot-reload（短命 CLI，每次 fresh state）；不持久化（除非 `-o` 明確指定輸出檔）；不 silent fail（CI 模式預設 exit 1 on any issue）

---

## 2. 角色導引（從哪開始）

本 README 是**角色中立的元件 reference**（完整子命令清單 + 客戶旅程）。第一次接觸，先依角色挑任務導向的上手指南：

| 你是誰？ | 上手指南 |
|---------|---------|
| **Platform Engineer / SRE** — 部署、Rule Pack、路由、CI 護欄、遷移 | [Platform Engineer 入門](../../docs/getting-started/for-platform-engineers.md) |
| **Domain Expert** — 定義閾值、設計告警規則、Rule Pack 治理 | [Domain Expert 入門](../../docs/getting-started/for-domain-experts.md) |
| **Tenant** — 調自己租戶閾值、看告警、自助驗證 | [Tenant 入門](../../docs/getting-started/for-tenants.md) |

> 想直接查「我這個角色該用哪些命令」？看下方 §4.0 Journey Map 的 **典型負責角色** 欄。

---

## 3. Quick Start

### 3.0 選擇安裝路徑（Docker / static binary / 本機 checkout）

三種交付形態，**重點：不是每條路徑都含全部工具**。完整步驟（hash 驗證 / cosign 驗章 / air-gapped tar import）見 [Migration Toolkit 安裝指南](../../docs/migration-toolkit-installation.md)。

| 路徑 | 內容 | 適用 |
|---|---|---|
| **Docker image**（`ghcr.io/vencil/da-tools:v*`） | **全部 Python 子命令 + bundled Go binary**（§6.2） | self-hosted production、air-gapped（一顆 image 就夠）— **首選** |
| **Static binary 下載**（`tools/v*` release assets） | **僅** Go CLI：[`app/go-binaries.txt`](app/go-binaries.txt) 裡 `released` 欄為 `yes` 的那幾顆（da-guard / da-parser）；**不含** Python 子命令 | 只需 guard / parser，且不想跑 container 的 CI |
| **本機 repo checkout**（`python3 components/da-tools/app/entrypoint.py <cmd>`） | 全部 Python 子命令（依當前 source） | 開發 / 貢獻者 dev path |

> 一句話決策：要完整工具集 → **Docker image**；只要 Go gate 工具（`guard` / `parser`）→ **static binary**；改 code 跑測試 → **本機 checkout**。Python 子命令**沒有** standalone binary，只能走 Docker 或本機 checkout。

```bash
# 抓 image（quick-start 用 :latest 即可；production 請釘特定版號 :v<VERSION>）
docker pull ghcr.io/vencil/da-tools:latest

# Help / Version
docker run --rm ghcr.io/vencil/da-tools --help
docker run --rm ghcr.io/vencil/da-tools --version

# 中文 CLI（預設依 $LANG / $LC_ALL，可顯式指定）
docker run --rm -e DA_LANG=zh ghcr.io/vencil/da-tools --help
```

最常見的兩種使用形態：

```bash
# 形態 A：純 Prometheus API（無檔案 IO，只需網路）
docker run --rm --network=host \
  -e PROMETHEUS_URL=http://prometheus.monitoring.svc:9090 \
  ghcr.io/vencil/da-tools \
  diagnose db-a

# 形態 B：檔案系統工具（mount conf.d/，可選 --network=host 走 Prometheus）
docker run --rm \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  ghcr.io/vencil/da-tools \
  validate-config --config-dir /data/conf.d
```

---

## 4. Command Reference

<!-- ⛔ 刻意不寫子命令**數量**。緊接其下的表就是清單，而該表已由 `check_cli_coverage.py --ci` 對 `entrypoint.py` 的 `COMMAND_MAP` 逐命令對帳（pre-commit hook）；散文裡再寫一個數字只是同一份資訊的副本，而副本沒有閘門看著——它上一次就停在 50 而真值是 51。要加數字前先為它接上寫入端與檢查端。 -->
下表按 **客戶旅程** 分類，涵蓋 `da-tools` 的每個子命令；每個命令一行用途，完整 flag 用 `da-tools <cmd> --help`。

> **讀表須知**：`✨vX.Y.Z` = 該版新增；範例中的 `db-a` 等是**佔位 tenant id**（換成你的）；`validate`（Shadow Monitoring 雙軌比對，§4.4）與 `validate-config`（離線一站式配置驗證，§4.3）是**兩個不同命令**。

### 4.0 Journey Map（一目了然）

| 階段 | 典型負責角色 | 你想做什麼 | 用哪些命令 |
|------|------------|------------|------------|
| **Discover** | Platform | 認識客戶現有環境，盤點待遷移範圍 | `onboard`、`blind-spot`、`parser` |
| **Onboard** | Platform | 建立新 tenant、bootstrap CI/CD | `init`、`scaffold`、`migrate`、`grafana-import` |
| **Validate** | Platform（custom rules 含 Domain） | Commit / PR 前驗 schema、routing、cardinality、policy | `validate-config`、`guard`、`evaluate-policy`、`opa-evaluate`、`lint`、`analyze-gaps`、`config-diff`、`drift-detect` |
| **Cutover** | Platform | Shadow Monitoring → 正式切換 | `validate`、`shadow-verify`、`backtest`、`cutover` |
| **Operate** | Platform（自己租戶含 Tenant） | 日常健康檢查、噪音治理、容量預測 | `diagnose`、`batch-diagnose`、`check-alert`、`alert-quality`、`alert-correlate`、`cardinality-forecast` |
| **Tune** | Domain（含 Tenant） | 觀測 baseline、推薦閾值、改 conf.d | `baseline`、`threshold-recommend`、`patch-config`、`explain-route`、`explain-keys` |
| **GitOps** | Platform | 產生合併後的 Alertmanager 設定、快照比對 | `generate-routes`、`generator-service`、`config-history`、`gitops-check`、`tenant-verify`、`state-reconcile` |
| **Migrate** | Platform | ConfigMap → Operator CRD、edge/central 拆分 | `migrate-to-operator`、`operator-generate`、`operator-check`、`runtime-audit`、`rule-pack-split`、`rule-pack-diff`、`silencer-drift-check` |
| **Decommission** | Platform | 下架 tenant、棄用 metric | `offboard`、`deprecate` |
| **Bridge** | Platform | 整合外掛 AM / Federation / 通知 | `byo-check`、`test-notification`、`federation-check`、`fed-key` |

### 4.1 Discover

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `onboard` | 分析既有 Alertmanager / Prometheus 配置產出遷移計畫 | `<config_file>` 或 `--alertmanager-config <file>` |
| `blind-spot` | 掃 cluster targets vs `conf.d/` 找出未涵蓋的實例 | `--config-dir <dir>` |
| `parser` ✨v2.8.0 | 解析 PrometheusRule YAML → ParseResult JSON（子命令：`import` / `allowlist`） | `import <file>` |

### 4.2 Onboard

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `init` | 在客戶 repo bootstrap Dynamic Alerting 整合骨架（CI/CD + conf.d + Kustomize） | `--ci both --tenants db-a --rule-packs mariadb` |
| `scaffold` | 產 tenant 配置（互動 / 非互動，支援 1:1 / N:1 拓撲） | `--tenant <name> --db <types>` |
| `migrate` | 一個租戶的傳統 Prometheus 規則原樣遷移成 migrated 規則（以語法樹注入租戶隔離，加 owner／expiry） | `<input_file> --tenant <ID> --owner <OWNER> --expiry <YYYY-MM-DD>` |
| `grafana-import` | Grafana Dashboard JSON 匯入轉 conf.d 結構 | `<dashboard.json>` |

### 4.3 Validate（pre-flight gate）

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `validate-config` | 一站式配置驗證（YAML + schema + routes + policy） | `--config-dir <dir>` |
| `guard` ✨v2.8.0 | 子命令 `defaults-impact`：schema + cardinality 檢查，路由與 domain policy 交給 `generate-routes --validate --strict`（樹上有這類內容時 exit 4）；`served-values`／`effective`：以 JSON 印出 exporter 實際發出的值／每個租戶的有效設定；`confd-split`：把 conf.d 寫成不可變的 ConfigMap 分片（ADR-042） | `defaults-impact --config-dir <dir>` |
| `evaluate-policy` | Policy-as-Code 宣告式 DSL | `--config-dir <dir>` |
| `opa-evaluate` | OPA Rego 政策評估橋接 | `--config-dir <dir> --policy-path <file>`（或 `--opa-url <url>`） |
| `lint` | Custom Rule 治理合規檢查 | `<path...>` |
| `analyze-gaps` | Custom Rule vs Rule Pack 缺口分析 | `--tenant-config <path>` |
| `config-diff` | 兩目錄配置差異比對（GitOps PR review） | `--old-dir <dir> --new-dir <dir>` |
| `drift-detect` | 跨叢集 SHA-256 配置漂移偵測 | `--dirs <a,b>` |

### 4.4 Cutover

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `validate` | Shadow Monitoring 雙軌告警集合比對（含 auto-convergence） | `--mapping <file>`（`migrate` 寫的 `.migration/mapping/<tenant>.yaml`） |
| `shadow-verify` | Shadow Monitoring 雙軌驗證（精簡版，CI 用） | `--mapping <file>` |
| `backtest` | PR threshold 變更歷史回測 | `--config-dir <dir> --baseline <dir>` 或 `--tenant <id> --metric <key> --new-value <v>` |
| `cutover` | 一鍵切換（停 shadow → 移 recording rules → 移 shadow route → 健康檢驗） | `--readiness-json <file> --tenant <name>` |

### 4.5 Operate（Day-2）

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `diagnose` | 單 tenant 健康檢查（config + metric + alert） | `<tenant>` |
| `batch-diagnose` | 多 tenant 並行健康檢查（auto-discover） | （自動探索） |
| `check-alert` | 查 alert 觸發狀態 | `<alert_name> <tenant>` |
| `alert-quality` | 警報品質評估（噪音 / 陳腐 / 延遲） | `--prometheus <url>`（不帶 `--tenant` 即全部租戶） |
| `alert-correlate` | 告警關聯分析（時間窗聚類 + 根因推斷） | `--prometheus <url>` 或 `--input <file>` |
| `cardinality-forecast` | 基數線性回歸預測 + 觸頂天數 | `--prometheus <url>`（不帶 `--tenant` 即全部租戶） |

### 4.6 Tune

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `baseline` | 觀測指標 + 閾值建議 | `--tenant <name>` |
| `threshold-recommend` | 閾值推薦引擎（歷史 P50/P95/P99） | `--config-dir <dir>`（可加 `--tenant <name>`） |
| `threshold-govern` | 閾值治理報告（#656）：推薦→過濾→列出該調的腐敗閾值（唯讀，不寫入任何東西） | `--config-dir <dir>`（可加 `--min-delta-pct <n>`、`--json`） |
| `patch-config` | 本機 conf.d 的單一閾值編輯（`--diff` 模式預覽；不連叢集） | `--config-dir <conf.d> <tenant> <metric> <value>` 或 `--diff` |
| `explain-route` | 路由 merge pipeline 除錯器（四層展開 + profile） | `--tenant <name>` |
| `explain-keys` | 逐鍵列出來源、讀取端、判決與 `disable` 的作用；`--assert` 對照預期結果（ADR-038）；需要 da-guard | `--config-dir <dir>` |

### 4.7 GitOps

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `generate-routes` | tenant YAML → AM route + receiver + inhibit，合併進你的 Alertmanager 設定（只換掉產生器擁有的部分），輸出 alertmanager.yml 或 ConfigMap、或直接 apply | `--config-dir <dir>` + 一個模式旗標（`--validate`／`--output-alertmanager`／`--output-configmap`／`--apply`） |
| `generator-service` | 產生器容器的服務：經 Unix socket 判定寫入後的 conf.d 能否通過 `generate-routes --validate --strict`（ADR-036 §3） | `--socket <path> --repo <dir> --config-subdir <path> --work-dir <dir>` |
| `config-history` | 配置快照與歷史追蹤（子命令：`snapshot` / `log` / `diff` / `show`） | `--config-dir <dir> snapshot` |
| `gitops-check` | conf.d 本機結構檢查 | `local --dir <dir>` |
| `tenant-verify` ✨v2.8.0 | 印 tenant effective config + merged_hash；`--expect-merged-hash` 比對快照（rollback 驗證） | `<tenant> --conf-d <dir>` |
| `compile-custom-alerts` | 把 conf.d 的 `_custom_alerts` 編譯成規則包（ADR-024 能力 B）；`--check` 比對既有規則包（[#4225](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4225)） | `--config-dir <dir> --out <file>` |
| `state-reconcile` ✨v2.8.0 | 遷移狀態目錄聲明式一致化（`.da/state/*.json` schema 驗證 + `.da/manifest.json` 重建），取代手動 jq 校正流程 | `--state-dir <dir>`（預設 `.da/state`） |

### 4.8 Migrate（Operator-Native / Federation）

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `migrate-to-operator` | ConfigMap 格式 → Operator 原生 PrometheusRule CRD（含遷移清單與預檢；Alertmanager 路由改用 `generate-routes` → configSecret） | `--source-dir <d>` |
| `migrate-credentials` | 找出 conf.d 裡明文寫的 receiver 憑證：租戶的改寫成 Secret 參照（diff；`--write` 套用）、`--manifests-out` 產出每個租戶的 Secret（0600）、列出待輪替清單（#1560，只報告不擋） | `--config-dir <dir>` |
| `operator-generate` | 產出 PrometheusRule / ServiceMonitor CRD YAML（Alertmanager 路由改用 `generate-routes` → configSecret，#3572） | `--rule-packs-dir <dir>` |
| `operator-check` | 驗證 Operator CRD 部署狀態（檢查項目 + 診斷） | `--namespace <ns>` |
| `runtime-audit` | Git rule-packs ↔ Prometheus runtime 唯讀對帳（MISSING / UNHEALTHY / ORPHAN；偵測-only，不自癒） | `--prometheus <url>` 或 `--runtime-json <file>` |
| `rule-pack-split` | Rule Pack 分層拆分（edge Part 1 + central Parts 2+3） | `--rule-packs-dir <dir> --output-dir <dir>` |
| `rule-pack-diff` ✨v2.8.0 | Rule Pack 兩版本機械比對（added / removed / breaking label schema），供 upgrade audit | `--from <v1.yaml> --to <v2.yaml>` |
| `silencer-drift-check` ✨v2.8.0 | AM silence 對 v2 rule pack 漂移偵測（offline，吃 amtool silence query -o json dump），cutover 必跑 | `--silences-file <json> --rule-source <path>` |

### 4.9 Decommission

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `offboard` | 下架 tenant 配置（含預檢） | `<tenant>` |
| `deprecate` | 下架指標：從 `defaults:`／`optional_overrides:`／租戶檔刪除其 key | `<metric_keys...>` |
| `migrate-builtin-defaults` | 刪除平台內建閾值的複製品，把用 `null`／列名關掉的內建鍵改寫成 `"disable"`（[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)） | `--config-dir` |

### 4.10 Bridge（外掛整合）

| 命令 | 用途 | 最小參數 |
|------|------|----------|
| `byo-check` | BYO Alertmanager 整合前檢（endpoint + 配置驗證） | `--alertmanager <url>` |
| `test-notification` | 多通道通知連通性測試（驗 receiver 可達性） | `--config-dir <dir>` |
| `federation-check` | Prometheus Federation 健康檢查 | `--prometheus <url>` |
| `fed-key` | 產生 / 輪替 federation JWT 簽章金鑰（federation 簽章金鑰：私鑰 Secret + 公鑰 JWKS） | （無，bootstrap）/ `--rotate` |

---

## 5. Cookbook

挑高頻場景示範完整 docker run 指令；其餘場景見 [cli-reference.md](../../docs/cli-reference.md)。

### 5.1 BYOP 整合驗收（Discover → Validate → Operate）

完成 [BYOP 整合指南](../../docs/integration/byo-prometheus-integration.md) 三步驟後：

```bash
export PROM=http://prometheus.monitoring.svc.cluster.local:9090
DA="docker run --rm --network=host -e PROMETHEUS_URL=$PROM ghcr.io/vencil/da-tools"

# 1. Tenant 健康檢查
$DA diagnose db-a

# 2. 觀測指標 + 閾值建議
$DA baseline --tenant db-a --duration 300

# 3. Shadow Monitoring 雙軌比對（auto-convergence）
#    --mapping 讀 migrate 寫的 .migration/mapping/<tenant>.yaml，比對 legacy 與 migrated 規則響的告警集合
docker run --rm --network=host \
  -v $(pwd)/migration_output/.migration/mapping/db-a.yaml:/data/db-a.yaml:ro \
  -e PROMETHEUS_URL=$PROM \
  ghcr.io/vencil/da-tools \
  validate --mapping /data/db-a.yaml --watch --rounds 5
```

### 5.2 規則遷移（離線、無 Prometheus）

```bash
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/my-rules.yml:/data/my-rules.yml \
  -v $(pwd)/output:/data/output \
  ghcr.io/vencil/da-tools \
  migrate /data/my-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 -o /data/output --dry-run

# --dry-run 只印報告（已遷移、平台規則讀同一指標的對照、需人工確認的多叢集分組），不寫檔；
# 有規則被拒（例如讀 kube_node_*、up 這類選不出一個租戶的序列）時逐條列出、結束碼 2。
# 拿掉 --dry-run 才會在 -o 目錄寫出：
#   .migration/migrated/db-a/rules.yml  ← 交給抓取原始指標的那台 Prometheus（或 federation 的 edge）載入
#   .migration/mapping/db-a.yaml        ← 每條規則的 selector 注入前後對照
#   migration-report-db-a.txt
```

### 5.3 GitOps 完整 ConfigMap 產出

`generate-routes --output-configmap` 產出完整的 Alertmanager ConfigMap YAML（以 `kubectl apply --server-side` 套用，或在 Argo CD 開 `ServerSideApply=true`），適合 Git PR flow：

```bash
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  -v $(pwd)/output:/data/output \
  ghcr.io/vencil/da-tools \
  generate-routes --config-dir /data/conf.d --output-configmap \
    -o /data/output/alertmanager-configmap.yaml
```

| 場景 | 模式 | 原因 |
|------|------|------|
| P0 緊急修復 | `--apply --yes` | 立即生效，跳過 PR flow |
| GitOps 正常流程 | `--output-configmap` | 產檔進 Git，走 review + CI |
| CI 驗證 | `--validate` | 只驗不寫，exit code 0/1 |

### 5.4 Pre-merge Defaults Guard（v2.8.0）

阻止「改一行 `_defaults.yaml` 影響 500 租戶」這類 dangling defaults 事故：

```bash
docker run --rm \
  -v $(pwd)/conf.d:/data/conf.d:ro \
  ghcr.io/vencil/da-tools \
  guard defaults-impact \
    --config-dir /data/conf.d \
    --required-fields cpu,memory \
    --warn-as-error
# exit 0 = clean, 1 = guard found errors, 2 = caller error,
#      3 = files the exporter cannot decode or read, 4 = routing / domain policy not judged here
#      (run `da-tools generate-routes --config-dir conf.d/ --validate --strict` too)
```

### 5.5 導入客戶既有規則

逐租戶用 [`migrate`](../../docs/cli-reference.md#migrate) 把既有規則原樣遷移成 migrated 規則（每個 selector 注入租戶隔離，[#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)），規則檔放進客戶 repo、走客戶自己的 PR 流程，由抓取原始指標的那台 Prometheus 載入。告警在 Alertmanager 先走 shadow receiver，租戶設 `_routing_migrated: active` 才切換；影子比對之後再由人提升成平台規則或 `_custom_alerts` recipe。

### 5.6 Rollback 驗證（v2.8.0）

[Emergency Rollback Procedures](../../docs/scenarios/incremental-migration-playbook.md#emergency-rollback-procedures) 的 checklist 第 6 項：

```bash
# Pre-base：拍快照
docker run --rm -v $(pwd)/conf.d:/data/conf.d:ro ghcr.io/vencil/da-tools \
  tenant-verify --all --json --conf-d /data/conf.d > pre-base-snapshot.json

# Rollback 後：比對 merged_hash（快照格式是 {"tenants": [{"tenant_id": ..., "merged_hash": ...}, ...]}）
TENANT=db-a
docker run --rm -v $(pwd)/conf.d:/data/conf.d:ro ghcr.io/vencil/da-tools \
  tenant-verify "$TENANT" --conf-d /data/conf.d \
  --expect-merged-hash "$(jq -r --arg t "$TENANT" '.tenants[] | select(.tenant_id == $t) | .merged_hash' pre-base-snapshot.json)"
# exit 0 = 與快照一致，rollback 成功；exit 1 = 不一致（或找不到該 tenant、重複宣告），需追查；exit 2 = 參數／讀檔／環境錯誤，沒有驗證，修正後重跑
```

同一 tenant 被兩個以上的檔宣告時（[#2093](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2093)），兩道指令都 exit 1 且不給該 tenant 的 `merged_hash`：單一 tenant 模式列出所有宣告檔；`--all` 把它列成 `error: "duplicate"` 條目、其餘 tenant 照常輸出——`--all` 不再恆為 exit 0，在 `set -e` 腳本裡拍快照會在這裡停下。從多餘的檔移除這個 tenant 的宣告、讓它只留在一個檔後重跑（同一檔可能還宣告了其他 tenant，只有該檔沒有其他要保留的內容時才整個刪掉）。

---

## 6. Operator Reference

### 6.1 環境變數

| 變數 | 用途 | 預設 |
|------|------|------|
| `PROMETHEUS_URL` | Prometheus 端點（`--prometheus` fallback） | `http://localhost:9090` |
| `DA_LANG` | CLI 語言（`zh` / `en`，優先於 `LC_ALL` / `LANG`） | 從 `LANG` / `LC_ALL` 偵測，預設 `en` |
| `DA_GUARD_BINARY` | `da-guard` 路徑 override（image 內預設 `/usr/local/bin/da-guard`） | — |
| `DA_PARSER_BINARY` | `da-parser` 路徑 override | — |
| `DA_CRDECODE_BINARY` | `da-crdecode` 路徑 override（讀 Kubernetes manifest 的工具用） | — |
| `DA_READ_BINARY` | `da-read` 路徑 override（以消費端自己的 loader 讀設定的工具用） | — |

> **容器內 `localhost` 是容器自己**：
> - K8s 內部 → `http://prometheus.monitoring.svc.cluster.local:9090`
> - Docker Desktop → `http://host.docker.internal:9090`
> - Linux Docker → `--network=host` 搭配 `http://localhost:9090`

### 6.2 Bundle Artifacts

`da-tools` image 在 build 階段把本 repo 編的 Go binary 一起打包進來，air-gapped 環境一顆 image 就齊。清單只有一份：[`app/go-binaries.txt`](app/go-binaries.txt)（`build.sh`、Makefile、映像建置與 release workflow 都經 [`scripts/ops/da_tools_go_binaries.sh`](../../scripts/ops/da_tools_go_binaries.sh) 讀它；Dockerfile 的 `COPY` 由 `tests/ops/test_da_tools_go_binaries.py` 對齊）：

| Binary | Wrap by | 來源 | 子命令 |
|--------|---------|------|--------|
| `/usr/local/bin/da-guard` | `da-tools guard` | [`components/threshold-exporter/app/cmd/da-guard/`](../../components/threshold-exporter/app/cmd/da-guard/) | `defaults-impact` / `served-values` / `effective` / `confd-split` |
| `/usr/local/bin/da-parser` | `da-tools parser` | [`components/threshold-exporter/app/cmd/da-parser/`](../../components/threshold-exporter/app/cmd/da-parser/) | `import` / `allowlist` |
| `/usr/local/bin/da-crdecode` | 內部（Python 工具經 `$PATH` 或 `$DA_CRDECODE_BINARY` 呼叫） | [`components/threshold-exporter/app/cmd/da-crdecode/`](../../components/threshold-exporter/app/cmd/da-crdecode/) | — |
| `/usr/local/bin/da-read` | 內部（Python 工具經 `$PATH` 或 `$DA_READ_BINARY` 呼叫） | [`components/da-read/`](../../components/da-read/) | — |

> Binary 解析順序（每個 binary 都遵循）：工具的 `--<name>-binary <path>`（有這個旗標的工具）→ `$<NAME>_BINARY` env → `$PATH`。Image 內第三層永遠命中 `/usr/local/bin/`。

另外內含 `/usr/local/bin/amtool`（上游 Alertmanager 的 CLI，不是本 repo 編的）：取自 `k8s/03-monitoring/deployment-alertmanager.yaml` 釘住的同一個 Alertmanager image（tag 與 digest 皆同），`explain-route --trace` 用它向 Alertmanager 自己的路由引擎問一則 alert 走哪條路由（#2294）；上游 Apache-2.0 LICENSE／NOTICE 在 `/usr/share/doc/amtool/`。⚠️ v2.9.0 映像不內含 `amtool` <!-- image-caveat: v2.9.0 -->

### 6.3 Exit Codes

| Code | 含義 |
|------|------|
| `0` | 成功 / 無問題 |
| `1` | 工具邏輯錯誤（lint failure、guard found errors、validate mismatch...） |
| `2` | Caller error（flag 錯、檔不存在、Go binary 缺失...） |

分派層（`da-tools` 本身）也遵守上表：**未知子命令、或映像內找不到子命令對應的腳本 ⇒ `2`**（訊息走 stderr、stdout 為空；[#1406](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1406) 之前是 `1`，與「工具邏輯錯誤」撞碼）。子命令自己的結束碼原封透傳，無重映射。

`--ci` mode 將 warning 也視為 exit 1。

`validate`（Shadow Monitoring 比對）在 mapping 載入後**零比對組**時 exit `2`——什麼都沒驗證不得視為驗證通過（`da-tools validate && promote` 不會被 vacuous pass 放行）。

> **`tenant-verify` 自 [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) 起同樣遵循上表（breaking）**：`1` = 驗證發現差異（mismatch／租戶不存在／租戶重複宣告，rollback checklist 的訊號），`2` = 呼叫或環境錯誤、crash（沒有驗證，修正後重跑）。之前兩者對調；照舊語意寫的 rollback 腳本須更新。詳見 [cli-reference.md](../../docs/cli-reference.md) §tenant-verify。

### 6.4 Bilingual Help

所有命令支援雙語 help。預設依 `LANG` / `LC_ALL` 偵測（`zh*` → 中文，其他 → 英文），`DA_LANG` 顯式指定可覆蓋：

```bash
DA_LANG=zh docker run --rm ghcr.io/vencil/da-tools migrate --help
DA_LANG=en docker run --rm ghcr.io/vencil/da-tools migrate --help
```

---

## 7. Versioning

`da-tools` 採 **獨立版號**，與平台 / threshold-exporter / portal 版號脫鉤：

| 元件 | 版號 | Git Tag | 內容 |
|------|------|---------|------|
| 平台文件 | v2.9.0 | `v2.9.0` | 整體釋出版本 |
| threshold-exporter | v2.9.0 | `exporter/v2.9.0` | Go binary（含 da-guard / da-parser） |
| **da-tools** | **v2.9.0** | **`tools/v2.9.0`** | 本 image（Python CLI + bundled Go binary） |
| da-portal | v2.9.0 | `portal/v2.9.0` | Interactive Tools Hub image |
| tenant-api | v2.9.25 | `tenant-api/v2.9.25` | Go HTTP API |

> 命令表的 ✨vX.Y.Z 標記表示該命令於該版引入；下一版 in-flight 命令沿用同款 inline 標記。Release 收尾切各線 tag 時，本 README 標題與 [VERSION](app/VERSION) 跟著批次同步 bump。
>
> **升級相容性** — da-tools 跨版本維持 **additive**：既有命令保留原 flag 介面，客戶 CI 內既有 `docker run ... da-tools <cmd>` 不需改動。

CI/CD 由 `tools/v*` tag 觸發，不受平台文件 / exporter 變更影響。

---

## 8. Local Build

```bash
cd components/da-tools/app

# Build dev image（tag = da-tools:dev）
./build.sh

# 指定 image tag（參數原樣當 tag：da-tools:<參數>）。只改 tag：映像的 --version 與 Go binary 的版本戳記都讀 VERSION 檔，不受這個參數影響
./build.sh 2.9.0

# Assemble-only mode（CI 用，給 Buildx 接 multi-arch build）
./build.sh --assemble-only

# 載入 Kind cluster（K8s Job 場景）
kind load docker-image da-tools:dev --name dynamic-alerting-cluster
```

`build.sh` 的工作流程：
1. 複製**計算出來的**出貨集合進 build context（原樣複製、攤平成單層目錄，不改寫原始碼——repo 佈局用的 parent-dir `sys.path.insert` 在映像裡指向 `/opt`，無害，見 [#2313](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2313)）。集合由 [`scripts/tools/lint/_shipped_set.py`](../../scripts/tools/lint/_shipped_set.py) 算出：`entrypoint.py` 的 `COMMANDS` 指到的腳本（加上少數宣告過的非命令入口）→ 它們在 `scripts/tools/` 內的 import 閉包 → 各模組自己用 `SHIPS_WITH = (...)` 宣告的資料檔。新增命令只要在 `COMMANDS` 加一列；模組要帶資料檔就寫在那個模組的 `SHIPS_WITH`，不必改 `build.sh`
2. 編 [`app/go-binaries.txt`](app/go-binaries.txt) 列出的每顆 Go binary 的 linux/amd64 與 arm64 版本（`stamp` 欄為 `yes` 的帶 `-X main.Version=v<VERSION>`）
3. `docker build -t da-tools:<tag>` → 清理臨時檔（`--assemble-only` 停在第 2 步，留下 build context 給 Buildx）

**前置需求**：本地需有 Go 1.26+ 才能編 Go binary。CI 已有 `actions/setup-go`。

---

## 9. As Kubernetes Job

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: byop-validation
  namespace: monitoring
spec:
  template:
    spec:
      containers:
        - name: da-tools
          image: ghcr.io/vencil/da-tools:v2.9.0
          env:
            - name: PROMETHEUS_URL
              value: "http://prometheus.monitoring.svc.cluster.local:9090"
          args: ["check-alert", "MariaDBHighConnections", "db-a"]
      restartPolicy: Never
  backoffLimit: 0
```

Common patterns:
- **CronJob**：把 `Job` 換 `CronJob` + `schedule: "0 */6 * * *"` 跑定期 `batch-diagnose`
- **InitContainer**：deploy `threshold-exporter` 前用 `da-tools validate-config` 擋壞配置
- **PR check**：GitHub Actions 在 PR review 階段跑 `da-tools guard defaults-impact`

---

## 10. Troubleshooting

| 症狀 | 檢查 |
|------|------|
| `da-guard binary not found` | image 應已 bundle；若自編 image，確認 `build.sh` 的 Go binary build 步驟成功 |
| `Connection refused` 連 Prometheus | 容器內 `localhost` ≠ host；改用 `--network=host` 或 service DNS |
| Help 文字是英文（想看中文） | `-e DA_LANG=zh` 或 `-e LANG=zh_TW.UTF-8` |
| `Unknown command 'xxx'` | `da-tools --help` 看實際支援命令；本 README 的命令表由 `check_cli_coverage.py`（pre-commit）對 entrypoint 逐命令對帳 |
| 寫檔權限錯 | image 以 `nonroot` (uid 10001) 跑；mount 目標需給 uid 10001 寫入權 |
