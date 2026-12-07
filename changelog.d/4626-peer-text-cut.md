---
section: Changed
topic: tools
issues: [4626]
created: 2026-12-07T19:30:00+00:00
---
- **對端自己說的錯誤一律清理並截到 200 字元（tools；[#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)）**：Prometheus 回 `status: error` 時的 `error`、OPA 拒絕跟隨的 redirect `Location` 與錯誤回應、registry 的 `errors[].code`、VictoriaLogs／VictoriaMetrics 請求失敗的文字，先前整段原樣放進錯誤訊息（實測 3000 字元照印，`--json` 與文字模式各 17 種情境）。現在一律經 `_lib_label.peer_text`：控制字元印成 `?`、併成一行、超過 200 字元截斷並以 `…` 標示，與連線錯誤的處理同一套。
