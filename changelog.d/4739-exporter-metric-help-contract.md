---
section: Changed
topic: exporter
issues: [4739]
created: 2026-12-12T14:00:10+00:00
---
- **threshold-exporter：`/metrics` 的 HELP 文字改寫為給 operator 讀的契約（[#4739](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4739)）**：每個 family 的 HELP 只寫量什麼、何時觀測、讀數怎麼解讀與對應的告警名稱（例如 `da_config_parse_failure_total` 寫明 ConfigParseFailure／ConfigDefaultsParseFailure，`da_config_last_reload_complete_unixtime_seconds` 寫明 ConfigReloadStuck），拿掉版號標記、issue 編號、內部函式名與遷移敘述；`ADR-NNN` 保留。metric 名稱、label 與數值語意都沒有變，只有 `# HELP` 那一行的文字不同；拿 HELP 全文做比對的外部工具需要更新預期值。新測試從 exporter 實際建立的 descriptor 讀出全部 HELP，擋住上述文字回流。
