---
title: "Version-Aware Thresholds — A Usage Guide"
tags: [scenarios, version-aware, threshold, rolling-upgrade, kubernetes, lifecycle]
audience: [tenant-admins, platform-engineers, sre]
version: v2.9.0
lang: en
---

# Version-Aware Thresholds — A Usage Guide

> **What this is about**: during a rolling app upgrade old and new versions run side by side, but you want a **tighter threshold for v2** while v1 keeps its baseline, and the cutover should happen automatically once the rollout completes. This guide shows tenants how to declare it and platform operators how to make sure it actually works.
>
> Design decisions and trade-offs live in [ADR-102](../adr/102-version-aware-thresholds-via-a-version-label.en.md).

## Who is this guide for?

| You are | Read |
|---|---|
| **Tenant / app team** (want a version-specific threshold) | §1–§5: declaration syntax, rolling behavior, dynamic fallback, ⛔ scope, checking it takes effect |
| **Platform operator / SRE** (got a `VersionAwareThresholdInert` alert, or making the feature work) | [§For Platform Operators](#for-platform-operators-ksm-allowlist-remediation): KSM allowlist remediation |

---

## 1. Declare a version-specific threshold (tenant)

Wherever you **already manage thresholds** (*Add version threshold* in da-portal's Tenant Manager threshold editor / `PUT /api/v1/tenants/{id}` / GitOps, ultimately landing in `conf.d/<tenant>.yaml`), add a threshold key with the **dimensional `version` label** syntax — same as any existing threshold, just with `{version="..."}` on the key. Below: v1 stays at 80, v2 tightens to 60:

```yaml
tenants:
  db-a:
    container_cpu{version="v1"}: "80"
    container_cpu{version="v2"}: "60"      # new version tightened
    container_memory{version="v2"}: "50:critical"   # value:severity also supported
```

- When written through the tenant-api, an invalid `version` (uppercase, regex, empty, the reserved literal `default`), or one on a metric the platform has not declared a `version` dimension for, is **rejected at write time with an error** — not silently discovered later.
- When you no longer need it, remove the key **you wrote** instead of writing `disable`: `disable` does not stop the alert for a version threshold, that version then compares with the threshold for every version. Once removed, a threshold the platform sets for the same version applies again; `disable` is for that case, when you want the threshold for every version instead.
- Charset: `^[a-z0-9][a-z0-9._-]*$` (aligned with real `app.kubernetes.io/version` values).
- **How to know it works**: when a v2 pod breaches, the alert carries the `version="v2"` label you declared, so on-call sees the version at a glance. ⚠ This requires the platform to have configured KSM correctly (see §4 and the platform section) — otherwise the threshold is silently inert.

## 2. What happens during a rolling upgrade (emergent cutover)

The cutover is not a button you press — it is **emergent**: once a pod rolls to v2, its metric automatically carries `version="v2"` and joins the v2 threshold. During the rollout v1 and v2 pods coexist and **each is compared against its own version's threshold** — v1 pods vs 80, v2 pods vs 60, no interference. Once the rollout finishes the v1 pods are gone and the v1 threshold simply stops firing. You do not have to edit config at the moment of the deploy.

## 3. Dynamic fallback (a version with no declared threshold)

If a running version (say v3) has **no** version-specific threshold declared, it **automatically falls back to the unversioned / `version="default"` threshold** — there is no "new version is live but nobody is watching" silent gap. The alert also **preserves the metric's real version** (`version="v3"`), so on-call sees at a glance which version is in trouble.

## 4. ⛔ Scope (Phase 1 Pilot — read this first)

Which metrics accept a `version` label is declared by the platform under `dimensions:` in the root `_defaults.yaml` (the list is generated from the threshold registry, and a test checks the rule packs really group by `version`). As shipped, **only two do**:

- ✅ `container_cpu`, `container_memory`
- ❌ any other metric with `{version="..."}` is **not served**. Most (`redis_*`, `pg_*`, `mysql_*`, …) have rules that do not group by `version`, so the value would never apply per version; `container_cpu_throttle`'s rules do group and match by `version`, but it declares no `version` dimension, so it serves no version rows either and always takes the `version="default"` threshold. The shared verdict reads it as `unread` (`dimension_undeclared`; `no_row` when the metric is misspelt or the platform does not declare it), and the tenant-api refuses the write — except a key written `disable`, reported `disable_noop` (a warning), and a key a Policy-as-Code rule names, which reads `read`; neither is served either.

> **Silent-inert risk (you must know this)**: version-awareness relies on kube-state-metrics exposing the pod's version label. **If the platform's KSM has no allowlist at all, or has one that leaves out the version label, the version thresholds you declare silently do nothing** (every pod is treated as `default`; plain thresholds work as usual). In both cases **nothing notifies you, the tenant** (check it yourself with the endpoint in §5). So:
>
> 1. Before adopting version thresholds for the first time, **confirm with the platform team that KSM is configured** (see the platform section below).
> 2. The platform side has a runtime safety net — the `VersionAwareThresholdInert` alert notifies the platform team on misconfiguration. It reads the container CPU version thresholds only: with a version threshold set for memory alone, a misconfiguration raises no such alert.

## 5. How a tenant checks whether its version thresholds take effect

`GET /api/v1/tenants/{id}/versions` (read permission on the tenant is enough; the deployment must set a Prometheus address: `tenantApi.prometheusUrl` in the tenant-api chart, i.e. `--federation-prometheus-url`; otherwise 503; a NetworkPolicy in front of Prometheus must also admit tenant-api's namespace) answers three things: which of your version thresholds are actually served, which versions your pods run right now, and whether the version data exists at all. It returns version strings and a reason code only, never samples. The Tenant Manager's threshold editor shows the result once you have a version threshold or are adding one; without the address it can only say "unknown", and a misspelt version is not reported.

```json
{
  "metrics":  ["container_cpu"],
  "declared": ["v2", "v3"],
  "observed": ["v1", "v2"],
  "orphaned": ["v3"],
  "missing":  ["v1"],
  "version_data": "present",
  "truncated": false
}
```

- `declared`: the versions of the version thresholds the exporter **actually serves** (read from Prometheus's `user_threshold`, not by re-reading conf.d). A key written in your config but absent here does not take effect; `not_served` of `GET /api/v1/tenants/{id}/effective` says why.
- `observed`: the versions your pods carry right now, taken from the series the version-aware alert itself compares; pods without a version label are left out (they use the default threshold).
- `orphaned`: versions with a threshold but no running pod (usually an old threshold left after an upgrade). `missing`: running versions without a threshold of their own (they fall back to default, which may be what you want; always empty when you declare no version threshold at all).
- `version_data` decides whether those two can be read. `orphaned` / `missing` are computed only for `present`; otherwise both are `[]` — do not read that as "no orphans":

| `version_data` | Meaning | What to do |
|---|---|---|
| `present` | at least one pod carries a version label | read `orphaned` / `missing` |
| `no_pods` | no pod series for this tenant right now | check the workload runs and its namespace matches |
| `pod_labels_absent` | pods run, but kube-state-metrics sends no pod labels (allowlist off) | ask the platform team, see the platform section below; **none** of your version thresholds apply, and the CPU and memory alerts use the threshold without a version |
| `pods_unversioned` | pod labels arrive, but no pod carries `app.kubernetes.io/version` (or the allowlist leaves that label out) | add `app.kubernetes.io/version` to the pod template; if it stays, ask the platform to check the allowlist |
| `prometheus_unavailable` | a Prometheus query failed | retry later; every list is then empty and means nothing |

---

## For Platform Operators: KSM Allowlist Remediation

> **This section is for platform operators / SRE.** If a `VersionAwareThresholdInert` alert sent you here: **this is not a tenant YAML mistake — kube-state-metrics is not exposing the pod version label**, so version-aware thresholds are silently inert in the cluster that kube-state-metrics serves (with a single cluster, that is the whole platform). Remediation below. The heading is kept English + stable because the alert's `runbook_url` deep-links to this anchor (do not rename).
>
> **With several clusters**: each cluster has its own kube-state-metrics. On a Prometheus that holds every cluster's data, this alert fires once for each cluster where a tenant that set a version threshold has pods and there is no pod-label data at all, and the alert's `da_cluster` and annotations say which cluster's KSM to fix; another cluster being configured does not keep it quiet, and a cluster that runs only other tenants does not fire ([ADR-401](../adr/401-multi-cluster-deployment.en.md), "One tenant in several clusters").
>
> **One case where it stays silent**: no tenant that set a version threshold has any pod (no `kube_pod_info` series; every phase counts, so a Pending pod or a finished one not yet deleted is a pod). Even if other tenants have pods and KSM exposes no pod labels, the alert does not fire (it used to); it fires once that tenant's first pod appears.

### Root cause

ADR-102 §2's version injection reads `kube_pod_labels{label_app_kubernetes_io_version="..."}`. But **kube-state-metrics exposes no pod labels by default** (`kube_pod_labels` emits no series at all); they appear only with `--metric-labels-allowlist`. Proven on a real cluster: default KSM → zero version labels. The rules then take the pods from `kube_pod_info`, which KSM always sends, and treat every one as having no version (`default`): the CPU and memory alerts still compare against the threshold without a version, and only the version thresholds do not apply.

### Remediation (k8s)

Check and fix the KSM deployment args:

```bash
# 1. See whether KSM currently has the allowlist
kubectl -n monitoring get deploy kube-state-metrics -o jsonpath='{.spec.template.spec.containers[0].args}'

# 2. If app.kubernetes.io/version is missing, add it (this repo's deployment ships it).
#    args must include:
#    --metric-labels-allowlist=pods=[app.kubernetes.io/version]

# 3. Verify the fix (you should see label_app_kubernetes_io_version="vN")
kubectl -n monitoring port-forward svc/kube-state-metrics 8080:8080 &
curl -s localhost:8080/metrics | grep -E 'kube_pod_labels\{.*label_app_kubernetes_io_version'
```

This repo's `k8s/03-monitoring/deployment-kube-state-metrics.yaml` already ships the arg, and a static lint `check_ksm_version_allowlist.py` catches the misconfiguration in CI. A reproducible real-cluster verification script lives at `tests/manual/rulepack-e2e/run.sh` in the repo.

### Known boundary

`VersionAwareThresholdInert` catches "KSM exposes no pod labels at all". If the allowlist is set but **contains only a different label** (no `app.kubernetes.io/version`), the runtime sentinel will not fire. The repo's static lint `check_ksm_version_allowlist.py` checks only the manifests under this repo's `k8s/`; nothing guards a KSM you deploy yourself (the one kube-prometheus-stack ships, say). After deploying, query `count(kube_pod_labels{label_app_kubernetes_io_version!=""})` in Prometheus: if the KSM target is up, `kube_pod_labels` returns series, your pods do carry that label, and this query still returns nothing, the allowlist does not include it.
