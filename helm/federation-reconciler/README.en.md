# federation-reconciler chart

> 中文：[README.md](README.md)

Every 5 minutes it compares the log of revoked federation tokens with the revocation list in force. A token the log says was revoked but the list lacks means someone may have silently undone the revocation, and raises an alert.

- **Every value**: [VALUES.md](VALUES.md)
- **When it alerts**: [operations runbook](../../docs/internal/federation-revocation-reconciler-runbook.md) (Chinese)
- **Why it exists**: [ADR-406](../../docs/adr/406-detecting-a-silently-undone-federation-token-revocation.en.md)

⛔ **Change the image version before you install**: da-tools v2.9.0, the chart's default, does not contain the program, so the Pod cannot start. Set `image.tag` to a newer version from [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases).

## Prerequisites

- `tenant-api` with federation enabled, [`federation-gateway`](../federation-gateway/README.en.md), [`victorialogs`](../victorialogs/README.en.md) and [`vector`](../vector/README.en.md).
- **Three things in one namespace**: this chart, the gateway and the ConfigMap with the revocation list. When tenant-api is elsewhere, set its `federation.store.namespace` to this namespace. A mistake raises no error; it only compares against an empty list.
- A Secret with the log store's password: [platform log runbook](../../docs/internal/platform-log-aggregation-runbook.md#12-消費端認證vmauth) (Chinese).

## Install

```sh
helm install federation-reconciler ./helm/federation-reconciler -n monitoring \
  --set image.repository=<your registry>/da-tools --set image.tag=<your tag> \
  --set victorialogs.auth.existingSecret=victorialogs-federation-reconciler
```

It is running when `federation_revocation_last_reconcile_timestamp_seconds` on `/metrics` (port 9099) keeps advancing.

## Values you are most likely to change

| Key | When |
|---|---|
| `victorialogs.url` | The log store is in another namespace; change `networkPolicy.victorialogsNamespaceLabel` with it, and add `from.namespace` to `federation-reconciler` in the `auth.consumers` of [`victorialogs`](../victorialogs/README.en.md), or the connection is blocked |
| `networkPolicy.scrapeNamespaceLabel` | Prometheus is not in `monitoring` |
| `serviceMonitor.enabled` | You run the Prometheus Operator |
| `preflight.mode` | `enforce` to refuse to start when the list is not mounted |
