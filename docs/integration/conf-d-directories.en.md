---
title: "Split conf.d into directories"
tags: [conf.d, configuration, multi-tenant]
audience: [platform-engineer, devops]
version: v2.9.0
lang: en
---
# Split conf.d into directories

> **Language / 語言：** **English (Current)** | [中文](./conf-d-directories.md)

Tenant files can all sit in the `conf.d/` root, or in directories. With directories, every level can have its own `_defaults.yaml`, so the tenants below it share one set of defaults.

## Do you need it?

| Situation | Suggestion |
|---|---|
| Teams, regions or environments need different defaults | Split |
| There are too many tenant files to find your way, or different teams should review different directories | Split |
| One set of defaults for all tenants is enough | Do not split |
| **Tenants change their own settings in the management UI** | Do not split, or move only the tenants managed in Git |

⚠️ The last row is the main cost: for a tenant in a subdirectory, the management UI and tenant-api can show the settings but not change them (a write returns `409`). They can only be changed in Git.

You can mix both. Tenants you have not moved keep working and take only the root `_defaults.yaml`, and you can split later at any time.

## What the directories look like

```text
conf.d/
├── _defaults.yaml                  # all tenants
├── finance/
│   ├── _defaults.yaml              # tenants under finance
│   ├── us-east/prod/shop-mysql.yaml
│   └── eu-west/prod/bank-mysql.yaml
└── log-redis.yaml                  # a tenant without a directory still works
```

- Use any depth and any directory names. Put a `_defaults.yaml` at whichever levels need one; a level with nothing to share does not.
- Directory names never become settings. A tenant's `domain`, `region` and `environment` still go in `_metadata` in its file.
- The file name is the tenant name, so do not rename files when you move them. A tenant can have only one file; **with a duplicate, the exporter rejects the whole configuration**.

## Which level a value comes from

Levels apply from the outside in: inner levels override outer ones, and what the tenant writes itself wins:

```yaml
# conf.d/finance/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 90     # platform file: a number, no quotes
```

```yaml
# conf.d/finance/eu-west/prod/bank-mysql.yaml
tenants:
  bank-mysql:
    mysql_connection_usage_percent: "98" # tenant file: a quoted string
```

`shop-mysql` writes nothing, so it gets 90; `bank-mysql` gets 98.

Three things that are easy to get wrong:

- A value in a subdirectory takes effect only if the threshold has a value in the root `defaults:` or a built-in one.
- Lists are replaced as a whole, never joined.
- To turn a threshold off, write `"disable"`, not `null`.

Notification settings (`_routing_defaults`) also apply level by level, but only the top-level keys are compared: an inner level that writes `receiver` replaces the whole outer `receiver`. The full rules are in the [conf.d inheritance and merge specification](../design/conf-d-inheritance.en.md).

To see which file each value of a tenant comes from:

```bash
da-tools explain-keys --config-dir conf.d --tenant shop-mysql
```

```text
shop-mysql
  key                             source                  read_by   verdict
  mysql_connection_usage_percent  finance/_defaults.yaml  exporter  read
```

(Excerpt. Keys whose `source` is `—` use the platform's built-in value.)

⚠️ The v2.9.0 image has no `explain-keys` yet, and it generates notification routes only for tenants in the root. Move to a newer image and chart before you split. <!-- image-caveat: v2.9.0 -->

## Move the files

Move the files first and confirm that nothing changes; add the `_defaults.yaml` of each level in a separate PR. If you do both at once, you cannot tell what caused a difference.

**1. Keep a copy of the old tree**

```bash
cp -r conf.d conf.d.before
```

**2. Move the files with `git mv`**

```bash
mkdir -p conf.d/finance/us-east/prod
git mv conf.d/shop-mysql.yaml conf.d/finance/us-east/prod/
```

For many files, [`migrate_conf_d.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/dx/migrate_conf_d.py) in the repository moves each one to `<domain>/<region>/<environment>/` according to its `_metadata`. Run it with `--dry-run` first to see what it would move.

**3. Confirm that nothing changed**

```bash
da-tools config-diff --old-dir conf.d.before --new-dir conf.d
da-tools validate-config --config-dir conf.d
```

`config-diff` must print `No changes detected.` and exit with 0. It compares the resulting thresholds and notifications of each tenant, not the files, so moving a file does not count as a change.

## Before you change a level's defaults

A change to `_defaults.yaml` affects every tenant below it. Use the same command to see which ones. For example, adding the `_defaults.yaml` shown above to `finance/`:

```text
## Threshold Changes

| Metric | Before | After | Change | Affected Alerts | Tenants |
|--------|--------|-------|--------|-----------------|---------|
| mysql_connection_usage_percent | 80 | 90 | looser | MariaDBHighConnections, MariaDBSystemBottleneck | tenant `shop-mysql` |
```

`bank-mysql` writes its own value and is not affected, so it is not listed. The CI that `da-tools init` generates posts this report on PRs that change the configuration (GitLab links it from the MR as an artifact); see [GitOps deployment](gitops-deployment.en.md#2-check-pull-requests).

## Related

- Why it works this way: [ADR-200](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md) (directories), [ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) (inheritance)
- [Tenant onboarding to offboarding](tenant-lifecycle.en.md)
