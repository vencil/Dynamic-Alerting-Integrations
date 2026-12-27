---
title: "Dynamic Alerting Platform — Home"
description: "A multi-tenant alerting platform on Prometheus: one set of alert rules serves every tenant, and each tenant writes its own thresholds in one YAML file"
tags: [home, overview]
audience: [all]
version: v2.9.0
lang: en
---
# Dynamic Alerting Platform

> **Language / 語言：** **English (Current)** | [中文](./index.md)

<!-- MkDocs site home. For the GitHub repo README see ../README.en.md -->

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

> **One set of alert rules for every tenant: a new tenant adds one YAML file, not more rules.**

A multi-tenant alerting platform for Prometheus users. The platform maintains the rules; tenants fill in numbers and never touch PromQL.

**See it run first**: [try it on your machine](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md). It needs only Docker, and you will see an alert really fire.

---

## Start from your role

<div class="grid cards" markdown>

- **:material-account-multiple: Tenant**

    Tune thresholds, set notifications, enter maintenance. [**Start →**](getting-started/for-tenants.en.md)

- **:material-rocket: Platform engineer**

    Deploy, connect monitoring, run it day to day. [**Start →**](getting-started/for-platform-engineers.en.md)

- **:material-database: Domain expert (DBA)**

    Read, tune and add alert rules. [**Start →**](getting-started/for-domain-experts.en.md)

- **:material-chart-line: Decision maker**

    What it solves, and whether it fits you. [**Start →**](getting-started/for-decision-makers.en.md)

</div>

Not sure where to start? Answer two questions in the [Getting Started Wizard](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx).

---

## How it works

```mermaid
graph LR
    T([Tenant]) -->|sets thresholds| C[(conf.d<br/>YAML in Git)]
    C --> E[threshold-exporter]
    E -->|threshold metrics| P[Prometheus]
    R([Domain expert]) -->|maintains rules| K[Rule Pack]
    K --> P
    P -->|alerts| A[Alertmanager]
    A -->|notifications| T
```

Traditionally each tenant has its own rules: 100 tenants with 50 each make 5,000. Here each rule uses Prometheus's `group_left` to compare every tenant with its own threshold at once, so the number of rules does not grow with the number of tenants.

Follow it with real numbers: [The journey of one threshold](adr/threshold-journey.en.md). Measured performance: [Benchmarks](benchmarks.en.md).

---

## Find a document by goal

| I want to | Look here |
|---|---|
| Connect the monitoring I have | [Integration guides](integration/README.en.md) |
| Deploy configuration from Git | [GitOps deployment](integration/gitops-deployment.en.md), [Git platform sign-in and write-back](integration/tenant-api-git-platform.en.md) |
| Bring existing alert rules in | [Migration guide](migration-guide.en.md) |
| Look up the alerts there are | [Rule Packs](rule-packs/README.md), [alert reference](rule-packs/ALERT-REFERENCE.en.md) |
| Design good alerts | [What to alert on](alerting-design-fundamentals.en.md), [how strict to be](alerting-slo-error-budget.en.md), [what to do when it fires](alerting-best-practices.en.md) |
| Practise | [Hands-on lab](getting-started/hands-on-lab.en.md), [interactive tools](interactive-tools.en.md) |
| Manage many tenants | [splitting conf.d into directories](integration/conf-d-directories.en.md), [tenant onboarding to offboarding](integration/tenant-lifecycle.en.md) |
| Look up commands and terms | [CLI reference](cli-reference.en.md), [Glossary](glossary.en.md) |
| Understand the design and security | [Architecture & Design](architecture-and-design.en.md), [Governance & Security](governance-security.en.md) |
| Solve a problem | [Troubleshooting](troubleshooting.en.md) |
