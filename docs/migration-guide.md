---
title: "Migration Guide — 遷移指南"
tags: [migration, getting-started]
audience: [tenant, devops, platform-engineer, sre]
version: v2.9.0
lang: zh
---
# Migration Guide — 遷移指南

> **Language / 語言：** **中文 (Current)** | [English](./migration-guide.en.md)

> 從傳統 Prometheus 警報遷移至動態多租戶閾值架構的**任務分流 hub**。本文件用決策表把你導到正確路徑，工具級指令深度見 [cli-reference.md](cli-reference.md)，端到端零停機方案見 [漸進式遷移 Playbook](scenarios/incremental-migration-playbook.md)。
>
> **第一次遷移？** 先讀 [漸進式遷移 Playbook](scenarios/incremental-migration-playbook.md)；多系統同步換（Prom→VM + 規則 + AM）走 [Multi-System Migration Playbook](scenarios/multi-system-migration-playbook.md)。
>
> **⚠️ 遷移安全保證：** 流程**漸進式且可回退**。`da-tools migrate` 產生的 migrated 告警帶 `da_migrated: "true"`，切換前在 Alertmanager 只送到不通知任何人的 shadow receiver；Projected Volume `optional: true` 允許隨時卸載選用的規則包、不影響 Prometheus 運行（必載的 liveness、operational、platform 除外）。
>
> **告警接了自動化動作（webhook）？** 遷移期間的重送／重放／雙跑對**動作層**是 double-execution 風險——先讀 [Actionable 之後 §4–§5](alerting-best-practices.md)（冪等閘與不可逆動作防線）。
>
> **提示：** 以下範例用簡寫 `da-tools <cmd>`，照抄前先依 [CLI Reference 的 Docker 使用模式](cli-reference.md#docker-使用模式) 定義同名函式，並在 repo 根目錄執行。

> **受眾**：租戶技術窗口、Platform Engineer / DevOps / SRE、Domain Expert（DBA）

**如何讀**（讀者隨時可切換，且常多人同看一份）：

| 你是… | 先看 | 想深入再看 |
|---|---|---|
| 租戶技術窗口 | [你在哪個階段](#你在哪個階段where-are-you)、[§3 產生設定](#3-產生租戶設定da-tools-scaffold)、[§9 維度標籤](#9-維度標籤--多-db-類型支援) | [§7 驗證](#7-遷移後驗證)、[§12 FAQ](#12-faq) |
| Platform / DevOps | 核心流程 [§1–§7](#核心遷移流程照順序做)（照順序） | 參考帶、進階帶 |
| 企業 / SRE（大型遷移） | [§2 反向分析](#2-反向分析既有監控da-tools-onboard)、[§13 企業級遷移](#13-企業級遷移--大型租戶1000-條規則) | [Shadow Monitoring SOP](shadow-monitoring-sop.md) |
| Domain Expert（DBA） | [§8 範例](#8-五種遷移場景範例)、[§9 維度](#9-維度標籤--多-db-類型支援)、[§11 擴展](#11-擴展不支援的-db-類型) | [§4 遷移規則](#4-遷移既有規則da-tools-migrate) |

> **多人同看**：先共享「你在哪個階段」決策表定位，再各自走自己的帶。本文件分三帶——**核心流程（照順序做）/ 參考（按需查）/ 進階與營運**。

## 你在哪個階段？(Where Are You?)

| 你的情境 | 推薦路徑 | 工具 (`da-tools` 命令) | 預估時間 |
|----------|----------|------|---------|
| **全新租戶** — 首次接入 | 互動式產生 tenant config | `da-tools scaffold` | ~5 min |
| **既有成熟監控體系** — 企業反向分析 | 自動生成遷移計畫 | `da-tools onboard` | ~10 min |
| **已有傳統 alert rules** — 要遷移 | 原樣遷移成 migrated 規則（注入租戶隔離） | `da-tools migrate` | ~15 min |
| **大型租戶 (1000+ 條)** — 企業級遷移 | 預覽 → Shadow → 切換 | `da-tools migrate --dry-run` → `da-tools migrate` | ~1-2 週 |
| **3-system 同時換**（換 storage backend Prom→VM **加上** 規則 **加上** AM routing） | 5-Phase invariants-driven model | 走 [Multi-System Migration Playbook](scenarios/multi-system-migration-playbook.md) | 13 週估算（真實常 ~27 週） |
| **Cutover 後規則演化**（`custom_*` → golden、Rule Pack 升版） | Lifecycle pattern，不是一次性事件 | 走 [Staged Adoption Lifecycle](scenarios/staged-adoption-guide.md) | 持續 |
| **不支援的 DB 類型** — 需擴展 | 手動建立 Recording + Alert Rules | 參見 [§11](#11-擴展不支援的-db-類型) | ~30 min |
| **下架租戶/指標** | 安全移除 | `da-tools offboard` / `da-tools deprecate` | ~5 min |
| **遷移過程出狀況** | symptom-keyed runbook | → [Migration Troubleshooting Checklist](integration/troubleshooting-checklist.md) | — |

```mermaid
flowchart TD
    Start["開始遷移"] --> Q0{"有既有<br/>Alertmanager/<br/>Rules/Scrape?"}
    Q0 -->|"有成熟監控"| S0["da-tools onboard<br/>反向分析 → 遷移計畫"]
    Q0 -->|"沒有"| Q1{"有既有<br/>alert rules?"}
    S0 --> Q1
    Q1 -->|"沒有"| S1["da-tools scaffold<br/>互動式產生配置"]
    Q1 -->|"有"| Q2{"規則數量?"}
    Q2 -->|"< 100 條"| S2["da-tools migrate<br/>--dry-run 預覽"]
    Q2 -->|"100+ 條"| S3["da-tools migrate<br/>--dry-run 預覽被拒的規則"]
    S2 --> V["da-tools validate-config<br/>一站式驗證"]
    S3 --> S4["Shadow Monitoring<br/>da-tools validate"]
    S4 --> S5["漸進切換<br/>(數週並行觀察)"]
    S1 --> V
    V --> Done["完成"]
    S5 --> Done

    style Done fill:#c8e6c9,stroke:#2e7d32
    style Start fill:#e3f2fd,stroke:#1565c0
```

> **3-system 同步換？** 場景 invariants 與 13 週時序見 [Multi-System Migration Playbook](scenarios/multi-system-migration-playbook.md)。

---

## 核心遷移流程（照順序做）

從零到 cutover 的標準路徑：**安裝 → 反向分析（如有）→ 產生 / 轉換設定 → 部署 → 路由 → 驗證**。

> **為何低摩擦**：平台已預載 **Rule Pack ConfigMap**（MariaDB、PostgreSQL、Kubernetes、Redis、MongoDB、Elasticsearch、Oracle、DB2、ClickHouse、Kafka、RabbitMQ、JVM、Nginx、Operational、Platform 自我監控），透過 **Projected Volume** 分散管理。**未部署 exporter 的 Rule Pack 不會產生 metrics、alert 也不會誤觸發**——你只需配置 `_defaults.yaml` + tenant YAML。詳見 [design/rule-packs.md](design/rule-packs.md)。

### 1. 安裝 Migration Toolkit

開始遷移前先安裝工具集。三條交付路徑（Docker / static binary 6-arch / air-gapped tar）任選一條：

```bash
# 路徑 A：Docker pull from ghcr.io（最簡單）
docker pull ghcr.io/vencil/da-tools:v2.9.0

# 路徑 B：下載靜態 binary 到 PATH
curl -fsSLo da-guard.tar.gz https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/tools/v2.9.0/da-guard-linux-amd64.tar.gz
tar xzf da-guard.tar.gz && sudo install -m 0755 da-guard-linux-amd64 /usr/local/bin/da-guard
```

完整指令、hash 驗證、air-gapped 流程、cosign keyless 驗章：見 [`migration-toolkit-installation.md`](migration-toolkit-installation.md)。

### 2. 反向分析既有監控（da-tools onboard）

對於已有成熟監控體系的企業，`da-tools onboard` **反向分析** Alertmanager / Prometheus rules / scrape config，自動產出遷移計畫（沒有既有監控可跳過此步）：

- Alertmanager（`--alertmanager-config`）→ `phase1-routing/routing-summary.csv`（每個租戶 route 的路由摘要）、`.onboard/conf.d/<租戶>.yaml` 路由片段，以及 `onboard-hints.json`（找得到租戶 route 時）
- 規則檔（`--rule-files <檔或目錄>...`；v2.9.0 映像給目錄選不到檔，改給加引號的 glob <!-- image-caveat: v2.9.0 -->）→ `phase2-rules/migration-plan.csv`（每條告警規則的 `status`：`perfect` / `complex` / `unparseable`）與 `.onboard/conf.d/_defaults.yaml`（平台預設值建議）
- scrape config（`--scrape-config`）→ `.onboard/`：`scrape-analysis.yaml` 與各 job 的 `<job>-relabel-suggestion.yaml`

完整 flag、輸出條件與結束碼：[`cli-reference.md#onboard`](cli-reference.md#onboard)。`onboard-hints.json` 可餵 `scaffold --from-onboard`；規則遷移用 `migrate`，它直接吃舊規則檔。

### 3. 產生租戶設定（da-tools scaffold）

全新租戶用互動式產生器 30 秒完成設定：

```bash
da-tools scaffold --tenant redis-prod --db redis,mariadb --non-interactive -o /data
```

輸出：`.scaffold/conf.d/_defaults.yaml` + `.scaffold/conf.d/<tenant>.yaml` + `scaffold-report.txt`（+ `relabel_configs-<tenant>.txt` 當 `--namespaces` 指定時）。完整 flag、`--routing-receiver`、`--catalog`、`--from-onboard <hints>` pipeline：[`cli-reference.md#scaffold`](cli-reference.md#scaffold)。

注入 ConfigMap 的三種方式（Helm / kubectl / GitOps）：[threshold-exporter README — K8s 部署](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#6-部署)。

### 4. 遷移既有規則（da-tools migrate）

已有傳統 Prometheus alert rules 的團隊，用 `migrate` 把一個租戶的規則**原樣**遷移成 migrated 規則（PromQL 由 Prometheus 自己的 parser 讀成語法樹；它拒收的規則檔以 rc 2 結束，沒有降級路徑）：

⚠️ v2.9.0 映像仍是舊的轉換引擎（`custom_` key 與三件套），下一版 da-tools 映像發布前，新引擎要從 repo checkout 執行。它需要三支 Go 執行檔：`da-read`（`promql-pin` 釘 selector）、`da-guard`（寫入前判斷輸出目錄）與 `da-crdecode`（lint 自己的輸出）；`make da-read-build da-guard-build da-crdecode-build` 建到 `.build/`，再用環境變數指給它（以下範例都在 repo 根目錄、以這個方式執行） <!-- image-caveat: v2.9.0 -->

```bash
make da-read-build da-guard-build da-crdecode-build
export DA_READ_BINARY="$PWD/.build/da-read" DA_GUARD_BINARY="$PWD/.build/da-guard" \
       DA_CRDECODE_BINARY="$PWD/.build/da-crdecode"
```

```bash
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --dry-run         # 預覽報告
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 -o output  # 正式遷移
```

- **原樣保留、注入租戶隔離**：expr 語意、`for`、labels、annotations、alertname 不變；每個 selector 以語法樹注入租戶 matcher（`tenant="db-a"`；kube-state-metrics 有 namespace 的物件與 cAdvisor／kubelet 的基礎設施指標是 `namespace="db-a", tenant=""`）。叢集層級的物件（`kube_node_*`）、每個抓取目標都有的序列（`up`）、Prometheus／Alertmanager 自己的序列沒有一種注入只選到一個租戶：那是平台層級的規則，逐條列出、結束碼 2、一個檔都不寫
- **標記與治理**：每條告警加 `tenant`、`da_migrated: "true"` label 與 `owner`、`expiry` annotation（序列自己的 `component` 原樣保留；⚠️ Breaking，以前是 `component: migrated`，[#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)），另附到期前 14 天起響的 `MigratedRulesExpiring`（不帶 `da_migrated`，照租戶一般的告警路由，影子期也送得到）；寫之前對自己的輸出跑 custom rule lint，有 ERROR 就不寫
- **平台規則對照**：每條告警都遷移；平台 Rule Pack 也讀同一指標的告警只在報告列成事實（門檻鍵、有無平台預設），要不要改用平台規則，影子比對之後由人決定（[#4481](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4481)）
- **多叢集**：原式子點名身分 label 卻沒有 `da_cluster` 的 `by(...)`／`on(...)` 只在報告標出，不改寫
- **輸出**：`.migration/migrated/<tenant>/rules.yml`（規則檔）、`.migration/mapping/<tenant>.yaml`（每條規則的 selector 注入前後對照）、`migration-report-<tenant>.txt`

⛔ 規則檔由**抓取原始指標的那台 Prometheus** 載入（單一 Prometheus，或 federation 架構下的 edge），不掛進平台 Rule Pack 的 projected volume。Alertmanager 把 `da_migrated="true"` 的告警送到只有名字的 shadow receiver，直到租戶設 `_routing_migrated: active`（[`cli-reference.md#generate-routes`](cli-reference.md#generate-routes)）；其他平台路由都排除它，產生器寫的與 repo 自帶 base 的每條 inhibit rule，source 也都排除它，migrated 告警不會被平台路由攔走、也不經這些規則靜音別的告警（你自己寫在 base 的 inhibit rule 若沒排除，`--strict` 下拒絕、結束碼 1；不帶 `--strict` 時只 WARN、規則照留，仍可能靜音）；影子比對之後，再由人決定提升成平台規則（§8 的三件套）或 recipe。

引擎細節（注入方式對照、recording rule 連帶遷移、拒絕條件）：[`migration-engine.md`](migration-engine.md)。CLI flag 與結束碼：[`cli-reference.md#migrate`](cli-reference.md#migrate)。

### 5. 部署 threshold-exporter

> **Config 分離原則**：Helm chart 與 Docker image **均不含租戶資料**。租戶與平台設定只寫在你自己的 `conf.d/`（`_defaults.yaml` 加每個租戶一個 `<tenant>.yaml`），由 `da-guard confd-split` 切成不可變的 ConfigMap 切片再交給 chart（見下方〈chart 不再產生 ConfigMap〉）。本 repo 的開發範例樹在 `components/threshold-exporter/config/conf.d/`（`make component-deploy` 部署的就是它）。

三種部署選項：

- **選項 A（推薦）**：OCI Registry — `helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 -n monitoring -f values-override.yaml`
- **選項 B**：本地建置 — `docker build` + `kind load` + `make component-deploy`
- **選項 C**：Operator CRD 路徑 — `da-tools operator-generate` 產生 PrometheusRule／ServiceMonitor，取代 ConfigMap 掛載；告警路由由 `generate-routes` 產出、經 Alertmanager CR 的 `configSecret` 載入（已安裝 kube-prometheus-stack 環境適用）

兩種路徑的詳細比較與決策指引見 [Deployment Decision Matrix](getting-started/decision-matrix.md)。完整 Helm values、Operator CRD migration、Use da-tools in K8s Cluster 模式：[threshold-exporter README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#6-部署) · [Operator integration guides](integration/operator-prometheus-integration.md)。

#### chart 不再產生 ConfigMap

2.9.0 之後的 chart 不再從 values 產生 `threshold-config` ConfigMap（[ADR-207](adr/207-configuration-split-into-immutable-configmaps.md)，BREAKING）。`thresholdConfig.defaults`、`dimensions`、`state_filters`、`optional_overrides`、`max_metrics_per_tenant`、`tenants` 與 `existingConfigMap` 都已移除，values schema 會點名拒絕（`additional properties 'tenants' ... not allowed`）；`thresholdConfig.configMaps` 改為必填，空的時候 render 失敗並列出下面三步。設定一律來自 conf.d：

```bash
da-tools guard confd-split --config-dir conf.d --out-dir shards --custom-alert-rules configmap
kubectl apply --server-side -n monitoring -f shards/configmaps.yaml -f shards/custom-alert-rules.yaml
helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter -n monitoring -f values-override.yaml -f shards/values.yaml
```

切片的名字帶內容雜湊，所以改 conf.d 之後重跑這三步，Deployment 掛上新名字、滾動重啟；舊切片由 exporter 寫上的 ownerReferences 交給 Kubernetes 回收。v2.9.0 的 da-tools 映像沒有 `confd-split` <!-- image-caveat: v2.9.0 -->，要用下一版的映像，或在本 repo 跑 `make da-guard-build`，第一步改成直接執行 `./.build/da-guard confd-split --config-dir conf.d --out-dir shards --custom-alert-rules configmap`（`da-tools` 是包 `docker run` 的函式，主機上的 `DA_GUARD_BINARY` 傳不進容器）。

從舊 chart 搬過來：

- **release 收過的其他值**：`helm upgrade` 只帶這一次給的檔，release 原有的值（image、resources 等）不會沿用。先把它們存下來，刪掉 `thresholdConfig` 底下除 `configMaps`、`pathEncoded` 以外的鍵（schema 會拒收），其餘照留，升級時放在最前面：

    ```bash
    helm get values threshold-exporter -n monitoring -o yaml > release-values.yaml
    # 編輯 release-values.yaml：刪掉 thresholdConfig 的舊鍵
    helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter -n monitoring -f release-values.yaml -f values-override.yaml -f shards/values.yaml
    ```

- **設定寫在 `thresholdConfig.tenants` / `defaults` 的**：舊 chart 在叢集上產生的 `threshold-config` 就是一棵完整的 conf.d（`_defaults.yaml` 加每個租戶一個 `<tenant>.yaml`），把它倒出來當起點：

    ```bash
    mkdir conf.d
    kubectl get configmap threshold-config -n monitoring -o json > threshold-config.json
    python3 -c 'import json, pathlib; [pathlib.Path("conf.d", k).write_text(v) for k, v in json.load(open("threshold-config.json"))["data"].items()]'
    ```

    舊 chart 自帶的 `state_filters` 與 `dimensions` 預設值你從沒寫過，但它們也在倒出來的 `_defaults.yaml` 裡，會一起帶過來；倒完把 conf.d 放進 git，之後只改它。
- **已用 `existingConfigMap`（例如 `da-tools init --deploy kustomize` 的舊產物）**：conf.d 本來就在你的 git 裡，直接對它跑上面三步，並從 values 拿掉 `existingConfigMap`。`da-tools init` 新產生的管線已經這樣部署（[`cli-reference.md#init`](cli-reference.md#init)）。

部署驗證：

```bash
kubectl get pods -n monitoring -l app=threshold-exporter
curl -s http://localhost:8080/metrics | grep user_threshold
curl -s http://localhost:8080/api/v1/config   # 純文字除錯頁，不是 JSON
```

### 6. Alertmanager 路由遷移

從「基於 instance 分派」遷移到「基於 tenant 分派」：以 `tenant` 為第一維度 group_by，支援嵌套路由實現嚴重度分層。

**Config-Driven Routing**：Tenant 可在自己的 YAML 中設定 `_routing` section，由平台工具自動產出 Alertmanager route + receiver config。支援六種 receiver 類型（`webhook` / `email` / `slack` / `teams` / `rocketchat` / `pagerduty`）。

```bash
da-tools generate-routes --config-dir conf.d/ --validate \
                         --policy .github/deployment-policy.yaml
# 非 K8s 的 BYO Alertmanager：合併進你自己的 alertmanager.yml
da-tools generate-routes --config-dir conf.d/ --output-alertmanager \
                         --base-config alertmanager.yml -o alertmanager.new.yml
# K8s：合併進叢集上的 ConfigMap 並 reload（GitOps 改用 --output-configmap）
da-tools generate-routes --config-dir conf.d/ --apply --yes
```

輸出模式把產生的路由合併進你自己的設定（`--base-config`，即來源），輸出另一份產物：你自己的路由、receiver、inhibit rule 保留；conf.d 改了就拿同一份來源再跑，不要拿產物當 base（含 `tenant-*` receiver 會被拒收，結束碼 1）；不帶模式旗標是結束碼 2。⚠️ v2.9.0 映像沒有 `--output-alertmanager`，不帶模式旗標時輸出片段 <!-- image-caveat: v2.9.0 -->

平台對時序參數設 guardrails（`group_wait` 5s–5m、`group_interval` 5s–5m、`repeat_interval` 1m–72h），超限值自動 clamp。

完整 receiver type schema、Go template 訊息客製化、Per-rule Routing Overrides、Silent / Maintenance Mode、Platform Enforced Routing：[BYO Alertmanager 整合指南](integration/byo-alertmanager-integration.md)。`_routing` schema 與 routing profile 階層：[Architecture & Design §設計概念總覽](architecture-and-design.md#設計概念總覽) → Alert Routing。

> **v1.3.0 Breaking Change**：`receiver` 從純 URL 字串改為結構化物件（含 `type` 欄位）。v1.2.0 格式不再相容。

### 7. 遷移後驗證

```bash
da-tools validate-config --config-dir /data/conf.d         # 一站式
da-tools check-alert MariaDBHighConnections db-a           # alert 狀態
da-tools diagnose db-a                                     # 租戶健康總檢
```

完整驗證清單（YAML 驗證、alert 狀態、三態測試、routing、operational_mode、盲區掃描）：[Tenant 生命週期 §上線階段](scenarios/tenant-lifecycle.md#階段-12上線day-0)。

**遷移完成後 Tenant 自助管理範圍**：閾值三態、`_critical` 後綴、`_routing`（+ overrides）、`_silent_mode`、`_state_maintenance`、`_severity_dedup`。Platform Team 控制 `_defaults.yaml` 的 `_routing_defaults` 與 `_routing_enforced`。詳見 [GitOps 部署指南 §7](integration/gitops-deployment.md#7-tenant-自助設定範圍)。

---

## 參考（按需查）

### 8. 五種遷移場景範例

以 Percona MariaDB Alert Rules 為範本展示 5 種常見遷移模式。每種場景套用同一個三件套模板，只改指標名稱與 Tenant Config 的 key；平台側 Alert Rule 結構始終為 `(metric_recording) > on(tenant) group_left (threshold) unless on(tenant) (maintenance == 1)`。

**場景 1：基本數值比較（連線數 → 連線使用率）**

傳統寫法：

```yaml
- alert: MySQLTooManyConnections
  expr: mysql_global_status_threads_connected > 100
  for: 5m
  labels: { severity: warning }
```

遷移三件套：

```yaml
# 1. Recording Rule (平台)
- record: tenant:mysql_connection_usage:percent
  expr: |
    max by(tenant, da_cluster) (
      100 * mysql_global_status_threads_connected
      / (mysql_global_variables_max_connections > 0)
    )

# 2. Alert Rule (平台) — group_left + unless maintenance
- alert: MariaDBHighConnections
  expr: |
    (
      tenant:mysql_connection_usage:percent
      > on(tenant) group_left
      tenant:alert_threshold:mysql_connection_usage_percent
    )
    unless on(tenant) (user_state_filter{filter="maintenance"} == 1)
  for: 5m
  labels: { severity: warning }

```

```yaml
# 3. Tenant Config (租戶)
tenants:
  db-a:
    mysql_connection_usage_percent: "80"   # 舊規則是「> 100 條連線」；門檻改成佔 max_connections 的 %（#3778），max_connections=125 時 100 條 = 80%
```

**場景 2–5：其他常見模式（快速參考表）**

| 場景 | 原始指標 | Recording Rule | Tenant Config 範例 | 特殊說明 |
|------|---------|----------------|-------------------|---------|
| **多層嚴重度** | `mysql_global_status_threads_connected` ÷ `mysql_global_variables_max_connections` | `tenant:mysql_connection_usage:percent` | `mysql_connection_usage_percent: "85"` + `mysql_connection_usage_percent_critical: "95"` | Alert Rule 自動處理 `_critical` 降級邏輯 |
| **Replication Lag** | `mysql_slave_status_seconds_behind_master` | `max by(tenant, da_cluster) (...)` | `mysql_replication_lag: "30"` 或 `"disable"` | Max 用於「最弱環節」(最落後的 slave) |
| **Rate 指標** | `rate(mysql_global_status_slow_queries[5m])` | `tenant:mysql_slow_queries:rate5m`：`sum by(tenant, da_cluster) (rate(...))` | `mysql_slow_queries_rate: "1"`（次／秒；見下方 ⚠️） | Sum 用於「叢集總量」 |
| **比值計算** | `threads_connected / max_connections` | `tenant:mysql_connection_usage:percent`：逐 instance 相除再 `max by(tenant, da_cluster) (100 * ... / (max_connections > 0))` | `mysql_connection_usage_percent: "80"`（佔 max_connections 的 %） | 比值在 Recording Rule 算好（乘 100，單位是 %）；逐 instance 相除再取最滿的一台，先 `sum` 再除會被閒置 replica 的餘裕稀釋（#3778） |

> ⚠️ `mysql_slow_queries_rate` 沒有平台預設值，不寫就不會響：多少慢查詢算異常取決於 `long_query_time` 與工作負載。要讓租戶調平台還沒有的閾值，平台要先宣告 key 並補上閾值正規化 recording rule，做法見 [Domain Expert 快速入門](getting-started/for-domain-experts.md)「新增指標到現有 Rule Pack」。沒有宣告就寫進租戶檔的 key 不會發射，validate-config 的 `routes` 那列會報 `unread … (no_row)`。

> 場景 2–5 套用場景 1 的三件套模板，改指標名與 Tenant Config 的 key；平台側 Alert Rule 結構始終如一。前提是那個 key 已經在平台宣告（見上方 ⚠️）。Rule Pack 設計與三件套契約：[design/rule-packs.md](design/rule-packs.md)。實際黃金規則告警列表：[Rule Packs ALERT-REFERENCE](rule-packs/ALERT-REFERENCE.md)。

### 9. 維度標籤 — 多 DB 類型支援

當平台支援 Redis / ES / MongoDB 等多 DB 時，同一指標可依「維度」設不同閾值。YAML 中含 `{` 的 key 必須用雙引號包裹：

```yaml
tenants:
  redis-prod:
    redis_connected_clients: "500"                                              # 全域預設
    "redis_connected_clients{instance=\"redis-orders:6379\"}": "200"           # 嚴格
    "redis_connected_clients{instance=\"redis-analytics:6379\"}": "1000"       # 寬鬆
    "redis_connected_clients{instance=\"redis-temp:6379\"}": "disable"         # 停用
    # 多重 label：
    "mongodb_replication_lag{rs=\"rs-orders\",member=\"mongo-orders-dr\"}": "60"
```

> ⚠️ 出貨的 Rule Pack 以 `max by(tenant)` 正規化門檻、維度 label 在那一步就丟掉，所以上面這幾列**目前不會依 instance 分開生效**：它們與 base 合成一個租戶門檻；`disable` 只是不送出這一列，不會只停掉那個 instance。而且這幾列要送出，得先在根 `_defaults.yaml` 的 `dimensions:` 為 `redis_connected_clients` 宣告 `instance`（見下表）。要依維度判斷，得照下方「平台團隊 PromQL 適配」改 Rule Pack，再宣告該 label（[#3475](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3475)）。

**設計約束**：

| 約束 | 說明 |
|------|------|
| YAML 需加引號 | 含 `{` 的 key 必須用雙引號包裹 |
| 不支援 `_critical` 後綴 | 改用 `"value:severity"` 語法，如 `"500:critical"` |
| 預設值 | 租戶的維度 key 不繼承 base 的純量預設值。根 `defaults:` 可寫完整維度 key：label 在 `dimensions:` 宣告過時，exporter 會當作每個沒寫它的租戶的預設送出（#2031）；沒宣告則不送出，共用判決報 `unread … (dimension_undeclared)`（平台連 base 都沒宣告時是 `no_row`） |
| label 須宣告 | 維度 key 送出的每個 label 都要在根 `_defaults.yaml` 的 `dimensions:` 為該 base 宣告（例如 `dimensions: {redis_connected_clients: [instance]}`；regex 選擇器送出 `<label>_re`，要宣告的是 `instance_re`），不論寫在哪一層；否則不產生 metric，validate-config 報 `unread … (dimension_undeclared)`（base 拼錯或平台沒宣告時是 `no_row`；值寫 `disable` 的報 `disable_noop`；Policy-as-Code 規則指名的讀成 `read`，同樣不產生 metric；ADR-205 §11）。出貨的 `dimensions:` 只列規則包真的保留的 label（目前是 container cpu/memory 的 `version`） |
| 三態仍適用 | 數值=Custom, 省略=Default (基本 key 有平台值、或在 `_defaults.yaml` 的 `defaults:` 有值時；根 `defaults:` 寫了完整維度 key 時也取那個值，見上一列；沒有平台值的 key 省略＝無值＝靜默), `"disable"`=停用；base key 寫 `"disable"` 時，它的維度 key 也一併停用（[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)） |

**平台團隊 PromQL 適配**：維度 label 必須同時出現在 Recording Rule 的 `by()` 與 Alert Rule 的 `on()` 中。改好之後，在根 `_defaults.yaml` 的 `dimensions:` 宣告該 base 與 label，維度 key 才會送出。三件套契約與 `tenant:<metric>:<agg>` 命名規範：[design/rule-packs.md](design/rule-packs.md)。出貨的 `conf.d/examples/` 因此不放維度鍵（#3475）。

### 10. LLM 輔助手動轉換

`da-tools migrate` 不改寫規則格式，也不產出 LLM prompt。要把 migrated 規則提升成平台規則（§8 的三件套），或處理 `migrate` 拒絕的平台層級規則時，是手動改寫：可以把原規則與 §8 的模板交給 LLM 起草，產物照 §11 的步驟落地，並經 shadow 比對確認行為一致。

### 11. 擴展不支援的 DB 類型

平台預載的 Rule Pack 已涵蓋主流 DB / 中介軟體（MariaDB / PostgreSQL / Redis / MongoDB / Elasticsearch / Oracle / DB2 / ClickHouse / Kafka / RabbitMQ / JVM / Nginx / Kubernetes / Operational / Platform 自我監控）。要新增規則包，需手動建立正規化層。

**正規化命名**：`tenant:<component>_<metric>:<aggregation_function>`

**聚合模式選擇** — 問「一個節點超標、其他節點正常，是否代表有問題？」是 → `max by(tenant, da_cluster)`（最弱環節）；否 → `sum by(tenant, da_cluster)`（叢集總量）。分組一律帶 `da_cluster`：同一個租戶跑在多個叢集時逐叢集計算（[ADR-401](adr/401-multi-cluster-deployment.md)）；閾值正規化那一條維持 `max by(tenant)`。

**建立步驟**：Recording Rule → Threshold Normalization Rule → Alert Rule（含 `group_left` + `unless maintenance`）→ 獨立 ConfigMap → projected volume 加 source → `_defaults.yaml` 加預設 → `da-tools scaffold` 產 tenant config。

完整 Rule Pack 結構（三件套寫法、bilingual annotation 約定、`alert_threshold:*` 命名規範）：[rule-packs/README.md](rule-packs/README.md) · [design/rule-packs.md](design/rule-packs.md)。

### 12. FAQ

**Q: 修改 threshold-config 後多久生效？**

Exporter 每 30 秒 reload 一次，K8s ConfigMap propagation 約 1-2 分鐘。預期 1-3 分鐘。

**Q: 新增一種指標需要改哪些東西？**

已支援的 DB 類型 (有 Rule Pack)：只需在 `_defaults.yaml` 加預設值 + 租戶 YAML 加閾值。不支援的 DB：需額外建立 Recording Rule + Alert Rule + ConfigMap（見 [§11](#11-擴展不支援的-db-類型)）。

**Q: 遷移過渡期可以新舊並存嗎？**

可以。`migrate` 保留 alertname，新舊告警同名，以 label 區分：migrated 告警帶 `da_migrated: "true"`，在租戶設 `_routing_migrated: active` 之前送到只有名字的 shadow receiver，不會重複通知；它讀的 recording rule 改名為 `migrated:<租戶>:<原名>`，不與舊規則互讀。建議先部署 migrated 規則觀察，確認行為一致後再移除舊 rules。

**Q: 維度 key 可以設定在 defaults 裡嗎？**

可以。根 `defaults:` 寫的完整維度 key（例如 `"redis_queue_length{queue=\"orders\"}": 500`），label 在 `dimensions:` 宣告過時，exporter 會當作每個沒寫它的租戶的預設送出（#2031）；沒宣告則不送出，共用判決報 `unread … (dimension_undeclared)`；平台連 `redis_queue_length` 這個 base 都沒宣告時是 `no_row`。

```yaml
# _defaults.yaml
dimensions:
  redis_queue_length: [queue]
defaults:
  redis_queue_length: 1000
  'redis_queue_length{queue="orders"}': 500
```

租戶自己寫的維度 key 不會繼承 base 的純量預設值。另見上方 §9 的 ⚠️：出貨的 Rule Pack 目前不依維度判斷（#3475）。

**Q: 維度 key 怎麼指定 critical？**

使用 `"value:severity"` 語法：`"redis_connected_clients{instance=\"redis-orders:6379\"}": "500:critical"`。這只示範語法：出貨的 Redis Rule Pack 只讀 `severity="warning"` 的列，`RedisHighConnections` 也只是 warning 告警；要 critical 告警得自訂讀 `severity="critical"` 的 Recording／Alert Rule。

**Q: 如何確認 hot-reload 成功？**

```bash
kubectl logs -n monitoring -l app=threshold-exporter --tail=20
# 預期: "Config loaded (directory): X defaults, Y state_filters, Z tenants, ..."
```

---

## 進階與營運

### 13. 企業級遷移 — 大型租戶（1000+ 條規則）

擁有 1000+ 條規則的大型租戶採三階段策略：**Phase A 預覽** (~1 天) → **Phase B Shadow Monitoring** (~1-2 週) → **Phase C 切換與收斂** (~1 天)。

```bash
# 新引擎從 repo 根目錄執行，先照 §4 建 da-read／da-guard／da-crdecode 並設好環境變數
# Phase A: 預覽（被拒的規則逐條列出、平台規則讀同一指標的列成對照）
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --dry-run

# Phase B: 產出 migrated 規則交給 edge／單一 Prometheus 載入，告警先走 shadow receiver
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 -o migration_output/
# 影子比對讀 .migration/mapping/db-a.yaml；validate 對它的支援在後續的 #4227

# Phase C: 收斂後切換
# cutover 把 `_routing_migrated: active` 寫進 conf.d 的租戶檔；之後照它印出的指令重新
#    generate-routes 並套用 Alertmanager 設定，migrated 告警才會通知租戶的值班
da-tools cutover --readiness-json /data/cutover-readiness.json --tenant db-a --config-dir /data/conf.d --dry-run
da-tools cutover --readiness-json /data/cutover-readiness.json --tenant db-a --config-dir /data/conf.d
da-tools generate-routes --config-dir /data/conf.d --apply
da-tools batch-diagnose && da-tools blind-spot --config-dir /data/conf.d
```

完整 SOP（shadow route 攔截、`_routing_migrated` 切換、K8s Job 範例、`shadow-verify all` 替代步驟、收斂判斷、`backtest` / `config-diff` / `patch-config` 等遷移自動化工具）：[Shadow Monitoring SRE SOP](shadow-monitoring-sop.md) · [漸進式遷移 Playbook](scenarios/incremental-migration-playbook.md)。CLI 詳解：[`cli-reference.md`](cli-reference.md) 對應命令 anchor。

### 14. Rule Pack 動態開關

選用的 Rule Pack 在 Projected Volume 都設 `optional: true`，允許隨時卸載 / 啟用（必載的 liveness、operational、platform 不設，不能卸載）：

```bash
# 卸載（如自帶 MariaDB 規則想關掉黃金標準）
kubectl delete cm prometheus-rules-mariadb -n monitoring

# 重新啟用
kubectl create configmap prometheus-rules-mariadb \
  --from-file=rule-pack-mariadb.yaml=rule-packs/rule-pack-mariadb.yaml \
  -n monitoring
```

Prometheus 下次 reload 自動處理；不需重啟 Pod。典型客戶情境決策矩陣（全保留 / 部分關閉 / 全部自帶 → 只留 platform 自我監控）：[design/rule-packs.md](design/rule-packs.md)。Projected Volume `optional` 機制設計：[ADR-403](adr/403-operator-native-integration-path.md)。

### 15. 下架流程 — Tenant 與 Rule/Metric

```bash
da-tools offboard db-a              # 預檢（無外部依賴）
da-tools offboard db-a --state state.json --execute    # 確認後執行（--state：kubectl exec deploy/tenant-api -c tenant-api -- tenant-api state show 的輸出）

da-tools deprecate mysql_slave_lag             # 預覽
da-tools deprecate mysql_slave_lag --execute   # 修改檔案
da-tools deprecate mysql_slave_lag mysql_innodb_buffer_pool --execute  # 批次
```

下架效果：threshold-exporter 下次 reload (30s) 自動清除閾值 → Prometheus 下次 scrape 向量消失 → 相關 alert 自動解除。Pre-check / 三步自動化（從 `_defaults.yaml` 移除該 metric 的 key → 掃描清除 tenant config 殘留 → 產出 ConfigMap 清理指引）細節：[`cli-reference.md#offboard`](cli-reference.md#offboard) · [`#deprecate`](cli-reference.md#deprecate)。

---

## 相關資源

| 資源 | 相關性 |
|------|--------|
| **進階遷移情境（本指南未涵蓋）** | |
| [Multi-System Migration Playbook](scenarios/multi-system-migration-playbook.md)（3-system：Prom→VM + 規則 + AM 同時換）| ⭐⭐⭐ |
| [漸進式遷移 Playbook](scenarios/incremental-migration-playbook.md)（四階段零停機行動手冊）| ⭐⭐⭐ |
| [Staged Adoption Lifecycle](scenarios/staged-adoption-guide.md)（cutover 後 `custom_*` → golden 漸進）| ⭐⭐⭐ |
| [Migration Troubleshooting Checklist](integration/troubleshooting-checklist.md)（遷移過程 symptom-keyed runbook）| ⭐⭐⭐ |
| [Shadow Monitoring SRE SOP](./shadow-monitoring-sop.md) | ⭐⭐⭐ |
| **工具與引擎參考** | |
| [`migration-toolkit-installation.md`](migration-toolkit-installation.md)（三條交付路徑 + cosign keyless 驗章）| ⭐⭐⭐ |
| [`cli-reference.md`](./cli-reference.md)（所有 `da-tools` 命令 + flag 矩陣）| ⭐⭐⭐ |
| [AST 遷移引擎架構](./migration-engine.md)（Prometheus 語法樹 + 租戶隔離注入 + 載入點）| ⭐⭐ |
| [VictoriaMetrics Integration](integration/victoriametrics-integration.md)（VM stack 整合導覽）| ⭐⭐ |
| **角色快速入門** | |
| [Tenant 快速入門指南](getting-started/for-tenants.md) | ⭐⭐ |
| [Domain Expert (DBA) 快速入門指南](getting-started/for-domain-experts.md) | ⭐⭐ |
| [Platform Engineer 快速入門指南](getting-started/for-platform-engineers.md) | ⭐⭐ |
| [Deployment Decision Matrix](getting-started/decision-matrix.md)（ConfigMap vs Operator CRD）| ⭐⭐ |
