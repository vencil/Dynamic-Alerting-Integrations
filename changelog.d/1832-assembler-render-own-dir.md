---
section: Changed
topic: dx
issues: [1832]
created: 2026-12-10T09:05:00+08:00
---
- **`make assembler-render` 改寫到自己的目錄 `.build/assembler-config-dir`（[#1832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1832)）**：它原本與 `make sharded-assemble` 共用 `.build/config-dir`，兩者寫出的租戶檔形狀相同，一邊的輸出會被另一邊當成上一輪的殘留，`sharded-assemble` 因此拒絕組裝撞到的租戶 id。`sharded-assemble`／`sharded-check` 的目錄不變；讀 `assembler-render` 結果的地方改讀新目錄。
