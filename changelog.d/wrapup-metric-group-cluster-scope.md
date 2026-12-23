---
section: Changed
topic: tools
issues: [1200]
created: 2026-11-25T09:00:00+00:00
---
- **同一個 `metric_group` 的 warning／critical 必須有相同的叢集範圍；`check_cluster_identity` 的 baseline 與 `--generate` 移除（tools；[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)）**：Alertmanager 的嚴重度去重只把「兩則都帶 `da_cluster`」或「兩則都不帶」的告警配成一對（[ADR-103](docs/adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)、[ADR-401](docs/adr/401-multi-cluster-deployment.md)）。`check_metric_group_pairs.py` 新增兩個判定：`SCOPE-MISMATCH`（同一個規則包、同一個 `metric_group` 的 warning 與 critical，結果一條逐叢集、一條不是，或一條告警的 `or` 兩側不同）與 `SCOPE-NOT-JUDGED`（範圍判不出來，或告警自己的 `labels:` 寫了 `da_cluster`，同樣算失敗）；範圍取自 `check_cluster_identity` 對規則結果的判定，不讀 `# da_cluster: tenant-wide` 宣告。兩條都不帶 `da_cluster` 的一組允許；檢查放行、實際配不成對的三種寫法列在 lint 的說明裡。尚未發布的 `tests/rulepacks/cluster_identity_baseline.yaml` 與 `check_cluster_identity.py --generate` 在發布前移除（清單早已是空的）：檢查改為零 finding——規則保留 `da_cluster`，或在規則正上方宣告刻意跨叢集。
