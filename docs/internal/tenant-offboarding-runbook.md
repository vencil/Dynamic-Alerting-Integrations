---
title: "租戶 Offboarding Runbook — Federation 清理"
tags: [runbook, federation, offboarding, security, operations]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
status: active
domain: tenant-api
created_at: 2026-05-19
updated_at: 2026-12-25
---

# 租戶 Offboarding Runbook — Federation 清理

移除一個租戶時照這頁做。刪掉租戶設定檔**不會**帶走下面三樣東西，要手動清：

| 殘留物 | 在哪 | 不清會怎樣 |
|---|---|---|
| federation token | `tenant-federation-store` ConfigMap | 繼續可用，直到自己到期（最長 4 小時） |
| federation 指標子集 | `tenant-api-state` ConfigMap 的 `_federation.<tenant>.yaml` | 永久殘留。日後同一個 id 被重用，新租戶會繼承它 |
| 日誌可見度選擇 | `tenant-api-state` ConfigMap 的 `_log_visibility.<tenant>.yaml` | 同上，而且**沒有偵測器會提醒你** |

已刪租戶的 token 只查得到空結果，所以風險低；但 SOC 2／ISO 27001 稽核會查退租流程是否完整。

| 我要 | 跳到 |
|---|---|
| 讓一個租戶退租 | [步驟](#步驟) |
| 看到 `tenant_api_federation_orphaned_*` 大於 0 | [殘留偵測](#殘留偵測) |
| 回答稽核「撤銷多久生效」 | [撤銷多久生效](#撤銷多久生效) |
| 已退租的客戶還在打 gateway | [殘留流量](#已退租租戶還在打-gateway) |

## 前提

- 要退租的租戶 id（以下寫作 `<tenant>`）。
- portal 登入，並對該租戶有 admin 權限。
- conf.d repo 的寫入權。
- 對 tenant-api namespace 裡 `tenant-api-state` ConfigMap 的 `patch` 權限。

以下 namespace 用標準安裝的 `tenant-api`，ConfigMap 名稱取自 chart 的 `state.configMapName`，不同的話請換掉。

## 步驟

四步都做完才算退租完成。

### 步驟 0. 先看還有誰引用這個租戶

```sh
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
da-tools offboard <tenant> --config-dir ./conf.d --state state.json
```

這是預檢，不會刪東西。它列出宣告這個租戶的每個檔案，以及群組、view、指標子集裡對它的引用，附上要怎麼移除。它**不檢查** token 與日誌可見度選擇。

### 步驟 1. 撤銷 federation token

在 portal 操作：Tenant Manager 勾選該租戶 → **Federation tokens** → 對每個 token 按 **撤銷** → **確認撤銷**。清單是空的就跳過，但步驟 2 還是要做。

租戶**已經**不在 conf.d 時，Tenant Manager 沒有它的卡片可勾。不勾任何租戶，按 **Federation tokens（依租戶 ID）**，輸入 id 後一樣能列出、撤銷。`_rbac.yaml` 裡授予 admin 的規則要能套到這個 id，例如 `tenants: ["*"]`。

### 步驟 2. 移除 state store 的兩筆紀錄

tenant-api 沒有刪除它們的 API，要直接移除 key：

```sh
# 指標子集：先看有沒有，印不出內容就跳過（key 不存在時 patch 會失敗）
kubectl -n tenant-api get configmap tenant-api-state -o jsonpath='{.data._federation\.<tenant>\.yaml}'
kubectl -n tenant-api patch configmap tenant-api-state --type=json \
  -p '[{"op":"remove","path":"/data/_federation.<tenant>.yaml"}]'

# 日誌可見度選擇：同樣先看再刪
kubectl -n tenant-api get configmap tenant-api-state -o jsonpath='{.data._log_visibility\.<tenant>\.yaml}'
kubectl -n tenant-api patch configmap tenant-api-state --type=json \
  -p '[{"op":"remove","path":"/data/_log_visibility.<tenant>.yaml"}]'
```

- 單機（try-local，`TA_STATE_STORE=dir`）則是刪 state 目錄裡的同名檔案。
- ⚠️ conf.d 若還有舊的 `conf.d/_federation/<tenant>.yaml`（或 `.yml`），在步驟 3 的同一個 PR 裡一起 `git rm`。留著它，tenant-api 下次啟動會把它匯回來。
- ⛔ 不要動 `_federation_policy.yaml`，那是全平台共用的白名單。

### 步驟 3. 移除租戶設定檔

⚠️ **租戶開了日誌投影（`_log_projection: enable`）時，等步驟 1 的撤銷生效後再合併這個 PR**（[約 1–2 分鐘](#撤銷多久生效)）。太早合併，還沒被擋下的舊 token 會觸發 `TenantProjectionStampMissing`（[處置](platform-log-aggregation-runbook.md#873-tenantprojectionstampmissingwarning)）。

```sh
# 重新取得 state：步驟 2 已經改過它，舊的 state.json 會讓預檢以為引用還在
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
da-tools offboard <tenant> --config-dir ./conf.d --state state.json --execute
```

它刪掉宣告這個租戶的每一個檔案（任何深度、任何副檔名拼法），檔案裡還有別的租戶時會拒絕。手上沒有 da-tools 時手動找，再逐一 `git rm`：

```sh
find conf.d -type f \( -name '<tenant>.[yY][aA][mM][lL]' -o -name '<tenant>.[yY][mM][lL]' \)
```

主檔名大小寫必須完全相同：id 區分大小寫，`DB-A.yaml` 是另一個租戶。`find` 只看檔名，不會發現在別的檔案裡宣告的同一個租戶。刪之前打開每個檔，確認 `tenants:` 底下只有 `<tenant>`；還有別的租戶就只刪那一段。

走正常 PR review，不要 `--force` 或繞過審查。合併後：

- 租戶的告警隨設定檔一起停止。
- 日誌投影自動停止，不用改 `helm/vector`。它的 AccountID 留在帳本 `_account_registry.yaml`，**永不回收**。

### 步驟 4. 驗證

- [ ] portal **Federation tokens（依租戶 ID）** 輸入 `<tenant>`，沒有未過期的 token。
- [ ] `tenant-api-state` 沒有 `_federation.<tenant>.yaml` 與 `_log_visibility.<tenant>.yaml`。
- [ ] conf.d（含 `_federation/`）沒有任何檔案宣告或命名為 `<tenant>`。
- [ ] 等撤銷生效後，舊 token 打 gateway 回 `403`。

## 撤銷多久生效

撤銷**不是即時的，最長約 1–2 分鐘**：kubelet 把 ConfigMap 同步進 gateway（最長約 1 分鐘），gateway 再每 30 秒重讀一次。

這是已接受的設計取捨，不是漏洞，稽核時可以直接引用。對外的 UI 與 API 文字不可暗示即時生效。

## 殘留偵測

tenant-api 會定期找出「租戶已不在 conf.d、東西卻還在」的情況，寫 WARN 日誌並更新指標。它**只提醒，不會自動清**：conf.d 暫時壞掉時，自動撤銷會誤殺活著的租戶。

| 指標 | 意義 |
|---|---|
| `tenant_api_federation_orphaned_tokens` | 殘留的 token 數 |
| `tenant_api_federation_orphaned_subset_files` | 殘留指標子集的租戶數 |
| `tenant_api_federation_orphan_unread_files` | 讀不出租戶的設定檔數。非 0 時那一輪不判斷，上面兩個數字停在前一次 |

**大於 0 時**：

1. ⛔ **先確認租戶真的退租了，而不是檔案壞了。** 租戶檔被清空或截斷時，它的租戶也會出現在這裡，而且此時同樣沒有告警。WARN 日誌列出是哪些租戶。
2. 檔案壞了 ⇒ 修好檔案，下一輪就恢復。
3. 真的退租 ⇒ 從步驟 1 補做。

各指標的精確定義見 [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md)。

## 已退租租戶還在打 gateway

客戶端的 Grafana 或排程不知道自己退租了，會繼續帶舊 token 來。

| 時間 | gateway 回應 | 計入 `tenant_federation_requests_total` |
|---|---|---|
| 撤銷後，token 還沒到期（最長 4 小時） | `403` | 是，`status="auth_failed"` |
| token 到期後 | `401` | 否 |

- **會誤觸 `FederationRejectionRateAnomaly` 嗎？** 不會，它只看還在 conf.d 的租戶。它對已退租的租戶響了，代表步驟 3 沒做完。
- **要清掉流量**：請客戶關掉他們的資料來源。對方不配合又造成困擾，才在 ingress／WAF 擋來源 IP；gateway 的限流本來就壓得住。

## 不要這樣做

- 不要直接 `kubectl edit` `tenant-federation-store`：格式容易寫壞，而且繞過撤銷事件的紀錄。一律在 portal 撤銷。唯一的例外是撤銷被人撤回，要照 [reconciler runbook](federation-revocation-reconciler-runbook.md#federationrevocationtampersuspectedcritical) 補回。
- 不要刪 `_federation_policy.yaml` 的內容：它不屬於單一租戶。
