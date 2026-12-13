---
section: Added
topic: exporter
issues: [2069, 2132, 4042, 4570]
created: 2026-09-27T01:14:05+00:00
---
- **exporter 新增 `da_config_info{config_hash}`（exporter；[#2069](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2069)、[#2132](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2132)、[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：info metric，值恆 1，`config_hash` 標籤是目前服務的那一版設定的身分；每次安裝設定時換掉，第一次安裝前沒有這條 series。`config_hash` 涵蓋檔名與讀不到的項目，改名、搬目錄也會變（[#4042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4042)），da-guard 走過 `--config-dir` 的文件（例如 `da-tools guard effective`）回報同一個值，所以拿這個標籤比對就知道 Pod 是否已載入你寫的那棵樹。
