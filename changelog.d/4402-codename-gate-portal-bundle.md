---
section: Changed
topic: lint
issues: [4402]
created: 2026-12-02T08:19:56+08:00
---
- **兩層代號 lint 對 portal 只掃會出貨的檔，Layer 2 也改讀使用者看得到的文字（lint；[#4402](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4402)）**：`codename-leak-check`（Layer 1）與 `codename-gate-check`（Layer 2）的 portal 掃描範圍改由 esbuild metafile 的 inputs 決定（`node tools/portal/build.mjs --inputs`）：被 import 進 bundle 的 JSON 資料檔納入，檢查每個字串，物件的 key 也算；`tools/portal` 底下的 README、`CLAUDE.md` 等不出貨的開發者文件不再掃描（`tools/portal/README.md` 因此移出範圍）。portal 從 repo 其他地方 import 的檔、symlink 指向的檔也一樣出貨，一併掃描；Layer 1 的 diff 模式對出貨的檔整檔檢查，本 PR 才首次 import 進 bundle 的舊檔也會被擋。inputs 取不到時兩層都以結束碼 2 結束，不會當成沒有東西要掃；inputs 裡有 repo 以外的檔、帶 `?`／`#` 後綴或 `data:` URL 的 import，或出貨的檔不是 UTF-8 時同樣是結束碼 2。Layer 2 原本略過 portal 原始碼，現在與 Layer 1 共用同一套 parser，註解與 front matter 不算，字串、template 與 JSX 文字套用 glossary 的內部代號規則。`codename-gate-check` 的 `files:` 原本是 `^docs/.*\.md$`，與腳本實際掃描的範圍不一致，改為與 `codename-leak-check` 相同、由 `DEFAULT_SCAN_PATHS` 推得，兩支 hook 都由測試對全部受追蹤檔案雙向比對。portal 介面裡 6 處內部代號（遷移步驟說明與元件健康儀表板副標題）改為使用者看得懂的文字。
