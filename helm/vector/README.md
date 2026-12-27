# vector chart

> English: [README.en.md](README.en.md)

在每個節點讀平台元件的日誌，標上類別後送到 [`victorialogs`](../victorialogs/README.md)。也可以把每個租戶自己的稽核紀錄去除內部資訊後另存一份，讓租戶自己查。

- **全部參數**：[VALUES.md](VALUES.md)
- **部署順序、搬移、排障**：[平台日誌 runbook](../../docs/internal/platform-log-aggregation-runbook.md)
- **租戶日誌隔離的設計**：[租戶日誌隔離與投影](../../docs/design/tenant-log-isolation.md)

## 收哪些日誌

| 來源 | 標成 `log_type` | 內容 |
|---|---|---|
| federation-gateway 的 JSON 行 | `federation_audit` | 每個聯邦請求的稽核紀錄 |
| federation-gateway 的其他行 | `gateway_operational` | Envoy 自己的運作日誌 |
| tenant-api | `federation_evidence` | 只留 token 撤銷相關事件，其餘丟棄 |
| 你加的來源（`additionalSources`） | 例如 `prometheus_query_log` | 給 [`chargeback-aggregator`](../chargeback-aggregator/README.md) 用 |

它不是通用的日誌收集器，只收上面這幾個元件。`federation_evidence` 不會進到任何租戶的副本。

## 安裝

它要以 root 讀節點上的日誌，所以必須裝在自己的 namespace（Pod Security `privileged`）：

```bash
kubectl apply -f k8s/00-namespaces/namespace-vector.yaml
helm install vector ./helm/vector -n vector \
  --set victorialogs.auth.existingSecret=victorialogs-vector
```

`victorialogs-vector` 這個 Secret 的密碼要和日誌庫那邊相同，建法見 [runbook](../../docs/internal/platform-log-aggregation-runbook.md#1-deploy-順序)。

⚠️ **tenant-api 不在 `tenant-api`，或 gateway 不在 `monitoring` 時**，要設 `evidenceChannel.podNamespace` 或 `evidenceChannel.gatewayNamespace`。對不上時那一類日誌會停掉；gateway 那一項沒有告警，裝完要自己查一次有沒有資料。

## 讓租戶查自己的日誌

預設關閉。要開的地方有三處：

1. 這個 chart：`logProjection.enabled: true`，並設 `logProjection.generator.image.tag`（必填，要用含 `log-projection` 指令的 tenant-api 版本）。
2. [`threshold-exporter`](../threshold-exporter/README.md) chart：`logProjectionReader.enabled: true`，`namespace` 填這個 release 的 namespace。
3. 該租戶的 conf.d：`_log_projection: enable`。

之後增減租戶只改 conf.d，不必重新部署。只有列在 `tenantProjectionKeepFields` 的欄位會給租戶；要增加欄位先經安全審查。完整步驟與排障見 [runbook](../../docs/internal/platform-log-aggregation-runbook.md)。

## 另送一份到 SIEM

日誌庫的內容可以被改。需要不可竄改的紀錄時，用 `additionalSinks` 另送一份：

```yaml
additionalSinks:
  - name: splunk_compliance
    type: splunk_hec_logs
    inputs: [demux, federation_evidence]
    endpoint: https://splunk.example.com:8088
    default_token: ${SPLUNK_TOKEN}
extraEnv:
  - name: SPLUNK_TOKEN
    valueFrom: {secretKeyRef: {name: splunk-hec, key: token}}
```

- ⛔ `inputs` 兩個都要寫。少了 `federation_evidence`，SIEM 就收不到撤銷紀錄，而且不會有任何提示。
- SIEM 變慢或停機時，只丟掉往 SIEM 的事件，不影響日誌庫。chart 拒絕 `block` 這種會拖住日誌庫的設定。
- `${變數}` 沒有提供時 pod 起不來。變數的值不能含 `"` 或換行；設定字串裡的 `$` 要寫成 `$$`。
- 只把需要的 key 用 `extraEnv` 帶入。`extraEnvFrom` 會讓整個 Secret 的內容都能被引用。

## 改設定時要小心

- **`streamFields`**：有資料之後再改，舊資料會用不同的索引方式存放，要重新建立索引。
- **`source.extraLabelSelector`**：拿掉 tenant-api 會切斷撤銷證據，並觸發 `FederationRevocationEvidenceChannelDown`。
- **`metrics.enabled: false`**：靠 Vector 指標的告警（例如 `VectorStoreSinkDroppingEvents`）不會再觸發；開了 `logProjection` 時則直接 render 失敗。
