---
section: Fixed
topic: docs
issues: []
created: 2026-12-28T15:11:24+00:00
---
- **維護模式的說明改成一致：大多數告警不觸發，少數照響（docs、portal、tenant-api、da-tools）**：租戶上手指南、動手實驗、exporter README、Portal 的 Schema Explorer、設定檔 JSON Schema、tenant-api 的 API 說明、`da-tools scaffold` 產生的說明與 Grafana 面板，原本寫成維護期間告警全部不響。標 `maintenance: page` 的告警（例如整座叢集停擺）照常觸發並通知。只改文字，行為不變；完整說明見[靜默還是維護](docs/design/tenant-reserved-keys.md#靜默還是維護)。
