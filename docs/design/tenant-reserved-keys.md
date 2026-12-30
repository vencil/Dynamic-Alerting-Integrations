---
title: "租戶設定鍵：靜默、維護、去重與其他"
tags: [config-driven, silence, maintenance, reference]
audience: [tenant, platform-engineer]
lang: zh
parent: config-driven.md
---
# 租戶設定鍵

> **Language / 語言：** **中文 (Current)** | [English](./tenant-reserved-keys.en.md)

租戶檔裡 `_` 開頭的鍵不是閾值，而是這個租戶的其他設定。寫法的細節以 [`tenant-config.schema.json`](../schemas/tenant-config.schema.json) 為準；閾值見[閾值怎麼寫](thresholds.md)。

## 全部的鍵

<!-- BEGIN GENERATED reserved keys: scripts/tools/dx/sync_schema.py --update; DO NOT EDIT -->

租戶可以寫的鍵：

| 鍵 | 用途 | 可以放進 profile |
|---|---|---|
| `_custom_alerts` | 租戶自己的告警。見[自訂告警規格](custom-alerts.md) | 可以 |
| `_expected_exporters` | 這個租戶有哪些 exporter；消失時會告警。見[宣告有哪些 exporter](#宣告有哪些-exporter) | 可以 |
| `_log_projection` | 是否把這個租戶的平台日誌複製到它自己的分區：`enable` 或 `disable`（預設）。見[租戶日誌隔離](tenant-log-isolation.md) | 可以 |
| `_metadata` | 負責人、等級、runbook 網址、環境等資料。見[租戶資料](#租戶資料) | 可以 |
| `_partition_owners` | 把共用資料庫的 tablespace 交給別的租戶。見[共用資料庫分區移轉](shared-database-partitions.md) | 不行 |
| `_profile` | 套用一組共用的閾值。見[Profile 展開](conf-d-inheritance.md#profile-展開) | 不行 |
| `_routing` | 通知送給誰、多久送一次。見[通知路由與收件者](../integration/notification-routing.md) | 不行 |
| `_routing_migrated` | 從舊規則遷移來的告警要不要通知：`shadow`（預設，不通知）或 `active` | 不行 |
| `_routing_profile` | 套用一組共用的通知設定。見[ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.md) | 不行 |
| `_severity_dedup` | critical 響起時，不再通知同一指標的 warning。見[嚴重度去重](#嚴重度去重) | 不行 |
| `_silent_mode` | 暫停通知，告警照響、照留紀錄。見[靜默](#靜默不通知但留紀錄) | 可以 |
| `_state_<filter>` | 開關一個狀態篩選；最常用的是 `_state_maintenance`（維護）。見[維護](#維護告警不觸發) | 可以 |

只有平台能寫的鍵（根目錄 `_defaults.yaml` 的最上層）：

| 鍵 | 用途 |
|---|---|
| `_policies` | 用規則檢查租戶設定，由 `da-tools evaluate-policy` 執行 |
| `_routing_defaults` | 沒寫 `_routing` 的租戶用的通知設定；子目錄的 `_defaults.yaml` 也可以寫 |
| `_routing_enforced` | 租戶關不掉的平台通知。見[平台強制通知](../integration/notification-routing.md#平台強制通知) |

<!-- END GENERATED reserved keys -->

不在表上的 `_` 鍵沒有作用，檢查會擋下。這些鍵都不能像閾值那樣依時段寫（`overrides:`）。

## 靜默還是維護

| | 告警 | 歷史紀錄 | 通知 | 什麼時候用 |
|---|---|---|---|---|
| 靜默 `_silent_mode` | 照響 | 有 | 不送 | 已經知道、不想再被通知，但想保留紀錄 |
| 維護 `_state_maintenance` | 大多不響，[少數照響](#維護告警不觸發) | 沒響的就沒有 | 只送照響的 | 計畫性作業，這段時間的告警大多沒有意義 |

不改 YAML 也可以在 Portal 的租戶管理器開始與結束，見[租戶指南](../getting-started/for-tenants.md)。

### 靜默：不通知但留紀錄

```yaml
tenants:
  shop:
    _silent_mode:
      target: "warning"
      expires: "2099-01-31T00:00:00Z"
      reason: "已知問題，等下週升級"
```

- `target` 是 `warning`、`critical` 或 `all`；關掉寫 `disable`。不需要期限時可以只寫一個字，例如 `_silent_mode: "all"`。
- 對整個租戶生效，不分叢集。
- 平台自己的告警不受影響。
- 只想靜音一條自訂告警，見[自訂告警規格](custom-alerts.md)。

### 維護：告警不觸發

一次性的維護：

```yaml
tenants:
  shop:
    _state_maintenance:
      enabled: true
      expires: "2099-01-31T06:00:00Z"
      reason: "資料庫升級"
```

每週固定時段，時間是 **UTC**，跨午夜的時段算在開始那天：

```yaml
tenants:
  shop:
    _state_maintenance:
      recurring:
        - weekdays: [sun]
          window: "02:00-06:00"
          reason: "每週更新"
```

- **不是每條告警都會停。** 整座叢集停擺、exporter 整個消失這類告警照常觸發，因為作業超出預期時你需要知道。每條告警在維護期間會不會響，見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)的「維護期間」欄，理由見 [ADR-107](../adr/107-alerts-during-planned-maintenance-and-operations.md)。
- 根目錄 `_defaults.yaml` 的 `state_filters:` 要有 `maintenance`，否則這個鍵沒有作用。`da-tools init` 產生的設定已經有；自己準備的要加上：

  ```yaml
  state_filters:
    maintenance: {reasons: [], severity: "info", default_state: "disable"}
  ```

各種寫法的結果：

| 寫法 | 結果 |
|---|---|
| `"enable"`，或 `enabled: true` | 開啟；有 `expires` 就到那時為止 |
| 只寫 `expires` | 開啟到那時為止 |
| 只寫 `recurring` | 只在每個時段內開啟 |
| `enabled: true` 或 `expires`，加上 `recurring` | 兩者各自生效，`expires` 不限制每週時段 |
| `"disable"`，或 `enabled: false` | 關閉，每週時段也不開 |

`enabled` 只收 `true`／`false`，不加引號；也可以改寫成 `target: "enable"`。

### 到期與寫錯

- `expires` 要寫完整的日期、時間與時區，例如 `2099-01-31T06:00:00Z`。到期後自動恢復，並發一次 `TenantConfigEvent` 告警提醒你刪掉設定。
- ⚠️ 讀不懂的值**不會**開啟靜默或維護，告警照常通知。開始作業前，用 `da-tools diagnose` 確認目前的狀態。

## 嚴重度去重

同一個指標的 warning 與 critical 同時響時，預設只通知 critical。兩條告警都會留在 Prometheus 的紀錄裡，差別只在通知。

兩種都想收到時關掉它：

```yaml
tenants:
  shop:
    _severity_dedup: "disable"
```

- 比對的是租戶、叢集（`da_cluster`）與告警上的 `metric_group`。一個叢集的 critical 不會壓下另一個叢集的 warning。
- 自己寫的規則要去重時，讓成對的 warning 與 critical 帶相同的 `metric_group`，而且不要和規則包已經用的名稱相同。沒有 `metric_group` 的告警不參與。
- 負責去重的是路由產生器寫進 Alertmanager 的抑制規則，所以改了設定要重新產生 Alertmanager 設定才生效。不要自己把那兩條規則寫進基底設定，產生器會拒絕。

規則的內容與設計理由見 [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)。

## 租戶資料

```yaml
tenants:
  shop:
    _metadata:
      owner: "shop-dba"
      tier: "tier-1"
      runbook_url: "https://wiki.example.com/{{tenant}}"
      environment: "production"
      domain: "retail"
```

| 欄位 | 用在哪 |
|---|---|
| `owner`、`tier`、`runbook_url` | 帶進這個租戶的每一則告警；`runbook_url` 可以用 `{{tenant}}` |
| `environment`、`domain` | tenant-api 依它限制誰能看、誰能改這個租戶 |
| `region`、`tags`、`groups` | 搜尋與分組 |

⚠️ 一定要寫成上面這種多行的鍵值。寫成一個字串、或任何一個欄位的型別不對時，整份 `_metadata` 都不會生效。

## 宣告有哪些 exporter

```yaml
tenants:
  shop:
    _expected_exporters: [mariadb, redis]
```

宣告後，那一種 exporter 整個消失時會發 `TenantExporterAbsent`。沒宣告就不會，只有在 exporter 還在時提醒你補上（`TenantExporterUndeclared`；`jvm` 例外，不提醒）。

- 可用的名稱見 [`tenant-config.schema.json`](../schemas/tenant-config.schema.json) 的 `exporterKind`。
- 租戶跑在多個叢集、要每個叢集都有時，寫成 `種類@叢集`：`[mariadb@east, mariadb@west]`。叢集名稱是該叢集 Prometheus 的 `da_cluster`：1–63 個英文字母、數字、`.`、`_` 或 `-`，頭尾要是字母或數字，大小寫有別。只寫種類時，任一個叢集有回應就算存在。同一種不能兩種寫法並用。
- 平台在根目錄 `_defaults.yaml` 用 `clusters:` 列出叢集時（例如 `clusters: [east, west]`），da-guard 會擋下清單外的叢集名稱，tenant-api 拒收這次寫入新加的；檔案裡原本就有、這次沒動的，以及從 profile 或平台檔來的，tenant-api 只提醒。平台要先把新叢集加進清單，租戶才能宣告。⚠️ 平台沒列清單時，打錯的名稱不會被擋下，會變成那個叢集的缺席告警。使用條件見[多叢集同租戶規格](multi-cluster-tenants.md)。
- ⚠️ 清單裡有任何一項寫錯，整份清單都不生效。
