---
title: "依版本設不同的閾值"
tags: [integration, version-aware, threshold, rolling-upgrade, kubernetes]
audience: [tenant, platform-engineer, sre]
version: v2.9.0
lang: zh
---

# 依版本設不同的閾值

> **Language / 語言：** **中文 (Current)** | [English](./version-aware-thresholds.en.md)

滾動升版時新舊版本會同時在跑。你可以讓 v2 用比較嚴的閾值、v1 維持原樣，升版完成後也不必回來改設定。

只有 `container_cpu` 與 `container_memory` 支援。為什麼這樣設計，見 [ADR-102](../adr/102-version-aware-thresholds-via-a-version-label.md)。

⚠️ **第一次用之前，先請平台團隊確認版本標籤有送出來。** 沒有的話版本閾值不會生效，而且不會通知租戶。做法見[最後一節](#for-platform-operators-ksm-allowlist-remediation)。

## 寫法

在閾值的鍵後面加上 `{version="..."}`：

```yaml
tenants:
  shop:
    container_cpu: "70"                             # 其他版本
    container_cpu{version="v1"}: "80"
    container_cpu{version="v2"}: "60"
    container_memory{version="v2"}: "50:critical"   # 也能指定嚴重度
```

也可以在 Tenant Manager 的「閾值」視窗按「加上版本閾值」，或用 `PUT /api/v1/tenants/{id}`。

- 版本要和 Pod 的 `app.kubernetes.io/version` 標籤相同，只能用小寫英數字與 `.`、`_`、`-`，開頭是英數字。`default` 是保留字。
- 從管理介面或 API 寫入時，寫錯的版本、或不支援版本的閾值，會當場被拒絕。
- **不需要時刪掉那個鍵，不要寫 `disable`。** `disable` 關不掉告警，那個版本會改用不分版本的閾值。只有平台也設了同一個版本、而你想改用不分版本的閾值時，才寫 `disable`。

## 升版時會怎樣

每個 Pod 比自己版本的閾值。照上面的設定：

| Pod 的版本 | CPU 閾值 | 說明 |
|---|---|---|
| `v1` | 80 | 舊版 Pod 消失後，這個閾值自然不再觸發 |
| `v2` | 60 | Pod 一換到 v2 就開始用 |
| `v3`，或沒有版本標籤 | 70 | 沒設自己的閾值，用不分版本的那一個 |

告警的 `version` 標籤是 Pod 實際的版本，沒有版本標籤的 Pod 是 `default`。

## 確認有沒有生效

設了版本閾值後，Tenant Manager 的「閾值」視窗會直接顯示結果。也可以呼叫 `GET /api/v1/tenants/{id}/versions`，有這個租戶的讀取權限就行：

```json
{
  "metrics":  ["container_cpu"],
  "declared": ["v2", "v3"],
  "observed": ["v1", "v2"],
  "orphaned": ["v3"],
  "missing":  ["v1"],
  "version_data": "present",
  "truncated": false
}
```

先看 `version_data`：

| `version_data` | 意思 | 該做什麼 |
|---|---|---|
| `present` | 至少一個 Pod 帶版本標籤 | 看下一張表 |
| `no_pods` | 查不到這個租戶的 Pod | 確認服務在跑、namespace 對得上 |
| `pod_labels_absent` | 平台沒有送出任何 Pod 標籤，版本閾值**全部不生效** | 找平台團隊，請他們看[最後一節](#for-platform-operators-ksm-allowlist-remediation) |
| `pods_unversioned` | 沒有 Pod 帶版本標籤 | 在 Pod template 加上 `app.kubernetes.io/version`；加了還是這樣，請平台團隊看[最後一節](#for-platform-operators-ksm-allowlist-remediation) |
| `prometheus_unavailable` | 查詢 Prometheus 失敗 | 稍後再試，這時清單都是空的，不代表任何結論 |

再看版本清單。`orphaned` 與 `missing` 只在 `present` 時才計算，其他時候一律是空的：

| 欄位 | 內容 |
|---|---|
| `declared` | 實際生效的版本閾值。你寫了卻不在這裡，原因看 `GET /api/v1/tenants/{id}/effective` 的 `not_served` |
| `observed` | Pod 現在的版本 |
| `orphaned` | 有閾值、沒有 Pod 在跑。通常是升版後忘了刪 |
| `missing` | 有 Pod 在跑、沒有自己的閾值，用的是不分版本的那一個 |

這個功能要平台先設好 Prometheus 位址（tenant-api chart 的 `tenantApi.prometheusUrl`），並讓 tenant-api 連得到它。沒設時 API 回 503，畫面顯示「無法判斷」。

## For Platform Operators: KSM Allowlist Remediation

給平台團隊：收到 `VersionAwareThresholdInert`，或第一次啟用版本閾值時看這裡。

**這不是租戶的設定寫錯。** kube-state-metrics（KSM）預設不送出任何 Pod 標籤，所以平台不知道 Pod 是哪個版本。這時所有 Pod 都用不分版本的閾值，只有版本閾值不生效。

**1. 看 KSM 現在的參數**

```bash
kubectl -n monitoring get deploy kube-state-metrics -o jsonpath='{.spec.template.spec.containers[0].args}'
```

**2. 沒有下面這個參數就補上**。本專案 `k8s/03-monitoring/` 附的 KSM 已經有了，自己部署的（例如 kube-prometheus-stack 帶的）要自己加：

```text
--metric-labels-allowlist=pods=[app.kubernetes.io/version]
```

**3. 在要修的那個叢集的 Prometheus 確認**。至少一個 Pod 帶有版本標籤時，有結果就完成了。用彙整多個叢集的 Prometheus 時，要在 `{}` 裡加上 `da_cluster="<叢集>"`，否則別的叢集有標籤也會有結果：

```promql
count(kube_pod_labels{label_app_kubernetes_io_version!=""})
```

⚠️ **啟用後一定要做第 3 步，不要只等告警。** 這些情況 `VersionAwareThresholdInert` 不會響：

- 參數有設，但漏了 `app.kubernetes.io/version`。
- 租戶只設了 `container_memory` 的版本閾值。告警只看 CPU。
- 設了版本閾值的租戶目前沒有任何 Pod。

有多個叢集時，每個叢集的 KSM 都要設。告警依叢集分開發，`da_cluster` 是要修的那一個。
