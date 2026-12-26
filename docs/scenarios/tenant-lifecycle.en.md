---
title: "A Tenant from Onboarding to Removal"
tags: [scenario, tenant-lifecycle]
audience: [platform-engineer]
version: v2.9.0
lang: en
---

# A Tenant from Onboarding to Removal

> **Language / 語言：** **English (Current)** | [中文](./tenant-lifecycle.md)

For platform engineers: take on a new tenant, adjust it day to day, and remove it. For how tenants change their own settings, see the [Tenant quick start](../getting-started/for-tenants.en.md); to bring existing rules over, see the [migration guide](../migration-guide.en.md).

The example tenant is `db-product-01`, running PostgreSQL.

## Onboarding

Confirm four things first: the database type, its namespaces, whether the matching exporter is deployed, and who should be notified.

**1. Generate the tenant file**

```bash
da-tools scaffold --tenant db-product-01 --db postgresql \
  --namespaces ns-prod,ns-staging --routing-receiver https://hooks.example.com/db-product \
  --non-interactive --output-dir scaffold_output
cp scaffold_output/.scaffold/conf.d/db-product-01.yaml conf.d/
```

`--routing-receiver` is the webhook to notify; choose another kind with `--routing-receiver-type`. Without it the tenant uses the platform's default receiver.

Copy only the tenant file. The `_defaults.yaml` generated next to it is a template; do not overwrite yours with it.

With `--namespaces` you also get `relabel_configs-db-product-01.txt`. Add it to Prometheus' scrape config, so that metrics from those namespaces carry the tenant name.

**2. Choose the initial thresholds**

If you are unsure, start with the platform defaults. After a full week in service, get suggestions from the data collected:

```bash
da-tools threshold-recommend --tenant db-product-01 --config-dir conf.d/ --prometheus http://localhost:9090
```

**3. Check and deploy**

```bash
da-tools validate-config --config-dir conf.d/
```

When it passes, open a PR, merge and deploy as usual. See the [GitOps deployment guide](../integration/gitops-deployment.en.md) for how conf.d reaches the cluster.

**4. Confirm it works**

```bash
da-tools diagnose db-product-01 --config-dir conf.d/ --prometheus http://localhost:9090
da-tools check-alert PostgreSQLHighConnections db-product-01 --prometheus http://localhost:9090
da-tools explain-route --config-dir conf.d/ --tenant db-product-01
```

The `receiver` that `explain-route` prints at the end must be the one you chose in step 1. `diagnose` prints JSON. Look at `status`:

- `healthy`: it passed.
- `error`: the reason is in `issues`.
- `unchecked`: nothing wrong was found, but the items in `skipped` were not checked. The pod and exporter checks exist only for MariaDB; for other databases, query `user_threshold{tenant="db-product-01"}` and `pg_up{tenant="db-product-01"}` in Prometheus. The tenant is connected when both return a result.

## Day-to-day changes

| What you want | Command |
|---|---|
| Change a threshold | `da-tools patch-config db-product-01 <key> <value> --config-dir conf.d/` |
| See how many more or fewer alerts history would have had | `da-tools backtest --config-dir conf.d --baseline conf.d-old --lookback 7d` |
| Find out why an alert did not fire | `da-tools diagnose`, `da-tools check-alert`; see [Troubleshooting](../troubleshooting.en.md#an-alert-does-not-fire) |

`patch-config` only edits local files; you still have to deploy. It writes numbers without quotes; add them first (`pg_connections: "70"`), or `validate-config` will not pass.

Silencing (alerts fire, nobody is notified) and maintenance (most alerts do not fire; a whole cluster down still does) are written in the tenant file and can expire:

```yaml {.confd}
tenants:
  db-product-01:
    _silent_mode: {target: all, expires: "2099-12-31T23:59:59Z"}
```

`expires` needs a full time with a time zone. If it is wrong, **the silence does not take effect at all**; after deploying, check with `diagnose` that `operational_mode` is `silent:all`. For maintenance and weekly windows, see [Config-driven design §2.7](../design/config-driven.en.md#27-three-state-operational-modes).

## Removal

**1. Pre-check.** Without `--execute` it only checks and deletes nothing:

```bash
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
da-tools offboard db-product-01 --config-dir conf.d --state state.json
```

`state.json` shows the tool whether groups, views or federation settings still refer to this tenant. Without a tenant-api deployment, pass `--skip-state-check` instead.

**2. Execute and deploy**

```bash
da-tools offboard db-product-01 --config-dir conf.d --state state.json --execute
```

It deletes the tenant file; the history is in Git, so no separate backup is needed. Then deploy as usual.

**3. Clean up the rest**: this tenant's relabeling in Prometheus' scrape config, its exporter, its custom rule files, and its notification credentials, the Secret `da-db-product-01`. If the output of steps 1 and 2 lists 「state store 引用」 (state store references), clear each one as the output says; `offboard` does not do it for you.

⚠️ Before deleting the Secret, remove it from Alertmanager's mounts and deploy (with the Prometheus Operator, that is `spec.secrets`). If a mount refers to a Secret that does not exist, Alertmanager cannot start at its next restart, and **no tenant** is notified.

**4. Confirm.** You are done when step 3 is complete and this query returns nothing:

```promql
user_threshold{tenant="db-product-01"}
```
