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

> 想直接查「我這個角色該用哪些命令」？看 [CLI Reference 的角色表](../../docs/cli-reference.md#依你的角色快速跳轉)。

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

<!-- ⛔ 刻意不寫子命令**數量**，也不要手改下面的表：分組（階段）與每個命令的用途都來自 `components/da-tools/app/entrypoint.py` 的 `STAGES`／`COMMANDS`，由 `scripts/tools/dx/generate_datools_command_docs.py --generate` 寫入，pre-commit 以 `--check` 擋漂移。`da-tools --help` 也由同一張表渲染。 -->
下表按 **客戶旅程階段** 分組，涵蓋 `da-tools` 的每個子命令；用途就是 `da-tools --help --all` 裡那一行，命令名連到 [CLI Reference](../../docs/cli-reference.md) 的完整說明，完整 flag 用 `da-tools <cmd> --help`。

> **讀表須知**：`validate`（Shadow Monitoring 雙軌比對，§4.4）與 `validate-config`（離線一站式配置驗證，§4.3）是**兩個不同命令**。

<!-- DATOOLS_STAGES_START -->
<!-- 由 scripts/tools/dx/generate_datools_command_docs.py 從 components/da-tools/app/entrypoint.py 的 STAGES／COMMANDS／CORE_COMMANDS 產生；要改分組或用途，改那張表後跑 --generate，不要直接改這裡。 -->

### 先學這幾個

`da-tools --help` 只列這些；全部命令用 `da-tools --help --all`。

**租戶**

| 命令 | 用途 |
|------|------|
| [`validate-config`](../../docs/cli-reference.md#validate-config) | 一站式配置驗證 (YAML + schema + routing + policy) |
| [`diagnose`](../../docs/cli-reference.md#diagnose) | 租戶健康檢查 (配置 + 指標 + 告警狀態) |
| [`check-alert`](../../docs/cli-reference.md#check-alert) | 查詢租戶的告警觸發狀態 |
| [`explain-route`](../../docs/cli-reference.md#explain-route) | 路由合併管線除錯器 (四層展開 + 設定檔擴展) |
| [`baseline`](../../docs/cli-reference.md#baseline) | 觀察指標並建議閾值 |
| [`backtest`](../../docs/cli-reference.md#backtest) | 根據歷史資料回測閾值變更 |
| [`alert-quality`](../../docs/cli-reference.md#alert-quality) | 警報品質評估 (震盪/閒置/延遲分析) |

**平台**

| 命令 | 用途 |
|------|------|
| [`init`](../../docs/cli-reference.md#init) | 在客戶 repo 初始化 Dynamic Alerting 整合骨架 (CI/CD + conf.d + Kustomize) |
| [`onboard`](../../docs/cli-reference.md#onboard) | 分析現有 Alertmanager/Prometheus 配置以供遷移 |
| [`scaffold`](../../docs/cli-reference.md#scaffold) | 互動式生成租戶配置 |
| [`validate-config`](../../docs/cli-reference.md#validate-config) | 一站式配置驗證 (YAML + schema + routing + policy) |
| [`guard`](../../docs/cli-reference.md#guard) | 驗證 conf.d/ 樹是否安全 (schema + cardinality；路由交給 generate-routes) 子命令: defaults-impact / served-values / effective / confd-split |
| [`config-diff`](../../docs/cli-reference.md#config-diff) | GitOps PR 審查的目錄級配置差異 |
| [`generate-routes`](../../docs/cli-reference.md#generate-routes) | 租戶 YAML → route/receiver/inhibit 合併進 Alertmanager 設定 |
| [`offboard`](../../docs/cli-reference.md#offboard) | 租戶配置預檢和移除 |

### 4.0 Journey Map（全部命令）

| 階段 | 你想做什麼 | 用哪些命令 |
|------|------------|------------|
| **Discover** | 認識客戶現有環境，盤點待遷移範圍 | `blind-spot`、`onboard`、`parser` |
| **Onboard** | 建立新租戶、bootstrap CI/CD | `migrate`、`scaffold`、`grafana-import`、`init` |
| **Validate** | commit／PR 前驗 schema、路由、基數、政策 | `lint`、`analyze-gaps`、`validate-config`、`config-diff`、`drift-detect`、`evaluate-policy`、`opa-evaluate`、`guard` |
| **Cutover** | 影子監控 → 正式切換 | `validate`、`backtest`、`cutover`、`shadow-verify` |
| **Operate** | 日常健康檢查、噪音治理、容量預測 | `check-alert`、`diagnose`、`batch-diagnose`、`alert-quality`、`alert-correlate`、`cardinality-forecast` |
| **Tune** | 觀測 baseline、推薦閾值、改 conf.d | `baseline`、`patch-config`、`threshold-recommend`、`threshold-govern`、`explain-route`、`explain-keys` |
| **GitOps** | 產生合併後的 Alertmanager 設定、快照比對 | `generate-routes`、`config-history`、`gitops-check`、`state-reconcile`、`generator-service`、`compile-custom-alerts`、`tenant-verify` |
| **Migrate** | ConfigMap → Operator CRD、edge／central 拆分 | `rule-pack-diff`、`silencer-drift-check`、`operator-generate`、`operator-check`、`runtime-audit`、`migrate-to-operator`、`migrate-credentials`、`rule-pack-split` |
| **Decommission** | 下架租戶、棄用指標 | `offboard`、`deprecate`、`migrate-builtin-defaults` |
| **Bridge** | 整合外部 Alertmanager／Federation／通知 | `test-notification`、`byo-check`、`federation-check`、`fed-key` |

### 4.1 Discover

認識客戶現有環境，盤點待遷移範圍。

| 命令 | 用途 |
|------|------|
| [`blind-spot`](../../docs/cli-reference.md#blind-spot) | 掃描叢集目標並查找未監控實例 |
| [`onboard`](../../docs/cli-reference.md#onboard) | 分析現有 Alertmanager/Prometheus 配置以供遷移 |
| [`parser`](../../docs/cli-reference.md#parser) | 解析 PrometheusRule YAML，輸出 JSON ParseResult； 可選 strict-PromQL 相容性檢查 (anti-vendor-lock-in)。 子命令: import / allowlist |

### 4.2 Onboard

建立新租戶、bootstrap CI/CD。

| 命令 | 用途 |
|------|------|
| [`migrate`](../../docs/cli-reference.md#migrate) | 一個租戶的傳統規則原樣遷移成 migrated 規則 (語法樹注入租戶隔離，加 owner／expiry) |
| [`scaffold`](../../docs/cli-reference.md#scaffold) | 互動式生成租戶配置 |
| [`grafana-import`](../../docs/cli-reference.md#grafana-import) | Grafana Dashboard JSON 匯入 |
| [`init`](../../docs/cli-reference.md#init) | 在客戶 repo 初始化 Dynamic Alerting 整合骨架 (CI/CD + conf.d + Kustomize) |

### 4.3 Validate

commit／PR 前驗 schema、路由、基數、政策。

| 命令 | 用途 |
|------|------|
| [`lint`](../../docs/cli-reference.md#lint) | 針對治理禁止列表驗證自訂規則 |
| [`analyze-gaps`](../../docs/cli-reference.md#analyze-gaps) | Rule Pack 間隙分析 (用於自訂規則) |
| [`validate-config`](../../docs/cli-reference.md#validate-config) | 一站式配置驗證 (YAML + schema + routing + policy) |
| [`config-diff`](../../docs/cli-reference.md#config-diff) | GitOps PR 審查的目錄級配置差異 |
| [`drift-detect`](../../docs/cli-reference.md#drift-detect) | 跨叢集配置漂移偵測 (目錄級 SHA-256 比對) |
| [`evaluate-policy`](../../docs/cli-reference.md#evaluate-policy) | Policy-as-Code 策略評估 (宣告式 DSL) |
| [`opa-evaluate`](../../docs/cli-reference.md#opa-evaluate) | OPA Rego 策略評估橋接 (OPA 整合) |
| [`guard`](../../docs/cli-reference.md#guard) | 驗證 conf.d/ 樹是否安全 (schema + cardinality；路由交給 generate-routes) 子命令: defaults-impact / served-values / effective / confd-split |

### 4.4 Cutover

影子監控 → 正式切換。

| 命令 | 用途 |
|------|------|
| [`validate`](../../docs/cli-reference.md#validate) | 比對 legacy 與 migrated 規則的告警集合 (影子監控) |
| [`backtest`](../../docs/cli-reference.md#backtest) | 根據歷史資料回測閾值變更 |
| [`cutover`](../../docs/cli-reference.md#cutover) | 一鍵影子監控轉換 (§7.1 所有步驟) |
| [`shadow-verify`](../../docs/cli-reference.md#shadow-verify) | Shadow Monitoring 雙軌比對驗證 |

### 4.5 Operate

日常健康檢查、噪音治理、容量預測。

| 命令 | 用途 |
|------|------|
| [`check-alert`](../../docs/cli-reference.md#check-alert) | 查詢租戶的告警觸發狀態 |
| [`diagnose`](../../docs/cli-reference.md#diagnose) | 租戶健康檢查 (配置 + 指標 + 告警狀態) |
| [`batch-diagnose`](../../docs/cli-reference.md#batch-diagnose) | 多租戶並行健康報告 (轉換後) |
| [`alert-quality`](../../docs/cli-reference.md#alert-quality) | 警報品質評估 (震盪/閒置/延遲分析) |
| [`alert-correlate`](../../docs/cli-reference.md#alert-correlate) | 告警關聯分析 (時間窗口聚類 + 根因推斷) |
| [`cardinality-forecast`](../../docs/cli-reference.md#cardinality-forecast) | 基數預測 (線性回歸趨勢分析) |

### 4.6 Tune

觀測 baseline、推薦閾值、改 conf.d。

| 命令 | 用途 |
|------|------|
| [`baseline`](../../docs/cli-reference.md#baseline) | 觀察指標並建議閾值 |
| [`patch-config`](../../docs/cli-reference.md#patch-config) | 修補本機 conf.d 的租戶閾值 (含 --diff 預覽) |
| [`threshold-recommend`](../../docs/cli-reference.md#threshold-recommend) | 閾值推薦引擎 (基於歷史 P50/P95/P99) |
| [`threshold-govern`](../../docs/cli-reference.md#threshold-govern) | 閾值治理報告 — 推薦→過濾→列出該調的腐敗閾值（唯讀，不寫入；#656） |
| [`explain-route`](../../docs/cli-reference.md#explain-route) | 路由合併管線除錯器 (四層展開 + 設定檔擴展) |
| [`explain-keys`](../../docs/cli-reference.md#explain-keys) | 逐鍵列出來源、讀取端、判決與 disable 的作用；--assert 對照預期結果 (ADR-205 §9) |

### 4.7 GitOps

產生合併後的 Alertmanager 設定、快照比對。

| 命令 | 用途 |
|------|------|
| [`generate-routes`](../../docs/cli-reference.md#generate-routes) | 租戶 YAML → route/receiver/inhibit 合併進 Alertmanager 設定 |
| [`config-history`](../../docs/cli-reference.md#config-history) | 配置快照與歷史追蹤 (snapshot / log / diff / show) |
| [`gitops-check`](../../docs/cli-reference.md#gitops-check) | conf.d 本機結構檢查 (local) |
| [`state-reconcile`](../../docs/cli-reference.md#state-reconcile) | 遷移狀態目錄聲明式一致化 (.da/state/ schema 驗證 + .da/manifest.json 重建) |
| [`generator-service`](../../docs/cli-reference.md#generator-service) | 產生器容器的服務：經 Unix socket 判定寫入後的 conf.d 能否通過 generate-routes --validate --strict (ADR-203 §3) |
| [`compile-custom-alerts`](../../docs/cli-reference.md#compile-custom-alerts) | 把 conf.d 的 _custom_alerts 編譯成規則包（--config-dir、--out；--check 比對既有規則包） |
| [`tenant-verify`](../../docs/cli-reference.md#tenant-verify) | 列印 tenant 的 effective config + merged_hash； `--expect-merged-hash` 與快照比對 (rollback checklist) `--all --json` 拍 pre-base snapshot 給 rollback 後 diff |

### 4.8 Migrate

ConfigMap → Operator CRD、edge／central 拆分。

| 命令 | 用途 |
|------|------|
| [`rule-pack-diff`](../../docs/cli-reference.md#rule-pack-diff) | Rule Pack 兩版本機械比對 (added / removed / breaking label schema) |
| [`silencer-drift-check`](../../docs/cli-reference.md#silencer-drift-check) | AM silence 對 v2 rule pack 漂移偵測 (offline，吃 amtool silence query -o json) |
| [`operator-generate`](../../docs/cli-reference.md#operator-generate) | 產出 PrometheusRule / ServiceMonitor CRD YAML（Alertmanager 路由改用 generate-routes → configSecret） |
| [`operator-check`](../../docs/cli-reference.md#operator-check) | 驗證 Operator CRD 部署狀態 (逐項檢查 + 診斷報告) |
| [`runtime-audit`](../../docs/cli-reference.md#runtime-audit) | Git rule-packs ↔ Prometheus runtime 唯讀對帳 (#747；MISSING/UNHEALTHY/ORPHAN) |
| [`migrate-to-operator`](../../docs/cli-reference.md#migrate-to-operator) | ConfigMap 格式遷移至 Operator 原生 CRD (含遷移清單與預檢) |
| [`migrate-credentials`](../../docs/cli-reference.md#migrate-credentials) | 找出 conf.d 裡明文的 receiver 憑證：改寫成 Secret 參照、產出 Secret 清單與待輪替清單 (#1560，只報告) |
| [`rule-pack-split`](../../docs/cli-reference.md#rule-pack-split) | Rule Pack 分層拆分 (edge Part 1 + central Part 2+3) |

### 4.9 Decommission

下架租戶、棄用指標。

| 命令 | 用途 |
|------|------|
| [`offboard`](../../docs/cli-reference.md#offboard) | 租戶配置預檢和移除 |
| [`deprecate`](../../docs/cli-reference.md#deprecate) | 下架指標：從設定中刪除其 key |
| [`migrate-builtin-defaults`](../../docs/cli-reference.md#migrate-builtin-defaults) | 刪除平台內建閾值的複製品（#3832） |

### 4.10 Bridge

整合外部 Alertmanager／Federation／通知。

| 命令 | 用途 |
|------|------|
| [`test-notification`](../../docs/cli-reference.md#test-notification) | 多通道通知連通性測試 (驗證 receiver 可達性) |
| [`byo-check`](../../docs/cli-reference.md#byo-check) | BYO Alertmanager 整合前檢 (端點 + 配置驗證) |
| [`federation-check`](../../docs/cli-reference.md#federation-check) | Prometheus Federation 健康檢查 |
| [`fed-key`](../../docs/cli-reference.md#fed-key) | 產生 / 輪替 federation JWT 簽章金鑰 (ADR-404 §Token) |
<!-- DATOOLS_STAGES_END -->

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
| `Unknown command 'xxx'` | `da-tools --help --all` 看實際支援命令；本 README 的命令表由 `check_cli_coverage.py`（pre-commit）對 entrypoint 逐命令對帳 |
| 寫檔權限錯 | image 以 `nonroot` (uid 10001) 跑；mount 目標需給 uid 10001 寫入權 |
