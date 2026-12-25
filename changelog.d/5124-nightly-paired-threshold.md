---
section: Changed
topic: benchmark
issues: [5124]
created: 2026-12-25T02:00:00+00:00
---
- **夜跑效能判定的門檻定案為「慢 10%、連續 3 夜」（internal；[#5124](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5124)）**：原本是暫定的「慢 5%、連續 2 夜」。以 89 夜的紀錄估算，純雜訊的誤報由 52 次降到 4 次；代價是變慢 10% 的只抓得到約一半，15% 以上的幾乎都抓得到。對照測試的閘門維持 1.0%。資料與重算腳本在 `docs/internal/audit-reports/bench-paired-2026-12/`，依據見 ADR-502。
