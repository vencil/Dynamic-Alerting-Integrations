---
section: Changed
topic: da-tools
issues: []
created: 2026-12-12T14:48:15+00:00
---
- **da-tools 映像的出貨清單改成建置時計算，命令與 Go binary 各只列一次（da-tools）**：`build.sh` 不再手寫 `TOOL_FILES`／`REPO_DATA_FILES`，改由 `scripts/tools/lint/_shipped_set.py` 從 `entrypoint.py` 的 `COMMANDS` 表算出 import 閉包，加上各模組自己宣告的 `SHIPS_WITH` 資料檔；新增命令只要在 `COMMANDS` 加一列（help 與 `COMMAND_MAP` 都由它產生）。Go binary 清單在 `components/da-tools/app/go-binaries.txt`。`da-tools --help` 裡 `analyze-gaps` 移到檔案系統工具一組，與 `cli-reference` 一致；文件列出 `COMMANDS` 以外的命令，`check_cli_coverage` 由警告改為錯誤。
