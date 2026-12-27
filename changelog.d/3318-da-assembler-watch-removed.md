---
section: Removed
topic: tools
issues: [3318]
breaking: true
created: 2026-12-16T19:00:00+00:00
---
- ⚠️ **`da_assembler` 移除監聽模式，只剩一次性渲染（[#3318](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3318)）**：不帶 `--render-cr` 也不帶 `--once` 的執行原本會持續監聽 `ThresholdConfig`，現在是用法錯誤（結束碼 2，訊息點名移除原因）。監聽模式只回應事件、不回頭對帳：停機期間刪掉的 CR 留下的檔永遠不刪、conf.d 被拒寫那一輪略過的事件不補做、resourceVersion 過期（410 Gone）時一直用舊值重連；而它本來就不是部署路徑（ADR-403），也沒有任何部署跑它。`k8s/crd/assembler-rbac.yaml`（給監聽 controller 的 ServiceAccount 與權限）一併刪除，`make assembler-install-crd` 只裝 CRD；`--once` 以執行者的 kubeconfig 身分（在 pod 內則是該 pod 的身分）列 CR 與更新 status。`--once` 不刪已從叢集消失之 CR 的檔，那些檔要手動移除。`--once` 收到 SIGINT／SIGTERM 時不再處理下一個 CR，並以該訊號結束（原本會照樣跑完全部、以 0 結束）；只送給本行程的訊號會等手上這個 CR 寫完，Ctrl-C 則會連 da-guard 一起中斷，那個 CR 記為 Error。日後若要 kubectl 原生介面，做成 tenant-api 內嵌的監聽模式，須滿足的三個條件（明確的擁有清單、定期重新對帳、兩種 410 都重新 list）記在 ADR-403。
