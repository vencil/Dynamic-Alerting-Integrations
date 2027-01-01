---
title: "ADR-110: The owner of a shared database hands its partitions to other tenants; rules move the tenant with a join at evaluation time"
tags: [adr, architecture, rule-packs, exporter, multi-tenant]
audience: [platform-engineers, sre, contributors]
lang: en
---

# ADR-110: The owner of a shared database hands its partitions to other tenants; rules move the tenant with a join at evaluation time

> **Language / 語言：** [中文](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) | **English (Current)**

## Status

**Accepted** (2026-12-03)

## Decision in brief

**When one database serves several tenants, the database owner declares in its own config file "which partition of which database goes to which tenant". A database is named by what it reports itself, which the exporter's queries read in SQL and put on every tablespace series. threshold-exporter serves each declaration as a `da_partition_owner` series, and the partition-level recording rules join against it at evaluation time to move the series to the declared tenant; an undeclared partition stays with the owner.**

## Background

One Oracle or DB2 server often holds the data of several tenants, each in its own tablespaces. The scrape config writes `tenant` from the namespace, so every series of that database belongs to one tenant: when a tablespace is nearly full, the alert is judged against that tenant's threshold and sent only to it, and the tenant who has to act never hears of it.

Which tablespace belongs to whom cannot be seen on the metrics, and the exporter does not know either; someone has to declare it. The platform's two tenant mappings (1:1 and N:1 in [ADR-402](./402-tenant-mapping-topologies.en.md)) both give every series of one exporter to a single tenant and cannot express it.

## Decision

Terms used here:

- **Database owner**: the tenant the exporter's series of this database already belong to — the one the scrape config writes into `tenant` from the namespace ([ADR-402](./402-tenant-mapping-topologies.en.md) 1:1 / N:1).
- **Partition**: a range of data carried in a metric label that can belong to different tenants. Only `tablespace` today, covering Oracle and DB2 tablespace usage.
- **Partition tenant**: the tenant whose data lives in a partition and who should get that partition's alerts.
- **Database name (`db_name`)**: the value the platform's exporter query configs read in the tablespace query's SQL and serve as a label. Oracle: the database's `DB_NAME`, followed by `/` and the PDB name when connected to a PDB (an Oracle pluggable database), for example `FREE/FREEPDB1`; DB2: the database's actual name. Every instance of one RAC or pureScale database reports the same value ([where it comes from, case by case](../design/shared-database-partitions.en.md#database-name)).

A partition belongs to the database, not to an instance: each instance of a multi-node database serves its own copy of the same tablespace series. Declared by database name, one entry covers every instance, and a node added later needs no new entry; the name comes from the database itself, so there is no hand-written list of nodes to keep in step.

Four parts.

1. **The declaration is written in the owner's file, under the reserved key `_partition_owners`.** Each entry names which partition of which database goes to which tenant; a partition is an exact value, no regex. Partition tenants claim nothing in their own files. The key is read only in a tenant file, or in that tenant's part of a root platform file's `tenants:`; written in a profile it is not read, and da-guard reports an error. A profile applies to every tenant bound to it, which would make each of them hand the same partitions away, serving declarations for a database it may not scrape. The target tenant must be one conf.d declares, and not the owner itself; if any entry is refused, no entry of the value is served. The value is judged by the exporter's reader; da-guard, tenant-api and the exporter share that one judgement ([ADR-203](./203-conf-d-is-parsed-once.en.md)'s single parser, [ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.en.md)'s "judged by its readers"). The fields, the limit on entries and every error condition are in [§1 of the specification](../design/shared-database-partitions.en.md#1-fields-and-errors-of-a-declaration).
2. **The exporter serves an info metric from the declarations.** One `da_partition_owner` per entry (an info metric: a series that carries only labels, always 1, made to be joined against). A hot reload of the config takes effect on the next scrape, with no Prometheus config change.
3. **The partition-level recording rules join on a key that includes the owner.** The key is `(tenant, db_name, tablespace)`, and the raw series' `tenant` is the owner: a declaration can only move series already attributed to the owner, so a declaration in A's file cannot touch B's series. An unmatched series stays with the owner unchanged. Before the join, the declarations' side is reduced to one row per key; otherwise a duplicated declaration, or two exporter replicas briefly disagreeing, makes Prometheus refuse to evaluate the rule, and every tenant's tablespace alerts stop together. What the rules guarantee: a duplicated declaration, disagreeing replicas or two owners handing out one partition never stop the rule from evaluating. They do not guarantee which tenant gets a partition during a conflict (see "Consequences and known limitations"). The expression is in [§3 of the specification](../design/shared-database-partitions.en.md#3-the-join-expression); it and the expressions of the four alerts below are generated by a program, not hand-written.
4. **Four alerts watch the declarations themselves, all sent to the owner.** A database name cannot be checked when the config is read, only once the series exist, so the last three compare the declarations with what is scraped:
   - `PartitionOwnerConflict`: one partition handed to more than one tenant at once.
   - `PartitionOwnerDatabaseUnseen`: no tablespace series of the owner carries the declared `db_name`, for example a typing mistake or a renamed database. While a database or an exporter is down and another alert already names it, the declarations of the databases that exporter served within the last hour are held back.
   - `PartitionOwnerUnmatched`: the declared database serves the owner's tablespace series, just not the declared one: the partition was dropped or its name is wrong.
   - `PartitionOwnerDatabaseAmbiguous` (Oracle only): two databases of the owner share the name, and one entry moves the partitions of both.

   How long each must hold before it fires, and which declarations are held back during an outage, are in [§4 of the specification](../design/shared-database-partitions.en.md#4-the-four-alerts).

### Example

Owner `t-owner`'s Oracle RAC database `ORCL` has two instances; `APP_A` goes to `t-part-a`, `APP_B` to `t-part-b`, and `SYSTEM` is not declared; one more exporter still runs a query config without `db_name`. The declaration is written in the owner's file:

```yaml {.illustrative reason="the partition tenant must be a tenant the conf.d tree declares, which a single-file example cannot show; the same shape is loaded as a whole tree and checked by threshold-exporter's TestPartitionOwnersOnMetrics"}
# conf.d/t-owner.yaml
tenants:
  t-owner:
    _partition_owners:
      - db_name: ORCL
        label: tablespace
        value: APP_A
        tenant: t-part-a
      - db_name: ORCL
        label: tablespace
        value: APP_B
        tenant: t-part-b
```

`tenant:oracle_tablespace_used_percent:max` gives: 85 for `t-part-a` (`APP_A` of both instances, 85 and 82, moved, the max taken), 45 for `t-part-b` (the max of 40 and 45), 97 for `t-owner` (the series with no `db_name` stays with the owner; `SYSTEM`'s 90 is the owner's too). The alerts still match thresholds `on(tenant)`, so `APP_A` is judged against `t-part-a`'s threshold. The input series and the alerts that fire are in [the specification's example](../design/shared-database-partitions.en.md#example).

### Multiple clusters: `da_cluster` is not in the join key

[ADR-401](./401-multi-cluster-deployment.en.md) states that the series threshold-exporter serves are "one per tenant, not per cluster" (point 3). `da_partition_owner` is of that kind, so one declaration applies to the owner's series in every cluster; the raw series keep their own `da_cluster`, and the recording rule's result is still per (tenant, da_cluster) ([how the expression handles it](../design/shared-database-partitions.en.md#multiple-clusters)).

## Consequences and known limitations

- **Only partition-level metrics move.** Instance-level metrics (connections, PGA, wait events) and liveness have no partition label and stay with the owner.
- **Partition tenants cannot see "exporter absent".** The exporter's liveness series and `_expected_exporters` belong to the owner alone; `TenantExporterAbsent` goes only to the owner. A partition tenant must not declare this exporter in `_expected_exporters`: it would never find its own liveness series and would alert forever. When the exporter stops, a partition tenant's tablespace alerts simply stop firing with nothing to tell it so.
- **A moved series takes the partition tenant's settings.** Thresholds, maintenance, silent mode and routing follow the `tenant` after the move, i.e. the partition tenant's. The owner entering maintenance does not mute a partition tenant's tablespace alerts.
- **The owner decides alone.** A partition tenant starts receiving a partition's alerts without agreeing to it; the platform checks only that the target tenant exists and is not the owner itself.
- **On a conflict, which tenant gets the partition is not defined.** The rule still evaluates, and `PartitionOwnerConflict` names the partition. A conflict only comes from exporter replicas reading different versions or clusters whose configs differ, so declarations must agree across clusters. One declaration applies in every cluster, so if the owner has a database of one name in each of two clusters, both are moved together.
- **Same-name databases are not always caught.** `PartitionOwnerDatabaseAmbiguous` tells databases apart by DBID (the identifier Oracle computes when the database is created), so a database cloned from another is not seen, and both databases must be up at the same time for two values to show; DB2 has no DBID and is not checked. Avoid it by keeping database names unique under each owner ([details](../design/shared-database-partitions.en.md#detecting-same-name-databases)).
- **When the `db_name` on the series does not match the declaration, the partition stays with the owner.** An exporter not yet on the query config with `db_name`, or a PDB moved to another container database, are such cases, and `PartitionOwnerDatabaseUnseen` says so. The upgrade order, Data Guard switchovers, and which cases rest on vendor documentation without being measured are in [the specification's "Database name"](../design/shared-database-partitions.en.md#database-name).
- **An owner can declare at most 500 entries.** One entry hands over one partition, so one owner can hand over at most 500; above that no entry is served, every partition stays with the owner, and da-guard reports an error.
- **Not firing during an outage holds only with the platform's query configs.** Whether a database is down is read from the liveness series query-exporter serves with those configs. With another exporter serving tablespace metrics of the same names, partitions are still moved, but once the database has been down for more than 30 minutes `PartitionOwnerDatabaseUnseen` fires for correct declarations too.
- **A DB2 tablespace with no maximum is bounded by its file system, so on a shared file system a partition tenant also sees others' usage.** The partition tenant gets `DB2TablespaceAlmostFull` for data that is not its own; the calculation, and when a MAXSIZE avoids this, are in [the specification](../design/shared-database-partitions.en.md#db2-tablespaces-with-no-maximum).
- **The declarations must be visible where the recording rules are evaluated.** With tiered rule evaluation, a Prometheus evaluating recording rules at the edge must also scrape (or receive by federation) `da_partition_owner`, the same requirement as for threshold series.
- **Not to be combined with a `metric_relabel_configs` that rewrites `tenant`.** A series whose `tenant` was already rewritten to the partition tenant at scrape time no longer belongs to the owner, the declaration does not match it, and `PartitionOwnerUnmatched` fires. Remove that relabelling when switching to declarations.
- **The rules do not pin where `da_partition_owner` comes from; the scrape has to stop impostor series.** Like the other threshold-exporter series (`user_threshold`, `user_state_filter`), it is selected by name only, not by scrape job: the platform cannot control which job threshold-exporter is scraped under in every installation. The scrape contract has every job that scrapes tenant exporters drop the series names only the platform serves ([BYO Prometheus integration](../integration/byo-prometheus-integration.en.md), Step 1; `da-tools byo-check` checks it). On a Prometheus without that step, a tenant can move its own series to any label value, bypassing the "target tenant must be declared" check.
- **Every partition-level rule carries one more join.** The evaluation cost grows with the number of declarations, and the raw series are not doubled.

## Deferred

- **Connection counts per schema.** Needs a new exporter query grouped by username and a row in the table (a new partition label also goes into the exporter's accepted list and the schema). Trigger: a customer asks to see connection counts per schema.
- **Prometheus' `info()` function.** `info()` is designed to replace exactly this kind of join. Checked on 2026-12-03 against the [Prometheus functions documentation](https://prometheus.io/docs/prometheus/latest/querying/functions/) and the [2025-12-16 introduction post](https://prometheus.io/blog/2025/12/16/introducing-info-function/): it is still experimental, needs `--enable-feature=promql-experimental-functions`, and may change or be removed; its identifying labels are fixed to `instance` and `job` and cannot be set to others. This decision matches on `(tenant, db_name, tablespace)`, so it cannot be used today. Trigger: `info()` leaves experimental status and accepts custom identifying labels.

## Alternatives considered

- **Partition tenants claim partitions in their own files.** A tenant can edit its own file through tenant-api; a claim written there would let any tenant take another's tablespace. Having the owner declare, and putting the owner in the join key, limits a declaration to the owner's own series.
- **Allowing it in a profile.** Sharing one declaration across tenants looks convenient, but a profile applies to every tenant bound to it: each would serve declarations for the same database, a tenant that does not scrape it would get a `PartitionOwnerDatabaseUnseen` that never clears, and the receiving tenant's own copy would hand the partition to itself. A declaration is the owner's statement about the database it scrapes, so only the owner's own layers are read.
- **Declaring per instance (scrape address).** Every instance of a multi-node database needs an entry of its own, a node added later must not be forgotten (a forgotten one silently stays with the owner), and in the platform's shipped scrape config the address is a pod IP, which changes when the pod is recreated. A partition belongs to the database, so it is declared per database.
- **Grouping instances by a hand-written cluster tag.** For example a `rac_cluster` label on every instance (what Datadog's Oracle RAC setup does). A hand-written tag drifts from the real membership just as a node list does; the database reporting its own name leaves nothing to keep in step.
- **Naming the database by `DB_UNIQUE_NAME`.** It differs per Data Guard site, so after a switchover the declaration stops matching and the partitions silently go back to the owner.
- **Calling the label `database`.** The platform's query-exporter reserves `database` for itself (it names the database connection entry), and a query label of that name makes the config fail to load.
- **A join key without `tenant`.** Any tenant's declaration could move series of someone else's database, and two owners declaring the same name would interfere.
- **Regex partition values.** Whether two regexes overlap cannot be decided when the config is read, and an overlap is many-to-many: the rule stops evaluating. A duplicated exact value is refused when the config is read.
- **`group_left` without reducing the right side.** A duplicated declaration or two replicas briefly disagreeing makes the rule fail to evaluate, and every tenant's tablespace alerts stop together. The cost of the reduction is an undefined result during a conflict, which `PartitionOwnerConflict` signals.
- **A recording rule producing a parallel series that carries `tenant`.** The rule packs read `tenant` on the raw series; a parallel series does not change which tenant an alert lands on ([ADR-402](./402-tenant-mapping-topologies.en.md), "Alternatives considered").
- **Writing `tenant` at scrape time.** Holds only if every installation path (the platform's Prometheus, a self-managed one, Prometheus Operator) does it, and the platform cannot verify the config in effect; it remains the approach for metrics the partition declarations do not cover (ADR-402, "Shared instances").
- **One exporter per schema.** The platform's exporter configs read whole-instance views, so every exporter would serve the same numbers: duplicate alerts, multiplied connections.
- **Judging that a declared database exists by "seen in the last N days".** The platform's Prometheus keeps 7 days on an `emptyDir`, emptied when it is recreated, so the verdict would change with restarts; only the current series are read, and a database that is down, or a down exporter the owner declared in `_expected_exporters`, is excluded by what was seen within the last hour ([§4 of the specification](../design/shared-database-partitions.en.md#which-declarations-are-held-back-during-an-outage)).

## Related

- [Shared database partition specification](../design/shared-database-partitions.en.md): fields and error conditions, where `db_name` comes from, the join expression, alert conditions and where it is implemented.
- [ADR-402](./402-tenant-mapping-topologies.en.md): tenant mapping topologies, shared instances.
- [ADR-401](./401-multi-cluster-deployment.en.md): one tenant across clusters.
- [ADR-203](./203-conf-d-is-parsed-once.en.md), [ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.en.md): how reserved keys are parsed and judged.
- [#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391), [#4581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4581)
