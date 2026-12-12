---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T11:11:41+00:00
---
- **`alert-quality` 把 firing 之間的空檔算成解除，`--period` 不再截成整天（da-tools）**：查的是 `ALERTS{alertstate="firing"}`，沒在 firing 時 Prometheus 不回樣本，先前只數 0→1 轉換，一支整段期間反覆震盪的告警只算 1 次 firing、Noise 評為 GOOD。現在兩個樣本之間缺點就算一次解除（解除時點是最後一個 firing 樣本的下一個 step），Noise 與 Resolution latency 都照實計。`--period 36h` 先前以 1 天標準化（12h 也是 1 天），現在以 1.5 天計；報告的 `period_days` 同步改為實際天數（整數天照舊是整數）。
