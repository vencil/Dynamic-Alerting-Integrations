---
section: Fixed
topic: docs
issues: [4553]
created: 2026-12-06T03:08:15+00:00
---
- **BYO 文件教的 threshold-exporter scrape job 名稱改為 `threshold-exporter`（docs；[#4553](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4553)）**：BYO 整合指南與平台工程師指南（英文版 TLS 段）原本教 `job_name: "dynamic-thresholds"`，但平台告警選的是 `up{job="threshold-exporter"}`：照文件設定時 `ThresholdExporterAbsent` 會一直響、`ThresholdExporterDown` 永遠不響。照舊文件設定過的安裝，請改用文件現在教的 `platform-components` job（見 [#4582](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4582) 的條目）。scrape 閘門新增 `PLATFORM-JOB-NAME`：指名抓取平台 Service 的 job，`job` 標籤必須是該 Service 名；同一判定套用到 `docs/` 裡的 scrape 設定片段（`scrape_configs`、`additionalScrapeConfigs` 與裸 `- job_name` 清單；`/federate`、blackbox 這類不讀元件自身 `/metrics` 的 job 不判）。
