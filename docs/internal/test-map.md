---
title: "測試架構導覽 (Test Map)"
tags: [testing, navigation, internal]
audience: [maintainers, ai-agent]
version: v2.9.0
lang: zh
---

# 測試架構導覽 (Test Map)

> 測試基礎設施結構與慣例速查，供 AI Agent 與開發者快速掌握測試配置。
>
> **相關文件：** [Testing Playbook](testing-playbook.md)（排錯手冊）· [Benchmark Playbook](benchmark-playbook.md)（方法論、踩坑）· [進階場景與測試覆蓋](test-coverage-matrix.md)（E2E + 功能域矩陣）· [Benchmarks](../benchmarks.md)（效能數據）

## 目錄結構

```
tests/
├── conftest.py          # 全域 sys.path + pytest fixtures
├── factories.py         # 共用 factory helpers + PipelineBuilder
├── ops/                 # scripts/tools/ops 對應測試
├── dx/                  # scripts/tools/dx 對應測試
├── lint/                # scripts/tools/lint 對應測試
├── shared/              # 跨類別 / 基礎設施測試
├── e2e/                 # Playwright E2E 測試
├── fixtures/            # 共用測試資料
├── snapshots/           # 快照基線（JSON / snap）
├── manual/              # 手動跑的真叢集驗證腳本（kind／CSI spike；不被 pytest 收集，也不在 CI 跑）
├── alertmanager-inhibit/ # 手寫 AM config 與產生器 dedup 規則的抑制語意 gate（獨立 Go module）
└── oauth2-proxy/        # tenant-api chart 的 oauth2-proxy 設定檔 gate（獨立 Go module）
```

`alertmanager-inhibit/` 是 Go 測試 module（自帶 `go.mod`，把 alertmanager 依賴隔離在兩個 production module 之外）。它用 Alertmanager 自己的 matcher 實作評估 `try-local/alertmanager.yml`、`k8s/03-monitoring/configmap-alertmanager.yaml`，以及產生器的 severity dedup 規則（`testdata/generated_dedup_inhibit.yaml`，由 `tests/ops/test_generated_dedup_inhibit_fixture.py` 產生並做 drift 檢查；重產跑 `python3 tests/ops/test_generated_dedup_inhibit_fixture.py`）的**實際抑制行為**——`amtool check-config` 只驗語法，對 #1132 那種「語法合法但語意錯、且靜默吃掉通知」的規則全綠。入口 `make test-am-inhibit`；CI 走 `Go Tests` 聚合閘。新增 sentinel／inhibit 規則時（ADR-103 Sentinel+Inhibit paradigm）應同步補一組斷言。

`oauth2-proxy/` 同樣自帶 `go.mod`，把 oauth2-proxy 依賴隔離在 production module 之外，版本釘在 chart 部署的那一版（`TestLibraryVersionIsTheChartImage`）。它 render `helm/tenant-api`，以 oauth2-proxy 自己的 loader、header 注入與分流程式載入產生的設定檔，斷言 client 帶來的身分 header 被清掉、tenant-api 收到的是 session 的值，並以同一個 router 驗 ADR-305 §10 的分流範例（從 ADR 原文讀出）。CI 另以 chart 釘住的 image digest 對同一批檔案跑 `--config-test`（`image_config_test.sh`），再以 tenant-api 的 `config check --kind oauth2-proxy` 讀一次（ADR-305 §9 第 9 項）。入口 `make dc-go-test MOD=oauth2-proxy`；沒有 helm 時 chart 測試 skip，CI 設 `OAUTH2_PROXY_REQUIRE_HELM=1` 讓它變成失敗。

v2.7.0 將 98 個 `test_*.py` 從 `tests/` 根目錄搬入 `ops/` / `dx/` / `lint/` / `shared/` 四個子目錄，與 `scripts/tools/` 的分類對齊。`conftest.py` 和 `factories.py` 留在根目錄，pytest 自動遞迴收集子目錄測試。

## 測試注入 Seam (v2.8.0 後標準)

> **適用範圍：** `components/threshold-exporter/app/*_test.go`（Go package main）。
> metrics／logger／clock 是 `ConfigManager` 建構時就固定的 seam：production 由 `NewConfigManager(path, WithMetrics(...), WithLogger(...), WithClock(...))` 傳入，之後讀取不取鎖。測試可直接在建構時傳 option，或用 `config_seams_test.go` 裡的 test-only setter（`SetMetrics`／`SetLogger`／`SetClock`）——這些 setter 不取鎖，**必須在 WatchLoop、reload、scrape 等任何會在別的 goroutine 讀 manager 的動作開始前呼叫**。寫新測試前**先用對 seam，不要再引入 global swap**；老的 helper 已經刪除。

### 速查決策表

| 測試要驗 | 用 | 不要再用 |
|---|---|---|
| metrics 寫入 | `fresh, _ := freshMetrics(t)` + `NewConfigManager(dir, WithMetrics(fresh))`（或建構後立刻 `m.SetMetrics(fresh)`） | ~~`withIsolatedMetrics(t)`~~（PR #365 移除） |
| log 輸出 | `log.New(&buf, "", 0)` + `WithLogger(testLogger)`（或建構後立刻 `m.SetLogger(testLogger)`） | ~~`log.SetOutput(&buf)`~~（PR #368 移除） |
| WatchLoop / 計時 | `startWatchLoopWithFakeClock(t, m, interval)` + `Advance` + `waitFor(state)` | ~~`time.Sleep` 等 ticker / debounce~~（PR #369 移除 WatchLoop tests） |
| Scanner 直接呼叫 | `scanDirHierarchicalWithMetrics(dir, nil, fresh, nil)` | (legacy `scanDirHierarchical(dir, nil)` 仍 OK) |
| 排程解析（`window:`／`expires:`） | `WithClock(clockwork.NewFakeClockAt(fixedNow))`（或建構後立刻 `m.SetClock(...)`）（`/metrics`、`/config`、values-not-served 都讀 `m.Now()`）；直接解析時傳 `fixedNow` | ~~`time.Now()` 當解析時間點~~（[#3368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3368)） |

⛔ **排程解析一律帶明確時間點，測試不讀牆鐘**（[#3368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3368)）：`pkg/config` 沒有讀 `time.Now()` 的解析入口；`window:` 是左閉右開 `[start, end)`，`"00:00-23:59"` 在 23:59 那一分鐘關閉，讀牆鐘的測試每 1440 次紅一次。

⛔ **載入也一律帶明確時間點**：`expires:` 在載入時決定，`pkg/config` 的載入／合併入口都要呼叫端給時點，零值直接 panic。各入口怎麼給、測試怎麼固定，見下方〈依時點決定的設定：入口與時點〉。

⛔ **`pkg/config` 的檔案分層只准往下引用**（[#4741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4741)）：每個非測試檔在 package 子句上方、與它隔一個空行，以獨立一行 `//config:layer <層>` 宣告所屬層（`value` < `scan` < `merge` < `view`；`*_gen.go` 的那一行由產生器寫出，改產生器而不是改檔）。`TestPkgConfigLayerDirection`（`layer_direction_test.go`，以 `go/types` 解析）要求每檔恰好一層，跨層引用只准同層或往下；方法與欄位算在接收者型別那一層。現存的上行引用列在 `testdata/layer_upward_edges.txt`，只減不增：新出現的上行引用紅，清單裡已不存在的條目也紅（刪掉那行）。新增檔案要宣告層。tenant-api 用到的 `pkg/config` 名字列在 `components/tenant-api/internal/configsurface/testdata/pkgconfig_symbols.txt`，正式碼與只有測試用的分開列；用了清單外的名字、或清單裡有沒人用的名字，都會紅。`default_text_guard_test.go`、`number_reader_guard_test.go` 與 `no_clock_nolint_test.go` 都遞迴掃 `pkg/config` 底下的子目錄，切出子套件後不會漏掃。

⛔ **seam 的另一半在 production 端**：新增 metric 寫入時走既有的 DI 路徑（`m.getMetrics().Foo()`／`c.manager.getMetrics().Foo()`，見 `collector.go`），不要呼叫 package-level 的全域 helper——後者繞過 `SetMetrics(fresh)`，注入 fresh metrics 的測試會看不到那次寫入而假綠。

### 依時點決定的設定：入口與時點

決策與取捨見 [ADR-206](../adr/206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md)；下表是 `pkg/config` 目前的入口。新增會決定 `expires:` 的入口時，在 `must_at_test.go` 的 `TestZeroInstantPanicsAtEveryEntry` 加一列。

| 入口 | 用途 | 時點給在哪 | 沒給時 |
|---|---|---|---|
| `LoadDirAt`、`LoadDirReportAt`、`LoadDirReportWrittenAt`、`LoadDirReportLayersAt` | 掃描並合併整棵樹，差別在附帶多少報告 | 參數 `at` | panic |
| `LoadDirFromScanAt` | 以已經掃好的樹合併 | 參數 `at` | panic |
| `ScopeEffective`、`EffectiveTree`、`EffectiveTreeFromScan` | 一個目錄範圍或整棵樹每個租戶的有效設定 | 參數 `now` | panic |
| `ResolveEffective`、`ResolveEffectiveFromScan` | 單一租戶的有效設定 | 參數 `now` | panic |
| `RootPlatform.Merge` | 一份租戶內容疊在根平台檔上（tenant-api 的讀與寫） | 參數 `at` | panic |
| `KeyRefs` | 哪些檔還寫著某個 metric 的鍵 | 參數 `at` | panic |
| `BuildFlatConfig`、`MergeFlatAt`、`SingleFileAt` | exporter 的合併（目錄、已解碼的多檔、單檔模式） | `FlatBuildInput.At`；其餘是參數 `at` | panic |
| `ScanDirTreeWith` | 掃描目錄，不決定 `expires:` | `ScanOptions.Now`（一個時鐘函式） | 帶 prior 或 observer 時 panic，否則不讀時鐘 |
| `ScanDirTree` | 同上，沒有掃描選項 | 不能給 | 同上 |
| `ResolveAt`、`OperationalStatesAt` 等讀取函式 | 讀出已載入的設定；`window:` 看傳入的時點，閾值的 `expires:` 看載入時點 | 參數 `now` | 不檢查，照零值時點讀 |

- **panic 之前可能先回錯誤**：整棵樹沒有 YAML 檔，或租戶不存在時，`EffectiveTreeFromScan`、`ResolveEffective`、`ResolveEffectiveFromScan` 先回那個錯誤；測零值時要用非空的樹與存在的租戶。
- **測試**：`pkg/config` 裡用 `fixedNow`，掃描用 `fixedClock`／`scanAt`。要讓檔案走「沒變就不重讀」那條路，把 mtime 設在 `fixedNow` 之前。
- **守衛**：`pkg/config`（含測試）由 forbidigo 禁 `time.Now`／`Since`／`Until`，`TestNoForbidigoNolintInPkgConfig` 擋 `//nolint` 繞過。
- **`time.Now()` 只留在組合根**：`package main`（`ConfigManager` 的時鐘）、`cmd/*` 各子命令入口、tenant-api 的請求處理。那裡的測試若以真實時鐘載入，由 `weekly-clock-shift.yaml` 每週以位移後的時鐘找出來。

### 完整 patterns

**Metrics injection** — assert 計數 / histogram bucket：

```go
fresh, _ := freshMetrics(t)
m := NewConfigManager(dir, WithMetrics(fresh))
m.Load()
// assert via fresh.ParseFailures.WithLabelValues("_defaults.yaml")
```

**Logger injection** — assert log 內容：

```go
var buf bytes.Buffer
testLogger := log.New(&buf, "", 0)
m := NewConfigManager(dir, WithLogger(testLogger))
m.Load()
if !strings.Contains(buf.String(), "ERROR: skip unparseable") { ... }
```

**FakeClock for WatchLoop** — assert reload 觸發：

```go
fakeClock, stop := startWatchLoopWithFakeClock(t, m, 50*time.Millisecond)
defer stop()
writeTestYAML(t, ...)                  // mutate filesystem
fakeClock.Advance(50 * time.Millisecond) // fire one tick
if !waitFor(t, 2*time.Second, func() bool {
    return m.GetConfig().Defaults["mysql_connection_usage_percent"] == 95
}) { t.Fatal(...) }
```

### t.Parallel 加入決策

新測試**預設加 `t.Parallel()`**。例外（不加）：
1. 用 `time.Sleep` 等真實時間（`config_debounce_test.go` 的 file header 有解釋為何刻意保留 / `config_slow_write_stress_test.go` 是 timing-stress test）
2. 含 `os.Setenv` / `t.Setenv` / `os.Chdir` 等 process-global mutation
3. 含其他全域 swap（`Metrics.` / `slog.SetDefault` / `log.SetOutput` 等）

加 `t.Parallel` 前先掃函式體有沒有下列字串，有就不加（避免重新引入已知 race）：`os.Setenv`、`os.Unsetenv`、`os.Chdir`、`t.Setenv`、`Metrics.`、`slog.SetDefault`、`withIsolatedMetrics`、`setConfigMetrics`、`log.SetOutput`、`log.SetFlags`。（這份清單原本寫在批次插入用的 codemod 裡，該 codemod 已無呼叫端，#5021 移除。）

### 程式碼指引

| 想找什麼 | 檔案 |
|---|---|
| 建構 option + getter 定義 | `components/threshold-exporter/app/config.go`（`NewConfigManager`、`WithMetrics` / `WithLogger` / `WithClock` + `getMetrics` / `getLogger` / `getClock`） |
| test-only setter | `components/threshold-exporter/app/config_seams_test.go`（`SetMetrics` / `SetLogger` / `SetClock` / `SetFreeOSMemAfterReload`） |
| `freshMetrics(t)` helper | `components/threshold-exporter/app/config_metrics_test.go` |
| `startWatchLoopWithFakeClock(t, m, interval)` helper | `components/threshold-exporter/app/watchloop_test.go` |
| `waitFor(t, d, cond)` poll helper | `components/threshold-exporter/app/config_debounce_test.go` |

## 測試基礎設施

| 檔案 | 職責 |
|------|------|
| `tests/conftest.py` | sys.path 設定 + pytest fixtures（session + function scope）；以 `pytest_plugins` 載入 Hypothesis profile（`tests/_hypothesis_profile.py`，見下）；`pytest_configure` 先從本 checkout 建 da-guard、da-crdecode、da-read（`tests/_go_binaries.py`，刻意在測試開始前建，冷 cache 要數分鐘），CI 裡每個 pytest session 都要設 `VIBE_TEST_GO_BINARIES=build` 或 `skip`（`GITHUB_ACTIONS=true` 且未設定即 usage error；`test_workflow_pytest_declares_go_binaries.py` 在執行前檢查 workflow 步驟；其他值是 usage error） |
| `tests/factories.py` | 所有 factory helpers + PipelineBuilder + mock_http_response（含完整 docstring） |
| `pyproject.toml` | pytest markers + coverage config（`testpaths = ["tests"]` 自動遞迴） |

### Helper 模組

寫測試前先查這張表，不要在測試檔裡另寫一份（例：掃真實 repo 用 `tests/_tree.py` 的 `repo_files()`，不要 `REPO_ROOT.rglob`）。表由各模組 docstring 的第一段產生，新增或改 helper 後跑 `make test-infra-table`；pre-commit 的 `test-infra-table-check` 擋漂移。

<!-- BEGIN GENERATED test-helpers (gen_test_infra_table.py; do not edit by hand) -->
| 檔案 | 用途（取自模組 docstring 第一段） |
|------|------|
| `tests/_builtin_layer.py` | The built-in layer (#3832) as tests see it. |
| `tests/_child_signals.py` | Signal dispositions for a child a test signals (#3249, #3297). |
| `tests/_ci_lint_wiring.py` | Pin "the CI Lint job runs this pre-commit hook by name, and a failure fails it". |
| `tests/_confd_name_table.py` | The conf.d name table's facts a test needs, read from the table (#3206). |
| `tests/_crash_exit_code.py` | A crash is not a named rc 2 (#3092): the test session moves the crash exit code off 2. |
| `tests/_encoding_gate.py` | Runtime gate: product code must not open text files without an encoding. |
| `tests/_exporter_reading.py` | YAML text as the exporter reads it, for tests that check what a tool wrote (ADR-203 §12, #3206). |
| `tests/_git_isolation.py` | A git config for the test session: the host's, with signing off (#3896). |
| `tests/_go_binaries.py` | The session's Go binaries (da-guard, da-crdecode, da-read), built once before any test runs. |
| `tests/_go_build.py` | 測試自建 Go binary 的唯一入口（#3425）：組出呼叫 `scripts/ops/go_build.sh` 的 argv。 |
| `tests/_go_refusal.py` | Go's answer to "does a conf.d tool refuse this tree", for tests (#3206). |
| `tests/_helm.py` | Rendering a chart in a test: the one place `helm template` is spelled (#4966). |
| `tests/_helm_gate.py` | When a missing `helm` is a FAILURE instead of a skip (#1300, #2955). |
| `tests/_hypothesis_profile.py` | The repo-wide Hypothesis settings profile, loaded as a pytest plugin by tests/conftest.py. |
| `tests/_kubectl_fake.py` | A stand-in for the kubectl that `_lib_kubectl.kubectl_run` starts. |
| `tests/_platform_fs.py` | What the host's filesystem can do, and what it raises — per OS, by probing. |
| `tests/_precommit_selection.py` | Config keys that take a pre-commit hook off its files without touching `files:`. |
| `tests/_preflight_checks.py` | Stub every check in ``pr_preflight`` for tests that drive its ``main()``. |
| `tests/_pysource.py` | Parse a Python source file the way the interpreter would read it. |
| `tests/_shard.py` | Deterministic test sharding for CI (`pytest --shard=K/N`). |
| `tests/_tree.py` | Repository-tree enumeration for tests that scan the *real* checkout. |
| `tests/_trivy_contract.py` | The one Trivy scan filter every CI scan of our images uses (#3870). |
| `tests/_vendored_go.py` | Go modules in this tree that are vendored upstream source, not this repo's code. |
| `tests/_workflow_steps.py` | Reading and running workflow `run:` steps the way GitHub does (#3946). |
| `tests/shared/_ast_refs.py` | Every name a module reaches, resolved to the module it came from — ONE resolver, shared by the AST gates that ask "who uses X". |
| `tests/shared/_confd_population.py` | Which `scripts/tools` files read a tenant conf.d — ONE answer, shared. |
| `tests/shared/_crash_runner.py` | Run a tool with an exception injected right after its arguments parse (#3094). |
| `tests/shared/_gha_runner.py` | A port of the GitHub Actions runner's workflow-command parser, for tests that ask "would the runner act on this output?" (#4626). |
| `tests/shared/_go_mutation_pilot.py` | Mutation-test pilot runner for Go-side pure functions across two modules |
| `tests/shared/_json_refs.py` | References to one side of the json module, per file — ONE counter, shared by the two ledgers that ask "who reaches json's encoder / decoder by itself" |
| `tests/shared/_mutation_pilot.py` | Mutation-test pilot runner for the audit's ④ "Better Methods" dimension. |
| `tests/shared/_net_hook_runner.py` | Run an ops tool with an audit hook that logs its network use (#3215). |
| `tests/shared/_nginx_conf.py` | _nginx_conf.py — the portal's nginx configs as nginx reads them (#4527, #4529). |
| `tests/shared/_promql_text_flow.py` | Where PromQL text reaches a text scan under `scripts/tools/` (#4264) — the analysis behind `test_promql_text_boundary.py`. |
| `tests/shared/_report_probe_runner.py` | Run a tool and log every Report it hands back to ``run()`` (#3558). |
| `tests/shared/_stub_upstream.py` | An upstream that answers, for tests that measure something else. |
| `tests/shared/_unfiltered_runner.py` | Run a tool with one of #4626's defences taken off, for the tests that show the tests of that defence are not green for want of a hazard (test_transport_errors_guard). |
| `tests/shared/_yaml_reader_baseline.py` | The registered PyYAML reading points under `scripts/` — the baseline of `test_yaml_reader_boundary.py` (ADR-203 §12, step 12, #3206). |
<!-- END GENERATED test-helpers -->

### Hypothesis deadline 慣例（property-based 測試）

**預設不設 deadline。** `tests/_hypothesis_profile.py`（`tests/conftest.py` 以 `pytest_plugins` 載入）註冊並載入 `vibe` profile（`deadline=None`），所有 `@settings` 未顯式指定 deadline 者一律繼承。

**為什麼**：Hypothesis 預設的 200ms per-example deadline，對**任何碰檔案系統的 example** 量到的是**宿主 I/O 排程**、不是待測性質，而每輪**第一個 example** 還要多付暖機成本；第一次超過門檻、重放時沒有，Hypothesis 就丟 `FlakyFailure: ... Falsified on the first call but did not on a subsequent one`——**時序假象，不是性質被推翻**。`TestFileSha256::test_same_content_same_hash` 斷言「相同內容產生相同 hash」（不可能被證偽）卻會間歇性紅，就是此症狀的證據（實測 290.92ms vs 200ms，重放 2.11ms）。

> 📐 **比例要講清楚，別過度推論**：repo 內的 `@given` property 大多是純函式，碰檔案系統或 YAML 的只佔一小部分（要數：`git grep -c '@given' tests/`）。所以「deadline 對本 repo 普遍無意義」是**錯的**——預設不設，是因為出問題的那一小部分沒辦法靠調數字解決，而不是因為多數測試都碰 I/O。
>
> ⚠️ **重現性也要誠實**：此 flake **只在 Windows 開發機、且機器有負載時**重現；同一台機器閒置時曾連 **14 輪全綠**（原廠 deadline）。Linux 容器 5 輪安靜 + 3 輪 `-n 16` 壓力（各 7235 tests）全綠。**不要把它當成該測試的固定失敗率**。

**deadline 仍然有意義的地方要自己寫上去**：顯式 `@settings(deadline=...)` **會覆蓋** profile（已實測）。`shared/test_property_tools.py` 就靠這點讓純函式（與只用 `monkeypatch` 改環境變數的）property 保留 `deadline=500`，deadline 在那裡表達的是「演算法退化」這個真實性質。

判準（**逐測試套用、不是逐檔案**）：

- **碰 I/O** → 不要設 deadline（吃 profile 預設）
- **純函式且想要效能 tripwire** → 顯式 `@settings(deadline=...)` opt-in

⚠️ 注意這是「**預設不設、想要才 opt-in**」，不是「純函式一律要設」。`tests/ops/test_property_based.py` 的 property（多數是純函式）就**全部**吃預設、不設 deadline——那支檔案從來沒有為了效能而設 deadline 的需求。

⚠️ `shared/test_property_tools.py` 的 `PILOT_SETTINGS`（`deadline=500`）原本是**整檔通用**，其中 3 個 property 其實會 `mktemp` + `write_text` + 讀回（`TestLoadYamlFileProperties::test_round_trip`、`TestIterYamlFilesProperties::test_output_sorted_by_filename`、`TestLatestVersionFromChangelogProperties::test_round_trip`），其中一個實測以 `DeadlineExceeded: Test took 916.75ms, which exceeds the deadline of 500.00ms` 紅過——**同一個根因，只是門檻從 200ms 換成 500ms**（916.75ms 是**單一次量測**，歸屬於該次紅的那一個；另兩個是 AST 掃描識別出的同類別）。這 3 個已改用同檔的 `PILOT_SETTINGS_IO`（`deadline=None`）。

**deadline 移除後還剩什麼**：CI 的 `pytest-timeout`（`--timeout=300`，僅 `ci.yml` 跑 pytest 那一個 step）是 **per-test hang backstop**——粒度比 per-example deadline 粗約 1500 倍、抓不到 deadline 想抓的演算法退化，**是不同保證、不是等價替代**。未 suppress 的測試仍受 `HealthCheck.too_slow` 保護。

**臨時要抓時序問題**：`HYPOTHESIS_PROFILE=strict pytest ...` 還原原廠 200ms。

> ⛔ **strict 只對「沒有顯式 deadline」的測試有效。** `test_property_tools.py` 的 property **全部**都設了 deadline，所以 strict 對該檔是 no-op——**別把該檔在 strict 下全綠讀成「沒有時序問題」**。
>
> 亂填 / 空字串的 `HYPOTHESIS_PROFILE` 會印警告並回退 `vibe`，不會打爛 collection（修正前會讓整棵 `tests/` 中止）。

> ⚠️ conftest 裡的 `from hypothesis import settings` 是**包住的**——有數個 CI job 只裝 `pytest [pyyaml]` 就跑 `pytest tests/...`（`ci.yml` 的 recipe-preview／promtool-goldens／vm-alert-parity step、`vm-anchor-on-pin-change.yml`、`nightly-vm-replay.yaml`、`scripts/ops/federation_e2e_run.sh` 的 venv；**此清單非窮舉，要依賴前請自行複驗**），這支 conftest 對它們一樣會載入，未包住的 import 會直接打爛它們的 collection。
>
> guard 刻意**只吞「hypothesis 本身不存在」**（`ModuleNotFoundError` 且 `name == "hypothesis"`）：若是裝了但相依破損，例外會往上拋，而不是悄悄留在原廠 200ms——後者才是真的 fail-open。

## Factory 清單

| Factory | 用途 | 位置 |
|---------|------|------|
| `write_yaml()` | 寫入 YAML 到暫存目錄 | factories.py |
| `make_receiver()` | 產生 receiver dict（5 types） | factories.py |
| `make_routing_config()` | 產生 routing config | factories.py |
| `make_tenant_yaml()` | 產生 tenant YAML 字串 | factories.py |
| `make_am_receiver()` | 產生 AM 原生格式 receiver | factories.py |
| `make_am_config()` | 產生完整 AM config dict | factories.py |
| `make_override()` | 產生 per-rule routing override | factories.py |
| `make_enforced_routing()` | 產生 enforced routing config | factories.py |
| `mock_http_response()` | 模擬 HTTP response（urlopen mock） | factories.py |
| `populate_routing_dir()` | 預載多 tenant routing YAML | factories.py |
| `PipelineBuilder` | 鏈式建構 scaffold → routes 管線 | factories.py |

## Test Markers

`pyproject.toml` 的 `addopts` 帶 `--strict-markers`：沒登記的 marker 是收集錯誤，新 marker 先登記在 `[tool.pytest.ini_options].markers`。外掛的 `timeout` 也在那裡登記一次，讓沒裝 pytest-timeout 的輕量 job 仍能收集。

| Marker | 用途 | 選擇執行 |
|--------|------|---------|
| `slow` | 慢測試（模組層 `pytestmark`）。CI 的 `Python Tests` 以 `-m "not slow"` 跳過，`nightly-slow-tests.yaml` 只跑這組（advisory），`make test` 全跑 | `pytest -m slow`；清單：`git grep -n "mark.slow" tests/` |
| `needs_helm` | 需要 helm。沒有 helm 時 skip；`VIBE_REQUIRE_HELM=1` 或 remote session 下改為失敗（`tests/_helm_gate.py`）。⛔ 用 mark 而非 fixture：`tests/conftest.py` 的 `pytest_runtest_setup` 在任何 fixture 之前判定，module／session scope 的 fixture（`helm template`、Go 建置）不會先跑而把 skip 變成 ERROR | 註冊於 `pyproject.toml`；`git grep -n "mark.needs_helm" tests/` 列出全部 |
| `real_crash_exit_code` | 這支測試釘的是**真正的** crash 結束碼（2，或工具自設的碼），本測試期間移除 `DA_TEST_CRASH_EXIT_CODE`（見下） | 註冊於 `pyproject.toml`、由 `tests/conftest.py` 執行；`grep -rn real_crash_exit_code tests/` 列出全部 |

### crash 在測試下不是 rc 2（#3092）

crash 與具名的呼叫端錯誤同為 rc 2，只斷言 `returncode == 2` 的測試分不出兩者：具名 handler 被拿掉、工具改成 crash，測試照樣綠。所以 `tests/conftest.py` 在整個測試行程設 `DA_TEST_CRASH_EXIT_CODE=70`（實作在 `tests/_crash_exit_code.py`）：`_lib_exitcodes` 與 da-tools entrypoint 在 crash 時讀它、以 70 結束（只接受 3..255，優先於工具自設的 crash 碼；正式環境不設）。子行程會繼承；用 `env=` 自建環境的子行程，由 conftest 對 `subprocess.Popen.__init__` 的墊片補上。呼叫端錯誤碼（具名錯誤、stdout 已關）不受影響。

- 寫新測試**不必**做任何事：斷言 `returncode == 2` 已自動排除 crash。
- 測試本身在驗 crash 結束碼時，標 `@pytest.mark.real_crash_exit_code`；墊片在該測試期間也會把變數從明確傳入的 `env=` 拿掉（模組層 `dict(os.environ)` 在 import 時就複製了它）。
- 守衛：`tests/shared/test_crash_code_under_tests.py`（變數不生效、墊片拿掉、opt-out 失效都會轉紅）。
- 涵蓋不到的：
  - Go 的 panic（rc 2）。da-read 與 da-crdecode 例外：拒收時 stdout 一定有被拒文件（`{"answer": "refused"}`），panic、用法錯與 I/O 失敗都沒有，所以斷言「被拒」要看這份文件（`_lib_consumer_read._refusal`），不要只看 rc 2（#3943；矩陣在 `tests/shared/test_reader_refusal_document.py`）。
  - 墊片只包 `subprocess.Popen`；`os.posix_spawn`、`os.spawn*e`、`os.exec*e` 帶自建 env 時不會補上變數（目前 `tests/`、`scripts/` 都沒有用到）。
  - 工具自己用寬的 `except Exception` 接住例外、再以 `EXIT_CALLER_ERROR` 結束的（例如 `dx/waveform_score.py` 的 `main` 的 `ERR_UNEXPECTED`），不會經過 crash 出口：這類工具的 rc 2 斷言仍分不出「具名錯誤」與「意外例外」，要另外比對 stderr 的具名錯誤。

### ADR 檢查標記：`adr-check:`

把決策寫成「以測試表達」的 ADR（目前是 ADR-305 §9），每個子句有固定編號；實作某個子句的測試、腳本或 CI 步驟，在它上一行加註解標記：

```go
// adr-check: ADR-305/9.3b
func TestOAuth2ProxyAnswers401(t *testing.T) {
```

標記必須獨佔一行、以註解開頭（`//`、`#`、`/*`、`*`、`<!--`、`--` 或 `{{/*`），`adr-check:` 全小寫；一行可列多個子句（以空白或逗號分隔）。寫錯的變形（全形冒號、大寫、接在程式碼後面）會讓檢查失敗，不會被略過。`.md` 檔裡的標記視為範例，一律不讀。該 ADR 的「實作位置」由 `scripts/tools/dx/gen_adr_checks.py --write` 依標記產生，沒有標記的子句列為尚無檢查；pre-commit 與 CI 的 `adr-checks-drift` 在產生結果與 ADR 不一致、或標記指向不存在的 ADR／子句時失敗。標記只證明「有人宣稱這支測試檢查這個子句」，它檢查得對不對仍要 review。

## 測試檔案對照

要看某支測試檔實際有幾個測試：`pytest <file> --collect-only -q`。

| 測試檔案 | 測試目標 | 備註 |
|---------|---------|------|
| `ops/test_generate_alertmanager_routes.py` | routing / receiver / inhibit / enforced | 最大功能測試 |
| `ops/test_scaffold_db.py` | RULE_PACKS catalogue / scaffold generation / YAML validation | |
| `ops/test_scaffold_tenant.py` | scaffold_tenant.py 核心功能與租戶建立 | 含 routing profile / topology |
| `shared/test_lib_shared.py` | scripts/tools 根目錄共用庫（_lib_io / _lib_validation / _lib_i18n / _lib_prometheus） | |
| `shared/test_entrypoint.py` | da-tools CLI entrypoint | |
| `ops/test_onboard_platform.py` | 完整 onboard 管線 | parametrize receiver types |
| `ops/test_integration.py` | 跨模組 routing + PipelineBuilder | |
| `shared/test_help_contract.py` | 5 個 CLI `--help` 結構契約（flag 存在 / required / choices） | 取代全文 help 快照（py-version 無關） |
| `ops/test_domain_policy.py` | webhook domain allowlist + fnmatch | |
| `ops/test_error_consistency.py` | warning format 一致性 | |
| `shared/test_mutation_guards.py` | 函式行為精確值 | |
| `ops/test_regression.py` | 已知 bug 回歸 | |
| `ops/test_validate_config.py` | validate_config.py 配置驗證 | |
| `ops/test_config_diff.py` | config_diff.py 差異偵測 | |
| `dx/test_bump_docs.py` | bump_docs.py 各版號線（`VERSION_LINE_SOURCES`）+ 計數同步 + 診斷 × gating mode | |
| `ops/test_init_project.py` | `da-tools init` 產生器：GitLab root 五態分類、子目錄接線、summary 真話、CLI 契約 | #1357 |
| `ops/test_generated_ci_artifacts.py` | 產出的 CI YAML 本身（可解析 / 可達 / image pin / 不含 `git`） | #1357 / #1358 / #1408 |
| `dx/test_line_ending_policy.py` | 行尾政策：出貨/生產 Python（`scripts`+`components`+`helm`）的寫檔 site 必須明確表態 `newline=` | ⚠️ 判定器本身在 pre-commit `open-encoding-audit`（#1366）；本檔是正反例樣本（對 hook 實作跑，證明偵測器活著）／hook 範圍釘住＋CI Lint job 逐名跑該 hook 的接線斷言（#2539）／行為測試只在 Windows 具鑑別力 |
| `ops/test_performance.py` | 效能曲線（scaling / load） | |
| `ops/test_benchmark.py` | 效能基線 | slow marker |
| `shared/test_property.py` | Hypothesis property-based | slow marker |
| `ops/test_analyze_gaps.py` | analyze_rule_pack_gaps.py gap 分析 | |
| `ops/test_assemble_config_dir.py` | assemble_config_dir.py 組裝工具 | |
| `shared/test_validate_all.py` | validate_all.py 驗證入口 | |
| `ops/test_baseline_discovery.py` | baseline_discovery.py 基線觀測 | |
| `ops/test_backtest_threshold.py` | backtest_threshold.py 閾值回測 | |
| `ops/test_batch_diagnose.py` | batch_diagnose.py 批次診斷 | |
| `ops/test_alert_quality.py` | alert_quality.py 警報品質評估 | |
| `ops/test_policy_engine.py` | policy_engine.py Policy-as-Code 引擎 | |
| `ops/test_cardinality_forecasting.py` | cardinality_forecasting.py 基數預測 | |
| `shared/test_sast.py` | 全倉庫 SAST 合規掃描（6 類；dev-rules §5 第 4 條自 #1643 起改由 bandit B506 強制，不在本檔） | BOM + shell + chmod + credentials + dangerous functions + stderr routing（`open()` 的 encoding 由 pre-commit `open-encoding-audit` 守，不在本檔） |
| `ops/test_migrate_rule.py` | migrate-rule 原樣遷移：注入租戶隔離、每種拒絕、輸出與自我 lint（#4226） | |
| `ops/test_migrate_ast.py` | migrate_rule 讀 PromQL 的 helper（`parse_expr`、`guess_aggregation`；onboard-platform 也讀） | |
| `ops/test_migrate_v3.py` | migrate_rule 的字典與聚合猜測 helper（onboard-platform 也讀） | |
| `ops/test_blind_spot_discovery.py` | blind_spot_discovery.py 盲區掃描 | |
| `ops/test_lint_custom_rules.py` | lint_custom_rules.py 規則 lint | |
| `ops/test_offboard_deprecate.py` | offboard/deprecate 生命週期 | |
| `ops/test_cutover_tenant.py` | cutover_tenant.py 自動切換 | |
| `ops/test_patch_config.py` | patch_config.py 本機 conf.d 編輯（#4477 起不連叢集） | |
| `ops/test_diagnose_inheritance.py` | diagnose 繼承鏈 | |
| `ops/test_da_assembler.py` | da_assembler 組裝 | |
| `shared/test_lib_helpers.py` | _lib 輔助函式 | |
| `ops/test_alert_correlate.py` | alert_correlate.py 警報關聯分析 | |
| `lint/test_check_bilingual_content.py` | check_bilingual_content.py 雙語內容 lint | |
| `lint/test_check_cli_coverage.py` | check_cli_coverage.py CLI 覆蓋率 lint | |
| `lint/test_check_frontmatter_versions.py` | check_frontmatter_versions.py 版號 lint | |
| `dx/test_coverage_gap_analysis.py` | coverage_gap_analysis.py 覆蓋率差距分析 | |
| `ops/test_diagnose.py` | diagnose.py 租戶健康診斷 | |
| `ops/test_drift_detect.py` | drift_detect.py 配置漂移偵測 | |
| `ops/test_notification_tester.py` | notification_tester.py 通知測試 | |
| `lint/test_snapshot_v2.py` | v2 snapshot 穩定性 | |
| `ops/test_threshold_recommend.py` | threshold_recommend.py 閾值推薦 | |
| `lint/test_check_routing_profiles.py` | check_routing_profiles.py 路由設定檔 lint | ADR-104 |
| `ops/test_explain_route.py` | explain_route.py 路由偵錯 | ADR-104 |
| `ops/test_e2e_routing_profile.py` | 路由設定檔 E2E 管線 | ADR-104 |
| `ops/test_parse_platform_config.py` | _parse_platform_config 解析器單元測試 | |
| `lint/test_check_structure.py` | check_structure.py 目錄結構驗證 | |
| `lint/test_lint_tool_consistency.py` | lint_tool_consistency.py 工具一致性驗證 | |
| `lint/test_check_bilingual_annotations.py` | check_bilingual_annotations.py 雙語標註驗證 | |
| `lint/test_check_includes_sync.py` | check_includes_sync.py 中英 include 同步 | |
| `lint/test_check_doc_links.py` | check_doc_links.py 文件交叉引用一致性 | |
| `ops/test_explain_route_trace.py` | explain_route.py --trace 路由追蹤模擬 | ADR-104 |
| `ops/test_byo_check.py` | byo_check.py BYO 整合前檢驗證 | |
| `ops/test_federation_check.py` | federation_check.py 聯邦式多叢集驗證 | |
| `lint/test_check_repo_name.py` | check_repo_name.py 倉庫名稱一致性 | |
| `ops/test_shadow_verify.py` | shadow_verify.py Shadow Monitoring 三階段驗證 | |
| `ops/test_offboard_tenant.py` | offboard_tenant.py 安全 Tenant 下架工具 | |

## Import 慣例

- Factory helpers：**直接** `from factories import make_receiver, ...`
- conftest.py 只提供 pytest fixtures（session/function scope），不做 re-export
- 測試檔案不應 `from conftest import` factory 函式

## Snapshot 工作流

JSON 快照位於 `tests/snapshots/*.json`。

- 更新快照：`UPDATE_SNAPSHOTS=1 pytest tests/lint/test_snapshot_v2.py`
- CLI `--help` 已不用全文快照（churn 高、且 py-version 後綴在 CI py3.13 只會 auto-create+skip）；改用 `tests/shared/test_help_contract.py` 結構契約——新增 flag 時同步更新該檔 `HELP_CONTRACTS`

## Benchmark 基線

`tests/ops/test_benchmark.py`（需 pytest-benchmark；標 `slow`，PR 不跑、nightly 跑）。單獨跑：`pytest tests/ops/test_benchmark.py --benchmark-only`（不要加 `-n`：xdist 下 pytest-benchmark 會關掉量測）。

| 測試 | v2.0.0-preview.4 基線 | 說明 |
|------|----------------------|------|
| `test_10_tenants` | ~38 µs | 10 tenant routing 產生 |
| `test_50_tenants` | ~197 µs | 50 tenant routing 產生 |
| `test_100_tenants` | ~394 µs | 100 tenant routing 產生 |
| `test_100_tenants` (inhibit) | ~32 µs | 100 tenant inhibit rules |
| `test_10_tenants_from_disk` | ~5.4 ms | 10 tenant 含 YAML I/O |
| `test_parse_integer` | ~102 ns | parse_duration_seconds 微基準 |

基線數據（min_rounds=20, warmup=on）是在已退役的 Cowork VM 上量的，用於趨勢偵測而非絕對值。版本升級時在 Dev Container 重新量測、更新此表，並改寫這句的量測環境。完整 benchmark 方法論見 [Benchmark Playbook](benchmark-playbook.md)。

## 常用指令

```bash
make test                           # 全量測試（xdist -n $(PYTEST_WORKERS)，預設 auto；自動遞迴 ops/dx/lint/shared）
make test-serial                    # 循序 + -v（pdb / 確定性順序 debug 用）
make test ARGS="-m 'not slow'"     # 跳過 slow 標記的測試（與 CI 的 Python Tests 同）
pytest tests/ops/                   # 僅跑 ops 測試（單目錄小子集：serial 就好，見下）
pytest tests/lint/                  # 僅跑 lint 測試
pytest tests/dx/                    # 僅跑 dx 測試
pytest tests/shared/                # 僅跑 shared 測試
make coverage                       # 覆蓋率報告
```

### 平行 vs 循序判斷規則（ROI r6 D 波）

- **全套（或跨多目錄大子集）→ xdist 平行**（`make test` 已是預設）：host 實測全套 serial vs `-n auto` 約 3.8×（ROI r6 D 波）。
- **worker 數走 Makefile 的 `PYTEST_WORKERS`，預設 `auto`、不分平台**：這套測試是 spawn-bound，多開 worker 收益有限（Windows host 上同一子集 6 與 16 wall 相同），但那只證明「少開沒有損失」、不證明「auto 有損失」，所以不設任何平台特例——曾經給 Windows 設過 6，讀者一律讀成「Windows 有問題」，已拿掉。想調自己量：`make test PYTEST_WORKERS=6`。`make dc-test` 在容器內固定 `-n auto`，單檔 debug 用 `ARGS="-n 0"`。
- **`subprocess.TimeoutExpired` 是跨平台的，worker 數不是它的開關**：測試自己對 `sys.executable` / `git` 子程序寫死 `timeout=10~300`（`--help` 常見 10 秒），環境一慢（Windows 的 AV / CreateProcess、容器的 bind-mount IO、Docker Desktop 短暫停頓）子程序就被殺，看起來像測試失敗。Windows host 與 Linux 容器都量到過，而且同一平台上 6 與 16 worker 各自都出現過。判讀：`TimeoutExpired` 集中在 `test_tool_exit_codes.py` / `test_json_stdout_contract.py` 這類 spawn 型檔時，先當環境噪音重跑那幾支，不要調 worker 數去「修」它。根治在減少 spawn（同一工具同 argv 只 spawn 一次、共用 runner 統一 timeout 政策），量測與續辦見 [#1895](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1895)。
- **單檔 / 單測試 / 單目錄小子集 → serial**：xdist 啟動開銷 ~2s，小子集平行反而更慢；直接 `pytest tests/ops/test_foo.py` 或 `make test-serial ARGS="-k foo"`。
- **需要 pdb / 確定性測試順序 → `make test-serial`**（xdist 與 pdb 不相容）。
- 依賴：`-n auto` 需 `pytest-xdist`——dev container 由 `postCreateCommand` 預裝；host 端缺它時 `pip install pytest-xdist`（否則 pytest 直接 unrecognized arguments）。
- host 效能門檻類測試（`tests/ops/test_performance.py`）在 Windows host 門檻 ×4（`_SCALE`）——`-n auto` 滿載 CPU 爭用的 wall-clock 噪音不該當假紅；CI ubuntu 門檻不變。

### Go tests（Dev Container；`make dc-go-test`）

Repo root **沒有 go.work**——`go test ./...` 必須逐 module 跑；module 對照表（exporter / tenant-api / am-inhibit / receiver / bench-filter，與 ci.yml `go-tests-*` jobs 同步）維護在 `scripts/ops/dc_go_test.sh`。

```bash
make dc-go-test                          # 全部 CI module（exporter + tenant-api + am-inhibit + receiver + bench-filter）
make dc-go-test MOD=tenant-api           # 單 module
make dc-go-test PKG=./internal/rbac/...  # 單 package（module 自動推斷；實測 ~7s vs 整 module ~147s）
make dc-go-test MOD=tenant-api ARGS="-run TestX -v"
```

**增量原則**：本機（container）go test 靠 Go build/test cache 天然增量——只重跑受改動影響的 package，**勿加 `-count=1`**。`-count=1` 是 CI-only flag（ci.yml 用它防 cache 遮 flake）；本機加了會放棄增量、每次全量重跑。其餘 CI-only delta：`-race`（本機需要時 `ARGS="-race"`）與 tenant-api 的 `-tags forge_e2e` compile-check（ci.yml 獨立 step）不在 `dc-go-test` 預設內。

⛔ **`go vet` 不是 CI 的 linter**：CI 的 Go Lint 跑的是 `golangci-lint run ./...`（每個帶 `.golangci.yml` 的 module 各一次；版本釘在 `.github/workflows/validate.yaml` 的 `GOLANGCI_VERSION`，dev container 同版）。`go vet`＋`gofmt -l`＋`go test ./...` 全綠不代表它會綠（例：`ineffassign` 不在 `go vet` 裡）⇒ 推 Go 改動前在 dev container 對改到的 module 跑同一道指令；判讀看最後的 `0 issues.` 與 exit code，別處 worktree 路徑的 cache warning 是雜訊。

⚠️ **Trap #62（worktree 假綠）**：`dc-*` targets 經 dx-run 恆定作用於**主 worktree 掛載**——在 claude worktree 編輯後直接跑會測到主 worktree 的舊 code；單檔同步工作流（cp → 跑 → revert）見 [testing-playbook](testing-playbook.md) §7「Dev Container mount scope」。
