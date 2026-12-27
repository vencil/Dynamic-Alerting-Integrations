---
title: "高可用性設計"
tags: [architecture, high-availability, design]
audience: [platform-engineer, sre]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---

# 高可用性設計

> **Language / 語言：** **中文 (Current)** | [English](./high-availability.en.md)

threshold-exporter 預設跑兩個副本。這頁說明它保證什麼、寫規則時要注意什麼，以及相關告警響了怎麼辦。

從告警連過來的，直接看[告警處置](#告警處置)。Prometheus 與 Alertmanager 自己掛掉時怎麼知道，見[平台自己的告警](../integration/alerting-plane-self-liveness.md)。

## 預設部署保證什麼

| 情況 | 結果 | 靠什麼 |
|---|---|---|
| 更新設定或版本 | 一直有副本在服務 | 先起新的、再停舊的（`maxUnavailable: 0`） |
| drain 節點 | 至少留一個 Pod | PodDisruptionBudget `minAvailable: 1` |
| 一個節點壞掉 | 兩個副本在不同節點時，另一個繼續服務 | 兩個 Pod 盡量排在不同節點 |

**不保證的**：

- 「盡量分散」是偏好、不是強制。節點不夠時兩個 Pod 會排在同一台。
- PDB 只擋 drain 這類主動操作，擋不了節點故障；`replicaCount: 1` 時不會建立 PDB。

## 寫規則時閾值用 max

每個副本都送出同一份 `user_threshold`。閾值是設定值，每個副本都一樣，所以取 `max`；用 `sum` 閾值會變成兩倍，告警就不響了。

```yaml
- record: tenant:alert_threshold:mysql_connection_usage_percent
  expr: |
    max by(tenant) (
      user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"}
    )
```

資料庫的實際指標不受影響，該 `sum` 的照樣 `sum`。出貨的規則由 `check_ha_threshold_aggregation.py` 檢查。

## 通知裡要顯示租戶資料

`tenant_metadata_info`（owner、runbook_url、tier）同樣每個副本各一份。**不要在規則裡 join 它**，改在 annotation 查詢：

```yaml
annotations:
  runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
```

join 會讓這些欄位變成告警身分的一部分，欄位一改，告警就會重新計時。`check_metadata_annotations.py` 會擋下 join。

更新設定的一兩分鐘內，兩個副本可能一新一舊，通知會顯示其中一份。告警該不該響不受影響。

## 告警處置

指令以安裝在 `monitoring` 為例。先看 Pod：

```bash
kubectl -n monitoring get pods -l app=threshold-exporter -o wide
kubectl -n monitoring logs deployment/threshold-exporter --tail=50
```

### ThresholdExporterDown

至少有一個副本抓不到。先在 Prometheus 查 `up{job="threshold-exporter"}`：還有 `1`，另一個副本就還在服務，告警目前不受影響；全是 `0` 就直接照下一節處理。

- Pod 不是 `Running`：用 `kubectl describe pod` 看原因。
- Pod 正常：Prometheus 連不到它。檢查 NetworkPolicy，以及 Prometheus 的 Targets 頁顯示的錯誤。

### ThresholdExporterAbsent

**所有副本都抓不到，租戶的閾值告警全部停擺。** 最優先處理。

1. 沒有 Pod：`kubectl -n monitoring get events --sort-by=.lastTimestamp`。常見是映像拉不到、掛載的設定 ConfigMap 不存在。
2. 剛部署過：`helm rollback threshold-exporter -n monitoring` 退回上一版。
3. Pod 正常：檢查 Prometheus 的抓取設定，job 名稱必須是 `threshold-exporter`。

### ThresholdExporterTooFewReplicas

抓得到的副本不到兩個，再掉一個就會全停。照上面兩節找出少掉的那個；`replicaCount` 被改成 1 時也會響。

### ThresholdExporterHighRestarts

一小時內重啟超過 3 次。看上一次為什麼結束：

```bash
kubectl -n monitoring get pod <pod> -o jsonpath='{.status.containerStatuses[0].lastState.terminated.reason}{"\n"}'
kubectl -n monitoring logs <pod> --previous --tail=50
```

`OOMKilled` 就調高記憶體上限，見[要給多少記憶體與 CPU](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.md#要給多少記憶體與-cpu)。

### CustomAlertReplicasDisagree

兩個副本對同一條自訂告警給出不同內容，超過 10 分鐘。**這段期間那條告警不會響。** 比較每個 Pod 的值，重啟還在用舊設定的那個：

```promql
user_threshold{component="custom", tenant="<租戶>"}
```
