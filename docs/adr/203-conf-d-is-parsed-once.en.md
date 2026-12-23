---
title: "ADR-203: conf.d Is Parsed Once — Go Reads the YAML, the Generator Judges Routing and Policy"
tags: [adr, config, routing, domain-policy, tenant-api, security]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-203: conf.d Is Parsed Once — Go Reads the YAML, the Generator Judges Routing and Policy

> **Language / 語言：** [中文](./203-conf-d-is-parsed-once.md) | **English (Current)**

## Status

**Accepted** (2026-10-09)

## Decision

**A conf.d (the tenant config directory) is read by one YAML parser only: Go's yaml.v3.** Any other program that needs to know what a file says reads the JSON Go prints instead of parsing it. The semantics have one implementation each, too: routing, domain policy and the tenant list are judged by the route generator (Python); thresholds and the values the exporter actually serves are judged by the exporter (Go).

1. **Only Go parses YAML.** `da-guard parse-tree` reads a whole conf.d into one JSON; the Python tools (the route generator included) read that JSON (§2).
2. **The Go side has one judgement.** The exporter, tenant-api and da-guard all load conf.d through the same package; a file it judges unreadable is refused by all three (§2).
3. **conf.d has one writer.** Rewriting and creating files are both done by `da-guard write`; Python tools only send "what to change" (§2).
4. **tenant-api asks the generator before every write that changes file content.** The tenant-api pod has a generator container; a write lands only when the whole tree after it passes the generator's `--validate --strict` (§3, §4). When the generator container or the deployment's policy file is unavailable, the write gets a 503; there is no switch that lets it through (§5).
5. **YAML outside conf.d: its consumer's reader when it can be called, otherwise a strict reading by the YAML specification** (§12).

Example. In this tenant file neither the key `010` nor the value `yes` is quoted:

```yaml {.confd .expect-invalid}
# t010.yaml
tenants:
  010:
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
        send_resolved: yes
      group_wait: 30s
```

The `files` that `da-guard parse-tree --config-dir conf.d` prints (excerpt):

```json
{"t010.yaml": {"tenants": {"010": {"_routing": {
  "group_wait": {"text": "30s", "tag": "!!str", "value": "30s"},
  "receiver": {
    "api_url": {"secret": {"key": {"text": "slack-api-url", "tag": "!!str", "value": "slack-api-url"}}},
    "send_resolved": {"text": "yes", "tag": "!!str", "value": "yes"},
    "type": {"text": "slack", "tag": "!!str", "value": "slack"}}}}}}}
```

The tenant id is the string `"010"` and `send_resolved` is the string `"yes"` (PyYAML would read the octal integer 8 and the boolean `True`). The generator, the exporter and tenant-api all see this one reading.

### 1. Who parses what

| Layer | The one implementation | How other tools get it |
|---|---|---|
| YAML syntax: which files are selected, what each holds, which cannot be read | Go's `parse-tree` package (yaml.v3) | Python reads `da-guard parse-tree`'s JSON; the exporter, tenant-api and da-guard call the same package in process |
| conf.d file-name rules (which names are tenant files, which tenant id a name maps to) | Go (one implementation) | Python reads `parse-tree`'s per-path index |
| Writing conf.d: rewriting existing files, creating new ones | Go (`da-guard write`) | Python tools send "what to change" |
| Semantics of routing (`_routing_defaults`, `routing_profiles`, a tenant's `_routing`), domain policy, the tenant list | The route generator (Python) | Read the findings it prints (each problem it reports) and the generator container's status endpoint (§5) |
| Thresholds and the values the exporter actually serves | The exporter (Go) | Read the JSON of `da-guard served-values` / `effective` |
| YAML outside conf.d that another program reads | That consumer | Its reading, when its reader can be called; otherwise a strict reading by the specification (§12) |

### 2. The parse-result JSON

`da-guard parse-tree` can read a whole tree, judge a file not yet on disk, list files without reading their content, or classify by name only (a ConfigMap's keys, for example); all four modes print the same kind of document. The commands and every field are in [the guard section of the CLI reference](../cli-reference.en.md#guard).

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

Anything outside the list is read as yaml.v3 reads it, including spellings PyYAML refuses, such as one anchor name defined twice or a TAB after a colon (the reason is under "Alternatives considered").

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
- A tenant-api write whose body is judged unreadable gets a 400 whose text names the `kind`. When the original a whole-file write would replace has the one-tenant-per-file shape but is unreadable (it holds a `!!binary` value, say), only a platform administrator can replace it ([ADR-305](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md) §7); a file not recognizable as that shape, such as one with a syntax error or several documents, gets a 409 `TENANT_GIT_MANAGED` for everyone and is fixed in Git.
- The admin config tenant-api reads itself (`_tenant_orgs.yaml`, the RBAC config, groups, views, the federation allow-list and its subsets, the AccountID ledger) is judged first too. When unreadable it gets that reader's parse-failure handling, never "an empty file": these are mostly inputs at an authorization boundary, and an empty RBAC is a different authorization, not "no config". A failed hot reload of the RBAC config, for example, keeps the previous one.
- da-guard exits 3 on these files (§9).

**How the Python side gets it**: by running da-guard and reading JSON (`scripts/tools/_lib_parse_tree.py`). When any entry of the whole tree's index has a non-null `verdict`, the tool names those paths and exits 2 before writing anything.

**Writing conf.d files: Go is the only writer.** Python tools decide "what to change" and hand it to `da-guard write`:

- One call is one batch, judged once and written only when all of it passes. What is judged is the whole tree after the write: each file must read back as expected, and the write must not make the tree worse (another file losing its reader, or a new error in da-guard's validation, for example); a problem already present elsewhere does not block an unrelated write.
- A rewrite replaces only the edited nodes; every other node and comment is written back as it was (§4's merge invariant applies too). A whole replacement does not read the old file, so it can also repair a file `parse-tree` cannot read.
- A delete can carry the precondition "this file declares exactly these tenants"; when it does not hold, the whole batch is not written.

The output takes yaml.v3's style: blank lines may collapse, and the alignment of trailing comments and the quoting of written values change.

**Scope**: this section covers conf.d only; other YAML is §12. The portal's in-browser tools parse with js-yaml for preview only; their result is never what lets a write or a CI run through.

### 3. How it runs (tenant-api)

**The tenant-api pod has a generator container (the da-tools image, `da-tools generator-service`), and tenant-api asks it before every write.**

In the container a resident process fetches files from git and caches each file's parse result across requests; each judgement runs in a child it forks (a copy of the process made by the operating system, which inherits the cache directly), finishing within a memory limit and a judgement deadline, one at a time. Trouble in the child refuses only that write; only trouble in the resident process makes the container unavailable.

- **Communication**: HTTP/1.1 over a Unix socket in a directory the pod shares, no network port.
- **Cache**: the key is (the SHA-256 of the file content, the parse mode); changing the content changes the key, so stale content is never read. Not git's blob SHA: SHA-1 collisions can be crafted, letting the parse result of refused content be used to judge other content. Content in the latest base commit's tree is always kept; other content (e.g. from a refused write) has a total cap, least recently used dropped first. The cache holds content only; which files are selected and whether they can be read is recomputed for every judgement, and the deployment's policy file, not being in git, is re-read every time.
- **Whether the cache stays**: the cache holds Go's output, not a second reader, so keeping it is a performance decision. The condition for dropping it: in one full judgement of a 5000-tenant tree without the cache, every program peaks at no more than 75% of the child's memory limit, and the judgement takes no more than half the deadline. Measured with `scripts/tools/dx/measure_judgement_budget.py --count 5000`, the condition does not hold, so the cache stays.
- **Deadlines**: one request's total deadline is tenant-api's HTTP write timeout (`--write-timeout`, default 30 seconds); waiting for the write lock, asking the generator, re-judging and committing all fit inside it. tenant-api passes the time left with every call; the container's judgement deadline is the smaller of "20 seconds" and "the time left minus 5 seconds", queueing included; the 5 seconds cover delivering the response and tenant-api's check and commit. When it expires, the child's whole process group is ended and the resident process answers "refusing that write".
- **Resources**: the container's request equals its limit (512Mi, 1 CPU). Each judgement child and each Go program it starts is held to `RLIMIT_DATA` 192 MiB (Linux's limit on one process's writable memory; the inherited cache counts); at most one of each runs at a time, and with roughly 80 for the resident process that is under 512. Not an address-space limit (`RLIMIT_AS`): the Go runtime reserves a lot of virtual address space at start, and a low limit keeps the programs from starting.
- **As the tenant count grows**: the cache grows with it, and once the cache plus one judgement no longer fit the child's limit, every write is refused with reason `memory`. `GeneratorJudgementMemoryNearLimit` alerts first, when use passes 80% of the limit; the fix is raising `--memory-limit-bytes` together with helm's `generator.resources`. How many tenants the defaults support is `SUPPORTED_TENANTS` in `generator_service.py`; `GeneratorTreeNearSupportedSize` alerts when the tree gets close.

**Where "refusing that write" ends and "the container is unavailable" begins**: when the resident process answers and the answer names this write's result, it is "refusing that write", and the container stays available; counting these as an unavailable container would let one write turn every later write into a 503.

| Case | What tenant-api returns |
|---|---|
| The generator has a blocking finding | 422 `GENERATOR_FINDINGS` |
| The child exceeds its memory limit, the output is incomplete, the files this write produces are too large, git attributes would commit other bytes than the ones judged | 422 `GENERATOR_REJECTED` (reason `memory`, `incomplete`, `too_large`, `normalized` and so on); resending the same write does not get past it |
| The judgement deadline expires, the container is busy, the git read fails, a re-judgement still does not match, too little time is left to judge or to re-judge | 429 `GENERATOR_BUSY` (reason `deadline`, `busy`, `git_read`, `mismatch`, `no_time`); may be resent later |
| The generator passed, but the key verdict ([ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.en.md) §5) did not complete | reason `key_verdict_*`: out of time (`key_verdict_no_time`, `key_verdict_deadline`) is 429 `GENERATOR_BUSY`, the rest (`key_verdict_memory`, `key_verdict_error`, `key_verdict_platform_file`) 422 `GENERATOR_REJECTED` |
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

### 4. How writes are validated

**After the write, the generator checks the whole tree; the write lands only if everything passes.**

- **Criterion**: the generator container puts the new content in place of the files being written and runs `--validate --strict` on the whole tree after the write; exit 0 and only then is it written. The criterion is the generator's own result, so tenant-api is never looser than the generator in its container.
- **Which writes are checked**: every write that changes file content, including one that changes only thresholds; Go does not decide whether routing was touched.
- **Error response**: lists the findings the generator reports, those about the written files first, marking which already existed before the write. This affects the message only, not the verdict.
- **Batches**: one request, one commit, all or nothing; synchronous and asynchronous batches follow the same rule. Each batch is applied, judged and committed in its own temporary git worktree, then the branch ref is advanced and the serving working tree updated; if advancing is interrupted, the batch's paths are reset to the branch's content at the next start or before the next write. Readers never see content that was never committed.
- **Merging a batch patch (`PUT …/custom-alerts` likewise)**: Go reads the file, applies the change and writes it back, and the merged content is always checked. The merge must satisfy an invariant, or it is refused with `TENANT_CONFIG_NOT_LOADABLE` (`config_error` `not_round_trippable`): parse both the original and the merged result into yaml.v3 node trees; outside what this edit replaces, every node must write out the same. The same characters mean the same thing to every reader, so this criterion does not depend on any reader.
  - Values a batch patch writes are always strings and double-quoted, so no reader takes them for a time, a number or a boolean; a batch cannot write `_custom_alerts` (400). `PUT …/custom-alerts` double-quotes the strings it writes too, except one that holds a line break and reads back as itself when written as a literal block (`|`): that one is written as a literal block, so a diff shows it line by line; numbers and booleans are written as their type.
  - The error names the path of the first difference only inside the caller's own tenant block, and says only "elsewhere" otherwise: one file may hold several tenants.
- **A written file that is itself an unresolvable symlink can be repaired**: a whole-file write simply replaces the link, and no content is lost. Such a link anywhere else in the tree still blocks the write.
- **What is checked must be what is written**: the container returns the file paths, content hashes, base commit and deployment policy hash it judged; tenant-api compares them under the write lock. On a mismatch it judges once more, and refuses if it still does not match (429 `mismatch`). The bytes written must be exactly the bytes judged.
- **PR mode checks the branch's starting point**: a single write and a batch alike cut the PR branch from the freshest base in their own temporary git worktree, apply, judge, commit and push there; the serving working tree is only ever reset to base. The result after the PR merges into the trunk is outside tenant-api's verdict; customer CI or a merge queue guards it.

**Cost**: while anything in the tree blocks, every write through tenant-api is refused until it is fixed. When the problem is in one tenant file that tenant-api can write (§2) and fixing it makes the whole tree pass, it can be fixed through tenant-api; otherwise (a platform file, several tenants in violation at once) through git. When customer CI uses the same da-tools version with the same deployment policy file, a change that turns the tree red never reaches the trunk.

### 5. Policy files and policy status

**The deployment's policy file is mounted into the generator container; when it is unusable, writes are refused.**

- **The deployment's policy file** (`--policy`): its `allowed_domains` restrict webhook URL domains, an SSRF control (stopping the service from being used to send requests into the internal network on an attacker's behalf), so it lives outside the tenant repo where someone with write access to the repo cannot loosen it. The Helm chart's `generator.policy` mounts it read-only into both containers (tenant-api checks the hash with it, §4). The customer CI `da-tools init` generates can bring in the same file (GitHub's variable or GitLab's File-type CI variable `DA_TOOLS_POLICY`), so CI sees on the pull request the answer tenant-api will give; this side is not a security control. Setup: [GitOps CI/CD Integration Guide §2.5](../scenarios/gitops-ci-integration.en.md#25-bringing-in-the-deployment-policy-file-da_tools_policy).
- **Status endpoint**: the generator container reports whether the deployment's policy file is usable, and tenant-api exports it as `tenant_api_policy_available` (0 when the container cannot be reached), which the alert `TenantApiPolicyUnavailable` reads. An error in a policy file inside the repo does not make it 0; that is a generator finding, refused as in §4.
- **No switch to let writes through**: while the deployment's policy file or the generator container is unavailable, every write that changes file content gets a 503 (`POLICY_UNAVAILABLE` or `VALIDATOR_UNAVAILABLE`, §3). Users who can send writes can affect whether the container is available, and falling back to a looser judgement would let the requester pick its own judge.
- **No tidied config JSON is produced**: no program needs to read it.

### 6. Versions

Which da-tools version a customer's CI uses has nothing to do with tenant-api, so "exactly matching the customer's CI" is impossible. What can be guaranteed: **tenant-api is never looser than the generator in its container**. da-guard and the generator are in the same da-tools image, so their versions are decided together.

When the two sides differ, either side refusing keeps the config out of Alertmanager, so no violating config gets through; the cost is that the two verdicts may disagree.

This does not cover the platform-default thresholds: their values are compiled into the readers ([ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md) §11), so when the checkers (da-guard in CI, tenant-api) are newer than the running exporter, a tree relying on built-in values passes the checker while the exporter does not serve those rows. That lets something through; whether the two sides agree shows in whether the digests of their built-in tables match.

Narrowing the version gap:

- tenant-api's chart pins one da-tools version (`generator.image.tag`); the config `da-tools init` generates pins a version too, never `latest`.
- The deployment's policy file can declare `min_generator_version: "X.Y.Z"`: while the generator in the container is older, every write that changes file content gets a 503 (reason `generator_too_old`); the fix is raising the chart's da-tools version. The CLIs that judge receivers with the same `--policy` (`validate-config` and others) refuse to judge too when older. The key is read only from the deployment's policy file.
- tenant-api's `/metrics` passes on the generator container's metrics, among them `da_generator_build_info` with the generator's and da-guard's versions.

### 7. The rules each step settled

This decision was carried out in steps, and code comments cite the rule a step settled by its number, so the numbers are kept; the table holds the rule of each step that is in force now.

| Step | Rule |
|---|---|
| 0 | `parse-tree`'s judgement is pinned by the fixed corpus `tests/shared/parse_tree_corpus.json` |
| 1 | Routing and policy in tenant-api's writes are judged by the generator container (§3, §4). Checks that are not routing judgement stay in tenant-api: the guard against writing back a masked-secret placeholder, the check that the exporter can read what is written, and the value checks of reserved keys |
| 2 | da-guard does not judge routing and policy and reports "not judged" (exit 4, §9); a CI that runs da-guard runs the generator too |
| 3 | No Go program produces a routing or policy finding (§11) |
| 4 | The generator and the Python tools read the parse-result JSON and do not parse conf.d themselves; without da-guard they fail (exit 2) and never fall back to parsing |
| 5 | `parse-tree`'s judgement is a shared package under `pkg/`, owned by no single program |
| 6 | The exporter, da-guard and tenant-api's read side load conf.d through this judgement; the exporter does not serve unreadable files. The pre-upgrade checks are in §8 |
| 7 | tenant-api's write bodies and the admin config it reads itself go through this judgement first as well (§2) |
| 8 | The vendored yaml.v3 has no "non-specific tag" patch: a file holding `!` is stopped by steps 6 and 7's judgement before any decoding, so the parser needs no change |
| 9 | Go has one set of file-name rules (`pkg/confdname`); every `parse-tree` mode prints the same per-path index, and Python reads `role` instead of deciding itself whether a path is a config file. When the tree holds a path whose `verdict` is not null, or a file name that is not UTF-8, a tool exits non-zero before writing anything and names it (the file name in escaped form) |
| 10 | The edit primitives are in the shared package `pkg/confedit`; every Python tool that writes conf.d sends only "what to change" to `da-guard write` |
| 11 | No Python code rewrites conf.d with PyYAML. YAML examples in the docs are judged by one inventory (`scripts/tools/_lib_doc_yaml_inventory.py`); the author declares a fence's reader with an attribute (`{.confd}`, `{.k8s}`, `{.alertmanager}`, for example), as the [doc template](../internal/doc-template.md) describes |
| 12 | YAML outside conf.d follows its consumer, with lints holding the boundary (§12) |
| 13 | There is no Python loader imitating yaml.v3 and no migration audit command; the pre-upgrade checks are in the incremental migration playbook (§8) |

### 8. Knowing the impact before upgrading

When upgrading from an old version that read conf.d with PyYAML, every value the two parsers read differently changes:

- Unquoted `yes` / `no` / `on` / `off` were booleans and are now strings.
- Spellings such as a key tagged `!!merge` or the non-specific tag `!` (`! "x"`) make the whole file unreadable (the list in §2); the exporter does not serve such files.

Before upgrading, do two things on your own tree with the new tools; how is in the [incremental migration playbook](../scenarios/incremental-migration-playbook.en.md), "Checks before upgrading the platform":

- **What the new version refuses**: validate your conf.d with the new da-guard. The files it exits 3 on are the ones the new exporter does not serve and the generator and tenant-api refuse (all three use one judgement).
- **Where the output differs**: render the same tree once with the old and once with the new da-tools image and compare the rendered output. It shows where the result changed, not which change of reading caused it.

There is no audit command that simulates the old reading: it would have to imitate a parser in Python once more, and the two checks above already answer what a customer asks.

### 9. da-guard

da-guard judges thresholds, not routing and policy; those are the business of the generator's `--validate --strict`.

- When the tree holds what only the generator judges (routing, policy, or `_` keys only the generator reads, judged as in [ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.en.md)), the report says "not judged" and exits 4, so "not judged" and "judged, no problem" can be told apart; a tree without such content exits 0.
- When several exit codes apply, the order is 3 > 1 > 4 (3: a file cannot be read; 1: an error-level finding).
- The one definition of what exit 3 covers is [the guard section of the CLI reference](../cli-reference.en.md#guard), including every file `parse-tree` judges unreadable. Exit 4's evidence also lists paths this run cannot name while the generator would refuse the whole tree over them (`unreadable_outside_run`): unreadable files outside `--scope`, a directory named like a config file, and so on.
- `--required-fields _routing.*` is an error with exit 2, never a silent no-op.
- No flag lets CI declare "routing already judged": the customer CI `da-tools init` generates already runs `generate-routes --validate --strict`; a CI that runs only da-guard needs to add that step.

### 10. tenant-api read endpoints

- No GET endpoint returns routing as the generator renders it. When someone needs it, `GET /tenants/{id}/routing` is added, its content produced by the generator container.
- The `_routing` in the `/effective` response is the raw key as the exporter merges it, not rendered routing.

### 11. Code that must not come back

None of the following exists any more, and none may be added back, or there would again be a second reader or a second judgement:

- Go code imitating PyYAML's reading, or imitating the generator's semantics (routing and policy judgement). That includes tenant-api: it does not judge receivers, matchers, `group_by` or domain policy itself.
- Python loaders imitating yaml.v3, file-selection rules, name predicates, and code that rewrites conf.d with PyYAML.
- A second set of file-name rules in Go.
- Patches to the vendored yaml.v3 that imitate another parser; nor is a patch carried for a fix upstream already has (merging an unhashable key, for example).

CI lists the users of the Go packages and patches involved against the declaration table `tests/shared/phase2_deletion_scope.json` and goes red when they disagree.

Two things look similar but are kept on purpose:

- Go's list of receiver types (`pkg/receiverspec`): the exporter uses it only to check that a receiver type exists, not to judge the content.
- The vendored yaml.v3 patch to duplicate-key checking (a hash table instead of pairwise comparison in large mappings): it guards against a denial of service by a huge number of keys, not an imitation of another parser.

### 12. YAML outside conf.d: ask its consumer when you can, otherwise read strictly by the specification

A YAML file means what the program that reads it and acts on it takes it to mean. When that consumer's reader can be called, the Python tools ask it; neither PyYAML nor yaml.v3 is the authoritative reader of these files. A file with no reader to call is read strictly by the YAML specification, without copying where a consumer is looser than the specification.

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

Example: in an Alertmanager config, `match: {tenant: 010}` is the string `"010"` to `da-read alertmanager` (Alertmanager decodes it into a string field with yaml.v2, taking the text); the same text read the Kubernetes way is the number 8 (YAML 1.1 reads a number starting with 0 as octal). So first ask who reads the file.

**`da-read`**: calls the consumer's own loader and prints the loaded config, keeping only keys the text writes (defaults filled in are not printed). When the loader refuses, or a key the text writes does not match the loaded result, it refuses and names the path. It is a Go module of its own, so the Prometheus and Alertmanager dependencies stay out of the two production components; the Prometheus version it compiles in matches the deployed image, held by a version-pin test. `da-read prometheus` registers every built-in service-discovery config type as Prometheus does (upstream `discovery/install`); otherwise fields such as `kubernetes_sd_configs` would be refused. The cost is a binary of about 82 MB, against about 21 MB without them. vmalert reads the same rule files, but rulefmt is the authority.

**`da-crdecode`'s two readings**: the same conversion (sigs.k8s.io/yaml, documents split as `kubectl apply -f` splits them), differing in what shape each document must have. The output's `reading` field names which one it was, and a Python caller that gets another than the one it wants treats it as unreadable; `differs_from_text` lists, per document, the keys and strings whose reading is not their text.

- **manifest (the default)**: every document must be an object with a `kind`, and its `apiVersion` and `metadata` are decoded with the same library kubectl uses; a list is replaced by its items as kubectl does. Where it is stricter than kubectl: items get the type check too; a list carrying content of its own next to `items` is refused (kubectl drops it without a word); and when any document is refused, nothing of the file is printed.
- **`--any-shape`**: reads YAML that is not a manifest (Helm values, a standalone rule file, a string value in a ConfigMap); it converts and requires no shape. A values file holding only `replicaCount: 1`, for example, is refused by the default reading (it has no `kind`) and read by `--any-shape`.

**`tenant-api state show` and `config check`**: tenant-api's own subcommands, calling the same parse functions the server uses. `state show` reads the state store the server is configured with, or a backup with `--from`; every record has exactly one of `record` (the decoded result) or `problem`. `config check --kind rbac|tenant-orgs` judges an RBAC config or a `_tenant_orgs.yaml`. A record a Python tool uses that carries a `problem` counts as undetermined, never as empty.

tenant-api's settings are passed as `TA_*` environment variables (the helm chart does not pass them as command-line arguments), so running these two subcommands in the pod with `kubectl exec` reads the server's settings. A `TA_*` variable this version does not know is a usage error and refuses the start (exit 2): otherwise a setting passed by a chart newer than the image would silently have no effect.

**The first boundary: Python must not read a file with a Go consumer through PyYAML.** `tests/shared/test_yaml_reader_boundary.py` parses Python's syntax tree to find every call to a YAML parser; each call site must be on the allow-list (`tests/shared/_yaml_reader_baseline.py`) with its reason, and the allow-list takes only readers with no Go consumer.

**The second boundary: Python reads YAML one way only, the specification's — the keys of a mapping must be unique.** The one reading is `_lib_yaml_strict`, which refuses a repeated key; PyYAML by default keeps the last one without a word. `tests/shared/test_yaml_strict_only.py` holds this, with no list of exceptions; only tests are not scanned, because they read fixtures they wrote. Customer files are no exception: even when the consumer keeps the last key (GitLab reading `.gitlab-ci.yml`, for one), a repeated key is an error reported to the customer to fix.

## Background

The same conf.d used to be read twice, by two YAML parsers: yaml.v3 on the Go side (the exporter, tenant-api, da-guard) and PyYAML on the Python side (the route generator and the tools). The two often read the same file differently:

| Spelling | PyYAML | yaml.v3 |
|---|---|---|
| A key tagged `!!merge` (`!!merge q: {receiver: …}`) | merged into the enclosing mapping | an ordinary key `q` |
| `send_resolved: yes`, `on`, `off` | boolean | string |
| `a: "x\/y"` (`\/` in a quoted string) | `x/y` | the whole file unreadable |
| `a:` followed by a TAB and then the value (`a:<TAB>"v"`) | the whole file unreadable | read normally |
| More than one document in a file | `safe_load`: the whole file unreadable | only the first read, the rest silently ignored |

The first row had the worst consequence: when a tenant wrote a receiver this way in `_routing`, the generator saw a receiver domain policy forbids and reported an error, while the Go side did not see it and judged the config compliant. One file, two tools, opposite conclusions — and the side letting it through was Go.

Aligning the two means one side rewriting every path of the other's parser in its own language. Each fix exposes another gap next to it; feeding random input to both and comparing finds gaps but cannot prove the two equal. Converging the semantics on the generator alone is not enough either: the syntax-level gaps remain. Even the Go side alone can have more than one judgement: an exporter decoding with yaml.v3 directly would read more than one document in a file, `!!binary` or a BOM mid-file, spellings `parse-tree` judges unreadable.

The root of the problem is "two parsers each read once, and the results must be identical". The only approach that needs no proof of equality is keeping one parser.

## Consequences and known limits

**What users and operators take on**:

- The exporter does not serve files `parse-tree` judges unreadable, and the alerts of the tenants in them stop. The only mitigations are §8's pre-upgrade checks and the metrics and logs; there is no "read as before" switch.
- Tools writing conf.d print through yaml.v3, so customers' diffs show formatting changes unrelated to the edit (§2).
- Python tools reading conf.d need da-guard: the da-tools image ships it; the tools look for `$DA_GUARD_BINARY` and then `PATH`; local pre-commit hooks build `.build/da-guard` with Go when `DA_GUARD_BINARY` is unset. When it can be neither found nor built, the tool fails and says why, never falling back to parsing itself.
- tenant-api requires git; while the generator container or the deployment's policy file is unavailable (§5), or anything in the tree blocks (§4), writes through tenant-api are refused.
- A CI that runs only da-guard does not cover routing and policy (§9).

**Non-negotiable acceptance conditions**, and the tests that hold them:

- No reader may be looser than the generator. tenant-api's write criterion is the generator's own result (§4), so this holds by definition.
- "Unreadable" is a closed list, and every `kind` has at least one row in the fixed corpus `tests/shared/parse_tree_corpus.json`.
- For any file, every Go reader reaches the same "unreadable" verdict: the same set of spellings runs in the exporter (`config_parse_refused_test.go`), da-guard (`cmd/da-guard/parse_verdict_exit_test.go`) and `pkg/config/parse_verdict_test.go`.
- When a program of the judgement faults, the answer can only be a 503 `tool_fault` or a refusal without a verdict, never a pass or findings (`tests/ops/test_gsvc_tool_fault_matrix.py`); the deadline and the memory limit refuse only that write (`tests/ops/test_generator_service.py`).
- `da-guard write` changes only what it edits and writes nothing when refused (`cmd/da-guard/write_test.go`).

**Known limits**:

- **Cost of judging**: every file is judged once more before decoding. The exporter keeps verdicts by the SHA-256 of the file content, up to 8,192 entries, dropping the whole set when full; more distinct contents than that only make it slower, with the verdicts unaffected.
- **Getting state needs tenant-api itself**: online, one must be able to `kubectl exec` into the tenant-api pod; offline, to run the deployed tenant-api image with docker to read a backup. At a site with neither, `offboard_tenant` can run only with `--skip-state-check`. Only when a site reports this is a separate binary calling the same parse functions built into da-tools.
- **Rebasing yaml.v3**: compare the old and new base's readings on the fixed corpus before upgrading.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep each side imitating the other | Each fix exposes another gap; comparison finds gaps but cannot prove equality ("Background") |
| Restrict conf.d to spellings both parsers must read the same way | With values quoted and no advanced features, the two still read differently; such a subset can only be sampled, not defined |
| Parse YAML in Python only, Go reading Python's JSON | The exporter is a runtime component; depending on Python would put a Python runtime in every exporter pod |
| `parse-tree` refuses everything PyYAML refuses | That means rewriting every PyYAML check in Go, Go imitating another parser again |
| The generator refuses aliases, merge keys and explicit tags | The reason was narrowing the gap between two parsers; with one parser there is no gap to narrow, yet customers would have to rewrite existing files |
| The exporter only observes and does not refuse unreadable files | That keeps two judgements, and a file could still be served by the exporter and refused by the generator |
| On a write, look only at the findings that belong to it (per-write attribution) | The generator's validation short-circuits, so a neighbor's violation hides the written file's problem; the finding of a broken platform file belongs to no write |
| Compare only which error messages are new after the write | A tenant already in violation rewriting its config produces the very message the base has, and the difference lets it through |
| Do not block when the rendered result before and after is the same | It misses: adding an empty value to `group_by` adds a blocking finding while the rendered result is unchanged |
| Judge in the resident process, without forking a child | One oversized or malicious write could bring down the resident process, turning every later write into a 503 |
| Fall back to Go's judgement when the container is unavailable, or a let-through switch | Whoever can send writes can affect whether the container is available, which would let the requester pick its own judge |
| Readiness looks only at whether the last judgement met a tool fault | Before the first judgement it would always report ready, even with a program missing |
| Run old and new judgements side by side and compare, or switch between them | Two judgements and a divergence catalog to maintain, while Go's judgement was known to be looser, so keeping it bought nothing |
| Read all YAML with yaml.v3 | The wrong dialect for Kubernetes manifests: kubectl follows YAML 1.1, and `name: no` is `false` in kubectl but `"no"` in yaml.v3 |
| Draw the boundary at `import yaml` | Too wide (a file that only reads GitHub workflows would be blocked), and a wrapper function bypasses it; an AST lint finds the call sites instead |
| Python reads `parse-tree`'s result and derives tenant-api's state records itself | Python would have to rewrite the conversion by field type and every record's refusal rules, and the two readings would drift apart |
| Commit a tidied copy of the policy into git | Covers policy only, while routing is still parsed by both sides; a forgotten regeneration keeps the old policy in use |
| Port Python's routing and policy semantics to Go in full | Another implementation of the semantics; considered only if the cost of a container were unacceptable |
| The write API accepts only JSON | Solves only tenant-api's writes; customers' hand-written YAML is still parsed in CI and the exporter |

## Implementation locations

| Term in this ADR | Code |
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

## Related

- [ADR-304 tenant-api write plane: the single-writer invariant](./304-tenant-api-has-exactly-one-writer.en.md)
- [ADR-204 config-diff compares the rendered output](./204-config-diff-compares-rendered-output.en.md)
- [ADR-205 keys no reader reads are judged by measurement](./205-keys-no-reader-reads-are-judged-by-measurement.en.md)
- Design discussion and measurements: [#2766](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2766)
- Industry practice: leave validation to the authority, as in [Kubernetes server-side dry-run](https://kubernetes.io/blog/2019/01/14/apiserver-dry-run-and-kubectl-diff/); put the parsing tool in the user's pod, as in [Argo CD Config Management Plugins](https://argo-cd.readthedocs.io/en/stable/operator-manual/config-management-plugins/); refuse rather than let through when the validator fails, as in [Kyverno policy settings](https://kyverno.io/docs/writing-policies/policy-settings/).
