@AGENTS.md

# CLAUDE.md — Claude Code 專屬接線

> 共通背景（不可協商項、路由表、常用指令、品質閘門、專案概覽、開發環境）的正本是 [`AGENTS.md`](AGENTS.md)，由上面那行 `@AGENTS.md` 匯入。Claude Code 在 repo 有 `CLAUDE.md` 時不會自動讀 `AGENTS.md`，所以那行匯入**不能刪**（`test_claude_md_imports_agents_md` 釘住它）。
>
> 本檔只留只對 Claude Code 成立的東西。⛔ 與廠商無關的規範一律寫進 `AGENTS.md`，不要在這裡寫第二份。

## ⛔ 起手式：先確認閘門在不在

⛔ **不要假設 hook 跑過了。** 在**啟動時沒掛 repo、事後才 `add_repo` 進來的 web session** 裡（單 repo session 實測會正常載入；掛多個 repo 的未量），Claude Code 的 project root 是本 repo 的**上層**，於是它讀 `/home/user/.claude/settings.json`，本 repo 的 `.claude/settings.json` **整份不載入**——連同全部 PreToolUse／Stop guard（清單在 [`hook-vs-skill-coverage.md` §2](docs/internal/hook-vs-skill-coverage.md)）與 `permissions` 區塊（[#1719](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1719)）。

第一件事是量它，不是信它：

```bash
cat /tmp/vibe-session-start-hook.ran     # 沒有這個檔 = hook 沒跑
```

有 `RESULT=ok` ⇒ 閘門已就緒。**檔案不存在或 `RESULT=failed` ⇒ 手動跑一次**（`failed` 時先看括號裡的原因：`install_prepush_hook` 是 pre-push 安裝器沒裝成，原因在它的輸出裡；它拒絕的 hooks 狀態不先處理，重跑也會同樣失敗）：

```bash
CLAUDE_CODE_REMOTE=true CLAUDE_PROJECT_DIR="$PWD" bash .claude/hooks/session-start.sh
```

⚠️ **在那之前 `.git/hooks/` 可能沒有 pre-commit hook——commit 不受任何閘門保護**，且 `dev-rules #11` 的 `sed -i` 攔截也不存在。

**為什麼非跑不可**：remote session 每次都從全新 shallow clone 起，前一個 session 裝的東西不存活。而缺件的失敗方向**一律是靜默或誤導**，不是明顯的紅——沒有 `pre-commit` 則 `.git/hooks/` 裡沒有任何 commit 閘門（全新 clone 只有 git-lfs 的 pre-push）且無提示；shallow clone 無 tag 會讓 image-pin 檢查報「git tag 不 resolve」，讀起來像 pin 打錯；沒有 `pytest` 則整族測試 uncollectable，「沒有失敗」與「什麼都沒跑」無法區分。`session-start.sh` 補齊這些，版本一律取自 `requirements/ci-constraints.txt`（本 repo 的 SSOT）；helm 與 golangci-lint 則照 devcontainer 的釘版、node 照 devcontainer 的 major（session-start 釘該 major 的確切版號與 sha256）、hadolint、kube-linter、pint、promtool 照各自 lint wrapper（promtool 是 `install-promtool.sh`）的釘版，驗 sha256 後安裝（沒有 hadolint 時 `iac-sast-check` 會擋，`make pr-preflight` 寫不出 marker，[#3627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3627)；其餘三個見 [#3611](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3611)）。remote session 裡沒有 helm 時，helm 的 guard 測試（`test_helm_present_when_required`）會 **FAIL**，不再只是整批 skip（[#2955](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2955)）——看到這類紅，先查 marker，不是改測試。

⚠️ shallow clone 會讓 `tests/lint/` 的凍結量測 error，`git fetch --depth=1000 origin main` 後就過。

## Skill 體系

⛔ **SSOT 在 [`.agents/skills/`](.agents/skills/)，不是 `.claude/skills/`**（TRK-361）。後者是 `make agent-adapters` 的**生成物**——Claude Code 只認那個路徑所以必須存在，但改它會被 `gen-agent-adapters-check` 擋下、下次重生也會覆蓋。subagent 角色提示詞同理：SSOT 在 [`.agents/roles/`](.agents/roles/)，`.claude/agents/` 是生成物；角色 frontmatter 的 `tier`／`capability` 由生成器依 [`.agents/model-tiers.yaml`](.agents/model-tiers.yaml) 翻成 Claude 的 `model`／`tools`。

各 skill 的觸發時機見 `AGENTS.md` 的路由表；每支的完整內容在它自己的 `SKILL.md`，本檔不複述。

環境層 skills（`docx` / `pptx` / `xlsx` / `pdf` / `engineering:*` / `data:*` 等）**Claude 自主判斷使用**，不需逐次徵詢：判斷符合即讀 SKILL.md 執行（使用前單行說明用途）、可多 skill 串接；發現該裝沒裝的可主動搜尋並建議。

### Skill 優先級宣告（衝突仲裁；TRK-301）

多 skill 同時匹配時，本地 `vibe-*` 優先於環境層 generic，**僅限「Vibe 已有專屬流程」的範圍**：`vibe-workflow` > 環境層 session-bootstrap；`AGENTS.md` 不可協商項與 [`dev-rules.md`](docs/internal/dev-rules.md) > `engineering:code-review` 的 git / commit / branch / trailer 部分；`vibe-playbook-nav` > 跨 K8s / Helm / release / E2E 的 generic 指引。環境層 skill 仍負責其專業領域（`engineering:debug` 的 reproduce、`data:*` 的分析等），不在此範圍者照常自主使用。

## 記憶筆記的生命週期

Claude Code 的 memory 筆記記的是程式碼留不住的東西（owner 的裁決與理由、進行中的計畫）。一條工作線收尾（PR 合併、追蹤票關閉）時，把那條線的 project 筆記改成「已完成」並只留仍然有效的裁決；過期的進度與交接不要留著，下一個 session 會把它當現況讀。

## GitHub：Claude Code session 的通道差異

resolve review thread 有兩條路：MCP `pull_request_read(get_review_comments)` 取 thread 的 GraphQL node id → `resolve_review_thread`；或 REST `GET /repos/{o}/{r}/pulls/{n}/ccr/review_threads` 列出、`POST .../ccr/comments/{comment_id}/resolve`（`/unresolve` 同，可逆）。⛔ **原生 GraphQL 在走 GitHub 代理的 Claude Code session 被通道擋掉**，回的是端點指引而非權限錯誤 ⇒ 不是身分問題，換身分重試無意義。⚠️ **本機 CLI（直接用 `gh` 認證）正好相反**：`ccr/review_threads` 回 404，而 `gh api graphql` 的 `reviewThreads` 查詢與 `resolveReviewThread` mutation 都可用。⇒ 先看自己在哪一種 session，一條 404 或一條被擋都不代表 resolve 做不到。哪種身分量過、哪種沒量，見 [`review-bots.md` §2](docs/internal/agents/review-bots.md#2-resolve-review-thread)。
