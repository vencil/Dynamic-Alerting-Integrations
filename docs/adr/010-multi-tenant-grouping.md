---
title: "ADR-010: Multi-Tenant Grouping Architecture"
tags: [adr, architecture, groups, tenant-management]
audience: [platform-engineers, developers]
version: v2.9.0
lang: zh
id: ADR-010
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-04-06
updated_at: 2026-12-15
---
# ADR-010: Multi-Tenant Grouping Architecture

> **Language / 語言：** **中文 (Current)** | [English](./010-multi-tenant-grouping.en.md)

**決策摘要**：自訂群組定義在 `_groups.yaml`（現存於 tenant-api 的 state store，不在 conf.d/，見下方狀態），成員是一份明列的租戶 ID 清單，透過 tenant-api 的群組 API 管理，群組定義的寫入不走 PR（見 [ADR-011](011-pr-based-write-back.md)）。成員用 `PUT`／`DELETE /api/v1/groups/{id}/members/{tenant}` 逐一增刪；群組本身的 PUT 只用來建立群組或修改 label、description、filters。同時在租戶的 `_metadata` 加上 environment、region、domain 等欄位，供 API 與 UI 篩選；這些欄位不加進 `tenant_metadata_info` 的標籤。租戶跑哪些 exporter 不屬於 metadata，由頂層的 `_expected_exporters` 宣告。

## 狀態

✅ **Accepted**（v2.5.0）— 自訂群組以 `_groups.yaml` 儲存，透過 tenant-api CRUD endpoints 管理

**2026-10-11**：`_groups.yaml` 移出 conf.d/，改存 tenant-api 的 state store（Kubernetes 上是 `tenant-api-state` ConfigMap 的同名 key，單機是一個目錄），寫入改為對 ConfigMap `resourceVersion` 的 compare-and-swap，不再產生 git commit；群組紀錄因此沒有 git 歷史，改以每次寫入的結構化 `state_write` 日誌稽核（[#2856](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2856)）。下文的儲存位置、寫入模式與後果已照此更新。

**2026-11-02**：`tenant_metadata_info` 不再 join 進告警，告警的 annotation 改為查詢它（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)）；「名詞」一節的說明照此更新，本 ADR 的決策不變。

**2026-12-14**：成員改成逐一增刪的子資源，既有群組的 PUT 不再接受 `members`；群組的 PUT 與 DELETE 可帶 `X-DA-Base-Hash` 做樂觀並行控制（[#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)）。第 2 到 4 節與後果照此更新。

**2026-12-15**：讀取群組紀錄時，已存的成員以讀取租戶時的 id 規則檢查，不合法或重複的成員在讀取時丟掉並記日誌；移除單一成員的路由也改用這條規則，id 不合現行格式的既有成員因此可以移除（[#4866](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4866)）。第 3 節、後果與風險表照此更新。

## 名詞

- **conf.d/**：存放租戶設定 YAML 的目錄。檔名以 `_` 開頭的是平台層級的檔案（例如 `_defaults.yaml`、`_rbac.yaml`），不是某個租戶的設定。
- **`_metadata`**：租戶設定裡描述租戶本身的區塊（負責人、runbook 連結等），不是閾值。
- **`tenant_metadata_info`**：threshold-exporter 對每個租戶輸出的資訊指標，值固定為 1，標籤帶 `_metadata` 的部分欄位，供告警的 annotation 查詢（不 join 進告警 label，見 [ADR-024](024-version-aware-threshold-via-dimensional-label.md) §2）。
- **Cardinality（基數）**：一個指標底下不同標籤組合的數量。每多一個標籤、標籤值越多，Prometheus 要存的時間序列就越多。

## 背景

### 問題

tenant-api 已提供單一租戶的 CRUD 與批量操作，但租戶數量增加（50 個以上）後，領域專家遇到以下困難：

1. **沒有分組的視角**：列出租戶的 API 回傳扁平清單，無法依業務維度（region、domain、跑的是哪一種資料庫）快速篩選。
2. **批量操作要手動指定**：每次批量操作都得逐一列出租戶 ID，無法「對某個群組整批操作」。
3. **metadata 不夠用**：當時的 `_metadata` 只有 runbook_url、owner、tier，撐不起多維度篩選。
4. **沒有可保存的群組**：UI 的篩選條件重新整理後就消失，無法建立可命名、可重用的群組定義。

### 決策驅動力

- 群組是 UI 與 API 層的概念，**不影響 Prometheus 指標的產生**。
- 群組定義要受版本控制（Git），並支援多人協作（偵測衝突）。
- 重用 [ADR-009](009-tenant-manager-crud-api.md) 的 Git 寫回模式，不引入新的持久層。

## 決策

### 1. 擴充 `_metadata`

```yaml
_metadata:
  runbook_url: "https://wiki.example.com/db-a"
  owner: "team-dba"
  tier: "tier-1"
  # 以下為新增欄位
  environment: "production"       # production | staging | development
  region: "ap-northeast-1"       # 雲端區域
  domain: "finance"              # 業務領域
  tags: ["critical-path", "pci"] # 自由標籤
  groups: ["production-dba"]     # 所屬群組
```

新欄位的特性：

- **全部選填**：省略等同空值，向下相容。
- **不加進 `tenant_metadata_info`**：不成為這個指標的標籤，避免 cardinality 暴增。
- **租戶跑哪些 exporter 不是 metadata 欄位**：由租戶頂層的 `_expected_exporters` 宣告，值是一個 exporter 種類的列表（例如 `[mariadb, redis, nginx]`；種類就是有存在指標的 Rule Pack）。exporter 對每個宣告的種類輸出一條 `tenant_expected_exporter{tenant, pack}`（值為 1），存活檢查據此逐種類判斷那一種 exporter 是否缺席，所以宣告就等於打開該種類的缺席告警。同一個租戶跑在好幾個叢集時，條目可以寫成 `種類@叢集`（例如 `[mariadb@east, mariadb@west, redis]`）：exporter 對這種條目輸出的序列多一個 `expected_cluster` label，缺席改為逐叢集判斷——任何一個宣告的叢集沒有這一種 exporter 在回報就告警；只寫種類時，任一個叢集有就算存在。同一個種類只能擇一寫法。叢集怎麼辨識、這個判斷在哪裡成立，見 [ADR-004](./004-federation-central-exporter-first.md) 的「多叢集同租戶」。這件事原本由 `_metadata.db_type` 兼任：一個欄位同時是 UI 的分組字串與存活宣告，值沒有人檢查，也宣告不了 nginx、JVM 這類不是資料庫的 exporter。該欄位已移除，還寫著它的設定會被拒收，訊息指出要改寫成哪一行。tenant-api 與 UI 仍可依宣告的種類篩選（`mariadb` 會找到宣告 `mariadb@east` 的租戶），條目則照寫的樣子顯示。
- **environment、domain 也可限定權限範圍**：`_rbac.yaml` 的規則可用 `environments`、`domains` 限定適用範圍。
- **兩端都能解析**：Go 的 `TenantMetadata` struct 與 Python 的 `generate_tenant_metadata.py` 都讀得懂這些欄位。

### 2. `_groups.yaml`：自訂群組定義

```yaml
# state store 的 _groups.yaml 紀錄 — 透過 tenant-api 維護（或直接編輯 tenant-api-state ConfigMap）
groups:
  production-dba:
    label: "Production DBA"
    description: "All production database tenants managed by DBA team"
    filters:                      # 依 metadata 自動匹配的條件；目前只儲存，不做自動匹配
      environment: "production"
      domain: "finance"
    members:                      # 明列的成員清單
      - db-a
      - db-b
```

| 面向 | 決策 | 理由 |
|------|------|------|
| 儲存位置 | tenant-api state store 的 `_groups.yaml` 紀錄 | 群組是 tenant-api 自己的紀錄，不是租戶設定 |
| 成員模式 | 明列的 `members[]` 清單；每個成員須是可寫入的租戶 id、不重複，群組至少有一個成員 | 可預測、可 review、可 diff |
| 成員增刪 | 子資源，一次加入或移除一個成員，不整份取代 | 權限只看那一個成員；同時有人增刪別的成員也不會互相覆蓋 |
| 寫入模式 | state store 的讀改寫：對 ConfigMap `resourceVersion` 做 compare-and-swap，輸掉並行寫入就以最新內容重算；群組的 PUT 與 DELETE 另可帶 `X-DA-Base-Hash`（見第 3 節） | 並行編輯不同群組不會互相覆蓋 |
| ID 格式 | `[a-z0-9\-_]`，最長 128 字元 | 可以直接當 YAML key 與 URL 路徑片段 |

### 3. tenant-api 的群組 API

| Method | Path | 權限 | 說明 |
|--------|------|-----------|------|
| GET | `/api/v1/groups` | 對至少一個成員有 read | 列出看得到的群組，每個群組只列呼叫端讀得到的成員 |
| GET | `/api/v1/groups/{id}` | 同上 | 取得單一群組與它的 `source_hash`；看不到的群組回 404，與不存在的群組相同 |
| PUT | `/api/v1/groups/{id}` | 建立：對每個成員有 write；修改：對至少一個成員有 write | 建立群組（須帶成員），或修改 label、description、filters；既有群組帶 `members` 回 400 |
| DELETE | `/api/v1/groups/{id}` | 對每個成員有 write | 刪除群組 |
| PUT | `/api/v1/groups/{id}/members/{tenant}` | 對該租戶有 write，且看得到群組 | 加入一個成員；已是成員時同樣回 200，不寫入 |
| DELETE | `/api/v1/groups/{id}/members/{tenant}` | 同上 | 移除一個成員；它是唯一成員時回 409 `GROUP_LAST_MEMBER`，呼叫端須改為刪除整個群組。`{tenant}` 照讀取租戶的規則檢查，所以 id 不合現行格式（例如 `Team_A`）或為保留名 `batch` 的既有成員也能移除；加入成員則照寫入規則，這類 id 回 400 |
| POST | `/api/v1/groups/{id}/batch` | read（路由）+ 逐一檢查成員的 write | 對群組成員批量操作 |

**並行控制**：GET 回的 `source_hash` 只涵蓋 label、description、filters。PUT 或 DELETE 把它放在 `X-DA-Base-Hash` 送回時，若這三個欄位在讀取之後被別人改過，就回 409 `CONFLICT` 並附上 `current_source_hash`，什麼都不寫；沒帶就不檢查。成員增刪不帶雜湊：每次只動一個成員，而且重送結果相同（冪等），不會蓋掉別人同時做的變更。

### 4. UI 的群組管理（tenant-manager.jsx）

- 群組側欄與詳情面板：側欄顯示群組清單與成員數，並可建立群組；選定群組後，詳情面板提供改名、加入選取的租戶、移除成員與刪除群組。
- 群組篩選：點選群組就過濾租戶清單。
- 多維度篩選：可依 environment、domain、宣告的 exporter 種類等過濾，其中 domain 與 exporter 種類的下拉選單由租戶的資料動態產生。
- 依權限顯示：呼叫 `/api/v1/me` 取得權限，沒有寫入權限時，群組的建立、刪除等寫入操作直接隱藏（不是灰掉）。
- 成員逐一加入或移除。移除成員與刪除群組在 tenant-api 確認後，提供 10 秒的 Undo，做法是送出反向請求。畫面只看得到呼叫端讀得到的成員，所以「最後一個成員」交給 tenant-api 判定，畫面不自行擋。
- 改名與刪除會帶上 `source_hash`。回 409 時重新讀取群組，在確認對話框列出差異，讓使用者選擇把自己的修改套到目前版本，或保留對方的版本、不送出。

### 範例：群組不影響 `/metrics`，新欄位不進 `tenant_metadata_info`

輸入：conf.d/ 裡有 `_defaults.yaml`（`defaults: {mysql_connection_usage_percent: 80}`）、租戶檔 `db-a.yaml`（`mysql_connection_usage_percent: "70"`、`_expected_exporters: [mariadb]`，`_metadata` 為第 1 節的內容），以及第 2 節的 `_groups.yaml`。

threshold-exporter 的 `/metrics` 中帶 `tenant="db-a"` 的全部輸出（不含註解行）：

```
da_tenant_metrics_over_limit{tenant="db-a"} 0
tenant_expected_exporter{pack="mariadb",tenant="db-a"} 1
tenant_metadata_info{owner="team-dba",runbook_url="https://wiki.example.com/db-a",tenant="db-a",tier="tier-1"} 1
user_severity_dedup{mode="enable",tenant="db-a"} 1
user_threshold{component="container",metric="cpu",severity="warning",tenant="db-a"} 80
user_threshold{component="container",metric="cpu_throttle",severity="warning",tenant="db-a"} 25
user_threshold{component="container",metric="memory",severity="warning",tenant="db-a"} 85
user_threshold{component="db2",metric="log_usage_percent",severity="warning",tenant="db-a"} 75
user_threshold{component="db2",metric="storage_path_used_percent",severity="warning",tenant="db-a"} 80
user_threshold{component="db2",metric="tablespace_used_percent",severity="warning",tenant="db-a"} 80
user_threshold{component="es",metric="disk_usage_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="es",metric="heap_usage_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="db-a"} 70
user_threshold{component="mysql",metric="replication_lag",severity="warning",tenant="db-a"} 30
user_threshold{component="oracle",metric="process_usage_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="oracle",metric="tablespace_used_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="pg",metric="connections",severity="warning",tenant="db-a"} 80
user_threshold{component="pg",metric="replication_lag",severity="warning",tenant="db-a"} 30
user_threshold{component="rabbitmq",metric="node_mem_percent",severity="warning",tenant="db-a"} 90
```

結果：`user_threshold` 裡只有 `connection_usage_percent` 那一條（70）來自租戶檔，其餘是平台內建的預設值。`tenant_metadata_info` 只帶 owner、runbook_url、tier 三個欄位，environment、region、domain、tags、groups 都不出現在任何指標上；宣告的 exporter 種類只出現在 `tenant_expected_exporter` 的 `pack` 標籤。拿掉 `_groups.yaml` 重跑，除了計時與 Go runtime 指標（`go_memstats_*`、`go_threads`），輸出完全相同。

## 理由

### 為何不用標籤自動分組？

明列 `members[]` 的優點：

- **可 review**：PR diff 清楚看出哪些租戶被加入或移出群組。
- **可預測**：群組成員不會因為 metadata 改了而意外變動。
- **簡單**：不必實作篩選條件的運算式解析器。

依 metadata 自動匹配的條件保留在 `filters` 欄位，但目前不啟用自動匹配。

### 為何新增 metadata 欄位，而不是只用 tags？

結構化欄位（environment、domain）比自由標籤更適合 UI 篩選：

- 下拉選單需要有限的選項集合。
- Schema 驗證可以檢查結構化欄位的值域。

`tags[]` 則補足結構化欄位涵蓋不到的情境。

## 後果與已知限制

**得到的**

- 每次群組寫入留一筆結構化 `state_write` 日誌（key、author）。
- 讀取群組紀錄時，每個成員都以讀取租戶時的 id 規則檢查：必須是不含路徑分隔符與 `..`、不指向保留控制檔的單純檔名，且同一群組內不重複。不符的成員（例如 `../x`、`_defaults`、空字串，或第二次出現的同一租戶）在讀取時丟掉，每丟一個記一行警告日誌，寫明群組 id、成員、位置與理由；重複的成員保留第一次出現的那個，其餘成員順序不變。這種成員可能來自加上成員檢查之前的寫入、手改的 `tenant-api-state` ConfigMap，或原樣匯入的 `conf.d/_groups.yaml`。不另做遷移：下一次寫入群組紀錄（任何一個群組的寫入都會重建整份紀錄）存回的就是清理後的版本。

**要承擔的**

- 群組紀錄沒有 git 歷史，也不經 PR review。
- 一次請求只能增刪一個成員；要換掉一整批成員得逐一呼叫。
- 修改群組的 label、description、filters 只要對一個成員有寫入權；刪除群組則要對每個成員都有寫入權，因為它一次拿掉全部成員。
- 群組的雜湊不涵蓋成員：讀取之後有人增刪成員，修改與刪除照樣通過。
- 讀取時丟掉的成員不會出現在 API 回應裡，只留在日誌；要知道紀錄曾帶著哪些成員，得看日誌。
- 丟掉不合法成員之後，刪除群組只需要對剩下的合法成員有寫入權。不合法的 id 不指向任何租戶，對它要求寫入權並沒有保護任何東西。
- 全部成員都不合法的群組會變成空群組：只有不受任何範圍限制的平台管理者看得到，也只有這類管理者能刪除。
- 讀取時不用寫入規則：寫入規則另外拒收 id 不合現行格式（[ADR-035](035-tenant-id-single-source.md)，例如 `Team_A`）與保留名 `batch` 的租戶，而這種租戶可能真的存在、仍讀得到。它們留在群組裡：讀得到它們的人照樣看得到群組，刪除群組照樣要求對它們有寫入權。對該租戶有寫入權的人可以用移除成員的路由把它移除，但移除後無法再加回去。

**風險與緩解**

| 風險 | 緩解 |
|------|------|
| 多人同時編輯 `_groups.yaml` 造成衝突 | 成員逐一增刪、冪等；修改與刪除可帶 `X-DA-Base-Hash`，欄位已被改過時回 409；state store 層 compare-and-swap 重試，重試用盡回 409 要求重試 |
| 群組成員引用了不存在的租戶 ID | 新成員以寫入規則檢查 id 格式，讀取紀錄時以讀取規則檢查（讀到不合法或重複的成員就丟掉並記日誌），但都不檢查租戶是否存在（軟引用） |
| metadata 欄位變多讓 YAML 變冗長 | 新欄位全部選填，沒設 metadata 的租戶不受影響 |

**尚未提供的**

1. **依 metadata 自動匹配成員**：啟用 `filters` 欄位，依 metadata 自動把租戶納入群組，減少手動維護。
2. **寫入時驗證成員**：寫入時確認成員引用的租戶 ID 存在，從軟引用升級為經驗證的引用。
3. **巢狀群組**：群組可以包含子群組，支援階層式的組織結構。

## 實作位置

- `components/tenant-api/internal/groups/groups.go` — 群組的載入與查詢，含讀取時的成員清理
- `components/tenant-api/internal/confd/validate.go` — 租戶 id 的讀取與寫入規則；新增成員用寫入規則，讀取紀錄與移除成員用讀取規則
- `components/tenant-api/internal/handler/group.go` — 群組 CRUD handler
- `components/tenant-api/internal/handler/group_batch.go` — 群組批量操作 handler
- `tools/portal/src/interactive/tools/tenant-manager.jsx` — UI
- `tools/portal/src/interactive/tools/tenant-manager/hooks/useGroupMutations.js` — UI 的群組寫入（建立、改名、增刪成員、刪除、Undo、衝突處理）
- `scripts/tools/dx/generate_tenant_metadata.py` — 產生租戶元資料（含多維度分組）

## 相關

- [ADR-009: Tenant Manager CRUD API 架構](009-tenant-manager-crud-api.md) — 群組 API 的基礎
- [ADR-007: 跨域路由設定檔與域策略](007-cross-domain-routing-profiles.md) — `_routing` 的 schema
- [ADR-011: PR-based Write-back 模式](011-pr-based-write-back.md) — 群組批量操作在 PR 模式下合併成一個 PR
