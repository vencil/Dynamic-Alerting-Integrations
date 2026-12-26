---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-26T07:30:00+00:00
---
- **影子比對與切換只剩一頁**：`docs/shadow-monitoring-sop.md` 重寫成「影子比對與切換」，依載入、比對、看懂不一致、切換、回退、到期處理排列；`scenarios/shadow-monitoring-cutover`、`scenarios/shadow-audit`、`integration/operator-shadow-monitoring` 併入或移除。清理步驟不再教人刪掉仍在使用的規則檔。Shadow Monitoring Progress dashboard 移除：它查的 label 已沒有工具會寫，永遠顯示 0。
