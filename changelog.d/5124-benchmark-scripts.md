---
section: Fixed
topic: benchmark
issues: [5124]
created: 2026-12-24T20:10:00+00:00
---
- **benchmark 腳本四處（開發工具；[#5124](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5124)）**：
  - `benchmark.sh --reload-bench` 移除 `--apply` 那一步與輸出欄位 `apply_e2e_ms`。它呼叫的路徑不存在、錯誤又被吞掉，數字是失敗所花的時間；而且它套的是 repo 自帶的範例樹，真的執行會用範例租戶的路由蓋掉叢集設定。
  - `make bench-e2e` 在收掉容器之前，把每個服務的 log 存到 `tests/e2e-bench/bench-results/`，成功與失敗都存；CI 被取消或逾時時由 workflow 補存。以前 workflow 一律在腳本收掉容器之後才取，跑完的那幾次檔案是空的。
  - `NO_SMOKE_ABORT`、`POLL_INTERVAL_S`、`POLL_TIMEOUT_S` 現在會傳進 e2e driver 的容器，以前設了沒有作用。
  - e2e 彙總在開火那側沒有任何有效樣本時，校準閘門回 `pending`；以前把沒量到的 P95 當成 0，判成 `failed` 並要人作廢基準。
