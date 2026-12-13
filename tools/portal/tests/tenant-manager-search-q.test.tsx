/**
 * The search API takes `q` as given and refuses an empty `q=`, so the portal
 * drops what surrounds the typed text itself, and leaves q out when nothing
 * is left. A typed term with no spaces is the must-fire control: it is sent.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { useTenantData } from '../src/interactive/tools/tenant-manager/hooks/useTenantData.js';
import { apiFixture } from './helpers/api-fixture';

const searchBody = apiFixture('SearchResponse', {
  items: [{ id: 't-one', environment: 'prod' }],
  total_matched: 1,
  page_size: 500,
  next_offset: null,
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function searchURL(q: string): Promise<string> {
  const fetchMock = vi.fn((url: string) => {
    if (String(url).startsWith('/api/v1/tenants/search')) {
      return Promise.resolve({ ok: true, status: 200, headers: new Headers(), json: () => Promise.resolve(searchBody) });
    }
    return Promise.reject(new Error('offline test'));
  });
  vi.stubGlobal('fetch', fetchMock);
  const { result } = renderHook(() => useTenantData({ setApiNotification: () => {}, t: (_zh: string, en: string) => en, q }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  const call = fetchMock.mock.calls.map((c) => String(c[0])).find((u) => u.startsWith('/api/v1/tenants/search'));
  expect(call).toBeDefined();
  return call as string;
}

describe('useTenantData — q', () => {
  it('sends a typed term as typed', async () => {
    expect(new URLSearchParams((await searchURL('db')).split('?')[1]).get('q')).toBe('db');
  });
  it('drops the spaces around it', async () => {
    expect(new URLSearchParams((await searchURL('  db a  ')).split('?')[1]).get('q')).toBe('db a');
  });
  it('leaves out a q of spaces only', async () => {
    expect(new URLSearchParams((await searchURL('   ')).split('?')[1]).has('q')).toBe(false);
  });
});
