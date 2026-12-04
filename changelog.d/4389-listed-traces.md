---
section: Changed
topic: ci
issues: [4389]
created: 2026-12-04T07:00:00+00:00
---
- **`component-docker-build`、`forge-e2e-github`、`image-ref-resolve` 的 trace 補上列過的目錄（ci；[#4389](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4389)）**：三支的量測早於 `listed` 紀錄，新增檔到它們的 job 列過的目錄時不會觸發，assert 也略過目錄檢查。現在以 CI 上各 leg 的 `assert --out` 檔 `merge` 回 `.github/path-traces/`，paths 多出 `<dir>/*`，`LISTINGS_NOT_RECORDED` 清空。⚠️ 觸發次數照實增加：`component-docker-build` 有三條 leg（da-portal、threshold-exporter、try-local-generator）量到列了 repo 根目錄，所以 paths 多了 `*`，改動根目錄的任何檔都會觸發它。`forge-e2e-github` 的 `setup-go` 改為 `cache: false`：原本它找不到根目錄的 `go.sum`、cache 從未生效，卻因此列了根目錄；這支 job 帶 secrets，本來就不該讀寫共用 cache。
