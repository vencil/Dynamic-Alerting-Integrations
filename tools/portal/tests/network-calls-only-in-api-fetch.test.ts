/**
 * ADR-027 §9 item 4: the portal reaches the backend only through apiFetch
 * (_common/api/api-fetch.js), which refuses any path that does not resolve
 * to this origin under /api/ (api-fetch.test.ts). This check makes "only
 * through apiFetch" hold: no other source file names a way to make a request.
 *
 * It parses every source file (TypeScript's parser, which reads JS and JSX)
 * and fails on any identifier, property name or string literal that is
 * exactly one of NETWORK_NAMES — calls, references, aliases (`const f =
 * fetch`), member access (`window.fetch`, `navigator.sendBeacon`) and
 * computed access (`window['fetch']`) alike, and on a JSX `ping` attribute
 * (`<a ping>`). It does not try to decide which
 * uses are harmless: write the request with apiFetch or fetchPageData. A
 * name assembled at run time (`window['fe' + 'tch']`) is not seen: this
 * guards against mistakes, not against code written to get past it.
 *
 * A file the parser cannot read fails the check too, rather than being
 * skipped.
 *
 * Scope (#4425): the files the real build bundles, read from esbuild's
 * metafile (`build.mjs --inputs`, helpers/bundle-inputs.ts), not a list of
 * directories. esbuild bundles whatever is imported: a directory outside
 * src/, a .mjs/.cjs/.mts/.cts file, a file reached through a symlink. If the
 * inputs cannot be read (the build fails), the check fails.
 *
 * Two requests leave no trace in the inputs' names (#4440), so each has its
 * own rule:
 *   - an import esbuild does not bundle (`external: true` in the metafile,
 *     `build.mjs --externals`): a URL import (`import x from 'https://...'`,
 *     or `import('https://...')`) stays in the output and the browser fetches
 *     it. The build must leave nothing external.
 *   - a dynamic `import()` whose argument is not a string literal
 *     (`import(window.u)`): esbuild cannot bundle it and leaves the call, which
 *     loads whatever URL it is given. networkUses reports it.
 * `eval` and `Function` (`new Function(...)`) are reported too: code built
 * from text at run time is code no scan of the source can read (#4440).
 *
 * Both scans read every registry tool, and say so: the externals report
 * names the tool files it built entries for, and the inputs include every
 * tool file, so "nothing found" cannot come from looking at less. The
 * generated entries themselves are text no file holds; their text comes
 * from registry-entries.mjs's entrySource and is scanned too.
 *
 * What this does NOT cover: the host pages. jsx-loader.html and
 * interactive/index.html are not bundled; a <script src>, <link href> or a
 * request written in them, and what the resources they load do, are outside
 * this check. It speaks for the code the portal build bundles, not for every
 * request a portal page makes.
 */
import { describe, it, expect } from 'vitest';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { bundleExternals, bundleInputs, PORTAL as ROOT } from './helpers/bundle-inputs';
import { ENTRY_NS, REPO_ROOT, entrySource, loadRegistry } from '../registry-entries.mjs';

const HELPER = join('src', 'interactive', 'tools', '_common', 'api', 'api-fetch.js');

/** The directives a network-names.json entry may name; the same set as
 * _NETWORK_DIRECTIVES in test_portal_third_party_origins.py. */
const NETWORK_DIRECTIVES = new Set(['connect-src', 'webrtc', 'worker-src', 'script-src']);

/**
 * Ways a page can send a request, read from network-names.json: the one
 * list this check and test_portal_third_party_origins.py both read (#4918).
 * Written by hand: no machine-readable source lists them. lib.dom.d.ts
 * marks no API as sending a request, and "takes a URL" is not the same
 * thing (`new URL`, `new Request`, `history.pushState` take one and send
 * nothing). The CSP spec's connect-src section names most in prose ("APIs
 * like fetch(), XHR, EventSource, Beacon, a's ping ... also WebSocket",
 * Editor's Draft 2026-12-08) and checks WebTransport requests too; MDN's
 * connect-src page also lists fetchLater (both read 2026-12-16, #4868 P4).
 * The rest are not connect-src's, and each entry names its directive:
 * RTCPeerConnection falls under `webrtc`, which the portal's CSP does not
 * set, so this scan is the only thing here that sees it; Worker,
 * SharedWorker and importScripts load a script (worker-src, script-src).
 * The one that is markup, `<a ping>`, is found as a JSX attribute named
 * `ping` (networkUses): as a plain name, `ping` is too common a word to
 * refuse, so it is not in the list.
 */
export const NETWORK_NAMES: ReadonlySet<string> = loadNetworkNames();

/** The names in *file*. Refuses anything but a non-empty list of distinct
 * identifiers, each with a known `governed_by` and a boolean
 * `url_first_argument`: the same contract load_network_names() in
 * test_portal_third_party_origins.py enforces. */
export function loadNetworkNames(
  file = resolve(dirname(fileURLToPath(import.meta.url)), 'network-names.json'),
): Set<string> {
  const doc = JSON.parse(readFileSync(file, 'utf8')) as { names?: unknown };
  if (!Array.isArray(doc.names) || doc.names.length === 0) {
    throw new Error(`${file}: "names" must be a non-empty array`);
  }
  const names = doc.names.map((e: unknown, i: number) => {
    // An entry that is not an object (null, a string) has none of the fields.
    const { name, governed_by: directive, url_first_argument: urlFirst } =
      (e !== null && typeof e === 'object' ? e : {}) as Record<string, unknown>;
    if (typeof name !== 'string' || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
      throw new Error(`${file}: names[${i}].name is not an identifier`);
    }
    if (typeof directive !== 'string' || !NETWORK_DIRECTIVES.has(directive)) {
      throw new Error(`${file}: names[${i}].governed_by is not one of ${[...NETWORK_DIRECTIVES].sort().join(', ')}`);
    }
    if (typeof urlFirst !== 'boolean') {
      throw new Error(`${file}: names[${i}].url_first_argument is not true or false`);
    }
    return name;
  });
  if (new Set(names).size !== names.length) throw new Error(`${file}: a name is listed twice`);
  return new Set(names);
}

/** Ways to run code made from text at run time, which no scan of the source reads. */
export const CODE_FROM_TEXT = new Set(['eval', 'Function']);

/** Every registry tool's file: the scope both scans must cover. */
const registryToolFiles = (): string[] =>
  loadRegistry().map((t: { file: string }) => resolve(REPO_ROOT, t.file));

const SOURCE = /\.(?:[mc]?js|jsx|[mc]?ts|tsx)$/;
// Same as vitest.config.ts / build.mjs: the YAML preamble is not JS.
const FRONTMATTER = /^---\r?\n[\s\S]*?\r?\n---\s*(?:\r?\n|$)/;

/**
 * Which of the build's *inputs* to scan. Every input is either scanned or
 * left out by one of the rules below; an input no rule covers throws, so a
 * new kind of bundled file is decided on, not skipped.
 */
const isFile = (p: string): boolean => {
  try {
    return statSync(p).isFile();
  } catch {
    return false;
  }
};

export function scannedFiles(inputs: string[]): string[] {
  const scanned: string[] = [];
  for (const p of inputs) {
    // A registry tool's generated entry: its text is entrySource's, scanned
    // by its own test below, not a file.
    if (p.startsWith(`${ENTRY_NS}:`)
      && loadRegistry().some((t: { key: string }) => `${ENTRY_NS}:${t.key}` === p)) continue;
    // Any other virtual module: the build defines none (lucide-react is
    // bundled from node_modules since #4527), so its text is in no file.
    if (/^[\w-]+:/.test(p)) {
      throw new Error(`${p}: unknown virtual module in the bundle`);
    }
    // esbuild names a data: URL import `<data:...>`: bundled text that is
    // not a file, so there is nothing to read and scan.
    if (p.startsWith('<')) {
      throw new Error(`${p}: an esbuild input that is not a file (a data: URL import)`);
    }
    // Every other input must be a file on disk, read as is. esbuild strips a
    // `?...`/`#...` suffix it cannot resolve and bundles the file under it,
    // but the metafile key keeps the suffix: `./q.js?.json` is q.js, bundled
    // as JS, though its key ends in .json.
    if (!isFile(p)) {
      throw new Error(`${p}: bundled, but not a file on disk (a ?/# suffix on an import?)`);
    }
    // The build's own dependencies (React and the like), not portal code. A
    // node_modules elsewhere is scanned like any other bundled file.
    if (p.startsWith(join(ROOT, 'node_modules') + sep)) continue;
    // Data: JSON cannot make a request. Only a file that is JSON counts.
    if (p.endsWith('.json')) {
      try {
        JSON.parse(readFileSync(p, 'utf8'));
      } catch (e) {
        throw new Error(`${p}: bundled as .json, but not JSON: ${(e as Error).message}`);
      }
      continue;
    }
    if (SOURCE.test(p)) {
      scanned.push(p);
      continue;
    }
    throw new Error(`${p}: bundled, but no rule says whether to scan it`);
  }
  return scanned;
}

/** The bundled source files of *entryFiles* (every registry tool's when none). */
export const bundledSources = (...entryFiles: string[]): string[] =>
  scannedFiles(bundleInputs(...entryFiles));

function kindFor(file: string): ts.ScriptKind {
  if (file.endsWith('.tsx')) return ts.ScriptKind.TSX;
  if (/\.[mc]?ts$/.test(file)) return ts.ScriptKind.TS;
  return ts.ScriptKind.JSX; // .js / .mjs / .jsx: JSX is a superset here
}

/** Each place `text` names a way to send a request, as `line:col name`
 * (`line:col import()` for a dynamic import that does not name its module
 * with a string literal); throws when the parser reports a syntax error. */
export function networkUses(text: string, file = 'x.jsx'): string[] {
  const m = text.match(FRONTMATTER);
  const body = m ? '\n'.repeat(m[0].split('\n').length - 1) + text.slice(m[0].length) : text;
  const sf = ts.createSourceFile(file, body, ts.ScriptTarget.Latest, true, kindFor(file));
  const diags = (sf as unknown as { parseDiagnostics?: ts.Diagnostic[] }).parseDiagnostics || [];
  if (diags.length) {
    const d = diags[0];
    throw new Error(`${file}: cannot parse: ${ts.flattenDiagnosticMessageText(d.messageText, '\n')}`);
  }
  const found: string[] = [];
  const visit = (node: ts.Node) => {
    let name: string | null = null;
    if (ts.isIdentifier(node) || ts.isPrivateIdentifier(node)) name = node.text;
    else if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) name = node.text;
    // `import(expr)`: esbuild bundles the module only when expr is a string
    // literal; anything else stays a call that loads whatever URL it is given.
    else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      const [arg] = node.arguments;
      if (!arg || !(ts.isStringLiteral(arg) || ts.isNoSubstitutionTemplateLiteral(arg))) name = 'import()';
    }
    // `<a ping="...">`: the browser sends a request when the link is followed.
    else if (ts.isJsxAttribute(node) && node.name.getText(sf) === 'ping') name = 'ping=';
    if (name !== null && (NETWORK_NAMES.has(name) || CODE_FROM_TEXT.has(name) || name === 'import()' || name === 'ping=')) {
      const { line, character } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
      found.push(`${line + 1}:${character + 1} ${name}`);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return found;
}

// adr-check: ADR-027/9.4a
describe('network calls only in apiFetch', () => {
  // Built once, on first use inside a test, so a build failure fails a test
  // rather than the file's collection.
  let cached: string[] | null = null;
  const files = () => (cached ??= bundledSources());

  it('reads what the build bundles, the helper included', () => {
    const rel = files().map((f) => relative(ROOT, f));
    expect(rel).toContain(HELPER);
    expect(rel).toContain(join('entries', 'mount-tool.jsx'));
    expect(rel.length).toBeGreaterThan(50);
    // Every registry tool, not just some: an empty result means nothing found.
    expect(files().filter((f) => registryToolFiles().includes(f)).sort()).toEqual(registryToolFiles().sort());
    // The helper itself must register: a scan that sees no fetch there
    // would see none anywhere.
    expect(networkUses(readFileSync(join(ROOT, HELPER), 'utf8'), HELPER).length).toBeGreaterThan(0);
  }, 180_000);

  it('the build leaves no import external (a URL import is fetched by the browser)', () => {
    const { entries, externals: found } = bundleExternals();
    // What was looked at: every registry tool, so [] below means none, not "not looked".
    expect([...entries].sort()).toEqual(registryToolFiles().sort());
    const externals = found
      .map((e) => `${relative(ROOT, e.importer).split(sep).join('/')}: ${e.kind} ${e.path}`);
    expect(externals, 'bundle the module (an npm dependency), or load data with fetchPageData').toEqual([]);
  }, 180_000);

  it('no generated entry names a way to send a request', () => {
    const tools = loadRegistry();
    expect(tools.length).toBeGreaterThan(0);
    expect(tools.flatMap((t: { key: string }) => networkUses(entrySource(t), `${t.key}.entry.js`)
      .map((u) => `${t.key}: ${u}`))).toEqual([]);
  });

  it('no source file but the helper names a way to send a request', () => {
    const offenders = files()
      .filter((f) => relative(ROOT, f) !== HELPER)
      .flatMap((f) => networkUses(readFileSync(f, 'utf8'), f)
        .map((u) => `${relative(ROOT, f).split(sep).join('/')}:${u}`));
    expect(offenders, 'use apiFetch (backend, under /api/) or fetchPageData (a data file next to the page)')
      .toEqual([]);
  }, 180_000);
});

describe('the scope is what esbuild bundles', () => {
  it('scans a file imported from outside src/, any JS suffix, through a symlink', () => {
    const dir = mkdtempSync(resolve(ROOT, '__network_probe_'));
    try {
      const files = ['shared/a.mjs', 'shared/b.cjs', 'shared/c.mts', 'shared/d.cts', 'shared/e.ts',
        'nested/node_modules/pkg/index.js', 'real/f.js'];
      for (const f of files) {
        mkdirSync(dirname(resolve(dir, f)), { recursive: true });
        writeFileSync(resolve(dir, f), f.endsWith('.cjs') || f.endsWith('.cts')
          ? "module.exports = () => fetch('/x');\n" : "export default () => fetch('/x');\n");
      }
      symlinkSync(resolve(dir, 'real'), resolve(dir, 'linked'), 'dir');
      writeFileSync(resolve(dir, 'data.json'), '{"fetch": "fetch"}\n');
      const imports = [...files.filter((f) => !f.startsWith('real/')), 'linked/f.js', 'data.json'];
      writeFileSync(resolve(dir, 'entry.jsx'),
        imports.map((f, i) => `import m${i} from './${f}';`).join('\n') + '\nexport default [' +
        imports.map((_, i) => `m${i}`).join(', ') + '];\n');

      const scanned = bundledSources(resolve(dir, 'entry.jsx'));
      // The symlinked import is scanned at the path esbuild read it from.
      for (const f of files) expect(scanned, f).toContain(resolve(dir, f));
      expect(scanned).toContain(resolve(dir, 'entry.jsx'));
      expect(scanned).not.toContain(resolve(dir, 'data.json'));
      for (const f of files) {
        expect(networkUses(readFileSync(resolve(dir, f), 'utf8'), f), f).not.toEqual([]);
      }
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }, 180_000);

  // An import whose metafile key is not the file esbuild read: each must
  // fail the scan by name, not be left out by its suffix.
  it.each([
    ['a ?-suffix that looks like JSON', "import q from './q.js?.json';", /q\.js\?\.json: bundled, but not a file/],
    ['a #-suffix that looks like JSON', "import q from './q.js#.json';", /q\.js#\.json: bundled, but not a file/],
    // Named as esbuild names it (build.mjs keeps `<...>` keys), not as a path.
    ['a data: URL', "import q from 'data:text/javascript,export default 1';",
      /^<data:[^\n]*>: an esbuild input that is not a file/],
  ])('refuses %s', (_why, imp, msg) => {
    const dir = mkdtempSync(resolve(ROOT, '__network_probe_'));
    try {
      writeFileSync(resolve(dir, 'q.js'), "export default () => fetch('/x');\n");
      writeFileSync(resolve(dir, 'entry.jsx'), `${imp}\nexport default q;\n`);
      expect(() => bundledSources(resolve(dir, 'entry.jsx'))).toThrow(msg);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }, 180_000);

  it('leaves out only what a rule names, and refuses an input no rule covers', () => {
    const dir = mkdtempSync(resolve(ROOT, '__network_probe_'));
    try {
      const at = (f: string, text: string) => {
        writeFileSync(resolve(dir, f), text);
        return resolve(dir, f);
      };
      const nm = join(ROOT, 'node_modules', 'react', 'index.js');
      const src = at('x.jsx', 'export default 1;\n');
      const data = at('x.json', '{"a": 1}\n');
      expect(scannedFiles([nm, data, src])).toEqual([src]);
      expect(() => scannedFiles(['lucide-virtual:lucide-react'])).toThrow(/unknown virtual module/);
      expect(() => scannedFiles(['other-virtual:x'])).toThrow(/unknown virtual module/);
      expect(() => scannedFiles([at('x.css', 'a{}\n')])).toThrow(/no rule says/);
      expect(() => scannedFiles([resolve(dir, 'missing.jsx')])).toThrow(/not a file on disk/);
      expect(() => scannedFiles([dir])).toThrow(/not a file on disk/);
      expect(() => scannedFiles([at('fake.json', "fetch('/x');\n")])).toThrow(/not JSON/);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it('reports a URL import, static or dynamic, as external; a bundled import is not', () => {
    const dir = mkdtempSync(resolve(ROOT, '__network_probe_'));
    try {
      writeFileSync(resolve(dir, 'q.js'), 'export default 1;\n');
      writeFileSync(resolve(dir, 'entry.jsx'), [
        "import x from 'https://cdn.example.com/x.js';",
        "import q from './q.js';",
        "export default () => [x, q, import('https://cdn.example.com/y.js'), import('./q.js')];",
      ].join('\n') + '\n');
      const entry = resolve(dir, 'entry.jsx');
      const report = bundleExternals(entry);
      expect(report.entries).toEqual([entry]);
      expect(report.externals).toEqual([
        { importer: entry, path: 'https://cdn.example.com/x.js', kind: 'import-statement' },
        { importer: entry, path: 'https://cdn.example.com/y.js', kind: 'dynamic-import' },
      ]);
      // Not an input: a scan of the inputs alone would not see it.
      expect([...bundleInputs(entry)].sort()).toEqual([entry, resolve(dir, 'q.js')].sort());
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }, 180_000);

  it.each([
    ['--externals', '--inputs'], ['--inputs', '--externals'], ['--inputs', '--tailwind-baseline'],
  ])('refuses %s with %s (exit 2), rather than doing one of them', (a, b) => {
    const run = spawnSync(process.execPath, ['build.mjs', a, b], { cwd: ROOT, encoding: 'utf8', timeout: 120_000 });
    expect(run.status).toBe(2);
    expect(run.stderr).toMatch(/each choose what to do: give one/);
    expect(run.stdout).toBe('');
  }, 180_000);

  it('a build that fails throws rather than scanning nothing', () => {
    expect(() => bundledSources(join(ROOT, '__no_such_entry__.jsx'))).toThrow(/Command failed/);
    expect(() => bundleExternals(join(ROOT, '__no_such_entry__.jsx'))).toThrow(/Command failed/);
  }, 180_000);
});

describe('the check itself', () => {
  it.each([
    ['a call', "fetch('/api/v1/me')"],
    ['an alias', 'const f = fetch; f(u);'],
    ['member access', "window.fetch('/x')"],
    ['globalThis', "globalThis.fetch('/x')"],
    ['computed access', "window['fetch']('/x')"],
    ['a template key', 'window[`fetch`]("/x")'],
    ['XMLHttpRequest', 'const x = new XMLHttpRequest();'],
    ['EventSource', "new EventSource('/stream')"],
    ['WebSocket', "new WebSocket('wss://x')"],
    ['sendBeacon', "navigator.sendBeacon('/x', d)"],
    ['fetchLater', "fetchLater('/x', { activateAfter: 1000 })"],
    ['WebTransport', "new WebTransport('https://x:4433/wt')"],
    ['RTCPeerConnection', "new RTCPeerConnection({ iceServers: [{ urls: 'stun:x' }] })"],
    ['Worker', "new Worker('/w.js')"],
    ['SharedWorker', "new SharedWorker('/w.js')"],
    ['importScripts', "importScripts('/w.js')"],
    ['an a ping attribute', 'const C = () => <a href="/x" ping="/track">x</a>;'],
    ['a destructured alias', 'const { fetch: go } = window; go(u);'],
    ['inside JSX', "const C = () => <button onClick={() => fetch('/x')} />;"],
    ['after frontmatter', "---\ntitle: x\n---\nfetch('/x')"],
    ['eval', 'eval(src)'],
    ['indirect eval', '(0, window.eval)(src)'],
    ['new Function', "new Function('return 1')"],
    ['Function called', "Function('return 1')()"],
    ['an alias of Function', 'const F = globalThis.Function; F(src);'],
    ['a dynamic import of an expression', 'import(window.u)'],
    ['a dynamic import of a variable', 'const u = x; import(u).then(f);'],
    ['a dynamic import of a template with a substitution', 'import(`https://cdn/${v}.js`)'],
    ['a dynamic import of a concatenation', "import('https://cdn/' + v)"],
  ])('finds %s', (_why, src) => {
    expect(networkUses(src)).not.toEqual([]);
  });

  it.each([
    ['apiFetch', "apiFetch('/api/v1/me')"],
    ['another name containing fetch', 'fetchMetrics(t); const prefetch = 1; refetch();'],
    ['a sentence mentioning fetch', "t('could not fetch the data')"],
    ['a comment', '// fetch(url) used to be here'],
    // esbuild bundles these (a URL one is left external: the --externals check).
    ['a dynamic import of a string literal', "import('./x.js'); import(`./y.js`);"],
    ['a static import', "import x from './x.js';"],
    ['the word function', "const f = function () {}; typeof f === 'function';"],
    ['a name containing eval', 'evaluate(x); const evalMode = 1;'],
    ['the word ping outside a JSX attribute', "const ping = 1; t('ping <host>'); o.ping = 2;"],
  ])('ignores %s', (_why, src) => {
    expect(networkUses(src)).toEqual([]);
  });

  it('a file the parser cannot read fails rather than passing', () => {
    expect(() => networkUses('const = ;')).toThrow(/cannot parse/);
  });

  it('refuses exactly the names network-names.json lists', () => {
    // Compared with the file, not looped over NETWORK_NAMES alone: a set
    // written here by hand, short of the file or beyond it, fails.
    const listed = loadNetworkNames();
    expect([...NETWORK_NAMES].sort()).toEqual([...listed].sort());
    for (const n of listed) expect(networkUses(`${n}('/x')`), n).toEqual([`1:1 ${n}`]);
  });
});

describe('network-names.json', () => {
  const load = (text: string) => {
    const dir = mkdtempSync(join(tmpdir(), 'network-names-'));
    try {
      writeFileSync(join(dir, 'n.json'), text);
      return loadNetworkNames(join(dir, 'n.json'));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  };
  const entry = (o: object) => JSON.stringify({ names: [{ name: 'fetch', governed_by: 'connect-src', url_first_argument: true, ...o }] });

  it('reads a well-formed file', () => {
    expect([...load(entry({}))]).toEqual(['fetch']);
  });

  it.each([
    ['no names', '{}', /non-empty array/],
    ['an empty list', '{"names": []}', /non-empty array/],
    ['a name that is not an identifier', entry({ name: 'fe tch' }), /names\[0\]\.name is not an identifier/],
    ['a name starting with $', entry({ name: '$fetch' }), /names\[0\]\.name is not an identifier/],
    ['an entry with no name', entry({ name: undefined }), /names\[0\]\.name/],
    ['an entry that is null', '{"names": [null]}', /names\[0\]\.name is not an identifier/],
    ['an unknown directive', entry({ governed_by: 'img-src' }), /names\[0\]\.governed_by/],
    ['no directive', entry({ governed_by: undefined }), /names\[0\]\.governed_by/],
    ['url_first_argument not a boolean', entry({ url_first_argument: 'yes' }), /names\[0\]\.url_first_argument/],
    ['a name listed twice', JSON.stringify({ names: [0, 1].map(() => ({ name: 'fetch', governed_by: 'connect-src', url_first_argument: true })) }), /listed twice/],
  ])('refuses %s', (_why, text, msg) => {
    expect(() => load(text)).toThrow(msg);
  });
});
