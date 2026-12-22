---
title: "Tests — 起手式速查"
purpose: |
  這份是 contributor 第一次進 tests/ 看的 README——目的是 30 秒內回答：
  「我要寫的測試該擺哪、怎麼跑、會不會被 CI 跑到」。

  深入內容（factory 清單、E2E 矩陣、CI job 細節、debug 流程）請看 doc-map：
    - docs/internal/test-map.md       — 目錄結構 + factory inventory + marker 表
    - docs/internal/testing-playbook.md — 排錯手冊（CI flake / Go race / Playwright timeout）
    - docs/internal/test-coverage-matrix.md — 功能域覆蓋矩陣 + benchmark 對照
audience: [contributors, ai-agent]
lang: zh
---

# Tests — 起手式速查

## 目錄結構（一張圖）

只列寫測試時最常碰到的目錄，不是完整清單（完整的以 `ls tests/` 為準）。

```
tests/
├── conftest.py / factories.py    # 全域 sys.path + factory helpers
├── ops/                           # scripts/tools/ops 對應 unit tests
├── dx/                            # scripts/tools/dx 對應 unit tests
├── lint/                          # scripts/tools/lint 對應 unit tests
├── shared/                        # 跨類別 / 基礎設施 / property-based
├── e2e/                           # Playwright E2E (TypeScript)
│   └── fixtures/                 # diagnostic-matchers / axe-helper / mocks
├── e2e-bench/                    # Playwright E2E benchmark (有自己的 README)
├── fixtures/                     # Python 共用測試資料
├── golden/                       # Golden file 比對基準
├── manual/                       # 手動跑的真叢集驗證腳本（不被 pytest 收集，CI 不跑）
└── snapshots/                    # JSON 快照（help 全文 .snap 已改結構契約）
```

Go 測試**不在** `tests/`，而是與被測程式碼同目錄：
- `components/tenant-api/internal/*/[*]_test.go`
- `components/threshold-exporter/app/*_test.go`

## 怎麼跑（local cheat sheet）

| 想做什麼 | 指令 |
|---------|------|
| 跑全部 Python 測試 | `make test`（xdist 平行；worker 數走 `PYTEST_WORKERS`，預設 `auto`、不分平台，可 `make test PYTEST_WORKERS=6` 覆蓋） |
| 跑特定測試 | `make test ARGS="-k <pattern>"` |
| 在 dev container 跑 | `make dc-test`（`-n auto`；單檔 debug 用 `make dc-test ARGS="-n 0 tests/ops/test_foo.py"`） |
| 看覆蓋率 | `make coverage`（HTML：`ARGS="--html"`） |
| 跑 Playwright E2E | `make test-e2e` |
| 跑 Playwright 單一 spec | `make test-e2e ARGS="saved-views.spec.ts"` |
| 跑 Vitest portal 單元測試 | `make test-portal` |
| Build portal ESM bundles | `make portal-build` |
| 跑 Go 測試 | `make dc-go-test`（沒裝 Go 的本機，例如 Windows host，必須走 dev container；見下方〈執行環境〉） |

**執行環境**：Python tests 不必進 dev container 也能直接跑；Go tests 在沒裝 Go 的本機**只能在 dev container 內**跑（`make dc-go-test` 或 `docker exec vibe-dev-container go test ...`）；CI runner 與裝了 Go 的環境可直接 `go test`。

## CI 對應（哪個 job 跑哪個目錄）

| Job (workflow) | 跑什麼 |
|---------------|--------|
| `Python Tests` (ci.yml) | 聚合 gate（恆回報的 required check 名）；實跑在 `Python Tests — run (K/N)` 這組平行分片（N 以 `ci.yml` 的 matrix 為準，`tests/ops/test_ci_pytest_shards.py` 守住）：`pytest tests/ --shard=K/N --cov`（`tests/_shard.py` 分配，各片互斥且合起來是整棵樹：`Python Tests — plan` 拿得到 main 上次的 `pytest-timings` artifact 就整個檔依耗時最重先放，拿不到就以 nodeid 的 crc32 分配，#5052），以 `-m "not slow"` 跳過 `slow` 標記的測試（見下）。coverage 走 `COVERAGE_CORE=sysmon`，與測試同一次執行；gate 判定各片都成功後合併 coverage、上傳 `coverage-python` 給 coverage-delta 留言，並套 `pyproject.toml` 的 `fail_under`，低於門檻時必要檢查轉紅（[#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)）。每支 PR 都跑，不設 path gate |
| `Go Tests` (ci.yml) | 聚合 gate（恆回報的 required check 名）；實跑拆成數條 `go-tests-*` leg，一個 module 一條（權威清單是 `ci.yml` 裡這個 gate 的 `needs:`，本表刻意不複述——舊版寫「三腿」時已經漏掉兩條），每支 PR 都跑、不設 path gate（[#3756](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3756)）；任一 leg 不是 `success` gate 就紅 |
| `Smoke Tests (Chromium)` (ci.yml) | 必要檢查，由實跑 job `smoke-tests-run` 直接回報（#1428、[#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)）：`tests/e2e/*.spec.ts`（含 `@visual`），每支 PR 都跑 |
| `Portal Tests` (ci.yml) | `tools/portal/tests/*.test.{ts,tsx}` Vitest 單元測試（ESM Option C；monorepo restructure 後從 tests/portal/ 搬入） |
| `Nightly Race Detector` (nightly-race.yaml) | Go `-race -count=10 -short`，advisory only（`-short` 讓窮舉矩陣跑縮小版；完整矩陣由 PR CI 的 `-race -count=1` 跑，#2977）。每個 module 依上一晚各 package 耗時分片平行跑，`merge` 合併後只解析一次；module 清單與片數在 `scripts/ops/plan_race_shards.py`（#3541） |
| `Nightly Slow Tests` (nightly-slow-tests.yaml) | `pytest tests/ -m slow`，advisory only（schedule／dispatch，不擋 PR） |
| `Lint` (ci.yml) | 未被 `tests/lint/precommit-ci-ledger.yaml` 排除的 pre-commit hook（`scripts/ops/ci_lint_hooks.py`）＋ `make lint-docs`（文件 lint；#5052 起由原本的 `Lint Documentation` 併入） |
| `Visual Regression Baseline Update` (visual-baseline.yaml) | manual `workflow_dispatch`，重產 visual.spec.ts 基線（限 Ubuntu CI） |

**慢測試**：模組層 `pytestmark = pytest.mark.slow` 的測試不在 PR 的 `Python Tests` 跑，改由 `Nightly Slow Tests` 跑；`make test` 全跑。哪些測試是慢的由 marker 決定，不在 workflow 或本檔列路徑——要看清單：`git grep -n "mark.slow" tests/`。

## 我要寫新測試該擺哪？（決策樹）

```
測試 scripts/tools/ops/foo.py?       → tests/ops/test_foo.py
測試 scripts/tools/dx/foo.py?        → tests/dx/test_foo.py
測試 scripts/tools/lint/foo.py?      → tests/lint/test_foo.py
測試跨檔案 / 基礎設施?                → tests/shared/test_<topic>.py
測試 Go 程式碼?                       → 同檔案旁 *_test.go（不在 tests/）
測試使用者操作 portal UI?              → tests/e2e/*.spec.ts
要鎖視覺回歸（pixel-diff baseline）?  → tests/e2e/visual.spec.ts（Ubuntu CI 才能產基線）
要單元測試 portal JSX 元件邏輯?       → tools/portal/tests/<Component>.test.tsx（Vitest，ESM Option C / monorepo restructure 後）
測試前端跨工具效能 / 頁面載入?         → tests/e2e-bench/
```

如果不確定就放 `tests/shared/`，PR review 時再 relocate。

## 共用 fixture / helper

- **Python**：所有 factory 在 `tests/factories.py`（`write_yaml`、`make_tenant_yaml`、`PipelineBuilder` 等，全部有 docstring）。新測試**不要**自己寫 helper，先看 factories.py。
- **要掃「整個 repo」的測試用 `tests/_tree.py::repo_files(".md", "_defaults.yaml", …)`**（`git ls-files` 加 cache），⛔ 不要 `REPO_ROOT.rglob()` 再用 skip set 過濾——那會走進 node_modules 與 `.claude/worktrees`（整份 repo 的副本），慢一個數量級而且會把副本裡的檔案當成本樹的。
- **E2E**：`tests/e2e/fixtures/` 含：
  - `diagnostic-matchers.ts` — `toBeVisibleWithDiagnostics()`，失敗時 dump 所有可見 testid
  - `axe-helper.ts` — WCAG 2.1 AA 檢查（`checkA11y` / `formatA11yViolations` / `waitForPageReady`）
  - `portal-tool-smoke.ts` — `runToolSmokeChecks()`，含 axe 內建
  - mock 慣例：`page.route('**/api/v1/...')`，每 test 在 `loadXxx` 之前 mock

## Test marker 速查

marker 的權威清單是 `pyproject.toml` 的 `[tool.pytest.ini_options] markers`，且開了 `--strict-markers`：沒登記的 marker（含拼錯）是收集錯誤。常用的兩個：

```python
pytestmark = pytest.mark.slow   # PR 的 Python Tests 跳過、nightly 跑、make test 全跑

@pytest.mark.needs_helm         # 沒 helm 時 skip；CI／remote session 下改為失敗
```

## 排錯起手式

CI 失敗或 local flake → 查 [testing-playbook.md](../docs/internal/testing-playbook.md)，常見問題：

- Go race detector flake → §LL §3
- Playwright timeout → §LL §4 / §10
- pytest fixture order issue → §LL §5
- E2E selector regression → §LL §11（cold-start contract）

## 不要做的事

- ⛔ **不要** hardcode tenant id（`db-a` / `db-b`）— 用 factory 產生 random id（dev-rule #2）
- ⛔ **不要**自己寫 helper，先看 `factories.py` / `tests/e2e/fixtures/`
- ⛔ **不要**對沒理由的 `time.Sleep`，用 ticker poll until condition（見 testing-playbook §quiescence-pattern）
- ⛔ **不要**在 Go test 用 `assert.NoError` 在 setup 階段（fail-fast 用 `require.NoError`）
