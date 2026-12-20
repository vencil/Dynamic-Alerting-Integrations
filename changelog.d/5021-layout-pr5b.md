---
section: Added
topic: dx
issues: [5021]
created: 2026-12-20T06:15:37+00:00
---
- **四支新守衛：腳本要有執行入口、死碼 ratchet 擴到全 repo、Makefile 執行的路徑要存在、`_lib.sh` 函式要有呼叫端（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：`orphan-lint-check` 改成檢查 `scripts/` 底下每支可執行檔（exec bit 或 shebang），沒有 Makefile、pre-commit、workflow、`.claude/settings.json`、元件、其他腳本或測試執行它就紅；只能手動跑的寫進 `lint-exemptions.toml` 的整檔 `orphan-lint` 條目（原本的檔內 ALLOWLIST 刪除）。vulture ratchet 新增全 repo Python 的一輪（`tests/ops/repo_deadcode_allowlist.txt`）。新測試擋 Makefile recipe 執行不存在的檔案，以及 `scripts/_lib.sh` 沒人呼叫的函式。CI Lint 只在 ci.yml 某步驟真的強制執行一支 hook 時才把它讓給那一步（帶 `if:`、`continue-on-error` 或 `|| true` 的呼叫不算）。
