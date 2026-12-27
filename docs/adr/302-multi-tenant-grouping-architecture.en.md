---
title: "ADR-302: Multi-Tenant Grouping Architecture"
tags: [adr, architecture, groups, tenant-management]
audience: [platform-engineers, developers]
version: v2.9.0
lang: en
---
# ADR-302: Multi-Tenant Grouping Architecture

> **Language / 語言：** **English (Current)** | [中文](./302-multi-tenant-grouping-architecture.md)

## Status

**Accepted** (2026-04-06)

## Decision in brief

**A tenant's classification goes in the `_metadata` fields of its config; a set of tenants to operate on together becomes a named custom group whose members are an explicit list of tenant IDs, not derived from metadata.** Neither groups nor the metadata fields added here affect thresholds or alerts.

## Background

The API that lists tenants returns one flat list. With many tenants, the people managing them run into two problems:

- The list cannot be narrowed by business dimension (environment, business domain).
- Changing the config of "the tenants I look after" together means listing every tenant ID again each time; the selection has no name and cannot be saved.

## Decision

**`_metadata` describes one tenant.** Besides the existing owner, tier and runbook_url, it gains environment, region, domain, tags and groups, all optional.

- Tenant search can filter by environment, tier, domain and tags; region is currently only shown in responses and cannot be filtered on.
- environment and domain are also permission conditions: rules in `_rbac.yaml` can use `environments` and `domains` to limit which tenants they cover. They do not limit reading a tenant directly by its id; to limit reads, use `tenants` ([ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)).
- The added fields do not become labels of `tenant_metadata_info` (the info metric threshold-exporter emits for every tenant, always valued 1). The more values labels take, the more time series Prometheus has to store, and these fields serve the API, the UI and the tenant data file the UI reads; alert rules do not need them.
- Which exporters a tenant runs does not go here; it is declared in the tenant's top-level `_expected_exporters`, because that turns on the "an expected exporter is missing" alert and is not just classification (see [ADR-401](./401-multi-cluster-deployment.en.md)).

**A custom group is a reusable target for operations.** A group has an ID, a name, a description and members. It can filter the tenant list, and one config change can be applied to all of its members.

- Members are added or removed one at a time, never replaced as a whole list, so two people changing different members do not overwrite each other. A group has at least one member.
- Permission follows the members: a caller sees a group only if they can read at least one member, and sees only the members they can read; creating or deleting a group needs write on every member, adding or removing a member needs the group to be visible and write on that tenant, and editing the name or description needs write on any one member.
- Group records live in tenant-api's state store (`_groups.yaml`), not in Git; the reasons and the cost are in [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md). A batch change to the members edits tenant config files, so it is still written back to Git as [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md) describes.

### Example

Both tenants are production/finance, and only `db-a` names the group in `_metadata.groups`:

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "70"
    _metadata:
      owner: "team-dba"
      tier: "tier-1"
      environment: "production"
      domain: "finance"
      tags: ["pci"]
      groups: ["production-dba"]
```

```yaml
# conf.d/db-b.yaml
tenants:
  db-b:
    mysql_connection_usage_percent: "70"
    _metadata:
      environment: "production"
      domain: "finance"
```

The group record lists only `db-b` as a member:

```yaml
# _groups.yaml
groups:
  production-dba:
    label: "Production DBA"
    filters: {environment: "production", domain: "finance"}
    members: [db-b]
```

`GET /api/v1/groups/production-dba` answers:

```json
{"id":"production-dba","label":"Production DBA","filters":{"domain":"finance","environment":"production"},"members":["db-b"],"source_hash":"dcf3c0de765377cd"}
```

`db-a` is not in the group: neither matching `filters` nor naming the group in `_metadata.groups` makes it a member. The info metric threshold-exporter emits for `db-a` also carries only the three original fields:

```text
tenant_metadata_info{owner="team-dba",runbook_url="",tenant="db-a",tier="tier-1"} 1
```

## Consequences and known limitations

- **Group membership has two sources, and which one is authoritative is undecided.** A tenant can write the groups it belongs to in `_metadata.groups`, and the group record has a member list of its own. The group API, batch changes and the UI's group filter look only at the group record; `_metadata.groups` is only returned with the tenant's data. Nothing tells you when the two disagree (as in the example above).
- **People maintain the member list.** A new tenant does not join a group automatically. A group record can store `filters`, but they do not affect membership.
- **Whether a member exists is not checked.** Adding a member checks only the ID format and permission; after a tenant is offboarded its ID stays in the group, and batch changes skip it.
- **Invalid or duplicate members are skipped on read**, with only a log line and nothing in the API response; the next write of the group record removes them for good. A group left with no member can be seen, and deleted, only by an unrestricted platform admin.
- **Replacing a whole set of members takes one call per member.**
- **No nesting**: a group's members can only be tenants, not another group.
- **Field values have no fixed options**: the config schema only requires environment and domain to be strings and lists no legal values; permission rules and the filters on these two fields match exactly, so a different spelling does not match.

## Alternatives considered

- **Automatic grouping by labels or metadata**: no list to maintain, but editing one tenant's metadata would change a group's members, and the next batch change would touch a tenant nobody named. With explicit members, the target changes only when someone deliberately adds or removes one.
- **Free-form `tags` only, no structured fields**: the most flexible, but a list of tags does not say which one is the environment and which the business domain, so each cannot get its own dropdown, and a permission rule cannot say "environment is production". `tags` remains for classification the structured fields do not cover.

## Related

- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md): tenant-api's permissions and how it writes back to Git
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md): where group records are stored
- [`components/tenant-api/REFERENCE.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md): the group API's endpoints, permissions and error codes
- Implementation: `components/tenant-api/internal/groups/` (group records), `components/tenant-api/internal/handler/group.go` (API), `tools/portal/src/interactive/tools/tenant-manager/` (UI)
