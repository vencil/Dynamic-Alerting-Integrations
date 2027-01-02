---
section: Fixed
topic: try-local
issues: []
breaking: false
created: 2027-01-02T10:10:00+08:00
---
- **macOS 內建的 `make` 不再誤報 `da_tools_go_binaries.sh --rows failed`（dx）**：macOS 內建的是 GNU make 3.81，以前每次執行 `make` 都會多印這行警告，`make da-guard-build` 也找不到目標。try-local 的 README 另外補上：用 Homebrew 裝的 Docker 缺 buildx 時，build 會出現 `failed to parse platform`，以及怎麼解決。
