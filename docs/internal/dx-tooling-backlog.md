---
title: DX Tooling Backlog
tags: [dx, tooling, backlog, internal]
audience: [maintainers, contributors]
lang: zh
version: v2.9.0
---

# DX Tooling Backlog

> Forward-looking DX 改善追蹤。已完成的項目見 [CHANGELOG.md](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md)。
> 與產品 Roadmap（`architecture-and-design.md` §5）分開管理：§5 放核心功能方向，這裡放 DX / 內部工具 / 測試品質。

## 狀態說明

- **候選** — 已識別但尚未排入
- **進行中** — 當前 iteration 正在實作

---

## 候選 — DX 工具改善

### TRK-336: 補齊本地 gate 覆蓋（CI-only / 單邊 gate 執行點判準）
```yaml
id: TRK-336
tracking_kind: dx
status: in-progress
domain: ci
created_at: 2026-07-20
updated_at: 2026-07-22
```

**來源**：[#1185](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1185)。一類品質 gate 唯一攔截點在 CI——本地 commit / `pr-preflight` 全綠、push 後才紅，修一輪一個 push cycle（如 `verify_diff_map.json` 保鮮 gate 自 #1156 已被 11 個 PR 撞紅）。issue 用「本地成本（<~3s、純 Python、無外部相依）/ 跳閘頻率 / 可限縮性（`files:` 能否綁窄路徑）」三軸判準決定 gate 放本地或維持 CI-only，並列四類確證缺口：A 有 `--check` 沒呼叫者、B 單邊 gate（雙產物只驗其一）、C 文件假宣稱、D 分類法缺 CI-only 類。

**工項切分（三 PR）**：

- **PR1（gap B）✅ [#1191](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1191)**：`tool-map-check` / `doc-map-check` 補 `--lang all`，en 檔納入 gate。
- **PR2（gap A）本項**：新增 `verify-diff-check` pre-commit hook（`files: ^(scripts/|components/da-tools/app/|tests/)`、`pass_filenames: false`），補上 `verify_diff --check` 的本地防線（原唯一防線是 CI pytest 尾端的 `test_repo_check_is_green`）。並把 `bump_docs --sync-counts --check` 接進 CI 的 Version Consistency job——recon 發現這是 gap A 的另一實例（count 對帳 `--check` 存在但無 CI/pre-commit 呼叫者，致 hook count 84→86 靜默漂移），同時推進 TRK-016 的 README / CLAUDE.md count 面向。接上時修 3 筆既有漂移使 gate 轉綠（CLAUDE.md hook 84→87、README/README.en Python-tools 203→205）。
- **PR3（gap C+D）待做**：修 `governance-security.md`（+`.en`）的 SAST 假宣稱（路徑錯 + 「每次 commit」不實＝實為 CI-only）；`hook-vs-skill-coverage.md` 加 ⚙️ CI-only 第四類 + 逐條重分類 + 重數 hook + 修第 168 行「信任 hook 會擋」誤導。

**follow-up（不進 PR2）**：bump_docs `_build_count_rules` 有 7 條對 CLAUDE.md 的 count 規則已 `no match`（count phrase 早搬離 CLAUDE.md）＝死規則 cruft；接 count gate 不受影響（要保護的字串已不在 CLAUDE.md），但值得另開清理。

### win-escape-helpers PR #29 follow-ups

**來源**：PR #29（`chore/sandbox-hook-runner`）code review 的七點建議裡，除了 #1/#2（已在同 PR 內修完 doc label 對齊）以外的五個非阻擋項目。全部屬於 polish / 韌性增強，不影響當前 `make win-commit` 正確性。

1. **`win_async_exec.ps1` `IsPathRooted "Illegal characters in path"` bug** — PR #29 dogfood 階段發現，傳入相對或絕對 `LogFile` 路徑都會觸發此錯。當下 workaround 是直接跑 `scripts/ops/win_git_escape.bat push`（小 push 秒殺，MCP timeout 風險低）。修法方向：helper 內 `Resolve-Path -LiteralPath`，並明確規定呼叫方用 forward slash 或規範化路徑。
2. **Makefile `win-commit` 的 `$(FILES)` 未 quote**（`make/escape-hatch.mk` 的 `win-commit`）— 檔名含空格會斷在 cmd.exe 字串裡。repo 目前路徑沒有空格所以沒炸過，但不是 regression-safe。解法：在呼叫 `win_git_escape.bat add` 前先組 array 或用 `printf %q`。
3. **`_sandbox_hooks.log` 加 explicit `.gitignore` entry**（`run_hooks_sandbox.sh` L79）— 目前靠 `*.log` wildcard 涵蓋，未來若 `.gitignore` 重構把 wildcard 拿掉就會裸奔。補一條 explicit 的防守線；或者把 log 改寫到 `$REPO_ROOT/.git/_sandbox_hooks.log`（永不會被 track）。
4. **`run_hooks_sandbox.sh` repo-外絕對路徑的友善錯誤訊息**（L74）— 目前 `case /* → FILES+=("$f")` 直接丟給 pre-commit，回的錯誤訊息不太直覺。加一個前置檢查 `warn if ! -e "$REPO_ROOT/$rel"` 能提升 UX。
5. **`run_hooks_sandbox.sh` REPO_ROOT 解析韌性**（L57）— 目前硬寫 `$SCRIPT_DIR/../..`，script 若以後移出 `scripts/ops/` 會默默壞掉。加 `git rev-parse --show-toplevel` fallback。
6. **Makefile `SKIP` env var 雙重設定**（`make/escape-hatch.mk` 的 `win-commit`）— `SKIP="$(SKIP)" $$CMD_EXE /c "set SKIP=$(SKIP)&& ..."` 一次在 Linux shell、一次在 cmd 字串內。belt-and-suspenders，留 inline `set SKIP=` 即可（Linux→cmd 邊界的 env 繼承不一定穩）。

**時程**：無 urgency，可搭下一次 win-escape 相關的 session 一起處理。`#1`（`win_async_exec.ps1` bug）實際使用時會再撞到，優先級略高於其他。

### validate_all.py `--fix --diff` combo

`--fix` 後自動顯示 diff summary（目前 `--fix` 和 `--diff-report` 是獨立的），減少手動操作步驟。

⚠️ `--diff-report` 自 #1706 起在拋棄式 worktree 裡跑 fix（快照取自目前工作樹，含未 staged 改動與未追蹤檔），不再拒絕髒工作樹、也不寫回操作者的樹。⇒ 跑完 `--fix` 再呼叫 `_generate_diff_report()` 拿到的是「在已修好的樹上再 fix 一次」的 diff，通常是空的；這個 combo 要的 diff 仍須在 fix **之前**取得，或直接比對 fix 前後的工作樹。

### generate_doc_map.py ADR 預設包含

目前需要 `--include-adr` 才會包含 ADR 文件。考慮改為預設行為（或 `--exclude-adr` 反向控制），減少遺漏風險。pre-commit hook 已加 `--include-adr`，但 CLI 預設值不一致。

### Alert Preview Tab 大值指標對數刻度

slider max = `threshold * 2` 對大數值指標（如 Kafka lag 200000）太粗。當 threshold > 10000 時自動切換為對數刻度，提升細粒度調整體驗。

### CLI help 一致性 lint

92+ 個 Python 工具的 argparse help text 格式標準化：統一使用動詞開頭、統一中英文語言（依 `detect_cli_lang()`）、統一 metavar 命名風格。

### check_md_cli_drift.py — Markdown CLI 參數防漂移

掃描 markdown 中 `bash` code block 裡以 `da-tools` 開頭的指令，驗證參數是否仍合法。前置條件：需先建立 CLI parameter registry（類似 `tool-registry.yaml` 對 JSX 工具的做法），目前 92 個工具的 argparse 定義散落在各自腳本中，無統一 machine-readable schema。**建議等 CLI parameter registry 建立後再實作。**

### check_bilingual_structure.py 升級：章節骨架比對

v2.6.0-final 發現 troubleshooting.en.md 缺少 Operator 章節（直到 final review 才被發現）。現有工具只檢查檔案存在性。升級為比對 `##` / `###` heading 數量與層級，偵測章節級內容漂移。

### ZH/EN 文件骨架 drift 對齊修正（一次性清償）

**來源**：PR #21 (`chore/structure-cleanup-2026-04-11`) push 階段發現。當時 `.pre-commit-config.yaml` 未設 `default_stages`，`bilingual-structure-check` 意外在 `git push` 階段被觸發全 repo 掃描，回報 **23 errors + 18 warnings + ~95 nav issues** 散佈在 62 對 `*.md` / `*.en.md` 檔案。drift 類型包含：
- 章節數量不對齊（多/少 `##` / `###` heading）
- heading 層級錯位（ZH 用 `##` EN 用 `###`）
- nav/TOC 連結對應缺失

**為什麼是 backlog 而非即時修**：PR #21 範圍是結構清理，混入大量 docs 編輯會稀釋 commit 意圖 + 難 review。當時採用 `default_stages: [pre-commit]` 把 hook 從 pre-push 移除（見 `.pre-commit-config.yaml` 2026-04-12 commit + `windows-mcp-playbook.md` §修復層 D Layer 3），**沒有**降低 hook 嚴格度或切 `stages: [manual]`——drift 仍會在 `pre-commit run --all-files` 和 CI 上被抓到。

**採用路線：對齊修正（不是例外清單）**。理由：
1. 新增 `bilingual-drift-allowlist.yaml` 會讓 false-positive 與「還沒修」變得無法區分，長期會累積成「第二份事實來源」
2. 對齊修正是 doc-as-code 原則的直接延伸（dev-rules #4），本來就該做
3. 修完後可以真正信任 `bilingual-structure-check` 當 gate，而不是「有 23 個是白名單，新增第 24 個才擋」

**執行計畫**（獨立 PR，不混其他變更）：
1. 用 `check_bilingual_structure.py --ci` 產出完整 error list，按檔案分組
2. 分批修正（每批 5~10 對檔案），每批一個 commit，commit message 標註修的 drift 類型
3. 修完跑 `pre-commit run bilingual-structure-check --all-files` + `check_bilingual_structure.py` 升級版（若骨架比對已先做）驗證乾淨
4. 驗收門檻：pre-commit + CI 完全綠 + error count == 0

**前置依賴**：上方「check_bilingual_structure.py 升級：章節骨架比對」完成後再做更理想——對齊修正時可以一次把 heading 層級也修對齊，避免「先修 42 個 error，升級工具後又發現 15 個新 error」。若時程壓力下先做也可，只是後續可能補一次。

**工作量估算**：62 對檔案 × 平均 2 個 drift 點 ≈ 2~3 個工作日。可拆成 5~8 個 PR 分批合入。

---

## 候選 — 互動工具

### Threshold Calculator 真相統一到 platform-data

**來源**：飽和類 `_critical` 教育提示 PR 的範圍決策。`threshold-calculator/calc.js` 的 `METRIC_PROFILES` 是 7 個 hardcode 指標，與 RULE_PACKS→platform-data 管線平行維護：鍵名已漂移（`redis_memory` vs `redis_memory_used_bytes`、`kafka_lag` vs `kafka_consumer_lag`）、單位/desc 各說各話，且其 `generateYAML` 無條件 emit `<metric>_critical` 卻拿不到 `metricClass` 教育語境。方向：label/unit/desc/metricClass 改從 `window.__PLATFORM_DATA.rulePacks` 解析（`typical` 百分位分佈留 local）、鍵名正名、data-integrity 測試釘死。ROI：消一個平行真相＋calculator 的 `_critical` 建議可掛同一教育提示。

### Config Diff Visualizer (JSX) — 完整版

v2.2.0 在 Routing Trace Tab 加入 Copy JSON 匯出。完整版需要獨立工具：side-by-side 比較兩個 tenant 或兩個版本的 YAML 配置差異，利用 `config-diff --json` 輸出渲染 diff view（新增/移除/修改 highlight）。

### Playwright E2E CI 環境修復

v2.6.0 的 `playwright.yml` workflow 在 CI 持續失敗，因為 Portal 需要 static file server 但 CI 環境沒有啟動。需要選擇一種方案讓 E2E 在 CI 跑綠：

- **方案 A（推薦）**：CI 中用 `npx serve docs/` 或 `python -m http.server` 做輕量 static serve，workflow 已有 30s retry loop 可對接
- **方案 B**：用 `da-portal` Docker image 當 GitHub Actions service container（`services:` block）
- **方案 C**：將 workflow 標記 `continue-on-error: true`，僅作為 advisory check 不阻塞 merge

驗收標準：Playwright workflow 在 push to main 時穩定通過（或明確標記為 non-blocking）。

### Interactive Tool Playwright E2E — 完整覆蓋

v2.6.0 已整合 axe-core 自動化無障礙測試至 6 個 spec files（39+ test cases），含 Operator Setup Wizard 12 tests。擴展至覆蓋全部 42 支 JSX 工具：每支工具可載入、基本互動正常、無 console error、i18n 切換不破版。前置條件：先完成上方 CI 環境修復。

### Cost Estimator 動態連動 platform-data.json

v2.6.0 Phase .d-R2 建議：pack count slider 未連動 platform-data.json。改為啟動時 fetch platform-data.json，slider max 動態調整。

### Notification Editor 即時字元計數器

v2.6.0 Phase .d-R2 建議：template editing 時顯示即時 char counter，幫助使用者掌握各 receiver 的長度限制（Slack 3000 / Email 無限 / PagerDuty 1024）。

### deployment-wizard + alert-builder Step component 抽取（PR-portal-11 follow-up）

PR-portal-11 ([#213](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/213)) 在 4 個 multi-step / multi-tab 工具加上 subtree ErrorBoundary，唯獨 `deployment-wizard.jsx` (504 LOC) + `alert-builder.jsx` (616 LOC) 跳過：兩者 step content 都是 inline JSX (`{currentStep.id === 'tier' && (<div>...</div>)}` × 6 / `{step === N && (<div>...</div>)}` × 4)，不是抽出來的 Step component；直接包 boundary 會變多層 nesting + 條件交錯，醜且難 review。

兩階段執行（建議放同一個 PR）：

**Phase A — 抽 Step components**。每個 inline block 抽到 sibling `<wizard>/components/Step*.jsx`（deployment 6 個、alert-builder 4 個），符號用 `window.__DeployStepX` / `window.__AlertBuilderStepX` 前綴避免跨工具衝突（同 PR-portal-10 的 `__CICD_*` / `__DEPLOY_*` / `__RBAC_*` 命名慣例）。orchestrator 的 conditional render 變乾淨：`{currentStep.id === 'tier' && <StepTier {...stepProps} />}`。

**Phase B — 套 boundary**。複製 PR-portal-11 的 cicd-setup-wizard pattern：`<ErrorBoundary key={currentStep.id} scope={'deployment-wizard/step/' + currentStep.id}>{...所有 conditionals...}</ErrorBoundary>`。1 個 wrap 配 `key={...id}` 每步換新 mount。

**兩個必踩坑**：

- **`auth` step 的雙條件** (`currentStep.id === 'auth' && config.tier === 'tier2'`) — `config.tier === 'tier2'` 邏輯**必須留在 orchestrator**（決定 step 是否出現），不要搬進 `StepAuth`；否則 step nav 顯示這個 step 但 component 內 early-return → 一片空白卡關。
- **sed-damage threshold**：deployment-wizard 抽完 504 → ~150 LOC（70% shrink）+ alert-builder 616 → ~200 LOC（67% shrink）→ 兩個都觸發 `sed-damage-guard`。抽檔那次 commit 以 `SED_DAMAGE_ALLOW_SHRINK=<兩個路徑> git commit ...` 放行（只放行該次、NUL 檢查照跑；原本的 `.sed-damage-allowlist` 已於 #5021 刪除）。

**預估規模**：10 個新檔 + 2 個 orchestrator 改動 ≈ -770 LOC orchestrator 總減量；單一 PR ~800 LOC delta（reviewable，跟 PR-portal-10 同級）。

**時程：post-v2.8.0**。當前兩個工具功能正常（loader-level boundary from PR-portal-2 仍能接全工具失敗），不是 bug 是 incremental quality。塞進 v2.8.0 release window 會讓 release notes 變雜（已 11 個 portal PR）。若 ship 後客戶遇到「某 step 壞掉拖死整個 wizard」事件再提前。

---

## 候選 — 測試品質

### TRK-3180: da-guard 窮舉矩陣測試在 -race 下太貴，讓矩陣本身變便宜
```yaml
id: TRK-3180
tracking_kind: tech-debt
status: superseded
superseded_by: TRK-3541
domain: exporter
target_version: v3.0.0
created_at: 2026-10-18
updated_at: 2026-11-03
```

> **已被取代**：[#3180](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3180) 以 not planned 關閉，nightly 撞 `-timeout` 的問題改由 TRK-3541（nightly race 依耗時分片）處理。下方為關閉前的紀錄。

**來源**：[#3180](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3180)（[#2977](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2977) 的方案 B）。`cmd/da-guard` 的兩支窮舉矩陣（`TestGuard_RedundantAdviceNeverMovesMetricsAcrossAliasSpellings`、`TestGuard_NullOverrideIsNoWriteOnEveryLayer`）讓該 package 在 `-race -count=1` 下要 138 s（本機 4 核；加 `-short` 為 53–58 s），nightly `-count=10` 兩度撞上 30m 上限。

方案 A（nightly 帶 `-short`）已止血 nightly，但 PR CI（`-race -count=1`，不帶 `-short`）每支碰到 exporter 的 PR 仍付完整矩陣成本，且會隨新矩陣繼續成長。本項是在不降覆蓋的前提下讓矩陣本身變便宜；驗收條件（含前後量測與反事實）見 #3180。

**拆分**（2026-10-20 owner 裁決）：PR-1（測試修復線）只做機械加速，把兩支矩陣的 `t.TempDir()`／`WriteTree` 提到平台檔不再變化的那一層，每格只覆寫租戶檔，格子與斷言不動；PR-2（conf.d／routing 線）做等價格合併、重用解析結果這類需要懂語意的改動。PR-1 量測（同一台 4 核機器，`-race -count=1`）：package 142.4 s → 118.2 s，`-short` 58.8 s → 47.1 s，兩支單跑 102.6 s → 74.2 s、42.9 s → 29.4 s；格數不變（21504、8125），未達「快一半」，差距交給 PR-2。PR-2a 把 `TestGuard_RedundantAdviceNeverMovesMetricsAcrossAliasSpellings` 與值無關的「刪掉 key 後」觀測上提出值迴圈（每格少一次 LoadDir）；null 矩陣的基準觀測本來就每棵樹只算一次，沒有可上提的。PR-2a 量測（同一台 4 核機器，`-race -count=1`）：package 122.4 s → 111.1 s，`-short` 51.9 s → 49.5 s，alias 矩陣單跑 82.1 s → 64.9 s；格數不變。

### TRK-3541: nightly race 依上一晚各 package 耗時分片
```yaml
id: TRK-3541
tracking_kind: tech-debt
status: done
domain: ci
supersedes: [TRK-3180]
target_version: v3.0.0
created_at: 2026-11-03
updated_at: 2026-11-12
pr_ref: [3552, 3575, 3582]
```

**來源**：[#3541](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3541)。nightly race 原本一個 module 一個 4 核 runner，所有 package 互搶核心，wall-clock 被擠壓灌水：11-02 那晚 tenant-api `internal/handler` 跑到 1718 s（`-timeout` 為 1800 s），threshold-exporter `cmd/da-guard` 1331 s。

**PR-A**：`plan` job 以 `scripts/ops/plan_race_shards.py` 對每個 module 跑 `go list`，依上一晚 `race-timings-<module>` artifact 的各 package 耗時做 greedy 最長優先分片（每 module 至多 4 片，常數在腳本內）；無耗時資料則 round-robin、`go list` 失敗則退回一條跑原 pattern 的 leg，皆只發 `::warning::`。`merge` job 把同一 module 的各片串接後照舊只解析一次，fragment 與 fingerprint 不變；任一片缺證據即不產 fragment，report 判 `no-result`。module 清單只在該腳本，race／merge matrix 與 `--expected-modules` 都由它推導。

**`-short` 定案**（2026-11-05 owner 裁決）：原計畫的 PR-C（量到放得下後拿掉 nightly 的 `-short`）取消。nightly 是重複壓力層、PR CI 是完整覆蓋層，與 Go 官方 race builder 帶 `-short`、完整測試在 `-longtest` builder 的分工相同；da-guard 完整矩陣 ×10 是單一 test binary 的成本，分片分不開。理由寫在 workflow 註解與守衛 `test_nightly_go_test_runs_with_short` 的 docstring。tenant-api `cmd/gen-error-contract`、`internal/handler` 獨佔一片仍約 950 s，由 tenant-api 線在 [#3574](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3574) 降 test 本身成本。

**PR-B**（2026-11-05 owner 裁決 A，取代原本「PR CI 記錄每個 package 的 CPU 秒」的構想）：`parse_go_test_json.py` 在 fragment 加 `slow_packages`，列出 package 層級 `Elapsed` 超過 `-timeout` 一半的 package（比例是 `SLOW_PACKAGE_RATIO`，`-timeout` 是同檔的 `GO_TEST_TIMEOUT_S`，planner 也改從這裡讀）；已經逾時的 package 只算 `timeout`。report 為每個 slow package 開 `<module>|slow-package|<import path>` 追蹤 issue，與其他 kind 一樣原地刷新、「not seen」不關票，但屬警告：module 仍判 GREEN、report 不因它轉紅。

**完成**（2026-11-12）：11-05～11-11 七次排程 nightly 每個 package 都 ≤ 900 s，#3541 已關。同時發現 race 腿自存的 Go cache 每晚都 restore 不到（11-04～11-11 每條腿皆 `Cache not found`），改為唯讀 PR CI 的 Go cache key、不另存（分支實跑 8/8 條腿命中，各腿加總 4113 s → 3906 s）。tenant-api `internal/handler` 第一輪約 200 s 花在測試內冷建 da-read 等工具，這份 cache 不含它，仍是冷的。後續（owner 11-12 選 B）：PR CI 的 exporter／tenant-api Go job 改存各自的 `<os>-go-<module>-<hash>`，nightly 每條腿讀自己 module 那份，讓 tenant-api job 在測試內建的工具進到 nightly 的 cache；守衛 `test_each_race_module_restores_the_go_cache_pr_ci_saves_for_it`。

### Snapshot test 擴展

為 `generate_report()` / `generate_markdown()` / `print_text_report()` 輸出加入 JSON snapshot 穩定性測試，防止格式意外變更。v2.3.0 已建立 snapshot 基礎設施，可擴展覆蓋範圍。

### test docstring 覆蓋率 lint

新增 pre-commit hook 或 lint script，自動檢查所有 test method 是否有繁體中文 docstring。確保測試意圖一目了然。

### Property-based testing 進一步擴展

v2.6.0 已新增 22 個 Hypothesis tests（RFC 1123, SHA-256, drift, YAML round-trip, kustomization）。進一步擴展方向：將核心 property tests（如 `parseMetricKey` 的 idempotency、`clampDuration` 的 monotonicity）加入。考慮 Go 端的 rapid/gopter property testing。

### Go test `-race` CI 預設化

v2.6.0 Phase .e 發現 3 個 data race（直到 `-race` flag 才偵測到）。v2.7.0 Dev Container Block 已將 exporter + tenant-api 兩組 race test 跑綠（task #9、#10），但 `ci.yml` 預設仍不帶 `-race`。應將 `go test -race` 設為 CI required job（可以 matrix 分 race/no-race 兩軌，保留 no-race 作快速回饋）。

---

## 候選 — Harness Audit v2.7.0 發想（已歸檔）

> 來源：Harness Audit v2.7（local-only，不進 repo）第一輪 + 第二輪 review。
> 這些項目聚焦「防守工具本身的品質和可信度」，與上方測試品質的差異在於：上方是測產品程式碼的測試，這裡是測「測試工具」的測試。
>
> **v2.7.0 進度**：TRK-006 曾在 v2.7.0 加過 local 的 `make test-skip-audit`（BUDGET=5），但從未接上 CI，實際 skip 數早已遠超 budget，#4966 已移除該目標。其他項目 TRK-001~TRK-005、TRK-007~TRK-009 仍為候選，延續至 v2.8.0。

### TRK-001: `check_noqa_hygiene.py` — noqa/nosec 必要性驗證
```yaml
id: TRK-001
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


114 個 `# noqa: E402` 目前合理，但隨著程式碼重構 import 順序可能變化，noqa 卻不會自動移除。新增 lint 對每個 noqa 做反向驗證：暫時移除 noqa 後用 ruff/flake8 跑一次，如果不報錯就代表 noqa 已不必要。同理適用於 `# nosec` 和 `# type: ignore`。

**驗收**：`check_noqa_hygiene.py --ci` exit 0 + 至少消除 5 個不必要的 noqa。

### TRK-002: `make test-impact` — 變更影響測試自動縮減
```yaml
id: TRK-002
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


目前 4232 tests 全跑 ~40s，尚可接受。但隨著成長到 8000+ tests 需要基於 `git diff` 的 test impact analysis：改了哪個 module → 只跑對應的 test files。可用 `pytest-testmon` 或自建 import graph analysis（`ast` 掃描 `import` 語句建立 module → test 映射表）。

**前置**：需先建立 module → test 映射表（或直接整合 `pytest-testmon`）。
**驗收**：`make test-impact` 在只改 1 支工具時執行時間 <10s。

### TRK-003: Pre-commit hook CI gate
```yaml
id: TRK-003
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


目前 pre-commit hooks 只在本地 commit 時跑。如果 agent 用了 `--no-verify`（雖然規則禁止），CI 不會補跑 `pre-commit run --all-files`。新增 CI job 跑全量 pre-commit hooks 作為 PR required check。

**注意**：`ci.yml` 的 lint job 已跑部分 hooks，但不是全量。差異：bilingual-structure-check、jsx-i18n-check、doc-links-check 等 auto hooks 在 CI 未列出。

**驗收**：CI 有一個 job 跑 `pre-commit run --all-files`，作為 required check。

### TRK-004: Lint tool self-test framework（negative fixtures）
```yaml
id: TRK-004
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


每支 lint tool 目前靠對整個 repo 跑 `--ci` 來驗證。但如果 repo 碰巧符合所有規則，lint 的 error detection 邏輯從未被測試。例如 `check_bilingual_content.py` 在 repo 全 pass 時，我們無法確認它真的能偵測到 CJK ratio 超標。

**方案**：建立 `tests/fixtures/lint-negative/` 目錄，放故意有 error 的檔案（如一個 .en.md 含 50% CJK），每支 lint tool 的 pytest 用這些 fixtures 確認能正確偵測問題。

**驗收**：每支 auto hook 的 lint tool 至少有 1 個 negative fixture test。

### TRK-005: `check_test_isolation.py` — 測試隔離驗證
```yaml
id: TRK-005
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


跑 `pytest --randomly` 驗證 tests 之間沒有隱式依賴（例如 test A 寫了檔案、test B 依賴它存在）。防止「順序跑全過，亂序跑就 fail」的隱藏耦合。

**前置**：安裝 `pytest-randomly`。
**驗收**：`pytest --randomly -x` 連跑 3 次（不同 seed）全部通過。

### TRK-006: Skip budget CI gate
```yaml
id: TRK-006
tracking_kind: dx
status: in-progress
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


原本的 local target `make test-skip-audit`（BUDGET=5）從未接上 CI，量測時全套 skip 數已遠超 5，該目標在 #4966 移除。若要重啟本項，需先依實測 skip 數重訂 budget（或改為逐條列管 skip 原因），再接成 CI step。

**注意**：CI 環境和 local 的 skip count 會因依賴差異而不同，需分別設定。

**驗收**：CI 中有 skip budget step，skip count > budget 時 job fail。

### TRK-007: Lint test coverage 補齊（18 支缺測試）
```yaml
id: TRK-007
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


Harness Audit R2 發現 33 支 lint 工具中 18 支沒有對應 `test_*.py`。優先補 auto hook 中的高風險工具：

| 優先級 | 工具 | 行數 | 風險 |
|--------|------|------|------|
| P0 | `validate_docs_versions.py` | 1,089 | 最大 lint 工具，邏輯複雜 |
| P0 | `check_head_blob_hygiene.py` | 447 | 安全底線工具 |
| P1 | `lint_jsx_babel.py`（#3669 起由 `lint_jsx_syntax.py`／`check_jsx_linecount.py` 取代） | 302 | auto hook，Babel 相容性 |
| P1 | `check_bilingual_structure.py` | 371 | auto hook |
| P1 | `check_jsx_i18n.py` | 291 | auto hook |
| P2 | `check_build_completeness.py` | 133 | auto hook |
| P2 | `detect_sed_damage.py` | 101 | auto hook |
| P2 | `fix_file_hygiene.py` | 81 | auto hook，auto-fixer |
| P3 | 其餘 9 支 manual hooks | — | 低風險，可後續批次補 |

每支至少一個 positive test（`--ci` exit 0）+ 一個 negative test（故意觸發 error）。

**前置依賴**：TRK-004（negative fixtures 目錄建立後可共用）。
**驗收**：auto hook 的 lint tools 全部有 `test_*.py` + 每支至少 2 tests。

### TRK-008: CI ignore 文件化與 test-map 更新
```yaml
id: TRK-008
tracking_kind: dx
status: proposed
domain: docs
created_at: 2026-04-15
updated_at: 2026-05-13
```


CI 排除的 3 支 test files（`test_property.py`, `test_benchmark.py`, `test_pipeline_integration.py`）已改掛 `slow` marker（#4966）：主 CI 以 `-m "not slow"` 跳過，改由 `nightly-slow-tests.yaml` 每晚跑；`test-map.md` 的 Markers 表記載這個分流。

**驗收**：`test-map.md` 有「CI 排除清單」段落，列出每支被 `--ignore` 的 test 及原因。

### TRK-009: Coverage source 一致性 lint
```yaml
id: TRK-009
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


本次審計修正了 `ci.yml` 中 `--cov=scripts/tools` 覆蓋 pyproject.toml source list 的問題。為防止再次發生，新增 CI step 或 pre-commit hook：解析 `ci.yml` 和 `pyproject.toml`，驗證 CI 的 `--cov` 參數不會覆蓋 pyproject.toml 的 `[tool.coverage.run] source`。

**方案選擇**：
- A（簡單）：CI 中 grep `--cov=` 出現次數 = 0（強制用 pyproject.toml）
- B（精確）：Python script 解析兩邊設定，比對一致性

**驗收**：CI 中不再出現 `--cov=<path>` 模式，或有 lint 自動阻擋。

---

## 候選 — Harness Audit v2.8.0 發想

> **來源**：v2.7.0-final release 收尾過程中累積的「糾錯成本高」系統性問題。每一項都對應一次實際發生的 2+ 小時 back-and-forth，不是假想情境。目標是「讓下一次 minor release 時，這些問題第一次出現就被 harness 攔下，而不是到 PR review 或 tag 前才發現」。
>
> **分類邏輯**：
> - **Flow** — 整個 session / release 流程層級（TRK-010、TRK-014、TRK-015、TRK-017）
> - **Lint** — 靜態檢查 / pre-commit 層級（TRK-012、TRK-013、TRK-016）
> - **Testing Strategy** — 測試設計本身的根因修復（TRK-011、TRK-018）

### TRK-010: Flake 自動重試 CI Policy（不是盲目全域 retry）
```yaml
id: TRK-010
tracking_kind: dx
status: in-progress
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


> **狀態**：tooling 已落地（`flaky-tests.yaml` registry + `scripts/ops/ci_flake_retry.py` wrapper + 27 unit tests）。CI 工作流 wiring 仍為 follow-up — wrapper 必須先在本地驗證一輪 cycle 後再啟用，避免 wrapper bug 反而掩蓋 regression。

**問題來源**：v2.7.0 PR #26 CI 最終 20/20 綠，但 `TestWatchLoop_DebouncedReload_DetectsFileChange`（task #26）第一次跑 fail、第一次 rerun fail、第二次 rerun 33s 才通過。人工 `gh run rerun --failed` 重複三次，佔據 release 最後一小時。全域 retry 會掩蓋真正的新 bug，但完全不 retry 又會讓已知時間相依 test 拖住流程。

**設計**：`.github/workflows/ci.yml` 加 `flaky-tests.yaml` registry，格式：

```yaml
known_flakes:
  - test: "TestWatchLoop_DebouncedReload_DetectsFileChange"
    pattern: "watch_loop_debounced_reload_detects_file_change"
    max_retries: 2
    owner: "@exporter-team"
    tracked_by: "issue #NNN"   # 必須有對應 issue 追蹤根因修復進度
    expire_at: "v2.8.0"        # 過期後 CI 強制失敗，推動根因修復（避免白名單永久累積）
```

CI wrapper 解析該 registry → 只對 matching test 觸發 retry，其餘維持 fail-fast。test 若在 retry 後仍失敗，exit code 同 fail（不掩蓋真實 regression）。

**前置**：需要一個 `scripts/ops/ci_flake_retry.sh` 或改用 `gotestsum --rerun-fails=2 --rerun-fails-tests=<regex>`。

**驗收**：
1. `flaky-tests.yaml` 收錄 `TestWatchLoop_DebouncedReload_DetectsFileChange` + TRK-011 的根因 PR 鏈接
2. v2.7.0 期間 rerun 手動次數的 TP99 from 3 → 0
3. expire_at 過期時 CI 失敗（驅動根因修復）

### TRK-011: Fake-Clock 注入（根因修復 Go 時間相依測試）
```yaml
id: TRK-011
tracking_kind: dx
status: done
domain: exporter
created_at: 2026-04-15
updated_at: 2026-05-13
```


> **狀態**：原始 motivating test (`TestWatchLoop_DebouncedReload_DetectsFileChange`) 已透過更輕量的 `tickOnce()` 抽取 + `debounce=0` synchronous fallback 達成 deterministic（無 clockwork dep）。`flaky-tests.yaml` 已 shrink 到空 — 「root-cause fix → registry shrinks」的設計閉環已驗證。
>
> **後續仍需做**：其他 `_debounce` / `_retry` / `_backoff` 命名的 test 仍可能再撞坑；下次發生時可考慮 clockwork 注入（不一定要在這次 sweep 全做）。本條目暫保留為 *候選*，不是 *進行中*。

**問題來源**：TRK-010 是症狀治療，TRK-011 才是根因。`TestWatchLoop_DebouncedReload_DetectsFileChange` 使用真實 `time.Sleep()` 等 300ms debounce 觸發，在 CI runner 負載浮動時容易 flake。類似問題會出現在未來每一個 `_debounce` / `_retry` / `_backoff` test。

**設計**：導入 `github.com/jonboulle/clockwork` 或 `github.com/benbjohnson/clock`（主流 fake-clock 套件）。將 `pkg/config/watch_loop.go` 的 `time.After(debounceInterval)` 改為接收 `Clock interface` 參數，生產用 real clock，test 用 fake clock 手動 advance。

**建議最小 patch**：

```go
type WatchLoop struct {
    clock clockwork.Clock   // 新欄位，default = clockwork.NewRealClock()
    // ...
}

func (wl *WatchLoop) debounceReload() {
    <-wl.clock.After(wl.debounceInterval)
    // ...
}
```

Test 改寫：

```go
fakeClock := clockwork.NewFakeClock()
wl := NewWatchLoop(WithClock(fakeClock))
// trigger change
fakeClock.Advance(300 * time.Millisecond)
// assert reload triggered
```

**前置**：
- `go get github.com/jonboulle/clockwork` 加入 `exporter/go.mod` 和 `tenant-api/go.mod`
- 盤點其他時間相依 test：`grep -rn "time.Sleep\|time.After" --include="*_test.go"` → 逐步遷移

**驗收**：
1. `TestWatchLoop_DebouncedReload_DetectsFileChange` 執行時間從 300ms+ → <10ms
2. 連續 100 次 `-count=100` run 零 flake
3. TRK-010 的 `expire_at: v2.8.0` 能安全過期

### TRK-012: ADR / 內部連結檔名一致性 Lint
```yaml
id: TRK-012
tracking_kind: dx
status: proposed
domain: docs
created_at: 2026-04-15
updated_at: 2026-05-13
```


**問題來源**：v2.7.0 doc-sync 過程，config-driven.md + .en.md 第一次寫入的連結是 `017-confd-hierarchy.md` + `018-defaults-inheritance-hot-reload.md`，實際檔名是 `016-conf-d-directory-hierarchy-mixed-mode.md` + `017-defaults-yaml-inheritance-dual-hash.md`。`doc-links-check` hook 只檢查 HTTP 連結，**內部相對路徑連結只要 target file 存在就 pass**，但**檔名改版本會漏抓**。

**設計**：新增 `scripts/tools/lint/check_internal_link_filenames.py`：

1. 解析所有 `.md` 檔案的內部連結（markdown 相對路徑格式）
2. 驗證 target file 是否存在（重複 `doc-links-check` 既有功能作為 baseline）
3. **新增**：若 target 位於 `docs/adr/` 或 `docs/design/` 下，檢查連結文字是否與檔名中的關鍵 token 匹配（例如連結文字含「conf-d-directory-hierarchy」但檔名是「confd-hierarchy」時報錯）

**挑戰**：匹配規則容易產生 false positive。建議先採「只對 ADR 目錄啟用，且要求連結 context 內提及 ADR 編號」的保守策略：

```python
# 若連結 context 提及 "ADR-016"，則 target 必須命中 017- 開頭的檔名
```

**前置**：無
**驗收**：把 017/018 連結故意改成錯誤檔名，lint 必須報錯。

### TRK-013: Spoke 文件 Freshness Gate（防「空頭支票」）
```yaml
id: TRK-013
tracking_kind: dx
status: proposed
domain: docs
created_at: 2026-04-15
updated_at: 2026-05-13
```


**問題來源**：v2.7.0 doc audit 發現 `config-driven.md` front-matter 寫 `version: v2.7.0` 但**文件內沒有任何 v2.7.0 specific 內容**（conf.d/、_defaults.yaml、dual-hash、/effective 都沒提）。front-matter 是允諾，body 是空。

**設計**：新增 `scripts/tools/lint/check_spoke_doc_freshness.py`：

1. 讀取 `docs/internal/doc-map.md` 提供的版本 → 重點 features 對照表（新增 data file `docs/internal/version-feature-map.yaml`）：

```yaml
v2.7.0:
  must_mention_if_touched:
    - "config-driven.md": ["conf.d", "_defaults.yaml", "dual-hash", "/effective"]
    - "metrics-architecture.md": ["da_config_scan_duration_seconds", "da_config_reload_trigger_total"]
    - "architecture-and-design.md": ["ADR-016", "ADR-017", "Component Health"]
```

2. 對於 front-matter 標記 `version: v2.7.0` 的 spoke 文件，grep body 必須命中對照表的 N 個關鍵字
3. 命中數 < 門檻 → 報錯「front-matter 宣稱 v2.7.0 但 body 缺乏 v2.7.0 specific 內容」

**前置**：建立 `version-feature-map.yaml`（這是 ongoing 維護檔，每個 minor release 要 append 一節）。
**驗收**：
- v2.7.0 config-driven.md 修正前應該報錯，修正後 pass
- 故意把 config-driven.md body 的 v2.7.0 段落刪掉，lint 必須報錯

### TRK-014: FUSE-side Git Write 防護 Wrapper
```yaml
id: TRK-014
tracking_kind: dx
status: proposed
domain: ops
created_at: 2026-04-15
updated_at: 2026-05-13
```


**問題來源**：CLAUDE.md §2b 規則「不要用 FUSE temp index 做 git commit」是因為 v2.7.0 過程踩過這個坑。目前靠「agent 記得規則」防守，但如果 agent 遺忘或新 session 沒讀 CLAUDE.md，這個陷阱會重現（FUSE 側 `git commit` 產出的 tree 不含修改，silent data loss）。

**設計**：兩層防守：

1. **Shell wrapper** — 在 `/sessions/compassionate-dreamy-hypatia/mnt/vibe-k8s-lab` 下新增 `.git/hooks/pre-commit` 加一行：

```bash
if [[ "$(pwd)" =~ ^/sessions/.*/mnt/ ]] || [[ "$(uname -a)" =~ Linux.*cowork ]]; then
    echo "❌ FUSE-side git commit detected. Use Windows escape hatch instead:" >&2
    echo "   cd C:\\Users\\vencs\\vibe-k8s-lab && git add ... && git commit --no-verify -F _msg.txt" >&2
    exit 1
fi
```

2. **Makefile target** — `make git-preflight` 擴充為偵測「當前是否在 FUSE 側」，若是則直接拒絕 `git commit` / `git add` 操作，並給出 Windows 側正確命令。

**挑戰**：某些 FUSE 操作（`git status` / `git log`）是安全的，只有 `git add` + `commit` + `push` 會踩雷。wrapper 必須白名單而非黑名單。

**前置**：無（都是 local hook + Makefile 修改）
**驗收**：在 FUSE 側打 `git commit` → pre-commit hook 立即擋下，輸出 Windows escape hatch 指令。

### TRK-015: Session 起手式 PATH+PATHEXT Smoke Test
```yaml
id: TRK-015
tracking_kind: dx
status: proposed
domain: ops
created_at: 2026-04-15
updated_at: 2026-05-13
```


**問題來源**：v2.7.0 process 多次 PowerShell `cmd not recognized` / `.bat → git not found` 錯誤，根因是 Desktop Commander + cmd.exe + PowerShell 混用時 PATH + PATHEXT 傳遞不完整（詳見 windows-mcp-playbook §70 LL）。每個 session 起手時都可能重現。

**設計**：新增 `scripts/session-guards/path_smoke.sh`（Linux 側）+ `scripts/session-guards/path_smoke.ps1`（Windows 側），作為 `make session-start` 的第二步驟（繼 `vscode_git_toggle.py off` 之後）：

```bash
# path_smoke.sh — 驗證 cmd.exe + git.exe 可經由 Desktop Commander 呼叫
powershell -NoProfile -Command "
    \$env:PATHEXT = '.COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC;.PY;.PYW'
    \$env:PATH = 'C:\Windows\System32;C:\Windows;C:\Program Files\Git\cmd;C:\Program Files\Git\bin;' + \$env:PATH
    & 'C:\Windows\System32\cmd.exe' /c 'git --version' || exit 1
"
```

輸出：

```
[session-start] PATH smoke OK: cmd.exe + git.exe reachable via Desktop Commander
```

若 smoke fail 則立即給出修復指引（引用 windows-mcp-playbook §70 LL）。

**前置**：確認 `session_start` target 或對應 entrypoint 存在（CLAUDE.md 目前指的是 Agent 起手式，但沒有對應 Makefile target 聚合全部起手動作）。

**驗收**：新 session 首次執行 session-start 時，若 Windows 端缺失任一 git 元件 → smoke 立即報錯，不拖到 commit 時才發現。

### TRK-016: CHANGELOG 計數一致性 Lint（tool count / JSX count / hook count）
```yaml
id: TRK-016
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


**問題來源**：v2.7.0 release 尾端 task #48「Fix CHANGELOG line 50 Python tool count (112→117 / +5 vs 6 items / 共享 6)」——CHANGELOG 寫的工具總數和 README/CLAUDE.md 不一致，amend-push 一次才統一。這類「機械性可驗證的計數」重複漂移是永遠會發生的 bug。

**設計**：新增 `scripts/tools/lint/check_changelog_counts.py`：

1. 解析 CHANGELOG.md 每個 `## vX.Y.Z` section 中的 **所有數字**（regex: `(\d+)\s*個?(工具|hooks?|Rule Pack|JSX|ADR|tests?)`）
2. 對 **最新 released 版本** 的 section：
   - Python 工具總數 = `find scripts/tools -name "*.py" -not -name "_*"` 實際計數（扣除 `_lib_*.py` helpers）
   - JSX 工具總數 = `docs/assets/tool-registry.yaml` 實際條目
   - Pre-commit hook 總數 = `.pre-commit-config.yaml` 解析 auto + manual
   - ADR 總數 = `docs/adr/NNN-*.md` 檔案計數
3. 不一致則報錯，並給出「實際值 vs CHANGELOG 值」diff

**搭配**：README.md / CLAUDE.md 的相同計數也納入驗證。這其實是把 v2.7.0 新增的 `bump_docs.py --check` 擴展到 CHANGELOG。

**前置**：盤點 CHANGELOG 中「機械性可驗證計數」vs「敘述性計數」的分界（例如「新增 6 個場景文件」中的 6 就不該是全域計數，只是 release-local）。

**驗收**：故意把 CHANGELOG v2.7.0 的 `112 個 Python 工具` 改成 117 → lint 報錯；改回 112 → lint pass。

**部分推進（TRK-336 PR2，2026-07-22）**：README.md / CLAUDE.md 的 count 面向已由 `bump_docs --sync-counts --check` 接進 CI Version Consistency job 強制（本項「搭配」段所述）；剩 **CHANGELOG 各 section 內數字解析**（本項主目標）未做。

### TRK-017: Desktop Commander 長命令 Watchdog Wrapper
```yaml
id: TRK-017
tracking_kind: dx
status: proposed
domain: ops
created_at: 2026-04-15
updated_at: 2026-05-13
```


**問題來源**：Desktop Commander MCP 有 60s 硬性 timeout，CI poll / Go test run / benchmark 經常跨越這個門檻。v2.7.0 多次手動改寫為「重導向到檔案 + cat」或拆成多個 <60s 命令（詳見 windows-mcp-playbook §核心原則）。每個 agent 都要重新學習這個技巧。

**設計**：新增 `scripts/ops/dc_watchdog.sh`（或 PowerShell 版）：

```bash
#!/bin/bash
# Usage: dc_watchdog.sh <logfile> <cmd...>
# 在背景跑 cmd，50s 後把 stdout tail 輸出，重導向到 logfile
LOGFILE="$1"; shift
"$@" > "$LOGFILE" 2>&1 &
PID=$!
sleep 50
if kill -0 "$PID" 2>/dev/null; then
    echo "[watchdog] cmd still running after 50s, streaming partial output:"
    tail -n 100 "$LOGFILE"
    echo "[watchdog] background PID=$PID, poll with: tail -f $LOGFILE"
    exit 2
else
    wait "$PID"
    tail -n 200 "$LOGFILE"
    exit $?
fi
```

agent 碰到「可能超過 60s」的命令時一律 `dc_watchdog.sh /tmp/log.txt <cmd>`，避免 timeout 截斷。

**前置**：確認 Desktop Commander 的 timeout 值（60s）不變，否則門檻要調。
**驗收**：一個 70s 的 `sleep 70 && echo done` 經 watchdog 包裝後不被 60s timeout 斬斷（partial output 可見）。

### TRK-018: `engineering:testing-strategy` Skill 驅動的測試設計還債
```yaml
id: TRK-018
tracking_kind: dx
status: proposed
domain: ci
created_at: 2026-04-15
updated_at: 2026-05-13
```


**問題來源**：前述 TRK-010 / TRK-011 是「兩個 test 的局部修復」，但專案有 ~4232 tests，類似 flake 陷阱可能散佈全域。需要一次性用 `engineering:testing-strategy` skill 對測試策略做系統化還債。

**設計**：規劃一個 v2.8.0 Phase，動用 `engineering:testing-strategy` skill 輸出：

1. **時間相依測試清單** — `grep -rn "time.Sleep\|time.After\|time.NewTimer" --include="*_test.go"` 全量盤點，分類（必要 / 可替換為 fake clock / 可替換為 assert eventually）
2. **Test isolation audit** — 跑 `pytest-randomly --randomly-seed=0..10`，記錄 failure 模式
3. **Deadline / timeout conventions** — 為每個測試層級（unit / integration / E2E）訂定標準 deadline（unit <100ms、integration <5s、E2E <60s），超標的 test 必須加 `@pytest.mark.slow` marker
4. **Coverage 黑洞定位** — `pytest --cov` 逐 module 找出 <50% coverage 的 core logic，排優先級補 test

**輸出物**：`docs/internal/testing-strategy-v2.8.0.md`，作為 v2.8.0 Phase A 的 spec。

**前置**：Invoke `engineering:testing-strategy` skill（已在 plugin 中啟用）→ 帶入現有 test 結構 + flake 清單 + coverage 報告作為 context。

**驗收**：spec 文件產出後，每一項都有對應的 HA-* 候選項（或直接進 CHANGELOG）。v2.8.0 關版時 flake 數、test-isolation violation、coverage < 50% 的 module 數量比 v2.7.0 降低 50% 以上。

---

## 候選 — 架構與工程實踐

### scripts/tools 共用函式庫擴充

v2.3.0 完成四子模組拆分（#5021 退役了原本的門面模組，各工具直接 import 子模組）。下一步將散落在多個工具中的重複 pattern 收進子模組：common argparse setup（`--prometheus-url`, `--config-dir` 等標準參數）、ConfigMap patch helper。

### Python 大型工具結構瘦身（持續改善）

**v2.6.0 已完成**：`generate_alertmanager_routes.py`（21 helpers extracted）+ `init_project.py`（6 helpers extracted）。

**v2.7.0 進度**：未推進，且 `scaffold_tenant.py` 於 v2.9.0 新增 `--topology=1:N`、`--mapping-instance`、`--mapping-filter`、`--routing-profile` 參數後反而略為增長；`validate_docs_versions.py` 同理（1,032 → 1,109 行，因加入歷史版本 skip 規則）。**重新確認：大型工具的「每次小改」會讓瘦身壓力持續累積，必須排入 minor release 的明確 phase 才會發生。**

**殘留**：3 支 1,000+ 行工具待重構：

| 工具 | 行數（v2.7.0） | 建議方向 | 時機 |
|------|------|---------|------|
| `scaffold_tenant.py` | 1,153 | template generation 與 file I/O 分離；topology/mapping/routing-profile 三個子命令應考慮拆為獨立 CLI | v2.8.0 |
| `onboard_platform.py` | 1,131 | 與 `init_project.py` 有功能重疊，評估合併 | v2.8.0 |
| `validate_docs_versions.py` | 1,109 | 拆出 version pattern registry 為獨立 YAML data file；historical planning skip 邏輯獨立成 helper module | v2.8.0 |

### 錯誤訊息衛生化 Policy 文件化

v2.6.0 Lesson Learned：所有外部 API client 的 error response 處理應有統一 policy。撰寫 `docs/internal/error-handling-policy.md`，定義「log full body, return status code only」原則，供未來新增 provider 遵循。

---

## 候選 — v2.6.0 開發過程新發現

### GitLab Tracker Rate Limit 防護

v2.6.0 Phase .e 實作 GitLab MR 支援，但 tracker sync 失敗時無 exponential backoff。自託管 GitLab 的 Rate Limit 可能較嚴。短期新增 `TA_TRACKER_SYNC_INTERVAL` 環境變數；中期實作 exponential backoff with jitter。

### CI/CD Pipeline 狀態透傳

PR/MR 建立後 CI 驗證結果未回傳 UI。Domain Expert 無法在 Portal 內得知 PR 的 CI Status Check 狀態。未來 UI 應顯示「等待合併（CI 驗證失敗）」等狀態。需 GitHub Check Runs API / GitLab Pipeline API 整合。

### tenant-manager.jsx Design Token 全面遷移

v2.6.0 Phase .a0 消除了 hardcoded hex colors，但 font-size 和 spacing 仍有 27+ 處 hardcoded px 值。需全面遷移至 `var(--da-*)` tokens。

### Slider/Input 控件 Token 標準化

roi-calculator（採用效益與遷移效益兩個分頁）的 slider thumb/track 使用 hardcoded 6px/18px。需新增表單控件專用 tokens（`--da-form-slider-track-height`、`--da-form-slider-thumb-size`）。

### GitLab Token 安全建議強化

v2.6.0-final 外部審查指出：GitLab `api` scope token 等同專案最高權限。ADR-011 應新增「強烈建議綁定 Bot Account / Project Access Token，不使用個人 PAT」的安全提醒。

### WritePR git push 失敗處理

v2.6.0 Phase .c-R2 發現 WritePR git push 失敗後仍回傳 PRWriteResult。應在 push 失敗時 rollback 並回傳 error，而非靜默成功。

---

## 候選 — CI/CD 改善

### Release automation

各版號線（清單見 `release.yaml` 的 `on.push.tags`，另加平台 `v*`）的 tag + GitHub Release 仍是手動流程。可用 GitHub Actions 監聽 tag push 自動觸發 Release Notes 產生（基於 CHANGELOG section）和 OCI image build/push。v2.3.0 CI matrix 已到位，為自動化提供基礎。

### dependabot / renovate

**Renovate 已導入（#902 L3，self-hosted）。** ⚠️ #1354 起另開 `github-actions`／`dockerfile`／`devcontainer` 三個內建 manager（各一支 grouped PR；哪些 pin 刻意排除、由誰升，見 [`toolchain-versions.md`](toolchain-versions.md)「誰負責升」一節）；下文描述的是 #902 L3 當時的映像範圍。 `renovate.json`（`enabledManagers: custom.regex`，3 個 customManager 涵蓋 14 個 #902 L2 pinned 映像的 tag+digest，annotation 錨定 split-knob chart）+ `.github/workflows/renovate.yaml`（週排程 + `workflow_dispatch` dry-run）。Offline 守門 `tests/ops/test_renovate_config.py`（regex 真匹配 + 14 完整覆蓋 + matrix==deploy depName 一致，讓 Renovate bump 兩邊一起動、drift-guard 保綠）。**這關閉了 L1+L2 的 toil loop**：digest 凍結後 nightly 掃描無法靠上游 tag-patch 自動 close，由 Renovate 定期重解 digest（並 bump tag）。

**啟用步驟（owner，一次性）**：(1) 建 fine-grained PAT（Contents + Pull requests + **Workflows**: read/write——Workflows 必須，因為 Renovate 會改 `nightly-image-scan.yaml` 這個 `.github/workflows/` 檔，GitHub 拒絕無 workflow scope 的 token 動 workflow 檔）；(2) repo Settings → Secrets and variables → Actions 加 `RENOVATE_TOKEN`；(3) Actions → Renovate → Run workflow，**Dry run=true** 先讀 log 驗證；(4) 確認無誤後讓週排程接手。⚠️ **必須用 PAT 而非 GITHUB_TOKEN**——否則 Renovate 的 PR 不會觸發其他 workflow 的 CI（drift-guard 安全網失效）。選 self-hosted 而非 Mend-hosted app：本 repo 全鏈自管/pin，不授權外部 SaaS 寫入，且 self-hosted 是下方 Category B 的必要路徑。若 Docker Hub 匿名 lookup 撞 rate limit（GH runner 共享 IP，nightly scan 已為 pull 加過 `DOCKERHUB_USERNAME`），在 `renovate.json` 加 `hostRules`（`matchHost: docker.io` + token）即可——dry-run log 會先浮現。**⚠️ PAT 365 天會過期**：fine-grained PAT 上限 365 天，過期後 secret 實體還在（workflow 的 token-presence guard 仍綠）但 Renovate 撞 401、排程 run 紅燈卻無人看 → digest 靜默重新凍結（workflow 的 `Explain a likely failure cause` step 讓紅 run 自我解釋；#902 L1 nightly scan 是慢速兜底——凍結的 digest 累積 CVE）。**長期解（defer，Category B/C 前做）**：PAT 換成 GitHub App token（`actions/create-github-app-token`，1 小時壽命、永不過期、PR 掛 `renovate[bot]` 身分而非 owner 個人帳號，權責切分更清晰）。

**待擴充（同一份 `renovate.json` 增量加 manager，各有 trigger）：**

- **C — lang-deps（Python / Go / npm）**：⚠️ Go 已落地（[#5010](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5010)，只限 `components/**`、不含 da-read，一支每月 `Go modules` PR；範圍與排除見 [`toolchain-versions.md`](toolchain-versions.md)「誰負責升」）；pip 的 ci-constraints 已改成由 `requirements/ci.in` 經 uv 編出的鎖檔（#5011；交給 Renovate 的 pip-compile manager 與否另評），npm 維持手動（owner 2026-12-19 裁決）。PAT 換 GitHub App token 不是前置（另開 #5019）。原 backlog 項，CI matrix 穩定後導入（把 `pip_requirements`/`gomod`/`npm` 加進 `enabledManagers`）。確保安全修補及時套用。**勿與 image 綁同一 PR**：image group 是 `matchDatasources: ["docker"]`、lang-deps 為不同 datasource 自然分流；導入時走 **domain-based grouping**（如 `monitoring-images` / `backend-deps` / `frontend-deps` 各自 PR），在 review noise 與 bisection 可除錯性間取平衡——目前 14 image 併一 PR 是合理 ROI，但混入 lang-deps 後單一紅燈會難定位是哪個升級（外部 review）。
- **B — 下載工具的 version+SHA-256 連動。** repo 對下載的第三方工具走「download + `scripts/ops/_verify_download.sh` 驗 pinned SHA-256」（hadolint / promtool / pint / kube-linter / vector @ `ci.yml`；golangci-lint @ `validate.yaml`；政策見 #849/#851）。Renovate 預設只 bump 版號字串、不重算 SHA → 升級 PR 會在 `_verify_download.sh` 紅燈、自動升級斷鏈。**解法需 self-hosted `postUpgradeTasks`**（升級後跑腳本重算 SHA 寫回——hosted app 做不到，故 L3 選 self-hosted）+ 客製 `customManagers` 讀對應 release `checksums.txt` 的 datasource 同步 `*_SHA256`。

  > ⚠️ **golangci-lint 額外陷阱（#914 對抗 review 已驗證）**：它現在驗的是 **`install.sh`**，而官方 release 的 `checksums.txt` **只列 binary tarball 的 SHA、不含 `install.sh`**（v2.12.2 實測：`install.sh` 0 筆、`golangci-lint-2.12.2-linux-amd64.tar.gz` 有）。所以 Renovate **無法**靠 release checksums 更新 install.sh 的 hash。**Category B 落地前須先把 golangci-lint 改成直接下載 binary tarball**（`golangci-lint-<ver>-linux-amd64.tar.gz`，其 SHA 必在官方 checksums），即可用 Renovate 內建 datasource 無縫同步——hadolint/promtool/pint/kube-linter 本來就下載 binary、無此問題。

### CI caching 策略

pip cache、Go module cache、pre-commit environment cache。減少 CI 重複安裝時間，預計 CI 執行時間降低 30-50%。

---

## 候選 — Go threshold-exporter 效能

> v2.3.0 已完成：Config Info Metric、WatchLoop integration test、resolveConfigPath test、Fail-Safe Reload E2E、detectConfigSource 四情測試。以下為後續可探索的方向。

### 並行化 scanDirFileHashes

v2.1.0 嘗試 goroutine pool（8 workers）但因 goroutine 建立/channel 同步開銷在 tmpfs/overlayfs 上反而變慢而回退。未來若部署在高延遲儲存（NFS/EBS）上可重新評估。需要 benchmark 在真實 disk 上驗證 break-even point。

### YAML 解析並行化

`fullDirLoad` 遍歷 1000 個 YAML 檔做 `yaml.Unmarshal` 是 CPU-bound。可用 goroutine pool 並行解析（每個檔案獨立），預期在 multi-core CPU 上 FullDirLoad 加速 2-4×。需注意 `applyBoundaryRules` 寫入共享 map 的 race。

### Persistent merged config（增量 patch 擴展至 _defaults）

v2.1.0 的 incremental merge 只處理 tenant 檔變動。當 `_defaults.yaml` 或 `_profiles.yaml` 變動時仍走 full merge。可維護 persistent merged config + dependency graph，實現全路徑 incremental merge。複雜度較高，ROI 需評估（defaults 變動頻率遠低於 tenant）。
