---
section: Added
topic: exporter
issues: [4414]
created: 2026-12-02T00:00:00+00:00
---
- **設定載入或重載失敗時有狀態指標與告警，單檔模式也涵蓋（[#4414](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4414)）**：新增 `da_config_last_reload_successful`，三種模式都設：最後一次載入或重載提交了設定、或來源與已提交的相同時為 1，失敗時為 0（單檔模式是檔案讀不到或解析不了，目錄模式是掃描失敗或重載回傳錯誤），修好或改回原內容後回 1。告警 `ConfigReloadFailing`（warning，`== 0` 持續 10 分鐘，多個 replica 以 `min` 收斂，任一個失敗就響、只響一次）。先前單檔模式的檔案壞掉時，exporter 照送舊設定，只有 log，沒有任何指標。
