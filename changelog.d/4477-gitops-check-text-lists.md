---
section: Fixed
topic: confd-family
issues: [4477]
created: 2026-12-05T13:56:12+00:00
---
- **`da-tools gitops-check local` 的文字輸出列出清單型細節（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：沒有 `--json` 時，只印數字與字串的細節，清單整個被略過——`--kustomize-base` 遇到做不成 ConfigMap key 的路徑只印「N 個路徑做不成 key」而不點名、`not_read` 也看不到是哪些檔。現在每個清單項目各印一行；訊息本身已逐一列出的 `missing`／`extra` 不重複印（`--json` 不變）。
