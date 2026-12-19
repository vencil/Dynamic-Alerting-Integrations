---
section: Fixed
topic: tenant-api
issues: [5000]
created: 2026-12-19T10:04:14+00:00
---
- **conf.d 裡以 symlink 提交的檔案，寫入後在工作樹仍是 symlink（tenant-api；[#5000](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5000)）**：tenant-api 把一次寫入的結果同步到服務中的工作樹時，原本一律寫成一般檔；commit 裡那條路徑若是 symlink，工作樹會變成「內容是連結目標字串的一般檔」，與 `git checkout` 的結果不一致、tree 也變髒。現在照 commit 的項目型別建立 symlink（原子地替換），反過來由 symlink 改回一般檔也一樣；啟動時清理遺留暫存檔的步驟也會清掉中途被中斷留下的暫存 symlink。
