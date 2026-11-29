// _ts_comment_free.mjs — portal .jsx / .js source with its comments blanked,
// as the TypeScript parser sees them.
//
// One node helper, shared by every Python caller that must ignore comments in
// portal source (today: the Tailwind palette count in scripts/tools/_lib_palette.py,
// used by check_design_token_usage.py rule (d) and scan_component_health.py).
// A hand-written `//` / `/* */` blanker cannot tell a comment from the same
// characters inside a string, a template literal, a regex or JSX text
// (`'du -sh /* | sort'` opened a fake block comment and hid the classes after
// it, #4292). The parser can.
//
// Written to match check_codename_leak.py's "visible-text" driver (#4369):
// the same typescript load and lockfile check, the same front matter strip
// (esbuild-shared.mjs's stripFrontmatter), the same ScriptKind choice, the
// same {path, ..., error} result shape. The two are to be merged into one
// shared helper once both land.
//
// Input (stdin):   JSON [{path, source}]
// Output (stdout): JSON [{path, code, error}] — `code` is the source with the
//                  front matter stripped (its lines kept, empty) and every
//                  comment replaced by spaces (newlines kept), so line numbers
//                  are the file's; `error` is the first parse diagnostic or null.
// Run as `node _ts_comment_free.mjs` with DA_PORTAL_DIR=tools/portal. A
// typescript it cannot load is exit 3 with the remedy on stderr.
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { readFileSync, realpathSync } from 'node:fs';
import { join, sep } from 'node:path';

const portal = process.env.DA_PORTAL_DIR;
const remedy = ' — run `make portal-deps` (npm ci in tools/portal)\n';
const fail = (why) => { process.stderr.write(why + remedy); process.exit(3); };
if (!portal) fail('DA_PORTAL_DIR is not set');
const modules = join(portal, 'node_modules');
const require = createRequire(join(portal, 'package.json'));
let resolved;
try {
  resolved = realpathSync(require.resolve('typescript'));
} catch (e) {
  fail(`typescript is not installed under ${modules}`);
}
// The lockfile's typescript, and only the portal's own: node would also find
// one in a parent directory or on NODE_PATH, at whatever version.
if (!resolved.startsWith(realpathSync(portal) + sep + 'node_modules' + sep)) {
  fail(`typescript resolved outside ${modules} (${resolved})`);
}
const lock = JSON.parse(readFileSync(join(portal, 'package-lock.json'), 'utf8'));
const want = lock.packages && lock.packages['node_modules/typescript']
  && lock.packages['node_modules/typescript'].version;
const have = JSON.parse(readFileSync(join(modules, 'typescript', 'package.json'), 'utf8')).version;
if (!want || have !== want) {
  fail(`typescript ${have} is installed, the lockfile pins ${want || 'none'}`);
}
const ts = require('typescript');
const shared = await import(pathToFileURL(join(portal, 'esbuild-shared.mjs')).href);
const K = ts.SyntaxKind;
const kindFor = (p) => p.endsWith('.tsx') ? ts.ScriptKind.TSX
  : p.endsWith('.ts') ? ts.ScriptKind.TS
  : p.endsWith('.jsx') ? ts.ScriptKind.JSX : ts.ScriptKind.JS;

function commentRanges(sf, text) {
  const seen = new Map();
  const visit = (node) => {
    // JSDoc nodes sit inside a comment; the comment itself is collected below.
    if (node.kind >= K.FirstJSDocNode && node.kind <= K.LastJSDocNode) return;
    // getChildren() lists a node's attached JSDoc first; those are not
    // tokens. A token that carries JSDoc (the end-of-file token after a
    // trailing `/** ... */`) is still a leaf, so they are filtered out first.
    const children = node.getChildren(sf).filter(
      (c) => !(c.kind >= K.FirstJSDocNode && c.kind <= K.LastJSDocNode));
    if (children.length > 0) { children.forEach(visit); return; }
    // A leaf token: its comments are in the trivia between its full start and
    // its start. JSX text has no trivia (a `//` in it is text).
    if (node.kind === K.JsxText || node.kind === K.JsxTextAllWhiteSpaces) return;
    const start = node.getStart(sf, false);
    // TypeScript splits trivia into "trailing" (up to the first newline) and
    // "leading" (after it); a comment is either, so both are read.
    const keep = (pos, end) => { if (end <= start) seen.set(pos, end); };
    ts.forEachTrailingCommentRange(text, node.pos, keep);
    ts.forEachLeadingCommentRange(text, node.pos, keep);
  };
  visit(sf);
  return [...seen.entries()].sort((a, b) => a[0] - b[0]);
}

const files = JSON.parse(readFileSync(0, 'utf8'));
const results = [];
for (const f of files) {
  const text = shared.stripFrontmatter(f.source);
  const sf = ts.createSourceFile(f.path, text, ts.ScriptTarget.Latest, true, kindFor(f.path));
  let code = '';
  let last = 0;
  for (const [s, e] of commentRanges(sf, text)) {
    code += text.slice(last, s) + text.slice(s, e).replace(/[^\r\n]/g, ' ');
    last = e;
  }
  code += text.slice(last);
  const d = (sf.parseDiagnostics || [])[0];
  const error = d
    ? `${sf.getLineAndCharacterOfPosition(d.start).line + 1}: ${ts.flattenDiagnosticMessageText(d.messageText, ' ')}`
    : null;
  results.push({ path: f.path, code, error });
}
process.stdout.write(JSON.stringify(results));
