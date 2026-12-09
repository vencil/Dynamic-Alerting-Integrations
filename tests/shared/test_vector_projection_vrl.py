"""test_vector_projection_vrl.py — ADR-021 §平台副本與租戶副本 projection / #609

Pins the Vector tenant-sanitized projection: the fan-out that writes each
tenant's federation_audit rows, SANITIZED, into its own VictoriaLogs
(AccountID, ProjectID) partition while the platform full copy keeps flowing
to 0:0 unchanged.

Two tiers (each independently gated on a binary being on PATH):

  - helm-render tests (need `helm`): assert the rendered Vector config + the
    VictoriaLogs deployment carry the right shapes — transforms only when
    enabled, static per-AccountID sinks with FIXED headers, Layer-1 search
    flags, maxQueryDuration < gateway 30s.
  - `vector validate` + `vector test` (need BOTH `helm` and `vector`): the AC
    behavior gate. validate = syntax; test runs
    helm/vector/tests/projection_tests.yaml on the config tenant-api's
    `log-projection render` writes for the fixed fixture in
    helm/vector/tests/projection-fixture/ (negative assertion that topology is stripped,
    fail-closed on blank/unknown/parse-error tenant_id, log_event_id in both
    copies, gateway_operational stays 0:0). Mirrors the runbook §4.4 manual
    `vector validate` step, now codified.

Maps to ADR-021 §寫入時只留白名單欄位 and §平台副本與租戶副本.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
import yaml
from _helm_gate import helm_required


# ── Fixtures / gating ────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def repo_root() -> Path:
    return Path(__file__).parent.parent.parent


_HAS_HELM = shutil.which("helm") is not None
_HAS_VECTOR = shutil.which("vector") is not None
_needs_helm = pytest.mark.skipif(not _HAS_HELM, reason="helm CLI not on PATH")
_needs_vector = pytest.mark.skipif(
    not (_HAS_HELM and _HAS_VECTOR), reason="helm+vector CLIs not on PATH"
)
# Set to "1" by the CI job that installs these (ci.yml python-tests-run ``env:``).
# When set, a missing binary is a FAILURE, not a skip — see the two guards below.
_REQUIRE_VECTOR = os.environ.get("VIBE_REQUIRE_VECTOR") == "1"
_REQUIRE_HELM = helm_required()  # tests/_helm_gate.py: CI or a remote session


def test_vector_present_when_required() -> None:
    """Fail-closed guard against silent disarmament (the #908 pattern;
    the mtail twin it mirrored retired with mtail in #1278 D1).

    ``TestVectorValidateAndTest`` is the ONLY place the shipped VRL is executed
    rather than string-matched — tenant fail-closed routing, the ADR-028 §事件不帶租戶識別碼 PII
    drop, and the #1293 origin-spoof truth table are all proven there and nowhere
    else. Those tests are ``skipif``-gated on the binary, so if the CI ``Install
    Vector`` step is deleted or breaks, they SKIP, the job stays green, and the
    behaviour gate becomes a no-op that still reports success. Jobs that
    legitimately run pytest without vector (validate.yaml) don't set the flag, so
    they keep skipping."""
    if _REQUIRE_VECTOR:
        assert _HAS_VECTOR, (
            "VIBE_REQUIRE_VECTOR=1 but `vector` is not on PATH — the CI 'Install "
            "Vector' step (ci.yml python-tests-run job) is missing or broke; the "
            "VRL behaviour gate would silently skip. Restore the install step."
        )


def test_helm_present_when_required() -> None:
    """Same fail-closed guard for helm. Many test files gate on
    ``shutil.which("helm")``; every rendered-manifest assertion in them
    (values.schema.json rejection, the NetworkPolicy consumer set, the egress
    allowlist, and every render test in this file) skips silently without it, so
    a broken ``azure/setup-helm`` step would fail OPEN across all of them."""
    if _REQUIRE_HELM:
        assert _HAS_HELM, (
            f"{_REQUIRE_HELM}: but `helm` is not on PATH — in CI the 'Set up Helm' "
            "step (ci.yml python-tests-run job) is missing or broke; in a remote "
            "session the session-start hook did not install it. Every helm-gated "
            "render assertion would silently skip."
        )

# Projection on. Which tenants are projected is not a value any more: the
# log-projection sidecar fills the template from tenant-api's ledger and conf.d.
# _vector_yaml runs that generator (tenant-api `log-projection render`) on the
# fixed fixture in helm/vector/tests/projection-fixture/: tenant-alpha → 1000
# (no visibility selection), tenant-beta → 1001 (selects [status, path]) are
# projected; tenant-gamma holds 1002 in the ledger but leaves _log_projection
# off, so it is NOT projected. The tenants projection_tests.yaml feeds come
# from there.
_PROJECTION_SETS = {
    "logProjection.enabled": "true",
    "logProjection.state.namespace": "tenant-api",
    "logProjection.confd.namespace": "monitoring",
    # The chart pins no generator image until a tenant-api release has
    # `log-projection` (#4483); any tag renders.
    "logProjection.generator.image.tag": "v9.9.9",
}

_FIXTURE = Path(__file__).resolve().parents[2] / "helm" / "vector" / "tests" / "projection-fixture"

#: tenant-api, built from this repo by conftest's session fixture; set by the
#: autouse fixture below so _vector_yaml can reach it without every test
#: asking for it (a render with logProjection off never builds it).
_tenant_api_lazy = None


@pytest.fixture(autouse=True)
def _tenant_api_for_render(request):
    global _tenant_api_lazy
    _tenant_api_lazy = lambda: request.getfixturevalue("tenant_api_binary")  # noqa: E731
    yield
    _tenant_api_lazy = None


def _generate(template: str, *, confd: Path = _FIXTURE / "conf.d",
              state: Path = _FIXTURE / "state") -> str:
    """The config the log-projection sidecar writes for *template*: tenant-api's
    own `log-projection render` over a conf.d directory and a state directory.
    Never a Python imitation of the fill."""
    assert _tenant_api_lazy is not None, "the autouse tenant-api fixture did not run"
    binary = _tenant_api_lazy()
    with tempfile.TemporaryDirectory() as d:
        tpl = Path(d) / "vector-template.yaml"
        tpl.write_text(template, encoding="utf-8")
        r = subprocess.run([binary, "log-projection", "render", "--config-dir", str(confd),
                            "--state-from", str(state), "--template", str(tpl)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60)
    assert r.returncode == 0, f"log-projection render exited {r.returncode}:\n{r.stderr}"
    return r.stdout


# Charts that refuse to render under bare defaults by design, rendered here
# with the shared baseline: helm/victorialogs defaults to auth.mode=enforce and
# needs a Secret named per consumer (#1295). Applied before any --set.
_RENDER_BASELINES = {
    "victorialogs": ["-f", str(Path(__file__).resolve().parents[1] / "helm" / "victorialogs_render_baseline.yaml")],
}


def _render(chart_dir: Path, *, sets: dict[str, str] | None = None) -> list[dict]:
    cmd = ["helm", "template", "test-release", str(chart_dir), "-n", "monitoring",
           *_RENDER_BASELINES.get(chart_dir.name, [])]
    for k, v in (sets or {}).items():
        cmd += ["--set", f"{k}={v}"]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=30)
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def _config_map(docs: list[dict]) -> dict:
    return [d for d in docs
            if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]


def _vector_text(docs: list[dict]) -> str:
    """The config Vector runs, as text: the rendered `vector.yaml` with
    logProjection off; with it on, the template filled by tenant-api's
    generator for the fixture (exactly what the sidecar writes)."""
    data = _config_map(docs)["data"]
    if "vector-template.yaml" in data:
        assert "vector.yaml" not in data, "template mode must not also ship a loadable vector.yaml"
        return _generate(data["vector-template.yaml"])
    return data["vector.yaml"]


def _vector_yaml(docs: list[dict]) -> dict:
    return yaml.safe_load(_vector_text(docs))


def _render_result(chart_dir: Path, *, sets: dict[str, str] | None = None,
                   string_sets: dict[str, str] | None = None,
                   files: list[Path] | None = None) -> subprocess.CompletedProcess:
    """helm template WITHOUT check=True — for asserting a render-time {{ fail }}
    guard or a values.schema.json rejection (the success path uses _render)."""
    cmd = ["helm", "template", "test-release", str(chart_dir), "-n", "monitoring",
           *_RENDER_BASELINES.get(chart_dir.name, [])]
    for f in files or []:
        cmd += ["-f", str(f)]
    for k, v in (sets or {}).items():
        cmd += ["--set", f"{k}={v}"]
    for k, v in (string_sets or {}).items():
        cmd += ["--set-string", f"{k}={v}"]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)


def _dur_to_seconds(d: str) -> int:
    """Parse a Go-style duration (25s / 2m / 1h) to seconds — robust so the
    cascade test ASSERTS on an override rather than crashing (int('2m'-'s')
    raised ValueError before; adversarial-review finding)."""
    d = d.strip()
    units = {"s": 1, "m": 60, "h": 3600}
    if d and d[-1] in units:
        return int(float(d[:-1]) * units[d[-1]])
    return int(d)  # bare number = seconds


# ──────────────────────────────────────────────────────────────────────────────
# Render shape — projection DISABLED by default (no #539 regression)
# ──────────────────────────────────────────────────────────────────────────────

class TestProjectionDisabledByDefault:
    @_needs_helm
    def test_no_projection_transforms_or_sinks_by_default(self, repo_root: Path) -> None:
        """logProjection off (default) → byte-for-byte #539 pipeline:
        no tenant_* projection transforms, no vl_tenant sink.
        A regression here would silently start (or fail to render) the
        projection for every existing single-tenant install."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        assert "tenant_eligible" not in cfg["transforms"]
        assert "tenant_project" not in cfg["transforms"]
        for name in ("tenant_valid", "tenant_fair"):
            assert name not in cfg["transforms"]
        assert not any(k.startswith("vl_tenant") for k in cfg["sinks"])
        # The primary 0:0 sink is still there and still reads demux.
        #
        # ⛔ CONTRACT CHANGE (ADR-028 §證據通道 / #1234), not a test dodge: the 0:0
        # store now has TWO ingest paths, and the exact-list form is kept
        # deliberately so that dropping either one goes red. `demux` alone was
        # the bug — tenant-api's revocation events never reached the store, so
        # the reconciler's evidence query returned zero rows forever and the
        # un-revoke tamper-evidence control was a silent no-op. `federation_
        # evidence` is that second path. Order is asserted too: the rendered
        # template writes demux first, and a reorder would mean someone
        # restructured the sink block without reading this.
        assert cfg["sinks"]["victorialogs"]["inputs"] == ["demux", "federation_evidence"]

    @_needs_helm
    def test_self_telemetry_is_on_by_default(self, repo_root: Path) -> None:
        """#1595: `metrics.enabled` defaults to TRUE. The platform pack's Vector
        alerts (VectorBufferEventsDropped, TenantProjectionMappingErrors,
        TenantProjectionFanoutDiscardSpike) read ONLY Vector's internal_metrics;
        with the exporter off their series never exist and they can never fire.
        Flipping the default back to false must go red here."""
        docs = _render(repo_root / "helm/vector")
        cfg = _vector_yaml(docs)
        assert cfg["sources"].get("internal_metrics", {}).get("type") == "internal_metrics"
        prom = cfg["sinks"].get("prometheus") or {}
        assert prom.get("type") == "prometheus_exporter", sorted(cfg["sinks"])
        # internal_metrics + the ADR-021 stamp-miss counter and its zero
        # initialiser (TenantProjectionStampMissing reads it; see
        # TestStampMissCounter).
        assert prom.get("inputs") == ["internal_metrics", "tenant_stamp_missed", "tenant_stamp_zero"]
        assert prom.get("address") == "0.0.0.0:9598"
        ds = next(d for d in docs if d.get("kind") == "DaemonSet")
        vec = next(c for c in ds["spec"]["template"]["spec"]["containers"] if c["name"] == "vector")
        assert {"name": "metrics", "containerPort": 9598, "protocol": "TCP"} in (vec.get("ports") or [])
        svc = [d["metadata"]["name"] for d in docs if d.get("kind") == "Service"]
        assert "vector-metrics" in svc, svc

    @_needs_helm
    def test_log_event_id_injected_even_when_projection_disabled(self, repo_root: Path) -> None:
        """log_event_id lands in the SHARED demux stage, so the 0:0 copy gets
        it regardless of whether any tenant projection is configured (it is the
        cross-partition join key — must exist on the full copy unconditionally,
        ready for the day a projection is added). uuid_v7, not uuid_v4."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        vrl = cfg["transforms"]["demux"]["source"]
        assert ".log_event_id" in vrl
        assert "uuid_v7()" in vrl, "must be time-sortable uuid_v7 (Gemini fold-in), not uuid_v4"
        assert "uuid_v4()" not in vrl


# ──────────────────────────────────────────────────────────────────────────────
# Render shape — projection ENABLED
# ──────────────────────────────────────────────────────────────────────────────

class TestProjectionEnabledShape:
    @_needs_helm
    def test_transforms_render_with_failclosed_error_handling(self, repo_root: Path) -> None:
        """tenant_project must be drop_on_error + NOT reroute_dropped — a VRL
        error drops the event from the tenant branch (never default-allows it
        into a partition). This is the ADR-021 §寫入時只留白名單欄位 invariant."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        tp = cfg["transforms"]["tenant_project"]
        assert tp["type"] == "remap"
        assert tp["inputs"] == ["tenant_eligible"], (
            "tenant_project must read ONLY the tenant_eligible filter (#1595) — "
            "fed from demux directly, every non-audit row is aborted HERE and "
            "tenant_project's discard counter tracks traffic volume again, which "
            "is what made TenantProjectionFanoutDiscardSpike unthresholdable")
        # abort is governed by drop_on_abort (NOT drop_on_error); the
        # fail-closed eligibility aborts hinge on it, so it's pinned explicitly.
        assert tp["drop_on_abort"] is True, "abort must drop the event (PRIMARY fail-closed path)"
        assert tp["drop_on_error"] is True, "VRL runtime error must also drop (fail-closed)"
        assert tp["reroute_dropped"] is False, "dropped events must NOT be rerouted onward"

    @_needs_helm
    def test_eligibility_filter_admits_only_federation_audit(self, repo_root: Path) -> None:
        """#1595: a `filter` between demux and tenant_project drops every
        non-federation_audit row BEFORE the projection remap, so the remap's
        `vector_component_discarded_events_total` carries only audit rows it
        could not project (intentional="true") and VRL runtime errors
        (intentional="false") — the two signals the rule pack alerts on.
        The behavioural proof (a non-audit row never reaches tenant_project, an
        audit row does) is in projection_tests.yaml; this pins the wiring."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        te = cfg["transforms"]["tenant_eligible"]
        assert te["type"] == "filter"
        assert te["inputs"] == ["demux"]
        assert te["condition"] == '.log_type == "federation_audit"', te["condition"]
        # Defense in depth: the remap keeps its own non-audit abort even though
        # the filter makes it unreachable — it is the isolation boundary and
        # must fail closed on its own if the filter is ever rewired.
        vrl = cfg["transforms"]["tenant_project"]["source"]
        assert re.search(r'if \.log_type != "federation_audit" \{\s*abort\s*\}', vrl), (
            "tenant_project must keep its own non-audit abort (defense in depth)")

    @_needs_helm
    def test_only_a_ledger_shaped_account_id_reaches_the_sink(self, repo_root: Path) -> None:
        """tenant_valid sits between tenant_project and the sink: account_id is
        rendered verbatim into the AccountID header, so only an integer of at
        least 1000 may pass (an empty string would render the header `0` and
        write into the platform's 0:0). The behavioural proof (null, "", 999,
        "1005", an object, a boolean all dropped) is in projection_tests.yaml
        and tests/shared/test_vector_tenant_sink_headers.py."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        tv = cfg["transforms"]["tenant_valid"]
        assert tv["type"] == "filter"
        assert tv["inputs"] == ["tenant_project"]
        assert tv["condition"] == "is_integer(.account_id) && to_int!(.account_id) >= 1000", tv["condition"]

    @_needs_helm
    def test_fairness_throttle_is_keyed_per_tenant(self, repo_root: Path) -> None:
        """tenant_fair caps each tenant's rows per minute on the ONE shared
        sink, so a tenant's refused flood (every 429 is an audit row) cannot
        fill the buffer every tenant shares. Keyed by account_id and
        quota_class (admitted vs refused, #4592) — without the account_id
        part it would be one budget for all tenants together."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        tf = cfg["transforms"]["tenant_fair"]
        assert tf["type"] == "throttle"
        assert tf["inputs"] == ["tenant_valid"]
        # Two budgets per tenant: admitted and refused rows (#4592).
        assert tf["key_field"] == "{{ account_id }}-{{ quota_class }}"
        assert tf["window_secs"] == 60
        assert tf["threshold"] == 640

    @_needs_helm
    def test_one_tenant_sink_with_a_per_event_account_header(self, repo_root: Path) -> None:
        """ONE http sink for every tenant (#4489): Vector's http sink batches
        per rendered (uri, headers), so a request carries one tenant's rows
        under that tenant's header (the per-request proof is
        test_vector_tenant_sink_headers.py). The uri is fixed — the tenant
        lives only in the header — and account_id never reaches the row."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        tenant_sinks = sorted(k for k in cfg["sinks"] if k.startswith("vl_tenant"))
        assert tenant_sinks == ["vl_tenant"], tenant_sinks
        sink = cfg["sinks"]["vl_tenant"]
        assert sink["type"] == "http"
        assert sink["inputs"] == ["tenant_fair"]
        assert "{{" not in sink["uri"], "the uri must not vary per event"
        assert sink["uri"].endswith(
            "/insert/jsonline?_msg_field=message&_time_field=timestamp"
            "&_stream_fields=tenant_id,log_type,status"), sink["uri"]
        assert sink["encoding"] == {"codec": "json", "except_fields": ["account_id", "quota_class"]}
        assert sink["framing"] == {"method": "newline_delimited"}
        headers = sink["request"]["headers"]
        assert headers == {"AccountID": "0{{ account_id }}", "ProjectID": "0"}, headers

    @_needs_helm
    def test_tenant_sink_drops_newest_no_hol_blocking(self, repo_root: Path) -> None:
        """Fan-out resilience (#539 §2 / Gemini #894): the tenant sink MUST
        buffer with when_full=drop_newest so VictoriaLogs backpressure drops on
        the tenant plane instead of head-of-line-blocking the shared demux →
        0:0 write. max_events is the total for all tenants."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        buf = cfg["sinks"]["vl_tenant"]["buffer"]
        assert buf == {"type": "memory", "max_events": 10000, "when_full": "drop_newest"}, buf

    @_needs_helm
    def test_rate_and_buffer_are_required_when_projecting(self, repo_root: Path, tmp_path: Path) -> None:
        """`helm upgrade --reuse-values` takes the OLD release's values as the
        chart defaults, so after an upgrade from a chart before 0.16.0 both new
        keys are absent: the render must fail naming the key, not render a
        config Vector refuses (or one with no per-tenant cap). A bad value
        fails too (`true` included: Helm reads it as 1 in a number check); a
        whole number written in a values file (YAML gives a float,
        1000000 prints as 1e+06) passes."""
        chart = repo_root / "helm/vector"
        for key in ("tenantProjectionRatePerTenant", "tenantProjectionBufferTotalEvents"):
            r = _render_result(chart, sets={**_PROJECTION_SETS, key: "null"})
            assert r.returncode != 0 and f"{key} is required" in r.stderr, r.stderr
            for bad in ("0", "-1", "1.5", "true"):
                r = _render_result(chart, sets={**_PROJECTION_SETS, key: bad})
                assert r.returncode != 0 and key in r.stderr, (key, bad, r.stderr)
            for value, ok in (("1000000", True), ("1.5", False)):
                f = tmp_path / f"{key}-{value}.yaml"
                f.write_text(f"{key}: {value}\n", encoding="utf-8")
                r = _render_result(chart, sets=_PROJECTION_SETS, files=[f])
                assert (r.returncode == 0) == ok, (key, value, r.stderr)
        # Off, neither is read.
        r = _render_result(chart, sets={"tenantProjectionRatePerTenant": "null",
                                        "tenantProjectionBufferTotalEvents": "null"})
        assert r.returncode == 0, r.stderr

    @_needs_helm
    def test_the_per_sink_buffer_key_is_refused(self, repo_root: Path, tmp_path: Path) -> None:
        """tenantProjectionBufferMaxEvents sized one buffer per tenant sink
        before 0.16.0 (default 1000). `--reuse-values` would carry that value
        over, so had the key merely changed meaning, every tenant together
        would get one tenant's room with no error. It was renamed instead, and
        the old key set (as reuse-values sets it: the old default, the new keys
        absent) fails the render with the rename."""
        chart = repo_root / "helm/vector"
        old = tmp_path / "reused.yaml"
        old.write_text("tenantProjectionBufferMaxEvents: 1000\n"
                       "tenantProjectionBufferTotalEvents: null\n"
                       "tenantProjectionRatePerTenant: null\n", encoding="utf-8")
        r = _render_result(chart, sets=_PROJECTION_SETS, files=[old])
        assert r.returncode != 0, "a reused per-sink buffer size must not render"
        assert "tenantProjectionBufferMaxEvents was removed" in r.stderr, r.stderr
        assert "tenantProjectionBufferTotalEvents" in r.stderr, r.stderr
        # Projection off: the leftover is not read.
        r = subprocess.run(["helm", "template", "t", str(chart), "-f", str(old)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        assert r.returncode == 0, r.stderr

    @_needs_helm
    def test_stream_fields_must_be_plain_names(self, repo_root: Path) -> None:
        """The tenant stream fields are written into the sink's URI query string
        unescaped; a name with `&`, `,` or `=` would change the request."""
        r = _render_result(repo_root / "helm/vector",
                           sets={**_PROJECTION_SETS, "tenantProjectionStreamFields[0]": "status&x=1"})
        assert r.returncode != 0 and "not a plain field name" in r.stderr, r.stderr

    @_needs_helm
    def test_allowlist_sanitization_not_denylist(self, repo_root: Path) -> None:
        """Sanitization is a fail-closed ALLOWLIST (adversarial-review finding):
        tenant_project rebuilds the event from tenantProjectionKeepFields ONLY,
        so the raw .message (which embeds upstream=%UPSTREAM_HOST%, the backend
        IP) and any unlisted/infra field are structurally absent — NOT del()'d
        off a denylist (which left the raw message + `upstream` leaking)."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        vrl = cfg["transforms"]["tenant_project"]["source"]
        # Allowlist-rebuild markers.
        assert "kept = {}" in vrl
        assert "kept.account_id = aid" in vrl, "partition key is the trusted map value, not payload"
        assert "kept.message = encode_json(kept)" in vrl, "re-serialized sanitized _msg (raw line discarded)"
        assert ". = kept" in vrl, "event rebuilt from the allowlist (fail-closed)"
        assert "truncate(" in vrl, "unbounded query field is capped (per-line / RAM bound, Gemini #894)"
        for safe in ("tenant_id", "log_event_id", "status", "query", "token_id"):
            assert f"kept.{safe} = .{safe}" in vrl, f"{safe} must be allowlisted"
        # Infra / raw fields must NOT be copied into the tenant event.
        for infra in ("upstream", "app", "k8s_namespace", "pod_name", "host"):
            assert f"kept.{infra}" not in vrl, f"{infra} must NOT be allowlisted (would leak)"
        # log_event_id is unconditionally platform-stamped (not payload-trusted).
        assert ".log_event_id = uuid_v7()" in cfg["transforms"]["demux"]["source"]
        assert "if !exists(.log_event_id)" not in cfg["transforms"]["demux"]["source"]

    @_needs_helm
    def test_hand_copied_projections_are_refused(self, repo_root: Path, tmp_path: Path) -> None:
        """The hand-copied `tenantProjections` list was removed. A list still
        set (an upgrade with old values) must fail the render with the way
        forward, not be dropped in silence — that would stop every tenant
        partition without a word."""
        r = _render_result(repo_root / "helm/vector", sets={
            "tenantProjections[0].tenantId": "tenant-alpha",
            "tenantProjections[0].accountId": "1000"})
        assert r.returncode != 0, "a leftover tenantProjections list must not render"
        assert "tenantProjections was removed" in r.stderr, r.stderr
        assert "logProjection.enabled" in r.stderr, r.stderr
        # An empty leftover (what --reuse-values carries from the old default)
        # renders.
        leftover = tmp_path / "old-values.yaml"
        leftover.write_text("tenantProjections: []\n", encoding="utf-8")
        r = subprocess.run(["helm", "template", "t", str(repo_root / "helm/vector"), "-f", str(leftover)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        assert r.returncode == 0, r.stderr

    @_needs_helm
    def test_template_carries_placeholders_not_tenant_data(self, repo_root: Path) -> None:
        """With logProjection on, the chart ships a TEMPLATE, never a tenant
        list: the account map and the visibility map are the generator's
        placeholders, nothing is repeated per tenant, and the key is not one
        Vector would load as a config."""
        cm = _config_map(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        assert set(cm["data"]) == {"vector-template.yaml"}, sorted(cm["data"])
        tpl = yaml.safe_load(cm["data"]["vector-template.yaml"])
        assert "account_map = __DA_ACCOUNT_MAP__" in tpl["transforms"]["tenant_project"]["source"]
        assert "visible_map = __DA_VISIBLE_MAP__" in tpl["transforms"]["tenant_project"]["source"]
        assert "account_map = __DA_ACCOUNT_MAP__" in tpl["transforms"]["tenant_stamp_check"]["source"]
        # tenant-api refuses the per-tenant marker of charts before 0.16.0.
        assert "__DA_ACCOUNT_ID__" not in cm["data"]["vector-template.yaml"]
        assert [k for k in tpl["sinks"] if k.startswith("vl_tenant")] == ["vl_tenant"]
        assert "tenant-alpha" not in cm["data"]["vector-template.yaml"]

    @_needs_helm
    def test_only_flagged_ledger_tenants_are_projected(self, repo_root: Path) -> None:
        """The generator's join, on the chart's own template: tenant-gamma holds
        an AccountID in the fixture ledger but leaves `_log_projection` off, so
        it gets no map entry (the ledger gives every tenant an id; holding one
        is not a request to be projected). The map is the only place tenants
        appear: one sink serves them all."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        vrl = cfg["transforms"]["tenant_project"]["source"]
        assert '"tenant-gamma"' not in vrl
        assert 'account_map = {"tenant-alpha":1000,"tenant-beta":1001}' in vrl, vrl
        assert sorted(k for k in cfg["sinks"] if k.startswith("vl_tenant")) == ["vl_tenant"]

    @_needs_vector
    def test_no_projected_tenant_is_a_valid_platform_only_config(
            self, repo_root: Path, tmp_path: Path) -> None:
        """No tenant projected (the sidecar's empty fallback, or no flag on):
        the map is empty and the config must still load — tenant_project aborts
        every row, the platform 0:0 copy is unchanged."""
        confd = tmp_path / "conf.d"
        confd.mkdir()
        (confd / "tenant-alpha.yaml").write_text("tenants:\n  tenant-alpha:\n    _log_projection: disable\n",
                                                 encoding="utf-8")
        cm = _config_map(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        text = _generate(cm["data"]["vector-template.yaml"], confd=confd)
        cfg = yaml.safe_load(text)
        assert "vl_tenant" in cfg["sinks"]
        assert "account_map = {}" in cfg["transforms"]["tenant_project"]["source"]
        p = tmp_path / "vector.yaml"
        p.write_text(text, encoding="utf-8")
        r = subprocess.run(["vector", "validate", "--no-environment", str(p)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        assert r.returncode == 0, f"vector validate failed:\n{r.stdout}\n{r.stderr}"

    @_needs_helm
    def test_always_visible_set_is_not_configurable(self, repo_root: Path) -> None:
        """tenant-api offers tenants exactly keepFields − tenantProjectionAlwaysVisibleFields
        as selectable, so changing the always-visible set would silently override
        their selections: adding `query` keeps a field a tenant dropped, removing
        `log_event_id` drops the 0:0 join key. Either must fail the render; the
        same set in another order renders."""
        for override in ("{tenant_id,log_type,log_event_id,timestamp,query}",
                         "{tenant_id,log_type,timestamp}",
                         "{}"):
            r = _render_result(repo_root / "helm/vector", sets={
                **_PROJECTION_SETS, "tenantProjectionAlwaysVisibleFields": override})
            assert r.returncode != 0, f"override {override} must not render"
            assert "tenantProjectionAlwaysVisibleFields must be exactly" in r.stderr, r.stderr
        r = _render_result(repo_root / "helm/vector", sets={
            **_PROJECTION_SETS,
            "tenantProjectionAlwaysVisibleFields": "{timestamp,log_event_id,log_type,tenant_id}"})
        assert r.returncode == 0, r.stderr

    @_needs_helm
    def test_missing_always_visible_key_renders_like_default(self, repo_root: Path) -> None:
        """`helm upgrade --reuse-values` from a chart before
        tenantProjectionAlwaysVisibleFields existed carries no such key. That
        must mean the fixed set — the render (narrowing VRL included) is
        identical to the default one — not "nothing is always visible" and not
        a render failure. `--set key=null` deletes the key, which is the state
        reuse-values leaves."""
        default = _render_result(repo_root / "helm/vector", sets=_PROJECTION_SETS)
        missing = _render_result(repo_root / "helm/vector", sets={
            **_PROJECTION_SETS, "tenantProjectionAlwaysVisibleFields": "null"})
        assert default.returncode == 0, default.stderr
        assert missing.returncode == 0, missing.stderr
        assert missing.stdout == default.stdout

    @_needs_helm
    def test_visible_fields_narrowing_only_iterates_the_allowlist(self, repo_root: Path) -> None:
        """The narrowing condition is attached to allowlist copies only: every
        `kept.<f> = .<f>` line still comes from tenantProjectionKeepFields, and
        always-visible fields carry no narrowing condition."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        vrl = cfg["transforms"]["tenant_project"]["source"]
        values = yaml.safe_load((repo_root / "helm/vector/values.yaml").read_text(encoding="utf-8"))
        keep = values["tenantProjectionKeepFields"]
        always = values["tenantProjectionAlwaysVisibleFields"]
        copied = re.findall(r"^\s*kept\.(\w+) = \.\1$", vrl, flags=re.M)
        assert sorted(copied) == sorted(keep), "only allowlisted fields may be copied"
        assert 'visible_map = {"tenant-beta":["status","path"]}' in vrl, (
            "the fixture's selection (state record) filled into the map")
        for f in keep:
            narrowed = f'if exists(.{f}) && (!narrow || includes(visible, "{f}")) {{' in vrl
            assert narrowed == (f not in always), f"{f}: narrowing condition {'missing' if not narrowed else 'on an always-visible field'}"

    @_needs_helm
    def test_account_map_does_not_hash_tenant_id(self, repo_root: Path) -> None:
        """Enrichment is an explicit map (tenant_id string -> AccountID, the
        ledger's), never a hash/derived id (ADR-021 forbids — hash collision
        = cross-tenant merge). The generated map must contain literal pairings,
        and the VRL must abort (fail-closed) on an unmapped tenant."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        vrl = cfg["transforms"]["tenant_project"]["source"]
        assert 'account_map = {"tenant-alpha":1000,"tenant-beta":1001}' in vrl
        # Eligibility + fail-closed aborts present.
        assert 'if .log_type != "federation_audit"' in vrl
        assert "abort" in vrl


# ──────────────────────────────────────────────────────────────────────────────
# Should-have-been-stamped counter (ADR-021 §日誌進入端的契約)
#
# tenant_stamp_check → tenant_stamp_missed (log_to_metric) → the prometheus
# exporter, read by TenantProjectionStampMissing. The behaviour (which rows
# count, under which reason) is pinned by the `stamp-miss:` cases in
# projection_tests.yaml; these pin the wiring the behaviour depends on.
# ──────────────────────────────────────────────────────────────────────────────

def _account_map_block(vrl: str) -> str:
    m = re.search(r"^\s*account_map = (\{.*\})\s*$", vrl, re.M)
    assert m, "no account_map literal in the VRL"
    return m.group(1)


class TestStampMissCounter:
    @_needs_helm
    def test_counter_uses_the_same_map_tenant_project_stamps_from(self, repo_root: Path) -> None:
        """"Not stamped" must mean exactly "tenant_project did not find the
        tenant_id". Both transforms carry the generator's account-map
        placeholder; if they ever diverge, the counter either misses real
        misses or counts rows that were projected."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        project = _account_map_block(cfg["transforms"]["tenant_project"]["source"])
        check = _account_map_block(cfg["transforms"]["tenant_stamp_check"]["source"])
        assert project == check
        assert '"tenant-alpha":1000' in check

    @_needs_helm
    def test_counter_is_rendered_without_any_projection(self, repo_root: Path) -> None:
        """logProjection off is the case where EVERY logs-token row misses
        its partition, so the counter must exist then too (empty map)."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        assert "tenant_project" not in cfg["transforms"]
        check = cfg["transforms"]["tenant_stamp_check"]
        assert re.search(r"account_map = \{\s*\}", check["source"]), "empty map expected"

    @_needs_helm
    def test_counter_reads_demux_and_feeds_only_the_exporter(self, repo_root: Path) -> None:
        """The check is a side branch: it reads demux and its output may reach
        the metrics exporter only, never a store sink (it would write a
        `{reason}` row into the log store)."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        check = cfg["transforms"]["tenant_stamp_check"]
        assert check["type"] == "remap"
        assert check["inputs"] == ["demux"]
        assert check["drop_on_abort"] is True and check["reroute_dropped"] is False
        missed = cfg["transforms"]["tenant_stamp_missed"]
        assert missed["type"] == "log_to_metric"
        assert missed["inputs"] == ["tenant_stamp_check"]
        (metric,) = missed["metrics"]
        assert metric["type"] == "counter"
        assert (metric["namespace"], metric["name"]) == (
            "vector", "tenant_projection_stamp_missed_events_total"), (
            "TenantProjectionStampMissing selects this exact name")
        assert metric["tags"] == {"reason": "{{ reason }}"}
        consumers = {name for section in ("transforms", "sinks")
                     for name, comp in cfg[section].items()
                     if {"tenant_stamp_check", "tenant_stamp_missed"} & set(comp.get("inputs") or [])}
        assert consumers == {"tenant_stamp_missed", "prometheus"}, consumers

    @_needs_helm
    def test_zero_init_covers_exactly_the_reasons_the_vrl_emits(self, repo_root: Path) -> None:
        """increase() sees a first miss only on a series that already exists at
        0. tenant_stamp_zero must therefore initialise every reason the VRL can
        assign, and nothing else (an extra reason is a series no row can ever
        move). Both sides are read from the render, so a reason added to the
        VRL by hand, or dropped from the template's $stampReasons, goes red."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        vrl = cfg["transforms"]["tenant_stamp_check"]["source"]
        # Fail-closed: every assignment to `reason` must be a string literal,
        # or the emitted set cannot be read off the render and this goes red.
        assignments = re.findall(r'^\s*reason\s*=(?!=)\s*(.*?)\s*$', vrl, re.M)
        assert assignments, "no `reason =` assignment found in tenant_stamp_check"
        literals = [re.fullmatch(r'"([^"\\]*)"', a) for a in assignments]
        assert all(literals), f"non-literal reason assignment(s): {assignments}"
        emitted = {m.group(1) for m in literals} - {""}
        assert emitted == {"not_projected", "origin_rejected"}, emitted
        # The event handed to the counter must carry `reason` itself, unchanged.
        assert re.search(r'^\s*\. = \{"reason": reason\}\s*$', vrl, re.M), "reason not passed as-is"
        zero = cfg["sources"]["tenant_stamp_zero"]
        assert zero["type"] == "static_metrics"
        (counter,) = cfg["transforms"]["tenant_stamp_missed"]["metrics"]
        assert zero["namespace"] == counter["namespace"]
        initialised = set()
        for m in zero["metrics"]:
            assert m["name"] == counter["name"], m
            assert m["kind"] == "incremental", m
            assert m["value"] == {"counter": {"value": 0}}, m
            assert set(m["tags"]) == set(counter["tags"]) == {"reason"}, m
            initialised.add(m["tags"]["reason"])
        assert len(zero["metrics"]) == len(initialised), "a reason initialised twice"
        assert initialised == emitted

    @_needs_helm
    def test_zero_init_refreshes_well_inside_the_flush_period(self, repo_root: Path) -> None:
        """The exporter expires a series not refreshed within flush_period_secs.
        The zero source must resend well inside it (the template derives
        interval_secs from flush_period_secs), and the flush period must be
        rendered explicitly rather than left to Vector's default."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        flush = cfg["sinks"]["prometheus"]["flush_period_secs"]
        interval = cfg["sources"]["tenant_stamp_zero"]["interval_secs"]
        assert isinstance(flush, int) and isinstance(interval, int)
        assert 0 < interval and 2 * interval < flush, (interval, flush)

    @_needs_helm
    @pytest.mark.parametrize("interval", [None, "15s", "30s", "60s", "5m", "1m30s"])
    def test_servicemonitor_takes_any_scrape_interval(
            self, repo_root: Path, interval: str | None) -> None:
        """The counter series no longer expires between misses, so the render
        refuses no scrape interval. It still has to stay well under 30m:
        increase(...[1h]) needs two samples in the window, so one miss holds
        TenantProjectionStampMissing for about 1h minus one scrape interval.
        That is documented, not enforced here."""
        sets = {"serviceMonitor.enabled": "true"}
        if interval is not None:
            sets["serviceMonitor.interval"] = interval
        r = _render_result(repo_root / "helm/vector", sets=sets)
        assert r.returncode == 0, r.stderr
        sm = next(d for d in yaml.safe_load_all(r.stdout) if d and d.get("kind") == "ServiceMonitor")
        assert [e["interval"] for e in sm["spec"]["endpoints"]] == [interval or "15s"]

    @_needs_helm
    def test_counter_is_absent_when_metrics_are_off(self, repo_root: Path) -> None:
        """metrics.enabled=false renders no exporter; a log_to_metric with no
        consumer would only cost CPU, so the branch goes with it."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets={"metrics.enabled": "false"}))
        assert "tenant_stamp_check" not in cfg["transforms"]
        assert "tenant_stamp_missed" not in cfg["transforms"]
        assert "tenant_stamp_zero" not in cfg["sources"]
        assert "prometheus" not in cfg["sinks"]


# ──────────────────────────────────────────────────────────────────────────────
# Federation revocation EVIDENCE channel (ADR-028 §證據通道 / #1234)
#
# The reconciler's evidence query returned zero rows forever because the Vector
# source only tailed federation-gateway — tenant-api's `federation_token_revoked`
# events never reached VictoriaLogs at all. The original design assumed they did. These
# tests pin the pipeline shape that closes that gap; the BEHAVIOUR (parse/merge,
# PII drop, no tenant-partition reachability) is pinned by `vector test` in
# helm/vector/tests/projection_tests.yaml.
# ──────────────────────────────────────────────────────────────────────────────

_EVIDENCE_EVENTS = ("federation_token_revoked", "federation_revocation_channel_heartbeat")


class TestFederationEvidenceChannel:
    @_needs_helm
    def test_source_selector_covers_both_producers(self, repo_root: Path) -> None:
        """The single kubernetes_logs source must tail BOTH the gateway and the
        evidence producer. A second `kubernetes_logs` source was rejected: two
        sources sharing one `data_dir` have undocumented checkpoint behaviour and
        overlapping selectors double-ingest. If tenant-api falls out of this
        selector the whole ADR-028 detection plane is DOA again — silently."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        sources = cfg["sources"]
        # Exactly one LOG source. `internal_metrics` (Vector self-telemetry,
        # rendered by default since #1595) is not a log source and does not
        # share the kubernetes_logs checkpoint concern, so it is excluded by
        # type — any second kubernetes_logs source still goes red here. The same
        # holds for `tenant_stamp_zero` (static_metrics: the ADR-021 stamp-miss
        # counter's zero initialiser, metrics only).
        log_sources = [n for n, src in sources.items() if src.get("type") == "kubernetes_logs"]
        assert log_sources == ["kubernetes_logs"], "still exactly one primary source"
        assert set(sources) <= {"kubernetes_logs", "internal_metrics", "tenant_stamp_zero"}, sorted(sources)
        sel = sources["kubernetes_logs"]["extra_label_selector"]
        assert "federation-gateway" in sel, "gateway must stay in scope (#539)"
        assert "tenant-api" in sel, "evidence producer must be in scope (ADR-028 / #1234)"

    @_needs_helm
    def test_split_happens_before_demux_and_keys_on_pristine_kubernetes(
        self, repo_root: Path
    ) -> None:
        """⛔ The split must sit BETWEEN the source and demux, and must key on
        `.kubernetes.*`. demux deep-merges the log payload over the event root,
        so a routing decision made downstream of that merge could be FORGED by a
        log producer. Reading pristine, kubelet-supplied pod metadata is what
        makes the origin decision untrusted-input-proof.

        The overwrite hazard itself is pinned behaviourally by the (F1)/(F2)
        cases in helm/vector/tests/projection_tests.yaml. ⚠️ This docstring used
        to assert that as already-existing fact ("projection_tests.yaml already
        pins the overwrite hazard") — it was not: no fixture forged a
        `kubernetes` key until #1294. The same unfounded claim sat in the
        configmap comment above origin_split; both are corrected together
        because a claim repeated in two places fails in two places."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        split = cfg["transforms"]["origin_split"]
        assert split["type"] == "route"
        assert split["inputs"] == ["kubernetes_logs"], "the split consumes the source directly"
        for name, cond in split["route"].items():
            assert cond.startswith(".kubernetes."), (
                f"origin_split.{name} keys on {cond!r} — it MUST read the pristine "
                ".kubernetes.* metadata, never a payload-controlled field"
            )
        # demux is fed by the gateway branch, NOT the raw source.
        assert cfg["transforms"]["demux"]["inputs"][0] == "origin_split.gateway", (
            "demux must consume the gateway branch — the 'demux only ever sees "
            "gateway-origin rows' precondition is the structural support for "
            "tenant_project's fail-closed guarantee, and it is preserved, not removed"
        )

    @_needs_helm
    def test_route_conditions_are_mutually_exclusive_positive_matches(
        self, repo_root: Path
    ) -> None:
        """Two independent properties, and it matters which one does which job.

        MUTUAL EXCLUSIVITY is what makes a plain `route` (not `exclusive_route`)
        safe: `route` copies an event to EVERY matching output, so two branches
        that could both match would double-write a row into 0:0. Same field,
        two distinct literal constants ⇒ never both.

        NON-exhaustiveness is what makes the PII gate fail in the safe
        direction. An earlier draft wrote the gateway side as the negation
        (`!= evidenceValue`), which is exhaustive: every row the source ever
        collected that was not exactly the evidence producer fell through into
        demux and on to the 30-day 0:0 store — for a mislabelled tenant-api pod
        that means `caller` (operator email) and `remote` (client IP), exactly
        what ADR-028 §事件不帶租戶識別碼 exists to exclude. With two positive matches an
        unrecognised row lands in `origin_split._unmatched`, which nothing
        consumes, so the failure is a DROP. Reverting either branch to a
        negation must fail here."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        routes = cfg["transforms"]["origin_split"]["route"]
        assert set(routes) == {"evidence", "gateway"}
        for name, cond in routes.items():
            assert "!=" not in cond, (
                f"{name!r} branch uses a negation ({cond!r}) — that makes the split "
                "exhaustive, so an unrecognised row is forwarded into demux/0:0 "
                "instead of dropped. Both branches must be positive matches."
            )
        lhs_ev, _, rhs_ev = routes["evidence"].partition(" == ")
        lhs_gw, _, rhs_gw = routes["gateway"].partition(" == ")
        assert rhs_ev and rhs_gw, "both conditions must be simple `==` comparisons"
        assert lhs_ev == lhs_gw, "both branches must test the SAME field"
        assert rhs_ev != rhs_gw, (
            "the two branches must test DISTINCT values — identical values would "
            "send every row down both outputs (route fans out to all matches)"
        )

    @_needs_helm
    def test_evidence_transform_is_failclosed(self, repo_root: Path) -> None:
        """Same fail-closed trio as tenant_project. The PII allowlist below is
        implemented with `abort`, so `drop_on_abort` is what actually enforces
        it — pinned explicitly rather than relying on the default."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        ev = cfg["transforms"]["federation_evidence"]
        assert ev["type"] == "remap"
        assert ev["inputs"] == ["origin_split.evidence"]
        assert ev["drop_on_abort"] is True, "the PII allowlist is built on abort"
        assert ev["drop_on_error"] is True
        assert ev["reroute_dropped"] is False

    @_needs_helm
    def test_evidence_vrl_parses_and_merges_the_payload(self, repo_root: Path) -> None:
        """⛔ THE fatal-omission guard. The reconciler filters on the FIELD
        `event:"federation_token_revoked"` and reads top-level `token_id` /
        `expires_at`. Ship the line without `parse_json(.message)` + deep merge
        and VictoriaLogs stores one opaque `message` string: the field query
        matches nothing, the reconciler still returns zero rows, and the channel
        is a no-op that LOOKS wired up. This was the fatal omission in the first
        draft of the design, so it gets its own test."""
        vrl = _vector_yaml(_render(repo_root / "helm/vector"))["transforms"][
            "federation_evidence"
        ]["source"]
        assert "parse_json(.message)" in vrl
        assert "merge(., object!(parsed), deep: true)" in vrl

    @_needs_helm
    def test_evidence_vrl_drops_everything_but_the_two_events(self, repo_root: Path) -> None:
        """ADR-028 §事件不帶租戶識別碼 PII minimisation. tenant-api's request middleware logs
        `caller` (the operator's EMAIL) and `remote` (client IP) on EVERY
        request; the whole pod stderr must NOT enter a 30-day audit store.

        Pins the WHOLE drop condition, operands AND joiner, as one exact string:
        `ev != A && ev != B`. Asserting only the operands left a mutation hole
        wide enough to disable the channel — see the comment on `expected_cond`
        below."""
        vrl = _vector_yaml(_render(repo_root / "helm/vector"))["transforms"][
            "federation_evidence"
        ]["source"]
        # ⛔ CODE lines only. The VRL carries long comments that quote `&&`, the
        # event names and `del()` while explaining WHY the shape is what it is, so
        # a substring scan over the whole block matches the prose and never fails
        # on a real regression (that already bit the `del()` assertion in the
        # sibling test below).
        code_lines = [ln.strip() for ln in vrl.splitlines()
                      if not ln.lstrip().startswith("#")]
        for event in _EVIDENCE_EVENTS:
            assert any(f'ev != "{event}"' in ln for ln in code_lines), (
                f"{event} must be allowlisted (in CODE, not only in a comment)"
            )
        # ⛔ Pin the JOINER too, not just the operands. The condition is a
        # conjunction of negations, so it is false the moment a row matches
        # EITHER event → only non-evidence rows abort. Flip `&&` to `||` and it
        # becomes true for EVERY row (no single `ev` can equal both names) → every
        # row aborts → the evidence channel is permanently empty, the reconciler
        # is back to zero rows forever, and the #1234 control is a silent no-op
        # again. Before this assertion that mutation passed the entire suite: the
        # other render tests only look for the operands, and the `vector test`
        # cases that would catch it are BEHAVIOURAL — they run against the
        # rendered config, so they go red only if this file's render assertions
        # are not the ones guarding the joiner. Exact-string, so a reordering or
        # a third silently-added operand also has to come through review here.
        expected_cond = ("if " + " && ".join(f'ev != "{e}"' for e in _EVIDENCE_EVENTS)
                         + " {")
        assert expected_cond in code_lines, (
            f"the PII drop condition must be exactly {expected_cond!r} — a `&&`-joined "
            "conjunction of `!=` comparisons in this order. `||` inverts it into "
            "drop-everything (silently empty channel); got: "
            f"{[ln for ln in code_lines if ln.startswith('if ev')]!r}"
        )
        assert vrl.count("abort") >= 2, "parse-failure AND non-evidence rows must both abort"
        # Allowlist, not denylist: there must be no `del(.caller)`-style scrub
        # (which would be fail-OPEN — a future PII field would ride through).
        assert "del(.caller)" not in vrl and "del(.remote)" not in vrl, (
            "PII must be excluded by dropping the ROW (allowlist), not by scrubbing "
            "named fields (a denylist is fail-open for any future field)"
        )

    @_needs_helm
    def test_evidence_vrl_promotes_from_premerge_locals(self, repo_root: Path) -> None:
        """Stream-field promotion must read the locals captured BEFORE the deep
        merge, so a payload field cannot forge `app` / `k8s_namespace` /
        `pod_name` / `pod_node` / `log_type` on a chain-of-custody row."""
        vrl = _vector_yaml(_render(repo_root / "helm/vector"))["transforms"][
            "federation_evidence"
        ]["source"]
        merge_at = vrl.index("merge(., object!(parsed)")
        for local in ("k8s_app", "k8s_ns", "k8s_pod", "k8s_node"):
            assert vrl.index(f"{local} = ") < merge_at, (
                f"{local} must be captured BEFORE the merge (pristine .kubernetes.*)"
            )
        assert ".app = k8s_app" in vrl
        assert ".k8s_namespace = k8s_ns" in vrl
        assert ".pod_name = k8s_pod" in vrl
        assert ".pod_node = k8s_node" in vrl
        # log_type is platform-owned, assigned after the merge (payload can't win).
        assert vrl.index('.log_type = "federation_evidence"') > merge_at
        # Same unconditional correlation id demux stamps — README / runbook /
        # catalogue all claim EVERY row has one.
        assert ".log_event_id = uuid_v7()" in vrl
        # ⛔ NOT `del(.kubernetes)`. The field allowlist rebuilds the event from
        # `kept` and then REPLACES it wholesale, so `.kubernetes` — and every
        # other unlisted key, including ones nobody remembered to name — is
        # structurally absent rather than deleted one remembered name at a time.
        # A `del()` denylist would be fail-open here (the same reasoning
        # tenant_project spells out). Pin the replacement, and pin that it is the
        # LAST thing the transform does, so nothing can be re-added after it.
        assert ". = kept" in vrl, (
            "the evidence row must be rebuilt from the keep-list and replaced "
            "wholesale — a del()-per-field denylist is fail-open"
        )
        assert vrl.rstrip().endswith(". = kept"), (
            "`. = kept` must be the final statement; any assignment after it "
            "would re-admit a field the allowlist just excluded"
        )
        # Comment lines mention `del()` when explaining WHY it is not used, so
        # this has to look at code only — a substring scan over the whole VRL
        # would match the prose and never fail on a real regression.
        code = "\n".join(
            ln for ln in vrl.splitlines() if not ln.lstrip().startswith("#")
        )
        assert "del(" not in code, (
            "no del() in the evidence path — exclusion is by allowlist rebuild, "
            "and a stray del() would signal a drift back to denylist thinking"
        )

    @_needs_helm
    def test_evidence_never_reaches_the_tenant_projection(self, repo_root: Path) -> None:
        """Issue #1234 acceptance criterion 3, pinned at render level (the
        behavioural proof is the `no_outputs_from` in projection_tests.yaml):
        no tenant-facing transform or sink may consume the evidence stream."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        # tenant_project -> tenant_eligible -> demux is the ONLY path in.
        assert cfg["transforms"]["tenant_project"]["inputs"] == ["tenant_eligible"]
        assert cfg["transforms"]["tenant_eligible"]["inputs"] == ["demux"], (
            "the tenant projection must fork off demux ONLY — the evidence stream "
            "is platform-only (0:0) and must be unreachable from any tenant partition"
        )
        assert cfg["transforms"]["tenant_valid"]["inputs"] == ["tenant_project"]
        assert cfg["transforms"]["tenant_fair"]["inputs"] == ["tenant_valid"]
        for name, sink in cfg["sinks"].items():
            if name.startswith("vl_tenant"):
                assert "federation_evidence" not in sink["inputs"], (
                    f"{name} must not consume the evidence stream"
                )

    @_needs_helm
    def test_evidence_channel_survives_reuse_values_upgrade(self, repo_root: Path) -> None:
        """`helm upgrade --reuse-values` from a pre-#1234 release carries no
        `evidenceChannel:` map. The naive `.Values.evidenceChannel.podLabelValue`
        form nil-pointer-panics the render — the same trap the `audit:` block hit
        on the 0.3.x → 0.4.0 path. Render with the whole block deleted."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets={"evidenceChannel": "null"}))
        routes = cfg["transforms"]["origin_split"]["route"]
        assert "tenant-api" in routes["evidence"], "must fall back to the shipped default"
        vrl = cfg["transforms"]["federation_evidence"]["source"]
        for event in _EVIDENCE_EVENTS:
            assert f'ev != "{event}"' in vrl
        # #1288: the namespace binding must also survive the nil path — an
        # upgrader carrying no evidenceChannel map is exactly who would
        # otherwise silently keep the label-only (unbound) split.
        assert '.kubernetes.pod_namespace == "tenant-api"' in routes["evidence"], (
            "the producer binding must default ON through --reuse-values, not "
            "quietly degrade to label-only matching"
        )
        assert '.kubernetes.pod_namespace == "monitoring"' in routes["gateway"]

    @_needs_helm
    def test_producer_namespace_binding_is_on_by_default(self, repo_root: Path) -> None:
        """#1288: both origin-split branches must require the producer's
        namespace, not just its pod label. A pod declares its own labels; it
        cannot choose the namespace it runs in, so this conjunct is the only
        self-assignment-proof half of the split."""
        routes = _vector_yaml(_render(repo_root / "helm/vector"))["transforms"]["origin_split"]["route"]
        assert '.kubernetes.pod_namespace == "tenant-api"' in routes["evidence"]
        assert '.kubernetes.pod_namespace == "monitoring"' in routes["gateway"]

    @_needs_helm
    def test_empty_namespace_disables_binding_without_reverting_to_default(
        self, repo_root: Path
    ) -> None:
        """#1288 escape hatch. `""` must DISABLE the binding, not fall back to
        the shipped default — the trap a bare `default "tenant-api" $ec.X` walks
        into, because Go templates treat "" as falsy. The template distinguishes
        absent (take the default) from explicitly empty (disabled) via hasKey;
        this test is what stops that from being 'simplified' back."""
        routes = _vector_yaml(_render(
            repo_root / "helm/vector",
            sets={"evidenceChannel.podNamespace": ""},
        ))["transforms"]["origin_split"]["route"]
        assert "pod_namespace" not in routes["evidence"], (
            'explicitly empty podNamespace must disable the binding, not silently '
            'restore the default'
        )
        # the other branch is independent
        assert '.kubernetes.pod_namespace == "monitoring"' in routes["gateway"]

    def test_namespace_defaults_have_exactly_one_definition(self, repo_root: Path) -> None:
        """#1288: the producer-namespace defaults and the absent-vs-empty rule
        live ONLY in _helpers.tpl. Two templates consume them — configmap.yaml
        renders the route conditions, NOTES.txt prints them back to the operator
        after install — so a second copy would let what we ENFORCE drift from
        what we TELL the operator we enforce, and only one of the two would be
        covered by the render tests above. This is the hand-copied-contract
        drift class, so pin it at the source: both callers must `include`, and
        neither may hardcode the default.

        No binary needed — deliberately, so it runs even where helm is absent.
        """
        tpl = repo_root / "helm/vector/templates"
        helpers = (tpl / "_helpers.tpl").read_text(encoding="utf-8")
        for name, default in (("vector.evidenceNamespace", '"tenant-api"'),
                              ("vector.gatewayNamespace", '"monitoring"')):
            assert f'define "{name}"' in helpers, f"{name} must be defined in _helpers.tpl"
            assert default in helpers, f"{name}'s default must live in _helpers.tpl"

        for fname in ("configmap.yaml", "NOTES.txt"):
            src = (tpl / fname).read_text(encoding="utf-8")
            assert 'include "vector.evidenceNamespace"' in src, (
                f"{fname} must take the evidence namespace from the shared helper"
            )
            assert 'include "vector.gatewayNamespace"' in src, (
                f"{fname} must take the gateway namespace from the shared helper"
            )
            # The giveaway for a reintroduced copy: the hasKey fallback rebuilt
            # locally. The helper is the only place that pattern belongs.
            for key in ("podNamespace", "gatewayNamespace"):
                assert f'hasKey $ec "{key}"' not in src, (
                    f"{fname} re-implements the {key} fallback — that is the second "
                    f"copy this test exists to prevent; call the helper instead"
                )

    @_needs_helm
    def test_namespace_values_reject_malformed_input(self, repo_root: Path) -> None:
        """#1288: a malformed namespace matches no pod at all, which looks
        exactly like a correctly-configured-but-quiet branch — the silent-
        failure shape this change exists to remove. The schema pattern is
        DNS-1123-label-or-empty so a typo fails at render instead.
        `""` must still be accepted: it is the documented disable switch."""
        for value, should_render in (
            ("tenant-api", True),
            ("", True),                        # the disable switch
            ("Tenant-API", False),             # uppercase is not a valid ns
            ("tenant api", False),             # whitespace
            ("ns-trailing-", False),           # DNS-1123 forbids a trailing dash
            ("app.kubernetes.io/name=x", False),   # a selector, not a namespace
        ):
            r = _render_result(repo_root / "helm/vector",
                               string_sets={"evidenceChannel.podNamespace": value})
            if should_render:
                assert r.returncode == 0, f"{value!r} must be accepted: {r.stderr!r}"
            else:
                assert r.returncode != 0, (
                    f"{value!r} is not a valid namespace and must be rejected at "
                    f"render, not silently match nothing"
                )

    @_needs_helm
    def test_evidence_events_membership_is_enforced(self, repo_root: Path) -> None:
        """#1288 gap 2. The pre-existing guard only rejected an EMPTY list. A
        values override that merely DROPS the revocation event renders a valid
        pipeline where every revocation row aborts while the heartbeat still
        flows — `channel_up` 1, `tamper_suspected` 0, permanently green with no
        evidence, and no attacker needed. Both members are load-bearing."""
        for dropped, remaining in (
            ("federation_token_revoked", "federation_revocation_channel_heartbeat"),
            ("federation_revocation_channel_heartbeat", "federation_token_revoked"),
        ):
            r = _render_result(repo_root / "helm/vector",
                               sets={"evidenceChannel.events": "{%s}" % remaining})
            assert r.returncode != 0, f"dropping {dropped} must fail render"
            assert dropped in r.stderr, (
                f"the render error must name the missing member; got: {r.stderr!r}"
            )

    @_needs_helm
    def test_evidence_keepfields_membership_is_enforced(self, repo_root: Path) -> None:
        """#1288 gap 2, field half. Each of the three is read by name on the
        reconcile path (event=LogsQL filter, token_id=identity of a suspected
        row, expires_at=the expiry-vs-tamper discriminator), so narrowing past
        them empties the detection plane silently."""
        for dropped, remaining in (
            ("token_id", "event,expires_at"),
            ("expires_at", "event,token_id"),
            ("event", "token_id,expires_at"),
        ):
            r = _render_result(repo_root / "helm/vector",
                               sets={"evidenceChannel.keepFields": "{%s}" % remaining})
            assert r.returncode != 0, f"dropping {dropped} must fail render"
            assert dropped in r.stderr

    @_needs_helm
    def test_empty_event_allowlist_fails_render(self, repo_root: Path) -> None:
        """An operator emptying `evidenceChannel.events` is trying to disable the
        PII filter. It must fail LOUDLY at render, not render a broken VRL
        condition (or, worse, one that admits every tenant-api line into the
        audit store). Uses a values file because `--set k=null` deletes the key
        in Helm rather than setting it empty."""
        with tempfile.TemporaryDirectory() as d:
            vf = Path(d) / "empty-events.yaml"
            vf.write_text("evidenceChannel:\n  events: []\n", encoding="utf-8")
            r = subprocess.run(
                ["helm", "template", "t", str(repo_root / "helm/vector"),
                 "-n", "monitoring", "-f", str(vf)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        assert r.returncode != 0, "an empty evidence allowlist must fail render"
        assert "evidenceChannel.events must list at least one" in r.stderr

    @_needs_helm
    def test_misspelled_evidence_channel_key_fails_schema(self, repo_root: Path) -> None:
        """values.schema.json must constrain `evidenceChannel` with
        additionalProperties:false. A MISSPELLED key is the failure mode no other
        guard sees: `podLabelvalue: tenant-api` leaves the real `podLabelValue`
        unset, the template silently falls back to its shipped default, and the
        operator's intended routing never takes effect — no {{ fail }}, no
        `vector validate` error, no behavioural test. (A misspelled VALUE cannot
        be caught by any schema; it surfaces as an empty channel, which is why
        the runbook §8.7 note on the unmonitored discard path exists.)

        This test is also what stops the whole evidenceChannel schema block from
        being deleted silently: without it, `additionalProperties` reverts to the
        JSON-Schema default of true and this render starts passing."""
        r = _render_result(repo_root / "helm/vector",
                           sets={"evidenceChannel.podLabelvalue": "tenant-api"})
        assert r.returncode != 0, (
            "a misspelled evidenceChannel key must be rejected by values.schema.json "
            "(additionalProperties: false), not silently ignored"
        )
        assert "podLabelvalue" in r.stderr, (
            f"schema error must name the offending key; got: {r.stderr!r}"
        )


# ──────────────────────────────────────────────────────────────────────────────
# log-projection generator wiring (ADR-021 §平台副本與租戶副本)
# ──────────────────────────────────────────────────────────────────────────────

def _pod_spec(docs: list[dict]) -> dict:
    return [d for d in docs if d.get("kind") == "DaemonSet"][0]["spec"]["template"]["spec"]


def _generator(docs: list[dict]) -> dict:
    (dep,) = [d for d in docs if d.get("kind") == "Deployment"]
    return dep


class TestLogProjectionGeneratorWiring:
    @_needs_helm
    def test_no_generator_image_is_pinned_until_a_release_has_it(self, repo_root: Path) -> None:
        """The chart is installed from the repo, so a default tag is pulled as
        is: it sets none until a tenant-api release has `log-projection`
        (#4483). Enabled without one, the render fails and says what to set;
        a digest alone is enough, and is what runs."""
        unpinned = {k: v for k, v in _PROJECTION_SETS.items() if "generator.image" not in k}
        r = _render_result(repo_root / "helm/vector", sets=unpinned)
        assert r.returncode != 0, "an enabled generator without an image must not render"
        assert "logProjection.generator.image.tag (or .digest) is required" in r.stderr, r.stderr
        digest = "sha256:" + "a" * 64
        dep = _generator(_render(repo_root / "helm/vector",
                                 sets={**unpinned, "logProjection.generator.image.digest": digest}))
        (gen,) = dep["spec"]["template"]["spec"]["containers"]
        assert gen["image"] == f"ghcr.io/vencil/tenant-api@{digest}"

    @_needs_helm
    def test_the_absent_alert_names_what_the_chart_renders(self, repo_root: Path) -> None:
        """LogProjectionGeneratorAbsent (#4488) matches the generator by the
        Deployment's name in kube-state-metrics and by the metrics Service's
        name as `job`. A literal that drifts from the chart selects nothing,
        and an alert selecting nothing never fires: the one alert meant to
        speak while the generator's own metrics are gone would go silent too."""
        docs = _render(repo_root / "helm/vector", sets=_PROJECTION_SETS)
        dep = _generator(docs)["metadata"]["name"]
        svcs = {d["metadata"]["name"] for d in docs if d.get("kind") == "Service"
                and d["metadata"]["name"].startswith(dep)}
        pack = yaml.safe_load((repo_root / "rule-packs/rule-pack-platform.yaml").read_text(encoding="utf-8"))
        (expr,) = [r["expr"] for g in pack["groups"] for r in g["rules"]
                   if r.get("alert") == "LogProjectionGeneratorAbsent"]
        deployments = set(re.findall(r'deployment="([^"]+)"', expr))
        jobs = set(re.findall(r'job="([^"]+)"', expr))
        assert deployments == {dep}, (deployments, dep)
        assert jobs and jobs <= svcs, (jobs, svcs)

    @_needs_helm
    def test_generator_is_one_deployment_writing_the_output_configmap(self, repo_root: Path) -> None:
        """tenant-api's `log-projection run` runs once per install, as a
        one-replica Deployment (Recreate: one writer at a time), under its own
        service account. It fills the template and writes the output
        ConfigMap; it touches no file Vector reads."""
        dep = _generator(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        assert dep["metadata"]["name"] == "vector-log-projection"
        assert dep["spec"]["replicas"] == 1 and dep["spec"]["strategy"] == {"type": "Recreate"}
        spec = dep["spec"]["template"]["spec"]
        assert spec["serviceAccountName"] == "vector-log-projection"
        (gen,) = spec["containers"]
        assert gen["name"] == "log-projection"
        assert gen["image"] == "ghcr.io/vencil/tenant-api:v9.9.9"
        args = gen["args"]
        assert args[:2] == ["log-projection", "run"]
        assert "--template=/etc/vector-template/vector-template.yaml" in args
        assert "--out-configmap=vector-projection" in args and "--out-namespace=monitoring" in args
        assert "--state-store=configmap" in args
        assert "--state-configmap=tenant-api-state" in args and "--state-namespace=tenant-api" in args
        assert "--confd-index=threshold-config-index" in args and "--confd-namespace=monitoring" in args
        assert not [a for a in args if a.startswith(("--out=", "--vector-metrics-url", "--reload-"))], args
        assert not gen.get("env"), "no env: tenant-api refuses an unknown TA_* variable"
        mounts = {m["name"]: m for m in gen["volumeMounts"]}
        assert set(mounts) == {"config-template", "tmp"}, sorted(mounts)
        assert mounts["config-template"]["readOnly"] is True
        assert mounts["tmp"]["mountPath"] == "/tmp", (
            "the conf.d copy needs a writable /tmp under readOnlyRootFilesystem")
        vols = {v["name"]: v for v in spec["volumes"]}
        assert vols["config-template"]["configMap"]["name"] == "vector-config"
        assert "emptyDir" in vols["tmp"]
        ann = dep["spec"]["template"]["metadata"]["annotations"]
        assert ann.get("checksum/template"), "a new template must roll the generator"

    @_needs_helm
    def test_vector_mounts_the_output_as_a_directory_and_polls_it(self, repo_root: Path) -> None:
        """Vector mounts the output ConfigMap as a directory (a subPath mount is
        never updated) and reloads by polling: the kubelet's `..data` symlink
        swap is not seen by inotify. No sidecar, no init container."""
        spec = _pod_spec(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        assert not spec.get("initContainers")
        assert [c["name"] for c in spec["containers"]] == ["vector"]
        vector = spec["containers"][0]
        assert vector["args"] == ["--config", "/etc/vector/vector.yaml", "--watch-config",
                                  "--watch-config-method=poll", "--watch-config-poll-interval-seconds=15"]
        (mount,) = [m for m in vector["volumeMounts"] if m["name"] == "config"]
        assert mount["mountPath"] == "/etc/vector" and mount["readOnly"] is True and "subPath" not in mount
        vols = {v["name"]: v for v in spec["volumes"]}
        assert vols["config"] == {"name": "config", "configMap": {"name": "vector-projection"}}
        assert spec["serviceAccountName"] == "vector"

    @_needs_helm
    def test_output_configmap_is_rendered_without_data(self, repo_root: Path) -> None:
        """The generator owns the output's data. A rendered `data` would be put
        back over the generator's by every `helm upgrade` (three-way merge) or
        GitOps sync. It is kept on uninstall: `accounts.json` is the AccountID
        guard's memory, and a deleted ConfigMap would hand the next run a
        blank record (#4212 review)."""
        docs = _render(repo_root / "helm/vector", sets=_PROJECTION_SETS)
        (cm,) = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "vector-projection"]
        assert "data" not in cm and "binaryData" not in cm, cm
        assert cm["metadata"].get("annotations", {}).get("helm.sh/resource-policy") == "keep", cm

    @_needs_helm
    def test_nothing_of_it_by_default(self, repo_root: Path) -> None:
        """Default (projection off): no generator, no output ConfigMap, no Role;
        Vector mounts the chart's ConfigMap and loads the rendered vector.yaml."""
        docs = _render(repo_root / "helm/vector")
        spec = _pod_spec(docs)
        vector = [c for c in spec["containers"] if c["name"] == "vector"][0]
        assert vector["args"] == ["--config", "/etc/vector/vector.yaml"]
        assert {v["name"]: v for v in spec["volumes"]}["config"]["configMap"]["name"] == "vector-config"
        assert not [d for d in docs if d.get("kind") in ("Deployment", "Role", "RoleBinding")]
        assert not any("log-projection" in d["metadata"]["name"] or d["metadata"]["name"] == "vector-projection"
                       for d in docs)

    @_needs_helm
    def test_projection_needs_vector_metrics(self, repo_root: Path) -> None:
        """Each Vector pod reports the hash of the config it runs through its
        metrics; without them a pod running an older config is not seen."""
        r = _render_result(repo_root / "helm/vector", sets={**_PROJECTION_SETS, "metrics.enabled": "false"})
        assert r.returncode != 0 and "logProjection.enabled needs metrics.enabled" in r.stderr, r.stderr

    @_needs_helm
    def test_vector_exports_the_hash_of_the_config_it_runs(self, repo_root: Path) -> None:
        """The template carries the hash placeholder once, in a static_metrics
        source wired into the exporter; the generator fills it."""
        docs = _render(repo_root / "helm/vector", sets=_PROJECTION_SETS)
        tpl = _config_map(docs)["data"]["vector-template.yaml"]
        assert tpl.count("__DA_CONFIG_HASH__") == 1
        cfg = _vector_yaml(docs)
        src = cfg["sources"]["projection_config"]
        assert src["type"] == "static_metrics" and src["namespace"] == "vector"
        (m,) = src["metrics"]
        assert m["name"] == "projection_config_info"
        assert re.fullmatch(r"[0-9a-f]{16}", str(m["tags"]["config_hash"])), m
        assert "projection_config" in cfg["sinks"]["prometheus"]["inputs"]

    @_needs_helm
    def test_only_the_generator_reads_configmaps(self, repo_root: Path) -> None:
        """Least privilege across namespaces: `get` on tenant-api's state
        ConfigMap by name, in its namespace; `get`/`update` on the one output
        ConfigMap — no list, watch, create or delete — all bound to the
        generator's own service account. Vector's account reads no ConfigMap:
        conf.d may hold SMTP passwords and webhook URLs. conf.d's read is not
        granted here at all: its ConfigMaps are named by their content, so the
        threshold-exporter chart grants it (tests/helm/test_log_projection_reader.py)."""
        docs = _render(repo_root / "helm/vector", sets=_PROJECTION_SETS)
        roles = {(d["metadata"]["namespace"], d["metadata"]["name"]): d for d in docs if d.get("kind") == "Role"}
        want = {("tenant-api", "vector-log-projection-state"): (["tenant-api-state"], ["get"]),
                ("monitoring", "vector-log-projection-output"): (["vector-projection"], ["get", "update"])}
        assert set(roles) == set(want), sorted(roles)
        for key, (names, verbs) in want.items():
            assert roles[key]["rules"] == [{"apiGroups": [""], "resources": ["configmaps"],
                                            "resourceNames": names, "verbs": verbs}], roles[key]["rules"]
        bindings = [d for d in docs if d.get("kind") == "RoleBinding"]
        assert {(b["metadata"]["namespace"], b["roleRef"]["name"]) for b in bindings} == set(roles)
        for b in bindings:
            assert b["subjects"] == [{"kind": "ServiceAccount", "name": "vector-log-projection",
                                      "namespace": "monitoring"}]
        (cr,) = [d for d in docs if d.get("kind") == "ClusterRole"]
        assert not [r for r in cr["rules"] if "configmaps" in r.get("resources", [])], cr["rules"]

    @_needs_helm
    def test_namespaces_are_required(self, repo_root: Path) -> None:
        for missing in ("logProjection.state.namespace", "logProjection.confd.namespace"):
            r = _render_result(repo_root / "helm/vector", sets={**_PROJECTION_SETS, missing: ""})
            assert r.returncode != 0, f"{missing} empty must not render"
            assert f"{missing} is required" in r.stderr, r.stderr

    @_needs_helm
    def test_generator_pods_are_outside_every_vector_selector(self, repo_root: Path) -> None:
        """The generator's pods carry a name of their own: the DaemonSet, its
        Service and its NetworkPolicy never select them, and the generator's
        Service, ServiceMonitor and NetworkPolicy select only them."""
        docs = _render(repo_root / "helm/vector", sets={**_PROJECTION_SETS, "serviceMonitor.enabled": "true"})
        pod_labels = _generator(docs)["spec"]["template"]["metadata"]["labels"]
        ds = [d for d in docs if d.get("kind") == "DaemonSet"][0]

        def selects(sel: dict, labels: dict) -> bool:
            return all(labels.get(k) == v for k, v in sel.items())

        assert not selects(ds["spec"]["selector"]["matchLabels"], pod_labels)
        for d in docs:
            name = d["metadata"]["name"]
            sel = {"Service": lambda d: d["spec"].get("selector") or {},
                   "NetworkPolicy": lambda d: d["spec"]["podSelector"]["matchLabels"],
                   "ServiceMonitor": lambda d: d["spec"]["selector"]["matchLabels"]}.get(d.get("kind"))
            if sel is None:
                continue
            if name.startswith("vector-log-projection"):
                sel_d = {k: v for k, v in sel(d).items() if k != "dynamic-alerting.io/scrape"}
                assert selects(sel_d, pod_labels), name
            else:
                sel_d = {k: v for k, v in sel(d).items() if k != "dynamic-alerting.io/scrape"}
                assert not selects(sel_d, pod_labels), f"{d['kind']} {name} selects the generator"
        (svc,) = [d for d in docs if d.get("kind") == "Service" and d["metadata"]["name"] == "vector-log-projection-metrics"]
        assert svc["metadata"]["labels"]["dynamic-alerting.io/scrape"] == "platform"
        ann = svc["metadata"]["annotations"]
        assert (ann["prometheus.io/scrape"], ann["prometheus.io/port"]) == ("true", "9599")
        (np,) = [d for d in docs if d.get("kind") == "NetworkPolicy" and d["metadata"]["name"] == "vector-log-projection"]
        assert np["spec"]["ingress"][0]["ports"] == [{"protocol": "TCP", "port": 9599}]
        (gen,) = _generator(docs)["spec"]["template"]["spec"]["containers"]
        assert {"name": "proj-metrics", "containerPort": 9599, "protocol": "TCP"} in gen["ports"]

    @_needs_helm
    def test_generator_is_least_privilege_non_root(self, repo_root: Path) -> None:
        dep = _generator(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        (gen,) = dep["spec"]["template"]["spec"]["containers"]
        sc = gen["securityContext"]
        assert sc["runAsNonRoot"] is True and sc["runAsUser"] == 65532 and sc["runAsGroup"] == 65532
        assert sc["capabilities"] == {"drop": ["ALL"]}
        assert sc["readOnlyRootFilesystem"] is True
        assert sc["allowPrivilegeEscalation"] is False
        assert sc["seccompProfile"]["type"] == "RuntimeDefault"
        assert gen["resources"]["limits"]["memory"]


# ──────────────────────────────────────────────────────────────────────────────
# VictoriaLogs Layer-1 search guardrails
# ──────────────────────────────────────────────────────────────────────────────

class TestVictoriaLogsLayer1Flags:
    @_needs_helm
    def test_search_flags_render_into_args(self, repo_root: Path) -> None:
        docs = _render(repo_root / "helm/victorialogs")
        dep = [d for d in docs if d.get("kind") == "Deployment"][0]
        args = dep["spec"]["template"]["spec"]["containers"][0]["args"]
        joined = "\n".join(args)
        assert "-search.maxQueryTimeRange=7d" in joined
        assert "-search.maxQueryDuration=25s" in joined
        assert "-search.maxConcurrentRequests=6" in joined
        assert "-search.maxQueueDuration=10s" in joined

    @_needs_helm
    def test_max_query_duration_strictly_below_gateway_timeout(self, repo_root: Path) -> None:
        """⛔ Cascading timeout (Gemini fold-in): storage maxQueryDuration MUST
        be < the gateway route timeout (30s) so VictoriaLogs aborts FIRST and
        never leaves a zombie query holding a concurrency slot after the
        gateway gave up. Parse the rendered flag and compare numerically."""
        docs = _render(repo_root / "helm/victorialogs")
        dep = [d for d in docs if d.get("kind") == "Deployment"][0]
        args = dep["spec"]["template"]["spec"]["containers"][0]["args"]
        dur = next(a for a in args if a.startswith("-search.maxQueryDuration="))
        secs = _dur_to_seconds(dur.split("=", 1)[1])
        GATEWAY_TIMEOUT_S = 30
        assert secs < GATEWAY_TIMEOUT_S, (
            f"maxQueryDuration {secs}s must be < gateway {GATEWAY_TIMEOUT_S}s "
            "(cascading-timeout: storage must abort before the gateway)"
        )

    @_needs_helm
    def test_search_flags_overridable_via_extraargs(self, repo_root: Path) -> None:
        """extraArgs is rendered AFTER the search flags, so a duplicate wins
        (last-flag-wins). Operators must be able to retune without forking."""
        docs = _render(repo_root / "helm/victorialogs",
                       sets={"extraArgs[0]": "-search.maxConcurrentRequests=12"})
        dep = [d for d in docs if d.get("kind") == "Deployment"][0]
        args = dep["spec"]["template"]["spec"]["containers"][0]["args"]
        # Both present; the override appears last.
        idx_default = max(i for i, a in enumerate(args) if a == "-search.maxConcurrentRequests=6")
        idx_override = max(i for i, a in enumerate(args) if a == "-search.maxConcurrentRequests=12")
        assert idx_override > idx_default, "extraArgs override must come after the default"


# ──────────────────────────────────────────────────────────────────────────────
# AC behavior gate — vector validate + vector test
# ──────────────────────────────────────────────────────────────────────────────

def _render_vector_config_to_tmp(repo_root: Path, tmp: Path) -> Path:
    """helm template the vector chart with logProjection on, fill the template
    with tenant-api's generator for the fixture, and write what it wrote (the
    file the sidecar gives Vector) where `vector` can load it."""
    path = tmp / "rendered-vector.yaml"
    path.write_text(_vector_text(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS)),
                    encoding="utf-8")
    return path


class TestVectorValidateAndTest:
    @_needs_vector
    def test_vector_validate_default_config(self, repo_root: Path) -> None:
        """`vector validate` on the DEFAULT (projection-disabled) render —
        codifies runbook §4.4. -ne (no-environment) skips healthchecks /
        env-var requirements so it validates offline in CI."""
        cfg = _vector_yaml(_render(repo_root / "helm/vector"))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "vector.yaml"
            p.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
            r = subprocess.run(["vector", "validate", "--no-environment", str(p)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            assert r.returncode == 0, f"vector validate failed:\n{r.stdout}\n{r.stderr}"

    @_needs_vector
    def test_vector_validate_projection_config(self, repo_root: Path) -> None:
        """`vector validate` on the generator's output for the fixture — the
        tenant transforms + static sinks it fills in must be valid Vector config
        + valid VRL."""
        with tempfile.TemporaryDirectory() as d:
            p = _render_vector_config_to_tmp(repo_root, Path(d))
            r = subprocess.run(["vector", "validate", "--no-environment", str(p)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            assert r.returncode == 0, f"vector validate failed:\n{r.stdout}\n{r.stderr}"

    @_needs_vector
    def test_vector_unit_tests_pass(self, repo_root: Path) -> None:
        """`vector test` runs helm/vector/tests/projection_tests.yaml against
        the generator's output for the fixture: the AC behavior suite (negative topology-strip
        assertion, fail-closed on blank/unknown/parse-error tenant_id,
        log_event_id in both copies, operational stays 0:0)."""
        tests_file = repo_root / "helm/vector/tests/projection_tests.yaml"
        assert tests_file.exists(), "projection_tests.yaml must ship with the chart"
        with tempfile.TemporaryDirectory() as d:
            cfg_path = _render_vector_config_to_tmp(repo_root, Path(d))
            r = subprocess.run(["vector", "test", str(cfg_path), str(tests_file)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            assert r.returncode == 0, f"vector test failed:\n{r.stdout}\n{r.stderr}"

    @_needs_vector
    def test_stamp_miss_series_starts_at_zero_and_outlives_the_flush_period(
            self, repo_root: Path) -> None:
        """`vector test` runs transforms only, so the zero initialiser (a
        source) and the exporter's expiry are proven here by running Vector:
        the rendered stamp-miss components, with an http_server source standing
        in for demux. Both reasons are served at 0 before any row; one
        not_projected row moves its series to 1; three flush periods later both
        series are still served. The flush period is scaled down to keep this
        quick, with the zero interval scaled by the rendered ratio."""
        import socket
        import time
        import urllib.request

        def _free_port() -> int:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]

        def _series(url: str) -> dict[str, float]:
            body = urllib.request.urlopen(url, timeout=2).read().decode()
            out = {}
            for line in body.splitlines():
                m = re.match(r'vector_tenant_projection_stamp_missed_events_total\{reason="(\w+)"\} (\S+)', line)
                if m:
                    out[m.group(1)] = float(m.group(2))
            return out

        def _wait_for(url: str, want: dict[str, float], deadline_s: float) -> dict[str, float]:
            end = time.monotonic() + deadline_s
            got: dict[str, float] = {}
            while time.monotonic() < end:
                try:
                    got = _series(url)
                except OSError:
                    got = {}
                if got == want:
                    return got
                time.sleep(0.25)
            return got

        cfg = _vector_yaml(_render(repo_root / "helm/vector", sets=_PROJECTION_SETS))
        flush, zero_iv = (cfg["sinks"]["prometheus"]["flush_period_secs"],
                          cfg["sources"]["tenant_stamp_zero"]["interval_secs"])
        test_flush = 4
        test_iv = max(1, test_flush * zero_iv // flush)
        in_port, out_port = _free_port(), _free_port()
        with tempfile.TemporaryDirectory() as d:
            run_cfg = {
                "data_dir": d,
                "sources": {
                    "internal_metrics": cfg["sources"]["internal_metrics"],
                    "tenant_stamp_zero": {**cfg["sources"]["tenant_stamp_zero"], "interval_secs": test_iv},
                    "demux": {"type": "http_server", "address": f"127.0.0.1:{in_port}",
                              "decoding": {"codec": "json"}},
                },
                "transforms": {k: cfg["transforms"][k] for k in ("tenant_stamp_check", "tenant_stamp_missed")},
                "sinks": {"prometheus": {**cfg["sinks"]["prometheus"],
                                         "address": f"127.0.0.1:{out_port}",
                                         "flush_period_secs": test_flush}},
            }
            # A subset of the config: the exporter keeps only the inputs in it.
            kept = {*run_cfg["sources"], *run_cfg["transforms"]}
            prom = run_cfg["sinks"]["prometheus"]
            prom["inputs"] = [i for i in prom["inputs"] if i in kept]
            p = Path(d) / "run.yaml"
            p.write_text(yaml.safe_dump(run_cfg, sort_keys=False), encoding="utf-8")
            proc = subprocess.Popen(["vector", "--config", str(p)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                url = f"http://127.0.0.1:{out_port}/metrics"
                before = _wait_for(url, {"not_projected": 0.0, "origin_rejected": 0.0}, 20)
                assert before == {"not_projected": 0.0, "origin_rejected": 0.0}, before
                row = json.dumps({"log_type": "federation_audit", "tenant_id": "tenant-gamma",
                                  "account_id": "1002", "upstream": "10.42.7.13:9428",
                                  "status": 200}).encode()
                req = urllib.request.Request(f"http://127.0.0.1:{in_port}/", data=row,
                                             headers={"content-type": "application/json"})
                assert urllib.request.urlopen(req, timeout=5).status == 200
                after = _wait_for(url, {"not_projected": 1.0, "origin_rejected": 0.0}, 10)
                assert after == {"not_projected": 1.0, "origin_rejected": 0.0}, after
                time.sleep(3 * test_flush)
                later = _series(url)
                assert later == {"not_projected": 1.0, "origin_rejected": 0.0}, (
                    f"series expired {3 * test_flush}s after the increment: {later}")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()

    @_needs_vector
    def test_additional_sink_env_var_interpolation_as_deployed(self, repo_root: Path) -> None:
        """The documented SIEM credential pattern — `default_token: ${SPLUNK_TOKEN}`
        in an additionalSinks entry — validated under the SAME Vector env the
        DaemonSet ships (read from the rendered manifest, not hard-coded), so this
        mirrors the deployed behaviour rather than `vector validate`'s default.

        Unset → the load fails naming the var (the misconfiguration is loud);
        set → valid. Without the chart's VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION
        both cases are rc 0 and the literal `${SPLUNK_TOKEN}` becomes the token."""
        docs = _render(repo_root / "helm/vector", sets={
            "additionalSinks[0].name": "splunk_compliance",
            "additionalSinks[0].type": "splunk_hec_logs",
            "additionalSinks[0].inputs": "{demux,federation_evidence}",
            "additionalSinks[0].endpoint": "https://splunk.example.com:8088",
            "additionalSinks[0].default_token": "${SPLUNK_TOKEN}",
            "additionalSinks[0].encoding.codec": "json",
        })
        ds = [d for d in docs if d.get("kind") == "DaemonSet"][0]
        vector = [c for c in ds["spec"]["template"]["spec"]["containers"] if c["name"] == "vector"][0]
        # Only literal-valued env reaches a local run; fieldRef entries are pod metadata.
        deployed_env = {e["name"]: e["value"] for e in vector["env"] if "value" in e}
        cm = [d for d in docs if d.get("kind") == "ConfigMap"
              and "vector-config" in d["metadata"]["name"]][0]
        assert "${SPLUNK_TOKEN}" in cm["data"]["vector.yaml"], "fixture sink did not render"
        base_env = {k: v for k, v in os.environ.items()
                    if k != "SPLUNK_TOKEN" and not k.startswith("VECTOR_")}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "vector.yaml"
            p.write_text(cm["data"]["vector.yaml"], encoding="utf-8")

            def _validate(extra: dict[str, str]) -> subprocess.CompletedProcess:
                return subprocess.run(
                    ["vector", "validate", "--no-environment", str(p)],
                    env={**base_env, **deployed_env, **extra},
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)

            unset = _validate({})
            assert unset.returncode != 0, (
                "an unset ${SPLUNK_TOKEN} must fail the load under the deployed env — "
                f"rc 0 means interpolation is off and the literal ships as the token:\n{unset.stdout}"
            )
            assert "SPLUNK_TOKEN" in unset.stdout + unset.stderr, unset.stdout + unset.stderr
            ok = _validate({"SPLUNK_TOKEN": "smoke-test-token"})
            assert ok.returncode == 0, f"vector validate failed with the var set:\n{ok.stdout}\n{ok.stderr}"
