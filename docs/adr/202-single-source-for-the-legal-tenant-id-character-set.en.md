---
title: "ADR-202: Single Source for the Legal Tenant-ID Character Set"
tags: [adr, config, multi-tenant, dx]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-202: Single Source for the Legal Tenant-ID Character Set

> **Language / 語言：** **English (Current)** | [中文](./202-single-source-for-the-legal-tenant-id-character-set.md)

## Status

**Accepted** (2026-10-03)

## Decision in brief

What counts as a valid tenant id has one rule: the DNS-1123 label (the format Kubernetes commonly uses for object names), written once in the tenant-config schema; every language reads it or a copy generated from it. On an invalid id the route generator fails and outputs no configuration; the exporter loads the tenant as usual and only logs a WARN; tenant-api refuses to write it, and still reads an existing one unless the id contains `..` or a path separator.

## Background

Before this decision the repository had four tenant-id rules that disagreed: some accepted uppercase letters and underscores, some had no length limit; other tools checked almost nothing. One tool would accept an id that another refused.

Why DNS-1123:

- **The id ends up in Kubernetes object names and labels.** Object names accept only lowercase letters, digits, `-` and `.`; under a rule that accepts uppercase letters or underscores, an id valid in a config file is invalid in a K8s object.
- **It only tightens**: an id that meets this rule was valid under every one of the earlier rules, and the format matches Kubernetes namespace naming.

## Decision

1. **The rule is a DNS-1123 label**: lowercase letters, digits and `-`, 1–63 characters, starting and ending with a letter or digit.
2. **The rule is written once**, as `definitions.tenantId` in the tenant-config schema. Python reads it at run time; Go and the portal read JSON copies generated from it.
3. **The route generator exits non-zero on an invalid id in every mode, and outputs no configuration.**
4. **The exporter loads the tenant as usual and only logs a WARN.**

### Example: one invalid id

```yaml {.confd .expect-invalid}
# conf.d/Team_A.yaml
tenants:
  Team_A:
    mysql_connection_usage_percent: "70"
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/a"
```

The output of `generate_alertmanager_routes.py --config-dir conf.d --output-alertmanager --dry-run` (exit code 1; `--validate` gives the same):

```text
Config files: 1 read, 0 skipped
FAIL: 1 invalid tenant id(s) — nothing was generated, written or applied; rename the tenant(s):
  Team_A.yaml: tenant id 'Team_A' is not a valid tenant id (Tenant id (ADR-202): a DNS-1123 label — 1-63 characters of lowercase letters, digits and '-', starting and ending with a letter or digit.) — no route, receiver or inhibit rule is rendered for it
```

The sentence in parentheses is the schema's `definitions.tenantId.description`; the error messages of the generator, da-guard and tenant-api all quote it instead of describing the rule themselves. Renamed to `team-a`, the tenant gets its configuration.

## The decisions in detail

### 1. The rule is a DNS-1123 label

```text
^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$
```

- An id with uppercase letters, underscores or more than 63 characters must be renamed.
- An all-digit id (for example `123`) is valid.
- The 63-character limit does not subtract a prefix: the id itself is used in file names, ConfigMap keys and label values.

### 2. The rule is written once, in the tenant-config schema

- **The rule**: `definitions.tenantId` in `docs/schemas/tenant-config.schema.json`. `properties.tenants` references it through `propertyNames`, so the schema check checks every tenant key. There is no separate `maxLength`: the pattern already bounds the length, and writing it twice would only give two errors for one violation.
- **Python**: `_lib_validation.is_valid_tenant_id` reads this pattern at run time, and every tool calls it instead of writing its own regex. If the schema cannot be read, it raises an error rather than taking the id as valid.
- **Go and the portal**: a Go binary cannot read the repository's `docs/` at run time, so it reads a generated copy. `scripts/tools/dx/gen_tenant_id_json.py` extracts the rule from the schema and writes one copy for Go (`components/threshold-exporter/app/pkg/tenantid/tenant_id.json`, read by `tenantid.Valid`) and one for the portal (`_common/data/tenant-id.json`, read by `isValidTenantId`). The pre-commit hook `tenant-id-json-check` requires both copies to equal a fresh regeneration.
- **Where the portal uses it**: Config Lint judges every tenant key of the pasted configuration (an invalid one is reported as `invalid-tenant-id`); Alert Builder and Routing Trace judge the value of the `tenant` label; pages that ask the user for a tenant id (the CI/CD Setup Wizard, for example) judge that input.
- **The pattern may only use what three languages read alike**: the character classes, `{m,n}`, `^` and `$` on which ECMA-262, Python `re` and Go RE2 agree; no lookaround, backreferences or Unicode classes. Matching is always a full match; Python uses `re.fullmatch` because its `$` lets a trailing newline through.

### 3. The generator exits non-zero in every mode

On an invalid id the generator exits 1 and outputs no configuration, whether run with `--output-alertmanager`, `--output-configmap`, `--apply` or `--validate`, and with or without `--dry-run` or `--strict`.

For some problems the generator only logs a WARN, skips the item and still succeeds. That would not do here: skipping a tenant loses alerts. They fall to the root route's receiver, and the root receiver the repository ships by default is connected to no channel, so they are silently dropped.

**Writes in tenant-api** use the same rule: the enforcement point is `gitops.guardTenantID`, and `confd.ValidateWritableTenantID` returns an early 400 in the handler layer. **Reads** use the looser `confd.ValidateTenantID`: the id must be a plain file name with no path separator or `..`, and must not name a reserved control file such as `_defaults`. An existing tenant with an invalid id can therefore still be read, but not written. tenant-api has no endpoint to delete or rename a tenant — renames happen in git — so the rule never blocks a rename.

Group members, by action:

| Action | Which rule | Result |
|---|---|---|
| Add a member | write rule | an id such as `Team_A` is refused |
| Read the stored members | read rule | only a member the read rule also refuses (for example `../x`, `_defaults`) and duplicates are dropped; `Team_A` stays a member, and deleting the group still requires write on it |
| Remove one member | read rule | someone with write on that tenant can remove `Team_A`; it cannot be added back afterwards |

### 4. The exporter loads the tenant and logs a WARN

The exporter does not refuse a tenant with an invalid id; each time it loads a new configuration it logs one WARN per invalid id, quoting the rule's `description`. It emits no metric for this and there is no alert. Enforcement sits in CI and on the write side; one invalid id does not make that tenant's threshold metrics disappear.

## Consequences and known limitations

- **A deployment using uppercase or underscore ids turns red in CI and deployment once it takes this rule.** As long as one id is invalid, routing updates for every tenant are blocked until it is renamed. Meanwhile the live Alertmanager configuration stays as it was and alerts follow it; tenant-api refuses writes to that tenant; the exporter keeps emitting metrics. `da-tools validate-config` lists every invalid id.
- **The cost of a rename**: the metric's `tenant` label value changes and history is not continuous; Alertmanager silences and inhibit rules you wrote yourself must follow.
- **The schema check lets a key with a trailing newline through.** JSON Schema's `pattern` has search semantics, and Python's `$` accepts a trailing `\n`; an editor (ECMAScript's `$`) refuses it. The generator, da-guard and tenant-api's writes all refuse such a key, so the difference is accepted; `tests/shared/test_routing_policy_parity.py` pins it.
- **The da-tools image must carry the schema file**; without it the Python side cannot judge and raises an error. `SHIPS_WITH` in `_lib_validation.py` declares that it ships together.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Keep the looser `^[A-Za-z0-9_-]+$` and add a length limit | Does not fit K8s object names; a second DNS-1123 rule would still be needed |
| Two tiers: the looser rule normally, DNS-1123 required when going into K8s | One id valid in one mode and invalid in another; two tiers to maintain |
| A still looser rule (for example Mimir/Loki's `!-_.*'()`, length 150) | Also does not fit K8s object names; `.` and `*` would appear in receiver names, file names and URLs |
| Staged rollout: WARN first, block in the next minor version | The tools would keep disagreeing during the transition; blocking at once makes the rule the same for every reader from day one |
| Block, but fail only under `--validate` | A deployment path without `--validate` would silently drop that tenant's alerts |
| One copy per language, compared by tests | More than one copy of the rule text; the portal would need another copy and another comparison |
| The exporter skips tenants with invalid ids and adds a counter and an alert | A new mechanism; that tenant's metrics would disappear |
| The exporter refuses the whole file | The other tenants in the same file would be dropped too |

## Related

- [#2655](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2655) — discussion of this decision
- `scripts/tools/dx/gen_recipe_contract.py` — the same precedent: a generated copy read by Go and the portal, with a drift guard
