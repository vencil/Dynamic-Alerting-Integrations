---
section: Changed
topic: confd-family
issues: [4266]
created: 2026-12-02T08:32:43+08:00
---
- **⚠️ breaking：扁平的部署組裝遇到子目錄裡 exporter 會讀的檔時擋下（`make configmap-assemble`、`make sharded-assemble`、`da-tools init --deploy kustomize`；[#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)）**：ConfigMap 的 key 表達不出子目錄，這三種組裝只帶得走 conf.d 頂層的檔，而 CI 的工具讀整棵樹。init 只在產生當下擋得到；它產生的 GitHub／GitLab pipeline（`--deploy kustomize`）在 validate 多一步 `da-tools gitops-check local --dir <conf.d> --flat`（新旗標，同一個判定），之後才加進子目錄的檔讓 validate 失敗、apply 不跑。以前遇到子目錄租戶或子目錄 `_defaults.yaml` 只印 WARN、照常產出，子目錄租戶在 Alertmanager 有路由、在 exporter 沒有閾值。現在一律結束碼 1（經 `make` 執行的兩個目標由 make 回 2）、stderr 具名前 5 個（其餘 `(+N more)`）、什麼都不寫（`--check`、`--dry-run` 也一樣；`assemble_config_dir` 每個不平的來源都具名，`--json` 的 `status` 為 `nested_config`、`sources` 逐一列出）。判定取自 `da-guard parse-tree` 的列檔：只有路由產生器讀的子目錄檔與 `.` 開頭的目錄不算。升級前把那些檔搬到 conf.d 頂層（子目錄 `_defaults.yaml` 併進它套用的租戶檔）；不要改成把每個子目錄當成獨立來源組裝——那樣會丟掉根目錄的 `_defaults.yaml`，子目錄的 `_defaults.yaml` 變成同層每個租戶的預設值。`ALLOW_SAMPLE_CONFDIR=1` 之下的整棵範例樹因為有 `examples/` 也會被擋。讓 ConfigMap 帶得動目錄結構、解除這道擋的工作追蹤在同一張票。
