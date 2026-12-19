---
section: Fixed
topic: tenant-api
issues: [4967]
created: 2026-12-19T00:10:00+00:00
---
- **設定 watcher 的雜湊與設定改為同一次載入的成對快照（tenant-api；[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：反向存取稽核回報的組織設定雜湊，先前在強制重載失敗後會變成空字串，雖然服務中的仍是上一份成功載入的設定；現在回報的是服務中那份設定的雜湊。watcher 內部的設定與雜湊改存在同一個原子快照；反向存取稽核與 dry-run 稽核回報的組織資料與其雜湊也改為取自同一次載入，重載落在讀取之間時不會配成不同版本。
