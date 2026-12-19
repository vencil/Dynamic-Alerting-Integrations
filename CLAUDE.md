---
title: "CLAUDE.md — AI 開發上下文指引"
tags: [ai-agent, onboarding, internal]
audience: [ai-agent, maintainers]
version: v2.9.0
lang: zh
---

# CLAUDE.md — AI 開發上下文指引

> 這份是**路由表 + 不可協商項**。專案細節（架構、版本歷程、四層防線、工具清單）一律在被連結的檔案裡，**這裡刻意不複製**——複製出來的第二份必然先腐爛，而讀者無從得知讀到的是哪一份。
>
> 同理，本檔**不寫沒有機制在維持的計數**（有幾個 skill、幾個設計概念、幾條規範）。那種數字要嘛靠人一次次追、要嘛悄悄變錯，而知道「有東西在守、去哪裡跑它」才是有用的。
>
> ⛔ **反過來也成立：本檔裡凡是還留著的數字，都是有機制的，動它會弄紅閘門。** 目前只有兩個，各自在原地標註了守它的是誰。要判斷某個數字屬哪一類，別用 grep 找那個數字——機制是「算出來再比對」而不是把數字寫死。權威清單在 `bump_docs.py` 的 `_build_count_rules()`：
>
> ```bash
> make version-check   # 對帳（版號＋計數）；DEAD 規則會 fail-closed
> make sync-counts     # 計數漂了才跑：寫回與來源一致的數字
> ```
>
> ⚠️ 別直接跑 `bump_docs.py --sync-counts`：它要 da-read，乾淨樹上沒有 `.build/` 也沒設 `DA_READ_BINARY` 時會 exit 2（`da-read was not found`）。兩個 make 目標缺件時會先建（冷建約 3 分鐘，#3857）。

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

## ⛔ 不可協商

違反這幾條會燒掉至少一輪。每條都附機制理由，不是慣例偏好。

1. **回應語言** — 對人的輸出一律**繁體中文**（本則回應、PR / issue 留言、commit 訊息、`docs/**`）。⚠️ **repo 內工具印給 operator 的字串不在此列**，沿用該工具既有語言慣例（`scripts/tools/**` 目前為英文）；改既有字串時不得只翻被改到的那幾行。詳 [`dev-rules.md` §9c](docs/internal/dev-rules.md)。
2. **Commit trailer block** — trailer 行（`Refs:` / `Self-Review-Pass-2:` / `Co-authored-by:`）須為**最底部單一連續段落、全 `Key: value` 格式**。夾空行或無冒號的裸行會劈裂 block，git 丟棄其上各行，CI gate 因此紅。多項目 / 純文件 commit 依 [`dev-rules.md` §P1](docs/internal/dev-rules.md) 改在 body prose 列 ID，**不寫 `Resolves` 裸行**。⛔ `Self-Review-Pass-2` 這個字串是被釘住的：`test_the_enforced_trailer_key_is_named_in_both_always_on_files` 要求 CLAUDE.md 與 [`AGENTS.md`](AGENTS.md) **都**指名它，否則只讀可攜檔的 agent 永遠不會知道有這道閘門（TRK-377）。刪掉它會讓 Python Tests 轉紅。
3. **Worktree edit path** — 在 worktree 內編輯須 anchor worktree 路徑。main repo 同時 checked out，用 main-repo 路徑會**悄悄**落到 main。
4. **`git add` 括號 glob** — bash `[01]` 只配 `0`/`1` 不配 `2`。任何括號 glob 後必跑 `git diff --cached --stat` 驗 staged set。
5. **⛔ 宣稱要配證據區塊，沒有就不准宣稱** — 「測試過了」「lint 乾淨」「build 成功」「修好了」「CI 綠」每一句都是**主張**，同一則訊息裡要配一個證據區塊：以 `$ <指令>` 開頭的 fenced block，接該次實際輸出的節錄（≤ 8 行，不含 `$` 那行與 fence；含 rc 或 pass/fail 那行）。指令必須是**這一輪**跑過的：上一輪的結果不算、部分檢查不算、「應該會過」不算、agent 回報成功不算（自己看 diff）。沒跑就寫一行 `[未驗] <宣稱>`；跑不了的補一句擋住它的那件事，不寫辯解——**「量不到」與「量了沒事」必須可區分**。過程敘事（第一次怎麼錯、後來怎麼改）只進 commit body，不進回覆、PR body 與 CHANGELOG。判別語：讀者要拿這段做什麼？拍板 → 結論＋改變裁決的量測；重做或驗證 → 指令與輸出；不再重蹈 → commit／docstring／CHANGELOG。 ⚠️ 本 repo 燒過的具體形狀是**管線遮蔽 exit code**：`cmd | head; echo $?` 讀到的是 `head` 的 rc；要 rc 就別接管線。
6. **禁止直推 main** — 一律 branch → PR → owner 明示後 merge。pre-push hook 攔截（`scripts/ops/protect_main_push.sh` + `require_preflight_pass.sh`）。
7. **禁止對掛載路徑用 `sed -i`** — 會截斷缺少 EOF 換行的檔案。用 Read+Edit 或 pipe。
8. **Doc-as-Code** — 影響 API / schema / CLI 的變更須同步 changelog + `CLAUDE.md` + `README.md`。changelog 一律寫成 `changelog.d/` 片段檔：`CHANGELOG.md` 的 `[Unreleased]` 已凍結，往裡面新增條目會被 `changelog-format` 擋下（[#2102](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2102)；格式見 [`changelog.d/README.md`](changelog.d/README.md)）。
9. **Tenant-Agnostic** — 產品程式碼與規則禁止 hardcode tenant id（例如 `db-a`）。**路徑範圍**以 `check_hardcode_tenant.py` 的 `_DEFAULT_SCAN_ROOTS` 減去 `_is_excluded_path` 為準（hook 的 `files:` 只決定何時跑，兩者由 `TestScopeParity` 對齊）：promtool 測試輸入與其他測試資料不在此列。⚠️ hook 只抓 PromQL label selector 的 `=` 字面值；Go 預設值、CLI 範例字串等其他寫法同樣禁止，由 reviewer 把關。詳 [`dev-rules.md` §2](docs/internal/dev-rules.md)。

完整規範（受眾是 contributor／人）見 [`dev-rules.md`](docs/internal/dev-rules.md)。

⚠️ **跨 repo 的 AI 行為約束是另一份**：[`agent-rulebook.md`](docs/internal/agent-rulebook.md)（含路由表與仲裁）；正要寫下宣稱時的路由在 `verifying-claims` skill。⛔ 兩份刻意分開——不要把認識論紀律寫進 `dev-rules.md`。

## 往哪裡看

⛔ 先查這張表再開始，不要靠記憶重建規則。

| 情境 | 去哪 |
|---|---|
| session 起手 / FUSE 卡死 / docker exec 無輸出 / port-forward 殘留 | `vibe-workflow` skill |
| commit / push / refactor 前 | 上方不可協商項＋[`dev-rules.md`](docs/internal/dev-rules.md)；mkdocs strict 由 pre-push 守衛擋，提早看用 `make lint-docs-mkdocs` |
| 正要寫「通過／修好」、「沒有 X 涵蓋」、任何數字、宣稱買到偵測力、判 CI 綠燈、修 finding 前 | `verifying-claims` skill → [`agent-rulebook.md`](docs/internal/agent-rulebook.md) |
| K8s / docker / release / conf.d / benchmark / E2E 要看哪份 playbook | `vibe-playbook-nav` skill |
| multi-file PR、`Agent` 跑完後、spawn 長時 reviewer 前 | `vibe-subagent-review` skill |
| release 收尾 / 打 tag | `vibe-release` skill → [`github-release-playbook.md`](docs/internal/github-release-playbook.md) |
| 新 ADR / 新 component / epic 拆解 / 技術選型 | `vibe-brainstorm` skill |
| 寫或改 ADR 的文字（`docs/adr/**`：新篇、修訂、中英同步、讓它好讀） | `vibe-adr-writing` skill |
| 同一缺陷進入第 2 輪修正、或每修一輪就冒新洞 | `vibe-converge` skill |
| 新信任邊界 GA 前 / incident 後 / 季度深稽核 | `vibe-security-audit` skill |
| 架構概念、設計原理 | [`architecture-and-design.md`](docs/architecture-and-design.md)、spoke 在 [`docs/design/`](docs/design/) |
| 測試怎麼寫、注入 seam、`t.Parallel` 決策 | [`test-map.md`](docs/internal/test-map.md) |
| 公開文件在哪 | [`doc-map.md`](docs/internal/doc-map.md) |
| Python 工具在哪（CLI：`da-tools <cmd> --help`） | [`tool-map.md`](docs/internal/tool-map.md)；JSX 工具 SOT 在 [`tool-registry.yaml`](docs/assets/tool-registry.yaml) |
| Planning / Tracking ID（新項目一律 `TRK-<issue 號>`，不要看表取號） | [`planning-id-mapping.md`](docs/internal/planning-id-mapping.md)、[ADR-019](docs/adr/019-planning-ssot.md) |
| 本機起整套 stack | [`try-local/README.md`](try-local/README.md) |
| secret 洩漏處置（ASSUME COMPROMISE / ROTATE FIRST） | [`secret-leak-remediation-sop.md`](docs/internal/secret-leak-remediation-sop.md) |
| IaC lint baseline、Severity→Action、豁免列管 | [`iac-lint-baseline.md`](docs/internal/iac-lint-baseline.md) |
| 升級／對齊工具版本（Node、Python、trivy、helm、kubectl、kind、action…），本地與 CI 要同版 | [`toolchain-versions.md`](docs/internal/toolchain-versions.md)（SSOT 與消費端對照；守衛 `tests/shared/test_toolchain_pin_parity.py`） |
| 哪些事機械強制、哪些要 AI 自覺、哪裡漏接 | [`hook-vs-skill-coverage.md`](docs/internal/hook-vs-skill-coverage.md) |
| 版本歷程、in-flight 工作 | 已發布：[`CHANGELOG.md`](CHANGELOG.md)；還沒發布：[`changelog.d/`](changelog.d/README.md) 片段 |

⚠️ **測試注入 seam 的適用範圍是 `components/threshold-exporter/app/*_test.go`，不是全 repo 鐵則**。該範圍內鐵則是「metrics / logger / watch 這三者一律走 seam」，不等於全面禁止 global swap。**由 `t.Parallel()` 測試寫入的 process-global 必須用冪等 reset**，不能 save-then-restore（那是「最後一個 cleanup 贏」，會還原掉別的測試的寫入）；且 reset 只解決清理、**不提供隔離**——平行測試各自需要不同值時，全域本身就是錯的機制。完整對照表與決策樹見 test-map.md。

## Skill 體系

⛔ **SSOT 在 [`.agents/skills/`](.agents/skills/)，不是 `.claude/skills/`**（TRK-361）。後者是 `make agent-adapters` 的**生成物**——Claude Code 只認那個路徑所以必須存在，但改它會被 `gen-agent-adapters-check` 擋下、下次重生也會覆蓋。subagent 角色提示詞同理：SSOT 在 [`.agents/roles/`](.agents/roles/)，`.claude/agents/` 是生成物。

根目錄 [`AGENTS.md`](AGENTS.md)（AAIF 中性標準，Codex / Cursor / Copilot / Gemini CLI / Grok 原生讀）是**手寫散文**，刻意不複製規範內容；其中**只有 `BEGIN/END GENERATED SKILL INDEX` 之間**由 `.agents/skills/` 的 frontmatter 生成，其餘直接編輯即可。

各 skill 的觸發時機見上方路由表；每支的完整內容在它自己的 `SKILL.md`，本檔不複述。

環境層 skills（`docx` / `pptx` / `xlsx` / `pdf` / `engineering:*` / `data:*` 等）**Claude 自主判斷使用**，不需逐次徵詢：判斷符合即讀 SKILL.md 執行（使用前單行說明用途）、可多 skill 串接；發現該裝沒裝的可主動搜尋並建議。

### Skill 優先級宣告（衝突仲裁；TRK-301）

多 skill 同時匹配時，本地 `vibe-*` 優先於環境層 generic，**僅限「Vibe 已有專屬流程」的範圍**：`vibe-workflow` > 環境層 session-bootstrap；本檔不可協商項與 [`dev-rules.md`](docs/internal/dev-rules.md) > `engineering:code-review` 的 git / commit / branch / trailer 部分；`vibe-playbook-nav` > 跨 K8s / Helm / release / E2E 的 generic 指引。環境層 skill 仍負責其專業領域（`engineering:debug` 的 reproduce、`data:*` 的分析等），不在此範圍者照常自主使用。

## Pre-commit 品質閘門

140 auto-run + 6 manual-stage hooks，清單見 [`.pre-commit-config.yaml`](.pre-commit-config.yaml)。

⛔ 上面那組數字由 `bump_docs.py --sync-counts` 自動同步（入口是 `make sync-counts`）——**改寫這個句型會讓同步規則變 DEAD、`Version Consistency` 轉紅**（它 fail-closed 在「規則撈不到東西」而不是靜默放行）。要改句型請一併改 `_build_count_rules()` 的 `pattern`。

手動觸發：

```bash
pre-commit run --all-files                       # auto stage
pre-commit run --hook-stage manual --all-files   # manual stage（較重）
```

⚠️ **pre-push 守衛不在那份清單裡**（[#1689](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1689)）。擋直推 main／要求 preflight marker／mkdocs strict 由 [`prepush_dispatch.sh`](scripts/ops/prepush_dispatch.sh) 執行，安裝走 `bash scripts/ops/install_prepush_hook.sh`（冪等；全新 clone 上既有的 git-lfs hook 會被取代，`git lfs pre-push` 改由 dispatcher 執行；pre-commit 樣板與守衛複本也取代，其他既有的 pre-push hook 一律拒絕；`core.hooksPath` 有設或 hooks 目錄是 symlink 時拒絕安裝）。「守衛在不在 push 路徑上」由 `make pr-preflight` 的 `Local hooks` 列回答。

⛔ 它們**不能**放回 `.pre-commit-config.yaml`：pre-commit 會先讀走 git 的 stdin，而守衛只讀 stdin，經 pre-commit 跑的守衛什麼都看不到、一律放行。

## 專案概覽

**Multi-Tenant Dynamic Alerting 平台 (v2.9.0)** — config-driven、SHA-256 hot-reload、Directory Scanner。架構見 [`architecture-and-design.md`](docs/architecture-and-design.md)；**版本歷程一律以 [`CHANGELOG.md`](CHANGELOG.md) 為準、in-flight 工作以 [`changelog.d/`](changelog.d/README.md) 為準**，本檔不複述。

⛔ 上面那個版號**不是裝飾**：`_lib_versions.read_platform_version()` 以 `## 專案概覽` 標題為錨、抓 `Multi-Tenant Dynamic Alerting 平台 (vX.Y.Z)` 這個確切句型，`check_frontmatter_versions` / doc-map / tool-map / version-consistency 四處共用它。**改動這一行或這個標題名會讓那四支 lint 一起 rc 2**——要改版號請連同 release 流程一起改，不要順手重寫句型。

**語言策略（policy locked）**：**中文為主 SSOT + 英文為輔**（`foo.md` ZH / `foo.en.md` EN），**不執行 ZH→EN 遷移**。Phase 1 pilot 工具保留為 dormant option，不執行也不刪除。重新評估的觸發條件與完整評估依據見 [#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)（trigger 觸發時 reopen 取用）。

**Release** 分多條發布線，⛔ 清單以 [`release.yaml`](.github/workflows/release.yaml) 的 `on.push.tags` 為單一來源，另加只作 GitHub Release 錨點、不觸發 build 的平台 tag `v*`——本檔刻意不列舉也不計數。recipe-preview image 隨 `tools/v*` 一起建置（tenant-api chart 的容器 tag 跟隨 da-tools pin），沒有自己的線。完整步驟見 [`github-release-playbook.md`](docs/internal/github-release-playbook.md)。

## 開發環境

> **主路徑** Dev Container 做所有事（code / test / commit / push，優先 `make dc-*`）；**逃生門** FUSE 卡死時用 Windows 原生 git（`make win-commit` / `scripts/ops/win_git_escape.bat`）。目標：不讓任何 session 因 FUSE 卡死。

- **Dev Container**：`make dc-up` / `dc-test` / `dc-run CMD="..."`（或 `docker exec -w /workspaces/vibe-k8s-lab vibe-dev-container <cmd>`）。⚠️ raw `docker exec` 走的是 **root**（非 `remoteUser`）——依賴一律 system-wide 安裝以確保兩種身分皆可用。容器落後於 `devcontainer.json` 時 `make dc-run` 會失敗並提示 rebuild（`VIBE_SKIP_DC_DOCTOR=1` 可繞過）：dx-run 回 2，make 本身一律回 2，原碼看 make 印的 `Error N`（#3577）。
- **測試**：Python 測試直接跑；**Go 測試需 Dev Container**（`make dc-go-test`，用 `MOD=` / `PKG=` 縮小範圍，單 package 秒級）。掛載路徑的檔案清理要走 `docker exec ... rm -f`。
- **K8s MCP** 常 timeout → fallback `docker exec`；**Prometheus / Alertmanager** 走 `port-forward` + `localhost:9090/9093`。

必記的 Makefile 入口：

- `make squash-merge PR=<N> [MERGE=1]` — 合併 PR 的唯一路徑：從 PR 組出 squash 訊息、用同一支 commit 規則引擎驗過、釘 head sha 合併；落後 main 且兩邊改到同一個檔時拒絕，要先更新分支讓 CI 重跑（#4930）；繞過它合併的會被 main 上的 `Landed commit message` 抓到。
- `make pr-preflight` — ⛔ PR merge 前必跑，寫 `.git/.preflight-ok.<SHA>` marker（marker 綁 sha，commit 後要重跑）。剛證 hooks 綠可用 `make pr-preflight-quick`。
- `make pre-tag` — ⛔ 打 tag 前必跑（version-check + lint-docs + chart 預設傳給 exporter 的旗標其釘的映像認得 + 部署精靈釘的 chart 版本可發布 + `changelog.d/` 片段已組裝 + 未發布 draft advisory 檢查 + advisory patched 版號存在 + docker build hard gate；需 docker / trivy / gh）。
- `make lint-docs` — 一站式文件 lint。
- `make session-cleanup` — session 結束清理。
- `make api-docs` — 從 tenant-api swag 標註產生 OpenAPI spec（改 handler 標註或標註可達的 struct 後必跑，CI 有 drift check）。
- `make contract-test` — schemathesis 契約測試。
- `make platform-data` — 重新產生 Rule Pack 數據（含內嵌的租戶元資料，經 da-guard 讀；`DA_GUARD_BINARY` 未設就先建 `.build/da-guard`，`make lint-docs` 同）。
- `make portal-build` / `make test-portal` — portal JSX bundle 與 Vitest。
- `make win-commit MSG=_msg.txt FILES="a b"` — FUSE 卡死時的 hook-gated Windows commit（siblings：`fuse-commit` / `fuse-locks` / `recover-index`）。只在 WSL 真的執行 commit／push，其他環境只印指令；Windows host 沒有 make，直接用 `scripts/ops/win_git_escape.bat`（[#2248](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2248)）。
- `make configmap-assemble` — ⚠️ 這支是**客戶**跑的部署步驟，列在這裡只為了一件事：它對 `CONFDIR` 的**內建預設值**（repo 自帶的開發範例樹）**硬擋**，在 repo 內直接跑會非零退出。要麼帶 `CONFDIR=<你的樹>`，要麼明示 `ALLOW_SAMPLE_CONFDIR=1`。⛔ 其餘契約（exit code、檔名須是合法 ConfigMap key、扁平組裝、大小寫）**刻意不複製**在這裡——見 [`gitops-deployment.md`](docs/integration/gitops-deployment.md) §3。

### Agent 開的 PR：review 迴路上「看起來綠／看起來卡」的坑

⛔ 這些不是偶發，是**結構性**的。⚠️ 第 1 項取決於**本 session 以什麼身分在操作 GitHub**——看 PR 作者的 `user.type`，別假設。第 2、4 項與身分無關。第 3 項**只有 GraphQL 那半**與身分無關（通道限制），REST 寫入那半**只在 `User` 下量過、`Bot` 未知**；而且兩半的結論都取決於 session 類型（見該項末句）。

1. **CodeRabbit 對 `Bot` 作者的 PR 直接 `Review skipped — Bot user detected`；`User` 作者的會審。** 實據：[#1838](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1838)（`claude[bot]`）被跳過、[#1841](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1841)（`vencil`）審了。⇒ 看作者型別，不看你用哪個工具開 PR——同一個 `GH_TOKEN` 在不同 session 可能是不同身分。
2. **就算觸發過一次，後續 push 也不會自動再審**——[`.coderabbit.yaml`](.coderabbit.yaml) 設了 `auto_incremental_review: false`。⚠️ 連帶效果：PR 頁面的 **Merge Risk 橫幅停在被審過的那個 commit**，修完之後仍寫著舊 finding，容易被讀成現況。⛔ 而它可以比「舊」更糟：force-push／squash 之後，橫幅釘的那個 commit **可能已經不在分支上**（[#1830](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1830) 實測 `git merge-base --is-ancestor <橫幅 sha> HEAD` rc 1），照它讀等於讀一個分支上不存在的狀態。
3. **resolve review thread 可行，兩條路都實測過（`User` 身分；`Bot` 未量）**：MCP `pull_request_read(get_review_comments)` 取 thread 的 GraphQL node id → `resolve_review_thread`；或 REST `GET /repos/{o}/{r}/pulls/{n}/ccr/review_threads` 列出、`POST .../ccr/comments/{comment_id}/resolve`（`/unresolve` 同，可逆）。⛔ **原生 GraphQL 在 Claude Code session 被通道擋掉**，回的是端點指引而非權限錯誤 ⇒ 不是身分問題，換身分重試無意義。⚠️ **上面兩條路與那個通道限制，都只在走 GitHub 代理的 session 成立；本機 CLI（直接用 `gh` 認證）正好相反**——`ccr/review_threads` 回 404，而 `gh api graphql` 的 `reviewThreads` 查詢與 `resolveReviewThread` mutation 都可用（`User`，[#2099](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/2099)／[#2101](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/2101) 實測）。⇒ 先看自己在哪一種 session，一條 404 或一條被擋都不代表 resolve 做不到。
4. **「為什麼 blocked」讀得到**：`GET /branches/main/protection` 回 200，吐出完整的 branch protection 設定（required checks、conversation-resolution、linear-history 等欄位都在裡面）——`User` 身分實測 2026-09-20，`Bot` 未量。⛔ 先前這裡寫的「回 403、與身分無關」不成立，差異原因未查明 ⇒ **先打那支端點，不要預設只能做差分**。讀不到時的退路才是**差分**：比對前後兩個 head 的 check 名單＋結論，相同就代表不是 CI 造成的，再往 review / thread 方向找。

**Gemini 是手動叫的備援審查，不是第二個主審。** 設定在 [`.gemini/config.yaml`](.gemini/config.yaml)（開 PR 時不自動動作）與 [`.gemini/styleguide.md`](.gemini/styleguide.md)；CodeRabbit 被限額跳過、或 push 後要對最終版再看一次時，在 PR 留言 `/gemini review`。⛔ **只有出現 review 才算審過**：額度用完時 bot 會留 `You have reached your daily quota limit. Please wait up to 24 hours and I will start processing your requests again!`、檔案類型不支援時留 `Gemini is unable to generate a review for this pull request due to the file types involved not being currently supported.`——兩者都是「沒審」，不是「沒 finding」；什麼都沒回也一樣。這兩句官方文件都沒寫：前一句是別的 repo 在 2026-07 與 2026-11 實際收到的留言；後一句只出現在別的 repo 閘門設定的例子裡，沒看到實際的留言。本 repo 兩句都還沒碰過，撞到一次就核對、補進這裡。官方文件另寫明它不對 `.github/workflows/` 產生建議。⚠️ App 是 Google Cloud 企業版（要綁帳單的 GCP 專案；個人免費版已無安裝入口）。[#4806](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/4806) 實測（`User` 作者、草稿 PR）：留言後約 1 分鐘回 review，行內留言用繁中、總評仍是英文。對 `Bot` 作者的 PR 會不會審**未量**；別拿 CodeRabbit 的行為（第 1 項）去推。

⚠️ 兩個容易誤讀的讀數：權威訊號是 `mergeable_state`，而 `mergeable_state: unstable` 的意思是 required checks 都過了、只有非必要的 check 紅，**可以 merge**。另一個是 combined-status（`GET /commits/<sha>/status`）：本 repo 的 CI 走 check-runs，`.github/workflows/` 裡沒有任何一支提到 `statuses:`（grep 零命中），所以它**常常**回空 `contexts`。⛔ 但先前這裡寫的「**一律**回 `state: pending` 且 `contexts` 為空」不成立——第三方 App 仍會寫 legacy status：[#1830](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1830) 兩個 head 上實測皆回 `state: success` + 一筆 `context: CodeRabbit`。⇒ 空集合**不能**拿來判斷「還有東西沒跑完」，非空也**不代表** CI 有結論；兩個方向都要回頭看 `mergeable_state` 與 check-runs。

⚠️ 編輯 PR body 只會重觸發**自己在 `on.pull_request.types` 宣告了 `edited` 的那些 workflow**，不是全部。[#1830](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1830) 實測：`commitlint` / `planning-status-sync` / `self-review-pass2` 三支重跑（後者自 #4224 A6 併入 `commitlint`），**主 `CI` 沒有**（`ci.yml` 沒寫 `types:`，預設值不含 `edited`）。⇒ 別預設改 body 就是一輪完整 CI。

⛔ 而「哪些 workflow 吃 `edited`」**不能用 grep 問**：`grep -l 'edited' .github/workflows/*` 會撈到 `ci.yml`，而它的命中**全在英文註解裡**（`a matrix edited to match one side` 之類），沒有一個是 trigger。要問就解析 YAML 的 `on.pull_request.types`（解析失敗要當成量不到、列出來，不可靜默跳過）——這條本身就是本檔反覆在講的那個形狀的活例：**述詞比對的是字串，而問題問的是結構。**
