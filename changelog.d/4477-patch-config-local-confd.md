---
section: Changed
topic: da-tools
issues: [4477]
breaking: true
created: 2026-12-11T00:00:00+00:00
---
- **⚠️ `da-tools patch-config` 改為本機 conf.d 編輯器，不再連叢集（da-tools；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：以 [ADR-207](docs/adr/207-configuration-split-into-immutable-configmaps.md) 的切片部署後，叢集裡沒有可以 patch 的單一 `threshold-config` ConfigMap（切片是 `immutable: true`）。現在必填 `--config-dir <conf.d>`，經 `da-guard write` 改宣告該租戶的檔（沒有宣告的租戶在根目錄新建 `<tenant>.yaml`；租戶須是合法的租戶 id，值為 `default` 時什麼都不建）；三態語意、`--diff` 預覽、`--json` 與受影響告警照舊。寫完以 `git diff` 檢查、commit，再照部署流程送上叢集。移除：直接寫叢集、逐 pod 驗收與回滾，以及 `--namespace`／`--configmap`／`--exporter-*`／`--reload-timeout`／`--poll-interval`；結束碼只剩 `0` 與 `2`。`--json` 改為 `{tenant, metric_key, file, after, changed, status, written, affected_alerts}`（`before`、`configmap_mode` 拿掉）。執行者不再需要 `list pods`／`get pods/proxy`。
