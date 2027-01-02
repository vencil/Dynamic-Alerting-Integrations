---
title: "Dynamic Alerting Integrations"
tags: [overview, introduction]
audience: [all]
lang: en
---
# Dynamic Alerting Integrations

> **Language / 語言：** **English (Current)** | [中文](README.md)

**A multi-tenant alerting platform on Prometheus: one set of alert rules serves every tenant, and each tenant writes its own thresholds in one YAML file.**

![CI](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/workflows/ci.yml/badge.svg) ![Version](https://img.shields.io/github/v/release/vencil/Dynamic-Alerting-Integrations?filter=v*&label=version) ![Coverage](https://img.shields.io/badge/coverage-%E2%89%A592%25-green) ![Rule Packs](https://img.shields.io/badge/rule%20packs-17-orange) ![Alerts](https://img.shields.io/badge/alerts-293-red) ![Bilingual](https://img.shields.io/badge/bilingual-109%20pairs-blue)

- **Add a tenant**: add one YAML file. No rules to copy.
- **Change a rule**: change it once, for every tenant.
- **Tenant self-service**: tune thresholds and add alerts without writing PromQL.
- **Every change goes through Git**: you can review, trace and revert it.

## Start here

Find your role, then the stage you are at.

| You are | Evaluating | Adopting | Day to day |
|---|---|---|---|
| **Decision-maker** | [One-page guide](docs/getting-started/for-decision-makers.en.md) | [Pick a migration route](docs/migration-guide.en.md) | [Governance and security](docs/governance-security.en.md) |
| **Platform engineer** | [Choose a deployment path](docs/getting-started/decision-matrix.en.md), [Measured capacity and performance](docs/benchmarks.en.md) | [Getting started](docs/getting-started/for-platform-engineers.en.md), [Connect your monitoring stack](docs/integration/README.en.md) | [Troubleshooting](docs/troubleshooting.en.md), [Tenant lifecycle](docs/integration/tenant-lifecycle.en.md) |
| **Domain expert** (DBA, SRE) | [Technologies covered](rule-packs/README.md) (Chinese), [All alerts](rule-packs/ALERT-REFERENCE.en.md) | [Getting started](docs/getting-started/for-domain-experts.en.md) | [Custom rule governance](docs/custom-rule-governance.en.md) |
| **Tenant** | [How a threshold becomes a notification](docs/adr/threshold-journey.en.md) | [Getting started](docs/getting-started/for-tenants.en.md) | [Tune thresholds, set notifications, enter maintenance](docs/getting-started/for-tenants.en.md#common-operations) |

Not sure which role fits? Use the [getting-started wizard](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx).

## Try it locally

You need Git and Docker, not Kubernetes. On Windows, install WSL2 first.

```bash
git clone https://github.com/vencil/Dynamic-Alerting-Integrations.git
cd Dynamic-Alerting-Integrations/try-local
cp .env.example .env
docker compose up -d
```

The first run builds the images from source and takes a while. About 1 minute after the build:

- [Tenant Manager](http://localhost:8080/assets/jsx-loader.html?component=tenant-manager): the management UI. Change a threshold and save it, and you get a Git commit.
- <http://localhost:9090/alerts>: an alert that is firing.

What to look at, how to clean up and troubleshooting: [try-local](try-local/README.md). [![try-local nightly smoke](https://img.shields.io/github/actions/workflow/status/vencil/Dynamic-Alerting-Integrations/try-local-smoke.yaml?branch=main&label=try-local%20nightly&cacheSeconds=3600)](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/workflows/try-local-smoke.yaml)

## How it works

```mermaid
graph LR
    Y["Tenant YAML<br/>thresholds and receivers"] -->|thresholds| E[threshold-exporter]
    Y -->|receivers| G["da-tools<br/>generate-routes"]
    E -->|thresholds as metrics| P[Prometheus]
    R["Rule packs<br/>shared by all tenants"] --> P
    P -->|over threshold| A[Alertmanager]
    G -->|routing config| A
    A -->|routed by tenant| N["Channels of each tenant"]
```

The usual approach writes one rule per tenant:

```yaml
- alert: MySQLHighConnections_db-a
  expr: mysql_global_status_threads_connected{namespace="db-a"} > 100
# one more copy for db-b, db-c, ...
```

Here the threshold is a metric too, so one rule compares each tenant with its own threshold:

```yaml
# The rule (excerpt), shared by all tenants
- alert: MariaDBHighConnections
  expr: tenant:mysql_connection_usage:percent > on(tenant) group_left tenant:alert_threshold:mysql_connection_usage_percent
```

```yaml
# All that tenant db-a writes
tenants:
  db-a:
    mysql_connection_usage_percent: "85"
```

To see what happens at each step, read [the journey of a threshold](docs/adr/threshold-journey.en.md). The full design is in [Architecture and design](docs/architecture-and-design.en.md).

## Is it for you

**A good fit**: you already run Prometheus or a compatible system, manage alerts for many tenants or teams, and want configuration in Git.

**Probably not**: you have one tenant and few rules, or your monitoring is outside the Prometheus ecosystem.

You do not have to rewrite your existing per-tenant rules: bring them over as they are, run them next to the old ones to compare, then decide whether to switch to the platform's rules. Rules that belong to no tenant (on nodes or `up`, for example) stay where they are. See the [migration guide](docs/migration-guide.en.md).

## Platform Capabilities

| You want | The platform gives you | Details |
|---|---|---|
| Not to write rules from scratch | Ready-made rule packs for databases, caches, message queues, Kubernetes and more; unload the ones you do not use | [Rule packs](rule-packs/README.md) (Chinese) |
| Tenants to add their own alerts | Pick a template and fill in parameters; no PromQL | [Custom alerts](docs/getting-started/for-tenants.en.md#adding-custom-alerts-no-promql) |
| To set only what differs | Platform, domain and region defaults are inherited level by level; a tenant writes only its exceptions | [Inheritance rules](docs/design/conf-d-inheritance.en.md) |
| Alerts to reach the right people | The platform sets a default receiver and tenants can set their own; the platform can also force an extra copy | [Alertmanager integration](docs/integration/byo-alertmanager-integration.en.md) |
| Less noise | Silence and maintenance can expire on their own; while a critical alert fires, the warning for the same metric is not sent again | [Tenant operations](docs/getting-started/for-tenants.en.md#common-operations) |
| To work without editing YAML | A management UI and API that show each user only the tenants they may see; writes are still Git commits or PRs | [tenant-api](components/tenant-api/README.md) (Chinese) |
| Mistakes stopped before release | CLI and CI checks of the configuration, with a list of the tenants a change affects | [da-tools](components/da-tools/README.md) (Chinese) |
| To use the CLI on a closed network | An offline da-tools image with signatures and a software bill of materials (SBOM) | [Offline da-tools installation](docs/migration-toolkit-installation.en.md) |

## Deploy to a cluster

| Your environment | Read |
|---|---|
| Self-managed Prometheus | [BYO Prometheus](docs/integration/byo-prometheus-integration.en.md) |
| Prometheus Operator | [Operator integration](docs/integration/prometheus-operator-integration.en.md) |
| Argo CD or Flux | [GitOps deployment](docs/integration/gitops-deployment.en.md) |
| VictoriaMetrics | [VictoriaMetrics integration](docs/integration/victoriametrics-integration.en.md) |
| Not decided yet | [Choose a deployment path](docs/getting-started/decision-matrix.en.md) |

You can start with Git alone and add the management UI and API when tenants need them. Both use the same YAML.

## Maturity

- **Ready for production**: the rule engine, tenant custom alerts, and configuration writes through Git; eBPF request metrics, which alert on error rate and latency of applications without instrumentation, with the OBI component deployed by you ([details](docs/integration/ebpf-request-metrics.en.md)).
- **Deployable, not generally available yet**: tenant federation, which lets tenants pull their own metrics back into their own monitoring ([details](docs/integration/tenant-federation.en.md)).

Release notes are in the [CHANGELOG](CHANGELOG.md), design trade-offs in the [ADR index](docs/adr/README.en.md), and what comes next in the [roadmap](docs/design/roadmap-future.en.md).

## Contributing

Open the repo in VS Code and choose "Reopen in Container" for a complete development environment.

- Change code: each component's README is in its directory under [`components/`](components/); Helm charts are in [`helm/`](helm/).
- Run tests: [`tests/README.md`](tests/README.md).
- Submit a change: [development rules](docs/internal/dev-rules.md), [how to write a changelog entry](changelog.d/README.md).
- Find a document or a tool: [document map](docs/internal/doc-map.en.md), [tool map](docs/internal/tool-map.en.md).
