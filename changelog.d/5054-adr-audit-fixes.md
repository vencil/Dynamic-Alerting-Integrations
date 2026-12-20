---
section: Fixed
topic: tools
issues: [5054]
created: 2026-12-20T07:26:29+00:00
---
- **ADR 稽核順帶找到的四個工具問題（tools；[#5054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5054)）**：Watchdog 抑制守衛把 Prometheus 加在 Watchdog 上的 `da_cluster` 也算進去，只靠叢集標籤選 target 的 inhibit 規則（會壓掉該叢集的心跳）現在會被擋下。範例部署的必載 rule pack（liveness、operational、platform）不再掛成 `optional: true`，缺 ConfigMap 時 Prometheus 起不來而不是靜默少掉 Silent Mode 與 exporter 存活告警，`check_configmap_mount_completeness.py` 依 `pack-catalog.yaml` 的 `required` 守住。`patch-config` 對 `_silent_mode` 這類保留鍵不再印「Affected alerts: none」，改說沒有查；狀態寫成 `set:` 而不是 `custom:`。`generate_rule_pack_split` 只對同時含 recording 與 alert、會被拆到兩邊的非慣例 group 提示，不再對每個 `*-unset-thresholds` 都印 WARN。
