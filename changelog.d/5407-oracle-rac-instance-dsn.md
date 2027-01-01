---
section: Fixed
topic: rule-packs
issues: [5407]
breaking: false
created: 2027-01-01T11:37:31+00:00
---
- **Oracle RAC 的 exporter 要在 DSN 加 `&instance_name=` 固定到它的 instance（rule-packs；[#5407](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5407)）**：`rule-packs/exporters/oracle.yaml` 原本只說要固定，沒寫怎麼做，照範例只寫 `service_name` 時由 listener 決定連到哪一台，可能有 instance 沒人監控，也不報錯。**跑 RAC 的請替每個 exporter 的 `oracle` 與 `oracle_liveness` 兩筆 DSN 都加上 `&instance_name=<INSTANCE>`**，再用 `SELECT host_name FROM v$instance` 確認。查詢與告警本身不變。真的 RAC 沒有實測過。
