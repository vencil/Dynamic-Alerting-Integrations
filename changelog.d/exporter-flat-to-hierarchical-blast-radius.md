---
section: Fixed
topic: exporter
issues: []
created: 2026-12-12T05:10:12+00:00
---
- **平面 conf.d 第一次加入 `_defaults.yaml` 的那次 reload 不再誤報租戶檔變更（exporter）**：沒有 `_defaults.yaml` 的樹在平面模式下改過租戶檔、之後才加入 `_defaults.yaml` 時，轉成階層模式的那次 reload 會拿啟動時的檔案 hash 比對，把平面模式期間早已生效的租戶檔修改再算一次 `reason=source`（`da_config_reload_trigger_total`、`da_config_blast_radius_tenants_affected`），新 defaults 檔影響的租戶數也因此少算。現在平面模式每次 reload 都更新比對基準，轉換那次只計入新的 defaults 檔。
