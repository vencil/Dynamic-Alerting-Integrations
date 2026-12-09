---
section: Fixed
topic: da-tools
issues: [4626]
created: 2026-12-09T19:40:00+00:00
---
- **子程序自己說的話給人看時一律經過同一個截法（da-tools；[#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)）**：`--apply` 讀取或替換 ConfigMap 失敗、`grafana-import` 的 kubectl apply 失敗、`federation-keygen` 的 openssl 失敗、外部引擎（helm、promtool…）沒有結論，以及 generator service 自我檢查的 log，原本把 kubectl、git、openssl 的 stderr 原樣轉印、或各自截成 60／2000 字元。現在多行的保留最後 4000 字元並標示省略了多少，kubectl 的先去掉 client-go 的 log；表格欄這類單行的保留開頭 200 字元，以 `…` 標示截斷。
