---
section: Removed
topic: vector
issues: [4212]
created: 2026-12-02T19:40:00+00:00
---
- **⚠️ breaking：Vector 的租戶日誌投影改由帳本與 conf.d 產生，手抄投影與投影閘門移除（helm/vector 0.15.0、rule-packs；[#4212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4212)）**：values 的 `tenantProjections`（含 `visibleFields`）、`tenantProjectionGate`、`projectionGate` 移除，連同閘門的容器、Service、映像與 ValidatingAdmissionPolicy；`tenantProjections` 非空時 render 失敗並提示遷移。告警 `VectorProjectionGateMismatch`、`VectorRegistryUnreadableAtBoot`、`VectorProjectionGateStuck` 移除，Alertmanager matcher 改對 `LogProjection*`（`InputUnreadable`、`ResultRefused`、`WriteFailing`、`ConfigNotLoaded`、`EmptyFallback`、`GeneratorStuck`），另加 `VectorNotStarting`。
  遷移：設 `logProjection.enabled: true`、`logProjection.state.namespace`（tenant-api 所在）、`logProjection.confd.namespace`（conf.d ConfigMap 所在），conf.d 對要投影的租戶寫 `_log_projection: enable`；AccountID 與可見度選擇不再手抄。產生器是單副本 Deployment（tenant-api tag `v2.9.25`，該版發布前拉不到），寫 `<name>-projection` ConfigMap；Vector 以目錄掛載、poll 重新載入，它的 service account 不讀任何 ConfigMap。需 `metrics.enabled`，Prometheus 要能抓 9599。
