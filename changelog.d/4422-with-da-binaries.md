---
section: Changed
topic: ci
issues: [4422]
created: 2026-12-03T19:00:00+00:00
---
- **pre-commit 跑 `scripts/tools` Python 程式的 hook 一律經 `scripts/ops/with_da_binaries.sh` 取得三個 Go reader（[#4422](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4422)）**：一個工具會用到哪個 reader，由底下的函式庫決定，hook 的作者看不到。例如 `threshold-reachability-check` 經 `_lib_consumer_read` 讀 rule 檔、需要 da-read，但它的 entry 只提供 da-guard 與 da-crdecode，所以只在環境剛好有 da-read 時才過，乾淨環境下 `make pr-preflight` 寫不出 marker。現在合併的 wrapper 一次提供 `DA_READ_BINARY`、`DA_GUARD_BINARY`、`DA_CRDECODE_BINARY`：已設的照用，沒設的以一次 `make -j3` 從本 checkout 建到 `.build/`。123 支跑 `scripts/tools` Python 程式的 local hook 都以它開頭（只跑 shell 腳本、不經 Python 函式庫的兩支不需要），由 `tests/shared/test_precommit_hooks_provide_da_binaries.py` 釘住。舊的 `with_da_read.sh`、`with_da_guard.sh`、`with_da_crdecode.sh` 移除，CI、release workflow、Makefile 與工具訊息裡的呼叫一併改用新 wrapper；`with_admin_config_tools.sh` 只負責 tenant-api。手動在 checkout 跑工具時，同樣以 `bash scripts/ops/with_da_binaries.sh <指令>` 開頭。
