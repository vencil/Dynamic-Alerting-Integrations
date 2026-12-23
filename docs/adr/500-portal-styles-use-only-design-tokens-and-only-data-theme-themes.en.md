---
title: "ADR-500: Portal styles use only design tokens and only `[data-theme]` themes, and ESLint lets existing violations only shrink"
tags: [adr, design-tokens, dark-mode, eslint]
audience: [frontend-developers, designers, maintainers]
version: v2.9.0
lang: en
---
# ADR-500: Portal styles use only design tokens and only `[data-theme]` themes, and ESLint lets existing violations only shrink

> **Language / 語言：** **English (Current)** | [中文](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)

**Decision in brief**: three rules govern the portal's styles.

1. **Design tokens only**: colors, spacing and font sizes reference the `--da-*` CSS variables in `docs/assets/design-tokens.css`; no built-in Tailwind palette class, hex color or px value is written directly.
2. **One theme track**: light and dark are decided only by the `data-theme` attribute on `<html>`; Tailwind's `dark:` variant is not used.
3. **Existing violations only shrink**: ESLint blocks new violations; old ones not migrated yet are recorded as a count per file and rule that may only go down.

## Status

**Accepted** (2026-04-16)

## Terms

- **Design token**: a semantic name for a style value such as a color or a spacing. Here it is a CSS variable, e.g. `--da-color-surface` (card background).
- **Tailwind palette class**: a class from Tailwind's built-in palette, e.g. `bg-red-100`, `text-gray-600`, `bg-white`. Its color is fixed and does not follow the theme.
- **Arbitrary value**: Tailwind's syntax for writing a CSS value in square brackets, e.g. `bg-[color:var(--da-color-surface)]`.
- **Bulk suppressions**: a built-in ESLint feature that records the number of existing reports in a file and stays quiet as long as the number is not exceeded.

## Background

- **Hardcoded colors do not switch.** Palette classes and hex colors keep their color in the dark theme; no CSS in the repository overrides them.
- **Two theme mechanisms conflict.** `dark:` follows a class or the OS, tokens follow `data-theme`, and nothing bridges them. Mixed on one screen they produce mismatches such as light text on a white background, and every color has to be written twice.
- **There is too much old code to fix at once.** Blocking only newly added lines does not show how much is left; blocking everything lets no change through. What is needed is a check that remembers the existing amount and keeps it from growing.

## Decision

### Design tokens only

- Write colors as arbitrary values that reference a token: `bg-[color:var(--da-color-*)]`, `text-[color:var(--da-color-*)]`, `border-[color:var(--da-color-*)]`, and likewise for the other color utilities.
- In `style` objects use `var(--da-color-*)` for colors, `var(--da-space-*)` for spacing and `var(--da-font-size-*)` for font sizes.
- Error and warning text uses `--da-color-error-text` and `--da-color-warning-text`. On white in the light theme, the saturated `--da-color-error` and `--da-color-warning` reach a contrast of only 3.76:1 and 2.15:1, below the 4.5:1 that WCAG AA requires for normal text.
- When a tool is migrated, migrate all of it, not just the key elements. A status color with no matching semantic token yet may stay for now, with a comment saying why; more than 20 left over counts as an unfinished migration, which review enforces.

For which token to choose, and for accessibility principles such as "state is never conveyed by color alone", see [design-system-guide §3.7](../internal/design-system-guide.md#37-無障礙狀態不能只靠顏色) (Chinese).

### Only `[data-theme]` selects the theme

A component writes its color once:

```jsx {.quote src="tools/portal/src/interactive/tools/alert-builder.jsx"}
          <div className="p-5 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)]">
```

The token has one value for light and one for dark:

```css {.quote src="docs/assets/design-tokens.css"}
:root {
// ...
  --da-color-surface:         #ffffff;
// ...
[data-theme="dark"] {
// ...
  --da-color-surface:         #1e293b;
```

So the card background is `#ffffff` under `<html data-theme="light">` and `#1e293b` under `<html data-theme="dark">`, with no change to the JSX. Components do not check which theme is active.

Users switch between Light / Dark / System; the choice is stored in `localStorage` under `__da_theme_pref`, and with nothing stored the page follows the OS. Switching sets only this one attribute and never adds the class `dark`:

```js {.quote src="tools/portal/src/pages/loader.js"}
    document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
```

Two checks keep `dark:` out:

- **Source**: the pre-commit hook `jsx-no-dark-variant` blocks a `dark:` directly followed by a class in the `.jsx` and `.js` files of `tools/portal/src/`. It only matches characters, so a complete `dark:bg-black` in a comment is blocked too.
- **Build**: Tailwind's `darkMode` is set to a variant that never matches. `:not(*)` means "not any element", so the rules `dark:` generates match nothing; `make portal-build` fails when it sees a rule containing `:not(*)`.

```js {.quote src="tools/portal/tailwind.config.mjs"}
  darkMode: ['variant', '&:not(*)'],
```

### CSS is generated at build time, and every class is checked to have styles

`make portal-build` generates `docs/assets/dist/tailwind.css` from the source files the bundles actually read. The file is not committed; instead of reviewing a diff, the build fails unless all of the following hold:

- Every class passed to a `className`, `class` or `*ClassName` attribute is defined in the generated CSS or in a stylesheet the page loads.
- No class in those attributes is assembled at runtime, such as `` `bg-${tone}-100` ``. Tailwind only recognizes whole words and cannot see it.
- No `<style>` is created at runtime. A component's own CSS goes in a file next to it with the same name (`Loading.jsx` → `Loading.css`), which the build appends to `tailwind.css`. The portal's CSP (the browser rules limiting what a page may load) therefore does not have to allow inline style tags.
- The number of values the check cannot follow (props, imports, function results) and of classes without CSS equals `tools/portal/tailwind-baseline.json` exactly. If it rises, fix the code; if it falls, lower the baseline. A class without CSS also needs a reason in `noCssReason()` in `tailwind-build.mjs`; changing the baseline alone does not let it pass.

Tailwind generates no rule for an opacity such as `/30` appended to a `var()` color, and this check blocks it. Write the opacity into the color itself: `border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]`.

### ESLint rules: existing violations only shrink

Four rules are listed in `tools/portal/eslint-rules/ratchet-rules.json`:

| Rule | Reports | Does not report |
|---|---|---|
| `da/no-tailwind-palette` | A color utility followed by a built-in Tailwind family and shade, or by `white`/`black`; `gray-*` counts too. The list is in `palette-rule.json` | Text in comments |
| `da/no-hardcoded-hex` | Hex colors in strings, template literals and JSX text | `#fff` and `#000` (six-digit forms included); a digits-only number inside other text, outside a styling context (e.g. `'see #3778'`, read as an issue number; a string that is only `'#3778'` is still reported) |
| `da/no-hardcoded-px` | px in style objects, including bare numbers React turns into px and `px(12)`; the CSS of `style="…"` and `{ … }` blocks inside strings | 2px and below (borders); other units such as `%` and `rem`; unitless properties such as `opacity` and `zIndex` |
| `da/no-saturated-text-token` | The saturated `--da-color-error`/`-warning` used as text color | The `-text` variants; use as background, border or icon fill |

The scope is every JavaScript/TypeScript file under `tools/portal/`, excluding only `node_modules/` and `tests/`. The exact criteria of each rule are in the comments of `eslint-rules/design-tokens.js` and `no-tailwind-palette.js`.

#### Example

Add `demo-badge.jsx` under `tools/portal/src/interactive/tools/`:

```jsx
const ErrorBadge = ({ n }) => (
  <span className="bg-red-100" style={{ padding: '12px', borderColor: '#f87171' }}>
    <b className="text-[color:var(--da-color-error)]">{n}</b>
  </span>
);

export { ErrorBadge };
```

In `tools/portal`, `npx --no-install eslint src/interactive/tools/demo-badge.jsx` exits 1:

```text
  2:19  error  raw Tailwind palette class 'bg-red-100' does not re-theme in dark mode — use a --da-color-* token (ADR-500)                 da/no-tailwind-palette
  2:50  error  hardcoded px '12px' in padding — use a --da-space-* or --da-font-size-* token (ADR-500)                                     da/no-hardcoded-px
  2:71  error  hardcoded hex color '#f87171' — use a --da-color-* token (ADR-500)                                                          da/no-hardcoded-hex
  3:18  error  saturated var(--da-color-error) used as text color — fails WCAG AA contrast in light theme; use var(--da-color-error-text)  da/no-saturated-text-token

✖ 4 problems (4 errors, 0 warnings)
```

Changed to the following, the same command exits 0:

```jsx
const ErrorBadge = ({ n }) => (
  <span className="bg-[color:var(--da-color-error-soft)]" style={{ padding: 'var(--da-space-3)', borderColor: 'var(--da-color-error)' }}>
    <b className="text-[color:var(--da-color-error-text)]">{n}</b>
  </span>
);

export { ErrorBadge };
```

#### Where the limits are kept and how they are enforced

`make lint-portal-eslint` runs two steps; the pre-commit hooks `portal-eslint` and `eslint-suppressions-diff` are the same two, and the CI Lint job runs them on every PR.

1. **ESLint compares the current counts.** Existing violations are recorded as "file → rule → count" in `tools/portal/eslint-suppressions.json`. A file with more reports than recorded fails, and so does one whose record was not updated after a migration. A new file has no record, so any violation in it is new.
2. **`check_eslint_suppressions.py` compares with the diff base (where the branch forked from main).** A rise in any file's count of any rule fails, so ESLint's `--suppress-rule` cannot absorb new violations into the record. Changed files are also compared report by report: removing an old violation and adding one with a different value is blocked even though the count is unchanged.

After migrating violations, deleting or renaming a file, run `make eslint-suppressions` to rewrite the record and commit it with the code. A renamed file is matched to its old path through git's rename detection.

#### Deliberate exceptions

For a value with no matching token (such as a layout's maximum width), write the exemption and its reason on the line above:

```jsx {.quote src="tools/portal/src/interactive/tools/operator-setup-wizard.jsx"}
{/* eslint-disable-next-line da/no-hardcoded-px -- page content max width */}
<div style={{ maxWidth: '900px', margin: '0 auto' }}>
```

This is the only accepted form: a missing reason, disabling a whole file, or a directive that suppresses nothing is an error. Every suppressed report must also be recorded in `tools/portal/eslint-directive-baseline.json`, and one too many or too few is blocked; `make eslint-suppressions` generates the file, so a reviewer sees the directive, its reason and this record in the same diff.

#### End state

Once no palette class is left, set `theme.colors` in `tools/portal/tailwind.config.mjs` to only the colors that map to `--da-color-*`, and Tailwind stops generating any built-in palette color. The condition is that the total of `da/no-tailwind-palette` in the suppressions is 0 and no directive exempts that rule. Setting it earlier would strip the color from everything not yet migrated.

## Consequences and Known Limitations

- **Class names get longer** and are harder to read than `bg-blue-600`.
- **A flawed token affects every tool**, and fixing it fixes them all at once. `undefined-tokens-check` blocks references to tokens that do not exist.
- **Palette classes not migrated yet still do not switch in the dark theme.** `eslint-suppressions.json` shows how many are left.
- **Contrast is only partly verified.** `design-token-text-contrast.test.ts` computes, in both themes, the contrast of the error/warning `-text` tokens and of secondary text (`--da-color-muted`) on common backgrounds; other pairs such as `info` and `success` have no such computation. On-screen contrast is measured by axe (an automated accessibility checker), only for the tools and states the tests open.
- **Forms the rules cannot see are left to review.** Mainly:
  - classes concatenated from strings outside a class attribute;
  - style objects imported from another file, passed as a function parameter or returned by a function, because the rules do no cross-file data-flow analysis;
  - px assembled at runtime (`` `${h}px` ``) or passed through a variable;
  - Tailwind's `bg-[theme(colors.red.500)]` and `p-[42px]`, and `el.style.padding = '12px'`.
- **Digits-only colors are judged by context, which can be wrong both ways.** `'1px solid #333'` as a string on its own is read as an issue number; an issue number in a translation key placed in a color property is read as a color.
- **The same value moved within a file is not caught.** The comparison uses the message, which names the value and not the position; comparing line numbers would flag everything after one line is added at the top of a file.
- **A count that rises because a rule was widened is only noted.** The check runs the new rule on the base content; if that already had as many reports, the rise does not count as new, and a reviewer confirms it.
- **Moving old classes to a new file is blocked**, because a new file's limit is 0. Migrate them to tokens first, then move them.
- **Over the limit, ESLint lists all of the file's reports** and cannot tell which one is new; the check in step 2 lists it.
- **The class check reads only JSX attributes.** Props of `React.createElement`, spread props and classes written directly to the DOM are neither checked nor counted.
- **Removing or renaming a rule is not blocked.** The check only prints a note; the reviewer reads the diff of `ratchet-rules.json`.
- **HTML under `docs/` is outside the `dark:` checks.** Tailwind does not scan it, so a `dark:` there has no effect and raises no error.

## Considered Alternatives

| Option | Why not |
|---|---|
| Migrate only the key elements, keep palette classes elsewhere | It looks finished while the dark theme is still broken, which hides the debt |
| Make `dark:` follow `[data-theme]` too | `dark:` would really take effect: a second theme track |
| Set both the class `dark` and `data-theme` when switching | A patch; there are still two sources |
| Leave `darkMode` unset (Tailwind's default) | A stray `dark:` follows the OS, not the theme button |
| `darkMode: 'class'`, relying on nobody adding the class `dark` | Once any component adds it, `dark:` silently takes effect |
| Generate the CSS on the spot with a Tailwind script in the browser | A stray `dark:` only shows once a screen renders; offline deployments need the script prepared separately |
| Commit the generated CSS and review its diff | It needs a human to read it; the build check is mechanical |
| Block only lines the diff adds | It shows no progress; touching a line counts that line's old violations as new |
| Record only a repository-wide total | A drop in one file can pay for a rise in another |
| Check line by line with regular expressions | They cannot tell comments, strings and code apart; ESLint already has a parser and bulk suppressions |
| Release exemptions through the PR description | A push to main has no PR description, and the release leaves no trace in the repository |
| Set `theme.colors` now | Everything not yet migrated would lose its color at once; kept as the end state |

## References

- [`dev-rules.md` S1](../internal/dev-rules.md) — the day-to-day rules for writing JSX and the exemption syntax (Chinese)
- [`design-system-guide.md`](../internal/design-system-guide.md) — token naming, usage and accessibility principles (Chinese)
- Implementation: `docs/assets/design-tokens.css`, `tools/portal/tailwind.config.mjs`, `tools/portal/tailwind-build.mjs`, `tools/portal/eslint.config.mjs`, `tools/portal/eslint-rules/`, `scripts/tools/lint/check_eslint_suppressions.py`
- Tests: `tailwind-build.test.ts`, `eslint-palette-rule.test.ts` and `eslint-design-token-rules.test.ts` in `tools/portal/tests/`; `tests/lint/test_check_eslint_suppressions.py`; `tests/e2e/theme-single-track.spec.ts`
