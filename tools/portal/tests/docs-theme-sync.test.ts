/**
 * docs/assets/theme-sync.js: the docs site follows the theme the reader chose
 * in the tools (`__da_theme_pref`), and saves the one chosen on the docs site
 * there. `__md_get` / `__md_set` are Material for MkDocs' own, faked here.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { PORTAL } from './helpers/bundle-inputs';

const ROOT = resolve(PORTAL, '..', '..');
const SCRIPT = readFileSync(resolve(ROOT, 'docs/assets/theme-sync.js'), 'utf8');
const KEY = '__da_theme_pref';
let palette: any;
let osDark = false;

function run() {
  new Function('__md_get', '__md_set', SCRIPT)(() => palette, (_k: string, v: any) => { palette = v; });
}
const theme = () => document.documentElement.getAttribute('data-theme');

beforeEach(() => {
  palette = null;
  osDark = false;
  localStorage.clear();
  vi.stubGlobal('matchMedia', () => ({ matches: osDark, addEventListener() {} }));
  document.body.innerHTML = [0, 1, 2].map((i) => `<input type="radio" name="__palette" id="__palette_${i}">`).join('');
});
afterEach(() => vi.unstubAllGlobals());

describe('docs theme follows the tools', () => {
  it.each([
    ['light', 1, 'default', 'light'],
    ['dark', 2, 'slate', 'dark'],
    ['system', 0, 'default', 'light'],
  ])('saved "%s" selects palette entry %i', (pref, index, scheme, shown) => {
    localStorage.setItem(KEY, pref);
    run();
    expect(palette.index).toBe(index);
    expect(palette.color.scheme).toBe(scheme);
    expect(theme()).toBe(shown);
  });

  it('with nothing saved, follows the system and saves nothing', () => {
    osDark = true;
    run();
    expect(palette.index).toBe(0);
    expect(theme()).toBe('dark');
    expect(localStorage.getItem(KEY)).toBeNull();
  });

  it('a reader who had chosen dark in the old two-entry palette keeps it', () => {
    palette = { index: 1, color: { media: '', scheme: 'slate', primary: 'deep-orange', accent: 'deep-orange' } };
    run();
    expect(palette.index).toBe(2);
    expect(localStorage.getItem(KEY)).toBe('dark');
  });

  it('the theme button saves the choice for the tools', () => {
    run();
    document.getElementById('__palette_2')!.click();
    expect(localStorage.getItem(KEY)).toBe('dark');
    expect(theme()).toBe('dark');
  });

  it('mkdocs.yml lists the palette in the order the script counts on', () => {
    const yml = readFileSync(resolve(ROOT, 'mkdocs.yml'), 'utf8');
    const media = [...yml.matchAll(/- media: "([^"]+)"/g)].map((m) => m[1]);
    expect(media).toEqual(['(prefers-color-scheme)', '(prefers-color-scheme: light)', '(prefers-color-scheme: dark)']);
  });
});
