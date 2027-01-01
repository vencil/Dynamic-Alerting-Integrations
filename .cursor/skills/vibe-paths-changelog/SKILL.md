---
name: vibe-paths-changelog
description: "Vibe 路徑觸發指引：動到 CHANGELOG.md 之前先讀的章節與一句約束。"
paths:
  - "CHANGELOG.md"
---
<!-- 此檔為產生物，來源 .agents/paths-map.json —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->
# vibe-paths-changelog

先讀：
- `docs/internal/commit-convention.md` §Release sections in `CHANGELOG.md`

約束：一版一段 `## vYYYY.M.N`，只寫重點，發版時會成為 Release 說明的開頭；單項變更寫 `changelog.d/` 片段檔。`latest-release` 那行由 `make changelog-tidy` 維護，不要手改。驗：`python3 scripts/tools/dx/release_notes.py --lint`。
