---
section: Changed
topic: da-tools
issues: [5234]
breaking: true
created: 2026-12-26T07:30:00+00:00
---
- **⚠️ `da-tools cutover` 不再刪除舊規則（[#5234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5234)）**：先前它刪除名為 `prometheus-rules-old` 的 ConfigMap，而路由要等人之後自己套用，其間沒有人收到通知；那份 ConfigMap 也含其他租戶的舊規則，名字不同時則照樣顯示成功、切換後重複通知。現在它停掉比對 Job、寫入 `_routing_migrated: active`，再依序印出剩下要由人做的事：套用路由、確認新告警送達、最後移除**這個租戶**的舊規則。依賴它刪除 `prometheus-rules-old` 的流程要自己補上這一步。沒有比對 Job 時會照實說沒有東西要停。
