---
section: Changed
topic: rule-packs
issues: [5014]
created: 2026-12-19T16:54:00+00:00
---
- **⚠️ `ContainerOOMKilledCritical` 改用與 `ContainerCrashLoop` 同一條迴圈判斷（rule-packs；[#5014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5014)）**：單一容器一小時內 OOM ≥3 次、且最近 20 分鐘內仍有一次才算，成立後保持 30 分鐘；以前只看一小時內的次數，週期約 20–29 分鐘的 OOM 迴圈每輪解除再通知一次，現在週期固定的迴圈一段響到底（間隔忽長忽短的迴圈仍可能分段通知）。兩支告警共用 `tenant:container_loop:by_container`（`event` label 分 `restart`／`oom`），保持時間由一小時窗與門檻推導並有測試守住。最後一次 OOM 後最多約 50 分鐘解除。`description` 文字隨之改寫，以它比對的路由或模板請重新確認。兩支告警共有的已知限制：迴圈在 maintenance 期間結束時，maintenance 解除後仍可能發一次（不超過最後一次事件後約 60 分鐘）。
