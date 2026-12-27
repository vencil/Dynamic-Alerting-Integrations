---
section: Fixed
topic: da-tools
issues: [5267]
created: 2026-12-27T01:20:00+00:00
---
- **`byo-check prometheus` 不再把 threshold-exporter 當成租戶 exporter（da-tools；[#5267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5267)）**：`step1_tenant_label` 只看規則包實際讀的 `tenant-exporters` job。這個 job 沒有任何抓取對象，或有對象沒帶 `tenant` 標籤時，現在是警告，先前是通過。查詢失敗時算失敗、結束碼 2，不再改用較寬的查詢。job 名稱不同的環境會開始看到這個警告；警告不影響結束碼。
