---
title: "審查 bot 與 PR 迴路：GitHub 行為事實表"
tags: [internal, ai-tooling, github, review]
audience: [ai-agent, maintainers]
lang: zh
---

# 審查 bot 與 PR 迴路：GitHub 行為事實表

agent 開 PR、等審查、判斷能不能合併時查這頁。CodeRabbit、Gemini、GitHub 的實測行為只寫在這裡，`AGENTS.md` 只連過來。

| 我遇到 | 看哪節 |
|---|---|
| CodeRabbit 沒審、只審一次、橫幅停在舊 finding | [1](#1-coderabbit) |
| 要 resolve review thread，端點回 404 或被擋 | [2](#2-resolve-review-thread) |
| PR 顯示 blocked | [3](#3-為什麼-blockedbranch-protection-端點)、[5](#5-讀數mergeable_state-與-combined-status) |
| 要另一份審查 | [4](#4-gemini-備援審查) |
| 改了 PR body，會不會重跑 CI | [6](#6-編輯-pr-body-會重跑哪些-workflow) |
| PR 上的 `Independent review` 狀態是什麼 | [9](#9-獨立審查狀態) |
| PR 上的 `CodeRabbit queue` 狀態、要不要等 CodeRabbit | [10](#10-coderabbit-排隊) |
| 要改審查準則 | [7](#7-審查準則放哪裡) |
| 某家 agent 讀不讀 `AGENTS.md` | [8](#8-各家-agent-讀哪個指示檔) |

每條事實標「最後核對：日期（身分）」與證據。身分是核對當下操作 GitHub 的 `user.type`（`User`／`Bot`）；標「未量」的就是沒量過，不要推論。外部服務的行為會變：用之前先重量，量到不同就改這裡。

⚠️ 取決於**本 session 以什麼身分操作 GitHub**——看 PR 作者的 `user.type`，別假設。同一個 `GH_TOKEN` 在不同 session 可能是不同身分。

## 1. CodeRabbit

| 事實 | 最後核對 | 證據 |
|---|---|---|
| 對 `Bot` 作者的 PR 直接留 `Review skipped — Bot user detected`；`User` 作者的會審 | 2026（`claude[bot]` 與 `User` 各一） | [#1838](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1838) 被跳過、[#1841](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1841) 有審 |
| 不自動審，由排隊程式叫（第 10 節）；審過一次後，後續 push 也不自動再審（[`.coderabbit.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.coderabbit.yaml) 設 `enabled: false`、`auto_incremental_review: false`） | 設定檔現況 | `.coderabbit.yaml` |
| 每次審查有檔數上限，本 repo 是 **100 檔**：超過時整支 PR 不審，只留 `Review skipped — Too many files!`（「239 files, which is 139 over the limit of 100」）。官方文件寫 OSS 方案依專案為 100–300 檔、另有付費的隨選審查（上限 500 檔） | 2026-12-20（`User`，實跑） | [#5061](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/5061) 的 CodeRabbit 留言；[Plans](https://docs.coderabbit.ai/management/plans) 的 Files/review 欄 |
| 免費額度用完時整支不審，也不會補審，只留 `Review limit reached`。2026-12-26～2027-01-02 合併的 196 支 PR 裡有 106 支是這樣 | 2027-01-02（`User`） | [#4827](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4827) |
| PR 頁面的 **Merge Risk 橫幅停在被審過的那個 commit**，修完仍寫舊 finding。force-push／squash 後該 commit 可能已不在分支上 | 2026（`User`） | [#1830](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1830)：`git merge-base --is-ancestor <橫幅 sha> HEAD` rc 1 |

⇒ 判斷方式：看作者型別，不看你用哪個工具開 PR；橫幅讀成「被審當時」的狀態，不是現況。agent 開的 PR 預設不超過 100 檔（本 repo 實測的上限），更大的改動拆成多支；必須超過時（例如一次性的機械改名），改在 PR 留言 `/gemini review`（第 4 節）。

## 2. Resolve review thread

走哪條路取決於 session 類型，兩類**正好相反**：

- **走 GitHub 代理的 session**（`User`；`Bot` 未量）：MCP `pull_request_read(get_review_comments)` 取 thread 的 GraphQL node id → `resolve_review_thread`；或 REST `GET /repos/{o}/{r}/pulls/{n}/ccr/review_threads` 列出、`POST .../ccr/comments/{comment_id}/resolve`（`/unresolve` 同，可逆）。原生 GraphQL 被通道擋掉，回的是端點指引而非權限錯誤——不是身分問題，換身分重試無意義。
- **本機 CLI（直接用 `gh` 認證）**（`User`）：`ccr/review_threads` 回 404；`gh api graphql` 的 `reviewThreads` 查詢與 `resolveReviewThread` mutation 可用。證據：[#2099](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/2099)、[#2101](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/2101)。

一條 404 或一條被擋，都不代表 resolve 做不到；先看自己在哪一種 session。

## 3. 「為什麼 blocked」：branch protection 端點

`GET /branches/main/protection` 回 200，吐出完整設定（required checks、conversation-resolution、linear-history 等）。最後核對：2026-09-20（`User`）；`Bot` 未量。**先打這支端點，不要預設讀不到。** 讀不到時才做差分：比對前後兩個 head 的 check 名單與結論，相同就代表不是 CI 造成的，再往 review／thread 方向找。

## 4. Gemini 備援審查

Gemini 是**備援**，不是第二個主審：排隊等不到 CodeRabbit 時由程式叫一次（第 10 節），其他時候手動叫。設定在 [`.gemini/config.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.gemini/config.yaml)（開 PR 時不自動動作）與 `.gemini/styleguide.md`。push 後要對最終版再看一次時，在 PR 留言 `/gemini review`。

⛔ **只有出現 review 才算審過。** 以下兩句與「什麼都沒回」都是「沒審」，不是「沒 finding」：

| bot 留言 | 來源與核對狀態 |
|---|---|
| `You have reached your daily quota limit. Please wait up to 24 hours and I will start processing your requests again!` | 官方文件沒寫。本 repo 2026-12-26～2027-01-02 收到 4 次（`User`） |
| `Gemini is unable to generate a review for this pull request due to the file types involved not being currently supported.` | 只出現在別的 repo 閘門設定的例子，沒看到實際留言。本 repo 未碰過 |

本 repo 撞到第二句時核對並補進這裡。官方文件另寫明它不對 `.github/workflows/` 產生建議。

- App 是 Google Cloud 企業版（要綁帳單的 GCP 專案；個人免費版已無安裝入口），靠免費試用運作，約 2027-03 中旬到期。到期時移除 App 與 `.gemini/` 裡它的設定，不換付費帳戶（[#4827](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4827)）。
- 它的意見約 44% 被拒（同上期間 114 則；降噪前 46%），多半因為只看得到 diff。逐則驗過再處理。
- 最後核對：2026（`User` 作者、草稿 PR），證據 [#4806](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/4806)：留言後約 1 分鐘回 review，行內留言用繁中、總評仍是英文。
- 對 `Bot` 作者的 PR 會不會審：**未量**。別拿 CodeRabbit 的行為（第 1 節）去推。

## 5. 讀數：`mergeable_state` 與 combined-status

- 權威訊號是 `mergeable_state`。`unstable` 的意思是 required checks 都過了、只有非必要的 check 紅，**可以 merge**。
- combined-status（`GET /commits/<sha>/status`）：本 repo 的 CI 走 check-runs，`.github/workflows/` 沒有任何一支提到 `statuses:`，所以它**常常**回空 `contexts`。但第三方 App 仍會寫 legacy status：[#1830](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1830) 兩個 head 上皆回 `state: success` + 一筆 `context: CodeRabbit`（2026，`User`）。
- ⇒ 空集合**不能**拿來判斷「還有東西沒跑完」，非空也**不代表** CI 有結論；兩個方向都要回頭看 `mergeable_state` 與 check-runs。

## 6. 編輯 PR body 會重跑哪些 workflow

只重觸發**自己在 `on.pull_request.types` 宣告了 `edited` 的 workflow**，不是全部。[#1830](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1830) 實測（2026，`User`）：`commitlint` 重跑，主 `CI` 沒有（`ci.yml` 沒寫 `types:`，預設值不含 `edited`）。⇒ 別預設改 body 就是一輪完整 CI。

⛔ 要問「哪些 workflow 吃 `edited`」**不能用 grep**：`grep -l 'edited' .github/workflows/*` 會撈到 `ci.yml`，命中全在英文註解裡，沒有一個是 trigger。解析 YAML 的 `on.pull_request.types`；解析失敗要當成量不到、列出來，不可靜默跳過。述詞比對的是字串，而問題問的是結構。

## 7. 審查準則放哪裡

正本是根目錄的 [`REVIEW.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/REVIEW.md)。

| 誰 | 怎麼讀到 |
|---|---|
| CodeRabbit | 官方文件寫它預設自動讀 `**/REVIEW.md` 與 `**/AGENTS.md`（[Code guidelines](https://docs.coderabbit.ai/knowledge-base/code-guidelines)）。**未實跑驗證**：合併後的第一支 PR 看它有沒有引用 |
| Claude 的 `/code-review` | 官方文件寫它讀 origin 預設分支上的 `REVIEW.md`（[Code Review](https://code.claude.com/docs/en/code-review)），所以改準則的 PR 自己吃不到新版 |
| 獨立審查的子代理 | 派審時給它路徑 |
| Gemini GitHub App | 只讀 `.gemini/styleguide.md`，所以那裡留有複本；`tests/dx/test_review_bot_instructions.py` 比對共用的三節，App 移除時一起刪 |

生成物（`.claude/skills`、`.claude/agents`、`.cursor/skills/vibe-paths-*`、`.github/instructions/vibe-paths-*`）不該被 Gemini 審；`.gemini/config.yaml` 的 `ignore_patterns` 須涵蓋生成器的每個輸出根，同一支測試守它。

## 8. 各家 agent 讀哪個指示檔

最後核對：2026-12-19，官方文件（見證據）；未實跑各家工具。

| 工具 | 讀什麼 | 證據 |
|---|---|---|
| Gemini CLI | 預設只讀 `GEMINI.md`；要讀 `AGENTS.md` 須在 `settings.json` 設 `context.fileName`（可為陣列，如 `["AGENTS.md", "GEMINI.md"]`） | [gemini-md.md](https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/gemini-md.md) |
| Copilot coding agent（文件現稱 cloud agent） | `.github/copilot-instructions.md`、`.github/instructions/*.instructions.md`，以及目錄樹中最近的 `AGENTS.md`（也可用根目錄單一 `CLAUDE.md` 或 `GEMINI.md`） | [GitHub Docs：repository instructions](https://docs.github.com/en/copilot/how-tos/configure-custom-instructions/add-repository-instructions) |
| Copilot code review | `.github/copilot-instructions.md` 與 `.github/instructions/*.instructions.md`；同頁寫審 PR 時從 head branch 讀 repository custom instructions、agent instructions 與 agent skills，但**沒有逐檔列出** code review 讀不讀 `AGENTS.md` | 同上 |

⚠️ ⇒ Gemini CLI 預設不讀 `AGENTS.md`；本 repo 以 `.gemini/settings.json` 設 `context.fileName: ["AGENTS.md", "GEMINI.md"]`，讓它在本 repo 讀 `AGENTS.md`（保留 `GEMINI.md` 是為了不擋使用者自己放的檔），`test_gemini_cli_reads_agents_md` 釘住這一項。`.gemini/` 同時是 Gemini Code Assist GitHub App 的設定目錄：它的[官方文件](https://docs.cloud.google.com/gemini/docs/code-review/customize-repo-review)只列 `config.yaml` 與 `styleguide.md`，沒有提到 `settings.json`。兩者實際互不干擾、以及 CLI 確實載入這份設定，**都未實跑驗證**（僅依官方文件）。

## 9. 獨立審查狀態

每支 PR 有一個 `Independent review` 狀態，由 `.github/workflows/independent-review.yaml` 執行 `scripts/tools/dx/independent_review.py` 寫上。哪些改動要審、審過的紀錄怎麼寫，以那支腳本的說明為準。

- **紅燈不擋合併**：它不在 `.github/required-checks.yaml`，GitHub 的合併鈕照常可按；`make squash-merge` 在只有它是紅燈時印出提醒後照樣合併。要改成擋合併，由 owner 決定。
- 審過之後只併入 main、改文件或測試，狀態不變（疊在別支 PR 上、而那支已 squash 進 main 時例外，會要求補審）；在要審的路徑又改了夠多才會轉紅，只需補審那些部分。
- 審查紀錄是 PR 留言裡的一行，只認對本 repo 有權限的人留的。它防忘記，不防造假。
- fork 的 PR 開啟時寫不了狀態（token 唯讀），要等第一則審查留言才會出現。

## 10. CodeRabbit 排隊

CodeRabbit 不自動審，由 `.github/workflows/coderabbit-queue.yaml` 執行 `scripts/tools/dx/coderabbit_queue.py`，依序一次叫一支。先後與等待上限以那支腳本的說明為準。

- **不要自己留言 `@coderabbitai review`**：會插隊用掉別支 PR 的額度，也算進那支 PR 的次數。
- 看 PR 上的 `CodeRabbit queue` 狀態：`pending` 是重要的 PR 還在等，`make squash-merge` 會拒絕合併；綠燈不代表審過，要看說明文字。
- 過了說明文字裡的時間還是 `pending`：手動啟動 `CodeRabbit queue` workflow，它會重新判斷。這個 repo 的排程常晚幾個小時，平常是靠別的 workflow 結束來觸發。
- 要調整單一 PR：加標籤 `coderabbit: first` 排到重要的那一組，`coderabbit: skip` 不排隊、立刻可合併（在 PR 寫下理由）。
- 它不在 `.github/required-checks.yaml`，GitHub 的合併鈕照常可按。
- PR 開了一陣子才 push 進重要的檔案，等待時間仍從開 PR 起算；需要完整等待時加 `coderabbit: first`，會重新起算。
- 2026-12-28～2027-01-02 的 100 支 PR 裡，重要的有 28 支被限額而沒審到，同期 60 次審查有 15 次用在影響小的 PR。
