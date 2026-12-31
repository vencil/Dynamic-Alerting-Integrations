---
section: Added
topic: da-tools
issues: []
created: 2026-12-31T16:30:00+00:00
---
- **`da-tools onboard` 會檢查逐租戶複製的告警規則（da-tools）**：給 `--rule-files` 時，摘要多列兩段：每一種告警能不能改成一條共用規則（不能的附原因），以及規則本身的問題，例如漏了租戶條件、正規式永遠比對不到、兩條告警相同、同一個租戶裝了不只一份。同檔的 PodMonitor、ServiceMonitor、ScrapeConfig 與 `--scrape-config` 裡保留應用程式標籤的抓取設定也會列出。完整清單在 `rule-checkup.csv` 與 `--json` 的 `summary.checkup`，不影響結束碼。原本因為閾值不在最外層而算「無法比較」的規則，現在會一起分種，`pattern` 欄的編號與計數因此會變。說明見 [CLI 參考](docs/cli-reference.md#onboard)。
