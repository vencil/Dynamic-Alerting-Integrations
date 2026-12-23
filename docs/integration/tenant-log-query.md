---
title: "Tenant Log Query Integration Guide"
tags: [integration, federation, multi-tenant, logs, tenant-api]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
---

# Tenant Log Query Integration Guide

> 租戶在**平台上就地查詢**屬於**自己**的營運 log（query-in-place，不拉回租戶側）。
>
> 本指南是 [Tenant Federation 整合指南](tenant-federation.md)（metrics 拉回）的**姊妹件**：
> 那篇讓你把 metrics **拉回**自有 infra（pull-back）；這篇讓你在平台上**就地查**自己的
> log（query-in-place）。資料流向與隔離原語不同，但**授權平面複用同一套 federation-gateway**。
>
> **EN mirror**：依平台語言政策（中文為主 SSOT、不執行 ZH→EN 遷移），本指南為 ZH-only
> （同 [ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.md) §狀態、姊妹件 `tenant-federation.md`）。

## 0. 這版你能查什麼（先設定預期）

MVP（Phase 1）只開放 **(b) 平台營運 log**——「平台**關於你這個租戶**」的營運可觀測性：
你的 federation 查詢行為、告警 eval、federation audit 等。**不是**你 workload 的應用 log
（那是 (a)，列 [Phase 2 defer-with-trigger](../adr/405-tenants-query-their-own-logs-on-the-platform.md)）。

- ✅ **可查**：你自己的 `federation_audit` 列（你查了什麼、結果碼、延遲…），且**已淨化**
  （看不到平台基礎設施拓樸、看不到他租戶）。
- ⛔ **查不到**：他租戶的任何 log（硬隔離）、平台基礎設施欄位（拓樸 / 後端 IP）、你 workload
  的應用 log（Phase 2）。
- 詳細策展邊界見 §5（2-tier 可見度）。

## 1. 概覽：隔離怎麼來的

平台**只負責授權平面**——身分解析 + query path 強制隔離 + 可見度策展。跨租戶隔離 **100%**
來自 **VictoriaLogs 原生 `(AccountID, ProjectID)` 租戶模型**：每個租戶有一個穩定的數值
`AccountID`，你的查詢只會回你自己 `AccountID` 分區的資料。

平台**不自寫** log query endpoint、**不自寫** LogsQL filter——gateway 從你**已驗證**的 token
注入 `AccountID` header，VictoriaLogs 原生只回該分區（連 metadata 類 endpoint 如
`field_values` 也受同一 `AccountID` 約束，查不到別人的 field/stream 值）。

```mermaid
flowchart LR
    U["你（帶 federation-logs JWT）"]
    API["tenant-api（簽發 logs token + 配發 AccountID）"]
    GW["federation-gateway · Envoy（驗章 → 蓋已驗證 AccountID header）"]
    VL[("VictoriaLogs<br/>原生 (AccountID, ProjectID) 隔離")]

    API -. "簽發 logs token（aud=tenant-federation-logs + account_id claim）" .-> U
    U -- "LogsQL query + Bearer JWT" --> GW
    GW -- "GET /select/logsql/query<br/>Header: AccountID=你（已驗證覆寫）" --> VL
    VL -- "只回你的 AccountID 分區" --> GW
    GW --> U
```

> **與 metrics federation 的關鍵差異**：metrics 端用 `prom-label-proxy` 注入
> `{tenant="你"}` label；log 端用 VictoriaLogs 原生 `AccountID` **header**。能力以
> **audience** 切（見 §3）——你的 metrics token 打不到 log endpoint，反之亦然。

## 2. 平台側 onboarding 配發紀律（給平台工程師）

> 本節是**平台工程師 onboarding 一個租戶做 log query 時**的紀律，租戶端操作者可略過直接看 §3。

讓一個租戶能查 log，平台側要做兩步配發，且兩步都有 **security-critical** 紀律：

### 2.1 AccountID 配發（tenant-api，單調、永不回收）

租戶的 `account_id`（uint32）由 tenant-api 從 **AccountID registry**（tenant-api state store 的
`_account_registry.yaml` 紀錄；Kubernetes 上是 `tenant-api-state` ConfigMap 的同名 key，[ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.md)）
**單調發號**（`next_account_id` high-water mark，從 1000 起；0 = 平台 default，1–999 系統保留）。

- **冪等**：同租戶必得同號（重跑不洗號）。
- ⛔ **永不回收**：退租**不**釋放 id——退租後把同號配給新租戶、舊 log 還在 retention 窗內
  → 新租戶讀得到前租戶殘留 log = **跨租戶洩漏**。registry 是 monotonic tombstone（發過的
  號永不重發）。registry 從 conf.d 搬進 state store 的那一次，`next_account_id` 取它在 git 歷史中
  的最大值；之後 registry 不在 git 裡，計數器只靠 allocator 單調遞增，以及「帳上任一 id ≥ 計數器
  就拒絕配發」的完整性檢查——直接編輯 ConfigMap、把配發與計數器一起改小，這兩道都擋不住。
- **配發方式**：onboarding 時 tenant-api 自動配（首次簽 logs token 即配）；或對既有租戶批次
  補配 `POST /api/v1/federation/accounts/backfill`（冪等；限平台管理員，即 `tenants: ["*"]`、
  帶 `admin` 且不帶 `org-scope` 的規則，見 [#3160](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3160)）。
  補配的對象是 threshold-exporter 讀到的租戶：任一層的租戶檔宣告了它，一個檔可以宣告好幾個，檔名不算數
  （[#4609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4609)）。讀不出租戶的檔列在回應的
  `unread`，修好後再跑一次；宣告了、但不可能簽發 token 的 id（長度超過 token 請求上限 128、不是單純檔名、`_` 開頭、批次 PR 保留的 id）
  列在 `skipped`，不配號。

### 2.2 開啟投影：conf.d 的 `_log_projection: enable`

租戶能**查**到 log 的前提是 Vector 已把它的 `federation_audit` 列**淨化投影**進它的
`AccountID` 分區。投影對象由 log-projection 產生器（與 Vector 同 namespace 的單副本 Deployment，跑 tenant-api 的
`log-projection run`）從兩處決定：帳本有該租戶的 AccountID（§2.1），**且**該租戶的 conf.d
設定寫了 `_log_projection: enable`。

```yaml
# conf.d/tenant-alpha.yaml（換成你的租戶 id）
tenants:
  tenant-alpha:
    _log_projection: enable
```

- 帳本替每個租戶配號、退租也不收回，所以「有號碼」不等於「要投影」；開不開由這個旗標決定。
  只認 `enable` 與 `disable`，其他寫法（`Enable`、`true`）不投影，並記在產生器的
  `da_log_projection_unprojected_tenants{reason="flag_unread"}`。
- AccountID 不經人手：產生器直接讀帳本，沒有抄寫步驟，也就沒有「抄錯號碼」這類錯誤。
  帳本讀到的號碼若與產生器先前寫過的不同（某租戶換了號，或某號換了租戶），整次結果拒收、
  沿用上一份，並發出 `LogProjectionResultRefused`。
- 旗標開了但帳本還沒有號碼的租戶不投影，記 `reason="no_account"`；簽發第一個 logs token
  或執行 backfill 後，下一次讀取就生效。
- 生效時間：產生器每 `logProjection.generator.interval`（預設 30 秒）讀一次，把新設定寫進
  Vector 掛載的 ConfigMap；kubelet 同步該 ConfigMap（約一分鐘）後，Vector 在下一次檢查
  （`logProjection.watchPollIntervalSeconds`，預設 15 秒）重新載入，不需要升級 chart、也不需要滾動 DaemonSet。只套用到之後寫入的列。

租戶自己的可見度選擇（§5.1）也由產生器從 tenant-api 的 state store 讀進去，不需要平台抄寫；
選擇只能縮小平台策展的欄位，改了之後下一次讀取就套用到新寫入的列。

平台端要在 `helm/vector` 開 `logProjection.enabled`（需要 `metrics.enabled`，chart 預設開），並設 `logProjection.state.namespace`（tenant-api
所在的 namespace）、`logProjection.confd.namespace`（threshold-exporter release 所在的 namespace），以及 `logProjection.generator.image.tag`
（含 `log-projection` 的 tenant-api 版本；chart 在該版發布前不給預設值，沒設時 render 失敗）。
同一次安裝也要在 `helm/threshold-exporter` 開 `logProjectionReader.enabled`、設 `logProjectionReader.namespace`（vector release 所在的 namespace）：
conf.d 由那張 chart 授權讀取——它建一份列出自己所掛 ConfigMap 名字的索引，並只對索引與那些名字授予 `get`。

詳細運作（fan-out 雙寫、淨化、Layer-1 護欄、`vector test` 自證）見
[平台日誌彙整 runbook §8](../internal/platform-log-aggregation-runbook.md)。

## 3. 取得 logs token（租戶端）

federation token 由 **tenant-api** 簽發，對目標租戶具 **admin** 權限者才能簽（資料域外持出，
門檻高於一般 config write）。**查 log 要用 `capability=logs` 的 token**，在 portal 簽發
（[ADR-305 §4](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)；tenant-api 沒有可以直接用 curl 打的入口）：
Tenant Manager 勾選你的租戶 → **Federation tokens** → 類型選 **`logs`** → **簽發**。

畫面顯示簽好的 JWT，**只顯示這一次**，當下複製保存。logs token 與 metrics token 的關鍵差別：

| | metrics token（拉 metrics）| **logs token（查 log，本指南）** |
|---|---|---|
| `capability` | `metrics`（預設，可省略）| **`logs`** |
| `aud`（audience）| `tenant-federation` | **`tenant-federation-logs`** |
| 內嵌 claim | `tenant_id` / `token_id` | `tenant_id` / `token_id` + **`account_id`（數值）** |
| 能打的 endpoint | metrics query API | VictoriaLogs LogsQL query/metadata API |

> ⛔ **能力以 audience 強制隔離**：logs token 的 audience 是 `tenant-federation-logs`，
> gateway 的 `jwt_authn` **原生**強制——拿 **metrics token（`aud=tenant-federation`）打 log
> endpoint 會直接 `403`**（audience 不符，連 Lua 都進不到），反之亦然。這是最小權限：一把 token 不能跨平面重放。

token 的 TTL / 列出 / 撤銷 / 換發（目前只能手動）、每租戶 16 把上限等，與 metrics token **完全相同**——
見 [Tenant Federation 指南 §3](tenant-federation.md)（同一套 token 機制，只是 `capability` 與
`aud` 不同）。

## 4. 怎麼查：gateway endpoint

平台給你一個 **federation gateway URL**（記為 `$FED_GW`，log query 用的 gateway 跑在
`victorialogs` mode）。token 一律放 `Authorization: Bearer <jwt>` header——**不要**放 URL
query string（gateway 只認 header）。

```sh
# 查你自己最近的 federation_audit log（LogsQL）
curl -H "Authorization: Bearer <logs-jwt>" \
  "$FED_GW/select/logsql/query" \
  --data-urlencode 'query=log_type:federation_audit' \
  --data-urlencode 'limit=100'
```

回 `200` + 你自己 `AccountID` 分區裡、已淨化的 `federation_audit` 列 = 成功。**剛 onboard
查到空結果是正常的**——見 §6。

> ⛔ **`/select/logsql/query` 一定要帶 `limit`**，而且不能超過平台設定的上限（預設 `1000`）——
> 規則見 §4.2。上例的 `--data-urlencode` 會讓 curl 改用 POST、把參數放在 form body，這是支援的寫法。

### 4.1 可用的 endpoint（default-deny 白名單）

gateway 採 **default-deny 白名單**——只放行 VictoriaLogs 的 LogsQL **query / metadata** endpoint，
其餘（含寫入面 `/insert/*`、跨租戶列舉、長連線 `/tail`、任何未知/未來 endpoint）一律 `403`：

| 可用（皆在 `/select/logsql/` **前綴下**——勿用相對短形）| `/select/logsql/` 下的 `query`、`hits`、`facets`、`stats_query`、`stats_query_range`、`streams`、`stream_ids`、`stream_field_names`、`stream_field_values`、`field_names`、`field_values` |
|---|---|
| **不支援** | `/select/logsql/tail`（live 長連線——繞過查詢時限、佔並發槽；audit 查詢不需即時 tail）、任何 `/insert/*` 寫入、任何未列出的 endpoint → `403` |

> metadata endpoint（`field_values` / `stream_field_values` 等）**同樣只回你自己 AccountID**
> 的值——查不到別人的 field/stream，metadata leak 由原生租戶模型自動擋掉。

### 4.2 `limit` 規則：`/select/logsql/query` 必須帶，`field_values` 會補上

`/select/logsql/query` 是串流回應：不帶 `limit` 時，時間範圍內每一筆符合的 log 都會回傳
（VictoriaLogs 把沒帶、空值或 `0` 都當成「不限筆數」）。gateway 因此要求：

- **剛好一個** `limit` 參數，值是 `1` 到上限之間的整數。上限由平台設定（chart 值
  `victorialogs.maxQueryLimit`，預設 `1000`），實際值請問平台團隊。
- `limit` 可以放在 URL query string，也可以放在 `application/x-www-form-urlencoded` 的 POST
  body；兩處合計只能出現一次。
- 違反時 gateway 直接回 `400`（內文以 `federation gateway: /select/logsql/query` 開頭、寫明上限），
  **不會**替你補上或改小 `limit`——你不會拿到一份被默默截斷、看起來卻像完整的結果。
- POST 的 body 只接受 form-urlencoded（或不帶 body、參數全放 URL）；multipart、壓縮過
  （帶 `Content-Encoding`）或其他格式的 body 回 `415`。
- LogsQL 裡的 `| limit N` pipe 可以照用，但只能讓結果更少：VictoriaLogs 會把請求的 `limit`
  接在你所有 pipe 的最後面，回傳筆數不會超過它。

| 請求 | 結果 |
|---|---|
| `?query=...&limit=100` | `200` |
| `?query=...`（沒帶）、`limit=`、`limit=0`、`limit=-5`、`limit=abc`、`limit=1.5` | `400` |
| `limit` 超過上限（預設上限下的 `limit=5000`） | `400` |
| `limit=10&limit=20`，或 URL 帶一個、body 再帶一個 | `400` |
| POST，`Content-Type: multipart/form-data` | `415` |

要的筆數超過上限時，縮小時間範圍或加過濾條件分批查。

`/select/logsql/field_values` 與 `/select/logsql/stream_field_values` 用**同一個上限**，計數、
重複、非整數、超過上限、`415` 的規則都與上面相同，差別只有沒帶 `limit` 時：

- 沒帶 `limit`，或在 URL 帶 `limit=0`：gateway 改成 `limit=<上限>` 再轉送，回 `200`，但最多只有
  上限筆不同值（Grafana 變數把筆數設成 `0` 時就是這種情況）。
- POST body 裡帶 `limit=0`：`400`（body 的值會壓過 gateway 補在 URL 的值）。不想自己指定就不要帶。

用 Grafana 的 VictoriaLogs data source 時，下面兩個設定若大於上限，對應的請求會收到 `400`：

- 範本變數（template variable）設定的筆數上限（limit）。設成 `0` 則不帶 `limit`，由 gateway 補上上限值。
- data source 設定裡 Query Builder 的 field values 筆數上限（`queryBuilderLimits.fieldValue`）。沒設定時
  plugin 用 `1000`，有設定就以它為準。

其他白名單 endpoint（`hits`、`facets`、`stats_query` 等）沒有這條規定。

## 5. 你能看到什麼：2-tier 可見度

可見範圍先由平台的兩層策展決定（Tier-1 類別、Tier-2 欄位，**治理機制，不是查詢期安全邊界**——硬隔離已由 AccountID 分區 +
ingest-time 淨化擔保），你再從 Tier-2 欄位中選自己要保留的子集（§5.1）：

```
Tier-1 platform whitelist（平台 maintainer 策展）：哪些 stream class 可投影給租戶
            ↓ 只有 federation_audit 且帶有效 tenant_id 的列
Tier-2 tenant-visible field subset：該列被淨化後只保留的安全欄位
            ↓ 寫進你的 AccountID 分區
VictoriaLogs (AccountID, ProjectID)：強制隔離
```

- **你看得到**：`log_type=federation_audit` 的列，且只含淨化後的**自己**請求欄位——
  `tenant_id` / `status` / `method` / `path` / `query`（你的 LogsQL）/ `token_id` /
  `duration_ms` / `response_flags` / `timestamp`，外加跨分區 join 用的 `log_event_id`。
- **你看不到**（即使在自己分區）：平台基礎設施拓樸（後端 IP `upstream`、`pod_name` /
  `pod_node` / `node_name`、`k8s_namespace` 命名）——這些在寫進你的分區**前**就被結構性
  移除（fail-closed allowlist，不是事後過濾）；以及平台 ops-only stream（`gateway_operational`
  / `suspicious_audit` / 平台查詢成本 log / JWT-fail 列）——永遠 platform-only，不投影。

完整 tier-1 / tier-2 策展對照（含 enforced SSOT）見
[2-Tier 日誌可見度 Catalogue](../internal/log-visibility-2tier-catalogue.md)。

### 5.1 選擇你的副本要保留哪些欄位

上面列的欄位是平台策展的上限。你可以從中挑自己要保留的子集，例如不想讓自己的查詢文字（`query`）
或 token id 留在分區裡、被你所有的 logs token 持有者讀到。選擇經 tenant-api 自助管理，需該租戶的
**admin**（與簽發 token 同一個門檻）：

```text
GET /api/v1/tenants/<你的租戶>/federation/log-visibility
→ {"tenant_id":"<你的租戶>","fields":null,
   "selected_visible_fields":["tenant_id","log_type","log_event_id","timestamp","status","method","path","query","token_id","duration_ms","response_flags"],
   "always_visible_fields":["tenant_id","log_type","log_event_id","timestamp"],
   "selectable_fields":["status","method","path","query","token_id","duration_ms","response_flags"]}

PUT /api/v1/tenants/<你的租戶>/federation/log-visibility
{"fields": ["status", "path"]}
```

- **`fields: null`**（從沒設定過也是）＝平台預設：保留全部策展欄位，包括平台日後新增的。要回到預設就
  `PUT {"fields": null}`。
- **`fields: []`** 只留四個永遠保留的欄位：`tenant_id`、`log_type`、`timestamp`，以及報修時給值班用的
  `log_event_id`。這四個不能被選掉，也不必列。
- 只能從 `selectable_fields` 挑：列了清單外的欄位（例如 `upstream`）、重複的欄位、永遠保留的欄位，或
  body 帶了 `fields` 以外的鍵，都回 `400`、不寫入。**選擇只會縮小你看到的欄位，不會擴大。**
- ⚠️ **生效時機**：選擇存在 tenant-api，由 Vector 在**寫入**你的分區時套用——log-projection
  產生器下一次讀取（預設每 30 秒，§2.2）把它填進 Vector 設定、Vector 隨後重新載入，之後新寫入的列才照新選擇；
  **已經寫進分區的列不會改變**。`GET` 回的是你的選擇，`selected_visible_fields` 是套用後每列會保留的
  欄位，不是 Vector 此刻實際套用的設定（tenant-api 不知道產生器是否已讀到）；不確定時查一筆最新的列
  看欄位即可。
- body 必須是只有 `fields` 一個鍵的 JSON 物件，鍵名大小寫要完全相同，回到預設也要明寫
  `{"fields": null}`；`{}`、多出的鍵、物件後面還有資料都回 `400`，不會被當成「回到預設」。
- 拿掉 `status` 時，新寫入的列不帶這個欄位，也就不帶這個 stream 標籤：這些列併成一條 stream，
  以 `status` 過濾查不到它們。
- portal 目前沒有這個設定的畫面，與指標子集相同。

> **值班報修 tip**：你的淨化截圖裡有個 `log_event_id`（time-sortable UUIDv7）。報修時附上它，平台
> 值班可用它跨分區 join 回平台完整副本拿到 node / 後端等你看不到的資訊——淨化不會拖長排查。

## 6. Day-2 行為（務必理解）

### 6.1 剛 onboard、查到空結果是正常的（empty 非 error）

剛配發完、你還沒有任何 federation 查詢活動時，查 log 會回 **`200` + 空結果**——這是**預期行為，
不是錯誤**。租戶分區**只有 Day 0（投影上線）起的歷史**——這是新功能，**沒有歷史 backfill**。
產生一兩筆活動（例如跑一次你自己的 metrics federation 查詢、或等告警 eval）後再查就有資料了。

> 同 metrics federation 的 cold-start 精神（[Tenant Federation 指南 §8](tenant-federation.md)
> 「查詢回 200 但 result 為空」）。空結果**不要**無腦重試或當故障報修。

> ⚠️ **「查無資料」≠「查詢寫錯」**（慣用 PromQL 的人最容易搞混）：若回 **`400`** 且內文含
> `parse error` / `cannot parse`，代表你的 **LogsQL 語法結構錯了**（LogsQL 不是 PromQL，過濾器
> 寫法不同）——檢查 query 格式、別當沒資料。**唯有 `200` + 空 result** 才是「該時間範圍內無日誌
> 活動」（cold-start 或真的沒資料）。先看回應碼再判斷（§7 速查）。

### 6.2 撤銷是最終一致的；查詢資源有上限

- **撤銷延遲**：`DELETE` 一個 token 後不是即時生效（最終一致，~1–2 分鐘窗）——同 metrics
  token（[§7.1](tenant-federation.md)）。
- **查詢資源上限**：log 查詢受 VictoriaLogs Layer-1 護欄保護——主要是**時間範圍上限**
  （`-search.maxQueryTimeRange`，例如 7d）+ 單查詢執行時限。⚠️ **log 沒有 metrics 的
  sample cap**，請務必**帶時間過濾**；無時間過濾 / 過寬範圍的查詢會被擋。`/select/logsql/query`
  沒帶 `limit` 或超過上限會被 gateway 以 `400` 擋下；`field_values` / `stream_field_values`
  沒帶時會被補上上限（§4.2）。並發查詢也有上限（RAM 保護）。

## 7. 回應碼速查

| 碼 | 意義 | 怎麼辦 |
|---|---|---|
| `401` | 簽章 / `iss` 驗證失敗、token 缺失或壞了/不是本平台簽的（**注意：audience 不符不是 401，見下 403**）| 確認 token 完整且為本平台簽發；重新簽（§3）|
| `403` | **最常見：拿 metrics token（`aud=tenant-federation`）打 log endpoint**——audience 不符，Envoy `jwt_authn` 原生回 `403 "Audiences in Jwt are not allowed"`；或 token 已撤銷/過期；或缺/壞 `account_id` claim（Lua fail-closed）；或打到**非白名單** endpoint（`/tail`、`/insert/*`、未知 path）| 用 `capability=logs`（`aud=tenant-federation-logs`）重新簽（§3）；改用白名單內的 query/metadata endpoint（§4.1）|
| `200` + 空 result | 你還沒有 log 活動（cold-start）、或時間範圍內無資料 | 正常——產生活動後再查（§6.1），勿無腦重試 |
| `400`（內文以 `federation gateway: /select/logsql/` 開頭）| `/select/logsql/query` 沒帶 `limit`；或 `query`、`field_values`、`stream_field_values` 的 `limit` 不是 `1` 到上限的整數、出現不只一次，或在 POST body 帶 `limit=0` | 帶剛好一個合法的 `limit`（§4.2）|
| `400`（內文含 `parse error` / `cannot parse`）| LogsQL 語法錯誤（§6.1）| 修正 query |
| `415` | 對 `/select/logsql/query`、`field_values`、`stream_field_values` 的 POST body 不是 form-urlencoded，或帶了 `Content-Encoding` | 改用 form-urlencoded，或把參數放 URL（§4.2）|
| `429` | 撞 per-token / per-tenant 速率上限 | 退避重試；可多簽 token 分流（同 metrics）|
| `413` | 請求 body 超過 1 MiB | LogsQL query 太長，拆小 |

## 8. Troubleshooting

| 症狀 | 可能原因 |
|---|---|
| 全部請求 `403`（body 含 `Audiences in Jwt are not allowed`）| 多半是**用錯 token**——log query 要 `capability=logs`（`aud=tenant-federation-logs`）的 token，不是 metrics token；重新簽（§3）|
| 查詢回 `200` 但 result 一直空 | cold-start（你還沒 federation 活動，§6.1）；或時間範圍內無資料；或你的 conf.d 設定還沒有 `_log_projection: enable`（§2.2）——聯絡平台團隊確認你的投影已上線 |
| `/select/logsql/query`、`field_values` 一律 `400`，內文提到 `limit` | `/query` 沒帶 `limit`，或筆數超過上限；透過 Grafana 查詢時，檢查範本變數的筆數上限與 data source 的 Query Builder field values 上限（`queryBuilderLimits.fieldValue`）是否大於平台上限（§4.2）|
| 打某 endpoint 一律 `403` | 該 endpoint 不在白名單（`/tail`、`/insert/*`、未知 path）——改用 §4.1 列出的 query/metadata endpoint |
| 看不到某些欄位（node / 後端 IP）| **設計如此**——tier-2 淨化把基礎設施拓樸結構性移除（§5）；報修請附 `log_event_id` 讓平台值班 join 回完整副本 |

## 相關資源

| 資源 | 相關性 |
|------|--------|
| [ADR-405 — Tenant Log Query Federation](../adr/405-tenants-query-their-own-logs-on-the-platform.md) | ⭐⭐⭐ 架構決策與取捨 |
| [Tenant Federation 整合指南](tenant-federation.md) | ⭐⭐⭐ 姊妹件（metrics 拉回；token 機制同源）|
| [2-Tier 日誌可見度 Catalogue](../internal/log-visibility-2tier-catalogue.md) | ⭐⭐ 你看得到哪些 stream / field 的完整策展對照 |
| [平台日誌彙整 runbook §8](../internal/platform-log-aggregation-runbook.md) | ⭐⭐ 平台端 (b) 投影運作（給平台工程師）|
| `helm/federation-gateway` chart README | ⭐ 平台端 gateway `victorialogs` mode 部署 |
