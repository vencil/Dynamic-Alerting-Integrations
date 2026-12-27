---
section: Added
topic: routing
issues: []
created: 2026-12-26T23:00:00+08:00
---
- **Tenant Manager 可以改通知路由（Portal）**：租戶卡片多一顆「通知」。每一項顯示沿用平台的什麼值，要改的才自訂；支援所有 receiver 型別、依告警與依 label 分流、各種間隔。已存的憑證只說「已設定」，不顯示也不會寫回；新的憑證以 Secret 引用填寫，只有 webhook 網址可以直接填。平台政策拒收時說明原因；儲存後會說還要重新產生並載入 Alertmanager 設定才生效。
