---
section: Added
topic: rule-packs
issues: [5089]
created: 2026-12-23T06:00:00+00:00
---
- **⚠️ breaking（內建預設值表換版）：新增 blackbox 規則包，判定租戶端點從外面連不連得到（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：讀 blackbox_exporter 的探測，每個端點各自告警：`BlackboxProbeFailed`（連不上或 HTTP 狀態碼不正常）、`BlackboxCertExpirySoon`（預設剩 14 天，鍵 `blackbox_cert_expiry_days`）、`BlackboxCertExpiryCritical`（剩 3 天；鍵設得更低時跟著它）、`BlackboxSlowProbe`（設了 `blackbox_probe_duration_seconds` 才啟用）。`_expected_exporters` 可以寫 `blackbox`；寫了之後要退回舊版，先拿掉它，舊版會整份清單都不讀。只讀 `job="tenant-exporters"` 的探測；設定見 BYO Prometheus 整合的「端點探測」一節，設計見 ADR-111。內建預設值表換成 17f24b50c14b：threshold-exporter、tenant-api 與 platform 規則包要一起升級，否則 `BuiltinDefaultsDigestMismatch` 會響。
