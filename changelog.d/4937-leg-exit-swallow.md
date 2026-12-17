---
section: Changed
topic: ci
issues: [4937]
created: 2026-12-17T23:54:55+00:00
---
- **必要 gate 等待的 job 不得在步驟裡吞掉結束碼（ci；[#4937](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4937)）**：`|| true`、`|| :`、`set +e`、`set +o errexit` 是 `continue-on-error` 的 shell 寫法，原本只在 aggregate gate 的判決腳本裡擋；現在 gate 決策路徑上每個 job 的每個 `run:` 步驟（含本地 composite action 的步驟）都擋。唯一放行的形狀是失敗前印診斷：吞完的下一個指令是 `exit 1`～`exit 255`。這些步驟的 `shell:` 也只收未指定、`bash` 或 `sh`：自訂的 `bash {0}` 不帶 `-e`，等於不寫字的 `set +e`。代價是盡力而為的清理步驟（`kind delete cluster || true`）在這些 job 上同樣會被擋。違反時 `test_ci_aggregate_gate_contract.py` 點名 job、步驟與行。
