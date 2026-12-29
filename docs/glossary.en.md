---
title: "Glossary"
tags: [reference, glossary]
audience: [all]
lang: en
---
# Glossary

> **Language / 語言：** **English (Current)** | [中文](glossary.md)

Terms you will meet in the documentation, in alphabetical order. To search or filter by category, open the [Platform Glossary tool](assets/jsx-loader.html?component=glossary&lang=en).

---

## A

**ADR (Architecture Decision Record)**
:   A record of one design decision: the problem, the options and why this one was picked. See the [ADR index](adr/README.en.md).

**Alert Rule**
:   A Prometheus rule that fires when its condition holds. Rule Packs ship them ready-made; your tenant YAML only supplies the thresholds they compare against. Alerts the platform lacks go in `_custom_alerts`.

**Alertmanager**
:   The Prometheus component that routes, groups and suppresses alert notifications. The platform generates its routes and inhibit rules from tenant config.

**AST Migration Engine**
:   The core of `da-tools migrate`: it carries your existing alert rules over as written, only adding a tenant condition to each query plus an owner and an expiry. It works on Prometheus' own syntax tree (AST), not on text replacement. See [Migration Engine](migration-engine.en.md).

## B

**Blackbox Exporter**
:   A Prometheus tool that probes HTTP, TCP and ICMP endpoints from outside. The platform uses it to check that threshold-exporter's endpoints answer.

**Blast Radius**
:   How far a change reaches. Before editing a platform default, run [`da-tools guard defaults-impact`](cli-reference.en.md#guard) to see which tenants it affects.

**BYO (Bring Your Own)**
:   Keep the monitoring components you already run. See [Connect Your Own Prometheus](integration/byo-prometheus-integration.en.md) and [Connect Your Own Alertmanager](integration/byo-alertmanager-integration.en.md).

## C

**Cardinality Guard**
:   How many threshold series one tenant may export: 500 by default, set by `max_metrics_per_tenant` in the root `_defaults.yaml`. Anything over the cap is dropped, an ERROR is logged and the `TenantMetricsOverLimit` alert fires, so one tenant's mistake cannot overload Prometheus.

**Config Drift**
:   The running config no longer matches Git. [`da-tools drift-detect`](cli-reference.en.md#drift-detect) compares the config directories of several clusters; [`da-tools config-diff`](cli-reference.en.md#config-diff) lists what differs between two of them.

**ConfigMap**
:   The Kubernetes object that holds non-secret configuration. Each Rule Pack is one ConfigMap; with the Helm chart, tenant configs are split into one or more ConfigMaps whose names carry a content hash (`threshold-config-<hash>`), one key per file.

**Custom Rule**
:   An alert the platform lacks, defined by the tenant. Start with the fill-in-the-form `_custom_alerts`; when you really need your own PromQL, follow [custom rule governance](custom-rule-governance.en.md).

## D

**da-tools**
:   The platform's command-line tool: onboarding, validation, migration, diagnosis and threshold tuning. Shipped as the `ghcr.io/vencil/da-tools` image, so you need no clone. See the [CLI Reference](cli-reference.en.md).

**Directory Scanner**
:   How threshold-exporter reads config: it scans the YAML files under `conf.d/`, so each tenant can have its own file.

**Domain Expert**
:   The person who knows a database or service and decides what to alert on. See the [domain expert guide](getting-started/for-domain-experts.en.md).

**Domain Policies**
:   Routing limits the platform sets for a group of tenants, such as a forbidden receiver type. Written in `_domain_policy.yaml` and checked by `da-tools generate-routes`.

**Dual-Perspective Annotation**
:   One alert carries two summaries: `platform_summary` gives the platform on-call the infrastructure context, `summary` tells the tenant what it means for their service.

**Dynamic Alerting**
:   The name of this platform: multi-tenant alerting where the rules are shared and each tenant sets thresholds in YAML.

**Dynamic Runbook Injection**
:   A tenant puts `runbook_url`, owner and tier in `_metadata` and alert annotations pick them up, with no rule change. The values come from the `tenant_metadata_info` metric and never become alert labels, so changing them does not turn an alert into a different one.

## E

**Enforced Routing**
:   An extra notification the platform sets (`_routing_enforced`) and a tenant cannot turn off, so the platform team also receives that tenant's alerts. See [Platform enforced notifications](integration/notification-routing.en.md#platform-enforced-notifications).

## F

**Federation**
:   Several clusters each run Prometheus, and a central one pulls their metrics and evaluates them in one place. See [Federation Integration](integration/federation-integration.en.md).

## G

**Grafana Dashboard**
:   The dashboards that come with the platform, showing thresholds and alert state. See [Grafana Dashboards](grafana-dashboards.en.md).

**`group_left`**
:   A PromQL matching operator. The platform uses it to pair each tenant's metric with that tenant's own threshold, so one rule serves every tenant.

## H

**Hot-Reload**
:   Config files that change in place need no restart: threshold-exporter checks the mounted directory on a timer and reloads when the SHA-256 hash of its content changes. A Helm chart deployment does not work this way; there, a config change does a rolling restart of the Pods. See [How a change takes effect](design/config-driven.en.md#how-a-change-takes-effect).

## I

**Inhibit Rule**
:   An Alertmanager rule that holds back one alert's notification while another is firing. Used for severity dedup and silent mode.

## M

**Maintenance Mode**
:   For planned maintenance (`_state_maintenance`): most alerts do not fire and leave no record; a few, such as a whole cluster being down, still fire and notify. `expires` ends it automatically. To keep the record and hold back only the notifications, use silent mode.

**Migration Toolkit**
:   The commands that move existing Prometheus alerts onto the platform: `migrate`, `validate`, `cutover` and others. See [Migration Toolkit Installation](migration-toolkit-installation.en.md).

**Multi-Tenant**
:   One platform serves many teams, each with its own thresholds, notification targets and maintenance windows.

## N

**N:1 Tenant Mapping**
:   Counting several Kubernetes namespaces as one tenant. It is set in two places: for database metrics, `da-tools scaffold --namespaces` generates the Prometheus relabel config; for Kubernetes alerts, the platform declares the namespaces under `namespace_tenants:` in the conf.d root `_defaults.yaml`. See [ADR-402](adr/402-tenant-mapping-topologies.en.md).

## O

**OCI Registry**
:   A standard registry for container images and Helm charts. This platform publishes both to `ghcr.io/vencil/`.

**Operator CRD**
:   The Kubernetes resources Prometheus Operator uses to describe monitoring. `da-tools operator-generate` produces `PrometheusRule` and `ServiceMonitor`; alert routing comes from `da-tools generate-routes` and is loaded through the Alertmanager resource's `spec.configSecret`.

## P

**Platform Engineer**
:   The person who deploys and runs the platform for every tenant. See the [platform engineer guide](getting-started/for-platform-engineers.en.md).

**Projected Volume**
:   A Kubernetes volume that mounts several ConfigMaps into one directory. With the plain-manifest deployment this is how Rule Packs reach Prometheus; with Prometheus Operator they are `PrometheusRule` resources instead.

**Prometheus Operator**
:   A component that manages Prometheus and Alertmanager through Kubernetes resources. If you already run it, see [Prometheus Operator Integration](integration/prometheus-operator-integration.en.md).

## R

**Receiver**
:   Where alert notifications go. Supported types: webhook, email, slack, teams, rocketchat, pagerduty. Each tenant sets its own in `_routing.receiver`.

**Recording Rule**
:   A query result Prometheus computes ahead and stores, so alerts evaluate faster. Rule Packs include them; you never write one.

**Recurring Maintenance**
:   Maintenance mode that switches on by itself every week, set in `_state_maintenance.recurring[]`: weekdays plus a UTC `HH:MM-HH:MM` window. A window crossing midnight belongs to the day it starts on.

**Routing**
:   Decides which alert goes to whom. Each tenant sets its own receiver and grouping in `_routing`. See [Notification Routing](integration/notification-routing.en.md).

**Routing Profile**
:   One routing setup shared by several tenants; a tenant refers to it by name instead of repeating it.

**Rule Pack**
:   A ready-made set of monitoring and alert rules for one technology, such as MariaDB or Redis. Enable the ones you need; no PromQL required. The full list is in [Rule Packs](rule-packs/README.md).

**Runbook**
:   The steps for investigating and fixing an alert. What each alert means and what to do is in the [Alert Reference](rule-packs/ALERT-REFERENCE.en.md); link your own runbook into notifications with `_metadata.runbook_url`.

## S

**Scaffold**
:   [`da-tools scaffold`](cli-reference.en.md#scaffold): asks a few questions and writes a new tenant's config file.

**Sentinel Alert**
:   An internal on/off alert: it keeps firing while a tenant is in silent mode, and Alertmanager's inhibit rules use it to hold back that tenant's notifications. It does not mean a service is in trouble, and it notifies no one.

**Severity Dedup**
:   While a critical alert fires, the warning for the same problem sends no notification; both stay on record. On by default; set `_severity_dedup` to `"disable"` to turn it off.

**Shadow Monitoring**
:   Running the old and new rules side by side during a migration, comparing which alerts fire, and switching only once they agree. See [Shadow Monitoring](shadow-monitoring-sop.en.md).

**Silent Mode**
:   For a known problem you are working on (`_silent_mode`): alerts still fire and are recorded, but send no notification. `expires` ends it automatically.

## T

**Tenant**
:   One independently monitored unit on the platform, usually a team or a namespace, with its own thresholds, notification targets and maintenance windows. See the [tenant guide](getting-started/for-tenants.en.md).

**Tenant API**
:   The service that writes tenant config (`tenant-api`). Changes made through it are committed to Git or opened as a PR for review. See the [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md).

**Tenant Manager**
:   The browser page for viewing and changing tenant config; on save, Tenant API writes the change back to Git.

**Three-State Config Logic**
:   Three ways to write a threshold: **a number** uses your value; **leaving it out** uses the platform default; **`"disable"`** turns that alert off. For an item with no platform default, leaving it out means no alert. Not the same thing as the Three-State Operational Model. See [how configuration works](design/config-driven.en.md#three-ways-to-write-a-value).

**Three-State Operational Model**
:   The three states a tenant can be in: normal, silent (alerts fire, no notification) and maintenance (most alerts do not fire). See [silence or maintenance](design/tenant-reserved-keys.en.md#silence-or-maintenance).

**Threshold**
:   The number that triggers an alert, such as 80 connections. Each tenant sets its own as a `key: value` line in YAML.

**threshold-exporter**
:   The platform's core component: it reads tenant YAML and turns it into threshold metrics Prometheus can query (`user_threshold`).

**TSDB (Time Series Database)**
:   The time series database where Prometheus keeps metrics and the record of alerts.

## W

**Webhook Domain Allowlist**
:   Limits tenant webhooks to approved domains. Passed with `da-tools generate-routes --config-dir conf.d --policy <file>`; an empty list means no limit.

---

## Explicitly Internal — Do Not Use in Customer Docs

> ⚠️ **This section is the SSOT for the Layer 2 codename gate ([#469](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/469)).** The table below lists **planning/tracking internal codenames** — meaningful to AI agents and maintainers, but only confusing to external readers who lack the planning context. `check_codename_gate.py` scans customer-facing files and **fails loud** on any match; in customer docs, use the "Use instead" column.
>
> **Template syntax** (for the lint; readers may ignore): `{N}`=a run of digits, `{X}`=a single letter, `{x}`=a single lowercase letter, `{AE}`=a single uppercase letter A–E. All other characters are literal. Registering a new codename family is a single row here — no lint code change required.

| Codename pattern | Meaning | Use instead |
|---|---|---|
| `TD-{N}` | Legacy tech-debt ticket (merged into the TRK namespace) | Feature name or issue link |
| `HA-{N}` | Legacy HA planning id (merged into TRK) | Feature name |
| `S#{N}` | Sprint/closure issue number | Version label or feature name |
| `DEC-{X}` | Cross-cutting maintainer decision tag | The decision outcome itself |
| `{AE}-{N}` | Single-letter-prefix planning id (B-1 / C-12, A–E) | Feature name |
| `PR-{N}` | Internal PR sequence codename (PR-2d, etc.) | GitHub PR link |
| `Phase .{x}` | Internal sprint phase codename (Phase .a/.b/.c) | "First phase" prose, or a concrete milestone |
| `Track {X}` | Internal work track (Track A/B/C, A–E) | Work-item name |
| `Wave {N}` | Internal batch codename (Wave 3, etc.) | Batch description or schedule |
| `v{N}.{N}.{N}-final` | Representative release-staging suffix (`-rc` / `-alpha` / `-beta` / `-preview` with digit tails are precisely hard-gated by Layer 1 `check_codename_leak.py`; this gate registers `-final` and lets the rest fall to shape discovery) | Plain semver (e.g. `v2.8.0`) |

<!-- Note: TRK-{N} (the ADR-501 unified tracking namespace, cited openly in ADRs) / ADR-{N} /
     CVE-* / SHA-* / UTF-* / two-word capitalised product terms (Rule Pack / Tenant API, etc.)
     are "approved customer-facing" — covered by the **Term** entries in the alphabetical
     sections above plus the lint's built-in allowlist; not listed as internal (aligned with
     Layer 1 check_codename_leak.py PATTERNS). -->

---

## Related Resources

| Resource | Purpose |
|----------|---------|
| [Architecture & Design](./architecture-and-design.en.md) | Core architecture and design details |
| [CLI Reference](./cli-reference.en.md) | Complete da-tools command reference |
| [API Reference](./api/README.en.md) | threshold-exporter API endpoints |
| [Alert Reference](rule-packs/ALERT-REFERENCE.en.md) | Alert meanings quick reference |
