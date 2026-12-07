---
section: Fixed
topic: da-tools
issues: [4621]
created: 2026-12-06T23:32:47+00:00
---
- **cutover：kubectl 沒得到叢集的回答（連不上、憑證、kubeconfig）或被 RBAC 拒絕改為結束碼 2（da-tools；[#4621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4621)）**：先前這幾種情況都被當成 cutover 步驟失敗（結束碼 1）；現在與 Prometheus 連不上一樣是呼叫端環境錯誤（2）：kubectl 沒印出叢集的回答（`Error from server …`）的失敗一律如此，credential plugin 沒裝、壞掉的憑證或 token 檔也算。叢集有回答的拒絕（admission webhook 或 ValidatingAdmissionPolicy，即使回 403；5xx）維持 1。⚠️ 第一個 kubectl 步驟就因此失敗時，`--json-output` 的 stdout 是空的（一步都沒完成，先前印一份 `success: false` 的文件）；之後的步驟才失敗則照舊印出已完成的步驟。stderr 的 `Reason:` 改為 kubectl 的整段 stderr（去掉 client-go 的 log，含多行的），控制字元換成 `?`。
