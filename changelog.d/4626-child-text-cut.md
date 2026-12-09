---
section: Fixed
topic: da-tools
issues: [4626]
created: 2026-12-09T19:40:00+00:00
---
- **子程序自己說的話給人看時，改經共用的截法（da-tools；[#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)）**：`--apply` 讀取或替換 ConfigMap 失敗、`federation-keygen` 的 openssl 失敗、外部引擎（helm、promtool…）沒有結論，以及 generator service 自我檢查讀 `--repo` 失敗時，原本把 kubectl、git、openssl 的 stderr 原樣轉印，或各自截成 300／500／2000 字元。現在多行的保留最後 4000 字元並標示省略多少，kubectl 的先去掉 client-go 的 log；引擎輸出不是 JSON 時改為一行、最多 200 字元。`grafana-import` 的 kubectl apply 失敗改顯示 kubectl 的原因（略過 client-go log 與 `Warning:` 行），不再只取開頭 60 字元；`config-diff` 引用 da-guard／route generator 最後一行時也截成一行。generator service 自我檢查的 log 仍只讀子程序 stderr 的前 1024 bytes。
