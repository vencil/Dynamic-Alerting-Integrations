---
section: Fixed
topic: tools
issues: [5054]
created: 2026-12-20T07:26:29+00:00
---
- **ADR 稽核順帶找到的工具問題（tools；[#5054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5054)）**：Watchdog 抑制守衛把 Prometheus 加在 Watchdog 上的 `da_cluster` 也算進去，只靠叢集標籤選 target 的 inhibit 規則（會壓掉該叢集的心跳）現在會被擋下；一個 matcher 元素裡用逗號寫好幾個 matcher 時也逐一判斷，不再只看第一個（之前 `severity="none", da_cluster="x"` 會漏擋，結果還隨順序改變）。範例部署的必載 rule pack（liveness、operational、platform）不再掛成 `optional: true`，缺 ConfigMap 時 Prometheus 起不來而不是靜默少掉 Silent Mode 與 exporter 存活告警，`check_configmap_mount_completeness.py` 依 `pack-catalog.yaml` 的 `required` 守住。`patch-config` 對 `_silent_mode` 這類保留鍵不再印「Affected alerts: none」，改說沒有查；狀態寫成 `set:` 而不是 `custom:`；`config-diff` 報告的 Affected Alerts 欄對保留鍵同樣改寫 `not looked up (reserved key)`，不再寫 `—`。說「所有 rule pack 都 optional」的文件（rule-packs README、詞彙表、BYO 整合、遷移指南）改成必載三個除外。`generate_rule_pack_split` 只對同時含 recording 與 alert、會被拆到兩邊的非慣例 group 提示，不再對每個 `*-unset-thresholds` 都印 WARN。
