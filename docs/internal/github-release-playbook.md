---
title: "GitHub Release 操作手冊"
tags: [documentation]
audience: [all]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---
# GitHub Release 操作手冊

給要發版的維護者與 AI agent：從收尾 PR、打 tag 到建立 GitHub Release 的完整步驟，以及 `release.yaml` 失敗時怎麼救。

最重要的三件事：

1. 打 tag 前跑 `make pre-tag`。沒有任何機制強制它，直接 push tag 就會繞過。
2. 收尾 PR 合併後**立刻**推 tag，中間不要停。
3. **已發布的版號不能重打**，只能升版號。

| 我要做什麼 | 看哪裡 |
|---|---|
| 第一次發版，設定認證 | [執行環境與認證](#執行環境與認證) |
| 照順序發一版 | [Step 1](#step-1準備收尾-pr) → [Step 5](#step-5驗證) |
| 決定要推哪些 tag | [Step 3](#step-3推-tag) |
| tag 推了但失敗 | [Release-gate 陷阱](#release-gate-陷阱) |
| 發版後更新 try-local | [try-local 升版](#try-local-升版) |
| 開了一串互相依賴的 PR | [Stacked PR](#stacked-pr) |
| `gh pr checks` 不能用，要查 CI 為什麼紅 | [只用 REST 查 CI](#只用-rest-查-ci) |

## 執行環境與認證

發版全程在 **Dev Container** 裡做：git push、推 tag、`gh` 都在同一個 shell。`make pre-tag` 需要 docker（含 buildx）、trivy、`gh`，容器裡都有（缺 `gh` 表示容器太舊，要 rebuild）。

- Claude Code 雲端 session 不能發版：沒有 docker daemon，跑不了 `make pre-tag`。
- Windows 逃生門只用來救 commit／push，不用來發版。

⛔ **不要把 GitHub token 寫進任何 repo 檔案、commit message、PR 或 Release 內文。** Token 只交給 `gh auth login`，由使用者自己貼，不經 agent 轉手：

```bash
gh auth login
gh auth setup-git                # git 借用 gh 的認證，不另寫 ~/.git-credentials
gh auth status                   # 驗證：已登入
git ls-remote --heads origin     # 驗證：列得出遠端分支
```

⚠️ `gh` 的登入依系統使用者分開存。`make dc-run` 與裸 `docker exec` 是 root，VS Code 終端機是 `vscode`。要用之後跑 `make pre-tag` 的**同一個身分**登入。

Fine-grained PAT 需要的權限：

| Permission | Level | 用途 | 缺少時 |
|---|---|---|---|
| Contents | Read and write | push、tag、建立 Release | push 被拒，或 Release API 回 403 |
| Metadata | Read | 基礎 API | API 呼叫全部失敗 |
| Workflows | Read and write | push `.github/workflows/` 的變更 | push 被拒：`without workflow scope` |
| Repository security advisories | Read | `make pre-tag` 查 draft advisory | 兩個 advisory 檢查中止 |
| Packages | Read | 查 GHCR packages（選用） | 查詢回 403；不影響 CI 發布，改用瀏覽器看 <https://github.com/vencil?tab=packages> |

## Step 1：準備收尾 PR

本版的收尾改動放在同一支 PR。

```bash
git switch -c chore/vX.Y.Z-release-wrapup
```

**1. 組裝 CHANGELOG。** 先印出全部片段，濃縮成 `## [vX.Y.Z] … (YYYY-MM-DD)` 放在 `[Unreleased]` 之下，再 `git rm` 已用掉的片段（`changelog.d/README.md` 留著）：

```bash
python3 scripts/tools/dx/generate_changelog.py --assemble
```

- 逐條確認寫到的功能真的存在、數字正確、路徑打得開。
- 標題日期必須等於 tag 所指 commit 的 **UTC** 日期。合併前只能預估；推 tag 後 `changelog-tag-parity` 若說日期不符，開 PR 改日期，不要動 tag。

**2. 升版號。** 只升有變更的線：

```bash
make bump-docs PLATFORM=X.Y.Z TOOLS=X.Y.Z EXPORTER=X.Y.Z PORTAL=X.Y.Z   # 不升的線就不帶
python3 scripts/tools/lint/check_frontmatter_versions.py --fix
python3 scripts/tools/dx/bump_docs.py --what-if                          # 看有沒有規則漏掉
make sync-counts && make version-check
```

- chart 的 `appVersion` 要跟 `version` 一起升。exporter 的 `appVersion` 停在舊版時，chart 會傳舊映像不認得的旗標，pod 一啟動就退出。
- tenant-api 的 chart 每支 PR 都會自己升，收尾時不必再動。

**3. 更新 portal 部署精靈釘的版本。** 它平常刻意不跟 `Chart.yaml` 走，只在這時重寫：

```bash
make platform-data RELEASE_CHARTS=1
```

再把同一組版號抄到 `tools/portal/src/interactive/tools/_common/data/` 的 `charts.js`（`CHART_MIRROR`）與 `images.js`（`IMAGE_MIRROR`）。測試會比對，漏了會紅。

**4. 視情況處理：**

| 情況 | 要做的事 |
|---|---|
| 某個 chart 這次第一次真的發布 | 把它從 `check_chart_pull_surface.py` 的 `UNRELEASED` 移除（目前是 `da-portal`） |
| 已發布第一個含 `log-projection` 的 `tenant-api/v*` | 在下一支收尾 PR 把 `helm/vector` 的 `logProjection.generator.image.tag` 設成那一版 |
| 新增了元件 | `release.yaml` 加 job、`bump_docs.py` 加版號線、`validate_docs_versions.py` 加規則 |
| README、架構文件、roadmap 有寫到這一版的內容 | 一起更新 |

**5. 送出。** 開 PR，owner 明示後用 `make squash-merge PR=<N> MERGE=1` 合併。不能直接推 main，pre-push 會擋。

### 為什麼合併後要立刻推 tag

收尾 PR 一合併，樹裡的版號就指向還不存在的映像。在 tag 發布前：

- `da-tools init` 產生的設定會拉不到映像。
- 每晚的映像掃描會在追蹤 issue 留「unresolvable」留言。修法是推 tag，不是改釘版。
- 動到 `_init_pins.py` 的 PR，`image-ref-resolve` 會紅。

## Step 2：Pre-tag 品質閘門

在**要打 tag 的那個 commit**（合併後的 main HEAD）上跑，全部通過才能打 tag：

```bash
git switch main && git pull && git fetch --tags origin
pre-commit run --all-files      # make pre-tag 不含這一項
make pre-tag
```

`make pre-tag` 包含哪些檢查，以 `make/pre-tag.mk` 的 `pre-tag:` 依賴清單為準。被擋時：

| 擋下的檢查 | 意思與做法 |
|---|---|
| `draft-advisory-check` | 有還沒發布的 security advisory。決定這次一起發，或確定這次不發時用 `ADVISORY_ACK=1 make pre-tag`。它說「看不到」時是認證不足，`ADVISORY_ACK` 不會放行 |
| `advisory-patched-check` | advisory 寫的修正版號不存在，或修正已發布卻沒回填。`ADVISORY_ACK` 對它無效 |
| `init-chart-pin-published` | exporter chart 有改，卻只打算發 `tools/v*`。先發 `exporter/v*` |
| `chart-image-flags` | exporter chart 傳了它釘的映像不認得的旗標。把 `appVersion` 與 `version` 一起升 |
| `wizard-chart-pins-released` | 部署精靈釘的 chart 版本沒有對應 tag。重做 Step 1 的第 3 項 |
| `lint-image-caveats` | 文件裡「已發布的映像還是舊行為」的註記過期了。拿掉或改寫 |
| `changelog-fragments-consumed` | `changelog.d/` 還有片段沒組裝 |
| `docker-build-all` | 某個自建映像 build 失敗 |

`changelog-release-date` 與 `trivy-scan-all` 只提醒、不擋。但 **trivy 報出的可修 HIGH／CRITICAL，推 tag 後就會擋下發布**，要先修掉（[CVE 處理 Runbook](security-audit-runbook.md)）。

`make pre-tag` 沒有涵蓋簽章、helm push 與發布後的 digest 驗證，那些只在 `release.yaml` 跑。

## Step 3：推 tag

線的清單以 `release.yaml` 的 `on.push.tags` 為準，另加平台 tag `v*`。

| Tag | 版號取自 | 產出 |
|---|---|---|
| `exporter/v*` | `helm/threshold-exporter/Chart.yaml` 的 `version` | threshold-exporter 映像與 chart |
| `tools/v*` | `components/da-tools/app/VERSION` | da-tools 映像與 CLI 壓縮檔、recipe-preview 映像 |
| `portal/v*` | `helm/da-portal/Chart.yaml` 的 `version` | da-portal 映像與 chart |
| `tenant-api/v*` | `helm/tenant-api/Chart.yaml` 的 `version` | tenant-api 映像與 chart |
| `v*` | 平台版號 | 不觸發 build；GitHub Release 掛在它上面 |

⛔ 元件 tag 的版號是該 chart 的 `version`，不是平台版號。tenant-api 走在平台前面，就用它自己的版號，不要壓回平台版。

### 要推哪些

- 只推有變更的線。平台 `v*` 只要有 release note 就要推，包括只修一個元件的 hotfix。
- da-tools 要看兩個路徑，工具本體在 `scripts/tools/`；recipe-preview 改了也要發 `tools/v*`：

  ```bash
  git diff $(git tag -l 'tools/v*' --sort=-v:refname | head -1)..HEAD --stat \
      -- components/da-tools/app/ scripts/tools/ components/recipe-preview/
  git diff $(git tag -l 'tenant-api/v*' --sort=-v:refname | head -1)..HEAD --stat \
      -- components/tenant-api/ helm/tenant-api/
  ```

- `bump_docs.py` 只改文件，不會建 tag。版號升了卻沒推 tag，文件就指向不存在的映像。

### 順序

1. `exporter/v*`：da-tools 產生的部署指令會用到這個 chart，它沒發布完之前不要對外宣布新版 da-tools。
2. `tools/v*`
3. `portal/v*`
4. `tenant-api/v*`：⛔ 等 `tools/v*` **發布完成**再推。它的 chart 會用到 da-tools 與 recipe-preview 映像，拉不到、或映像裡沒有需要的程式，job 就會失敗。不要用登記豁免的方式過關，release 不接受。
5. `v*` 最後推。

⛔ **一次只 push 一個 tag。** 一次超過 3 個時，GitHub 完全不觸發 workflow，也不報錯。

```bash
make release-tag-exporter                      # 由 Chart.yaml 推導版號，建立本地 tag
git tag tools/v<TOOLS>
git tag portal/v<PORTAL>
git tag tenant-api/v<TENANT_API_CHART_VER>
git tag v<PLATFORM>

git push origin exporter/v<EXP_CHART_VER>      # 推一個，確認 release.yaml 有觸發，再推下一個
git push origin tools/v<TOOLS>
git push origin portal/v<PORTAL>
git push origin tenant-api/v<TENANT_API_CHART_VER>
git push origin v<PLATFORM>
```

## Step 4：建立 GitHub Release

等所有 release workflow 都成功後再建。內文先寫成檔案（`.build/release-body.md`），不要塞進命令列。

```bash
gh release create v<PLATFORM> -R vencil/Dynamic-Alerting-Integrations --verify-tag \
  --title "v<PLATFORM> — <主題>" --notes-file .build/release-body.md

# Release 已存在時
gh release edit v<PLATFORM> -R vencil/Dynamic-Alerting-Integrations \
  --title "..." --notes-file .build/release-body.md
```

⛔ `-R` 與 `--verify-tag` 都不能省。沒有 `-R`，`gh` 可能把 Release 建到別的 repo；沒有 `--verify-tag`，tag 不存在時 `gh` 會自己從 default branch 建一個。

### 內文骨架

這頁是客戶下載檔案的入口，要讓他們判斷能不能升級。patch 版只寫「what changed」即可。

```markdown
# v<X.Y.Z> — <one-line theme>

<2-3 句：這版的主題、最大價值、誰該升級>

## What's verified
- ✅ <feature/component> — `<怎麼測的>`

## Known limits
- 🟡 <constraint> — tracked in [#NNN](url)

## Upgrade notes
- **No breaking changes**，或 **Breaking change**：<具體一句>
- 新行為／新增設定／必要的設定遷移

## Deferred to next release
- <area> — tracked in [#NNN](url)

## Artifacts
- `ghcr.io/vencil/<component>:<tag>` — <一句說明>

## Detailed changelog
See [CHANGELOG.md](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md).
```

- 「What's verified」只寫真的測過的。沒測到的放「Known limits」。
- 「Known limits」與「Deferred」每條都要有公開的 issue 或文件連結；沒有就先開 issue。
- 大版號必須列出所有 breaking change，並附升級路徑測過的證據。

### Bench baseline

Release 發布後，`release-attach-bench-baseline.yaml` 會自動附上最近一次夜跑的效能數據。它失敗不擋發布，要補就手動傳：

```bash
make benchmark-report
gh release upload v<PLATFORM> .build/bench-baseline.txt --clobber -R vencil/Dynamic-Alerting-Integrations
```

## Step 5：驗證

```bash
R=repos/vencil/Dynamic-Alerting-Integrations
gh api "$R/actions/runs?per_page=5" --jq '.workflow_runs[] | [.name, .head_branch, .status, .conclusion] | @tsv'
gh api "$R/releases/latest" --jq '.tag_name, .assets[].name'
```

接著收尾：

1. 修正了安全漏洞的版本：回填 advisory 的 patched 版號，再發布 advisory。只從 git 安裝的 chart 沒有版號，寫修法 commit 與第一個含它的平台 tag。
2. 第一次發布的映像或 chart：到 GitHub 的 package 設定確認是公開的。
3. 確認 GitHub Pages 已更新。
4. hotfix 從 release 分支推的平台 tag：另開 PR，把 CHANGELOG 段落原樣帶回 main（`git show vX.Y.Z:CHANGELOG.md`）。
5. 跟著更新 [try-local](#try-local-升版)。

## Release-gate 陷阱

`release.yaml` 的每條 job 都是**先掃描、再發布**：

比對 chart 版號與 tag → build 並推候選 tag（`candidate-<run_id>-<run_attempt>`）→ 確認兩種 CPU 架構都在 → 對每個平台跑 Trivy → 簽章（da-tools、recipe-preview）→ 指向 `latest` 與正式版號 → 驗 digest → 發布 chart 與下載檔。

任一步失敗就停。被 Trivy 擋下時，正式 tag、chart、簽章、Release 都不會出現。

### 失敗了怎麼辦

| 情況 | 做法 |
|---|---|
| 網路中斷之類的暫時性失敗 | 直接 re-run。已發布的映像與 chart 會被認出來並跳過 |
| 下載檔只傳了一部分 | 先刪掉已傳的，再 re-run：`gh release delete-asset <tag> <name> -R vencil/Dynamic-Alerting-Integrations` |
| 要改程式，而這個 tag 的**每條 job 都還沒發布任何東西** | 修正合併進 main → 刪掉 git tag → 在新 commit 上重打同名 tag |
| 要改程式，但已經有任何一樣東西發布 | ⛔ 不能重打。升版號、打新 tag |
| tag 推了，`release.yaml` 沒有觸發 | 檢查 tag 格式；或是一次推了超過 3 個，刪掉遠端 tag 後逐個重推 |
| `Chart.yaml version (X) != tag (Y)` | tag 要用該 chart 的 `version`，見 [Step 3](#step-3推-tag) |
| Trivy 報可修的 HIGH／CRITICAL | 升 base image、toolchain 或相依套件，不要用豁免過關。先在本機驗證（見下） |
| 發布步驟結束碼 2，寫著 `refused with the given credentials` | [手動發布](#手動發布) |

- 刪除遠端 tag 會讓它的 Release 退回 draft。重推後用 `gh release edit <tag> -R vencil/Dynamic-Alerting-Integrations --draft=false` 恢復，不要再建一份。
- `latest` 指向「最後一個成功發布的」，不是最高版號。發 backport 會把它移回舊版，要恢復就再發一次最高版號線的新版。
- 新 repository 第一次發布時，GHCR 匿名查詢回 401／403 是正常的，發布步驟會帶 token 再問一次。

在本機先確認映像過得了 Trivy（設定與 release 相同）：

```bash
bash scripts/ops/install_tool.sh trivy     # 裝 CI 同版
make trivy-scan-all                        # build 並掃描全部自建映像
```

### 候選 tag 刻意不清理

GHCR 以 digest 為單位刪除。成功的 release 裡，候選 tag 與正式 tag 是同一個 digest，刪候選等於刪掉已發布的映像。失敗留下的孤兒映像沒有任何 chart 或文件引用它。

出現下列任一情況時重新評估（owner 裁決），開票用獨立的排程 workflow 清理：

- 第一次有 release 被 Trivy 擋下而留下孤兒映像。
- 任一 package 累積 3 個孤兒 `candidate-*` 版本。量法：列出 `https://ghcr.io/v2/vencil/<image>/tags/list` 的 `candidate-` tag，扣掉與任一 `v*` tag 同 digest 的。

⛔ 清理條件必須是「這個版本**沒有任何** `v*` tag」。只看有沒有候選 tag 會刪到已發布的映像。

### 手動發布

由 owner 在本機執行，PAT 需要 `read:packages`／`write:packages`。先確認版號真的不存在，再用**失敗那次 run 掃描過的候選 digest** 發布，不要重 build。做完 re-run 失敗的 job，它會認出已發布並跳過。

```bash
docker login ghcr.io && helm registry login ghcr.io
export REGISTRY_USERNAME=<user> REGISTRY_PASSWORD=<PAT>
IMG=ghcr.io/vencil/<image>; VERSION=<x.y.z>; REVISION=<該 tag 的 commit sha>
DIGEST=$(docker buildx imagetools inspect "$IMG:candidate-<run_id>-<run_attempt>" --format '{{.Manifest.Digest}}')
python3 scripts/tools/dx/check_release_immutable.py image --ref "$IMG:v$VERSION" --revision "$REVISION"  # 必須印 ✅ publish
cosign sign --yes "$IMG@$DIGEST"                                     # 只有 da-tools、recipe-preview；版號用 toolchain/cosign.env 的
docker buildx imagetools create --tag "$IMG:latest" "$IMG@$DIGEST"   # latest 先
docker buildx imagetools create --tag "$IMG:v$VERSION" "$IMG@$DIGEST" # 版號最後
docker buildx imagetools inspect "$IMG:v$VERSION" --format '{{.Manifest.Digest}}'  # 必須等於 $DIGEST

# chart：用失敗那次 run 同一個 commit 重新 helm package 的 .tgz
python3 scripts/tools/dx/check_release_immutable.py chart --tgz .build/<chart>-<x.y.z>.tgz --registry oci://ghcr.io/vencil/charts  # 必須印 ✅ publish
helm push .build/<chart>-<x.y.z>.tgz oci://ghcr.io/vencil/charts
```

`<run_id>` 與 `<run_attempt>` 在失敗那次 run 的 Actions 頁面。本機簽章會走瀏覽器登入，簽章身分因此是 owner 而不是 workflow；客戶若用 workflow 身分驗章會失敗，要在 Release 內文註明。

## try-local 升版

元件映像升版後，[`try-local/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) 展示環境要跟上。

1. 把 `try-local/.env.example` 的 `PORTAL_TAG`、`TOOLS_TAG` 改成新版。升 `PORTAL_TAG` 時，一併檢查 `docker-compose.yaml` 裡為舊版 portal 保留的 `.monitoring` 網路別名還需不需要。
2. threshold-exporter 與 tenant-api 從原始碼 build，不必改 tag。
3. 起一次驗證（需要 `curl` 與 `jq`）：

   ```bash
   cd try-local && cp .env.example .env && docker compose up -d
   bash smoke.sh
   ```

### Nightly smoke 失敗排查

`try-local-smoke.yaml` 每天跑。連續 3 次以上失敗才會開追蹤 issue（標題開頭 `try-local nightly smoke failing for 3+ runs`）。用上面的指令在本機重現，再對照：

| 症狀 | 查什麼 |
|---|---|
| critical 告警沒觸發 | 先等約 3 分鐘；再看 `docker compose logs seed-metrics prometheus` |
| portal 的 `/me` 回 401 | tenant-api 啟動 log 應該有「DEV AUTH BYPASS ACTIVE」；沒有就是啟動旗標沒帶到 |
| 映像拉不到，或出現 `image is for linux/amd64` 警告 | 新版可能還沒發布完：`docker manifest inspect ghcr.io/vencil/<image>:v<VERSION>`，應同時有 amd64 與 arm64 |
| 告警原本有，後來消失 | pushgateway 的資料在記憶體，重啟就掉：`docker compose up -d seed-metrics` 重推 |
| 要清乾淨重來 | `make clean-local`；root 擁有的 `seed/conf.d/.git` 殘留時，用容器刪 |

## Stacked PR

一支 PR 疊在另一支上面（base 不是 main）時：

| 情況 | 做法 |
|---|---|
| 合併 parent 時刪掉它的分支，child PR 會被 GitHub **關閉且無法重開** | 先把 child 改到 main，再刪 parent 分支（見下） |
| child 上很多 CI 沒跑 | 只對 main 開的 PR 才跑的 workflow 會跳過它。parent 合併、child 改 base 到 main 後才會跑 |
| parent 以 squash 合併後，child 變成 `DIRTY`，CI 完全不觸發 | `git rebase origin/main && git push --force-with-lease` |
| rebase 時印 `skipped previously applied commit` | 正常，parent 的內容已在 main |

```bash
gh pr edit <child> --base main            # 先改 child 的 base
make squash-merge PR=<parent> MERGE=1
git push origin --delete <parent 分支>    # 最後才刪
```

child 已經被關掉時，用同一個分支重新開一支 PR，commit 不會丟。

## 只用 REST 查 CI

平常用 `gh pr checks <PR>`，或 `python3 scripts/tools/dx/diag_pr_ci.py <PR>`（一次列出失敗的 check 與錯誤行）。只有在 GraphQL 被擋、只剩 `gh api` REST 能用時（例如 Claude Code 雲端 session），才用下面這段：

```bash
R=repos/vencil/Dynamic-Alerting-Integrations; PR=<N>
SHA=$(gh api "$R/pulls/$PR" --jq .head.sha)
gh api "$R/commits/$SHA/check-runs?per_page=100" \
  --jq '.check_runs[] | select(.conclusion=="failure") | [.id, .name, .details_url] | @tsv'
gh api "$R/check-runs/<check_run_id>/annotations" --jq '.[] | [.path, .start_line, .message] | @tsv'
gh api "$R/actions/runs/<run_id>/jobs" --jq '.jobs[] | select(.conclusion=="failure") | .name, (.steps[] | select(.conclusion=="failure") | .name)'
```

- `<run_id>` 在 `details_url` 裡。
- `/actions/jobs/<id>/logs` 常回 403，改看 annotations；要完整 log 就從網頁下載。
- 一個 check 都沒有時，先看 PR 是不是 `DIRTY`（見 [Stacked PR](#stacked-pr)）。
