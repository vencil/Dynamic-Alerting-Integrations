---
section: Fixed
topic: ci
issues: [4508]
created: 2026-12-06T13:30:00+08:00
---
- **`Exporter Capture (jvm)` 不再因 Maven Central 限流而紅（ci；[#4508](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4508)）**：jvm pack 的 13 個 jar 原本每次都從 Maven Central 下載，CI runner 的共用出口被限流時第一個請求就回 429，這條必要檢查約一成會紅。現在 jar 以 sha256 為檔名存進 CI cache，命中時完全不碰網路；cache 沒有的才下載，先從 Maven Central 的 GCS 鏡像、再回 Central，每個來源拿到的檔案都必須符合 registry 釘的 sha256（不符即 rc 2 並點名來源）。cache 只保留這個 pack 目前的 jar。
