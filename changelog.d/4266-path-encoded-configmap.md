---
section: Changed
topic: confd-family
issues: [4266]
created: 2026-12-02T08:32:43+08:00
---
- **⚠️ breaking：分層的 conf.d 可以部署——子目錄的檔以路徑編碼的 ConfigMap key 出貨，exporter 載入時解碼（[#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)）**：`make configmap-assemble` 與 `da-tools init --deploy kustomize` 把子目錄裡的檔放在「`/` 寫成 `..`」的 key 下（`team/db-x.yaml` → `team..db-x.yaml`），另加標記 key `.da-confd-encoding`；以前只印 WARN、子目錄租戶不在 ConfigMap 裡。這樣的 ConfigMap 要以 chart 值 `thresholdConfig.pathEncoded=true` 部署（exporter 新旗標 `-config-decode-dir`）；沒開的 exporter 具名拒收、保留上一份設定。做不成 key 的路徑（某段含 `..`、以 `.` 開頭或結尾、只差大小寫）結束碼 1、逐條具名。平的樹產出不變。`make sharded-assemble` 的輸出目錄保留來源的子目錄。新增 `da-guard confd-encode` / `confd-decode`；`validate-config` 讀到編碼的掛載會先解碼。
