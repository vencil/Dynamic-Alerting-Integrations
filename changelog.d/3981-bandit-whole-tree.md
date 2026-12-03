---
section: Changed
topic: ci
issues: [3981]
created: 2026-12-03T16:57:33+00:00
---
- **bandit 掃整棵樹（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）**：`security-audit.yaml` 原本只掃 `scripts/tools` 與 `components/da-tools`，`scripts/ops`、`scripts/session-guards`、`helm/` 的 Python 從沒被掃過。現在是 `bandit -c .bandit -r .`，不掃的只有 `.bandit` 的 `exclude_dirs`（加入 `node_modules`）；`tests/shared/test_bandit_scope.py` 解析 workflow 守住這個範圍。擴大後的 6 筆：`fuse_plumbing_commit` 的暫存 index 不再寫死 `dir="/tmp"`，改用系統暫存目錄；其餘 5 筆（可執行檔設 0o755、固定路徑的 marker 與容器內 stamp）以 `# nosec B<ID>` 逐行附理由。
