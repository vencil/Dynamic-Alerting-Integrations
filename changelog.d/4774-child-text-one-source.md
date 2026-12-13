---
section: Changed
topic: tools
issues: [4774]
created: 2026-12-13T08:00:00+00:00
---
- **子程序文字的一行原因統一截法（tools；[#4774](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4774)）**：工具給人看的子程序一行原因都經 `_lib_label` 截到 200 字元，控制字元換成 `?`。kubectl 失敗原因原本截 300 字元，改為 200。原本不截的幾處現在會截：da-guard 的拒絕原因（`config-diff` 頭尾都留、截中段，原因在頭、檔名在尾；parse-tree 等 da-guard 子命令的拒絕併成一行、最多 4000 字元，保留結尾）、讀取器（da-read、da-crdecode）的拒絕原因（最多 4000 字元：路徑、原因與 kubectl 的話都留）、generator service 拒收 `--repo` 時 git 的話，以及 `explain-route` 的 amtool 失敗輸出。generator service 自我檢查的 log 原本只記 stderr 開頭 1024 bytes，改記結尾 4000 字元，原因在那裡。結束碼不變。
