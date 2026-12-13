---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T22:05:00+00:00
---
- **`da-tools --help` 與元件 README 修正已過期的描述（da-tools）**：`guard` 的說明列出全部四個子命令（`defaults-impact`、`served-values`、`effective`、`confd-split`，原本只寫第一個）；`operator-check` 不再寫死檢查項數；分組標題與 `guard --help`、`tenant-verify --help` 拿掉內部代號與「v2.8.0」字樣；找不到 Go binary 時的安裝提示不再寫「v2.8.0 釋出後」。元件 README 刪掉沒有機制維持的數字（子命令數、Go binary 數、運算子數、映像大小），補上 `DA_CRDECODE_BINARY`／`DA_READ_BINARY` 兩個環境變數與 `guard` 的全部子命令，並更正 `./build.sh <tag>` 只設定 image tag、不改 `VERSION`。
