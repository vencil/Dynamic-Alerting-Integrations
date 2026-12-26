---
title: "Grafana Dashboard 導覽"
tags: [observability, grafana, dashboards]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: zh
---

# Grafana Dashboard 導覽

> **Language / 語言：** **中文 (Current)** | [English](./grafana-dashboards.en.md)

給平台工程師與 SRE：平台附了哪些 dashboard、怎麼匯入，以及哪些畫面容易看錯。
每個面板量什麼、門檻是多少，寫在面板自己的說明裡（滑到面板標題旁的 ⓘ），這裡不重抄。

## 該看哪一份

| 你想知道 | Dashboard | 檔案（`k8s/03-monitoring/`） |
|---|---|---|
| 平台現在正常嗎？有多少租戶、誰在靜音或維護？ | Platform Overview | `dynamic-alerting-overview.json` |
| 哪個租戶的閾值設得跟大家差很多？ | Fleet Threshold Distribution | `fleet-threshold-distribution.json` |
| 遷移期間，對照兩個指標的數值 | Shadow Monitoring Progress | `shadow-monitoring-dashboard.json` |
| 撤銷的聯邦 token 真的還是撤銷的嗎？ | Federation Revocation Reconciler（[ADR-406](adr/406-detecting-a-silently-undone-federation-token-revocation.md)） | `federation-revocation-dashboard.json` |
| 租戶拉指標的流量與拒絕情形？ | Federation Audit（[ADR-404](adr/404-tenants-pull-their-own-metrics-back.md)） | `federation-audit-dashboard.json` |
| 租戶查日誌的流量、延遲與拒絕情形？ | Tenant Log Query（[ADR-405](adr/405-tenants-query-their-own-logs-on-the-platform.md)） | `tenant-log-query-dashboard.json` |

`k8s/03-monitoring/` 部署的 Grafana 已經內建 Federation Revocation Reconciler，另有一份 MariaDB Overview；其他的需要時再匯入。

## 匯入

**從畫面匯入**：Grafana → **Dashboards** → **New** → **Import**，上傳上表的 JSON，選 Prometheus datasource。

**用 ConfigMap 自動載入**：你的 Grafana 有跑 dashboard sidecar、並以 `grafana_dashboard=1` 這個 label 找 ConfigMap 時用這個。

```bash
# 單一份
da-tools grafana-import --dashboard k8s/03-monitoring/dynamic-alerting-overview.json --namespace monitoring

# 整個目錄
da-tools grafana-import --dashboard-dir ./dashboards --namespace monitoring
```

⚠️ `k8s/03-monitoring/` 部署的 Grafana 沒有 sidecar，請從畫面匯入。

升級平台後用新版 JSON 再匯入一次。遷移結束後，Shadow Monitoring Progress 可以刪掉。

## 容易看錯的地方

### Platform Overview：自己寫查詢時要先去掉副本

threshold-exporter 有多個副本，每個 `user_*` 指標都是每個副本各一份。直接 `count(user_threshold)` 會乘上副本數，要先合併：

```promql
count(max without(instance, pod) (user_threshold))
```

### Fleet Threshold Distribution：離群表只是提示

離群以「超出四分位距 1.5 倍」判定，必須先選定一個 metric 與一個 severity 才有意義。下面三種情況不要直接相信離群表：

| 情況 | 會看到什麼 | 改看 |
|---|---|---|
| 多數租戶都用平台預設值 | 只要改過值的租戶全被標成離群 | 「All tenants」表的偏差排序、分布圖 |
| 租戶很少（Tenants 顯示 ❌ 或 ⚠） | 真的極端值漏掉，或小差異被標出 | 分布圖與原始值 |
| 租戶把閾值關掉（`"disable"`） | 完全不會出現在這份 dashboard | 拿 `count by(tenant) (user_threshold)` 對照租戶清單 |

「偏高」不一定是比較寬鬆：規則寫 `metric > 閾值` 時是，寫 `<` 時相反。

### Shadow Monitoring Progress：租戶與數量的面板可能是空的

這些面板找的是帶 `migration_status="shadow"` 的序列，而 `da-tools migrate` 不會寫這個 label。**顯示 0 不代表遷移完成**；能不能切換要看 `da-tools validate` 的結果，見 [Shadow Monitoring SOP](shadow-monitoring-sop.md)。

### Federation Revocation Reconciler：全綠不代表告警是誤報

- **Tamper status 要和 Reconciler freshness、Evidence channel 一起看。** 後兩個不是綠的時候，Tamper status 的綠色是舊值，或是根本沒有收到證據。
- **告警會比面板晚恢復。** 疑似竄改、撤銷清單被拒載、撤銷清單不見這三條告警，條件是「過去 1 小時曾經發生」；面板畫的是現在。面板已經回到綠色、告警還在響是正常的，處理方式照告警的 runbook。

### Federation Audit 與 Tenant Log Query：拒絕率不含兩種狀態

`client_aborted`（使用者自己取消）與 `backend_error`（平台自己的故障）都不算「拒絕」。後端故障在 Federation Audit 看 Backend Errors，在 Tenant Log Query 看依狀態分的流量圖。

## 面板沒有資料

1. Grafana 的 datasource 頁按 **Test**，確認連得到 Prometheus。
2. 在 Prometheus 查 `up{job="threshold-exporter"}`。沒有結果或是 `0`，就是沒抓到 threshold-exporter，見 [BYO Prometheus 整合](integration/byo-prometheus-integration.md)。
3. `up` 是 `1`，但 `user_threshold` 沒有結果：沒有任何租戶有生效的閾值。用 `da-tools validate-config` 檢查 conf.d。
4. 有指標但面板是空的：檢查右上角的時間範圍。聯邦與日誌的 dashboard 只有在該功能啟用、且有流量時才有資料。
