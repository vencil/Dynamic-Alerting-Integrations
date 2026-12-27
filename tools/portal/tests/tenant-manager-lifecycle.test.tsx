/**
 * The page says where adding and removing a tenant is done, with a guide
 * that exists. The batch mode dialog has its own file (OperationalModeModal).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';

const REPO_ROOT = resolve(__dirname, '../../..');

describe('TenantManager — adding / removing a tenant points elsewhere', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline test'))));
  });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('names both da-tools commands and links the lifecycle guide', async () => {
    render(<TenantManager />);
    const hint = await screen.findByTestId('lifecycle-hint');
    expect(hint.textContent).toContain('da-tools scaffold');
    expect(hint.textContent).toContain('da-tools offboard <tenant>');
    const link = within(hint).getByTestId('lifecycle-guide') as HTMLAnchorElement;
    expect(link.href).toMatch(/\/blob\/main\/docs\/integration\/tenant-lifecycle\.en\.md$/);
  });

  it('the guide it links to is a file in the repo (and its Chinese twin)', async () => {
    render(<TenantManager />);
    const link = (await screen.findByTestId('lifecycle-guide')) as HTMLAnchorElement;
    const path = link.href.split('/blob/main/')[1];
    expect(existsSync(resolve(REPO_ROOT, path)), path).toBe(true);
    const zh = path.replace(/\.en\.md$/, '.md');
    expect(existsSync(resolve(REPO_ROOT, zh)), zh).toBe(true);
  });
});
