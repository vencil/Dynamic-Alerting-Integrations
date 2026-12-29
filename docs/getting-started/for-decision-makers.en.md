---
title: "Decision-Maker Evaluation Guide"
tags: [getting-started, evaluation]
audience: [decision-maker]
lang: en
---
# Decision-Maker Evaluation Guide

> **Language / 語言：** [中文](./for-decision-makers.md) | **English (Current)**

For whoever decides whether to adopt: what it solves, what you gain, what it costs, whether it fits you and how mature it is today. No technical background needed.

## What it solves

When many teams share one monitoring system, the usual approach is to copy a set of alert rules for each team (a "tenant" below). As tenants grow:

- **The platform team becomes the bottleneck**: even changing one number waits for someone to edit a rule.
- **The copies drift apart**: the same alert exists many times, a fix reaches one copy and misses another, and some get noisy while others stay silent.
- **Cost follows the tenant count**: each new tenant brings another full set of rules to maintain and evaluate.

This platform separates the rules from the numbers: there is one set of rules, and each tenant writes only its own numbers.

```mermaid
graph LR
    subgraph before["One copy each"]
        A1["Tenant A"] --> R1["Rules A"]
        B1["Tenant B"] --> R2["Rules B"]
        C1["Tenant C"] --> R3["Rules C"]
    end
    subgraph after["This platform"]
        A2["Numbers of tenant A"] --> R["One set of rules"]
        B2["Numbers of tenant B"] --> R
        C2["Numbers of tenant C"] --> R
    end
    R2 ~~~ B2
```

## What you gain

| You care about | You get | Evidence |
|---|---|---|
| Maintenance cost | A new tenant adds no rules; one rule change reaches every tenant | [Measured below](#what-one-set-of-rules-saves) |
| Time to onboard | For services a rule pack covers, a new tenant gets alerts by adding one settings file | [Technologies covered](../rule-packs/README.md) |
| The platform team's time | Tenants change their own numbers and add alerts from templates without learning a query language; the platform team reviews and deploys | [What tenants can do](for-tenants.en.md#common-operations) |
| Audit | Every settings change is a Git record: who changed what, and a way back | [Governance and security](../governance-security.en.md) |
| A way out | MIT license; the rules are standard Prometheus rules and the settings are YAML files in your own Git | [Rule pack sources](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/rule-packs) |

### What one set of rules saves

<!-- RULE_SCALE_VALUE_START -->

| 100 tenants, the same alerts | One copy per tenant | One shared set (this platform) |
|---|---:|---:|
| Rules to maintain | 11,300 | 113 |
| One evaluation round | 1,399 ms | 57 ms |
| Prometheus memory | 223 MiB | 181 MiB |

Measured on synthetic data (2026-12-29), not in a customer environment. The largest run had 2,500 tenants on 4 CPUs: with an evaluation every 15 s, none was missed, also with every database down.

<!-- RULE_SCALE_VALUE_END -->

On 2 CPUs, 2,500 tenants with every database down did miss evaluations. For the measurement conditions and other sizes, see [Benchmarks](../benchmarks.en.md).

## What it costs

- **Prerequisite**: you already run Prometheus or a compatible system, and every piece of monitoring data shows which tenant it belongs to.
- **One more service to operate**: the platform adds a service to your cluster that hands the tenants' numbers to Prometheus. To give tenants a web interface, you also install the management UI and API.
- **Existing rules have to move**: you can bring them in unchanged, compare old and new side by side, then decide whether to switch to the platform's rules. See the [Migration Guide](../migration-guide.en.md).
- **Deployment has to follow Git**: a settings change takes effect after review, merge and deployment, not the moment someone presses save.

## Does it fit you

| A good fit | Not a good fit |
|---|---|
| You manage alerts for many tenants or teams | You have one tenant, or few rules |
| You want tenant self-service with review and a record | Your monitoring is outside the Prometheus ecosystem |
| Your settings live in Git, or will | You need a change to take effect instantly |

## Maturity

| Status | Capability |
|---|---|
| Ready for production | Rule engine, tenants' own alerts, settings written through Git |
| Deployable, not formally released | Tenant federation: tenants pull their own metrics back into their own monitoring ([details](../integration/tenant-federation.md)) |

Also weigh these:

- **There is no public customer case yet.** The scale and performance numbers come from synthetic data; verify with your own data before adopting.
- **The published v2.9.0 is not enough**: the current way to deploy needs newer images and charts, so until the next release an engineer has to build from source. See [GitOps deployment](../integration/gitops-deployment.en.md) and [the management UI's chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.en.md). <!-- image-caveat: v2.9.0 -->
- **Supply-chain proof does not cover every component yet**: the release files of da-tools, the checking and migration toolkit, come with signatures and a software bill of materials (SBOM), which you can [verify yourself](../migration-toolkit-installation.en.md); the threshold-exporter, tenant-api and da-portal images are not signed today. <!-- image-caveat: v2.9.0 -->

Every design trade-off has a [decision record](../adr/README.en.md); changes per version are in the [CHANGELOG](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md).

## Next steps

1. **See it run**: ask an engineer to [try it locally](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md); it needs only Docker.
2. **Hand it to the technical team**: [Platform Engineer guide](for-platform-engineers.en.md), [choosing a deployment path](decision-matrix.en.md).
3. **You already have alert rules**: [choose a migration route](../migration-guide.en.md).
