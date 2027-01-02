/**
 * The accent says "you can click this" or "this is selected"; red, amber,
 * green and blue say what state something is in. On an alerting page the two
 * must not look alike, so the accent keeps a distance from every status
 * colour, and an information box does not borrow the accent's tint.
 *
 * Distance: OKLab ΔE × 100. The blue accent this replaced was 0 from `info`
 * (the same value); the docs site's orange was 9 from `error`.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { PORTAL } from './helpers/bundle-inputs';

const CSS = readFileSync(resolve(PORTAL, '..', '..', 'docs/assets/design-tokens.css'), 'utf8');

function token(selector: string, name: string): string {
  const start = CSS.indexOf(`${selector} {`);
  const m = new RegExp(`--da-color-${name}:\\s*(#[0-9a-f]{6});`, 'i').exec(CSS.slice(start, CSS.indexOf('\n}', start)));
  expect(m, `${name} in ${selector}`).not.toBeNull();
  return m![1];
}

function oklab(hex: string): number[] {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}
const distance = (a: string, b: string) => 100 * Math.hypot(...oklab(a).map((v, i) => v - oklab(b)[i]));

describe.each([['light', ':root'], ['dark', '[data-theme="dark"]']])('%s theme: the accent is no status colour', (_name, sel) => {
  it.each(['success', 'warning', 'error', 'info'])('accent is at least 15 from %s', (status) => {
    expect(distance(token(sel, 'accent'), token(sel, status))).toBeGreaterThanOrEqual(15);
  });
});

describe('an information box uses the info tint', () => {
  const src = join(PORTAL, 'src');
  const files = (readdirSync(src, { recursive: true }) as string[]).filter((f) => /\.(jsx|js)$/.test(f));
  // One class string or style rule that has the accent's tint under info text.
  const MIXED = /[`'"][^`'"]*(?:accent-soft\)[^`'"]*info-text\)|info-text\)[^`'"]*[^:]bg-\[color:var\(--da-color-accent-soft\))[^`'"]*[`'"]/;

  it('no class string pairs accent-soft with info-text', () => {
    expect(files.length).toBeGreaterThan(50);
    expect(files.filter((f) => MIXED.test(readFileSync(join(src, f), 'utf8')))).toEqual([]);
  });

  it('the check sees the pair', () => {
    expect(MIXED.test(`'bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-info-text)]'`)).toBe(true);
    expect(MIXED.test(`'bg-[color:var(--da-color-info-soft)] text-[color:var(--da-color-info-text)]'`)).toBe(false);
  });
});
