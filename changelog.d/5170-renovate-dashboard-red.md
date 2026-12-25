---
section: Fixed
topic: ci
issues: [5170]
created: 2026-12-25T15:00:00+00:00
---
- **Renovate 沒把 Dependency Dashboard 更新到最新時，run 會轉紅（[#5170](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5170)）**：Renovate 寫 dashboard 被拒時只印一行警告、仍以 0 結束，所以先前 dashboard 停住好幾週而排程一直是綠的。`renovate.yaml` 現在會讀 Renovate 自己的 log 檔（`scripts/ops/check_renovate_dashboard.py`），要看到 dashboard 已寫入或不需改動的紀錄才算成功；log 檔不存在、讀不懂，或 run 沒走到那一步（例如中途被限流），也都算失敗。排程的 run 失敗時照舊開票。
