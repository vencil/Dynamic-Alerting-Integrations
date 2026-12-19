---
section: Changed
topic: dx
issues: [5021]
created: 2026-12-19T16:00:00+00:00
---
- **開發設定的手抄清單改由單一來源導出（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：Node 版本以根目錄 `.nvmrc` 為準，所有 `actions/setup-node` 改讀 `node-version-file: .nvmrc`，dev container、session-start 與 portal 映像的 Node major 都對照它。dev container 的容器名與工作目錄只寫在 `.devcontainer/devcontainer.json`（新增明確的 `workspaceFolder`／`workspaceMount`，工作目錄不再隨本機 clone 的資料夾名變動），`dx-run` 與 `make dc-*` 從那裡讀。契約測試的版本只釘在 `requirements/ci-constraints.txt`。`make <name>-build` 改由 `go-binaries.txt` 產生（新增 `make da-parser-build`），`make dc-go-test` 的 module 清單改由 git 追蹤的 `go.mod` 導出（`bench-canary` 因此也納入）。與 pre-commit hook 同名的 `make *-check` 目標改為直接執行該 hook（需要 `pre-commit`）。
