/**
 * apiRequest / useApiMutation (_common/api/api-request.js): the one reader of
 * tenant-api answers. Every outcome is one of a closed set (ok / http /
 * network / aborted), a failure is never reported as done, a 429 waits for
 * Retry-After once, and a refused path is a bug that surfaces.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { apiRequest, useApiMutation } from '../src/interactive/tools/_common/api/api-request.js';
import { ApiPathError } from '../src/interactive/tools/_common/api/api-fetch.js';
import { parseRetryAfter, ERROR_CODES, REMEDY_COPY } from '../src/interactive/tools/_common/api/classify-error.js';

const EMPTY = Symbol('empty body');
const takePathRefusals = () => (globalThis as any).takePathRefusals() as Error[];

function answer(status: number, body: any = {}, headers: Record<string, string> = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(headers),
    json: () => (body === EMPTY ? Promise.reject(new SyntaxError('empty')) : Promise.resolve(body)),
  } as any;
}

function stub(...answers: any[]) {
  const f = vi.fn(() => {
    const next = answers.length > 1 ? answers.shift() : answers[0];
    return typeof next === 'function' ? next() : Promise.resolve(next);
  });
  vi.stubGlobal('fetch', f);
  return f;
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('parseRetryAfter — one reader for the portal', () => {
  it.each([
    ['0', 0], ['7', 7], [' 12 ', 12],
    ['5s', null], ['-1', null], ['1.5', null], ['', null], [null, null], [undefined, null],
    ['Wed, 21 Oct 2026 07:28:00 GMT', null],
  ])('%j → %j', (raw, want) => {
    expect(parseRetryAfter(raw as any)).toBe(want);
  });
});

describe('apiRequest — the answer is a closed union', () => {
  it('2xx → ok with the parsed body; an object body is sent as JSON', async () => {
    const f = stub(answer(200, { id: 'g' }));
    const r = await apiRequest('/api/v1/groups/g', { method: 'PUT', body: { label: 'G' } });
    expect(r).toEqual({ ok: true, status: 200, data: { id: 'g' }, committed: false });
    const [, init] = f.mock.calls[0] as any[];
    expect(init.method).toBe('PUT');
    expect(init.body).toBe('{"label":"G"}');
    expect(init.headers['Content-Type']).toBe('application/json');
  });

  it('2xx with an empty body → ok, data null', async () => {
    stub(answer(204, EMPTY));
    expect(await apiRequest('/api/v1/groups/g', { method: 'DELETE' })).toMatchObject({ ok: true, data: null });
  });

  it('an error answer → http with the remedy message, never ok', async () => {
    stub(answer(409, { code: ERROR_CODES.GROUP_ID_UNAVAILABLE, error: 'taken' }));
    const r: any = await apiRequest('/api/v1/groups/g', { method: 'PUT', body: {} });
    expect(r.ok).toBe(false);
    expect(r.reason).toBe('http');
    expect(r.status).toBe(409);
    expect(r.remedy).toBe('choose_other');
    expect(r.message).toContain(REMEDY_COPY.choose_other.en);
    expect(r.message).toContain('taken');
  });

  it('a committed STATE_RELOAD_FAILED is done, with the server text as its warning', async () => {
    stub(answer(500, { code: ERROR_CODES.STATE_RELOAD_FAILED, committed: true, error: 'saved; reload failed' }));
    const r: any = await apiRequest('/api/v1/groups/g', { method: 'PUT', body: {} });
    expect(r).toMatchObject({ ok: true, committed: true, warning: 'saved; reload failed' });
  });

  it('an uncommitted STATE_RELOAD_FAILED is a failure', async () => {
    stub(answer(500, { code: ERROR_CODES.STATE_RELOAD_FAILED, committed: false, error: 'x' }));
    expect(await apiRequest('/api/v1/groups/g', { method: 'PUT', body: {} })).toMatchObject({ ok: false, reason: 'http' });
  });

  it('no answer → network, never ok (no local-only success)', async () => {
    stub(() => Promise.reject(new TypeError('Failed to fetch')));
    const r: any = await apiRequest('/api/v1/groups/g', { method: 'PUT', body: {} });
    expect(r.ok).toBe(false);
    expect(r.reason).toBe('network');
    expect(r).not.toHaveProperty('localOnly');
  });

  it('an aborted request → aborted', async () => {
    const c = new AbortController();
    stub(() => { c.abort(); return Promise.reject(new DOMException('aborted', 'AbortError')); });
    expect(await apiRequest('/api/v1/me', { signal: c.signal })).toEqual({ ok: false, reason: 'aborted' });
  });

  it('a 401 says whether the page is leaving for sign-in', async () => {
    stub(answer(401, {}));
    const r: any = await apiRequest('/api/v1/me');
    expect(r).toMatchObject({ ok: false, reason: 'http', status: 401, unauthorized: true });
    expect(typeof r.leftForSignIn).toBe('boolean');
  });

  it('a refused path is thrown, not folded into network', async () => {
    stub(answer(200));
    await expect(apiRequest('/not-api')).rejects.toBeInstanceOf(ApiPathError);
    expect(takePathRefusals()).toHaveLength(1);
  });
});

describe('apiRequest — 429 with rateLimit', () => {
  it('waits Retry-After (capped) once, then retries; onWait is cleared afterwards', async () => {
    vi.useFakeTimers();
    const f = stub(answer(429, {}, { 'Retry-After': '90' }), answer(200, { ok: 1 }));
    const onWait = vi.fn();
    const p = apiRequest('/api/v1/tenants/search', { rateLimit: { maxWaitS: 2, onWait } });
    await vi.advanceTimersByTimeAsync(0);
    expect(onWait).toHaveBeenLastCalledWith(2);
    expect(f).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(2000);
    expect(await p).toMatchObject({ ok: true, data: { ok: 1 } });
    expect(f).toHaveBeenCalledTimes(2);
    expect(onWait).toHaveBeenLastCalledWith(null);
  });

  it('without a usable Retry-After the 429 is returned as is', async () => {
    const f = stub(answer(429, {}, { 'Retry-After': 'soon' }));
    const onWait = vi.fn();
    const r: any = await apiRequest('/api/v1/tenants/search', { rateLimit: { onWait } });
    expect(r).toMatchObject({ ok: false, status: 429 });
    expect(f).toHaveBeenCalledTimes(1);
    expect(onWait).not.toHaveBeenCalled();
  });

  it('an abort during the wait ends it, and clears onWait', async () => {
    vi.useFakeTimers();
    const c = new AbortController();
    const f = stub(answer(429, {}, { 'Retry-After': '5' }));
    const onWait = vi.fn();
    const p = apiRequest('/api/v1/tenants/search', { signal: c.signal, rateLimit: { onWait } });
    await vi.advanceTimersByTimeAsync(0);
    c.abort();
    expect(await p).toEqual({ ok: false, reason: 'aborted' });
    expect(f).toHaveBeenCalledTimes(1);
    expect(onWait).toHaveBeenLastCalledWith(null);
  });
});

describe('useApiMutation', () => {
  it('reports a network failure as "not sent" and returns it as a failure', async () => {
    stub(() => Promise.reject(new TypeError('Failed to fetch')));
    const onError = vi.fn();
    const { result } = renderHook(() => useApiMutation({ onError }));
    let r: any;
    await act(async () => { r = await result.current.run('/api/v1/groups/g', { method: 'DELETE' }); });
    expect(r.ok).toBe(false);
    expect(onError).toHaveBeenCalledWith('Could not reach tenant-api; the change was not sent.', r);
  });

  it('reports a committed STATE_RELOAD_FAILED through onWarning, not onError', async () => {
    stub(answer(500, { code: ERROR_CODES.STATE_RELOAD_FAILED, committed: true, error: 'reload pending' }));
    const onError = vi.fn();
    const onWarning = vi.fn();
    const { result } = renderHook(() => useApiMutation({ onError, onWarning }));
    await act(async () => { await result.current.run('/api/v1/groups/g', { method: 'DELETE' }); });
    expect(onWarning).toHaveBeenCalledWith('reload pending', expect.objectContaining({ committed: true }));
    expect(onError).not.toHaveBeenCalled();
  });

  it('a refused path is reported with its own text, not thrown into the handler', async () => {
    stub(answer(200));
    const onError = vi.fn();
    const { result } = renderHook(() => useApiMutation({ onError }));
    let r: any;
    await act(async () => { r = await result.current.run('/elsewhere'); });
    expect(r).toMatchObject({ ok: false, reason: 'refused' });
    expect(onError.mock.calls[0][0]).toMatch(/refused to request/);
    takePathRefusals();
  });

  it('aborts writes still in flight on unmount and reports nothing', async () => {
    let seen: AbortSignal | undefined;
    vi.stubGlobal('fetch', vi.fn((_u: string, init: any) => {
      seen = init.signal;
      return new Promise((_res, rej) => init.signal.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError'))));
    }));
    const onError = vi.fn();
    const { result, unmount } = renderHook(() => useApiMutation({ onError }));
    let p: Promise<any> = Promise.resolve();
    act(() => { p = result.current.run('/api/v1/groups/g', { method: 'DELETE' }); });
    unmount();
    expect(seen?.aborted).toBe(true);
    expect(await p).toEqual({ ok: false, reason: 'aborted' });
    expect(onError).not.toHaveBeenCalled();
  });
});
