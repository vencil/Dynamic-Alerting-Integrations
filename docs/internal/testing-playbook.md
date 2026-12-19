---
title: "測試注意事項 — 排錯手冊 (Testing Playbook)"
tags: [documentation]
audience: [all]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---
# 測試注意事項 — 排錯手冊 (Testing Playbook)

> K8s 環境排錯、負載注入陷阱、程式碼品質規範。
> **相關文件：** [Benchmark Playbook](benchmark-playbook.md)（方法論、踩坑）· [Windows-MCP Playbook](windows-mcp-playbook.md)（docker exec 模式）· [GitHub Release Playbook](github-release-playbook.md)（push + release 流程）

### Quick Action Index

> AI agent 直接跳到需要的操作步驟，跳過敘事。

| 我要做什麼 | 跳到 |
|-----------|------|
| 跑測試前準備 | [§測試前置準備](#測試前置準備) |
| K8s 環境問題排錯 | [§K8s 環境問題](#k8s-環境問題) |
| 負載注入（connections/cpu） | [§負載注入](#負載注入-load-injection) |
| conf.d/ YAML 格式問題 | [§conf.d/ YAML 格式陷阱](#confd-yaml-格式陷阱) |
| 寫 PromQL 規則或它的 promtool 測試 | [§PromQL rule-test traps](#promql-rule-test-traps) |
| SAST 規則合規 | [§SAST 合規](#sast-合規) |
| Playwright E2E | [§Playwright E2E](#playwright-e2e-測試portal-smoke-tests) |
| Go 並發 flake 修法 | [§v2.6.x Go 並發測試 flake](#v26x-lessons-learned--go-並發測試-flake2026-04-11) |
| 程式碼品質規範 | [§程式碼品質規範](#程式碼品質規範) |
| 守衛程式碼跑 mutation | [§v2.10.0 Mutation harness + 宣稱紀律](#v2100-lessons-learned-mutation-harness-and-claim-discipline-2026-08-09-pr-1370) |

## 測試前置準備

1. **Dev Container**: `docker ps` → `vibe-dev-container` 運行中
2. **Kind 叢集**: `docker exec vibe-dev-container kubectl get nodes` 正常
3. **PyYAML**: `docker exec vibe-dev-container python3 -c "import yaml"` (失敗則 `pip3 install pyyaml`)
4. **清理殘留**: `docker exec vibe-dev-container pkill -f port-forward` + `make load-cleanup`

## K8s 環境問題

| # | 問題 | 修復 |
|---|------|------|
| 1 | Helm upgrade 不清理舊 ConfigMap key | `kubectl delete cm threshold-config -n monitoring` → `helm upgrade` |
| 2 | Helm field-manager conflict | 見 [Windows-MCP Playbook → Helm 防衝突](windows-mcp-playbook.md#helm-upgrade-防衝突) |
| 3 | ConfigMap volume 更新延遲 30-90s | hot-reload 驗證需等 45+ 秒 |
| 4 | Metrics label 順序 (`component,metric,severity,tenant`) | grep 用 `metric=.*tenant=`，不要反過來 |
| 5 | 手動改值／demo 殘留值 | 測試前把 conf.d 改回並重新部署恢復預設，負載測試用 `make load-cleanup` |

## Projected Volume 架構

15 個獨立 ConfigMap 透過 `projected` volume 投射至 `/etc/prometheus/rules/`：

```
configmap-rules-{mariadb,kubernetes,redis,mongodb,elasticsearch,oracle,db2,clickhouse,postgresql,kafka,rabbitmq,jvm,nginx,custom,platform}.yaml
```

每個 DB Rule Pack 含 `*-recording.yml` + `*-alert.yml`；Platform 含 `platform-alert.yml`。全部設定 `optional: true`（Zero-Crash Opt-Out）。

修改單個 Rule Pack 只需 apply 對應 ConfigMap。刪除後 Prometheus 會移除規則，總延遲 = kubelet 同步 projected volume（30–90s）+ config-reloader sidecar 偵測並 POST `/-/reload`。（#1246 更正：舊版寫「自動移除」但當時 **Prometheus 側根本沒有 sidecar**，volume 同步完規則仍留在記憶體、要人工 reload 或重啟才消失。）

## config-reloader Sidecar 行為

平台有**兩個** config-reloader sidecar，行為相同但守的東西不同：Prometheus 側守 `/etc/prometheus/rules`（Rule Pack，#1246 補上），Alertmanager 側守 `/etc/alertmanager`（路由設定，#1243 由 `configmap-reload` 換成 `prometheus-config-reloader`）。

**關鍵洞察：** sidecar 監聽的是 Projected Volume 的**檔案內容變更**，不是 ConfigMap annotation 或 metadata。

- `--apply` 模式（Alertmanager）：直接更新 ConfigMap `data` → 自己 POST `/-/reload` → **不依賴 sidecar 偵測**
- 僅修改 annotation 而 data 不變 → sidecar **不會偵測到變更**
- 測試 reload 時，必須改變實際 config 內容；kubectl annotate 無法觸發 sidecar
- ⚠️ **`prometheus.yml` 不在此機制內**：它以 `subPath: prometheus.yml` 掛載，而 Kubernetes 對 subPath 掛載**不傳播** ConfigMap 更新——檔案在 Pod 內永遠不會變，sidecar 就算 reload 也是重讀同一份。改主設定必須重啟 Pod。

## 負載注入 (Load Injection)

### 負載類型

| Type | 指令 | 觸發 Alert | 機制 |
|------|------|-----------|------|
| `connections` | `run_load.sh --type connections` | MariaDBHighConnections | 95 idle connections via PyMySQL |
| `cpu` | `run_load.sh --type cpu` | MariaDBHighSlowQueries | sysbench OLTP 16 threads |
| `stress-ng` | `run_load.sh --type stress-ng` | PodContainerHighCPU | Alpine CPU burn (100m limit) |
| `composite` | `run_load.sh --type composite` | MariaDBSystemBottleneck | connections + cpu 同時 |

### 關鍵設計約束

**連線數 < `max_connections` - 5：** MariaDB `max_connections=100`，`mysqld_exporter` 需至少 1 個連線槽。設 95 條連線時 exporter 正常，alert fires（`Threads_connected=96`）。100 以上 exporter 被鎖死，指標 stale。

**單進程持連：** 一個 Python process 持有 95 個 `pymysql.connect()` objects（~50MB）。不要用多進程 `mariadb -e "SELECT SLEEP(600)" &`（OOM）。

**Composite 在 Kind 可能觸發 MariaDBDown：** 95 idle + sysbench 額外連線可超 `max_connections`。僅觸發 connections alert 用 `--type connections` 單獨注入。

### Container Image

| 用途 | Image | 原因 |
|------|-------|------|
| Connection Storm | `python:3.12-alpine` + PyMySQL | 單進程持多連線，~128Mi |
| CPU Burn (sysbench) | `severalnines/sysbench` | 標準 OLTP image |
| Container CPU 壓測 | `alpine:3.19` + shell loop | `stress-ng` image 有 PATH 問題；`while true; do :; done` 最可靠 |

### YAML Heredoc 中嵌入 Python

```yaml {.illustrative reason="❌／✅ 對照：同一個 command 鍵寫兩次，是兩種寫法並列，不是一份可照抄的設定"}
# ❌ heredoc 內嵌 heredoc → YAML parser 崩潰
command: |
  python3 - <<'PYEOF'
  import pymysql
  PYEOF

# ✅ 用 python3 -c "..." inline
command: |
  python3 -c "
  import pymysql, time
  conns = [pymysql.connect(host='$HOST', ...) for _ in range(95)]
  time.sleep(600)
  "
```

### 清理機制

所有負載路徑必須有 cleanup trap：

```bash
cleanup() {
  "${SCRIPT_DIR}/run_load.sh" --cleanup 2>/dev/null || true
  cleanup_port_forwards
}
trap cleanup EXIT
```

`run_load.sh --cleanup` 透過 label selector 一次清除：`kubectl delete jobs,pods -l app=load-generator --all-namespaces`。

### 場景執行順序

同時跑多場景時，Connection Storm 會搶光連線：1) stress-ng → 2) cpu → 3) connections。或直接用 `composite`（自動按正確順序）。

## HA 相關測試

### Recording Rules — max vs sum

threshold-exporter 多 replica 時，每個 Pod 匯出相同 `user_threshold`。聚合必須用 `max by(tenant)`，否則閾值翻倍。真實 DB 指標仍用 `sum by(tenant)`。

### HA 部署驗證

| 項目 | 驗證指令 | 期望 |
|------|----------|------|
| 2 Pods Running | `kubectl get pods -n monitoring -l app=threshold-exporter` | 2/2 Ready |
| PDB 存在 | `kubectl get pdb -n monitoring` | `minAvailable: 1` |
| AntiAffinity | `kubectl get deploy ... -o jsonpath='{.spec.template.spec.affinity}'` | 含 `podAntiAffinity` |
| RollingUpdate | `kubectl get deploy ... -o jsonpath='{.spec.strategy}'` | `maxUnavailable: 0` |

### HA 故障切換

Kill Pod 後「PDB 保住 1 Pod、alert 不中斷」**沒有自動化覆蓋**；「閾值不翻倍」由 `scripts/tools/lint/check_ha_threshold_aggregation.py` 靜態守（現況與缺口見 [驗證場景](../scenarios/verified-scenarios.md)）。

`helm upgrade` 後 replicas 可能被覆蓋 → `kubectl scale deploy threshold-exporter -n monitoring --replicas=2`。

## PromQL rule-test traps

（標題刻意用 ASCII：mkdocs 的 slugify 會剝掉 CJK，中文標題的頁內錨點在 github.com 與 mkdocs 兩邊對不上。）

- **`scalar - vector` 繼承 vector 的 label**（例：`time() - gauge`）；含它的 `and` 兩側 label 集合要相符才配得上。聚合後接 `and` 時別用裸 `sum()`——label 全清空，永遠配不到帶 scrape topology label 的另一側；用 `sum without (<雜訊維度>)` 只收斂雜訊維度。
- **promtool fixture 的 `input_series` 要帶真實 scrape label**（`instance`／`job`／`namespace`／`pod`），否則量不到上一條那種「兩側 label 不匹配」的靜默失敗。
- **跨 rule group 的精確 `$value` 斷言會 flake**：alert 讀另一個 group 的 recording rule 時，promtool 同一個 tick 內的 group 求值順序不固定。改用與值無關的斷言；要 end-to-end 的 firing 斷言就寫 `count(ALERTS{alertname="…",alertstate="firing"}) == 1`——裸 `ALERTS{}` 的 label 集合在 vmalert 多一個 `alertgroup`，會打紅 `make rulepack-vmalert-test`。⛔ 別為了修測試把 recording rule 搬進 alert 的 group：那是拿出貨的 rule pack 去解 harness 的問題。
- **promtool flake 沒有 retry 墊片**：`scripts/ops/ci_flake_retry.py`／`flaky-tests.yaml` 只重試 Go 測試 ⇒ promtool 的 flake 只能根治，不能登記。
- **數離散事件的規則，回歸測試要含「短命 series」形狀**（多條各自從 0 起算、活不滿整個窗的 series）；驗收法＝把規則還原成 `increase()`，新測試必須轉紅。為什麼不用 `increase()` 見 `rule-packs/rule-pack-kubernetes.yaml` 的 OOM 規則註解。
- **百分比的渲染方式要和 `$value` 的尺度一致**（#978）：0–1 的比值用 `{{ $value | humanizePercentage }}`，已經是 0–100 的值用 `{{ $value | printf "%.1f" }}%`，同一條告警不要混用。混用的結果是 100% 顯示成「1%」或 85 顯示成「8500%」。尺度從 expr 推不出來（`:ratio` 這種命名會說謊），所以閘門 `check_percent_render_pinned.py` 改要求：凡是這樣渲染百分比的 annotation（`humanizePercentage`、`}}%`、全形 `％`、printf 裡的 `%%`），都要有一個 firing case（`exp_alerts` 非空）在 `exp_annotations` 逐字寫出渲染結果，錯的數字就會出現在 diff 裡。既有的缺口列在 `tests/rulepacks/percent_render_baseline.yaml`。
- **fire 與 no-fire 兩個 case 的 alertname 要一起改**：規則不存在時 promtool 對 `exp_alerts: []` 也回空 ⇒「空對空」假綠（`tests/dx/fixtures/custom_alerts_promtool/`）。
- **`keep_firing_for` 只加在實測會翻轉的告警上，並配一支釘住翻轉波形的 promtool 測試**（[#4348](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4348) 裁決；先例：`ContainerCrashLoop`、`NodeNotReady`）：值取決於翻轉週期、不能由 `for:` 推導；它不看 expr，進入維護後要等這段時間才安靜，所以不全面套用。warning／critical 兩層要帶相同的值，由 `check_critical_tier_twins.py` 擋。

## JSX Dependency Loading & Portal Modularization

TD-030z 之後 portal 工具一律以 esbuild ESM dist-bundle 載入（`docs/assets/dist/<name>.js`）；frontmatter `dependencies:` 僅為文件性註記，build 時被 strip，**不參與載入**。模組間依賴一律走 ESM import（dev-rules §S6）：`self-service-portal.jsx` import 三個 tab，tabs import `_common/` 模組（用到共享 UI 元件 MetricAutocomplete / RulePackSelector 的 tab 另 import `portal-shared.jsx`）。

- **測試陷阱**: 修改 `_common/` 或 portal-shared 會連動影響三個 tabs，需完整迴歸測試；單獨改某 tab 風險較低
- **module-eval throw 偵測**: ESM bundle 評估期 throw 不觸發 `script.onerror`（只 fire window `error` 事件，`onload` 照常）→ jsx-loader 對此顯示 error banner；e2e smoke（`portal-tool-smoke.ts`）斷言無 same-origin pageerror + `#root` 非空。此防線建立前，這類失敗完全靜默：CI 綠、prod 空白頁（self-service-portal 曾因 tab 在 module scope destructure 一個從未被 import 的 `window.__portalShared` 而整包載入即 throw，smoke 三項檢查全過）

修改任何 portal 檔案後，要在本機看結果就 `make portal-build` 重建 dist（dist 不進 git，只 commit source；各消費端自己 build，#3738）。新工具只要加進 `docs/assets/tool-registry.yaml`：build entry、Hub 卡片與 `?flow=custom` 的白名單都讀它（後兩者經 build 寫出的 `dist/tool-registry.json`），沒有另一份清單要同步。

## CI Matrix × Snapshot Testing（Phase .d）

### GitHub Actions CI 運行

CI matrix 配置：Python 3.13 × Go 1.26（自 v2.5.0 起統一為單一版本）。新工具應在本地通過 `pytest -v --cov-fail-under=85` 且 `mypy scripts/tools/_lib_*.py` 無誤後才提交。

### Snapshot 測試工作流

JSON 輸出格式快照由 `tests/lint/test_snapshot_v2.py` 驗證（更新：`UPDATE_SNAPSHOTS=1 pytest tests/lint/test_snapshot_v2.py`）。

CLI `--help` **不再使用全文快照**（任何 wording / 空白 / 排版微調都會 break，且 py-version 後綴快照在 CI py3.13 只會 auto-create+skip、無回歸價值）。改由 `tests/shared/test_help_contract.py` 斷言結構契約：flag 存在性、required flag、enum choices；描述文字可自由調整不動測試。新增 / 移除 flag 時同步更新該檔 `HELP_CONTRACTS`。

### Exit-code 合約（0/1/2，#452 Track A）

da-tools Python 工具與 Go binary（da-guard / da-parser）共用同一 exit-code SSOT [`scripts/tools/_lib_exitcodes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/_lib_exitcodes.py)：

| Code | 常數 | 語意 |
|---|---|---|
| `0` | `EXIT_OK` | 乾淨；沒事可修 |
| `1` | `EXIT_VIOLATION` | 工具正常跑完、發現 **user-actionable** 問題（違規 / drift / 發現 / 驗證失敗 / `--ci` fail-on-finding）。CI gate fail 在此 |
| `2` | `EXIT_CALLER_ERROR` | 工具**無法執行**：bad/missing args、檔案/路徑不存在、連線失敗、malformed 輸入、缺前置 binary、IO 失敗、未捕捉 crash。argparse 對未知 flag 本就 exit 2，與此一致 |

**寫工具鐵則**：import 具名常數、不寫 magic number；caller-error 走 `2` 不要混進 `1`（否則 automation 無法區分「規則違反」vs「工具壞掉」）。詳見 [`dev-rules.md` §13](dev-rules.md)。

**Gate（`tests/shared/test_tool_exit_codes.py`）** 對 `scripts/tools/{ops,dx,lint}/` 全部 CLI-entrypoint 工具驗三件事：(1) `--help` → `0`；(2) 未知 flag → **恰好 `2`**（不只是「非零」——這是約定的可觀測邊界）；(3) SSOT 常數確為 `0/1/2`。新增工具自動納入 parametrize。

**認可例外**（非 0/1/2 純式）——改動須連帶遷移文件 + CHANGELOG：
- `diag_pr_ci.py`：`0/1/2/3`，exit 3 = `EXIT_NETWORK_BLOCKED`（api.github.com 不可達 → 換 host），[windows-mcp-playbook](windows-mcp-playbook.md) trap #64 載明。
- bad-flag-exit-2 gate 的 2 個豁免（`check_aria_references.py` / `axe_lite_static.py`）：positional-path CLI，未知 flag 被當路徑 → uncaught FileNotFoundError → crash（[#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090) 前是 exit 1，之後經 `_lib_exitcodes` 的 crash hook 是 exit 2，但仍是 traceback 而非拒絕 flag）；於 `INVALID_ARG_EXIT2_EXEMPT` 明文列管。

## Performance Benchmark

> **已拆分為獨立 Playbook：** [Benchmark Playbook](benchmark-playbook.md)（方法論、執行環境、踩坑記錄）
> **量測數據：** [benchmarks.md](../benchmarks.md) · **pytest-benchmark 基線表：** [test-map.md § Benchmark 基線](test-map.md#benchmark-基線)

### 負載下的 Alert 驗證基線

| 場景 | 觸發指標 | 實測值 | 閾值 | Alert |
|------|---------|--------|------|-------|
| Connection Storm (95 conn) | `tenant:mysql_connection_usage:percent`（threads_connected ÷ max_connections） | 96%（96 ÷ 100） | 70% | `MariaDBHighConnections` FIRING |
| stress-ng (CPU limit 100m) | `tenant:pod_weakest_cpu_percent:max` | 97.3% | 70% | `PodContainerHighCPU` FIRING |
| sysbench (16 threads) | `mysql_global_status_slow_queries` | 運行中 | — | `MariaDBHighSlowQueries` |
| composite | connections AND cpu | — | — | `MariaDBSystemBottleneck` |

### 手動觀察入口（無自動化斷言）

上表是手動量得的基線，不是測試斷言。要在 live 叢集重現：`make load-composite TENANT=<tenant>` 施加 connections + sysbench，觀察 Prometheus 告警，`make load-cleanup`（只掃 `db-*` namespace）清除後，recording rule 與 alert rule 在下一輪 evaluation 看不到超標值即轉 resolved——`for` 只管 pending → firing，規則沒有 `keep_firing_for`。`TENANT` 須為 namespace 名稱等於 tenant 的 MariaDB tenant。**沒有任何 CI／排程在跑這條 firing → resolved 路徑**（缺口列在公開 [驗證場景](../scenarios/verified-scenarios.md) 的缺口清單）。原本的 `make demo`／`make demo-full`（`scripts/demo.sh`）已於 [#1989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1989) 刪除。

## 程式碼品質規範

### Shell → Python 注入防護

```bash
# ❌ $1 含單引號時注入/斷行
python3 -c "import urllib.parse; print(urllib.parse.quote('$1'))"
# ✅ 透過 stdin 傳遞
echo "$1" | python3 -c "import sys, urllib.parse; print(urllib.parse.quote(sys.stdin.read().strip()))"
```

### Python import 規範

所有 import 放模組頂部（標準庫 → 第三方 → 本地），test method 內不應有 import。

### Shell 測試注意

- **grep PromQL 特殊字元**：用 `grep -F "max by(tenant)"` 做 literal match
- **修改輸出格式時**：搜尋所有 `assert_.*contains` 確認同步更新
- **`set -euo pipefail`**：負載測試輔助腳本不宜用（`kubectl logs` 對 ContainerCreating Pod 返回非零）
- **onboard_platform.py 分類**：Perfect / Complex / Unparseable（migrate_rule.py 不分類：規則原樣遷移，被拒的逐條列出）

### CI 同步守衛

CI workflow 與 build script 的工具清單容易 drift。用守衛測試自動偵測。`bump_docs.py` 的 rules 應涵蓋所有帶版號的檔案。

### CI job 逾時上限

每個 workflow job 都要有 job 層級的 `timeout-minutes`，值是正整數字面值（不是 `${{ }}`）；沒設就沿用 GitHub 預設的 6 小時，卡住的 job 會佔住 runner 與 required check 一整天（[#4999](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4999)）。reusable workflow 呼叫（job 層級 `uses:`）例外。job 內的預算與內層逾時（`BUDGET_MIN`、`BUDGET_S`、Go 的 `-timeout`、coreutils `timeout`、`ci_flake_retry.py --timeout`，沒寫時取該腳本的預設值）必須**小於**該 job 的上限；值不是字面值（變數、`${{ }}`）時守衛直接紅，要改成字面值或在守衛裡列例外，好讓內層機制先講話（成本閘門自己的訊息、Go 測試的 goroutine dump），而不是 runner 直接砍掉。每個上限也不得低於 `MIN_CAP`（從報告工具 import）：對耗時大於 0 的 job，報告一定不會標的最小上限。這三條都由 `tests/ops/test_workflow_job_timeouts.py` 離線檢查。

上限該多少不在 repo 裡存快照：`make workflow-timeouts` 依 Actions 最近成功 run 算每個 job 的 p95／最大值，列出兩個值（公式只定義在 `scripts/tools/dx/workflow_timeouts.py`）：`floor`，低於它（或低於歷史最長）就標 `TOO_TIGHT`；`suggest`，寫入上限時用的值，比 floor 高一格（多 5 分再進位到 5 的倍數）。沒有樣本的 job 標 `NO_SAMPLES`。它只報告；刻意偏離公式的上限（綁內層預算的、release 一族）一律**高於**建議值並在 workflow 裡就地寫理由。floor 是全部 job 的下限，報告出現 `TOO_TIGHT` 就代表有上限漂移到下限之下（或耗時變長），照 `suggest` 調。

多留的那一格是遲滯：照建議值寫入的上限至少比 floor 高 5 分，p95 至少要漲約 2.5 分（floor 走 `2 × p95` 那一臂時）、在 `p95 + 15` 那一臂時要漲 5 分，才會被標。沒有這一格時，上限剛好等於進位後的 floor，p95 漲 0.01 分就跨格（2026-12-19 一天內出現三次）。

### 文件計數驗證

CHANGELOG / CLAUDE.md 的測試計數必須在 `pytest -v` 執行後才寫入。先跑 pytest → 逐 class 加總交叉驗證 → 再更新文件。

### 版號管理

> **完整版號治理流程見 [GitHub Release Playbook](github-release-playbook.md)**。
> 各版號線各有各的生命週期；線的清單以 `.github/workflows/release.yaml` 的 `on.push.tags` 為準（另加平台 tag `v*`）。

測試相關的版號重點：

- **`bump_docs.py --check`** 驗證全 repo 版號一致性。⚠️ **沒有任何 pre-commit hook 跑它**——`version-consistency` hook 跑的是 `validate_docs_versions.py`，是另一支工具。版號／計數漂移只有 `make version-check`（tag 前必跑）與 `Version Consistency` job（`validate.yaml`，每支 PR 與每次 push 到 main 都跑；本機不跑）看得見
- **避免 `replace_all` 批次改版號**：用 `bump_docs.py` 按版號線分別處理，改完後 `--check` 驗證
- **文件計數**必須在 `pytest -v` 執行後才寫入（見上方「文件計數驗證」）

## SAST 合規

| 項目 | 規則 | 驗證 |
|------|------|------|
| Go G112 | `ReadHeaderTimeout` 必設 | `grep ReadHeaderTimeout components/threshold-exporter/app/main.go` |
| Python CWE-276 | 寫檔後 `os.chmod(path, 0o600)` | `grep -rn "os.chmod" scripts/tools/` |
| Python B602 | `subprocess` 禁止 `shell=True` | `grep -rn "shell=True" scripts/` (期望: 0) |
| Python 編碼 | `open()` 帶 `encoding="utf-8"` | `grep -rn "open(" scripts/tools/ \| grep -v encoding` (期望: 0) |

新增 Python 工具寫檔時，每個 `open(..., "w")` 後必須接 `os.chmod(path, 0o600)`。

## conf.d/ YAML 格式陷阱

### tenants: wrapper 格式

`conf.d/` 實際使用 **wrapped format**，所有新工具必須處理：

```yaml
# ✅ 實際格式（conf.d/db-a.yaml）
tenants:
  db-a:
    mysql_connection_usage_percent: "70"
    _routing:
      receiver: { type: "webhook", url: "https://hooks.example.com/alerts" }
```

```yaml {.illustrative reason="❌ 反例：本節要工具別假設的扁平形狀；當成 fragment 讀它合 schema，錯在形狀不在內容，所以不是 .expect-invalid"}
# ❌ flat 格式（僅用於簡化測試或文件範例）
mysql_connection_usage_percent: "70"
```

**偵測方法：** 載入 YAML 後檢查 `"tenants" in data and isinstance(data["tenants"], dict)`，若存在則 drill into nested structure。

**測試要求：** 每個讀取 conf.d/ 的工具至少需要兩組測試：`test_*_flat()` 和 `test_*_wrapped()`。已知踩坑工具：`config_diff.py`、`blind_spot_discovery.py`。

### 字串匹配：segment vs substring

Job name 到 DB type 的推斷不能用 substring matching：

```python
# ❌ "es" in "prometheus" → True（誤判為 elasticsearch）
# ❌ "db" in "dashboard-backend" → True（誤判為 db2）

# ✅ Segment matching — 以 -_./空格 切割後做完整匹配
segments = set(re.split(r'[-_.\s/]+', job_lower))
for keyword, kind in JOB_DB_MAP.items():
    if keyword in segments:
        return kind
```

**回歸測試必備：** 加一個 false-positive case（如 `"prometheus"` → `"unknown"`）防止未來改動退化。

## Forge E2E（tenant-api real-forge，#616）

tenant-api 的 PR/MR write-back（`internal/github` / `internal/gitlab`）除了 httptest mock 單元測試（確定性協定，#615），另有 **real-forge E2E** 捕捉 mock 測不到的環境擬真：真分頁、真 403、CE 專屬行為。測試在 `components/tenant-api/test/forgee2e/`，以 `//go:build forge_e2e` 隔離 —— 正常 `go test ./...` **不會編到也不會跑**；env 未設時每個場景 **SKIP**（CI 永不打真 forge）。

- **Track 2（GitLab CE，已實測）**：`bash scripts/ops/forge_e2e_run.sh`（本機 + nightly `forge-e2e-gitlab.yaml`）。已對 `gitlab/gitlab-ce:18.11.3-ce.0` 跑過 403 / full-loop / pagination(>100) 全綠。目前的 pin 以腳本內 `GITLAB_CE_IMAGE` 的預設值為準，由 Renovate 維護（[#2442](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2442)）。
- **Track 1（GitHub，已 provision + 已實測）**：same-repo `pull_request` + `push:main` + dispatch 觸發（**嚴禁 `pull_request_target`** — 經典 pwn-request 會洩 PAT），fork PR 無 secrets → skip。sandbox `vencil/tenant-api-e2e-sandbox` + `E2E_GITHUB_TOKEN`(寫) / `E2E_GITHUB_RO_TOKEN`(讀) 已備；403 + full-loop + branch-primary janitor 已對真 `api.github.com` 跑綠（#634）。
- **GitHub >100-PR 真分頁 fixture（#636）**：GitHub secondary rate limit（~80 content/min）+ production `gh.Client` 不重試，故**不** per-run seed；改在 sandbox 一次性建 ~105 個長存 open PR（前綴 `tenant-api/fixture/`，**janitor 跳過不掃**），`TestForgeE2E_GitHub_Pagination` **只讀**斷言 >100 且每個 PR number 只出現一次。seed：手動跑 `forge-e2e-github.yaml` 的 `workflow_dispatch` 並勾 `seed_pagination_fixture`（內部設 `E2E_GITHUB_SEED_FIXTURE=1`、冪等 top-up、走會重試 secondary-limit 的 `ghSeeder`）；未 seed 前分頁測試 **skip-until-seeded**（非阻塞）。⚠️ janitor 是 shared-sandbox 廣掃（concurrency 序列化），別在 CI 可能跑時本機跑。
- **PR CI**：因 build-tag 隔離，加了 `go test -tags forge_e2e ./test/forgee2e/...` compile-check step（無 env → 全 skip）防止 tag-gated code 腐爛。

### 起 GitLab CE 的雷（都已 codify 進 `forge_e2e_run.sh`）

1. **`GITLAB_ROOT_PASSWORD` 被拒**：GitLab 18 拒絕含「常見字」的密碼（`…Pass…` 被擋，容器 Exited 1）。**別設它** → 用自動產生的；token 改用 `gitlab-rails runner` 鑄造。
2. **host `/-/health` 回 404**：GitLab 的 monitoring 端點 IP-whitelist 到 127.0.0.1，從 host（NAT 來源 IP）打一律 404，即使已就緒。就緒判斷用 **`docker inspect --format '{{.State.Health.Status}}'`**（容器內建 healthcheck）；一般 `/api/v4/*` 從 host 可達（無白名單）。
3. **Phantom readiness**：`/-/health` 200（或 healthy）後 Gitaly / Sidekiq 仍可能暖機 → 立刻打 API 會 502/503/timeout。seeding API 呼叫包 retry（rails runner 鑄 token + 5xx 退避重試）。
4. **Gitaly seeding race**：先建 branch（空 ref）再用 Files API commit，bulk seeding 到 ~第 36 筆會 400「You can only create or edit files when you are on a branch」（新 branch 尚未傳播到 Gitaly）。**解**：用 Files API 的 `start_branch` 參數**原子地**建 branch + commit 一次完成（`commitFileNewBranch`），無跨呼叫 race。forge client 不提供建立／刪除 branch 的方法；seeding 與清理一律走 seeder 的原始 API 呼叫。
5. **logrotate omnibus reconfigure flake**：fresh boot 偶發 `runit_service[logrotate] … exit 1` 導致 reconfigure 失敗、容器 Exited 1。`forge_e2e_run.sh` 的 boot 帶 1 次重試吸收；`wait_health` 偵測容器中途 exit 即 fail-fast（不空等 timeout）。
6. **CI 並發唯一性**：test tenant id + branch + PR title 須含 `${{ github.run_id }}-${{ github.run_attempt }}`（namespace 在 **tenant id**，非僅 branch suffix；勿只靠秒級 timestamp — 同秒會撞）。

## 自檢方法論

新功能完成後執行兩輪自檢：

**第一輪（正確性）：**
1. 逐檔重讀原始碼 — 聚焦實際 conf.d/ 格式是否對齊
2. 重讀測試 — 確認測試用的 fixture 與真實格式一致
3. 交叉比對 CLAUDE.md 工具表、CHANGELOG 計數、README 工具數

**第二輪（完整性）：**
1. 測試覆蓋盲區 — edge case（timeout、空輸入、格式混合）
2. 跨文件一致性 — `grep -rn` 搜尋版號、工具數、§ 交叉引用
3. `bump_docs.py --check` + `pytest -v` 全套驗證

## 文件敘述風格

### da-tools 容器優先

所有面向使用者的文件（byo-*、migration-guide、shadow-monitoring-sop）中的工具用法，以 `docker run ghcr.io/vencil/da-tools:<ver>` 為主要範例。raw `python3 scripts/tools/...` 寫法僅在「本地開發」或「CI pipeline」上下文使用。

**檢查方式：** `grep -rn "python3 scripts/tools/" docs/` — 面向使用者的文件中不應出現（`docs/internal/` 例外）。

## v2.1.0 Lessons Learned — Go / Backstage / 覆蓋率（2026-03-15）

> **自動化覆蓋摘要：** 本節 11 條中，#9 frontmatter 解析已有 `test_check_frontmatter_versions.py` 覆蓋（🛡️），#10 coverage 格式已有 `test_coverage_gap_analysis.py` 覆蓋（🛡️），#11 triple globals 已有 `test_check_frontmatter_versions.py` 覆蓋（🛡️）。其餘為設計模式知識，不適合自動化。

### Go Incremental Reload 設計模式

1. **per-file hash + parsed config cache 是增量 reload 的核心**：`fileHashes map[string]string` 追蹤每個檔案的 SHA-256，`fileConfigs map[string]ThresholdConfig` 快取已解析的部分配置。變更偵測只需比對 hash，未變更檔案直接從 cache 取用
2. **4 phase 增量載入保證正確性**：(1) scan hashes → (2) diff changed/added/removed → (3) selective re-parse only changed → (4) mergePartialConfigs from cache。Phase 4 的 deterministic merge（sorted filenames）確保結果與 fullDirLoad 一致
3. **boundary rules 需要在 merge 後重新套用**：cardinality guard (500 per-tenant) 和 schema validation 必須在最終合併後執行，不能在 partial config 階段做

### Backstage Plugin 整合模式

> 🗄️ #4-5 已歸檔至 [archive/lessons-learned.md](archive/lessons-learned.md)（Backstage 整合已穩定）

### 覆蓋率攻略技巧

6. **time.sleep mock 用 module-level patch**：`monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)` 而非 `@patch("time.sleep")`，確保只 mock 目標模組的 sleep 不影響其他模組
7. **觀測迴圈測試需要同時 mock query + sleep + file I/O**：`query_prometheus` 回傳固定數據、`time.sleep` no-op、`tmp_path` 接收 CSV 輸出，三者缺一不可
8. **CSV 輸出驗證用 csv.reader 而非字串比對**：`csv.reader()` 自動處理 quoting 和 escaping，比 `split(",")` 更健壯

### DX 工具測試模式

9. 🛡️ **frontmatter 解析需處理 `---` delimiter edge cases**：檔案開頭非 `---`、frontmatter 未閉合、多個 `---` 區段都需要測試。用 `re.compile(r"^---\s*$")` 比固定字串比對更寬鬆 `[已自動化於 test: test_check_frontmatter_versions]`
10. 🛡️ **coverage text output 格式依 pytest-cov 版本不同**：regex pattern 需足夠寬鬆以匹配不同版本的空白和對齊，`r"^(\S+\.py)\s+(\d+)\s+(\d+)\s+(\d+)%\s*(.*)?$"` 涵蓋主流格式 `[已自動化於 test: test_coverage_gap_analysis]`
11. 🛡️ **monkeypatch triple globals 隔離檔案系統**：`check_frontmatter_versions` 同時依賴 `DOCS_DIR`、`REPO_ROOT`、`CLAUDE_MD` 三個 module-level 常數，全部需要 monkeypatch 到 tmp_path `[已自動化於 test: test_check_frontmatter_versions]`

---

## v2.1.0 Lessons Learned — 關聯分析 / 漂移偵測 / Lint（2026-03-15）

> **自動化覆蓋摘要：** 本節 11 條中，#1-3 已有 `test_alert_correlate.py` 覆蓋（🛡️），#4-6 已有 `test_drift_detect.py` / `test_config_diff.py` 覆蓋（🛡️），#7-8 已有 `test_validate_all.py` 覆蓋（🛡️），#9 已有 `test_bump_docs.py` 覆蓋（🛡️），#10-11 已有 `test_check_bilingual_content.py` 覆蓋（🛡️）。本節全部已有測試防守。

### 關聯分析演算法測試

1. 🛡️ **時間相關測試需 freeze 或相對值**：`_time_overlap()` 內部用 `datetime.now()` 處理 "still firing" 告警。測試中 `end==start` 不等於 "零長度" 而是 "still firing"，需理解業務語義再寫斷言 `[已自動化於 test: test_alert_correlate]`
2. 🛡️ **4 因子關聯分數好測試**：每個因子獨立 0-1 且權重固定，可分別測試 identical、diff namespace、diff everything 三種極端情況快速驗證正確性 `[已自動化於 test: test_alert_correlate]`
3. 🛡️ **根因推斷用 severity rank + earliest 雙排序**：比單一排序穩定且可預測，測試只需驗證返回的 alertname 和 tenant `[已自動化於 test: test_alert_correlate]`

### 漂移偵測測試模式

4. 🛡️ **tmp_path fixture + write_text 是最佳 config-dir mock**：不需要真實 YAML 結構，只需要可 hash 的內容。SHA-256 確定性保證測試穩定 `[已自動化於 test: test_drift_detect]`
5. 🛡️ **pairwise 組合數 = n*(n-1)/2**：三目錄產生 3 個 report，四目錄產生 6 個——測試時注意斷言 report 數量而非內容 `[已自動化於 test: test_drift_detect]`
6. 🛡️ **expected vs unexpected 用 prefix tuple**：`EXPECTED_PREFIXES = ("_cluster_", "_local_")` 可自定義，測試時用自定義 prefix 驗證分類邏輯 `[已自動化於 test: test_drift_detect]`

### 覆蓋率提升技巧

7. 🛡️ **main() 的 sys.exit() 要 catch**：validate_all.py main() 走 `sys.exit(0/1/2)`，pytest 需要 `pytest.raises(SystemExit)` 包裹 `[已自動化於 test: test_validate_all]`。⚠️ **不是只有結尾會 exit**：`--only`/`--skip` 的未知檢查名與互吃的旗標組合走 `EXIT_CALLER_ERROR`（2）**在 `os.chdir` 之前**就早退；`--ci` 則**不再**在執行迴圈中間 `sys.exit(1)`——它 `break` 後走同一條收尾路徑（摘要／`--json`／`--fix`／`--profile`／`--notify`／`--diff-report` 照跑）再以 1 結束（[#1695](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1695) 家族二）（[#1620](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1620)）⇒ 測早退路徑的斷言不能假設工具已經切到 repo root，也不能只覆蓋 0/1
8. 🛡️ **mock _run_one 跳過子進程**：validate_all 內部用 subprocess 跑其他 Python 腳本，mock `_run_one` 回傳 `(name, "pass", 0.1, "ok", "output")` tuple 即可覆蓋 main() 邏輯 `[已自動化於 test: test_validate_all]`。⚠️ `--json` 下 stdout 必須**整段** `json.loads` 得過，尾段旗標（`--fix`／`--diff-report`／`--verbose`／`--profile`／`--notify`）的文字在 stderr（[#1772](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1772)）⇒ 斷言要同時讀 `capsys.readouterr().out` 與 `.err`，「搬到 stderr」與「被吞掉」要分開驗
9. 🛡️ **_init_changelog_entry 需 monkeypatch REPO_ROOT**：bump_docs 的 CHANGELOG 操作依賴 REPO_ROOT，tmp_path mock 後可安全測試插入邏輯 `[已自動化於 test: test_bump_docs]`

### DX lint 測試模式

10. 🛡️ **CJK ratio 測試用純中文/純英文/混合三極端**：count_cjk_ratio("你好世界")=1.0, ("Hello")=0.0, 混合在 0-1 之間，避免浮點精確比較用 range 斷言 `[已自動化於 test: test_check_bilingual_content]`
11. 🛡️ **monkeypatch 雙 global**：check_bilingual_content 同時用 DOCS_DIR 和 PROJECT_ROOT，兩者都需要 monkeypatch 到 tmp_path 才能隔離真實文件系統 `[已自動化於 test: test_check_bilingual_content]`

---

## v2.1.0 Lessons Learned — Ops 工具 / DX 增強（2026-03-15）

> **自動化覆蓋摘要：** 本節 8 條中，#1 的 main() 覆蓋模式已在多個 test 檔案實踐（🛡️），#3 Help text 同步已有 `check_cli_coverage.py` hook 防守（🛡️），#5 反向驗證模式已有 `check_cli_coverage.py` 實作（🛡️）。其餘為測試技巧知識。

### Ops 工具測試模式

1. 🛡️ **main() 覆蓋是低垂果實**：大多數 ops 工具的 `main()` CLI entry point 佔 30-40% 程式碼但常被忽略。使用 `monkeypatch.setattr(sys, "argv", [...])` + mock 外部依賴即可快速提升覆蓋率（batch_diagnose 71%→99%，blind_spot 74%→99%） `[已自動化於 test: test_batch_diagnose, test_blind_spot_discovery 等]`
2. **mock 外部 API 的安全模式**：`query_prometheus_targets()` 等函式用 `@patch("module.http_get_json")` 而非 `@patch("urllib.request.urlopen")`，mock 粒度在自己的 wrapper 層
3. 🛡️ **Help text 與 COMMAND_MAP 不同步是常見漏洞**：`validate-config` 在 COMMAND_MAP 中但 help text 沒列。`check_cli_coverage.py` lint 工具可捕獲此類不同步 `[已自動化於 hook: cli-coverage-check]`
4. **Triple-quoted string parsing**：解析 Python help text 時，用 `re.findall(r'"""(.*?)"""', content, re.DOTALL)` 限制在三引號字串內，避免匹配到 Python 程式碼中的變數名

### Lint 工具模式

> 🗄️ #5-6 已歸檔至 [archive/lessons-learned.md](archive/lessons-learned.md)（反向驗證已固化為 `cli-coverage-check` hook）

### DX 增強模式

> 🗄️ #7-8 已歸檔至 [archive/lessons-learned.md](archive/lessons-learned.md)（純功能記錄，不是陷阱）

## Playwright E2E 測試（Portal Smoke Tests）

### 架構概覽

下列 spec 覆蓋 Portal 首頁、Tenant Manager、Group Management、Auth Flow、Batch Operations。全部使用 Chromium，由 `tests/e2e/playwright.config.ts` 統一配置。

| 檔案 | 涵蓋範圍 |
|------|---------|
| `portal-home.spec.ts` | 首頁載入、工具卡片渲染、Phase 標題、語言切換、RWD |
| `tenant-manager.spec.ts` | 載入、名稱過濾、metadata 過濾、計數、狀態持久、降級 |
| `group-management.spec.ts` | 導覽、建立群組、API 隔離、sidebar、成員管理 |
| `auth-flow.spec.ts` | Dev 模式、OAuth2 redirect、/api/v1/me mock、401 處理、session 過期 |
| `batch-operations.spec.ts` | 群組選取、批次選單、silent mode、確認對話框、API payload |

### 出貨 CSP 下執行（#4961）

每支 spec 的 `test` 都來自 `tests/e2e/fixtures/portal-test.ts`：頁面套上 `components/da-portal/security-headers.conf`（image 的 `nginx.conf` 以 `include` 載入）出貨的 CSP，有任何違規，該測試就失敗。開發用的 server（`serve_threaded.py`、mkdocs）不送這個標頭，所以這是唯一在瀏覽器裡套用它的地方。兩道守衛分工：`reporters/csp-guard.ts` 看執行結果，有測試通過、卻不是用這個 fixture 的 `test` 宣告的，整輪失敗（直接 import、`require`、經 helper 轉手都算）；它不檢查 import 寫法。spec 直接 import `@playwright/test`（包括只拿 `expect` 或 `Page` 這類型別）由 ESLint 的 `no-restricted-imports` 擋。偵測器本身由 `csp-guard-self-test.spec.ts` 故意製造違規來驗證。契約見 [`tests/e2e/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/e2e/README.md) 的 fixture 表。

### 本地執行

```bash
# 一鍵執行（自動啟動 HTTP server + 跑測試）
make test-e2e

# 手動執行（debug 用）
cd tests/e2e
npm install --include=dev          # 首次安裝
npx playwright install chromium    # 首次安裝瀏覽器
npx playwright test                # 跑全部
npx playwright test --headed       # 有頭模式觀察
npx playwright test --ui           # Playwright UI 互動模式
```

**前置條件：** Node.js ≥ 20（`npx playwright install chromium` 需要網路）。Windows 環境下 `npm install` 務必加 `--include=dev`（npm 11 預設 `omit=dev` 會跳過 devDependencies）。

### 關鍵陷阱與已知解法

#### 1. Server Root 必須是 `docs/`，不是 `docs/interactive/`

Portal 首頁 `index.html` 透過相對路徑 `fetch('../assets/tool-registry.yaml')` 載入工具資料。若 HTTP server root 設為 `docs/interactive/`，`../assets/` 會超出 server root 導致 404。

```
✅ python -m http.server 8080 --directory docs     → ../assets/ → docs/assets/
❌ python -m http.server 8080 --directory docs/interactive → ../assets/ → 404
```

因此 `baseURL` 設為 `http://localhost:8080/interactive/`，讓 server root 留在 `docs/`。

#### 2. `page.goto('/')` vs `page.goto('./')`

Playwright 的 `page.goto('/')` 將 `/` 視為**絕對路徑**，解析為 `http://localhost:8080/`（忽略 baseURL 的 `/interactive/` path）。改用 `page.goto('./')` 是正確做法——相對路徑會正確解析 baseURL：

```
baseURL = http://localhost:8080/interactive/
page.goto('/')   → http://localhost:8080/           ← 錯：看到 "Directory listing for /"
page.goto('./')  → http://localhost:8080/interactive/ ← 對：載入 Portal
```

**所有 spec 檔案統一用 `page.goto('./')`，禁止 `page.goto('/')`。**

#### 3. Windows npm 11 的 `omit=dev` 行為

npm 11 預設 `npm config get omit` 回傳 `dev`，導致 `npm install` 跳過 devDependencies（`@playwright/test` 就在 devDependencies）。解法：

```bash
npm install --include=dev
```

#### 4. 動態卡片 selector

Portal 工具卡片是從 `tool-registry.yaml` 動態產生的 `.cards a.card`，Hub 頁面裡沒有靜態卡片；registry 讀不到時卡片區只有錯誤訊息。

#### 5. CI vs Local 差異

| 項目 | CI (GitHub Actions) | Local |
|------|-------------------|-------|
| Server | `npm run serve:portal` 背景啟動 | `playwright.config.ts` 的 `webServer` 自動管理 |
| Browser | `npx playwright install chromium` 每次安裝 | 本地快取，首次安裝即可 |
| Workers | 1（避免 race） | 自動（CPU 核心數） |
| Retries | 1 | 0 |
| `BASE_URL` | env 注入 | 讀 config 預設值 |

### 測試設計原則

所有 spec 採 **defensive assertion** 風格：先檢查 UI 元素是否存在（`count() > 0`），才進行互動。這是因為 Portal 依賴 Mock API 注入資料，非 mock 路徑下只驗「不爆炸」而非「資料正確」。

### v2.7.0 Lesson Learned：Locator Calibration + `test.fixme()` 治理（2026-04-17）

> **觸發**：Phase .a0（Design Token 遷移）新增 3 個 Tier 1 spec 骨架（`config-lint.spec.ts`、`cost-estimator.spec.ts`、`playground.spec.ts`），加上原有 `wizard.spec.ts` 共 8 檔共 32 個 `test.fixme()`。寫骨架時 locator 沒在真實瀏覽器校準過，直接 landing 成 "TODO in real browser"。Phase .e review 發現這是個體系問題：**骨架 ≠ 可跑**。

#### 1. Locator calibration 必須在 headed 模式完成，才能寫進 spec

`page.locator('.preview-header h2')` 這種 selector 看起來合理，但實際上 wizard.jsx 的 heading 可能是 `<h3>`、可能在 `.preview-content` 裡、可能被 shadow DOM 包住。Cowork session 的 headless smoke 只能驗「元素存在某處」，不能驗「這個 selector 唯一指向預期元素」。**規則**：Tier 1 spec 的每個 assertion 必須在 `npx playwright test --ui` 裡點過一次 locator panel 確認「1 match」才能脫 `test.fixme()`。

#### 2. `test.fixme()` 是債務標記，不是「先通過 CI」的工具

✅ **Codified（#1449）**：判定點在 runner，不在 lint。

- **reporter 怎麼判**：`tests/e2e/reporters/parked-tests.ts` 讀實際跑出的結果。結果是 skipped、或預期狀態不是 passed 的測試，必須帶 `issue` annotation，而且值要是 `#<數字>`，否則整次執行判為失敗。
- **停車的寫法**：`test.fixme('title', { annotation: { type: 'issue', description: '#<n>' } }, fn)`。annotation 本身就是登記，不另外手寫表格（見 [`frontend-quality-backlog.md`](frontend-quality-backlog.md)）。
- **為什麼不在 lint 判**：lint 只看得到寫法，而停車有列舉不完的寫法。#1449 實測，下面幾種都能通過任何 ESLint 設定：別名 `const t = test`、`test['sk'+'ip']()`、`testInfo.skip()`、`test.fail`、`test.extend()` 產生的物件。結果是債務被逼進 lint 看不到的地方：`visual.spec.ts` 曾用整段 block comment 停了 5 支 spec，#1449 改成帶 issue 的 fixme，#3642 補上 baseline 後已全數啟用。
- **lint 的角色**：`tests/e2e/eslint.config.mjs` 只剩 commit 時的快速回饋，設定為 `{ allowConditional: false, disallowFixme: false }`：任何形式的 `.skip()` 都報錯，`test.fixme` 放行。
  - ⛔ `allowConditional` 必須維持 false。翻成 true 後，只要符合以下任一條件就豁免：呼叫帶參數、位於 `if` 裡、位於 `switch case` 裡（plugin 2.10.2）。這樣一來 `test.skip(true, 'debt')`、`test.skip('reason')` 都會過。
  - 環境差異走 `--grep` tag 或 playwright.config.ts 的 project，這兩種 suite 本來就在用。
- **reporter 清單只寫在一處**：`playwright.config.ts` 是唯一列 reporter 的地方。命令列的 `--reporter` 會整份取代清單、把這道檢查拿掉，所以 CI 不帶這個參數，由 `tests/lint/test_e2e_spec_lint.py` 釘住。
- **看不到的**：沒有被收進或沒有被執行的測試，包括被 `--grep`／`--grep-invert`、`testIgnore`（config 或 project 層）、`--shard`、`--last-failed`、`--only-changed` 排除的，以及直接刪掉的。也不檢查 issue 是否存在、是否還 open。
- **只算最後一次結果**：retry 之後通過的測試不算停車。因為 hook 失敗而被連帶跳過的測試沒有 skip/fixme 標記，也不算。issue 必須寫在宣告裡；執行時才 push 的 annotation 不算，因為 `--list` 看不到它。
- **執行點**：本機每次 `playwright test`，以及 CI 的 `Smoke Tests (Chromium)`。它是 main 的 required check，由 `ci.yml` 的 `smoke-tests-run` job 自己回報（#4224），紅了會擋 merge（[#1428](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1428)）。

**仍是人類判斷的**：issue 有沒有在推進。reporter 只檢查有沒有掛 issue，不檢查那張票是否還 open。

#### 3. Locator 穩定性優先順序（遷移 Token 後仍適用）

Token 遷移改 CSS 屬性不改 HTML 結構，但部分 class 名會變（`.btn-primary` → 用 token 的 `.btn` + `data-variant="primary"`）。**選 locator 的順序**：

1. `page.getByRole('button', { name: 'Submit' })` — 語義化、最穩定
2. `page.getByTestId('wizard-next-btn')` — 顯式 `data-testid`，跟 Token 無關
3. `page.getByText('Generate YAML')` — 文案改動頻率低於 CSS class
4. `page.locator('[data-variant="primary"]')` — Token-native 屬性
5. `page.locator('.btn-primary')` — ⛔ 避免：Token 遷移時會壞

Phase .a0 已將主要互動工具加 `data-testid`（wizard、playground、config-lint 的 next/preview/generate 按鈕）。Tier 2/3 工具 calibrate 時若缺 testid，補上是先決步驟。

#### 4. Cowork 側能做什麼、不能做什麼

| 操作 | Cowork (headless/sandbox) | Dev Container (headed, 真實瀏覽器) |
|------|---------------------------|--------------------------------|
| 寫 spec 骨架（import / test.describe 結構） | ✅ | ✅ |
| 看 `tool-registry.yaml` 推論 selector 候選 | ✅ | ✅ |
| 驗 selector 在 DOM 實際匹配幾個元素 | ⛔ 無 headed 瀏覽器 | ✅ `--ui` 模式 |
| `test.fixme` → 真測試 | ⛔ 只能標記 | ✅ |
| 跑 full e2e suite | 部分（chromium headless） | ✅（headed + slow-mo 可見） |

**結論**：Cowork session 適合「長待辦、寫骨架、標 fixme」；**真正的 locator calibration 必須排 Dev Container session**，且該 session 的 spec/wizard/playground 不排其他工作（calibration 需要持續看 UI panel，不能邊改邊 commit）。

#### 5. `test.fixme()` 清倉 checklist

排程 calibration sprint 時，按下列順序執行單一 spec：

1. `cd tests/e2e && npx playwright test wizard.spec.ts --ui`
2. 逐條 unlock → 改成真的 `test(...)`，並拿掉它的 `issue` annotation。還不想現在修，就保留宣告式的 `test.fixme`，連同它指向的 issue（#1449）
3. Locator panel 驗「exactly 1 match」；不是 1 時先補 `data-testid`（jsx 側）再回 spec
4. `npx playwright test wizard.spec.ts` headless 跑過 → 再 `--count=3` 驗穩定性
5. 解鎖完成的測試不再有 fixme 和 issue annotation，`--list` 自然不會再列出它。全部解鎖後，關閉它們指向的 issue
6. PR 標題：`test(e2e): calibrate <spec> (remove N fixme)`，body 附 `--count=3` 輸出

## v2.8.0 Lessons Learned（2026-04-23, Phase .a）

> **觸發**：PR #49 / PR #50 / PR #51（Phase .a 軌道一 bundle 鏈）各自踩到一類容易重複的 agent pattern error。都是「工具輸出看似完成、但實際隱藏另一個失敗模式」的形狀；本節 codify 三條鐵律避免下次 session 再踩。

### 1. Subprocess-based CLI test **不計 coverage**（PR #49 S#19）

**觸發**：PR #49 新增 `scripts/tools/dx/bump_playbook_versions.py` + `scripts/tools/lint/check_path_metadata_consistency.py`，CLI-level 測試走 `subprocess.run([sys.executable, str(script), ...])` end-to-end，總計 **35 tests**（bump_playbook 19 + check_path_metadata 16）全過。CI 卻 `Python Tests (3.13)` 失敗：coverage 74.94% < 75% fail_under，兩檔 53% / 64%，`main()` 整段 uncovered。

**根因**：`coverage.py` 的 trace hook 不跨 process inherit。subprocess 啟新 interpreter，走的是自己的 `sys.settrace`，不會把結果回報給父行程的 coverage collector。看起來在跑 `main()`，coverage 只見 import-time 程式碼。

**正解**：
1. **新工具的 CLI surface test 一律 in-process** — `monkeypatch.setattr(module, 'sys', ...)` 設 `sys.argv`，`monkeypatch.chdir(repo_root)`，直接呼 `module.main()`，`capsys` 吃 stdout/stderr，catch `SystemExit`（argparse exit path）。
2. **End-to-end subprocess test 可以保留但不作 coverage 主力** — 只跑 1-2 個「確實從 shell 呼得到」的 smoke。
3. **若必須 subprocess 驗 PATH / env 行為**：配 `COVERAGE_PROCESS_START` env var + `sitecustomize.py` 掛 sub-process coverage；本 repo 目前沒此需求。

**Range 指標**：PR #49 改法後兩檔 coverage 59.2% → 98.2%（`bump_playbook_versions` 100% / `check_path_metadata` 96.7%）。詳見 `v2.8.0-planning-archive.md §S#19`。

### 2. 本地工具輸出**被截斷 / 被 encoding 吃掉**後必須二次驗證（PR #49 anchor drift + PR #50 journey `—`）

**觸發**：
- **PR #49**：A-11 寫 `#已知陷阱` anchor 指 windows-mcp-playbook，實際章節名 `#已知陷阱速查`。裸跑 `python3 scripts/tools/lint/check_doc_links.py --ci` 的 exit code **同時被兩個來源污染**：(a) broken anchor（真 fail）、(b) 工具本身 final `✓ All links ...` print 在 cp950 console 觸發 `UnicodeEncodeError`（即使無 broken anchor 也會 exit 1）。fix 完 anchor 後仍 exit 1，差點下錯結論「工具壞了」；走 `pre-commit run doc-links-check`（config 自帶 `-X utf8`）才分清兩個來源。
- **PR #50**：design-system-guide §3.4 journey 表 `dark mode` 欄我填 `—`，實際 canonical 有值（`#fcd34d` / `#c4b5fd`）。`grep "journey-" | head -10` 截斷了 dark-mode rows，我憑記憶 filed 成「無值」。

**共同根因**：本地工具輸出被**截 / 爆 encoding / 分頁**後沒補驗一次就下結論。

**正解**：
1. **任何 Python lint / generator 輸出**一律 `PYTHONIOENCODING=utf-8 python3 -X utf8 <script>` 確保 stdout/stderr 走 UTF-8；或走 `pre-commit run <hook>`（hook 在 `.pre-commit-config.yaml` 已統一帶 `-X utf8`）。
2. **看到 `head -N` / `--head N` / `head_limit`**：每次截斷後必須補一次精確 grep 或 `| head -50` 確認底部內容。寧可輸出多一點也不要靠記憶。
3. **凡是 exit code 與 stdout 不一致**（e.g. exit 1 但 stdout 印 "0 errors"），第一反應是**工具本身 encoding/console bug**，不要下結論 "工具壞了"；改走 hook 或 UTF-8 env 再跑一次。

### 3. `--no-verify` 使用規範 — 只跳 FUSE 已知卡死，不跳 commit-msg（PR #50 自己踩到）

**觸發**：PR #50 commit 用 `git commit --no-verify` 繞 FUSE Trap #57 `head-blob-hygiene` 17+ 分鐘 0 output。`--no-verify` 同時 bypass `commit-msg` hook（PR #44 C2 裝的 commitlint 本地 validator），commit header 寫了 104 chars，CI 才擋下，需 force-push-with-lease 修。

**正解**：
1. **首選**：`SKIP=<hook-name> git commit ...` 精準跳。例：`SKIP=head-blob-hygiene git commit -F msg.txt`
2. **次選**：`pre-commit run --hook-stage manual` 事前跑所有 manual hooks 手動驗證，再 `SKIP=...` 跳該單一 hook
3. **鐵則 — 禁用 `git commit --no-verify`**，除非能明確寫出「這次真的同時要跳過哪幾個 hook」。本 repo 目前唯一合法場景是 **FUSE Trap #57**（head-blob-hygiene 卡死），請改用 `SKIP=head-blob-hygiene`
4. commit message 必須記錄：(a) 哪個 hook 被跳過、(b) 原因（引 Trap #N）、(c) 手動補跑了哪些 hook 確認通過
5. **長期 enforcement** 追蹤於 [Issue #53](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/53)（narrow `--no-verify` bypass）

> **Extension（PR #51 self-review 新發現，PR #55 enforcement 落地）**：本地 `commit-msg` hook（PR #44 C2 安裝的 `scripts/hooks/commit-msg` → `pr_preflight.py --check-commit-msg`）v2.8.0 Issue #53 前**只驗 header**（type / scope / header length），**不驗 body / footer**。CI commitlint 多驗 `footer-max-line-length ≤ 100`、`footer-leading-blank` 等 body 規則；long pytest path / long file list 塞在 commit message 末段會被 commitlint 當 footer → 觸發 `footer-max-line-length`。PR #51 self-review commit 踩到：local 過、CI 擋、force-push-with-lease 修。
>
> **PR #55 Issue #53 enforcement 落地**：
>
> 1. `pr_preflight.py --check-commit-msg` 擴 `validate_commit_msg_body()`：每個 post-header 非註解行 > 100 chars → ERROR；缺 blank-line-after-header → WARN。保守策略 — 比 CI 還嚴（CI body-max-line-length 放寬到 200），但可靠防 PR #51 類 class of error。`test_preflight_msg_validator.py` 從 20 → 29 tests
> 2. `make commit-bypass-hh ARGS="-F _msg.txt" [EXTRA_SKIP=hook1,hook2]`：codified narrow bypass — `SKIP=head-blob-hygiene git commit <ARGS>`，commit-msg hook 仍跑，防 `--no-verify` 的 all-or-nothing 災
>
> **規則更新**：從本 PR 起，FUSE Trap #57 繞道改為 `make commit-bypass-hh`；`git commit --no-verify` 只在 commit-bypass-hh 本身失效（如 commit-msg 自己 bug）時才用，且 commit message 需寫明 bypass 原因

### 4. Subprocess hang 要設 SLA — 沒進度的等待是浪費（PR #164 / S#74）

**觸發**：PR #164 commit 時 `pre-commit` hook `head-blob-hygiene` 卡 14+ 分鐘 0 output。Trap #57 過去的記錄都是 FUSE 側 stale temp，但這次跑在 NTFS Cowork VM（無 FUSE），不對應任何已知 mitigation 路徑。Monitor 持續輪詢 → 持續沒事件 → 很容易停在「再等一下，可能快好了」的狀態。**關鍵介入**：user 一句「你的觀察應該要有合理期限，如果太久都沒跑過要審視合理性」逼出 escalation，bisect 30 分鐘內找到 Popen pipe deadlock，PR #164 順手把 fix 包進去 ship。

**根因**：agent 在「等待」mode 下傾向繼續等而不是切換成 investigate。本身沒有「這個操作的合理 SLA 是多少」的 prior，超出後又沒有 escalation policy。

**正解**：
1. **任何 subprocess / hook 在等待時都要有 SLA prior**：pre-commit hook 通常秒級，整個流程 < 1 min；CI step < 10 min；`make` target 視內容，不過 ad-hoc 字串建議 `< 5 min`。沒有 prior 時，第一次跑就記下實際時間做為下次 baseline。
2. **超出 SLA 即 escalate to investigation**，三步固定：
   (a) `ps -ef | grep <suspect>` 看哪個子程序還活著
   (b) 把卡住的程序 isolate 出來單獨重現（例：把 hook 的 entry script 直接跑），確認是 deterministic hang 還是 transient 慢
   (c) 該程序內部 instrument（加 `print(..., flush=True)`、用 `--verbose`、或讀 source 找 deadlock 模式）
3. **拒絕「再等一下」誘惑** — wait loop 內 elapsed > SLA 時就要切到 (2)；繼續等只是把時間白燒進 prompt cache。
4. **`Monitor` / `run_in_background` 工具預設要設 timeout**，不要用 default 5min 不思考；有 prior 就設 prior，沒 prior 就想 1 分鐘有沒有理由要這麼久。

**衍生規則 — verify-reference applies to hook scripts too**：S#73（`dev-rules.md` self-review check #6，原住在已刪除的 `vibe-dev-rules` skill）原本只要求 verify 自己寫的 code 引用的 API；S#74 extension：**讀別人寫的 hook / lint script 假設「它跑得通」前，最好先讀關鍵 path（subprocess Popen / pipe handling / file I/O）跟自己 verify 一遍**。本次 Popen 死鎖是 PR #164 之前就在的 latent bug，但所有 session 都假設「pre-commit hook = 跑得通」沒檢查；這個 prior 是錯的，要 calibrate 下來。

### 5. Self-review pass 2 (user-prompted) 抓 pass 1 沒抓到的真 bug（PR #166 amend / S#77）

**觸發**：PR #166 (`check_subprocess_timeout.py`) 第一次 push 後做了 5+1 self-review checks 全過，認為 ready。User 問「再多一些 self-review，doc 也都多想 code-driven 化的機會」→ 我做 second-pass deeper review，**抓到 3 個 real bug + 1 個 robustness crash** 是 pass 1 沒抓到的：

1. **`timeout=None`/`timeout=0` slipping past structural check** — `_has_timeout_kwarg` 只看 `timeout=` 是否出現，沒看 value。`subprocess.run(['ls'], timeout=None)` 直接 pass 但 functionally 等於沒 timeout。改 `_has_meaningful_timeout` value-aware（reject `None` + numeric zero，accept positive number / variable / expression）；
2. **`_iter_python_files` / `_resolve_scan_paths` / `main()` 沒直接 tests** — 只透過 parametrized helpers 間接 cover；補了 11 個直接測試；
3. **`BlobViolation.render()` crash on absolute paths outside `PROJECT_ROOT`** — `path.relative_to(PROJECT_ROOT)` 對 `tmp_path` 抛 `ValueError`。新加的 `TestMain` fixtures 用 `tmp_path` 立刻撞到，加 try/except fallback；
4. **Docstring 「218 instances」是 raw grep count 不是 real audit** — 改正為 93 + AST-filter delta 註解。

**根因**：pass 1 是 implementation-detached fresh-eye review 但仍偏 skim-validate structure，沒 stress-test 假設。User-prompted pass 2 強迫我問「if X regresses, would my test catch?」，這個自驗會 expose pass 1 的 blind spot。

**正解**：
1. **Pre-merge ship 前最後一輪 deep self-review 應該變 default discipline**，不是 user 推回才做。
2. **Self-review must include "if production regresses, would this test catch it?" 自驗**。
3. **內部 helper functions 必須有直接 tests**，不能只靠整合測試 cover；若你寫了 if-branch 但沒 test 走過，那 branch 是隱形 dead code。
4. **Docstring numbers / counts 在 PR 修 bug 過程中會 drift** — self-review 必檢核「這個數字還對嗎」。

**對比 timing 經濟學**：S#67 (PR #150) 做 post-merge archaeology 後修 fix 要開新 PR + 多 1 round CI；S#68/S#70/S#71 做 pre-merge self-review 同 PR 內 amend，cost ≈ 0；S#74/S#77 做 user-prompted pre-merge pass 2，比 S#67 早一步抓到否則會 customer-facing 的 bug。**Pass 2 應該在 every PR 的 default loop**。

### 6. Intentional-break dogfood：empirically verify regression test catches the regression（PR #166 / S#77）

**觸發**：PR #166 寫 `_batch_cat_blobs` 的 deadlock regression test (`test_large_batch_does_not_deadlock`)。Self-review pass 2 user 提：「你有 empirically dogfood 過這個 regression test 嗎？」**沒**。我憑邏輯推論測試會抓到，但沒實際做 intentional-break loop verify。

**做 intentional-break dogfood**：
1. Backup current fix — `cp scripts/tools/lint/check_head_blob_hygiene.py /tmp/_chbh_postfix.py`
2. **Revert `_batch_cat_blobs` 回 broken pattern**（write-then-read-loop, no thread）
3. Run regression tests
4. **觀察結果並校正 test design**：headline test 用 300×1KB total 不會在 Windows runner 觸發 deadlock（pipe buffer 吸收）；`test_huge_batch` 用 1000×2KB = 2MB 可靠 deadlock。**path count 比 total bytes 更關鍵**（每個 header readline 是 deadlock surface）→ 把 headline test 參數從 300×1KB 改 1000×2KB，docstring 加 empirical threshold table
5. Re-run — `test_large_batch_does_not_deadlock` 在 120s pytest-timeout 失敗 → **regression caught fast-fail** ✓
6. Restore fix → `cp /tmp/_chbh_postfix.py scripts/tools/lint/check_head_blob_hygiene.py`
7. Re-run all tests → 17/17 pass in 4.63s ✓

**關鍵發現**：原 headline test 是 article-of-faith — 沒做 intentional break 不會發現它**根本 catch 不到 regression**。**這個 dogfood loop 不是 nice-to-have，是 regression test 設計的必要 acceptance**。

**正解**：
1. **任何 regression test 都必須做一次 intentional-break dogfood**：revert fix → run test → confirm fail → restore → re-run pass。
2. **Pytest-timeout markers** 是 defense-in-depth — 即使 inner timeout failsafe 失效，pytest-level timeout fires 在合理 budget；不要靠 inner timeout 唯一守關。
3. **Empirical threshold table in docstring** 比抽象描述「regression-prone scenario」更有教育價值 — 下個讀的人知道為什麼選這個 size。
4. **CI variance 要進 budget**：local 5s，CI 30-60s，pytest-timeout 120s — 三層分開設。

**衍生 regression 偵測 ladder**：
- Layer 1 — **`@pytest.mark.timeout(N)` pytest-level fast-fail**（regression hangs 不是無限等到 CI workflow timeout）
- Layer 2 — **soft `assert elapsed < X.0` budget**（catches 慢 regression 不是 hang regression）
- Layer 3 — **inner `communicate(timeout=60)` in production code**（actual fix；regression 真的把它移走，layer 1+2 還守得住）

三層任一被 reverted，剩兩層仍能 detect。

### 7. Dev Container mount scope（Trap #62 連帶工作流）

Dev Container bind-mount 的是主 worktree 根目錄（`C:\Users\vencs\vibe-k8s-lab\`）。**被綁在主 worktree 的是 wrapper 的 `-w`，不是 mount 本身** — `dx-run.sh` / `make dc-go-test` 恆定作用於 `/workspaces/vibe-k8s-lab`，所以在 claude worktree 編輯後直接跑它們會測到主 worktree 的舊碼（假綠）。詳 `windows-mcp-playbook.md` Trap #62。

⭐ 但 `.claude/worktrees/**` **就在 mount 根目錄底下**，容器看得到、也讀得到你剛寫的內容（實測：host 寫檔 → 容器 `cat` 立即取得同一內容）。所以 **Go test 有一條更短的路**：直接把 worktree 子路徑餵給 `docker exec -w`，不必 cp 來 cp 去。

```bash
docker exec -w /workspaces/vibe-k8s-lab/.claude/worktrees/<name>/components/threshold-exporter/app \
  vibe-dev-container go test ./... -count=1
```

⛔ **但 git-dependent 的測試不能用這條路 — 會拿到「確定性假紅」。** worktree 的 `.git` 是**檔案**不是目錄，內容是一行 **Windows 絕對路徑**：

```
gitdir: C:/Users/vencs/vibe-k8s-lab/.git/worktrees/<name>
```

Linux 容器裡的 git 認不得 `C:` 開頭，會當成**相對路徑**接在 cwd 後面：

```
fatal: not a git repository: /workspaces/vibe-k8s-lab/.claude/worktrees/<name>/C:/Users/vencs/.../worktrees/<name>
```

實例（2026-08-01，PR #1306 撞到）：`tenant-api` 的 `TestDiffTenant_RawYAML`。`gitops.Writer.Diff`（當時的寫法；今日對應 `Writer.DiffTexts`）用 `git diff --no-index` 產 unified diff，且**刻意丟棄 error**（`out, _ := cmd.Output()`，因為 `--no-index` 有差異時本來就 exit 1）。在 worktree 內 git 直接 exit 128、輸出為空 → `Diff` 回空字串 → `HasDiff=false` → 測試紅。主 worktree 同一支測試 rc=1、正常綠。

**判別法（別靠猜，兩步就能定案）**：

1. 在**主 worktree** 跑同一支測試 — 綠代表不是程式碼問題
2. 在 claude worktree 內把你的改動**還原**再跑一次 — **仍然紅**就是環境性，與你的 diff 無關

第 2 步是關鍵：光靠第 1 步分不出「worktree 環境壞」與「你的改動真的弄壞了」。

**要真的驗這類測試**：在主 worktree 跑（cp 單檔 → `make dc-go-test` → `git checkout -- <path>` revert，claude worktree 保留為 SoT），或直接交給 CI。

**不要**用 `git commit + push + fetch` 同步 — 會污染 commit history。**不要**改 `dx-run.sh` 的 `-w` 參數除非你願意同步調整 container bind-mount。

### 8. Pass 2 wiring-triple — claim vs verify (PR #178 case)

> **觸發**：PR #178 (S#88) 寫 `Self-Review-Pass-2:` trailer 聲稱「Wiring triple synced」但實際上 (a) script docstring 第一行、(b) `tool-map.{md,en.md}` 描述、(c) `validate_all.py` registry 三處全 stale。User 質問「#178 有做 self review 嗎?」抓到。**LL §5 case (i) 連續第 4 PR 重蹈覆轍**（#168 → #171 → #172 → #178）。

**問題**：PR #172 PR template Pass 1 check #4「Wiring triple complete」原是針對 JSX components 設計（front-matter `dependencies` + `import` block + `window.__X` self-register）。**對 Python lint 而言 wiring triple 是另一組 artifact**，但 template 沒寫，agent tick 過不檢查就直接過。

**規範**：當 PR 修改 `scripts/tools/lint/check_*.py` 或 `scripts/tools/dx/*.py` 並改變功能/scope 時，**必須執行下列三步驗證**（不是聲稱，是執行）：

1. **Docstring 第一行**：scope statement 是否反映新功能？例：S#88 加 `.html` scan + `--report-orphans` mode 時，原 docstring「Detect JSX/CSS references...」需改為「Detect JSX/CSS/HTML references... (with --report-orphans discovery mode)」。**Verification**：`head -3 scripts/tools/lint/check_<name>.py` 人眼檢視。
2. **`scripts/tools/validate_all.py` 對應 row**：description string 是否與新 scope 一致？**Verification**：`grep -n "<lint_name>" scripts/tools/validate_all.py` 人眼比對。
3. **Auto-generated tool-map**：跑 `python3 scripts/tools/dx/generate_tool_map.py --check`（預設 `--lang all`，一次驗 zh+en）。**這個 hook 在 commit-time 自動跑**（`tool-map-check`），但只 catch「已改 docstring 但沒 regen」class — **不 catch「該改 docstring 但沒改」class**。後者唯一防線是 step 1 人眼檢查。

**Anti-pattern**：在 commit message 寫「Wiring triple synced ✓」但實際只 grep 不 verify。**正解**：Pass 2 trailer 寫具體 verification command 跑出的結果，而非泛 tick。例：

```
Self-Review-Pass-2: 
- docstring header verified: head -3 .../check_undefined_tokens.py shows "JSX/CSS/HTML"
- validate_all.py registry: grep shows S#88 trajectory tag
- tool-map drift: generate_tool_map.py --check both zh+en clean
```

**Mechanical safety net 缺口（v2.9.0 candidate）**：lint detect "scope changed (functional code added) but docstring header unchanged" — heuristic：staged diff 對 `def` / `class` body 有 `+` lines 但 docstring 第一行 `+` 不存在。Possible follow-up codify。

**Cross-refs**：PR #172 §Pre-merge Self-Review Pass 1 check #4；CHANGELOG `[Unreleased] ### Changed` S#89 entry。

### 9. JSX-loader 命名 export 約束（PR #182 案例；當時的 Babel-standalone 已移除，現況見本節末段）

> **觸發**：S#92 PR #182 第一次 CI E2E run 失敗 — `routing-trace.jsx` 在 `computeTrace` 加了 `export function`（命名 export）。在 jsx-loader 的 Babel-standalone（**script mode**, not module mode）context，Babel 把命名 export 編譯成 `exports.computeTrace = ...`，runtime `ReferenceError: exports is not defined`（`exports` 在 script-mode 不是 global），React tree 不 mount，4 specs 全 fail。

**為何 `jsx-babel-check` 沒擋住**（該 hook 已由 #3669 的 `jsx-syntax-check` 取代，以 build 用的 esbuild 解析）：那個 hook 只 PARSE JSX，`export function` 是合法 AST node。Babel-standalone `runtime` 才會嘗試把它編譯成 `exports.x = ...` 並炸。**CI E2E 是唯一暴露 runtime failure 的關卡**，pre-commit 全綠不代表瀏覽器跑得起來。

**當時的 JSX-loader 約束（legacy Babel-standalone 時代；`transformImports` 已隨 TD-030z 移除，現況見本節末段）**：

只有兩條 module syntax 特別 handled（regex transform）：
- ✅ `import React, { ... } from 'react'` — 改成 `const { ... } = React;`
- ✅ `import { Icon } from 'lucide-react'` — 當時改寫成讀 CDN 載入的全域變數（⛔ 已失效：#4527 起 lucide-react 由 build 從 lockfile 打包，頁面上沒有 `window.lucideReact`，也沒有備援圖示；照常 `import { Icon } from 'lucide-react'` 即可）
- ✅ `export default function Component()` — Babel + jsx-loader handle; component 渲染

其他 module syntax 全 break：
- ❌ `export function helper()` (任何命名 export)
- ❌ `export const x = ...` / `export let` / `export var` / `export class`
- ❌ `import X from 'lodash'` (任何非 react/lucide-react)
- ❌ `import X from './local'` (除非在 front-matter `dependencies:` 列出，走另一條 `loadDependency` 路徑)
- ❌ `require('x')` calls

**當時的規範（現行版見本節末段「現況」）**：
1. ✅ `export default` 才是 component 唯一支援的 export
2. ✅ Helper functions / constants 用 module-scope 即可（component closure 可達）
3. ✅ Cross-tool reuse 透過 front-matter `dependencies:` + `window.__X` self-register pattern（見 `docs/internal/jsx-multi-file-pattern.md` / PR #160 scaffold tool）
4. ❌ 不要寫命名 export
5. ❌ 不要 import 第三方 lib 除了 react / lucide-react

**Mechanical safety net** ✅ S#93 PR：`scripts/tools/lint/check_jsx_loader_compat.py` 偵測 `^export (function|const|let|var|class)`（不含 default）/ `import .* from '<X>'`（X ∉ {react, lucide-react}）/ `require\(`，FATAL on hit；commit-time catch 而非 CI runtime 才暴露。Per-line escape 用 `<!-- jsx-loader-compat: ignore -->`（3-line lookback）。

**現況（TD-030z 之後）**：jsx-loader 已改為只載 esbuild ESM dist bundle，Babel-standalone / `transformImports` / frontmatter dependency-walk 全數移除（legacy 實作見 git history pre-#264）。Runtime 層面 named export 與相對路徑 import 已合法（tabs 即用 `export { X };` + named import）；但 `check_jsx_loader_compat.py` 保留為 commit-time convention gate（#826 起 pre-commit filter 已對齊新路徑），掃 `tools/portal/src/`：宣告式命名 export（`export function/const/let/var/class` 開頭）仍 FATAL、bare specifier import 仍僅允許 `react` / `lucide-react`（兩者都由 build 從 `tools/portal` 的 lockfile 打包；lucide-react 在 #4527 之前是從 CDN 載入的 `window.lucideReact`）、相對路徑 import 放行。Cross-tool reuse 正解已從「front-matter dependencies + window self-register」改為直接 ESM import（#825 將三個 tab 全面改為 ESM import 即此模式）。

**Cross-refs**：PR #182 amend commit `6e16a65`（routing-trace.jsx fix）；`docs/internal/jsx-multi-file-pattern.md`（multi-file 拆分模式；其 dep-chain 敘述為 legacy 時代背景）。

### 10. Playwright API surface ≠ React Testing Library API surface (PR #184 case)

> **觸發**：S#94 PR #184 第一次 CI run 在 Smoke Tests (Chromium) fail，3 個 deep-link 場景以 `TypeError: page.getByDisplayValue is not a function` 攔截。Local `npm run lint`（eslint + typescript-eslint + eslint-plugin-playwright）跑過綠，pre-commit hook 全綠，commit-time 沒擋住；只有 runtime 才暴露。Spec author 直覺從 React Testing Library 借來 `getByDisplayValue` API，誤以為 Playwright 也有同名 method。

**Root cause**：
Playwright 的 `Page` 與 `Locator` 的 `getBy*` 系列 query API **不等同於** React Testing Library 的 `getBy*`。兩個 library 同名前綴但 method 集合不同：

| Method | React Testing Library | Playwright |
|---|---|---|
| `getByRole` | ✅ | ✅ |
| `getByText` | ✅ | ✅ |
| `getByLabel(Text)` | ✅ `getByLabelText` | ✅ `getByLabel` |
| `getByPlaceholder(Text)` | ✅ `getByPlaceholderText` | ✅ `getByPlaceholder` |
| `getByAlt(Text)` | ✅ `getByAltText` | ✅ `getByAltText` |
| `getByTitle` | ✅ | ✅ |
| `getByTestId` | ✅ | ✅ |
| **`getByDisplayValue`** | ✅ | **❌ does NOT exist** |

`getByDisplayValue('foo')` 在 RTL 是「找 `value="foo"` / `defaultValue="foo"` 的 input/textarea/select」。Playwright 沒有同等 API；最接近的等價物是 Locator method `inputValue()`（一次取一個），或自己寫 evaluate 拿 DOM property。

**Why eslint didn't catch it**：
TypeScript 的 strict mode 對 Playwright `Page` 的 overloaded signatures 不會做 exhaustive method-existence 檢查到「method-not-found」這層；compile-time 看到 `page.getByXxx(...)` 就放行。`eslint-plugin-playwright` 的規則集合（`no-skipped-test` / `no-element-handle` / etc.）也不檢驗「呼叫不存在的 method」這條。所以漏網 → CI runtime 撞牆。

**Why CSS attribute selectors are also unreliable**：
看似自然的 fix `page.locator('input[value="x"]')` 對 React 不可靠 — React controlled inputs (`<input value={state}>`) 更新 DOM `.value` **property** 但不一定 reflect 到 `value` **attribute**。CSS attribute selector 只看 attribute，所以可能讀不到最新值。

**Robust pattern (canonical)**：
評估 DOM 拿 property 是 RTL 內部做的事，Playwright 端用 `page.evaluate` 等價：

```ts
async function readAllInputValues(page: Page): Promise<string[]> {
  return page.evaluate(() =>
    Array.from(document.querySelectorAll('input')).map(
      (el) => (el as HTMLInputElement).value
    )
  );
}

const values = await readAllInputValues(page);
expect(values).toContain('expected-value');
```

對單一 input 用 `inputValue()`：
```ts
await expect(page.getByTestId('my-input')).toHaveValue('expected-value');
// or
expect(await page.getByTestId('my-input').inputValue()).toBe('expected');
```

**Allowed patterns**：
1. ✅ `getByRole` / `getByText` / `getByLabel` / `getByPlaceholder` / `getByAltText` / `getByTitle` / `getByTestId` — Playwright supports these
2. ✅ `expect(locator).toHaveValue('x')` — value-based assertion built into matchers
3. ✅ `await locator.inputValue()` for single input read
4. ✅ `page.evaluate(() => ...)` for batch DOM reads (multi-input pages)
5. ❌ `page.getByDisplayValue(...)` — does NOT exist
6. ❌ `page.locator('input[value="x"]')` — unreliable for React controlled inputs

**Mechanical safety net**：✅ **codified** — `scripts/tools/lint/check_playwright_rtl_drift.py` (S#96 PR #186) FATAL pre-commit hook 抓 `getByDisplayValue` / `getByLabelText` / `getByPlaceholderText` 在 `tests/e2e/**/*.spec.ts`（`getByAltText` 不入名單 — Playwright 1.27+ 同名同意義）；3-layer 抑制（per-line ignore / TS comment skip / backtick code-span skip）。Drift 自動攔，新 spec 寫到 RTL API 立即 commit-time fail。

**Cross-refs**：PR #184 first-run CI failure (3 scenarios fail with `TypeError`); fix commit `912cf2b` (`readAllInputValues` helper); `tests/e2e/tenant-manager-deeplink.spec.ts` + `simulate-preview.spec.ts`（canonical evaluate pattern）；Playwright docs `https://playwright.dev/docs/locators`（authoritative API surface）。

### 11. Spec cold-start state must match assertion assumptions (PR #185 case)

> **觸發**：S#95 PR #185 第一次 CI run 在 Smoke Tests fail 3 of 5 scenarios — `simulate-preview-state-ready` / `simulate-preview-state-error` testids never visible because the widget rendered `state-empty` indefinitely。Root cause 不是 spec 寫錯也不是 widget bug per se — 是 **spec assumptions 與 component cold-start state 不對齊**：spec 假設 `auto-simulate on mount` 會自動跑，但 widget cold-start 的 Tenant ID 是 `''`，`canSimulate` 為 false，effect 短路 → state 永遠停在 EMPTY。

**Root cause**：
Component cold-start state 由 `useState` initial values 決定。Spec 寫 `await expect(page.getByTestId('simulate-preview-state-ready')).toBeVisible()` 隱含假設「mount 後 5s 內應該抵達 ready 狀態」。這個假設只有當 cold-start state 提供 enough input to trigger fetch 時才成立。

PR #185 widget 設計：
```js
const [tenantId, setTenantId] = useState(() => getInitialTenantId());
// getInitialTenantId() returned '' if no ?tenant_id= URL param
const canSimulate = tenantId.trim().length > 0 && tenantYaml.trim().length > 0;
// On mount: tenantId = '' (no URL param) -> canSimulate = false
// useEffect early-returns to STATUS.EMPTY -> state-ready never renders
```

Fix 是 widget UX 層：cold-start 預設 `'example-tenant'`（matches sample YAML key），改善「user 一打開就看到工作的 demo」+ spec 假設成立。

**Why local lint did not catch**：

- `npm run lint`（eslint + tsc）只檢 syntax / type — 不知道 component runtime state 與 spec assertion 之間的關係
- `pre-commit run` 不跑 spec — spec 失敗只在 CI 才暴露
- Playwright trace + screenshot 是 post-mortem 工具，不 prevent commit

**Two checklist items for spec authors（read-time discipline）**：

1. **Cold-start visualization** — 寫 spec assertion 前，先回答：「component mount 後**沒有 user input** 的狀態下，這個 testid 會 render 嗎？」如果答案是「需要 user 先 fill / click」，spec 必須 include 那個 user action 才 assert testid visible。**反例**（PR #185）：spec 直接 `expect(state-ready).toBeVisible()` 而沒先 fill input，因為 dev 假設「default sample 會 trigger」。
2. **Default state is a contract** — 如果 component 預設 cold-start state（例 `tenantId: ''`、`labels: {team: ''}`、`alertname: ''`），spec 要嚴格區分：(a) 「we test EMPTY state」用 `state-empty` testid；(b) 「we test READY state」要 fill input 抵達 → 不能省略 fill 步驟。

**Decision tool — quick spec audit**：

對每個 `await expect(...).toBeVisible()` 問三個問題：

- **What state shows this testid?** （EMPTY / LOADING / READY / ERROR / SUCCESS / 其他）
- **What input combination triggers that state?**（無、URL param、user fill、network response、timer 到期）
- **Does this spec scenario establish that input?**（cold-start 滿足 / spec 主動 fill / mock fetch / timer mock）

如果第 3 個問題答 「unclear」 或 「assumes cold-start does」，需要當場 verify。最快方法：在 dev container 跑 `npx playwright test <spec> --headed` 觀察 component mount 後實際狀態，再決定 spec 要不要加 fill 步驟。

**Allowed patterns**：

```ts
// ✅ Cold-start EMPTY state — assert state-empty testid directly
test('shows empty state on mount with no inputs', async ({ page }) => {
  await loadPortalTool(page, 'simulate-preview');
  await expect(page.getByTestId('simulate-preview-state-empty')).toBeVisible();
});

// ✅ READY state — fill required inputs FIRST, then assert
test('renders ready state after user fills inputs', async ({ page }) => {
  await loadPortalTool(page, 'simulate-preview');
  await page.getByTestId('simulate-preview-tenant-id').fill('example');
  await expect(page.getByTestId('simulate-preview-state-ready')).toBeVisible();
});

// ✅ Cold-start auto-fire — only valid IF cold-start state actually triggers fetch
//    (verified by reading useState initial values in component source)
test('auto-fires on mount when cold-start defaults are sufficient', async ({ page }) => {
  // Pin: useState(() => getInitialTenantId()) returns 'example-tenant' default
  // Pin: SAMPLE_TENANT_YAML is non-empty
  // -> canSimulate is true on mount -> effect fires -> state-ready
  await loadPortalTool(page, 'simulate-preview');
  await expect(page.getByTestId('simulate-preview-state-ready')).toBeVisible();
});
```

**Banned pattern**：

```ts
// ❌ Asserts state-ready without fill OR cold-start verification
//    PR #185 first-CI-fail: cold-start was state-empty, spec assumed state-ready
test('renders success state', async ({ page }) => {
  await loadPortalTool(page, 'simulate-preview');
  // <-- missing: either fill inputs OR verify cold-start makes canSimulate=true
  await expect(page.getByTestId('simulate-preview-state-ready')).toBeVisible();
});
```

**Mechanical safety net**：✅ **`toBeVisibleWithDiagnostics` matcher** (S#98 PR #188, `tests/e2e/fixtures/diagnostic-matchers.ts`)。`.toBeVisible()` drop-in replacement：success path 零 overhead；failure path 列出當下所有 visible `data-testid`，自動產生 self-explanatory 錯誤（catches cold-start mismatch / async race / validation reject / stale mock / re-mount 等所有 state-mismatch 失敗模式）。**Zero enumeration** — 不需維護 pattern list，每個 Playwright 版本 + custom helper 都 work。Opt-in via spec top `import './fixtures/diagnostic-matchers'` + `.toBeVisibleWithDiagnostics()` call site。

> 原 S#96 codify 提的 Tier 2 (marker-enforced annotation) / Tier 3 (component×spec AST cross-reachability) 已 **deferred indefinitely**：matcher 已涵蓋實際 bug class，加 annotation 或 AST 分析無 proportional value。Tier 1 v1 (text heuristic enumeration via S#97 PR #187) **closed unmerged** — 為何不該走那條路見 §LL §12 closed-vs-open enumeration discipline。

**Adoption pattern**：

```ts
// At top of spec file using state-* assertions:
import { test, expect } from './fixtures/portal-test';
import './fixtures/diagnostic-matchers';

test('renders ready after fill', async ({ page }) => {
  await loadPortalTool(page, 'simulate-preview');
  await page.getByTestId('input').fill('x');
  // For state-* testids prefer the diagnostic matcher:
  await expect(
    page.getByTestId('simulate-preview-state-ready')
  ).toBeVisibleWithDiagnostics({ timeout: 5000 });
});
```

For non-state assertions (input fields, headings, etc.) the regular `.toBeVisible()` is fine. Don't replace mechanically — the matcher's value is when component state is dynamic.

**Cross-refs**：PR #185 first-CI-fail commit `3beb127`（fix: seed Tenant ID default `'example-tenant'`）；PR #187 closed unmerged (the wrong-shape lint, S#97); S#98 ships the matcher; `tools/portal/src/interactive/tools/simulate-preview.jsx` (4-state machine reference); Component cold-start UX 對照 `alert-builder.jsx` (`groupName: 'my-alerts'` default) + `routing-trace.jsx` (`labels: {team: 'platform', env: 'prod'}` default) — 兩者 cold-start spec 也都不需 fill；§LL §12 below (closed-vs-open enumeration discipline).

### 12. Closed-vs-open enumeration discipline check (S#97 PR #187 self-correction)

> **觸發**：S#97 PR #187 try ship 「Tier 1 mechanical net for §11」用 input-establishment enumeration（12 個 `*.fill / *.click / page.route / ...` patterns）。User 點破：「打地鼠的修法 — 你表列不完每一支 React/Playwright API」。Playwright keeps adding interaction methods (`tap` for mobile, `setChecked`, `dragAndDrop`, future ones), custom helpers wrap them (`loadPortalTool` wraps `page.goto`), and the bug class itself (mental-model mismatch) has failure modes beyond just "missing input" (async race, validation reject, stale mock, ...). PR #187 closed unmerged; S#98 ships the runtime matcher instead.

**Rule of thumb — before writing a lint, ask if the target set is closed**:

- **Closed set** (lint OK)：finite enumeration that doesn't grow. Examples:
  - **RTL `getBy*` family** (`getByDisplayValue` / `getByLabelText` / `getByPlaceholderText` / `getByAltText`) — RTL has these 4 + a few more, stable, no plans to add more in 2026. S#96 PR #186 `check_playwright_rtl_drift.py` lints this set ✓.
  - **Portal bare-import allowlist** (`react`, `lucide-react`, exact two strings) — originally pinned by jsx-loader.html `transformImports` regex（TD-030z 已移除）；現由 `check_jsx_loader_compat.py` 的 allowlist + `tools/portal/build.mjs`（react 與 lucide-react 皆從 lockfile 打包，#4527）pin，growing the set requires editing lint + build. S#93 PR #183 lints this ✓.
  - **Hard-coded reserved patterns** like `_*` config keys, `--no-verify` flag, `subprocess.run(timeout=)` keyword arg — language/library spec-defined, stable.

- **Open set** (lint = whack-a-mole, ❌ wrong shape)：grows over time without your control. Examples:
  - **Playwright interaction methods** — Playwright 1.30+ added `setChecked`, `tap`, etc. Each release possibly more. S#97 PR #187 tried to enumerate this ✗.
  - **State-marker testid suffixes** — `*-state-ready` / `*-loaded` / `*-rendered` / `*-complete` — convention-driven, every component author can invent new names.
  - **CSS-in-JS class names** — generated by build tooling, no fixed list.
  - **Custom helper functions** — `loadPortalTool`, `setupAuthFlow`, etc. — repo-specific, unbounded.

**Decision tree**:

```
Q1: Is the target set defined by a spec / library / hardware constraint
    that you don't control?
  YES → likely CLOSED → lint may be correct
  NO  → continue

Q2: Does growing the set require editing files in your repo?
  YES → CLOSED (you'll see the new entry land and update the lint)
  NO  → OPEN

Q3: Has the set's size changed in the past 12 months?
  NO  → CLOSED-ish (treat as closed; revisit if change observed)
  YES → OPEN
```

**Alternative architectures for open-set bug classes**:

If the bug class lives behind an open-set signal, prefer:

1. **Runtime diagnostic feedback** (S#98 `toBeVisibleWithDiagnostics`) — fail loudly at the failure site with full context dumped; zero enumeration; works for every API the underlying lib will ever ship.
2. **Convention forcing** (Tier 2 from §11 analysis, deferred but valid pattern) — make spec authors write down their mental model in a comment; lint enforces presence not correctness.
3. **Snapshot baselines** (image-diff / inline-snapshot tests) — let the framework record "what's there" and fail when actual diverges; no enumeration.
4. **Read-time review checklist** (this playbook section pattern) — accept that prevention is a human-discipline problem when no closed-set signal exists.

**What NOT to do**:

- ❌ Assume "if I list the most common patterns the rest will be rare" — that's true on day 1 but false at month 6 as new tools land.
- ❌ Ship a lint with `# TODO: extend pattern list as Playwright grows` — that's tech debt with no commitment to clean.
- ❌ Conflate "this lint catches the motivating PR" with "this lint catches the bug class" — PR #187 caught PR #185 because the regex was tuned to it; new instances would have slipped.

**Cross-refs**: S#96 PR #186 (closed-set `check_playwright_rtl_drift.py`, correct shape); S#97 PR #187 (open-set `check_playwright_coldstart_drift.py`, wrong shape, closed unmerged); S#98 PR (this PR, runtime matcher replacing the lint); §LL §11 above (the bug class and mechanical-net analysis).

#### 12a. Same discipline applies to **feature plans**, not just lints (S#99 PR #189 extension)

The closed-vs-open check originally codified for lints generalises to **feature work**. Before building a feature, ask: **does the original plan still describe a customer-valuable shape post-recent-changes?** Same risk class as PR #187 — sunk cost on building "what the plan said" instead of "what's actually useful now."

**Worked example (S#99)**: planning §C-4 (i) "三工具統一 tab 容器" was specified before S#94 deep-link UX landed. After S#94/S#95, separate browser tabs (one per wizard, with `?tenant_id=` pre-fill) are the established UX. A unified tab container would FIGHT this convention rather than complement it. Rather than build a ~600 LoC orchestrator that may be obsolete day-1, S#99 pivots: drop sub-task (i) tab container + drop (iii) cross-tool state (rarely used in practice given separate-tab UX), ship only (v) E2E integration coverage extension. Net: ~150 LoC pure spec, zero production code, §C-4 honestly closed.

**Four-question audit before any feature PR** (extended from S#99's 3-question version after S#101 Phase .d closure exposed Q4):

1. Was the feature spec written before a related landing changed the picture? (planning row date vs. recent landed PRs)
2. Does the current customer journey use the established alternative? (S#94 separate-tab UX is the alternative to a tab container)
3. Would shipping this feature add an unused-in-practice path that costs maintenance? (yes → reframe; no → proceed)
4. **(NEW S#101)** Has the spec's stated premise been validated against actual evidence? (e.g., spec says "we should X **because** Y is true"; is Y actually true? — check repo / customer / contributor data, don't accept the premise on faith)

**Why Q4 matters (S#101 Phase .d worked example)**: the v2.5.0 SSOT-language evaluation doc (full text archived in closed issue [#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)) recommended switching ZH→EN SSOT in §7.4 Plan C, with §7.1 explicitly listing benefits dependent on premise "**open-source community SSOT should be EN + international contributors will appear**". Q1 (picture changed?) gave mixed signal (some international-facing infra shipped); Q2 (alternative exists?) gave strong yes (ZH-primary already running); Q3 (unused path?) gave strong yes. **Q4 was the discriminating signal**: the premise was an assumption, never validated. Actual contributor / customer base remained 100% Chinese-native through v2.8.0. Without Q4, an audit would lean "consider migration"; with Q4 added, the audit cleanly rejects.

**Q4 anti-pattern**: accepting spec's "because" clause without checking. "We should switch to EN SSOT *because* open-source convention" — but "convention" doesn't make a premise true for THIS project's actual community. Industry convention is real but doesn't override actual evidence.

**Anti-pattern (S#99-S#101 cumulative)**: "the plan says we should build it, so we build it" — same shape as "the lint convention says enumerate, so we enumerate." Both ignore the closed-vs-open / staleness / premise-validation check.

**When to apply**: feature PRs whose plan row pre-dates significant adjacent-system changes by ≥2 weeks **OR** whose justification leans on industry-convention / community-shape claims that haven't been tested against this repo's evidence. Quick check, not blocking.

**Worked examples**:

- **S#99 §C-4 (i) tab container**: failed Q1 + Q2 + Q3 (post-S#94 separate-tab UX is the convention; tab container fights it). Q4 not needed — Q1-Q3 sufficient.
- **S#100 C-6 Smart Views**: passed audit (real gap, customer-shape-agnostic, established alternative incomplete). Default = ship per original plan when audit passes.
- **S#101 Phase .d SSOT migration**: failed Q4 specifically — Q1-Q3 alone gave mixed signal; Q4 (premise unvalidated) was the clean fail. Phase .d closed as ZH-primary policy lock.

**Cross-refs**: planning §12.2 C-4 row (S#99 honest closure); planning §12.2 C-6 row (S#100 default-to-ship after fabricated-defer correction); planning §6 Phase .d closure (S#101 ZH primary lock); S#94 PR #184 (picture-changing event); §LL §12 above (original lint-scoped discipline).

### 13. CI E2E hang → 在 local 重現拿到真實錯誤訊息再動手（PR #257 case）

**現象**：PR #257（TRK-230 Option C portal ESM dist-bundle）的 Smoke Tests E2E job 在 CI 多次卡到 GitHub Actions 10-min 強制 cancel。Default dot reporter 只看到 80 個 `·` 然後沒下文，沒有任何錯誤訊息浮現。

**反模式（這次踩的）**：把「CI hang」當成 CI 環境特有的怪事，直接針對症狀做 CI-side 實驗：
- 把 `<script type="module">` 的 onload handler 從「立刻隱藏 loading」改成「等 onload 才隱藏」
- 把 `fetch HEAD` probe 拿掉、改 hardcoded list
- 把 hardcoded list 換成 empty list 看 IF/ELSE 結構是否影響
- 每次都 push + 等 5-10 分鐘 CI cycle 才知道結果

90 分鐘後沒有定位根因。User push back「測試寫法是不是不夠成熟？」才轉成熟方法。

**正模式**：
1. **第一反應：local 重現**。`npx playwright install --with-deps chromium` + `python -m http.server` + `BASE_URL=... CI=true ./node_modules/.bin/playwright test --reporter=line --workers=1`。Reporter 換成 `line` 才會看到每個 test 的名稱。
2. **Local 30s per-test timeout 比 CI 10-min cancel 快 20×**。Local 跑出來立刻看到 `Error: Expected locator to be visible but was not` 與具體 testid 名稱——根因是 component-render 失敗（`saved-views-panel` 等 testid 不在 DOM），不是 hang。
3. **CI hang ≠ infinite loop**。99% 是 `waitFor` / `networkidle` / `expect.toBeVisible({ timeout: ... })` 卡在永遠不會 true 的 precondition。Local 因為 timeout 比 CI 短會 fail-fast 把那個 precondition 暴露出來。
4. **CI 上若一定要 debug**：用 `--reporter=list`（看 test 名稱）+ trace recording (`trace: 'on'`) + 上傳 artifact。Default dot reporter 在 CI hang 場景下完全失明。

**這 PR 的真正根因**（已在 PR description + [#258](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/258) follow-up 記錄）：dist-bundle 路徑在 component-render 層壞掉（疑似 React 雙 instance / `window.__X` 載入順序 / frontmatter strip race 等四種可能），不是 jsx-loader 控制流問題。

**Codify rule**：E2E hang 在 CI——**先在 local 重現拿真實錯誤訊息**，再針對該訊息動手；never push 推測修復進 CI 來「看會不會不 hang」。Cross-ref：feedback memory `feedback_ci_hang_repro_locally_first.md`。

## v2.8.0 Lessons Learned — Race-flake battles（2026-04-26, Phase .b）

> **觸發**：Phase .b session #32（PR #75）+ session #35（PR #79）兩次踩同一個 `withIsolatedMetrics` + async-callback goroutine-leak race，每次都燒 1-3 個 fix-up commits 才收斂 CI。Lessons 一直困在 planning archive，下個 session 不一定看得到。本節 codify 三條規範升 cross-version SSOT。
>
> **Authority**：本節為「production code 含 async callback（`time.AfterFunc` / goroutine spawn）+ 測試用 `withIsolatedMetrics` swap global metric 實例」class of test 的 hard rule。違反任一條的 PR 預期會在 CI 隨機 flake。

### 1. `withIsolatedMetrics` + async-callback isolation 不完整 — 用 lockstep + `>=` invariant，不要 exact-equality

**現象**：`withIsolatedMetrics` swaps the global metric instance to `fresh` for the test's lifetime. But production code with async callbacks (e.g. `fireDebounced` spawned by `time.AfterFunc`) may complete its work **after**:

1. The previous test's `defer m.Close()` returned (Close does **not** wait for in-flight callbacks — see [`config_debounce.go::Close` docstring](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/config_debounce.go))
2. The next test's `withIsolatedMetrics` already swapped to its own `fresh`

The leaked callback's late `getConfigMetrics()` returns the **NEW** test's `fresh` (the global is now swapped), inflating the metric count.

**Insufficient fix (S#32, PR #75)**: snapshot baseline counts at test start, assert deltas. **Doesn't help** if the leak lands BETWEEN snapshot and final read (5-50ms `diffAndReload` window). PR #79 reproduced the same flake despite the baseline-snapshot fix.

**Insufficient fix (S#35, PR #79 commit `0abc2ff`)**: claimed `deltaReload == deltaBatch` "lockstep" because both are observed in `fireDebounced`. **WRONG** — only `ObserveDebounceBatch` + `atomic.AddUint64(&m.debounceFired)` are atomic (steps 1+2 under `m.debounceMu`). `ObserveReloadDuration` happens AFTER `diffAndReload` (step 4), giving reload a much wider leak window than batch. PR #90 CI run #24946980383 observed `deltaReload=2, deltaBatch=1` — invalidated the lockstep claim.

```text
fireDebounced timeline (per config_debounce.go):
  1. ObserveDebounceBatch(len(reasons))    ← batch leaks here
  2. atomic.AddUint64(&m.debounceFired)    ← per-instance fire counter
     ----- diffAndReload runs (~ms-100ms) -----
  4. ObserveReloadDuration(elapsed)        ← reload leaks LATE
```

**Durable fix (S#37, PR #90)**: assert what's actually atomic + a `>=` lower bound on what isn't. Three invariants:

```go
// Capture baseline before triggering our own work.
baseFire := m.DebounceFiredCount()
baseReload := histogramSampleCount(t, fresh.reloadDuration)
baseBatchCount := histogramSampleCount(t, fresh.debounceBatch)

// ... trigger our N calls, wait for quiescence ...

deltaFire := m.DebounceFiredCount() - baseFire
deltaReload := histogramSampleCount(t, fresh.reloadDuration) - baseReload
deltaBatchCount := histogramSampleCount(t, fresh.debounceBatch) - baseBatchCount

// (1) batch + fire ARE atomic per fireDebounced steps 1+2 → lockstep:
if deltaBatchCount != deltaFire {
    t.Errorf("batch-fire lockstep violated: deltaBatch=%d != deltaFire=%d", deltaBatchCount, deltaFire)
}
// (2) reload is observed AFTER diffAndReload → only `>=` invariant holds:
if deltaReload < deltaFire {
    t.Errorf("at-least invariant violated: deltaReload=%d < deltaFire=%d", deltaReload, deltaFire)
}
// (3) Exact equality only when no leak detected.
if deltaReload == deltaFire && deltaFire == 1 {
    // assert sum/count exactly here
}
```

**Reference implementations**: see `components/threshold-exporter/app/config_debounce_test.go::TestFireDebounced_EmitsBatchAndDuration` for the canonical example.

> **Generality note**: the example uses `m.DebounceFiredCount()` which is exporter-specific. The pattern generalizes to **any** Go test that:
> (a) swaps a global metric instance via a `withIsolated*` helper, AND
> (b) exercises production code that spawns goroutines / `time.AfterFunc` callbacks whose `Close()` doesn't wait.
>
> Identify which observations sit **inside** vs **after** the critical section in the production callback:
> - **Inside critical section** (atomic with the per-instance counter): assert `delta == fire`
> - **After critical section** (separated by I/O / heavy compute): assert `delta >= fire`
> Substitute `DebounceFiredCount()` with whatever per-instance counter your subject exposes (e.g. tenant-api could use a `RequestCount()` accessor).

### 2. 時間敏感 test 用 quiescence detection，**不要**「sleep + assert exactly N」

**Anti-pattern** (PR #75 v1):

```go
for i := 0; i < N; i++ { trigger() }
time.Sleep(window + buffer)         // <-- timing assumption!
assert.Equal(t, 1, fireCount)       // <-- "exactly 1" timing claim
```

`time.Sleep(buffer)` may overshoot under `-race` instrumentation, splitting the batch across two debounce windows. "Exactly 1 fire" tests **timing**, not the actual contract ("one observation per fire").

**Pattern**:

```go
for i := 0; i < N; i++ { trigger() }

// Wait for stability: no new fires for `stableWindow` consecutive ms.
stable := uint64(0)
stableSince := time.Time{}
deadline := time.Now().Add(2 * time.Second)
for time.Now().Before(deadline) {
    now := m.DebounceFiredCount()
    if now != stable {
        stable = now
        stableSince = time.Now()
    } else if !stableSince.IsZero() && time.Since(stableSince) > 150*time.Millisecond {
        break  // stable
    }
    time.Sleep(10 * time.Millisecond)
}
fireCount := m.DebounceFiredCount()
// Assert per-fire invariants regardless of fireCount value.
```

This decouples the test from window-size choice and CI scheduling jitter.

#### Worked example: `TestSlowWriteTornStateStress_FinalConvergence`（PR #159, issue #157）

The B-7 slow-write stress test originally asserted **two** wall-clock claims that lesson §2 prohibits:

1. `for i := 0..N { trigger; t.Sleep(jitter); assert fireCount == 0 }` — "no fire DURING the burst"
2. `t.Sleep(2 * window); assert fireCount == 1` — "exactly 1 fire AFTER settle"

Both pass under healthy CI but flake when scheduler jitter overshoots a sleep, splitting the 50-write burst into 2 fired windows. PR #151 + #155 each took the flake. After two adjacent occurrences, opened issue #157 and codified the rewrite per this lesson.

**Rewrite shape**:

```go
// Drive the burst — DO NOT sample fireCount mid-burst.
for i := 0; i < numFiles; i++ {
    writeFile(...)
    m.triggerDebouncedReload(ReloadReasonSource)
    time.Sleep(jitter)
}

// Quiescence — fireCount stable for stableWindow consecutive ms.
if !waitForQuiescence(t, settleTimeout, stableWindow, m.DebounceFiredCount) {
    t.Fatalf("counter never stabilized — debounce may be broken")
}
fireCount := m.DebounceFiredCount()
t.Logf("debounce fires: %d (informational, not asserted)", fireCount)

// Per-fire invariants — INDEPENDENT of fireCount value:
// (a) every trigger coalesced into SOME fire
assert h.GetSampleSum() == numFiles
// (b) every mutated tenant advanced
assert mergedHash[tid] != baseline[tid] for all tid
// (c) fired windows can never outnumber triggers — the ONLY
//     deterministic _count bound (see below for why no
//     smaller bound is safe).
assert h.GetSampleCount() <= numFiles
```

**Why no *small* `_count` bound**: an earlier revision of this test asserted `_count <= 2` as a "CI-jitter envelope", reasoning that a 50-write burst with 5-25ms gaps under a 100ms window "legitimately splits into 1 OR 2 fired windows". That reasoning is wrong, and the assertion flaked on PR #526 and PR #530 — under a loaded `-race` runner a *healthy* debounce split the burst into **19** windows (sleeps overran the 100ms window). `_count` (fired-window count) is irreducibly wall-clock-dependent: there is **no scheduler-independent threshold** between "broken debounce" and "slow runner", so no small bound is both deterministic and meaningful. Asserting one re-introduces the exact lesson-§2 anti-pattern this worked example exists to demonstrate the fix for. The only deterministic upper bound is `_count <= numFiles` — a window only fires after a trigger armed its timer, so fired windows can never outnumber triggers; exceeding `numFiles` is a genuine spurious/duplicate-fire bug. The "window never coalesces" bug class (`_count == numFiles`) is *not* catchable here — it is covered deterministically by `config_debounce_test.go`'s back-to-back-trigger tests (no inter-trigger sleep → no wall-clock dependence). The lost-trigger bug class is still caught here directly: bench injection of "skip every-other trigger" fails via the deterministic, unchanged `_sum == numFiles` assertion (`_sum=25 != 50`, verified during PR #159 implementation).

**Reusable helper** (`config_slow_write_stress_test.go`):

```go
func waitForQuiescence(t *testing.T, deadline, stableWindow time.Duration, counterFn func() uint64) bool
```

Generalizes to any test polling a monotonic counter for "no new events for K ms" semantics.

### 3. `testutil.CollectAndCount` 對 plain Histogram **回 family count, 不是 sample count**

**Footgun**: `prometheus.testutil.CollectAndCount(h)` for a plain `prometheus.Histogram` returns **1** after registration, regardless of how many `Observe()` calls happened. It returns the number of metric families, not samples.

**Wrong** (PR #75 first attempt — caught in self-review):

```go
if got := testutil.CollectAndCount(fresh.reloadDuration); got != 0 {
    t.Errorf("expected no observations, got %d", got)  // always fails!
}
```

**Right** — gather and read `SampleCount` directly:

```go
func histogramSampleCount(t *testing.T, h prometheus.Histogram) uint64 {
    t.Helper()
    reg := prometheus.NewRegistry()
    if err := reg.Register(h); err != nil {
        t.Fatalf("register: %v", err)
    }
    families, err := reg.Gather()
    if err != nil {
        t.Fatalf("gather: %v", err)
    }
    for _, fam := range families {
        for _, metric := range fam.Metric {
            return metric.Histogram.GetSampleCount()
        }
    }
    return 0
}
```

This helper exists at `components/threshold-exporter/app/config_metrics_test.go::histogramSampleCount` for reference.

**Note**: `HistogramVec` (with labels) has different semantics — `CollectAndCount` returns the active series count, which is meaningful. The footgun is specifically plain `Histogram`.

### PR review checklist item

When reviewing a PR that adds a Go test using `withIsolatedMetrics` + production code with async callbacks (`time.AfterFunc`, goroutine spawn), verify:

- [ ] Snapshot baseline counts at test start (don't rely on `fresh` starting at 0)
- [ ] **Identify which metric observations are `inside` vs `after` the production critical section** — assert `delta == fire` only for those inside; use `delta >= fire` for those after (e.g. observed post-I/O)
- [ ] **Do NOT assume two metrics in the same callback function are atomic** — check whether they bracket I/O / heavy compute (which makes their leak windows different sizes)
- [ ] Use quiescence detection for "wait for fire" (poll + stable-window), not `time.Sleep(window+buffer)` + exact-count assert
- [ ] If using `testutil.CollectAndCount` on plain `Histogram`, replace with `histogramSampleCount` helper

Apply this checklist as part of any PR that adds new Go tests touching `config_metrics.go` / `config_debounce.go` paths.

### Cross-refs

- `docs/internal/v2.8.0-planning-archive.md` §S#32 (PR #75 — initial fix; partial)
- `docs/internal/v2.8.0-planning-archive.md` §S#35 (PR #79 — durable lockstep+>= upgrade)
- [Issue #81](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/81) — codification tracking (this section is its deliverable)

## v2.8.0 Lessons Learned — Validation ordering + typed errors（2026-04-30, Phase .b, PR #147 / issue #127）

> **觸發**：Phase B Track B follow-up PR #147 重新打了同一個 class 的 production gap — duplicate-tenant misconfig 被「flat-mode loadDir 先 silently last-wins-merge → 隨後的 hierarchical scan WARN-and-ignore」鏈路吞掉。修法不只是「把 WARN 升 error」這麼簡單；牽涉到三條互相依賴的紀律。本節 codify 這三條，避免同類 reorder 問題在 v2.9.0 重複。
>
> **Authority**：本節為「validator 跑在已 commit 的 state 之後 + state 已 atomic-swap」class 的 design rule。違反會出現「reject 完成但 partial state 已 leak」這類 invariant 破壞，customer hard-to-reproduce。

### 1. 驗證跑在 commit 之前，不要跑之後再吞 error

**現象（PR #147 修的 v2.8.0-pre 行為）**：

```go
// config.go Load() — pre-v2.8.x order
m.config = &cfg                            // (1) flat-mode commit (silently last-wins-merged duplicate)
m.loaded = true
// ...
if err := m.populateHierarchyState(); err != nil {  // (2) detects duplicate AFTER commit
    log.Printf("WARN: ...")                          //     → swallowed as WARN, returns nil
}
return nil
```

Customer deploy 看到 `Load()` returns nil → "deploy succeeded" — 但 served config 是 map iteration 順序決定的「last-wins」，極易在 production 漏察。

**Durable fix**：把 validator 的 call **移到 commit 之前**，reject 時 caller 看到 `Load returned error` + 完全沒有 partial state 洩漏：

```go
// config.go Load() — v2.8.x order
if hierErr := m.populateHierarchyState(); hierErr != nil {
    var dupErr *DuplicateTenantError
    if errors.As(hierErr, &dupErr) {
        return fmt.Errorf("config rejected: %w", hierErr)  // (1) reject BEFORE commit
    }
    log.Printf("WARN: ...")  // generic scan errors keep prior policy
}

m.mu.Lock()                  // (2) commit only if validation passed
m.config = &cfg
m.loaded = true
// ...
```

**State invariant** under the new order：cold start (`Load`) reject → `m.config = nil`, `m.loaded = false`；hot reload (`fullDirLoad`) reject → prior known-good state preserved，跑著的 service 不會被半途切到 broken state。

**反例（不能用的「先 commit 再 unwind」設計）**：commit 了 `m.config`，validator 失敗，再 `m.config = oldConfig` rollback。問題：commit 與 rollback 之間若有 reader 讀到新 config，就觀察到了「應該被 reject 的中間狀態」。Atomic-swap 的點是同一個鎖內，validator 必須跑在那個 swap 之前。

### 2. 用 typed error 區分「misconfig（hard fail）」vs「flaky（log + continue）」

**Pre-v2.8.x**：`scanDirHierarchical` 對所有失敗都 return generic `fmt.Errorf`，caller 沒有訊息可以區分「customer 寫錯設定（fail hard 強迫 fix）」 vs「個別檔案 permission / malformed（log + 跳過繼續跑）」。結果 caller 只能一律 `log.Printf("WARN: ...")` — 兩個截然不同的 class 被同一個 log line 吞掉。

**Durable fix**：misconfig 用 typed error，scan 機制錯誤保留 generic error：

```go
// config_hierarchy.go
type DuplicateTenantError struct {
    TenantID string
    PathA    string
    PathB    string
}

func (e *DuplicateTenantError) Error() string {
    return fmt.Sprintf("duplicate tenant ID %q: defined in both %s and %s",
        e.TenantID, e.PathA, e.PathB)
}
```

Caller 用 `errors.As` 區分：

```go
if hierErr := m.populateHierarchyState(); hierErr != nil {
    var dupErr *DuplicateTenantError
    if errors.As(hierErr, &dupErr) {
        return fmt.Errorf("config rejected: %w", hierErr)  // misconfig: fail hard
    }
    log.Printf("WARN: ...")  // flaky: log + continue
}
```

**設計要點**：
- Typed error 必須**包含定位資訊**（`TenantID` / `PathA` / `PathB`），讓 operator 不需要 unwrap 就能 grep / `git rm`。`Error()` 文字格式跟 generic `fmt.Errorf` 保持 byte-identical，向後相容做 string-match 的舊 test（例：`cmd/da-guard/main_test.go::TestRun_DuplicateTenantID_ExitsTwo`）
- 不要 over-type：只有 misconfig class 開 typed error。malformed file / permission / IO failure 仍走 generic `fmt.Errorf` — 過度 typed 會讓 caller 寫一堆無意義的 `errors.As` switch
- 用「opt-in 機制」做語意分流：hierarchical mode 是 opt-in（沒有 `_defaults.yaml` 就不會啟用），所以 hierarchical scan 的 generic error 不該擊倒整個 flat-only deploy → 對應 `log + continue`；duplicate tenant 是真實 misconfig → 對應 `fail hard`

### 3. Test 規範：「鎖死當前 gap」test 過渡到「鎖死新 contract」test 必須同時存在於同一 PR

**Pre-v2.8.x test (`TestMixedMode_DuplicateAcrossModes_DetectedButNotPropagated`)**：刻意鎖死 v2.8.0-pre 的 gap 行為（assert `Load() == nil` + WARN log 存在）。test name 直接寫 `DetectedButNotPropagated` — future hardening PR 必須改寫這個 test 才能 land，無法 silently 留 gap。

**Durable fix（PR #147）**：

1. **重寫**（不是新增）原 test，改名為 `_RejectedAtLoad`，鎖 4 個新合約：
   - `Load()` 返回 hard error
   - `errors.As(err, &DuplicateTenantError{})` 解出 typed error
   - `dupErr.PathA` / `PathB` 兩條路徑 populated 且 distinct
   - `m.config == nil` / `m.loaded == false`（state 不洩漏 invariant）
2. **新增**對稱 test (`_RejectedAtFullDirLoad`) 鎖 hot-reload state preservation：load clean → introduce duplicate → fullDirLoad 拒絕 → `m.config` / `m.lastHash` 仍指向 prior known-good

**為什麼不能只新增 test 不重寫舊 test**：舊 test 名字 (`_DetectedButNotPropagated`) 與新合約矛盾，留著 → future reader 困惑「到底誰才是當前合約」。**重寫的 PR diff 本身就是 contract migration 的 audit trail**。

### Cross-refs

- PR [#147](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/147) (closes [#127](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/127)) — landed lessons; commit `2458466` on main
- `components/threshold-exporter/app/config_hierarchy.go::DuplicateTenantError` — typed error 範例
- `components/threshold-exporter/app/config.go::Load`, `::fullDirLoad` — reorder-before-commit pattern 範例
- `components/threshold-exporter/app/config_mixed_mode_test.go::TestMixedMode_DuplicateAcrossModes_RejectedAtLoad` + `_RejectedAtFullDirLoad` — test 重寫範例

## v2.2.0 Lessons Learned（2026-03-18）

1. **`apk del` 後必須驗證移除成功**：`|| true` 吃掉錯誤導致 CVE 殘留。Dockerfile 加 `if apk info -e <pkg>; then exit 1; fi` 做 build-time 斷言
2. **git-sync `--link=current` 建立 symlink**：下游 `--config-dir` 路徑必須含 `/current/`。加 initContainer `--one-time` 防 exporter 啟動時讀到空目錄
3. **不寫虛構 benchmark**：沒有實測數據就用 O() 定性分析 + 引導客戶用工具自行驗證。虛構數字被質疑會失去信任
4. **Dockerfile 註解必須與 base image 版本同步**：改 pin 版本時連註解一起改，否則 review 時製造混淆

## v2.6.x Lessons Learned — Go 並發測試 flake（2026-04-11）

> **觸發**：CI 報 `FAIL github.com/vencil/tenant-api/internal/async` 但仍印出 `coverage: 87.8%`。症狀是 `t.Errorf` 而非 `t.Fatal`，package 跑完但標記失敗。根因三條全是測試對並發行為的假設過緊，production code 無 bug。

### 初始狀態斷言的 race 陷阱

1. **零成本 `TaskFunc` 不會停在 pending/running**：Manager.Submit 在 `mu.Lock` 內寫 workCh，釋鎖後 worker 可以在數 μs 內完成 `setStatus(running) → fn → setCompleted`。測試在 Submit 之後立即呼叫 `Get()`，看到的 status 可能是 pending / running / completed 任何一個。寫 `if status != pending && status != running { t.Errorf(...) }` 必然會 flake，`-race` 下頻率放大。
2. **解法 A — barrier 釘住 worker**：在 `fn` 內 `select { case <-barrier: case <-ctx.Done(): }`。defer 順序必須 LIFO：`defer m.Close()` 先寫、`defer close(barrier)` 後寫；teardown 時 close(barrier) 先跑，worker 才能 drain 結束，接著 m.Close() 的 `wg.Wait()` 才不會卡住。`ctx.Done` 是 panic fallback，避免測試異常退出時 worker 永遠卡在 barrier。
3. **解法 B — 刪掉初始斷言**：若測試的主旨是「最終狀態」而非「初始狀態」，直接刪掉初始檢查，靠 polling loop 驗證 converge 行為即可（e.g. `TestWorkerCompletion`）。redundant 的斷言 = 多一個 flake source。

### 時間戳斷言的 happen-before 陷阱

4. **`before/after` bounds 必須夾到 snapshot 之外**：`after := time.Now()` 要測在 `Get()` **之後**，不是 `Submit()` 之後。證明：worker 最後一次寫 `UpdatedAt` 發生在鎖下 → `Get` 在鎖下取 snapshot → `Get` 返回 → 測量 `after`。三段 happen-before 鏈保證 `UpdatedAt ≤ after`。把 `after` 放在 Submit 後 Get 前，會被 Go `sync.RWMutex` 的 writer-prefers 排隊機制打爆：worker 已經 pending 在 Lock 上 → 測試的 `after` 量測 → 測試 RLock 被排在 writer 之後 → snapshot 讀到的 `UpdatedAt` 已經晚於 `after`。
5. **RWMutex 的 writer starvation prevention 是 Go-runtime-level 保證**：Go 1.20+ 後 `RLock` 在已有 writer 等待時主動 yield，不是 FIFO 也不是 reader-prefers。這讓「測試先量 after 再 Get」的直覺式寫法在 race build 下特別脆。

### `-race` 放大機制與驗證強度

6. **`-race` 不是「讓 race 更容易看到」而是「讓 scheduling 更不對稱」**：race instrumentation 在每次記憶體存取插入 happens-before 檢查，對不同 goroutine 的減速比例不同。原本 1/1000 頻率的 logical race，race build 下可能變成 1/10。本機跑綠不代表 CI 跑綠。
7. **修並發 flake 的驗證門檻 ≥ `-count=20`**：`go test ./... -race -count=1` 通過只算 smoke。修 flake 後必須 `-count=20` 甚至 `-count=50` 才能排除 survivorship bias。CI 的 `-count=1` 是成本考量，不是正確性保證。
8. **`FAIL` + coverage 同時出現 = `t.Errorf` 非 `t.Fatal`**：package 跑完所以有 coverage，但至少一個 assertion 失敗。這是識別「邏輯斷言錯誤」vs「建置錯誤」vs「panic/timeout」的快速訊號——看到這個組合直接往 flaky assertion 方向找，不要先懷疑 compile error 或 infra。

### 適用範圍

本節的三個 pattern 不限於 `tenant-api/internal/async`。任何具備 **worker goroutine + shared mutex + 可變 timestamp/status** 的 Go 套件（如 `ws/hub`、`gitops/reconcile`）都該用同樣的三條 checklist 掃過：(a) 初始狀態斷言是否寫死 pending/running、(b) time bounds 是否跨過 Get/snapshot、(c) 是否只跑 `-count=1`。

## v2.8.0 Lessons Learned — Portal E2E coverage push + ESM dist regression（2026-05-07, TRK-232..TRK-235）

> **觸發**：TRK-232 系列把 portal E2E 從 15/43 工具覆蓋拉到 43/43，期間意外觸發了 PR-E（template-gallery 修復）的 esbuild rebuild → 20 個既存 spec 在 main 上靜默壞掉。Root cause 不是 chunk loading order race（早期假設），而是 esbuild `define + globalThis side-effect` 模式的 chunk-split 失效。本節 codify 三條規則，避免同類「rebuild artifact 變化炸測試」在後續 portal 工作再現。
>
> **Authority**：本節為「ESM dist-bundle + esbuild splitting + 跨 chunk module-load order」class 的 design rule。違反會出現「workers=N race」、「`Cannot destructure property of undefined`」、「`No data-testid elements visible` smoke timeout」這三種症狀，但 root cause 是同一個。

### 1. 不要對 `window.__X` 全域做 module-scope no-fallback 讀取

**現象（TRK-233 修的 PR-E-pre 行為）**：

```jsx
// portal-shared.jsx — pre-TRK-233/234 pattern
const RULE_PACK_DATA = window.__RULE_PACK_DATA;   // (1) module-scope no-fallback read
const styles = window.__styles;                   // (2) ditto in tenant-manager components
const { useState } = React;                       // (3) destructure with esbuild `define` rewrite

// build.mjs `define: { React: 'globalThis.__bundledReact' }`
// + entry side-effect `import './_setup-globals.js';`
//   that runs `globalThis.__bundledReact = React;`
```

PR-E 修 template-gallery 時 `npm run build` 重排 chunks（Loading.jsx 多了一個 transitive importer），新的 chunk-split 配置下 component chunk 比 setup chunk 先 evaluate → `globalThis.__bundledReact = undefined` → destructure throws → no testid renders → 20 個 spec timeout 30s。

**Durable fix**：所有 `window.__X` / `globalThis.__X` 改成 ESM import：

```jsx
import { RULE_PACK_DATA } from './_common/data/rule-packs.js';
import { styles } from '../styles.js';
import { useState } from 'react';
```

esbuild 的 dep graph 強制 import-target 在 importer 之前 evaluate；這是唯一可預測的順序。

**反例（不能用的「`define` + side-effect global」設計）**：esbuild `define` 把 bare identifier 改寫成 global 讀取，配合 entry-side `import './_setup-globals.js'` 設 global。問題：`splitting: true` 下，entry 的 import 順序不保證對應 chunk 載入順序——chunk 之間的 evaluation 是 topological，但 `_setup-globals` 的 chunk 可能跟 component chunk 平行載入，誰先 evaluate 看 esbuild 的 chunk-allocation heuristic。任何 rebuild 改動 chunk 形狀都可能翻轉這個順序。

### 2. 不要把 build artifacts 當 commit 期望的不變量

**現象**：PR-E 把 template-gallery.jsx 補 1 個 ESM import → `npm run build` 觸發 esbuild 重新計算 chunk graph → tenant-manager.js / simulate-preview.js / saved-views 相關 chunks 全部換新 hash + 部分內容洗牌 → main merge 後**其他 spec** 開始 fail，但 PR diff 看起來只動了 template-gallery。

**Durable rule**：**rebuild dist 後必跑全套 E2E**，不能只跑被改的 spec。`make portal-build` + `npm test` 是 rebuild 的 minimum verification gate。

**配套自動化**：CI 的 `Portal Tests` job 已經 build → bundle-size-budget → vitest 三段；建議追加「rebuild + re-run E2E」於本機 dev workflow（pre-push hook 或 docs sync），但**不**鎖在 CI（runtime 太貴）。

### 3. 並行測試（workers>1）只在 module-load order 完全 deterministic 後才安全

**現象（TRK-232e 第一次嘗試的 path-not-taken）**：CI smoke E2E 撞 10 min cap → 試 `--workers=2` 想拉到 5 min cap 內 → 60 個 spec fail（後縮到 20 fail）→ 誤診為 workers=N race，實際是 §1 的 module-load order race 在 parallel browser context 下放大。

**辨識訊號**：
- `Cannot destructure property X of <global> as it is undefined`
- `Cannot read properties of undefined (reading 'forwardRef')` 或類似 React 內部 namespace 錯誤
- 工具不渲染任何 testid，但 dist 檔案 200 OK（`#root` 是空或只有 ErrorBoundary fallback）
- 同樣的 spec 在 `--workers=1` 過、`--workers=N>1` 失敗

**Durable rule**：上 `--workers=N>1` 之前先確認**所有** module-scope global 讀取都已改成 ESM import（grep `^const \w+\s*=\s*window\.__\w+\s*;` 必須 0 hits in `tools/portal/src/`；destructure 形式 `const {...} = window.__X;` 自 #825 起由 `check_window_x_no_fallback.py` Pattern C 攔）。本機驗證鏈：`workers=1 → workers=2 → workers=4`，每階段都跑全套 + 看 0 fail 才往上。

**配套**：`tools/portal/build.mjs` 不要再用 `define: { React: ... }` 之類把 bare identifier 改寫成全域讀取的技巧——任何 esbuild splitting 都會打破假設。React 用 `import { useState } from 'react'`，業務 data 用 `import { X } from '_common/.../X.js'`，沒例外。

### 4. 加 smoke test 的副作用：暴露既有的 prod bug

**現象（TRK-232e 順手撈到）**：給 template-gallery 加第一個 smoke spec → React error #130 → ErrorBoundary fallback render → **每個用戶開 template-gallery 都看到 broken page**，已經壞了至少一個版本但因為沒有 spec 沒人發現。

**Durable rule**：**新 spec failed 的第一假設是「真 bug」不是「spec 寫錯」**。先看 ErrorBoundary fallback 有沒有出現、`document.title` 有沒有 mount、有沒有 React error。確認 spec 邏輯沒問題之前，不要急著加 `skipA11y: true` 或 `expectedTitleMatch` 放寬。

### 5. axe critical=0 是合理 gate；non-critical 用 budget 而非 skip

**現象（TRK-235）**：PR-C/D/E 為了快速 ship 給 17 個工具加 `skipA11y: true`，把 a11y debt 完全藏起來。Audit 後實際只有 12 個有 critical 違反（form labels / select-name），13 個本來就乾淨，根本不需要 skip。

**Durable rule**：
- **`runToolSmokeChecks` 預設 `allowedNonCriticalViolations: 0` + `skipA11y: false`** — 不要為了 ship 一個 spec 把 a11y 整個關掉
- **真有 critical 違反**：fix at source（`<input>` 加 `aria-label`、`<label>` 加 `htmlFor` 配 `id`、共用 component 改一處等於修多處）
- **serious / moderate / minor 違反**：用 `allowedNonCriticalViolations: 5` 或更小，不要 `skipA11y: true`
- **整批 a11y 還沒清前**：可暫時容忍 budget=5；之後逐步降到 1 → 0

### 6. CI runtime 治理：reporter 比 timeout 重要

**現象（TRK-232e CI debug）**：CI 用 default dot reporter（`···×F×F×T×F×F×F···`），看 log 完全不知道哪些 spec 失敗，要下載 HTML artifact 再翻——對「reproduce locally first」原則是反向 friction。

**Durable rule**：CI 的 playwright invocation 永遠用 `--reporter=list,html`：
- `list` 在 stdout 直接印每個 spec 名稱 + 時長 + ✓/✘
- `html` 仍然產生 artifact 給深度 trace 看
- 兩個 reporter 互補，沒有 trade-off

`timeout-minutes` 是 cap，不是設計目標。smoke suite 在 workers=4 + threaded server 下 1.5 min 跑完，CI cap 遠高於此（實際耗時與上限見 `make workflow-timeouts`）。**不要再用「bump timeout」當第一反應**——先看是不是 server bottleneck（`python -m http.server` 是單執行緒）或 module-load race。

### 適用範圍

本節 6 個規則適用於所有 `tools/portal/src/interactive/tools/` 下的 JSX 工具 + `tools/portal/build.mjs` esbuild config + `tests/e2e/*.spec.ts` + `.github/workflows/playwright.yml`。新工具 onboarding 流程必走 §1 的 grep 檢查 + §3 的 workers=N 漸進驗證 + §5 的 a11y critical=0 gate。

## v2.10.0 Lessons Learned: Mutation harness and claim discipline (2026-08-09, PR #1370)

> **範圍**：這節講的是「守衛程式碼（lint / gate / contract test）自己有沒有被測到」。
> §v2.8.0 第 6 條的 intentional-break dogfood 驗的是**一支測試抓不抓得到一個回歸**；
> 這節是把同一件事放大到**一個模組 × N 個 mutant**，外加「跑完之後怎麼誠實報數」。
> 起因：#1200 那批 gate 被外部 mutation 審查打 104 個 mutant，**69 個存活**——
> 包含「把分類器退回檔名前綴」（整份模組存在的理由）而當時 119 支測試全綠。

### 1. Harness 必須先驗 anchor，再動任何一行

mutation 腳本是「字串替換 → 跑測試 → 還原」。**替換字串在動手前必須逐一確認在目標檔中剛好命中一次**，
缺漏（0 次）或多重命中（>1 次）都要在動任何一行之前中止。

理由不是潔癖：0 次命中會讓那個 mutant 靜默變成 no-op，跑出來是「SURVIVED」——
而你會把它讀成「測試沒蓋到」，然後去補一支根本不需要的測試。多重命中則會一次改到不該改的地方，
跑出來的 KILLED 是別的原因造成的。實測攔下過一個多重命中。

```python
bad = []
for name, path, old, _new in MUTANTS:
    hits = pathlib.Path(path).read_text(encoding="utf-8").count(old)
    if hits != 1:
        bad.append((name, path, hits))          # 0 = 會靜默變 no-op；>1 = 會改到別處
if bad:
    print("ANCHOR PROBLEM:", bad); sys.exit(1)   # ⛔ 在任何替換之前
```

**命中一次仍可能改錯地方。** `count(old) == 1` 只證明「這個字串在檔裡唯一」，不證明「它是程式碼」。
字串常數的 mutant 特別容易命中**註解**——註解常原樣引用它所描述的那個訊息。
改到註解是 no-op，跑出來一樣是 SURVIVED，而你會把它讀成「這條修法根本沒生效」。

實測踩到（#1431）：驗一條 anti-fabrication 修法時，替換字串命中的是描述該訊息的註解而非字串常數，
332 支測試全綠，差點據此判定修法失效。改成定位到真正的常數之後立刻轉紅。

**動手前用 `tokenize` 確認命中處有實質程式 token**——判準是「這段 span 裡除了註解還有別的嗎」：

```python
SUBSTANTIVE = {"NAME", "OP", "NUMBER", "STRING", "FSTRING_START", "FSTRING_MIDDLE"}

def comment_only(src: str, old: str) -> bool:
    i, j = src.index(old), src.index(old) + len(old)      # §1 已保證恰好命中一次
    starts = [0]
    for line in src.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    off = lambda p: starts[p[0] - 1] + p[1]
    kinds = {tokenize.tok_name[t.type]
             for t in tokenize.generate_tokens(io.StringIO(src).readline)
             if off(t.start) < j and off(t.end) > i}
    return not (kinds & SUBSTANTIVE)

if comment_only(src, old):
    print("COMMENT-ONLY HIT:", name); sys.exit(1)   # ⛔ 改下去會是 no-op
```

⚠️ **兩個看似更簡單、但實測會壞的寫法**：

- **`old in ast.Constant.value`** —— catalog 的 anchor 是**原始碼片段**（含引號、常跨多個 token 甚至多行），
  而 `ast.Constant.value` 是**解析後**的值。實測對 `tests/shared/_mutation_pilot.py` 的 78 個 anchor
  **全部 78 個誤判為「不在程式碼裡」**，等於這條規則一條都套不上。
- **「span 碰到 COMMENT token 就擋」** —— 多行程式碼 anchor 夾一行註解是常態。實測 catalog 裡
  就有一個 `if "{" in key: → if False:` 的 anchor，中間夾著一行 `# …` 註解；
  用這個判準會把它誤擋成註解命中。**要問的是「有沒有實質 token」，不是「有沒有碰到註解」。**

上面的 `comment_only` 對 catalog 78 個 anchor **零誤擋**，而合成的純註解命中確實被擋下。

### 2. 每輪放兩個 control

- **一個語意等價的 mutant，必須存活** — 證明測試套件不是在對任何改動都轉紅（那等於沒有鑑別力）。
- **一個災難性失明的 mutant，必須被殺** — 證明測試套件真的有跑到那段程式碼。

兩個 control 有任一結果不符，那一輪的所有數字都不可信，先修 harness 再說。

### 3. 還原要 `finally`，而且每個 mutant 前還原**全部**檔案

跨檔 mutant（例如同一個 finding 影響兩支 gate）如果只還原「這次要改的那一支」，
前一個 mutant 的改動會殘留、污染後面每一輪。

```python
try:
    for name, path, old, new in MUTANTS:
        for _p in ALL_PATHS: shutil.copy(f"{BACKUP}/{_p.name}", _p)  # 每輪先全還原
        ...
finally:
    for _p in ALL_PATHS: shutil.copy(f"{BACKUP}/{_p.name}", _p)
    print("RESTORED")   # ⛔ 沒印到這行就代表工作區是髒的
```

另外兩件會讓 mutant 靜默不生效的事：**每個 mutant 落地前清 `__pycache__`**（stale bytecode 會讓替換不生效）、
以及整輪用 `PYTHONDONTWRITEBYTECODE=1`。
sweep 通常超過單次工具 timeout，**丟背景跑再輪詢 `RESTORED`**。

⚠️ **`PYTHONDONTWRITEBYTECODE=1` / `python3 -B` 不能取代清 cache。** 它們只禁止**寫新的** `.pyc`，
對**已經存在**的那顆完全沒有作用——實測：同長度、同 mtime 秒的改動後用 `-B` import，
拿到的仍是舊值；清掉 `__pycache__` 才讀到新值。**清 cache 是每個 mutant 的前置步驟，不是整輪一次的環境設定。**

⚠️ **為什麼 stale bytecode 這條會間歇性咬人**：預設的 timestamp-based `.pyc` 只看
(原始檔 mtime **取秒**, 檔案 size) 兩個欄位。所以**與原碼同長度、且在同一秒內寫入**的 mutant——
正好是最常寫的那一種（`>=`→`>`、`and`→`or`、改一個字母的字串）——會沿用舊的 `.pyc`，
**跑的是沒被改過的碼**，得到假的 SURVIVED。長度有變或跨秒寫入的 mutant 則正常生效。
於是同一份 harness 會時對時錯，看起來像「測試套件不穩」而不像 harness bug——
這是它難查的原因。（hash-based `.pyc`（PEP 552）改用內容雜湊判定，不受此影響；但那不是預設。）

### 4. 存活的 mutant 有三種下場，而且要分開記

⚠️ **這裡有兩個不同的分類軸，混起來就會把未知寫成已知。**

**軸一：survivor 為什麼活著**（看到 SURVIVED 之後要判的）

1. **測試缺口** — 補測試。
2. **可證明等價** — 附證明，不補測試。典型：恆真式、已被另一個守衛涵蓋、或它本身就是刻意放的 control。
3. **測試案例不具鑑別力** — 見 §5。**這一類不得併入「可證明等價」**：等價的意思是「改了也沒有語意差別」，
   不具鑑別力的意思是「有差別，但我這個案例看不出來」。前者已知，後者未知。
   它的處置是**重新設計案例後重跑**，在那之前它沒有結論。

**不要為了把數字做成 0 而硬湊一支測試去追等價 mutant**——那支測試沒有守住任何東西，只是把帳做平。

**軸二：最終報告怎麼記帳**（跑完之後對外講的）

三個數字分開列、加總對得上原始 mutant 數：

```text
61 已驗證被殺 + 7 逐一可證明等價 + 1 當初沒從報告轉錄進來所以無帳可對 = 69
```

第三類要據實留著。把「無帳可對」併進「等價」就是在宣稱一件沒驗過的事。

### 5. 不鑑別的 mutant 是測試設計 bug，不是通過

mutant 存活有第三種可能，最容易被誤讀成「已覆蓋」：**測試案例根本分不出兩種實作**。

實例（`check_doc_links` 的 CommonMark 三空格上限）：用「成對的四空格縮排 fence」當案例——
一行開、一行關——不管實作有沒有執行三空格上限，最後的 heading 集合都一樣，所以 mutant 存活。
改用**不成對**的四空格縮排 fence 才有鑑別力：把它當 fence 就會吞掉後面所有 heading，當內縮程式碼則不會。

**看到 SURVIVED 的第一個問題不是「要補什麼測試」，是「現有這個案例分得出來嗎」。**

### 6. monkeypatch 打錯位置會給你一個假的綠燈

`from module import name` 在匯入端建立的是**新的名字綁定**。
之後 patch `module.name` 不會影響已經匯入的那一份，消費端仍然呼叫原函式。

實測踩到：驗證「非 dict 元素會不會讓 gate 掛掉」時 patch 了 `_rule_tree._rule_containers`，
跑出來是 OK，差點據此把一個**真實成立的 fail-open** 判成不成立。
改 patch 消費端自己的 `csr._rule_containers` 之後，立刻 `AttributeError`。

**要 patch 的是「呼叫端看到的那個名字」，不是「定義它的那個模組」。**
反向自檢：patch 完先跑一個「一定要壞」的案例，確認 patch 真的生效了再跑真正要驗的東西。

### 7. 宣稱紀律 — 沒實測過的話不要寫進 commit message、docstring 或註解

這條 branch 上同一形狀的錯誤出現**四次**，每次都是我自己寫的，每次都是別人抓到：

| 宣稱 | 實際 |
|------|------|
| commit 宣稱「兩個 `>= 350` 換成逐檔覆蓋」 | 兩個 350 一字未動，而 docstring 照著那個宣稱描述了一個沒發生的修復 |
| commit 宣稱「存活 mutant 從 69 降到 4」 | 那個 4 是估的，不是跑出來的 |
| 註解描述的 provenance 修復涵蓋四種編碼 | 實作只處理一種（`utf-16-le` 不剝 BOM） |
| 註解宣稱「讓 tripwire 去 flag 空的 spec」 | 哨兵**沒有那個分支**，空 spec 貢獻 0 條規則且無人回報 |

守衛程式碼裡這種錯特別貴：**註解就是下一個讀的人用來取代「自己重推一遍」的東西**。
一句不實的註解會讓後面每一個維護者都相信某個情境已經被守住。

**正解**：寫下「X 會處理 Y」之前，先跑一次 Y。跑不了就寫「應該」並標記待驗，
不要用直述句。數字一律附當場跑過的指令——這條的成本遠低於事後更正四次。

## 相關資源

| 資源 | 相關性 |
|------|--------|
| ["GitHub Release — 操作手冊 (Playbook)"](github-release-playbook.md) | ⭐⭐ |
| ["測試注意事項 — 排錯手冊 (Testing Playbook)"](testing-playbook.md) | ⭐⭐ |
| ["Windows-MCP — Dev Container 操作手冊 (Playbook)"](windows-mcp-playbook.md) | ⭐⭐ |
