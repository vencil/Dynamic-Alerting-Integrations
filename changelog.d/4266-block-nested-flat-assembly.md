---
section: Changed
topic: confd-family
issues: [4266]
created: 2026-12-02T08:32:43+08:00
---
- **⚠️ breaking：扁平的部署組裝遇到子目錄裡 exporter 會讀的檔時擋下（`make configmap-assemble`、`make sharded-assemble`、`da-tools init --deploy kustomize`；[#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)）**：ConfigMap 的 key 表達不出子目錄，CI 的工具卻讀整棵樹；以前只印 WARN、照常產出，子目錄租戶有路由、沒有閾值。現在結束碼 1（經 `make` 時 make 回 2）、stderr 具名前 5 個（其餘 `(+N more)`）、什麼都不寫（`--check`、`--dry-run` 同；`assemble_config_dir` 每個不平的來源都具名，`--json` 為 `status: nested_config`）。判定取自 `da-guard parse-tree`：只有路由產生器讀的子目錄檔與 `.` 開頭的目錄不算。init 產生的 kustomize pipeline 在 validate 多一步 `da-tools gitops-check local --dir <conf.d> --flat`（新旗標，同一判定），之後才加進子目錄的檔會擋在 apply 前；image 的 gitops-check 沒有 `--flat` 時這一步失敗並提示升版，不會略過——下一版 tools 發布前，從 repo HEAD 跑 init 產生的 pipeline（釘 `da-tools:v2.9.0`）就會停在這裡。升級前把那些檔搬到 conf.d 頂層（子目錄 `_defaults.yaml` 併進它套用的租戶檔），不要把子目錄拆成獨立來源組裝（會丟掉根目錄 `_defaults.yaml`）。`ALLOW_SAMPLE_CONFDIR=1` 下的整棵範例樹因為有 `examples/` 也會被擋。
