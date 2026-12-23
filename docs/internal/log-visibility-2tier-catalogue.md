---
title: "2-Tier 日誌可見度 Catalogue（ADR-405 / #609）"
tags: [internal, governance, federation, logs, multi-tenant, visibility]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
---

# 2-Tier 日誌可見度 Catalogue（ADR-405 / #609）

> 本文件是 ADR-405 [§寫入時只留白名單欄位](../adr/405-tenants-query-their-own-logs-on-the-platform.md)
> 「2-tier log visibility policy schema + 可見度 catalogue」的落地，與
> [平台日誌彙整 runbook §8](platform-log-aggregation-runbook.md) 互為一體（runbook
> 講 (b) 投影**怎麼運作**；本文件講「**哪些 stream / field 對租戶可見**」的策展邊界）。
>
> **受眾**：平台 maintainer / SRE。租戶端操作者請改看
> [租戶日誌查詢 onboarding 指南](../integration/tenant-log-query.md)。

## ⛔ 先讀：這是「控制平面策展」、不是「查詢期硬阻擋」

ADR-405 [§寫入時只留白名單欄位](../adr/405-tenants-query-their-own-logs-on-the-platform.md) 把**安全邊界**與**治理邊界**刻意分開，本 catalogue 屬於後者：

| | 機制 | 在哪強制 |
|---|---|---|
| **安全邊界（資料平面）** | 跨租戶隔離 100% 來自 **VictoriaLogs 原生 `(AccountID, ProjectID)`** + Vector ingest-time **allowlist 淨化**（寫進租戶分區前從零重建 event）| `helm/vector`（淨化）+ `helm/federation-gateway` victorialogs mode（gateway 注入已驗證 `AccountID` header）|
| **治理邊界（控制平面）= 本 catalogue** | 「哪些平台 log stream / field **策展為**對租戶可見」的**人類可讀目錄**——**不在 query path 硬擋** | 文件 + 對 enforced 設定的 **drift-guard 測試** |

> ⛔ **本 catalogue 不是 runtime filter，也不要被實作成 runtime filter。** 租戶
> 在平台上**結構性**只看得到自己 `AccountID` 分區裡、且已被 Vector 淨化過的列——
> 這層硬隔離由資料平面擔保（見上表左欄），catalogue **不重複**做一次過濾。catalogue
> 的角色是：把「資料平面**事實上**讓租戶看到什麼」寫成 maintainer 看得懂、可審查、可
> 隨 onboarding 對照的策展目錄，並用測試釘住它**不漂離** enforced 設定。

## SSOT：catalogue 引用 enforced 設定，不雙寫欄位清單

「租戶可見的欄位子集」這份清單**只有一份權威來源**——`helm/vector/values.yaml` 的
**`tenantProjectionKeepFields`**（fail-closed allowlist：租戶分區的 event 從零重建、**只**
含這些欄位 + 結構性注入的 `account_id`/`log_event_id`/`timestamp`）。

> ⛔ **本 catalogue 不另列一份平行的 field allowlist YAML。** 若再寫一份，兩份會
> drift（改了 `values.yaml` 忘了改 catalogue → 文件騙人；改了 catalogue 以為改了
> enforcement → 其實沒有）。catalogue **引用** `tenantProjectionKeepFields` 為 SSOT，
> 並由 `tests/dx/test_log_visibility_catalogue.py` 斷言「本文件 §Tier-2 表列出的欄位集
> == `values.yaml` enforced 的 `tenantProjectionKeepFields`」——任一邊改了沒同步另一邊，
> 測試紅燈。新增/移除租戶可見欄位＝改 `values.yaml`（security-reviewed 動作），**再**同步
> 本表（測試逼你同步）。

### 結構性注入欄位（template 注入、非 `tenantProjectionKeepFields` 列舉）

`tenant_project` 從零重建租戶 event 時，除了 copy `tenantProjectionKeepFields` 的欄位，
template 還**結構性注入**下列欄位（故它們出現在 §Tier-2 表、但 `values.yaml` 不列舉它們為 keep-field）。
⛔ drift-guard 測試從**本小節**讀這份注入清單（**非測試碼硬編碼常數**）——故未來新增注入欄位
（如 Phase 2 (a) 的 `project_id`，或任何平台級欄位）**必須在此登記**，測試才會把它從 §Tier-2 ↔ keepFields
的 set-equality 排除；忘了登記就紅燈，杜絕「偷偷加進測試白名單卻沒進目錄」的防線漏洞。

| 注入欄位 | 來源 / 為何不在 keepFields |
|---|---|
| `account_id` | `tenant_project` 從 Git registry map 注入的**可信分區 key**（`kept.account_id = aid`，**永不**取自 payload）；values 不列舉、由 template 注入 |
| `log_event_id` | `demux` 階段注入的跨分區 join key（UUIDv7）；同時亦是 keepField（loop 會 copy），列此處標明其 template-注入本質 |
| `timestamp` | Vector event time（sink `_time_field`）；同時亦是 keepField，列此處標明 template-注入本質 |

## Tier-1 — Platform-exposable streams（maintainer 策展：哪些 stream 可策展給租戶）

平台完整 log 落 `0:0`（跨租戶 audit view，平台 ops 自用）。其中**只有**下列 stream class
**有資格**被投影成租戶可見副本——其餘 stream class **永遠 platform-only**（連淨化副本都不產）。
此 tier-1 由 Vector `tenant_eligible`／`tenant_project` 的「帶有效 `tenant_id` 的 `federation_audit` 列才投影」邏輯
enforced（runbook §8.1 / §8.3）。

| `log_type`（stream class） | 對租戶可見？ | 理由 |
|---|---|---|
| `federation_audit` | ✅ **可策展**（tier-1）| 「平台關於該租戶」的營運事件（它的查詢／告警 eval／federation 行為），且帶可信 `tenant_id` 可歸屬 |
| `gateway_operational` | ⛔ platform-only | Envoy 操作層錯誤，非租戶可歸屬；落 `0:0` |
| `suspicious_audit` | ⛔ platform-only | demux 的 origin spoof guard 判定 `pod_owner` 不符 gateway workload 名前綴時的落點（#566 T2-1），平台資安自用。⚠️ **只有一部分會被通知**：帶合法 `account_id`（logs token 已驗章的 claim）、且被 gateway 轉給日誌庫的列由 `TenantProjectionStampMissing`（`reason="origin_rejected"`）告警，見 runbook §8.7；沒有 `account_id` 的列（指標 token、JWT 驗證失敗、偽造者沒填）**沒有任何告警或 dashboard panel**，只是留在 `0:0` 可查詢，不要據此以為那種偽造會被通知。（`TenantProjectionFanoutDiscardSpike` 看不到它：自 [#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595) 起，非 `federation_audit` 的列——本 class 在內——在 `tenant_eligible` filter 就被丟掉，根本不進 `tenant_project`，所以不計入那條告警讀的 discard counter；filter 自己的丟棄數只反映流量，沒有任何告警。）⛔ 另見 [#1293](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1293)：guard 曾因比對錯 `pod_owner` 形狀而把**全部**合法 audit 列丟進這裡，因為本 class 無人消費而完全靜默 |
| `prometheus_query_log` | ⛔ platform-only | 平台查詢成本資料（#552 chargeback），非租戶可見 |
| `federation_evidence` | ⛔ platform-only | 聯邦 token 撤銷的 tamper-evidence audit trail（ADR-406 §證據通道 / #1234）。⛔ 它**不經過 `demux`**——`origin_split` 在 demux **之前**就把它分出去，所以它連 `tenant_project` 的入口都到不了，是**結構性**不可投影（非靠 runtime 判斷）。**實際欄位集＝keep-list 重建的結果**（`evidenceChannel.keepFields` 預設 `event` / `token_id` / `expires_at`，加上平台注入的 `timestamp` / `log_type` / `app` / `k8s_namespace` / `pod_name` / `pod_node` / `log_event_id` 與由這些欄位 re-serialize 的 `message`）——注意它**帶平台拓樸欄位**（`app` / `k8s_namespace` / `pod_name` / `pod_node`，stream field 與值班定位需要），這正是它 platform-only 的理由之一。⚠️ **「不帶租戶識別碼」不是 channel 本身的性質**，而是 producer（tenant-api 在這兩個事件裡只寫 token 層欄位）＋ keep-list 未列任何租戶 id 兩者合成的結果：keep-list 是 operator 可調的 SSOT，`evidenceChannel.keepFields` 加一個 `tenant_id`（或 producer 把租戶 id 塞進 `token_id` 語意）就會帶進來，而 `token_id` 本身即可經 token registry 回推到單一租戶（**間接**可歸屬）。ADR-406 §事件不帶租戶識別碼 是對 producer 與 keep-list 的**要求**，改動任一側都要重新檢視 |
| JWT-fail / 未帶有效 `tenant_id` 的列 | ⛔ platform-only | 無法歸屬到租戶 → fail-closed 落 `0:0`（runbook §8.3）|

> tier-1 的「只投影 `federation_audit` 且帶有效 `tenant_id`」由 Vector `tenant_eligible`
> 的 filter 與 `tenant_project` 的 `abort` fail-closed 邏輯 enforced，`tenant_valid` 再擋下
> 非帳本形狀的 `account_id`（runbook §8.3、`vector test` 的 negative assertion）。本表是該行為的
> **可讀策展視圖**；要改 tier-1（讓另一個 `log_type` 對租戶可見）＝改 Vector
> `tenant_eligible`／`tenant_project` 邏輯 + ADR review，**非**改本文件。

## Tier-2 — Tenant-visible field subset（租戶在自己分區裡看得到的欄位）

`federation_audit` 列被投影進租戶分區前，Vector **從零重建** event，只保留下列欄位
（fail-closed allowlist）。**SSOT = `helm/vector/values.yaml` `tenantProjectionKeepFields`**；
本表為其可讀對照，由 drift-guard 測試釘住一致。

| 欄位 | 內容 | 為何對租戶安全 |
|---|---|---|
| `tenant_id` | 租戶自己的 id | 分區本就是租戶自己的 |
| `log_type` | `federation_audit`（stream field）| 非基礎設施資訊 |
| `log_event_id` | ⛔ 跨分區 join key（回 `0:0` 完整副本）| 無語意的 UUIDv7；**永不移除**（移除＝斷值班 MTTR join 鏈，runbook §8.4）|
| `timestamp` | 事件時間（sink `_time_field`）| 非基礎設施資訊 |
| `status` | 租戶自己這次請求的結果碼 | 租戶自己的請求 |
| `method` | 租戶自己這次請求的 HTTP method | 租戶自己的請求 |
| `path` | 租戶自己這次請求的 path | 租戶自己的請求 |
| `query` | 租戶自己的 LogsQL query | 租戶自己的請求；長度由 `tenantProjectionMaxQueryBytes` cap（runbook §8.7）|
| `token_id` | 租戶自己的 federation token id | 租戶自己的 token |
| `duration_ms` | 租戶自己這次請求的延遲 | 租戶自己的請求 |
| `response_flags` | Envoy response flags | 非基礎設施識別資訊 |

**結構性排除（不在 allowlist ⇒ 租戶副本中不存在）**：`upstream`（後端 IP:port，原藏在 raw
`.message` 內）、`app` / `k8s_namespace`（基礎設施命名）、`pod_name` / `pod_ip` / `pod_node` /
`node_name`（拓樸）、payload 注入的偽造 `account_id`、以及任何**未來** gateway / producer
新增的欄位。這是 denylist→allowlist 反轉（對抗式 review）：allowlist **fail-closed**——
未明確 opt-in 的欄位一律不進租戶分區（runbook §8.3）。

### Stream fields（VictoriaLogs 索引維度）

租戶分區 sink 的 stream fields 是 tier-2 的**低基數**子集——SSOT =
`tenantProjectionStreamFields`（`tenant_id` / `log_type` / `status`）。⛔ **絕不**把
`query` / `token_id` / `path` / `log_event_id` 等高基數欄位設為 stream field（每個 distinct
值建一條 stream → RAM 爆，Gemini #894；runbook §8.7）；它們是 queryable data field，非 stream field。

## 租戶自選子集（在 Tier-2 之內再縮小）

> 用詞：本文件的 **Tier-1 / Tier-2** 指平台策展的兩個維度（類別、欄位），兩者都歸平台。ADR-405 說的「可見度分兩層」是另一個切法：**平台策展**（本文件 Tier-1 + Tier-2）與**租戶自選**（本節）。

ADR-405 [§租戶自選的可見度子集](../adr/405-tenants-query-their-own-logs-on-the-platform.md)：租戶可以從上面的 Tier-2 欄位中選自己的副本保留哪些。它**只會縮小、不會擴大** Tier-2：

| | 在哪 | 誰改 |
|---|---|---|
| 租戶的選擇 | tenant-api state store 的 `_log_visibility.<tenant>.yaml`（`GET`／`PUT /api/v1/tenants/{id}/federation/log-visibility`）| 該租戶的 admin |
| Vector 套用的副本 | Vector 設定裡的 `visible_map`，由 log-projection 產生器（獨立的 Deployment，跑 `tenant-api log-projection run`）從 state store 讀進去、以 `logvis.Parse`／`logvis.Validate` 判讀 | 無人工步驟（產生器每 `logProjection.generator.interval` 讀一次）|
| 永遠保留、不能被選掉的欄位 | `tenantProjectionAlwaysVisibleFields`（`tenant_id` / `log_type` / `log_event_id` / `timestamp`）| 平台 |

- 沒有選擇（無紀錄或 `fields: null`）＝ Tier-2 全部欄位。
- `tenant_project` 的迴圈仍只走 `tenantProjectionKeepFields`，選擇只能讓某個可選欄位**不被複製**；紀錄裡出現可選清單以外的欄位時，產生器整次拒收、沿用上一份設定（`da_log_projection_read_failures_total{source="state"}`）。
- tenant-api 的可選清單（`components/tenant-api/internal/federation/logvis`）＝ keepFields − always-visible，由 `logvis_test.go` 的 `TestVocabularyMatchesVectorChart` 比對本 chart 的 `values.yaml`。
- ⚠️ 套用有延遲：產生器讀到之後還要等 kubelet 同步 ConfigMap 與 Vector 的下一次檢查；產生器讀不到 state store 時沿用上一份設定，租戶副本保留舊選擇（仍在 Tier-2 之內），`LogProjectionInputUnreadable` 會告警。

## 租戶看不到（即使在自己分區）的東西 — 明確邊界

- **他租戶的任何列**：VictoriaLogs `AccountID` 分區硬隔離（gateway 注入已驗證 `AccountID`、
  client 自帶一律被 `replace()` 覆寫）。
- **平台拓樸欄位**：tier-2 allowlist 結構性排除（見上）。
- **平台 ops-only stream**（`gateway_operational` / `suspicious_audit` / `prometheus_query_log`
  / `federation_evidence` / JWT-fail）：tier-1 不投影，永遠 `0:0`。`federation_evidence`
  更強一級——它走 `origin_split` 的獨立分支、**根本不進 `demux`**，因此連進入
  `tenant_project` 的物理路徑都沒有（`vector test` 的 `no_outputs_from: [demux, ...]` 釘住）。
- **`(a)` 應用 log（`ProjectID=1`）**：延後（ADR-405 §後果與已知限制）；
  Phase 1 只有 `(b)` 平台營運 log（`ProjectID=0`）。

## 變更 SOP（誰改、改哪、怎麼驗）

| 要改什麼 | 改哪（enforced） | 同步 | 驗證 |
|---|---|---|---|
| 讓某欄位對租戶可見 / 不可見 | `helm/vector/values.yaml` `tenantProjectionKeepFields`（security-reviewed）| 本文件 §Tier-2 表 | `test_log_visibility_catalogue.py`（drift-guard）+ `test_vector_projection_vrl.py`（VRL allowlist）|
| 讓某 `log_type` 對租戶可見 / 不可見 | Vector `tenant_eligible`／`tenant_project` 邏輯 + ADR review | 本文件 §Tier-1 表 | `vector test`（runbook §8.6 negative assertion）|
| 改 stream field 維度 | `tenantProjectionStreamFields` | 本文件 §Stream fields | `test_vector_projection_vrl.py` |
| 套用某租戶的可見度選擇 | 無需平台動作：租戶 `PUT .../federation/log-visibility`，產生器下一次讀取套用 | — | `logvis.Validate`（可選清單以外的欄位整筆拒收）+ `vector test`（projection_tests.yaml 在產生器輸出上跑的可見度案例）|
| 改永遠保留的欄位 | `tenantProjectionAlwaysVisibleFields` + `templates/configmap.yaml` 裡寫死的 `$alwaysWant` 與 `$always`（chart 拒絕任何其他集合）+ tenant-api `logvis.AlwaysVisibleFields`，同一個 PR，chart 要升版 | 本文件 §租戶自選子集 | `TestVocabularyMatchesVectorChart`（只比對 values 與 Go）**加上** `helm template`／`test_vector_projection_vrl.py` 的渲染測試：只改 values 與 Go 時詞彙測試會過，但 chart 渲染會失敗 |

> 所有變更走 GitOps commit 歷史（控制平面 audit；ADR-405 §稽核）。

## 關聯

- [ADR-405 §寫入時只留白名單欄位](../adr/405-tenants-query-their-own-logs-on-the-platform.md) — 2-tier policy 的決策依據（安全 vs 治理邊界分離）
- [平台日誌彙整 runbook §8](platform-log-aggregation-runbook.md) — (b) 投影資料平面運作 + `vector test` 自證
- [租戶日誌查詢 onboarding 指南](../integration/tenant-log-query.md) — 租戶端視角（看得到哪些 stream / field）
- `helm/vector/values.yaml` `tenantProjectionKeepFields` / `tenantProjectionStreamFields` — tier-2 enforced SSOT
