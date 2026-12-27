---
title: "Architecture and Design — Multi-Tenant Dynamic Alerting Platform Technical Whitepaper"
tags: [architecture, core-design]
audience: [platform-engineer, sre, decision-maker]
version: v2.9.0
lang: en
---
# Architecture and Design — Multi-Tenant Dynamic Alerting Platform Technical Whitepaper

> **Language / 語言：** **English (Current)** | [中文](architecture-and-design.md)

## Introduction

This is the **architecture Hub** for the "Multi-Tenant Dynamic Alerting Platform" — a single page to understand how the system is composed and what each design concept is, then route to the deeper spoke documents. Written at depth for Platform Engineers / SREs; for a decision-maker's business-value assessment see the [Decision-Maker's Guide](getting-started/for-decision-makers.en.md) — the business-impact column here is just a per-concept purpose note.

> 📖 **Unfamiliar term?** (`group_left`, Projected Volume, tri-state, Cardinality Guard, Sentinel Alert, etc.) — check the [Glossary](glossary.en.md) anytime.

**How to read this** (readers switch at any time, and often several read it together):

| You are… | Start with | Drill into |
|---|---|---|
| Decision-maker | [Decision-Maker's Guide](getting-started/for-decision-makers.en.md) (business value + evidence) | [Design Concepts Overview](#design-concepts-overview), [Benchmarks](benchmarks.en.md) |
| New / first-time reader | Introduction, [§1 System Architecture Diagram](#1-system-architecture-diagram) | Design Concepts Overview |
| Platform / SRE | the whole doc + each spoke | — |
| Domain Expert (DBA/Infra) | Design Concepts Overview, Tenant API | [Config-Driven Design](design/config-driven.en.md) |

> **Reading together**: everyone shares **Introduction + §1 System Architecture Diagram** (the full picture anyone can grasp), then drills into the spoke they care about.

**Related documents:**

| Document | Topics | Primary readers |
|------|---------|---------|
| *Design deep-dives (spoke)* | | |
| [Config-Driven Design](design/config-driven.en.md) | Three-state config, Directory Scanner, multi-tier severity, scheduled thresholds, routing, Tenant API, inheritance engine | Platform / SRE / Domain Expert |
| [conf.d Reading and Writing Specification](design/conf-d-reading-and-writing.en.md) | Parse-result JSON, unreadable spellings, write validation, error codes and limits (the decision and its reasons are in ADR-203) | Platform / SRE |
| [conf.d Shard Specification](design/conf-d-configmap-shards.en.md) | How shards are split, path encoding, permissions, collecting old shards and handling the alert (the decision and its reasons are in ADR-207) | Platform / SRE |
| [Shared Database Partition Specification](design/shared-database-partitions.en.md) | Fields and errors of `_partition_owners`, where `db_name` comes from, the join expression, and when the four alerts fire (the decision and its reasons are in ADR-110) | Platform / SRE |
| [Custom Alert Specification](design/custom-alerts.en.md) | How a tenant's `_custom_alerts` is declared, written and validated, each recipe's conditions, gates and allowed values, and when the related alerts fire (the decision and its reasons are in ADR-105) | Platform / SRE |
| [Tenant Log Isolation and Projection Specification](design/tenant-log-isolation.en.md) | How audit rows enter a tenant partition, which log queries the gateway refuses, and how AccountIDs are allocated and restored: criteria, fields, defaults and examples (the decision and its reasons are in ADR-405) | Platform / SRE |
| [Tenant Metrics Federation Specification](design/tenant-metrics-federation.en.md) | Fields, values, verdict tables and alert thresholds for tokens, whitelist admission, the gateway, the proxy and the audit when tenants pull their own metrics back (the decision and its reasons are in ADR-404) | Platform / SRE |
| [Multi-Cluster Tenant Specification](design/multi-cluster-tenants.en.md) | Cluster identity, how rules are written, presence, the per-cluster meaning of each alert and recipe, and the known false and missed alerts when one tenant runs in several clusters (the decision and its reasons are in ADR-401) | Platform / SRE |
| [conf.d Inheritance and Merge Specification](design/conf-d-inheritance.en.md) | What `null` and `"disable"` do at each level, who reads the main top-level keys, how the two hashes are computed, the routing limits, and how the built-in layer is written and drifts (the decision and its reasons are in ADR-201) | Platform / SRE |
| [Rule Packs & Projected Volume](design/rule-packs.en.md) | Rule packs, three-part structure, bilingual annotations | Platform / Domain Expert |
| [High Availability (HA)](design/high-availability.en.md) | 2-replica strategy, PDB, rolling update | Platform / SRE |
| [Runtime Canary Design](design/runtime-canary.en.md) | End-to-end liveness of the custom-alert compile pipeline, dead-man's-switch, two-layer bad-tenant isolation account (ADR-106 design-readiness) | Platform / SRE |
| [Recipe Would-Fire Preview Design](design/recipe-would-fire-preview.en.md) | see whether a recipe fires in the same modal; compiler+promtool inverted-assert, facade host, synthetic input (#657 P1 design-readiness) | Platform / Domain Expert / SRE |
| [Future Roadmap](design/roadmap-future.en.md) | v2.9.0 delivered + v2.10.0+ exploration | Platform / decision-maker |
| *Topics* | | |
| [Benchmarks](benchmarks.en.md) | Scale / speed / capacity / stability measurements | Platform / SRE / decision-maker |
| [Alert Design Fundamentals](alerting-design-fundamentals.en.md) · [SLOs & Error Budgets](alerting-slo-error-budget.en.md) · [Beyond Actionable](alerting-best-practices.en.md) | Alerting best-practices series: symptom-based design, SLO/burn-rate thresholds, the idempotency spectrum, action-layer guardrails, honest "practice × platform enforcement" mapping | SRE / Domain Expert / Tenant |
| [Governance & Security](governance-security.en.md) | Audit, security discipline | Platform / Security |
| [Troubleshooting](troubleshooting.en.md) | Edge cases, diagnostics | Platform / SRE / Tenant |
| *Onboarding & migration* | | |
| [Migration Engine](migration-engine.en.md) | AST migration of an existing PromRule corpus | Platform / DevOps |
| [Migration Toolkit Install](migration-toolkit-installation.en.md) | Three delivery paths, supply-chain verification | Platform / DevOps |
| [Git platform sign-in and write-back](integration/tenant-api-git-platform.en.md) | Sign in with GitHub/GitLab; edits become PRs | Platform / DevOps |

---

## 1. System Architecture Diagram

### 1.1 C4 Context — System Boundary & Actor Interactions

```mermaid
graph TB
    PT["👤 Platform Team<br/>Manages _defaults.yaml<br/>Maintains Rule Packs"]
    TT["👤 Tenant Team<br/>Manages tenant YAML<br/>Configures thresholds"]
    Git["📂 Git Repository<br/>conf.d/ + rule-packs/"]

    subgraph DAP["Dynamic Alerting Platform"]
        TE["threshold-exporter<br/>×2 HA"]
        PM["Prometheus<br/>+ Rule Packs"]
        CM["ConfigMap<br/>threshold-config"]
    end

    AM["📟 Alertmanager<br/>→ Slack / PagerDuty"]

    PT -->|"PR: _defaults.yaml<br/>+ Rule Pack YAML"| Git
    TT -->|"PR: tenant YAML<br/>(threshold config)"| Git
    Git -->|"GitOps sync<br/>(ArgoCD/Flux)"| CM
    CM -->|"SHA-256<br/>hot-reload"| TE
    TE -->|"Prometheus<br/>metrics :8080"| PM
    PM -->|"Alert rules<br/>evaluation"| AM

    style DAP fill:#e8f4fd,stroke:#1a73e8
    style Git fill:#f0f0f0,stroke:#666
    style AM fill:#fff3e0,stroke:#e65100
```

### 1.2 Internal Architecture

```mermaid
graph TB
    subgraph Cluster["Kind Cluster: dynamic-alerting-cluster"]
        subgraph TenantA["Namespace: db-a (Tenant A)"]
            ExpA["Tenant A Exporter<br/>(MariaDB, Redis, etc.)"]
        end

        subgraph TenantB["Namespace: db-b (Tenant B)"]
            ExpB["Tenant B Exporter<br/>(MongoDB, Elasticsearch, etc.)"]
        end

        subgraph Monitoring["Namespace: monitoring"]
            subgraph Config["ConfigMap Volume Mounts"]
                CfgDefault["_defaults.yaml<br/>(Platform Defaults)"]
                CfgTenantA["db-a.yaml<br/>(Tenant A Overrides)"]
                CfgTenantB["db-b.yaml<br/>(Tenant B Overrides)"]
            end

            subgraph Export["threshold-exporter<br/>(×2 HA Replicas)"]
                TE1["Replica 1<br/>port 8080"]
                TE2["Replica 2<br/>port 8080"]
            end

            subgraph Rules["Projected Volume<br/>Rule Packs"]
                RP1["prometheus-rules-mariadb"]
                RP2["prometheus-rules-postgresql"]
                RP3["prometheus-rules-kubernetes"]
                RP4["prometheus-rules-redis"]
                RP5["prometheus-rules-mongodb"]
                RP6["prometheus-rules-elasticsearch"]
                RP7["prometheus-rules-oracle"]
                RP8["prometheus-rules-db2"]
                RP9["prometheus-rules-clickhouse"]
                RP10["prometheus-rules-kafka"]
                RP11["prometheus-rules-rabbitmq"]
                RP12["prometheus-rules-jvm"]
                RP13["prometheus-rules-nginx"]
                RP14["prometheus-rules-operational"]
                RP15["prometheus-rules-platform"]
                RP16["prometheus-rules-liveness"]
            end

            Prom["Prometheus<br/>(Scrape: TE, Rule Evaluation)"]
            AM["Alertmanager<br/>(Routing, Dedup, Grouping)"]
            Slack["Slack / Email<br/>(Notifications)"]
        end
    end

    Git["Git Repository<br/>(Source of Truth)"]
    Scanner["Directory Scanner<br/>(conf.d/)"]

    Git -->|Pull| Scanner
    Scanner -->|Hot-reload<br/>SHA-256 hash| Config
    Config -->|Mount| Export
    ExpA -->|Scrape| Prom
    ExpB -->|Scrape| Prom
    Config -->|Load YAML| TE1
    Config -->|Load YAML| TE2
    TE1 -->|Expose metrics| Prom
    TE2 -->|Expose metrics| Prom
    Rules -->|Mount| Prom
    Prom -->|Evaluate rules<br/>group_left matching| Prom
    Prom -->|Fire alerts| AM
    AM -->|Route & Deduplicate| Slack
```

**Architecture highlights:**
1. **Directory Scanner** scans the `conf.d/` directory, automatically discovering `_defaults.yaml` and tenant configuration files
2. **threshold-exporter × 2 HA Replicas** read ConfigMap and output three-state Prometheus metrics
3. **Projected Volume** mounts 16 independent rule packs, zero PR conflicts, each team independently owns their rules
4. **Prometheus** uses `group_left` vector matching to join with user thresholds, achieving O(M) complexity (vs traditional O(M×N): fixed M rules vs N×M linear growth)

### 1.3 Customer Migration & GitOps Governance Pipeline (Day-0 / Day-1 / Day-2)

The customer migration pipeline strings together three lifecycle phases — "Day-0 import existing PromRule corpus", "Day-1 GitOps PR governance", "Day-2 runtime hot-reload" — into an end-to-end flow that runs offline, in air-gapped environments, and with independently-verifiable supply-chain provenance. The per-tenant `migrate` migrates rules verbatim into a migrated rule file, loaded by the Prometheus that scrapes the raw metrics (or the federation edge); on the conf.d side only the cutover lives (`_routing_migrated`, [#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)):

```mermaid
graph LR
    subgraph Day0["Day-0: Customer Migration"]
        PR["PromRule corpus<br/>(CRD / YAML)"] -->|da-parser| JSON["Canonical JSON<br/>+ prom_portable flag"]
        PR -->|per-tenant migrate| MIG["migrated rule file<br/>(.migration/migrated/&lt;id&gt;/rules.yml)"]
    end

    subgraph Day1["Day-1: GitOps Governance"]
        MIG -->|the customer PR| PR2["conf.d PR<br/>(_defaults.yaml + &lt;id&gt;.yaml)"]
        PR2 -->|da-guard CI gate| LINT["sticky PR comment<br/>(Schema / Cardinality / Redundant-override<br/>+ route generator: Routing)"]
    end

    subgraph Day2["Day-2: Runtime"]
        LINT -->|Merge| GIT["Git repo (conf.d/)"]
        GIT -->|ArgoCD / Flux| CM["ConfigMap"]
        CM -->|dual-hash hot-reload| TE["threshold-exporter"]
    end

    style Day0 fill:#fff3e0,stroke:#d6b656
    style Day1 fill:#e8f4fd,stroke:#1a73e8
    style Day2 fill:#e8f5e9,stroke:#43a047
```

**Full-lifecycle governance features:**
- **Zero vendor lock-in**: the migration tooling keeps a "still-portable-to-Prom" marker per rule, so customers retain visibility into the subset that can return to Prometheus even after migrating to VictoriaMetrics.
- **CI gates report cleanly**: da-guard's Schema / Cardinality / redundant-override checks, plus Routing judged by the route generator in the same workflow (da-guard no longer judges routing since [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)), post as a sticky PR comment (the same comment updates in place — no spam) + retained artifacts.
- **Three delivery paths**: Docker image / multi-arch static binary / air-gapped tar — every path is cosign-keyless-signed + SBOM (SPDX / CycloneDX); customers verify supply-chain in one command via `make verify-release`.

---

## Design Concepts Overview

> For business value, ROI, and fit assessment, see the [Decision-Maker's Guide](getting-started/for-decision-makers.en.md); this page focuses on the technical mechanism.

The table below indexes the **core design concepts** (timeless capabilities, not a per-release delivery list; version history in [§5](#5-roadmap)). Each has a standalone spoke document:

| Design Concept | Business impact | Technical mechanism | Details |
|--------|------|------|------|
| **Config-Driven Architecture** | Zero extra rule cost per new tenant; for rule-pack-covered metrics, onboarding is one YAML file (migration time for complex/topology metrics: see the [Migration Guide](migration-guide.en.md)) | Three-state config, Directory Scanner, hierarchical `conf.d/` (ADR-200), `_defaults.yaml` L0→L3 inheritance (ADR-201), dual-hash hot-reload | [config-driven.en.md](design/config-driven.en.md) |
| **Inheritance Engine** | Cleaner configs, less duplication, multi-layer default management | `_defaults.yaml` L0→L3 deep merge (ADR-201) + dual-hash (source + merged) precise hot-reload + debounce to absorb ConfigMap symlink rotation; flat and hierarchical `conf.d/` coexist (ADR-200) | [config-driven.en.md](design/config-driven.en.md) |
| **Multi-tier Severity** | Eliminates duplicate notifications; teams see only the highest priority | `_critical` suffix, Severity Dedup, Alertmanager inhibit | [config-driven.en.md](design/config-driven.en.md) |
| **Regex & Scheduled Thresholds** | Auto-widen thresholds off-hours, fewer false night alerts | Regex dimension matching, time-window scheduling (UTC), ResolveAt | [config-driven.en.md](design/config-driven.en.md) |
| **Three-State Operational Modes** | Zero alert noise during maintenance, auto-recovery without forgetting | Normal / Silent / Maintenance + auto-expiry | [config-driven.en.md](design/config-driven.en.md) |
| **Alert Routing** | Multi-channel delivery ensures critical alerts reach the right people | 6 receiver types, Timing Guardrails, Enforced Routing | [config-driven.en.md](design/config-driven.en.md) |
| **Tenant API** | Domain experts self-serve without YAML knowledge | Commit-on-write + RBAC hot-reload + PR write-back + effective-config endpoint (inheritance applied) | [config-driven.en.md](design/config-driven.en.md) |
| **Rule Packs** | Zero PR conflicts for cross-team parallel development | One Projected Volume source per pack + three-part structure + bilingual annotations | [rule-packs.en.md](design/rule-packs.en.md) |
| **Customer Migration Pipeline** | Existing PromRule corpus → `conf.d/`; anti-vendor-lock-in; zero orphan-tenant risk | Migration chain (parse → per-tenant `migrate` → conf.d PR → Dangling Defaults Guard). Diagram in [§1.3](#13-customer-migration--gitops-governance-pipeline-day-0--day-1--day-2) | [migration-toolkit-installation.en.md](migration-toolkit-installation.en.md) |
| **Performance Architecture** | Rule count does not grow with tenants; evaluation costs less than per-tenant copies | Pre-computed Recording Rules, O(M) complexity, Cardinality Guard | [benchmarks.en.md](benchmarks.en.md) |
| **High Availability (HA)** | A replica keeps serving during updates, and through a node failure when the two replicas are on different nodes | 2 replicas, PDB, `max by(tenant)` prevents double-counting | [high-availability.en.md](design/high-availability.en.md) |
| **Future Roadmap** | Permissions × observability loop × intelligence | Field-level RBAC, Auto-Discovery, DaC, Anomaly-Aware Threshold | [roadmap-future.en.md](design/roadmap-future.en.md) |

---

## 2. Core Design: Config-Driven Architecture

Config-Driven is the platform core: tenants and the platform only edit YAML, never write PromQL — built from three-state config + Directory Scanner + hierarchical inheritance + vector-matching rules. Topics group into four areas (full reference in [config-driven.en.md](design/config-driven.en.md)):

- **Config & inheritance**: three-state logic (custom value / omitted = default / disable — ⚠️ only for keys that HAVE a platform default; a key declared under `optional_overrides:` carries no platform value, so omitting it means no value at all), `conf.d/` Directory Scanner + SHA-256 hot-reload + incremental reload, `_defaults.yaml` L0→L3 inheritance, tenant↔namespace mapping (1:1 / N:1).
- **Alert semantics**: multi-tier severity (`_critical` suffix, `"value:severity"` syntax), regex dimension thresholds (`=~`), scheduled thresholds (UTC time windows, cross-midnight), three-state operational modes (Normal / Silent / Maintenance + Sentinel Alert).
- **Routing**: 6 receiver types (Webhook / Email / Slack / Teams / RocketChat / PagerDuty) + Timing Guardrails, Severity Dedup (Alertmanager inhibit), per-rule routing overrides, platform-enforced routing (NOC mandatory), Routing Profiles & domain policies (ADR-104).
- **Performance & self-service**: Pre-computed Recording Rules, O(M) complexity, Cardinality Guard, Tenant API (commit-on-write + RBAC hot-reload + Portal graceful degradation).

---

## 3. Projected Volume Architecture (Rule Packs) — Overview

The platform manages **16 independent rule packs**. Each Rule Pack is a self-contained three-part structure:

1. **Part 1: Normalization Recording Rules** — normalize raw metrics from different exporters
2. **Part 2: Threshold Normalization** — produces `tenant:alert_threshold:*` metrics for Alert Rule matching
3. **Part 3: Alert Rules** — actual alert conditions (with bilingual annotations)

**Advantages:** zero PR conflicts, team autonomy, reusable, independently testable. **Complete reference** in [rule-packs.en.md](design/rule-packs.en.md).

### Rules per Rule Pack

The table below is generated by `generate_rule_pack_stats.py` from the Rule Pack source YAML (guarded by the `rule-pack-stats-check` hook) — **do not edit by hand**. This section previously carried a hand-written "139 Recording + 99 Alert", while the real figures had long since moved to 166 / 161; generating the table stops the two from drifting apart again.

<!-- RULE_PACK_STATS_START -->
| Rule Pack | Exporter | Recording | Alert |
|-----------|----------|-----------|-------|
| mariadb | mysqld_exporter | 19 | 24 |
| postgresql | postgres_exporter | 15 | 18 |
| redis | redis_exporter | 17 | 20 |
| mongodb | mongodb_exporter | 11 | 13 |
| elasticsearch | elasticsearch_exporter | 16 | 17 |
| oracle | query-exporter | 15 | 13 |
| db2 | query-exporter | 18 | 13 |
| clickhouse | built-in /metrics | 20 | 15 |
| kafka | kafka_exporter | 12 | 8 |
| rabbitmq | built-in rabbitmq_prometheus | 16 | 13 |
| jvm | Micrometer / client_java / jmx_exporter | 12 | 10 |
| nginx | nginx-prometheus-exporter | 9 | 9 |
| blackbox | blackbox_exporter | 8 | 6 |
| kubernetes | cAdvisor + kube-state-metrics | 58 | 28 |
| liveness | threshold-exporter | 1 | 7 |
| operational | threshold-exporter | 0 | 3 |
| platform | threshold-exporter | 1 | 68 |
| **Total** | | **248** | **285** |
<!-- RULE_PACK_STATS_END -->


---

> 💡 **Interactive Tools**
>
> **Capacity Planning, Dependency Analysis & Validation**:
>
> - [Capacity Planner](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/capacity-planner.jsx) — Estimate cluster resource requirements (cardinality, replicas, memory)
> - [Dependency Graph](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/dependency-graph.jsx) — Visualize Rule Pack and recording rule dependencies
> - [PromQL Tester](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/promql-tester.jsx) — Test and validate PromQL queries
>
> See [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/) for more tools

---

## 4. High Availability Design

threshold-exporter uses a 2-replica + PodAntiAffinity + PodDisruptionBudget strategy, ensuring zero-downtime rolling updates and always keeping 1 replica serving Prometheus scrapes during maintenance. Recording rules use `max by(tenant)` to prevent HA double-counting.

### 4.1 Deployment Strategy

```yaml
replicas: 2
strategy:
  type: RollingUpdate
  rollingUpdate:
    maxUnavailable: 0    # Zero-downtime rolling update
    maxSurge: 1

affinity:
  podAntiAffinity:
    preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 100
        podAffinityTerm:
          topologyKey: kubernetes.io/hostname
```

**Features:**
- 2 replicas spread across different nodes
- During rolling update, always 1 replica available
- Kind single-node cluster: soft affinity allows bin-packing

### 4.2 Pod Disruption Budget

```yaml
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: threshold-exporter-pdb
spec:
  minAvailable: 1
  selector:
    matchLabels:
      app: threshold-exporter
```

**Guarantee:** Always 1 replica serving Prometheus scrapes, even during active maintenance

**What is guaranteed, and how to handle the alerts**: [High availability design](design/high-availability.en.md)

---

## 5. Roadmap

> Version history (what each of v2.7.0 → v2.9.0 delivered) is in the [CHANGELOG](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md); this section is forward-looking only.

**Current (the capability backbone delivered in v2.9.0)**: tenant self-service alerting (Custom Alerts — platform-authored recipes, no PromQL) + Tenant Federation (read-path proxy + 2-tier policy + key rotation + offboarding) + write-plane single-writer resilience + platform log aggregation.

**v2.10.0 in planning**: tenant federation deepening × reactive hardening continuation. Directions in the live milestone [v2.10.0](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/3).

**Long-term exploration**:

- **Intelligence**: Anomaly-Aware Threshold, Log-to-Metric Bridge.
- **Decoupling & integration**: Multi-Format Export, CRD, ChatOps.
- **Fine-grained permissions**: Field-level RBAC, Tenant Auto-Discovery.
- **Deep water (defer-with-trigger)**: write-path QoS lanes, the observer effect of reconciliation, a PromQL sandbox — acted on only when trigger conditions are met, to avoid premature investment.

**Complete roadmap** in [roadmap-future.en.md](design/roadmap-future.en.md).

---

## 6. ADR Index (Architecture Decision Records)

> The ADR index table is generated by `scripts/tools/dx/generate_adr_index.py`; the English copy is on the [ADR overview page](adr/README.en.md). ADR source files live in [`docs/adr/`](adr/); every ADR has an `.en.md` translation.

ADR file naming: `NNN-kebab-case.md` (ZH) + `NNN-kebab-case.en.md` (EN). Status is recorded in each ADR's `## Status` (`## 狀態` in ZH) section. To refresh the auto-rendered table after editing an ADR, run `make adr-index`; CI / pre-commit `adr-index-check` blocks merges with stale tables.

---

## Appendix A: Role & Tool Quick Reference

> See [CLI Reference](cli-reference.md) for detailed tool usage.
