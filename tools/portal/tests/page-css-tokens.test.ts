/**
 * The host pages' own CSS (src/pages/*.css) takes its colours from the --da-*
 * tokens. ESLint's colour rules read no .css, and loader.css once held its own
 * copy of the palette, so a tool page had another background than the Hub
 * (#5125).
 */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { PORTAL } from './helpers/bundle-inputs';

const PAGES = join(PORTAL, 'src', 'pages');
const files = readdirSync(PAGES).filter((f) => f.endsWith('.css'));

/** Hex, rgb() and hsl() colours in declaration values (not named ones); `#id` selectors and comments are not values. */
function literalColours(css: string): string[] {
  const bare = css.replace(/\/\*[\s\S]*?\*\//g, '');
  return [...bare.matchAll(/:[^;{}]*?(#[0-9a-fA-F]{3,8}\b|(?:rgb|hsl)a?\()[^;{}]*(?=[;}])/gi)].map((m) => m[1]);
}

describe('page CSS colours are tokens', () => {
  it('reads the pages\' stylesheets', () => expect(files).toEqual(expect.arrayContaining(['hub.css', 'loader.css'])));

  it.each(files)('%s holds no literal colour', (file) => {
    expect(literalColours(readFileSync(join(PAGES, file), 'utf8'))).toEqual([]);
  });

  it('sees a literal colour, not an id or a comment', () => {
    expect(literalColours('/* #fff */ #error { color: #991b1b; border: 1px solid #ABC } #add:hover { background: rgba(0,0,0,.5) } p { color: RGB(1,2,3); fill: Hsl(1 2% 3%) }'))
      .toEqual(['#991b1b', '#ABC', 'rgba(', 'RGB(', 'Hsl(']);
  });
});
