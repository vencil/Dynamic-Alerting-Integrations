---
section: Fixed
topic: tools
issues: [4208]
created: 2026-12-04T09:50:00+00:00
---
- **`--json` 文件接到 `| head` 時，結束碼不再時 0 時 2（tools；[#4208](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4208)）**：交回 `Report` 的工具把文件與結尾換行分兩次寫出，讀端在兩次之間離開時，同一條指令會隨時序得到 0 或 2。現在文件連同換行一次寫完，結束碼只由文件大小決定：整份放得進 pipe（Linux 約 64 KiB）時是 `0`，放不進、讀端在寫入途中離開時是 `2`。⚠️ 行為改變：
  - 放得進 pipe 的文件接 `| head`：由「時 0 時 2」變成固定 `0`（預設緩衝下約 8–64 KiB 的文件；`PYTHONUNBUFFERED` 下所有這個範圍內的大小）。
  - `PYTHONUNBUFFERED` 下寫入被截短時，剩下的位元組會續寫到寫完或失敗：讀端離開仍是 `2`；stdout 是 non-blocking 且讀端慢時，由「截斷在 64 KiB、`0`」變成 `2`。
  - 文件的換行在各平台一律是 LF：Windows 上原本是 CRLF（`migrate-to-operator`、`operator-generate` 原本就自己設成 LF）。帶 BOM 的 stdout 編碼（utf-16、utf-32、utf-8-sig）不動；它們在 `PYTHONUNBUFFERED` 下換行仍是獨立的一次寫入，寫入途中離開是 `2`，放得進 pipe 時仍隨時序 0 或 2；stdout 又是 non-blocking 時仍可能截斷並回 `0`。
  - `>&-`、`/dev/full`、讀端已關的 pipe、寫到檔案：結束碼不變。
