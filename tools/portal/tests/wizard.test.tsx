/**
 * Getting-started wizard: role → goal → one to three next steps.
 *
 * Two halves. The routing table (src/getting-started/wizard/journeys.js) is
 * data, so its shape is held here: every tool it opens is a registry key,
 * every document it opens exists (with its English twin), every goal has one
 * to three steps. Then the component: choosing walks the steps, a link (or a
 * jsx-loader alias redirect) opens at a goal, ticks persist in localStorage,
 * and the retired onboarding keys land on choices the wizard has.
 *
 * jsdom, window.__t = English (test-setup.ts).
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, within } from '@testing-library/react';
import { readFileSync, existsSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import GettingStartedWizard from '../src/getting-started/wizard.jsx';
import { load as loadYaml } from 'js-yaml';
import { GOALS, stepHref } from '../src/getting-started/wizard/journeys.js';
import { ROLES } from '../src/getting-started/wizard/roles.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(__dirname, '../../../');
const read = (rel: string) => readFileSync(resolve(REPO, rel), 'utf8');

// The registry's roles, read from the YAML itself (not through the virtual
// module the wizard imports), so a broken module cannot agree with itself.
const REGISTRY_ROLES: any[] = (loadYaml(read('docs/assets/tool-registry.yaml')) as any).roles;
const REGISTRY_ROLE_IDS: string[] = REGISTRY_ROLES.map((r) => r.role);

const REGISTRY_KEYS = new Set(
  [...read('docs/assets/tool-registry.yaml').matchAll(/^- key: ([a-z0-9-]+)$/gm)].map((m) => m[1]),
);

// jsx-loader.html's TOOL_ALIASES, as written there.
function loaderAliases(): Record<string, string | null> {
  const block = read('docs/assets/jsx-loader.html').match(/var TOOL_ALIASES = \{\n([\s\S]*?)\n\s*\};/);
  expect(block, 'TOOL_ALIASES not found in jsx-loader.html').not.toBeNull();
  const out: Record<string, string | null> = {};
  for (const line of block![1].split('\n')) {
    const m = line.match(/^\s*'([a-z0-9-]+)':\s*(null|'([^']*)')/);
    if (m) out[m[1]] = m[2] === 'null' ? null : m[3];
  }
  return out;
}

const ALL_GOALS = Object.entries(GOALS).flatMap(([role, goals]: [string, any[]]) => goals.map((g) => ({ role, ...g })));
const ALL_STEPS = ALL_GOALS.flatMap((g: any) => g.steps.map((s: any) => ({ role: g.role, goal: g.id, ...s })));

describe('getting-started routing table', () => {
  it('reads the registry (the key predicate is not vacuous)', () => {
    expect(REGISTRY_KEYS.has('wizard')).toBe(true);
    expect(REGISTRY_KEYS.size).toBeGreaterThan(20);
  });

  // #4839: one list of roles. The wizard's are the registry's, in its order,
  // with its texts and icon; journeys.js only keys goals by them.
  it('the roles are the registry roles, with the registry texts and icon', () => {
    expect(REGISTRY_ROLE_IDS.length).toBeGreaterThan(0);
    expect(ROLES.map((r: any) => r.id)).toEqual(REGISTRY_ROLE_IDS);
    for (const [i, r] of (ROLES as any[]).entries()) {
      const reg = REGISTRY_ROLES[i];
      expect(r.label, r.id).toBe(reg.title.en);
      expect(r.desc, r.id).toBe(reg.desc.en);
      expect(typeof reg.icon === 'string' && reg.icon.trim() !== '', `${r.id}: registry role has no icon`).toBe(true);
      expect(r.icon, r.id).toBe(reg.icon);
    }
  });

  it('journeys.js has goals for every registry role and for no other role', () => {
    const goalKeys = Object.keys(GOALS);
    const missing = REGISTRY_ROLE_IDS.filter((id) => !goalKeys.includes(id));
    const unknown = goalKeys.filter((id) => !REGISTRY_ROLE_IDS.includes(id));
    expect(missing, 'registry roles with no goals in journeys.js').toEqual([]);
    expect(unknown, 'journeys.js goal keys that are not registry roles').toEqual([]);
  });

  it('every role has three to five goals', () => {
    expect(ROLES.map((r: any) => r.id)).toEqual(REGISTRY_ROLE_IDS);
    for (const r of ROLES as any[]) {
      const n = (GOALS as any)[r.id].length;
      expect(n, r.id).toBeGreaterThanOrEqual(3);
      expect(n, r.id).toBeLessThanOrEqual(5);
    }
  });

  it.each(ALL_GOALS.map((g: any) => [`${g.role}/${g.id}`, g]))('%s leads to one to three steps with unique ids', (_k, g: any) => {
    expect(g.steps.length).toBeGreaterThanOrEqual(1);
    expect(g.steps.length).toBeLessThanOrEqual(3);
    expect(new Set(g.steps.map((s: any) => s.id)).size).toBe(g.steps.length);
  });

  it('goal ids are unique within a role', () => {
    for (const [role, goals] of Object.entries(GOALS) as [string, any[]][]) {
      expect(new Set(goals.map((g) => g.id)).size, role).toBe(goals.length);
    }
  });

  it.each(ALL_STEPS.map((s: any) => [`${s.role}/${s.goal}/${s.id}`, s]))('%s opens something that exists', (_k, s: any) => {
    expect(!!s.tool !== !!s.doc, 'a step is a tool or a doc, not both').toBe(true);
    if (s.tool) {
      expect(REGISTRY_KEYS.has(s.tool), `${s.tool} is not a tool-registry key`).toBe(true);
      expect(stepHref(s, 'en')).toBe(`../assets/jsx-loader.html?component=${s.tool}`);
    } else {
      expect(existsSync(resolve(REPO, s.doc)), `${s.doc} does not exist`).toBe(true);
      const en = s.doc.replace(/\.md$/, '.en.md');
      expect(existsSync(resolve(REPO, en)), `${en} does not exist`).toBe(true);
      expect(stepHref(s, 'zh')).toMatch(new RegExp(`/blob/main/${s.doc}$`));
      expect(stepHref(s, 'en')).toMatch(new RegExp(`/blob/main/${en}$`));
    }
  });

  it('every jsx-loader alias that targets the wizard names a role and goal it has', () => {
    const toWizard = Object.entries(loaderAliases()).filter(([, t]) => t && t.split('?')[0] === 'wizard');
    expect(toWizard.map(([k]) => k).sort()).toEqual(['architecture-quiz', 'master-onboarding', 'onboarding-checklist']);
    for (const [old, target] of toWizard) {
      const q = new URLSearchParams((target as string).split('?')[1] || '');
      const role = q.get('role');
      if (role) expect(ROLES.some((r: any) => r.id === role), `${old}: role=${role}`).toBe(true);
      const goal = q.get('goal');
      if (goal) expect((GOALS as any)[role!].some((g: any) => g.id === goal), `${old}: goal=${goal}`).toBe(true);
    }
  });
});

// The storage key is part of the contract: renaming it drops every reader's ticks.
const STORAGE_KEY = 'da-getting-started';
const CLEAN = '/assets/jsx-loader.html?component=wizard';
const go = (url: string) => window.history.replaceState(null, '', url);
const current = () => screen.getAllByRole('button').find((b) => b.getAttribute('aria-current') === 'step')?.textContent;

describe('GettingStartedWizard', () => {
  beforeEach(() => {
    cleanup();
    window.localStorage.clear();
    go(CLEAN);
  });

  it('starts at the role step; later steps cannot be reached yet', () => {
    render(<GettingStartedWizard />);
    expect(current()).toBe('Role');
    expect(screen.getByTestId('gs-step-goal')).toBeDisabled();
    // Picking a card moves on: no inert Back or disabled Next, a hint instead.
    expect(screen.queryByTestId('gs-next')).toBeNull();
    expect(screen.getByTestId('gs-next-hint')).toHaveTextContent('Pick a card to continue');
    expect(screen.queryByRole('button', { name: /Back/ })).toBeNull();
  });

  it('after a choice, the steps have Back, and Next where it can be used', () => {
    render(<GettingStartedWizard />);
    fireEvent.click(screen.getByTestId('gs-role-platform'));
    expect(current()).toBe('Goal');
    const back = screen.getByRole('button', { name: /Back/ });
    expect(back).toBeEnabled();
    expect(screen.getByTestId('gs-next-hint')).toBeInTheDocument();
    fireEvent.click(back);
    expect(current()).toBe('Role');
    // Back on the first step with a role chosen: Next works (no hint).
    expect(screen.getByTestId('gs-next')).toBeEnabled();
    expect(screen.queryByTestId('gs-next-hint')).toBeNull();
    expect(screen.queryByRole('button', { name: /Back/ })).toBeNull();
  });

  it('role → goal → next steps, mirrored into the URL', () => {
    render(<GettingStartedWizard />);
    fireEvent.click(screen.getByTestId('gs-role-platform'));
    expect(current()).toBe('Goal');
    // Only the platform's goals are offered.
    expect(screen.getByTestId('gs-goal-import')).toBeInTheDocument();
    expect(screen.queryByTestId('gs-goal-first-config')).toBeNull();
    fireEvent.click(screen.getByTestId('gs-goal-import'));
    expect(current()).toBe('Next steps');
    expect(screen.getByRole('heading', { level: 2, name: /Import existing alert rules/ })).toBeInTheDocument();
    expect(screen.getByTestId('gs-link-migration-simulator')).toHaveAttribute('href', '../assets/jsx-loader.html?component=migration-simulator');
    const q = new URLSearchParams(window.location.search);
    expect(q.get('component')).toBe('wizard');
    expect(q.get('role')).toBe('platform');
    expect(q.get('goal')).toBe('import');
  });

  it('a link with role and goal opens on the next steps', () => {
    go(`${CLEAN}&role=tenant&goal=routing`);
    render(<GettingStartedWizard />);
    expect(current()).toBe('Next steps');
    expect(screen.getByRole('heading', { level: 2, name: /Decide where alerts go/ })).toBeInTheDocument();
  });

  it('a link with only a role (an alias redirect) opens on the goal step', () => {
    go(`${CLEAN}&role=platform`);
    render(<GettingStartedWizard />);
    expect(current()).toBe('Goal');
  });

  it('a link with an unknown goal falls back to choosing the goal', () => {
    go(`${CLEAN}&role=domain&goal=not-a-goal`);
    render(<GettingStartedWizard />);
    expect(current()).toBe('Goal');
  });

  it('an older #role= link still picks the role', () => {
    go(`${CLEAN}#role=tenant&option=routing`);
    render(<GettingStartedWizard />);
    expect(current()).toBe('Goal');
    expect(screen.getByTestId('gs-goal-first-config')).toBeInTheDocument();
  });

  it('ticks persist in localStorage and come back after a reload', () => {
    go(`${CLEAN}&role=platform&goal=greenfield`);
    const first = render(<GettingStartedWizard />);
    expect(screen.getByTestId('gs-progress')).toHaveTextContent('0 of 3 done');
    fireEvent.click(screen.getAllByRole('checkbox')[1]);
    expect(screen.getByTestId('gs-progress')).toHaveTextContent('1 of 3 done');
    const stored = JSON.parse(window.localStorage.getItem(STORAGE_KEY)!);
    expect(stored.done).toEqual({ 'platform/greenfield/deployment-wizard': true });
    first.unmount();

    // A visit without a role in the URL resumes from storage.
    go(CLEAN);
    render(<GettingStartedWizard />);
    expect(current()).toBe('Next steps');
    expect(screen.getAllByRole('checkbox')[1]).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: /Clear the ticks/ }));
    expect(screen.getByTestId('gs-progress')).toHaveTextContent('0 of 3 done');
  });

  it('start over clears the choice', () => {
    go(`${CLEAN}&role=platform&goal=greenfield`);
    render(<GettingStartedWizard />);
    fireEvent.click(screen.getByRole('button', { name: /Start over/ }));
    expect(current()).toBe('Role');
    expect(new URLSearchParams(window.location.search).get('role')).toBeNull();
  });

  it('a domain step names the silent-by-default packs from the platform data', async () => {
    vi.resetModules();
    const pd = JSON.parse(read('docs/assets/platform-data.json'));
    const packs = Object.keys(pd.declaredKeys).filter((id) => pd.declaredKeys[id].length > 0);
    const [probe, dropped] = packs;
    pd.rulePacks[probe].label = 'ProbePackLabel4012';
    const droppedLabel = pd.rulePacks[dropped]?.label || dropped;
    pd.declaredKeys[dropped] = [];
    (window as any).__PLATFORM_DATA = pd;
    try {
      const { default: Fresh } = await import('../src/getting-started/wizard.jsx');
      go(`${CLEAN}&role=domain&goal=thresholds`);
      render(<Fresh />);
      const step = screen.getByTestId('gs-link-calculator').closest('li')!;
      const note = within(step).getByText((t) => t.includes('_state_unset_thresholds'));
      expect(note.textContent).toContain('ProbePackLabel4012');
      expect(note.textContent).not.toContain(droppedLabel);
    } finally {
      (window as any).__PLATFORM_DATA = undefined;
    }
  });
});
