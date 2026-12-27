---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T00:45:00+00:00
---
- **自帶 Prometheus 的說明精簡成三個步驟，磁碟與端點告警移到新頁（docs）**：`byo-prometheus-integration` 只留接上 Prometheus 要做的事；磁碟快滿、磁碟讀寫、端點探測移到 `docs/integration/infrastructure-and-endpoint-alerts.md`，`CustomRecipeDiskInert` 告警的 `platform_runbook_url` 改指新頁（要重新套用 `configmap-rules-kubernetes.yaml` 才會生效）。補上 `kubernetes` 規則包需要的 kube-state-metrics 與 cAdvisor。更正：Oracle 與 DB2 的 tablespace 使用率已可用 `_partition_owners` 分給多個租戶，舊頁寫不支援。磁碟讀寫告警的閾值改用 PromQL 量，`da-tools baseline` 量不到寫入次數。CLI 參考補上 `byo-check` 的四個檢查項。
