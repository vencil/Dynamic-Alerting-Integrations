---
section: Changed
topic: rule-packs
issues: [5014]
breaking: true
created: 2026-12-19T16:54:00+00:00
---
- **⚠️ `ContainerOOMKilledCritical` 改用與 `ContainerCrashLoop` 同一條迴圈判斷（rule-packs；[#5014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5014)）**：單一容器一小時內 OOM ≥3 次、且最近 20 分鐘內仍有一次才算，成立後保持 30 分鐘；以前只看一小時內的次數，週期約 20–29 分鐘的 OOM 迴圈每輪解除再通知一次，現在週期固定的迴圈一段響到底（間隔忽長忽短的迴圈仍可能分段通知）。兩支告警共用 `tenant:container_loop:by_container`（`event` label 分 `restart`／`oom`），保持時間由一小時窗與門檻推導並有測試守住。最後一次 OOM 後最多約 50 分鐘解除。`description` 文字隨之改寫，以它比對的路由或模板請重新確認。maintenance 期間的事件不列入保持：解除時若最後一次事件已超過 20 分鐘，不會補發；仍在 20 分鐘內且一小時內有 3 次，視同沒有維護窗而通知；解除後迴圈仍在持續，下一次事件就會通知。維護判斷與保持（新 record `tenant:container_loop_unmuted:by_container` 與 `tenant:container_loop:by_container`）放在中央評估的 `kubernetes-threshold-normalization`，分層部署時邊緣不需要維護序列。為此，規則包的維護契約（`generate_rulepack_derived.py --check`）改為允許被保持的 recording rule 在最後一個運算子帶同一條標準維護子句，前提是讀它的告警全是 `mute`；告警本身仍各帶一條，進入 maintenance 立刻靜音。自寫規則包若有 recording rule 帶維護子句、而讀它的告警是 `page`，`--check` 會報錯；有 recording rule 帶子句時，`page` 告警用沒有字面指標名稱的 selector（如 `{__name__=~"…"}`）也會被擋。
