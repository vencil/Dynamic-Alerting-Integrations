---
title: "ADR-200: conf.d/ Directory Hierarchy + Mixed Mode + Migration Strategy"
tags: [adr, conf.d, directory-scanner, hierarchy, migration]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-200: conf.d/ Directory Hierarchy + Mixed Mode + Migration Strategy

> **Language / 語言：** **English (Current)** | [中文](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)

## Status

**Accepted** (2026-04-19)

## Decision in brief

**`conf.d/` accepts both a flat and a hierarchical layout, and does not force a migration.** Tenant files can all sit at the root (flat) or in subdirectories of any depth, and the two can be mixed in one tree.

## Background

A flat layout puts every tenant YAML in one `conf.d/`. Past two hundred tenants:

1. **Hard to find**: finding the tenants of a domain or region takes grep.
2. **Blast radius not visible**: how many tenants a defaults change affects cannot be read from the directory structure, which makes PR review and CI judgment hard.
3. **Repeated metadata**: every tenant fills in `_metadata.domain/region/environment` (the tenant-file fields that say where a tenant belongs) by hand, saying what the directory structure already says.

A hierarchical layout solves the first two: the directory is the scope, and a `_defaults.yaml` affects only the tenants under it. The third is not solved by the hierarchy; see the first item of "Consequences and known limitations".

## Decision

Both layouts mixed in one tree:

```
conf.d/
├── legacy-tenant-a.yaml          ← flat (backward compatible)
├── _defaults.yaml                ← global defaults (optional)
├── finance/                      ← domain level
│   ├── _defaults.yaml            ← domain-level defaults
│   └── us-east/                  ← region level
│       └── prod/                 ← environment level
│           ├── _defaults.yaml
│           └── fin-db-001.yaml
└── logistics/
    └── ap-northeast/
        └── prod/
            └── log-db-001.yaml
```

1. **Any depth; the naming is a recommendation.** Three levels, `{domain}/{region}/{env}/`, are recommended so the layout lines up with the `_metadata` fields, but every depth is scanned. `_defaults.yaml` inheritance has no depth limit either: from the root to the tenant's directory, every level's `_defaults.yaml` joins the inheritance chain (semantics in [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md)).
2. **Which files count.** The scan walks the whole tree and skips hidden directories. A file is read only if its lower-cased name ends in `.yaml` / `.yml`; a name starting with `_` is a platform file (`_defaults.yaml` and the like), not a tenant config.
3. **The threshold plane and the routing plane follow the same hierarchy.** The metrics threshold-exporter emits, tenant-api's `/effective` (one tenant's merged config), and the Alertmanager routes the route generator produces all read the same tree. Routing settings are inherited level by level along the directory chain; the semantics are in [ADR-201 §9](201-conf-d-defaults-are-inherited-level-by-level.en.md#9-routing-settings-are-inherited-level-by-level-along-directories). With the whole tree read, a config file in a subdirectory is not an error in itself. What is refused: `_routing_enforced` in a file below the root (exit code 2; it is read only at the root), one tenant id declared in several files (exit code 1), and the other errors ADR-201 §9 lists.
4. **Migration is optional.** `migrate-conf-d` plans the moves from each tenant's `_metadata.domain/region/environment`. By default it only lists the plan (`--dry-run`); `--apply` moves the files. A file without `_metadata` is left where it is and listed for a person to decide.

How this tree reaches Kubernetes (split into several ConfigMaps, subdirectories carried by path-encoded keys, decoded back into a directory tree when the exporter loads) is decided in [ADR-207](207-configuration-split-into-immutable-configmaps.en.md). The rules here are the same whether the exporter reads a directory directly or the tree it decoded.

### Example: planning a migration

The input is a flat `conf.d/` with one tenant that has `_metadata` and one that does not:

```yaml
# fin-db-001.yaml
tenants:
  fin-db-001:
    _metadata:
      domain: finance
      region: us-east
      environment: prod
    mysql_connection_usage_percent: "70"
```

```yaml
# legacy-db.yaml
tenants:
  legacy-db:
    mysql_connection_usage_percent: "75"
```

The output of `python3 scripts/tools/dx/migrate_conf_d.py --conf-d conf.d --dry-run` (it needs da-guard, `$DA_GUARD_BINARY` or a `da-guard` on `$PATH`, and exits 2 without one; exit code 0, nothing moved; the first line, a path, omitted):

```text
   Migratable:        1
   Skip (no metadata): 1
   Skip (nested):      0
   Skip (system):      0
   Skip (unplaceable): 0

📋 Dry-run — `da-guard write --dry-run` accepts these moves:

  fin-db-001.yaml -> finance/us-east/prod/fin-db-001.yaml

Run with --apply to move them. (1 files will be moved)

⚠️  1 file(s) skipped (missing _metadata). Decide manually:
    legacy-db.yaml
```

`--apply` hands the whole plan to da-guard as one batch: if any move does not hold (a destination no reader reads, one that already exists, a tree the move would make worse), no file is moved and the exit code is 2. When the tree is in a git working tree and `git` can be found, every source must be a file git tracks, and after the move the index looks as it would after `git mv`; if the files are moved but the index update fails, the exit code is 2 and the message lists the commands that record the moves (rerunning does not). When `git` cannot be found, the files are moved without checking that they are tracked or updating the index, and the last line says they were not recorded in git. `--dry-run` changes no file, so it can go into a PR check.

## Consequences and known limitations

- **`_metadata` is the one source of domain / region / environment; the directory path supplies no defaults.** Of these, domain and environment feed tenant-api's RBAC scope and can be changed only by an admin restricted on no scope axis ([ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) §7); inferred from the path, anyone able to move a file could change a tenant's authorization scope. And an inferred value would have no reader: tenant-api, the exporter and the route generator all read `_metadata` only, never the path as metadata. So after moving to a hierarchy, `_metadata` is still filled in by hand; `migrate-conf-d` decides a file's directory from its `_metadata`, the same direction. `check_path_metadata_consistency.py --ci` refuses (exit code 1) a first directory segment that contradicts `domain`, or a segment that is a known environment name and contradicts `environment`, so the layout cannot mislead a reader.
- **Metrics carry no path.** Directory depth does not change any metric label; `tenant` is still the one tenant key, and moving a file does not change any series.
- **Routing keys in a `defaults:` block are not read.** The route generator does not apply `_routing*` (`_routing_defaults`, say) written in the `defaults:` block of a `_defaults.yaml` at any level; it names the key (`routing_in_unread_location`) and refuses it under `--validate`. Routing keys go at the top level of that file.

### Support boundary: not every reader recurses

| Reader | Hierarchical `conf.d/` |
|:--|:--|
| the metrics threshold-exporter emits, and tenant-api's `/effective` | ✅ recursive, full inheritance (deployed with the chart, it reads the whole tree decoded from the ConfigMaps, [ADR-207](207-configuration-split-into-immutable-configmaps.en.md) §Decision item 9) |
| `validate_config.py` | ✅ recursive |
| route generator (`generate_alertmanager_routes.py`) | ✅ reads the whole tree's tenants and routing layers |
| da-guard | does not judge routing: routing content in the tree is listed as undetermined (exit code 4) and left to the route generator ([ADR-203](203-conf-d-is-parsed-once.en.md) §9) |
| tenant-api's other endpoints | read the whole tree's tenants, but write only a file at the root that holds one tenant: a write to a tenant declared in a subdirectory answers 409 (`TENANT_GIT_MANAGED`), and it is changed in Git directly ([ADR-301](301-tenant-api-writes-tenant-config-back-to-git.en.md)). They do not read routing layers themselves; a write is judged by the generator over the whole tree ([ADR-203](203-conf-d-is-parsed-once.en.md) §4) |
| `drift-detect` | ✅ recursive; compares by the path relative to the directory, so `a/t.yaml` and `b/t.yaml` are two files |
| `config-history` | ✅ recursive; a snapshot records each file by its path relative to the directory, and keeps its copy at the same path in the snapshot directory |
| other Python tools that read conf.d | recursive, or top level only with the skipped files listed |

"A tool that reads only the top level must say so" is enforced by `tests/shared/test_confd_enumeration_contract.py`: a new tool that reads only the top level of a config directory without listing the files it skips is refused. Membership is derived from the calls the tool actually makes, not from a list. The shared enumeration layer is `scripts/tools/_lib_confd.py`.

## Alternatives considered

- **Force a migration to the hierarchy**: breaks backward compatibility; every existing user would have to reorganize `conf.d/` at once on upgrade, an unnecessary burden for a deployment of a dozen tenants.
- **Support only flat**: does not solve readability and blast radius past two hundred tenants.
- **An external index (database / JSON) instead of the directory structure**: departs from config-as-code and adds deployment components; the platform's principle is that the file system is the one source of the configuration.

## Related

- [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md) — level-by-level defaults and the two hashes
- [ADR-207](207-configuration-split-into-immutable-configmaps.en.md) — how conf.d reaches Kubernetes
- [ADR-402: Tenant Mapping Topologies](402-tenant-mapping-topologies.en.md)
- [ADR-203](203-conf-d-is-parsed-once.en.md) — single parser and effective config
- [Split conf.d into directories](../integration/conf-d-directories.en.md): the steps
- [Benchmark Playbook §Synthetic Fixture Generation](../internal/benchmark-playbook.md#synthetic-fixture-generation-速率對照) — flat vs. hierarchical performance
