---
section: Added
topic: tenant-api
issues: [4212, 4489]
created: 2026-11-28T12:00:00+00:00
---
- **租戶日誌投影的選擇加入旗標 `_log_projection` 與產生器 `tenant-api log-projection`（ADR-021；[#4212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4212)）**：conf.d 新增保留鍵 `_log_projection`（`enable`／`disable`，預設 `disable`；租戶檔、根目錄平台檔的 `tenants:` 與租戶引用的 profile 都讀，租戶檔優先；其他寫法不投影）。`tenant-api log-projection render|run` 把帳本有 AccountID **且**旗標開著的租戶，填進 `helm/vector` 產生的樣板，寫成 Vector 的租戶投影設定：帳本與可見度紀錄用 tenant-api 自己的解析函式讀，conf.d 用 exporter 的載入器讀，產生器只填資料、不寫 VRL。`run` 讀不到輸入時保留上一份；結果寫進一個既有的 ConfigMap（`--out-configmap`），以讀到的版本做 compare-and-swap；寫過的租戶 → AccountID 記在同一個 ConfigMap，號碼被改或被別的租戶拿去時整次拒收；設定帶自身的雜湊（`__DA_CONFIG_HASH__`），並輸出 `da_log_projection_*` metrics。結果超過 ConfigMap 的 1 MiB（以 API server 的算法計）時不送出、以 `refused_total{reason="too_large"}` 計，`output_bytes` 每次都量，告警 `LogProjectionOutputNearLimit` 在 85% 預警（[#4489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489)）。`helm/vector` 以獨立的 Deployment 執行它（`logProjection`，見 vector 的條目）。
