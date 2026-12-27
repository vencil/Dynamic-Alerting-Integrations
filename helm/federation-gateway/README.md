# federation-gateway chart

> English: [README.en.md](README.en.md)

租戶從平台外拉指標或日誌時的唯一入口：驗證 token、檢查是否已撤銷、限流、寫稽核紀錄，再轉給後端。本體是 [Envoy](https://www.envoyproxy.io/)。

- **全部參數**：[VALUES.md](VALUES.md)
- **租戶怎麼用**：[拉指標](../../docs/integration/tenant-federation.md)、[查日誌](../../docs/integration/tenant-log-query.md)
- **收到告警怎麼辦**：[撤銷 runbook](../../docs/internal/federation-revocation-reconciler-runbook.md)、[換簽章金鑰](../../docs/internal/federation-key-rotation-runbook.md)
- **設計**：[聯邦架構](../../docs/design/tenant-metrics-federation.md)、[ADR-404](../../docs/adr/404-tenants-pull-their-own-metrics-back.md)

## 選一種模式

| `mode` | 後端 | 還要裝 |
|---|---|---|
| `prom-label-proxy`（預設） | Prometheus、Thanos、單機版 VictoriaMetrics | [`federation-proxy`](../federation-proxy/README.md) |
| `vm-cluster` | VictoriaMetrics cluster。租戶 id 必須是 1 到 4294967295 的數字 | — |
| `victorialogs` | 平台的 [`victorialogs`](../victorialogs/README.md)，給租戶查日誌 | 要設 `jwt.audience: tenant-federation-logs` |

⚠️ 一套 tenant-api 目前只能配一個 gateway，指標與日誌要擇一。資源名稱固定，同一個 namespace 裝不下第二份；裝到別的 namespace，那一份拿不到撤銷清單，已撤銷的 token 仍然能用。

## 安裝

需要 Kubernetes 1.29 以上，並先在 tenant-api 開啟聯邦、產生金鑰（[步驟](../../docs/internal/federation-key-rotation-runbook.md)）。

```sh
helm install federation-gateway ./helm/federation-gateway -n monitoring \
  --set-file jwt.jwks=federation-jwks.json \
  --set upstream.host=federation-proxy.monitoring.svc \
  --set auditLog.enabled=false
```

`auditLog.enabled=false` 只關掉請求指標，稽核紀錄照樣寫到 stdout。要開指標，先用 [`audit-sidecar/Dockerfile`](audit-sidecar/Dockerfile) 自行 build logrotate 映像（沒有發布現成的），再設 `auditLog.image.repository` 與 `auditLog.image.tag`。

## 上線前檢查

- ⛔ **撤銷清單要在同一個 namespace**。tenant-api 裝在別處時，把它的 `federation.store.namespace` 設成這個 chart 的 namespace；[`federation-reconciler`](../federation-reconciler/README.md) 也要裝在這裡。設錯時 gateway 照樣啟動，但**已撤銷的 token 仍然能用**。想改成拒絕啟動，設 `preflight.mode: enforce`。
- **`network.xffTrustedHops`**：前面有幾層負載平衡器就設多少。設錯時所有人共用同一個 IP 額度，一個租戶就能讓大家都收到 429。
- **`networkPolicy.upstreamPort`**：後端 Service 的 port 和 pod 的 port 不同時要設。

## 撤銷

撤銷約 1 到 2 分鐘內生效。撤銷清單的檔案不見時（`revokedSet.onMissing`）：

| 值 | 已載入過清單的 worker | 剛啟動、沒載入過的 worker |
|---|---|---|
| `keep`（預設） | 沿用舊清單 | 放行所有未過期的 token |
| `deny` | 沿用舊清單 | 所有請求回 503 |
| `allow` | 清空清單 | 放行所有未過期的 token |

三種都會發告警。

## 可用的查詢 API

沒列出的路徑，在 `vm-cluster` 與 `victorialogs` 模式一律回 403。

| 模式 | 可以用 | 明確拒絕（403） |
|---|---|---|
| `prom-label-proxy` | `/api/v1/query`、`query_range`、`series`、`labels`、`label/<name>/values`，以及 `/federate` | `/api/v1/read`（remote_read） |
| `vm-cluster` | `/api/v1/…`，含 remote_read | `/api/v1/rules`、`alerts`、`notifiers`，以及 `/federate` |
| `victorialogs` | `victorialogs.allowedEndpoints` 列出的 LogsQL 查詢端點 | `/select/logsql/tail`、`/insert/*`、`/select/tenant_ids` |

`victorialogs` 模式另有筆數上限 `victorialogs.maxQueryLimit`（預設 1000）：`/select/logsql/query` 一定要帶 `limit`，否則回 400；`field_values` 與 `stream_field_values` 沒帶時自動補上。

## 限流只是近似值

三種限流都是**每個 gateway 副本各算各的**，N 個副本的實際上限約是設定值的 N 倍。真正的硬上限要設在後端（例如 Prometheus 的 `--query.max-samples`）。

| 限流 | 參數 | 計數表滿了會怎樣 |
|---|---|---|
| 每個租戶 | `rateLimit.perTenant` | 不會滿 |
| 每個 token | `rateLimit.perToken` | 最久沒用的 token 額度重新算起，仍受租戶上限約束。表大小是 `maxDynamicDescriptors`（65536） |
| 每個 IP | `rateLimit.perIp` | 同上（10000）。這一層在驗 token 之前，不要調大，否則偽造的請求會吃掉記憶體 |

另外 `inflightLimit.maxPerToken`（預設 4）限制一個 token 同時進行的查詢數，超過回 429。它由各 worker 平分，`concurrency` 不能整除它時，實際上限會和設定值不同；用戶端斷線後，名額最多再佔 35 秒。

## 緊急全部擋下

設 `emergencyGlobalBlock: true` 並 `helm upgrade`，沒被前面檢查擋下的請求都回 503，後端不再收到流量，pod 不會重啟循環。約 3 分鐘生效。等不及就把 Deployment 縮到 0，但會中斷進行中的請求，事後要記得改回來。

## 稽核與指標

- 每個請求在 stdout 寫一行 JSON：租戶、token 編號、查詢內容、狀態碼、耗時。token 本身不會被記下來。要長期保存，用 [`vector`](../vector/README.md) 送到日誌庫。
- `auditLog.enabled` 開啟時，`:3903/metrics` 提供 `tenant_federation_requests_total{tenant,status}` 等指標。用 Prometheus Operator 時設 `serviceMonitor.enabled: true`。
