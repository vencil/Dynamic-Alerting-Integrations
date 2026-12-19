---
section: Changed
topic: agent-skills
issues: [5022]
created: 2026-12-19T12:00:00+08:00
---
- **skills 內容清理與 description 長度守衛（`.agents/skills/`；[#5022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5022)）**：刪除 `make agent-progress` 與 PROGRESS.jsonl 協議，長時任務規則收成 discipline.md 一份（預設用編排器）；每支 skill 的 description 縮到 ≤ 300 字元並加測試；安全稽核的預設攻擊類別改指向現存檔案並加存在性斷言；Claude 專屬詞改中性並加〈各家對應〉。
