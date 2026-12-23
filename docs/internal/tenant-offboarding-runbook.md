---
title: "租戶 Offboarding Runbook — Federation 清理"
tags: [runbook, federation, offboarding, security, operations]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
status: active
domain: tenant-api
created_at: 2026-05-19
updated_at: 2026-05-19
---

# 租戶 Offboarding Runbook — Federation 清理

> 移除一個租戶時，**federation 的三樣東西不會隨租戶設定檔 `conf.d/<tenant>.yaml`（或 `.yml`）一起消失**，必須手動清掉，否則留下殭屍憑證與孤兒 subset／日誌可見度紀錄。本 runbook 是 ADR-404 §Token 的 offboarding 收尾程序（issue [#521](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/521)）。

## 背景：為什麼 offboarding 不會自動清乾淨

租戶 offboarding 在本平台是一個 **git 操作** —— 移除該租戶的設定檔 `conf.d/<tenant>.yaml`（或 `.yml`，副檔名不分大小寫）。但 federation 有三樣東西**不在**租戶設定檔裡，所以不會被一併帶走：

| 殘留物 | 存放處 | 不清會怎樣 |
|---|---|---|
| **federation token records** | `tenant-federation-store` ConfigMap（runtime state，ADR-404 §Token）| token 在密碼學上仍合法、gateway 仍會驗過 —— 殭屍憑證，直到 4h TTL 到期 |
| **federation subset 紀錄** | tenant-api state store 的 `_federation.<tenant>.yaml`（Kubernetes 上是 `tenant-api-state` ConfigMap 的 key；per-tenant 指標子集，ADR-404 §隔離與治理的分界；儲存方式見 [ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.md)）| 孤兒紀錄永久殘留；若日後 tenant id 被重用，會變成意外的既存狀態 |
| **日誌可見度選擇紀錄** | tenant-api state store 的 `_log_visibility.<tenant>.yaml`（per-tenant 日誌欄位選擇，ADR-405 §租戶自選的可見度子集）| 同上；孤兒偵測不涵蓋它。tenant id 被重用時，新租戶繼承的是一份只會縮小可見欄位的選擇 |

風險等級 **低**：殭屍 token 對已刪租戶注入 `{tenant="X"}` 只會回空集（無 live 資料外洩），且受 gateway per-token / per-tenant 限流約束 —— 屬 offboarding-completeness / 合規問題。但「低」不等於「可略過」：稽核（SOC 2 / ISO 27001）會檢查 offboarding 流程是否完整。

## 前提

- 你要 offboard 的租戶 id（以下記為 `<tenant>`）。
- portal 的登入與對該租戶的 admin 權限：撤銷 token 在 portal 的 Tenant Manager 操作（經 oauth2-proxy 的互動式登入即可 —— 不需要任何帶外憑證）。
- conf.d repo 的寫入權（offboarding 的 git PR）。
- 對 tenant-api namespace 裡 `tenant-api-state` ConfigMap 的 `patch` 權限（步驟 2；tenant-api 沒有刪除 subset 或日誌可見度紀錄的 API）。

## 步驟

把以下四步**放進同一個 offboarding PR / 同一次操作**，offboarding 才算完整。

### 1. 撤銷該租戶的 federation token

由對該租戶有 admin 權限者在 portal 操作（tenant-api 的 API 只接受經登入進來的請求，[ADR-305 §4](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）：Tenant Manager 勾選該租戶 → **Federation tokens**，對清單裡的每一個 token 按 **撤銷** → **確認撤銷**。

租戶**已經**從 conf.d 移除（例如 `tenant_api_federation_orphaned_tokens` 告訴你有殘留）時，Tenant Manager 沒有它的卡片可勾：不勾任何租戶，按 **Federation tokens（依租戶 ID）**，輸入租戶 ID 後同樣列出、撤銷。權限一樣看 `_rbac.yaml`——授予 admin 的規則要能套到這個 ID（例如 `tenants: ["*"]`）。

撤銷把 token id 寫進 `tenant-federation-store` ConfigMap 的 revoked set —— gateway 會在最終一致的延遲後拒絕它（見下方 §最終一致性）。

> 若對話框顯示該租戶**沒有**未過期的 token，本步驟跳過 —— 但仍要做步驟 2。

### 2. 移除 federation subset 紀錄

subset 存在 tenant-api 的 state store，不在 conf.d git 樹裡；tenant-api 沒有刪除 subset 的 API，直接移除該 key（以下 namespace 用標準的 `tenant-api`，請換成 `helm/tenant-api` release 實際所在的 namespace；ConfigMap 名稱取自 chart 的 `state.configMapName`，預設 `tenant-api-state`）：

```sh
kubectl -n tenant-api get configmap tenant-api-state -o jsonpath='{.data._federation\.<tenant>\.yaml}'   # 先看有沒有
kubectl -n tenant-api patch configmap tenant-api-state --type=json \
  -p '[{"op":"remove","path":"/data/_federation.<tenant>.yaml"}]'
```

並非每個租戶都有 subset（只有曾經設定過 federation 指標子集的租戶才有）。第一行印不出內容就跳過——對不存在的 key 做 `remove`，patch 會失敗。單機（try-local，`TA_STATE_STORE=dir`）則是刪掉 state 目錄裡的 `_federation.<tenant>.yaml` 檔。

日誌可見度選擇（ADR-405 [§租戶自選的可見度子集](../adr/405-tenants-query-their-own-logs-on-the-platform.md)）同理存在 `_log_visibility.<tenant>.yaml`，用同樣兩行把 key 換成 `_log_visibility\.<tenant>\.yaml`（`get`）與 `/data/_log_visibility.<tenant>.yaml`（`remove`）；沒設定過選擇的租戶沒有這個 key。孤兒偵測（`tenant_api_federation_orphaned_*`）目前不涵蓋它。

⚠️ conf.d 若還留著搬遷前的 `conf.d/_federation/<tenant>.yaml`（或 `.yml`），也在步驟 3 的同一個 PR 裡 `git rm`：tenant-api 啟動時會把 conf.d 裡的舊 subset 檔匯入 state store 中**沒有**該紀錄的位置，所以只刪 key、不刪舊檔，下次重啟它會回來。

> **平台 whitelist（`_federation_policy.yaml` 紀錄）不要動** —— 那是平台層級的、不隨單一租戶 offboarding 改變。只刪 per-tenant 的 `_federation.<tenant>.yaml`。

### 3. 移除租戶設定檔（offboarding 本身）

```sh
find conf.d -maxdepth 1 -type f \( -name '<tenant>.[yY][aA][mM][lL]' -o -name '<tenant>.[yY][mM][lL]' \)   # 先看實際檔名
git rm <上一步列出的每個路徑>
```

租戶設定檔同樣可能是 `<tenant>.yml` 或大寫副檔名（tenant-api 與 threshold-exporter 都認，[#1673](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1673)）；直接 `git rm conf.d/<tenant>.yaml` 在這種租戶上會回 `pathspec did not match`。上面的 `find` 刻意這樣比對：**主檔名大小寫必須與 `<tenant>` 完全相同**（tenant id 大小寫敏感，`DB-A.yaml` 是另一個租戶的檔，絕不能一起刪），**副檔名大小寫不拘**；`-name` 是 glob 而非 regex，id 裡的 `.` 不會變成萬用字元。同一租戶若列出兩個檔，兩個都刪。步驟 2 提到的舊 subset 檔用同一條 `find` 把目錄換成 `conf.d/_federation` 找。

步驟 3（以及步驟 2 提到的舊 subset 檔）在同一個 commit、走同一次 PR review。

### 3b. 有日誌投影的租戶：投影隨 conf.d 一起結束

租戶若開了日誌投影（ADR-405：帳本有它的 AccountID，且 conf.d 寫了 `_log_projection: enable`），步驟 3 刪掉它的設定檔，旗標也跟著不見；log-projection 產生器（`<vector>-log-projection` Deployment）下一次讀取（預設每 30 秒）就不再投影它，寫出的新設定經 kubelet 同步後由 Vector 重新載入，不需要改 `helm/vector` 或升級 chart。AccountID 留在帳本 `_account_registry.yaml`、**永不回收**（ADR-405 §AccountID 配發規則）。⚠️ **順序：步驟 3 的 PR 要等步驟 1 的撤銷過了最終一致性窗口（見下）再合併**。撤銷還沒傳到 gateway 時，舊 logs token 的請求仍會被轉給日誌庫，它們的稽核列帶著 `account_id` 卻已沒有分區，會觸發 `TenantProjectionStampMissing`（`not_projected`）。撤銷生效後的請求由 gateway 直接回 403、沒有 upstream，不計入該告警（[`platform-log-aggregation-runbook.md`](platform-log-aggregation-runbook.md) §8.7）。

### 4. 驗證

- portal 的 **Federation tokens（依租戶 ID）** 輸入 `<tenant>`，顯示沒有未過期的 token。
- `tenant-api-state` ConfigMap 已沒有 `_federation.<tenant>.yaml` 與 `_log_visibility.<tenant>.yaml` 這兩個 key。
- `conf.d/` 與 `conf.d/_federation/` 底下都已沒有主檔名為 `<tenant>` 的 `.yaml`／`.yml` 檔（任何副檔名大小寫）。
- 等過最終一致性窗口後（見下），舊 token 打 gateway 應回 `403`。

## Federation 撤銷的最終一致性（合規用語）

撤銷**不是即時生效**。撤銷（portal 送出的 `DELETE`）把 token id 寫進 ConfigMap 的 revoked set 後，gateway 端的生效路徑是：

1. kubelet 把 ConfigMap 的更新同步進 gateway pod 的 projected volume —— 最長約 1 分鐘。
2. gateway 的 Lua filter 以時間閘（預設 30s）重讀 `revoked.txt`。

合計**最長約 1–2 分鐘**舊 token 仍可能通過。這是**最終一致（eventual consistency）**，是分散式系統的標準代價、被接受的設計取捨（ADR-404 放棄 server-side revocation list 的對價是 gateway 限流 + 4h TTL），**非漏洞**。稽核時可直接引用本段。對外的 UI / API 回應措辭**不可暗示撤銷即時生效**。

## 殘留偵測（passive detector 安全網）

tenant-api 內建一個**被動偵測器**：週期性掃描，若發現 federation token 或 state store 裡 `_federation.<tenant>.yaml` subset 紀錄的母租戶已不在 conf.d，就：

- 噴一條 `slog` **WARN** log（列出孤兒 token id / 孤兒 subset 紀錄的租戶 id；log key 仍叫 `orphaned_subset_files`）。
- 更新 `/metrics` 的 `tenant_api_federation_orphaned_tokens` / `tenant_api_federation_orphaned_subset_files` gauge（後者名稱沿用，計的是 state store 裡留有 subset 紀錄的已退租租戶數）。

「在 conf.d」指 threshold-exporter 讀到的租戶：conf.d 裡任一層的租戶檔宣告了它（一個檔可以宣告好幾個租戶，檔名不算數，[#4609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4609)）。如果有租戶檔讀不出租戶（exporter 拒收、讀不到、列不出的目錄、不會被走進的目錄 symlink），被藏住的可能正是活著的租戶，那一輪就不判孤兒：WARN log 列出這些檔，`tenant_api_federation_orphan_unread_files` 是它們的數目，上面兩個 gauge 停在最後一次有判的那輪（還沒判過就是 0）。修好這些檔，下一輪就恢復。讀得到、但沒宣告任何租戶的租戶檔（空檔、`tenants: {}`、被截斷的檔）不宣告任何租戶：exporter 不 serve 它，偵測器也不算它——不看檔名、不記得它以前宣告過誰，重啟前後判定相同（[#4633](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4633)；例外是內容改了、但大小與 mtime 都沒變的改寫，掃描可能沿用上次讀到的宣告，見下方 #4458 一句）。所以一個租戶若**沒有任何其他租戶檔還宣告它**，清空它的檔案就等同退租，殘留的 token 會被報出來；宣告搬到別的檔再清空原檔，它仍算活著。反過來，一個不小心被截斷的租戶檔，它的租戶也會出現在這裡（它們此時同樣沒有告警）。⛔ 照本 runbook 撤銷前，先確認該租戶確實已退租，而不是檔案壞了。只改權限（`chmod 000`）、內容沒變、先前讀過的租戶檔，mtime 已超過 2 秒保護窗時，掃描可能沿用上次讀到的宣告而不重讀，`tenant_api_federation_orphan_unread_files` 仍是 0、照常判定，它的租戶照舊算活著（mtime 還在保護窗內時會重讀，讀不到就算進這個 gauge、那一輪不判）；重啟，或檔案的大小或 mtime 改變後，才會重讀（[#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)）。

偵測器**只觀測、不自動撤銷、不自動刪紀錄** —— 它是「人忘了跑本 runbook」的安全網，不是替代品。看到該 metric > 0 或該 WARN log，就回到本 runbook 把對應租戶補清乾淨。

> 為什麼不做「自動撤銷的 reconciler」：自動依「租戶不在 conf.d」推論去撤銷，在 conf.d 暫態異常（GitOps sync 中、設定壞檔）時會誤殺活租戶的憑證。低風險問題不值得用一個有誤殺風險的常駐自動化去解 —— 偵測（warn）給了安全網卻零誤殺風險。詳 [#521](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/521) 的決策討論。

## 已退租租戶持續打 gateway —— 告警與殘留流量

退租後，**租戶端的 Grafana data source / CronJob 不知道自己被退租**，會繼續每 ~30s 帶舊 token 打 gateway。兩個階段：

| 階段 | 時間 | gateway 回應 | 計入 `tenant_federation_requests_total`？ |
|---|---|---|---|
| 撤銷後、token 未到期 | 撤銷後 ≤ 4h（至 token 原 TTL 到期）| `403` —— 撤銷 token 仍是合法 JWT，claim 已注入 | **計入** `{status="auth_failed"}` |
| token 到期後 | > 4h | `401` —— `jwt_authn` 在 claim 注入前就擋下 | **不計入** —— access log 無 `tenant_id`（ADR-404 §稽核日誌與指標）|

### `FederationRejectionRateAnomaly` 不會對已退租租戶誤報

`FederationRejectionRateAnomaly`（`k8s/03-monitoring/configmap-rules-platform.yaml`）自 [#550](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/550) 起在規則尾端 join `and on (tenant) tenant_metadata_info` —— 只評估**仍在 conf.d** 的租戶。完成步驟 3（`git rm` 租戶設定檔）後，threshold-exporter 重載、該租戶的 `tenant_metadata_info` 序列消失，告警的 join 隨之把它排除：殭屍 token 在上表階段一造成的 100% `auth_failed` **不會**再讓平台 ops 被一個已不存在的租戶 call 醒。

> 若你**仍**看到此告警對某已退租租戶觸發 —— 代表步驟 3 沒做完（租戶設定檔 `conf.d/<tenant>.{yaml,yml}` 還在 repo），threshold-exporter 仍在發該租戶的 `tenant_metadata_info`。回到 §步驟 補完。

### 殘留流量本身（選用清理）

即使告警已不誤報，已退租租戶那條注定失敗的輪詢仍是**無謂的 gateway 負載**（階段一還會在 audit log 留 403 噪音）。真正的修法在對方手上 —— **通知已退租客戶關掉他們的 Grafana data source / CronJob**。

對方不配合、殘留流量造成困擾時，可在 ingress / WAF 層（或 gateway per-IP）block 對方來源 IP。這是**選用**清理、非必要步驟：gateway 的 per-IP 限流本就壓得住洪流，階段二的 `401` 也很便宜（`jwt_authn` 直接擋、不進 audit log、不進 metric）。

## 反面 —— 不要這樣做

- **不要**用 `git push --force` 或繞過 PR review 來「快速」offboard —— offboarding 是低頻操作，沒有快的需求，走正常 PR。
- **不要**直接 `kubectl edit` 那個 `tenant-federation-store` ConfigMap 去手動刪 record —— 它有 schema（`revoked.txt` 格式），手改容易寫壞；一律在 portal 撤銷（它送的是 `DELETE` API）。
- **不要**刪平台 whitelist `_federation_policy.yaml` 裡的東西 —— 那不屬單一租戶 offboarding。
