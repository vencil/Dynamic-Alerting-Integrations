---
section: Changed
topic: tools
issues: [5327]
breaking: false
created: 2026-12-28T17:00:00+00:00
---
- **檢查工具依宣告決定 namespace 屬於哪個租戶（da-tools）**：`lint` 與 `migrate` 新增 `--config-dir`，從 conf.d 查租戶的 namespace；namespace 與租戶 ID 不同名的租戶，自己寫的規則與搬進來的規則可以讀 `kube_*`、`container_*`、`kubelet_*` 了。不帶時照舊用同名。`da-tools init` 產生的 CI 已帶這個選項，GitLab 的 lint job 在根目錄 `_defaults.yaml` 改動時也會跑；既有的 CI 請重新產生或自行加上。`byo-check prometheus` 與 `baseline` 改讀 `da_tenant_namespace`，已宣告的租戶不再被 `step8_tenant_namespace` 誤報。
