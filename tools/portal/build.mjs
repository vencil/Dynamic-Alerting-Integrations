#!/usr/bin/env node
/**
 * Portal ESM build — TECH-DEBT-030 Option C foundation.
 *
 * Reads `manifest.json` for the list of tool entries to bundle, then
 * for each entry:
 *   - reads `entries/<entry>.entry.jsx`, which imports the tool source
 *     from `src/interactive/tools/<entry>.jsx` (TRK-242 layout)
 *   - strips YAML frontmatter (legacy jsx-loader did this at runtime;
 *     we replicate at build time)
 *   - bundles via esbuild with React JSX transform
 *   - writes `docs/assets/dist/<entry>.js`
 *
 * and then writes `docs/assets/dist/tailwind.css`, generated from exactly the
 * files the bundles read and checked before it is written: the build fails
 * when a class in a `className` has no CSS (tailwind-build.mjs, ADR-015).
 *
 * Per-tool subtrees (e.g. tenant-manager/components/*.jsx) are pulled
 * in by esbuild's resolver via standard `import` statements in the
 * entry — no special handling needed once entries use ESM.
 *
 * Why a custom build script instead of vite/parcel:
 *   - Zero dev-server complexity (we already serve via python -m http.server)
 *   - Deterministic output paths (CI reproducibility)
 *   - Frontmatter-stripping plugin is short and codebase-specific
 *   - One file end-to-end; reviewer can fully grok in 5 minutes
 *
 * Usage:
 *   node build.mjs              # one-shot build (CI)
 *   node build.mjs --watch      # watch mode (dev)
 *   node build.mjs --inputs [entry.jsx ...]
 *                               # build in memory (nothing written) and print
 *                               # the metafile's input paths as JSON, absolute;
 *                               # the manifest's entries unless files are given
 *                               # (#4292: the palette lint's scope is checked
 *                               # against them, tests/eslint-palette-rule.test.ts)
 *   node build.mjs --externals [entry.jsx ...]
 *                               # same build, but print JSON {entries, externals}:
 *                               # the entry files esbuild built (absolute), and
 *                               # the imports it left out of the bundle
 *                               # (`external: true` in the metafile) as
 *                               # [{importer, path, kind}]: a URL import stays an
 *                               # import the browser fetches (#4440,
 *                               # tests/network-calls-only-in-api-fetch.test.ts)
 *   node build.mjs --tailwind-baseline
 *                               # rewrite tailwind-baseline.json to the counts
 *                               # the bundle measures now (tailwind-build.mjs)
 *
 * --inputs, --externals and --tailwind-baseline each pick what the run does:
 * give more than one and the build refuses (exit 2) rather than doing one.
 */

import * as esbuild from 'esbuild';
import { readFile, writeFile, mkdir, readdir, unlink } from 'node:fs/promises';
import { dirname, resolve, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
// #3669: the strip, loader and JSX settings the syntax lint reads the same way.
import { stripFrontmatter, loaderFor, TRANSFORM_OPTIONS } from './esbuild-shared.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');

const ENTRIES_DIR = resolve(__dirname, 'entries');
const DIST_DIR = resolve(REPO_ROOT, 'docs', 'assets', 'dist');
// jsx-loader.html links it as ../assets/dist/tailwind.css.
const CSS_FILE = resolve(DIST_DIR, 'tailwind.css');

/**
 * esbuild plugin that virtualizes `lucide-react` imports to read from
 * `window.lucideReact` (loaded by the host jsx-loader page via CDN).
 * Avoids bundling the full lucide-react package (which would add ~200KB
 * + redundant icons) — host already has it. TD-030f.
 */
function lucideReactGlobalsPlugin() {
  return {
    name: 'lucide-react-globals',
    setup(build) {
      build.onResolve({ filter: /^lucide-react$/ }, (args) => ({
        path: args.path,
        namespace: 'lucide-virtual',
      }));
      build.onLoad({ filter: /.*/, namespace: 'lucide-virtual' }, () => ({
        contents: [
          'const lucide = (typeof window !== "undefined" && window.lucideReact) || {};',
          'const fallback = (name) => (typeof window !== "undefined" && window.__iconFallback) ? window.__iconFallback(name) : null;',
          'export default lucide;',
          'export const Copy = lucide.Copy || fallback("Copy");',
          'export const ChevronDown = lucide.ChevronDown || fallback("ChevronDown");',
          'export const ChevronRight = lucide.ChevronRight || fallback("ChevronRight");',
          'export const Play = lucide.Play || fallback("Play");',
          'export const RotateCcw = lucide.RotateCcw || fallback("RotateCcw");',
          'export const Zap = lucide.Zap || fallback("Zap");',
        ].join('\n'),
        loader: 'js',
      }));
    },
  };
}

/**
 * esbuild plugin that strips YAML frontmatter at the top of `.jsx`/`.js`
 * files. The legacy jsx-loader.html did this in browser (removed in
 * TD-030z). The strip and the loader are esbuild-shared.mjs's, which the
 * JSX syntax lint reads too (#3669).
 */
function stripFrontmatterPlugin() {
  return {
    name: 'strip-yaml-frontmatter',
    setup(build) {
      build.onLoad({ filter: /\.(jsx|js|ts|tsx)$/ }, async (args) => {
        const source = await readFile(args.path, 'utf8');
        return {
          contents: stripFrontmatter(source),
          loader: loaderFor(args.path),
        };
      });
    },
  };
}

/**
 * Remove previously emitted bundle artifacts before a build so the output
 * dir is an EXACT mirror of the current manifest + source graph. esbuild
 * does not prune on its own, so a content-hashed shared chunk that gets
 * renamed (source change) would otherwise leave its predecessor behind as
 * an orphan — accumulating dead files that a `git diff` sync gate can't
 * see (they're committed and unchanged). We only delete the two artifact
 * shapes this script emits (`*.js` / `*.js.map` / `*.css`); any non-build file in the
 * dir is left untouched.
 */
async function cleanDist() {
  let files;
  try {
    files = await readdir(DIST_DIR);
  } catch (err) {
    if (err.code === 'ENOENT') return; // first build — nothing to clean
    throw err;
  }
  await Promise.all(
    files
      .filter((f) => f.endsWith('.js') || f.endsWith('.js.map') || f.endsWith('.css'))
      .map((f) => unlink(resolve(DIST_DIR, f))),
  );
}

function manifestEntryPoints(entries) {
  return Object.fromEntries(
    entries.map((name) => [name, resolve(ENTRIES_DIR, `${name}.entry.jsx`)]),
  );
}

async function loadManifest() {
  const path = resolve(__dirname, 'manifest.json');
  const raw = await readFile(path, 'utf8');
  const data = JSON.parse(raw);
  if (!Array.isArray(data.entries)) {
    throw new Error(`manifest.json must contain { "entries": [...] }`);
  }
  return data.entries;
}

/**
 * The esbuild options for *entryPoints* ({name: path}); one definition for
 * the build and --inputs.
 */
function buildConfig(entryPoints, { watch = false } = {}) {
  // Named `config` on purpose: tests/lint/test_lint_jsx_syntax.py reads this
  // literal's keys (nothing may override TRANSFORM_OPTIONS, spread last).
  const config = {
    entryPoints,
    bundle: true,
    outdir: DIST_DIR,
    splitting: true,
    platform: 'browser',
    sourcemap: 'linked',
    // React + ReactDOM are bundled into each tool's dist (~140KB) so
    // browser pages can `<script type="module" src="dist/X.js">` without
    // an import map or CDN dependency. Per-tool React instance is fine
    // because each tool is its own page (no cross-tool sharing).
    plugins: [lucideReactGlobalsPlugin(), stripFrontmatterPlugin()],
    // Explicit nodePaths pins `react` / `react-dom/client` / etc. to the
    // build harness's own deps. Since TRK-242 the sources live under
    // tools/portal/src/, so the ancestor walk would find node_modules
    // anyway — kept so resolution stays deterministic no matter where
    // an importing file lives in the repo tree.
    nodePaths: [resolve(__dirname, 'node_modules')],
    // Production-mode React: NODE_ENV=production strips DevTools hooks
    // and dev-only warnings, trimming the bundle by ~85% (1.1MB → ~150KB).
    // Watch mode (--watch) runs unminified for clearer stack traces.
    //
    // TD-033 history (logged so the next dev doesn't regress):
    //   Pre-TD-033 used `define: { React: 'globalThis.__bundledReact' }`
    //   paired with a `_setup-globals.js` side-effect import to satisfy
    //   the legacy `const { useState } = React;` pattern in component
    //   files. That broke under esbuild's `splitting: true` because
    //   chunks containing the destructure could execute BEFORE the
    //   chunk that ran the global assignment.
    //
    //   First fix attempt (TD-033a) tried `inject: [react-shim]`. That
    //   broke the React module itself: inject auto-injects the shim
    //   import into EVERY module — including react/cjs/* internals —
    //   creating a circular dep that left React's namespace partially
    //   undefined when its own code ran.
    //
    //   Final fix (this commit): change the 11 component files using
    //   `const { useState } = React;` to use explicit ESM imports
    //   (`import { useState } from 'react';`). No build-time tricks
    //   needed; esbuild handles the dep graph and chunk order
    //   automatically. _setup-globals.js becomes a no-op (left in
    //   place for now to avoid touching every entry; can be removed
    //   in a follow-up cleanup).
    define: {
      'process.env.NODE_ENV': '"production"',
    },
    minify: !watch,
    logLevel: 'info',
    // ⛔ LAST, so no key above can override how a file is parsed: the
    // lint parses with exactly these (esbuild-shared.mjs, #3669; guarded by
    // tests/lint/test_lint_jsx_syntax.py).
    ...TRANSFORM_OPTIONS,
  };
  return config;
}

/**
 * Every file a build read, as absolute paths (a virtual module such as
 * `lucide-virtual:lucide-react`, and esbuild's own `<data:...>` for a data:
 * URL import, are kept as esbuild names them, not resolved to a path that
 * does not exist).
 */
function metafileInputs(metafile) {
  return Object.keys(metafile.inputs).map((p) =>
    (/^(?:[\w-]+:|<)/.test(p) ? p : resolve(process.cwd(), p)));
}

/**
 * Every import esbuild did not bundle (`external: true` in the metafile), as
 * {importer, path, kind}, importer named as metafileInputs names it. esbuild
 * marks a URL import (`import x from 'https://...'`) external on its own and
 * leaves it in the output, where the browser fetches it: it is in no input's
 * text that a scan of the inputs would read as a request (#4440).
 */
function metafileExternals(metafile) {
  const importers = metafileInputs(metafile);
  return Object.values(metafile.inputs).flatMap((input, i) =>
    (input.imports || [])
      .filter((imp) => imp.external)
      .map((imp) => ({ importer: importers[i], path: imp.path, kind: imp.kind })));
}

/**
 * Which of *entryPoints* ({name: path}) the build bundled, absolute, as the
 * metafile's outputs record them (not echoed from what was asked): a check
 * that reports what the build left external names what it looked at (#4440).
 * A module split out by a dynamic import is an output with an entryPoint
 * too; only the requested entries are listed.
 */
function metafileEntries(metafile, entryPoints) {
  const asked = new Set(Object.values(entryPoints));
  return [...new Set(Object.values(metafile.outputs)
    .filter((out) => out.entryPoint)
    .map((out) => resolve(process.cwd(), out.entryPoint)))]
    .filter((p) => asked.has(p));
}

/** An in-memory build of *entryPoints* with its metafile; writes nothing. */
async function inMemoryMetafile(entryPoints) {
  const result = await esbuild.build({
    ...buildConfig(entryPoints),
    write: false,
    metafile: true,
    logLevel: 'silent',
  });
  return result.metafile;
}

/** The bundle's inputs (metafileInputs). Builds in memory; writes nothing. */
async function bundleInputs(entryPoints) {
  return metafileInputs(await inMemoryMetafile(entryPoints));
}

/**
 * ADR-015: the portal's Tailwind CSS, generated from the bundled files and
 * checked (tailwind-build.mjs). Imported here, not at the top, so `--inputs`
 * needs neither Tailwind nor the TypeScript parser.
 */
async function writeTailwindCss(metafile, { minify }) {
  const { buildTailwindCss } = await import('./tailwind-build.mjs');
  const inputs = metafileInputs(metafile);
  const css = await buildTailwindCss(inputs, { repoRoot: REPO_ROOT, minify, transform: esbuild.transform });
  await writeFile(CSS_FILE, css);
  console.log(`[portal-build] ${relative(REPO_ROOT, CSS_FILE)} (${css.length} bytes)`);
}

/** Watch mode: regenerate the CSS after every rebuild; a failed check is logged. */
function tailwindWatchPlugin() {
  return {
    name: 'tailwind-css',
    setup(build) {
      build.onEnd(async (result) => {
        if (result.errors.length || !result.metafile) return;
        try {
          await writeTailwindCss(result.metafile, { minify: false });
        } catch (err) {
          console.error('[portal-build]', err.message);
        }
      });
    },
  };
}

/** The flags that choose what a run does; at most one may be given. */
const MODE_FLAGS = ['--inputs', '--externals', '--tailwind-baseline'];

async function main() {
  const modes = MODE_FLAGS.filter((f) => process.argv.includes(f));
  if (modes.length > 1) {
    console.error(`[portal-build] ${modes.join(' and ')} each choose what to do: give one`);
    process.exit(2);
  }
  const watch = process.argv.includes('--watch');
  const entries = await loadManifest();

  if (process.argv.includes('--tailwind-baseline')) {
    // Rewrite tailwind-baseline.json to what the bundle measures now. Errors a
    // baseline cannot excuse (`:not(*)`, runtime-assembled classes) still fail.
    const { measureBuild, baselineOf, BASELINE_FILE } = await import('./tailwind-build.mjs');
    const { m } = await measureBuild(await bundleInputs(manifestEntryPoints(entries)), { repoRoot: REPO_ROOT });
    await writeFile(BASELINE_FILE, `${JSON.stringify(baselineOf(m), null, 2)}\n`);
    console.log(`[portal-build] wrote ${relative(REPO_ROOT, fileURLToPath(BASELINE_FILE))}`);
    if (m.errors.length) throw new Error(m.errors.join('\n  '));
    return;
  }

  for (const flag of ['--inputs', '--externals']) {
    if (!process.argv.includes(flag)) continue;
    const given = process.argv.slice(process.argv.indexOf(flag) + 1);
    const points = given.length
      ? Object.fromEntries(given.map((f, i) => [`given${i}`, resolve(f)]))
      : manifestEntryPoints(entries);
    if (Object.keys(points).length === 0) {
      throw new Error(`manifest.json lists no entries: no ${flag.slice(2)} to report`);
    }
    const metafile = await inMemoryMetafile(points);
    const report = flag === '--inputs'
      ? metafileInputs(metafile)
      : { entries: metafileEntries(metafile, points), externals: metafileExternals(metafile) };
    process.stdout.write(JSON.stringify(report));
    return;
  }

  if (entries.length === 0) {
    console.log('[portal-build] manifest empty — no entries to build.');
    console.log('[portal-build] Add tool entries to tools/portal/manifest.json as TD-030b onward migrate them.');
    return;
  }

  await cleanDist();
  await mkdir(DIST_DIR, { recursive: true });

  const config = buildConfig(manifestEntryPoints(entries), { watch });

  console.log(`[portal-build] Bundling ${entries.length} entries:`);
  for (const e of entries) {
    console.log(`  - entries/${e}.entry.jsx → dist/${e}.js`);
  }

  if (watch) {
    const ctx = await esbuild.context({
      ...config, metafile: true, plugins: [...config.plugins, tailwindWatchPlugin()],
    });
    await ctx.watch();
    console.log('[portal-build] watching for changes (Ctrl-C to stop)');
  } else {
    const result = await esbuild.build({ ...config, metafile: true });
    await writeTailwindCss(result.metafile, { minify: true });
    console.log('[portal-build] done.');
  }
}

main().catch((err) => {
  console.error('[portal-build] FAILED:', err);
  process.exit(1);
});
