---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T11:20:00+00:00
---
- **「Config-Driven 架構設計」一頁拆成三個短頁（docs）**：設定怎麼運作、閾值怎麼寫、租戶設定鍵（靜默、維護、去重、租戶資料、宣告 exporter）。平台檔的 `tenants:` 與 profile 的規則移到繼承與合併規格。租戶設定鍵的總表改由保留鍵登錄表產生，新增鍵時文件會跟著更新。一併改正幾處說明：讀不懂的閾值改用根目錄的預設值，不會改用子目錄或 profile 的值；`_state_maintenance` 要根目錄有宣告 `state_filters.maintenance` 才有作用。舊頁的 §2.x 錨點不再存在。
