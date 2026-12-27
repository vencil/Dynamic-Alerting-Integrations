---
title: "Tenant Log Isolation and Projection Specification"
tags: [architecture, federation, multi-tenant, logs, security, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Tenant Log Isolation and Projection Specification

> **Language / 語言：** [中文](./tenant-log-isolation.md) | **English (Current)**

> ← [Back to main doc](../architecture-and-design.en.md)

When tenants query their own logs on the platform: how audit rows enter a tenant partition, which queries the gateway refuses, and how AccountIDs are allocated and restored. The criteria, fields, defaults and examples are here. **What was decided and why** is in [ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.en.md).

Section names are those of ADR-405: where a code comment says "ADR-405 §平台副本與租戶副本" (Platform copy and tenant copy), the decision is in that section of the ADR and the details in the section of the same name here. Tenant partition isolation, Validate AccountID before injection, Keep only allowlisted fields at write time, Token and What these checks cannot stop are in the ADR only.

Operating steps and alert handling are in the [log platform runbook](../internal/platform-log-aggregation-runbook.md), and how a tenant uses it is in the [tenant log query guide](../integration/tenant-log-query.md) (both in Chinese).

## The log-ingestion contract

Detected stamping failures are reported by the alert `TenantProjectionStampMissing`. Today only the gateway's `federation_audit` rows enter tenant partitions, and those rows have an `account_id` field: Envoy writes it into the audit JSON from the logs token's verified claim; metrics tokens have no such claim, so the field is empty. A row should enter a partition when it meets both conditions:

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

Both `reason` counters appear at 0 as soon as Vector starts, so the very first row shows up as an increase. The alert fires on any increase within an hour; after a Vector pod is replaced, a new counter that is above 0 the moment it appears counts too. One row keeps it firing for an hour, so a tenant that queries rarely does not flap. Handling is in [runbook §8.7](../internal/platform-log-aggregation-runbook.md#87-fan-out-韌性--資源隔離gemini-894).

**What it cannot see**:

- A tenant that never queries logs has no rows to count; rows from the same tenant's metrics token are not counted.
- A row projected into the **wrong** partition is not "landing in `0:0`": Vector stamps from the map, not the claim.
- Projection errors in VRL (Vector's transformation language), the generator keeping an old config and the tenant sink dropping a batch each have their own alerts.
- Rows with no verified identity that map to no AccountID are detected only by `TenantProjectionFanoutDiscardSpike` as "above three times its own one-day average", so a small or long-standing gap is absorbed into the baseline and never fires.

Forging `account_id` causes at most a false alarm: stamping looks only at `tenant_id` and the map.

## Tenant-selected visibility subset

- **Where it is stored**: tenant-api's state store (see [ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.en.md)), one record per tenant, `_log_visibility.<tenant>.yaml`. Read and written through `GET`/`PUT /api/v1/tenants/{id}/federation/log-visibility`; `PUT` requires admin on that tenant, the same bar as issuing a federation token.
- **Selectable fields**: `tenantProjectionKeepFields` minus four always-kept fields: `tenant_id` and `log_type` (the partition's identity, also stream fields), `timestamp` (event time) and `log_event_id` (the join key on-call uses to find the full row in `0:0`). The four are listed in `tenantProjectionAlwaysVisibleFields`, and overriding them fails the chart render: tenant-api offers tenants every other field, so changing this set would silently override tenants' selections without tenant-api knowing. `status` is a stream field yet can be dropped; rows written after dropping it carry no such stream label and are not found by filtering on `status`.
- **Unreadable input never becomes "every field"**: the widest selection is "back to the default", so tenant-api refuses fields outside the selectable list, duplicates and always-kept fields, and any request a lenient parser might read as `fields: null` (no `fields` key, a misspelled or differently-cased key, extra keys, data after the object). Returning to the default must be written explicitly as `{"fields": null}`. A stored record missing the `fields` key, carrying an unknown key or blank is treated as damaged, and `GET` returns 500.
- **No selection means the platform default**: no record, or `fields: null`, keeps every field the platform curates, including fields added later. `fields: []` keeps only the four always-kept fields.
- **Enforced at write time**: the generator that produces the Vector config (see Platform copy and tenant copy) reads each tenant's selection with tenant-api's own parser and fills the tenant → fields map in the config; a damaged record, or one listing a field outside the selectable list, means nothing is written and the previous config stays. When the projection rebuilds each row it still walks only `tenantProjectionKeepFields`; a field not in the selection is not copied, and the rebuilt `message` is made only of the fields kept. A field outside the allowlist has no path into the copy through a selection. The cost is the same as the previous section: a changed selection affects only rows written afterwards.

How a tenant calls it and what the response looks like are in [tenant log query guide §5.1](../integration/tenant-log-query.md#51-選擇你的副本要保留哪些欄位).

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

## Platform copy and tenant copy

- **The join key** `log_event_id` is a UUIDv7 (a time-ordered random identifier); how to use it to find the full row is in [runbook §8.4](../internal/platform-log-aggregation-runbook.md#84-log_event_id-跨分區-join-sop淨化不拉長-mttr).
- **Rollback**: turning off a tenant's `_log_projection` stops writes to its partition after the generator's next read; turning off the chart's `logProjection` returns Vector to a config with no tenant projection.

**The generator**:

- **Who generates it**: a separate generator, a one-replica Deployment in Vector's release namespace (`<vector>-log-projection`, the old pod stopped before the new one starts) running `tenant-api log-projection run`. Periodically (every 30 seconds by default) it reads, read-only through the Kubernetes API, the ledger and visibility records (tenant-api's state ConfigMap) and conf.d. conf.d may be split into several ConfigMaps named by content hash ([ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md)), so the generator first reads the exporter's index ConfigMap (`threshold-config-index`, listing the names of the ConfigMaps the exporter mounts) and then each ConfigMap on that list. The ledger and visibility records are read with tenant-api's own parsers, conf.d with threshold-exporter's loader, so each input has exactly one reading.
- **Permissions**: the generator has its own service account with exactly three grants: `get` on the state ConfigMap (a Role the Vector chart creates); `get` on the index and the names it lists (a Role the threshold-exporter chart creates, because only the chart that mounts them can write those names); and `get` and `update` on the one output ConfigMap in its own namespace (`<vector>-projection`). The Vector DaemonSet's service account reads no ConfigMap.
- **What it produces**: the chart renders the Vector config as a template; all VRL (Vector's transformation language) and routing conditions live in the template, and tenant data sits in placeholders (two maps: tenant → AccountID and tenant → selected fields). The generator only fills in data and writes no logic; one more tenant is one more entry in the maps.
- **Where it writes**: the result goes into the output ConfigMap's `vector.yaml`; the same write also updates `accounts.json` (every tenant → AccountID pair written so far) and the annotation `dynamic-alerting.io/log-projection-config-hash`. The write is an Update against the resourceVersion read, which is a compare-and-swap (compare the version, write only if it matches); a result identical to what is stored is not written. The chart renders this ConfigMap without data, so `helm upgrade` or a GitOps sync does not overwrite what the generator wrote.
- **How it takes effect**: every Vector pod mounts the output ConfigMap whole as the `/etc/vector` directory (not with subPath: a file mounted with subPath is never updated with the ConfigMap) and checks it every `logProjection.watchPollIntervalSeconds` (15 seconds by default) with `--watch-config-method=poll`. A change therefore takes the generator's interval, plus the kubelet's ConfigMap sync delay (about a minute), plus one poll interval.
- **How to confirm Vector loaded it**: Vector refuses to load an invalid new config, keeps running the old one, and exports no failure counter, so hashes are compared. The generator fills the first 16 hex characters of the whole config's SHA-256 into the template's `__DA_CONFIG_HASH__`; every Vector pod exports `vector_projection_config_info{config_hash}` (the config it runs), and the generator exports `da_log_projection_config_info{config_hash}` (the config in the ConfigMap). When a pod has had no series carrying the generator's hash for 10 minutes straight, `LogProjectionConfigNotLoaded` fires. The comparison reads Vector's metrics, so `logProjection.enabled` requires `metrics.enabled`; without it the chart render fails.
- **Which way it fails**: when an input cannot be read or used, nothing is written and the previous config stays; when a tenant's number in the result differs from the one recorded in `accounts.json`, or a number is recorded as another tenant's, the whole result is refused (the ledger never changes like that; seeing it means what was read is not the ledger). Only when the output ConfigMap holds no config yet and no input is usable is a config with no tenant written (only `0:0`). While the generator is down, every Vector pod keeps running the last config. Each of these cases has a `LogProjection*` alert.

How to enable it is in [runbook §8.2](../internal/platform-log-aggregation-runbook.md#82-啟用logprojection-與-confd-的-_log_projection); its metrics and how to handle each alert are in [runbook §8.9](../internal/platform-log-aggregation-runbook.md#89-log-projection-產生器的觀測與復原).

**All tenants share one sink, and the header is rendered per event** (a sink is Vector's output stage). The tenant copy goes through `tenant_valid` (passes only an integer `account_id` ≥ 1000) and `tenant_fair` (a per-tenant rate cap) into one `http` sink, `vl_tenant`, which writes VictoriaLogs' jsonline endpoint; the `AccountID` header is rendered from each event's `account_id`, and `account_id` itself is not stored as a field of the row.

- **No mixed batches**: Vector's `http` sink groups events into batches by the rendered (URI, headers), and each request comes from a single group. `tests/shared/test_vector_tenant_sink_headers.py` verifies it with a packet capture against the pinned Vector version: rows of two tenants sent interleaved produce two requests, one with `AccountID: 01000` whose rows all belong to 1000 and one with `AccountID: 01001`; rows whose `account_id` is `""`, `999`, the string `"1005"`, an object or a boolean produce no request at all.
- **The header is `0` followed by the account number** (for example `01008`): Vector does not accept a header that is a template of nothing but an event field, and a literal prefix avoids its `dangerously_*` switch; VictoriaLogs parses the value as decimal, so `01008` is 1008. `account_id` goes into the header verbatim and an empty string would render as `0` and land in `0:0`, so `tenant_valid` passes only ledger-shaped values as a second line of defense.
- **Per-tenant rate cap**: the gateway writes one audit row per request, those refused with 429 included, so one tenant flooding the gateway could fill the buffer all tenants share. `tenant_fair` gives each `account_id` and row class a budget of `tenantProjectionRatePerTenant` (640 by default). Vector's throttle is a GCRA token bucket: a burst of 640 rows, then one row back every 60 s ÷ 640 (about 93.75 ms). The default is the most **one** gateway release admits per tenant: (burst 20 + 60 refilled per minute) × at most 8 Envoy replicas; with one gateway release for metrics and one for logs, multiply by the number of releases (640 × 2 = 1280). Each tenant has two budgets, one for rows the gateway marked `admitted` (past its per-tenant rate limiter) and one for refused rows, so a refused flood does not crowd out admitted requests' rows; the cost is a worst case of twice the budget per tenant. Budgets count Vector's processing time, so a backlog read at once after downtime can still exceed them. Rows over the cap are dropped from the tenant copy only; `0:0` is never throttled. `tests/helm/test_vector_tenant_throttle_parity.py` compares the two charts' defaults.

A diagram of the whole pipeline is in [runbook §8.1](../internal/platform-log-aggregation-runbook.md#81-fan-out雙寫非搬移拓樸); tuning the rate cap and the buffer is in [runbook §8.7](../internal/platform-log-aggregation-runbook.md#87-fan-out-韌性--資源隔離gemini-894).

## Three layers of resource protection

### Storage-backend query limits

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

How to change them is in [runbook §8.5](../internal/platform-log-aggregation-runbook.md#85-victorialogs-layer-1-查詢護欄).

### Gateway rate limiting

Reuses ADR-404's per-IP, per-token and per-tenant rate limits and the cap on queries one token has in flight at once (4 per gateway instance by default; over the cap gets 429, recorded as `rate_limited`). The in-flight cap matters especially for logs: VictoriaLogs returns results while scanning and the slot is freed only when the response completes, so it bounds the long queries one token can hold open together. The gateway's audit-metrics sidecar also produces `tenant_log_query_requests_total{account_id,project_id,status}`.

Rate limits and the in-flight cap are both counted per Envoy instance: when the gateway autoscales to 2–8 replicas, what one token is actually admitted is roughly the setting times the replica count (details in the [Tenant Metrics Federation Specification](tenant-metrics-federation.en.md#gateway-verification-revocation-and-rate-limiting)). The cluster-level backstop is the storage backend's `maxConcurrentRequests`: however many gateway replicas there are, the number of queries actually executing at once is bounded. This mitigates; it does not cure.

The metrics, the latency distribution and the dashboard are in [runbook §8.8](../internal/platform-log-aggregation-runbook.md#88-租戶日誌查詢可觀測層adr-405-609-pr-4).

### Query endpoint allowlist

VictoriaLogs query endpoints are allowed one by one by name, not by prefix. `helm/federation-gateway`'s `victorialogs.allowedEndpoints` allows by default, under `/select/logsql/`: `query`, `hits`, `facets`, `stats_query`, `stats_query_range`, `streams`, `stream_ids`, `stream_field_names`, `stream_field_values`, `field_names`, `field_values`; everything else (including `/select/logsql/tail`, `/insert/*` and any new endpoint) gets 403. Matching allows only one extra trailing slash; sub-paths and similarly named sibling endpoints are blocked. Paths are normalized before routing (including decoding `%2F`), so variants such as `/select/logsql%2Fquery` cannot get around the allowlist.

**The `limit` cap.** VictoriaLogs treats a missing, empty or `0` `limit` on `/query`, `field_values` and `stream_field_values` as "no limit". So the gateway caps their `limit` at `victorialogs.maxQueryLimit` (default `1000`, shared by the three):

| Request | `/query` | `field_values`, `stream_field_values` |
|---|---|---|
| Exactly one `limit`, a decimal integer from `1` to the cap | forwarded as is | forwarded as is |
| No `limit`, or one all-`0` `limit` in the URL | `400` | rewritten to `limit=<cap>` in the URL, then forwarded |
| `limit=0` in the POST body | `400` | `400` |
| Empty, negative, signed, non-integer, above the cap | `400`, body states the cap | `400` |
| `limit` appears two or more times (URL and POST body together; a percent-encoded name such as `%6Cimit` counts) | `400` | `400` |
| POST body not `application/x-www-form-urlencoded`, or carrying `Content-Encoding` | `415` | `415` |

Why `/query` rejects rather than fills in is in the ADR. The other rules:

- **The other two endpoints fill in**: Grafana's VictoriaLogs data source calls `field_values` without a `limit` when a variable's limit is `0` or unset; rejecting would break those variables and drop-downs. A truncated list of candidate values is acceptable; a truncated audit record is not. The value is filled into the URL: VictoriaLogs reads the URL when the body has no `limit`, so the log store sees only one `limit`. A `limit=0` in the body would override the URL value, and the gateway does not rewrite bodies, so that case is rejected.
- **The POST body is checked too**: when VictoriaLogs reads parameters, a POST form body takes precedence over the URL. Checking only the URL would let "small `limit` in the URL, large `limit` in the body" through. The check is a Lua filter (`files/query_limit.lua`) placed after body buffering and before the per-token in-flight cap (a request it rejects takes no slot); a body the gateway cannot read is rejected, leaving no room for the gateway and the log store to read different values. Duplicate `limit`s are rejected for the same reason: different parsers may take the first or the last.
- **`| limit N` in the query text need not be checked**: VictoriaLogs appends the request's `limit` after all of the tenant's own pipes, so a tenant's `| limit` can only make results smaller.
- A rejected request is still written to the audit log and counted in `tenant_log_query_requests_total{status="bad_request"}`.

How a tenant writes these requests, with examples, is in [tenant log query guide §4.1](../integration/tenant-log-query.md#41-可用的-endpointdefault-deny-白名單) and [§4.2](../integration/tenant-log-query.md#42-limit-規則selectlogsqlquery-必須帶field_values-會補上).

## Audit

- `TenantLogQueryRejectionRateAnomaly` (`warning`): one AccountID's rejected share over 10 minutes exceeds 50% and its rejection rate exceeds about once a minute, for 15 minutes. Audit rows carry only the numeric `account_id`, not a tenant name, so unlike ADR-404's alert it cannot be narrowed to still-existing tenants with `tenant_metadata_info`; a rate floor keeps an idle tenant's one-off anomaly from firing it.
- The projection pipeline has its own alerts: `TenantProjectionMappingErrors` (rows dropped by an execution error while sanitizing), `TenantProjectionStampMissing` and others; handling is in [runbook §8.7](../internal/platform-log-aggregation-runbook.md#87-fan-out-韌性--資源隔離gemini-894) and [runbook §8.9](../internal/platform-log-aggregation-runbook.md#89-log-projection-產生器的觀測與復原).

## AccountID allocation rules

**The two allocation entry points**:

- When a tenant first gets a logs token (`POST /api/v1/federation/tokens`, `capability=logs`), tenant-api first resolves its AccountID, allocating one on the spot if it has none, and then signs the token. The caller needs admin on that tenant, and the tenant must be declared in conf.d. A tenant that already has a number gets it back, and nothing is written.
- A platform admin (a `*` admin not limited to an organization) uses `POST /api/v1/federation/accounts/backfill` to number every conf.d tenant that has none yet, in one write; tenants are numbered in tenant-id order, and a re-run allocates nothing.

The allocation discipline for platform engineers is in [tenant log query guide §2.1](../integration/tenant-log-query.md#21-accountid-配發tenant-api單調永不回收).

**The criteria for a conflict**:

- When reading the ledger, any allocated number at or above `next_account_id`, below 1000, or held by two tenants marks the ledger as damaged, and allocation is refused.
- When the ledger is blank or missing while conf.d already has tenants, allocation is refused, and startup is refused. Enabling federation for the first time looks the same; create the ledger with `tenant-api state init-registry` (see the next section).
- At startup, live logs tokens are compared: a token whose `account_id` is at or above `next_account_id`, whose tenant the ledger does not have, or whose number differs from the ledger's allocation for that tenant, blocks startup.
- When the projection generator finds a tenant's number in its result differs from what it wrote before, it refuses the whole result (see Platform copy and tenant copy).
- Restoring a backup goes through a `tenant-api state restore` merge; one tenant holding different numbers in two places, or one number held by two tenants, refuses the whole restore (see the next section).

### What keeps it monotonic

The write order (reserve the mark first, then write the ledger) and its reason are in the ADR.

- **High-water mark**: the largest AccountID ever allocated, kept in the annotation `tenant-api.vibe/account-id-high-water` on the federation token-store ConfigMap (`tenant-federation-store`), with `…-base` beside it recording the ledger's `next_account_id` at the time of the reservation. An annotation rather than a data key, because federation-gateway mounts that ConfigMap's data whole into its pod.
- **Before every allocation, and at startup**, the ledger's `next_account_id` is compared:

  | Situation | Meaning | Action |
  |---|---|---|
  | above the mark | the ledger covers every number allocated | proceed; a lagging mark is raised |
  | between base and the mark | the last reservation never reached the ledger: its write failed, or exactly that write was rolled back. One backfill is one reservation | skip the whole range, then allocate; no number is ever re-issued |
  | below base | the ledger went back to an earlier state | refuse to allocate, refuse to start, until merged with `tenant-api state restore` |

  A tenant that already has a number still gets it.

**Restoring a backup always goes through `tenant-api state restore`** (for the procedure and how other records are restored, see [ADR-300 §Backup and restore](../adr/300-runtime-state-lives-in-a-configmap-state-store.en.md)), which merges the ledger rather than overwriting it: allocations are the union of the current ledger, the backup and live logs tokens. `next_account_id` is the largest of the following and only ever rises: the current counter, the backup's counter plus a safety margin, the largest number in the union + 1, and the mark + 1. The default margin is twice the number of conf.d tenants, at least 10000, and can be set with `--account-id-margin`. It covers "both ConfigMaps restored together from the same backup": then the mark and the token records are just as old, numbers allocated after the backup are remembered nowhere, and the only safe move is to skip a whole range (etcd uses `--bump-revision` when restoring a snapshot to jump the revision far ahead, for the same problem). The margin is added to the backup's counter, so restoring the same backup twice changes nothing the second time. When the ledger is blank but the mark survives (a reinstall), `state restore --no-backup` merges only the current ledger, the tokens and the mark.

**The ledger of a first enablement** is created with `tenant-api state init-registry`: no allocations, and `next_account_id` is 1000 plus the same default safety margin, so the first number is at least 11000. It refuses, writing nothing, when any of these holds: the ledger has content (whether or not it parses), conf.d still holds the ledger file in its old location, there is a high-water mark, a live logs token carries an `account_id`, the token store cannot be read, or conf.d has a file whose tenants cannot be read (the margin would come out short). A platform that had federation enabled before uses `state restore` instead. For the steps see the [tenant-api operations page](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#已有租戶的平台第一次啟用-federation).

Commands and step-by-step procedure are in the [tenant-api operations page](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#state-store-的備份與還原) (in Chinese).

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

## Consequences and known limitations

The limitations to know before adopting are in [ADR-405 §Consequences and known limitations](../adr/405-tenants-query-their-own-logs-on-the-platform.en.md#consequences-and-known-limitations); here are the details, and the limitations that matter only to operations.

**Queries**

- **What the endpoints without a `limit` rule can return**: `stats_query` and `stats_query_range` grouped `by (_msg)` give one row per distinct log text; `hits` with `field=_msg` gives one time series per distinct log text; `facets`' per-field value count and length defaults can be raised by request parameters; `streams` and `stream_ids` return everything without a `limit`; `field_names` and `stream_field_names` return field names only.
- **`/query`'s `offset` has no cap.** The number of results still does not exceed `limit`, but VictoriaLogs rewrites `offset X | limit Y` into a sort of the first X+Y entries, so a very large `offset` spends sort memory.
- **`| limit` in the query text cannot raise the cap, and that rests on VictoriaLogs' behavior.** The gateway E2E uses a mock log store and cannot verify "the request's `limit` is the last pipe"; re-confirm it against the source when upgrading VictoriaLogs.
- **Rate limits and the per-token in-flight cap both multiply with replicas.** If they keep triggering, evaluate a global count backed by Redis.
- Query-metric cardinality, one set per AccountID, grows with the number of tenants; reduce it with recording rules when needed.
- **No single query across `ProjectID`s.** VictoriaLogs has no multi-tenant query ([VictoriaLogs#492](https://github.com/VictoriaMetrics/VictoriaLogs/issues/492)); a tenant wanting both operational and application logs must query twice.
- **Log categories cannot have different retention.** Community VictoriaLogs' `-retentionPeriod` is one global value (`helm/victorialogs` defaults to 30 days); application logs that need longer retention require a separate instance or the enterprise edition.

**Projection**

- **Mapping and selection changes are delayed.** The generator reads only at intervals, and after a write there is still the kubelet sync and Vector's next check; when inputs cannot be read the previous config stays. `GET` returns the tenant's selection, not what Vector applies right now.
- **The number of projected tenants is bounded by the ConfigMap's 1 MiB limit.** With the chart's default template the config itself is about 50 KB; each projected tenant adds one entry to each of the two maps, about 142 B for a 63-character tenant ID, plus about 71 B in `accounts.json` (which records every tenant **ever** projected and keeps it after offboarding). With the longest IDs, about 4,600 tenants no longer fit; tenants with a visibility selection add the names of the selected fields. Above 85%, `LogProjectionOutputNearLimit` fires; above the limit the generator refuses that result and the previous one stays in force. Handling is in [runbook §8.9.3](../internal/platform-log-aggregation-runbook.md#893-logprojectionwritefailinglogprojectionoutputnearlimitwarning).
- **The tenant copy is best effort.** The shared sink's buffer (`tenantProjectionBufferTotalEvents`, all tenants together, 10,000 events by default) drops the newest rows when full, without back-pressuring `0:0`; rows over the per-tenant rate cap are dropped too. `0:0` still has every row.
- **On a fresh install, Vector waits for the generator's first write.** While the output ConfigMap has no `vector.yaml`, Vector finds no config, exits and restarts until the generator writes. Later, if the generator cannot start, Vector keeps running the last config, but tenant partitions stop following the ledger and conf.d (`LogProjectionGeneratorStuck` fires).
- **The generator's tenant-api image is pinned separately.** It needs bumping only when the generator or the record formats change; a ledger schema newer than it, or a visibility record with a key it does not know, is refused and the previous config stays.

**Visibility selection**

- **Fields can be selected, log categories cannot.** The platform curates only `federation_audit` today, so selecting categories would mean "everything or no projection".
- **tenant-api's selectable list mirrors the chart's default allowlist.** `components/tenant-api/internal/federation/logvis/logvis_test.go` compares the two. If a deployment overrides `tenantProjectionKeepFields`: an added field cannot be selected (it is still visible with no selection); a removed field is not copied even if it is in a tenant's selection.
- **Tenants can set visibility only by calling the API directly.** The portal has no screen for it.
- **Orphan detection does not cover visibility records.** Delete them by hand on offboarding (see the offboarding runbook).

## Tests and code locations

- **No topology fields in the tenant copy**: `helm/vector/tests/projection_tests.yaml` feeds CI rows carrying all kinds of topology fields and asserts those fields are **absent** from the tenant copy. How to run it locally is in [runbook §8.6](../internal/platform-log-aggregation-runbook.md#86-驗證--fail-closed-自證vector-test-入-ci).
- **One request holds only one tenant's rows**: `tests/shared/test_vector_tenant_sink_headers.py`.
- **The headers the gateway sends**: `tests/federation-e2e/test_victorialogs_e2e.py`.
- **The per-tenant rate cap's default**: `tests/helm/test_vector_tenant_throttle_parity.py` compares the two charts.
- **Code**: `helm/federation-gateway/` (`files/revoked_check.lua`, `files/query_limit.lua`, `files/envoy.yaml`), `helm/vector/` (the tenant projection template and stamp check in `templates/configmap.yaml`, `templates/deployment-log-projection.yaml`, `templates/configmap-log-projection.yaml`, `templates/rbac-log-projection.yaml`, `tests/projection_tests.yaml` and `tests/projection-fixture/`), `helm/victorialogs/`, `rule-packs/rule-pack-platform.yaml`, `components/tenant-api/internal/federation/` (`account/` allocation, `logprojection/` generator, `logvis/` visibility selection), `components/tenant-api/internal/handler/federation/`, `components/tenant-api/cmd/server/` (`logproj_cmd.go`, `state_cmd.go`).
