---
title: "ADR-013: Component Health Tier Scoring and a Per-File Baseline for Tailwind Palette Classes"
tags: [adr, metrics, component-health, design-tokens, tier-scoring, v2.7.0]
audience: [frontend-developers, platform-engineers, maintainers]
version: v2.9.0
lang: en
---

# ADR-013: Component Health Tier Scoring and a Per-File Baseline for Tailwind Palette Classes

> **Language / 語言：** **English (Current)** | [中文](./013-component-health-token-density-metric.md)

## Status

✅ **Accepted** (v2.7.0, 2026-04-16)

Revised 2026-11-24: rewritten to describe current behavior; the decision is unchanged.

Revised 2026-11-29: decision 2 now reads "every new palette class is blocked, existing ones are not forced out; progress is a per-file count baseline, computed from one shared constant", and the end state with its trigger is recorded. The `token_density` ratio is no longer the progress metric.

## Decision

1. **Tier is the sum of five signals, not "how many documents reference the tool"** (the registry's `appears_in`). `appears_in` is still copied into the output but is not scored. This part is produced by `scripts/tools/dx/scan_component_health.py`, which scans every portal interactive tool registered in `docs/assets/tool-registry.yaml`.
2. **Every new hard-coded Tailwind palette class is blocked; existing ones are not forced out. Migration progress is a per-file count baseline, and the lint and the scanner compute it from the same constant.** A palette class is a Tailwind class that hard-codes a color, such as `text-gray-600`, `bg-red-50` or `text-white`; it does not flip in the dark theme. A design token is a CSS variable such as `var(--da-color-…)`, which flips under `[data-theme="dark"]`.
3. **End state**: once the baseline sums to zero and every per-line waived line has moved to a token or has a matching theme color, jsx-loader sets `tailwind.config.theme.colors` to tokens only, so even classes assembled from strings are closed off by the mechanism itself. This step has not been taken; its trigger is below.

### Tier classification

The score is the five signals added together (every weight is effectively 1; the code has no weight parameters):

| Signal | Points | How it is judged |
|---|---|---|
| LOC (lines) | 0–3 | ≥800 → 3, ≥400 → 2, ≥200 → 1, otherwise 0 |
| Audience | 0–2 | registry `audience` contains `tenant` plus another audience → 2; two or more audiences without `tenant` → 1; otherwise 0 |
| Phase (journey phase) | 0–2 | registry `journey_phase` is `deploy`/`configure` → 2; `monitor`/`troubleshoot` → 1; otherwise 0 |
| Writer (does it write) | 0 or 2 | the tool key contains one of wizard, manager, editor, setup, generator, heatmap, playground, or the source shows a write (`onSubmit=`, a `fetch(` with POST/PUT/PATCH/DELETE, `apiCall`, `window.confirm(`) → 2; otherwise 0 |
| Recency | -1 to +1 | last commit to the file ≤90 days ago → +1; ≤180 days → 0; older → -1; no date found → 0 |

A score of ≥7 is Tier 1, 4–6 is Tier 2, ≤3 is Tier 3. Two cases are labelled `Tier 3 (deprecation_candidate)` (a candidate for retirement):

- LOC < 100 and Recency is -1: checked **before** the score, so a high score does not help.
- Score ≤3 with both Writer and Audience at 0: applied only once the tool has already landed in Tier 3.

```python {.quote src="scripts/tools/dx/scan_component_health.py"}
    is_stub_stale = loc < 100 and breakdown["recency"] < 0
    if is_stub_stale:
        return "Tier 3 (deprecation_candidate)", score, breakdown
    if score >= 7:
        return "Tier 1", score, breakdown
    if score >= 4:
        return "Tier 2", score, breakdown
    if breakdown["writer"] == 0 and breakdown["audience"] == 0:
        return "Tier 3 (deprecation_candidate)", score, breakdown
    return "Tier 3", score, breakdown
```

Tools marked `status: archived` in the registry are not scored: they get `tier: "Archived"` and are left out of every aggregate except `total_registered_tools`. The archiving process and the automatic `archive_candidates` suggestions are in [`dev-rules.md`](../internal/dev-rules.md), §T (tool lifecycle).

### Example: no document references it, and it is still Tier 1

In the registry, `threshold-heatmap` has an empty `appears_in`; under the old single signal it would sit in the lowest tier:

```yaml {.quote src="docs/assets/tool-registry.yaml"}
- key: threshold-heatmap
# ...
  file: interactive/tools/threshold-heatmap.jsx
  audience:
  - platform
  - domain
  - sre
# ...
  journey_phase: monitor
  hub_section: advanced
  appears_in: []
```

Running `python3 scripts/tools/dx/scan_component_health.py --stdout --today 2026-11-29` gives, for this tool (excerpt):

```json
"tier": "Tier 1",
"tier_score": 7,
"tier_breakdown": {"loc": 2, "audience": 1, "phase": 1, "writer": 2, "recency": 1, "_total": 7},
"design_tokens": 99,
"tailwind_palette": 1,
"token_density_per_100_loc": 19.6,
"token_group": "A"
```

504 lines → LOC 2; three audiences without `tenant` → Audience 1; `monitor` → Phase 1; the key contains heatmap → Writer 2; the file changed within 90 days before `--today` → Recency 1. Total 7, Tier 1. Recency depends on the git history and `--today`, so another clone may produce a different value for it.

### Palette classes: new ones blocked, progress as per-file counts

**What counts as a palette class.** There is one list, in `scripts/tools/_lib_palette.py`: a color utility (`bg-`, `text-`, `border-`, `ring-`, `from-`/`to-`/`via-`, `divide-`, `placeholder-`, `outline-`, `fill-`, `stroke-`, `shadow-` and similar) followed by one of the 22 Tailwind v3 default color families with a shade (`slate` `gray` `zinc` `neutral` `stone` `red` `orange` `amber` `yellow` `lime` `green` `emerald` `teal` `cyan` `sky` `blue` `indigo` `violet` `purple` `fuchsia` `pink` `rose`, shades 50–950), or by `white`/`black`. Prefixes such as `md:` and `hover:` and opacity suffixes such as `/50` still count. Text inside `//` and `/* */` comments and a leading YAML frontmatter block does not; where the comments are is decided by the portal's own TypeScript parser (node runs `scripts/tools/lint/_ts_comment_free.mjs`), so a `/*` or `//` inside a string, a template literal, a regex or JSX text is still code. Without node, or without the lockfile's typescript under `tools/portal` (`make portal-deps`), the lint exits 2 with no verdict. `gray-*` is treated like every other family; there is no permitted neutral palette.

**How it is enforced.** The `design-token-usage` hook (`scripts/tools/lint/check_design_token_usage.py`), in pre-commit and CI, scans every source file the portal build bundles on every run — `.jsx`, `.js`, `.ts` and `.tsx` under `tools/portal/src/` and `tools/portal/entries/` (the trees and suffixes are defined in `_lib_palette.py` and bound by a test to `build.mjs` and to the hook's `files:`) — counts per file (a file that is not UTF-8 or cannot be read is exit 2 and named, never skipped), and compares with `tools/portal/palette-baseline.json`. That file is `{repo-relative path: count}`, lists only files with a count above 0, keys sorted, and is written by `--update-baseline`. Each of these fails:

| Case | Why it fails |
|---|---|
| A file's count is above the baseline | Palette classes were added |
| A file's count is below the baseline and the baseline was not updated | The lower number must become the new ceiling, or the classes could come back later |
| The baseline lists a file that no longer exists | Stale entries are removed |
| A file not in the baseline has palette classes | New files start at zero |

In addition, in diff mode (the default in CI and pre-commit) every file whose head count is above 0 is recounted, by the same counter, as it was at the diff base (`git show <base>:<path>`); call that `base_recount`. A renamed file is recounted from its old path (rename pairs come from `git diff --name-status -M -z`), and a file that does not exist at the base has a `base_recount` of 0. A head count above `base_recount` fails, and the classes the head has beyond the base are listed first. The judgement does not look at the baseline file's numbers, so adding a class and then running `--update-baseline` does not pass; both sides use the same counter, so a change in what counts moves both and is not read as new classes; a rename or move is matched to its old content and is not new either; uncommenting existing classes counts 0 at the base and the real number at head, so it fails. A git failure or a base file that cannot be read is exit 2. `bypass-lint: design-token-usage` in the PR description covers only the hex, px and saturated-token-as-text rules, not palette classes: the palette ceiling is checked in full on every run, so a bypassed increase would merge and then fail every later run on main.

Existing palette classes do not have to be changed; whoever removes some runs `--update-baseline` and commits it with the code.

**Per-line waiver.** A line whose comment contains `palette-ok: <reason>` is not counted. Only a comment counts (a string such as `title="palette-ok: x"` does not), and the reason needs at least one letter or digit. In JSX write `{/* palette-ok: dark code preview */}`, in JS `// palette-ok: …`. There is no waiver by color family or shade.

**How progress is read.** The baseline's sum is what is left to migrate: 1513 occurrences in 32 files at head on 2026-11-29. The scanner's `tailwind_palette` uses the same counting function, and `summary.palette_baseline` reports the baseline's file count and sum, so the scanner and the lint always give the same number for the same file. `token_group` (the A/B/C grouping) stays as a reference signal that blocks nothing; its rule is the code:

```python {.quote src="scripts/tools/dx/scan_component_health.py"}
    if tokens >= 80 and tailwind_palette <= 5 and hex_hardcoded <= 5:
        return "A"  # mature
    if tokens >= 20:
        return "B"  # in-progress
    if tailwind_palette == 0 and hex_hardcoded == 0 and tokens == 0:
        return "N/A"  # stylistically trivial
    return "C"  # unmigrated
```

### Example: one more gray in a file that already has 4 palette classes

`tools/portal/src/interactive/tools/_common/format/severity.js` is recorded as 4 in the baseline:

```js {.quote src="tools/portal/src/interactive/tools/_common/format/severity.js"}
function severityBadgeClass(severity) {
  return severity === 'critical' ? 'bg-red-100 text-red-700' : 'bg-amber-100 text-amber-700';
}
```

After appending `export const DEMO = 'text-gray-500';` to the file, `python3 scripts/tools/lint/check_design_token_usage.py --ci` exits 1 and prints (excerpt; classes the diff base does not have come first. The same file also gets a `base_recount 4 -> head 5` finding in the same format):

```text
[tools/portal/src/interactive/tools/_common/format/severity.js]
  (d) palette count rose 4 -> 5 (+1); new raw Tailwind palette classes are blocked — use a --da-color-* token
    L23: text-gray-500  (not in the diff base)
    L19: bg-red-100
    L19: text-red-700
    L19: bg-amber-100
    L19: text-amber-700
```

Conversely, switching line 19 to tokens without updating the baseline gives `palette count dropped 4 -> 0 but the baseline was not updated`, also exit 1.

### End state and its trigger

A class assembled by string concatenation or a template literal (for example `'bg-' + color + '-500'`) is invisible to a line scan, so the count baseline cannot stop it. The way to close it is to have Tailwind generate no palette at all: when jsx-loader loads Tailwind, set `tailwind.config.theme.colors` to entries that map to `--da-color-*` only, with none of the default families.

Trigger: the sum of `palette-baseline.json` is 0, and every line marked `palette-ok` has moved to a token or has a matching theme color (waived lines are not counted, so they are still there when the sum is 0). Not before: setting it now would strip the color from all 1513 occurrences in the baseline at once.

## Background

**Ranking by references alone systematically underrates standalone tools.** The early scanner judged Tier solely by `appears_in` (how many documents reference a tool): a tool referenced by many documents went to Tier 1, while an equally complex portal tool mentioned in only one document fell to Tier 3. Tier decides the order of token migration and how the regression-test budget is spent, so a wrong ranking misdirects the effort.

**Palette classes do not flip, and they must be measured one way.** Hard-coded Tailwind palette classes keep their color under `[data-theme="dark"]`; no CSS in the repo overrides them. `gray` and `slate` serve the same purposes (neutral foreground, borders, backgrounds), so blocking only one of them blocks nothing. To track a migration, what the lint blocks and what the scanner counts have to be the same list; otherwise the two numbers disagree and progress cannot be judged.

## Consequences and Known Limitations

- **The weights are guesses, not calibrated.** Adding the five signals equally and every tier threshold are estimates that have not been checked against actual migration results; the group thresholds (80/20, palette and hex each ≤5) are likewise hard-coded.
- **Recency needs the full git history.** Dates come from `git log`; in a shallow clone (one that fetched only the latest commits), many files' last-modified date falls on the clone's boundary commit, which distorts Recency and `first_commit` and, through them, `archive_candidates`.
- **Writer is only 0 or 2.** It relies on matching the key name and source strings, with no middle value; a name that happens to contain heatmap, setup and the like also gets 2.
- **The scanner only advises.** It only reads, exits 0 on success, and is not wired into pre-commit or CI; its output file `docs/internal/component-health-snapshot.json` is listed in `.gitignore`. The only thing that blocks is the lint's palette baseline.
- **The baseline is maintained with the code.** Removing palette classes or deleting a file needs `--update-baseline`; two PRs that change the count of the same file conflict on the same baseline line, and rerunning after the rebase resolves it.
- **Rename detection has a threshold.** Rename pairs use git's default similarity threshold; a move with heavy edits is seen as a delete plus a new file, the new file's `base_recount` is 0, and all its classes count as new.
- **A parse error is no verdict.** When the TypeScript parser reports a parse error for any file (the head version or the base one), the lint exits 2 and names the file: its comments may not have been seen.
- **Node and the portal's typescript are required.** Without them there is no verdict (exit 2), never a pass.
- **Assembled classes are invisible.** See the end state above; until then, review catches them. Colors taken through `theme()` (for example `bg-[theme(colors.red.500)]`) or class names written with escape characters are not counted either.
- **New waivers need a human reviewer; the lint only makes them visible.** Adding `palette-ok` to an existing palette line frees one count, which a new unwaived class on another line can take with no change in the total. Counting cannot tell the two apart, and blocking new waivers would make the waiver useless, so in diff mode, for a file with more waivers than at the diff base, the lint lists each new waiver (file, line, reason) and the file's unwaived classes beyond the base, without changing the exit code.
- **Extracting classes into a new shared style file is blocked.** Moving existing classes into a new file (for example `glossary-styles.js`) gives that file a `base_recount` of 0, since it does not exist at the diff base, so it fails even with the baseline updated. Two ways out: migrate those classes to tokens first and then move them, or waive them per line in the new file.
- **`white`/`black` count too.** `text-white` on a saturated background is common; replacing it means choosing the matching token, not another hard-coded color.
- **The portal's component-health page is not live data.** `tools/portal/src/interactive/tools/component-health.jsx` embeds a hard-coded snapshot (the page states a snapshot date of 2026-04-17) that does not follow the scanner; the page no longer shows the grouping, and the current palette state is the baseline.
- **Tests hold only part of this.** `tests/lint/test_check_design_token_usage.py` holds what counts as a palette class, that comments are judged by the parser (a `/*` inside a string is not a comment), the per-line waiver, the four failing cases, that head may not exceed `base_recount` (uncommenting and turning a JSDoc block into a template literal fail; a rename and a counting change pass; `diff.mnemonicPrefix` does not change the result), that a parse error is exit 2, that `palette-ok` inside a string is no waiver, that the bypass does not cover palette classes, that `.js` is counted, and that the repo's baseline matches head; `tests/dx/test_scan_component_health.py` holds that the scanner and the lint import the same function and compute the baseline's number for every registered tool, plus the exclusion of archived tools and the `archive_candidates` criteria. The Tier score thresholds, the per-signal scoring rules and the `token_group` grouping rule have no direct unit test.

## Alternatives Considered

| Option | Why not chosen |
|---|---|
| Keep the single `appears_in` signal | Systematically underrates standalone portal tools |
| 10 or more signals | High maintenance cost; calibration needs regression data |
| Machine-learning classifier | Only a few dozen tools, and no labelled training set |
| Block only lines added in the current diff | The backlog never goes down and progress is invisible; editing one line can count that line's existing classes as new |
| Block only `slate-*` and allow `gray-*` | Both serve the same purpose, so switching family bypasses it; and it does not match the scanner's list |
| A baseline of the repo-wide total only | When one file drops and another rises the total is unchanged, so new classes get through |
| Compare with the numbers in the diff base's baseline file | A change in what counts moves the numbers, so new classes and a different measure look the same; a moved file becomes a new entry |
| Block a rise only when this diff's added lines carry a palette class | Uncommenting existing classes (deleting only `/*` and `*/`) leaves no class on the changed lines, so the new classes pass |
| The ratio `token_density = tokens / (tokens + palette)` as progress | Never implemented; a small tool (3 tokens, 0 palette) has a ratio of 1.0 without being mature; per-file counts say directly how much is left |
| Set `tailwind.config.theme.colors` to tokens only right away | The 1513 existing occurrences would lose their color at once; kept as the end state |

## Related

- `scripts/tools/_lib_palette.py` (the palette list and counting function)
- `scripts/tools/lint/check_design_token_usage.py`, `tools/portal/palette-baseline.json` (the lint and its baseline)
- `scripts/tools/dx/scan_component_health.py` (the scanner)
- [`dev-rules.md`](../internal/dev-rules.md) S1 (palette rule and waiver syntax), §T tool lifecycle
- [`component-health-snapshot.md`](../internal/component-health-snapshot.md)
