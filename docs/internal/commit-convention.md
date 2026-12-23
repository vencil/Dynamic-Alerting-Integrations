---
title: Conventional Commits Guide
sidebar_label: Commit Convention
description: How to write Conventional Commits for automated changelog generation
tags: [commits, conventions, internal]
audience: [contributors, maintainers]
version: v2.9.0
lang: zh
---

# Conventional Commits Guide

This project uses [Conventional Commits](https://www.conventionalcommits.org/) to standardize commit messages and enable automated changelog generation. All commits must follow this format to pass CI validation.

## Commit Message Format

```
type(scope): description

[optional body]

[optional footer(s)]
```

### Type

The type specifies the category of change. Must be one of:

- **feat**: A new feature or capability
- **fix**: A bug fix
- **docs**: Documentation changes only (README, guides, architecture docs)
- **style**: Code style changes without functional impact (formatting, linting)
- **refactor**: Code refactoring without feature changes or bug fixes
- **perf**: Performance improvements
- **test**: Adding or updating tests
- **build**: Changes to build configuration, Dockerfile, or dependencies
- **ci**: Changes to CI/CD configuration or workflows
- **chore**: Other changes that don't modify code or docs (version bumps, licenses)
- **revert**: Reverts a previous commit

### Scope

Scope is **optional** but if provided **must** be from the allowed list (`scope-enum` level 2). Scopeless commits like `chore: ...` / `ci: ...` are accepted. **Source of truth**: `.commitlintrc.yaml` `scope-enum`.

**Design invariant**: scope = 「PR 動到的產品介面 / 長期跨切關注點」。Initiative / development phase / 版號 **不放 scope**（用 PR labels、branch name、或 `chore(release)` 表達）。Compound scope（如 `dx+e2e`）違反 conventional commits 的 one-scope 原則 — 拆 commit 或選主導 scope。

**Allowed scopes (full list, mirrors SOT)**:

Deliverable artifacts:
- **exporter**: threshold-exporter Go binary（NOT `threshold-exporter` — 寫 verbose name 會被 commitlint reject）
- **tenant-api**: tenant-api Go service
- **portal**: da-portal（JSX 工具集 host）
- **tools**: da-tools CLI / `scripts/tools/`
- **rule-packs**: rule pack content
- **helm**: Helm chart
- **k8s**: Kubernetes manifests / deployments

Cross-cutting concerns:
- **docs**: documentation
- **ci**: GitHub Actions / pipeline
- **e2e**: Playwright suite
- **jsx**: JSX 工具技術面（`_common/`, jsx-loader, 共用 hooks 等）
- **a11y**: accessibility (WCAG / axe-core)
- **dx**: developer-experience tooling
- **ops**: operational scripts / runbooks
- **lint**: linter scripts / pre-commit hooks

Doc sub-categories (高頻使用，故給獨立 scope):
- **audit**: security / drift / health audit 報告
- **playbook**: `docs/internal/*-playbook.md` 系列

Release wrap:
- **release**: `chore(release): vX.Y.Z` 版本發布 commit（取代過去 `chore(v2.7.0)` 那種版號式 scope）

> **Common pitfall**: typing the verbose component name (`threshold-exporter`) instead of the short scope (`exporter`). commitlint will reject; copy the allowed scope from the CI failure message or `.commitlintrc.yaml`.

### Description

A brief, imperative description of the change (lowercase, no period):

- ✅ "add validation for tenant keys"
- ✅ "fix cardinality limit check"
- ❌ "Added validation"
- ❌ "Fixed cardinality limit check."

## Footer / Trailers

Optional trailers go on separate lines after a blank line below the body. Use them for tracking-system links and authorship.

### Planning ID trailer (`Resolves TRK-NNN`) — v2.8.1+ namespace policy

When a commit resolves a registered tracking item with a **legacy three-digit ID** (`TRK-NNN`, including IDs migrated from TD / HA / REG) or a `Trap #N`, include a trailer naming the ID (required — [`dev-rules.md` §P1](dev-rules.md)). For new-style `TRK-<issue number>` items the trailer is optional: `Refs: #<issue number>` already links the commit to the same issue, and the issue's open/closed state is authoritative.

```
Resolves: TRK-228
Closes: TRK-103
Fixes: Trap #12
```

⛔ **The colon is load-bearing.** `check_planning_status_sync.py` reads these with `git log --format='%(trailers:key=Resolves,…)'`, and git only recognises `Key: value` lines as trailers. A colon-less `Resolves TRK-228` is not merely ignored: sitting in the last paragraph it makes git treat the **whole** paragraph as prose, so `Refs:` / `Self-Review-Pass-2:` / `Co-Authored-By:` next to it vanish too (both `git interpret-trailers --parse` and `%(trailers)` return nothing).

The verb (`Resolves` / `Closes` / `Fixes` / `Fix`) is **case-insensitive**; the ID itself must be `\b`-bounded so that `TRK-1` does not eat `TRK-100`. CI's `check_planning_status_sync.py` (live, warn-only: it annotates the PR and never blocks merge) checks that the matching `frontmatter status:` flips to `done` and the `pr_ref:` field is populated in the same PR.

**Namespace rules (effective v2.8.1, per [ADR-501 §編號政策](../adr/501-one-source-for-planning-items.md)):**

- **`TRK-NNN`** is the **only** namespace for new tracking items — unifies the legacy `TECH-DEBT-NNN` / `TD-NN` / `HA-NN` / `REG-NN` four-way split. Numeric ranges encode the source namespace (see [`planning-id-mapping.md`](planning-id-mapping.md) §編號分區). ⛔ New items are numbered by their newly-opened tracking issue — `TRK-<issue number>`, four digits or more; three-digit numbers belong to the table frozen at TRK-392 and must not be allocated (ADR-501, #2106).
- Legacy IDs in old commit messages / external citations are not translated: the status-sync check ignores `TD-NN` / `HA-NN` / `REG-NN` trailers entirely. Look them up in the mapping doc. New commits must use `TRK-NNN`.
- **`ADR-NNN`** (architecture decision history) and **`S#NNN`** (sprint ledger) remain independent namespaces — referencing them in commit body is informational, **no auto-close behaviour** (they are not backlog items).

**Edge cases that do not need a trailer:**

- Pure refactors / pure docs touch-ups not tied to a registered TRK item
- Cross-cutting cleanup spanning many TRK items (list the IDs in prose in the body instead)
- Hot-fix / revert commits (refer back to the original PR / commit hash)

> **See also:** [`dev-rules.md` §P1](dev-rules.md) for the rationale (why the trailer matters for `status:` ↔ git-log linkage) and the frontmatter spec the trailer is paired with.

### GitHub issue auto-close

GitHub itself parses these verbs against `#NNN` style references to auto-close issues on PR merge:

```
Fixes #228
Closes #242
```

That bare form is for PR bodies and commit-body prose. GitHub also accepts the colon form (`Fixes: #228`), and **inside a commit's trailer paragraph the colon form is the only safe one** — a bare `Fixes #228` line there voids the whole block (⛔ above).

This is **orthogonal** to the TRK trailer above — issues live in GitHub; TRK items live in the repo. A PR commonly carries both:

```
Resolves: TRK-228
Fixes: #242
```

⛔ **GitHub's parser reads adjacency, not meaning.** A closing verb next to `#NNN` anywhere in a PR body or commit message links the issue for auto-close — including a sentence that *negates* it, quotes it, or explains this very trap. To say "this PR does not close N", write `Refs: #N` and name the verb without the number beside it. After opening a PR or editing its body, check the link list: `gh pr view <N> --json closingIssuesReferences`.

### Trailer block traps

- **Only the header has a length limit** (100, counted with the ` (#N)` a squash appends); body and trailer lines have none (#4224 A6).
- **A body line that starts with `---` is a patch divider to a bare `git interpret-trailers --parse`**: everything after it, trailer block included, is dropped (`git log --format='%(trailers)'` still sees it). The commit-message engine and `make squash-merge` pass `--no-divider`, so they read as the gates do (#4224 A6); other tools may not, so still avoid starting a body line with `---`.
- **One contiguous last paragraph, all `Key: value`.** A blank line inside it, or one line without a colon, splits or voids the block (see the colon note above).

### Co-Authorship

For paired / agent-assisted work:

```
Co-Authored-By: Name <email>
```

Example complete commit message:

```
fix(exporter): tighten cardinality guard for nested group_left joins

Adds an upper bound on cross-product cardinality during PromQL rule
evaluation so that misbehaving rule packs cannot OOM the exporter.

Resolves: TRK-228
Fixes: #242
Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>
```

## Common Scenarios

### Adding a Feature

```
feat(exporter): add support for regex dimension thresholds

This enables the use of `=~` operator in threshold dimensions
for matching multiple label values with a single rule.
```

### Fixing a Bug

```
fix(tools): correct migration rule validation for nested scopes

The regex pattern was not escaping special characters in label names.
```

### Updating Documentation

```
docs(getting-started): clarify N:1 tenant mapping examples

Added concrete examples for routing configuration in multi-namespace scenarios.
```

### Dependency or Build Changes

```
build(deps): update prometheus client library to 1.17.0
```

### CI/CD Pipeline Changes

```
ci(workflows): add commitlint validation on pull requests
```

## Breaking Changes

For commits that introduce breaking changes, add `BREAKING CHANGE:` in the footer:

```
feat(exporter)!: remove deprecated _silent_mode_expires field

BREAKING CHANGE: The _silent_mode_expires field is no longer supported.
Use recurring maintenance windows instead.
```

Or use the `!` syntax:

```
refactor(tools)!: rename shadow_monitoring to advanced_monitoring

BREAKING CHANGE: All references to shadow_monitoring must be updated to advanced_monitoring.
```

## Mapping to CHANGELOG

Conventional Commits are automatically parsed to generate the CHANGELOG:

| Type      | CHANGELOG Section      | Example |
|-----------|------------------------|---------|
| `feat`    | Features               | "Add validation for tenant keys" |
| `fix`     | Bug Fixes              | "Fix cardinality limit check" |
| `perf`    | Performance            | "Optimize alert routing performance" |
| `docs`    | Documentation          | "Clarify N:1 tenant mapping examples" |
| `revert`  | Reverts                | "Revert unsafe threshold change" |

Breaking changes (marked with `!` or `BREAKING CHANGE:`) appear prominently at the top or in a dedicated section.

Other types (`style`, `refactor`, `test`, `build`, `ci`, `chore`) are grouped and may be collapsed in the CHANGELOG.

### Changelog fragments (`changelog.d/`)

`## [Unreleased]` in `CHANGELOG.md` is **frozen** ([#2102](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2102)): `changelog-format` refuses any new entry there. An unreleased change is written as **one fragment file** under `changelog.d/` and assembled into `## [vX.Y.Z]` at release time. Why: every PR appending to the same few `###` blocks of one file made any two parallel PRs conflict, so each merge forced every other open PR to rebase and re-run CI.

- **Format** (the full spec and an example are in [`changelog.d/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/changelog.d/README.md)): YAML front matter with `section` (`Added` / `Changed` / `Deprecated` / `Removed` / `Fixed` / `Security`), `topic` (kebab-case grouping key), `issues` (list, may be `[]`) and `created` (ISO 8601 with offset, `date -Iseconds`); then exactly one column-0 `- ` entry, at most 1,000 characters. Checked by `python3 scripts/tools/dx/generate_changelog.py --fragments` (pre-commit `changelog-fragments`).
- **⛔ Revising an unreleased change edits its fragment; it does not add a second one.** The release note states the net change since the last release. `--assemble` prints a note when one issue has several fragments. A change to something already released gets a new fragment.
- **Order at assembly** is section → topic → `created` → filename, so entries about one topic sit together, oldest first. `python3 scripts/tools/dx/generate_changelog.py --assemble` prints the result; the release wrap-up (`vibe-release`, step 1) distils it and deletes the assembled fragments.

### Editing `CHANGELOG.md` by hand

Since the freeze this is release wrap-up and corrections to existing entries only; new entries go to `changelog.d/` (above).

- **After rebasing such a change, read `git diff origin/main -- CHANGELOG.md`**: it must show only the lines you meant to change. A bullet the rebase dropped shows up as an unexpected `-` line, a duplicated one as an unexpected `+` line. (With every PR appending to `[Unreleased]` that diff was too noisy to read and needed a dedicated checker; a correction touches a few lines.)

- **An edit at a section boundary can swallow the next `### heading`** (the last bullet under one `###`, right above the next): every entry below then files under the wrong section, and nothing is red. While distilling the assembled fragments into `## [vX.Y.Z]`, list that block's headings afterwards: `awk '/^## \[/{n++} n==2 && /^### /' CHANGELOG.md` (the newest release is the second `## [` heading, after the frozen `[Unreleased]`; keep the `^` anchors, since bullets quote headings mid-line).
- **Links from `CHANGELOG.md` to anything outside `docs/` use the absolute GitHub URL.** The mkdocs strict gate exempts only `CHANGELOG.md` → `docs/<…>.md` links (`mkdocs_strict_check.sh`); a link to a non-`.md` file under `docs/`, or to `helm/`, `scripts/`, `try-local/`, fails the MkDocs build step of `Documentation Checks`.

### After a rebase or a merge from `main`

- **Counts can rebase cleanly into a wrong number**: two PRs that each bumped the same count merge without a conflict. Run `make version-check` (and `make sync-counts` to write the counts back if it reports drift).
- **A conflict in a generated file is resolved by regenerating it**, not by merging by hand: take either side, then rerun the generator that owns it.

## CI Validation

All pull requests are validated by the required check `commitlint` (`.github/workflows/commitlint.yaml`) on every open / edit / synchronize / reopen. It runs the same engine as the local `commit-msg` hook and preflight — `scripts/tools/dx/pr_preflight.py` — in three steps, all of which must pass:

| Step | What it checks |
|---|---|
| PR title | The title **as the header it lands with**: `<title> (#N)` — GitHub appends ` (#N)` on squash, and the 100 limit counts it |
| Every commit's header | Each commit in `base..head`; merge / revert / fixup commits are skipped |
| Self-Review-Pass-2 | At least one commit carries the trailer; doc-only PRs and `renovate/*` branches are exempt (the rule is `PASS2_DOC_ONLY_RULE` in the same file) |

> **Pitfall (codified after PR #147)**: editing only the PR title fixes the first step but **not** the second. If the underlying commits have a bad scope, amend (or soft-reset + recommit) and force-push.

The header rules:
- Valid type from `type-enum` and scope from `scope-enum` in `.commitlintrc.yaml` (or no scope) — that file holds the two enums and nothing else the engine reads
- Non-empty description
- At most 100 characters, counted on the header that lands on main

Body lines have no length limit. Node commitlint is no longer run anywhere (#4224 A6): it judged the same messages by different defaults.

### How a PR lands

The check above reads the PR's title and commits, but the message that lands on main is written at merge time, and a merge box or `PUT /pulls/{n}/merge` can replace it (#4333 landed without the `Self-Review-Pass-2` its commits carried). So:

- **Merge with `make squash-merge PR=<N>`** (`MERGE=1` to actually merge; without it the message is only printed). It composes the squash message from the PR — `<title> (#N)`, each commit's body, and every commit's trailers as one block at the bottom — checks it with the same engine, and merges pinned to the head sha it read, only when `mergeable_state` is `clean`. It also refuses a PR that is behind main when a file changed on both sides since they split (#4930): main is not `strict`, so the PR's checks ran on an older main; update the branch and let CI re-run. A collision that shares no file is not caught.
- **`Landed commit message`** (`.github/workflows/main-commit-message.yaml`) re-checks every push to main with the same engine; a failure opens an issue for that commit, which stays open until someone closes it (a later green push does not clear it). main takes one squash commit per push, so a push of several commits (a rebase or merge-commit merge) fails it outright. It detects a merge that went around the script; it cannot undo one.

## Fixing Invalid Commits

If your commits don't pass validation, you can:

1. **Amend the last commit**:
   ```bash
   git commit --amend
   git push --force-with-lease
   ```

2. **Interactive rebase** to fix multiple commits:
   ```bash
   git rebase -i origin/main
   git push --force-with-lease
   ```

3. **Update PR title** (squash-merge surface):
   - Edit the PR title on GitHub — `Validate PR title` job re-runs automatically
   - **This does NOT fix the per-commit job** if the underlying commits also have a bad scope. You must also amend / rebase the commit messages and force-push (steps 1 / 2). Both surfaces validate independently.

4. **Soft-reset + recommit** (when amend hangs in pre-commit; FUSE escape pattern):
   ```bash
   # Files unchanged from prior commit — sandbox hooks already verified them
   git reset --soft HEAD~1
   # Use the project's Windows escape so commit-msg passes UTF-8 cleanly
   scripts/ops/win_git_escape.bat commit-file _msg.txt
   git push origin <branch> --force-with-lease
   ```

## Examples for This Project

### Platform Engineer adding a feature

```
feat(helm): add support for custom alertmanager retention policy

Allows tenants to specify custom retention periods for alert history
through the tenant YAML configuration.
```

### Fixing a rule pack bug

```
fix(rule-packs): correct JVM memory usage threshold in gc-duration rule

The previous threshold was triggering false positives during normal GC cycles.
Changed from 95% to 88% to align with production observations.
```

### Documentation update

```
docs(architecture-and-design): add federation scenario examples

Expanded §2.11 with three concrete multi-cluster federation patterns
matching common deployment topologies.
```

### Dependency update

```
build(deps): bump kind cluster version to 1.29.1
```

## 相關資源

暫無相關資源。


- [Conventional Commits Specification](https://www.conventionalcommits.org/)
- [commitlint Documentation](https://commitlint.js.org/)
- CHANGELOG.md - Auto-generated from these commits
