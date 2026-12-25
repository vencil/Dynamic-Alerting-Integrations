---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T15:00:00+00:00
---
- **租戶日誌查詢的 ADR 只留決定與理由，規格搬到〈租戶日誌隔離與投影規格〉（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：蓋章檢查的判準、可見度選擇、投影產生器與 sink、查詢上限、`limit` 規則、AccountID 的衝突判準與還原算式，改寫在 `docs/design/tenant-log-isolation.md`，節名與 [ADR-405](docs/adr/405-tenants-query-their-own-logs-on-the-platform.md) 相同。同時更正：拿指標 token 打日誌端點回 403，不是 401。沒有改任何行為。
