---
title: "ADR-405: 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束"
tags: [adr, federation, multi-tenant, logs, observability, security]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-405
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-05-24
updated_at: 2026-12-23
---

# ADR-405: 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束

> **Language / 語言：** **中文 (Current)** | [English](./405-tenants-query-their-own-logs-on-the-platform.en.md)

**決策摘要**：租戶在平台上就地查詢屬於自己的日誌，不拉回自家系統。隔離用日誌庫 VictoriaLogs 原生的租戶分區：每筆日誌寫入與查詢都帶 `(AccountID, ProjectID)` 兩個 header，查詢只看得到該分區。[ADR-404](./404-tenants-pull-their-own-metrics-back.md) 的 federation-gateway 多一個 `victorialogs` 模式，從驗過章的 JWT 取出數值 claim `account_id`，覆寫成 `AccountID` header。平台不自寫查詢端點，也不自寫 LogsQL（VictoriaLogs 的查詢語言）過濾。AccountID 由 tenant-api 單調配發、永不回收。日誌怎麼送進平台、怎麼蓋上可信的租戶身分，是另一份設計，本 ADR 以一份可驗證的契約約束它。

目前開放的範圍是「平台**關於這個租戶**的營運日誌」，也就是它自己的 federation 查詢稽核紀錄；把它複製到租戶分區的產生器還沒隨 tenant-api 發布，所以預設關閉（見〈後果與已知限制〉）。租戶自己工作負載的應用日誌延後（見〈後果與已知限制〉）。

## 狀態

**Accepted**（2026-05-24）

## 背景

### 租戶要什麼

客戶實際想要的是查自己工作負載的應用日誌，就地在平台查即可，不一定要拉回去。平台另外判斷，讓租戶看「平台關於它的營運紀錄」（例如它的 federation 查詢為何被拒）是必要的，而且同一套授權機制之後可以延伸到應用日誌。客戶端的訊號還不是硬性的合約要求，所以先做平台營運日誌。

這是平台對客戶、跨組織的讀取，信任邊界與稽核需求等同 ADR-404。

### 難在哪裡

1. **隔離必須由後端強制。** Grafana 層的過濾是信任 client，不是安全邊界。
2. **隔離是兩端共同的性質。** 寫入時蓋的租戶身分、查詢時強制的分區，任一端弱就外洩。本 ADR 只擁有查詢端，所以寫入端的蓋章要以明確的契約約束，不能假設別人做對。
3. **日誌庫是 VictoriaLogs（LogsQL），不是 Prometheus（PromQL）。** 直覺上「沿用 ADR-404 的 prom-label-proxy」不成立（見〈考慮過的替代方案〉）。
4. **平台營運日誌含基礎設施拓樸**（節點名、內部 IP、其他租戶的 namespace 命名），直接開給租戶會洩漏基礎設施。

## 決策

### 租戶分區隔離

```mermaid
flowchart LR
    subgraph CONTRACT["【契約】日誌進入端 — 另一份設計"]
      SRC["租戶工作負載 / 平台元件<br/>stdout（內容可能夾帶偽造的 tenant_id）"]
      ING["進入端 · Vector DaemonSet<br/>丟棄內容裡的 tenant_id<br/>依可信來源蓋 AccountID"]
    end
    subgraph SCOPE["【本 ADR】查詢授權"]
      USER["租戶（帶 federation JWT）"]
      GW["federation-gateway · Envoy<br/>jwt_authn 驗章 → Lua 覆寫 AccountID / ProjectID"]
    end
    VL[("VictoriaLogs<br/>原生 (AccountID, ProjectID) 分區")]

    SRC --> ING
    ING -- "寫入，Header: AccountID=X" --> VL
    USER -- "LogsQL 查詢 + Bearer JWT" --> GW
    GW -- "GET /select/logsql/query<br/>Header: AccountID=X（已驗證、覆寫）" --> VL
    VL -- "只回 AccountID=X 分區" --> GW
    GW --> USER
```

gateway 有三種模式：`prom-label-proxy`（注入指標標籤）、`vm-cluster`（改寫 `/select/<id>/` 路徑），以及日誌用的 `victorialogs`，它注入的是 **header**。`jwt_authn` 驗章、撤銷集檢查、限流、稽核日誌都與另外兩種模式共用。

`victorialogs` 模式只接受 audience 為 `tenant-federation-logs` 的 token（chart 渲染時強制，設錯就渲染失敗）；`ProjectID` 固定為 0，代表平台營運日誌。

平台負責四件事：

1. **gateway 的 `victorialogs` 模式**：驗章 → 覆寫租戶 header → 只轉送列名的查詢端點。
2. **tenant-api**：配發 AccountID（見〈AccountID 配發規則〉），簽日誌 token 時放進數值 claim；列舉與撤銷沿用 ADR-404 的 token 機制。
3. **可見度**：只有特定類別、特定欄位的日誌會進租戶分區，租戶可再從中選自己要保留的子集。
4. **稽核與指標**：誰查了哪些日誌、有沒有異常。

### 注入前驗證 AccountID

VictoriaLogs 對**沒有** `AccountID` header 的請求，當成分區 0，也就是平台自己的分區。所以一個缺 `account_id` claim 的 token 若讓請求照樣過去，租戶會讀到平台日誌。

gateway 的 Lua 在注入**之前**檢查 claim：缺少、不是數字、不是整數、小於 1000 或大於 2³²−1 的一律回 403；合法才用 `replace()` 寫入兩個 header。`replace()` 無條件覆寫 client 自己帶的同名 header，偽造在注入點就被關死。

```lua {.quote src="helm/federation-gateway/files/revoked_check.lua"}
local n = account_id ~= nil and tonumber(account_id) or nil
if n == nil or n < 1000 or n > 4294967295 or n ~= math.floor(n) then
  handle:respond(
    {[":status"] = "403"},
    "federation: missing or invalid account_id claim for log query")
  return
end
-- ...
handle:headers():replace("AccountID", string.format("%d", n))
handle:headers():replace("ProjectID", "0")
```

> ⚠️ **不要**把 `AccountID`／`ProjectID` 列進 route 或 vhost 的 `request_headers_to_remove`。那個動作由 router filter 執行，排在注入 header 的 Lua **之後**：列進去會刪掉剛寫入的已驗證值，請求到 VictoriaLogs 時沒有 `AccountID`，正好落進平台分區。

轉送時，`Authorization` header 換成 gateway 自己連日誌庫的帳密（見〈用 vmauth 做租戶路由〉）。

### 日誌進入端的契約

本 ADR 的隔離保證，上限等於進入端蓋章的誠實度：gateway 在查詢路徑上強制 `AccountID=X`，寫入端若蓋錯或可被偽造，查詢端會忠實地把錯租戶的日誌送出去，而且沒有任何錯誤訊號。所以日誌進入端（平台元件的 stdout，或將來租戶工作負載的日誌）**必須**：

1. **不信任日誌內容**：內容裡自帶的 `tenant_id` 或任何租戶身分欄位，一律不可信。
2. **由基礎設施蓋章**：租戶身分由節點上的 Vector DaemonSet 依可信來源決定（認證過的連線、Kubernetes namespace、GitOps 管控的標籤），寫成 VictoriaLogs 的 `AccountID` header。這對應 ADR-404 的「proxy 不信查詢字串裡的 `tenant_id`」。

開放租戶應用日誌之前，還要先硬化節點隔離：依 namespace 蓋章的前提是 pod 邊界可信。租戶工作負載若逃出容器（特權逃逸、掛載節點 socket），可以在節點層干擾 Vector 或偽造別的 namespace 的標籤。先決條件包含對租戶工作負載強制 Pod Security Standards（Kubernetes 內建的 pod 權限分級，例如禁止特權容器與掛載節點路徑）與 AppArmor／Seccomp（Linux 核心限制程序能存取哪些檔案、能呼叫哪些系統呼叫的機制）。Vector DaemonSet 本身以 root 加 `DAC_READ_SEARCH`（略過檔案讀取權限檢查的 Linux capability）讀取整個節點的 pod 日誌，是既有的殘餘風險。

**蓋章失效的偵測。** 本該帶租戶身分、卻只落進平台分區 `0:0` 的日誌，發 `warning` 告警 `TenantProjectionStampMissing` 通知平台維運。它不自動切斷租戶的查詢（誤判會切斷合法租戶），也不做依內容的異常偵測。

「本該帶租戶身分」的判準不靠猜。目前會進租戶分區的只有 gateway 的 `federation_audit` 列，而這些列有 `account_id` 欄位：Envoy 把它從日誌 token 驗過章的 claim 寫進稽核 JSON，指標 token 沒有這個 claim，那一欄是空的。一列同時符合兩個條件就該進分區：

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

兩種 `reason` 的計數在 Vector 啟動時就以 0 出現，所以第一列就看得出計數的增加。告警在一小時內計數有任何增加時觸發；Vector pod 換新後，新的計數一出現就大於 0 也算。一列就維持一小時，所以少查日誌的租戶不會時響時停。處置見 [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §8.7；看不到的範圍見〈後果與已知限制〉。

### 寫入時只留白名單欄位

平台營運日誌含基礎設施拓樸，**預設不對租戶可見**。

- Vector 在寫入租戶分區**之前**，只照白名單 `tenantProjectionKeepFields`（`helm/vector/values.yaml`）從零重建每一列，不在清單上的欄位一律不帶。用黑名單會失效：gateway 的稽核 JSON 整份合併進事件，原始 `message` 字串也帶著每個欄位（包括後端 IP:port），將來新增的欄位也會默默跟進來。`helm/vector/tests/projection_tests.yaml` 在 CI 餵進帶各種拓樸欄位的列，斷言租戶副本中**沒有**這些欄位。
- 只有 `log_type=federation_audit`、`tenant_id` 非空且對應得到 AccountID 的列會進租戶分區。`gateway_operational`（Envoy 操作層錯誤，不屬於任何租戶）、JWT 驗證失敗的列等其他類別永遠只在 `0:0`。哪些類別、哪些欄位對租戶可見，目錄見 [`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md)。
- 寫入時就丟掉，代表**事後無法復原**：改白名單只影響之後寫入的列。對本來就不該給租戶看的拓樸欄位可以接受。在查詢時才剝除欄位可以隨時改，但漏濾的風險落到查詢路徑上，所以不採用。

白名單與目錄是**治理**，不是安全邊界：跨租戶隔離完全來自 VictoriaLogs 的分區，租戶查得到的恆等於自己分區裡的列。

### 租戶自選的可見度子集

平台策展哪些欄位可以進租戶分區（上一節），租戶再從中選自己的副本要保留哪些。例如租戶不想讓自己的查詢文字（`query`）留在分區裡、被它所有 token 的持有者讀到，就不選它。

- **存在哪裡**：tenant-api 的 state store（見 [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)），每個租戶一筆 `_log_visibility.<tenant>.yaml`。經 `GET`／`PUT /api/v1/tenants/{id}/federation/log-visibility` 讀寫；`PUT` 要該租戶的 admin，與簽發 federation token 同一個門檻。
- **可選的欄位**：`tenantProjectionKeepFields` 扣掉四個永遠保留的欄位：`tenant_id`、`log_type`（分區的身分，也是 stream field）、`timestamp`（事件時間）與 `log_event_id`（值班回 `0:0` 找完整那一列的關聯鍵）。這四個列在 `tenantProjectionAlwaysVisibleFields`，覆寫會讓 chart 渲染失敗：tenant-api 把其餘欄位全部開放給租戶選，改了這組就會在 tenant-api 不知情下蓋掉租戶的選擇。`status` 雖是 stream field 仍可拿掉，拿掉後新寫入的列沒有這個 stream 標籤，以 `status` 過濾查不到它們。
- **讀不懂的輸入不會變成「全部欄位」**：最寬的選擇是「回到預設」，所以 tenant-api 拒絕不在可選清單上的欄位、重複欄位與永遠保留的欄位，也拒絕任何可能被寬鬆解析讀成 `fields: null` 的請求（沒有 `fields` 鍵、鍵名拼錯或大小寫不同、多出其他鍵、物件後面還有資料）。回到預設必須明寫 `{"fields": null}`。已存的紀錄缺 `fields` 鍵、有未知的鍵或是空白，視為損壞，`GET` 回 500。
- **沒選就是平台預設**：沒有紀錄或 `fields: null`，保留平台策展的全部欄位，包括日後新增的欄位。`fields: []` 只留四個永遠保留的欄位。
- **在寫入時強制**：產生 Vector 設定的產生器（見〈平台副本與租戶副本〉）以 tenant-api 自己的解析讀出每個租戶的選擇，填進設定裡的租戶 → 欄位對照表；紀錄損壞或列了可選清單以外的欄位，整次不寫、沿用上一份。投影重建每一列時仍只走 `tenantProjectionKeepFields`，不在選擇裡的欄位不複製，重新組成的 `message` 也只由留下的欄位組成。白名單外的欄位沒有任何路徑能經選擇加進來。代價同上一節：改選擇只影響之後寫入的列。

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

### 平台副本與租戶副本

租戶分區不是把 `0:0` 的資料搬過去，而是**同時寫兩份**：平台仍需要跨租戶的完整稽核視角。

- **平台完整副本**：所有類別、全部欄位照舊寫進 `0:0`。
- **租戶淨化副本**：符合條件的稽核列淨化後寫進對應的 `AccountID:X`（`ProjectID=0`）。租戶只有開始投影之後的歷史，不回填。
- **關聯鍵**：淨化**之前**，Vector 為每一列注入 `log_event_id`（UUIDv7，帶時間序的隨機識別碼），兩份副本都帶。值班拿到租戶的截圖時，可以用它回 `0:0` 找到完整那一列。
- **退回**：投影是疊加層。關掉某租戶的 `_log_projection`，下一次讀取後就不再寫它的分區；關掉 chart 的 `logProjection`，Vector 回到不含租戶投影的設定。`0:0` 都不受影響；已寫進租戶分區的資料等保留期回收（VictoriaLogs 不支援刪單筆）。

**投影對象與對映由帳本產生。** 投影對象是帳本有 AccountID、**且** conf.d 寫了 `_log_projection: enable` 的租戶：帳本替租戶配號、退租也不收回，所以「有號碼」不代表要投影。查不到的 `tenant_id` 只留在 `0:0`。

- **誰產生**：一個獨立的產生器，在 Vector 的 release namespace 以單副本 Deployment（`<vector>-log-projection`，更新時先停舊的再起新的）執行 `tenant-api log-projection run`，定期（預設 30 秒）經 Kubernetes API 唯讀讀取帳本、可見度紀錄（tenant-api 的 state ConfigMap）與 conf.d。conf.d 可能切成多份以內容雜湊命名的 ConfigMap（[ADR-207](./207-configuration-split-into-immutable-configmaps.md)），所以產生器先讀 exporter 的索引 ConfigMap（`threshold-config-index`，列出 exporter 所掛的 ConfigMap 名字），再逐一讀清單上的 ConfigMap。帳本與可見度紀錄用 tenant-api 自己的解析函式，conf.d 用 threshold-exporter 的載入器，所以同一份輸入只有一種讀法。
- **權限**：產生器有自己的 service account，只有三項：對 state ConfigMap 的 `get`（Vector chart 建的 Role）；對索引與它列出的那些名字的 `get`（threshold-exporter chart 建的 Role，因為名字只有掛載它們的那張 chart 寫得出來）；對自己 namespace 裡唯一一個輸出 ConfigMap（`<vector>-projection`）的 `get` 與 `update`。Vector DaemonSet 的 service account 不讀任何 ConfigMap。
- **產生什麼**：chart 把 Vector 設定渲染成樣板，VRL（Vector 的轉換語言）與路由條件全寫在樣板裡，租戶資料的位置是佔位符（租戶 → AccountID、租戶 → 自選欄位兩張對照表）。產生器只填資料、不寫邏輯；多一個租戶只多對照表裡的一項。
- **寫到哪裡**：結果寫進輸出 ConfigMap 的 `vector.yaml`，同一次寫入一併更新 `accounts.json`（寫過的每一組租戶 → AccountID）與註記 `dynamic-alerting.io/log-projection-config-hash`。寫入對讀到的 resourceVersion 做 Update，也就是 compare-and-swap（先比對版本、相同才寫入）；結果與已存的相同就不寫。chart 渲染這個 ConfigMap 時不帶資料，`helm upgrade` 或 GitOps 同步不會蓋掉產生器寫的內容。
- **怎麼生效**：每個 Vector Pod 把輸出 ConfigMap 整個掛成 `/etc/vector` 目錄（不用 subPath：以 subPath 掛的檔案不會隨 ConfigMap 更新），以 `--watch-config-method=poll` 每 `logProjection.watchPollIntervalSeconds`（預設 15 秒）檢查一次。一次變更的生效時間是產生器的間隔，加上 kubelet 同步 ConfigMap 的延遲（約一分鐘），再加上一次 poll 間隔。
- **怎麼確認 Vector 載入了**：新設定無效時 Vector 拒絕載入、繼續跑舊設定，而且不輸出失敗計數，所以比對雜湊。產生器把整份設定 SHA-256 的前 16 個十六進位字元填進樣板的 `__DA_CONFIG_HASH__`；每個 Vector Pod 輸出 `vector_projection_config_info{config_hash}`（它正在跑的設定），產生器輸出 `da_log_projection_config_info{config_hash}`（ConfigMap 裡的設定）。某個 Pod 連續 10 分鐘沒有帶產生器那個雜湊的序列，`LogProjectionConfigNotLoaded` 告警。這個比對讀 Vector 的指標，所以 `logProjection.enabled` 需要 `metrics.enabled`，沒開時 chart 渲染失敗。
- **出錯時往哪邊錯**：輸入讀不到或不能用，不寫、沿用上一份；結果裡某租戶的號碼與 `accounts.json` 記錄的不同、或某號碼記錄上屬於別的租戶，整次拒收（帳本不會這樣變，出現就代表讀到的不是帳本）。輸出 ConfigMap 還沒有任何設定、又沒有可用的輸入時，才寫出不含任何租戶的設定（只有 `0:0`）。產生器停擺時，每個 Vector Pod 照舊跑最後一份設定。這些情形各有 `LogProjection*` 告警。

**所有租戶共用一個 sink，header 逐筆渲染**（sink 是 Vector 把事件送出去的輸出端）。租戶副本經 `tenant_valid`（只放行整數且 ≥ 1000 的 `account_id`）、`tenant_fair`（每租戶限流）送進同一個 `http` sink `vl_tenant`，寫 VictoriaLogs 的 jsonline 端點；`AccountID` header 由每筆事件的 `account_id` 渲染，`account_id` 本身不存成列的欄位。

- **不會混批**：Vector 的 `http` sink 依渲染後的（URI, headers）分組成批，每個請求只來自一組。`tests/shared/test_vector_tenant_sink_headers.py` 以釘住的 Vector 版本抓包驗證：兩個租戶的列交錯送入，sink 送出兩個請求，一個帶 `AccountID: 01000`、內含的列都屬 1000，另一個帶 `AccountID: 01001`；`account_id` 為 `""`、`999`、字串 `"1005"`、物件或布林的列一個請求都不產生。
- **Header 寫成 `0` 加上帳號**（例如 `01008`）：Vector 不接受整個 header 只是一個事件欄位的模板，加上字面前綴就不需要它的 `dangerously_*` 開關；VictoriaLogs 以十進位解析，`01008` 就是 1008。`account_id` 原樣進 header，空字串會渲染成 `0`、寫進 `0:0`，所以 `tenant_valid` 只讓帳本形狀的值通過，是第二道防線。
- **每租戶限流**：gateway 為每個請求寫一列稽核，被 429 擋下的也算，所以單一租戶灌量就能塞滿所有租戶共用的 buffer。`tenant_fair` 依 `account_id` 與列的類別給額度 `tenantProjectionRatePerTenant`（預設 640）。Vector 的 throttle 是 GCRA 令牌桶：先可突發 640 列，之後每 60 秒 ÷ 640（約 93.75 毫秒）補回一列。預設值是**一個** gateway release 每租戶最多放行的量：(突發 20 + 每分鐘補充 60) × 最多 8 個 Envoy 副本；指標與日誌各裝一個 gateway release 時要乘上 release 數（640 × 2 = 1280）。每個租戶有兩份額度，一份給 gateway 標記為 `admitted`（通過了每租戶限流）的列，一份給被擋下的列，所以被擋的洪水不會擠掉放行請求的列；代價是每租戶最壞為兩倍。額度以 Vector 處理的時間計，停機後一次讀回的積壓仍可能超過。超過的列只從租戶副本丟掉，`0:0` 不受限流。`tests/helm/test_vector_tenant_throttle_parity.py` 比對兩個 chart 的預設值。

### Token

沿用 ADR-404 的 federation JWT（RS256、預設 4 小時效期、撤銷集、gateway 限流為補償控制），新增數值 claim `account_id`。

| 項目 | 做法 | 理由 |
|---|---|---|
| 簽發 | tenant-api `POST /api/v1/federation/tokens`，帶 `capability=logs` | 不另起服務；未帶 `capability` 時簽的是指標 token |
| `account_id` claim | 該租戶的 AccountID（uint32） | gateway 讀驗過章的 claim 寫成 header |
| 能力分離 | 日誌 token 的 `aud` 是 `tenant-federation-logs`，指標 token 是 `tenant-federation` | Envoy `jwt_authn` 原生強制 audience，指標 token 打日誌端點回 401。不採「同一個 token 帶多個 scope claim」：`jwt_authn` 不認得那種 claim，要手寫檢查，防護點更弱 |

### 三層資源防護

沿用 ADR-404 的三層分工，但日誌沒有 sample／series 上限，主要靠**時間範圍上限**，`/select/logsql/query` 另由 gateway 強制**回傳筆數上限**。

#### 儲存後端的查詢上限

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

#### Gateway 限流

沿用 ADR-404 的每 IP、每 token、每租戶限流，以及每個 token 同時進行的查詢數上限（預設每個 gateway 實例 4 個；超過回 429，記成 `rate_limited`）。並發上限對日誌特別有用：VictoriaLogs 邊掃邊回傳，名額要到回應傳完才釋放，一個 token 同時掛著的長查詢因此有上限。gateway 的 audit-metrics sidecar 另產生 `tenant_log_query_requests_total{account_id,project_id,status}`。

限流與並發上限都是每個 Envoy 實例各算各的：gateway 自動擴展到 2–8 個副本時，單一 token 實際放行的量約是設定值乘上副本數（細節見 ADR-404）。叢集層級的後盾是儲存後端的 `maxConcurrentRequests`：不論 gateway 有幾個副本，實際同時執行的查詢數都有上限。這是緩解，不是根治。

#### 查詢端點白名單

VictoriaLogs 的查詢端點逐一列名放行，不用前綴比對。`helm/federation-gateway` 的 `victorialogs.allowedEndpoints` 預設放行 `/select/logsql/` 下的 `query`、`hits`、`facets`、`stats_query`、`stats_query_range`、`streams`、`stream_ids`、`stream_field_names`、`stream_field_values`、`field_names`、`field_values`，其餘（包括 `/select/logsql/tail`、`/insert/*` 與任何新端點）一律 403。比對時只容許結尾多一個斜線，子路徑與相似名稱的兄弟端點都擋。路由前先把路徑正規化（包括解碼 `%2F`），`/select/logsql%2Fquery` 這類變形繞不過去。

刻意不放行 `/tail`：它是即時的長連線，`maxQueryDuration` 管不到連線壽命，會長期佔住並發名額；查稽核日誌也不需要即時追蹤。

**`limit` 上限。** `/query` 沒帶 `limit` 時，時間範圍內每一筆符合的日誌都會回傳；`field_values` 與 `stream_field_values` 列出一個欄位的所有不同值，`field_values?field=_msg` 列出的就是日誌本文。VictoriaLogs 對這三個端點都把沒帶、空值或 `0` 的 `limit` 當成「不限筆數」。所以 gateway 限制它們的 `limit`，上限是 `victorialogs.maxQueryLimit`（預設 `1000`，三個端點共用）：

| 請求 | `/query` | `field_values`、`stream_field_values` |
|---|---|---|
| 剛好一個 `limit`，值是 `1` 到上限的十進位整數 | 原樣轉送 | 原樣轉送 |
| 沒帶 `limit`，或在 URL 帶一個全為 `0` 的 `limit` | `400` | 在 URL 改成 `limit=<上限>` 再轉送 |
| POST body 裡帶 `limit=0` | `400` | `400` |
| 空值、負數、帶正負號、非整數、超過上限 | `400`，內文寫明上限 | `400` |
| `limit` 出現兩次以上（URL 與 POST body 合計；百分比編碼的參數名稱如 `%6Cimit` 也算） | `400` | `400` |
| POST body 不是 `application/x-www-form-urlencoded`，或帶 `Content-Encoding` | `415` | `415` |

- **`/query` 拒絕、不補值或調降**：補值或調降會讓租戶拿到被截斷的結果卻無從得知，容易被當成完整的稽核紀錄；直接拒絕讓請求者自己決定縮小範圍或分批查。
- **另外兩個端點補值**：Grafana 的 VictoriaLogs data source 在變數的筆數設成 `0` 或沒有設定時，呼叫 `field_values` 不帶 `limit`；拒絕會讓這些變數與下拉選單失效。被截斷的候選值清單可以接受，被截斷的稽核紀錄不行。補值寫進 URL：VictoriaLogs 在 body 沒有 `limit` 時讀 URL，所以日誌庫只會看到一個 `limit`。body 裡的 `limit=0` 會壓過 URL 的值，gateway 不改寫 body，所以這種情況拒絕。
- **也看 POST body**：VictoriaLogs 讀參數時 POST 的 form body 優先於 URL。只看 URL 的話，「URL 帶小 `limit`、body 帶大 `limit`」就能繞過。檢查放在 body 緩衝之後、每 token 並發上限之前的 Lua filter（`files/query_limit.lua`；被它拒絕的請求不佔並發名額），gateway 讀不懂的 body 直接拒絕，不留 gateway 與日誌庫讀到不同值的空間。重複的 `limit` 也因此拒絕：不同解析器可能取第一個或最後一個。
- **查詢文字裡的 `| limit N` 不必檢查**：VictoriaLogs 把請求的 `limit` 接在租戶自己所有 pipe 的最後面，租戶的 `| limit` 只能讓結果更少。
- 被拒的請求仍會寫進稽核日誌，並計入 `tenant_log_query_requests_total{status="bad_request"}`。

### 稽核

- **資料面（誰查了哪些日誌）**：gateway 的存取日誌 JSON，與 ADR-404 同一份格式，`account_id` 欄位有值（以及 `token_id`、LogsQL 查詢、狀態碼、耗時）。聚合指標是 `tenant_log_query_requests_total`。
- **控制面（誰授權、改了什麼）**：token 的生命週期在 token store ConfigMap；AccountID 配發與可見度選擇的變更記在 state store 的 `state_write` 稽核日誌（見 [ADR-300 §稽核](./300-runtime-state-lives-in-a-configmap-state-store.md)）。
- `TenantLogQueryRejectionRateAnomaly`（`warning`）：某個 AccountID 10 分鐘內被拒的比例超過 50%、且被拒速率超過約每分鐘 1 次，持續 15 分鐘。稽核列只有數值 `account_id`、沒有租戶名稱，所以不像 ADR-404 的告警那樣以 `tenant_metadata_info` 限縮到仍存在的租戶，改用速率下限避免閒置租戶的單次異常觸發。
- 投影管線另有告警：`TenantProjectionMappingErrors`（淨化時執行錯誤而丟列）、`TenantProjectionStampMissing` 等，處置見 [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §8。

## AccountID 配發規則

AccountID 是租戶在日誌庫裡的分區編號，一個 uint32。兩個租戶拿到同一個號碼，或新租戶拿到舊租戶的號碼，就是跨租戶外洩，所以配發的唯一目標是**一個號碼終生只屬於一個租戶**。

**誰配、什麼時候配。** 只有 tenant-api 配發，有兩個入口：

- 租戶第一次簽日誌 token（`POST /api/v1/federation/tokens`，`capability=logs`）時，tenant-api 先取得它的 AccountID，沒有就當場配發，再簽 token。呼叫者要有該租戶的 admin，且租戶要在 conf.d 宣告過。已有號碼的租戶拿回原號碼，不寫入。
- 平台管理員（不限於組織範圍的 `*` admin）以 `POST /api/v1/federation/accounts/backfill` 一次替 conf.d 所有還沒有號碼的租戶配號，一次寫入；依租戶 ID 排序後配發，重跑不會再配。

**怎麼配。**

| 規則 | 理由 |
|---|---|
| **從 1000 起單調遞增、永不回收** | 0 是平台分區（沒有 `AccountID` header 的請求落在這裡），1–999 保留給平台自己的串流。退租後若把同一個號碼配給新租戶，而舊日誌還在保留期內，新租戶就讀得到前租戶的日誌；所以退租不刪配發 |
| **紀錄在帳本** | 帳本 `_account_registry.yaml` 記下 `next_account_id`（下一個要發的號碼）與 `tenant_id` → `account_id` 的配發表，存在 tenant-api 的 state store（沒有 git 歷史；儲存、寫入一致性與稽核見 [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)）。每次配發都在同一次 compare-and-swap 內對最新帳本計算，所以並行配發不重號也不掉號 |
| **不用雜湊映射** | 把字串 `tenant_id` 雜湊成 uint32（例如 FNV-1a）有生日悖論碰撞，兩個租戶撞到同一個號碼就是外洩。一律由帳本發號；不引入外部資料庫，ConfigMap 是叢集原生物件，uint32 的約 40 億個值也夠用 |
| **JWT 放數值 claim** | gateway 直接讀 claim 寫成 header |

**衝突怎麼辦。** 一律拒絕，不猜：

- 讀帳本時，任何已配發的號碼大於等於 `next_account_id`、小於 1000，或兩個租戶持有同一個號碼，視為損壞，拒絕配發。
- 帳本空白或遺失、而 conf.d 已有租戶時，拒絕配發，開機時拒絕啟動。
- 開機時比對仍有效的日誌 token：token 的 `account_id` 大於等於 `next_account_id`、帳本沒有該租戶，或與帳本對該租戶的配發不同，拒絕啟動。
- 投影產生器發現結果裡某租戶的號碼與它寫過的不同，整次拒收（見〈平台副本與租戶副本〉）。
- 還原備份經 `tenant-api state restore` 合併，同一租戶在兩處的號碼不同、或同一個號碼屬於兩個租戶，整次拒絕（見下節）。

### 單調性靠什麼守

帳本自己守不住單調：帳本和它的備份同在 `tenant-api-state`，把舊備份蓋回去，計數器與配發表會一起倒退，而且彼此一致。所以另有一個不跟帳本一起還原的見證者：

- **高水位**：配發過的最大 AccountID，記在 federation token store ConfigMap（`tenant-federation-store`）的 annotation `tenant-api.vibe/account-id-high-water`，旁邊的 `…-base` 記下預留當時帳本的 `next_account_id`。用 annotation 而不用 data key，是因為 federation-gateway 把這份 ConfigMap 的 data 整份掛進 pod。
- **先預留高水位、再寫帳本**。兩個寫入落在不同物件，無法一次原子寫完；先寫高水位，中途失敗時高水位只會領先、不會落後。反過來先寫帳本，高水位寫入失敗後若再發生倒退，倒退會被誤認成「高水位落後」而放過。
- **每次配發前、以及開機時比對**帳本的 `next_account_id`：

  | 狀況 | 意思 | 處置 |
  |---|---|---|
  | 高於高水位 | 帳本涵蓋所有已配發的號碼 | 照常；高水位若落後就補齊 |
  | 介於 base 與高水位之間 | 上一次預留沒寫進帳本：寫入失敗，或剛好那次寫入被蓋回。一次 backfill 算一次預留 | 跳過整段再配發，不會重發任何號碼 |
  | 低於 base | 帳本倒退到更早的狀態 | 拒絕配發，開機時拒絕啟動，直到經 `tenant-api state restore` 合併 |

  已有號碼的租戶照常取得原號碼。

**還原備份一律經 `tenant-api state restore`**（操作與其他紀錄怎麼還原見 [ADR-300 §備份與還原](./300-runtime-state-lives-in-a-configmap-state-store.md)），帳本只合併、不覆蓋：配發取現行帳本、備份、有效日誌 token 三者的聯集。`next_account_id` 取下列最大值，只升不降：現行計數器、備份計數器加上安全邊際、聯集中最大號碼 + 1、高水位 + 1。安全邊際預設是 conf.d 租戶數的兩倍、至少 10000，可用 `--account-id-margin` 指定。它涵蓋「兩份 ConfigMap 一起從同一份備份還原」：這時高水位與 token 紀錄也一樣舊，備份之後配發的號碼沒有任何地方記得，只能整段跳過（etcd 還原快照時用 `--bump-revision` 把版本號往前跳一大段，處理的是同一個問題）。邊際加在備份的計數器上，所以同一份備份還原兩次，第二次不會再變。帳本空白但高水位還在（重新安裝）時，用 `state restore --no-backup` 只合併現行帳本、token 與高水位。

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

### 這套檢查擋不住的

- **直接編輯 ConfigMap。** 能直接改 `tenant-api-state` 或 token store ConfigMap 的人，可以把計數器或高水位改小，上述檢查都察覺不到。誰有這個權限見 [ADR-300 §RBAC 邊界](./300-runtime-state-lives-in-a-configmap-state-store.md)。
- **高水位第一次建立時以當下的帳本為基準。** 高水位落後於帳本時只會往上補齊；建立當下帳本若已經倒退，這套檢查救不回來。
- **安全邊際是估計。** 兩份 ConfigMap 一起從同一份備份還原時，只有在備份之後配發的號碼數不超過邊際時才安全。
- **跳號後的租戶可能換號碼。** 帳本剛好倒退一次寫入時，被倒退掉的租戶下次要 token 會拿到新號碼，舊號碼保留不重發。這是身分漂移（同一個租戶前後兩個 AccountID，舊分區的日誌不再查得到），不是外洩。
- **有效 token 的比對只涵蓋還沒過期的 token。** token 紀錄只保留到 token 過期，所有 token 都已過期的號碼不在開機比對的範圍內。

## 後果與已知限制

**得到的**

- 沿用既有的 Envoy `jwt_authn` 與可切換模式的 gateway，開發量小。
- 隔離靠日誌庫原生的分區加上 gateway 在邊界覆寫 header，不必承擔自寫過濾的資安風險。
- 平台營運日誌與將來的應用日誌共用同一個隔離單位（AccountID）與同一套查詢授權；`ProjectID` 在儲存層把兩者分開。

**代價**

- 資源防護要重新校準：LogsQL 沒有 sample 上限，改靠時間範圍。
- 客戶預期管理：目前租戶只能查平台營運日誌，查不到自己的應用日誌。
- AccountID 永不回收是一條要長期守住的紀律，違反就是跨租戶外洩。
- 進入端的契約是硬性外部依賴：隔離保證以上游蓋章的誠實度為上限。
- 剛上線、還沒有任何稽核紀錄的租戶查到的是空結果，不是錯誤；租戶指南要說明。

**已知限制**

- **蓋章失效的偵測只看得到帶已驗證 AccountID 的列。** 所以：從不查日誌的租戶沒有列可數；同一租戶用指標 token 產生的列不計；列被投影到**錯的**分區（Vector 照對照表蓋章，不看 claim）不算「落進 `0:0`」，這一面靠對照表直接取自帳本、產生器拒收矛盾的號碼來防。投影 VRL 執行錯誤、產生器沿用舊設定、租戶 sink 丟棄 batch 各有自己的告警。它只涵蓋 `federation_audit` 這個類別；開放其他類別時，判準要跟著那個類別的可信身分來源一起設計。偽造 `account_id` 最多造成誤報（蓋章只看 `tenant_id` 與對照表）；但能在 gateway 的 namespace 起 pod、且 owner 名稱符合 gateway 前綴的人，寫出的列會照常蓋進對映得到的租戶分區，這是既有的風險，依賴〈日誌進入端的契約〉對 namespace 隔離的前提。沒有已驗證身分、卻對映不到 AccountID 的列只由 `TenantProjectionFanoutDiscardSpike` 以「高於自己一天平均三倍」偵測，量小或長期存在的落差會被併入基準而不觸發。
- **`limit` 只管 `/query`、`field_values`、`stream_field_values`。** 其他白名單端點只受時間範圍、執行時限與 VictoriaLogs 每個 pipe 的記憶體預算限制，仍能回傳以日誌內容為鍵的結果：`stats_query`、`stats_query_range` 以 `by (_msg)` 分組時每個不同的日誌本文是一列；`hits` 帶 `field=_msg` 時每個不同的日誌本文是一條時間序列；`facets` 的每欄位筆數與長度預設可用請求參數調高；`streams`、`stream_ids` 不帶 `limit` 就全部回傳；`field_names`、`stream_field_names` 只回欄位名稱。
- **`/query` 的 `offset` 沒有上限。** 回傳筆數仍不超過 `limit`，但 VictoriaLogs 把 `offset X | limit Y` 改寫成取前 X+Y 筆的排序，很大的 `offset` 花的是排序記憶體。
- **查詢文字裡的 `| limit` 抬不高上限，靠的是 VictoriaLogs 的行為。** gateway 的 E2E 用模擬日誌庫，驗不到「請求的 `limit` 是最後一個 pipe」；升級 VictoriaLogs 時要對照原始碼重新確認。
- **VictoriaLogs 本身的分區沒有被平台測試驗證。** gateway 的 E2E（`tests/federation-e2e/test_victorialogs_e2e.py`）驗證的是 gateway 送出的 header，不是 VictoriaLogs 對每個端點的隔離。
- **對映與選擇的變更有延遲。** 產生器每隔一段時間才讀一次，寫入後還要等 kubelet 同步與 Vector 的下一次檢查；讀不到輸入時沿用上一份。`GET` 回的是租戶的選擇，不是 Vector 此刻套用的設定。
- **產生器讀得到兩份輸入 ConfigMap 的全部內容。** Role 只能限到 ConfigMap、限不到 key，所以產生器讀得到整份 state ConfigMap 與每一份 conf.d ConfigMap（conf.d 可能含 SMTP 密碼與 webhook URL）。這份權限只在產生器自己的 Pod 上。
- **投影租戶數受 ConfigMap 1 MiB 上限限制。** 以 chart 預設的樣板，設定本身約 50 KB；每個投影中的租戶在兩張對照表各多一項，租戶 ID 63 個字元時約 142 B，`accounts.json` 再多約 71 B（它記下每個**曾經**投影過的租戶，下架後也不刪）。最長 ID 時約 4,600 個租戶寫不進去；有可見度選擇的租戶另加所選欄位名稱。超過 85% 時 `LogProjectionOutputNearLimit` 告警，超過上限時產生器拒收這次結果、上一份照舊生效。
- **租戶隔離依賴 Vector `http` sink 的分批行為。** 升級 Vector 時，`tests/shared/test_vector_tenant_sink_headers.py` 在 CI 以釘住的版本重跑，轉紅就不能升。
- **租戶副本是盡力而為。** 共用 sink 的 buffer（`tenantProjectionBufferTotalEvents`，所有租戶合計，預設 10,000 筆）滿了就丟最新的列，不回壓 `0:0`；超過每租戶限流的列也丟。`0:0` 仍有完整的列。
- **全新安裝時，Vector 要等產生器第一次寫入。** 輸出 ConfigMap 還沒有 `vector.yaml` 時，Vector 找不到設定而退出、重啟，直到產生器寫入。之後產生器起不來時，Vector 照舊跑最後一份設定，只是租戶分區不再跟著帳本與 conf.d 變動（`LogProjectionGeneratorStuck` 告警）。
- **租戶副本目前還開不起來。** 產生器用的 `log-projection` 子指令還沒有隨任何 tenant-api 版本發布，所以 Vector chart 的 `logProjection.enabled` 預設關閉，也不給產生器映像的預設 tag；沒指定 tag 就開啟會 render 失敗。在那之前，租戶自己的分區裡沒有資料可查。
- **產生器的 tenant-api 映像另釘版本。** 只有產生器或紀錄格式改了才需要升；帳本 schema 比它新、或可見度紀錄有它不認得的鍵時，它拒收並沿用上一份。
- **只能選欄位，不能選日誌類別。** 平台目前只策展 `federation_audit` 一個類別，選類別等於「全部或不投影」。
- **tenant-api 的可選清單是 chart 預設白名單的鏡像。** `components/tenant-api/internal/federation/logvis/logvis_test.go` 比對兩者。部署端若覆寫 `tenantProjectionKeepFields`：新增的欄位租戶選不到（沒選擇時仍看得到）；被移除的欄位即使在某租戶的選擇裡也不會被複製。
- **租戶目前只能直接呼叫 API 設定可見度。** portal 沒有對應的畫面。
- **孤兒偵測不涵蓋可見度紀錄。** 退租時要手動刪（見 offboarding runbook）。
- **租戶應用日誌延後。** 要先有另一份日誌進入端的設計，依 namespace 蓋章並滿足上面的契約與節點隔離硬化；屆時沿用同一個 gateway 模式與由帳本產生的對映，`ProjectID=1`；應用日誌的量遠大於稽核列，共用 sink 的 buffer 與每租戶限流要一併重估。觸發條件：合約把「應用日誌代管與合規稽核」列為必選；或客戶願意付加值授權費，足以支撐儲存擴容與節點採集架構的常態維運成本。
- **不同日誌類別無法有不同保留期。** 社群版 VictoriaLogs 的 `-retentionPeriod` 是全域單一值（`helm/victorialogs` 預設 30 天）；應用日誌若需要更長的保留，要另起一個實例或用企業版。
- **不能跨 `ProjectID` 一次查詢。** VictoriaLogs 沒有多租戶查詢（[VictoriaLogs#492](https://github.com/VictoriaMetrics/VictoriaLogs/issues/492)），租戶要同時看營運與應用日誌得分兩次查。
- **單 pod 日誌庫。** `helm/victorialogs` 預設單副本，容量是按寫入量估的。租戶查詢是疊上去的讀取負載，單 pod 同時是單點故障與擴展上限；開放更多租戶前要重估容量與高可用。
- **限流與每 token 並發上限在多副本下都會放大**（見〈Gateway 限流〉）。持續觸發時再評估以 Redis 為後端的全域計數。
- 每個 AccountID 一組的查詢指標基數會隨租戶數成長；需要時以 recording rule 降維。

## 考慮過的替代方案

### 沿用 prom-label-proxy

prom-label-proxy 解析 **PromQL**、注入指標標籤條件。VictoriaLogs 的查詢 API 是 **LogsQL**，語法完全不同，prom-label-proxy 放在 VictoriaLogs 前面不會運作。這是最容易踩到的直覺錯誤。

### 自寫 LogsQL 過濾注入

「在查詢字串上 AND 一個 `tenant_id:"X"`」：LogsQL 有 pipe 階段與布林邏輯（`OR`、`NOT`），字串拼接很容易被構造的語法逃逸，造成跨租戶外洩。這是 ADR-404 拒絕自寫端點的同一個地雷。不採用。

### 用 vmauth 做租戶路由

vmauth 能注入 `AccountID` header，但它靠**靜態** `auth.yml` 路由，消化不了 tenant-api 動態簽發、4 小時到期的 JWT（每次簽發都重寫 `auth.yml` 不可行）。既有的 Envoy gateway 已經會驗 JWT、改寫 header。不採用。

日誌庫前方確實有一個 vmauth，但它做的是另一件事：只決定**哪個平台元件**能連、能用哪些路徑（`helm/victorialogs` 的 `auth.consumers` 是固定的幾個消費端），不做租戶路由。gateway 是其中一個消費端，以自己的帳密連線、只能用 `/select/`；租戶隔離仍完全靠 gateway 注入的 `AccountID`：

```text
GET /select/logsql/query?query=...
Authorization: Basic <federation-gateway 的帳密>   ← vmauth 驗證「是 gateway」
AccountID: 1000                                    ← VictoriaLogs 依此隔離租戶
ProjectID: 0
```

設定方式見 [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §1.2。

### 在查詢端套用租戶的可見度選擇

讓 gateway 依租戶的選擇只回某些欄位，選擇改了立刻生效。但 gateway 只注入 header，要做到得改寫或包裝租戶的 LogsQL，與「自寫 LogsQL 過濾注入」是同一個地雷，而且漏濾時多回的是租戶已選擇不保留的欄位。寫入端從白名單重建，出錯的方向是少一個欄位。不採用。

### 手抄對映，加上啟動時比對帳本

運維把帳本的 `tenant_id: AccountID` 抄進 Vector chart 的值，Vector 啟動前由 init container 比對抄的值與帳本。抄錯號碼（每個號碼都合法、只是對到別人）是唯一會造成跨租戶外洩的人為錯誤，比對只能事後擋；比對只在 Pod 啟動時跑一次，帳本晚於 Vector 就緒時投影會一直關著；它還得與 tenant-api 用同一套讀法判讀帳本，Vector chart 等於要釘 tenant-api 的版本。可見度選擇也得再抄一次。不採用。

### tenant-api 寫入帳本時，順便寫出 Vector 的設定

tenant-api 只寫自己的紀錄，衍生設定由讀取端轉換；理由（兩次寫入會不一致、要替 tenant-api 擴權）見 [ADR-300 §控制面寫、資料面讀](./300-runtime-state-lives-in-a-configmap-state-store.md)。而且帳本有號碼也不代表要投影，conf.d 的旗標得由 tenant-api 一起判讀。不採用。

### tenant-api 以內部端點提供投影結果

tenant-api 的 conf.d 只在開機時複製一次，之後的變更讀不到；它以單副本、先停後起的方式部署，更新期間沒有人回應；它的 TCP 監聽埠只提供 health、ready 與 metrics。不採用。

### 產生器作為每個 Vector Pod 的 sidecar

一個 Pod 只有一個 service account，而 Vector 的 `kubernetes_logs` source 沒有 in-cluster 憑證就不啟動，所以讀 state 與 conf.d ConfigMap 的權限 Vector 容器也會擁有，conf.d 裡的密碼在每個節點上都讀得到。每個 Pod 也各自持有一份號碼紀錄，Pod 重建後就不在。不採用。

### 每個租戶一個 sink

每個 sink 的 header 是常數，隔離不靠 Vector 的分組行為。但每個 sink 常駐約 2.1 MB 記憶體，chart 的 512Mi 上限約在 230 個租戶就會 OOM；共用一個 sink 時，2,500 個租戶、每秒 3,000 筆持續送入全數送達，RSS 峰值約 127 MB（量測條件見 [#4489 的設計留言](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489#issuecomment-7438617926)）。不採用。

### 用 Vector 的 enrichment table 放對映

把租戶 → AccountID 放在 Vector 的 enrichment table（從外部 CSV 檔載入的查表資料），只換表、不換設定。評估時每租戶還各有 route 出口與 sink；實測表與設定同時改時，Vector 只重載表、不重建拓撲，新租戶的 sink 不會出現。改成對映與設定寫在同一份檔案裡，一次取代。不採用。

## 相關

- [ADR-404](./404-tenants-pull-their-own-metrics-back.md)：租戶把指標拉回自家系統；本 ADR 沿用它的 gateway、token 與三層防護。
- [ADR-401](./401-multi-cluster-deployment.md)：平台內部的多叢集 federation。
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md)：簽發 token 的 tenant-api 是什麼、怎麼寫設定。
- [ADR-406](./406-detecting-a-silently-undone-federation-token-revocation.md)：撤銷紀錄被竄改的偵測，同樣用 Vector 與 VictoriaLogs。
- [ADR-207](./207-configuration-split-into-immutable-configmaps.md)：conf.d 切成多個不可變 ConfigMap。
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)：帳本與可見度選擇所在的 state store：寫入一致性、RBAC、稽核、備份與還原。
- [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md)：Vector／VictoriaLogs 維運；[`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md)：租戶可見的類別與欄位；[`tenant-log-query.md`](../integration/tenant-log-query.md)：租戶上手指南。
- 實作位置：`helm/federation-gateway/`（`files/revoked_check.lua`、`files/query_limit.lua`、`files/envoy.yaml`）、`helm/vector/`（`templates/configmap.yaml` 的租戶投影樣板與蓋章檢查，`templates/deployment-log-projection.yaml`、`templates/configmap-log-projection.yaml`、`templates/rbac-log-projection.yaml`，`tests/projection_tests.yaml` 與 `tests/projection-fixture/`）、`helm/victorialogs/`、`rule-packs/rule-pack-platform.yaml`、`components/tenant-api/internal/federation/`（`account/` 配發、`logprojection/` 產生器、`logvis/` 可見度選擇）、`components/tenant-api/internal/handler/federation/`、`components/tenant-api/cmd/server/`（`logproj_cmd.go`、`state_cmd.go`）。
