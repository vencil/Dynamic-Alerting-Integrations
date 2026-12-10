---
section: Changed
topic: rule-packs
issues: [1320]
created: 2026-12-10T02:00:00+00:00
---
- **依部署而定的閾值不再掛「尚未量測」blocker（rule-packs；[#1320](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1320)）**：`oracle_wait_time_rate` 與 `clickhouse_replication_queue` 是 `site_specific` 且不出貨（`arming: operator`），`unmeasured` 這類「等某個值的依據」的 blocker 在這種 key 上永遠拿不掉。兩者的 blocker 移除，rule pack 檔頭只留依部署而定的理由。threshold registry 的一致性檢查改為拒絕 `site_specific` key 帶 `unmeasured` 或 `value_disputed` blocker。
