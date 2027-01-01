---
title: "Connect Your Own Alertmanager"
tags: [integration, alertmanager]
audience: [platform-engineer, sre]
lang: en
---
# Connect Your Own Alertmanager

> **Language / 語言：** [中文](./byo-alertmanager-integration.md) | **English (Current)**

You already run an Alertmanager and want the platform's alerts to reach each tenant through it. After this page, the notification settings tenants write in `conf.d/` are merged into your `alertmanager.yml`, and your own routes and receivers stay.

- Alertmanager managed by Prometheus Operator: see [Prometheus Operator integration](prometheus-operator-integration.en.md#4-set-up-the-alert-routes) instead.
- Prometheus not connected yet: do [BYO Prometheus](byo-prometheus-integration.en.md) first.
- How a tenant writes its notification settings: see [Notification routing and receivers](notification-routing.en.md).

## How it works

```mermaid
graph LR
    BASE["Your config<br/>alertmanager.base.yml"] --> GEN["da-tools<br/>generate-routes"]
    CONF["Tenant settings<br/>conf.d/"] --> GEN
    GEN --> OUT["Merged<br/>alertmanager.yml"] --> AM["Alertmanager"]
```

`alertmanager.base.yml` is the source you maintain; `alertmanager.yml` is the output. To change something, edit the source or `conf.d/` and generate again. Do not edit the output, and do not use it as the source.

## 1. Prepare your config

Save your current config as `alertmanager.base.yml`:

```bash
cp /etc/alertmanager/alertmanager.yml alertmanager.base.yml
```

It must be a complete config, with at least `route:` and the `receivers:` it uses.

**Move credentials out before you put it in Git.** The generator does not stop plain-text credentials in your own config; it copies them into the output as they are.

- Change fields such as `api_url` and `auth_password` to the form that reads a file (`api_url_file`, `auth_password_file`), with the file mounted from a Secret.
- `global:` must not hold `smtp_auth_*`, nor credentials inside `http_config`, or the whole config is refused: tenants' receivers would inherit them and send your credentials to an address the tenant chose. Put them on your own receivers instead.

Then add two things.

**A receiver for the heartbeat.** The platform has an alert called `Watchdog` that always fires, used to notice when monitoring itself is down. Define a receiver named `watchdog-heartbeat` that sends it to a monitoring service outside the platform; see [The platform's own alerts](alerting-plane-self-liveness.en.md#1-set-up-the-external-heartbeat).

**Inhibit rules for silent mode.** A tenant's silent mode relies on the three rules below to hold notifications back, and the generator does not add them for you. Without them, a tenant that turns silent mode on still gets notified:

```yaml
inhibit_rules:
  - source_matchers: ['alertname="TenantSilentWarning"', 'tenant=~".+"', 'da_migrated=""']
    target_matchers: ['severity="warning"', 'tenant=~".+"', 'alert_source!="platform"']
    equal: ["tenant"]
  - source_matchers: ['alertname="TenantSilentCritical"', 'tenant=~".+"', 'da_migrated=""']
    target_matchers: ['severity="critical"', 'tenant=~".+"', 'alert_source!="platform"']
    equal: ["tenant"]
  - source_matchers: ['alertname="CustomRecipeSilent"', 'tenant=~".+"', 'name=~".+"', 'da_migrated=""']
    target_matchers: ['component="custom"', 'tenant=~".+"', 'name=~".+"', 'alert_source!="platform"']
    equal: ["tenant", "name"]
```

The same goes for inhibit rules of your own: when the source requires a `tenant`, the target must exclude the platform's alerts (write `alert_source!="platform"`), or the generator refuses the whole config. A tenant's alert must not silence the platform's own.

For the platform's and the tenants' alerts, the rule "once critical fires, stop sending the warning for the same thing" belongs to the generator. Do not write it yourself. A general rule you already have, whose source is any alert, must be kept to your own alerts: add `alert_source=""` to its `target_matchers`. Without it, one tenant's critical stops the notifications of the platform's warnings and other tenants'; the generator warns, and refuses with `--strict`:

```yaml
  - source_matchers: ['severity="critical"', 'da_migrated=""']
    target_matchers: ['severity="warning"', 'cluster=~".+"', 'alert_source=""']
    equal: ["cluster"]
```

A rule whose source names its alerts by `alertname` (such as `NodeDown`) only needs its target to exclude the platform's alerts (`alert_source!="platform"`); without it you only get a warning. The full rules are in [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md#severity-dedup).

## 2. Generate the merged config

Check the tenant settings first, then generate:

```bash
da-tools generate-routes --config-dir conf.d --validate --strict

da-tools generate-routes --config-dir conf.d --output-alertmanager --strict \
  --base-config alertmanager.base.yml -o alertmanager.yml \
  --secret-mounts-out secret-mounts.json
```

- ⛔ If the first command fails, do not run the second. When a tenant's receiver is wrong, the second one just skips that tenant.
- If you restrict webhook domains or use shared Secrets, add `--policy <policy file>` to both commands.
- Deal with every `WARN` it prints: each one is a setting that may lose or wrongly mute notifications.
- To preview only, replace `-o` with `--dry-run` and drop `--secret-mounts-out`.

Pick the output mode by how you deploy:

| Your Alertmanager | Mode | Notes |
|---|---|---|
| Not on Kubernetes, or another tool deploys the config file | `--output-alertmanager` | Writes `alertmanager.yml` |
| On Kubernetes, config goes through Git | `--output-configmap` | Writes a ConfigMap; see [Manage settings with Git](gitops-deployment.en.md) |
| On Kubernetes, must take effect now | `--apply` | Changes the ConfigMap in the cluster and reloads |

`--apply` does not read `--base-config`. It keeps the source in the ConfigMap's `alertmanager.base.yml`, and on the first run adopts the `alertmanager.yml` already in the cluster. Keep in mind:

- It stops and waits for confirmation; add `--yes` in automation.
- If your ConfigMap is not `alertmanager-config` in `monitoring`, add `--namespace` and `--configmap`.
- It reloads through `alertmanager.<namespace>.svc.cluster.local:9093`. If it cannot reach that address it exits with 2, but the ConfigMap **has already changed**, so reload it yourself.

The merged routes are ordered: platform routes → your routes → tenant routes. So if one of your routes catches tenant alerts without `continue: true`, the tenants get nothing. Full merge rules are in the [CLI reference](../cli-reference.en.md#generate-routes).

## 3. Deploy and reload

1. If receiver credentials live in Kubernetes Secrets, first mount every Secret listed in `secret-mounts.json` into Alertmanager at `/etc/alertmanager/secrets/<secret name>/`; see [setting up credentials](notification-routing.en.md#setup) for how.
2. Deploy `alertmanager.yml`.
3. Reload:

```bash
curl -sf -X POST http://localhost:9093/-/reload && echo "reload OK"
```

⛔ Alertmanager's `/-/reload` is always on and has no authentication, so use a NetworkPolicy to limit who can reach 9093. Do not add `--web.enable-lifecycle`: that is a Prometheus flag, and Alertmanager will not start with it.

**Make sure the memory limit is high enough.** When many tenants are in trouble at once, Alertmanager uses several times its normal memory; with too little it is killed right then, and notifications arrive late and are sent again. How much to set per tenant count is in the [capacity table](../benchmarks.en.md#alertmanager-memory); that is for the platform's alerts, so add what your own alerts need. On Alertmanager 0.35 or later also pass `--auto-gomemlimit`; older versions (from 0.28) have `--enable-feature=auto-gomemlimit`.

Finally, make sure Prometheus sends its alerts here:

```yaml
# prometheus.yml
alerting:
  alertmanagers:
    - static_configs:
        - targets: ["alertmanager.monitoring.svc.cluster.local:9093"]
```

## 4. Confirm it works

```bash
da-tools byo-check alertmanager --alertmanager http://localhost:9093
```

It checks that Alertmanager is ready and that the tenant routes are loaded. Run it while some alerts are firing if you can: it uses real alerts to check whether an inhibit rule mutes the wrong ones.

It does **not** notice when the silent-mode rules from step 1 are missing. Check that yourself; all three names must appear:

```bash
grep -oE 'TenantSilentWarning|TenantSilentCritical|CustomRecipeSilent' alertmanager.yml
```

Then check who receives a given alert:

```bash
amtool config routes test --config.file=alertmanager.yml \
  alertname=MariaDBHighConnections tenant=db-a severity=warning alert_source=tenant
```

It should answer `tenant-db-a`. To test the receiving end too, use [`da-tools test-notification`](../cli-reference.en.md#test-notification).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Generation says the base looks like this tool's own output | You passed the output. Pass `alertmanager.base.yml`. If the source is lost, take the output and delete the marker at its top, the platform and tenant routes, the `tenant-*` and `platform-enforced*` receivers, and the severity-dedup inhibit rules |
| Exit code 1 with `global section sets …` | Your `global:` holds credentials; see step 1 |
| Alertmanager's config loader refused it | Add `--show-loader-reason` to see why. The output may quote config values, so do not use it in public CI logs |
| Exit code 1 with `Platform-alert silencing invariant violated` | The inhibit rule named in the message does not exclude the platform's alerts. Add `alert_source!="platform"` to its `target_matchers`; see step 1 |
| Exit code 1 with `Any-alert inhibit invariant violated` | The inhibit rule named in the message takes any alert as its source. Follow the message: usually add `alert_source=""` to its `target_matchers`; see step 1 |
| A `watchdog_undelivered` warning | The heartbeat receiver is not set up; see step 1 |
| A tenant gets no notifications | Use the `amtool` command in step 4 to see which receiver the alert lands on. Usually one of your own routes catches it first, or the tenant's receiver has an error and was skipped (run `--validate`) |
| Silent mode is on but notifications still arrive | The inhibit rules from step 1 are missing, or still use the old `alert_source=""`; change it to `alert_source!="platform"` |
| Nobody receives the platform's own alerts | Most are not sent by default; see [The platform's own alerts](alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts) |

## Related

- [Notification routing and receivers](notification-routing.en.md): the six receiver types, credentials, splitting, enforced notifications
- [The platform's own alerts](alerting-plane-self-liveness.en.md): heartbeat and platform monitoring
- [All generate-routes options](../cli-reference.en.md#generate-routes)
