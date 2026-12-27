---
section: Fixed
topic: da-tools
issues: [3798, 4057]
breaking: true
created: 2026-12-10T09:00:00+08:00
---
- **⚠️ 一次執行、一個輸出檔只寫一次（[#3798](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3798)、[#4057](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4057)）**：輸出入口記下這次執行寫過哪些檔。第二個輸出要寫同一個一般檔（同名或 hard link）時，寫入前就以結束碼 `2` 結束並點名路徑；目錄旗標底下由工具命名的檔若正是本次 stdout（`--out D > D/<檔>`），也是結束碼 `2`，不再與工具印到 stdout 的內容混在一起。兩者以前都是結束碼 `0`、產物是壞的。`scaffold --from-onboard` 有多個 tenant 時，`scaffold-report.txt` 依序收齊每個 tenant 的報告（以前只剩最後一個）。operator 自己把單檔旗標指向 stdout 的寫法照舊視同 `-`。
