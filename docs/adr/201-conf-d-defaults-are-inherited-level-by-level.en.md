---
title: "ADR-201: conf.d Defaults Are Inherited Level by Level, Tenant Files Hold Only Differences, and Two Hashes Tell Whom a Change Affects"
tags: [adr, defaults, inheritance, hot-reload, dual-hash, conf-d]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---
# ADR-201: conf.d Defaults Are Inherited Level by Level, Tenant Files Hold Only Differences, and Two Hashes Tell Whom a Change Affects

> **Language / 語言：** **English (Current)** | [中文](./201-conf-d-defaults-are-inherited-level-by-level.md)

## Status

**Accepted** (2026-04-19)

## Decision in brief

1. **Level-by-level inheritance**: every directory level of conf.d/ may hold a `_defaults.yaml`. A tenant's config is the defaults stacked from the root downwards, with the tenant file on top.
2. **Platform defaults are built into the programs**: the thresholds the platform ships armed are compiled into the programs that read conf.d and sit below the root; customer files hold only overrides and opt-outs.
3. **Tenant files hold only differences**: a value shared by a group of tenants goes in the `_defaults.yaml` of the directory above them; a tenant file holds only the keys that differ from what it inherits.
4. **Two hashes**: each tenant gets a hash of its tenant file and a hash of the config after stacking; the second one tells whether a defaults change really affected this tenant.

How the config files are split into directories is decided by [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md).

## Terms

- **Tenant file**: a file whose name does not start with `_` and that declares tenants under `tenants:`. **Platform file**: a file whose name starts with `_`, such as `_defaults.yaml`.
- **Tenant side**: the tenant file, the `tenants:` entries of the root platform files, and the profile the tenant picks with `_profile`, taken together.
- **Reserved key**: a key starting with `_`, such as `_silent_mode`, `_severity_dedup` or `_state_<filter>`. Every other key is a threshold.
- **Exporter**: threshold-exporter, which serves thresholds as `user_threshold` series on `/metrics` for Prometheus to scrape.
- **Effective config**: what applies to a tenant once every level is stacked. Read it with `da-guard effective`, tenant-api's `GET /api/v1/tenants/{id}/effective`, or `describe_tenant.py`.
- **da-guard**: this repo's conf.d/ checking tool. `da-guard effective` prints the effective config, and `da-guard served-values` prints the values the exporter's `/metrics` would serve. The full conditions and fix of each finding are in the [CLI reference](../cli-reference.en.md#guard).
- **Hot reload**: the exporter rescans the directory periodically and applies new config without a restart. Deployed with the chart, a config change is a rolling restart, not a hot reload ([ADR-207](207-configuration-split-into-immutable-configmaps.en.md)); the two hashes are still computed as each new pod loads.

## Background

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

- **`_metadata` is not inherited from a `_defaults.yaml`**, and does not appear in the effective config. A root platform file's `tenants.<id>._metadata` is not part of this chain: it merges with the tenant file's `_metadata` key by key (the rule is in [The `tenants:` block in a platform file](../design/conf-d-inheritance.en.md#the-tenants-block-in-a-platform-file)).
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

- **The tenant's value is quoted; the values under `defaults:` are not.** A tenant threshold is a string or an object with a schedule; `defaults:` takes numbers.
- **A threshold must be declared at the root before a value from a subdirectory or a tenant is served.** Three things count as declaring it: a value in the root `defaults:`, a listing in the root's `optional_overrides:` (a list that only says these keys exist, without a platform default), or being in the built-in layer. Undeclared, it is not served on `/metrics` even when the effective config shows a value.
- **`<key>_critical` needs more**: a listing under `optional_overrides:` alone is not enough; the base must have a value in the root `defaults:` or be in the built-in layer.

Who names an undeclared key, and how a critical default works, are in [the inheritance and merge specification §3](../design/conf-d-inheritance.en.md#3-example).

### 4. A threshold written as `null` is the same as not writing it at that level

**To switch an alert off, write `"disable"`, not `null`.** In YAML, `kx:` followed by nothing parses to `null`, exactly like `kx: ~`; if `null` meant off, forgetting to fill in a value would silently switch an alert off. When config is wrong, an extra alert is better than a missing one.

- **A threshold written as `null`** still gets the value from above, as if it were not written. Under the root `defaults:`, a key outside the built-in layer written as `null` is not declared (§3). In a tenant file the schema check rejects it; delete the key to inherit.
- **Other keys behave differently with `null`**: a reserved key written as `null` on the tenant side deletes the value handed down, and the tenant gets the platform default; `null` in the timing and grouping fields of `_routing` means the upper value is not inherited; `_routing.receiver: null` drops the tenant's whole route, and its alerts fall to the root route.
- **A subdirectory `_defaults.yaml` does not carry reserved keys**: the exporter never applies a reserved key written in a subdirectory's `defaults:`, and da-guard reports an error when its value is not `null`. For the value to take effect, write it in each tenant's own `tenants:` entry.

What `null` and `"disable"` do in each place, what counts as `null`, and how a subdirectory's reserved key shows up everywhere, are in [the inheritance and merge specification §4](../design/conf-d-inheritance.en.md#4-a-threshold-written-as-null-is-the-same-as-not-writing-it-at-that-level).

### 5. Which keys of a `_defaults.yaml` enter the effective config

**Keys under `defaults:`, and the `tenants:` and `profiles:` blocks of the root platform files, enter the effective config and `merged_hash`.**

- **`defaults:`**: the root `_defaults.yaml` must have it; without it the exporter does not read its thresholds. A subdirectory file without it (or with it `null`) is merged whole as defaults.
- **`tenants:` in a root platform file** holds the platform's defaults for existing tenants: for the same key the tenant file wins, and a platform file cannot create a tenant. The `tenants:` of a platform file in a subdirectory is not read.
- **`profiles:` in a root platform file** enters the effective config only when a tenant picks it with `_profile`.

The other top-level keys (such as `state_filters`, `_routing_defaults` and `_custom_alerts`) each have their own reader, and a change to one is not necessarily reflected in `merged_hash`; confirm it where it is read. Of these, `max_metrics_per_tenant` (how many threshold series one tenant may serve; 500 when unset) is read only from the top level of the root `_defaults.yaml`, so a tenant cannot raise its own cap. Where to confirm each key is in [the inheritance and merge specification §5](../design/conf-d-inheritance.en.md#5-which-keys-of-a-_defaultsyaml-enter-the-effective-config).

### 6. Do not indent top-level keys into `defaults:`

Indent a top-level key into `defaults:` and its reader no longer finds it. What happens instead depends on the value's type, from one extra threshold series per tenant with no warning to the whole file being dropped, and `check_confd_schema.py` answers `OK` to each; the result for each type is in [the inheritance and merge specification §6](../design/conf-d-inheritance.en.md#6-do-not-indent-top-level-keys-into-defaults).

### 7. Dual hash and reload

| Hash | What is hashed | Purpose |
|:--|:--|:--|
| `source_hash` | SHA-256 of the tenant file's bytes | did the tenant file change |
| `merged_hash` | SHA-256 of the levels' written values laid into one | did the config the tenant gets change |

For example, changing or removing the root's `pg_locks_count` in the example leaves `fin-db-001`'s `merged_hash` unchanged: the finance level already overrides it.

`merged_hash` looks at the written values, not at the clock:

- **One value per threshold**: of the levels that write it, the one closest to the tenant wins whole, which is the shape `/metrics` serves.
- **The written values are hashed**: rewriting `80` as `"80"` moves the hash while `/metrics` serves the same value.
- **No clock**: when a value passes its `expires:`, the hash does not change on its own with no file edited.
- **The built-in values count too**: when the platform changes a value of the built-in table, the `merged_hash` of every tenant that does not override that key moves.

**Every reload rebuilds the whole config.** The two hashes decide what a change is recorded as for each tenant, for the metrics: when the tenant file changed, or a defaults change moved `merged_hash`, it is applied; when `merged_hash` did not move and every changed key is overridden on the tenant's side, it is shadowed; every other unmoved case is cosmetic.

The full rules for canonicalizing and laying the levels into one, how a change is classified, and when a reload happens, are in [the inheritance and merge specification §7](../design/conf-d-inheritance.en.md#7-dual-hash-and-reload).

### 8. Changes to some top-level keys are invisible in the effective config

The root's `_routing_defaults` and `state_filters` do not enter the effective config and leave `merged_hash` unchanged, so `/effective`, `describe_tenant` and `tenant-verify` do not see changes to them. This is a cost accepted deliberately so that §7 records changes correctly (see Alternative D for why), with two consequences:

- **`effect="cosmetic"` does not mean only a comment changed.** Editing only the root's `_routing_defaults`, or a key a deeper `_defaults.yaml` already covers, is recorded as cosmetic too.
- **`da-tools tenant-verify --expect-merged-hash` is not evidence here.** After a change to only the root's `_routing_defaults` it exits 0, which means this face is not covered, not that a rollback was verified.

"Whom does this change affect" is a question about each reader's output, and config-diff answers it ([ADR-204](204-config-diff-compares-rendered-output.en.md)).

### 9. Routing settings are inherited level by level along directories

The root's `_routing_defaults` does not enter the effective config (a tenant's own `_routing` does), but routing settings have their own inheritance chain along the same directory tree.

**The levels are merged shallowly, top-level key by top-level key, the deeper level winning; then the routing profile is applied, and finally the tenant's own `_routing`.** For example, when the root supplies `receiver` and `group_wait: 60s` and `a/_defaults.yaml` supplies `group_wait: 10s`, a tenant under `a/` gets the root's `receiver` and 10s. The merge is shallow because deep-merging `receiver` would keep the upper level's `api_url` when a lower level switches `type` from `slack` to `pagerduty`, mixing the fields of two receiver types.

- **`_routing_enforced` (the route the platform enforces) is accepted only at the root.** An enforced route scoped to one subtree is not supported today; it will be reconsidered when a customer or team explicitly needs one.
- **A subdirectory's `_routing_defaults` may not write `receiver` or `overrides` as `null`**; otherwise every tenant in the subtree without its own receiver would lose its route.
- **Routing profiles and domain policies may live in a subdirectory**: a profile is visible only to tenants at that level and below, and a policy constrains only that subtree; policies of different levels stack, and a tenant must satisfy each of them.

Which files each level is read from, and the exit code of each violation, are in [the inheritance and merge specification §9](../design/conf-d-inheritance.en.md#9-routing-settings-are-inherited-level-by-level-along-directories).

### 10. When the effective config and `/metrics` disagree

On the same tree, `/effective` and `/metrics` can give different values — for example a subdirectory value the root does not declare, or a file with broken syntax. The decisions:

1. **The effective config shows the value each level wrote, verbatim; a value that is not served is named key by key in `not_served`, with the reason and the source file.** Thresholds are shown as their text, because that is what the exporter reads. The one exception is a reserved key a subdirectory writes (§4).
2. **Reasons come from the exporter's own verdicts while loading and resolving, never from comparing the two outputs.** A legal spelling's text and the served value can differ by design (for example `"60:critical"`), so comparing values would misjudge.
3. **An empty `not_served` does not mean `/metrics` serves what the effective config shows.** When a tenant override is past its `expires:`, the effective config shows the text as written, `/metrics` serves what the tenant would get with that line deleted, and `not_served` is still empty.
4. **A `_defaults.yaml` on the chain with broken syntax does not make the tenant disappear.** The effective config reads it as an empty file, still returns the tenant and lists the file in `chain_parse_failed`; `da-guard` ends with exit 3.
5. **Keys keep the author's spelling.** A retired spelling (for example `mysql_cpu`) is not `not_served`: `/metrics` serves the same threshold under its current name.

Examples, the list of reasons and each tool's answer are in [the inheritance and merge specification §10](../design/conf-d-inheritance.en.md#10-when-the-effective-config-and-metrics-disagree).

### 11. The built-in layer: the readers carry the thresholds the platform ships armed

The keys of the threshold registry (`rule-packs/threshold-registry.yaml`, the one source of every threshold key) and their platform values are compiled into the exporter, da-guard and tenant-api, below the root `_defaults.yaml`. Keys marked `arming: default` carry the platform's number; keys marked `operator` (the platform claims no value; the deployer calibrates one) are valued off. No `_critical` key is in the built-in layer.

**Why**: if `da-tools init` copied the defaults, numbers included, into the customer's root file, that file would then belong to the customer, and neither a key the platform adds later nor a recalibrated value would reach it: the matching alert would never fire, with no error. With the readers carrying them, the customer's tree holds only overrides and opt-outs, and the defaults move with the programs.

**One rule decides all of its behaviour: a value from the built-in layer has the effect of the same number written under the root `defaults:`; only the source differs.** A number at the root wins; a key the root does not write, writes as `null` or writes as a value that cannot be read (da-guard still reports `root_default_refused`) takes the built-in value.

**When the root cannot be read, the whole built-in layer is withheld.** A root `_defaults.yaml` that is absent, or whose `defaults:` is empty, is a legal tree, and the built-in layer gives its values. When the file is there but cannot be read (a syntax error, a symlink to a file that does not exist), the whole tree serves no default row and da-guard exits 3: the opt-outs written in it cannot be read either, and serving the platform's values then would switch on alerts the customer switched off.

**A key valued off counts as "the root has a value"**, so a value from a tenant, a profile or a subdirectory and a `<key>_critical` are all served, with no need to declare the key at the root or list it under `optional_overrides:`; off itself serves no base row and switches no family off.

**`"disable"` at the root** is inherited by every tenant and switches the whole family off: the base, `<key>_critical` and the dimensional keys `<key>{…}` ([ADR-205](205-keys-no-reader-reads-are-judged-by-measurement.en.md) §8); where a subdirectory, a profile or a tenant gives the base a value, the whole family comes back in that scope. It works only for a key of the built-in layer, and only the word `disable` is taken: one line at the root affects the whole tree, and with aliases such as `false` and `off` one value written by mistake would quietly switch a family off.

**Changing the built-in table is a breaking change**: it changes alert behaviour with no diff in the customer's repo, so it must be marked breaking in the changelog; CI checks that the digest of the table's content appears there.

**Components align by digest, not by version**: the exporter, da-tools (which holds da-guard) and tenant-api each have their own release line, and the rule packs have none, so "the same version" names nothing to compare. The data path reports no error for a skew: an alert may not fire, or a check may pass while the exporter does not serve those rows ([ADR-203](203-conf-d-is-parsed-once.en.md) §6); the digest metrics and the platform rule pack's alerts are what shows it. The threshold-exporter chart ships no rule packs, so without the platform pack there are no such alerts; da-guard in CI exports no metrics, so compare its digest yourself.

**Order relative to the upgrade**: delete the root's numbers that equal the platform's only after every reader is upgraded; write a root `"disable"` in the same change as the upgrade. An older exporter without the built-in table serves nothing for the deleted keys, and drops the whole file when it reads a root `"disable"`.

How to write each wanted result with an example, the limits of a root `"disable"`, the skew table, and the digest metrics and alerts, are in [the inheritance and merge specification §11](../design/conf-d-inheritance.en.md#11-the-built-in-layer-the-readers-carry-the-thresholds-the-platform-ships-armed).

### 12. Shared values go in `_defaults.yaml`; a tenant file holds only differences

1. **A shared threshold goes in the `_defaults.yaml` of the directory above that group of tenants**, under `defaults:`.
2. **Same as inherited means not written.** Every line in a tenant file is then a deliberate deviation, and a reviewer does not have to guess whether it pins the value or is a stale line someone forgot to delete.
3. **Every tenant still has its own tenant file.** A tenant is declared by its tenant file: no file, no tenant. A tenant with nothing to override is written as an empty mapping.
4. **The default is the group's median, not its mean**, so that one outlying tenant does not drag it off. This is guidance for whoever arranges conf.d/; no tool computes it for you and no check enforces it. [`da-tools migrate`](../cli-reference.en.md#migrate), which imports customer rules, works per tenant and does not produce this shape.

For example, three tenants have thresholds 80, 95 and 80: the median, 80, goes in `_defaults.yaml`, and only the tenant at 95 writes an override.

**da-guard warns about a redundant override in a tenant file with `redundant_override`, and by default does not block a merge** (`--warn-as-error` does; of the reserved keys only `_silent_mode` and `_state_*` are judged): a redundant override is harmless at run time and only blurs the intent. For a threshold key the question is "what if this line were deleted", not whether two values are equal. The full example and how it is judged are in [the inheritance and merge specification §12](../design/conf-d-inheritance.en.md#12-shared-values-go-in-_defaultsyaml-a-tenant-file-holds-only-differences).

## Consequences and known limitations

- **Benefits**: a default is written once and the whole subtree inherits it; each defaults change is classified per tenant as applied, shadowed or cosmetic, so the metrics show whom a change really affected.
- **Omitting a key means "use the platform's value"** (§11). A change to the built-in table changes alerts with no diff in the customer's repo; a customer who does not accept that writes the number into the root, which pins it. Such a line is deliberate and is not covered by §12's "same means not written": that rule is about tenant files only.
- A comment-only edit of a tenant file is recorded as applied too: the tenant-file branch does not compare `merged_hash` (§7).
- A subdirectory file without `defaults:` is merged whole, so changing one of its top-level keys (such as `state_filters`) moves the `merged_hash` of every tenant in that subtree.
- The rows the built-in layer adds count toward `max_metrics_per_tenant`. Over the cap the exporter truncates, and the rows cut first can be the tenant's own; da-guard names those tenants with `cardinality_exceeded` and exits 1.

## Alternatives considered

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

## Related

- [conf.d inheritance and merge specification](../design/conf-d-inheritance.en.md): the full `null` tables, who reads the main top-level keys, the hash rules, the routing limits, how to write and compare the built-in layer, and where the code is
- [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md): conf.d/ directory hierarchy
- [ADR-207](207-configuration-split-into-immutable-configmaps.en.md): how conf.d/ is delivered to Kubernetes
- [ADR-105](105-custom-alert-engine.en.md): `_custom_alerts`; [ADR-102](102-version-aware-thresholds-via-a-version-label.en.md): thresholds per version
- [ADR-205](205-keys-no-reader-reads-are-judged-by-measurement.en.md): how a key no reader reads is judged, and what `disable` switches off
- [CLI reference: da-guard](../cli-reference.en.md#guard): the list of findings and `not_served` reasons
