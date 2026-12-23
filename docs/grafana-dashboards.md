---
title: "Grafana Dashboard 導覽"
tags: [monitoring, grafana, dashboard, operations]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: zh
---

# Grafana Dashboard 導覽

> **Language / 語言：** **中文 (Current)** | [English](./grafana-dashboards.en.md)

> **v2.9.0** | 適用對象：Platform Engineer、SRE、DevOps
>
> 相關文件：[Architecture](./architecture-and-design.md) · [Troubleshooting](./troubleshooting.md) · [Shadow Monitoring SOP](./shadow-monitoring-sop.md)

本文檔介紹 Dynamic Alerting 平台提供的六份 Grafana Dashboard，說明如何部署、使用和排查問題。

## 概覽

Dynamic Alerting 提供六份運維導向的 Dashboard：

| 名稱 | 用途 | 受眾 |
|------|------|------|
| **Dynamic Alerting — Platform Overview** | 平台整體健康度、Tenant 狀態、Threshold 分佈 | Platform Engineer / NOC |
| **Fleet Threshold Distribution** | 跨租戶閾值**數值**分布 + 統計離群偵測（平台治理視角） | Platform Engineer / SRE |
| **Shadow Monitoring Progress** | Migration 期間舊新 Rule 收斂進度 | SRE / Migration Lead |
| **Federation Revocation Reconciler** | Federation 撤銷 un-revoke 偵測（ADR-406）健康度、chaos-4 場景視圖 | Platform Engineer / SRE / Security |
| **Federation Audit — Tenant Federation** | 聯邦資料面稽核：請求速率／拒絕分層／per-tenant 佔用（ADR-404） | Platform Engineer / SRE |
| **Tenant Log Query — Federation** | 租戶日誌查詢面：查詢速率／延遲 P95／拒絕率（ADR-405，victorialogs mode） | Platform Engineer / SRE |

### 內建 vs. Operator 自選匯入（定位）

出廠 Grafana（`k8s/03-monitoring/`）刻意採 **selective embed**：只有**兩份** Dashboard 嵌在 `configmap-grafana.yaml`、由 `deployment-grafana.yaml` 掛進 provisioning 目錄，隨平台 apply **auto-provision**（內建）；本文目錄的其餘五份一律由 operator 按需自行匯入（各章的方法 A：UI 匯入／方法 B：`da-tools grafana-import` sidecar）。

| 交付方式 | Dashboard | 動機 |
|----------|-----------|------|
| **內建（auto-provision）** | **MariaDB Overview**（uid `mariadb-overview`；只存在於 ConfigMap embed、無 standalone JSON，故不列本文目錄） | Showcase 首屏：平台 apply 完第一眼就能看到被監控資料庫的健康度（up／連線數／QPS／InnoDB buffer pool），也是 try-local 一鍵體驗的告警紅燈落點 |
| **內建（auto-provision）** | **Federation Revocation Reconciler**（本文 Dashboard 4，方法 C） | 安全告警觀測面：un-revoke 偵測（[ADR-406](./adr/406-detecting-a-silently-undone-federation-token-revocation.md)）的七條平台告警隨平台出貨，pager 響起當下就要有對應的現場視圖——不應依賴 operator 記得手動匯入 |
| **Operator 自選（方法 A / B）** | 其餘五份：Dashboard 1（Platform Overview）、2（Shadow Monitoring）、3（Fleet Threshold Distribution）、5（Federation Audit）、6（Tenant Log Query） | 按需採用：Shadow 只在 migration 期間有意義（cutover 後即移除）、Fleet 治理視角在租戶數少時參考價值有限、Dashboard 5／6 只在啟用對應聯邦面時才有資料；且不少環境接自營 Grafana 而非出廠這台——預設全塞只會產生 no-data 空版面 |

---

## Dashboard 1: Dynamic Alerting — Platform Overview

### 部署

#### 方法 A：Grafana UI 匯入

1. Grafana 左側欄 → **Dashboards** → **New** → **Import**
2. 上傳 JSON 檔：`k8s/03-monitoring/dynamic-alerting-overview.json`
3. 選擇 Prometheus datasource，點擊 **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
# 使用 grafana-import 工具自動建立 ConfigMap + 標記 label
da-tools grafana-import \
  --dashboard k8s/03-monitoring/dynamic-alerting-overview.json \
  --name grafana-dashboard-overview --namespace monitoring
```

Sidecar 會自動偵測 `grafana_dashboard=1` label，將 ConfigMap 掛載至 Grafana provisioning 目錄。

### Panel 快速參考（Stat Panels）

threshold-exporter 跑多個副本，平台的 Prometheus 逐 pod 抓取（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)），每個 `user_*` 序列各有一份 per 副本、只差 `instance`／`pod`。面板一律先 `max without(instance, pod)` 收掉副本再計數，數字才是租戶的設定數、而不是乘上副本數。


| # | Panel | PromQL | 正常 | 異常排查 |
|---|-------|--------|------|----------|
| 1 | Active Tenants | `count(count by(tenant) (user_threshold))` | 非零 | 突降→檢查配置或 reload |
| 2 | Total Thresholds | `count(max without(instance, pod) (user_threshold))` | 穩定非零 | 下降>10%→檢查 exporter/scrape |
| 3 | Warning/Critical | `count(max without(instance, pod) (user_threshold{severity="warning\|critical"}))` | Critical 20-40% | Critical>50%→檢查 Rule Pack |
| 4 | Silent Mode | `count(max without(instance, pod) (user_silent_mode)) or vector(0)` | 0 或計畫維護 | 非預期>0→檢查 `_silent_mode` |
| 5 | Maintenance Mode | `count(max without(instance, pod) (user_state_filter{filter="maintenance"}))` | 0 或計畫維護 | 非預期>0→檢查 `_state_maintenance` |
| 6 | Dedup Enabled | `count(max without(instance, pod) (user_severity_dedup{mode="enable"})) or vector(0)` | 多數租戶（預設開啟） | 低於預期→檢查 `_severity_dedup`；設 `disable` 的租戶不送這個序列，所以無法從這個指標數出 disable 的租戶 |

---

#### 7-8. Tenant State Overview (Table) + Thresholds by Component (BarChart)

- **Tenant State Overview**: 按 Tenant 聚合顯示 Thresholds 數量、Silent/Maintenance/Dedup 運營狀態。點擊列排序可快速定位異常。
- **Thresholds by Component**: `count by(component) (max without(instance, pod) (user_threshold))` — 按 DB 類型分佈 Threshold 數量，反映基礎設施構成。

---

#### 9-10. Thresholds per Tenant (BarChart) + Active State Filters (Table)

- **Thresholds per Tenant**: `count by(tenant) (max without(instance, pod) (user_threshold))` — 各 Tenant 的 Threshold 序列數。接近 500 上限時變紅（Cardinality Guard）。詳見 [Architecture §2](./architecture-and-design.md#2-核心設計config-driven-架構)。
- **Active State Filters**: `max without(instance, pod) (user_state_filter)` — 目前啟用的 State Filter 詳細列表（maintenance、crashloop 等），通常為空或計畫維護。

---

#### 11. Threshold Changes (1h) (TimeSeries)

`sum by(tenant) (changes(user_threshold[10m]))` — 過去 1 小時各 Tenant 的 Threshold 變化次數。Config push 後出現尖峰屬正常；頻繁尖峰（每幾分鐘）→ ConfigMap 被頻繁編輯。

---

### 使用技巧

1. **設定時間範圍：** 預設為 `now-1h`。點擊右上角時間選擇器可切換至 6h、24h、7d 等。

2. **告警相關異常：** 若 Panel 資料為空或顯示 `No Data`，確認：
   - Prometheus datasource 連接正常（Grafana → Configuration → Data sources）
   - `user_threshold`、`user_silent_mode` 等指標在 Prometheus 中存在（在 Prometheus UI 查詢 `user_threshold` 確認）

3. **匯出資料：** 若需統計報表，可點擊 Panel 右上角 → Download → CSV。

---

## Dashboard 2: Shadow Monitoring Progress

### 部署

#### 方法 A：Grafana UI 匯入

1. Grafana 左側欄 → **Dashboards** → **New** → **Import**
2. 上傳 JSON 檔：`k8s/03-monitoring/shadow-monitoring-dashboard.json`
3. 選擇 Prometheus datasource，點擊 **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/shadow-monitoring-dashboard.json \
  --name grafana-dashboard-shadow --namespace monitoring
```

### 面板詳解

此 Dashboard 專用於 Shadow Monitoring migration 期間，追蹤舊新 Recording Rule 的收斂進度。完成 cutover 後可安全移除。

#### 1. Shadow Rules Active (Stat)

**PromQL:** `count({migration_status="shadow"}) or vector(0)`

**含義：** 目前標記為 `migration_status=shadow` 的 Recording Rule 指標序列數。

**正常狀態：** Migration 前期非零（舊 rule 運行），shadow 期間非零（並行），Cutover 後為 0。

**異常時：** Cutover 後仍 > 0 → 檢查舊 rule 未刪除；預期 shadow rule 但為 0 → 驗證 `migration_status: shadow` 標籤。詳見 [SOP](./shadow-monitoring-sop.md)。

**相關文件：** 參見 [Shadow Monitoring SOP](./shadow-monitoring-sop.md)。

---

#### 2. Per-Tenant Shadow Status (Table)

**PromQL:** `count by(tenant) ({migration_status="shadow"})` (instant query)

**含義：** 各 Tenant 的 shadow rule 數量。用於驗證所有 Tenant 都已部署 shadow rule。

**正常狀態：** Migration 期間各 Tenant 應 > 0，Cutover 前確認全部非空。

**異常時：** Tenant 為 0 → shadow rule 未部署；預期 Tenant 缺失 → 檢查配置的 custom rule。

---

#### 3. Inhibited Shadow Alerts (Stat)

**PromQL (組合):**
- `count(ALERTS{migration_status="shadow", alertstate="pending"}) or vector(0)` → Pending 狀態
- `count(ALERTS{migration_status="shadow", alertstate="firing"}) or vector(0)` → Firing 狀態

**含義：** Shadow alert 目前被 Alertmanager inhibit 規則抑制的狀態。Shadow 期間應有 inhibit 規則專門抑制舊 rule 的告警，防止重複通知。

**正常狀態：** Shadow 期間 > 0（舊 alert 被抑制）。

**異常時：** Shadow 期間為 0 → 檢查 inhibit 規則配置；Pending > Firing → alert 等待 evaluation cycles，通常無礙。

**相關配置：** 參見 [Shadow Monitoring Cutover](./scenarios/shadow-monitoring-cutover.md)。

---

#### 4. Old vs New Metric Comparison (TimeSeries)

**PromQL:**
- `$old_metric{tenant=~"$tenant"}`
- `$new_metric{tenant=~"$tenant"}`

**含義：** 並排顯示舊舊 recording rule 和新 recording rule 的數值時序。用於視覺化驗證兩邊數據是否收斂。

**使用方法：**

1. 在頂部 Template Variables 設定：
   - **Tenant**：選擇要檢查的 Tenant（支援多選）
   - **Old Metric**：輸入舊 metric 名稱，例如 `mysql_global_status_threads_connected`
   - **New Metric**：輸入新 metric 名稱，例如 `tenant:custom_mysql_global_status_threads_connected:max`

2. 查看圖表：
   - 若兩條線重合，表示數據完全一致（綠燈，可 cutover）
   - 若線條有偏差但趨勢一致，可能是採樣率或聚合函數差異（需評估是否可接受）
   - 若線條完全分離或反向，表示遷移邏輯有問題（紅燈，需修復）

**正常狀態：** 線條重合或趨勢一致，差異 < 5%。

**異常時：** 線條分離或反向 → 檢查新 rule PromQL；線條突然中斷 → exporter 或 scrape job 失敗。詳見通用診斷清單。

---

#### 5. Delta Trend |old - new| (TimeSeries)

**PromQL:** `abs($old_metric{tenant=~"$tenant"} - $new_metric{tenant=~"$tenant"})`

**含義：** 舊新 metric 的絕對差值，應隨時間趨向 0。色彩編碼：
- 綠 (delta < 0.01)：誤差極小，基本收斂
- 黃 (0.01 ≤ delta < 0.1)：可接受範圍內
- 紅 (delta ≥ 0.1)：較大差異，需評估

**正常狀態：** 平穩下降趨向 0（綠線）。

**異常時：** 持續紅色（delta > 0.1）→ 新 rule PromQL 有誤；突然上升 → exporter 數據質量差。綠色 ≥ 24h 可 cutover；紅色持續需修復。詳見 [Cutover 決策](./scenarios/shadow-monitoring-cutover.md)。

**相關文件：** 參見 [Shadow Monitoring Cutover 決策準則](./scenarios/shadow-monitoring-cutover.md)。

---

### Template Variables 配置

若需修改變數定義（例如新增 Tenant 或變更 metric 名稱），點擊 Dashboard 左上角 ⚙️ (Settings) → **Variables**。

| 變數 | 類型 | 用途 |
|------|------|------|
| `tenant` | Query (multi-select) | 從 `{migration_status="shadow"}` 標籤動態提取 Tenant 列表 |
| `old_metric` | Textbox | 手動輸入舊 metric 名稱 |
| `new_metric` | Textbox | 手動輸入新 metric 名稱 |
| `DS_PROMETHEUS` | Datasource (Prometheus) | Prometheus 資料來源 |

---

### 使用技巧

1. **多租戶對比：** 在 Tenant 變數選擇多個值，可同時看 multiple tenant 的收斂進度。

2. **時間範圍：** 預設為 `now-7d`（過去 7 天），可調整為更長範圍以檢視整個 shadow 期間的趨勢。

3. **刷新頻率：** 右上角可設定自動刷新（預設不刷新）。推薦在 shadow 期間設為 30s 或 1m，便於即時監控。

4. **儲存檢查點：** 若需記錄 cutover 前夕的收斂狀態，可截圖或點擊右上角 Dashboard menu → **Share** → 複製 URL。

---

## Dashboard 3: Fleet Threshold Distribution

> **檔案：** `k8s/03-monitoring/fleet-threshold-distribution.json` · **uid：** `fleet-threshold-distribution` · **來源：** [#655](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/655)（[#659](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/659) last-mile activation epic）

### 動機

threshold-exporter 早已把每個租戶的閾值匯出成可查詢的 series `user_threshold{tenant, metric, component, severity}`（值即閾值本身），但平台一直缺一個「**跨租戶治理視角**」去消費它。本 Dashboard 把「告警代管」升級為主動的「**平台治理 / SRE 諮詢**」：對某個 `(metric, severity)`，一眼看出哪些租戶設得跟群體共識差很遠——設太嚴（→ alert fatigue）或設太鬆（→ 保護不足）。

> **為什麼以 `(metric, severity)` 為比較單位？** 不同 metric / severity 的閾值尺度天差地別（延遲 ms vs CPU % vs 連線數；warning vs critical）。混在一張圖比較毫無意義 → 三個 template 變數 `$metric` / `$severity` / `$component` 把每次比較鎖在單一尺度。

### 部署

#### 方法 A：Grafana UI 匯入

1. Grafana 左側欄 → **Dashboards** → **New** → **Import**
2. 上傳 JSON 檔：`k8s/03-monitoring/fleet-threshold-distribution.json`
3. 選擇 Prometheus datasource，點擊 **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/fleet-threshold-distribution.json \
  --name grafana-dashboard-fleet-threshold --namespace monitoring
```

### Panel 快速參考

| 區 | Panel | 說明 |
|---|-------|------|
| 頂列 | **Tenants（樣本充足度）/ P50 / P95 / IQR / Tukey fences / Outliers** | 該 `(metric, severity)` 的群體統計快照：租戶樣本充足度（❌/⚠/✓）、中位數、P95、四分位距、離群邊界、離群租戶數（✓ 0／⚠ ≥1）。符號意義見下方無障礙說明 |
| 中列左 | **Threshold value distribution（Histogram）** | 全租戶當前閾值的分布形狀——揭露平均值會藏住的**雙峰**或**長尾**。最高的那根通常是平台預設值 |
| 中列右 | **Fleet quantile band over time（P5/P50/P95）** | 分布隨時間的漂移。band 變寬＝跨租戶分歧擴大；P50 數週緩升＝「**閾值腐敗**」訊號（某租戶事故時調鬆後忘了調回） |
| 底列左 | **All tenants — value & deviation**（Table） | 全租戶當前值 + 與中位數的帶號偏差，依偏差排序——脈絡盤點 |
| 底列右 | **⚠️ Statistical outliers（Table）** | 只列落在 1.5×IQR fence 外的租戶（含 `side=high/low`）——行動清單。健康時為空 |

> **色盲也能判讀（無障礙）：** 頂列「樣本充足度」與「Outliers」不只靠顏色——都配上**符號＋文字**：樣本充足度 `❌ Sparse (<4)`／`⚠ Marginal (4-7)`／`✓ Adequate (>=8)`，Outliers `✓ 0`／`⚠ ≥1`。紅綠色盲使用者也讀得出嚴重度——顏色只是輔助、不是唯一依據。（依 WCAG 1.4.1；`tests/dx/test_fleet_threshold_dashboard.py` 的 a11y golden 鎖住「每個顏色階都有符號」、防日後退化。）

### 離群判讀（業界最佳實踐）

- **用 Tukey 1.5×IQR fences，而非固定「P95 以外」。** 固定 P95 永遠會標出 ~5% 的租戶（即使群體很健康）；Tukey fences（`P75 + 1.5·IQR` / `P25 − 1.5·IQR`）只標**真正**的統計離群值——群體健康時離群表為空。
- **用穩健統計（median / IQR），而非 mean / stddev。** 離群值本身會污染平均值與標準差；中位數與四分位距對離群值不敏感，這正是 fleet governance 場景該用的量。
- **方向刻意不硬編。** `side=high`（值較大）在 rule 為 `metric > threshold` 時代表「較寬鬆 → 保護不足」；但若某 metric 的 rule 是 `<`（如剩餘記憶體、成功率）則方向相反。Dashboard 同時呈現兩尾、不替你假設方向——請對照 rule pack 判讀（tenant-agnostic 紀律：不對個別 metric 寫死語義）。

### ⚠️ 可靠度：Tukey 離群偵測的兩種退化情形

Tukey fences 需要分布**有離散度**才準。有兩種常見情形會讓它失準——此時**離群表只是統計提示、不是定論**，請改看下方的分布圖與偏差表。頂列的 **Tenants 樣本充足度**（❌/⚠/✓）就在預警這件事：

- **退化一：多數租戶同值（mode-heavy，最常見）。** 多數租戶吃平台 default 時，median 區被 default 佔滿 → IQR=0 → fence 塌縮到 median → **所有客製租戶被標離群**（實測：40 個 default + 10 客製 → 標滿 10 個）。此時離群表噪音大，**改用「全租戶 — value & deviation」表**（依偏差量級排序）+ histogram，這兩者對 mode-heavy 不退化，是 robust 主視圖。
- **退化二：小樣本。** 租戶數低時（Tenants 紅/黃）兩個方向都不可靠——可能**漏抓真極端**（N=3 `[50,60,2000]` 標不出 2000）、也可能**誤標瑣碎偏差**（N=4 `[50,50,50,51]` 標 51）。低 N 時信 histogram 與原始值勝過離群旗標。

> 這兩個退化邊界都由 `tests/dx/test_fleet_threshold_dashboard.py` 的 golden 固定（pin known limits），未來若改變行為會是有意識的決定、非靜默漂移。另有一種較穩健的相對偏差法（如 `> k×median`）**暫不實作**——待觸發：若實戰中離群表證實太吵再採用。

### ⚠️ 已知盲點：disabled 閾值不可見

三態中的 **disable** 態（`mysql_connection_usage_percent: "disable"`）在 resolve 時直接 `continue`、**不發任何 `user_threshold` series**（"absent = disabled" 慣例，見 `components/threshold-exporter/app/pkg/config/resolve.go`）。因此**最裸奔的租戶——把告警關掉的那些——在本 Dashboard 上完全不可見**。本圖回答的是「有設閾值的租戶設得合不合理」，不是「誰沒在監控」。後者需另一個訊號（如比對 `count by(tenant)(user_threshold)` 與租戶清單的缺口）。

### 與 Recommender（#656）的銜接

本 Dashboard 是**被動**治理視角——先用分布資料判斷 Day-2 真痛點到底是 fatigue 還是裸奔，再決定後續投資。頂列的 **P50（中位數）** 給出全平台對該閾值的『共識中心』（穩健統計量）；[threshold recommender](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/656) 之後對個別租戶主動建議時靠的也是同類穩健百分位，但**取的資料不同**——recommender 算的是該租戶**觀測指標**的歷史 P50/P95/P99，本圖算的是**全租戶已設閾值**的分布。兩者互補：本圖的離群表正是 recommender「建議縮緊／放寬至 ~X」推播的人工先導版。

---

## Dashboard 4: Federation Revocation Reconciler

> **檔案：** `k8s/03-monitoring/federation-revocation-dashboard.json` · **uid：** `federation-revocation` · **來源：** [#1002](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1002)（[ADR-406](./adr/406-detecting-a-silently-undone-federation-token-revocation.md) §偵測主體 / [#924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/924)）

### 動機

[ADR-406](./adr/406-detecting-a-silently-undone-federation-token-revocation.md) 的 federation-reconciler（`_federation_revocation_reconciler.py`）週期性對帳撤銷事件日誌與 live 撤銷集，偵測 **un-revoke**（有寫入權的攻擊者把未過期的撤銷偷偷刪掉），並用 `/metrics`（job=`federation-reconciler`, port 9099）暴露十一個**平台全域、零 label** 指標。這些指標先前只有告警在消費、沒有運維視圖。本 Dashboard 就是那個「**現場視圖**」——把 [runbook](internal/federation-revocation-reconciler-runbook.md) 的五個 chaos 驗證場景排成一頁，panel 閾值**與七個平台告警 1:1 對齊**（見下方對照），讓 Dashboard 與 pager 對「什麼叫壞」有一致定義。

> **為何沒有 `$tenant` 變數？** 十一個指標都是平台全域、無 tenant label（un-revoke 偵測是平台級控制，非 per-tenant）——因此本 Dashboard 不需要、也沒有租戶下拉選單。

### 部署

#### 方法 A：Grafana UI 匯入

1. Grafana 左側欄 → **Dashboards** → **New** → **Import**
2. 上傳 JSON 檔：`k8s/03-monitoring/federation-revocation-dashboard.json`
3. 選擇 Prometheus datasource，點擊 **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/federation-revocation-dashboard.json \
  --name grafana-dashboard-federation-revocation --namespace monitoring
```

#### 方法 C：內建（隨 Grafana 一起部署）

本 Dashboard 已**烘焙進出廠 Grafana**：JSON 同時嵌在 `k8s/03-monitoring/configmap-grafana.yaml`（data key `federation-revocation-dashboard.json`）並由 `deployment-grafana.yaml` 掛載至 provisioning 目錄，隨平台 apply 自動出現、免手動匯入。standalone 檔為 SOT，嵌入副本由 `tests/dx/test_federation_revocation_dashboard.py` 的 drift-guard 鎖住兩份一致。

### Panel 快速參考

| 區 | Panel | PromQL（要點） | 正常 | 異常 |
|---|-------|---------------|------|------|
| 頂列 | **Tamper status** | `federation_revocation_tamper_suspected` | ✓ Clean (0)＝乾淨，但**僅在 Reconciler freshness 為綠時**才是即時 all-clear；fail-closed/stale 時保留舊值，需與 freshness 並讀 | 🔴 Tamper (>0)＝疑似 un-revoke |
| 頂列 | **Reconciler freshness** | `time() - ..._last_reconcile_timestamp_seconds` | ✓ Fresh (<1800s) | 🔴 Stale (≥1800s)＝偵測瞎了 |
| 頂列 | **Evidence channel** | `federation_revocation_channel_up` | ✓ Evidence flowing (1)＝通道活著，此時 Tamper status 的乾淨才有意義 | 🔴 Channel dead (0)＝證據路徑斷、偵測對著空 feed 報 all-clear |
| 頂列 | **Gateway fail-open** | `federation_gateway_revocation_load_errors` | ✓ OK (0) | 🟡 Fail-open (>0)＝讀不到撤銷清單、沿用前一份：此後的撤銷不生效；冷啟動的 worker 不執行任何撤銷 |
| 頂列 | **Coverage integrity** | `federation_revocation_events_dropped` | ✓ Intact (0) | 🟡 Schema drift (>0)＝覆蓋被侵蝕 |
| 第二列 | **Revoked-set contract — file** | `federation_revocation_live_set_rejected_lines` | ✓ Conforming (0) | 🔴 Set not loading (>0)＝gateway 拒載整份撤銷集，**此後發出的撤銷都沒生效**；Tamper status **不會**顯示它（那比對的是檔案，檔案裡有新撤銷） |
| 第二列 | **Revoked-set reload — gateway** | `federation_gateway_revoked_set_reload_rejected` | ✓ Loading (0) | 🔴 Reload refused (>0)＝gateway 自己記錄的拒載；⛔ **冷啟動**：pod 首次載入就撞到＝該 worker 完全沒有撤銷集（fail-open 姿態）。與左邊那格觀測**不同平面**（兩端讀的是同一 ConfigMap 的不同 kubelet 投影），任一格可單獨非零 |
| 第二列 | **Revoked-set — MISSING** | `federation_gateway_revoked_set_missing` | ✓ Present (0) | 🔴 Absent — file gone (>0)＝檔案**不見了**。gateway 當下擋什麼依 `revokedSet.onMissing`（[#996](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/996)）：預設 `keep` 下曾載入過的 worker 沿用最後一份撤銷集（與左邊兩格同為「凍結在舊集合」）；從沒載入過的 worker（pod 啟動時檔案就不在）或 `allow` 則**手上什麼都沒有**，每個已撤銷 token 都被放行至 TTL；`deny` 下那種 worker 對請求回 503。gateway 的 warn 後半句寫出是哪一種。成因＝ADR-406 §相鄰破口 點名的刪／卸載 projected key，或 namespace 錯配（[#1313](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1313)：ConfigMap 是 namespace-scoped，volume 只解析得到 gateway **自己 namespace** 的那個）。⚠️ **[#1316](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1316) 起有兩個產生者**：Envoy 容器（請求路徑觸發，閒置的 gateway 永遠不報）與 `federation-store-preflight` init container（**每次 pod 啟動發一次**，訊息直接寫出要修的 namespace）。preflight 那一列是單發樣本 ⇒ 本格與告警都可能在掛載仍然錯的情況下回落到 0 |
| Row 1 | **Reconciler staleness / error rate / events checked** | staleness（含 1800 線）、`rate(...reconcile_errors_total[5m])`、`..._events_checked` | staleness 鋸齒近 0、error rate 平 0 | staleness 攀升＋error rate >0＝fail-closed |
| Row 2 | **Events dropped / erosion ratio** | `..._events_dropped`、`dropped / clamp_min(checked + dropped, 1)` | 皆 0 | >0＝schema-drift；ratio 用 `clamp_min` 防 0/0=NaN |
| Row 3 | **Gateway read failures** | `federation_gateway_revocation_load_errors`（含 >0 線） | 平 0 | >0＝讀不到撤銷清單（沿用前一份）；近 `for:2m` 邊界震盪＝拍頻 |
| Row 4 | **Suspected un-revokes（headline）** | `federation_revocation_tamper_suspected`（大圖，含 >0 線） | 平 0 | **任何**一次 >0＝critical 安全事件（#1238 起鎖存，不需持續） |
| Row 5 | **Heartbeat canary — 30m window liveness** | `..._channel_up`（0/1）＋ `..._heartbeats_seen` | channel_up 平 1、heartbeats_seen 約 5-6 | heartbeats_seen 衰減→0 且 channel_up 落 0＝證據通道斷；**斷崖式歸零**多半是 producer 事件改名或 Vector selector 改動 |

> **色盲也能判讀（無障礙）：** 九個 stat panel（頂列五個 + 第二列 #1235 兩個與 #1236 一個 + erosion ratio）都不只靠顏色——每個顏色階都配**符號＋文字**（✓／🔴／🟡）。依 WCAG 1.4.1；`tests/dx/test_federation_revocation_dashboard.py` 的 a11y golden 鎖住「每個顏色階都有符號」防退化。

### Chaos-5 場景對照

本 Dashboard 是 [runbook](internal/federation-revocation-reconciler-runbook.md)「上線前 chaos 驗證」五場景的現場視圖：

| 場景 | 主看指標 | 健康 | 異常 |
|------|---------|------|------|
| **fail-open** | `gateway_revocation_load_errors` | 0 | >0（`for:2m` 觸發）|
| **fail-closed** | `reconcile_errors_total`↑ 且 `last_reconcile_timestamp` 停滯 | staleness≈0 | staleness >1800 |
| **schema-drift** | `events_dropped`（+ erosion ratio） | 0 | >0（可見、非靜默）|
| **拍頻（beat-frequency）** | `gateway_load_errors` 在 `for:2m` 邊界的震盪 | 不 flap | 邊界反覆進出 firing → 調 `for:` 或 interval |
| **證據通道斷裂**（[#1234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1234)） | `channel_up` ＋ `heartbeats_seen` | 1 / 約 5-6 | 0 / 0（`for:15m` 觸發）＝偵測面**沒有輸入**；⛔ 反向也要驗：擋 VictoriaLogs egress 時 `channel_up` 須**保留前值**、只觸發 `ReconcileStale` |

### 與告警的對齊

panel 閾值照 [rule-pack-platform.yaml](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/rule-pack-platform.yaml)（平台 pack 來源；部署副本 `configmap-rules-platform.yaml` 由它生成）裡的撤銷告警（`FederationRevocation*`／`FederationGateway*Revo*`）畫；兩邊沒有測試比對，門檻、`for`、severity 以規則檔為準。⛔ 這幾條的差別在**執行面手上還有什麼**：`FederationGatewayRevocationLoadFailure`（讀不到）與 `FederationRevocationLiveSetRejected`、`FederationGatewayRevokedSetReloadRejected`（讀到了但被拒絕）姿態相同——都沿用前一份撤銷集，沒有多放行任何東西，但**此後發出的撤銷都沒生效**（拒絕那一對 `for:10m` ＝一個 reconcile 週期 300s 再加等量餘裕；此條件是持久性的，窗開長不花成本）。例外是冷啟動：worker 首次載入就失敗時沒有前一份可沿用，執行的是空集合。`FederationGatewayRevokedSetMissing` 則是唯一會把執行面**清空**的那條：檔案不見了，每個已撤銷 token 都被放行至 TTL——所以是 critical 而非 `LoadFailure` 的 warning，因為曝險是**進行中**而非**凍結**（#1236）。IR 步驟見 [runbook](internal/federation-revocation-reconciler-runbook.md)。

⛔ **#1238 之後，「panel 與 pager 同一數值」只剩門檻相同，觸發語意不再相同——看板綠而 pager 紅是預期行為，不是矛盾。** `TamperSuspected` / `RevokedSetReloadRejected` / `RevokedSetMissing` 三條已改為**鎖存**（`max_over_time(...[1h]) > 0`）：panel 畫的是**原始 gauge＝此刻狀態**，會在下一輪對帳（300s）就回到 0；告警畫的是**過去 1 小時內是否曾經非零**，因此最多會在 gauge 歸零後續燒約 1 小時。上表那三條的 `for:` 也不再是過濾器（鎖存之下單一取樣即滿足），只是延遲。**值班時看板全綠不足以判定 pager 是誤報**——請改看告警本身的 `ACTIVE SINCE` 與 runbook 對應章節。原因（三個 gauge 都每輪重算，有界事件撐不到自己的 `for:`）見 [ADR-406 §鎖存告警](adr/406-detecting-a-silently-undone-federation-token-revocation.md)。

---

## Dashboard 5: Federation Audit — Tenant Federation

> **檔案：** `k8s/03-monitoring/federation-audit-dashboard.json` · **uid：** `federation-audit` · **來源：** [#511](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/511)（[ADR-404](./adr/404-tenants-pull-their-own-metrics-back.md) 聯邦資料面稽核）

### 動機

租戶聯邦（[ADR-404](./adr/404-tenants-pull-their-own-metrics-back.md)）資料面的稽核視圖。全部 panel 都從**同一個** counter 導出：`tenant_federation_requests_total{tenant, status}`，由 `helm/federation-gateway` 的 audit-metrics sidecar（Vector）從 Envoy audit access log 產生。status enum 六值全 dashboard 固定配色（`ok` 綠／`client_aborted` 藍／`rate_limited` 黃／`auth_failed` 橘／`bad_request` 淺橘／`backend_error` 紅），各 panel 間可直接互相對照。無 template 變數；時間範圍預設 `now-6h`。

### 部署

#### 方法 A：Grafana UI 匯入

1. Grafana 左側欄 → **Dashboards** → **New** → **Import**
2. 上傳 JSON 檔：`k8s/03-monitoring/federation-audit-dashboard.json`
3. 選擇 Prometheus datasource，點擊 **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/federation-audit-dashboard.json \
  --name grafana-dashboard-federation-audit --namespace monitoring
```

### Panel 快速參考

| 區 | Panel | PromQL（要點） | 判讀 |
|---|-------|---------------|------|
| 頂列 | **Federation Requests /s (5m)**（Stat） | `sum(rate(tenant_federation_requests_total[5m]))` | 全租戶聯邦請求總速率 |
| 頂列 | **Rejection Rate (5m)**（Stat） | 被拒三狀態（`rate_limited\|auth_failed\|bad_request`）速率 ÷ 總速率（`clamp_min` 防除零） | 平台拒絕率，**刻意排除 `client_aborted`**（client 自行取消查詢不算平台拒絕）與 `backend_error`（平台故障，看 Backend Errors）；被拒狀態與 `FederationRejectionRateAnomaly` 告警相同（有測試比對），但告警逐租戶、看 10m；黃 ≥20%、紅 ≥50% |
| 頂列 | **Active Federation Tenants**（Stat） | `count(count by(tenant) (tenant_federation_requests_total)) or vector(0)` | 送過至少一次聯邦請求的獨立租戶數 |
| 頂列 | **Backend Errors /s (5m)**（Stat） | `sum(rate(...{status="backend_error"}[5m]))` | 儲存後端 5xx——**平台故障、非租戶被拒**；紅 ≥0.05 req/s |
| Row 1 | **Request Rate by Status**（TimeSeries, stacked） | `sum by(status) (rate(...[5m]))` | 依 status enum 疊圖看流量組成 |
| Row 1 | **Requests by Status (1h)**（PieChart, donut） | `sum by(status) (increase(...[1h]))` | 近 1 小時各 status 佔比 |
| Row 2 | **3-Layer Rejection Rate**（TimeSeries） | 三條線：`status="rate_limited"`／`status=~"auth_failed\|bad_request"`／`status="backend_error"` | 拒絕發生在哪一層（ADR-404 防禦分層）：gateway 限流（429）→ auth／請求拒絕（4xx）→ 儲存後端錯誤（5xx） |
| Row 2 | **Requests per Tenant (5m rate)**（BarChart, horizontal） | `sum by(tenant) (rate(...[5m]))` | 盯單一租戶壟斷 gateway |
| Row 3 | **Per-Tenant Request Breakdown**（Table, 分頁） | `sum by(tenant, status) (rate(...[10m]))`（instant） | 每租戶 × status 一列的明細表 |

---

## Dashboard 6: Tenant Log Query — Federation

> **檔案：** `k8s/03-monitoring/tenant-log-query-dashboard.json` · **uid：** `tenant-log-query` · **來源：** [#609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/609)（[ADR-405](./adr/405-tenants-query-their-own-logs-on-the-platform.md) 租戶日誌查詢面）

### 動機

租戶日誌查詢面（[ADR-405](./adr/405-tenants-query-their-own-logs-on-the-platform.md)；federation-gateway 跑 **victorialogs mode** 時）的觀測視圖。兩個資料源 metric 皆由 `helm/federation-gateway` 的 audit-metrics sidecar（Vector）從 Envoy audit access log 產生：

- `tenant_log_query_requests_total{account_id, project_id, status}`（counter）——查詢量與結果
- `tenant_log_query_duration_ms`（histogram）——查詢延遲

租戶軸是 `account_id`（**已驗證的 VictoriaLogs partition key**，≥1000）；`project_id` 在目前的平台運維投影下恆為 0（明細表已將其隱藏）。無 template 變數；時間範圍預設 `now-6h`。

### 部署

#### 方法 A：Grafana UI 匯入

1. Grafana 左側欄 → **Dashboards** → **New** → **Import**
2. 上傳 JSON 檔：`k8s/03-monitoring/tenant-log-query-dashboard.json`
3. 選擇 Prometheus datasource，點擊 **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/tenant-log-query-dashboard.json \
  --name grafana-dashboard-tenant-log-query --namespace monitoring
```

### Panel 快速參考

| 區 | Panel | PromQL（要點） | 判讀 |
|---|-------|---------------|------|
| 頂列 | **Log Queries /s (5m)**（Stat） | `sum(rate(tenant_log_query_requests_total[5m]))` | 全 account 分區的查詢總速率 |
| 頂列 | **Rejection Rate (5m)**（Stat） | 被拒三狀態（`rate_limited\|auth_failed\|bad_request`）速率 ÷ 總速率（`clamp_min` 防除零） | **刻意排除 `client_aborted`**（Grafana／LogsQL UI 自行取消查詢不算平台拒絕）與 `backend_error`（平台故障）；被拒狀態與 `TenantLogQueryRejectionRateAnomaly` 告警相同（有測試比對），但告警逐租戶、看 10m；黃 ≥20%、紅 ≥50% |
| 頂列 | **Active Log-Query Tenants**（Stat） | `count(sum by(account_id) (rate(...[5m])) > 0) or vector(0)` | **近 5m 視窗內活躍**（rate > 0）的 account 分區數——視窗活躍、非 all-time 累計 |
| 頂列 | **Query Latency P95 (5m)**（Stat） | `histogram_quantile(0.95, sum by(le) (rate(tenant_log_query_duration_ms_bucket[5m])))` | 全租戶查詢延遲 P95。上界受 VictoriaLogs `-search.maxQueryDuration=25s`（小於 gateway route 30s）拘束——**P95 逼近 25s＝查詢正撞上儲存端 abort 天花板**；黃 ≥5s、紅 ≥20s |
| Row 1 | **Request Rate by Status**（TimeSeries, stacked） | `sum by(status) (rate(...[5m]))` | 依 status enum 疊圖（配色同 Dashboard 5） |
| Row 1 | **Query Latency Heatmap (duration_ms)**（Heatmap） | `sum by(le) (rate(..._bucket[5m]))`（`format: heatmap`） | 延遲分布隨時間的演變；**`le` 保留在 grouping 內**——被 `sum` 剝掉的話 heatmap／`histogram_quantile` 直接壞（PromQL topology-label 陷阱） |
| Row 2 | **Queries per Tenant (5m rate)**（BarChart, horizontal） | `sum by(account_id) (rate(...[5m]))` | 盯單一租戶壟斷 log-query gateway |
| Row 2 | **Per-Tenant Query Latency P95 (5m)**（BarChart, horizontal） | `histogram_quantile(0.95, sum by(account_id, le) (rate(..._bucket[5m])))` | 每 account 的 P95；`le` 必須與 `account_id` 一起 group、bucket 才會按租戶正確聚合 |
| Row 3 | **Per-Tenant Query Breakdown**（Table, 分頁） | `sum by(account_id, status) (rate(...[10m]))`（instant） | 每 account × status 一列的明細表 |

---

## 常見問題與排查

### 通用診斷步驟

```bash
# 1. Prometheus 連接
curl -sf http://localhost:9090/-/healthy

# 2. 指標存在性
curl -s 'http://localhost:9090/api/v1/query?query=user_threshold' | jq '.data.result | length'

# 3. Grafana datasource（UI: Configuration → Data sources → Prometheus → Test）
```

### 常見症狀

| 症狀 | 排查方向 |
|------|----------|
| Panel 顯示 "No Data" | 確認 Prometheus datasource 連接 + 指標存在 + 時間範圍覆蓋 |
| Tenant 資料突然消失 | 檢查 tenant config + reload 日誌 + scrape 狀態 |
| Cardinality 告警 (>500) | `kubectl logs` 搜尋 truncate → 停用不必要 custom rule |
| Shadow 兩條線無法重合 | 比較舊新 PromQL 邏輯 + label 結構 + 聚合函數差異 |
| Dashboard 刷新遲鈍 | 檢查 Prometheus 查詢性能 (`-w '%{time_total}'`) + Grafana 日誌 |

---

## 整合與擴展

### 與其他 Dashboard 的連結

- **Dynamic Alerting Overview** 頁面的左上角有連結指向關鍵文件（Troubleshooting、Architecture）
- **Shadow Monitoring Dashboard** 的 Panel 標題包含文件超連結（點擊 Panel 標題可跳轉相關 SOP）

---

## 維護與生命週期

### 定期檢查

- **每週：** 檢查 Cardinality (Panel 9) 是否接近上限
- **每月：** 確認 Active Tenants (Panel 1) 與預期相符
- **計畫維護期間：** 監控 Silent / Maintenance Mode Panels 確保靜音生效

### 升級 Dashboard

當 Platform 版本升級時，可能會新增或修改 Panel。比較新舊 JSON 檔案後更新 ConfigMap：

```bash
diff -u k8s/03-monitoring/dynamic-alerting-overview.json.old \
          k8s/03-monitoring/dynamic-alerting-overview.json

kubectl create configmap grafana-dashboard-overview \
  --from-file=dynamic-alerting-overview.json=k8s/03-monitoring/dynamic-alerting-overview.json \
  -n monitoring --dry-run=client -o yaml | kubectl apply -f -
```

### 移除 Shadow Dashboard

Cutover 完成後（所有 Tenant 的舊 rule 已移除），可刪除 Shadow Monitoring Dashboard：

```bash
# 在 Grafana UI：Dashboards → Shadow Monitoring Progress → 右上角 menu → Delete

# 或透過 ConfigMap：
kubectl delete configmap grafana-dashboard-shadow -n monitoring
```

---

## API Endpoint Health Monitoring

除了上述 Dashboard 之外，建議搭配 **Blackbox Exporter** 監控 threshold-exporter 的 API 端點可用性，確保告警管線的基礎健康。

### 監控目標

| 端點 | 用途 | 預期回應 | 建議頻率 |
|------|------|---------|---------|
| `/health` | Liveness 探針 | HTTP 200 | 15s |
| `/ready` | Readiness 探針（含 config 載入狀態） | HTTP 200 | 15s |
| `/metrics` | Prometheus 指標端點 | HTTP 200 + 含 `user_threshold` | 30s |
| `/api/v1/config` | 執行時配置 API | HTTP 200 + text/plain | 60s |

### Blackbox Exporter 配置

```yaml
# blackbox.yml
modules:
  http_threshold_exporter:
    prober: http
    timeout: 5s
    http:
      valid_http_versions: ["HTTP/1.1", "HTTP/2.0"]
      valid_status_codes: [200]
      method: GET
      fail_if_body_not_matches_regexp:
        - "user_threshold"   # /metrics 端點應包含此指標
```

```yaml
# prometheus.yml — scrape_configs 片段
- job_name: "blackbox-threshold-exporter"
  metrics_path: /probe
  params:
    module: [http_threshold_exporter]
  static_configs:
    - targets:
        - "http://threshold-exporter:8080/health"
        - "http://threshold-exporter:8080/ready"
        - "http://threshold-exporter:8080/metrics"
  relabel_configs:
    - source_labels: [__address__]
      target_label: __param_target
    - source_labels: [__param_target]
      target_label: instance
    - target_label: __address__
      replacement: blackbox-exporter:9115
```

### 建議 Alert Rule

```yaml
# rule-packs/platform-health.yml（可選擴充）
- alert: ThresholdExporterEndpointDown
  expr: probe_success{job="blackbox-threshold-exporter"} == 0
  for: 2m
  labels:
    severity: critical
  annotations:
    summary: "threshold-exporter 端點 {{ $labels.instance }} 無回應"
    description: "Blackbox probe 連續 2 分鐘失敗，可能影響告警管線。"
```

### Grafana Panel 建議

在 Platform Overview Dashboard 新增一行（Row: API Health），包含以下 panel：

| Panel | 查詢 | 視覺化 |
|-------|------|--------|
| Endpoint Status | `probe_success{job="blackbox-threshold-exporter"}` | Stat（綠/紅） |
| Response Latency | `probe_duration_seconds{job="blackbox-threshold-exporter"}` | Time series |
| SSL Cert Expiry | `probe_ssl_earliest_cert_expiry - time()` | Stat（天數） |
| Uptime (24h) | `avg_over_time(probe_success{...}[24h]) * 100` | Gauge（百分比） |

---

## 相關資源

| 資源 | 用途 |
|------|------|
| [Architecture & Design](./architecture-and-design.md) | Platform 整體設計與核心概念 |
| [Troubleshooting](./troubleshooting.md) | 常見問題與排查方法 |
| [Shadow Monitoring SOP](./shadow-monitoring-sop.md) | Shadow Monitoring 完整操作指南 |
| [Shadow Monitoring Cutover](./scenarios/shadow-monitoring-cutover.md) | Cutover 決策準則與自動化工具 |
| [API Endpoints](./api/README.md) | threshold-exporter API 端點參考 |
| [Prometheus Targets](http://localhost:9090/targets) | 實時 scrape 狀態監控 |
| [Prometheus Rules](http://localhost:9090/rules) | Recording rule 和 alert rule 列表 |

---

**版本：** | **最後更新：** 2026-07-05
