---
title: "Deployment Decision Matrix"
tags: [getting-started, decision, operator, configmap]
audience: [platform-engineer]
version: v2.9.0
lang: en
---
# Deployment Decision Matrix

> **Language / 語言：** **English (Current)** | [中文](./decision-matrix.md)

> **Audience**: Platform Engineers
> **Version**: v2.6.0
> **Purpose**: Help you decide between ConfigMap (Path A) and Operator CRD (Path B) for deploying Dynamic Alerting in under 5 minutes

---

## Quick Decision Tree

```
Does your cluster have kube-prometheus-stack installed?
  ├─ Yes → Are you using ArgoCD / Flux for GitOps?
  │         ├─ Yes → ★ Operator Path (Path B)
  │         └─ No  → Do you have multiple Prometheus instances?
  │                    ├─ Yes → ★ Operator Path (Path B)
  │                    └─ No  → Either works, depends on team preference
  └─ No  → Are you planning to install kube-prometheus-stack?
            ├─ Yes → ★ Operator Path (Path B)
            └─ No  → ★ ConfigMap Path (Path A)
```

---

## Detailed Comparison

| Dimension | ConfigMap (Path A) | Operator CRD (Path B) |
|-----------|-------------------|----------------------|
| **Prerequisites** | Any Prometheus environment | kube-prometheus-stack installed |
| **Rule Pack Loading** | projected volume / configMapGenerator | PrometheusRule CRD |
| **Route Configuration** | `generate_alertmanager_routes.py` → ConfigMap | `generate-routes --output-alertmanager` → Secret → Alertmanager CR `configSecret` (the same generator; no AlertmanagerConfig CRDs) |
| **Config Reload** | config-reloader sidecar (Rule Pack hot reload; `prometheus.yml` still needs a pod restart *if* mounted with `subPath` — K8s does not propagate ConfigMap updates into a subPath mount, and this repo's manifest mounts it that way) | Operator auto-reconcile |
| **GitOps Support** | Manual ConfigMap YAML management | `--gitops` produces deterministic YAML |
| **Multiple Prometheus** | Complex (manual ConfigMap distribution) | Native support (namespace-scoped CRD) |
| **Migration Complexity** | Low (direct mount) | Medium (CRD format conversion needed) |
| **Receiver Templates** | 5 types (YAML templates) | Same as Path A (rendered by `generate-routes`; `secretRef` mounted through the Alertmanager CR `spec.secrets`) |
| **Validation Tool** | `validate_config.py` | `operator-check` |
| **Learning Curve** | Low | Medium (CRD + Operator concepts required) |

---

## Recommendations

### When to Choose ConfigMap Path

- Not using kube-prometheus-stack
- Simple single-Prometheus environments
- Team unfamiliar with Kubernetes CRDs
- Need to support non-K8s environments (VMs, Docker Compose)

→ Get started: [BYO Prometheus Integration Guide](../integration/byo-prometheus-integration.en.md)

### When to Choose Operator Path

- kube-prometheus-stack already installed
- Using ArgoCD / Flux for GitOps
- Multiple Prometheus instances or multi-cluster Federation
- Need CRD-level RBAC control
- Enterprise environments requiring secrets not in plaintext YAML

→ Get started: [Prometheus Operator integration](../integration/prometheus-operator-integration.en.md)

---

## Mixing Paths — Caveats

**A single cluster's Alertmanager must not use both paths for route management simultaneously.** Both paths render routing with `generate-routes`; they differ in how it is loaded: a ConfigMap mount, or the Alertmanager CR's `spec.configSecret`. The Prometheus side (Rule Pack loading) can mix both approaches, but one Alertmanager loads from only one of them. See [ADR-403](../adr/403-operator-native-integration-path.en.md) for details.

---

## Related Documents

| Document | Description |
|----------|-------------|
| [Platform Engineer Getting Started](for-platform-engineers.en.md) | Complete onboarding guide |
| [ADR-403](../adr/403-operator-native-integration-path.en.md) | Dual-path architecture decision |
| [Prometheus Operator integration](../integration/prometheus-operator-integration.en.md) | Load rules and routes through the Operator |
