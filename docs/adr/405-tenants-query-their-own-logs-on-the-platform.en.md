---
title: "ADR-405: Tenants Query Their Own Logs on the Platform — The Platform Owns Query Authorization; Log Ingestion Is Bound by a Contract"
tags: [adr, federation, multi-tenant, logs, observability, security]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-405: Tenants Query Their Own Logs on the Platform — The Platform Owns Query Authorization; Log Ingestion Is Bound by a Contract

> **Language / 語言：** **English (Current)** | [中文](./405-tenants-query-their-own-logs-on-the-platform.md)

## Status

**Accepted** (2026-05-24)

## Decision in brief

Tenants query their own logs in place on the platform rather than pulling them back into their own systems. Isolation uses the log store VictoriaLogs' native tenant partitions: every write and every query carries two headers, `(AccountID, ProjectID)`, and a query sees only that partition. The federation-gateway of [ADR-404](./404-tenants-pull-their-own-metrics-back.en.md) gains a `victorialogs` mode that takes the numeric claim `account_id` from the verified JWT and overwrites the `AccountID` header with it. The platform writes no query endpoint of its own and no LogsQL (VictoriaLogs' query language) filtering. AccountIDs are allocated monotonically by tenant-api and never reused. How logs get into the platform and get a trustworthy tenant identity stamped on them is a separate design; this ADR binds it with a verifiable contract.

What is open today is "the platform's operational logs **about this tenant**", namely its own federation query audit records; the generator that copies them into the tenant's partition has not shipped in a tenant-api release yet, so this is off by default (see Consequences and known limitations). Application logs from the tenant's own workloads are deferred (see Consequences and known limitations).

## Background

### What tenants want

What customers actually want is to query the application logs of their own workloads; querying in place on the platform is enough, they need not pull them back. The platform additionally judged that letting a tenant see "the platform's operational records about it" (for example, why its federation query was refused) is necessary, and that the same authorization mechanism can later extend to application logs. The customer signal is not yet a hard contractual requirement, so platform operational logs come first.

This is a platform-to-customer, cross-organization read; its trust boundary and audit needs equal ADR-404's.

### What makes it hard

1. **Isolation must be enforced by the backend.** Filtering in Grafana trusts the client; it is not a security boundary.
2. **Isolation is a property of both ends.** The tenant identity stamped at write time and the partition enforced at query time: if either is weak, logs leak. This ADR owns only the query side, so stamping on the write side must be bound by an explicit contract, not assumed to be done right.
3. **The log store is VictoriaLogs (LogsQL), not Prometheus (PromQL).** The intuitive "reuse ADR-404's prom-label-proxy" does not hold (see Alternatives considered).
4. **Platform operational logs contain infrastructure topology** (node names, internal IPs, other tenants' namespace names); exposing them to tenants as is would leak infrastructure.

## Decision

### Tenant partition isolation

```mermaid
flowchart LR
    subgraph CONTRACT["[Contract] log ingestion — a separate design"]
      SRC["Tenant workloads / platform components<br/>stdout (content may carry a forged tenant_id)"]
      ING["Ingestion · Vector DaemonSet<br/>drops tenant_id from content<br/>stamps AccountID from a trusted source"]
    end
    subgraph SCOPE["[This ADR] query authorization"]
      USER["Tenant (with federation JWT)"]
      GW["federation-gateway · Envoy<br/>jwt_authn verify → Lua overwrites AccountID / ProjectID"]
    end
    VL[("VictoriaLogs<br/>native (AccountID, ProjectID) partitions")]

    SRC --> ING
    ING -- "write, Header: AccountID=X" --> VL
    USER -- "LogsQL query + Bearer JWT" --> GW
    GW -- "GET /select/logsql/query<br/>Header: AccountID=X (verified, overwritten)" --> VL
    VL -- "returns only partition AccountID=X" --> GW
    GW --> USER
```

The gateway has three modes: `prom-label-proxy` (injects a metric label), `vm-cluster` (rewrites the `/select/<id>/` path), and `victorialogs` for logs, which injects a **header**. `jwt_authn` verification, the revoked-set check, rate limiting and the audit log are shared with the other two modes.

`victorialogs` mode accepts only tokens whose audience is `tenant-federation-logs` (enforced at chart render; a wrong value fails the render). `ProjectID` is fixed at 0, meaning platform operational logs.

The platform is responsible for four things:

1. **The gateway's `victorialogs` mode**: verify → overwrite the tenant headers → forward only listed query endpoints.
2. **tenant-api**: allocate AccountIDs (see AccountID allocation rules) and put the id into a numeric claim when signing a logs token; listing and revocation reuse ADR-404's token mechanism.
3. **Visibility**: only certain categories and certain fields of logs enter a tenant partition, and the tenant can choose a subset of those to keep.
4. **Audit and metrics**: who queried which logs, and whether anything is anomalous.

### Validate AccountID before injection

VictoriaLogs treats a request **without** an `AccountID` header as partition 0, the platform's own partition. So if a token missing the `account_id` claim were let through, the tenant would read platform logs.

The gateway's Lua checks the claim **before** injecting: missing, not a number, not an integer, below 1000 or above 2³²−1 all get 403; only a valid value is written into the two headers with `replace()`. `replace()` unconditionally overwrites any same-named header the client sent, so forgery is closed off at the injection point.

```lua {.quote src="helm/federation-gateway/files/revoked_check.lua"}
local n = account_id ~= nil and tonumber(account_id) or nil
if n == nil or n < 1000 or n > 4294967295 or n ~= math.floor(n) then
  handle:respond(
    {[":status"] = "403"},
    "federation: missing or invalid account_id claim for log query")
  return
end
-- ...
handle:headers():replace("AccountID", string.format("%d", n))
handle:headers():replace("ProjectID", "0")
```

> ⚠️ **Do not** list `AccountID`/`ProjectID` in a route's or vhost's `request_headers_to_remove`. That action is run by the router filter, **after** the Lua that injects the headers: listing them deletes the verified values just written, the request reaches VictoriaLogs with no `AccountID`, and lands exactly in the platform partition.

When forwarding, the `Authorization` header is replaced with the gateway's own credentials for the log store (see Use vmauth for tenant routing).

### The log-ingestion contract

This ADR's isolation guarantee is capped by the honesty of the ingestion side's stamping: the gateway enforces `AccountID=X` on the query path, so if the write side stamps wrongly or can be forged, the query side faithfully hands out the wrong tenant's logs, with no error signal at all. The log-ingestion side (platform components' stdout, or later the tenants' workload logs) **must** therefore:

1. **Not trust log content**: a `tenant_id` or any tenant-identity field carried in the content is untrusted.
2. **Stamp from infrastructure**: tenant identity is decided by the Vector DaemonSet on the node from a trusted source (an authenticated connection, the Kubernetes namespace, a GitOps-controlled label) and written as VictoriaLogs' `AccountID` header. This mirrors ADR-404's "the proxy does not trust a `tenant_id` in the query string".

Before tenant application logs are opened, node isolation must be hardened first: stamping by namespace assumes the pod boundary holds. A tenant workload that escapes its container (privileged escape, a mounted node socket) can interfere with Vector at the node level or forge another namespace's labels. The prerequisites include enforcing Pod Security Standards (Kubernetes' built-in pod privilege levels, for example forbidding privileged containers and node-path mounts) and AppArmor/Seccomp (Linux kernel mechanisms limiting which files a process may access and which system calls it may make) on tenant workloads. The Vector DaemonSet itself reads every pod log on the node as root with `DAC_READ_SEARCH` (a Linux capability that bypasses file read permission checks), an existing residual risk.

**Detecting stamping failure.** Logs that should have carried a tenant identity but landed only in the platform partition `0:0` raise the `warning` alert `TenantProjectionStampMissing` to platform operators. It does not automatically cut the tenant's queries (a false positive would cut off a legitimate tenant), nor does it do content-based anomaly detection.

"Should have carried a tenant identity" has a criterion that involves no guessing: when an audit row carries an `account_id` the gateway has verified and its request was actually forwarded to the log store, that row should enter a tenant partition. A row meeting both conditions that did not enter a partition is wrong every single time; no comparison with history is needed. The details of the criterion, how the counts are split and an example are in the [Tenant Log Isolation and Projection Specification](../design/tenant-log-isolation.en.md#the-log-ingestion-contract); what it cannot see is in Consequences and known limitations.

### Keep only allowlisted fields at write time

Platform operational logs contain infrastructure topology and are **not visible to tenants by default**.

- **Before** writing to a tenant partition, Vector rebuilds each row from scratch using only the allowlist `tenantProjectionKeepFields` (`helm/vector/values.yaml`); any field not on the list is left out. A denylist would fail: the gateway's audit JSON is merged whole into the event, the raw `message` string also carries every field (including the backend IP:port), and fields added later would silently ride along.
- Only rows with `log_type=federation_audit` and a non-empty `tenant_id` that maps to an AccountID enter a tenant partition. `gateway_operational` (Envoy operational errors that belong to no tenant), JWT-verification failures and every other category stay in `0:0` forever. The catalogue of which categories and fields are visible to tenants is [`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md).
- Dropping at write time means **it cannot be undone afterwards**: changing the allowlist affects only rows written later. That is acceptable for topology fields tenants were never meant to see. Stripping fields at query time could be changed at any moment, but puts the risk of a missed filter on the query path, so it is not used.

The allowlist and catalogue are **governance**, not a security boundary: cross-tenant isolation comes entirely from VictoriaLogs' partitions, and what a tenant can query always equals the rows in its own partition.

### Tenant-selected visibility subset

The platform curates which fields may enter a tenant partition (previous section); the tenant then chooses which of them its copy keeps. For example, a tenant that does not want its own query text (`query`) kept in the partition, readable by every holder of its tokens, simply leaves it out.

The selection is kept in tenant-api's state store (see [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md)); changing it requires admin on that tenant, the same bar as issuing a federation token.

- **It can only narrow, never widen.** A field outside the allowlist has no path into the copy through a selection. Four fields, `tenant_id`, `log_type`, `timestamp` and `log_event_id`, are always kept: the tenant cannot drop them, and a deployment cannot change the set. No selection means the platform default: every field the platform curates, including fields added later.
- **It is applied at write time.** A field not in the selection is not copied, and the rebuilt `message` is made only of the fields kept. The cost is the same as the previous section: a changed selection affects only rows written afterwards.
- **Unreadable input is refused and never becomes "every field".** The widest selection is "back to the default", so tenant-api refuses any request a lenient parser might read as that; returning to the default must be written explicitly. When a stored record is damaged, or lists a field outside the selectable list, no new config is written and the previous one stays.

The selectable fields, the requests that are refused and a complete example are in the [specification](../design/tenant-log-isolation.en.md#tenant-selected-visibility-subset).

### Platform copy and tenant copy

A tenant partition is not the `0:0` data moved elsewhere; **two copies are written**: the platform still needs a complete cross-tenant audit view.

- **Full platform copy**: every category and every field still goes to `0:0`.
- **Sanitized tenant copy**: qualifying audit rows are sanitized and written to the matching `AccountID:X` (`ProjectID=0`). A tenant only has history from the moment projection started; nothing is backfilled.
- **Join key**: **before** sanitizing, Vector injects `log_event_id` (a UUIDv7, a time-ordered random identifier) into every row, and both copies carry it. When on-call gets a tenant's screenshot, they use it to find the full row back in `0:0`.
- **Rollback**: projection is an additive layer. Turning off a tenant's `_log_projection` stops writes to its partition after the next read; turning off the chart's `logProjection` returns Vector to a config with no tenant projection. `0:0` is unaffected either way; data already in a tenant partition ages out with retention (VictoriaLogs cannot delete single entries).

**The projected tenants and the mapping are generated from the ledger.** A tenant is projected when the ledger (tenant-api's record of which tenant holds which AccountID) holds its AccountID **and** conf.d sets `_log_projection: enable`: the ledger numbers tenants and never takes the number back on offboarding, so "has a number" does not mean "project it". A `tenant_id` with no match stays in `0:0` only.

- **A separate generator writes Vector's config.** Periodically it reads, read-only, the ledger, the visibility records and conf.d, using tenant-api's and threshold-exporter's own parsers, so each input has exactly one reading. It only fills in data and writes no logic; all projection logic lives in the chart.
- **Only the generator holds the read permission.** It has its own service account; the Vector DaemonSet's service account reads no ConfigMap.
- **On an error, the previous config stays.** When an input cannot be read or used, nothing is written. When a tenant's number in the result differs from the one written before, or a number previously belonged to another tenant, the whole result is refused: the ledger never changes like that; seeing it means what was read is not the ledger. Only when there is no config yet and no input is usable is a config with no tenant written (only `0:0`). While the generator is down, every Vector pod keeps running the last config. A fresh install is the exception: until the generator's first write there is no config, so Vector keeps restarting and platform logs are not collected either.
- **Whether Vector loaded the new config is checked by comparing hashes.** Vector refuses to load an invalid new config, keeps running the old one, and exports no failure counter.

**All tenants share one sink, and the `AccountID` header is rendered per event** (a sink is Vector's output stage).

- **Isolation rests on batches never mixing**: Vector's `http` sink groups events into batches by the rendered (URI, headers), and each request comes from a single group. CI verifies it with a packet capture against the pinned Vector version.
- **One more check before sending**: only an integer `account_id` ≥ 1000 passes, because an empty string would render as partition 0, the platform partition. This is a second line of defense.
- **Per-tenant rate cap**: the gateway writes one audit row per request, those refused with 429 included, so one tenant flooding the gateway could fill the buffer all tenants share. Rows over the cap are dropped from the tenant copy only; `0:0` is never throttled.

The generator's inputs and outputs, how the header is written and the rate budgets are in the [specification](../design/tenant-log-isolation.en.md#platform-copy-and-tenant-copy).

### Token

Reuses ADR-404's federation JWT (RS256, 4-hour default lifetime, revoked set, gateway rate limiting as a compensating control) and adds the numeric claim `account_id`.

| Item | Approach | Reason |
|---|---|---|
| Issuance | tenant-api `POST /api/v1/federation/tokens` with `capability=logs` | no separate service; without `capability` a metrics token is issued |
| `account_id` claim | the tenant's AccountID (uint32) | the gateway reads the verified claim and writes it as a header |
| Capability separation | a logs token's `aud` is `tenant-federation-logs`; a metrics token's is `tenant-federation` | Envoy `jwt_authn` enforces audience natively, so a metrics token gets 403 on the log endpoint. Not "one token carrying several scope claims": `jwt_authn` does not understand such a claim, it would need a hand-written check, a weaker control point |

### Three layers of resource protection

Reuses ADR-404's three-layer split, but logs have no sample/series cap: the main protection is a **time-range limit**, and the gateway additionally enforces a **result-count limit** on `/select/logsql/query`.

#### Storage-backend query limits

The log store limits each query's time range and execution time, and how many queries run at once and how long they queue. The time-range limit rejects queries with no time filter or too wide a range and is the main protection for logs; the execution-time limit must be shorter than the gateway's 30-second timeout so the inner layer gives up first; the cap on queries running at once protects memory. The defaults are in the [specification](../design/tenant-log-isolation.en.md#storage-backend-query-limits).

#### Gateway rate limiting

Reuses ADR-404's per-IP, per-token and per-tenant rate limits and the cap on queries one token has in flight at once. The in-flight cap matters especially for logs: VictoriaLogs returns results while scanning and the slot is freed only when the response completes, so it bounds the long queries one token can hold open together.

Rate limits and the in-flight cap are both counted per Envoy instance: when the gateway autoscales, what one token is actually admitted is roughly the setting times the replica count (details in the [Tenant Metrics Federation Specification](../design/tenant-metrics-federation.en.md#gateway-verification-revocation-and-rate-limiting)). The cluster-level backstop is the storage backend's concurrency cap: however many gateway replicas there are, the number of queries actually executing at once is bounded. This mitigates; it does not cure. The defaults and the metric are in the [specification](../design/tenant-log-isolation.en.md#gateway-rate-limiting).

#### Query endpoint allowlist

VictoriaLogs query endpoints are allowed one by one by name, not by prefix; everything else (including `/select/logsql/tail`, `/insert/*` and any new endpoint) gets 403. The list and how paths are matched are in the [specification](../design/tenant-log-isolation.en.md#query-endpoint-allowlist).

`/tail` is deliberately not allowed: it is a live long-lived connection, the query execution-time limit does not bound a connection's lifetime, and it would hold a concurrency slot for a long time; querying audit logs needs no live follow.

**The `limit` cap.** `/query` without a `limit` returns every matching log in the time range; `field_values` and `stream_field_values` list every distinct value of a field, and `field_values?field=_msg` lists the log text itself. So the gateway caps their `limit`; the cap is configurable and shared by the three.

- **`/query` rejects rather than fills in or clamps**: filling in or clamping would hand the tenant a truncated result without its knowing, easily taken for a complete audit record; rejecting lets the requester decide to narrow the range or query in batches.
- **The other two endpoints fill in**: Grafana's VictoriaLogs data source can call `field_values` without a `limit`, and rejecting would break its variables and drop-downs. A truncated list of candidate values is acceptable; a truncated audit record is not.
- **Anything ambiguous is rejected**: the URL and the POST body are checked together; duplicate `limit`s and a body the gateway cannot read are rejected, leaving no room for the gateway and the log store to read different values.

What happens to each kind of request is in the [specification](../design/tenant-log-isolation.en.md#query-endpoint-allowlist).

### Audit

- **Data plane (who queried which logs)**: the gateway's access-log JSON, the same format as ADR-404, with `account_id` set (plus `token_id`, the LogsQL query, status code and duration). The aggregate metric is `tenant_log_query_requests_total`.
- **Control plane (who authorized what, what changed)**: token lifecycle is in the token-store ConfigMap; changes to AccountID allocations and visibility selections are in the state store's `state_write` audit log (see [ADR-300 §Audit](./300-runtime-state-lives-in-a-configmap-state-store.en.md)).

An abnormal rejection rate and the projection pipeline each have alerts; see the [specification](../design/tenant-log-isolation.en.md#audit).

## AccountID allocation rules

An AccountID is a tenant's partition number in the log store, a uint32. Two tenants holding the same number, or a new tenant getting an old tenant's number, is a cross-tenant leak, so allocation has one goal: **a number belongs to one tenant for life**.

**Who allocates, and when.** Only tenant-api allocates: on the spot when a tenant first gets a logs token, or when a platform admin numbers every tenant that has none yet in one go. A tenant that already has a number gets it back.

**How numbers are allocated.**

| Rule | Reason |
|---|---|
| **Monotonically increasing from 1000, never reused** | 0 is the platform partition (requests without an `AccountID` header land there), and 1–999 are reserved for the platform's own streams. If a number were given to a new tenant after offboarding while the old logs are still within retention, the new tenant would read the previous tenant's logs; so offboarding does not delete the allocation |
| **Recorded in the ledger** | the ledger `_account_registry.yaml` holds `next_account_id` (the next number to hand out) and the `tenant_id` → `account_id` allocation table, stored in tenant-api's state store (no git history; storage, write consistency and audit are covered in [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md)). Each allocation is computed against the latest ledger inside one compare-and-swap (compare the version, write only if it matches), so concurrent allocations neither duplicate nor lose a number |
| **No hash mapping** | hashing the string `tenant_id` into a uint32 (FNV-1a, for example) collides by the birthday paradox, and two tenants on one number is a leak. Numbers always come from the ledger; no external database is introduced: a ConfigMap is a cluster-native object, and the roughly 4 billion uint32 values are plenty |
| **Numeric claim in the JWT** | the gateway reads the claim directly and writes it as a header |

**What happens on a conflict.** Always refuse; never guess: a damaged ledger refuses allocation; a blank or missing ledger while conf.d already has tenants refuses allocation and refuses startup; a live logs token that disagrees with the ledger blocks startup; contradictory numbers met by the projection generator or by a restore refuse the whole result. The criterion for each and the two allocation entry points are in the [specification](../design/tenant-log-isolation.en.md#accountid-allocation-rules).

### What keeps it monotonic

The ledger cannot keep itself monotonic: the ledger and its backup both live in `tenant-api-state`, and applying an old backup rolls the counter and the allocation table back together, consistent with each other. So there is a separate witness that is not restored along with the ledger:

- **High-water mark**: the largest AccountID ever allocated, kept on the federation token-store ConfigMap (`tenant-federation-store`), not in the `tenant-api-state` that holds the ledger.
- **Reserve the mark first, then write the ledger.** The two writes land on different objects and cannot be made atomically; writing the mark first means a failure in between leaves the mark ahead, never behind. Writing the ledger first, a failed mark write followed by a rollback would look like "the mark is lagging" and be let through.
- **Before every allocation, and at startup**, the ledger is compared with the mark. When the last reservation never reached the ledger, the whole range is skipped before allocating and no number is ever re-issued; when the ledger went back to an earlier state, allocation is refused and startup is refused, until a restore merges it.

**Restoring a backup always goes through `tenant-api state restore`** (for the procedure and how other records are restored, see [ADR-300 §Backup and restore](./300-runtime-state-lives-in-a-configmap-state-store.en.md)), which merges the ledger rather than overwriting it: allocations are the union of the current ledger, the backup and live logs tokens; `next_account_id` only ever rises, and ends at least a safety margin above the backup's counter. The margin covers "both ConfigMaps restored together from the same backup": then the mark and the token records are just as old, numbers allocated after the backup are remembered nowhere, and the only safe move is to skip a whole range.

**On a platform that already has tenants, enabling federation for the first time takes an explicit `tenant-api state init-registry` to create the ledger.** Having no ledger is normal then, but the startup check cannot tell it from a lost ledger, so it refuses to start all the same, and the platform administrator decides. The command refuses while anything still shows an earlier allocation: a ledger with content, a high-water mark, or a live logs token carrying a number. No such sign does not prove nothing was ever allocated: the ledger and the token store may have been lost together while old logs remain, so the new ledger's `next_account_id` also skips a safety margin instead of starting at 1000.

The three situations of the comparison, the formula for `next_account_id` and a worked example are in the [specification](../design/tenant-log-isolation.en.md#what-keeps-it-monotonic).

### What these checks cannot stop

- **Direct edits of the ConfigMaps.** Someone who can edit `tenant-api-state` or the token-store ConfigMap directly can lower the counter or the mark, and none of the checks above notice. Who holds that permission is covered in [ADR-300 §RBAC boundary](./300-runtime-state-lives-in-a-configmap-state-store.en.md).
- **The mark takes the ledger as it is when the mark is first created.** A mark behind the ledger is only ever raised; a ledger already rolled back at that moment cannot be rescued by these checks.
- **The safety margin is an estimate.** When both ConfigMaps are restored together from the same backup, it is safe only if no more numbers were allocated after the backup than the margin.
- **A skipped tenant may change number.** When the ledger is rolled back by exactly one write, the tenant whose allocation was rolled away gets a new number at its next token request, and the old number stays reserved and is never re-issued. This is identity drift (one tenant with two AccountIDs over time; logs in the old partition are no longer queryable), not a leak.
- **The live-token comparison covers only tokens that have not expired.** Token records are kept only until the token expires, so a number whose tokens have all expired is outside the startup comparison.

## Consequences and known limitations

**What we get**

- Reuses the existing Envoy `jwt_authn` and the mode-switchable gateway, so little development.
- Isolation rests on the log store's native partitions plus the gateway overwriting the header at the edge, with no security risk from hand-written filtering.
- Platform operational logs and future application logs share the same isolation unit (AccountID) and the same query authorization; `ProjectID` separates the two at the storage layer.

**What it costs**

- Resource protection has to be recalibrated: LogsQL has no sample cap, so it relies on time range.
- Customer expectations: today tenants can query platform operational logs only, not their own application logs.
- Never reusing an AccountID is a discipline to keep for good; breaking it is a cross-tenant leak.
- The ingestion contract is a hard external dependency: the isolation guarantee is capped by the honesty of upstream stamping.
- A newly onboarded tenant with no audit records yet gets an empty result, not an error; the tenant guide has to say so.

**Known limitations**

- **The tenant copy cannot be turned on yet.** The `log-projection` subcommand the generator runs has not shipped in any tenant-api release, so the Vector chart's `logProjection.enabled` is off by default and the chart gives the generator image no default tag; enabling it without naming a tag fails to render. Until then a tenant's own partition holds nothing to query.
- **Tenant application logs are deferred.** A separate log-ingestion design must come first, stamping by namespace and meeting the contract and node-isolation hardening above; it will then reuse the same gateway mode and the ledger-generated mapping, with `ProjectID=1`. Application logs are far larger than audit rows, so the shared sink's buffer and the per-tenant rate cap must be re-estimated with it. Trigger: a contract makes "application log hosting and compliance audit" mandatory; or customers are willing to pay a value-added licence fee large enough to sustain storage expansion and the ongoing operating cost of a node-level collection architecture.
- **Stamping-failure detection sees only rows carrying a verified AccountID, and covers only the `federation_audit` category.** A tenant that never queries logs has no rows to count. A row projected into the **wrong** partition is not "landing in `0:0`" either; that side is guarded by the map coming straight from the ledger and the generator refusing contradictory numbers. When other categories open, the criterion has to be designed together with that category's trusted identity source.
- **Someone who can start a pod in the gateway's namespace with an owner name matching the gateway prefix writes rows that are stamped into whatever tenant partition they map to.** That is an existing risk, resting on the namespace-isolation premise of the log-ingestion contract.
- **Tenant isolation depends on Vector's `http` sink batching.** When upgrading Vector, the packet-capture test reruns in CI against the pinned version; if it turns red, the upgrade cannot go in.
- **VictoriaLogs' own partitioning is not verified by platform tests.** The gateway E2E verifies the headers the gateway sends, not VictoriaLogs' isolation on each endpoint.
- **`limit` covers only `/query`, `field_values` and `stream_field_values`.** The other allowlisted endpoints are bounded only by time range, execution time and VictoriaLogs' per-pipe memory budget, and can still return results keyed by log content. `/query`'s `offset` has no cap either.
- **The generator can read both input ConfigMaps in full.** A Role can narrow to a ConfigMap but not to a key, so the generator can read the whole state ConfigMap and every conf.d ConfigMap (conf.d may hold SMTP passwords and webhook URLs). This grant exists only on the generator's own pod.
- **The tenant copy is best effort and lags the configuration.** Rows are dropped when the buffer is full or a tenant exceeds its rate cap, while `0:0` still has every row; a changed mapping or selection waits for the next round of the generator and then of Vector.
- **The number of projected tenants is bounded by the ConfigMap's 1 MiB limit.** When every tenant ID has the maximum 63 characters, about 4,600 tenants no longer fit; tenants once projected and since removed still take space. Past the limit, new mappings do not take effect and the previous config stays.
- **Log categories cannot have different retention, and no single query spans `ProjectID`s.** Community VictoriaLogs has one global retention value and no multi-tenant query; once application logs open, longer retention requires a separate instance or the enterprise edition, and a tenant wanting both operational and application logs must query twice.
- **Single-pod log store.** `helm/victorialogs` defaults to one replica, sized for write volume. Tenant queries are an added read load, and the single pod is both a single point of failure and the scaling ceiling; re-estimate capacity and high availability before opening it to more tenants.

The numbers and details behind these, and the limitations that matter only to operations, are in the [specification](../design/tenant-log-isolation.en.md#consequences-and-known-limitations).

## Alternatives considered

### Reuse prom-label-proxy

prom-label-proxy parses **PromQL** and injects a metric-label matcher. VictoriaLogs' query API is **LogsQL**, an entirely different syntax, so prom-label-proxy in front of VictoriaLogs does not work. This is the easiest intuitive mistake to make.

### Hand-written LogsQL filter injection

"AND a `tenant_id:"X"` onto the query string": LogsQL has pipe stages and boolean logic (`OR`, `NOT`), and string concatenation is easily escaped by crafted syntax, leaking across tenants. This is the same landmine for which ADR-404 rejected hand-written endpoints. Rejected.

### Use vmauth for tenant routing

vmauth can inject an `AccountID` header, but it routes by a **static** `auth.yml` and cannot handle the JWTs tenant-api issues dynamically with a 4-hour expiry (rewriting `auth.yml` on every issuance is not feasible). The existing Envoy gateway already verifies JWTs and rewrites headers. Rejected.

There is a vmauth in front of the log store, but it does something else: it only decides **which platform component** may connect and which paths it may use (`helm/victorialogs`'s `auth.consumers` is a fixed handful of consumers); it does no tenant routing. The gateway is one consumer, connecting with its own credentials and allowed only `/select/`; tenant isolation still rests entirely on the `AccountID` the gateway injects:

```text
GET /select/logsql/query?query=...
Authorization: Basic <federation-gateway's credentials>   ← vmauth checks "this is the gateway"
AccountID: 1000                                           ← VictoriaLogs isolates tenants by this
ProjectID: 0
```

Setup is in [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §1.2.

### Apply the tenant's visibility selection at query time

Have the gateway return only the fields the tenant selected, so a change takes effect immediately. But the gateway only injects headers; doing this means rewriting or wrapping the tenant's LogsQL, the same landmine as hand-written LogsQL filter injection, and a missed filter returns exactly the fields the tenant chose not to keep. Rebuilding from the allowlist at write time fails by missing a field instead. Rejected.

### Hand-copied mapping, plus a startup comparison with the ledger

Operators copy the ledger's `tenant_id: AccountID` into the Vector chart's values, and an init container compares the copy with the ledger before Vector starts. Copying a wrong number (every number valid, just pointing at someone else) is the only human error that leaks across tenants, and the comparison can only catch it after the fact; it runs once at pod start, so if the ledger becomes available after Vector is ready, projection stays off; and it has to read the ledger exactly as tenant-api does, which in effect pins tenant-api's version into the Vector chart. Visibility selections would have to be copied too. Rejected.

### tenant-api writes the Vector config when it writes the ledger

tenant-api writes only its own records, and derived config is converted on the reading side; the reasons (two writes can end up inconsistent, and tenant-api would need more privilege) are in [ADR-300 §The control plane writes, the data plane reads](./300-runtime-state-lives-in-a-configmap-state-store.en.md). Besides, having a number does not mean "project it", so tenant-api would have to interpret the conf.d flag as well. Rejected.

### tenant-api serves the projection result from an internal endpoint

tenant-api copies conf.d once at startup and does not see later changes; it is deployed as a single replica, stopped before the new one starts, so nobody answers during an update; its TCP listener serves only health, ready and metrics. Rejected.

### The generator as a sidecar in every Vector pod

A pod has one service account, and Vector's `kubernetes_logs` source will not start without in-cluster credentials, so the Vector container would hold the permission to read the state and conf.d ConfigMaps too, and the passwords in conf.d would be readable on every node. Each pod would also hold its own record of numbers, gone when the pod is recreated. Rejected.

### One sink per tenant

Each sink's header would be a constant, so isolation would not depend on Vector's grouping. But each sink holds about 2.1 MB of memory, and the chart's 512Mi limit runs out of memory at about 230 tenants; with one shared sink, 2,500 tenants sending 3,000 events per second continuously were all delivered with a peak RSS of about 127 MB (measurement conditions in [the design comment on #4489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489#issuecomment-7438617926)). Rejected.

### Keep the mapping in a Vector enrichment table

Put tenant → AccountID in a Vector enrichment table (lookup data Vector loads from an external CSV file) and swap only the table, never the config. At evaluation time each tenant also had its own route output and sink; in testing, when the table and the config changed together Vector reloaded only the table and did not rebuild the topology, so the new tenant's sink never appeared. Instead the mapping is written into the same file as the config and replaced in one go. Rejected.

## Related

- [Tenant Log Isolation and Projection Specification](../design/tenant-log-isolation.en.md): the criteria, fields, defaults, examples, details of the limitations and code locations of this ADR.
- [ADR-404](./404-tenants-pull-their-own-metrics-back.en.md): tenants pull metrics back into their own systems; this ADR reuses its gateway, token and three layers of protection.
- [ADR-401](./401-multi-cluster-deployment.en.md): multi-cluster federation inside the platform.
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md): what tenant-api, which issues the tokens, is and how it writes configuration.
- [ADR-406](./406-detecting-a-silently-undone-federation-token-revocation.en.md): detecting tampering with revocation records, also using Vector and VictoriaLogs.
- [ADR-207](./207-configuration-split-into-immutable-configmaps.en.md): conf.d split into several immutable ConfigMaps.
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md): the state store that holds the ledger and visibility selections: write consistency, RBAC, audit, backup and restore.
- [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md): Vector/VictoriaLogs operations; [`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md): categories and fields visible to tenants; [`tenant-federation.en.md`](../integration/tenant-federation.en.md): tenant onboarding guide.
