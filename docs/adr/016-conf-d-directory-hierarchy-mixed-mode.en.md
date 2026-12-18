---
title: "ADR-016: conf.d/ Directory Hierarchy + Mixed Mode + Migration Strategy"
tags: [adr, conf.d, directory-scanner, hierarchy, migration, v2.7.0]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-016: conf.d/ Directory Hierarchy + Mixed Mode + Migration Strategy

> **Language / 語言：** **English (Current)** | [中文](./016-conf-d-directory-hierarchy-mixed-mode.md)

## Status

✅ **Accepted** (v2.7.0, 2026-04-19). Paired with [ADR-017](017-defaults-yaml-inheritance-dual-hash.en.md) (the inheritance semantics of `_defaults.yaml`).

Revised 2026-09-28: the routing plane follows the same directory hierarchy as the threshold plane instead of reading only the root.

Revised 2026-10-16: the route generator is the routing plane's one reader; da-guard no longer has a routing layer of its own.

Revised 2026-11-22: rewritten to describe current behavior.

Revised 2026-11-24 (owner decision): "the directory path provides `_metadata` defaults" is withdrawn — `_metadata` is the one source, and CI refuses a directory path that contradicts it; the limit that the hierarchy does not hold in a standard deployment is added.

Revised 2026-12-02 (owner decision): the hierarchy can be deployed — the ConfigMap carries the whole tree under path-encoded keys, and the exporter decodes it back into a directory tree when it loads (decision 5).

Revised 2026-12-11: the `--deploy kustomize` base commits conf.d already split into ConfigMaps, and the pipeline re-splits and compares (see the consequences).

Revised 2026-12-12: deployed to Kubernetes with the Helm chart, the configuration is [ADR-042](042-immutable-configmap-shards.en.md)'s immutable shards and a config change is a rolling restart; a mutable directory or ConfigMap you mount yourself still hot-reloads in place (decision 5, the consequences).

Revised 2026-12-17: `drift-detect` compares the whole tree recursively (see the support boundary).

Revised 2026-12-18: `config-history` snapshots the whole tree (see the support boundary).

## Decision

**`conf.d/` accepts both a flat and a hierarchical layout, and does not force a migration.** Tenant files can all sit at the root (flat) or in subdirectories of any depth, and the two can be mixed in one tree.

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

1. **Any depth; the naming is a recommendation.** Three levels, `{domain}/{region}/{env}/`, are recommended so the layout lines up with the `_metadata` fields, but every depth is scanned. `_defaults.yaml` inheritance has no depth limit either: from the root to the tenant's directory, every level's `_defaults.yaml` joins the inheritance chain (semantics in ADR-017).
2. **Which files count.** The scan walks the whole tree and skips hidden directories. A file is read only if its lower-cased name ends in `.yaml` / `.yml`; a name starting with `_` is a platform file (`_defaults.yaml` and the like), not a tenant config, and produces no metric.
3. **The threshold plane and the routing plane follow the same hierarchy.** The metrics threshold-exporter emits, `/effective`, and the Alertmanager routes the route generator produces all read the same tree. Routing settings are inherited level by level along the directory chain; the semantics are in [ADR-017 Decision 9](017-defaults-yaml-inheritance-dual-hash.en.md#9-routing-settings-are-inherited-level-by-level-along-directories). With the whole tree read, a config file in a subdirectory is not an error in itself. What is refused: `_routing_enforced` in a file below the root (rc 2; it is read only at the root), one tenant id declared in several files (rc 1), and the other errors ADR-017 Decision 9 lists.
4. **Migration is optional.** `migrate-conf-d` plans the moves from each tenant's `_metadata.domain/region/environment`. By default it only lists the plan (`--dry-run`); `--apply` moves the files. A file without `_metadata` is left where it is and listed for a person to decide.
5. **At deployment, the ConfigMap carries the whole tree under path-encoded keys, and the exporter decodes it back into a directory tree when it loads.** A ConfigMap key is flat and cannot hold `/`, so the deployment assemblies (`make configmap-assemble`, the kustomize base `da-tools init --deploy kustomize` generates) put a file from a subdirectory under its relative path with `/` written as `..`, and add a marker key `.da-confd-encoding` (content `path-v1`). Kubernetes forbids only a key that is `.` or `..` or starts with `..`; a `..` inside a key is legal. Started with `-config-decode-dir` (chart value `thresholdConfig.pathEncoded`, on by default), the exporter decodes the mount's keys before every scan, writes them into one fixed real directory, and the unchanged directory scan reads that, so inheritance, hot reload and hashes behave exactly as for the tree read directly.
   - **Encoding rules (enforced when assembling; a violation is exit code 1, each one named, nothing written):** every path segment is non-empty, holds only `[-._a-zA-Z0-9]`, holds no `..`, and neither starts nor ends with `.`; the whole key is at most 253 bytes; no two paths of the set collide when case is ignored (file and file, file and directory, two spellings of one directory). Under these rules a `..` in a key can only be a separator, so decoding is splitting on `..` and is unique: `a...b` splits into `a` and `.b`, and `.b` starts with `.` — refused, never guessed.
   - **The marker is the only signal.** Keys are decoded only when the mount carries the marker; a mount without it (a flat ConfigMap, say) is copied as it is, so a flat file named `a..b.yaml` is never read as a directory. The other way round, an exporter started without `-config-decode-dir` refuses a mount carrying the marker by name and keeps its previous config, instead of reading `finance..db.yaml` as a flat tenant file. A flat tree assembles to a ConfigMap with no marker and the same keys as before.
   - **The decode directory and how it is synchronized.** The decode directory must be a real directory (not a symlink): the exporter keeps per-file state by absolute path, so the root cannot move. Its content is synchronized file by file: a file whose bytes changed is written to a hidden temporary in the same directory and renamed over the old one, a file the mount no longer has is removed, an unchanged file is left alone. The exporter's decode and every reload exclude each other (one reload lock), and the watch tick holds that lock from its decode to the end of its own scan; so the reads a reload defers past its scan see the generation that scan saw, and the tick's scan sees only the generation it decoded. The kubelet updates the mount by switching `..data`; the decoder reads the generation `..data` points at, checks afterwards that it did not move, and reads again if it did, so it never mixes keys of two generations. The chart mounts immutable shards, so the mount does not change during a pod's life; a config change switches the shard names and rolls the pods ([ADR-042](042-immutable-configmap-shards.en.md)); an in-place update happens only in a deployment that mounts a mutable ConfigMap or directory of its own.
   - **Python tools do not decode on their own.** A tool that reads the mount (`validate-config`, run by the chart's config-validation CronJob) calls the same Go decoder through `da-guard confd-decode` when it sees the marker; `da-guard parse-tree` refuses a directory carrying the marker by name, so no other tool reads it as a flat tree.

   ```
   $ echo '["_defaults.yaml","finance/_defaults.yaml","finance/us-east/prod/_defaults.yaml",
           "finance/us-east/prod/fin-db-001.yaml","legacy-tenant-a.yaml"]' | da-guard confd-encode
   keys:
     _defaults.yaml                        → _defaults.yaml
     finance/_defaults.yaml                → finance.._defaults.yaml
     finance/us-east/prod/_defaults.yaml   → finance..us-east..prod.._defaults.yaml
     finance/us-east/prod/fin-db-001.yaml  → finance..us-east..prod..fin-db-001.yaml
     legacy-tenant-a.yaml                  → legacy-tenant-a.yaml
   marker: .da-confd-encoding = path-v1

   $ echo '["finance./x.yaml"]' | da-guard confd-encode     # exit code 1
   problems: finance./x.yaml: segment "finance." ends with '.' (it would run into the separator)
   ```

   (The output is JSON; the fields are excerpted here.)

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

## Context

A flat layout puts every tenant YAML in one `conf.d/`. Past two hundred tenants:

1. **Hard to find**: finding the tenants of a domain or region takes grep.
2. **Blast radius not visible**: how many tenants a defaults change affects cannot be read from the directory structure, which makes PR review and CI judgment hard.
3. **Repeated metadata**: every tenant fills in `_metadata.domain/region/environment` by hand, saying what the directory structure already says.

A hierarchical layout solves the first two: the directory is the scope, and a `_defaults.yaml` affects only the tenants under it. The third is not solved by the hierarchy; see the first item of "Consequences and known limits".

## Consequences and known limits

- **`_metadata` is the one source of domain / region / environment; the directory path supplies no defaults.** Of these, domain and environment feed tenant-api's RBAC scope and can be changed only by an admin restricted on no scope axis ([ADR-027](027-tenant-api-caller-identity.en.md) §7); inferred from the path, anyone able to move a file could change a tenant's authorization scope. And an inferred value would have almost no reader: tenant-api reads only the tenant files at the root, and the exporter and the route generator take metadata from `_metadata`, never from the path. So after moving to a hierarchy, `_metadata` is still filled in by hand; `migrate-conf-d` decides a file's directory from its `_metadata`, the same direction. `check_path_metadata_consistency.py --ci` refuses (exit code 1) a first directory segment that contradicts `domain`, or a segment that is a known environment name and contradicts `environment`, so the layout cannot mislead a reader.
- **The chart decodes by default.** `thresholdConfig.pathEncoded` defaults to true: before every scan the exporter copies the mount into an emptyDir (`sizeLimit` worked out from the number of shards, at least 16Mi) — decoding when the marker is there, copying as it is when it is not — so a flat and an encoded ConfigMap both work, and there is no mismatch of "decoding off, encoded ConfigMap received, startup fails". The cost is one more read of the mount per watch tick: for 1000 keys of about 800 bytes with nothing changed, about 10 ms and 4 MB of short-lived allocation (`BenchmarkMaterializeUnchanged`). Turned off, the exporter reads the mount directly as before, and refuses a mount carrying the marker by name, keeping its previous config (at startup, it fails). The output of `make sharded-assemble` is a directory, not a ConfigMap, so it puts a source's subdirectory files at the same relative paths; to deploy it as a ConfigMap, run `make configmap-assemble` on that directory.
- **The shards the kustomize base commits fall behind conf.d, and the pipeline stops it.** The kustomize base `da-tools init --deploy kustomize` generates commits conf.d already split into ConfigMaps (`kustomize/base/rendered/`, [ADR-042](042-immutable-configmap-shards.en.md)), a subdirectory file under its key. Change conf.d without re-splitting and the cluster gets the old configuration. The pipeline init generates re-splits in its validate stage, before apply, and compares the result file by file with what is committed; a difference fails it and prints the command that re-splits. A pre-commit hook re-splits before each commit as well ([GitOps CI integration](../scenarios/gitops-ci-integration.en.md) §3.1). The re-split is `da-guard confd-split` from the da-tools image, with no kubectl. The cost is that every content change of conf.d commits the output with it: tenant-api does not re-split when it writes conf.d, so after it writes to such a repo the pipeline blocks until someone re-splits and commits.
- **A decode that fails part-way leaves some new files in the decode directory.** When the disk refuses a write or a rename, the decode returns the error and the files it already replaced stay. Nothing reads the directory in that state: the tick returns before its scan and does not retry the merged hashes it could not read, a reload returns before its scan, and the served config is in memory. The next decode that succeeds rewrites the files that differ.
- **The size limit is per file, not per tree.** The assembly splits a tree into several immutable ConfigMaps ([ADR-042](042-immutable-configmap-shards.en.md)), each at most 512 KiB, and refuses a single file over 512 KiB by name. They are applied with `kubectl apply --server-side`, which avoids the client-side 256 KiB annotation limit. Encoding only makes keys longer; the values are the same.
- **Metrics carry no path.** Directory depth does not change any metric label; `tenant` is still the one tenant key, and moving a file does not change any series.
- **Routing keys in a subdirectory `_defaults.yaml` are not read.** `_routing*` written in the `defaults:` block of a subdirectory `_defaults.yaml` is consumed by nothing; the route generator names it (`routing_in_unread_location`) and refuses it under `--validate`.

### Support boundary: not every reader recurses

| Reader | Hierarchical `conf.d/` |
|:--|:--|
| threshold-exporter (emitted metrics and `/effective`) | ✅ recursive, full inheritance (deployed, it reads the whole tree decoded from the ConfigMap, see decision 5) |
| `validate_config.py` | ✅ recursive |
| route generator (`generate_alertmanager_routes.py`) | ✅ reads the whole tree's tenants and routing layers |
| da-guard | does not judge routing: routing content in the tree is listed as undetermined (exit code 4) and left to the route generator ([ADR-036](036-single-parser-effective-config.en.md) §9) |
| tenant-api | serves only the tenant files at the root and does not read routing layers itself; a write is judged by the generator over the whole tree ([ADR-036](036-single-parser-effective-config.en.md) §4) |
| `drift-detect` | ✅ recursive; compares by the path relative to the directory, so `a/t.yaml` and `b/t.yaml` are two files |
| `config-history` | ✅ recursive; a snapshot records each file by its path relative to the directory, and keeps its copy at the same path in the snapshot directory |
| other Python tools | flat, but they list the files they skip and point back to this section |

"Flat must say so" is enforced by `tests/shared/test_confd_enumeration_contract.py`: a new tool that reads a config directory flat without listing the files it skips is refused. Membership is derived from the calls the tool actually makes, not from a list. The shared enumeration layer is `scripts/tools/_lib_confd.py`.

## Alternatives considered

- **Force a migration to the hierarchy**: breaks backward compatibility; every existing user would have to reorganize `conf.d/` at once on upgrade, an unnecessary burden for a deployment of a dozen tenants.
- **Support only flat**: does not solve readability and blast radius past two hundred tenants.
- **An external index (database / JSON) instead of the directory structure**: departs from config-as-code and adds deployment components; the platform's principle is that the file system is the one source of the configuration.
- **Flatten each tenant's effective config into top-level files at deployment**: the cluster would no longer read the files in the repo, and subtree `_defaults.yaml` inheritance and hashing would need a second implementation on the assembly side, diverging from the exporter's.
- **Refuse a hierarchical tree at deployment**: simplest, but it declares the hierarchy undeployable.
- **A mount that keeps directories (git-sync, the `path` of ConfigMap `items`)**: git-sync adds a component and repository access; a subdirectory mounted through `items` is a symlink, which the directory scan does not follow, so the exporter would not read it.
- **Present the flat keys to the scan as a virtual directory in memory**: the reload reads files back from disk by absolute path in several places after the scan, and each would need rewriting; writing a real directory changes only the step before the scan.

## Related

- [ADR-017: `_defaults.yaml` inheritance semantics + dual-hash hot-reload](017-defaults-yaml-inheritance-dual-hash.en.md)
- [ADR-006: Tenant Mapping Topologies](006-tenant-mapping-topologies.en.md)
- [ADR-036](036-single-parser-effective-config.en.md) — single parser and effective config
- [Multi-domain conf.d layout](../scenarios/multi-domain-conf-layout.en.md)
- [Benchmark Playbook §Synthetic Fixture Generation](../internal/benchmark-playbook.md#synthetic-fixture-generation-速率對照) — flat vs. hierarchical performance
