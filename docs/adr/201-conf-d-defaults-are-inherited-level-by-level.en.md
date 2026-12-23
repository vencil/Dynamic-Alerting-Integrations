---
title: "ADR-201: conf.d Defaults Are Inherited Level by Level, Tenant Files Hold Only Differences, and Two Hashes Tell Whom a Change Affects"
tags: [adr, defaults, inheritance, hot-reload, dual-hash, conf-d]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---
# ADR-201: conf.d Defaults Are Inherited Level by Level, Tenant Files Hold Only Differences, and Two Hashes Tell Whom a Change Affects

> **Language / 語言：** **English (Current)** | [中文](./201-conf-d-defaults-are-inherited-level-by-level.md)

**Decision in brief**:

1. **Level-by-level inheritance**: every directory level of conf.d/ may hold a `_defaults.yaml`. A tenant's config is the defaults stacked from the root downwards, with the tenant file on top.
2. **Platform defaults are built into the programs**: the thresholds the platform ships armed are compiled into the programs that read conf.d and sit below the root; customer files hold only overrides and opt-outs.
3. **Tenant files hold only differences**: a value shared by a group of tenants goes in the `_defaults.yaml` of the directory above them; a tenant file holds only the keys that differ from what it inherits.
4. **Two hashes**: each tenant gets a hash of its tenant file and a hash of the config after stacking; the second one tells whether a defaults change really affected this tenant.

How the config files are split into directories is decided by [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md).

## Status

**Accepted** (2026-04-19)

## Terms

- **Tenant file**: a file whose name does not start with `_` and that declares tenants under `tenants:`. **Platform file**: a file whose name starts with `_`, such as `_defaults.yaml`.
- **Tenant side**: the tenant file, the `tenants:` entries of the root platform files, and the profile the tenant picks with `_profile`, taken together.
- **Reserved key**: a key starting with `_`, such as `_silent_mode`, `_severity_dedup` or `_state_<filter>`. Every other key is a threshold.
- **Exporter**: threshold-exporter, which serves thresholds as `user_threshold` series on `/metrics` for Prometheus to scrape.
- **Effective config**: what applies to a tenant once every level is stacked. Read it with `da-guard effective`, tenant-api's `GET /api/v1/tenants/{id}/effective`, or `describe_tenant.py`.
- **da-guard**: this repo's conf.d/ checking tool. `da-guard effective` prints the effective config, and `da-guard served-values` prints the values the exporter's `/metrics` would serve. The full conditions and fix of each finding are in the [CLI reference](../cli-reference.en.md#guard).
- **Hot reload**: the exporter rescans the directory periodically and applies new config without a restart. Deployed with the chart, a config change is a rolling restart, not a hot reload ([ADR-207](207-configuration-split-into-immutable-configmaps.en.md)); the two hashes are still computed as each new pod loads.

## Context

Once conf.d/ can be split into directories, four questions need answers:

1. Which directories may hold a `_defaults.yaml`, and how are values from upper and lower levels merged?
2. How does a default threshold the platform adds or recalibrates reach a tree the customer already owns?
3. When one level's `_defaults.yaml` changes, which tenants are affected? A tenant's config also depends on the defaults it inherits, so hashing only the tenant file cannot answer this.
4. Which values belong in `_defaults.yaml` and which in a tenant file? Without an explicit rule, everyone who handles the tree interprets it their own way, and a reviewer cannot see which values differ on purpose.

## Decision

### 1. Every directory level may hold a `_defaults.yaml`

```
conf.d/
├── _defaults.yaml              ← root: platform-wide defaults
├── {domain}/
│   ├── _defaults.yaml          ← domain level
│   └── {region}/
│       ├── _defaults.yaml      ← region level
│       └── tenant-001.yaml
```

The order is **built-in layer (§11) → root → each level downwards → tenant side**; what is applied later overrides what was applied earlier. Every level is optional, and the depth is not limited.

### 2. Merge rules

| Value type | Rule | Example |
|:--|:--|:--|
| Mapping | Deep merge: keys added by the lower level are kept; a key present in both takes the lower level's value | upper `{p: 1, q: 1}`, tenant `{q: 9}` → `{p: 1, q: 9}` |
| List | Replaced whole, never concatenated | upper `[ns-a, ns-b]`, tenant `[ns-c]` → `[ns-c]` |
| Scalar (number, string) | The lower level overrides | upper `200`, tenant `"150"` → `"150"` |

Three exceptions:

- **`_metadata` is not inherited from a `_defaults.yaml`**, and does not appear in the effective config. A root platform file's `tenants.<id>._metadata` is not part of this chain: it merges with the tenant file's `_metadata` key by key (the rule is in [config-driven](../design/config-driven.en.md)).
- **A subdirectory `_defaults.yaml` does not carry reserved keys** (§4). The routing keys `_routing` and `_routing_*` are the exception: they have their own inheritance chain (§9).
- **`_custom_alerts` (tenant custom alerts) is not merged across levels**: each tenant takes it from one place only — its own, else its `tenants:` entry in a root platform file, else the profile ([ADR-105](105-custom-alert-engine.en.md) §3).

### 3. Example

```yaml
# conf.d/_defaults.yaml (root)
defaults:
  pg_stat_activity_count: 500
  pg_replication_lag_seconds: 30
  pg_locks_count: 300
```

```yaml
# conf.d/finance/_defaults.yaml (domain level, finance is stricter)
defaults:
  pg_stat_activity_count: 200
  pg_locks_count: 100
```

```yaml
# conf.d/finance/fin-db-001.yaml (tenant file)
tenants:
  fin-db-001:
    pg_stat_activity_count: "150"
```

Output of `da-guard effective --config-dir conf.d` (excerpt; `…` stands for the built-in layer's other keys):

```json
"effective_config": {
  "container_cpu": 80,
  …
  "pg_locks_count": 100,
  "pg_replication_lag_seconds": 30,
  "pg_stat_activity_count": "150",
  …
},
"key_sources": {
  "container_cpu":              {"layer": "builtin"},
  …
  "pg_locks_count":             {"layer": "defaults", "file": "finance/_defaults.yaml", "level": 1},
  "pg_replication_lag_seconds": {"layer": "defaults", "file": "_defaults.yaml", "level": 0},
  "pg_stat_activity_count":     {"layer": "tenant",   "file": "finance/fin-db-001.yaml"},
  …
},
"source_hash": "45006e7b8bf54ba3",
"merged_hash": "277912adb490c0d1"
```

`da-guard served-values --config-dir conf.d` shows `/metrics` serving the same values.

- **The tenant's value is quoted; the values under `defaults:` are not.** A tenant threshold is a string or an object with a schedule, and an unquoted number is rejected by `check_confd_schema.py`; `defaults:` takes numbers.
- **A threshold must be declared at the root before a value from a subdirectory or a tenant is served.** Three things count as declaring it: a value in the root `defaults:`, a listing in the root's `optional_overrides:` (a list that only says these keys exist, without a platform default), or being in the built-in layer. Remove `pg_locks_count` from the example's root and the effective config still shows 100, but `/metrics` does not serve it: `not_served` (§10) marks it `undeliverable`, and da-guard reports `subtree_default_undeliverable` and exits 1. An undeclared key in a tenant file is not served either; `da-guard key-verdict` and tenant-api's write verdict judge it `unread`, an error, while da-guard's main report says nothing.
- **`<key>_critical` needs more**: the exporter serves a critical row only when the base has a value, so the base must have a value in the root `defaults:` or be in the built-in layer (off included, §11); a listing under `optional_overrides:` alone is not enough. A `<key>_critical` under the root `defaults:` is every tenant's critical default, which a tenant may override; it too is served only when the base has a value.

### 4. A threshold written as `null` is the same as not writing it at that level

**To switch an alert off, write `"disable"`, not `null`.** In YAML, `kx:` followed by nothing parses to `null`, exactly like `kx: ~`; if `null` meant off, forgetting to fill in a value would silently switch an alert off. When config is wrong, an extra alert is better than a missing one.

| Written in | Threshold is `null` | Threshold is `"disable"` |
|:--|:--|:--|
| Tenant file | Still gets the value from above; but `check_confd_schema.py` rejects it — to keep the inherited value, delete the key | Off for this tenant |
| Subdirectory `_defaults.yaml` | Still gets the value from above | Off for this subtree |
| Root `defaults:`, a key of the built-in layer | Uses the built-in layer's value | Off for the whole tree (§11) |
| Root `defaults:`, any other key | Not declared: no series is served (not a threshold of 0), and a value from a tenant or a subdirectory is not served either; da-guard names it with `root_default_null_undeclared` or `subtree_default_undeliverable`. Also listed under `optional_overrides:`, it is served as usual | A value that cannot be read: that key alone is refused, the file's other thresholds are served, and da-guard reports `root_default_refused` and exits 1 |

Other keys behave differently with `null`:

- **`group_by`, `group_wait`, `group_interval`, `repeat_interval` under `_routing`**: the upper value is not inherited, and the generated route omits the field; `group_by: []` does the same. `group_by` written as `""` or `0` is a type error: the route generator exits 1 and generates nothing. For the three time fields, `""`, `0` and `[]` also make the generator omit the field, but `check_confd_schema.py` refuses them.
- **`_routing.receiver`**: when a tenant writes `null`, the route generator prints a WARN and skips the tenant, whose alerts go back to Alertmanager's root route.
- **Reserved keys**: a `null` on the tenant side deletes the value handed down, and the tenant gets the platform default: `_state_<filter>` follows the root `state_filters` entry's `default_state`, `_severity_dedup` is on, `_silent_mode` silences nothing, `_metadata` is all empty. `check_confd_schema.py` rejects most such `null`s; to get the platform default, delete the key. `_severity_dedup: ~` is the exception the schema allows.

**A subdirectory `_defaults.yaml` does not carry reserved keys**: the exporter never applies a reserved key written in a subdirectory's `defaults:`. When the value is not `null`, da-guard reports `subtree_default_reserved_key` and exits 1:

| Subdirectory value | Tenant side | da-guard | The key in `/effective` | `not_served` | `/metrics` serves |
|:--|:--|:--|:--|:--|:--|
| non-null | not written, or `null` | error | absent | `value_rejected`, naming the subdirectory file | the platform default |
| non-null | non-null | error | the tenant side's value | not listed | the tenant side's value |
| `null` | not written, or `null` | not reported | absent | not listed | the platform default |
| `null` | non-null | not reported | the tenant side's value | not listed | the tenant side's value |

- **What counts as `null`**: `kx:` and `kx: ~`, for every reserved key. `kx: {default: null}` counts for every key in a subdirectory; on the tenant side it does not for `_metadata`, `_routing`, `_routing_defaults` and `_routing_enforced`, which keep their whole mapping, `default:` being just a field of it.
- **Two exceptions**: for a `_` key the reserved-key registry does not list (such as `_x`), the `not_served` reason is `unregistered`; and `_metadata` never appears in `/effective`, so a non-null `_metadata` in a subdirectory is always listed in `not_served`, while the tenant's own `_metadata` is served as usual.
- **The fix**: write the value in each tenant's own `tenants:` entry and delete the subdirectory's line; for `_state_<filter>`, changing the root's `default_state` is the other option (it changes the whole tree).

### 5. Which keys of a `_defaults.yaml` enter the effective config

**Keys under `defaults:`, and the `tenants:` and `profiles:` blocks of the root platform files, enter the effective config and `merged_hash`.**

- **`defaults:`**: the root `_defaults.yaml` must have it; without it the exporter does not read its thresholds, `/effective` still shows them, and `not_served` marks them `root_defaults_unwrapped`. A subdirectory file without `defaults:` (or with it `null`) is merged whole as defaults; the schema, however, allows only a fixed set of keys at the top level of such a file, so a threshold key written there directly is rejected.
- **`tenants:` in a root platform file**: the platform's defaults for existing tenants, marked `layer: platform` in `key_sources`. For the same key the tenant file wins, whatever the file names sort as. A platform file cannot create a tenant: an entry no tenant file declares is ignored with a WARN. The `tenants:` of a platform file in a subdirectory is not read, also with a WARN.
- **`profiles:` in a root platform file** (usually `_profiles.yaml`): enters the effective config when a tenant picks it with `_profile: std`, marked `layer: profile` in `key_sources`. Changing a profile's value moves the `merged_hash` only of the tenants that do not override that key.

When the root holds both `_defaults.yaml` and `_defaults.yml`, only the former is read; the latter is ignored whole with a WARN.

**Each top-level key below has its own reader, and a change to it is not necessarily reflected in `merged_hash`**; confirm the change where it is read. The table is not complete: for a key that is not in it, find the code that reads it first:

| Key you changed | Where to confirm |
|:--|:--|
| `state_filters` | `user_state_filter{tenant,filter,severity}` on `/metrics` |
| `_routing_defaults`, `_routing_enforced` | the full output of `generate_alertmanager_routes.py --config-dir conf.d/ --output-alertmanager --dry-run`, before vs after |
| `_custom_alerts` | `custom_alerts` in `da-guard served-values` (one written in a `_defaults.yaml` is not served and not compiled into rules) |
| `max_metrics_per_tenant` | How many threshold series one tenant may serve. Read only from the top level of the root `_defaults.yaml`; in a subdirectory or a tenant file it is ignored with a WARN, so a tenant cannot raise its own cap. Unset or 0 means a cap of 500; a negative value means no truncation |

### 6. Do not indent top-level keys into `defaults:`

Indent a top-level key into `defaults:` to make it "appear in the effective config" and its reader no longer finds it. What happens instead depends on the value's type, and `check_confd_schema.py` answers `OK` to each:

| What was indented | Result |
|:--|:--|
| The value is a mapping or a list | The exporter drops the **whole file**, and its other thresholds disappear with it; the log has `ERROR: skip unparseable defaults/profiles file …`, `da_config_defaults_unusable{reason="parse_failure"}` becomes 1, and da-guard exits 3 |
| The value is a scalar that does not read as a number | That key alone is refused; da-guard reports `root_default_refused` |
| A reserved key whose value is a number or a string (e.g. `_severity_dedup: disable`) | It reaches no tenant, yet the effective config shows it; `not_served` marks it `root_defaults_reserved`, and da-guard reports `root_defaults_reserved_key` (error) with a message that says where it belongs |
| The value is a number (e.g. `max_metrics_per_tenant: 100`) | It becomes one threshold series per tenant, with no warning |

With `_routing_defaults` indented, every tenant with neither its own `_routing` nor a routing profile loses its whole route: the route generator prints messages but still exits 0; only with `--validate` does it exit 1.

### 7. Dual hash and reload

| Hash | How it is computed | Purpose |
|:--|:--|:--|
| `source_hash` | SHA-256 of the tenant file's bytes, first 16 hex characters | did the tenant file change |
| `merged_hash` | SHA-256 of the levels' written values laid into one (rules below) as canonical JSON (keys sorted, no whitespace), first 16 hex characters | did the config the tenant gets change |

Checked against `fin-db-001` from the example:

```bash
$ sha256sum conf.d/finance/fin-db-001.yaml | cut -c1-16
45006e7b8bf54ba3
$ da-guard effective --config-dir conf.d | jq -jcS '.tenants["fin-db-001"].effective_config' | sha256sum | cut -c1-16
277912adb490c0d1
```

Changing or removing the root's `pg_locks_count` in the example leaves `merged_hash` at `277912adb490c0d1`: the finance level already overrides it.

**How the levels are laid into one**:

- **One value per threshold**: of the levels that write it, the one closest to the tenant wins whole, and the key is spelled as that level wrote it. What the levels closer to the root write is not counted, whether under the new name or the old one (for example `mysql_threads_running` and its old name `mysql_cpu`), and a schedule (a mapping with `default:`) is not merged field by field with an upper one. This is the shape `/metrics` serves.
- **Other keys** (reserved keys, and mappings that are not schedules) deep-merge as in §2; a reserved key written as `null` deletes the value inherited from above.
- **The written values are hashed**: rewriting `80` as `"80"` moves the hash while `/metrics` serves the same value. Values `/metrics` does not serve are hashed as written too, so the command above usually gives `merged_hash`, but not always.
- **No clock**: when a value passes its `expires:`, the hash does not change on its own with no file edited.
- **The built-in values count too**: when the platform changes a value of the built-in table, the `merged_hash` of every tenant that does not override that key moves.

A snapshot compared with `tenant-verify --expect-merged-hash` is only valid between versions with the same rules; when an upgrade changes the rules, take it again.

**When reloads happen**: the exporter scans every 30 seconds (`-reload-interval`). After it sees a change it waits 300 ms (`-scan-debounce`) before loading, which folds changes that arrive close together into one (this is called debouncing): a `git pull` that changes 20 files triggers a single reload.

A reload can also happen with no file changed: a threshold past its `expires:` is as if not written, and the value inherited from above is served instead (when nothing above gives one, the original value is still served), so at the tree's next `expires:` the exporter merges again. When the new merge never commits (the load is refused, say), the exporter keeps serving the previous version, expired values included; after 5 minutes the alert `ConfigExpiryRebuildOverdue` says so.

**Every reload rebuilds the whole config.** The two hashes decide what a change is recorded as, for the metrics:

```
the tenant file's source_hash changed  → applied (reason=source; a new tenant reason=new; a deleted file reason=delete)
otherwise, a _defaults.yaml on the chain, or this tenant's entry in a root platform file, changed:
  merged_hash changed                    → applied (reason=defaults)
  unchanged, every changed key is overridden on the tenant's side  → shadowed
  unchanged otherwise                    → cosmetic (comments, order or whitespace only; only the root's _routing_defaults;
                                            or the changed key is covered by a deeper _defaults.yaml)
```

The metrics are listed in [config-driven](../design/config-driven.en.md); among them, `da_config_blast_radius_tenants_affected{reason,scope,effect}` is the distribution of tenants affected per reload. Hashes are never used as metric labels, to keep the series count from exploding.

### 8. Changes to some top-level keys are invisible in the effective config

The root's `_routing_defaults` and `state_filters` do not enter the effective config and leave `merged_hash` unchanged, so `/effective`, `describe_tenant` and `tenant-verify` do not see changes to them. This is a cost accepted deliberately so that §7 records changes correctly (see Alternative D for why), with two consequences:

- **`effect="cosmetic"` does not mean only a comment changed.** Editing only the root's `_routing_defaults`, or a key a deeper `_defaults.yaml` already covers, is recorded as cosmetic too.
- **`da-tools tenant-verify --expect-merged-hash` is not evidence here.** After a change to only the root's `_routing_defaults` it exits 0, which means this face is not covered, not that a rollback was verified.

"Whom does this change affect" is a question about each reader's output, and config-diff answers it ([ADR-204](204-config-diff-compares-rendered-output.en.md)).

### 9. Routing settings are inherited level by level along directories

The root's `_routing_defaults` does not enter the effective config (a tenant's own `_routing` does), but routing settings have their own inheritance chain along the same directory tree. The exit codes below are `generate_alertmanager_routes.py`'s; on exit 2 nothing is generated.

**Where they are read**: at the root, `_routing_defaults` and `_routing_enforced` are read from the top level of any file whose name starts with `_`. In a subdirectory, each level reads only the `_routing_defaults` at the top level of that level's `_defaults.yaml` (or `_defaults.yml`); one written in any other `_` file of a subdirectory is skipped with a WARN, and `--validate` exits 1.

**How they merge**: the levels are merged shallowly, top-level key by top-level key, the deeper level winning; then the routing profile is applied, and finally the tenant's own `_routing`:

```
rd(t)       = root._routing_defaults ⊕ level 1 ⊕ … ⊕ the tenant's own level
resolved(t) = rd(t) ⊕ profiles[t._routing_profile] ⊕ t._routing

  a ⊕ b: each top-level key of b replaces a's key of the same name whole, without recursing
```

For example, when the root supplies `receiver` and `group_wait: 60s` and `a/_defaults.yaml` supplies `group_wait: 10s`, a tenant under `a/` gets the root's `receiver` and 10s. The merge is shallow because deep-merging `receiver` would keep the upper level's `api_url` when a lower level switches `type` from `slack` to `pagerduty`, mixing the fields of two receiver types.

**Limits**:

- A subdirectory's `_routing_defaults` may not write `receiver` or `overrides` as `null` (exit 2); otherwise every tenant in the subtree without its own receiver would lose its route.
- `_routing_enforced` (the route the platform enforces) is accepted only at the root; in a subdirectory it exits 2. An enforced route scoped to one subtree is not supported today; it will be reconsidered when a customer or team explicitly needs one.
- A routing profile (`_routing_profiles.yaml`) may live in a subdirectory and is visible only to tenants at that level and below; a name may be defined only once in the whole tree, and a duplicate exits 2.
- A domain policy (`_domain_policy.yaml`) may live in a subdirectory and constrains only that subtree; naming a tenant outside the subtree has no effect — an error with `--strict` (exit 1), a WARN otherwise. Policies of different levels stack: a tenant must satisfy each of them.
- The same tenant id declared in two files exits 1.

### 10. When the effective config and `/metrics` disagree

On the same tree, `/effective` and `/metrics` can give different values — for example a subdirectory value the root does not declare, or a file with broken syntax. The decisions:

1. **The effective config shows the value each level wrote, verbatim; a value that is not served is named key by key in `not_served`, with the reason and the source file.** Thresholds are shown as their text, because that is what the exporter reads: a subdirectory writing `017` shows `"017"` and `/metrics` serves 17; writing `0x1F` shows `"0x1F"`, marked `value_rejected`, and `/metrics` serves the level above's value. The one exception is a reserved key a subdirectory writes (the table in §4). The reasons are a closed set; the list is in [the CLI reference for `da-guard effective`](../cli-reference.en.md#guard).
2. **Reasons come from the exporter's own verdicts while loading and resolving, never from comparing the two outputs.** A legal spelling's text and the served value can differ by design (for example `"60:critical"`), so comparing values would misjudge.
3. **An empty `not_served` does not mean `/metrics` serves what the effective config shows.** When a tenant override is past its `expires:`, the effective config shows the text as written, `/metrics` serves what the tenant would get with that line deleted, and `not_served` is still empty.
4. **A `_defaults.yaml` on the chain with broken syntax does not make the tenant disappear.** The effective config reads it as an empty file, still returns the tenant and lists the file in `chain_parse_failed`, and `merged_hash` is computed over the chain without it. tenant-api answers HTTP 200; `da-guard effective` and the main check both end with exit 3.
5. **Keys keep the author's spelling.** A retired spelling (for example `mysql_cpu`) is not `not_served`: `/metrics` serves the same threshold under its current name, and `da-guard served-values`' `aliases` maps the two.

### 11. The built-in layer: the readers carry the thresholds the platform ships armed

The keys of the threshold registry (`rule-packs/threshold-registry.yaml`, the one source of every threshold key) and their platform values are compiled into the exporter, da-guard and tenant-api, below the root `_defaults.yaml`. Keys marked `arming: default` carry the platform's number; keys marked `operator` (the platform claims no value; the deployer calibrates one) are valued off. No `_critical` key is in the built-in layer.

**Why**: if `da-tools init` copied the defaults, numbers included, into the customer's root file, that file would then belong to the customer, and neither a key the platform adds later nor a recalibrated value would reach it: the matching alert would never fire, with no error. With the readers carrying them, the customer's tree holds only overrides and opt-outs, and the defaults move with the programs.

**One rule decides all of its behaviour: a value from the built-in layer has the effect of the same number written under the root `defaults:`; only the source differs.** A number at the root wins; a key the root does not write, writes as `null` or writes as a value that cannot be read (da-guard still reports `root_default_refused`) takes the built-in value. So a subdirectory or a tenant can override it or write `"disable"` (which stops counting past its `expires:`), and a tenant's `<key>_critical` is served.

| Wanted | How to write it |
|:--|:--|
| The platform's value, following its later recalibrations | Do not write the key |
| A number of your own for the whole platform (which also pins it: it no longer follows the platform) | `<key>: 70` under the root `defaults:` |
| No such alert by default across the platform (a subdirectory, a profile or a tenant that gives the key a value turns it back on) | `<key>: "disable"` under the root `defaults:` |
| No such alert for one subdirectory or one tenant | `<key>: "disable"` in the subdirectory `_defaults.yaml` or the tenant file |
| A number of its own for one tenant | `<key>: "70"` in the tenant file |

Example: `conf.d/_defaults.yaml` writes `defaults: {redis_connected_clients: 1000}` and `conf.d/t1.yaml` writes:

```yaml
tenants:
  t1:
    pg_connections: "70"
    pg_replication_lag_critical: "60"
    container_cpu: "disable"
```

`da-guard served-values --config-dir conf.d` gives `t1` (excerpt): `pg_connections` 70, `pg_replication_lag` 30 (built-in layer), `pg_replication_lag_critical` 60 (severity `critical`), `redis_connected_clients` 1000, and every other key of the built-in layer that has a number; `container_cpu` has no row. Add `pg_replication_lag: "disable"` to the root `defaults:`, and the `pg_replication_lag` and `pg_replication_lag_critical` rows both disappear; the rest do not change.

**When the root cannot be read, the whole built-in layer is withheld.** A root `_defaults.yaml` that is absent, or whose `defaults:` is empty, is a legal tree, and the built-in layer gives its values. When the file is there but cannot be read (a syntax error, a symlink to a file that does not exist), the whole tree serves no default row and da-guard exits 3: the opt-outs written in it cannot be read either, and serving the platform's values then would switch on alerts the customer switched off.

**Keys valued off**: off counts as "the root has a value", so a value from a tenant, a profile or a subdirectory and a `<key>_critical` are all served, with no need to declare the key at the root or list it under `optional_overrides:`; off itself serves no base row and switches no family off. One thing differs from a key with a number: when no layer above gives a value, a value past its `expires:` is still served, because falling back to off would make the alert go away in silence; tenant-api refuses to write such an `expires:`, and for one already on disk the exporter logs a WARN as it loads.

**`"disable"` at the root** is inherited by every tenant and switches the whole family off: the base, `<key>_critical` and the dimensional keys `<key>{…}` ([ADR-205](205-keys-no-reader-reads-are-judged-by-measurement.en.md) §8). Where a subdirectory, a profile or a tenant gives the base a value, the whole family comes back in that scope; a tenant's own `"disable"` past its expiry falls back to this inherited `"disable"`. It is stricter than a subdirectory's:

- **The word `disable` only** (any letter case). A subdirectory also takes `false`, `off` and `disabled`; one line at the root affects the whole tree, and with those aliases one value written by mistake would quietly switch a family off. At the root they are reported as `root_default_refused`, and the key keeps the platform's value.
- **No schedule and no `expires:`**: a root value is a scalar only, and a root file holding a schedule does not read as a whole. A time-boxed switch-off goes in a subdirectory or a tenant file.
- **Only for a key of the built-in layer**; for any other key see §4.
- **The root may not also give the same family a `<key>_critical` or `<key>{…}` value**: that value goes off with the base, a contradiction da-guard reports as `root_disable_family_value`.
- **A listing under `optional_overrides:` does not replace it**: listing a default-armed key does not switch its alert off, and da-guard reports `root_optional_builtin`.

**Changing the built-in table is a breaking change**: it changes alert behaviour with no diff in the customer's repo. The table is generated from the registry as Go source by `check_threshold_registry.py --regen`, and named by the first 12 characters of the SHA-256 of its content (the digest); `--ci` requires a new digest to appear in a `changelog.d/` fragment marked `⚠️ breaking` or in the released `CHANGELOG.md`.

**Components align by digest, not by version**: the exporter, da-tools (which holds da-guard) and tenant-api each have their own release line, and the rule packs have none, so "the same version" names nothing to compare. The consequence of a skew depends on its direction, and the data path reports no error for any of them:

| Skew | Result |
|:--|:--|
| The rule packs' registry is newer than the exporter | A newly armed key has no built-in value; its alert does not fire |
| The exporter is newer than the rule packs | A newly armed key serves rows no rule reads; a recalibrated value is read by the old rules |
| CI's da-guard or tenant-api is newer than the running exporter | A tree or a write that relies on the built-in layer passes the check, while the exporter does not serve those rows ([ADR-203](203-conf-d-is-parsed-once.en.md) §6) |

**How to see a skew**:

- The `platform_defaults` row of `da-tools validate-config` prints the digest da-tools holds and what this tree does with each default-armed key (`builtin`, `overridden`, `opted_out`), then lists the keys valued off per rule pack with how many tenants set them.
- The exporter serves `da_config_builtin_defaults_info{digest}` and `da_config_builtin_default_state{key,state}` (with one more state, `withheld`: the built-in layer is withheld); tenant-api serves `tenant_api_builtin_defaults_info{digest}`.
- The platform rule pack ships the alert `BuiltinDefaultsDigestMismatch`: it fires once an exporter or tenant-api has served a digest other than the rule pack's, or none at all, for 30 minutes. When one Prometheus loads two copies of the platform rule pack with different digests, `BuiltinDefaultsRulePackDigestsDiffer` fires. ⚠️ The threshold-exporter Helm chart ships no rule pack, so an environment that does not deploy the platform rule pack has neither alert; da-guard in CI serves no metric, so its skew from the exporter has to be checked by comparing digests yourself as well.

**Order relative to the upgrade**: an older exporter without the built-in table serves nothing for the deleted keys, and drops the whole file when it reads a root `"disable"`. So:

- Delete the root's numbers that equal the platform's only after every reader is upgraded. `da-tools migrate-builtin-defaults` deletes such copies, and checks the exporter's digest before it writes (see the [CLI reference](../cli-reference.en.md#migrate-builtin-defaults)).
- Write a root `"disable"` in the same change as the upgrade: earlier, the old exporter drops the whole file; later, the unwanted alert fires first.
- Before rolling back to a version without the built-in table, put the deleted numbers back.

The full steps are in the [incremental migration playbook](../scenarios/incremental-migration-playbook.en.md), under the upgrade order for built-in thresholds.

### 12. Shared values go in `_defaults.yaml`; a tenant file holds only differences

1. **A shared threshold goes in the `_defaults.yaml` of the directory above that group of tenants**, under `defaults:`.
2. **Same as inherited means not written.** Every line in a tenant file is then a deliberate deviation, and a reviewer does not have to guess whether it pins the value or is a stale line someone forgot to delete.
3. **Every tenant still has its own tenant file.** A tenant is declared by its tenant file: no file, no tenant. A tenant with nothing to override is written as an empty mapping.
4. **The default is the group's median, not its mean**, so that one outlying tenant does not drag it off. This is guidance for whoever arranges conf.d/; no tool computes it for you and no check enforces it. [`da-tools migrate`](../cli-reference.en.md#migrate), which imports customer rules, works per tenant and does not produce this shape.

Three tenants have thresholds 80, 95 and 80; the median, 80, goes in `_defaults.yaml`. `db-a` carries a line with the same value, which this rule says to delete:

```yaml
# conf.d/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 80
```

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "80"
```

`db-b.yaml` writes `"95"` in the same shape, and `db-c.yaml` overrides nothing and writes `tenants: {db-c: {}}`.

`da-guard served-values --config-dir conf.d` gives `db-a` 80, `db-b` 95 and `db-c` 80. `da-guard --config-dir conf.d` names the line in `db-a` (exit 0; summary and scanned-file list omitted):

```text
### Warnings (informational)

| Tenant | Field | Kind | Message |
|--------|-------|------|---------|
| db-a | mysql_connection_usage_percent | redundant_override | tenant "db-a" overrides "mysql_connection_usage_percent" with the same value as the new defaults; remove the override and rely on inheritance |
```

**`redundant_override` is a warning and does not block a merge**: a redundant override is harmless at run time and only blurs the intent. To block on it, add `--warn-as-error` in CI (exit 1). How it is judged:

- **For a threshold key the question is "what if this line were deleted", not whether two values are equal.** The line is redundant only when, with it deleted and the tenant rebuilt, the threshold rows the exporter serves (value, severity, labels) stay the same from now on; every window of a schedule, and the time after an `expires:`, are compared too. Spellings (`80`, `"80.0"`, `"80:warning"`) and inheritance from subdirectories and profiles are therefore decided as the exporter reads them.
- **A reserved key is judged only where its value is the line's one effect**: the exporter is its only reader, and the value is a scalar equal to the inherited one (today `_silent_mode` and `_state_*`). Other reserved keys have another reader, or carry an end date or weekly windows, and comparing `/metrics` at the moment of the run would misjudge them.
- **One cause, one finding**: a line another finding already owns — a refused value, a key no reader reads — is not also reported as redundant.

## Consequences and Known Limits

- **Benefits**: a default is written once and the whole subtree inherits it; each defaults change is classified per tenant as applied, shadowed or cosmetic, so the metrics show whom a change really affected.
- **Omitting a key means "use the platform's value"** (§11). A change to the built-in table changes alerts with no diff in the customer's repo; a customer who does not accept that writes the number into the root, which pins it. Such a line is deliberate and is not covered by §12's "same means not written": that rule is about tenant files only.
- A comment-only edit of a tenant file is recorded as applied too: the tenant-file branch does not compare `merged_hash` (§7).
- A subdirectory file without `defaults:` is merged whole, so changing one of its top-level keys (such as `state_filters`) moves the `merged_hash` of every tenant in that subtree.
- The rows the built-in layer adds count toward `max_metrics_per_tenant`. Over the cap the exporter truncates, and the rows cut first can be the tenant's own; da-guard names those tenants with `cardinality_exceeded` and exits 1.

## Alternatives Considered

### A: A single hash (tenant file only)

When defaults change, it can only record every tenant as affected. The exporter rebuilds the whole config on every reload, so what the dual hash buys is correct attribution, not saved loading work.

### B: File-system events (inotify / fsnotify) instead of periodic scans

On directories mounted into a container (ConfigMap projected volumes, NFS, FUSE), file-change events are unreliable; the kernel also limits how many watches a user may hold, which a thousand-tenant tree can exhaust. The measured cost of periodic scanning is in [benchmarks §1](../benchmarks.en.md#1-scale-how-many-tenants).

### C: Concatenate lists instead of replacing them

Someone writing `group_by` means "use this instead", not "add this".

### D: Merge top-level keys such as `_routing_defaults` and `state_filters` into the effective config too

This is the most direct way to make the changes of §8 visible; three reasons rule it out:

1. **Attribution would be wrong.** Every platform routing edit would record every tenant as applied, while the actual loading work stays the same.
2. **Every stored hash would break.** `merged_hash` is the value `tenant-verify --expect-merged-hash` compares against; changing its definition makes every stored value mismatch.
3. **A deep merge cannot express routing's semantics.** A tenant's `_routing` overrides `_routing_defaults` top-level key by top-level key. When the platform's `group_wait` changes, a tenant with its own `_routing.group_wait` keeps exactly the same route, yet a deep merge could record it as affected.

### E: Other ways to provide the built-in layer

- **Have init copy the defaults and a check name the missing keys**: the signal reaches only deployments that run the check, and every key the platform adds has to be added by every customer by hand.
- **Have init re-run to update**: `init --force` rewrites every file it generated and drops every hand edit.
- **Ship the registry with the rule packs and have the exporter read the file at run time**: da-guard in CI and tenant-api do not have that file, so the three readers would answer differently, against "one tree, one answer" (ADR-203).
- **Inject the defaults only when the ConfigMap is assembled**: deployments that bring their own ConfigMap and tenant-api's Git working copy would not get them.
- **Use a listing under `optional_overrides:` as the opt-out**: the list is written in the customer's tree, so the day the platform arms a listed key, existing trees would read it as opted out, with no error.
- **Let a `null` at the root mean opt-out**: for the reason in §4, a key left blank must not silently switch an alert off.
- **Give values only to tenants whose rule pack is deployed**: the exporter does not know which rule packs are deployed and could only guess from the tree's content, and would misjudge. The extra rows do not add alerts either: an alert also needs its rule pack deployed and the metric present.
- **Delete the numbers equal to the platform's from the customer's files on upgrade**: such a number may be pinned on purpose; that is the customer's call.

### F: Other ways to compute `merged_hash`

- **Hash the field-by-field merge**: the new and old names of one threshold would sit side by side while `/metrics` serves only one, so editing a value that is already overridden would move the hash and be recorded as applied.
- **Hash what `/metrics` serves right now**: once a value passes its `expires:`, the hash would change with no file edited and be recorded as a change; differences in how a value is written, such as `80` versus `"80"`, would no longer be visible either.

### G: Other places to put thresholds

- **A complete tenant file per tenant**: changing a shared value means editing every file, and deliberate deviations are buried among repeated values.
- **Every threshold in `_defaults.yaml`**: per-tenant tuning is lost.
- **Mean as the default**: a single outlier drags the default off, and tenants that agree with the majority have to write overrides too.

## Implementation

- Inheritance, merging and hashes: `components/threshold-exporter/app/pkg/config/` (shared by the exporter, da-guard and tenant-api); the built-in table is `builtin_defaults_gen.go` in the same directory.
- Reload and change classification: `components/threshold-exporter/app/config_debounce.go`.
- The redundant-override check: `components/threshold-exporter/app/internal/guard/redundant.go`.
- Routing inheritance: `scripts/tools/ops/_grar_parse.py`, `_grar_merge.py`.
- Schemas: `docs/schemas/platform-defaults.schema.json` (`_defaults*.yaml`), `tenant-config.schema.json` (tenant files).

## Related

- [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md): conf.d/ directory hierarchy
- [ADR-207](207-configuration-split-into-immutable-configmaps.en.md): how conf.d/ is delivered to Kubernetes
- [ADR-105](105-custom-alert-engine.en.md): `_custom_alerts`; [ADR-102](102-version-aware-thresholds-via-a-version-label.en.md): thresholds per version
- [ADR-205](205-keys-no-reader-reads-are-judged-by-measurement.en.md): how a key no reader reads is judged, and what `disable` switches off
- [CLI reference: da-guard](../cli-reference.en.md#guard): the list of findings and `not_served` reasons
