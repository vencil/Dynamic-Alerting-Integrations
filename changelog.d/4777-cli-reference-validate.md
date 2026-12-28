---
section: Changed
topic: docs
issues: [4777]
created: 2026-12-28T02:14:42+00:00
---

- **CLI 參考頁：重寫 `lint`、`analyze-gaps`、`config-diff`、`drift-detect`、`evaluate-policy` 與 `opa-evaluate` 六節**：中英文都改成固定順序（用途、語法、選項、規則、範例、結束碼），選項表由程式的說明產生。`evaluate-policy` 新增規則的寫法範例，並寫明 `--policy` 的規則是加在 `_policies` 之上，兩邊都會檢查。這些工具的 `--help` 縮短，`lint`、`analyze-gaps` 與 `config-diff` 補上中英雙語。工具的行為不變。
