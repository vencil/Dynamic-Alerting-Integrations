"""Victorialogs-mode gateway E2E — tenant log-query isolation (ADR-405 #609 PR-5).

The epic finale's isolation proof. Each scenario walks a real request through the
federation-gateway running in `victorialogs` mode (rendered from the shipped Helm
chart) to a mock log store that echoes the AccountID/ProjectID headers the gateway
injected. See mock_logstore.py + README §victorialogs fidelity boundary.

Scope is GATEWAY-FOCUSED, by deliberate choice (flagged to PM): the existing harness
is metrics-plane only (prom-label-proxy + Prometheus), and the cross-tenant isolation
PRIMITIVE is VictoriaLogs-native — an upstream OSS guarantee, not our code. What OUR
code (the gateway) owns is the AUTHORIZATION plane: inject the JWT-verified AccountID,
overwrite any client-spoofed value, fail-closed on a missing/malformed claim, enforce
the logs audience, default-deny the endpoint surface. These scenarios assert exactly
that — the mock upstream makes "what AccountID reached the store" observable, so a
gateway regression that forwards a spoofed or zero AccountID goes red.

Core assertion (VL2/VL3): a tenant's request reaches the store carrying ONLY its own
JWT-verified AccountID — never another tenant's, never a client-supplied spoof, never
the platform-default 0. That is the gateway half of the cross-tenant isolation joint
property; the VictoriaLogs partition half is its own (real-store, full-stack) follow-up.

Fixtures live in THIS module (not a sibling conftest.py): the shared harness dir
already has the metrics conftest.py, and a second conftest.py cannot coexist there.
The victorialogs stack runs on its own port (E2E_VL_GATEWAY_PORT, default 18081,
distinct from the metrics gateway's 18080) with its own readiness probe.
"""
import http.client
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import requests
import yaml

from helpers import RENDERED, load_signing, sign_logs_token, sign_token, write_revoked

# 127.0.0.1, not localhost: the compose stack publishes on IPv4; localhost can
# resolve to ::1 first and miss the binding (same reason as conftest.py).
VL_GATEWAY_URL = "http://127.0.0.1:" + os.environ.get("E2E_VL_GATEWAY_PORT", "18081")

# Two synthetic tenants for the isolation scenarios. AccountIDs are in the
# registry's reserved-floor range (>=1000, account.FirstTenantAccountID). The
# tenant ids are synthetic (tenant-agnostic — never a real customer id).
TENANT_A = ("tenant-log-a", 1000)
TENANT_B = ("tenant-log-b", 1001)


@pytest.fixture(scope="session")
def vl_gateway_url():
    return VL_GATEWAY_URL


@pytest.fixture(scope="session")
def logs_signer():
    """A `logs_signer(tenant, account_id, **kw) -> (token_id, jwt)` callable
    bound to the runner-rendered federation keypair, minting a logs-capability
    token (aud=tenant-federation-logs + numeric account_id claim). `.pem`/`.kid`
    expose the key material for the VL4 metrics-audience scenario."""
    pem, kid = load_signing()

    def _sign(tenant, account_id, **kw):
        return sign_logs_token(tenant, private_key_pem=pem, kid=kid,
                               account_id=account_id, **kw)

    _sign.pem = pem
    _sign.kid = kid
    return _sign


@pytest.fixture(scope="session", autouse=True)
def _vl_stack_ready(logs_signer):
    """End-to-end readiness probe for the victorialogs stack: a verified logs
    token for TENANT_A must walk gateway -> mock-logstore and come back 200 with
    the verified AccountID echoed, before any scenario runs. Fails fast so each
    scenario doesn't burn a timeout."""
    tenant, acct = TENANT_A
    _, token = logs_signer(tenant, acct)
    deadline = time.monotonic() + 120.0
    last = None
    while time.monotonic() < deadline:
        try:
            resp = requests.get(
                VL_GATEWAY_URL + "/select/logsql/query",
                params={"query": "log_type:federation_audit", "limit": "10"},
                headers={"Authorization": "Bearer " + token}, timeout=10)
            if resp.status_code == 200 and resp.json().get("received_account_id") == str(acct):
                return
            last = f"status={resp.status_code} body={resp.text[:200]}"
        except (requests.RequestException, ValueError) as exc:
            last = repr(exc)
        time.sleep(1.0)
    pytest.fail(f"victorialogs gateway stack not ready within 120s (last: {last})")


def _query(url, token, *, path="/select/logsql/query", extra_headers=None,
           method="GET"):
    """One LogsQL query through the victorialogs gateway."""
    hdr = {"Authorization": "Bearer " + token}
    if extra_headers:
        hdr.update(extra_headers)
    return requests.request(
        method, url + path,
        params={"query": "log_type:federation_audit", "limit": "50"},
        headers=hdr, timeout=35)


def _query_wire_duplicate_accountid(url, token, dup_values):
    """Send a query with TRUE WIRE-DUPLICATE AccountID headers — multiple same-key
    headers on the HTTP/1.1 wire — which the requests/urllib3 client cannot express
    (its header store is a case-insensitive single-value dict). Uses raw http.client.
    Probes header-smuggling (#905 隱患一 / Gemini): Envoy merges duplicate request
    headers into one comma-joined value; the gateway's Lua replace() must overwrite the
    WHOLE header with the JWT-verified value, so the store never receives a smuggled id
    nor a merged `a,b`. Returns (status_code, parsed_json_body)."""
    host = url.rsplit(":", 1)[0].replace("http://", "")
    port = int(url.rsplit(":", 1)[1])
    qs = urlencode({"query": "log_type:federation_audit", "limit": "50"})
    conn = http.client.HTTPConnection(host, port, timeout=35)
    try:
        conn.putrequest("GET", "/select/logsql/query?" + qs, skip_accept_encoding=True)
        conn.putheader("Authorization", "Bearer " + token)
        for v in dup_values:               # two same-key AccountID headers on the wire
            conn.putheader("AccountID", v)
        conn.endheaders()
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, (json.loads(raw) if raw else {})
    finally:
        conn.close()


# ── VL1 — happy path ──────────────────────────────────────────────────────────
def test_vl1_happy_path(vl_gateway_url, logs_signer):
    """A logs-capability token (aud=tenant-federation-logs + account_id=1000)
    walks the chain: gateway verifies the JWT, the Lua injects the verified
    AccountID, the store echoes it back and serves that partition's rows."""
    tenant, acct = TENANT_A
    _, token = logs_signer(tenant, acct)
    resp = _query(vl_gateway_url, token)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["received_account_id"] == str(acct), body
    assert body["received_project_id"] == "0", ("ProjectID pinned 0 for (b)", body)
    assert body["rows"], "expected tenant-A's own partition rows"
    assert all(r["account_id"] == str(acct) for r in body["rows"]), body


# ── VL2 — cross-tenant isolation (the headline assertion) ─────────────────────
def test_vl2_cross_tenant_isolation(vl_gateway_url, logs_signer):
    """Tenant A's verified token reaches the store as AccountID=1000 and sees
    ONLY 1000's rows; Tenant B's as 1001 and ONLY 1001's. Neither can be coaxed
    into the other's partition — the AccountID the store receives is always the
    one baked into the verified JWT, so A never sees a tenant-1001 row and B
    never sees a tenant-1000 row. This is the gateway half of the isolation
    joint property (VictoriaLogs-native partitioning is the other half)."""
    ten_a, acct_a = TENANT_A
    ten_b, acct_b = TENANT_B
    _, tok_a = logs_signer(ten_a, acct_a)
    _, tok_b = logs_signer(ten_b, acct_b)

    ra = _query(vl_gateway_url, tok_a).json()
    rb = _query(vl_gateway_url, tok_b).json()

    assert ra["received_account_id"] == str(acct_a)
    assert rb["received_account_id"] == str(acct_b)
    # A sees only A's rows; the other tenant's account_id never appears.
    assert {r["account_id"] for r in ra["rows"]} == {str(acct_a)}, ra
    assert {r["account_id"] for r in rb["rows"]} == {str(acct_b)}, rb
    assert str(acct_b) not in {r["account_id"] for r in ra["rows"]}
    assert str(acct_a) not in {r["account_id"] for r in rb["rows"]}


# ── VL3 — header spoofing / case-variant / smuggling (Gemini fold-in) ─────────
def test_vl3_client_accountid_spoof_overwritten(vl_gateway_url, logs_signer):
    """⛔ The regression guard for the breach this mode is built to prevent.

    Tenant A (verified account_id=1000) sends a CLIENT AccountID/ProjectID header
    claiming to be tenant B (1001), in EVERY case variant an HTTP layer could
    canonicalise differently (AccountID / accountid / ACCOUNTID / aCcOuNtId), one
    per request. The gateway's revoked_check.lua replace() OVERWRITES any client
    copy with the verified value at injection (case-insensitive — Envoy headers
    are case-insensitive), so the store must ALWAYS receive 1000, never the spoofed
    1001. A regression (route-layer header-strip re-introduced, or replace()
    weakened to add()) would surface here as received_account_id=1001 or =0.

    NB on coverage: this case tests the case-variant spoof (one header per request,
    requests-expressible); the platform-0 spoof is VL3b; a true wire-DUPLICATE of the
    same header key (two `AccountID:` headers on the wire, requests cannot express it)
    is exercised by VL3c below via raw http.client (#905 隱患一)."""
    tenant, acct = TENANT_A  # 1000
    spoof = str(TENANT_B[1])  # 1001
    _, token = logs_signer(tenant, acct)

    for hdr_name in ("AccountID", "accountid", "ACCOUNTID", "aCcOuNtId"):
        resp = _query(vl_gateway_url, token,
                      extra_headers={hdr_name: spoof, "ProjectID": "9"})
        assert resp.status_code == 200, (hdr_name, resp.text)
        body = resp.json()
        # The verified value won — the spoof never reached the store.
        assert body["received_account_id"] == str(acct), (
            f"client {hdr_name}={spoof} spoof was NOT overwritten — "
            f"store received {body['received_account_id']!r} (cross-tenant breach)")
        assert body["received_account_id"] != spoof, (hdr_name, body)
        # ProjectID is likewise pinned by the Lua to 0 (capability b), not the
        # client's 9 — a spoofed ProjectID must not select another project either.
        assert body["received_project_id"] == "0", (hdr_name, body)
        # And A still sees only its own rows despite the spoof attempt.
        assert {r["account_id"] for r in body["rows"]} == {str(acct)}, body


def test_vl3b_spoof_does_not_select_platform_partition(vl_gateway_url, logs_signer):
    """A subtler spoof: a tenant tries to reach the PLATFORM-default partition (0,
    where the cross-tenant operational logs live) by sending `AccountID: 0`. The
    verified value (1000) must still win — the store receives 1000, never 0, so the
    tenant cannot read the platform's own `0:0` logs by spoofing the default."""
    tenant, acct = TENANT_A
    _, token = logs_signer(tenant, acct)
    resp = _query(vl_gateway_url, token, extra_headers={"AccountID": "0"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["received_account_id"] == str(acct), (
        f"AccountID:0 spoof reached the store as {body['received_account_id']!r} "
        f"— a tenant could read the platform 0:0 partition (breach)")
    assert body["received_account_id"] != "0", body
    assert "PLATFORM-DEFAULT-PARTITION" not in str(body["rows"]), body


# ── VL3c — TRUE wire-duplicate header smuggling (raw http.client) ──────────────
def test_vl3c_wire_duplicate_accountid_smuggling(vl_gateway_url, logs_signer):
    """Stronger than VL3 (#905 隱患一 / Gemini adversarial): a TRUE wire-duplicate of
    the AccountID header — two `AccountID:` headers on the HTTP/1.1 wire, which the
    requests client cannot express. Tenant A (verified 1000) smuggles two spoofed
    AccountIDs (1001, 1002). Envoy merges duplicate request headers into one comma-
    joined value (`1001,1002`); the gateway's Lua `replace("AccountID", verified)` must
    overwrite the WHOLE header, so the store receives ONLY the verified 1000 — never a
    smuggled id, never a merged `1001,1002`. A regression to `add()` (instead of
    replace) or a header-strip ordering bug would surface here as a non-1000 / comma id."""
    tenant, acct = TENANT_A          # verified 1000
    b1, b2 = str(TENANT_B[1]), "1002"  # two spoofs, neither is the verified value
    _, token = logs_signer(tenant, acct)
    status, body = _query_wire_duplicate_accountid(vl_gateway_url, token, [b1, b2])
    assert status == 200, body
    got = str(body.get("received_account_id"))
    assert got == str(acct), (
        f"wire-duplicate AccountID smuggling was NOT overwritten — store received "
        f"{got!r} (expected verified {acct}); a duplicate/merged header leaked through")
    assert "," not in got, f"merged comma-value {got!r} reached the store (replace() did not fully overwrite)"
    assert {r["account_id"] for r in body["rows"]} == {str(acct)}, body


# ── VL4 — audience enforcement (capability model B) ───────────────────────────
def test_vl4_metrics_token_rejected_at_logs_endpoint(vl_gateway_url, logs_signer):
    """A metrics-pull token (aud=tenant-federation, NO account_id claim) presented
    to the log store endpoint is rejected by jwt_authn for the audience mismatch
    BEFORE the Lua runs — the audience-bound capability model (B). It must never
    reach the store as any AccountID. (A correctly-signed token, just the wrong
    audience — so this isolates the audience check, not a signature failure.)

    Envoy jwt_authn answers an audience mismatch with 403 "Audiences in Jwt are
    not allowed" (distinct from the 401 it returns for a missing/forged token —
    cf the metrics-plane S3). Asserting the body, not just the code, pins that
    this is the AUDIENCE rejection at jwt_authn and not the Lua's later
    account_id fail-closed 403 (which carries a different body) — so a regression
    that accidentally accepts the wrong audience and 403s only at the Lua would
    still be caught here."""
    _, metrics_token = sign_token(
        TENANT_A[0], private_key_pem=logs_signer.pem, kid=logs_signer.kid,
        aud="tenant-federation")  # the metrics plane audience
    resp = _query(vl_gateway_url, metrics_token)
    assert resp.status_code == 403, (resp.status_code, resp.text[:200])
    assert "Audiences in Jwt are not allowed" in resp.text, (
        f"expected jwt_authn audience rejection, got body: {resp.text[:200]}")


# ── VL5 — fail-closed on missing / malformed account_id claim ─────────────────
@pytest.mark.parametrize("bad_account_id, label", [
    (None, "null claim"),
    ("", "empty string"),
    (999, "reserved band (<1000)"),
    (0, "platform-default partition 0"),
    ("12.5", "non-integer"),
    ("not-a-number", "non-numeric"),
    (4294967296, "uint32 overflow (>2^32-1)"),
])
def test_vl5_failclosed_invalid_account_claim(vl_gateway_url, logs_signer,
                                              bad_account_id, label):
    """⛔ The Null-Claim Trap fail-closed defence. A logs-AUDIENCE token (so it
    passes jwt_authn) whose account_id claim is missing / empty / reserved / 0 /
    non-integer / overflow must be 403'd by the Lua BEFORE injection — it must
    NEVER reach the store (where a missing AccountID would default to partition 0
    = the platform's logs = cross-tenant breach). Asserting 403, not just
    non-200, pins the deliberate verdict."""
    # aud is the logs audience (passes jwt_authn); only the account_id claim is bad.
    _, token = logs_signer(TENANT_A[0], bad_account_id)
    resp = _query(vl_gateway_url, token)
    assert resp.status_code == 403, (
        f"{label}: expected 403 (fail-closed before injection), got "
        f"{resp.status_code}: {resp.text[:200]}")


def test_vl5b_valid_claim_still_reaches_store(vl_gateway_url, logs_signer):
    """Control for VL5: the lowest VALID account_id (1000, the reserved floor) is
    accepted and injected — so VL5's 403s are the malformed-claim rejection, not
    a blanket deny that would also break legitimate tenants."""
    _, token = logs_signer(TENANT_A[0], 1000)
    resp = _query(vl_gateway_url, token)
    assert resp.status_code == 200, resp.text
    assert resp.json()["received_account_id"] == "1000"


# ── VL6 — endpoint allowlist (default-deny) ───────────────────────────────────
def test_vl6_default_deny_endpoint_allowlist(vl_gateway_url, logs_signer):
    """Default-deny: the live `/tail` long-connection, the `/insert/*` write path,
    a cross-tenant `/select/logsql/tenant_ids` enumeration, and any unknown path
    are 403'd by the catch-all — only the LogsQL query/metadata allowlist is
    forwarded. A valid token does not buy access to a non-allowlisted endpoint."""
    _, token = logs_signer(*TENANT_A)
    hdr = {"Authorization": "Bearer " + token}

    denied = [
        ("/select/logsql/tail", "GET"),           # live long-conn (bypasses duration cap)
        ("/insert/jsonline", "POST"),             # write path
        ("/select/logsql/tenant_ids", "GET"),     # cross-tenant enumeration
        ("/admin/storage", "GET"),                # unknown / admin
        ("/select/logsql/query/extra", "GET"),    # sub-path of an allowed endpoint
    ]
    for path, method in denied:
        resp = requests.request(method, vl_gateway_url + path, headers=hdr,
                                data=b"" if method == "POST" else None, timeout=35)
        assert resp.status_code == 403, (
            f"{path} must be default-denied (403), got {resp.status_code}")

    # An allowlisted metadata endpoint is reachable (200) — proving the allowlist
    # is positive, not a blanket deny.
    allowed = requests.get(vl_gateway_url + "/select/logsql/field_names",
                           headers=hdr, timeout=35)
    assert allowed.status_code == 200, (allowed.status_code, allowed.text[:200])
    assert allowed.json()["received_account_id"] == str(TENANT_A[1])


# ── VL7–VL9 — the store's vmauth (#1295) ──────────────────────────────────────
# vmauth runs in enforce mode with the chart's own config (render_vmauth.py), so
# every scenario above already depends on the gateway authenticating: without
# its credential vmauth answers 401 and VL1's readiness probe never passes.
# These make that explicit and cover the other registered consumers, which are
# not in this stack — the driver presents each one's credential directly.
VL_VMAUTH_URL = "http://127.0.0.1:" + os.environ.get("E2E_VL_VMAUTH_PORT", "18428")
_CONSUMERS_FILE = os.path.join(os.path.dirname(__file__), "rendered", "victorialogs", "consumers.json")
# One write path and one read path; each consumer's grant must admit exactly one.
_PROBE_PATHS = {"/insert/jsonline": "POST", "/select/logsql/query": "GET"}


def _consumers():
    with open(_CONSUMERS_FILE, encoding="utf-8") as fh:
        return json.load(fh)


def _store(path, *, auth=None, method="GET"):
    return requests.request(method, VL_VMAUTH_URL + path, auth=auth,
                            params={"query": "*"}, data=b"{}" if method == "POST" else None,
                            timeout=10)


def _reached_store(resp):
    """True when the mock answered — it always replies 200 with this key, so any
    other answer came from vmauth."""
    try:
        return resp.status_code == 200 and "received_account_id" in resp.json()
    except ValueError:
        return False


def test_vl7_gateway_reaches_the_store_as_its_registered_consumer(vl_gateway_url, logs_signer):
    tenant, acct = TENANT_A
    _, token = logs_signer(tenant, acct)
    resp = _query(vl_gateway_url, token)
    assert _reached_store(resp), (
        f"the gateway's query did not get past vmauth (enforce): {resp.status_code} {resp.text[:200]}")


@pytest.mark.parametrize("name", sorted(_consumers()) if os.path.exists(_CONSUMERS_FILE) else [])
def test_vl8_each_consumer_reaches_only_its_granted_paths(name):
    c = _consumers()[name]
    granted = {p for p in _PROBE_PATHS if any(re.fullmatch(g, p) for g in c["paths"])}
    assert len(granted) == 1, f"{name}: grant {c['paths']} admits {granted}; expected exactly one probe path"
    for path, method in _PROBE_PATHS.items():
        resp = _store(path, auth=(name, c["password"]), method=method)
        if path in granted:
            assert _reached_store(resp), f"{name} {method} {path}: {resp.status_code} {resp.text[:200]}"
        else:
            assert not _reached_store(resp) and resp.status_code >= 400, (
                f"{name} reached {path} outside its grant {c['paths']}: {resp.status_code}")


def test_vl8b_consumers_file_was_rendered():
    """VL8 parametrizes over the rendered registry; an absent file would make it
    collect zero cases and pass silently."""
    assert os.path.exists(_CONSUMERS_FILE), f"{_CONSUMERS_FILE} missing — run via federation_e2e_run.sh"
    assert _consumers(), "the rendered consumer registry is empty"


def test_vl9_unknown_and_unauthenticated_callers_reach_nothing_but_probes():
    name, c = next(iter(_consumers().items()))
    callers = {
        "no credentials": None,
        "unknown user": ("not-a-consumer", c["password"]),
        "known user, wrong password": (name, "0" * 64),
    }
    for label, auth in callers.items():
        for path, method in _PROBE_PATHS.items():
            resp = _store(path, auth=auth, method=method)
            assert resp.status_code == 401 and not _reached_store(resp), (
                f"{label} {method} {path}: {resp.status_code} {resp.text[:200]}")
    # The probes and the metrics scrape stay open (kubelet sends no credentials).
    assert _reached_store(_store("/health")), "unauthenticated /health must reach the store"


# ── VL10 — the gateway picks up a rotated credential without a restart ────────
_GATEWAY_PASSWORD_FILE = os.path.join(os.path.dirname(__file__), "rendered", "victorialogs", "gateway-password")


def _gateway_status_until(vl_gateway_url, token, want, timeout_s=20.0):
    """Query until `want(status)` holds. Each Envoy worker keeps its own copy of
    the credential and re-reads it on the reload interval (2s in this harness),
    and only when a request reaches it — so poll rather than sleep once."""
    deadline = time.monotonic() + timeout_s
    status = None
    while time.monotonic() < deadline:
        status = _query(vl_gateway_url, token).status_code
        if want(status):
            return status
        time.sleep(0.5)
    return status


def test_vl10_gateway_rereads_a_rotated_password(vl_gateway_url, logs_signer):
    """The chart mounts the Secret as a file and revoked_check.lua re-reads it,
    so rotating the Secret needs no restart. Swap the mounted file for a wrong
    password: vmauth (enforce) must start refusing the gateway; put the right
    one back: queries must recover — all without touching the container."""
    tenant, acct = TENANT_A
    _, token = logs_signer(tenant, acct)
    # The gateway runs one Envoy worker (victorialogs-compose.yml), so this
    # 200 means THE worker holds the right password: a 401 after the swap can
    # only come from re-reading the file, not from a worker's first read.
    assert _query(vl_gateway_url, token).status_code == 200, "the gateway is not serving before the swap"
    with open(_GATEWAY_PASSWORD_FILE, encoding="utf-8") as fh:
        right = fh.read()
    try:
        # Rewrite in place (same inode): a bind-mounted file follows its inode.
        with open(_GATEWAY_PASSWORD_FILE, "r+", encoding="utf-8") as fh:
            fh.seek(0)
            fh.write("0" * len(right))
            fh.truncate()
        refused = _gateway_status_until(vl_gateway_url, token, lambda s: s == 401)
        assert refused == 401, f"the gateway never picked up the rotated (wrong) password: last status {refused}"
    finally:
        with open(_GATEWAY_PASSWORD_FILE, "r+", encoding="utf-8") as fh:
            fh.seek(0)
            fh.write(right)
            fh.truncate()
    recovered = _gateway_status_until(vl_gateway_url, token, lambda s: s == 200)
    assert recovered == 200, f"the gateway did not recover after the password was restored: last status {recovered}"


# ── VL13 — mandatory, bounded `limit` on /select/logsql/query ─────────────────
# query_limit.lua (ADR-405 §查詢端點白名單): exactly one `limit`, 1..max, in the
# query string or a form-urlencoded POST body; anything else is answered by the
# gateway (400/415) and never reaches the store. The harness renders the chart
# default max (victorialogs.maxQueryLimit).
_QUERY_PATH = "/select/logsql/query"
# The harness renders the chart default; read it rather than copy it.
_GATEWAY_VALUES = os.path.join(os.path.dirname(__file__), "..", "..", "helm", "federation-gateway", "values.yaml")
with open(_GATEWAY_VALUES, encoding="utf-8") as _fh:
    _MAX_LIMIT = int(yaml.safe_load(_fh)["victorialogs"]["maxQueryLimit"])
_FORM_CT = "application/x-www-form-urlencoded"


def _limit_req(url, token, *, method="GET", path=_QUERY_PATH, raw_qs=None,
               body=None, headers=None):
    """A request with a hand-built query string (so duplicate and encoded keys
    reach the wire exactly as written) and an optional raw body."""
    hdr = {"Authorization": "Bearer " + token}
    if headers:
        hdr.update(headers)
    target = url + path + ("?" + raw_qs if raw_qs is not None else "")
    prep = requests.Request(method, target, data=body, headers=hdr).prepare()
    # requests re-quotes the URL and decodes escaped unreserved bytes (%6C -> l);
    # put the hand-built target back so the encoded-key case is really encoded.
    prep.url = target
    with requests.Session() as sess:
        return sess.send(prep, timeout=35)


def _assert_gateway_rejected(resp, status, label, endpoint=_QUERY_PATH):
    assert resp.status_code == status, (
        f"{label}: expected {status} from the gateway, got {resp.status_code}: {resp.text[:200]}")
    # The mock answers every request with this key; its absence proves the
    # gateway, not the store, produced the answer.
    assert "received_account_id" not in resp.text, f"{label}: request reached the store"
    assert f"federation gateway: {endpoint}" in resp.text, (label, resp.text[:200])


@pytest.mark.parametrize("raw_qs, label", [
    ("query=*", "missing"),
    ("query=*&limit=", "empty (VictoriaLogs reads it as no limit)"),
    ("query=*&limit=0", "zero (VictoriaLogs reads it as no limit)"),
    ("query=*&limit=-5", "negative"),
    ("query=*&limit=%2B5", "signed (+5)"),
    ("query=*&limit=abc", "non-numeric"),
    ("query=*&limit=1.5", "fractional"),
    ("query=*&limit=%205", "leading space"),
    (f"query=*&limit={_MAX_LIMIT + 1}", "over max"),
    ("query=*&limit=99999999999999999999", "huge"),
    ("query=*&limit=5&limit=6", "duplicate"),
    ("query=*&limit=5&%6Cimit=6", "duplicate with a percent-encoded key"),
    ("query=*&limit=5&limit=5", "duplicate, same value"),
])
def test_vl13_query_limit_rejected_in_query_string(vl_gateway_url, logs_signer, raw_qs, label):
    _, token = logs_signer(*TENANT_A)
    _assert_gateway_rejected(_limit_req(vl_gateway_url, token, raw_qs=raw_qs), 400, label)


def test_vl13b_query_limit_trailing_slash_is_checked_too(vl_gateway_url, logs_signer):
    """The allowlist admits /select/logsql/query/ — the limit check must as well."""
    _, token = logs_signer(*TENANT_A)
    _assert_gateway_rejected(
        _limit_req(vl_gateway_url, token, path=_QUERY_PATH + "/", raw_qs="query=*"),
        400, "trailing slash, no limit")


@pytest.mark.parametrize("value", ["1", str(_MAX_LIMIT), "0050"])
def test_vl13c_query_limit_within_bounds_reaches_store(vl_gateway_url, logs_signer, value):
    """Control: 1, the max itself, and a zero-padded value (Go's Atoi reads 50)
    are forwarded unchanged — the 400s above are the cap, not a blanket deny."""
    _, token = logs_signer(*TENANT_A)
    resp = _limit_req(vl_gateway_url, token, raw_qs=f"query=*&limit={value}")
    assert resp.status_code == 200, (value, resp.status_code, resp.text[:200])
    # vmauth re-encodes the query string (sorted, re-escaped) on its way to the
    # store, so compare parsed params, not bytes.
    received = parse_qs(urlsplit(resp.json()["received_path"]).query)
    assert received.get("limit") == [value], resp.json()


def test_vl13d_query_limit_in_post_form_body(vl_gateway_url, logs_signer):
    """VictoriaLogs reads POST form params with Go's FormValue, which prefers
    the BODY; the tenant guide's own curl example posts the form. A limit in the
    body is honoured; a missing, over-max or second limit in the body is not —
    including the bypass shape "small limit in the URL, huge limit in the body"."""
    _, token = logs_signer(*TENANT_A)
    form = {"Content-Type": _FORM_CT}

    ok = _limit_req(vl_gateway_url, token, method="POST", headers=form,
                    body="query=log_type%3Afederation_audit&limit=10")
    assert ok.status_code == 200, (ok.status_code, ok.text[:200])
    assert ok.json()["received_body"] == "query=log_type%3Afederation_audit&limit=10", ok.json()

    # The media type is case-insensitive and may carry parameters (mime.ParseMediaType).
    ok2 = _limit_req(vl_gateway_url, token, method="POST", body="query=*&limit=10",
                     headers={"Content-Type": "Application/X-WWW-Form-Urlencoded; charset=UTF-8"})
    assert ok2.status_code == 200, (ok2.status_code, ok2.text[:200])

    rejected = {
        "body without limit": (None, "query=*"),
        "body over max": (None, f"query=*&limit={_MAX_LIMIT * 100}"),
        "body zero": (None, "query=*&limit=0"),
        "URL limit + body limit (body wins in Go)": ("limit=10", f"query=*&limit={_MAX_LIMIT * 100}"),
        "duplicate inside the body": (None, "query=*&limit=10&limit=20"),
    }
    for label, (raw_qs, body) in rejected.items():
        resp = _limit_req(vl_gateway_url, token, method="POST", headers=form,
                          raw_qs=raw_qs, body=body)
        _assert_gateway_rejected(resp, 400, label)


def test_vl13e_post_bodies_the_gateway_cannot_read_are_refused(vl_gateway_url, logs_signer):
    """A body the filter cannot parse but Go's form parser could (multipart), or
    one it would have to decode first (Content-Encoding), could hide a limit:
    415, even with a valid limit in the URL."""
    _, token = logs_signer(*TENANT_A)
    boundary = "e2eboundary"
    multipart = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"limit\"\r\n\r\n"
                 f"{_MAX_LIMIT * 100}\r\n--{boundary}--\r\n")
    cases = {
        "multipart/form-data": ({"Content-Type": f"multipart/form-data; boundary={boundary}"}, multipart),
        "text/plain body": ({"Content-Type": "text/plain"}, "limit=100000"),
        "gzip Content-Encoding": ({"Content-Type": _FORM_CT, "Content-Encoding": "gzip"}, "query=*&limit=10"),
    }
    for label, (hdrs, body) in cases.items():
        resp = _limit_req(vl_gateway_url, token, method="POST", headers=hdrs,
                          raw_qs="query=*&limit=10", body=body)
        _assert_gateway_rejected(resp, 415, label)

    # A POST with no body and the params in the URL is fine (Go ignores the body
    # of a request without a form content type).
    ok = _limit_req(vl_gateway_url, token, method="POST", raw_qs="query=*&limit=10")
    assert ok.status_code == 200, (ok.status_code, ok.text[:200])


def test_vl13f_in_query_pipe_and_other_endpoints_are_not_gated(vl_gateway_url, logs_signer):
    """A `| limit N` pipe in the LogsQL text is forwarded as-is: VictoriaLogs
    appends the URL limit as the query's last pipe, so the tenant's pipe cannot
    raise the cap (an upstream property this mock cannot show). An endpoint
    outside the limit guard (hits) takes no mandatory limit and is forwarded
    unchanged."""
    _, token = logs_signer(*TENANT_A)
    piped = _limit_req(vl_gateway_url, token, raw_qs="query=%2A%20%7C%20limit%20100000&limit=10")
    assert piped.status_code == 200, (piped.status_code, piped.text[:200])
    resp = _limit_req(vl_gateway_url, token, path="/select/logsql/hits", raw_qs="query=*&step=1h")
    assert resp.status_code == 200, (resp.status_code, resp.text[:200])
    assert "limit" not in parse_qs(urlsplit(resp.json()["received_path"]).query), resp.json()


# -- VL14 -- field_values / stream_field_values: limit injected when missing ---
# Same counting and validation as /query, but a missing (or single zero) limit
# is replaced by limit=<max> in the URL instead of rejected: Grafana's
# VictoriaLogs data source omits `limit` here when a variable's limit is 0 or
# unset. field=_msg would otherwise list every distinct log message.
_VALUE_ENDPOINTS = ["/select/logsql/field_values", "/select/logsql/stream_field_values"]


def _received_limits(resp):
    return parse_qs(urlsplit(resp.json()["received_path"]).query).get("limit")


@pytest.mark.parametrize("endpoint", _VALUE_ENDPOINTS)
@pytest.mark.parametrize("raw_qs, expect", [
    ("query=*&field=_msg", str(_MAX_LIMIT)),
    ("query=*&field=_msg&limit=0", str(_MAX_LIMIT)),
    ("query=*&field=_msg&limit=000", str(_MAX_LIMIT)),
    # An encoded zero key must be dropped by the rewrite too, or Go would read
    # ["0", max] and FormValue's "0" means no limit.
    ("query=*&field=_msg&%6Cimit=0", str(_MAX_LIMIT)),
    ("query=*&field=_msg&l%69mit=00", str(_MAX_LIMIT)),
    ("query=*&field=_msg&limit=5", "5"),
    (f"query=*&field=_msg&limit={_MAX_LIMIT}", str(_MAX_LIMIT)),
])
def test_vl14_value_endpoints_forward_exactly_one_bounded_limit(
        vl_gateway_url, logs_signer, endpoint, raw_qs, expect):
    _, token = logs_signer(*TENANT_A)
    resp = _limit_req(vl_gateway_url, token, path=endpoint, raw_qs=raw_qs)
    assert resp.status_code == 200, (raw_qs, resp.status_code, resp.text[:200])
    assert _received_limits(resp) == [expect], resp.json()
    # The other params survive the rewrite.
    received = parse_qs(urlsplit(resp.json()["received_path"]).query)
    assert received.get("field") == ["_msg"] and received.get("query") == ["*"], resp.json()


@pytest.mark.parametrize("endpoint", _VALUE_ENDPOINTS)
@pytest.mark.parametrize("raw_qs, label", [
    (f"query=*&field=_msg&limit={_MAX_LIMIT + 1}", "over max"),
    ("query=*&field=_msg&limit=5&limit=6", "duplicate"),
    ("query=*&field=_msg&limit=0&limit=0", "duplicate zero"),
    ("query=*&field=_msg&limit=5&%6Cimit=6", "duplicate with a percent-encoded key"),
    ("query=*&field=_msg&limit=", "empty"),
    ("query=*&field=_msg&limit=-1", "negative"),
    ("query=*&field=_msg&limit=abc", "non-numeric"),
])
def test_vl14b_value_endpoints_reject_bad_limits(vl_gateway_url, logs_signer, endpoint, raw_qs, label):
    _, token = logs_signer(*TENANT_A)
    _assert_gateway_rejected(
        _limit_req(vl_gateway_url, token, path=endpoint, raw_qs=raw_qs), 400, label, endpoint)


@pytest.mark.parametrize("endpoint", _VALUE_ENDPOINTS)
def test_vl14c_value_endpoints_post(vl_gateway_url, logs_signer, endpoint):
    """POST: a body limit is honoured and counted with the URL; a body without
    one gets the default injected into the URL (Go reads the URL when the body
    has none); a zero limit in the body is refused because the body would win
    over an injected URL value. The data source's own shape -- POST, params in
    the URL, no body -- gets the injection too."""
    _, token = logs_signer(*TENANT_A)
    form = {"Content-Type": _FORM_CT}

    ok = _limit_req(vl_gateway_url, token, method="POST", path=endpoint, headers=form,
                    body="query=*&field=_msg&limit=10")
    assert ok.status_code == 200, (ok.status_code, ok.text[:200])
    assert _received_limits(ok) is None and ok.json()["received_body"].endswith("limit=10"), ok.json()

    injected = _limit_req(vl_gateway_url, token, method="POST", path=endpoint, headers=form,
                          body="query=*&field=_msg")
    assert injected.status_code == 200, (injected.status_code, injected.text[:200])
    assert _received_limits(injected) == [str(_MAX_LIMIT)], injected.json()
    assert injected.json()["received_body"] == "query=*&field=_msg", injected.json()

    datasource_shape = _limit_req(vl_gateway_url, token, method="POST", path=endpoint,
                                  raw_qs="query=*&field=_msg&start=0&end=1")
    assert datasource_shape.status_code == 200, (datasource_shape.status_code, datasource_shape.text[:200])
    assert _received_limits(datasource_shape) == [str(_MAX_LIMIT)], datasource_shape.json()

    rejected = {
        "zero limit in the body": (None, "query=*&field=_msg&limit=0"),
        "body over max": (None, f"query=*&field=_msg&limit={_MAX_LIMIT * 100}"),
        "URL limit + body limit": ("limit=10", f"query=*&field=_msg&limit={_MAX_LIMIT * 100}"),
    }
    for label, (raw_qs, body) in rejected.items():
        resp = _limit_req(vl_gateway_url, token, method="POST", path=endpoint, headers=form,
                          raw_qs=raw_qs, body=body)
        _assert_gateway_rejected(resp, 400, label, endpoint)

    boundary = "e2eboundary"
    multipart = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"limit\"\r\n\r\n"
                 f"{_MAX_LIMIT * 100}\r\n--{boundary}--\r\n")
    resp = _limit_req(vl_gateway_url, token, method="POST", path=endpoint, raw_qs="query=*&field=_msg",
                      headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, body=multipart)
    _assert_gateway_rejected(resp, 415, "multipart/form-data", endpoint)


# ── VL11 / VL12 — per-token in-flight limit (ADR-404 §Gateway 驗章、撤銷與限流) ──
# The limit is mode-agnostic Lua; it is exercised here because only this stack
# has an upstream the driver can make SLOW (mock_logstore.py `e2e-hold:<s>`),
# and a query has to stay in flight for the limit to have anything to count.
_INFLIGHT_LUA = os.path.join(os.path.dirname(__file__), "rendered", "victorialogs", "inflight_limit.lua")


def _inflight_settings():
    """(slots per worker, lease TTL seconds) as the harness actually rendered
    them. The compose file runs ONE Envoy worker and the runner renders
    concurrency=1, so the per-worker count is the per-instance cap."""
    with open(_INFLIGHT_LUA, encoding="utf-8") as fh:
        src = fh.read()
    cap = re.search(r"^local MAX_PER_WORKER = (\d+)$", src, re.M)
    ttl = re.search(r"^local LEASE_TTL = (\d+)$", src, re.M)
    assert cap and ttl, "could not read MAX_PER_WORKER / LEASE_TTL out of the rendered filter"
    return int(cap.group(1)), int(ttl.group(1))


def _hold_query(url, token, secs):
    return requests.get(
        url + "/select/logsql/query", params={"query": f"e2e-hold:{secs}", "limit": "10"},
        headers={"Authorization": "Bearer " + token}, timeout=35)


def _gateway_audit_lines():
    """The victorialogs gateway's stdout audit log, one dict per JSON line.
    The compose project is the runner's `-p fedvl` (E2E_VL_COMPOSE_PROJECT
    overrides it for a stack brought up under another name)."""
    project = os.environ.get("E2E_VL_COMPOSE_PROJECT", "fedvl")
    out = subprocess.run(
        ["docker", "compose", "-p", project, "logs", "--no-log-prefix", "federation-gateway-logs"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, check=True).stdout
    lines = []
    for raw in out.splitlines():
        raw = raw.strip()
        if raw.startswith("{"):
            try:
                lines.append(json.loads(raw))
            except ValueError:
                pass
    return lines


def test_vl11_inflight_limit_refuses_the_query_over_the_cap(vl_gateway_url, logs_signer):
    """`cap` slow queries in flight on one token: the next query on that token is
    429, a forbidden path on that token still gets its own 403 (routes the
    gateway answers itself take no slot), a second token of the SAME tenant
    is not affected (the limit is per token), the refusal is in the audit log as status 429 with the token id (the
    audit sidecar buckets 429 as `rate_limited`), and once the slow queries
    complete the token is admitted again (slots are released on completion)."""
    cap, _ = _inflight_settings()
    tenant, acct = TENANT_A
    token_id, token = logs_signer(tenant, acct)
    _, other = logs_signer(tenant, acct)
    with ThreadPoolExecutor(max_workers=cap) as pool:
        holds = [pool.submit(_hold_query, vl_gateway_url, token, 6) for _ in range(cap)]
        time.sleep(2.0)  # let all `cap` reach the store and sit there
        assert not any(h.done() for h in holds), "a held query finished early — nothing is in flight"
        over = _query(vl_gateway_url, token)
        assert over.status_code == 429, \
            f"query #{cap + 1} on a token with {cap} in flight was not refused: {over.status_code} {over.text[:200]}"
        assert "too many concurrent queries" in over.text
        # A path the gateway answers itself takes no slot: the token at its
        # cap still gets the default-deny 403, not 429.
        denied = _query(vl_gateway_url, token, path="/select/logsql/tail")
        assert denied.status_code == 403, \
            f"a forbidden path on a token at its cap answered {denied.status_code}, not the route's 403"
        assert _query(vl_gateway_url, other).status_code == 200, \
            "a different token of the same tenant was refused — the limit must be per token"
        statuses = [h.result().status_code for h in holds]
    assert statuses == [200] * cap, f"the held queries themselves did not succeed: {statuses}"
    after = _query(vl_gateway_url, token)
    assert after.status_code == 200, \
        f"the token is still refused after its queries completed — slots were not released: {after.status_code}"

    # Envoy flushes its access-log file on an interval (1s by default), so poll.
    refused = []
    deadline = time.monotonic() + 15.0
    while not refused and time.monotonic() < deadline:
        refused = [ln for ln in _gateway_audit_lines()
                   if ln.get("token_id") == token_id and str(ln.get("status")) == "429"]
        if not refused:
            time.sleep(1.0)
    assert refused, "the in-flight refusal is not in the gateway audit log"
    assert refused[-1].get("tenant_id") == tenant


def test_vl12_a_client_reset_slot_is_reclaimed_by_lease_expiry(vl_gateway_url, logs_signer):
    """Envoy's Lua filter gets no callback when the client resets a stream, so a
    slot taken by a query whose client disconnected is NOT released on the spot:
    right after the reset the token is still at its cap (429). It must come back
    by lease expiry — LEASE_TTL after the slots were taken, not before the TTL
    and not never. A counter without the expiry path stays at 429 forever."""
    cap, ttl = _inflight_settings()
    tenant, acct = TENANT_B
    _, token = logs_signer(tenant, acct)
    host = vl_gateway_url.rsplit(":", 1)[0].replace("http://", "")
    port = int(vl_gateway_url.rsplit(":", 1)[1])
    qs = urlencode({"query": "e2e-hold:20", "limit": "10"})
    conns = []
    taken_at = time.monotonic()
    for _ in range(cap):
        conn = http.client.HTTPConnection(host, port, timeout=35)
        conn.putrequest("GET", "/select/logsql/query?" + qs, skip_accept_encoding=True)
        conn.putheader("Authorization", "Bearer " + token)
        conn.endheaders()
        conns.append(conn)
    time.sleep(2.0)  # all `cap` in flight at the store
    for conn in conns:
        conn.close()  # client goes away mid-query: Envoy resets the stream
    time.sleep(1.0)
    held = _query(vl_gateway_url, token)
    assert held.status_code == 429, (
        f"expected the reset queries to still hold their slots right after the reset "
        f"(no Lua callback for a client reset), got {held.status_code} — if Envoy now "
        f"reports resets to Lua, update inflight_limit.lua and this test")

    freed = _gateway_status_until(vl_gateway_url, token, lambda s: s == 200, timeout_s=ttl + 15.0)
    elapsed = time.monotonic() - taken_at
    assert freed == 200, f"slots leaked: still {freed} {elapsed:.0f}s after a client reset (lease TTL {ttl}s)"
    # Lease timestamps are whole seconds, so expiry can come up to 1s early.
    assert elapsed >= ttl - 2, f"slots came back after {elapsed:.0f}s, before the {ttl}s lease TTL"


# ── VL15 — a metrics and a logs gateway side by side (#5276) ──────────────────
_METRICS_GATEWAY_URL = "http://127.0.0.1:" + os.environ.get("E2E_VL_METRICS_GATEWAY_PORT", "18083")
_SHARED_REVOKED_FILE = RENDERED / "victorialogs" / "revoked.txt"


def _metrics_status(token):
    try:
        return requests.get(_METRICS_GATEWAY_URL + "/api/v1/query", params={"query": "up"},
                            headers={"Authorization": "Bearer " + token}, timeout=10).status_code
    except requests.RequestException as exc:
        return repr(exc)


def _until(probe, want, timeout_s=20.0):
    deadline = time.monotonic() + timeout_s
    got = probe()
    while got != want and time.monotonic() < deadline:
        time.sleep(1.0)
        got = probe()
    return got


def test_vl15_two_gateways_share_one_revoked_set(vl_gateway_url, logs_signer):
    """Two releases in one namespace mount one ConfigMap. Each token works at its
    own gateway and is refused by the other (audience), and one write to the
    shared revoked.txt stops both tokens."""
    tenant, acct = TENANT_A
    logs_id, logs_token = logs_signer(tenant, acct)
    metrics_id, metrics_token = sign_token(
        tenant, private_key_pem=logs_signer.pem, kid=logs_signer.kid)

    # Polled: the stack's readiness probe only waits for the logs gateway.
    assert _until(lambda: _metrics_status(metrics_token), 200, timeout_s=60.0) == 200
    assert _query(vl_gateway_url, logs_token).status_code == 200

    assert _metrics_status(logs_token) == 403
    assert _query(vl_gateway_url, metrics_token).status_code == 403

    # The same tenant's later tokens: proof that a 403 comes from the list, and
    # that a gateway has re-read it.
    logs_id2, logs_token2 = logs_signer(tenant, acct)
    metrics_id2, metrics_token2 = sign_token(
        tenant, private_key_pem=logs_signer.pem, kid=logs_signer.kid)

    try:
        write_revoked(_SHARED_REVOKED_FILE, f"{logs_id}\n{metrics_id}\n")
        assert _until(lambda: _metrics_status(metrics_token), 403) == 403
        assert _until(lambda: _query(vl_gateway_url, logs_token).status_code, 403) == 403
        assert _metrics_status(metrics_token2) == 200
        assert _query(vl_gateway_url, logs_token2).status_code == 200

        # The first two ids leave the file while their tokens are still valid:
        # both gateways go on refusing them (#1322).
        write_revoked(_SHARED_REVOKED_FILE, f"{logs_id2}\n{metrics_id2}\n")
        assert _until(lambda: _metrics_status(metrics_token2), 403) == 403
        assert _until(lambda: _query(vl_gateway_url, logs_token2).status_code, 403) == 403
        assert _metrics_status(metrics_token) == 403
        assert _query(vl_gateway_url, logs_token).status_code == 403
    finally:
        write_revoked(_SHARED_REVOKED_FILE, "")
