---
section: Added
topic: custom-alerts
issues: [4990]
created: 2026-12-20T15:59:14+00:00
---
- **threshold recipe 新增選填 `reduce`（last／avg／max／min，預設 last；custom-alert 編譯器；[#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990)）**：`avg`／`max`／`min` 先對每個實例在 `window` 內取 `<reduce>_over_time`，再照原本的實例聚合（`>`／`>=` 取 `max`、`<`／`<=` 取 `min`）比較，例如 `max` 抓住評估當下已消失的尖峰；`min` 搭 `>`／`>=` 表示窗內已取得的每個樣本都越線（不保證樣本涵蓋整個窗），搭 `<`／`<=` 則窗內任一樣本越線即成立。非 `last` 時 `window` 是 PromQL range，須為正值且只用 y/w/d/h/m/s/ms 單位（`0s`、`1ns` 拒收）。`last` 照舊讀瞬時值，`window` 照舊必填、照舊進 recipe_id，只作識別；明寫 `reduce: last` 與不寫是同一條規則。非 `last` 時 recipe_id 在 window 段後多一段 `reduce_<值>`（例如 `threshold__m__gt__w5m__reduce_avg__for1m`），不進 selector 雜湊；既有 recipe_id 與規則不變。`op: "=="` 只接受 `last`。其他 recipe 不收 `reduce`，寫了會被忽略。⚠️ 回退：宣告了非 `last` reduce 的租戶，exporter 不能單獨降回不認得 `reduce` 的版本——舊 exporter 會產出瞬時讀取的 recipe_id，與已部署的規則對不上，告警悄悄不觸發；要降版須同時拿掉 `reduce` 宣告並重生 custom-alert 規則包。
