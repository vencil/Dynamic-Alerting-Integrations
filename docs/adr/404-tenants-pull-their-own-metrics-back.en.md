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

Fields, values, verdict tables, alert thresholds and where the code lives are in the [Tenant Metrics Federation Specification](../design/tenant-metrics-federation.en.md).

This ADR and [ADR-401](./401-multi-cluster-deployment.en.md) are different things: ADR-401 is **platform-internal** multi-cluster federation (a central exporter serving edge clusters); this ADR **crosses the platform boundary** — tenants take data away.

## Background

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

VictoriaMetrics **cluster version** does not go through prom-label-proxy: it already separates tenants by the `accountID` in the URL path, so the gateway's `vm-cluster` mode rewrites the path to sit under that tenant's account (`tenant_id` taken from the verified JWT). The mode has two limits. `tenant_id` must itself be the tenant's `accountID` (a decimal integer; there is no name mapping), so a tenant ID such as `db-a` gets a 403. Only paths under `/api/v1/` are forwarded, and not all of them ([details](../design/tenant-metrics-federation.en.md#request-path)).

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

The platform's tenant label in the data layer is **`tenant`**; the proxy injects this label.

For every whitelisted metric the platform **must** make sure the series stored in the backend carries the `tenant` label. Otherwise the query returns empty after the proxy injects `{tenant="<X>"}`: the tenant sees blank dashboards and reports "federation is broken", and SRE has to trace from the token all the way to the scrape config to find the cause. Infrastructure metrics get no `tenant` at scrape time ([ADR-402](./402-tenant-mapping-topologies.en.md)), so raw `container_*` and `kube_*` do not go into the whitelist; whitelist the rule packs' recording-rule outputs that already carry `tenant` instead, for example `tenant:container_*` ([typical traps](../design/tenant-metrics-federation.en.md#tenant-label-in-the-data-layer)).

### Whitelist admission check

When the platform adds metrics to the whitelist (`PUT` whitelist), tenant-api asks the backend, for each **newly added** metric: are there series carrying a `tenant` label in the last 24 hours?

- **Only "series exist, but no series carries `tenant`" is blocked, and it cannot be forced.** It means the scrape config does not label the metric; federating would be empty for every tenant. The criterion is not "some series lacks `tenant`": in a shared Kubernetes cluster, a metric like `up` carries `tenant` on tenant scrape targets and not on platform targets (kube-system, the API server); after injection each tenant sees only its own series, so the unlabelled platform series are harmless. With "any series lacks the label" as the criterion, no Kubernetes-native metric could ever be whitelisted.
- **Every other doubt is only a warning and passes with `force` plus a reason**: no series at all in the last 24 hours, a backend that cannot be queried, a label name that looks like personal data. Newly launched services and sparse metrics are legitimate, not being able to look does not prove the metric is broken, and guessing from names is inherently imprecise. Blocking everything would let a false positive lock out a legitimate operation; separating "structural error (block)" from "gap in the data's timing (warn, human confirms)" is how the platform's guards work in general, e.g. the cardinality guard in [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.en.md).
- **Series metadata API only (`GET /api/v1/series`), never a range query.** The latter would load 24 hours of raw samples into memory; a high-cardinality metric could OOM Prometheus.

The verdict table, call limits, the record a forced pass leaves and actual output are in the [specification](../design/tenant-metrics-federation.en.md#whitelist-admission-check).

### Token

- **4 hours by default; the tenant re-issues before expiry, with no sliding renewal.** Short enough that revocation matters less; long enough that re-issuing is not a nuisance; leaving out sliding renewal keeps it simple.
- **The gateway trusts only verified claims.** The tenant is decided by the `tenant_id` claim in the JWT, never by a value in the request: a tenant id in the query string or a header can be forged.
- **Issued by tenant-api, and only for a tenant declared by exactly one conf.d file** (conf.d is the git directory where the platform keeps tenant config). This reuses tenant-api's existing auth flow instead of a new service; the caller needs admin permission on the tenant. The tenant must exist because the gateway's per-tenant rate limit is keyed by the token's `tenant_id`: an admin with a prefix grant (`team-a-*`) who could issue for any name would get a fresh quota per made-up name.
- **At most 16 tokens per tenant are valid at the same time**, which bounds "rotate many tokens to multiply the quota".
- **Revocation goes through ConfigMap sync and a re-read, so it is not instant.** Detecting tampering with revocation records is [ADR-406](406-detecting-a-silently-undone-federation-token-revocation.en.md).
- **Tokens are signed with RS256, and the gateway picks the key directly by `kid` (the public key's fingerprint).** Several keys can coexist during rotation, and a flood of forged signatures does not multiply RSA verification cost.

**The gateway's rate limiting is a required compensating control alongside revocation**: before a revocation takes effect, or if revocation fails, a leaked token stays usable for its remaining lifetime; rate limiting ensures that even concurrent abuse cannot saturate the backend's CPU. Without it, a 4-hour exposure becomes a 4-hour denial-of-service window.

Endpoint error codes, the issuance rate, where the revoked set lives and how the key is generated are in the [specification](../design/tenant-metrics-federation.en.md#token).

### Three-layer resource protection

prom-label-proxy is a thin intermediary: it parses PromQL, injects the label and forwards the request unchanged. It does not parse responses or track per-token state, so it cannot enforce series caps or concurrency. Resource protection is therefore split over three layers, which a request passes in this order:

- **Gateway (Envoy)**: per-IP, per-token and per-tenant rate limits, plus a cap on each token's queries in flight — against token-level abuse.
- **Proxy (prom-label-proxy)**: forces `{tenant="<X>"}` in — the core of tenant isolation.
- **Storage backend**: per-query resource caps, so one query cannot exhaust memory.

All three are required, and their duties must not be misplaced: expecting the proxy to enforce series caps ends with writing a custom intermediary after all, defeating the point of not writing our own endpoint.

#### Storage backend query caps

The storage backend itself limits the samples or series one query may read, and how long it may run. The platform's bundled Prometheus is already set (at most 5M samples and 25 seconds per query); VictoriaMetrics is not a component the platform deploys, and whoever runs it applies the [specification's settings table](../design/tenant-metrics-federation.en.md#storage-backend-query-caps).

**Timeouts must be shorter inside than outside, never equal**: storage backend 25 seconds, gateway route 30 seconds. The inner layer timing out first is what kills the query, frees memory and returns a precise error code for the gateway to log. With equal timeouts they race: the gateway's clock starts when the request arrives, so it answers 504 first while Prometheus is still running, and the clean error has nowhere to go.

#### Gateway verification, revocation and rate limiting

The gateway is Envoy (a distroless image: only the binary and required libraries, no shell or package manager), shipped as `helm/federation-gateway`. The deciding reason for Envoy: the RS256 verification that must not be wrong is done by the native `jwt_authn` filter, pure configuration, no verification code of our own.

- **Cheap checks run first.** The per-IP limit comes before verification, so a flood of forged tokens is dropped before any RSA work is spent on it; only after verification come the revoked set, then the per-token and per-tenant rate limits.
- **The rate limits are keyed by the verified `token_id` and `tenant_id`, not by IP**; otherwise tenants behind the same corporate NAT would affect each other. The per-token limit stops abuse of one leaked token; the per-tenant limit stops "rotate through up to 16 tokens to multiply the quota".
- **The per-token target is a sustained ~30 requests per minute, tunable from 15 to 60 per minute.** General web-API rates (e.g. 10 per second) are deliberately not used: PromQL queries are CPU- and memory-heavy, and one leaked token at 10 per second for 4 hours is over 140,000 queries — enough to saturate the backend.
- **Each token's queries in flight are capped as well**; over the cap gets 429. Rate limits govern how many queries *start* per minute, not a leaked token holding several slow queries open at once.
- **Rate limits and the in-flight cap are counted per Envoy instance**: with N replicas the effective limit is N times higher. They are soft, approximate controls; the hard cap is in the storage backend.
- **In `prom-label-proxy` mode, Prometheus `remote_read` (`/api/v1/read`) gets 403**: prom-label-proxy cannot inject labels into it.

The full filter order, the values, and how in-flight slots are counted and released are in the [specification](../design/tenant-metrics-federation.en.md#gateway-verification-revocation-and-rate-limiting).

#### Proxy injects the tenant label

At this layer prom-label-proxy does exactly one thing: force `{tenant="<X>"}` into every selector. `<X>` comes from the `X-Tenant-Id` header set by the gateway, never from the tenant.

Injection must cover both the **query API** and the **metadata API**. Grafana's variable dropdowns (e.g. `label_values(pod)`) use `/api/v1/series`, `/api/v1/labels` and `/api/v1/label/<name>/values`; left open, tenant A would see tenant B's pod names, instances and hostnames in its own Grafana dropdowns. The chart hard-codes `-enable-label-apis`, which extends injection to `/api/v1/labels` and `/api/v1/label/<name>/values` (`/api/v1/series` is injected regardless of the flag), and does not allow overriding it.

Those three are the most common, not all of them; the full HTTP API surface is guarded by the federation E2E ([expected result per kind of endpoint](../design/tenant-metrics-federation.en.md#proxy-injects-the-tenant-label)).

### Audit log and metrics

Audit has two dimensions, stored in different places.

**Data plane: who queried what.** Produced by the gateway, because only the gateway holds the claims verified by `jwt_authn` (the proxy never sees the token). One JSON line per request, with the tenant, `token_id`, query and status code; a sidecar in the same pod turns it into the per-tenant metric `tenant_federation_requests_total`. The record of truth goes to stdout and lasts only until the node rotates container logs (the copy the sidecar reads is scratch, deleted with the pod), unless the platform's Vector and VictoriaLogs are installed.

- "How many series were returned" is deliberately not logged: it would require Envoy to buffer and parse response bodies, which is too expensive; resource caps are enforced by the storage backend, not by log statistics. Nor is "which whitelist rule matched": the whitelist is not enforced on the query path.
- The metric counts only requests with a `tenant_id`: a forged or expired JWT is stopped before claims are injected (401) and is not counted; a revoked token is a valid JWT, gets 403 and is counted.

**Control plane: who authorised what.** No new storage; two existing places are used: token issuance and revocation in the `tenant-federation-store` ConfigMap, and whitelist and subset changes in the state store's `state_write` audit event (see [ADR-300 §Audit](./300-runtime-state-lives-in-a-configmap-state-store.en.md)). Revoked or expired tokens are removed from the former and kept only best-effort in `tenant-federation-history` (7 days by default), with no guarantee of completeness.

Together with tenant-api's request log these are log-level records only and **cannot serve as a billing basis**: the audit log records the **number** of requests, not query **cost** (series scanned, CPU spent).

Log fields and where the log is kept, the `status` buckets, alert thresholds and token-record retention are in the [specification](../design/tenant-metrics-federation.en.md#audit-log-and-metrics).

### Example

**The label the proxy injects.** Running the injection with `injectproxy.NewPromQLEnforcer` from the prom-label-proxy version the chart pins — the chart does not set `-error-on-replace`, so a `tenant` matcher the tenant wrote itself is overwritten rather than rejected:

```text
rate(http_requests_total[5m])
  -> rate(http_requests_total{tenant="tenant-a"}[5m]) err=<nil>
count by (tenant) (up{tenant="tenant-b"})
  -> count by (tenant) (up{tenant="tenant-a"}) err=<nil>
```

The second query probes another tenant: the `tenant-b` matcher is replaced by the caller's own `tenant-a`.

The arguments the chart passes to the proxy and the admission check's actual output are in the specification, under [Proxy injects the tenant label](../design/tenant-metrics-federation.en.md#proxy-injects-the-tenant-label) and [Whitelist admission check](../design/tenant-metrics-federation.en.md#whitelist-admission-check).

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

- **Rate limits are counted per instance; the in-flight cap is counted per worker.** The per-token rate limit adds up to about 30 per minute with the default 2 replicas and about 120 per minute when autoscaling reaches its maximum of 8, outside the 15–60 range; under the in-flight cap, a single-connection client such as Grafana is refused at its 3rd concurrent query under the default settings. An exact cluster-wide cap needs a counter shared across instances (e.g. global rate limiting backed by Redis), which does not exist.
- **A slot of a query whose client disconnected is freed only after up to 35 seconds.** If Grafana cancels a full set of queries at once, the token is wrongly refused until the slots are freed; the error is towards refusing, not towards letting through. Only a jump of the system clock briefly lets extra queries through.
- **The audit log has no central, long-term queryable compliance store.** The stdout copy lasts as long as node container log rotation; only with the platform's Vector and VictoriaLogs is it shipped to the central log store, and its retention and compliance query needs are not defined by this ADR. No per-pod PVC is written: a ReadWriteOnce PVC cannot be mounted by several gateway replicas at once, and ReadWriteMany would add an NFS / EFS dependency.
- **No subdivision within a tenant.** The whitelist and subsets have two levels only, with no "sub-team scope inside a tenant". When needed, the schema has to grow from `{platform whitelist, tenant subset}` to three levels; deferred until a tenant asks.
- **No compliance separation of duties.** Compliance, audit and operator permissions are not separated; deferred until a compliance customer (SOX, ISO 27001, SOC 2) requires it.
- **One series cap for everyone.** Every tenant gets the same caps; nothing adjusts them from historical traffic.
- **No billing by federation traffic.** The audit log only counts requests and cannot tell a pull of 10 series from one of 100,000. Billing would have to be computed from the storage backend's query log ([how](../design/tenant-metrics-federation.en.md#audit-log-and-metrics)).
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

- [Tenant Metrics Federation Specification](../design/tenant-metrics-federation.en.md): this ADR's fields, values, verdict tables, alert thresholds and where the code lives.
- [ADR-401](./401-multi-cluster-deployment.en.md): platform-internal multi-cluster federation; complements this ADR, does not replace it.
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.en.md): what tenant-api, which issues the tokens, is and how it writes configuration.
- [ADR-405](405-tenants-query-their-own-logs-on-the-platform.en.md): tenants query their own logs on the platform, reusing this ADR's gateway and tokens.
- [ADR-406](406-detecting-a-silently-undone-federation-token-revocation.en.md): detecting tampering with revocation records.
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.en.md): why the whitelist and subsets live in a ConfigMap, and how they are written and restored; token records live in separate ConfigMaps and are not part of that backup.
- [`tenant-federation.en.md`](../integration/tenant-federation.en.md): tenant onboarding guide; [`victoriametrics-integration.md`](../integration/victoriametrics-integration.md): VictoriaMetrics integration.
- [`tenant-offboarding-runbook.md`](../internal/tenant-offboarding-runbook.md): clearing federation tokens and subset records when a tenant leaves.
