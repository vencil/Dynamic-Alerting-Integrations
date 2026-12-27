---
title: "Set different thresholds per version"
tags: [integration, version-aware, threshold, rolling-upgrade, kubernetes]
audience: [tenant, platform-engineer, sre]
version: v2.9.0
lang: en
---

# Set different thresholds per version

> **Language / 語言：** [中文](./version-aware-thresholds.md) | **English (Current)**

During a rolling upgrade, old and new versions run side by side. You can give v2 a stricter threshold and leave v1 as it is, with nothing to change once the upgrade finishes.

Only `container_cpu` and `container_memory` support this. For the reasons behind the design, see [ADR-102](../adr/102-version-aware-thresholds-via-a-version-label.en.md).

⚠️ **Before the first use, ask the platform team to confirm that version labels are being sent.** Without them, version thresholds do not take effect, and tenants are not told. See the [last section](#for-platform-operators-ksm-allowlist-remediation).

## How to write it

Add `{version="..."}` after the threshold key:

```yaml
tenants:
  shop:
    container_cpu: "70"                             # every other version
    container_cpu{version="v1"}: "80"
    container_cpu{version="v2"}: "60"
    container_memory{version="v2"}: "50:critical"   # a severity works too
```

You can also use *Add version threshold* in Tenant Manager's threshold dialog, or `PUT /api/v1/tenants/{id}`.

- The version must equal the Pod's `app.kubernetes.io/version` label. Use only lowercase letters, digits, `.`, `_` and `-`, starting with a letter or digit. `default` is reserved.
- When you write through the management UI or the API, a malformed version, or a threshold that does not support versions, is rejected on the spot.
- **When you no longer need it, delete the key; do not write `disable`.** `disable` does not turn the alert off: that version falls back to the threshold without a version. Write `disable` only when the platform also sets that same version and you want the threshold without a version instead.

## What happens during an upgrade

Each Pod is compared with its own version's threshold. With the config above:

| Pod version | CPU threshold | Notes |
|---|---|---|
| `v1` | 80 | Stops firing by itself once the old Pods are gone |
| `v2` | 60 | Applies as soon as a Pod moves to v2 |
| `v3`, or no version label | 70 | Has no threshold of its own, so it uses the one without a version |

The alert's `version` label is the Pod's real version, or `default` for a Pod without a version label.

## Check that it takes effect

Once you have a version threshold, Tenant Manager's threshold dialog shows the result. You can also call `GET /api/v1/tenants/{id}/versions`; read access to the tenant is enough:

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

Look at `version_data` first:

| `version_data` | Meaning | What to do |
|---|---|---|
| `present` | At least one Pod has a version label | Read the next table |
| `no_pods` | No Pods found for this tenant | Check that the service is running and its namespace matches |
| `pod_labels_absent` | The platform sends no Pod labels at all; **none** of your version thresholds apply | Point the platform team to the [last section](#for-platform-operators-ksm-allowlist-remediation) |
| `pods_unversioned` | No Pod has a version label | Add `app.kubernetes.io/version` to the Pod template; if nothing changes, point the platform team to the [last section](#for-platform-operators-ksm-allowlist-remediation) |
| `prometheus_unavailable` | The Prometheus query failed | Try again later. Every list is empty and means nothing |

Then the version lists. `orphaned` and `missing` are computed only for `present`, and are always empty otherwise:

| Field | Content |
|---|---|
| `declared` | Version thresholds actually in effect. If you wrote one and it is not here, see `not_served` in `GET /api/v1/tenants/{id}/effective` |
| `observed` | Versions your Pods run now |
| `orphaned` | Has a threshold but no running Pod. Usually left behind after an upgrade |
| `missing` | Has running Pods but no threshold of its own, so it uses the one without a version |

This needs the platform to set a Prometheus address first (`tenantApi.prometheusUrl` in the tenant-api chart) and to let tenant-api reach it. Without the address, the API returns 503 and the dialog says it cannot tell.

## For Platform Operators: KSM Allowlist Remediation

For the platform team: read this when `VersionAwareThresholdInert` fires, or before enabling version thresholds for the first time.

**This is not a mistake in a tenant's config.** By default kube-state-metrics (KSM) sends no Pod labels, so the platform cannot tell which version a Pod runs. Every Pod then uses the threshold without a version; only the version thresholds have no effect.

**1. Look at KSM's current arguments**

```bash
kubectl -n monitoring get deploy kube-state-metrics -o jsonpath='{.spec.template.spec.containers[0].args}'
```

**2. Add this argument if it is missing**. The KSM shipped in this project's `k8s/03-monitoring/` already has it; one you deploy yourself (such as the one in kube-prometheus-stack) needs it added:

```text
--metric-labels-allowlist=pods=[app.kubernetes.io/version]
```

**3. Confirm in the Prometheus of the cluster you are fixing**. As long as at least one Pod carries the version label, any result means you are done. In a Prometheus that aggregates several clusters, add `da_cluster="<cluster>"` inside the `{}`; otherwise labels from another cluster also give a result:

```promql
count(kube_pod_labels{label_app_kubernetes_io_version!=""})
```

⚠️ **Always do step 3 after enabling this; do not just wait for the alert.** `VersionAwareThresholdInert` stays silent when:

- The argument is set but leaves out `app.kubernetes.io/version`.
- Tenants set version thresholds for `container_memory` only. The alert looks at CPU only.
- No tenant with a version threshold has any Pod right now.

With several clusters, set this on every cluster's KSM. The alert fires per cluster, and `da_cluster` names the one to fix.
