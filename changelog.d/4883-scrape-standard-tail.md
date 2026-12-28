---
section: Changed
topic: tools
issues: [4883]
breaking: true
created: 2026-12-18T01:00:00+00:00
---
- ⚠️ **breaking：抓取契約的 `namespace`／`pod`／`job` 改成固定寫法「標準尾段」**：寫入該 label 的最後一步必須是從對應 meta label 原樣複製（`__meta_kubernetes_namespace`、`__meta_kubernetes_pod_name`、`__meta_kubernetes_service_name`，不加 `regex`／`replacement`），緊接一條 `- source_labels: [<label>]`／`action: keep`／`regex: .+`；`metric_relabel_configs` 不可再寫或刪它、job 不可開 `honor_labels`、也不可有步驟寫 `__meta_*` label（把 Kubernetes label／annotation 映射成同名的 `labelmap` 除外）。其他寫法即使結果相同，`check_scrape_reachability` 也判紅。遷移：在既有的三條複製後各補上那條 `keep`。少了它，沒有 Pod 的 endpoint 會讓 `pod` 從 target 消失、exporter 自己的 `pod` 混進來；有了它，這種 target 會被丟棄。BYO Prometheus 與 federation 文件的範例已補上。
