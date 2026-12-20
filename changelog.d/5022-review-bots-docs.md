---
section: Changed
topic: ai-tooling
issues: [5022]
created: 2026-12-19T12:00:00+08:00
---
- **審查 bot 事實收斂到 `docs/internal/agents/review-bots.md`，兩份 docs 審查指示與 Gemini 生成物 ignore 清單改由測試守一致（ai-tooling；[#5022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5022)）**：新增 `tests/dx/test_review_bot_instructions.py`，取代人工同步註解；`dev-rules.md` 移除歷史敘事並改用穩定 ID 引用。
