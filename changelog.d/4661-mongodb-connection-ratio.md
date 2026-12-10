---
section: Fixed
topic: rule-packs
issues: [4661]
created: 2026-12-09T21:00:00+00:00
---
- **`MongoDBConnectionSaturation` 不再把同一租戶的不同實例混在一起算（rule-packs；[#4661](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4661)）**：`tenant:mongodb_connection_usage:ratio` 原本以租戶最大的 `current` 除以「最大的 `current` 加最小的 `available`」，分子分母可能來自不同實例。一個實例用 9%、另一個用 10% 的租戶會被算成 91% 並誤報。改為逐實例相除後取最大值。
