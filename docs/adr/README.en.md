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

- **Understand core design**: [001 Notification-Layer Inhibition](./001-severity-dedup-via-inhibit.en.md) + [008 Operator-Native Integration](./008-operator-native-integration-path.en.md) — how alerts are held back, and how Rule Packs reach Prometheus
- **Preparing to deploy**: [008 Operator Integration](./008-operator-native-integration-path.en.md) — ConfigMap vs Operator CRD dual-path
- **Multi-cluster needs**: [004 Federation](./004-federation-central-exporter-first.en.md) + [006 Tenant Mapping](./006-tenant-mapping-topologies.en.md) — Federation architecture and topologies
- **Management plane**: [009 Tenant config written back to Git](./009-tenant-manager-crud-api.en.md) + [300 Runtime state](./300-runtime-state-lives-in-a-configmap-state-store.en.md) — where a change made in the UI is written, and whether it is reviewed
- **Thousand-tenant Scale / Config management**: [010 Multi-Tenant Grouping](./010-multi-tenant-grouping.en.md) + [016 conf.d/ directory hierarchy](./016-conf-d-directory-hierarchy-mixed-mode.en.md) + [017 inheritance engine + dual-hash](./017-defaults-yaml-inheritance-dual-hash.en.md) — thousand-tenant config organization and hot-reload
- **Frontend quality governance**: [013 Component health + per-file palette baseline](./013-component-health-token-density-metric.en.md) + [014 Wizard token migration](./014-wizard-arbitrary-value-token-migration.en.md) + [015 data-theme single-track dark mode](./015-data-theme-single-track-dark-mode.en.md)
- **Accessibility patches**: [012 threshold-heatmap colorblind patch](./012-colorblind-hotfix-structured-severity-return.en.md)
- **Customer-migration pipeline**: [018 Profile-as-Directory-Default](./018-profile-as-directory-default.en.md) — the default-vs-override rule for conf.d/ (written for the Profile Builder, a library since retired)

## ADR Index

> Auto-generated: `scripts/tools/dx/generate_adr_index.py` renders this from each ADR's frontmatter and `## 狀態` (status) block, grouped by topic; the symbol before a status is derived from its name, so an ADR does not write it. Run `make adr-index` after changing an ADR. For each ADR's context, options and trade-offs, read the ADR itself. A row of an ADR with no English version links to the Chinese file.

## Adding an ADR

```bash
make adr-new TOPIC=<topic> TITLE="<English title>" TITLE_ZH="<Chinese title>"
```

Numbers are grouped by topic; the ranges and the highest number issued so far are kept in [`topics.yaml`](topics.yaml): `alerting` 100–199 (alerting rules and notification), `config` 200–299 (config tree and delivery), `tenant-api` 300–399, `deployment` 400–499 (deployment, multi-cluster and tenant federation), `engineering` 500–599 (portal and engineering flow). `make adr-new` takes the topic's next number, writes the Chinese and English skeletons, and updates the ADR index, the planning index and the doc map. Numbers are **never reused**: once an ADR is deleted or merged, its number is not issued again; `adr-index-check` blocks a `topics.yaml` whose counter is lower than at the comparison base, and a number that no ADR holds at that base yet is not above its counter there (an ADR that was merged or retired, issued again; below 100 no number is new at all). The comparison base is the merge base with `$LINT_DIFF_BASE` (else `origin/$GITHUB_BASE_REF`, else `origin/main`); on a branch behind main, a number main issued and retired after the branch point is not at that base and the local check cannot catch it, so merge the latest main first.

The `adr-index-check` pre-commit hook checks every ADR numbered 100 or above:

- one number belongs to one ADR;
- its file is named `<number>-<slug of the English title>.md`; when a change to the English title changes its slug, run `make adr-move FROM=ADR-n TO=ADR-n`, which renames the files after the new title and rewrites the references (the files must be `git add`ed first);
- both the Chinese and the English file exist;
- `## 狀態` is one line: `**Accepted**（2026-12-20）`, optionally followed by `→ ADR-NNN` once superseded. A revision is written into the section it changes; its history lives in git and the CHANGELOG;
- frontmatter `status:`, `## 狀態` and the English `## Status` name one status (the frontmatter takes a lowercase value such as `proposed` or `accepted`).

ADRs with an old number below 100 are checked for the first and the last item only, and for all of them once renumbered.

<!-- ADR_INDEX_START -->
**Alerting rules and notification (100–199)**

| ADR | Title | Status |
|-----|------|------|
| ADR-100 | [Gauge ratio recipe](./100-gauge-ratio-recipe.en.md) | ✅ Accepted |
| ADR-101 | [Change recipe](./101-change-recipe.en.md) | ✅ Accepted |

**tenant-api (300–399)**

| ADR | Title | Status |
|-----|------|------|
| ADR-300 | [Runtime state lives in a ConfigMap state store](./300-runtime-state-lives-in-a-configmap-state-store.en.md) | ✅ Accepted |

**Awaiting renumbering (old numbers)**

| ADR | Title | Status |
|-----|------|------|
| ADR-001 | [Notification-Layer Inhibition for Severity Dedup and Tenant Silence](./001-severity-dedup-via-inhibit.en.md) | ✅ Accepted |
| ADR-002 | [OCI Registry over ChartMuseum](./002-oci-registry-over-chartmuseum.en.md) | ✅ Accepted |
| ADR-004 | [Multi-Cluster Deployment](./004-federation-central-exporter-first.en.md) | ✅ Accepted |
| ADR-006 | [Tenant Mapping Topologies (1:1, N:1)](./006-tenant-mapping-topologies.en.md) | ✅ Accepted |
| ADR-007 | [Cross-Domain Routing Profiles and Domain Policies](./007-cross-domain-routing-profiles.en.md) | ✅ Accepted |
| ADR-008 | [Operator-Native Integration Path](./008-operator-native-integration-path.en.md) | ✅ Accepted |
| ADR-009 | [tenant-api Writes Tenant Config Back to Git, by Direct Commit or by PR](./009-tenant-manager-crud-api.en.md) | ✅ Accepted |
| ADR-010 | [Multi-Tenant Grouping Architecture](./010-multi-tenant-grouping.en.md) | ✅ Accepted |
| ADR-012 | [threshold-heatmap Colorblind Accessibility Hotfix — Structured Severity Return Value](./012-colorblind-hotfix-structured-severity-return.en.md) | ✅ Accepted |
| ADR-013 | [Component Health Tier Scoring and a Per-File Baseline for Tailwind Palette Classes](./013-component-health-token-density-metric.en.md) | ✅ Accepted |
| ADR-014 | [wizard.jsx design token migration adopts Option A (full Tailwind arbitrary value rewrite)](./014-wizard-arbitrary-value-token-migration.en.md) | ✅ Accepted |
| ADR-015 | [Migrate comprehensively to `[data-theme]` single-track dark mode, remove Tailwind `dark:` variant](./015-data-theme-single-track-dark-mode.en.md) | ✅ Accepted |
| ADR-016 | [conf.d/ Directory Hierarchy + Mixed Mode + Migration Strategy](./016-conf-d-directory-hierarchy-mixed-mode.en.md) | ✅ Accepted |
| ADR-017 | [Multi-Level _defaults.yaml Inheritance and Dual-Hash Hot Reload](./017-defaults-yaml-inheritance-dual-hash.en.md) | ✅ Accepted |
| ADR-018 | [Profile-as-Directory-Default](./018-profile-as-directory-default.en.md) | ✅ Accepted |
| ADR-019 | [計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生](./019-planning-ssot.md) | ✅ Accepted |
| ADR-020 | [Tenants Pull Their Own Metrics Back — An Off-the-Shelf Label-Injecting Proxy, Not a Custom Endpoint](./020-tenant-federation.en.md) | ✅ Accepted |
| ADR-021 | [Tenants Query Their Own Logs on the Platform — The Platform Owns Query Authorization; Log Ingestion Is Bound by a Contract](./021-tenant-log-query-federation.en.md) | ✅ Accepted |
| ADR-022 | [Dev Auth Bypass: Five-Layer Containment](./022-dev-auth-bypass-four-layer-containment.en.md) | ✅ Accepted |
| ADR-023 | [tenant-api Has Exactly One Writer; Reads Can Scale Horizontally](./023-write-plane-single-writer-invariant.en.md) | ✅ Accepted |
| ADR-024 | [Declarative Dimensional Alerting Engine — Version-Aware Thresholds + Custom Alerts](./024-version-aware-threshold-via-dimensional-label.en.md) | ✅ Accepted |
| ADR-025 | [Alerting-Plane Self-Liveness — Detecting When the Alerting System Itself Dies](./025-alerting-plane-self-liveness.en.md) | ✅ Accepted |
| ADR-026 | [Alerts During Planned Maintenance and Operations — No Suppression Subsystem, No Machine-Callable Silence Endpoint](./026-node-maintenance-liveness-suppression.en.md) | ✅ Accepted |
| ADR-027 | [tenant-api establishes caller identity only inside its own pod; human identity is never relayed over the network](./027-tenant-api-caller-identity.en.md) | ✅ Accepted |
| ADR-028 | [Detecting a Silently Undone Federation Token Revocation — Reconciling Against an Out-of-Cluster Log](./028-federation-revocation-tamper-evidence.en.md) | ✅ Accepted |
| ADR-029 | [租戶自訂告警跨租戶查詢隔離 — 編譯期邊界中和為主、評估期 ruler 隔離延後](./029-custom-alert-cross-tenant-query-scoping.md) | ✅ Accepted |
| ADR-030 | [告警遷移驗證：注入人造故障，量新規則接住多少](./030-decision-layer-migration-validation.md) | ✅ Accepted |
| ADR-031 | [slo_burn_rate recipe — 宣告式 SLO 告警編譯](./031-slo-burn-rate-recipe.md) | ✅ Accepted |
| ADR-032 | [夜跑效能監測改用成對交錯量測，取代跨夜滑動錨點](./032-paired-interleaved-bench-measurement.md) | ✅ Accepted |
| ADR-034 | [合法值不得同時當作無法辨識時的 fallback](./034-legal-value-as-fallback.md) | ✅ Accepted |
| ADR-035 | [Single Source for the Legal Tenant-ID Character Set](./035-tenant-id-single-source.en.md) | ✅ Accepted |
| ADR-036 | [conf.d Is Parsed Once — Go Reads the YAML, the Generator Judges Routing and Policy](./036-single-parser-effective-config.en.md) | ✅ Accepted |
| ADR-037 | [config-diff Compares Rendered Output](./037-config-diff-compares-rendered-output.en.md) | ✅ Accepted |
| ADR-038 | [Keys No Reader Reads Are Judged by Measurement; Reserved Keys Are Declared in One Registry](./038-unread-keys-judged-by-readers.en.md) | ✅ Accepted |
| ADR-039 | [Deliberate performance costs go into an in-repo acceptance ledger that the bench gates check against measurements](./039-bench-acceptance-ledger.en.md) | ✅ Accepted |
| ADR-040 | [The owner of a shared database hands its partitions to other tenants; rules move the tenant with a join at evaluation time](./040-partition-owner-join.en.md) | ✅ Accepted |
| ADR-041 | [Configuration decided by an instant takes the instant from its caller; the config library reads no wall clock](./041-explicit-instant-for-time-dependent-config.en.md) | ✅ Accepted |
| ADR-042 | [Configuration split into immutable ConfigMaps, changed by a rolling restart](./042-immutable-configmap-shards.en.md) | ✅ Accepted |

<!-- ADR_INDEX_END -->

---

## Related Documents

- [`docs/architecture-and-design.en.md`](../architecture-and-design.en.md) — Complete architecture design
- [`docs/getting-started/for-platform-engineers.en.md`](../getting-started/for-platform-engineers.en.md) — Platform engineer quick start guide
