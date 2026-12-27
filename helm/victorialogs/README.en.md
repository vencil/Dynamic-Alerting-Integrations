# victorialogs chart

> 中文：[README.md](README.md)

The one place platform logs are stored: a single-pod VictoriaLogs behind vmauth, which checks each client's password and the paths it may use.

- **Every value**: [VALUES.md](VALUES.md)
- **Install order, upgrades and troubleshooting for the whole log pipeline**: [platform log runbook](../../docs/internal/platform-log-aggregation-runbook.md) (Chinese)

## Who writes, who reads

```
component stdout → vector → victorialogs → Grafana, chargeback, gateway, reconciler
```

Components only write to stdout and never send here directly, so a log store outage does not hold them up.

## Install

One Secret per client, with the key `password`; use hex and no trailing newline.

```bash
for c in vector grafana chargeback-aggregator federation-gateway federation-reconciler; do
  kubectl -n monitoring create secret generic "victorialogs-$c" \
    --from-literal=password="$(openssl rand -hex 32)"
done

cat > secrets.yaml <<'EOF'
auth:
  existingSecrets:
    vector: victorialogs-vector
    grafana: victorialogs-grafana
    chargeback-aggregator: victorialogs-chargeback-aggregator
    federation-gateway: victorialogs-federation-gateway
    federation-reconciler: victorialogs-federation-reconciler
EOF
helm install victorialogs ./helm/victorialogs -n monitoring -f secrets.yaml
```

Leaving a client out of `auth.existingSecrets` fails the render, which names it. A first install does not check that the Secrets exist: if one does not, the pod cannot start. `helm upgrade` checks first; offline renders, as in Argo CD, do not. Give each client the same password through its chart's `victorialogs.auth.existingSecret`.

To only look at the render: `helm template ./helm/victorialogs --set persistence.enabled=false --set auth.mode=observe`.

## Endpoints

The address is `http://victorialogs.<namespace>.svc:9428`:

| Use | Path |
|---|---|
| Vector writes | `/insert/elasticsearch/` |
| LogsQL queries | `/select/logsql/query` |
| Grafana data source | `/` |
| No password needed | `/health`, `/ping`, `/metrics` |

## Values you are most likely to change

| Key | When |
|---|---|
| `retentionPeriod`, `persistence.size` | Change them together to keep logs longer |
| `auth.existingSecrets` | Required, see above |
| `auth.consumers` | A client runs in another namespace, or you do not run it; the whole list has to be restated |
| `search.maxQueryTimeRange` | Queries need a longer or shorter time range |
| `networkPolicy.scrapers` | Your Prometheus does not carry the label `app: prometheus` |
| `auth.checkSecretsOnUpgrade` | `false` when the deploying account may not read Secrets |

## Limits

- One pod, no standby; an upgrade interrupts it briefly.
- Stored rows can be changed, so **it is not a tamper-proof record for compliance**. When you need one, have [`vector`](../vector/README.en.md) send a copy to your SIEM.
- `auth.mode: observe` lets every request without a password through; use it only while migrating an old deployment.
