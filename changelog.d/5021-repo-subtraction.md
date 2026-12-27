---
section: Removed
topic: dx
issues: [5021]
breaking: false
created: 2026-12-19T14:39:30+00:00
---
- **移除沒有呼叫端的開發設定、腳本與 make target（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：FUSE／Cowork 逃生門退役——`make fuse-commit`、`fuse-locks`、`fuse-reset`、`install-fuse-gitconfig`、`commit-bypass-hh` 與 `fuse_plumbing_commit.py`、`gitconfig-fuse-tuning.sample`（窄 bypass 改直接寫 `SKIP=head-blob-hygiene git commit`；Windows 逃生門 `make win-commit`、`recover-index` 保留）。另移除 `make vscode-git-on`／`vscode-git-off`（`git-preflight`、`session-cleanup` 已涵蓋）、`make check-planning-bloat` 與 `validate_planning_session_row.py`、三支一次性 Go codemod、`setup.cfg`、`.claudeignore`、沒有任何地方在跑的 `mypy.ini`、無人使用的 `environments/ci`、沒有工具求值的 `policies/examples/*.rego`、`scripts/_lib.sh` 九個無呼叫端函式與 portal 的 Stryker 依賴；`_lib_yaml.write_yaml_crd` 併入 `_lib_io`。
