---
section: Fixed
topic: ci
issues: [4508]
created: 2026-12-06T13:30:00+08:00
---
- **`Exporter Capture (jvm)` 不再在 CI 下載任何 jar（ci；[#4508](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4508)）**：jvm pack 的 13 個 jar（約 1.8 MB）以 `<sha256>.jar` 放進 `scripts/ops/exporter_capture/jars/`，capture 只從 repo 取檔並比對 registry 釘的 sha256，Maven Central 限流不再讓這條必要檢查變紅。先前的 CI cache 與 GCS 鏡像改法已移除。registry 的 `jars:` 改了之後，跑 `make exporter-capture-jars`：缺的檔從 Maven Central 下載並比對 sha256，registry 不再列的檔刪掉；目錄與 registry 不一致時 pytest 會紅。
