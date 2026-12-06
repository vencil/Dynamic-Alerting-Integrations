---
section: Added
topic: release
issues: [4477]
created: 2026-12-05T13:05:07+00:00
---
- **`make pre-tag` 檢查 threshold-exporter chart 預設傳給 exporter 的旗標，它釘的映像認得（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：新目標 `chart-image-flags` 以預設值渲染 chart，取 exporter 容器 `args` 的每個旗標，對照所釘映像（`image.tag`，空的時候是 `v<appVersion>`）在 `exporter/v<tag>` 的原始碼；還沒打 tag 而且就是本版 chart version 時讀 HEAD。`thresholdConfig.pathEncoded` 預設開啟，`appVersion` 若停在不認得 `-config-decode-dir` 的版本，預設安裝的 pod 會一啟動就退出，這一步在打 tag 前點名它；`release.yaml` 的 exporter 發布 job 在打包 chart 前再跑一次，沒跑 pre-tag 就推的 tag 也發不出這種 chart。
