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

Revised 2026-12-01: decision 2 now reads "every new palette class is blocked, existing ones are not forced out; progress is a per-file count", carried out by an ESLint rule and ESLint's built-in bulk suppressions, and the end state with its trigger is recorded. The `token_density` ratio is no longer the progress metric.

Revised 2026-12-01: when the palette reports a file's exemption directives suppress rise, or a reason appears that the base does not have, the diff check now fails instead of only listing them; an author who judges the exemption legitimate lets it through with `bypass-lint: palette-exemption` in the PR description.

Revised 2026-12-02: decision 4 added: hard-coded hex colors, px in inline styles, and the saturated error/warning token used as text now go through the same ESLint rules plus bulk suppressions, each rule counted on its own and with its own bypass name. The previous Python line-by-line lint and its `/* token-exempt */` marker are no longer used. The diff check and the make targets were renamed so they no longer name only the palette. Taking a rule out of the ratchet (or renaming it) also fails, and is let through by the bypass name the base gives that rule.

## Decision

1. **Tier is the sum of five signals, not "how many documents reference the tool"** (the registry's `appears_in`). `appears_in` is still copied into the output but is not scored. This part is produced by `scripts/tools/dx/scan_component_health.py`, which scans every portal interactive tool registered in `docs/assets/tool-registry.yaml`.
2. **Hard-coded Tailwind palette classes may only go down: any file whose palette count rises above its record is blocked; existing ones are not forced out. Migration progress is a per-file count.** The ESLint rule `da/no-tailwind-palette` does the counting, the per-file ceiling lives in ESLint's bulk suppressions file, and the scanner reads that file instead of counting on its own. A palette class is a Tailwind class that hard-codes a color, such as `text-gray-600`, `bg-red-50` or `text-white`; it does not flip in the dark theme. A design token is a CSS variable such as `var(--da-color-…)`, which flips under `[data-theme="dark"]`.
3. **End state**: once the palette suppressions sum to zero and every exempted line has moved to a token or has a matching theme color, jsx-loader sets `tailwind.config.theme.colors` to tokens only, so even classes assembled from strings are closed off by the mechanism itself. This step has not been taken; its trigger is below.
4. **Hard-coded hex colors, px in inline styles, and the saturated error/warning token used as text go through the same mechanism.** Three ESLint rules, `da/no-hardcoded-hex`, `da/no-hardcoded-px` and `da/no-saturated-text-token`, share the palette rule's configuration, scope, bulk suppressions and diff check: existing reports are recorded in the suppressions, and any file whose count of any rule rises is blocked, each rule counted on its own. The count records no positions, so removing one report and adding another of the same rule in the same file is not caught (see Consequences and Known Limitations). Which rules use this mechanism is recorded in one place, `tools/portal/eslint-rules/ratchet-rules.json`, which also gives each rule a bypass name.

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

Running `python3 scripts/tools/dx/scan_component_health.py --stdout --today 2026-12-01` gives, for this tool (excerpt):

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

**What counts as a palette class.** There is one list, in `tools/portal/eslint-rules/palette-rule.json`: a color utility (`bg-`, `text-`, `border-` including the logical `border-s-`/`border-e-`, `ring-`, `ring-offset-`, `from-`/`to-`/`via-`, `divide-`, `placeholder-`, `outline-`, `fill-`, `stroke-`, `shadow-` and similar) followed by one of the 22 Tailwind v3 default color families with a shade (`slate` `gray` `zinc` `neutral` `stone` `red` `orange` `amber` `yellow` `lime` `green` `emerald` `teal` `cyan` `sky` `blue` `indigo` `violet` `purple` `fuchsia` `pink` `rose`, shades 50–950), or by `white`/`black`. Prefixes such as `md:` and `hover:` and opacity suffixes such as `/50` still count; a match that continues a longer word does not (`border-ss-red-500`, `text-red-5000`). `gray-*` is treated like every other family; there is no permitted neutral palette.

**Who counts.** The ESLint rule `da/no-tailwind-palette` (`tools/portal/eslint-rules/no-tailwind-palette.js`, configured in `tools/portal/eslint.config.mjs`) visits the strings in the syntax tree that reach the page: string literals (JSX attribute values included), each fixed chunk of a template literal, and JSX text, and reports each palette class once. ESLint's parser decides what is a comment, so text in a comment does not count, a `/*` inside a string opens no comment, and code after a `\r` or U+2028 line break still counts. Strings are read by their decoded value, so an escaped `\u0074ext-red-500` counts too. The scope is every JavaScript-family file under `tools/portal/` (`.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.mts`, `.cts`, the four TypeScript ones through `@typescript-eslint/parser`), because esbuild bundles whatever an entry imports, not only `src/`. Two places are excluded: `tools/portal/node_modules/` (npm dependencies, not our code; a `node_modules/` under `src/` is still checked) and `tools/portal/tests/` (Vitest specs, never bundled). The build writes to `docs/assets/dist/`, outside this tree. Whether the scope misses anything is checked by a test that bundles every entry with esbuild's metafile (the list of every file the build read): any input inside the repo and outside `tools/portal/node_modules` that the lint does not cover fails it; a bundled JSON file, which ESLint does not check, is decoded with `JSON.parse` and must hold no palette class in any key or string value. a leading YAML front matter block is replaced with as many blank lines by a processor (ESLint's hook for rewriting the source before parsing), as the build does. A file that does not parse is an ESLint error, never a count of 0.

**Where the ceiling lives.** Existing classes are recorded in ESLint's bulk suppressions file `tools/portal/eslint-suppressions.json` (built in since ESLint 9.24: `{file: {rule: {count: N}}}`, keys relative to `tools/portal`). ESLint itself fails in two cases: a file with more reports than its recorded count (exit 1, listing every report in that file), and a file with fewer (exit 2, suggesting a prune). So after removing palette classes, deleting a file or renaming one, run `make eslint-suppressions` (`--prune-suppressions`, then `--suppress-rule` for each rule in `ratchet-rules.json`) and commit it with the code. The day-to-day check is `make lint-portal-eslint`; pre-commit and CI run it as the `portal-eslint` and `eslint-suppressions-diff` hooks.

**Why the diff base is compared as well.** `--suppress-rule` writes every current report into the file, absorbing newly added classes along with the rest. `scripts/tools/lint/check_eslint_suppressions.py` closes that gap: it reads only the JSON, compares the current suppressions with the diff base's file by file and rule by rule, and exits 1 when any file's count of any rule rose; a drop in one rule does not pay for a rise in another. A renamed file is matched to its old key with `git diff --name-status -M -z`; a file absent at the diff base counts 0 there. A rule other than those in `ratchet-rules.json` in the suppressions also fails. A failure to read git, the JSON or `ratchet-rules.json` is exit 2. When the diff base has no suppressions file yet (the change that introduces it), there is nothing to compare: exit 0 with a note; when a rule is not yet in the diff base's `ratchet-rules.json` (the change that introduces that rule), its counts and exemptions are the baseline, listed and not compared. The other way round, a rule the diff base has and the head does not (taken out of the ratchet, or renamed: a rename is a removal plus an introduction) exits 1; otherwise deleting its json line, its suppressions and its directives would dismantle the whole rule. The only way through is the bypass name the diff base's `ratchet-rules.json` gives that rule in the PR description (the new name after a rename does not count). When the diff base has no `ratchet-rules.json` (before it existed), only the palette rule is ratcheted and its name is `palette-exemption`.

**Exemptions.** The same for all four rules: on the line above, write (the palette rule as the example):

```js
// eslint-disable-next-line da/no-tailwind-palette -- dark code preview
```

In JSX: `{/* eslint-disable-next-line da/no-tailwind-palette -- dark code preview */}`. This is the only accepted form, enforced by `@eslint-community/eslint-plugin-eslint-comments` and ESLint's `reportUnusedDisableDirectives`: no reason after `--`, a file- or block-wide disable (`/* eslint-disable */`), another directive form or inline configuration, and a directive that suppresses nothing are all errors. The diff check also uses ESLint's Node API to read, for each changed file at the base and at head, the reports a directive suppressed (`suppressedMessages`), and compares their number file by file and rule by rule: when it rises, or a reason appears that the base does not have, it lists every directive of that file with its line, reason and how many reports it suppressed (`file:line -- reason (N 個)`), and exits 1. It compares reports, not directives, so more classes on an already exempted line, a directive moved to a line with more classes, and one directive over a multi-line template literal are all blocked as long as they raise the file's total (see the known limits for trades within one file). Which files are compared is ESLint's own answer (`isPathIgnored` and the file's config); the Python side keeps no copy of the scope.

When a new exemption is legitimate, put the bypass block of [`lint-policy.md`](../internal/lint-policy.md) §4 in the PR description (not the commit message), with `reason:` on its own line. The name depends on the rule (`ratchet-rules.json`): `palette-exemption` for palette classes, `hex-exemption` for hex, `px-exemption` for px, `text-token-exemption` for the saturated token as text; a name lets through only its own rule's exemptions, so when two rules grow the PR needs two blocks.

```text
bypass-lint: palette-exemption
reason: the code preview is dark in both themes on purpose
```

The check reads the PR description from the `PR_BODY` environment variable: CI's Lint job sets it; locally, running pre-commit, `make lint-portal-eslint`, `make eslint-suppressions` or `make pr-preflight`, pass it the same way as `PR_BODY='…'` (running the script directly also accepts `--pr-body-file`). With the block present the listing above is still printed, the reason is printed too, the exit code is 0, and a reviewer confirms each entry. The bypass lets only exemption growth through: a rise in the suppressions count still exits 1. The block on one line (`bypass-lint: palette-exemption — reason`), no `reason:` line, or the name of another lint or another rule does not count. The parser is currently looser than this format (a block inside an HTML comment or a code fence is read too, for example); tightening it is [#4442](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4442).

The bypass holds for the whole PR, not for particular files or a number of exemptions: once it is there, exemptions the PR adds later go through as well, so the reviewer checks each listing. CI's main workflow does not rerun when the PR description is edited; after adding the bypass, rerun the job by hand or push another commit.

**How progress is read.** The suppressions' sum is what is left to migrate: 1513 occurrences in 32 files at head on 2026-12-01, file by file the same as the previous Python counter on the same tree. The scanner's `tailwind_palette` is that file's count in the suppressions (0 when absent), and `summary.palette_suppressions` reports the file count and sum, so the scanner and the lint always agree. `token_group` (the A/B/C grouping) stays as a reference signal that blocks nothing; its rule is the code:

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

`tools/portal/src/interactive/tools/_common/format/severity.js` is recorded as 4 in the suppressions:

```js {.quote src="tools/portal/src/interactive/tools/_common/format/severity.js"}
function severityBadgeClass(severity) {
  return severity === 'critical' ? 'bg-red-100 text-red-700' : 'bg-amber-100 text-amber-700';
}
```

Append `export const DEMO = 'text-gray-500';` and, in `tools/portal`, run `npx eslint src/interactive/tools/_common/format/severity.js`: exit 1, output (excerpt; above the ceiling ESLint lists every report in the file):

```text
  19:36  error  raw Tailwind palette class 'bg-red-100' does not re-theme in dark mode — use a --da-color-* token (ADR-013)      da/no-tailwind-palette
  19:64  error  raw Tailwind palette class 'text-amber-700' does not re-theme in dark mode — use a --da-color-* token (ADR-013)  da/no-tailwind-palette
  23:21  error  raw Tailwind palette class 'text-gray-500' does not re-theme in dark mode — use a --da-color-* token (ADR-013)   da/no-tailwind-palette

✖ 5 problems (5 errors, 0 warnings)
```

Running `npx eslint . --suppress-rule da/no-tailwind-palette` instead writes the count as 5 and ESLint itself passes; `python3 scripts/tools/lint/check_eslint_suppressions.py` then exits 1:

```text
  src/interactive/tools/_common/format/severity.js: da/no-tailwind-palette count rose 4 -> 5 against the diff base
```

The other way round, moving line 19 to tokens without updating the suppressions makes ESLint exit 2 with `There are suppressions left that do not occur anymore.` and a hint to rerun with `--prune-suppressions`.

### The other three rules: hex, px, the saturated token as text

Like the palette rule, the three rules read only the strings and object properties the parser hands them and never look at comments, so a `/*` or `//` inside a string does not make the code after it go unchecked.

For the px rule a style object is an object literal in a JSX `style={…}`, reached through ternaries, the logical operators `&&` and `||`, call arguments (`merge({ … })`) and spreads inside the object (`...(open && { padding: 12 })`); and a variable named `style` or ending in `Style` (`const badgeStyle = { … }`). The saturated-token rule reads a foreground key's whole value: every branch of a ternary and of `&&` and `||`, template `${…}` and call arguments.

| Rule | Reports | Does not report |
|---|---|---|
| `da/no-hardcoded-hex` | 3-, 4-, 6- or 8-digit hex colors in strings, fixed template-literal chunks and JSX text | `#fff`, `#000`, `#ffffff`, `#000000`; HTML entities such as `&#8987;`; a hex run followed by a letter, digit or `-` (`#dba-alerts`) |
| `da/no-hardcoded-px` | in a style object, every px length in a property's string value, and a bare number React turns into px (`padding: 12`). What counts as a style object is in the paragraph above the table. Also an HTML `style="…"` attribute inside a string or template | 0, 1, 2 px and below (borders and hairlines); non-px units such as `%`, `vh`, `em`, `rem`, `fr`, `ms`; properties React does not add px to (`opacity`, `zIndex`, `flex`, `fontWeight`, `lineHeight` and so on); CSS variables starting with `--`; objects with other names |
| `da/no-saturated-text-token` | the Tailwind class `text-[color:var(--da-color-error)]` (or `-warning`); a `color`/`text`/`textColor` property with the bare `var(--da-color-error)`/`-warning` anywhere in its value (see the paragraph above the table); a CSS declaration `color: var(--da-color-error)` inside a string | `-error-text`, `-warning-text` (the fix) and `-soft`; keys such as `background`, `border`, `stroke`, `fill`; `info` and `success` (already AA as text) |

The saturated `--da-color-error` and `--da-color-warning` give 3.76:1 and 2.15:1 as text on the light page, below the WCAG 1.4.3 AA floor of 4.5:1; the `-text` variants are the colors checked for AA as text.

What the rules can see has limits; these are invisible to them and left to review (reasons under Consequences and Known Limitations):

- Objects not named `style`/`…Style`, such as a style sheet `const styles = { td: { padding: '12px' } }`, or `const s = { … }` followed by `style={s}`.
- Values passed through a variable: `color: c`, `padding: gap`.
- A px value that is a call or a call's argument, such as `padding: px(12)`.
- px inside a `<style>` block or a CSS rule in a string (`.x { padding: 12px }`); for HTML only the `style="…"` attribute shape is read.

#### Example: code after a `/*` inside a string is still checked

```jsx
const cmd = 'du -sh /* | sort -rh';
const accent = '#3b82f6';
export const Badge = () => (
  <span style={{ padding: '4px 12px', color: 'var(--da-color-error)' }}>{cmd}</span>
);
export { accent };
```

With this under `tools/portal/src/`, running `npx eslint <file>` in `tools/portal` exits 1:

```text
  2:16  error  hardcoded hex color '#3b82f6' — use a --da-color-* token (ADR-013)                                                          da/no-hardcoded-hex
  4:27  error  hardcoded px '4px' in padding — use a --da-space-* or --da-font-size-* token (ADR-013)                                      da/no-hardcoded-px
  4:27  error  hardcoded px '12px' in padding — use a --da-space-* or --da-font-size-* token (ADR-013)                                     da/no-hardcoded-px
  4:46  error  saturated var(--da-color-error) used as text color — fails WCAG AA contrast in light theme; use var(--da-color-error-text)  da/no-saturated-text-token

✖ 4 problems (4 errors, 0 warnings)
```

The previous Python lint, which stripped comments with regular expressions, took the `/*` in the line-1 string for the start of a comment, skipped everything from line 2 on, and reported nothing for this snippet.

### End state and its trigger

A class assembled by concatenation or a template literal (for example `'bg-' + color + '-500'`) is not a whole class in the source, so the rule cannot see it. The way to close that is to stop Tailwind from generating palette classes at all: when jsx-loader loads Tailwind, set `tailwind.config.theme.colors` to entries that map to `--da-color-*` only, with no default families.

Trigger: the `da/no-tailwind-palette` entries of `eslint-suppressions.json` sum to 0, and every line carrying a palette exemption directive has moved to a token or has a matching theme color (reports a directive suppresses are not in the suppressions, so those lines are still there when the sum is 0). Not before: setting it now would strip the color from all 1513 occurrences at once.

## Background

**Ranking by references alone systematically underrates standalone tools.** The early scanner judged Tier solely by `appears_in` (how many documents reference a tool): a tool referenced by many documents went to Tier 1, while an equally complex portal tool mentioned in only one document fell to Tier 3. Tier decides the order of token migration and how the regression-test budget is spent, so a wrong ranking misdirects the effort.

**Palette classes do not flip, and they must be measured one way.** Hard-coded Tailwind palette classes keep their color under `[data-theme="dark"]`; no CSS in the repo overrides them. `gray` and `slate` serve the same purposes (neutral foreground, borders, backgrounds), so blocking only one of them blocks nothing. To track a migration, what the lint blocks and what the scanner counts have to be the same number; otherwise the two disagree and progress cannot be judged.

**Counting belongs to a tool that understands JavaScript.** Only a JavaScript parser can say reliably which text is code and which is a comment; taking the source apart by hand keeps going wrong in corners such as comments, a `/*` inside a string, and line breaks other than `\n`. ESLint already has the parser, a rule interface that walks the syntax tree, and bulk suppressions that may only go down. The hex, px and saturated-token checks used to be a Python line-by-line lint that looked only at lines added in the current diff and stripped comments with regular expressions too: a `/*` inside a string (a shell command such as `du -sh /*`, for example) left the next few dozen lines, or the rest of the file, unchecked; the px check only looked at a line that also contained `style=`, and only at the first number after the colon.

## Consequences and Known Limitations

- **The weights are guesses, not calibrated.** Adding the five signals equally and every tier threshold are estimates that have not been checked against actual migration results; the group thresholds (80/20, palette and hex each ≤5) are likewise hard-coded.
- **Recency needs the full git history.** Dates come from `git log`; in a shallow clone (one that fetched only the latest commits), many files' last-modified date falls on the clone's boundary commit, which distorts Recency and `first_commit` and, through them, `archive_candidates`.
- **Writer is only 0 or 2.** It relies on matching the key name and source strings, with no middle value; a name that happens to contain heatmap, setup and the like also gets 2.
- **The scanner only advises.** It only reads and is not wired into pre-commit or CI; its output file `docs/internal/component-health-snapshot.json` is listed in `.gitignore`. A suppressions file it cannot read or parse is exit 2, never "everything migrated". What blocks is the ESLint rule and the diff check.
- **The suppressions are maintained with the code.** Removing reports, deleting a file or renaming one needs `make eslint-suppressions`; two PRs that change the count of the same file conflict on the same block, and rerunning after the rebase resolves it.
- **A rename relies on the diff check to map it back.** ESLint keys suppressions by path, so after a rename the new path has no entry and the old one is left over; rerunning `make eslint-suppressions` moves the key, and the diff check maps the new key to the old one through git's rename pairing. Pairing uses git's default similarity threshold; a move with heavy edits is seen as a delete plus a new file, the new file counts 0 at the base, and all its classes count as new.
- **Extracting classes into a new shared style file is blocked.** Moving existing classes into a new file (for example `glossary-styles.js`) gives that file no entry at the diff base, so its count starts at 0 and it fails. Two ways out: migrate those classes to tokens first and then move them, or exempt them line by line in the new file.
- **The count blocks a rise, not a swap within one file and rule.** Bulk suppressions keep one number per file and rule, with no positions or contents: removing one existing report and adding a new one of the same rule in the same file leaves the count unchanged, so ESLint and the diff check both pass; review has to catch it in the diff. Blocking it would mean comparing every report's content at the base and the head (the hex value, the px property), and the same value moved elsewhere would still pass; not done for now.
- **Above the ceiling ESLint lists the whole file.** Bulk suppressions record a count, not positions, so ESLint cannot point at the one extra class; the diff shows it.
- **Node and the portal's npm dependencies are required.** `make portal-deps` installs `tools/portal/node_modules`; without them the check fails, never passes. ESLint and `@typescript-eslint/parser` are locked to the same version as in `tests/e2e`, compared across the two lockfiles by `tests/shared/test_toolchain_pin_parity.py`.
- **Assembled classes are invisible.** See the end state above; until then, review catches them. Colors taken through `theme()` (for example `bg-[theme(colors.red.500)]`) are not counted either.
- **A new exemption needs the author to let it through by name in the PR description, then a human reviewer.** Adding an exemption directive to an existing palette line frees one count, which a new unexempted class on another line can take with no change in the suppressions total; more classes on an already exempted line, or one directive over a whole multi-line template literal, add no new directive line to the diff either. So a rise in suppressed reports is blocked, and a legitimate exemption goes through with that rule's bypass name (for example `bypass-lint: palette-exemption`): the bypass stays in the PR description, and the reviewer checks it against every exemption the check lists (file, line, reason, count). The cost is that every legitimate new exemption needs that block. It compares each file's **total** of suppressed reports per rule, so a trade within one file and rule is not caught: one exempted line losing a class while another gains one, or a class on the same line swapped for another, leaves the total unchanged, fails nothing and lists nothing; review has to catch it in the diff.
- **The existing hex, px and saturated-token reports went into the suppressions at once.** The previous lint looked only at lines added in the diff, so existing ones were never required to change; when the three rules came in, all of them were recorded as the baseline: 4 hex, 123 px and 39 saturated-token reports. 91 of the 123 px are in `…Style` variables (most of them in `multi-tenant-comparison.jsx`), which the previous lint could not see at all. The 4 hex reports are issue numbers inside strings (numbers such as `(#3778)` made only of hex digits); like the previous lint, the rule cannot tell they are not colors.
- **The px rule tells a style object by its name.** When an object is defined outside JSX, the variable name (`style`, `…Style`) is the only sign it is a style; the nested objects of a `styles` sheet follow a naming convention too, but one level down they look like any configuration data, so extending to them needs a naming rule decided first and taken into the baseline together; left for later. An object passed through a variable into `style={s}` needs data-flow tracking, which the rule does not do. When a value is a call (`px(12)`), the argument is not necessarily px (it may be rem or a multiplier), so reporting it would mostly be false positives. Rules in `<style>` blocks and CSS strings belong to CSS files; the previous lint did not read them either.
- **Layout px are exempted line by line too.** A px with no matching token, such as a layout width, used to pass with a trailing `/* token-exempt: reason */`; it is now an exemption directive, and adding one needs `px-exemption` in the PR description. `/* token-exempt */` has no effect any more.
- **`white`/`black` count too.** `text-white` on a saturated background is common; replacing it means choosing the matching token, not another hard-coded color.
- **The portal's component-health page is not live data.** `tools/portal/src/interactive/tools/component-health.jsx` embeds a hard-coded snapshot (the page states a snapshot date of 2026-04-17) that does not follow the scanner; the page no longer shows the grouping, and the current palette state is the suppressions file.
- **Tests hold only part of this.** `tools/portal/tests/eslint-design-token-rules.test.ts` holds what the hex, px and saturated-token rules report (including that code after a `/*` or `//` inside a string is checked, measured on the actual contents of `runbook-viewer.jsx` and `cicd-setup-wizard/utils/generators.js`), and that `ratchet-rules.json` matches the plugin's rules and every one is on in every config block; `tools/portal/tests/eslint-palette-rule.test.ts` (`make test-portal`) holds what counts as a palette class, that comments are judged by the parser (deleting `/* */` counts, a JSDoc block turned into a template literal counts, a `/*` in a string does not affect what follows), `\r` and U+2028 line breaks, template literals and JSX, front matter, `.tsx`, the four failing exemption shapes, the lint scope against esbuild's metafile (every rule on, including `.mjs`/`.cjs`/`.mts`/`.cts` imported from outside `src/` and a nested `node_modules`), and that no nested `eslint.config.*` exists under `tools/portal`; `tests/lint/test_check_eslint_suppressions.py` holds the diff check (a rise in each rule on its own, a drop in one rule not paying for a rise in another, a new file, a rename, a rename that also adds, another rule, git and JSON failures, `diff.mnemonicPrefix`, listing and failing when suppressed reports rise, including more classes on an exempted line, a new directive, a moved directive and a multi-line template literal; exemptions in a file renamed into the scope from tests/ or from a non-JS suffix counting from 0; the PR-description bypass passing and printing its reason, read from `--pr-body-file` too, and no bypass, a one-line block, no `reason:` and another lint's or another rule's bypass not passing, both bypasses needed when two rules grow, nor the bypass passing a suppressions count rise; a rule the diff base does not have only listed as the baseline, and a base without `ratchet-rules.json` still comparing the palette rule); `tests/dx/test_scan_component_health.py` holds that the scanner reads the suppressions and carries no list of its own, plus the exclusion of archived tools and the `archive_candidates` criteria. The Tier score thresholds, the per-signal scoring rules and the `token_group` grouping rule have no direct unit test.

## Alternatives Considered

| Option | Why not chosen |
|---|---|
| Keep the single `appears_in` signal | Systematically underrates standalone portal tools |
| 10 or more signals | High maintenance cost; calibration needs regression data |
| Machine-learning classifier | Only a few dozen tools, and no labelled training set |
| Block only lines added in the current diff | The backlog never goes down and progress is invisible; editing one line can count that line's existing classes as new |
| Block only `slate-*` and allow `gray-*` | Both serve the same purpose, so switching family bypasses it |
| List new exemptions without changing the exit code | More classes on an exempted line, or one directive over a multi-line template literal, add no new directive line to the diff; all that is left is a note in the CI log, easy to miss |
| A baseline of the repo-wide total only | When one file drops and another rises the total is unchanged, so new classes get through |
| Block a rise only when this diff's added lines carry a palette class | Uncommenting existing classes (deleting only `/*` and `*/`) leaves no class on the changed lines, so the new classes pass |
| Python line-by-line counting (the previous version, with the TypeScript parser locating comments) | Python taking JavaScript apart kept going wrong in corners (comments, a `/*` in a string, line-break characters, encoding, scan scope); ESLint's parser and bulk suppressions already provide the same function |
| Keep hex, px and the saturated token in the Python line-by-line lint and only fix how it strips comments | It is the same Python taking JavaScript apart, and the palette rule kept failing in exactly these corners; on ESLint the configuration, scope, suppressions and diff check are shared |
| Keep the trailing `/* token-exempt */` marker | The marker needs no reason and leaves no record when added; next to the palette rule's exemption directives it would be a second syntax, and the diff check cannot count it |
| One bypass name for all four rules | A reason written for one px exemption would also let through palette or hex exemptions the same PR adds; with separate names the PR description says which kind it vouches for |
| The ratio `token_density = tokens / (tokens + palette)` as progress | Never implemented; a small tool (3 tokens, 0 palette) has a ratio of 1.0 without being mature; per-file counts say directly how much is left |
| Set `tailwind.config.theme.colors` to tokens only right away | The 1513 existing occurrences would lose their color at once; kept as the end state |

## Related

- `tools/portal/eslint-rules/` (`ratchet-rules.json` the rules and their bypass names, `palette-rule.json` the palette list, `no-tailwind-palette.js` and `design-tokens.js` the rules), `tools/portal/eslint.config.mjs`
- `tools/portal/eslint-suppressions.json` (per-file, per-rule ceilings), `scripts/tools/lint/check_eslint_suppressions.py` (the comparison with the diff base)
- `scripts/tools/dx/scan_component_health.py` (the scanner)
- [`dev-rules.md`](../internal/dev-rules.md) S1 (palette and design-token rules, exemption syntax), §T tool lifecycle
- [`component-health-snapshot.md`](../internal/component-health-snapshot.md)
