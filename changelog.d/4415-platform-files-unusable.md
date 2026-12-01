---
section: Added
topic: exporter
issues: [4415]
created: 2026-12-01T00:00:00+00:00
---
- **根目錄平台檔解析失敗時有持續的狀態指標與告警（[#4415](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4415)）**：新增 `da_config_platform_files_unusable`，計算目前這份設定解析不了的根目錄平台檔數（`_defaults.yaml` 以外的根目錄 `_*.yaml`，如 `_profiles.yaml`），每次目錄模式的 config commit 重設，檔案壞多久就維持多久、修好後回 0；告警 `ConfigPlatformFilesUnusable`（critical，`> 0` 持續 10 分鐘）。這類檔可以放 `profiles:` 與 `tenants:`，壞掉時整份被丟掉，選用其中 profile 的租戶會失去 profile 給的閾值；先前唯一的訊號 `da_config_parse_failure_total` 只在讀到壞檔的那次 reload 增加，`ConfigParseFailure` 要一小時內超過 5 次才響。
