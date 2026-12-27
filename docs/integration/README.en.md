---
title: "Integration Guides — Choose by your existing monitoring stack"
tags: [integration, navigation]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: en
---

# Integration Guides

> **Language / 語言：** **English (Current)** | [中文](./README.md)

Connect the platform to the environment you already have. Pick the row that matches your situation, then follow that page.

> **Not sure which path?** The [deployment decision matrix](../getting-started/decision-matrix.en.md) recommends one from your Prometheus and GitOps setup.

## Connect monitoring and notifications

| Your situation | Read |
|---|---|
| You run Prometheus and Alertmanager yourself | [BYO Prometheus](byo-prometheus-integration.en.md), then [BYO Alertmanager](byo-alertmanager-integration.en.md) |
| You use the Prometheus Operator (kube-prometheus-stack) | [Prometheus Operator integration](prometheus-operator-integration.en.md) |
| You use VictoriaMetrics | [VictoriaMetrics integration](victoriametrics-integration.en.md) |
| You have several clusters | [Federation](federation-integration.en.md) |

## Deploy and operate

| What you want to do | Read |
|---|---|
| Keep config in Git and deploy with Argo CD or Flux | [GitOps deployment](gitops-deployment.en.md); with the Prometheus Operator, see [this section](prometheus-operator-integration.en.md#deploy-with-argo-cd-or-flux) for rules and routes |
| Decide how much resource threshold-exporter needs | [Deployment sizing](deployment-sizing.en.md) |
| Make sure someone knows when the alerting platform itself is down | [Alerting-plane self-liveness](alerting-plane-self-liveness.en.md) |
| Connect synthetic probes you already have | [Synthetic probe interop](synthetic-probe-interop.en.md) |
| An alert did not arrive, or a setting has no effect | [Troubleshooting](../troubleshooting.en.md) |

## Tenant access and platform sign-in

| What you want to do | Read |
|---|---|
| Let a tenant pull its own metrics into its own Prometheus | [Tenant federation](tenant-federation.md) (Chinese only) |
| Let a tenant query the platform's records about it (not its application logs) | [Tenant log query](tenant-log-query.md) (Chinese only) |
| Turn edits made in the UI into pull or merge requests, applied after review | [VCS integration](../vcs-integration-guide.md) (Chinese only) |
| Sign in with self-hosted GitLab | [GitLab CE SSO](gitlab-ce-sso.en.md) |

Moving from another monitoring system? Start with the [migration guide](../migration-guide.en.md).
