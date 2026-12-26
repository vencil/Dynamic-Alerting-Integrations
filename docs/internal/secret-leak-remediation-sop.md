---
title: "Secret 洩漏處置 SOP"
tags: [documentation, security, sop, incident-response]
audience: [maintainers, on-call, contributors]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---
# Secret 洩漏處置 SOP

## 🚨 第一步：現在就去把那把 key 撤銷或輪替

**到發 key 的服務（AWS、GCP、資料庫、Slack…）的 console，Revoke／Rotate。不必等任何人同意。** 入口見[各服務的輪替方式](#step-2--rotate5-分鐘內不必等核准)。

ASSUME COMPROMISE. ROTATE FIRST. 推上公開 repo 的 secret，數秒到數分鐘內就會被掃走。

⛔ **輪替完成前不要碰 git。** `git push -f` 或改寫歷史收不回來：fork、GitHub 快取、Actions log、GHArchive、BigQuery 公開資料集與各家掃描服務都還留著原本的內容。

| 步驟 | 做什麼 | 時限 |
|---|---|---|
| [Step 1](#step-1--identify1-分鐘內) | 認出是哪個服務的哪把 key | 1 分鐘 |
| [Step 2](#step-2--rotate5-分鐘內不必等核准) | **輪替** | 5 分鐘 |
| [Step 3](#step-3--notify10-分鐘內) | 讓服務換用新 key；能碰到客戶資料就加做 [Step 3b](#step-3b--customer-notification) | 10 分鐘 |
| [Step 4](#step-4--clean-git-history) | 清 git 歷史 | 重要，不緊急 |
| [Step 5](#step-5--post-mortem) | 檢討與補偵測規則 | 隔天 |

順序不能換。能存取客戶資料的 secret，Step 2 與 Step 3b 同時進行。

「這大概是誤報」不是跳過 Step 2 的理由。CI 關掉的偵測規則（`secret-scan.yml` 的 `TRUFFLEHOG_EXCLUDE_DETECTORS`）本來就不會報，所以你看到的每一則都要處理。確定是掃描器的系統性誤報時，另開 issue 修掃描規則。

## Step 1 — Identify（1 分鐘內）

從 secret-scan 的失敗訊息或 PR 留言記下：

- 哪個服務的 key。
- key 的前 4 碼與後 4 碼。**不要把整段貼到任何地方。**
- commit SHA、檔案路徑、行號（Step 4 要用）。
- commit 作者與時間（Step 5 要用）。

一個 commit 有多個 secret 時，**每一個都要輪替**。

## Step 2 — Rotate（5 分鐘內，不必等核准）

任何 contributor 都有權直接執行，這是政策。事後檢討在 Step 5，不擋這一步。

選單名稱可能會變。找不到就查該服務「rotate credentials」的文件，不要停下來。

| 服務 | 入口 | 動作 |
|---|---|---|
| AWS | IAM → Users → Security credentials | Deactivate 舊 access key → Create new |
| GCP | IAM → Service Accounts → Keys | Disable → Add Key |
| Azure | App registrations → Certificates & secrets | Delete client secret → New client secret |
| GitHub PAT | Settings → Developer settings → Personal access tokens | Delete → Generate new |
| GitHub webhook secret | Repo Settings → Webhooks → 該 webhook | Regenerate Secret → 通知所有接收端 |
| Slack bot token | App console → OAuth & Permissions | Regenerate → 更新所有使用它的服務 |
| Slack signing secret | App console → Basic Information → App Credentials | Regenerate Signing Secret → 重啟所有 receiver |
| Stripe | Developers → API keys | Roll secret key |
| SSH private key | GitHub Settings → SSH and GPG keys，或 Repo Settings → Deploy keys | Delete → `ssh-keygen -t ed25519` → 上傳新 public key |
| TLS private key／憑證 | 發憑證的 CA（Let's Encrypt 用 `certbot revoke`） | Revoke → 重新簽發 → 部署到所有終止點 |
| NPM publish token | npmjs.com → Profile → Access Tokens | Revoke → Generate New Token → 更新 CI |
| PyPI publish token | pypi.org → Account → API tokens | Remove → Add API token → 更新 CI |
| Container registry | GHCR 用 GitHub PAT；Docker Hub 在 Account Settings → Security | 撤銷 → 重發 |
| 監控與告警服務（DataDog、New Relic、Grafana Cloud、PagerDuty） | 各家 console 的 API keys／Integration | Revoke → 重發 → 更新所有 agent |
| 內部資料庫 | `ALTER USER ... IDENTIFIED BY '...'`，或對應的 Helm／K8s Secret | 改密碼 → 更新所有使用該帳號的服務 |
| 內部 OAuth client | 自家 OAuth server 管理介面 | Rotate client_secret → 通知所有 client |
| 內部 JWT signing key | 對應的 Helm values／K8s Secret | 換 key → 重啟所有驗證端（見下） |
| 其他 | 該服務的文件 | 撤銷 → 重發 |

⚠️ 換 JWT signing key 會讓**所有人被登出**，服務之間也會大量回 401。這是預期的。動手時先通知 SRE 與客服，免得被當成系統故障而 rollback。

## Step 3 — Notify（10 分鐘內）

讓所有用舊 key 的服務換到新 key，並清掉已經外流的副本。

| 影響範圍 | 動作 |
|---|---|
| K8s Secret 注入的 Deployment | 更新 Secret，再 `kubectl rollout restart deployment/<name> -n <ns>` |
| Helm values | `helm upgrade <release> -f <values>` 帶新 secret |
| CI 變數 | GitHub → Settings → Secrets and variables → Actions。不要把明文寫進 workflow |
| 開發者本機的 `.env` | 用安全管道發新 key，不要走 Slack 公開頻道或 issue |
| 對外服務 | 確認輪替後仍正常。異常就 rollback 該服務的變更並重新規劃輪替，但不要恢復已外洩的 key |
| Actions 執行紀錄 | log 可能印過 secret：刪掉該次 run（`DELETE /repos/{o}/{r}/actions/runs/{id}`） |
| **已 build 的映像與產物** | secret 可能被打包進去：刪掉該映像 tag 或標示為有漏洞 → 從乾淨的 commit 重新發布 → 通知已拉取的下游。會自動部署的平台（ArgoCD、Flux、Vercel…）也要查 |
| 自動轉貼 commit 的 webhook（Slack、Discord） | 請頻道管理員刪訊息或截斷頻道歷史 |
| 能存取客戶資料的 secret | 立刻做 Step 3b |

要不要清映像：看哪些 tag 包含那個 commit（`git tag --contains <sha>`）。發布線與產出的映像見 [GitHub Release Playbook](github-release-playbook.md#step-3推-tag)。

### Step 3b — Customer Notification

**何時做**：洩漏的 secret 能讀**或**寫客戶資料，例如資料庫密碼、production K8s admin token、長效 OAuth token。只能讀 metrics 的 token 不算。

**先找 @vencil**，由他決定要不要通知客戶。法律與合約有時限，與其他步驟同時進行：

| 規範 | 要求 |
|---|---|
| GDPR（歐盟） | 72 小時內通報主管機關；個資風險高時同步通知當事人 |
| 個資法 §12（臺灣） | 依嚴重程度，主動通知當事人與主管機關 |
| CCPA／CPRA（加州） | 符合法定條件時啟動通知 |
| HIPAA（美國醫療） | 60 天內通知當事人與 HHS |
| 客戶合約 | 多數企業合約要求 24–72 小時內通知；金融、醫療、政府客戶可能更嚴 |

這不是完整清單，其他地區（英國、加拿大、巴西、日本、中國等）以法務或 DPO 的判斷為準。通知紀錄寫進 audit log，列入下一次客戶 review。

## Step 4 — Clean Git History

**只在 Step 2 完成後做。** Step 3 可以還在進行。

### 4a — 改寫歷史並推上去

在新的 clone 裡做：

```bash
pip install git-filter-repo

# 移除某個檔案的全部歷史
git filter-repo --path <path/to/leaked-file> --invert-paths
# 或：只移除特定 blob
git filter-repo --strip-blobs-with-ids <blobs.txt>

git push --force-with-lease origin <branch>
git push --force-with-lease origin --tags
```

- 用 `--force-with-lease`，不要用 `--force`：有人在你改寫期間 push 時，它會擋下而不是覆蓋。
- `git filter-repo` 會移除 `origin` 設定，推之前要加回來並 `git fetch`。
- 要改寫 main 時由 owner 執行：pre-push 守衛會擋下所有推往 main 的 push。

### 4b — 請所有人重新 clone

舊 clone 仍含有洩漏的內容，`git pull` 之後再 push 會把它推回來。發這段訊息：

```
@channel: 因 #<incident-id> 已改寫 git history，請於下次工作前：

  1. git clone git@github.com:vencil/Dynamic-Alerting-Integrations.git da-fresh
  2. 把還沒推的 branch 用 `git format-patch` 從舊 clone 匯出
  3. ⚠️ 套用前檢查每一個 .patch，確認不含洩漏的 secret
  4. 在 da-fresh 用 `git am` 套用乾淨的 patch
  5. 刪掉舊 clone

不要在舊 clone 上 git pull，也不要從舊 clone push。
```

🚨 **重新感染**：舊分支若含有洩漏的 commit，`git format-patch` 會把 secret 原樣寫進 patch，`git am` 就把它種回新 clone。每個 patch 都要檢查：

```bash
for p in *.patch; do
  if grep -E '<洩漏 key 的片段或 pattern>' "$p"; then
    echo "❌ $p 含有洩漏的 secret，不要 git am"
  fi
done
```

受污染的 patch 三選一：

- 用 `git apply --reject <patch>`，手工去掉含 secret 的部分。
- 在舊 clone 用 `git rebase -i` 丟掉該 commit，重新匯出。
- 重做那段工作。改動小時最安全。

main 改寫後，所有 open PR 都要由作者 rebase：

```bash
git fetch origin main
git rebase origin/main
git push --force-with-lease
```

### 4c — 請 GitHub 清快取

舊的 SHA 在 GitHub 上還會讀得到一段時間，可能數週到數月。到 [support.github.com](https://support.github.com) → Contact GitHub Support → Account／Security 開工單。人工處理通常要 24–72 小時，也可能更久，所以止血靠的是 Step 2，不是這一步。

> Subject: Request to purge cached blob/commit references after force-push (secret leak remediation)
>
> Repository: vencil/Dynamic-Alerting-Integrations
> Affected commit SHA(s): <SHA1>, <SHA2>
> Affected blob SHA(s): <blob_SHA>
> Force-push completed at: <ISO-8601 timestamp UTC>
>
> We performed force-push history rewrite following a secret leak incident.
> The associated secret has been rotated at the provider side. Please
> expedite cache invalidation for the listed SHAs to reduce the
> public-exposure window of the (already-rotated) credential.
>
> Thank you.

## Step 5 — Post-mortem

隔天做，不能跳過。寫在 `docs/internal/incident-<YYYYMMDD>-<short-name>.md`，內容不得含新舊 key：

- 時間線：誰、何時、做了什麼。
- secret 的類型：哪個服務、已知格式還是隨機字串、長效還是短效。
- 掃描為什麼沒擋下：規則沒涵蓋，還是有人用了 `--no-verify`？四層掃描見 [`dev-rules.md` 安全紀律](dev-rules.md#安全紀律secret-hygiene)。
- 補上偵測規則，或讓流程更難繞過。
- 做過 Step 3b 的話，寄結案信給客戶，附原因與處置摘要。

**不究責**：照這份 SOP 直接輪替的人，不該因事件受到負面評價。

## 誰負責什麼

| 角色 | 對象 | 何時找 |
|---|---|---|
| 第一聯絡人 | @vencil（repo owner） | 掃描報出有效的 key 後立即 |
| 備援聯絡人 | **沒有** | 聯絡不上 @vencil 時沒有第二個人可找：照樣先輪替，不要等 |
| 客戶資安窗口 | 依客戶合約 | 只在 Step 3b 啟動時 |

這些人決定的是「要不要通知客戶、要不要對外公告」，**不是「能不能輪替」**。

## 反 SOP

以下動作會讓傷害變大：

| 不要 | 為什麼 |
|---|---|
| 先 `git push -f` 再輪替 | 這段時間 key 仍然有效，攻擊者照用 |
| 等 owner 同意再輪替 | 等待的每分鐘都是攻擊者的時間 |
| 因為 GitHub Support 會清快取而延後輪替 | 人工處理可能要數天 |
| 把洩漏的 key 貼到 Slack 或 issue 討論 | 等於再洩漏一次。用 1Password Share、Signal 或加密信 |
| 把**新 key** 寫進 commit、PR 或 changelog | 重演同一次事故。只用 secret manager、K8s Secret 或 CI vault |
| 用當初洩漏的同一種方式發新 key | 風險路徑沒有變 |
| 只清 git，不清 Actions log 與映像 | 兩者都還拿得到 secret |
| 用 `git push --force` | 會蓋掉別人剛推的東西；用 `--force-with-lease` |
| 用 `git reset --hard <舊 SHA>` 當成清歷史 | 歷史沒有真的改寫，舊 commit 仍在；用 `git filter-repo` |
| 沒檢查就 `git am` 舊 clone 匯出的 patch | 把 secret 種回乾淨的 repo |
| 用 BFG | 用上游推薦的後繼工具 `git filter-repo` |
| 跳過 Step 4c 或 Step 5 | 舊 SHA 還讀得到；下次同樣的事還會發生 |

參考：[GitHub 官方移除敏感資料流程](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)、[git-filter-repo](https://github.com/newren/git-filter-repo)。
