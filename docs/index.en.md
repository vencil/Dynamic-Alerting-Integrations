---
title: "Dynamic Alerting Platform — Home"
description: "Enterprise-grade Multi-Tenant Dynamic Alerting for Kubernetes"
tags: [home, overview]
audience: [all]
version: v2.9.0
lang: en
---

# Dynamic Alerting Platform

> **Language / 語言：** **English (Current)** | [中文](./index.md)

<!-- This is the MkDocs site homepage (EN). For the GitHub repo README, see ../README.en.md -->

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

Config-driven multi-tenant alerting for Prometheus. Rule count stays fixed at O(M) regardless of tenant count — tenants write YAML, not PromQL.

> **One set of alert rules for every tenant: a new tenant adds one YAML file, not more rules.**

---

## Try It Locally (No Kubernetes)

One command spins up the whole platform on your laptop — watch a real alert fire in ~1 minute. `⏱️ <1 min · 🟢 Docker only`. Full walkthrough: [`try-local/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md).

```mermaid
graph LR
    A([Tenant]) -->|UI actions| B(da-portal)
    B -->|Payload| C(tenant-api)
    C -->|Git commit| D[(Text / YAML Configs)]
    E([Platform Engineer]) -->|operate / deploy| C
    E -->|deploy| F(threshold-exporter)
    D --> F
    G([Domain Expert]) -->|CI gate| H(da-tools)
    H -. validate .-> D
```

> **Collaboration loop:** Tenants raise changes via `da-portal` → Platform Engineers land them safely as Git / plain text → Domain Experts guard the monitoring budget (cardinality) with `da-tools` in CI.

Which one to try? **Tenant → da-portal** · **Platform Engineer → tenant-api + threshold-exporter** · **Domain Expert → da-tools**

---

## Quick Start by Role

<div class="grid cards" markdown>

- **:material-rocket: Platform Engineers**

    Deploy & operate the platform. [**Get Started →**](getting-started/for-platform-engineers.en.md)

    HA architecture, Helm integration, Prometheus/Alertmanager routing.

- **:material-database: Domain Experts**

    Define monitoring standards. [**Get Started →**](getting-started/for-domain-experts.en.md)

    Rule packs, baseline discovery, custom governance.

- **:material-account-multiple: Tenants**

    Onboard & configure thresholds. [**Get Started →**](getting-started/for-tenants.en.md)

    `da-tools scaffold`, YAML config, zero PromQL.

</div>

Not sure which role? Try the [Getting Started Wizard](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx).

---

## Why It's Different

The traditional approach needs one rule set per tenant (100 tenants × 50 rules = 5,000 expressions). This platform uses Prometheus `group_left` vector matching, so **a single rule covers every tenant and the rule count stays fixed regardless of tenant count** — tenants declare YAML thresholds only, zero PromQL.

- **How it works & before/after comparison** → [Architecture & Design](architecture-and-design.en.md)
- **Performance data** (measured rule evaluation time, memory and alert latency) → [Benchmarks](benchmarks.en.md)
- **Full metrics table, platform capabilities & design decisions (ADRs)** → [Architecture & Design](architecture-and-design.en.md) · [GitHub README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/README.en.md#platform-capabilities)

---

## Documentation Map

| Document | For | Topic |
|----------|-----|-------|
| [Architecture & Design](architecture-and-design.en.md) | Platform Engineers | Core design, HA, Rule Packs |
| [Migration Guide](migration-guide.en.md) | DevOps, Tenants | Onboarding flow, AST engine |
| [Governance & Security](governance-security.en.md) | Compliance, Leads | Three-layer governance, audit |
| [Benchmarks](benchmarks.en.md) | Platform Engineers | Performance data & methodology |
| Alerting best-practices series | SREs, Domain Experts, Tenants | [Design fundamentals](alerting-design-fundamentals.en.md) (what to alert on) · [SLOs & error budgets](alerting-slo-error-budget.en.md) (how strict) · [Actions & idempotency](alerting-best-practices.en.md) (is the action itself sound?) |
| Integration guides | Platform Engineers | [BYO Prometheus](integration/byo-prometheus-integration.en.md) · [Connect your own Alertmanager](integration/byo-alertmanager-integration.en.md) · [Several clusters](integration/federation-integration.en.md) · [GitOps deployment](integration/gitops-deployment.en.md) · [Git platform sign-in and write-back](integration/tenant-api-git-platform.en.md) |
| [Rule Packs](rule-packs/README.md) | All | Pack overview + [Alert Reference](rule-packs/ALERT-REFERENCE.md) |
| [Scenarios](scenarios/) | All | 9 hands-on scenarios |
| [Troubleshooting](troubleshooting.en.md) | All | Common issues & solutions |

Full doc map: [doc-map.md](internal/doc-map.en.md) · Tool map: [tool-map.md](internal/tool-map.en.md)
