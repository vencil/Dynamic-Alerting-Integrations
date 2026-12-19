---
section: Fixed
topic: ci
issues: [5021]
created: 2026-12-19T14:42:56+00:00
---
- **孤兒文件檢查真的會跑了，manual hook 也要有 CI 執行點（ci；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：`orphan-doc-check` 原本只在 manual stage，CI 與 make 都不跑，現況已有 11 份孤兒文件。現在改為 auto stage、接進 `make lint-docs`（因此 CI 的 lint-docs job 也跑），掃描範圍改用 `git ls-files`（不再看到 gitignore 的本機檔），指向本 repo GitHub 網址與目錄的連結也算數；11 份孤兒都補上連結（vendored 的 yaml.v3 README 列入忽略）。`tests/lint/test_precommit_ci_ledger.py` 的規則延伸到 manual stage hook：每支要嘛在 workflow 逐名呼叫、要嘛登記在帳本，`path-metadata-consistency-check` 因此加進 CI 的 Lint job。
