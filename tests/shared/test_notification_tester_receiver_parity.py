"""notification_tester tests the receivers the route generator emits (#2752).

#2115 ruling (c): a tenant's `_routing` is what the route generator
(`generate_alertmanager_routes`) resolves — `_routing_defaults` chain, routing
profile, platform `tenants:` overlay, tenant files in subdirectories. Before
#2752, `notification_tester` read `_routing` itself and found receivers only
in root tenant files: on the platform-overlay, subdirectory and
`_routing_defaults` trees below it reported "no receivers" at rc 0 while the
generator rendered one.

Each row writes a conf.d tree, runs BOTH tools as subprocesses, and compares
what they say about receivers:

* the generator (`--output-alertmanager --dry-run`, #1211 gap 2): the
  tenants' `receivers:` of the alertmanager.yml it emits — how many, and
  every `http(s)://` endpoint they carry. The emitted config also holds the
  built-in base's `default` and the four platform receivers; those are not a
  tenant's `_routing`, so they are set aside by name (`_NOT_TENANT`) — and
  that they are exactly the ones set aside is asserted, so the filter cannot
  hide a receiver;
* notification_tester (`--dry-run --json`): `summary.total_receivers` and the
  `url_tested` of every receiver.

A refused row is a tree the generator refuses in every mode: the generator
exits non-zero, and notification_tester must exit 2 with no receivers —
not report an empty list at rc 0.

Neither side is computed from the other's source: the expectation column
(`n`, `urls`) is hand-written per row, and BOTH tools must equal it.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

from _go_refusal import assert_refused, go_refused  # (#3206)

REPO_ROOT = Path(__file__).resolve().parents[2]
OPS = REPO_ROOT / "scripts" / "tools" / "ops"
GEN = OPS / "generate_alertmanager_routes.py"
NT = OPS / "notification_tester.py"
_TIMEOUT = 60

#: The receivers of the emitted alertmanager.yml that no tenant's `_routing`
#: produces: the built-in base's root receiver and the four platform
#: receivers (Watchdog heartbeat, custom-alert isolation, synthetic probe,
#: sentinel sink). notification_tester tests a tenant's receivers only.
_NOT_TENANT = {"default", "watchdog-heartbeat", "custom-alerts-firehose",
               "synthetic-receiver", "sentinel-sinkhole", "migrated-alerts-shadow"}

_DEFAULTS = "defaults:\n  mysql_connections: 80\n"
_HOOK = ("    _routing:\n      receiver:\n        type: webhook\n"
         "        url: \"https://hooks-x.example.com/x\"\n")

# (id, {relative path: content}, expected receiver count, expected endpoints)
_ROWS = [
    ("tenant_file", {
        "_defaults.yaml": _DEFAULTS,
        "tx.yaml": "tenants:\n  tx:\n" + _HOOK,
    }, 1, {"https://hooks-x.example.com/x"}),
    ("platform_overlay", {
        "_defaults.yaml": _DEFAULTS,
        "_platform.yaml": "tenants:\n  tx:\n" + _HOOK,
        "tx.yaml": "tenants:\n  tx:\n    mysql_connections: \"5\"\n",
    }, 1, {"https://hooks-x.example.com/x"}),
    ("subdirectory", {
        "_defaults.yaml": _DEFAULTS,
        "team/tx.yaml": "tenants:\n  tx:\n" + _HOOK,
    }, 1, {"https://hooks-x.example.com/x"}),
    ("routing_defaults", {
        "_defaults.yaml": _DEFAULTS + (
            "_routing_defaults:\n  receiver:\n    type: webhook\n"
            "    url: \"https://hooks-d.example.com/d\"\n"),
        "tx.yaml": "tenants:\n  tx:\n    mysql_connections: \"5\"\n",
    }, 1, {"https://hooks-d.example.com/d"}),
    ("routing_profile_with_route", {
        "_defaults.yaml": _DEFAULTS,
        "_routing_profiles.yaml": (
            "routing_profiles:\n  team-a:\n    receiver:\n      type: webhook\n"
            "      url: \"https://hooks-p.example.com/p\"\n    routes:\n"
            "      - match: { severity: critical }\n        receiver:\n"
            "          type: webhook\n          url: \"https://hooks-pc.example.com/pc\"\n"),
        "tx.yaml": "tenants:\n  tx:\n    _routing_profile: team-a\n",
    }, 2, {"https://hooks-p.example.com/p", "https://hooks-pc.example.com/pc"}),
]

_REFUSED_ROWS = [
    ("duplicate_tenant", {
        "_defaults.yaml": _DEFAULTS,
        "tx.yaml": "tenants:\n  tx:\n" + _HOOK,
        "tx2.yaml": "tenants:\n  tx:\n" + _HOOK,
    }),
    ("unreadable_tenant_file", {
        "_defaults.yaml": _DEFAULTS,
        "tx.yaml": "tenants:\n  tx:\n" + _HOOK,
        "alpha.yaml": b"tenants:\n  ty:\n    a: \"\xff\"\n",
    }),
    ("invalid_tenant_id", {
        "_defaults.yaml": _DEFAULTS,
        "t.yaml": "tenants:\n  Bad_ID!:\n" + _HOOK,
    }),
    # A routing-tree error (#2326): `_routing_enforced` below the root.
    ("routing_tree_error", {
        "_defaults.yaml": _DEFAULTS,
        "team/_defaults.yaml": (
            "_routing_enforced:\n  enabled: true\n  receiver:\n    type: webhook\n"
            "    url: \"https://noc.example.com/h\"\n"),
        "team/tx.yaml": "tenants:\n  tx:\n" + _HOOK,
    }),
]


def _write(root: Path, files: dict) -> Path:
    d = root / "conf.d"
    for rel, content in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    return d


def _run(script: Path, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *argv],
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=_TIMEOUT)


def _endpoints(obj: object) -> list[str]:
    if isinstance(obj, dict):
        return [u for v in obj.values() for u in _endpoints(v)]
    if isinstance(obj, list):
        return [u for v in obj for u in _endpoints(v)]
    if isinstance(obj, str) and obj.startswith(("http://", "https://")):
        return [obj]
    return []


def _generator_receivers(confd: Path) -> tuple[int, set[str]]:
    p = _run(GEN, "--config-dir", str(confd), "--output-alertmanager", "--dry-run")
    assert p.returncode == 0, p.stderr[-800:]
    body = p.stdout.split("--- DRY RUN: alertmanager.yml ---", 1)[1]
    body = body.rsplit("\n--- ", 1)[0]
    emitted = (yaml.safe_load(body) or {}).get("receivers") or []
    names = [r["name"] for r in emitted]
    assert len(names) == len(set(names)), names
    assert set(names) & _NOT_TENANT == _NOT_TENANT, names
    receivers = [r for r in emitted if r["name"] not in _NOT_TENANT]
    assert all(r["name"].startswith("tenant-") for r in receivers), names
    return len(receivers), set(_endpoints(receivers))


def _tester_receivers(confd: Path) -> tuple[int, set[str]]:
    p = _run(NT, "--config-dir", str(confd), "--dry-run", "--json")
    assert p.returncode == 0, p.stderr[-800:]
    doc = json.loads(p.stdout)
    urls = {r["url_tested"] for t in doc["tenants"] for r in t["receivers"]}
    return doc["summary"]["total_receivers"], urls


def _as_reported(url: str) -> str:
    """How `--json` prints a receiver URL (重構 W2): a credential field, so
    only its origin is kept. Written here, not taken from the tool; each row
    gives every endpoint its own host so the origins still tell them apart."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}/<redacted>"


@pytest.mark.parametrize("name, files, n, urls", _ROWS, ids=[r[0] for r in _ROWS])
def test_tester_finds_the_receivers_the_generator_emits(tmp_path, name, files, n, urls):
    confd = _write(tmp_path, files)
    gen = _generator_receivers(confd)
    assert gen == (n, urls), f"{name}: the row's expectation no longer matches the generator"
    assert _tester_receivers(confd) == (gen[0], {_as_reported(u) for u in gen[1]}), (
        f"{name}: notification_tester must test exactly the receivers the "
        "route generator emits (#2752)")


@pytest.mark.parametrize("name, files", _REFUSED_ROWS, ids=[r[0] for r in _REFUSED_ROWS])
def test_a_tree_the_generator_refuses_is_refused_not_empty(tmp_path, name, files):
    confd = _write(tmp_path, files)
    gen = _run(GEN, "--config-dir", str(confd), "--output-alertmanager", "--dry-run")
    assert gen.returncode != 0, f"{name}: the row no longer exercises a generator refusal"
    p = _run(NT, "--config-dir", str(confd), "--dry-run", "--json")
    # #3206: a row whose tree holds a path da-guard validation names ends
    # through the shared conf.d refusal before the generator's reading; the
    # rest are the generator's own refusal. Pinned, and checked against Go.
    named = go_refused(confd)
    assert named == (["alpha.yaml"] if name == "unreadable_tenant_file" else []), (name, named)
    if named:
        assert_refused(p.returncode, p.stderr, named)
        assert p.stdout == "", p.stdout  # #3558: the shared refusal carries no document
        return
    # the tool's own refusal: #3617, no document (it used to be its schema
    # zeroed with reason `routing_tree_refused`); the cause on stderr.
    assert p.stdout == "", p.stdout
    assert p.returncode == 2, (p.returncode, p.stderr[-800:])
    assert "route generator refuses this tree" in p.stderr, p.stderr[-800:]
