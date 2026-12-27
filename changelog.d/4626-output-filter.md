---
section: Changed
topic: tools
issues: [4626]
breaking: true
created: 2026-12-07T15:09:11+00:00
---
- **⚠️ 工具寫到 stdout／stderr 的字一律經過濾：控制字元印成 `?`，GitHub Actions 上偽造的 workflow 命令失效（tools；[#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)）**：對端錯誤、子行程 stderr、`da-tools guard`／`parser` 轉印的 Go binary 輸出先前原樣印出，可改終端標題、清畫面，或在 CI log 偽造 `::error::`。現在 TAB、LF 以外的 C0、DEL、C1 印成 `?`；`GITHUB_ACTIONS=true` 時行首 `::`、行中 `##[` 前插 U+200B。給程式讀的輸出不改寫：JSON 文件（`--json` 與寫成檔案的）把 DEL、C1 與 `##[` 的 `[` 寫成 `\u` 跳脫，解析結果不變。**Breaking**：`dx-run` 轉印的顏色碼印成 `?`；`baseline_discovery.py` 進度改為每個採樣一行；非 JSON 的 `-o -` 含控制字元時與檔案不再逐位元組相同；`guard`／`parser` 的 binary 不再直連終端，其 stdout 與 stderr 的先後不保證。
