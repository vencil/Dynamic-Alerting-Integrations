#!/usr/bin/env node
/**
 * Portal ESM build.
 *
 * Reads docs/assets/tool-registry.yaml, the one list of portal tools, and for
 * each tool bundles a generated entry (a virtual module: import the tool's
 * `file:`, mount it with entries/mount-tool.jsx) to `docs/assets/dist/<key>.js`:
 *   - YAML frontmatter is stripped from every source file at build time
 *   - React and the lucide-react icons the tools import come from
 *     node_modules (the lockfile), so the page loads no icon script from a
 *     CDN (#4527)
 *
 * and then writes
 *   - `docs/assets/dist/page-<name>.js` for each `src/pages/<name>.js`: the
 *     two host pages' own scripts (the Hub and jsx-loader.html), copied as
 *     they are. Classic scripts each page loads with a plain <script src> at
 *     the place the inline script stood, so the CSP needs no 'unsafe-inline'
 *     (#4984). Not bundled: no import, no Tailwind scan, not in --inputs;
 *   - `docs/assets/dist/page-<name>.css` for each `src/pages/<name>.css`:
 *     the two host pages' own styles, linked where their <style> stood, so
 *     the CSP's style-src needs no 'unsafe-inline' either (#4984);
 *   - `docs/assets/dist/tool-registry.json`: the registry fields the Hub
 *     (docs/interactive/index.html) and jsx-loader's custom flows read;
 *   - `docs/assets/dist/tailwind.css`, generated from exactly the files the
 *     bundles read and checked before it is written: the build fails when a
 *     class in a `className` has no CSS (tailwind-build.mjs, ADR-015).
 *
 * Per-tool subtrees (e.g. tenant-manager/components/*.jsx) are pulled in by
 * esbuild's resolver through the tools' own `import` statements.
 *
 * Usage:
 *   node build.mjs              # one-shot build (CI)
 *   node build.mjs --watch      # watch mode (dev; a registry edit needs a restart)
 *   node build.mjs --sourcemap  # one-shot build plus external *.js.map: to
 *                               # debug a shipped version, rebuild from its
 *                               # tag (#4868); never ship it
 *   node build.mjs --inputs [file.jsx ...]
 *                               # build in memory (nothing written) and print
 *                               # the metafile's input paths as JSON, absolute;
 *                               # every registry tool unless files are given
 *                               # (#4292: the palette lint's scope is checked
 *                               # against them, tests/eslint-palette-rule.test.ts)
 *   node build.mjs --externals [file.jsx ...]
 *                               # same build, but print JSON {entries, externals}:
 *                               # the files esbuild built as entries (absolute;
 *                               # for a registry tool, its `file:`), and the
 *                               # imports it left out of the bundle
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
import { Script } from 'node:vm';
import postcss from 'postcss';
// #3669: the strip, loader and JSX settings the syntax lint reads the same way.
import { stripFrontmatter, loaderFor, TRANSFORM_OPTIONS } from './esbuild-shared.mjs';
import {
  ENTRY_NS, loadHubSections, loadRegistry, publicRegistry, registryDefines, registryEntryPlugin,
  registryEntryPoints,
} from './registry-entries.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');

const DIST_DIR = resolve(REPO_ROOT, 'docs', 'assets', 'dist');
// jsx-loader.html links it as ../assets/dist/tailwind.css.
const CSS_FILE = resolve(DIST_DIR, 'tailwind.css');
// The Hub fetches it as ../assets/dist/tool-registry.json.
const REGISTRY_JSON = resolve(DIST_DIR, 'tool-registry.json');
// The host pages' own scripts and styles: src/pages/<name>.{js,css} →
// dist/page-<name>.{js,css}.
const PAGES_DIR = resolve(__dirname, 'src', 'pages');
const PAGE_PREFIX = 'page-';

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
 * Remove previously emitted artifacts before a build so the output dir
 * mirrors the current registry + source graph: esbuild does not prune, so a
 * content-hashed chunk renamed by a source change would otherwise leave its
 * predecessor behind, and a tool dropped from the registry its bundle. Only
 * what this script emits is deleted (`*.js` / `*.js.map` / `*.css` /
 * tool-registry.json); any other file in the dir is left alone.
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
      .filter((f) => f.endsWith('.js') || f.endsWith('.js.map') || f.endsWith('.css')
        || f === 'tool-registry.json')
      .map((f) => unlink(resolve(DIST_DIR, f))),
  );
}

/** The registry as the pages read it (publicRegistry), as a dist file. */
async function writeRegistryJson(tools) {
  await writeFile(REGISTRY_JSON, `${JSON.stringify(publicRegistry(tools, loadHubSections()))}\n`);
  console.log(`[portal-build] ${relative(REPO_ROOT, REGISTRY_JSON)} (${tools.length} tools)`);
}

/**
 * Copy each src/pages/<name>.js to dist/page-<name>.js, unchanged (#4984).
 * Parsed first, as a script: a syntax error fails the build, not the page.
 * Which page loads which file is the pages' own <script src> markup;
 * scripts/tools/_lib_portal_pages.py checks both directions.
 */
async function writePageScripts() {
  const names = (await readdir(PAGES_DIR)).filter((f) => f.endsWith('.js')).sort();
  if (!names.length) throw new Error(`no page scripts in ${relative(REPO_ROOT, PAGES_DIR)}`);
  for (const name of names) {
    const file = resolve(PAGES_DIR, name);
    const source = await readFile(file, 'utf-8');
    // Compile it as the classic script the page runs (vm.Script compiles and
    // does not run it), so whatever the browser would refuse fails the build:
    // a syntax error, module syntax (import, export, top-level await), a
    // return outside a function.
    const sourcefile = relative(REPO_ROOT, file);
    try {
      new Script(source, { filename: sourcefile });
    } catch (e) {
      throw new Error(`${sourcefile} is not a valid classic script (a page script is loaded with <script src>): ${e.message}`);
    }
    await writeFile(resolve(DIST_DIR, PAGE_PREFIX + name), source);
  }
  console.log(`[portal-build] ${names.length} page scripts → dist/${PAGE_PREFIX}*.js`);
}

/**
 * Copy each src/pages/<name>.css to dist/page-<name>.css, unchanged (#4984).
 * Parsed first: CSS a parser refuses fails the build, not the page. Which
 * page links which file is the pages' own <link rel=stylesheet> markup.
 */
async function writePageStyles() {
  const names = (await readdir(PAGES_DIR)).filter((f) => f.endsWith('.css')).sort();
  if (!names.length) throw new Error(`no page styles in ${relative(REPO_ROOT, PAGES_DIR)}`);
  for (const name of names) {
    const file = resolve(PAGES_DIR, name);
    const source = await readFile(file, 'utf-8');
    const sourcefile = relative(REPO_ROOT, file);
    try {
      postcss.parse(source, { from: sourcefile });
    } catch (e) {
      throw new Error(`${sourcefile} does not parse as CSS: ${e.reason ?? e.message}`);
    }
    await writeFile(resolve(DIST_DIR, PAGE_PREFIX + name), source);
  }
  console.log(`[portal-build] ${names.length} page styles → dist/${PAGE_PREFIX}*.css`);
}

/**
 * The esbuild options for *entryPoints* ({name: path}); one definition for
 * the build and --inputs.
 */
function buildConfig(entryPoints, tools, { watch = false, debugMaps = false } = {}) {
  // Named `config` on purpose: tests/lint/test_lint_jsx_syntax.py reads this
  // literal's keys (nothing may override TRANSFORM_OPTIONS, spread last).
  const config = {
    entryPoints,
    bundle: true,
    outdir: DIST_DIR,
    splitting: true,
    platform: 'browser',
    // Source maps only in watch mode (dev) or on --sourcemap. A plain
    // one-shot build is what ships (da-portal image, Pages deploy), and a
    // map there would publish the portal source and its comments verbatim
    // (#4868, owner ruling 2026-12-15). Guarded on the built output by
    // tests/shared/test_portal_no_source_maps.py.
    // --sourcemap is for debugging a shipped version: rebuild from its tag.
    // 'external' writes the maps without a sourceMappingURL comment, so
    // each .js matches the shipped one but for the 8-character hashes in
    // chunk names, which the map setting changes (same length: a shipped
    // stack trace's line:column holds); load a map into DevTools by hand.
    sourcemap: watch ? 'linked' : (debugMaps ? 'external' : false),
    // React + ReactDOM are bundled, not loaded from a CDN: with
    // `splitting: true` they land in one chunk that every tool's entry
    // imports, so a page needs no import map and no global React.
    plugins: [registryEntryPlugin(tools), stripFrontmatterPlugin()],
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
    // ⛔ Components import React explicitly (`import { useState } from
    // 'react'`); do not reintroduce a global React via `define` / `inject`.
    // Under `splitting: true` a chunk reading the global can evaluate
    // before the chunk that sets it, and `inject` reaches React's own
    // internals (circular import). Why, in full: docs/internal/testing-playbook.md
    // §1 of the v2.8.0 lessons (the `define` + side-effect global counter-example).
    define: {
      'process.env.NODE_ENV': '"production"',
      // The registry's roles:, the one definition of the roles (#4839).
      ...registryDefines(),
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
 * Every file a build read, as absolute paths (a namespaced virtual module,
 * of which the build defines none since #4527, and esbuild's own
 * `<data:...>` for a data: URL import, are kept as esbuild names them, not
 * resolved to a path that does not exist).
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
 * A registry tool's generated entry is named by the tool's `file:`. A module
 * split out by a dynamic import is an output with an entryPoint too; only
 * the requested entries are listed.
 */
function metafileEntries(metafile, entryPoints, tools) {
  const asked = new Set(Object.values(entryPoints));
  const fileOf = new Map(tools.map((t) => [`${ENTRY_NS}:${t.key}`, resolve(REPO_ROOT, t.file)]));
  return [...new Set(Object.values(metafile.outputs)
    .map((out) => out.entryPoint)
    .filter((ep) => ep && asked.has(ep.startsWith(`${ENTRY_NS}:`) ? ep : resolve(process.cwd(), ep)))
    .map((ep) => fileOf.get(ep) || resolve(process.cwd(), ep)))];
}

/**
 * Fail the build when an output it wrote makes a <style> at run time: the
 * portal CSP's style-src has no 'unsafe-inline' (#4984), so that style would
 * not apply. tailwind-build.mjs refuses one in the portal's own sources; this
 * reads what ships, which is where a dependency's (a node_modules package
 * injecting its CSS) shows up.
 */
async function refuseRuntimeStyles(metafile) {
  const { runtimeStyleAt } = await import('./tailwind-build.mjs');
  const found = [];
  for (const out of Object.keys(metafile.outputs).filter((f) => f.endsWith('.js')).sort()) {
    const text = await readFile(resolve(process.cwd(), out), 'utf-8');
    const at = runtimeStyleAt(text);
    if (at >= 0) found.push(`${out}: …${text.slice(Math.max(0, at - 60), at + 40)}…`);
  }
  if (found.length) {
    throw new Error(`${found.length} output(s) make a <style> at run time, which the portal CSP `
      + `(style-src 'self') refuses; ship the CSS as a file (a sibling .css of the component) instead:\n  `
      + found.join('\n  '));
  }
}

/** An in-memory build of *entryPoints* with its metafile; writes nothing. */
async function inMemoryMetafile(entryPoints, tools) {
  const result = await esbuild.build({
    ...buildConfig(entryPoints, tools),
    write: false,
    metafile: true,
    logLevel: 'silent',
  });
  return result.metafile;
}

/** The bundle's inputs (metafileInputs). Builds in memory; writes nothing. */
async function bundleInputs(entryPoints, tools) {
  return metafileInputs(await inMemoryMetafile(entryPoints, tools));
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

/** Every flag the build reads; any other `--` argument is refused. */
const KNOWN_FLAGS = new Set([...MODE_FLAGS, '--watch', '--sourcemap']);

async function main() {
  // A misspelt flag (`--source-map`) would otherwise build without what it
  // asked for and exit 0.
  const unknown = process.argv.slice(2).filter((a) => a.startsWith('--') && !KNOWN_FLAGS.has(a));
  if (unknown.length) {
    console.error(`[portal-build] unknown flag(s): ${unknown.join(' ')} (known: ${[...KNOWN_FLAGS].join(' ')})`);
    process.exit(2);
  }
  const modes = MODE_FLAGS.filter((f) => process.argv.includes(f));
  if (modes.length > 1) {
    console.error(`[portal-build] ${modes.join(' and ')} each choose what to do: give one`);
    process.exit(2);
  }
  const watch = process.argv.includes('--watch');
  const debugMaps = process.argv.includes('--sourcemap');
  const tools = await loadRegistry();

  if (process.argv.includes('--tailwind-baseline')) {
    // Rewrite tailwind-baseline.json to what the bundle measures now. Errors a
    // baseline cannot excuse (`:not(*)`, runtime-assembled classes) still fail.
    const { measureBuild, baselineOf, BASELINE_FILE } = await import('./tailwind-build.mjs');
    const { m } = await measureBuild(await bundleInputs(registryEntryPoints(tools), tools), { repoRoot: REPO_ROOT });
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
      : registryEntryPoints(tools);
    const metafile = await inMemoryMetafile(points, tools);
    const report = flag === '--inputs'
      ? metafileInputs(metafile)
      : { entries: metafileEntries(metafile, points, tools), externals: metafileExternals(metafile) };
    process.stdout.write(JSON.stringify(report));
    return;
  }

  await cleanDist();
  await mkdir(DIST_DIR, { recursive: true });

  const config = buildConfig(registryEntryPoints(tools), tools, { watch, debugMaps });

  console.log(`[portal-build] Bundling ${tools.length} registry tools:`);
  for (const t of tools) {
    console.log(`  - ${t.file} → dist/${t.key}.js`);
  }
  await writeRegistryJson(tools);
  // Watch mode copies them once: an edit to src/pages needs a restart.
  await writePageScripts();
  await writePageStyles();

  if (watch) {
    const ctx = await esbuild.context({
      ...config, metafile: true, plugins: [...config.plugins, tailwindWatchPlugin()],
    });
    await ctx.watch();
    console.log('[portal-build] watching for changes (Ctrl-C to stop)');
  } else {
    const result = await esbuild.build({ ...config, metafile: true });
    await refuseRuntimeStyles(result.metafile);
    await writeTailwindCss(result.metafile, { minify: true });
    console.log('[portal-build] done.');
  }
}

main().catch((err) => {
  console.error('[portal-build] FAILED:', err);
  process.exit(1);
});
