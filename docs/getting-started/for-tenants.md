---
title: "租戶指南"
tags: [getting-started, tenant-onboard]
audience: [tenant]
version: v2.9.0
lang: zh
---
# 租戶指南

> **Language / 語言：** **中文 (Current)** | [English](./for-tenants.en.md)

給使用這個平台的團隊：調整告警閾值、決定通知送到哪、維護時先關掉告警。不需要會寫 PromQL。

| 我想要 | 看這裡 |
|---|---|
| 先玩玩看 | [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)，在自己電腦上開一個 Tenant Manager |
| 知道哪些告警已經在保護我 | [平台幫你設了什麼](#平台幫你設了什麼) |
| 改閾值、設通知、開維護模式 | [常見操作](#常見操作) |
| 知道一個數字怎麼變成通知 | [一個閾值的旅程](../adr/threshold-journey.md) |

## 兩種修改方式

- **Tenant Manager**：在瀏覽器裡改。平台團隊有部署時，用這個最簡單。
- **YAML 檔**：改 `conf.d/<你的租戶>.yaml`，送 PR。

兩邊改的是同一份檔案。平台用 PR 模式時，在畫面按儲存也會開一個 PR，合併後才生效。

## 平台幫你設了什麼

最少只要這樣就能開始，其他都用平台預設：

```yaml
# conf.d/my-tenant.yaml
tenants:
  my-tenant: {}
```

只要你的 exporter 在跑，對應的告警規則就已經載入。但**不是每個閾值都有預設值**。常用的幾個由讀取端內建（所以檔案裡看不到），其餘分兩類：

- **平台不給值的鍵**（目前 44 個）：你填了才會告警。**沒填就完全不響，也不會有錯誤訊息**，因為合適的值要看你自己的環境，例如 `mysql_threads_running` 隨主機的 CPU 核數而定。
- **`<鍵>_critical`**（目前 37 個）：加了才有 critical 告警，可以只寫它、不寫原本的鍵。哪些鍵有 critical，看 Tenant Manager 的「加上 critical」按鈕。

看自己少了哪些保護：

```bash
da-tools diagnose my-tenant --config-dir conf.d --show-inheritance
```

`resolved` 是已經有值的鍵，`declared` 是還沒填、所以不會告警的鍵。用 Tenant Manager 的「閾值」畫面也看得到有幾項保護未啟用。

想定期收到提醒，在租戶檔寫 `_state_unset_thresholds: "enable"`：有鍵沒填，或容器沒設記憶體上限時，會收到一則 info 告警。不需要的鍵寫 `"disable"` 就不再提醒。

沒收到提醒時，請平台團隊確認 `_defaults.yaml` 的 `state_filters:` 有 `unset_thresholds`；`da-tools init` 與 `da-tools scaffold` 產生的設定已經有。維護模式期間不會發。

## 常見操作

### 調整閾值

**Tenant Manager**：在租戶卡片按「閾值」，改完按「儲存」。只會動到你改的鍵。

**YAML**：

```yaml
tenants:
  my-tenant:
    mysql_connection_usage_percent: "70"           # 用到 70% 發 warning
    mysql_connection_usage_percent_critical: "95"  # 用到 95% 發 critical
    container_memory: "disable"                    # 關掉這個告警
    # 沒寫的鍵：有平台值就用平台值，沒有就不告警
```

依時段或依 label 給不同的值，見[閾值的寫法](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#閾值的寫法)；只針對某個版本，見[版本感知閾值](../scenarios/version-aware-thresholds.md)。

> 💡 不確定設多少？用 [Threshold Calculator](../assets/jsx-loader.html?component=threshold-calculator) 從平常的用量推算。

### 加自訂告警（不寫 PromQL）

平台沒有內建的告警，可以自己加：選一個範本（recipe）、填參數。**最簡單是用 [Self-Service Portal](../assets/jsx-loader.html?component=self-service-portal) 的 Recipe Builder**，它會產生這樣的 YAML：

```yaml
tenants:
  my-tenant:
    _custom_alerts:
      - recipe: threshold
        name: orders_queue_no_consumer      # 佇列沒有消費者
        metric: rabbitmq_queue_consumers
        selectors: {vhost: "/", queue: orders}
        op: "<"
        window: 5m
        threshold: "1:critical"
        for: 5m
      - recipe: absence
        name: orders_queue_gone             # 佇列不見了，或名稱打錯
        metric: rabbitmq_queue_consumers
        selectors: {vhost: "/", queue: orders}
        window: 5m
        threshold: "1:critical"             # absence 只用它的嚴重度
```

⚠️ 四件容易踩到的事：

- 指標要帶 `tenant` label，否則告警永遠不響，也沒有錯誤訊息。
- `absence` 對從來沒出現過的指標會立刻觸發。先確認指標出現過再加。
- 結果是每個租戶一個值（跨叢集時每個叢集一個），通知不會說是哪一台。要針對某一台，用 `selectors` 指定。
- 沒設 `_routing` 就沒有人會收到自訂告警。

上例的指標要 RabbitMQ 開啟 `prometheus.return_per_object_metrics = true` 才有 `queue` label。有哪些範本、各自的參數，見 [recipe 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md)。

### 設定通知送到哪

**Tenant Manager**：在租戶卡片按「通知」，要改的項目按「自訂」。

**YAML**：

```yaml
tenants:
  my-tenant:
    _routing:
      receiver:
        type: slack            # 或 webhook、email、teams、rocketchat、pagerduty
        api_url: {secret: {key: slack-api-url}}
        channel: "#my-team-alerts"
      repeat_interval: "4h"
```

網址等憑證放在 Secret，不寫進檔案。每種管道的欄位、Secret 怎麼建、某些告警送到別處，見[通知路由與收件者](../integration/notification-routing.md)。

⚠️ 改完要等平台重新產生並載入 Alertmanager 設定才生效。

### 使用平台的共用設定

平台團隊準備好共用設定時，直接引用名稱就好，自己寫的鍵優先：

```yaml
tenants:
  my-tenant:
    _profile: "standard-db"               # 共用的閾值
    _routing_profile: "team-sre-apac"     # 共用的通知方式
    mysql_connection_usage_percent: "50"  # 蓋過 profile 的值
```

### 維護時關掉告警

| | 告警會觸發嗎 | 會通知嗎 | 適合 |
|---|---|---|---|
| **維護模式** `_state_maintenance` | 不會（資料庫停機這類仍會） | 不會 | 計畫內的維護 |
| **靜默模式** `_silent_mode` | 會，查得到紀錄 | 不會 | 已知的雜訊，但想保留紀錄 |

**Tenant Manager**：勾選租戶，按「維護模式」或「靜默模式」，填結束時間。

**YAML**：

```yaml
tenants:
  my-tenant:
    _state_maintenance:
      enabled: true
      expires: "2099-03-15T06:00:00Z"   # 到期自動恢復
      reason: "Planned DB migration"
    _silent_mode:
      target: "warning"                 # warning、critical 或 all
      expires: "2099-03-13T12:00:00Z"
```

⚠️ `enabled` 不要加引號，整個值也不能寫成 `"yes"` 或 `"true"`，那樣**不會**開啟。`expires` 要寫完整的日期、時間與時區。

固定每週維護用 `recurring:`，時間是 UTC，寫法見[運營模式](../design/config-driven.md#27-三態運營模式-operational-modes)。哪些告警在維護期間仍會響，見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)的「維護期間」欄。

### 在通知裡附上 Runbook 與負責人

```yaml
tenants:
  my-tenant:
    _metadata:
      runbook_url: "https://wiki.example.com/my-tenant"
      owner: "dba-team"
      tier: "tier-1"
```

### PostgreSQL 的 primary 不在這個叢集

叢集裡只有 standby 時，`PostgreSQLNoPrimary` 會發 critical。如果這是你的設計，寫 `_state_pg_primary_elsewhere: "enable"` 關掉這項檢查，它對你所有的叢集生效。平台的 `state_filters:` 要有 `pg_primary_elsewhere`，沒有就請平台團隊加上。

## 送出前檢查

```bash
da-tools validate-config --config-dir conf.d                             # 有沒有寫錯
da-tools config-diff --old-dir conf.d.baseline --new-dir conf.d          # 會影響哪些告警
da-tools explain-route --config-dir conf.d --tenant my-tenant            # 通知會送到哪
da-tools alert-quality --prometheus http://localhost:9090 --tenant my-tenant   # 哪些告警太吵
```

`da-tools` 怎麼執行見 [CLI 參考](../cli-reference.md)。第一次建立租戶檔，用 `da-tools scaffold` 回答幾個問題就會產生。

> 💡 只想在瀏覽器檢查語法，用 [YAML Playground](../assets/jsx-loader.html?component=playground)。

## 常見問題

**改了多久生效？** 合併後由平台的部署流程送上去，你不用做任何事。多久取決於平台的流程，請問平台團隊。

**用不到的資料庫告警會吵嗎？** 不會。沒有那種 exporter 就沒有資料，告警不會觸發。

**有哪些鍵可以設？** 用上面的 `diagnose --show-inheritance` 列出來；單位與建議起點寫在各 Rule Pack 檔案開頭，或看 [Schema Explorer](../assets/jsx-loader.html?component=schema-explorer)。

**通知裡的說明是寫給誰的？** 寫給你的：出了什麼事、數值多少、可以怎麼做。平台團隊可能同時收到另一份寫給他們的版本，不影響你。

告警該響沒響，見[故障排查](../troubleshooting.md#告警該響沒響)。
