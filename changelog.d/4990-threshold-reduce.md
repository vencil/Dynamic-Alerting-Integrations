---
section: Added
topic: custom-alerts
issues: [4990]
created: 2026-12-20T15:59:14+00:00
---
- **threshold recipe 新增選填 `reduce`（last／avg／max／min，預設 last；custom-alert 編譯器；[#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990)）**：`avg`／`max`／`min` 先對每個實例在 `window` 內取 `<reduce>_over_time`，再照原本的實例聚合（`>`／`>=` 取 `max`、`<`／`<=` 取 `min`）比較，例如 `max` 抓住評估當下已消失的尖峰、`min` 表示「整個窗都越線」。`last` 照舊讀瞬時值，`window` 照舊必填、照舊進 recipe_id，只作識別；明寫 `reduce: last` 與不寫是同一條規則。非 `last` 時 recipe_id 在 window 段後多一段 `reduce_<值>`（例如 `threshold__m__gt__w5m__reduce_avg__for1m`），不進 selector 雜湊；既有 recipe_id 與規則不變。`op: "=="` 只接受 `last`。其他 recipe 不收 `reduce`，寫了會被忽略。
