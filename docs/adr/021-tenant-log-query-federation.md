---
title: "ADR-021: 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束"
tags: [adr, federation, multi-tenant, logs, observability, security]
audience: [platform-engineers, contributors]
version: v2.10.0
lang: zh
id: ADR-021
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-05-24
updated_at: 2026-12-09
---

# ADR-021: 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束

## 狀態

✅ **Accepted**（v2.9.0）。

- 2026-10-11 修訂：AccountID 帳本與 federation 白名單、子集移出 conf.d 的 git 樹，改存 tenant-api 的 state store（Kubernetes 上是 `tenant-api-state` ConfigMap，單機是一個目錄），寫入改為 compare-and-swap（先比對版本、相同才寫入），不再 commit。原因：那些 commit 從不 push，chart 預設的 emptyDir 一重啟就沒了，帳本遺失正是本 ADR 要防的 AccountID 重發。同日另一項修訂：開機時比對仍有效的日誌 token 與帳本，不一致就拒絕啟動；備份改經 `tenant-api state restore` 合併還原，不再直接覆蓋。
- 2026-10-13 修訂：AccountID 的高水位另記在 federation token store ConfigMap，運行中被蓋回的舊帳本會被擋下；`state restore` 的計數器加上安全邊際。見「單調性靠什麼守」。
- 2026-11-07 修訂：日誌庫前方加上依消費端授權的 vmauth，gateway 以自己的帳密連線；它不做租戶路由，與「不用 vmauth 做租戶路由」的決定不衝突，見替代方案。
- 2026-11-22 修訂：兩項 gateway 變更。其一，gateway 開始限制 `/select/logsql/query`、`field_values`、`stream_field_values` 的 `limit`：不合法、超過上限或重複出現一律拒絕（`400`），缺少時 `/query` 拒絕、另外兩個端點補上上限值，見「查詢端點白名單」。其二，ADR-020 新增的每 token 並發上限在日誌查詢模式同樣生效，「Gateway 限流」與「已知限制」改寫為限流加並發上限。
- 2026-11-22 修訂：實作「該蓋章卻落進 `0:0`」的偵測：Vector 計數帶已驗證 AccountID 卻沒進租戶分區的 audit 列，rule pack 以 `TenantProjectionStampMissing` 告警。見「日誌進入端的契約」。
- 2026-11-22 修訂：租戶自選的可見度子集已實作。租戶經 tenant-api 選擇自己的日誌副本保留哪些欄位，選擇存在 state store，Vector 在寫入時套用，只能縮小平台策展的欄位。見「租戶自選的可見度子集」。
- 2026-12-03 修訂：投影對象與 AccountID 對映改由帳本與 conf.d 產生，不再手抄。投影對象＝帳本有 AccountID、且 conf.d 開了 `_log_projection: enable` 的租戶；一個獨立的 tenant-api 產生器（單副本 Deployment，有自己的 service account）讀這兩份輸入與可見度紀錄，填進 chart 產生的 Vector 設定樣板，寫進一個 ConfigMap；每個 Vector Pod 掛載它、定期檢查並自動重新載入。Vector 自己的 service account 不讀任何 ConfigMap。手抄的對映、比對手抄值的啟動檢查與它的告警一併移除。見「平台副本與租戶副本」。
- 2026-12-06 修訂：所有租戶改走同一個 Vector sink，`AccountID` header 依每筆事件渲染；每租戶一個 sink 在數百個租戶就耗盡記憶體。sink 前加上帳號格式檢查與每租戶限流。見「平台副本與租戶副本」與「後果與已知限制」。
- 2026-12-09 修訂：產生器改經 threshold-exporter chart 的索引讀 conf.d。conf.d 切成多個以內容雜湊命名的 ConfigMap（ADR-042）之後，名字隨內容變，Vector 的 chart 無法事先在 Role 裡寫出；改由掛載它們的 exporter chart 建一份固定名字的索引 ConfigMap，與只對索引和那些名字有 `get` 的 Role，綁給產生器的 service account。見「平台副本與租戶副本」。

**範圍**：租戶查「平台**關於它**的營運日誌」（目前是它自己的 federation 查詢稽核紀錄）已實作。租戶查**自己工作負載的應用日誌**延後，要等日誌進入端的另一份設計（見「已知限制」）。

> 依語言政策，本 ADR 不另製 `.en.md`。

## 決策摘要

租戶在平台上就地查詢屬於自己的日誌，不拉回自家系統。平台只負責**查詢授權**：解析租戶身分、在查詢路徑上強制隔離、決定哪些內容可見。

隔離用日誌庫 VictoriaLogs 原生的租戶分區：每筆日誌寫入與查詢都帶 `(AccountID, ProjectID)` 兩個 header，查詢只看得到該分區。[ADR-020](./020-tenant-federation.md) 的 federation-gateway 新增 `victorialogs` 模式，從驗證過的 JWT 取出數值 claim `account_id`，覆寫成 `AccountID` header。平台不自寫查詢端點，也不自寫 LogsQL（VictoriaLogs 的查詢語言）過濾。

日誌如何送進平台、如何蓋上可信的租戶身分，是另一份設計；本 ADR 以一份可驗證的契約約束它。

與 ADR-020 的關係：ADR-020 讓租戶把指標**拉回**自家系統（prom-label-proxy 注入 `{tenant="X"}`）；本 ADR 讓租戶在平台上**就地查**日誌。資料流向與隔離機制都不同，但共用同一套 gateway 與 token。

## 背景

### 租戶要什麼

客戶實際想要的是查自己工作負載的應用日誌，就地在平台查即可，不一定要拉回去。平台另外判斷，讓租戶看「平台關於它的營運紀錄」（例如它的 federation 查詢為何被拒）是必要的，而且同一套授權機制之後可以延伸到應用日誌。客戶端的訊號還不是硬性的合約要求，所以先做平台營運日誌，應用日誌延後。

這是平台對客戶、跨組織的讀取，信任邊界與稽核需求等同 ADR-020。

### 難在哪裡

1. **隔離必須由後端強制。** Grafana 層的過濾是信任 client，不是安全邊界。
2. **隔離是兩端共同的性質。** 寫入時蓋的租戶身分、查詢時強制的分區，任一端弱就外洩。本 ADR 只擁有查詢端，所以寫入端的蓋章必須以明確的契約約束，不能假設別人做對。
3. **日誌庫是 VictoriaLogs（LogsQL），不是 Prometheus（PromQL）。** 直覺上「沿用 ADR-020 的 prom-label-proxy」不成立（見替代方案）。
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

gateway 本來就有多種模式：`prom-label-proxy`（注入指標標籤）、`vm-cluster`（改寫 `/select/<id>/` 路徑）。日誌是第三種 `victorialogs`，注入的是 **header**，不是標籤也不是路徑。`jwt_authn` 驗章、撤銷集檢查、每 IP／每 token／每租戶三層限流、稽核日誌全部沿用。

`victorialogs` 模式只接受 audience 為 `tenant-federation-logs` 的 token（chart 在渲染時強制）；`ProjectID` 固定為 0，代表平台營運日誌。

平台負責：

1. **gateway 的 `victorialogs` 模式**：驗章 → 覆寫租戶 header → 只轉送列名的查詢端點。
2. **tenant-api**：為租戶配發穩定的 uint32 AccountID；簽日誌 token 時把它放進數值 claim；列舉與撤銷沿用 ADR-020 的 token 機制。
3. **可見度**：只有特定類別的日誌、特定欄位會進租戶分區；租戶可再從這些欄位中選自己要保留的子集（見下）。
4. **稽核與指標**：誰查了哪些日誌、有沒有異常。

### 注入前驗證 AccountID

VictoriaLogs 對**沒有** `AccountID` header 的請求，預設當成分區 0，也就是平台自己的分區。所以一個缺 `account_id` claim 的 token（tenant-api 的 bug、空字串），若讓請求照樣過去，租戶會讀到平台日誌，這是越權。

做法：gateway 的 Lua（`revoked_check.lua`）在注入**之前**檢查 claim，缺少、非數字、非整數、小於 1000（0–999 是保留區，0 是平台分區）或大於 2³²−1 的一律回 403。合法才用 `replace()` 寫入 `AccountID` 與 `ProjectID`；`replace()` 無條件覆寫 client 自己帶的同名 header，偽造在注入點就被關死。

> ⚠️ **不要**把 `AccountID`／`ProjectID` 列進 route 或 vhost 的 `request_headers_to_remove`。那個動作由 router filter 執行，排在注入 header 的 Lua **之後**：列進去會刪掉 Lua 剛寫入的已驗證值，請求到 VictoriaLogs 時沒有 `AccountID`，正好落進平台分區。理由寫在 `helm/federation-gateway/files/revoked_check.lua` 與 `files/envoy.yaml` 的註解裡。

gateway 轉送時，`Authorization` header 換成 gateway 自己連日誌庫的帳密（見替代方案的 vmauth 一段）。

### 日誌進入端的契約

> **本 ADR 的隔離保證，上限等於進入端蓋章的誠實度。** 這份契約把責任切出去，但不甩鍋：以明確、可驗證的形式約束另一份設計。

日誌進入端（不論是平台元件的 stdout，還是將來租戶工作負載的日誌）**必須**：

1. **不信任日誌內容**：內容裡自帶的 `tenant_id` 或任何租戶身分欄位，一律視為不可信。
2. **由基礎設施蓋章**：租戶身分（換算成 uint32 AccountID）由節點上的 Vector DaemonSet 依可信來源決定（認證過的連線、Kubernetes namespace、GitOps 管控的標籤），寫成 VictoriaLogs 的 `AccountID` header。這對應 ADR-020 的「proxy 不信查詢字串裡的 `tenant_id`」與「資料層必須帶 `tenant` 標籤」。

gateway 在查詢路徑上強制 `AccountID=X`，若寫入端蓋錯或可被偽造，查詢端會「忠實地」把錯租戶的日誌送出去，而且沒有任何錯誤訊號。

**蓋章失效的偵測。** 平台保留一個結構性的檢查：本該帶租戶身分、卻只落進平台分區 `0:0` 的日誌，發標準的 Alertmanager 告警（`warning`，通知平台維運）。它**不**自動切斷租戶的查詢（誤判會切斷合法租戶、引發 SLA 事故），也不做依內容的異常偵測或自動斷流。

「本該帶租戶身分」要有一個不靠猜的判準。目前會進租戶分區的只有 gateway 的 `federation_audit` 列，而這些列有一個欄位就是判準：`account_id`。gateway 的 Envoy 把它從 logs token **已驗章**的 claim 寫進稽核 JSON；tenant-api 只為配發過 AccountID 的租戶簽這個 claim；指標 token 沒有這個 claim，那一欄是空的。所以一列帶著合法 `account_id`（1000 到 2³²−1 的整數，寫成 JSON 數字或純十進位字串；tenant-api 簽的是 uint32 的 JSON 數字。gateway 注入前的檢查還接受 `"1000.0"`、`"0x3E8"` 這類寫法，這裡不接受，所以這個判準比 gateway 嚴、但與它相容）就表示「這個租戶有分區」。再加一個條件：請求要真的被 gateway 轉給日誌庫（稽核列的 `upstream` 有值）。gateway 自己回掉的請求，例如退租租戶拿已撤銷、還沒到期的 token 打進來得到的 403，沒有讀到任何日誌，不算。符合這兩個條件、卻沒進分區的列，每一次都是錯，不必跟歷史量比較。

做法是在 Vector 的寫入管線上，從分流後的同一份事件旁接一個只讀不寫的檢查，數出兩種情況，交給 rule pack：

| `reason` | 條件 | 常見原因 |
|---|---|---|
| `not_projected` | `federation_audit` 列，`tenant_id` 空白或未投影 | 租戶已拿到 logs token，conf.d 還沒開 `_log_projection: enable` |
| `origin_rejected` | 列因來源 pod 不符 gateway 的 workload 名而被改判為 `suspicious_audit` | 偽造的列；或名稱前綴設錯，連真 gateway 也被擋，所有租戶分區都會變空 |

輸入與輸出的對照（只有 `tenant-alpha → 1000` 被投影；`tenant-gamma` 在帳本有 1002 但沒開旗標。四列 gateway 稽核 JSON 依序送進 Vector 設定）：

```text
{"tenant_id":"tenant-alpha","account_id":"1000","status":200,"upstream":"10.42.7.13:9428"}   → 進 AccountID 1000，不計
{"tenant_id":"tenant-gamma","account_id":"1002","status":200,"upstream":"10.42.7.13:9428"}   → 只在 0:0，計為 not_projected
{"tenant_id":"tenant-gamma","account_id":"","status":200,"upstream":"10.42.7.13:9428"}       → 指標 token 的列，不計
{"tenant_id":"tenant-gamma","account_id":"1002","status":403,"upstream":null}                → gateway 自己回掉，不計

vector_tenant_projection_stamp_missed_events_total{reason="not_projected"} 1
vector_tenant_projection_stamp_missed_events_total{reason="origin_rejected"} 0
```

兩種 `reason` 的計數在 Vector 啟動時就以 0 出現並一直保留，沒有漏蓋章時也一樣，第一列才看得出是計數的增加。rule pack 的 `TenantProjectionStampMissing` 在一小時內計數有任何增加就告警；Vector pod 換新後，新的計數若一出現就大於 0（停機期間的日誌在 Prometheus 第一次抓取前就已計入）也算，一列就維持一小時，所以少查日誌的租戶不會在兩次查詢之間時響時停。處置寫在 [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §8.7。它看不到的範圍列在「已知限制」。

開放租戶應用日誌之前，還要先硬化節點隔離：依 namespace 蓋章的前提是 Kubernetes 的 pod 邊界可信。租戶工作負載若逃出容器（特權逃逸、掛載節點 socket），可以在節點層干擾 Vector 或偽造別的 namespace 的標籤。所以先決條件包含對租戶工作負載強制 Pod Security Standards（Kubernetes 內建的 pod 權限分級，例如禁止特權容器與掛載節點路徑）與 AppArmor／Seccomp（Linux 核心限制程序能存取哪些檔案、能呼叫哪些系統呼叫的機制）。這與既有的殘餘風險相關：Vector DaemonSet 以 root 加 `DAC_READ_SEARCH`（略過檔案讀取權限檢查的 Linux capability）讀取整個節點的 pod 日誌。

### AccountID 配發規則

| 規則 | 理由 |
|---|---|
| **單調配發、永不回收** | 退租後若把同一個 AccountID 配給新租戶，而舊日誌還在保留期內，新租戶就讀得到前租戶的日誌 |
| **配發紀錄在 tenant-api state store 的帳本** | 帳本 `_account_registry.yaml` 對映 `tenant_id`（字串）與 `account_id`（uint32），存在 `tenant-api-state` ConfigMap。每次配發在 compare-and-swap 內對最新帳本計算，並行配發不重號也不掉號；每次寫入記一筆 `state_write` 稽核日誌。帳本沒有 git 歷史 |
| **JWT 放數值 claim** | gateway 直接讀數值 claim 寫成 header |
| **不用雜湊映射** | 把字串 `tenant_id` 雜湊成 uint32（例如 FNV-1a）有生日悖論碰撞，兩個租戶撞到同一個 AccountID 就是外洩。一律由帳本單調發號；不引入外部有狀態資料庫，ConfigMap 是叢集原生物件，uint32 的約 40 億個值也夠用 |

既有租戶可由平台管理員一次性補配發（`POST /api/v1/federation/accounts/backfill`）。

### 單調性靠什麼守

配發只會讓計數器往上；讀帳本時，任何已配發的 id 大於等於計數器就拒絕；帳本空白或遺失、而 conf.d 已有租戶時，拒絕配發。但帳本和它的備份同在 `tenant-api-state`：把舊備份蓋回去，計數器與配發表會一起倒退，而且彼此一致，帳本本身看不出來。所以另有一個不跟帳本一起還原的見證者：

- **高水位**：配發過的最大 AccountID，記在 federation token store ConfigMap（`tenant-federation-store`）的 annotation `tenant-api.vibe/account-id-high-water`，旁邊的 `…-base` 記下預留當時帳本的 `next_account_id`。用 annotation 而不用 data key，是因為 federation-gateway 把這份 ConfigMap 的 data 整份掛進 pod，annotation 不會被掛進去。
- **先預留高水位、再寫帳本**。兩個寫入落在不同物件，無法一次原子寫完；先寫高水位，中途失敗時高水位只會領先、不會落後，任何寫進帳本的 id 都已被它涵蓋。反過來先寫帳本，高水位寫入失敗後若再發生倒退，倒退會被誤認成「高水位落後」而放過。
- **每次配發前、以及開機時比對**帳本的 `next_account_id`：

  | 狀況 | 意思 | 處置 |
  |---|---|---|
  | 高於高水位 | 帳本涵蓋所有已配發的 id | 照常；高水位若落後（例如升級後第一次啟動）就補齊 |
  | 介於 base 與高水位之間 | 上一次預留沒寫進帳本：寫入失敗，或剛好那次寫入被蓋回。一次補配發算一次預留 | 跳過整段再配發；跳號不會重發任何 id |
  | 低於 base | 帳本倒退到更早的狀態 | 拒絕配發，開機時拒絕啟動，直到經 `tenant-api state restore` 合併 |

  已有 id 的租戶照常取得原 id：它在帳本裡的配發不是倒退弄丟的那部分。
- **開機另比對仍有效的日誌 token**：token 的 `account_id` 大於等於計數器、或與帳本對該租戶的配發不一致，就拒絕啟動。

還原備份一律經 `tenant-api state restore`，帳本只合併、不覆蓋：配發取現行帳本、備份、有效日誌 token 三者的聯集，同一租戶在兩處的 id 不同、或同一個 id 屬於兩個租戶時，整次拒絕、不寫入。計數器取下列最大值，只升不降：現行計數器、備份計數器加上安全邊際、聯集中最大 id + 1、高水位 + 1。安全邊際預設是 conf.d 租戶數的兩倍、至少 10000，可用 `--account-id-margin` 指定。它涵蓋「兩份 ConfigMap 一起從同一份備份還原」的情況：這時高水位與 token 紀錄也一樣舊，備份之後配發的 id 沒有任何地方記得，只能整段跳過（etcd 還原快照時用 `--bump-revision` 把版本號往前跳一大段，處理的是同一個問題）。邊際加在備份的計數器上，所以同一份備份以同樣的邊際還原兩次，第二次不會再變。帳本空白但高水位還在（重新安裝）時，用 `state restore --no-backup` 只合併現行帳本、token 與高水位。

**範例**：

```text
# 現行帳本                  # 一週前的備份
next_account_id: 1002      next_account_id: 1001
allocations:               allocations:
  t-a: 1000                  t-a: 1000
  t-b: 1001
# 高水位：1001（預留時帳本 next 為 1001）
```

- 用 `kubectl apply` 把備份蓋回後，帳本 `next_account_id` 變成 1001，等於高水位的 base，屬「上一次預留沒寫進帳本」：下一個要日誌 token 的租戶 `t-c` 拿到 1002，跳過 1001，不會讀到 `t-b` 的日誌。若備份更舊（計數器低於 base），配發一律拒絕，直到還原。
- 經 `state restore`（預設邊際 10000）合併：帳本保有 `t-b: 1001`，`next_account_id` 變成 11001，`t-c` 拿到 11001。

這組數字由 `components/tenant-api/internal/federation/account/highwater_test.go` 的 `TestADR021Example` 逐一驗證：

```text
$ cd components/tenant-api && go test ./internal/federation/account/ -run TestADR021Example -count=1 -v
=== RUN   TestADR021Example
=== PAUSE TestADR021Example
=== CONT  TestADR021Example
2026/11/21 23:36:45 WARN account: skipping AccountIDs the high-water mark reserved but the registry never received event=account_id_high_water_skip next_account_id=1001 high_water=1001 skipped_through=1001
--- PASS: TestADR021Example (0.00s)
PASS
ok  	github.com/vencil/tenant-api/internal/federation/account	0.019s
```

這套檢查有四個已知的缺口，列在「已知限制」。

### 寫入時只留白名單欄位

平台營運日誌含基礎設施拓樸，**預設不對租戶可見**。

- Vector 在寫入租戶分區**之前**，只照白名單 `tenantProjectionKeepFields`（`helm/vector/values.yaml`）從零重建每一列，不在清單上的欄位一律不帶。這裡用黑名單會失效：gateway 的稽核 JSON 被整份合併進事件，原始 `.message` 字串也還帶著每個欄位（包括後端 IP:port），將來新增的欄位也會默默跟進來。白名單由 `helm/vector/tests/projection_tests.yaml` 的 `vector test` 在 CI 驗證：餵進帶有各種拓樸欄位的列，斷言這些欄位在租戶副本中**不存在**。
- **可見的只是一部分**：只有 `log_type=federation_audit`、且 `tenant_id` 非空並對應得到 AccountID 的列會進租戶分區。`gateway_operational`（Envoy 操作層錯誤，不屬於任何租戶）、JWT 驗證失敗的列等其他類別永遠只在平台分區（`0:0`）。哪些類別、哪些欄位對租戶可見的目錄見 [`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md)。
- 寫入時就丟掉，代表**事後無法復原**：改白名單只影響之後寫入的列。對「本來就不該給租戶看」的拓樸欄位可以接受。可見度規則若需要頻繁調整，替代做法是在查詢時才剝除欄位（可隨時改、但漏濾的風險落到查詢路徑上），目前延後。

這份白名單與目錄是**治理**，不是安全邊界：跨租戶隔離完全來自 VictoriaLogs 的 `(AccountID, ProjectID)` 分區，租戶查得到的恆等於自己分區裡的列。

### 租戶自選的可見度子集

可見度分兩層：平台策展哪些日誌類別、哪些欄位可以進租戶分區（上一節），租戶再從這些欄位中選自己的副本要保留哪些。例如租戶不想讓自己的查詢文字（`query`）留在分區裡、被它所有的 token 持有者讀到，就可以不選它。

- **選擇存在哪裡**：tenant-api 的 state store，每個租戶一筆 `_log_visibility.<tenant>.yaml`，與 ADR-020 的指標子集同一個 store、同樣以 compare-and-swap 寫入並記 `state_write` 稽核日誌。經 `GET`／`PUT /api/v1/tenants/{id}/federation/log-visibility` 讀寫；`PUT` 要該租戶的 admin，門檻與指標子集、簽發 token 相同。
- **可選的欄位**：`tenantProjectionKeepFields` 扣掉四個永遠保留的欄位：`tenant_id`、`log_type`（分區的身分，也是 stream field）、`timestamp`（事件時間），以及 `log_event_id`（值班回 `0:0` 找完整那一列的關聯鍵）。四個欄位列在 `helm/vector` 的 `tenantProjectionAlwaysVisibleFields`，這組值不能改，覆寫會讓 chart 渲染失敗：tenant-api 把其餘欄位全部開放給租戶選，改了這組就會在 tenant-api 不知情下蓋掉租戶的選擇。`status` 雖是租戶分區的 stream field 仍可拿掉，拿掉後新寫入的列沒有這個 stream 標籤，以 `status` 過濾查不到它們。
- **任何讀不懂的輸入都不會變成「全部欄位」**：最寬的選擇是「回到預設」，所以 tenant-api 拒絕不在可選清單上的欄位、重複的欄位與永遠保留的欄位，也拒絕任何會被寬鬆解析讀成 `fields: null` 的請求：沒有 `fields` 鍵、鍵名拼錯或大小寫不同、多出其他鍵、物件後面還有資料。回到預設必須明寫 `{"fields": null}`。讀取已存的紀錄同樣嚴格：缺 `fields` 鍵、有未知的鍵或空白的紀錄視為損壞，`GET` 回 500，不當成預設。
- **沒選就是平台預設**：沒有紀錄、或 `fields: null`，保留平台策展的全部欄位，包括平台日後新增的欄位，與加入這一層之前的行為相同。`fields: []` 只留四個永遠保留的欄位。
- **在哪裡強制：寫入時，Vector 的租戶投影。** 產生 Vector 設定的產生器（見「平台副本與租戶副本」）從 state store 讀出每個租戶的選擇，以 tenant-api 自己的解析與驗證判讀，填進設定裡的租戶 → 欄位對照表。紀錄損壞、或列了可選清單以外的欄位，產生器整次不寫、沿用上一份設定。投影重建每一列時，迴圈仍只走 `tenantProjectionKeepFields`，不在選擇裡的可選欄位不複製；重新序列化的 `message` 只由留下的欄位組成，所以被拿掉的欄位也不會藏在字串裡。白名單外的欄位沒有任何路徑能經選擇加進來。
- **為什麼不在查詢端套用**：gateway 只注入 header。要在查詢端只回某些欄位，得改寫租戶的 LogsQL（例如補一段欄位篩選），也就是本 ADR 拒絕的自寫 LogsQL 過濾：漏掉一種語法，選擇就失效，而且失效的方向是多回欄位。寫入端從白名單重建，出錯的方向是少一個欄位，維持 fail-closed。代價與上一節相同：改選擇只影響之後寫入的列，已經寫進分區的列保持原樣。

**範例**：租戶 `tenant-beta`（AccountID 1001）只保留 `status` 與 `path`。

```text
# 1. 租戶的選擇（tenant-api）
PUT /api/v1/tenants/tenant-beta/federation/log-visibility
{"fields": ["status", "path"]}

# 2. 產生器下一次讀取時填進 Vector 設定（tenant-beta 的帳本號碼 1001，conf.d 開了旗標）
account_map = {"tenant-alpha":1000,"tenant-beta":1001}
visible_map = {"tenant-beta":["status","path"]}

# 3. gateway 寫出的一筆稽核列
{"tenant_id":"tenant-beta","token_id":"tok-b","method":"GET","path":"/select/logsql/query",
 "query":"_time:5m secret-term","status":200,"duration_ms":7,"upstream":"10.42.7.13:9428","response_flags":"-"}
```

寫進 tenant-beta 分區的那一列只有 `tenant_id`、`log_type`、`log_event_id`、`timestamp`、`status`、`path`，加上投影注入的 `account_id` 與由這些欄位重組的 `message`；`query`、`method`、`token_id`、`duration_ms`、`response_flags` 都不在，`message` 裡也找不到 `secret-term` 或 `tok-b`。`upstream` 不在白名單上，本來就不會出現。`0:0` 的平台副本保留全部欄位；沒有選擇的租戶保留整份白名單。這組輸入與斷言是 `helm/vector/tests/projection_tests.yaml` 中 `tenant-beta's visibility selection narrows its copy` 這個測試；CI 先用 tenant-api 的產生器把 chart 的樣板對固定測試資料（`helm/vector/tests/projection-fixture/`）填一次，再以 `vector test` 在產生出的設定上執行。第 2 步的兩行就是那份產生出的設定裡的原文。

### 平台副本與租戶副本

租戶分區不是把 `0:0` 的資料搬過去，而是**同時寫兩份**：平台仍需要跨租戶的完整稽核視角。

- **平台完整副本**：所有類別、全部欄位照舊寫進 `0:0`，平台維運的跨租戶查詢不變。
- **租戶淨化副本**：Vector 對符合條件的稽核列，淨化後寫進對應的 `AccountID:X`（`ProjectID=0`）。租戶只有開始投影之後的歷史，不回填舊資料。
- **關聯鍵**：淨化**之前**，Vector 為每一列注入全域唯一、無語意的 `log_event_id`（UUIDv7，帶時間序的隨機識別碼），兩份副本都帶它。值班拿到租戶的截圖時，可以用它回 `0:0` 找到含節點資訊的完整那一列。
- **`tenant_id` 到 AccountID 的對映，由帳本產生**：不能直接拿字串當 AccountID。投影對象是帳本有 AccountID、**且** conf.d 設定寫了 `_log_projection: enable` 的租戶；帳本替每個租戶配號、退租也不收回，所以「有號碼」本身不是要投影的意思。查不到的 `tenant_id` 不進任何租戶分區，只留在 `0:0`。
  - **誰產生**：一個獨立的產生器：在 Vector 的 release namespace 以單副本 Deployment（`<vector>-log-projection`，更新時先停舊的再起新的）執行 `tenant-api log-projection run`。它定期（預設 30 秒）經 Kubernetes API 唯讀讀取帳本與可見度紀錄（tenant-api 的 state ConfigMap）以及 conf.d。conf.d 可能是一份 ConfigMap，也可能是 ADR-042 那樣以內容雜湊命名的多份，所以產生器先讀 exporter 的索引 ConfigMap（`threshold-config-index`，內容是 exporter 所掛 ConfigMap 名字的 JSON 陣列），再逐一讀清單上的 ConfigMap；同一個 key 出現在兩份裡就拒絕。它有自己的 service account，權限只有三項：對 state ConfigMap 的 `get`（Vector chart 建的 Role），對索引與它列出的那些名字的 `get`（threshold-exporter chart 建的 Role，因為名字只有掛載它們的那張 chart 寫得出來），兩者都以跨 namespace 的 RoleBinding 授予；以及對自己 namespace 裡唯一一個輸出 ConfigMap（`<vector>-projection`）的 `get` 與 `update`；沒有 list、watch、create、delete。Vector DaemonSet 的 service account 不讀任何 ConfigMap，只讀 `kubernetes_logs` 需要的 pods、namespaces、nodes。三份輸入各由唯一的讀者判讀：帳本與可見度紀錄用 tenant-api 自己的解析函式，conf.d 用 threshold-exporter 的載入器，所以「這份帳本讀起來是什麼」只有一個答案。
  - **產生什麼**：chart 把 Vector 設定渲染成樣板，VRL 與路由條件全部寫在樣板裡，租戶資料的位置是佔位符：租戶 → AccountID 對照表與租戶 → 自選欄位對照表。設定裡的元件不隨租戶增減，多一個租戶只多對照表裡的一項。產生器只把資料填進佔位符，不寫邏輯。樣板由 chart 掛進產生器的 Pod（`<vector>-config` 的 `vector-template.yaml`）。
  - **寫到哪裡**：結果寫進輸出 ConfigMap 的 `vector.yaml`；同一次寫入一併更新 `accounts.json`（寫過的每一組租戶 → AccountID）與註記 `dynamic-alerting.io/log-projection-config-hash`（設定的雜湊）。寫入是對讀到的那個版本（resourceVersion）做 Update，也就是 compare-and-swap：讀取之後若有別人改過這個 ConfigMap，API server 拒絕這次寫入。結果與已存的相同就不寫。chart 渲染這個 ConfigMap 時只有 metadata、不帶資料，所以 `helm upgrade` 或 GitOps 同步不會蓋掉產生器寫的內容。
  - **怎麼生效**：每個 Vector Pod 把輸出 ConfigMap 整個掛成 `/etc/vector` 目錄（不用 subPath：以 subPath 掛的檔案不會隨 ConfigMap 更新），以 `--watch-config --watch-config-method=poll` 每 `logProjection.watchPollIntervalSeconds`（預設 15 秒）檢查一次設定。kubelet 更新 ConfigMap 掛載時，是切換目錄裡一個名為 `..data` 的符號連結；Vector 預設的監看方式（Linux 的 inotify 檔案事件通知）看不到這個切換，定期比對（poll）看得到，這在 Vector 0.62.0 實測過。所以一次變更的生效時間是產生器的間隔，加上 kubelet 同步 ConfigMap 的延遲（約一分鐘），再加上一次 poll 間隔。
  - **怎麼確認 Vector 載入了**：新設定無效時 Vector 拒絕載入、繼續跑舊設定，而且不輸出失敗計數，所以比對設定的雜湊。樣板裡有佔位符 `__DA_CONFIG_HASH__`，產生器填入整份設定 SHA-256 的前 16 個十六進位字元。每個 Vector Pod 以 `static_metrics` source（數值寫在設定裡的指標來源）輸出 `vector_projection_config_info{config_hash}`，也就是它正在跑的那份設定的雜湊；產生器輸出 `da_log_projection_config_info{config_hash}`，也就是輸出 ConfigMap 裡那份設定的雜湊。某個 Vector Pod 連續 10 分鐘都沒有帶產生器那個雜湊的序列，`LogProjectionConfigNotLoaded` 告警；產生器沒有回報雜湊時不評估。這個比對要讀 Vector 的指標，所以 `logProjection.enabled` 需要 `metrics.enabled`，沒開時 chart 渲染失敗。
  - **出錯時往哪邊錯**：讀不到或不能用的輸入，不寫、沿用上一份；結果裡某租戶的號碼與 `accounts.json` 記錄的不同、或某號碼記錄上屬於別的租戶，整次拒收（帳本不會這樣變，出現就代表讀到的不是帳本，寫下去會把列送進別人的分區）。這份紀錄存在 API server，產生器重啟後仍在。輸出 ConfigMap 還沒有任何設定、而且沒有可用的輸入時，才寫出不含任何租戶的設定（只有 `0:0`）。產生器停擺時，每個 Vector Pod 照舊跑最後一份設定：它存在 API server，所有 Pod 共用同一份。這些情形各有 `LogProjection*` 告警。
- **退回**：投影是疊加層。關掉某租戶的 `_log_projection`，下一次讀取後就不再寫它的分區；關掉 chart 的 `logProjection`，Vector 回到不含任何租戶投影的設定。`0:0` 都不受影響；已寫進租戶分區的資料等保留期回收（VictoriaLogs 不支援刪單筆）。
- **所有租戶共用一個 sink，header 逐筆渲染**（sink 是 Vector 把事件送出去的輸出端）：租戶副本經 `tenant_valid`（只放行整數且 ≥ 1000 的 `account_id`）、`tenant_fair`（每租戶限流）送進同一個 `http` sink `vl_tenant`，寫 VictoriaLogs 的 jsonline 端點；`AccountID` header 由每筆事件的 `account_id` 渲染。不會混批，因為 Vector 的 `http` sink 依渲染後的（URI, headers）分組成批，每個請求只來自一組，重試送的也是同一個請求；以本機抓包測試對 Vector 0.62.0 實測，每個請求只含一個租戶的列、header 與列的租戶一致。Header 寫成 `0` 加上帳號（例如 `01008`）：Vector 不接受整個 header 只是一個事件欄位的模板，加上字面前綴就不需要它的 `dangerously_*` 開關；VictoriaLogs 以十進位 uint32 解析 AccountID，`01008` 就是 1008。`tenant_valid` 是第二道防線：`account_id` 原樣進 header，空字串會渲染成 `0`、寫進平台的 `0:0`，所以只讓帳本形狀的值通過。`account_id` 不存成列的欄位（sink 的 `except_fields`）。
  - 範例：兩個租戶的列交錯送入，sink 送出兩個請求，一個帶 `AccountID: 01000`、內含的列都是對映到 1000 的租戶，另一個帶 `AccountID: 01001`；`account_id` 為 `""`、`999`、字串 `"1005"`、物件或布林的列一個請求都不產生（`tests/shared/test_vector_tenant_sink_headers.py`）。
  - **為什麼不是每租戶一個 sink**：那樣每個 sink 的 header 是常數，隔離不靠 Vector 的分組行為，但每個 sink 常駐約 2.1 MB 記憶體，chart 的 512Mi 上限約在 230 個租戶就會 OOM；共用一個 sink 時，2,500 個租戶、每秒 3,000 筆持續送入全數送達，RSS 峰值約 127 MB。量測條件與數據見 [#4489 的設計留言](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489#issuecomment-7438617926)（Vector 0.62.0，sink 照 chart 樣板寫，閒置 RSS 取收斂值）。
  - **為什麼要每租戶限流**：gateway 為每個請求寫一列稽核，被 429 擋下的請求也算，所以單一租戶灌量就能塞滿所有租戶共用的 buffer，讓其他租戶的列被丟。`tenant_fair` 依 `account_id` 與列的類別給額度（`tenantProjectionRatePerTenant`，預設 640）。Vector 的 throttle 是 GCRA 令牌桶：一開始可以突發送出 640 列，之後每 60 秒 ÷ 640（約 93.75 毫秒）補回一列，平均每分鐘 640 列。預設值是**一個** gateway release 每租戶最多放行的量：(突發 20 + 每分鐘補充 60) × 最多 8 個 Envoy 副本。`helm/federation-gateway` 一個 release 只跑一種 `mode`，指標與日誌各裝一個 release、都寫 `federation_audit`，兩個都裝時要乘上 release 數（640 × 2 = 1280）。每個租戶有兩份這樣的額度，一份給 gateway 標記為 `admitted`（通過了每租戶限流）的列，一份給其餘被擋下的列，所以被擋的洪水不會擠掉放行請求的列（限即時流量：額度以 Vector 處理的時間計，停機後從 checkpoint 一次讀回的積壓仍可能超過）；代價是每租戶最壞情況為兩倍。超過的列只從租戶副本丟掉，`0:0` 不受限流。兩個 chart 沒有共用 values，由 `tests/helm/test_vector_tenant_throttle_parity.py` 讀兩邊的預設值比對（以一個 release 計）。

### Token

沿用 ADR-020 的 federation JWT（RS256、預設 4 小時效期、撤銷集、gateway 限流為補償控制），新增數值 claim `account_id`。

| 項目 | 做法 | 理由 |
|---|---|---|
| 簽發 | tenant-api `POST /api/v1/federation/tokens`，帶 `capability=logs` | 不另起服務；未帶 `capability` 時簽的是指標 token，與 ADR-020 相同 |
| `account_id` claim | 配發給該租戶的 uint32 | gateway 的 Lua 讀已驗證的 claim 後用 `replace()` 寫成 header（見「注入前驗證 AccountID」） |
| 能力分離 | 日誌 token 的 `aud` 是 `tenant-federation-logs`，指標 token 維持 `tenant-federation` | 以 audience 區分，由 Envoy `jwt_authn` 原生強制：指標 token 打日誌端點回 401。不採「同一個 token 帶多個 scope claim」：`jwt_authn` 不認得那種 claim，要手寫檢查，防護點更弱 |

### 三層資源防護

沿用 ADR-020 的三層分工，但日誌的資源模型不同於 Prometheus：沒有 sample／series 上限，主要靠**時間範圍上限**，`/select/logsql/query` 另由 gateway 強制**回傳筆數上限**（見「查詢端點白名單」）。

#### 儲存後端的查詢上限

`helm/victorialogs` 的預設值：

| 設定 | 防護對象 | 預設 |
|---|---|---|
| `-search.maxQueryTimeRange` | 沒有時間過濾或範圍過寬的查詢（日誌的主要防護） | `7d` |
| `-search.maxQueryDuration` | 單次查詢執行時間；短於 gateway 的 30 秒，內層先逾時 | `25s` |
| `-search.maxConcurrentRequests` | 同時執行的查詢數（保護記憶體） | `6` |
| `-search.maxQueueDuration` | 並發滿時排隊等待的上限 | `10s` |

#### Gateway 限流

完全沿用 ADR-020 的每 IP、每 token、每租戶限流，以及每個 token 同時進行的查詢數上限（chart 預設每個 gateway 實例 4 個；超過回 429，記成 `rate_limited`）。並發上限在日誌查詢模式特別有用：VictoriaLogs 的查詢邊掃邊回傳結果，名額要到回應傳完才釋放，一個 token 同時掛著的長查詢因此有上限。gateway 的 audit-metrics sidecar 另產生 `tenant_log_query_requests_total{account_id,project_id,status}`，與 ADR-020 的 `tenant_federation_requests_total` 對稱。

限流與並發上限都是每個 Envoy 實例各算各的：gateway 自動擴展到 2–8 個副本時，單一 token 實際放行的量約是設定值乘上副本數（並發上限的細節，包括每個 worker 各自計數，見 ADR-020「Gateway 驗章、撤銷與限流」），惡意租戶平行傾倒歷史日誌時可能放大。叢集層級的後盾是儲存後端的 `-search.maxConcurrentRequests`：不論 gateway 有幾個副本，實際同時執行的查詢數都有上限。這是緩解，不是根治。

#### 查詢端點白名單

VictoriaLogs 的查詢端點逐一列名放行，不用前綴比對。`helm/federation-gateway` 的 `victorialogs.allowedEndpoints` 預設放行 `/select/logsql/` 下的 `query`、`hits`、`facets`、`stats_query`、`stats_query_range`、`streams`、`stream_ids`、`stream_field_names`、`stream_field_values`、`field_names`、`field_values`，其餘（包括 `/select/logsql/tail`、`/insert/*` 與任何新端點）一律 403。比對時只容許結尾多一個斜線，子路徑與相似名稱的兄弟端點都擋。

- 刻意不放行 `/tail`：它是即時的長連線，`-search.maxQueryDuration` 管的是查詢執行、不管串流連線的壽命，它會長期佔住並發名額；查稽核日誌也不需要即時追蹤。
- `/query` 是串流回應：沒帶 `limit` 時，時間範圍內每一筆符合的日誌都會回傳。`field_values` 與 `stream_field_values` 列出一個欄位的所有不同值，`field_values?field=_msg` 列出的就是日誌本文。VictoriaLogs 對這三個端點都把沒帶、空值或 `0` 的 `limit` 當成「不限筆數」。所以 gateway 在 `-search.maxQueryTimeRange` 之外，再限制它們的 `limit`，上限是 chart 值 `victorialogs.maxQueryLimit`（預設 `1000`，三個端點共用），規則如下。

  | 請求 | `/query` | `field_values`、`stream_field_values` |
  |---|---|---|
  | 剛好一個 `limit`，值是 `1` 到上限的十進位整數 | 原樣轉送 | 原樣轉送 |
  | 沒帶 `limit`，或在 URL 帶一個全為 `0` 的 `limit` | `400` | 在 URL 改成 `limit=<上限>` 再轉送 |
  | POST body 裡帶 `limit=0` | `400` | `400` |
  | 空值、負數、帶正負號、非整數、超過上限 | `400`，內文寫明上限 | `400` |
  | `limit` 出現兩次以上（URL 與 POST body 合計；百分比編碼過的參數名稱如 `%6Cimit` 也算） | `400` | `400` |
  | POST 的 body 不是 `application/x-www-form-urlencoded`（例如 multipart），或帶 `Content-Encoding` | `415` | `415` |

  - **為什麼 `/query` 拒絕、不補上預設值或調降**：補值或調降會讓租戶拿到被截斷的結果卻無從得知，容易被當成完整的稽核紀錄；直接拒絕讓請求者自己決定要縮小範圍還是分批查，也與 gateway 其他檢查一致：不確定的請求不轉送。
  - **為什麼另外兩個端點補值**：Grafana 的 VictoriaLogs data source（v0.34.0）只在 `limit` 大於 0 時才帶上它；變數查詢把筆數設成 `0`（介面上寫的是「移除上限」）或舊的變數沒有設定時，就不帶 `limit` 呼叫 `field_values`。拒絕會讓這些變數與下拉選單直接失效；被截斷的候選值清單可以接受，被截斷的稽核紀錄不行。補值寫進 URL：VictoriaLogs 在 body 沒有 `limit` 時讀 URL，所以補完後日誌庫只會看到一個 `limit`。body 裡的 `limit=0` 會壓過 URL 的值，gateway 不改寫 body，所以這種情況拒絕。
  - **為什麼也看 POST body**：VictoriaLogs 用 Go 的 `Request.FormValue` 讀參數，POST 的 form body 優先於 URL，租戶指南的 curl 範例也是以 form body 送出。只看 URL 的話，「URL 帶小 `limit`、body 帶大 `limit`」就能繞過。檢查放在 body 緩衝之後、每 token 並發上限之前的 Lua filter（`files/query_limit.lua`；被它拒絕的請求不佔並發名額），URL 與 body 一起數；gateway 讀不懂的 body（multipart、壓縮過的）直接拒絕，不留 gateway 與日誌庫各讀到不同值的空間。重複的 `limit` 也因此拒絕：Go 取第一個，別的解析器可能取最後一個。
  - **查詢文字裡的 `| limit N` 不必檢查**：VictoriaLogs 把請求的 `limit` 以 `| offset … | limit …` 接在租戶自己所有 pipe 的**最後面**，回傳筆數一定不超過它；租戶的 `| limit` 不論寫在哪裡，都只能讓結果更少。
  - 被拒的請求仍會寫進稽核日誌（檢查排在稽核擷取之後），並計入 `tenant_log_query_requests_total{status="bad_request"}`。
- 路由前先把路徑正規化（包括解碼 `%2F`），`/select/logsql%2Fquery` 這類變形無法繞過白名單。

### 稽核

- **資料面（誰查了哪些日誌）**：gateway 的存取日誌 JSON，與 ADR-020 同一份格式，`account_id` 欄位有值（以及 `token_id`、LogsQL 查詢、狀態碼、耗時）。聚合層是 `tenant_log_query_requests_total`。
- **控制面（誰授權、改了什麼）**：token 的生命週期在 ConfigMap 的 token store；AccountID 配發寫 tenant-api 的 `state_write` 稽核日誌。
- 告警 `TenantLogQueryRejectionRateAnomaly`（`warning`）：某個 AccountID 10 分鐘內被拒的比例超過 50%、且被拒速率超過約每分鐘 1 次，持續 15 分鐘。日誌查詢的稽核列只有數值 `account_id`、沒有租戶名稱，所以不像 ADR-020 的告警那樣以 `tenant_metadata_info` 限縮到仍存在的租戶，改用速率下限避免閒置租戶的單次異常觸發。
- 投影管線的異常另有告警：`TenantProjectionMappingErrors`（淨化時發生執行錯誤而丟列）、`TenantProjectionStampMissing`（帶已驗證 AccountID 的列只落進 `0:0`）等，處置見 [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §8。

## 後果與已知限制

**得到的**

- 沿用既有的資料、Envoy `jwt_authn` 與可切換模式的 gateway，開發量小。
- 隔離靠日誌庫原生的分區加上 gateway 在邊界覆寫 header，不必承擔自寫過濾的單點資安風險。
- 平台營運日誌與將來的應用日誌共用同一個隔離單位（AccountID）與同一套查詢授權；`ProjectID` 在儲存層把兩者分開。

**代價**

- 資源防護要重新校準：LogsQL 沒有 sample 上限，改靠時間範圍。
- 客戶預期管理：目前租戶只能查平台營運日誌，查不到自己的應用日誌，產品面要講清楚。
- AccountID 永不回收是一條要長期守住的紀律，違反就是跨租戶外洩。
- 進入端的契約是硬性外部依賴：本 ADR 的隔離保證以上游蓋章的誠實度為上限。
- 剛上線、還沒有任何稽核紀錄的租戶查到的是空結果，不是錯誤；租戶指南要說明。

**已知限制**

- **蓋章失效的偵測只看得到帶已驗證 AccountID 的列。** `TenantProjectionStampMissing`（見「日誌進入端的契約」）的判準是 logs token 寫進稽核列的 `account_id`，所以：從不查日誌的租戶沒有列可數；同一租戶用指標 token 產生的列不計；列被投影到**錯的**分區（對照表的號碼與 claim 不符時，Vector 照對照表蓋章）不算「落進 `0:0`」；對照表直接取自帳本，產生器也拒收與先前寫過的號碼矛盾的讀取。投影 VRL 執行錯誤、產生器沿用舊設定、租戶 sink 丟棄 batch 也不在它的範圍，各有自己的告警。目前會進租戶分區的只有 `federation_audit`，所以它涵蓋的也只有這個類別；將來開放其他類別時，判準要跟著那個類別的可信身分來源一起設計。`account_id` 本身不影響蓋章（蓋章只看 `tenant_id` 與對照表），所以偽造它最多造成誤報。但能在 gateway 的命名空間起 pod、帶 gateway 標籤的人，能做的不只誤報：pod 的 owner 名稱不符 gateway 的 workload 前綴時，列被改判 `suspicious_audit`，計為 `origin_rejected`；owner 名稱符合（例如一個叫 `federation-gateway-x` 的 Deployment）時，列就是 `federation_audit`，`tenant_id` 對映不到時計為 `not_projected`，對映得到時會照常蓋進那個租戶的分區。最後這種是既有的風險，不是這個偵測造成的，也不是它能擋的（見「日誌進入端的契約」對節點與命名空間隔離的前提）。沒有已驗證身分、卻對映不到 AccountID 的列（指標 token 的流量、偽造或畸形 payload）仍只由 `TenantProjectionFanoutDiscardSpike` 以「高於自己一天平均三倍」偵測，量小或長期存在的落差會被併入基準而不觸發。
- **`limit` 只管 `/query`、`field_values`、`stream_field_values`，其他白名單端點仍能不受上限地回傳以日誌內容為鍵的結果。** 這些端點目前只受時間範圍上限、執行時限與 VictoriaLogs 每個 pipe 的記憶體狀態預算限制：
  - `stats_query`、`stats_query_range`：列數等於 `by (…)` 分組的組數，沒有 `limit` 參數。`by (_msg)` 分組時，每一個不同的日誌本文是一列。
  - `hits`：帶 `field=_msg` 時，每一個不同的日誌本文是一條時間序列；`fields_limit` 選填，不帶或 `0` 就全部回傳。
  - `facets`：預設每個欄位最多回 10 個值，並略過長於 128 位元組的值與不同值超過 1000 個的欄位；這三個預設都能用請求參數（`limit`、`max_value_len`、`max_values_per_field`）調高，gateway 不限制，調高後 `_msg` 這類長欄位也會回傳。
  - `streams`、`stream_ids`：回傳 stream 的標籤組合與 ID，不含 `_msg`；`limit` 選填，不帶就全部回傳，數量隨 stream 數成長。
  - `field_names`、`stream_field_names`：只回欄位名稱，沒有 `limit` 參數。
- **`/query` 的 `offset` 沒有上限。** 回傳筆數仍不超過 `limit`，但 VictoriaLogs 會把 `offset X | limit Y` 改寫成取前 X+Y 筆的排序，排序狀態放在記憶體、受同一個狀態預算限制，所以很大的 `offset` 花的是排序記憶體。
- **查詢文字裡的 `| limit` 抬不高上限，靠的是 VictoriaLogs 的行為。** 「請求的 `limit` 是查詢的最後一個 pipe」是對照 VictoriaLogs v1.53.0（`helm/victorialogs` 目前釘的版本）原始碼確認的；gateway 的 E2E 用模擬日誌庫，驗證的是 gateway 擋下或放行哪些請求，驗不到這一點。升級 VictoriaLogs 時要重新確認。
- **對映與選擇的變更有延遲。** 產生器每隔一段時間（預設 30 秒）才讀一次，寫入之後還要等 kubelet 同步 ConfigMap 與 Vector 的下一次檢查；讀不到輸入時沿用上一份，期間租戶的副本照舊（剛開旗標的租戶沒有副本、剛縮小的選擇還沒套用），仍在平台策展的範圍內。`GET` 回的是租戶的選擇，不是 Vector 此刻實際套用的設定。
- **產生器讀得到兩份輸入 ConfigMap 的全部內容。** Kubernetes 的 Role 只能限到 ConfigMap、限不到 key，所以產生器的 service account 讀得到整份 state ConfigMap 與 exporter 所掛的每一份 conf.d ConfigMap（conf.d 可能含 SMTP 密碼與 webhook URL）。這份權限只在產生器自己的 Pod 上；Vector 的 Pod 不持有它。
- **投影租戶數受 ConfigMap 大小限制，但上限遠高於規劃規模。** 整份 Vector 設定放在一個 ConfigMap 裡，而 ConfigMap 的內容上限是 1 MiB。以 chart 預設的樣板量測，基本約 50 KB；每個投影中的租戶在設定裡只多對照表一項（對照表出現兩次），租戶 ID 8 個字元時約 32 B、63 個字元時約 142 B。同一個 ConfigMap 還放著產生器的 `accounts.json`，記下每個**曾經**投影過的租戶的 AccountID，租戶下架後也不刪（帳本不會挪用或重用 ID，產生器靠這份紀錄擋下 ID 變動），每個再多約 16 B／71 B（四位數的 AccountID）。所以最長的 ID、沒有下架過的租戶時，約 4,600 個租戶就寫不進去；每個已下架的租戶仍佔約 71 B。有可見度選擇的租戶另加所選欄位名稱。產生器在寫入前以 API server 的算法量大小：超過 85% 時發 warning，超過上限時拒收這次結果（不送出），上一份設定照舊生效，新開旗標的租戶得不到副本。
- **租戶隔離依賴 Vector `http` sink 的分批行為。** header 不再是每個 sink 的常數，而是逐筆渲染；「一個請求只含一個租戶」來自 Vector 依（URI, headers）分批。升級 Vector 時，抓包測試（`tests/shared/test_vector_tenant_sink_headers.py`）在 CI 以釘住的版本重跑，它轉紅就不能升。
- **租戶副本是盡力而為。** 共用 sink 的 buffer（`tenantProjectionBufferTotalEvents`，所有租戶合計，預設 10,000 筆）滿了就丟最新的列，不回壓 `0:0`；超過每租戶限流的列也丟。丟掉的只是租戶副本，`0:0` 仍有完整的列。每個租戶分組各自成批，請求數隨同時活躍的租戶數成長。
- **全新安裝時，Vector 要等產生器第一次寫入。** 輸出 ConfigMap 還沒有 `vector.yaml` 時，Vector 找不到設定而退出、重啟，直到產生器寫入、kubelet 同步之後才正常運作；只發生在第一次安裝。之後產生器拉不到映像或起不來，Vector 照舊跑最後一份設定、照常送日誌，只是租戶分區不再跟著帳本與 conf.d 變動（`LogProjectionGeneratorStuck` 告警）。
- **產生器的 tenant-api 版本是另釘的。** 它不必跟著每次 tenant-api 發版，只有產生器或紀錄格式改了才需要升；帳本 schema 比它新、或可見度紀錄有它不認得的鍵時，它拒收並沿用上一份，由告警提醒升版。
- **只能選欄位，不能選日誌類別。** 平台目前只策展 `federation_audit` 一個類別，選類別等於「全部或不投影」。平台策展第二個類別時再擴充成類別加欄位。
- **tenant-api 的可選清單是 chart 預設白名單的鏡像。** 兩者由 `components/tenant-api/internal/federation/logvis/logvis_test.go` 比對 `helm/vector/values.yaml`。部署端若覆寫了 `tenantProjectionKeepFields`：新增的欄位租戶選不到（沒選擇時仍看得到）；被移除的欄位即使出現在某租戶的選擇裡也不會被複製（複製迴圈只走白名單）。
- **租戶目前只能直接呼叫 API 設定。** portal 沒有對應的畫面，與指標子集相同。
- **退回前一版 tenant-api 後，備份還原會拒絕含可見度紀錄的備份。** 前一版的 `state restore` 不認得 `_log_visibility.*` 鍵，會把整份備份判為「不是 tenant-api state 備份」。要退版又要還原，先從備份移除這些鍵。孤兒偵測也不涵蓋這些紀錄，退租時要手動刪（見 offboarding runbook）。
- **VictoriaLogs 本身的分區沒有被平台測試驗證。** 選原生分區的理由之一是它同樣套在 metadata 類端點（`field_values`、`stream_field_values` 等）上，不像 ADR-020 要顯式開 `-enable-label-apis`。但 gateway 的 E2E（`tests/federation-e2e/test_victorialogs_e2e.py`）用的是模擬日誌庫，驗證的是 gateway 送出的 header，不是 VictoriaLogs 對每個端點的隔離。
- **租戶應用日誌延後。** 要先有另一份日誌進入端的設計，依 namespace 蓋章並滿足上面的契約與節點隔離硬化；屆時沿用同一個 gateway 模式與由帳本產生的對映，`ProjectID=1`；應用日誌的量遠大於稽核列，共用 sink 的 buffer 與每租戶限流要一併重估。觸發條件：合約把「應用日誌代管與合規稽核」列為必選；或客戶願意付加值授權費，足以支撐儲存擴容與節點採集架構的常態維運成本。
- **不同日誌類別無法有不同保留期。** 社群版 VictoriaLogs 的 `-retentionPeriod` 是全域單一值（`helm/victorialogs` 預設 30 天）；應用日誌若需要更長的合規保留，要另起一個 VictoriaLogs 實例或用企業版。
- **不能跨 `ProjectID` 一次查詢。** VictoriaLogs 沒有多租戶查詢（[VictoriaLogs#492](https://github.com/VictoriaMetrics/VictoriaLogs/issues/492)），租戶要同時看營運與應用日誌得分兩次查。
- **單 pod 日誌庫。** `helm/victorialogs` 預設單副本加 ReadWriteOnce PVC，容量是按寫入量估的。租戶查詢是疊上去的新讀取負載，單 pod 同時是查詢的單點故障與擴展上限；開放更多租戶前要重估容量與高可用（runbook 的容量公式只算寫入）。
- **升級後第一次啟動以當下的帳本為基準。** 高水位從那時起才存在，而且高水位落後於帳本時只會往上補齊；升級當下帳本若已經倒退，這套檢查救不回來。
- **安全邊際是估計。** 兩份 ConfigMap 一起從同一份備份還原時，只有在備份之後配發的 id 數不超過邊際時才安全。
- **直接編輯 ConfigMap 看不出來。** 能直接改 `tenant-api-state` 或 token store ConfigMap 的人，可以把計數器或高水位改小，上述檢查都察覺不到。chart 的 Role 以 `resourceNames` 只給 tenant-api 的 ServiceAccount 對這兩個物件的 get／update；其他能改 ConfigMap 的人由叢集自己的 RBAC 決定。
- **跳號後的租戶可能換 id。** 帳本剛好倒退一次寫入時，被倒退掉的租戶下次要 token 會拿到新的 id，舊 id 保留不重發。這是身分漂移（同一個租戶前後兩個 AccountID，舊分區的日誌不再查得到），不是外洩。
- **限流與每 token 並發上限在多副本下都會放大**：gateway 的兩者都是每實例計算，叢集層級只有儲存後端的並發上限兜底（見「Gateway 限流」）。持續觸發時再評估以 Redis 為後端的全域計數。
- 每個 AccountID 一組的查詢指標基數會隨租戶數成長；需要時以 recording rule 降維。

## 考慮過的替代方案

### 沿用 prom-label-proxy

prom-label-proxy 解析 **PromQL**、注入指標標籤條件。VictoriaLogs 的查詢 API 是 **LogsQL**（`/select/logsql/query`，語法完全不同），prom-label-proxy 不認得，放在 VictoriaLogs 前面不會運作。這是最容易踩到的直覺錯誤。

### 自寫 LogsQL 過濾注入

「在查詢字串上 AND 一個 `tenant_id:"X"`」：LogsQL 有 pipe 階段與布林邏輯（`OR`、`NOT`），字串拼接很容易被構造的語法逃逸，造成跨租戶外洩。這正是 ADR-020 拒絕自寫端點的同一個地雷。不採用。

### 用 vmauth 做租戶路由

vmauth 能注入 `AccountID` header，但它依靠**靜態** `auth.yml` 路由，消化不了 tenant-api 動態簽發、4 小時到期的 RS256 JWT（每次簽發都重寫 `auth.yml` 不可行），與 ADR-020 不用 vmauth 的理由相同。既有的 Envoy gateway 已經會驗 JWT、改寫 header，不必再引入第三方元件。不採用。

日誌庫前方現在確實有一個 vmauth，但它做的是另一件事：只決定**哪個平台元件**能連、能用哪些路徑（`helm/victorialogs` 的 `auth.consumers` 列的是固定幾個消費端，不隨 token 變動），不做租戶路由。gateway 是其中一個消費端，以自己的帳密連線、只能用 `/select/`；租戶隔離仍完全靠 gateway 注入的 `AccountID`。gateway 轉送一個租戶查詢時送出的是：

```text
GET /select/logsql/query?query=...
Authorization: Basic <federation-gateway 的帳密>   ← vmauth 驗證「是 gateway」
AccountID: 1000                                    ← VictoriaLogs 依此隔離租戶
ProjectID: 0
```

vmauth 只看第一個 header；後兩個原封轉給 VictoriaLogs。設定方式見 [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §1.2。

### 在查詢端套用租戶的可見度選擇

讓 gateway 依租戶的選擇只回某些欄位，選擇改了立刻生效，不必等 Vector 下一次讀取。但 gateway 只會注入 header，要做到得改寫或包裝租戶的 LogsQL，與「自寫 LogsQL 過濾注入」是同一個地雷；而且漏濾時多回的是租戶已選擇不保留的欄位。不採用，選擇在寫入端套用（見「租戶自選的可見度子集」）。

### 手抄對映，加上啟動時比對帳本

運維把帳本的 `tenant_id: AccountID` 抄進 Vector chart 的值，Vector 啟動前由一個 init container 比對抄的值與帳本，不一致就不啟用租戶投影。抄錯號碼（每個號碼都合法、只是對到別人）是唯一會造成跨租戶外洩的人為錯誤，比對只能事後擋下；比對只在 Pod 啟動時跑一次，帳本晚於 Vector 就緒時投影會一直關著直到重啟；它還得與 tenant-api 用同一套讀法判讀帳本，等於 Vector chart 要釘 tenant-api 的版本、每次發版都跟著改。可見度選擇也得再抄一次。改成由帳本產生後，這些步驟與錯誤類別都不存在，不採用。

### tenant-api 寫入帳本時，順便寫出 Vector 的設定

tenant-api 是帳本的擁有者，寫帳本時一併寫一份 Vector 用的 ConfigMap。但那是兩次寫入，兩次之間會不一致；tenant-api 多副本時，較舊的副本可能把衍生的 ConfigMap 寫回舊版本；tenant-api 對 state ConfigMap 以外的物件沒有寫入權限，還得擴權。而帳本有號碼並不代表要投影，conf.d 的旗標也得由 tenant-api 一起判讀。不採用；改由獨立的產生器唯讀讀取帳本後產生。

### tenant-api 以內部端點提供投影結果

由 tenant-api 直接回應「目前的投影設定」，Vector 端去取。但 tenant-api 的 conf.d 只在開機時複製一次，之後的變更讀不到；它以單副本、先停後起的方式部署，更新期間沒有人回應；它的 TCP 監聽埠只提供 health、ready 與 metrics。不採用。

### 產生器作為每個 Vector Pod 的 sidecar

在每個 Vector Pod 裡放一個產生器容器（sidecar，與主容器同 Pod 的輔助容器），把設定寫進 Pod 內的暫存目錄。但一個 Pod 只有一個 service account，而 Vector 的 `kubernetes_logs` source 沒有 in-cluster 憑證就不啟動，所以讀取 state 與 conf.d ConfigMap 的權限 Vector 容器也會擁有，conf.d 裡的密碼因此在每個節點上都讀得到。每個 Pod 也各自持有一份設定與號碼紀錄，Pod 重建後紀錄就不在。不採用；產生器獨立成一個 Deployment，結果放在所有 Pod 共用的 ConfigMap。

### 用 Vector 的 enrichment table 放對映

把租戶 → AccountID 放在 Vector 的 enrichment table（Vector 從外部 CSV 檔載入的查表資料），只換表、不換設定。但新增租戶同時要新增 route 出口與 sink，這兩者在設定裡；在 Vector 0.62.0 實測，表與設定同時改時 Vector 判定「只有 enrichment table 改變」，只重載表、不重建拓撲，新租戶的 sink 不會出現。所以對映與 sink 寫在同一份設定裡，一次取代。不採用。

## 相關

- [ADR-020](./020-tenant-federation.md)：租戶把指標拉回自家系統；本 ADR 沿用它的 gateway、token 與三層防護。
- [ADR-004](./004-federation-central-exporter-first.md)：平台內部的多叢集 federation。
- [ADR-009](./009-tenant-manager-crud-api.md)：tenant-api 的端點慣例，AccountID 配發沿用。
- [ADR-028](028-federation-revocation-tamper-evidence.md)：撤銷紀錄被竄改的偵測，同樣用 Vector 與 VictoriaLogs。
- [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md)：Vector／VictoriaLogs 維運；[`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md)：租戶可見的類別與欄位；[`tenant-log-query.md`](../integration/tenant-log-query.md)：租戶上手指南。
- 實作位置：`helm/federation-gateway/`（`files/revoked_check.lua`、`files/query_limit.lua`、`files/envoy.yaml`）、`helm/vector/`（`templates/configmap.yaml` 的租戶投影樣板、可見度選擇與 `tenant_stamp_check` 計數，`templates/deployment-log-projection.yaml` 的產生器，`templates/configmap-log-projection.yaml` 的輸出 ConfigMap，`templates/rbac-log-projection.yaml`，`tests/projection_tests.yaml` 與 `tests/projection-fixture/`）、`components/tenant-api/internal/federation/logprojection/`（產生器）、`components/tenant-api/cmd/server/logproj_cmd.go`（`log-projection` 子命令）、`rule-packs/rule-pack-platform.yaml`（`TenantProjectionStampMissing`、`LogProjection*`）、`helm/victorialogs/`、`components/tenant-api/internal/federation/account/`、`components/tenant-api/internal/federation/logvis/`（可見度選擇的驗證）、`components/tenant-api/internal/handler/federation/log_visibility.go`、`components/tenant-api/cmd/server/state_cmd.go`。
