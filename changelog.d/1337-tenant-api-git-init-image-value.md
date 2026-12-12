---
section: Changed
topic: tenant-api
issues: [1337]
created: 2026-12-12T10:00:00+00:00
---
- **tenant-api chart 的 git init 容器映像改由 `gitInit.image` 設定（tenant-api chart 2.9.25；[#1337](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1337)）**：`git-clone` 與 `git-gc-off` 兩個 init 容器跑的 `alpine/git` 原本寫死在 template，無法改指到自己的 registry；現在讀 `gitInit.image.repository`／`tag`／`digest`／`pullPolicy`，預設值與先前寫死的映像相同（`alpine/git:v2.56.1@sha256:e4b3f906…`），不改設定的安裝 render 出同一個映像。把映像搬進自己 registry（mirror、air-gapped）時：用 `skopeo copy --all --preserve-digests` 依 digest 搬，並把 `gitInit.image.repository` 改成你的 registry 路徑；若搬移後 digest 不同，請同時改 `gitInit.image.digest`，或清空它改依 tag 拉。`values.schema.json` 也約束 `gitInit` 的鍵，打錯字（例如 `gitInit.imag`）會讓 render 失敗，不會悄悄沿用預設映像。
