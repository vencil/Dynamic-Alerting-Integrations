---
title: "Platform Engineer Guide"
tags: [getting-started, platform-setup]
audience: [platform-engineer]
version: v2.9.0
lang: en
---
# Platform Engineer Guide

> **Language / 語言：** **English (Current)** | [中文](./for-platform-engineers.md)

For whoever deploys and runs the platform: try it, deploy it, then day-to-day tasks and the security checks before production.

| I want to | Look here |
|---|---|
| See it run on my own machine first | [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md); Docker only |
| Walk through the whole flow on the command line | [Hands-on lab](hands-on-lab.en.md) |
| Deploy to Kubernetes | [Deploy](#deploy) |
| Change defaults, routing or Rule Packs | [Common operations](#common-operations) |
| Check security before production | [Production security](#production-security) |

## Three things to know first

1. **threshold-exporter turns configuration into metrics.** It reads the YAML in `conf.d/` and exports each tenant's thresholds. It normally runs as two replicas.
2. **Rule Packs are ready-made alert rules.** There is one per database or service; each compares a real metric with the tenant's threshold. The number of rules does not grow with the number of tenants.
3. **Configuration is layered.** `_defaults.yaml` holds the platform defaults, `_profiles.yaml` holds shared templates, and a tenant file only says what is different. The layer closest to the tenant wins.

The whole way from configuration to notification is in [The journey of one threshold](../adr/threshold-journey.en.md).

## Deploy

Four steps, in order:

| Step | How |
|---|---|
| 1. Choose how to deploy | Operator if you already run kube-prometheus-stack, ConfigMap otherwise; if unsure, [compare the two](decision-matrix.en.md) |
| 2. Deploy the configuration and threshold-exporter | [GitOps deployment](../integration/gitops-deployment.en.md): `da-tools init` generates the files and the CI. For the bare commands see its [Helm section](../integration/gitops-deployment.en.md#helm) |
| 3. Connect monitoring | [Your own Prometheus](../integration/byo-prometheus-integration.en.md), [your own Alertmanager](../integration/byo-alertmanager-integration.en.md), or the [Prometheus Operator](../integration/prometheus-operator-integration.en.md) |
| 4. Deploy the UI (optional) | [Next section](#deploy-tenant-api--da-portal-tenant-manager) |

> 💡 Not sure which Rule Packs you need, or how much capacity? Use the [Rule Pack Selector](../assets/jsx-loader.html?component=rule-pack-selector) and the [Capacity Planner](../assets/jsx-loader.html?component=capacity-planner).

If you have no monitoring yet and just want this repository's reference deployment:

```bash
# Apply only *.yaml; the *.json files next to them are Grafana dashboards, not K8s manifests
for f in k8s/03-monitoring/*.yaml; do kubectl apply -f "$f"; done
kubectl get configmap -n monitoring | grep prometheus-rules
```

### Deploy tenant-api + da-portal (Tenant Manager)

This lets tenants change their own thresholds, notifications, custom alerts and maintenance mode in a browser; each save becomes a pull request. First read ["Before you install" in the chart's README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.en.md): for now you build three images yourself, and the OAuth app and `oauth2-proxy-secrets` for login must exist beforehand.

⚠️ The commands below fit the chart of the next release; the released 2.9.8 lacks these parameters. Until then, install from the repo with images you build; the [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.en.md) says how. <!-- image-caveat: v2.9.0 -->

```bash
kubectl create namespace tenant-api
kubectl label namespace tenant-api pod-security.kubernetes.io/enforce=restricted
# FORGE_TOKEN: a GitHub or GitLab token that can push branches and open PRs/MRs
kubectl -n tenant-api create secret generic tenant-api-vcs --from-literal=token="$FORGE_TOKEN"
helm install tenant-api oci://ghcr.io/vencil/charts/tenant-api --version 0.0.0-dev -n tenant-api --create-namespace \
  --set gitRepoUrl=https://github.com/your-org/your-config-repo.git \
  --set writeBack.mode=pr-github \
  --set writeBack.github.repo=your-org/your-config-repo \
  --set writeBack.token.secretName=tenant-api-vcs
```

Turn on its Ingress to use it from a browser; the UI is already in the same pod. Then decide:

| Decide | Look here |
|---|---|
| Who can see and change which tenants | [RBAC](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md) |
| Whether a write becomes a PR or a direct commit | [How writes are delivered](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md#寫入怎麼送出去); use PR mode in production |
| Which notification domains are allowed | Put the policy file in a ConfigMap you manage and name it in `generator.policy.existingConfigMap` |
| Backup and restore | [OPERATIONS](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#state-store-的備份與還原). ⛔ Never restore a backup with `kubectl apply` |

⚠️ The Git repository holding conf.d cannot use filters such as git-lfs or git-crypt; tenant-api refuses to start ([why](../api/tenant-api-hardening.en.md#a-driver-in-the-git-configuration-git_driver_configured)).

If you only need the offline tools, without login, install `helm install da-portal oci://ghcr.io/vencil/charts/da-portal --version 0.0.0-dev -n monitoring` instead.

⚠️ v2.9.0 did not publish this chart. Until the next release, clone this repo, use `./helm/da-portal` instead, [build the image yourself](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/README.md#自己-build), push it to a registry the cluster can pull from, and point `image.repository` and `image.tag` at it. The chart in the repo cannot run the v2.9.0 image: nginx refuses to start. <!-- image-caveat: v2.9.0 -->

## Common operations

### Set the platform defaults

```yaml
# conf.d/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 80   # 80 for every tenant that sets nothing itself
  mysql_replication_lag: 60            # in seconds

_routing_defaults:                     # a sibling of defaults:, not inside it
  receiver:
    type: slack
    api_url: {secret: {key: slack-api-url}}
    channel: "#{{tenant}}-team"        # {{tenant}} becomes the tenant's name
  group_wait: "30s"
  repeat_interval: "4h"
```

- A key you leave out uses the platform's built-in value. A key with no built-in value alerts only once the tenant sets one.
- To turn a threshold off platform-wide, write `"disable"` in place of the number. A subdirectory or tenant that gives a value turns it back on.
- ⚠️ Never put `_routing` under `defaults:`. The exporter drops the whole `defaults:` block, and every platform threshold with it; `validate-config` stops you.

The full merge rules are in the [inheritance and merge specification](../design/conf-d-inheritance.en.md).

### Share settings between tenants

| To share | Write it in | A tenant refers to it with |
|---|---|---|
| Thresholds | `profiles:` in `_profiles.yaml` | `_profile: <name>` |
| Notification settings | `routing_profiles:` in `_routing_profiles.yaml` | `_routing_profile: <name>` |

```yaml
# conf.d/_profiles.yaml
profiles:
  standard-db:
    mysql_connection_usage_percent: "80"
    container_memory: "85"
```

A key the tenant writes itself wins over the profile.

### Control where notifications go

| To | Do this |
|---|---|
| Always send the NOC a copy | `_routing_enforced` in `_defaults.yaml`; see [Platform enforced notifications](../integration/notification-routing.en.md#platform-enforced-notifications) |
| Forbid a channel for some tenants | `_domain_policy.yaml`; example in [Step 8 of the hands-on lab](hands-on-lab.en.md#step-8-block-a-channel-the-policy-forbids) |
| Limit the domains webhooks may reach | `allowed_domains` in the policy file; see [Restrict webhook domains](../integration/gitops-deployment.en.md#restrict-webhook-domains). Without it there is no limit |

Notification settings merge in this order: `_routing_defaults` → routing profile → the tenant's `_routing` → `_routing_enforced`. To see where one tenant's result comes from, run `da-tools explain-route --config-dir conf.d --tenant <tenant>`.

### Turn a Rule Pack off

Delete its ConfigMap; see [Rule Packs](../rule-packs/README.md). `liveness`, `operational` and `platform` cannot be turned off.

### Check the configuration

| To find out | Command |
|---|---|
| Whether the configuration has mistakes | `da-tools validate-config --config-dir conf.d` |
| Whether routes can be generated and follow the policy | `da-tools generate-routes --config-dir conf.d --validate --strict` |
| Who a change affects | `da-tools config-diff --old-dir conf.d.baseline --new-dir conf.d` |
| Which alerts are noisy or ignored | `da-tools alert-quality --prometheus http://localhost:9090` |
| Whether tenants follow your rules (`_policies`) | `da-tools evaluate-policy --config-dir conf.d` |
| Whether the number of series will reach the limit | `da-tools cardinality-forecast --prometheus http://localhost:9090` |

In CI, add `--ci` to the last three so that a failure returns non-zero. How to run `da-tools`, and every flag, is in the [CLI reference](../cli-reference.en.md).

⚠️ `--strict` needs an image newer than v2.9.0; v2.9.0 does not know the flag. <!-- image-caveat: v2.9.0 -->

## Production security

All security settings are in [Governance & Security](../governance-security.en.md). These are the ones you do yourself:

- **Keep port-forward on localhost.** `127.0.0.1` is the default; do not add `--address 0.0.0.0`.
- **Replace the Grafana password.** `secret-grafana.yaml` in the repository is a development placeholder.

  ```bash
  kubectl create secret generic grafana-credentials \
    --from-literal=admin-user=admin \
    --from-literal=admin-password="$(openssl rand -base64 24)" \
    -n monitoring --dry-run=client -o yaml | kubectl apply -f -
  ```

- **Block the management ports of Prometheus and Alertmanager with a NetworkPolicy.** `/-/reload` needs no authentication on either, and with `--web.enable-lifecycle` Prometheus can also be shut down through `/-/quit`. Use ClusterIP Services, not NodePort or LoadBalancer. The config-reloader in the same pod uses loopback and is unaffected.
- **Limit who can reach threshold-exporter.** It speaks plain HTTP without authentication and lists tenant names and thresholds. Set `networkPolicy.allowExternal: false`; see [Limit who can reach the exporter](../integration/byo-prometheus-integration.en.md#limit-who-can-reach-the-exporter).
- **Keep credentials in Secrets.** Slack URLs, PagerDuty keys and the like do not go into `conf.d/`; see [Keep credentials in a Secret](../integration/notification-routing.en.md#keep-credentials-in-a-secret).
- **Pod Security.** Every chart except Vector meets `restricted`, so its namespace can enforce it. First check the other workloads in the namespace with `kubectl label --dry-run=server --overwrite ns <ns> pod-security.kubernetes.io/enforce=restricted`. Vector reads the node's logs; give it a `privileged` namespace of its own.

### When transport encryption is required

Traffic between the platform's components is HTTP. Use a service mesh's mTLS and make it mandatory (in Istio, `STRICT` PeerAuthentication; the default `PERMISSIVE` still accepts plain text). Two things to watch:

- After `STRICT`, a Prometheus outside the mesh can no longer scrape the exporter. Bring it into the mesh first.
- The charts' egress NetworkPolicy allows DNS only, so the sidecar cannot get its certificate. Add a NetworkPolicy that allows the control plane (in Istio, istiod on TCP 15012); the chart does not need to change.

TLS at the entry point is yours to set on the Ingress, such as `ingress.tls` in the tenant-api chart.

## FAQ

**How do I add a Rule Pack?** See the [Domain Expert Guide](for-domain-experts.en.md#create-a-new-rule-pack).

**May I edit the rules in a Rule Pack?** Not directly; the next update overwrites them. Use the tenant's `_routing.overrides` to change routing, and a [custom alert](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#自訂告警-_custom_alerts) or a [custom rule](../custom-rule-governance.en.md) for a new alert.

**How do I know a new tenant will not be noisy?** Look at `config-diff`, then replay history with `da-tools backtest`. When moving from an older system, use a [shadow comparison](../shadow-monitoring-sop.en.md).

**Why was a webhook domain refused?** `*.example.com` matches `webhook.internal.example.com` but not `example.com` itself; list that separately.

For configuration that has no effect or alerts that do not fire, see [Troubleshooting](../troubleshooting.en.md).
