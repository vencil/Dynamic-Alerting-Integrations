---
section: Changed
topic: portal
issues: [4777]
created: 2026-12-28T05:30:00+00:00
breaking: false
---
- **Portal 的網頁檔案變小**：打包時中文改以 UTF-8 寫入，不再逐字轉成 `\uXXXX`。含大量說明文字的頁面差最多，例如 CLI 互動場約少 18%。
