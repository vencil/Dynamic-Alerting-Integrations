---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T11:11:41+00:00
---
- **`alert-correlate` 讀 Prometheus 告警時有開始時間、`--lookback` 生效，新增 `--alertmanager`（da-tools）**：退回讀 Prometheus `/api/v1/alerts` 時先前只認 Alertmanager 的 `startsAt`，Prometheus 的 `activeAt` 沒讀，每筆開始時間都是 0、什麼都分不成群；現在兩種都讀；Prometheus 列出的 `pending`（尚未觸發）告警不再參與分群，否則讀得到時間後它們會被分群、`--ci` 結束碼 1。`--lookback` 先前解析了但沒用，現在線上模式只分析這段時間內開始的告警，解析不出或 ≤ 0 是結束碼 2。Alertmanager URL 先前是把整個 `--prometheus` 字串的 `:9090` 換成 `:9093`，沒有 `:9090` 時等於拿 Prometheus 當 Alertmanager；現在可用 `--alertmanager <URL>` 指定（讀不到是 2），沒給時只在 port 恰為 9090 時推測同主機的 9093。`--input` 是原樣存下的 Prometheus 回應（`{"data": {"alerts": [...]}}`）時照讀，形狀讀不了時以結束碼 2 點名，不再 `AttributeError` 崩潰。
