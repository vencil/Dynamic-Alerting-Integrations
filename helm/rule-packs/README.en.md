# rule-packs chart

> 中文：[README.md](README.md)

Installs the platform's alert rules into your own Prometheus, and can also write the config that scrapes your tenants' exporters. It creates configuration objects only and runs no program.

- **With a Prometheus you configure yourself**: [steps](../../docs/integration/byo-prometheus-integration.en.md#step-3-load-the-rule-packs)
- **With Prometheus Operator**: [steps](../../docs/integration/prometheus-operator-integration.en.md#3-load-the-rules)
- **Every value**: [VALUES.md](VALUES.md)

## Install

```bash
helm install rule-packs oci://ghcr.io/vencil/charts/rule-packs --version 0.0.0-dev -n monitoring \
  --set 'scrape.tenantNamespaces={db-a,db-b}'
```

For `--version`, use a version from [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases); one ending in `-dev` is the placeholder in the source tree and cannot be installed.

⚠️ Use a version newer than v2.9.0; older ones do not have this chart. You can also clone this repo and use `./helm/rule-packs` without `--version`.

## Before you install

- **Install it into the namespace of your Prometheus.** A Pod can mount only ConfigMaps of its own namespace.
- **`mode: configmap` does not take effect by itself.** You add the mounts and `rule_files` to Prometheus; the install prints what to paste, and `helm get notes` shows it again.
- **Alerts go out as soon as the rules load.** Prepare the [silent-mode rules and the heartbeat receiver](../../docs/integration/byo-alertmanager-integration.en.md) first.
- **Tenants' custom alerts are not included.** They are compiled from your conf.d; both sets of steps above say how.

## Values you are most likely to change

| Parameter | When |
|---|---|
| `mode` | `operator` with Prometheus Operator: creates PrometheusRules |
| `scrape.tenantNamespaces` | With one namespace per tenant, list them and the chart writes the scrape config. Names only, no regex |
| `disabledPacks` | To leave packs out, for example `{oracle,db2}`. `platform`, `liveness` and `operational` cannot be left out |
| `operator.labels.release` | Your kube-prometheus-stack release has another name than `kube-prometheus-stack` |
| `scrape.serviceMonitor` | In operator mode, the exporters' Services use another label or port name. `matchLabels` merges with the default label; set `prometheus.io/scrape` to `null` to drop it |

The scrape config of `configmap` mode needs Prometheus 2.43 or later (`scrape_config_files`). If several namespaces belong to one tenant, or tenants share a namespace, leave `scrape.tenantNamespaces` empty and write the job yourself: see [other mappings](../../docs/integration/byo-prometheus-integration.en.md#other-mappings).

## Hand existing objects over to the chart

If you applied the rule packs with `kubectl apply` before, the install fails because objects of the same names exist. Add `--take-ownership` (Helm 3.17 or later) and the chart manages them from then on; names and content stay the same.

## Change a rule

`files/` is generated; do not edit it. Change `rule-packs/` and run `make rulepack-regen`.
