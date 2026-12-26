---
section: Added
topic: tenant-api
issues: []
created: 2026-12-26T08:32:10+00:00
---
- **租戶管理器可以直接開始、提前結束維護或靜默，不必再貼 YAML（tenant-api、portal）**：選取租戶後填結束時間（必填、最多 30 天），一次套用到全部；也能一鍵清除已到期的設定。每週固定的維護時段一律保留。PR 模式開一支 PR，送出前會說明「結束時間前沒合併就不會生效」。API 端是 `POST /api/v1/tenants/batch` 與 `POST /api/v1/groups/{id}/batch` 的 `maintenance`／`silent` 欄位（`start`／`end`／`clear_expired`）；`config_derived` 新增 `expired_modes`。以 Helm chart 的 `direct` 模式部署時，寫入送不到 exporter，按鈕會停用並說明改用 PR 模式（`GET /api/v1/me` 的 `writes_not_delivered`）。
