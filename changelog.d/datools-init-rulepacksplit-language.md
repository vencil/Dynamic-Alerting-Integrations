---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-13T05:53:41+00:00
---
- **`da-tools init` 與 `rule-pack-split` 的語言跟著 `DA_LANG` 走**：`init` 的多選問題在 `DA_LANG=zh` 下原本是英文句子接中文的「(預設: …)」，現在整句同一種語言。`rule-pack-split` 在沒有安裝 PyYAML 的環境一律印英文，現在照 `DA_LANG` 回應。
