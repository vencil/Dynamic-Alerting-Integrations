---
title: "Shared Database Partition Specification"
tags: [architecture, rule-packs, exporter, multi-tenant, design]
audience: [platform-engineer, sre, contributors]
lang: en
parent: architecture-and-design.en.md
---
# Shared Database Partition Specification

> **Language / 語言：** [中文](./shared-database-partitions.md) | **English (Current)**

> ← [Back to the main document](../architecture-and-design.en.md)

The details of a database owner handing a shared database's tablespaces to other tenants: the fields and error conditions of `_partition_owners`, where `db_name` comes from, the join expression, and when the four alerts fire. **What was decided and why** is in [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md), which also defines "database owner", "partition" and "partition tenant".

§1 to §4 have the numbers of the items of ADR-110's Decision, and "Example" and "Multiple clusters" match its subsections of those names; "Database name" and "DB2 tablespaces with no maximum" hold the details of the same matters in its terms and its "Consequences and known limitations". The other consequences, what was deferred and the alternatives considered are in the ADR only.

## Database name

`db_name` is the value the platform's exporter query configs (`rule-packs/exporters/oracle.yaml`, `db2.yaml`) read in the tablespace query's SQL and serve as a label:

- **Oracle**: `v$database.name`, the database's `DB_NAME` (inside a PDB, an Oracle pluggable database, the name of the container database holding it), followed by `/` and the PDB name when connected to a PDB, for example `FREE/FREEPDB1`; not `SYS_CONTEXT('USERENV','DB_NAME')`, which inside a PDB returns the PDB's own name.
- **DB2**: `CURRENT SERVER` (the database's actual name, not the alias a connection string uses).

Every instance or member of one RAC, pureScale or DPF (DB2's partitioned database) database reports the same value, so one entry covers them all, and a node added later needs no new entry. DPF is measured on DB2 11.5.9; RAC and pureScale need a shared-disk cluster and are not measured.

To find what to write as a database's `db_name`, read the values the owner serves now:

```promql
count by(tenant, db_name) (oracledb_tablespace_used_percent or db2_tablespace_used_percent)
```

How it behaves in particular cases:

- **On upgrade, deploy the exporter query config first, then change the declarations.** Until an exporter runs the query config with `db_name`, its series carry none, no declaration matches them, the partitions stay with the owner, and `PartitionOwnerDatabaseUnseen` says so after 30 minutes.
- **A declaration survives a Data Guard switchover.** It uses `DB_NAME`, not `DB_UNIQUE_NAME`, which differs per site. That the primary and the standby share `DB_NAME` follows from Oracle's definition; CI has no Data Guard to measure it on.
- **A non-CDB Oracle, and the CDB root, use `DB_NAME` alone.** Per Oracle's documentation, `CON_ID` is 0 in a database without the multitenant architecture (a non-CDB) and 1 when connected to a container database's root, and the query adds no PDB name in either case. Measured on Oracle Free 23 for the CDB root; the non-CDB case has not been measured.
- **A PDB moved to another container database needs its declarations changed.** The first part of `db_name` and the `dbid` both come from the container database, so a PDB unplugged and plugged into another one (or relocated) serves different values for both; the old declarations no longer match, the partitions go back to the owner, and `PartitionOwnerDatabaseUnseen` says so after 30 minutes.
- **Connecting to DB2 through an alias still gives the actual database name as `db_name`.** Measured on DB2 11.5.9; declare the actual name, not the alias.

## 1. Fields and errors of a declaration

The value of `_partition_owners` is a list; each entry has four fields:

| Field | Content |
|---|---|
| `db_name` | the `db_name` on the exporter's series (see "Database name") |
| `label` | the partition label, only `tablespace` today |
| `value` | the partition's exact value, no regex |
| `tenant` | the partition tenant |

Each of these is an error in a tenant file and in a root platform file's `tenants:`, and then no entry of the value is served:

- not a list, or more than 500 entries;
- an entry that is not exactly these four non-empty string fields;
- a `label` that is not a partition label, or a `tenant` that is not a valid tenant ID;
- one partition (database, label, value) written twice;
- a partition handed to the owner itself or to a tenant no conf.d file declares.

Written in a profile it is not read, and da-guard reports `not_read_in_profile` (an error). tenant-api writes only a tenant file's `tenants:` block and refuses a body carrying `profiles:`, so it cannot write one into a profile.

The key is registered in `reserved_keys.json` like every reserved key. `da-guard served-values` lists the entries the exporter actually serves in `values._partition_owners`.

## 2. The series served

One per entry:

```text
da_partition_owner{tenant=<owner>, db_name, tablespace, partition_tenant} 1
```

## 3. The join expression

A matched series takes the partition tenant through `group_left(partition_tenant)`, which is then written into `tenant`; an unmatched one stays with the owner unchanged (`or … unless`). A series with no `db_name` (an exporter still on a query config from before `db_name`) matches no declaration and stays with the owner too. The left side may hold several series per key (one per instance), and `group_left` moves them all.

**The right side is first reduced to one row per key, then joined:**

```promql
topk by(tenant, db_name, tablespace) (1, max by(tenant, db_name, tablespace, partition_tenant) (da_partition_owner{tablespace!=""}))
```

`max by` drops the exporter replica's own labels (the replica's address `instance` that Prometheus writes when it scrapes threshold-exporter, `pod` and the like; two replicas serving one declaration are two series); `topk` leaves one row even when one partition is handed to two tenants at once. Without this step "one-to-many" becomes "many-to-many": Prometheus refuses to evaluate the rule, and every tenant's tablespace alerts stop together. threshold-exporter's Helm chart runs two replicas by default, and during a hot reload the two may read different versions, so this is not a theoretical case.

**The original owner is kept before the left side's `tenant` is rewritten.** The left side has one case that fails the whole rule too: two owners scrape the same database (their series differ only in `tenant`) and both hand the same partition to the same tenant; once `tenant` is rewritten the two series have identical labels, and Prometheus reports `vector cannot contain metrics with the same labelset`. So before `tenant` is rewritten the original owner is kept in `partition_owner`, and the outer `max by` drops it again.

**Where a conflict comes from.** Which row `topk` keeps is not guaranteed. The same value written twice is refused when the config is read, so a conflict only comes from exporter replicas reading different versions or clusters whose configs differ.

**Cost.** The right side has as many series as there are declarations (at most 500 per owner) times exporter replicas; the evaluation cost grows with the number of declarations, and the raw series are not doubled.

### The expressions are generated

The rule packs are hand-written YAML. The join expressions are not: `scripts/tools/_lib_partition_owner.py` generates the recording rules' and the four alerts' `expr` from one table (which pack, which recording rule, which raw metric, which partition label), and `--write` rewrites those parts of the packs in place.

`tests/rulepacks/test_partition_owner.py` holds every expression in the packs equal to what it generates, the table's partition labels equal to the ones the exporter accepts and the schema lists, and each raw metric to declare `db_name` (and, for Oracle, `dbid`) in the exporter query config. CI runs those queries against a real Oracle and Db2 as a monitoring user holding only the grants the query config's header lists, and checks that every tablespace series carries a non-empty `db_name` (and `dbid`), one value per exporter.

## 4. The four alerts

All four are sent to the owner and muted while the owner is in maintenance.

| Alert | Condition | For |
|---|---|---|
| `PartitionOwnerConflict` | one partition handed to more than one tenant at once | 10 minutes (to ride out a reload) |
| `PartitionOwnerDatabaseUnseen` | no tablespace series of the owner carries the declared `db_name` | 30 minutes |
| `PartitionOwnerUnmatched` | the declared database serves the owner's tablespace series, just not the declared one | 30 minutes |
| `PartitionOwnerDatabaseAmbiguous` (Oracle only) | the owner's series carry one declared `db_name` with two or more DBIDs (the identifier Oracle computes when the database is created, served by the exporter as the `dbid` label) | 15 minutes |

- `PartitionOwnerDatabaseUnseen`: a typing mistake, a renamed database, an exporter still on a query config without `db_name` all land here. It looks back one hour at most, so it does not depend on how long Prometheus keeps data.
- `PartitionOwnerUnmatched`: the partition was dropped or its name is wrong. DB2 SMS and temporary tablespaces are not served as `db2_tablespace_used_percent`, so a declaration of one never matches, and this alert's description says so.

When the exporter stops, only the owner can tell "exporter absent" (`TenantExporterAbsent`) from "partition does not exist" (`PartitionOwnerUnmatched`); a declared database with no series at all is `PartitionOwnerDatabaseUnseen`.

### Which declarations are held back during an outage

Two cases `PartitionOwnerDatabaseUnseen` leaves to other alerts, and it holds back only the declarations of the databases that exporter served within the last hour; the owner's other declarations still fire (a mistyped one on another database of the same owner included):

- That exporter's database does not answer; `OracleDatabaseDown` / `DB2DatabaseDown` report it. "Answers" means its liveness query (a fixed query the exporter runs every round) succeeded in the last 90 seconds; the query names come from the platform's exporter presence registry (`presence:` in `threshold-registry.yaml`), the same set `TenantExporterAbsent` reads.
- That exporter itself is down: its scrape target fails (`up` is 0), a liveness series of one kind (Oracle or DB2) was seen at that address within the last hour, and the owner declares that same kind in `_expected_exporters`. `TenantExporterAbsent` (or, with another exporter of the owner up, `TenantExporterReplicaDown`) already names it.

This is the same kind of trade-off as "do not judge whether a partition exists while its database is down". These still fire:

- a scrape target removed altogether (no `up` either);
- an exporter down while the owner declares no `_expected_exporters`;
- an outage longer than the hour (1h30m after the last sample);
- a database that never served a partition metric (one down before it had any tablespace series): it has nothing to match;
- an exporter that serves tablespace metrics but not the liveness query's series described above (query-exporter with the platform's query config serves them): an outage cannot be told.

"Which exporter served which database" is read from a recording rule, `tenant_instance:partition_db_name:present`: the `db_name`s each exporter's partition metrics carry now, a few rows per exporter, so the hour's look-back does not scan every tablespace's raw series. The exclusion is written in the alert's expr, not in an Alertmanager inhibition.

### Detecting same-name databases

When two databases share the name, one entry moves the partitions of both; default names (such as `FREE` or `ORCL`) make this not rare. `PartitionOwnerDatabaseAmbiguous` tells databases apart by DBID, with three gaps:

- a database cloned from another keeps its DBID and is not seen;
- two values are seen only while both databases answer;
- DB2 has no DBID and is not checked, so two DB2 databases with one name (a default such as `SAMPLE`) under one owner have both moved by one entry.

## DB2 tablespaces with no maximum

The platform's DB2 exporter config (`rule-packs/exporters/db2.yaml`) follows Oracle's `DBA_TABLESPACE_USAGE_METRICS`: `db2_tablespace_used_percent` = used ÷ min(the tablespace's own ceiling, its current size + the free space of the file systems its containers are on), and label `bound` says which ceiling it is (`maxsize` / `fs`). So a tablespace that auto-resizes with no maximum (MAXSIZE NONE, what a default database's automatic-storage tablespaces are) has a series too, and can be handed over.

The cost: when one file system holds several tenants' tablespaces, or other data, whoever fills it raises the share of every `bound="fs"` partition on it, and a partition tenant gets `DB2TablespaceAlmostFull` for data that is not its own.

To make a partition answer only for its own usage, set a MAXSIZE on it: its series is `bound="maxsize"` while the file system still has room for that MAXSIZE, and turns back to `bound="fs"` once it has not.

## Example

The situation and the declaration are in [ADR-110's example](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md#example). Each of two threshold-exporter replicas serves the declarations. Input series (the first group of `tests/rulepacks/rule-pack-partition-owner_test.yaml`):

```yaml {.quote src="tests/rulepacks/rule-pack-partition-owner_test.yaml"}
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '85x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '82x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '40x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '45x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="SYSTEM", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '90x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="old:9161", tablespace="APP_A", type="PERMANENT", job="tenant-exporters"}'
        values: '97x40'
      - series: 'da_partition_owner{tenant="t-owner", db_name="ORCL", tablespace="APP_A", partition_tenant="t-part-a", instance="te-0:8080", pod="te-0"}'
        values: '1x40'
# ...
```

`tenant:oracle_tablespace_used_percent:max` gives 85 for `t-part-a`, 45 for `t-part-b` and 97 for `t-owner`. In the same test `t-part-a`'s threshold is 80 and `OracleTablespaceAlmostFull` fires for it; the owner's is 95 and fires for 97.

## Multiple clusters

[ADR-401](../adr/401-multi-cluster-deployment.en.md) requires aggregations and matches over tenant-exporter series to be per (tenant, da_cluster); the series threshold-exporter serves are one per tenant, and federated from another cluster they may carry `da_cluster`, so rules always collapse them with `by(tenant)` first. `da_partition_owner` is the latter kind, so the right side's `max by` has no `da_cluster`. The raw series are on the left of `group_left` and keep their own `da_cluster`. `check_cluster_identity.py` passes on all three rule packs.

**Declarations must agree across clusters; one name in two clusters means one database.** The declaration is one per tenant; clusters sending different contents are the conflict in §3. If the owner has a database of one name in each of two clusters, one declaration moves both; for Oracle, the two DBIDs fire `PartitionOwnerDatabaseAmbiguous`.

## Implementation

- Database name: the tablespace queries of `rule-packs/exporters/oracle.yaml` and `db2.yaml`; CI check: `scripts/tools/lint/check_exporter_queries.py` (`identity_findings`).
- Reading and judging: `components/threshold-exporter/app/pkg/config/partition_owners.go`; registry: `pkg/config/reserved_keys.json`.
- Serving: `components/threshold-exporter/app/internal/scrape/collector.go` (`collectPartitionOwners`).
- tenant-api write check: `components/tenant-api/internal/gitops/validate.go` (`keyChecks` reads the whole tree's tenant list).
- Rule expression generator: `scripts/tools/_lib_partition_owner.py`; rules: `rule-packs/rule-pack-oracle.yaml`, `rule-pack-db2.yaml`, `rule-pack-liveness.yaml` (the `partition-owner` group).
- Behaviour tests: `tests/rulepacks/rule-pack-partition-owner_test.yaml` (promtool), `tests/rulepacks/test_partition_owner.py`.
