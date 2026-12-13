---
section: Added
topic: tenant-api
issues: [4570]
created: 2026-12-13T00:48:42+00:00
---
- **產生器容器可一併回傳 conf.d 切片，tenant-api chart 支援 conf.d 在 repo 子目錄（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`generator-service` 的 `POST /v1/validate` 新增可省略的 `render`；判定 `pass` 且鍵的判決完成時，回應的 `rendered` 帶 `da-guard confd-split --render-config` 對判定那棵樹切出的檔（render 設定檔從 base commit 讀 `--config-subdir` 上一層的 `da-render.yaml`），切不成時回 `rejected`／`render_config` 或 `unshippable`（皆不可重試）。前提是 checkout 不改寫被切的檔：base commit 的 `.gitattributes` 會讓 conf.d 或切片在 checkout 時轉換位元組（`eol=lf` 以外的換行處理、filter 等）就回 `render_config`（需要 git 2.40 以上）。判定結果（含切片）超過 `--max-result-bytes` 時回 `rejected`／`too_large`，不再是 `incomplete`。`GET /v1/status` 新增 `capabilities`（`["render"]`），Go client 以 `Status.SupportsRender()` 判斷能否送 `render`——舊版服務會以 400 拒收；client 也檢查 `rendered` 的路徑，不合回 `bad_response`。chart 新增 `confDir.configSubdir`（預設 `""`，即現行行為；每段只接受 `A-Z a-z 0-9 . _ -`）：`da-tools init --deploy kustomize` 產生的 repo 要設成 `conf.d`，tenant-api 的設定目錄與產生器的 `--config-subdir` 一起跟著它。tenant-api 寫入時使用這些切片在後續 PR。
