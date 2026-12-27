#!/usr/bin/env bash
# try-local smoke test — verifies the PAYLOAD, not just liveness (ADR D7-3).
#
# Checks, any failure → exit 1 with a reason on stderr:
#   1. Prometheus :9090/api/v1/alerts — POLL until a critical alert is firing
#      (proves the exporter→prometheus→rule-pack fire-chain end to end).
#   2. The API through oauth2-proxy (:8080/api/v1/me) → HTTP 200 as the dev
#      identity, even when the client sends identity headers of its own:
#      oauth2-proxy strips them and tenant-api's dev bypass injects the demo
#      identity on the Unix-socket plane (ADR-305 §2, §3).
#   2c. tenant-api's TCP port (:8083) is probes only (ADR-305 §3): /api/v1/me
#      → 404, any path with an identity header → 400, /health → 200.
#   2d. /api/v1/me with a Host that is not this machine (what a page re-pointed at 127.0.0.1 by DNS
#      rebinding sends) → 401: the dev bypass serves only a loopback Host
#      (ADR-303 layer 5).
#   2e. Nothing else on a loopback port acts for a rebinding page (#4843):
#      Grafana redirects a Host that is not localhost (301) and its anonymous
#      user cannot create a datasource (403 — one could forward any request
#      with a Host of its choosing); Prometheus has no lifecycle API
#      (POST /-/reload → 403).
#   3. The API through oauth2-proxy: /api/v1/tenants — RBAC-filtered list == 2 tenants
#      (db-demo + cache-demo). NOTE: the literal C7 AC said /me
#      accessible_tenants==2, but the demo group's rule is tenants:["*"] (it
#      must be a platform admin — tests/ops/test_trylocal_rbac_bypass_groups.py),
#      so /me reports accessible_tenants==["*"]. The "2 tenants" the portal
#      shows come from /api/v1/tenants, so that is what we assert. See README.
#   3b. tenant-api :8083/metrics — tenant_api_policy_available 1: the
#      generator container answers tenant-api's status read (#2903), so the
#      two run as one uid and share the socket; without it every write the
#      portal makes answers 503.
#   4. The portal through oauth2-proxy (:8080/) — HTTP 200, and it is the
#      portal answering: its tool list loads too.
#   5. A save of one tenant from check 3 → 200, then its original bytes back.
#      Checks 1-4 pass while every save is refused, and saving is what the
#      demo is for. The host's own user can read the commits it made.
#   5b. The same tenant put into maintenance → Prometheus sees the exporter's
#      user_state_filter{filter="maintenance"}; ended → the series is gone and
#      the file is the original again. Refused when the seed's _defaults.yaml
#      declares no maintenance state filter.
#   6. Would-fire preview through oauth2-proxy and tenant-api (ADR-305 §5:
#      the recipe-preview container has no port, only a socket shared with
#      tenant-api): two POST /api/v1/tenants/<id>/recipe-preview for one
#      threshold recipe on the same tenant — a value above the
#      threshold must come back `firing`, one below it `inactive`. That
#      covers a container that never started (#2873's missing modules fail
#      app.py at import: tenant-api answers 503 PREVIEW_UNAVAILABLE), a
#      missing promtool (no states), and a compiler that returns an `error`
#      verdict. Two verdicts, not one, so a service that answers `firing` to
#      everything cannot pass.
#
# Requires: curl, git, jq. Honors port overrides from a sibling .env.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "${SCRIPT_DIR}/.env" ]; then
  # Compose lets the caller's environment win over .env; so does this, or the
  # checks would probe a port Compose did not publish.
  caller_env="$(export -p)"
  set -a
  # shellcheck disable=SC1091
  . "${SCRIPT_DIR}/.env"
  set +a
  eval "$caller_env"
fi

HOST="${SMOKE_HOST:-localhost}"
PROM_PORT="${EXPOSE_PROM_PORT:-9090}"
API_PORT="${EXPOSE_API_PORT:-8080}"
PROBE_PORT="${EXPOSE_API_PROBE_PORT:-8083}"
GRAFANA_PORT="${EXPOSE_GRAFANA_PORT:-3000}"
# Headroom: the mariadb pack's recording rules run at interval:15s, then the
# alert waits its `for` (2m, the floor of a threshold alert) — plus scrape/eval
# slack and slow CI runners.
ALERT_TIMEOUT="${SMOKE_ALERT_TIMEOUT:-300}"

fail() { echo "SMOKE FAIL: $*" >&2; exit 1; }

command -v jq >/dev/null 2>&1 || fail "jq not found (required); install jq and retry"

# 1. Poll for a firing critical alert. The headline rule waits its `for` on top
#    of a recording-rule interval, so allow generous slack (default 300s).
echo "[smoke] polling for a firing critical alert (<=${ALERT_TIMEOUT}s)..."
deadline=$(( $(date +%s) + ALERT_TIMEOUT ))
while :; do
  body="$(curl -sf "http://${HOST}:${PROM_PORT}/api/v1/alerts" 2>/dev/null || true)"
  if [ -n "$body" ]; then
    n="$(printf '%s' "$body" | jq '[.data.alerts[] | select(.labels.severity=="critical" and .state=="firing")] | length' 2>/dev/null || echo 0)"
    if [ "${n:-0}" -ge 1 ]; then
      echo "[smoke] OK: ${n} critical alert(s) firing"
      break
    fi
  fi
  if [ "$(date +%s)" -ge "$deadline" ]; then
    fail "no critical alert firing within ${ALERT_TIMEOUT}s (exporter→prometheus→rule chain)"
  fi
  sleep 3
done

# 2. /api/v1/me through oauth2-proxy → 200, as the dev identity. The request
#    claims another identity: oauth2-proxy must strip the client's copy of
#    every header it injects, so tenant-api still sees no identity and its dev
#    bypass supplies dev@local. Seeing the forged email here would mean a
#    client can choose who it is.
me="$(curl -sf -H 'X-Forwarded-Email: forged@example.com' -H 'X-Forwarded-Groups: forged-admins' \
  "http://${HOST}:${API_PORT}/api/v1/me")" || fail "/api/v1/me through oauth2-proxy did not answer 2xx"
email="$(printf '%s' "$me" | jq -r '.email // empty')"
[ "$email" = "dev@local" ] || fail "/api/v1/me answered as '${email}' (want dev@local: oauth2-proxy must strip client identity headers)"
echo "[smoke] OK: /api/v1/me 200 via oauth2-proxy as dev@local (client identity headers stripped)"

# 2b. Browser path: /api/v1/me with NO identity headers. This is exactly what
#     the portal's page sends; the dev-bypass MUST inject an identity or the
#     Tenant Manager renders blank.
code="$(curl -s -o /dev/null -w '%{http_code}' "http://${HOST}:${API_PORT}/api/v1/me")"
[ "$code" = "200" ] || fail "/api/v1/me (no headers) returned HTTP ${code} (want 200 — dev-bypass must inject identity for the browser path)"
echo "[smoke] OK: browser path /api/v1/me (dev-bypass injected) 200"

# 2c. tenant-api's own TCP port serves probes only (ADR-305 §3).
code="$(curl -s -o /dev/null -w '%{http_code}' "http://${HOST}:${PROBE_PORT}/api/v1/me")"
[ "$code" = "404" ] || fail "tenant-api TCP :${PROBE_PORT}/api/v1/me returned HTTP ${code} (want 404: the API is only behind oauth2-proxy)"
code="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-Forwarded-Email: dev@local' "http://${HOST}:${PROBE_PORT}/health")"
[ "$code" = "400" ] || fail "tenant-api TCP :${PROBE_PORT}/health with an identity header returned HTTP ${code} (want 400)"
code="$(curl -s -o /dev/null -w '%{http_code}' "http://${HOST}:${PROBE_PORT}/health")"
[ "$code" = "200" ] || fail "tenant-api TCP :${PROBE_PORT}/health returned HTTP ${code} (want 200)"
echo "[smoke] OK: tenant-api TCP port is probes only (API 404, identity header 400)"

# 2d. DNS rebinding: a page on the attacker's name, re-pointed at
#      127.0.0.1, is same-origin with the API, and the bypass needs no
#      cookie. Its requests carry the attacker's name as Host; the bypass
#      must not give them the dev identity (ADR-303 layer 5).
code="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: rebind.invalid' "http://${HOST}:${API_PORT}/api/v1/me")"
[ "$code" = "401" ] || fail ":${API_PORT}/api/v1/me with Host rebind.invalid returned HTTP ${code} (want 401: the dev bypass serves only a loopback Host)"
echo "[smoke] OK: a non-loopback Host gets no dev identity, 401 (DNS rebinding)"

# 2e. The other loopback services cannot be made to act for such a page.
code="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: rebind.invalid' "http://${HOST}:${GRAFANA_PORT}/")"
[ "$code" = "301" ] || fail "grafana :${GRAFANA_PORT}/ with Host rebind.invalid returned HTTP ${code} (want 301: GF_SERVER_ENFORCE_DOMAIN redirects any Host but localhost)"
# Host named, so the check holds when SMOKE_HOST is 127.0.0.1 (enforce_domain
# would answer that with a redirect, not with the role's verdict).
code="$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Host: localhost:${GRAFANA_PORT}" -H 'Content-Type: application/json' \
  --data '{"name":"smoke","type":"graphite","access":"proxy","url":"http://smoke.invalid"}' \
  "http://${HOST}:${GRAFANA_PORT}/api/datasources")"
[ "$code" = "403" ] || fail "anonymous POST grafana :${GRAFANA_PORT}/api/datasources returned HTTP ${code} (want 403: the anonymous role must be Viewer)"
code="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://${HOST}:${PROM_PORT}/-/reload")"
[ "$code" = "403" ] || fail "prometheus POST :${PROM_PORT}/-/reload returned HTTP ${code} (want 403: no --web.enable-lifecycle)"
echo "[smoke] OK: grafana redirects a foreign Host and refuses anonymous writes; prometheus has no lifecycle API"

# 3. /api/v1/tenants → exactly 2 tenants (db-demo, cache-demo).
tenants="$(curl -sf "http://${HOST}:${API_PORT}/api/v1/tenants")"
count="$(printf '%s' "$tenants" | jq 'length')"
[ "$count" = "2" ] || fail "/api/v1/tenants listed '${count}' tenants (want 2: db-demo, cache-demo)"
echo "[smoke] OK: /api/v1/tenants lists 2 tenants"

# 3b. The generator container can judge writes (#2903): tenant-api reads its
#     status at scrape time. Polled — the service warms its cache at start.
GENERATOR_TIMEOUT="${SMOKE_GENERATOR_TIMEOUT:-60}"
ok=""
for _ in $(seq 1 $(( (GENERATOR_TIMEOUT + 1) / 2 ))); do
  # Captured first, no pipe: `curl | grep -q` under pipefail reads the
  # writer's SIGPIPE (grep stops at the match) as a failure.
  metrics="$(curl -sf "http://${HOST}:${PROBE_PORT}/metrics" || true)"
  if grep -qx 'tenant_api_policy_available 1' <<<"$metrics"; then
    ok=1
    break
  fi
  sleep 2
done
[ -n "$ok" ] || fail "tenant_api_policy_available is not 1 after ${GENERATOR_TIMEOUT}s: tenant-api cannot have writes judged by the generator container (check \`docker compose logs generator\`)"
echo "[smoke] OK: the generator container can judge writes"

# 4. portal UI → 200. The registry is a file only the portal image has, so a
#    200 page from something else on "/" does not pass.
for path in / /assets/dist/tool-registry.json; do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://${HOST}:${API_PORT}${path}")"
  [ "$code" = "200" ] || fail "portal ${path} through oauth2-proxy returned HTTP ${code} (want 200)"
done
echo "[smoke] OK: portal 200"

# 5. A save, then 6. recipe preview: two real verdicts through tenant-api and
#    the compiler.
# http_split <curl args…> → sets $code and $body. Runs in THIS shell
# (not a $(...) subshell) so a fail() after it exits the script, not a subshell.
http_split() {
  local resp
  resp="$(curl -s -w '\n%{http_code}' "$@" || true)"
  code="${resp##*$'\n'}"
  body="${resp%$'\n'*}"
}
# The tenant comes from check 3's list, so this stays tenant-agnostic.
tenant="$(printf '%s' "$tenants" | jq -r '.[0].id // empty')"
[ -n "$tenant" ] || fail "no tenant id in /api/v1/tenants to preview against"
# A save lands: one through the whole write path, then the original bytes back,
# so the demo's files end as they were (its config repo gains two commits).
tenant_url="http://${HOST}:${API_PORT}/api/v1/tenants/${tenant}"
read_tenant() { curl -sf "$tenant_url" || fail "GET ${tenant_url} failed"; }
save() {  # save <yaml>
  local doc
  doc="$(read_tenant)"
  http_split -X PUT -H 'Content-Type: application/yaml' \
    -H "X-DA-Base-Hash: $(jq -r '.source_hash' <<<"$doc")" --data-binary "$1" "$tenant_url"
}
doc="$(read_tenant)"
# jq -j and the trailing x: $(...) would drop the file's last newline.
original="$(jq -j '.raw_yaml // ""' <<<"$doc"; printf x)"
original="${original%x}"
[ -n "$original" ] || fail "tenant ${tenant} came back without its YAML"
save "${original}# smoke"$'\n'
[ "$code" = "200" ] || fail "saving tenant ${tenant} returned HTTP ${code} (want 200; body: ${body})"
save "$original"
[ "$code" = "200" ] || fail "putting tenant ${tenant}'s own bytes back returned HTTP ${code} (body: ${body}); its file still ends in '# smoke': git checkout try-local/seed/conf.d"
git -C "${SCRIPT_DIR}/seed/conf.d" log -1 --oneline >/dev/null || fail "git on the host cannot read the commits of a save (README, step 2)"
echo "[smoke] OK: saving a tenant commits it"

# 5b. Maintenance on, seen by Prometheus, off again, the file as it was.
MODE_TIMEOUT="${SMOKE_MODE_TIMEOUT:-120}"
maintenance() {  # maintenance <ModeOp json>
  http_split -X POST -H 'Content-Type: application/json' \
    --data "$(jq -cn --arg t "$tenant" --argjson m "$1" '{operations: [{tenant_id: $t, maintenance: $m}]}')" \
    "http://${HOST}:${API_PORT}/api/v1/tenants/batch"
  [ "$code" = "200" ] || fail "maintenance $(jq -r .action <<<"$1") on tenant ${tenant} returned HTTP ${code} (want 200; body: ${body})"
}
await_maintenance_series() {  # await_maintenance_series <count>
  local n="" deadline=$(( $(date +%s) + MODE_TIMEOUT ))
  while :; do
    n="$(curl -sfG "http://${HOST}:${PROM_PORT}/api/v1/query" \
      --data-urlencode "query=user_state_filter{filter=\"maintenance\",tenant=\"${tenant}\"}" \
      | jq '.data.result | length' || true)"
    [ "$n" = "$1" ] && return 0
    [ "$(date +%s)" -lt "$deadline" ] || return 1
    sleep 2
  done
}
expires="$(jq -rn 'now + 3600 | todate')"
maintenance "$(jq -cn --arg e "$expires" '{action: "start", expires: $e, reason: "smoke"}')"
seen=""
await_maintenance_series 1 && seen=1
# Ended before the verdict, so a failure does not leave the demo in maintenance.
maintenance '{"action": "end"}'
[ -n "$seen" ] || fail "tenant ${tenant} was put into maintenance, but Prometheus has no user_state_filter{filter=\"maintenance\"} for it after ${MODE_TIMEOUT}s (threshold-exporter)"
await_maintenance_series 0 || fail "tenant ${tenant}'s maintenance was ended, but Prometheus still has its user_state_filter after ${MODE_TIMEOUT}s"
# The edit keeps the content, not the author's runs of spaces (before a
# comment): compare without them, then put the original bytes back.
after="$(jq -j '.raw_yaml // ""' <<<"$(read_tenant)"; printf x)"
after="${after%x}"
[ "$(tr -s ' ' <<<"$after")" = "$(tr -s ' ' <<<"$original")" ] || fail "tenant ${tenant}'s file is not the original after its maintenance ended: git checkout try-local/seed/conf.d"
if [ "$after" != "$original" ]; then
  save "$original"
  [ "$code" = "200" ] || fail "putting tenant ${tenant}'s own bytes back returned HTTP ${code} (body: ${body}): git checkout try-local/seed/conf.d"
fi
echo "[smoke] OK: maintenance starts, reaches Prometheus and ends"

for pair in 1500:firing 1:inactive; do
  value="${pair%%:*}"
  want="${pair#*:}"
  req="$(jq -cn --argjson v "$value" '{
    recipe: {recipe: "threshold", metric: "smoke_queue_depth", op: ">",
             window: "5m", for: "1m", threshold: "1000:warning", name: "smoke"},
    scenario: {value: $v}}')"
  http_split -X POST -H 'Content-Type: application/json' --data "$req" \
    "http://${HOST}:${API_PORT}/api/v1/tenants/${tenant}/recipe-preview"
  [ "$code" = "200" ] || fail "POST /api/v1/tenants/${tenant}/recipe-preview (value ${value}) returned HTTP ${code} (want 200; body: ${body})"
  state="$(printf '%s' "$body" | jq -r '.states[0].state // "none"' 2>/dev/null || echo unparsable)"
  [ "$state" = "$want" ] || fail "recipe preview (value ${value}, threshold 1000) gave '${state}' (want ${want}; body: ${body})"
done
echo "[smoke] OK: recipe preview verdicts firing / inactive"

echo "[smoke] ALL CHECKS PASSED"
