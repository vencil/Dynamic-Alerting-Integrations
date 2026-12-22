---
title: "ADR-010: Multi-Tenant Grouping Architecture"
tags: [adr, architecture, groups, tenant-management]
audience: [platform-engineers, developers]
version: v2.9.0
lang: en
---
# ADR-010: Multi-Tenant Grouping Architecture

> **Language / 語言：** **English (Current)** | [中文](./010-multi-tenant-grouping.md)

**Decision in brief**: custom groups are defined in `_groups.yaml` (now kept in tenant-api's state store, not in conf.d/; see Status), with members given as an explicit list of tenant IDs; they are managed through tenant-api's group API, and writes of group definitions do not go through a PR (see [ADR-011](011-pr-based-write-back.en.md)). Members are added and removed one at a time with `PUT`/`DELETE /api/v1/groups/{id}/members/{tenant}`; a PUT of the group itself only creates a group or edits its label, description and filters. In addition, tenant `_metadata` gains fields such as environment, region, and domain for filtering in the API and UI; these fields are not added as labels of `tenant_metadata_info`. Which exporters a tenant runs is not metadata: it is declared in the top-level `_expected_exporters`.

## Status

✅ **Accepted** (v2.5.0) — Custom groups stored in `_groups.yaml`, managed via tenant-api CRUD endpoints

**2026-10-11**: `_groups.yaml` moved out of conf.d/ into tenant-api's state store (a key of the same name in the `tenant-api-state` ConfigMap on Kubernetes, a directory on a single host). Writes are a compare-and-swap on the ConfigMap's `resourceVersion` and no longer produce a git commit, so group records have no git history; each write is audited by a structured `state_write` log event instead ([#2856](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2856)). The storage, write model and consequences below are updated to match.

**2026-11-02**: `tenant_metadata_info` is no longer joined into alerts; alert annotations query it instead ([#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)). The "Terms" entry is updated to match; this ADR's decision is unchanged.

**2026-12-14**: members became a sub-resource added and removed one at a time, and a PUT of an existing group no longer accepts `members`; group PUT and DELETE take `X-DA-Base-Hash` for optimistic concurrency ([#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)). Sections 2 to 4 and the consequences are updated to match.

**2026-12-15**: when a group record is read, its stored members are checked with the tenant id rule reads use, and an invalid or duplicate member is dropped on read and logged; the route that removes one member uses the same rule, so an existing member whose id does not meet the current format can be removed ([#4866](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4866)). Section 3, the consequences and the risk table are updated to match.

## Terms

- **conf.d/**: the directory holding tenant config YAML. Files whose names start with `_` are platform-level files (for example `_defaults.yaml`, `_rbac.yaml`), not the config of any one tenant.
- **`_metadata`**: the block in a tenant's config that describes the tenant itself (owner, runbook link, and so on) rather than thresholds.
- **`tenant_metadata_info`**: an info metric threshold-exporter emits for every tenant, always valued 1, whose labels carry some of the `_metadata` fields for alert annotations to query (they are not joined into alert labels; see [ADR-024](024-version-aware-threshold-via-dimensional-label.en.md) §2).
- **Cardinality**: the number of distinct label combinations under a metric. Every extra label, and every extra value of a label, adds time series that Prometheus has to store.

## Background

### Problem

tenant-api already offered single-tenant CRUD and batch operations, but once the number of tenants grew (50 or more), domain experts ran into the following difficulties:

1. **No grouped view**: the API that lists tenants returns a flat list, with no way to filter quickly by business dimension (region, domain, which kind of database it runs).
2. **Batches had to be spelled out**: every batch operation required listing tenant IDs one by one, with no way to "operate on a whole group".
3. **Metadata was too thin**: `_metadata` at the time only had runbook_url, owner, and tier, which could not support multi-dimensional filtering.
4. **No saved groups**: UI filter conditions disappeared on refresh, with no way to create named, reusable group definitions.

### Decision drivers

- Groups are a UI and API concept and **do not affect how Prometheus metrics are produced**.
- Group definitions need version control (Git) and support for several people working at once (conflict detection).
- Reuse the Git write-back pattern of [ADR-009](009-tenant-manager-crud-api.en.md) instead of introducing a new persistence layer.

## Decision

### 1. Extend `_metadata`

```yaml
_metadata:
  runbook_url: "https://wiki.example.com/db-a"
  owner: "team-dba"
  tier: "tier-1"
  # new fields below
  environment: "production"       # production | staging | development
  region: "ap-northeast-1"       # cloud region
  domain: "finance"              # business domain
  tags: ["critical-path", "pci"] # free-form tags
  groups: ["production-dba"]     # group memberships
```

Properties of the new fields:

- **All optional**: omitting a field equals an empty value, so existing configs keep working.
- **Not added to `tenant_metadata_info`**: they do not become labels of that metric, which avoids a cardinality blow-up.
- **Which exporters a tenant runs is not a metadata field**: it is declared in the tenant's top-level `_expected_exporters`, a list of exporter kinds (for example `[mariadb, redis, nginx]`; a kind is a Rule Pack that has a presence metric). For each declared kind the exporter emits one `tenant_expected_exporter{tenant, pack}` series (value 1), which liveness checks use to tell, per kind, whether that exporter is missing — so declaring a kind turns its absence alert on. When a tenant runs in several clusters, an entry can be written `kind@cluster` (for example `[mariadb@east, mariadb@west, redis]`): the series the exporter emits for such an entry has one more label, `expected_cluster`, and absence is then judged per cluster — any declared cluster with no exporter of that kind reporting raises the alert; with the kind alone, one cluster having it counts as present. One kind is written one way or the other. How a cluster is identified, and where this judgement holds, is in "One tenant in several clusters" of [ADR-004](./004-federation-central-exporter-first.en.md). `_metadata.db_type` used to do this as a second job: one field was both a UI grouping string and the liveness declaration, nothing judged its value, and it could not declare an exporter that is no database (nginx, a JVM). That field is removed; a config that still writes it is refused with a message naming the line to write instead. tenant-api and the UI can still filter by the declared kinds (`mariadb` finds a tenant declaring `mariadb@east`), and show an entry as it is written.
- **environment and domain can also scope permissions**: rules in `_rbac.yaml` can use `environments` and `domains` to narrow what they apply to.
- **Readable on both sides**: both the Go `TenantMetadata` struct and the Python `generate_tenant_metadata.py` understand these fields.

### 2. `_groups.yaml`: custom group definitions

```yaml
# the state store's _groups.yaml record — maintained through tenant-api (or by editing the tenant-api-state ConfigMap)
groups:
  production-dba:
    label: "Production DBA"
    description: "All production database tenants managed by DBA team"
    filters:                      # conditions for metadata-based auto-matching; stored only, no auto-matching yet
      environment: "production"
      domain: "finance"
    members:                      # explicit member list
      - db-a
      - db-b
```

| Aspect | Decision | Rationale |
|--------|----------|-----------|
| Storage location | The `_groups.yaml` record in tenant-api's state store | Groups are tenant-api's own records, not tenant config |
| Membership model | Explicit `members[]` list; each member must be a writable tenant id, listed once, and a group has at least one member | Predictable, reviewable, diffable |
| Member changes | A sub-resource: one member added or removed at a time, never the whole list replaced | Permission is judged on that one member; concurrent changes to other members do not overwrite each other |
| Write model | The state store's read-modify-write: a compare-and-swap on the ConfigMap's `resourceVersion`, recomputed on fresh content when it loses to a concurrent write; group PUT and DELETE can also send `X-DA-Base-Hash` (see section 3) | Concurrent edits to different groups do not overwrite each other |
| ID format | `[a-z0-9\-_]`, at most 128 characters | Usable directly as a YAML key and a URL path segment |

### 3. tenant-api group API

| Method | Path | Permission | Description |
|--------|------|-----------|-------------|
| GET | `/api/v1/groups` | read on at least one member | List the groups the caller can see, each with only the members the caller can read |
| GET | `/api/v1/groups/{id}` | Same | Get one group and its `source_hash`; a group the caller cannot see is a 404, the same as a missing one |
| PUT | `/api/v1/groups/{id}` | Create: write on every member; edit: write on at least one member | Create a group (members required), or edit its label, description and filters; `members` on an existing group is a 400 |
| DELETE | `/api/v1/groups/{id}` | write on every member | Delete a group |
| PUT | `/api/v1/groups/{id}/members/{tenant}` | write on that tenant, and a group the caller can see | Add one member; a tenant that is already a member gets the same 200 with nothing written |
| DELETE | `/api/v1/groups/{id}/members/{tenant}` | Same | Remove one member; the group's only member is a 409 `GROUP_LAST_MEMBER`: delete the whole group instead. `{tenant}` is checked by the rule reads use, so an existing member whose id does not meet the current format (for example `Team_A`) or is the reserved name `batch` can be removed; adding a member uses the write rule, and such an id is a 400 |
| POST | `/api/v1/groups/{id}/batch` | read (route) + write checked per member | Batch operation on the group's members |

**Concurrency**: the `source_hash` GET returns covers label, description and filters only. When PUT or DELETE sends it back as `X-DA-Base-Hash` and someone has changed those three fields since, the answer is 409 `CONFLICT` with `current_source_hash`, and nothing is written; without the header there is no check. Member changes carry no hash: each touches one member and gives the same result when repeated (idempotent), so it cannot overwrite a concurrent change.

### 4. Group management in the UI (tenant-manager.jsx)

- Group sidebar and detail panel: the sidebar lists the groups and their member counts and creates groups; for the selected group, the detail panel offers rename, adding the selected tenants, removing a member, and deleting the group.
- Group filter: clicking a group filters the tenant list.
- Multi-dimensional filters: the list can be filtered by environment, domain, the declared exporter kinds, and other fields; the domain and exporter-kind dropdowns are generated from the tenants' data.
- Permission-aware display: the UI calls `/api/v1/me` for the caller's permissions, and without write permission the group create and delete actions are hidden (not greyed out).
- Members are added or removed one at a time. Once tenant-api confirms removing a member or deleting a group, the UI offers Undo for 10 seconds, which sends the reverse request. The UI shows only the members the caller can read, so tenant-api, not the UI, decides what counts as the last member.
- Rename and delete send the `source_hash`. On a 409 the UI reads the group again, lists what differs in the confirmation dialog, and lets the user apply their change to the current version or keep the other version and send nothing.

### Example: groups leave `/metrics` unchanged, and the new fields stay out of `tenant_metadata_info`

Input: conf.d/ holds `_defaults.yaml` (`defaults: {mysql_connection_usage_percent: 80}`), a tenant file `db-a.yaml` (`mysql_connection_usage_percent: "70"`, `_expected_exporters: [mariadb]`, with the `_metadata` from section 1), and the `_groups.yaml` from section 2.

Every line of threshold-exporter's `/metrics` carrying `tenant="db-a"` (comment lines excluded):

```
da_tenant_metrics_over_limit{tenant="db-a"} 0
tenant_expected_exporter{pack="mariadb",tenant="db-a"} 1
tenant_metadata_info{owner="team-dba",runbook_url="https://wiki.example.com/db-a",tenant="db-a",tier="tier-1"} 1
user_severity_dedup{mode="enable",tenant="db-a"} 1
user_threshold{component="container",metric="cpu",severity="warning",tenant="db-a"} 80
user_threshold{component="container",metric="cpu_throttle",severity="warning",tenant="db-a"} 25
user_threshold{component="container",metric="memory",severity="warning",tenant="db-a"} 85
user_threshold{component="db2",metric="log_usage_percent",severity="warning",tenant="db-a"} 75
user_threshold{component="db2",metric="storage_path_used_percent",severity="warning",tenant="db-a"} 80
user_threshold{component="db2",metric="tablespace_used_percent",severity="warning",tenant="db-a"} 80
user_threshold{component="es",metric="disk_usage_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="es",metric="heap_usage_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="db-a"} 70
user_threshold{component="mysql",metric="replication_lag",severity="warning",tenant="db-a"} 30
user_threshold{component="oracle",metric="process_usage_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="oracle",metric="tablespace_used_percent",severity="warning",tenant="db-a"} 85
user_threshold{component="pg",metric="connections",severity="warning",tenant="db-a"} 80
user_threshold{component="pg",metric="replication_lag",severity="warning",tenant="db-a"} 30
user_threshold{component="rabbitmq",metric="node_mem_percent",severity="warning",tenant="db-a"} 90
```

Result: of the `user_threshold` lines only `connection_usage_percent` (70) comes from the tenant file; the rest are the platform's built-in defaults. `tenant_metadata_info` carries only owner, runbook_url, and tier; environment, region, domain, tags, and groups appear on no metric, and the declared exporter kinds appear only as the `pack` label of `tenant_expected_exporter`. Running again without `_groups.yaml` gives identical output, apart from timing and Go runtime metrics (`go_memstats_*`, `go_threads`).

## Rationale

### Why not group automatically by labels?

Advantages of an explicit `members[]` list:

- **Reviewable**: a PR diff shows exactly which tenants were added to or removed from a group.
- **Predictable**: group membership does not change unexpectedly when metadata changes.
- **Simple**: no expression parser for filter conditions has to be written.

The conditions for metadata-based auto-matching are kept in the `filters` field, but auto-matching is not enabled.

### Why add metadata fields instead of using tags only?

Structured fields (environment, domain) suit UI filtering better than free-form tags:

- Dropdowns need a finite set of options.
- Schema validation can check the allowed values of structured fields.

`tags[]` covers the cases the structured fields do not.

## Consequences and known limitations

**What we get**

- Every group write leaves a structured `state_write` log event (key, author).
- When a group record is read, each member is checked with the tenant id rule reads use: it must be a plain file name with no path separator or `..` that names no reserved control file, and appear only once in the group. A member that fails (for example `../x`, `_defaults`, an empty string, or the same tenant a second time) is dropped on read, and each drop logs one warning naming the group id, the member, its position and the reason; of a duplicate, the first occurrence is kept, and the remaining members keep their order. Such members can come from writes made before members were checked, a hand-edited `tenant-api-state` ConfigMap, or a `conf.d/_groups.yaml` imported as is. There is no separate migration: the next write of the group record (a write to any group rebuilds the whole record) stores the cleaned version.

**What we accept**

- Group records have no git history and get no PR review.
- One request adds or removes one member; replacing a whole set of members takes one call per member.
- Editing a group's label, description and filters needs write on one member; deleting a group needs write on every member, because it removes them all at once.
- The group hash does not cover members: a member added or removed after the caller read the group does not stop an edit or a delete.
- A member dropped on read does not appear in any API response, only in the log; to learn which members a record carried, read the log.
- Once invalid members are dropped, deleting a group needs write only on the valid members that remain. An invalid id points to no tenant, so requiring write on it protected nothing.
- A group whose members are all invalid becomes an empty group: only a platform admin restricted on no scope can see it, and only that admin can delete it.
- Reads do not use the write rule: it also refuses tenants whose id does not meet the current format ([ADR-035](035-tenant-id-single-source.en.md), for example `Team_A`) and the reserved name `batch`, and such a tenant may really exist and still be readable. Those members stay in the group: whoever can read them still sees the group, and deleting the group still requires write on them. Someone with write on such a tenant can remove it with the member removal route, but it cannot be added back afterwards.

**Risks and mitigations**

| Risk | Mitigation |
|------|-----------|
| Concurrent edits to `_groups.yaml` conflict | Members change one at a time, idempotently; edits and deletes can send `X-DA-Base-Hash` and get a 409 when the fields have changed; the state store compare-and-swap retries, and once retries run out, 409 asks the caller to retry |
| A group member refers to a tenant ID that does not exist | The id format of a new member is checked by the write rule, and of a stored member by the read rule when the record is read (an invalid or duplicate member read is dropped and logged); neither checks whether the tenant exists (a soft reference) |
| More metadata fields make the YAML verbose | All new fields are optional; tenants without metadata are unaffected |

**Not yet provided**

1. **Auto-matching members by metadata**: enable the `filters` field to put tenants into groups automatically based on metadata, reducing manual upkeep.
2. **Validating members on write**: check on write that the tenant IDs members refer to exist, upgrading the soft reference to a validated one.
3. **Nested groups**: groups that contain sub-groups, for hierarchical organizational structures.

## Implementation

- `components/tenant-api/internal/groups/groups.go` — loading and querying groups, including the member cleanup on read
- `components/tenant-api/internal/confd/validate.go` — the read and write rules for tenant ids; adding a member uses the write rule, reading the record and removing a member use the read rule
- `components/tenant-api/internal/handler/group.go` — group CRUD handlers
- `components/tenant-api/internal/handler/group_batch.go` — group batch handler
- `tools/portal/src/interactive/tools/tenant-manager.jsx` — the UI
- `tools/portal/src/interactive/tools/tenant-manager/hooks/useGroupMutations.js` — the UI's group writes (create, rename, members, delete, Undo, conflicts)
- `scripts/tools/dx/generate_tenant_metadata.py` — generates tenant metadata (including multi-dimensional grouping)

## Related

- [ADR-009: Tenant Manager CRUD API Architecture](009-tenant-manager-crud-api.en.md) — the foundation of the group API
- [ADR-007: Cross-Domain Routing Profiles and Domain Policies](007-cross-domain-routing-profiles.en.md) — the `_routing` schema
- [ADR-011: PR-based Write-back Mode](011-pr-based-write-back.en.md) — in PR mode a group batch operation becomes a single PR
