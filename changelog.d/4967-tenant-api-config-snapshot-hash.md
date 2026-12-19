---
section: Fixed
topic: tenant-api
issues: [4967]
created: 2026-12-19T00:10:00+00:00
---
- **設定 watcher 的雜湊與設定改為同一次載入的成對快照（tenant-api；[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：反向存取稽核回報的組織設定雜湊，先前在強制重載失敗後會變成空字串，雖然服務中的仍是上一份成功載入的設定；現在回報的是服務中那份設定的雜湊，且與設定取自同一次載入，不會出現設定與雜湊來自不同版本的情況。
