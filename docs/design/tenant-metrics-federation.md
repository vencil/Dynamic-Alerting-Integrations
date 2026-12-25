---
title: "租戶指標聯邦規格"
tags: [architecture, federation, multi-tenant, security, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# 租戶指標聯邦規格

> **Language / 語言：** **中文 (Current)** | [English](./tenant-metrics-federation.en.md)

> ← [返回主文件](../architecture-and-design.md)

租戶把自己的指標從平台拉回自家系統時，簽發 token、收錄白名單、gateway、proxy 與稽核的細節：欄位、數值、判定表、錯誤碼與告警門檻都在這裡。**決定了什麼、為什麼這樣選**在 [ADR-404](../adr/404-tenants-pull-their-own-metrics-back.md)；租戶會撞到的上限與回應碼在[租戶上手指南](../integration/tenant-federation.md)。

節名與 ADR-404 相同：程式註解寫「ADR-404 §Token」時，決定在 ADR 的 §Token，細節在本頁的〈Token〉。〈隔離與治理的分界〉與〈三層資源防護〉的分工只在 ADR。

## 請求路徑

VictoriaMetrics **叢集版**不經 prom-label-proxy：它本身以 URL 路徑上的 `accountID` 分租戶，gateway 的 `vm-cluster` 模式直接把 `/api/v1/` 改寫成 `/select/<tenant_id>/prometheus/api/v1/`（`tenant_id` 取自已驗證的 JWT）。這個模式有兩項限制：`tenant_id` 必須本身就是該租戶的 `accountID`（1 到 4294967295 的十進位整數，沒有名稱對照），像 `db-a` 這樣的租戶 ID 會收到 403；只轉送 `/api/v1/` 底下的路徑，其他路徑一律回 403，`/api/v1/rules`、`/api/v1/alerts`、`/api/v1/notifiers` 也不放行，因為 vmselect 設了 `-vmalert.proxyURL` 時會把它們轉給 vmalert 而不帶帳號。

各模式放行的端點另見 [federation-gateway chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/federation-gateway/README.md#supported-read-apis)（英文）。

## 資料層的租戶標籤

平台資料層的租戶標籤名是 **`tenant`**（Prometheus relabel 的 `target_label: tenant`、threshold-exporter、rule pack 一律用它）；proxy 注入的就是這個標籤（`helm/federation-proxy` 的 `tenant.label`，預設 `tenant`）。JWT 裡的租戶 claim 名是 `tenant_id`，與指標標籤是兩個獨立的命名空間，不要求一致。資料層的租戶標籤盤點見 [`federation-label-enrichment-audit.md`](../internal/federation-label-enrichment-audit.md)。

容易踩到的是原生不帶 `tenant` 的指標，例如 cAdvisor 的 `container_*`、node-exporter 的 `node_*`、kube-state-metrics 的 `kube_*`，以及從上游 Prometheus 轉進來、上游沒打標籤的指標。

## 白名單收錄檢查

- **先問 `metric{tenant!=""}`**，過濾由 TSDB（Prometheus 的時間序列資料庫）的索引完成，幾乎不花成本；非空就通過。空的再問 `metric` 本身有沒有 series。
- 每次呼叫帶 `limit=1`、回應本文最多讀 1 MiB、單次 5 秒逾時，檢查本身不會變成資源黑洞。一次 `PUT` 最多新增 30 個指標，最多 8 個檢查並行。

| 觀察結果 | 處置 | 理由 |
|---|---|---|
| 有帶 `tenant` 的 series | 通過 | 可以 federate；同一指標上沒帶 `tenant` 的平台 series 不影響 |
| 有 series，但**沒有任何**帶 `tenant` | 擋下（400），不可強制 | scrape 設定沒打標籤，federate 之後對每個租戶都是空的 |
| 過去 24 小時完全沒有 series | 警告：沒帶 `force` 回 400，帶 `force` 加理由才通過 | 剛上線的服務、一週才出現一次的稀疏指標都是合法情況；硬擋會卡死合法的白名單更新 |
| 後端連不上或逾時 | 同上一列 | 查不到不能證明指標壞了 |
| 標籤**名稱**像個資（`email`、`customer`、`user_ip` 等） | 同上一列 | 名稱推測必然不精準，交給人判斷 |

強制通過時，tenant-api 寫一行警告日誌（操作者、理由、指標），並把同樣內容寫進這次 state store 寫入的稽核事件（`state_write` 的 `notes` 欄位）。

**實際輸出。** 對一個假後端呼叫收錄檢查（`fedpolicy.AdmissionValidator.Check`）：後端裡 `http_requests_total` 有帶 `tenant` 與 `customer_email` 標籤的 series；`node_load1` 只有不帶 `tenant` 的 series；`batch_job_failures` 過去 24 小時沒有任何 series。結果：

```text
http_requests_total -> state=pass pii=[customer_email] err=<nil>
  reason: metric "http_requests_total" has series carrying the "tenant" label
node_load1 -> state=hard_block pii=[] err=<nil>
  reason: metric "node_load1" has samples but no series carries a "tenant" label; federating it would return an empty vector for every tenant — fix the scrape/relabel config first
batch_job_failures -> state=warn pii=[] err=<nil>
  reason: metric "batch_job_failures" has no samples in the last 24h0m0s — legitimate for a cold-start or sparse metric, but unverifiable; re-submit with force to proceed
```

`http_requests_total` 雖然通過，標籤名 `customer_email` 命中個資推測，所以與 `batch_job_failures` 一樣，要帶 `force` 與理由才能加進白名單；`node_load1` 不論是否帶 `force` 都會被擋。

## Token

| 項目 | 做法 |
|---|---|
| 簽發 | tenant-api `POST /api/v1/federation/tokens`，呼叫者要有該租戶的 admin 權限。只替 conf.d 恰好一個檔宣告的租戶簽發（任何深度、一檔多租戶都算）；沒有檔宣告回 404、兩個檔宣告回 409，在權限檢查之後判 |
| 簽發速率 | 每租戶每分鐘最多 5 次。這個上限保護 token store，不讓失控的 client 反覆改寫它 |
| 效期 | 預設 4 小時（`--federation-token-ttl` 或 `TA_FEDERATION_TOKEN_TTL` 可調） |
| 範圍綁定 | JWT 內含 `tenant_id` claim；gateway 只用驗證過的 claim 設定租戶 |
| 撤銷 | `DELETE /api/v1/federation/tokens/{id}` 把 `token_id` 寫進 `tenant-federation-store` ConfigMap 的撤銷集（`revoked.txt`）；gateway 掛載這份 ConfigMap，每個 worker 每 30 秒重讀一次，清單內的 token 回 403 |
| 續期 | 到期前由租戶自己重新簽發 |
| 每租戶上限 | 同時有效的 token 最多 16 個 |

**簽章金鑰**：RS256 金鑰由 `da-tools fed-key` 產生與輪替。私鑰直接輸出成 Kubernetes Secret manifest 到 stdout（不落地），公鑰寫成 JWKS（公鑰集合的 JSON 格式）給 gateway。每把公鑰的 `kid` 是它的 RFC 7638 thumbprint（公鑰的確定性指紋）；tenant-api 簽 token 時對載入的金鑰算同一個 thumbprint 填進 `kid`，gateway 的 `jwt_authn` 因此直接按 `kid` 選鑰，輪替期間 JWKS 裡有多把鑰，偽造簽章的洪水也不會放大 RSA 驗章成本。計畫性輪替與私鑰外洩的處理見 [`federation-key-rotation-runbook.md`](../internal/federation-key-rotation-runbook.md)。

## 儲存後端的查詢上限

| 後端 | 設定 | 起始值（上線後依實際查詢調整） | 說明 |
|---|---|---|---|
| Prometheus | `--query.max-samples` | 5M（可調 5M–50M；原生預設 50M） | 「1000 series × 1 天 × 30 秒抓取 ≈ 3M」之上的保守起點 |
| Prometheus | `--query.timeout` | 25s | 見下方的逾時 |
| VictoriaMetrics | `-search.maxUniqueTimeseries` | 100k（可調 50k–300k） | 撐得起叢集層級的看板面板，擋住 `count by (instance) (...)` 這類意外的高基數查詢 |
| VictoriaMetrics | `-search.maxSamplesPerQuery` | 依後端記憶體自訂，本專案沒有量過 | 單次查詢讀的樣本數上限，用途同 `--query.max-samples` |
| VictoriaMetrics | `-search.maxQueryDuration` | 25s | 見下方的逾時 |

平台自帶的 Prometheus（`k8s/03-monitoring/deployment-prometheus.yaml`）已設 `--query.max-samples=5000000` 與 `--query.timeout=25s`；超過 `--query.max-samples` 時 Prometheus 回 422。VictoriaMetrics 不是平台部署的元件，由使用它的人照上表設定。

**逾時**：儲存後端 25 秒、gateway 路由 30 秒，內短外長、不能相等；理由在 ADR 的〈儲存後端的查詢上限〉。

## Gateway 驗章、撤銷與限流

filter 依「便宜的先做」排序：

```
每 IP 限流
  → jwt_authn（RS256 驗章，按 kid 選鑰）
  → Lua（Envoy 內嵌的腳本 filter：查撤銷集；以驗證過的 claim 覆寫租戶 header）
  → 每 token 限流 → 每租戶限流
  → buffer → 稽核用 Lua
  → 並發上限用 Lua
  → router
```

- 每 token 的目標是持續約每分鐘 30 次（對應 Grafana 預設 30 秒刷新、多面板的看板），可調範圍每分鐘 15 到 60 次。chart 預設值是每個實例：每 token 突發 10 次、持續每分鐘 15 次（預設 2 個副本合計約 30 次）；每租戶突發 20 次、持續每分鐘 60 次；每 IP 突發 200、持續每秒 100 次。
- **每個 token 的並發上限**：每個 token 同時進行的查詢數，chart 預設每個實例 4 個（`inflightLimit.maxPerToken`；一個租戶的 Grafana、自管告警評估、值班查詢並行通常不超過 3）。超過的請求回 429，稽核日誌與指標記成 `rate_limited`，與限流同一桶。這道檢查是 router 之前的最後一個 filter：名額在請求真正轉出去的那一刻才佔用，被拒的請求已經走過稽核用 Lua，日誌裡看得到它查的是什麼。
  - **計數在每個 Envoy worker（處理請求的執行緒）各自進行**：Envoy 的 Lua filter 在 worker 之間沒有共用記憶體。每個 worker 分到 `maxPerToken ÷ concurrency` 無條件捨去、至少 1 個名額，一個實例上一個 token 最多 `concurrency ×` 這個數。單一連線（HTTP/2，或一條 keep-alive 連線）只落在一個 worker，只拿得到一個 worker 的份。預設 4 個、2 個 worker 時，單一連線 2 個、整個實例 4 個；`concurrency` 1 才是每實例精確的 4 個。worker 數整除不了上限時，實例上限會偏離設定值（`concurrency` 3 時是 3 個，8 時是 8 個），chart 不拒絕這類設定。
  - **gateway 自己回應的路由不佔名額**：緊急封鎖的 503、`remote_read` 的 403、日誌查詢模式預設拒絕的 403 都不轉給上游，filter 略過它們；已達上限的 token 打這些路徑，拿到的仍是原本的 403／503，不是 429。
  - **名額在回應結束時釋放**，也包括回應 header 送出之前由 gateway 產生的錯誤（路由逾時的 504、上游斷線的 503）。**client 中途斷線**（例如 Grafana 取消查詢）時，Envoy 的 Lua filter 收不到通知，名額改由租約到期釋放：每個名額在佔用 35 秒後失效（路由逾時 30 秒加 5 秒）。路由逾時涵蓋整個上游回應，超過 35 秒的名額不可能還對應一個在跑的查詢，所以計數不會洩漏。租約用的是牆上時鐘（Envoy 的 Lua filter 沒有單調時鐘），系統時間往前或往回跳都只會讓租約提早失效、短時間多放行，不會把名額鎖住。
  - **計數也是每個實例各自進行**：並發上限在 2 個副本時合計 8 個、8 個副本時 32 個。
- `prom-label-proxy` 模式下，Prometheus 的 `remote_read`（`/api/v1/read`）回 403：prom-label-proxy 無法對它注入標籤。路由前先把路徑正規化（合併重複斜線、解析 `.`／`..`、解碼 `%2F`），`/api/v1//read`、`/api/v1%2Fread` 這類變形也擋得住。

限流計數表的大小、滿了之後的行為與全部 chart 參數，見 [federation-gateway chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/federation-gateway/README.md#rate-limits-are-soft)（英文）。

## 代理注入租戶標籤

chart 的 proxy 容器參數：

```yaml {.quote src="helm/federation-proxy/templates/deployment.yaml"}
args:
  - -label={{ .Values.tenant.label }}
  # Per-tenant value comes from a gateway-set header, never the
  # client — the gateway verifies the JWT first (ADR-404 §代理注入租戶標籤).
  - -header-name={{ .Values.tenant.headerName }}
  - -upstream={{ .Values.upstream.url }}
  - -insecure-listen-address=0.0.0.0:{{ .Values.listenPort }}
  # Hardcoded, NOT values-overridable (#506 AC): -enable-label-apis
  # extends enforcement to /api/v1/labels and /api/v1/label/<name>/
  # values; without it those leak cross-tenant topology to Grafana
  # variable dropdowns. (/api/v1/series is enforced regardless.)
  - -enable-label-apis
```

預設值下 `tenant.label` 是 `tenant`、`tenant.headerName` 是 `X-Tenant-Id`。

完整的 HTTP API 面由 federation E2E（`tests/federation-e2e/test_federation_e2e.py` 的 metadata API 情境）守住：proxy 服務的端點（查詢、metadata、rules、alerts）都限縮到該租戶；它不服務的端點（`/api/v1/targets`、`/api/v1/metadata`、`/api/v1/status/config` 與 `/api/v1/status/tsdb`、admin API、`/api/v1/write`）一律不回 200。

## 稽核日誌與指標

**資料面：誰查了什麼。** 每個請求一行 JSON，欄位：`ts`、`tenant_id`、`token_id`、`account_id`（只在 [ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.md) 的日誌查詢模式有值）、`method`、`path`（不含查詢字串，避免把放在 URL 裡的 token 寫進日誌；截斷 2048 字元）、`query`、`status`（原始 HTTP 碼）、`duration_ms`、`upstream`、`response_flags`、`admitted`（請求通過每租戶限流時為 `"true"`，租戶日誌投影依它分開計額度，見 ADR-405）。

- `query`：Envoy 的存取日誌沒有讀取請求本文的變數，所以由稽核用的 Lua 統一抽出 PromQL：GET 取自查詢字串、POST 取自表單本文。buffer 與稽核 Lua 排在限流**之後**，被限流拒絕的請求不會被緩衝進 Envoy 記憶體。

日誌寫兩份：一份到 stdout（給日誌採集器，持久度等同節點的容器日誌輪替）；一份到 pod 內的 emptyDir（隨 pod 建立、隨 pod 刪除的暫存目錄），給同 pod 的 audit-metrics sidecar（Vector）讀取並產生指標，這份是暫存的指標來源，不是正式紀錄。裝了平台的 Vector 與 VictoriaLogs chart 後，stdout 那份會被收進中央日誌庫的平台分區（`0:0`），可以查詢超過 pod 生命週期的歷史。

指標 **`tenant_federation_requests_total{tenant,status}`** 由 sidecar 產生（Envoy 原生的 stats 產生不了每租戶的高基數標籤）。`status` 是 HTTP 碼的分桶：

| 值 | HTTP | 意義 |
|---|---|---|
| `ok` | 2xx | 成功 |
| `client_aborted` | 0 / 499 | client 在收到回應前中斷（例如 Grafana 切換時間範圍時取消查詢）；不是平台拒絕 |
| `rate_limited` | 429 | gateway 限流，或超過每 token 並發上限 |
| `auth_failed` | 401 / 403 | gateway 拒絕：token 已撤銷，或請求的端點不在允許範圍內。不一定是憑證問題，值班時先看請求路徑 |
| `bad_request` | 其他 4xx（含 422） | 錯誤請求；422 是儲存後端的查詢上限觸發 |
| `backend_error` | 5xx | 平台故障 |

**指標的邊界**：只計有 `tenant_id` 的請求。偽造或過期的 JWT 在 claim 注入前就被 `jwt_authn` 以 401 擋下，日誌裡沒有 `tenant_id`，不計入（它們沒有租戶，屬攻擊噪音，看 Envoy `jwt_authn` 自己的 stats）。被撤銷的 token 不同：它是合法 JWT，由撤銷集擋下回 403，計入 `auth_failed`。

告警 **`FederationRejectionRateAnomaly`**（`warning`，通知平台維運）：某租戶 10 分鐘內被拒（`rate_limited`、`auth_failed`、`bad_request`）的比例超過 50%、且被拒速率超過約每分鐘 1 次，持續 15 分鐘。規則以 `and on (tenant) tenant_metadata_info` 只評估仍在 conf.d 的租戶：已退租租戶的殘留 token 在到期前持續被 403 擋下，不會誤報。看板 `k8s/03-monitoring/federation-audit-dashboard.json` 有請求量、拒絕率與三層拒絕率的面板。

**控制面：誰授權了什麼。** 不另建儲存，用既有的兩處：

- token 的簽發與撤銷：`tenant-federation-store` ConfigMap 裡的 token 紀錄（`token_id`、`tenant_id`、`issued_by`、`issued_at`、`expires_at`）與撤銷集。撤銷或過期後，紀錄會從這裡移除；結束的 token 另記在 `tenant-federation-history` ConfigMap（預設保留 7 天、撤銷與過期各最多 500 筆，盡力保存、不保證完整；與撤銷集同一個寫入者，所以不能當撤銷的證據，見 [ADR-406](../adr/406-detecting-a-silently-undone-federation-token-revocation.md)）。
- 白名單與子集的變更：state store 的 `state_write` 稽核事件，強制通過時含理由（見 [ADR-300 §稽核](../adr/300-runtime-state-lives-in-a-configmap-state-store.md)）。

**計費**：稽核日誌只有請求次數，不能當計費依據。要計費得開儲存後端的查詢日誌（Prometheus 的 `query_log_file`、VictoriaMetrics 的查詢日誌），送進中央日誌庫，由離線管線算每個 `tenant_id` 實際掃描的 series 數與 CPU 時間。

## 實作位置

- chart：`helm/federation-proxy/`、`helm/federation-gateway/`（`files/envoy.yaml`、`files/revoked_check.lua`、`files/inflight_limit.lua`、`files/audit_extract.lua`、`files/audit-metrics.vector.yaml`）
- tenant-api：`components/tenant-api/internal/federation/`（`token/`、`fedpolicy/`、`history/`）、`components/tenant-api/internal/handler/federation/`
- 金鑰工具：`scripts/tools/ops/federation_keygen.py`
- 端到端測試：`tests/federation-e2e/`
