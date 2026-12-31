---
title: "Integration Guides — Choose by your existing monitoring stack"
tags: [integration, navigation]
audience: [platform-engineer, sre, devops]
lang: en
---

# Integration Guides

> **Language / 語言：** **English (Current)** | [中文](./README.md)

Connect the platform to the environment you already have. Pick the row that matches your situation, then follow that page.

> **Not sure which path?** The [deployment decision matrix](../getting-started/decision-matrix.en.md) recommends one from your Prometheus and GitOps setup.

## Connect monitoring and notifications

| Your situation | Read |
|---|---|
| You run Prometheus and Alertmanager yourself | [Connect your own Prometheus](byo-prometheus-integration.en.md), then [Connect your own Alertmanager](byo-alertmanager-integration.en.md) |
| You use the Prometheus Operator (kube-prometheus-stack) | [Prometheus Operator integration](prometheus-operator-integration.en.md) |
| You use VictoriaMetrics | [VictoriaMetrics integration](victoriametrics-integration.en.md) |
| You have several clusters | [Several clusters: manage alerts centrally](federation-integration.en.md) |

## Deploy and operate

| What you want to do | Read |
|---|---|
| Keep config in Git and deploy with Argo CD or Flux | [GitOps deployment](gitops-deployment.en.md); with the Prometheus Operator, see [this section](prometheus-operator-integration.en.md#deploy-with-argo-cd-or-flux) for rules and routes |
| Handle more tenants, or give teams and regions different defaults | [Split conf.d into directories](conf-d-directories.en.md) |
| Upgrade the platform, or roll back a batch of config changes | [Upgrade the platform and roll back config](upgrade-and-rollback.en.md) |
| Take on a new tenant, or remove one | [Tenant onboarding to offboarding](tenant-lifecycle.en.md) |
| Use different CPU and memory thresholds for old and new versions during a rolling upgrade | [Set different thresholds per version](version-aware-thresholds.en.md) |
| Write custom alerts for error codes, several instances or metrics that disappear | [Common custom alert patterns](custom-alert-patterns.en.md) |
| Alert on full disks, unusual disk I/O or unreachable URLs | [Disk and endpoint alerts](infrastructure-and-endpoint-alerts.en.md) |
| Alert on request errors and latency of applications without instrumentation (trial) | [Request errors and latency with eBPF](ebpf-request-metrics.en.md) |
| Set who gets alerts and where credentials go | [Notification routing](notification-routing.en.md) |
| Decide how much resource threshold-exporter needs | [Chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.en.md#how-much-memory-and-cpu) |
| Make sure someone knows when the alerting platform itself is down | [The platform's own alerts](alerting-plane-self-liveness.en.md) |
| Use your synthetic probe to check that notifications go out | [The platform's own alerts § synthetic probe](alerting-plane-self-liveness.en.md#4-check-the-notification-path-with-your-own-synthetic-probe) |
| An alert did not arrive, or a setting has no effect | [Troubleshooting](../troubleshooting.en.md) |

## Tenant access and platform sign-in

| What you want to do | Read |
|---|---|
| Let a tenant pull its own metrics into its own Prometheus, or query the access records the platform keeps about it | [Tenants: read back your own metrics and logs](tenant-federation.en.md) |
| Sign in to the management UI with GitHub or GitLab, and turn edits into PRs that take effect after review | [Git platform sign-in and write-back](tenant-api-git-platform.en.md) |

Moving from another monitoring system? Start with the [migration guide](../migration-guide.en.md).
