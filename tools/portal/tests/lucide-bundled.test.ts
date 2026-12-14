/**
 * lucide-react is bundled from the lockfile (#4527), not read off a global the
 * page loads from a CDN: the real build's inputs include its node_modules
 * files and no virtual module other than the build's own generated tool
 * entries and the registry's roles (registry-entries.mjs). The CDN side (loader tables, CSP) is
 * tests/shared/test_portal_third_party_origins.py.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { bundleInputs, PORTAL } from './helpers/bundle-inputs';
import { ENTRY_NS, loadRegistry, ROLES_INPUT } from '../registry-entries.mjs';

const SRC = resolve(PORTAL, 'src');
const importsLucide = (dir: string): string[] => readdirSync(dir, { withFileTypes: true, recursive: true })
  .filter((e) => e.isFile() && /\.(jsx?|tsx?)$/.test(e.name))
  .map((e) => join(e.parentPath, e.name))
  .filter((f) => /from\s+['"]lucide-react['"]/.test(readFileSync(f, 'utf8')));

describe('lucide-react', () => {
  it('is bundled from node_modules, with no virtual module standing in for it', () => {
    // The scope is every source that imports it; without one this test proves nothing.
    expect(importsLucide(SRC).length).toBeGreaterThan(0);
    const inputs = bundleInputs();
    const lucide = inputs.filter((p) => p.replace(/\\/g, '/').includes('/node_modules/lucide-react/'));
    expect(lucide.length).toBeGreaterThan(0);
    const entries = new Set([...loadRegistry().map((t: { key: string }) => `${ENTRY_NS}:${t.key}`), ROLES_INPUT]);
    expect(inputs.filter((p) => /^[\w-]+:/.test(p) && !/^[a-zA-Z]:[\\/]/.test(p) && !entries.has(p))).toEqual([]);
  }, 120_000);
});
