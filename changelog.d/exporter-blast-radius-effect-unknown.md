---
section: Fixed
topic: exporter
issues: []
created: 2026-12-12T04:53:36+00:00
---
- **判不出影響的 `_defaults` 變更不再記為 cosmetic（exporter）**：`_defaults` 變更沒改動某租戶的 merged_hash、而租戶檔或變動的 defaults 檔解析不了（無從比對）時，過去一律歸為 `cosmetic` 並累加 `da_config_defaults_change_noop_total`，等於宣稱「沒有任何 key 變動」。現在記為 `da_config_blast_radius_tenants_affected{effect="unknown"}`，不累加 noop／shadowed 計數器，並在 exporter log 寫一行 WARN 說明原因。
