---
title: "ADR-406: Detecting a Silently Undone Federation Token Revocation — Reconciling Against an Out-of-Cluster Log"
tags: [adr, tenant-api, federation, security, audit]
audience: [platform-engineers, security, sre]
lang: en
---
# ADR-406: Detecting a Silently Undone Federation Token Revocation — Reconciling Against an Out-of-Cluster Log

> **Language / 語言：** **English (Current)** | [中文](./406-detecting-a-silently-undone-federation-token-revocation.md)

## Status

**Accepted** (2026-07-04)

## Decision in brief

When a federation token (the short-lived JWT a tenant uses to query its own data from outside the platform; default lifetime 4 hours) is revoked, the revocation is stored in a ConfigMap, and tenant-api rewrites that ConfigMap at runtime by design. This ADR decides:

1. **The main defence is detection, not prevention.** Every revocation also writes a structured log line, shipped to an append-only log store outside the ConfigMap (VictoriaLogs). A long-running reconciler periodically compares "tokens the log says were revoked and have not yet expired" with "the revoked set currently in the ConfigMap"; any one missing raises a critical alert. It also reads the gateway's access log: a token let through after its revocation had to be in force raises one too.
2. **No checksum inside the ConfigMap as the main defence.** Whoever can write the content can recompute the checksum along with it.
3. **When the gateway cannot read the revoked list it keeps the last revoked set it loaded successfully** (last-known-good); by default also when the file has been deleted, so that only a worker that has never loaded one lets requests through (fail-open). This is a stated risk acceptance, paired with a detection alert. What a missing file does is set by `revokedSet.onMissing`: `deny` makes a worker that has never loaded a set refuse requests instead (fail-closed); `allow` makes even a worker that has loaded one empty its set, so revoked tokens get through as well.

This makes tampering visible (tamper-evident), not impossible (tamper-proof).

## Background

### How revocations are stored

Federation revocations live in the `tenant-federation-store` ConfigMap (see [ADR-404](404-tenants-pull-their-own-metrics-back.en.md)):

- `store.json` is the source of truth (issued-token records and the revoked set); only tenant-api uses it. The gateway mounts the whole ConfigMap, so the file is visible in its pod too, but the gateway does not read it.
- `revoked.txt` is a list derived from `store.json`, one `token_id` per line. On every write tenant-api regenerates it verbatim from the revoked set, writing only entries that have not expired.
- federation-gateway mounts `revoked.txt` as a read-only volume and re-reads it every 30 seconds (`revokedSet.reloadIntervalSeconds`); a token on the list gets a 403.
- On every write tenant-api drops expired revoked entries so the ConfigMap stays under its ~1 MiB limit. An expired token is already rejected by the JWT expiry check, so dropping it is safe.

### Threat: undoing a revocation with a legitimate identity

An attacker who steals tenant-api's ServiceAccount token, or gains code execution in the tenant-api pod, can remove a not-yet-expired `token_id` from the revoked set. That undoes the revocation (called un-revoke below): a token that should be dead becomes usable again for the rest of its lifetime, and no authentication failure is ever produced.

Identity-based controls cannot stop this: RBAC, admission policy, and an alert on "a non-platform identity wrote the ConfigMap" all ask *who* is writing, and the identity behind this write is the legitimate tenant-api. Catching it requires judging *what* was written: which specific token should be there and is not. Watching the revoked set shrink is not enough either, because it shrinks anyway when expired entries are pruned.

The industry answer to this class of problem is "an append-only record plus an independent observer", as in Certificate Transparency: keep the record where the attacker cannot change it, and let someone else do the comparison. An unkeyed hash in the same writable location does not help: after deleting an entry the attacker can recompute it.

## Decision

### Detection core: reconciling the revocation log against the live revoked set

**Writer (tenant-api)**: after the revocation is committed to the ConfigMap, tenant-api writes one structured log line at Info level:

```json
{ "event": "federation_token_revoked", "token_id": "ftk_…", "expires_at": "<RFC3339>" }
```

Only a new revocation is logged; revoking the same token again logs nothing. Before writing, the `token_id` is checked against `^ftk_[0-9a-f]+$`; one that does not match is refused and never enters the revoked set.

**Detector (reconciler)**: `helm/federation-reconciler` deploys a long-running Deployment that runs one pass every 300 seconds:

1. Read the revoked set: it mounts the same `revoked.txt` as a read-only volume. Not through tenant-api's API (a compromised tenant-api can return fake data), and no RBAC needed.
2. Query the log: ask VictoriaLogs for revocation events in the past 24 hours. Events that are too recent are held back: an event must be older than `max(settleSeconds, projectionGraceSeconds)` (default 60 and 180 seconds) before it is compared, so both the log-ingestion delay and the update delay of the reconciler's own volume have passed; otherwise a token revoked a moment ago would be misread as undone.
3. Compare: every `token_id` in the log that is more than 120 seconds from expiry (a clock-skew margin) must be in the live revoked set. However many are missing, that is the value of `federation_revocation_tamper_suspected`.
4. Look for uses: when the gateway's access log holds a request with a revoked `token_id` that was forwarded to the backend later than the revocation event plus a grace (`projectionGraceSeconds` plus `skewMarginSeconds`, 300 seconds by default), the token is counted in `federation_revocation_token_accepted`. A refusal the gateway answers itself (403 and the like) has no backend address and does not count; nor does a use within 120 seconds of expiry, when the revocation may already have been pruned normally.
5. Own liveness: `federation_revocation_last_reconcile_timestamp_seconds` is updated only when the whole pass succeeds. On any query or file-read failure the pass updates no result and never reports "all clear"; repeated failures make `FederationRevocationReconcileStale` fire.

The reconciler pod mounts no ServiceAccount token, has no Role, and its network egress is limited to DNS and VictoriaLogs. It is deliberately less privileged than a compromised tenant-api.

The attacker can delete revoked entries from the ConfigMap but cannot take back log lines already shipped.

### Evidence channel and its liveness signal

Revocation events reach VictoriaLogs only through Vector (the platform log collector, which reads each container's log files on the node, classifies them and ships them to the log store), so Vector's collection scope must include tenant-api (`source.extraLabelSelector` covers `tenant-api` and `federation-gateway`). Vector routes these tenant-api events to a dedicated `federation_evidence` stage: it lets through only the listed events, keeps only the listed fields, stamps `log_type:"federation_evidence"`, and writes only to the platform's own partition, which tenants cannot query.

Revocation events alone cannot tell whether the channel works: "zero rows" may mean nobody revoked anything in that period, or that the channel is broken. So tenant-api also sends a content-free heartbeat, `federation_revocation_channel_heartbeat`, every 5 minutes, through exactly the same stage and destination as revocation events. The reconciler queries the last 30 minutes of heartbeats and sets `federation_revocation_channel_up` to 1 if it finds any, 0 otherwise; 15 minutes at 0 fires `FederationRevocationEvidenceChannelDown`. The heartbeat must take the same path: one taking another path proves nothing about whether revocation events get through.

Two things are deliberately not done: `FederationRevocationEvidenceChannelDown` has no `or absent(...)`, because the metric disappearing altogether is already covered by the `absent()` arm of `ReconcileStale`; and Vector's discard counter (`vector_component_discarded_events_total`) is not used for a rate alert, because this stage drops most rows by design, so the counter measures tenant-api's request volume rather than a misconfiguration (reasoning in [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §8.7).

The heartbeat query sits in the same give-up-on-any-failure block as the other queries: while VictoriaLogs is unreachable, `channel_up` keeps the previous pass's value and does not falsely report a broken channel (that case is already reported by `ReconcileStale`).

These three numbers depend on each other; do not tune just one: 5-minute heartbeat interval, 30-minute query window, 15-minute alert wait. The query window is much larger than the interval so that one missed heartbeat is not read as a broken channel.

### The byte-for-byte contract of `revoked.txt`

`revoked.txt` has two independently implemented readers: the gateway's Lua and the reconciler's Python. Both must read the same set of tokens from the same file, or the revoked set the detector sees is not the one the enforcer uses. The contract, shared by both readers and tenant-api:

- Lines are split on LF only; each line may carry one trailing CR (so a CRLF-written file reads the same), and nothing else is normalized.
- A non-empty line must match `^ftk_[0-9a-f]+$` in full. The pattern is injected into the Lua by the gateway chart's `revokedSet.tokenIdPattern`, not hand-copied into the script.
- Both readers read the whole file and split lines themselves (length-based), without a line-by-line read API; the Python side turns off the decode layer's newline translation with `newline=""`. A line-by-line API rewrites bytes before the parser sees them, so the pattern check passes while the resulting set differs.

On a line that violates the contract the two readers **deliberately do different things; do not unify them**:

| Reader | On a contract-violating line | Why |
|---|---|---|
| gateway (enforcer) | Discards the whole reload and keeps the previous revoked set | The previous set was loaded before the tampering and still holds the real `token_id`, so the attack has no effect |
| reconciler (detector) | Drops only that line, so its `token_id` is absent from the live revoked set | That absence is exactly what triggers `TamperSuspected`; copying the gateway would make the detection vanish while every component still looks healthy |

When tenant-api loads a revoked entry that violates the contract it only counts it and does not remove it: `revoked.txt` is regenerated verbatim from the revoked set on every write, so removing the entry would complete the un-revoke for the attacker on the next write.

Once the gateway discards a reload, revocations added afterwards do not take effect either, yet the log and the file agree about them, so `tamper_suspected` stays 0. Hence two more metrics and two critical alerts:

- `federation_revocation_live_set_rejected_lines`: lines rejected when the reconciler reads its own `revoked.txt`. Shows the cause, but reads its own volume, which may differ from what the gateway has loaded right now.
- `federation_gateway_revoked_set_reload_rejected`: counts "reload rejected" warnings from the gateway's own log. Reflects what the enforcer is actually doing, but cannot show the cause.

The metrics report line counts, not line contents; locating the bad line is a manual incident-response step.

`tests/ops/test_revoked_set_contract.py` compares the pattern literals of all three parties; identical literals do not mean three regex engines agree on their meaning, so the same test also enumerates every byte in every relative position, runs it through the real file-reading entry point, and compares the result with an independent definition written directly over bytes.

### Detection queries accept only platform-stamped streams

All four kinds of log query restrict their source by the classification fields the platform writes, not just by content:

- Revocation events and heartbeats: `log_type:"federation_evidence"`. Both must use the same stream, otherwise a false healthy state is possible where "the event query reads nothing while the heartbeat looks fine".
- The gateway's access log: `log_type:"federation_audit"`.
- The gateway's three reload warnings: `log_type:"gateway_operational"` plus an `app` restriction. Read failures and rejected content are accepted only from `app:"envoy"`; a missing file is also accepted from `app:"federation-store-preflight"`, the init-container that checks the mount when a gateway pod starts and writes the same warning once, only when the mounted directory is entirely empty (the ConfigMap does not exist, or has no key yet); it covers a gateway that receives no traffic, whose Lua never reloads. `app` only filters out noise from other sidecars in the same pod. With no traffic there is only that one start-time line, and `FederationGatewayRevokedSetMissing` resolves about 1 hour 10 minutes after the last one (the 600-second query window plus the 1-hour latch); the alert resolving does not mean the mount has been fixed.

Vector sets `log_type` from the source pod's labels and namespace: revocation evidence is accepted only from the `tenant-api` namespace (`evidenceChannel.podNamespace`), gateway warnings only from the `monitoring` namespace (`evidenceChannel.gatewayNamespace`). A namespace is assigned by the control plane and a pod cannot pick its own; pod labels and container names, by contrast, are self-declared. Vector reads these source fields as they were before merging in the producer's own JSON, so log content cannot overwrite them.

This raises the bar for forgery; it does not verify the source's identity: anyone who can create a pod in those namespaces can still get its output classified into these two streams. The `monitoring` namespace also runs Prometheus, Grafana, Alertmanager and more; for someone who can create pods there, this binding adds no cost. Real source authentication needs producer-side signing, or admission control (the Kubernetes mechanism that admits or rejects a pod by policy at creation time).

### Latched alerts and the sampling blind spot

The reconciler recomputes its metrics from scratch every pass, so a non-zero value lasts one pass. An alert written as "`> 0` for 5 minutes" would never fire on a single-pass detection, which cannot last until the threshold. So the three alerts that go non-zero on a single event are latched: `max_over_time(<metric>[1h]) > 0`, which asks "was this detected at any time in the past hour" rather than "is it still true right now".

| Alert | What it says |
|---|---|
| `FederationRevocationTamperSuspected` (latched) | A revoked token is not in the live revoked set |
| `FederationRevokedTokenAccepted` | The gateway let a token through after its revocation had to be in force |
| `FederationGatewayRevokedSetMissing` (latched) | The gateway's revoked-list file does not exist |
| `FederationGatewayRevokedSetReloadRejected` (latched) | The gateway refused to load the revoked list |
| `FederationRevocationLiveSetRejected` | The revoked list the reconciler reads has lines that break the contract |
| `FederationRevocationReconcileStale` | No successful reconcile for too long, or the reconciler's metrics are gone |
| `FederationRevocationEvidenceChannelDown` | tenant-api's heartbeat is not seen |
| `FederationGatewayRevocationLoadFailure` | The gateway failed to read the revoked list |

Conditions, waiting times and severities live in [`rule-pack-platform.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/rule-pack-platform.yaml) and are not copied here. `FederationRevokedTokenAccepted` needs no latch: one use keeps the metric non-zero until the revocation event leaves the 24-hour look-back window.

The cost of latching: once the condition clears, the alert keeps firing for up to another hour. For a critical security signal this is deliberate: better that someone confirms it before it goes away.

With latching, a one-pass false alarm of the kind "a legitimate revocation was just written and the reconciler's own volume has not caught up" would page straight away, which is why the detector waits an extra `projectionGraceSeconds` when querying the log and compares only events old enough. It cannot become "missing on two consecutive passes": an attack window shorter than one pass can never be sampled twice. Nor can the shared `settleSeconds` be raised instead: it is also the near edge of the gateway-warning query window (the past 600 seconds), and raising it shrinks that window.

**Latching only guarantees that a detection that was sampled reaches a human; it does not guarantee a detection happens.** The gateway reloads on the request path (Envoy's Lua filter has no timer), so the attacker's own request can trigger the reload and be let through in the same request; the attack lasts roughly the kubelet's volume-update delay plus at most 30 seconds. That is shorter than the reconciler's 300-second pass, so an attack can fall entirely between two samples. Periodic reconciliation aims at converging state and by nature may miss intermediate states.

Looking for uses covers this blind spot. The point of undoing a revocation is to use the token, and every use leaves a line in the gateway's access log; the attacker can put the revocation back, but cannot take that line back. This check does not read the state of the revoked set, so an attack window shorter than one pass does not escape it, as long as one pass succeeds while the revocation event and that log line are both inside the 24-hour look-back window. It also sees the other case: the set was never touched, but a gateway pod is not using it.

It detects and does not block: by the time it alerts, the request has long reached the backend. Why the gateway does not block on the spot is under "Alternatives considered".

### Events carry no tenant identifier

Revocation events and heartbeats carry only the opaque `token_id` and the expiry time, never a tenant or any customer identifier; metrics report only counts. Otherwise the audit log store itself would become a leak point for customer-identifying data. The history below does not change this.

When tenant-api revokes a token it removes that token's issuance record from `store.json`, keeping only the `token_id` and expiry time; expired records are also pruned on write. So `store.json` alone cannot tell which tenant an ended token belonged to. To let tenant admins see "which tokens have ended and who revoked them", tenant-api also writes ended tokens to the `tenant-federation-history` ConfigMap:

- **Contents**: `token_id`, tenant, type (metrics/logs), the account of a logs token, issuer, issue and expiry time, end time, end reason (revoked or expired), and, for revoked tokens, the revoker's email. The token's description text is not stored.
- **Timing and failure**: a revocation is recorded only after the `store.json` write succeeds; expired tokens are recorded when a write prunes them, and only after that write succeeds. Recording has a timeout (the smaller of 5 seconds and a quarter of the HTTP write timeout; one revocation triggers at most two history writes, together no more than half the write timeout); a failure only logs a warning and bumps a counter, never changes the outcome of the revocation or issuance, and never blocks tenant-api from starting.
- **Limits**: entries are kept only for a period (default 7 days), with a separate entry cap for revoked and for expired (default 500 each); the whole document also has a size cap of about 900 KiB (a ConfigMap holds at most 1 MiB), and when it is exceeded the oldest expired entries are trimmed first. Retention is applied on write: entries past retention are no longer returned by the API, but are deleted from the ConfigMap only at the next history write. The API always returns `best_effort: true`, and the portal always notes "best-effort, not guaranteed complete".
- **Query**: `GET /api/v1/federation/tokens/history?tenant_id=…`, with the same permission as listing tokens (that tenant's admin).

**This history is not evidence.** It comes from the same writer as the revoked set (tenant-api, the same ServiceAccount, the same Role); whoever can undo a revocation can also rewrite or delete the matching history entry. Therefore:

- **Incident response must not use the history to decide an un-revoke.** The decision rests only on reconciling the out-of-cluster revocation log against the live revoked set; a revocation being present or absent in the history can neither prove nor disprove an un-revoke.
- Within retention, the history only **helps** find which tenant a `token_id` belongs to, to make contact easier. Not finding it (past retention, evicted by a cap, a failed write, tampering) is expected, and incident response proceeds as usual.

**Accepted risk: when a tenant ID is reused, the previous tenant's emails are visible.** The history is attributed by tenant ID. If a tenant is removed and a new tenant takes the same ID within retention, the new tenant's admin querying the history sees the previous tenant's ended tokens, including issuer and revoker emails. Reasons for accepting: the exposure is time-bounded, and it covers only ended-token records and those two emails, never the tokens themselves or any of the previous tenant's configuration. The window starts when the previous tenant's **last token ends**, not when the tenant is removed: removing a tenant does not revoke its tokens, which stay valid until they expire (at most one TTL, default 4 hours), enter the history at expiry, and are then kept for one retention period (default 7 days). Creating a tenant only needs write permission on that ID, not platform-admin rights, so this is not prevented by "only admins can reuse an ID"; to avoid it, reuse an ID only after the previous tenant's last token has ended and one retention period has passed.

### Example

The reconciler's comparison is a pure function that can be fed inputs directly. Suppose it is now `2026-11-21T10:00:00Z`, the log holds three revocation events, and the live revoked set holds only `ftk_a1`:

```text
Log events:
  ftk_a1  expires_at 2026-11-21T12:00:00Z
  ftk_b2  expires_at 2026-11-21T13:30:00Z
  ftk_c3  expires_at 2026-11-21T10:01:00Z
revoked.txt:
  ftk_a1
```

Output:

```text
checked 2 suspected ['ftk_b2'] tamper_suspected 1
```

`ftk_b2` has 3.5 hours left before expiry yet is not in the revoked set, so it is flagged as a suspected un-revoke. `ftk_c3` is less than 120 seconds from expiry and is treated as ordinary expiry pruning, not compared.

The read contract in action: when `revoked.txt` contains `ftk_a1\nFTK_B2\nftk_c3\r\n`, the reconciler reads `{ftk_a1, ftk_c3}` with 1 line rejected (uppercase does not match the pattern; the trailing CR is tolerated). Given the same file, the gateway discards the whole reload and keeps its previous revoked set.

## Adjacent gap: risk acceptance for gateway fail-open

When the gateway fails to read `revoked.txt` it does not return 500; depending on how it failed there are three outcomes, each with its own warning:

| Situation | Gateway's revoked set | Metric → alert |
|---|---|---|
| Read error midway | Previous set kept, still blocking | `federation_gateway_revocation_load_errors` → `FederationGatewayRevocationLoadFailure` (warning) |
| Content violates the contract | Previous set kept, still blocking | `federation_gateway_revoked_set_reload_rejected` → `FederationGatewayRevokedSetReloadRejected` (critical) |
| File does not exist | Per the chart's `revokedSet.onMissing`, see the table below | `federation_gateway_revoked_set_missing` → `FederationGatewayRevokedSetMissing` (critical) |

The opening text of the three warnings is chosen so that none is a substring of another, so the reconciler can count them separately. Reading two of them as the same signal leads incident response to the opposite conclusion about "is it letting tokens through right now".

An attacker who can neither lock down the store nor forge revocations will next go after the defence itself: deleting or unmounting `revoked.txt` from the volume. So when the file does not exist, the default matches the other two errors: keep the last revoked set loaded successfully (last-known-good, as OPA keeps the last activated bundle when a bundle download fails, and Envoy keeps its last configuration when a configuration update fails):

| `revokedSet.onMissing` | Worker that has loaded a revoked set | Worker that never loaded one (the file was absent when the pod started) |
|---|---|---|
| `keep` (default) | Keeps the last set, still blocking; revocations issued later take effect only once the file is back | Empty set; revoked tokens are let through until they expire |
| `deny` | Same as `keep` | Every request gets 503 |
| `allow` (compatibility) | Cleared to an empty set; revoked tokens are let through until they expire | Empty set, as above |

All three modes still log the "file does not exist" warning and the alert still fires; the second half of the warning states which posture is in force. `deny`'s refusal covers all three ways a first load can fail (absent, read error, contract violation); enabling only one would leave a hole. It returns 503 rather than 403: the token itself has not been judged; the gateway temporarily lacks the data needed to judge it, and a retry after at most one reload interval may succeed (the same Lua also returns 503 when it cannot read the log-store credential).

**Ruling: a worker that has never loaded a set still lets requests through by default, backed by detection; deployments that want blocking opt in to `deny`.** The revocation check applies to all federation traffic, so blocking by default would turn a revoked-list mount error (for example, the ConfigMap not being in the gateway's own namespace) into an outage of the whole federation API rather than just a failed revocation check. The same Lua is fail-closed for something else: in VictoriaLogs mode a token without a valid tenant-account claim is refused, because a failure there means a cross-tenant leak. So the fail-open here is a local choice based on "a revocation taking effect up to 4 hours late is acceptable".

## Consequences and known limitations

- **Easier**: an un-revoke goes from completely silent to usually detectable within minutes; revocations gain an audit record independent of the writer.
- **New operational surface**: one more reconciler whose liveness must be watched; VictoriaLogs retention must exceed the token lifetime plus incident-response time (4 hours + about 72 hours; the default 30-day retention is enough).
- **tenant-api's log level must be Info or more verbose.** Revocation events are Info; setting `TA_LOG_LEVEL` to warn or error filters them out and detection stops working.
- **The detection anchor is only as strong as the guarantee that the attacker's ConfigMap write access does not extend to the log store.** That holds for a compromise scoped to tenant-api; it breaks when the whole cluster or VictoriaLogs itself is compromised.
- **Only Vector may write to the log store.** vmauth (the VictoriaMetrics-family authentication proxy) in front of VictoriaLogs authorizes by "consumer × path": only Vector may write (`/insert`); the reconciler, gateway, Grafana and chargeback (the daily job that totals federation query usage per tenant) may only query (`/select`); requests without credentials reach only health checks and metrics (the victorialogs chart defaults to `auth.mode: enforce`, see [`platform-log-aggregation-runbook.md`](../internal/platform-log-aggregation-runbook.md) §1.2). The remaining forgery paths all go through Vector: creating a pod in a collected namespace, or writing to the container log files on the node that Vector reads.
- **The gap between the write and the log line.** The log line is written after the revocation is committed to the ConfigMap; if the pod is killed exactly between the two, the revocation takes effect but has no log line, and a later un-revoke targeting it goes undetected. Closing this needs the outbox pattern (first write a pending-send record, with another process responsible for sending it), which is over-engineering for a 4-hour revocation. The risk is accepted: it needs both "a crash exactly in the gap" and "an attacker targeting exactly that token".
- **A flood of revocation events can run the reconciler out of memory.** Each pass loads the whole 24-hour window of events into memory. A flood of revocations can get the pod killed for running out of memory; the result is `FederationRevocationReconcileStale` firing: it fires once the last successful pass is more than 30 minutes old, or the metric is gone, for 10 more minutes. A detection outage does not stay silent, but can go without a signal for up to about 40 minutes.
- **Event-format drift silently narrows coverage.** Rows that carry the revocation-event marker but lack a field or have an unparseable time are dropped, and the count is recorded in `federation_revocation_events_dropped`. When no row can be parsed, reconciliation sees zero events and looks healthy; there is no alert for this today, only the metric.
- **The kept revoked set is frozen.** While the file is missing, the gateway blocks the list from its last load; later revocations take effect only once the file is back. If a pod restarts or scales out in the meantime, the new worker has nothing to keep and falls back to an empty set (`keep`) or refuses requests (`deny`). Each Envoy worker holds its own revoked set; nothing is shared across workers or pods.
- **`deny`'s cold-start refusal lifts only at the next reload.** After the file comes back, that worker still returns 503 for up to one reload interval (default 30 seconds).
- **The mount preflight message at pod start does not distinguish modes.** It always says the workload will enforce an empty revoked set; under `deny` it actually refuses requests.
- **An idle gateway worker does not reload.** Reloading hangs off requests, so a worker receiving no traffic neither refreshes its revoked set nor emits any warning. When only `revoked.txt` is deleted and the ConfigMap still has other keys, the mount preflight at start does not warn either, so a gateway with no traffic at all gives no signal until its first request.
- **Keep the token lifetime within the reconciler's look-back window.** Reconciliation looks only at the past 24 hours of revocation events (`reconcile.lookbackSeconds`). With a token lifetime above 24 hours, a revocation undone more than 24 hours after it was made goes undetected; change the two settings together, nothing refuses that combination today.
- **Looking for uses depends on the gateway's access log.** When that log does not reach VictoriaLogs, `federation_revocation_token_accepted` stays 0 and no other signal says so; the heartbeat only proves tenant-api's part of the path. A token that was un-revoked and not used yet does not count either; that is what reconciliation is for.
- **A gateway reload interval above 120 seconds needs a larger grace too.** Otherwise a normal revocation is read as a use.
- **The two readers read different volumes of the same ConfigMap, at different times.** So "clean on the reconciler's side" does not mean "loaded by the gateway"; the two rejection metrics narrow this gap but do not close it.

## Alternatives considered

| Approach | Stops a deliberate undo by someone with write access? | Cost | Ruling |
|---|---|---|---|
| **Out-of-cluster log reconciliation (this ADR)** | Detects it (within tenant-api scope) | One reconciler, one evidence channel | Adopted |
| Hash chain or `.sha256` in the same ConfigMap | No: write access can recompute it | Low | Catches only accidental corruption or a manual edit that forgot to sync; not implemented; if needed, as an aid, not the main defence |
| Merkle tree or a transparency-log service (e.g. Rekor, Trillian) | Yes, and cryptographically non-repudiable | High: a whole log service | Deferred |
| Keyed, forward-secure message authentication code (MAC; the key evolves periodically so a leaked old key cannot forge new records, as in RFC 5848) | Yes, even if the log store is altered | Medium-high: key management | Deferred |
| The gateway remembers the `token_id`s that left the list and keeps refusing them | Partly: a worker that never loaded the revocation, and a pod started later, let the token through all the same | One more bounded memory per worker, and a legitimate removal takes effect only after a restart | Not adopted. Whoever can run code in the tenant-api pod can read the mounted signing key and sign a new token, with no need to undo a revocation; keeping state in the gateway to stop this one step is not worth it. If it has to be blocked, the thing to do is to sign the revoked list and give it an increasing sequence number |
| The reconciler watches the ConfigMap | Detects it | Needs a ServiceAccount token, RBAC and network access to the API server; changes made while the watch is down can still be missed | Not adopted: the access log is already in the log store, and querying it needs no further permission |
| Run the reconciler as a CronJob | — | The platform has no component such as Pushgateway that collects metrics from short-lived processes, so a CronJob's results cannot be scraped by Prometheus | Not adopted; a long-running Deployment exposing `/metrics` instead |
| Reconciler reads the revoked set through the Kubernetes API | — | Needs a ServiceAccount token, RBAC and network access to the API server | Not adopted; it mounts `revoked.txt` instead, so the reconciler needs no Kubernetes permissions at all |
| Reconciler reads the revoked set through tenant-api's API | — | A compromised tenant-api can return fake data and fool detection | Not adopted |

## Deferred until triggered

| Item | Trigger |
|---|---|
| Merkle tree or transparency log | A customer requires cryptographically non-repudiable proof; or the token lifetime is raised far beyond 4 hours |
| Keyed message authentication code | The threat model expands to "the attacker can also alter VictoriaLogs" |
| Immutable out-of-cluster retention (write-once storage, or an external security analytics platform) | PCI, SOC or similar audits require immutable out-of-cluster retention |
| Change the `revokedSet.onMissing` default to `deny` (the opt-in already exists) | Single-instance deployments without multi-replica redundancy become the main deployment shape; a high-compliance customer requires blocking when the revoked list cannot be read; or the missing-file detection alert has fired in the field |
| A signed revoked list with an increasing sequence number, so that the gateway refuses a rollback | A real un-revoke occurs and it has to be blocked on the spot, not only detected |
| Line-by-line parsing in the reconciler, or more memory | The reconciler repeatedly restarts for lack of memory in practice, or normal revocation volume approaches the memory limit of the 24-hour window |
| A dedicated alert for event-format drift | `federation_revocation_events_dropped` stays above 0 in practice |
| A revoked-set checksum inside the ConfigMap (only as an aid, catching accidental corruption or a manual edit that forgot to sync) | Deferred, no trigger set |

## Relation to other decisions

- [ADR-304](304-tenant-api-has-exactly-one-writer.en.md) (single writer): revocation writes are serialized on a single replica, so events are naturally ordered. The reconciler only reads and never touches the write plane.
- [ADR-404](404-tenants-pull-their-own-metrics-back.en.md) (federation store): the ConfigMap remains the only state; the append-only full record lives outside the store, avoiding a conflict with the ConfigMap size limit and expiry pruning.

## Implementation

| Part | Location |
|---|---|
| Revocation write, event, `token_id` check, load-time counting | `components/tenant-api/internal/federation/token/configmap_store.go`, `manager.go` |
| Heartbeat | `components/tenant-api/internal/federation/token/heartbeat.go` |
| Ended-token history (lookup aid, not evidence) | `components/tenant-api/internal/federation/history/`, `components/tenant-api/internal/handler/federation/history.go`, `helm/tenant-api/templates/configmap-federation-history.yaml` |
| Gateway reload, the three warnings and the missing-file modes | `helm/federation-gateway/files/revoked_check.lua`, `helm/federation-gateway/values.yaml` (`revokedSet.onMissing`) |
| Reconciler | `scripts/tools/ops/_federation_revocation_reconciler.py`, `helm/federation-reconciler/` |
| Evidence channel | `helm/vector/values.yaml` (`evidenceChannel`), `helm/vector/templates/configmap.yaml` |
| Alerts | `rule-packs/rule-pack-platform.yaml` |
| Read-contract test | `tests/ops/test_revoked_set_contract.py` |
| Incident-response runbook | [`federation-revocation-reconciler-runbook.md`](../internal/federation-revocation-reconciler-runbook.md) |

## Related

- [ADR-404](404-tenants-pull-their-own-metrics-back.en.md), [ADR-304](304-tenant-api-has-exactly-one-writer.en.md)
