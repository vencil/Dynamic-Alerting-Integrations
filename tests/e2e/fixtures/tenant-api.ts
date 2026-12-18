/**
 * tenant-api stand-in for E2E specs that drive tenant-manager.
 *
 * `mockTenantApi(page, {...})` routes the read endpoints tenant-manager calls
 * on mount (search, /me, /views, /groups) and holds every answer to the
 * generated OpenAPI spec through the Vitest suite's `apiFixture`
 * (tools/portal/tests/helpers/api-fixture.ts): one validator for both
 * suites, so a body tenant-api cannot send fails here, at the mock, instead
 * of passing a test against a shape the product never sees (#2833).
 * A 2xx answer is checked against the endpoint's response definition, any
 * other status against ErrorResponse. `raw()` skips the check for the one
 * thing it exists to refuse: a body that is deliberately not tenant-api's.
 *
 * ⚠️ The validator imports ajv from tools/portal/node_modules (Node resolves
 * it from the helper's own directory): the portal deps must be installed,
 * which every runner of these specs already needs for `make portal-build`.
 *
 * An endpoint left out of the options is not routed: its request reaches the
 * static server (404), which tenant-manager reads as "no tenant-api" for that
 * endpoint. Write endpoints (PUT / DELETE) stay with the spec that tests
 * them: route them with `page.route` + `fulfillApi` after this call
 * (Playwright runs the route registered last first).
 */
import type { Page, Request, Route } from '@playwright/test';
import { loadPortalTool } from './portal-tool-smoke';
import { apiFixture } from '../../../tools/portal/tests/helpers/api-fixture';

/** One answer: status (default 200), JSON body, extra headers. */
export interface Reply {
  status?: number;
  body: unknown;
  headers?: Record<string, string>;
  /** Set by raw(): the body is not validated. */
  unchecked?: true;
}

/** Called once per request; `call` counts from 1 per endpoint. */
export type Handler = (request: Request, call: number) => Reply | Promise<Reply>;

/** A body answered with 200, a Reply, or a Handler. */
export type Endpoint = unknown | Reply | Handler;

export interface TenantApiOptions {
  /** GET /api/v1/tenants/search — a TenantSummary list is wrapped as one page. */
  tenants?: Record<string, unknown>[] | Reply | Handler;
  /** GET /api/v1/me */
  me?: Endpoint;
  /** GET /api/v1/views */
  views?: Endpoint;
  /** GET /api/v1/groups */
  groups?: Endpoint;
}

type Name = keyof TenantApiOptions;

const ROUTES: Record<Name, { glob: string; definition: string }> = {
  tenants: { glob: '**/api/v1/tenants/search**', definition: 'SearchResponse' },
  me: { glob: '**/api/v1/me', definition: 'MeResponse' },
  views: { glob: '**/api/v1/views', definition: 'ViewResponse[]' },
  groups: { glob: '**/api/v1/groups', definition: 'GroupResponse[]' },
};

/** An answer whose body is deliberately not a tenant-api body (not validated). */
export function raw(status: number, body: unknown, headers?: Record<string, string>): Reply {
  return { status, body, headers, unchecked: true };
}

/** A non-2xx answer; its body must be a valid ErrorResponse for `code`. */
export function errorReply(status: number, code: string, error = code, headers?: Record<string, string>): Reply {
  return { status, body: { error, code }, headers };
}

/** A TenantSummary with the fields tenant-manager renders; override any. */
export function tenantSummary(id: string, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id,
    environment: 'production',
    tier: 'tier-1',
    domain: 'analytics',
    expected_exporters: ['mariadb'],
    owner: 'team',
    tags: [],
    groups: [],
    ...overrides,
  };
}

/** `n` tenants named `<prefix>-000` … with `overrides` applied to each. */
export function tenantSummaries(prefix: string, n: number, overrides: Record<string, unknown> = {}) {
  return Array.from({ length: n }, (_, i) => tenantSummary(`${prefix}-${String(i).padStart(3, '0')}`, overrides));
}

/** One full page of search results: every match returned. */
export function searchPage(items: Record<string, unknown>[], extra: Record<string, unknown> = {}) {
  return { items, total_matched: items.length, page_size: 500, next_offset: null, ...extra };
}

/** A caller that may write (read + write on every tenant). */
export const WRITER_ME = {
  email: 'writer@example.com',
  user: 'writer',
  groups: ['platform-admins'],
  accessible_tenants: ['*'],
  accessible_environments: ['*'],
  accessible_domains: ['*'],
  permissions: { 'platform-admins': ['read', 'write'] },
};

function isReply(v: unknown): v is Reply {
  return typeof v === 'object' && v !== null && !Array.isArray(v) && 'body' in v
    && Object.keys(v).every((k) => ['status', 'body', 'headers', 'unchecked'].includes(k));
}

function toReply(name: Name, answer: unknown): Reply {
  if (isReply(answer)) return answer;
  if (name === 'tenants' && Array.isArray(answer)) return { body: searchPage(answer) };
  return { body: answer };
}

/**
 * Fulfils `route` with `reply`, validated first: a 2xx body against
 * `definition` (a swagger definition name, `[]` for an array), any other
 * status against ErrorResponse; a raw() reply is not checked. `definition`
 * is null where the spec names none for the 2xx answer (PUT / DELETE
 * /api/v1/views/{id} answer a bare string map). For the write endpoints a
 * spec routes itself.
 */
export async function fulfillApi(route: Route, definition: string | null, reply: Reply): Promise<void> {
  const status = reply.status ?? 200;
  const ok = status >= 200 && status < 300;
  if (!reply.unchecked && !(ok && definition === null)) {
    apiFixture(ok ? definition! : 'ErrorResponse', reply.body);
  }
  await route.fulfill({
    status,
    contentType: 'application/json',
    headers: reply.headers,
    body: JSON.stringify(reply.body),
  });
}

/** What the mock saw, per endpoint. */
export interface TenantApiCalls {
  /** Request URLs, oldest first. */
  urls(name: Name): URL[];
}

export async function mockTenantApi(page: Page, options: TenantApiOptions): Promise<TenantApiCalls> {
  const seen: Record<Name, URL[]> = { tenants: [], me: [], views: [], groups: [] };
  for (const name of Object.keys(options) as Name[]) {
    const answer = options[name];
    if (answer === undefined) continue;
    const { glob, definition } = ROUTES[name];
    await page.route(glob, async (route) => {
      const request = route.request();
      if (request.method() !== 'GET') return route.fallback();
      seen[name].push(new URL(request.url()));
      const reply = typeof answer === 'function'
        ? toReply(name, await (answer as Handler)(request, seen[name].length))
        : toReply(name, answer);
      await fulfillApi(route, definition, reply);
    });
  }
  return { urls: (name) => [...seen[name]] };
}

/**
 * Opens tenant-manager (the one loader every spec uses) and waits until it
 * has left its loading screen: the page heading is on screen.
 * `query` is appended to the loader URL as is (e.g. `q=prod&env=staging`).
 */
export async function loadTenantManager(page: Page, query = ''): Promise<void> {
  await loadPortalTool(page, 'tenant-manager', query);
  await page.getByRole('main').waitFor();
}
