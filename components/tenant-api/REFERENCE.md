# tenant-api 參考：端點、設定、指標

<!-- 產生物，不要手改：說明寫在原始碼（handler 的 swagger 標註、cmd/server/routes_table.go 的 Bar、cmd/server/settings.go、internal/handler/metric_families.go 的 HELP），改完跑 make tenant-api-reference。 -->

> 這頁由程式產生，列出 tenant-api 提供的每個端點、設定與指標，說明沿用程式裡的英文。用途與常見操作見 [README](README.md)。

[HTTP 端點](#http-端點) · [旗標與環境變數](#旗標與環境變數) · [指標](#指標)

## HTTP 端點

不需要身分的端點，TCP port 與 Unix socket 都提供：

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/health` | Liveness probe: always 200. |
| GET | `/ready` | Readiness probe: 503 when the config directory cannot be read or the API socket does not answer; the body names only a fixed reason, the detail is in the log. |
| GET | `/metrics` | Prometheus text format; the families are listed under 指標. |

其餘都在 `/api/v1` 底下，只在 Unix socket 上提供，由同一個 pod 的 oauth2-proxy 轉入。「權限」是 `_rbac.yaml` 要給呼叫者的；有分號的，後半是端點自己再檢查的條件。請求與回應本文的欄位見 [swagger.yaml](docs/swagger.yaml)。

| 方法 | 路徑 | 權限 | 摘要 |
|---|---|---|---|
| GET | [`/api/v1/me`](#get-apiv1me) | signed in | Get current user identity and permissions |
| GET | [`/api/v1/tenants`](#get-apiv1tenants) | read on some tenant | List tenants |
| GET | [`/api/v1/tenants/search`](#get-apiv1tenantssearch) | read on some tenant | Search tenants |
| POST | [`/api/v1/tenants/simulate`](#post-apiv1tenantssimulate) | signed in | Simulate preview is not provided |
| GET | [`/api/v1/tenants/{id}`](#get-apiv1tenantsid) | read on the tenant | Get tenant config |
| POST | [`/api/v1/tenants/{id}/diff`](#post-apiv1tenantsiddiff) | read on the tenant | Preview config diff |
| PUT | [`/api/v1/tenants/{id}`](#put-apiv1tenantsid) | write on the tenant | Update tenant config |
| POST | [`/api/v1/tenants/{id}/validate`](#post-apiv1tenantsidvalidate) | read on the tenant | Validate tenant config |
| GET | [`/api/v1/tenants/{id}/effective`](#get-apiv1tenantsideffective) | read on the tenant | Get tenant effective (merged) config |
| GET | [`/api/v1/tenants/{id}/metrics`](#get-apiv1tenantsidmetrics) | read on the tenant | Discover a tenant's metric names |
| GET | [`/api/v1/tenants/{id}/versions`](#get-apiv1tenantsidversions) | read on the tenant | Reconcile a tenant's version-aware thresholds with its running versions |
| POST | [`/api/v1/tenants/{id}/recipe-preview`](#post-apiv1tenantsidrecipe-preview) | read on the tenant | Would-fire preview of one recipe for a tenant |
| PUT | [`/api/v1/tenants/{id}/custom-alerts`](#put-apiv1tenantsidcustom-alerts) | write on the tenant | Replace a tenant's custom-alert recipes |
| GET | [`/api/v1/tenants/{id}/routing`](#get-apiv1tenantsidrouting) | read on the tenant | Get a tenant's notification routing |
| PUT | [`/api/v1/tenants/{id}/routing`](#put-apiv1tenantsidrouting) | write on the tenant | Replace a tenant's notification routing |
| POST | [`/api/v1/tenants/batch`](#post-apiv1tenantsbatch) | read on some tenant; write on every tenant named | Batch tenant operations |
| GET | [`/api/v1/groups`](#get-apiv1groups) | read on some tenant | List all custom groups |
| GET | [`/api/v1/groups/{id}`](#get-apiv1groupsid) | read on some tenant | Get a single group |
| PUT | [`/api/v1/groups/{id}`](#put-apiv1groupsid) | write on some tenant; creating: write on every member; editing: write on one member | Create a group, or edit its label, description and filters |
| DELETE | [`/api/v1/groups/{id}`](#delete-apiv1groupsid) | write on some tenant; write on every member | Delete a group |
| POST | [`/api/v1/groups/{id}/batch`](#post-apiv1groupsidbatch) | read on some tenant; write on every member | Batch operation on group members |
| PUT | [`/api/v1/groups/{id}/members/{tenant}`](#put-apiv1groupsidmemberstenant) | write on some tenant; write on that member | Add a member to a group |
| DELETE | [`/api/v1/groups/{id}/members/{tenant}`](#delete-apiv1groupsidmemberstenant) | write on some tenant; write on that member | Remove a member from a group |
| GET | [`/api/v1/views`](#get-apiv1views) | read on `*`; that rule has no `org-scope` | List all saved views |
| GET | [`/api/v1/views/{id}`](#get-apiv1viewsid) | read on `*`; that rule has no `org-scope` | Get a single saved view |
| PUT | [`/api/v1/views/{id}`](#put-apiv1viewsid) | write on `*`; that rule has no `org-scope` | Create or update a saved view |
| DELETE | [`/api/v1/views/{id}`](#delete-apiv1viewsid) | write on `*`; that rule has no `org-scope` | Delete a saved view |
| GET | [`/api/v1/tasks/{id}`](#get-apiv1tasksid) | read on some tenant; only the caller who submitted the task | Poll an async batch task |
| GET | [`/api/v1/prs`](#get-apiv1prs) | read on some tenant | List pending PRs/MRs |
| GET | [`/api/v1/tenants/{id}/federation`](#get-apiv1tenantsidfederation) | read on the tenant | Get a tenant's effective federation metric subset |
| PUT | [`/api/v1/tenants/{id}/federation`](#put-apiv1tenantsidfederation) | read on the tenant; admin on the tenant | Replace a tenant's federation metric subset |
| GET | [`/api/v1/tenants/{id}/federation/log-visibility`](#get-apiv1tenantsidfederationlog-visibility) | read on the tenant | Get a tenant's log visibility selection |
| PUT | [`/api/v1/tenants/{id}/federation/log-visibility`](#put-apiv1tenantsidfederationlog-visibility) | read on the tenant; admin on the tenant | Replace a tenant's log visibility selection |
| GET | [`/api/v1/federation/policy`](#get-apiv1federationpolicy) | read on some tenant | Get the platform federation whitelist |
| PUT | [`/api/v1/federation/policy`](#put-apiv1federationpolicy) | read on `*`; admin on `*` by a rule with no `org-scope` | Replace the platform federation whitelist |
| POST | [`/api/v1/federation/tokens`](#post-apiv1federationtokens) | read on some tenant; admin on the token's tenant | Issue a tenant federation token |
| GET | [`/api/v1/federation/tokens`](#get-apiv1federationtokens) | read on some tenant; admin on the token's tenant | List a tenant's federation tokens |
| GET | [`/api/v1/federation/tokens/history`](#get-apiv1federationtokenshistory) | read on some tenant; admin on the token's tenant | List a tenant's ended federation tokens |
| DELETE | [`/api/v1/federation/tokens/{id}`](#delete-apiv1federationtokensid) | read on some tenant; admin on the token's tenant | Revoke a federation token |
| POST | [`/api/v1/federation/accounts/backfill`](#post-apiv1federationaccountsbackfill) | read on `*`; admin on `*` by a rule with no `org-scope` | Backfill account IDs for all existing tenants |
| GET | [`/api/v1/audit/tenants/{id}/access-report`](#get-apiv1audittenantsidaccess-report) | admin on `*` by a rule with no `org-scope` | Reverse access report: who can access this tenant (audit-only) |
| POST | [`/api/v1/audit/tenants/{id}/access-report/dry-run`](#post-apiv1audittenantsidaccess-reportdry-run) | admin on `*` by a rule with no `org-scope` | What-if dry-run: diff a candidate `_rbac.yaml`'s access report (audit-only) |

### 身分

#### `GET /api/v1/me`

Returns the authenticated user's email, groups, accessible tenants, and permissions. Requires an identity only, no grant: a caller no rule matches (including under a configured `_rbac.yaml` with zero rules) gets 200 with empty permissions and `accessible_tenants`. Lists only the rules matching the caller — a summary of those rules, not of effective access: a matched rule that grants nothing right now (an org-scoped rule without the org claim under enforce) is still listed.

- 權限：signed in
- 狀態碼：200、401

### 租戶

#### `GET /api/v1/tenants`

Returns tenants visible to the authenticated user, filtered by RBAC. `config_derived` is derived from config at request time (「依設定推算」), not observed from Alertmanager. A tenant whose config file is not usable is returned as a degraded row carrying only `id` and `config_error` (unreadable | `not_regular_file` | `malformed_yaml` | `invalid_config` — parses as YAML at the syntax level but cannot be loaded as a tenant config: wrong shape, errors only a typed decode detects, such as duplicate keys, or a declared tenant id that is not valid UTF-8 — threshold-exporter skips such a file whole). Its environment/domain are unknown, so the row is visible only to callers whose matching RBAC rule does not restrict environments or domains. When the conf.d root platform files cannot be read, every other row's metadata carries only the tenant file's own `_metadata` values and the row is marked `metadata_incomplete`; its visibility is that of a degraded row. A row whose `_metadata` does not decode is marked `metadata_incomplete` the same way, with empty metadata fields. Each row carries `managed_by` (api | git) and, for git, `git_managed_reason` — the verdict and codes GET /api/v1/tenants/{id} gives for the same file (absent on an unreadable / `not_regular_file` row). A file that declares one tenant under another name is listed under its name with `git_managed_reason` `id_mismatch`; nothing in it is that row's (the declared id has a row of its own). When no other file declares the row's id, the row is marked `metadata_incomplete` with no other field, and so is any git-managed row whose file does not declare the row's id; its visibility is that of a degraded row. When one other file declares it, the row's fields and metadata are read from that file's block, as for the rows below. Besides one row per conf.d root tenant file (by its name), the list holds every tenant threshold-exporter serves that no root file is named for — declared in a subdirectory, in a file shared with other tenants or named for another id — with `managed_by` git, `git_managed_reason` `no_own_file`, and its fields and metadata read from its own block of the file that declares it; its visibility is that of any labelled row. When two files declare it, the row is the marker and `metadata_incomplete` alone. While no load of conf.d has finished (the first timed out, or a write holds the tree), the list holds the root files' rows alone, read without walking below the root: no `no_own_file` row and no field read from another file (the search response's `config_derivation.load_error` says why).

- 權限：read on some tenant
- 狀態碼：200、500

#### `GET /api/v1/tenants/search`

Server-side filter / sort / pagination over the tenants visible to the caller (RBAC-filtered). Each item's `config_derived` is derived from config at request time (「依設定推算」), not observed from Alertmanager; the response's `config_derivation` names the conf.d files skipped as unparseable. When the conf.d root platform files cannot be read, an item's metadata carries only the tenant file's own `_metadata` values and the item is marked `metadata_incomplete`: like a degraded item (`config_error`) it is visible only to callers whose matching RBAC rule does not restrict environments or domains, no metadata filter (environment / tier / domain / `expected_exporters` / tag) matches it, and q matches its id only. An item whose `_metadata` does not decode is marked `metadata_incomplete` the same way, with empty metadata fields.

- 權限：read on some tenant
- `q`（query）：Case-insensitive substring over id / owner / domain / `expected_exporters` / tags
- `environment`（query）：Exact environment
- `tier`（query）：Exact tier
- `domain`（query）：Exact domain
- `expected_exporters`（query）：An exporter kind the tenant declares in `_expected_exporters`, alone or per cluster (mariadb matches a tenant declaring mariadb or mariadb@east); or a whole kind@cluster entry, matched exactly. Replaces `db_type`, which is refused with 400.
- `tag`（query）：A tag the tenant must carry (case-sensitive)
- `page_size`（query）：Page size
- `offset`（query）：Offset
- `sort`（query）：Sort key
- 狀態碼：200、400、500

#### `POST /api/v1/tenants/simulate`

Simulate preview (merging a tenant.yaml with defaults) is threshold-exporter's endpoint, which this deployment does not offer. Always 501 `SIMULATE_NOT_PROVIDED`; the portal widget shows "not provided" on it. Only POST: other methods on this path address a tenant named simulate.

- 權限：signed in
- 狀態碼：501
  - 501：code `SIMULATE_NOT_PROVIDED`, always

#### `GET /api/v1/tenants/{id}`

Returns the raw YAML and resolved thresholds for a single tenant. `managed_by` says who changes the tenant. "api": its conf.d file (located by its name) is API-shaped — one YAML document declaring only this tenant (or none yet), with no anchor, alias, merge key (&lt;&lt;) or tagged key at the top level or directly under tenants: — so `raw_yaml`, `source_hash` and `custom_alerts` are that tenant's alone. "git": any other file (shared with other tenants, a name that is not the declared id, several documents, YAML indirection where tenants are declared, not YAML), with `git_managed_reason`; the answer is the effective view only — `resolved_thresholds` and `validation_warnings` / `validation_notices`, or `config_error` — and `raw_yaml`, `source_hash` and `custom_alerts` are ABSENT, for every caller. Every write to such a tenant is refused with 409 `TENANT_GIT_MANAGED`; change it in git. A tenant with no conf.d root file of its name that threshold-exporter serves from another file (a subdirectory, a file shared with other tenants or named for another id) is answered the same git-managed way, `git_managed_reason` `no_own_file`; a write to it is refused (409 `TENANT_DECLARED_ELSEWHERE`). Its `resolved_thresholds` are threshold-exporter's full load (the subdirectory defaults chain included), from the snapshot the list's `config_derived` reads, resolved at the snapshot's instant (at most 30s old); absent when that load does not hold the tenant, the snapshot cannot be built, or the one at hand is older than that (a write holds the tree). The same rows, absent alike, answer a tenant whose root file of its name declares nothing for it (a shell, `id_mismatch`) while the exporter serves it from another file. 404 means no conf.d file declares the tenant; two files declaring it answer as /effective does (409). When an API-managed tenant's file cannot be loaded as a tenant config, the answer is still 200 with `raw_yaml` and `source_hash`, plus `config_error` (`invalid_config`, as on the list row); threshold-exporter skips such a file, so `resolved_thresholds`, `custom_alerts` and the validation fields are absent (not empty: the file's content is not vouched for). Partial writes refuse such a file (409 `TENANT_CONFIG_NOT_LOADABLE`) until it is repaired; a whole-file PUT can replace it. When the end-of-life check cannot decode the current file's tenants: block, that PUT requires write permission on all tenants (an RBAC rule with tenants: \["\*"] granting write and no org-scope, environments or domains; a prefix pattern does not count) and is otherwise refused with 400, file unchanged — fix it in git then. When the file's environment/domain labels cannot be read either (it does not parse, or its `_metadata` does not decode), only a platform administrator (such a rule granting admin) may replace it, others get 403 (ADR-305 §7); when allowed, its end-of-life recipe usage counts as none, so a body with an end-of-life recipe is refused. A file that exists but cannot be read at all (permissions, I/O, a directory) refuses the write. A caller who may read the tenant but not write it gets `raw_yaml` with every receiver credential replaced by "&lt;masked: write permission required>" and comments removed, `custom_alerts` masked the same way and `source_hash` empty (masked: true); or `raw_yaml`, `custom_alerts` and `source_hash` empty with `raw_yaml_withheld`: true when the file uses an anchor or alias (inside the tenant's own section: anywhere else makes the tenant git-managed). `declared_elsewhere`, on every 200 shape: true when, in the tree this server reads now, a conf.d file other than the tenant's own declares the tenant id — the condition of 409 `TENANT_DECLARED_ELSEWHERE`, judged as /diff judges it. Not a promise of a write's answer: a write can be refused earlier for another reason, and a PR-mode write judges the latest base branch. When the tenant's own file declares the id too (a duplicate), threshold-exporter keeps the whole tree on its last good load; when only the other file declares it, the exporter loads it from there. It names no file and no other tenant. Absent (not false) when the conf.d walk behind it could not run.

- 權限：read on the tenant
- 狀態碼：200、400、404、409、500
  - 409：Conflict: ambiguous tenant file (code `TENANT_FILE_AMBIGUOUS`), or the tenant's conf.d file is not a regular file (code `TENANT_CONFIG_NOT_LOADABLE`, `config_error` `not_regular_file`), or a tenant with no root file of its name declared by two other conf.d files (code `TENANT_DECLARED_ELSEWHERE`)

#### `POST /api/v1/tenants/{id}/diff`

Returns unified diff between current file and proposed content. The diff header names current/&lt;id>.yaml and proposed/&lt;id>.yaml. The proposed side is what PUT /api/v1/tenants/{id} would write: the proposal, which replaces the tenant's file whole (only an API-managed tenant's file, which holds that tenant alone, is written or shown). A proposal PUT would refuse is refused here exactly as PUT refuses it — the same status and body, judged in PUT's order: the write scope on {id} as the file holds it and as the proposal proposes it, a masked-credential placeholder, the proposal's own shape (it must declare tenants.{id} alone, API-shaped), the tenant file's resolution, a git-managed tenant (409 `TENANT_GIT_MANAGED`, for every caller), a tenant another conf.d file also declares, validation. In PR write mode the current file is this server's copy, which may lag the base branch PUT judges on. The request is read as PUT reads it: the body is the tenant YAML, whatever the Content-Type (there is no JSON envelope), and X-DA-Base-Hash is judged as PUT judges it — a stale one, or none where the tenant's file exists, is PUT's 409 CONFLICT with `current_source_hash` (not for the masked preview below), two lines or a malformed value PUT's 400. A caller shown the masked preview who sends X-DA-Base-Hash gets PUT's 403: its `source_hash` is withheld, so a hash it sends is not judged. A caller who may read the tenant but not write it gets, instead of PUT's 403, the diff of the masked forms of both sides (re-encoded, without comments, every receiver credential replaced by "&lt;masked: write permission required>"), with masked: true; a change to a credential value alone then shows `has_diff` false. Such a caller gets 422 `MASKED_PREVIEW_UNAVAILABLE` when either side is not YAML, holds several documents, or uses an anchor, alias or merge key.

- 權限：read on the tenant
- `X-DA-Base-Hash`（header）：The precondition PUT would judge: a stale one, or none where the tenant's file exists, is PUT's 409 CONFLICT; 400 when malformed or given on two lines; a caller shown the masked preview must leave it out: sending it is a 403
- 狀態碼：200、400、403、409、413、422、500
  - 400：Bad request: the PUT this previews would be refused with this 400 (the same body)
  - 403：Forbidden: the PUT this previews would be refused with this 403 (the same body) — the proposal moves {id} outside the caller's write scope; or the caller is shown the masked preview and sent a well-formed X-DA-Base-Hash (PUT's 403 at its first gate; a malformed or two-line one is the route's 400 first)
  - 409：Conflict: the PUT this previews would be refused — code CONFLICT with `current_source_hash` when X-DA-Base-Hash is stale, or absent where the tenant's file exists; code `TENANT_GIT_MANAGED` when the tenant is git-managed (as PUT's 409, for every caller), ambiguous tenant file (`TENANT_FILE_AMBIGUOUS`), `TENANT_DECLARED_ELSEWHERE`, or code `TENANT_TREE_UNREADABLE` when conf.d holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) other than the file this write replaces (ADR-203 §4: the tree after the write is judged; repair it in git; nothing written; `unreadable_count` always, the entries' names and reasons in the text and in unreadable only for a caller with write permission on all tenants). The tenant's own file being unreadable in any other way (a failed read, a FIFO) is `TENANT_CONFIG_NOT_LOADABLE` (`config_error` unreadable or `not_regular_file`) for every caller: it is never replaced; or code `TENANT_FILE_DIRTY` (direct mode) when the tenant's conf.d file, or an entry at the conf.d root whose name starts with _ (the root platform files the write's key checks read), in tenant-api's copy differs from the commit the write lands on (modified, staged, deleted, untracked or marked skip-worktree / assume-unchanged outside tenant-api, or a link or the target on a symlinked tenant file's way inside the repository changed; a target outside the repository, in a nested repository or a submodule is not judged): fixed text, no path; nothing written; commit or discard the change in the repository, then retry
  - 500：Internal error; or code `TENANT_STORE_FAULT`: tenant-api's own copy of conf.d holds an entry the server cannot read and git cannot hold — a FIFO, socket or device named like a config file, a file whose read fails, a sub-directory that cannot be listed, a failed stat that is not an unresolvable link — other than the written tenant file; it is fixed on the server or its volume (or by resetting the copy from git), not by a write; wins over `TENANT_TREE_UNREADABLE`; nothing written; entry names disclosed as for `TENANT_TREE_UNREADABLE` (the 500 the PUT this previews would get)

#### `PUT /api/v1/tenants/{id}`

Validates, writes, and commits a tenant's YAML configuration. The body replaces the tenant's conf.d file whole. Only an API-managed tenant is written: one whose file (located by its name) is API-shaped — one YAML document declaring only {id}, with no anchor, alias, merge key (&lt;&lt;) or tagged key at the top level or directly under tenants: (anchors and aliases inside the tenant's own section are fine). Any other tenant is git-managed (GET marks it `managed_by`: git) and every write is refused with 409 `TENANT_GIT_MANAGED`, in both write modes; change it in git. The body must be API-shaped too (400), so it declares exactly tenants.{id}.

- 權限：write on the tenant
- `X-DA-Base-Hash`（header）：Required when the tenant already has a file; leave it out for a new tenant. Optimistic concurrency: the `source_hash` GET /tenants/{id} returned for the file this body was derived from. 409 CONFLICT if the file changed since, or exists and none was sent: GET it again, redo the change on it, send the new hash. In PR write-back mode it is compared with the file on the latest base branch. 16 lowercase hex chars; a malformed value is a 400, never ignored.
- 狀態碼：200、400、403、409、413、422、429、500、503
  - 400：Bad request. A value the body writes that is the masked-credential placeholder is code `INVALID_BODY` with one violations\[] entry per value (send the real value; nothing written); A key no reader reads (a misspelt threshold or reserved key, the flat `_routing_receiver_type` — the receiver type is `_routing.receiver.type`) is a 400 `BAD_REQUEST` naming it, from the shared key verdict the route generator container returns (ADR-205 §5; a key the file already held counts too). Routing (receivers, matcher values, `group_by`, the domain policy) is judged by the route generator container: a refusal is a 422 `GENERATOR_FINDINGS`. Also 400 when the tenant id is not a DNS-1123 label: 1-63 lowercase letters, digits and -, starting and ending with a letter or digit (ADR-202; the route generator refuses a tree that declares any other id; nothing written). Also 400 when parse-tree refuses the body, the error naming its kind (ADR-203): more than one YAML document (an empty trailing --- included), a tag outside !!str !!int !!float !!bool !!null !!timestamp !!map !!seq (!!binary, !!set and local or non-specific ! tags included), a null or non-scalar key, a repeated key, a byte order mark past the start, or a syntax or decode error (nothing written). Also 400 when the body is not API-shaped: it declares a tenant besides {id}, several documents, or an anchor, alias, merge key or tagged key at the top level or directly under tenants: (nothing written). Also 400 when the current tenant file's tenants: block cannot be decoded for the end-of-life check and the caller lacks write permission on all tenants (nothing written; when the file's environment/domain labels cannot be read either, the refusal is the 403 below, ADR-305 §7)
  - 403：Forbidden: insufficient permissions. Only a platform administrator (an admin rule on all tenants, the \* pattern, with no org-scope, environments or domains) may change the tenant's environment or domain label (`_metadata`, directly or through `_profile`), or replace a tenant file whose labels cannot be read (ADR-305 §7). The write scope and this label gate are judged again under the writer lock on the tree the write lands on — the serving tree in direct mode, where a write queued ahead may have changed the file; the latest base branch, which this server's local copy may lag, in PR write-back mode: a refusal there is the same 403 — in direct mode with the gate's own text and no other field, in PR write-back mode with `tenant_id` — and nothing is written (no PR/MR or branch is left). A non-administrator's whole-file write over a tenant file whose labels cannot be read is refused here too. Code FORBIDDEN for the caller's permission; in PR write-back mode, code `FORGE_FORBIDDEN` when the forge refuses tenant-api's own configured token the write scope to open the PR/MR — an operator must fix the token
  - 409：Conflict: code `TENANT_GIT_MANAGED` when the tenant is git-managed — its conf.d file (on the latest base branch in PR write-back mode) is not API-shaped; `tenant_id` and `git_managed_reason` (`not_tenant_document`, `several_documents`, `yaml_indirection`, `tenant_count`, `id_mismatch`) in the envelope, naming no other tenant; judged before the base hash; nothing written. Or X-DA-Base-Hash does not match the file, or was not sent and a file exists (code CONFLICT; judged on the latest base branch in PR write-back mode; `current_source_hash` only when the current file is API-shaped: the hash GET /tenants/{id} shows), pending PR, ambiguous tenant file, the tenant is also declared by another conf.d file (code `TENANT_DECLARED_ELSEWHERE`, a fixed text; nothing written), the tenant's conf.d file is not a regular file (code `TENANT_CONFIG_NOT_LOADABLE`, `config_error` `not_regular_file`; nothing written), or code `TENANT_TREE_UNREADABLE` when conf.d holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) other than the file this write replaces (ADR-203 §4: the tree after the write is judged; repair it in git; nothing written; `unreadable_count` always, the entries' names and reasons in the text and in unreadable only for a caller with write permission on all tenants). The tenant's own file being unreadable in any other way (a failed read, a FIFO) is `TENANT_CONFIG_NOT_LOADABLE` (`config_error` unreadable or `not_regular_file`) for every caller: it is never replaced. A tenant file that is itself an unresolvable symlink (dangling, looping, or with a non-directory in its path) does not count: the write replaces it; or code `TENANT_FILE_DIRTY` (direct mode) when the tenant's conf.d file, or an entry at the conf.d root whose name starts with _ (the root platform files the write's key checks read), in tenant-api's copy differs from the commit the write lands on (modified, staged, deleted, untracked or marked skip-worktree / assume-unchanged outside tenant-api, or a link or the target on a symlinked tenant file's way inside the repository changed; a target outside the repository, in a nested repository or a submodule is not judged): fixed text, no path; nothing written; commit or discard the change in the repository, then retry
  - 413：Payload too large: the body is over `TA_MAX_BODY_BYTES` (code `PAYLOAD_TOO_LARGE`; nothing written). The body is refused whole, never written truncated
  - 422：Refused by the route generator container (ADR-203 §4): code `GENERATOR_FINDINGS` — the conf.d tree with this write applied does not pass `generate-routes --validate --strict`; findings\[] lists the generator's findings, the ones naming this write's file or tenant first (related: true), `pre_existing` set when `findings_compared_with_base` is true (the tree before the write was judged too); a finding unrelated to this write is shown only to a caller with write permission on all tenants (others get `unrelated_findings_withheld`). Or code `GENERATOR_REJECTED` with reason `key_verdict_memory` / `key_verdict_error` / `key_verdict_platform_file` (the shared key verdict did not complete, ADR-205 §5) / memory / incomplete / `too_large` (the files the write produces are too large to judge in one request) / `invalid_request`: the generator gave no verdict; or normalized: git attributes (.gitattributes eol, text or a filter) would commit other bytes than the ones the generator judged. Nothing written
  - 429：Too many requests: code `GENERATOR_BUSY` — the route generator container gave no verdict this time, retry (Retry-After): reason busy, deadline, `git_read`, mismatch (what it judged is still not what would be written after one re-judgement) or `no_time` (too little of the request's time left to judge); or `key_verdict_no_time` / `key_verdict_deadline`: the generator passed the write but its shared key verdict ran out of time (ADR-205 §5). Nothing written. Also code `RATE_LIMITED` (per-caller rate limit)
  - 500：Internal error: code `INTERNAL_ERROR`, among others when the commit or the file write fails (a fault of the server, not of the body; the detail is in the server log under `request_id`); or code `TENANT_STORE_FAULT`: tenant-api's own copy of conf.d holds an entry the server cannot read and git cannot hold — a FIFO, socket or device named like a config file, a file whose read fails, a sub-directory that cannot be listed, a failed stat that is not an unresolvable link — other than the written tenant file; it is fixed on the server or its volume (or by resetting the copy from git), not by a write; wins over `TENANT_TREE_UNREADABLE`; nothing written; entry names disclosed as for `TENANT_TREE_UNREADABLE`
  - 503：Service unavailable: the write plane is busy (`WRITE_OVERLOADED`), the forge is degraded (`FORGE_UNAVAILABLE`) or the config worktree is not on the base branch (`TREE_NOT_ON_BASE`). Also, for every write that changes a conf.d file (ADR-203 §5): code `VALIDATOR_UNAVAILABLE` when the route generator container cannot judge (reason unreachable, `bad_response`, `tool_fault`, `generator_too_old`, `internal_error`), or `POLICY_UNAVAILABLE` when its deployment policy file is unusable (reason `policy_unusable`, or `policy_unreadable` for tenant-api's own copy); Retry-After; nothing written. In PR/MR write-back mode, code `GIT_PUSH_FAILED` when pushing the feature branch to the config repository failed, a timeout included: no PR/MR opened, Retry-After (the branch may be left on origin without a PR/MR). Also code `UPSTREAM_ERROR` when the write was stopped before anything of it was committed: the request was cancelled or reached its deadline, or a git command hit its own deadline (`TENANT_API_GIT_TIMEOUT`) and the server read the branch back unmoved; nothing written, safe to retry. And code `WRITE_OUTCOME_UNKNOWN` when updating the branch failed and the server could not read the branch back: unlike the cases above it may already be committed, so refresh to see whether it was before retrying

#### `POST /api/v1/tenants/{id}/validate`

Dry-run validation of a tenant YAML without writing to disk. When conf.d holds an entry that cannot be read other than the tenant's file, the answer is valid: false with the text PUT /api/v1/tenants/{id} returns in its 409 `TENANT_TREE_UNREADABLE` (a symlink that cannot be resolved) or its 500 `TENANT_STORE_FAULT` (an entry of tenant-api's copy the server cannot read); when the tenant's own file cannot be read, with PUT's 409 `TENANT_CONFIG_NOT_LOADABLE` text. The body is judged by PUT's own refusal sequence, in PUT's order: the write scope on {id} as the file holds it and as the body proposes it, a masked-credential placeholder, the body's own shape (it must declare tenants.{id} alone, API-shaped), the tenant file's resolution, a git-managed tenant (valid: false with PUT's 409 `TENANT_GIT_MANAGED` text and code: `TENANT_GIT_MANAGED`), the tenant file, or an entry at the conf.d root whose name starts with _, differing from HEAD in this server's copy (valid: false with PUT's 409 `TENANT_FILE_DIRTY` text and code: `TENANT_FILE_DIRTY`), a tenant another conf.d file also declares, validation. A refusal is valid: false with the text PUT refuses with (a validation error listed bare, one per warning). In PR write mode PUT runs the steps from the tenant file's resolution on the latest base branch, which this server's copy may lag: they are not run here, only the body-only pre-flight — so a reserved key's value (`_silent_mode`), which validation judges against the file the write replaces, is not judged here in PR mode. In direct mode a body that passes those steps is then judged as PUT judges it: the route generator and the shared key verdict. Their refusal is valid: false with PUT's text (its 400 key-verdict lines, its 422 findings as the caller may see them, a `GENERATOR_REJECTED` that is a verdict on the write: `too_large`, `invalid_request`, normalized, `key_verdict_platform_file`). judged is false when that judgement gave no verdict on the body, with `not_judged` saying why: refused (an earlier step refused the body), `pr_mode`, unchanged (the body changes nothing), `preview_busy` (another preview is being judged; retry), `no_validator`, canceled, error, or the generator's reason — what PUT would answer 429 (retry) or 503 with, or the container's own failure (memory, incomplete, `key_verdict_memory`, `key_verdict_error`). Then valid reflects only the earlier steps. This route needs read permission only, but the verdict is the write's: a caller who may read the tenant and not write it gets valid: false with the write gate's text, as its PUT is refused (before, such a caller got a verdict on the body alone). POST /api/v1/tenants/{id}/diff shows that caller a masked preview instead. The request is read as PUT reads it: X-DA-Base-Hash is judged as PUT judges it — a stale one, or none where the tenant's file exists, is valid: false with PUT's 409 text and code: CONFLICT; two lines or a malformed value is PUT's 400. In PR write mode it is one of the steps not run here.

- 權限：read on the tenant
- `X-DA-Base-Hash`（header）：The precondition PUT would judge: a stale one, or none where the tenant's file exists, is valid: false with code CONFLICT; 400 when malformed or given on two lines. Not judged in PR mode (`not_judged`: `pr_mode`)
- 狀態碼：200、400、413

#### `GET /api/v1/tenants/{id}/effective`

Returns the tenant config after merging the `_defaults.yaml` chain from L0 (conf.d root) down to the tenant's own file, with the root platform files' per-tenant `tenants:` entries applied between the chain and the tenant file (the tenant file wins key by key); `platform_overlay` names the files and keys that layer supplied and is omitted when it supplied none. A tenant's `_profile` is expanded as /metrics expands it: the profile (from the root platform files' profiles: blocks) fills in keys neither the tenant file nor the platform entries set; `profile_overlay` names the profile, the files and the keys it supplied and is omitted when it supplied none. Includes two SHA-256 hashes (truncated to 16 hex chars): `source_hash` for raw file content and `merged_hash` for the canonical-JSON of the merged dict. Parity target: scripts/tools/dx/`describe_tenant.py`. `effective_config` keeps every value as written (a threshold YAML would type as another number than its text, e.g. 017, 0x1F, .nan or true, is shown as that text); `not_served` names each key whose shown value /metrics does not serve, with the exporter's own reason and the file of the value shown. The reasons are a closed set, each defined in docs/cli-reference.md under `da-guard effective` (one list, held against pkg/config's NotServed\* constants by a test). Three entries are not keys of `effective_config`: `spelling_duplicate`, keyed by the losing spelling as written while `effective_config` holds the spelling the decode keeps; a `_` key (not a routing key) a subtree `_defaults.yaml` writes non-null and `effective_config` does not show; the subtree value is never applied — `value_rejected`, or unregistered when the registry does not list it, with file the subtree file (docs/design/conf-d-inheritance.md §4's table); and `profile_not_filled`, a key the tenant's profile writes that the root declares without a platform value, so no layer applies it, with file the profile file. Dimensional keys are one threshold whatever their label order or quoting: every key here is spelled as the layer that supplied its value wrote it, except `profile_not_filled`, keyed by the canonical name (the one the exporter's WARN at load names). `chain_parse_failed` lists the `defaults_chain` files with a syntax error the exporter does not read; they are read as empty and the tenant is still answered (200). Both are omitted when empty. A caller who may read the tenant but not write it gets every receiver credential in `effective_config` (webhook / chat URLs, PagerDuty keys, passwords, tokens — at any depth) replaced by "&lt;masked: write permission required>", with masked: true and `source_hash` and `merged_hash` empty (either would let a guess of a credential be checked offline). `source_hash` is the hash of the whole tenant file: it is shown only for an API-managed tenant (its file is API-shaped, as GET /tenants/{id} reports with `managed_by`: api). For a git-managed tenant it is empty with `source_hash_withheld`: true, for every caller (every write to it is refused; change it in git). A 500 `CONFIG_DECODE_ERROR` about a file that declares a tenant the caller may not read, or whose tenants cannot be listed with certainty while the caller lacks read permission on all tenants, carries a fixed text instead of the decoder's message (which quotes the value).

- 權限：read on the tenant
- 狀態碼：200、400、404、409、500
  - 409：Conflict: code `TENANT_FILE_AMBIGUOUS` when the tenant's own top-level spellings (&lt;id>.yaml and &lt;id>.yml) both exist, or `TENANT_DECLARED_ELSEWHERE` when it is declared by more than one conf.d file otherwise

#### `GET /api/v1/tenants/{id}/metrics`

Lists the metric names that have at least one series carrying {tenant="&lt;id>"} in the last 24h, optionally filtered by a name prefix. Backs the portal recipe- authoring UX (ADR-105 §3). Stateless proxy over Prometheus; the result can only contain the tenant's own metrics.

- 權限：read on the tenant
- `q`（query）：Metric-name prefix filter; absent lists every metric name.
- 狀態碼：200、400、502、503
  - 400：The tenant id is not a tenant (the same check as GET /tenants/{id}), or q is not a metric-name prefix

#### `GET /api/v1/tenants/{id}/versions`

Read-only (ADR-102). Reports the version thresholds the exporter serves for the tenant (declared), the versions its pods run (observed), declared versions no pod runs (orphaned) and running versions without a threshold of their own (missing), plus `version_data`: whether the version data exists at all. declared is read from Prometheus (the `user_threshold` rows threshold-exporter actually serves), not from the conf.d files on disk: a key the exporter does not serve is not in effect and is not listed (GET /tenants/{id}/effective's `not_served` says why). `version_data` is one of: present (some pod carries a version label), `no_pods` (no pod series for the tenant), `pod_labels_absent` (pods run, kube-state-metrics sends no pod labels: its --metric-labels-allowlist is off), `pods_unversioned` (pod labels arrive, no pod carries app.kubernetes.io/version), `prometheus_unavailable` (a query failed; every list is empty and means nothing). orphaned and missing are judged only when `version_data` is present. A Prometheus failure answers 200 with `version_data` `prometheus_unavailable`, not 502; no --federation-prometheus-url answers 503. Only booleans and label values are returned, never samples.

- 權限：read on the tenant
- 狀態碼：200、400、503
  - 400：The tenant id is not a tenant (the same check as GET /tenants/{id})

#### `POST /api/v1/tenants/{id}/recipe-preview`

Answers whether one ADR-105 recipe would fire for a scenario value, through the platform's own compiler and promtool, in the recipe-preview container of tenant-api's pod. Needs read permission on the tenant. 429 `PREVIEW_BUSY` (reason busy, deadline or `no_time`) and 503 `PREVIEW_UNAVAILABLE` carry Retry-After; 503 `PREVIEW_NOT_CONFIGURED` means the deployment has no recipe-preview container.

- 權限：read on the tenant
- 狀態碼：200、400、401、403、413、429、503

#### `PUT /api/v1/tenants/{id}/custom-alerts`

Merges the supplied recipe array into the tenant's `_custom_alerts` (comment-preserving AST edit), validates (S5 Go validator), and commits. In PR write-back mode it opens a PR/MR instead, as PUT /api/v1/tenants/{id}: status `pending_review` with `pr_url`, X-DA-Base-Hash compared with the file on the latest base branch, 409 `PENDING_PR_EXISTS` while the tenant has a PR/MR open. Optimistic concurrency via the required X-DA-Base-Hash header (409 on drift). Empty array deletes the key. 409 `TENANT_CONFIG_NOT_LOADABLE` `config_error` `not_round_trippable` when re-encoding the tenant file would change content other than `_custom_alerts` (the message names the first difference inside the tenant's own block; nothing written). 409 `TENANT_CONFIG_NOT_LOADABLE` (with `tenant_id`, `config_error`) when the tenant's file cannot be loaded as a tenant config (`malformed_yaml` | `invalid_config`, as on GET): repair the tenant file itself first. A whole-file PUT /api/v1/tenants/{id} replaces it (an API-shaped file only: one that is not YAML, or is shared with other tenants, is git-managed and repaired in git); when parse-tree refuses the file (its kind is in `parse_tree_kind`) or that PUT's end-of-life check cannot read it, the PUT needs write permission on all tenants, and any other caller asks one who has it or repairs the file in git. Also 409 `TENANT_CONFIG_NOT_LOADABLE` with `config_error` `not_regular_file` when the tenant's conf.d file is not a regular file: nothing is read or written, and the whole-file PUT refuses it too, so replace it with a regular file in git. 409 `TENANT_TREE_UNREADABLE` as on PUT /api/v1/tenants/{id} when conf.d holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) other than the tenant's file, 500 `TENANT_STORE_FAULT` when tenant-api's copy holds an entry the server cannot read (nothing written); 409 `TENANT_CONFIG_NOT_LOADABLE` `config_error` unreadable when the tenant's own file cannot be read. 409 `TENANT_GIT_MANAGED` when the tenant is git-managed: its conf.d file is not API-shaped (shared with other tenants, a name that is not the declared id, several documents, YAML indirection where tenants are declared, or not YAML), so GET shows no `custom_alerts` or `source_hash` and no edit can be based on them; judged before the X-DA-Base-Hash check; nothing written. For an API-managed tenant the file holds that tenant alone, so X-DA-Base-Hash (the whole file's `source_hash`) covers exactly its content. A 409 CONFLICT carries `current_source_hash` only when the current file is API-shaped.

- 權限：write on the tenant
- `X-DA-Base-Hash`（header，必填）：Optimistic concurrency: the `source_hash` GET /tenants/{id} returned. 409 if the file changed since; 400 when absent, malformed or given on two lines
- 狀態碼：200、400、403、404、409、413、422、429、500、503
  - 403：Forbidden: insufficient permissions (code FORBIDDEN). The write scope is judged again under the writer lock on the tree the write lands on — the serving tree in direct mode, the latest base branch in PR write-back mode (with `tenant_id`) — before X-DA-Base-Hash; nothing written. In PR write-back mode also code `FORGE_FORBIDDEN` when the forge refuses tenant-api's own configured token the write scope to open the PR/MR — an operator must fix the token
  - 404：Not found: no tenant file, or the tenant file is a symlink that cannot be resolved (dangling, looping — a self-loop included — or through a non-directory): it has no content to merge recipes into, so there is no tenant here (a whole-file PUT /api/v1/tenants/{id} replaces such a link)
  - 409：Conflict: the tenant is git-managed (`TENANT_GIT_MANAGED`), X-DA-Base-Hash drift (CONFLICT; judged on the latest base branch in PR write-back mode), the tenant already has a PR/MR open or being opened (`PENDING_PR_EXISTS`, PR write-back mode, with `existing_pr_url` and `pr_number`), both &lt;id>.yaml and &lt;id>.yml exist (`TENANT_FILE_AMBIGUOUS`), the tenant file cannot be loaded or is not a regular file (`TENANT_CONFIG_NOT_LOADABLE`), the tenant is declared by another conf.d file (`TENANT_DECLARED_ELSEWHERE`), or code `TENANT_TREE_UNREADABLE` when conf.d holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) other than the file this write replaces (ADR-203 §4: the tree after the write is judged; repair it in git; nothing written; `unreadable_count` always, the entries' names and reasons in the text and in unreadable only for a caller with write permission on all tenants). The tenant's own file being unreadable in any other way (a failed read, a FIFO) is `TENANT_CONFIG_NOT_LOADABLE` (`config_error` unreadable or `not_regular_file`) for every caller: it is never replaced; or code `TENANT_FILE_DIRTY` (direct mode) when the tenant's conf.d file, or an entry at the conf.d root whose name starts with _ (the root platform files the write's key checks read), in tenant-api's copy differs from the commit the write lands on (modified, staged, deleted, untracked or marked skip-worktree / assume-unchanged outside tenant-api, or a link or the target on a symlinked tenant file's way inside the repository changed; a target outside the repository, in a nested repository or a submodule is not judged): fixed text, no path; nothing written; commit or discard the change in the repository, then retry
  - 422：Refused by the route generator container (ADR-203 §4): code `GENERATOR_FINDINGS` — the conf.d tree with this write applied does not pass `generate-routes --validate --strict`; findings\[] lists the generator's findings, the ones naming this write's file or tenant first (related: true), `pre_existing` set when `findings_compared_with_base` is true (the tree before the write was judged too); a finding unrelated to this write is shown only to a caller with write permission on all tenants (others get `unrelated_findings_withheld`). Or code `GENERATOR_REJECTED` with reason `key_verdict_memory` / `key_verdict_error` / `key_verdict_platform_file` (the shared key verdict did not complete, ADR-205 §5) / memory / incomplete / `too_large` (the files the write produces are too large to judge in one request) / `invalid_request`: the generator gave no verdict; or normalized: git attributes (.gitattributes eol, text or a filter) would commit other bytes than the ones the generator judged. Nothing written
  - 429：Too many requests: code `GENERATOR_BUSY` — the route generator container gave no verdict this time, retry (Retry-After): reason busy, deadline, `git_read`, mismatch (what it judged is still not what would be written after one re-judgement) or `no_time` (too little of the request's time left to judge); or `key_verdict_no_time` / `key_verdict_deadline`: the generator passed the write but its shared key verdict ran out of time (ADR-205 §5). Nothing written. Also code `RATE_LIMITED` (per-caller rate limit)
  - 500：Internal error: code `INTERNAL_ERROR`, among others when the commit or the file write fails (a fault of the server, not of the body; the detail is in the server log under `request_id`); or code `TENANT_STORE_FAULT`: tenant-api's own copy of conf.d holds an entry the server cannot read and git cannot hold — a FIFO, socket or device named like a config file, a file whose read fails, a sub-directory that cannot be listed, a failed stat that is not an unresolvable link — other than the written tenant file; it is fixed on the server or its volume (or by resetting the copy from git), not by a write; wins over `TENANT_TREE_UNREADABLE`; nothing written; entry names disclosed as for `TENANT_TREE_UNREADABLE`
  - 503：Service unavailable: the write plane is busy (`WRITE_OVERLOADED`), the forge is degraded (`FORGE_UNAVAILABLE`) or the config worktree is not on the base branch (`TREE_NOT_ON_BASE`). Also, for every write that changes a conf.d file (ADR-203 §5): code `VALIDATOR_UNAVAILABLE` when the route generator container cannot judge (reason unreachable, `bad_response`, `tool_fault`, `generator_too_old`, `internal_error`), or `POLICY_UNAVAILABLE` when its deployment policy file is unusable (reason `policy_unusable`, or `policy_unreadable` for tenant-api's own copy); Retry-After; nothing written. In PR/MR write-back mode, code `GIT_PUSH_FAILED` when pushing the feature branch to the config repository failed, a timeout included: no PR/MR opened, Retry-After (the branch may be left on origin without a PR/MR). Also code `UPSTREAM_ERROR` when the write was stopped before anything of it was committed: the request was cancelled or reached its deadline, or a git command hit its own deadline (`TENANT_API_GIT_TIMEOUT`) and the server read the branch back unmoved; nothing written, safe to retry. And code `WRITE_OUTCOME_UNKNOWN` when updating the branch failed and the server could not read the branch back: unlike the cases above it may already be committed, so refresh to see whether it was before retrying

#### `GET /api/v1/tenants/{id}/routing`

The tenant's own `_routing_profile` and `_routing` as its conf.d file writes them, and what the route generator merges them into (effective: final, what the tenant inherits when it writes nothing, and the routing profiles it can reference). No credential is ever in the answer, not even for a caller who may write: one written out in the file is replaced by a marker a PUT sends back to keep it. A routing takes effect only once Alertmanager's configuration is generated again and loaded; this answer does not say whether that has happened.

- 權限：read on the tenant
- 狀態碼：200、400、403、404、409、422、429、500、503
  - 409：Conflict: as GET /api/v1/tenants/{id}; also code `TENANT_CONFIG_NOT_LOADABLE` when the tenant's file cannot be loaded as a tenant config
  - 422：Code `GENERATOR_REJECTED`: the route generator container could not read the tree within its limits
  - 429：Too many requests: code `GENERATOR_BUSY`, the route generator container gave no answer this time, retry; or `RATE_LIMITED`
  - 503：Code `VALIDATOR_UNAVAILABLE` or `POLICY_UNAVAILABLE`: the route generator container cannot answer; Retry-After

#### `PUT /api/v1/tenants/{id}/routing`

Replaces the tenant's `_routing_profile` and `_routing` in its conf.d file (comment-preserving), and commits. Whether the routing is acceptable is the route generator's verdict (422 `GENERATOR_FINDINGS`), never judged here. In PR write-back mode it opens a PR/MR instead, as PUT /api/v1/tenants/{id}: status `pending_review` with `pr_url`. X-DA-Base-Hash is the `source_hash` GET /api/v1/tenants/{id}/routing returned (409 on drift). Success means the file was written, not that alerts are routed by it: Alertmanager's configuration has to be generated again and loaded first.

- 權限：write on the tenant
- `X-DA-Base-Hash`（header，必填）：Optimistic concurrency: the `source_hash` GET /tenants/{id}/routing returned. 409 if the file changed since; 400 when absent, malformed or given on two lines
- 狀態碼：200、400、403、404、409、413、422、429、500、503
  - 400：Bad request: the body is not the JSON described, or a kept marker names a stored value that is not there any more (code `INVALID_BODY`, violations naming the field)
  - 403：Forbidden: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written
  - 404：Not found: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written
  - 409：Conflict: X-DA-Base-Hash drift (CONFLICT, `current_source_hash`), the tenant is git-managed (`TENANT_GIT_MANAGED`), a PR/MR is open (`PENDING_PR_EXISTS`); answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written
  - 422：Refused by the route generator container: code `GENERATOR_FINDINGS`, findings\[] saying what in the routing is refused and why (receiver, domain policy, profile, credential), or `GENERATOR_REJECTED`; answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written
  - 429：Too many requests: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written
  - 500：Internal error: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written
  - 503：Service unavailable: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written

#### `POST /api/v1/tenants/batch`

Apply patch operations to multiple tenants in one call. All or nothing, in one commit: every operation is checked (tenant id, write permission, then merged and validated under the write lock on the tree the earlier operations leave; the route generator container then judges the tree with the whole batch applied), and only when every one passes are the changed files committed together — one commit in direct mode, a PR/MR with one commit in PR write-back mode. When any operation is refused, nothing is written: 422 with status rejected, the refused operations with status error (message, code) and every other operation with status `not_applied`. With ?async=true (direct mode) the same verdict is reached when the task runs; a rejected batch ends the task as failed, with the same per-operation results. The batch is applied and judged in a separate staging git worktree; the branch is advanced first, then the served config files, so readers never see content that was not committed (while the files are updated they may see some of the batch's files new and others old, all committed). An operation may also remove keys with unset (any threshold key, "`_routing`" and the retired reserved keys): unset \["`mysql_replication_lag`"] returns that threshold to the value the tenant inherits; unset \["`_routing`"] turns routing back on for a tenant a disabling `_routing` turned off; unset \["`_routing_receiver_type`"] removes the flat key tenant-api used to write, which nothing renders and which, while on disk, makes every other write to the tenant fail key validation. A patch may not write a `_routing`-prefixed key other than `_routing` and `_routing_profile` (400 `INVALID_BODY`). maintenance / silent start a mode with an end, end it, or remove one that has expired (action start | end | `clear_expired`), whatever form the tenant's file writes it in; the weekly recurring windows of a maintenance setting stay. Judged per operation when it is written, and refused there with code `BAD_REQUEST`: a start whose expires is past or more than 30 days away, on a mode that is already on with no end, or — maintenance — when the platform's `_defaults.yaml` declares no maintenance state filter. When the tenant would inherit a setting that turns the mode on, end writes "disable" instead of removing the line, and a NOTICE among the warnings says so; so does one when a recurring window keeps maintenance on. Patch keys are judged up front against the reserved-key registry (400 `INVALID_BODY`): a key whose value is a mapping or a list (`_metadata`, `_custom_alerts`, `_expected_exporters`: write it with PUT /api/v1/tenants/{id}). Whether any reader reads a key (a _ key the registry does not list, e.g. `_timeout_ms`; a `_routing` key the generator does not read) is the shared key verdict's: the operation of that tenant is refused with code `BAD_REQUEST` and the batch rejected (422; ADR-205 §5). A reserved key's value is judged per operation by the write's own validation, with the exporter's reader: an operation setting `_silent_mode` to a value the exporter ignores (e.g. purple) is refused with code `BAD_REQUEST` and rejects the batch (422; async: the task fails); a value the tenant file already holds that the operation leaves as it is does not block it and comes back as a NOTICE naming the tenant: in direct mode in that operation's warnings, in PR write-back mode in the batch-level warnings (the operations' results are fixed as included before the write runs). Direct mode: an operation whose tenant config file cannot be loaded as a tenant config (`config_error` `malformed_yaml` | `invalid_config`) is refused with code `TENANT_CONFIG_NOT_LOADABLE` (and rejects the batch); repair the tenant file itself first. Also `config_error` `not_round_trippable`: re-encoding the tenant file would change content the update does not edit (the message names the first difference inside the tenant's own block); rewrite the file with a whole-file PUT.

- 權限：read on some tenant; write on every tenant named
- `async`（query）：Run asynchronously: answer 202 with a task to poll (ignored in PR write-back mode, which runs synchronously).
- 狀態碼：200、202、400、403、409、413、422、429、500、503
  - 403：PR write-back mode, code `FORGE_FORBIDDEN`: tenant-api's own forge token lacks write scope to open the PR/MR — an operator must fix the token. (An operation refused by the write scope or the label gate, on the local copy or under the writer lock on the tree the batch lands on, rejects the batch with a 422 instead.)
  - 409：Direct mode, code CONFLICT, with committed: false — the repository changed outside tenant-api while the batch ran; nothing was written, refresh and retry. Code `BATCH_COMMITTED`, with committed: true and commit — the batch WAS committed (that commit) but the write did not finish cleanly on the server; refresh before changing anything.
  - 422：Batch rejected (status rejected): at least one operation was refused — by the checks on this server's copy, or by the same checks judged again under the writer lock on the tree the batch lands on (direct mode: the serving tree; PR write-back mode: the latest base branch the PR/MR would be cut from) — so nothing was written and no PR/MR was opened. results lists every operation in request order: status error (message, code: e.g. FORBIDDEN, `TENANT_DECLARED_ELSEWHERE`, `TENANT_FILE_DIRTY` (direct mode, the operation's tenant file, or an entry at the conf.d root whose name starts with _, differs from HEAD in tenant-api's copy), `TENANT_CONFIG_NOT_LOADABLE`, `TENANT_TREE_UNREADABLE`, `CONFIG_DECODE_ERROR`, `PENDING_PR_EXISTS` (PR write-back mode: the tenant already has a pending PR/MR, or one is being created; the message names it when the caller may see it), `BAD_REQUEST` (the operation fails validation, e.g. a `_silent_mode` value the exporter ignores), `INTERNAL_ERROR`) for the refused ones, `not_applied` for the rest. `TENANT_TREE_UNREADABLE`: the tree after the batch holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) that no operation replaces; every operation not refused for another reason carries it; an operation whose own tenant file cannot be read (and is not an unresolvable symlink (dangling, looping, or with a non-directory in its path)) is `TENANT_CONFIG_NOT_LOADABLE`, and the message names the entries only for a caller with write permission on all tenants (otherwise their number); an async task's stored results never name them. Also when the route generator container refuses the batch as a whole (ADR-203 §4: the tree with the whole batch applied is judged once): every result is status error with code `GENERATOR_FINDINGS` (its message names the findings about that result's tenant) and findings\[] / `findings_compared_with_base` / `unrelated_findings_withheld` carry the findings as for PUT /tenants/{id}; or code `GENERATOR_REJECTED` (`key_verdict_memory`, `key_verdict_error`, `key_verdict_platform_file` (the shared key verdict did not complete, ADR-205 §5), memory, incomplete, `too_large`: the files the batch produces are too large to judge in one request — split the batch, `invalid_request`, normalized: git attributes would commit other bytes than the ones judged). An async batch's task carries the same per-op results.
  - 429：Too many requests: code `GENERATOR_BUSY` — the route generator container gave no verdict this time, retry (Retry-After): reason busy, deadline, `git_read`, mismatch (what it judged is still not what would be written after one re-judgement) or `no_time` (too little of the request's time left to judge); or `key_verdict_no_time` / `key_verdict_deadline`: the generator passed the write but its shared key verdict ran out of time (ADR-205 §5). Nothing written. Also code `RATE_LIMITED` (per-caller rate limit)
  - 500：Internal error; or code `TENANT_STORE_FAULT`: tenant-api's own copy of conf.d holds an entry the server cannot read and git cannot hold (a FIFO, socket or device named like a config file, a failed read, an unlistable directory); the batch fails whole, nothing written — it is fixed on the server or its volume, not by changing operations. Entry names as for the 422; an async task's stored results never name them
  - 503：Service unavailable: the write plane is busy (`WRITE_OVERLOADED`; with ?async=true also when the async task queue is full), the forge is degraded (`FORGE_UNAVAILABLE`) or the config worktree was on a PR branch (`TREE_NOT_ON_BASE`). Also, for every write that changes a conf.d file (ADR-203 §5): code `VALIDATOR_UNAVAILABLE` when the route generator container cannot judge (reason unreachable, `bad_response`, `tool_fault`, `generator_too_old`, `internal_error`), or `POLICY_UNAVAILABLE` when its deployment policy file is unusable (reason `policy_unusable`, or `policy_unreadable` for tenant-api's own copy); Retry-After; nothing written. In PR/MR write-back mode, code `GIT_PUSH_FAILED` when pushing the batch branch to the config repository failed, a timeout included: the whole batch fails, no PR/MR opened, Retry-After (the branch may be left on origin without a PR/MR). Also code `UPSTREAM_ERROR` when a synchronous batch was stopped before anything of it was committed: the request was cancelled or reached its deadline, or a git command hit its own deadline (`TENANT_API_GIT_TIMEOUT`) and the server read the branch back unmoved; nothing written, safe to retry. And code `WRITE_OUTCOME_UNKNOWN` when updating the branch failed and the server could not read the branch back: unlike the cases above the batch may already be committed, so refresh to see whether it was before retrying (an async task says the same in its error)

### 群組

#### `GET /api/v1/groups`

Returns tenant groups visible to the authenticated user, filtered by RBAC.

- 權限：read on some tenant
- 狀態碼：200

#### `GET /api/v1/groups/{id}`

Returns a tenant group by ID, with only the members the caller can read. `source_hash` is the base hash to send as X-DA-Base-Hash on PUT or DELETE; it covers label, description and filters, not members.

- 權限：read on some tenant
- 狀態碼：200、400、404

#### `PUT /api/v1/groups/{id}`

Creates the group (members required) or edits an existing one's label, description and filters, keeping its members (members are refused on an existing group; change them one at a time with PUT / DELETE /api/v1/groups/{id}/members/{tenant}).

- 權限：write on some tenant; creating: write on every member; editing: write on one member
- `X-DA-Base-Hash`（header）：Optimistic concurrency: the `source_hash` GET /api/v1/groups/{id} returned. 409 CONFLICT if the group's label, description or filters changed since, or it no longer exists; absent: no check; 400 when malformed or given on two lines
- 狀態碼：200、400、403、409、413、500、503、507
  - 400：Invalid id or body; or a malformed X-DA-Base-Hash. `INVALID_BODY` on members: creating a group needs at least one member, each a writable tenant id, none twice; an existing group's PUT carries no members
  - 403：Create: the caller may not write a member the request names. Edit: the caller may write none of the group's members
  - 409：Code `GROUP_ID_UNAVAILABLE`: the id is held by a group the caller cannot see — choose another id; do not retry. The body is the same whatever that group holds; it discloses only that the id is taken. Code CONFLICT with the refresh advice when X-DA-Base-Hash no longer matches the group: `current_source_hash` is the group's hash now, left out when the group no longer exists; nothing written — GET the group and retry on it. Otherwise a state write lost a race (CONFLICT; retry)

#### `DELETE /api/v1/groups/{id}`

Deletes the group; its member tenants are not changed. Requires write permission on every member.

- 權限：write on some tenant; write on every member
- `X-DA-Base-Hash`（header）：Optimistic concurrency: the `source_hash` GET /api/v1/groups/{id} returned. 409 CONFLICT if the group changed since; absent: no check; 400 when malformed or given on two lines
- 狀態碼：200、400、403、404、409、500、503、507
  - 409：Code CONFLICT with the refresh advice when X-DA-Base-Hash no longer matches the group (`current_source_hash` is its hash now; nothing deleted). Otherwise a state write lost a race (CONFLICT; retry)

#### `POST /api/v1/groups/{id}/batch`

Apply a patch to all tenants in a group, through the same pipeline as POST /api/v1/tenants/batch (one operation per member): patch keys are checked against the reserved-key registry (400: a mapping / list key such as `_metadata`; a key no reader reads is refused by the shared key verdict as that member, 422), a reserved value such as `_silent_mode` is judged per member by the write's validation (refused as that member, 422), and each member is checked for write permission; the route generator container judges the tree with every member's change applied. unset removes keys from every member (any threshold key, "`_routing`" and the retired reserved keys): unset \["`mysql_replication_lag`"] returns that threshold to the value the tenant inherits; unset \["`_routing`"] turns routing back on for members a disabling `_routing` turned off; unset \["`_routing_receiver_type`"] removes the flat key tenant-api used to write. A patch may not write a `_routing`-prefixed key other than `_routing` and `_routing_profile` (400). maintenance / silent start or end a mode on every member, as on POST /api/v1/tenants/batch. All or nothing, in one commit, as POST /api/v1/tenants/batch: when any member is refused nothing is written (422, status rejected, the refused members with status error, the others `not_applied`); otherwise every changed member file is in one commit (direct mode) or one PR/MR with one commit (PR write-back mode). A rejected async run ends the task as failed with the same results. Results and summary list only the members the caller may read; a refusal of a member the caller cannot read still rejects the batch. PR write-back mode: the whole group becomes one PR/MR (status `pending_review`, `pr_url`, `pr_number`); nothing is committed to the base branch. A member that does not exist (no tenant section on the base the write merges into, e.g. offboarded while still listed in the group) is not created: its result has status skipped and message "tenant does not exist", nothing is written for it, it does not reject the batch, and the summary counts it apart ("1 succeeded, 1 skipped"). PR write-back mode ignores ?async=true and answers 200 synchronously, as POST /api/v1/tenants/batch does. Direct mode: a member whose config file cannot be loaded as a tenant config (`config_error` `malformed_yaml` | `invalid_config`) is refused with code `TENANT_CONFIG_NOT_LOADABLE` (and rejects the batch); repair the tenant file itself first. Also `config_error` `not_round_trippable`: re-encoding the tenant file would change content the update does not edit (the message names the first difference inside the tenant's own block); rewrite the file with a whole-file PUT.

- 權限：read on some tenant; write on every member
- `async`（query）：Run asynchronously: answer 202 with a task to poll (ignored in PR write-back mode, which runs synchronously).
- 狀態碼：200、202、400、403、404、409、413、422、429、500、503
  - 403：PR write-back mode, code `FORGE_FORBIDDEN`: tenant-api's own forge token lacks write scope to open the PR/MR — an operator must fix the token. (A member refused by the write scope or the label gate, on the local copy or under the writer lock on the tree the batch lands on, rejects the batch with a 422 instead.)
  - 409：Direct mode, code CONFLICT, with committed: false — the repository changed outside tenant-api while the batch ran; nothing was written, refresh and retry. Code `BATCH_COMMITTED`, with committed: true and commit — the batch WAS committed (that commit) but the write did not finish cleanly on the server; refresh before changing anything.
  - 422：Batch rejected (status rejected): at least one member was refused — by the checks on this server's copy, or by the same checks judged again under the writer lock on the tree the batch lands on (direct mode: the serving tree; PR write-back mode: the latest base branch) — so nothing was written and no PR/MR was opened. results lists the members the caller may read: status error (message, code) for the refused ones, `not_applied` for the rest; the messages name no member index. Codes `TENANT_TREE_UNREADABLE` and `TENANT_CONFIG_NOT_LOADABLE` as on POST /api/v1/tenants/batch, and `PENDING_PR_EXISTS` (PR write-back mode). Also when the route generator container refuses the batch as a whole (ADR-203 §4: the tree with the whole batch applied is judged once): every result is status error with code `GENERATOR_FINDINGS` (its message names the findings about that result's tenant) and findings\[] / `findings_compared_with_base` / `unrelated_findings_withheld` carry the findings as for PUT /tenants/{id}; or code `GENERATOR_REJECTED` (`key_verdict_memory`, `key_verdict_error`, `key_verdict_platform_file` (the shared key verdict did not complete, ADR-205 §5), memory, incomplete, `too_large`: the files the batch produces are too large to judge in one request — split the batch, `invalid_request`, normalized: git attributes would commit other bytes than the ones judged). An async batch's task carries the same per-op results.
  - 429：Too many requests: code `GENERATOR_BUSY` — the route generator container gave no verdict this time, retry (Retry-After): reason busy, deadline, `git_read`, mismatch (what it judged is still not what would be written after one re-judgement) or `no_time` (too little of the request's time left to judge); or `key_verdict_no_time` / `key_verdict_deadline`: the generator passed the write but its shared key verdict ran out of time (ADR-205 §5). Nothing written. Also code `RATE_LIMITED` (per-caller rate limit)
  - 500：Internal error; or code `TENANT_STORE_FAULT`: tenant-api's own copy of conf.d holds an entry the server cannot read and git cannot hold (a FIFO, socket or device named like a config file, a failed read, an unlistable directory); the batch fails whole, nothing written — it is fixed on the server or its volume, not by changing operations. Entry names as for the 422; an async task's stored results never name them
  - 503：Service unavailable: the write plane is busy (`WRITE_OVERLOADED`; with ?async=true also when the async task queue is full) or the forge is degraded (`FORGE_UNAVAILABLE`). Also, for every write that changes a conf.d file (ADR-203 §5): code `VALIDATOR_UNAVAILABLE` when the route generator container cannot judge (reason unreachable, `bad_response`, `tool_fault`, `generator_too_old`, `internal_error`), or `POLICY_UNAVAILABLE` when its deployment policy file is unusable (reason `policy_unusable`, or `policy_unreadable` for tenant-api's own copy); Retry-After; nothing written. In PR/MR write-back mode, code `GIT_PUSH_FAILED` when pushing the batch branch to the config repository failed, a timeout included: the whole batch fails, no PR/MR opened, Retry-After (the branch may be left on origin without a PR/MR). Also code `UPSTREAM_ERROR` when a synchronous batch was stopped before anything of it was committed: the request was cancelled or reached its deadline, or a git command hit its own deadline (`TENANT_API_GIT_TIMEOUT`) and the server read the branch back unmoved; nothing written, safe to retry. And code `WRITE_OUTCOME_UNKNOWN` when updating the branch failed and the server could not read the branch back: unlike the cases above the batch may already be committed, so refresh to see whether it was before retrying (an async task says the same in its error)

#### `PUT /api/v1/groups/{id}/members/{tenant}`

Adds the tenant to the group; a tenant already a member is the same 200 with nothing written. Needs write permission on that tenant, and a group the caller can see. Answers the group as GET does.

- 權限：write on some tenant; write on that member
- 狀態碼：200、400、403、404、409、500、503、507
  - 400：Invalid group or tenant id; or the group already holds 1000 members
  - 403：The caller may not write the tenant
  - 404：No such group, or one the caller cannot see
  - 409：A state write lost a race (CONFLICT; retry)

#### `DELETE /api/v1/groups/{id}/members/{tenant}`

Removes the tenant from the group; a tenant that is not a member is the same 200 with nothing written. Needs write permission on that tenant, and a group the caller can see. The group's only member is refused with 409 `GROUP_LAST_MEMBER`: delete the group with DELETE /api/v1/groups/{id} instead. The tenant id is checked as a read checks it, not as adding a member does: a stored member whose id predates the tenant-id grammar (or is the reserved batch) can be removed, though it cannot be added.

- 權限：write on some tenant; write on that member
- 狀態碼：200、400、403、404、409、500、503、507
  - 400：Invalid group or tenant id
  - 403：The caller may not write the tenant
  - 404：No such group, or one the caller cannot see
  - 409：Code `GROUP_LAST_MEMBER`: the tenant is the group's only member — delete the group instead; nothing written. Otherwise a state write lost a race (CONFLICT; retry)

### Saved view

#### `GET /api/v1/views`

Returns all saved filter views defined in `_views.yaml`. Requires read on "\*" from a rule with no org-scope.

- 權限：read on `*`; that rule has no `org-scope`
- 狀態碼：200、403

#### `GET /api/v1/views/{id}`

Returns one saved filter view. Requires read on "\*" from a rule with no org-scope.

- 權限：read on `*`; that rule has no `org-scope`
- 狀態碼：200、400、403、404

#### `PUT /api/v1/views/{id}`

Creates the view, or replaces it whole when the id exists, and records the caller's email as its creator. Requires write on "\*" from a rule with no org-scope.

- 權限：write on `*`; that rule has no `org-scope`
- 狀態碼：200、400、403、409、413、500、503、507

#### `DELETE /api/v1/views/{id}`

Deletes the view. Requires write on "\*" from a rule with no org-scope.

- 權限：write on `*`; that rule has no `org-scope`
- 狀態碼：200、400、403、404、409、500、503、507

### 非同步工作

#### `GET /api/v1/tasks/{id}`

Returns a task a batch submitted with ?async=true created, to the caller who submitted it: its status, and its results filtered to the tenants the caller can read now (summary is recounted over them). Any other caller, and an id that is unknown or expired (tasks live in memory: a restart loses them), gets the same 404 `TASK_NOT_FOUND`.

- 權限：read on some tenant; only the caller who submitted the task
- 狀態碼：200、404

### 待審的 PR／MR

#### `GET /api/v1/prs`

Returns pending pull/merge requests created by tenant-api, filtered by caller's tenant RBAC. A batch PR/MR (several tenants; `tenant_id` empty, `tenants` lists them) is returned only to callers who may read every tenant it covers. A batch PR/MR whose tenants tenant-api did not record (e.g. created before a restart) is returned only to callers who may read every tenant.

- 權限：read on some tenant
- 只在 PR／MR 寫回模式提供
- `tenant`（query）：Only the pending PR/MR of this tenant (an empty list when the caller cannot read it).
- 狀態碼：200、400
  - 400：a query parameter other than tenant, tenant given twice or empty, or not a tenant id

### 聯邦

#### `GET /api/v1/tenants/{id}/federation`

Returns the metrics the tenant federates: its stored subset, less any metric no longer on the platform whitelist. Empty when none was stored.

- 權限：read on the tenant
- 狀態碼：200、400、500、503

#### `PUT /api/v1/tenants/{id}/federation`

Replaces the whole subset. Every metric must be on the platform whitelist, otherwise nothing is stored (400).

- 權限：read on the tenant; admin on the tenant
- 狀態碼：200、400、403、409、413、500、503、507

#### `GET /api/v1/tenants/{id}/federation/log-visibility`

The selection is applied by Vector's tenant log projection, at write time, once the platform copies it into the tenant's projection entry; it only ever narrows the platform-curated fields.

- 權限：read on the tenant
- 狀態碼：200、400、500、503

#### `PUT /api/v1/tenants/{id}/federation/log-visibility`

Replaces the selection. The body has the one key fields: a list of fields the platform offers for selection, or null for the platform default.

- 權限：read on the tenant; admin on the tenant
- 狀態碼：200、400、403、409、413、500、503、507

#### `GET /api/v1/federation/policy`

Returns the metrics tenants may federate, as the platform set them. A tenant's own subset is chosen from this list.

- 權限：read on some tenant
- 狀態碼：200

#### `PUT /api/v1/federation/policy`

Replaces the whole whitelist (`[]` clears it). Metrics it adds are checked against Prometheus when one is configured: a metric whose series lack the tenant label is always refused; one with no recent samples or a label name that looks like personal data is refused unless force is true and reason is given, which the audit log records.

- 權限：read on `*`; admin on `*` by a rule with no `org-scope`
- 狀態碼：200、400、403、409、413、500、503、507

#### `POST /api/v1/federation/tokens`

Mints a short-lived RS256 JWT for the named tenant. capability=metrics (default, ADR-404) → metrics audience, no `account_id`. capability=logs (ADR-405) → logs audience with the tenant's monotonic `account_id` embedded (allocated on first use). Requires admin permission on the tenant, and the tenant must be declared by exactly one conf.d file, at any depth (404 when none, 409 when two; checked after the permission, so a caller without admin cannot tell). The signed token is returned once and is not retrievable afterwards.

- 權限：read on some tenant; admin on the token's tenant
- 只在設定了 `TA_FEDERATION_KEY` 時提供
- 狀態碼：201、400、403、404、409、413、429、500、503、507
  - 404：no conf.d file declares the tenant

#### `GET /api/v1/federation/tokens`

Returns the non-expired federation token records for the tenant named by the `tenant_id` query parameter. Requires admin permission on that tenant. The signed JWTs themselves are not returned.

- 權限：read on some tenant; admin on the token's tenant
- 只在設定了 `TA_FEDERATION_KEY` 時提供
- `tenant_id`（query，必填）：Tenant ID
- 狀態碼：200、400、403、500

#### `GET /api/v1/federation/tokens/history`

Returns the tenant's federation tokens that were revoked or expired recently, newest first (`ended_at`). Requires admin permission on that tenant, exactly as the live listing. The history is best effort and `best_effort` is always true: it keeps 7 days by default and at most a fixed number of revoked and of expired entries across all tenants (separately, so expiries never evict a revocation), and a history write that failed is not retried. It is not evidence of a revocation — the revoked set is. 503 `FEDERATION_NOT_CONFIGURED` when this deployment has no usable history (its ConfigMap is missing or tenant-api has no access to it); the live listing, issuance and revocation are unaffected.

- 權限：read on some tenant; admin on the token's tenant
- 只在設定了 `TA_FEDERATION_KEY` 時提供
- `tenant_id`（query，必填）：Tenant ID
- 狀態碼：200、400、403、500、503

#### `DELETE /api/v1/federation/tokens/{id}`

Revokes a federation token — removes its record and adds it to the gateway revoked set. NOTE: revocation is eventually consistent and propagates to the gateway within ~1-2 minutes (ADR-404 §Token). Requires admin permission on the token's tenant. A caller without that permission gets the same 404 as for a token that does not exist, so a token id reveals nothing about its tenant.

- 權限：read on some tenant; admin on the token's tenant
- 只在設定了 `TA_FEDERATION_KEY` 時提供
- 狀態碼：200、404、500
  - 404：No such token, or the caller lacks admin permission on its tenant (indistinguishable)

#### `POST /api/v1/federation/accounts/backfill`

Assigns a monotonic `account_id` (ADR-405) to every conf.d tenant lacking one, in one registry write: the tenants conf.d's files declare, at any depth and several to a file, as threshold-exporter reads them. A file that cannot be read for its tenants allocates nothing and is listed in unread; a declared id no federation token could be issued for is listed in skipped. Idempotent. Requires a non-org-scoped platform admin (an org-scoped "\*" admin rule is refused).

- 權限：read on `*`; admin on `*` by a rule with no `org-scope`
- 只在設定了 `TA_FEDERATION_KEY` 時提供
- 狀態碼：200、403、409、500、503

### 存取稽核

#### `GET /api/v1/audit/tenants/{id}/access-report`

Enumerates the live RBAC config with the SAME predicates the forward gates run and reports, per rule, who is granted what on tenant {id} under which org-gate conditions. Audit-only: authorization decisions remain with the forward gates. Requires a NON-org-scoped platform admin grant; all other callers receive a constant 403 regardless of {id} (no tenant-enumeration oracle). Note the redacted view cannot remove the org-membership inference carried by a grant entry's mere existence: for a value-pinned org rule, the grant entry itself is weakly identifying.

- 權限：admin on `*` by a rule with no `org-scope`
- `include`（query）：Opt-in expansions: `org_values` adds the derived org identifiers.
- `view`（query）：Report projection.
- 狀態碼：200、400、401、403

#### `POST /api/v1/audit/tenants/{id}/access-report/dry-run`

Evaluates an operator-supplied candidate `_rbac.yaml` through the SAME strict parse+validation pipeline and reverse-report core the live config runs, WITHOUT installing it, and reports what would change for tenant {id}: the live baseline report, the candidate report (`config_anchor` honestly unanchored; the envelope's `candidate_sha256` pins the submitted bytes), and a structural diff paired by rule name before any redaction. Mutates nothing. Requires the same NON-org-scoped platform admin grant as the GET endpoint; all other callers receive the byte-identical constant 403 (no tenant-enumeration oracle).

- 權限：admin on `*` by a rule with no `org-scope`
- `include`（query）：Opt-in expansions: `org_values` adds the derived org identifiers.
- `view`（query）：Report projection.
- 狀態碼：200、400、401、403、413

## 旗標與環境變數

旗標與環境變數都給時以旗標為準。說明中的 Required 表示沒設就拒絕啟動。

| 環境變數 | 旗標 | 型別 | 預設 | 說明 |
|---|---|---|---|---|
| `TA_CONFIG_DIR` | `--config-dir` | 字串 | `/conf.d` | Path to conf.d/ directory containing tenant YAML files |
| `TA_GIT_DIR` | `--git-dir` | 字串 | （空） | Git repository root for commit-on-write (defaults to config-dir) |
| `TA_STATE_STORE` | `--state-store` | 字串 | （空） | Required. Where tenant-api keeps its own records (groups, saved views, federation settings, the AccountID registry): configmap (Kubernetes) or dir (one host, for development). |
| `TA_STATE_CONFIGMAP` | `--state-configmap` | 字串 | `tenant-api-state` | Name of the state ConfigMap (`--state-store=configmap`). The Helm chart pre-creates it. |
| `TA_STATE_NAMESPACE` | `--state-namespace` | 字串 | （空） | Namespace of the state ConfigMap. Empty uses the pod's own namespace. |
| `TA_STATE_DIR` | `--state-dir` | 字串 | （空） | State directory (`--state-store=dir`). Must be outside --config-dir. Another program that edits its files must hold an exclusive flock on the .lock file in it. |
| `TA_RBAC_PATH` | `--rbac` | 字串 | （空） | Path to `_rbac.yaml`. Without one — or with one that has no rules — every request is denied (ADR-305 §7: no open mode). An empty value refuses the start |
| `TA_ADDR` | `--addr` | 字串 | `:8080` | HTTP listen address |
| — | `--reload-interval` | 時間長度，大於 0 | `30s` | How often to re-read config files and state and, in PR mode, to ask the remote for its base branch (below 10s: every 30s) |
| `TA_RECIPE_PREVIEW_SOCKET` | `--recipe-preview-socket` | 字串 | （空） | ADR-305 §5: Unix socket of the recipe-preview container in this pod, which answers would-fire previews (POST /api/v1/tenants/{id}/recipe-preview) after tenant-api has authorized the caller. Empty = that route answers 503 `PREVIEW_NOT_CONFIGURED` |
| `TA_GENERATOR_SOCKET` | `--generator-socket` | 字串 | （空） | Unix socket of the generator container (`da-tools generator-service`), which judges every content-changing conf.d write before it is committed (ADR-203 §3). Required: tenant-api refuses to start without it. The generator must run as the same uid |
| `TA_DEPLOY_POLICY` | `--deploy-policy` | 字串 | （空） | Path of the deployment policy file the generator container judges with (its --policy). tenant-api hashes it to check that the generator judged with the same file. Empty = the generator runs without one (both sides must agree) |
| `TA_HUMAN_SOCKET` | `--human-socket` | 字串 | （空） | ADR-305 §2: path of the pod-internal Unix domain socket the API is served on, behind the same pod's oauth2-proxy. Required: tenant-api refuses to start without it. The TCP --addr listener serves only /health, /ready and /metrics |
| `TA_LOG_LEVEL` | — | 字串 | `info` | debug / info / warn / error; any other value is info |
| `TA_RATE_LIMIT_PER_MIN` | `--rate-limit-per-min` | 整數 | `100` | Per-caller rate limit (requests / 60s rolling window). 0 disables. |
| `TA_MAX_BODY_BYTES` | — | 整數，大於 0 | `1048576` | Request body cap of the non-batch endpoints (bytes) |
| `TA_MAX_BATCH_BODY_BYTES` | — | 整數，大於 0 | `262144` | Request body cap of the two batch endpoints, POST /tenants/batch and POST /groups/{id}/batch (bytes) |
| `TA_MAX_TENANT_DOC_BYTES` | — | 整數，大於 0 | `65536` | Largest tenant file a write may produce (bytes); for a partial write this is the merged file, not the patch |
| `TA_READ_TIMEOUT` | `--read-timeout` | 時間長度 | `15s` | HTTP server read timeout |
| `TA_WRITE_TIMEOUT` | `--write-timeout` | 時間長度 | `30s` | HTTP server write timeout |
| `TA_IDLE_TIMEOUT` | `--idle-timeout` | 時間長度 | `60s` | HTTP server idle timeout |
| `TA_WRITE_MODE` | `--write-mode` | 字串 | `direct` | Write-back mode: 'direct' (commit-on-write), 'pr-github' (GitHub PR), 'pr-gitlab' (GitLab MR). Any other value refuses the start |
| `TA_WRITES_NOT_DELIVERED` | — | 布林 | `false` | Nothing carries this server's writes to threshold-exporter (the Helm chart's direct mode): GET /api/v1/me says so and the portal does not offer changes that would never take effect |
| `TA_WRITE_QUEUE_DEPTH` | — | 整數，0–10000 | `5` | Writes that may wait behind the one in flight; more are refused. 0 = no queue |
| `TA_GIT_BASE_BRANCH` | `--git-base-branch` | 字串 | `main` | The config repository's base branch in PR mode: reads follow it, changes are cut from it, PRs/MRs target it |
| `TENANT_API_GIT_TIMEOUT` | — | 時間長度，大於 0 | `1m0s` | Deadline of one git command |
| `TA_GIT_FETCH_TIMEOUT` | — | 時間長度，大於 0 | `5s` | Deadline of the fetch of the base branch before a PR write; past it the write answers 503 |
| `TA_GITHUB_TOKEN` | — | 字串 | （空） | GitHub token (required for pr-github mode) |
| `TA_GITHUB_REPO` | `--github-repo` | 字串 | （空） | GitHub repository in owner/repo format (required for pr-github mode) |
| `TA_GITHUB_API_URL` | — | 字串 | （空） | GitHub API base URL (GitHub Enterprise); empty = github.com |
| `TA_GITLAB_TOKEN` | — | 字串 | （空） | GitLab token (required for pr-gitlab mode) |
| `TA_GITLAB_PROJECT` | `--gitlab-project` | 字串 | （空） | GitLab project path (group/project) or numeric ID (required for pr-gitlab mode) |
| `TA_GITLAB_API_URL` | — | 字串 | （空） | GitLab API base URL (self-hosted); empty = gitlab.com |
| `GIT_COMMITTER_NAME` | — | 字串 | （空） | Committer name of tenant-api's commits; empty = the author |
| `GIT_COMMITTER_EMAIL` | — | 字串 | （空） | Committer email of tenant-api's commits; empty = the author |
| `TA_FEDERATION_KEY` | `--federation-key` | 字串 | （空） | Path to the RS256 private key (PEM) for signing federation tokens. Empty: the token endpoints are not registered. |
| `TA_FEDERATION_STORE` | `--federation-store` | 字串 | `tenant-federation-store` | Name of the ConfigMap holding the federation token record store (ADR-404 §Token). The Helm chart pre-creates it. |
| `TA_FEDERATION_NAMESPACE` | `--federation-namespace` | 字串 | （空） | Namespace of the federation store ConfigMap. Empty uses the pod's own namespace. |
| `TA_FEDERATION_TOKEN_TTL` | `--federation-token-ttl` | 時間長度 | `4h0m0s` | Federation token lifetime (ADR-404 §Token); 0 = the default |
| `TA_FEDERATION_HISTORY_STORE` | `--federation-history-store` | 字串 | `tenant-federation-history` | Name of the ConfigMap holding the best-effort federation token history (revoked / expired tokens), in the federation store's namespace. The Helm chart pre-creates it; when it is missing the history is off and everything else works. |
| `TA_FEDERATION_HISTORY_RETENTION` | `--federation-history-retention` | 時間長度 | `168h0m0s` | How long an ended federation token stays in the history; 0 = the default |
| `TA_FEDERATION_HISTORY_MAX_REVOKED` | `--federation-history-max-revoked` | 整數，大於 0 | `500` | Most revoked tokens the history keeps across all tenants, newest first |
| `TA_FEDERATION_HISTORY_MAX_EXPIRED` | `--federation-history-max-expired` | 整數，大於 0 | `500` | Most expired tokens the history keeps across all tenants, newest first; separate from the revoked cap |
| `TA_FEDERATION_PROMETHEUS_URL` | `--federation-prometheus-url` | 字串 | （空） | Base URL of the Prometheus/VictoriaMetrics tenant-api queries: version reconciliation (GET /tenants/{id}/versions), metric discovery (GET /tenants/{id}/metrics) and the federation admission validator. Empty: the first two answer 503, admission is off. |
| `TA_FEDERATION_HEARTBEAT_INTERVAL` | `--federation-heartbeat-interval` | 時間長度 | `5m0s` | ADR-406 evidence channel: cadence of the federation revocation evidence-channel liveness canary (must stay well below the reconciler's 30m heartbeat window); 0 = the default |
| `TA_OAUTH2_PROXY_CONFIG` | `--oauth2-proxy-config` | 字串 | （空） | ADR-305 §2: path of the oauth2-proxy structured config file (--alpha-config) the same pod's oauth2-proxy runs with. Its injectRequestHeaders decide which headers carry email, groups and each extra claim; a file whose shape is ambiguous stops tenant-api. Required by the server; for `config check` it is optional (empty = no extra claims). |
| `TA_DEV_BYPASS_AUTH` | `--dev-bypass-auth` | 布林 | `false` | LOCAL DEV ONLY: give a request on the Unix socket that has no identity, and whose Host is a localhost name, a dev identity. Panics when run in Kubernetes |
| `TA_DEV_BYPASS_EMAIL` | `--dev-bypass-email` | 字串 | `dev@local` | Identity email injected by --dev-bypass-auth |
| `TA_DEV_BYPASS_GROUPS` | `--dev-bypass-groups` | 字串 | `demo-admins` | Comma-separated IdP groups injected by --dev-bypass-auth (must map to tenants in `_rbac.yaml`) |

- **值不能用就拒絕啟動**，不會退回預設：時間長度（`30s`、`5m`）或整數解析不了、為負、超出範圍；布林不是 `1`／`t`／`true`／`0`／`f`／`false` 這類寫法（`yes`、`on` 不收）。未設或只有空白就是預設；`TA_RBAC_PATH`、`TA_WRITE_MODE` 例外，設成空的也拒絕啟動。
- **`TA_` 開頭但不在表上的環境變數，拒絕啟動**，打錯的名稱不會被默默忽略。

## 指標

另外附上同一個 pod 的產生器容器的指標（`da_generator_*`），讀得到時才有。

| 指標 | 型別 | label |
|---|---|---|
| [`tenant_api_async_task_panics_total`](#tenant_api_async_task_panics_total) | counter | — |
| [`tenant_api_base_sync_last_success_timestamp_seconds`](#tenant_api_base_sync_last_success_timestamp_seconds) | gauge | — |
| [`tenant_api_builtin_defaults_info`](#tenant_api_builtin_defaults_info) | gauge | `digest` |
| [`tenant_api_config_last_reload_successful`](#tenant_api_config_last_reload_successful) | gauge | `component` |
| [`tenant_api_config_reload_failures_total`](#tenant_api_config_reload_failures_total) | counter | `component` |
| [`tenant_api_dev_auth_bypass_active`](#tenant_api_dev_auth_bypass_active) | gauge | — |
| [`tenant_api_errors_total`](#tenant_api_errors_total) | counter | — |
| [`tenant_api_federation_orphan_unread_files`](#tenant_api_federation_orphan_unread_files) | gauge | — |
| [`tenant_api_federation_orphaned_subset_files`](#tenant_api_federation_orphaned_subset_files) | gauge | — |
| [`tenant_api_federation_orphaned_tokens`](#tenant_api_federation_orphaned_tokens) | gauge | — |
| [`tenant_api_federation_token_history_dropped_total`](#tenant_api_federation_token_history_dropped_total) | counter | `end_reason` |
| [`tenant_api_federation_token_history_write_errors_total`](#tenant_api_federation_token_history_write_errors_total) | counter | — |
| [`tenant_api_federation_token_history_writes_skipped_total`](#tenant_api_federation_token_history_writes_skipped_total) | counter | — |
| [`tenant_api_forge_circuit_state`](#tenant_api_forge_circuit_state) | gauge | `provider` |
| [`tenant_api_forge_pr_conflicts`](#tenant_api_forge_pr_conflicts) | gauge | `provider` |
| [`tenant_api_generator_rejections_total`](#tenant_api_generator_rejections_total) | counter | `reason` |
| [`tenant_api_generator_scrape_success`](#tenant_api_generator_scrape_success) | gauge | — |
| [`tenant_api_human_socket_up`](#tenant_api_human_socket_up) | gauge | — |
| [`tenant_api_policy_available`](#tenant_api_policy_available) | gauge | — |
| [`tenant_api_rate_limit_active_callers`](#tenant_api_rate_limit_active_callers) | gauge | — |
| [`tenant_api_rate_limit_rejections_total`](#tenant_api_rate_limit_rejections_total) | counter | — |
| [`tenant_api_requests_total`](#tenant_api_requests_total) | counter | — |
| [`tenant_api_scope_denied_total`](#tenant_api_scope_denied_total) | counter | `axis` |
| [`tenant_api_store_scan_last_success_timestamp_seconds`](#tenant_api_store_scan_last_success_timestamp_seconds) | gauge | — |
| [`tenant_api_store_unreadable_entries`](#tenant_api_store_unreadable_entries) | gauge | `reason` |
| [`tenant_api_up`](#tenant_api_up) | gauge | — |
| [`tenant_api_uptime_seconds`](#tenant_api_uptime_seconds) | gauge | — |
| [`tenant_api_writes_total`](#tenant_api_writes_total) | counter | `result` |

### `tenant_api_async_task_panics_total`

Async batch tasks whose work panicked; each was marked failed and the worker went on. Should stay 0 (the tenant-api log has the panic and stack per task id).

### `tenant_api_base_sync_last_success_timestamp_seconds`

PR mode only: Unix time tenant-api's copy of the config repository was last known to be at the remote base branch (0 = not since the start). While it stands still, reads may answer old content; a write fetches the remote base for itself. Alert when old.

### `tenant_api_builtin_defaults_info`

The built-in defaults table this tenant-api was compiled with: the default-armed thresholds and their platform values its write check and /effective lay under the root `_defaults.yaml`. Info metric, always 1; digest names the table. The threshold-exporter serves its own as `da_config_builtin_defaults_info`; the platform rule pack fires BuiltinDefaultsDigestMismatch while it differs from the pack's.

### `tenant_api_config_last_reload_successful`

Whether each config manager's LAST reload succeeded (1), or failed and is serving stale last-good config — or was never reported because the manager is not wired to the observer (0). Unlike the failure counter, whose growth depends on the retry cadence, it is 0 from the first failure and stays 0 until a load succeeds — alert on == 0.

`component` 的值：`RBAC`、`federation-policy`、`groups`、`tenantorg`、`views`

### `tenant_api_config_reload_failures_total`

Config reload failures by manager, from either reload path (periodic WatchLoop tick or post-write Reload). On failure the manager keeps serving the LAST-GOOD snapshot, so the edited config silently does not take effect — alert on a sustained increase() (monotonic counter).

`component` 的值：`RBAC`、`federation-policy`、`groups`、`tenantorg`、`views`

### `tenant_api_dev_auth_bypass_active`

1 if --dev-bypass-auth is enabled (LOCAL DEV ONLY; must be 0 in production).

### `tenant_api_errors_total`

API requests answered with a status of 400 or above.

### `tenant_api_federation_orphan_unread_files`

conf.d files the orphan detector's latest pass that read conf.d could not read for their tenants; non-zero means that pass judged nothing and the orphan gauges are older than it (0 if no pass has judged yet).

### `tenant_api_federation_orphaned_subset_files`

Tenants no longer in conf.d that still have a federation subset record in the tenant-api state store (name kept from when subsets were conf.d/`_federation`/ files).

### `tenant_api_federation_orphaned_tokens`

Live federation token records whose tenant is no longer in conf.d.

### `tenant_api_federation_token_history_dropped_total`

Federation token history entries evicted by their kind's cap (revoked and expired are capped separately) or trimmed to keep the document within a ConfigMap's size limit (oldest expired first); entries ageing out of the retention are not counted.

`end_reason` 的值：`expired`、`revoked`

### `tenant_api_federation_token_history_write_errors_total`

Federation token history writes that failed, timed out or panicked. The revocation or issuance the write followed is unaffected; the entry is unconfirmed and may be missing (a timed-out write can still complete in the background).

### `tenant_api_federation_token_history_writes_skipped_total`

Federation token history writes skipped because the history ConfigMap is missing or tenant-api has no access to it.

### `tenant_api_forge_circuit_state`

PR mode only: circuit breaker of the forge API (0=closed, 1=half-open, 2=open). While open, writes answer 503.

### `tenant_api_forge_pr_conflicts`

PR mode only, after the first sync: tracked PRs/MRs in merge conflict at the last tracker sync.

### `tenant_api_generator_rejections_total`

Writes the generator container gave no verdict on (`GENERATOR_REJECTED`, `GENERATOR_BUSY`), by reason; nothing of them was written.

`reason` 的值：`busy`、`deadline`、`git_read`、`incomplete`、`invalid_request`、`key_verdict_deadline`、`key_verdict_error`、`key_verdict_memory`、`key_verdict_no_time`、`key_verdict_platform_file`、`memory`、`mismatch`、`no_time`、`normalized`、`render_config`、`too_large`、`unshippable`

### `tenant_api_generator_scrape_success`

Whether the generator container's /metrics was read on this scrape and appended (its `da_generator`_\* families). 0: not appended.

### `tenant_api_human_socket_up`

1 if the human-plane Unix socket answered the readiness self-dial (ADR-305 §2; only present when --human-socket is set).

### `tenant_api_policy_available`

Whether the generator container can judge writes (1): its status endpoint reports the deployment policy file usable, da-read and da-guard present and the generator not older than the policy requires, nor than the key verdict tenant-api refuses on, nor without the render capability. 0 when it cannot, or when its status cannot be read: every content-changing write then answers 503 (`POLICY_UNAVAILABLE` / `VALIDATOR_UNAVAILABLE`). Alert on == 0.

### `tenant_api_rate_limit_active_callers`

Callers with at least one request inside the rolling window; 0 when the rate limiter is off. TenantApiReadHANeeded reads its 7-day average.

### `tenant_api_rate_limit_rejections_total`

Requests denied by the per-caller rate limiter; stays 0 when it is off.

### `tenant_api_requests_total`

API requests served.

### `tenant_api_scope_denied_total`

Decisions a scope axis denied, by axis: a rule matched the caller and the tenant but its environments/domains or org-scope did not pass, and no other rule granted (an unlabeled tenant fails every restricting rule; ADR-305 §7). The list plane counts each hidden tenant per list request.

`axis` 的值：`metadata_write`、`metadata`、`org_write`、`org`

### `tenant_api_store_scan_last_success_timestamp_seconds`

Unix time of the last successful walk behind `tenant_api_store_unreadable_entries` (absent until one succeeds; a failed walk does not move it). Alert when old or absent while tenant-api is up.

### `tenant_api_store_unreadable_entries`

Entries of tenant-api's own conf.d copy the server cannot read and git cannot hold (a FIFO/socket/device named like a config file, a failed read, an unlistable directory, a failed stat that is not an unresolvable link), by reason, from the last successful scrape-time walk (with a minimum interval; absent until one succeeds). While > 0 every write answers 500 `TENANT_STORE_FAULT`. Alert on > 0.

### `tenant_api_up`

Whether the tenant-api is up.

### `tenant_api_uptime_seconds`

Seconds since tenant-api started.

### `tenant_api_writes_total`

Write attempts to the config repository by result: one per git commit or PR/MR attempt (a batch counts once). ok = 2xx, conflict = 409, error = server-side failure: 5xx/429, the forge refusing tenant-api's own token (403), a batch committed but not finished cleanly (409 committed: true; its commit is written). Requests refused as invalid or forbidden, and failures after the client went away, are not counted.

`result` 的值：`conflict`、`error`、`ok`
