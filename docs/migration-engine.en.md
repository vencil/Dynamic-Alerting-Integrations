---
title: "Migration Engine"
tags: [migration, ast-engine]
audience: [platform-engineer, devops]
lang: en
---
# Migration Engine

> **Language / 語言：** [中文](./migration-engine.md) | **English (Current)**

For platform engineers who review what `da-tools migrate` wrote, or want to know why it refused. For how to run it see the [migration guide](migration-guide.en.md#bring-rules-over-as-they-are); for every flag and exit code see the [CLI reference](cli-reference.en.md#migrate).

## What it changes

`migrate` does not convert rules. The alert name, the meaning of the condition, `for`, and the existing labels and annotations are kept. It does three things:

1. **Adds a tenant condition to every query**, so it sees only this tenant's data.
2. **Marks the rule**: every rule gets the `tenant` label; alerts also get the `owner` and `expiry` annotations and `da_migrated: "true"`, which notifications are routed by.
3. **Appends an expiry reminder**, `MigratedRulesExpiring`, which starts firing 14 days before expiry. It carries no `da_migrated`, so it notifies during the shadow comparison too.

The condition is added with Prometheus' own parser, not by text replacement, so a query may come out formatted differently with the same meaning.

## Which condition it adds

The metric the query reads decides:

| Metric | Condition added |
|---|---|
| Carries `tenant`, including metrics the platform does not know | `tenant="<tenant>"` |
| Tells tenants apart by namespace: objects inside a namespace such as `kube_pod_*`, `container_*`, `kubelet_*` | `namespace="<the tenant's namespace>", tenant=""`. When it is not named like the tenant ID, give `--config-dir` |
| Cannot tell tenants apart: `kube_node_*`, `up`, `go_*`, `ALERTS`, Prometheus' and Alertmanager's own metrics | Refused. This is a rule for the whole platform |

## Recording rules that come along

When an alert reads a recording rule in the same file, that rule is brought over too, renamed `migrated:<tenant>:<original name>` (the tenant's `-` becomes `_`), and the rules that read it follow. Old and new rules sit on the same Prometheus; without the rename each would read the other's results.

A recording rule no alert reads is not brought over; the report lists it.

## When it refuses

If any rule is refused, it lists every reason, exits 2 and **writes no file at all**.

| Reason | How to fix it |
|---|---|
| The metric cannot tell tenants apart | Take the rule out of the file and keep it in the platform's own rules |
| The query does not name the metric directly | Write the name out |
| The query already has a different `tenant` or `namespace` condition | Remove that condition, or use the right `--tenant` |
| It reads a recording rule the file does not define | Pass the file that defines it as well |
| Adding `tenant` to a recording rule would change how an operation matches | Keep `tenant` on both sides (for example `by (tenant)`), or write `ignoring(tenant)` |
| `tenant`, `da_migrated`, `owner` or `expiry` already has a different value, or `owner` or `expiry` is written as a label | Remove them and let the tool write them |
| The query itself uses `da_migrated` | Use another label |
| A name collides with one the tool writes (a renamed recording rule, the expiry reminder) | Pick another name |

Before writing it also checks its own output with the custom rule [`lint`](cli-reference.en.md#lint); an error there means nothing is written either.

## What to look for in the report

- **A platform alert reads the same metric.** This is for your information and does not mean the platform's alert can replace yours: its threshold key may have no default, and its condition may differ. After the cutover both notify; to keep one, delete the migrated rule or set the platform's threshold key to `disable`.
- **The multi-cluster note.** A query that groups by `instance`, `pod` and the like without `da_cluster` mixes clusters together on a Prometheus that holds data from several. The tool does not change it; you decide.

## The files it writes

All under the directory given by `-o`:

| File | Purpose |
|---|---|
| `.migration/migrated/<tenant>/rules.yml` | The rule file. Load it on **the Prometheus that scrapes the raw metrics**; in a federated setup that is the edge one. Loaded on the central one, rules that carry only a namespace never fire |
| `.migration/mapping/<tenant>.yaml` | Each rule before and after the condition was added; the shadow comparison needs it |
| `migration-report-<tenant>.txt` | The report |

## How notifications differ after the cutover

Once the tenant sets `_routing_migrated: active`, migrated alerts take the same path as the tenant's other alerts, with two exceptions:

- Those with `component=custom` do not go to the route reserved for custom alerts.
- A migrated critical does not mute the platform's warning; a platform critical still mutes a migrated warning.

⚠️ Inhibit rules you wrote in your own Alertmanager configuration must exclude `da_migrated="true"` from their source, or alerts in the shadow period may mute real notifications. `generate-routes` warns about this, and refuses with `--strict`.

For the steps see [shadow comparison and cutover](shadow-monitoring-sop.en.md).
