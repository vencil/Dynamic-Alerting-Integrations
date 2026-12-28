---
title: "自訂告警的常見寫法"
tags: [custom-alerts, alerting, integration]
audience: [tenant, domain-expert, platform-engineer]
version: v2.9.0
lang: zh
---
# 自訂告警的常見寫法

> **Language / 語言：** **中文（當前）** | [English](./custom-alert-patterns.en.md)
>
> 給已經會寫 `_custom_alerts` 的人：遇到狀態碼、多個實例、短暫尖峰或指標消失時怎麼寫。第一次寫請先看[租戶指南](../getting-started/for-tenants.md#加自訂告警不寫-promql)；全部的 recipe 與欄位見 [recipe 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md)。

| 我想… | 看哪裡 |
|---|---|
| 在出現某個錯誤碼時告警 | [錯誤碼與狀態碼](#錯誤碼與狀態碼) |
| 知道有很多實例時，看的是哪一個 | [多個實例時怎麼判斷](#多個實例時怎麼判斷) |
| 濾掉短暫的尖峰，或反過來抓住它 | [短暫的尖峰](#短暫的尖峰) |
| 在 exporter 停掉時也收到通知 | [指標消失](#指標消失) |
| 知道通知送給誰 | [誰會收到](#誰會收到) |

## 錯誤碼與狀態碼

先看代碼放在哪裡。

**代碼在標籤裡（優先用這種）**，例如 `mysql_errno_total{errno="1236"}`，值是累計次數。用 `rate`，最近 5 分鐘內又發生就響：

```yaml
- recipe: rate
  name: semisync_err_1236
  metric: mysql_errno_total
  selectors: {errno: "1236"}
  op: ">"
  window: 5m
  threshold: "0:critical"
```

- 要看好幾個代碼，把 `selectors` 換成 `selectors_re: {errno: "1236|1032|1156"}`，一條就夠。
- ⚠️ 不要用 `threshold` 比 `> 0`。累計次數不會歸零，告警會一直響到 exporter 重啟。
- 有些 exporter 在第一次出錯時才建立那條序列，這種情況要到第二次出錯才會響。

**代碼就是值**，例如 `mysql_semisync_master_last_errno` 的值是 1236。用 `threshold` 的 `==`：

```yaml
- recipe: threshold
  name: semisync_errno_1236
  metric: mysql_semisync_master_last_errno
  op: "=="
  window: 5m
  threshold: "1236:critical"
```

- 任何一個實例等於這個代碼就響。
- 一條只能比一個代碼，每條都算進租戶的數量上限。代碼多時，請平台團隊在抓取設定用 `metric_relabel_configs` 把值轉成標籤。
- 有些 exporter 會一直保留最後一次的代碼，修好之後告警也不會停。先確認它會歸零。

## 多個實例時怎麼判斷

同一個指標有好幾個實例（pod、伺服器）時，每種 recipe 的判斷方式不同：

| recipe | 判斷方式 |
|---|---|
| `threshold`、沒有 `capacity_metric` 的 `forecast` | **任何一個**實例越過就響 |
| `rate`、`ratio`、`p99_latency`、`slo_burn_rate`、有 `capacity_metric` 的 `forecast` | 看租戶**全部加起來**的結果 |
| `absence` | **全部**消失才響 |
| `gauge_ratio` | 可以選，預設任何一個 |
| `change` | 可以選，預設全部加起來 |

後兩種用 `instances` 選擇：`per_instance_any` 是任何一個，`tenant_total` 是全部加起來。

⚠️ 「全部加起來」只算同一個叢集（`da_cluster` 標籤相同）。租戶在兩個叢集各有每秒 60 筆時，閾值 100 不會響。

**`gauge_ratio` 選 `per_instance_any` 時**，兩個指標的標籤必須完全相同，通常要來自同一個 exporter。標籤不同就算不出結果，告警永遠不會響，也沒有錯誤訊息。判斷 PostgreSQL 連線數或容器記憶體是否用滿，請用平台內建的告警，不要自己拼。

**`change` 選哪一個**：

| | `tenant_total`（預設） | `per_instance_any` |
|---|---|---|
| 擴容或縮容 | 會被當成變化 | 不受影響 |
| pod 換了名字 | 不受影響 | 新的 pod 要等一個 `window` 才開始判斷 |

## 短暫的尖峰

`threshold` 預設只看當下的值，這時 `window` 不影響判斷。要看一段時間，加上 `reduce`：

| `reduce` | 在 `window` 內 | 適合 |
|---|---|---|
| `last`（預設） | 只看當下 | 一般情況 |
| `avg` | 平均值越過才響 | 濾掉短暫的尖峰 |
| `max` | 搭配 `>`：出現過一次就響 | 抓住很快就消失的尖峰 |
| `min` | 搭配 `>`：每個收到的值都越過才響 | 確認是持續偏高。剛出現的序列可能只有一個值就成立 |

`op: "=="` 只能用 `last`。其他 recipe 不支援 `reduce`。

## 指標消失

exporter 停掉之後，指標會消失，所有比較數值的告警都不會響，看起來就像一切正常。加一條 `absence`：

```yaml
- recipe: absence
  name: errno_exporter_gone
  metric: mysql_semisync_master_last_errno
  window: 10m
  threshold: "0:critical"
```

- **只用在平常一直有值的指標。** 只在出錯時才出現的指標，平常就是消失的，會一直誤報。
- **全部實例都消失才會響。** 要看單一實例，用 `selectors` 指定固定的名稱，例如 StatefulSet 的 pod；Deployment 的 pod 名稱會變，不適用。
- **序列很多的指標要用 `selectors` 縮小範圍**，例如指定 `instance`。否則每次判斷都要讀全部的序列。
- 維護模式期間不會響。

## 誰會收到

自訂告警照租戶的 `_routing` 送，包含分流規則。

⚠️ 租戶沒有設定 `_routing`、也沒有繼承到平台預設的路由時，**不會有人收到**，只能在 Alertmanager 的畫面上看到。`da-tools generate-routes` 會對這種租戶警告。選一種處理：

- 替租戶加上 [`_routing`](notification-routing.md)。
- 只想留紀錄，在那條告警寫 `mode: silent`。
- 由平台團隊替 Alertmanager 的 `custom-alerts-firehose` 收件者接上通知管道。

## 相關

- [磁碟與端點告警](infrastructure-and-endpoint-alerts.md)：磁碟快滿、讀寫異常的完整做法
- [自訂告警規格](../design/custom-alerts.md)：每種 recipe 編成什麼條件
- [自訂規則治理](../custom-rule-governance.md)：recipe 做不到時怎麼辦
