---
title: "Tenant API: Write Rules and Error Handling"
tags: [api, reference, tenant-api]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: en
---

# Tenant API: Write Rules and Error Handling

> **Language / 語言：** **English (Current)** | [中文](./tenant-api-hardening.md)
>
> For anyone who calls tenant-api, and for the people who operate it: which requests are refused, and what to do for each error code.

| I want to… | Go to |
|---|---|
| Learn to read and write tenant settings | [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md) |
| Look up an error code | [When you get an error](#when-you-get-an-error) |
| Fix "every write fails" | [Operating: get writes working again](#operating-get-writes-working-again) |
| Find every endpoint, setting and metric | [REFERENCE](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md) |
| Set who can see and change what | [RBAC](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md) |

## What applies to every request

- **Request limit**: 100 requests per user per 60 seconds; above that, 429. Change it with `TA_RATE_LIMIT_PER_MIN`.
- **Tracking ID**: responses carry `X-Request-ID`, and an error body has the same value as `request_id`. Include it when you report a problem, so that the request can be found in the log. An `X-Request-ID` you send is not used. A 400 for malformed HTTP and a 431 for oversized headers have no ID and cannot be found in the log.
- **The format must be exact**: extra fields, repeated keys, field names in a different letter case and undefined query parameters all give 400, naming the place. JSON requests need `Content-Type: application/json`.
- **Browsers may only call it from the same site**: a write sent from another site's page always gets 403. Command-line tools and scripts are not affected.
- **What you may not see looks the same as what does not exist**: error messages do not reveal that a tenant or group exists.

## Write rules

**Read before you write.** Put the `source_hash` you read into the `X-DA-Base-Hash` header of the write. If someone changed it in between, you get 409 `CONFLICT` and their change is not overwritten. It is required when you change an existing tenant. For changing or deleting a group it is optional, but without it nothing is checked.

**The whole configuration is checked before a write.** A write that changes conf.d is first applied to all of conf.d and judged with the same check as `da-tools generate-routes --config-dir conf.d --validate --strict`. So a broken file elsewhere can also stop your write. When the check fails, nothing is written. Changing only groups, views or federation settings themselves skips this check.

**A batch is written in full or not at all.** If any item fails you get 422, and `results[]` gives the reason for each item.

**Credentials cannot be written out in the configuration.** Use a Secret; see [Notification routing](../integration/notification-routing.en.md#keep-credentials-in-a-secret).

**Some tenants can only be changed in Git.** When `managed_by` in a response is `git`, the file is shared with other tenants or uses a form the API does not handle.

**People without write permission do not see credentials.** The values become `<masked: write permission required>`, and `source_hash` is empty.

| Size limit | Maximum | Setting |
|---|---|---|
| Items in one batch | 1000 | — |
| Batch request | 256 KiB | `TA_MAX_BATCH_BODY_BYTES` |
| Other requests | 1 MiB | `TA_MAX_BODY_BYTES` |
| One tenant's file | 64 KiB | `TA_MAX_TENANT_DOC_BYTES` |

Values in a batch are strings, so structured keys such as `_metadata` and `_custom_alerts` cannot be changed in a batch. Use `PUT /tenants/{id}`.

## When you get an error

```json
{
  "error": "rate limit exceeded for alice@example.com; try again in 42s",
  "code": "RATE_LIMITED",
  "request_id": "7NQ4KXJ2M3PZ5VYRBW6TCHLG2E",
  "retry_after_s": 42
}
```

In a program, test `code` and do not compare the text of `error`. One `code` always calls for the same action, and the groups below follow that action. Each item in a batch result uses the same codes.

### Wait, then send the same request again

When the response carries `Retry-After`, wait that long. Nothing was written, so sending again is safe.

<!-- remedy: retry_after -->

| `code` | Status | Situation |
|---|---|---|
| `RATE_LIMITED` | 429 | Too many requests |
| `WRITE_OVERLOADED` | 503 | Too many writes are waiting |
| `GENERATOR_BUSY` | 429 | The container that does the check could not finish this time |
| `VALIDATOR_UNAVAILABLE` | 503 | The container that does the check is not available. If it continues, contact an operator |
| `POLICY_UNAVAILABLE` | 503 | The deployment policy file cannot be read. If it continues, contact an operator |
| `FORGE_UNAVAILABLE` | 503 | GitHub or GitLab cannot be reached |
| `GIT_PUSH_FAILED` | 503 | The branch could not be pushed, and no PR was opened |
| `TREE_NOT_ON_BASE` | 503 | The configuration repo has just been switched back to its main branch |
| `UPSTREAM_ERROR` | 502, 503 | Another service it depends on failed for now, or the server is shutting down |
| `PREVIEW_BUSY` | 429 | The alert preview container is busy |
| `PREVIEW_UNAVAILABLE` | 503 | The alert preview container does not answer |

### Read it again and redo the change

<!-- remedy: refresh_retry -->

| `code` | Status | Situation |
|---|---|---|
| `CONFLICT` | 409 | Someone made a change after you read it. Read it again, apply your change and send it |

### First check whether it was written

⛔ In these cases the write may already have happened. Do not simply send it again: read the current content first.

Right after a change to groups, views or federation settings, a read may still return the old content. Read again after a few seconds; at the latest it is current after the next reload (every 30 seconds by default).

<!-- remedy: refresh -->

| `code` | Status | Situation |
|---|---|---|
| `WRITE_OUTCOME_UNKNOWN` | 503 | Saving failed partway, and the server does not know whether it was saved |
| `REQUEST_TIMEOUT` | 504 | It did not finish in time |
| `BATCH_COMMITTED` | 409 | The batch was written, but the server did not finish cleaning up |
| `STATE_RELOAD_FAILED` | 503 | It was saved, but reads do not show it yet. Do not send it again; continue once reads show it. By default the server reloads every 30 seconds |

⚠️ If a proxy in front retries 5xx responses on its own, turn that off for writes.

### Change the request

<!-- remedy: fix_request -->

| `code` | Status | Situation |
|---|---|---|
| `INVALID_BODY` | 400 | The body is malformed; `violations[]` lists each field |
| `BAD_REQUEST` | 400 | Any other problem with the request. When the message has `key verdict:`, a key is one nothing reads, usually a typo |
| `GENERATOR_FINDINGS` | 422 | The whole configuration would be invalid after the write; see below |
| `GENERATOR_REJECTED` | 422 | No verdict could be given; see `reason`. For `too_large`, split the batch; for the others, contact an operator |
| `PAYLOAD_TOO_LARGE` | 413 | The request is too large |
| `UNSUPPORTED_MEDIA_TYPE` | 415 | `Content-Type: application/json` is missing |
| `METHOD_NOT_ALLOWED` | 405 | This path does not support this method |
| `CROSS_ORIGIN_REFUSED` | 403 | Sent from another site's page |
| `GROUP_LAST_MEMBER` | 409 | A group needs at least one member. If you no longer want the group, delete it |
| `CANDIDATE_INVALID` | 400 | The `_rbac.yaml` given for a trial run is wrong |

`findings[]` of `GENERATOR_FINDINGS` says what is invalid:

- `related: true` concerns the tenant or file of this write. Look at these first.
- `pre_existing: true` was there before the write and has to be fixed first.
- `unrelated_findings_withheld` is the number of problems that do not concern you and that you may not see. When it is not 0, ask a platform administrator.

### Fix it in the configuration repo

Sending it through the API again will not help; it has to be fixed in Git.

<!-- remedy: fix_in_repo -->

| `code` | Status | Situation |
|---|---|---|
| `TENANT_GIT_MANAGED` | 409 | This tenant can only be changed in Git; `git_managed_reason` gives the reason |
| `TENANT_FILE_AMBIGUOUS` | 409 | The tenant has both a `.yaml` and a `.yml` file; delete one |
| `TENANT_DECLARED_ELSEWHERE` | 409 | Another file already declares this tenant |
| `TENANT_CONFIG_NOT_LOADABLE` | 409 | The tenant's existing file is broken; `config_error` gives the reason |
| `CONFIG_DECODE_ERROR` | 500 | Configuration content cannot be decoded; the message says which part |
| `TENANT_TREE_UNREADABLE` | 409 | conf.d has a broken symbolic link; see [Operating](#operating-get-writes-working-again) |
| `TENANT_FILE_DIRTY` | 409 | Someone changed the file on the server without committing it; see [Operating](#operating-get-writes-working-again) |

### Deal with the one that is already there, or pick another name

<!-- remedy: existing -->

| `code` | Status | Situation |
|---|---|---|
| `PENDING_PR_EXISTS` | 409 | The tenant already has a PR that is not merged; its address is in `existing_pr_url`. Merge or close it first |
| `TOKEN_LIMIT_REACHED` | 409 | The tenant has as many federation tokens as it may; revoke one first |

<!-- remedy: choose_other -->

| `code` | Status | Situation |
|---|---|---|
| `GROUP_ID_UNAVAILABLE` | 409 | This group ID cannot be used; pick another |

### No permission, or not found

<!-- remedy: permission -->

| `code` | Status | Situation |
|---|---|---|
| `UNAUTHORIZED` | 401 | Not signed in |
| `FORBIDDEN` | 403 | No permission. The message lists the tenants you lack permission for |
| `MASKED_PREVIEW_UNAVAILABLE` | 422 | You have no write permission and the credentials in this file cannot be hidden safely, so there is no preview |

<!-- remedy: not_found -->

| `code` | Status | Situation |
|---|---|---|
| `NOT_FOUND` | 404 | It does not exist, or you may not see it |
| `TASK_NOT_FOUND` | 404 | The task does not exist, has expired, or was not sent by you. After a server restart, older tasks cannot be found either |

### Contact an operator

<!-- remedy: operator -->

| `code` | Status | Situation |
|---|---|---|
| `INTERNAL_ERROR` | 500 | An error inside the server; look up `request_id` in the log |
| `TENANT_STORE_FAULT` | 500 | conf.d on the server has a file that cannot be read; see the next section |
| `GIT_DRIVER_CONFIGURED` | 500 | The Git configuration has a driver that is not allowed; see the next section |
| `FORGE_FORBIDDEN` | 403 | tenant-api's GitHub or GitLab token lacks permission |
| `STATE_FULL` | 507 | The storage for groups, views and federation settings is full |
| `FEDERATION_NOT_CONFIGURED` | 503 | Federation is not set up in this deployment |
| `PREVIEW_NOT_CONFIGURED` | 503 | The alert preview is not installed in this deployment |
| `SIMULATE_NOT_PROVIDED` | 501 | This deployment does not offer simulation |

## Operating: get writes working again

These cases stop everyone's writes, or every write to one tenant. Reading other tenants is not affected; reading the tenant whose file is broken can fail too.

### A broken link in conf.d: `TENANT_TREE_UNREADABLE`

A symbolic link points to something that does not exist, or links form a loop. Fix or remove it in Git. If the broken link is the tenant's own file, simply write the tenant through the API: the link is replaced with a proper file.

People with write permission on every tenant see the file names in `unreadable` of the response; everyone else sees only the number.

### A file on the server cannot be read: `TENANT_STORE_FAULT`

This is a problem with the server's storage, not with the configuration, for example missing permission or a read error. The `TenantApiStoreUnreadable` alert fires.

1. Search the tenant-api log for `conf.d holds unreadable entries`; it lists the file names.
2. Repair or remove those files on tenant-api's disk, or fetch the whole conf.d from Git again.

### A file was changed but not committed: `TENANT_FILE_DIRTY`

This happens only in `direct` mode. For the steps, see [Troubleshooting](../troubleshooting.en.md#tenant-api-rejects-a-write).

When `git status` lists no change, check whether the file is ignored by `.gitignore`, or marked as not to be compared:

```bash
git status --ignored -- <tenant-file>
git ls-files -v -- <tenant-file>
```

If the first command shows `!!`, delete the file. If the second line starts with `S` or a lowercase letter, remove the mark:

```bash
git update-index --no-skip-worktree <tenant-file>
git update-index --no-assume-unchanged <tenant-file>
```

### A driver in the Git configuration: `GIT_DRIVER_CONFIGURED`

The configuration repo cannot use git-lfs, git-crypt, or any filter, diff or merge driver. They make Git run external programs, and anyone who can commit to the configuration repo could decide which files they run on. tenant-api refuses to start when it finds one at startup, and refuses writes when one appears later.

Inside the tenant-api container, find which setting it is, remove it and restart:

```bash
git -C <config-repo> config --show-scope --show-origin --get-regexp \
  '^(filter\..+\.(clean|smudge|process)|diff\..+\.(textconv|command)|merge\..+\.driver)$'
```

## Operating: run only one replica

Only one replica of tenant-api may run at a time. Two replicas would write to the same Git directory at once, and settings could be damaged or lost.

- Do **not** raise the replica count or attach an autoscaler (HPA, KEDA).
- An upgrade stops the old one before it starts the new one, so for a few seconds you can neither read nor write. Alerts are not affected.

| Alert | Meaning | What to do |
|---|---|---|
| `TenantApiSingleWriterBreach` | Two or more replicas are running | Scale back to one at once, then find what changed it: a manual change, an HPA, or a GitOps tool |
| `TenantApiReadHANeeded` | More people use it now, and the short interruption during upgrades may start to matter | Not a failure. Consider splitting the read and write deployments |

For the reasons and trade-offs, see [ADR-304](../adr/304-tenant-api-has-exactly-one-writer.en.md).

```bash
kubectl -n <namespace> scale deploy/tenant-api --replicas=1
```
