# OBI 端到端測試

驗證[用 eBPF 看請求錯誤與延遲](../../docs/integration/ebpf-request-metrics.md)這份指南：在 kind 叢集裡跑真的 OBI、Prometheus 與 threshold-exporter，OBI 設定檔、抓取 job 與錯誤數的規則直接從指南讀出來，所以測的就是讀者會複製的內容。

```bash
python3 tests/obi-e2e/run.py                    # 建一個 kind 叢集，跑完刪掉
python3 tests/obi-e2e/run.py --keep             # 留著叢集查問題
python3 tests/obi-e2e/run.py --context <名稱>   # 用現有叢集，不會刪除它
```

需要 docker、kind、kubectl、go，以及支援 kprobe 與 BTF 的核心。用 `--context` 時，叢集要先有 `obi-e2e/threshold-exporter:test` 映像，或用環境變數 `THRESHOLD_EXPORTER_IMAGE` 指定別的。

| 情境 | 要成立的事 |
|---|---|
| attribution | alpha 有一半請求回 5xx，告警響；beta 有 2%，低於 5% 的閾值，不響 |
| forgery | mallory 的 Pod 自稱屬於 beta 的 namespace 且全部回 5xx：beta 不響，mallory 自己響 |
| idle | beta 沒有請求後，只有它的 `absence` 告警響 |
| obi-gone | OBI 停掉後每個租戶的 `absence` 都響（指南寫明的限制），恢復後解除 |

結束碼：`0` 全部成立，`1` 有情境不成立，`2` 環境架不起來、沒有跑任何情境。

CI 由 [`obi-e2e.yaml`](../../.github/workflows/obi-e2e.yaml) 每週跑一次，改到指南或這支測試的 PR 也會跑。抓取 job 的規則另有每支 PR 都跑的 `tests/ops/test_obi_guide.py`。資料庫呼叫的指標不在這支測試裡。
