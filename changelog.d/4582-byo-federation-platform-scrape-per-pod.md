---
section: Fixed
topic: docs
issues: [4582]
created: 2026-12-06T10:00:00+00:00
---
- **BYO 與 Federation 文件改以每個 pod 一個 target 抓平台元件（docs；[#4582](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4582)）**：原本教以 Service 位址靜態抓 threshold-exporter。Service 位址只算一個 target：掛掉的副本讀不到 `up 0`，`ThresholdExporterTooFewReplicas` 對健康的兩個副本也會響。現在 BYO、Federation 中央叢集、ADR-004 範例與英文 TLS 段，改教 lab 的 `platform-components` job（endpointslice、`job` 取自 Service 名）。TLS 段只讓 threshold-exporter 走 https。`tenant-exporters` job 加上 drop 平台 label。照舊文件設定過的安裝請照新文件改。scrape 閘門新增 `PLATFORM-STATIC-TARGET`，平台判定合併為 `platform_scrape_contract`，lab 設定與 `docs/` 片段共用。`byo-check` 第 2 步改查 `up{job="threshold-exporter"}`，只抓到一個 target 時報 warn。
