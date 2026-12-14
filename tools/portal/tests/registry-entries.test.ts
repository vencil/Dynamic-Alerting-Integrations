/**
 * The portal build's tool list is docs/assets/tool-registry.yaml (#4783 W3.1):
 * one generated entry per tool (registry-entries.mjs), each mounting the
 * tool's `file:` through entries/mount-tool.jsx. Pinned here: every `shell:`
 * names a layout mountTool has, a bad entry stops the build by name, and what
 * the pages read (dist/tool-registry.json) carries no build-only field.
 */
import { describe, expect, it } from 'vitest';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import {
  entrySource, HUB_SECTIONS, loadHubSections, loadRegistry, publicRegistry, PUBLIC_FIELDS,
  ROLE_FIELDS, rolesModuleSource,
} from '../registry-entries.mjs';
import { SHELLS } from '../entries/mount-tool.jsx';

const withRegistry = (text: string, fn: (file: string) => void) => {
  const dir = mkdtempSync(join(tmpdir(), 'portal-registry-'));
  try {
    const file = join(dir, 'tool-registry.yaml');
    writeFileSync(file, text);
    fn(file);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
};

describe('tool-registry.yaml as the build reads it', () => {
  const tools = loadRegistry();

  it('every shell: is a layout mountTool knows', () => {
    const unknown = tools.filter((t: { shell?: string }) => t.shell !== undefined && !(t.shell in SHELLS))
      .map((t: { key: string; shell: string }) => `${t.key}: ${t.shell}`);
    expect(unknown).toEqual([]);
    // recipe-builder draws no page of its own: its standalone page is the shell's.
    expect(tools.find((t: { key: string }) => t.key === 'recipe-builder').shell).toBe('centered');
  });

  it('a generated entry imports the tool file and mounts it under its key', () => {
    const tool = tools.find((t: { key: string }) => t.key === 'recipe-builder');
    const src = entrySource(tool);
    expect(src).toContain('tools/portal/src/interactive/tools/recipe-builder.jsx');
    expect(src).toContain('mountTool(Tool, "recipe-builder", "centered", {"en":"Custom Alert Recipe Builder"');
  });

  it('a tool with no shell: gets null, and its title for the page header', () => {
    const tool = tools.find((t: { key: string }) => t.key === 'tenant-manager');
    expect(entrySource(tool)).toContain('mountTool(Tool, "tenant-manager", null, {"en":"Tenant Manager","zh":"租戶管理器"});');
  });

  it.each([
    ['a file: relative to src/, not the repo root', 'tools:\n- key: a\n  file: interactive/tools/playground.jsx\n', /file: must be an existing path/],
    ['a file: that does not exist', 'tools:\n- key: a\n  file: tools/portal/src/interactive/tools/nope.jsx\n', /file: must be an existing path/],
    ['a key that is no bundle name', 'tools:\n- key: chunk-a\n  file: tools/portal/src/interactive/tools/playground.jsx\n', /key must be/],
    ['a duplicate key', 'tools:\n- key: a\n  file: tools/portal/src/interactive/tools/playground.jsx\n- key: a\n  file: tools/portal/src/interactive/tools/playground.jsx\n', /duplicate key/],
    ['no tools', 'tools: []\n', /non-empty tools/],
  ])('refuses %s', (_why, text, msg) => {
    withRegistry(text, (file) => expect(() => loadRegistry(file)).toThrow(msg));
  });

  it('the pages get the public fields only', () => {
    const out = publicRegistry(tools);
    expect(out.tools).toHaveLength(tools.length);
    const fields = new Set(out.tools.flatMap((t: object) => Object.keys(t)));
    expect([...fields].every((f) => PUBLIC_FIELDS.includes(f))).toBe(true);
    expect(fields.has('file')).toBe(false);
  });

  it('the Hub gets the icons and role entries, nothing else beside the tools', () => {
    const out = publicRegistry(tools, loadHubSections());
    expect(Object.keys(out).sort()).toEqual(['tools', ...HUB_SECTIONS].sort());
    expect(out.roles.map((r: { role: string }) => r.role)).toEqual(['tenant', 'platform', 'domain']);
    expect(Object.keys(out.icons)).toContain('dashboard');
    // A section the registry does not hold is left out, not shipped empty.
    withRegistry('tools: []\n', (file) => expect(loadHubSections(file)).toEqual({}));
  });

  // #4839: the getting-started wizard's roles are the registry's, served as
  // a module; it gets the fields it shows, not the Hub's tasks or audience.
  it('the wizard gets each role\'s id, icon, title and desc as a module', () => {
    const src = rolesModuleSource();
    const m = src.match(/^export default (.*);\n$/s);
    expect(m, src).not.toBeNull();
    const roles = JSON.parse(m![1]);
    const reg = loadHubSections().roles;
    expect(roles.map((r: { role: string }) => r.role)).toEqual(reg.map((r: { role: string }) => r.role));
    for (const r of roles) expect(Object.keys(r).sort()).toEqual([...ROLE_FIELDS].sort());
    withRegistry('tools: []\nroles: []\n', (file) => expect(() => rolesModuleSource(file)).toThrow(/non-empty roles/));
  });
});
