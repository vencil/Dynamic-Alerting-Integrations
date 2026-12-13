---
section: Fixed
topic: tenant-api
issues: [4736]
created: 2026-12-12T13:00:00+00:00
---
- **tenant-api chart 每個映像區塊的值都改由 schema 檢查，填錯會在 render 時失敗（tenant-api chart 2.9.25；[#4736](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4736)）**：涵蓋 `image`、`gitInit`、`generator`、`recipePreview`、`oauth2Proxy`、`portal` 的 `image`。原本 `repository: ""` 照樣 render 出 `image: ":v2.56.1@sha256:…"`，要到 pod 拉映像失敗才看得到。現在：
  - `repository` 不得為空，只放 registry 與路徑（可含 `host:port`），不可夾帶 `:tag`、`@digest`。
  - `tag` 須符合 OCI tag 格式；只有 `image.tag`、`recipePreview.image.tag` 可留空（各有預設）。
  - `digest` 留空、`null`（改依 tag 拉；`portal` 除外，只能留空）或 `sha256:` 加 64 個小寫十六進位字元。
  - `pullPolicy` 只能是 `Always`／`IfNotPresent`／`Never`。
  - 每個區塊都不收未知鍵。`image.digest` 原先會被默默忽略，現在 render 會失敗。
  - `repository`、`pullPolicy` 與必填的 `tag` 不可設成 `null`。

  預設值與 repo 內的 `ci/` values 不受影響；⚠️ 已填了不合格值的安裝（含 tag 在 YAML 裡寫成數字，例如 `tag: 1.10`），升級時 render 會失敗並指出欄位。
