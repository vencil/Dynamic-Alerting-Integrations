---
title: "ADR-301: tenant-api 把租戶設定寫回 Git，可選直接 commit 或開 PR"
tags: [adr, architecture, api, gitops, tenant-management]
audience: [platform-engineers, developers]
version: v2.9.0
lang: zh
id: ADR-301
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-04-05
updated_at: 2026-12-25
---
# ADR-301: tenant-api 把租戶設定寫回 Git，可選直接 commit 或開 PR

> **Language / 語言：** **中文 (Current)** | [English](./301-tenant-api-writes-tenant-config-back-to-git.en.md)

## 狀態

**Accepted**（2026-04-05）

## 決策摘要

租戶設定由 tenant-api（獨立的 Go HTTP 服務，da-portal 的管理後端）代為寫進 Git，Git 仍是設定的唯一來源，不另設資料庫。寫回有兩種模式，部署時選定：**直接模式**每次寫入就在 tenant-api 自己的工作目錄 commit，不 push；**PR 模式**每次寫入從最新的 base 分支開一條分支，在 GitHub 開 PR 或在 GitLab 開 MR，合併後才生效。正式環境用 PR 模式；直接模式只適合 threshold-exporter 與 tenant-api 讀同一個目錄的環境，例如本機試用。

## 名詞

- **GitOps**：以 Git repo 作為設定的唯一來源，所有變更都經由 Git 進到系統的運維方式。
- **conf.d/**：存放租戶設定 YAML 的目錄，threshold-exporter 讀的設定由它而來。
- **base**：PR 要合併進去的分支，通常是 `main`。
- **PR／MR**：GitHub 的 Pull Request 與 GitLab 的 Merge Request。本文說 PR 時兩者都算。

## 背景

在這個決策之前，da-portal 只能顯示設定。租戶設定由領域專家手動編輯 YAML，再經 ConfigMap 或 GitOps 流程更新：格式容易寫錯，錯誤要等 exporter 載入才發現；手動 `kubectl apply` 或 `git push` 無法統一記錄操作者是誰；把 20 個租戶切到靜默要改 20 個檔；也沒辦法把某個團隊限制在它負責的租戶。

所以需要一個受控的寫入通道，而它寫到哪裡，不同環境的要求不同：

- 本機試用要「改了馬上看到結果」。
- 受監管的環境（金融、醫療）要求變更至少經過另一個人審核才能生效（四眼原則），也希望先跑 CI、留下審核者與討論紀錄，再合併。

## 決策

新增 tenant-api，由它驗證、授權並寫入 conf.d/：

- 以 Go 實作，直接使用 threshold-exporter 的設定解析與驗證程式，不另維護一份 schema。
- 誰能讀寫哪些租戶，由 `_rbac.yaml` 決定：它把身分提供者的群組對應到租戶（完整 ID、`*`，或 `db-a-*` 這樣的前綴）與權限（`read`、`write`、`admin`）。呼叫者的身分怎麼取得，見 [ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)。
- 每筆會改變 conf.d/ 的寫入，先判定「寫入後的整棵設定樹」是否合法（[ADR-203](203-conf-d-is-parsed-once.md)），不合法就拒絕，什麼都不寫。
- commit 的 author 是操作者的 email，兩種模式都一樣。
- 所有寫入依序執行，過載時主動拒絕，見 [ADR-304](304-tenant-api-has-exactly-one-writer.md)。
- 只有租戶設定寫回 Git；群組、saved view 等執行期狀態不寫回，見 [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.md)。

### 兩種模式與選法

| | 直接模式（`direct`） | PR 模式（`pr-github`／`pr-gitlab`） |
|---|---|---|
| 寫入的結果 | tenant-api 工作目錄裡的一個 commit，不 push | 推到遠端的一條分支，加一個待審的 PR |
| 何時生效 | threshold-exporter 讀的是同一個目錄時，下次重新載入就生效 | PR 合併，且 GitOps 流程把設定送到 threshold-exporter 之後（[部署方式](../integration/gitops-deployment.md)） |
| 路由（`_routing`）何時生效 | 兩種模式相同：重新產生 Alertmanager 設定並載入之後（[做法](../integration/byo-alertmanager-integration.md#step-5-merge-into-alertmanager-configmap)） | 同左 |
| 審核 | 無 | 由 GitHub／GitLab 的審核與 CI 把關 |
| 同時改同一個租戶 | 整檔取代既有的租戶檔必須帶 `X-DA-Base-Hash`（讀取時拿到的檔案雜湊）；沒帶，或檔案已被改過，回 409 | 同左，與遠端最新的 base 比對；另外，同一個租戶已有待審 PR 就回 409 |
| 需要 | 一個 Git 工作目錄 | 遠端 repo 與 token |
| 適用 | 本機試用 | 正式環境 |

tenant-api 執行檔的預設是 `direct`，但 Helm chart 沒有預設值，`writeBack.mode` 不設就拒絕渲染。原因是用 chart 部署時，threshold-exporter 讀的是另外部署的 ConfigMap，不是 tenant-api 的工作目錄：直接模式的寫入永遠到不了它，工作目錄用預設的 emptyDir 時，pod 重建後連 commit 都會消失。要在 chart 裡用直接模式，得另外設 `writeBack.directAcknowledgeNotDelivered: true` 表明知情。

`--write-mode`（環境變數 `TA_WRITE_MODE`）不是上述三個值之一時，tenant-api 拒絕啟動，不會退回直接模式。

### PR 的生命週期

1. **送出**：tenant-api 從最新的 base 開分支 `tenant-api/<租戶 ID>/<UTC 時間>-<亂數>`，commit、push、開 PR，回 `pending_review` 與 PR 連結。這些都在暫存的工作目錄進行，服務中的工作目錄一直留在 base。內容與 base 相同時不開 PR，回 `no_changes`。
2. **待審**：tenant-api 在記憶體裡維護一份待審 PR 清單，定期向 GitHub／GitLab 同步，以 `GET /api/v1/prs` 提供（可加 `?tenant=<id>`）。
3. **合併或關閉**：tenant-api 不介入。PR 不再是開啟狀態，下次同步就從清單消失，該租戶可以再送新的 PR。

Tenant Manager 頁面顯示的設定值是 base 上的內容，不是待審的內容；待審的變更另外標示：頁面上方提示有幾個待審 PR，每個 PR 另在它涵蓋的各個租戶的卡片上顯示 `PR #N`。呼叫者必須讀得到一個 PR 涵蓋的所有租戶，才看得到它。

### 讀取跟著遠端 base

PR 模式下，tenant-api 讓服務中的工作目錄跟著遠端的 base：啟動時同步一次，之後每 30 秒（chart 的 `tenantApi.reloadInterval`）問一次遠端，每筆寫入抓到最新 base 時也順便同步。合併後，讀取 API 與頁面最晚在下一次詢問後就看得到新值，不必重啟 pod。`_tenant_orgs.yaml` 這類由 tenant-api 自己讀的管理設定也一樣，合併後自動生效；它們各自定時重讀，可能比同一次合併的租戶設定再晚一個間隔。同一次合併把租戶改到別的組織時，原組織在這段時間內仍讀得到新內容。

base 只有一個設定（`TA_GIT_BASE_BRANCH`，chart 的 `writeBack.baseBranch`）：讀取跟著它、分支從它開、PR 以它為目標。三者若能分開設，頁面顯示的就可能不是 PR 要改的那份內容。

同步時每個檔案一次換掉，讀取不會讀到缺檔或寫到一半的檔案；一次合併改了多個檔案時，讀取可能短暫看到部分檔案已是新的。兩種情況例外，由 git 原地改寫：儲存庫裡以 CRLF 存的檔案又被 `.gitattributes` 標為 `text`；以及要退回原本的 commit 時磁碟已滿。

不能同步時，讀取停在上一次的內容；寫入各自先抓遠端的 base。上次同步之後遠端改過的租戶，讀取拿到的雜湊已經過期，整檔 `PUT` 會一直回 409，直到同步恢復；其他租戶與批量寫入不受讀取落後影響。抓取逾時就回 503；抓取因其他原因失敗時，從上次抓到的 base 開分支，送不出去才回 503：

- **連不上遠端**：這時寫入也送不出去（回 503）。同步拉長間隔重試，最長 5 分鐘一次（間隔本身設得更長時照間隔）。
- **本地的 base 有遠端沒有的 commit**（例如這份工作目錄曾用直接模式跑過）：跟著遠端會丟掉它們，所以停止同步並記錯誤，由維運查明來源後決定保留或捨棄。寫入不會帶上這些 commit。
- **工作目錄寫不進去**（磁碟滿，或有 git 換不掉的檔案，例如唯讀掛載）：留在或退回原本的 commit，寫入不因此被擋。有換不掉的檔案時，每次重試都會先換掉其他檔案再退回，讀取可能短暫看到新值。
- **新內容讓 git 設定指名了 `filter`／`diff`／`merge` driver**（只有 git 設定本來就 include 工作目錄裡的檔案才會發生）：tenant-api 不在這種設定下執行 git，讀取停住，寫入也被拒，直到維運改掉那份 git 設定。
- **遠端改寫了 base 的歷史**（force push）：本地沒有自己的 commit 時照樣跟隨，並記一筆警告。

約 20 分鐘沒有同步成功時，告警 `TenantApiBaseSyncStale` 觸發。

### 同一個租戶只允許一個待審 PR

兩個 PR 都改同一個租戶時，最終狀態取決於誰後合併（一個開啟靜默、一個取消靜默），審核者無從判斷。所以單筆寫入（`PUT /api/v1/tenants/{id}`）遇到該租戶已有待審 PR 就回 409，附上那個 PR 的連結（呼叫者讀不到該 PR 涵蓋的所有租戶，或 PR 還在建立時，不附連結）。批量寫入只要有一個租戶已有待審 PR，就整批拒絕（422），結果裡標明是哪些租戶。因為清單上有待審 PR 而要拒絕之前，會先向平台重新同步一次，避免剛合併的 PR 造成誤擋。

### 批量寫入合併成一個 PR

一次批量寫入（`POST /api/v1/tenants/batch`）是一個 commit；在 PR 模式下就是一個 PR。審核者一次看完相關變更，不會被 20 個 PR 淹沒。

批量全有全無：任何一項被拒，就回 422（`status: rejected`），所有租戶都不寫入，兩種模式皆然。直接模式可加 `?async=true` 在背景執行，以回傳的 `task_id` 查結果；PR 模式忽略這個參數，一律同步。

### Token 權限

PR 模式用同一個 token 做 clone、push 與開 PR。只給目標 repo 所需的最小權限：

| 平台 | 權限 |
|---|---|
| GitHub | `contents: write` ＋ `pull_requests: write` |
| GitLab | `api` scope |

GitLab 的 `api` scope 等同該 token 範圍內的全部權限，所以用只涵蓋單一專案的 Project Access Token，不要用個人的 token。申請與設定步驟見 [VCS 整合指南](../vcs-integration-guide.md)。

token 放在 Kubernetes Secret，由 chart 注入成環境變數，不寫進 repo URL、ConfigMap 或磁碟。缺 token 或目標 repo 時 tenant-api 拒絕啟動；token 無效則只在啟動時記一筆警告。

### 範例：PR 模式下連續寫入同一個租戶

Helm values：

```yaml
gitRepoUrl: https://github.com/org/repo.git
writeBack:
  mode: pr-github
  baseBranch: main
  github:
    repo: org/repo
  token:
    secretName: tenant-api-forge-token   # 事先建立的 Secret，鍵名 token
```

`alice@example.com` 把 `db-a-prod` 改成靜默 critical：

```text
PUT /api/v1/tenants/db-a-prod
X-DA-Base-Hash: 3f1c9a0b7d52e684

tenants:
  db-a-prod:
    _silent_mode: "critical"
```

標頭的值是打開頁面時 `GET /api/v1/tenants/db-a-prod` 回的 `source_hash`；新增租戶時不帶。回 200，此時設定還沒生效：

```json
{
  "status": "pending_review",
  "tenant_id": "db-a-prod",
  "pr_url": "https://github.com/org/repo/pull/42",
  "pr_number": 42,
  "message": "PR/MR created. Configuration will take effect after merge."
}
```

PR #42 還沒合併就再送一次，回 409（另有請求 ID，此處省略）：

```json
{
  "code": "PENDING_PR_EXISTS",
  "error": "pending_pr_exists",
  "existing_pr_url": "https://github.com/org/repo/pull/42",
  "message": "A pending PR/MR for db-a-prod already exists or is being created. Merge or close it first.",
  "pr_number": 42
}
```

## 後果與已知限制

**得到的**

- 領域專家透過頁面管理租戶，設定錯誤在寫入前就被擋下。
- 每筆變更都以操作者為 author 留在 Git 歷史；PR 模式再加上審核者、核准與討論紀錄。
- 需要審核的環境直接沿用 GitHub／GitLab 的審核與 CI，不必另建核准流程。

**PR 模式要承擔的**

- **最終一致**：寫入成功不代表生效，介面必須區分「生效中」與「待審」。
- **雜湊只比對到送出的那一刻**：`PUT` 整檔取代租戶檔，雜湊與送出當下遠端的 base 比對，頁面打開之後才合併的變更會讓寫入回 409，不會被改回去。平台連得上、但抓取 base 失敗（不是逾時）時，比對的是上次抓到的 base；這時從它開出的 PR 若與後來合併的變更改到同一段，合併時會衝突，由審核者處理。批量寫入只改指定的鍵，不收雜湊。
- **依賴外部平台**：GitHub／GitLab 不可用時租戶設定無法寫入，回 503 要求稍後重試。token 權限不足時重試沒有用，要換 token：不能 push 回 503 `GIT_PUSH_FAILED`（與連不上時同一個代碼），平台拒絕開 PR 回 403 `FORGE_FORBIDDEN`。
- **遠端可能留下沒有 PR 的分支**：push 失敗時回 503 `GIT_PUSH_FAILED`，不開 PR。push 成功但平台拒絕開 PR 時，tenant-api 會把剛推上去的分支刪掉。以下情況分支會留在遠端（名稱以 `tenant-api/` 開頭），要由維運對照待審 PR 後刪除：push 逾時但遠端其實已收下；開 PR 的請求逾時或平台回 5xx，無法確定 PR 有沒有開成（刪掉分支會連帶關掉已開成的 PR）；刪除分支失敗，或 tenant-api 在刪完前結束。無法確定時，那些租戶先視為有待審 PR，重試時向平台同步後才放行。
- **「一個待審 PR」認不得每一個 PR**：tenant-api 靠平台回的待審清單判斷。平台還沒列出剛開成的 PR、逾時的開 PR 請求稍後才完成，或待審 PR 多到超過 tenant-api 讀清單的頁數上限時，重試可能替同一個租戶再開一個。另外，批量 PR 涵蓋哪些租戶只記在記憶體裡，tenant-api 重啟後不再認得重啟前開出的批量 PR，可能替同一個租戶再開一個，卡片上也不顯示它。
- **不處理 API 以外造成的 Git 衝突**：例如有人手動推 commit 到 PR 分支。GitLab MR 的衝突會記進日誌與指標；GitHub 的 PR 清單不提供這項資訊，偵測不到。

**直接模式要承擔的**

- 沒有審核，寫入也不會離開 tenant-api 的工作目錄。
- 有人在 tenant-api 之外同時對同一個工作目錄 commit 時，寫入回 409 `CONFLICT`，沒有寫入任何內容，重新整理後再試。例外是批量寫入：409 帶 `committed: true` 時表示已經 commit、只是收尾沒做完，不要直接重送，先重新讀取。

**不涵蓋**

- 只能寫一個租戶一個檔、放在 conf.d/ 根目錄的租戶。宣告在子目錄或共用檔裡的租戶可以讀，寫入回 409 `TENANT_GIT_MANAGED`，要直接在 Git 修改。
- 權限以租戶為單位，沒有欄位層級的權限。

## 考慮過的替代方案

| 方案 | 不採用的原因 |
|---|---|
| 設定存進資料庫 | Git 已是唯一來源，再加資料庫就要處理兩邊同步。Git 歷史本來就能還原任何時間點的設定 |
| 自建核准佇列，或以 Git hook 自動合併 | 重做 GitHub／GitLab 已有的審核、核准與 CI 整合，維護成本高 |
| 只開分支，由操作者自己去 Git 開 PR | 操作者得離開頁面手動完成，容易漏掉 |
| 先寫進預寫日誌（write-ahead log）再套用 | 租戶設定不需要資料庫等級的持久保證 |
| 以 Python 實作 tenant-api | 要在 Go 與 Python 兩邊各維護一套設定驗證 |
| 向瀏覽器即時推播設定變更 | 頁面需要時重新讀取即可；寫入衝突在寫入當下判定，不靠推播 |

## 實作位置

- `components/tenant-api/internal/gitops/` — 兩種模式的寫入、commit 與 push，以及跟隨遠端 base（`base_sync.go`）
- `components/tenant-api/internal/platform/`、`internal/github/`、`internal/gitlab/` — 開 PR 與待審 PR 清單
- `components/tenant-api/internal/handler/` — 寫入、批量與 `/prs` 端點
- `components/tenant-api/internal/rbac/` — `_rbac.yaml` 的載入與權限判斷
- `helm/tenant-api/values.yaml` 的 `writeBack` — 模式、目標 repo 與 token

## 相關

- [ADR-304](304-tenant-api-has-exactly-one-writer.md) — 寫入只能有一個寫者、寫入前抓最新 base、過載卸載
- [ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) — 呼叫者的身分怎麼建立
- [ADR-203](203-conf-d-is-parsed-once.md) — 寫入前由產生器判定整棵設定樹
- [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.md) — 不寫回 Git 的執行期狀態
- [ADR-403](403-operator-native-integration-path.md) — Operator 路徑
- [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md) — 全部端點與環境變數
