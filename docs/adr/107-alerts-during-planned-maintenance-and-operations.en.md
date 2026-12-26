---
title: "ADR-107: Alerts During Planned Maintenance and Operations — No Suppression Subsystem, No Machine-Callable Silence Endpoint"
tags: [adr, alerting, maintenance, k8s, mariadb]
audience: [platform-engineers, sre]
version: v2.9.0
lang: en
---

# ADR-107: Alerts During Planned Maintenance and Operations — No Suppression Subsystem, No Machine-Callable Silence Endpoint

> **Language / 語言：** [中文](./107-alerts-during-planned-maintenance-and-operations.md) | **English (Current)**

## Status

**Accepted** (2026-06-18)

## Decision in brief

**No "maintenance suppression subsystem" is built, and no instant silence endpoint for an operations execution system to call.** The alerts to hold back during Kubernetes node repairs, multi-cluster rolling upgrades and planned database operations (switching the primary, upgrading, restoring) are handled by existing mechanisms.

## Background

The starting point was "silence at node level during node repairs without affecting other clusters". But silencing is a means; the goal is: **make expected disruption invisible to people while unexpected real incidents stay visible.** By that measure, "silence the whole cluster with one switch" fails: it hides the expected disruption and, with it, any real incident inside the maintenance window.

So the first question: during a clean `kubectl drain`, which alerts actually fire, and can existing mechanisms hold them back?

The last column is what happens during maintenance: `mute` holds the alert back, `page` pages people anyway.

| Alert | Fires on a clean drain? | In maintenance |
|---|---|---|
| `NodeNotReady` (`for: 3m`) | cordon is not NotReady → no | `mute` |
| `NodeReadinessFlapping` (readiness changes more than twice in 15 minutes) | one repair takes a node NotReady at most once, so readiness changes only twice → no | `mute` |
| `ContainerCrashLoop` | a graceful eviction is not a crash → no | `mute` |
| Threshold alerts (e.g. too many connections) | depends on load | per alert label |
| Tenant custom alerts | depends on the declaration | `mute` (the compiler always writes the exclusion) |
| `TenantExporterAbsent` (critical) | the node of a single-instance exporter is drained and the exporter is not up elsewhere within 3 minutes → **yes** | `page` |
| `OracleDatabaseDown`, `DB2DatabaseDown` (critical) | the database instance is drained while its exporter still reports → **yes** | `page` |

Two cases in the table cannot be held back. The last row is the engines whose severities have not been changed yet; before a planned drain, create an Alertmanager silence yourself. The other is `TenantExporterAbsent` × a single-instance exporter. That alert is evaluated once for every exporter kind the tenant declares in `_expected_exporters` (an entry written `kind@cluster` is evaluated per cluster, but only when the exporter's presence series carry `da_cluster`; without it, any exporter of that kind answering counts for every declared cluster), and fires when no exporter of a kind answers. It is deliberately `page`, because "not one exporter of this kind is answering" can be a real outage inside a maintenance window too. With HA exporters, draining one node leaves other replicas answering, and the alert does not fire.

Outside the table are each engine's cluster and replication alerts labelled `page`, for example `RedisMasterLinkDown`, `MariaDBNoPrimary`, `PostgreSQLNoPrimary` and `MariaDBSemiSyncReplicasGone`: they fire when the drain hits the primary or the only replica and nothing takes over in time. Check the rules' `maintenance` label before a drain and silence those you need to.

A class of platform self-monitoring alerts fires during upgrades; its audience is the platform SRE, and most of it is "expected to be seen during an upgrade". It is handled in the runbook, not by suppression.

Field data supports this direction: the customer's mariadb and mongodb are HA clusters, so the last two rows of the table do not fire on their topology. Their real drain noise was "a single instance's `<db>_up == 0` defined as critical", so a normal failover to a replica woke people up by mistake. That was a misassigned severity, and for these two engines, and for PostgreSQL and Redis, it is now an instance-level warning (e.g. `MariaDBDown`) with cluster liveness as critical (e.g. `MariaDBClusterDown`). The cost: when one cluster holds several independent PostgreSQL or Redis servers, one of them going down is only a warning, and silent during maintenance, because the metrics do not tell an independent server from a replica.

Planned database operations have another source: in the same MariaDB domain, a partner product's task plane **executes** operations (switching the primary, blue-green upgrades, logical restores, deleting pods). This platform only alerts, and the two do not know about each other. It was proposed that the task plane call a restricted API before an operation to silence alerts; "No machine-callable instant silence endpoint" explains why that is not built.

## Decision

Existing mechanisms handle the alerts to hold back, in four points:

1. **Exporters are deployed HA first.** When the node running a single-instance exporter is drained and the exporter is not up elsewhere within 3 minutes, no exporter of a kind the tenant declared answers: `TenantExporterAbsent` fires, and the maintenance flag cannot hold it back. With two or more exporter replicas spread across nodes (anti-affinity), that alert does not fire during a drain. This fixes the root cause: the platform does not hide alerts for a single point of failure.
2. **Drain noise in HA clusters is a matter of alert severity, not maintenance suppression.** A single instance going down is a warning and can be held back during maintenance; "cluster liveness" signals — the cluster cannot elect a primary, no exporter of a declared kind answers — are critical and page during maintenance too. ⚠️ Today the MariaDB, MongoDB, PostgreSQL, Redis, Nginx and Elasticsearch rule packs are graded this way; for Oracle and DB2 a single instance going down is still a critical that pages during maintenance (see "Not done yet, each with its trigger").
3. **Reuse existing mechanisms, add no long-running component.** Every tenant alert states whether maintenance holds it back (`maintenance: mute` or `page`), and a tenant turns maintenance on with `_state_maintenance`; ad-hoc silencing uses Alertmanager silences, sentinels and inhibitions follow [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md). No controller or operator is introduced, in line with [ADR-403](403-operator-native-integration-path.en.md).
4. **Operations execution systems do not silence through a new endpoint.** A system that executes operations (for example a task plane that switches a MariaDB primary or deletes pods) cannot call an API before the operation to silence alerts; planned operations are silenced through the existing paths, for the reasons in [No machine-callable instant silence endpoint](#no-machine-callable-instant-silence-endpoint) below.

### Example: one maintenance flag, two different outcomes

The tenant's configuration turns maintenance on (it can also be written in a structured form with `target`, `expires` and `reason`):

```yaml
tenants:
  db-a:
    _state_maintenance: "enable"
```

threshold-exporter then emits `user_state_filter{filter="maintenance"} 1` for this tenant. An alert labelled `mute` ends with an exclusion on this flag, so it does not fire during maintenance and leaves no record in the TSDB:

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
      - alert: NodeNotReady
        expr: |
          rule_pack_kubernetes:node_not_ready:core
          unless on(tenant)
          (user_state_filter{filter="maintenance"} == 1)
        for: 3m
        # ...
        keep_firing_for: 10m
        labels:
          severity: warning
          maintenance: mute
```

`keep_firing_for` keeps the alert firing for 10 minutes after its condition clears (a node that keeps going NotReady notifies once, not once per cycle). The exclusion taking effect is one way the condition clears: if the tenant turns maintenance on while the alert is **already firing**, it resolves only 10 minutes later; if maintenance is on before the node goes NotReady, it never fires.

`TenantExporterAbsent` (no exporter of a kind the tenant declared answers) is labelled `page`; its rule carries no exclusion and fires during maintenance as usual:

```yaml {.quote src="rule-packs/rule-pack-liveness.yaml"}
        for: 3m
        labels:
          severity: critical
          maintenance: page
```

This label is the only place where "does maintenance hold it back" is decided; the generator writes the exclusion into `mute` alerts from the label, and the per-alert list is the "In maintenance" column of the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md). Recurring maintenance windows (`recurring:` in the tenant's configuration: `weekdays` plus a UTC `window`) take the same path: inside the window the exporter emits the same flag. Details are in the Maintenance Mode part of §2.7 of [Config-Driven Design](../design/config-driven.en.md#27-three-state-operational-modes).

### Example: which alerts a planned MariaDB operation hits

The table is taken from `rule-pack-mariadb.yaml` and `rule-pack-liveness.yaml`; "In maintenance" is each alert's `maintenance` label. How long each alert waits before it fires is the `for` column of the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md).

| Alert | Severity | In maintenance | Hit by |
|---|---|---|---|
| `MariaDBDown` | warning | mute | anything that stops mysqld |
| `MariaDBRecentRestart` | info | mute | a restart |
| `MariaDBSemiSyncDegraded` | warning | mute | touching a replica |
| `MariaDBReplicationLag` | warning | mute | restore, resync |
| `MariaDBReplicationLagCritical` | critical | mute | restore, resync |
| `MariaDBClusterDown` | critical | page | all instances down |
| `MariaDBNoPrimary` | critical | page | switching the primary |
| `MariaDBSemiSyncReplicasGone` | critical | page | killing the only semi-sync replica |
| `MariaDBReplicaIOThreadDown` | critical | page | `STOP SLAVE`, repointing |
| `MariaDBReplicaSQLThreadDown` | critical | page | same as above |
| `TenantExporterAbsent` | critical | page | every exporter of a declared kind absent |

So "killing one replica pod pages nobody" holds only without semi-sync: in a topology with a single semi-sync replica, killing it soon raises a critical that pages during maintenance too. The two replica-thread criticals are deliberately not silenced by maintenance: the comment next to the rules says that a stopped replication thread erodes the durability of asynchronous replication, and a planned `STOP SLAVE` goes through an Alertmanager silence.

## No machine-callable instant silence endpoint

The proposed shape: only allowlisted alertnames may be silenced, `MariaDBClusterDown` and `MariaDBNoPrimary` can never be silenced, a maximum duration and a reason are mandatory, and a silence id is returned so the caller can lift it. Each of the following four points is enough on its own to reject it:

- **The network does not allow it.** `allow-alertmanager-ingress` in `k8s/03-monitoring/network-policies.yaml` only lets pods labelled `app: prometheus` in the monitoring namespace reach Alertmanager on 9093; the task plane's pods are not among them.
- **The core guarantee cannot hold.** "`MariaDBClusterDown` and `MariaDBNoPrimary` can never be silenced" is the proposal's only safety argument. But the inhibit rule in the Alertmanager configuration that `TenantSilentCritical` triggers has target matchers `severity="critical"`, `tenant=~".+"` and `alert_source!="platform"`, with no regard for alertname: once a tenant is in silent-critical, both are suppressed anyway. A new endpoint refusing to silence them only pushes the caller onto that coarser path.
- **A coarser equivalent already exists.** Setting `_silent_mode: critical` in the tenant's configuration silences the notifications of all the tenant's criticals, and a machine can run `da-tools patch-config <tenant> _silent_mode critical --config-dir <conf.d>` to write it into conf.d, taking effect through the deployment flow. It is not instant (it waits for the deployment and the pods' rolling restart), but the entry point is there.
- **It depends on an identity mapping that drifts, and drift means silencing the wrong tenant.** Silencing per tenant needs this platform's tenant id; the caller only knows a `kubectl context`, a namespace and an instance name, and nothing bridges the two, so the translation can only come from a declarative mapping table. Once the table drifts, someone else's criticals are hidden, and none of the guardrails above checks that the tenant is right. The worst case is a reused coordinate (after an instance is renamed, the old namespace plus name still exists but points at something else): any "it resolves, so it is right" check stays green, and telling the two apart needs an identity credential this platform does not have (such as the CR's uid). So such a mapping, if written down at all, is for people to read and must not drive any automated action (silencing, writing configuration, triggering a task).

Planned operations are therefore silenced through the existing three paths:

| Path | Scope | Takes effect | Ends |
|---|---|---|---|
| `_state_maintenance` (declarative) | only alerts labelled `mute`; the rules do not fire | through the deployment flow | can carry `expires` to end automatically; `recurring:` windows open and close by themselves |
| `_silent_mode: critical` | all the tenant's non-platform criticals still fire, they just do not notify | through the deployment flow | `patch-config` can only write a scalar, which does not expire, so after the operation write `_silent_mode disable` the same way; to have it expire, write a mapping with `expires` in the tenant file (see [Tenant Lifecycle](../scenarios/tenant-lifecycle.en.md) §2.3) |
| Alertmanager silence | the alerts named | immediately | at the silence's own end time |

**Trigger for re-evaluation**: either of the first two points changes for an independent reason, for example an authenticated API gateway in front of Alertmanager, or the silent-mode inhibition becoming alertname-aware. Even then, the coordinate-reuse problem in the fourth point must be solved before reopening.

## Consequences and known limitations

- **Tenants with a single-instance exporter are paged during a drain.** This is deliberate: the platform cannot tell "absent because of maintenance" from "really down". The platform could lower the bar with an exporter chart that is HA by default, but it has none today; deployers run their exporters with multiple replicas themselves.
- **Exporter absence detection is opt-in.** Only tenants that declare kinds in `_expected_exporters` are watched by `TenantExporterAbsent`; for a tenant that declares nothing, a vanished exporter raises no such alert.
- **Maintenance is per tenant, not per cluster.** The exclusion matches `on(tenant)`, so for a tenant running in several clusters ([ADR-401](401-multi-cluster-deployment.en.md)), turning maintenance on holds back its `mute` alerts in every cluster.
- **Alerts with `keep_firing_for` do not go quiet as soon as maintenance starts.** If `NodeNotReady` or `ContainerCrashLoop` is already firing when maintenance is turned on, it keeps firing for its full `keep_firing_for` (10 minutes) before resolving. To avoid this, turn maintenance on before starting work. There is no platform-wide `keep_firing_for` rule; only alerts that measurably flap set their own.
- **Held-back alerts leave no record.** `mute` alerts do not fire during maintenance, so the TSDB has no `ALERTS` series for them; to see afterwards what happened during maintenance, read the raw metrics.
- **The task plane and this platform still do not know about each other.** Whether to turn maintenance on or silence before an operation is up to the person running it.
- **Alerts name the Silence API without giving the way there.** The descriptions of `MariaDBClusterDown` and `MongoDBClusterDown` tell whoever plans the outage to use an Alertmanager silence, but not how to reach it. An alert's `runbook_url` annotation comes from a free-form URL in the tenant's `_metadata`, which a deployer can point at such steps; nothing is built in. If it points at the task plane, it points only at read-only diagnostic tasks, never at destructive ones such as switching or deleting: the first click from an alert should not change state. The platform cannot enforce this; the deployer fills in the URL.
- **"Which alerts does one kind of planned operation hit" has no single source.** Which alerts maintenance holds back is in the "In maintenance" column of the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md); but "which alerts does switching the primary hit" still has to be worked out by hand, which is how the MariaDB table above was assembled.
- **What has not been measured.** Whether `Slave_IO_Running=No` lasts longer than `for: 1m` during a planned switchover, and whether the master server id drops to zero at the moment of the switch so that the rule's own condition (`master_server_id > 0`) suppresses the alert, can only be measured on a real MariaDB cluster.
- **Validate the direction with field data first.** This decision was made after the customer's topology was in hand, before implementation; a new suppression request likewise first confirms "is this noise customers actually hit" before any design.

## Deferred design: letting exporter absence be held back during maintenance

**Trigger: the first customer whose exporter can only run as a single instance.** Not done before then; tracked in [#870](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/870) (closed as not planned, to be reopened when triggered).

The work is to make `TenantExporterAbsent` holdable during maintenance. Key points:

- **Two ways to turn maintenance on.** Planned maintenance goes through configuration (`_state_maintenance`, reviewed via GitOps, planned in advance anyway); an emergency extension goes through the Alertmanager silence API (seconds, and it does not depend on the exporter still being alive).
- **The emergency extension needs a CLI.** No such entry point exists today; it has to be built.
- **A blind-spot guardrail.** Holding back a liveness alert means being blind to real outages inside the maintenance window, so the maintenance flag needs a mandatory maximum expiry and an after-the-fact reconciliation.

It is deferred not because the scenario is rare (silencing a maintenance window is a standard need) but because of three asymmetries:

1. **There is no demand today.** Current customers are all HA; this alert does not fire during their drains.
2. **Mistakes are expensive.** The feature is in essence "silence a critical liveness alert during maintenance"; one configuration error can hide a real outage.
3. **Adding it later is cheap.** The alert's expr is generated by `scripts/tools/_lib_exporter_presence.py`: add the maintenance condition to the `TenantExporterAbsent` entry of `alert_exprs()` and change its label to `mute`, without touching `absent_expr()`, which `MassExporterOutage` also uses; the only other work is the CLI and guardrail above.

## Alternatives considered

| Option | Why not |
|---|---|
| Silence the whole cluster with one switch | Hides unexpected incidents inside the maintenance window |
| A data-plane subsystem that suppresses automatically on cordon | Only one class of alert is left to suppress, not worth a long-running component, and it breaks [ADR-403](403-operator-native-integration-path.en.md)'s "no controller" |
| This platform detecting operations itself (polling K8s or watching CRs) | Breaks [ADR-403](403-operator-native-integration-path.en.md); when detection misses, it fails silently, i.e. fail-open |
| Generating per-tenant rules dynamically, a custom operator | Cancelled by [ADR-403](403-operator-native-integration-path.en.md) |
| A formal service-tier system for single instances | Overkill; what a single instance can expect fits in one line |
| A machine-callable instant silence endpoint | See [No machine-callable instant silence endpoint](#no-machine-callable-instant-silence-endpoint) |
| Letting the task plane write conf.d through `PUT /api/v1/tenants/{id}` | Technically safe (optimistic concurrency via `X-DA-Base-Hash`; the default `direct` write mode has no approval delay, [ADR-301](301-tenant-api-writes-tenant-config-back-to-git.en.md)), but it writes a one-off operational event into the single source of configuration, and it is bound by the same identity-mapping problem |

## Not done yet, each with its trigger

- **Letting exporter absence be held back during maintenance**: see the deferred design above.
- **Whether `MariaDBSemiSyncReplicasGone` can be held back during maintenance**: with only one semi-sync replica, restarting that replica pages during maintenance. Trigger: the first customer with semi-sync enabled reports being paged in a maintenance window.
- **Lowering a single Oracle or DB2 instance going down to a warning**: the engine first needs a "no primary" alert, otherwise a dead primary would raise no critical after the change (for Redis, `RedisMasterLinkDown` and `RedisClusterNotOk` play that role). Trigger: that alert exists for the engine.
- **Silencing one cluster only** (cluster A in maintenance, B/C/D as usual): trigger is a tenant deployed across clusters that needs per-cluster maintenance.
- **Declaring maintenance automatically from taints or cordons**: setting the flag by hand gets tiring at scale, but it first needs a "node ↔ tenant" mapping. Trigger: the manual flag actually becomes a burden.
- **A fully CRD-native interface or operator**: stays deferred per [ADR-403](403-operator-native-integration-path.en.md). Trigger: a customer RFP requires a kubectl-native interface.

## Related

- [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) — sentinels and inhibitions
- [ADR-401](401-multi-cluster-deployment.en.md) — one tenant in several clusters
- [ADR-403](403-operator-native-integration-path.en.md) — operator cancelled; this ADR continues "no controller"
- [ADR-301](301-tenant-api-writes-tenant-config-back-to-git.en.md) — tenant-api write modes
- [ADR-105](105-custom-alert-engine.en.md) — custom alert compiler
- [ADR-106](106-alerting-plane-self-liveness.en.md) — alerting-plane self-liveness
- [Lifecycle governance matrix](../internal/monitoring-lifecycle-governance-matrix.md)
- [#870](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/870) — the deferred maintenance-suppression design
