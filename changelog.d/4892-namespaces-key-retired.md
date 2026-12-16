---
section: Removed
topic: confd-family
issues: [4892]
created: 2026-12-16T17:12:32+00:00
---
- **⚠️ breaking：保留鍵 `_namespaces` 退役（conf.d；[#4892](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4892)）**：沒有任何讀取端讀它，diagnose 改從 exporter 序列的 `namespace` label 取租戶的 namespace。仍寫著它的設定，在共用鍵判決判 `unread`、原因 `retired`、等級 error，`hint` 寫著刪掉這個鍵；validate-config、`da-guard write` 與 tenant-api 因此擋下，batch 的 `unset` 可以移除它。退役保留鍵（含 `_routing_receiver_type`）的判決現在都帶登錄表的提示。保留鍵登錄表拿掉 `annotation` 讀取端類別（ADR-038 已修訂）。`scaffold_tenant.py --namespaces` 只產出 relabel 片段，不再把 `_namespaces` 寫進租戶 YAML。遷移：從各租戶設定刪除 `_namespaces`。
