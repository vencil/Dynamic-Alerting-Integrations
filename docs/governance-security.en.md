---
title: "Governance and Security"
tags: [governance, security, audit]
audience: [platform-engineer, security]
lang: en
---
# Governance and Security

> **Language / 語言：** **English (Current)** | [中文](./governance-security.md)
>
> For platform and security teams: who can change what, how to find out who changed it, which connections the platform blocks by default, and how to recover when the permission settings go wrong.

| I want to know | Go to |
|---|---|
| Who can change which settings | [Who can change what](#who-can-change-what) |
| Who changed a setting, and when | [See the change history](#see-the-change-history) |
| What to do when everyone is locked out of tenant-api | [The permission settings are broken](#the-permission-settings-are-broken) |
| What an alert about tenant-api settings not in effect means | [Alerts about settings not in effect](#alerts-about-settings-not-in-effect) |
| Which components may connect to each other | [NetworkPolicy](#networkpolicy) |
| Which security settings are mine to do before production | [Platform engineer guide](getting-started/for-platform-engineers.en.md#production-security) |

## Who can change what

| Role | Files it owns | Can change |
|---|---|---|
| Platform team | `_defaults.yaml`, platform files starting with `_`, Rule Packs | Defaults for all tenants, enforced notifications, shared rules |
| Domain expert | The Rule Packs of its own domain | The rules of that domain |
| Tenant | Its own `<tenant>.yaml` | Its own thresholds, notification routing, silences and maintenance windows |

Settings can be changed in two places, each with its own control:

- **Directly in Git**: controlled by the Git platform. Use CODEOWNERS to say who reviews, and require a review before the branch can be merged:

  ```text
  conf.d/_defaults.yaml    @<org>/platform-team
  conf.d/shop-a.yaml       @<org>/team-shop
  rule-packs/              @<org>/dba-team
  ```

- **Through tenant-api or Tenant Manager**: controlled by `_rbac.yaml`; for how to write it, see [tenant-api permissions](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md). Without this file, or with no rules in it, everyone is refused.

Also, whoever can change ConfigMaps in the cluster can get around both. To tighten that, see [Protect the alert configuration in the cluster](cross-tenant-configmap-hardening.en.md).

## See the change history

All settings are in Git, so every change is on record. For a change made through tenant-api, the commit author is the signed-in user.

```bash
git log --follow -p -- conf.d/shop-a.yaml
```

Git does not show that someone changed a ConfigMap directly in the cluster. To notice that, [send the API server's audit log outside the cluster](cross-tenant-configmap-hardening.en.md).

## The permission settings are broken

A mistake in `_rbac.yaml` can lock everyone out of tenant-api, administrators included. If you deploy with Helm, recover in this order:

1. In your values file, put the administrator group back into `rbac._rbacYaml`.
2. Save the same content as `_rbac.yaml` and check it inside the running tenant-api; deploy only on exit code 0. If the pod cannot start, skip the check and deploy:

   ```bash
   kubectl -n <namespace> exec -i deploy/tenant-api -c tenant-api -- tenant-api config check --kind rbac - < _rbac.yaml
   helm upgrade <release> <chart> -n <namespace> -f values.yaml
   ```

3. Wait a minute or two. Kubernetes first updates the mounted file, then tenant-api reads it again (every 30 seconds by default). No restart is needed. Finally, have an administrator sign in: the check only proves that the file can be read, not that the group name is right.

If there is no time for the deployment process, change it directly with `kubectl edit configmap rbac-config -n <namespace>`. Put the same change into your values afterwards, or the next deployment overwrites it.

⛔ **Do not delete `_rbac.yaml`.** Without the file everyone is refused, even for reading.

If you do not deploy with Helm, or are not sure which file is read, look up the path first:

```bash
kubectl -n <namespace> get deploy tenant-api -o yaml | grep -A1 -e 'TA_RBAC_PATH' -e '--rbac='
```

## Alerts about settings not in effect

When tenant-api reads broken settings, it keeps using the last good ones and raises an alert.

| Alert | Meaning | What to do |
|---|---|---|
| `TenantApiConfigReloadStale` | The last reload failed, so the latest change is not in effect | Search the tenant-api log for `config reload failed`. A `parse` error means the content is wrong: correct it. A `read` error means reading failed: deploy again or restart the pod |
| `TenantApiConfigReloadFailing` | The same, and it keeps failing | The same. After the repair the alert can take up to about 15 minutes to stop |
| `TenantApiPolicyUnavailable` | The container that checks writes, or its policy file, is not available; **every write that changes conf.d answers 503**, reads work | Look at `reason` in the 503 response, then correct the policy ConfigMap or that container |

The alert's `component` label says which kind of setting it is. `RBAC` is permissions, `tenantorg` maps tenants to organizations, and `groups`, `views` and `federation-policy` are groups, views and federation settings.

## Protection that is on by default

| Item | Default |
|---|---|
| Sign-in | tenant-api accepts only requests passed on by oauth2-proxy in the same pod, so no other component can pose as a user ([ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)) |
| Credentials | Credentials for notifications are kept in a [Secret](integration/notification-routing.en.md#keep-credentials-in-a-secret); written out in the configuration, they are refused |
| Container permissions | Every chart except Vector meets the Pod Security level `restricted` |
| Images | Base images have fixed versions, and system packages are updated at build time. Images are scanned before release, and are not released with a high-risk vulnerability that already has a fix; after that they are scanned every night. The exception is a vulnerability inside an upstream binary that upstream has not fixed yet: it passes only once it is registered with a reason and an expiry date, in `.trivyignore.yaml` in the image's source directory |
| portal | Every response carries [security headers](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/security-headers.conf); scripts and styles embedded in a page are not allowed |

⚠️ If you write your own nginx configuration for the portal, do not put `add_header` in a `location`: nginx would then leave out the whole set of security headers.

If you rebuild the images yourself, rebuild and scan them regularly; otherwise you do not get the fixes in the base images.

## NetworkPolicy

Everything is refused by default, and only the connections that are needed are allowed:

| Component | Who may connect to it | What it may connect to |
|---|---|---|
| Prometheus | The `monitoring` namespace | Scrape targets, Alertmanager, Kubernetes API |
| Alertmanager | Prometheus | External HTTPS (notifications) |
| Grafana | The `monitoring` namespace | Prometheus, VictoriaLogs, external HTTPS |
| threshold-exporter | Any source by default; [you can tighten it](integration/byo-prometheus-integration.en.md#limit-who-can-reach-the-exporter) | DNS |
| tenant-api | 4180 is the sign-in entry, open to the whole cluster; 8080 serves only health checks and metrics, and only Prometheus may connect (`app=prometheus` or `app.kubernetes.io/name=prometheus`) | Not limited by default; tighten it with `networkPolicy.egress.enabled` |
| da-portal | The namespaces in `networkPolicy.allowedNamespaces` | Nothing |

The other charts have their own settings under `networkPolicy`.

⚠️ **NetworkPolicy works only if the cluster's network plugin (CNI) supports it.** Calico, Cilium and Antrea do. Basic Flannel does not, and gives no error: everything looks installed while all connections are allowed. Before production, try a connection that should be blocked:

```bash
kubectl run np-test --rm -it --restart=Never -n default --image=busybox -- \
  wget -T 5 -qO- http://tenant-api.tenant-api.svc:8080/metrics
```

A timeout means it is blocked; printed metrics mean the policy has no effect.

NetworkPolicy does not stop two kinds of people: those who can create pods in `monitoring` (they can give a pod the same labels), and those who run pods with `hostNetwork`. Give these permissions only to people you trust.

## Related

- [Protect the alert configuration in the cluster](cross-tenant-configmap-hardening.en.md): limit who can change ConfigMaps, and notice direct changes
- [Custom rule governance](custom-rule-governance.en.md): how hand-written rules are reviewed
- [Tenant API: write rules and error handling](api/tenant-api-hardening.en.md)
