---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T11:22:01+00:00
---
- **`diagnose` 把租戶 id 跳脫後才放進 PromQL（da-tools）**：先前租戶 id 原樣插進 `tenant="…"`，含 `"` 或 `\` 的值會結束字串、另加 matcher（例如 `x",tenant=~".+` 讓查詢涵蓋所有租戶）。四條查詢（`tenant_expected_exporter`、MariaDB exporter 狀態、maintenance、silent mode）現在都以 PromQL 字串規則跳脫 label 值（`_lib_prometheus.label_value`）。
