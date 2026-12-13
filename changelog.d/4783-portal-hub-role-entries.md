---
section: Changed
topic: portal
issues: [4783]
created: 2026-12-13T17:40:22+00:00
---
- **Hub 首屏改成角色入口（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：互動工具 Hub 先問「租戶／平台工程師／領域專家」，選了角色只列該角色最常做的三件事，其餘工具摺進「全部工具」（依部署／設定／監控／排錯／參考分段，只列該角色用得到的）。選擇寫進網址（`?role=tenant`），可以直接分享。工具清單的分類只剩 `journey_phase`（`tool-registry.yaml` 的 `hub_section` 欄位移除）；維運團隊自用的工具不再出現在公開 Hub；卡片的標題、說明與標籤都跟著中英切換，圖示依 `icon:` 顯示。租戶角色現在看得到 Tenant Manager，租戶入門文件也連到它。
