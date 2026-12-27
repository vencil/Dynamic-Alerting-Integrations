---
title: "租戶日誌隔離與投影規格"
tags: [architecture, federation, multi-tenant, logs, security, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# 租戶日誌隔離與投影規格

> **Language / 語言：** **中文 (Current)** | [English](./tenant-log-isolation.en.md)

> ← [返回主文件](../architecture-and-design.md)

租戶在平台上查自己的日誌時，稽核列怎麼進租戶分區、gateway 擋下哪些查詢、AccountID 怎麼配發與還原：判準、欄位、預設值與範例都在這裡。**決定了什麼、為什麼這樣選**在 [ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.md)。

節名與 ADR-405 相同：程式註解寫「ADR-405 §平台副本與租戶副本」時，決定在 ADR 的那一節，細節在本頁的同名節。〈租戶分區隔離〉、〈注入前驗證 AccountID〉、〈寫入時只留白名單欄位〉、〈Token〉與〈這套檢查擋不住的〉只在 ADR。

維運步驟與告警處置見[日誌平台 runbook](../internal/platform-log-aggregation-runbook.md)，租戶端的用法見[租戶日誌查詢指南](../integration/tenant-log-query.md)。

## 日誌進入端的契約

蓋章失效的偵測以告警 `TenantProjectionStampMissing` 回報。目前會進租戶分區的只有 gateway 的 `federation_audit` 列，而這些列有 `account_id` 欄位：Envoy 把它從日誌 token 驗過章的 claim 寫進稽核 JSON，指標 token 沒有這個 claim，那一欄是空的。一列同時符合兩個條件就該進分區：

- `account_id` 合法：1000 到 2³²−1 的整數，寫成 JSON 數字或純十進位字串（比 gateway 的檢查嚴：gateway 還接受 `"1000.0"`、`"0x3E8"`，這裡不接受）；
- 請求真的被轉給日誌庫（稽核列的 `upstream` 有值）。gateway 自己回掉的請求，例如拿已撤銷 token 得到的 403，沒有讀到任何日誌，不算。

符合條件卻沒進分區的列，每一次都是錯，不必跟歷史量比較。Vector 從分流後的同一份事件旁接一個只讀的檢查，數出兩種情況：

| `reason` | 條件 | 常見原因 |
|---|---|---|
| `not_projected` | `federation_audit` 列，`tenant_id` 空白或未投影 | 租戶已拿到日誌 token，conf.d 還沒開 `_log_projection: enable` |
| `origin_rejected` | 列因來源 pod 不符 gateway 的 workload 名而被改判為 `suspicious_audit` | 偽造的列；或名稱前綴設錯，連真 gateway 也被擋，所有租戶分區都會變空 |

範例（只有 `tenant-alpha → 1000` 被投影；`tenant-gamma` 在帳本（tenant-api 記錄哪個租戶配到哪個 AccountID 的紀錄）有 1002 但沒開旗標。每一列對應 `helm/vector/tests/projection_tests.yaml` 一個 `stamp-miss:` 測試）：

```text
{"tenant_id":"tenant-alpha","account_id":"1000","status":200,"upstream":"10.42.7.13:9428"}   → 進 AccountID 1000，不計
{"tenant_id":"tenant-gamma","account_id":"1002","status":200,"upstream":"10.42.7.13:9428"}   → 只在 0:0，計為 not_projected
{"tenant_id":"tenant-gamma","account_id":"","status":200,"upstream":"10.42.7.13:9428"}       → 指標 token 的列，不計
{"tenant_id":"tenant-gamma","account_id":"1002","status":403,"upstream":null}                → gateway 自己回掉，不計

vector_tenant_projection_stamp_missed_events_total{reason="not_projected"} 1
vector_tenant_projection_stamp_missed_events_total{reason="origin_rejected"} 0
```

兩種 `reason` 的計數在 Vector 啟動時就以 0 出現，所以第一列就看得出計數的增加。告警在一小時內計數有任何增加時觸發；Vector pod 換新後，新的計數一出現就大於 0 也算。一列就維持一小時，所以少查日誌的租戶不會時響時停。處置見 [runbook §8.7](../internal/platform-log-aggregation-runbook.md#87-fan-out-韌性--資源隔離gemini-894)。

**看不到的**：

- 從不查日誌的租戶沒有列可數；同一租戶用指標 token 產生的列不計。
- 列被投影到**錯的**分區不算「落進 `0:0`」：Vector 照對照表蓋章，不看 claim。
- 投影 VRL（Vector 的轉換語言）執行錯誤、產生器沿用舊設定、租戶 sink 丟棄 batch 各有自己的告警。
- 沒有已驗證身分、卻對映不到 AccountID 的列只由 `TenantProjectionFanoutDiscardSpike` 以「高於自己一天平均三倍」偵測，量小或長期存在的落差會被併入基準而不觸發。

偽造 `account_id` 最多造成誤報：蓋章只看 `tenant_id` 與對照表。

## 租戶自選的可見度子集

- **存在哪裡**：tenant-api 的 state store（見 [ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.md)），每個租戶一筆 `_log_visibility.<tenant>.yaml`。經 `GET`／`PUT /api/v1/tenants/{id}/federation/log-visibility` 讀寫；`PUT` 要該租戶的 admin，與簽發 federation token 同一個門檻。
- **可選的欄位**：`tenantProjectionKeepFields` 扣掉四個永遠保留的欄位：`tenant_id`、`log_type`（分區的身分，也是 stream field）、`timestamp`（事件時間）與 `log_event_id`（值班回 `0:0` 找完整那一列的關聯鍵）。這四個列在 `tenantProjectionAlwaysVisibleFields`，覆寫會讓 chart 渲染失敗：tenant-api 把其餘欄位全部開放給租戶選，改了這組就會在 tenant-api 不知情下蓋掉租戶的選擇。`status` 雖是 stream field 仍可拿掉，拿掉後新寫入的列沒有這個 stream 標籤，以 `status` 過濾查不到它們。
- **讀不懂的輸入不會變成「全部欄位」**：最寬的選擇是「回到預設」，所以 tenant-api 拒絕不在可選清單上的欄位、重複欄位與永遠保留的欄位，也拒絕任何可能被寬鬆解析讀成 `fields: null` 的請求（沒有 `fields` 鍵、鍵名拼錯或大小寫不同、多出其他鍵、物件後面還有資料）。回到預設必須明寫 `{"fields": null}`。已存的紀錄缺 `fields` 鍵、有未知的鍵或是空白，視為損壞，`GET` 回 500。
- **沒選就是平台預設**：沒有紀錄或 `fields: null`，保留平台策展的全部欄位，包括日後新增的欄位。`fields: []` 只留四個永遠保留的欄位。
- **在寫入時強制**：產生 Vector 設定的產生器（見〈平台副本與租戶副本〉）以 tenant-api 自己的解析讀出每個租戶的選擇，填進設定裡的租戶 → 欄位對照表；紀錄損壞或列了可選清單以外的欄位，整次不寫、沿用上一份。投影重建每一列時仍只走 `tenantProjectionKeepFields`，不在選擇裡的欄位不複製，重新組成的 `message` 也只由留下的欄位組成。白名單外的欄位沒有任何路徑能經選擇加進來。代價同上一節：改選擇只影響之後寫入的列。

租戶端怎麼呼叫、回應長什麼樣子見[租戶日誌查詢指南 §5.1](../integration/tenant-log-query.md#51-選擇你的副本要保留哪些欄位)。

**範例**：租戶 `tenant-beta`（AccountID 1001）只保留 `status` 與 `path`。

```text
# 1. 租戶的選擇（tenant-api）
PUT /api/v1/tenants/tenant-beta/federation/log-visibility
{"fields": ["status", "path"]}

# 2. 產生器填進 Vector 設定的兩張對照表
account_map = {"tenant-alpha":1000,"tenant-beta":1001}
visible_map = {"tenant-beta":["status","path"]}

# 3. gateway 寫出的一筆稽核列
{"tenant_id":"tenant-beta","token_id":"tok-b","method":"GET","path":"/select/logsql/query",
 "query":"_time:5m secret-term","status":200,"duration_ms":7,"upstream":"10.42.7.13:9428","response_flags":"-"}
```

寫進 tenant-beta 分區的那一列只有 `tenant_id`、`log_type`、`log_event_id`、`timestamp`、`status`、`path`，加上由投影後的欄位重組的 `message`；投影注入的 `account_id` 供驗證、限流與渲染 `AccountID` header 使用，由 sink 在寫入前移除，不存成列的欄位，但 `message` 裡有它的值。`query`、`method`、`token_id`、`duration_ms`、`response_flags` 都不在，`message` 裡也找不到 `secret-term` 或 `tok-b`。`upstream` 不在白名單上，本來就不會出現。`0:0` 的平台副本保留全部欄位。這組輸入與斷言是 `helm/vector/tests/projection_tests.yaml` 的 `tenant-beta's visibility selection narrows its copy` 測試；第 2 步是 tenant-api 的 `log-projection render` 對固定測試資料（`helm/vector/tests/projection-fixture/`）填出的設定原文。

## 平台副本與租戶副本

- **關聯鍵** `log_event_id` 是 UUIDv7（帶時間序的隨機識別碼），怎麼用它找回完整那一列見 [runbook §8.4](../internal/platform-log-aggregation-runbook.md#84-log_event_id-跨分區-join-sop淨化不拉長-mttr)。
- **退回**：關掉某租戶的 `_log_projection`，產生器下一次讀取後就不再寫它的分區；關掉 chart 的 `logProjection`，Vector 回到不含租戶投影的設定。

**產生器**：

- **誰產生**：一個獨立的產生器，在 Vector 的 release namespace 以單副本 Deployment（`<vector>-log-projection`，更新時先停舊的再起新的）執行 `tenant-api log-projection run`，定期（預設 30 秒）經 Kubernetes API 唯讀讀取帳本、可見度紀錄（tenant-api 的 state ConfigMap）與 conf.d。conf.d 可能切成多份以內容雜湊命名的 ConfigMap（[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)），所以產生器先讀 exporter 的索引 ConfigMap（`threshold-config-index`，列出 exporter 所掛的 ConfigMap 名字），再逐一讀清單上的 ConfigMap。帳本與可見度紀錄用 tenant-api 自己的解析函式，conf.d 用 threshold-exporter 的載入器，所以同一份輸入只有一種讀法。
- **權限**：產生器有自己的 service account，只有三項：對 state ConfigMap 的 `get`（Vector chart 建的 Role）；對索引與它列出的那些名字的 `get`（threshold-exporter chart 建的 Role，因為名字只有掛載它們的那張 chart 寫得出來）；對自己 namespace 裡唯一一個輸出 ConfigMap（`<vector>-projection`）的 `get` 與 `update`。Vector DaemonSet 的 service account 不讀任何 ConfigMap。
- **產生什麼**：chart 把 Vector 設定渲染成樣板，VRL（Vector 的轉換語言）與路由條件全寫在樣板裡，租戶資料的位置是佔位符（租戶 → AccountID、租戶 → 自選欄位兩張對照表）。產生器只填資料、不寫邏輯；多一個租戶只多對照表裡的一項。
- **寫到哪裡**：結果寫進輸出 ConfigMap 的 `vector.yaml`，同一次寫入一併更新 `accounts.json`（寫過的每一組租戶 → AccountID）與註記 `dynamic-alerting.io/log-projection-config-hash`。寫入對讀到的 resourceVersion 做 Update，也就是 compare-and-swap（先比對版本、相同才寫入）；結果與已存的相同就不寫。chart 渲染這個 ConfigMap 時不帶資料，`helm upgrade` 或 GitOps 同步不會蓋掉產生器寫的內容。
- **怎麼生效**：每個 Vector Pod 把輸出 ConfigMap 整個掛成 `/etc/vector` 目錄（不用 subPath：以 subPath 掛的檔案不會隨 ConfigMap 更新），以 `--watch-config-method=poll` 每 `logProjection.watchPollIntervalSeconds`（預設 15 秒）檢查一次。一次變更的生效時間是產生器的間隔，加上 kubelet 同步 ConfigMap 的延遲（約一分鐘），再加上一次 poll 間隔。
- **怎麼確認 Vector 載入了**：新設定無效時 Vector 拒絕載入、繼續跑舊設定，而且不輸出失敗計數，所以比對雜湊。產生器把整份設定 SHA-256 的前 16 個十六進位字元填進樣板的 `__DA_CONFIG_HASH__`；每個 Vector Pod 輸出 `vector_projection_config_info{config_hash}`（它正在跑的設定），產生器輸出 `da_log_projection_config_info{config_hash}`（ConfigMap 裡的設定）。某個 Pod 連續 10 分鐘沒有帶產生器那個雜湊的序列，`LogProjectionConfigNotLoaded` 告警。這個比對讀 Vector 的指標，所以 `logProjection.enabled` 需要 `metrics.enabled`，沒開時 chart 渲染失敗。
- **出錯時往哪邊錯**：輸入讀不到或不能用，不寫、沿用上一份；結果裡某租戶的號碼與 `accounts.json` 記錄的不同、或某號碼記錄上屬於別的租戶，整次拒收（帳本不會這樣變，出現就代表讀到的不是帳本）。輸出 ConfigMap 還沒有任何設定、又沒有可用的輸入時，才寫出不含任何租戶的設定（只有 `0:0`）。產生器停擺時，每個 Vector Pod 照舊跑最後一份設定。這些情形各有 `LogProjection*` 告警。

啟用方式見 [runbook §8.2](../internal/platform-log-aggregation-runbook.md#82-啟用logprojection-與-confd-的-_log_projection)；指標與每個告警的處置見 [runbook §8.9](../internal/platform-log-aggregation-runbook.md#89-log-projection-產生器的觀測與復原)。

**所有租戶共用一個 sink，header 逐筆渲染**（sink 是 Vector 把事件送出去的輸出端）。租戶副本經 `tenant_valid`（只放行整數且 ≥ 1000 的 `account_id`）、`tenant_fair`（每租戶限流）送進同一個 `http` sink `vl_tenant`，寫 VictoriaLogs 的 jsonline 端點；`AccountID` header 由每筆事件的 `account_id` 渲染，`account_id` 本身不存成列的欄位。

- **不會混批**：Vector 的 `http` sink 依渲染後的（URI, headers）分組成批，每個請求只來自一組。`tests/shared/test_vector_tenant_sink_headers.py` 以釘住的 Vector 版本抓包驗證：兩個租戶的列交錯送入，sink 送出兩個請求，一個帶 `AccountID: 01000`、內含的列都屬 1000，另一個帶 `AccountID: 01001`；`account_id` 為 `""`、`999`、字串 `"1005"`、物件或布林的列一個請求都不產生。
- **Header 寫成 `0` 加上帳號**（例如 `01008`）：Vector 不接受整個 header 只是一個事件欄位的模板，加上字面前綴就不需要它的 `dangerously_*` 開關；VictoriaLogs 以十進位解析，`01008` 就是 1008。`account_id` 原樣進 header，空字串會渲染成 `0`、寫進 `0:0`，所以 `tenant_valid` 只讓帳本形狀的值通過，是第二道防線。
- **每租戶限流**：gateway 為每個請求寫一列稽核，被 429 擋下的也算，所以單一租戶灌量就能塞滿所有租戶共用的 buffer。`tenant_fair` 依 `account_id` 與列的類別給額度 `tenantProjectionRatePerTenant`（預設 640）。Vector 的 throttle 是 GCRA 令牌桶：先可突發 640 列，之後每 60 秒 ÷ 640（約 93.75 毫秒）補回一列。預設值是**一個** gateway release 每租戶最多放行的量：(突發 20 + 每分鐘補充 60) × 最多 8 個 Envoy 副本；指標與日誌各裝一個 gateway release 時要乘上 release 數（640 × 2 = 1280）。每個租戶有兩份額度，一份給 gateway 標記為 `admitted`（通過了每租戶限流）的列，一份給被擋下的列，所以被擋的洪水不會擠掉放行請求的列；代價是每租戶最壞為兩倍。額度以 Vector 處理的時間計，停機後一次讀回的積壓仍可能超過。超過的列只從租戶副本丟掉，`0:0` 不受限流。`tests/helm/test_vector_tenant_throttle_parity.py` 比對兩個 chart 的預設值。

整條管線的圖見 [runbook §8.1](../internal/platform-log-aggregation-runbook.md#81-fan-out雙寫非搬移拓樸)；調整限流與 buffer 見 [runbook §8.7](../internal/platform-log-aggregation-runbook.md#87-fan-out-韌性--資源隔離gemini-894)。

## 三層資源防護

### 儲存後端的查詢上限

`helm/victorialogs` 的預設值，渲染成 VictoriaLogs 的 `-search.*` 旗標：

```yaml {.quote src="helm/victorialogs/values.yaml"}
search:
  # ...
  maxQueryTimeRange: "7d"
  # ...
  maxQueryDuration: "25s"
  # ...
  maxConcurrentRequests: 6
  # ...
  maxQueueDuration: "10s"
```

`maxQueryTimeRange` 擋沒有時間過濾或範圍過寬的查詢，是日誌的主要防護；`maxQueryDuration` 要短於 gateway 的 30 秒逾時，讓內層先放棄；`maxConcurrentRequests` 限制同時執行的查詢數，保護記憶體；`maxQueueDuration` 是並發滿時排隊的上限。

怎麼調整見 [runbook §8.5](../internal/platform-log-aggregation-runbook.md#85-victorialogs-layer-1-查詢護欄)。

### Gateway 限流

沿用 ADR-404 的每 IP、每 token、每租戶限流，以及每個 token 同時進行的查詢數上限（預設每個 gateway 實例 4 個；超過回 429，記成 `rate_limited`）。並發上限對日誌特別有用：VictoriaLogs 邊掃邊回傳，名額要到回應傳完才釋放，一個 token 同時掛著的長查詢因此有上限。gateway 的 audit-metrics sidecar 另產生 `tenant_log_query_requests_total{account_id,project_id,status}`。

限流與並發上限都是每個 Envoy 實例各算各的：gateway 自動擴展到 2–8 個副本時，單一 token 實際放行的量約是設定值乘上副本數（細節見[租戶指標聯邦規格](tenant-metrics-federation.md#gateway-驗章撤銷與限流)）。叢集層級的後盾是儲存後端的 `maxConcurrentRequests`：不論 gateway 有幾個副本，實際同時執行的查詢數都有上限。這是緩解，不是根治。

指標、延遲分布與 dashboard 見 [runbook §8.8](../internal/platform-log-aggregation-runbook.md#88-租戶日誌查詢可觀測層adr-405-609-pr-4)。

### 查詢端點白名單

VictoriaLogs 的查詢端點逐一列名放行，不用前綴比對。`helm/federation-gateway` 的 `victorialogs.allowedEndpoints` 預設放行 `/select/logsql/` 下的 `query`、`hits`、`facets`、`stats_query`、`stats_query_range`、`streams`、`stream_ids`、`stream_field_names`、`stream_field_values`、`field_names`、`field_values`，其餘（包括 `/select/logsql/tail`、`/insert/*` 與任何新端點）一律 403。比對時只容許結尾多一個斜線，子路徑與相似名稱的兄弟端點都擋。路由前先把路徑正規化（包括解碼 `%2F`），`/select/logsql%2Fquery` 這類變形繞不過去。

**`limit` 上限。** VictoriaLogs 對 `/query`、`field_values`、`stream_field_values` 三個端點都把沒帶、空值或 `0` 的 `limit` 當成「不限筆數」。所以 gateway 限制它們的 `limit`，上限是 `victorialogs.maxQueryLimit`（預設 `1000`，三個端點共用）：

| 請求 | `/query` | `field_values`、`stream_field_values` |
|---|---|---|
| 剛好一個 `limit`，值是 `1` 到上限的十進位整數 | 原樣轉送 | 原樣轉送 |
| 沒帶 `limit`，或在 URL 帶一個全為 `0` 的 `limit` | `400` | 在 URL 改成 `limit=<上限>` 再轉送 |
| POST body 裡帶 `limit=0` | `400` | `400` |
| 空值、負數、帶正負號、非整數、超過上限 | `400`，內文寫明上限 | `400` |
| `limit` 出現兩次以上（URL 與 POST body 合計；百分比編碼的參數名稱如 `%6Cimit` 也算） | `400` | `400` |
| POST body 不是 `application/x-www-form-urlencoded`，或帶 `Content-Encoding` | `415` | `415` |

`/query` 為什麼拒絕、不補值，理由在 ADR。其餘規則：

- **另外兩個端點補值**：Grafana 的 VictoriaLogs data source 在變數的筆數設成 `0` 或沒有設定時，呼叫 `field_values` 不帶 `limit`；拒絕會讓這些變數與下拉選單失效。被截斷的候選值清單可以接受，被截斷的稽核紀錄不行。補值寫進 URL：VictoriaLogs 在 body 沒有 `limit` 時讀 URL，所以日誌庫只會看到一個 `limit`。body 裡的 `limit=0` 會壓過 URL 的值，gateway 不改寫 body，所以這種情況拒絕。
- **也看 POST body**：VictoriaLogs 讀參數時 POST 的 form body 優先於 URL。只看 URL 的話，「URL 帶小 `limit`、body 帶大 `limit`」就能繞過。檢查放在 body 緩衝之後、每 token 並發上限之前的 Lua filter（`files/query_limit.lua`；被它拒絕的請求不佔並發名額），gateway 讀不懂的 body 直接拒絕，不留 gateway 與日誌庫讀到不同值的空間。重複的 `limit` 也因此拒絕：不同解析器可能取第一個或最後一個。
- **查詢文字裡的 `| limit N` 不必檢查**：VictoriaLogs 把請求的 `limit` 接在租戶自己所有 pipe 的最後面，租戶的 `| limit` 只能讓結果更少。
- 被拒的請求仍會寫進稽核日誌，並計入 `tenant_log_query_requests_total{status="bad_request"}`。

租戶端的寫法與範例見[租戶日誌查詢指南 §4.1](../integration/tenant-log-query.md#41-可用的-endpointdefault-deny-白名單) 與 [§4.2](../integration/tenant-log-query.md#42-limit-規則selectlogsqlquery-必須帶field_values-會補上)。

## 稽核

- `TenantLogQueryRejectionRateAnomaly`（`warning`）：某個 AccountID 10 分鐘內被拒的比例超過 50%、且被拒速率超過約每分鐘 1 次，持續 15 分鐘。稽核列只有數值 `account_id`、沒有租戶名稱，所以不像 ADR-404 的告警那樣以 `tenant_metadata_info` 限縮到仍存在的租戶，改用速率下限避免閒置租戶的單次異常觸發。
- 投影管線另有告警：`TenantProjectionMappingErrors`（淨化時執行錯誤而丟列）、`TenantProjectionStampMissing` 等，處置見 [runbook §8.7](../internal/platform-log-aggregation-runbook.md#87-fan-out-韌性--資源隔離gemini-894) 與 [runbook §8.9](../internal/platform-log-aggregation-runbook.md#89-log-projection-產生器的觀測與復原)。

## AccountID 配發規則

**兩個配發入口**：

- 租戶第一次簽日誌 token（`POST /api/v1/federation/tokens`，`capability=logs`）時，tenant-api 先取得它的 AccountID，沒有就當場配發，再簽 token。呼叫者要有該租戶的 admin，且租戶要在 conf.d 宣告過。已有號碼的租戶拿回原號碼，不寫入。
- 平台管理員（不限於組織範圍的 `*` admin）以 `POST /api/v1/federation/accounts/backfill` 一次替 conf.d 所有還沒有號碼的租戶配號，一次寫入；依租戶 ID 排序後配發，重跑不會再配。

平台工程師的配發紀律見[租戶日誌查詢指南 §2.1](../integration/tenant-log-query.md#21-accountid-配發tenant-api單調永不回收)。

**衝突的判準**：

- 讀帳本時，任何已配發的號碼大於等於 `next_account_id`、小於 1000，或兩個租戶持有同一個號碼，視為損壞，拒絕配發。
- 帳本空白或遺失、而 conf.d 已有租戶時，拒絕配發，開機時拒絕啟動。第一次啟用聯邦時也是這個狀態，用 `tenant-api state init-registry` 建立帳本（見下節）。
- 開機時比對仍有效的日誌 token：token 的 `account_id` 大於等於 `next_account_id`、帳本沒有該租戶，或與帳本對該租戶的配發不同，拒絕啟動。
- 投影產生器發現結果裡某租戶的號碼與它寫過的不同，整次拒收（見〈平台副本與租戶副本〉）。
- 還原備份經 `tenant-api state restore` 合併，同一租戶在兩處的號碼不同、或同一個號碼屬於兩個租戶，整次拒絕（見下節）。

### 單調性靠什麼守

寫入的順序（先預留高水位、再寫帳本）與理由在 ADR。

- **高水位**：配發過的最大 AccountID，記在 federation token store ConfigMap（`tenant-federation-store`）的 annotation `tenant-api.vibe/account-id-high-water`，旁邊的 `…-base` 記下預留當時帳本的 `next_account_id`。用 annotation 而不用 data key，是因為 federation-gateway 把這份 ConfigMap 的 data 整份掛進 pod。
- **每次配發前、以及開機時比對**帳本的 `next_account_id`：

  | 狀況 | 意思 | 處置 |
  |---|---|---|
  | 高於高水位 | 帳本涵蓋所有已配發的號碼 | 照常；高水位若落後就補齊 |
  | 介於 base 與高水位之間 | 上一次預留沒寫進帳本：寫入失敗，或剛好那次寫入被蓋回。一次 backfill 算一次預留 | 跳過整段再配發，不會重發任何號碼 |
  | 低於 base | 帳本倒退到更早的狀態 | 拒絕配發，開機時拒絕啟動，直到經 `tenant-api state restore` 合併 |

  已有號碼的租戶照常取得原號碼。

**還原備份一律經 `tenant-api state restore`**（操作與其他紀錄怎麼還原見 [ADR-300 §備份與還原](../adr/300-runtime-state-lives-in-a-configmap-state-store.md)），帳本只合併、不覆蓋：配發取現行帳本、備份、有效日誌 token 三者的聯集。`next_account_id` 取下列最大值，只升不降：現行計數器、備份計數器加上安全邊際、聯集中最大號碼 + 1、高水位 + 1。安全邊際預設是 conf.d 租戶數的兩倍、至少 10000，可用 `--account-id-margin` 指定。它涵蓋「兩份 ConfigMap 一起從同一份備份還原」：這時高水位與 token 紀錄也一樣舊，備份之後配發的號碼沒有任何地方記得，只能整段跳過（etcd 還原快照時用 `--bump-revision` 把版本號往前跳一大段，處理的是同一個問題）。邊際加在備份的計數器上，所以同一份備份還原兩次，第二次不會再變。帳本空白但高水位還在（重新安裝）時，用 `state restore --no-backup` 只合併現行帳本、token 與高水位。

**第一次啟用聯邦時的帳本**用 `tenant-api state init-registry` 建立：沒有配發，`next_account_id` 是 1000 加上同一個預設安全邊際，所以第一個號碼不低於 11000。下列任一成立就拒絕、什麼都不寫：帳本有內容（不論能不能解析）、conf.d 還留著舊位置的帳本檔、有高水位、有效日誌 token 帶著 `account_id`、token store 讀不到，或 conf.d 有讀不出租戶的檔（邊際會算少）。以前啟用過聯邦的平台要用 `state restore`。操作步驟見 [tenant-api 維運操作](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#已有租戶的平台第一次啟用-federation)。

指令與逐步操作見 [tenant-api 維運操作](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#state-store-的備份與還原)。

**範例**：

```text
# 現行帳本                  # 一週前的備份
next_account_id: 1002      next_account_id: 1001
allocations:               allocations:
  t-a: 1000                  t-a: 1000
  t-b: 1001
# 高水位：1001（預留時帳本 next 為 1001）
```

- 用 `kubectl apply` 把備份蓋回後，帳本 `next_account_id` 變成 1001，等於高水位的 base，屬「上一次預留沒寫進帳本」：下一個要日誌 token 的租戶 `t-c` 拿到 1002，跳過 1001，不會讀到 `t-b` 的日誌。備份若更舊（計數器低於 base），配發一律拒絕，直到還原。
- 改經 `state restore`（預設邊際 10000）合併：帳本保有 `t-b: 1001`，`next_account_id` 變成 11001，`t-c` 拿到 11001。

這組數字由 `components/tenant-api/internal/federation/account/highwater_test.go` 的 `TestADR405Example` 逐一驗證。

## 後果與已知限制

採用前要知道的限制在 [ADR-405 §後果與已知限制](../adr/405-tenants-query-their-own-logs-on-the-platform.md#後果與已知限制)；這裡是細節，以及只影響維運的限制。

**查詢**

- **沒有 `limit` 規定的端點能回傳什麼**：`stats_query`、`stats_query_range` 以 `by (_msg)` 分組時每個不同的日誌本文是一列；`hits` 帶 `field=_msg` 時每個不同的日誌本文是一條時間序列；`facets` 的每欄位筆數與長度預設可用請求參數調高；`streams`、`stream_ids` 不帶 `limit` 就全部回傳；`field_names`、`stream_field_names` 只回欄位名稱。
- **`/query` 的 `offset` 沒有上限。** 回傳筆數仍不超過 `limit`，但 VictoriaLogs 把 `offset X | limit Y` 改寫成取前 X+Y 筆的排序，很大的 `offset` 花的是排序記憶體。
- **查詢文字裡的 `| limit` 抬不高上限，靠的是 VictoriaLogs 的行為。** gateway 的 E2E 用模擬日誌庫，驗不到「請求的 `limit` 是最後一個 pipe」；升級 VictoriaLogs 時要對照原始碼重新確認。
- **限流與每 token 並發上限在多副本下都會放大。** 持續觸發時再評估以 Redis 為後端的全域計數。
- 每個 AccountID 一組的查詢指標基數會隨租戶數成長；需要時以 recording rule 降維。
- **不能跨 `ProjectID` 一次查詢。** VictoriaLogs 沒有多租戶查詢（[VictoriaLogs#492](https://github.com/VictoriaMetrics/VictoriaLogs/issues/492)），租戶要同時看營運與應用日誌得分兩次查。
- **不同日誌類別無法有不同保留期。** 社群版 VictoriaLogs 的 `-retentionPeriod` 是全域單一值（`helm/victorialogs` 預設 30 天）；應用日誌若需要更長的保留，要另起一個實例或用企業版。

**投影**

- **對映與選擇的變更有延遲。** 產生器每隔一段時間才讀一次，寫入後還要等 kubelet 同步與 Vector 的下一次檢查；讀不到輸入時沿用上一份。`GET` 回的是租戶的選擇，不是 Vector 此刻套用的設定。
- **投影租戶數受 ConfigMap 1 MiB 上限限制。** 以 chart 預設的樣板，設定本身約 50 KB；每個投影中的租戶在兩張對照表各多一項，租戶 ID 63 個字元時約 142 B，`accounts.json` 再多約 71 B（它記下每個**曾經**投影過的租戶，下架後也不刪）。最長 ID 時約 4,600 個租戶寫不進去；有可見度選擇的租戶另加所選欄位名稱。超過 85% 時 `LogProjectionOutputNearLimit` 告警，超過上限時產生器拒收這次結果、上一份照舊生效。處置見 [runbook §8.9.3](../internal/platform-log-aggregation-runbook.md#893-logprojectionwritefailinglogprojectionoutputnearlimitwarning)。
- **租戶副本是盡力而為。** 共用 sink 的 buffer（`tenantProjectionBufferTotalEvents`，所有租戶合計，預設 10,000 筆）滿了就丟最新的列，不回壓 `0:0`；超過每租戶限流的列也丟。`0:0` 仍有完整的列。
- **全新安裝時，Vector 要等產生器第一次寫入。** 輸出 ConfigMap 還沒有 `vector.yaml` 時，Vector 找不到設定而退出、重啟，直到產生器寫入。之後產生器起不來時，Vector 照舊跑最後一份設定，只是租戶分區不再跟著帳本與 conf.d 變動（`LogProjectionGeneratorStuck` 告警）。
- **產生器的 tenant-api 映像另釘版本。** 只有產生器或紀錄格式改了才需要升；帳本 schema 比它新、或可見度紀錄有它不認得的鍵時，它拒收並沿用上一份。

**可見度選擇**

- **只能選欄位，不能選日誌類別。** 平台目前只策展 `federation_audit` 一個類別，選類別等於「全部或不投影」。
- **tenant-api 的可選清單是 chart 預設白名單的鏡像。** `components/tenant-api/internal/federation/logvis/logvis_test.go` 比對兩者。部署端若覆寫 `tenantProjectionKeepFields`：新增的欄位租戶選不到（沒選擇時仍看得到）；被移除的欄位即使在某租戶的選擇裡也不會被複製。
- **租戶目前只能直接呼叫 API 設定可見度。** portal 沒有對應的畫面。
- **孤兒偵測不涵蓋可見度紀錄。** 退租時要手動刪（見 offboarding runbook）。

## 測試與實作位置

- **租戶副本沒有拓樸欄位**：`helm/vector/tests/projection_tests.yaml` 在 CI 餵進帶各種拓樸欄位的列，斷言租戶副本中**沒有**這些欄位。怎麼在本機跑見 [runbook §8.6](../internal/platform-log-aggregation-runbook.md#86-驗證--fail-closed-自證vector-test-入-ci)。
- **一個請求只含一個租戶的列**：`tests/shared/test_vector_tenant_sink_headers.py`。
- **gateway 送出的 header**：`tests/federation-e2e/test_victorialogs_e2e.py`。
- **每租戶限流的預設值**：`tests/helm/test_vector_tenant_throttle_parity.py` 比對兩個 chart。
- **程式碼**：`helm/federation-gateway/`（`files/revoked_check.lua`、`files/query_limit.lua`、`files/envoy.yaml`）、`helm/vector/`（`templates/configmap.yaml` 的租戶投影樣板與蓋章檢查，`templates/deployment-log-projection.yaml`、`templates/configmap-log-projection.yaml`、`templates/rbac-log-projection.yaml`，`tests/projection_tests.yaml` 與 `tests/projection-fixture/`）、`helm/victorialogs/`、`rule-packs/rule-pack-platform.yaml`、`components/tenant-api/internal/federation/`（`account/` 配發、`logprojection/` 產生器、`logvis/` 可見度選擇）、`components/tenant-api/internal/handler/federation/`、`components/tenant-api/cmd/server/`（`logproj_cmd.go`、`state_cmd.go`）。
