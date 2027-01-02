---
section: Changed
topic: observability
issues: []
breaking: true
created: 2027-01-02T00:40:00+00:00
---
- ⚠️ **Prometheus 的查詢日誌改成預設關閉**：它替每條規則的每次評估寫一行，沒有租戶時就約每天 2.6 GB，卻只有計費工作 `chargeback-aggregator` 會讀。**有在用計費的話，升級前先在 Prometheus 設定加上 `query_log_file: /dev/stderr`**，沒加的那段時間用量補不回來。忘了加時，新告警 `ChargebackQueryLogOff` 約 5 分鐘後會響；計費工作（chart 0.5.0）查不到任何查詢日誌時也會失敗，不再寫出空報表。沒有用計費的不用做任何事。步驟見[故障排查](docs/troubleshooting.md#chargebackquerylogoff)。
