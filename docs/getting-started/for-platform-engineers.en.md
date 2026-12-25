---
title: "Platform Engineer Quick Start Guide"
tags: [getting-started, platform-setup]
audience: [platform-engineer]
version: v2.9.0
lang: en
---
# Platform Engineer Quick Start Guide

> **Language / 語言：** **English (Current)** | [中文](./for-platform-engineers.md)

> **v2.9.0** | Audience: Platform Engineers, SREs, Infrastructure Managers
>
> Related docs: [Architecture](../architecture-and-design.md) · [Benchmarks](../architecture-and-design.md) · [GitOps Deployment](../integration/gitops-deployment.md) · [Rule Packs](../rule-packs/README.md) · [Prometheus Operator Integration](../integration/prometheus-operator-integration.en.md) · [Deployment Decision Matrix](decision-matrix.md)

> 💡 **Recommended first step: run the whole stack locally.** [`try-local/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) is a one-command docker compose (no K8s) — see the threshold-exporter → Prometheus → real-alert chain in ~1 minute before planning your K8s deployment.

## Your Onboarding Path

1. **Run the whole stack first** (big picture) → [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md).
2. **Go deeper on your core components** → [threshold-exporter QUICKSTART](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/QUICKSTART.md) · [tenant-api QUICKSTART](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/QUICKSTART.md).
3. **Go to production** → the deployment paths below + [helm/](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/helm).

## Three Things You Need to Know

**1. threshold-exporter is the core.** It reads YAML config, emits Prometheus metrics, and supports SHA-256 hot-reload. Two replicas run HA on port 8080.

**2. Rule Packs are self-contained units.** Each Rule Pack mounts via Projected Volume into Prometheus, each covering a database or service type (MariaDB, PostgreSQL, Redis, etc.). Use the `optional: true` mechanism to safely uninstall unwanted Rule Packs.

**3. Everything is config-driven.** `_defaults.yaml` controls global platform behavior, tenant YAML overrides defaults, and `_profiles.yaml` provides inheritance chains. No hardcoding, no secrets.

## Deployment Path Selection

The platform supports two deployment paths. Not sure which to choose? See the [Deployment Decision Matrix](decision-matrix.md).

| Path | Use Case | Guide |
|------|----------|-------|
| **Path A: ConfigMap** | Any Prometheus environment, non-K8s | This guide (below) |
| **Path B: Operator CRD** | kube-prometheus-stack installed | [Operator Integration Guide](../integration/prometheus-operator-integration.md) |

## Deploy to Kubernetes (Helm)

> **Prerequisites**: a K8s cluster + `helm` + `kubectl` (examples use the `monitoring` namespace).
>
> All 3 component charts default their image to `ghcr.io/vencil/<chart>:v<appVersion>` (published & pullable — the same invariant the release pipeline's digest verification [#445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/445) enforces). A plain `helm install ./helm/<chart>/` just works; add `--set image.tag=...` only to pin a specific version.

Minimal viable platform config:

```yaml
# conf.d/_defaults.yaml
defaults:
  # ⚠️ Values are NUMBERS (a quoted "80" reads as 80 too; one that is no number is refused for its key alone, #3250)
  mysql_connection_usage_percent: 80  # connection usage (% of max_connections)
  mysql_threads_running: 30  # threads_running saturation (concurrent threads, NOT host CPU%; renamed from mysql_cpu, #1231). The platform ships no default — set it per host (#3778): a healthy value depends on the CPU core count, 30 is only an example
  mysql_replication_lag: 30  # seconds — async replication lag
  # Other default thresholds... (keys MUST be names the threshold-registry knows,
  # or you get a dead series no rule pack consumes — and nothing will tell you)
```

### Deploy threshold-exporter ×2 HA

```bash
# threshold-exporter ships as a Helm chart at helm/threshold-exporter/.
# The image default resolves to ghcr.io/vencil/threshold-exporter:v<appVersion> (published & pullable).
# The chart renders no conf.d ConfigMap (ADR-207): split conf.d into immutable ConfigMap shards and
# apply them, then hand helm the values.yaml listing them; --out-dir must not be inside conf.d.
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config --namespace monitoring --custom-alert-rules configmap
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -   # no error if it exists
kubectl apply --server-side -n monitoring -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml
helm upgrade --install threshold-exporter ./helm/threshold-exporter/ \
  -n monitoring -f .build/threshold-config/values.yaml
# Verify replicas are running
kubectl get pod -n monitoring | grep threshold-exporter
```

> Re-run these three steps whenever conf.d changes: new shard names are a new pod template, so the exporter picks up the new config through a rolling restart (not an in-place hot reload); old shards are garbage-collected. Full steps, the CI form and exit codes: [GitOps deployment §3](../integration/gitops-deployment.en.md#3-configmap-assembly); migrating from an older chart's `thresholdConfig.tenants` / `defaults` values: the [migration guide's "The chart no longer renders the ConfigMap"](../migration-guide.en.md). ⚠️ The published chart 2.9.0 still renders the ConfigMap itself, and the v2.9.0 da-tools image has no `confd-split`; this flow ships with the next exporter/chart release.

> For local kind development with a `kind load`-ed local image: `make component-deploy COMP=threshold-exporter ENV=local` assembles this repo's whole dev conf.d (`components/threshold-exporter/config/conf.d`, `examples/` included; pass `CONFDIR=<another complete tree>` to deploy something else) into shards, server-side applies them, then runs `helm upgrade` with `environments/local/threshold-exporter.yaml` (pins `:dev` + `pullPolicy: Never`) plus the shard list.

> If you bring your own GitOps (Argo CD / Flux), point the Application/Kustomization at the chart path — no raw manifests required. The charts published to a registry are `oci://ghcr.io/vencil/charts/threshold-exporter` and `oci://ghcr.io/vencil/charts/tenant-api`; the others install from a repository checkout. Air-gapped environments follow [migration-toolkit-installation.md](../migration-toolkit-installation.en.md) Path C.

### Mount Rule Packs

```bash
# Deploy the monitoring stack (Prometheus + rule-pack ConfigMaps). The *.json
# files in k8s/03-monitoring/ are Grafana dashboards, NOT k8s manifests, so apply
# only *.yaml (a plain `kubectl apply -f k8s/03-monitoring/` errors on the .json files):
for f in k8s/03-monitoring/*.yaml; do kubectl apply -f "$f"; done
# Prometheus Deployment mounts the rule-pack ConfigMaps via a Projected Volume
# Confirm volume section in k8s/03-monitoring/deployment-prometheus.yaml
kubectl get configmap -n monitoring | grep prometheus-rules
```

### Deploy tenant-api + da-portal (Tenant Manager)

> What these components **are** (RBAC / PR write-back / audit) is in [§Self-Service Portal (tenant-api)](#self-service-portal-tenant-api) below.

**tenant-api** (file-based config API, commit-on-write):

```bash
# FORGE_TOKEN: a GitHub/GitLab token that can push branches and open PRs/MRs
kubectl create namespace tenant-api
# Pod Security: tenant-api's pods meet restricted; have the namespace enforce it
kubectl label namespace tenant-api pod-security.kubernetes.io/enforce=restricted
kubectl -n tenant-api create secret generic tenant-api-vcs --from-literal=token="$FORGE_TOKEN"
helm install tenant-api ./helm/tenant-api/ -n tenant-api --create-namespace \
  --set gitRepoUrl=https://github.com/your-org/your-config-repo.git \
  --set writeBack.mode=pr-github \
  --set writeBack.github.repo=your-org/your-config-repo \
  --set writeBack.token.secretName=tenant-api-vcs
```

Requires:
- **Identity**: the chart always ships an oauth2-proxy sidecar (provider github by default; there is no switch to turn it off); pre-create `oauth2-proxy-secrets` (see the chart's `secret-oauth2proxy.yaml` template). Production injects `X-Forwarded-Email` via oauth2-proxy; `--dev-bypass-auth` is local-dev only ([ADR-303](../adr/303-dev-auth-bypass.en.md); the flag is in the published image, but it panics when started inside Kubernetes and is forbidden in deployment manifests). Without `X-Forwarded-Email`, `/api/v1/me` returns 401; with an `_rbac.yaml`, anyone no rule grants read gets 403 on the data endpoints (`/me` requires an identity only and answers 200 with empty grants); a caller with only single-tenant or prefix grants (such as `["db-a-*"]`) gets in and its lists show only its own tenants ([#2520](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2520); such callers used to get 403). Saved views are still only for callers whose rules list `tenants: ["*"]` with no `org-scope` ([#3160](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3160)).
- **conf.d source**: `gitRepoUrl` points at a git repo holding conf.d (an init container clones it); leave empty for an empty conf.d. `_rbac.yaml` is mounted at `/etc/rbac` from a ConfigMap. The repo must not rely on a git filter / diff / merge driver (git-lfs and git-crypt both do): tenant-api refuses to start while the git config it runs under names one, and refuses writes and previews when one appears later; the repo's hooks still run ([#3175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3175); see [tenant-api hardening §3.11](../api/tenant-api-hardening.en.md)).
- **Pod Security**: except Vector, every chart's pods meet the Kubernetes Pod Security Standards `restricted` profile, judged in CI by the upstream admission code ([#1018](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1018)), so their namespaces can enforce `restricted`. Before enforcing, check the other workloads in the same namespace with `kubectl label --dry-run=server --overwrite ns <ns> pod-security.kubernetes.io/enforce=restricted` (node-exporter, for example, needs hostNetwork/hostPath and would be rejected). Exceptions: Vector (reads node logs as root; its `Chart.yaml` declares `privileged`) goes in a namespace of its own that enforces `privileged`. Add `pod-security.kubernetes.io/enforce-version=v1.<your cluster minor>` so a cluster upgrade does not tighten the rules under you.
- **Write-back (required)**: `writeBack.mode` has no default; the chart does not render until it is set ([#2855](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2855)). `pr-github` / `pr-gitlab` open one PR/MR per write; after merge your GitOps pipeline builds the ConfigMap shards the exporter reads ([ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md); [ADR-301](../adr/301-tenant-api-writes-tenant-config-back-to-git.en.md)). They need `gitRepoUrl` and a Secret holding the forge token (`writeBack.token.secretName`), which authenticates both clone and push; the token never appears in a URL or ConfigMap. `direct` keeps writes in the pod's own `/conf.d` only: never pushed, never delivered to the exporter, and lost on restart with the default emptyDir `confDir` — for a trial install only, and it also needs `writeBack.directAcknowledgeNotDelivered=true`. The single-writer invariant needs `replicaCount=1`.
- **Backing up and restoring the state store**: groups, saved views, federation settings and the AccountID registry live in the `tenant-api-state` ConfigMap ([ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.en.md)); `kubectl -n tenant-api get configmap tenant-api-state -o yaml > backup.yaml` is a complete snapshot. ⛔ **Do not put a backup back with `kubectl apply`**: an AccountID allocated after the backup would be handed to the next tenant again (a cross-tenant log leak). Restore only through `tenant-api state restore`, which merges the registry and never overwrites it ([#2884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2884); usage in the [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md#state-store-的備份與還原)).
- **Generator container (required)**: the pod always has a da-tools container running `da-tools generator-service` ([ADR-203 §3](../adr/203-conf-d-is-parsed-once.en.md)). It reads the same conf.d repository read-only; before committing any write that changes conf.d, tenant-api asks it, over a Unix socket only the two mount, whether the whole conf.d passes `generate-routes --validate --strict` with the write applied, and writes only on a pass ([#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903); responses in [tenant-api hardening §3.9](../api/tenant-api-hardening.en.md)). It needs a git repository (`gitRepoUrl`, or an existing repository in a `confDir.type=pvc` volume — for a repository already on a node, put it on a PV and name the PVC bound to it in `confDir.pvc.existingClaim`), or the chart does not render; its resource request equals its limit (512Mi / 1 CPU by default). The deployment policy file (`allowed_domains`) lives in a ConfigMap you manage, named with `generator.policy.existingConfigMap` / `generator.policy.key`; the chart ships no policy content. The same file is mounted into tenant-api, which checks the generator judged with it. While the container or the policy file is unavailable, writes answer 503 and reads keep working (`tenant_api_policy_available` is 0, alert `TenantApiPolicyUnavailable`). ⚠️ The chart's default `tools/v2.9.0` image has no such subcommand: point `generator.image` at a da-tools image that has it (the default is raised with the next tools release), or the container crash-loops and keeps tenant-api out of Ready. When `generator.image.digest` is set, the digest is what runs: changing only the tag changes nothing — update or clear the digest too, and make both name an image that ships `generator-service`.

**Tenant Manager UI**: already in the tenant-api pod. The chart's portal container runs the da-portal image behind the same oauth2-proxy, which sends `/api/` to tenant-api and everything else to the portal ([ADR-305 §5](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)); there is no second chart to install — enable tenant-api's Ingress to reach it from a browser.

`helm/da-portal` is now a static-only deployment (no login, forwards nothing) for environments that only need the offline tools: `helm install da-portal ./helm/da-portal/ -n monitoring`.

> For a one-command local trial (no oauth2-proxy / git repo; dev-bypass + tenant-api built from source) see [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md).

## Common Operations

### Managing Global Defaults

```yaml
# conf.d/_defaults.yaml
defaults:
  # ⚠️ Values are NUMBERS (or "disable") — one that does not read as a number
  #    (e.g. abc) gets no default row for its key, and da-guard reports
  #    root_default_refused; a mapping or a list drops the WHOLE file and
  #    every default in it (#3250).
  mysql_connection_usage_percent: 80
  container_cpu: 70
  container_memory: 80
  # A complete dimensional key (metric{label="v"}) may go here too; it is served once top-level dimensions: declares its labels (see migration-guide)
  # Omit a rule-pack key -> the platform's value built into the readers (a key with no platform value is served once a tenant sets it; #3924).
  # A number = every tenant uses it; <key>: "disable" = the family off for the whole tree;
  # <key>_critical: 95 = every tenant's critical default (served while the base has a value; a tenant overrides it)

# ↓ top-level key, a sibling of `defaults:` — NOT nested under it
_routing_defaults:
  group_wait: "30s"
  group_interval: "5m"
  repeat_interval: "12h"
```

Validate defaults syntax:

```bash
python3 scripts/tools/ops/validate_config.py --config-dir conf.d/
```

> Running `validate_config.py` directly needs da-guard: run `make da-guard-build` and set `DA_GUARD_BINARY=.build/da-guard` first (the da-tools image ships it); see [validate-config's prerequisite](../cli-reference.en.md#validate-config).

### Managing Rule Packs

List mounted Rule Packs:

```bash
kubectl get configmap -n monitoring | grep prometheus-rules
# Possible output: prometheus-rules-mariadb, prometheus-rules-postgresql, prometheus-rules-redis...
```

Remove unwanted Rule Pack (edit Prometheus Deployment):

```bash
kubectl edit deployment prometheus -n monitoring
# Remove corresponding configMapRef from volumes.projected.sources
# Or set Projected Volume optional: true for safe uninstallation
```

### Setting Up Platform Enforced Routing (_routing_enforced)

Enable dual-channel notifications (NOC + Tenant):

```yaml
# conf.d/_defaults.yaml — _routing_enforced is a TOP-LEVEL key, not under defaults:
_routing_enforced:
  enabled: true                 # ⚠️ omitted = false; the whole block is silently ignored
  receiver:
    type: "slack"
    api_url: {secret: {shared: noc-slack, key: api-url}}  # shared Secret: the alias is listed in the deployment policy's shared_secrets
    channel: "#noc-alerts"
  # ⚠️ match MUST be a list of matcher strings. Omitting it yields a route with
  #    NO matchers, and with the hardcoded continue: true that double-sends every
  #    alert from every tenant to this receiver (a match-all firehose). Written
  #    as a map (or a single string), the generator renders no such route and
  #    `--validate` exits 1 (#2989).
  match:
    - 'severity="critical"'
  group_wait: "10s"
  repeat_interval: "2h"
```

NOC receives notifications using `platform_summary` annotation, focused on capacity planning and escalation decisions. Tenants still receive their own `summary` unaffected.

### Setting Up Routing Defaults (_routing_defaults)

```yaml
# conf.d/_defaults.yaml — _routing_defaults is a TOP-LEVEL key, not under defaults:
_routing_defaults:
  receiver:
    type: "slack"
    api_url: {secret: {key: slack-api-url}}
    channel: "#{{tenant}}-team"
  group_wait: "30s"
  repeat_interval: "4h"
```

The `{{tenant}}` placeholder expands to each tenant's name. Tenant YAML's `_routing` can override this default.

⚠️ Do not write `_routing` under `defaults:` in the root `_defaults.yaml`: the route generator does not read it there, and the exporter, unable to decode it, drops the whole `defaults:` block (every platform threshold). The `root_defaults` row of `da-tools validate-config` rejects that shape (#2291).

### Configuring Tenant Profiles

```yaml
# conf.d/_profiles.yaml
profiles:
  standard-db:
    mysql_connection_usage_percent: "80"
    mysql_threads_running: "30"
    container_memory: "85"
  high-load-db:
    mysql_connection_usage_percent: "60"     # Stricter
    mysql_threads_running: "45" # looser on purpose: threads_running is a saturation signal — a high-load DB's normal concurrency is higher
    container_memory: "80"
```

Tenants inherit via `_profile`:

```yaml
# conf.d/my-tenant.yaml
tenants:
  my-tenant:
    _profile: "standard-db"
    mysql_connection_usage_percent: "70"     # Overrides profile value
```

### Configuring Routing Profiles & Domain Policies (v2.1.0 ADR-104)

When multiple tenants share the same routing configuration, create `_routing_profiles.yaml` to define named routing profiles:

```yaml
# conf.d/_routing_profiles.yaml
routing_profiles:
  team-sre-apac:
    receiver:
      type: slack
      api_url: {secret: {key: slack-api-url}}
    group_wait: 30s
    repeat_interval: 4h
  team-dba-global:
    receiver:
      type: pagerduty
      service_key: {secret: {key: pagerduty-service-key}}
    repeat_interval: 1h
```

Tenants reference profiles via `_routing_profile`. Four-layer merge order: `_routing_defaults` → profile → tenant `_routing` → `_routing_enforced`.

**Domain Policies** define business-domain compliance constraints in `_domain_policy.yaml` (e.g., finance domain forbids Slack):

```yaml
# conf.d/_domain_policy.yaml
domain_policies:
  finance:
    tenants: [db-finance, db-audit]
    constraints:
      forbidden_receiver_types: [slack, webhook]
      max_repeat_interval: 1h
```

Validate: `da-tools generate-routes --config-dir conf.d/ --validate` (covers `_routing_profile` references + domain policy constraints. Domain-policy violations are WARN by default — add `--strict` to escalate them to ERROR with a non-zero exit code. A reference to an unknown routing profile stays a non-blocking WARN with or without `--strict`. CI's validate-config job runs `--validate --strict`, making domain-policy violations blocking. ⚠️ `--strict` landed **after** v2.9.0 and **the shipped image rejects it on both subcommands**: `generate-routes --validate --strict` and `validate-config --strict` both measured `rc=2`, `unrecognized arguments: --strict`, zero bytes on stdout. Until the image is refreshed this paragraph describes the source running in CI, not what you can run locally). Debug: `da-tools explain-route --config-dir conf.d/ --tenant <tenant-id>`. JSON Schema available in `docs/schemas/` for VS Code validation.

### Setting Up Webhook Domain Allowlist

Restrict webhook receiver target domains. `--policy` takes **a path to a policy YAML**, not a domain:

```yaml
# policy.yaml
allowed_domains:
  - "*.example.com"
  - "hooks.slack.com"
```

```bash
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ \
  --policy policy.yaml \
  --validate
```

Entries under `allowed_domains` are fnmatch patterns and support wildcards. ⚠️ An empty list (or omitting `--policy`) means no restriction — **production environments should always configure an allowlist** to prevent tenants from routing alerts to unauthorized external endpoints.

⛔ **The command in this section was wrong before v2.9.0**: it passed domains as the value of `--policy`, which takes a path. The old form is read as "that file does not exist", and before #1556 the tool exited **0** on that silently — the allowlist never ran, while the output still said `OK: all configs valid`. Since the fix, the same form exits **2**. ⛔ Do not go green by dropping `--policy`; that switches the check off.

## Validation Tools

### One-Stop Configuration Validation

```bash
python3 scripts/tools/ops/validate_config.py \
  --config-dir conf.d/
```

> Running `validate_config.py` directly needs da-guard: run `make da-guard-build` and set `DA_GUARD_BINARY=.build/da-guard` first (the da-tools image ships it); see [validate-config's prerequisite](../cli-reference.en.md#validate-config).

Schema validation runs by default, no flag needed; some checks only appear with a flag (for example `--policy`, `--rule-packs`, `--version-check`). For what each row checks and which need a flag, see [CLI reference validate-config](../cli-reference.en.md#validate-config).

### Alert Quality Scoring (v2.1.0)

```bash
# Scan all tenants for alert quality (Noise / Stale / Latency)
da-tools alert-quality --prometheus http://localhost:9090

# CI gate: exit 1 if score below 60
da-tools alert-quality --prometheus http://localhost:9090 --ci --min-score 60
```

### Policy-as-Code Validation (v2.1.0)

```bash
# Evaluate all tenants against _policies DSL in _defaults.yaml
da-tools evaluate-policy --config-dir conf.d/

# CI gate: exit 1 on error violations
da-tools evaluate-policy --config-dir conf.d/ --ci
```

### Cardinality Forecasting (v2.1.0)

```bash
# Predict per-tenant cardinality growth trend and days-to-limit
da-tools cardinality-forecast --prometheus http://localhost:9090

# CI gate: exit 1 on critical risk
da-tools cardinality-forecast --prometheus http://localhost:9090 --ci
```

### Configuration Difference Analysis

```bash
python3 scripts/tools/ops/config_diff.py \
  --old-dir conf.d.baseline \
  --new-dir conf.d/ \
  --format json
```

Output: added tenants, removed tenants, changed defaults, changed profiles. Use for GitOps PR review.

### Version Consistency Check

```bash
make version-check
python3 scripts/tools/dx/bump_docs.py --check
```

Ensure versions in the README, doc front matter and `mkdocs.yml` are synchronized; the platform version's source of truth is `extra.platform_version` in `mkdocs.yml`.

## Performance Monitoring

### Run Benchmarks

`--under-load` deploys synthetic tenants into the cluster. Before running it: set `CONFDIR` to the conf.d tree the cluster's Deployment serves now (the default is the repo's development tree; if they differ, the inject step refuses and changes nothing in the cluster), have `helm` and `kubectl` on PATH, and build `da-guard` (`make benchmark` points at `.build/da-guard`; run `make da-guard-build` if it is missing).

```bash
make benchmark ARGS="--under-load --routing-bench --alertmanager-bench --reload-bench --json"
```

Output metrics:
- Idle memory footprint
- Scaling curve (QPS vs memory/latency)
- Routing throughput
- Alertmanager response time
- ConfigMap reload latency

Results saved as JSON for CI comparison.

### Platform Rule Pack Self-Monitoring

The platform itself provides Rule Pack alerts (e.g., exporter offline, Alertmanager delay > 1m):

```bash
kubectl get alerts -n monitoring | grep platform
```

## Production Security Hardening

### Lifecycle Endpoint Protection

Prometheus's `--web.enable-lifecycle` exposes `/-/reload` and `/-/quit` **without any authentication** — anyone who can reach the port can shut Prometheus down via `POST /-/quit`. Alertmanager is different on both counts: it has no such flag, its `/-/reload` is always on and cannot be disabled, and it has **no `/-/quit` at all** (v0.33.1 returns 404). So on Alertmanager the exposure is repeated reloads, not remote shutdown.

Recommended approach:

```yaml
# NetworkPolicy: keep other pods off the lifecycle endpoints. (An in-pod sidecar
# reaches them over loopback and is unaffected — NetworkPolicy is pod-to-pod.)
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: prometheus-lifecycle-restrict
  namespace: monitoring
spec:
  podSelector:
    matchLabels:
      app: prometheus
  ingress:
    - from:
        - podSelector:
            matchLabels:
              app: prometheus  # sidecar within same pod
      ports:
        - port: 9090
```

Alternatively, deploy an auth proxy (e.g., oauth2-proxy) to protect `/-/` paths.

### Grafana Default Password

This project's `deployment-grafana.yaml` uses `admin:admin` as initial password, **for development environments only**. Before production deployment, you **must** set a strong password via K8s Secret, and consider integrating auth proxy or SSO.

### Webhook Domain Allowlist

An empty `allowed_domains:` list in the policy YAML that `generate_alertmanager_routes.py --policy <policy.yaml>` points at (or omitting `--policy`) means no restriction. **Production environments should always configure an allowlist** to prevent tenants from routing alert notifications to unauthorized external endpoints.

### Port-forward Security

Local `kubectl port-forward` binds to `127.0.0.1` (localhost only) by default. **Never use `--address 0.0.0.0`** — this exposes Prometheus/Alertmanager/Grafana to all network interfaces, allowing anyone with network access to the machine to reach these services directly.

### Secrets Management — Migrating from ConfigMap to K8s Secret

Sensitive information in Alertmanager receiver configs (Slack tokens, webhook URLs, PagerDuty service keys, etc.) should not be stored in plaintext within ConfigMaps. `kubectl get configmap -o yaml` reveals all contents, while K8s Secrets provide at least base64 encoding and support fine-grained RBAC access control.

**Basic approach — K8s Secret + secretKeyRef:**

```bash
# 1. Create Secret (one-time, or managed by CI)
kubectl create secret generic alertmanager-secrets \
  --from-literal=slack-api-url='https://hooks.slack.com/services/T.../B.../xxx' \
  --from-literal=pagerduty-key='your-service-key' \
  -n monitoring
```

```yaml
# 2. Reference in Alertmanager Deployment
env:
  - name: SLACK_API_URL
    valueFrom:
      secretKeyRef:
        name: alertmanager-secrets
        key: slack-api-url
  - name: PAGERDUTY_KEY
    valueFrom:
      secretKeyRef:
        name: alertmanager-secrets
        key: pagerduty-key
```

In receiver configs generated by `generate_alertmanager_routes.py`, use `<secret>` or environment variable references instead of plaintext values.

**Advanced approach — External Secrets Operator + HashiCorp Vault:**

For production environments requiring centralized secrets management, automatic rotation, and audit logs, integrate External Secrets Operator (ESO):

```bash
# 1. Install External Secrets Operator
helm repo add external-secrets https://charts.external-secrets.io
helm install external-secrets external-secrets/external-secrets -n external-secrets --create-namespace
```

```yaml {.k8s}
# 2. Configure SecretStore (connect to Vault)
apiVersion: external-secrets.io/v1beta1
kind: SecretStore
metadata:
  name: vault-backend
  namespace: monitoring
spec:
  provider:
    vault:
      server: "https://vault.internal:8200"
      path: "secret"
      version: "v2"
      auth:
        kubernetes:
          mountPath: "kubernetes"
          role: "alertmanager"
          serviceAccountRef:
            name: alertmanager
---
# 3. Define ExternalSecret (auto-sync Vault → K8s Secret)
apiVersion: external-secrets.io/v1beta1
kind: ExternalSecret
metadata:
  name: alertmanager-secrets
  namespace: monitoring
spec:
  refreshInterval: 1h          # Sync hourly, supports automatic rotation
  secretStoreRef:
    name: vault-backend
    kind: SecretStore
  target:
    name: alertmanager-secrets  # Generated K8s Secret name
    creationPolicy: Owner
  data:
    - secretKey: slack-api-url
      remoteRef:
        key: dynamic-alerting/alertmanager
        property: slack-api-url
    - secretKey: pagerduty-key
      remoteRef:
        key: dynamic-alerting/alertmanager
        property: pagerduty-key
```

Vault-side configuration:

```bash
# Enable KV v2 engine
vault secrets enable -path=secret kv-v2

# Write secrets
vault kv put secret/dynamic-alerting/alertmanager \
  slack-api-url="https://hooks.slack.com/services/T.../B.../xxx" \
  pagerduty-key="your-service-key"

# Create policy (least privilege)
vault policy write alertmanager - <<EOF
path "secret/data/dynamic-alerting/alertmanager" {
  capabilities = ["read"]
}
EOF

# Bind K8s ServiceAccount
vault write auth/kubernetes/role/alertmanager \
  bound_service_account_names=alertmanager \
  bound_service_account_namespaces=monitoring \
  policies=alertmanager \
  ttl=1h
```

Benefits of this architecture: secrets never enter Git, automatic rotation via `refreshInterval`, Vault provides full audit logs, RBAC precisely controls who can access which secrets.

### TLS Encrypted Communication Guide

threshold-exporter speaks HTTP only; it has no TLS flags. Its endpoints need no authentication: `/metrics` and `/api/v1/config` list tenant names and thresholds, and `/api/v1/tenants/simulate` takes POSTed trial runs. To protect it:

- **Restrict the source inside the cluster**: the chart's NetworkPolicy restricts the port but not the source by default; set `networkPolicy.allowExternal: false` and fill in your scraper's namespace and pod labels to admit only your Prometheus (see the NetworkPolicy note in step 2 of the [BYO Prometheus integration guide](../integration/byo-prometheus-integration.en.md)).
- **Your organization requires encryption in transit**: use a service mesh's mTLS and make it mandatory (in Istio, PeerAuthentication STRICT). Connections between platform components are all HTTP, and the mesh covers them all at once; TLS at the outside entry point is yours to configure on the Ingress (for example the tenant-api chart's `ingress.tls`, empty by default). Watch for:
  - Istio's default PERMISSIVE mode accepts both plaintext and mTLS, so a client outside the mesh can still scrape the exporter in plaintext; under STRICT such a client (for example a Prometheus outside the mesh) cannot connect until it joins the mesh.
  - The chart's egress NetworkPolicy allows only DNS, and it also applies to a sidecar in the same pod. With a sidecar mesh, add a second egress NetworkPolicy that allows the control plane (in Istio, istiod on TCP 15012), or the sidecar gets no certificate and the pod never becomes ready. NetworkPolicies are additive, so one extra policy is enough; the chart needs no change.

**Alertmanager webhook client TLS:**

```yaml
# Add TLS to webhook_configs in alertmanager.yml
receivers:
  - name: "secure-webhook"
    webhook_configs:
      - url: "https://internal-webhook.example.com/alert"
        http_config:
          tls_config:
            ca_file: /etc/alertmanager/tls/ca.crt
```

This belongs in the platform's own base Alertmanager config. A receiver written in conf.d cannot carry `ca_file` or any other `*_file` / `*_ref` key: the route generator refuses it ([#3257](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3257)).

### Config Reload Endpoint Security

Prometheus's `/-/reload` and Alertmanager's `/-/reload` are HTTP POST endpoints for triggering configuration reload. This project runs a `config-reloader` sidecar on **both** sides to call those endpoints automatically: the Alertmanager one watches the routing config (#1243), the Prometheus one watches the Rule Pack directory `/etc/prometheus/rules` (added in #1246). The Prometheus side does **not** cover `prometheus.yml` — it is mounted with `subPath`, K8s does not propagate ConfigMap updates into a subPath mount, so changing it still requires a pod restart.

**Security implications:** These endpoints require no authentication. If an attacker can reach the Prometheus/Alertmanager port, they can repeatedly trigger reloads causing performance impact; on Prometheus with `--web.enable-lifecycle` they can also shut the service down via `/-/quit` (Alertmanager has no such endpoint).

**Production recommendation:** Use the NetworkPolicy from the "Lifecycle Endpoint Protection" section above to restrict access. Ensure Prometheus and Alertmanager use ClusterIP Services (not NodePort/LoadBalancer), reachable only within the cluster.

## Self-Service Portal (tenant-api)

> **How to deploy** it is in [§Deploy tenant-api + da-portal](#deploy-tenant-api--da-portal-tenant-manager) above.

The platform provides a Web UI (tenant-manager) for Domain Experts to self-manage part of the tenant configuration: custom alerts are edited in the UI, and for maintenance / silent mode the UI generates YAML fragments to paste into the tenant file; thresholds and routing are still edited in YAML (or written by automation through tenant-api).

- **tenant-api**: Go HTTP server with oauth2-proxy authentication, commit-on-write preserving full Git audit trail
- **RBAC**: `_rbac.yaml` controls which teams can manage which tenants
- **Group Management**: custom groups (kept in tenant-api's state store, not in conf.d) + batch operations
- **PR Mode**: High-security environments enable it with the Helm value `writeBack.mode: pr-github` or `pr-gitlab` (the tenant-api `--write-mode` flag / `TA_WRITE_MODE` env var; not a conf.d setting) — UI operations create GitHub PR / GitLab MR, requiring reviewer approval before taking effect

See [ADR-301](../adr/301-tenant-api-writes-tenant-config-back-to-git.en.md) (the two modes of writing back to Git).

## FAQ

**Q: How do I add a new Rule Pack?**
A: Create a new YAML file in `rule-packs/` directory and mount the corresponding ConfigMap in Prometheus's Projected Volume config. See the Rule Pack README for templates.

**Q: How do I force NOC to receive all notifications?**
A: Set `_routing_enforced` in `_defaults.yaml`. Notifications go to the NOC channel and each tenant's receiver independently.

**Q: Why does the webhook allowlist reject my domain?**
A: Check whether your webhook URL matches an fnmatch pattern under `allowed_domains:` in the policy YAML that `--policy` points at. `*` also matches dots, so `*.example.com` does match `webhook.internal.example.com`; but it does not match `example.com` itself (which needs its own entry), nor a trailing-dot `a.example.com.`. A receiver that does not match gets a WARN and is skipped; only `--validate` exits 1.

**Q: How do I validate that a new tenant's config won't cause alert noise?**
A: First use `validate_config.py` to check syntax and schema, then `config_diff.py` to see blast radius, finally test in a shadow monitoring environment (see shadow-monitoring-sop.md).

**Q: What is Rule Pack optional: true?**
A: A Kubernetes Projected Volume feature. With `optional: true`, if the ConfigMap doesn't exist, Prometheus still starts (volume mount is empty). Use for safe Rule Pack uninstallation. The required liveness, operational and platform packs are deliberately not `optional`: without them Prometheus does not start, instead of silently losing Silent Mode and the exporter liveness alerts.

**Q: Do I need to customize rules within a Rule Pack?**
A: Don't modify Rule Packs directly. Use `_routing.overrides[]` in tenant YAML to override routing for single rules, or add custom rules via custom rule governance (lint_custom_rules.py).

> 💡 **Interactive Tools** — Validate configs with [Config Lint](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-lint.jsx). Compare config changes with [Config Diff](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-diff.jsx). View Rule Pack dependencies with [Dependency Graph](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/dependency-graph.jsx). Not sure what to do next? The [Getting Started wizard](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx) asks your role and goal and keeps your progress. See all tools at [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/). For enterprise intranet deployment, use the `da-portal` Docker image: `docker run -p 8080:80 ghcr.io/vencil/da-portal` ([deployment guide](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/README.md)).

## Related Resources

| Resource | Relevance |
|----------|-----------|
| ["Platform Engineer Quick Start Guide"](for-platform-engineers.en.md) | ⭐⭐⭐ |
| ["Domain Expert (DBA) Quick Start Guide"](for-domain-experts.en.md) | ⭐⭐ |
| ["Tenant Quick Start Guide"](for-tenants.en.md) | ⭐⭐ |
| ["Migration Guide — From Traditional Monitoring to Dynamic Alerting Platform"](../migration-guide.en.md) | ⭐⭐ |
