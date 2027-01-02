/**
 * #1075: da/no-saturated-text-token sends every error / warning text to the
 * `-text` variant. That only fixes contrast if the variant really clears
 * WCAG AA (4.5:1, normal-size text) on the backgrounds the portal puts it
 * on — the `-soft` tint and the plain surface / page — in both themes.
 * Measured from docs/assets/design-tokens.css, so a token edit that breaks
 * the pairing turns this red. The saturated token is measured too, on the
 * light-theme tint: if it ever passed, the lint rule would be blocking a
 * fine color and should be revisited.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { PORTAL } from './helpers/bundle-inputs';

const CSS = readFileSync(resolve(PORTAL, '..', '..', 'docs/assets/design-tokens.css'), 'utf8');

/** The custom properties of the first block opened by `selector {`. */
function block(selector: string): Record<string, string> {
  const start = CSS.indexOf(`${selector} {`);
  expect(start, `${selector} block in design-tokens.css`).toBeGreaterThanOrEqual(0);
  const body = CSS.slice(start, CSS.indexOf('}', start));
  const out: Record<string, string> = {};
  for (const m of body.matchAll(/(--da-[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]] = m[2].trim();
  return out;
}

function luminance(hex: string): number {
  const h = hex.replace('#', '');
  expect(h, `${hex} is a 6-digit hex`).toMatch(/^[0-9a-fA-F]{6}$/);
  const [r, g, b] = [0, 2, 4].map((i) => {
    const c = parseInt(h.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const THEMES = { light: block(':root'), dark: block('[data-theme="dark"]') };

describe.each(Object.entries(THEMES))('%s theme: -text variants pass WCAG AA', (_theme, tokens) => {
  it.each(['error', 'warning'])('%s-text on -soft, surface and bg ≥ 4.5:1', (tone) => {
    const fg = tokens[`--da-color-${tone}-text`];
    for (const bg of [`--da-color-${tone}-soft`, '--da-color-surface', '--da-color-bg']) {
      const ratio = contrast(fg, tokens[bg]);
      expect(ratio, `${tone}-text ${fg} on ${bg} ${tokens[bg]}: ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

// #4828 F6: muted text sits on every neutral background and on the
// accent tint (a chosen card); axe found dark muted at 4.0:1 on
// surface-hover and 4.48:1 on accent-soft.
describe.each(Object.entries(THEMES))('%s theme: muted text passes WCAG AA', (_theme, tokens) => {
  it.each(['--da-color-bg', '--da-color-surface', '--da-color-surface-hover', '--da-color-accent-soft'])(
    'muted on %s ≥ 4.5:1', (bg) => {
      const ratio = contrast(tokens['--da-color-muted'], tokens[bg]);
      expect(ratio, `muted ${tokens['--da-color-muted']} on ${bg} ${tokens[bg]}: ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(4.5);
    });
});

// #5125: a dependency-graph node's label sits on `light`, and the selected
// node swaps the two, so one pair covers both states.
describe.each(Object.entries(THEMES))('%s theme: dependency-graph labels pass WCAG AA', (_theme, tokens) => {
  it.each(['infra', 'database', 'middleware', 'runtime', 'custom'])('%s text / light ≥ 4.5:1', (cat) => {
    const ratio = contrast(tokens[`--da-color-dep-${cat}-text`], tokens[`--da-color-dep-${cat}-light`]);
    expect(ratio, `${cat}: ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(4.5);
  });
});

// The Hub's language button fills with hero-accent on hover; its resting
// hero-fg text was 1.74:1 there.
describe.each(Object.entries(THEMES))('%s theme: Hub language button on hover passes WCAG AA', (_theme, tokens) => {
  it('hover text on hover fill ≥ 4.5:1', () => {
    const hub = readFileSync(resolve(PORTAL, 'src/pages/hub.css'), 'utf8');
    const rule = (selector: string) => {
      const m = hub.match(new RegExp(`^${selector}\\s*\\{([^}]*)\\}`, 'm'));
      if (!m) throw new Error(`${selector} not found in hub.css`);
      return m[1];
    };
    const token = (body: string, prop: string) => body.match(new RegExp(`(?:^|[;\\s])${prop}:\\s*var\\((--da-[\\w-]+)\\)`))?.[1];
    const hover = rule('#lang-toggle:hover');
    const fg = token(hover, 'color') ?? token(rule('#lang-toggle'), 'color');
    const bg = token(hover, 'background');
    expect(fg && bg, 'hover colours found in hub.css').toBeTruthy();
    const ratio = contrast(tokens[fg!], tokens[bg!]);
    expect(ratio, `${fg} on ${bg}: ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(4.5);
  });
});

describe('light theme: the saturated token fails AA as text (why the lint rule exists)', () => {
  it.each(['error', 'warning'])('%s on %s-soft < 4.5:1', (tone) => {
    const t = THEMES.light;
    expect(contrast(t[`--da-color-${tone}`], t[`--da-color-${tone}-soft`])).toBeLessThan(4.5);
  });
});
