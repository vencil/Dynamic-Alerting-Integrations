---
title: "ADR-205: Keys No Reader Reads Are Judged by Measurement; Reserved Keys Are Declared in One Registry"
tags: [adr, conf.d, validation, da-guard, routing, schema]
audience: [platform-engineers, sre, contributors]
lang: en
---

# ADR-205: Keys No Reader Reads Are Judged by Measurement; Reserved Keys Are Declared in One Registry

> **Language / 語言：** [中文](./205-keys-no-reader-reads-are-judged-by-measurement.md) | **English (Current)**

## Status

**Accepted** (2026-10-16)

## Decision in brief

**Whether a key in a tenant's config does anything is decided by whether a reader actually reads it, not guessed from its name; a key no reader reads at any time of the day is an error and is blocked.** A reader is a program that reads tenant config: the exporter (turns thresholds into Prometheus metrics), the route generator (produces the Alertmanager config), the custom-alert compiler, and so on.

## Terms

- **Reserved key**: a `_`-prefixed key whose meaning the platform defines, such as `_silent_mode` or `_routing`. Every other key is a **threshold key**; `X_critical` is the critical-level threshold of `X`.
- **Dimensional key**: a threshold for one label value only, written `metric{label="value"}`; the part before the brace is its base.
- **Profile**: a set of shared settings the platform defines; a tenant applies it with `_profile: <name>`.
- **Root platform file**: a `_`-prefixed file in the root of conf.d (the tenant config directory), such as the `_defaults.yaml` every tenant inherits.

## Background

A misspelt key in a tenant's config, if nobody reports it, fails silently: the tenant thinks the threshold is 70 while the default applies; an alert believed to be off still fires. Key-name rules cannot stop this kind of mistake, because whether a key does anything depends on how the readers read it: a dimensional key depends on whether its labels are declared, and one reserved key may be read in a tenant file but not in a profile. With separate rules in each place, strict ones block valid keys and loose ones let misspellings through, and every change to a reader has to be remembered in the other copies.

## Decision

1. **Verdicts are based on measurement.** What the exporter reads is seen from the values it actually serves; what the other readers read is taken from the registry's declarations (§1).
2. **Reserved keys have one registry.** Who reads each `_`-prefixed key, and in which layers it may be written, is one JSON file; each language's constants and the schemas are generated from it, and a test checks it against the readers' actual output (§2, §3).
3. **The verdict is computed once.** `da-guard key-verdict` computes it; CI, the route generator and tenant-api read the same result, and none judges key names itself (§4–§7, §11).
4. **`disable` switches off a whole family, and one that switches off nothing is reported.** Users also have `explain-keys` to check and test for themselves (§8, §9).

### Example

The root `_defaults.yaml` declares `mysql_connection_usage_percent: 80`, `mysql_slave_lag: 30` and `redis_memory: 70` under `defaults:`, and a tenant file writes:

```yaml {.confd .expect-invalid}
# db-a.yaml
tenants:
  db-a:
    mysql_conections: "70"
    mysql_slave_lagg: disable
    _routng: disable
    redis_memory: disable
    redis_memory_critical: "90"
    _namespaces: [prod-ns]
```

The verdict of `da-guard key-verdict --config-dir conf.d`:

| Key | Verdict | Level and reason | Meaning |
|---|---|---|---|
| `mysql_conections` | `unread` | error, `no_row` | misspelt; the default 80 is what applies |
| `mysql_slave_lagg` | `unread` | warning, `disable_noop` | misspelt; `mysql_slave_lag` is still served as 30 |
| `_routng` | `unread` | error, `unregistered` | the registry has no such `_` key |
| `redis_memory` | `read` | — | the `disable` has an effect |
| `redis_memory_critical` | `read` | warning, `base_disabled` | switched off with `redis_memory`, not served |
| `_namespaces` | `unread` | error, `retired` | retired; the attached hint says to delete it |

A test pins this tree's full output byte for byte: `components/threshold-exporter/app/cmd/da-guard/testdata/key_verdict/adr-example.json`.

### 1. Verdicts are based on measurement

| Reader | How we know it reads the key |
|---|---|
| Exporter | The exporter's own code computes the values it serves: a key that is served, or that changes a served value (including a `disable` that stops a row), is read |
| Route generator, custom-alert compiler, tenant log projection | The registry declares that it reads the key in this layer; the probe of §3 checks the declaration against its actual output |
| Policy-as-Code | `_policies`, as the registry declares, plus any key a rule names as `target` |

**The whole day is judged, not one instant.** Each tenant's day (UTC) is cut where its own schedules change, each part is measured, and the parts are joined: a key some reader reads in any part is `read`; only one no reader reads all day is `unread`. Only whether an `expires:` has passed depends on when the check runs (`--at`, now by default); the time of day it runs at changes nothing. Looking at one instant would never report an error in a window that does not hold that instant.

- When the parts give different reasons for not being read, the one closest to being read is taken. `disabled` comes last, so a key is "unread only because of its `disable`" only when every part is unread for that reason.
- When `/metrics` cannot be gathered in some part (two keys give one series), that part is judged on the rows made before gathering, and both keys count as read; the collision itself is reported separately, as `series_collision` (§10).
- **The verdict does not judge threshold values.** The exporter refuses `abc` or `NaN` after reading it, so the key is `read`; the main check's `value_not_served` judges the value.
- Values follow the same principle: a value the exporter reads is judged by the exporter's own parser, a value the generator reads by the generator, and no second copy of the rules is written.

### 2. The reserved-key registry

`components/threshold-exporter/app/pkg/config/reserved_keys.json` is the only list of top-level `_` keys. For each key it records:

- Which reader reads it in which layer. There are five layers: the tenant file, `tenants:` in a root platform file, a profile, `defaults:` in a subdirectory's `_defaults.yaml`, and the top level of a root platform file. `_severity_dedup`, for example, is read only in the first two; in a profile it is `unread`.
- The value's shape (scalar, mapping, list) and which reading function judges the value (`check`).
- Whether a tenant-api batch operation may remove it. The keys that decide a tenant's scope (`_metadata`, and `_profile`, which can bring in a `_metadata`) cannot be removed; a retired key always can, or it would block the tenant's other writes with no batch able to take it out.
- Retired keys are listed separately, each with a hint for the user.

The Python and Go constants and the `_` keys of two JSON schemas are generated from it, and CI regenerates and compares them. No program reads this JSON at run time. The steps to add or retire a key are in the [schemas README](../schemas/README.md).

**A `_` key the registry does not list has no reader, and no `_` key ever produces a threshold row**, even when the root `defaults:` writes it: with `_myth: 5` at the root and `_myth: "7"` in the tenant, nothing is served and the verdict is `unread` (`unregistered`).

The registry does not record sub-keys or the words a value accepts; the program that reads them decides: the route generator for the sub-keys of `_routing`, Go's `TenantMetadata` for the fields of `_metadata`, and the recipe contract file for the fields of `_custom_alerts` ([ADR-105](./105-custom-alert-engine.en.md) §9).

**Value checks stay in Go and are not part of the verdict.** The verdict answers only "does anyone read it". When a key is `read` but its value is wrong — a `_profile` naming no profile, an `expires:` that is not an RFC 3339 time, an `expires:` on a key with no value to fall back to, a malformed `version` label — `ValidateTenantKeys` in the exporter's package judges it, and tenant-api refuses the write on that.

### 3. Keeping the registry and the code from drifting

`tests/shared/test_reserved_key_probes.py` is a black-box probe: for every key and every layer it writes a minimal config, runs the readers and compares their output.

- Where the registry says a reader reads the key, the output must change: this catches "registered, but the code does not read it".
- Where the registry does not say so, the output must not change: this catches "the code reads it, the registry does not say so". A missing layer would make the verdict call a key unread that someone reads.
- It compares output only, so a reader that loads its input differently needs no change here. Policy-as-Code reads whatever keys a deployment's rules name, which the registry cannot list, so for it the probe checks only that it reads no key on its own.

### 4. Verdicts and levels

For every key of every tenant the verdict gives its source (layer and file), which readers read it, and `read` or `unread`.

**`unread` is always an error, whether it is written in a tenant file, a profile, a subdirectory's `_defaults.yaml`, the root `defaults:` or a root platform file's `tenants:`.** Two exceptions:

- Unread only because its `disable` switches off nothing: warning (`disable_noop`). It makes no wrong value take effect, and may be a deliberate precaution.
- `_state_<filter>` naming a filter the platform does not declare: notice (§7).

The reason code names the defect: `no_row` (no row, usually a misspelling), `unregistered`, `retired` (with what to do instead; also a threshold key listed under `retired_keys:` in the threshold registry, even while the exporter still serves a value for it), `dimension_undeclared` (§11), and so on. Whether a gate blocks is decided once, in the verdict: a finding carries `blocks`, true when its level is error. One misspelling in a platform file is reported once, listing the tenants it affects. Run `da-guard key-verdict -h` for the full fields and exit codes.

**A key in a profile is reported on the profile's file.** A `_` key is judged directly by the registry's profile layer, whether or not a tenant binds the profile. A threshold key is measured through the tenants that bind it; a threshold key in a profile no tenant binds is **not judged**, and each such key gets a `profile_not_judged` notice, keeping "not judged" apart from "judged and fine". For example, with `redis_evicted_keys` not declared at the root, written by the profile `gold` and `gold` bound by tenant `t1`, there is one error on the profile's file, listing `t1`; a misspelt `redis_evictd` in the profile `silver`, which no tenant binds, gives `profile_not_judged`.

### 5. Where the computation lives

`da-guard key-verdict` computes it. validate-config, the generator's `--validate`, `explain-keys` and tenant-api's generator container ([ADR-203](./203-conf-d-is-parsed-once.en.md) §3) all read its output and judge nothing themselves. A rule Policy-as-Code refuses never runs, so these callers check the rules first and do not judge a tree whose rules are refused; `da-guard write` skips this step, so an invalid rule still makes the key it names count as read.

**Writes through tenant-api**:

- After the generator passes a write, the container goes on to the verdict within the same judgement: one shared deadline, and no yielding to a waiting write. It judges only the tenants the written files declare before or after the write (`--tenant`), still reading the platform files whole.
- A finding in a written file, about a tenant the write is for, with `blocks` true refuses the write (400); a key no reader reads that the file already held counts too (values follow §12 instead). Every blocking finding is returned, never truncated; the rest go into the response's `warnings`, shown according to which tenants the caller may see.
- **A verdict that does not complete refuses the write; there is no degraded path.** Running out of time can be retried; running out of memory, or da-guard being unable to judge the tree, cannot; da-guard failing to run means the container is unavailable (503). Accepting the write would let a misspelt key into the repo; falling back to another key-name check would keep a second judgement for good.
- A write to a defaults file, or to a root platform file with `profiles:`, is not judged and likewise counts as not completed: such a file affects tenants it does not name, which only the whole-tree verdict sees.
- The preview (`POST /tenants/{id}/validate`, direct mode) goes through the same judgement, but only one at a time and without queueing, so that it does not push writes out of the queue.

What each response code means and what to do about it is in [Tenant API: when you get an error](../api/tenant-api-hardening.en.md#when-you-get-an-error); the container's status, metrics and supported scale are in [generator-service](../cli-reference.en.md#generator-service).

Key names can be judged without the generator, but some values only the generator can judge (for example whether the profile `_routing_profile` names exists). When a tree has such content, da-guard run on its own returns exit code 4 (not judged); see [ADR-203](./203-conf-d-is-parsed-once.en.md) §9.

### 6. Platform-side problems are not charged to tenants

The level only describes the defect; whether a write is blocked depends on which file the finding is on.

| Gate | What it blocks |
|---|---|
| tenant-api | An `unread` error in a written file about a tenant the write is for, including one already there. An error on a platform file or a profile does not block a tenant's own write, except `series_collision` (§12) |
| `da-guard write` (how tools change conf.d) | Only an error this write makes **new** in a file it writes; for `series_collision`, only whether the tenant's collision is **new**, in whichever file |
| Whole-tree CI (validate-config, the generator's `--validate`) | Any error, or no verdict given |

The difference between the two write gates is deliberate: tenant-api changes the tenant's own file, which should be fixed first; `da-guard write` often changes several platform files at once, and blocking on existing errors would stop unrelated changes. "New" is compared by tenant and key when the key is in the tenant's own entry, so moving a tenant to another file makes nothing new; otherwise by file and key, so unbinding a profile makes nothing new.

### 7. A tree with no root platform file

There is no "cannot tell" result; every key is `read` or `unread`:

- **No root platform file at all** (for example, only one team's directory is checked out): judged as usual. The platform's thresholds are built into the readers ([ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md) §11), so a key in the built-in table is `read`, and one that is neither in the table nor declared in any layer is `unread`. A root file may declare the latter, so to verify, check the assembled whole tree.
- **The root `_defaults.yaml` exists but cannot be read** (a syntax error): the built-in layer is withdrawn, and even a tenant's `pg_connections: "70"` is `unread`; the verdict is still printed, and exit code 3 names the file.
- **A tree the exporter refuses whole** (one tenant declared in two files): no verdict, exit code 2.

The verdict does not tell "the tenant misspelt it" from "the platform forgot to declare it"; both get the same reason. The exception is `_state_<filter>` naming an undeclared filter: what is missing is always the platform's declaration, so it is a notice on the platform file.

### 8. What `disable` turns off, and whether it has an effect

**Writing `disable` on a threshold key switches off a whole family**: `X`, `X_critical` and the dimensional keys `X{…}`, whichever layer the others are written in. One written in a schedule window switches them off only for that time; once it passes its `expires:` and the default returns, so does the family. A `disable` in the root `defaults:` follows stricter rules; see [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md) §11.

| Wanted | Write |
|---|---|
| No alert at all | `X: disable` |
| Critical only | `X: "90:critical"`, and delete `X_critical`; the two together give one series twice and the whole `/metrics` fails |
| No critical only | `X_critical: disable` |

A key switched off with its family counts as read, because the exporter reads it before deciding not to serve it. When it is written in the tenant's own file, a `disable_cascade` warning tells the author that line has no effect; an inherited one is not reported, since switching it off is exactly what the `disable` is for.

**Whether it has an effect is judged by recomputing**: take this `disable` away, compute the whole day again with the exporter's code, and compare the rows served. No difference is `noop`; a difference is `effective`. The usual noop is a misspelt key. The number of recomputation rounds is the most `disable`s any one tenant has, regardless of how many tenants there are; the write check recomputes only the written tenants. Whole-tree checks report every noop; one this change **newly introduces** also appears in config-diff's PR comment ([ADR-204](./204-config-diff-compares-rendered-output.en.md)), which is where a reviewer actually looks.

### 9. Letting users check for themselves

The tools can tell whether anyone reads a key, not whether its value is what you want. For each tenant, `da-tools explain-keys` lists every key's source, readers, verdict, the effect of its `disable`, and the value as written; `--assert <file>` compares the output with an expected result and returns non-zero on any difference, so it can go into your own CI. This is the same use as `amtool config routes test` and `promtool test rules`. The result does not change with the time of day. Usage is in [explain-keys](../cli-reference.en.md#explain-keys).

### 10. Other cases handled at the same time

| Case | Kind | Level |
|---|---|---|
| A reserved key's value its reader cannot read (`_silent_mode: purple`, an unknown field in `_metadata`, a `_profile` naming no profile) | `value_unread` | error in a tenant file; notice in a platform file's `tenants:` or a profile |
| An unreadable `_expected_exporters`, or a `_metadata` still writing the removed `db_type` | `value_unread` | error in every layer: otherwise a whole batch of tenants would silently lose the "exporter is missing" alert |
| A reserved key written as a schedule: its readers read only `default`, and the windows and expiry do nothing (exception: `_routing_profile` takes only a string, and the route generator refuses the whole tree when it is a schedule) | `schedule_unread` | as in the first row |
| An entry of a threshold's schedule that is served at no minute of the day | `dead_entry` | error |
| Two keys of one tenant give one series (`container_cpu: "90:critical"` beside `container_cpu_critical`), in any part of the day | `series_collision` | error in every layer: the exporter's `/metrics` answers 500 for every tenant |
| A reserved key in a subdirectory's `_defaults.yaml` that the exporter does not read from there | `unread` (`subtree_default_reserved_key`) | error |
| Served, but compared by no shipped alert rule | validate-config's `no_alert` row | advice only, never blocks: your own rules may read it |

**A value is judged in the file and layer that writes it, not after merging.** Judged after merging, one misspelling in a profile would be charged to every tenant that uses it and block their unrelated writes, while they cannot fix it. For example, when the profile `gold` (written in the root `_defaults.yaml`) has `_silent_mode: purple` and tenants `ta` and `tb` use it, the result is a single notice on `_defaults.yaml`, listing `ta` and `tb`. The reason text carries nothing the author wrote. The details of each row are in [validate-config](../cli-reference.en.md#validate-config).

### 11. What each reader does

**"Does anyone read it" is judged by the shared verdict only**; nothing else judges it any more:

- `GET /tenants/{id}` does not report whether anyone reads a key: judging on the spot would take a place in the generator's queue, and a caller with read access only could trigger it. Use `explain-keys` or CI to see it; on a write, the verdict blocks.
- When loading, the exporter logs one line with the keys it does not read itself (`config keys no row of this exporter reads`), with no level. A deployment that runs no CI still gets this signal.
- The generator, validate-config and tenant-api have no key-name rules of their own. The JSON schemas and the portal's Config Lint point out `_` keys they do not know, from the same list generated from the registry. The checks on the `version` label and on old spellings are made once, in Go, and passed to the CI tools as `key_checks` to print.

**A dimensional key is served only when every label it serves is declared for its base under `dimensions:` in the root `_defaults.yaml`**, whichever layer it is written in. Most shipped rule packs combine thresholds with `max by(tenant)`, so a label they do not keep is merged into the one tenant-wide threshold and does not take effect per dimension; hence the platform declares which labels a rule really reads. The shipped declaration is generated from the threshold registry; when your own rules read by another label, add it yourself.

```yaml
# With dimensions: {container_cpu: [version]} in the root _defaults.yaml, a tenant file writes:
tenants:
  t-a:
    container_cpu{version="v2"}: "60"            # served
    container_cpu{version="v4"}: "90:critical"   # served, severity=critical
    container_cpu{pod="a"}: "70"                 # not served: dimension_undeclared
    container_cpu{version=~"v3.*"}: "95"         # not served: a regex serves the label version_re, not declared
    container_cpu_critical{version="v3"}: "90"   # not served: _critical names a level and cannot be a base
```

### 12. Bad values already on disk

When the write check gains a new rule about values, files may already hold values that break it; blocking on them would make every other change by that tenant fail. So **a bad value this write leaves unchanged is only a notice; one it adds or changes is blocked**. This is the same approach as Kubernetes' CRD validation ratcheting (KEP-4008: on an update, new rules apply only to the fields it changes).

- **For reserved values and thresholds, "unchanged" compares what the reader parses, not the text**: a difference in quoting, key order or comments, or in letter case the reader ignores, is no change. Schedules on reserved keys, dead entries and invalid windows are compared as written: moving the window, or changing the letter case of a value, is a change.
- It applies to reserved values and thresholds their reader cannot read, schedules on reserved keys, and dead entries. It does not apply to a `_profile` naming no profile, a malformed `expires:`, or a `NaN` or infinite threshold: a PUT is refused even when the file already held it.
- With nothing to compare against (a new file, or an old one that cannot be read), everything is blocked. When a file has several tenants, the rule applies to each.
- In tenant-api the write check blocks these by this rule; the verdict cannot tell whether a value was changed, so the `value_unread`, `schedule_unread` and `dead_entry` it reports are advice there. `series_collision` is outside this rule: a write for that tenant is refused even when the colliding keys were already in the file, or both come from a profile, because every tenant's alerts have stopped or would stop after the write; a write that leaves the tenant with no colliding keys passes. Whole-tree CI blocks as the verdict says, old or new.

For example, the exporter does not know `_silent_mode: purple` and silences nothing. When the file does not have it, a PUT that writes it gets 400; when the file already has it, a PUT or batch patch that changes only other keys is written, with a notice; changing it to `orange` gets 400 again.

The generator's findings are not relaxed: some of what it blocks would leave the whole conf.d unable to produce a config, while a bad `_silent_mode` merely silences nothing and alerts still go out.

## Consequences and known limitations

- **When the verdict is broken, tenant-api accepts no writes.** The generator container is required for every write anyway; the verdict adds work, not a new dependency. The work grows with the number of tenants and schedules.
- **A wrong key in a profile no tenant binds can reach production.** Once a tenant binds it, only whole-tree CI stops it; the write that binds it changes only the tenant file and is not blocked.
- **When a platform file change leaves an existing key unread, the write gates do not stop it.** If the root file drops a declaration, for example, the error is on the file that writes the key, not on the root file that changed. Whole-tree CI reports it.
- **Nobody judges a tree that reached the exporter's ConfigMap without CI.** Nothing in the cluster checks it on a schedule: the configuration shards never change once created, so judging the same ones again gives the same answer; the one thing that changes with time is `expires:`, and `validate-config` already judges the state after each one in CI (the nearest 100 instants; past those it says from when nothing was judged). An emergency change that skips CI has to run `validate-config` by hand first, and the PR opened afterwards judges it again. A tenant-api direct write stays in its own pod, where nobody judges it either.
- **A misspelt key written as `disable` is accepted on a write**, with a warning only (§4).
- **With the family switched off together, there is no way to write "all off, but alert on one dimension"**: `X: disable` switches off `X{db="a"}: 5` too. For that effect, set `X` to a value that never fires.
- **A key under the platform's `tenants:` that the tenant file overrides with the same key is not reported separately**: the verdict judges only the tenant's copy.
- **The schema is narrower than the reader.** The exporter reads `_silent_mode` in any letter case and takes an unquoted `false`, which the schema's enum cannot express. A value the editor flags is not necessarily wrong; the reader decides.
- **A bad value tenant-api lets through stays** until someone changes that key (§12).

## Alternatives considered

- **Keep a table of "which keys the generator reads" in the judging tool**: the table and the program it describes live in different places, and tests that check only the keys on the table never notice the program reading one more. The registry is one declaration shared by all readers, and the probe compares both ways (§3).
- **Have each reader report at run time which keys it read**: Python data loses track once copied, and Go map reads cannot be intercepted, so every parsing stage would need instrumenting. The black-box probe is used instead.
- **Make the JSON schema the registry**: the Go side has no JSON Schema library, so it would need a new dependency or a hand-written copy; and the schema is the side pinned by the code, so letting it drive the code would reverse the direction.
- **Judge a profile nobody binds by simulating a tenant**: the simulation differs from real loading in several places (aliases, merging across files, policy) and would first have to be proved equivalent. Helm also validates only the templates it renders, checking on use.
- **Give platform-side unread keys only a notice**: a wrong profile would never turn any gate red. Not blocking unrelated tenants is already ensured by the file scope (§6) and does not need a lower level.
- **Do not switch off family keys the tenant wrote itself, only inherited ones**: when computing thresholds the exporter cannot tell which layer a family key came from; telling them apart needs a source recorded per key, which slows loading. kube-prometheus-stack's `defaultRules.disabled.<alert name>` also switches a whole alert off together.
- **Judge by rule, not recomputation, whether a `disable` has an effect**: the exporter reads `disable` in five places, and a separate rule would drift from them.

## Implementation

- Registry and dimension declaration: `reserved_keys.json`, `reserved_values.go` and `dimensions.go` in `components/threshold-exporter/app/pkg/config/`; `scripts/tools/dx/sync_schema.py` generates the constants.
- Verdict: `pkg/keyverdict` in the same app (what blocks, and what counts as new, is in `blocks.go`); `cmd/da-guard/key_verdict.go` reads the tree and prints it, `key_verdict_day.go` judges the whole day in parts, and `served_disable.go` recomputes a `disable`. Python reads it through `scripts/tools/_lib_key_verdict.py`.
- Comparing bad values already on disk: `components/tenant-api/internal/gitops/value_ratchet.go`.

## Related

- [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md): inheritance of defaults, and the built-in layer
- [ADR-203](./203-conf-d-is-parsed-once.en.md): only Go parses YAML, only the generator judges routing; the flow of a tenant-api write
- [ADR-204](./204-config-diff-compares-rendered-output.en.md): config-diff compares rendered output
