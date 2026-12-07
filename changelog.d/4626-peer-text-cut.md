---
section: Changed
topic: tools
issues: [4626]
created: 2026-12-07T19:30:00+00:00
---
- **對端自己說的錯誤一律清理並截到 200 字元（tools；[#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)）**：Prometheus 回 `status: error` 時的 `error` 與格式錯誤回應裡的 label key、OPA 拒絕跟隨的 redirect `Location` 與錯誤回應（逐行截，仍保留「另有 N 行」）、registry 的 `errors[].code`、token service realm、`Content-Type` 與分頁連結、notification-tester 收到的 HTTP reason、VictoriaLogs／VictoriaMetrics 與 chaos-soak `/metrics` 請求失敗的文字，先前整段原樣放進錯誤訊息。現在一律經 `_lib_label.peer_text`：控制字元印成 `?`、併成一行、超過 200 字元截斷並以 `…` 標示，與連線錯誤的處理同一套。inject-waveform 的 harness 斷言保留頭 200、尾 1600 字元、截中間（vmalert 致命原因在其 stderr 尾端）。
