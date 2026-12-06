"""The tenant sink's requests, captured: one tenant per request, under its own header (#4489).

WHY: the tenant projection writes every tenant through ONE http sink
(`vl_tenant`) whose AccountID header Vector renders from each event's
`account_id`. Isolation then rests on a property of Vector, not of this chart:
the http sink batches per rendered (uri, headers) and builds each request from
one batch. A Vector that batched across headers would stamp one tenant's
header on another tenant's rows — a cross-tenant write. `vector test` cannot
see a sink's requests, so this test runs the pinned `vector` binary against a
local HTTP server and reads what it sends.

WHAT IS CHECKED, on the chart's own rendered components (tenant_eligible ->
tenant_project -> tenant_valid -> tenant_fair -> vl_tenant), filled by
tenant-api's generator for synthetic tenants:
* every request's AccountID is `0` + the ledger id of every row in it (one
  tenant per request, header == that tenant), ProjectID is 0;
* no row carries an `account_id` field;
* rows with an account_id that is not a ledger integer (absent, null, "",
  999, the string "1005", an object, a boolean) are never sent;
* every row of a quiet tenant arrives although one tenant floods: the flood is
  cut at tenantProjectionRatePerTenant per window, the quiet tenants are not.

The harness replaces only what cannot run here: the sources (stdin instead of
kubernetes_logs), tenant_eligible's input, one extra input into tenant_valid
(to reach it with values tenant_project never stamps) and data_dir. The sink is
the rendered one, pointed at the capture server through victorialogs.host/port.

Needs helm, vector and go (tenant-api); skips without helm or vector. CI's
python-tests job installs vector with VIBE_REQUIRE_VECTOR=1, where
test_vector_projection_vrl.py::test_vector_present_when_required turns a
missing binary into a failure.
"""
from __future__ import annotations

import gzip
import json
import math
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

_HAS_HELM = shutil.which("helm") is not None
_HAS_VECTOR = shutil.which("vector") is not None
pytestmark = pytest.mark.skipif(not (_HAS_HELM and _HAS_VECTOR), reason="helm+vector CLIs not on PATH")

REPO = Path(__file__).resolve().parents[2]

# Synthetic tenants: tenant ids are never real ones (Tenant-Agnostic rule).
_TENANTS = {f"syn-{i:03d}": 1000 + i for i in range(12)}
_NOISY = "syn-000"
_QUIET_ROWS = 5
_RATE = 640
_NOISY_ROWS = _RATE + 200
_SLACK = 2

# account_id values tenant_project never stamps, injected after it.
_INVALID = {
    "inv-absent": None,
    "inv-null": "null",
    "inv-empty": "",
    "inv-reserved": 999,
    "inv-string": "1005",
    "inv-object": {"id": 1005},
    "inv-bool": True,
}


class _Capture(BaseHTTPRequestHandler):
    requests: list[tuple[dict[str, str], bytes]] = []
    lock = threading.Lock()

    def do_POST(self) -> None:  # noqa: N802 — http.server's name
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        with self.lock:
            self.requests.append(({k: v for k, v in self.headers.items()}, body))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args) -> None:  # silence
        pass


def _render_template(port: int) -> str:
    out = subprocess.run(
        ["helm", "template", "t", str(REPO / "helm/vector"), "-n", "monitoring",
         "--set", "logProjection.enabled=true",
         "--set", "logProjection.state.namespace=tenant-api",
         "--set", "logProjection.confd.namespace=monitoring",
         "--set", "logProjection.generator.image.tag=v9.9.9",
         "--set", "victorialogs.host=127.0.0.1",
         "--set", f"victorialogs.port={port}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=60).stdout
    for d in yaml.safe_load_all(out):
        if d and d.get("kind") == "ConfigMap" and "vector-template.yaml" in (d.get("data") or {}):
            return d["data"]["vector-template.yaml"]
    raise AssertionError("no vector-template.yaml rendered")


def _fill(binary: str, template: str, tmp: Path) -> dict:
    confd, state = tmp / "conf.d", tmp / "state"
    confd.mkdir()
    state.mkdir()
    for t in _TENANTS:
        (confd / f"{t}.yaml").write_text(f"tenants:\n  {t}:\n    _log_projection: enable\n", encoding="utf-8")
    alloc = "".join(f"  {t}: {a}\n" for t, a in _TENANTS.items())
    (state / "_account_registry.yaml").write_text(
        f"schema_version: v1\nnext_account_id: {max(_TENANTS.values()) + 1}\nallocations:\n{alloc}", encoding="utf-8")
    tpl = tmp / "vector-template.yaml"
    tpl.write_text(template, encoding="utf-8")
    r = subprocess.run([binary, "log-projection", "render", "--config-dir", str(confd),
                        "--state-from", str(state), "--template", str(tpl)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0, r.stderr
    return yaml.safe_load(r.stdout)


def _harness(cfg: dict, data_dir: Path) -> dict:
    tr = cfg["transforms"]
    keep = {k: tr[k] for k in ("tenant_eligible", "tenant_project", "tenant_valid", "tenant_fair")}
    keep["tenant_eligible"] = {**keep["tenant_eligible"], "inputs": ["feed.audit"]}
    keep["tenant_valid"] = {**keep["tenant_valid"], "inputs": [*keep["tenant_valid"]["inputs"], "feed.raw"]}
    keep["feed"] = {"type": "route", "inputs": ["stdin"],
                    "route": {"audit": '.feed == "audit"', "raw": '.feed == "raw"'}}
    return {
        "data_dir": str(data_dir),
        "sources": {"stdin": {"type": "stdin", "decoding": {"codec": "json"}}},
        "transforms": keep,
        "sinks": {"vl_tenant": cfg["sinks"]["vl_tenant"]},
    }


def _events() -> list[dict]:
    rows: list[dict] = []
    # Interleaved, so a sink that batched across headers would mix tenants.
    for i in range(_NOISY_ROWS):
        rows.append({"feed": "audit", "log_type": "federation_audit", "tenant_id": _NOISY, "status": 429, "path": f"/n{i}"})
        if i < _QUIET_ROWS:
            for t in _TENANTS:
                if t != _NOISY:
                    rows.append({"feed": "audit", "log_type": "federation_audit", "tenant_id": t, "status": 200,
                                 "admitted": "true", "path": f"/q{i}"})
    # After its refused flood has spent its budget, the noisy tenant's admitted
    # requests — as many as the gateway admits per tenant — must all arrive:
    # they are counted apart from the refused ones.
    for i in range(_RATE):
        rows.append({"feed": "audit", "log_type": "federation_audit", "tenant_id": _NOISY, "status": 200,
                     "admitted": "true", "path": f"/a{i}"})
    for name, val in _INVALID.items():
        ev = {"feed": "raw", "tenant_id": name, "log_type": "federation_audit", "status": 200}
        if val == "null":
            ev["account_id"] = None
        elif val is not None:
            ev["account_id"] = val
        rows.append(ev)
    return rows


def _run(tmp_path: Path, tenant_api_binary: str) -> tuple[list[tuple[dict[str, str], list[dict]]], float]:
    _Capture.requests = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Capture)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        cfg = _fill(tenant_api_binary, _render_template(srv.server_address[1]), tmp_path)
        data = tmp_path / "data"
        data.mkdir()
        conf = tmp_path / "harness.yaml"
        conf.write_text(yaml.safe_dump(_harness(cfg, data)), encoding="utf-8")
        stdin = "".join(json.dumps(e) + "\n" for e in _events())
        start = time.monotonic()
        r = subprocess.run(["vector", "--quiet", "--config", str(conf)], input=stdin,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        elapsed = time.monotonic() - start
        assert r.returncode == 0, f"vector exited {r.returncode}:\n{r.stderr}"
    finally:
        srv.shutdown()
    out = []
    for headers, body in _Capture.requests:
        lines = [json.loads(x) for x in body.decode("utf-8").splitlines() if x.strip()]
        out.append(({k.lower(): v for k, v in headers.items()}, lines))
    return out, elapsed


def test_each_request_is_one_tenant_under_its_own_header(tmp_path: Path, tenant_api_binary: str) -> None:
    reqs, elapsed = _run(tmp_path, tenant_api_binary)
    assert reqs, "the tenant sink sent nothing"
    by_tenant: dict[str, int] = {}
    for headers, rows in reqs:
        assert rows, "an empty request"
        accounts = {_TENANTS.get(r.get("tenant_id")) for r in rows}
        assert len(accounts) == 1 and None not in accounts, (
            f"one request carries rows of {sorted({str(r.get('tenant_id')) for r in rows})} — mixed or unknown tenants")
        (account,) = accounts
        assert headers.get("accountid") == f"0{account}", (headers.get("accountid"), account)
        assert headers.get("projectid") == "0", headers.get("projectid")
        for r in rows:
            assert "account_id" not in r, f"account_id reached the row: {r}"
            assert "quota_class" not in r, f"the throttle's class reached the row: {r}"
            key = f"{_NOISY}/admitted" if str(r.get("path", "")).startswith("/a") else r["tenant_id"]
            by_tenant[key] = by_tenant.get(key, 0) + 1
    # Nothing injected with an invalid account_id was sent.
    assert not set(by_tenant) & set(_INVALID), sorted(set(by_tenant) & set(_INVALID))
    # Fairness: the quiet tenants are whole, the flood is cut at the per-tenant rate.
    quiet = {t: by_tenant.get(t, 0) for t in _TENANTS if t != _NOISY}
    assert all(n == _QUIET_ROWS for n in quiet.values()), quiet
    # The noisy tenant's admitted rows are whole although its refused flood
    # came first: admitted and refused rows have separate budgets.
    assert by_tenant.get(f"{_NOISY}/admitted", 0) == _RATE, by_tenant.get(f"{_NOISY}/admitted", 0)
    # The throttle is a GCRA bucket: a burst of _RATE, then one row every
    # 60 / _RATE s. The flood cannot take longer than the whole vector run, so
    # that run's length bounds how many rows it earned back.
    n = by_tenant.get(_NOISY, 0)
    upper = _RATE + math.ceil(elapsed / (60 / _RATE)) + _SLACK
    assert n >= _RATE, n
    if upper >= _NOISY_ROWS:
        pytest.skip(f"vector ran {elapsed:.1f}s, long enough to earn back {upper - _RATE} rows; "
                    f"an upper bound of {upper} could not tell a throttled flood of {_NOISY_ROWS} from an unthrottled one")
    assert n <= upper, (n, upper, elapsed)
