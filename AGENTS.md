# AGENTS.md — 跨 AI agent 的專案指引

> 本檔是 [AGENTS.md 開放標準](https://agents.md/)（Linux Foundation AAIF）的實作，Codex / Cursor / Copilot / Gemini CLI / Grok 等原生讀取。
>
> **Claude Code 讀的是 [`CLAUDE.md`](CLAUDE.md)**（它不讀 AGENTS.md），內容更深、含 Claude 專屬的 hook 與 skill 接線。兩者共用同一份規範來源，差別只在深度。

## 這個專案是什麼

Multi-Tenant Dynamic Alerting 平台：config-driven、SHA-256 hot-reload 的告警規則產生與路由系統。Go（`threshold-exporter` / `tenant-api`）+ Python 工具鏈 + Helm/K8s + Prometheus/Alertmanager。架構速覽見 [`docs/architecture-and-design.md`](docs/architecture-and-design.md)。

## 常用指令

```bash
make dc-up                       # 起 Dev Container（Go 測試需要它）
make dc-test                     # 容器內跑測試
make dc-go-test MOD=... PKG=...  # 縮小範圍的 Go 測試（單 package 秒級）
python3 -m pytest tests/ -q      # Python 測試（本機可直接跑）
pre-commit run --files <files>   # 變更檔的品質閘門
make lint-docs                   # 文件 lint
make pr-preflight                # ⛔ PR merge 前必跑
```

## 不可協商的七條

這七條是被實際燒過 ≥2 次才升為 always-on 的，其餘規範在下一節索引：

1. **⛔ 禁止直推 `main`** — 一律開 branch → PR → owner 同意後 merge。pre-push hook 會擋。
2. **回應語言** — 面向使用者的散文一律**繁體中文**。指 AI 對人的輸出（回應、PR / issue 留言、commit 訊息、`docs/**`）；repo 內工具印給 operator 的字串不在此列，沿用該工具既有語言慣例（`scripts/tools/**` 目前為英文）。見 `docs/internal/dev-rules.md` §9c。
3. **Commit trailer block** — 所有 trailer（`Refs:` / `Resolves:` / `Self-Review-Pass-2:` / `Co-authored-by:`）須為**最底部單一連續段落、全部 `Key: value` 格式**。夾空行或無冒號的裸行會劈裂 block，git 丟棄上方行，CI gate 轉紅。
4. **禁止對掛載路徑用 `sed -i`** — 會截斷缺少 EOF 換行的檔案。用讀取 + 改寫，或 pipe。
5. **`git add` 用括號 glob 後必驗** — bash 的 `[01]` 只配 `0`/`1` 不配 `2`；跑 `git diff --cached --stat` 確認 staged set。
6. **Doc-as-Code** — 影響 API / schema / CLI / 計數的變更，須同步 changelog（新增 `changelog.d/` 片段檔；`CHANGELOG.md` 的 `[Unreleased]` 已凍結，見 [`changelog.d/README.md`](changelog.d/README.md)）+ `CLAUDE.md` + `README.md`。
7. **⛔ 宣稱要配證據區塊，沒有就不准宣稱** — 「測試過了」「lint 乾淨」「build 成功」「修好了」「CI 綠」每一句都是**主張**，同一則訊息裡要配一個證據區塊：以 `$ <指令>` 開頭的 fenced block，接該次實際輸出的節錄（≤ 8 行，不含 `$` 那行與 fence；含 rc 或 pass/fail 那行）。指令必須是**這一輪**跑過的：上一輪的結果不算、部分檢查不算、「應該會過」不算、agent 回報成功不算（自己看 diff）。沒跑就寫一行 `[未驗] <宣稱>`；跑不了的補一句擋住它的那件事，不寫辯解——**「量不到」與「量了沒事」必須可區分**。過程敘事（第一次怎麼錯、後來怎麼改）只進 commit body，不進回覆、PR body 與 CHANGELOG。判別語：讀者要拿這段做什麼？拍板 → 結論＋改變裁決的量測；重做或驗證 → 指令與輸出；不再重蹈 → commit／docstring／CHANGELOG。 ⚠️ 本 repo 燒過的具體形狀是**管線遮蔽 exit code**：`cmd | head; echo $?` 讀到的是 `head` 的 rc；要 rc 就別接管線。

## 規範在哪裡（索引，非複本）

⛔ 這裡**刻意不複製規範內容**——複製會製造這個 repo 最常燒的那種 drift。規範只有一份，在下列位置：

| 主題 | SSOT |
|---|---|
| 完整 13 條開發規範 | [`docs/internal/dev-rules.md`](docs/internal/dev-rules.md) |
| AI 行為約束（跨 repo 的認識論紀律，受眾是 agent 不是 contributor） | [`docs/internal/agent-rulebook.md`](docs/internal/agent-rulebook.md) |
| 品質閘門的 owner（哪些機械擋、哪些要自覺） | [`docs/internal/hook-vs-skill-coverage.md`](docs/internal/hook-vs-skill-coverage.md) |
| 測試注入 seam 與平行化決策樹 | [`docs/internal/test-map.md`](docs/internal/test-map.md) |
| Python 工具總表 | [`docs/internal/tool-map.md`](docs/internal/tool-map.md) |
| 追蹤 ID：新項目用 `TRK-<issue 號>`、不看表取號；舊號（TRK-001～392）對照 | [`docs/internal/planning-id-mapping.md`](docs/internal/planning-id-mapping.md) |
| Release 版號 SOP（發布線清單以 `release.yaml` 的 `on.push.tags` 為準） | [`docs/internal/github-release-playbook.md`](docs/internal/github-release-playbook.md) |

## 工作流 skills

以下是本專案的工作流程知識。**它們是純 markdown，任何 agent 都能直接讀**——支援 skill 機制的（如 Claude Code）會在情境符合時自動載入，不支援的請在對應情境自行閱讀。

<!-- BEGIN GENERATED SKILL INDEX -->

| Skill | When it applies |
|---|---|
| [`verifying-claims`](.agents/skills/verifying-claims/SKILL.md) | Routes a claim to the agent-rulebook rule that governs it. Use before writing "tests pass / lint clean / fixed / CI green", "nothing covers X", any count, "fixed file:line", or when fix rounds keep finding new issues or an assertion is to be relaxed. SKIP for design opinions and read-only questions. |
| [`vibe-adr-writing`](.agents/skills/vibe-adr-writing/SKILL.md) | ADR 的寫作規範 —— 讀者讀完要知道什麼（決策、脈絡、選項與取捨、後果與限制、可對照的範例）、要拿掉什麼（內部代號、波次與裁決代號、PR／票號堆疊的歷史敘事、專案內縮寫、未解釋的外部名詞）、改完怎麼自檢。Use when 新寫或修改 `docs/adr/**`（中英兩份、修訂段落、狀態欄位都算），或被要求「讓 ADR 好讀一點」。SKIP for 還在決定要做什麼的設計階段（用 `vibe-brainstorm`）、只動 ADR 索引或 frontmatter 版號這類機械更新、以及 ADR 以外的文件。 |
| [`vibe-brainstorm`](.agents/skills/vibe-brainstorm/SKILL.md) | 設計階段的 Socratic ideation：用提問逼出 MVP 範圍、explicit trade-off、defer-with-trigger，再經內部對抗與外部 adversarial review。Use when designing a new ADR / component / epic decomposition / RFC 討論 / 技術選型。SKIP for code debugging（`engineering:debug`）、PR review（`vibe-subagent-review`）。 |
| [`vibe-converge`](.agents/skills/vibe-converge/SKILL.md) | 多輪修正的收斂協議：decidability gate、跨輪交接契約、面積預算、輪數上限 5 輪；停止條件不是「審到零 finding」。Use when 同一缺陷進入第 2 輪（含）後的修正，或每修一輪就冒新洞。SKIP for 第一輪實作、單檔 doc-only、設計階段（用 `vibe-brainstorm`）。 |
| [`vibe-playbook-nav`](.agents/skills/vibe-playbook-nav/SKILL.md) | Route Vibe 任務到對應 Playbook 章節，避免通讀全文。Use when starting work touching K8s, docker exec, release/tagging, conf.d, benchmark, Playwright E2E, Go race flake, port-forward, Helm, PowerShell REST, or when unsure which Playbook section applies. SKIP if no playbook topic is involved. |
| [`vibe-release`](.agents/skills/vibe-release/SKILL.md) | Vibe 多線版號 release 收尾 SOP（CHANGELOG distill → advisory 檢查 → make pre-tag → 各線 tag push → gh release）。Use when wrapping a release：「release 收尾 / 準備 release」、branch `chore/v*-release-wrapup`、動到 make pre-tag / tag push / gh release create。SKIP for 日常 PR 與非發版變更。 |
| [`vibe-security-audit`](.agents/skills/vibe-security-audit/SKILL.md) | 全 component 週期性深度安全稽核（Recon→平行 Hunt→對抗式 Validate→Synthesize，隔離 worktree 快照）。Use before 新信任邊界 GA、incident 後 sweep、季度深稽核。SKIP for per-PR diff review（`/security-review`）、debug（`engineering:debug`）、單檔 review（`vibe-subagent-review`）。 |
| [`vibe-subagent-review`](.agents/skills/vibe-subagent-review/SKILL.md) | IaC-aware 兩階段 review（code 走 spec→quality、IaC 走 blast-radius）加對抗式紀律。Use after a multi-file PR or agent implementation run before commit（尤其 Helm values / .gotmpl / Prometheus rules / VRL），或派 >15 min 的長時 reviewer 前。SKIP for single-file doc-only or test-only changes. |
| [`vibe-workflow`](.agents/skills/vibe-workflow/SKILL.md) | Vibe session 起手式、7 個常踩坑與從改動到 PR 的標準流程。Use at session start (first Bash/Edit/Write) or on FUSE phantom lock / stale index.lock / docker exec 無輸出 / port-forward residue / ad-hoc script rejection / commit 亂碼 / win-commit。SKIP for 與 Vibe dev loop 無關的純程式問題。 |

<!-- END GENERATED SKILL INDEX -->

subagent 角色提示詞在 [`.agents/roles/`](.agents/roles/)。

## 這棵樹怎麼維護

```text
.agents/                     ← SSOT，改這裡
  skills/<name>/SKILL.md
  roles/<name>.md
  paths-map.json             ← 路徑 → 先讀哪一節 ＋ 一句約束（三家共用）

.claude/skills/**           ← 生成物（Claude Code 只認這個路徑）
.claude/agents/**           ← 生成物
.cursor/skills/vibe-paths-*/            ← 生成物：paths-map 投影成 Cursor 的 `paths:` skill
.github/instructions/vibe-paths-*.instructions.md  ← 生成物：同一份投影成 Copilot 的 `applyTo`
AGENTS.md                   ← 手寫散文 + 機器維護的 skill 索引區塊（本檔）
```

`paths-map.json` 是「動到這種路徑之前先讀哪一節」的對照表：Cursor 與 Copilot 靠上面兩種投影原生套用，Claude Code 靠 `scripts/session-guards/paths_map.py`（PreToolUse hook）在 Edit／Write／Bash 前注入同一段文字，每個 session 每列只注入一次。改完 SSOT 跑 `make agent-adapters`。`gen-agent-adapters-check` pre-commit hook 會擋住漂移；轉接檔頭部的 `GENERATED from ...` 那行就是它的來源位址。⛔ 不要編輯 `.claude/` 底下的轉接檔——下一次 `--generate` 會覆蓋掉。**本檔（`AGENTS.md`）是例外**：散文直接改這裡，只有 `BEGIN/END GENERATED SKILL INDEX` 之間那塊由機器維護。

⚠️ 用複製而非 symlink，是因為本 repo 支援 Windows 逃生門，而 Windows host 上 symlink 實測會壞（PR #1457 有三支測試因此 error）。代價是每次 skill 編輯動到兩個檔、skill 文字在 git 裡存在兩份；drift gate 就是防第二份變成第二個真相源的東西。
