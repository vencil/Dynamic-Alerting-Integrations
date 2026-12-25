---
section: Added
topic: da-portal
issues: [5196]
created: 2026-12-25T18:30:00+00:00
---
- **Tenant Manager 的「閾值」視窗可以加上 critical 閾值與版本閾值（da-portal、tenant-api chart；[#5196](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5196)）**：支援的 37 個鍵旁邊有「加上 critical」，`container_cpu`、`container_memory` 另有「加上版本閾值」；清單由閾值登錄表產生。參考值只顯示、不預填；基本鍵已關閉或已寫成 `N:critical` 時不能加，並說明原因；critical 沒有高於 warning 時提示、不擋。有版本閾值時顯示它有沒有對到正在跑的 Pod，這需要在 tenant-api chart 設 `tenantApi.prometheusUrl`（新增，預設空＝行為不變）；設了之後，聯邦白名單新加入的指標也會開始檢查是否存在（不論有沒有啟用聯邦）。另外修正三處會誤導的標示：只寫 critical 時說明 warning 不會響、版本閾值改用「移除」（`disable` 關不掉）、沒有對應告警的 `_critical` 鍵標明不會響。告警行為不變。
