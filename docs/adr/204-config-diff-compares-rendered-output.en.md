---
title: "ADR-204: config-diff Compares Rendered Output"
tags: [adr, config-diff, blast-radius, gitops, routing, ci]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-204: config-diff Compares Rendered Output

> **Language / 語言：** [中文](./204-config-diff-compares-rendered-output.md) | **English (Current)**

## Status

**Accepted** (2026-10-10)

## Decision

**`da-tools config-diff` does not read YAML itself.** It "renders" the conf.d once on the base side (the branch the PR merges into, usually main) and once on the PR side, then compares the two rendered results. "Rendering" means running the two programs that actually turn conf.d into what is deployed:

- `da-guard served-values`: the values the exporter actually serves for each tenant, as an offline run of the exporter's own parsing code.
- The route generator `generate_alertmanager_routes.py --output-configmap`: the complete Alertmanager configuration.

[ADR-203](./203-conf-d-is-parsed-once.en.md) lets only the exporter interpret thresholds and only the generator interpret routing, so no third way of reading the config appears here. That is what lets the report say which tenants a platform-level change (to `_defaults.yaml`, for example) reaches.

### Example: changing the platform default `group_wait`

Input: on the repo's sample conf.d (`components/threshold-exporter/config/conf.d`), change `group_wait` under `_routing_defaults` in `_defaults.yaml` from `30s` to `99s`:

```yaml {.quote src="components/threshold-exporter/config/conf.d/_defaults.yaml"}
_routing_defaults:
  # ...
  group_by: ["alertname", "tenant"]
  group_wait: "30s"
  group_interval: "5m"
  repeat_interval: "4h"
```

Output (`config-diff --old-dir <base> --new-dir <pr> --at 2026-10-10T00:00:00Z`, exit code 1; excerpt of the Markdown report):

```text
## Platform Settings
...
- `_defaults.yaml` `_routing_defaults` (modified)
  - the renders that read it changed; which of those changes come from this key is not told apart

## Routing Changes
...
- 2 tenants: `db-a`, `es-prod` — 2 routes (changed), e.g. `tenant="db-a"`
  - `group_wait`: `30s` → `1m39s`
```

The tree has 5 tenants. db-b has its own `_routing`, and mongo-prod and redis-prod use a routing profile (a named, shared routing setup), so they are unaffected; db-a and es-prod inherit `_routing_defaults` and are listed. Routing values are Alertmanager's reading of the loaded config, so `99s` prints as `1m39s`; durations that differ only in spelling (`30s` and `0m30s`) are not a change.

Another input: add a `defaults:` block with `container_memory: 999` to the same `_defaults.yaml` (the sample tree does not write this key; it takes the built-in platform value, 85). Output (with `--format json`, exit code 1; excerpt):

```json
"threshold_changes": [
  {"key": "container_memory", "old": 85, "new": 999, "change": "looser",
   "tenants": ["db-a", "es-prod", "mongo-prod", "redis-prod"]}
]
```

db-b sets `container_memory` to 90 itself, so it is not in the list. Both examples are pinned by `TestAcceptance` in `tests/ops/test_config_diff.py`.

Decisions 1 to 6 follow. The command's flags, report sections and JSON fields are in the [CLI reference for config-diff](../cli-reference.en.md#config-diff).

### 1. What is compared

| Plane | Rendered by | What is compared |
|---|---|---|
| Exporter values | `da-guard served-values --at <instant> --schedules --disable-effects` | Each tenant's values, severities, state-filter severities, the tenant's routing, time-limited silences and maintenance, the whole day's schedules, keys not served or dropped |
| Routing | The route generator's complete Alertmanager config, read back the way Alertmanager loads it | Every node of the route tree, receiver definitions, inhibit rules |

- **Both sides are rendered by the same version of the tools**, so a difference reflects the config only and never a change in a tool's output.
- **Both sides are rendered at the same instant**, printed in the report (`Rendered at:`); if each side took its own run time, even a comment-only edit could show as a difference. Without `--at`, the time of the run is taken once and shared by both sides. The platform CI passes the base commit's time, so a re-run gives the same answer. `--schedules` brings the whole UTC day's schedules into the comparison.
- **A route node's identity is its matcher path from the root.** A matcher is the condition Alertmanager uses to decide where an alert goes, such as `tenant="db-a"`. Using it as the identity means not depending on the names the generator gives receivers. The fields compared are `receiver`, `group_by`, `group_wait`, `group_interval`, `repeat_interval` and `continue`. Inhibit rules are compared as an unordered collection.
- **Credential fields are reported only as "changed", with both values masked**, because the report is posted as a PR comment. The same value is masked in any other field too: a YAML anchor / alias or a copy puts it there, and the rendered output cannot tell.

### 2. Who a difference belongs to

- A route node whose matcher path contains `tenant="X"` belongs to tenant X; a node without a tenant matcher (such as the platform channel `_routing_enforced` creates) is "platform-level".
- A changed receiver definition belongs to every tenant with a route that points to it.
- An inhibit rule belongs to the tenant its `tenant="X"` matcher names. The severity dedup rules name no tenant; when one changes only in its exclusion list (`tenant!~"a|b"`), the change belongs to each tenant the list gained or lost, and otherwise to the platform.
- Differences in exporter values belong to the tenant served-values lists them under.

### 3. Say what was not compared

The rendered results do not cover every platform setting. Below, each top-level key of a `_`-prefixed file (`defaults`, `_routing_defaults` and so on) is called a "carrier". For every `_`-prefixed file on both sides (at any depth), config-diff compares each carrier's value (equality only, no interpretation) and looks it up in a table (`RENDERED_CARRIERS` in `scripts/tools/ops/config_diff.py`):

| Carrier | Plane | Coverage | Why partial |
|---|---|---|---|
| `defaults`, `profiles` | exporter values | full | |
| `tenants` | exporter values, routing | full | |
| `_routing_enforced`, `routing_profiles` | routing | full | |
| `optional_overrides`, `dimensions` | exporter values | partial | the list or declaration itself is not served |
| `state_filters` | exporter values | partial | no renderer reads `reasons` |
| `_routing_defaults` | routing | partial | its `routes` is not applied |

Each changed carrier is one line in the report's "Platform Settings" section:

| Situation | Listed as | Exit code |
|---|---|---|
| A plane that covers it shows a difference | `Rendered` | 1 |
| Fully covered, written where its reader reads it, no difference rendered: it really has no effect, for example a default every tenant overrides | `Changed, no effect on the renders that read it` | unaffected |
| Partly covered, no difference rendered: either it has no effect, or it lies in the part the comparison does not see | `Changed, but the renders show no difference` | 1 |
| Written where its reader does not read it | `Not read where it is written` | 1 |
| Covered by no plane, including a new key not in the table | `Not compared` | 1 |
| Owned by a CI check and written where that check reads it | `Checked by CI, not compared` | unaffected |

The principle: one extra line is better than saying "no changes". `tests/ops/test_config_diff_carriers.py` holds the table: every carrier is changed once and the plane the table claims covers it must show a difference; for a fully covered one, each sub-key is changed once as well.

**Deferred carriers**, listed as `Not compared` today:

| Carrier | Why deferred | When |
|---|---|---|
| `_custom_alerts` at the top of a `_` file | No reader: the exporter does not serve it, and the custom-alert compiler does not compile it either (see [ADR-105](105-custom-alert-engine.en.md) §3) | When something reads it |
| `max_metrics_per_tenant` | served-values does not output the limit itself | When someone needs it |

**Carriers a CI check owns.** The route generator's `--validate --strict` blocks `domain_policies` violations; `validate-config` checks `_policies`. Written anywhere else, `_policies` is listed as `Not read where it is written`, so the report never implies that a rule nothing reads is enforced; `domain_policies` makes the route generator refuse the whole tree, so the PR side has no routing result and the exit code is 2, with the reason naming the file.

**How config-diff knows whether a key is read where it is written.** Which file and which level a key is written in decides whether a reader reads it: `defaults` is read only in a defaults file (`_defaults.yaml`), and nothing reads `tenants:` in a `_` file in a sub-directory. config-diff does not judge this itself; it reads the `rendered_by` that `da-guard parse-tree` outputs for each key (which rendered result a change to it can alter). A da-guard too old to have the field means exit code 2. Values are compared as parse-tree reads them too, so a change only to comments, indentation, quoting or key order is no change.

Example one: add a root `_platform.yaml` holding `defaults: {cpu: 1}` (not a defaults file, so the exporter does not read its `defaults`). Exit code 1; the report lists:

```text
**:warning: Not read where it is written** (1)

- `_platform.yaml` `defaults` (added)
  - no render reads this key where it is written
```

Example two: the same file holding only `tenants: {}` (read here, but an empty block changes no rendered result). Exit code 0; the report lists:

```text
**Changed, no effect on the renders that read it** (1)

- `_platform.yaml` `tenants` (added)
  - read here by the renders that show it in full, which show no difference: the change has no effect on them
```

**Settings on the base side that this version refuses.** For example, the base side still has a removed field and the PR rewrites it in its new form. Both sides are rendered by this version, where the old spelling counts as not written, so the report says the declaration went from "none" to "some"; but an older live exporter may have been reading the old spelling all along. So config-diff also checks the base side with `da-guard key-verdict` and lists the settings that would make `validate-config` refuse the whole tree in the "Base Side Settings This Version Refuses" section, with the tenants affected. The section only names them and does not change the exit code; `key-verdict` giving no result is a tool failure, exit code 2. The PR side is not listed, because `validate-config` blocks it outright.

### 4. Exit codes and the report

- **0**: no changes, or only the items the previous section marks as not affecting the exit code.
- **1**: changes, or something that was not compared.
- **2**: no result was computed; it never passes for "no changes".

When rendering fails, one principle decides: **a failure on the PR side, or of the tool, exits 2; a broken configuration on the base side, or a first import with no configuration yet, exits 1.** If the configuration on main is already broken, the PR that fixes it must not be blocked.

| Situation | Exit code | Report |
|---|---|---|
| One plane fails to render on the PR side (whatever the base side does) | 2 | That plane says "not computed"; the other planes are compared as usual |
| The PR side has no conf.d, or no config file in it | 2 | No report; stderr names `--new-dir` |
| The base side's configuration is broken | 1 | That plane is listed as "not compared" **as a whole**, with the reason; a part that still renders is not compared either |
| The base side has no conf.d, or no config file in it (first import) | 1 | The base is taken as empty, and every tenant counts as added |
| Either side's directory exists but cannot be read (a symlink loop, for example) | 2 | No report; stderr names the path; not taken for a first import |
| The tool fails (on either side) | 2 | Says "not computed" |

Only three cases count as a broken configuration: served-values exits 3 (a file does not decode or cannot be read); served-values accepts the arguments but exits 2 (for example, one tenant declared in two files); the route generator refuses the tree. Anything else is treated as a tool failure (when in doubt, block): da-guard not found, output not in the expected format, a timeout, a crash.

The report is grouped by change: one change lists the number of affected tenants and the first 5 names, the rest as "(+N more)", so a change that reaches a thousand tenants is still one entry. `--format json` likewise has one entry per change, with the full list of tenants.

### 5. served-values gains the state-filter severity

A state filter is a switch the platform declares for a state-type alert (a container in CrashLoopBackOff, a tenant under maintenance); it compares no number. Each served-values tenant has a field `state_filters` next to `values` that records the severity of every state filter that is on, one-to-one with the `user_state_filter{tenant,filter,severity}` rows the exporter's `/metrics` serves; a filter that is off is not listed.

The output carries a top-level `schema`; its current value and what each version changed are at `servedValuesSchema` in `served_values.go`. A change to the shape a reader relies on takes a new value, and the Python readers refuse any value other than the one they know.

The type of `_state_<filter>` inside `values` stays true/false: a reader decides maintenance mode by testing for exactly `true`, and a type change would break it silently. The existing `severities` field is not used either: readers treat its keys as the list of "threshold keys that are served".

### 6. Rollout

1. First in the platform repo's CI as **comment-only, not blocking merge** (`.github/workflows/config-diff-advisory.yml`): it triggers when the sample conf.d or the code this job uses changes, takes the base side from the merge base, and turns exit code 2 into a warning only. This is the current step.
2. It becomes a required check when all of these hold: at least 20 triggering PRs or 6 weeks, whichever is later, with zero false reports and zero missed changes, and a 1,000-tenant tree compared within 5 minutes. How cases are recorded is in that workflow's header.
3. Customers: the CI that `da-tools init` generates calls `config-diff`, so they get this behavior once they run a da-tools image that has it.

## Background

`da-tools config-diff` is the "who does this change affect" report used in PR review. Comparing only the values each tenant file writes itself does not see `_`-prefixed platform files nor files in sub-directories. Yet platform-level changes have the widest reach: change the default alert receiver and every tenant without its own routing changes with it.

Building on each tenant's merged config is not enough either. Under [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md), the merge includes the values under `defaults:` but not the keys at the same level as `defaults:`, `_routing_defaults` among them, so it does not see the `group_wait` change in the example above.

The two renderers also see different things, and neither is enough alone: only the route generator sees a change to `_routing_defaults` or `_routing_enforced` (an extra channel the platform forces on), and only served-values sees a threshold under `defaults:` or the severity of a `state_filters` entry.

## Consequences and known limits

- **Three binaries are always required**: da-guard, plus da-read and da-crdecode, which the route generator's output is read back with. The da-tools image ships them; running from the repo needs `make da-guard-build da-read-build da-crdecode-build` first.
- **Slower than reading only the YAML**: one `group_wait` change on a 1,000-tenant tree took about half a minute on a 4-core machine that was also doing other work.
- **Keys the exporter does not serve** (such as `_log_projection`): a change is still listed, but no rendered result can tell its effect on alerting behavior.
- **Sibling nodes with identical matchers** can only be paired by order; if their order changes, the report may show one removal and one addition.
- **Loosening or removing a `domain_policies` or `_policies` rule is not blocked**: they are listed as notes only and do not affect the exit code; a violated `_policies` rule of `severity: warning` does not fail CI either.
- **Routing-layer keys written in a threshold profile** (`_routing`, `_severity_dedup`, …) are applied by no reader, so the report lists such a change as having no effect; why is under [`routing_in_unread_location`](../cli-reference.en.md#guard).
- **A PR that also changes a renderer does not show what the renderer change itself does.** The platform CI renders both sides with the PR's version of the tools, so the report only answers "what does the config change do under this version". A change in da-guard's reading shows only when it falls on the small test trees of its self-check (`da-guard self-check`) or of `tests/golden/golden.json`; the rendered output of the sample conf.d has no full snapshot, only individual assertions such as the carrier test and the two examples above. The trigger for adding a snapshot is a recorded missed change of this kind: a renderer change altered the sample conf.d's thresholds or routing, and nothing showed it. False reports and missed changes during the trial are judged by the same yardstick, the config difference under one version of the tools.

## Alternatives considered

| Approach | Why rejected |
|---|---|
| Merge the keys outside `defaults:` into the merged config and `merged_hash` (the hash of each tenant's merged config) | `merged_hash` decides which tenants a change is recorded as affecting; with keys the exporter does not use, such as `_routing_defaults`, in it, every platform routing edit would record all tenants as affected, and every stored hash would stop matching (option D in [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md)) |
| A new tool for the platform level, keeping config-diff's own YAML comparison | Reviewers see two reports that may contradict each other about the same change; customers need yet another CI step |
| Keep config-diff reading YAML itself and add a platform section | Creates a third way of reading the config, contrary to ADR-203 |
| Ask amtool (Alertmanager's command-line tool), per tenant label set, "where would this alert go" | A `group_wait`-only change gives the same answer and is missed; routes split by alertname or a regular expression are missed unless the probe carries that value |
| Compare the generator's own output format, or a separately resolved config JSON | The generator's output format is its own; the Alertmanager config format is defined upstream and is more stable. ADR-203 also decided not to output a resolved config JSON |
| Turn `_state_<filter>` into an object carrying the severity, or put it in `severities` | Breaks existing readers silently (see decision 5) |
| Compare nothing when the base side has a setting this version refuses | It hides differences that are real under this version; one error in any tenant on the base side would empty the report of every PR |
| Start an exporter and scrape `/metrics` | Needs a container in CI; served-values is the offline form of the same parsing code |

## References

- [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md): directory inheritance and merging in conf.d
- [ADR-203](./203-conf-d-is-parsed-once.en.md): YAML is parsed only by Go; routing and domain policy are judged only by the generator
- Implementation: `scripts/tools/ops/config_diff.py` (report and carrier table), `scripts/tools/ops/_render_diff.py` (rendering and comparison), `components/threshold-exporter/app/cmd/da-guard/served_values.go`
- [#1516](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1516): where false reports and missed changes are recorded during the trial
