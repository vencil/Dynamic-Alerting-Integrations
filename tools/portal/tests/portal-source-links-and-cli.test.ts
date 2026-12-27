/**
 * Two kinds of text in the portal source that look right and lead nowhere.
 *
 * 1. portal → portal links (tools/portal/AGENTS.md). There is no per-tool
 *    `<tool>.html`; da-portal's nginx falls back to the Hub for a path that
 *    does not exist, so `href: 'tenant-manager.html'` renders as a working
 *    link that lands on the Hub. The loader is reached as
 *    `../assets/jsx-loader.html?component=<key>` — relative to the loader
 *    page itself. `../../assets/` climbs out of the site's base path on
 *    GitHub Pages (/Dynamic-Alerting-Integrations/assets/ → /assets/).
 *
 * 2. `da-tools <command>` lines a reader copies. Every command named must be
 *    a key of the da-tools dispatcher table
 *    (components/da-tools/app/entrypoint.py `COMMANDS`).
 *    `da-tools alert-create` sat in two tools with no such command behind it.
 *
 *    What counts as a command mention: the word after `da-tools` (or
 *    `da-tools:<tag>`) when it has a hyphen (`validate-config`), or when an
 *    argument follows it (`da-tools lint <dir>`, `da-tools guard --help`).
 *    Prose such as "the da-tools release" or "da-tools image" has neither
 *    and is not read. A one-word command written with nothing after it
 *    ("run da-tools validate") is not checked either. Flags are not checked:
 *    only the command name.
 */
import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const PORTAL = resolve(__dirname, '..');
const SRC = join(PORTAL, 'src');
const TOOLS = join(SRC, 'interactive', 'tools');
const ENTRYPOINT = resolve(PORTAL, '../../components/da-tools/app/entrypoint.py');

const SOURCE = /\.(?:[mc]?js|jsx|[mc]?ts|tsx)$/;

const walk = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return walk(p);
    return SOURCE.test(name) ? [p] : [];
  });

const FILES = walk(SRC);
const read = (p: string) => readFileSync(p, 'utf8');

/** Tool keys: each top-level `tools/<key>.jsx`. */
const TOOL_KEYS = new Set(
  readdirSync(TOOLS)
    .filter((n) => n.endsWith('.jsx'))
    .map((n) => n.slice(0, -'.jsx'.length)),
);

type Hit = { file: string; line: number; text: string };

function scan(text: string, re: RegExp, keep: (m: RegExpExecArray) => boolean, file: string): Hit[] {
  const out: Hit[] = [];
  for (const m of text.matchAll(re)) {
    if (!keep(m as RegExpExecArray)) continue;
    const line = text.slice(0, m.index).split('\n').length;
    out.push({ file, line, text: m[0] });
  }
  return out;
}

/** `<key>.html` inside a string literal or attribute value. */
export function toolHtmlLinks(text: string, file = '<text>'): Hit[] {
  const re = /["'`/=]([a-z0-9][a-z0-9-]*)\.html\b/g;
  return scan(text, re, (m) => TOOL_KEYS.has(m[1]), file);
}

/** A jsx-loader.html reference in a literal whose prefix is not `../assets/`. */
export function offBaseLoaderLinks(text: string, file = '<text>'): Hit[] {
  const re = /["'`]([^"'`\s]*)jsx-loader\.html/g;
  return scan(text, re, (m) => m[1] !== '../assets/', file);
}

/** The da-tools dispatcher's command names, read from its table. */
export function commandKeys(entrypointText: string): Set<string> {
  const start = entrypointText.indexOf('\nCOMMANDS = {');
  if (start < 0) throw new Error('entrypoint.py: `COMMANDS = {` not found — re-point this reader');
  const end = entrypointText.indexOf('\n}', start);
  const block = entrypointText.slice(start, end);
  return new Set([...block.matchAll(/^ {4}'([a-z][a-z0-9-]+)':\s*Cmd\(/gm)].map((m) => m[1]));
}

// The tag part takes the characters an image tag (or its placeholder) has, so
// a tag that ends a clause ("…:v2.9.0，即 …") does not reach into the prose.
const CLI_MENTION = /da-tools(?::[\w.${}<>-]+)?[ \t]+([a-z][a-z0-9]*(?:-[a-z0-9]+)*)(?=([ \t]+[-<./a-zA-Z0-9]|\\|$|['"`\n]))?/gm;

/** `da-tools <cmd>` mentions naming a command the dispatcher does not have. */
export function unknownCommands(text: string, commands: Set<string>, file = '<text>'): Hit[] {
  return scan(
    text,
    CLI_MENTION,
    (m) => {
      const cmd = m[1];
      const rest = text.slice((m.index ?? 0) + m[0].length);
      const isCommand = cmd.includes('-') || /^[ \t]+(?:--?[a-z]|<|\.{0,2}\/|[a-z0-9][\w.-]*\/)/.test(rest);
      return isCommand && !commands.has(cmd);
    },
    file,
  );
}

const COMMANDS = commandKeys(read(ENTRYPOINT));

describe('readers see what they claim to read', () => {
  it('finds the source files and tool keys', () => {
    expect(FILES.length).toBeGreaterThan(100);
    expect(TOOL_KEYS.has('tenant-manager')).toBe(true);
    expect(TOOL_KEYS.has('deployment-wizard')).toBe(true);
  });

  it('reads the dispatcher table', () => {
    expect(COMMANDS.size).toBeGreaterThan(40);
    for (const k of ['init', 'guard', 'lint', 'validate-config', 'migrate']) expect(COMMANDS.has(k)).toBe(true);
  });

  it('each predicate fires on the shape it is for', () => {
    expect(toolHtmlLinks("href: 'tenant-manager.html',")).toHaveLength(1);
    expect(toolHtmlLinks('<a href="deployment-wizard.html">')).toHaveLength(1);
    expect(toolHtmlLinks("href: 'index.html'")).toHaveLength(0);
    expect(offBaseLoaderLinks('href="../../assets/jsx-loader.html?component=x"')).toHaveLength(1);
    expect(offBaseLoaderLinks("href: '../assets/jsx-loader.html?component=x'")).toHaveLength(0);
    expect(unknownCommands("'or feed da-tools alert-create.'", COMMANDS)).toHaveLength(1);
    expect(unknownCommands('da-tools frobnicate --config-dir conf.d', COMMANDS)).toHaveLength(1);
    expect(unknownCommands('da-tools:v2.9.0 guard defaults-impact --config-dir x', COMMANDS)).toHaveLength(0);
    expect(unknownCommands('da-tools:${TAG} frobnicate --config-dir x', COMMANDS)).toHaveLength(1);
    expect(unknownCommands('da-tools:v2.9.0，即這一版的 da-tools', COMMANDS)).toHaveLength(0);
    expect(unknownCommands("this da-tools release's version tag", COMMANDS)).toHaveLength(0);
    expect(unknownCommands('da-tools image', COMMANDS)).toHaveLength(0);
  });
});

describe('portal source', () => {
  it('links to tools through ../assets/jsx-loader.html, never <tool>.html', () => {
    const hits = FILES.flatMap((f) => [
      ...toolHtmlLinks(read(f), relative(PORTAL, f)),
      ...offBaseLoaderLinks(read(f), relative(PORTAL, f)),
    ]);
    expect(hits).toEqual([]);
  });

  it('names only da-tools commands the dispatcher has', () => {
    const hits = FILES.flatMap((f) => unknownCommands(read(f), COMMANDS, relative(PORTAL, f)));
    expect(hits).toEqual([]);
  });
});
