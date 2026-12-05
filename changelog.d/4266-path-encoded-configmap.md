---
section: Changed
topic: confd-family
issues: [4266, 4477]
created: 2026-12-02T08:32:43+08:00
---
- **⚠️ breaking：分層的 conf.d 可以部署——子目錄的檔以路徑編碼的 ConfigMap key 出貨，exporter 載入時解碼（[#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)）**：`make configmap-assemble` 與 `da-tools init --deploy kustomize` 把子目錄的檔放在「`/` 寫成 `..`」的 key 下（`team/db-x.yaml` → `team..db-x.yaml`），加標記 key `.da-confd-encoding`；以前只印 WARN、子目錄租戶不在 ConfigMap 裡。chart 新值 `thresholdConfig.pathEncoded` 預設開啟（exporter 新旗標 `-config-decode-dir`、多一個 emptyDir）；關掉時帶標記的掛載具名拒收；watch 路徑上拒收與解碼失敗各計 `da_config_scan_failures_total{reason="encoded_mount"}`／`{reason="mount_decode"}`（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）。做不成 key 的路徑結束碼 1、逐條具名；平的樹產出不變。init 產生的 pipeline 以 `gitops-check local --kustomize-base` 擋下 `files:` 與 conf.d 不一致。`sharded-assemble` 輸出保留子目錄。新增 `da-guard confd-encode` / `confd-decode`。
