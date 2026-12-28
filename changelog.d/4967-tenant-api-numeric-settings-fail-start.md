---
section: Changed
topic: tenant-api
issues: [4967]
breaking: true
created: 2026-12-19T04:10:02+00:00
---
- **⚠️ breaking：tenant-api 的時間長度與整數設定值不能用就拒絕啟動（tenant-api；[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`TA_*_TIMEOUT`、`TA_MAX_*_BYTES`、`TA_RATE_LIMIT_PER_MIN`、`TA_WRITE_QUEUE_DEPTH`、`TA_GIT_FETCH_TIMEOUT`、`TENANT_API_GIT_TIMEOUT`、`TA_FEDERATION_*` 的逾時、保留期與筆數，解析不了、負值、不允許 0 的給 0，或超出上限時，以結束碼 1 退出並點名變數、值與預設；先前印 WARN 後退回預設，負的逾時則照收。同名旗標給負值或範圍外的值以結束碼 2 退出。`--rate-limit-per-min` 改為整數旗標，`--help` 的說明尾端標出對應的環境變數。所有設定改由同一張宣告表（`cmd/server/settings.go`）定義，變數名與預設值不變。升級前請確認部署沒有設定壞值。
