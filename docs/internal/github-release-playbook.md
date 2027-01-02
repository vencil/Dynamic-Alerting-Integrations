---
title: "GitHub Release 操作手冊"
tags: [documentation]
audience: [all]
verified-at: 2026-06-09
lang: zh
---
# GitHub Release 操作手冊

給發版的維護者與 AI agent。為什麼是這樣的流程見 [ADR-505](../adr/505-releases-are-published-from-main-behind-one-approval.md)，版號規則見 [ADR-504](../adr/504-releases-share-one-date-version-that-is-stamped-at-build-time.md)。

發版就是兩個動作：在 main 上按一次 **Run workflow**，等它跑完後核准一次。版號、tag、映像、chart、GitHub Release 全部由 `release.yaml` 產生。

⛔ **不要自己推 tag、不要自己建 Release、不要手動推映像或 chart。** 那樣的內容沒有正確的簽章，驗證會失敗。

| 我要做什麼 | 看哪裡 |
|---|---|
| 第一次發版前設定 repo | [第一次發版前](#第一次發版前) |
| 發一版 | [發版](#發版) |
| 只想確認現在發得出去 | [演練](#演練) |
| 流程失敗了 | [失敗了怎麼辦](#失敗了怎麼辦) |
| 發版後更新 try-local | [try-local 升版](#try-local-升版) |
| 開了一串互相依賴的 PR | [Stacked PR](#stacked-pr) |
| `gh pr checks` 不能用，要查 CI 為什麼紅 | [只用 REST 查 CI](#只用-rest-查-ci) |

## 第一次發版前

由 owner 在 GitHub 上設定，各做一次：

1. **Settings → Environments → New environment**，名稱 `release`：
   - 勾 Required reviewers，加自己。只有一位維護者時不要勾 Prevent self-review，否則沒有人能核准。
   - Deployment branches and tags 選 Selected，只加 `main`。
2. **Settings → General → Releases**：開啟 immutable releases。發布後的檔案與 tag 就不能再改。
3. 手動跑一次[演練](#演練)。第一次會停在 `Package charts`，因為新的映像套件在 ghcr.io 預設是私有的：到 <https://github.com/vencil?tab=packages> 把沒公開的映像改成 public（目前已知 `recipe-preview` 匿名讀不到），再重跑失敗的 job。

`release.yaml` 每次都會檢查第 1 項，沒設好就不發布。

第一次正式發布後，chart 套件也可能是私有的；`Publish` 的 log 會列出匿名讀不到的名稱，一樣改成 public。

## 發版

1. 確認這一版要的變更都已合併，而且 main 最新 commit 的 CI 全綠。

   效能數字不必每版重新量測。[`rule-scale-bench.json`](../assets/rule-scale-bench.json) 的 `measured_on` 之後，規則包的規則數或租戶告警的運算式有變，或 exporter 的效能有明顯變化，才照[規則評估成本](benchmark-playbook.md#規則評估成本make-bench-rule-scale)重新量測，一輪約 8.5～10.5 小時。設定載入與端到端延遲取 CI 的結果，見[更新對外文件的數字](benchmark-playbook.md#更新對外文件的數字)。
   有大方向可講的版本（或預覽的不相容變更只剩標題，就是太多了），先開 PR 在 `CHANGELOG.md` 加一段 `## v<版號>`：這一版的重點、升級前要做的事，最多一到兩頁，寫法見[版本段落](commit-convention.md#release-sections-in-changelogmd)。它會成為發布說明的開頭。以修正為主的小版本可以不寫。跨月後版號會變，段落標題要跟著改，否則 `Plan` 會停。預覽：

   ```bash
   python3 scripts/tools/dx/release_notes.py --version <版號> --out .build/notes
   ```
2. **Actions → Release → Run workflow**，分支選 `main`，不勾 rehearsal。
3. `Plan` 會先檢查，任一項不過就停，並一次列出全部原因：

   | 它說 | 做什麼 |
   |---|---|
   | environment `release` … | 照[第一次發版前](#第一次發版前)設定 |
   | main has moved on … | 這次執行的 commit 已經不是 main 最新的。對舊的執行按 Re-run all jobs 也會這樣。重新 Run workflow |
   | check `…` on `<commit>`: … | 那個 CI 檢查還沒跑完或失敗。等它綠了再重新啟動 |
   | … still carry an image-caveat marker | 文件裡「已發布的映像還沒有這個行為」的註記，發了新版就全部不成立。開 PR 把註記與它標的那句話一起拿掉 |

4. 其餘階段約需一小時，全部通過後會停在 `Publish` 等核准。核准前看兩件事（連結在該次執行的摘要頁）：
   - **還沒公開的資安公告**：這一版有沒有修好其中哪一則。CI 的權杖看不到草稿，只能由人看。
   - **不相容的變更**：摘要頁顯示的就是發布說明的開頭；要動手的地方都要說得清楚怎麼改。全部變更在該次執行的 `notes` 附件。要改就 Reject，改片段或 `CHANGELOG.md` 那一段後重新啟動。
5. 按 **Review deployments → Approve**。`Publish` 完成後，Release 頁面、tag 與文件站會自己更新。
6. 發布後：
   - 這一版修好的資安公告：填上修正版號再公開。`make advisory-patched-check` 會檢查版號存在。只從 git 安裝的 chart 沒有版號，寫修法的 commit。
   - Release 說明是程式組好的，不用再寫；要補充可以再編輯，檔案不行。
   - 跑 `make changelog-tidy` 並開 PR：刪掉這一版已收錄的片段（全文在附檔 `CHANGES.md`），把 `CHANGELOG.md` 那一段的連結固定到這一版。刪的檔多時單獨一支 PR。
   - 照下面[確認發布的內容](#確認發布的內容)抽查一個檔案。
   - 起一次 [try-local](#try-local-升版)。
   - 第一次發布的 chart：從 `scripts/tools/lint/check_chart_pull_surface.py` 的 `UNRELEASED` 拿掉。
   - 從 git 安裝的 chart 若在等這一版的映像（例如 `helm/vector` 的 `logProjection.generator.image.tag`），開 PR 換成新版號。
   - 找出等這次發版的 issue（搜尋 `is:open 發版`，再看 milestone），逐項量過才關；做完的 milestone 關掉。
   - 看效能的參考版本（`.github/bench-reference.yaml`）要不要換成這一版：沒結案的退化先歸因，再開單獨的 PR，規則在 [benchmark 手冊](benchmark-playbook.md)。

### 確認發布的內容

```bash
gh release view v<版號> -R vencil/Dynamic-Alerting-Integrations
make verify-release TAG=v<版號> ARTEFACT=da-parser-linux-amd64.tar.gz
helm show chart oci://ghcr.io/vencil/charts/threshold-exporter --version <版號>
```

## 演練

同一條流程，做到「每個 chart 都裝得起來」就結束，不簽章、不發布，也不需要核准。每週日 03:23（台北時間）自動跑一次，失敗會開追蹤票；手動跑就在 Run workflow 時勾 rehearsal。

演練時 `Plan` 發現的問題只列成警告、不會停，所以隨時都能跑。

## 失敗了怎麼辦

核准之前失敗，外面看不到任何東西，修好再跑就好。

| 情況 | 做法 |
|---|---|
| 網路中斷之類的暫時性失敗 | **Re-run failed jobs**。在 `Publish` 也一樣：已經寫好的會被認出來 |
| 要改程式才會好 | 先把還在等核准的舊執行 Reject 或 Cancel（同時只能有一個執行，舊的不結束，新的會一直排隊），合併修正，再重新 Run workflow。做到一半的號碼會自動跳過，不要去補它 |
| `Publish` 說 `.github/workflows` 在 main 上改過了 | GitHub 不准流程的權杖替 workflow 檔與 main 不同的 commit 建 Release。重新 Run workflow；從啟動到核准之間先不要合併動到 workflow 的 PR |
| `Build …` 停在掃描 | 映像有可修的 HIGH／CRITICAL 漏洞。升 base image、工具鏈或相依套件，見 [CVE 處理 Runbook](security-audit-runbook.md) |
| `Package charts` 說某個映像拉不到 | 套件是私有的（見[第一次發版前](#第一次發版前)），或 chart 預設用到的第三方映像不存在 |
| `Install the charts on kind` 失敗 | log 最後有每個 Pod 的狀態與事件；chart 照預設值裝不起來，是要修的缺陷 |
| `Publish` 說簽章不成 | 見 [Release Signing Runbook](release-signing-runbook.md#失敗與修法) |
| `Publish` 說某個名稱已經有**別的內容** | 如果是發布到一半後重跑了建置，新建的內容本來就不同：重新 Run workflow 用下一個號碼。否則就是有人在流程之外寫過 registry，先查是誰寫的，不要覆蓋 |
| 發布後才發現有問題 | 修好再發一版。發布過的版號不能重用，也不要刪除；要勸退使用者就編輯該版的 Release 說明 |

在本機先確認映像過得了掃描（設定與發布流程相同，需要 docker）：

```bash
bash scripts/ops/install_tool.sh trivy     # 裝 CI 同版
make trivy-scan-all                        # build 並掃描全部自建映像
```

### 候選 tag 刻意不清理

每次執行（含演練）都會在 registry 留下 `candidate-<run_id>-<run_attempt>` tag。GHCR 以 digest 為單位刪除，而發布成功時候選 tag 與正式 tag 是同一個 digest，刪候選等於刪掉已發布的映像。

⛔ 日後若要清理，條件必須是「這個版本**沒有任何** `v*` tag」，不能只看有沒有候選 tag。

## try-local 升版

[`try-local/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) 的平台元件從原始碼 build，沒有 tag 要改。發版後起一次驗證（需要 `curl` 與 `jq`）：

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
