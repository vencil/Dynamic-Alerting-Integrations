---
title: "conf.d Reading and Writing Specification"
tags: [architecture, config, routing, tenant-api, design]
audience: [platform-engineer, sre, contributors]
lang: en
parent: architecture-and-design.en.md
---
# conf.d Reading and Writing Specification

> **Language / 語言：** [中文](./conf-d-reading-and-writing.md) | **English (Current)**

> ← [Back to main doc](../architecture-and-design.en.md)

How the files of a conf.d (the tenant config directory) are read and written, and how tenant-api validates a write: the fields, error codes, limits and flows are here. **What was decided and why** is in [ADR-203](../adr/203-conf-d-is-parsed-once.en.md).

"The generator" on this page is the route generator (Python, `da-tools generate-routes`); a finding is one problem it reports.

Section numbers are those of ADR-203: where a code comment says "ADR-203 §4", the decision is in §4 of the ADR and the details in §4 of this page. §1 (who parses what), §10 (tenant-api read endpoints) and §11 (code that must not come back) are in the ADR only.

## 2. The parse-result JSON

`da-guard parse-tree` can read a whole tree, judge a file not yet on disk, list files without reading their content, or classify by name only (a ConfigMap's keys, for example); all four modes print the same kind of document. Run `da-guard parse-tree -h` for the usage and every field.

`schema` is `"da-guard.parse-tree/v2"`; a reader that meets any other value treats the whole document as unusable. A new field does not change `schema`; only a change to a shape readers rely on does. There is one entry per path, and readers mainly look at three fields:

- `role`: what this path is; readers take it as given and do not derive it from the file name or other fields. `config` is a config file, readable or not; `dir` is a directory the walk enters; `not_a_file` is a place where no regular file can be reached (a symlink to a directory, a FIFO, a dangling or looping link); `unlistable_dir` is a directory whose contents could not be listed, which means the document is incomplete. Any other failure (permission denied, EIO) is `config`, so a tenant file whose stat fails does not vanish from the list.
- `problem`: why reading it fails, `{kind, message}`.
- `verdict`: how a da-guard validation without `--scope` lists this path: `unservable` (exit 3: the exporter cannot serve it), `tree_refused` (exit 4: the generator refuses the whole tree over it) or `null`. It answers per path only: `null` everywhere does not mean validation passes (a tenant declared in two files, for example).

**The content of each file**: the structure as yaml.v3 decodes it.

- Aliases (`*x`, pointing back to what `&x` marks) and the unquoted merge key `<<` (merging another mapping in) are expanded; a quoted `"<<"` is an ordinary key.
- Mapping keys are always printed as their source text (`010` is `"010"`, the way the exporter reads a tenant id).
- A scalar is printed as its source text, the type yaml.v3 resolves, and its converted value, e.g. `{"text": "0777", "tag": "!!int", "value": "511"}`. Integers and floats are decimal strings, so precision does not differ between the two languages; timestamps and infinities carry only the text and the type.
- The semantic layer judges only by this type and value, never by the loose conversion yaml.v3 applies when decoding into a typed Go field (the string `yes` becoming `true`, for example).

**Unreadable files**: `problem.kind` is a closed list of 13; `files` has no content for such a file. The list holds only spellings the readers could read with different meanings:

| `kind` | Case |
|---|---|
| `read_failure`, `not_regular_file`, `invalid_utf8`, `syntax_error` | The read fails, not a regular file, not valid UTF-8, a syntax error |
| `top_level_not_mapping` | The top level is not a mapping (an empty file is not this) |
| `decode_error` | Everything yaml.v3 reports while decoding, e.g. alias expansion past the limit, `!!int abc`, `<<: 1` |
| `multiple_documents` | More than one document in a file (separated by `---`). yaml.v3 reads only the first; copying that would silently drop whatever follows the `---` |
| `duplicate_key` | A key repeated in one mapping (compared by key text after aliases are expanded) |
| `null_key`, `non_scalar_key` | A null key (`~:`, `null:`, an empty key), or a key that is not a scalar (`? [a]`) |
| `tag_not_allowed` | A tag outside the allow-list. Scalars take only `!!str`, `!!int`, `!!float`, `!!bool`, `!!null`, `!!timestamp`; `!!binary`, `!!set`, `!!merge`, `!foo` and the like are unreadable |
| `non_specific_tag` | YAML's non-specific tag `!` (`! "x"`, `! "<<"`): reading it as a merge key or as a literal key can each silently add or drop policy |
| `bom_not_at_start` | A BOM (U+FEFF, an invisible character marking the encoding) anywhere but the start of the file: it can put invisible characters into a key or a value |

Anything outside the list is read as yaml.v3 reads it, including spellings PyYAML refuses, such as one anchor name defined twice or a TAB after a colon (the reason is under "Alternatives considered" in [ADR-203](../adr/203-conf-d-is-parsed-once.en.md)).

Example. A file holding two documents:

```yaml {.confd .expect-refused=multiple_documents}
# t1.yaml
tenants:
  t1:
    mysql_connection_usage_percent: "80"
---
tenants:
  t2:
    mysql_connection_usage_percent: "90"
```

`parse-tree` judges it `multiple_documents` ("a second document starts at line 4; only one document per file is read"), with `verdict` `unservable`; the exporter serves neither `t1` nor `t2`; `da-guard --config-dir conf.d` exits 3 naming `t1.yaml`. The fix is to move the second document into a file of its own.

**The Go readers follow this judgement too**: the exporter, tenant-api and da-guard all load through the same Go package (`pkg/parsetree`) first, then each decodes the readable files into its own structures.

- An unreadable tenant file in the exporter: the tenants it declares are not served, other tenants are unaffected, a log line is written and `da_config_parse_failure_total` goes up by one. An unreadable `_defaults` or other `_` platform file: skipped whole and merged as an empty file, so thresholds served only because of its defaults are no longer served.
- A tenant-api write whose body is judged unreadable gets a 400 whose text names the `kind`. When the original a whole-file write would replace has the one-tenant-per-file shape but is unreadable (it holds a `!!binary` value, say), only a platform administrator can replace it ([ADR-305](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) §7); a file not recognizable as that shape, such as one with a syntax error or several documents, gets a 409 `TENANT_GIT_MANAGED` for everyone and is fixed in Git.
- The admin config tenant-api reads itself (`_tenant_orgs.yaml`, the RBAC config, groups, views, the federation allow-list and its subsets, the AccountID ledger) is judged first too. When unreadable it gets that reader's parse-failure handling, never "an empty file": these are mostly inputs at an authorization boundary, and an empty RBAC is a different authorization, not "no config". A failed hot reload of the RBAC config, for example, keeps the previous one.
- da-guard exits 3 on these files (§9).

**How the Python side gets it**: by running da-guard and reading JSON (`scripts/tools/_lib_parse_tree.py`). When any entry of the whole tree's index has a non-null `verdict`, the tool names those paths and exits 2 before writing anything.

**Writing conf.d files: Go is the only writer.** Python tools decide "what to change" and hand it to `da-guard write`:

- One call is one batch, judged once and written only when all of it passes. What is judged is the whole tree after the write: each file must read back as expected, and the write must not make the tree worse (another file losing its reader, or a new error in da-guard's validation, for example); a problem already present elsewhere does not block an unrelated write.
- A rewrite replaces only the edited nodes; every other node and comment is written back as it was (§4's merge invariant applies too). A whole replacement does not read the old file, so it can also repair a file `parse-tree` cannot read.
- A delete can carry the precondition "this file declares exactly these tenants"; when it does not hold, the whole batch is not written.

The output takes yaml.v3's style: blank lines may collapse, and the alignment of trailing comments and the quoting of written values change.

## 3. How it runs (tenant-api)

**The tenant-api pod has a generator container (the da-tools image, `da-tools generator-service`), and tenant-api asks it before every write.**

In the container a resident process fetches files from git and caches each file's parse result across requests; each judgement runs in a child it forks (a copy of the process made by the operating system, which inherits the cache directly), finishing within a memory limit and a judgement deadline, one at a time. Trouble in the child refuses only that write; only trouble in the resident process makes the container unavailable.

- **Communication**: HTTP/1.1 over a Unix socket in a directory the pod shares, no network port.
- **Cache**: the key is (the SHA-256 of the file content, the parse mode); changing the content changes the key, so stale content is never read. Not git's blob SHA: SHA-1 collisions can be crafted, letting the parse result of refused content be used to judge other content. Content in the latest base commit's tree is always kept; other content (e.g. from a refused write) has a total cap, least recently used dropped first. The cache holds content only; which files are selected and whether they can be read is recomputed for every judgement, and the deployment's policy file, not being in git, is re-read every time.
- **Whether the cache stays**: the cache holds Go's output, not a second reader, so keeping it is a performance decision. The condition for dropping it: in one full judgement of a 5000-tenant tree without the cache, every program peaks at no more than 75% of the child's memory limit, and the judgement takes no more than half the deadline. Measured with `scripts/tools/dx/measure_judgement_budget.py --count 5000`, the condition does not hold, so the cache stays.
- **Deadlines**: one request's total deadline is tenant-api's HTTP write timeout (`--write-timeout`, default 30 seconds); waiting for the write lock, asking the generator, re-judging and committing all fit inside it. tenant-api passes the time left with every call; the container's judgement deadline is the smaller of "20 seconds" and "the time left minus 5 seconds", queueing included; the 5 seconds cover delivering the response and tenant-api's check and commit. When it expires, the child's whole process group is ended and the resident process answers "refusing that write".
- **Resources**: the container's request equals its limit (512Mi, 1 CPU). Each judgement child and each Go program it starts is held to `RLIMIT_DATA` 192 MiB (Linux's limit on one process's writable memory; the inherited cache counts); at most one of each runs at a time, and with roughly 80 for the resident process that is under 512. Not an address-space limit (`RLIMIT_AS`): the Go runtime reserves a lot of virtual address space at start, and a low limit keeps the programs from starting.
- **As the tenant count grows**: the cache grows with it, and once the cache plus one judgement no longer fit the child's limit, every write is refused with reason `memory`. `GeneratorJudgementMemoryNearLimit` alerts first, when use passes 80% of the limit; the fix is raising helm's `generator.resources`. The chart works out `--memory-limit-bytes` from the container memory (minus 128Mi for the resident process, divided by two), so there is one place to change. How many tenants the defaults support is `SUPPORTED_TENANTS` in `generator_service.py`; `GeneratorTreeNearSupportedSize` alerts when the tree gets close.

**Where "refusing that write" ends and "the container is unavailable" begins**: when the resident process answers and the answer names this write's result, it is "refusing that write", and the container stays available.

| Case | What tenant-api returns |
|---|---|
| The generator has a blocking finding | 422 `GENERATOR_FINDINGS` |
| The child exceeds its memory limit, the output is incomplete, the files this write produces are too large, git attributes would commit other bytes than the ones judged | 422 `GENERATOR_REJECTED` (reason `memory`, `incomplete`, `too_large`, `normalized` and so on); resending the same write does not get past it |
| The judgement deadline expires, the container is busy, the git read fails, a re-judgement still does not match, too little time is left to judge or to re-judge | 429 `GENERATOR_BUSY` (reason `deadline`, `busy`, `git_read`, `mismatch`, `no_time`); may be resent later |
| The generator passed, but the key verdict ([ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §5) did not complete | reason `key_verdict_*`: out of time (`key_verdict_no_time`, `key_verdict_deadline`) is 429 `GENERATOR_BUSY`, the rest (`key_verdict_memory`, `key_verdict_error`, `key_verdict_platform_file`) 422 `GENERATOR_REJECTED` |
| The resident process does not answer or its answer cannot be read, a program of the judgement did not run, the generator is older than the policy requires or the image gives no key verdict, the container's own error | 503 `VALIDATOR_UNAVAILABLE` (reason `unreachable`, `bad_response`, `tool_fault`, `generator_too_old`, `internal_error`) |
| The deployment's policy file is unusable | 503 `POLICY_UNAVAILABLE` (§5) |

The full list of reasons is in `components/tenant-api/internal/generator/errors.go`. The container's responses carry only closed codes and structured fields, no free text; the details go to the container's own log.

**The programs of a judgement must run**: one judgement runs the Go programs da-guard, da-read (the Alertmanager and Prometheus config loaders, §12) and da-crdecode (reads manifests the way kubectl does). If any of them did not run, that write has no verdict and gets a 503 `tool_fault`, whatever the generator concluded without it.

- "Did not run" is the program itself failing: not found, not executable, timed out, ended by a signal, an exit code or output outside its contract. The program's answer about its input is not that: da-guard judging a file unreadable or da-read refusing a config is that write's result as usual.
- da-read and da-crdecode exit 2 on a refusal and on a usage error alike; only a refusal prints `{"answer":"refused"}` on standard output, and exit 2 without that document means the program did not run. So the Python tools and these two programs must be the same version.
- A program the Go runtime ends itself because of the judgement's memory limit is not a fault: that write is refused with reason `memory`.
- **Readiness**: the container reports ready (`ready` in `GET /v1/status`) only when the policy is usable, the generator is not older than the policy requires, the three programs' built-in self-checks have all passed, and no tool fault is still uncleared. A self-check (`da-guard self-check`, `da-read self-check`, `da-crdecode --self-check`) runs every subcommand once on samples packed in the binary. As soon as a judgement meets a tool fault, the container reports not ready and runs a round of self-checks; only a passing self-check clears the fault.
- A self-check runs one input per subcommand, so a judgement can still meet a tool fault after it passed.

**Fetching files: the generator container takes files from git objects only, never the working tree.**

- It mounts the repo tenant-api uses read-only and takes the files of a given commit with `git ls-tree` and `git cat-file`. Not the working tree: writes change it in place, and a read could see it half-changed. Not `git archive`: it applies `.gitattributes` export rules, so a policy file a customer marks as not exported would be invisible to the generator.
- Only regular files. A symlink, a gitlink (a submodule) or any other entry is judged `not_regular_file` and blocks the write: a symlink read from git objects is only the link's text. This is stricter than the exporter and customer CI, which read the file system and follow symlinks, so the same tree may be green in customer CI while tenant-api refuses the write; the fix is a regular file with the same content. Hidden paths (a segment starting with `.`) are not judged.
- The two containers run as the same uid: git refuses to read a repo another uid owns. The repo turns off automatic garbage collection (`gc.auto=0`), so objects are not pruned while one side commits and the other reads.
- git is required: deployments without git are not supported.

## 4. How writes are validated

**After the write, the generator checks the whole tree; the write lands only if everything passes.**

- **Criterion**: the generator container puts the new content in place of the files being written and runs `--validate --strict` on the whole tree after the write; exit 0 and only then is it written. The criterion is the generator's own result.
- **Which writes are checked**: every write that changes file content, including one that changes only thresholds; Go does not decide whether routing was touched.
- **Error response**: lists the findings the generator reports, those about the written files first, marking which already existed before the write. This affects the message only, not the verdict.
- **Batches**: one request, one commit, all or nothing; synchronous and asynchronous batches follow the same rule. Each batch is applied, judged and committed in its own temporary git worktree, then the branch ref is advanced and the serving working tree updated; if advancing is interrupted, the batch's paths are reset to the branch's content at the next start or before the next write. Readers never see content that was never committed.
- **Merging a batch patch (`PUT …/custom-alerts` and `PUT …/routing` likewise)**: Go reads the file, applies the change and writes it back, and the merged content is always checked. The merge must satisfy an invariant, or it is refused with `TENANT_CONFIG_NOT_LOADABLE` (`config_error` `not_round_trippable`): parse both the original and the merged result into yaml.v3 node trees; outside what this edit replaces, every node must write out the same. The same characters mean the same thing to every reader, so this criterion does not depend on any reader.
  - Values a batch patch writes are always strings and double-quoted, so no reader takes them for a time, a number or a boolean; a batch cannot write `_custom_alerts` (400). `PUT …/custom-alerts` double-quotes the strings it writes too, except one that holds a line break and reads back as itself when written as a literal block (`|`): that one is written as a literal block, so a diff shows it line by line; numbers and booleans are written as their type.
  - The error names the path of the first difference only inside the caller's own tenant block, and says only "elsewhere" otherwise: one file may hold several tenants.
- **A written file that is itself an unresolvable symlink can be repaired**: a whole-file write simply replaces the link, and no content is lost. Such a link anywhere else in the tree still blocks the write.
- **What is checked must be what is written**: the container returns the file paths, content hashes, base commit and deployment policy hash it judged; tenant-api compares them under the write lock. On a mismatch it judges once more, and refuses if it still does not match (429 `mismatch`). The bytes written must be exactly the bytes judged.
- **PR mode checks the branch's starting point**: a single write and a batch alike cut the PR branch from the freshest base in their own temporary git worktree, apply, judge, commit and push there; the serving working tree is only ever reset to base. The result after the PR merges into the trunk is outside tenant-api's verdict; customer CI or a merge queue guards it.

## 5. Policy files and policy status

The deployment's policy file and the status endpoint. Why writes are refused while the file is unusable, with no switch to let them through, is in [ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §5.

- **The deployment's policy file** (`--policy`): its `allowed_domains` restrict webhook URL domains, an SSRF control (stopping the service from being used to send requests into the internal network on an attacker's behalf), so it lives outside the tenant repo where someone with write access to the repo cannot loosen it. The Helm chart's `generator.policy` mounts it read-only into both containers (tenant-api checks the hash with it, §4). The customer CI `da-tools init` generates can bring in the same file (GitHub's variable or GitLab's File-type CI variable `DA_TOOLS_POLICY`), so CI sees on the pull request the answer tenant-api will give; this side is not a security control. Setup: [GitOps deployment](../integration/gitops-deployment.en.md#restrict-webhook-domains).
- **Status endpoint**: the generator container reports whether the deployment's policy file is usable, and tenant-api exports it as `tenant_api_policy_available` (0 when the container cannot be reached), which the alert `TenantApiPolicyUnavailable` reads. An error in a policy file inside the repo does not make it 0; that is a generator finding, refused as in §4.

## 6. Versions

Narrowing the version gap:

- tenant-api's chart pins one da-tools version (`generator.image.tag`); the config `da-tools init` generates pins a version too, never `latest`.
- The deployment's policy file can declare `min_generator_version: "X.Y.Z"`: while the generator in the container is older, every write that changes file content gets a 503 (reason `generator_too_old`); the fix is raising the chart's da-tools version. The CLIs that judge receivers with the same `--policy` (`validate-config` and others) refuse to judge too when older. The key is read only from the deployment's policy file.
- tenant-api's `/metrics` passes on the generator container's metrics, among them `da_generator_build_info` with the generator's and da-guard's versions.

## 7. The rules each step settled

The decision of ADR-203 was carried out in steps, and code comments cite the rule a step settled by its number, so the numbers are kept; the table holds the rule of each step that is in force now.

| Step | Rule |
|---|---|
| 0 | `parse-tree`'s judgement is pinned by the fixed corpus `tests/shared/parse_tree_corpus.json` |
| 1 | Routing and policy in tenant-api's writes are judged by the generator container (§3, §4). Checks that are not routing judgement stay in tenant-api: the guard against writing back a masked-secret placeholder, the check that the exporter can read what is written, and the value checks of reserved keys |
| 2 | da-guard does not judge routing and policy and reports "not judged" (exit 4, §9); a CI that runs da-guard runs the generator too |
| 3 | No Go program produces a routing or policy finding ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §11) |
| 4 | The generator and the Python tools read the parse-result JSON and do not parse conf.d themselves; without da-guard they fail (exit 2) and never fall back to parsing |
| 5 | `parse-tree`'s judgement is a shared package under `pkg/`, owned by no single program |
| 6 | The exporter, da-guard and tenant-api's read side load conf.d through this judgement; the exporter does not serve unreadable files. The pre-upgrade checks are in §8 |
| 7 | tenant-api's write bodies and the admin config it reads itself go through this judgement first as well (§2) |
| 8 | The vendored yaml.v3 has no "non-specific tag" patch: a file holding `!` is stopped by steps 6 and 7's judgement before any decoding, so the parser needs no change |
| 9 | Go has one set of file-name rules (`pkg/confdname`); every `parse-tree` mode prints the same per-path index, and Python reads `role` instead of deciding itself whether a path is a config file. When the tree holds a path whose `verdict` is not null, or a file name that is not UTF-8, a tool exits non-zero before writing anything and names it (the file name in escaped form) |
| 10 | The edit primitives are in the shared package `pkg/confedit`; every Python tool that writes conf.d sends only "what to change" to `da-guard write` |
| 11 | No Python code rewrites conf.d with PyYAML. YAML examples in the docs are judged by one inventory (`scripts/tools/_lib_doc_yaml_inventory.py`); the author declares a fence's reader with an attribute (`{.confd}`, `{.k8s}`, `{.alertmanager}`, for example), as the [doc template](../internal/doc-template.md) describes |
| 12 | YAML outside conf.d follows its consumer, with lints holding the boundary (§12) |
| 13 | There is no Python loader imitating yaml.v3 and no migration audit command; what to check before upgrading is in §8 |

## 8. Knowing the impact before upgrading

When upgrading from an old version that read conf.d with PyYAML, every value PyYAML and yaml.v3 read differently changes:

- Unquoted `yes` / `no` / `on` / `off` were booleans and are now strings.
- Spellings such as a key tagged `!!merge` or the non-specific tag `!` (`! "x"`) make the whole file unreadable (the list in §2); the exporter does not serve such files.

Before upgrading, do two things on your own tree with the new tools; how is in [checks before upgrading the platform](../integration/upgrade-and-rollback.en.md#checks-before-upgrading-the-platform):

- **What the new version refuses**: validate your conf.d with the new da-guard. The files it exits 3 on are the ones the new exporter does not serve and the generator and tenant-api refuse (all three use one judgement).
- **Where the output differs**: render the same tree once with the old and once with the new da-tools image and compare the rendered output. It shows where the result changed, not which change of reading caused it.

## 9. da-guard

- When the tree holds what only the generator judges (routing, policy, or `_` keys only the generator reads, judged as in [ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md)), the report says "not judged" and exits 4, so "not judged" and "judged, no problem" can be told apart; a tree without such content exits 0.
- When several exit codes apply, the order is 3 > 1 > 4 (3: a file cannot be read; 1: an error-level finding).
- Exit 3 means there are files the exporter skips whole, including every file `parse-tree` judges unreadable; a `--config-dir` that cannot be listed is exit 3 too, with `.` in `unreadable`. The one definition is the comment at the top of [`main.go`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/cmd/da-guard/main.go), pinned by a contract test. Exit 4's evidence also lists paths this run cannot name while the generator would refuse the whole tree over them (`unreadable_outside_run`): unreadable files outside `--scope`, a directory named like a config file, and so on.
- `--required-fields _routing.*` is an error with exit 2, never a silent no-op.

## 12. YAML outside conf.d

The principle: ask the consumer when you can, otherwise read strictly by the specification ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §12).

| File | Authoritative reader | How Python gets it |
|---|---|---|
| Kubernetes manifest | kubectl (sigs.k8s.io/yaml, YAML 1.1 rules) | `da-crdecode` (the manifest reading) |
| Helm values file | Helm (sigs.k8s.io/yaml) | `da-crdecode --any-shape` |
| Alertmanager config | Alertmanager's own config loader (upstream `config.Load`) | `da-read alertmanager` |
| Prometheus rule file | Prometheus' loader (upstream `rulefmt.Parse`) | `da-read prometheus-rules` |
| Prometheus config (`prometheus.yml`) | Prometheus (upstream `config.Load`) | `da-read prometheus` |
| tenant-api's state records (groups, views, the federation allow-list and its subsets, the AccountID ledger) | tenant-api's parse function for each record | `tenant-api state show` |
| The RBAC config and `_tenant_orgs.yaml` tenant-api reads | Same as above | `tenant-api config check` |
| conf.d examples in the docs | The exporter and the generator | `parse-tree` (through §7 step 11's inventory) |
| Files with no Go consumer (GitHub workflows, the pre-commit config, the mkdocs config, the repo's internal data) | — | The strict reading (the second boundary below) |

**`da-read`**: calls the consumer's own loader and prints the loaded config, keeping only keys the text writes (defaults filled in are not printed). When the loader refuses, or a key the text writes does not match the loaded result, it refuses and names the path. `da-read alertmanager` also refuses what the deployed Alertmanager cannot load but this module's newer YAML library accepts: a quoted `"null"` or `"~"` in a field that is not text. It is a Go module of its own, so the Prometheus and Alertmanager dependencies stay out of the two production components; the Prometheus version it compiles in matches the deployed image, held by a version-pin test. `da-read prometheus` registers every built-in service-discovery config type as Prometheus does (upstream `discovery/install`); otherwise fields such as `kubernetes_sd_configs` would be refused. The cost is a binary of about 82 MB, against about 21 MB without them. vmalert reads the same rule files, but rulefmt is the authority.

**`da-crdecode`'s two readings**: the same conversion (sigs.k8s.io/yaml, documents split as `kubectl apply -f` splits them), differing in what shape each document must have. The output's `reading` field names which one it was, and a Python caller that gets another than the one it wants treats it as unreadable; `differs_from_text` lists, per document, the keys and strings whose reading is not their text.

- **manifest (the default)**: every document must be an object with a `kind`, and its `apiVersion` and `metadata` are decoded with the same library kubectl uses; a list is replaced by its items as kubectl does. Where it is stricter than kubectl: items get the type check too; a list carrying content of its own next to `items` is refused (kubectl drops it without a word); and when any document is refused, nothing of the file is printed.
- **`--any-shape`**: reads YAML that is not a manifest (Helm values, a standalone rule file, a string value in a ConfigMap); it converts and requires no shape. A values file holding only `replicaCount: 1`, for example, is refused by the default reading (it has no `kind`) and read by `--any-shape`.

**`tenant-api state show` and `config check`**: tenant-api's own subcommands, calling the same parse functions the server uses. `state show` reads the state store the server is configured with, or a backup with `--from`; every record has exactly one of `record` (the decoded result) or `problem`. `config check --kind rbac|tenant-orgs` judges an RBAC config or a `_tenant_orgs.yaml`. A record a Python tool uses that carries a `problem` counts as undetermined, never as empty.

tenant-api's settings are passed as `TA_*` environment variables (the helm chart does not pass them as command-line arguments), so running these two subcommands in the pod with `kubectl exec` reads the server's settings. A `TA_*` variable this version does not know is a usage error and refuses the start (exit 2): otherwise a setting passed by a chart newer than the image would silently have no effect.

**The first boundary: Python must not read a file with a Go consumer through PyYAML.** `tests/shared/test_yaml_reader_boundary.py` parses Python's syntax tree to find every call to a YAML parser; each call site must be on the allow-list (`tests/shared/_yaml_reader_baseline.py`) with its reason, and the allow-list takes only readers with no Go consumer.

**The second boundary: Python reads YAML one way only, the specification's — the keys of a mapping must be unique.** The one reading is `_lib_yaml_strict`, which refuses a repeated key; PyYAML by default keeps the last one without a word. `tests/shared/test_yaml_strict_only.py` holds this, with no list of exceptions; only tests are not scanned, because they read fixtures they wrote.

## Acceptance conditions and the tests that hold them

These conditions are not negotiable:

- No reader may be looser than the generator. tenant-api's write criterion is the generator's own result (§4), so this holds by definition.
- "Unreadable" is a closed list, and every `kind` has at least one row in the fixed corpus `tests/shared/parse_tree_corpus.json`.
- For any file, every Go reader reaches the same "unreadable" verdict: the same set of spellings runs in the exporter (`config_parse_refused_test.go`), da-guard (`cmd/da-guard/parse_verdict_exit_test.go`) and `pkg/config/parse_verdict_test.go`.
- When a program of the judgement faults, the answer can only be a 503 `tool_fault` or a refusal without a verdict, never a pass or findings (`tests/ops/test_gsvc_tool_fault_matrix.py`); the deadline and the memory limit refuse only that write (`tests/ops/test_generator_service.py`).
- `da-guard write` changes only what it edits and writes nothing when refused (`cmd/da-guard/write_test.go`).

## Implementation locations

| Term in this page | Code |
|---|---|
| `parse-tree`'s judgement | `components/threshold-exporter/app/pkg/parsetree`; the da-guard subcommand in `cmd/da-guard/parse_tree.go`, `parse_tree_list.go` |
| Go's file-name rules | `pkg/confdname` |
| Edit primitives and the merge invariant | `pkg/confedit` (`Verify`); `da-guard write` in `cmd/da-guard/write.go` |
| Python reading `parse-tree` | `scripts/tools/_lib_parse_tree.py`; sending writes `scripts/tools/_lib_confedit.py` |
| The generator container | `scripts/tools/ops/generator_service.py`, `_gsvc_child.py`; tenant-api's caller `components/tenant-api/internal/generator` |
| tenant-api's entry to the shared judgement | `Judge` in `internal/confd/verdict.go` |
| tenant-api's `state show` / `config check` | `components/tenant-api/cmd/server/state_cmd.go`, `config_cmd.go`; the Python reader `scripts/tools/_lib_tenant_state.py` |
| `da-crdecode`, `da-read` | `components/threshold-exporter/app/cmd/da-crdecode`, `components/da-read` |
| The vendored yaml.v3 | `components/threshold-exporter/app/third_party/yaml.v3` (described in `README.md` beside it) |
