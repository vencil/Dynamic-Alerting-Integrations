---
section: Changed
topic: ci
issues: [5052]
created: 2026-12-20T17:19:46+00:00
---
- **CI 效能：Exporter Capture 收成一個 job、promtool 規則測試平行跑、Go build cache 不再累積舊物件（[#5052](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5052)）**：
  - `Exporter Capture` 不再每個 pack 開一條 matrix leg，改由 `exporter_capture_runtime.sh --all` 在 `Exporter Capture — run` 一個 job 內依序跑 registry 列出的每個 pack；一個 pack 失敗不中斷其餘 pack，log 以 pack 分段，最後列出每個 pack 的結束碼。必要檢查名稱 `Exporter Capture` 不變。
  - `Lint Rule Packs` 的 `promtool test rules` 依 CPU 核數平行跑，跑完依檔名順序印出各檔輸出，列出每個失敗的檔，不再停在第一個失敗。
  - `go-build-cache.yaml` 存檔前刪掉這次建置沒用到的 build cache 檔，各 job 還原的 cache 不再隨推送次數變大。
