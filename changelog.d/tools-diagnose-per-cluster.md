---
section: Fixed
topic: da-tools
issues: [1200, 4884, 4891]
created: 2026-11-24T19:00:00+00:00
---
- **`diagnose` 逐叢集判定 exporter 健康（da-tools；[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)）**：健康查詢依 `da_cluster` 分組（[ADR-004](docs/adr/004-federation-central-exporter-first.md)）；先前租戶在兩個叢集、其中一個完全沒有 `mysql_up` 時仍回 `healthy`。⚠️ **行為變更**：DOWN 的訊息點名叢集；以 `mariadb@<叢集>` 宣告的叢集沒有 exporter 時列 `Exporter absent in <叢集>`、結束碼 `1`（判定同 `TenantExporterAbsent`），輸出多 `exporter_clusters`。Pod 檢查只看 `kubectl` 目前的 context，它是哪個叢集由新旗標 `--cluster <da_cluster>` 告知、不從 context 名稱推斷（[#4884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4884)）：跨叢集的租戶沒給 `--cluster` 時不做 Pod 檢查、改記在 `pod_check`；給了只看該叢集序列所指的 Pod，別的叢集列在 `pod_check.not_looked_at`（[#4891](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4891)），值不是租戶的叢集時結束碼 `2`。`batch-diagnose` 對點名叢集的問題建議改用該叢集的 context。序列不帶 `da_cluster` 且沒宣告叢集時，輸出與結束碼不變。只涵蓋 `mariadb`。
