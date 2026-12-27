---
title: "閾值怎麼寫"
tags: [thresholds, config-driven, reference]
audience: [tenant, platform-engineer]
version: v2.9.0
lang: zh
parent: config-driven.md
---
# 閾值怎麼寫

> **Language / 語言：** **中文 (Current)** | [English](./thresholds.en.md)

閾值寫在租戶檔裡，一行一個鍵。不寫時用哪個值、檔案怎麼放，見[設定怎麼運作](config-driven.md)。有哪些鍵、平台給的值是多少，見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)。

```yaml
tenants:
  shop:
    mysql_connection_usage_percent: "70"           # 超過 70% 發 warning
    mysql_connection_usage_percent_critical: "90"  # 超過 90% 發 critical
    container_memory: "disable"                    # 不要這條告警
```

數字用十進位，例如 `70`、`-1.5`、`1e3`，在租戶檔裡要加引號。`1_000`、`0x1F`、`NaN`、`Inf` 都不算數字。

## warning 與 critical

| 想要 | 寫法 |
|---|---|
| 只要 warning | `<鍵>: "70"`；平台的預設值有 `<鍵>_critical` 時，再加 `<鍵>_critical: "disable"` |
| 兩級都要 | `<鍵>: "70"` 加 `<鍵>_critical: "90"` |
| 只要 critical | `<鍵>: "90:critical"`，並且不寫 `<鍵>_critical` |
| 只關 critical | `<鍵>_critical: "disable"` |
| 全部關掉 | `<鍵>: "disable"`；`<鍵>_critical` 與依 label 的值也一起關掉 |

- ⚠️ 不要同時寫 `"90:critical"` 與 `<鍵>_critical`，兩者會變成同一條指標，整個 `/metrics` 都會失敗。
- `"disable:critical"` 不是關掉 critical，它是讀不懂的值。
- 有 `<鍵>_critical` 還要規則包有對應的 critical 告警才會響，有沒有見告警參考。

兩級同時響時預設只通知 critical，見[嚴重度去重](tenant-reserved-keys.md#嚴重度去重)。

## 依時段

夜間批次會把連線數推高時，讓那段時間用較寬的值：

```yaml
tenants:
  shop:
    mysql_connection_usage_percent:
      default: "70"
      overrides:
        - window: "14:00-22:00"    # UTC；台灣時間 22:00–06:00
          value: "90"
```

- ⚠️ 時間都是 **UTC**，格式 `HH:MM-HH:MM`，可以跨午夜，例如 `22:00-06:00`。
- 結束那一分鐘不算在內：`01:00-09:00` 到 08:59 為止。
- 時段重疊時，寫在前面的生效。被前面完全蓋住、永遠輪不到的時段，會被檢查擋下。
- `value` 也可以寫 `"disable"`，只在那段時間關掉。
- 只有閾值能這樣寫。每週固定時段的維護見[維護](tenant-reserved-keys.md#維護告警不觸發)。

## 有期限

臨時放寬時寫上到期時間，不用記得改回來：

```yaml
tenants:
  shop:
    mysql_replication_lag:
      default: "300"
      expires: "2099-01-31T00:00:00Z"
      reason: "搬移資料庫"
```

到期後自動改用下一層的值（平台檔、profile、`_defaults.yaml`、平台內建），並發一次 `TenantConfigEvent` 告警提醒你刪掉這段。⚠️ 其他各層都沒有值時，到期後**仍然沿用原值**，避免告警悄悄消失。

## 依 label

同一個鍵可以依 label 給不同的值，鍵要加引號：

```yaml
tenants:
  shop:
    "container_cpu{version='v2'}": "90"
```

⚠️ **先確認規則會用到這個 label。** 平台附的規則包只有 `container_cpu` 與 `container_memory` 會依 `version` 分開比，見[版本感知閾值](../integration/version-aware-thresholds.md)。其他規則包以整個租戶為單位比，不管 label；要針對單一實例告警，用[自訂告警](custom-alerts.md)。

你自己的規則會讀某個 label 時，平台團隊先在根目錄 `_defaults.yaml` 宣告它，沒宣告的 label 不會送出：

```yaml
dimensions:
  oracle_tablespace_used_percent: [tablespace, tablespace_re]
```

```yaml
tenants:
  shop:
    "oracle_tablespace_used_percent{tablespace='USERS'}": "85"
    "oracle_tablespace_used_percent{tablespace=~'SYS.*'}": "95"
```

用 `=~` 寫正規表示式時，送出的 label 名稱會加 `_re`，值是那段表示式：

```text
user_threshold{component="oracle",metric="tablespace_used_percent",severity="warning",tablespace_re="SYS.*",tenant="shop"} 95
```

exporter 不做比對，要由你的規則用 `label_replace` 與 `=~` 完成。

## 寫錯時會怎樣

exporter 不會因為一個值寫錯就停下來，所以要靠 CI 的 `da-tools validate-config` 擋下：

| 寫錯的地方 | exporter 怎麼做 |
|---|---|
| 值讀不懂 | 改用根目錄 `_defaults.yaml` 的值，沒有就用平台內建值；兩者都沒有時不送，告警不會響。⚠️ 不會改用子目錄或 profile 的值 |
| `_critical` 或依 label 的值讀不懂 | 不送那一條 |
| 時段格式錯，或開始等於結束 | 忽略那個時段 |
| 鍵的名稱打錯，或 label 沒宣告 | 不送 |

CI 沒擋到時，用 `da-tools guard effective --config-dir conf.d/` 看 `not_served`，它列出每個沒照寫送出的值與原因。
