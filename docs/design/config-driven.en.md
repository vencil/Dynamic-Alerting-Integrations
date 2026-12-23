---
title: "Config-Driven Architecture Design — Three-State Config, Dynamic Routing, Tenant API"
tags: [architecture, config-driven, design]
audience: [platform-engineer, devops]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Config-Driven Architecture Design

> **Language / 語言：** **English (Current)** | [中文](config-driven.md)
>
> ← [Back to Main Document](../architecture-and-design.en.md)

> 📖 **Unfamiliar term?** (tri-state, `group_left`, Dual-Hash, etc.) — check the [Glossary](../glossary.en.md).

## 2. Core Design: Config-Driven Architecture

### 2.1 Three-State Logic

The platform supports a "three-state" configuration pattern, providing flexible default values, overrides, and disable mechanisms:

| State | Configuration | Prometheus Output | Description |
|-------|---------------|-------------------|-------------|
| **Custom Value** | `metric_key: 42` | ✓ Output custom threshold | Tenant override of default |
| **Omitted (Default)** | Not specified in YAML | ✓ Output platform default | Uses the `defaults:` value in an upper `_defaults.yaml`, or else the platform's value built into the readers |
| **Disable** | `metric_key: "disable"` | ✗ No output for the family | Switches off the key together with its family — `<key>_critical` and the dimensional keys `<key>{…}`, the root `defaults:` dimensional defaults included — whichever layer writes them; a scheduled `disable` does so in its window only. A `<key>_critical` the root `defaults:` values (every tenant's critical default) is switched off too. To keep the critical tier only, write `metric_key: "90:critical"` and delete `<key>_critical` (both together give one series twice and the whole `/metrics` fails); to switch off the critical tier only, write `<key>_critical: disable` ([#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)) |

> ⚠️ **Applicability**: the table above holds only for keys with a platform value or a value under `defaults:` in `_defaults.yaml`. A **key with no platform value** (built into the readers, valued off; the root need not declare it; which keys: the `platform_defaults` row of `da-tools validate-config`) has nothing to inherit — **omitting it means no value and therefore no series**, not "use the default"; that tier really has only two states: set a value, or stay silent.

> ⚠️ **A threshold number is written one way** ([#3457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3457)): decimal, with an optional sign, one decimal point and an `e` / `E` exponent (`70`, `-1.5`, `.5`, `1e3`), and a mantissa (everything but the exponent) of at most 20 digits in all on both sides of the point (leading and trailing zeros count; the exponent's digits do not). `1_000`, `0x1F`, `0x1p4`, `0o17` and anything with a mantissa longer than 20 digits are not numbers and are treated like `abc`. The grammar is written in the exporter's recipe contract (`patterns.thresholdNumber`); the exporter, da-guard, tenant-api, the portal's RecipeBuilder, the Python tools and the JSON schema's `thresholdScalar` all read that one copy.
>
> ⚠️ **A threshold must be a finite number** ([#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)): `NaN`, `Inf`, `+Inf`, `-Inf` and `infinity` (any case, with or without `:warning` / `:critical`) are not thresholds — an alert compared against NaN is always false, and against ±Inf always false or always true. A tenant's base key, `<key>_critical`, declared key or dimensional key, or a subtree `_defaults.yaml`, that writes one is treated like a value the exporter cannot read: the base key serves the platform default instead, the others serve no row; da-guard and `validate-config` refuse it as `value_not_served` (exit 1), and tenant-api answers a write (`/tenants/batch` and `/groups/{id}/batch` included) or a dry-run with 400. tenant-api refuses every other value the exporter cannot read too ([#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267), the judgement da-guard's `value_not_served` makes; such as `abc`, `70:high`, `disable:critical`, the out-of-range `1e999`, `1_000` / `0x1p4` which are outside the number grammar, and a `:severity` on a `<key>_critical` — only when the root `defaults:` values `<key>_critical` and not `<key>` is `90:critical` accepted; otherwise the whole value must be a number), by [ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §12: one a write puts there or changes is a 400, one the file already holds and the exporter reads unchanged is only a notice; `70`, `1e3`, `70:critical` and `disable` are accepted, and a key written as `null` is no write and is accepted. The root `_defaults.yaml`'s `defaults:` is read the way a tenant's value is ([#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)): each value's text through the same number reading, and one it refuses (a non-finite number, or a value it cannot read such as `.nan`, `abc`, `0x10`; a root default is a number only, with no `:severity`) serves no default row for the key, which is then read like an `optional_overrides:` declared key: a tenant's own value (its `<key>_critical` too) is served, a tenant that writes none has no series; the file's other thresholds are served, da-guard reports `root_default_refused` (error) and `validate-config`'s `guard_errors` row fails. Only a value that is no scalar — a mapping, a list — makes the exporter drop the whole file. A subtree `_defaults.yaml`, a root platform file's `tenants:` and a profile are read the same way ([#3361](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3361)), so `/effective` and `merged_hash` read what the exporter does: a spelling YAML would type as something other than the number as written (`017`, `0x1F`, `.nan`, `true`) is shown in `/effective` as its text. The root `defaults:` holds thresholds only: a reserved key in it (`_silent_mode`, `_severity_dedup` …) reaches no tenant, and da-guard reports `root_defaults_reserved_key` (error).

> ⚠️ **`disable:<severity>` on a threshold row is no disable** ([#3141](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3141)): `disable:critical` or `off:warning` on a threshold row is a value the exporter cannot read (the base key serves the default, the others no row), and the message names the two spellings meant: `disable` switches the whole key off, `<key>_critical: disable` the critical tier only. A custom alert's `threshold: "disable:critical"` still switches that alert off ([#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)).

**Prometheus output example:**

```
# Custom value (db-a tenant)
user_threshold{tenant="db-a", component="mariadb", metric="replication_lag", severity="warning"} 10

# Default value (db-b tenant, not overridden)
user_threshold{tenant="db-b", component="mariadb", metric="replication_lag", severity="warning"} 30

# Disabled (no output)
# (metric not present)
```

### 2.2 Directory Scanner Mode (conf.d/)

**Directory structure:**
```
conf.d/
├── _defaults.yaml         # Platform global defaults (managed by Platform team)
├── db-a.yaml             # Tenant A overrides (managed by db-a team)
├── db-b.yaml             # Tenant B overrides (managed by db-b team)
└── ...
```

**`_defaults.yaml` content (Platform managed):**
```yaml
# Labels a dimensional key may carry (#3475): an undeclared label is not served. The shipped list is only version on container cpu/memory; this declares a custom one
dimensions:
  mysql_connection_usage_percent: [instance, role]
defaults:
  mysql_connection_usage_percent: 80
  mysql_replication_lag: 30
  container_cpu: 80
  container_memory: 85

state_filters:
  container_crashloop:
    reasons: ["CrashLoopBackOff"]
    severity: "critical"
  maintenance:
    reasons: []
    severity: "info"
    default_state: "disable"
```

**`db-a.yaml` content (Tenant override):**
```yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "70"          # Override default 80
    container_cpu: "70"              # Override default 80
    mysql_replication_lag: "disable" # No replica, disable
    # mysql_threads_running not specified → the platform ships no default (a healthy value depends on the host's CPU core count, set it per host; #3778), so this alert does not fire
    # Dimensional labels (every label must be declared for its base under dimensions: in _defaults.yaml above, or no metric is served; see the ⚠️ in §2.5)
    "mysql_connection_usage_percent{instance='db-primary:3306'}": "75"
    "mysql_connection_usage_percent{instance='db-replica:3306', role='replica'}": "95:critical"
```

#### Boundary Enforcement Rules

| File Type | Allowed Blocks | Violation Behavior |
|-----------|----------------|-------------------|
| Defaults carrier (`_defaults.yaml` / `.yml`, any casing; only the selected one per directory is read) | `defaults`, `state_filters`, `optional_overrides`, `profiles`, `tenants` | Other carriers in the same directory are not read at all + WARN log |
| Other `_`-prefixed files (`_profiles.yaml`, `_defaults-multidb.yaml`, …) | `profiles`, `tenants` | `defaults` / `state_filters` / `optional_overrides` ignored + WARN log (#1676) |
| Tenant files (`db-a.yaml`) | Only `tenants` | Other blocks automatically ignored + WARN log |

**A platform file's `tenants:` block (#1982)**: `tenants:` in a root `_`-prefixed file is the **platform's default for an existing tenant**, not a second copy of the tenant's config:

- **The tenant wins key by key, whatever the file names**: the platform value is applied first and the tenant file's (non-`_` file's) same key overrides it; a key the tenant file does not write keeps the platform value and is never reset to a default. A tenant file named `TX.yaml` or `0tx.yaml` (sorting before `_`) gives the same result as `tx.yaml`. The only exception is a platform-only enforcement mechanism (such as `_routing_enforced`), which does not go through this layer. "Whatever the file names" is about a tenant file versus a platform file only: when several platform files give the same key for the same tenant, the later one in file-name order still wins (unchanged from before).
- **"The same key" means the same threshold, whatever its spelling** ([#2368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2368)): a transition-window legacy spelling (such as `mysql_cpu`) and its new spelling (`mysql_threads_running`) are one key — a tenant file writing either spelling overrides every spelling in the platform files, and among platform files the later one still wins; `platform_overlay` always lists the new spelling. Every layer folds a retired spelling into the new one as it is decoded ([#4253](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4253)): when one layer carries both spellings, a line that layer does not take — a value it refuses, a null, a non-finite number — counts as not written, so the other spelling's value is the threshold's; when it takes both, the new spelling wins. The fold changes only the key held inside: an output naming a layer's line spells it as that layer wrote it (the rule for dimensional keys below). The `effective_config` of `/effective`, `/simulate` and `da-guard effective` lists one key per threshold whose value is a scalar, a list or a schedule ([#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)): the value and the spelling of the layer that wins on `/metrics` (a deeper `_defaults.yaml` beats a shallower one, the tenant side beats the defaults chain, and inside one layer writing both spellings the line it takes wins), with `da-guard effective`'s `key_sources` naming that layer; a schedule a layer writes (`{default: …, overrides: …}`) replaces the value below it whole and is not merged with a lower schedule's windows. Any other mapping (for example `overrides` with no `default`, which `/metrics` does not take as one threshold value) is still merged key by key and keeps each layer's spelling. `merged_hash` deliberately does not follow: it is still the hash of the key-by-key merge, because the exporter decides reloads and their attribution on it and it matches `describe_tenant`; changing it would re-hash every tenant of these shapes with no change on `/metrics`. So for these shapes `effective_config` is no longer what `merged_hash` hashes. da-guard's main report (required fields, cardinality, ...) still judges the key-by-key merge, so its findings do not change. ⚠️ `describe_tenant`'s `effective_config` does not follow yet: it keeps each layer's own spelling (one threshold may show up under two keys) and still merges schedules key by key; the value actually served is the one on `/metrics` (or `da-guard served-values`). To judge an override of a threshold key redundant, da-guard computes no inherited value of its own: the exporter builds the tree twice — as written, and with the line deleted from the tenant file — and the line is redundant when the threshold rows both serve are the same from now on (at every cut point of the day's schedules, and after every `expires:`) and no other finding owns it (`value_not_served`, or a finding of `da-guard key-verdict` naming it) ([#4330](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4330)). Spellings, nulls, deduplication within a layer and stacking across layers therefore all follow the `/metrics` rules; a threshold the tenant itself writes under both spellings is not judged at all: deleting the line kept would serve the other one's value. A threshold written as null (under either spelling) is no write at any layer ([#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518); `{default: null}` with no window is that null when a tenant file, a root platform file's `tenants:` block, a profile or a subdirectory `_defaults.yaml` writes it (in the root `_defaults.yaml` `defaults:` it makes the file undecodable), and a null inside a schedule with windows is refused at validation time, [#2708](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2708)): when a tenant file, a root platform file's `tenants:` block or a profile writes one, `/metrics`, `/effective` and da-guard all use the next layer down (the profile, a subdirectory `_defaults.yaml`, or the root default); when the root `_defaults.yaml` writes one, the root does not declare that threshold, so no threshold of 0 is served and no series at all — a subdirectory `_defaults.yaml` value for it is named by `subtree_default_undeliverable`, and a value from the tenant side (the tenant file, a root platform file's `tenants:` block, a profile) is named by `root_default_null_undeclared` and listed under `unserved` by `da-guard served-values`; one (tenant, key) gets only one of the two findings. Dimensional keys (such as `pg_connections{env="prod"}`) are judged against `/metrics` the same way ([#2419](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2419)): every layer's dimensional key — the root `_defaults.yaml`'s included ([#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)) — serves the labelled series for a tenant that does not write it, so a tenant writing the same value is called redundant — unless the line serves nothing either way: its label is not declared in the root `dimensions:`, or the tenant's own base `disable` switches the row off (`da-guard key-verdict` then reports the line as `disable_cascade`). `<key>_critical` keys (either spelling) are the same ([#4173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4173)): every layer's `_critical` — the root `_defaults.yaml`'s included — is the critical default of a tenant that writes none, served as a critical row only while `<key>` has a value, so a tenant writing the same value is called redundant and deleting it falls back to the inherited value — unless the tenant's own base `disable` switches `<key>` off, where neither side serves a critical row and the line is `disable_cascade`'s. A root `_defaults.yaml` `_critical` key whose `<key>` has no value at the root or from the built-in layer serves nothing, and da-guard reports it as a `root_defaults_critical_key` warning; keys starting with `_state_` or `_silent_` serve no row of their own and are not reported.
- **A dimensional key is one threshold whatever its label order and quoting** ([#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)): `pg_connections{env="prod", r="x"}`, `pg_connections{r="x",env="prod"}` and `pg_connections{env='prod', r='x'}` are one threshold. Every layer (the tenant file, a root platform file's `tenants:` block, a profile, every `_defaults.yaml`) rewrites its keys to the canonical spelling (labels sorted by name, values in double quotes, separated by `, `) before the merge, and the layers then stack by the "same key" rule above: across layers the higher layer wins and `/metrics` serves one series. A dimensional key of the root `_defaults.yaml` takes the same path: for a tenant that does not write it, `/metrics` serves the root's value as the labelled series (it used to be a separate series without that label, its `metric` label the whole key). A key is rewritten only when the parser reads it losslessly: `x{q=~"A,B"}`, which the parser cuts at the comma, is kept as written and never merged with `x{q=~"A"}` (if the two serve one series, da-guard refuses the tree with `metrics_not_gatherable`). When one layer writes a threshold under two spellings, the one already canonical wins, else the smallest text; the other is named `spelling_duplicate` in `not_served` when that layer is the winning one and da-guard refuses it with `value_not_served` (both #1231 names in one layer are named the same way; which of those two is served follows the fold rule above — the line the layer does not take counts as not written). Every output (`/effective`, `da-guard effective`'s `effective_config` / `key_sources` / `not_served`, `da-guard served-values`, da-guard findings) spells a key as the winning layer wrote it (a #1231 retired spelling too, [#4253](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4253)); `merged_hash` is computed over those written spellings too; `describe_tenant` does not follow a tree that writes one threshold under different spellings yet.
- **`_metadata` merges key by key** ([#2370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2370)): a platform file's `tenants.<id>._metadata` and the tenant file's `_metadata` merge per key under one rule — when both write a key the tenant file wins, among platform files the later one in filename order wins, and a key only one side writes is kept. A platform file writing `environment` / `domain` / `owner` and a tenant file writing only `tier` gives all four. The merge goes one level deep: a key's value is replaced whole (`tags: [c]` over `tags: [a, b]` is `[c]`, not a union), and a layer that writes `_metadata` as a non-mapping (such as `null`) keeps nothing from the layers below. `/metrics` (`tenant_metadata_info`, and `da-guard served-values`, which reads it) merges the two layers by this rule, and so do tenant-api's tenant list, search, and write authorization (for the current file and the submitted content), which share one merged result; before, `/metrics` dropped the whole platform block as soon as the tenant file had any `_metadata`, and the list read the tenant file alone. `/effective` and `platform_overlay` still carry no `_metadata`. A platform file the exporter drops as unparseable gives no `_metadata` in tenant-api either. When tenant-api cannot read a root platform file (stat or read failure, or a timeout), the server log gets an ERROR line, and: the list and search treat every row's metadata as unknown — the row carries only the tenant file's own values and is marked `metadata_incomplete: true`, it is visible like a degraded row (only to callers whose RBAC rule does not restrict environment or domain), no search metadata filter (environment / tier / domain / expected_exporters / tag) matches it, and `q` matches its id only; write authorization likewise counts every tenant as untagged — only callers whose RBAC rule does not restrict environment or domain pass the write scope, and a write that can change the tags (a whole-file write, a batch operation touching a scope key) is let through only for a platform admin restricted on no scope axis ([#4648](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4648)). After a read times out (e.g. a hung network mount; a FIFO named `_*.yaml` is never opened since [#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939), so it no longer blocks), nothing is read again until that blocked read returns; the next read after it returns picks the platform layer up again.
- **`_expected_exporters`: which exporters a tenant runs** ([#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)): a reserved key at the tenant's top level whose value is a list of exporter kinds, for example `_expected_exporters: [mariadb, redis, nginx]`. A kind is a Rule Pack of `rule-packs/threshold-registry.yaml` that carries `presence:` (a presence metric) — the database packs plus `jvm` and `nginx`; `kubernetes` is not one. The exporter serves one `tenant_expected_exporter{tenant, pack}` series per declared kind, and `TenantExporterAbsent` judges per (tenant, kind) whether an exporter of that kind is answering, so **declaring a kind turns its absence alert on**; nothing is served for a tenant that does not declare, or writes `null` or an empty list, and a tenant with an exporter answering that it did not declare is named by `TenantExporterUndeclared` (except `jvm`: many applications expose `jvm_*` incidentally, so it is not named, though it can be declared). It layers as every other reserved key the exporter reads: a root platform file's `tenants.<id>`, the tenant file (which wins), and a profile filling it in when neither writes it; the value is **replaced whole** — a tenant file's `[redis]` over a platform file's `[mariadb, redis]` is `[redis]`, not a union. The exporter judges the value itself: not a list, a non-string entry, an unknown kind, a repeat, something after `@` that is not a cluster id, or one kind written both alone and as `kind@cluster` is the key verdict's error — an error in **all three layers** (tenant file, a root platform file's `tenants:`, a profile), where an unread value of any other reserved key is only a notice in the last two — and then no kind at all is served, never just the ones spelt right. **Per-cluster expectations**: an entry can be written `kind@cluster`, for example `_expected_exporters: [mariadb@east, mariadb@west, redis]`. A kind alone means "an exporter of this kind answering in any cluster counts as present"; `kind@cluster` means "that cluster must have one" — the exporter serves `tenant_expected_exporter{tenant, pack, expected_cluster}`, `TenantExporterAbsent` fires for the declared cluster that has none answering (the alert's `da_cluster` is that cluster), and `TenantExporterUndeclared` names clusters too (`mariadb@east` declared while a MariaDB exporter answers in west). The cluster is the `da_cluster` of that cluster's Prometheus ([ADR-401](../adr/401-multi-cluster-deployment.en.md)): 1–63 letters, digits, `.`, `_` and `-`, beginning and ending with a letter or digit. One kind is written one way or the other. The platform keeps no list of clusters: a misspelt cluster id is not caught at load time, it shows as `TenantExporterAbsent` for that id. ⚠️ The per-cluster judgement holds on a Prometheus whose series carry `da_cluster` (the central one that receives every cluster's data); a deployment where each cluster evaluates the alert rules itself should write kinds only — see the known limits in ADR-401. The key replaces the removed `_metadata.db_type` (no alias): a `_metadata` that still writes `db_type` is an error in all three layers too, and the message is the migration instruction — it prints the exact line to write when every value is a known kind (for example `_expected_exporters: [mariadb]`), otherwise it says how many values are not a kind and lists the allowed ones. `da-guard served-values` carries the entries the exporter reads as `values._expected_exporters` (`expected_exporters` under `--config-facts`), as written (`mariadb@east`); tenant-api's list and search carry them as the `expected_exporters` field and the filter parameter of the same name — a filter value that is a kind matches by kind (`mariadb` finds a tenant declaring `mariadb@east`), one with `@` must equal a whole entry.
- **`_partition_owners`: who a shared database's partitions go to** ([ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)): when one database serves several tenants, the **database owner** (the tenant the exporter's series already belong to) writes this key in its own file to hand a tablespace of a database to another tenant. The value is a list; each entry has exactly four non-empty string fields: `db_name` (the `db_name` on the exporter's series, which the exporter's queries read from the database itself: Oracle's `v$database.name` (inside a PDB, the container database's name), followed by `/` and the PDB name when connected to a PDB, for example `FREE/FREEPDB1`; DB2's `CURRENT SERVER`), `label` (only `tablespace` today), `value` (the exact value, no regex) and `tenant` (the partition tenant), for example `_partition_owners: [{db_name: ORCL/APP_PDB, label: tablespace, value: APP_A, tenant: tenant-x}]`. Every instance of a RAC or pureScale database reports the same `db_name`, so one entry covers them all and a node added later needs no new entry. The exporter serves one `da_partition_owner{tenant=<owner>, db_name, tablespace, partition_tenant}` per entry; the Oracle and DB2 tablespace rules join it `on(tenant, db_name, tablespace)` and move the series to the partition tenant, whose thresholds, maintenance and routing then apply; an undeclared tablespace stays with the owner, and so does a series with no `db_name` (an exporter still on an older queries file). Partition tenants claim nothing in their own files. The exporter judges the value itself: a wrong shape, more than 500 entries, one partition written twice, a partition handed to the owner itself or to a tenant no conf.d file declares is an error in a tenant file and in a root platform file's `tenants:`, and then nothing of the value is served; written in a profile it is not read, and da-guard reports `not_read_in_profile` as an error (a profile would make every bound tenant hand the same partitions away). A declaration that matches nothing alerts the owner: a declared `db_name` on none of the owner's tablespace series (a typing mistake, a renamed database, an exporter still on a queries file without `db_name`) is `PartitionOwnerDatabaseUnseen`; while an exporter's database does not answer (`OracleDatabaseDown` / `DB2DatabaseDown` report that), or that exporter is down (`up` 0, a liveness series within the hour) and `_expected_exporters` declares that kind (the exporter alerts report that), only the declarations of the databases that exporter served within the hour are held back, and the rest still fire; the database serving the owner's tablespace series but not the declared one is `PartitionOwnerUnmatched`; two Oracle databases of the owner sharing a declared name (different DBIDs) is `PartitionOwnerDatabaseAmbiguous`, since one entry moves both (a clone keeps its source's DBID and is not seen; DB2 has no DBID and is not checked). A DB2 tablespace with no maximum (MAXSIZE NONE) is served with the free bytes of its file systems as its ceiling (label `bound="fs"`), so it can be handed over; when that file system holds other data too, the share the partition tenant sees reflects it (see the limits in [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)); one partition handed to two tenants at once (for example two exporter replicas reading different versions during a reload) by `PartitionOwnerConflict`. Metrics above the database's partitions and liveness stay with the owner; a partition tenant should not declare this exporter in `_expected_exporters`.
- **tenant-api reads `_metadata` as the exporter does** ([#2830](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2830)): tenant-api's list and search, and every other place in tenant-api that reads `_metadata`, read it with the layer stacking, profile fill-in and decode functions the exporter uses for `/metrics`. When no layer (platform file, tenant file) writes `_metadata`, the profile the tenant elects with `_profile` supplies its `_metadata` whole; when any layer writes it, the profile's is not used, not even per key; nor is it when the root carrier's `optional_overrides` declares `_metadata`. The string form (`_metadata: "environment: production\n..."`) is no mapping, whatever its text reads like, and the exporter does not read it: every field is empty ([#3638](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3638)); the schema makes `_metadata` a mapping, so tenant-api writes and the conf.d schema lint refuse the string form, a batch therefore cannot write `_metadata`, and the exporter counts it on `da_config_metadata_string_form` and names it in a WARN ([#2859](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2859)). A non-string scalar value reads as its text (`environment: 123` reads as `"123"`); each field is read by its type — `environment` / `domain` / `owner` and the like take a scalar, `tags` / `groups` take a list of scalars (a non-string item also reads as its text); when any field does not fit its type (for example a mapping under `environment`, or a single string for `tags`), the whole `_metadata` reads as empty, and tenant-api marks it as metadata unknown (`metadata_incomplete`), as it does for a file it cannot read.
- **It cannot create a tenant**: a tenant that appears only in platform files, with no tenant file declaring it, is stripped from `/metrics` and from the routing generator, with a WARN naming the file and the tenant id. "The tenant exists" when a non-`_` file at any directory level declares it: the exporter decides from its own full decode of that file; the Python readers from the keys of `tenants:` in the file's **first YAML document**. For a tenant file the exporter rejects (a duplicate key, a tenant body that is not a mapping), the tenant does not exist on the exporter side and its platform values do not reach `/metrics` (unless another file that parses declares it too), and the exporter counts a parse failure for the file (on a cold load, a full rebuild, a hot reload of a tree with a defaults carrier and the flat tree's incremental patch path alike; the incremental patch path used to keep the tenant's last good values, and no longer does since [#1980](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1980)); the routing plane may still keep the platform's routing values for it (unchanged from before).
- **Nested platform files are not read**: the `tenants:` block of a `_defaults.yaml` (or any `_` file) in a subdirectory is read by no plane; the exporter logs one named WARN (file + tenant ids) and still drops it.
- **The walker plane applies it too** ([#2019](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2019)): `/effective` (tenant-api), da-guard, `describe_tenant` and the exporter's `merged_hash` merge defaults chain → the root platform files' per-tenant values → the tenant file, key by key with the tenant file winning; the response names the supplying platform files in `platform_overlay` (`[{file, keys}]`, merge order, only keys that take effect — a null on a reserved key that deletes an inherited value included, `_metadata` and a null on a threshold key not — omitted when there are none). Editing only a platform file's `tenants:` block recomputes that tenant's `merged_hash` and is counted in reload attribution. ⚠️ A `/simulate` request carries a defaults chain and no platform files, so this layer is not applied there.

**Profile expansion (`_profile`; [#2117](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2117))**: the profile a tenant elects with `_profile: <name>` fills in only the keys its own layer (the tenant file plus the platform `tenants:` values above) does not set, with the same result on `/metrics` and on the walker plane (`/effective`, da-guard, `describe_tenant`):

- **Precedence**: tenant file > the root platform files' `tenants:` values > profile > defaults chain (subdirectory `_defaults.yaml` included). `_profile` itself may come from a platform `tenants:` value; the tenant file's wins.
- **Which files**: only the `profiles:` of root `_`-prefixed files (`_profiles.yaml`, `_defaults.yaml` …); a profile named in several files merges key by key in file-name order, the later file winning. A subdirectory platform file's or a tenant file's `profiles:` is read by no plane. An unknown profile name expands nothing.
- **Keys not filled in**: one the tenant's layer already sets in either spelling (including the #1231 old name); one the root defaults carrier declares in `optional_overrides` (except the `_critical` shape); a routing-layer key — `_severity_dedup` and every key starting with `_routing` (next item).
- **A profile may not carry routing-layer keys** ([#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)): `_severity_dedup` and keys starting with `_routing` are not filled into the tenant, and writing one in a profile is an error; the rule, the reason and the migration are under [`routing_in_unread_location`](../cli-reference.en.md#guard).
- **Response**: the walker plane names the keys the profile supplied in `profile_overlay` (`[{profile, file, keys}]`, merge order, omitted when there are none); da-guard's redundant-override check compares against what deleting the key falls back to, so it includes the profile's values.
- ⚠️ `/simulate` expands only the `profiles:` of the request chain's **root (L0)** `_defaults.yaml` — `_profiles.yaml` is not part of the request, so a profile defined only there is not expanded on `/simulate`.
- **`merged_hash` and reload attribution**: the exporter's `merged_hash` includes the values the profile fills in, so a tenant on a profile has a different `merged_hash` than before. Editing only a root platform file's `profiles:` recomputes the tenants that elect a changed profile and is counted in reload attribution (the same bucket as a platform `tenants:` edit: reason `defaults`, scope `global`; `shadowed` when the tenant's layer sets every changed key).

#### SHA-256 Hot-Reload

Does not rely on file modification time (ModTime), but rather on **SHA-256 content hash**:

```bash
# On each ConfigMap update
$ sha256sum conf.d/_defaults.yaml conf.d/db-a.yaml conf.d/db-b.yaml
abc123... conf.d/_defaults.yaml
def456... conf.d/db-a.yaml
ghi789... conf.d/db-b.yaml

# Kubernetes ConfigMap symlink mounted will rotate
# Old hash → new hash
# threshold-exporter detects change, reloads configuration
```

```mermaid
flowchart LR
    A["kubectl patch<br/>ConfigMap"] --> B["K8s updates<br/>symlink"]
    B --> C{"SHA-256<br/>compare"}
    C -->|"hash changed"| D["Reload<br/>affected tenant"]
    C -->|"hash same"| E["Skip<br/>no action"]
    D --> F["Update Prometheus<br/>metrics"]
    F --> G["da_config_reload_total<br/>+1"]
```

**Why SHA-256 instead of ModTime?**
- Kubernetes ConfigMap creates a symlink layer, ModTime is unreliable
- Same content = same hash, avoid unnecessary reloads

#### Incremental Reload Internal Mechanism (v2.1.0)

Incremental reload is implemented by the package-internal `ConfigManager.incrementalLoadFrom()`, in four phases, to avoid full parsing on every reload. Its only entry is the watch loop's `diffAndReload`: it walks the tree once with `scanDirTree` (Phase 1 below), rejects a tenant declared in two files, and hands the scan over only when the tree has **no** `_defaults` carrier at all; a tree with a carrier takes the hierarchical reload (a full flat rebuild every time). The former public entry `IncrementalLoad()` skipped the duplicate-tenant check and was removed in [#1577](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1577).

```
Phase 1: Mtime Guard — Quick Filtering
  ├─ stat() each file for mtime + size
  ├─ If (mtime+size unchanged) AND (file age > 2s) → reuse cached SHA-256
  ├─ Else → read file + compute SHA-256
  └─ One record per file (path + hash), unreadable entry and non-file config name → composite hash (the walk's identity)
     └─ composite hash == previous → return immediately (zero cost)

Phase 2: Per-File Hash Diff
  ├─ New hash not in old table → ADDED
  ├─ hash value different → CHANGED
  └─ Old hash not in new table → REMOVED

Phase 3: Selective Re-Parse
  ├─ Re-parse only ADDED + CHANGED files (YAML unmarshal)
  ├─ Clear cache for REMOVED files
  └─ Boundary enforcement (tenant files cannot have state_filters, etc.)

Phase 4: Incremental Merge
  ├─ If only tenant files changed (not _defaults/_profiles)
  │   → shallow-copy previous config + patch affected tenants (fast path)
  └─ Else → full merge all partial configs
```

**A broken tenant file** ([#1980](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1980)): a CHANGED file that fails to parse (a syntax error, a tenant body of the wrong type, a failing generic decode such as a scalar whose explicit tag its text does not satisfy like `!!int abc` or a duplicate key under an unknown top-level key, since [#3063](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3063); `_`-prefixed platform files are exempt, see [#3131](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3131)) or cannot be read is treated as declaring no tenant — its tenants leave this version (unless another file that parses declares them too), the same result as a full load, a hierarchical reload and a restart. No "last good values" are kept; earlier versions kept them, and kept serving the tenants even after the broken file was deleted ([#2022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2022)). Signals: for a file that fails to parse, every scan logs `WARN: skip unparseable file "<path>": <error>` and increments `da_config_parse_failure_total{file_basename}`; for a file that cannot be read, the log shows `WARN: cannot read <path>: <error>` and `da_config_unreadable_files{reason="read_error"}` is non-zero.

**Atomic Swap**: `RWMutex` protects atomic updates of config/hash/cache. Read side (Prometheus scrape) uses `RLock()`, reload uses `Lock()`, ensuring scrape never reads half-updated state.

**Performance characteristics** (benchmark data see [§1 Scale](../benchmarks.en.md#1-scale-how-many-tenants)):

| Scenario | Latency | Code Path |
|----------|---------|-----------|
| 1000 tenants, no change (mtime guard hit) | ~1.5ms | stat-only + hash compare |
| 1000 tenants, 1 file changed | ~6.9ms | scan 6.2ms + re-parse 0.2ms + merge 0.5ms |
| 100 tenants, no change | ~129µs | per-file stat |

**Fallback**: If cache is empty or corrupted, automatically fall back to `fullDirLoad()` (full load).

#### Hierarchical conf.d/ + Inheritance Engine (v2.7.0, ADR-200 / ADR-201)

v2.7.0 upgrades `conf.d/` from a flat layout to a four-level hierarchical directory, introducing `_defaults.yaml` inheritance semantics, dual-hash hot-reload, and 300ms debounce. The flat mode (v2.1.0) remains fully compatible; hierarchical and flat layouts can be mixed freely.

**Four-Level Hierarchy (L0 → L3)**

```
conf.d/
├── _defaults.yaml                         # L0 — platform-wide defaults (Platform Team owned)
├── db-legacy.yaml                         # flat mode (L3 single file, backward compatible)
└── mariadb/                               # L1 — domain group
    ├── _defaults.yaml                     # L1 domain defaults
    ├── prod/                              # L2 — environment cohort
    │   ├── _defaults.yaml                 # L2 environment defaults
    │   ├── db-a.yaml                      # L3 — tenant override (deep merge)
    │   └── db-b.yaml
    └── staging/
        └── db-c.yaml
```

**Inheritance Semantics (deep merge, L0 → L1 → L2 → L3, later overrides earlier)**

| Rule | Behavior | Typical Use |
|------|----------|-------------|
| Scalar / Map deep merge | Same-key deep merge; child overrides parent | Most defaults override cases |
| Array full replace (non-merge) | Child array fully replaces parent (no concat) | `state_filters.reasons` / `_routing.group_by` |
| `null` opts out of inheritance (**per-field**) | Only the four `_routing` fields `group_by` / `group_wait` / `group_interval` / `repeat_interval`: a child `key: null` makes the generated route omit that field. **Not threshold keys** — null does not opt out there and the schema rejects it (indistinguishable from a half-typed line) | Drop an inherited notification cadence; **to disable a threshold use `"disable"`** (#1339) |
| `_` prefix preserved | Meta fields `_silent_mode` / `_state_maintenance` / `_routing` / `_severity_dedup` pass through untouched | Tenant lifecycle metadata |

**Dual-Hash Hot-Reload**

v2.7.0 upgrades from a single SHA-256 to dual hashes distinguishing "source change" from "merged change":

| Hash | Input | Purpose |
|------|-------|---------|
| `source_hash` | Raw YAML contents of a single file | Detect actual user write operations |
| `merged_hash` | The levels' written values laid into one (one value per threshold, from the winning level, in the type written), canonical-JSON-normalized; rules in [ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §7 | Detect "changes with real impact on this tenant" (filters formatter noise) |

**Merge-noop detection**: when `_defaults.yaml` changes but a tenant's merged_hash stays identical, the exporter still rebuilds the whole config and only records the change as a no-op for that tenant, split by effect: changed keys fully covered on the tenant's side → `da_config_defaults_shadowed_total` (shadowed); everything else (comment/whitespace/reorder edits, a key already covered by a deeper `_defaults.yaml`, and so on) → `da_config_defaults_change_noop_total` (cosmetic).

**300ms Debounce**

`_defaults.yaml`-level changes typically trigger merged_hash recomputation for every tenant. To avoid repeated full reloads from batch edits (e.g. `kubectl apply` over multiple files), the Go engine aggregates events within a 300ms debounce window:

```
t0    _defaults.yaml written → timer started 300ms
t+50  db-a.yaml written      → timer reset
t+120 db-b.yaml written      → timer reset
t+420 timer fires             → one reload handles all three changes
```

Debounce is tunable via `--scan-debounce=<duration>`; recommended 100ms-500ms under load.

**New Prometheus Metrics (v2.7.0)**

| Metric | Type | Description |
|--------|------|-------------|
| `da_config_scan_duration_seconds` | histogram | Latency distribution of one directory scan + merge (`le={0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5}`; `10, 30, 60, 120` appended since [#2153](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2153)) |
| `da_config_reload_trigger_total{reason}` | counter | Reload trigger attribution, `reason ∈ {source, defaults, new_tenant, delete, forced}` |
| `da_config_scan_failures_total{reason}` | counter | **[#2452](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2452)** — scans that failed on the watch path (the per-tick change check and the debounced reload's own scan; directory mode only). `reason` is a closed set: `duplicate_tenant` (one tenant id declared in two files; in both directory modes, with or without a `_defaults.yaml`), `walk_error` (the config directory is missing or not a directory), `root_unreadable` (the config directory exists but cannot be listed; [#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)), `empty_tree` (no usable config file is left; #2592), `mount_decode` (`-config-decode-dir` failed to decode the path-encoded ConfigMap mount — the mount itself missing or unlistable is still `walk_error` / `root_unreadable`; [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)) and `encoded_mount` (a mount carrying the encoding marker without `-config-decode-dir`; #4477); all start at 0. A failed scan applies nothing, `da_config_reload_trigger_total` does not move, `da_config_last_scan_complete_unixtime_seconds` is not updated and `/ready` stays 200 — the exporter keeps serving the last good config; while the failure lasts it rises by one per tick (in both modes the change check rejects it and schedules no reload, whatever `--scan-debounce` is), plus one for each debounced reload that was already scheduled, and had not yet run, when the failure appeared. Alert `ConfigScanFailing`: the config has been unscannable for more than 5 minutes (scans are failing and that gauge is more than 5 minutes old); measured to fire within 10 minutes of the failure appearing for every `--reload-interval` from 30s to 420s; it resolves on the first successful tick after the fix |
| `da_config_valid_until_unixtime_seconds` | gauge | **[#4263](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4263)** — the committed config's next threshold `expires:` (unix seconds), set at every commit in all three config modes; 0 when none lies ahead. From that instant the exporter merges the tree again; a merge that never commits leaves the value in the past. Alert `ConfigExpiryRebuildOverdue`: more than 5 minutes past it without a new merge (the previous answer, expired values included, is served meanwhile) |
| `da_config_unreadable_files{reason}` | gauge | **[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)** — config files / subdirectories the most recent scan dropped because it could not read them. `reason` is the walker's closed set: `stat_error`, `read_error`, `walk_error` (a directory below the root cannot be listed), `special_file` (not a regular file: a FIFO, a socket, a device, or a symlink to one; the scan never opens it — reading a FIFO would block the whole scan, [#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939)); all start at 0 and are re-set by every scan that completes; a scan that itself fails (the config directory is missing or not a directory) keeps the previous values, and `ConfigScanFailing` fires for that state. A dropped file is not a scan failure: every other tenant keeps reloading, only the tenants in those files are no longer on `/metrics`. Alert `ConfigFilesUnreadable` (critical): `> 0` for 10 minutes. Critical rather than warning: an unreadable tenant file drops that tenant from `/metrics` entirely, so every threshold alert of it stops; an unlistable subdirectory (`walk_error`) drops every tenant under it at once. ⚠️ Limitation ([#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)): a file the scan has already read (so its prior result can be reused; the exception is a tenant file the scan marked as failing to parse, which is re-read on every scan and is not affected; `_`-prefixed reserved files such as `_defaults.yaml` are not parsed by the scan, so they are affected even when their content fails to parse) whose permissions alone then change (chmod / chown; content, mtime and size untouched) is not re-read by any scan that runs more than the 2 s mtime guard after its mtime — what counts is how old the mtime is at scan time, not when the chmod happened; with the default 30 s scan interval that is almost always the case — the scan reuses its prior result, so it is not counted and no `cannot read` is logged, and its tenants keep being served until its mtime or size changes or a cold scan at restart fails to read it (for a symlink, the newer of the link's and the target's mtime). A file an earlier scan already skipped as unreadable has no prior result to reuse, so it is read on the next scan once its permissions are fixed |
| `da_config_defaults_unusable{reason}` | gauge | **[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)** — `_defaults.yaml` files (any level) the current config cannot use, `reason ∈ {parse_failure, unreadable}`. Per ADR-201 the whole defaults block is dropped; for the root file every tenant loses the thresholds it inherits. A `_defaults.yaml` inside a subdirectory that cannot be listed (`walk_error`) is not counted here (the scan never sees it); the tenants lost with that directory are covered by `da_config_unreadable_files{reason="walk_error"}` and `ConfigFilesUnreadable` (critical). State-coded: `parse_failure` is re-set on every config commit and `unreadable` by every scan that completes (an unreadable file is not a change-detection input, so adding or removing one triggers no commit), so it holds for as long as the file is unusable and returns to 0 once fixed — `da_config_parse_failure_total` moves only when a reload reads the broken file, so `ConfigDefaultsParseFailure` resolves on its own after about 5 minutes. Alert `ConfigDefaultsUnusable`: `> 0` for 10 minutes |
| `da_config_platform_files_unusable` | gauge | **[#4415](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4415)** — root platform files other than `_defaults.yaml` (root `_*.yaml` such as `_profiles.yaml`) the current config cannot parse. Such a file may carry `profiles:` and `tenants:`; a broken one is dropped whole, and every tenant electing one of its profiles loses the thresholds the profile gives. A nested `_*.yaml` is never merged and is not counted. State-coded: re-set on every config commit and back to 0 once fixed (`da_config_parse_failure_total` moves only when a reload reads the broken file, and `ConfigParseFailure` needs more than 5 an hour). Alert `ConfigPlatformFilesUnusable`: `> 0` for 10 minutes |
| `da_config_last_reload_successful` | gauge | **[#4414](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4414)** — whether the last config load or reload attempt succeeded, in every mode (single-file mode had no signal before). 0 on a failure, while the exporter keeps serving the last good config; back to 1 once a reload succeeds or the source is put back as committed. In directory mode a failing scan also reads 0, and `ConfigScanFailing` names its cause; a single file that does not parse while the rest reloads is not a failed reload. Alert `ConfigReloadFailing` (warning): `== 0` for 10 minutes |
| `da_config_defaults_change_noop_total` | counter | Count of `_defaults.yaml` changes where merged_hash is unchanged. **v2.8.0 (Issue #61) narrows the semantics to cosmetic-only** (comment / reorder / whitespace, or a changed key already covered by a deeper `_defaults.yaml`) |
| `da_config_defaults_shadowed_total` | counter | **v2.8.0 (Issue #61)** — defaults change blocked by a tenant override (split out from `noop_total`) |
| `da_config_blast_radius_tenants_affected` | histogram | **v2.8.0 (Issue #61)** — per-tick affected-tenants distribution, labels = `reason / scope / effect`, buckets `[1, 5, 25, 100, 500, 1000, 2500, 5000, 10000]` |

**Tenant API `/effective` Endpoint (v2.7.0 delivery)**

```
GET /api/v1/tenants/{id}/effective
→ 200 OK
{
  "tenant_id": "db-a",
  "merged": { /* full L0 + L1 + L2 + L3 merged config */ },
  "source_chain": [
    "conf.d/_defaults.yaml",
    "conf.d/mariadb/_defaults.yaml",
    "conf.d/mariadb/prod/_defaults.yaml",
    "conf.d/mariadb/prod/db-a.yaml"
  ],
  "source_hash": "abc123...",
  "merged_hash": "def456..."
}
```

- `404 ErrTenantNotFound` — tenant does not exist
- `400` — tenant_id validation failure (length, charset)
- A `.inf` / `-.inf` / `.nan` in the tenant YAML is sent in `effective_config` as the string `"Infinity"` / `"-Infinity"` / `"NaN"` (JSON has no such numbers; the spelling is Python `json.dumps`'s), and `/simulate` does the same; `merged_hash` is still computed from the original number and matches `describe_tenant`. ⚠️ So the string `"Infinity"` cannot tell the original float apart from a tenant that wrote that string
- Each request walks conf.d once with the exporter's own walker (`ScanDirTree`, #1677), on the last completed walk as its prior (a file whose mtime has not moved and is past the exporter's mtime guard is not read again; the walk has a timeout and a stuck-walk breaker, so a stuck walk fails reads only, never writes), and hands it to `pkg/config.ResolveEffectiveFromScan`: it reads only the tenant's file, the `_` files at the root and the defaults carriers of each directory from the root down to the tenant's, and answers byte for byte what a cold walk of the whole tree answers (#1977). The merge core is the exporter's too, so a symlinked `--config-dir`, hidden directories and null-body tenants are judged exactly as the exporter judges them. The defaults chain is the same rule too (#1674): `_defaults.yaml` / `.yml` in any casing is a carrier, but **each directory reads exactly one** — a `.yaml` spelling beats a `.yml` one; among case variants of one extension, `.yaml` takes the last in walk order and `.yml` the first — and a directory with more than one carrier is WARNed about by both the exporter and `describe_tenant`, the others being read by no plane (the root `Defaults` on `/metrics` also come from the root's one carrier only). Whether a tenant exists is the same verdict too (#1957): the walker and `/metrics` use one full parse, so a file whose tenant body has the wrong shape (e.g. a scalar) declares no tenant — the tenant is absent from `/metrics` and returns 404 from `/effective`

**Debug / Migration CLI (da-tools)**
**Debug CLI (da-tools)**

```bash
# View a tenant's merged config + merged_hash after inheritance (drift audit / rollback verification)
da-tools tenant-verify db-a --conf-d conf.d/

# Snapshot all tenants' pre-base state for post-rollback diff
da-tools tenant-verify --all --json
```

**ADR References**

- [ADR-200: `conf.d/` hierarchical directory + mixed-mode migration](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)
- [ADR-201: `_defaults.yaml` inheritance + dual-hash hot-reload](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md)

### 2.3 Tenant-Namespace Mapping

The platform's `tenant` is a **logical identity** determined by two independent sources:

1. **Threshold side**: threshold-exporter derives tenant from the YAML config key (`tenants.db-a`), zero coupling with K8s namespace
2. **Data side**: Prometheus `relabel_configs` injects a `tenant` label into scraped metrics

Both sides must produce an exact match, but **their sources can differ**. This enables three mapping modes:

| Mode | Description | Prometheus relabel Strategy | Use Case |
|------|------------|---------------------------|----------|
| **1:1** (standard) | One Namespace = One Tenant | `source_labels: [__meta_kubernetes_namespace]` → `target_label: tenant` | Most deployments |
| **N:1** | Multiple Namespaces → One Tenant | Multiple namespace metrics relabeled to the same tenant value | Read/write split (`db-a-read` + `db-a-write` → `db-a`) |
| **Shared Namespace** | One Namespace → Multiple Tenants, each with its own exporter | Use Service label/annotation instead of namespace as tenant source | Shared-namespace multi-tenant architecture |

**N:1 relabel example** (multiple namespaces → one tenant):

```yaml
relabel_configs:
  - source_labels: [__meta_kubernetes_namespace]
    action: keep
    regex: "db-a-(read|write)"
  # Unify to db-a
  - source_labels: [__meta_kubernetes_namespace]
    target_label: tenant
    regex: "(db-[^-]+).*"    # Extract first segment as tenant
    replacement: "$1"
```

**Shared Namespace relabel example** (one namespace → multiple tenants):

```yaml
relabel_configs:
  - source_labels: [__meta_kubernetes_namespace]
    action: keep
    regex: "shared-db"
  # Read tenant identity from Service annotation
  - source_labels: [__meta_kubernetes_service_annotation_alerting_tenant]
    target_label: tenant
```

With a shared namespace, infrastructure metrics such as disk, PVC and container metrics are still attributed to a tenant by `namespace` ([ADR-402](../adr/402-tenant-mapping-topologies.en.md), "Tenant attribution of infrastructure metrics"): they land on the namespace's name, not on each tenant.

**Automation**: `scaffold_tenant.py --namespaces ns1,ns2` auto-generates N:1 relabel_configs snippet; the tenant YAML does not record the namespaces (the retired `_namespaces` was read by nothing).

**One database instance serving several tenants** (1:N in [ADR-402](../adr/402-tenant-mapping-topologies.en.md), for example several schemas on one Oracle): Oracle and DB2 tablespace usage is handed to other tenants by the instance owner in `_partition_owners` and moved at rule evaluation (see `_partition_owners` above and [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)); instance-level metrics stay with the owner. Other metrics that carry a partition label **are not supported yet**: write `metric_relabel_configs` at scrape time yourself, as in the example in ADR-402, and do not also relabel `tenant` on the tablespace series a declaration covers, or the declaration matches nothing. One exporter per schema does not work: the platform's exporters read instance-wide views, so every exporter would send the same numbers.

**Design principle**: The platform core (threshold-exporter + Rule Packs) is completely namespace-agnostic. Mapping flexibility is entirely provided by Prometheus scrape config — no platform component changes needed. See [BYO Prometheus Integration Guide](../integration/byo-prometheus-integration.en.md).

### 2.4 Multi-tier Severity

Support both `_critical` suffix and `"value:severity"` syntax:

**Method 1: `_critical` suffix (suitable for basic thresholds)**
```yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "85"             # warning threshold
    mysql_connection_usage_percent_critical: "95"    # _critical → auto-generate critical alert
```

**Method 2: `"value:severity"` syntax (suitable for dimensional labels)**
```yaml
tenants:
  redis-prod:
    "redis_connected_clients{instance='redis-orders:6379'}": "500:critical"
```

> This shows the syntax only: the shipped Redis Rule Pack reads only rows with `severity="warning"` (`RedisHighConnections` is itself a warning alert); a critical alert needs custom Recording and Alert Rules that read `severity="critical"`.

The severity is the part after the last `:` and may only be `warning` or `critical` (in any letter case). Any other suffix (`500:high`, the empty `500:`) is selected by no Rule Pack rule, so the whole value is unreadable: a base key is served with the platform default (severity warning), and a dimensional key or a key declared in `optional_overrides:` serves no series; da-guard's `value_not_served` reports both ([#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071)).

**Prometheus output:**
```
user_threshold{tenant="db-a", component="mysql", metric="connection_usage_percent", severity="warning"} 85
user_threshold{tenant="db-a", component="mysql", metric="connection_usage_percent", severity="critical"} 95
```

#### Auto-Suppression (Severity Dedup via Alertmanager Inhibit)

Severity dedup is handled at the **Alertmanager inhibit layer**, not in PromQL. This design preserves TSDB completeness while avoiding notification duplication.

**Key principle:** Prometheus always records both warning and critical metrics. Alertmanager's `inhibit_rules` suppress only the **notification**, not the alert itself.

**Prometheus alert rules:**

```yaml
- alert: MariaDBHighConnections          # warning
  expr: |
    ( tenant:mysql_connection_usage:percent > on(tenant) group_left tenant:alert_threshold:mysql_connection_usage_percent )
    unless on(tenant) (user_state_filter{filter="maintenance"} == 1)
  for: 5m
  labels:
    severity: warning
    metric_group: "mysql_connection_usage_percent"

- alert: MariaDBHighConnectionsCritical  # critical
  expr: |
    ( tenant:mysql_connection_usage:percent > on(tenant) group_left tenant:alert_threshold:mysql_connection_usage_percent_critical )
    unless on(tenant) (user_state_filter{filter="maintenance"} == 1)
  for: 5m
  labels:
    severity: critical
    metric_group: "mysql_connection_usage_percent"
```

**Alertmanager inhibit rules (two for every tenant, auto-generated; [#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899), [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)):**

```yaml
inhibit_rules:
  # (1) both alerts carry da_cluster: same tenant, metric_group and cluster
  - source_matchers:
      - severity="critical"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=~".+"
      - da_migrated=""          # #4355: a migrated alert is never a source
    target_matchers:
      - severity="warning"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=~".+"
    equal: ["tenant", "metric_group", "da_cluster"]
  # (2) neither alert carries da_cluster: same tenant and metric_group
  - source_matchers:
      - severity="critical"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=""
      - da_migrated=""          # #4355: a migrated alert is never a source
    target_matchers:
      - severity="warning"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=""
    equal: ["tenant", "metric_group"]
```

**Result:**
- Connection usage above 95% of max_connections (critical): Both warning and critical alerts fire in Prometheus (TSDB records both). Alertmanager's inhibit rule blocks only the **warning notification**, critical notification sends normally.
- Connection usage between 85% and 95% (warning only): Warning alert fires, critical does not. Warning notification sends.
- **TSDB completeness:** All alert firings remain in Prometheus TSDB regardless of notification suppression.

### 2.5 Regex Dimension Thresholds

Since v0.12.0, the config parser supports the `=~` operator, enabling regex-based fine-grained matching on dimension labels. This design allows thresholds to target specific dimension subsets without introducing external data dependencies.

**Configuration syntax:**
```yaml
tenants:
  db-a:
    # Exact match
    "oracle_tablespace_used_percent{tablespace='USERS'}": "85"
    # Regex match: all tablespaces starting with SYS
    "oracle_tablespace_used_percent{tablespace=~'SYS.*'}": "95"
```

**Implementation path:**

1. **Exporter layer**: Config parser detects the `=~` operator and outputs the regex pattern as a `_re` suffixed label
   ```
   user_threshold{tenant="db-a", component="oracle", metric="tablespace_used_percent",
                  tablespace_re="SYS.*", severity="warning"} 95
   ```
2. **Recording rule layer**: PromQL uses `label_replace` + `=~` for actual matching at query time
3. **Design principle**: The exporter remains a pure config→metric converter; matching logic is entirely handled by Prometheus native vector operations

> ⚠️ **Most shipped Rule Packs do not judge per dimension**: most threshold normalization is written `max by(tenant)(user_threshold{…})`, which drops the dimension labels, and the observed series are aggregated by `tenant` only. Read by such a rule, a dimensional key (exact or regex) changes the **whole tenant's** threshold: the dimension values and the base value are reduced to one value (their maximum; the dimension value itself when there is no base row), never applied per dimension — which loosens an alert that fires on `>` and tightens one that fires on `<` (a hit ratio, for example). The exception is a dimension the rule pack groups by and `dimensions:` declares: today only `version` in the kubernetes pack (`container_cpu`, `container_memory`; [ADR-102](../adr/102-version-aware-thresholds-via-a-version-label.en.md)), whose values apply per version. So a dimensional key is served only when every label its row serves is declared for its base under the root `_defaults.yaml` `dimensions:` ([ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §11). Any other has no row, and the verdict usually reads it as `unread` (`dimension_undeclared`); two exceptions have no row either: a key written `disable` is reported `disable_noop` (a warning), and a key a Policy-as-Code rule names reads `read`. A regex selector serves its label with an `_re` suffix (`version=~"v3.*"` serves `version_re`), so the name to declare is `version_re`; declaring `version` does not cover it. The shipped `dimensions:` holds only the exact-match `version`, so `container_cpu{version=~"v3.*"}` is not served. The shipped `dimensions:` is generated from the threshold registry and lists only the labels the rule packs actually keep; when your own rules read a label, add that base and label to `dimensions:`. The shipped examples carry no dimensional keys for this reason.

### 2.6 Scheduled Thresholds

Since v0.12.0, thresholds support time-window scheduling, allowing automatic threshold switching across different time periods. Typical use cases: relaxed thresholds during nighttime maintenance windows, tightened thresholds during peak hours.

> **Timezone:** every time window (`window`), including a recurring maintenance `window`, is in **UTC**. Convert local times to UTC when configuring: UTC+8 06:00-14:00 is written `"22:00-06:00"` here.

**Configuration syntax:**
```yaml
tenants:
  db-a:
    mysql_connection_usage_percent:
      default: "80"
      overrides:
        - window: "22:00-06:00"    # UTC nighttime window (cross-midnight supported)
          value: "95"              # Nighttime batch jobs, relax to 95%
        - window: "09:00-18:00"
          value: "70"              # Daytime peak, tighten to 70%
```

**Technical implementation:**

- **`ScheduledValue` custom YAML type**: Supports dual-format parsing — scalar strings (backward compatible) and structured `{default, overrides[{window, value}]}`
- **`ResolveAt(now time.Time)`**: Resolves the applicable threshold based on current UTC time, ensuring determinism and testability
- **Time window format**: `HH:MM-HH:MM` (UTC), cross-midnight support (e.g., `22:00-06:00` means 10 PM to 6 AM next day); a window is half-open, `[start, end)`: its end minute is not in it (`01:00-09:00` covers 01:00–08:59), as with Alertmanager `time_intervals`' `end_time`, so no window covers the whole day — `00:00-23:59` does not apply during the 23:59 minute; a value for the whole day goes in `default:` ([#3368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3368)); a window that starts where it ends (e.g. `05:00-05:00`) covers no minute and is invalid, like a malformed or missing `window:`: the exporter WARNs and the window never applies, the load names it with `da_config_values_not_served{reason="window_invalid"}` and one WARN line, and da-guard refuses it with a `value_not_served` error ([#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065)); the tenant-api write gate refuses an invalid window newly written or changed (`PUT` 400; a batch patch writes string values only, so it cannot write a window), and one the file already holds as it is (the entry's place, window and value unchanged) only gets a NOTICE, the ratchet a dead entry has ([#3683](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3683)). ⚠️ Breaking: a write whose value is valid and only its window is not used to be 200
- **Test cases**: Covering boundary conditions — window overlap, cross-midnight, scalar fallback, empty overrides
- **Entries that never apply** ([#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502)): a minute is served by the **first** window that contains it, so a window the windows written before it cover entirely (`01:00-03:00` after `22:00-06:00`), and a `default` the windows together cover for the whole day, are served at no minute. The exporter reports them per entry: `da-guard effective` / `served-values` / `key-verdict` carry `dead_entries`, and the shared key verdict reports `dead_entry` (error) on the file that writes it (a profile included); tenant-api and `da-guard write` refuse a dead entry newly written or changed, and one left in the file as it is only gets a NOTICE. A partial overlap (`05:00-08:00` after `22:00-06:00`, served from 06:00) is valid. A value in a dead entry or under an invalid window is not judged again as a threshold the exporter cannot read: each entry is reported once, by the defect that keeps it from being served ([#3683](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3683); a non-finite number is the exception, refused as #3140 says). The verdict and what is served read one function for "which entry serves this minute", so they cannot disagree
- **Thresholds only** ([#3269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3269)): a reserved key (`_silent_mode`, `_severity_dedup`, `_state_<filter>`, `_profile`, `_routing_profile` and the rest — not the keys whose whole mapping is kept as written, such as `_metadata` / `_routing`) takes no `overrides:` time window, and no `expires:` / `reason:` in the `{default: …, expires: …}` schedule form: the exporter and the annotation read `default` alone, and the route generator refuses a `_routing_profile` written as a mapping (below). Written that way, the exporter uses `default` only (it serves exactly what `default` alone serves) and logs one WARN line at load naming the file, tenant and key; `da-guard served-values` and `/effective` see `default` alone too, and the window is no longer a cut; tenant-api refuses the write (400), and one the file already holds that the write leaves exactly as it is (`default`, every window and the expiry) is a NOTICE only; the shared key verdict (`da-guard key-verdict`) reports `schedule_unread` on the file that writes it — an error in a tenant file (`da-guard write` refuses a new one, `generate-routes --validate` the whole tree), a notice in a root platform file's `tenants:` or a profile ([#3834](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3834)); the JSON schema and the route generator refuse it as well (a `_routing_profile` written as a mapping refuses the whole tree, finding kind `routing_profile_invalid`). A reserved key written in a subtree `_defaults.yaml`, in this form or any other, is not handed down to the tenants at all ([#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341); when da-guard reports `subtree_default_reserved_key` and what `/effective` and `not_served` show is [ADR-201 §4's table](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md)). For a one-time end use the structured object of `_silent_mode` / `_state_maintenance` (`{target: …, expires: …}`); for a recurring maintenance window, `_state_maintenance`'s `recurring:`.

### 2.7 Three-State Operational Modes

v1.2.0 introduced **Silent Mode**, which together with the existing Maintenance Mode forms a three-state operational model, solving the problem of "users mistaking Maintenance Mode for muting."

**Behavior Matrix**

| Operational State | Semantics | Alert Triggered | TSDB Record | Notification | Control Layer |
|-------------------|-----------|-----------------|-------------|--------------|---|
| Normal | Normal operation | ✅ | ✅ | ✅ | — |
| Silent | Muted | ✅ | ✅ | ❌ | Alertmanager |
| Maintenance (`maintenance: mute` alerts) | True maintenance | ❌ | ❌ | ❌ | Prometheus (PromQL) |
| Inside a maintenance `recurring:` window (`maintenance: mute` alerts) | Recurring maintenance | ❌ | ❌ | ❌ | Prometheus (PromQL) |

`maintenance: page` alerts follow the Normal row during maintenance (for the scope see the Maintenance Mode paragraph below).

```mermaid
stateDiagram-v2
    [*] --> Normal
    Normal --> Silent : _silent_mode = warning / all
    Normal --> Maintenance : _state_maintenance = enable
    Silent --> Normal : _silent_mode = disable / expires expired
    Maintenance --> Normal : _state_maintenance = disable / expires expired

    note right of Normal
        Alert ✅ TSDB ✅ Notification ✅
    end note
    note right of Silent
        Alert ✅ TSDB ✅ Notification ❌
        Control — Alertmanager inhibit
    end note
    note right of Maintenance
        maintenance: mute alerts: Alert ❌ TSDB ❌ Notification ❌
        Control — PromQL unless
    end note
```

**Design principle:** Prometheus controls "what should trigger an alert," Alertmanager controls "whether to send notification."

- **Maintenance Mode** (existing): every tenant alert carries the label `maintenance: mute` or `maintenance: page`, the one place the "mute it during maintenance?" decision is written ([#3309](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3309)). For a `mute` alert `generate_rulepack_derived.py` writes `unless on(tenant) (user_state_filter{filter="maintenance"} == 1)` at the end of its expr, so during maintenance it does not fire, leaves no TSDB record and sends no notification; a `page` alert keeps firing. The per-alert list is the *In maintenance* column of the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md), generated from the label. As a rule, platform sentinels, exporter-absent alerts ([ADR-107](../adr/107-alerts-during-planned-maintenance-and-operations.md)), cluster-survival alerts (`*ClusterDown`, `*NoPrimary` and the like) and single-instance critical down alerts with no cluster-level signal (`PostgreSQLDown`, `RedisDown` and the like) are `page`. Exporter liveness has two levels: a replica-level outage (the tenant still has a healthy target, `TenantExporterReplicaDown`) is `mute`, the tenant's exporter being absent altogether (`TenantExporterAbsent`) is `page` ([#3737](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3737)). A `recurring:` maintenance window takes the same path ([#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)): the threshold-exporter evaluates it on every scrape and serves `user_state_filter{filter="maintenance"} 1` inside it, so the same `mute` alerts do not fire there and leave no TSDB record; no Alertmanager silence is involved. It is written as `weekdays` (`sun`…`sat`) plus a UTC `window: "HH:MM-HH:MM"`; a window that crosses midnight belongs to the day it starts on. The old `cron` + `duration` form is refused (the whole value is not read and maintenance is not on).
- **Silent Mode** : Alert fires normally in Prometheus (TSDB records `ALERTS`), but Alertmanager intercepts notifications via `inhibit_rules`.

**Silent Mode Data Flow**

```
tenant YAML: _silent_mode: "warning"
    ↓
threshold-exporter: user_silent_mode{tenant="db-a", target_severity="warning"} 1
    ↓
Prometheus alert rule (rule-pack-operational.yaml):
    TenantSilentWarning{tenant="db-a"} fires
    ↓
Alertmanager inhibit_rules:
    source: alertname="TenantSilentWarning"
    target: severity="warning", equal: ["tenant"]
    ↓
Result: db-a warning alerts fire normally (TSDB record exists), but notifications are intercepted
```

**Tenant Configuration**

```yaml
tenants:
  db-a:
    _silent_mode: "warning"    # Mute warning notifications only
  db-b:
    _silent_mode: "all"        # Mute both warning and critical notifications
  db-c:
    _state_maintenance: "enable"  # True maintenance: maintenance: mute alerts do not fire
  db-e:
    _state_maintenance:           # Recurring: the same, inside Sun 02:00-06:00 UTC
      recurring:
        - weekdays: [sun]
          window: "02:00-06:00"
          reason: weekly patching
  db-d: {}                        # Normal — default behavior
```

Available `_silent_mode` values: `warning`, `critical`, `all`, `disable` (the off aliases `disabled` / `off` / `false` are accepted too; quote `false`: unquoted, yaml.v3 reads it as a boolean, which the schema lint refuses and tells you to quote. An unquoted `off` is a string to yaml.v3; only a YAML 1.1 loader outside the repo reads it as a boolean). Unset defaults to Normal mode.

**Auto-Expiry :** `_silent_mode` and `_state_maintenance` support structured objects (backward compatible with scalar strings; ⚠️ the `target:` object, not a threshold's `{default, overrides}` schedule form — a reserved key takes no time window, see §2.6) with an `expires` RFC3339 timestamp (e.g. `"2099-04-01T00:00:00Z"`; if the exporter cannot parse it, it logs a WARN and **ignores the whole setting** — nothing is silenced, maintenance does not take effect, alerts keep notifying; [#2000](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2000)). The Go engine checks `time.Now().After(expires)` to stop emitting sentinel metrics, automatically restoring alerts to normal. Expiry generates a transient gauge `da_config_event{event="silence_expired"}` with `TenantConfigEvent` alert rule for notification.

```yaml
tenants:
  db-a:
    _silent_mode:
      target: "all"
      expires: "2099-12-31T23:59:59Z"
    _state_maintenance:
      target: "enable"   # state filters take enable/disable;
                         # "all" belongs to _silent_mode
      expires: "2099-12-31T23:59:59Z"
      reason: "Scheduled maintenance window"
```

**How a `_state_<filter>` value is read** ([#3620](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3620); the exporter and tenant-api's write gate share one reading):

| Written | Result |
|---|---|
| `enable` (any case) | on |
| `disable` (or `disabled` / `off` / a quoted `"false"`) | off |
| any other scalar (`"yes"`, `"true"`, `"1"`, an empty string, garbage) | **not on**, with a WARN naming tenant, key and value; tenant-api refuses it |
| object whose switch says off (`target: disable` or `enabled: false`) | off — with or without `expires`; not on inside `recurring:` windows either |
| object whose switch says on (`target: enable` or `enabled: true`) | on, until `expires` when given; also on inside `recurring:` windows (`expires` does not limit them) |
| object with no switch and an `expires` | on until `expires`; also on inside `recurring:` windows |
| object with no switch and only `recurring:` | on inside each window only (UTC; [#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)) |
| object whose `target` and `enabled` disagree, whose `target` is none of the words above, whose `enabled` is not a YAML boolean, with an unknown field (one in a `recurring` entry included — the old `cron` / `duration`, an unknown weekday, a `window` that does not parse), or that says nothing (only `reason`) | **not on**, with a WARN; tenant-api refuses it |

Only `_state_maintenance` takes an object; any other `_state_<filter>` written as one is not on. A tenant that does not write the key still gets the filter's `default_state`; a value written but not read does **not** fall back to `default_state` — it is not on: noisier rather than alerts silently suppressed. A value the file already holds that a write leaves unchanged is only a NOTICE at tenant-api.

**Alertmanager inhibit_rules Template**

```yaml
inhibit_rules:
  # Severity Dedup: TWO rules for every tenant (generated by generate_alertmanager_routes.py;
  # never write them into the base — a base holding the generator's rules is refused; #3899, #4097)
  # Tenants with _severity_dedup: "disable" are in both targets' tenant!~ exclusion list → receive both notifications
  # No rule is generated when no tenant is at "enable"
  # (1) both alerts carry da_cluster: suppression only within one tenant, metric_group and cluster
  - source_matchers:
      - severity="critical"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=~".+"
      - da_migrated=""          # #4355: a migrated alert is never a source
    target_matchers:
      - severity="warning"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=~".+"
      - tenant!~"db-b"          # exclusion list: the disabled tenants, sorted, joined with |
    equal: ["tenant", "metric_group", "da_cluster"]
  # (2) neither alert carries da_cluster (a Prometheus without external_labels.da_cluster): same tenant and metric_group
  - source_matchers:
      - severity="critical"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=""
      - da_migrated=""          # #4355: a migrated alert is never a source
    target_matchers:
      - severity="warning"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=""
      - tenant!~"db-b"
    equal: ["tenant", "metric_group"]

  # Silent Mode: suppress warning notifications
  - source_matchers:
      - alertname="TenantSilentWarning"
      - da_migrated=""
    target_matchers:
      - severity="warning"
    equal: ["tenant"]

  # Silent Mode: suppress critical notifications
  - source_matchers:
      - alertname="TenantSilentCritical"
      - da_migrated=""
    target_matchers:
      - severity="critical"
    equal: ["tenant"]

  # Infra-outage → SLO burn notification-storm suppression (opt-in pattern, NOT
  # shipped by default; ADR-105 §11). During a global infra incident the
  # per-tenant SLO burn alerts are symptoms — use the infra alert as the source
  # to suppress their notification fan-out. Measurement is unaffected: inhibit
  # only blocks notifications; recording rules and ALERTS evaluation continue,
  # so error-budget burn stays fully recorded in the TSDB.
  - source_matchers:
      - alertname="MassExporterOutage"   # substitute your environment's infra-outage alert/sentinel
    target_matchers:
      - slo_burn="true"                  # discriminator label emitted by the slo_burn_rate recipe
    # deliberately NO equal: a global infra incident suppresses burn notifications for ALL tenants
```

> **Why the infra-outage suppression is not shipped by default**: whether SLO pages should go quiet during an infra incident is an **organizational decision** — some teams want them firing regardless (an SLO is the user's perspective; users keep suffering until the infra is fixed), others treat them as duplicate noise. The platform's stance is to document the pattern and structurally provide the `slo_burn="true"` discriminator label ([ADR-105](../adr/105-custom-alert-engine.en.md) §11), leaving the mounting to the operator per organizational policy. The source alert need not be a sentinel — any alert with "global infra incident" semantics (such as `MassExporterOutage`) works as the source.
>
> ⚠️ **Interaction with the inhibit-semantics gate**: the two gated AM configs in this repo (try-local and the k8s configmap), and the generator's dedup rule (`tests/alertmanager-inhibit/testdata/generated_dedup_inhibit.yaml`), are enforced by `tests/alertmanager-inhibit` to have **every inhibit rule tenant-scoped** (`tenant` in `equal:`, or both sides pinning the same tenant literal). This pattern is deliberately global, and its source is a platform-level alert **without a `tenant` label** — `equal: ["tenant"]` would never hold (Alertmanager's equal semantics: source lacks the label while the target has it), and same-tenant pins on both sides are impossible — so it is **structurally inexpressible in tenant-scoped form**. Use it as-is in your own Alertmanager deployment; mounting it into this repo's gated configs first requires an explicit (audited) exemption in that gate — which is precisely the "not shipped by default, mount only after an organizational decision" stance, mechanically enforced.

### 2.8 Severity Dedup

v1.2.0 introduced **Severity Dedup** to resolve the issue of "TSDB records for warning being eliminated when critical fires."

**Design change:** Auto-suppression moved from the PromQL layer (`unless critical`) to the Alertmanager layer (`inhibit_rules`). TSDB always records both warning and critical simultaneously; dedup only controls notification behavior.

```mermaid
flowchart TD
    A["Prometheus<br/>warning alert fires"] --> B["TSDB record ✅"]
    C["Prometheus<br/>critical alert fires"] --> D["TSDB record ✅"]
    B --> E{"Alertmanager<br/>inhibit_rules"}
    D --> E
    E -->|"critical exists<br/>same metric_group + tenant + cluster"| F["warning notification ❌ suppressed"]
    E -->|"warning only"| G["warning notification ✅"]
    E -->|"critical"| H["critical notification ✅"]
```

**Per-Tenant Control Mechanism**

The opt-out is TWO global inhibit rules with an exclusion list (the rule count does not grow with the tenant count; [#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899), [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)):

1. `generate_alertmanager_routes.py` scans all tenant YAML files for `_severity_dedup` setting
2. It generates two rules: source `severity="critical"` (with `da_migrated=""` too: a migrated alert migrate writes back is never a source, [#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)), target `severity="warning"`, both sides requiring `metric_group=~".+"` and `tenant=~".+"`; they differ only in how they read the cluster label `da_cluster` (each Prometheus's `external_labels.da_cluster`, [ADR-401](../adr/401-multi-cluster-deployment.en.md)):
    - both sides carry it (`da_cluster=~".+"`): `equal: ["tenant", "metric_group", "da_cluster"]` — suppression only within one tenant, one `metric_group` and one cluster; when a tenant runs in several clusters, a critical in one does not suppress another cluster's warning
    - neither side carries it (`da_cluster=""`, a Prometheus that has not set the external label): `equal: ["tenant", "metric_group"]` — suppression within one tenant and one `metric_group`, so two clusters that both lack the label still suppress each other

    An alert with the label and one without never pair. One rule with an ungated `da_cluster` in `equal` would pair the same alerts (Alertmanager reads a label missing from both alerts as equal); there are two rules because this project requires every `equal` label to have a presence condition on at least one side, so that a label missing from both alerts can never silently read as equal, and writing the no-label case as a rule of its own keeps that check without an exception. Silent Mode (`equal: ["tenant"]`) and `CustomRecipeSilent` (`equal: ["tenant", "name"]`) deliberately stay tenant-wide: the sentinel is computed from threshold-exporter series, so its `da_cluster` only says which Prometheus evaluated it
3. Tenants with `_severity_dedup: "disable"` are listed in both rules' target `tenant!~"<list>"` (sorted, each turned into a regex literal, joined with `|`; Alertmanager anchors a regex matcher to the whole value, so `tb` does not exclude `tbb`) → receive both notifications. An empty list writes no such matcher; with no tenant at "enable" no rule is generated. The generator prints `INFO: <tenant>: severity_dedup disabled, excluded from the severity dedup inhibit rule` for each disabled tenant (finding kind `severity_dedup_excluded`, never blocking)
4. ⚠️ The rule states who is **out**: an alert carrying `tenant` for a tenant that is not in conf.d (one not onboarded yet, say) is deduped too
5. Only the generator writes dedup: a severity dedup rule the route generator itself writes (either of today's two rules, the single global rule written between #3899 and #4097 with no matcher on `da_cluster`, or the per-tenant shape before #3899; compared as the generator's rebuilt matcher sets: a matcher's spelling does not matter, but the `tenant!~` exclusion list must be written as the generator writes it (sorted, deduplicated)) in `--base-config` (or in `--apply`'s cluster source) is refused (exit 1, nothing written) — it would be merged into the output as written and override conf.d's `_severity_dedup` (`disable` included); usually it is an older output passed back as the source. An inhibit rule the operator writes in the base is operator policy: the dedup guard does not judge it, even where it overrides `_severity_dedup` (`disable` included); the other invariants still apply (the Watchdog must not be inhibited, a tenant-triggered rule must not silence platform alerts, every `equal` label must be presence-gated)
6. Exporter still outputs `user_severity_dedup{tenant, mode}` metric (only enabled tenants have a series; a disabled tenant sends none) → Prometheus sentinel `TenantSeverityDedupEnabled` for Grafana panels to display each tenant's dedup status

**Behavior Matrix**

| Setting | TSDB warning | TSDB critical | Warning Notification | Critical Notification |
|---------|------------|--------------|---------------------|---------------------|
| `_severity_dedup: "enable"` (default) | ✅ | ✅ | ❌ Intercepted by AM | ✅ |
| `_severity_dedup: "disable"` | ✅ | ✅ | ✅ | ✅ |

**Pairing Mechanism:** The `metric_group` label in alert rules allows Alertmanager to correctly pair warning/critical (since they have different alertnames). For example, `MariaDBHighConnections` and `MariaDBHighConnectionsCritical` share `metric_group: "mysql_connection_usage_percent"`. The dedup inhibit rule limits `metric_group=~".+"` on both sides, so alerts without a `metric_group` label do not participate in dedup. (The liveness-tier alerts `MariaDBDown`/`MariaDBClusterDown`/`MariaDBNoPrimary` carry `metric_group: mariadb_liveness` as of [#875](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/875) (MongoDB's alike carry `mongodb_liveness`), so the critical cluster-survival alert auto-inhibits the same tenant's warning instance alert.)

**Group names are one namespace per tenant:** the inhibit compares the tenant and `metric_group`, not the rule pack, so two packs using one value would let a tenant running both have one pack's critical inhibit the other's warning. `check_metric_group_pairs.py` therefore requires that each value belongs to one rule pack, that each group has a critical and a warning member (the inhibit mutes `severity="warning"` only; otherwise it inhibits nothing), and that `slo_` stays the custom-alert compiler's prefix ([#3692](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3692)). `migrate_rule` writes no group name: the original rule's labels are kept as written.

**Tenant Configuration**

```yaml
tenants:
  db-a: {}                                # Default enable — warning suppressed
  db-b:
    _severity_dedup: "disable"           # Receive both notifications
```

**Generated Alertmanager Configuration**

```bash
python3 scripts/tools/ops/generate_alertmanager_routes.py --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yml --dry-run
# Previews the merged alertmanager.yml: the (two) dedup inhibit rules are merged into your base
```

### 2.9 Alert Routing (Config-Driven Routing)

Tenants can manage notification destinations, grouping strategies, and timing controls via the `_routing` section. The platform tool `generate_alertmanager_routes.py` reads all tenant YAML files, generates Alertmanager route + receiver + inhibit_rules, and merges them into a base Alertmanager config (your own config, the source; the output is a separate product, [#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211)).

> supports six receiver types: webhook / email / slack / teams / rocketchat / pagerduty. Receivers are structured objects (`{type, ...fields}`), validated by `generate_alertmanager_routes.py` for required fields and corresponding Alertmanager config generation.

**Schema**

```yaml
tenants:
  db-a:
    _routing:
      receiver:                                         # required — structured object
        type: "webhook"                                 #   type: webhook/email/slack/teams/rocketchat/pagerduty
        url: "https://webhook.db-a.svc/alerts"
      group_by: ["alertname", "severity"]               # optional
      group_wait: "30s"                                  # optional, guardrail 5s–5m
      group_interval: "1m"                               # optional, guardrail 5s–5m
      repeat_interval: "4h"                              # optional, guardrail 1m–72h
      overrides: []                                      # optional, per-rule routing (§2.10)
```

**Timing Guardrails**

The platform enforces strict bounds on timing parameters; values outside limits are clamped and logged as WARN:

| Parameter | Minimum | Maximum | Default |
|-----------|---------|---------|---------|
| `group_wait` | 5s | 5m | 30s |
| `group_interval` | 5s | 5m | 5m |
| `repeat_interval` | 1m | 72h | 4h |

Durations are written the way Alertmanager reads them (`definitions.duration` of `tenant-config.schema.json`): whole numbers with units, largest unit first, each unit at most once (`y`, `w`, `d`, `h`, `m`, `s`, `ms`), or a bare `0` — `1h30m`, `90m` and `1d` all work. A spelling Alertmanager refuses (`1.5h`, `30m1h`, `1ns`) is replaced by the platform default with a WARN, and `generate-routes --validate` and `validate-config` exit 1; the exporter ignores the value ([#2490](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2490)).

**Interaction with Silent Mode**

Silent Mode naturally bypasses routing: Alertmanager's `inhibit_rules` intercept notifications before route evaluation. Therefore, even if a tenant configures custom routing, silent alerts will not send notifications.

**Tool Chain**

```bash
# Preview mode (merged into your base, nothing written)
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --output-alertmanager --base-config alertmanager.yml --dry-run

# CI validation (--validate writes nothing; with -o it is refused, exit 2)
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --validate \
  --policy .github/deployment-policy.yaml

# Write the merged alertmanager.yml (K8s GitOps: --output-configmap instead)
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --output-alertmanager --base-config alertmanager.yml \
  -o alertmanager.new.yml --policy .github/deployment-policy.yaml

# All-in-one merge into Alertmanager ConfigMap + reload
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --apply --yes
```

Exactly one mode flag (`--validate`, `--output-alertmanager`, `--output-configmap`, `--apply`); none is exit 2. The former fragment mode is gone: appending the fragment after your own routes, as its header said, could not put the platform routes (Watchdog and the rest) first. `--validate` checks YAML validity + webhook domain allowlist (exit 0/1 for CI consumption); with `--strict`, domain-policy (ADR-104) violations escalate from WARN to ERROR and fail the run (CI runs `--validate --strict`). The three output modes share one merge: output = merge(source base, conf.d), the base being your own config and not an output of this tool (one carrying the `# GENERATED by da-tools generate-routes` line every output starts with, or holding `tenant-*` / `platform-enforced*` receivers, is refused, exit 1); the platform routes come first, your own routes follow in their order, the tenant routes come last; when conf.d changes, run it again on the same source. `--apply` does the same merge on the cluster ConfigMap's `alertmanager.base.yml` (the source; the first time, the existing `alertmanager.yml`), writes back `alertmanager.yml` and `alertmanager.base.yml`, and triggers reload. ⚠️ The v2.9.0 image still has the fragment mode and no `--output-alertmanager`, and its `--apply` replaces `route.routes` whole <!-- image-caveat: v2.9.0 --> Output supports six receiver types: webhook, email, slack, teams, rocketchat, pagerduty.

### 2.10 Per-rule Routing Overrides 

Per-rule Routing Overrides allow tenants to route specific alerts or metric groups to different receivers (e.g., DBA-critical alerts to PagerDuty, everything else to Slack).

**YAML example:**

```yaml
tenants:
  db-a:
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
      overrides:
        - alertname: "MariaDBReplicationLag"
          receiver:
            type: pagerduty
            service_key: {secret: {key: pagerduty-service-key}}
        - metric_group: "redis_memory_used_bytes"
          receiver:
            type: webhook
            url: "https://oncall.example.com/redis"
```

**Design rules:**

- Each override must specify exactly one of `alertname` or `metric_group` (not both)
- Override receivers use the same `build_receiver_config()` validation and domain allowlist checks
- `expand_routing_overrides()` generates sub-routes nested under the tenant's main route as its `routes` (in `overrides` order, first match wins); only alerts that match no override use the main route's receiver. The `tenant="<id>"` matcher lives on the main route only; each sub-route carries just its own `alertname` / `metric_group` matcher
- Timing parameters (`group_wait`, `group_interval`, `repeat_interval`) and `group_by` can be overridden per-rule, subject to the same platform guardrails; **values an override leaves out are inherited from the tenant's main route** (an Alertmanager child route inherits from its parent). Before [#2252](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2252) overrides were siblings of the main route and inherited unset values from the root (e.g. 12h) instead

### 2.11 Platform Enforced Routing 

Platform Team can configure `_routing_enforced` in `_defaults.yaml` to insert platform routing before all tenant routes (with `continue: true`), enabling dual-channel notifications where "NOC always receives + tenant also receives":

```yaml
# _defaults.yaml — Mode A: unified NOC receiver
_routing_enforced:
  enabled: true
  receiver:
    type: "webhook"
    url: "https://noc.example.com/alerts"
  match:
    - 'severity="critical"'  # Only critical alerts sent to NOC (a list of Alertmanager matcher strings)
```

⚠️ `enabled` must be a YAML boolean (`true` / `false`). A string such as `yes`, `n` or `'true'` (the generator reads yaml.v3 through `da-guard parse-tree`, so an unquoted `yes` / `no` is a string too) does **not** enable NOC routing: the generator refuses the whole tree in every mode, exit 1 ([#2164](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2164), [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)). The shape of the rest of `_routing_enforced` is checked by `platform-defaults.schema.json`, which reuses the tenant schema's definition.

Do not write `da_migrated` in `match`: only migrate-rule's alerts carry that label; in the shadow period the shadow route takes them before this route, and after cutover they route as the tenant's other alerts do, this NOC route included. Written there, it leaves the NOC route only a cut-over tenant's migrated alerts, or none of them; the generator renders it as written with a WARN (`routing_enforced_match_migrated`, never blocking, [#4368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4368)). Write `alert_source` as after [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273), too: tenant alerts carry `alert_source="tenant"`, so "tenant alerts only" is `alert_source="tenant"` and "every alert but the platform's" is `alert_source!="platform"`; the old spellings `alert_source=""` (no tenant alert at all) and `alert_source!=""` (the tenant alerts too, sent twice) are rendered as written with a WARN (`routing_enforced_match_alert_source`, never blocking, [#4927](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4927)).

**Per-tenant Enforced Channel :** If the receiver field includes `{{tenant}}`, the system automatically creates independent enforced routes for each tenant, allowing Platform to establish per-tenant notification channels that tenants cannot refuse or override:

```yaml
# _defaults.yaml — Mode B: per-tenant independent channels
_routing_enforced:
  enabled: true
  receiver:
    type: "slack"
    api_url: {secret: {key: slack-api-url}}
    channel: "#alerts-{{tenant}}"    # → #alerts-db-a, #alerts-db-b, ...
```

`generate_alertmanager_routes.py` inserts platform route before tenant routes. Mode A generates a single shared route; Mode B generates N per-tenant routes (each with `tenant="<name>"` matcher + `continue: true`). Disabled by default; Platform Team enables as needed. See [BYO Alertmanager Integration Guide §8](../integration/byo-alertmanager-integration.en.md#8-platform-enforced-routing).

### 2.12 Routing Profiles & Domain Policies (ADR-104)

When multiple tenants share the same on-call team and notification policy, the `_routing` block duplicates extensively. ADR-104 introduces a two-layer mechanism to solve this:

**Routing Profiles**: Define named routing configurations in `_routing_profiles.yaml`; tenants reference via `_routing_profile`:

```yaml
# _routing_profiles.yaml
routing_profiles:
  team-sre-apac:
    receiver:
      type: slack
      api_url: {secret: {key: slack-api-url}}
    group_by: [tenant, alertname, severity]
    group_wait: 30s
    repeat_interval: 4h

# db-a.yaml — Tenant only needs to reference profile
tenants:
  db-a:
    _routing_profile: team-sre-apac
```

**Domain Policies**: Define business domain compliance constraints in `_domain_policy.yaml` (e.g., financial domain forbids Slack notifications); validated after route generation, not injected into config values. Receiver-type constraints are enforced by the generator's `--validate --strict` (CI's `guard-defaults-impact.yml` runs it too); da-guard no longer judges them since [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) and exits 4 (undetermined) when the tree holds routing or a `_domain_policy`; tenant-api does not judge them itself — every write goes to the generator in the same pod, and a violation answers 422 `GENERATOR_FINDINGS` ([#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903), [ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §4). The generator judges the merged routing (including `routes` a profile brings), with `forbidden_receiver_types` and `allowed_receiver_types` judged separately ([#2280](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2280)). `require_critical_escalation` is enforced by the generator too; a destination that still catches some critical alerts before PagerDuty is only a warning ([#2325](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2325)).

**When the policy file cannot be used ([#2486](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2486) Q7-2, [#2730](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2730))**: the route generator (`generate-routes --validate --strict`) is the judge. da-guard does not read the policy file's content: a `_domain_policy.yaml` / `.yml` in the tree is undetermined evidence (`domain_policy`), exit 4; a policy file `parse-tree` cannot read is dropped whole by the exporter since [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206), exit 3 (outside `--scope`, undetermined evidence `unreadable_outside_run`), left to the generator ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §9). The generator reads the file with PyYAML, and every case reported as `domain_policy_unusable` makes the generator refuse the whole tree in **every mode** (rc 1, nothing written or applied; [#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116) — most used to block under `--strict` only). In the cases below the whole file is unusable: a second YAML document; a `domain_policies:` that is not a mapping (no value is no policy and is accepted); a value PyYAML has no constructor for or cannot construct (`=`, `! "*"`, `!custom x`, `!!int x`, a `!!merge` where a value goes), and a `require_critical_escalation` PyYAML refuses (`!!bool maybe`, `!!null {}`); a TAB outside quotes, comments and block scalars (`key:<TAB>value`, a TAB at a line's end, `---<TAB>`); a file that is not UTF-8 (UTF-16 with a byte order mark included); a policy path that is a directory or a dangling symlink. In the cases below one policy cannot be enforced as written, also reported as `domain_policy_unusable` with the whole tree refused: a policy or `constraints` that is not a mapping (null means no constraint and is accepted); a `tenants` that is not a list or holds an entry that is not a tenant id (`tenants: null` applies to no tenant and is accepted); a list constraint that is not a list, or an `enforce_group_by` entry that is not a non-empty string; a `max_repeat_interval` / `min_group_wait` that does not read as a duration (`banana`, `-1h`); a `require_critical_escalation` that reads but is not a boolean (`"true"`, `1`; [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)), while an unquoted `yes` / `on` and `! "true"` read as true, as PyYAML reads them, and are accepted; a `forbidden_receiver_types` / `allowed_receiver_types` entry that is not a receiver type the generator renders — a misspelt name (`webhok`), `opsgenie`, a non-string (`!!null webhook`, `yes`, `1`), a collection (a mapping, a list) ([#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116)). The receiver types are the set tenant-config schema's receiver definitions declare, and `domain-policy.schema.json`'s enums are pinned to it. A null domain key (`~:`) names no domain. A `domain_policies:` block in a file other than `_domain_policy.yaml` / `.yml` (`_defaults.yaml`, a tenant file, any other `_` file) is never read whatever it holds, and is reported as `domain_policy_unusable` too (`field` `domain_policies`), the whole tree refused, the message saying to move it into the `_domain_policy.yaml` of the same directory; it used to be blocked under `--strict` only, a WARN at exit 0 otherwise. da-guard lists such a top-level key as `domain_policy` undetermined evidence as well ([#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)). tenant-api does not read the policy file itself ([#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)): when the repo's policy file cannot be used, the generator reports `domain_policy_unusable` and a write through tenant-api answers 422 `GENERATOR_FINDINGS` — no last good content is kept. `tenant_api_policy_available` reflects whether the generator container can judge (the deployment policy file included), not this file; only when the container cannot judge do writes answer 503. A missing file is still a legal "no policy".

**CI division of labour ([#2315](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2315))**: routing in **tenant files** (not `_`-prefixed) is gated by the generator, `generate_alertmanager_routes.py --validate --strict --policy` — the required check in `validate.yaml` runs it once over `components/threshold-exporter/config/conf.d/` and once over `try-local/seed/conf.d/`. da-guard (`guard-defaults-impact.yml`) **triggers only when a `_`-prefixed platform file changes**; a PR touching only tenant files never runs it, so do not treat it as the tenant-routing gate. A tenant id written in two tenant files (at any depth) is refused by the generator with rc 1 in every mode, naming every file — the same whole-tree rejection as the exporter and da-guard; a `_` platform file's `tenants.<id>` is an overlay, not a second declaration. The generator and validate-config's `tenant_uniqueness` share one definition of a duplicate; the rare shapes the exporter cannot decode count as declarations in both. ⚠️ The generator reads a flat conf.d only: tenant files in subdirectories take part in the duplicate check alone, and their routing is not validated (see [#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326)).

**Four-layer merge pipeline**:

```
_routing_defaults → routing_profiles[ref] → tenant _routing → _routing_enforced
  global default      team shared template      tenant override    NOC immutable override
                                                        ↓
                                              domain_policies (constraint validation)
```

Later layers override earlier layers; `_routing_enforced` always final override. Domain Policies don't modify values, only validate final result against constraints.

**Debug tool**: `explain_route.py --show-profile-expansion` shows merge result at each layer, pinpoints config source.

See [ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.en.md) for details.

### 2.13 Performance Architecture: Pre-computed Recording Rule vs Runtime Aggregation

The most common customer question: "Will Prometheus CPU/Memory spike as tenants grow?" The answer is no, because the platform's three-layer Rule Pack design shifts computation cost from "alert evaluation time" to "background pre-computation."

**Traditional approach (Runtime Aggregation) — scans all raw data on every evaluation:**

```yaml
# Every Alert evaluation: Prometheus loads all Pod raw series, runs rate + sum
- alert: TenantCPUHigh
  expr: |
    sum by (namespace) (rate(container_cpu_usage_seconds_total{container!=""}[5m]))
    > on(namespace) group_left()
    tenant_cpu_threshold
```

With N tenants and 10,000 Pods, every 15-second evaluation cycle requires Prometheus to: load 10,000 time series chunks from TSDB → execute `rate()` → execute `sum by (namespace)` → finally perform `>` comparison. Computation is O(pods × tenants), growing linearly with scale.

**This platform's approach (Pre-computed Vector Join) — alert evaluation is pure in-memory comparison:**

```yaml
# Part 2 Recording Rule (runs in background, produces low-cardinality metrics)
- record: tenant:cpu_usage:rate5m
  expr: sum by (tenant) (label_replace(rate(container_cpu_usage_seconds_total{container!=""}[5m]), "tenant", "$1", "namespace", "(.+)"))

# Part 3 Alert Rule (compares two pre-computed number vectors)
- alert: TenantCPUHigh
  expr: |
    tenant:cpu_usage:rate5m
    > on(tenant) group_left()
    tenant:alert_threshold:cpu_usage
```

Recording Rules aggregate 10,000 raw series into N tenant-level numbers in the background. Alert evaluation only performs an N-vs-N Vector Join in memory. Computation is O(tenants), independent of Pod count.

**Guardrails:**

- **Cardinality Guard**: threshold-exporter enforces a per-tenant 500 metric limit. If misconfiguration occurs, the Go engine truncates output and logs ERROR, preventing TSDB OOM
- **500 is alerting scenarios, not raw metrics**: A single `cpu_warning_threshold: 80` is applied to all Pods under that tenant via Recording Rule Vector Join. 500 represents "500 distinct threshold definitions" — well beyond the SRE best practice of 10-20 core alerts per service

**Verify in your environment:**

Performance depends on your TSDB size, scrape interval, and hardware. Use the built-in tools to assess in your own environment:

```bash
# Forecast cardinality growth trends, predict when limits will be reached
da-tools cardinality-forecast --prometheus http://prometheus:9090 --warn-days 30

# Check per-tenant metric count health
da-tools diagnose <tenant> --config-dir conf.d/
```

> threshold-exporter config reload baseline (1000-tenant cold 112 ms / steady reload 1.30 ms) at [benchmarks.en.md §1 Scale](../benchmarks.en.md#1-scale-how-many-tenants); full `Resolve_*` engineering-reference series at [Benchmark Playbook §Engineering Reference Benchmarks](../internal/benchmark-playbook.md#engineering-reference-benchmarks). Incremental migration guide at [incremental-migration-playbook](../scenarios/incremental-migration-playbook.en.md).

### 2.14 Tenant Management API Architecture (ADR-301)

v2.4.0 introduces tenant-api as the management plane backend for da-portal. The design follows four core principles: Git as source of truth, authentication delegation, shared validation logic, and graceful degradation.

**Commit-on-Write Mechanism:**

tenant-api uses no database. Every tenant config write modifies YAML files under `conf.d/` and commits with the operator's email as the git commit author: direct mode commits in its own working tree, PR mode opens a PR for review. This ensures: (1) the Git repo remains the single source of truth with no Git↔DB sync issues; (2) configuration state at any point in time can be fully reconstructed via `git log`; (3) change audit naturally integrates with GitOps workflows.

In direct mode, a commit made to the same working tree by another process during the write is answered with HTTP 409 and nothing is written. To avoid overwriting a change someone made after you read the file, a single-tenant write must carry `X-DA-Base-Hash` (the file hash returned by the read); the batch endpoints do not take this header and answer 400 when it is sent. PR mode does not support it: it only refuses a second PR for a tenant that already has one open, and batch writes skip that check. After a PR merges, reads may still return the old values, and sending a whole file based on them proposes to undo the merged change, so reviewers have to read the diff. Runtime state such as groups and saved views is not written back to Git; see [ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.en.md).

**RBAC Hot-Reload:**

`_rbac.yaml` maps IdP groups to tenant subsets. The API server stores parsed RBAC structures behind an atomic pointer (`sync/atomic.Pointer`, swapping the config and its SHA-256 together) with periodic SHA-256 comparison for lock-free hot-reload — the same pattern used by threshold-exporter's config reload. Handler goroutines read via `Load()` with zero lock contention.

**Shared Validation Logic:**

tenant-api directly imports `"github.com/vencil/threshold-exporter/pkg/config"`, reusing `ValidateTenantKeys()`, `ResolveAt()`, `ParseConfigFile()` and other core validation functions, so key validation shares its source with the exporter. What the API and `da-tools validate-config` (Python) reject is **not** the same set, though: the API has write-only refusals (for example, adding another tenant's section to a tenant file), and `validate-config` has its own routing and policy checks.

**Portal Graceful Degradation:**

The portal's tenant-manager.jsx probes tenant-api availability on load. When the API answers 401 (not signed in, or the session expired), the page sends the browser to oauth2-proxy's sign-in and back to the same page afterwards; it does not show other data instead ([ADR-305](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) §5). When the API is healthy, full CRUD operations are enabled; when it is unavailable (API server restart, a static site with no tenant-api), the page reads the `platform-data.json` generated at deploy time, and if that cannot be read, built-in demo data. Neither is live data: a banner says which one the page is showing, and nothing can be written meanwhile; the offline data is shown as it is, with no demo tenant or group mixed in ([#3306](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3306)).

> Full decision context and alternative analysis at [ADR-301](../adr/301-tenant-api-writes-tenant-config-back-to-git.en.md).



### 2.15 Custom Alerts (Tenant-Authored, ADR-105 §3)

The platform and tenants can author custom alerts from platform-authored **parameterized recipes** — **never writing PromQL** (the declarative bedrock holds). Fill in a `_custom_alerts` block in one of three places: the tenant's own entry, that tenant's `tenants:` entry in a root platform file (for example `_platform.yaml`), or a profile. The exporter takes the first of these, in that order, for each tenant and **does not merge**; alerts shared by a group of tenants go in a profile those tenants bind. `_custom_alerts` in a `_defaults.yaml` (top level or under `defaults:`, at any level) is never served — there is no subtree inheritance. The compiler compiles this very reading of the exporter's (`da-guard served-values`), so every recipe the exporter serves has a rule, whichever of the three places it is written in ([#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)). Rule and example: [ADR-105 §3 "Where a recipe is declared"](../adr/105-custom-alert-engine.en.md).

For the available recipes, what each is for and its parameters, see the [recipe library README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md). Label filtering uses the safe `selectors` (`=`) / `selectors_re` (`=~`) maps, assembled by the compiler (key validation + value escaping) — PromQL injection is structurally impossible.

**Vectorized compilation (preserves O(M))**: the compiler groups all declarations by shape signature `(recipe, metric, op, window, quantile, denominator, selectors)` and emits **one** `app_metric > on(tenant) group_left(...) user_threshold{...}` rule **per shape** — rule count = shape count, **not** tenant count (the same O(M) guarantee rule packs hold, [benchmarks.en.md §2](../benchmarks.en.md)). The alertname is the static shape slug; one rule is shared across tenants. Severity is tenant-decided; each shape emits only the declared severity branches. `mode` (page/silent) is a per-tenant routing class that is **not** part of the shape signature (so it never forks the rule — O(M) holds); instead it rides the data plane via `group_left(name, mode)` into an alert label, so two tenants on the same shape with different modes still route independently (silent→null / page→pager). The version graceful-join reuses the existing version-aware mechanism (absent label falls back to `default`).

**Phasing**: S1+S2 ships the **compiler + recipe library + schema + tests** (`make custom-alerts-compile`). **S3a** adds the data plane: threshold-exporter parses tenant `_custom_alerts` and emits `user_threshold{component="custom", metric, recipe_id, name, mode}` (label form A; malformed declarations fail loud → `da_custom_alert_parse_errors` gauge; `_custom_alerts` is read from the structure it was written as, so a scalar — even a string whose text is a list — serves no entry and counts as a parse error, and the write gate refuses it too, [#3638](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3638)). **S3b shipped (v2.9.0)**: the committed pack is deployed (`k8s/03-monitoring/configmap-rules-custom-alerts.yaml`), and custom alerts can fire in prod; the repo's #731 closed-label contract structurally couples "committed pack" with "exporter emission", so the pack was committed only once the exporter emits (avoiding a rule that cannot fire shipping to prod). See the recipe library at [`rule-packs/recipes/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/rule-packs/recipes); full design in [ADR-105 §Custom Alerts](../adr/105-custom-alert-engine.en.md).
