---
title: "Protect the Alert Configuration in the Cluster"
tags: [governance, security, audit, rbac, hardening]
audience: [platform-engineer, security]
version: v2.9.0
lang: en
---
# Protect the Alert Configuration in the Cluster

> **Language / 語言：** **English (Current)** | [中文](./cross-tenant-configmap-hardening.md)
>
> For people who manage cluster permissions: the platform keeps every tenant's alert rules in ConfigMaps in one namespace, so whoever can change them affects all tenants. This page says which permissions not to give, how to check, and how to notice a direct change.

⚠️ The platform does not set this up for you. You decide which permissions the people and tools that operate the cluster have; this page offers a recommended setup and a script that checks it. It assumes the platform is installed in `monitoring`.

## Permissions not to give

An account that operates the cluster should have none of these in the platform's namespace:

| Permission | What it allows |
|---|---|
| Create, change or delete ConfigMaps | Changing any tenant's alerts directly |
| Change the platform's Deployments | Leaving the ConfigMap alone and making a component read another one |
| Create pods, or objects that create pods (Deployment, Job and so on) | Running as a platform component's ServiceAccount, with its permissions |
| `pods/exec`, `attach`, `portforward`, `ephemeralcontainers` | Entering a running component to take credentials or disturb it |
| Change Role, RoleBinding, ClusterRole or ClusterRoleBinding | Giving itself any permission |
| Change ValidatingAdmissionPolicy and its Binding | Turning off other protection. If you use admission policies to protect the configuration, this one has to come first |

Kubernetes RBAC **can only allow, not deny**. An account's permissions are the sum of all its bindings. So what you confirm is that no Role at all gives it the permission; looking at one Role is not enough.

## Recommended Role

It can only read ConfigMaps:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: tenant-operator-baseline
  namespace: monitoring
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "list", "watch"]
```

If the account has a ConfigMap of its own to change, add another rule that names it:

```yaml
  - apiGroups: [""]
    resources: ["configmaps"]
    resourceNames: ["my-operator-own-config"]
    verbs: ["get", "update", "patch"]
```

⛔ Do not add `create` or `deletecollection`: `resourceNames` cannot limit these two, so they would apply to the whole namespace.

## Check the actual permissions

Run [`verify_operator_rbac.sh`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/ops/verify_operator_rbac.sh) in the repo. It asks the cluster for the account's actual permissions and changes nothing:

```bash
scripts/ops/verify_operator_rbac.sh \
  --operator-sa my-operators:tenant-operator \
  --platform-ns monitoring \
  --deployments "federation-gateway vector tenant-api"
```

- If the account has any permission in the table above, it prints `VIOLATION:` and exits with 1. It also exits with 1 when it cannot reach the cluster or may not ask, so it never reports a false pass.
- Give `--deployments` the names used in your cluster. Names installed by Helm may include the release name.
- We suggest running it on a schedule, because a binding added later also changes the result.

It sees only permissions that go through the Kubernetes API, not people who can log in to a node or reach etcd directly.

## Notice a direct change

Once permissions are tight, you still need to know whether someone made a change. Send the API server's audit log **outside the cluster**: a log kept inside could be deleted by the same person.

### 1. What to record

If you manage the control plane yourself, give this policy to the API server's `--audit-policy-file`:

```yaml
apiVersion: audit.k8s.io/v1
kind: Policy
omitStages:
  - RequestReceived
rules:
  - level: Metadata
    namespaces: ["monitoring"]
    verbs: ["create", "update", "patch", "delete", "deletecollection"]
    resources:
      - group: ""
        resources: ["configmaps"]
  - level: Metadata
    verbs: ["create", "update", "patch", "delete"]
    resources:
      - group: "admissionregistration.k8s.io"
        resources: ["validatingadmissionpolicies", "validatingadmissionpolicybindings"]
  - level: None
```

`Metadata` records only who changed which object and when, not the content. Use `Request` to record the content too, but the log then holds configuration content and needs protection of its own.

⚠️ The last rule, `level: None`, means no other operation is recorded. If you already have an audit policy, add only the first two rules instead of replacing it.

### 2. Send it outside the cluster

| Platform | How to turn it on | Where the log is |
|---|---|---|
| EKS | Turn on `audit` in control plane logging | CloudWatch Logs |
| GKE | Admin operations are on by default; reading data has to be turned on | Cloud Logging |
| AKS | Turn on `kube-audit` in diagnostic settings | Log Analytics or Event Hub |
| Self-managed | `--audit-log-path` or `--audit-webhook-config-file` | Your log system |

EKS and GKE usually do not let you set your own audit policy, so filter with a query in the log system.

### 3. Set up an alert

Normally only your deployment tool changes these ConfigMaps, so a change by any other account should notify someone. An example in LogQL:

```logql
{job="kube-audit"}
  | json
  | objectRef_namespace="monitoring"
  | objectRef_resource="configmaps"
  | verb=~"create|update|patch|delete|deletecollection"
  | user_username!~"system:serviceaccount:(gitops|ci-deployer):.*"
```

Replace the last line with the account your deployment tool uses. The platform does not ship this alert, because where the log is and what its fields are called differ in every environment.

## Also watch for

- **The scrape label**: a tenant that puts `dynamic-alerting.io/scrape: platform` on its own Service can affect other tenants without touching a ConfigMap. To stop this, see [BYO Prometheus](integration/byo-prometheus-integration.en.md).
- **Someone already inside a pod**: RBAC only makes this less likely. Detecting what happens inside a pod takes a tool such as Falco or Tetragon.

## Matching compliance items

| Framework | Limiting permissions | Audit log |
|---|---|---|
| CIS Kubernetes Benchmark | 5.1 | 1.2, 3.2 |
| NIST SP 800-53 | AC-6 | AU-2, AU-3, AU-6, AU-12 |
| PCI DSS v4.0 | Req 7 | Req 10 |
| SOC 2 | CC6.1 | CC7.2 |

## Related

- [Governance and security](governance-security.en.md): who can change what, and NetworkPolicy
- [tenant-api permissions](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md): permissions for changes through the API, which are separate from the cluster permissions on this page
