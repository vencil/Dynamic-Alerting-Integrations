---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T14:10:00+00:00
---
- **移除多系統遷移手冊，改成 VictoriaMetrics 頁的一節**：刪除 `scenarios/multi-system-migration-playbook`（中英）與沒有任何工具會產生的 `schemas/migration-state`。舊頁教的切換方式（改規則的 `migration_status` 標籤）已經不存在，另有虛構案例與尚未實作的工具。還有用的部分改寫成[從現有的 Prometheus 換過來](docs/integration/victoriametrics-integration.md#從現有的-prometheus-換過來)：先換儲存再動規則、比對期間讓 vmalert 只評估不通知、切換通知的順序、關掉 Prometheus 時怎麼保住資料。其中 `remote_write` 要丟掉 Prometheus 自己算的結果，是舊頁沒有提到的。舊網址會變成 404。
