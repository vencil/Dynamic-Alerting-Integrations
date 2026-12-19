# AGENTS.md — 跨 AI agent 的專案指引（共通背景正本）

> 本檔是 [AGENTS.md 開放標準](https://agents.md/)（Linux Foundation AAIF）的實作。各家 agent 是否預設讀它不一樣（例如 Gemini CLI 預設只讀 `GEMINI.md`，要在 `settings.json` 設 `context.fileName` 才讀本檔），逐家的實測與設定見 `docs/internal/review-bots.md` §8。
>
> **本檔是所有 agent 共通背景的正本**：不可協商項、路由表、常用指令、品質閘門、專案概覽、開發環境都只寫在這裡。Claude Code 在 repo 有 `CLAUDE.md` 時**不會**自動讀本檔、沒有時才讀，所以 [`CLAUDE.md`](CLAUDE.md) 以一行 `@AGENTS.md` 匯入本檔，自己只留 Claude Code 專屬的接線（session 起手的 hook 檢查、skill 載入與仲裁）。
>
> 被連結的檔案內容（架構、版本歷程、四層防線、工具清單）**刻意不複製**——複製出來的第二份必然先腐爛，而讀者無從得知讀到的是哪一份。同理，本檔**不寫沒有機制在維持的計數**。
>
> ⛔ **反過來也成立：本檔裡凡是還留著的數字，都是有機制的，動它會弄紅閘門。** 各自在原地標註了守它的是誰。要判斷某個數字屬哪一類，別用 grep 找那個數字——機制是「算出來再比對」而不是把數字寫死。權威清單在 `bump_docs.py` 的 `_build_count_rules()`：
>
> ```bash
> make version-check   # 對帳（版號＋計數）；DEAD 規則會 fail-closed
> make sync-counts     # 計數漂了才跑：寫回與來源一致的數字
> ```
>
> ⚠️ 別直接跑 `bump_docs.py --sync-counts`：它要 da-read，乾淨樹上沒有 `.build/` 也沒設 `DA_READ_BINARY` 時會 exit 2（`da-read was not found`）。兩個 make 目標缺件時會先建（冷建約 3 分鐘，#3857）。

## ⛔ 不可協商

違反這幾條會燒掉至少一輪。每條都附機制理由，不是慣例偏好。文件之間引用時用行首的穩定 ID（例如 `NN-evidence`），不要用編號。

- **NN-lang**｜**回應語言** — 對人的輸出一律**繁體中文**（回應、PR / issue 留言、commit 訊息、`docs/**`）。⚠️ **repo 內工具印給 operator 的字串不在此列**，沿用該工具既有語言慣例（`scripts/tools/**` 目前為英文）；改既有字串時不得只翻被改到的那幾行。詳 [`dev-rules.md` §9c](docs/internal/dev-rules.md)。
- **NN-trailer**｜**Commit trailer block** — trailer 行（`Refs:` / `Resolves:` / `Self-Review-Pass-2:` / `Co-authored-by:`）須為**最底部單一連續段落、全 `Key: value` 格式**。夾空行或無冒號的裸行（例如 `Resolves TRK-205`）會劈裂 block，git 丟棄其上各行，CI gate 因此紅。`Resolves:` 只在修**舊編號**追蹤項時必寫；新式 `TRK-<issue 號>` 有 `Refs: #<issue 號>` 就夠；多項目／純文件 commit 改在 body prose 列 ID——規則全文在 [`dev-rules.md` §P1](docs/internal/dev-rules.md)。⛔ `Self-Review-Pass-2` 這個字串是被釘住的：`pr_preflight.py` 強制它，`test_the_enforced_trailer_key_is_named_in_the_always_on_file` 要求本檔指名它，否則只讀本檔的 agent 永遠不會知道有這道閘門（TRK-377）。刪掉它會讓 Python Tests 轉紅。
- **NN-worktree**｜**Worktree edit path** — 在 worktree 內編輯須 anchor worktree 路徑。main repo 同時 checked out，用 main-repo 路徑會**悄悄**落到 main。
- **NN-glob**｜**`git add` 括號 glob** — bash `[01]` 只配 `0`/`1` 不配 `2`。任何括號 glob 後必跑 `git diff --cached --stat` 驗 staged set。
- **NN-evidence**｜**⛔ 宣稱要配證據區塊，沒有就不准宣稱** — 「測試過了」「lint 乾淨」「build 成功」「修好了」「CI 綠」每一句都是**主張**，同一則訊息裡要配一個證據區塊：以 `$ <指令>` 開頭的 fenced block，接該次實際輸出的節錄（≤ 8 行，不含 `$` 那行與 fence；含 rc 或 pass/fail 那行）。指令必須是**這一輪**跑過的：上一輪的結果不算、部分檢查不算、「應該會過」不算、agent 回報成功不算（自己看 diff）。沒跑就寫一行 `[未驗] <宣稱>`；跑不了的補一句擋住它的那件事，不寫辯解——**「量不到」與「量了沒事」必須可區分**。過程敘事（第一次怎麼錯、後來怎麼改）只進 commit body，不進回覆、PR body 與 CHANGELOG。判別語：讀者要拿這段做什麼？拍板 → 結論＋改變裁決的量測；重做或驗證 → 指令與輸出；不再重蹈 → commit／docstring／CHANGELOG。 ⚠️ 本 repo 燒過的具體形狀是**管線遮蔽 exit code**：`cmd | head; echo $?` 讀到的是 `head` 的 rc；要 rc 就別接管線。
- **NN-no-main**｜**禁止直推 main** — 一律 branch → PR → owner 明示後 merge。pre-push hook 攔截（`scripts/ops/protect_main_push.sh` + `require_preflight_pass.sh`）。
- **NN-no-sed-i**｜**禁止對掛載路徑用 `sed -i`** — 會截斷缺少 EOF 換行的檔案。用讀取＋改寫，或 pipe。
- **NN-doc-as-code**｜**Doc-as-Code** — 影響 API / schema / CLI 的變更須同步 changelog + `AGENTS.md` + `README.md`。changelog 一律寫成 `changelog.d/` 片段檔：`CHANGELOG.md` 的 `[Unreleased]` 已凍結，往裡面新增條目會被 `changelog-format` 擋下（[#2102](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2102)；格式見 [`changelog.d/README.md`](changelog.d/README.md)）。
- **NN-tenant-agnostic**｜**Tenant-Agnostic** — 產品程式碼與規則禁止 hardcode tenant id（例如 `db-a`）。**路徑範圍**以 `check_hardcode_tenant.py` 的 `_DEFAULT_SCAN_ROOTS` 減去 `_is_excluded_path` 為準（hook 的 `files:` 只決定何時跑，兩者由 `TestScopeParity` 對齊）：promtool 測試輸入與其他測試資料不在此列。⚠️ hook 只抓 PromQL label selector 的 `=` 字面值；Go 預設值、CLI 範例字串等其他寫法同樣禁止，由 reviewer 把關。詳 [`dev-rules.md` §2](docs/internal/dev-rules.md)。

完整規範（受眾是 contributor／人）見 [`dev-rules.md`](docs/internal/dev-rules.md)。

⚠️ **跨 repo 的 AI 行為約束是另一份**：[`agent-rulebook.md`](docs/internal/agent-rulebook.md)（含路由表與仲裁）；正要寫下宣稱時的路由在 [`verifying-claims`](.agents/skills/verifying-claims/SKILL.md) skill。⛔ 兩份刻意分開——不要把認識論紀律寫進 `dev-rules.md`。

## 往哪裡看

⛔ 先查這張表再開始，不要靠記憶重建規則。表中的 skill 都是 [`.agents/skills/`](.agents/skills/) 底下的純 markdown，任何 agent 都能直接讀（清單在下方〈工作流 skills〉）。

| 情境 | 去哪 |
|---|---|
| session 起手 / FUSE 卡死 / docker exec 無輸出 / port-forward 殘留 | `vibe-workflow` skill |
| commit / push / refactor 前 | 上方不可協商項＋[`dev-rules.md`](docs/internal/dev-rules.md)；mkdocs strict 由 pre-push 守衛擋，提早看用 `make lint-docs-mkdocs` |
| 正要寫「通過／修好」、「沒有 X 涵蓋」、任何數字、宣稱買到偵測力、判 CI 綠燈、修 finding 前 | `verifying-claims` skill → [`agent-rulebook.md`](docs/internal/agent-rulebook.md) |
| K8s / docker / release / conf.d / benchmark / E2E 要看哪份 playbook | `vibe-playbook-nav` skill |
| multi-file PR、子 agent 跑完後、spawn 長時 reviewer 前 | `vibe-subagent-review` skill |
| release 收尾 / 打 tag | `vibe-release` skill → [`github-release-playbook.md`](docs/internal/github-release-playbook.md)（發布線清單以 `release.yaml` 的 `on.push.tags` 為準） |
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
| Agent 開的 PR：review bot 的實測行為（CodeRabbit、Gemini、review thread、branch protection） | `docs/internal/review-bots.md` |

⚠️ **測試注入 seam 的適用範圍是 `components/threshold-exporter/app/*_test.go`，不是全 repo 鐵則**。該範圍內鐵則是「metrics / logger / watch 這三者一律走 seam」，不等於全面禁止 global swap。**由 `t.Parallel()` 測試寫入的 process-global 必須用冪等 reset**，不能 save-then-restore（那是「最後一個 cleanup 贏」，會還原掉別的測試的寫入）；且 reset 只解決清理、**不提供隔離**——平行測試各自需要不同值時，全域本身就是錯的機制。完整對照表與決策樹見 test-map.md。

## 專案概覽

**Multi-Tenant Dynamic Alerting 平台 (v2.9.0)** — config-driven、SHA-256 hot-reload、Directory Scanner。Go（`threshold-exporter` / `tenant-api`）+ Python 工具鏈 + Helm/K8s + Prometheus/Alertmanager。架構見 [`architecture-and-design.md`](docs/architecture-and-design.md)；**版本歷程一律以 [`CHANGELOG.md`](CHANGELOG.md) 為準、in-flight 工作以 [`changelog.d/`](changelog.d/README.md) 為準**，本檔不複述。

⛔ 上面那個版號**不是裝飾**：`_lib_versions.read_platform_version()` 以本檔的 `## 專案概覽` 標題為錨、抓 `Multi-Tenant Dynamic Alerting 平台 (vX.Y.Z)` 這個確切句型（讀哪一份檔由 `_lib_versions.PLATFORM_VERSION_DOC` 決定），`check_frontmatter_versions` / doc-map / tool-map / version-consistency 四處共用它。**改動這一行或這個標題名會讓那四支 lint 一起 rc 2**——要改版號請連同 release 流程一起改，不要順手重寫句型。

**語言策略（policy locked）**：**中文為主 SSOT + 英文為輔**（`foo.md` ZH / `foo.en.md` EN），**不執行 ZH→EN 遷移**。Phase 1 pilot 工具保留為 dormant option，不執行也不刪除。重新評估的觸發條件與完整評估依據見 [#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)（trigger 觸發時 reopen 取用）。

**Release** 分多條發布線，⛔ 清單以 [`release.yaml`](.github/workflows/release.yaml) 的 `on.push.tags` 為單一來源，另加只作 GitHub Release 錨點、不觸發 build 的平台 tag `v*`——本檔刻意不列舉也不計數。recipe-preview image 隨 `tools/v*` 一起建置（tenant-api chart 的容器 tag 跟隨 da-tools pin），沒有自己的線。完整步驟見 [`github-release-playbook.md`](docs/internal/github-release-playbook.md)。

## 開發環境

> **主路徑** Dev Container 做所有事（code / test / commit / push，優先 `make dc-*`）；**逃生門** FUSE 卡死時用 Windows 原生 git（`make win-commit` / `scripts/ops/win_git_escape.bat`）。目標：不讓任何 session 因 FUSE 卡死。

- **Dev Container**：`make dc-up` / `dc-test` / `dc-run CMD="..."`（或 `docker exec -w /workspaces/vibe-k8s-lab vibe-dev-container <cmd>`）。⚠️ raw `docker exec` 走的是 **root**（非 `remoteUser`）——依賴一律 system-wide 安裝以確保兩種身分皆可用。容器落後於 `devcontainer.json` 時 `make dc-run` 會失敗並提示 rebuild（`VIBE_SKIP_DC_DOCTOR=1` 可繞過）：dx-run 回 2，make 本身一律回 2，原碼看 make 印的 `Error N`（#3577）。
- **測試**：Python 測試直接跑（`python3 -m pytest <路徑> -q`）；**Go 測試需 Dev Container**（`make dc-go-test`，用 `MOD=` / `PKG=` 縮小範圍，單 package 秒級）。掛載路徑的檔案清理要走 `docker exec ... rm -f`。
- **K8s MCP** 常 timeout → fallback `docker exec`；**Prometheus / Alertmanager** 走 `port-forward` + `localhost:9090/9093`。

必記的 Makefile 入口：

- `make squash-merge PR=<N> [MERGE=1]` — 合併 PR 的唯一路徑：從 PR 組出 squash 訊息、用同一支 commit 規則引擎驗過、釘 head sha 合併；落後 main 且兩邊改到同一個檔時拒絕，要先更新分支讓 CI 重跑（#4930）；繞過它合併的會被 main 上的 `Landed commit message` 抓到。
- `make pr-preflight` — ⛔ PR merge 前必跑，寫 `.git/.preflight-ok.<SHA>` marker（marker 綁 sha，commit 後要重跑）。剛證 hooks 綠可用 `make pr-preflight-quick`。
- `make pre-tag` — ⛔ 打 tag 前必跑（version-check + lint-docs + chart 預設傳給 exporter 的旗標其釘的映像認得 + 部署精靈釘的 chart 版本可發布 + `changelog.d/` 片段已組裝 + 未發布 draft advisory 檢查 + advisory patched 版號存在 + docker build hard gate；需 docker / trivy / gh）。
- `make lint-docs` — 一站式文件 lint。
- `make session-cleanup` — session 結束清理。
- `make agent-adapters` — 改完 `.agents/` 的 SSOT 後重生各家轉接檔（見下方〈這棵樹怎麼維護〉）。
- `make api-docs` — 從 tenant-api swag 標註產生 OpenAPI spec（改 handler 標註或標註可達的 struct 後必跑，CI 有 drift check）。
- `make contract-test` — schemathesis 契約測試。
- `make platform-data` — 重新產生 Rule Pack 數據（含內嵌的租戶元資料，經 da-guard 讀；`DA_GUARD_BINARY` 未設就先建 `.build/da-guard`，`make lint-docs` 同）。
- `make portal-build` / `make test-portal` — portal JSX bundle 與 Vitest。
- `make win-commit MSG=_msg.txt FILES="a b"` — FUSE 卡死時的 hook-gated Windows commit（siblings：`fuse-commit` / `fuse-locks` / `recover-index`）。只在 WSL 真的執行 commit／push，其他環境只印指令；Windows host 沒有 make，直接用 `scripts/ops/win_git_escape.bat`（[#2248](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2248)）。
- `make configmap-assemble` — ⚠️ 這支是**客戶**跑的部署步驟，列在這裡只為了一件事：它對 `CONFDIR` 的**內建預設值**（repo 自帶的開發範例樹）**硬擋**，在 repo 內直接跑會非零退出。要麼帶 `CONFDIR=<你的樹>`，要麼明示 `ALLOW_SAMPLE_CONFDIR=1`。⛔ 其餘契約（exit code、檔名須是合法 ConfigMap key、扁平組裝、大小寫）**刻意不複製**在這裡——見 [`gitops-deployment.md`](docs/integration/gitops-deployment.md) §3。

## 品質閘門

142 auto-run + 6 manual-stage hooks，清單見 [`.pre-commit-config.yaml`](.pre-commit-config.yaml)。

⛔ 上面那組數字由 `bump_docs.py --sync-counts` 自動同步（入口是 `make sync-counts`）——**改寫這個句型會讓同步規則變 DEAD、`Version Consistency` 轉紅**（它 fail-closed 在「規則撈不到東西」而不是靜默放行）。要改句型請一併改 `_build_count_rules()` 的 `pattern`。

手動觸發：

```bash
pre-commit run --files <files>                   # 變更檔
pre-commit run --all-files                       # auto stage
pre-commit run --hook-stage manual --all-files   # manual stage（較重）
```

⚠️ **pre-push 守衛不在那份清單裡**（[#1689](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1689)）。擋直推 main／要求 preflight marker／mkdocs strict 由 [`prepush_dispatch.sh`](scripts/ops/prepush_dispatch.sh) 執行，安裝走 `bash scripts/ops/install_prepush_hook.sh`（冪等；全新 clone 上既有的 git-lfs hook 會被取代，`git lfs pre-push` 改由 dispatcher 執行；pre-commit 樣板與守衛複本也取代，其他既有的 pre-push hook 一律拒絕；`core.hooksPath` 有設或 hooks 目錄是 symlink 時拒絕安裝）。「守衛在不在 push 路徑上」由 `make pr-preflight` 的 `Local hooks` 列回答。

⛔ 它們**不能**放回 `.pre-commit-config.yaml`：pre-commit 會先讀走 git 的 stdin，而守衛只讀 stdin，經 pre-commit 跑的守衛什麼都看不到、一律放行。

## Agent 開的 PR

review bot（CodeRabbit、Gemini）、review thread、branch protection 與 merge 判讀的實測行為與原則，一律見 `docs/internal/review-bots.md`。

## 工作流 skills 與 subagent 角色

以下是本專案的工作流程知識。**它們是純 markdown，任何 agent 都能直接讀**——支援 skill 機制的（如 Claude Code）會在情境符合時自動載入，不支援的請在對應情境自行閱讀。subagent 角色提示詞在 [`.agents/roles/`](.agents/roles/)；角色只寫能力等級（`tier`），各家對應的模型在 [`.agents/model-tiers.yaml`](.agents/model-tiers.yaml)。

<!-- BEGIN GENERATED SKILL INDEX -->

| Skill | When it applies |
|---|---|
| [`verifying-claims`](.agents/skills/verifying-claims/SKILL.md) | Routes a claim the agent is about to make to the agent-rulebook rule that governs it. Use right before writing any of these — "tests pass / lint clean / fixed / CI green", "nothing covers X", "this change adds detection", any count or "N places across the repo", "fixed file:line" for a review finding, a new guard predicate, "this was reviewed", or when a fix round keeps producing new findings. Also use when deciding whether a green CI can be trusted or whether to relax a failing assertion. SKIP for design opinions (how something should be built may be asserted without evidence) and for questions that only read code. |
| [`vibe-adr-writing`](.agents/skills/vibe-adr-writing/SKILL.md) | ADR 的寫作規範 —— 讀者讀完要知道什麼（決策、脈絡、選項與取捨、後果與限制、可對照的範例）、要拿掉什麼（內部代號、波次與裁決代號、PR／票號堆疊的歷史敘事、專案內縮寫、未解釋的外部名詞）、改完怎麼自檢。Use when 新寫或修改 `docs/adr/**`（中英兩份、修訂段落、狀態欄位都算），或被要求「讓 ADR 好讀一點」。SKIP for 還在決定要做什麼的設計階段（用 `vibe-brainstorm`）、只動 ADR 索引或 frontmatter 版號這類機械更新、以及 ADR 以外的文件。 |
| [`vibe-brainstorm`](.agents/skills/vibe-brainstorm/SKILL.md) | 設計階段的 Socratic ideation — 用提問逼出 MVP 範圍、explicit trade-off、defer-with-trigger，加 proposer≠critic 內部對抗 + validate-direction，再走外部 adversarial review。Use when designing a new ADR / new component / epic decomposition / `RFC:` 討論 / 評估技術選型。SKIP for code-level debugging（用 `engineering:debug`）或 PR review（用 `vibe-subagent-review`）——這是「還沒寫 code、在決定要做什麼」的階段。 |
| [`vibe-converge`](.agents/skills/vibe-converge/SKILL.md) | 多輪修正的收斂協議 —— decidability gate（開工前先問「這題用手上的證據判得出來嗎」）、跨輪交接契約（只有 verified claim / open question / 已打死方向表跨輪）、面積預算、輪數上限 5 輪。⛔ 停止條件**不是**「審到零 finding」，而且本協議**沒有**終止條件。Use when 同一個缺陷進入第 2 輪（含）以後的修正、拿到 review finding 要開始修、或出現「每修一輪就冒出新洞、審不完」的感覺。SKIP for 第一輪實作、單檔 doc-only、以及還沒開始寫 code 的設計階段（用 `vibe-brainstorm`）。 |
| [`vibe-playbook-nav`](.agents/skills/vibe-playbook-nav/SKILL.md) | Route Vibe 任務到對應 Playbook 章節，避免通讀全文。Use when starting work that touches K8s, docker exec, release/tagging, conf.d, benchmark, Playwright E2E, Go race flake debugging, port-forward, Helm, PowerShell REST, or Windows-side git escape hatch. Also use when the user says "我要做 XXX，需要看哪份 Playbook？" or when unsure which Playbook section applies to the current task. |
| [`vibe-release`](.agents/skills/vibe-release/SKILL.md) | Vibe 多線版號 release 收尾 SOP — CHANGELOG distill + project-face refresh → 未發布 draft advisory 檢查 → make pre-tag → 各線 tag push → 每條線一個 gh release。Use when wrapping a Vibe release：user 說「release 收尾 / 進入 phase e / 準備 release」、問「release 準備好了嗎」、branch 名 `chore/v*-release-wrapup`、或動到 `make pre-tag` / 各線 tag push / `gh release create`。延伸 #474 Layer 3 的 inline checklist 為系統化流程。 |
| [`vibe-security-audit`](.agents/skills/vibe-security-audit/SKILL.md) | 全 component 週期性深度安全稽核 — Recon→平行 Hunt(Vibe 專屬攻擊面向)→對抗式 Validate(finder≠verifier 換模型)→Synthesize,跑在隔離 worktree 快照上。Use when 新信任邊界 GA 前(federation / L7 identity / machine identity)、security incident 後的「還漏什麼」sweep、或季度深稽核。SKIP for per-PR diff review(用內建 `/security-review`,那是 diff-scoped 單 agent)、code-level debug(用 `engineering:debug`)、單檔變更 review(用 `vibe-subagent-review`)。 |
| [`vibe-subagent-review`](.agents/skills/vibe-subagent-review/SKILL.md) | IaC-aware 兩階段 review — code 走 spec→quality、IaC 走 blast-radius,含對抗式 review 紀律（finder≠verifier 自審 / verify-before-assert / only-actionable）。Use after a multi-file PR or an `Agent` implementation run, before commit — 特別是改動含 Helm values / .gotmpl / Prometheus rules / VRL transforms（這類「爆炸半徑優先」非單純 code quality）。補 #448 機械 SAST 抓不到的 cross-file cascade（改 selector 連動 NetworkPolicy / ServiceMonitor / ConfigMap 等）。Also use BEFORE spawning long-running（>15 min）reviewer / verifier subagents — 內含長時驗證 agent 可觀測性協議（預設 `Workflow` 編排；raw `Agent` 為例外、須寫 `dev/<scope>/PROGRESS.jsonl` ledger；單 agent ~15 min 上限）。SKIP if change is single-file doc-only or single-file test-only. |
| [`vibe-workflow`](.agents/skills/vibe-workflow/SKILL.md) | Vibe session 起手式 + 最常踩的 7 個坑 + 標準開發 session 工作流。Use at the start of any Vibe working session (especially first Bash/Edit/Write call), when encountering FUSE phantom lock / stale git index / docker exec returning empty stdout / port-forward residue / pre-commit lock artifacts / ad-hoc script rejection, or when planning the end-to-end flow from code change through commit to PR. Also use when the user mentions "起手式", "FUSE 卡住", "docker exec 沒輸出", "win-commit", or when orienting to how Vibe's dev loop is supposed to run. |

| Role | Tier | What it does |
|---|---|---|
| [`vibe-sec-hunter`](.agents/roles/vibe-sec-hunter.md) | `deep` | Offensive security hunter for a Vibe component — given an attack class + recon map, try to BREAK defenses (not check they exist) and report only exploitable findings with concrete attack scenarios. Read-only. |
| [`vibe-sec-recon`](.agents/roles/vibe-sec-recon.md) | `standard` | Security-audit reconnaissance for a Vibe component — map trust boundaries, input surfaces, auth model, and the concrete tenant-isolation mechanism so hunters can attack it. Read-only. |
| [`vibe-sec-synthesizer`](.agents/roles/vibe-sec-synthesizer.md) | `standard` | Final synthesis for a Vibe security audit — turns the coverage table and the validated findings into a coverage-aware verdict and next steps; judges from what it is handed, does not re-hunt. Read-only. |
| [`vibe-sec-validator`](.agents/roles/vibe-sec-validator.md) | `standard` | Independent adversarial validator for security-audit findings — deliberately a different tier (so a different model) than the hunter; job is to DISPROVE each finding by reading actual source. Read-only. |

<!-- END GENERATED SKILL INDEX -->

## 這棵樹怎麼維護

```text
.agents/                     ← SSOT，改這裡
  skills/<name>/SKILL.md
  roles/<name>.md            ← frontmatter 寫 tier / capability，不寫廠商的模型名
  model-tiers.yaml           ← tier → 各家模型、capability → 各家工具清單
  paths-map.json             ← 路徑 → 先讀哪一節 ＋ 一句約束（三家共用）

.claude/skills/**           ← 生成物（Claude Code 只認這個路徑）
.claude/agents/**           ← 生成物：tier / capability 翻成 Claude 的 model / tools
.cursor/skills/vibe-paths-*/            ← 生成物：paths-map 投影成 Cursor 的 `paths:` skill
.github/instructions/vibe-paths-*.instructions.md  ← 生成物：同一份投影成 Copilot 的 `applyTo`
AGENTS.md                   ← 手寫散文 + 機器維護的索引區塊（本檔）
```

`paths-map.json` 是「動到這種路徑之前先讀哪一節」的對照表：Cursor 與 Copilot 靠上面兩種投影原生套用，Claude Code 靠 `scripts/session-guards/paths_map.py`（PreToolUse hook）在 Edit／Write／Bash 前注入同一段文字——同一列在一個 session 裡最多注入兩次（Edit／Write 類一次、Bash 一次，讓唯讀的 `cat` 不會用掉之後 `Edit` 要拿的那一次）；`commands` 列表的指令條目每個 session 各一次。行為以該檔為準。改完 SSOT 跑 `make agent-adapters`。`gen-agent-adapters-check` pre-commit hook 會擋住漂移；轉接檔裡那行「此檔為產生物，來源 …」註解就是它的來源位址。⛔ 不要編輯 `.claude/` 底下的轉接檔——下一次 `--generate` 會覆蓋掉。**本檔（`AGENTS.md`）是例外**：散文直接改這裡，只有 `BEGIN/END GENERATED SKILL INDEX` 之間那塊由機器維護。

⚠️ 用複製而非 symlink，是因為本 repo 支援 Windows 逃生門，而 Windows host 上 symlink 實測會壞（PR #1457 有三支測試因此 error）。代價是每次 skill 編輯動到兩個檔、skill 文字在 git 裡存在兩份；drift gate 就是防第二份變成第二個真相源的東西。
