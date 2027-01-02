---
title: "Benchmark 操作手冊 (Benchmark Playbook)"
tags: [documentation, performance]
audience: [platform-engineer, sre]
verified-at: 2026-06-09
lang: zh
---
# Benchmark 操作手冊 (Benchmark Playbook)

> 怎麼跑 benchmark、怎麼讀 CI 的效能報告，以及目前手上有哪些數字、是在什麼條件下量的。
> **相關文件：** [benchmarks.md](../benchmarks.md)（對外的數據）· [Testing Playbook](testing-playbook.md)（K8s／測試排錯） · [Windows-MCP Playbook](windows-mcp-playbook.md)（docker exec 陷阱）

| 我要做什麼 | 跳到 |
|-----------|------|
| **跑 benchmark** | |
| 找要跑哪個指令 | [§指令總覽](#指令總覽) |
| 決定跑幾輪、怎麼報告 | [§方法論](#方法論) |
| 在 Dev Container 內跑，或從 Windows host 呼叫 | [§在 Dev Container 內執行](#在-dev-container-內執行) |
| 對叢集量資源、routing、Alertmanager、reload；還原失敗怎麼辦 | [§叢集 benchmark](#叢集-benchmark) |
| 量「改設定 → 收到通知」要多久 | [§端到端告警延遲](#端到端告警延遲) |
| 輸出被 log 淹沒、數字變成 0、量不到差異 | [§踩坑記錄](#踩坑記錄-lessons-learned) |
| **讀 CI 的結果** | |
| 哪支 workflow 在比什麼 | [§CI 效能比對總覽](#ci-效能比對總覽) |
| PR 被貼 `perf-regression`，或要重跑 | [§PR 效能比對](#pr-效能比對tier-1) |
| 合併後被開了一張效能退化票 | [§合併後的歸因](#合併後的歸因) |
| 讀夜跑的執行摘要 | [§夜跑成對量測](#夜跑成對量測) |
| 分辨是 benchmark 測試碼改了，還是程式變慢 | [§工作定義效應歸因](#工作定義效應歸因手動觸發) |
| 發版後看到效能比對的紅 X | [§發版後比對](#發版後比對tier-2) |
| **查既有數字** | |
| 1000／2000／5000 租戶的耗時、要不要 sharding | [§1000 租戶合成基線](#1000-租戶合成基線) |
| 頻繁 reload 時記憶體上漲是不是洩漏 | [§Memory characteristics](#memory-characteristics-under-reload-pressure-459) |
| 設定解析、規則評估、產生 fixture 的數量級 | [§Engineering Reference Benchmarks](#engineering-reference-benchmarks) |
| 量測方法的舊實驗與原始資料 | [§量測方法的實驗](#量測方法的實驗) |

---

## 指令總覽

| 指令 | 量什麼 | 需要 |
|---|---|---|
| `make benchmark ARGS="..."` | 跑著的叢集：資源、規則評估、routing、Alertmanager、reload | Kind 叢集、kubectl |
| `make go-bench` | threshold-exporter 全部 Go benchmark，每支 5 次 | Go |
| `make go-bench-clean` | 同上，輸出濾掉 log，存到 `BENCH_OUT_DIR`（預設 `components/threshold-exporter/app/_out`）；`COUNT` 改次數 | Go |
| `make benchmark-report` | 夜跑同一組 Go benchmark，寫 `.build/bench-baseline.txt` | Go |
| `make bench-interleave` | 冒煙檢查成對交錯的量測腳本能不能跑（兩側是同一份程式碼，不產生結論） | Go、`benchstat` |
| `make bench-history-analyze` | 整理近幾次夜跑的變異表 | `gh` |
| `make bench-e2e` / `make bench-e2e-aggregate` | 端到端告警延遲／只重算既有的單輪結果 | Docker |
| `make soak-readiness` / `make soak-readiness-smoke` | 持續 reload 下的記憶體與 goroutine（預設 4 小時／2 分鐘） | 跑著的 threshold-exporter |
| `make perf-datools-baseline` | da-tools 在支援規模（預設 2500 租戶）下的耗時 | Python、da-guard |

## 方法論

| 類型 | 工具一次給你什麼 | 要拿來比較時 |
|---|---|---|
| 叢集閒置狀態、under-load、Alertmanager | 一次快照 | 自己重跑 5 次以上取中位數；每次獨立執行，見 [§port-forward](#連續多輪-benchmark-port-forward-不穩定) |
| routing、reload | 內建 5 輪取中位數 | 直接用 |
| Go micro-bench | `-count=5` | 5 次以上，用 `benchstat` 比兩側 |
| pytest-benchmark | 自帶暖機與多輪統計 | 用它報的 median |

- 報中位數，並附上離散程度。單次數值不下結論。
- 絕對時間隨機器變。比兩個版本時，在同一台機器上交錯跑，不要拿兩天前另一台機器的數字來比（理由與實驗見 [ADR-502](../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) §證據）。
- `B/op`、`allocs/op` 在同一份輸入下幾乎不變，比 `ns/op` 可靠。

## 在 Dev Container 內執行

`scripts/benchmark.sh` 需要連得到叢集的 kubectl，在 Dev Container 內跑。從 Windows host 用一行 `docker exec bash -c "..."` 傳複雜指令，常被 PowerShell 的引號拆壞；改成寫一個腳本檔再執行：

```bash
# 1. 寫 repo 根目錄的 _run_bench.sh，內容：
#!/bin/bash
cd /workspaces/vibe-k8s-lab
exec > _bench_result.txt 2>&1
./scripts/benchmark.sh --routing-bench --json
echo "EXIT_CODE=$?"

# 2. 背景執行，完成後讀 _bench_result.txt
docker exec -d vibe-dev-container bash /workspaces/vibe-k8s-lab/_run_bench.sh

# 3. 清理
docker exec vibe-dev-container rm -f /workspaces/vibe-k8s-lab/_run_bench.sh /workspaces/vibe-k8s-lab/_bench_result.txt
```

- 呼叫端有逾時限制（例如 MCP 的 PowerShell）時一定要用 `docker exec -d`：under-load 光是固定等待就可能超過兩分鐘。
- 從 Windows host 經 WSL 呼叫時，前面加 `wsl`。
- Go micro-bench 不需要叢集，直接 `make go-bench-clean`，結果在 `bench.out.txt`。

---

## 叢集 benchmark

```bash
make benchmark                                          # 閒置狀態
make benchmark ARGS="--under-load --tenants 100"        # 注入合成租戶
make benchmark ARGS="--routing-bench --alertmanager-bench --reload-bench --json"
make benchmark ARGS="--scaling-curve"                   # 全部規則包、少 3 個、少 6 個時的評估時間
```

每一種模式開頭都會做同一組檢查：設定 kubeconfig、找 Prometheus pod、開 port-forward。所以沒有叢集時，連只算 routing 的模式也跑不起來。

`--tenants` 預設 100，上限 2000（超過會警告並降到 2000）。Kind 上 100 個租戶安全，1000 個以上可能撐爆節點記憶體。

⚠️ 會改動叢集的模式：`--under-load`（部署合成租戶再還原）、`--scaling-curve`（刪除規則 ConfigMap、重啟 Prometheus，再套回來）、`--reload-bench`（改 `alertmanager-config` 的 annotation）。只對開發叢集跑。

### Routing Bench 注意事項

- 量的是 `generate_alertmanager_routes.py --dry-run` 整個指令的耗時，含 Python 啟動；租戶數為 2、10、50 與 `--tenants` 的值，各 5 輪取中位數。
- 只看路由產生本身的耗時，用 [§pytest-benchmark](#pytest-benchmark-微觀基線) 那組；兩種數字分開報告。
- 合成租戶涵蓋 6 種 receiver、severity dedup 與部分租戶的 routing 覆寫，才接近實際的複雜度。
- 需要 da-guard、da-read，由腳本準備；準備不了就結束碼 2。

### Under-Load Bench 注意事項

流程：複製一份 `CONFDIR` → 加入 `synth-0000`、`synth-0001`… 各一個檔 → 切成 ConfigMap 切片並 `helm upgrade --wait` → 等每個合成租戶都有注入之後的 `user_threshold` 樣本（最多約 90 秒）→ 再等 35 秒（兩個 15 秒的抓取週期加餘裕）→ 採樣 → 還原。

- **`CONFDIR` 必須就是叢集正在跑的那棵樹**，也就是 `make component-deploy` 用的那一份。Deployment 掛的切片與 `CONFDIR` 切出來的不同，或 `CONFDIR` 已經有 `synth-*` 租戶，就拒跑（結束碼 1），叢集不動。
- `CONFDIR` 裡有絕對路徑的 symlink、指到樹外的 symlink、FIFO、socket 或裝置檔時拒跑（結束碼 2）。樹內的相對 symlink 可以。
- 需要 da-guard：`make benchmark` 預設用 `.build/da-guard`，沒有就先 `make da-guard-build`。
- 報表的 `reload_latency_s` 是「開始注入 → 全部合成租戶出現」，含切片與 helm rollout，不是 exporter 的熱重載時間。等不到時為 `null`，其他指標照樣輸出。
- **還原**：結束時自動部署回原切片、核對、刪掉只屬於注入的切片。失敗時保留 state 檔（權限 0600），重試：

  ```bash
  python3 scripts/ops/bench_synth_tenants.py cleanup --state-file <檔>
  ```

- **還原被拒（結束碼 1）**：Deployment 掛的既不是注入的也不是原本的切片，表示之後有人部署了別的設定。重試沒有用，依錯誤訊息列出的名稱手動刪掉注入的切片。
- **Ctrl-C 停在 `helm upgrade --wait` 中間**：release 會卡在 `pending-upgrade`。先 `helm rollback threshold-exporter -n monitoring`，再重跑還原。

### Alertmanager Bench 注意事項

- 閒置時沒有告警，通知延遲的 histogram 是空的。先用 `--under-load`，或 `make load-composite TENANT=<tenant>` 製造流量（結束後 `make load-cleanup`）。
- 通知延遲取 `alertmanager_notification_latency_seconds` 近 5 分鐘的 p99；另外報告近 5 分鐘收到的告警數、送出與失敗的通知數、被抑制的告警數、抑制規則數。

### Reload Bench 注意事項

- 每輪改 `alertmanager-config` 的 annotation、呼叫 `/-/reload`，再每 0.5 秒查一次 Alertmanager 的「最近一次成功重載時間」。所以結果的解析度約 0.5 秒。
- 只改 annotation 不會讓 config-reloader sidecar 動作（它看檔案內容），所以腳本自己呼叫 `/-/reload`。詳見 [Testing Playbook](testing-playbook.md) 的 sidecar 說明。
- 參考數字（2026-03，Kind）：`/-/reload` 本身約 0.3 ms。

---

## CI 效能比對總覽

| 時機 | Workflow | 比什麼 | 有退化時 |
|---|---|---|---|
| PR | `bench-gate-pr.yaml` | PR head 對 merge-base | PR 留言＋`perf-regression` label，不擋 merge |
| 只改 benchmark 測試碼的 PR | `bench-workload-record.yaml` | 同上 | 只記錄 |
| 手動，對指定 PR | `bench-on-demand.yaml` | PR head 對 merge-base | 回報在 PR 上 |
| 合併到 main 之後 | `bench-attrib-main.yaml` | 這個 commit 對上一個 | 開票 |
| 每夜 03:00 UTC | `bench-record.yaml` | main 對固定的參考版本 | 只寫執行摘要 |
| 手動診斷 | `bench-workload-effect.yaml` | 拆開 fixture 與實作的影響 | 只寫執行摘要 |
| 平台版本發布後 | `bench-gate-release.yaml` | 這版對前一個平台版本 | workflow 變紅，不擋發版 |

每次改動都低於 5%、累積起來很大的漂移，沒有逐夜的自動告警；發版後的比對會報告相對前一版 10% 以上的退化。累積預算還沒決定，見 [ADR-503](../adr/503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md) §尚未決定。

## PR 效能比對（Tier 1）

| 項目 | 值 |
|---|---|
| 觸發 | PR 開啟、推新 commit、重開、草稿轉 ready；草稿 PR 不跑 |
| 路徑 | threshold-exporter 的非測試 Go 檔（`components/threshold-exporter/app/**/*.go`）與其 `go.mod`／`go.sum`、量測腳本與對照測試、這支 workflow 自己。只改 `rule-packs/` 或文件不會跑 |
| 量法 | 同一台 runner 上兩側各自先編譯好，再交錯執行 6 輪，每輪每支 1 秒（`scripts/bench/bench_interleave.sh`） |
| 判定 | p < 0.01 **且** 變差 5% 以上（`scripts/tools/dx/bench_verdict.py`） |
| 指標 | 只看 `sec/op`、`B/op`、`allocs/op`。記憶體總量與 goroutine 數受 GC 時機影響，不列入 |
| 耗時 | 約 8–10 分鐘；需要第二輪時更久。逾時 35 分鐘 |
| 擋 merge？ | 不擋。只有量測本身失敗（編譯不過、輸出格式不對）時 job 會紅 |

**只有 `sec/op` 被標出來時，會再獨立量一輪**，兩輪都標到的才算退化；沒重現的只列在執行摘要。`B/op`、`allocs/op` 被標到就算數。

**對照測試**（`scripts/bench/bench-canary/`）不含任何產品程式碼，同一份執行檔跑進兩側，它若有差異就是機器在飄：

- `BenchmarkControlCanaryCPU` 決定這次量測算不算數：顯著漂移 4% 以上、沒有讀數，或兩側 CPU 型號不同，就判為 INCONCLUSIVE（無法判定），這次的退化也不採計。
- `BenchmarkControlCanarySleep` 只供參考，不參與判定：漂移 3–4% 只有約 30–40 微秒，正常的 runner 就會抖動這麼多。

改量測腳本時要保住三件事：先編譯再量（邊編譯邊量會讓 CPU 降頻）；交錯迴圈裡不要清檔案系統快取（會固定讓其中一側變慢）；輪數不低於 5（4 輪的樣本再怎麼差也到不了 p < 0.01）。

### 讀執行摘要

| 標題 | 意思 |
|---|---|
| `✅ Bench — no statistically significant regression` | 沒有退化 |
| `❌ Bench — REGRESSION DETECTED` | 有退化，看 `Regressions flagged` 一節 |
| `⚠️ Bench — INCONCLUSIVE (runner drift, re-run)` | 機器不穩，這次不算，重跑 |
| `💥 Bench — no verdict produced` | 量測沒跑完，看 job log |

標題下面另有：已接受的退化、超出宣告上限的、第二輪沒重現的 `sec/op`，以及完整的 benchstat 輸出。

### Regression 處理

1. **真的變慢了**：改程式，重新 push。下一次不再標出時 label 會自動移除。
2. **懷疑是雜訊**：在 Actions 頁面 Re-run，或手動觸發（草稿 PR 也可以，需要寫入權限）：

   ```bash
   gh workflow run bench-on-demand.yaml -f pr_number=<N>
   ```

   不要用空 commit 或關掉重開 PR 來重跑。重跑後仍標出，就當成真的退化處理。
3. **刻意付出的成本**：在**同一個 PR** 的 `.github/bench-accepted.toml` 加一筆紀錄（benchmark 完整名稱、指標、上限、理由），規則見 [ADR-503](../adr/503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md)。只寫在 PR 說明裡，合併後照樣會被開票。

從 fork 開的 PR 沒有寫入權限，不會有留言與 label，結果只在執行摘要與 `::warning::`。

### 常見狀況

| 症狀 | 原因與處理 |
|---|---|
| INCONCLUSIVE | 機器在量測中變快或變慢；重跑。連續多次才需要查 |
| `Control canary absent` | 對照測試沒有輸出；重跑，仍發生就查量測腳本的編譯 log |
| workflow 沒有出現 | 改動沒碰到上表的路徑，或 PR 還是草稿 |

## 合併後的歸因

`bench-attrib-main.yaml` 在 main 收到 push 時，拿這次 push 的最後一個 commit 對它的上一個 commit 量一次，路徑與判定同 PR。

- 有退化就為那個 commit 開一張 `perf-regression` 票。只有**同一個 commit** 重跑後不再退化，才會自動關票；修好之後要自己關。
- INCONCLUSIVE 不開票。
- 刻意的成本若當初沒寫進接受帳本，在後續 PR 補紀錄，合併後把連結貼到票上並手動關票。

## 夜跑成對量測

`bench-record.yaml` 每夜在同一台 runner 上，交錯量 main 與固定的參考版本，輸出每支 benchmark 的比值。為什麼這樣量、門檻與三態怎麼定，見 [ADR-502](../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md)；這裡只寫怎麼用。

- **參考版本**寫在 `.github/bench-reference.yaml`，換版要開 PR。換版會讓已知的退化看起來像修好了，所以少換；換版不得關閉還沒結案的效能票（ADR-502 §待決 1）。
- **產出**（保留 90 天）：`bench-paired.json` 是比值、`B/op`／`allocs/op` 兩側中位數、測試碼差異；`bench-baseline.txt` 是 main 那一側的原始輸出，發版時由 `release.yaml` 附成 `bench-baseline-v<版號>.txt`。
- **參考版本建不起來**時，當夜比值記為無法評估並留 `::error::`，`bench-baseline.txt` 照常產出，job 不紅。
- 排程的夜跑失敗時，會開或更新一張追蹤票。

### 讀配對判定

執行摘要由 `scripts/tools/dx/paired_trend_watch.py` 產生：同一支 benchmark 連續 3 個計數的夜都比參考版本慢超過 10%，才算發現（[ADR-502](../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) §待決 5）。它不開票。

| 判定 | 意思 |
|---|---|
| `FINDINGS` | 至少一支達到上面的條件 |
| `CLEAR` | 判得出來，而且沒有一支達到。單夜超標的仍列在 `Over the threshold, but not sustained` |
| `INCONCLUSIVE` | 沒有任何一支湊得出連續 3 夜的讀數。不是「沒事」 |

讀的時候注意：

- **先看 `Nights` 表**有幾夜計數。同一天跑多次算同一夜；幾次結果跨在門檻兩側時，那一夜對那支測試不計。
- **`Benchmarks the rule could NOT judge`** 列的是沒有答案的，不是乾淨的。
- **`Work-definition transitions`** 標出測試碼改變或換了參考版本的夜；跨過它的比值不能當同一條序列讀。
- **同一支忽快忽慢時，先對 `bench-paired.json` 的 `cpu`**：比值會隨 CPU 型號移動，差幾個百分點不一定是程式碼。
- **`Counterfactuals`** 列出換別的門檻會得到什麼。標 `n/a` 的列是答不出來，不是 0。
- **`canary (gating)` 欄**是 CPU 那支對照測試，正負號表示那一夜偏慢或偏快；偏離超過 1.0% 時那一夜不計數。它乾淨只表示量測沒壞，不代表每支 benchmark 當夜都穩。`canary (info)` 欄是 Sleep 那支，只供參考。
- **已接受的成本照樣會列出**，接受帳本不套用在這裡。
- 今晚的數字要到下一夜的摘要才會出現。

本機重播封存的六夜，不需要網路：

```bash
python3 scripts/tools/dx/paired_trend_watch.py --dataset docs/internal/audit-reports/bench-paired-2026-08
```

拿最近 14 次夜跑來算：把 `--dataset ...` 換成 `--from-gh --limit 14`。

### 工作定義效應歸因（手動觸發）

參考版本固定幾週到幾個月，main 的 benchmark 測試碼會繼續改。測試多做了事，比值也會上升，看起來和程式變慢一樣。`bench-workload-effect.yaml` 用三棵樹拆開兩者：

| 樹 | 實作 | 測試碼 |
|---|---|---|
| `R` | 參考版本 | 參考版本 |
| `W` | 參考版本 | main |
| `M` | main | main |

- `W/R`：只有測試碼不同，估計測試碼改動的影響。
- `M/W`：只有實作不同，估計程式變慢多少。
- 兩者相乘等於夜跑的比值 `M/R`。

例如夜跑報 +8%：`W/R` 也是 +8% 就是測試碼改了；`W/R` 接近 0 而 `M/W` 是 +8%，就是程式真的變慢。

```bash
gh workflow run bench-workload-effect.yaml \
  -f bench_re='MergePartialConfigs_1000' \
  -f reference_sha=<階梯出現之前的 main commit，40 碼>
```

- **`bench_re` 要寫得窄。** 它是沒有錨定的正則，`.` 會選到全部。workflow 先印出選到幾支與預估時間（每支約 2 分鐘），超過 100 分鐘就拒跑；留空或一支都沒選到也拒跑。
- **`reference_sha` 通常要填。** 留空用夜跑的參考版本，但 main 的測試碼一旦用到參考版本沒有的 API 就編譯不過。必須是 main 已包含的 commit。
- **錯誤落在 `*bench_test.go`**：換較新的 `reference_sha`。**只落在輔助檔**：才調整 `overlay_helpers`。
- **怎麼都編不過**：那段期間測試碼和 API 一起改了，兩種影響拆不開，改看那支 PR 自己的效能比對。
- **先看對照**：`BenchmarkControlCanary*` 應接近 1.000，不是就整次作廢。用夜跑的參考版本時，`(W/R) × (M/W)` 應接近當夜的比值。
- 這是估計，不是證明：摘要會寫明測試碼疊過去之後能不能獨立編譯，沒疊到的測試檔完整清單在 artifact。

這支 workflow 不開票、不影響夜跑。

### 只改 benchmark 測試碼的 PR

`bench-gate-pr.yaml` 不看 `*_test.go`，所以只改測試碼的 PR 由 `bench-workload-record.yaml` 量。產品碼沒動，量到的差異就是測試碼造成的。它只記錄，不留言、不貼 label；PR 同時改了會觸發 `bench-gate-pr.yaml` 的檔案時，它自己跳過。

## 發版後比對（Tier 2）

| 項目 | 值 |
|---|---|
| Workflow | `bench-gate-release.yaml` |
| 觸發 | 發布平台版本（`v*` tag）的 Release；其他元件的 tag 不跑。也可手動觸發 |
| 比對 | 這版對前一個 `v*` tag，兩邊都在同一台 runner 上重新量，先量舊版再量新版 |
| 判定 | p < 0.05 **且** 變差 10% 以上；指標同 PR |
| 結果 | 寫在執行摘要。有退化或無法判定時 workflow 是紅的 |

**紅 X 不代表 Release 有問題。** Release 已經發布，擋不住；刻意變紅是因為 GitHub 只在失敗時寄信，綠燈沒有人會點開。收到後看執行摘要，三選一：在 release notes 說明取捨、開票給下一版處理、嚴重時發 hotfix。

門檻比 PR 寬，是因為兩個版本之間隔了很多改動與相依升級，用 5% 會標出一堆沒人在意的差異。

想在發版前先看：

```bash
gh workflow run bench-gate-release.yaml --ref main \
  -f prior_ref=<上一版的 v* tag> \
  -f current_ref=$(git rev-parse main)
```

兩個輸入都可以留空：`prior_ref` 自動找最近的 `v*` tag，`current_ref` 用觸發時的 HEAD。

---

## 踩坑記錄 (Lessons Learned)

### Go benchmark log 噪音致 output 爆量

載入設定的函式每次都寫 log，benchmark 跑幾千次，結果行就被淹沒（量過一次 `FullDirLoad` 系列，輸出約 732 KB）。兩層防護：

1. **用 `make go-bench-clean`。** `scripts/bench/bench_wrapper.sh` 以 `-json` 執行，再只留下結果行。
2. **寫新 benchmark 時呼叫 `silenceLogs(b)`**，放在準備資料的那次載入**之前**，不只是 `b.ResetTimer()` 之前。

| 產出檔 | 內容 |
|---|---|
| `bench.out.txt` | 結果行、環境資訊、PASS／FAIL |
| `bench.raw.jsonl` | 完整輸出。要看 log 找這裡，包括寫到 stderr 的 |
| `bench.err.log` | 正常執行時是空的 |

編譯失敗時錯誤訊息印在哪裡、結束碼代表什麼，看 `bench_wrapper.sh` 檔頭。

### 連續多輪 benchmark port-forward 不穩定

2026-03 用迴圈連跑 5 輪 `benchmark.sh --under-load`，第 3 輪起 Prometheus 的數字全是 0，當時判斷是前一輪的 port-forward 還沒放開埠號。每輪之間 `sleep 30`；看到整排 0 就丟掉那一輪重跑，不要拿去算中位數。

### 量 blast radius 要改租戶沒有覆寫的鍵

改 `_defaults.yaml` 裡每個租戶都覆寫了的鍵，合併結果不變，受影響租戶數是 0，等於沒量到東西。`BenchmarkBlastRadius_*` 改的是 `region_alert_schedule`，合成租戶都沒有覆寫它。正式環境看 `da_config_blast_radius_tenants_affected`：`effect="applied"` 是真的受影響，`shadowed` 是被租戶覆寫擋掉，`cosmetic` 是只改了註解或排版。

### 同名的 `_NoChange` 量的是不同情況

檔案剛寫入 2 秒內，掃描不信任 mtime，會整份重讀；超過才走只看 mtime 的快速路徑。benchmark 各自固定在其中一種：

| Benchmark | 固定在 |
|---|---|
| `DiffAndReload_Hierarchical_{1000,2000,5000}_NoChange`、`..._1000_NoChange_Warm` | 快速路徑 |
| `DiffAndReload_Hierarchical_1000_NoChange_Reread` | 整份重讀 |
| `IncrementalLoad_1000_NoChange`、`..._OneFileChanged` | 整份重讀 |
| `IncrementalLoad_1000_NoChange_MtimeGuard` | 快速路徑 |

另外，`IncrementalLoad_*_NoChange` 量的是一次輪詢（沒變就不 reload，正式環境平常跑的就是這個），`DiffAndReload_*_NoChange` 量的是一次完整 reload。兩者不能互比。

---

<!-- 下一個標題被 docs/benchmarks.md（中英）以錨點連結；改名要一起改。 -->
## 1000 租戶合成基線

> **這是合成資料的量測，不是 SLO 承諾，不能寫進合約。** 還沒有用客戶資料校準過。文件引用時註明「合成資料基線」；對外的說法以 [`docs/benchmarks.md`](../benchmarks.md) 為準，超過 5000 租戶的數字沒有實測，不要用線性外推代替。
>
> **量測條件**：2026-04-25 併入的那次量測，v2.8.0 開發中的程式碼；Dev Container（Ubuntu 22.04.5、Intel Core 7 240H、Go 1.26），每支跑 3 次。8 個 domain × 6 個 region × 3 個環境共 144 個目錄，四層 `_defaults.yaml`。
>
> **之後的變化**：掃描函式已換成 `scanDirTree`，冷掃描多做了租戶宣告的解析，下表的掃描數字不能直接和現在的 `BenchmarkScanDirTree_*` 比。reload 現在也比下表快很多（2026-12-26 夜跑同機比對：內容沒變的 reload，耗時約為 exporter v2.9.0 的九分之一）。同一份程式碼重跑，時間差過 20–50%。要判斷有沒有退化，用 CI 的同機比對，不要拿這張表比。

### 1000 租戶延遲

| 操作 | Min ms | Median ms | Max ms |
|---|---:|---:|---:|
| 掃描（走訪＋雜湊） | 32.3 | **32.4** | 35.1 |
| 冷啟動全量載入 | 143.0 | **146.0** | 147.0 |
| 一次 reload，內容沒變 | 186.4 | **189.4** | 215.8 |
| 一次 reload，改 1 個租戶檔 | 201.5 | **203.0** | 224.6 |
| 一次 reload，改 1 個 region 的 `_defaults.yaml`（影響 21 個租戶） | 195.8 | **212.0** | 214.3 |

三種 reload 時間相近，因為每次 reload 都會重建整份合併設定，逐租戶比對只佔很小一部分。正式環境的輪詢若沒發現變更，只掃描、不 reload。

### Scaling Characterization 1000 / 2000 / 5000（3-run median ms）

這是另一次執行，1000 租戶的數字比上表高，只用來看比例。

| 操作 | 1000 | 2000 | 5000 | 1000→5000 |
|---|---:|---:|---:|---:|
| 掃描 | 51 | 105 | 273 | 5.35× |
| 冷啟動全量載入 | 237 | 570 | 1097 | 4.63× |
| 改 1 個 region 的 `_defaults.yaml` | 266 | 535 | 1308 | 4.92× |
| 上一列影響的租戶數 | 21 | 42 | 105 | 5.0× |

5 倍租戶，時間 4.6–5.4 倍，接近線性，沒有平方級的劣化。

#### Sharding 決策建議（empirical, not extrapolated）

- **≤ 2000 租戶**：不需要 sharding。
- **2000–5000 租戶**：可以跑，上表每次 reload 約 0.5–1.3 秒；大量變更不要擠在同一時間。
- **5000–10000 租戶**：沒有實測。照上表線性推估，每次 reload 約 2–3 秒。能接受就維持單一實例，否則拆成 2–4 棵獨立的 `conf.d/`，各由一組 exporter 掃描。
- **> 10000 租戶**：建議 sharding。

不要把 10000 租戶的推估當成實測，也不要寫進合約。

目前程式的容量 benchmark（`BenchmarkCapacity_*`）以 2500 租戶為目標規模。

### Resource Baseline

| 指標 | 1000 租戶 | 備註 |
|---|---|---|
| GC 後的 heap | **0.46–0.50 MB** | 強制 GC 兩次後 |
| Go runtime 向 OS 取得的記憶體（`Sys`） | **18–20 MB** | 2000 租戶 29 MB、5000 租戶 42 MB |
| Goroutine | **2** | 2000、5000 租戶也是 2 |
| 每次 reload 的配置次數 | 約 1,000,000 | 主要是 YAML 解析 |
| 每次掃描的配置次數 | 約 172,000 | 2000 租戶 338,000、5000 租戶 834,000 |

這是 benchmark 行程的數字，沒有 HTTP 服務，不能拿來設容器上限。容器要看下表。

### 容器記憶體與 CPU

2026-12-27，程式直接放進有記憶體與 CPU 上限的 cgroup 跑約 60 秒，參數照 chart（含 `-config-decode-dir`）。每個租戶一個檔、20 個鍵、送出 36 條 `user_threshold`；除非另外註明，每 10 秒用 gzip 抓一次 `/metrics`。

| 租戶 | 同時抓取數 | 記憶體上限 | `GOMEMLIMIT` | CPU | 結果 | 峰值 | 最慢抓取 |
|---|---|---|---|---|---|---|---|
| 500 | 2 | 128Mi | 未設 | 200m | 正常 | 76 MiB | 1.7 s |
| 1000 | 1 | 128Mi | 未設 | 200m | 正常 | 80 MiB | 2.0 s |
| 1000 | 2 | 128Mi | 未設 | 200m | **OOMKilled**（未壓縮、每次抓完隔 5 秒） | 128 MiB | — |
| 1000 | 2 | 256Mi | 192MiB | 200m | 正常 | 143 MiB | 4.0 s |
| 1000 | 2 | 256Mi | 192MiB | 200m | 正常（未壓縮、每次抓完隔 5 秒） | 154 MiB | 3.0 s |
| 2500 | 2 | 256Mi | 192MiB | 200m | 沒被終止，但**每次抓取都超過 30 秒**（未壓縮、每次抓完隔 5 秒） | 213 MiB | — |
| 2500 | 2 | 512Mi | 384MiB | 500m | 正常 | 349 MiB | 3.9 s |
| 5000 | 2 | 1Gi | 768MiB | 1000m | 正常 | 666 MiB | 4.4 s |
| 5000 | 1 | 1Gi | 768MiB | 1000m | 正常 | 416 MiB | 1.8 s |
| 5000 | 1 | 1Gi | 192MiB | 1000m | 正常，但抓取慢一倍 | 254 MiB | 3.7 s |
| 10000 | 2 | 2Gi | 1536MiB | 2000m | 正常 | 1427 MiB | 4.7 s |

給使用者的建議表在 [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.md#要給多少記憶體與-cpu)，改這裡時一起改。

### 重跑本 baseline 指令

```bash
# 在 Dev Container 內
cd /workspaces/vibe-k8s-lab/components/threshold-exporter/app
BENCH_OUT_DIR=/tmp/bench_out bash /workspaces/vibe-k8s-lab/scripts/bench/bench_wrapper.sh \
  -run='^$' \
  -bench='BenchmarkFullDirLoad_Hierarchical_1000|BenchmarkDiffAndReload_Hierarchical_1000_NoChange|BenchmarkDiffAndReload_Hierarchical_1000_OneTenantChanged|BenchmarkScanDirTree_Hierarchical_1000_Cold|BenchmarkBlastRadius_DefaultsChange_Hierarchical_1000' \
  -benchmem -count=3 -timeout=15m .
cat /tmp/bench_out/bench.out.txt
```

2000／5000 租戶：把名稱裡的 `1000` 換掉（`OneTenantChanged` 只有 1000）。

---

## Memory characteristics under reload pressure (#459)

**結論**：持續頻繁 reload 時，`go_memstats_sys_bytes` 與 `go_memstats_heap_idle_bytes` 會上升，但 `go_memstats_heap_objects` 持平。這是 Go runtime 暫時不把記憶體還給 OS，不是洩漏，預設不用處理。容器大小看上面的[容器記憶體與 CPU](#容器記憶體與-cpu)。

### 量測數據

2026-05-12，1000 租戶，60 分鐘，每 15 秒改一次設定，`GOGC=100`（預設）：

| Metric | First | Last | Drift | Verdict |
|---|---|---|---|---|
| `go_goroutines` | 10 | 9 | −10.0% | ✅ 無 goroutine leak |
| `go_memstats_sys_bytes` | 35.0 MiB | 39.3 MiB | +12.4% | 🟡 creep |
| `go_memstats_heap_inuse_bytes` | 15.7 MiB | 13.5 MiB | −13.7% | ✅ |
| `go_memstats_heap_idle_bytes` | 11.5 MiB | 17.4 MiB | **+52.0%** | ❌ high-water creep |
| `go_memstats_heap_objects` | 192404 | 187351 | −2.6% | ✅ 無 live-object leak |

同樣條件改成 `GOGC=20`：`sys_bytes` +1.7%、`heap_idle` +0.1%。讓 GC 積極一點，上漲就消失，所以是 GC 的步調，不是洩漏。`GOGC=20` 只是診斷用，不是建議值，也不要改預設的 `GOGC`。

要用 1000 租戶等級的資料量。2 個租戶的資料看不到這個現象。

### 可以調的設定

| 設定 | 作用 | 預設 | 什麼時候用 |
|---|---|---|---|
| `GOMEMLIMIT`（Helm `exporter.goMemLimit`） | heap 的軟上限；接近時 GC 變積極並提早歸還記憶體 | chart 取 `resources.limits.memory` 的 75% | 平常不用動；調記憶體上限時會跟著變 |
| `-free-os-mem-after-reload`（Helm `exporter.freeOsMemAfterReload`） | 每次 reload 後強制 GC 並歸還記憶體 | 關 | 上一項不夠，而且 reload 不頻繁 |
| `-reload-interval` 調大 | 減少輪詢與 reload 次數 | 30s | 依設定變更的頻率決定；不改 chart 預設 |

看效果：

- `go_memstats_heap_released_bytes` 上升，表示記憶體真的還給 OS。
- `da_config_free_os_memory_total` 每次強制歸還加 1；是 0 表示第二項沒開。

### 重跑 soak

先啟動 threshold-exporter 並指向要用的 `conf.d`。harness 會改那棵樹裡的檔案來觸發 reload，用複本，不要指到 repo 裡的樹。

```bash
# 4 小時、每 60 秒改一次；自動建 da-guard，報告在 .build/v2.8.0-soak/soak-report.md
CONFIG_DIR=<conf.d 複本> TARGET_URL=http://localhost:8080 make soak-readiness

# 自訂條件（要先設 DA_GUARD_BINARY，或 PATH 上有 da-guard）
python3 scripts/tools/dx/run_chaos_soak.py --target-url http://localhost:8080 \
    --config-dir <conf.d 複本> --duration-min 60 \
    --reload-interval-sec 15 --metrics-poll-sec 30 \
    --output-dir .build/soak/baseline-15s
python3 scripts/tools/dx/render_soak_diff.py --input-dir .build/soak/baseline-15s
```

報告以頭尾差距判定：+5% 以上 WARN、+20% 以上 FAIL。`heap_idle` 或 `sys_bytes` 亮起來而 `heap_objects` 持平，就是上面說的現象。比較不同設定時，改 exporter 的啟動參數（例如 `GOMEMLIMIT=50MiB`），harness 指令不變，各用一個 `--output-dir`。

---

<!-- 下一個標題被 docs/benchmarks.md（中英）與 tests/e2e-bench/README.md 以錨點連結；改名要一起改。 -->
## 端到端告警延遲

量「改了 `conf.d` → 收到通知」要多久。用 docker compose 起 threshold-exporter、Prometheus、Alertmanager 與一個收 webhook 的服務，driver 逐輪改設定、推指標、等通知。手動起 stack、在 Windows 上跑、改 harness 時要守的限制，見 [harness 的 README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/e2e-bench/README.md)。

### 五個時間點

| 時間點 | 是什麼 | 到這裡的區段 |
|---|---|---|
| T0 | driver 寫入租戶設定 | — |
| T1 | exporter 完成掃描（`da_config_last_scan_complete_unixtime_seconds`） | A：等輪詢＋掃描 |
| T2 | exporter 完成 reload（`da_config_last_reload_complete_unixtime_seconds`） | B：reload |
| T3 | Prometheus 告警的 `activeAt` | C：抓取＋規則評估 |
| T4 | 收到 webhook | D：Alertmanager 送出 |

端到端延遲是 T4 − T0。讀分段數字時注意：

- T1、T2 的指標只到整秒，A 與 B 的解析度就是 1 秒。
- 恢復階段不改設定，沒有 A 與 B，C 從 T0 起算。恢復的 T3 是用 T4 往前推 50 ms 估的，所以恢復的 D 固定約 50 ms，沒有意義。
- harness 用 5 秒輪詢、5 秒抓取與評估、Alertmanager 不等待，不是正式環境的預設值。

T1、T2 的指標在正式環境也有用：只有成功時才更新，所以 `time() - da_config_last_scan_complete_unixtime_seconds` 就是「多久沒有成功掃描」。掃描失敗由 `ConfigScanFailing` 告警，重載失敗由 `ConfigReloadFailing` 告警（看 `da_config_last_reload_successful`）。

### 執行

```bash
make bench-e2e                                     # synthetic-v2、1000 租戶、30 輪
COUNT=10 FIXTURE_TENANT_COUNT=500 make bench-e2e   # 改輪數與租戶數
make bench-e2e-aggregate                           # 只重算 bench-results/ 裡的單輪結果
```

| 變數 | 預設 | 說明 |
|---|---|---|
| `E2E_FIXTURE_KIND` | `synthetic-v2` | `synthetic-v1`（平均分布）、`synthetic-v2`（少數租戶佔多數設定，較接近實際）、`customer-anon` |
| `FIXTURE_TENANT_COUNT` | 1000 | 只在還沒有這種 fixture 時用來產生。換租戶數前先刪掉 `tests/e2e-bench/fixture/<kind>/conf.d` |
| `COUNT`、`SEED` | 30、42 | 輪數（另加 1 輪暖機，不計入）、亂數種子 |
| `BASELINE_GLOB`、`GATE_THRESHOLD_PCT` | 空、30 | 校準用，見下節 |

⚠️ 換 fixture 種類或減少輪數時，先清掉 `tests/e2e-bench/bench-results/per-run-*.json`。留下的舊檔會被一起算進去，種類混用也只印警告。

CI 上由 `bench-e2e-record.yaml` 執行：只在 main，每月 2 日自動跑一次，也可以手動觸發。結果 artifact 保留 90 天，排程失敗時會開票。

```bash
gh workflow run bench-e2e-record.yaml -f fixture_kind=synthetic-v2 -f count=30 -f fixture_tenant_count=5000
```

### 暖機檢查失敗（SMOKE FAIL）

暖機那輪跑完，任何一個必要的時間點沒量到，driver 就以結束碼 2 停止，不跑剩下的輪數。訊息會指出是哪一個：

| 訊息 | 先查什麼 |
|---|---|
| `fire.T1` | exporter 沒有完成新的掃描 |
| `fire.T2` | 掃描了但沒 reload，通常是設定內容和之前相同 |
| `fire.T3` | 告警沒觸發：`_defaults.yaml` 有沒有 `bench_trigger`、規則的 label 對不對 |
| `fire.T4` | Alertmanager 沒送出：看路由設定 |
| `resolve.T3`、`resolve.T4` | 沒收到恢復通知（兩者會一起出現）：先查 `send_resolved`，再查抑制規則 |

- 服務在 60 秒內沒起來時，訊息是 `upstream ... not ready`，不是上表。
- exporter 的 log 先找 `skip unparseable` 與 `config keys no row of this exporter reads`。
- 腳本收掉容器之前，會把每個服務的 log 存到 `tests/e2e-bench/bench-results/<服務名>.log`，成功與失敗都存。暖機那輪缺錨點時 driver 會提早結束；要跑完全部輪次，設 `NO_SMOKE_ABORT=1`。

### 讀輸出

結果是 `tests/e2e-bench/bench-results/e2e-<時間>-<種類>.json`：`fire` 與 `resolve` 各有 `e2e_ms`（p50／p95／p99 與信賴區間）和 `stage_ms`（A–D）。`stage_c_note` 是 `absorbed_into_AB` 時，表示 C 被 A、B 蓋過，不是抓取不花時間。

`gate_status` 說明有沒有用客戶資料校準：

| 種類 | 狀態 | 意思 |
|---|---|---|
| 合成資料 | 一律 `pending` | 還沒和客戶資料比過 |
| `customer-anon` | `pending` | 沒給基準，或找不到基準檔 |
| `customer-anon` | `passed` / `failed` | P95 與合成資料的差距在／不在 ±30% 內 |

### 用客戶資料校準

目前沒有客戶資料，對外文件的數字都沒校準過。拿到匿名樣本後：

1. 解到 `tests/e2e-bench/fixture/customer-anon/conf.d/`（已列入 `.gitignore`，不可 commit），規則見該目錄的 README。
2. 先跑一次 `make bench-e2e`，產生合成資料的結果。
3. 刪掉 `bench-results/per-run-*.json`，再跑客戶資料：

   ```bash
   BASELINE_GLOB='bench-results/e2e-*-synthetic-v2.json' \
       E2E_FIXTURE_KIND=customer-anon make bench-e2e
   ```

   `BASELINE_GLOB` 相對於 `tests/e2e-bench/`，不是 repo 根目錄。寫錯時找不到基準，狀態停在 `pending`。
4. `passed`：在 benchmarks.md §2 註明「告警觸發的 P95 已校準」；這個比對不看解除與其他百分位。`failed`：修正合成資料的分布後重量，並檢查對外文件引用的數字。

### 更新對外文件的數字

[benchmarks.md](../benchmarks.md) §1.3（夜跑的設定載入時間）與 §2（端到端）的表格，由 [`latency-bench.json`](../assets/latency-bench.json) 產生，不要手改。CI 的 artifact 只留 90 天，要引用的結果存進這個檔。

1. 下載 `bench-record.yaml` 最近幾晚的 `bench-baseline.txt`，以及 `bench-e2e-record.yaml` 在 1000 與 5000 租戶各一次的 `e2e-*.json`。
2. 記錄並重畫表格。端到端的結果檔沒有寫租戶數，要自己帶對：

   ```bash
   python3 scripts/ops/bench_latency.py record \
       --nightly <run>:<日期>:<bench-baseline.txt> --nightly … \
       --e2e 1000:<run>:<e2e-*.json> --e2e 5000:<run>:<e2e-*.json>
   ```

3. 對照頁面上的說明還成不成立。只想重畫表格用 `make bench-latency-docs`。

每次都整份重寫，所以要一次帶齊所有要引用的結果。檔案裡另有觸發階段 P95 的分段（`fire_stage_p95`）；分段各自取 P95，加起來不等於端到端的 P95。端到端的時間主要是等 5 秒的間隔，不是 exporter 的掃描時間。

### 產生 fixture

`make bench-e2e` 會自動產生。要單獨產生：

```bash
python3 scripts/tools/dx/generate_tenant_fixture.py \
    --layout synthetic-v2 --count 1000 --with-defaults --seed 42 \
    --extra-defaults bench_trigger=50 --output <空目錄>
```

`--layout` 另有 `flat` 與 `hierarchical`。輸出目錄不是空的會拒絕；需要 da-guard。

---

## Engineering Reference Benchmarks

給維護者查數量級用，不對外引用。都是歷史量測，沒有隨版本重量；要判斷退化請用 CI 的同機比對。

### Go Micro-Bench — `Resolve` 系列（threshold-exporter 設定解析）

Intel Core 7 240H，`-count=5` 取中位數。數字自 2026-03 起沿用：

| Benchmark | ns/op (median) | B/op | allocs/op |
|---|---:|---:|---:|
| `Resolve_10Tenants_Scalar` | 19,590 | 26,488 | 61 |
| `Resolve_100Tenants_Scalar` | 163,839 | 202,777 | 520 |
| `Resolve_1000Tenants_Scalar` | 4,076,536 | 3,848,575 | 5,039 |
| `ResolveAt_10Tenants_Mixed` | 71,536 | 40,032 | 271 |
| `ResolveAt_100Tenants_Mixed` | 927,426 | 461,872 | 2,621 |
| `ResolveAt_1000Tenants_Mixed` | 10,274,749 | 5,244,817 | 26,054 |
| `ResolveAt_NightWindow_1000Tenants` | 8,438,156 | 5,220,583 | 25,055 |
| `ResolveSilentModes_1000` | 156,172 | 187,218 | 10 |

租戶數增加，耗時大致等比例增加；1000 租戶含排程閾值約 10 ms。

這是 exporter 的設定解析，隨租戶數成長。Prometheus 的規則評估成本是另一件事，見下一節。

### 規則評估成本（`make bench-rule-scale`）

在本機起真正的 Prometheus 與 threshold-exporter，用有監控資料的合成租戶量規則評估時間、CPU 與記憶體。不需要叢集，需要 `prometheus`（或設 `PROMETHEUS_BINARY`）、`alertmanager`（或設 `ALERTMANAGER_BINARY`）與 `promtool`。

資料庫全部停機的情境會再起一個真正的 Alertmanager，設定由路由產生器產生，每個租戶一個 webhook。結果檔多記兩個數字：`firing_alerts`（同時觸發的告警數）與 `alertmanager_peak_rss_mib`（Alertmanager 的記憶體峰值，沒有設上限）。後者只拿來和上一次的結果比，不能當容器上限：這裡的收件端每次通知後就斷線，Alertmanager 也沒有 CPU 上限，同樣 500 租戶量到 153 MiB，放進容器、收件端保持連線時是 183 MiB。容器上限看 [benchmarks.md](../benchmarks.md) §3。

結果只存在 [`rule-scale-bench.json`](../assets/rule-scale-bench.json)，[benchmarks.md §1.1](../benchmarks.md#11-平台規則規則數固定評估時間隨租戶數增加) 的表格由它產生，不要手改。只想重畫表格用 `python3 scripts/ops/bench_rule_scale.py render`。

一輪約 8.5～10.5 小時（看幾點開始），預設 3 輪約 30 小時；只跑一輪用 `ARGS="--repeat 1"`。時間花在三件事：

- **先等 1 小時**：有些規則要讀過去 1 小時的資料，窗口沒滿，評估時間會偏低。1,000 租戶實測，10 分鐘時比穩定後低約 22%。
- **再取樣 30 分鐘**：Prometheus 把所有序列的資料區塊同時換新，15 秒抓一次時每 30 分鐘換一輪。換之前評估時間一路上升，換完下降；1,000 租戶滿 1 小時後，任取 2 分鐘的結果在 3.2 到 4.6 秒之間。取滿一輪才是平均的成本。
- **挑時間開始**：要先過了 UTC 偶數整點，才會固定 30 分鐘一輪；在那之前，一輪的長度看幾點啟動，5 到 57 分鐘都有。所以每組情境會等到整點落在暖機期間才啟動。

100 租戶以下與 500 租戶的情境用的 CPU 很少，所以一起跑；大的情境各自單獨跑。

量測期間不要讓機器跑別的重工作。工具遇到規則評估失敗、漏評估、健康租戶有告警觸發，或全部停機時有租戶沒觸發「整組停機」告警、沒收到通知，都會中止，不寫結果。至少用 4 顆 CPU：只給 2 顆時，2,500 租戶全部停機的情境會因為漏評估而中止。

### Synthetic Fixture Generation 速率對照

平面與分層的產生速度與大小相近：1000 租戶的平面樹 0.116 秒、724 KB，分層樹 0.133 秒、727 KB（`--seed 42`，2026-05 前量測）。產生器之後多寫了根層 `_defaults.yaml` 與較多內容，現在的檔案會比較大。用法見[§產生 fixture](#產生-fixture)。

### pytest-benchmark 微觀基線

```bash
python3 -m pytest tests/ops/test_benchmark.py --benchmark-only
```

不要加 `-n`，平行執行時量測會被停用。量級（2026-03 量測，環境已不存在，不能拿來判斷退化）：

- `parse_duration_seconds` 0.1–0.6 微秒，`format_duration` 0.1–0.2 微秒，`validate_and_clamp` 0.8–1.2 微秒。
- 產生 Alertmanager 路由（不含 Python 啟動與讀檔）：10／50／100 租戶約 38／197／394 微秒。指令列的耗時大多花在啟動 Python 與讀檔。

## 量測方法的實驗

為什麼 CI 用「同一台機器、兩側交錯」比對，證據在 [ADR-502](../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md)。仍在 repo 裡的資料：

| 資料 | 用途 |
|---|---|
| [`bench-paired-2026-12`](audit-reports/bench-paired-2026-12/README.md) | 夜跑 89 夜的比值；門檻由它定，換參考版本時也用它判斷 |
| [`bench-paired-2026-08`](audit-reports/bench-paired-2026-08/README.md) | 夜跑 6 夜的比值；判定工具的固定測試資料 |
| [`bench-xmachine-2026-08`](audit-reports/bench-xmachine-2026-08/README.md) | 同一份程式碼在 16 台機器上的量測誤差 |

以下實驗已結束，只留結論，原始資料與腳本不在目前的 repo：

| 實驗 | 結論與條件 |
|---|---|
| `bench-aa-2026-08`：兩側跑同一個執行檔 | `IncrementalLoad_1000_OneFileChanged` 三場共 30 輪、兩種 CPU，最大偏離 3.09%，沒有一輪超過 5%。所以這支測試的比值大幅擺動時，不是成對量測的方法本身吵 |
| `bench-probe-2026-09`：寫檔延遲 | 單次小檔寫入偶爾要 6–9 毫秒，但 90 輪裡寫入最多只多花 50 毫秒；要解釋觀察到的 26 個百分點擺動需要約 976 毫秒。三次派發都在同一種 CPU 上，也沒有重現那次擺動 |
| `bench-trend-2026-08`：30 夜的絕對耗時 | 拿前幾夜的中位數當基準時，永久退化會被誤判成修好（ADR-502 證據 1） |
| `bench-paired-observation-2026-08`：新舊監測並行的逐夜紀錄 | 並行切換的計畫已撤回，沒有結論 |

要取回，從最後仍包含它們的 commit 拿：

```bash
git fetch origin 89cab23ddcb96b89d6a5e74850f790d82c1f0962
git restore --source=89cab23ddcb96b89d6a5e74850f790d82c1f0962 -- docs/internal/audit-reports/<實驗名稱>
```

看完不要 commit 回來。
