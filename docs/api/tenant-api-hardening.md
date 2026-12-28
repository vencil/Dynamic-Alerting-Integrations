---
title: "Tenant API：寫入規則與錯誤處理"
tags: [api, reference, tenant-api]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: zh
---

# Tenant API：寫入規則與錯誤處理

> **Language / 語言：** **中文（當前）** | [English](./tenant-api-hardening.en.md)
>
> 給呼叫 tenant-api 的人，以及維運它的人：哪些請求會被拒絕、收到錯誤碼時該做什麼。

| 我要… | 看哪裡 |
|---|---|
| 學會讀寫租戶設定 | [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md#讀寫租戶設定) |
| 查某個錯誤碼 | [收到錯誤時](#收到錯誤時) |
| 解決「所有寫入都失敗」 | [維運：讓寫入恢復](#維運讓寫入恢復) |
| 查全部端點、設定與指標 | [REFERENCE](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md) |
| 設定誰能看、誰能改 | [RBAC](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md) |

## 每個請求都適用

- **次數限制**：每個使用者每 60 秒 100 個請求，超過回 429。用 `TA_RATE_LIMIT_PER_MIN` 調整。
- **追查編號**：回應帶 `X-Request-ID`，錯誤內容裡也有同一個 `request_id`。回報問題時附上它，就能在 log 找到那次請求。請求自己帶的 `X-Request-ID` 不會採用。HTTP 格式本身有錯的 400、標頭太大的 431 沒有編號，log 也查不到。
- **格式要完全正確**：多餘的欄位、重複的鍵、大小寫不同的欄位名稱、沒有定義的查詢參數，都回 400 並指出位置。JSON 請求要帶 `Content-Type: application/json`。
- **瀏覽器只能從同一個網站呼叫**：其他網站的頁面送來的寫入一律回 403。命令列工具與腳本不受影響。
- **沒有權限看的東西，回應和不存在時一樣**：不會讓人藉由錯誤訊息得知某個租戶或群組存在。

## 寫入規則

**先讀再寫。** 讀取時拿到的 `source_hash`，寫入時放進 `X-DA-Base-Hash` 標頭。中間有人改過就回 409 `CONFLICT`，不會蓋掉別人的修改。修改既有的租戶必須帶；修改或刪除群組可以不帶，但不帶就不檢查。

**寫入前會檢查整份設定。** 修改 conf.d 的寫入會先套用到整個 conf.d，再用和 `da-tools generate-routes --config-dir conf.d --validate --strict` 相同的檢查判斷。所以別的檔案壞掉，也可能擋下你的寫入。檢查不過就什麼都不寫。只改群組、檢視或聯邦設定本身時，不做這項檢查。

**批次要嘛全寫，要嘛全不寫。** 有任何一筆不通過就回 422，`results[]` 逐筆說明原因。

**憑證不能直接寫在設定裡。** 請改用 Secret，見[通知路由](../integration/notification-routing.md#憑證放在-secret)。

**有些租戶只能在 Git 改。** 回應的 `managed_by` 是 `git` 時，表示這個檔案和其他租戶共用，或用了 API 不處理的寫法。

**沒有寫入權限的人看不到憑證。** 值會換成 `<masked: write permission required>`，`source_hash` 會是空的。

| 大小限制 | 上限 | 設定 |
|---|---|---|
| 一批的筆數 | 1000 | — |
| 批次請求 | 256 KiB | `TA_MAX_BATCH_BODY_BYTES` |
| 其他請求 | 1 MiB | `TA_MAX_BODY_BYTES` |
| 一個租戶的檔案 | 64 KiB | `TA_MAX_TENANT_DOC_BYTES` |

批次的值都是字串，所以 `_metadata`、`_custom_alerts` 這類有結構的鍵不能用批次改，請用 `PUT /tenants/{id}`。

## 收到錯誤時

```json
{
  "error": "rate limit exceeded for alice@example.com; try again in 42s",
  "code": "RATE_LIMITED",
  "request_id": "7NQ4KXJ2M3PZ5VYRBW6TCHLG2E",
  "retry_after_s": 42
}
```

程式請判斷 `code`，不要比對 `error` 的文字。同一個 `code` 的處理方式永遠相同，下面依處理方式分組。批次的每一筆結果也用同一套 `code`。

### 等一下，重送同一個請求

回應帶 `Retry-After` 時照它等。什麼都沒有寫入，重送是安全的。

⚠️ 只有一個例外：修改群組、檢視或聯邦設定時收到 `UPSTREAM_ERROR`，可能其實已經存好。先重新讀取，確認目前的內容再決定要不要重送。

<!-- remedy: retry_after -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `RATE_LIMITED` | 429 | 請求太頻繁 |
| `WRITE_OVERLOADED` | 503 | 排隊等寫入的請求太多 |
| `GENERATOR_BUSY` | 429 | 負責檢查的容器這次來不及判斷 |
| `VALIDATOR_UNAVAILABLE` | 503 | 負責檢查的容器不能用。一直發生要找維運者 |
| `POLICY_UNAVAILABLE` | 503 | 部署端的 policy 檔讀不了。一直發生要找維運者 |
| `FORGE_UNAVAILABLE` | 503 | GitHub 或 GitLab 連不上 |
| `GIT_PUSH_FAILED` | 503 | 分支推不上去，沒有開 PR |
| `TREE_NOT_ON_BASE` | 503 | 設定 repo 剛切回主分支 |
| `UPSTREAM_ERROR` | 502、503 | 其他相依的服務暫時失敗，或伺服器正在關閉 |
| `PREVIEW_BUSY` | 429 | 告警試算的容器忙碌 |
| `PREVIEW_UNAVAILABLE` | 503 | 告警試算的容器沒有回應 |

### 重新讀取，再改一次

<!-- remedy: refresh_retry -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `CONFLICT` | 409 | 你讀取之後有別人改過。重新讀取、套上你的修改再送 |

### 先確認有沒有寫進去

⛔ 這些情況可能已經寫入，不要直接重送。先重新讀取，確認目前的內容。

<!-- remedy: refresh -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `WRITE_OUTCOME_UNKNOWN` | 503 | 不知道有沒有寫入 |
| `REQUEST_TIMEOUT` | 504 | 超過時間還沒完成 |
| `BATCH_COMMITTED` | 409 | 批次已經寫入，但伺服器沒有完成收尾 |
| `STATE_RELOAD_FAILED` | 503 | 已經存好，但還讀不到新的內容。不要重送，等讀得到再繼續；預設每 30 秒重新載入一次 |

⚠️ 如果前面有會自動重試 5xx 的代理，請對寫入關掉重試。

### 修改請求內容

<!-- remedy: fix_request -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `INVALID_BODY` | 400 | 內容格式不對，`violations[]` 列出每個欄位 |
| `BAD_REQUEST` | 400 | 其他請求問題。訊息有 `key verdict:` 時，是有沒人讀的鍵，多半是拼錯 |
| `GENERATOR_FINDINGS` | 422 | 寫入後整份設定不合格，見下方 |
| `GENERATOR_REJECTED` | 422 | 沒辦法判斷，看 `reason`。`too_large` 要把批次拆小；其他的找維運者 |
| `PAYLOAD_TOO_LARGE` | 413 | 請求太大 |
| `UNSUPPORTED_MEDIA_TYPE` | 415 | 沒有帶 `Content-Type: application/json` |
| `METHOD_NOT_ALLOWED` | 405 | 這個路徑不支援這個方法 |
| `CROSS_ORIGIN_REFUSED` | 403 | 從別的網站的頁面送出 |
| `GROUP_LAST_MEMBER` | 409 | 群組至少要有一個成員。不要群組了就刪除它 |
| `CANDIDATE_INVALID` | 400 | 試算用的 `_rbac.yaml` 寫錯 |

`GENERATOR_FINDINGS` 的 `findings[]` 說明哪裡不合格：

- `related: true` 是和這次寫入的租戶或檔案有關的，先看這些。
- `pre_existing: true` 是寫入前就有的問題，要先修好。
- `unrelated_findings_withheld` 是和你無關、你也沒有權限看的問題數量。不是 0 就要請平台管理員處理。

### 到設定 repo 裡修

透過 API 重送不會好，要在 Git 裡修正。

<!-- remedy: fix_in_repo -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `TENANT_GIT_MANAGED` | 409 | 這個租戶只能在 Git 改，`git_managed_reason` 是原因 |
| `TENANT_FILE_AMBIGUOUS` | 409 | 同一個租戶有 `.yaml` 和 `.yml` 兩個檔，刪掉一個 |
| `TENANT_DECLARED_ELSEWHERE` | 409 | 別的檔案已經宣告了這個租戶 |
| `TENANT_CONFIG_NOT_LOADABLE` | 409 | 租戶現有的檔案壞了，`config_error` 是原因 |
| `CONFIG_DECODE_ERROR` | 500 | 設定內容解不開，訊息說明是哪一段 |
| `TENANT_TREE_UNREADABLE` | 409 | conf.d 裡有壞掉的符號連結，見[維運](#維運讓寫入恢復) |
| `TENANT_FILE_DIRTY` | 409 | 有人直接改了伺服器上的檔案但沒有提交，見[維運](#維運讓寫入恢復) |

### 處理已經存在的那一個，或換一個名稱

<!-- remedy: existing -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `PENDING_PR_EXISTS` | 409 | 這個租戶已經有一個還沒合併的 PR，網址在 `existing_pr_url`。先合併或關閉它 |
| `TOKEN_LIMIT_REACHED` | 409 | 租戶的聯邦權杖已經到上限，先撤銷一個 |

<!-- remedy: choose_other -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `GROUP_ID_UNAVAILABLE` | 409 | 這個群組 ID 不能用，換一個 |

### 沒有權限，或找不到

<!-- remedy: permission -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `UNAUTHORIZED` | 401 | 沒有登入 |
| `FORBIDDEN` | 403 | 沒有權限。訊息會列出缺少哪些租戶的權限 |
| `MASKED_PREVIEW_UNAVAILABLE` | 422 | 你沒有寫入權限，而這個檔案沒辦法安全遮住憑證，所以不能預覽 |

<!-- remedy: not_found -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `NOT_FOUND` | 404 | 不存在，或你沒有權限看 |
| `TASK_NOT_FOUND` | 404 | 工作不存在、已過期，或不是你送出的。伺服器重啟後，舊的工作也查不到 |

### 找維運者

<!-- remedy: operator -->

| `code` | 狀態碼 | 情況 |
|---|---|---|
| `INTERNAL_ERROR` | 500 | 伺服器內部錯誤，用 `request_id` 查 log |
| `TENANT_STORE_FAULT` | 500 | 伺服器上的 conf.d 有讀不了的檔，見下一節 |
| `GIT_DRIVER_CONFIGURED` | 500 | Git 設定裡有不允許的 driver，見下一節 |
| `FORGE_FORBIDDEN` | 403 | tenant-api 的 GitHub 或 GitLab 權杖權限不足 |
| `STATE_FULL` | 507 | 群組、檢視與聯邦設定的儲存空間滿了 |
| `FEDERATION_NOT_CONFIGURED` | 503 | 這個部署沒有設定聯邦 |
| `PREVIEW_NOT_CONFIGURED` | 503 | 這個部署沒有裝告警試算 |
| `SIMULATE_NOT_PROVIDED` | 501 | 這個部署不提供模擬 |

## 維運：讓寫入恢復

這幾種情況會擋住所有人，或擋住某個租戶的每一次寫入。讀取其他租戶不受影響；檔案壞掉的那個租戶，讀取也可能失敗。

### conf.d 裡有壞掉的連結：`TENANT_TREE_UNREADABLE`

符號連結指向不存在的地方，或互相繞圈。到 Git 修好或移除。壞掉的如果就是那個租戶自己的檔，直接用 API 寫入即可，它會換成正常的檔案。

對全部租戶都有寫入權限的人，能在回應的 `unreadable` 看到檔名；其他人只看到數量。

### 伺服器上的檔讀不了：`TENANT_STORE_FAULT`

這是伺服器儲存空間的問題，不是設定內容的問題，例如權限不足、讀取錯誤。`TenantApiStoreUnreadable` 告警會響。

1. 在 tenant-api 的 log 找 `conf.d holds unreadable entries`，它會列出檔名。
2. 在 tenant-api 的磁碟上修好或移除那些檔，或從 Git 重新取得整份 conf.d。

### 檔案改了沒提交：`TENANT_FILE_DIRTY`

只發生在 `direct` 模式。處理步驟見[疑難排解](../troubleshooting.md#tenant-api-拒絕寫入)。

`git status` 沒有列出任何修改時，檢查檔案是不是被 `.gitignore` 忽略，或被標記成不比對：

```bash
git status --ignored -- <tenant-file>
git ls-files -v -- <tenant-file>
```

第一個指令顯示 `!!` 時，刪除那個檔案。第二個指令開頭是 `S` 或小寫字母時，解除標記：

```bash
git update-index --no-skip-worktree <tenant-file>
git update-index --no-assume-unchanged <tenant-file>
```

### Git 設定有 driver：`GIT_DRIVER_CONFIGURED`

設定 repo 不能使用 git-lfs、git-crypt，或任何 filter、diff、merge driver。它們會讓 Git 執行外部程式，而且能提交到設定 repo 的人就能決定對哪些檔執行。tenant-api 啟動時發現就拒絕啟動，啟動後才出現則拒絕寫入。

在 tenant-api 的容器裡找出是哪個設定，移除後重啟：

```bash
git -C <config-repo> config --show-scope --show-origin --get-regexp \
  '^(filter\..+\.(clean|smudge|process)|diff\..+\.(textconv|command)|merge\..+\.driver)$'
```

## 維運：只能執行一個副本

tenant-api 同一時間只能有一個副本。兩個副本會同時寫同一個 Git 目錄，設定可能損壞或遺失。

- **不要**調高副本數，也不要掛上自動擴縮（HPA、KEDA）。
- 更新版本時會先停掉舊的再啟動新的，所以有幾秒鐘不能讀也不能寫。告警不受影響。

| 告警 | 意思 | 怎麼辦 |
|---|---|---|
| `TenantApiSingleWriterBreach` | 正在執行兩個以上的副本 | 立刻縮回一個，再找出是誰改的：手動調整、HPA，或 GitOps 工具 |
| `TenantApiReadHANeeded` | 使用的人變多了，更新時的短暫中斷可能開始造成困擾 | 不是故障。考慮拆開讀取與寫入的部署 |

原因與設計取捨見 [ADR-304](../adr/304-tenant-api-has-exactly-one-writer.md)。

```bash
kubectl -n <namespace> scale deploy/tenant-api --replicas=1
```
