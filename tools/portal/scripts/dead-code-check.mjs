#!/usr/bin/env node
/**
 * Portal dead-code ratchet (da-portal refactor W0.1, #4783).
 *
 * Runs knip (pinned in package.json) over the shipped portal tree and fails
 * when what it reports differs from dead-code-allowlist.json in EITHER
 * direction:
 *   - a finding the allowlist does not name  -> new dead code: delete it, or
 *     (if it is a deliberate seam) add it with a reason;
 *   - an allowlist entry knip no longer reports -> stale: remove the entry.
 * So the allowlist can only shrink (the eslint-suppressions prune idea).
 *
 * Two passes, both over the same mirror:
 *   all         entries = the build's entry files (page scripts included)
 *               + every Vitest spec;
 *               reports code nothing reaches at all (unused-file,
 *               unused-export, unused-type).
 *   production  entries = the build's entry files only; whatever it reports
 *               that the first pass did not is reached only from tests
 *               (test-only-file, test-only-export, test-only-type): shipped
 *               code kept alive by its own tests.
 * Only findings under src/ and entries/ (what the bundles are built from)
 * are reported; tests are consumers, not scanned code.
 *
 * Why a mirror: the portal sources open with a YAML front matter block that
 * the build strips (esbuild-shared.mjs). knip cannot parse it, so the tree is
 * copied to a temp dir with the same strip the build applies (front matter ->
 * as many blank lines, so the line numbers stay the file's own).
 *
 * Usage (from anywhere):
 *   node tools/portal/scripts/dead-code-check.mjs          # check
 *   node tools/portal/scripts/dead-code-check.mjs --list   # print findings as
 *                                                          # allowlist JSON
 * Exit: 0 = matches the allowlist; 1 = new findings or stale entries;
 *       2 = no verdict (knip failed, an import did not resolve, the
 *           allowlist is malformed, an entry file is missing).
 */

import { spawnSync } from 'node:child_process';
import {
  cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync,
  statSync, symlinkSync, writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import yaml from 'js-yaml';

import { stripFrontmatter } from '../esbuild-shared.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
export const PORTAL_DIR = resolve(__dirname, '..');
export const ALLOWLIST_PATH = join(PORTAL_DIR, 'dead-code-allowlist.json');
const KNIP_BIN = join(PORTAL_DIR, 'node_modules', 'knip', 'bin', 'knip.js');

/** Where findings are reported: the trees the bundles are built from. */
const SCANNED_PREFIXES = ['src/', 'entries/'];
/** The source extensions the build bundles (build.mjs's plugin filter). */
const SOURCE_RE = /\.(jsx?|mjs|tsx?)$/;
/** Copied into the mirror; node_modules is linked, not copied. */
const MIRROR_SKIP = new Set(['node_modules', 'dist', 'reports', '.stryker-tmp']);

export const KINDS = Object.freeze([
  'unused-file', 'unused-export', 'unused-type',
  'test-only-file', 'test-only-export', 'test-only-type',
]);

class NoVerdict extends Error {}

/** Every tool's entry calls it (build.mjs generates the entries). */
const MOUNT_ENTRY = 'entries/mount-tool.jsx';

/** Where the mirror gets one file per generated entry (see generatedEntries). */
const GENERATED_DIR = 'entries/generated';

/** build.mjs's PAGES_DIR, relative to tools/portal. */
const PAGES_DIR = 'src/pages';

/**
 * The registry's tools as {key, rel}: *rel* is the tool's `file:` relative to
 * tools/portal. Every `file:` must be a file under tools/portal/src/.
 */
function registryTools(portalDir) {
  const repoRoot = resolve(portalDir, '..', '..');
  const registry = join(repoRoot, 'docs', 'assets', 'tool-registry.yaml');
  let tools;
  try {
    tools = yaml.load(readFileSync(registry, 'utf8'))?.tools;
  } catch (err) {
    throw new NoVerdict(`${registry}: ${err.message}`);
  }
  if (!Array.isArray(tools) || tools.length === 0) {
    throw new NoVerdict(`${registry} lists no tools`);
  }
  const out = tools.map((t) => {
    const rel = relative(portalDir, resolve(repoRoot, String(t?.file))).split(sep).join('/');
    if (!rel.startsWith('src/') || !existsSync(join(portalDir, rel))) {
      throw new NoVerdict(`registry tool ${t?.key}: file: ${t?.file} is no file under tools/portal/src/`);
    }
    if (!/^[a-z0-9][a-z0-9-]*$/.test(String(t?.key))) {
      throw new NoVerdict(`registry tool key ${JSON.stringify(t?.key)} is no file-name-safe key`);
    }
    return { key: String(t.key), rel };
  });
  if (!existsSync(join(portalDir, MOUNT_ENTRY))) {
    throw new NoVerdict(`${MOUNT_ENTRY} does not exist`);
  }
  return out;
}

/** Every registry tool file plus entries/mount-tool.jsx: what the build reads. */
export function buildEntryFiles(portalDir = PORTAL_DIR) {
  return [...new Set(registryTools(portalDir).map((t) => t.rel)), MOUNT_ENTRY];
}

/**
 * The build's real entries, as files to write into the mirror: build.mjs
 * serves one *virtual* entry per tool (registry-entries.mjs entrySource), which
 * imports the tool's default export and calls entries/mount-tool.jsx. knip
 * cannot see a virtual module, so the mirror gets a file per tool that does
 * the same import. These — not the tool files — are knip's entries: knip reads
 * an entry's exports as its public interface and never reports them, so making
 * the tool files entries would hide every unused or test-only named export a
 * tool file has.
 */
export function generatedEntries(portalDir = PORTAL_DIR) {
  return registryTools(portalDir).map(({ key, rel }) => ({
    rel: `${GENERATED_DIR}/${key}.entry.jsx`,
    text: `import Tool from '../../${rel}';\n`
      + `import { mountTool } from '../mount-tool.jsx';\n`
      + `mountTool(Tool, ${JSON.stringify(key)});\n`,
  }));
}

/**
 * The page scripts build.mjs copies to dist/page-*.js (writePageScripts): the
 * Hub and jsx-loader.html load them with <script src>, so each is an entry of
 * its own. They are classic scripts: nothing imports them and they export
 * nothing, so knip would otherwise call every one an unused file. A page
 * script no page loads is caught by tests/shared/test_portal_no_inline_script.py.
 */
export function pageEntryFiles(portalDir = PORTAL_DIR) {
  const dir = join(portalDir, PAGES_DIR);
  if (!existsSync(dir)) return [];
  return readdirSync(dir).filter((f) => f.endsWith('.js')).sort().map((f) => `${PAGES_DIR}/${f}`);
}

/** Every Vitest spec, as vitest.config.ts's `include` picks them. */
export function testEntryFiles(portalDir = PORTAL_DIR) {
  const out = [];
  const walk = (dir) => {
    for (const name of readdirSync(join(portalDir, dir))) {
      const rel = `${dir}/${name}`;
      if (statSync(join(portalDir, rel)).isDirectory()) walk(rel);
      else if (/\.test\.(ts|tsx|js|jsx)$/.test(name)) out.push(rel);
    }
  };
  walk('tests');
  if (out.length === 0) throw new NoVerdict('no Vitest spec found under tests/');
  return ['test-setup.ts', ...out.sort()];
}

/** knip's configuration for one pass. */
export function knipConfig({ buildEntries, testEntries, production }) {
  // In production mode knip keeps only the patterns marked with `!`.
  const mark = production ? '!' : '';
  return {
    entry: [...buildEntries, ...(production ? [] : testEntries)].map((p) => p + mark),
    project: ['src/**/*.{js,jsx,mjs,ts,tsx}', 'entries/**/*.{js,jsx}'].map((p) => p + mark),
    // The mirror's package.json lists no dependencies, so no knip plugin
    // turns itself on and adds entries of its own (vitest, eslint, ...).
    ignoreDependencies: ['.*'],
  };
}

/**
 * Copy tools/portal into a temp dir with every source file's front matter
 * replaced by blank lines (the build's own strip). Returns its path.
 */
export function buildMirror(portalDir = PORTAL_DIR) {
  const mirror = mkdtempSync(join(tmpdir(), 'portal-knip-'));
  for (const name of readdirSync(portalDir)) {
    if (MIRROR_SKIP.has(name)) continue;
    cpSync(join(portalDir, name), join(mirror, name), { recursive: true });
  }
  const strip = (dir) => {
    for (const name of readdirSync(dir)) {
      const p = join(dir, name);
      if (statSync(p).isDirectory()) strip(p);
      else if (SOURCE_RE.test(name)) {
        const src = readFileSync(p, 'utf8');
        const out = stripFrontmatter(src);
        if (out !== src) writeFileSync(p, out);
      }
    }
  };
  for (const dir of ['src', 'entries', 'tests']) {
    if (existsSync(join(mirror, dir))) strip(join(mirror, dir));
  }
  // No dependencies listed: knip enables no plugin (see knipConfig).
  writeFileSync(join(mirror, 'package.json'),
    JSON.stringify({ name: 'portal-dead-code-mirror', private: true, type: 'module' }));
  symlinkSync(join(portalDir, 'node_modules'), join(mirror, 'node_modules'), 'dir');
  return mirror;
}

/** Run knip once in *mirror*; returns its JSON report. */
export function runKnip(mirror, config, { production }) {
  if (!existsSync(KNIP_BIN)) {
    throw new NoVerdict(`knip not installed (${KNIP_BIN}); run \`make portal-deps\``);
  }
  const cfg = join(mirror, production ? 'knip.production.json' : 'knip.all.json');
  writeFileSync(cfg, JSON.stringify(config, null, 2));
  const args = [KNIP_BIN, '--config', cfg, '--reporter', 'json', '--no-exit-code',
    '--no-progress', '--no-config-hints',
    '--include', 'files,exports,types,nsExports,nsTypes,unresolved'];
  if (production) args.push('--production');
  const r = spawnSync(process.execPath, args, {
    cwd: mirror, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024,
  });
  if (r.status !== 0) {
    throw new NoVerdict(`knip exited ${r.status}:\n${r.stderr || r.stdout}`);
  }
  try {
    return JSON.parse(r.stdout);
  } catch {
    throw new NoVerdict(`knip did not print JSON:\n${r.stdout.slice(0, 2000)}`);
  }
}

const posix = (p) => p.split(sep).join('/');
const scanned = (file) => SCANNED_PREFIXES.some((pre) => file.startsWith(pre));

/**
 * The findings of one knip JSON report, as {kind, file, name?} with kinds
 * unused-*. Throws NoVerdict on an unresolved import: a file the scan could
 * not follow is a hole in the graph, not a clean result.
 */
export function findingsOf(report) {
  const out = [];
  const unresolved = [];
  // knip 6 lists unused files as issues with a `files` entry; older reports
  // carried a top-level `files` array. Accept both.
  for (const f of report.files ?? []) {
    out.push({ kind: 'unused-file', file: posix(f) });
  }
  for (const issue of report.issues ?? []) {
    const file = posix(issue.file);
    for (const u of issue.unresolved ?? []) unresolved.push(`${file}: ${u.name}`);
    if (issue.files && (Array.isArray(issue.files) ? issue.files.length : true)) {
      out.push({ kind: 'unused-file', file });
    }
    for (const key of ['exports', 'nsExports']) {
      for (const e of issue[key] ?? []) out.push({ kind: 'unused-export', file, name: e.name });
    }
    for (const key of ['types', 'nsTypes']) {
      for (const e of issue[key] ?? []) out.push({ kind: 'unused-type', file, name: e.name });
    }
  }
  if (unresolved.length) {
    throw new NoVerdict(`unresolved imports (the scan cannot see past them):\n  ${unresolved.join('\n  ')}`);
  }
  return dedupe(out.filter((f) => scanned(f.file)));
}

export const keyOf = (f) => `${f.kind}\t${f.file}\t${f.name ?? ''}`;

function dedupe(findings) {
  const seen = new Map();
  for (const f of findings) seen.set(keyOf(f), f);
  return [...seen.values()];
}

/**
 * Merge the two passes: what the production pass reports beyond the all
 * pass is reached only from tests (test-only-*).
 */
export function mergePasses(allFindings, prodFindings) {
  const allKeys = new Set(allFindings.map(keyOf));
  const testOnly = prodFindings
    .filter((f) => !allKeys.has(keyOf(f)))
    .map((f) => ({ ...f, kind: f.kind.replace(/^unused-/, 'test-only-') }));
  return dedupe([...allFindings, ...testOnly]).sort((a, b) => keyOf(a).localeCompare(keyOf(b)));
}

/**
 * Validate the allowlist's shape; returns its entries. Every entry names a
 * known kind, a file, a name for an export / type, and a non-empty reason;
 * no entry twice.
 */
export function parseAllowlist(data) {
  if (!data || !Array.isArray(data.entries)) {
    throw new NoVerdict('dead-code-allowlist.json: expected { "entries": [...] }');
  }
  const problems = [];
  const seen = new Set();
  data.entries.forEach((e, i) => {
    const where = `entries[${i}]`;
    if (!KINDS.includes(e?.kind)) problems.push(`${where}: unknown kind ${JSON.stringify(e?.kind)}`);
    if (typeof e?.file !== 'string' || !e.file) problems.push(`${where}: no file`);
    const needsName = /-(export|type)$/.test(e?.kind ?? '');
    if (needsName && (typeof e.name !== 'string' || !e.name)) problems.push(`${where}: ${e.kind} needs a name`);
    if (!needsName && e?.name !== undefined) problems.push(`${where}: ${e.kind} takes no name`);
    if (typeof e?.reason !== 'string' || !e.reason.trim()) problems.push(`${where}: no reason`);
    const k = keyOf(e ?? {});
    if (seen.has(k)) problems.push(`${where}: duplicate of an earlier entry`);
    seen.add(k);
  });
  if (problems.length) {
    throw new NoVerdict(`dead-code-allowlist.json:\n  ${problems.join('\n  ')}`);
  }
  return data.entries;
}

/** {fresh, stale}: findings the allowlist misses, entries no finding matches. */
export function compare(findings, allowEntries) {
  const allowed = new Set(allowEntries.map(keyOf));
  const found = new Set(findings.map(keyOf));
  return {
    fresh: findings.filter((f) => !allowed.has(keyOf(f))),
    stale: allowEntries.filter((e) => !found.has(keyOf(e))),
  };
}

const show = (f) => `${f.kind.padEnd(16)} ${f.file}${f.name ? `  ${f.name}` : ''}`;

/** Both passes over a fresh mirror; the merged findings. */
export function scan(portalDir = PORTAL_DIR) {
  const generated = generatedEntries(portalDir);
  const buildEntries = [...generated.map((g) => g.rel), MOUNT_ENTRY, ...pageEntryFiles(portalDir)];
  const testEntries = testEntryFiles(portalDir);
  const mirror = buildMirror(portalDir);
  try {
    mkdirSync(join(mirror, GENERATED_DIR), { recursive: true });
    for (const g of generated) writeFileSync(join(mirror, g.rel), g.text);
    const all = findingsOf(runKnip(mirror,
      knipConfig({ buildEntries, testEntries, production: false }), { production: false }));
    const prod = findingsOf(runKnip(mirror,
      knipConfig({ buildEntries, testEntries, production: true }), { production: true }));
    return mergePasses(all, prod);
  } finally {
    rmSync(mirror, { recursive: true, force: true });
  }
}

function main(argv) {
  const findings = scan();
  if (argv.includes('--list')) {
    process.stdout.write(`${JSON.stringify(findings, null, 2)}\n`);
    return 0;
  }
  const allow = parseAllowlist(JSON.parse(readFileSync(ALLOWLIST_PATH, 'utf8')));
  const { fresh, stale } = compare(findings, allow);
  const rel = posix(relative(process.cwd(), ALLOWLIST_PATH)) || ALLOWLIST_PATH;
  if (fresh.length) {
    console.error(`dead code not in ${rel} (delete it; a deliberate seam gets an entry with a reason):`);
    for (const f of fresh) console.error(`  ${show(f)}`);
  }
  if (stale.length) {
    console.error(`${rel} names what knip no longer reports (remove the entry):`);
    for (const e of stale) console.error(`  ${show(e)}`);
  }
  if (fresh.length || stale.length) return 1;
  console.log(`dead-code: ${findings.length} finding(s), all in ${rel}`);
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  let rc;
  try {
    rc = main(process.argv.slice(2));
  } catch (err) {
    if (!(err instanceof NoVerdict)) throw err;
    console.error(`dead-code: no verdict: ${err.message}`);
    rc = 2;
  }
  process.exit(rc);
}
