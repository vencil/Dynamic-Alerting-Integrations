---
title: "ADR-300: Runtime state lives in a ConfigMap state store"
tags: [adr]
audience: [platform-engineers]
version: v2.9.0
lang: en
---

# ADR-300: Runtime state lives in a ConfigMap state store

> **Language / 語言：** [中文](./300-runtime-state-lives-in-a-configmap-state-store.md) | **English (Current)**

## Status

**Accepted** (2026-12-22)

## Decision in brief

Records that tenant-api maintains itself, such as groups, saved views, the federation whitelist and the AccountID ledger, all live in one ConfigMap (`tenant-api-state`, the **state store** below). A write takes effect immediately and produces neither a git commit nor a PR. Tenant config stays in Git (`conf.d/`, the directory where the platform keeps it). The price is that these records have no git history and no PR review; instead every write logs one audit event, and restoring a backup goes through a dedicated command.

## Background

tenant-api writes tenant config back to Git, either by committing directly or by opening a PR for review (see [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md)). It also holds a second kind of data: the groups and saved views users create in the UI, the whitelist of metrics tenants may pull, the log-partition number given to each tenant. Nobody writes these down for the platform to carry out; they are state that builds up as tenant-api runs.

Keeping such data in the `conf.d/` git tree has three problems:

1. **It gets lost.** PR mode pushes only the PR branches for tenant config, so these records could only be committed to the pod's local branch, and nothing ever pushes that. The working directory is an emptyDir by default (scratch space deleted with the pod), so a pod restart wipes them.
2. **It diverges from the remote.** Keep those commits on a persistent disk and the local branch holds content the remote does not, drifting further and further from the remote's base branch.
3. **It cannot wait for review.** Issuing a log token has to allocate an AccountID on the spot; it cannot wait for a PR to be merged.

## Decision

### What goes in the state store and what stays in Git

The test is "is this config the platform is meant to carry out?":

| | Stays in Git (`conf.d/`) | Goes in the state store |
|---|---|---|
| Nature | Desired state someone wrote down: thresholds, alert routes, tenant metadata, the tenant-to-organization mapping | What operations on tenant-api's API left behind |
| Who reads it | threshold-exporter, the route generator and so on, which turn it into metrics and alerts | tenant-api itself; a few records also have read-only consumers |
| Takes effect | After validation, review (in PR mode) and the deployment flow | Already saved when the API answers success |
| Undoing a mistake | `git revert` | Call the API again, or restore from a backup |

Data that changes which alerts fire or who receives them always stays in Git. Take tenant logs: whether to project them is tenant config (`_log_projection` in `conf.d`), while the fields a tenant picks through the API are a record, in the state store.

Each record in the state store is one key of the ConfigMap, holding YAML:

| Key | Content | Rules in |
|---|---|---|
| `_groups.yaml` | custom tenant groups | [ADR-302](./302-multi-tenant-grouping-architecture.en.md) |
| `_views.yaml` | saved views (stored filter conditions) | — |
| `_federation_policy.yaml` | the platform's whitelist of metrics tenants may pull | [ADR-404](./404-tenants-pull-their-own-metrics-back.en.md) |
| `_federation.<tenant>.yaml` | each tenant's subset picked from the whitelist | [ADR-404](./404-tenants-pull-their-own-metrics-back.en.md) |
| `_log_visibility.<tenant>.yaml` | the log fields each tenant chose to keep | [ADR-405](./405-tenants-query-their-own-logs-on-the-platform.en.md) |
| `_account_registry.yaml` | the AccountID ledger: each tenant's log-partition number and the next number to hand out | [ADR-405](./405-tenants-query-their-own-logs-on-the-platform.en.md) |

Federation token records use the same approach (a ConfigMap the chart pre-creates, written only after comparing versions) but live in two other ConfigMaps:

- `tenant-federation-store`: live tokens and the revoked set. The gateway has to mount it, so it is kept apart from the other records.
- `tenant-federation-history`: ended tokens. Kept apart so that a long history never pushes the token records toward the ConfigMap size limit.

A development environment without Kubernetes (try-local) uses a directory instead, one file per record (`--state-store=dir`). `--state-store` has no default and tenant-api refuses to start without it; the directory may not lie inside `conf.d/` either. This keeps the records from slipping back into the git tree or scratch space unnoticed.

### Write consistency

**Concurrent writes do not overwrite each other.** Every write is "read the whole ConfigMap → change one record → write it back with the `resourceVersion` that was read" (a version number Kubernetes changes on every modification). If someone else changed it in between, the API server refuses; tenant-api re-reads the latest content, applies the change again and retries. Writing only if the version still matches is called compare-and-swap. When retries run out the answer is 409 and nothing was written. A write that changes nothing is skipped.

This guarantee does not rest on an in-process lock, so another process writing at the same time (`state restore`, for example) loses nothing either. Writes to `conf.d` can still have only one writer (see [ADR-304](./304-tenant-api-has-exactly-one-writer.en.md)), so the deployment stays at one replica.

**After a successful write, the same tenant-api reads it back at once.** Groups, saved views and the whitelist are served from an in-memory snapshot, which is reloaded before the write is answered; the other records are read from the store every time. If the write was saved but the snapshot failed to reload, the answer is 503 `STATE_RELOAD_FAILED` (with `committed: true`), so the caller does not think the write was lost. Changes that bypass tenant-api reach the snapshot only at the periodic reload (every 30 seconds by default).

**An unreadable record is never taken for an empty one.** A write to groups or saved views rebuilds the whole record from what it read; if that cannot be parsed, or the expected top-level key is missing, the write is refused (500). Otherwise one slip of the hand would let the next unrelated write wipe every group. When the content cannot be parsed, a running tenant-api keeps serving reads from the last good snapshot. When only the top-level key is missing (typed as `grops:`, say) the parse succeeds and yields an empty set: groups cannot be found until it is fixed, but the content in the store is still there.

| Failed write | Answer |
|---|---|
| Keeps losing to concurrent writes | 409, retryable |
| Kubernetes API unreachable | 503 with `Retry-After`; the write **may** have taken effect |
| The ConfigMap would hold more than 900 KiB (Kubernetes allows 1 MiB) | 507, nothing written |

**Compare-and-swap guarantees that no write is lost. It does not guarantee that users never overwrite each other, nor that a number only goes up.** Each record handles those itself:

- Changing or deleting a group can carry `X-DA-Base-Hash` (the hash obtained when reading it); if someone changed the label, description or `filters` since, the answer is 409. The hash does not cover members: changing or deleting a group still goes through after someone has just added or removed a member. Members are added and removed one at a time. A `PUT` of a saved view, the whitelist, a tenant subset or a visibility selection replaces it whole, and the last write wins.
- The AccountID ledger may only move forward. Putting an old backup back is a legitimate write that the store cannot refuse, so a high-water mark kept in `tenant-federation-store` is compared against it (see [ADR-405 §What keeps it monotonic](./405-tenants-query-their-own-logs-on-the-platform.en.md)).

### The control plane writes, the data plane reads

tenant-api is the control plane and the only writer of these records. The components that handle queries and logs (the data plane) do not call tenant-api; each holds its own read-only copy, so while tenant-api is down they keep running on what they last received:

| Consumer | What it reads | How it gets it |
|---|---|---|
| federation-gateway, federation-reconciler | the revoked token set | mounts `tenant-federation-store` |
| log-projection generator (`helm/vector`) | the AccountID ledger and visibility selections | reads `tenant-api-state` read-only through the Kubernetes API and writes the result to **its own** output ConfigMap; Vector reads only that one |

When the data plane needs config in another format, a generator on the reading side converts it; **tenant-api does not write derived config for others**. That would make two writes, inconsistent when the second fails, and would widen tenant-api's write permission to other objects.

The whitelist and tenant subsets have no data-plane reader: they serve governance only and block nothing on the query path (see [ADR-404 §Isolation versus governance](./404-tenants-pull-their-own-metrics-back.en.md)).

### RBAC boundary

The Helm chart pre-creates the ConfigMap, so tenant-api needs only `get` and `update` on objects that can be named, and no `create` (Kubernetes RBAC cannot restrict `create` to an object name):

```yaml {.quote src="helm/tenant-api/templates/rbac-state.yaml"}
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    resourceNames: ["{{ .Values.state.configMapName }}"]
    # ...
    verbs: ["get", "update"]
```

- With federation enabled, a second Role grants `tenant-federation-store` and `tenant-federation-history` the same way.
- The log-projection generator has its own service account, with only `get` on `tenant-api-state`.
- Who else can read or write these ConfigMaps is decided by the cluster's own RBAC, outside the chart's control.
- RBAC can be narrowed to a whole ConfigMap but not to one of its keys. Whoever can read the ledger can also read groups and saved views, so **do not put secrets in the state store**.
- The chart ships only a marker key of its own and no records, so `helm upgrade` does not overwrite records; `helm.sh/resource-policy: keep` stops `helm uninstall` from deleting them.

### Audit

There is no commit to look up. Instead tenant-api logs one structured line after every write that actually happened, with `event` set to `state_write` and the fields `store`, `key` (which record), `entity` (what changed), `author` (for writes through the API, the verified caller's email) and, where needed, `notes` (for example the reason a whitelist entry was forced through).

How it differs from git history:

- It records who changed which record and when, **not the content before and after**. To see what changed, compare backups.
- It lasts as long as tenant-api's logs are kept.
- It records only writes tenant-api knows succeeded. Requests that change nothing and requests that fail are not logged, and neither is the kind of 503 where the API server applied the write but its response was lost.
- Editing the ConfigMap directly with `kubectl` does not go through tenant-api and leaves no event; only Kubernetes' own audit log can show it.

### Backup and restore

A **backup** is an export of that one ConfigMap. One export is a complete snapshot of a single version:

```bash
kubectl -n tenant-api get configmap tenant-api-state -o yaml > tenant-api-state-backup.yaml
```

This export does not contain federation's tokens, revocation set or AccountID high-water mark: they are in `tenant-federation-store`, which needs its own backup when federation is enabled. The chart includes no scheduled backup; operators have to arrange one.

A **restore** always goes through `tenant-api state restore`. Do not put a backup back with `kubectl apply`: AccountIDs allocated after the backup are not in it, so the same number could then be given to another tenant, which could read the earlier tenant's logs.

- **The AccountID ledger is always merged, never overwritten**, and its numbers only jump forward; when the sources contradict each other the whole restore is refused and nothing is written. The merge rules are in [ADR-405 §What keeps it monotonic](./405-tenants-query-their-own-logs-on-the-platform.en.md).
- **Other records are restored only when named in `--keys`, and are replaced whole**: changes made to that record after the backup are gone.
- `--dry-run` only prints what would change.

The steps, including what to do when the pod cannot start, are in the [tenant-api operations page](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md) (Chinese).

### Examples

**A write.** Create a group, then rename it carrying the hash that was read (tenant-api in `dir` mode; output of an actual run):

```text
PUT /api/v1/groups/prod-dba          {"label": "Production DBA", "members": ["db-demo"]}
GET /api/v1/groups/prod-dba          → "source_hash": "5b37f6c2e109ee5b"

PUT /api/v1/groups/prod-dba          X-DA-Base-Hash: 5b37f6c2e109ee5b
{"label": "DBA prod"}                → 200, "source_hash": "9b5b87f197c0bb08"

PUT /api/v1/groups/prod-dba          X-DA-Base-Hash: 5b37f6c2e109ee5b   (someone else, holding the old hash)
{"label": "DBA team"}                → 409 CONFLICT
```

The `_groups.yaml` record is now:

```yaml
groups:
    prod-dba:
        label: DBA prod
        description: ""
        filters: {}
        members:
            - db-demo
```

tenant-api's log has two `state_write` lines (one for the create, one for the rename; the 409 wrote nothing, so it has none), and the `conf.d` git tree has no new commit:

```json
{"level":"INFO","msg":"tenant-api state written","event":"state_write","key":"_groups.yaml","entity":"groups","author":"dev@local"}
```

(The `time` and `store` fields are left out.)

**A restore.** The current ledger has three tenants:

```yaml {.quote src="helm/vector/tests/projection-fixture/state/_account_registry.yaml"}
schema_version: v1
next_account_id: 1003
allocations:
  tenant-alpha: 1000
  tenant-beta: 1001
  tenant-gamma: 1002
```

The backup is older: only `tenant-alpha` and `tenant-beta`, `next_account_id: 1002`, and `tenant-beta`'s visibility selection was just `status` (it is now `status` and `path`). Running `tenant-api state restore --from backup.yaml --keys _log_visibility.tenant-beta.yaml` in `dir` mode prints (apart from the `state_write` log lines):

```text
restore into dir <state directory>
_account_registry.yaml: next_account_id at least 10000 above the backup's (#2928: ids allocated after the backup may be recorded nowhere)
_account_registry.yaml: merge — next_account_id 1003 → 11002
_log_visibility.tenant-beta.yaml: replace
  -   - path
```

The ledger keeps `tenant-gamma: 1002`, which the backup lacks, and the next number jumps to 11002; the visibility selection is replaced whole by the old one.

### Where it is implemented

- `components/tenant-api/internal/statestore/`: the store interface, its ConfigMap and directory implementations, and the `state_write` log.
- `components/tenant-api/internal/staterestore/`, `cmd/server/state_cmd.go`: `state show` and `state restore`.
- `components/tenant-api/cmd/server/wire_state.go`: picks the store from the settings.
- `helm/tenant-api/templates/configmap-state.yaml`, `rbac-state.yaml`: the pre-created ConfigMap and the Role.

## Consequences and known limitations

**What we gain**

- Pod restarts and redeployments lose no records.
- Writes complete synchronously without waiting for a PR. In PR mode the pod's local git tree also no longer holds commits that cannot be pushed.
- No new storage component, and permissions can be narrowed to a single object.

**Costs and limits**

- **No PR review.** In every write-back mode, changing a group or the whitelist involves no second person; what remains is the API's permission check and each record's own validation.
- **No content history.** What a record held before a change can only come from a backup; without one it is gone.
- **All records share one object's 900 KiB.** Each tenant may have a subset record and a visibility record, and the ledger grows with the number of tenants and is never trimmed; once full, adding content to any kind of record gets a 507.
- **Writes to different records conflict with each other.** The version number belongs to the whole ConfigMap, so writes to different records collide too. Writes inside one tenant-api queue first, so conflicts come only from other processes and automatic retries absorb them; the queue also means writes are handled one at a time, so this design suits infrequent writes only.
- **Records outlive an offboarded tenant.** The API has no operation to delete a tenant's subset or visibility selection; the key has to be removed from the ConfigMap directly, as described in the [offboarding runbook](../internal/tenant-offboarding-runbook.md).
- **Whoever can edit this ConfigMap directly is bound by none of the checks above.** The cluster's own RBAC decides who that is.
- **A restore is not a transaction.** The ledger is written first, then the other records one by one; if it fails midway, the earlier ones have taken effect. Fix the cause and run the same command again.
- **The audit log of a restore run through `kubectl exec` is not in the pod's log.** `state restore` is a separate process whose `state_write` lines go to the terminal of whoever ran it; save the output if you need a record.
- **`dir` mode is for development only.** It relies on a file lock, and a program that edits the files at the same time without taking the lock is silently overwritten; there is no API server comparing versions for it.

## Alternatives considered

### Stay in conf.d and commit directly

The same mechanism as tenant config, with git history. But those commits have no path to the remote (see "Background"), so the history exists only in the pod and disappears exactly when it is needed most, when the pod is recreated. Rejected.

### Stay in conf.d and go through PRs like tenant config

This has both history and review. But allocating an AccountID is one step of issuing a token and cannot stop to wait for a merge; and if saving a view opened a PR, the reviewer would have nothing to review. Records of one kind also share a file, so PRs pending at the same time easily conflict. Rejected.

### Keep it on tenant-api's own disk

No 1 MiB limit. But plain files have no "write only if the version matches", locking across pods would have to be built, and consumers running elsewhere, such as the log-projection generator, could not read it. This is exactly what `dir` mode looks like, which is why it is only for single-host development. Rejected.

### An external database

Transactions, history and no 1 MiB limit. But it means one more stateful service to deploy, back up and upgrade, while this data is small and rarely written, and Kubernetes already offers the version comparison it needs. Rejected.

### One ConfigMap per record

Records would no longer conflict with each other and each would have its own 1 MiB. But per-tenant records appear at run time, so tenant-api would need `create` across the namespace, and one export would no longer be a snapshot of a single version. Rejected.

## Related

- [ADR-302](./302-multi-tenant-grouping-architecture.en.md): the group model and API.
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md): the two modes of writing tenant config back to Git; it does not cover the records here.
- [ADR-404](./404-tenants-pull-their-own-metrics-back.en.md): the federation whitelist, tenant subsets and tokens.
- [ADR-405](./405-tenants-query-their-own-logs-on-the-platform.en.md): keeping the AccountID ledger monotonic, log visibility, the projection generator.
- [ADR-304](./304-tenant-api-has-exactly-one-writer.en.md): the single-writer limit on `conf.d` writes.
- [ADR-406](./406-detecting-a-silently-undone-federation-token-revocation.en.md): how tampering with revocation records is noticed.
