---
section: Changed
topic: lint
issues: [4457, 4465]
created: 2026-12-05T12:21:00+00:00
---
- **代號 lint 的 Markdown 範圍改為預設全掃、只列例外類別（lint；[#4457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4457)、[#4465](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4465)）**：`check_codename_leak.py` 與 `check_codename_gate.py` 不再用手寫的檔案清單，而是掃 repo 內所有受追蹤的 Markdown 檔（mkdocs 認得的副檔名、不分大小寫，含 `.en.md`），只排除附理由的內部類別（`docs/internal/**`、`changelog.d/`、`CHANGELOG*`、agent 指示檔、`tests/`、`third_party` 等）；新增的 md 自動進範圍，helm chart README、`SECURITY.md`、`try-local/README.md`、`tools/portal/README.md` 等因此開始受檢。portal 執行時讀的 `docs/assets/*.json`（`fetchPageData('…')` 與頁面直接 `fetch` 的 `flows.json`）也納入掃描，清單由原始碼推出，讀不出檔名的載入點一律結束碼 2；指向該模組命名空間的 binding 只允許 `ns.名稱` 與 `ns['字面值']`，當值傳遞、解構、`Reflect`／`Object.*` 等其他用法同樣結束碼 2。出貨原始碼裡模組名不是字串字面值的 `import()`／`require()`，以及直接呼叫的 `eval`／`Function`，一律結束碼 2；`require` 只允許寫成 `require('<字面值>')` 的直接呼叫，其他引用皆同。只讀 bundle 實際收進的原始碼與 portal 的 HTML 頁面，改到頁面也會觸發 hook。`docs/internal/test-coverage-matrix.md` 移出公開文件站的導覽列（頁面仍會建置、連結照常可用），`docs/internal/**` 從此一律不進導覽列，由測試把關。
