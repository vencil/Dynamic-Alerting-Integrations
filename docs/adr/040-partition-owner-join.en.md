---
title: "ADR-040: The owner of a shared instance hands its partitions to other tenants; rules move the tenant with a join at evaluation time"
tags: [adr, architecture, rule-packs, exporter, multi-tenant]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-040: The owner of a shared instance hands its partitions to other tenants; rules move the tenant with a join at evaluation time

> **Language / 語言：** [中文](./040-partition-owner-join.md) | **English (Current)**

## Status

✅ **Accepted** (2026-12-03). The first version covers Oracle and DB2 tablespace usage.

Revised (2026-12-06): one owner declares at most 500 entries; a longer value is not served at all.

Revised (2026-12-06): a DB2 tablespace with no maximum is served too, and can be handed over (see "Consequences and known limitations").

Revised (2026-12-06): a declaration that matches nothing is told apart by two alerts: no exporter of the owner at the instance, and the instance there but not the partition (decision 4).

Revised (2026-12-14): when the Oracle or DB2 exporter at the declared instance has stopped and the owner declares that same kind in `_expected_exporters`, `PartitionOwnerInstanceUnseen` does not fire; the exporter alerts report it.

## Decision

**When one database instance serves several tenants, the owner of the instance declares in its own config file "which partition of which instance goes to which tenant". threshold-exporter serves each declaration as a `da_partition_owner` series, and partition-level recording rules join against it at evaluation time to move the series to the declared tenant; an undeclared partition stays with the owner.**

Terms used here:

- **Instance owner**: the tenant the instance's exporter series already belong to — the one the scrape config writes into `tenant` from the namespace (1:1 / N:1 of [ADR-006](./006-tenant-mapping-topologies.en.md)).
- **Partition**: a range of data, carried as a metric label, that can be given to different tenants. The first version has only `tablespace`.
- **Partition tenant**: the tenant whose data lives in a partition and who should get that partition's alerts.

Concretely, four things.

1. **The declaration is written in the owner's file, under the reserved key `_partition_owners`.** Its value is a list; each entry has four fields: `instance` (the `instance` on the exporter's series), `label` (the partition label; only `tablespace` today), `value` (the partition's exact value — no regex) and `tenant` (the partition tenant). Partition tenants do not claim anything in their own files. The key is registered in `reserved_keys.json` like every other reserved key and its value is judged by the exporter's reading function; da-guard, tenant-api and the exporter share one judging package ([ADR-036](./036-single-parser-effective-config.en.md)'s single parser, [ADR-038](./038-unread-keys-judged-by-readers.en.md)'s "judged by the reader"). The key is read only in a tenant file or in that tenant's entry under `tenants:` of a root platform file. Written in a profile it is not read, and da-guard reports an error (`not_read_in_profile`): a profile applies to every tenant bound to it, so each of them would hand the same partitions away and serve declarations for an instance it may not scrape. tenant-api writes only a tenant file's `tenants:` block and refuses a body carrying `profiles:`, so a profile cannot be written through it. The following are errors in both layers where the key is read, and then none of the value's entries is served: not a list; more than 500 entries; an entry that is not exactly these four non-empty string fields; a `label` that is not a partition label; a `tenant` that is not a valid tenant ID; one partition (instance, label, value) written twice; a partition handed to the owner itself; a partition handed to a tenant no conf.d file declares. `da-guard served-values` lists the entries the exporter actually serves under `values._partition_owners`.
2. **The exporter serves an info metric from the declarations.** One `da_partition_owner{tenant=<owner>, partition_instance, tablespace, partition_tenant} 1` per entry (an info metric: a series that carries labels only, always valued 1, made to be joined against). The declared instance goes in `partition_instance` because Prometheus writes the scraped threshold-exporter replica's own address into `instance`. A hot reload of the config takes effect at the next scrape; no Prometheus config change is needed.
3. **Partition-level recording rules join on a key that includes the owner.** The key is `(tenant, instance, tablespace)`, where `tenant` on the raw series is the owner: a declaration can only move series that already belong to its owner, so a declaration in A's file cannot touch B's series. A matched series takes the partition tenant through `group_left(partition_tenant)`, which is then written into `tenant`; an unmatched one stays with the owner as it is (`or … unless`). The right side is first reduced to one row per key, then joined:
   `topk by(tenant, instance, tablespace) (1, label_replace(max by(tenant, partition_instance, tablespace, partition_tenant) (da_partition_owner{tablespace!=""}), "instance", "$1", "partition_instance", "(.*)"))`.
   `max by` drops the replica's own labels (its address in `instance`, `pod` and the like; two replicas serving the same entry are two series), then `label_replace` copies the declared instance `partition_instance` into `instance`, so the key matches the raw series' `instance`; `topk` leaves one row even if one partition is handed to two tenants at once. Without it, one-to-many becomes many-to-many, Prometheus refuses to evaluate the rule, and every tenant's tablespace alerts stop together. threshold-exporter's Helm chart runs two replicas by default and the two can read different versions for a moment during a hot reload, so this is not a theoretical case.
   The left side has one case that would fail the whole rule too: two owners scraping one instance at the same address (static or DNS targets, so their series differ only in `tenant`) and both handing the same partition to the same tenant. Once `tenant` is overwritten the two series have identical labels, and Prometheus reports `vector cannot contain metrics with the same labelset`. So before `tenant` is overwritten the original owner is kept in `partition_owner`, which the outer `max by` drops again. What these two steps guarantee: duplicated declarations, replicas that disagree, and two owners handing out the same partition do not stop the rule from evaluating. They do not decide which tenant gets a partition during a conflict (see "Consequences and known limitations").
4. **Three alerts watch the declarations themselves, all sent to the owner.** `instance` is a scrape address that cannot be checked when the config is read; only once the series exist is it known to be right, so the last two compare the declaration with what is scraped:
   - `PartitionOwnerConflict`: one partition handed to more than one tenant at once, for 10 minutes (past the instant of a reload).
   - `PartitionOwnerInstanceUnseen`: no Oracle or DB2 exporter of the owner is scraped at the declared instance, for 30 minutes. Whether the exporter is there is read from its liveness query (a fixed query the exporter runs every round) having a series with that instance; the query names come from the platform's exporter presence registry (`presence:` in `threshold-registry.yaml`), the same set `TenantExporterAbsent` reads. A mistyped address, a port that points at another exporter and a pod IP that changed when the pod was recreated all land here. It does not fire when all three hold: the owner has a scrape target at that instance whose scrape fails (`up` is 0); a liveness series of one kind (Oracle or DB2) was seen at that instance within the last hour; and the owner declares that same kind in `_expected_exporters`. The address is then right and the exporter has stopped, which `TenantExporterAbsent` reports (`TenantExporterReplicaDown` when another scrape target of the tenant still answers). Both read only tenants that declare `_expected_exporters`, so an owner without that declaration still gets this alert. When the port points at another exporter of the owner that happens to be down and is not Oracle or DB2, that address never served a liveness series, so this alert still fires; after an exporter stops, it also fires once the last liveness sample has left the one-hour lookback and 30 more minutes have passed (1 hour 30 minutes after that sample), since by then nothing tells whether the address was right. Known limitation: when the exporter moved to a new address, the old scrape target lingers (`up` is 0) and the declaration still names the old address, the metrics cannot tell this from "one of several replicas stopped", so this alert waits the same 1 hour 30 minutes; until then the owner gets `TenantExporterReplicaDown` naming the old target. The two are kept apart in the alert rules' conditions, not by an Alertmanager inhibit rule, so a self-run Alertmanager sees the same.
   - `PartitionOwnerUnmatched`: the declared instance serves the owner's tablespace series, but not the declared one, for 30 minutes: the partition was dropped or its name is wrong.

   When the exporter answers and its database does not, neither fires: the liveness series stays, the tablespace series all go, and `OracleDatabaseDown` / `DB2DatabaseDown` report it. All three are muted while the owner is in maintenance.

The rule packs are hand-written YAML. The join expressions are not hand-written: `scripts/tools/_lib_partition_owner.py` renders the `expr` of the recording rules and of the three alerts from one table (which pack, which recording rule, which raw metric, which partition label), and `--write` rewrites those spans of the rule packs in place; `tests/rulepacks/test_partition_owner.py` checks that each expression in the rule packs is exactly what it renders, and that the table's partition labels are the ones the exporter accepts and the schema lists.

### Example

Owner `t-owner`'s Oracle has three tablespaces: `APP_A` goes to `t-part-a`, `APP_B` to `t-part-b`, and `SYSTEM` is not declared. Each of the two exporter replicas serves the declarations. Input series (the first group of `tests/rulepacks/rule-pack-partition-owner_test.yaml`):

```yaml {.quote src="tests/rulepacks/rule-pack-partition-owner_test.yaml"}
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora:9161", tablespace="APP_A", type="PERMANENT"}'
        values: '85x20'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora:9161", tablespace="APP_B", type="PERMANENT"}'
        values: '40x20'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora:9161", tablespace="SYSTEM", type="PERMANENT"}'
        values: '97x20'
      - series: 'da_partition_owner{tenant="t-owner", partition_instance="ora:9161", tablespace="APP_A", partition_tenant="t-part-a", instance="te-0:8080", pod="te-0"}'
        values: '1x20'
      - series: 'da_partition_owner{tenant="t-owner", partition_instance="ora:9161", tablespace="APP_A", partition_tenant="t-part-a", instance="te-1:8080", pod="te-1"}'
        values: '1x20'
# ...
```

`tenant:oracle_tablespace_used_percent:max` gives 97 for `t-owner` (only `SYSTEM` is left), 85 for `t-part-a` and 40 for `t-part-b`. The alerts still match their thresholds `on(tenant)`, so `APP_A` is judged against `t-part-a`'s threshold: in the same test group `t-part-a`'s threshold is 80 and `OracleTablespaceAlmostFull` fires for it; the owner's threshold is 95 and fires for `SYSTEM` at 97.

The declaration behind this result is written in the owner's file, for example:

```yaml {.illustrative reason="a partition tenant must be one the conf.d tree declares, which a one-file example cannot show; the same shape is loaded as a whole tree by threshold-exporter's TestPartitionOwnersOnMetrics"}
# conf.d/t-owner.yaml
tenants:
  t-owner:
    _partition_owners:
      - instance: "ora:9161"
        label: tablespace
        value: APP_A
        tenant: t-part-a
      - instance: "ora:9161"
        label: tablespace
        value: APP_B
        tenant: t-part-b
```

### Multiple clusters: `da_cluster` is not in the join key

[ADR-006](./006-tenant-mapping-topologies.en.md) requires aggregations and matches over tenant-exporter series to be per (tenant, da_cluster), but it also states that the series threshold-exporter serves are "one per tenant, not per cluster" (point 3): federated from another cluster they may carry `da_cluster`, and rules always collapse them with `by(tenant)` first. `da_partition_owner` is the latter kind, so the right side's `max by` has no `da_cluster`, and one declaration applies to the owner's series in every cluster. The raw series are on the left of `group_left` and keep their own `da_cluster`, so the recording rule's result is still per (tenant, da_cluster). `check_cluster_identity.py` passes on all three rule packs.

## Consequences and known limitations

- **Only partition-level metrics move.** Instance-level metrics (connections, PGA, wait events) and liveness have no partition label and stay with the owner.
- **Partition tenants cannot see "exporter absent".** The exporter's liveness series and `_expected_exporters` belong to the owner alone; `TenantExporterAbsent` goes only to the owner. A partition tenant must not declare this exporter in `_expected_exporters`: it would never find its own liveness series and would alert forever. When the exporter stops, a partition tenant's tablespace alerts simply stop firing with nothing to tell it so; only the owner can tell "exporter absent" (`TenantExporterAbsent` and `PartitionOwnerInstanceUnseen`) from "partition does not exist" (`PartitionOwnerUnmatched`). When an exporter stops, its scrape target stays and the owner declares `_expected_exporters`, the owner gets `TenantExporterAbsent` or `TenantExporterReplicaDown`; when the scrape target is removed outright, the declarations on its instance also fire `PartitionOwnerInstanceUnseen` 30 minutes later, whether or not the owner has other instances.
- **A moved series takes the partition tenant's settings.** Thresholds, maintenance, silent mode and routing follow the `tenant` after the move, i.e. the partition tenant's. The owner entering maintenance does not mute a partition tenant's tablespace alerts.
- **The owner decides alone.** A partition tenant starts receiving a partition's alerts without agreeing to it; the platform checks only that the target tenant exists and is not the owner itself.
- **`instance` is the scrape address.** In the platform's shipped scrape config it is `<pod IP>:<port>`, which changes when the pod is recreated; the declaration then stops matching, the partition falls back to the owner, and `PartitionOwnerInstanceUnseen` says so after 30 minutes. The stable setup is to scrape the exporter at a fixed address (for example a Service name).
- **A DB2 tablespace with no maximum is bounded by its file system, so on a shared file system a partition tenant also sees others' usage.** The platform's DB2 exporter config (`rule-packs/exporters/db2.yaml`) follows Oracle's `DBA_TABLESPACE_USAGE_METRICS`: `db2_tablespace_used_percent` = used ÷ min(the tablespace's own ceiling, its current size + the free space of the file systems its containers are on), and label `bound` says which ceiling it is (`maxsize` / `fs`). So a tablespace that auto-resizes with no maximum (MAXSIZE NONE, what a default database's automatic-storage tablespaces are) has a series too, and can be handed over. The cost: when one file system holds several tenants' tablespaces, or other data, whoever fills it raises the share of every `bound="fs"` partition on it, and a partition tenant gets `DB2TablespaceAlmostFull` for data that is not its own. To make a partition answer only for its own usage, set a MAXSIZE on it: its series is `bound="maxsize"` while the file system still has room for that MAXSIZE, and turns back to `bound="fs"` once it has not. SMS and temporary tablespaces are not served, so a declaration of one never matches, and `PartitionOwnerUnmatched`'s description says so.
- **On a conflict, which tenant gets the partition is not defined.** The rule still evaluates, but which row `topk` keeps is not guaranteed; `PartitionOwnerConflict` names the partition. The same value written twice is refused when the config is read, so a conflict only comes from exporter replicas reading different versions or clusters whose configs differ.
- **Declarations must agree across clusters; one address in two clusters means one instance.** The declaration is one per tenant; clusters sending different contents are the conflict above. If the owner has an instance in each of two clusters and their scrape addresses happen to be equal, one declaration moves both.
- **The declarations must be visible where the recording rules are evaluated.** With tiered rule evaluation, a Prometheus evaluating recording rules at the edge must also scrape (or receive by federation) `da_partition_owner`, the same requirement as for threshold series.
- **Not to be combined with the interim `metric_relabel_configs`.** A series whose `tenant` was already rewritten to the partition tenant at scrape time no longer belongs to the owner, the declaration does not match it, and `PartitionOwnerUnmatched` fires. Remove that relabelling when switching to declarations.
- **The rules do not pin where `da_partition_owner` comes from.** Like the other threshold-exporter series (`user_threshold`, `user_state_filter`), it is selected by name only, not by scrape job: the platform cannot control which job threshold-exporter is scraped under in every installation. A tenant's own exporter serving a series of that name can, because `tenant` is in the join key, move only its own series, but to any label value, bypassing the "target tenant must be declared" check. This is left for later.
- **Every partition-level rule carries one more join.** The right side has as many series as there are declarations (at most 500 per owner) times exporter replicas; the evaluation cost grows with the number of declarations, and the raw series are not doubled.

## Deferred

- **Connection counts per schema.** Needs a new exporter query grouped by username and a row in the table (a new partition label also goes into the exporter's accepted list and the schema). Trigger: a customer asks to see connection counts per schema.
- **Prometheus' `info()` function.** `info()` is designed to replace exactly this kind of join. Checked on 2026-12-03 against the [Prometheus functions documentation](https://prometheus.io/docs/prometheus/latest/querying/functions/) and the [2025-12-16 introduction post](https://prometheus.io/blog/2025/12/16/introducing-info-function/): it is still experimental, needs `--enable-feature=promql-experimental-functions`, and may change or be removed; its identifying labels are fixed to `instance` and `job` and cannot be set to others. This decision matches on `(tenant, instance, tablespace)`, and the `instance` / `job` of `da_partition_owner` are threshold-exporter's own, so it cannot be used today. Trigger: `info()` leaves experimental status and accepts custom identifying labels.

## Alternatives considered

- **Partition tenants claim partitions in their own files.** A tenant can edit its own file through tenant-api; a claim written there would let any tenant take another's tablespace. Having the owner declare, and putting the owner in the join key, limits a declaration to the owner's own series.
- **Allowing it in a profile.** Sharing one declaration across tenants looks convenient, but a profile applies to every tenant bound to it: each would serve declarations for the same instance, a tenant that does not scrape it would get a `PartitionOwnerInstanceUnseen` that never clears, and the receiving tenant's own copy would hand the partition to itself. A declaration is the owner's statement about the instance it scrapes, so only the owner's own layers are read.
- **A join key without `tenant`.** Any tenant's declaration could move series of someone else's instance, and two owners declaring the same address would interfere.
- **Regex partition values.** Whether two regexes overlap cannot be decided when the config is read, and an overlap is many-to-many: the rule stops evaluating. A duplicated exact value is refused when the config is read.
- **`group_left` without reducing the right side.** A duplicated declaration or two replicas briefly disagreeing makes the rule fail to evaluate, and every tenant's tablespace alerts stop together. The cost of the reduction is an undefined result during a conflict, which `PartitionOwnerConflict` signals.
- **A recording rule producing a parallel series that carries `tenant`.** The rule packs read `tenant` on the raw series; a parallel series does not change which tenant an alert lands on ([ADR-006](./006-tenant-mapping-topologies.en.md), "Alternatives considered").
- **Writing `tenant` at scrape time.** Holds only if every installation path (the platform's Prometheus, a self-managed one, Prometheus Operator) does it, and the platform cannot verify the config in effect; it remains the interim approach (ADR-006, "Shared instances").
- **One exporter per schema.** The platform's exporter configs read whole-instance views, so every exporter would serve the same numbers: duplicate alerts, multiplied connections.

## Where it is implemented

- Reading and judging: `components/threshold-exporter/app/pkg/config/partition_owners.go`; registry: `pkg/config/reserved_keys.json`.
- Serving: `components/threshold-exporter/app/internal/scrape/collector.go` (`collectPartitionOwners`).
- tenant-api write check: `components/tenant-api/internal/gitops/writer.go` (`keyChecks` reads the whole tree's tenant list).
- Rule expression generator: `scripts/tools/_lib_partition_owner.py`; rules: `rule-packs/rule-pack-oracle.yaml`, `rule-pack-db2.yaml`, `rule-pack-liveness.yaml` (the `partition-owner` group).
- Behaviour tests: `tests/rulepacks/rule-pack-partition-owner_test.yaml` (promtool), `tests/rulepacks/test_partition_owner.py`.

## Related

- [ADR-006](./006-tenant-mapping-topologies.en.md): tenant mapping topologies, one tenant across clusters, shared instances.
- [ADR-036](./036-single-parser-effective-config.en.md), [ADR-038](./038-unread-keys-judged-by-readers.en.md): how reserved keys are parsed and judged.
- [#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)
