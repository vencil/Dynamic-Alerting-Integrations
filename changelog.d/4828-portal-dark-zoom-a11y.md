---
section: Fixed
topic: portal
issues: [4828]
created: 2026-12-14T00:08:59+00:00
---
- **深色主題的次要文字對比提高，深色與 200% 縮放納入 axe 檢查（da-portal；[#4828](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4828)）**：深色主題的 `--da-color-muted` 由 `#94a3b8` 改為 `#a5b2c5`，放在選取中的卡片（`accent-soft`）與 `surface-hover` 上原本是 4.48:1 與 4.0:1，現在都過 AA。Alert Timeline 的「Play」「Pause」鈕在兩種主題下都過 AA。Smoke 測試新增深色主題與 200% 縮放（以 640×360 視窗模擬 1280×720 放大兩倍）下的 axe 掃描，涵蓋 Hub 與數個代表性工具，200% 時也不得左右捲動。
