---
name: vibe-paths-tenant-api-go
description: "Vibe 路徑觸發指引：動到 components/tenant-api/**/*.go 之前先讀的章節與一句約束。"
paths:
  - "components/tenant-api/**/*.go"
---
<!-- 此檔為產生物，來源 .agents/paths-map.json —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->
# vibe-paths-tenant-api-go

先讀：
- `docs/internal/hook-vs-skill-coverage.md` §4.5 ⚙️ CI-only gates

約束：OpenAPI spec 會因為任何 swag 標註可達的 struct 改動而漂移，不只 handler 標註；portal 的 `tenant-api-errors.json` 會因為錯誤碼、錯誤種類表或直接寫出的錯誤回應改動而漂移：改完跑 `make api-docs`，把 `git status` 列出的產生檔一起 commit。CI 上它紅在 `go-tests-tenant-api` job 的「Verify the generated files are up-to-date」步驟，看起來像 Go 測試失敗。
