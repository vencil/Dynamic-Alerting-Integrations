---
section: Fixed
topic: ci
issues: [4508]
created: 2026-12-06T13:30:00+08:00
---
- **`Exporter Capture (jvm)` 不再因 Maven Central 限流而紅（ci；[#4508](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4508)）**：jvm pack 的 13 個 jar 原本每次都從 Maven Central 下載，CI runner 的共用出口被限流時第一個請求就回 429，這條必要檢查約一成會紅。現在 jar 以 `<sha256>.jar` 放在 repo 的 `scripts/ops/exporter_capture/<pack>/jars/`（約 1.8 MB），capture 只從那裡取檔並比對 registry 釘的 sha256，CI 不連任何 Maven 來源；缺檔或內容不符即 rc 2 並點名。改了 registry 的 `jars:` 後跑 `make exporter-capture-jars` 抓檔、再 commit 該目錄；測試要求目錄內容與 registry 完全一致。
