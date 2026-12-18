/**
 * The one fetch stand-in for portal tests.
 *
 * `wire(status, body)` is an answer with what the portal's fetch callers read
 * (`ok`, `status`, `headers`, `json()`): `ok` follows from `status`, so a test
 * cannot write an `ok: true` 404. A body that stands in for tenant-api still
 * goes through `apiFixture(<definition>, body)` first (#2833).
 *
 * `stubFetch(handler)` installs `handler` as the global fetch with
 * `vi.stubGlobal`, so `vi.unstubAllGlobals()` in the test's afterEach puts
 * the real one back; assigning `globalThis.fetch` directly is not undone by
 * anything. The handler gets the URL as a string whether the caller passed a
 * string, a URL or a Request. It returns the vi.fn, whose `mock.calls` hold
 * the caller's own `[input, init]` per request.
 */
import { vi } from 'vitest';

export function wire(status: number, body: unknown = {}, headers?: HeadersInit): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(headers),
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

export type FetchHandler = (url: string, init?: RequestInit) => Response | Promise<Response>;

export function stubFetch(handler: FetchHandler) {
  const fn = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(handler(input instanceof Request ? input.url : String(input), init)));
  vi.stubGlobal('fetch', fn);
  return fn;
}
