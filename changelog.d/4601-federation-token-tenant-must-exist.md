---
section: Changed
topic: tenant-api
issues: [4601]
breaking: true
created: 2026-12-06T14:18:11+00:00
---
- **federation token 只替存在的租戶簽發（tenant-api；[#4601](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4601)）**：`POST /api/v1/federation/tokens` 先過管理權限，再要求 conf.d 宣告了這個租戶：恰好一個檔宣告它（子目錄、一檔多租戶都算；以 exporter 自己的掃描判定，與 `/effective` 同一個），沒有檔宣告回 404，兩個檔宣告回 409。判的是這個租戶本身的宣告，不是整棵樹能不能載入：別的租戶重複時 exporter 拒絕整棵樹，但這裡照樣簽發。先前前綴授權（`team-a-*`）的管理員可以替任意 `team-a-<名字>` 簽發，每個名字都是 gateway 上一份新的每租戶限流額度；logs token 還會替它在帳本分配一個 AccountID。⚠️ breaking：「先簽 token、再建租戶」的流程要改成先建租戶。
