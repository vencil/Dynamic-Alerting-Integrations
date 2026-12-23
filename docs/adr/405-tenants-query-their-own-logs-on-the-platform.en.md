---
title: "ADR-405: Tenants Query Their Own Logs on the Platform — The Platform Owns Query Authorization; Log Ingestion Is Bound by a Contract"
tags: [adr, federation, multi-tenant, logs, observability, security]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-405: Tenants Query Their Own Logs on the Platform — The Platform Owns Query Authorization; Log Ingestion Is Bound by a Contract

> **Language / 語言：** **English (Current)** | [中文](./405-tenants-query-their-own-logs-on-the-platform.md)

**Decision in brief**: tenants query their own logs in place on the platform rather than pulling them back into their own systems. Isolation uses the log store VictoriaLogs' native tenant partitions: every write and every query carries two headers, `(AccountID, ProjectID)`, and a query sees only that partition. The federation-gateway of [ADR-404](./404-tenants-pull-their-own-metrics-back.en.md) gains a `victorialogs` mode that takes the numeric claim `account_id` from the verified JWT and overwrites the `AccountID` header with it. The platform writes no query endpoint of its own and no LogsQL (VictoriaLogs' query language) filtering. AccountIDs are allocated monotonically by tenant-api and never reused. How logs get into the platform and get a trustworthy tenant identity stamped on them is a separate design; this ADR binds it with a verifiable contract.

What is open today is "the platform's operational logs **about this tenant**", namely its own federation query audit records; the generator that copies them into the tenant's partition has not shipped in a tenant-api release yet, so this is off by default (see Consequences and known limitations). Application logs from the tenant's own workloads are deferred (see Consequences and known limitations).

## Status

**Accepted** (2026-05-24)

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

"Should have carried a tenant identity" has a criterion that involves no guessing. Today only the gateway's `federation_audit` rows enter tenant partitions, and those rows have an `account_id` field: Envoy writes it into the audit JSON from the logs token's verified claim; metrics tokens have no such claim, so the field is empty. A row should enter a partition when it meets both conditions:

- `account_id` is valid: an integer from 1000 to 2³²−1, written as a JSON number or a plain decimal string (stricter than the gateway's check: the gateway also accepts `"1000.0"` and `"0x3E8"`, this does not);
- the request was actually forwarded to the log store (the audit row's `upstream` is set). A request the gateway answered itself, for example a 403 for a revoked token, read no logs and does not count.

A row meeting both conditions that did not enter a partition is wrong every single time; no comparison with history is needed. Vector taps a read-only check off the same events after the demux and counts two cases:

| `reason` | Condition | Usual cause |
|---|---|---|
| `not_projected` | a `federation_audit` row whose `tenant_id` is blank or not projected | the tenant already holds a logs token, but conf.d has not set `_log_projection: enable` yet |
| `origin_rejected` | the row was reclassified to `suspicious_audit` because its source pod does not match the gateway's workload name | a forged row; or a misconfigured name prefix that blocks the real gateway too, emptying every tenant partition |

Example (only `tenant-alpha → 1000` is projected; `tenant-gamma` holds 1002 in the ledger (tenant-api's record of which tenant holds which AccountID) but has not set the flag. Each row corresponds to one `stamp-miss:` test in `helm/vector/tests/projection_tests.yaml`):

```text
{"tenant_id":"tenant-alpha","account_id":"1000","status":200,"upstream":"10.42.7.13:9428"}   → into AccountID 1000, not counted
{"tenant_id":"tenant-gamma","account_id":"1002","status":200,"upstream":"10.42.7.13:9428"}   → only in 0:0, counted as not_projected
{"tenant_id":"tenant-gamma","account_id":"","status":200,"upstream":"10.42.7.13:9428"}       → a metrics-token row, not counted
{"tenant_id":"tenant-gamma","account_id":"1002","status":403,"upstream":null}                → answered by the gateway, not counted

vector_tenant_projection_stamp_missed_events_total{reason="not_projected"} 1
vector_tenant_projection_stamp_missed_events_total{reason="origin_rejected"} 0
```

Both `reason` counters appear at 0 as soon as Vector starts, so the very first row shows up as an increase. The alert fires on any increase within an hour; after a Vector pod is replaced, a new counter that is above 0 the moment it appears counts too. One row keeps it firing for an hour, so a tenant that queries rarely does not flap. Handling is in [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §8.7; what it cannot see is in Consequences and known limitations.

### Keep only allowlisted fields at write time

Platform operational logs contain infrastructure topology and are **not visible to tenants by default**.

- **Before** writing to a tenant partition, Vector rebuilds each row from scratch using only the allowlist `tenantProjectionKeepFields` (`helm/vector/values.yaml`); any field not on the list is left out. A denylist would fail: the gateway's audit JSON is merged whole into the event, the raw `message` string also carries every field (including the backend IP:port), and fields added later would silently ride along. `helm/vector/tests/projection_tests.yaml` feeds CI rows carrying all kinds of topology fields and asserts those fields are **absent** from the tenant copy.
- Only rows with `log_type=federation_audit` and a non-empty `tenant_id` that maps to an AccountID enter a tenant partition. `gateway_operational` (Envoy operational errors that belong to no tenant), JWT-verification failures and every other category stay in `0:0` forever. The catalogue of which categories and fields are visible to tenants is [`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md).
- Dropping at write time means **it cannot be undone afterwards**: changing the allowlist affects only rows written later. That is acceptable for topology fields tenants were never meant to see. Stripping fields at query time could be changed at any moment, but puts the risk of a missed filter on the query path, so it is not used.

The allowlist and catalogue are **governance**, not a security boundary: cross-tenant isolation comes entirely from VictoriaLogs' partitions, and what a tenant can query always equals the rows in its own partition.

### Tenant-selected visibility subset

The platform curates which fields may enter a tenant partition (previous section); the tenant then chooses which of them its copy keeps. For example, a tenant that does not want its own query text (`query`) kept in the partition, readable by every holder of its tokens, simply leaves it out.

- **Where it is stored**: tenant-api's state store (see [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md)), one record per tenant, `_log_visibility.<tenant>.yaml`. Read and written through `GET`/`PUT /api/v1/tenants/{id}/federation/log-visibility`; `PUT` requires admin on that tenant, the same bar as issuing a federation token.
- **Selectable fields**: `tenantProjectionKeepFields` minus four always-kept fields: `tenant_id` and `log_type` (the partition's identity, also stream fields), `timestamp` (event time) and `log_event_id` (the join key on-call uses to find the full row in `0:0`). The four are listed in `tenantProjectionAlwaysVisibleFields`, and overriding them fails the chart render: tenant-api offers tenants every other field, so changing this set would silently override tenants' selections without tenant-api knowing. `status` is a stream field yet can be dropped; rows written after dropping it carry no such stream label and are not found by filtering on `status`.
- **Unreadable input never becomes "every field"**: the widest selection is "back to the default", so tenant-api refuses fields outside the selectable list, duplicates and always-kept fields, and any request a lenient parser might read as `fields: null` (no `fields` key, a misspelled or differently-cased key, extra keys, data after the object). Returning to the default must be written explicitly as `{"fields": null}`. A stored record missing the `fields` key, carrying an unknown key or blank is treated as damaged, and `GET` returns 500.
- **No selection means the platform default**: no record, or `fields: null`, keeps every field the platform curates, including fields added later. `fields: []` keeps only the four always-kept fields.
- **Enforced at write time**: the generator that produces the Vector config (see Platform copy and tenant copy) reads each tenant's selection with tenant-api's own parser and fills the tenant → fields map in the config; a damaged record, or one listing a field outside the selectable list, means nothing is written and the previous config stays. When the projection rebuilds each row it still walks only `tenantProjectionKeepFields`; a field not in the selection is not copied, and the rebuilt `message` is made only of the fields kept. A field outside the allowlist has no path into the copy through a selection. The cost is the same as the previous section: a changed selection affects only rows written afterwards.

**Example**: tenant `tenant-beta` (AccountID 1001) keeps only `status` and `path`.

```text
# 1. The tenant's selection (tenant-api)
PUT /api/v1/tenants/tenant-beta/federation/log-visibility
{"fields": ["status", "path"]}

# 2. The two maps the generator fills into the Vector config
account_map = {"tenant-alpha":1000,"tenant-beta":1001}
visible_map = {"tenant-beta":["status","path"]}

# 3. An audit row written by the gateway
{"tenant_id":"tenant-beta","token_id":"tok-b","method":"GET","path":"/select/logsql/query",
 "query":"_time:5m secret-term","status":200,"duration_ms":7,"upstream":"10.42.7.13:9428","response_flags":"-"}
```

The row written to tenant-beta's partition has only `tenant_id`, `log_type`, `log_event_id`, `timestamp`, `status` and `path`, plus a `message` rebuilt from the projected fields; the `account_id` the projection injects is used for validation, rate limiting and rendering the `AccountID` header, and the sink removes it before the write, so it is not stored as a field of the row, though `message` carries its value. `query`, `method`, `token_id`, `duration_ms` and `response_flags` are absent, and neither `secret-term` nor `tok-b` appears in `message`. `upstream` is not on the allowlist and never appears. The platform copy in `0:0` keeps every field. These inputs and assertions are the `tenant-beta's visibility selection narrows its copy` test in `helm/vector/tests/projection_tests.yaml`; step 2 is verbatim from the config tenant-api's `log-projection render` fills in for the fixed test data (`helm/vector/tests/projection-fixture/`).

### Platform copy and tenant copy

A tenant partition is not the `0:0` data moved elsewhere; **two copies are written**: the platform still needs a complete cross-tenant audit view.

- **Full platform copy**: every category and every field still goes to `0:0`.
- **Sanitized tenant copy**: qualifying audit rows are sanitized and written to the matching `AccountID:X` (`ProjectID=0`). A tenant only has history from the moment projection started; nothing is backfilled.
- **Join key**: **before** sanitizing, Vector injects `log_event_id` (a UUIDv7, a time-ordered random identifier) into every row, and both copies carry it. When on-call gets a tenant's screenshot, they use it to find the full row back in `0:0`.
- **Rollback**: projection is an additive layer. Turning off a tenant's `_log_projection` stops writes to its partition after the next read; turning off the chart's `logProjection` returns Vector to a config with no tenant projection. `0:0` is unaffected either way; data already in a tenant partition ages out with retention (VictoriaLogs cannot delete single entries).

**The projected tenants and the mapping are generated from the ledger.** A tenant is projected when the ledger holds its AccountID **and** conf.d sets `_log_projection: enable`: the ledger numbers tenants and never takes the number back on offboarding, so "has a number" does not mean "project it". A `tenant_id` with no match stays in `0:0` only.

- **Who generates it**: a separate generator, a one-replica Deployment in Vector's release namespace (`<vector>-log-projection`, the old pod stopped before the new one starts) running `tenant-api log-projection run`. Periodically (every 30 seconds by default) it reads, read-only through the Kubernetes API, the ledger and visibility records (tenant-api's state ConfigMap) and conf.d. conf.d may be split into several ConfigMaps named by content hash ([ADR-207](./207-configuration-split-into-immutable-configmaps.en.md)), so the generator first reads the exporter's index ConfigMap (`threshold-config-index`, listing the names of the ConfigMaps the exporter mounts) and then each ConfigMap on that list. The ledger and visibility records are read with tenant-api's own parsers, conf.d with threshold-exporter's loader, so each input has exactly one reading.
- **Permissions**: the generator has its own service account with exactly three grants: `get` on the state ConfigMap (a Role the Vector chart creates); `get` on the index and the names it lists (a Role the threshold-exporter chart creates, because only the chart that mounts them can write those names); and `get` and `update` on the one output ConfigMap in its own namespace (`<vector>-projection`). The Vector DaemonSet's service account reads no ConfigMap.
- **What it produces**: the chart renders the Vector config as a template; all VRL (Vector's transformation language) and routing conditions live in the template, and tenant data sits in placeholders (two maps: tenant → AccountID and tenant → selected fields). The generator only fills in data and writes no logic; one more tenant is one more entry in the maps.
- **Where it writes**: the result goes into the output ConfigMap's `vector.yaml`; the same write also updates `accounts.json` (every tenant → AccountID pair written so far) and the annotation `dynamic-alerting.io/log-projection-config-hash`. The write is an Update against the resourceVersion read, which is a compare-and-swap (compare the version, write only if it matches); a result identical to what is stored is not written. The chart renders this ConfigMap without data, so `helm upgrade` or a GitOps sync does not overwrite what the generator wrote.
- **How it takes effect**: every Vector pod mounts the output ConfigMap whole as the `/etc/vector` directory (not with subPath: a file mounted with subPath is never updated with the ConfigMap) and checks it every `logProjection.watchPollIntervalSeconds` (15 seconds by default) with `--watch-config-method=poll`. A change therefore takes the generator's interval, plus the kubelet's ConfigMap sync delay (about a minute), plus one poll interval.
- **How to confirm Vector loaded it**: Vector refuses to load an invalid new config, keeps running the old one, and exports no failure counter, so hashes are compared. The generator fills the first 16 hex characters of the whole config's SHA-256 into the template's `__DA_CONFIG_HASH__`; every Vector pod exports `vector_projection_config_info{config_hash}` (the config it runs), and the generator exports `da_log_projection_config_info{config_hash}` (the config in the ConfigMap). When a pod has had no series carrying the generator's hash for 10 minutes straight, `LogProjectionConfigNotLoaded` fires. The comparison reads Vector's metrics, so `logProjection.enabled` requires `metrics.enabled`; without it the chart render fails.
- **Which way it fails**: when an input cannot be read or used, nothing is written and the previous config stays; when a tenant's number in the result differs from the one recorded in `accounts.json`, or a number is recorded as another tenant's, the whole result is refused (the ledger never changes like that; seeing it means what was read is not the ledger). Only when the output ConfigMap holds no config yet and no input is usable is a config with no tenant written (only `0:0`). While the generator is down, every Vector pod keeps running the last config. Each of these cases has a `LogProjection*` alert.

**All tenants share one sink, and the header is rendered per event** (a sink is Vector's output stage). The tenant copy goes through `tenant_valid` (passes only an integer `account_id` ≥ 1000) and `tenant_fair` (a per-tenant rate cap) into one `http` sink, `vl_tenant`, which writes VictoriaLogs' jsonline endpoint; the `AccountID` header is rendered from each event's `account_id`, and `account_id` itself is not stored as a field of the row.

- **No mixed batches**: Vector's `http` sink groups events into batches by the rendered (URI, headers), and each request comes from a single group. `tests/shared/test_vector_tenant_sink_headers.py` verifies it with a packet capture against the pinned Vector version: rows of two tenants sent interleaved produce two requests, one with `AccountID: 01000` whose rows all belong to 1000 and one with `AccountID: 01001`; rows whose `account_id` is `""`, `999`, the string `"1005"`, an object or a boolean produce no request at all.
- **The header is `0` followed by the account number** (for example `01008`): Vector does not accept a header that is a template of nothing but an event field, and a literal prefix avoids its `dangerously_*` switch; VictoriaLogs parses the value as decimal, so `01008` is 1008. `account_id` goes into the header verbatim and an empty string would render as `0` and land in `0:0`, so `tenant_valid` passes only ledger-shaped values as a second line of defense.
- **Per-tenant rate cap**: the gateway writes one audit row per request, those refused with 429 included, so one tenant flooding the gateway could fill the buffer all tenants share. `tenant_fair` gives each `account_id` and row class a budget of `tenantProjectionRatePerTenant` (640 by default). Vector's throttle is a GCRA token bucket: a burst of 640 rows, then one row back every 60 s ÷ 640 (about 93.75 ms). The default is the most **one** gateway release admits per tenant: (burst 20 + 60 refilled per minute) × at most 8 Envoy replicas; with one gateway release for metrics and one for logs, multiply by the number of releases (640 × 2 = 1280). Each tenant has two budgets, one for rows the gateway marked `admitted` (past its per-tenant rate limiter) and one for refused rows, so a refused flood does not crowd out admitted requests' rows; the cost is a worst case of twice the budget per tenant. Budgets count Vector's processing time, so a backlog read at once after downtime can still exceed them. Rows over the cap are dropped from the tenant copy only; `0:0` is never throttled. `tests/helm/test_vector_tenant_throttle_parity.py` compares the two charts' defaults.

### Token

Reuses ADR-404's federation JWT (RS256, 4-hour default lifetime, revoked set, gateway rate limiting as a compensating control) and adds the numeric claim `account_id`.

| Item | Approach | Reason |
|---|---|---|
| Issuance | tenant-api `POST /api/v1/federation/tokens` with `capability=logs` | no separate service; without `capability` a metrics token is issued |
| `account_id` claim | the tenant's AccountID (uint32) | the gateway reads the verified claim and writes it as a header |
| Capability separation | a logs token's `aud` is `tenant-federation-logs`; a metrics token's is `tenant-federation` | Envoy `jwt_authn` enforces audience natively, so a metrics token gets 401 on the log endpoint. Not "one token carrying several scope claims": `jwt_authn` does not understand such a claim, it would need a hand-written check, a weaker control point |

### Three layers of resource protection

Reuses ADR-404's three-layer split, but logs have no sample/series cap: the main protection is a **time-range limit**, and the gateway additionally enforces a **result-count limit** on `/select/logsql/query`.

#### Storage-backend query limits

`helm/victorialogs` defaults, rendered as VictoriaLogs `-search.*` flags:

```yaml {.quote src="helm/victorialogs/values.yaml"}
search:
  # ...
  maxQueryTimeRange: "7d"
  # ...
  maxQueryDuration: "25s"
  # ...
  maxConcurrentRequests: 6
  # ...
  maxQueueDuration: "10s"
```

`maxQueryTimeRange` rejects queries with no time filter or too wide a range and is the main protection for logs; `maxQueryDuration` must be shorter than the gateway's 30-second timeout so the inner layer gives up first; `maxConcurrentRequests` caps how many queries run at once, protecting memory; `maxQueueDuration` caps queueing while concurrency is full.

#### Gateway rate limiting

Reuses ADR-404's per-IP, per-token and per-tenant rate limits and the cap on queries one token has in flight at once (4 per gateway instance by default; over the cap gets 429, recorded as `rate_limited`). The in-flight cap matters especially for logs: VictoriaLogs returns results while scanning and the slot is freed only when the response completes, so it bounds the long queries one token can hold open together. The gateway's audit-metrics sidecar also produces `tenant_log_query_requests_total{account_id,project_id,status}`.

Rate limits and the in-flight cap are both counted per Envoy instance: when the gateway autoscales to 2–8 replicas, what one token is actually admitted is roughly the setting times the replica count (details in ADR-404). The cluster-level backstop is the storage backend's `maxConcurrentRequests`: however many gateway replicas there are, the number of queries actually executing at once is bounded. This mitigates; it does not cure.

#### Query endpoint allowlist

VictoriaLogs query endpoints are allowed one by one by name, not by prefix. `helm/federation-gateway`'s `victorialogs.allowedEndpoints` allows by default, under `/select/logsql/`: `query`, `hits`, `facets`, `stats_query`, `stats_query_range`, `streams`, `stream_ids`, `stream_field_names`, `stream_field_values`, `field_names`, `field_values`; everything else (including `/select/logsql/tail`, `/insert/*` and any new endpoint) gets 403. Matching allows only one extra trailing slash; sub-paths and similarly named sibling endpoints are blocked. Paths are normalized before routing (including decoding `%2F`), so variants such as `/select/logsql%2Fquery` cannot get around the allowlist.

`/tail` is deliberately not allowed: it is a live long-lived connection, `maxQueryDuration` does not bound a connection's lifetime, and it would hold a concurrency slot for a long time; querying audit logs needs no live follow.

**The `limit` cap.** `/query` without a `limit` returns every matching log in the time range; `field_values` and `stream_field_values` list every distinct value of a field, and `field_values?field=_msg` lists the log text itself. VictoriaLogs treats a missing, empty or `0` `limit` on all three as "no limit". So the gateway caps their `limit` at `victorialogs.maxQueryLimit` (default `1000`, shared by the three):

| Request | `/query` | `field_values`, `stream_field_values` |
|---|---|---|
| Exactly one `limit`, a decimal integer from `1` to the cap | forwarded as is | forwarded as is |
| No `limit`, or one all-`0` `limit` in the URL | `400` | rewritten to `limit=<cap>` in the URL, then forwarded |
| `limit=0` in the POST body | `400` | `400` |
| Empty, negative, signed, non-integer, above the cap | `400`, body states the cap | `400` |
| `limit` appears two or more times (URL and POST body together; a percent-encoded name such as `%6Cimit` counts) | `400` | `400` |
| POST body not `application/x-www-form-urlencoded`, or carrying `Content-Encoding` | `415` | `415` |

- **`/query` rejects rather than fills in or clamps**: filling in or clamping would hand the tenant a truncated result without its knowing, easily taken for a complete audit record; rejecting lets the requester decide to narrow the range or query in batches.
- **The other two endpoints fill in**: Grafana's VictoriaLogs data source calls `field_values` without a `limit` when a variable's limit is `0` or unset; rejecting would break those variables and drop-downs. A truncated list of candidate values is acceptable; a truncated audit record is not. The value is filled into the URL: VictoriaLogs reads the URL when the body has no `limit`, so the log store sees only one `limit`. A `limit=0` in the body would override the URL value, and the gateway does not rewrite bodies, so that case is rejected.
- **The POST body is checked too**: when VictoriaLogs reads parameters, a POST form body takes precedence over the URL. Checking only the URL would let "small `limit` in the URL, large `limit` in the body" through. The check is a Lua filter (`files/query_limit.lua`) placed after body buffering and before the per-token in-flight cap (a request it rejects takes no slot); a body the gateway cannot read is rejected, leaving no room for the gateway and the log store to read different values. Duplicate `limit`s are rejected for the same reason: different parsers may take the first or the last.
- **`| limit N` in the query text need not be checked**: VictoriaLogs appends the request's `limit` after all of the tenant's own pipes, so a tenant's `| limit` can only make results smaller.
- A rejected request is still written to the audit log and counted in `tenant_log_query_requests_total{status="bad_request"}`.

### Audit

- **Data plane (who queried which logs)**: the gateway's access-log JSON, the same format as ADR-404, with `account_id` set (plus `token_id`, the LogsQL query, status code and duration). The aggregate metric is `tenant_log_query_requests_total`.
- **Control plane (who authorized what, what changed)**: token lifecycle is in the token-store ConfigMap; changes to AccountID allocations and visibility selections are in the state store's `state_write` audit log (see [ADR-300 §Audit](./300-runtime-state-lives-in-a-configmap-state-store.en.md)).
- `TenantLogQueryRejectionRateAnomaly` (`warning`): one AccountID's rejected share over 10 minutes exceeds 50% and its rejection rate exceeds about once a minute, for 15 minutes. Audit rows carry only the numeric `account_id`, not a tenant name, so unlike ADR-404's alert it cannot be narrowed to still-existing tenants with `tenant_metadata_info`; a rate floor keeps an idle tenant's one-off anomaly from firing it.
- The projection pipeline has its own alerts: `TenantProjectionMappingErrors` (rows dropped by an execution error while sanitizing), `TenantProjectionStampMissing` and others; handling is in [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §8.

## AccountID allocation rules

An AccountID is a tenant's partition number in the log store, a uint32. Two tenants holding the same number, or a new tenant getting an old tenant's number, is a cross-tenant leak, so allocation has one goal: **a number belongs to one tenant for life**.

**Who allocates, and when.** Only tenant-api allocates, through two entry points:

- When a tenant first gets a logs token (`POST /api/v1/federation/tokens`, `capability=logs`), tenant-api first resolves its AccountID, allocating one on the spot if it has none, and then signs the token. The caller needs admin on that tenant, and the tenant must be declared in conf.d. A tenant that already has a number gets it back, and nothing is written.
- A platform admin (a `*` admin not limited to an organization) uses `POST /api/v1/federation/accounts/backfill` to number every conf.d tenant that has none yet, in one write; tenants are numbered in tenant-id order, and a re-run allocates nothing.

**How numbers are allocated.**

| Rule | Reason |
|---|---|
| **Monotonically increasing from 1000, never reused** | 0 is the platform partition (requests without an `AccountID` header land there), and 1–999 are reserved for the platform's own streams. If a number were given to a new tenant after offboarding while the old logs are still within retention, the new tenant would read the previous tenant's logs; so offboarding does not delete the allocation |
| **Recorded in the ledger** | the ledger `_account_registry.yaml` holds `next_account_id` (the next number to hand out) and the `tenant_id` → `account_id` allocation table, stored in tenant-api's state store (no git history; storage, write consistency and audit are covered in [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md)). Each allocation is computed against the latest ledger inside one compare-and-swap, so concurrent allocations neither duplicate nor lose a number |
| **No hash mapping** | hashing the string `tenant_id` into a uint32 (FNV-1a, for example) collides by the birthday paradox, and two tenants on one number is a leak. Numbers always come from the ledger; no external database is introduced: a ConfigMap is a cluster-native object, and the roughly 4 billion uint32 values are plenty |
| **Numeric claim in the JWT** | the gateway reads the claim directly and writes it as a header |

**What happens on a conflict.** Always refuse; never guess:

- When reading the ledger, any allocated number at or above `next_account_id`, below 1000, or held by two tenants marks the ledger as damaged, and allocation is refused.
- When the ledger is blank or missing while conf.d already has tenants, allocation is refused, and startup is refused.
- At startup, live logs tokens are compared: a token whose `account_id` is at or above `next_account_id`, whose tenant the ledger does not have, or whose number differs from the ledger's allocation for that tenant, blocks startup.
- When the projection generator finds a tenant's number in its result differs from what it wrote before, it refuses the whole result (see Platform copy and tenant copy).
- Restoring a backup goes through a `tenant-api state restore` merge; one tenant holding different numbers in two places, or one number held by two tenants, refuses the whole restore (see the next section).

### What keeps it monotonic

The ledger cannot keep itself monotonic: the ledger and its backup both live in `tenant-api-state`, and applying an old backup rolls the counter and the allocation table back together, consistent with each other. So there is a separate witness that is not restored along with the ledger:

- **High-water mark**: the largest AccountID ever allocated, kept in the annotation `tenant-api.vibe/account-id-high-water` on the federation token-store ConfigMap (`tenant-federation-store`), with `…-base` beside it recording the ledger's `next_account_id` at the time of the reservation. An annotation rather than a data key, because federation-gateway mounts that ConfigMap's data whole into its pod.
- **Reserve the mark first, then write the ledger.** The two writes land on different objects and cannot be made atomically; writing the mark first means a failure in between leaves the mark ahead, never behind. Writing the ledger first, a failed mark write followed by a rollback would look like "the mark is lagging" and be let through.
- **Before every allocation, and at startup**, the ledger's `next_account_id` is compared:

  | Situation | Meaning | Action |
  |---|---|---|
  | above the mark | the ledger covers every number allocated | proceed; a lagging mark is raised |
  | between base and the mark | the last reservation never reached the ledger: its write failed, or exactly that write was rolled back. One backfill is one reservation | skip the whole range, then allocate; no number is ever re-issued |
  | below base | the ledger went back to an earlier state | refuse to allocate, refuse to start, until merged with `tenant-api state restore` |

  A tenant that already has a number still gets it.

**Restoring a backup always goes through `tenant-api state restore`** (for the procedure and how other records are restored, see [ADR-300 §Backup and restore](./300-runtime-state-lives-in-a-configmap-state-store.en.md)), which merges the ledger rather than overwriting it: allocations are the union of the current ledger, the backup and live logs tokens. `next_account_id` is the largest of the following and only ever rises: the current counter, the backup's counter plus a safety margin, the largest number in the union + 1, and the mark + 1. The default margin is twice the number of conf.d tenants, at least 10000, and can be set with `--account-id-margin`. It covers "both ConfigMaps restored together from the same backup": then the mark and the token records are just as old, numbers allocated after the backup are remembered nowhere, and the only safe move is to skip a whole range (etcd uses `--bump-revision` when restoring a snapshot to jump the revision far ahead, for the same problem). The margin is added to the backup's counter, so restoring the same backup twice changes nothing the second time. When the ledger is blank but the mark survives (a reinstall), `state restore --no-backup` merges only the current ledger, the tokens and the mark.

**Example**:

```text
# Current ledger              # Backup from a week ago
next_account_id: 1002      next_account_id: 1001
allocations:               allocations:
  t-a: 1000                  t-a: 1000
  t-b: 1001
# High-water mark: 1001 (ledger next was 1001 at the reservation)
```

- After the backup is put back with `kubectl apply`, the ledger's `next_account_id` becomes 1001, equal to the mark's base, so it is "the last reservation never reached the ledger": the next tenant to ask for a logs token, `t-c`, gets 1002, skipping 1001, and cannot read `t-b`'s logs. If the backup is older still (its counter below base), every allocation is refused until a restore.
- Merged with `state restore` instead (default margin 10000): the ledger keeps `t-b: 1001`, `next_account_id` becomes 11001, and `t-c` gets 11001.

These numbers are checked one by one by `TestADR405Example` in `components/tenant-api/internal/federation/account/highwater_test.go`.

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

- **Stamping-failure detection sees only rows carrying a verified AccountID.** So: a tenant that never queries logs has no rows to count; rows from the same tenant's metrics token are not counted; a row projected into the **wrong** partition (Vector stamps from the map, not the claim) is not "landing in `0:0`"; that side is guarded by the map coming straight from the ledger and the generator refusing contradictory numbers. Projection VRL errors, the generator keeping an old config and the tenant sink dropping a batch each have their own alerts. It covers only the `federation_audit` category; when other categories open, the criterion has to be designed together with that category's trusted identity source. Forging `account_id` causes at most a false alarm (stamping looks only at `tenant_id` and the map); but someone who can start a pod in the gateway's namespace with an owner name matching the gateway prefix writes rows that are stamped into whatever tenant partition they map to; that is an existing risk, resting on the namespace-isolation premise of the log-ingestion contract. Rows with no verified identity that map to no AccountID are detected only by `TenantProjectionFanoutDiscardSpike` as "above three times its own one-day average", so a small or long-standing gap is absorbed into the baseline and never fires.
- **`limit` covers only `/query`, `field_values` and `stream_field_values`.** The other allowlisted endpoints are bounded only by time range, execution time and VictoriaLogs' per-pipe memory budget, and can still return results keyed by log content: `stats_query` and `stats_query_range` grouped `by (_msg)` give one row per distinct log text; `hits` with `field=_msg` gives one time series per distinct log text; `facets`' per-field value count and length defaults can be raised by request parameters; `streams` and `stream_ids` return everything without a `limit`; `field_names` and `stream_field_names` return field names only.
- **`/query`'s `offset` has no cap.** The number of results still does not exceed `limit`, but VictoriaLogs rewrites `offset X | limit Y` into a sort of the first X+Y entries, so a very large `offset` spends sort memory.
- **`| limit` in the query text cannot raise the cap, and that rests on VictoriaLogs' behavior.** The gateway E2E uses a mock log store and cannot verify "the request's `limit` is the last pipe"; re-confirm it against the source when upgrading VictoriaLogs.
- **VictoriaLogs' own partitioning is not verified by platform tests.** The gateway E2E (`tests/federation-e2e/test_victorialogs_e2e.py`) verifies the headers the gateway sends, not VictoriaLogs' isolation on each endpoint.
- **Mapping and selection changes are delayed.** The generator reads only at intervals, and after a write there is still the kubelet sync and Vector's next check; when inputs cannot be read the previous config stays. `GET` returns the tenant's selection, not what Vector applies right now.
- **The generator can read both input ConfigMaps in full.** A Role can narrow to a ConfigMap but not to a key, so the generator can read the whole state ConfigMap and every conf.d ConfigMap (conf.d may hold SMTP passwords and webhook URLs). This grant exists only on the generator's own pod.
- **The number of projected tenants is bounded by the ConfigMap's 1 MiB limit.** With the chart's default template the config itself is about 50 KB; each projected tenant adds one entry to each of the two maps, about 142 B for a 63-character tenant ID, plus about 71 B in `accounts.json` (which records every tenant **ever** projected and keeps it after offboarding). With the longest IDs, about 4,600 tenants no longer fit; tenants with a visibility selection add the names of the selected fields. Above 85%, `LogProjectionOutputNearLimit` fires; above the limit the generator refuses that result and the previous one stays in force.
- **Tenant isolation depends on Vector's `http` sink batching.** When upgrading Vector, `tests/shared/test_vector_tenant_sink_headers.py` reruns in CI against the pinned version; if it turns red, the upgrade cannot go in.
- **The tenant copy is best effort.** The shared sink's buffer (`tenantProjectionBufferTotalEvents`, all tenants together, 10,000 events by default) drops the newest rows when full, without back-pressuring `0:0`; rows over the per-tenant rate cap are dropped too. `0:0` still has every row.
- **On a fresh install, Vector waits for the generator's first write.** While the output ConfigMap has no `vector.yaml`, Vector finds no config, exits and restarts until the generator writes. Later, if the generator cannot start, Vector keeps running the last config, but tenant partitions stop following the ledger and conf.d (`LogProjectionGeneratorStuck` fires).
- **The tenant copy cannot be turned on yet.** The `log-projection` subcommand the generator runs has not shipped in any tenant-api release, so the Vector chart's `logProjection.enabled` is off by default and the chart gives the generator image no default tag; enabling it without naming a tag fails to render. Until then a tenant's own partition holds nothing to query.
- **The generator's tenant-api image is pinned separately.** It needs bumping only when the generator or the record formats change; a ledger schema newer than it, or a visibility record with a key it does not know, is refused and the previous config stays.
- **Fields can be selected, log categories cannot.** The platform curates only `federation_audit` today, so selecting categories would mean "everything or no projection".
- **tenant-api's selectable list mirrors the chart's default allowlist.** `components/tenant-api/internal/federation/logvis/logvis_test.go` compares the two. If a deployment overrides `tenantProjectionKeepFields`: an added field cannot be selected (it is still visible with no selection); a removed field is not copied even if it is in a tenant's selection.
- **Tenants can set visibility only by calling the API directly.** The portal has no screen for it.
- **Orphan detection does not cover visibility records.** Delete them by hand on offboarding (see the offboarding runbook).
- **Tenant application logs are deferred.** A separate log-ingestion design must come first, stamping by namespace and meeting the contract and node-isolation hardening above; it will then reuse the same gateway mode and the ledger-generated mapping, with `ProjectID=1`. Application logs are far larger than audit rows, so the shared sink's buffer and the per-tenant rate cap must be re-estimated with it. Trigger: a contract makes "application log hosting and compliance audit" mandatory; or customers are willing to pay a value-added licence fee large enough to sustain storage expansion and the ongoing operating cost of a node-level collection architecture.
- **Log categories cannot have different retention.** Community VictoriaLogs' `-retentionPeriod` is one global value (`helm/victorialogs` defaults to 30 days); application logs that need longer retention require a separate instance or the enterprise edition.
- **No single query across `ProjectID`s.** VictoriaLogs has no multi-tenant query ([VictoriaLogs#492](https://github.com/VictoriaMetrics/VictoriaLogs/issues/492)); a tenant wanting both operational and application logs must query twice.
- **Single-pod log store.** `helm/victorialogs` defaults to one replica, sized for write volume. Tenant queries are an added read load, and the single pod is both a single point of failure and the scaling ceiling; re-estimate capacity and high availability before opening it to more tenants.
- **Rate limits and the per-token in-flight cap both multiply with replicas** (see Gateway rate limiting). If they keep triggering, evaluate a global count backed by Redis.
- Query-metric cardinality, one set per AccountID, grows with the number of tenants; reduce it with recording rules when needed.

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

- [ADR-404](./404-tenants-pull-their-own-metrics-back.en.md): tenants pull metrics back into their own systems; this ADR reuses its gateway, token and three layers of protection.
- [ADR-401](./401-multi-cluster-deployment.en.md): multi-cluster federation inside the platform.
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md): what tenant-api, which issues the tokens, is and how it writes configuration.
- [ADR-406](./406-detecting-a-silently-undone-federation-token-revocation.en.md): detecting tampering with revocation records, also using Vector and VictoriaLogs.
- [ADR-207](./207-configuration-split-into-immutable-configmaps.en.md): conf.d split into several immutable ConfigMaps.
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md): the state store that holds the ledger and visibility selections: write consistency, RBAC, audit, backup and restore.
- [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md): Vector/VictoriaLogs operations; [`log-visibility-2tier-catalogue.md`](../internal/log-visibility-2tier-catalogue.md): categories and fields visible to tenants; [`tenant-log-query.md`](../integration/tenant-log-query.md): tenant onboarding guide.
- Implementation: `helm/federation-gateway/` (`files/revoked_check.lua`, `files/query_limit.lua`, `files/envoy.yaml`), `helm/vector/` (the tenant projection template and stamp check in `templates/configmap.yaml`, `templates/deployment-log-projection.yaml`, `templates/configmap-log-projection.yaml`, `templates/rbac-log-projection.yaml`, `tests/projection_tests.yaml` and `tests/projection-fixture/`), `helm/victorialogs/`, `rule-packs/rule-pack-platform.yaml`, `components/tenant-api/internal/federation/` (`account/` allocation, `logprojection/` generator, `logvis/` visibility selection), `components/tenant-api/internal/handler/federation/`, `components/tenant-api/cmd/server/` (`logproj_cmd.go`, `state_cmd.go`).
