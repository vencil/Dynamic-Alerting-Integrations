---
title: "conf.d Inheritance and Merge Specification"
tags: [architecture, config, defaults, inheritance, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# conf.d Inheritance and Merge Specification

> **Language / 語言：** [中文](./conf-d-inheritance.md) | **English (Current)**

> ← [Back to the main document](../architecture-and-design.en.md)

The details of how the levels of `_defaults.yaml` stack onto a tenant: what `null` and `"disable"` do in each place, who reads the main top-level keys, how the two hashes are computed, the limits on routing settings, and how the built-in layer is written and how versions drift apart. **What was decided and why** is in [ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md).

"Tenant side", "reserved key", "effective config" and "built-in layer" are used as in [ADR-201's Terms](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#terms) and its §11.

Section numbers match ADR-201: where a code comment says "ADR-201 §4", the decision is §4 of the ADR and the details are §4 here. §1 (every level may hold a `_defaults.yaml`), §2 (merge rules) and §8 (changes the effective config does not show) are in the ADR only.

## 3. Example

"The example" below is the tree of [ADR-201 §3](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#3-example).

- **Quoting**: an unquoted number in a tenant file is rejected by `check_confd_schema.py`.
- **An undeclared threshold**: Remove `pg_locks_count` from the example's root and the effective config still shows 100, but `/metrics` does not serve it: `not_served` (§10) marks it `undeliverable`, and da-guard reports `subtree_default_undeliverable` and exits 1. An undeclared key in a tenant file is not served either; `da-guard key-verdict` and tenant-api's write verdict judge it `unread`, an error, while da-guard's main report says nothing.
- **`<key>_critical`**: the exporter serves a critical row only when the base has a value, so the base must have a value in the root `defaults:` or be in the built-in layer (off included, §11); a listing under `optional_overrides:` alone is not enough. A `<key>_critical` under the root `defaults:` is every tenant's critical default, which a tenant may override; it too is served only when the base has a value.

## 4. A threshold written as `null` is the same as not writing it at that level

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

## 5. Which keys of a `_defaults.yaml` enter the effective config

The three sources that enter the effective config and `merged_hash`:

- **`defaults:`**: the root `_defaults.yaml` must have it; without it the exporter does not read its thresholds, `/effective` still shows them, and `not_served` marks them `root_defaults_unwrapped`. A subdirectory file without `defaults:` (or with it `null`) is merged whole as defaults; the schema, however, allows only a fixed set of keys at the top level of such a file, so a threshold key written there directly is rejected.
- **`tenants:` in a root platform file**: marked `layer: platform` in `key_sources`. The order of precedence, that it cannot create a tenant, and that a subdirectory's is not read, are in [The `tenants:` block in a platform file](#the-tenants-block-in-a-platform-file).
- **`profiles:` in a root platform file** (usually `_profiles.yaml`): enters the effective config when a tenant picks it with `_profile: std`, marked `layer: profile` in `key_sources`. Changing a profile's value moves the `merged_hash` only of the tenants that do not override that key. How it expands is in [Profile expansion](#profile-expansion).

When the root holds both `_defaults.yaml` and `_defaults.yml`, only the former is read; the latter is ignored whole with a WARN.

**Each top-level key below has its own reader, and a change to it is not necessarily reflected in `merged_hash`**; confirm the change where it is read. The table is not complete: for a key that is not in it, find the code that reads it first:

| Key you changed | Where to confirm |
|:--|:--|
| `state_filters` | `user_state_filter{tenant,filter,severity}` on `/metrics` |
| `_routing_defaults`, `_routing_enforced` | the full output of `generate_alertmanager_routes.py --config-dir conf.d/ --output-alertmanager --dry-run`, before vs after |
| `_custom_alerts` | `custom_alerts` in `da-guard served-values` (one written in a `_defaults.yaml` is not served and not compiled into rules) |
| `max_metrics_per_tenant` | How many threshold series one tenant may serve. Read only from the top level of the root `_defaults.yaml`; in a subdirectory or a tenant file it is ignored with a WARN, so a tenant cannot raise its own cap. Unset or 0 means a cap of 500; a negative value means no truncation |

## 6. Do not indent top-level keys into `defaults:`

Indent a top-level key into `defaults:` to make it "appear in the effective config" and its reader no longer finds it. What happens instead depends on the value's type, and `check_confd_schema.py` answers `OK` to each:

| What was indented | Result |
|:--|:--|
| The value is a mapping or a list | The exporter drops the **whole file**, and its other thresholds disappear with it; the log has `ERROR: skip unparseable defaults/profiles file …`, `da_config_defaults_unusable{reason="parse_failure"}` becomes 1, and da-guard exits 3 |
| The value is a scalar that does not read as a number | That key alone is refused; da-guard reports `root_default_refused` |
| A reserved key whose value is a number or a string (e.g. `_severity_dedup: disable`) | It reaches no tenant, yet the effective config shows it; `not_served` marks it `root_defaults_reserved`, and da-guard reports `root_defaults_reserved_key` (error) with a message that says where it belongs |
| The value is a number (e.g. `max_metrics_per_tenant: 100`) | It becomes one threshold series per tenant, with no warning |

With `_routing_defaults` indented, every tenant with neither its own `_routing` nor a routing profile loses its whole route: the route generator prints messages but still exits 0; only with `--validate` does it exit 1.

## 7. Dual hash and reload

| Hash | How it is computed | Purpose |
|:--|:--|:--|
| `source_hash` | SHA-256 of the tenant file's bytes, first 16 hex characters | did the tenant file change |
| `merged_hash` | SHA-256 of the levels' written values laid into one (rules below) as canonical JSON (keys sorted, no whitespace), first 16 hex characters | did the config the tenant gets change |

Checked against `fin-db-001` from [ADR-201 §3](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#3-example):

```bash
$ sha256sum conf.d/finance/fin-db-001.yaml | cut -c1-16
45006e7b8bf54ba3
$ da-guard effective --config-dir conf.d | jq -jcS '.tenants["fin-db-001"].effective_config' | sha256sum | cut -c1-16
277912adb490c0d1
```

Changing or removing the root's `pg_locks_count` in the example leaves `merged_hash` at `277912adb490c0d1`: the finance level already overrides it.

**How the levels are laid into one**:

- **One value per threshold**: of the levels that write it, the one closest to the tenant wins whole, and the key is spelled as that level wrote it. What the levels closer to the root write is not counted, whether under the new name or the old one (for example `mysql_threads_running` and its old name `mysql_cpu`), and a schedule (a mapping with `default:`) is not merged field by field with an upper one. This is the shape `/metrics` serves.
- **Other keys** (reserved keys, and mappings that are not schedules) deep-merge as in [ADR-201 §2](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#2-merge-rules); a reserved key written as `null` deletes the value inherited from above.
- **The written values are hashed**: rewriting `80` as `"80"` moves the hash while `/metrics` serves the same value. Values `/metrics` does not serve are hashed as written too, so the command above usually gives `merged_hash`, but not always.
- **No clock**: when a value passes its `expires:`, the hash does not change on its own with no file edited.
- **The built-in values count too**: when the platform changes a value of the built-in table, the `merged_hash` of every tenant that does not override that key moves.

A snapshot compared with `tenant-verify --expect-merged-hash` is only valid between versions with the same rules; when an upgrade changes the rules, take it again.

**When reloads happen**: the scan interval and debouncing are in [how a change takes effect](config-driven.en.md#how-a-change-takes-effect).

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

The metrics are listed in the [threshold-exporter reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/REFERENCE.md); among them, `da_config_blast_radius_tenants_affected{reason,scope,effect}` is the distribution of tenants affected per reload. Hashes are never used as metric labels, to keep the series count from exploding.

## 9. Routing settings are inherited level by level along directories

The exit codes below are `generate_alertmanager_routes.py`'s; on exit 2 nothing is generated.

**Where they are read**: at the root, `_routing_defaults` and `_routing_enforced` are read from the top level of any file whose name starts with `_`. In a subdirectory, each level reads only the `_routing_defaults` at the top level of that level's `_defaults.yaml` (or `_defaults.yml`); one written in any other `_` file of a subdirectory is skipped with a WARN, and `--validate` exits 1.

**How they merge** (an example, and why the merge is shallow, are in [ADR-201 §9](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#9-routing-settings-are-inherited-level-by-level-along-directories)):

```
rd(t)       = root._routing_defaults ⊕ level 1 ⊕ … ⊕ the tenant's own level
resolved(t) = rd(t) ⊕ profiles[t._routing_profile] ⊕ t._routing

  a ⊕ b: each top-level key of b replaces a's key of the same name whole, without recursing
```

**Limits**:

- A subdirectory's `_routing_defaults` may not write `receiver` or `overrides` as `null` (exit 2).
- `_routing_enforced` (the route the platform enforces) is accepted only at the root; in a subdirectory it exits 2.
- A routing profile (`_routing_profiles.yaml`) may live in a subdirectory and is visible only to tenants at that level and below; a name may be defined only once in the whole tree, and a duplicate exits 2.
- A domain policy (`_domain_policy.yaml`) may live in a subdirectory and constrains only that subtree; naming a tenant outside the subtree has no effect — an error with `--strict` (exit 1), a WARN otherwise. Policies of different levels stack: a tenant must satisfy each of them.
- The same tenant id declared in two files exits 1.

## 10. When the effective config and `/metrics` disagree

The five decisions are in [ADR-201 §10](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#10-when-the-effective-config-and-metrics-disagree); items 2 and 3 have no further detail.

- **Text and served value (item 1)**: a subdirectory writing `017` shows `"017"` and `/metrics` serves 17; writing `0x1F` shows `"0x1F"`, marked `value_rejected`, and `/metrics` serves the level above's value. For a reserved key a subdirectory writes, see the table in §4. The reasons are a closed set; the list is in [the CLI reference for `da-guard effective`](../cli-reference.en.md#guard).
- **A `_defaults.yaml` with broken syntax (item 4)**: `merged_hash` is computed over the chain without it. tenant-api answers HTTP 200; `da-guard effective` and the main check both end with exit 3.
- **Retired spellings (item 5)**: `da-guard served-values`' `aliases` maps the two.

## 11. The built-in layer: the readers carry the thresholds the platform ships armed

A built-in value has the effect of the same number written under the root `defaults:`, so a subdirectory or a tenant can override it or write `"disable"` (which stops counting past its `expires:`), and a tenant's `<key>_critical` is served.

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

**When the root file cannot be read** the whole layer is withheld; the conditions and the reason are in [ADR-201 §11](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md#11-the-built-in-layer-the-readers-carry-the-thresholds-the-platform-ships-armed).

**A key valued off, past its `expires:`**, differs from a key with a number: when no layer above gives a value, a value past its `expires:` is still served, because falling back to off would make the alert go away in silence; tenant-api refuses to write such an `expires:`, and for one already on disk the exporter logs a WARN as it loads.

**`"disable"` at the root** switches the whole family off; a tenant's own `"disable"` past its expiry falls back to this inherited `"disable"`. It is stricter than a subdirectory's:

- **The word `disable` only** (any letter case). A subdirectory also takes `false`, `off` and `disabled`; at the root they are reported as `root_default_refused`, and the key keeps the platform's value. A `disable` under a retired key name (such as `mysql_cpu`) works as under the current one.
- **No schedule and no `expires:`**: a root value is a scalar only, and a root file holding a schedule does not read as a whole. A time-boxed switch-off goes in a subdirectory or a tenant file.
- **Only for a key of the built-in layer**; for any other key see §4.
- **The root may not also give the same family a `<key>_critical` or `<key>{…}` value**: that value goes off with the base, a contradiction da-guard reports as `root_disable_family_value`.
- **A listing under `optional_overrides:` does not replace it**: listing a default-armed key does not switch its alert off, and da-guard reports `root_optional_builtin`.

**How a change to the built-in table is checked**: the table is generated from the registry as Go source by `check_threshold_registry.py --regen`, and named by the first 12 characters of the SHA-256 of its content (the digest); `--ci` requires a new digest to appear in a `changelog.d/` fragment marked `⚠️ breaking` or in the released `CHANGELOG.md`.

**Skew between components** has consequences that depend on its direction:

| Skew | Result |
|:--|:--|
| The rule packs' registry is newer than the exporter | A newly armed key has no built-in value; its alert does not fire |
| The exporter is newer than the rule packs | A newly armed key serves rows no rule reads; a recalibrated value is read by the old rules |
| CI's da-guard or tenant-api is newer than the running exporter | A tree or a write that relies on the built-in layer passes the check, while the exporter does not serve those rows ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §6) |

**How to see a skew**:

- The `platform_defaults` row of `da-tools validate-config` prints the digest da-tools holds and what this tree does with each default-armed key; its fields are in the [CLI reference](../cli-reference.en.md#validate-config).
- The exporter serves `da_config_builtin_defaults_info{digest}` and `da_config_builtin_default_state{key,state}` (with one more state, `withheld`: the built-in layer is withheld); tenant-api serves `tenant_api_builtin_defaults_info{digest}`.
- The platform rule pack ships the alert `BuiltinDefaultsDigestMismatch`: it fires once an exporter or tenant-api has served a digest other than the rule pack's, or none at all, for 30 minutes. When one Prometheus loads two copies of the platform rule pack with different digests, `BuiltinDefaultsRulePackDigestsDiffer` fires. ⚠️ The threshold-exporter Helm chart ships no rule pack, so an environment that does not deploy the platform rule pack has neither alert; da-guard in CI serves no metric, so its skew from the exporter has to be checked by comparing digests yourself as well.

**The order for upgrading, deleting copies and rolling back** is in [the incremental migration playbook, "Upgrade order for the built-in thresholds"](../scenarios/incremental-migration-playbook.en.md#upgrade-order-for-the-built-in-thresholds); [`da-tools migrate-builtin-defaults`](../cli-reference.en.md#migrate-builtin-defaults) deletes the copies, and checks the exporter's digest before it writes.

## 12. Shared values go in `_defaults.yaml`; a tenant file holds only differences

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

`redundant_override` is a warning (exit 0). To block on it, add `--warn-as-error` in CI (exit 1). How it is judged:

- **For a threshold key the question is "what if this line were deleted", not whether two values are equal.** The line is redundant only when, with it deleted and the tenant rebuilt, the threshold rows the exporter serves (value, severity, labels) stay the same from now on; every window of a schedule, and the time after an `expires:`, are compared too. Spellings (`80`, `"80.0"`, `"80:warning"`) and inheritance from subdirectories and profiles are therefore decided as the exporter reads them.
- **A reserved key is judged only where its value is the line's one effect**: the exporter is its only reader, and the value is a scalar equal to the inherited one (today `_silent_mode` and `_state_*`). Other reserved keys have another reader, or carry an end date or weekly windows, and comparing `/metrics` at the moment of the run would misjudge them.
- **One cause, one finding**: a line another finding already owns — a refused value, a key no reader reads — is not also reported as redundant.

## The `tenants:` block in a platform file

A root file whose name starts with `_` may carry `tenants:`, which gives existing tenants default values. When the tenant file writes the same key, the tenant file wins.

- **It cannot create a tenant**: a tenant that no tenant file declares is dropped, with a WARN naming the file and the tenant.
- **When several platform files give the same value**, the one whose file name sorts last wins.
- **`tenants:` in a subdirectory's platform file is not read**; it only logs a WARN.
- **"The same key" ignores spelling**: the old and new names (`mysql_cpu` and `mysql_threads_running`) are one key, and a per-label key ignores label order and quote style. When one file writes a threshold in two spellings, only one takes effect and da-guard blocks the other as `value_not_served` (reason `spelling_duplicate`).
- **`_metadata` merges field by field**: with `environment` in the platform file and `tier` in the tenant file, both stay; for the same field the tenant file wins. A field's value is replaced whole, and lists are not combined. Lists such as `_expected_exporters` and `_custom_alerts` are also replaced whole.
- `/effective` and `da-guard effective` name the platform file in `platform_overlay`. `_metadata` still takes effect but is not in the output, so to find where it came from, read the config files. `/simulate` takes only the `_defaults.yaml` chain, so it leaves this layer out.

## Profile expansion

A tenant that writes `_profile: <name>` gets the values under that name in `profiles:` of a root platform file (usually `_profiles.yaml`).

- **It only fills gaps**: a key is filled only when neither the tenant file nor a platform file's `tenants:` writes it, so a profile ranks after those two and before `_defaults.yaml`. `_metadata` is not filled field by field: the whole block comes in only when neither writes `_metadata`.
- **When several files define the same profile**, they merge key by key and the file name that sorts last wins. `profiles:` in a subdirectory or a tenant file is not read.
- **Keys it does not fill**: those listed in the root `optional_overrides:` that have no built-in threshold (a value under `defaults:` does not change this). Keys ending in `_critical` are filled regardless.
- **No notification settings**: `_severity_dedup` and keys starting with `_routing` are errors in a profile; see [`routing_in_unread_location`](../cli-reference.en.md#guard). To share notification settings, use a routing profile ([ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.en.md)).
- A name that is not found fills nothing. `/simulate` expands only profiles in the root `_defaults.yaml`.
- `/effective` and `da-guard effective` list the filled keys in `profile_overlay`; `_metadata` is not in the output here either.

## Implementation

- Inheritance, merging and hashes: `components/threshold-exporter/app/pkg/config/` (shared by the exporter, da-guard and tenant-api); the built-in table is `builtin_defaults_gen.go` in the same directory.
- Reload and change classification: `components/threshold-exporter/app/config_debounce.go`.
- The redundant-override check: `components/threshold-exporter/app/internal/guard/redundant.go`.
- Routing inheritance: `scripts/tools/ops/_grar_parse.py`, `_grar_merge.py`.
- Schemas: `docs/schemas/platform-defaults.schema.json` (`_defaults*.yaml`), `tenant-config.schema.json` (tenant files).
