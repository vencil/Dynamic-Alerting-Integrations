---
section: Added
topic: tenant-api
issues: [4570]
created: 2026-12-13T00:48:42+00:00
---
- **產生器容器可一併回傳 conf.d 切片，tenant-api chart 支援 conf.d 在 repo 子目錄（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`generator-service` 的 `POST /v1/validate` 新增可省略的 `render`；判定 `pass` 且鍵的判決完成時，`rendered` 帶 `da-guard confd-split --render-config` 對判定那棵樹切出的檔（render 設定檔取 base commit 裡 `--config-subdir` 上一層的 `da-render.yaml`），切不成回 `rejected`／`render_config` 或 `unshippable`（不可重試）。⚠️ base commit 的 `.gitattributes` 須把 conf.d、render 設定檔與切片釘成 `-text`（或 `text eol=lf`），否則回 `render_config`（不讀使用者與系統層級的屬性檔）；`check-attr --source` 跑不了（git 早於 2.40）是 `tool_fault`，自檢也驗，`--repo` 的 `info/attributes` 在作答時自檢回 `foreign_attributes`。結果超過 `--max-result-bytes` 回 `rejected`／`too_large`；該值上限 16 MiB（tenant-api 讀得下的大小），超過拒絕啟動。`GET /v1/status` 新增 `capabilities`，Go client 以 `Status.SupportsRender()` 判斷能否送 `render`，並檢查 `rendered` 路徑。chart 新增 `confDir.configSubdir`（預設 `""`；每段只接受 `A-Z a-z 0-9 . _ -`）：`init --deploy kustomize` 的 repo 設成 `conf.d`。tenant-api 寫入時使用切片在後續 PR。
