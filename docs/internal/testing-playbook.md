---
title: "測試注意事項 — 排錯手冊 (Testing Playbook)"
tags: [documentation]
audience: [all]
verified-at: 2026-06-09
lang: zh
---
# 測試注意事項 — 排錯手冊 (Testing Playbook)

測試紅了、會閃紅，或正要寫一種沒寫過的測試時看這頁：每節收的是踩過、而且現在仍會踩的坑。已經由 hook 或測試擋住的不列，被擋時照它的錯誤訊息修。

測試放哪、怎麼跑、有哪些共用 helper，看 [`tests/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/README.md) 與 [Test Map](test-map.md)。

| 我遇到／要做什麼 | 跳到 |
|---|---|
| 測試、hook 或 CI 卡住沒輸出 | [§卡住時怎麼查](#卡住時怎麼查) |
| 容器裡測到舊程式碼，或只在 worktree 裡紅 | [§Dev Container 與 worktree](#dev-container-與-worktree) |
| 設定改了，叢集裡沒生效 | [§K8s 環境問題](#k8s-環境問題) |
| 用真實負載觸發告警 | [§負載注入](#負載注入) |
| 驗 exporter 多副本 | [§HA 相關測試](#ha-相關測試) |
| 寫 PromQL 規則或它的 promtool 測試 | [§PromQL rule-test traps](#promql-rule-test-traps) |
| 寫讀 conf.d 的工具 | [§conf.d/ YAML 格式陷阱](#confd-yaml-格式陷阱) |
| 寫 Python／Shell 工具，或 Go HTTP server | [§SAST 合規](#sast-合規) |
| Go 測試時綠時紅 | [§Go 並發測試 flake](#go-並發測試-flake) |
| 寫或修 Playwright spec | [§Playwright E2E 測試](#playwright-e2e-測試) |
| 寫迴歸測試、lint 或守衛 | [§迴歸測試與守衛](#迴歸測試與守衛) |
| 對真的 GitHub／GitLab 測 tenant-api | [§Forge E2E](#forge-e2e) |
| 新增 CI job、調逾時 | [§CI job 逾時上限](#ci-job-逾時上限) |

## 測試前置準備

需要叢集的測試，先確認四件事：

1. **Dev Container** 在跑：`docker ps` 看得到 `vibe-dev-container`。
2. **Kind 叢集**正常：`docker exec vibe-dev-container kubectl get nodes`。
3. **PyYAML** 在：`docker exec vibe-dev-container python3 -c "import yaml"`，失敗就 `pip3 install pyyaml`。
4. **沒有殘留**：`docker exec vibe-dev-container pkill -f port-forward`，再 `make load-cleanup`。

## 卡住時怎麼查

pre-commit hook 通常幾秒，整輪不到一分鐘；多數 CI step 在十分鐘內。超過平常的時間就開始查，不要繼續等：

1. `ps -ef` 看哪個子程序還活著。
2. 把它單獨拿出來跑（hook 就直接跑它的 entry），分清是每次都卡還是偶爾慢。
3. 在它內部加 `print(..., flush=True)` 或開 `--verbose`，縮小到卡住的那一行。

CI 上的 E2E 卡住，先在本機重現，不要推「試試看」的修法上去：

```bash
make portal-build
cd tests/e2e && CI=true npm test -- <spec>
```

E2E 卡住幾乎都是在等一個永遠不會成立的條件（`waitFor`、`networkidle`、`toBeVisible`），本機每支測試 30 秒就逾時，會直接印出缺的是哪個元素。不要先加大 `timeout-minutes`。

`git commit` 卡在某支 hook 時，只跳那一支：`SKIP=<hook id> git commit -F <檔>`，事後手動補跑。不要用 `--no-verify`，它連 commit 訊息與 secret 檢查一起跳過。

## Dev Container 與 worktree

`make dc-*` 與 `dx-run.sh` 一律在 `/workspaces/vibe-k8s-lab`（主 worktree）執行。在 `.claude/worktrees/<name>` 改完直接跑，測到的是主 worktree 的舊程式碼，綠燈不算數。

| 測試 | 怎麼跑 |
|---|---|
| 一般 Go 測試 | 把 worktree 路徑給 `-w`（見下）。`.claude/worktrees/` 就在掛載目錄底下，容器看得到 |
| 會呼叫 `git` 的測試 | 把改到的檔複製到主 worktree → `make dc-go-test` → 在主 worktree `git checkout -- <path>` 還原。或直接交給 CI |

```bash
docker exec -w /workspaces/vibe-k8s-lab/.claude/worktrees/<name>/components/threshold-exporter/app \
  vibe-dev-container go test ./...
```

會呼叫 `git` 的測試在 worktree 裡必紅：worktree 的 `.git` 是一個檔，內容是 Windows 絕對路徑（`gitdir: C:/Users/...`），容器裡的 git 把它當相對路徑，回 `fatal: not a git repository`。測試若吞掉 git 的錯誤，看到的就只是斷言失敗，例如 `tenant-api` 的 `TestDiffTenant_RawYAML`。

要分辨是環境還是你的改動：在 worktree 裡還原改動再跑一次，仍然紅就是環境。只看「主 worktree 是綠的」分不出來。

不要用 commit、push、fetch 在兩個 worktree 之間同步，會弄髒歷史；也不要改 `dx-run.sh` 的 `-w`。

## K8s 環境問題

| 症狀 | 原因 | 做法 |
|---|---|---|
| 改了 ConfigMap，Pod 裡還是舊的 | kubelet 同步 volume 要 30–90 秒 | 驗熱重載至少等 45 秒 |
| 改了 `prometheus.yml` 永遠不生效 | 它用 `subPath` 掛載，Kubernetes 不會更新這種掛載 | 重啟 Pod |
| `kubectl annotate` 後 sidecar 沒 reload | config-reloader 看的是檔案內容，不是 metadata | 改到實際內容，或自己 POST `/-/reload` |
| 刪了 Rule Pack 的 ConfigMap，規則還在 | 要等 volume 同步，再等 sidecar POST `/-/reload` | 等過同步時間再判斷 |
| `helm upgrade` 報 field-manager conflict | 有人用 `kubectl` 改過同一個欄位 | [Helm 防衝突](windows-mcp-playbook.md#helm-upgrade-防衝突) |
| `grep` 不到明明存在的 metric | label 依字母序輸出：`component`、`metric`、`severity`、`tenant` | 寫 `metric=.*tenant=`，不要反過來 |
| 測試結果不合理 | 上一輪手動改的值還在 | 改回 conf.d 並重新部署；負載用 `make load-cleanup` 清 |

config-reloader sidecar 有兩個：Prometheus 的守 `/etc/prometheus/rules`，Alertmanager 的守 `/etc/alertmanager`。規則由 `k8s/03-monitoring/deployment-prometheus.yaml` 的 projected volume 從多個 ConfigMap 組成，改一個 Rule Pack 只要 apply 它自己的 ConfigMap；標 `optional: true` 的可以整個刪掉。

工具自己更新 Alertmanager 的 ConfigMap 後會直接 POST `/-/reload`，不靠 sidecar，所以那條路徑測不到 sidecar。

## 負載注入

對租戶的 MariaDB 施加負載，看告警會不會響。`TENANT` 必須是 namespace 名稱等於租戶名稱的 MariaDB 租戶。

| 指令 | 做什麼 | 預期的告警 | 量過的值（閾值 70%） |
|---|---|---|---|
| `make load-connections TENANT=<t>` | 95 條閒置連線 | `MariaDBHighConnections` | 連線使用率 96% |
| `make load-cpu TENANT=<t>` | sysbench 16 threads | `MariaDBHighSlowQueries`（租戶要設 `mysql_slow_queries_rate`） | — |
| `make load-stress TENANT=<t>` | 容器 CPU 跑滿 100m limit | `PodContainerHighCPU` | 97.3% |
| `make load-composite TENANT=<t>` | 連線與 sysbench 同時 | `MariaDBSystemBottleneck` | — |
| `make load-cleanup` | 刪除壓測的 Job 與 Pod | 下一輪 evaluation 後轉 resolved | — |

- `load-cleanup` 只掃 `db-` 開頭的 namespace，其他名字要自己刪（label `app=load-generator`）。
- 自己寫壓測腳本時，用 `trap cleanup EXIT` 呼叫 `run_load.sh --cleanup`，並關掉腳本起的 port-forward。
- 分開跑多個場景時，依 stress → cpu → connections 的順序；連線場景會把連線數占滿，後面的進不去。

**連線數要小於 `max_connections` 減 5。** `max_connections` 是 100，`mysqld_exporter` 自己也要連線。占滿後 exporter 連不進去，指標停在舊值，告警不會響。`composite` 的額外連線可能超過上限而觸發 `MariaDBDown`，只想看連線告警就單獨跑 `load-connections`。

改 `scripts/run_load.sh` 時要保留的寫法：

- 95 條連線由一個 Python process 持有（約 50 MB）；用多個 `mariadb` process 會 OOM。
- 容器內的 Python 用 `python3 -c "..."`，不要在 YAML 的 heredoc 裡再放 heredoc，YAML 會解析失敗。
- CPU 壓測用 `alpine` 加 `while true; do :; done`；`stress-ng` 的 image 有 PATH 問題。

沒有任何 CI 或排程驗這條「負載 → firing → resolved」的路徑。

## 平台保證由哪個測試守

| 保證 | 守著它的 |
|---|---|
| 改閾值會重新載入 | `watchloop_test.go`、`config_symlink_reload_test.go` |
| exporter → Prometheus → 規則包真的會觸發（靜態設定） | `try-local/smoke.sh`（每日排程；exporter 用已發布映像，規則包用當前樹） |
| 同 pod 多 container 取最大 | `rule-pack-kubernetes-cpu-node-share_test.yaml` |
| 閾值三態（自訂、預設、停用） | `config_resolve_test.go` 的 `TestResolve_ThreeState` |
| 維護時只停 `maintenance: mute` 的告警 | `generate_rulepack_derived.py --check`、`rule-pack-mariadb-threads_test.yaml` |
| 維護到期自動恢復 | `config_silent_mode_test.go` |
| 租戶之間不互相影響（只到設定解析層） | `TestResolve_ThreeState`、`TestResolveStateFilters_PerTenantDisable` |
| 壞檔只影響該檔的租戶；重複宣告則整次載入被拒 | `config_broken_tenant_file_reload_test.go`、`config_mixed_mode_test.go` |
| HA 副本不讓閾值翻倍 | `check_ha_threshold_aggregation.py` |

**還沒有自動化測試的**：

- 在 live 叢集改閾值或清除負載後，告警在 firing 與 resolved 之間翻轉。
- 同租戶跨 pod、跨節點取最差值。
- 刪掉一個 Pod 後服務不中斷。
- `tests/rulepacks/vmalert_coverage_baseline.yaml` 的 `uncovered` 列出的告警。

## HA 相關測試

**聚合閾值用 `max by(tenant)`，不要用 `sum`。** 每個 exporter 副本都匯出同一份 `user_threshold`，用 `sum` 閾值會翻倍；真實的 DB 指標仍用 `sum by(tenant)`。`check_ha_threshold_aggregation.py` 靜態檢查這件事。

部署後要看到的狀態：

| 項目 | 指令 | 期望 |
|---|---|---|
| 兩個 Pod | `kubectl get pods -n monitoring -l app=threshold-exporter` | 2/2 Ready |
| PDB | `kubectl get pdb -n monitoring` | `minAvailable: 1` |
| 分散節點 | `kubectl get deploy ... -o jsonpath='{.spec.template.spec.topologySpreadConstraints}'` | `matchLabelKeys` 含 `pod-template-hash` |
| 滾動更新 | `kubectl get deploy ... -o jsonpath='{.spec.strategy}'` | `maxUnavailable: 0` |

「刪掉一個 Pod，告警不中斷」沒有自動化測試，要手動驗。

## PromQL rule-test traps

**label 對不上，告警就靜靜地不響**

- `scalar - vector`（例如 `time() - gauge`）的結果帶著 vector 的 label，後面接 `and` 時兩側 label 集合要相符。
- 聚合後接 `and` 不要用裸 `sum()`，它把 label 全清掉。用 `sum without (<雜訊維度>)`。
- promtool 的 `input_series` 要帶真實的 scrape label（`instance`、`job`、`namespace`、`pod`），否則測不出上面兩種問題。

**promtool 測試時綠時紅**

- 原因：告警讀另一個 group 的 recording rule 時，同一個 tick 內 group 的求值順序不固定，精確的 `$value` 斷言會閃紅。
- 做法：改用與數值無關的斷言。要驗真的有 firing，寫 `count(ALERTS{alertname="…",alertstate="firing"}) == 1`。裸的 `ALERTS{}` 在 vmalert 多一個 `alertgroup` label，`make rulepack-vmalert-test` 會紅。
- 不要為了讓測試穩定，把 recording rule 搬進告警的 group：那是改出貨的規則來遷就測試。
- promtool 沒有重試機制，`flaky-tests.yaml` 只管 Go 測試，所以只能根治。

**測試是綠的，但什麼都沒驗到**

- fire 與 no-fire 兩個案例的 alertname 要一起改。規則不存在時，promtool 對 `exp_alerts: []` 也是通過。
- 數離散事件的規則，要加「短命 series」的案例：多條各自從 0 起算、活不滿整個窗。驗收方式是把規則改回 `increase()`，新測試必須轉紅。為什麼不用 `increase()`，見 `rule-packs/rule-pack-kubernetes.yaml` 的 OOM 規則註解。

**百分比顯示錯 100 倍**

- 0–1 的比值用 `{{ $value | humanizePercentage }}`，已經是 0–100 的值用 `{{ $value | printf "%.1f" }}%`，同一條告警不混用。
- 尺度從規則名稱看不出來，所以 `check_percent_render_pinned.py` 要求：會渲染百分比的 annotation，都要有一個 firing 案例在 `exp_annotations` 逐字寫出結果。既有缺口在 `tests/rulepacks/percent_render_baseline.yaml`。

**`keep_firing_for`**

- 只加在實測會來回翻轉的告警，並配一支釘住翻轉波形的 promtool 測試（先例：`ContainerCrashLoop`、`NodeNotReady`）。
- 值取決於翻轉週期，不能由 `for:` 推導。它不看 expr，進入維護後也要等這段時間才安靜，所以不全面套用。
- warning 與 critical 兩層的值要相同，由 `check_critical_tier_twins.py` 擋。

## conf.d/ YAML 格式陷阱

租戶檔一律包在 `tenants:` 底下：

```yaml
# ✅ 實際格式（conf.d/db-a.yaml）
tenants:
  db-a:
    mysql_connection_usage_percent: "70"
    _routing:
      receiver: { type: "webhook", url: "https://hooks.example.com/alerts" }
```

```yaml {.illustrative reason="❌ 反例：本節要工具別假設的扁平形狀；當成 fragment 讀它合 schema，錯在形狀不在內容，所以不是 .expect-invalid"}
# ❌ 沒有 tenants: 包裝：exporter 不當它是租戶檔
mysql_connection_usage_percent: "70"
```

寫讀 conf.d 的工具時：

- **不要自己列檔案**，用 `scripts/tools/_lib_confd.py` 的 `iter_config_files`。conf.d 可以有子目錄，只讀第一層的工具會安靜地回報「沒有租戶」。刻意只讀第一層時呼叫 `warn_nested`，`tests/shared/test_confd_enumeration_contract.py` 要求二選一。
- **測試要含沒有 `tenants:` 的檔**：預期是不算租戶，並在 stderr 點名那個檔。
- **從 job 名稱猜 DB 類型要整段比對**，不能用子字串：`es` 會命中 `prometheus`，`db` 會命中 `dashboard-backend`。照 `blind_spot_discovery.py` 的 `_infer_kind_from_job`，先以 `-`、`_`、`.`、`/` 或空白切段，並留一個 `prometheus` → `unknown` 的測試。

## SAST 合規

規則正本是 [`dev-rules.md` §5](dev-rules.md)。寫程式當下要記得的：

| 要做的事 | 寫法 | 誰檢查 |
|---|---|---|
| Python 寫檔 | 用 `_lib_output` 的 `write_operator_output` 或 `write_repo_artifact`，不要自己 `open(..., "w")` 加 `chmod`；怎麼選見 [`lint-policy.md` §7](lint-policy.md) | `test_output_path_write_failure.py`、`test_raw_write_sinks_are_listed.py` |
| Python 開文字檔 | 帶 `encoding="utf-8"`，寫檔另帶 `newline=` | `open-encoding-audit` hook |
| Python 跑子程序 | 不用 `shell=True`，一定帶 `timeout=` | bandit、`check_subprocess_timeout.py` |
| Python 讀 YAML | 經 `_lib_yaml_strict` | `test_yaml_strict_only.py` |
| Python 結束碼 | 用 `_lib_exitcodes` 的具名常數，見 [`dev-rules.md` §13](dev-rules.md) | `test_tool_exit_codes.py` |
| Go `http.Server` | 設 `ReadHeaderTimeout` | 沒有自動檢查，review 時看 |
| Shell 把變數交給 Python | 走 stdin，不要插進 `-c` 的字串 | 沒有自動檢查，review 時看 |

```bash
# ❌ $1 含單引號就會壞掉，或被注入
python3 -c "import urllib.parse; print(urllib.parse.quote('$1'))"
# ✅ 用 stdin
echo "$1" | python3 -c "import sys, urllib.parse; print(urllib.parse.quote(sys.stdin.read().strip()))"
```

Shell 測試另外兩點：找含括號的 PromQL 用 `grep -F`；會呼叫 `kubectl logs` 的輔助腳本不要開 `set -euo pipefail`，容器還在建立時它會回非零。

## Go 並發測試 flake

看到 `FAIL` 同時又有 coverage 數字，代表 package 跑完了、是某個 `t.Errorf` 失敗：先找過緊的斷言，不要先懷疑編譯或環境。

| 症狀 | 原因 | 做法 |
|---|---|---|
| 送出工作後斷言狀態是 pending／running，偶爾看到 completed | worker 幾微秒就做完 | 用 barrier channel 卡住 worker；或刪掉初始狀態斷言，只驗最後狀態 |
| 時間戳晚於測試量的 `after` | `after` 在拿到快照之前量 | 先 `Get()` 拿快照，再量 `after` |
| `time.Sleep` 之後斷言「剛好 N 次」 | 測到的是排程快慢，不是契約 | 輪詢到計數穩定，再斷言與次數無關的性質 |
| 觸發次數穩定了，耗時的樣本卻還沒到 | 樣本在重活之後才記錄 | 用 `waitFor` 等到 `delta >= 觸發次數`，不要斷言相等 |
| 上一個測試的 callback 寫進這個測試的 metrics | 測試換掉了全域 metrics，而 `Close()` 不等進行中的 callback | 每個測試注入自己的 metrics，見 [Test Map 的 seam 表](test-map.md#測試注入-seam) |
| `testutil.CollectAndCount` 對 Histogram 永遠回 1 | 它數的是 series，不是樣本 | 用 `histogramSampleCount`（`config_metrics_test.go`）。帶 label 的 `HistogramVec` 不受影響 |

**barrier 的 defer 順序**：先寫 `defer m.Close()`，後寫 `defer close(barrier)`。defer 後進先出，barrier 先放開，`Close()` 才等得到 worker 結束。範例在 `components/tenant-api/internal/async/taskmanager_test.go`。

**等計數穩定**：用 `config_slow_write_stress_test.go` 的 `waitForQuiescence`。計數一直沒動也算「穩定」，所以後面要再斷言工作真的發生過（例如總和等於寫入次數）。不要替觸發次數設小的上限：忙碌的 runner 上，正常的 debounce 也曾把一次連續寫入切成 19 個窗。

**驗收**：修好後跑 `go test -race -count=20` 以上。`-race` 讓各 goroutine 的速度差更大，千分之一的問題可能變成十分之一；`-count=1` 通過不能證明修好。

## Playwright E2E 測試

怎麼跑、fixture 契約、新 spec 的模板與 tag，看 [`tests/e2e/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/e2e/README.md)。用真的螢幕閱讀器聽，看[螢幕閱讀器驗收](screen-reader-acceptance.md)。這裡只列坑。

### 頁面或工具載不起來

| 症狀 | 原因 | 做法 |
|---|---|---|
| 工具頁 404 | `docs/assets/dist/` 是 build 產物，不在 git 裡 | `make portal-build`，或直接用 `make test-e2e` |
| 首頁讀不到 `../assets/` | server 的根目錄設成 `docs/interactive/` | 根目錄要是 `docs/`；用 `npm run serve:portal` |
| 看到「Directory listing for /」 | `page.goto('/')` 會丟掉 `baseURL` 的路徑 | 寫 `page.goto('./')` |
| 找不到 `@playwright/test` | npm 設定成略過 devDependencies（`npm config get omit` 是 `dev`） | `npm install --include=dev` |
| `Cannot destructure property … undefined`，或頁面上一個 testid 都沒有 | 模組層讀了 `window.__X`，chunk 的執行順序不固定 | 改成 ESM import，見 [JSX 多檔寫法](jsx-multi-file-pattern.md#chunk-順序不能依賴全域變數) |
| 只有改到的工具測過，別的 spec 卻紅 | 改 `_common/` 或 import 關係會重排所有 chunk | 改共用模組後跑整套 E2E |

新 spec 第一次紅，先當成產品真的壞了：看有沒有出現 ErrorBoundary 畫面、`document.title` 有沒有設定，再懷疑 spec。

### 選 locator

由上往下選，越上面越不容易壞：

1. `getByRole('button', { name: 'Submit' })`
2. `getByTestId('wizard-next-btn')`，沒有 testid 就先在元件補上
3. `getByText('Generate YAML')`
4. CSS class 不要用，改樣式就壞

locator 要在真的 DOM 上剛好命中一個，不能只看原始碼推測。用 `npx playwright test <spec> --ui` 的 locator 面板看，沒有畫面的環境就印 `await locator.count()`。寫完用 `--repeat-each=3` 確認穩定。

### 斷言某個狀態之前，先讓它進入那個狀態

症狀是 `*-state-ready` 之類的 testid 等到逾時。寫 `toBeVisible()` 之前先回答：元件剛掛載、使用者什麼都沒做時，這個 testid 會出現嗎？

- 會：在元件的 `useState` 初始值確認過，直接斷言。
- 不會：spec 要先填欄位、點按鈕或 mock API，再斷言。

```ts
await loadPortalTool(page, 'simulate-preview');
await page.getByTestId('simulate-preview-tenant-id').fill('example');
await expect(page.getByTestId('simulate-preview-state-ready')).toBeVisibleWithDiagnostics();
```

狀態會變的 testid 用 `toBeVisibleWithDiagnostics()`（`import './fixtures/diagnostic-matchers'`），失敗時會列出當下看得到的所有 testid。輸入框、標題這類固定元素用一般的 `toBeVisible()` 就好。

### 讀輸入框的值

Playwright 的 `getBy*` 和 React Testing Library 不同，沒有 `getByDisplayValue`。`page.locator('input[value="x"]')` 也不可靠：React 更新的是 property，不一定反映到 attribute。

```ts
await expect(page.getByTestId('my-input')).toHaveValue('expected-value');
```

一次讀多個輸入框時，用 `page.evaluate` 讀每個元素的 `.value`，範例在 `tests/e2e/tenant-manager-deeplink.spec.ts`。

### 暫時停掉的測試與無障礙違規

- **停掉一支測試要掛 issue**，寫在宣告裡：`test.fixme('title', { annotation: { type: 'issue', description: '#<n>' } }, fn)`。`reporters/parked-tests.ts` 看執行結果，沒掛就整輪失敗。這個 annotation 就是登記，沒有另外的清單；列出全部用 `npx playwright test --list --reporter=json`。
- **不要用 `.skip()`**，ESLint 會擋。環境差異用 `--grep` tag 或 `playwright.config.ts` 的 project 處理。
- **命令列不要帶 `--reporter`**，它會取代設定檔的清單，連同上面的檢查一起拿掉。
- **a11y 的 critical 違規一律修掉**，通常是補 `aria-label`，或 `<label>` 的 `htmlFor`。其他等級暫時修不了，用 `allowedNonCriticalViolations` 設剛好的數字，不要用 `skipA11y: true`。

這道檢查看不到沒被執行的測試（被 `--grep`、`testIgnore`、`--shard` 排除，或直接刪掉的），也不管那張 issue 是否還開著。

## 迴歸測試與守衛

### 迴歸測試要先看它紅過

1. 把修法還原。
2. 跑測試，確認它**紅**，而且紅的原因就是那個缺陷。
3. 恢復修法，確認轉綠。

沒做過第 2 步的測試可能根本抓不到問題。實例：一支 deadlock 迴歸測試用 300 筆資料，修法還原後照樣綠；改成 1000 筆才重現。PR 說明的 Evidence 要寫的就是這一輪的結果，不是「我看過了」。

會卡死的缺陷，再加 `@pytest.mark.timeout(N)`，讓它幾分鐘內紅掉，而不是等 CI 逾時。

### mock 要打在呼叫端看到的名字

`from module import name` 會在匯入端建立新的名字，之後 patch `module.name` 對它沒有作用，測試照樣綠。patch 匯入端自己的那個名字，並先跑一個一定要壞的案例，確認 patch 生效。

### 改 lint 的範圍時

一起更新 docstring 第一行與 `scripts/tools/validate_all.py` 裡它的說明，再跑 `python3 scripts/tools/dx/generate_tool_map.py --generate --lang all`。`tool-map-check` 只抓得到「docstring 改了、工具表沒重生」，抓不到 docstring 忘了改。新增 lint 前先看 [`lint-policy.md` §2 與 §7](lint-policy.md)：要列舉的集合沒有明確正本時，通常不該寫成 lint。

### Mutation harness

要知道一組守衛抓不抓得到錯，就逐一改壞它守的程式，看測試有沒有轉紅。既有的目錄與 runner 是 `tests/shared/_mutation_pilot.py`（Python）與 `_go_mutation_pilot.py`（Go）。另寫一次性腳本時：

| 做法 | 不做會怎樣 |
|---|---|
| 動手前確認替換字串在檔裡**剛好命中一次** | 命中 0 次等於沒改，會被讀成「測試沒蓋到」；多次會改到別處 |
| 用 `tokenize` 確認命中處除了註解還有程式 | 只改到註解也等於沒改 |
| 每個 mutant 之前還原**全部**檔案，並放進 `finally` | 前一個 mutant 的殘留會污染後面 |
| 每個 mutant 之前清 `__pycache__` | `.pyc` 只比對 mtime 的秒數與檔案大小，同長度、同一秒的改動會跑到舊碼。`python3 -B` 不能取代，它只是不寫新的 |
| 每輪放一個語意相同的 mutant（必須存活）與一個大破壞（必須被殺） | 任一個不符，整輪數字都不能信 |

看到 mutant 存活，先問「現有的案例分得出這兩種實作嗎」，再分三類記：

- **測試缺口**：補測試。
- **可證明等價**：寫下證明，不補測試。
- **案例分不出來**：重新設計案例再跑；在那之前沒有結論，不能算成等價。

報數時各類分開列，加總要等於 mutant 總數；沒跑出結果的也要列出來。

### 註解與 commit 訊息只寫驗過的事

寫「X 會處理 Y」之前先跑一次 Y。後面的人會拿註解代替自己重推一遍，一句沒驗過的話會讓缺口永遠沒人看見。還沒驗就寫明待驗。

## Forge E2E

tenant-api 對 GitHub PR 與 GitLab MR 的寫回，除了 httptest 單元測試，另有對真服務的測試，驗 mock 測不到的事：真分頁、真 403、GitLab CE 的行為。程式在 `components/tenant-api/test/forgee2e/`，帶 `forge_e2e` build tag，所以一般的 `go test ./...` 不會跑它；沒設環境變數時每個場景都 skip，CI 另外只編譯它。

| 對象 | 怎麼跑 | 何時自動跑 |
|---|---|---|
| GitLab CE | `bash scripts/ops/forge_e2e_run.sh`，用完要移除容器就加 `TEARDOWN=1` | 每晚，`forge-e2e-gitlab.yaml` |
| GitHub sandbox（`vencil/tenant-api-e2e-sandbox`） | 觸發 `forge-e2e-github.yaml` | 同 repo 的 PR、push 到 main；fork 的 PR 沒有 secret，會 skip |

⛔ GitHub 那支 workflow 不能改用 `pull_request_target`：它會把有寫入權的 token 交給 fork 的程式碼。

要注意的：

- **不要在 CI 可能正在跑時於本機跑 GitHub 測試**。清理程式會掃整個共用 sandbox。
- **超過 100 個 PR 的分頁測試**讀的是 sandbox 裡長期開著的 PR（分支前綴 `tenant-api/fixture/`，清理時跳過），因為每次重建會撞 GitHub 的次級速率限制。不夠時測試會 skip；要補就手動觸發 workflow，勾 `seed_pagination_fixture`。
- **測試用的 tenant id 要含 `run_id` 與 `run_attempt`**，只靠秒級時間戳，同一秒的兩輪會撞名。

改 GitLab 啟動腳本時會踩到的（腳本已處理，不要改掉）：

| 症狀 | 原因與做法 |
|---|---|
| 容器啟動就結束 | 設了 `GITLAB_ROOT_PASSWORD` 且含常見字會被拒。不要設，token 用 `gitlab-rails runner` 產生 |
| 從 host 打 `/-/health` 是 404 | 只對 127.0.0.1 開放。改看 `docker inspect` 的健康狀態 |
| 已經 healthy，API 仍回 502／503 | 內部服務還在暖機。準備資料的呼叫要重試 |
| 大量建分支與 commit 時偶爾回 400 | 新分支還沒同步完。用 Files API 的 `start_branch` 一次建好分支並 commit |
| 首次啟動偶爾失敗 | logrotate 的設定步驟不穩，整個容器重建一次 |

## CI job 逾時上限

每個 workflow job 都要寫 `timeout-minutes`，值是整數，不用 `${{ }}`；沒寫就是 GitHub 預設的 6 小時。規則由 `tests/ops/test_workflow_job_timeouts.py` 檢查，完整條件在它的 docstring。

- **值怎麼定**：跑 `make workflow-timeouts`，照 `suggest` 欄寫。出現 `TOO_TIGHT` 就調高；沒有執行紀錄的顯示 `NO_SAMPLES`。
- **job 裡面的逾時要更短**：Go 的 `-timeout`、`timeout` 指令、`ci_flake_retry.py --timeout`、`BUDGET_MIN` 都要小於 job 上限，這樣先停下的是它們，才留得下 goroutine dump 或預算訊息。這些值也要寫成字面值。
- **刻意高於建議值時**，在 workflow 裡就地寫理由。
