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

## Decision in brief

**A conf.d (the tenant config directory) is read by one YAML parser only: Go's yaml.v3.** Any other program that needs to know what a file says reads the JSON Go prints instead of parsing it. The semantics have one implementation each, too: routing, domain policy and the tenant list are judged by the route generator (Python); thresholds and the values the exporter actually serves are judged by the exporter (Go).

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

Aligning the two means one side rewriting every path of the other's parser in its own language. Each fix exposes another gap next to it; feeding random input to both and comparing finds gaps but cannot prove the two equal. Converging the semantics on the generator alone is not enough either: the syntax-level gaps remain. Even the Go side alone can have more than one judgement: an exporter decoding with yaml.v3 directly would read more than one document in a file, `!!binary` or a BOM mid-file, spellings the shared parsing package (which this decision puts in front of every Go reader; `da-guard parse-tree` is its command line) judges unreadable.

The root of the problem is "two parsers each read once, and the results must be identical". The only approach that needs no proof of equality is keeping one parser.

## Decision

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

`da-guard parse-tree` reads a whole conf.d into one JSON that says what each path is, whether it can be read, and what it holds. The fields, the full list of what is unreadable, and what each reader does about it are in [the conf.d reading and writing specification §2](../design/conf-d-reading-and-writing.en.md#2-the-parse-result-json).

- **Content comes as source text and type, with no guessing for the reader.** Every value carries its source text, its type and its converted value; the semantic layer judges only by these, never by the loose conversion of decoding into a typed Go field.
- **"Unreadable" is a closed list**, holding only spellings the readers could read with different meanings, such as several documents in one file or a key repeated in one mapping. Anything outside the list is read as yaml.v3 reads it.
- **The Go readers follow this judgement too.** The exporter does not serve an unreadable tenant file, and other tenants are unaffected; an unreadable platform file (`_defaults`, for example) is skipped whole, so thresholds served only because of its defaults are no longer served. tenant-api refuses an unreadable write; admin config it reads itself is never treated as an empty file when unreadable, because an empty RBAC is a different authorization, not "no config".
- **Writing conf.d files: Go is the only writer.** Python tools decide "what to change" and hand it to `da-guard write`, which judges the whole tree after the write first and writes nothing when it does not pass; a problem already present elsewhere does not block an unrelated write.

This section covers conf.d only; other YAML is §12. The portal parses with js-yaml in the browser for preview only; its result is never what lets a write or a CI run through.

### 3. How it runs (tenant-api)

**The tenant-api pod has a generator container (the da-tools image, `da-tools generator-service`), and tenant-api asks it before every write.** The cache, deadlines, resource limits, error codes and readiness conditions are in [the conf.d reading and writing specification §3](../design/conf-d-reading-and-writing.en.md#3-how-it-runs-tenant-api).

- **Each judgement runs in a child process.** A resident process in the container fetches files and keeps the cache; for each judgement it forks (copies itself into) a child with a memory and a time limit. An oversized or malicious write gets only itself refused and does not bring down the container.
- **"Refusing that write" and "the container is unavailable" are kept apart.** When the container can answer with this write's result, that write is refused (4xx) and the container stays available; counting refusals as an unavailable container too would let one write turn every later write into a 503.
- **When a program of the judgement (da-guard, da-read, da-crdecode) did not run, that write has no verdict** and gets a 503, whatever the generator concluded without it; this is called a tool fault. A program that ends itself because of the judgement's memory limit is not one: that write is refused with a 422, and sending the same one again does not help. The container reports ready only when its built-in self-checks have passed and no tool fault is uncleared.
- **Files come from git objects only, never the working tree**: writes change the working tree in place, and a read could see it half-changed. So deployments without git are not supported.

### 4. How writes are validated

**After the write, the generator checks the whole tree; the write lands only if everything passes.** The flow of each kind of write and the merge invariant are in [the conf.d reading and writing specification §4](../design/conf-d-reading-and-writing.en.md#4-how-writes-are-validated).

- **The criterion is the generator's own result** (`--validate --strict`), so tenant-api is never looser than the generator in its container.
- **Every write that changes file content is checked**, including one that changes only thresholds; Go does not decide whether routing was touched, which would be one more judgement of routing.
- **What is checked must be what is written.** Under the write lock tenant-api compares the content and commit the container judged; on a mismatch it judges once more, and refuses if it still does not match.
- **Batches are all or nothing**, and readers never see content that was never committed.
- **Merging a batch patch must not change what was not edited**: every YAML node outside the edit must write out as it does in the original (layout such as blank lines and alignment aside), or the write is refused.
- **PR mode checks on a branch cut from the freshest base.** The result after it merges into the trunk is guarded by customer CI or a merge queue.

**Cost**: while anything in the tree blocks, every write through tenant-api is refused until it is fixed. When the problem is in one tenant file that tenant-api can write ([specification §2](../design/conf-d-reading-and-writing.en.md#2-the-parse-result-json)) and fixing it makes the whole tree pass, it can be fixed through tenant-api; otherwise (a platform file, several tenants in violation at once) through git. When customer CI uses the same da-tools version with the same deployment policy file, a change that turns the tree red never reaches the trunk.

### 5. Policy files and policy status

**The deployment's policy file is mounted into the generator container; when it is unusable, writes are refused.**

- **The deployment's policy file lives outside the tenant repo**: its `allowed_domains` restrict webhook URL domains, an SSRF control (stopping the service from being used to send requests into the internal network on an attacker's behalf), and someone with write access to the repo must not be able to loosen it.
- **No switch to let writes through**: while the deployment's policy file or the generator container is unavailable, every write that changes file content gets a 503 (`POLICY_UNAVAILABLE` or `VALIDATOR_UNAVAILABLE`, see [specification §3](../design/conf-d-reading-and-writing.en.md#3-how-it-runs-tenant-api)). Users who can send writes can affect whether the container is available, and falling back to a looser judgement would let the requester pick its own judge.
- **No tidied config JSON is produced**: no program needs to read it.

Setup, the status endpoint and its alert are in [the conf.d reading and writing specification §5](../design/conf-d-reading-and-writing.en.md#5-policy-files-and-policy-status).

### 6. Versions

Which da-tools version a customer's CI uses has nothing to do with tenant-api, so "exactly matching the customer's CI" is impossible. What can be guaranteed: **tenant-api is never looser than the generator in its container**. da-guard and the generator are in the same da-tools image, so their versions are decided together.

When the two sides differ, either side refusing keeps the config out of Alertmanager, so no violating config gets through; the cost is that the two verdicts may disagree.

This does not cover the platform-default thresholds: their values are compiled into the readers ([ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md) §11), so when the checkers (da-guard in CI, tenant-api) are newer than the running exporter, a tree relying on built-in values passes the checker while the exporter does not serve those rows. That lets something through; whether the two sides agree shows in whether the digests of their built-in tables match.

How the version gap is narrowed is in [the conf.d reading and writing specification §6](../design/conf-d-reading-and-writing.en.md#6-versions).

### 7. The rules each step settled

This decision was carried out in steps, and code comments cite the rule a step settled by its number ("§7 step 9", for example). The numbers and the rules in force now are listed in [the conf.d reading and writing specification §7](../design/conf-d-reading-and-writing.en.md#7-the-rules-each-step-settled).

### 8. Knowing the impact before upgrading

When upgrading from an old version that read conf.d with PyYAML, every value the two parsers read differently changes: an unquoted `yes`, for example, goes from a boolean to a string. Before upgrading, do two things on your own tree: use the new da-guard to see which files will be refused, then render once with the old and once with the new version and compare. The steps are in the [incremental migration playbook](../scenarios/incremental-migration-playbook.en.md), "Checks before upgrading the platform"; what they show is in [the conf.d reading and writing specification §8](../design/conf-d-reading-and-writing.en.md#8-knowing-the-impact-before-upgrading).

There is no audit command that simulates the old reading: it would have to imitate a parser in Python once more, and the two checks above already answer what a customer asks.

### 9. da-guard

da-guard judges thresholds, not routing and policy; those are the business of the generator's `--validate --strict`.

- **When the tree holds what only the generator judges, da-guard exits 4, "not judged"** (unless a file in the scope of the run, or one that scope depends on, cannot be read, exit 3, or there is an error-level finding, exit 1), so "not judged" and "judged, no problem" can be told apart. The precedence of the exit codes and what each covers are in [the conf.d reading and writing specification §9](../design/conf-d-reading-and-writing.en.md#9-da-guard).
- **No flag lets CI declare "routing already judged"**: the customer CI `da-tools init` generates already runs `generate-routes --validate --strict`; a CI that runs only da-guard needs to add that step.

### 10. tenant-api read endpoints

- `GET /tenants/{id}/routing` serves the Portal's routing form. What the tenant's own file writes is read by Go; the merged routing, what the tenant inherits when it writes nothing, and which routing profiles it can reference are answered by the generator container. tenant-api merges nothing itself.
- The response carries no credential in the clear, not even for a caller who may write: a credential written out in the tenant file is replaced by a marker, and sending that marker back in a `PUT` to the same endpoint keeps the stored value.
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

Example: in an Alertmanager config, `match: {tenant: 010}` is the string `"010"` to `da-read alertmanager`, the tool that reads a file with Alertmanager's own loader (Alertmanager decodes it into a string field with yaml.v2, taking the text); the same text read the Kubernetes way is the number 8 (YAML 1.1 reads a number starting with 0 as octal). So first ask who reads the file.

Two boundaries, both held by tests:

- **Python must not read a file with a Go consumer through PyYAML.**
- **Python reads YAML one way only, the specification's: the keys of a mapping must be unique.** Customer files are no exception: even when the consumer keeps the last key (GitLab reading `.gitlab-ci.yml`, for one), a repeated key is an error reported to the customer to fix.

Who reads each kind of file, how Python gets it, and how `da-read`, `da-crdecode` and `tenant-api state show` behave are in [the conf.d reading and writing specification §12](../design/conf-d-reading-and-writing.en.md#12-yaml-outside-confd).

## Consequences and known limitations

**What users and operators take on**:

- The exporter does not serve files `parse-tree` judges unreadable, and the alerts of the tenants in them stop. The only mitigations are §8's pre-upgrade checks and the metrics and logs; there is no "read as before" switch.
- Tools writing conf.d print through yaml.v3, so customers' diffs show formatting changes unrelated to the edit ([specification §2](../design/conf-d-reading-and-writing.en.md#2-the-parse-result-json)).
- Python tools reading conf.d need da-guard: the da-tools image ships it; the tools look for `$DA_GUARD_BINARY` and then `PATH`; local pre-commit hooks build `.build/da-guard` with Go when `DA_GUARD_BINARY` is unset. When it can be neither found nor built, the tool fails and says why, never falling back to parsing itself.
- tenant-api requires git; while the generator container or the deployment's policy file is unavailable (§5), or anything in the tree blocks (§4), writes through tenant-api are refused.
- A CI that runs only da-guard does not cover routing and policy (§9).

**Known limits**:

- **Cost of judging**: every file is judged once more before decoding. The exporter keeps verdicts by the SHA-256 of the file content, up to 8,192 entries, dropping the whole set when full; more distinct contents than that only make it slower, with the verdicts unaffected.
- **Reading tenant-api's state records (groups, views, the federation allow-list and so on) needs tenant-api itself**: online, one must be able to `kubectl exec` into the tenant-api pod; offline, to run the deployed tenant-api image with docker to read a backup. At a site with neither, `offboard_tenant` can run only with `--skip-state-check`. Only when a site reports this is a separate binary calling the same parse functions built into da-tools.
- **Rebasing yaml.v3**: compare the old and new base's readings on the fixed corpus before upgrading.

The acceptance conditions with the tests that hold them, and the implementation locations, are in [the conf.d reading and writing specification](../design/conf-d-reading-and-writing.en.md).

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

## Related

- [conf.d reading and writing specification](../design/conf-d-reading-and-writing.en.md): fields, error codes, limits, flows and implementation locations
- [ADR-304 tenant-api write plane: the single-writer invariant](./304-tenant-api-has-exactly-one-writer.en.md)
- [ADR-204 config-diff compares the rendered output](./204-config-diff-compares-rendered-output.en.md)
- [ADR-205 keys no reader reads are judged by measurement](./205-keys-no-reader-reads-are-judged-by-measurement.en.md)
- Design discussion and measurements: [#2766](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2766)
- Industry practice: leave validation to the authority, as in [Kubernetes server-side dry-run](https://kubernetes.io/blog/2019/01/14/apiserver-dry-run-and-kubectl-diff/); put the parsing tool in the user's pod, as in [Argo CD Config Management Plugins](https://argo-cd.readthedocs.io/en/stable/operator-manual/config-management-plugins/); refuse rather than let through when the validator fails, as in [Kyverno policy settings](https://kyverno.io/docs/writing-policies/policy-settings/).
