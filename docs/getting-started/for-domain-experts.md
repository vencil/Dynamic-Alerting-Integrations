---
title: "領域專家（DBA）指南"
tags: [getting-started, domain-config]
audience: [domain-expert]
version: v2.9.0
lang: zh
---
# 領域專家（DBA）指南

> **Language / 語言：** **中文 (Current)** | [English](./for-domain-experts.en.md)

給決定「什麼情況該告警」的人：看懂平台附的告警規則、調整它、為新的指標或資料庫加規則。

| 我想要 | 看這裡 |
|---|---|
| 先看告警真的觸發 | [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) |
| 看懂一個 Rule Pack | [Rule Pack 的三個部分](#rule-pack-的三個部分) |
| 查有哪些告警 | [告警參考](../rule-packs/ALERT-REFERENCE.md) |
| 加指標、加資料庫 | [常見操作](#常見操作) |
| 把既有規則搬進來 | [遷移指南](../migration-guide.md) |
| 決定該對什麼告警 | [告警設計入門](../alerting-design-fundamentals.md) |

## 誰負責什麼

Rule Pack 是平台附的 Prometheus 規則，每種資料庫一個檔（例如 `rule-packs/rule-pack-mariadb.yaml`）。

- **你**負責規則：PromQL、每個閾值的意思與建議值。
- **租戶**負責數字：在自己的檔案裡填閾值，不碰規則。

## Rule Pack 的三個部分

以 MariaDB 連線使用率為例。

### 1. 把原始指標整理成每個租戶一個值

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- record: tenant:mysql_connection_usage:percent
  expr: |
    max by(tenant, da_cluster) (
      100 * mysql_global_status_threads_connected
      / (mysql_global_variables_max_connections > 0)
    )
# ...
- record: tenant:mysql_slow_queries:rate5m
  expr: sum by(tenant, da_cluster) (rate(mysql_global_status_slow_queries[5m]))
```

名稱固定是 `tenant:<指標>:<函式>`。使用率取 `max`（最滿的那一台），速率取 `sum`（整個叢集的總量）。

### 2. 取出租戶的閾值

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- record: tenant:alert_threshold:mysql_connection_usage_percent
  expr: max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"})
# ...
- record: tenant:alert_threshold:mysql_connection_usage_percent_critical
  expr: max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="critical"})
```

租戶檔的 `mysql_connection_usage_percent` 會在第一個 `_` 拆開，變成 `component="mysql"` 與 `metric="connection_usage_percent"`；`_critical` 結尾則是同一組加上 `severity="critical"`。

- ⚠️ 要寫拆開後的 `component` 與 `metric`。寫成 `metric="mysql_connection_usage_percent"` 永遠查不到值。
- 用 `max by(tenant)`，不要用 `sum`：exporter 跑兩個副本時，`sum` 會讓閾值變兩倍。

### 3. 兩者相比，超過就告警

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- alert: MariaDBHighConnections
  expr: |
    (
      tenant:mysql_connection_usage:percent
      > on(tenant) group_left
      tenant:alert_threshold:mysql_connection_usage_percent
    )
    unless on(tenant)
    (user_state_filter{filter="maintenance"} == 1)
  for: 2m
  labels:
    severity: warning
    maintenance: mute
    alert_source: tenant
    metric_group: "mysql_connection_usage_percent"
    tenant: "{{ $labels.tenant }}"
  annotations:
    summary: "High connections on {{ $labels.tenant }}"
    summary_zh: "{{ $labels.tenant }} 連線數過高"
    platform_summary: "[{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}] {{ $labels.tenant }}: connection threshold breached — review connection pool sizing"
    platform_summary_zh: "[{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}] {{ $labels.tenant }}：連線數閾值超出 — 檢查連線集區大小設定"
# ...
    runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
```

- 租戶把閾值設成 `"disable"` 或沒有值時，沒有東西可以比，告警就不會觸發。
- `maintenance` 必填：`mute` 表示維護期間不響，`page` 表示照響。`expr` 最後的 `unless` 由工具依它寫入，不要手寫。
- `annotations` 裡很長的那段樣板，是在查租戶填的 Runbook、負責人與等級，請照抄。
- `summary` 寫給租戶看，`platform_summary` 寫給 NOC 看。

為什麼這樣設計見 [Rule Pack 設計](../design/rule-packs.md)。

> 💡 [Rule Pack Matrix](../assets/jsx-loader.html?component=rule-pack-matrix) 比較各包涵蓋的指標，[PromQL Tester](../assets/jsx-loader.html?component=promql-tester) 查運算式對應的規則。

## 常見操作

### 調整平台的預設閾值

改 `rule-packs/threshold-registry.yaml`，再重新產生：

```bash
make rulepack-regen
```

只有某個租戶要不同的值，就改那個租戶的檔案，見[租戶指南](for-tenants.md#調整閾值)。不確定該設多少，用歷史資料試算：

```bash
da-tools backtest --tenant my-tenant --metric mysql_connection_usage_percent \
  --old-value 80 --new-value 90 --lookback 7d --prometheus http://localhost:9090
```

### 新增指標到現有 Rule Pack

1. 在 `<db>-normalization` 加一條，整理原始指標。
2. 在 `<db>-threshold-normalization` 加一條，取出閾值。要有 critical 就再加一條 `<鍵>_critical`。
3. 照第三部分的形狀寫告警。
4. 在 `rule-packs/threshold-registry.yaml` 的 `keys:` 宣告閾值。`arming: default` 表示平台給值，`operator` 表示由租戶自己填。
5. 重新產生並檢查：

```bash
make rulepack-regen
python3 scripts/tools/lint/check_threshold_reachability.py --ci   # 每個告警讀的閾值都有宣告
python3 scripts/tools/lint/check_threshold_registry.py --ci       # 產生的檔案都是最新的
```

⚠️ 沒有宣告的閾值，租戶填了也不會生效。

### 建立新的 Rule Pack

先看 [recipe](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md) 能不能滿足，它不用寫規則。不行再照 [Rule Packs 的範本](../rule-packs/README.md)新增 `rule-packs/rule-pack-<db>.yaml`，在 `threshold-registry.yaml` 的 `packs:` 登記，然後做上面的第 4、5 步。

### 搬入既有規則

```bash
da-tools onboard --rule-files rules/ -o onboard_output/          # 分析現有規則
da-tools migrate rules/alert.yml --tenant db-a \
  --owner team-db --expiry 2027-03-31 -o migration_output/       # 原樣搬，只加上租戶隔離
```

搬完先和舊規則並行比對，一致後再切換，步驟見[影子比對與切換](../shadow-monitoring-sop.md)。

⚠️ v2.9.0 的映像，`--rule-files` 不接受目錄，要寫成加引號的 `'rules/*.yaml'`。 <!-- image-caveat: v2.9.0 -->

### 檢查租戶自己寫的規則

```bash
da-tools lint rule-packs/custom/ --policy .github/custom-rule-policy.yaml --ci
```

它擋下太耗資源的寫法、會弄丟 `tenant` label 的運算式，以及沒寫 `owner` 或 `expiry` 的告警。沒加 `--ci` 時，有錯也會回 0。什麼時候該自己寫規則、怎麼檢討，見[自訂規則治理](../custom-rule-governance.md)。

### 要求所有租戶遵守某些規定

在 `_defaults.yaml` 寫 `_policies`：

```yaml
_policies:
  - name: require-routing
    target: "_routing"
    operator: required
    severity: error
  - name: connection-usage-cap
    target: "mysql_connection_usage_percent"
    operator: lte
    value: 95
    severity: warning
```

```bash
da-tools evaluate-policy --config-dir conf.d --ci
```

`severity: warning` 只回報，不會讓 `--ci` 失敗。可用的運算子與條件見 [CLI 參考](../cli-reference.md#evaluate-policy)。

## 常見問題

**可以直接改平台附的規則嗎？** 用 PR 改 `rule-packs/`。只改自己部署的那一份，下次更新會被蓋掉。

**想讓幾個租戶共用一組閾值？** 用 profile，見[平台工程師指南](for-platform-engineers.md#讓多個租戶共用設定)。

**閾值可以依時段改變嗎？** 可以，由租戶在自己的檔案設定，見[閾值的寫法](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#閾值的寫法)。
