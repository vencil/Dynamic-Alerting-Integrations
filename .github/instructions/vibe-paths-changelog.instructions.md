---
applyTo: "CHANGELOG.md"
---
<!-- 此檔為產生物，來源 .agents/paths-map.json —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->
# vibe-paths-changelog

先讀：
- `docs/internal/commit-convention.md` §Release sections in `CHANGELOG.md`

約束：一版一段 `## vYYYY.M.N`，只寫重點，發版時會成為 Release 說明的開頭；單項變更寫 `changelog.d/` 片段檔。`latest-release` 那行由 `make changelog-tidy` 維護，不要手改。驗：`python3 scripts/tools/dx/release_notes.py --lint`。
