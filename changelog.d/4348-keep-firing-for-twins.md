---
section: Changed
topic: rule-packs
issues: [4348]
created: 2026-12-02T15:34:02+00:00
---
- **critical-tier twins lint 也比對 `keep_firing_for`（rule-packs；[#4348](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4348)）**：warning／critical 兩層必須帶相同的 `keep_firing_for`，沒有例外表。只有一層帶時，critical 一解除就鬆開 severity-dedup 的 inhibit，租戶會收到一則數值早已恢復的新 warning。平台不設全面的 `keep_firing_for` 政策：只在實測會翻轉的告警個案加，並配翻轉測試。
