---
title: "ADR-501: One source for planning items: each item carries its own frontmatter, the index is generated"
tags: [adr, dx, planning, ai-agent, governance]
audience: [platform-engineers, contributors, ai-agents]
version: v2.9.0
lang: en
---

# ADR-501: One source for planning items: each item carries its own frontmatter, the index is generated

> **Language / 語言：** [中文](./501-one-source-for-planning-items.md) | **English (Current)**

> **Who this ADR is for:** the project's contributors, maintainers and AI agents. It covers how work items are registered and tracked. If you deploy the platform or set thresholds, read [Architecture and Design](../architecture-and-design.en.md) instead.

## Status

**Accepted** (2026-05-10)

## Decision in brief

Every tracked item (tech debt, developer-tooling backlog, regression, ADR, sprint item) carries a block of frontmatter in a fixed format, in the file where it lives. The index and the checks take the item's status from that block. `docs/internal/planning-index.md` is assembled by a program that scans the whole repo; it is not edited by hand. When a commit in a PR declares an item resolved, CI checks whether that frontmatter was changed to done as well; it only warns and does not block the merge. New tracked items are numbered `TRK-<tracking issue number>`; ADRs and sprint items use their own numbers.

## Terms

- **Frontmatter**: a block of YAML metadata (fields such as `id:` and `status:`) at the top of a file or directly under a section heading.
- **TRK**: the number prefix of tracked items, such as `TRK-2150`. It replaces three older prefixes: tech debt (`TD-NN`, long form `TECH-DEBT-NNN`), developer-tooling items (`HA-NN`) and product regressions (`REG-NNN`).
- **Trailer**: a `Key: value` line in the last paragraph of a commit message, such as `Resolves: TRK-2150`.

## Background

Future plans, known problems and work in progress are spread over several backlog files, sprint records, the future-work sections of ADRs and code comments, under several numbering schemes. Without a single source, four things go wrong:

1. **Nobody knows what the sources are**: someone plans a piece of work in one file while another backlog already has the same item.
2. **Stale status is read as current**: the work was finished but only the code changed, so the next reader thinks it is still open.
3. **Cross-references drift**: the status changes in one place, and the places that cite it do not follow.
4. **Nobody can say what is in progress now**: the whole picture takes reading every source.

## Decision

| Layer | What it governs | Implementation |
|:--|:--|:--|
| Layer 1: frontmatter contract | Where an item's status is registered, and in which fields | This ADR defines the fields and their allowed values |
| Layer 2: index generator | Assembles the items spread over the files into one readable view | `scripts/tools/dx/generate_planning_index.py` |
| Layer 3: CI status sync check | When an item is declared resolved, reminds the author to update its frontmatter | `scripts/tools/lint/check_planning_status_sync.py` |

To change an item's status, change its frontmatter; the index can be regenerated at any time.

### Layer 1: the frontmatter contract

```yaml {.illustrative reason="the frontmatter contract of a planning item (each field lists its allowed values), not a config file any program reads"}
id: TRK-2150            # required; an ADR writes ADR-501, a sprint item S#<sequence number>
tracking_kind: tech-debt | feature | dx | regression | adr | sprint   # required
status: proposed | accepted | in-progress | done | abandoned | superseded   # required
title: One-line title   # optional; falls back to the section heading, then to id
domain: exporter        # the index's Domain column
pr_ref: 2201            # filled in when done; one PR number
superseded_by: TRK-3541 # optional, for people; likewise supersedes, target_version, owner, created_at, updated_at
```

An item with an empty `id`, or with a `tracking_kind` or `status` outside the values above, is not collected. `tracking_kind` is a field this project made up, to keep out unrelated documents that happen to have `id:` and `status:` too.

The frontmatter can live in four places:

1. **The top of a `.md` file under `docs/`**: the whole file is one item, as every ADR is. A document with an English edition carries it only in the Chinese one; carrying it in both puts two rows in the index.
2. **A code block marked only `yaml` or `yml`, directly under an H2/H3 heading in a `.md` file under `docs/`**: several items in one file, as in `dx-tooling-backlog.md`. Only blank lines may come between the heading and the block. A further code fence around it does not hide it, so an example of this form in a document becomes a real item; show the "start of the file" form in examples instead.
3. **An entry with `tracking_kind:` in the top-level list of `flaky-tests.yaml`**.
4. **A code comment**: `// TECH-DEBT(id=TRK-2150, status=in-progress, tracking_kind=tech-debt)`, or the same form starting with `#`. The comment marker must be the first non-blank character on its line. The scan covers source files under `components/`, `tools/`, `tests/` and `scripts/` (the extensions are listed in the generator's `CODE_GLOBS`).

### Numbering policy: three prefixes side by side

| Prefix | Used for | Why it is separate |
|:--|:--|:--|
| **TRK** | Things that should be done and are not yet: tech debt, regressions, developer-tooling backlog | The old TD, HA and REG were the same kind of thing, so they became one |
| **ADR** | Architecture decision records | An ADR answers "why is it done this way" and is kept after the work is finished; a TRK answers "is it done yet". The ADRs' own numbering rules are in the [ADR index](README.en.md) |
| **S#** | Work items that belong to one sprint | They carry a time order. An item becomes a TRK only if it is still unfinished when the sprint ends |

**Numbering a new item**: open a tracking issue; the item's number is that issue's number, always four digits or more (issue #2150 → `TRK-2150`). To track an old issue numbered below 1000, open a new one. With issue numbers, GitHub guarantees uniqueness and nothing has to be registered.

**Old numbers**: every three-digit TRK is frozen. No more are issued, and gaps in the ranges are not filled. To find which TRK an old prefix maps to, see [`planning-id-mapping.md`](../internal/planning-id-mapping.md). `scripts/tools/lint/check_trk_index_coverage.py` stops people from allocating numbers by hand the old way:

- When an issue is opened or edited and its title has a three-digit TRK that is not in the mapping table, `trk-index-coverage.yaml` goes red. The same finding in a PR title only adds a warning annotation.
- When the mapping table gains a row it did not have at the freeze, the Python tests go red.

### Layer 2: the discovery-based index generator

The generator scans the four places above and writes the eligible items into `planning-index.md`, grouped by `status`, with unfinished ones first. It does not read a hard-coded list of sources, so a new backlog file needs no registration: its first eligible item shows up in the index.

- `make planning-index` regenerates the index; `--check` only compares, and exits 1 when the index is stale.
- The pre-commit hook `planning-index-check` runs `--check`. When the index is stale the commit fails, and the author regenerates it and commits it along with the change. The hook does not do it for them, so that what is committed is what the author has seen. It triggers only on commits that touch `.md` files under `docs/`, `flaky-tests.yaml` or the generator itself; a commit that only changes tracking comments in code does not run it, so run `make planning-index` yourself.

#### Example: one item from registration to completion

The top of `docs/internal/example-spec.md`:

```markdown
---
title: "範例規格"
id: TRK-2150
tracking_kind: dx
status: done
domain: ci
pr_ref: 2201
---
```

The top of `docs/internal/example-wip.md`:

```markdown
---
title: "狀態不在列舉內的規格"
id: TRK-2160
tracking_kind: dx
status: wip
---
```

Only the first item is in the index. The second one's `status: wip` is not an allowed value, so it is skipped, and the generator reports no error:

```markdown
### done (1)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `TRK-2150` | dx | 範例規格 | ci | #2201 | [docs/internal/example-spec.md](../internal/example-spec.md) |
```

Then PR #2202 has two commits, one with `Resolves: TRK-2150` and one with `Fixes: TRK-2160`. The layer 3 check reports (excerpt):

```text
  [pr-ref-mismatch] TRK-2150: trailer `Resolves TRK-2150` (commit e8d34ac) but entry in docs/internal/example-spec.md has pr_ref `2201` ≠ current PR `2202`. Fill the entry's `pr_ref:` field.
  [missing-entry] TRK-2160: trailer `Fixes TRK-2160` (commit b7b35f8) but no matching planning entry found in repo. Add frontmatter (`id:` + `tracking_kind:` + `status:`) to the backlog file so the entry is discoverable.
```

### Layer 3: the CI status sync check

The check reads the `Resolves`, `Closes`, `Fixes` and `Fix` trailers of every commit in the PR's range, finds the items with the same scan as layer 2, and looks at three things:

| Check | Reported when it fails |
|:--|:--|
| An item with this number exists | `missing-entry` |
| The item's `status` is `done` | `status-not-done` |
| The item's `pr_ref` is the current PR number | `pr-ref-missing`, `pr-ref-mismatch` |

It runs in `commitlint.yaml` and **only warns; it does not block the merge**: a finding adds a warning annotation to the PR's checks page, and the exit code is 0. The exception is an item whose `pr_ref` is a list or a mapping: the check cannot run, exits 2 and fails. The reason is that frontmatter falling behind costs little: whether a `TRK-<issue number>` item is finished can be seen from whether its issue is open. When a commit message needs a trailer is governed by [`dev-rules.md`](../internal/dev-rules.md) §P1.

You can run `check_planning_status_sync.py` directly on your machine (the base defaults to `origin/main`). It checks `pr_ref` only with `--pr-number`; with `--strict` it exits 1 when there are findings.

#### Implementation notes

Trailers are parsed by git itself, not by a regular expression over the commit body. A trailer in the wrong format is not picked up, and nothing says so:

| Commit message | Numbers picked up |
|:--|:--|
| `resolves: TRK-2151` (keys are case-insensitive) | `TRK-2151` |
| `Closes: TRK-1, TRK-10` | `TRK-1`, `TRK-10` |
| `Fixes: trk-2152` (numbers are case-sensitive) | none |
| `Resolves TRK-2153 in prose` in the body, with another paragraph after it | none |
| `Resolves: REG-004` (convert old prefixes to TRK first) | none |

The CI checkout has to fetch full history (`fetch-depth: 0`) for the PR's range to be computable. When the base cannot be found the exit code is 2, and then the job goes red: not measured does not count as passed.

## Consequences and known limitations

One index shows every tracked item, with no need to go through each source. The cost is at least three fields per item, plus `pr_ref` when it is finished. `planning-id-mapping.md` also has to be kept forever, because the old numbers in historical files are looked up there.

### Known limits

- A PR that resolves an item without changing its frontmatter to `done` can be merged, so the status in the index may lag behind the issue.
- Three-digit TRKs are not issue numbers, so the number does not lead to an issue to compare against. When their status goes stale, it is noticed only if a commit carries a trailer.
- Apart from a `pr_ref` written as a list or a mapping, an item with an invalid field value or YAML that does not parse is skipped silently. When a commit declares it resolved, the report is `missing-entry`; it does not point at the bad field.
- `pr_ref` holds one number. An item finished by several PRs names the last one; a list or a mapping is refused by the index generator and the sync check, which name the item.
- Only commit trailers count; a "Resolves …" in the PR title or description is not checked.

## Alternatives considered

- **Merge everything into one prefix, ADRs included**: only one prefix to recognize. Rejected: an ADR is a design record and a TRK is work progress, and mixing them makes both harder to read; the ADR references spread over documents, commit messages and issues would also have to be rewritten.
- **Keep TD, HA and REG and do not introduce TRK**: no existing reference has to be rewritten. Rejected: one concept with three names is one more scheme for every reader to learn.
- **Take the next number from a registry table by hand**: no issue has to be opened first. Rejected: two people taking a number at the same time collide, and the table is always behind the issues.
- **Hard-code the list of source files in the generator**: a smaller scan. Rejected: a new backlog is easily left off the list, and then nobody sees it.
- **Block the merge when the sync check fails**: a more accurate index. Rejected: blocking a PR over a status that the issue already shows is not worth it.
- **Scan periodically for stale items**: catches the old-number items that layer 3 misses. Rejected: a schedule needs maintaining and a report needs reading, and all it buys is a more accurate status in the index.

## Related

- [`planning-index.md`](../internal/planning-index.md): the generated index
- [`planning-id-mapping.md`](../internal/planning-id-mapping.md): the mapping from old numbers to TRK
- [`dev-rules.md`](../internal/dev-rules.md): commit trailer rules (§P1)
