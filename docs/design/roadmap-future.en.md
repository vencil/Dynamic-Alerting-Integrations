---
title: "Future Roadmap — K8s Operator, Design System, Auto-Discovery, and More"
tags: [architecture, roadmap, design]
audience: [platform-engineer, devops]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Future Roadmap

> **Language / 語言：** **English (Current)** | [中文](roadmap-future.md)
>
> ← [Back to Main Document](../architecture-and-design.en.md)

DX tooling improvements are tracked in [dx-tooling-backlog.md](../internal/dx-tooling-backlog.md).

## Current State

- **Released versions**: the topmost version entry in [CHANGELOG.md](../CHANGELOG.md) is authoritative; this page does not repeat version numbers or delivery lists. Changes merged but not yet released live in the repository's `changelog.d/` fragments.
- **What the next version will do**: see the Next Version Direction section below; progress is tracked in the GitHub milestones.

---

## v2.8.0 Delivered

The Scale Foundation I laid in v2.7.0 (`conf.d/` hierarchy + `_defaults.yaml` inheritance + dual-hash + `/effective`) + component robustness (Design Token migration across 9 JSX tools + Component Health + dark mode ADR-500) + test infrastructure (1000-tenant fixture + Blast Radius CI bot) evolved in v2.8.0 into a **customer import pipeline (partially shipped, see below) + Scale production validation + automation consolidation**.

### Customer Migration Pipeline ⚠️ partially shipped

Imports a customer's existing PromRule corpus into this platform's conf.d/ architecture: `da-parser` / `da-guard` are codified as offline-runnable Go binaries, and per-tenant migration goes through `da-tools migrate`. The Profile Builder library and Batch PR (`da-batchpr`) that also shipped in v2.8.0 were never wired: the former had no CLI, and no tool produced the latter's two required inputs. Both were retired on 2026-11-22 ([#4228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4228), decision in [#4211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4211)). migrate-rule now migrates rules verbatim, only injecting tenant isolation ([#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)), and its rule file is loaded by the Prometheus that scrapes the raw metrics; the shadow comparison of old and new rules is [#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227), after which a human decides on promotion to platform rules or `_custom_alerts` recipes.

```
PromRule corpus → da-parser (triage) → da-tools migrate (per tenant) → da-guard → conf.d/
```

- **`da-parser`**: Dialect detection (prom / metricsql / ambiguous) + VM-only function allowlist (`vm_only_functions.yaml` via `go:embed`, CI freshness gate detects new metricsql upstream functions) + `StrictPromQLValidator` + provenance header (`generated_by` / `source_rule_id` / `parsed_at` / `source_checksum`). The `prom_portable: bool` flag lets customers identify the "can-go-back-to-Prom" subset after migrating to VM — a concrete anti-vendor-lock-in commitment.
- **`da-guard`**: Schema / Routing / Cardinality / Redundant-override 4-layer check (the Routing layer moved to the route generator in [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904); da-guard now reports it as undetermined, exit 4); `.github/workflows/guard-defaults-impact.yml` runs automatically + posts sticky PR comment (marker-based update vs create) + uploads artifact with 14d retention.

### Scale Foundation III + Tenant API hardening ✅

- 1000-tenant synthetic baseline landed: `make benchmark-report` runs 17 benches × count=6 nightly via cron; mixed-mode flat+hierarchy benches added to trend tracking.
- Tenant API hardening: rate limit per-pod + `X-Request-ID` middleware + tenant-scoped authz + body-content range validation (go-playground/validator + struct tags; patch keys judged by the reserved-key registry, reserved values by the write gate with the exporter's reader, #3227).
- Mixed-mode duplicate tenant ID: WARN → typed `*DuplicateTenantError` hard error + state preservation invariant.

### Server-side Search / Tenant Manager virtualization / Master Onboarding / Smart Views ✅

- **Server-side Search API** `GET /api/v1/tenants/search`: page_size cap 500 + closed-field free-text + RBAC-before-pagination + 30s TTL `tenantSnapshotCache`; p99 < 200ms @ 1000 tenants.
- **Tenant Manager JSX**: API-first 3-layer priority chain (API → platform-data.json → DEMO) + 429 retry-with-backoff + server-side `q` filter (debounced 300ms) + URL state (`useTenantFilters`, every filter in the URL) + self-written `useVirtualGrid` (only virtualizes when `filtered.length > 50`; the customer 500+ tenant DOM-freeze problem is solved at the server-cap layer).
- **Master Onboarding Dual Entry**: Import Journey 5 steps (install / parser / migrate / place into conf.d / guard) vs Wizard Journey 5 steps (cicd-setup → deployment → alert-builder → routing-trace → tenant-manager — all 5/5 real wizards). Later merged into the Getting Started Wizard: "import existing" vs "start fresh" became two of the platform engineer's goals.
- **Tenant Manager × Wizard integration**: TenantCard footer 3 buttons (Alert / Route / Preview) deep link + `?tenant_id=` URL param pre-fill + standalone `simulate-preview.jsx` widget (4-state machine + 500ms debounce + AbortController).
- **Smart Views**: `useSavedViews` + `SavedViewsPanel` wires to v2.5.0 backend `/api/v1/views` CRUD; RBAC-aware (Save/Delete hidden when `canWrite=false`).

### Migration Toolkit packaging + supply-chain provenance ✅

- Three delivery paths in parallel: (a) Docker pull `ghcr.io/vencil/da-tools` (b) Static binary linux/darwin/windows × amd64/arm64 — 6 archives (c) Air-gapped tar (`docker save` export).
- Layer 1 delivered: cosign keyless signing (OIDC identity pinned) + SBOM SPDX/CycloneDX dual-format (also signed) + one-shot customer helper `make verify-release`.
- Layer 2/3 (GPG / Authenticode / HSM / FIPS / SLSA L2-3 / reproducible / in-toto) reserved for customer-RFP-driven activation; runbook is written.
- See: [Migration Toolkit Installation](../migration-toolkit-installation.en.md) · [Release Signing Runbook](../internal/release-signing-runbook.md).

### ZH-primary SSOT policy lock ✅

The v2.5.0 evaluation §7 originally recommended switching to EN SSOT; pilot tooling completed in v2.7.0. v2.8.0 re-checked the premise and reversed the original plan ([#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)): the "open-source SSOT should be EN" premise was never validated against the actual contributor pool → strong fail → no full ZH→EN migration. Pilot tooling kept dormant with explicit codified trigger conditions (≥3 non-Chinese-native contributors / customer RFP explicitly requires EN / maintainer pivots to international-positioning project).

### Policy-as-Code automation (accumulated across PRs) ✅

Upgraded "text rule → reviewer convention → AI reminder" to lint hooks that auto-block: `check_hardcode_tenant.py` (Rule #2 PromQL label selector) / `check_dev_rules_enforcement.py` (auto-detects dev-rules ↔ pre-commit drift) / `check_subprocess_timeout.py` (Layer A, FATAL activated) / `check_jsx_loader_compat.py` (named-export / non-allowlist-import / require-call) / `check_playwright_rtl_drift.py` (RTL `getByDisplayValue` family in Playwright specs) / `check_undefined_tokens.py` (incl. `--report-orphans`) / `check_changelog_no_tbd.py` (CHANGELOG placeholders) / `check_ad_hoc_git_scripts.py` (Trap #54 enforcement) / `scaffold_lint.py + make lint-extract` (5-kind template; next lint ~15 min). 56 hooks total: 39 auto + 14 manual + 3 pre-push.

---


## v2.9.0 Delivered: Production-Grade Hardening (Customer Hardening)

v2.9.0 shifted the cadence from feature accumulation to real-world hardening, polishing quality and validating stability from the first adopting customers' feedback. What shipped is in [CHANGELOG.md](../CHANGELOG.md) under v2.9.0 and the patch entries after it; the task list of that cycle stays in the [v2.9.0 Milestone](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/1).

---

## Next Version Direction

**Live tracking** — development tasks, bug fixes and progress are in the GitHub milestones; this page does not copy issue lists (so the document never disagrees with the issues):

👉 **[v2.10.0 Milestone](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/3)** — the next version to be released

👉 **[v2.11.0 Milestone](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/4)** — work after v2.10.0

**v2.10.0 focus areas:**

- **Tenant log federation** — Tenant Log Query integrated on the authorization plane only, decoupled from log ingestion (ADR-405)
- **HA-aware alerting** — instance / cluster / quorum tiers, replacing the alert noise of multi-replica drains
- **Alerting-plane self-monitoring** — alerting-plane Watchdog and an external dead-man's switch (ADR-106), plus detection of a single tenant's exporter going silent
- **Tenant-scoped node alerting** — when a node goes NotReady, the tenants with pods on it are told (pod → node → tenant). The health of nodes and cluster components themselves is out of scope and delegated to kube-prometheus (see [Alert Scope](alert-coverage.en.md))
- **Cashing out existing capabilities** — tenant-config schema wired into the editor, would-fire evaluation, threshold recommendation and distribution dashboard

---

## Exploratory (Long-term)

| Direction | Prerequisites | Expected Value |
|-----------|--------------|----------------|
| **Anomaly-Aware Dynamic Threshold** | ML infrastructure (time-series analysis, seasonality detection) | Thresholds evolve from "manually set" to "auto-adaptive". `_threshold_mode: adaptive` + `quantile_over_time`. Static thresholds as safety floor |
| **Log-to-Metric Bridge** | Loki / Elasticsearch integration | Unified log + metric alert management. Recommended: `Vector log_to_metric → Prometheus → this platform` (what the platform's own gateway audit metrics use, #1278 D1; grok_exporter and mtail are both dormant upstream) |
| **Multi-Format Export** | the threshold registry and the rule packs' metric reads | `da-tools export --format datadog/terraform` — platform becomes alert policy abstraction layer <!-- datools-cmd-ignore: roadmap vision, not shipped --> |
| **DynamicAlertTenant CRD** | Operator SDK + CRD versioning | Replace ConfigMap + Directory Scanner (requires re-evaluating ADR-403 boundaries) |
| **ChatOps Deep Integration** | Slack/Teams Bot SDK | Bidirectional operations (query tenant status, trigger silent mode) |
| **CI/CD Pipeline Status Pass-through** | PR write-back stabilization | PR/MR CI Status Check feedback to Portal UI |
| **SRE Alert Tracker** | Alert lifecycle model design | Trigger → Acknowledge → Investigate → Resolve → Postmortem |

---

## Version Evolution

| Version | Theme | Milestones |
|---------|-------|-----------|
| v2.9.0 | Tenant Self-Service Alerting (Custom Alerts) × Tenant Federation × Write-Plane Resilience | Full contents in the CHANGELOG |
| v2.8.0 | Customer Import Pipeline × 1000-Tenant Scale Validation × Automation Consolidation | `da-parser` / `da-guard`, 1000-tenant baseline, server-side search, cosign signing and SBOM |
| v2.7.0 | Scale Foundation × Component Robustness × Test Infrastructure | 6 new ADRs, `conf.d/` hierarchy + `_defaults.yaml` inheritance, dual-hash hot-reload, `/effective` endpoint, 5-dim Component Health, Design Token migration across 9 JSX tools |
| v2.6.0 | Operator × PR Write-back × Design System | ADR-301, GitLab MR, axe-core WCAG |
| v2.5.0 | Multi-Tenant Grouping × E2E Testing | Playwright foundation, Saved Views |
| v2.4.0 | Tenant Management API × pkg/config | REST API RBAC, Portal UI |
| v2.3.0 | Operator Native Path × Rule Pack Split | ADR-403, federation-check, rule-pack-split |
| v2.2.0 | Adoption Pipeline × CLI Extension | init, config-history, gitops-check |
| v2.1.0 | Routing Profiles × Domain Policy | ADR-104, four-layer routing merge |

Full version history: [CHANGELOG.md](../CHANGELOG.md).
