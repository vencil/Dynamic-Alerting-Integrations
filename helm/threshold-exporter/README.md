# threshold-exporter chart

> English: [README.en.md](README.en.md)

部署 threshold-exporter：把 conf.d 裡每個租戶的閾值變成 Prometheus 指標。

- **安裝指令與版本**：[元件 README「部署」](../../components/threshold-exporter/README.md#部署)
- **全部參數**：[VALUES.md](VALUES.md)
- **從舊版 chart 升級**（`thresholdConfig.tenants`、`defaults`、`existingConfigMap`）：[搬到切片](../../docs/integration/gitops-deployment.md#從舊版-chart-搬到切片)。存下的舊 values 除了 `thresholdConfig` 的舊鍵，還要刪掉兩處：`rules.operator` 底下的 `ruleLabels`、`receiverTemplate`、`secretRef`（留著會被拒絕），以及釘在舊版的 `image.tag`（留著新的 Pod 起不來）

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
| `resources` | 閾值很多，或有兩個 Prometheus 時，見[要給多少記憶體與 CPU](#要給多少記憶體與-cpu) |
| `startupProbe.failureThreshold` | 設定很大、載入超過 10 分鐘時調高 |
| `logProjectionReader.enabled` | 要用 [`vector`](../vector/README.md) 把日誌分給租戶時 |

## 要給多少記憶體與 CPU

用量看 exporter 送出多少條閾值序列。在 Prometheus 查：

```promql
max(count by(instance) (user_threshold))
```

再查表。記憶體與 CPU 要一起調：CPU 不夠時，記憶體夠也會抓取逾時。

| 序列數 | `resources.limits.memory` | `resources.limits.cpu` |
|---|---|---|
| 36,000 以下 | 預設（256Mi） | 預設（200m） |
| 90,000 | 512Mi | 500m |
| 180,000 | 1Gi | 1 |
| 360,000 | 2Gi | 2 |

- 這是兩個 Prometheus 同時抓取時的實測值。測試資料每個租戶有 36 條序列，所以 36,000 條序列大約是 1,000 個租戶。
- 程式用到記憶體上限的 75% 時會加緊回收記憶體，避免被系統終止。這個值由 chart 依上限自動算，平常不用設 `exporter.goMemLimit`；單獨調低它會讓抓取變慢。

**記憶體慢慢上升不一定是洩漏。** 看 `go_memstats_heap_objects`：持平就是程式暫時留著記憶體沒還給系統；一直上升才要[回報](https://github.com/vencil/Dynamic-Alerting-Integrations/issues)。

**啟動很久**：exporter 載入完所有設定才開始回應，花的秒數是 `da_config_initial_load_duration_seconds`。單一檔案放上千個租戶會特別慢，先拆成多個檔案；看 `da_config_max_tenants_per_file` 找出最大的檔有多少租戶。

## 它建立什麼

- Deployment（兩份副本時附 PodDisruptionBudget）、Service、NetworkPolicy，都在 release 的 namespace。
- `shardOwner.enabled`（預設開）：一個 init container 把舊切片掛到 ReplicaSet 名下，讓 Kubernetes 自動回收。需要的權限與手動清理見 [conf.d 切片設計](../../docs/design/conf-d-configmap-shards.md)。
- 設定變更會讓 pod 滾動重啟，因為切片名稱帶內容雜湊。
- `kubectl rollout undo` 的範圍內，舊切片一定還在。`helm rollback` 可能回到更早，那時要先重新套用該版的切片。
