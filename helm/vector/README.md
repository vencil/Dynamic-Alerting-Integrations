# vector Helm chart

Node-level log shipper for the platform log-aggregation pipeline ([#539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/539) Phase 1).

Built on **Vector** (`timberio/vector:0.64.0-distroless-libc`) — sink-agnostic, VRL-transformable. The Vector pick over Fluent Bit / Promtail / Alloy is recorded in the source issue §3 (Promtail deprecated; Alloy loses home turf with VictoriaLogs; VRL is the right tool for the demux that matters).

## Pipeline

```
kubernetes_logs (source, this-node pods only — VECTOR_SELF_NODE_NAME)
        │
        ▼
origin_split (transform, route — ADR-406 / #1234)
   │  keys ONLY on pristine .kubernetes.* (the payload is not merged yet,
   │  so a log producer cannot forge its own origin)
   │  #1288: each branch requires the producer's pod label AND its NAMESPACE
   │  (evidenceChannel.podNamespace / .gatewayNamespace; "" disables). A pod
   │  declares its own labels but cannot choose its namespace, so the label
   │  alone selects a shape, never a producer. A labelled row from anywhere
   │  else matches neither branch and lands in the unconsumed _unmatched.
   │  ⚠️ Bar-raising, NOT producer authentication — within the bound namespace
   │  the label is still self-declared, and the gateway's namespace is shared.
   │
   ├── .gateway ──▶ demux (transform, VRL)
   │                  │  parse_json(.message)
   │                  │    success → log_type=federation_audit + merge parsed fields
   │                  │    fail    → log_type=gateway_operational (raw .message kept)
   │                  │  stream-field promotion: app / k8s_namespace
   │                  │
   │                  ▼
   │               victorialogs (sink — elasticsearch _bulk → /insert/elasticsearch/)
   │
   └── .evidence ─▶ federation_evidence (transform, VRL — ADR-406 §證據通道)
                      │  parse_json(.message) + deep merge  ⛔ load-bearing
                      │  DROP every row that is not one of the two federation
                      │    evidence events (tenant-api logs the operator's
                      │    email on every request — ADR-406 §事件不帶租戶識別碼)
                      │  log_type=federation_evidence
                      │
                      ▼
                   victorialogs (same 0:0 sink, second input — NEVER a tenant partition)
```

## Critical VRL decisions (from #539 §3)

| Decision | Why |
|---|---|
| **Demux on parse-success**, not `exists(.tenant_id)` | JWT-failure requests have no `tenant_id` (jwt_authn rejects before claim injection) but are forensically valuable (attack-scan evidence) |
| **Operational logs not dropped** — routed to `log_type=gateway_operational` | Without this the pipeline loses Envoy operational visibility — strictly worse than today. With this, those logs become centrally queryable for the first time. |
| `pod_name`, `token_id`, `query` are **data fields**, not stream fields | HPA churn / high cardinality would explode the stream index; bounded keys only on `_stream_fields` |

The stream-field set is locked at the values level (`streamFields`) — changing it after data is ingested splits the stream tree and requires a re-index. The default `[app, k8s_namespace, log_type, tenant_id, status]` matches #539 §3's load-bearing schema table.

## Source scope

`source.extraLabelSelector` defaults to the set selector `app.kubernetes.io/name in (federation-gateway,tenant-api)`. Per #539 §7 non-goals this is **not** a general platform log roll-up — every new consumer opens its own ticket, and both members here have one.

`tenant-api` was added by ADR-406 / [#1234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1234): it is the producer of the federation revocation evidence events the reconciler queries. The original design assumed those events already reached VictoriaLogs "via the existing Vector pipeline" — they did not, because this selector did not match tenant-api, so the reconciler's evidence query returned zero rows forever and the un-revoke tamper-evidence control was a silent no-op.

A **set selector** rather than a second `additionalSources` entry is deliberate: two `kubernetes_logs` sources sharing one `data_dir` have undocumented checkpoint behaviour, and overlapping selectors double-ingest. One source, one checkpoint namespace, split downstream by `origin_split`.

⚠️ The selector matches `app.kubernetes.io/name`, which `helm/tenant-api` sets on the pod. If you run tenant-api from your own manifests, that label is what puts it on the evidence channel.

⛔ **A miss here is COVERED, but by an alert — not by anything in this chart.** An evidence channel that collects nothing is otherwise indistinguishable from "no revocations happened": the reconciler queries a reachable store, gets zero rows, and reports a clean all-clear with a fresh `last_reconcile_ts`. What closes that is `FederationRevocationEvidenceChannelDown` (critical, `federation_revocation_channel_up == 0 for 15m`, in `k8s/03-monitoring/configmap-rules-platform.yaml`): tenant-api emits a `federation_revocation_channel_heartbeat` canary every 5m down this exact transform and sink path, and its absence from the store pages.

So **narrowing this selector so tenant-api is no longer tailed pages within ~15m** — it does not fail silently. Two ways to defeat that safety net anyway, both worth knowing before you edit values:

- Removing tenant-api from the selector **while the canary event is also removed from `evidenceChannel.events`** — then nothing is expected and nothing alerts.
- Pointing the alert at a reconciler that cannot reach VictoriaLogs at all: a query failure is fail-CLOSED and holds `channel_up` at its previous value, surfacing as `FederationRevocationReconcileStale` rather than as a dead channel. That is deliberate (an outage must not read as "the evidence path is severed"), but it means a *permanently* unreachable store shows up as staleness only.

⚠️ Note on today's state: the two alerts above are currently **firing-by-default**, not quietly green — the reconciler's pinned `da-tools:v2.9.0` image does not yet contain `_federation_revocation_reconciler.py` (registered in the #1240 image-pin EXEMPTIONS; the fix is the next `tools/v*` release), so `ReconcileStale` fires. The silent false-green is what appears **after** that is fixed, which is exactly what the canary is here to prevent.

## Tenant-sanitized projection (ADR-405 §平台副本與租戶副本 — [#609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/609))

Off by default. With `logProjection.enabled`, the chart fans out a **second, sanitized** copy of each projected tenant's `federation_audit` rows into that tenant's native VictoriaLogs `(AccountID, ProjectID=0)` partition — so a tenant can query the platform's operational logs *about itself* without seeing infra topology or another tenant's rows. The platform full copy keeps flowing to the primary `victorialogs` sink (`0:0`) **unchanged**.

**Who is projected is not written in values.** A tenant is projected when tenant-api's AccountID ledger (`_account_registry.yaml` in the `tenant-api-state` ConfigMap) holds an AccountID for it **and** its conf.d config sets `_log_projection: enable`. The ledger gives every tenant an id and never takes one back, so holding an id is not a request to be projected; the conf.d flag is.

```yaml
# values.yaml
logProjection:
  enabled: true
  state:
    namespace: tenant-api        # where tenant-api and its tenant-api-state ConfigMap run
  confd:
    namespace: monitoring        # the threshold-exporter release's namespace
```

```yaml
# threshold-exporter values — the same install
logProjectionReader:
  enabled: true
  namespace: logging             # this (vector) release's namespace
```

conf.d is read through the exporter chart, not by name from here: since ADR-207 the exporter mounts ConfigMaps named by their content hash, which a Role in this chart could not name in advance. The exporter chart renders an index ConfigMap (`logProjection.confd.indexName`, default `threshold-config-index`; key `configmaps.json`, a JSON array of the names it mounts, in mount order) and a Role with `get` on the index and on exactly those names, bound to this chart's generator ServiceAccount (`vector-log-projection`) across namespaces. The generator reads the index, then each listed ConfigMap, and decodes them as the exporter does. A ConfigMap key present in two listed ConfigMaps is refused.

```yaml
# conf.d — per tenant
tenants:
  tenant-alpha:
    _log_projection: enable
```

How it works: the chart renders the Vector config as a **template** (ConfigMap key `vector-template.yaml`) whose tenant parts are placeholders, and runs tenant-api's `log-projection run` as a separate one-replica Deployment, `<vector>-log-projection` (strategy `Recreate`), with its own ServiceAccount. Every `logProjection.generator.interval` (30s) the generator reads the ledger, the tenants' visibility selections and conf.d through the Kubernetes API — `get` on the named state ConfigMap through this chart's Role, and on conf.d's index and the ConfigMaps it lists through the exporter chart's Role — fills the template, and writes the result into one output ConfigMap, `<vector>-projection`, in the release namespace (`get`/`update` on that one ConfigMap only; no list, watch, create or delete). The write is an Update over the resourceVersion it read (compare-and-swap: the API server refuses it if anything changed the object since), and a result identical to the stored one is not rewritten. The output holds `vector.yaml` (the config), `accounts.json` (every tenant→AccountID ever written) and the annotation `dynamic-alerting.io/log-projection-config-hash`. The chart renders that ConfigMap **without data**, so `helm upgrade` or a GitOps sync never overwrites what the generator wrote.

Every Vector pod mounts the output ConfigMap as a directory at `/etc/vector` (never with `subPath`, which is never updated) and runs `--watch-config --watch-config-method=poll --watch-config-poll-interval-seconds=<logProjection.watchPollIntervalSeconds>` (default 15): the kubelet updates a ConfigMap mount by swapping the directory's `..data` symlink, which inotify (Vector's default watch method) does not see and polling does (measured on Vector 0.62.0). A change therefore takes effect after the generator interval, the kubelet's ConfigMap sync (about a minute) and one poll. A tenant turned on or off takes effect that way, with no `helm upgrade` and no rollout. Every line of VRL and every routing condition stays in this chart; the generator only fills data in. On a fresh install, until the generator's first write the ConfigMap has no `vector.yaml` and Vector exits and restarts until it appears (first install only). Later, if the generator is down, Vector pods keep the last config: it lives in the API server, shared by every pod.

Reload is confirmed by hash, which is why `logProjection.enabled` requires `metrics.enabled` (the render fails otherwise): the template carries `__DA_CONFIG_HASH__`, which the generator fills with the first 16 hex digits of the SHA-256 of the rendered config. Each Vector pod exports the hash of the config it runs as `vector_projection_config_info{config_hash}` (a `static_metrics` source); the generator exports the hash of the config in the output ConfigMap as `da_log_projection_config_info{config_hash}`.

| Fault | What it does |
|---|---|
| An input it cannot read or use (API error, a damaged ledger or visibility record, a ledger schema newer than the pinned tenant-api reads, an unparseable conf.d file, an unreadable output ConfigMap or a damaged `accounts.json`) | Writes nothing; the last config stays in force (`da_log_projection_read_failures_total{source}`: `state`, `confd`, `output`) |
| A tenant whose AccountID differs from the one written before, or an id written for another tenant | Refuses the whole result; the last config stays in force (`da_log_projection_refused_total{reason="account_changed"}`) |
| The result would hold more than a ConfigMap may (1 MiB, counted as the API server counts it; with this chart's template about 50 KB, plus 32 B per projected tenant with 8-character ids, 142 B with 63-character ids, plus 16 B / 71 B in `accounts.json` for every tenant EVER projected (kept after offboarding), so about 4,600 tenants at the longest ids with none offboarded) | Refuses the result without sending it; the last config stays in force (`da_log_projection_refused_total{reason="too_large"}`). `LogProjectionOutputNearLimit` warns at 85% (`da_log_projection_output_bytes` / `da_log_projection_output_limit_bytes`) |
| The write fails (an API error, or a conflict: something else changed the ConfigMap) | The last config stays in force (`da_log_projection_write_failures_total`) |
| The output holds no config yet and no input is usable | Writes the config with no tenant — platform 0:0 only (`da_log_projection_empty_fallback`) |
| A Vector pod does not load the new config (it keeps running the old one when a new one is invalid) | That pod keeps reporting the old hash in `vector_projection_config_info` |

The generator image is tenant-api's (`logProjection.generator.image`), so the ledger and the visibility records are read by tenant-api's own parsers. With `logProjection.enabled`, its `tag` (or `digest`) is required: this chart is installed from the repo, so it sets no default until a tenant-api release that has `log-projection` exists, and the render fails without one ([#4483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4483)). The tag does not have to follow every tenant-api release: only a change of the generator or of the record formats needs a bump. `logProjection.generator.nodeSelector` and `.tolerations` place its pod. ⚠️ A Role cannot narrow to keys, so the generator's ServiceAccount can read the whole of both input ConfigMaps (conf.d may hold SMTP passwords and webhook URLs). Only the generator's pod holds that account; the Vector DaemonSet's ServiceAccount reads no ConfigMap at all (only pods, namespaces and nodes, for `kubernetes_logs`).

| Property | How |
|---|---|
| **Eligibility filter** | `tenant_eligible` (filter, `demux` → `tenant_project`) passes only `log_type == "federation_audit"`. Every other demux row (gateway_operational / prometheus_query_log / suspicious_audit) is dropped there, so `tenant_project`'s discard counter is no longer dominated by traffic volume — it carries only audit rows it could not project (`intentional="true"`) and VRL runtime errors (`intentional="false"`). |
| **Fail-closed** | `tenant_project` (remap) runs `drop_on_abort` + `drop_on_error` + `reroute_dropped:false`. Blank / unknown `tenant_id` → `abort` → dropped from the tenant branch. Non-JSON (parse-error) rows never get here: `demux` marks them `gateway_operational` and `tenant_eligible` drops them. Its own non-audit `abort` stays as defense in depth (unreachable while `tenant_eligible` is in place). No `account_id` stamped → the row never reaches the tenant sink. |
| **Ledger-shaped id only** | `tenant_valid` (filter) passes a row only when `account_id` is an integer ≥ 1000. The id is rendered verbatim into the sink's `AccountID` header, so any other shape (absent, null, `""`, a string, an object, a boolean, a reserved id) is dropped — `""` would otherwise render `0`, the platform's own partition. |
| **Per-tenant fairness** | `tenant_fair` (throttle, keyed by `account_id` and the row's class) gives each tenant two token buckets, one for rows the gateway marked `admitted` and one for refused rows, each (Vector's throttle is GCRA): a burst of `tenantProjectionRatePerTenant` rows, then one row back every 60 s / that value, i.e. that many per minute on average (default 640 = the most ONE gateway release admits per tenant: (perTenant burst 20 + 60 per minute) × 8 replicas; with both a metrics and a logs gateway release installed, both write audit rows, so multiply by the number of releases). Every gateway request writes an audit row, refused ones (429) included, so without it one tenant's flood would fill the buffer all tenants share. At the default, live admitted rows never reach their budget, even during the tenant's own refused flood. The throttle counts Vector's processing time, not the request time, so a backlog read at once (Vector resuming from its checkpoint after downtime) can exceed it and lose its excess from the tenant's copy. The worst case per tenant is twice the value. Rows over the cap leave the tenant's copy only; 0:0 keeps every row. |
| **Enrichment** | `tenant_id`→`AccountID` is an explicit map the generator fills from the ledger (NOT a hash — collision = cross-tenant leak). The ledger never moves or reuses an id, and the generator refuses a read that contradicts an id it wrote before. |
| **One tenant sink** | `vl_tenant` (`http`, VictoriaLogs' `/insert/jsonline`) serves every tenant; its `AccountID` header is `"0{{ account_id }}"`, rendered per event (`01008` reads as 1008; the literal `0` satisfies Vector's template confinement). The http sink batches per rendered (uri, headers), so one request carries one tenant's rows under that tenant's header — proven by capturing the requests of the pinned `vector` (`tests/shared/test_vector_tenant_sink_headers.py`). `account_id` is not stored as a field (`except_fields`). Its memory buffer (`tenantProjectionBufferTotalEvents`, default 10000) is the total for all tenants, `drop_newest`; the pre-0.16.0 per-sink `tenantProjectionBufferMaxEvents` is removed and fails the render while set (`--reuse-values` would carry it over; clear it with `--set tenantProjectionBufferMaxEvents=null`). A `--reuse-values` upgrade from a chart before 0.16.0 must also `--set` both `tenantProjectionBufferTotalEvents` and `tenantProjectionRatePerTenant` (the reused values hold neither), or upgrade without `--reuse-values`. One sink per tenant measured about 2.1 MB of Vector memory each, out of the pod's 512Mi near 230 tenants ([#4489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489#issuecomment-7438617926)). |
| **Sanitization (allowlist)** | The tenant event is **rebuilt from `tenantProjectionKeepFields` only** — fail-closed. A denylist would be fail-OPEN here: demux deep-merges the whole audit JSON, so the raw `.message` (which embeds `upstream`=`%UPSTREAM_HOST%`, the backend IP) and any unlisted/nested/future field would ride into the tenant partition. `_msg` is re-serialized from the safe fields; the raw line is discarded. Adding a field to the keep-list is the security-reviewed action. |
| **Tenant-selected visibility** | A tenant's selection (tenant-api `PUT /api/v1/tenants/<id>/federation/log-visibility`, stored in the state ConfigMap) is filled in by the generator and narrows that tenant's copy to the selected fields plus the fixed `tenantProjectionAlwaysVisibleFields` (`tenant_id`, `log_type`, `log_event_id`, `timestamp`); `_msg` is rebuilt from what remains. It can only narrow: the copy loop still iterates `tenantProjectionKeepFields` only, a record naming a field outside the selectable set is refused by the generator, and overriding the always-visible set fails the render. No selection = every allowlisted field. Applies to rows written after the next read (ADR-405). |
| **Correlation** | `log_event_id` (time-sortable **UUIDv7**) **unconditionally** stamped in the shared `demux` stage (overwrites any producer-supplied value — the platform owns the join key) → identical in BOTH `0:0` and the tenant copy → on-call joins a redacted tenant row back to the full `0:0` row. |

Projection health is alerted on from Vector's own `internal_metrics` (`metrics.enabled`, **on by default** since chart 0.11.0): `TenantProjectionMappingErrors` (any VRL runtime-error drop in `tenant_project`) and `TenantProjectionFanoutDiscardSpike` (unprojected audit rows surging above their own 1-day baseline). A third alert, `TenantProjectionStampMissing`, reads a counter the chart adds itself: `tenant_stamp_check` (a read-only side branch off `demux`) counts every audit row that carries a valid gateway-logged `account_id` — the verified claim of a logs token — and a non-empty `upstream` (the gateway forwarded the request to the store; its own 403/429 replies do not count), yet reaches no tenant partition, and `tenant_stamp_missed` (`log_to_metric`) exports it on the same port as `vector_tenant_projection_stamp_missed_events_total{reason}` (`not_projected`: `tenant_id` blank or not projected; `origin_rejected`: demux reclassified the row to `suspicious_audit`). It is rendered with or without `logProjection`, and each reason is held at 0 from Vector's start (`tenant_stamp_zero`, a `static_metrics` source into the same exporter), so the series never expires between misses and the alert reads it with `increase()`. Setting `metrics.enabled: false` silences all three, and `VectorBufferEventsDropped`, by removing their series. The generator's own state alerts as `LogProjectionInputUnreadable`, `LogProjectionResultRefused`, `LogProjectionWriteFailing`, `LogProjectionEmptyFallback` (its `da_log_projection_*` series, on their own Service `<vector>-log-projection-metrics`), `LogProjectionConfigNotLoaded` (a Vector pod with no `vector_projection_config_info` series carrying the generator's hash for 10m; evaluated only while the generator reports a hash) `LogProjectionGeneratorStuck` (kube-state-metrics: the generator's `log-projection` container waiting on a crash loop or an image pull — Vector pods keep running the last config then) and `LogProjectionGeneratorAbsent` (the generator Deployment with no available replica, or its metrics not scraped, for 15m — the case every alert above is blind to, Pending included).

Those series name the pipeline's components with their event counts, so the chart ships an ingress `NetworkPolicy` (`networkPolicy.enabled`, on by default): only the scraping Prometheus — selected by `networkPolicy.scrapeNamespaceLabel`, default the `monitoring` namespace, `null` for any namespace — may reach the self-telemetry port. Vector takes no other inbound traffic, so with no scrape port rendered all ingress is denied. With `logProjection`, the generator's pods get a policy of the same shape for their metrics port (`logProjection.generator.metricsPort`). Egress is not restricted. It only isolates on a CNI that enforces NetworkPolicy.

Behavior is pinned by `vector test` (`tests/projection_tests.yaml`) + `tests/shared/test_vector_projection_vrl.py`. See [`platform-log-aggregation-runbook.md` §8](../../docs/internal/platform-log-aggregation-runbook.md) for the operator how-to and the `log_event_id` join SOP.

## RBAC

`kubernetes_logs` needs `list/watch/get` on `pods`, `namespaces`, `nodes` cluster-wide. The ClusterRole + binding ship with the chart; the pod also drops all capabilities except `DAC_READ_SEARCH` (the minimum to read root-owned hostPath log files).

## Install

> Since #1018 the canonical install namespace is the dedicated `vector` ns —
> a PSS `enforce=privileged` carve-out (`k8s/00-namespaces/namespace-vector.yaml`):
> the DaemonSet's 3 hostPath mounts are forbidden even by the PSS *baseline*
> profile, so this chart cannot live in a restricted-tier namespace. The chart
> itself stays ns-agnostic (`.Release.Namespace`). Migrating an existing
> `monitoring`-ns install: [`platform-log-aggregation-runbook.md` §1.1](../../docs/internal/platform-log-aggregation-runbook.md).

```bash
# Namespace first (PSS labels included)
kubectl apply -f k8s/00-namespaces/namespace-vector.yaml

# Default (federation-gateway only, sink at victorialogs.monitoring.svc:9428)
# ⚠️ chart 0.10.0+ assumes tenant-api runs in `tenant-api` and the gateway in
#    `monitoring` — see "Producer namespace binding" below before upgrading.
helm install vector ./helm/vector -n vector

# Producers installed elsewhere (#1288) — set BOTH or that branch goes quiet.
# Substitute your own namespaces; the values below are only an example.
TENANT_API_NS=tenant-api-prod
GATEWAY_NS=platform
helm install vector ./helm/vector -n vector \
  --set "evidenceChannel.podNamespace=${TENANT_API_NS}" \
  --set "evidenceChannel.gatewayNamespace=${GATEWAY_NS}"

# Override the sink namespace
helm install vector ./helm/vector -n vector \
  --set victorialogs.host=victorialogs.observability.svc

# Authenticate to the store's vmauth (#1295). The Secret (key `password`, hex,
# no trailing newline) holds the same value as helm/victorialogs'
# auth.existingSecrets.vector — see
# docs/internal/platform-log-aggregation-runbook.md §1.2.
helm install vector ./helm/vector -n vector \
  --set victorialogs.auth.existingSecret=victorialogs-vector

# Smoke-test (tail all pods on the node)
helm install vector ./helm/vector -n vector \
  --set source.extraLabelSelector=""
```

## Compliance branch (Phase 3 — `additionalSinks`)

Vector's multi-sink design is what keeps the compliance branch reachable without reconfiguring the upstream pipeline. When strict compliance (tamper-evidence / WORM / legal hold) arrives, fan out the same demuxed stream to an external SIEM via the `additionalSinks` list — the source + transform are unchanged. See [#539 §4 Phase 3](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/539).

```yaml
# values.yaml
additionalSinks:
  - name: splunk_compliance
    type: splunk_hec_logs
    inputs: [demux, federation_evidence]  # BOTH — see the warning below
    endpoint: https://splunk.example.com:8088
    default_token: ${SPLUNK_TOKEN}   # provide via extraEnv / extraEnvFrom (see below)
    _buffer_when_full: drop_newest   # see below — the chart refuses `block`
    _buffer_max_events: 10000
extraEnv:
  - name: SPLUNK_TOKEN
    valueFrom: {secretKeyRef: {name: splunk-hec, key: token}}
```

**How `${SPLUNK_TOKEN}` gets expanded.** Vector (0.64.0, the pinned release) does **not** expand environment variables in config files by default — `${VAR}` stays literal, with no error, so the sink would authenticate with the string `${SPLUNK_TOKEN}`. The chart therefore sets `VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION=true` on the `vector` container (rationale in `templates/daemonset.yaml`). What "dangerously" means, and what follows for you:

- A referenced variable that is not provided **fails the config load** — the pod does not start. Wire the Secret before adding the sink.
- Substitution is textual and happens before YAML/VRL parsing. A value containing `"` can break out of the string it lands in, and a value containing a newline is rejected: credential values must contain neither. (A `$` inside a *value* is not re-expanded.)
- Bare `$NAME` in any `additionalSinks` string is substituted too; write a literal dollar as `$$`.
- `extraEnvFrom` makes **every** key of that Secret a substitutable name. Prefer `extraEnv` + `secretKeyRef` for just the keys you reference.

The chart's own rendered Vector config contains no `$` (pinned by `tests/shared/test_helm_chart_log_aggregation.py`). So the only interpolation sites are the ones you write here. `${…}` in comments of *your values file* is harmless, because Helm drops those comments before Vector sees the config.

### Back-pressure isolation (the #539 §2 hard rule)

Every `additionalSinks` entry is auto-wrapped with a `buffer:` block (unless the entry provides its own). The default is `when_full: drop_newest, max_events: 10000` — when the SIEM is slow or down, NEW events to that sink are dropped after the buffer fills, but the primary VictoriaLogs sink is **never** back-pressured.

This is the §2 hard rule made operational: SIEM downtime must not wedge primary delivery. The two `_buffer_*` knobs are stripped from the rendered Vector config and consumed by the chart template — they are NOT valid Vector sink keys.

**The chart refuses `block`.** `_buffer_when_full: block`, and `when_full: block` in an entry's own `buffer:`, fail the render: `block` back-pressures upstream until the slow sink catches up, which defeats the §2 rule. There is no exception for using the SIEM as the only store; the chart does not support running without VictoriaLogs.

### What "delegated to the SIEM" actually means

VictoriaLogs (like Loki) is **not** tamper-evident and has no WORM mode. Adding a SIEM fan-out moves three properties to the SIEM:

| Property | VictoriaLogs | SIEM |
|---|---|---|
| Tamper-evidence (hash chain / signed timestamps) | ❌ | ✅ (Splunk, Sumo, Elastic + immutable storage) |
| Legal hold (operator cannot delete during retention) | ❌ (operator with kubectl can `wget DELETE`) | ✅ (SIEM RBAC + retention policy) |
| Immutable retention window | ❌ (`-retentionPeriod` is operator-set) | ✅ (compliance regimes define) |

The platform's role ends at handing the SIEM the same demuxed stream; the SIEM owner runs the chain-of-custody story.

### Naming + collision rules

- Each `additionalSinks` entry MUST have a unique `name` — collision with the built-in `victorialogs` sink fails chart lint as a duplicate YAML key (fail-loud, intentional).
- ⛔ Each entry's `inputs:` MUST be `[demux, federation_evidence]`, not `[demux]` (ADR-406 / [#1234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1234)). Those are the chart's **two** VRL-tagged streams into the platform store: `demux` carries the gateway audit / operational / query-log shapes, and `federation_evidence` carries the federation **token-revocation audit trail**. A SIEM wired to `[demux]` alone silently receives **none** of the revocation chain-of-custody — and the SIEM is precisely the component ADR-406 designates as the tamper-evident custodian, so that omission defeats the control the fan-out exists for.
- Pointing `inputs:` directly at `kubernetes_logs` is supported but means the SIEM gets RAW Envoy log lines — usually not what compliance wants.
