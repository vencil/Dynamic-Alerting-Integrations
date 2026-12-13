/**
 * useAuth: a 2xx from /api/v1/me counts as an identity only when its body
 * is a JSON object. A static deployment (da-portal image or chart, no
 * tenant-api) answers /api/ with the Hub page — 200 text/html — and that
 * must read as "no API here" (demo), not as a signed-in caller with no
 * permissions, which would tell the user their RBAC is wrong.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { useAuth } from '../src/interactive/tools/tenant-manager/hooks/useAuth.js';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function answer(body: string, contentType: string, status = 200) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status, headers: { 'Content-Type': contentType } })));
}

describe('useAuth', () => {
  it('a 200 HTML page (static deployment, no tenant-api) is demo, not an identity', async () => {
    answer('<!doctype html><html><body>Hub</body></html>', 'text/html');
    const { result } = renderHook(() => useAuth());
    await waitFor(() => expect(result.current.authState).not.toBe('unknown'));
    expect(result.current.authState).toBe('demo');
    expect(result.current.authUser).toBeNull();
    expect(result.current.canWrite).toBe(false);
  });

  it('a 200 JSON identity is ok, and write permission is read from it', async () => {
    answer(JSON.stringify({ email: 'someone@example.com', permissions: { 'team-x': ['read', 'write'] } }), 'application/json');
    const { result } = renderHook(() => useAuth());
    await waitFor(() => expect(result.current.authState).toBe('ok'));
    expect(result.current.authUser).toMatchObject({ email: 'someone@example.com' });
    expect(result.current.canWrite).toBe(true);
  });

  it('a 200 JSON identity with no permissions is ok and read-only', async () => {
    answer(JSON.stringify({ email: 'someone@example.com', permissions: {} }), 'application/json');
    const { result } = renderHook(() => useAuth());
    await waitFor(() => expect(result.current.authState).toBe('ok'));
    expect(result.current.canWrite).toBe(false);
  });
});
