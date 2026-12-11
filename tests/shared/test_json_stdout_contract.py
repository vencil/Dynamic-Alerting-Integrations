"""`--json` stdout contract gate for da-tools CLI tools: top level, ops/, lint/ (#1112).

THE CONTRACT (strict; #3558)
----------------------------
When a tool is invoked with ``--json`` (or its ``--json-output`` spelling),
**stdout is non-empty exactly when the tool handed a Report back to
``_lib_exitcodes.run``, and then it is exactly one JSON document — nothing
else** — on *every* terminal path the tool can reach: the happy path, an
empty/no-op result, a graceful skip (``--skip-if-unavailable``), a
``--dry-run``, a ``--checklist-only`` early return, a detected-violation exit,
a "wrote the report to a file" path, and a caller error the tool answers with
its own document (``Report(doc, 2)``). A caller error the library ends
(``die_caller_error``, ``CallerError``, ``sys.exit(2)``) and a crash leave
stdout EMPTY: no envelope (#3558 retired it). Every human-readable message
(progress lines, summaries, warnings, "Prometheus unavailable — skipping",
"No tenant configs found", …) belongs on **stderr**.

The observable form of the contract, per recipe:

    bool(stdout) == the tool returned a Report == recipe.expect_document
    json.loads(stdout)   # when non-empty: must succeed on the FULL text

Whether a Report reached ``run()`` is observed, not inferred: every recipe
runs under ``_report_probe_runner``, which logs each one. No tool of this
population is excepted (#3216: the last one that printed its own document
returns a Report now).

Full-text ``json.loads`` is deliberate: it simultaneously proves (a) valid JSON
and (b) no leading/trailing prose.  We never scan for "the first ``{``" — a
lenient parse would let prose-contaminated stdout pass, which is the very bug
this gate exists to catch.

WHY THIS FILE EXISTS
--------------------
``docs/internal/dev-rules.md`` §13 already mandates the ``--json`` +
``da-tools <cmd> --json | jq`` idiom, and the *exit-code* half of that rule is
codified in ``tests/shared/test_tool_exit_codes.py``.  The ``--json`` half was
never codified, so it rotted.  This file is that gate; its harness shape
(auto-collect + parametrize + named-tool failure messages) is copied from
``test_tool_exit_codes.py``.

SCOPE — WHAT THIS GATE ASSERTS
------------------------------
* Every JSON-flag tool of the walked directories (``WALKED_DIRS``; the count
  is pinned in ``test_recipe_table_covers_every_json_tool``): most spell the
  flag ``--json``, 3 spell it
  ``--json-output`` (``blind_spot_discovery`` / ``config_diff`` /
  ``cutover_tenant``).  Same contract, both spellings.
  ``test_recipe_table_covers_every_json_tool`` fails if a new tool grows a JSON
  flag without getting a recipe here, so the scope cannot silently rot.
* ``scripts/tools/validate_all.py`` (the top level, walked since #1772) gets two
  recipes: ``explicit-empty-run-set`` (``--only versions --skip versions``, the
  terminal path that runs no child check) and ``one-check`` (``--only
  repo_name``, one real ~0.1 s check).  Its failing-run tail — ``--fix`` /
  ``--diff-report`` / ``--verbose`` / ``--notify`` / ``--profile`` after a
  failed check — cannot be driven from a subprocess without mocking
  ``_run_one``, so it is pinned in-process by
  ``tests/shared/test_validate_all.py::TestJsonStdoutIsOneDocument``.
* Multi-mode tools get one recipe **per distinct terminal path**, not one per
  tool — the known regressions all live in the non-default modes (skip / dry-run
  / early-return / write-to-file branches).
* **Mode flags are also driven in COMBINATION, not just in isolation.**  The
  first version of this table treated the modes of a tool as if they were
  mutually exclusive.  They are not — argparse happily accepts
  ``--checklist-only --dry-run`` — and ``migrate_to_operator`` combined them
  into a silent data-loss bug (below) that sailed straight through this gate.
  Any two orthogonal flags that each select a *payload* now get a combination
  recipe.
* **``doc_check``: one valid document is necessary, not sufficient.**
  ``json.loads(stdout)`` proves the tool emitted *a* well-formed document; it
  cannot prove it emitted the *right* one.  ``migrate_to_operator
  --checklist-only --dry-run --json`` served a perfectly valid *empty CRD
  preview* with no ``checklist`` field at all — the caller asked for a checklist
  and silently got something else, and this gate was green the whole time.
  Recipes whose mode identity is observable in the payload (a discriminator
  field, a must-not-be-empty field, a precedence between two flags) now carry a
  ``doc_check`` that asserts it.
* **``expect_caller_error`` recipes assert the exit code as well**: the tool
  must reject the invocation with exit 2. Whether that path carries a
  document is ``expect_document``: ``patch_config``'s early exits do (its
  own ``Report(doc, 2)``); the shared exits — the ``exit_on_*`` decorators,
  ``die_caller_error``, a hand-written ``sys.exit(2)`` — do not since #3558.
* **A crash is a terminal path too** (#3094 → #3558): every tool is driven
  once more with an exception injected right after ``parse_args`` returns,
  and must exit 2 with the crash line on stderr and stdout EMPTY
  (``test_a_crash_in_json_mode_leaves_stdout_empty``).
* **Who may deliver best effort** (#3558 P2): ``Report(...,
  delivery="best_effort")`` / ``note_stdout_failure`` keep a tool's status when
  stdout fails; ``BEST_EFFORT_ALLOWED`` lists the tools that may (AST).

HOW THE MODES ARE DRIVEN (every dependency is mocked, none is contacted)
-----------------------------------------------------------------------
* *Prometheus / Alertmanager / OPA / Pushgateway / tenant-api* → a local stub
  HTTP server.  Its default payloads are the canonical *reachable-but-empty*
  ones (``result: []``, ``groups: []``, ``alerts: []``) — a legitimate production
  terminal path ("the server is up, nothing matched") and the one most likely to
  expose a "no data → print prose, skip the JSON" branch.  A ``/rich`` base-URL
  prefix serves non-empty payloads, so a tool that would otherwise early-return
  on no-data can also be driven down its happy path.
* *kubectl* → a fake ``kubectl`` on ``PATH`` (``fake_kubectl_dir``).  This is what
  makes the cluster-facing modes testable **and** safe: with the real binary
  shadowed there is no cluster to reach, so ``patch_config`` apply and
  ``cutover_tenant`` apply are exercised for real rather than skipped on danger
  grounds.

The HTTP stub is an *out-of-process server* rather than the in-process
``monkeypatch(_lib_prometheus.http_get_json)`` seam used by
``tests/ops/test_check_alert.py``.  Reason: only 18 of the tools go through
``http_get_json``; the rest reach the network via ``urllib.urlopen`` or
``requests`` directly (``notification_tester``,
``policy_opa_bridge``, and partially ``byo_check`` / ``federation_check`` /
``shadow_verify``).  One
real socket covers every one of them uniformly, and subprocess execution gives us
the *actual, complete* stdout byte stream — which is the thing under test — with
no import-time module-namespace crosstalk between tools.

SCOPE — WHAT THIS GATE DOES *NOT* ASSERT (honest boundaries)
------------------------------------------------------------
1. **Argparse-rejected invocations are out of scope.**  A bad/missing flag exits
   2 from argparse *before the tool's own logic runs*; stdout is empty and there
   is no terminal path to speak of.  That boundary is already gated by
   ``test_tool_exit_codes.py::test_invalid_args_exits_caller_error``.  The
   contract here covers paths the tool itself reaches after accepting its args.
   Exceptions: ``patch_config[bad-arguments]`` and ``assemble_config_dir``'s
   contradictory-flag recipes (#1828/#1829), tools that answer them too.
2. Windows
   ``CreateProcess`` resolves a bare ``kubectl`` to ``kubectl.exe`` and ignores
   ``PATHEXT``, so the fake-kubectl shim is bypassed and the REAL kubectl would
   run.  Rather than let those recipes report a bogus "cluster unreachable"
   failure, they skip with that reason.  On POSIX (Linux CI, dev container) —
   where this gate is authoritative — **every recipe runs and nothing is skipped.**
3. **Data-shape coverage is one-deep.**  Each (tool, mode) is driven through its
   terminal path with *one* upstream payload shape.  A branch that only triggers
   on, say, a partially-converged shadow report or a specific drift class is not
   separately gated.  The contract is about *where the bytes go*, not about report
   content, so this is an accepted limit — but a tool could still own a
   prose-printing branch that no recipe here reaches.
4. **`--markdown` / `--export-patch` and other non-JSON output flags are not
   gated.**  They are a different contract; only the JSON flag is in scope.
5. **KNOWN, UNGATED CONTRADICTION — `threshold_recommend --export-patch --json`.**
   A flag-matrix sweep of all 37 tools (#1112) found exactly one place where a
   competing stdout-format flag *beats* `--json`: `--export-patch` wins and
   stdout carries a YAML patch fragment, so `json.loads(stdout)` fails and a
   caller's `... --export-patch --json | jq` breaks.  Every other tool that owns
   a competing format flag (`alert_correlate`, `alert_quality`,
   `cardinality_forecasting`, `drift_detect`, `config_diff`, and
   `threshold_recommend --markdown` itself) lets `--json` win, so this is an
   outlier, not a convention.  It is deliberately **not** gated yet: two output
   formats on one stdout is a genuine contradiction and the resolution
   (fail-loud `EXIT_CALLER_ERROR` plus an envelope like `patch_config[bad-arguments]`, or an argparse
   mutually-exclusive group) is a caller-facing behaviour decision for the
   owner, not something this gate should decide by fiat.  Once decided, add the
   recipe with `expect_caller_error=True`.

FAILURES ARE EXPECTED (that is the point)
-----------------------------------------
This gate lands RED.  Each red (tool, mode) is a violator for the follow-up fix
wave; the failure message names the tool, the mode, and the first 200 characters
of the offending stdout.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

import pytest

# #2115: blind_spot_discovery 與 analyze_rule_pack_gaps（目錄模式）的值來自
# `da-guard served-values`；子行程經 `$DA_GUARD_BINARY` 找到本 repo 建出的 da-guard。
pytestmark = pytest.mark.usefixtures("da_guard_env")

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "scripts" / "tools"
OPS_DIR = TOOLS_DIR / "ops"
LINT_DIR = TOOLS_DIR / "lint"

# ── Real in-repo fixtures (all asserted to exist by test_fixture_paths_exist) ──
SEED_CONF_D = REPO_ROOT / "try-local" / "seed" / "conf.d"
EXPORTER_CONF_D = REPO_ROOT / "components" / "threshold-exporter" / "config" / "conf.d"
RULE_PACKS = REPO_ROOT / "rule-packs"
K8S_MONITORING = REPO_ROOT / "k8s" / "03-monitoring"
DASHBOARD_JSON = K8S_MONITORING / "shadow-monitoring-dashboard.json"
ALERTMANAGER_YML = REPO_ROOT / "try-local" / "alertmanager.yml"

FIXTURE_PATHS = [
    SEED_CONF_D, EXPORTER_CONF_D, RULE_PACKS, K8S_MONITORING,
    DASHBOARD_JSON, ALERTMANAGER_YML,
]

TIMEOUT_S = 90

#: check_exporter_queries derives names with query-exporter's own code. The
#: Python Tests job does not install it; the job that does runs this file's
#: check_exporter_queries cases with QUERY_EXPORTER_REQUIRED=1, under which a
#: missing package fails collection instead of taking the no-document side.
_QUERY_EXPORTER_INSTALLED = importlib.util.find_spec("query_exporter") is not None
if os.environ.get("QUERY_EXPORTER_REQUIRED") == "1" and not _QUERY_EXPORTER_INSTALLED:
    raise ImportError("QUERY_EXPORTER_REQUIRED=1 but query-exporter is not installed")
#: check_log_egress_policy renders the charts with helm; without it: rc 2, no document.
_HELM_ON_PATH = shutil.which("helm") is not None

# scripts/tools/_lib_exitcodes.py is the SSOT (0 = OK, 1 = VIOLATION,
# 2 = CALLER_ERROR); test_tool_exit_codes.py pins those values.
EXIT_CALLER_ERROR = 2


# ═══════════════════════════════════════════════════════════════════════════
# Scope discovery — mirrors collect_tools() in test_tool_exit_codes.py
# ═══════════════════════════════════════════════════════════════════════════
JSON_FLAG_RE = re.compile(r'"--json(?:-output)?"')


#: The directories whose JSON-flag tools are under this contract.
WALKED_DIRS = (TOOLS_DIR, OPS_DIR, LINT_DIR)


def collect_json_tools() -> dict[str, Path]:
    """Every tool that declares a `--json` / `--json-output` flag, as
    stem -> path relative to REPO_ROOT.

    ⛔ The top level of scripts/tools/ is walked too (#1772, mirroring #1642
    in test_tool_exit_codes.py::collect_tools). Before this, the population
    was ops/ ONLY, so ``scripts/tools/validate_all.py`` — the runner behind
    the required check ``Drift Detection (validate_all.py)`` — was never
    under this contract, and its ``--json`` stdout carried prose before or
    after the document on four of its tail flags without a test going red. The
    enumeration is the contract's reach, so it is derived from the
    directories, not from a list.

    ``scripts/tools/lint/`` joined in #4206 §4: a census of its JSON-flag
    tools found ``lint_tool_consistency --json`` exiting 0 with prose ahead
    of the document (#4513), which no static gate can see.

    Honest boundary: ``scripts/tools/dx/`` is NOT walked here. It has its
    own gate, ``tests/dx/test_dx_json_stdout_contract.py``, which asserts
    ``json.loads`` of the full stdout but not "non-empty iff a Report was
    returned" nor the crash path (#4206 §4).
    """
    out: dict[str, Path] = {}
    for d in WALKED_DIRS:
        for f in sorted(d.glob("*.py")):
            if f.name.startswith("_") or f.name == "__init__.py":
                continue
            if JSON_FLAG_RE.search(f.read_text(encoding="utf-8")):
                # Keyed by stem: two directories holding one name would
                # silently drop a tool from the contract.
                assert f.stem not in out, (
                    f"{f.stem}.py is in two walked directories: "
                    f"{out[f.stem]} and {f.relative_to(REPO_ROOT)}")
                out[f.stem] = f.relative_to(REPO_ROOT)
    return out


JSON_TOOL_PATHS = collect_json_tools()
JSON_TOOLS = sorted(JSON_TOOL_PATHS)


# ═══════════════════════════════════════════════════════════════════════════
# Stub server: Prometheus + Alertmanager + OPA + Pushgateway + tenant-api.
#
# Two personalities, selected by the BASE URL a recipe hands the tool:
#   http://host        → "reachable, but nothing matched"  (empty payloads)
#   http://host/rich   → non-empty payloads (drives happy paths past an
#                        early-return-on-no-data guard)
# ═══════════════════════════════════════════════════════════════════════════
_EMPTY_VECTOR = {"status": "success", "data": {"resultType": "vector", "result": []}}
_EMPTY_MATRIX = {"status": "success", "data": {"resultType": "matrix", "result": []}}

_RICH_VECTOR = {"status": "success", "data": {"resultType": "vector", "result": [
    {"metric": {"__name__": "up", "tenant": "tenant-one", "instance": "stub:9104",
                "job": "mysqld", "schema": "app"},
     "value": [1784034992.0, "1"]},
]}}
_RICH_MATRIX = {"status": "success", "data": {"resultType": "matrix", "result": [
    {"metric": {"tenant": "tenant-one", "instance": "stub:9104"},
     "values": [[1784034000.0, "10"], [1784037600.0, "12"]]},
]}}

_PLAIN_METRICS = (b"# HELP up Target up\n# TYPE up gauge\n"
                  b'mysql_up{instance="stub:9104"} 1\n')

# Go-runtime exposition, served under the `/soak` personality. This is what
# `dx/run_chaos_soak` scrapes: it parses only UNLABELLED samples whose name is
# in its own `TRACKED_METRICS`, aborts with rc=2 when the endpoint is
# unreachable, and warns when nothing tracked comes back — so the plain
# `/metrics` body above (mysql_*, and one of them labelled) reaches it as "no
# tracked metrics", not as a working target. The labelled `go_goroutines`
# sample is here on purpose: run_chaos_soak must skip it and take the
# unlabelled one, which is what a real Go binary exposes.
_GO_RUNTIME_METRICS = (
    b"# HELP go_goroutines Number of goroutines that currently exist.\n"
    b"# TYPE go_goroutines gauge\n"
    b'go_goroutines{ignored="labelled sample"} 999\n'
    b"go_goroutines 42\n"
    b"# TYPE go_memstats_sys_bytes gauge\n"
    b"go_memstats_sys_bytes 2.0971520e+07\n"
    b"go_memstats_alloc_bytes 3.145728e+06\n"
    b"go_memstats_heap_inuse_bytes 4.194304e+06\n"
    b"go_memstats_heap_idle_bytes 1.048576e+06\n"
    b"go_memstats_heap_released_bytes 524288\n"
    b"go_memstats_heap_objects 12345\n"
    b"# TYPE go_gc_duration_seconds summary\n"
    b'go_gc_duration_seconds{quantile="0"} 1.2e-05\n'
    b"go_gc_duration_seconds_count 7\n"
)


#: A mapping as migrate-rule writes it, whose alert the `/migration` stub
#: loads on both sides; every count and ALERTS query answers the /rich
#: vector on both, so a round is clean (#4227).
MIGRATION_MAPPING = (
    "tenant: tenant-one\nrules_file: r.yml\nrules:\n"
    "- {group: g, alert: StubAlert, selectors: [{legacy: up, pinned: 'up{tenant=\"tenant-one\"}'}]}\n")


def _stub_payload(path: str) -> tuple[int, bytes, str]:
    """(status, body, content_type) for a stubbed upstream path."""
    def j(obj):
        return 200, json.dumps(obj).encode(), "application/json"

    # `/migration`: the /rich answers, and the rules of validate's mapping
    # (`MIGRATION_MAPPING`) loaded on both sides (#4227).
    migration = path.startswith("/migration")
    if migration:
        path = "/rich" + (path[len("/migration"):] or "/")
    rich = path.startswith("/rich")
    if rich:
        path = path[len("/rich"):] or "/"
    # `/soak`: same server, Go-runtime `/metrics` body (dx/run_chaos_soak).
    soak = path.startswith("/soak")
    if soak:
        path = path[len("/soak"):] or "/"

    if path.startswith("/api/v1/query_range"):
        return j(_RICH_MATRIX if rich else _EMPTY_MATRIX)
    if path.startswith("/api/v1/query"):
        # A bare range-vector selector (`x[7d]`) evaluated at one instant
        # answers a matrix (threshold-recommend reads it as one, #3133);
        # every other instant query — `rate(x[5m])` included — a vector.
        from urllib.parse import parse_qs, urlsplit
        query = parse_qs(urlsplit(path).query).get("query", [""])[0]
        # ⚠️ A heuristic on the query text: a range selector followed by
        # `offset` / `@` would read as a vector. No tool sends one today.
        if query.rstrip().endswith("]"):
            return j(_RICH_MATRIX if rich else _EMPTY_MATRIX)
        return j(_RICH_VECTOR if rich else _EMPTY_VECTOR)
    if path.startswith("/api/v1/rules"):
        if migration:
            return j({"status": "success", "data": {"groups": [{
                "name": "g", "interval": 0.001, "rules": [
                    {"name": "StubAlert", "type": "alerting", "labels": {}},
                    {"name": "StubAlert", "type": "alerting",
                     "labels": {"tenant": "tenant-one", "da_migrated": "true"}}]}]}})
        return j({"status": "success", "data": {"groups": []}})
    if path.startswith("/api/v1/alerts"):
        return j({"status": "success", "data": {"alerts": []}})
    if path.startswith("/api/v1/targets"):
        return j({"status": "success",
                  "data": {"activeTargets": [], "droppedTargets": []}})
    if path.startswith("/api/v1/status/buildinfo"):
        return j({"status": "success", "data": {"version": "2.51.0"}})
    if path.startswith("/api/v1/status/config"):
        return j({"status": "success", "data": {"yaml": "global: {}\n"}})
    if path.startswith("/-/healthy") or path.startswith("/-/ready"):
        return 200, b"Healthy.\n", "text/plain"
    # Alertmanager v2
    if path.startswith("/api/v2/status"):
        return j({"cluster": {"status": "ready"},
                  "versionInfo": {"version": "0.27.0"},
                  "config": {"original": "route:\n  receiver: default\n"}})
    if path.startswith("/api/v2/alerts"):
        return j([])
    if path.startswith("/api/v2/silences"):
        return j([])
    # OPA REST. policy_opa_bridge asks for `.../<package>/violations`, whose
    # value OPA answers bare: an empty set is `{"result": []}`. (The old
    # package-level `{"violations": [], "allow": true}` stopped being a pass
    # in #2724 — an answer that is not the violations list is exit 2.)
    if path.startswith("/v1/data"):
        if path.rstrip("/").endswith("/violations"):
            return j({"result": []})
        return j({"result": {"violations": [], "allow": True}})
    # Pushgateway
    if path.startswith("/metrics/job"):
        return 200, b"", "text/plain"
    # Exporter /metrics scrape target (run_chaos_soak --target-url under the
    # `/soak` personality)
    if path.rstrip("/").endswith("/metrics"):
        body = _GO_RUNTIME_METRICS if soak else _PLAIN_METRICS
        return 200, body, "text/plain; version=0.0.4"
    return j({"status": "success", "data": {}})


STUB_HEADER = "X-Stub"


class _StubHandler(BaseHTTPRequestHandler):
    """Every response carries ``X-Stub: <pid>`` (#3939).

    It is set in ``end_headers`` rather than ``_respond`` so that the error
    replies ``http.server`` writes on its own (``send_error``) carry it too.
    When a tool reports an HTTP error from a stub URL, the header tells
    whether this process's stub answered or something else did on that
    port; ``_stub_upstream.diagnose`` reads it.
    """

    protocol_version = "HTTP/1.1"

    def end_headers(self):
        self.send_header(STUB_HEADER, str(os.getpid()))
        super().end_headers()

    def _respond(self):
        status, body, ctype = _stub_payload(self.path)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        self._respond()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self._respond()

    def do_DELETE(self):  # noqa: N802
        self._respond()

    def log_message(self, *args):  # silence per-request stderr noise
        pass


@pytest.fixture(scope="session")
def stub_url():
    """Base URL of the stubbed Prometheus/Alertmanager/OPA/Pushgateway."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


# ═══════════════════════════════════════════════════════════════════════════
# Fake kubectl — shadows the real binary on PATH.
#
# Two jobs at once:
#   1. makes the cluster-facing modes *testable* with no cluster, and
#   2. makes the mutating modes (`patch_config` apply, `cutover_tenant` apply)
#      *safe* to exercise: with the real binary shadowed there is no cluster to
#      reach, so no ConfigMap can be written by a test run.
# ═══════════════════════════════════════════════════════════════════════════
_FAKE_KUBECTL_PY = r'''
import json, os, sys

argv = sys.argv[1:]

# A recipe may replace the threshold-config JSON (FAKE_KUBECTL_CM), or make
# that read fail (FAKE_KUBECTL_CM == "fail").
if "get" in argv and "threshold-config" in argv and os.environ.get("FAKE_KUBECTL_CM"):
    if os.environ["FAKE_KUBECTL_CM"] == "fail":
        print("fake kubectl: connection refused", file=sys.stderr)
        sys.exit(1)
    print(os.environ["FAKE_KUBECTL_CM"])
    sys.exit(0)

# `kubectl get configmap threshold-config -n monitoring -o json` — patch_config,
# batch_diagnose tenant auto-discovery.
if "get" in argv and "threshold-config" in argv:
    print(json.dumps({
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"name": "threshold-config", "namespace": "monitoring",
                     "resourceVersion": "1"},
        "data": {
            "_defaults.yaml": (
                "defaults:\n  max_connections: '100'\n  slow_queries: '5'\n"
            ),
            "db-a.yaml": (
                "tenants:\n  db-a:\n    max_connections: '120'\n"
            ),
            "db-b.yaml": (
                "tenants:\n  db-b:\n    max_connections: '80'\n"
            ),
        },
    }))
    sys.exit(0)

# `kubectl get deployment threshold-exporter` — batch_diagnose reads the
# ConfigMaps its `config` volume mounts (#4477): the chart's default, the one
# ConfigMap above.
if "get" in argv and "deployment" in argv and "threshold-exporter" in argv:
    print(json.dumps({
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": "threshold-exporter", "namespace": "monitoring"},
        "spec": {"template": {"spec": {"volumes": [
            {"name": "config", "configMap": {"name": "threshold-config"}}]}}},
    }))
    sys.exit(0)

if argv and argv[0] == "version":
    print(json.dumps({"clientVersion": {"gitVersion": "v1.29.0"}}))
    sys.exit(0)

# Any other structured read: an empty, well-formed List.
if "-o" in argv and "json" in argv:
    print(json.dumps({"apiVersion": "v1", "kind": "List", "items": []}))
    sys.exit(0)

# Writes (patch / apply / create / delete) and jsonpath reads: succeed silently.
sys.exit(0)
'''


@pytest.fixture(scope="session")
def fake_kubectl_dir(tmp_path_factory) -> Path:
    """A directory holding a fake `kubectl`, to be prepended to PATH.

    Ships both a POSIX launcher (extensionless, +x — Linux CI) and a `.bat`
    (Windows resolves it via PATHEXT), so the same fixture works on both.
    """
    d = tmp_path_factory.mktemp("fake_bin")
    impl = d / "fake_kubectl.py"
    impl.write_text(_FAKE_KUBECTL_PY, encoding="utf-8")

    posix = d / "kubectl"
    posix.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{impl}" "$@"\n',
        encoding="utf-8", newline="\n",
    )
    posix.chmod(0o755)

    (d / "kubectl.bat").write_text(
        f'@echo off\r\n"{sys.executable}" "{impl}" %*\r\n', encoding="utf-8",
    )
    return d


@pytest.fixture(scope="session")
def sandbox_repo(tmp_path_factory) -> Path:
    """A throwaway copy of `scripts/tools/` + `rule-packs/`.

    `threshold_recommend --generate-observed-map` writes to the *tracked* file
    `scripts/tools/ops/metric_observed_map.yaml` (path derived from `__file__`,
    with no CLI override).  Running it against the real tree would mutate the
    repo, so that one recipe runs from this copy instead.

    ⛔ The copy keeps the `scripts/tools` + `rule-packs/` shape: the tool FINDS
    `rule-packs/` under the root of the `scripts/tools` it sits in (#1501 no
    level counting, #2845 no marker), and without it the run correctly refuses
    with rc 2 ("no rule packs reachable") rather than regenerating from nothing.
    """
    root = tmp_path_factory.mktemp("sandbox_repo")
    shutil.copytree(REPO_ROOT / "scripts" / "tools", root / "scripts" / "tools")
    shutil.copytree(RULE_PACKS, root / "rule-packs")
    return root


# ═══════════════════════════════════════════════════════════════════════════
# Input-file builders (schemas reverse-engineered from each tool's loader)
# ═══════════════════════════════════════════════════════════════════════════
def _write(p: Path, text: str) -> str:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return str(p)


def _readiness_json(tmp: Path) -> str:
    # Required fields per cutover_tenant.load_cutover_readiness(): omitting any
    # of them diverts the tool onto its `load_readiness` caller-error path.
    # #4227: the fields are `_lib_shadow_report.READINESS_FIELDS`.
    return _write(tmp / "cutover-readiness.json", json.dumps({
        "ready": True,
        "timestamp": "2026-07-14T00:00:00Z",
        "tenant": "tenant-one",
        "round_count": 5,
        "stability_window": 5,
        "clean_rounds": 5,
        "last_round": {},
        "recommendation": "Safe to cutover",
    }))


def _cutover_confd(tmp: Path) -> str:
    """#4227: the conf.d cutover writes `_routing_migrated: active` into —
    tenant-one's own file, in the test's own directory (apply writes it)."""
    _write(tmp / "cutover-conf.d" / "tenant-one.yaml",
           'tenants:\n  tenant-one:\n    mysql_connections: "70"\n')
    return str(tmp / "cutover-conf.d")


def _policy_file(tmp: Path) -> str:
    """A standalone Policy-as-Code doc in the shape `--policy` expects.

    NB the repo's `examples/_domain_policy.yaml` is a *different* schema
    (`domain_policies:`), so it cannot stand in here.
    """
    return _write(tmp / "policy.yaml", (
        "policies:\n"
        "  - name: metadata-owner-required\n"
        "    description: every tenant must declare an owner\n"
        "    target: _metadata.owner\n"
        "    operator: required\n"
        "    severity: error\n"
    ))


def _confd_with_webhook(tmp: Path, stub: str) -> str:
    """A conf.d whose only receiver is a webhook pointed at the stub server.

    Lets `notification_tester` run its LIVE send path without touching a real
    Slack/PagerDuty endpoint.
    """
    d = tmp / "confd_webhook"
    # A number, not '100': a root default the exporter cannot serve is a tree
    # no conf.d tool reads (#3206), and that is not what this fixture is for.
    _write(d / "_defaults.yaml", "defaults:\n  mysql_connection_usage_percent: 100\n")
    _write(d / "tenant-one.yaml",
           "tenants:\n"
           "  tenant-one:\n"
           "    mysql_connection_usage_percent: '50'\n"
           "    _routing:\n"
           "      receiver:\n"
           "        type: \"webhook\"\n"
           f"        url: \"{stub}/hook\"\n")
    return str(d)


def _silences_json(tmp: Path) -> str:
    return _write(tmp / "silences.json", json.dumps([{
        "id": "stub-1",
        "status": {"state": "active"},
        "matchers": [{"name": "alertname", "value": "GoneAlert",
                      "isRegex": False, "isEqual": True}],
        "createdBy": "gate", "comment": "orphan probe",
        "startsAt": "2026-01-01T00:00:00Z", "endsAt": "2030-01-01T00:00:00Z",
    }]))


def _runtime_rules_json(tmp: Path) -> str:
    return _write(tmp / "runtime-rules.json", json.dumps(
        {"status": "success", "data": {"groups": []}}))


def _mapping_yaml(tmp: Path) -> str:
    # #4227: a mapping as migrate-rule writes it.
    return _write(tmp / "mapping.yaml",
                  "tenant: tenant-one\nrules_file: r.yml\nrules:\n"
                  "- {group: g, alert: A, selectors: [{legacy: m, pinned: 'm{tenant=\"tenant-one\"}'}]}\n")


def _report_csv(tmp: Path) -> str:
    # #3662: a report as `validate` writes it (`_lib_shadow_report`'s header).
    return _write(tmp / "validation-report.csv",
                  "Kind,Rule,Tenant,State,Labels,Legacy,Migrated,Status,Timestamp\n"
                  "alert,A,tenant-one,firing,{},1,1,match,2026-01-01 00:00:00\n")


def _alerts_json(tmp: Path) -> str:
    return _write(tmp / "alerts.json", json.dumps([]))


def _empty_dir(tmp: Path, name: str) -> str:
    d = tmp / name
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _no_tenant_confd(tmp: Path) -> str:
    d = Path(_empty_dir(tmp, "no_tenant_confd"))
    (d / "_defaults.yaml").write_text("defaults:\n  mysql_connection_usage_percent: 80\n", encoding="utf-8")
    return str(d)


def _confd_the_exporter_drops(tmp: Path) -> str:
    d = Path(_no_tenant_confd(tmp))
    (d / "_platform.yaml").write_text("tenants:\n  tenant-b: 3\n", encoding="utf-8")
    return str(d)


def _out(tmp: Path, name: str) -> str:
    return str(tmp / name)


# ═══════════════════════════════════════════════════════════════════════════
# Recipes: one per (tool, mode) — i.e. per distinct terminal path.
# ═══════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class Recipe:
    tool: str
    mode: str
    build: Callable[[Path, str], list[str]]   # (tmp_path, stub_url) -> argv tail
    sandbox: bool = False                     # run from the sandbox_repo copy
    needs_kubectl: bool = False               # relies on the fake-kubectl shim
    # An invocation the tool must REJECT: exit EXIT_CALLER_ERROR.
    expect_caller_error: bool = False
    # #3558: whether this path carries a document — the tool returns a
    # Report (stdout: exactly one JSON document) — or not (stdout empty: a
    # caller error the library ends, `die_caller_error` / `CallerError` /
    # `sys.exit(2)`). Pinned per recipe, so a path cannot drift from one
    # side to the other unseen.
    expect_document: bool = True
    # OPTIONAL payload assertion, run after the document parses. Returns a
    # reason string when the document is wrong, or None when it is fine.
    #
    # Why this exists (#1112, CodeRabbit): `json.loads(stdout)` proves the tool
    # emitted ONE well-formed document — it does NOT prove it emitted the
    # RIGHT one. `migrate_to_operator --checklist-only --dry-run --json` served
    # a perfectly valid *empty CRD preview* with no `checklist` field at all,
    # and this gate stayed green: the caller asked for a checklist and silently
    # got something else. Use `doc_check` on any mode whose *identity* is
    # observable in the payload (a discriminator field, a must-not-be-empty
    # field) — especially where two modes are COMBINED and one could swallow
    # the other. Keep it about mode identity, not report content (see SCOPE §3).
    doc_check: Callable[[object], str | None] | None = None
    # OPTIONAL value of FAKE_KUBECTL_CM for this recipe (see _FAKE_KUBECTL_PY).
    fake_cm: str | None = None
    # OPTIONAL environment overrides, e.g. a `DA_GUARD_BINARY` that names no
    # file (#3115: the shared decorators' rc 2 paths).
    env: tuple[tuple[str, str], ...] = ()
    # OPTIONAL: run from a PRIVATE copy of `scripts/tools` + `rule-packs/`
    # that this callable breaks first — for an input the tool derives from
    # its own location (the observed-map, #3115). Not the shared
    # `sandbox_repo`: a recipe there regenerates that very file.
    private_tree: Callable[[Path], None] | None = None

    @property
    def id(self) -> str:
        return f"{self.tool}[{self.mode}]"


_PC_DIFF = ["tenant-x", "cpu", "1", "--diff", "--json"]


def _status_doc(status: str) -> Callable[[object], str | None]:
    """A document whose `status` discriminator is `status`."""
    def check(doc: object) -> str | None:
        if not isinstance(doc, dict):
            return f"expected a JSON object, got {type(doc).__name__}"
        if doc.get("status") != status:
            return f"status must be {status!r}, got {doc.get('status')!r}"
        return None
    return check


def _checklist_doc(doc: object) -> str | None:
    """`--checklist-only` must serve THE CHECKLIST, whatever else is combined with it.

    Pins the payload identity that plain `json.loads` cannot: the mode's
    discriminator, and the one field the mode exists to produce.
    """
    if not isinstance(doc, dict):
        return f"expected a JSON object, got {type(doc).__name__}"
    if "metadata" in doc and "checklist" not in doc:
        return ("this is the DRY-RUN CRD-preview document, not the checklist "
                "document — `--checklist-only` fell through to the dry-run branch")
    if doc.get("status") != "checklist_only":
        return f"status must be 'checklist_only', got {doc.get('status')!r}"
    checklist = doc.get("checklist")
    if not isinstance(checklist, str) or not checklist.strip():
        return ("the `checklist` field is missing/empty — `--checklist-only` "
                "served a document WITHOUT the checklist the caller asked for")
    return None


def _kustomization_doc(doc: object) -> str | None:
    """`--kustomize` must put the kustomization INSIDE the one document.

    The pre-#1112 shape emitted it as a second `---`-separated YAML/JSON blob.
    Combined with `--dry-run` (a combination no recipe drove before) the
    kustomization could just as easily have been dropped on the floor: the
    document would still parse, and a `json.loads`-only assertion would still
    be green. So assert it is actually THERE and counted.
    """
    if not isinstance(doc, dict):
        return f"expected a JSON object, got {type(doc).__name__}"
    if set(doc) != {"crds", "kustomization", "summary"}:
        return f"top-level keys must be {{crds, kustomization, summary}}, got {sorted(doc)}"
    kust = doc.get("kustomization")
    if not isinstance(kust, dict) or kust.get("kind") != "Kustomization":
        return ("`--kustomize` was passed but the `kustomization` field is not a "
                f"Kustomization object (got {kust!r}) — it was dropped, not embedded")
    if doc.get("summary", {}).get("kustomization") != 1:
        return "summary.kustomization must count the kustomization (1)"
    return None


def _opa_input_doc(doc: object) -> str | None:
    """`--dry-run` OUTRANKS `--opa-url`: the document is the OPA *input*, not a report.

    Pins a PRECEDENCE that is currently implicit. Both flags are accepted
    together and each selects a different payload (input document vs evaluation
    report), so one necessarily wins. Here dry-run winning is correct by design
    — dry-run means "show me what you WOULD send to that OPA" — but nothing
    codified it, so a refactor could silently flip it and start firing real OPA
    queries at a caller who asked for a dry run.
    """
    if not isinstance(doc, dict):
        return f"expected a JSON object, got {type(doc).__name__}"
    if "violations" in doc or "tenants_evaluated" in doc:
        return ("this is the OPA evaluation REPORT — `--dry-run` must outrank "
                "`--opa-url` and emit the OPA input document instead (no query sent)")
    if "platform_version" not in doc or "tenants" not in doc:
        return f"expected the OPA input document (platform_version/tenants), got {sorted(doc)}"
    return None


def _explicit_empty_doc(doc: object) -> str | None:
    """`--only X --skip X` is the explicit-empty run set: no child check runs.

    The document must say so (total 0, no results) rather than be the
    "ran everything" document an empty selection once meant (#1620).
    """
    if not isinstance(doc, dict):
        return f"expected a JSON object, got {type(doc).__name__}"
    if doc.get("total") != 0:
        return f"total must be 0 for an explicit-empty run set, got {doc.get('total')!r}"
    if doc.get("results") != {}:
        return f"results must be empty, got {sorted(doc.get('results') or {})}"
    return None


def _one_check_doc(doc: object) -> str | None:
    """`--only repo_name` ran exactly that check and the document names it."""
    if not isinstance(doc, dict):
        return f"expected a JSON object, got {type(doc).__name__}"
    results = doc.get("results")
    if not isinstance(results, dict) or "repo_name" not in results:
        return f"results must contain `repo_name`, got {sorted(results or {})}"
    return None


# ── validate_config --json entry-key contract (#1653) ─────────────────────
# The ONE definition of the contract documented in docs/cli-reference.md
# (and .en.md), `#### validate-config` → "JSON output". The document is a list
# of rows; every row carries the required keys, and may carry only keys from
# the optional set (each with its own appearance condition, see the docs).
# ⛔ Adding a key to `print_report` without adding it here (and to both doc
# tables) is a contract change, and this is where it goes red.
VALIDATE_CONFIG_REQUIRED_KEYS = frozenset(
    {"check", "status", "details", "caller_error"})
VALIDATE_CONFIG_OPTIONAL_KEYS = frozenset({
    "unusable_files",           # yaml_syntax only, and only when non-empty
    "skipped_unusable_files",   # rows that read --config-dir while a file was unreadable
    "skipped_nested_files",     # rows whose flat reader skipped subdirectory files
    "suggested_action",         # status != pass (always paired with docs_link)
    "docs_link",
})
# Optional keys a recipe's fixture is BUILT to make appear. Without these, the
# "extra ⊆ optional" half of the check is vacuous for every key no recipe ever
# produces — a renamed `unusable_files` would simply never be seen.
_VC_BROKEN_MUST_SEE = frozenset(
    {"unusable_files", "skipped_unusable_files", "suggested_action", "docs_link"})
_VC_NESTED_MUST_SEE = frozenset({"skipped_nested_files"})


def _validate_config_doc(
    must_see: frozenset[str] = frozenset(),
    only_check: str | None = None,
) -> Callable[[object], str | None]:
    """A validate_config document honouring the documented entry-key contract.

    ``must_see``: optional keys that must appear on at least one row (anti-
    vacuity). ``only_check``: the document must be exactly one row with this
    ``check`` and ``caller_error: true`` (the early-exit shape).
    """
    def check(doc: object) -> str | None:
        if not isinstance(doc, list) or not doc:
            return f"expected a non-empty JSON list of rows, got {doc!r:.100}"
        seen: set[str] = set()
        for i, entry in enumerate(doc):
            if not isinstance(entry, dict):
                return f"row {i} is not an object: {entry!r:.80}"
            keys = set(entry)
            missing = VALIDATE_CONFIG_REQUIRED_KEYS - keys
            if missing:
                return f"row {i} ({entry.get('check')!r}) lacks required key(s) {sorted(missing)}"
            undeclared = keys - VALIDATE_CONFIG_REQUIRED_KEYS - VALIDATE_CONFIG_OPTIONAL_KEYS
            if undeclared:
                return (f"row {i} ({entry.get('check')!r}) carries undeclared key(s) "
                        f"{sorted(undeclared)} — document them (docs/cli-reference "
                        f"`validate-config`) and add them to VALIDATE_CONFIG_OPTIONAL_KEYS")
            seen |= keys
        unseen = must_see - seen
        if unseen:
            return (f"optional key(s) {sorted(unseen)} appeared on NO row, though this "
                    f"recipe's input is built to produce them (renamed or dropped?)")
        if only_check is not None:
            got = [(e.get("check"), e.get("caller_error")) for e in doc]
            if got != [(only_check, True)]:
                return f"expected exactly one ({only_check!r}, caller_error=True) row, got {got}"
        return None
    return check


def _confd_copy(tmp: Path, name: str) -> Path:
    """A private copy of the seed conf.d, safe to break."""
    d = tmp / name
    shutil.copytree(SEED_CONF_D, d)
    return d


def _confd_with_broken_yaml(tmp: Path) -> str:
    """Seed conf.d plus one unparseable file: drives `unusable_files` et al."""
    d = _confd_copy(tmp, "confd_broken")
    _write(d / "zz-broken.yaml", "tenants:\n  x: [\n")
    return str(d)


def _confd_with_nested_tenant(tmp: Path) -> str:
    """Seed conf.d with one tenant file moved into a subdirectory.

    Plus a nested `_defaults.yaml`: since #2326 the routing rows (schema /
    routes) read the tree, so the flat reader left to put
    `skipped_nested_files` on a row is `policy_dsl`'s root-carrier lookup,
    and what it skips is a nested defaults carrier. The file is picked, not
    named, so no tenant id is spelled here.
    """
    d = _confd_copy(tmp, "confd_nested")
    tenant = sorted(p for p in d.glob("*.yaml") if not p.name.startswith("_"))[0]
    (d / "sub").mkdir()
    tenant.rename(d / "sub" / tenant.name)
    _write(d / "sub" / "_defaults.yaml", "defaults: {}\n")
    return str(d)


# #3115: inputs for the named rc-2 exits of the shared decorators. Each recipe
# below expects rc 2 AND exactly one envelope naming the reason — the
# library prints it (`_lib_exitcodes`), so a tool that stops arming, or a
# decorator that stops naming its reason, turns its recipe red.
_MISSING_DA_GUARD = (("DA_GUARD_BINARY", "/nonexistent/da-guard"),)


def _registry_without_blockers(tmp: Path) -> str:
    f = tmp / "threshold-registry.yaml"
    f.write_text("keys: {}\n", encoding="utf-8")
    return str(f)


def _broken_yaml_file(tmp: Path) -> str:
    return _write(tmp / "broken.yml", "route:\n  receiver: [\n")


def _path_under_a_file(tmp: Path) -> str:
    """An output path whose parent is a regular file: no directory can exist there."""
    _write(tmp / "a_file", "")
    return str(tmp / "a_file" / "sub")


def _break_observed_map(root: Path) -> None:
    _write(root / "scripts" / "tools" / "ops" / "metric_observed_map.yaml", "keys: [\n")


R = Recipe
RECIPES: list[Recipe] = [
    # ── alert_correlate ────────────────────────────────────────────────────
    R("alert_correlate", "prometheus",
      lambda t, s: ["--prometheus", s, "--json"]),
    R("alert_correlate", "input-file",
      lambda t, s: ["--input", _alerts_json(t), "--json"]),

    # ── alert_quality ──────────────────────────────────────────────────────
    R("alert_quality", "prometheus",
      lambda t, s: ["--prometheus", s, "--json"]),  # #3212: no --alertmanager
    # #3065: a failed ALERTS query used to read as "nothing fired" (rc 0
    # under --ci). It is a caller error now, and still one document.
    R("alert_quality",
      "prometheus-query-error",
      lambda t, s: ["--prometheus", "http://127.0.0.1:1", "--json"],
      expect_caller_error=True,
      expect_document=False),
    # #3115: a hand-written `sys.exit(2)` after the arguments are accepted —
    # no named reason, but still one envelope (from `_lib_exitcodes.run`).
    R("alert_quality", "invalid-period",
      lambda t, s: ["--prometheus", "http://127.0.0.1:1", "--period", "bogus", "--json"],
      expect_caller_error=True, expect_document=False),

    # ── analyze_rule_pack_gaps ─────────────────────────────────────────────
    R("analyze_rule_pack_gaps", "config-dir",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--json"]),
    R("analyze_rule_pack_gaps", "output-file",
      lambda t, s: ["--config-dir", str(SEED_CONF_D),
                    "--output", _out(t, "gaps.json"), "--json"]),

    # ── assemble_config_dir ────────────────────────────────────────────────
    R("assemble_config_dir", "check",
      lambda t, s: ["--sources", str(SEED_CONF_D), "--check", "--json"]),
    R("assemble_config_dir", "assemble",
      lambda t, s: ["--sources", str(SEED_CONF_D),
                    "--output", _out(t, "assembled"), "--json"]),
    # COMBINATION recipe (#1112 flag-matrix sweep): `--check` returns before
    # anything is assembled, so `--manifest` used to be silently ignored and
    # the pair answered rc 0 (#1828). It is refused now — rc 2, and the
    # rejection still emits exactly one document naming why. (`--validate`,
    # the other such flag, was removed in #3206.)
    R("assemble_config_dir",
      "check-manifest",
      lambda t, s: ["--sources", str(SEED_CONF_D), "--check",
                    "--manifest", _out(t, "m.json"), "--json"],
      expect_caller_error=True,
      expect_document=False),
    # #1829: `--manifest` alone (no `--sources`) has no load path to take.
    R("assemble_config_dir",
      "manifest-without-sources",
      lambda t, s: ["--manifest", _out(t, "m.json"),
                    "--output", _out(t, "assembled"), "--json"],
      expect_caller_error=True,
      expect_document=False),
    # #3115: `exit_on_output_write_error` — the output cannot be created.
    R("assemble_config_dir", "output-unwritable",
      lambda t, s: ["--sources", str(SEED_CONF_D), "--output", _path_under_a_file(t), "--json"],
      expect_caller_error=True, expect_document=False),

    # ── backtest_threshold  (⚠ known multi-mode trap) ──────────────────────
    # #3017: a key a shipped alert compares, so Prometheus is really asked
    # (an unmapped key is listed not_backtested without a query).
    R("backtest_threshold", "single-tenant",
      lambda t, s: ["--tenant", "tenant-one", "--metric", "mysql_connection_usage_percent",
                    "--old-value", "100", "--new-value", "150",
                    "--prometheus", s, "--json"],
      doc_check=lambda d: None if [(c["status"], c.get("query")) for c in d["changes"]] == [
          ("no_data", 'tenant:mysql_connection_usage:percent{tenant="tenant-one"}')]
      else f"expected one queried no_data change, got {d['changes']!r}"),
    R("backtest_threshold", "skip-if-unavailable",
      lambda t, s: ["--tenant", "tenant-one", "--metric", "max_connections",
                    "--old-value", "100", "--new-value", "150",
                    # deliberately unreachable: port 1 is never listening
                    "--prometheus", "http://127.0.0.1:1",
                    "--skip-if-unavailable", "--json"]),
    R("backtest_threshold", "no-changes",
      lambda t, s: ["--config-dir", str(SEED_CONF_D),
                    "--baseline", str(SEED_CONF_D),   # identical => zero changes
                    "--prometheus", s, "--json"]),
    # #3059: the three rc 2 paths that printed nothing under `--json`; the
    # two argument errors come before the Prometheus check, so
    # `--skip-if-unavailable` cannot turn them into a skip.
    R("backtest_threshold",
      "prometheus-unreachable",
      lambda t, s: ["--tenant", "tenant-one", "--metric", "mysql_connection_usage_percent",
                    "--old-value", "100", "--new-value", "150",
                    "--prometheus", "http://127.0.0.1:1", "--json"],
      expect_caller_error=True,
      expect_document=False),
    R("backtest_threshold",
      "tenant-args-missing",
      lambda t, s: ["--tenant", "tenant-one", "--prometheus", "http://127.0.0.1:1",
                    "--skip-if-unavailable", "--json"],
      expect_caller_error=True,
      expect_document=False),
    R("backtest_threshold",
      "invalid-tenant-id",
      lambda t, s: ["--tenant", 'a"b', "--metric", "mysql_connection_usage_percent",
                    "--old-value", "70", "--new-value", "50",
                    "--prometheus", "http://127.0.0.1:1", "--skip-if-unavailable", "--json"],
      expect_caller_error=True,
      expect_document=False),
    R("backtest_threshold",
      "no-change-source",
      lambda t, s: ["--prometheus", "http://127.0.0.1:1",
                    "--skip-if-unavailable", "--json"],
      expect_caller_error=True,
      expect_document=False),
    # #3089: an output path that cannot be written is found BEFORE the
    # Prometheus check, so `--skip-if-unavailable` does not print a
    # `skipped` envelope next to rc 2; the parent here does not exist.
    R("backtest_threshold",
      "output-unwritable",
      lambda t, s: ["--tenant", "tenant-one", "--metric", "mysql_connection_usage_percent",
                    "--old-value", "100", "--new-value", "150",
                    "--prometheus", "http://127.0.0.1:1", "--skip-if-unavailable",
                    "-o", _out(t, "absent/backtest.json"), "--json"],
      expect_caller_error=True,
      expect_document=False),

    # ── batch_diagnose  (⚠ known multi-mode trap) ──────────────────────────
    # #1525: every mode reads the ConfigMap (the fake kubectl's db-a / db-b).
    R("batch_diagnose", "dry-run",
      lambda t, s: ["--tenants", "db-a,db-b", "--dry-run", "--json"], needs_kubectl=True),
    R("batch_diagnose", "run",
      lambda t, s: ["--tenants", "db-a,db-b",
                    "--prometheus", s, "--json"], needs_kubectl=True),
    R("batch_diagnose", "autodiscover",
      lambda t, s: ["--prometheus", s, "--json"], needs_kubectl=True),   # tenants from the ConfigMap
    R("batch_diagnose", "tenant-not-found",
      lambda t, s: ["--tenants", "db-a,no-such-tenant", "--prometheus", s, "--json"],
      needs_kubectl=True, expect_caller_error=True,
      expect_document=False),

    # ── blind_spot_discovery  (--json-output spelling) ─────────────────────
    R("blind_spot_discovery", "scan",
      lambda t, s: ["--prometheus", s, "--config-dir", str(SEED_CONF_D),
                    "--json-output"]),

    # ── byo_check ──────────────────────────────────────────────────────────
    R("byo_check", "prometheus",
      lambda t, s: ["prometheus", "--prometheus", s, "--json"]),
    R("byo_check", "alertmanager",
      lambda t, s: ["alertmanager", "--alertmanager", s, "--json"]),
    R("byo_check", "all",
      lambda t, s: ["all", "--prometheus", s, "--alertmanager", s, "--json"]),

    # ── cardinality_forecasting ────────────────────────────────────────────
    # #3617: no cardinality data is rc 2 with no document; the forecast
    # itself is driven on the rich payloads.
    R("cardinality_forecasting", "no-data",
      lambda t, s: ["--prometheus", s, "--json"],
      expect_caller_error=True, expect_document=False),
    R("cardinality_forecasting", "forecast",
      lambda t, s: ["--prometheus", s + "/rich", "--json"]),
    # #3065: a failed query is told apart from "no data" (no_cardinality_data).
    R("cardinality_forecasting",
      "prometheus-query-error",
      lambda t, s: ["--prometheus", "http://127.0.0.1:1", "--json"],
      expect_caller_error=True,
      expect_document=False),

    # ── check_alert ────────────────────────────────────────────────────────
    R("check_alert", "query",
      lambda t, s: ["HighConnectionCount", "tenant-one", "--prometheus", s, "--json"]),

    # ── config_diff  (--json-output spelling) ──────────────────────────────
    R("config_diff", "json-output",
      lambda t, s: ["--old-dir", str(SEED_CONF_D), "--new-dir", str(EXPORTER_CONF_D),
                    "--json-output"]),
    R("config_diff", "format-json-empty-diff",
      lambda t, s: ["--old-dir", str(SEED_CONF_D), "--new-dir", str(SEED_CONF_D),
                    "--format", "json"]),

    # ── cutover_tenant  (--json-output spelling; confirmed violator) ───────
    R("cutover_tenant", "dry-run",
      lambda t, s: ["--readiness-json", _readiness_json(t), "--tenant", "tenant-one",
                    "--config-dir", _cutover_confd(t),
                    "--prometheus", s, "--dry-run", "--json-output"]),
    R("cutover_tenant", "apply",
      lambda t, s: ["--readiness-json", _readiness_json(t), "--tenant", "tenant-one",
                    "--config-dir", _cutover_confd(t),
                    "--prometheus", s, "--json-output"], needs_kubectl=True),

    # ── diagnose ───────────────────────────────────────────────────────────
    R("diagnose", "basic",
      lambda t, s: ["tenant-one", "--prometheus", s, "--json"]),
    R("diagnose", "show-inheritance",
      lambda t, s: ["db-demo", "--prometheus", s, "--config-dir", str(SEED_CONF_D),
                    "--show-inheritance", "--json"]),
    # #3115: `exit_on_served_values_error` — da-guard is not there.
    R("diagnose", "served-values-unavailable",
      lambda t, s: ["tenant-one", "--config-dir", str(SEED_CONF_D),
                    "--prometheus", "http://127.0.0.1:1", "--json"],
      env=_MISSING_DA_GUARD, expect_caller_error=True,
      expect_document=False),
    # #1524: a given --config-dir that is not there, or a tree without the
    # tenant — once an `{"error": ...}` object and rc 0.
    R("diagnose", "config-dir-missing",
      lambda t, s: ["db-demo", "--config-dir", str(t / "no-such-conf.d"),
                    "--show-inheritance", "--json"],
      expect_caller_error=True, expect_document=False),
    R("diagnose", "tenant-not-found",
      lambda t, s: ["no-such-tenant", "--config-dir", str(SEED_CONF_D),
                    "--show-inheritance", "--json"],
      expect_caller_error=True, expect_document=False),

    # ── drift_detect ───────────────────────────────────────────────────────
    R("drift_detect", "configmap",
      lambda t, s: ["--dirs", f"{SEED_CONF_D},{EXPORTER_CONF_D}",
                    "--mode", "configmap", "--json"]),
    R("drift_detect", "operator",
      lambda t, s: ["--dirs", str(SEED_CONF_D), "--mode", "operator", "--json"], needs_kubectl=True),

    # ── explain_route ──────────────────────────────────────────────────────
    R("explain_route", "all-tenants",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--json"]),
    # #3431: a --tenant the tree does not declare — once `[]` and rc 0.
    R("explain_route", "tenant-not-found",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--tenant", "no-such-tenant", "--json"],
      expect_caller_error=True, expect_document=False),
    R("explain_route", "trace",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--tenant", "db-demo",
                    "--trace", "--alertname", "HighConnectionCount",
                    "--severity", "critical", "--json"]),
    R("explain_route", "trace-label",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--tenant", "db-demo",
                    "--trace", "--alertname", "HighConnectionCount",
                    "--label", "metric_group=connections",
                    "--label", "team=dba", "--json"]),

    # ── federation_check ───────────────────────────────────────────────────
    R("federation_check", "edge",
      lambda t, s: ["edge", "--prometheus", s, "--json"]),
    R("federation_check", "central",
      lambda t, s: ["central", "--prometheus", s, "--json"]),
    R("federation_check", "e2e",
      lambda t, s: ["e2e", "--prometheus", s, "--edge-urls", s, "--json"]),

    # ── generate_rule_pack_split ───────────────────────────────────────────
    R("generate_rule_pack_split", "dry-run",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS), "--dry-run", "--json"]),
    R("generate_rule_pack_split", "write",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS),
                    "--output-dir", _out(t, "split"), "--json"]),

    # ── gitops_check ───────────────────────────────────────────────────────
    R("gitops_check", "local",
      lambda t, s: ["local", "--dir", str(SEED_CONF_D), "--json"]),

    # ── grafana_import ─────────────────────────────────────────────────────
    R("grafana_import", "dry-run",
      lambda t, s: ["--dashboard", str(DASHBOARD_JSON), "--dry-run", "--json"]),
    # #3276: the shared caller-path judgement's reason (was the generic one).
    R("grafana_import", "dashboard-dir-missing",
      lambda t, s: ["--dashboard-dir", _out(t, "absent"), "--json"],
      expect_caller_error=True, expect_document=False),
    R("grafana_import", "verify", lambda t, s: ["--verify", "--json"], needs_kubectl=True),
    # COMBINATION recipe (#1112 flag-matrix sweep): `--dry-run` + `--verify`.
    # `--verify` wins; it is read-only, so nothing is lost by `--dry-run` being
    # vacuous here — but the combined path is a distinct branch and must still
    # emit exactly one document.
    R("grafana_import", "dry-run-verify",
      lambda t, s: ["--dashboard", str(DASHBOARD_JSON), "--dry-run", "--verify", "--json"],
      needs_kubectl=True),

    # ── migrate_to_operator  (⚠ known multi-mode trap) ─────────────────────
    R("migrate_to_operator", "dry-run",
      lambda t, s: ["--source-dir", str(K8S_MONITORING),
                    "--output-dir", _out(t, "crds"), "--dry-run", "--json"]),
    R("migrate_to_operator", "checklist-only",
      lambda t, s: ["--source-dir", str(K8S_MONITORING),
                    "--output-dir", _out(t, "crds2"), "--checklist-only", "--json"],
      doc_check=_checklist_doc),
    # THE COMBINATION RECIPE (#1112, CodeRabbit). The two mode flags above are
    # orthogonal, not mutually exclusive — argparse accepts both — and the
    # recipe table originally tested them only in isolation. Combined, the tool
    # served an empty CRD preview and dropped the checklist entirely; valid
    # JSON, so a `json.loads`-only assertion could never see it. Hence
    # `doc_check`: this recipe is worthless without it.
    R("migrate_to_operator", "checklist-only-dry-run",
      lambda t, s: ["--source-dir", str(K8S_MONITORING),
                    "--output-dir", _out(t, "crds2b"),
                    "--checklist-only", "--dry-run", "--json"],
      doc_check=_checklist_doc),
    R("migrate_to_operator", "write",
      lambda t, s: ["--source-dir", str(K8S_MONITORING),
                    "--output-dir", _out(t, "crds3"), "--json"]),

    # ── notification_tester ────────────────────────────────────────────────
    R("notification_tester", "dry-run",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--dry-run", "--json"]),
    R("notification_tester", "live-send",
      lambda t, s: ["--config-dir", _confd_with_webhook(t, s), "--json"]),

    # ── onboard_platform ───────────────────────────────────────────────────
    R("onboard_platform", "dry-run",
      lambda t, s: ["--alertmanager-config", str(ALERTMANAGER_YML),
                    "-o", _out(t, "onboard"), "--dry-run", "--json"]),
    R("onboard_platform", "write",
      lambda t, s: ["--alertmanager-config", str(ALERTMANAGER_YML),
                    "-o", _out(t, "onboard2"), "--json"]),
    # #3115: `exit_on_yaml_file_error` — an input YAML that does not parse.
    R("onboard_platform", "unreadable-yaml",
      lambda t, s: ["--alertmanager-config", _broken_yaml_file(t),
                    "-o", _out(t, "onboard3"), "--dry-run", "--json"],
      expect_caller_error=True, expect_document=False),
    # #3115 review: no phase input at all — the help text is prose, so under
    # --json it goes to stderr and stdout keeps the one envelope.
    R("onboard_platform", "no-inputs",
      lambda t, s: ["-o", _out(t, "onboard4"), "--json"],
      expect_caller_error=True, expect_document=False),

    # ── operator_check ─────────────────────────────────────────────────────
    R("operator_check", "check",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS), "--json"], needs_kubectl=True),
    R("operator_check", "with-target-health",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS),
                    "--prometheus", s, "--json"], needs_kubectl=True),

    # ── operator_generate  (⚠ known multi-mode trap: kustomize branch) ─────
    R("operator_generate", "dry-run",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS),
                    "--output-dir", _out(t, "op1"), "--dry-run", "--json"]),
    R("operator_generate", "write",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS),
                    "--output-dir", _out(t, "op2"), "--json"]),
    R("operator_generate", "kustomize",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS),
                    "--output-dir", _out(t, "op3"), "--kustomize", "--json"],
      doc_check=_kustomization_doc),
    # COMBINATION recipe (#1112 flag-matrix sweep): `--dry-run` and `--kustomize`
    # are orthogonal and were only ever driven in isolation. Verified correct —
    # the kustomization IS embedded in the dry-run document — so this locks in
    # working behaviour rather than fixing broken behaviour.
    R("operator_generate", "dry-run-kustomize",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS),
                    "--output-dir", _out(t, "op4"),
                    "--dry-run", "--kustomize", "--json"],
      doc_check=_kustomization_doc),

    # ── patch_config  (⚠ known multi-mode trap: apply vs --diff) ───────────
    R("patch_config", "diff",
      lambda t, s: ["db-a", "max_connections", "150", "--diff", "--json"], needs_kubectl=True),
    R("patch_config", "json-help", lambda t, s: ["--json", "-h"],
      doc_check=lambda d: None if isinstance(d, dict) and d.get("status") == "help"
      else f"status must be 'help', got {d!r:.100}"),
    # apply under --json: the fake kubectl lists no exporter pod, so a real
    # change ends `unreachable` before anything is written; the current value
    # is a no-op that never asks for pods.
    R("patch_config", "apply-unreachable",
      lambda t, s: ["db-a", "max_connections", "150", "--json"], needs_kubectl=True,
      doc_check=_status_doc("unreachable")),
    R("patch_config", "apply-noop",
      lambda t, s: ["db-a", "max_connections", "120", "--json"], needs_kubectl=True,
      doc_check=_status_doc("no-op")),
    # Caller-error early exits: exit 2 and no document (#3617: it was the
    # --diff keys emptied plus status / reason). The third column is the
    # reason each path is refused for, kept for the reader.
    *[R("patch_config", mode, (lambda a: lambda t, s: a)(argv),
        needs_kubectl=True, expect_caller_error=True, expect_document=False,
        fake_cm=cm)
      for mode, argv, _reason, cm in [
        ("bad-arguments", ["tenant-x", "--diff", "--json"], "bad_arguments", None),
        ("json-equals", ["tenant-x", "cpu", "1", "--diff", "--json=x"],
         "bad_arguments", None),
        ("diff-configmap-shape", _PC_DIFF, "configmap_shape",
         json.dumps({"data": {"_defaults.yaml": "defaults: {}",
                              "a.yaml": "tenants:\n  tenant-x: {}\n",
                              "b.yaml": "tenants:\n  tenant-x: {}\n"}})),
        ("diff-data-not-mapping", _PC_DIFF, "configmap_shape",
         json.dumps({"data": ["_defaults.yaml"]})),
        # `--diff` reads only tenant keys since #1950 PR 2 (not `_defaults`),
        # so the unreadable key that reaches these two paths is a tenant key.
        ("diff-too-deep", _PC_DIFF, "configmap_shape",
         json.dumps({"data": {"_defaults.yaml": "defaults: {}",
                              "t.yaml": "[" * 5000 + "]" * 5000}})),
        ("diff-kubectl-failed", _PC_DIFF, "kubectl_failed", "fail"),
        ("diff-unexpected-error", _PC_DIFF, "unexpected_error",
         json.dumps({"data": {"_defaults.yaml": "defaults: {}", "t.yaml": 5}})),
      ]],

    # ── explain_keys ───────────────────────────────────────────────────────
    # #3016 (ADR-038 decision 9): the per-key report (exit 0) and the
    # caller-error envelope (no such --config-dir), both one document.
    R("explain_keys", "report",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--json"],
      doc_check=lambda d: None if isinstance(d, dict) and d.get("status") == "ok"
      and d.get("schema") == "da-tools.explain-keys/v3" else f"not the explain report: {str(d)[:80]}"),
    R("explain_keys",
      "missing-config-dir",
      lambda t, s: ["--config-dir", str(t / "no-such-conf.d"), "--json"],
      expect_caller_error=True,
      expect_document=False),

    # ── migrate_credentials ────────────────────────────────────────────────
    # #1560 ⑤-a: the report (rc 0 or 1, one document); caller errors carry
    # none — no such --config-dir, --write without --manifests-out.
    R("migrate_credentials", "report",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--json"],
      doc_check=lambda d: None if isinstance(d, dict)
      and d.get("schema") == "da-tools.migrate-credentials/v1"
      else f"not the migrate-credentials report: {str(d)[:80]}"),
    R("migrate_credentials", "missing-config-dir",
      lambda t, s: ["--config-dir", str(t / "no-such-conf.d"), "--json"],
      expect_caller_error=True,
      expect_document=False),
    R("migrate_credentials", "write-without-manifests-out",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--write", "--json"],
      expect_caller_error=True,
      expect_document=False),

    # ── policy_engine ──────────────────────────────────────────────────────
    R("policy_engine", "no-policies",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--json"]),
    R("policy_engine", "with-policy-file",
      lambda t, s: ["--config-dir", str(SEED_CONF_D),
                    "--policy", _policy_file(t), "--json"]),
    # #2115 0-B: a file the exporter drops — rc 2 before any rule is checked,
    # with the caller-error envelope; since #3206 the shared conf.d refusal's.
    R("policy_engine", "exporter-drops-a-file",
      lambda t, s: ["--config-dir", _confd_the_exporter_drops(t),
                    "--policy", _policy_file(t), "--json"],
      expect_caller_error=True,
      expect_document=False),

    # ── policy_opa_bridge ──────────────────────────────────────────────────
    R("policy_opa_bridge", "dry-run",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--dry-run", "--json"]),
    # #3115: `exit_on_served_values_error`; this path used to leave stdout
    # empty on purpose ("the tool's convention") — the contract won.
    R("policy_opa_bridge", "served-values-unavailable",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--dry-run", "--json"],
      env=_MISSING_DA_GUARD, expect_caller_error=True,
      expect_document=False),
    R("policy_opa_bridge", "opa-url",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--opa-url", s, "--json"]),
    # #2115 0-B: the tenants come from da-guard, which refuses a directory
    # with no config file at all (rc 2) — so the zero-tenant path is a tree
    # the exporter loads with no tenant in it.
    R("policy_opa_bridge", "no-tenant-config-dir",
      lambda t, s: ["--config-dir", _no_tenant_confd(t), "--dry-run", "--json"]),
    # COMBINATION recipe (#1112 flag-matrix sweep): `--dry-run` + `--opa-url`.
    # Two payload selectors accepted together — exactly the shape that bit
    # migrate_to_operator. Here dry-run correctly wins (no query is sent), but
    # nothing codified that precedence; `doc_check` now does.
    R("policy_opa_bridge", "dry-run-outranks-opa-url",
      lambda t, s: ["--config-dir", str(SEED_CONF_D),
                    "--dry-run", "--opa-url", s, "--json"],
      doc_check=_opa_input_doc),

    # ── rule_pack_diff ─────────────────────────────────────────────────────
    R("rule_pack_diff", "no-diff",
      lambda t, s: ["--from", str(RULE_PACKS / "rule-pack-mariadb.yaml"),
                    "--to", str(RULE_PACKS / "rule-pack-mariadb.yaml"), "--json"]),
    R("rule_pack_diff", "breaking-diff",
      lambda t, s: ["--from", str(RULE_PACKS / "rule-pack-mariadb.yaml"),
                    "--to", str(RULE_PACKS / "rule-pack-redis.yaml"), "--json"]),
    # #3115: a hand-written rc 2 (an input that does not exist) — generic reason.
    R("rule_pack_diff", "input-missing",
      lambda t, s: ["--from", _out(t, "absent-a.yaml"), "--to", _out(t, "absent-b.yaml"), "--json"],
      expect_caller_error=True, expect_document=False),

    # ── runtime_audit ──────────────────────────────────────────────────────
    R("runtime_audit", "runtime-json",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS),
                    "--runtime-json", _runtime_rules_json(t), "--json"]),
    R("runtime_audit", "prometheus",
      lambda t, s: ["--rule-packs-dir", str(RULE_PACKS), "--prometheus", s, "--json"]),

    # ── shadow_verify ──────────────────────────────────────────────────────
    R("shadow_verify", "preflight",
      lambda t, s: ["preflight", "--mapping", _mapping_yaml(t),
                    "--prometheus", s, "--alertmanager", s, "--json"]),
    R("shadow_verify", "runtime",
      lambda t, s: ["runtime", "--prometheus", s, "--alertmanager", s, "--json"]),
    R("shadow_verify", "convergence",
      lambda t, s: ["convergence", "--readiness-json", _readiness_json(t),
                    "--report-csv", _report_csv(t), "--prometheus", s, "--json"]),
    R("shadow_verify", "all",
      lambda t, s: ["all", "--mapping", _mapping_yaml(t),
                    "--readiness-json", _readiness_json(t),
                    "--report-csv", _report_csv(t),
                    "--prometheus", s, "--alertmanager", s, "--json"]),

    # ── silencer_drift_check ───────────────────────────────────────────────
    R("silencer_drift_check", "orphan-found",
      lambda t, s: ["--silences-file", _silences_json(t),
                    "--rule-pack-dir", str(RULE_PACKS), "--json"]),

    # ── state_reconcile ────────────────────────────────────────────────────
    R("state_reconcile", "dry-run",
      lambda t, s: ["--state-dir", _empty_dir(t, "state"),
                    "--manifest-path", _out(t, "manifest.json"),
                    "--dry-run", "--json"]),
    R("state_reconcile", "apply",
      lambda t, s: ["--state-dir", _empty_dir(t, "state2"),
                    "--manifest-path", _out(t, "manifest2.json"), "--json"]),

    # ── threshold_govern ───────────────────────────────────────────────────
    R("threshold_govern", "report",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--prometheus", s, "--json"]),

    # ── threshold_recommend  (⚠ known multi-mode trap) ─────────────────────
    R("threshold_recommend", "recommend",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--prometheus", s, "--json"]),
    R("threshold_recommend", "dry-run",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--prometheus", s,
                    "--dry-run", "--json"]),
    R("threshold_recommend", "generate-observed-map",
      lambda t, s: ["--generate-observed-map", "--json"], sandbox=True),
    # #3115: `exit_on_observed_map_error` — the committed map does not parse.
    R("threshold_recommend", "observed-map-unreadable",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--prometheus", s, "--json"],
      private_tree=_break_observed_map, expect_caller_error=True,
      expect_document=False),

    # ── validate_config ────────────────────────────────────────────────────
    # Every recipe also pins the entry-key contract (#1653); `broken-yaml` and
    # `nested` exist so that the optional keys are actually PRODUCED somewhere.
    R("validate_config", "basic",
      lambda t, s: ["--config-dir", str(SEED_CONF_D), "--json"],
      doc_check=_validate_config_doc()),
    R("validate_config", "full",
      lambda t, s: ["--config-dir", str(SEED_CONF_D),
                    "--rule-packs", str(RULE_PACKS), "--version-check", "--json"],
      doc_check=_validate_config_doc()),
    R("validate_config", "broken-yaml",
      lambda t, s: ["--config-dir", _confd_with_broken_yaml(t), "--json"],
      doc_check=_validate_config_doc(must_see=_VC_BROKEN_MUST_SEE)),
    R("validate_config", "nested",
      lambda t, s: ["--config-dir", _confd_with_nested_tenant(t), "--json"],
      doc_check=_validate_config_doc(must_see=_VC_NESTED_MUST_SEE)),
    # Early exit before any check runs: used to leave stdout empty (#1653).
    R("validate_config",
      "missing-config-dir",
      lambda t, s: ["--config-dir", _out(t, "no-such-conf.d"), "--json"],
      expect_caller_error=True,
      expect_document=False),

    # ── validate_all  (scripts/tools/ top level, #1772) ────────────────────
    # Two terminal paths a subprocess can reach without side effects. The
    # failing-run tail (--fix / --diff-report / --verbose / --notify /
    # --profile after a failed check) cannot be driven from a subprocess
    # without mocking `_run_one`, so it is pinned in-process by
    # tests/shared/test_validate_all.py::TestJsonStdoutIsOneDocument (#1772).
    R("validate_all", "explicit-empty-run-set",
      lambda t, s: ["--json", "--only", "versions", "--skip", "versions"],
      doc_check=_explicit_empty_doc),
    R("validate_all", "one-check",
      lambda t, s: ["--json", "--only", "repo_name"],
      doc_check=_one_check_doc),

    # ── scripts/tools/lint/  (#4206 §4) ────────────────────────────────────
    # Each runs as its hook does: over the checked-out tree, read-only. The
    # verdict (rc 0 or 1) depends on the tree; what is pinned is that either
    # way stdout is the one document the tool returned.
    R("check_adr_section_refs", "tree", lambda t, s: ["--json"]),
    R("check_bilingual_content", "tree", lambda t, s: ["--json"]),
    R("check_bilingual_structure", "tree", lambda t, s: ["--json"]),
    # #4534: a registry with no blocker asks GitHub nothing, so the document
    # path runs offline; without a token nothing is checked (rc 2).
    R("check_blocker_tracking_open", "no-blocker",
      lambda t, s: ["--registry", _registry_without_blockers(t), "--json"],
      env=(("GH_TOKEN", "unused"),)),
    R("check_blocker_tracking_open", "no-token",
      lambda t, s: ["--json"], env=(("GH_TOKEN", ""), ("GITHUB_TOKEN", "")),
      expect_caller_error=True, expect_document=False),
    R("check_build_completeness", "tree", lambda t, s: ["--json"]),
    R("check_cli_contract", "tree", lambda t, s: ["--json"]),
    R("check_cli_coverage", "tree", lambda t, s: ["--json"]),
    R("check_cli_default_drift", "tree", lambda t, s: ["--json"]),
    R("check_commit_scope_doc", "tree", lambda t, s: ["--json"]),
    R("check_devcontainer_dep_parity", "tree", lambda t, s: ["--json"]),
    R("check_doc_datools_cmds", "tree", lambda t, s: ["--json"]),
    R("check_doc_k8s_refs", "tree", lambda t, s: ["--json"]),
    R("check_engagement_disclosure", "tree", lambda t, s: ["--json"]),
    R("check_exporter_capture", "tree", lambda t, s: ["--json"]),
    R("check_frontmatter_versions", "tree", lambda t, s: ["--json"]),
    R("check_image_caveats", "tree", lambda t, s: ["--json"]),
    R("check_jsx_i18n", "tree", lambda t, s: ["--json"]),
    R("check_log_egress_policy", "tree", lambda t, s: ["--json"],
      expect_document=_HELM_ON_PATH),
    R("check_makefile_targets", "tree", lambda t, s: ["--json"]),
    R("check_pipestatus_errexit", "tree", lambda t, s: ["--json"]),
    # An explicit base: the default (origin/main, or $PLANNING_SYNC_BASE)
    # need not resolve in a checkout, and then the run is rc 2, no document.
    R("check_planning_status_sync", "tree", lambda t, s: ["--base", "HEAD", "--json"]),
    R("check_portal_bundle_size", "tree", lambda t, s: ["--json"]),
    R("check_property_coverage", "tree", lambda t, s: ["--json"]),
    R("check_retire_drift", "tree", lambda t, s: ["--json"]),
    R("check_rulepack_sync", "tree", lambda t, s: ["--json"]),
    R("check_threshold_unit_sanity", "tree", lambda t, s: ["--json"]),
    R("check_trk_index_coverage", "tree", lambda t, s: ["--json"]),
    R("lint_tool_consistency", "tree", lambda t, s: ["--json"]),
    R("validate_docs_versions", "tree", lambda t, s: ["--json"]),
    # query-exporter is installed only where its hook runs: without it the
    # tool cannot derive a name and ends at rc 2 with no document (CannotRun).
    R("check_exporter_queries", "tree", lambda t, s: ["--json"],
      expect_document=_QUERY_EXPORTER_INSTALLED),
    R("check_exporter_queries", "pack-without-compare-served",
      lambda t, s: ["--pack", "oracle", "--json"],
      expect_caller_error=True, expect_document=False),
]


# ═══════════════════════════════════════════════════════════════════════════
# Meta-tests — keep the scope honest
# ═══════════════════════════════════════════════════════════════════════════
def test_fixture_paths_exist():
    """Every in-repo fixture this gate leans on must actually be there."""
    missing = [str(p) for p in FIXTURE_PATHS if not p.exists()]
    assert not missing, f"gate fixtures missing from the repo: {missing}"


def test_top_level_is_in_the_population():
    """Anti-vacuity for the #1772 walk above (#1642 style).

    ``TOOLS_DIR`` sits first in the walk; if it were dropped again the
    parametrized gate below would just run fewer cases and stay green, which
    is exactly how validate_all.py stayed out of this contract for the life
    of this file. A named member of the top level is asserted to be
    enumerated, so the population cannot shrink back silently.
    """
    assert "validate_all" in JSON_TOOLS, (
        "scripts/tools/validate_all.py is not in the --json population; "
        "the top-level walk has been lost (#1772)")
    assert not any(n.startswith("_") for n in JSON_TOOLS), (
        "a _lib_*.py helper was enumerated; those are libraries, not CLIs")


def test_ci_runs_the_exporter_cases_where_query_exporter_is_installed():
    """Python Tests has no query-exporter, so there the check_exporter_queries
    recipe only reaches its no-document side. The job that installs it must
    run this file's cases under QUERY_EXPORTER_REQUIRED=1 (#4206 §4)."""
    import yaml
    ci = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    this = Path(__file__).relative_to(REPO_ROOT).as_posix()
    for job in ci["jobs"].values():
        steps = job.get("steps") or []
        installs = [i for i, s in enumerate(steps)
                    if "pip install" in (s.get("run") or "")
                    and "query-exporter" in (s.get("run") or "")]
        runs = [i for i, s in enumerate(steps)
                if "pytest" in (s.get("run") or "") and this in (s.get("run") or "")
                and "check_exporter_queries" in (s.get("run") or "")
                and str((s.get("env") or {}).get("QUERY_EXPORTER_REQUIRED")) == "1"
                and "if" not in s and not s.get("continue-on-error")]
        if installs and runs and min(installs) < min(runs) and "if" not in job:
            return
    pytest.fail(f"no ci.yml job installs query-exporter and then runs {this} "
                "-k check_exporter_queries with QUERY_EXPORTER_REQUIRED=1")


@pytest.mark.parametrize("d", WALKED_DIRS, ids=lambda d: d.name)
def test_every_walked_directory_contributes_a_tool(d):
    """Anti-vacuity per directory: a walk that silently stopped reading one
    (a moved directory, a glob that no longer matches) would only shrink the
    parametrized gate, which stays green when it shrinks."""
    assert any((REPO_ROOT / p).parent == d for p in JSON_TOOL_PATHS.values()), (
        f"{d.relative_to(REPO_ROOT)} is walked but contributes no --json tool")


def test_validate_config_optional_keys_are_all_produced_somewhere():
    """Anti-vacuity for the #1653 entry-key contract.

    The doc_check only proves an extra key is *declared*; an optional key that
    no recipe's input ever produces could be renamed with everything green. So
    every declared optional key must be in some recipe's must-see set.
    """
    produced = _VC_BROKEN_MUST_SEE | _VC_NESTED_MUST_SEE
    assert produced == VALIDATE_CONFIG_OPTIONAL_KEYS, (
        f"optional key(s) no recipe is built to produce: "
        f"{sorted(VALIDATE_CONFIG_OPTIONAL_KEYS - produced)}; "
        f"must-see key(s) not declared optional: "
        f"{sorted(produced - VALIDATE_CONFIG_OPTIONAL_KEYS)}")


def test_recipe_table_covers_every_json_tool():
    """A tool that grows a --json flag must gain a recipe, or this gate rots.

    (65 tools spell it `--json`, 3 spell it `--json-output`; all 68 are in scope.)
    """
    covered = {r.tool for r in RECIPES}
    uncovered = sorted(set(JSON_TOOLS) - covered)
    stale = sorted(covered - set(JSON_TOOLS))
    assert not uncovered, (
        f"{len(uncovered)} tool(s) declare a --json/--json-output flag but have "
        f"no recipe in RECIPES: {uncovered}"
    )
    assert not stale, f"RECIPES names tool(s) that no longer exist: {stale}"
    assert len(JSON_TOOLS) == 68, (
        f"expected 68 JSON-flag tools (65 --json + 3 --json-output), "
        f"found {len(JSON_TOOLS)}: {sorted(JSON_TOOLS)}"
    )


# ═══════════════════════════════════════════════════════════════════════════
# The gate
# ═══════════════════════════════════════════════════════════════════════════
def _private_tree(tmp_path: Path, breaker: Callable[[Path], None]) -> Path:
    """A throwaway `scripts/tools` + `rule-packs/` copy, broken by *breaker*."""
    root = tmp_path / "private_repo"
    shutil.copytree(TOOLS_DIR, root / "scripts" / "tools",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(RULE_PACKS, root / "rule-packs")
    breaker(root)
    return root


def _run(recipe: Recipe, tmp_path: Path, stub: str, sandbox_root: Path,
         fake_bin: Path, net_log: Path | None = None,
         report_log: Path | None = None,
         knock_out: str | None = None) -> subprocess.CompletedProcess:
    """Run *recipe*. With *net_log*, under ``_net_hook_runner`` — the tool's
    network use is logged there (``test_ops_http_through_lib``, #3215). With
    *report_log*, under ``_report_probe_runner`` — every Report the tool
    hands back to ``run()`` is logged there (#3558). With *knock_out*, under
    ``_unfiltered_runner`` with that #4626 defence taken off."""
    root = sandbox_root if recipe.sandbox else REPO_ROOT
    if recipe.private_tree is not None:
        root = _private_tree(tmp_path, recipe.private_tree)
    script = root / JSON_TOOL_PATHS[recipe.tool]
    env = dict(os.environ)
    env.update(recipe.env)
    # Windows hosts default to cp950 -> tools with CJK output would raise
    # UnicodeEncodeError before we ever see stdout. That's an environment
    # artefact, not the contract under test.
    env["PYTHONIOENCODING"] = "utf-8"
    # Shadow the real kubectl: no cluster can be reached, so even the mutating
    # modes (patch_config apply, cutover_tenant apply) are safe to exercise.
    env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
    env.pop("PROMETHEUS_URL", None)      # never let a stray env var redirect us
    env.pop("ALERTMANAGER_URL", None)
    env.pop("FAKE_KUBECTL_CM", None)
    if recipe.fake_cm is not None:
        env["FAKE_KUBECTL_CM"] = recipe.fake_cm
    argv = [sys.executable, str(script), *recipe.build(tmp_path, stub)]
    if net_log is not None:
        env["NET_HOOK_LOG"] = str(net_log)
        env["NET_HOOK_OPS"] = str(root / "scripts" / "tools" / "ops")
        env["NET_HOOK_LIB"] = str(root / "scripts" / "tools" / "_lib_prometheus.py")
        argv.insert(1, str(Path(__file__).with_name("_net_hook_runner.py")))
    elif report_log is not None:
        env["REPORT_PROBE_LOG"] = str(report_log)
        env["REPORT_PROBE_TOOLS"] = str(root / "scripts" / "tools")
        argv.insert(1, str(Path(__file__).with_name("_report_probe_runner.py")))
    elif knock_out is not None:
        argv[1:1] = [str(Path(__file__).with_name("_unfiltered_runner.py")),
                     f"--knock-out={knock_out}"]
    return subprocess.run(argv, capture_output=True, timeout=TIMEOUT_S, cwd=str(root), env=env)


@pytest.mark.parametrize("recipe", RECIPES, ids=[r.id for r in RECIPES])
def test_json_mode_stdout_is_one_document_iff_the_tool_returned_a_report(
    recipe: Recipe, tmp_path: Path, stub_url: str, sandbox_repo: Path,
    fake_kubectl_dir: Path,
):
    """#3558: `--json` ⇒ stdout is non-empty exactly when the tool handed a
    Report back to `run()`, and then it is exactly one JSON document.

    Full-text `json.loads(stdout)` is the assertion on the document: it
    proves the document parses AND that no prose leaked in before or after
    it. Which side of the "iff" a path is on is pinned per recipe
    (`expect_document`): a caller error the library ends carries none; one a
    tool answers with its own document (rc 2 included) returns a Report.
    """
    if recipe.needs_kubectl and os.name == "nt":
        pytest.skip(
            f"{recipe.id}: the fake-kubectl shim cannot intercept on Windows — "
            f"CreateProcess resolves a bare `kubectl` to `kubectl.exe` only and "
            f"ignores PATHEXT, so a .bat/POSIX shim is bypassed and the REAL "
            f"kubectl runs. Exercised on POSIX (Linux CI / dev container), which "
            f"is where this gate is authoritative."
        )

    report_log = tmp_path / "reports.log"
    proc = _run(recipe, tmp_path, stub_url, sandbox_repo, fake_kubectl_dir,
                report_log=report_log)
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    reports = (report_log.read_text(encoding="utf-8").splitlines()
               if report_log.exists() else [])

    def fail(why: str) -> str:
        return (
            f"\n--json stdout contract VIOLATED\n"
            f"  tool  : {recipe.tool}.py\n"
            f"  mode  : {recipe.mode}\n"
            f"  reason: {why}\n"
            f"  exit  : {proc.returncode}\n"
            f"  Report: {reports}\n"
            f"  stdout[:200]: {stdout[:200]!r}\n"
            f"  stderr[:200]: {stderr[:200]!r}\n"
            f"  fix   : route every human-readable line to stderr; a document "
            f"goes out only as `return Report(doc, status)`.\n"
        )

    if recipe.expect_caller_error:
        assert proc.returncode == EXIT_CALLER_ERROR, fail(
            f"a rejected invocation must exit "
            f"EXIT_CALLER_ERROR ({EXIT_CALLER_ERROR}), got {proc.returncode}"
        )
    assert len(reports) <= 1, fail("more than one Report reached run()")
    # No exception list (#3216: migrate-to-operator, the last tool that
    # printed its own document, returns a Report now).
    assert bool(stdout) == bool(reports), fail(
        "stdout is not empty but the tool returned no Report (it printed a "
        "document or prose itself)" if stdout else
        "the tool returned a Report but stdout is empty")
    assert bool(stdout) == recipe.expect_document, fail(
        f"this path is pinned to {'carry' if recipe.expect_document else 'carry no'} "
        f"document (Recipe.expect_document)")
    if not stdout:
        return

    try:
        doc = json.loads(stdout)
    except json.JSONDecodeError as e:
        raise AssertionError(fail(
            f"stdout is not a single JSON document ({e}). Either prose is mixed "
            f"in with the JSON, or the path emits no JSON at all."
        )) from None

    # ONE well-formed document is necessary, not sufficient: a mode can serve a
    # valid document that is the WRONG one (see Recipe.doc_check).
    if recipe.doc_check is not None:
        reason = recipe.doc_check(doc)
        assert reason is None, fail(f"wrong document for this mode — {reason}")


# ═══════════════════════════════════════════════════════════════════════════
# A crash is a terminal path too (#3094 → #3558: no envelope)
# ═══════════════════════════════════════════════════════════════════════════
# An uncaught exception ends at rc 2 (#3090) with stdout EMPTY (#3558: the
# crash envelope is gone — a consumer reads the exit code first). Each tool
# is driven once more with an exception injected right after its arguments
# are parsed — `ArgumentParser.parse_args` returns, then raises — so the crash
# is in --json mode, past the tool's own argument checks. One recipe per tool
# (its first non-rejecting one) is enough: the crash path does not depend on
# the mode. The runner is shared with the dx gate (#4206 §4).
CRASH_RUNNER = Path(__file__).with_name("_crash_runner.py")
_INJECTED = runpy.run_path(str(CRASH_RUNNER))["INJECTED"]
CRASH_RECIPES = list({r.tool: r for r in reversed(RECIPES)
                      if not r.expect_caller_error}.values())

#: Tools whose crash line names the exception's type but never its message
#: (it may quote what the tool read): the text they print instead.
#: migrate_credentials (#1560 ⑤-a): a message may quote a credential value.
CRASH_MESSAGE_WITHHELD = {
    "migrate_credentials": "the message is not shown: it may quote a credential value",
}

# These tools catch `Exception` around their work themselves (their own word
# for "no result": a stderr line and rc 2). The injected crash above fires
# before that handler, so green there is not coverage for it. The crash is
# injected INSIDE the handler's reach here — a library function the work
# calls is replaced by one that raises — and the handler must still end at
# rc 2, name the failure on stderr, and write nothing to stdout.
# (module, attribute to break)
OWN_BROAD_HANDLER = {
    "config_diff": ("_render_diff", "compare"),
    # #3572: it reads no conf.d any more; the rule packs are its work.
    "operator_generate": ("_lib_consumer_read", "prometheus_rule_files"),
}
_HANDLER_WRAPPER = f"""
import importlib, os, runpy, sys
tools_dir, script, module, attr = sys.argv[1:5]
sys.argv = sys.argv[4:]
sys.argv[0] = script
sys.path.insert(0, os.path.dirname(script))
sys.path.insert(0, tools_dir)
def _broken(*args, **kwargs):
    raise RuntimeError({_INJECTED!r})
setattr(importlib.import_module(module), attr, _broken)
runpy.run_path(script, run_name="__main__")
"""


def test_every_json_tool_has_a_crash_recipe():
    """Anti-vacuity: the crash gate below reaches every --json tool."""
    assert sorted(r.tool for r in CRASH_RECIPES) == JSON_TOOLS
    assert set(OWN_BROAD_HANDLER) <= set(JSON_TOOLS), (
        "OWN_BROAD_HANDLER names a tool that is no longer a --json tool")


@pytest.mark.parametrize("tool", sorted(OWN_BROAD_HANDLER))
def test_a_crash_caught_by_the_tools_own_handler_writes_nothing_to_stdout(
    tool: str, tmp_path: Path, stub_url: str, sandbox_repo: Path,
    fake_kubectl_dir: Path,
):
    """#3115 → #3558: `config_diff` / `operator_generate` turn any exception
    from their work into rc 2 themselves — named on stderr, stdout empty."""
    module, attr = OWN_BROAD_HANDLER[tool]
    recipe = next(r for r in CRASH_RECIPES if r.tool == tool)
    script = REPO_ROOT / JSON_TOOL_PATHS[tool]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env["PATH"] = str(fake_kubectl_dir) + os.pathsep + env.get("PATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", _HANDLER_WRAPPER, str(TOOLS_DIR), str(script),
         module, attr, *recipe.build(tmp_path, stub_url)],
        capture_output=True, timeout=TIMEOUT_S, cwd=str(REPO_ROOT), env=env,
        encoding="utf-8", errors="replace",
    )
    where = (f"{tool}.py rc={proc.returncode}\n  stdout[:300]: {proc.stdout[:300]!r}\n"
             f"  stderr[-300:]: {proc.stderr[-300:]!r}")
    assert _INJECTED in proc.stderr, f"the injected failure never reached the handler: {where}"
    assert proc.returncode == EXIT_CALLER_ERROR, where
    assert proc.stdout == "", where


@pytest.mark.parametrize("recipe", CRASH_RECIPES, ids=[r.tool for r in CRASH_RECIPES])
@pytest.mark.real_crash_exit_code
def test_a_crash_in_json_mode_leaves_stdout_empty(
    recipe: Recipe, tmp_path: Path, stub_url: str, sandbox_repo: Path,
    fake_kubectl_dir: Path,
):
    """`--json` + an unexpected crash ⇒ rc 2, the crash line on stderr, and
    nothing on stdout (#3558: no envelope)."""
    if recipe.needs_kubectl and os.name == "nt":
        pytest.skip(f"{recipe.id}: fake-kubectl shim cannot intercept on Windows")
    root = sandbox_repo if recipe.sandbox else REPO_ROOT
    script = root / JSON_TOOL_PATHS[recipe.tool]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env["PATH"] = str(fake_kubectl_dir) + os.pathsep + env.get("PATH", "")
    for key in ("PROMETHEUS_URL", "ALERTMANAGER_URL", "FAKE_KUBECTL_CM"):
        env.pop(key, None)
    if recipe.fake_cm is not None:
        env["FAKE_KUBECTL_CM"] = recipe.fake_cm
    proc = subprocess.run(
        [sys.executable, str(CRASH_RUNNER), str(root / "scripts" / "tools"), str(script),
         *recipe.build(tmp_path, stub_url)],
        capture_output=True, timeout=TIMEOUT_S, cwd=str(root), env=env,
        encoding="utf-8", errors="replace",
    )
    where = (f"{recipe.tool}.py ({recipe.mode}) rc={proc.returncode}\n"
             f"  stdout[:300]: {proc.stdout[:300]!r}\n"
             f"  stderr[-300:]: {proc.stderr[-300:]!r}")
    shown = CRASH_MESSAGE_WITHHELD.get(recipe.tool, _INJECTED)
    if recipe.tool in CRASH_MESSAGE_WITHHELD:
        assert _INJECTED not in proc.stderr, f"the crash message was printed: {where}"
    assert f"ERROR: unexpected internal error (RuntimeError): {shown}" in proc.stderr, (
        f"the injected crash never fired (the tool parses no arguments through "
        f"ArgumentParser.parse_args?): {where}")
    assert proc.returncode == EXIT_CALLER_ERROR, f"a crash must exit 2: {where}"
    assert proc.stdout == "", f"a crash must write nothing to stdout: {where}"


# ═══════════════════════════════════════════════════════════════════════════
# #3558 P2: who may deliver best effort
# ═══════════════════════════════════════════════════════════════════════════
#: The tools allowed `Report(..., delivery=<anything but "all">)` and
#: `note_stdout_failure` — a stdout failure that keeps the tool's status.
#: patch-config only: its exit code says what the ConfigMap holds after a
#: write (dev-rules §13). Adding a tool here is an owner decision.
BEST_EFFORT_ALLOWED = frozenset({"scripts/tools/ops/patch_config.py"})


def _best_effort_uses(tree: ast.AST) -> list[str]:
    """Calls asking for the best-effort delivery: a `delivery=` keyword
    whose value is not the literal "all" (a name or an expression counts —
    it cannot be read here), and any call of `note_stdout_failure`."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
        if name == "note_stdout_failure":
            found.append(f"{node.lineno}: note_stdout_failure")
        for kw in node.keywords:
            if kw.arg == "delivery" and not (isinstance(kw.value, ast.Constant)
                                             and kw.value.value == "all"):
                found.append(f"{node.lineno}: delivery={ast.unparse(kw.value)}")
    return found


def test_only_the_listed_tools_deliver_best_effort():
    seen = {}
    for f in sorted(TOOLS_DIR.rglob("*.py")):
        if f.name == "_lib_exitcodes.py":
            continue
        uses = _best_effort_uses(ast.parse(f.read_text(encoding="utf-8"), filename=str(f)))
        if uses:
            seen[str(f.relative_to(REPO_ROOT))] = uses
    # anti-vacuity: the allowed tool really uses it (both halves)
    pc = seen.get("scripts/tools/ops/patch_config.py", [])
    assert any("delivery=" in u for u in pc) and any("note_stdout_failure" in u for u in pc), seen
    extra = {p: u for p, u in seen.items() if p not in BEST_EFFORT_ALLOWED}
    assert not extra, f"best-effort delivery outside {sorted(BEST_EFFORT_ALLOWED)}: {extra}"


@pytest.mark.parametrize("src, n", [
    ("Report(d, 3, delivery='best_effort')\n", 1),
    ("Report(d, 3, delivery=how)\n", 1),
    ("lib.note_stdout_failure(exc)\n", 1),
    ("Report(d, 3, delivery='all')\nReport(d)\n", 0),
])
def test_best_effort_predicate_on_known_shapes(src, n):
    assert len(_best_effort_uses(ast.parse(src))) == n
