---
title: "ADR-204: config-diff Compares Rendered Output"
tags: [adr, config-diff, blast-radius, gitops, routing, ci]
audience: [platform-engineers, sre, contributors]
lang: en
---

# ADR-204: config-diff Compares Rendered Output

> **Language / 語言：** [中文](./204-config-diff-compares-rendered-output.md) | **English (Current)**

## Status

**Accepted** (2026-10-10)

## Decision in brief

**`da-tools config-diff` does not read YAML itself.** It "renders" the conf.d once on the base side (the branch the PR merges into, usually main) and once on the PR side, then compares the two rendered results. "Rendering" means running the two programs that actually turn conf.d into what is deployed:

- `da-guard served-values`: the values the exporter actually serves for each tenant, as an offline run of the exporter's own parsing code.
- The route generator `generate_alertmanager_routes.py --output-configmap`: the complete Alertmanager configuration.

## Background

`da-tools config-diff` is the "who does this change affect" report used in PR review. Comparing only the values each tenant file writes itself does not see `_`-prefixed platform files nor files in sub-directories. Yet platform-level changes have the widest reach: change the default alert receiver and every tenant without its own routing changes with it.

Building on each tenant's merged config is not enough either. Under [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md), the merge includes the values under `defaults:` but not the keys at the same level as `defaults:`, `_routing_defaults` among them, so it does not see a change to `group_wait` under `_routing_defaults` (the example under "Decision").

The two renderers also see different things, and neither is enough alone: only the route generator sees a change to `_routing_defaults` or `_routing_enforced` (an extra channel the platform forces on), and only served-values sees a threshold under `defaults:` or the severity of a `state_filters` entry.

## Decision

config-diff takes thresholds from `da-guard served-values` and routing from the route generator. [ADR-203](./203-conf-d-is-parsed-once.en.md) lets only the exporter interpret thresholds and only the generator interpret routing, so no third way of reading the config appears here. That is what lets the report say which tenants a platform-level change (to `_defaults.yaml`, for example) reaches.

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

The rendered results do not cover every platform setting. Below, each top-level key of a `_`-prefixed file (`defaults`, `_routing_defaults` and so on) is called a "carrier". For every `_`-prefixed file on both sides (at any depth), config-diff compares each carrier's value (equality only, no interpretation) and looks it up in a table of which plane covers it and whether fully. Each changed carrier is one line in the report's "Platform Settings" section, saying how far the rendered results can speak for it.

**The principle: one extra line is better than saying "no changes".** The exit code follows it:

- **Exit code unaffected**: a change that certainly has no effect, for example to a default every tenant overrides; and a carrier a CI check owns, written where that check reads it.
- **Exit code 1**: a difference is rendered, or nothing certain can be said: only partly covered, written where its reader does not read it, or covered by no plane (including a new key not in the table).

The carrier table, how the report words each situation and two example outputs are under [config-diff platform settings](../cli-reference.en.md#config-diff-platform-settings) in the CLI reference. `tests/ops/test_config_diff_carriers.py` holds the table: every carrier is changed once and the plane the table claims covers it must show a difference; for a fully covered one, each sub-key is changed once as well.

**Deferred carriers**, listed as `Not compared` today:

| Carrier | Why deferred | When |
|---|---|---|
| `_custom_alerts` at the top of a `_` file | No reader: the exporter does not serve it, and the custom-alert compiler does not compile it either (see [ADR-105](105-custom-alert-engine.en.md) §3) | When something reads it |
| `max_metrics_per_tenant` | served-values does not output the limit itself | When someone needs it |

**Carriers a CI check owns.** The route generator's `--validate --strict` blocks `domain_policies` violations; `validate-config` checks `_policies`. Written where the check reads them, config-diff lists them as notes only. `_policies` written anywhere else does not count as checked, so the report never implies that a rule nothing reads is enforced; `domain_policies` written anywhere else makes the route generator refuse the whole tree, exit code 2.

**How config-diff knows whether a key is read where it is written.** Which file and which level a key is written in decides whether a reader reads it. config-diff does not judge this itself; it reads the `rendered_by` that `da-guard parse-tree` outputs for each key (which rendered result a change to it can alter). Values are compared as parse-tree reads them too, so a change only to comments, indentation, quoting or key order is no change.

**Settings on the base side that this version refuses.** For example, the base side still has a removed field and the PR rewrites it in its new form. Both sides are rendered by this version, where the old spelling counts as not written, so the report says the declaration went from "none" to "some"; but an older live exporter may have been reading the old spelling all along. So config-diff also checks the base side with `da-guard key-verdict` and lists the settings that would make `validate-config` refuse the whole tree in the "Base Side Settings This Version Refuses" section, with the tenants affected. The section only names them and does not change the exit code. The PR side is not listed, because `validate-config` blocks it outright.

### 4. Exit codes and the report

- **0**: no changes, or only the items the previous section marks as not affecting the exit code.
- **1**: changes, or something that was not compared.
- **2**: no result was computed; it never passes for "no changes".

When rendering fails, one principle decides: **a failure on the PR side, or of the tool, exits 2; a broken configuration on the base side, or a first import with no configuration yet, exits 1.** If the configuration on main is already broken, the PR that fixes it must not be blocked.

When the base side's configuration is broken, that plane is not compared **as a whole**; a part that still renders is not compared either. Only a renderer reporting that a config file does not decode or cannot be read, or refusing the tree, counts as a broken configuration; anything else is treated as a tool failure (when in doubt, block). The exit code and report for each situation are under [config-diff exit codes when rendering fails](../cli-reference.en.md#config-diff-exit-codes-when-rendering-fails) in the CLI reference.

The report is grouped by change, so a change that reaches a thousand tenants is still one entry; `--format json` likewise has one entry per change, with the full list of tenants.

### 5. served-values gains the state-filter severity

A state filter is a switch the platform declares for a state-type alert (a container in CrashLoopBackOff, a tenant under maintenance); it compares no number. Each served-values tenant has a field `state_filters` next to `values` that records the severity of every state filter that is on, one-to-one with the `user_state_filter{tenant,filter,severity}` rows the exporter's `/metrics` serves; a filter that is off is not listed.

The output carries a top-level `schema`; its current value and what each version changed are at `servedValuesSchema` in `served_values.go`. A change to the shape a reader relies on takes a new value, and the Python readers refuse any value other than the one they know.

The type of `_state_<filter>` inside `values` stays true/false: a reader decides maintenance mode by testing for exactly `true`, and a type change would break it silently. The existing `severities` field is not used either: readers treat its keys as the list of "threshold keys that are served".

### 6. Rollout

1. First in the platform repo's CI as **display-only, not blocking merge** (`.github/workflows/config-diff-advisory.yml`). It reports on every PR: when the sample conf.d is the same as at the merge base it says there is nothing to compare, and it renders and compares only when they differ. Exit codes 0 and 1 are green, anything else is red; "there is a change" is never a failure. This is the current step.
2. It becomes a required check when all of these hold:
    - **Replay of past changes**: every past commit of the sample conf.d is compared with the version before it, and the report is checked entry by entry (key, tenants, before and after) against the raw output of the two renders, with zero false reports and zero missed changes.
    - **Injected known changes**: `tests/ops/test_config_diff_carriers.py` (every carrier rings) and `tests/ops/test_config_diff_injection.py` (the report holds exactly that change, no more and no less) pass.
    - A 1,000-tenant tree is compared within 5 minutes.
    - No false report and no missed change on real PRs during the observation period.

    The replay replaces waiting for enough PRs: past changes can all be checked at once, and the injection tests cover the kinds of change that are rare in them.

    Where an old version holds something this version refuses, the replay treats two cases apart. What stops a render gets the same correction on both sides before the comparison. What does not stop a render and merely has no effect is not a missed change when the report says "no change", because `validate-config` stops a PR that writes it (decision 3).
3. Customers: the CI that `da-tools init` generates calls `config-diff`, so they get this behavior once they run a da-tools image that has it.

## Consequences and known limitations

- **Three binaries are always required**: da-guard, plus da-read and da-crdecode, which the route generator's output is read back with. The da-tools image ships them; running from the repo needs `make da-guard-build da-read-build da-crdecode-build` first.
- **Slower than reading only the YAML**: one `group_wait` change on a 1,000-tenant tree took about half a minute on a 4-core machine that was also doing other work.
- **Keys the exporter does not serve** (such as `_log_projection`): a change is still listed, but no rendered result can tell its effect on alerting behavior.
- **Sibling nodes with identical matchers** can only be paired by order; if their order changes, the report may show one removal and one addition.
- **Loosening or removing a `domain_policies` or `_policies` rule is not blocked**: they are listed as notes only and do not affect the exit code; a violated `_policies` rule of `severity: warning` does not fail CI either.
- **Routing-layer keys written in a threshold profile** (`_routing`, `_severity_dedup`, …) are applied by no reader, so the report lists such a change as having no effect; why is under [`routing_in_unread_location`](../cli-reference.en.md#guard).
- **A PR that also changes a renderer does not show what the renderer change itself does.** The platform CI renders both sides with the PR's version of the tools, so the report only answers "what does the config change do under this version". A change in da-guard's reading shows only when it falls on the small test trees of its self-check (`da-guard self-check`) or of `tests/golden/golden.json`; the rendered output of the sample conf.d has no full snapshot, only individual assertions such as the carrier test and the two examples above. The trigger for adding a snapshot is a recorded missed change of this kind: a renderer change altered the sample conf.d's thresholds or routing, and nothing showed it. False reports and missed changes are judged by the same yardstick, the config difference under one version of the tools.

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

## Related

- [CLI reference for config-diff](../cli-reference.en.md#config-diff): flags, report sections, carrier table, exit codes and JSON fields
- [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md): directory inheritance and merging in conf.d
- [ADR-203](./203-conf-d-is-parsed-once.en.md): YAML is parsed only by Go; routing and domain policy are judged only by the generator
- Implementation: `scripts/tools/ops/config_diff.py` (report and carrier table), `scripts/tools/ops/_render_diff.py` (rendering and comparison), `components/threshold-exporter/app/cmd/da-guard/served_values.go`
- [#1516](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1516): the replay results, the end of the observation period, and the false reports and missed changes recorded during it
