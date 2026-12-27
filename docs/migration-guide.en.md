---
title: "Migration Guide"
tags: [migration, getting-started]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: en
---
# Migration Guide

> **Language / 語言：** [中文](./migration-guide.md) | **English (Current)**

For platform engineers who already have Prometheus alerts and want to bring them to this platform. This page helps you pick a route; the steps of each route are on their own pages.

No old alerts to bring over, just a new tenant to take on: go straight to [tenant lifecycle](integration/tenant-lifecycle.en.md).

## Pick a route

| You want to | Route |
|---|---|
| Bring the rules over without changing any of them | [Bring rules over as they are](#bring-rules-over-as-they-are) |
| Use the rules the platform ships and only manage thresholds | [Switch to platform thresholds](#switch-to-platform-thresholds) |
| Also replace the Prometheus storage with VictoriaMetrics | [Replace the storage too](#replace-the-storage-too) |

How the first two differ:

| | Bring rules over as they are | Switch to platform thresholds |
|---|---|---|
| Suits | Rules you wrote yourself, services no platform rule pack covers | Services a [platform rule pack](rule-packs/README.md) covers, such as databases |
| Alert condition | Same as before | The platform's; check beforehand that it means the same |
| Who adjusts it later | Whoever edits the rule file | The tenant, in their own YAML, without touching PromQL |
| How you check it | A tool compares old and new alerts one by one | Old and new run side by side for a while and a person compares |
| Remember | Every rule has an expiry date; decide its fate before then | Conditions the rule pack does not cover need separate handling |

You can mix them. For example, bring everything over as it is first, then replace the rules a pack covers one by one before they expire.

## Before you start

1. **Clear out alerts not worth bringing.** Find the ones that fire constantly or have never fired:

    ```bash
    da-tools alert-quality --prometheus http://localhost:9090 --period 30d
    ```

2. **Take stock of the current setup.** [`onboard`](cli-reference.en.md#onboard) reads your Alertmanager, rule and scrape configuration and writes a migration plan. It changes nothing.
3. **Check that the data tells tenants apart.** Every tenant's metrics must carry the `tenant` label; see [BYO Prometheus integration](integration/byo-prometheus-integration.en.md).
4. **If alerts trigger automated actions (webhooks)**, read [§4–§5 of the alerting best practices](alerting-best-practices.en.md) first. While old and new run side by side the same event may notify twice, so the action runs twice.

For how to run the commands see [Docker usage in the CLI reference](cli-reference.en.md#docker-usage-pattern); for installation and signature checks see [Migration Toolkit installation](migration-toolkit-installation.en.md).

## Bring rules over as they are

`da-tools migrate` handles one tenant at a time. Alert names, conditions and wait times stay the same; it only adds a tenant condition to every query and records an owner and an expiry date. For what it changes and when it refuses, see the [migration engine](migration-engine.en.md).

⚠️ `migrate` in the v2.9.0 image is still the old version and works differently. Until the next image is published, run it from the repo, and build the binaries it needs first (Go required): <!-- image-caveat: v2.9.0 -->

```bash
make da-read-build da-guard-build da-crdecode-build
export DA_READ_BINARY="$PWD/.build/da-read" DA_GUARD_BINARY="$PWD/.build/da-guard" \
       DA_CRDECODE_BINARY="$PWD/.build/da-crdecode"
```

Preview, then write:

```bash
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --dry-run
python3 scripts/tools/ops/migrate_rule.py legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 -o migration_output
```

**If one rule is refused, nothing is written.** The preview gives the reason for each. The most common are rules about nodes, or about series such as `up` that do not tell tenants apart: they belong to the whole platform, so take them out of the file and keep them where they are.

Then follow [shadow comparison and cutover](shadow-monitoring-sop.en.md): load, compare, switch, remove the old rules. Until the switch, the rules you brought over notify nobody and the old rules notify as usual.

## Switch to platform thresholds

You do not bring rules over. Deploy the platform's rule packs and write the numbers from your old rules as tenant thresholds:

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "80"
```

⚠️ **The unit may differ, so do not copy numbers across.** The old rule says "more than 100 connections", while the platform key is "percent of the connection limit in use"; with a limit of 125, 100 connections is 80. For what each alert compares, see the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md).

For the steps see [Switch to platform thresholds: the steps](migrate-to-platform-thresholds.en.md): try one service, run old and new side by side, switch once confirmed, then extend to the rest. For metrics the platform does not have, the platform team [adds them to a rule pack](getting-started/for-domain-experts.en.md), or the tenant writes a [custom alert](getting-started/for-tenants.en.md).

`da-tools cutover` is only for bringing rules over as they are; this route does not use it.

## Replace the storage too

When storage, rules and notifications change together, it is hard to tell which one caused a fault. Separate them if you can: replace the storage first, following [Move over from your current Prometheus](integration/victoriametrics-integration.en.md#move-over-from-your-current-prometheus), and take one of the two routes above once it is stable.

## When something goes wrong

| Situation | Where to look |
|---|---|
| `migrate` refuses my rules | [Migration engine: when it refuses](migration-engine.en.md#when-it-refuses) |
| Old and new alerts do not match | [Reading the differences](shadow-monitoring-sop.en.md#3-understand-a-difference) |
| Going back after the switch | [Shadow comparison and cutover: rolling back](shadow-monitoring-sop.en.md#5-roll-back) |
| A rule or threshold change has no effect, an alert does not fire | [Troubleshooting](troubleshooting.en.md) |
| Upgrading from an older chart's `thresholdConfig.tenants` | [GitOps deployment: moving from an older chart to shards](integration/gitops-deployment.en.md#moving-from-an-older-chart-to-shards) |
| Problems with VictoriaMetrics itself | [VictoriaMetrics documentation](https://docs.victoriametrics.com/) |
