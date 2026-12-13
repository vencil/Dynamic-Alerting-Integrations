---
section: Added
topic: tenant-api
issues: [4570]
created: 2026-12-13T00:48:42+00:00
---
- **產生器容器可一併回傳 conf.d 切片，tenant-api chart 支援 conf.d 在 repo 子目錄（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`generator-service` 的 `POST /v1/validate` 新增可省略的 `render`；判定 `pass` 且鍵的判決完成時，`rendered` 帶 `da-guard confd-split --render-config` 對判定那棵樹切出的檔（render 設定檔取 base commit 裡 `--config-subdir` 上一層的 `da-render.yaml`），切不成回 `rejected`／`render_config` 或 `unshippable`（不可重試）。結果超過 `--max-result-bytes` 回 `rejected`／`too_large`；該值須在 1024 到 16 MiB 之間（上限是 tenant-api 讀得下的大小，下限讓 `too_large` 的回答一定送得出），超出拒絕啟動——原本接受 1 起的值，⚠️ 設了小於 1024 的部署會啟動失敗。`GET /v1/status` 新增 `capabilities`，Go client 以 `Status.SupportsRender()` 判斷能否送 `render`，並檢查 `rendered` 路徑。chart 新增 `confDir.configSubdir`（預設 `""`；每段只接受 `A-Z a-z 0-9 . _ -`）：`init --deploy kustomize` 的 repo 設成 `conf.d`。tenant-api 在直寫與 PR 模式（單筆與批次）的每筆寫入都向產生器要切片，與 conf.d 的變更放進同一個 commit；產生器映像沒有 `render` 能力時 tenant-api 不就緒（`tenant_api_policy_available` 為 0），寫入回 503 `generator_too_old`。
