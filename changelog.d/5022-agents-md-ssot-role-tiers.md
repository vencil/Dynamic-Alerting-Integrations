---
section: Changed
topic: dx
issues: [5022]
created: 2026-12-19T23:30:00+08:00
---
- **AGENTS.md 成為所有 agent 共通背景的正本，subagent 角色改寫能力等級（dx；[#5022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5022)）**：不可協商項（改用 `NN-lang`、`NN-trailer` 等穩定 ID）、路由表、常用指令、品質閘門、專案概覽與開發環境搬進 `AGENTS.md`，`CLAUDE.md` 以一行 `@AGENTS.md` 匯入、只留 Claude Code 專屬接線。⚠️ 平台版號句與 pre-commit 計數句隨之搬到 `AGENTS.md`，讀取端改看 `_lib_versions.PLATFORM_VERSION_DOC`。`.agents/roles/*.md` 不再寫 `model:`／`tools:`，改寫 `tier:`（`deep`／`standard`／`fast`）與 `capability:`，各家對應在新檔 `.agents/model-tiers.yaml`，由 `gen_agent_adapters.py` 投影成 Claude 的欄位；安全稽核的彙整階段也改成角色 `vibe-sec-synthesizer`。產生器改成表驅動、多行 description 與缺 `capability:` 的角色直接拒收（rc 2）、`--check` 只比 git 會記錄的內容（位元組與執行位元，umask 002 checkout 的 0664 不算漂移），並新增 `--list-outputs`。`audit_rules_drift.py` 不再預設個人機器的 memory 路徑，要稽核 feedback 卡請帶 `--memory-dir`。
