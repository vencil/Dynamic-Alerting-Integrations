---
section: Changed
topic: ci
issues: [4827]
breaking: false
created: 2027-01-02T16:30:00+00:00
---
- **CodeRabbit 審查改成排隊，重要的 PR 先審（CI）**：免費額度一小時只有幾次，以前先到先得，被擋掉的 PR 也不會補審。現在由程式依序一次叫一支，動到告警規則、發版、Go 元件、維運工具、Helm 或入口網站的 PR 先審，最多等 3 小時或叫 3 次；其他 PR 有名額才審，不擋合併。沒等到的改叫 Gemini。PR 上的 `CodeRabbit queue` 狀態會寫明還要不要等、有沒有審過。
