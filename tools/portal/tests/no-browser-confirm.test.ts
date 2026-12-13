/**
 * The browser's confirm() dialog is refused in the portal source
 * (eslint.config.mjs): a question before an action goes through useConfirm(),
 * which states the consequence and handles focus and Esc. Linted as a file
 * under src/, with the portal's own config, so the scope is the real one.
 */
import { describe, it, expect } from 'vitest';
import { ESLint } from 'eslint';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const FILE = resolve(PORTAL, 'src/interactive/tools/_probe.jsx');

async function reports(code: string) {
  const eslint = new ESLint({ cwd: PORTAL });
  const [r] = await eslint.lintText(code, { filePath: FILE });
  return r.messages.map((m) => m.ruleId);
}

describe('no browser confirm()', () => {
  it.each([
    ['window.confirm', "if (window.confirm('x')) go();"],
    ['bare confirm', "if (confirm('x')) go();"],
    ['globalThis.confirm', "globalThis.confirm('x');"],
    ['window["confirm"]', "window['confirm']('x');"],
  ])('refuses %s', async (_name, code) => {
    const ids = await reports(code);
    expect(ids.some((id) => id === 'no-restricted-globals' || id === 'no-restricted-properties')).toBe(true);
  });

  it('allows the useConfirm() result named confirm (control)', async () => {
    const code = "const confirm = useConfirm();\nasync function f() { if (await confirm({ title: 'x' })) go(); }";
    expect(await reports(code)).toEqual([]);
  });

  it('cannot be switched off inline', async () => {
    const code = "// eslint-disable-next-line no-restricted-properties -- because\nwindow.confirm('x');";
    const ids = await reports(code);
    expect(ids).toContain('eslint-comments/no-restricted-disable');
  });
});
