# OBI 端到端測試

驗證[用 eBPF 看請求錯誤與延遲](../../docs/integration/ebpf-request-metrics.md)這份指南：在 kind 叢集裡跑真的 OBI、Prometheus 與 threshold-exporter，OBI 設定檔、抓取 job 與規則直接從指南讀出來，所以測的就是讀者會複製的內容。

```bash
python3 tests/obi-e2e/run.py          # 建一個 kind 叢集，跑完刪掉
python3 tests/obi-e2e/run.py --keep   # 留著叢集查問題，最後會印出刪除指令
```

需要 docker、kind、kubectl、go，以及支援 kprobe 與 BTF 的核心。每次都建自己的叢集、名稱不重複，不能指定現有叢集：它會裝特權 DaemonSet 和自己的 Prometheus，會蓋掉叢集裡原有的監控。

| 情境 | 要成立的事 |
|---|---|
| attribution | alpha 有一半請求回 5xx，告警響；beta 有 2%，低於 5% 的閾值，不響。alpha 有十分之一的請求要 1.5 秒，p99 告警響；beta 沒有，不響 |
| forgery | mallory 的 Pod 自稱屬於 beta 的 namespace 且全部回 5xx：beta 不響，mallory 自己響 |
| idle | beta 沒有請求後，只有它的 `absence` 告警響 |
| obi-gone | OBI 停掉後每個租戶的 `absence` 都響（指南寫明的限制），`ObiNotMeasuring` 也響，恢復後解除 |
| obi-blind | OBI 在跑、`up` 是 1，卻什麼都沒量：`ObiNotMeasuring` 響並寫出節點 |
| database | 連線早於 OBI 啟動時，失敗的查詢有計入、prepared statement 的成功查詢沒有，重新連線後才有。這是指南不建議用資料庫指標告警的理由；這一項紅了表示 OBI 可能修好了，要重新評估 |

結束碼：`0` 全部成立，`1` 有情境不成立，`2` 環境架不起來、沒有跑任何情境。

CI 由 [`obi-e2e.yaml`](../../.github/workflows/obi-e2e.yaml) 每週跑一次，改到指南或這支測試的 PR 也會跑。抓取 job 的規則另有每支 PR 都跑的 `tests/ops/test_obi_guide.py`。

## Pod 重啟後還量不量得到

`restarts.py` 反覆重啟 Go 與 Python 的 Pod（整個換掉，或只重啟容器），逐一確認 OBI 有沒有再量到。OBI 把「重啟後指標可能消失」列為已知問題，指南的「限制」寫我們沒有重現；這支測試紅了，就要改那一句。每週與改到這裡的 PR 都會跑。

## OBI 的負擔

`overhead.py` 量開啟 OBI 前後的 CPU、記憶體與延遲，做法寫在檔案開頭。指南裡的表格由 [`obi-overhead-bench.json`](../../docs/assets/obi-overhead-bench.json) 產生，不要手改。PR 只跑一輪短的，確認它還跑得動，數字不能引用。要更新數字：

1. 手動執行 `obi-e2e.yaml`，`overhead_rounds` 選 `5`（3 台機器，約 35 分鐘）。
2. 下載三份 `obi-overhead-*` artifact，記錄並重畫表格：

   ```bash
   python3 tests/obi-e2e/overhead.py record --run <run id> obi-overhead-*/obi-overhead.json
   ```

3. 對照指南「負擔」一節表格下的說明還成不成立。
