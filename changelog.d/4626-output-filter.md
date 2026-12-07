---
section: Changed
topic: tools
issues: [4626]
created: 2026-12-07T15:09:11+00:00
---
- **⚠️ 工具寫到 stdout／stderr 的字一律經過濾：控制字元印成 `?`，GitHub Actions 上偽造的 workflow 命令失效（tools；[#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)）**：Prometheus、registry 的錯誤訊息、kubectl 等子行程的 stderr 先前原樣印出，可改終端標題、清畫面，或在 CI log 偽造 `::error::` 等命令。現在 TAB、LF 以外的 C0、DEL、C1 一律換成 `?`；`GITHUB_ACTIONS=true` 時，會被 runner 當命令讀的行（行首 `::`、行中 `##[`）插入 U+200B 失效，工具自己的標註經 `workflow_command()` 不受影響。**Breaking**：`dx-run` 轉印容器內指令的輸出時顏色碼印成 `?`；`-o -` 寫到 stdout 的內容若含控制字元，與寫成檔案不再逐位元組相同。
