---
title: "Architecture and Design"
tags: [architecture, core-design]
audience: [platform-engineer, sre, decision-maker]
version: v2.9.0
lang: en
---
# Architecture and Design

> **Language / 語言：** [中文](./architecture-and-design.md) | **English (Current)**

This page takes a few minutes to show what the system is made of, how configuration becomes alerts, and why it is built this way. The details live in their own documents; the [last section](#where-to-read-more) helps you find them.

- Deciding whether to adopt it: read the [Decision-Maker's Guide](getting-started/for-decision-makers.en.md).
- Following one example from start to finish: read [the journey of a threshold](adr/threshold-journey.en.md).
- An unfamiliar term: look it up in the [Glossary](glossary.en.md).

## The core idea

**A threshold is data, not a number written into a rule.** Each tenant's threshold becomes a Prometheus metric, and the alert rules compare actual usage with that same tenant's threshold. One set of rules is enough, and adding a tenant or changing a threshold never touches the rules.

## System overview

```mermaid
graph LR
    subgraph src["Who writes what"]
        T["Tenant<br/>thresholds, receivers"]
        U["Management UI<br/>+ tenant-api"]
        PT["Platform team<br/>defaults"]
    end
    GIT[("Git<br/>conf.d/")]
    subgraph run["In the cluster"]
        TE["threshold-exporter"]
        EXP["Database and<br/>other exporters"]
        RP["Rule packs"]
        PROM["Prometheus"]
        AM["Alertmanager"]
    end
    N["Slack, PagerDuty and<br/>other channels"]

    T -->|"PR"| GIT
    T -->|"edits on screen"| U
    U -->|"opens a PR"| GIT
    PT -->|"PR"| GIT
    GIT -->|"thresholds"| TE
    GIT -->|"notification routes"| AM
    TE -->|"threshold metrics"| PROM
    EXP -->|"actual usage"| PROM
    RP -->|"shared rules"| PROM
    PROM -->|"over the threshold"| AM
    AM --> N
```

| Component | What it does | Details |
|---|---|---|
| `conf.d/` | A YAML directory tree in Git, the only source of every tenant's configuration | [How configuration behaves](design/config-driven.en.md) |
| threshold-exporter | Reads the configuration and exposes each threshold as a metric | [Component README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md) |
| Rule packs | Ready-made alert rules for databases and other services; leave out the ones you do not use | [Rule pack design](design/rule-packs.en.md) |
| Management UI and tenant-api | Optional. Tenants change settings on screen and see only the tenants they have permission for | [ADR-301](adr/301-tenant-api-writes-tenant-config-back-to-git.en.md) |
| da-tools | Command-line tools: migrate, check, split configuration, generate notification routes | [CLI reference](cli-reference.en.md) |

You can keep your existing Prometheus, Alertmanager and exporters; see [connecting to your monitoring](integration/README.en.md).

## From adoption to daily operation

```mermaid
graph LR
    subgraph d0["Adoption"]
        OLD["Existing alert rules"] -->|"da-tools migrate"| NEW["Rule file,<br/>moved as is"]
    end
    subgraph d1["Every configuration change"]
        PR["conf.d PR"] --> CI["CI checks,<br/>lists affected tenants"] --> MERGE["Review and merge"]
    end
    subgraph d2["Deployment"]
        SPLIT["Split into immutable<br/>ConfigMaps"] --> ROLL["Exporter rolls over<br/>to the new configuration"]
        ROUTE["Generate notification<br/>routes"] --> RELOAD["Alertmanager takes<br/>the new routes"]
    end
    NEW -->|"at cutover"| PR
    MERGE --> SPLIT
    MERGE --> ROUTE
```

- **Adoption**: skip this if you have no old rules to move. Moved rules are loaded by the Prometheus that scrapes the raw metrics, run next to the old ones for comparison, and then take over. See the [Migration Guide](migration-guide.en.md).
- **Every configuration change**: CI checks the configuration before it is merged and lists the tenants it affects. See [managing configuration in Git](integration/gitops-deployment.en.md).
- **Deployment**: with the chart, a configuration change restarts the exporter instead of reloading in place. A new pod has to read the configuration and start serving before an old one leaves. See [ADR-207](adr/207-configuration-split-into-immutable-configmaps.en.md).

## Design choices

| Choice | What you get | Details |
|---|---|---|
| All tenants share one set of rules | The number of rules does not grow with tenants | [Benchmarks](benchmarks.en.md) |
| Defaults are inherited level by level | Platform, domain and region each write their own defaults; a tenant writes only its exceptions | [Inheritance and merge specification](design/conf-d-inheritance.en.md) |
| Every threshold has three states | Custom, default or off, each a one-line change | [Three ways to write a value](design/config-driven.en.md#three-ways-to-write-a-value) |
| Thresholds can follow a schedule | Relax them during nightly batches, for example | [Thresholds by time of day](design/thresholds.en.md#by-time-of-day) |
| Silent and maintenance modes | Fewer notifications during planned work, with an optional expiry that ends the mode; maintenance mode does not stop every alert | [Silence or maintenance](design/tenant-reserved-keys.en.md#silence-or-maintenance) |
| Critical alerts suppress warnings | One problem sends only its most severe notification; both alerts stay on record | [ADR-103](adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) |
| Receivers are configuration too | Tenants decide where notifications go; the platform can require an extra copy | [Notification routing](integration/notification-routing.en.md) |
| Custom alerts come from recipes | Tenants pick a recipe and fill in parameters, no PromQL | [Custom alert specification](design/custom-alerts.en.md) |
| Each rule pack is its own file | Teams change their own packs without conflicts | [Rule pack design](design/rule-packs.en.md) |
| The exporter runs two replicas | A replica keeps serving during updates | [High availability](design/high-availability.en.md) |
| Tenant configuration edited in the UI goes back to Git | Every configuration change can be reviewed, traced and reverted | [Governance and security](governance-security.en.md) |

Why each decision was made, what was rejected and what it costs is in the [Architecture Decision Records](adr/README.en.md). Where the project is heading is in the [roadmap](design/roadmap-future.en.md).

## Where to read more

| You want to know | Read |
|---|---|
| **Configuration** | |
| Which file holds what, whose value wins, how a change takes effect | [How configuration works](design/config-driven.en.md) |
| Every way to write a threshold | [Writing thresholds](design/thresholds.en.md) |
| Silence, maintenance and other tenant settings | [Tenant setting keys](design/tenant-reserved-keys.en.md) |
| How defaults are merged level by level | [conf.d Inheritance and Merge Specification](design/conf-d-inheritance.en.md) |
| Which files are refused, how writes are validated | [conf.d Reading and Writing Specification](design/conf-d-reading-and-writing.en.md) |
| How configuration is split into ConfigMaps, when old ones are collected | [conf.d Shard Specification](design/conf-d-configmap-shards.en.md) |
| **Alerts** | |
| Which rule packs exist and how many rules each has | [Rule Pack Design](design/rule-packs.en.md) |
| Which failures alert and which do not yet | [Alert Coverage](design/alert-coverage.en.md) |
| The conditions and parameters of each custom alert recipe | [Custom Alert Specification](design/custom-alerts.en.md) |
| How to check on the spot whether a custom alert would fire | [Trying whether it would fire](design/custom-alerts.en.md#trying-whether-it-would-fire) |
| How to tell the custom alert pipeline is alive (not deployed permanently yet) | [The runtime canary in ADR-106](adr/106-alerting-plane-self-liveness.en.md#how-the-runtime-canary-would-work) |
| How to choose a threshold | [Alert design basics](alerting-design-fundamentals.en.md), [Alert thresholds and error budgets](alerting-slo-error-budget.en.md) |
| What to watch for when an alert triggers an automated action | [Connecting alerts to automated actions](alerting-best-practices.en.md) |
| **Several clusters, shared resources** | |
| One tenant running in several clusters | [Multi-Cluster Tenant Specification](design/multi-cluster-tenants.en.md) |
| Several tenants sharing one database | [Shared Database Partition Specification](design/shared-database-partitions.en.md) |
| Tenants pulling metrics into their own systems | [Tenant Metrics Federation Specification](design/tenant-metrics-federation.en.md) |
| Tenants seeing only their own logs | [Tenant Log Isolation Specification](design/tenant-log-isolation.en.md) |
| **Operations** | |
| Replicas, node failures and the related alerts | [High Availability](design/high-availability.en.md) |
| What to check when something goes wrong | [Troubleshooting](troubleshooting.en.md) |
