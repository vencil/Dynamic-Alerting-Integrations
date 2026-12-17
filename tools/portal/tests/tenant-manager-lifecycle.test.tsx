/**
 * The batch maintenance / silent dialog offers both directions — start (with
 * an expiry and when it ends by itself) and end early — and the page says
 * where adding and removing a tenant is done, with a guide that exists.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import TenantManager from '../src/interactive/tools/tenant-manager.jsx';
import { OperationalModeModal } from '../src/interactive/tools/tenant-manager/components/OperationalModeModal.jsx';

const NOW = new Date('2026-09-25T10:00:00.123Z');
const REPO_ROOT = resolve(__dirname, '../../..');

describe('OperationalModeModal — start and end', () => {
  it.each([
    ['maintenance', '_state_maintenance'],
    ['silent', '_silent_mode'],
  ])('%s: start carries expires and says it ends by itself', (kind, key) => {
    render(<OperationalModeModal kind={kind} tenants={[{ name: 't-a', configError: '' }]} onClose={() => {}} now={NOW} />);
    expect(screen.getByTestId('mode-action-start')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('mode-yaml').textContent).toContain(`${key}:`);
    expect(screen.getByTestId('mode-yaml').textContent).toContain('expires: "2026-09-26T10:00:00Z"');
    const note = screen.getByTestId('expiry-note').textContent || '';
    expect(note).toContain('2026-09-26T10:00:00Z');
    expect(note).toMatch(/ends by itself/);
    expect(note).toMatch(/next reload/);
  });

  it.each([
    ['maintenance', '_state_maintenance'],
    ['silent', '_silent_mode'],
  ])('%s: end early gives the "disable" fragment and says what to replace', (kind, key) => {
    render(<OperationalModeModal kind={kind} tenants={[{ name: 't-a', configError: '' }]} onClose={() => {}} now={NOW} />);
    fireEvent.click(screen.getByTestId('mode-action-end'));
    expect(screen.getByTestId('mode-action-end')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('mode-yaml').textContent).toBe(`# t-a\n    ${key}: "disable"`);
    expect(screen.getByTestId('expiry-note').textContent).toContain(`Replace the tenant's existing ${key} block`);
  });

  it('a degraded tenant gets no fragment in either direction', () => {
    render(<OperationalModeModal kind="silent" tenants={[{ name: 't-bad', configError: 'malformed_yaml' }]} onClose={() => {}} now={NOW} />);
    fireEvent.click(screen.getByTestId('mode-action-end'));
    expect(screen.getByTestId('mode-yaml').textContent).toBe('');
    expect(screen.getByRole('button', { name: 'Copy' })).toBeDisabled();
    expect(screen.queryByTestId('expiry-note')).toBeNull();
    expect(screen.getByTestId('modal-excluded')).toHaveTextContent('t-bad');
  });
});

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
    expect(link.href).toMatch(/\/blob\/main\/docs\/scenarios\/tenant-lifecycle\.en\.md$/);
  });

  it('the guide it links to is a file in the repo (and its Chinese twin)', async () => {
    render(<TenantManager />);
    const link = (await screen.findByTestId('lifecycle-guide')) as HTMLAnchorElement;
    const path = link.href.split('/blob/main/')[1];
    expect(existsSync(resolve(REPO_ROOT, path)), path).toBe(true);
    const zh = path.replace(/\.en\.md$/, '.md');
    expect(existsSync(resolve(REPO_ROOT, zh)), zh).toBe(true);
  });

  it('the batch dialog opens from the selection (lazy chunk) and closes with Esc', async () => {
    render(<TenantManager />);
    await screen.findByTestId('lifecycle-hint');
    fireEvent.click(screen.getByRole('button', { name: 'Select All Filtered' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Silent Mode YAML' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByTestId('mode-yaml').textContent).toContain('_silent_mode:');
    // Press Esc once the dialog can take keys: focus has moved into it (#4928).
    await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement));
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
});
