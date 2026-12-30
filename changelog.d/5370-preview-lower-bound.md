---
section: Fixed
topic: portal
issues: [5370]
breaking: false
created: 2026-12-30T00:05:00+00:00
---
- **告警預覽對「低於門檻才告警」的鍵不再顯示相反結果（da-portal；[#5370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5370)）**：`kafka_broker_count`、`redis_hit_ratio`、`db2_bufferpool_hit_ratio`、`blackbox_cert_expiry_days` 這類鍵，原本低於門檻顯示正常、高於門檻顯示觸發。現在與出貨的告警規則同方向，門檻欄以 `<` 標示。比率類的鍵（如 `redis_hit_ratio`）滑桿改為 0–1、一格 0.01，原本調不到小數。
