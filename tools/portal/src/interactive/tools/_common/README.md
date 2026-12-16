# `_common/` — code the portal tools share

Modules here are not owned by any one tool: React hooks, presentational
components, the tenant-api request layer, parsers and validators, and the
static data they read. A symbol tied to one tool's endpoint, fixture or
domain model stays in that tool's own directory instead (for example
`tenant-manager/hooks/useTenantData.js`, which calls
`/api/v1/tenants/search`).

This is plain ESM source. esbuild (`tools/portal/build.mjs`) bundles it into
each tool through the normal `import` graph; there is no loader-side
registration and nothing to order by hand. How the multi-file pattern works,
and which gates enforce it, is written once in
[`docs/internal/jsx-multi-file-pattern.md`](../../../../../../docs/internal/jsx-multi-file-pattern.md).

---

## What lives here

One row per subdirectory. The file list is not repeated here: `ls` it.
`tests/shared/test_portal_common_readme.py` fails when this table and the
directory disagree, and when a file this README names does not exist.

| Subdirectory | What goes in it |
|---|---|
| `api/` | The tenant-api request layer: `api/api-fetch.js` is the only place that sends a request (ADR-027 §9 item 4); `api/api-request.js` gives one answer shape (`apiRequest`／`useApiMutation`: ok, http, network or aborted; 429 retry; never a local-only success); `api/classify-error.js` maps an error code to a remedy and a UI message |
| `auth/` | Sign-in redirect handling for the logged-in portal |
| `components/` | Presentational components: all state comes in through props, no data fetching (that is a hook's job). One exception, `components/lazy-chunk.jsx`: it loads code on demand (`lazyChunk`, rule 4), and the notice it shows in place of a part that could not load keeps its own open/closed state |
| `data/` | Static catalogs and enums, JS and JSON |
| `format/` | Display formatting shared by tools (severity labels and the like) |
| `hooks/` | Reusable React hooks |
| `sim/` | The alert-simulation engine |
| `shell/` | The page around every tool, mounted once by `tools/portal/entries/mount-tool.jsx`: `shell/ToolShell.jsx` (header with the back link, help / language / theme; one capability banner; the confirmation dialog and the undo toast) and the hooks a tool calls, in `shell/shell-context.js` — `useCapabilities()` (`mode`, `canWrite`, `describedBy` for a write button), `useReportCapability({ mode, reasons })`, `useConfirm()` (never `window.confirm`, which ESLint refuses) and `useUndoToast()` |
| `validation/` | YAML parsing, identifier and tenant-id rules, threshold-value reading |

**`data/` files are often copies.** Several are generated from a repo SSOT
or compared against one by a drift test (the tenant-id rule, the reserved
keys, the recipe enums, the Rule Pack fallback, the tenant-api error codes).
Before editing a file there, search the repo for its name
(`git grep -n <file>.json -- scripts tools/portal/tests`): if a generator
writes it, change the source and regenerate; if a drift test reads it, the
test says what it must match.

**Reading a threshold value**: use `validation/threshold-value.js`, never
`parseFloat` / `Number()`. A page that hands YAML to `sim/alert-engine.js`,
or reads a threshold with `readThresholdRow`, parses with `parseTenantYaml`
instead of `parseYaml` (`validation/yaml-parser.js`): `parseYaml` has already
turned `0x1F` into the number 31, while the exporter reads the scalar's text
(#3919). `tools/portal/tests/threshold-value-simulator.test.ts` holds this
for every page outside `_common/` that imports those functions.

---

## Rules

Only what a gate enforces is stated as a rule; each names its gate.

1. **Cross-file reuse is a relative ESM `import`**, e.g.
   `import { useDebouncedValue } from './_common/hooks/useDebouncedValue.js';`
   (JSON is imported directly). Bare specifiers are limited to `react` and
   `lucide-react` — `jsx-loader-compat-check`. Never share a symbol through
   `window.__X`; a module-scope `const X = window.__X;` read is refused by
   `window-x-no-fallback-check`. Globals the host page sets before the
   bundle loads (`window.__t`, `window.__PLATFORM_DATA`) are a different
   thing: read them with a fallback (`window.__t || ((zh, en) => en)`).
2. **A `.jsx` file exports with one tail clause** (`export { Foo };`) or,
   for a tool's top-level orchestrator only, `export default`; inline
   `export function` / `export const` in a `.jsx` file is FATAL —
   `jsx-loader-compat-check`. `.js` files are not checked, and both forms
   occur in them.
3. **Line caps** for `.jsx` files — `jsx-linecount-check`; the thresholds
   are in the pattern doc's gate table.
4. **Code loaded on demand goes through `lazyChunk`**
   (`components/lazy-chunk.jsx`): `lazyChunk(() => import('./X.jsx'), 'X')`.
   When a deploy has renamed the chunk, the part renders a reload prompt
   instead of throwing into the tool's ErrorBoundary, and the page never
   reloads by itself (#4868). Any other `import()` is refused by the portal
   ESLint config, and so is one whose `lazyChunk` does not resolve (by
   ESLint's scope analysis) to an import of this helper
   (`portal/import-via-lazy-chunk`, `tools/portal/eslint-rules/import-via-lazy-chunk.js`;
   `tools/portal/tests/no-direct-dynamic-import.test.ts`).

A YAML front matter block (`purpose:` and so on) is optional; the build
strips it and nothing reads it.

---

## Build and test

```bash
make portal-build   # → docs/assets/dist/ (build output, not committed; #3738)
make test-portal    # Vitest
```

Commit only the source; every consumer of `docs/assets/dist/` builds it
itself (see [`tools/portal/README.md`](../../../../README.md)).
