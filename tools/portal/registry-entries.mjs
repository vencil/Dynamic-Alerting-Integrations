/**
 * docs/assets/tool-registry.yaml, the one list of portal tools, as the build
 * reads it: build.mjs bundles one generated entry per tool from here and
 * writes what the pages read (publicRegistry: the tools' public fields, and
 * the Hub's icons and role entries) to dist/tool-registry.json, and defines
 * the roles for the bundles to read (registryDefines). The tests read the generated entries' text from
 * here too (entrySource): it is bundled, but no file on disk holds it.
 */
import { existsSync, readFileSync } from 'node:fs';
import { dirname, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import yaml from 'js-yaml';

const PORTAL = dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = resolve(PORTAL, '..', '..');
export const REGISTRY_FILE = resolve(REPO_ROOT, 'docs', 'assets', 'tool-registry.yaml');
const PORTAL_SRC = resolve(PORTAL, 'src');
export const MOUNT_FILE = resolve(PORTAL, 'entries', 'mount-tool.jsx');

/** A generated entry's namespace in esbuild (a virtual module). */
export const ENTRY_NS = 'portal-entry';

/** The registry fields the pages read; build-only ones (file, shell, appears_in, ...) are not shipped. */
export const PUBLIC_FIELDS = ['key', 'title', 'desc', 'audience', 'icon', 'tags', 'journey_phase'];

/** The registry's top-level sections the Hub reads besides tools (check_hub_registry.py checks them). */
export const HUB_SECTIONS = ['icons', 'roles'];

/**
 * The registry's tools, checked: what the build needs of each is a unique key
 * usable as a bundle name, and a `file:` (relative to the repo root) that
 * exists under tools/portal/src/. A bad entry fails the build with its key
 * named, never a tool silently left out.
 */
export function loadRegistry(file = REGISTRY_FILE) {
  const data = yaml.load(readFileSync(file, 'utf8'));
  const tools = data && data.tools;
  if (!Array.isArray(tools) || tools.length === 0) {
    throw new Error(`${relative(REPO_ROOT, file)} must hold a non-empty tools: [...]`);
  }
  const seen = new Set();
  for (const [i, t] of tools.entries()) {
    const key = t && t.key;
    const where = `tool-registry.yaml tools[${i}]${key ? ` (${key})` : ''}`;
    // chunk-* is the shared chunks' name: an entry so named would be cached
    // as one (tests/shared/test_portal_cache_policy.py). page-* is the pages'
    // own scripts (build.mjs writePageScripts, #4984): an entry so named
    // would overwrite one, and the loader refuses to load it as a tool.
    if (typeof key !== 'string' || !/^[a-z][a-z0-9-]*$/.test(key) || /^(?:chunk|page)-/.test(key)) {
      throw new Error(`${where}: key must be lowercase letters, digits and -, not chunk-* or page-*`);
    }
    if (seen.has(key)) throw new Error(`${where}: duplicate key`);
    seen.add(key);
    const path = typeof t.file === 'string' ? resolve(REPO_ROOT, t.file) : null;
    if (!path || !path.startsWith(PORTAL_SRC + sep) || !existsSync(path)) {
      throw new Error(`${where}: file: must be an existing path under tools/portal/src/, relative to the repo root (got ${JSON.stringify(t.file)})`);
    }
  }
  return tools;
}

/** {key: virtual entry} for every tool: what esbuild builds. */
export function registryEntryPoints(tools) {
  return Object.fromEntries(tools.map((t) => [t.key, `${ENTRY_NS}:${t.key}`]));
}

/**
 * The text of *tool*'s generated entry: import the tool's `file:` and hand it
 * to mountTool (entries/mount-tool.jsx) with its key, `shell:` (null when
 * unset) and `title:` (tests/registry-entries.test.ts holds every `shell:`
 * to one mountTool knows).
 */
export function entrySource(tool) {
  const args = [tool.key, tool.shell ?? null, tool.title ?? null].map((v) => JSON.stringify(v)).join(', ');
  return `import Tool from ${JSON.stringify(resolve(REPO_ROOT, tool.file))};\n`
    + `import { mountTool } from ${JSON.stringify(MOUNT_FILE)};\n`
    + `mountTool(Tool, ${args});\n`;
}

/** esbuild plugin that serves each tool's generated entry (entrySource). */
export function registryEntryPlugin(tools) {
  const byKey = new Map(tools.map((t) => [t.key, t]));
  return {
    name: 'registry-entries',
    setup(build) {
      build.onResolve({ filter: new RegExp(`^${ENTRY_NS}:`) }, (args) => ({
        path: args.path.slice(ENTRY_NS.length + 1), namespace: ENTRY_NS,
      }));
      build.onLoad({ filter: /.*/, namespace: ENTRY_NS }, (args) => ({
        contents: entrySource(byKey.get(args.path)), loader: 'js', resolveDir: PORTAL,
      }));
    },
  };
}

/** The registry's HUB_SECTIONS, as {name: value} (absent ones left out). */
export function loadHubSections(file = REGISTRY_FILE) {
  const data = yaml.load(readFileSync(file, 'utf8')) || {};
  return Object.fromEntries(HUB_SECTIONS.filter((k) => data[k] !== undefined).map((k) => [k, data[k]]));
}

/**
 * The global identifier the build defines as the registry's `roles:` (the
 * Hub's role entries), so a bundled page reads the same roles the Hub does
 * without a second copy: the getting-started wizard's role step
 * (src/getting-started/wizard/roles.js). esbuild's `define` (build.mjs) and
 * Vitest's (vitest.config.ts) both take it from registryDefines.
 */
export const ROLES_GLOBAL = '__DA_REGISTRY_ROLES__';

/**
 * {identifier: expression} for the bundler's `define`: the registry's roles
 * (none: []) as a JSON *string* literal, which the page JSON.parses. A string,
 * not the array itself: esbuild injects an object or array define as a
 * module of its own (`<define:...>` in the metafile), which the bundle-scope
 * guards (tests/eslint-palette-rule.test.ts,
 * tests/network-calls-only-in-api-fetch.test.ts) rightly read as an input
 * that is no file; a string literal is inlined where it is used.
 */
export function registryDefines(sections = loadHubSections()) {
  return { [ROLES_GLOBAL]: JSON.stringify(JSON.stringify(sections.roles ?? [])) };
}

/** The registry as the pages read it: PUBLIC_FIELDS of each tool, and the Hub's *sections*. */
export function publicRegistry(tools, sections = {}) {
  return {
    tools: tools.map((t) => Object.fromEntries(
      PUBLIC_FIELDS.filter((f) => t[f] !== undefined).map((f) => [f, t[f]]))),
    ...Object.fromEntries(HUB_SECTIONS.filter((k) => sections[k] !== undefined).map((k) => [k, sections[k]])),
  };
}
