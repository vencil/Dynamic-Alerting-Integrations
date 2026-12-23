---
title: "ADR-404: Tenants Pull Their Own Metrics Back — An Off-the-Shelf Label-Injecting Proxy, Not a Custom Endpoint"
tags: [adr, federation, multi-tenant, security]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: en
---

# ADR-404: Tenants Pull Their Own Metrics Back — An Off-the-Shelf Label-Injecting Proxy, Not a Custom Endpoint

> **Language / 語言：** **English (Current)** | [中文](./404-tenants-pull-their-own-metrics-back.md)

## Status

**Accepted** (2026-05-11)

## Decision in brief

Tenants want to pull **their own** metrics from the platform back into their own Prometheus / VictoriaMetrics (called federation here). The platform **does not write its own query endpoint**. It puts the open-source [prom-label-proxy](https://github.com/prometheus-community/prom-label-proxy) in front of the storage backend: the proxy parses every PromQL (Prometheus query language) query and forces `{tenant="<tenant>"}` into every selector (the part of a query that picks time series), so a tenant can only read series carrying its own `tenant` label.

In front of the proxy sits an Envoy gateway that verifies the JWT (JSON Web Token: a short-lived credential signed by tenant-api), checks the revoked list and rate-limits. The storage backend sets its own per-query resource caps. Each of the three layers does what it is good at; none of them is a home-grown query engine.

This ADR and [ADR-401](./401-multi-cluster-deployment.en.md) are different things: ADR-401 is **platform-internal** multi-cluster federation (a central exporter serving edge clusters); this ADR **crosses the platform boundary** — tenants take data away.

## Context

### What tenants want

Tenants that already run their own Prometheus / VictoriaMetrics want to pull back the subset of metrics that belongs to them, in order to:

- keep it long-term under their own SRE team (the platform's default retention may not meet their compliance needs);
- plug it into their existing Grafana dashboards and on-call flow;
- evaluate alerts themselves, without depending on the platform's Alertmanager.

Once pulled, the data leaves the platform's control and may be forwarded or stored again by the tenant, so tenant isolation and audit requirements are stricter than inside the platform.

### What makes it hard

"Give tenants a read endpoint" looks simple but has four intersecting constraints:

1. **Tenant isolation** (hard): tenant A must never read tenant B's data. The storage backend has no enforced label filtering of its own; a custom endpoint easily misses filtering on some dimension (some metrics are keyed by cluster, node or namespace and carry no tenant), which becomes a cross-tenant leak.
2. **Blast radius** (hard): one unbounded query can take the storage backend down, hurting other tenants and the platform's own alert evaluation.
3. **Token lifecycle** (hard): issuance, expiry and revocation all need a clear answer.
4. **Engineering cost** (constraint): a custom endpoint plus a multi-tenant query-rewriting engine is months of work.

## Decision

### Request path

```mermaid
flowchart LR
    API["tenant-api (issues federation JWT)"]
    G["Tenant-managed Grafana / Prometheus"]
    GW["federation-gateway · Envoy (verify / revoke / rate-limit)"]
    PX["federation-proxy · prom-label-proxy"]
    ST[("Platform storage · Prometheus / VictoriaMetrics")]

    API -. "4h RS256 JWT" .-> G
    G -- "federation query + Bearer JWT" --> GW
    GW -- "verified request" --> PX
    PX -- "forward with tenant label injected" --> ST
```

The platform is responsible for four things:

1. **Deploying the proxy and the gateway**: `helm/federation-proxy` (prom-label-proxy; can sit in front of Prometheus, Thanos or single-node VictoriaMetrics) and `helm/federation-gateway` (Envoy).
2. **tenant-api token endpoints**: `POST` / `GET` / `DELETE /api/v1/federation/tokens` to issue, list and revoke a tenant's federation tokens.
3. **Whitelist**: the platform maintains a whitelist of metrics that may be pulled; tenants pick their own subset from it.
4. **Audit log and metrics**: who pulled what, how much, and whether it was rejected.

VictoriaMetrics **cluster version** does not go through prom-label-proxy: it already separates tenants by the `accountID` in the URL path, so the gateway's `vm-cluster` mode rewrites `/api/v1/` to `/select/<tenant_id>/prometheus/api/v1/` (`tenant_id` taken from the verified JWT). The mode has two limits. `tenant_id` must itself be the tenant's `accountID` (a decimal integer from 1 to 4294967295; there is no name mapping), so a tenant ID such as `db-a` gets a 403. Only paths under `/api/v1/` are forwarded and everything else gets a 403, as do `/api/v1/rules`, `/api/v1/alerts` and `/api/v1/notifiers`: with `-vmalert.proxyURL` set, vmselect hands those to vmalert without the account.

### Isolation versus governance

- **Security boundary (data plane)**: cross-tenant isolation comes entirely from the `{tenant="<X>"}` the proxy injects. What a tenant can read is exactly the series carrying its own `tenant` label. A metric without a `tenant` label in the data layer yields an empty result, not a leak.
- **Governance boundary (control plane)**: the whitelist and tenant subsets are a catalogue, the object of the admission check and the basis for subset selection. They **block nothing on the query path**.

```
Platform whitelist (platform-maintained): metrics tenants may pull
            ↓ intersect
Tenant subset (tenant-managed via API): picked from the whitelist
            ↓ advisory only, not enforced
prom-label-proxy: forces tenant="<X>" into every query
```

The whitelist cannot be enforced on the query path: prom-label-proxy only injects labels and has no metric-name allowlist, and the gateway cannot reliably extract metric names from PromQL. If a tenant queries a metric outside the whitelist, the proxy still injects that tenant's `tenant` and it only gets its own data — so "query my own custom metrics" is a feature, not a hole. "Tenant subset ⊆ whitelist" is governance consistency only: when the whitelist drops a metric the tenant subset still lists, readers intersect the two (read-repair) instead of rewriting the tenant's record.

The whitelist (`_federation_policy.yaml`) and each tenant's subset (`_federation.<tenant>.yaml`) live in tenant-api's state store, not in git; why they are kept there, write consistency, and backup and restore are covered in [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md).

> ⚠️ **Removing a metric from the whitelist does not stop queries for it.** A tenant who knows the name can still send that PromQL and get its own data. To urgently stop a metric from being pulled (e.g. it turns out to carry personal data), act at **ingestion**: drop it with `action: drop` in the scrape job's `metric_relabel_configs` (or in remote write's `write_relabel_configs`). `relabel_configs` cannot do it: it acts on the scrape target before the scrape, when there is no metric name yet. Dropping affects only data written from then on; what the backend already stores can still be queried and has to be deleted there separately.

### Tenant label in the data layer

The platform's tenant label in the data layer is **`tenant`** (Prometheus relabel `target_label: tenant`, threshold-exporter and the rule packs all use it); the proxy injects this label (`tenant.label` in `helm/federation-proxy`, default `tenant`). The tenant claim in the JWT is named `tenant_id`; it lives in a separate namespace from metric labels and need not match. The inventory of tenant labels in the data layer is in [`federation-label-enrichment-audit.md`](../internal/federation-label-enrichment-audit.md).

For every whitelisted metric the platform **must** make sure the series stored in the backend carries the `tenant` label. Otherwise the query returns empty after the proxy injects `{tenant="<X>"}`: the tenant sees blank dashboards and reports "federation is broken", and SRE has to trace from the token all the way to the scrape config to find the cause. Typical traps are metrics that natively carry no `tenant`, such as cAdvisor's `container_*`, node-exporter's `node_*`, kube-state-metrics' `kube_*`, and metrics forwarded from an upstream Prometheus that did not label them. Infrastructure metrics get no `tenant` at scrape time ([ADR-402](./402-tenant-mapping-topologies.en.md)), so raw `container_*` and `kube_*` do not go into the whitelist; whitelist the rule packs' recording-rule outputs that already carry `tenant` instead, for example `tenant:container_*`.

### Whitelist admission check

When the platform adds metrics to the whitelist (`PUT` whitelist), tenant-api asks the backend, for each **newly added** metric: are there series carrying a `tenant` label in the last 24 hours?

- **Series metadata API only** (`GET /api/v1/series`), never a range query. The latter would load 24 hours of raw samples into memory; a high-cardinality metric could OOM Prometheus.
- **Ask `metric{tenant!=""}` first**: the filter is resolved by the TSDB (Prometheus' time-series database) index at almost no cost; non-empty means pass. Only if it is empty, ask whether `metric` has any series at all.
- Every call carries `limit=1`, reads at most 1 MiB of response body and times out after 5 seconds, so the check cannot become a resource sink itself. One `PUT` may add at most 30 metrics, with at most 8 checks running in parallel.
- The block criterion is "**no** series carries `tenant`", not "some series lacks `tenant`". In a shared Kubernetes cluster, a metric like `up` carries `tenant` on tenant scrape targets and not on platform targets (kube-system, the API server); after injection each tenant sees only its own series, so the unlabelled platform series are harmless. With "any series lacks the label" as the criterion, no Kubernetes-native metric could ever be whitelisted.

| Observation | Outcome | Why |
|---|---|---|
| Series carrying `tenant` exist | Pass | Federatable; unlabelled platform series of the same metric do not matter |
| Series exist, but **none** carries `tenant` | Blocked (400), cannot be forced | The scrape config does not label it; federating would be empty for every tenant |
| No series at all in the last 24 hours | Warning: 400 without `force`, passes with `force` plus a reason | Newly launched services and sparse weekly metrics are legitimate; a hard block would jam legitimate whitelist updates |
| Backend unreachable or timed out | Same as the row above | Not being able to look proves nothing is wrong with the metric |
| A label **name** looks like personal data (`email`, `customer`, `user_ip`, …) | Same as the row above | Guessing from names is inherently imprecise; a human decides |

Separating "structural error (block)" from "gap in the data's timing (warn, human confirms)" is how the platform's guards work in general, e.g. the cardinality guard in [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md); blocking everything would let a false positive lock out a legitimate operation.

On a forced pass, tenant-api writes a warning log line (operator, reason, metrics) and puts the same content into the audit event of that state-store write (the `notes` field of `state_write`).

### Token

| Item | Approach | Why |
|---|---|---|
| Issuance | tenant-api `POST /api/v1/federation/tokens`; the caller needs admin permission on the tenant. Tokens are issued only for a tenant declared by exactly one conf.d file (conf.d is the git directory where the platform keeps tenant config; any depth, and a file declaring several tenants counts); none declaring it gives 404, two give 409, checked after the permission check. At most 5 issuances per tenant per minute | Reuses tenant-api's existing auth flow instead of a new service. The tenant must exist because the gateway's per-tenant rate limit is keyed by the token's `tenant_id`: an admin with a prefix grant (`team-a-*`) who could issue for any name would get a fresh quota per made-up name. The issuance rate cap protects the token store from a runaway client rewriting it over and over |
| Lifetime | 4 hours by default (`--federation-token-ttl` or `TA_FEDERATION_TOKEN_TTL`) | Short enough that revocation matters less; long enough that re-issuing is not a nuisance |
| Scope binding | The JWT carries a `tenant_id` claim; the gateway sets the tenant only from the verified claim and never trusts a value in the request | A tenant id in the query string or a header can be forged |
| Revocation | `DELETE /api/v1/federation/tokens/{id}` adds the `token_id` to the revoked set (`revoked.txt`) in the `tenant-federation-store` ConfigMap; the gateway mounts that ConfigMap, each worker re-reads it every 30 seconds, and a listed token gets 403 | Revocation goes through ConfigMap sync and a re-read, so it is not instant; detecting tampering with revocation records is [ADR-406](406-detecting-a-silently-undone-federation-token-revocation.en.md) |
| Renewal | The tenant re-issues before expiry; no sliding renewal | Simple; re-issuing every 4 hours is painless for a self-service tenant |
| Per-tenant cap | At most 16 tokens valid at the same time | Bounds "rotate many tokens to multiply the quota" (see the gateway's per-tenant rate limit) |

**The gateway's rate limiting is a required compensating control alongside revocation**: before a revocation takes effect, or if revocation fails, a leaked token stays usable for its remaining lifetime; rate limiting ensures that even concurrent abuse cannot saturate the backend's CPU. Without it, a 4-hour exposure becomes a 4-hour denial-of-service window.

**Signing key**: the RS256 key is generated and rotated by `da-tools fed-key`. The private key is written straight to stdout as a Kubernetes Secret manifest (never to disk); the public key is written as a JWKS (the JSON format for a set of public keys) for the gateway. Each public key's `kid` is its RFC 7638 thumbprint (a deterministic fingerprint of the public key); tenant-api computes the same thumbprint over the key it loads and puts it in `kid` when signing, so the gateway's `jwt_authn` picks the key by `kid` directly, and a flood of forged signatures does not multiply RSA verification cost while the JWKS holds several keys during rotation. Planned rotation and private-key compromise are handled in [`federation-key-rotation-runbook.md`](../internal/federation-key-rotation-runbook.md).

### Three-layer resource protection

prom-label-proxy is a thin intermediary: it parses PromQL, injects the label and forwards the request unchanged. It does not parse responses or track per-token state, so it cannot enforce series caps or concurrency. Resource protection is therefore split over three layers, which a request passes in this order:

- **Gateway (Envoy)**: per-IP, per-token and per-tenant rate limits, plus a cap on each token's queries in flight — against token-level abuse.
- **Proxy (prom-label-proxy)**: forces `{tenant="<X>"}` in — the core of tenant isolation.
- **Storage backend**: per-query resource caps, so one query cannot exhaust memory.

All three are required, and their duties must not be misplaced: expecting the proxy to enforce series caps ends with writing a custom intermediary after all, defeating the point of not writing our own endpoint.

#### Storage backend query caps

| Backend | Setting | Starting value (tune to real queries after launch) | Notes |
|---|---|---|---|
| Prometheus | `--query.max-samples` | 5M (tunable 5M–50M; native default 50M) | A conservative start above "1000 series × 1 day × 30s scrape ≈ 3M" |
| Prometheus | `--query.timeout` | 25s | See the timeout note below |
| VictoriaMetrics | `-search.maxUniqueTimeseries` | 100k (tunable 50k–300k) | Enough for cluster-level dashboard panels; stops accidental high-cardinality queries such as `count by (instance) (...)` |
| VictoriaMetrics | `-search.maxSamplesPerQuery` | Set by the backend's memory; not measured in this project | Caps the samples one query reads, the same purpose as `--query.max-samples` |
| VictoriaMetrics | `-search.maxQueryDuration` | 25s | See the timeout note below |

The platform's bundled Prometheus (`k8s/03-monitoring/deployment-prometheus.yaml`) sets `--query.max-samples=5000000` and `--query.timeout=25s`; above `--query.max-samples` Prometheus answers 422. VictoriaMetrics is not a component the platform deploys; whoever runs it applies the table above.

**Timeouts must be shorter inside than outside, never equal**: storage backend 25 seconds, gateway route 30 seconds. The inner layer timing out first is what kills the query, frees memory and returns a precise error code for the gateway to log. With equal timeouts they race: the gateway's clock starts when the request arrives, so it answers 504 first while Prometheus is still running, and the clean error has nowhere to go.

#### Gateway verification, revocation and rate limiting

The gateway is Envoy (a distroless image: only the binary and required libraries, no shell or package manager), shipped as `helm/federation-gateway`. The deciding reason for Envoy: the RS256 verification that must not be wrong is done by the native `jwt_authn` filter, pure configuration, no verification code of our own.

Filters run cheapest first:

```
per-IP rate limit
  → jwt_authn (RS256 verification, key picked by kid)
  → Lua (Envoy's embedded script filter: check the revoked set; overwrite the tenant header from the verified claim)
  → per-token rate limit → per-tenant rate limit
  → buffer → audit Lua
  → in-flight-limit Lua
  → router
```

- The per-IP limit comes before verification, so a flood of forged tokens is dropped before any RSA work is spent on it.
- The rate limits are keyed by the verified `token_id` and `tenant_id`, not by IP; otherwise tenants behind the same corporate NAT would affect each other. The per-token limit stops abuse of one leaked token; the per-tenant limit stops "rotate through up to 16 tokens to multiply the quota".
- The per-token target is a sustained ~30 requests per minute (matching Grafana's default 30-second refresh on a multi-panel dashboard), tunable from 15 to 60 per minute. The chart defaults are per instance: per token, burst 10 and sustained 15 per minute (about 30 in total with the default 2 replicas); per tenant, burst 20 and sustained 60 per minute; per IP, burst 200 and sustained 100 per second.
- General web-API rates (e.g. 10 per second) are deliberately not used: PromQL queries are CPU- and memory-heavy, and one leaked token at 10 per second for 4 hours is over 140,000 queries — enough to saturate the backend.
- Every rate limit is counted per Envoy instance: with N replicas the effective limit is N times higher. Rate limits are soft, approximate controls; the hard cap is in the storage backend.
- **Per-token in-flight limit**: rate limits govern how many queries *start* per minute, not a leaked token holding several slow queries open at once. So the gateway also caps each token's queries in flight, by default 4 per instance (`inflightLimit.maxPerToken`; a tenant's Grafana, self-managed alert evaluation and on-call queries rarely exceed 3 at once). A request over the cap gets 429 and is recorded as `rate_limited` in the audit log and metric, the same bucket as rate limiting. This check is the last filter before the router: a slot is taken at the moment the request is actually forwarded, and a refused request has already passed the audit Lua, so the log shows what it queried.
  - **The count is kept per Envoy worker (request-handling thread)**: Envoy's Lua filter has no memory shared between workers. Each worker gets `maxPerToken ÷ concurrency` rounded down, at least 1; a token can have at most `concurrency ×` that number on one instance. A single connection (HTTP/2, or one keep-alive connection) lands on one worker and only gets that worker's share. With the default 4 and 2 workers, that is 2 per connection and 4 per instance; `concurrency` 1 gives exactly 4 per instance. When the worker count does not divide the cap, the instance limit drifts from the setting (3 with `concurrency` 3, 8 with 8); the chart does not reject such settings.
  - **Routes the gateway answers itself take no slot**: the emergency-block 503, the `remote_read` 403 and the log-query mode's default-deny 403 are not forwarded upstream, and the filter skips them; a token at its cap still gets that route's own 403 / 503, not 429.
  - **A slot is released when the response ends**, including errors the gateway produces before response headers are sent (route-timeout 504, upstream-reset 503). When the **client disconnects mid-query** (e.g. Grafana cancels a query), Envoy's Lua filter gets no notification, so the slot is released when its lease expires: each slot lapses 35 seconds after it was taken (the 30-second route timeout plus 5). The route timeout covers the whole upstream response, so a slot older than 35 seconds can never belong to a running query, and the count does not leak.
- In `prom-label-proxy` mode, Prometheus `remote_read` (`/api/v1/read`) gets 403: prom-label-proxy cannot inject labels into it. The path is normalised before routing (duplicate slashes merged, `.` / `..` resolved, `%2F` decoded), so variants such as `/api/v1//read` and `/api/v1%2Fread` are blocked too.

#### Proxy injects the tenant label

At this layer prom-label-proxy does exactly one thing: force `{tenant="<X>"}` into every selector. `<X>` comes from the `X-Tenant-Id` header set by the gateway, never from the tenant.

Injection must cover both the **query API** and the **metadata API**. Grafana's variable dropdowns (e.g. `label_values(pod)`) use `/api/v1/series`, `/api/v1/labels` and `/api/v1/label/<name>/values`; left open, tenant A would see tenant B's pod names, instances and hostnames in its own Grafana dropdowns. The chart hard-codes `-enable-label-apis`, which extends injection to `/api/v1/labels` and `/api/v1/label/<name>/values` (`/api/v1/series` is injected regardless of the flag), and does not allow overriding it.

Those three are the most common, not all of them. The full HTTP API surface is guarded by the federation E2E (the metadata-API scenario in `tests/federation-e2e/test_federation_e2e.py`): endpoints the proxy serves (query, metadata, rules, alerts) are all scoped to the tenant; endpoints it does not serve (`/api/v1/targets`, `/api/v1/metadata`, `/api/v1/status/config` and `/api/v1/status/tsdb`, the admin API, `/api/v1/write`) never return 200.

### Audit log and metrics

Audit has two dimensions, stored in different places.

**Data plane: who queried what.** Produced by the gateway, because only the gateway holds the claims verified by `jwt_authn` (the proxy never sees the token). One JSON line per request, with fields: `ts`, `tenant_id`, `token_id`, `account_id` (set only in [ADR-405](405-tenants-query-their-own-logs-on-the-platform.en.md)'s log-query mode), `method`, `path` (without the query string, so a token placed in the URL is not logged; truncated to 2048 characters), `query`, `status` (raw HTTP code), `duration_ms`, `upstream`, `response_flags`, `admitted` (`"true"` when the request passed the per-tenant rate limit; the tenant log projection uses it to count quota separately, see ADR-405).

- `query`: Envoy's access log has no variable for the request body, so the audit Lua extracts the PromQL uniformly: from the query string for GET, from the form body for POST. The buffer and the audit Lua run **after** the rate limits, so rate-limited requests are never buffered into Envoy memory.
- "How many series were returned" is deliberately not logged: it would require Envoy to buffer and parse response bodies, which is too expensive; resource caps are enforced by the storage backend, not by log statistics. Nor is "which whitelist rule matched": the whitelist is not enforced on the query path.

The log is written twice: once to stdout (for the log collector; durability is that of the node's container log rotation), and once to an emptyDir in the pod (a scratch directory created and deleted with the pod) for the audit-metrics sidecar (Vector) in the same pod to read and turn into metrics — a transient metric source, not the record of truth. With the platform's Vector and VictoriaLogs charts installed, the stdout copy is shipped into the central log store's platform partition (`0:0`), where history beyond the pod's lifetime can be queried.

The metric **`tenant_federation_requests_total{tenant,status}`** is produced by the sidecar (Envoy's native stats cannot carry a high-cardinality per-tenant label). `status` buckets the HTTP code:

| Value | HTTP | Meaning |
|---|---|---|
| `ok` | 2xx | Success |
| `client_aborted` | 0 / 499 | The client went away before the response (e.g. Grafana cancelling a query when the time range changes); not a platform rejection |
| `rate_limited` | 429 | Gateway rate limit, or the per-token in-flight cap |
| `auth_failed` | 401 / 403 | Refused by the gateway: the token is revoked, or the requested endpoint is not allowed. Not always a credential problem; when on call, look at the request path first |
| `bad_request` | Other 4xx (incl. 422) | Bad request; 422 means the storage backend's query cap fired |
| `backend_error` | 5xx | Platform fault |

**What the metric covers**: only requests with a `tenant_id`. A forged or expired JWT is stopped by `jwt_authn` with 401 before claims are injected, so its log line has no `tenant_id` and it is not counted (it has no tenant; it is attack noise, visible in Envoy's own `jwt_authn` stats). A revoked token is different: it is a valid JWT stopped by the revoked set with 403, and counts as `auth_failed`.

The alert **`FederationRejectionRateAnomaly`** (`warning`, routed to platform operations): over 10 minutes, more than 50% of a tenant's requests are rejected (`rate_limited`, `auth_failed`, `bad_request`) and the rejection rate exceeds about 1 per minute, sustained for 15 minutes. The rule uses `and on (tenant) tenant_metadata_info` to evaluate only tenants still in conf.d: leftover tokens of an offboarded tenant keep being refused with 403 until they expire, without a false alert. The dashboard `k8s/03-monitoring/federation-audit-dashboard.json` has panels for request volume, rejection rate and per-layer rejection rate.

**Control plane: who authorised what.** No new storage; two existing places are used:

- Token issuance and revocation: the token records in the `tenant-federation-store` ConfigMap (`token_id`, `tenant_id`, `issued_by`, `issued_at`, `expires_at`) and the revoked set. A record is removed there once the token is revoked or expires; ended tokens are also recorded in the `tenant-federation-history` ConfigMap (7 days retention and at most 500 revoked plus 500 expired entries by default; best effort, not guaranteed complete; written by the same writer as the revoked set, so not evidence of a revocation — see [ADR-406](406-detecting-a-silently-undone-federation-token-revocation.en.md)).
- Whitelist and subset changes: the state store's `state_write` audit event, which on a forced pass includes the reason (see [ADR-300 §Audit](./300-runtime-state-lives-in-a-configmap-state-store.en.md)).

Together with tenant-api's request log these are log-level records only and **cannot serve as a billing basis**: the audit log records the **number** of requests, not query **cost** (series scanned, CPU spent).

### Example

**The label the proxy injects.** The chart's proxy container arguments:

```yaml {.quote src="helm/federation-proxy/templates/deployment.yaml"}
args:
  - -label={{ .Values.tenant.label }}
  # Per-tenant value comes from a gateway-set header, never the
  # client — the gateway verifies the JWT first (ADR-404 §代理注入租戶標籤).
  - -header-name={{ .Values.tenant.headerName }}
  - -upstream={{ .Values.upstream.url }}
  - -insecure-listen-address=0.0.0.0:{{ .Values.listenPort }}
  # Hardcoded, NOT values-overridable (#506 AC): -enable-label-apis
  # extends enforcement to /api/v1/labels and /api/v1/label/<name>/
  # values; without it those leak cross-tenant topology to Grafana
  # variable dropdowns. (/api/v1/series is enforced regardless.)
  - -enable-label-apis
```

With default values `tenant.label` is `tenant` and `tenant.headerName` is `X-Tenant-Id`. Running the injection with `injectproxy.NewPromQLEnforcer` from the prom-label-proxy version the chart pins — the chart does not set `-error-on-replace`, so a `tenant` matcher the tenant wrote itself is overwritten rather than rejected:

```text
rate(http_requests_total[5m])
  -> rate(http_requests_total{tenant="tenant-a"}[5m]) err=<nil>
count by (tenant) (up{tenant="tenant-b"})
  -> count by (tenant) (up{tenant="tenant-a"}) err=<nil>
```

The second query probes another tenant: the `tenant-b` matcher is replaced by the caller's own `tenant-a`.

**Whitelist admission check.** Calling the admission check (`fedpolicy.AdmissionValidator.Check`) against a fake backend in which `http_requests_total` has series carrying `tenant` and `customer_email` labels, `node_load1` has only series without `tenant`, and `batch_job_failures` has no series in the last 24 hours:

```text
http_requests_total -> state=pass pii=[customer_email] err=<nil>
  reason: metric "http_requests_total" has series carrying the "tenant" label
node_load1 -> state=hard_block pii=[] err=<nil>
  reason: metric "node_load1" has samples but no series carries a "tenant" label; federating it would return an empty vector for every tenant — fix the scrape/relabel config first
batch_job_failures -> state=warn pii=[] err=<nil>
  reason: metric "batch_job_failures" has no samples in the last 24h0m0s — legitimate for a cold-start or sparse metric, but unverifiable; re-submit with force to proceed
```

`http_requests_total` passes, but its label name `customer_email` matches the personal-data heuristic, so — like `batch_job_failures` — it needs `force` and a reason to be whitelisted; `node_load1` is blocked with or without `force`.

## Consequences and known limitations

**What we get**

- Tenants get the standard Prometheus query interface and plug it into their existing Grafana and on-call flow without friction.
- Label-level isolation is guaranteed by an open-source proxy long used in production; resource isolation is enforced by the storage backend; rate limiting by the gateway. All three layers are mature components, not home-grown.
- The proxy abstracts the backend: switching the storage backend among Prometheus, Thanos and VictoriaMetrics does not change the federation interface.

**What it costs**

- Three components have to be coordinated: every upstream upgrade needs cross-layer regression testing, and a misconfiguration in any layer can cause a silent failure or a security hole. When prom-label-proxy makes an incompatible upstream change, the chart has to follow.
- VictoriaMetrics cluster isolation goes through the gateway's path rewrite instead of the proxy — one more branch in the architecture.
- Metadata-API coverage is an inconspicuous risk: it is easy to think only of `/api/v1/query` and forget `/series` and `/labels`; the E2E metadata scenario is the safety net.
- Forcing past the admission check leaves room for human judgement: the reason is kept only in tenant-api's log (the audit event and a warning; the whitelist has no git history, see [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md)); it only allows tracing after the fact, and misuse can still plant a trap.
- Every request writes an audit log line; tenants that pull at high frequency produce sizeable log volume.

**Known limitations**

- **Rate limits and the in-flight cap are counted per instance and per worker.** The per-token rate limit adds up to about 30 per minute with the default 2 replicas and about 120 per minute when autoscaling reaches its maximum of 8, outside the 15–60 range; the in-flight cap adds up to 8 with 2 replicas and 32 with 8, while a single-connection client such as Grafana is refused at its 3rd concurrent query under the default settings. An exact cluster-wide cap needs a counter shared across instances (e.g. global rate limiting backed by Redis), which does not exist.
- **A slot of a query whose client disconnected is freed only after up to 35 seconds.** If Grafana cancels a full set of queries at once, the token is wrongly refused until the leases expire; the error is towards refusing, not towards letting through. Leases use the wall clock (Envoy's Lua filter has no monotonic clock); a clock step forward or backward only expires leases early and briefly admits more, never locking slots.
- **The audit log has no central, long-term queryable compliance store.** The stdout copy lasts as long as node container log rotation; only with the platform's Vector and VictoriaLogs is it shipped to the central log store, and its retention and compliance query needs are not defined by this ADR. No per-pod PVC is written: a ReadWriteOnce PVC cannot be mounted by several gateway replicas at once, and ReadWriteMany would add an NFS / EFS dependency.
- **No subdivision within a tenant.** The whitelist and subsets have two levels only, with no "sub-team scope inside a tenant". When needed, the schema has to grow from `{platform whitelist, tenant subset}` to three levels; deferred until a tenant asks.
- **No compliance separation of duties.** Compliance, audit and operator permissions are not separated; deferred until a compliance customer (SOX, ISO 27001, SOC 2) requires it.
- **One series cap for everyone.** Every tenant gets the same caps; nothing adjusts them from historical traffic.
- **No billing by federation traffic.** The audit log only counts requests and cannot tell a pull of 10 series from one of 100,000. Billing would need the storage backend's query log (Prometheus `query_log_file`, VictoriaMetrics' query log) shipped to the central log store and an offline pipeline computing the series scanned and CPU time per `tenant_id`.
- **Cold start for new tenants.** A newly onboarded tenant with no data yet gets empty results, not errors; the tenant guide has to say so.

## Alternatives considered

### A custom federation endpoint

Add an endpoint to tenant-api that forwards to the storage backend and rewrites queries itself. Rejected:

1. Label filtering is a minefield: label sets differ across metrics (some carry `tenant`, some only `cluster_id` that has to be mapped back), and a custom filter that misses one dimension is a cross-tenant leak. prom-label-proxy has handled these edge cases in many production environments.
2. Engineering cost: months spent building something weaker than an existing open-source proxy adds no value.
3. Maintenance cost: security fixes for a custom component are ours to track.

### Storage-side permissions only

Give tenants read-only accounts on the backend and isolate through the storage layer's permissions. Rejected:

1. VictoriaMetrics has no native multi-tenant access control, and neither does Prometheus itself; it would take a third-party layer such as Cortex / Mimir, while the platform does not force customers onto a particular backend (see [`byo-prometheus-integration.md`](../integration/byo-prometheus-integration.md)).
2. It cannot stop information leaking through queries: a tenant can write `count by (tenant) (up)` to probe whether other tenants exist; file permissions or basic auth cannot stop such a query. Only injecting `{tenant="<X>"}` on the query path does — which is exactly why the proxy exists.
3. Audit gap: access control records "who connected", not "who queried what".

### Platform push

The platform pushes each tenant's metrics to the tenant with `remote_write`. Rejected:

1. The trust direction is reversed: the platform has to connect into tenant networks, and network and firewall rules explode in complexity.
2. Tenants lose control: what, when and how much are all on the platform's schedule.
3. Back-pressure: a full or slow tenant store pushes back into the platform's `remote_write` queue.
4. N tenants mean N outbound `remote_write` pipelines to operate — very poor operability.

Pulling is the basic pattern of the Prometheus ecosystem; do not go against it.

### Proxy choice: prom-label-proxy rather than vmauth

"vmauth for VictoriaMetrics customers, prom-label-proxy for Prometheus customers" was considered. Not workable:

1. vmauth is an authenticating router: it does not parse PromQL or inject labels; its multi-tenancy is only routing users to the `accountID` path of VictoriaMetrics cluster, with no isolation for single-node.
2. vmauth routes by accounts or bearer tokens in a **static** `auth.yml`, so it cannot take the RS256 JWTs tenant-api issues dynamically with a 4-hour expiry; rewriting `auth.yml` on every issuance is not feasible.

So prom-label-proxy is used throughout; VictoriaMetrics cluster is handled by the gateway's path rewrite.

## Related

- [ADR-401](./401-multi-cluster-deployment.en.md): platform-internal multi-cluster federation; complements this ADR, does not replace it.
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md): what tenant-api, which issues the tokens, is and how it writes configuration.
- [ADR-405](405-tenants-query-their-own-logs-on-the-platform.en.md): tenants query their own logs on the platform, reusing this ADR's gateway and tokens.
- [ADR-406](406-detecting-a-silently-undone-federation-token-revocation.en.md): detecting tampering with revocation records.
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md): why the whitelist and subsets live in a ConfigMap, and how they are written and restored; token records live in separate ConfigMaps and are not part of that backup.
- [`tenant-federation.md`](../integration/tenant-federation.md): tenant onboarding guide; [`victoriametrics-integration.md`](../integration/victoriametrics-integration.md): VictoriaMetrics integration.
- [`tenant-offboarding-runbook.md`](../internal/tenant-offboarding-runbook.md): clearing federation tokens and subset records when a tenant leaves.
- Implementation: `helm/federation-proxy/`, `helm/federation-gateway/` (`files/envoy.yaml`, `files/revoked_check.lua`, `files/inflight_limit.lua`, `files/audit_extract.lua`, `files/audit-metrics.vector.yaml`), `components/tenant-api/internal/federation/` (`token/`, `fedpolicy/`, `history/`), `components/tenant-api/internal/handler/federation/`, `scripts/tools/ops/federation_keygen.py`, `tests/federation-e2e/`.
