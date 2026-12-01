---
section: Changed
topic: lint
issues: [4369]
created: 2026-11-29T10:25:42+08:00
---
- **`codename-leak-check` 也掃 portal 的介面文字，且只看使用者看得到的部分（lint；[#4369](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4369)）**：`tools/portal/src` 的 `.js`／`.jsx`／`.ts`／`.tsx` 納入預設掃描範圍，以 portal 自己 lockfile 釘的 TypeScript parser 解析，只檢查字串、template 文字、JSX 文字與 JSX 屬性字串；註解（`//`、`/* */`、JSDoc）與檔頭 front matter 不檢查，front matter 的剝除沿用 build 的 `stripFrontmatter`。diff 模式下，字面值的任一行是新增行就整段檢查；含替換的 template 以整個 template（從開頭到結尾的反引號）為一段。沒有 node、或 portal 底下沒裝 typescript（`make portal-deps`）時以結束碼 2 結束，不會略過。pre-commit hook 的 `files:` 改為與腳本的 `DEFAULT_SCAN_PATHS` 一致（原本的手寫清單只涵蓋其中少數幾項），兩者由測試對全部受追蹤檔案逐一比對。Layer 2 的 `codename-gate-check` 逐行讀檔，因此略過這些 portal 原始碼。
