---
section: Fixed
topic: tenant-federation
issues: []
created: 2026-12-26T08:00:01+08:00
---
- **告警 `FederationRevocationTamperSuspected` 的處置說明改正（rule pack）**：原文要人從 git 還原撤銷，但撤銷存在 `tenant-federation-store` ConfigMap，git 裡沒有。改為用撤銷事件裡的 `token_id` 與 `expires_at` 補回，範圍不明時汰換簽章金鑰；`runbook_url` 改指向 reconciler runbook。觸發條件不變。
