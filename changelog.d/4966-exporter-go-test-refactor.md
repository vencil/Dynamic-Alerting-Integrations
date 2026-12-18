---
section: Changed
topic: exporter
issues: [4966]
created: 2026-12-18T17:12:46+00:00
---
- **threshold-exporter 的 Go 測試收緊 lint 並統一 golden 重生開關（[#4966](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4966)）**：模組的 golangci-lint 不再對 `_test.go` 豁免 errcheck，並開 `thelper`、`usetesting`、`tparallel`、`copyloopvar`。pkg/config 與 pkg/parsetree 的四個 golden 重生環境變數（`DA_REGEN_*_MATRIX`、`UPDATE_PARSE_TREE_CATEGORIES`）收成一個 `UPDATE_GOLDEN=1`，與 da-guard 既有的同名開關一致。測試裡改寫全域 log、全域旗標與以 sleep 等待的地方，改走 logger seam、參數注入與假時鐘。註解守衛新增兩條：註解提到的 `.go` 檔必須存在於模組（模組外的檔名列入 allowlist），且不得寫檔名加行號。
