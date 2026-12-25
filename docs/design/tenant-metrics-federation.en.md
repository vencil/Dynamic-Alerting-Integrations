---
title: "Tenant Metrics Federation Specification"
tags: [architecture, federation, multi-tenant, security, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Tenant Metrics Federation Specification

> **Language / 語言：** [中文](./tenant-metrics-federation.md) | **English (Current)**

> ← [Back to the main document](../architecture-and-design.en.md)

The details of issuing tokens, admitting metrics to the whitelist, the gateway, the proxy and the audit when tenants pull their own metrics back from the platform: fields, values, verdict tables, error codes and alert thresholds. **What was decided and why** is in [ADR-404](../adr/404-tenants-pull-their-own-metrics-back.en.md); the caps and response codes a tenant runs into are in the [tenant onboarding guide](../integration/tenant-federation.md) (Chinese).

Section names match ADR-404: where a code comment says "ADR-404 §Token", the decision is in the ADR's §Token and the details are under Token here. Isolation versus governance, and how the three layers of resource protection divide the work, are in the ADR only.

## Request path

VictoriaMetrics **cluster version** does not go through prom-label-proxy: it already separates tenants by the `accountID` in the URL path, so the gateway's `vm-cluster` mode rewrites `/api/v1/` to `/select/<tenant_id>/prometheus/api/v1/` (`tenant_id` taken from the verified JWT). The mode has two limits. `tenant_id` must itself be the tenant's `accountID` (a decimal integer from 1 to 4294967295; there is no name mapping), so a tenant ID such as `db-a` gets a 403. Only paths under `/api/v1/` are forwarded and everything else gets a 403, as do `/api/v1/rules`, `/api/v1/alerts` and `/api/v1/notifiers`: with `-vmalert.proxyURL` set, vmselect hands those to vmalert without the account.

The endpoints each mode allows are also listed in the [federation-gateway chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/federation-gateway/README.md#supported-read-apis).

## Tenant label in the data layer

The platform's tenant label in the data layer is **`tenant`** (Prometheus relabel `target_label: tenant`, threshold-exporter and the rule packs all use it); the proxy injects this label (`tenant.label` in `helm/federation-proxy`, default `tenant`). The tenant claim in the JWT is named `tenant_id`; it lives in a separate namespace from metric labels and need not match. The inventory of tenant labels in the data layer is in [`federation-label-enrichment-audit.md`](../internal/federation-label-enrichment-audit.md).

Typical traps are metrics that natively carry no `tenant`, such as cAdvisor's `container_*`, node-exporter's `node_*`, kube-state-metrics' `kube_*`, and metrics forwarded from an upstream Prometheus that did not label them.

## Whitelist admission check

- **Ask `metric{tenant!=""}` first**: the filter is resolved by the TSDB (Prometheus' time-series database) index at almost no cost; non-empty means pass. Only if it is empty, ask whether `metric` has any series at all.
- Every call carries `limit=1`, reads at most 1 MiB of response body and times out after 5 seconds, so the check cannot become a resource sink itself. One `PUT` may add at most 30 metrics, with at most 8 checks running in parallel.

| Observation | Outcome | Why |
|---|---|---|
| Series carrying `tenant` exist | Pass | Federatable; unlabelled platform series of the same metric do not matter |
| Series exist, but **none** carries `tenant` | Blocked (400), cannot be forced | The scrape config does not label it; federating would be empty for every tenant |
| No series at all in the last 24 hours | Warning: 400 without `force`, passes with `force` plus a reason | Newly launched services and sparse weekly metrics are legitimate; a hard block would jam legitimate whitelist updates |
| Backend unreachable or timed out | Same as the row above | Not being able to look proves nothing is wrong with the metric |
| A label **name** looks like personal data (`email`, `customer`, `user_ip`, …) | Same as the row above | Guessing from names is inherently imprecise; a human decides |

On a forced pass, tenant-api writes a warning log line (operator, reason, metrics) and puts the same content into the audit event of that state-store write (the `notes` field of `state_write`).

**Actual output.** Calling the admission check (`fedpolicy.AdmissionValidator.Check`) against a fake backend in which `http_requests_total` has series carrying `tenant` and `customer_email` labels, `node_load1` has only series without `tenant`, and `batch_job_failures` has no series in the last 24 hours:

```text
http_requests_total -> state=pass pii=[customer_email] err=<nil>
  reason: metric "http_requests_total" has series carrying the "tenant" label
node_load1 -> state=hard_block pii=[] err=<nil>
  reason: metric "node_load1" has samples but no series carries a "tenant" label; federating it would return an empty vector for every tenant — fix the scrape/relabel config first
batch_job_failures -> state=warn pii=[] err=<nil>
  reason: metric "batch_job_failures" has no samples in the last 24h0m0s — legitimate for a cold-start or sparse metric, but unverifiable; re-submit with force to proceed
```

`http_requests_total` passes, but its label name `customer_email` matches the personal-data heuristic, so — like `batch_job_failures` — it needs `force` and a reason to be whitelisted; `node_load1` is blocked with or without `force`.

## Token

| Item | Approach |
|---|---|
| Issuance | tenant-api `POST /api/v1/federation/tokens`; the caller needs admin permission on the tenant. Tokens are issued only for a tenant declared by exactly one conf.d file (any depth, and a file declaring several tenants counts); none declaring it gives 404, two give 409, checked after the permission check |
| Issuance rate | At most 5 per tenant per minute. The cap protects the token store from a runaway client rewriting it over and over |
| Lifetime | 4 hours by default (`--federation-token-ttl` or `TA_FEDERATION_TOKEN_TTL`) |
| Scope binding | The JWT carries a `tenant_id` claim; the gateway sets the tenant only from the verified claim |
| Revocation | `DELETE /api/v1/federation/tokens/{id}` adds the `token_id` to the revoked set (`revoked.txt`) in the `tenant-federation-store` ConfigMap; the gateway mounts that ConfigMap, each worker re-reads it every 30 seconds, and a listed token gets 403 |
| Renewal | The tenant re-issues before expiry |
| Per-tenant cap | At most 16 tokens valid at the same time |

**Signing key**: the RS256 key is generated and rotated by `da-tools fed-key`. The private key is written straight to stdout as a Kubernetes Secret manifest (never to disk); the public key is written as a JWKS (the JSON format for a set of public keys) for the gateway. Each public key's `kid` is its RFC 7638 thumbprint (a deterministic fingerprint of the public key); tenant-api computes the same thumbprint over the key it loads and puts it in `kid` when signing, so the gateway's `jwt_authn` picks the key by `kid` directly, and a flood of forged signatures does not multiply RSA verification cost while the JWKS holds several keys during rotation. Planned rotation and private-key compromise are handled in [`federation-key-rotation-runbook.md`](../internal/federation-key-rotation-runbook.md).

## Storage backend query caps

| Backend | Setting | Starting value (tune to real queries after launch) | Notes |
|---|---|---|---|
| Prometheus | `--query.max-samples` | 5M (tunable 5M–50M; native default 50M) | A conservative start above "1000 series × 1 day × 30s scrape ≈ 3M" |
| Prometheus | `--query.timeout` | 25s | See Timeouts below |
| VictoriaMetrics | `-search.maxUniqueTimeseries` | 100k (tunable 50k–300k) | Enough for cluster-level dashboard panels; stops accidental high-cardinality queries such as `count by (instance) (...)` |
| VictoriaMetrics | `-search.maxSamplesPerQuery` | Set by the backend's memory; not measured in this project | Caps the samples one query reads, the same purpose as `--query.max-samples` |
| VictoriaMetrics | `-search.maxQueryDuration` | 25s | See Timeouts below |

The platform's bundled Prometheus (`k8s/03-monitoring/deployment-prometheus.yaml`) sets `--query.max-samples=5000000` and `--query.timeout=25s`; above `--query.max-samples` Prometheus answers 422. VictoriaMetrics is not a component the platform deploys; whoever runs it applies the table above.

**Timeouts**: storage backend 25 seconds, gateway route 30 seconds; shorter inside than outside, never equal. The reason is in the ADR, under Storage backend query caps.

## Gateway verification, revocation and rate limiting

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

- The per-token target is a sustained ~30 requests per minute (matching Grafana's default 30-second refresh on a multi-panel dashboard), tunable from 15 to 60 per minute. The chart defaults are per instance: per token, burst 10 and sustained 15 per minute (about 30 in total with the default 2 replicas); per tenant, burst 20 and sustained 60 per minute; per IP, burst 200 and sustained 100 per second.
- **Per-token in-flight limit**: each token's queries in flight are capped, by default 4 per instance (`inflightLimit.maxPerToken`; a tenant's Grafana, self-managed alert evaluation and on-call queries rarely exceed 3 at once). A request over the cap gets 429 and is recorded as `rate_limited` in the audit log and metric, the same bucket as rate limiting. This check is the last filter before the router: a slot is taken at the moment the request is actually forwarded, and a refused request has already passed the audit Lua, so the log shows what it queried.
  - **The count is kept per Envoy worker (request-handling thread)**: Envoy's Lua filter has no memory shared between workers. Each worker gets `maxPerToken ÷ concurrency` rounded down, at least 1; a token can have at most `concurrency ×` that number on one instance. A single connection (HTTP/2, or one keep-alive connection) lands on one worker and only gets that worker's share. With the default 4 and 2 workers, that is 2 per connection and 4 per instance; `concurrency` 1 gives exactly 4 per instance. When the worker count does not divide the cap, the instance limit drifts from the setting (3 with `concurrency` 3, 8 with 8); the chart does not reject such settings.
  - **Routes the gateway answers itself take no slot**: the emergency-block 503, the `remote_read` 403 and the log-query mode's default-deny 403 are not forwarded upstream, and the filter skips them; a token at its cap still gets that route's own 403 / 503, not 429.
  - **A slot is released when the response ends**, including errors the gateway produces before response headers are sent (route-timeout 504, upstream-reset 503). When the **client disconnects mid-query** (e.g. Grafana cancels a query), Envoy's Lua filter gets no notification, so the slot is released when its lease expires: each slot lapses 35 seconds after it was taken (the 30-second route timeout plus 5). The route timeout covers the whole upstream response, so a slot older than 35 seconds can never belong to a running query, and the count does not leak. Leases use the wall clock (Envoy's Lua filter has no monotonic clock); a clock step forward or backward only expires leases early and briefly admits more, never locking slots.
  - **The count is also per instance**: the in-flight cap adds up to 8 with 2 replicas and 32 with 8.
- In `prom-label-proxy` mode, Prometheus `remote_read` (`/api/v1/read`) gets 403: prom-label-proxy cannot inject labels into it. The path is normalised before routing (duplicate slashes merged, `.` / `..` resolved, `%2F` decoded), so variants such as `/api/v1//read` and `/api/v1%2Fread` are blocked too.

The size of the tables the rate limiters count in, what happens when they fill, and all chart values are in the [federation-gateway chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/federation-gateway/README.md#rate-limits-are-soft).

## Proxy injects the tenant label

The chart's proxy container arguments:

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

With default values `tenant.label` is `tenant` and `tenant.headerName` is `X-Tenant-Id`.

The full HTTP API surface is guarded by the federation E2E (the metadata-API scenario in `tests/federation-e2e/test_federation_e2e.py`): endpoints the proxy serves (query, metadata, rules, alerts) are all scoped to the tenant; endpoints it does not serve (`/api/v1/targets`, `/api/v1/metadata`, `/api/v1/status/config` and `/api/v1/status/tsdb`, the admin API, `/api/v1/write`) never return 200.

## Audit log and metrics

**Data plane: who queried what.** One JSON line per request, with fields: `ts`, `tenant_id`, `token_id`, `account_id` (set only in [ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.en.md)'s log-query mode), `method`, `path` (without the query string, so a token placed in the URL is not logged; truncated to 2048 characters), `query`, `status` (raw HTTP code), `duration_ms`, `upstream`, `response_flags`, `admitted` (`"true"` when the request passed the per-tenant rate limit; the tenant log projection uses it to count quota separately, see ADR-405).

- `query`: Envoy's access log has no variable for the request body, so the audit Lua extracts the PromQL uniformly: from the query string for GET, from the form body for POST. The buffer and the audit Lua run **after** the rate limits, so rate-limited requests are never buffered into Envoy memory.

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

- Token issuance and revocation: the token records in the `tenant-federation-store` ConfigMap (`token_id`, `tenant_id`, `issued_by`, `issued_at`, `expires_at`) and the revoked set. A record is removed there once the token is revoked or expires; ended tokens are also recorded in the `tenant-federation-history` ConfigMap (7 days retention and at most 500 revoked plus 500 expired entries by default; best effort, not guaranteed complete; written by the same writer as the revoked set, so not evidence of a revocation — see [ADR-406](../adr/406-detecting-a-silently-undone-federation-token-revocation.en.md)).
- Whitelist and subset changes: the state store's `state_write` audit event, which on a forced pass includes the reason (see [ADR-300 §Audit](../adr/300-runtime-state-lives-in-a-configmap-state-store.en.md)).

**Billing**: the audit log only counts requests and cannot serve as a billing basis. Billing would need the storage backend's query log (Prometheus `query_log_file`, VictoriaMetrics' query log) shipped to the central log store and an offline pipeline computing the series scanned and CPU time per `tenant_id`.

## Where the code lives

- Charts: `helm/federation-proxy/`, `helm/federation-gateway/` (`files/envoy.yaml`, `files/revoked_check.lua`, `files/inflight_limit.lua`, `files/audit_extract.lua`, `files/audit-metrics.vector.yaml`)
- tenant-api: `components/tenant-api/internal/federation/` (`token/`, `fedpolicy/`, `history/`), `components/tenant-api/internal/handler/federation/`
- Key tool: `scripts/tools/ops/federation_keygen.py`
- End-to-end tests: `tests/federation-e2e/`
