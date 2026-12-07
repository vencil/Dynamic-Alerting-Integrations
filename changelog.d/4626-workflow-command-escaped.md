---
section: Fixed
topic: tools
issues: [4626]
created: 2026-12-07T15:00:29+00:00
---
- **工具印出的 GitHub Actions 標註（`::error::` 等）會跳脫其中的資料，換行不再偽造出第二個命令（tools；[#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)）**：先前 8 支工具各自用字面拼 `::error::`、`::warning title=…::`，訊息內插了檔案內容、probe log 的壞列、例外文字等資料；資料裡有換行時，下一行若以 `::` 開頭，runner 就把它當成另一個命令。現在一律經 `_lib_compat.workflow_command()` 送出，依 runner 的反跳脫規則處理 `%`、`\r`、`\n`（屬性值另含 `:`、`,`），只准 `error`／`warning`／`notice`。標註內容在 GitHub 上顯示不變；原始 log 裡資料中的 `%` 會出現為 `%25`。`check-image-refs-resolve` 的 `::error::` 之後不再多一個空格。新閘門擋其他地方出現命令字面。
