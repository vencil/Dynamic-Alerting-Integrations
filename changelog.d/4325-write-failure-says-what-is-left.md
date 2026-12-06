---
section: Changed
topic: tools
issues: [4325]
created: 2026-12-06T03:31:10+00:00
---
- **寫入失敗的那一行一律說目標檔剩下什麼（tools；[#4325](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4325)）**：原本只有磁碟滿／超出配額時才說舊檔是否保留；現在任何寫入錯誤（檔案過大、I/O 錯誤、權限不足…）都在 `cannot write …` 那行尾端加上 `(the file is unchanged)` 或 `(the file may now be empty or incomplete)`；寫入前就拒絕的（目標是本行程的標準串流、不可寫）也說 `(the file is unchanged)`；目標不是一般檔案（管線、目錄）時不加。被 `-o` 等旗標指名的輸出（截斷後寫入）在失敗時會被清空，以前不說，現在會說。空間不足時原本的「the previous file is unchanged」／「the file may now be incomplete」改為上面同一組字樣。結束碼不變（仍是 2）。
