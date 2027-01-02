---
title: "ADR-304: tenant-api Has Exactly One Writer; Reads Can Scale Horizontally"
tags: [adr, tenant-api, gitops, scalability, resilience]
audience: [platform-engineers, contributors]
lang: en
---
# ADR-304: tenant-api Has Exactly One Writer; Reads Can Scale Horizontally

> **Language / 語言：** **English (Current)** | [中文](./304-tenant-api-has-exactly-one-writer.md)

## Status

**Accepted** (2026-06-06)

## Decision in brief

Only one tenant-api pod at a time may perform writes that change tenant configuration (conf.d), so `replicaCount` is fixed at 1; reads change no configuration and can, by design, run on several replicas. When more replicas are needed, the way there is a distributed lease (a Kubernetes Lease) or splitting reads and writes into two deployments, not a higher replica count.

## Background

tenant-api writes tenant configuration back to Git in one of two modes, committing directly or opening a PR (see [ADR-301](301-tenant-api-writes-tenant-config-back-to-git.en.md)). All coordination on the write path lives inside one process:

- All writes queue on the same in-process lock, which does not reach across pods.
- PR mode prevents duplicates with a record of "one pending PR per tenant at a time", and that record is also only in memory.

A second replica is therefore not horizontal scaling but two writers that cannot see each other. If the two pods mount the same volume, they operate on the same git working tree at the same time and may corrupt it or lose changes. If each has its own volume, direct-mode commits are scattered over two unconnected repositories, and PR mode may open duplicate PRs for the same tenant.

## Decision

- **Writes**: all writes that change conf.d (direct commits, PRs, batches) have **exactly one writer**.
- **Reads** (for example `GET /api/v1/tenants`, `/tenants/{id}/effective`, `/me`) change no configuration and can scale horizontally. Reads and writes currently share one deployment, so reads also have a single replica; scaling them separately needs the read/write split first.

This ADR covers only writes to conf.d. Runtime state such as groups and saved views is not written back to Git and does not go through this lock; see [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.en.md).

The path of one write in PR mode:

```mermaid
flowchart TD
    R(["PUT /api/v1/tenants/{id}"]) --> ADM{"Running + queued<br/>below the limit?"}
    ADM -->|full| S503["503 + Retry-After"]
    ADM -->|slot free| Q["Queue for the execution right"]
    Q -->|"client timed out or disconnected"| REL["Release the slot, do not run"]
    Q -->|its turn| LOCK["Take the write lock"]
    LOCK --> FETCH["git fetch the latest base"]
    FETCH -->|timeout| S503b["Release the lock, 503 + Retry-After"]
    FETCH -->|ok| WRITE["Branch from the latest base<br/>→ write → validate → commit → push"]
    WRITE --> PR["Release the lock, open the PR"]
```

### Three lines of defence

A single replica in the configuration does not guarantee a single writer at runtime. Each of the three defences stops a different case:

| Defence | What it stops | Mechanism |
|---|---|---|
| Configuration guard | Someone raises the replica count, removes Recreate or adds an autoscaler (a component that adjusts the replica count) in the chart | Helm rendering fails; a lint at commit time and in CI |
| Recreate deployment strategy | Old and new pods briefly coexisting during a release | `strategy: Recreate`: stop the old pod, then start the new one |
| Runtime detection | The replica count changed after deployment | The alert `TenantApiSingleWriterBreach`; it detects, it does not block |

#### Configuration guard

The Helm chart aborts rendering when `replicaCount` is greater than 1 (see "Example"). `check_single_writer_invariant.py` checks at commit time and in CI that:

- `replicaCount` in `values.yaml` equals 1.
- The Deployment template has `strategy: Recreate` written literally. It is deliberately not a Helm parameter; otherwise someone could switch it back to RollingUpdate through values.
- The guard that aborts rendering is still in the template.
- The chart templates contain no autoscaler: Kubernetes' native HPA, or a `ScaledObject`/`ScaledJob` of KEDA (a component that adjusts replica counts from events).

#### Recreate deployment strategy

Kubernetes' default rolling update starts the new pod and waits until it is ready before stopping the old one, so two pods briefly coexist, each holding its own lock. Recreate stops the old pod before starting the new one, so there is no overlap. The cost is that every release briefly makes both reads and writes unavailable.

#### Runtime detection

The configuration guard cannot see changes made after deployment: `kubectl scale`, an HPA that KEDA generates at runtime, or a GitOps tool syncing a hand-edited `replicas`.

The alert `TenantApiSingleWriterBreach` (`critical`) fires when the declared or the actual replica count of the tenant-api Deployment stays above 1 for 2 minutes. The response steps are in the alert description and in [Tenant API: run only one replica](../api/tenant-api-hardening.en.md#operating-run-only-one-replica). It is also the signal to start building the Lease.

### Fetching the latest base before a write

The local base branch follows the remote on a timer ([ADR-301](301-tenant-api-writes-tenant-config-back-to-git.en.md), "Reads follow the remote base"), and between two syncs it can still be behind. A PR opened from a stale base silently reverts shared files that others have already merged (such as `_defaults.yaml`) to their old content.

So in PR mode every write, once it holds the lock, first runs `git fetch` and then branches from the commit it has just fetched. The fetch and the branching happen under the same lock, so remote changes made while the write was queued are picked up too.

- **Fetch timeout**: answer 503 and release the lock; do not go on writing. A remote that turns slow while the lock is held must not make every tenant's writes wait, so this timeout is much shorter than that of ordinary git commands.
- **Other fetch errors** (for example the remote refuses the connection): log a warning and continue with the remote base fetched last time, or with the local base if none was ever fetched. This write may be based on a stale base; the next one fetches again.
- **No `origin` remote** (local development): no fetch; the local base is the only source.

### Load shedding

Without a limit on the queue, a burst of requests would all block on the lock; a client may have timed out and left long ago, yet its write would still run when its turn came, leaving a write nobody is waiting for.

So the total of running plus queued writes is capped; beyond the cap, a request immediately gets 503 with `Retry-After` and does not queue. Client cancellation is handled in two stages:

- **While queued**: if the client times out or disconnects, its slot is released and the write never runs.
- **After getting the execution right**: if a cancellation is detected before the change takes effect outside (before the push in PR mode, before the branch is updated in direct mode), the write is abandoned and leaves nothing behind. A running git command is not killed because the client left, and once the push or the branch update has started, the client leaving does not interrupt it.

Every git command has a timeout, so a stuck git cannot hold the lock forever.

Calls to the API of the Git platform (GitHub/GitLab) additionally go through a circuit breaker: after 5 consecutive failures (5xx, connection errors, timeouts or rate limiting) it pauses calls for 60 seconds. If the failure that opened it was rate limiting and the platform asks for a longer wait, it waits until the platform's `Retry-After` has passed (1 hour at most).

Settings:

| Environment variable | Helm key | Default | Effect |
|---|---|---|---|
| `TA_WRITE_QUEUE_DEPTH` | `tenantApi.writeQueueDepth` | 5 | How many writes may queue besides the one running; 0 means no queue |
| `TA_GIT_FETCH_TIMEOUT` | `tenantApi.gitFetchTimeout` | 5 seconds | Timeout of the fetch before a write |
| `TENANT_API_GIT_TIMEOUT` | `tenantApi.gitTimeout` | 60 seconds | Timeout of every other git command |

### Example

Render the chart with the replica count set to 2 (the other parameters only let rendering get this far):

```text
$ helm template t helm/tenant-api --set replicaCount=2 --set writeBack.mode=direct \
    --set writeBack.directAcknowledgeNotDelivered=true --set gitRepoUrl=https://example.com/r.git
Error: execution error at (tenant-api/templates/deployment.yaml:13:4): ADR-304 single-writer invariant violated: tenant-api replicaCount=2 but MUST be 1. The write plane has no cross-pod coordination; multi-replica writes corrupt the shared git tree. To scale writes, implement a K8s Lease (ADR-304 §Lease) — do not raise replicaCount.

Use --debug flag to render out invalid YAML
```

With the chart unchanged, the lint passes (run `make da-crdecode-build` first; the lint uses it to read `values.yaml` the way Helm does):

```text
$ DA_CRDECODE_BINARY=.build/da-crdecode python3 scripts/tools/lint/check_single_writer_invariant.py --ci
✅ tenant-api single-writer invariant holds across 2 chart file(s) (replicaCount=1 + strategy: Recreate + guard).
```

## Consequences and known limitations

- Creating a second writer in the chart is stopped at rendering, at commit time or in CI.
- Writes are an explicit single point of failure. Reads share the deployment, so for now the same holds for them; every release briefly interrupts both.
- Write throughput is limited to one pod. Under load the excess writes get 503, and clients have to retry according to `Retry-After`.
- A replica count changed at runtime is only detected, not blocked; between the change and the alert firing, two writers may already have written at the same time.
- Detection has a blind spot: the alert reads the state recorded by the Kubernetes control plane. When a node loses contact with the control plane while the old pod keeps running on it, the alert cannot see that pod. Only a Lease plus fencing on the push (see below) closes this gap.

## Alternatives considered

### Overlap during rolling updates

| Option | During a release | Outcome |
|---|---|---|
| `strategy: Recreate` | Brief interruption | Adopted: one line of configuration, and a single replica has no high availability anyway |
| `RollingUpdate` with `maxSurge: 0` | Brief interruption | Same effect, no added benefit |
| Kubernetes Lease | No interruption | Deferred, see below |
| Read/write split deployment | Only reads uninterrupted | Deferred, see below |

### Fetching before taking the lock

Fetching first and then queueing for the lock would shorten the time the lock is held. But the remote may move on while the write is queued, so the base it branches from is still stale, which is the very problem to be solved. Not adopted.

### Lease as a distributed write lock (deferred)

Several replicas elect the only writer through a Kubernetes Lease (a lease held by one pod at a time). Releases that do not interrupt writes, and handing writes over between pods, both go this way. The earlier evaluation is in [#787](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/787) (closed; reopen it when one of the conditions below holds).

- **When to reconsider**: writes need releases without interruption; or multiple writers at runtime have become a real risk (`TenantApiSingleWriterBreach` fires).
- **Prerequisite**: pushes must carry fencing (rejecting writes from a holder whose lease has expired), for example git's `--force-with-lease`. Electing a writer is not enough: an old writer that was paused or disconnected may still finish the push it had in hand when it resumes.

### Read/write split deployment (deferred)

A read deployment with several replicas and rolling updates; the write deployment stays at one replica with Recreate. tenant-api has no read-only mode today; that has to be built first.

- **Why not now**: reads are a low-frequency path used by an admin UI, and no data shows that they need high availability.
- **When to reconsider**: more than two people use it at the same time on a sustained basis. The alert `TenantApiReadHANeeded` (`info`) fires when the 7-day average of the number of simultaneous users, `tenant_api_rate_limit_active_callers`, is above 2; those 7 days must also contain at least 150 hourly samples, which avoids false alarms right after a deployment. It counts people rather than requests because a single administrator working in the Portal already issues many requests.
- **What the signal depends on**: the number comes from the per-caller rate limiter. With the limiter disabled (`TA_RATE_LIMIT_PER_MIN=0`) it is always 0 and the alert never fires. The limiter is on by default (100 requests per minute per caller).
- **Limitation**: it makes releases interruption-free for reads only; for writes as well, it has to be done together with the Lease.

### Write priority lanes (deferred)

Give people's operations in the Portal priority over bulk background writes by machines. tenant-api currently has no machine callers (see [ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)), so first come, first served plus load shedding is enough.

- **When to reconsider**: when the first background program that writes automatically and may hold the write lock for a long time is about to go live. First label writes as human or machine and measure how long people wait and what share of their writes is refused; start building only if that gets worse.

## Related

- [ADR-301](301-tenant-api-writes-tenant-config-back-to-git.en.md): the two modes of writing back to Git
- [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.en.md): runtime state that is not written back to Git
- [Tenant API: run only one replica](../api/tenant-api-hardening.en.md#operating-run-only-one-replica) (the interruption during upgrades, and what to do about the two alerts)
- Implementation: `helm/tenant-api/templates/deployment.yaml`, `scripts/tools/lint/check_single_writer_invariant.py`, `components/tenant-api/internal/gitops/` (`admission.go` load shedding, `writer_base.go` fetch before a write, `gitcmd.go` timeouts), `components/tenant-api/internal/platform/circuitbreaker.go` (circuit breaker), `rule-packs/rule-pack-platform.yaml` (the two alerts)
