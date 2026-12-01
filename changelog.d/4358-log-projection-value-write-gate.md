---
section: Fixed
topic: tenant-api
issues: [4358]
created: 2026-11-29T01:46:34+00:00
---
- **tenant-api 寫入時判 `_log_projection` 的值（tenant-api；[#4358](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4358)）**：經 `PUT` 或 batch 寫入 `_log_projection: Enable` 這類 log projection 不讀的值，原本照樣寫入，要等產生器跑到才以 metric 報出；現在寫入閘門以 422 拒收，訊息為 `is not a value the log projection reads`。檔案裡既有的壞值不擋其他寫入，GET 顯示為 notice；profile 層的值也會被判。判定與產生器共用 `pkg/config` 的唯一讀法。登錄表的 `value.check` 不再限 exporter 讀的鍵：每個 check 由它所屬的讀者判，錯誤訊息點名該讀者。
