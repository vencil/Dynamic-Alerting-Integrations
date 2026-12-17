---
section: Changed
topic: rule-packs
issues: [4929]
created: 2026-12-17T16:47:55+00:00
---
- **自帶 Prometheus（BYO）的最低版本從 2.41 更正為 2.42，並由 CI 守住（rule-packs；[#4929](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4929)）**：⚠️ `rule-pack-kubernetes.yaml` 用到 `keep_firing_for`（Prometheus 2.42 起才支援），在 2.41 上整份載入失敗，因此原本文件寫的「≥ 2.41」並不成立。仍在 2.41 的部署請升到 2.42 以上。下限改由 `scripts/ops/prometheus-floor.env` 單一來源管理，CI 以該版的 promtool 檢查全部 rule pack，日後若有規則用到更新的語法會直接擋下，而不是等使用者載入時才失敗。
