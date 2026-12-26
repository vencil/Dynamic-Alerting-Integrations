---
title: "測試架構導覽 (Test Map)"
tags: [testing, navigation, internal]
audience: [maintainers, ai-agent]
version: v2.9.0
lang: zh
---

# 測試架構導覽 (Test Map)

寫新測試時看這頁：該用哪個現成的 helper 或注入點、要掛什麼標記、怎麼只跑需要的那一部分。

測試該放哪個目錄、CI 哪個 job 會跑到它，看 [`tests/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/README.md)。測試紅了或會閃紅，看 [Testing Playbook](testing-playbook.md)。

| 我要做什麼 | 跳到 |
|---|---|
| 找某支程式的測試 | [§找測試](#找測試) |
| 在 threshold-exporter 驗 metrics、log、計時 | [§測試注入 Seam](#測試注入-seam) |
| 測試會載入設定，要給時間點 | [§依時點決定的設定](#依時點決定的設定入口與時點) |
| 找現成的 Python helper 或 factory | [§測試基礎設施](#測試基礎設施) |
| 標記慢測試、需要 helm 的測試、ADR 檢查 | [§Test Markers](#test-markers) |
| 更新快照 | [§Snapshot 工作流](#snapshot-工作流) |
| 只跑一部分測試 | [§常用指令](#常用指令) |

## 找測試

`scripts/tools/<ops|dx|lint>/<tool>.py` 的測試是 `tests/<ops|dx|lint>/test_<tool>.py`；跨工具的契約在 `tests/shared/`。Go 測試與程式放在同一個目錄。

```bash
git grep -ln "<工具或函式名>" tests/          # 哪些測試碰到它
python3 -m pytest <檔> --collect-only -q      # 這支檔有哪些測試
```

兩個獨立的 Go module 專門驗設定檔的實際行為。它們自帶 `go.mod`，把上游依賴隔離在產品 module 之外：

| 目錄 | 驗什麼 | 怎麼跑 |
|---|---|---|
| `tests/alertmanager-inhibit/` | 用 Alertmanager 自己的 matcher，驗手寫設定（`try-local/alertmanager.yml`、`k8s/03-monitoring/configmap-alertmanager.yaml`）與產生器 severity dedup 規則的**抑制行為**。`amtool check-config` 只驗語法，擋不住語法正確卻吃掉通知的規則。新增 sentinel 或 inhibit 規則時，要在這裡補一組斷言 | `make test-am-inhibit` |
| `tests/oauth2-proxy/` | render `helm/tenant-api`，用 oauth2-proxy 自己的程式載入設定，驗 client 帶來的身分 header 會被清掉、tenant-api 收到的是 session 的值，並驗 ADR-305 的分流範例。版本跟 chart 部署的一致 | `make dc-go-test MOD=oauth2-proxy`；沒有 helm 時 skip，`OAUTH2_PROXY_REQUIRE_HELM=1` 改為失敗 |

產生器的抑制規則改了，重產 `testdata/generated_dedup_inhibit.yaml`：`python3 tests/ops/test_generated_dedup_inhibit_fixture.py`。

## 測試注入 Seam

適用 `components/threshold-exporter/app/*_test.go`。metrics、logger、clock 一律注入每個 `ConfigManager`，不要換掉全域變數。

| 測試要驗 | 用 | 不要用 |
|---|---|---|
| metrics 寫入 | `fresh, _ := freshMetrics(t)`，再 `WithMetrics(fresh)` | 換掉全域 metrics |
| log 內容 | `WithLogger(log.New(&buf, "", 0))` | `log.SetOutput(&buf)` |
| WatchLoop 與計時 | `startWatchLoopWithFakeClock(t, m, interval)`，再 `Advance`、`waitFor` | 用 `time.Sleep` 等 ticker |
| 直接呼叫 scanner | `scanDirHierarchicalWithMetrics(dir, nil, fresh, nil)` | — |
| 排程（`window:`、`expires:`） | `WithClock(clockwork.NewFakeClockAt(fixedNow))`；直接解析時傳 `fixedNow` | `time.Now()` |

- **在建構時傳 option**，或建構後立刻用 `config_seams_test.go` 的 `SetMetrics`／`SetLogger`／`SetClock`。這些 setter 不取鎖，要在 WatchLoop、reload、scrape 等會從別的 goroutine 讀 manager 的動作之前呼叫。
- **不讀牆鐘**。`window:` 是左閉右開，`"00:00-23:59"` 在 23:59 那一分鐘是關的，讀牆鐘的測試每 1440 次紅一次。
- **產品程式新增 metric 時**，走 `m.getMetrics()`（見 `collector.go`），不要呼叫 package 層的全域 helper；否則注入的測試看不到那次寫入，假綠。

option 與 getter 定義在 `config.go`；`freshMetrics` 在 `config_metrics_test.go`、`startWatchLoopWithFakeClock` 在 `watchloop_test.go`、`waitFor` 在 `config_debounce_test.go`。

### 範例

```go
fresh, _ := freshMetrics(t)
m := NewConfigManager(dir, WithMetrics(fresh))
m.Load()
// assert via fresh.ParseFailures.WithLabelValues("_defaults.yaml")
```

驗 log：

```go
var buf bytes.Buffer
testLogger := log.New(&buf, "", 0)
m := NewConfigManager(dir, WithLogger(testLogger))
m.Load()
if !strings.Contains(buf.String(), "ERROR: skip unparseable") { ... }
```

驗 WatchLoop 有 reload：

```go
fakeClock, stop := startWatchLoopWithFakeClock(t, m, 50*time.Millisecond)
defer stop()
writeTestYAML(t, ...)                  // mutate filesystem
fakeClock.Advance(50 * time.Millisecond) // fire one tick
if !waitFor(t, 2*time.Second, func() bool {
    return m.GetConfig().Defaults["mysql_connection_usage_percent"] == 95
}) { t.Fatal(...) }
```

### 什麼時候不加 t.Parallel

新測試預設加 `t.Parallel()`。以下不加：

1. 等真實時間的測試（`time.Sleep`），例如 `config_debounce_test.go`、`config_slow_write_stress_test.go`。
2. 會改整個 process 的狀態：`os.Setenv`、`os.Unsetenv`、`t.Setenv`、`os.Chdir`。
3. 會換掉全域變數：`slog.SetDefault`、`log.SetOutput`、`log.SetFlags`、全域 metrics。

平行測試若一定要寫某個全域變數，還原時設回**固定的預設值**，不要「先存再還原」：後者會把別的測試剛寫的值還原掉。重設只負責清理，不提供隔離；平行測試需要各自不同的值時，就不該用全域變數。

### 依時點決定的設定：入口與時點

`expires:` 在載入時決定，所以 `pkg/config` 的載入與合併入口都要呼叫端給時點，零值直接 panic。決策與取捨見 [ADR-206](../adr/206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md)；下表是 `pkg/config` 目前的入口。新增會決定 `expires:` 的入口時，在 `must_at_test.go` 的 `TestZeroInstantPanicsAtEveryEntry` 加一列。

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

### pkg/config 的檔案分層

`pkg/config` 的每個非測試檔屬於一層，只能引用同層或更下層：`value` < `scan` < `merge` < `view`。

- **新增檔案**：在 package 子句上方、隔一個空行，獨立寫一行 `//config:layer <層>`。`*_gen.go` 的那一行由產生器寫，要改就改產生器。方法與欄位算在接收者型別那一層。
- **既有的往上引用**列在 `testdata/layer_upward_edges.txt`，只減不增；已不存在的那一行要刪掉。
- **tenant-api 用到的名字**列在 `components/tenant-api/internal/configsurface/testdata/pkgconfig_symbols.txt`，正式碼與只有測試用的分開列；多用或少用都會紅。

檢查在 `layer_direction_test.go`。

## 測試基礎設施

- **Factory**：`tests/factories.py` 產生 receiver、routing、tenant YAML、Alertmanager 設定，`PipelineBuilder` 串起 scaffold → routes。清單在它的 docstring。直接 `from factories import ...`，不要從 `conftest` import。
- **Fixture 與全域設定**：`tests/conftest.py`。它會在測試開始前先建好 da-guard、da-crdecode、da-read，冷 cache 要數分鐘。
- **在 CI 加一個跑 pytest 的步驟**：要設 `VIBE_TEST_GO_BINARIES=build` 或 `skip`，沒設會直接報 usage error。

### Helper 模組

寫測試前先查這張表，不要在測試檔裡另寫一份。例如掃整個 repo 用 `tests/_tree.py` 的 `repo_files()`，不要用 `REPO_ROOT.rglob`。

表由各模組 docstring 的第一段產生，新增或改 helper 後跑 `make test-infra-table`。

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

### Hypothesis 的 deadline

預設不設 deadline（`tests/_hypothesis_profile.py`）。Hypothesis 原廠的 200 ms 對會碰檔案的測試，量到的是機器忙不忙，會間歇性地報 `FlakyFailure`。

- **會碰檔案的 property**：不要設 deadline。
- **純函式，且想抓演算法變慢**：自己加 `@settings(deadline=...)`，會蓋過預設。
- **臨時要查時序問題**：`HYPOTHESIS_PROFILE=strict pytest ...` 還原 200 ms。它只影響沒有自己設 deadline 的測試，所以 `test_property_tools.py` 在 strict 下全綠不代表沒有時序問題。

理由與量測在該檔的註解。

## Test Markers

沒登記的 marker 是收集錯誤；清單在 `pyproject.toml` 的 `[tool.pytest.ini_options].markers`，或跑 `pytest --markers`。

| Marker | 什麼時候用 |
|---|---|
| `slow` | 慢測試，寫在模組層的 `pytestmark`。PR 不跑，每晚的 `nightly-slow-tests.yaml` 跑，`make test` 全跑 |
| `needs_helm` | 需要 helm。沒有 helm 時 skip；`VIBE_REQUIRE_HELM=1` 或 remote session 下改為失敗。用 marker，不要寫成 fixture，否則 module 層的 fixture 會先執行而變成 ERROR |
| `real_crash_exit_code` | 測試要驗的就是工具真正的 crash 結束碼（見下） |

找出誰用了某個 marker：`git grep -n "mark.<名稱>" tests/`。

### crash 在測試下不是 rc 2

工具 crash 與「呼叫端用錯」原本都是 rc 2，只斷言 `returncode == 2` 分不出來。所以測試期間 crash 會改以 70 結束（`tests/_crash_exit_code.py`），寫測試時不必做任何事。

以下情況仍然分不出來，要另外比對輸出：

- **Go 程式 panic 也是 rc 2**。da-read 與 da-crdecode 拒收時，stdout 一定有 `{"answer": "refused"}`，斷言「被拒」要看它。
- **工具自己用寬的 `except Exception` 接住**，再以 `EXIT_CALLER_ERROR` 結束（例如 `dx/waveform_score.py`）。要比對 stderr 的具名錯誤。
- **用 `os.posix_spawn`、`os.spawn*e`、`os.exec*e` 帶自建環境變數**起的子程序。只有 `subprocess.Popen` 有處理。

### ADR 檢查標記：`adr-check:`

把決策寫成「以測試表達」的 ADR（目前是 ADR-305 §9），每個子句有固定編號；實作某個子句的測試、腳本或 CI 步驟，在它上一行加註解標記：

```go
// adr-check: ADR-305/9.3b
func TestOAuth2ProxyAnswers401(t *testing.T) {
```

標記必須獨佔一行、以註解開頭（`//`、`#`、`/*`、`*`、`<!--`、`--` 或 `{{/*`），`adr-check:` 全小寫；一行可列多個子句（以空白或逗號分隔）。寫錯的變形（全形冒號、大寫、接在程式碼後面）會讓檢查失敗，不會被略過。`.md` 檔裡的標記視為範例，一律不讀。該 ADR 的「實作位置」由 `scripts/tools/dx/gen_adr_checks.py --write` 依標記產生，沒有標記的子句列為尚無檢查；pre-commit 與 CI 的 `adr-checks-drift` 在產生結果與 ADR 不一致、或標記指向不存在的 ADR／子句時失敗。標記只證明「有人宣稱這支測試檢查這個子句」，它檢查得對不對仍要 review。

## Snapshot 工作流

JSON 快照在 `tests/snapshots/`。更新：`UPDATE_SNAPSHOTS=1 pytest tests/lint/test_snapshot_v2.py`。

CLI 的 `--help` 不做全文快照。替 `tests/shared/test_help_contract.py` 列到的工具新增 flag 時，同步更新該檔的 `HELP_CONTRACTS`。

## 常用指令

```bash
make test                                # 全部 Python 測試，平行
make test ARGS="-m 'not slow'"           # 與 CI 的 Python Tests 相同範圍
make test-serial ARGS="-k foo"           # 循序，可用 pdb
python3 -m pytest tests/ops/test_foo.py  # 單檔
make coverage                            # 覆蓋率
```

不經 `make` 直接跑 `pytest tests` 時加 `--ignore=tests/federation-e2e`：它要 Docker 與另外的套件，用 `scripts/ops/federation_e2e_run.sh` 跑。

### 平行 vs 循序

- **全套或跨多個目錄用平行**。全套量過約快 3.8 倍。
- **單檔、單一小目錄用循序**。xdist 啟動約 2 秒，平行反而慢；要 pdb 或固定順序也用循序。
- **看到 `subprocess.TimeoutExpired`** 先單獨重跑那幾支。測試給子程序的上限是 10–300 秒，機器一忙就會超過，Windows 與 Linux 都發生過，調 worker 數沒有用。要根治就減少起子程序的次數。
- **Windows 上的效能門檻**（`tests/ops/test_performance.py`）會自動放寬。

### Go tests（Dev Container；`make dc-go-test`）

repo 根目錄沒有 `go.work`，要逐 module 跑。module 清單與短名由 `scripts/ops/dc_go_test.sh` 導出。

```bash
make dc-go-test                          # 全部 module
make dc-go-test MOD=tenant-api           # 單一 module
make dc-go-test PKG=./internal/rbac/...  # 單一 package，自動判斷 module；約 7 秒，整個 module 約 147 秒
make dc-go-test MOD=tenant-api ARGS="-run TestX -v"
```

- **本機不要加 `-count=1`**，它會讓 Go 的快取失效，每次全部重跑。例外是驗證 flake 的修法，見 [Testing Playbook](testing-playbook.md#go-並發測試-flake)。
- **CI 另外多跑兩件事**：`-race`（本機用 `ARGS="-race"`），以及編譯 `forge_e2e` 測試。
- **推之前跑 `golangci-lint run ./...`**（在改到的 module 裡）。CI 的 Go Lint 跑的是它，不是 `go vet`；版本釘在 `toolchain/golangci-lint.env`。看最後的 `0 issues.` 與結束碼。
- **在 worktree 裡改的程式**，`make dc-go-test` 測不到，見 [Dev Container 與 worktree](testing-playbook.md#dev-container-與-worktree)。
