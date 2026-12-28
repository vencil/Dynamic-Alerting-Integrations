---
section: Changed
topic: docs
issues: [4777]
created: 2026-12-28T08:21:04+08:00
---
- **CLI 參考的「調整閾值」一組命令改寫**（#4777）：`baseline`、`patch-config`、`threshold-recommend`、`threshold-govern`、`explain-route`、`explain-keys` 改成用途、語法、判斷規則、範例、結束碼的固定順序，選項表由各工具的 `--help` 產生。`baseline` 與 `patch-config` 的 `--help` 依系統語言顯示中文或英文；`explain-route --base-config` 的說明更正為你自己的路由會保留。命令的行為與網址錨點不變。
