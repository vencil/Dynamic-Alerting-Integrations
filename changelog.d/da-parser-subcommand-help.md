---
section: Fixed
topic: tools
issues: []
created: 2026-12-12T04:40:33+00:00
---
- **`da-parser import --help`／`allowlist --help` 會印出用法；多餘的位置參數改為呼叫錯誤（da-parser）**：過去子命令的 `--help`／`-h` 什麼都不印就以 0 結束，多餘的位置參數（例如 `import --input a.yaml b.yaml` 的 `b.yaml`）被靜默忽略、照樣輸出結果。現在 `--help` 印出該子命令的旗標與 exit code 後以 0 結束；多餘的位置參數印出 `unexpected argument` 並以 2 結束，與 `da-guard` 各子命令一致。
