---
title: "Interactive Tools"
tags: [interactive, tools]
audience: [all]
version: v2.9.0
lang: en
---

# Interactive Tools

> **Language / 語言：** **English (Current)** | [中文](./interactive-tools.md)

Work out thresholds, check config and preview alerts in your browser, with nothing to install.

- **First time here**: open the [Getting Started Wizard](assets/jsx-loader.html?component=wizard&lang=en), pick your role and goal, and it tells you which tools to open next.
- **Want to look around**: open the [Interactive Tools Hub](interactive/index.html?lang=en), where you can filter by role or follow a step-by-step flow.
- **Know which one you need**: click it in the table below.

## All tools

<!-- Generated from docs/assets/tool-registry.yaml: edit that file, then run `make portal-reference`. -->
<!-- TOOLS_START -->
### Deploy

| Tool | For whom | What it does |
|---|---|---|
| [Getting Started Wizard](assets/jsx-loader.html?component=wizard&lang=en) | Everyone | Pick your role and goal, then get the one to three tools or docs to open next, with your progress kept |
| [Rule Pack Selector](assets/jsx-loader.html?component=rule-pack-selector&lang=en) | Platform engineer, Domain expert | Tick the technologies you run and get the Rule Packs to enable, with their config |
| [CI/CD Setup Wizard](assets/jsx-loader.html?component=cicd-setup-wizard&lang=en) | Platform engineer | Generate a CI/CD pipeline config and the da-tools init command in four steps |
| [Rule Pack Matrix](assets/jsx-loader.html?component=rule-pack-matrix&lang=en) | Platform engineer, Domain expert | Compare every Rule Pack side by side |
| [Capacity Planner](assets/jsx-loader.html?component=capacity-planner&lang=en) | Platform engineer | Estimate resources and cost from your tenants and Rule Packs |
| [Dependency Graph](assets/jsx-loader.html?component=dependency-graph&lang=en) | Platform engineer, Domain expert | See how Rule Packs depend on each other |
| [Deployment Profile Wizard](assets/jsx-loader.html?component=deployment-wizard&lang=en) | Platform engineer | Generate Helm values for your environment |
| [RBAC Setup Wizard](assets/jsx-loader.html?component=rbac-setup-wizard&lang=en) | Platform engineer | Generate the permission file _rbac.yaml: who can view and who can change which tenants |
| [Operator Setup Wizard](assets/jsx-loader.html?component=operator-setup-wizard&lang=en) | Platform engineer | Generate the config for integrating with Prometheus Operator |

### Configure

| Tool | For whom | What it does |
|---|---|---|
| [Tenant YAML Syntax Checker](assets/jsx-loader.html?component=playground&lang=en) | Tenant, Platform engineer | Paste tenant YAML to check its syntax and structure; syntax errors carry line numbers |
| [Rule Pack Details](assets/jsx-loader.html?component=rule-pack-detail&lang=en) | Platform engineer, Domain expert | How many rules each Rule Pack has, with links to the alert reference and the rules themselves |
| [Threshold Calculator](assets/jsx-loader.html?component=threshold-calculator&lang=en) | Tenant, Domain expert | Work out warning and critical thresholds from the percentiles of past values |
| [Config Template Gallery](assets/jsx-loader.html?component=template-gallery&lang=en) | Tenant, Platform engineer | Tenant config templates to copy, picked by Rule Pack or by scenario |
| [Routing Trace Wizard](assets/jsx-loader.html?component=routing-trace&lang=en) | Platform engineer | Enter an alert and see which receiver Alertmanager would send it to |
| [Simulate Preview Widget](assets/jsx-loader.html?component=simulate-preview&lang=en) | Tenant, Platform engineer | Preview a tenant config merged with its defaults; needs the platform's simulate API wired up first |
| [Alert Builder Wizard](assets/jsx-loader.html?component=alert-builder&lang=en) | Tenant, Platform engineer | Build one Prometheus alert rule in four steps |
| [Custom Alert Recipe Builder](assets/jsx-loader.html?component=recipe-builder&lang=en) | Tenant, Platform engineer | Fill in a form to create a tenant's custom alert; no PromQL needed |
| [Notification Template Editor](assets/jsx-loader.html?component=notification-previewer&lang=en) | Tenant, Platform engineer | See how an alert looks in Slack, email, PagerDuty, Teams and webhook |
| [Config Diff Viewer](assets/jsx-loader.html?component=config-diff&lang=en) | Platform engineer | Compare two tenant configs and list what changed |
| [YAML Schema Explorer](assets/jsx-loader.html?component=schema-explorer&lang=en) | Platform engineer, Domain expert | Look up the keys tenant YAML accepts and the values each one takes |
| [Config Lint Report](assets/jsx-loader.html?component=config-lint&lang=en) | Tenant, Platform engineer | Check a tenant config against best practices |
| [Tenant Self-Service Portal](assets/jsx-loader.html?component=self-service-portal&lang=en) | Everyone | On one page: check your config, preview which alerts fire and see who gets notified |
| [Tenant Manager](assets/jsx-loader.html?component=tenant-manager&lang=en) | Tenant, Platform engineer | See every tenant, change its alert thresholds, manage groups and batch operations |
| [Access Report Dry-Run](assets/jsx-loader.html?component=access-report-dryrun&lang=en) | Platform engineer | Before changing permissions, see how one tenant's access would change (nothing is applied) |

### Monitor

| Tool | For whom | What it does |
|---|---|---|
| [Health Dashboard](assets/jsx-loader.html?component=health-dashboard&lang=en) | Tenant, Platform engineer | See what the health dashboard looks like on simulated data: one tenant, or the whole platform |
| [Alert Noise Analyzer](assets/jsx-loader.html?component=alert-noise-analyzer&lang=en) | Platform engineer, Domain expert | Analyze alert history and find the noisy alerts |
| [Platform Demo](assets/jsx-loader.html?component=platform-demo&lang=en) | Everyone | Walk through the platform's workflow without a cluster (recorded output) |
| [Multi-Tenant Comparison](assets/jsx-loader.html?component=multi-tenant-comparison&lang=en) | Platform engineer, Domain expert | Compare thresholds across tenants and spot the outliers |
| [Threshold Heatmap](assets/jsx-loader.html?component=threshold-heatmap&lang=en) | Platform engineer, Domain expert | See how thresholds are spread across tenants as a heatmap |

### Troubleshoot

| Tool | For whom | What it does |
|---|---|---|
| [CLI Playground](assets/jsx-loader.html?component=cli-playground&lang=en) | Platform engineer | Pick a da-tools command, fill in its options and copy the finished command line |
| [Migration Simulator](assets/jsx-loader.html?component=migration-simulator&lang=en) | Platform engineer | Paste an existing PromQL alert and preview it as tenant YAML |
| [Alert Timeline Replay](assets/jsx-loader.html?component=alert-timeline&lang=en) | Tenant, Domain expert | Replay a metric over time and watch alerts fire, dedupe and resolve |
| [PromQL Tester](assets/jsx-loader.html?component=promql-tester&lang=en) | Platform engineer, Domain expert | Preview a PromQL query on simulated data and see if a Rule Pack already has it |

### Reference

| Tool | For whom | What it does |
|---|---|---|
| [Platform Glossary](assets/jsx-loader.html?component=glossary&lang=en) | Everyone | Search plain-language explanations of the platform's terms |
<!-- TOOLS_END -->

Deciding whether to adopt the platform? There is also an [ROI Calculator](assets/jsx-loader.html?component=roi-calculator&lang=en).

## Before you rely on a result

- **Passing a check does not mean the config is live.** The YAML syntax checker looks at syntax and structure only, and differs from the platform on a few edge cases. `da-tools validate-config` and threshold-exporter decide what takes effect.
- **Most tools run only in your browser.** Your data is not sent anywhere and your environment is not changed. The health status and query results you see are simulated.
- **Tenant Manager, Access Report Dry-Run and the Simulate Preview Widget need a backend.** The public site has none. To try a real Tenant Manager, start [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.en.md) on your machine.

## Run them in your own environment

| You want to | Do this |
|---|---|
| Open the tools on an intranet or offline | Run the da-portal image; see its [quick start](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/QUICKSTART.md) |
| Run them in production, Tenant Manager included | Use the [`tenant-api` chart](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.md), which includes the portal |
| Change a tool and preview it locally | In the repo, run `make portal-image && make portal-run` and open `http://localhost:8080` |
