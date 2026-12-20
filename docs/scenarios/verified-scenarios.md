---
title: "驗證場景與平台行為 (Verified Scenarios)"
tags: [scenario, testing, maintenance]
audience: [platform-engineer, sre, decision-maker]
version: v2.9.0
lang: zh
---
# 驗證場景與平台行為 (Verified Scenarios)

> **Language / 語言：** **中文（當前）** | [English](./verified-scenarios.en.md)

> **受眾**：Platform Engineer / SRE / 企業決策者——評估「平台在關鍵情境下怎麼運作、且這些行為是否真的被驗證」。
>
> **相關文件**：[架構與設計](../architecture-and-design.md) · [性能基準](../benchmarks.md) · [場景指南導覽](README.md)

這份文件展示平台在關鍵情境下的**行為**，以及每一項行為**實際由哪個自動化機制守著、哪裡還沒有**——給評估者與 SRE 看的成熟度證據。CI 指令與 benchmark 清單屬內部 QA 紀錄（見[覆蓋總覽](#覆蓋總覽)）。

## 維護模式與複合警報

多數 Alert Rules 內建 `unless maintenance` 條件，租戶可透過 state_filter 開啟維護模式；不帶這個條件的告警照常觸發（範圍見 [config-driven §2.7](../design/config-driven.md#27-三態運營模式-operational-modes)）：

```yaml
# _defaults.yaml
state_filters:
  maintenance:
    reasons: []
    severity: "info"
    default_state: "disable"   # 預設關閉

# 租戶啟用維護模式：
tenants:
  db-a:
    _state_maintenance: "enable"  # maintenance: mute 的告警不觸發（不是全部）
```

複合警報 (AND 邏輯) 與多層嚴重度 (Critical 自動降級 Warning) 也已完整實現。

## 核心驗證場景

| 場景 | 平台保證 | 為何重要 |
|------|---------|---------|
| **A — 動態閾值** | 租戶改閾值即時生效、無需重啟 | 自助調整、不必開維運單 |
| **B — 弱環節偵測** | 多節點 / 多指標取「最差值」自動告警 | 一個節點壞掉就抓得到，不被平均稀釋 |
| **C — 三態控制** | 有平台預設的指標可 custom / default / disable（宣告 key 無預設可繼承，只有「填值 / 靜默」兩態） | 精準控制每個告警的開關與閾值 |
| **D — 維護模式** | `_state_maintenance` 開著時，帶 `maintenance: mute` label 的告警不觸發（不是全部，見 [#3309](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3309)），設了 `expires` 就到期自動恢復；`recurring:` 週期窗在窗內同樣開啟維護、擋同一組 `mute` 告警（[#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)） | 計劃性維護不洗版，且不會忘記開回來 |
| **E — 多租戶隔離** | 改租戶 A 的閾值或開關不影響租戶 B（兩個例外見下表 E 列） | 多租戶安全的根本保證 |
| **F — HA 故障切換** | Pod 掛掉服務不中斷、聚合值不翻倍 | 高可用 + 數據正確性 |

### 每項保證由什麼守

這些保證**不是**由單一的 K8s 叢集端到端測試守著，而是拆在各層的測試與 lint 裡（Go 測試在 `components/threshold-exporter/app/`，promtool 規則測試在 `tests/rulepacks/`）：

| 場景 | 守著它的機制 |
|------|-------------|
| **A** | 設定熱重載：`watchloop_test.go`、`config_symlink_reload_test.go`。exporter → Prometheus → rule pack 的觸發鏈（**靜態**設定、不改值）：`try-local/smoke.sh`，每日排程跑；exporter 是 `try-local/docker-compose.yaml` 釘的已發布映像、不是當前樹（rule pack 才是），且只檢查有任一 critical 告警在 firing |
| **B** | 只有「同 pod 多 container 取最大」：`rule-pack-kubernetes-cpu-node-share_test.yaml` 的混合 pod 案例 |
| **C** | `config_resolve_test.go` 的 `TestResolve_ThreeState` |
| **D** | 維護靜音：`rule-pack-mariadb-threads_test.yaml`，以及 `scripts/tools/dx/generate_rulepack_derived.py --check`（每條租戶告警的 maintenance 子句由它的 `maintenance: mute｜page` label 決定：`mute` 告警連同它讀的 recording rule 至少一個標準拼法的子句，手寫規則包的告警本身一定帶一個，recording rule 帶的必須是最後一個運算子、且讀它的告警全是 `mute`（[#5014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5014)）；`page` 告警連同它讀的 recording rule 一個都沒有，非標準拼法一律拒絕；凡是可能選到維護 series 的 selector 都必須在標準子句裡，由 Prometheus 自己的 parser 判定，所以正規式、否定、跳脫或換引號的寫法也擋得住，[#3309](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3309)）；到期恢復：`config_silent_mode_test.go`；多層嚴重度：`config_loaddir_test.go` 的 `TestConfigManager_LoadDir_CriticalSuffix` |
| **E** | 只在設定解析層、且是單一設定的一次解析快照（沒有「改 A 後看 B」）：`TestResolve_ThreeState` 斷言各租戶不同的覆寫值或 `disable` 互不影響；`TestResolveStateFilters_PerTenantDisable` 只涵蓋 state filter 的 `disable`。⚠️ 兩個例外：一份檔案解析失敗時，**那份檔案宣告的租戶**都會被拿掉（同一次載入裡另一份檔也宣告了它的，改歸那份檔、留下），別的檔照常（`config_broken_tenant_file_reload_test.go`）——所以同檔的多個租戶會一起受影響；某份檔案宣告了另一份檔已有的租戶 id，**整次載入被拒**，所有租戶停在前一版設定（`config_mixed_mode_test.go` 的 `TestMixedMode_DuplicateAcrossModes_RejectedAtLoad`） |
| **F** | 聚合不翻倍：lint `scripts/tools/lint/check_ha_threshold_aggregation.py`（所有對 `user_threshold` 的聚合必須用 `max`） |

**缺口（目前沒有自動化覆蓋）**：

- 在 live 叢集改閾值、或施加真實負載後清除，看 alert 翻轉 firing ↔ resolved（A、E 的端到端形態，以及下方〈端到端生命週期〉一節描述的路徑）。
- 同租戶多 pod／多節點取最差值（B 的跨 pod 半邊）。
- Kill Pod 後服務不中斷、PDB 保住至少一個 Pod（F 的故障切換半邊）。
- `MariaDBHighConnections`、`MariaDBSystemBottleneck`（複合警報）、`ContainerImagePullFailure` 沒有觸發測試，列在 `tests/rulepacks/vmalert_coverage_baseline.yaml` 的 `uncovered`。

下面展開其中最關鍵的設計證明，以及端到端生命週期的機制說明。

## 關鍵設計驗證：`max by(tenant)` 防 HA 翻倍

threshold-exporter 以 2 副本 HA 運行，兩個 Pod 各自吐出相同的 `user_threshold{tenant="db-a", metric="connection_usage_percent"} = 70`。Recording rule 用 `max by(tenant)` 聚合，而非 `sum`：

- ✅ `max(70, 70) = 70`（正確）
- ❌ 若用 `sum by(tenant)`：`70 + 70 = 140`（翻倍，錯誤）

Pod 數量怎麼變，`max` 的結果都不變，這是高可用設計選 **`max` 而非 `sum`** 的根據（詳見[架構與設計 §高可用性](../architecture-and-design.md#4-高可用性設計-high-availability)）。

## 端到端生命週期

以下時序圖是**機制說明**：一個真實負載如何透過 recording rule 與 `user_threshold` 比對而觸發告警、清除後又如何自動恢復。⚠️ **沒有自動化測試在 live 叢集上驗證這條 firing → resolved 路徑**（見上方缺口清單）。

要在自己的叢集上手動觀察，入口是：

```bash
make load-composite TENANT=<tenant>   # connections + sysbench OLTP 同時施加
make load-cleanup                     # 刪除 db-* namespace 內的壓測 Job／Pod
```

`TENANT` 必須是 namespace 名稱等於 tenant 名稱的 MariaDB tenant：負載打的是 `mariadb.<tenant>.svc`，而 `load-cleanup` 只掃 `db-` 開頭的 namespace。

兩者之間用 Prometheus（`localhost:9090/alerts`）觀察告警狀態。`for` 只管 pending → firing；清除後，recording rule 與 alert rule 在下一輪 evaluation 看不到超標值即轉 resolved（規則沒有 `keep_firing_for`）。

```mermaid
sequenceDiagram
    participant Op as Operator
    participant LG as Load Generator<br/>(connections + sysbench)
    participant DB as MariaDB<br/>(db-a)
    participant TE as threshold-exporter
    participant PM as Prometheus

    Op->>LG: run_load.sh --type composite
    LG->>DB: 95 idle connections + OLTP (sysbench)
    DB-->>PM: mysql_global_status_threads_connected / max_connections<br/>（連線使用率超過閾值 70%）
    TE-->>PM: user_threshold{component="mysql", metric="connection_usage_percent"} = 70

    Note over PM: 評估 Recording Rule：<br/>tenant:mysql_connection_usage:percent<br/>> tenant:alert_threshold:mysql_connection_usage_percent (70)

    PM->>PM: Alert: MariaDBHighConnections → FIRING

    Op->>LG: run_load.sh --cleanup
    LG->>DB: 刪除壓測 Job／Pod（connections + sysbench）
    DB-->>PM: mysql_global_status_threads_connected / max_connections<br/>（連線使用率回落到閾值 70% 以下）

    Note over PM: tenant:mysql_connection_usage:percent<br/>< tenant:alert_threshold:mysql_connection_usage_percent (70)

    PM->>PM: Alert → RESOLVED（下一輪 evaluation 看不到超標值即轉；for 不影響這一步）
```

## 覆蓋總覽

- **核心場景 A–F** 各由哪個測試或 lint 守、缺口在哪，見上方「每項保證由什麼守」一節。
- **unit / integration 測試**覆蓋各企業功能域：Silent Mode、Severity Dedup、Config-driven Routing、Per-rule Overrides、Cardinality Guard、Schema Validation、Migration Engine、Shadow Monitoring Cutover、Policy-as-Code、Alert Quality Scoring 等。
- **Tier 2 性能 benchmark**（1000–5000 租戶 hot-path 延遲 / 記憶體 / goroutine）為 SLO 與 sharding 決策提供 empirical 依據——數字見[性能基準](../benchmarks.md)。
- CI pipeline 在**每次 PR** 自動執行全套測試。

> 完整測試清單（`make` 指令、Tier 2 benchmark 函式對照、量測方法論）屬內部 QA 紀錄，維護者見 `docs/internal/test-coverage-matrix.md`。

## 互動工具

> 下列工具可直接在 [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/) 中測試：
>
> - [PromQL Tester](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/promql-tester.jsx) — 測試告警規則的 PromQL 運算式
> - [Rule Pack Matrix](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/rule-pack-matrix.jsx) — 查看現有 Rule Pack 的覆蓋範圍
> - [Config Lint](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-lint.jsx) — 驗證進階場景配置

## 相關資源

| 資源 | 相關性 |
|------|--------|
| [場景指南導覽](README.md) | ⭐⭐⭐ |
| [場景：Alert Routing 雙視角通知](alert-routing-split.md) | ⭐⭐ |
| [場景：多叢集聯邦架構](multi-cluster-federation.md) | ⭐⭐ |
| [場景：Shadow Monitoring 全自動切換](shadow-monitoring-cutover.md) | ⭐⭐ |
| [性能分析與基準測試](../benchmarks.md) | ⭐⭐ |
| [BYO Alertmanager 整合指南](../integration/byo-alertmanager-integration.md) | ⭐⭐ |
| [BYO Prometheus 整合指南](../integration/byo-prometheus-integration.md) | ⭐⭐ |
