---
title: "ADR-301: tenant-api Writes Tenant Config Back to Git, by Direct Commit or by PR"
tags: [adr, architecture, api, gitops, tenant-management]
audience: [platform-engineers, developers]
version: v2.9.0
lang: en
---
# ADR-301: tenant-api Writes Tenant Config Back to Git, by Direct Commit or by PR

> **Language / 語言：** **English (Current)** | [中文](./301-tenant-api-writes-tenant-config-back-to-git.md)

## Status

**Accepted** (2026-04-05)

## Decision in brief

tenant-api (a standalone Go HTTP service, the management backend of da-portal) writes tenant configuration into Git on the operator's behalf. Git remains the single source of the configuration, and there is no separate database. There are two write-back modes, chosen at deployment: in **direct mode** each write is a commit in tenant-api's own working tree, never pushed; in **PR mode** each write cuts a branch from the latest base branch and opens a PR on GitHub or an MR on GitLab, and takes effect only after the merge. Production uses PR mode; direct mode only suits an environment where threshold-exporter and tenant-api read the same directory, such as a local trial.

## Terms

- **GitOps**: an operating model in which a Git repo is the single source of configuration and every change reaches the system through Git.
- **conf.d/**: the directory holding tenant config YAML, from which the configuration threshold-exporter reads is made.
- **base**: the branch a PR is merged into, usually `main`.
- **PR / MR**: a Pull Request on GitHub, a Merge Request on GitLab. In this document PR covers both.

## Background

Before this decision, da-portal could only display configuration. Domain experts edited tenant YAML by hand and updated it through a ConfigMap or a GitOps workflow: the format was easy to get wrong, and errors surfaced only when the exporter loaded the file; a manual `kubectl apply` or `git push` could not record uniformly who the operator was; switching 20 tenants to silent meant editing 20 files; and a team could not be restricted to the tenants it is responsible for.

So a controlled write channel was needed, and where it writes to depends on the environment:

- A local trial wants to change a value and see the result at once.
- Regulated environments (finance, healthcare) require that at least one other person reviews a change before it takes effect (the four-eyes principle), and want CI to run and the reviewers and discussion to be on record before the merge.

## Decision

Add tenant-api, which validates, authorizes and writes changes to conf.d/:

- It is written in Go and uses threshold-exporter's config parsing and validation code directly, so there is no second schema to maintain.
- `_rbac.yaml` decides who may read and write which tenants: it maps identity-provider groups to tenants (a full ID, `*`, or a prefix such as `db-a-*`) and permissions (`read`, `write`, `admin`). How the caller's identity is obtained is in [ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md).
- For every write that would change conf.d/, the whole configuration tree as it would be after the write is judged first ([ADR-203](203-conf-d-is-parsed-once.en.md)); if it is not valid, the write is refused and nothing is written.
- The commit's author is the operator's email, in both modes.
- All writes run one at a time and are refused under overload, see [ADR-304](304-tenant-api-has-exactly-one-writer.en.md).
- Only tenant configuration is written back to Git; runtime state such as groups and saved views is not, see [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.en.md).

### The two modes and how to choose

| | Direct mode (`direct`) | PR mode (`pr-github` / `pr-gitlab`) |
|---|---|---|
| What a write produces | A commit in tenant-api's working tree, not pushed | A branch pushed to the remote, plus a PR awaiting review |
| When it takes effect | At threshold-exporter's next reload, when it reads the same directory | After the PR is merged and the GitOps pipeline has delivered the configuration to threshold-exporter ([how to deploy](../integration/gitops-deployment.en.md)) |
| When routing (`_routing`) takes effect | The same in both modes: after the Alertmanager config is regenerated and loaded ([how to](../integration/byo-alertmanager-integration.en.md#2-generate-the-merged-config)) | The same |
| Review | None | GitHub / GitLab review and CI |
| Two people changing one tenant | A write that replaces an existing tenant file whole must carry `X-DA-Base-Hash` (the file hash it got when reading); without it, or if the file has changed since, 409 | The same, compared with the latest remote base; also, 409 if the tenant already has an open PR |
| Needs | A Git working tree | A remote repo and a token |
| Suits | A local trial | Production |

The tenant-api binary defaults to `direct`, but the Helm chart has no default and refuses to render until `writeBack.mode` is set. In a chart deployment, threshold-exporter reads a separately deployed ConfigMap, not tenant-api's working tree: writes made in direct mode never reach it, and with the default emptyDir working tree even the commits are gone once the pod is recreated. Using direct mode in the chart also requires `writeBack.directAcknowledgeNotDelivered: true`, to state that this is understood.

When `--write-mode` (environment variable `TA_WRITE_MODE`) is not one of the three values above, tenant-api refuses to start rather than falling back to direct mode.

### The life of a PR

1. **Submitted**: tenant-api cuts the branch `tenant-api/<tenant ID>/<UTC time>-<random>` from the latest base, commits, pushes, opens the PR, and answers `pending_review` with the PR's link. All of this happens in a temporary working tree; the serving working tree stays on base throughout. When the content equals the base, no PR is opened and the answer is `no_changes`.
2. **Pending review**: tenant-api keeps a list of open PRs in memory, syncs it with GitHub / GitLab periodically, and serves it at `GET /api/v1/prs` (optionally with `?tenant=<id>`).
3. **Merged or closed**: tenant-api takes no part. Once a PR is no longer open, the next sync drops it from the list and the tenant can get a new PR.

The configuration values shown on the Tenant Manager page are those on base, not the ones under review. Pending changes are marked separately: a notice at the top of the page says how many PRs are pending, and each PR also shows as `PR #N` on the card of every tenant it covers. A caller sees a PR only when they can read every tenant it covers.

### Reads follow the remote base

In PR mode tenant-api keeps its serving working directory at the remote's base: it syncs once at startup, then asks the remote every 30 seconds (`tenantApi.reloadInterval` in the chart), and every write that fetches the latest base syncs too. After a merge, the read API and the pages show the new value by the next time it asks; the pod need not be restarted. The same goes for the administrative configuration tenant-api itself reads, such as `_tenant_orgs.yaml`: it takes effect on its own after the merge. Each of these is re-read on its own timer, up to one interval after the tenant configuration of the same merge. When that merge also moves a tenant to another organization, the old one can still read the new content for that long.

There is one setting for the base (`TA_GIT_BASE_BRANCH`, `writeBack.baseBranch` in the chart): reads follow it, branches are cut from it, and PRs target it. If the three could be set apart, the pages could show something other than what the PR changes.

A sync replaces each file in one step, so a read never finds a file missing or half written. When one merge changed several files, a read may briefly see some of them new and others old. In two cases git rewrites a file in place instead: a file stored with CRLF in the repository that `.gitattributes` also marks `text`, and going back to the previous commit on a full disk.

When it cannot sync, reads stay at the last content. Each write fetches the remote's base for itself. For a tenant changed on the remote since the last sync, reads return a stale hash, so its whole-file `PUT` keeps getting a 409 until the sync recovers; other tenants and batch writes are not affected by reads being behind. A fetch that times out answers 503; after one that fails otherwise the branch is cut from the base last fetched, and the write answers 503 only if it cannot be pushed:

- **The remote is unreachable**: writes cannot be sent then either (they answer 503). The sync retries at growing intervals, at most 5 minutes apart (or the interval itself, if that is set longer).
- **The local base holds commits the remote does not have** (for example this working directory once ran in direct mode): following the remote would drop them, so it stops syncing and logs an error; an operator finds out where they came from, then keeps or drops them. Writes do not carry these commits.
- **The working directory cannot be written** (a full disk, or a file git cannot replace, for example a read-only mount): it stays at or goes back to the commit it was at, and writes are not blocked by it. With a file that cannot be replaced, every retry replaces the others and then puts them back, so a read may briefly see new values.
- **The new content makes the git configuration name a `filter` / `diff` / `merge` driver** (possible only where that configuration already includes a file of the working directory): tenant-api does not run git under such a configuration, so reads stand still and writes are refused until an operator changes it.
- **The remote rewrote the base's history** (a force push): it follows, with a warning, as long as the local base has no commits of its own.

After about 20 minutes without a successful sync, the alert `TenantApiBaseSyncStale` fires.

### One open PR per tenant

When two PRs change the same tenant, the final state depends on which is merged last (one turns silence on, the other turns it off), and a reviewer cannot tell. So a single write (`PUT /api/v1/tenants/{id}`) to a tenant that already has an open PR gets a 409 with a link to that PR (no link when the caller cannot read every tenant the PR covers, or while the PR is still being created). A batch is refused whole (422) when any one of its tenants already has an open PR, and the results say which tenants. Before refusing because the list shows an open PR, tenant-api syncs it with the platform once more, so that a PR merged a moment ago does not block the write.

### A batch becomes one PR

One batch write (`POST /api/v1/tenants/batch`) is one commit, and in PR mode one PR. Reviewers see the related changes together instead of being flooded by 20 PRs.

A batch is all or nothing: if any operation is refused, the answer is 422 (`status: rejected`) and no tenant is written, in either mode. Direct mode accepts `?async=true` to run in the background, with the result looked up by the returned `task_id`; PR mode ignores the parameter and always runs synchronously.

### Token permissions

PR mode uses one token to clone, push and open PRs. Give it only the least permission needed on the target repo:

| Platform | Permission |
|---|---|
| GitHub | `contents: write` + `pull_requests: write` |
| GitLab | `api` scope |

On GitLab the `api` scope grants everything within the token's reach, so use a Project Access Token limited to one project, not a personal token. How to create and configure the token is in the [write-back setup](../integration/tenant-api-git-platform.en.md#3-set-up-write-back).

The token lives in a Kubernetes Secret and the chart injects it as an environment variable; it is not written to the repo URL, a ConfigMap or the disk. Without a token or a target repo, tenant-api refuses to start; an invalid token only logs a warning at startup.

### Example: two writes in a row to one tenant in PR mode

Helm values:

```yaml
gitRepoUrl: https://github.com/org/repo.git
writeBack:
  mode: pr-github
  baseBranch: main
  github:
    repo: org/repo
  token:
    secretName: tenant-api-forge-token   # an existing Secret, key name: token
```

`alice@example.com` sets `db-a-prod` to silence critical:

```text
PUT /api/v1/tenants/db-a-prod
X-DA-Base-Hash: 3f1c9a0b7d52e684

tenants:
  db-a-prod:
    _silent_mode: "critical"
```

The header's value is the `source_hash` that `GET /api/v1/tenants/db-a-prod` returned when the page was opened; a new tenant is created without it. The answer is 200; the configuration is not in effect yet:

```json
{
  "status": "pending_review",
  "tenant_id": "db-a-prod",
  "pr_url": "https://github.com/org/repo/pull/42",
  "pr_number": 42,
  "message": "PR/MR created. Configuration will take effect after merge."
}
```

Sending it again before PR #42 is merged gets a 409 (it also carries a request ID, left out here):

```json
{
  "code": "PENDING_PR_EXISTS",
  "error": "pending_pr_exists",
  "existing_pr_url": "https://github.com/org/repo/pull/42",
  "message": "A pending PR/MR for db-a-prod already exists or is being created. Merge or close it first.",
  "pr_number": 42
}
```

## Consequences and known limitations

**What we get**

- Domain experts manage tenants through a page, and configuration errors are stopped before the write.
- Every change stays in Git history with the operator as author; PR mode adds the reviewers, approvals and discussion.
- Environments that need review reuse GitHub's / GitLab's review and CI instead of building an approval flow.

**What PR mode costs**

- **Eventual consistency**: a successful write is not yet in effect, and the UI has to tell "in effect" from "pending review".
- **The hash is compared only up to the moment of the write**: `PUT` replaces the tenant's file whole, and its hash is compared with the remote base at that moment, so a change merged after the page was opened makes the write a 409 instead of being reverted. When the platform is reachable but fetching the base fails (not a timeout), the comparison is with the base fetched last; a PR cut from it that touches the same lines as a change merged since conflicts when it is merged, and the reviewer resolves it. Batch writes change only the keys they name and take no hash.
- **Dependence on an external platform**: while GitHub / GitLab is unavailable, tenant configuration cannot be written; the answer is 503, asking to retry later. When the token lacks permission, retrying does not help and the token has to be replaced: a refused push is answered with 503 `GIT_PUSH_FAILED` (the same code as an unreachable platform), a platform that refuses to open the PR with 403 `FORGE_FORBIDDEN`.
- **A branch without a PR may stay on the remote**: a failed push answers 503 `GIT_PUSH_FAILED` and opens no PR. When the push succeeds but the platform refuses to open the PR, tenant-api deletes the branch it just pushed. In these cases the branch (its name starts with `tenant-api/`) stays on the remote, and an operator has to compare it with the open PRs and delete it: the push timed out although the remote accepted it; the request to open the PR timed out or got a 5xx, so whether the PR exists is not known (deleting the branch would close a PR that does); the deletion failed, or tenant-api exited before it finished. While it is not known, the tenants count as having an open PR, and a retry goes through only after a sync with the platform shows there is none.
- **"One open PR" does not see every PR**: tenant-api relies on the platform's list of open PRs. When the platform does not list a new PR yet, a request to open a PR that timed out completes later, or there are more open PRs than the pages tenant-api reads, a retry may open another PR for the same tenant. Also, which tenants a batch PR covers is recorded only in memory. After a restart tenant-api no longer recognizes batch PRs opened before it, so it may open another PR for the same tenant, and the cards do not show the old one.
- **Git conflicts caused outside the API are not handled**: for example someone pushing a commit to the PR branch by hand. Conflicts on GitLab MRs are logged and counted in a metric; GitHub's PR list does not carry this information, so they go undetected.

**What direct mode costs**

- There is no review, and writes never leave tenant-api's working tree.
- When someone commits to the same working tree outside tenant-api at the same time, the write gets a 409 `CONFLICT` and nothing is written; refresh and retry. The exception is a batch write: a 409 with `committed: true` means the commit was made and only the finishing steps were left undone. Do not resend it; read the state again first.

**Out of scope**

- Only tenants kept one per file at the root of conf.d/ can be written. A tenant declared in a subdirectory or a shared file can be read, but a write gets a 409 `TENANT_GIT_MANAGED`; change it in Git directly.
- Permissions are per tenant; there are no field-level permissions.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep the configuration in a database | Git is already the single source; a database would mean keeping the two in sync. Git history can already restore the configuration at any point in time |
| Build our own approval queue, or merge automatically with a Git hook | Rebuilds the review, approval and CI integration GitHub / GitLab already have, at a high maintenance cost |
| Only cut a branch and let the operator open the PR in Git | The operator has to leave the page and finish by hand, which is easily forgotten |
| Write to a write-ahead log first, then apply | Tenant configuration does not need database-grade durability |
| Write tenant-api in Python | Two sets of config validation to maintain, one in Go and one in Python |
| Push config changes to the browser in real time | The page re-reads when it needs to; write conflicts are decided at the moment of the write and do not rely on push |

## Implementation

- `components/tenant-api/internal/gitops/` — writing, committing and pushing in both modes
- `components/tenant-api/internal/platform/`, `internal/github/`, `internal/gitlab/` — opening PRs and the list of open PRs
- `components/tenant-api/internal/handler/` — the write, batch and `/prs` endpoints
- `components/tenant-api/internal/rbac/` — loading `_rbac.yaml` and permission checks
- `writeBack` in `helm/tenant-api/values.yaml` — mode, target repo and token

## Related

- [ADR-304](304-tenant-api-has-exactly-one-writer.en.md) — a single writer, fetching the latest base before a write, load shedding
- [ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) — how the caller's identity is established
- [ADR-203](203-conf-d-is-parsed-once.en.md) — the generator judges the whole config tree before a write
- [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.en.md) — runtime state that is not written back to Git
- [ADR-403](403-operator-native-integration-path.en.md) — the Operator path
- [tenant-api reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md) — all endpoints and environment variables
