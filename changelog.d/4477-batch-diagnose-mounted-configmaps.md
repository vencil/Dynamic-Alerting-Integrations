---
section: Changed
topic: da-tools
issues: [4477]
breaking: true
created: 2026-12-10T19:00:00+00:00
---
- **⚠️ BREAKING：`batch-diagnose` 讀 exporter Deployment 掛載的 ConfigMap，不再讀固定名稱 `threshold-config`（ADR-207；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：新增 `--deployment`（預設 `threshold-exporter`），讀它 `config` volume 掛載的清單——單一 ConfigMap，或 `thresholdConfig.configMaps` 的不可變切片合成一棵樹；以 `existingConfigMap` 改掛其他名稱的部署、以及 chart 預設的 path-encoded 掛載（經 `da-guard confd-decode` 解碼，過去結束碼 2）現在也讀對；Deployment 沒傳 `-config-decode-dir` 而掛載帶 marker 時，與 exporter 一樣拒收。不依切片的 label 讀：等垃圾回收的舊切片也帶同一個 label，照 label 讀會讀到舊值。需要額外的 `get deployments` 權限；Deployment 不存在、`config` volume 的形狀不是 ConfigMap 或 projected ConfigMap、兩個 ConfigMap 帶同一個 key、或未解碼的掛載帶 marker 時結束碼 2、具名（`deployment_not_found`／`deployment_unreadable`／`configmap_unreadable`）。
