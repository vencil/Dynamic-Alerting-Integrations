# federation-reconciler chart

> English: [README.en.md](README.en.md)

每 5 分鐘比對「撤銷過哪些 federation token」的日誌與目前生效的撤銷清單。日誌說撤銷了、清單裡卻沒有，就代表撤銷可能被人偷偷取消，會發告警。

- **全部參數**：[VALUES.md](VALUES.md)
- **收到告警怎麼辦**：[運維 runbook](../../docs/internal/federation-revocation-reconciler-runbook.md)
- **為什麼需要**：[ADR-406](../../docs/adr/406-detecting-a-silently-undone-federation-token-revocation.md)

⛔ **目前沒有已發布的映像能執行它**：v2.9.0 da-tools 映像還不含這支程式。安裝前先[自行 build](../../components/da-tools/README.md)，並用 `image.repository`、`image.tag` 指過去。 <!-- image-caveat: v2.9.0 -->

## 安裝前提

- 已有 `tenant-api`（開啟聯邦）、[`federation-gateway`](../federation-gateway/README.md)、[`victorialogs`](../victorialogs/README.md) 與 [`vector`](../vector/README.md)。
- **三者同一個 namespace**：這個 chart、gateway、撤銷清單的 ConfigMap。tenant-api 裝在別處時，把它的 `federation.store.namespace` 設成這個 namespace。設錯不會報錯，只會比對到空的清單。
- 日誌庫的帳密 Secret，建法見[平台日誌 runbook](../../docs/internal/platform-log-aggregation-runbook.md#12-消費端認證vmauth)。

## 安裝

```sh
helm install federation-reconciler ./helm/federation-reconciler -n monitoring \
  --set image.repository=<你的 registry>/da-tools --set image.tag=<你的 tag> \
  --set victorialogs.auth.existingSecret=victorialogs-federation-reconciler
```

確認它在跑：`/metrics`（port 9099）的 `federation_revocation_last_reconcile_timestamp_seconds` 會持續前進。

## 最常改的參數

| 參數 | 什麼時候改 |
|---|---|
| `victorialogs.url` | 日誌庫裝在別的 namespace 時；`networkPolicy.victorialogsNamespaceLabel` 要一起改，[`victorialogs`](../victorialogs/README.md) 那邊的 `auth.consumers` 也要替 `federation-reconciler` 補上 `from.namespace`，否則連線會被擋 |
| `networkPolicy.scrapeNamespaceLabel` | Prometheus 不在 `monitoring` 時 |
| `serviceMonitor.enabled` | 用 Prometheus Operator 時 |
| `preflight.mode` | 掛載錯誤時要拒絕啟動，就設 `enforce` |
