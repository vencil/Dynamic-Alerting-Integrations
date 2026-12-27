# federation-gateway chart

> English: [README.en.md](README.en.md)

租戶從平台外拉指標或日誌時的唯一入口：驗證 token、檢查是否已撤銷、限流、寫稽核紀錄，再轉給後端。本體是 [Envoy](https://www.envoyproxy.io/)。

- **全部參數**：[VALUES.md](VALUES.md)
- **租戶怎麼用**：[取回自己的指標與日誌](../../docs/integration/tenant-federation.md)
- **收到告警怎麼辦**：[撤銷 runbook](../../docs/internal/federation-revocation-reconciler-runbook.md)、[換簽章金鑰](../../docs/internal/federation-key-rotation-runbook.md)
- **設計**：[聯邦架構](../../docs/design/tenant-metrics-federation.md)、[ADR-404](../../docs/adr/404-tenants-pull-their-own-metrics-back.md)

## 選一種模式

| `mode` | 後端 | 還要裝 |
|---|---|---|
| `prom-label-proxy`（預設） | Prometheus、Thanos、單機版 VictoriaMetrics | [`federation-proxy`](../federation-proxy/README.md) |
| `vm-cluster` | VictoriaMetrics cluster。租戶 id 必須是 1 到 4294967295 的數字 | — |
| `victorialogs` | 平台的 [`victorialogs`](../victorialogs/README.md)，給租戶查日誌 | 要設 `jwt.audience: tenant-federation-logs` |

一個 gateway 只服務一種模式。要同時開放指標與日誌，就裝兩份，見[指標與日誌都開放](#指標與日誌都開放)。

## 安裝

需要 Kubernetes 1.29 以上，並先在 tenant-api 開啟聯邦、產生金鑰（[步驟](../../docs/internal/federation-key-rotation-runbook.md)）。

```sh
helm install federation-gateway ./helm/federation-gateway -n monitoring \
  --set-file jwt.jwks=federation-jwks.json \
  --set upstream.host=federation-proxy.monitoring.svc \
  --set auditLog.enabled=false
```

`auditLog.enabled=false` 只關掉請求指標，稽核紀錄照樣寫到 stdout。要開指標，先用 [`audit-sidecar/Dockerfile`](audit-sidecar/Dockerfile) 自行 build logrotate 映像（沒有發布現成的），再設 `auditLog.image.repository` 與 `auditLog.image.tag`。

### 指標與日誌都開放

先照上面裝好指標那份，再在**同一個 namespace** 裝第二份給日誌用：

```sh
helm install federation-gateway-logs ./helm/federation-gateway -n monitoring \
  --set fullnameOverride=federation-gateway-logs \
  --set mode=victorialogs \
  --set jwt.audience=tenant-federation-logs \
  --set-file jwt.jwks=federation-jwks.json \
  --set upstream.host=victorialogs.monitoring.svc \
  --set upstream.port=9428 \
  --set victorialogs.auth.existingSecret=victorialogs-federation-gateway \
  --set auditLog.enabled=false
```

- **名稱要以 `federation-gateway-` 開頭**，否則安裝會失敗。平台靠這個開頭認出稽核紀錄來自 gateway。
- **兩份共用同一份撤銷清單**，撤銷一次兩邊都生效。⛔ 不要把其中一份裝到別的 namespace：它拿不到清單，已撤銷的 token 仍然能用。
- **兩種 token 不能互換**。發 token 時選指標或日誌（`capability`），拿到另一個 gateway 會回 403。
- **對外各有一個網址**，Service 分別是 `federation-gateway` 與 `federation-gateway-logs`。
- 換簽章金鑰時，兩份的 `jwt.jwks` 都要更新。
- 有開[租戶日誌投影](../vector/README.md)時，把 `helm/vector` 的 `tenantProjectionRatePerTenant` 調成 `1280`（兩份 gateway 的合計；預設 640 只夠一份）。沒調的話，流量高的租戶在自己那份稽核紀錄會少幾筆，平台那份不受影響。

請求指標與告警用 `job` 標籤區分兩份，值就是 Service 名稱。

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
| `vm-cluster` | `/api/v1/…`（VictoriaMetrics 本身不支援 remote_read） | `/api/v1/rules`、`alerts`、`notifiers`，以及 `/federate` |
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

⚠️ 這個開關只擋它所在的那一份。同時裝了指標與日誌兩份時，兩個 release 都要設（或都縮到 0），並各送一個請求確認回 503。

## 稽核與指標

- 每個請求在 stdout 寫一行 JSON：租戶、token 編號、查詢內容、狀態碼、耗時。token 本身不會被記下來。要長期保存，用 [`vector`](../vector/README.md) 送到日誌庫。
- `auditLog.enabled` 開啟時，`:3903/metrics` 提供 `tenant_federation_requests_total{tenant,status}` 等指標。用 Prometheus Operator 時設 `serviceMonitor.enabled: true`。
