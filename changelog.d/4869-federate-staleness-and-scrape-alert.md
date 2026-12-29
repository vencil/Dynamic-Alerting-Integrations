---
section: Changed
topic: docs
issues: [4869]
created: 2026-12-29T01:00:00+00:00
---
- **多叢集聯邦文件說清楚延遲，並教抓取失敗的告警（docs；[#4869](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4869)）**：用 `/federate` 時，邊緣上消失的序列在中央最多再留約 5 分鐘，告警會晚這麼久解除；文件原本只寫晚一個 `scrape_interval`。新增 `FederationEdgeUnreachable` 告警範例，中央抓不到邊緣時會響，已照舊文件設定的請補上。也說明為什麼不要打開 `track_timestamps_staleness`：一次抓取失敗就會讓那個邊緣正在響的告警解除（設了 `keep_firing_for` 的除外）。
