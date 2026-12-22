---
title: "ADR-040: The owner of a shared database hands its partitions to other tenants; rules move the tenant with a join at evaluation time"
tags: [adr, architecture, rule-packs, exporter, multi-tenant]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-040: The owner of a shared database hands its partitions to other tenants; rules move the tenant with a join at evaluation time

> **Language / 語言：** [中文](./040-partition-owner-join.md) | **English (Current)**

## Status

✅ **Accepted** (2026-12-03). The first version covers Oracle and DB2 tablespace usage.

Revised (2026-12-06): one owner declares at most 500 entries; a longer value is not served at all.

Revised (2026-12-06): a DB2 tablespace with no maximum is served too, and can be handed over (see "Consequences and known limitations").

Revised (2026-12-14): partitions are declared per database. A declaration names the database `db_name` (which the exporter's queries read from the database itself), no longer the scrape address `instance`; the alerts on declarations that match nothing are now four (decision 4).

## Decision

**When one database serves several tenants, the database owner declares in its own config file "which partition of which database goes to which tenant". A database is named by what it reports itself, which the exporter's queries read in SQL and put on every tablespace series. threshold-exporter serves each declaration as a `da_partition_owner` series, and the partition-level recording rules join against it at evaluation time to move the series to the declared tenant; an undeclared partition stays with the owner.**

Terms used here:

- **Database owner**: the tenant the exporter's series of this database already belong to — the one the scrape config writes into `tenant` from the namespace ([ADR-006](./006-tenant-mapping-topologies.en.md) 1:1 / N:1).
- **Partition**: a range of data carried in a metric label that can belong to different tenants. Only `tablespace` today.
- **Partition tenant**: the tenant whose data lives in a partition and who should get that partition's alerts.
- **Database name (`db_name`)**: the value the platform's exporter query configs (`rule-packs/exporters/oracle.yaml`, `db2.yaml`) read in the tablespace query's SQL and serve as a label. Oracle: `v$database.name`, the database's `DB_NAME` (inside a PDB, an Oracle pluggable database, the name of the container database holding it), followed by `/` and the PDB name when connected to a PDB, for example `FREE/FREEPDB1`; not `SYS_CONTEXT('USERENV','DB_NAME')`, which inside a PDB returns the PDB's own name; DB2: `CURRENT SERVER` (the database's actual name, not the alias a connection string uses). Every instance of one RAC or pureScale database reports the same value.

A partition belongs to the database, not to an instance: each instance of a multi-node database serves its own copy of the same tablespace series. Declared by database name, one entry covers every instance, and a node added later needs no new entry; the name comes from the database itself, so there is no hand-written list of nodes to keep in step.

Four parts.

1. **The declaration is written in the owner's file, under the reserved key `_partition_owners`.** Its value is a list; each entry has four fields: `db_name` (the `db_name` on the exporter's series), `label` (the partition label, only `tablespace` today), `value` (the partition's exact value, no regex) and `tenant` (the partition tenant). Partition tenants claim nothing in their own files. The key is registered in `reserved_keys.json` like every reserved key, and its value is judged by the exporter's reader; da-guard, tenant-api and the exporter share that one judgement ([ADR-036](./036-single-parser-effective-config.en.md)'s single parser, [ADR-038](./038-unread-keys-judged-by-readers.en.md)'s "judged by its readers"). It is read only in a tenant file, or in that tenant's part of a root platform file's `tenants:`; written in a profile it is not read, and da-guard reports an error (`not_read_in_profile`). A profile applies to every tenant bound to it, which would make each of them hand the same partitions away, serving declarations for a database it may not scrape. tenant-api writes only a tenant file's `tenants:` block and refuses a body carrying `profiles:`, so it cannot write one into a profile. Each of these is an error in a tenant file and in a root platform file's `tenants:`, and then no entry of the value is served: not a list, more than 500 entries, an entry that is not exactly these four non-empty string fields, a `label` that is not a partition label, a `tenant` that is not a valid tenant ID, one partition (database, label, value) written twice, a partition handed to the owner itself or to a tenant no conf.d file declares. `da-guard served-values` lists the entries the exporter actually serves in `values._partition_owners`.
2. **The exporter serves an info metric from the declarations.** One `da_partition_owner{tenant=<owner>, db_name, tablespace, partition_tenant} 1` per entry (an info metric: a series that carries only labels, always 1, made to be joined against). A hot reload of the config takes effect on the next scrape, with no Prometheus config change.
3. **The partition-level recording rules join on a key that includes the owner.** The key is `(tenant, db_name, tablespace)`, and the raw series' `tenant` is the owner: a declaration can only move series already attributed to the owner, so a declaration in A's file cannot touch B's series. A matched series takes the partition tenant through `group_left(partition_tenant)`, which is then written into `tenant`; an unmatched one stays with the owner unchanged (`or … unless`). A series with no `db_name` (an exporter still on a query config from before `db_name`) matches no declaration and stays with the owner too. The left side may hold several series per key (one per instance), and `group_left` moves them all. The right side is first reduced to one row per key, then joined:
   `topk by(tenant, db_name, tablespace) (1, max by(tenant, db_name, tablespace, partition_tenant) (da_partition_owner{tablespace!=""}))`.
   `max by` drops the exporter replica's own labels (the replica's address `instance` that Prometheus writes when it scrapes threshold-exporter, `pod` and the like; two replicas serving one declaration are two series); `topk` leaves one row even when one partition is handed to two tenants at once. Without this step "one-to-many" becomes "many-to-many": Prometheus refuses to evaluate the rule, and every tenant's tablespace alerts stop together. threshold-exporter's Helm chart runs two replicas by default, and during a hot reload the two may read different versions, so this is not a theoretical case.
   The left side has one case that fails the whole rule too: two owners scrape the same database (their series differ only in `tenant`) and both hand the same partition to the same tenant; once `tenant` is rewritten the two series have identical labels, and Prometheus reports `vector cannot contain metrics with the same labelset`. So before `tenant` is rewritten the original owner is kept in `partition_owner`, and the outer `max by` drops it again. What these two steps guarantee: a duplicated declaration, disagreeing replicas or two owners handing out one partition never stop the rule from evaluating. They do not guarantee which tenant gets a partition during a conflict (see "Consequences and known limitations").
4. **Four alerts watch the declarations themselves, all sent to the owner.** A database name cannot be checked when the config is read, only once the series exist, so the last three compare the declarations with what is scraped:
   - `PartitionOwnerConflict`: one partition handed to more than one tenant at once, for 10 minutes (to ride out a reload).
   - `PartitionOwnerDatabaseUnseen`: no tablespace series of the owner carries the declared `db_name`, for 30 minutes. A typing mistake, a renamed database, an exporter still on a query config without `db_name` all land here. It looks back one hour at most, so it does not depend on how long Prometheus keeps data. Two cases are left to other alerts, and hold back only the declarations of the databases that exporter served within the last hour; the owner's other declarations still fire:
     - That exporter's database does not answer; `OracleDatabaseDown` / `DB2DatabaseDown` report it. "Answers" means its liveness query (a fixed query the exporter runs every round) succeeded in the last 90 seconds; the query names come from the platform's exporter presence registry (`presence:` in `threshold-registry.yaml`), the same set `TenantExporterAbsent` reads.
     - That exporter itself is down: its scrape target fails (`up` is 0), a liveness series of one kind (Oracle or DB2) was seen at that address within the last hour, and the owner declares that same kind in `_expected_exporters`. `TenantExporterAbsent` (or, with another exporter of the owner up, `TenantExporterReplicaDown`) already names it.

     "Which exporter served which database" is read from a recording rule, `tenant_instance:partition_db_name:present`: the `db_name`s each exporter's partition metrics carry now, a few rows per exporter, so the hour's look-back does not scan every tablespace's raw series. The exclusion is written in the alert's expr, not in an Alertmanager inhibition.
   - `PartitionOwnerUnmatched`: the declared database serves the owner's tablespace series, just not the declared one, for 30 minutes: the partition was dropped or its name is wrong.
   - `PartitionOwnerDatabaseAmbiguous` (Oracle only): the owner's series carry one declared `db_name` with two or more DBIDs (the identifier Oracle computes when the database is created, served by the exporter as the `dbid` label), for 15 minutes. Two databases share the name, and one entry moves the partitions of both; default names (such as `FREE` or `ORCL`) make this not rare.

   All four are muted while the owner is in maintenance.

The rule packs are hand-written YAML. The join expressions are not: `scripts/tools/_lib_partition_owner.py` generates the recording rules' and the four alerts' `expr` from one table (which pack, which recording rule, which raw metric, which partition label), and `--write` rewrites those parts of the packs in place; `tests/rulepacks/test_partition_owner.py` holds every expression in the packs equal to what it generates, the table's partition labels equal to the ones the exporter accepts and the schema lists, and each raw metric to declare `db_name` (and, for Oracle, `dbid`) in the exporter query config. CI runs those queries against a real Oracle and Db2 as a monitoring user holding only the grants the query config's header lists, and checks that every tablespace series carries a non-empty `db_name` (and `dbid`), one value per exporter.

### Example

Owner `t-owner`'s Oracle RAC database `ORCL` has two instances; `APP_A` goes to `t-part-a`, `APP_B` to `t-part-b`, and `SYSTEM` is not declared; one more exporter still runs a query config without `db_name`. Each of two threshold-exporter replicas serves the declarations. Input series (the first group of `tests/rulepacks/rule-pack-partition-owner_test.yaml`):

```yaml {.quote src="tests/rulepacks/rule-pack-partition-owner_test.yaml"}
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '85x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '82x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '40x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '45x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="SYSTEM", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '90x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="old:9161", tablespace="APP_A", type="PERMANENT"}'
        values: '97x40'
      - series: 'da_partition_owner{tenant="t-owner", db_name="ORCL", tablespace="APP_A", partition_tenant="t-part-a", instance="te-0:8080", pod="te-0"}'
        values: '1x40'
# ...
```

`tenant:oracle_tablespace_used_percent:max` gives: 85 for `t-part-a` (`APP_A` of both instances moved, the max taken), 45 for `t-part-b`, 97 for `t-owner` (the series with no `db_name` stays with the owner; `SYSTEM`'s 90 is the owner's too). The alerts still match thresholds `on(tenant)`, so `APP_A` is judged against `t-part-a`'s threshold: in the same test `t-part-a`'s threshold is 80 and `OracleTablespaceAlmostFull` fires for it; the owner's is 95 and fires for 97.

The declaration that produces this is written in the owner's file, for example:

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

To find what to write as a database's `db_name`, read the values the owner serves now:

```promql
count by(tenant, db_name) (oracledb_tablespace_used_percent or db2_tablespace_used_percent)
```

### Multiple clusters: `da_cluster` is not in the join key

[ADR-004](./004-federation-central-exporter-first.en.md) requires aggregations and matches over tenant-exporter series to be per (tenant, da_cluster), but it also states that the series threshold-exporter serves are "one per tenant, not per cluster" (point 3): federated from another cluster they may carry `da_cluster`, and rules always collapse them with `by(tenant)` first. `da_partition_owner` is the latter kind, so the right side's `max by` has no `da_cluster`, and one declaration applies to the owner's series in every cluster. The raw series are on the left of `group_left` and keep their own `da_cluster`, so the recording rule's result is still per (tenant, da_cluster). `check_cluster_identity.py` passes on all three rule packs.

## Consequences and known limitations

- **Only partition-level metrics move.** Instance-level metrics (connections, PGA, wait events) and liveness have no partition label and stay with the owner.
- **Partition tenants cannot see "exporter absent".** The exporter's liveness series and `_expected_exporters` belong to the owner alone; `TenantExporterAbsent` goes only to the owner. A partition tenant must not declare this exporter in `_expected_exporters`: it would never find its own liveness series and would alert forever. When the exporter stops, a partition tenant's tablespace alerts simply stop firing with nothing to tell it so; only the owner can tell "exporter absent" (`TenantExporterAbsent`) from "partition does not exist" (`PartitionOwnerUnmatched`; a declared database with no series at all is `PartitionOwnerDatabaseUnseen`).
- **A moved series takes the partition tenant's settings.** Thresholds, maintenance, silent mode and routing follow the `tenant` after the move, i.e. the partition tenant's. The owner entering maintenance does not mute a partition tenant's tablespace alerts.
- **The owner decides alone.** A partition tenant starts receiving a partition's alerts without agreeing to it; the platform checks only that the target tenant exists and is not the owner itself.
- **On upgrade, deploy the exporter query config first, then change the declarations.** Until an exporter runs the query config with `db_name`, its series carry none, no declaration matches them, the partitions stay with the owner, and `PartitionOwnerDatabaseUnseen` says so after 30 minutes.
- **While a database or an exporter is down, `PartitionOwnerDatabaseUnseen` holds back only the declarations of the databases that exporter served within the hour.** The same kind of trade-off as "do not judge whether a partition exists while its database is down"; the outage itself is reported by `OracleDatabaseDown` / `DB2DatabaseDown` or the exporter alerts (decision 4). A mistyped declaration on another database of the same owner still fires. A scrape target removed altogether (no `up` either), an exporter down while the owner declares no `_expected_exporters`, or an outage longer than the hour (1h30m after the last sample) still fires; a database that never served a partition metric (one down before it had any tablespace series) has nothing to match, and its declaration still fires.
- **Same-name databases are not always caught.** `PartitionOwnerDatabaseAmbiguous` tells databases apart by DBID: a database cloned from another keeps its DBID and is not seen; two values are seen only while both databases answer; DB2 has no DBID and is not checked, so two DB2 databases with one name (a default such as `SAMPLE`) under one owner have both moved by one entry. Avoid it by keeping database names unique under each owner.
- **A declaration survives a Data Guard switchover.** It uses `DB_NAME`, not `DB_UNIQUE_NAME`, which differs per site. That the primary and the standby share `DB_NAME` follows from Oracle's definition; CI has no Data Guard to measure it on.
- **A non-CDB Oracle, and the CDB root, use `DB_NAME` alone.** Per Oracle's documentation, `CON_ID` is 0 in a database without the multitenant architecture (a non-CDB) and 1 when connected to a container database's root, and the query adds no PDB name in either case. CI's Oracle connects to a PDB; neither branch has been measured.
- **A PDB moved to another container database needs its declarations changed.** The first part of `db_name` and the `dbid` both come from the container database, so a PDB unplugged and plugged into another one (or relocated) serves different values for both; the old declarations no longer match, the partitions go back to the owner, and `PartitionOwnerDatabaseUnseen` says so after 30 minutes.
- **That DB2's `CURRENT SERVER` returns the actual database name follows IBM's documentation.** CI's connection string uses the database name itself, so alias and name are the same there and the difference is not measured.
- **A DB2 tablespace with no maximum is bounded by its file system, so on a shared file system a partition tenant also sees others' usage.** The platform's DB2 exporter config (`rule-packs/exporters/db2.yaml`) follows Oracle's `DBA_TABLESPACE_USAGE_METRICS`: `db2_tablespace_used_percent` = used ÷ min(the tablespace's own ceiling, its current size + the free space of the file systems its containers are on), and label `bound` says which ceiling it is (`maxsize` / `fs`). So a tablespace that auto-resizes with no maximum (MAXSIZE NONE, what a default database's automatic-storage tablespaces are) has a series too, and can be handed over. The cost: when one file system holds several tenants' tablespaces, or other data, whoever fills it raises the share of every `bound="fs"` partition on it, and a partition tenant gets `DB2TablespaceAlmostFull` for data that is not its own. To make a partition answer only for its own usage, set a MAXSIZE on it: its series is `bound="maxsize"` while the file system still has room for that MAXSIZE, and turns back to `bound="fs"` once it has not. SMS and temporary tablespaces are not served, so a declaration of one never matches, and `PartitionOwnerUnmatched`'s description says so.
- **On a conflict, which tenant gets the partition is not defined.** The rule still evaluates, but which row `topk` keeps is not guaranteed; `PartitionOwnerConflict` names the partition. The same value written twice is refused when the config is read, so a conflict only comes from exporter replicas reading different versions or clusters whose configs differ.
- **Declarations must agree across clusters; one name in two clusters means one database.** The declaration is one per tenant; clusters sending different contents are the conflict above. If the owner has a database of one name in each of two clusters, one declaration moves both; for Oracle, the two DBIDs fire `PartitionOwnerDatabaseAmbiguous`.
- **The declarations must be visible where the recording rules are evaluated.** With tiered rule evaluation, a Prometheus evaluating recording rules at the edge must also scrape (or receive by federation) `da_partition_owner`, the same requirement as for threshold series.
- **Not to be combined with the interim `metric_relabel_configs`.** A series whose `tenant` was already rewritten to the partition tenant at scrape time no longer belongs to the owner, the declaration does not match it, and `PartitionOwnerUnmatched` fires. Remove that relabelling when switching to declarations.
- **The rules do not pin where `da_partition_owner` comes from.** Like the other threshold-exporter series (`user_threshold`, `user_state_filter`), it is selected by name only, not by scrape job: the platform cannot control which job threshold-exporter is scraped under in every installation. A tenant's own exporter serving a series of that name can, because `tenant` is in the join key, move only its own series, but to any label value, bypassing the "target tenant must be declared" check. This is left for later.
- **Every partition-level rule carries one more join.** The right side has as many series as there are declarations (at most 500 per owner) times exporter replicas; the evaluation cost grows with the number of declarations, and the raw series are not doubled.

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
- **A recording rule producing a parallel series that carries `tenant`.** The rule packs read `tenant` on the raw series; a parallel series does not change which tenant an alert lands on ([ADR-006](./006-tenant-mapping-topologies.en.md), "Alternatives considered").
- **Writing `tenant` at scrape time.** Holds only if every installation path (the platform's Prometheus, a self-managed one, Prometheus Operator) does it, and the platform cannot verify the config in effect; it remains the interim approach (ADR-006, "Shared instances").
- **One exporter per schema.** The platform's exporter configs read whole-instance views, so every exporter would serve the same numbers: duplicate alerts, multiplied connections.
- **Judging that a declared database exists by "seen in the last N days".** The platform's Prometheus keeps 7 days on an `emptyDir`, emptied when it is recreated, so the verdict would change with restarts; only the current series are read, and "every database answers" rules an outage out.

## Where it is implemented

- Database name: the tablespace queries of `rule-packs/exporters/oracle.yaml` and `db2.yaml`; CI check: `scripts/tools/lint/check_exporter_queries.py` (`identity_findings`).
- Reading and judging: `components/threshold-exporter/app/pkg/config/partition_owners.go`; registry: `pkg/config/reserved_keys.json`.
- Serving: `components/threshold-exporter/app/internal/scrape/collector.go` (`collectPartitionOwners`).
- tenant-api write check: `components/tenant-api/internal/gitops/validate.go` (`keyChecks` reads the whole tree's tenant list).
- Rule expression generator: `scripts/tools/_lib_partition_owner.py`; rules: `rule-packs/rule-pack-oracle.yaml`, `rule-pack-db2.yaml`, `rule-pack-liveness.yaml` (the `partition-owner` group).
- Behaviour tests: `tests/rulepacks/rule-pack-partition-owner_test.yaml` (promtool), `tests/rulepacks/test_partition_owner.py`.

## Related

- [ADR-006](./006-tenant-mapping-topologies.en.md): tenant mapping topologies, shared instances.
- [ADR-004](./004-federation-central-exporter-first.en.md): one tenant across clusters.
- [ADR-036](./036-single-parser-effective-config.en.md), [ADR-038](./038-unread-keys-judged-by-readers.en.md): how reserved keys are parsed and judged.
- [#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391), [#4581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4581)
