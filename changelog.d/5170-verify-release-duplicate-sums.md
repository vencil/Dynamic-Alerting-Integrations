---
section: Fixed
topic: release
issues: [5170]
created: 2026-12-25T23:39:17+00:00
---
- **`verify_release.sh` 驗 v2.9.0 的下載檔不再誤報 sha256 不符（da-tools；[#5170](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5170)）**：v2.9.0 的 `SHA256SUMS` 把每個壓縮檔列了兩次，腳本把兩行雜湊當成一個值來比，所以一定失敗。簽章與檔案本身沒有問題。現在只取檔名完全相同的那幾行，重複且相同算一個；同一檔名若有不同雜湊仍會失敗。
