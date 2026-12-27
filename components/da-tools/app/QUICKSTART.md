# da-tools 快速試用

> 2 分鐘看它在合併前擋下一份有問題的設定。只需要 Docker。

範例 [`cardinality-demo`](examples/cardinality-demo/conf.d/) 裡有一個租戶，設了 60 個閾值。這裡把預算定在 50，讓它超出。

在 `components/da-tools/app/` 執行：

```sh
docker run --rm -v "$(pwd)/examples:/work:ro" ghcr.io/vencil/da-tools:v0.0.0-dev \
  guard defaults-impact --config-dir /work/cardinality-demo/conf.d --cardinality-limit 50
```

會看到：

```markdown
## Dangling Defaults Guard

### Summary

- Tenants in scope: **1**
- Errors: **1**
- Warnings: **0**
- Tenants passing (zero errors): **0**

### Errors (block merge)

| Tenant | Field | Kind | Message |
|--------|-------|------|---------|
| over-budget-tenant | — | cardinality_exceeded | tenant "over-budget-tenant": the exporter would produce 80 user_threshold rows at its busiest minute of the day, which exceeds the per-tenant cardinality limit of 50; the exporter's own max_metrics_per_tenant (500) truncates none of them |
```

```sh
echo $?      # 1，放在 CI 裡就會擋下合併
```

⚠️ v2.9.0 映像裡的 da-guard 對這棵樹判定相同（`cardinality_exceeded`、exit 1），但數的是租戶 effective config 的頂層鍵，報 61（`optional_overrides` 也被算成一個鍵），訊息也仍是舊寫法：`predicted metric count 61 exceeds the per-tenant cardinality limit of 50; runtime would silently truncate the excess (config_resolve.go::ResolveAt)`。<!-- image-caveat: v2.9.0 -->

`--cardinality-limit` 是檢查用的預算。exporter 執行時自己的上限是根 `_defaults.yaml` 的 `max_metrics_per_tenant`，沒設就是 500，所以這個租戶上線後不會被截斷。80 列是租戶自己的 60 個閾值，加上平台內建預設值的 20 個。

## 接下來

- 用在自己的設定、放進 CI：[da-tools README](../README.md)
- 全部命令：`docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev --help --all`
- 起一整套來看：[try-local](../../../try-local/README.md)
