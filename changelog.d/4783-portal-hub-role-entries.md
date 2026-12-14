---
section: Changed
topic: portal
issues: [4783, 4828, 962, 4839]
created: 2026-12-13T17:40:22+00:00
---
- **Hub 首屏改成角色入口（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：互動工具 Hub 先問「租戶／平台工程師／領域專家」，選了角色只列該角色最常做的三件事，其餘工具摺進「全部工具」（依部署／設定／監控／排錯／參考分段，只列該角色用得到的）。角色可以複選：`?role=tenant,domain` 列出各角色看得到的工具聯集，主任務合併、同一工具只列一次；選擇寫進網址，可以直接分享；「看全部」在網址上是保留值 `?role=all`（與其他角色並列時以它為準，網址改寫成 `?role=all`），所以存成「看全部」的人分享出去的連結，對方看到的也是全部（[#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)；`tool-registry.yaml` 的角色因此不得取名 `all`）。在 Hub 上做的選擇（包括「看全部」）會記在瀏覽器裡，下次直接打開 Hub 就回到那個視圖；網址帶的角色優先於記住的選擇，點開別人分享的連結不會覆蓋它。工具清單的分類只剩 `journey_phase`（`tool-registry.yaml` 的 `hub_section` 欄位移除）；維運團隊自用的工具不再出現在公開 Hub；卡片的標題、說明與標籤都跟著中英切換，圖示依 `icon:` 顯示。租戶角色現在看得到 Tenant Manager，租戶入門文件也連到它。
