---
title: "Architecture Decision Records (ADR)"
tags: [adr, architecture]
audience: [platform-engineers]
lang: en
---

# Architecture Decision Records (ADR)

> **Language / 語言：** **English (Current)** | [中文](README.md)

This directory contains Architecture Decision Records (ADRs) for the Multi-Tenant Dynamic Alerting platform. Each ADR documents the background, option evaluation, and long-term impact of a specific design decision.

## Reading order

New here? Start with [The Journey of One Threshold](./threshold-journey.en.md): it follows one number from the config file to the notification, so you can place each ADR on the road. Then read in the order below: from what a tenant is to who receives an alert, then how configuration is changed, how the platform is deployed and how tenants get their own data back. To learn about one area only, start at its section; every ADR can be read on its own. A number identifies an ADR and says nothing about order; if you already know which one you want, use the index further down.

> Auto-generated: the order and the text of each section are kept under `reading:` in [`topics.yaml`](topics.yaml); run `make adr-index` after changing it. The site's sidebar and its previous/next links follow the same order.

<!-- ADR_READING_START -->
### 1. Tenants and their configuration

Everything on the platform belongs to a tenant, so start here: how monitoring data is assigned to a tenant and what a tenant may be called. Next come where a tenant's config files live and how defaults are inherited from the levels above, and finally who reads those files.

1. [ADR-402 Tenant Mapping Topologies (1:1, N:1)](./402-tenant-mapping-topologies.en.md)
2. [ADR-202 Single Source for the Legal Tenant-ID Character Set](./202-single-source-for-the-legal-tenant-id-character-set.en.md)
3. [ADR-200 conf.d/ Directory Hierarchy + Mixed Mode + Migration Strategy](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)
4. [ADR-201 conf.d Defaults Are Inherited Level by Level, Tenant Files Hold Only Differences, and Two Hashes Tell Whom a Change Affects](./201-conf-d-defaults-are-inherited-level-by-level.en.md)
5. [ADR-203 conf.d Is Parsed Once — Go Reads the YAML, the Generator Judges Routing and Policy](./203-conf-d-is-parsed-once.en.md)

### 2. From configuration to alerts

Once the configuration is read, a threshold becomes an alert by being compared with real metrics. First, how the built-in thresholds are split more finely (by version, by partition of a shared database). Then, how tenants add alerts the platform does not ship: the custom alert engine, two of its recipes, and how it keeps one tenant from reading another's data. The last one probes endpoints from the outside.

1. [ADR-102 Version-aware thresholds via a version label](./102-version-aware-thresholds-via-a-version-label.en.md)
2. [ADR-110 The owner of a shared database hands its partitions to other tenants; rules move the tenant with a join at evaluation time](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)
3. [ADR-105 Custom alert engine — tenants pick a recipe and fill in parameters, the platform compiles the rules](./105-custom-alert-engine.en.md)
4. [ADR-100 Gauge ratio recipe](./100-gauge-ratio-recipe.en.md)
5. [ADR-101 Change recipe](./101-change-recipe.en.md)
6. [ADR-108 Cross-tenant query isolation for tenant custom alerts: neutralized at the compile-time boundary, evaluation-time ruler isolation deferred](./108-cross-tenant-query-isolation-for-tenant-custom-alerts.en.md)
7. [ADR-111 Endpoint probes: tenants' endpoints are probed by blackbox_exporter and judged by a shipped rule pack](./111-endpoint-probes.en.md)
8. [ADR-112 Existing alert rules are compiled into one shared set keyed by namespace](./112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.en.md)

### 3. From alerts to people

A firing alert does not always have to disturb someone. In order: which notifications are folded together or silenced, where the rest are sent, what happens during planned maintenance, and who raises the alarm when the alerting system itself is down.

1. [ADR-103 Notification-Layer Inhibition for Severity Dedup and Tenant Silence](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md)
2. [ADR-104 Cross-Domain Routing Profiles and Domain Policies](./104-cross-domain-routing-profiles-and-domain-policies.en.md)
3. [ADR-107 Alerts During Planned Maintenance and Operations — No Suppression Subsystem, No Machine-Callable Silence Endpoint](./107-alerts-during-planned-maintenance-and-operations.en.md)
4. [ADR-106 Alerting-Plane Self-Liveness — Detecting When the Alerting System Itself Dies](./106-alerting-plane-self-liveness.en.md)

### 4. Changing configuration from the portal

So far configuration has been files; this part is about changing it from the portal or the API instead. First, where a change is written (configuration goes back to Git, operational records stay in the cluster). Then why there is only one writer, how the caller is identified, and how login is bypassed in development. Last, groups, for acting on many tenants at once.

1. [ADR-301 tenant-api Writes Tenant Config Back to Git, by Direct Commit or by PR](./301-tenant-api-writes-tenant-config-back-to-git.en.md)
2. [ADR-300 Runtime state lives in a ConfigMap state store](./300-runtime-state-lives-in-a-configmap-state-store.en.md)
3. [ADR-304 tenant-api Has Exactly One Writer; Reads Can Scale Horizontally](./304-tenant-api-has-exactly-one-writer.en.md)
4. [ADR-305 tenant-api establishes caller identity only inside its own pod; human identity is never relayed over the network](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)
5. [ADR-303 Dev Auth Bypass: Five-Layer Containment](./303-dev-auth-bypass.en.md)
6. [ADR-302 Multi-Tenant Grouping Architecture](./302-multi-tenant-grouping-architecture.en.md)

### 5. Deploying and scaling

Knowing how it works, see how it is installed: where the packages come from, whether rules are delivered as ConfigMaps or through the Operator, how configuration reaches the cluster, and finally how one platform serves several clusters.

1. [ADR-400 OCI Registry over ChartMuseum](./400-oci-registry-over-chartmuseum.en.md)
2. [ADR-403 Operator-Native Integration Path](./403-operator-native-integration-path.en.md)
3. [ADR-207 Configuration split into immutable ConfigMaps, changed by a rolling restart](./207-configuration-split-into-immutable-configmaps.en.md)
4. [ADR-401 Multi-Cluster Deployment](./401-multi-cluster-deployment.en.md)

### 6. Tenants reading their own data

Data has been flowing into the platform; this part gives it back to the tenants: pulling metrics into their own systems and querying logs on the platform. Both rely on tokens the platform issues, so the last one covers how a revocation that someone silently undid is detected.

1. [ADR-404 Tenants Pull Their Own Metrics Back — An Off-the-Shelf Label-Injecting Proxy, Not a Custom Endpoint](./404-tenants-pull-their-own-metrics-back.en.md)
2. [ADR-405 Tenants Query Their Own Logs on the Platform — The Platform Owns Query Authorization; Log Ingestion Is Bound by a Contract](./405-tenants-query-their-own-logs-on-the-platform.en.md)
3. [ADR-406 Detecting a Silently Undone Federation Token Revocation — Reconciling Against an Out-of-Cluster Log](./406-detecting-a-silently-undone-federation-token-revocation.en.md)

### 7. Appendix: for platform maintainers

Decisions that matter only when developing the platform itself; skip them if you use or deploy it. First, how the config tools judge right and wrong; then validating alert rules, portal styles, tracking planned work, and monitoring performance.

1. [ADR-204 config-diff Compares Rendered Output](./204-config-diff-compares-rendered-output.en.md)
2. [ADR-205 Keys No Reader Reads Are Judged by Measurement; Reserved Keys Are Declared in One Registry](./205-keys-no-reader-reads-are-judged-by-measurement.en.md)
3. [ADR-206 Configuration decided by an instant takes the instant from its caller; the config library reads no wall clock](./206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.en.md)
4. [ADR-109 Fault-injection validation of alert rules: for migrations, and as the regression measurement of the shipped rule packs](./109-fault-injection-validation-of-alert-rules.en.md)
5. [ADR-500 Portal styles use only design tokens and only `[data-theme]` themes, and ESLint lets existing violations only shrink](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.en.md)
6. [ADR-501 One source for planning items: each item carries its own frontmatter, the index is generated](./501-one-source-for-planning-items.en.md)
7. [ADR-502 Nightly performance monitoring uses paired interleaved measurement, not a sliding cross-night anchor](./502-nightly-performance-monitoring-uses-paired-interleaved-measurement.en.md)
8. [ADR-503 Deliberate performance costs go into an in-repo acceptance ledger, which the bench gates check against measurements](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md)
9. [ADR-504 Releases share one date version that is stamped at build time](./504-releases-share-one-date-version-that-is-stamped-at-build-time.en.md)
10. [ADR-505 Releases are published from main behind one approval](./505-releases-are-published-from-main-behind-one-approval.en.md)

<!-- ADR_READING_END -->

## ADR Index (look up by number)

> Auto-generated: `scripts/tools/dx/generate_adr_index.py` renders this from each ADR's frontmatter and `## 狀態` (status) block, grouped by topic; the symbol before a status is derived from its name, so an ADR does not write it. Run `make adr-index` after changing an ADR. For each ADR's context, options and trade-offs, read the ADR itself.

## Adding an ADR

```bash
make adr-new TOPIC=<topic> TITLE="<English title>" TITLE_ZH="<Chinese title>"
```

Numbers are grouped by topic; the ranges and the highest number issued so far are kept in [`topics.yaml`](topics.yaml): `alerting` 100–199 (alerting rules and notification), `config` 200–299 (config tree and delivery), `tenant-api` 300–399, `deployment` 400–499 (deployment, multi-cluster and tenant federation), `engineering` 500–599 (portal and engineering flow). `make adr-new` takes the topic's next number, writes the Chinese and English skeletons, and updates the ADR index, the planning index and the doc map; it also places the new ADR in the reading order (after the highest-numbered one of the same topic), so move its line under `reading:` in `topics.yaml` if it reads better elsewhere. Numbers are **never reused**: once an ADR is deleted or merged, its number is not issued again; `adr-index-check` blocks a `topics.yaml` whose counter is lower than at the comparison base, and a number that no ADR holds at that base yet is not above its counter there (an ADR that was merged or retired, issued again; numbers below 100 are the retired old numbering and never new). The comparison base is the merge base with `$LINT_DIFF_BASE` (else `origin/$GITHUB_BASE_REF`, else `origin/main`); on a branch behind main, a number main issued and retired after the branch point is not at that base and the local check cannot catch it, so merge the latest main first.

The `adr-index-check` pre-commit hook checks:

- one number belongs to one ADR;
- its file is named `<number>-<slug of the English title's main clause>.md` (up to the first colon, comma or semicolon followed by a space, spaced dash, or opening parenthesis); when a change to the English title changes its slug, run `make adr-move FROM=ADR-n TO=ADR-n`, which renames the files after the new title and rewrites the references (the files must be `git add`ed first), then run the regeneration commands it prints at the end;
- both the Chinese and the English file exist;
- every ADR is in the reading order (`reading:` in `topics.yaml`) exactly once;
- `## 狀態` is one line: `**Accepted**（2026-12-20）`, optionally followed by `→ ADR-NNN` once superseded. A revision is written into the section it changes; its history lives in git and the CHANGELOG;
- the sections come in one order under the same names: Status → Decision in brief → (Terms, optional) → Background → Decision → Consequences and known limitations → Alternatives considered → Related; sections of an ADR's own go after Decision and before Related;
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
| ADR-112 | [Existing alert rules are compiled into one shared set keyed by namespace](./112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.en.md) | ✅ Accepted |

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
| ADR-504 | [Releases share one date version that is stamped at build time](./504-releases-share-one-date-version-that-is-stamped-at-build-time.en.md) | ✅ Accepted |
| ADR-505 | [Releases are published from main behind one approval](./505-releases-are-published-from-main-behind-one-approval.en.md) | ✅ Accepted |

<!-- ADR_INDEX_END -->

---

## Related Documents

- [`docs/architecture-and-design.en.md`](../architecture-and-design.en.md) — Complete architecture design
- [`docs/getting-started/for-platform-engineers.en.md`](../getting-started/for-platform-engineers.en.md) — Platform engineer quick start guide
