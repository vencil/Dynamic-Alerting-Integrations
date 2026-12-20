---
section: Added
topic: dx
issues: [5041, 5060]
created: 2026-12-20T10:30:00+08:00
---
- **新 lint `check_ai_file_refs`：產品文件不得引用 AI 檔，產品工具不讀 AI 檔（dx；[#5041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5041)）**：掃描 `docs/`（不含 `docs/internal/`）、`rule-packs/`、各 component README 與根目錄 README，引用 `AGENTS.md`、`CLAUDE.md`、`GEMINI.md`、`.agents/`、`.claude/`、`.cursor/`、`.github/instructions/`、`docs/internal/agents/` 即擋（pre-commit hook `ai-file-refs-check`）。front matter `audience` 含 `ai-agent`／`ai-agents` 的文件本來就是寫給 agent 的，不擋；根目錄 README 可以指向 `AGENTS.md`（跨廠商 agent 的入口）。只寫給 agent 的文件（`agent-rulebook`、`agent-rulebook-shapes`、`review-bots`）集中到 `docs/internal/agents/`。`check_orphan_docs` 不再把 `CLAUDE.md` 當連結來源；`audit_rules_drift` 的 hook 計數對帳改讀 `dev-rules.md`。`components/` 的 Go 與 `scripts/tools/` 的 Python 也掃，只擋引用 AI 檔規則的寫法（`AGENTS.md NN-…`、`CLAUDE.md §…`、`agent-rulebook`），既有 43 處改指產品正本、2 處拿掉引用（[#5060](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5060)）。同時修掉既有的 8 處文件引用：README 的 agent 入口改指 `AGENTS.md`、ADR 索引拿掉 `CLAUDE.md`、平台工程師入門的版號同步說明改指 `mkdocs.yml`。
