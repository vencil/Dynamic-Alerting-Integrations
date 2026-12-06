---
section: Fixed
topic: docs
issues: [4553]
created: 2026-12-06T11:08:52+08:00
---
- **BYO 文件教的 threshold-exporter 抓取設定會讓平台告警失效（docs；[#4553](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4553)）**：BYO 整合指南原本教以 Service 位址靜態抓取、job 取名 `dynamic-thresholds`，平台告警選的卻是 `up{job="threshold-exporter"}`：照做的話 `ThresholdExporterAbsent` 一直響、`ThresholdExporterDown` 永不響，且只有一個 target，`ThresholdExporterTooFewReplicas` 對健康的兩副本也會響（Federation 指南的中央 job 同樣抓 Service 位址）。文件改教與 lab 相同的 `platform-components` job（依平台 label 探索、每個 pod 一個 target、`job` ← Service 名稱），文件裡的 `tenant-exporters` job 也像 lab 一樣丟掉平台 Service，免得裝進 tenant namespace 的平台 chart 被抓兩次；照舊設定裝過的請換成它。TLS 範例改為只對 threshold-exporter 切 https。`da-tools byo-check` 的步驟 2 改查告警實際讀的 `up{job="threshold-exporter"}`，不再以寬鬆比對放行錯的 job 名；文件裡的抓取片段由 scrape gate 的同一支判定守住。
