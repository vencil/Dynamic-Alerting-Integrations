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
updated_at: 2026-12-26
---

# ADR-405: 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束

> **Language / 語言：** **中文 (Current)** | [English](./405-tenants-query-their-own-logs-on-the-platform.en.md)

## 狀態

**Accepted**（2026-05-24）

## 決策摘要

租戶在平台上就地查詢屬於自己的日誌，不拉回自家系統。隔離用日誌庫 VictoriaLogs 原生的租戶分區：每筆日誌寫入與查詢都帶 `(AccountID, ProjectID)` 兩個 header，查詢只看得到該分區。[ADR-404](./404-tenants-pull-their-own-metrics-back.md) 的 federation-gateway 多一個 `victorialogs` 模式，從驗過章的 JWT 取出數值 claim `account_id`，覆寫成 `AccountID` header。平台不自寫查詢端點，也不自寫 LogsQL（VictoriaLogs 的查詢語言）過濾。AccountID 由 tenant-api 單調配發、永不回收。日誌怎麼送進平台、怎麼蓋上可信的租戶身分，是另一份設計，本 ADR 以一份可驗證的契約約束它。

目前開放的範圍是「平台**關於這個租戶**的營運日誌」，也就是它自己的 federation 查詢稽核紀錄；把它複製到租戶分區的產生器還沒隨 tenant-api 發布，所以預設關閉（見〈後果與已知限制〉）。租戶自己工作負載的應用日誌延後（見〈後果與已知限制〉）。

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

「本該帶租戶身分」的判準不靠猜：稽核列帶著 gateway 驗過章的 `account_id`，請求又真的轉給了日誌庫，這一列就該進租戶分區。符合條件卻沒進分區的列，每一次都是錯，不必跟歷史量比較。判準的細節、計數的分類與範例見[租戶日誌隔離與投影規格](../design/tenant-log-isolation.md#日誌進入端的契約)；看不到的範圍見〈後果與已知限制〉。

### 寫入時只留白名單欄位

平台營運日誌含基礎設施拓樸，**預設不對租戶可見**。

- Vector 在寫入租戶分區**之前**，只照白名單 `tenantProjectionKeepFields`（`helm/vector/values.yaml`）從零重建每一列，不在清單上的欄位一律不帶。用黑名單會失效：gateway 的稽核 JSON 整份合併進事件，原始 `message` 字串也帶著每個欄位（包括後端 IP:port），將來新增的欄位也會默默跟進來。
- 只有 `log_type=federation_audit`、`tenant_id` 非空且對應得到 AccountID 的列會進租戶分區。`gateway_operational`（Envoy 操作層錯誤，不屬於任何租戶）、JWT 驗證失敗的列等其他類別永遠只在 `0:0`。哪些類別、哪些欄位對租戶可見，目錄見 [`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md)。
- 寫入時就丟掉，代表**事後無法復原**：改白名單只影響之後寫入的列。對本來就不該給租戶看的拓樸欄位可以接受。在查詢時才剝除欄位可以隨時改，但漏濾的風險落到查詢路徑上，所以不採用。

白名單與目錄是**治理**，不是安全邊界：跨租戶隔離完全來自 VictoriaLogs 的分區，租戶查得到的恆等於自己分區裡的列。

### 租戶自選的可見度子集

平台策展哪些欄位可以進租戶分區（上一節），租戶再從中選自己的副本要保留哪些。例如租戶不想讓自己的查詢文字（`query`）留在分區裡、被它所有 token 的持有者讀到，就不選它。

選擇存在 tenant-api 的 state store（見 [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)），改它要該租戶的 admin，與簽發 federation token 同一個門檻。

- **只能縮小，不能擴大。** 白名單外的欄位沒有任何路徑能經選擇加進來。`tenant_id`、`log_type`、`timestamp`、`log_event_id` 四個欄位永遠保留，租戶不能拿掉，部署端也不能改這一組。沒有選擇就是平台預設：保留平台策展的全部欄位，包括日後新增的欄位。
- **在寫入時套用。** 不在選擇裡的欄位不複製，重新組成的 `message` 也只由留下的欄位組成。代價同上一節：改選擇只影響之後寫入的列。
- **讀不懂的輸入就拒收，不會變成「全部欄位」。** 最寬的選擇是「回到預設」，所以 tenant-api 拒絕任何可能被寬鬆解析讀成它的請求；回到預設必須明寫。已存的紀錄損壞，或列了可選清單以外的欄位，就不寫新設定、沿用上一份。

可選的欄位、會被拒絕的請求與一個完整範例見[規格](../design/tenant-log-isolation.md#租戶自選的可見度子集)。

### 平台副本與租戶副本

租戶分區不是把 `0:0` 的資料搬過去，而是**同時寫兩份**：平台仍需要跨租戶的完整稽核視角。

- **平台完整副本**：所有類別、全部欄位照舊寫進 `0:0`。
- **租戶淨化副本**：符合條件的稽核列淨化後寫進對應的 `AccountID:X`（`ProjectID=0`）。租戶只有開始投影之後的歷史，不回填。
- **關聯鍵**：淨化**之前**，Vector 為每一列注入 `log_event_id`（UUIDv7，帶時間序的隨機識別碼），兩份副本都帶。值班拿到租戶的截圖時，可以用它回 `0:0` 找到完整那一列。
- **退回**：投影是疊加層。關掉某租戶的 `_log_projection`，下一次讀取後就不再寫它的分區；關掉 chart 的 `logProjection`，Vector 回到不含租戶投影的設定。`0:0` 都不受影響；已寫進租戶分區的資料等保留期回收（VictoriaLogs 不支援刪單筆）。

**投影對象與對映由帳本產生。** 投影對象是帳本（tenant-api 記錄哪個租戶配到哪個 AccountID 的紀錄）有 AccountID、**且** conf.d 寫了 `_log_projection: enable` 的租戶：帳本替租戶配號、退租也不收回，所以「有號碼」不代表要投影。查不到的 `tenant_id` 只留在 `0:0`。

- **由一個獨立的產生器寫出 Vector 的設定。** 它定期唯讀讀取帳本、可見度紀錄與 conf.d，用 tenant-api 與 threshold-exporter 自己的解析程式讀，所以同一份輸入只有一種讀法。它只填資料、不寫邏輯；投影的邏輯全在 chart 裡。
- **讀取權限只在產生器身上。** 產生器有自己的 service account；Vector DaemonSet 的 service account 不讀任何 ConfigMap。
- **出錯時沿用上一份。** 輸入讀不到或不能用就不寫。結果裡某租戶的號碼與先前寫過的不同、或某號碼先前屬於別的租戶，整次拒收：帳本不會這樣變，出現就代表讀到的不是帳本。還沒有任何設定、又沒有可用的輸入時，才寫出不含任何租戶的設定（只有 `0:0`）。產生器停擺時，每個 Vector Pod 照舊跑最後一份設定。全新安裝例外：產生器第一次寫入之前沒有設定可跑，Vector 會一直重啟，平台日誌也收不到。
- **Vector 有沒有載入新設定，靠比對雜湊。** 新設定無效時 Vector 拒絕載入、繼續跑舊設定，而且不輸出失敗計數。

**所有租戶共用一個 sink，`AccountID` header 逐筆渲染**（sink 是 Vector 把事件送出去的輸出端）。

- **不混批是隔離的前提**：Vector 的 `http` sink 依渲染後的（URI, headers）分組成批，每個請求只來自一組。CI 以釘住的 Vector 版本抓包驗證。
- **送出前再擋一次**：只放行整數且 ≥ 1000 的 `account_id`，因為空字串會渲染成分區 0，也就是平台分區。這是第二道防線。
- **每租戶限流**：gateway 為每個請求寫一列稽核，被 429 擋下的也算，所以單一租戶灌量就能塞滿所有租戶共用的 buffer。超過限流的列只從租戶副本丟掉，`0:0` 不受限流。

產生器的輸入輸出、header 的寫法與限流的額度見[規格](../design/tenant-log-isolation.md#平台副本與租戶副本)。

### Token

沿用 ADR-404 的 federation JWT（RS256、預設 4 小時效期、撤銷集、gateway 限流為補償控制），新增數值 claim `account_id`。

| 項目 | 做法 | 理由 |
|---|---|---|
| 簽發 | tenant-api `POST /api/v1/federation/tokens`，帶 `capability=logs` | 不另起服務；未帶 `capability` 時簽的是指標 token |
| `account_id` claim | 該租戶的 AccountID（uint32） | gateway 讀驗過章的 claim 寫成 header |
| 能力分離 | 日誌 token 的 `aud` 是 `tenant-federation-logs`，指標 token 是 `tenant-federation` | Envoy `jwt_authn` 原生強制 audience，指標 token 打日誌端點回 403。不採「同一個 token 帶多個 scope claim」：`jwt_authn` 不認得那種 claim，要手寫檢查，防護點更弱 |

### 三層資源防護

沿用 ADR-404 的三層分工，但日誌沒有 sample／series 上限，主要靠**時間範圍上限**，`/select/logsql/query` 另由 gateway 強制**回傳筆數上限**。

#### 儲存後端的查詢上限

日誌庫限制每個查詢的時間範圍與執行時間，以及同時執行的查詢數與排隊時間。時間範圍上限擋沒有時間過濾或範圍過寬的查詢，是日誌的主要防護；執行時間上限要短於 gateway 的 30 秒逾時，讓內層先放棄；同時執行的查詢數保護記憶體。預設值見[規格](../design/tenant-log-isolation.md#儲存後端的查詢上限)。

#### Gateway 限流

沿用 ADR-404 的每 IP、每 token、每租戶限流，以及每個 token 同時進行的查詢數上限。並發上限對日誌特別有用：VictoriaLogs 邊掃邊回傳，名額要到回應傳完才釋放，一個 token 同時掛著的長查詢因此有上限。

限流與並發上限都是每個 Envoy 實例各算各的，gateway 自動擴展時，單一 token 實際放行的量約是設定值乘上副本數（細節見[租戶指標聯邦規格](../design/tenant-metrics-federation.md#gateway-驗章撤銷與限流)）。叢集層級的後盾是儲存後端的並發上限：不論 gateway 有幾個副本，實際同時執行的查詢數都有上限。這是緩解，不是根治。預設值與指標見[規格](../design/tenant-log-isolation.md#gateway-限流)。

#### 查詢端點白名單

VictoriaLogs 的查詢端點逐一列名放行，不用前綴比對；其餘（包括 `/select/logsql/tail`、`/insert/*` 與任何新端點）一律 403。清單與比對方式見[規格](../design/tenant-log-isolation.md#查詢端點白名單)。

刻意不放行 `/tail`：它是即時的長連線，查詢的執行時間上限管不到連線壽命，會長期佔住並發名額；查稽核日誌也不需要即時追蹤。

**`limit` 上限。** `/query` 沒帶 `limit` 時，時間範圍內每一筆符合的日誌都會回傳；`field_values` 與 `stream_field_values` 列出一個欄位的所有不同值，`field_values?field=_msg` 列出的就是日誌本文。所以 gateway 限制這三個端點的 `limit`，上限可設定，三個端點共用。

- **`/query` 拒絕、不補值或調降**：補值或調降會讓租戶拿到被截斷的結果卻無從得知，容易被當成完整的稽核紀錄；直接拒絕讓請求者自己決定縮小範圍或分批查。
- **另外兩個端點補值**：Grafana 的 VictoriaLogs data source 可能不帶 `limit` 就呼叫 `field_values`，拒絕會讓變數與下拉選單失效。被截斷的候選值清單可以接受，被截斷的稽核紀錄不行。
- **有歧義就拒絕**：URL 與 POST body 一起檢查，重複的 `limit` 與 gateway 讀不懂的 body 都拒絕，不留 gateway 與日誌庫讀到不同值的空間。

每種請求的結果見[規格](../design/tenant-log-isolation.md#查詢端點白名單)。

### 稽核

- **資料面（誰查了哪些日誌）**：gateway 的存取日誌 JSON，與 ADR-404 同一份格式，`account_id` 欄位有值（以及 `token_id`、LogsQL 查詢、狀態碼、耗時）。聚合指標是 `tenant_log_query_requests_total`。
- **控制面（誰授權、改了什麼）**：token 的生命週期在 token store ConfigMap；AccountID 配發與可見度選擇的變更記在 state store 的 `state_write` 稽核日誌（見 [ADR-300 §稽核](./300-runtime-state-lives-in-a-configmap-state-store.md)）。

被拒比例異常與投影管線各有告警，見[規格](../design/tenant-log-isolation.md#稽核)。

## AccountID 配發規則

AccountID 是租戶在日誌庫裡的分區編號，一個 uint32。兩個租戶拿到同一個號碼，或新租戶拿到舊租戶的號碼，就是跨租戶外洩，所以配發的唯一目標是**一個號碼終生只屬於一個租戶**。

**誰配、什麼時候配。** 只有 tenant-api 配發：租戶第一次簽日誌 token 時當場配發，或由平台管理員一次替所有還沒有號碼的租戶補配。已有號碼的租戶拿回原號碼。

**怎麼配。**

| 規則 | 理由 |
|---|---|
| **從 1000 起單調遞增、永不回收** | 0 是平台分區（沒有 `AccountID` header 的請求落在這裡），1–999 保留給平台自己的串流。退租後若把同一個號碼配給新租戶，而舊日誌還在保留期內，新租戶就讀得到前租戶的日誌；所以退租不刪配發 |
| **紀錄在帳本** | 帳本 `_account_registry.yaml` 記下 `next_account_id`（下一個要發的號碼）與 `tenant_id` → `account_id` 的配發表，存在 tenant-api 的 state store（沒有 git 歷史；儲存、寫入一致性與稽核見 [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)）。每次配發都在同一次 compare-and-swap（先比對版本、相同才寫入）內對最新帳本計算，所以並行配發不重號也不掉號 |
| **不用雜湊映射** | 把字串 `tenant_id` 雜湊成 uint32（例如 FNV-1a）有生日悖論碰撞，兩個租戶撞到同一個號碼就是外洩。一律由帳本發號；不引入外部資料庫，ConfigMap 是叢集原生物件，uint32 的約 40 億個值也夠用 |
| **JWT 放數值 claim** | gateway 直接讀 claim 寫成 header |

**衝突怎麼辦。** 一律拒絕，不猜：帳本損壞時拒絕配發；帳本空白或遺失、而 conf.d 已有租戶時，拒絕配發，開機時拒絕啟動；仍有效的日誌 token 與帳本不符時，拒絕啟動；投影產生器或備份還原遇到矛盾的號碼，整次拒收。各項的判準與兩個配發入口見[規格](../design/tenant-log-isolation.md#accountid-配發規則)。

### 單調性靠什麼守

帳本自己守不住單調：帳本和它的備份同在 `tenant-api-state`，把舊備份蓋回去，計數器與配發表會一起倒退，而且彼此一致。所以另有一個不跟帳本一起還原的見證者：

- **高水位**：配發過的最大 AccountID，記在 federation token store ConfigMap（`tenant-federation-store`），不在帳本所在的 `tenant-api-state` 裡。
- **先預留高水位、再寫帳本**。兩個寫入落在不同物件，無法一次原子寫完；先寫高水位，中途失敗時高水位只會領先、不會落後。反過來先寫帳本，高水位寫入失敗後若再發生倒退，倒退會被誤認成「高水位落後」而放過。
- **每次配發前、以及開機時比對**帳本與高水位。上一次預留沒寫進帳本時，跳過整段再配發，不會重發任何號碼；帳本倒退到更早的狀態時，拒絕配發，開機時拒絕啟動，直到還原合併。

**還原備份一律經 `tenant-api state restore`**（操作與其他紀錄怎麼還原見 [ADR-300 §備份與還原](./300-runtime-state-lives-in-a-configmap-state-store.md)），帳本只合併、不覆蓋：配發取現行帳本、備份、有效日誌 token 三者的聯集；`next_account_id` 只升不降，而且至少比備份的計數器高出一段安全邊際。邊際涵蓋「兩份 ConfigMap 一起從同一份備份還原」：這時高水位與 token 紀錄也一樣舊，備份之後配發的號碼沒有任何地方記得，只能整段跳過。

**已有租戶的平台第一次啟用聯邦時，帳本由 `tenant-api state init-registry` 明示建立。** 這時沒有帳本是正常的，但開機檢查分不出它和「帳本遺失」，所以照樣拒絕啟動，由平台管理員判斷後建立。只要還有配發過的跡象（帳本有內容、有高水位、或有效日誌 token 帶著號碼），這個指令就拒絕。沒有跡象不等於沒配發過：帳本與 token store 可能一起遺失，而舊日誌還在，所以新帳本的 `next_account_id` 也先跳過一段安全邊際，不從 1000 開始。

比對的三種狀況、`next_account_id` 的算式與數字範例見[規格](../design/tenant-log-isolation.md#單調性靠什麼守)。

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

- **租戶副本目前還開不起來。** 產生器用的 `log-projection` 子指令還沒有隨任何 tenant-api 版本發布，所以 Vector chart 的 `logProjection.enabled` 預設關閉，也不給產生器映像的預設 tag；沒指定 tag 就開啟會 render 失敗。在那之前，租戶自己的分區裡沒有資料可查。
- **租戶應用日誌延後。** 要先有另一份日誌進入端的設計，依 namespace 蓋章並滿足上面的契約與節點隔離硬化；屆時沿用同一個 gateway 模式與由帳本產生的對映，`ProjectID=1`；應用日誌的量遠大於稽核列，共用 sink 的 buffer 與每租戶限流要一併重估。觸發條件：合約把「應用日誌代管與合規稽核」列為必選；或客戶願意付加值授權費，足以支撐儲存擴容與節點採集架構的常態維運成本。
- **蓋章失效的偵測只看得到帶已驗證 AccountID 的列，而且只涵蓋 `federation_audit` 這個類別。** 從不查日誌的租戶沒有列可數。列被投影到**錯的**分區也不算「落進 `0:0`」，這一面靠對照表直接取自帳本、產生器拒收矛盾的號碼來防。開放其他類別時，判準要跟著那個類別的可信身分來源一起設計。
- **能在 gateway 的 namespace 起 pod、且 owner 名稱符合 gateway 前綴的人，寫出的列會照常蓋進對映得到的租戶分區。** 這是既有的風險，依賴〈日誌進入端的契約〉對 namespace 隔離的前提。
- **租戶隔離依賴 Vector `http` sink 的分批行為。** 升級 Vector 時，抓包測試在 CI 以釘住的版本重跑，轉紅就不能升。
- **VictoriaLogs 本身的分區沒有被平台測試驗證。** gateway 的 E2E 驗證的是 gateway 送出的 header，不是 VictoriaLogs 對每個端點的隔離。
- **`limit` 只管 `/query`、`field_values`、`stream_field_values`。** 其他白名單端點只受時間範圍、執行時限與 VictoriaLogs 每個 pipe 的記憶體預算限制，仍能回傳以日誌內容為鍵的結果。`/query` 的 `offset` 也沒有上限。
- **產生器讀得到兩份輸入 ConfigMap 的全部內容。** Role 只能限到 ConfigMap、限不到 key，所以產生器讀得到整份 state ConfigMap 與每一份 conf.d ConfigMap（conf.d 可能含 SMTP 密碼與 webhook URL）。這份權限只在產生器自己的 Pod 上。
- **租戶副本是盡力而為，而且落後於設定。** buffer 滿了或超過每租戶限流的列會被丟掉，`0:0` 仍有完整的列；對映與選擇的變更要等產生器與 Vector 各自的下一輪才生效。
- **投影租戶數受 ConfigMap 1 MiB 上限限制。** 租戶 ID 都是最長的 63 個字元時，約 4,600 個租戶寫不進去；曾經投影過、已下架的租戶也占空間。超過時新的對映不生效，沿用上一份。
- **不同日誌類別無法有不同保留期，也不能跨 `ProjectID` 一次查詢。** 社群版 VictoriaLogs 的保留期是全域單一值，也沒有多租戶查詢；應用日誌開放後，要更長的保留得另起一個實例或用企業版，租戶要同時看營運與應用日誌得分兩次查。
- **單 pod 日誌庫。** `helm/victorialogs` 預設單副本，容量是按寫入量估的。租戶查詢是疊上去的讀取負載，單 pod 同時是單點故障與擴展上限；開放更多租戶前要重估容量與高可用。

各項的數字、細節與只影響維運的限制見[規格](../design/tenant-log-isolation.md#後果與已知限制)。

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

- [租戶日誌隔離與投影規格](../design/tenant-log-isolation.md)：本 ADR 的判準、欄位、預設值、範例、限制的細節與實作位置。
- [ADR-404](./404-tenants-pull-their-own-metrics-back.md)：租戶把指標拉回自家系統；本 ADR 沿用它的 gateway、token 與三層防護。
- [ADR-401](./401-multi-cluster-deployment.md)：平台內部的多叢集 federation。
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md)：簽發 token 的 tenant-api 是什麼、怎麼寫設定。
- [ADR-406](./406-detecting-a-silently-undone-federation-token-revocation.md)：撤銷紀錄被竄改的偵測，同樣用 Vector 與 VictoriaLogs。
- [ADR-207](./207-configuration-split-into-immutable-configmaps.md)：conf.d 切成多個不可變 ConfigMap。
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)：帳本與可見度選擇所在的 state store：寫入一致性、RBAC、稽核、備份與還原。
- [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md)：Vector／VictoriaLogs 維運；[`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md)：租戶可見的類別與欄位；[`tenant-federation.md`](../integration/tenant-federation.md)：租戶上手指南。
