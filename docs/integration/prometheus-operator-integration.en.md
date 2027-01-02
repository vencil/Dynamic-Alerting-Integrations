---
title: "Prometheus Operator Integration"
tags: [operator, integration, kube-prometheus-stack]
audience: [platform-engineer]
lang: en
---
# Prometheus Operator Integration

> **Language / 語言：** **English (Current)** | [中文](./prometheus-operator-integration.md)

For platform engineers who run the Prometheus Operator, usually through kube-prometheus-stack. Work through the five steps in order: Prometheus will then scrape the tenants' metrics and load the rules, and Alertmanager will notify each tenant as configured.

Still choosing between ConfigMaps and the Operator? Read the [deployment decision matrix](../getting-started/decision-matrix.en.md) first.

| What the Operator needs | Produced by | Form |
|---|---|---|
| Scrape config | The threshold-exporter chart, plus one you write | `ServiceMonitor` |
| Rule packs | `da-tools operator-generate` | `PrometheusRule` |
| Alert routes | `da-tools generate-routes` | A Secret the Alertmanager CR loads through `spec.configSecret` |

Routes do not use `AlertmanagerConfig`; [ADR-403](../adr/403-operator-native-integration-path.en.md) explains why.

## Before you start

- Prometheus ≥ 2.42 and Prometheus Operator ≥ 0.66.0. `helm upgrade` does not update CRDs; if you upgraded from an older version, [update them separately](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack#upgrading-chart). Both CRDs below must be found:

  ```bash
  kubectl get crd prometheusrules.monitoring.coreos.com servicemonitors.monitoring.coreos.com
  ```

- You have `da-tools` and the [`rule-packs/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/rule-packs) directory of the same version.
- You have a tenant config directory, `conf.d/`; see [Getting started for platform engineers](../getting-started/for-platform-engineers.en.md).

The examples assume everything runs in the `monitoring` namespace and the Helm release is named `kube-prometheus-stack`.

## 1. Configure Prometheus

Add this to the kube-prometheus-stack values:

```yaml
prometheus:
  prometheusSpec:
    externalLabels:
      da_cluster: cluster-a                  # this cluster's ID; set it even with one cluster
    ruleSelectorNilUsesHelmValues: false     # accept every PrometheusRule
    ruleSelector: {}
    serviceMonitorSelectorNilUsesHelmValues: false
    serviceMonitorSelector: {}
    probeSelectorNilUsesHelmValues: false    # only for endpoint probes
    probeSelector: {}
```

- `da_cluster` tells alerts from different clusters apart. If you manage the Prometheus CR yourself, set it in `spec.externalLabels`.
- You can keep your selectors as they are and put the labels they want on the generated objects instead; see [Rules are not loaded](#rules-are-not-loaded).

## 2. Scrape the metrics

### threshold-exporter

Set `rules.mode: operator` when you install the chart, and it creates the ServiceMonitor too:

```yaml
rules:
  mode: operator
  operator:
    serviceMonitor:
      labels:
        release: kube-prometheus-stack       # your Helm release name
```

Tenant config (`conf.d/`) still goes into ConfigMaps; see [GitOps deployment](gitops-deployment.en.md#split-the-configuration-without-init). ⚠️ The Operator does not read the rule and route ConfigMaps that page produces; for rules and routes, follow steps 3 and 4 below.

### The tenants' database exporters

With one namespace per tenant, the chart in step 3 creates this one and you can skip it. Otherwise write it yourself: put the tenants' namespaces in `namespaceSelector`, the label on the exporter Services in `selector`, and the Service's port name in `port`:

```yaml
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: tenant-exporters
  namespace: monitoring
  labels:
    release: kube-prometheus-stack
spec:
  namespaceSelector:
    matchNames:
      - db-a
      - db-b
  selector:
    matchLabels:
      prometheus.io/scrape: "true"        # a label, not an annotation; a mismatch reports no error
  endpoints:
    - port: metrics
      interval: 10s
      relabelings:
        # the namespace name is the tenant name
        - sourceLabels: [__meta_kubernetes_namespace]
          targetLabel: tenant
        # ⛔ the rules read only this job name; without it, healthy tenants look absent
        - targetLabel: job
          replacement: tenant-exporters
      metricRelabelings:
        # ⛔ copy as is: drops metrics that share a name with the platform's
        - sourceLabels: [__name__]
          action: drop
          regex: "(custom|namespace_job|namespace_pod|rule_pack_kubernetes|tenant|tenant_consumergroup|tenant_consumergroup_topic|tenant_instance|tenant_version):.*|(alertmanager_|container_|da_|federation_revocation_|kube_|kubelet_|prometheus_|tenant_api_|vector_).*|custom_recipe_info|federation_gateway_revocation_load_errors|federation_gateway_revoked_set_missing|federation_gateway_revoked_set_reload_rejected|rule_pack_builtin_defaults_info|tenant_expected_exporter|tenant_federation_requests_total|tenant_log_query_requests_total|tenant_metadata_info|threshold_exporter_config_info|up|user_severity_dedup|user_silent_mode|user_slo_objective|user_state_filter|user_threshold|user_threshold_unset"
```

Every ServiceMonitor or PodMonitor that scrapes tenant exporters needs this `metricRelabelings` block. Without it, one duplicate series from one tenant can silence an alert for every tenant.

### Platform components

The platform's own alerts read these components' metrics. For each chart you installed, turn on its ServiceMonitor (off by default):

| Chart | Values that turn it on | Values that let Prometheus in |
|---|---|---|
| `threshold-exporter` | `rules.mode: operator` | Any source is allowed by default |
| `tenant-api` | `serviceMonitor.enabled: true` | `networkPolicy.prometheusNamespace`, `networkPolicy.internalPortAllow.prometheusOperator` |
| `vector` | `serviceMonitor.enabled: true` | `networkPolicy.scrapeNamespaceLabel` |
| `federation-gateway` | `serviceMonitor.enabled: true` (needs `auditLog.enabled`, on by default) | `networkPolicy.scrapeNamespaceLabel` |
| `federation-reconciler` | `serviceMonitor.enabled: true` | `networkPolicy.scrapeNamespaceLabel` |

- By default these charts' NetworkPolicies admit only a Prometheus in the `monitoring` namespace. If yours runs elsewhere, change the values in the right-hand column.
- The ServiceMonitors carry `release: kube-prometheus-stack` by default; use `serviceMonitor.labels` for another release name.
- ⚠️ With federation installed but its ServiceMonitors off, `FederationRevocationReconcileStale` and `FederationAuditPipelineSilent` fire. That is the correct signal; turn them on.

### Endpoint probes (optional)

To probe tenants' URLs with blackbox_exporter, create one `Probe` per tenant. For the modules and thresholds, see [Endpoint probes in BYO Prometheus](infrastructure-and-endpoint-alerts.en.md#endpoint-probes).

```yaml
apiVersion: monitoring.coreos.com/v1
kind: Probe
metadata:
  name: tenant-probes-db-a
  namespace: monitoring
  labels:
    release: kube-prometheus-stack
spec:
  jobName: tenant-exporters           # ⛔ the rules read only this job name
  module: http_2xx
  interval: 30s
  prober:
    url: blackbox-exporter.monitoring:9115
  targets:
    staticConfig:
      static: ["https://shop.example.com/healthz"]
      labels:
        tenant: db-a
```

## 3. Load the rules

**The platform's rule packs** come from a chart; each pack is one `PrometheusRule`:

```bash
helm install rule-packs oci://ghcr.io/vencil/charts/rule-packs --version 0.0.0-dev -n monitoring \
  --set mode=operator --set 'scrape.tenantNamespaces={db-a,db-b}'
```

- `scrape.tenantNamespaces` also creates the tenants' ServiceMonitor of step 2. Leave it out if you wrote your own. The exporters' Services need the label `prometheus.io/scrape: "true"` and a port named `metrics`; if yours differ, change `scrape.serviceMonitor`. `matchLabels` merges with the default label; to replace the default, also pass `--set 'scrape.serviceMonitor.matchLabels.prometheus\.io/scrape=null'`.
- If your kube-prometheus-stack release has another name, add `--set operator.labels.release=<name>`.
- For `--version`, use a version newer than v2.9.0 from [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases); older ones do not have this chart. You can also clone this repository and use `./helm/rule-packs` without `--version`.
- If you applied the output of `operator-generate` with `kubectl apply` before, add `--take-ownership` (Helm 3.17 or later) so that the chart manages it.

**The tenants' own alerts** (`_custom_alerts`) are compiled separately:

```bash
da-tools compile-custom-alerts --config-dir conf.d \
  --out custom-rules/rule-pack-custom-alerts.yaml
da-tools operator-generate --components rules --gitops \
  --rule-packs-dir custom-rules/ --output-dir deploy/custom-rules/
kubectl apply -f deploy/custom-rules/
```

⛔ Without this block, custom alerts never fire and nothing reports an error; when a tenant changes a custom alert, run it again. When the last custom alert is removed, the first command refuses to empty the rule pack, exits 1, and the old rules stay in effect; if the removal is intended, run it again with `--allow-empty`. If your release has another name, `operator-generate` also needs `--selector-label release=<name>`.

If you would rather not use the chart, see [Deploy with Argo CD or Flux](#deploy-with-argo-cd-or-flux), where `operator-generate` writes every rule pack. Use one or the other, not both.

The platform pack, `da-rule-pack-platform`, leaves out the rules that have no use under the Operator:

<!-- operator-excluded-rules:begin -->
| Alert left out | Why |
|---|---|
| `PrometheusConfigReloadFailed` | kube-prometheus-stack's own `PrometheusBadConfig` covers the same failure |
<!-- operator-excluded-rules:end -->

⚠️ `ConfigReloaderHighRestarts` and `ConfigReloaderNotStarting` watch only the namespace named `monitoring`. `CronJobLastRunFailed` watches every CronJob in `monitoring`, and the CronJobs this project's charts ship in whatever namespace they are installed.

## 4. Set up the alert routes

### Prepare your own Alertmanager config

Save your existing config as `alertmanager.base.yaml` and keep it in version control. With kube-prometheus-stack, that is the `alertmanager.config` block of your values.

- It must be a complete config, with at least `route.receiver` and that receiver.
- ⛔ Do not use the contents of the `alertmanager-<CR name>-generated` Secret: that is the Operator's output.
- If you use custom templates (`templateFiles`), save each `.tmpl` as a file; they go into the Secret in the next step.
- To send the `Watchdog` heartbeat to an outside monitor, define a receiver named `watchdog-heartbeat` here; see [The platform's own alerts](alerting-plane-self-liveness.en.md). The platform's heartbeat route comes first, so kube-prometheus-stack's route that sends `Watchdog` to `null` no longer receives it.

### Generate it and write the Secret

```bash
da-tools generate-routes --config-dir conf.d --validate --strict

da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager.base.yaml -o alertmanager.yaml \
  --secret-mounts-out secret-mounts.json

kubectl create secret generic da-alertmanager-config -n monitoring \
  --from-file=alertmanager.yaml --dry-run=client -o yaml \
  | kubectl apply --server-side --force-conflicts -f -
```

- With custom templates, add `--from-file=<name>.tmpl` once per file. They are mounted under `/etc/alertmanager/config/`.
- Deal with every `WARN` printed while generating: it marks config that may lose or wrongly silence notifications.
- When `conf.d` changes, run it again with the **same** `alertmanager.base.yaml`; never feed the previous output back in.
- ⛔ The key in the Secret must be `alertmanager.yaml`. With a wrong name or key the Operator reports no error: it falls back to an empty config, and **every notification is dropped**.

### Point Alertmanager at it

```yaml
alertmanager:
  alertmanagerSpec:
    useExistingSecret: true           # the chart stops reading alertmanager.config and templateFiles
    configSecret: da-alertmanager-config
    minReadySeconds: 120              # after a restart, wait 2 minutes before notifying; the reason is below
    secrets:                          # every mounts[].name in secret-mounts.json
      - da-db-a
```

⛔ First check that every Secret listed under `secrets` exists (`kubectl get secret -n monitoring`). If one does not, the Alertmanager Pod cannot start.

`minReadySeconds` keeps silence working when Alertmanager restarts: without it, a restart notifies silenced tenants. 120 seconds suits the 30-second evaluation interval kube-prometheus-stack uses by default; for the reason, the cost and other intervals, see [BYO Alertmanager](byo-alertmanager-integration.en.md#3-deploy-and-reload). It needs Operator 0.88 and Alertmanager 0.30 or later; on an older Operator (from 0.82), add `name: dispatch.start-delay`, `value: 2m` to `additionalArgs` instead.

If you manage the Alertmanager CR yourself, put `configSecret`, `minReadySeconds` and `secrets` in its `spec`, and do not set `spec.alertmanagerConfiguration`: it overrides `configSecret`.

`secrets` lists the receivers' credentials, including those your own config uses (such as `watchdog-heartbeat`). They must be in Alertmanager's namespace. Leave one out, and the notifications that use it cannot be sent. For how to write credentials, see [Receiver credentials](notification-routing.en.md#keep-credentials-in-a-secret). Leave the paths alone: the Operator mounts where `generate-routes` expects by default.

### Other teams' AlertmanagerConfig objects

By default kube-prometheus-stack accepts `AlertmanagerConfig` objects from every namespace and puts their routes first. Alerts still reach the platform's routes, but an alert that matches one of theirs is **also** sent by them. To prevent that, make the selector match nothing:

```yaml
alertmanager:
  alertmanagerSpec:
    alertmanagerConfigSelector:
      matchLabels:
        dynamic-alerting.io/no-alertmanagerconfig: "true"   # no object carries this label
```

## 5. Check that it works

```bash
da-tools operator-check --namespace monitoring --secret-mounts secret-mounts.json

kubectl port-forward -n monitoring svc/prometheus-operated 9090 &
da-tools byo-check prometheus --prometheus http://localhost:9090

kubectl port-forward -n monitoring svc/alertmanager-operated 9093 &
curl -s localhost:9093/api/v2/status | jq -r '.config.original' | grep -A40 '^route:'
```

- `operator-check` looks at whether the objects exist and the Secrets are mounted. It cannot see a selector that does not match. In CI, add `--ci`; otherwise the exit code stays 0 when a check fails.
- `byo-check` looks at the config, metrics and rules Prometheus actually loaded.
- The last command shows the config Alertmanager is using; `route.routes` should start with the platform's routes.

## Deploy with Argo CD or Flux

Keep the generated files under one directory, `deploy/`, so that rules and Secrets are synced together:

```text
monitoring-config/
├── conf.d/                              # tenant config
├── rule-packs/
├── alertmanager/alertmanager.base.yaml  # your own Alertmanager config
└── deploy/                              # the only directory Argo CD / Flux syncs
    ├── rules/                           # operator-generate output
    └── secrets/                         # encrypted Secrets
        ├── da-alertmanager-config.yaml
        └── da-db-a.yaml
```

⛔ `alertmanager.yaml` may hold credentials in clear text, so never commit it as is. Encrypt it with [Sealed Secrets](https://github.com/bitnami-labs/sealed-secrets), or fetch it from outside with the [External Secrets Operator](https://external-secrets.io/).

Have CI regenerate the files whenever `conf.d/`, `rule-packs/` or `alertmanager/` changes. With Sealed Secrets:

```bash
da-tools generate-routes --config-dir conf.d --validate --strict
da-tools compile-custom-alerts --config-dir conf.d \
  --out rule-packs/rule-pack-custom-alerts.yaml
da-tools operator-generate --components rules --gitops \
  --rule-packs-dir rule-packs/ --output-dir deploy/rules/
da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager/alertmanager.base.yaml -o alertmanager.yaml \
  --secret-mounts-out secret-mounts.json
kubectl create secret generic da-alertmanager-config -n monitoring \
  --from-file=alertmanager.yaml --dry-run=client -o yaml \
  | kubeseal --cert sealed-secrets.pem --format yaml > deploy/secrets/da-alertmanager-config.yaml
rm alertmanager.yaml
```

- With custom templates, add `--from-file=<name>.tmpl` once per file to `kubectl create secret`, as in step 4. Without it, notifications that use the templates fail.
- Keep the first line: it rejects credentials written in clear text.
- When the list in `secret-mounts.json` changes, update `alertmanagerSpec.secrets` too, or the new receiver cannot send.
- If you already created a Secret of the same name by hand, run this first to hand it over to Sealed Secrets; otherwise later updates have no effect. Do it for every Secret you created by hand:

  ```bash
  kubectl annotate secret da-alertmanager-config -n monitoring sealedsecrets.bitnami.com/managed=true
  ```

The runner needs `kubectl` and `kubeseal`; for CI to commit the result, it also needs write access to the repo.

**Argo CD**

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dynamic-alerting-operator
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/your-org/monitoring-config
    targetRevision: main
    path: deploy
    directory:
      recurse: true               # without this, subdirectories are not synced
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```

**Flux**

```yaml
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: dynamic-alerting-operator
  namespace: flux-system
spec:
  targetNamespace: monitoring
  sourceRef:
    kind: GitRepository
    name: monitoring-config
  path: ./deploy
  prune: true
  interval: 5m
```

## Move over from ConfigMap mode

1. Do steps 1–3 above, and leave routing alone for now. Check that the new Prometheus loads the rules without evaluation errors.
2. Extract your original Alertmanager config to use as the source:

   ```bash
   kubectl get configmap alertmanager-config -n monitoring \
     -o jsonpath='{.data.alertmanager\.base\.yml}' > alertmanager.base.yaml
   ```

   If the file is empty, replace `alertmanager\.base\.yml` in the command with `alertmanager\.yml` and extract again. If its first line is `# GENERATED by`, it is an output; use the original in your Git instead. If kube-prometheus-stack's `alertmanager.config` already has receivers or routes of your own, merge them in too.

3. In a maintenance window, do step 4, then use the last command of step 5 to confirm that Alertmanager has switched to the new routes.
4. Only then stop the old Prometheus from sending alerts: remove the `alerting:` block from the old `prometheus.yml` and reload it. ⛔ Keep this order: if you stop the old one before the new routes are live, nobody receives the alerts in between. Do not delete the old Prometheus yet.

   ⚠️ While both send, one event may be notified twice.

5. After a few days without problems, delete the old rule ConfigMaps.

[`da-tools migrate-to-operator`](../cli-reference.en.md#migrate-to-operator) converts rule ConfigMaps you wrote yourself into `PrometheusRule` objects and comes with a checklist.

### Go back to ConfigMap mode

1. Re-apply the old rule ConfigMaps and Alertmanager config from Git.
2. Set the chart's `rules.mode` back to `configmap`, and let the old Prometheus send alerts again.
3. Restore the Alertmanager CR's `configSecret`, then delete the new rules: `helm uninstall rule-packs -n monitoring` for the chart, and `kubectl delete -f deploy/custom-rules/` for custom alerts; if `operator-generate` wrote every pack, `kubectl delete -f deploy/rules/`. With Argo CD or Flux, remove `deploy/rules/` from Git instead; a direct delete is synced back.

⚠️ Do not use `kubectl get -o yaml` output as the backup: it carries `resourceVersion`, so it cannot be applied once the object is deleted.

### Remove AlertmanagerConfig objects left by an older version

Older da-tools versions generated an `AlertmanagerConfig` per tenant. Finish step 4 first, then delete them; in the reverse order there is a period with no tenant routes.

```bash
kubectl delete alertmanagerconfig -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting
```

## Troubleshooting

### Rules are not loaded

Compare the labels Prometheus wants with those on the objects:

```bash
kubectl get prometheus -n monitoring -o jsonpath='{.items[0].spec.ruleSelector}'
kubectl get prometheusrule -n monitoring --show-labels
```

Generated objects carry `release: kube-prometheus-stack` and `prometheus: kube-prometheus` by default. If they do not match, regenerate with `--selector-label`. For a ServiceMonitor that is not selected, compare `serviceMonitorSelector` the same way.

### Metrics from other namespaces are missing

Prometheus's ServiceAccount needs permission to read those namespaces, and the chart's NetworkPolicy has to let it in (see [Platform components](#platform-components)).

### No notifications at all

```bash
kubectl get alertmanager -n monitoring -o jsonpath='{.items[0].spec.configSecret}'
kubectl get secret da-alertmanager-config -n monitoring -o jsonpath='{.data}' | jq 'keys'
```

The first must print `da-alertmanager-config`; the second must list `alertmanager.yaml`.

### generate-routes refuses the source config

Exit code 1 means `alertmanager.base.yaml` is an earlier output, or contains receivers the platform generates, such as `tenant-*` or `platform-enforced*`. Use your own original config and delete the parts that were pasted in. Exit code 2 means the file is empty or is not a complete Alertmanager config.

### AlertmanagerNotificationsFailing

One kind of notification (Slack or email, for example) failed more than 1% of the time over 15 minutes.

1. Read Alertmanager's log. The line for a failed send names the receiver and the reason:

   ```bash
   kubectl logs -n monitoring -l app.kubernetes.io/name=alertmanager -c alertmanager --tail=200
   ```

   If Alertmanager was not deployed by the Prometheus Operator, use the label `app=alertmanager`.

2. Act on the reason:

   | Reason in the log | What to do |
   |---|---|
   | Cannot read `/etc/alertmanager/secrets/…` | The credential is not mounted. Add that Secret to the Alertmanager CR's `spec.secrets`, and check that it exists and has the key |
   | 401, 403 | The credential expired or lacks permission; replace it |
   | Unreachable or timed out | The other service is down, or outbound traffic is blocked |

3. With the Prometheus Operator, also run `da-tools operator-check --namespace monitoring --secret-mounts secret-mounts.json`; it lists the Secrets that are not mounted.

⚠️ This alert counts all tenants on the same kind of notification together. With many tenants, one tenant's failures may stay under 1% and never fire it; the log is how you find those. Webhook failures belong to another alert, `AlertmanagerWebhookNotificationsFailing`.

## Related documents

- [ADR-403: Operator integration path](../adr/403-operator-native-integration-path.en.md): why it is designed this way
- [`operator-generate`](../cli-reference.en.md#operator-generate), [`generate-routes`](../cli-reference.en.md#generate-routes), [`operator-check`](../cli-reference.en.md#operator-check): every option and exit code
