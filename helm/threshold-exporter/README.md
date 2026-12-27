# threshold-exporter chart

> English: [README.en.md](README.en.md)

部署 threshold-exporter：把 conf.d 裡每個租戶的閾值變成 Prometheus 指標。

- **安裝指令與版本**：[元件 README「部署」](../../components/threshold-exporter/README.md#部署)
- **全部參數**：[VALUES.md](VALUES.md)
- **從舊版 chart 升級**（`thresholdConfig.tenants`、`defaults`、`existingConfigMap`）：[搬到切片](../../docs/integration/gitops-deployment.md#從舊版-chart-搬到切片)

## 安裝前要知道

- **conf.d 不寫在 values 裡**。先用 `make configmap-assemble` 或 `da-tools guard confd-split` 把 conf.d 組成 ConfigMap 切片，再把產生的 `values.yaml` 交給 chart。沒給清單時 render 會失敗，並列出步驟。
- **拼錯的參數會讓安裝失敗**，不會被忽略（`values.schema.json`）。
- **chart 不含告警規則**。規則包另外掛進 Prometheus，見[帶你自己的 Prometheus](../../docs/integration/byo-prometheus-integration.md)。

## 最常改的參數

| 參數 | 什麼時候改 |
|---|---|
| `thresholdConfig.configMaps` | 必填，用組裝步驟產生的檔案帶入 |
| `rules.mode` | 用 Prometheus Operator 時設 `operator`，會建立 ServiceMonitor |
| `rules.operator.serviceMonitor.labels` | kube-prometheus-stack 的 release 不叫 `kube-prometheus-stack` 時 |
| `networkPolicy.allowExternal` | 只准你的 Prometheus 連進來時設 `false`，並填它的 namespace 與 pod label |
| `configValidation.enabled` | 有人會繞過 CI 直接改 ConfigMap 時，開啟定期檢查 |
| `startupProbe.failureThreshold` | 設定很大、載入超過 10 分鐘時調高 |
| `logProjectionReader.enabled` | 要用 [`vector`](../vector/README.md) 把日誌分給租戶時 |

## 它建立什麼

- Deployment（兩份副本時附 PodDisruptionBudget）、Service、NetworkPolicy，都在 release 的 namespace。
- `shardOwner.enabled`（預設開）：一個 init container 把舊切片掛到 ReplicaSet 名下，讓 Kubernetes 自動回收。需要的權限與手動清理見 [conf.d 切片設計](../../docs/design/conf-d-configmap-shards.md)。
- 設定變更會讓 pod 滾動重啟，因為切片名稱帶內容雜湊。
- `kubectl rollout undo` 的範圍內，舊切片一定還在。`helm rollback` 可能回到更早，那時要先重新套用該版的切片。
