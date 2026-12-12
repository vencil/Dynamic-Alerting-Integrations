---
section: Fixed
topic: tenant-api
issues: [4736]
created: 2026-12-12T13:00:00+00:00
---
- **tenant-api chart 的映像設定值改由 schema 檢查，填錯會在 render 時失敗（tenant-api chart 2.9.25；[#4736](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4736)）**：`gitInit.image` 原本只約束鍵名，`repository: ""` 照樣 render 出 `image: ":v2.56.1@sha256:…"`，要到 pod 拉映像失敗才看得到。現在 `gitInit.image` 的四個值都要填：`repository` 不得為空；`tag` 須符合 OCI tag 格式，不能含 `:` 或 `@`，以免把 digest 夾帶在 tag 裡、Renovate 看不到；`digest` 留空或為 `sha256:` 加 64 個小寫十六進位字元；`pullPolicy` 只能是 `Always`／`IfNotPresent`／`Never`。`recipePreview.image` 的 `tag`（可留空，沿用 `generator.image.tag`）與 `digest` 套同一套格式。預設值不受影響；先前填了不合格式的值的安裝，升級時 render 會失敗並指出是哪個欄位。
