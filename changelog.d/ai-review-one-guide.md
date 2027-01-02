---
section: Changed
topic: ci
issues: [4827]
breaking: false
created: 2027-01-02T12:50:00+00:00
---
- **審查準則收成一份 `REVIEW.md`，PR 會顯示有沒有獨立審查過（dx；[#4827](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4827)）**：CodeRabbit、Claude 與獨立審查的子代理讀同一份準則。`scripts/tools/dx/independent_review.py` 依改到的路徑決定哪些 PR 要由沒參與實作的人再審一次，並在 PR 寫上 `Independent review` 狀態；審過、之後又改了多少、或免審的理由都看得到。這個狀態只顯示，不擋合併。
