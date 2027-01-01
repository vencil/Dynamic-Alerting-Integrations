---
title: "Hook / Skill 邊界稽核矩陣"
tags: [internal, dx, governance, ai-agent]
audience: [ai-agents, maintainers]
verified-at: 2026-06-09
lang: zh
---

# Hook / Skill 邊界稽核矩陣

回答一個問題：**這件事會有機器擋我，還是得自己記得？** 改動前先查，免得以為有人擋、結果到 CI 才紅或被退件。

機器擋不到、要定期做的檢查見 [`quarterly-audit-sop.md`](quarterly-audit-sop.md)。

| 誰負責 | 意思 | 你要做什麼 |
|---|---|---|
| 🔧 hook | commit、push 或 agent 執行工具時自動擋 | 不必重做；失敗時照 stderr 修 |
| ⚙️ 只在 CI | 本地沒有 hook | 改到對應輸入時，先在本地跑一次 |
| 🧠 skill／文件 | 只有文字規則 | 自己套用 |
| 👁️ reviewer | 靠人工 review | 自己檢查，否則 review 才被退 |

| 我想知道 | 看哪節 |
|---|---|
| push 會被什麼擋 | [§1](#1-pre-push-gates--由-prepush_dispatchsh-執行) |
| Claude Code 執行工具時的守衛，與它們管不到什麼 | [§2](#2-pretooluse-session-guards--只在-project-root--本-repo-時生效) |
| commit 時跑哪些 hook | [§3](#3-pre-commit-auto-hooks--commit-時自動) |
| 哪些檢查要自己手動跑 | [§4](#4-pre-commit-manual-hooks--要手動觸發)、[§4.5](#45-ci-only-gates--本地沒有-hook) |
| 哪裡沒有機器守 | [§7](#7-overlap--漏接) |

## 1. Pre-push gates — 由 `prepush_dispatch.sh` 執行

三支守衛（擋直推 main、要求 preflight marker、mkdocs strict）、安裝方式與怎麼確認有接上，見 [dev-rules §12](dev-rules.md#12-branch--pr-流程禁止直推-main)。它們不是 pre-commit hook，設定檔裡找不到。

自動安裝守衛的只有兩處：雲端 session 的 `.claude/hooks/session-start.sh`，以及其他 session 的 `session-init.py`。啟動後才 `add_repo` 進來的 web session 兩個都不跑，要自己裝。

## 2. PreToolUse session-guards — 只在 project root ＝ 本 repo 時生效

`.claude/settings.json` 每個 event 只掛一個入口 `dispatch.py`，由它依 [`_registry.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/session-guards/_registry.py) 的順序執行。任一支 block 就 block。各支的細節與邊界寫在自己的檔頭（`scripts/session-guards/`）。

| Guard | 觸發 | 做什麼 |
|---|---|---|
| `session-init.py` | 第一次 `Bash`/`Write`/`Edit`/`MultiEdit` | 每個 session 一次：關掉 VS Code 的背景 Git，本機 session 再裝 commit-msg 與 pre-push 守衛（裝不成會告訴模型） |
| `preflight_bash.py` | 每次 `Bash`/`Write` | 擋掛載路徑上的就地編輯（dev-rules #11）：`sed -i`、`perl -i`，包在 `xargs`、`find -exec`、`bash -c` 裡的也算。另擋白名單外的 `_*.bat`／`_*.ps1`／`_*.cmd` |
| `skill_usage.py` | 每次 `Skill` | 記錄 skill 使用次數，`--stats` 供每季稽核 |
| `paths_map.py` | 每次 `Edit`/`Write`/`MultiEdit`/`Bash` | 命中 `.agents/paths-map.json` 時，提示先讀哪一節 |
| `stop_evidence.py` | `Stop` | 最後一則訊息有宣稱、卻沒有本回合跑過的指令當證據，就擋一次 |

`tests/lint/test_check_session_guard_liveness.py` 比對這張表與 `_registry.py`，只改一邊會紅。

**管不到的情況**：

- 啟動時沒掛 repo、事後才 `add_repo` 的 web session：整份 `.claude/settings.json` 不載入，上表全部不生效。先查 `/tmp/vibe-session-start-hook.ran` 在不在。
- `PowerShell` 工具與 MCP 的寫入工具不觸發這些守衛。
- `preflight_bash.py` 看不到 shell 展開後才知道的目標（變數、`$(…)`）；payload 沒有 `cwd` 時，相對路徑放行。
- `paths_map.py` 看不到 Bash 即將新建的檔案。
- `stop_evidence.py` 不管子代理；子代理跑的指令也不算本回合證據。

**守衛自己壞掉時**：單支 crash 會在 stderr 報出並跳過，其餘照跑；找不到直譯器時會明說。接線錯誤由 `session-guard-liveness-check` 在 commit 時擋。

**新增 hook 或守衛時，失敗要往哪邊倒**：

| 策略 | 用在 | 理由 |
|---|---|---|
| fail-open | lint、格式化 | 壞掉的 lint 不該卡死日常作業 |
| fail-loud（說出來，不擋） | session guards、檔案衛生 | 全部擋死會讓 session 無法工作，而損害可用 git 復原 |
| fail-closed（exit 2） | secret 外洩這類安全檢查 | 損害無法復原 |

驗收要附**真實觸發的證據**（在真的 session 裡觸發、看得到輸出），不能只有 code review。

## 3. Pre-commit auto hooks — commit 時自動

這裡不列清單，直接查來源：

| 想知道 | 查這裡 |
|---|---|
| 有哪些 hook、管哪些檔 | [`.pre-commit-config.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.pre-commit-config.yaml) |
| 某支 hook 查什麼、怎麼豁免 | 它 `entry` 指到的腳本檔頭 |
| CI 的 Lint job 逐支跑哪些 | `python3 scripts/ops/ci_lint_hooks.py --list` |
| 其他 hook 在 CI 哪裡跑 | [`precommit-ci-ledger.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/lint/precommit-ci-ledger.yaml)（`tests/lint/test_precommit_ci_ledger.py` 要求每支都有著落） |

容易誤會的幾點：

- commit 時只掃 staged 檔。其他檔的舊問題要 `pre-commit run --all-files` 才看得到。
- 單項變更寫 `changelog.d/` 片段。`CHANGELOG.md` 只放每一版的重點，標題不是 `## vYYYY.M.N` 會被 `changelog-format` 擋下。
- `workflow-path-filter-check` 只比對已提交的讀檔量測（`.github/path-traces/`）。「CI 實際讀到的檔都在 path filter 裡」由各 workflow 的最後一步在執行時檢查。
- `playwright-lint` 需要 `tests/e2e/node_modules`。

## 4. Pre-commit manual hooks — 要手動觸發

commit 時**不會**跑，`make lint-docs` 也不跑；CI 會擋。觸發：`pre-commit run <hook id> --hook-stage manual --all-files`。

| hook id | 查什麼 | 何時跑 |
|---|---|---|
| `iac-helm-sast-check` | Helm chart 渲染後的安全設定 | 改 `helm/` 後 |
| `k8s-manifests-sast-check` | `k8s/` 原始 manifest 的安全設定 | 改 `k8s/` 後 |
| `schema-check` | 由 registry 產生的保留 key 清單是否最新 | 改保留 key 的 registry 或它的產出檔後 |
| `path-metadata-consistency-check` | conf.d 的目錄路徑與 `_metadata` 是否矛盾 | 搬動 conf.d 的檔案後 |
| `playwright-e2e` | portal E2E smoke | 改 portal 後 |

這張表的 hook id 由 `tests/lint/test_precommit_ci_ledger.py` 與設定檔比對。

## 4.5 CI-only gates — 本地沒有 hook

只列最常被誤以為 commit 時會擋的。

| 檢查 | 何時先在本地跑 | 指令 |
|---|---|---|
| AST 安全檢查 | 改 `scripts/tools/**` | `pytest tests/shared/test_sast.py` |
| bandit（不是必要檢查） | 改任何 Python 檔 | `bandit -c bandit.yaml -r . -ll -ii` |
| 工具結束碼、`--help` 雙語 | 改工具 CLI 或 help | `pytest tests/shared/test_tool_exit_codes.py tests/shared/test_bilingual_help_contract.py` |
| dev-rules.md 的 hook 計數 | 增刪 pre-commit hook | `make version-check`（不符時用 `make sync-counts` 寫回） |
| OpenAPI spec、錯誤契約 | 改 tenant-api 的 handler 標註、**標註可達的任何 struct**（`internal/rbac`、`internal/platform`、`internal/federation/fedpolicy` 也在內）、`internal/errcode`、錯誤種類表，或 handler／middleware 直接寫出的錯誤回應 | `make api-docs` |
| tenant-api 契約測試 | 改 tenant-api 的 API | `make contract-test` |
| 執行期 encoding 檢查 | 改讀寫檔案的 Python | `PYTHONWARNDEFAULTENCODING=1 pytest tests/`（沒設變數時不生效，結尾會印 `encoding gate: INACTIVE`） |

- OpenAPI 沒更新時，CI 紅在 `go-tests-tenant-api` 的「Verify the generated files are up-to-date」步驟，看起來像 Go 測試失敗。
- encoding 檢查只看得到測試實際走到的路徑；`subprocess` 的文字模式與子行程裡的程式不在內。

## 7. Overlap / 漏接

### 刻意重複的

- **Commit trailer**：dev-rules §P1 與 `AGENTS.md` 都有，沒有東西會擋；`check_planning_status_sync.py` 在 CI 只警告。
- **`sed -i`**：文字規則之外，`preflight_bash.py`（執行前）與 `sed-damage-guard`（commit 時）各擋一次；web session 沒載入設定時只剩後者。
- **文中提到的東西要真的存在**：三支檢查各管一塊，沒有一支看全 repo。

  | 檢查 | 看什麼 |
  |---|---|
  | `tests/ops/test_wrapped_path_references.py` | 全 repo 折行後的路徑 |
  | `tests/shared/test_mutation_catalog.py::TestKillTestNamesAnchored` | mutation catalog 的測試名 |
  | `check_dev_rules_enforcement.py` | `dev-rules.md` 的 hook 名 |

  註解、docstring 與其他散文裡寫錯的測試名，沒有機器擋。

### 漏接：沒有機器守，或只在某些環境有效

| 項目 | 風險 | 怎麼補 |
|---|---|---|
| 推銷語言（dev-rules #6） | 寫進 repo 才被退 | 👁️ review |
| 架構圖 drift（Mermaid、C4） | 程式改了、圖沒改 | 👁️ dev-rules #4 與 review |
| IaC 跨檔牽動 | 改了 selector，漏改 NetworkPolicy 或 ServiceMonitor | 🧠 `vibe-subagent-review`；單檔問題由[容器 SAST](iac-lint-baseline.md) 擋 |
| 多輪修正不收斂 | 每輪都多出沒審過的改動 | 🧠 `vibe-converge`；`make converge-status` 只觀測，刻意不擋 |
| `gen-agent-adapters-check` 只比對產物與來源 | skill 內容寫錯照樣過 | 👁️ review |
| spec 的 `test.skip()`／`test.fixme()` 治理 | 沒裝 `tests/e2e/node_modules` 的 worktree 跑不了 `playwright-lint` | CI 有同一支檢查，但不是必要檢查 |
| session guards | web session 沒載入設定時全部不生效（§2），畫面上看不出來 | 先查 marker 檔 |
| `tools/portal/CLAUDE.md` 的子目錄指示 | 只有 Read 工具讀該目錄時才帶入，用 `cat` 不會 | 動 portal 前自己讀 `tools/portal/AGENTS.md` |

判斷「有沒有 hook 在擋」時，除了 hook 存不存在，也要確認依賴裝了沒、設定載入了沒、這種叫用方式會不會觸發它。
