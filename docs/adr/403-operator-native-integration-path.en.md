---
title: "ADR-403: Operator-Native Integration Path"
tags: [adr, architecture, operator]
audience: [platform-engineers]
lang: en
---

# ADR-403: Operator-Native Integration Path

> **Language / 語言：** **English (Current)** | [中文](./403-operator-native-integration-path.md)

## Status

**Accepted** (2026-04-04)

## Decision in brief

**The core platform (threshold-exporter + Rule Packs) does not depend on the deployment path; the toolchain handles the difference between the two.**

## Background

The Prometheus Operator (kube-prometheus-stack) is the mainstream way to deploy Prometheus on Kubernetes. It replaces ConfigMaps with CRDs (`PrometheusRule`, `ServiceMonitor`, `AlertmanagerConfig`) and loads configuration through label selectors. The platform has to serve ConfigMap users and Operator users alike without changing threshold-exporter.

The problems to handle:

1. **Rule Packs must be removable and updatable one at a time, on both ways of mounting.** The platform ships many Rule Packs (Kubernetes, JVM, Nginx, various databases, and so on). A deployer must be able to remove the packs they do not need (for example to use their own rule system instead), each pack must be updatable on its own, and a missing optional pack must not stop Prometheus from starting. ConfigMap users mount Rule Packs through a projected volume (a Kubernetes volume that merges several ConfigMaps into one directory); Operator users need PrometheusRules.
2. **The Operator loads only CRDs whose labels match**: PrometheusRule / ServiceMonitor labels must match the Prometheus `ruleSelector` / `serviceMonitorSelector`, which differ between installs.
3. **GitOps needs reproducible output**: YAML carrying server-side fields such as `resourceVersion` or `creationTimestamp` keeps ArgoCD / Flux reporting OutOfSync.
4. **The platform routes must come first.** The Watchdog heartbeat must reach an external dead-man's switch (a dead alerting pipeline is noticed because the heartbeat stops); a tenant's custom alerts must stay isolated in their own subtree and must not flow into the cluster's NOC routes. Both depend on route order: Alertmanager matches top-down, and the first matching route without `continue: true` takes the alert.

Point 4 is why routing is not generated as `AlertmanagerConfig`. How the Operator merges `AlertmanagerConfig` (Prometheus Operator v0.95.0, `pkg/alertmanager/amcfg.go`):

- a CR's routes always go **before** the global routes, and its top-level routes are forced to `continue: true` (keep matching after a match);
- the default `alertmanagerConfigMatcherStrategy: OnNamespace` adds `namespace="<the CR's namespace>"` to the CR's routes and inhibit rules.

So with one CR per tenant: the platform routes cannot come first; a tenant route only matches alerts carrying `namespace="monitoring"` (where the CRs live); and a matched alert still flows on into the global routes because of `continue: true`, so custom isolation does not hold. kube-prometheus-stack also sends Watchdog to `null` by default.

## Decision

- **Rule Packs have one source, `rule-packs/rule-pack-<pack>.yaml`, and each pack is delivered on its own.** A Rule Pack is a set of Prometheus rules shipped with the platform (recording rules and alert rules), one file per database or purpose.
  - **ConfigMap path**: each pack is one ConfigMap, `prometheus-rules-<pack>` (generated from the source by `make rulepack-configmaps`), and they are mounted together into Prometheus's rules directory through a projected volume. Optional packs set `optional: true`: the Pod still starts when that ConfigMap does not exist, so deleting the ConfigMap unloads the pack. Required packs (`required: true` in `rule-packs/pack-catalog.yaml`) do not: without them, alerts such as Silent Mode and tenant-exporter liveness would vanish without a sound, so the Pod does not start when their ConfigMap is missing, instead of silently running without those rules.
  - **Operator path**: `da-tools operator-generate` produces one PrometheusRule per pack plus the ServiceMonitor for threshold-exporter; `da-tools operator-check` verifies that the Operator loaded them.
  - **One Helm chart, `rule-packs`, serves both paths**: `mode` chooses ConfigMaps or PrometheusRules, still one object per pack, with the names and content described above. `disabledPacks` leaves out single packs and refuses to install when a required one is listed. Given the tenants' namespaces, it also writes the config that scrapes their exporters (on the ConfigMap path, the platform components' too). `make rulepack-configmaps` writes the rules and scrape config in the chart from the same source; nothing in it is written by hand.
- **Alertmanager routing has one generator: `da-tools generate-routes`.** Output = merge(your own Alertmanager config, the conf.d tenant directory), always in this order: the platform routes (Watchdog heartbeat, the `component="custom"` isolation subtree, the synthetic probe, the sentinel alerts the platform uses internally, and `migrated-alerts-shadow` for alerts running beside the old rules during a migration) → your own routes (in their order) → the tenant routes. The ConfigMap path puts the result in the Alertmanager ConfigMap (or uses `--apply`); the Operator path puts the same result in a Secret and points the Alertmanager CR's `spec.configSecret` at it. Both paths apply **the same** config file, not two versions generated separately that must be kept in agreement.

### Example: mounting Rule Packs

The `rules` volume in `k8s/03-monitoring/deployment-prometheus.yaml` (excerpt): the optional MariaDB pack sets `optional: true`, the required platform pack does not.

```yaml {.quote src="k8s/03-monitoring/deployment-prometheus.yaml"}
- name: rules
  projected:
    sources:
      - configMap:
          name: prometheus-rules-mariadb
          optional: true
          items:
            - key: mariadb-recording.yml
              path: mariadb-recording.yml
            - key: mariadb-alert.yml
              path: mariadb-alert.yml
      # ...
      - configMap:
          name: prometheus-rules-platform
          items:
            - key: platform-alert.yml
              path: platform-alert.yml
```

The volume is mounted at `/etc/prometheus/rules`, and Prometheus reads it with `rule_files: ["/etc/prometheus/rules/*.yml"]`. After `kubectl delete cm prometheus-rules-mariadb -n monitoring`, `mariadb-recording.yml` and `mariadb-alert.yml` disappear from the rules directory and the other packs keep working; without `prometheus-rules-platform`, the Pod does not start.

The same packs on the Operator path: `da-tools operator-generate --components rules` emits one PrometheusRule per pack, named `da-rule-pack-<pack>`.

For the file mapping, how a pack's groups are split across ConfigMap keys, and the steps to unload and restore a pack, see [`rule-packs/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/README.md) §交付到 Prometheus (delivery to Prometheus).

### Example: Alertmanager routing

One tenant in conf.d, and one critical route in your own config:

```yaml
# conf.d/team-a.yaml
tenants:
  team-a:
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/team-a"
```

```yaml
# alertmanager.yaml (your own config, the source)
route:
  receiver: ops-default
  routes:
  - matchers: ['severity="critical"']
    receiver: ops-pager
receivers:
- name: ops-default
- name: ops-pager
  webhook_configs: [{url: 'https://pager.example.com/hook'}]
```

```bash
da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager.yaml -o out.yaml
# Operator path: into the configSecret (the key must be alertmanager.yaml)
kubectl create secret generic alertmanager-routing -n monitoring \
  --from-file=alertmanager.yaml=out.yaml --dry-run=client -o yaml | kubectl apply --server-side --force-conflicts -f -
```

The `route.routes` of `out.yaml` go, in order, to: `watchdog-heartbeat`, `custom-alerts-firehose`, `synthetic-receiver`, `sentinel-sinkhole`, `migrated-alerts-shadow`, `ops-pager`, `tenant-team-a`. Testing destinations with `amtool config routes test --config.file=out.yaml`:

| Alert labels | Delivered to |
|---|---|
| `alertname=Watchdog` | `watchdog-heartbeat` |
| `alertname=HighCPU tenant=team-a severity=warning` | `tenant-team-a` |
| `alertname=MyRule component=custom tenant=team-a severity=critical` | `tenant-team-a` (the tenant child route of the custom subtree, not `ops-pager`) |
| `alertname=NodeDown severity=critical` | `ops-pager` |

In this example neither `ops-default` nor `watchdog-heartbeat` has a notification integration, so `generate-routes` prints one WARN line for each (the exit code is unaffected); wire them up in a real deployment.

kube-prometheus-stack points at it with `alertmanager.alertmanagerSpec.configSecret: alertmanager-routing`; the Operator reads that Secret's `alertmanager.yaml` key.

## Consequences and known limitations

- **On the ConfigMap path the manifest lists every pack**: adding a pack means adding a source to the projected volume. `check_configmap_mount_completeness.py` (pre-commit) blocks a rules ConfigMap that is not mounted, a key that is not projected, a projected key that does not exist, and a required pack set to `optional: true`.
- **Unloading applies to the whole Prometheus**: deleting a pack's ConfigMap removes that pack for every tenant; it is not a per-tenant switch. The reference deployment loads every pack by default: a pack whose exporter is not deployed has no metrics to evaluate and fires no alerts. The exception is the required `platform` pack: its `ThresholdExporterAbsent` (`absent(up{job="threshold-exporter"} == 1)`) fires whenever threshold-exporter is missing, which is what it is for.
- **The chart does not change your Prometheus**: on the ConfigMap path you still add the mounts and `rule_files`; the install prints what to paste. Tenants' custom alerts are not in the chart.
- **`optional` only covers a missing ConfigMap**: when any pack's rule file has a syntax error, Prometheus fails to start; a reload while running is rejected as a whole, and every pack stays at the last version that loaded.
- **Rule Pack changes take effect on their own; the main config does not**: Prometheus does not watch rule files itself; the config-reloader sidecar in the same Pod watches the rules directory and calls Prometheus's `/-/reload` when the content changes, so changing the Rule Packs needs no restart. The main config `prometheus.yml` is mounted with `subPath`, and Kubernetes does not propagate ConfigMap updates into a file mounted with `subPath`, so changing it still needs a Pod restart.
- **The rules of tenants' custom alerts are compiled from the deployer's conf.d; this repo ships none**: on the ConfigMap path `make configmap-assemble` writes `prometheus-rules-custom-alerts`, which the reference deployment mounts (`optional: true`, so Prometheus starts before it exists). On the Operator path, put the pack `da-tools compile-custom-alerts` writes in the directory `operator-generate` reads; it becomes the PrometheusRule `da-rule-pack-custom-alerts`.
- **One more step on the Operator path**: when conf.d changes, run `generate-routes` again and update the Secret (with GitOps, put the output in the pipeline). In return both paths have the same routing and the same tests.
- **If the Alertmanager CR also selects `AlertmanagerConfig`s** (`alertmanagerConfigSelector` set; kube-prometheus-stack defaults both `alertmanagerConfigSelector` and `alertmanagerConfigNamespaceSelector` to `{}`, which selects every AlertmanagerConfig in every namespace), those CRs' routes still go before the configSecret's routes. The platform does not generate CRs; AlertmanagerConfigs labelled `app.kubernetes.io/part-of=dynamic-alerting` were left behind by an early `operator-generate` and should be deleted, and `operator-check` reports them as WARN. Other teams' CRs cannot take an alert away, because of `continue: true`, but they can deliver it a second time; to have nothing ahead of the platform routes, set the selector so it selects no `AlertmanagerConfig`.
- **Refused flags**: `operator-generate --components alertmanager` and the flags that only served `AlertmanagerConfig` (`--config-dir`, `--api-version`, `--receiver-template`, `--secret-name`, `--secret-key`) exit 2, with a message giving the `generate-routes` and configSecret steps; `migrate-to-operator` does not produce `AlertmanagerConfig` either.
- **PrometheusRule labels must match the selector**: `operator-generate` sets `release=kube-prometheus-stack` by default; use `--selector-label` when the Helm release name differs, and `operator-check` reports when they are not loaded.
- **The platform Rule Pack is a few rules short on the Operator path**: rules that read a metric source kube-prometheus-stack does not have (for example `PrometheusConfigReloadFailed`) are left out of the PrometheusRule; `operator-generate` names each one on stderr and in that PrometheusRule's `dynamic-alerting.io/operator-excluded-rules` annotation.
- **`--gitops`** emits sorted keys with no timestamps or server-side fields, so the same input produces the same YAML; `--kustomize` also writes a `kustomization.yaml`; `drift_detect.py --mode operator` compares the PrometheusRules in the cluster against a local directory.
- **Telling whether a cluster has the Operator**: `operator-check`'s first check is whether the `prometheusrules.monitoring.coreos.com` CRD is installed.
- **Not done yet**: automation for deploying the CRDs with an ArgoCD ApplicationSet in multi-cluster federation.

### Architecture boundary

- **threshold-exporter watches no CRD**; it reads `conf.d/` only (reloading when the SHA-256 of the content changes). This keeps the exporter runnable outside Kubernetes. threshold-exporter's Helm chart ships no Rule Packs on either path; `rules.mode` only decides whether a ServiceMonitor is created for the exporter (only with `operator`).
- **Tools only read, transform and write.** `operator-generate` reads `rule-packs/` and writes CRD YAML; it does not connect to the cluster or run `kubectl apply`. `generate-routes --apply` is its only mode that changes the cluster, and it belongs to the ConfigMap path.
- Before adding an Operator-related tool, ask three questions: does it change threshold-exporter's input interface? Does it need the exporter to call the Kubernetes API? Is it only read, transform, write? A "yes" to either of the first two means no; only a "yes" to the third makes it toolchain work.
- **No separate operator for a CRD-native self-service interface.** `da_assembler` (the program that renders `ThresholdConfig` CRs into conf.d files) is not a deployment path; it is kept for local debugging only, because it bypasses CI: a CR-declared alert would emit metrics with no rule CI compiled for it. It renders once and exits: `--render-cr` renders one CR file (`make assembler-render`), and `--once` lists the CRs in the cluster and renders each of them once (as the identity of `--kubeconfig` or the default kubeconfig; inside a pod, as that pod's identity). It has no watch mode and does not delete the files of a CR that is no longer in the cluster: those are removed by hand. The `ThresholdConfig` CRD is not in the Helm chart and is not installed by default (`make assembler-install-crd` installs it by hand); without it, `kubectl apply` of a `ThresholdConfig` is refused on the spot instead of being accepted silently with nothing to process it. If customers explicitly need a kubectl-native interface later, it becomes an optional watch mode inside tenant-api, reusing its existing single-writer mechanism ([ADR-304](304-tenant-api-has-exactly-one-writer.en.md)), with no new component and no new release line; it is not implemented today. That watch mode has to meet three conditions, or conf.d silently drifts from the CRs in the cluster:
  - **Which files may be deleted is decided by an explicitly recorded ownership list** (kept on an object in the cluster, for example), not inferred from file headers. A hand-written file with a copied header, the output of a one-shot render and the file of a same-named CR in another namespace all look like its own; judging by the header deletes them. kubectl's ApplySet moved to an explicit list for this reason.
  - **Periodic resync**: list every CR and reconcile the whole conf.d at an interval, not only on events. Reacting to events alone never handles a CR deleted while it was down, or an event skipped while conf.d refused writes.
  - **On 410 Gone (the remembered resourceVersion has expired) from a watch, clear it and list again.** The 410 can come as the response to opening the watch or as an ERROR event in the stream; both have to be handled. Reconnecting with the expired resourceVersion only keeps failing.

## Alternatives considered

- **All Rule Packs in one ConfigMap**: simple to set up, but no single pack can be removed, and packs with different update cycles are hard to version together. Rejected.
- **A custom controller that injects rules at runtime**: the set of Rule Packs could change at runtime, but a custom controller would have to be introduced and maintained, which is complex. Rejected.
- **One Helm subchart per Rule Pack**: each pack could be installed on its own, but Helm releases become fragmented and dependencies between charts are hard to manage. Rejected.
- **Rule Packs inside threshold-exporter's chart**: one chart fewer to install, but the rules' ConfigMaps must be in Prometheus's namespace and the exporter need not be; tied together, they could only be moved and upgraded together. Rejected.
- **Turning threshold-exporter into a Kubernetes Operator** (watching a `DynamicAlertTenant` CRD): the core would gain a controller and CRDs, greatly increasing complexity and binding it to Kubernetes; the existing file hot-reload is proven. Rejected.
- **Documentation only, no tools**: users reported that hand-converting each Rule Pack into a PrometheusRule is slow and error-prone, and GitOps needs reproducible output. Rejected.
- **One `AlertmanagerConfig` per tenant on the Operator path**: because of the merge described under "Background" point 4, the platform routes cannot come first, tenant routes are limited by the namespace matcher, and custom alerts flow into the global routes. Replaced by the configSecret.
- **A single platform `AlertmanagerConfig` carrying the platform routes**: the CR is still forced to `continue: true` and given a namespace matcher, Watchdog and sentinel alerts do not necessarily carry the CR's namespace, and its order relative to other CRs is not guaranteed. Rejected.
- **Documenting `alertmanagerConfigMatcherStrategy: None` and keeping per-tenant CRs**: fixes the namespace matcher, but `continue: true` and ordering remain, and a second route generator would have to be kept in agreement with `generate-routes`. Rejected.

## Related

| Document | Relation |
|-----|------|
| [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) | Severity dedup inhibit rules, generated by `generate-routes` |
| [ADR-401](401-multi-cluster-deployment.en.md) | CRD deployment in federation has to account for the edge / central split |
| [ADR-104](104-cross-domain-routing-profiles-and-domain-policies.en.md) | Routing profiles, expanded by `generate-routes` |
| [Rule Packs](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/README.md) | The Rule Pack list, the ConfigMap file mapping, unload and restore steps |
| [Prometheus Operator integration](../integration/prometheus-operator-integration.en.md) | The procedure: selectors, rules, configSecret, GitOps |
| [CLI reference §generate-routes](../cli-reference.en.md#generate-routes) | Merge rules and exit codes |
| [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack) | Upstream Helm chart |
| [Prometheus Operator API](https://prometheus-operator.dev/docs/api-reference/api/) | CRD API documentation |
| [Kubernetes projected volumes](https://kubernetes.io/docs/concepts/storage/projected-volumes/) | Upstream description of projected volumes and `optional` |
