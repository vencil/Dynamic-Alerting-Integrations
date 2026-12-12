---
section: Fixed
topic: tools
issues: []
created: 2026-12-12T05:05:46+00:00
---
- **`da-guard` 子命令的 exit 3 摘要行帶子命令名，`served-values` 的 WARN 不再帶時間戳（da-guard）**：`served-values`、`effective`、`key-verdict`、`key-refs`、`compile-custom-alerts` 遇到解析不了的檔案時，stderr 的摘要行由 `da-guard: N file(s) cannot be decoded: …` 改為 `da-guard <子命令>: N file(s) cannot be decoded: …`，與同一處的 `cannot be read` 行一致；預設檢查維持 `da-guard:`。`served-values` 的相依套件 WARN 過去帶 `2026/01/02 15:04:05 ` 這種 log 時間戳，其他子命令沒有，現在一律不帶。tenant-api 的多租戶 body 驗證結果依租戶 id 排序，同一份輸入每次回同樣順序。
