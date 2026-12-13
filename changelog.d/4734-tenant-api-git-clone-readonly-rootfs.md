---
section: Security
topic: tenant-api
issues: [4734]
created: 2026-12-13T06:00:00+00:00
---
- **tenant-api chart 的 `git-clone` init container 改以唯讀 root filesystem 執行（tenant-api chart 2.9.25；[#4734](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4734)）**：與 `git-gc-off` 一致，`readOnlyRootFilesystem: true`。它只寫 `/conf.d` 這個 volume。原本設為 `false`，又被 chart 層級的 lint 豁免蓋住，所以沒被注意到。⚠️ 若你在 `gitInit.image` 換成自備映像，而它在 clone 時會寫 `/conf.d` 以外的路徑，升級後 init container 會失敗；請改用只寫 `/conf.d` 的映像。
