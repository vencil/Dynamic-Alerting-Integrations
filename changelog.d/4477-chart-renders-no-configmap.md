---
section: Changed
topic: exporter
issues: [4477]
breaking: true
created: 2026-12-12T03:00:00+00:00
---
- **⚠️ BREAKING：threshold-exporter chart 不再產生 conf.d 的 ConfigMap（ADR-207；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：`thresholdConfig.configMaps` 改為必填，為空時渲染失敗並列出 `da-guard confd-split` → `kubectl apply --server-side` → `helm upgrade -f <切片 values>` 三步。`thresholdConfig.defaults`、`dimensions`、`state_filters`、`optional_overrides`、`max_metrics_per_tenant`、`tenants`、`existingConfigMap` 移除，values schema 點名拒絕；平台與租戶設定只寫在 conf.d。Kubernetes 上改設定是滾動重啟，shard-owner init container 預設開啟，預設 egress 因此多開 API server 的 443/6443。遷移：倒出舊 chart 產生的 `threshold-config` 當 conf.d（舊 chart 自帶的 `state_filters`／`dimensions` 一併帶出），見 `docs/integration/gitops-deployment.md`〈從舊版 chart 搬到切片〉。
