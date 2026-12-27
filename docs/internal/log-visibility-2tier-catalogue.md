---
title: "2-Tier 日誌可見度 Catalogue"
tags: [internal, governance, federation, logs, multi-tenant, visibility]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
---

# 2-Tier 日誌可見度 Catalogue

租戶查自己的日誌時，看得到哪些類別、哪些欄位，以及要改的話改哪裡。給平台維護者看；租戶請看[租戶取回自己的指標與日誌](../integration/tenant-federation.md#查日誌)。

| 我要 | 跳到 |
|---|---|
| 查某類日誌租戶看不看得到 | [Tier-1](#tier-1--哪些日誌類別可以給租戶) |
| 查某個欄位租戶看不看得到、為什麼安全 | [Tier-2](#tier-2--租戶看得到的欄位) |
| 新增或移除可見的欄位、類別 | [變更 SOP](#變更-sop) |

**這份文件不是 runtime filter，不在 query path 硬擋任何東西。** 真正的隔離在資料層：Vector 寫入租戶分區前只留白名單欄位，VictoriaLogs 依 `AccountID` 分區，gateway 注入驗證過的 `AccountID`。本文件是它的可讀說明，由 `tests/dx/test_log_visibility_catalogue.py` 對帳，與設定不一致就紅。設計理由見 [ADR-405 §寫入時只留白名單欄位](../adr/405-tenants-query-their-own-logs-on-the-platform.md)，投影怎麼運作見[平台日誌 runbook §8](platform-log-aggregation-runbook.md#8-租戶日誌投影)。

## Tier-1 — 哪些日誌類別可以給租戶

所有日誌都會完整寫進平台分區 `0:0`。只有**帶有效 `tenant_id` 的 `federation_audit`** 會另外產生一份淨化過的租戶副本，其他類別連副本都不會有。

| `log_type` | 租戶看得到？ | 理由 |
|---|---|---|
| `federation_audit` | ✅ | 該租戶自己的查詢與 federation 行為，能確定歸屬 |
| `federation_audit`，但沒有有效 `tenant_id`（例如 JWT 驗證失敗） | ⛔ | 無法歸屬到租戶 |
| `gateway_operational` | ⛔ | Envoy 自己的操作訊息，不屬於任何租戶 |
| `suspicious_audit` | ⛔ | 來源不是 gateway pod 的稽核列，平台資安用。⚠️ 只有帶 `account_id`、且被轉給日誌庫的列會觸發 `TenantProjectionStampMissing`；其餘**沒有任何告警**，只能到 `0:0` 查，不要以為偽造一定會被通知 |
| `prometheus_query_log` | ⛔ | 平台的查詢成本資料（計費用） |
| `federation_evidence` | ⛔ | token 撤銷的稽核證據。它走獨立分支、不經過 `demux`，結構上到不了租戶分區。⚠️ 它帶平台的 pod 與節點名稱；`evidenceChannel.keepFields` 也不可加入租戶識別碼（[ADR-406 §事件不帶租戶識別碼](../adr/406-detecting-a-silently-undone-federation-token-revocation.md)） |

應用程式自己的日誌（`ProjectID=1`）目前沒有收，見 ADR-405 §後果與已知限制。

## Tier-2 — 租戶看得到的欄位

租戶副本是**從零重建**的，只放下表的欄位。正本是 `helm/vector/values.yaml` 的 `tenantProjectionKeepFields`，這張表只負責說明每個欄位為什麼安全。

| 欄位 | 內容 | 為什麼可以給租戶 |
|---|---|---|
| `tenant_id` | 租戶自己的 id | 本來就是它的分區 |
| `log_type` | 固定是 `federation_audit` | 不含基礎設施資訊 |
| `log_event_id` | 對回 `0:0` 完整列的 key | 無語意的隨機 id。⛔ **永不移除**，值班靠它找到完整列（[runbook §8.4](platform-log-aggregation-runbook.md#84-log_event_id-跨分區-join-sop淨化不拉長-mttr)） |
| `timestamp` | 事件時間 | 不含基礎設施資訊 |
| `status` | 請求的結果碼 | 租戶自己的請求 |
| `method` | HTTP method | 租戶自己的請求 |
| `path` | 請求的 path | 租戶自己的請求 |
| `query` | 租戶下的查詢 | 租戶自己的請求；長度上限是 `tenantProjectionMaxQueryBytes` |
| `token_id` | 用的是哪個 token | 租戶自己的 token |
| `duration_ms` | 請求耗時 | 租戶自己的請求 |
| `response_flags` | Envoy 的回應旗標 | 不能識別基礎設施 |

**不在表上的一律不給**，包括 `upstream`（後端 IP）、`app`、`k8s_namespace`、`pod_name`、`pod_ip`、`pod_node`、`node_name`、請求裡偽造的 `account_id`，以及 gateway 以後新增的任何欄位。

### 結構性注入欄位

chart 的範本會自己寫入下列欄位，不是從白名單複製的。對帳測試從這張表讀，所以範本新增注入欄位時**一定要登記在這裡**。

| 注入欄位 | 來源 |
|---|---|
| `account_id` | 由 `tenant_id` 查帳本得到，決定寫進哪個分區；**永不**取自請求內容。`tenantProjectionKeepFields` 不列它 |
| `log_event_id` | `demux` 產生 |
| `timestamp` | Vector 的事件時間 |

### Stream fields（索引維度）

租戶分區只用 `tenant_id`、`log_type`、`status` 建索引，正本是 `tenantProjectionStreamFields`。它們必須是低基數：每個不同的值都會多一條 stream，把 query、token 或 path 放進來會撐爆日誌庫的記憶體。其他欄位一樣查得到，只是不建索引。

## 租戶自己再縮小範圍

租戶的 admin 可以選擇自己的副本不要保留哪些欄位，**只能縮小、不能擴大**上面的表。沒選就是全部。

| | 在哪 |
|---|---|
| 租戶的選擇 | tenant-api state store 的 `_log_visibility.<tenant>.yaml`，經 `GET`／`PUT /api/v1/tenants/{id}/federation/log-visibility` |
| 不能取消的欄位 | `tenantProjectionAlwaysVisibleFields`（`tenant_id`、`log_type`、`log_event_id`、`timestamp`） |

- 套用由 log-projection 產生器自動完成，不用平台動作；從選擇到生效有延遲。
- 選擇裡出現清單以外的欄位時，產生器整次拒收並沿用上一份設定。讀不到 state store 時也沿用上一份，`LogProjectionInputUnreadable` 會告警（[處置](platform-log-aggregation-runbook.md#891-logprojectioninputunreadablewarning)）。

## 變更 SOP

走 GitOps，並經安全審查。移除欄位只影響之後寫入的列，已經寫進租戶分區的會留到保留期滿。

| 要改什麼 | 改哪裡 | 同步 | 怎麼驗 |
|---|---|---|---|
| 某個欄位可不可見 | `tenantProjectionKeepFields` | [Tier-2](#tier-2--租戶看得到的欄位) 表 | `test_log_visibility_catalogue.py`、`test_vector_projection_vrl.py` |
| 某個 `log_type` 可不可見 | `helm/vector/templates/configmap.yaml` 的 `tenant_eligible`／`tenant_project`，並經 ADR 審查 | [Tier-1](#tier-1--哪些日誌類別可以給租戶) 表 | `vector test`（[runbook §8.6](platform-log-aggregation-runbook.md)） |
| 索引維度 | `tenantProjectionStreamFields` | [Stream fields](#stream-fields索引維度) | `test_vector_projection_vrl.py` |
| 不能取消的欄位 | 同一個 PR 改三處，並升 chart 版本：`tenantProjectionAlwaysVisibleFields`、`templates/configmap.yaml` 寫死的 `$alwaysWant` 與 `$always`、tenant-api 的 `logvis.AlwaysVisibleFields` | [租戶自己再縮小範圍](#租戶自己再縮小範圍) | `TestVocabularyMatchesVectorChart` **加上** `test_vector_projection_vrl.py`。前者只比對 values 與 Go，漏改範本時要靠後者渲染失敗才看得到 |
