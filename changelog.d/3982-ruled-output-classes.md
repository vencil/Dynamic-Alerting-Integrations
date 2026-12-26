---
section: Changed
topic: da-tools
issues: [3982]
created: 2026-11-18T17:00:00+00:00
---
- **`generate_tenant_metadata --output` 依 owner 裁決分類（[#3982](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3982)）**：`generate_tenant_metadata --output` 是 artifact——照舊原子取代，權限照 checkout 的樣子（可執行檔保留 `0755`，以前一律 `0644`）；`--output -` 與空值結束碼 `2`（要 stdout 就不給 `--output`，要名為 `-` 的檔傳 `./-`）；FIFO、`/dev/null` 等裝置、目錄，以及 stdin／stdout／stderr 已導向該檔（`< F`、`> F`、`2> F`）時，在寫入前、`--check` 讀取前就結束碼 `2`（以前 FIFO 與 `--check` 會卡住，`/dev/null` 結束碼 `0`）。`migrate_credentials --manifests-out` 的目錄改經共用的 `ensure_dir(mode=0o700)` 建立，權限與訊息不變。
