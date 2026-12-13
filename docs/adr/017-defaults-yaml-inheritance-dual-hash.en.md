---
title: "ADR-017: Multi-Level _defaults.yaml Inheritance and Dual-Hash Hot Reload"
tags: [adr, defaults, inheritance, hot-reload, dual-hash, v2.7.0]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-017: Multi-Level _defaults.yaml Inheritance and Dual-Hash Hot Reload

> **Language / 語言：** **English (Current)** | [中文](./017-defaults-yaml-inheritance-dual-hash.md)

> Paired with [ADR-016](016-conf-d-directory-hierarchy-mixed-mode.en.md) (conf.d/ directory hierarchy): ADR-016 decides how config files are laid out in directories; this ADR decides how each level's defaults flow down, and how to tell which tenants a defaults change affected.

**Decision in brief**: every directory level of conf.d/ may hold a `_defaults.yaml`. A tenant's config is the defaults stacked from the root downwards, level by level, with the tenant file on top; the thresholds the platform ships armed are built into the programs that read conf.d, below the root, so the customer's files hold only overrides and opt-outs. Every tenant keeps two hashes: one of its own file, and one of the stacked result (its effective config); the second tells whether a defaults change really changed this tenant.

## Status

✅ **Accepted** (v2.7.0, 2026-04-19). Later amendments are folded into the sections they change:

| Date | What changed | Where in this ADR |
|:--|:--|:--|
| 2026-04-25 | "Defaults changed but the tenant's effective config did not" split in two: blocked by a tenant override (shadowed) and no substantive change (cosmetic) | Decision 7 |
| 2026-09-28 | Routing settings are inherited level by level along directories too | Decision 9 |
| 2026-10-08 | The effective config shows values verbatim as written; values `/metrics` does not serve are named key by key | Decision 10 |
| 2026-10-10 | The `merged_hash` of `describe_tenant.py --show-sources` / `--all` and `tenant-verify` is read from da-guard; the blast-radius report compares custom alerts separately | Decision 2 |
| 2026-10-17 | The custom-alert compiler compiles what the exporter serves, so `_custom_alerts` in a `_defaults.yaml` no longer produces rules | Decisions 5, 6 |
| 2026-10-21 | `describe_tenant` moves to showing only the custom-alert list the exporter serves, and the blast-radius report is retired | Decision 2 |
| 2026-10-27 | A subdirectory `_defaults.yaml` no longer carries keys starting with `_` (da-guard reports an error); a tenant-side `null` on such a key always means the platform default | Decisions 2, 4, 10 |
| 2026-10-27 | A threshold is read one way at every level (its text, as a number): a scalar the exporter cannot read in the root `defaults:` refuses that key alone and no longer drops the whole file; the effective config and `merged_hash` read what the exporter reads; a reserved key in the root `defaults:` reaches no tenant | Decisions 4, 6, 10 |
| 2026-10-28 | A threshold only a subdirectory writes and the root does not declare: da-guard reports an error (exit 1) | Decision 3 |
| 2026-11-15 | The thresholds the platform ships armed are built into the readers, below the root `_defaults.yaml`: a key the root does not write, writes as `null` or writes as a value it cannot read gets the platform's value; the effective config and `merged_hash` cover it; `validate-config` prints the built-in digest and what the tree does with each key | Decisions 1, 2, 3, 4, 7, 11 |
| 2026-11-16 | The root `defaults:` may write `"disable"` for a key the built-in layer gives a value, switching that family off for the whole tree; that word only | Decisions 4, 11 |
| 2026-11-21 | The keys the platform ships no value for are in the built-in layer too, valued off: the root need not declare them, and a tenant's value, its `<key>_critical` and a profile's value are served | Decision 11 |
| 2026-11-21 | A `<key>_critical` under the root `defaults:` is every tenant's critical default, which a tenant overrides; it is not served while its base has no value, and goes off with its base | Decisions 3, 11 |
| 2026-11-22 | The Helm chart's `thresholdConfig.defaults` is empty by default and writes no registry key; init no longer writes an `optional_overrides:` list either | Decision 11, Alternatives E |
| 2026-11-24 | A threshold past its `expires:` serves what the tenant would get with that line deleted (the value of the layer beneath, else the root's), for `<key>_critical` and dimensional keys too; with nothing beneath the value is still served. At the next `expires:` the tree is merged again even with no file changed | Decisions 7, 10, 11 |
| 2026-12-12 | The Helm chart has no `thresholdConfig.defaults` or `max_metrics_per_tenant` any more, so platform settings live only in the root `_defaults.yaml`; deployed with the chart, a config change is a rolling restart ([ADR-042](042-immutable-configmap-shards.en.md)) | Terms, Decision 11 |
| 2026-12-13 | `merged_hash` counts one value per threshold: a threshold written under its new and old names on different levels, or a schedule over a lower level's mapping, counts only the value the winning level wrote, the shape `/metrics` serves; it still hashes the values and types as written and ignores `expires:`. Tenants with either shape get a new hash on upgrade | Decision 7, Alternative F |

## Terms

- **Tenant file**: a file whose name does not start with `_` and that declares tenants under `tenants:`. **Platform file**: a file whose name starts with `_`, such as `_defaults.yaml`.
- **Effective config**: what applies to a tenant after every defaults level is stacked in order and the tenant file is stacked on top. Read it with `da-guard effective`, tenant-api's `GET /api/v1/tenants/{id}/effective`, or `describe_tenant.py`.
- **da-guard**: this repo's conf.d/ checking tool. `da-guard effective` prints the effective config tenant-api's `/effective` would return, and `da-guard served-values` prints the values the exporter's `/metrics` would serve.
- **`/metrics`**: the metrics the exporter exposes to Prometheus; thresholds are served as `user_threshold` series. `da-guard served-values` prints the values it serves.
- **Hot reload**: the exporter rescans the directory periodically and applies new config without a restart. Deployed with the chart on Kubernetes, the configuration is immutable ConfigMap shards, and a config change is a rolling restart, not a hot reload ([ADR-042](042-immutable-configmap-shards.en.md)); this ADR's two hashes are still computed as each new pod loads.

## Context

conf.d/ used to have a single `_defaults.yaml` at its root. Once ADR-016 allowed conf.d/ to be split into directories, three questions needed answers:

1. Which directories may hold a `_defaults.yaml`?
2. How are values from upper and lower levels merged?
3. When one level's `_defaults.yaml` changes, which tenants are affected?

The existing hot reload hashed (SHA-256) only the tenant file, to tell whether that file changed. But a tenant's effective config also depends on the defaults it inherits, so the tenant file alone cannot answer question 3. Hence a second hash.

## Decision

### 1. Every directory level may hold a `_defaults.yaml`

```
conf.d/
├── _defaults.yaml              ← root: platform-wide defaults
├── {domain}/
│   ├── _defaults.yaml          ← domain level
│   └── {region}/
│       ├── _defaults.yaml      ← region level
│       └── {env}/
│           ├── _defaults.yaml  ← env level
│           └── tenant-001.yaml
```

The order is root → each level downwards → tenant file; what is applied later overrides what was applied earlier. Every level is optional, and the depth is not limited to the levels shown.

Below the root there is one more layer, the **built-in layer**: the thresholds the platform ships armed, with the platform's values, compiled into the programs that read conf.d rather than kept in a file of conf.d (Decision 11). The full order is therefore built-in layer → root → each level downwards → tenant file.

### 2. Merge rules

| Value type | Rule | Example |
|:--|:--|:--|
| Mapping | Deep merge: keys added by the lower level are kept; a key present in both takes the lower level's value | upper `{p: 1, q: 1}`, tenant `{q: 9}` → `{p: 1, q: 9}` |
| List | Replaced whole, never concatenated | upper `[ns-a, ns-b]`, tenant `[ns-c]` → `[ns-c]` |
| Scalar (number, string) | The lower level overrides | upper `200`, tenant `"150"` → `"150"` |

A value from the built-in layer is marked `{"layer": "builtin"}` in `da-guard effective`'s `key_sources`, with no `file` and no `level`.

Three exceptions:

- **`_metadata` is not inherited**: `_metadata` written at an upper level does not appear in the tenant's effective config. A root platform file's `tenants.<id>._metadata` is not part of this chain: it merges with the tenant file's `_metadata` key by key ([#2370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2370); the rule is in [config-driven](../design/config-driven.en.md)).
- **A subdirectory `_defaults.yaml` does not carry keys starting with `_`** (the routing keys `_routing` and `_routing_*` aside, see Decision 9): see Decision 4.
- **`_custom_alerts` (tenant custom alerts, see [ADR-024](024-version-aware-threshold-via-dimensional-label.en.md)) is not merged across levels**: each tenant takes it from one place only — its own, else its `tenants:` entry in a root platform file, else the bound profile; a subdirectory `_defaults.yaml`'s list is marked `not_served` and not served (see ADR-024 §3 "Where a recipe is declared"). tenant-api, da-guard and `describe_tenant.py` all follow this rule: the effective config `describe_tenant.py` shows is the one da-guard computes, and beside it the tool lists `custom_alerts` — the exporter's verdict on each entry of the list the exporter takes (name, recipe and status: `served`, switched off `disabled`, `rejected`, or `duplicate` of an earlier entry); a list marked `not_served` is not among them. `merged_hash` is da-guard's value too, the same as tenant-api's, and does not change with file names. "What does this conf.d change affect" is answered by config-diff ([ADR-037](037-config-diff-compares-rendered-output.en.md)); the blast-radius report that answered the same question by reading `describe_tenant`'s output is retired.

### 3. Example

`conf.d/_defaults.yaml` (root):

```yaml
defaults:
  pg_stat_activity_count: 500
  pg_replication_lag_seconds: 30
  pg_locks_count: 300
```

`conf.d/finance/_defaults.yaml` (domain level, finance is stricter):

```yaml
defaults:
  pg_stat_activity_count: 200
  pg_locks_count: 100
```

`conf.d/finance/fin-db-001.yaml` (tenant file):

```yaml
tenants:
  fin-db-001:
    pg_stat_activity_count: "150"
```

Output of `da-guard effective --config-dir conf.d` (excerpt; `…` stands for the built-in layer's other keys):

```json
"effective_config": {
  "container_cpu": 80,
  …
  "pg_connections": 80,
  "pg_locks_count": 100,
  "pg_replication_lag": 30,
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

`da-guard served-values --config-dir conf.d` shows `/metrics` serving the same values: `pg_locks_count` 100, `pg_replication_lag_seconds` 30, `pg_stat_activity_count` 150, plus every key of the built-in layer. `merged_hash` covers the built-in values, so it moves when the platform changes the built-in table (Decisions 7, 11).

Two things to notice in this example:

- **The tenant's value is quoted; the values under `defaults:` are not.** A tenant threshold is a string or an object with a schedule, and an unquoted number is rejected by `check_confd_schema.py`; platform defaults take numbers only.
- **A subdirectory can only change thresholds the root declares; a key the built-in layer gives a value counts as declared.** A subdirectory writing `pg_connections: 60` gets 60 on `/metrics` even when the root does not write it. Remove `pg_locks_count` from the root and the effective config still shows 100, but `/metrics` does not serve it. Every tenant in `da-guard effective` has a `not_served` field that lists, key by key, the values the effective config shows but `/metrics` does not serve, with the reason; here it is `undeliverable`, and da-guard reports `subtree_default_undeliverable` and exits 1. The fix is to declare the threshold in the root `_defaults.yaml` or under `optional_overrides:`. A `<base>_critical` a subdirectory writes needs more: its base must hold a value in the root `defaults:` or from the built-in layer (off included, see Decision 11; the exporter serves a critical row only for such a base); for a base outside the built-in layer, declaring it under `optional_overrides:` or writing it as null at the root is not enough, and the key is `undeliverable` too — a root `defaults:` value for that same `_critical` key changes nothing: it is the critical default of a tenant that writes none, served only over a valued base as well.

### 4. A threshold written as `null` is the same as not writing it at that level

A threshold key written as `null` in a tenant file or a subdirectory `_defaults.yaml` does not switch the alert off (for `null` in the root `defaults:`, see the second item below); to switch it off, write `"disable"` in either of those places. The root `defaults:` takes `"disable"` only for a key the built-in layer gives a value (Decision 11), and it then switches that family off for the whole tree; the rules are in Decision 11. Any other key has nothing to switch off at the root: a root default is a number only, so `disable` is a value the exporter cannot read and it refuses that key alone — no default row for it, the file's other thresholds served; `check_confd_schema.py` does not reject it, and da-guard reports `root_default_refused` and exits 1.

- When a tenant file or a subdirectory `_defaults.yaml` writes `null`, `/metrics` (`da-guard served-values`), `/effective` (`da-guard effective`) and `describe_tenant` give the same result as when that level does not write the key. A `null` in a tenant file (`kx:` and `kx: ~` included), however, is rejected by `check_confd_schema.py`; to keep the inherited value, a tenant deletes the key.
- When the root `_defaults.yaml` writes `null` under `defaults:`, the root does not declare that threshold. A key the built-in layer gives a value falls to the built-in value and `/metrics` serves the platform's value; for any other key `/metrics` serves no series (not a threshold of 0): a value the tenant supplies is named by da-guard's `root_default_null_undeclared`, a value a subdirectory `_defaults.yaml` supplies by `subtree_default_undeliverable`. If the same key is listed in the root's `optional_overrides:`, the tenant's value is served as usual. (`optional_overrides:` is a list of key names at the top level of the root `_defaults.yaml`: it declares that these thresholds exist without giving them a platform default, so they are served only when a tenant writes them.)

**Why `null` does not mean "off"**: in YAML, `kx:` followed by nothing parses to `null`, exactly like `kx: ~`. If `null` meant off, forgetting to fill in a value would silently switch an alert off. When config is wrong, an extra alert is better than a missing one.

Other keys behave differently with `null`:

- **The four routing fields** (`group_by`, `group_wait`, `group_interval`, `repeat_interval` under `_routing`): `null` means "do not inherit the upper value", and the generated route omits the field. `""`, `0` and `[]` have the same effect.
- **`_routing.receiver` cannot be used this way**: when a tenant writes `receiver: null`, the route generator prints a WARN and skips the tenant, whose alerts go back to Alertmanager's root route.
- **Other keys starting with `_`** (reserved keys, such as `_silent_mode`, `_severity_dedup`, `_state_<filter>`): a `null` on the tenant side (the tenant file, a root platform file's `tenants:` entry, a profile) — `kx:`, `kx: ~`, or (for a key other than `_metadata`, `_routing`, `_routing_defaults`, `_routing_enforced`) `kx: {default: null}` — deletes the value handed down, and the tenant gets the platform default: `_state_<filter>` follows the root `state_filters` entry's `default_state`, `_severity_dedup` is on, `_silent_mode` silences nothing; `/metrics` and `/effective` agree. `check_confd_schema.py` rejects most such `null`s in a tenant file or a root platform file's `tenants:` entry — to get the platform default, delete the key; `_severity_dedup: ~` is the exception the schema allows, and it means the default, on.

**A subdirectory `_defaults.yaml` does not carry keys starting with `_`** (the routing keys `_routing` and `_routing_*` aside; the route generator judges them): the exporter never applies `_state_*`, `_silent_mode`, `_severity_dedup`, `_metadata`, `_profile` and the like written in a subdirectory's defaults, whatever the value. Everything else depends on two things — whether the subdirectory's value is `null`, and what the tenant side (the tenant file, a root platform file's `tenants:`, a profile) writes for the same key:

| Subdirectory value | Tenant side | da-guard `subtree_default_reserved_key` | The key in `/effective` | `not_served` | `/metrics` serves |
|:--|:--|:--|:--|:--|:--|
| non-null | not written | reported (error) | absent | `value_rejected`, naming the subdirectory file | the platform default |
| non-null | non-null | reported (error) | the tenant side's value | not listed | the tenant side's value |
| non-null | `null` | reported (error) | absent | `value_rejected`, naming the subdirectory file | the platform default |
| `null` | not written | not reported | absent | not listed | the platform default |
| `null` | non-null | not reported | the tenant side's value | not listed | the tenant side's value |
| `null` | `null` | not reported | absent | not listed | the platform default |

- "The platform default": `_state_<filter>` follows the root `state_filters` entry's `default_state`, `_severity_dedup` is on, `_silent_mode` silences nothing, `_metadata` is all empty.
- "`null`": `kx:` and `kx: ~`, for every `_` key. `kx: {default: null}` counts as `null` for every key in a subdirectory `_defaults.yaml`; on the tenant side it does not for `_metadata`, `_routing`, `_routing_defaults` and `_routing_enforced` — those keys keep their whole mapping, and `default:` is just a field of it (e.g. `tenants.t1` in the root platform file `_platform.yaml` gives `_metadata: {owner: plat}` and the tenant file writes `_metadata: {default: null}`: the served `owner` is still `plat`).
- The `not_served` cell's reason: `value_rejected` for a key the registry lists, `unregistered` for a `_` key it does not (such as `_x`); `file` is the deepest subdirectory file writing a non-null value. The cell is there only when `/effective` does not show the key: usually because the tenant side supplies no value of it (rows 1 and 3 above); for `_metadata` see the next point.
- `_metadata` never appears in `/effective` from any layer (see Decision 2), so a non-null subdirectory `_metadata` is always listed in `not_served` with the subdirectory file, even when the tenant writes its own; the tenant's `_metadata` is served as usual.
- da-guard's message names every subdirectory file writing the key, with the value where it renders as one line of YAML (otherwise the file alone); `_custom_alerts` gets a message of its own that names the files only and says where the list belongs, and a key the registry does not list and a `_state_<filter>` whose filter the root does not declare each get their own fix. The exit code is 1. To give some tenants a value, write it in each one's own `tenants:` entry; for `_state_<filter>` the root's `default_state` is the other option (it changes the whole tree).
- `merged_hash` is still computed by the merge rules and moves only when the merged result changes: it moves when the tenant side does not write the key and a non-null subdirectory value changes, or when both sides write a mapping (merged key by key); it does not move when the tenant side writes a scalar or a `null`, or for `_metadata` (the merge skips it). What is served is unaffected either way.

Example: the root has `state_filters: {maintenance: {default_state: enable}}`, `team/_defaults.yaml` has `defaults: {_state_maintenance: disable}`, and `team/t1.yaml` has `tenants: {t1: {}}`. `t1`'s maintenance filter is on, as the root says; `/effective` has no `_state_maintenance`, `not_served` has `_state_maintenance: {reason: value_rejected, file: team/_defaults.yaml}`, and da-guard exits 1. With `_state_maintenance: disable` moved into `t1`'s entry and the subdirectory line deleted, the filter is off and da-guard exits 0.

When `defaults:` itself is `null` (`defaults:` followed by nothing), the whole file is treated as having no `defaults:`.

### 5. Which keys of a `_defaults.yaml` enter the effective config

**Keys under `defaults:` enter the effective config and `merged_hash`.** So do the `tenants:` block of a root platform file and the `profiles:` block of a root file whose name starts with `_`, usually `_profiles.yaml` (see below). A subdirectory file without `defaults:` is merged whole as defaults; the schema, however, allows only a fixed set of keys at the top level of such a file, so a threshold key written there directly (for example `cpu: 80`) is rejected by `check_confd_schema.py`. The root `_defaults.yaml` must have `defaults:`: without it the exporter does not read its thresholds, `/effective` still shows them, and `not_served` marks them `root_defaults_unwrapped`.

Each key below has its own reader, and a change to it is not necessarily reflected in `merged_hash`. After changing one, confirm the change where it is read:

| Key you changed | Where to confirm |
|:--|:--|
| `state_filters` | `user_state_filter{tenant,filter,severity}` on `/metrics` |
| `_routing_defaults`, `_routing_enforced` | the full output of `generate_alertmanager_routes.py --config-dir conf.d/ --output-alertmanager --dry-run`, before vs after |
| `_custom_alerts` | `custom_alerts` in `da-guard served-values` (`_custom_alerts` in a `_defaults.yaml` is not served and not compiled into rules, see [ADR-024](024-version-aware-threshold-via-dimensional-label.en.md) §3) |
| `max_metrics_per_tenant` | see below |

This table is not complete. For a key that is not in it, find the code that reads it before deciding whether the change took effect.

**The `tenants:` block of a root platform file** (written in `_defaults.yaml` or in any other root file starting with `_`, such as `_ops.yaml`; when the root holds both `_defaults.yaml` and `_defaults.yml`, only the former is read and the latter is ignored whole with a WARN) holds the platform's defaults for existing tenants. It enters the effective config and `merged_hash`: adding `tenants: {fin-db-001: {_silent_mode: warning}}` to the example's root, for instance, adds `_silent_mode: warning` to `fin-db-001`'s effective config, `key_sources` marks it `layer: platform`, `platform_overlay` names the file and key that supplied it (`_ops.yaml` when it is written there), `merged_hash` moves from `277912adb490c0d1` to `ab59555a501110c2`, and `/metrics` gains `user_silent_mode{tenant,target_severity}`. For the same key the tenant file wins, whatever the file names sort as; a tenant no tenant file declares is ignored with a WARN (a platform file cannot create a tenant); the `tenants:` block of a platform file in a subdirectory is not read, and both the exporter and the route generator log a WARN.

**The root `profiles:` block** (usually written in `_profiles.yaml`) enters too: when a tenant picks a profile with `_profile: std`, the profile's values enter its effective config (`key_sources` marks them `layer: profile`); when a value in the profile changes, the `merged_hash` moves for the tenants whose `key_sources` mark that key `layer: profile` with `file` naming the file that changed, and `tenant-verify --expect-merged-hash` given the hash recorded before the change exits 1; tenants for which the key is overridden by their tenant file or by a root platform file's `tenants:` block are unaffected.

**`max_metrics_per_tenant`** caps how many threshold series one tenant may serve, and is read only from the top level of the root `_defaults.yaml`; written in a subdirectory `_defaults.yaml` or a tenant file it is ignored with a WARN, so a tenant cannot raise its own cap. Unset or 0 means a cap of 500; a negative value means no truncation. The Helm chart has no value for it; write it in conf.d's root `_defaults.yaml`.

### 6. Do not indent top-level keys into `defaults:`

Indenting a top-level key into `defaults:` to make it "appear in the effective config" has an outcome that depends on the value's type, and the schema check (`check_confd_schema.py`) answers `OK` to each:

- **The value is a mapping or a list**: the exporter drops the **whole file**, logs `ERROR: skip unparseable defaults/profiles file …`, sets `da_config_defaults_unusable{reason="parse_failure"}` to 1, and the file's other thresholds disappear with it.
- **The value is a scalar that does not read as a number** (e.g. `mysql_connection_usage_percent: abc`): that key alone is refused, the file's other thresholds are served, and da-guard reports `root_default_refused`.
- **The key is a reserved key and its value a number or a string** (e.g. `_severity_dedup: disable`, `_silent_mode: warning`): the exporter reads the root `defaults:` for thresholds only, so the value reaches no tenant, while the effective config shows it as inherited (`not_served`: `root_defaults_reserved`). da-guard reports `root_defaults_reserved_key` (error) and `validate-config` fails, with a message that says where the key belongs. A mapping or list value drops the whole file, as above; a `null` value gets no da-guard finding and the effective config does not show the key. A `_` key the registry does not list (e.g. `_myth: 5`) does nothing, and `validate-config` WARNs that no reader reads it.
- **The value is a number**: it becomes one threshold series per tenant, with no warning. Indenting `max_metrics_per_tenant: 100`, for example, adds `user_threshold{component="max",metric="metrics_per_tenant"} 100` to `/metrics`.

The readers of these keys look only at the document's top level, so an indented key is not there for them:

- With `_routing_defaults` indented, every tenant with neither its own `_routing` nor a routing profile loses its whole route; the route generator exits 0 with no error and no warning.
- `_custom_alerts` itself is neither served nor compiled into rules, indented or not: the custom-alert compiler compiles what the exporter serves.

### 7. Dual hash and reload

| Hash | How it is computed | Purpose |
|:--|:--|:--|
| `source_hash` | SHA-256 of the tenant file's bytes, first 16 hex characters | did the tenant file change |
| `merged_hash` | SHA-256 of the levels' written values laid into one (rules below) as canonical JSON (keys sorted, no whitespace), first 16 hex characters | did the config the tenant gets change |

Checked against `fin-db-001` from the example (the second command sorts the effective config's keys and drops whitespace before hashing):

```bash
$ sha256sum conf.d/finance/fin-db-001.yaml | cut -c1-16
45006e7b8bf54ba3
$ da-guard effective --config-dir conf.d | jq -jcS '.tenants["fin-db-001"].effective_config' | sha256sum | cut -c1-16
277912adb490c0d1
```

So `sha256sum` of any file never matches a `merged_hash`. And because `merged_hash` looks only at the laid-up result, changing or removing the root's `pg_locks_count` in the example leaves `fin-db-001`'s `merged_hash` at `277912adb490c0d1`: the finance level already overrides it.

**How the levels are laid into one**: from lowest to highest, the levels are the built-in layer, each `_defaults.yaml` from the root to the deepest, and the tenant side (the root platform files' `tenants:` entries, the profile and the tenant file, first combined into one level as Decision 5 describes).

- **One value per threshold**: when a threshold (a key not starting with `_`) has a scalar, a list or a schedule (a mapping with `default:`) as its value, the highest level that writes it wins whole, and the key is spelled as that level wrote it. What the lower levels write is not counted, whether under the new name or the old one (for example `mysql_threads_running` and its old name `mysql_cpu`), and a schedule is not merged field by field with a lower one. This is the shape `/metrics` serves.
- **Other keys merge field by field**: keys starting with `_` and mappings that are not schedules deep-merge as in Decision 2 (mapping into mapping key by key, otherwise the higher level replaces the value); a `_` key written as `null` deletes the lower value; `_metadata` is not inherited.
- **The written values are hashed**: the YAML type counts, so `80` and `"80"` hash differently (`80` and `80.0` are the same JSON number and hash alike); thresholds such as `0x1F`, `.nan` and `true` keep their text. Values `/metrics` does not serve are hashed as written too, such as a value the root refuses or a `_` key a subdirectory writes.
- **No clock**: `expires:` does not affect `merged_hash`, so the hash never changes on its own when a value expires and no file was edited.

So `merged_hash` is usually the value the command above computes from the effective config, but not always: the effective config shows what `/metrics` serves (Decision 10), and the two can differ on values `/metrics` does not serve.

Example: the root writes `mysql_threads_running: 30`, `team/_defaults.yaml` writes 40 under the old name `mysql_cpu`, and the tenant `team/db-1.yaml` writes `tenants: {db-1: {_silent_mode: disable}}`. `/metrics` serves 40; `db-1`'s `merged_hash` is `3eb0162384ff674e`, the same as for the tree whose root also writes 30 under the old name `mysql_cpu`, and changing the root's 30 to 35 leaves it unchanged.

**Hash changes on upgrade**: versions before "one value per threshold" counted both names of a threshold and merged a schedule field by field with the lower one, so tenants with either shape get a new `merged_hash` after the upgrade (the example above was `6b4c9f88263216cf`, and `1714f3a1196ec9e3` with the root at 35). Other tenants keep theirs. Snapshots compared with `tenant-verify --expect-merged-hash` must be taken again after the upgrade, before the next config change.

The built-in values are in the effective config too: when the platform changes one value of the built-in table, the `merged_hash` of every tenant that does not override that key moves, which is exactly the question it answers. A tree whose root writes every built-in key with the platform's number gets the same effective config and `merged_hash` for every tenant with or without the built-in layer.

**When reloads happen**: the exporter scans conf.d/ every 30 seconds (`-reload-interval`). After it sees a change it waits 300 ms (`-scan-debounce`) before reloading. This wait is called debouncing: changes that arrive close together are folded into one, so a `git pull` that changes 20 files triggers a single reload.

A reload also happens with no file changed: the config is merged for the current instant, and a threshold past its `expires:` is as if not written — except when nothing beneath gives the key a value, and then it is still served (Decision 10). So at the tree's next `expires:` the exporter merges again, after the same debounce; when the clock is set back before the last `expires:` that passed, the next scan merges again too. When the new merge never commits (the load is refused, say), the exporter keeps serving the previous answer, expired values included, as with any frozen config; `da_config_valid_until_unixtime_seconds` stays at the instant that passed, and the alert `ConfigExpiryRebuildOverdue` fires once that is more than 5 minutes ago.

**Every reload rebuilds the whole config.** The two hashes decide what a change is recorded as, for the metrics, including the affected-tenant count (`da_config_blast_radius_tenants_affected`, how many tenants one change affected):

```
the tenant file's source_hash changed  → applied (reason=source; a new tenant reason=new; a deleted file reason=delete)
otherwise, a _defaults.yaml on the chain changed:
  merged_hash changed                    → applied (reason=defaults)
  unchanged, every changed key is overridden by the tenant  → shadowed
  unchanged, no key under defaults: changed                 → cosmetic (e.g. comments, order or whitespace only, or only the _routing_defaults in the root _defaults.yaml)
```

A change to one tenant's entry in the `tenants:` block of a root platform file takes the reason=defaults branch too: that tenant is recorded as applied when its `merged_hash` moved, and as shadowed when the changed key is overridden by its tenant file.

Known gap: the tenant-file branch does not compare `merged_hash`, so a comment-only edit of a tenant file is also recorded as applied (reason=source).

| Metric | Type | Labels | Description |
|:--|:--|:--|:--|
| `da_config_scan_duration_seconds` | histogram | — | duration of one scan |
| `da_config_reload_trigger_total` | counter | `reason`: `source` / `defaults` / `new` / `delete` | per-tenant count of changes recorded as applied |
| `da_config_defaults_change_noop_total` | counter | — | count recorded as cosmetic |
| `da_config_defaults_shadowed_total` | counter | — | count recorded as shadowed |
| `da_config_blast_radius_tenants_affected` | histogram | `reason` / `scope` / `effect` | distribution of tenants affected per reload; the list of each label's values is the one in the /metrics HELP |

Hashes are never used as metric labels, to keep the series count from exploding; `_defaults.yaml` produces no series of its own either — its values count towards each tenant's thresholds and are subject to `max_metrics_per_tenant`.

### 8. Changes to some top-level keys are invisible in the effective config

For example, the root's `_routing_defaults` and `state_filters` do not enter the effective config and leave `merged_hash` unchanged, so no tool whose input is the effective config or `merged_hash` sees these changes: `/effective`, `describe_tenant`, `tenant-verify`. This is a cost accepted deliberately so that Decision 7 records changes correctly (see Alternative D for why), but it has two consequences to know:

- **`effect="cosmetic"` does not mean only a comment changed.** A change that only edits the `_routing_defaults` in the root `_defaults.yaml` and one that only adds a comment are both recorded by the exporter as `effect="cosmetic"`.
- **`da-tools tenant-verify --expect-merged-hash` is not evidence here.** It exits 1 when the hash differs, but after a change to only the root's `_routing_defaults` it exits 0: exit 0 means this face is not covered, not that a rollback was verified.

A separate mechanism that compares such platform top-level keys is tracked in [#1516](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1516).

### 9. Routing settings are inherited level by level along directories

The root's `_routing_defaults` does not enter the effective config (a tenant's own `_routing` does), but routing settings have their own inheritance chain along the same directory tree. The exit codes below are `generate_alertmanager_routes.py`'s; on exit 2 nothing is generated.

**Where they are read**: at the root, `_routing_defaults` and `_routing_enforced` are read from the top level of any file whose name starts with `_`. In a subdirectory, each level reads only the `_routing_defaults` at the top level of that level's `_defaults.yaml` (or `_defaults.yml`); one written in any other `_` file of a subdirectory is skipped with a WARN, and `--validate` exits 1.

**How they merge**: each level's `_routing_defaults` is merged shallowly, top-level key by top-level key, the deeper level winning; then the routing profile is applied, and finally the tenant's own `_routing`:

```
rd(t)       = root._routing_defaults ⊕ level 1 ⊕ … ⊕ the tenant's own level
resolved(t) = rd(t) ⊕ profiles[t._routing_profile] ⊕ t._routing

  a ⊕ b: each top-level key of b replaces a's key of the same name whole, without recursing
```

For example, when the root supplies `receiver` and `group_wait: 60s` and `a/_defaults.yaml` supplies `group_wait: 10s`, a tenant under `a/` gets the root's `receiver` and 10s. The merge is shallow because deep-merging `receiver` would keep the upper level's `api_url` when a lower level switches `type` from `slack` to `pagerduty`, mixing the fields of two receiver types.

**Limits**:

- A subdirectory's `_routing_defaults` may not write `receiver` or `overrides` as `null` (exit 2); otherwise every tenant in the subtree without its own receiver would lose its route.
- `_routing_enforced` (the route the platform enforces) is accepted only at the root; in a subdirectory it exits 2. An enforced route scoped to one subtree is not supported today; it will be reconsidered when a customer or team explicitly needs an on-call (NOC) route that applies to one subtree only.
- A routing profile (`_routing_profiles.yaml`) may live in a subdirectory and is visible only to tenants at that level and below; a name may be defined only once in the whole tree, and a duplicate exits 2.
- A domain policy (`_domain_policy.yaml`) may live in a subdirectory and constrains only that subtree; naming a tenant outside the subtree has no effect — an error with `--strict` (exit 1), a WARN otherwise. Policies of different levels stack: a tenant must satisfy each of them.
- The same tenant id declared in two files exits 1.

### 10. When the effective config and `/metrics` disagree

On the same tree, `/effective` and `/metrics` can give different values — for example a subdirectory value the root does not declare, or a file with broken syntax. The decisions:

1. **The effective config shows the value each level wrote, verbatim, deleting and changing nothing.** A threshold YAML would type as another number is shown as its text, which is what the exporter reads: a subdirectory writing `017` shows `"017"` and `/metrics` serves 17; writing `0x1F` shows `"0x1F"`, named `value_rejected`, and `/metrics` serves the level above's value. The one exception is a key starting with `_` that a subdirectory `_defaults.yaml` writes: neither side applies it, the effective config does not show the subdirectory's value, and when `not_served` lists it is in Decision 4's table. A value `/metrics` does not serve is named key by key in each tenant's `not_served`, with the reason and the file of the value shown. The reasons are a closed set; the full list is in [the CLI reference for `da-guard effective`](../cli-reference.en.md#guard).
2. **Reasons come from the exporter's own verdicts while loading and resolving, never from comparing the two outputs.** A legal spelling's text and the served value can differ by design (for example `"60:critical"`), so comparing values would misjudge.
3. **An empty `not_served` does not mean `/metrics` serves what the effective config shows.** For example, when a tenant override has expired (`expires:`), the effective config shows the text as written, `/metrics` serves what the tenant would get with that line deleted (the value of the layer beneath, else the root's), and `not_served` is still empty.
4. **A `_defaults.yaml` on the chain with broken syntax does not make the tenant disappear.** The exporter does not read that file; `/effective` reads it as empty, still returns the tenant and lists the file in `chain_parse_failed`, and `merged_hash` is computed over the chain without it. tenant-api answers HTTP 200, `da-guard effective` exits 3, and da-guard's main check also stops with exit 3.
5. **Keys keep the author's spelling.** A retired spelling (for example `mysql_cpu`) is not `not_served`: `/metrics` serves the same threshold under its current name, and `da-guard served-values`' `aliases` maps the two spellings.

### 11. The built-in layer: the readers carry the thresholds the platform ships armed

The threshold registry (`rule-packs/threshold-registry.yaml`, the one source of every threshold key) marks the keys the platform ships armed `arming: default`. Those keys and their platform values are compiled into the exporter, da-guard and tenant-api (the three share one Go library; `da-tools validate-config` takes its answers from da-guard), below the root `_defaults.yaml`: the built-in layer. Keys the registry marks `operator` (the platform claims no value; the deployer calibrates one) are in it too, valued off (see "Keys the platform ships no value for" below); no `_critical` key is.

**Why**: before, `da-tools init` copied the platform's defaults, numbers included, into the customer's root `_defaults.yaml`. That file then belonged to the customer, so neither a key the platform armed later nor a recalibrated value reached it: the matching alert never fired, with no error. The Helm chart's values move with the chart and the customer writes only the difference; the conf.d side had nothing like it. Now the customer's tree holds only overrides and opt-outs, and the defaults ship with the readers: the root `_defaults.yaml` that `da-tools init` and `da-tools scaffold` generate does not write these keys, and its comment explains the forms in the table below without listing numbers (a number in a comment goes stale too; `da-tools validate-config`'s `platform_defaults` row gives the values in force). In an existing tree a number equal to the built-in value is a copy, which that row notes; `da-tools migrate-builtin-defaults` removes them, and a value counts as a copy when removing it leaves every tenant's served rows unchanged.

**One rule decides all of its behaviour: a value from the built-in layer has the effect of the same number written under the root `defaults:`; only the source differs.** A key the root gives a number takes the root's number; a key the root does not write, writes as `null` (Decision 4) or writes as a value it cannot read (da-guard still reports `root_default_refused`) takes the built-in value. So every existing rule for "a key with a value in the root `defaults:`" holds for a key the built-in layer gives a value: a subdirectory or a tenant can override it or switch it off with `"disable"`; a tenant's `<key>_critical` is served as a critical row; a tenant writing the key is not judged read by no reader ([ADR-038](038-unread-keys-judged-by-readers.en.md) decision 7); a `"disable"` stops counting once it expires (`expires:`), and the base row comes back.

| Wanted | How to write it |
|:--|:--|
| The platform's value, following its later recalibrations | Do not write the key |
| A number of your own for the whole platform (which also pins it: it no longer follows the platform) | `<key>: 70` under the root `defaults:` |
| No such alert by default across the platform (a subdirectory, a profile or a tenant that gives the key a value turns it back on) | `<key>: "disable"` under the root `defaults:` |
| No such alert for one subdirectory or one tenant | `<key>: "disable"` in the subdirectory `_defaults.yaml` or the tenant file |
| A number of its own for one tenant | `<key>: "70"` in the tenant file |

The state of the root file decides whether the built-in layer gives values:

| Root `_defaults.yaml` | Built-in layer |
|:--|:--|
| Absent, or its `defaults:` is empty | Gives values. This is a legal tree |
| Cannot be read: a syntax error, or the file is there but cannot be read (for example a symlink to a file that does not exist) | Gives none; the whole tree serves no default row (da-guard exits 3). A root that cannot be read hides the overrides and opt-outs written in it; serving the platform's values then would switch on alerts the customer switched off |

The built-in layer gives every tenant its values, whether or not the matching rule pack is deployed: an extra row is not an extra alert, since an alert also needs the rule pack deployed and the metric present. The Helm chart carries no defaults; a number the deployment writes goes in the root `_defaults.yaml`, and is a number the root writes.

**Keys the platform ships no value for: the built-in layer gives them off.** A key the registry marks `operator` is valued off in the built-in layer. Off counts as "a value in the root `defaults:`", so the rule above holds for it: a value from a tenant, a profile or a subdirectory is served, and a tenant's `<key>_critical` is served as a critical row even when the tenant gives no base value; but off itself serves no base row and switches no family off. A customer's root therefore no longer writes these keys under `defaults:` or lists them under `optional_overrides:` for tenants to set them. A number at the root still replaces off, `null` is no write (still off, the tenant's value is served), and `"disable"` switches the family off as described under "`"disable"` at the root" below. A root that still lists these keys under `optional_overrides:` is fine: the listing is redundant for a key of the built-in layer and does not stop a profile from giving it a value. Two things differ from a key with a number: `expires:` applies to these keys only when a layer beneath gives a value (a root platform file's `tenants:`, a profile or a subdirectory `_defaults.yaml`; past its `expires:` that layer's value is served); with no layer beneath, lapsing would mean falling back to off and the alert would go away in silence, so a value past its `expires:` is still served, tenant-api refuses the write, and for one already on disk the exporter logs a WARN each time it loads the config; and the `platform_defaults` row of `validate-config` lists them one line per rule pack, with how many tenants set a threshold or `disable` for each (`0/N` means the key's alerts never fire for any tenant).

Example: the root `_defaults.yaml` writes only `defaults: {jvm_threads: "disable"}`, and the tenant file:

```yaml
tenants:
  t1:
    redis_connected_clients: "200"
    redis_replication_lag_critical: "60"
    jvm_threads: "500"
  t2: {}
```

`da-guard served-values` gives `t1` these redis and jvm keys (excerpt): `redis_connected_clients` 200, severity `warning`; `redis_replication_lag_critical` 60, severity `critical` (no base value, the critical row is served); `jvm_threads` 500 (the root switches the family off; the tenant's value brings it back). `t2` has no row for either pack. da-guard exits 0.

**`"disable"` at the root**: switching off is written the same way at every level. `<key>: "disable"` under the root is inherited by every tenant, with the effect of the same line in a subdirectory `_defaults.yaml`, one level up: the whole family is off (the base, `<key>_critical`, the dimensional keys; [ADR-038](038-unread-keys-judged-by-readers.en.md) decision 8); where a subdirectory, a profile or the tenant gives the key a value, the whole family comes back in that scope, the tenant's own `<key>_critical` included; a tenant's own `"disable"` past its expiry falls back to the inherited root `"disable"`, not to the platform's value. A `<key>_critical` or dimensional key in a tenant file switched off this way gets a `disable_cascade` warning from da-guard's key verdict, which does not block. The `platform_defaults` row of `validate-config` marks the key `opted_out`.

The root's `"disable"` is stricter than a subdirectory's:

- **The word `disable` only** (any letter case). A subdirectory also reads `false`, `off` and `disabled` as off; if the root took those aliases, `helm --set …=false` would quietly switch a family off for the whole tree. At the root they are values the exporter cannot read: da-guard reports `root_default_refused` (exit 1) and the key keeps the platform's value.
- **No schedule and no `expires:`**. A root value is a scalar only; a root file holding a schedule does not read as a whole, and the built-in layer is withheld (table above). A time-boxed switch-off goes in a subdirectory or a tenant file.
- **Only for a key of the built-in layer** (one with a number or one valued off). Any other key is a value the exporter cannot read, as in Decision 4.
- **The root may not also give a value to the same family**. When the root writes `<key>: "disable"` and also gives `<key>{…}` a value, that value goes off with the base and reaches no tenant that does not give the base a value of its own; when it gives `<key>_critical` a value, that critical default goes off with the base too and reaches no tenant either. Either way the root contradicts itself; da-guard reports `root_disable_family_value` and exits 1.

The root's `optional_overrides:` (a list of key names that declares "the platform knows this key but gives it no value") does not touch the built-in layer. When the root lists a default-armed key there while its `defaults:` does not write the key (or writes it `null`), da-guard reports `root_optional_builtin` and exits 1: listing the key does not switch its alert off; to switch it off for the whole tree, write `"disable"` under the root `defaults:`.

Example: `conf.d/_defaults.yaml` writes `defaults: {redis_connected_clients: 1000}` and `conf.d/t1.yaml` writes:

```yaml
tenants:
  t1:
    pg_connections: "70"
    pg_replication_lag_critical: "60"
    container_cpu: "disable"
```

`da-guard served-values --config-dir conf.d` gives `t1` (excerpt): `pg_connections` 70 (the tenant's override), `pg_replication_lag` 30 (built-in layer), `pg_replication_lag_critical` 60 with severity `critical` (the base has a built-in value, so the tenant's critical is served), `redis_connected_clients` 1000 (root), and every other key of the built-in layer; `container_cpu` is switched off by the tenant's `"disable"` and has no row.

Opting out for the whole platform: add `pg_replication_lag: "disable"` to the same root `defaults:`, and `t1`'s `pg_replication_lag` and `pg_replication_lag_critical` rows are gone (the tenant's critical goes with its base); every other row stays, and da-guard exits 0.

**How the table is produced**: `scripts/tools/lint/check_threshold_registry.py --regen` generates it from the registry as Go source (`components/threshold-exporter/app/pkg/config/builtin_defaults_gen.go`), which the three readers compile from; `--ci` fails while the registry has changed without a regeneration. The table is named by a digest: the first 12 hex digits of the SHA-256 of its lines sorted by key, `key=value` for a key with a number and `key=off` for a key valued off.

**Changing the built-in table is a breaking change.** A changed value, or a key armed or disarmed, changes alert behaviour with no diff in the customer's repo. So `check_threshold_registry.py --ci` requires the new table's digest to appear in a `changelog.d/` fragment marked `⚠️ breaking` (or in the released `CHANGELOG.md`); once the digest moves, the old fragment no longer counts.

**Components align by digest, not by version.** The exporter, da-tools (which holds da-guard) and tenant-api each have their own release line and version, and the rule packs have none, so "the same version" names nothing to compare; two components whose built-in digests are equal are aligned. A skew between them has consequences by direction, none of which reports an error (the runtime signals below detect it):

| Skew | Result |
|:--|:--|
| The rule packs' registry is newer than the exporter | A newly armed key has no built-in value; its alert does not fire |
| The exporter is newer than the rule packs | A newly armed key serves rows no rule reads; a recalibrated value is read by the old rules |
| CI's da-guard or tenant-api is newer than the running exporter | A tree or a write that relies on the built-in layer passes the check, while the exporter does not serve those rows ([ADR-036](036-single-parser-effective-config.en.md) §6) |

**Where the digest and each key's handling can be read**: the `platform_defaults` row of `da-tools validate-config` prints the built-in digest da-tools holds on its first line, then one line per default-armed key saying what this tree does with it: `builtin` (the root gives it no value, so the built-in layer gives the platform's, with the number of tenants `/metrics` serves that value) `overridden` (the root gives a number, shown with the platform's value) or `opted_out` (the root writes `"disable"`); then one line per rule pack for the keys valued off (see "Keys the platform ships no value for" above). The answer is `da-guard effective`'s `builtin_defaults`; validate-config reads no registry of its own.

**What the running components serve**: the exporter serves `da_config_builtin_defaults_info{digest}` (the digest of the table it was compiled with) and, per default-armed key, `da_config_builtin_default_state{key,state}`, with no tenant label; besides the three states above, `state` can be `withheld` (the root `_defaults.yaml` cannot be read, so the built-in layer is withheld). Each key's state comes from the same derivation as `da-guard effective`'s `builtin_defaults`. tenant-api serves `tenant_api_builtin_defaults_info{digest}`. The platform rule pack carries a recording rule, `rule_pack_builtin_defaults_info{rulepack_digest}`, the digest of the registry it was generated from (`--regen` writes it; `--ci` fails while it is stale), and ships the alert `BuiltinDefaultsDigestMismatch`: it fires once a scraped exporter or tenant-api has served another digest, or none at all (a release older than the built-in layer, shown as `digest="none"`), for 30 minutes (grouped by component and digest, so a rescheduled pod does not restart the wait). Its text names both digests and says, from the table above, what goes wrong depending on which side is newer. When one Prometheus loads two copies of the platform pack with different digests (an old ConfigMap beside a new PrometheusRule, say), the alert above stays silent for a component matching either copy, and `BuiltinDefaultsRulePackDigestsDiffer` fires instead. ⚠️ The alert ships with the platform rule pack only: the threshold-exporter Helm chart ships no rule pack, so an environment that does not deploy the platform rule pack has no such alert and has to compare the two metrics and `da-guard effective`'s digest itself.

Upgrades and rollbacks have to mind the same thing: an older reader without the built-in layer reads a tree that holds only overrides and finds no value for those keys. So upgrade every reader first, and only then delete the root's numbers that equal the platform's; to roll back to an older version, put them back first. A root `"disable"` cannot come before the upgrade either: a released older exporter that reads one drops the whole root `_defaults.yaml`, so write it in the same change that upgrades the readers.

## Consequences

- **Benefits**: a default is written once and the whole subtree inherits it; each defaults change is classified per tenant as applied / shadowed / cosmetic, so the affected-tenant metrics show whom a change really affected.
- **Costs**:
  - Changes to top-level keys such as the root's `_routing_defaults` and `state_filters` are invisible in the effective config (Decision 8).
  - A comment-only edit of a tenant file is recorded as applied (Decision 7).
  - `merged_hash` hashes the written values, not the served ones: rewriting `80` as `"80"` moves the hash while `/metrics` serves the same value (Decision 7).
  - A subdirectory file without `defaults:` is merged whole, so its top-level keys (such as `state_filters`) also enter the effective config: changing one moves the `merged_hash` of every tenant in that subtree.
  - **Omitting a key means "use the platform's value"** (Decision 11). A change to the built-in table changes alerts with no diff in the customer's repo; a customer who does not accept that writes the number into the root, which pins it.
  - A skew between the components' built-in tables is found only by comparing digests, and today no component or alert compares them for you (the skew table of Decision 11).
  - The rows the built-in layer adds count toward `max_metrics_per_tenant`. Over the cap the exporter truncates, and the rows cut first can be the tenant's own; da-guard names those tenants with `cardinality_exceeded` and exits 1.
  - The exporter does not count "a file that cannot be read appeared or went away" as a change: when the root gains a `_defaults.yml` that cannot be read, the exporter withholds the built-in layer only at its next reload triggered by another file, while da-guard and tenant-api reflect it at once.

## Alternatives Considered

### A: A single hash (tenant file only)

❌ When defaults change, it cannot tell which tenants were really affected and must record every tenant as affected, which makes the affected-tenant metrics meaningless. The exporter rebuilds the whole config on every reload, so what the dual hash buys is correct attribution, not saved loading work.

### B: File-system events (inotify / fsnotify) instead of periodic scans

❌ On directories mounted into a container (ConfigMap projected volumes, NFS, FUSE), file-change events are unreliable; the kernel also limits how many watches a user may hold (`fs.inotify.max_user_watches`), which a thousand-tenant tree can exhaust. The measured cost of periodic scanning is in [benchmarks §1](../benchmarks.en.md#1-scale-how-many-tenants).

### C: Concatenate lists instead of replacing them

❌ With `group_by: [severity]` above and `group_by: [alertname]` below, concatenation gives `[severity, alertname]`, whose meaning is unclear. Someone writing `group_by` means "use this instead", not "add this".

### D: Merge top-level keys such as `_routing_defaults` and `state_filters` into the effective config too

❌ This is the most direct way to make the changes of Decision 8 visible, but three reasons rule it out:

1. **Attribution would be wrong.** `merged_hash` decides whether a change is recorded as applied, shadowed or cosmetic. With them merged in, every platform routing edit would record every tenant as applied and increment `da_config_reload_trigger_total{reason="defaults"}`, while the actual loading work stays the same (the whole config is rebuilt every time anyway).
2. **Every stored hash would break.** `merged_hash` is the value `tenant-verify --expect-merged-hash` compares against; changing its definition makes every stored value mismatch.
3. **A deep merge cannot express routing's semantics.** A tenant's `_routing` overrides `_routing_defaults` top-level key by top-level key; it is not a same-key deep merge. When the platform's `group_wait` changes, a tenant with its own `_routing.group_wait` keeps exactly the same route; a deep merge would still move its `merged_hash` and record it as affected.

These keys do not need `merged_hash` to take effect: changing only `state_filters`' severity changes `user_state_filter` on `/metrics` while `merged_hash` stays put; as a control, changing a key under `defaults:` moves the `merged_hash` of every tenant that does not override it.

### E: Other ways to provide the built-in layer

- **Keep init's copy of the defaults and only have a check name the missing keys**: the signal reaches only deployments that run the check, and every key the platform arms has to be added by every customer by hand.
- **Have init re-run to update**: `init --force` rewrites every file it generated and drops every hand edit.
- **Ship the registry with the rule packs and have the exporter read the file at run time**: the values and the rules that read them would always be of one version, so the skew disappears; but da-guard in CI and tenant-api do not have that file, so the three readers would answer differently, against "one tree, one answer" (ADR-036).
- **Inject the defaults only when the ConfigMap is assembled**: deployments that bring their own ConfigMap and tenant-api's Git working copy would not get them, and the readers would disagree.
- **Use a listing under `optional_overrides:` as the opt-out**: an opted-out key would then follow that field's rules (a tenant switching the base back on gets no `_critical` row, and a profile's value is not applied); and once that list is written in a customer's tree, the day the platform arms a listed key, existing trees would read it as opted out, with no error.
- **Let a `null` at the root mean opt-out**: for the reason in Decision 4, a key left blank must not silently switch an alert off.
- **Give values only to tenants whose rule pack is deployed**: the exporter does not know which rule packs are deployed and could only guess from the tree's content, a guess with known misses.
- **Delete the numbers equal to the platform's from the customer's files on upgrade**: such a number may be pinned on purpose, and once deleted it follows the platform; that is the customer's call.

### F: Other ways to compute `merged_hash`

- **Hash the field-by-field merge (the earlier behaviour)**: both names of a threshold side by side, a schedule merged field by field with the lower one. `/metrics` serves only one of the values, so editing an old-name value that is already overridden moves the hash and is recorded as applied; the shape `/effective` shows also differs from the one hashed.
- **Hash what `/metrics` serves right now**: once a value passes `expires:` the lower value takes its place, so the hash changes with no file edited and the reload records that instant as a change; differences in how a value is written (`80` versus `"80"`) are no longer visible either.

## Scope of Impact

- **threshold-exporter**: dual hash, debouncing, periodic scans, the `da_config_*` metrics.
- **CLI**: `describe_tenant.py` expands the effective config; `--show-sources` shows where each value came from.
- **tenant-api**: `GET /api/v1/tenants/{id}/effective`.
- **Schema**: `_defaults*.yaml` is checked against `platform-defaults.schema.json`, tenant files against `tenant-config.schema.json`.

## Related

- [ADR-016: conf.d/ directory hierarchy + mixed mode](016-conf-d-directory-hierarchy-mixed-mode.en.md)
- [ADR-024: Declarative dimensional alerting engine](024-version-aware-threshold-via-dimensional-label.en.md) — `_custom_alerts`
- [CLI reference: da-guard](../cli-reference.en.md#guard) — `served-values`, `effective` and the list of `not_served` reasons
- [Benchmark Report §1 Scale](../benchmarks.en.md#1-scale-how-many-tenants)
- [architecture-and-design §Design concepts](../architecture-and-design.en.md)
- Open questions: [#1516](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1516) (comparing platform top-level key changes)
