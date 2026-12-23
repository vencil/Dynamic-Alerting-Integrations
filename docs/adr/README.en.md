---
title: "Architecture Decision Records (ADR)"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: en
---

# Architecture Decision Records (ADR)

> **Language / 語言：** **English (Current)** | [中文](README.md)

This directory contains Architecture Decision Records (ADRs) for the Multi-Tenant Dynamic Alerting platform. Each ADR documents the background, option evaluation, and long-term impact of a specific design decision.

## Quick Guide

New here? Pick based on your needs:

- **How an alert is raised and held back**: [103 severity dedup and tenant silence](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md), [106 how the alerting system notices its own death](./106-alerting-plane-self-liveness.en.md), [107 alerts during maintenance](./107-alerts-during-planned-maintenance-and-operations.en.md)
- **Tenants want their own alerts, or one threshold split by version**: [105 the custom alert engine](./105-custom-alert-engine.en.md), [102 version-aware thresholds](./102-version-aware-thresholds-via-a-version-label.en.md), [110 who owns the partitions of a shared database](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)
- **How config files are organized, whom a change affects, how it reaches the cluster**: [200 the conf.d hierarchy](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md), [201 level-by-level defaults](./201-conf-d-defaults-are-inherited-level-by-level.en.md), [203 config is parsed once](./203-conf-d-is-parsed-once.en.md), [207 split into immutable ConfigMaps](./207-configuration-split-into-immutable-configmaps.en.md)
- **Where a change made in the Portal is written, and who may make it**: [301 tenant config written back to Git](./301-tenant-api-writes-tenant-config-back-to-git.en.md), [300 runtime state](./300-runtime-state-lives-in-a-configmap-state-store.en.md), [304 one writer](./304-tenant-api-has-exactly-one-writer.en.md), [305 caller identity](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)
- **Preparing to deploy: ConfigMap or Operator, one cluster or several**: [403 the Operator path](./403-operator-native-integration-path.en.md), [401 multi-cluster deployment](./401-multi-cluster-deployment.en.md), [402 tenant mapping](./402-tenant-mapping-topologies.en.md)
- **Tenants pull their own metrics or query their own logs**: [404 pulling metrics back](./404-tenants-pull-their-own-metrics-back.en.md), [405 querying logs](./405-tenants-query-their-own-logs-on-the-platform.en.md), [406 detecting an undone token revocation](./406-detecting-a-silently-undone-federation-token-revocation.en.md)
- **Which measurements a rule pack or performance change goes through**: [109 fault-injection validation](./109-fault-injection-validation-of-alert-rules.en.md), [502 nightly performance monitoring](./502-nightly-performance-monitoring-uses-paired-interleaved-measurement.en.md), [503 the acceptance ledger](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md)
- **Changing Portal styles**: [500 styling rules](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.en.md)

## ADR Index

> Auto-generated: `scripts/tools/dx/generate_adr_index.py` renders this from each ADR's frontmatter and `## 狀態` (status) block, grouped by topic; the symbol before a status is derived from its name, so an ADR does not write it. Run `make adr-index` after changing an ADR. For each ADR's context, options and trade-offs, read the ADR itself.

## Adding an ADR

```bash
make adr-new TOPIC=<topic> TITLE="<English title>" TITLE_ZH="<Chinese title>"
```

Numbers are grouped by topic; the ranges and the highest number issued so far are kept in [`topics.yaml`](topics.yaml): `alerting` 100–199 (alerting rules and notification), `config` 200–299 (config tree and delivery), `tenant-api` 300–399, `deployment` 400–499 (deployment, multi-cluster and tenant federation), `engineering` 500–599 (portal and engineering flow). `make adr-new` takes the topic's next number, writes the Chinese and English skeletons, and updates the ADR index, the planning index and the doc map. Numbers are **never reused**: once an ADR is deleted or merged, its number is not issued again; `adr-index-check` blocks a `topics.yaml` whose counter is lower than at the comparison base, and a number that no ADR holds at that base yet is not above its counter there (an ADR that was merged or retired, issued again; numbers below 100 are the retired old numbering and never new). The comparison base is the merge base with `$LINT_DIFF_BASE` (else `origin/$GITHUB_BASE_REF`, else `origin/main`); on a branch behind main, a number main issued and retired after the branch point is not at that base and the local check cannot catch it, so merge the latest main first.

The `adr-index-check` pre-commit hook checks:

- one number belongs to one ADR;
- its file is named `<number>-<slug of the English title's main clause>.md` (up to the first colon, comma or semicolon followed by a space, spaced dash, or opening parenthesis); when a change to the English title changes its slug, run `make adr-move FROM=ADR-n TO=ADR-n`, which renames the files after the new title and rewrites the references (the files must be `git add`ed first), then run the regeneration commands it prints at the end;
- both the Chinese and the English file exist;
- `## 狀態` is one line: `**Accepted**（2026-12-20）`, optionally followed by `→ ADR-NNN` once superseded. A revision is written into the section it changes; its history lives in git and the CHANGELOG;
- frontmatter `status:`, `## 狀態` and the English `## Status` name one status (the frontmatter takes a lowercase value such as `proposed` or `accepted`).

`adr-section-refs` checks the whole repository: an `ADR-NNN` that names no ADR, or a section that ADR does not have, is refused. `CHANGELOG.md` keeps the numbers of its time and is not checked at all (fragments in `changelog.d/` are).

<!-- ADR_INDEX_START -->
**Alerting rules and notification (100–199)**

| ADR | Title | Status |
|-----|------|------|
| ADR-100 | [Gauge ratio recipe](./100-gauge-ratio-recipe.en.md) | ✅ Accepted |
| ADR-101 | [Change recipe](./101-change-recipe.en.md) | ✅ Accepted |
| ADR-102 | [Version-aware thresholds via a version label](./102-version-aware-thresholds-via-a-version-label.en.md) | ✅ Accepted |
| ADR-103 | [Notification-Layer Inhibition for Severity Dedup and Tenant Silence](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) | ✅ Accepted |
| ADR-104 | [Cross-Domain Routing Profiles and Domain Policies](./104-cross-domain-routing-profiles-and-domain-policies.en.md) | ✅ Accepted |
| ADR-105 | [Custom alert engine — tenants pick a recipe and fill in parameters, the platform compiles the rules](./105-custom-alert-engine.en.md) | ✅ Accepted |
| ADR-106 | [Alerting-Plane Self-Liveness — Detecting When the Alerting System Itself Dies](./106-alerting-plane-self-liveness.en.md) | ✅ Accepted |
| ADR-107 | [Alerts During Planned Maintenance and Operations — No Suppression Subsystem, No Machine-Callable Silence Endpoint](./107-alerts-during-planned-maintenance-and-operations.en.md) | ✅ Accepted |
| ADR-108 | [Cross-tenant query isolation for tenant custom alerts: neutralized at the compile-time boundary, evaluation-time ruler isolation deferred](./108-cross-tenant-query-isolation-for-tenant-custom-alerts.en.md) | ✅ Accepted |
| ADR-109 | [Fault-injection validation of alert rules: for migrations, and as the regression measurement of the shipped rule packs](./109-fault-injection-validation-of-alert-rules.en.md) | ✅ Accepted |
| ADR-110 | [The owner of a shared database hands its partitions to other tenants; rules move the tenant with a join at evaluation time](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md) | ✅ Accepted |
| ADR-111 | [Endpoint probes: tenants' endpoints are probed by blackbox_exporter and judged by a shipped rule pack](./111-endpoint-probes.en.md) | ✅ Accepted |

**Config tree and delivery (200–299)**

| ADR | Title | Status |
|-----|------|------|
| ADR-200 | [conf.d/ Directory Hierarchy + Mixed Mode + Migration Strategy](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md) | ✅ Accepted |
| ADR-201 | [conf.d Defaults Are Inherited Level by Level, Tenant Files Hold Only Differences, and Two Hashes Tell Whom a Change Affects](./201-conf-d-defaults-are-inherited-level-by-level.en.md) | ✅ Accepted |
| ADR-202 | [Single Source for the Legal Tenant-ID Character Set](./202-single-source-for-the-legal-tenant-id-character-set.en.md) | ✅ Accepted |
| ADR-203 | [conf.d Is Parsed Once — Go Reads the YAML, the Generator Judges Routing and Policy](./203-conf-d-is-parsed-once.en.md) | ✅ Accepted |
| ADR-204 | [config-diff Compares Rendered Output](./204-config-diff-compares-rendered-output.en.md) | ✅ Accepted |
| ADR-205 | [Keys No Reader Reads Are Judged by Measurement; Reserved Keys Are Declared in One Registry](./205-keys-no-reader-reads-are-judged-by-measurement.en.md) | ✅ Accepted |
| ADR-206 | [Configuration decided by an instant takes the instant from its caller; the config library reads no wall clock](./206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.en.md) | ✅ Accepted |
| ADR-207 | [Configuration split into immutable ConfigMaps, changed by a rolling restart](./207-configuration-split-into-immutable-configmaps.en.md) | ✅ Accepted |

**tenant-api (300–399)**

| ADR | Title | Status |
|-----|------|------|
| ADR-300 | [Runtime state lives in a ConfigMap state store](./300-runtime-state-lives-in-a-configmap-state-store.en.md) | ✅ Accepted |
| ADR-301 | [tenant-api Writes Tenant Config Back to Git, by Direct Commit or by PR](./301-tenant-api-writes-tenant-config-back-to-git.en.md) | ✅ Accepted |
| ADR-302 | [Multi-Tenant Grouping Architecture](./302-multi-tenant-grouping-architecture.en.md) | ✅ Accepted |
| ADR-303 | [Dev Auth Bypass: Five-Layer Containment](./303-dev-auth-bypass.en.md) | ✅ Accepted |
| ADR-304 | [tenant-api Has Exactly One Writer; Reads Can Scale Horizontally](./304-tenant-api-has-exactly-one-writer.en.md) | ✅ Accepted |
| ADR-305 | [tenant-api establishes caller identity only inside its own pod; human identity is never relayed over the network](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) | ✅ Accepted |

**Deployment, multi-cluster and tenant federation (400–499)**

| ADR | Title | Status |
|-----|------|------|
| ADR-400 | [OCI Registry over ChartMuseum](./400-oci-registry-over-chartmuseum.en.md) | ✅ Accepted |
| ADR-401 | [Multi-Cluster Deployment](./401-multi-cluster-deployment.en.md) | ✅ Accepted |
| ADR-402 | [Tenant Mapping Topologies (1:1, N:1)](./402-tenant-mapping-topologies.en.md) | ✅ Accepted |
| ADR-403 | [Operator-Native Integration Path](./403-operator-native-integration-path.en.md) | ✅ Accepted |
| ADR-404 | [Tenants Pull Their Own Metrics Back — An Off-the-Shelf Label-Injecting Proxy, Not a Custom Endpoint](./404-tenants-pull-their-own-metrics-back.en.md) | ✅ Accepted |
| ADR-405 | [Tenants Query Their Own Logs on the Platform — The Platform Owns Query Authorization; Log Ingestion Is Bound by a Contract](./405-tenants-query-their-own-logs-on-the-platform.en.md) | ✅ Accepted |
| ADR-406 | [Detecting a Silently Undone Federation Token Revocation — Reconciling Against an Out-of-Cluster Log](./406-detecting-a-silently-undone-federation-token-revocation.en.md) | ✅ Accepted |

**Portal and engineering flow (500–599)**

| ADR | Title | Status |
|-----|------|------|
| ADR-500 | [Portal styles use only design tokens and only `[data-theme]` themes, and ESLint lets existing violations only shrink](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.en.md) | ✅ Accepted |
| ADR-501 | [One source for planning items: each item carries its own frontmatter, the index is generated](./501-one-source-for-planning-items.en.md) | ✅ Accepted |
| ADR-502 | [Nightly performance monitoring uses paired interleaved measurement, not a sliding cross-night anchor](./502-nightly-performance-monitoring-uses-paired-interleaved-measurement.en.md) | ✅ Accepted |
| ADR-503 | [Deliberate performance costs go into an in-repo acceptance ledger, which the bench gates check against measurements](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md) | ✅ Accepted |

<!-- ADR_INDEX_END -->

---

## Related Documents

- [`docs/architecture-and-design.en.md`](../architecture-and-design.en.md) — Complete architecture design
- [`docs/getting-started/for-platform-engineers.en.md`](../getting-started/for-platform-engineers.en.md) — Platform engineer quick start guide
