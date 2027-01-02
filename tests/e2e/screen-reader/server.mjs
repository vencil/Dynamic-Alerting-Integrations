// The portal plus a made-up tenant-api, for listening to it with a screen
// reader (#4898): screen-reader.spec.ts drives it in CI, and a person opens
// the same address for the acceptance steps in
// docs/internal/screen-reader-acceptance.md. Three tenants, kept in memory.
//
//   node tests/e2e/screen-reader/server.mjs     (after `make portal-build`)
//
// What to type to get an answer that is otherwise hard to reach:
//   search "error"                 HTTP 500
//   search "busy"                  HTTP 429 the first time, then every tenant
//   token description "refuse"     HTTP 403
// Loading a page (GET /api/v1/me) starts over: one token, not yet busy.
// The spec checks the tenant, search and token bodies against the OpenAPI
// definitions; the empty groups and views, and DELETE, it does not.
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../docs');
const PORT = Number(process.env.PORT ?? 8080);
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css',
  '.json': 'application/json', '.svg': 'image/svg+xml',
};
const DAY = 86_400_000;

const tenant = (id, environment, domain, owner) => ({
  id, environment, tier: 'tier-1', domain, owner, expected_exporters: ['mariadb'], tags: [], groups: [],
  config_derived: { maintenance_active: false, silent_targets: [] },
});
const TENANTS = [
  tenant('alpha', 'production', 'finance', 'alice'),
  tenant('beta', 'staging', 'ops', 'bob'),
  tenant('gamma', 'staging', 'ops', 'carol'),
];
const ME = {
  email: 'writer@example.com', user: 'writer', groups: ['platform-admins'],
  accessible_tenants: ['*'], accessible_environments: ['*'], accessible_domains: ['*'],
  permissions: { 'platform-admins': ['read', 'write'] },
};
const at = (ms) => `${new Date(Date.now() + ms).toISOString().slice(0, 19)}Z`;
const token = (n, tenantId, description) => ({
  token_id: `tok-${n}`, tenant_id: tenantId, issued_by: 'alice@example.com', description,
  issued_at: at(-DAY), expires_at: at(5 * DAY),
});
const page = (items) => ({ items, total_matched: items.length, page_size: 500, next_offset: null });
const error = (status, code, message, headers) => ({ status, body: { error: message, code }, headers });

let tokens = [];
let issued = 1;
let wasBusy = false;
function reset() {
  tokens = [token(1, 'alpha', 'grafana pull')];
  issued = 1;
  wasBusy = false;
}
reset();

function search(q) {
  if (q === 'error') return error(500, 'INTERNAL_ERROR', 'internal error');
  if (q !== 'busy') return { body: page(TENANTS.filter((t) => t.id.includes(q))) };
  if (wasBusy) return { body: page(TENANTS) };
  wasBusy = true;
  return error(429, 'RATE_LIMITED', 'rate limit exceeded', { 'Retry-After': '4' });
}

function issue({ tenant_id: tenantId, description = '' }) {
  if (description === 'refuse') return error(403, 'FORBIDDEN', `admin permission required on tenant ${tenantId}`);
  issued += 1;
  const record = token(issued, tenantId, description);
  tokens.push(record);
  return { status: 201, body: { token: 'made-up.token.value', record } };
}

function revoke(id) {
  tokens = tokens.filter((t) => t.token_id !== id);
  return { body: { status: 'revocation_initiated', token_id: id, detail: 'made-up' } };
}

const batch = ({ operations = [] }) => ({
  body: {
    status: 'completed', summary: `${operations.length} succeeded`,
    results: operations.map((o) => ({ tenant_id: o.tenant_id, status: 'ok' })),
  },
});

/** The answer to an API request, or undefined for an endpoint left out (404). */
function api(method, url, body) {
  const route = `${method} ${url.pathname.replace('/api/v1/', '')}`;
  switch (route) {
    case 'GET me': reset(); return { body: ME };
    case 'GET groups': case 'GET views': return { body: [] };
    case 'GET tenants/search': return search(url.searchParams.get('q') ?? '');
    case 'POST tenants/batch': return batch(body);
    case 'GET federation/tokens': return { body: tokens };
    case 'GET federation/tokens/history': return { body: { entries: [], best_effort: true } };
    case 'POST federation/tokens': return issue(body);
    default:
      return route.startsWith('DELETE federation/tokens/') ? revoke(route.split('/').pop()) : undefined;
  }
}

async function file(pathname) {
  let name = path.join(ROOT, decodeURIComponent(pathname));
  if (name !== ROOT && !name.startsWith(ROOT + path.sep)) throw new Error('outside docs/');
  if ((await stat(name)).isDirectory()) name = path.join(name, 'index.html');
  return { type: TYPES[path.extname(name)] ?? 'application/octet-stream', bytes: await readFile(name) };
}

createServer(async (request, response) => {
  try {
    const url = new URL(request.url, 'http://localhost');
    if (!url.pathname.startsWith('/api/')) {
      const { type, bytes } = await file(url.pathname);
      response.writeHead(200, { 'Content-Type': type }).end(bytes);
      return;
    }
    let text = '';
    for await (const chunk of request) text += chunk;
    const answer = api(request.method, url, text ? JSON.parse(text) : {});
    if (!answer) throw new Error('no such endpoint');
    response.writeHead(answer.status ?? 200, { 'Content-Type': 'application/json', ...answer.headers })
      .end(JSON.stringify(answer.body));
  } catch {
    response.writeHead(404, { 'Content-Type': 'text/plain' }).end('not found');
  }
}).listen(PORT, '127.0.0.1', () => console.log(`http://localhost:${PORT}/interactive/`));
