"""test_helm_chart_log_aggregation.py — #539 chart invariants

Pins behaviors of the three #539 charts (helm/victorialogs, helm/vector,
helm/chargeback-aggregator) that future contributors could silently break
when editing values / templates / VRL. Each test maps to a specific
design decision documented in:

  - #539 issue body (§2 hard rule, §3 schema, §7 non-goals)
  - docs/internal/platform-log-aggregation-runbook.md
  - PR #565 description (red-team T2-2 + T4-4 patches)

Render-required tests invoke `helm template`; gated on `helm` being on
PATH (matches the openssl-gating pattern in test_federation_keygen.py).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml


# ── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def repo_root() -> Path:
    return Path(__file__).parent.parent.parent


_needs_helm = pytest.mark.needs_helm


# Charts that refuse to render under bare defaults by design get their render
# base (baseline_args, check_iac_helm.RENDER_BASE_VALUES): helm/victorialogs
# defaults to auth.mode=enforce and needs a Secret named per consumer (#1295).
# Applied before any --set.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "helm"))
from _render_baseline import baseline_args  # noqa: E402
import _helm  # noqa: E402


def _render(chart_dir: Path, *, sets: dict[str, str] | None = None,
            values_file: Path | None = None) -> list[dict]:
    """helm template the chart, return list of parsed manifests."""
    cmd = _helm.argv(chart_dir, "-n", "monitoring", *baseline_args(chart_dir),
                     release="test-release")
    for k, v in (sets or {}).items():
        cmd += ["--set", f"{k}={v}"]
    if values_file is not None:
        cmd += ["-f", str(values_file)]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=30)
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def _render_failing(chart_dir: Path, sets: dict[str, str]) -> subprocess.CompletedProcess:
    """helm template expected to fail; return CompletedProcess so caller asserts stderr."""
    cmd = _helm.argv(chart_dir, "-n", "monitoring", *baseline_args(chart_dir),
                     release="test-release")
    for k, v in sets.items():
        cmd += ["--set", f"{k}={v}"]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=30)


# ──────────────────────────────────────────────────────────────────────────────
# helm/victorialogs
# ──────────────────────────────────────────────────────────────────────────────

class TestVictoriaLogs:
    """victorialogs chart invariants."""

    def test_chart_yaml_valid(self, repo_root: Path) -> None:
        chart = yaml.safe_load((repo_root / "helm/victorialogs/Chart.yaml").read_text(encoding="utf-8"))
        assert chart["name"] == "victorialogs"
        assert chart["apiVersion"] == "v2"
        # Image tag pinned (not latest)
        values = yaml.safe_load((repo_root / "helm/victorialogs/values.yaml").read_text(encoding="utf-8"))
        assert values["image"]["tag"] and values["image"]["tag"] != "latest"

    def test_persistence_default_size_matches_runbook(self, repo_root: Path) -> None:
        """runbook §5 capacity formula expects ~30GiB default; smaller silently
        produces a too-small PVC on cluster install."""
        values = yaml.safe_load((repo_root / "helm/victorialogs/values.yaml").read_text(encoding="utf-8"))
        assert values["persistence"]["size"] == "30Gi", (
            "default size should match runbook §5 capacity formula"
        )

    @_needs_helm
    def test_networkpolicy_enabled_by_default(self, repo_root: Path) -> None:
        """Red-team T2-2: vlogs HTTP API has no built-in auth; NetworkPolicy
        is the perimeter. Disabling it by default would re-open the gap."""
        docs = _render(repo_root / "helm/victorialogs")
        np = [d for d in docs if d.get("kind") == "NetworkPolicy"]
        assert len(np) == 1, "NetworkPolicy must render by default"

    @_needs_helm
    def test_networkpolicy_is_rendered_from_the_consumer_registry(self, repo_root: Path) -> None:
        """#1295 PR2: the store's ingress peers are EXACTLY one per
        `auth.consumers[].from` plus one per `networkPolicy.scrapers`, computed
        here from values.yaml — not a second hand-written list. Equality: a
        consumer whose row is dropped is severed, an extra row is an
        unreviewed widening.

        ⛔ This says the manifest matches the registry, NOT that the port is
        protected: a `podLabels`-only peer matches self-declared labels in the
        store's namespace (see the template's header). Whether each row really
        admits its consumer's pods is tests/k8s/test_log_store_connectivity.py."""
        values = yaml.safe_load((repo_root / "helm/victorialogs/values.yaml").read_text(encoding="utf-8"))

        def peer(frm: dict) -> dict:
            out = {}
            if frm.get("namespace"):
                out["namespaceSelector"] = {"matchLabels": {"kubernetes.io/metadata.name": frm["namespace"]}}
            if frm.get("podLabels"):
                out["podSelector"] = {"matchLabels": frm["podLabels"]}
            return out

        expected = ([peer(c["from"]) for c in values["auth"]["consumers"]]
                    + [peer(s) for s in values["networkPolicy"]["scrapers"]])
        docs = _render(repo_root / "helm/victorialogs")
        np = [d for d in docs if d.get("kind") == "NetworkPolicy"][0]
        assert len(np["spec"]["ingress"]) == 1, np["spec"]["ingress"]
        assert np["spec"]["ingress"][0]["from"] == expected
        assert np["spec"]["ingress"][0]["ports"] == [{"port": values["listenPort"], "protocol": "TCP"}]

    @_needs_helm
    def test_networkpolicy_admits_vector_by_namespace_and_label(self, repo_root: Path) -> None:
        """#1018 PSS carve-out: Vector ships from its dedicated `vector`
        namespace — dropping the namespace silently severs ingest. Its label
        rides in the same peer, so another pod in that namespace is not
        admitted."""
        docs = _render(repo_root / "helm/victorialogs")
        np = [d for d in docs if d.get("kind") == "NetworkPolicy"][0]
        assert {
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "vector"}},
            "podSelector": {"matchLabels": {"app.kubernetes.io/name": "vector"}},
        } in np["spec"]["ingress"][0]["from"]


# ──────────────────────────────────────────────────────────────────────────────
# helm/vector
# ──────────────────────────────────────────────────────────────────────────────

class TestVector:
    """vector chart invariants."""

    def test_chart_yaml_valid(self, repo_root: Path) -> None:
        chart = yaml.safe_load((repo_root / "helm/vector/Chart.yaml").read_text(encoding="utf-8"))
        assert chart["name"] == "vector"
        assert chart["apiVersion"] == "v2"

    @_needs_helm
    def test_vrl_has_rulegroup_override(self, repo_root: Path) -> None:
        """Phase 2: Prometheus rule evaluations must bucket as `platform`, not
        billed to a tenant. The VRL `ruleGroup`-presence check is what makes
        that true; removing it silently mis-bills."""
        docs = _render(repo_root / "helm/vector")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        vrl = yaml.safe_load(cm["data"]["vector.yaml"])["transforms"]["demux"]["source"]
        assert "ruleGroup" in vrl, "VRL must check ruleGroup for platform-bucket override"
        assert "del(.tenant_id)" in vrl, "ruleGroup override must del the regex-extracted tenant"

    @_needs_helm
    def test_vrl_tenant_regex_matches_tenant_not_tenant_id(self, repo_root: Path) -> None:
        """federation-proxy injects `{tenant="X"}` (not `tenant_id`); regex MUST
        match the actual label. See ADR-404 (docs/adr/404-tenants-pull-their-own-metrics-back.md)."""
        docs = _render(repo_root / "helm/vector")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        vrl = yaml.safe_load(cm["data"]["vector.yaml"])["transforms"]["demux"]["source"]
        assert 'tenant="' in vrl, "regex must match `tenant=\"X\"` (the data-layer label)"
        assert 'tenant_id="(?P' not in vrl, "regex must NOT match tenant_id= (would never fire)"

    @_needs_helm
    def test_vrl_hoists_cost_fields_in_seconds(self, repo_root: Path) -> None:
        """Phase 2 self-review unit fix: Prometheus emits *Total*Time in
        SECONDS. Renaming to `_ms` would under-bill by 1000×."""
        docs = _render(repo_root / "helm/vector")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        vrl = yaml.safe_load(cm["data"]["vector.yaml"])["transforms"]["demux"]["source"]
        assert ".exec_time_s" in vrl and ".eval_time_s" in vrl
        assert ".exec_time_ms" not in vrl and ".eval_time_ms" not in vrl

    @_needs_helm
    def test_buffer_block_shorthand_guard(self, repo_root: Path) -> None:
        """Phase 3 self-review: _buffer_when_full=block violates §2; must
        fail template render."""
        r = _render_failing(repo_root / "helm/vector", {
            "additionalSinks[0].name": "bad",
            "additionalSinks[0].type": "http",
            "additionalSinks[0]._buffer_when_full": "block",
        })
        assert r.returncode != 0
        assert "§2 hard rule" in r.stderr, "fail message must reference §2"
        # The way out it names must work: Vector has no drop_oldest, and the
        # chart refuses an own `buffer:` with block as well.
        assert "drop_newest" in r.stderr
        assert "drop_oldest" not in r.stderr
        assert "your own `buffer:`" not in r.stderr

    @_needs_helm
    def test_buffer_block_full_block_guard(self, repo_root: Path) -> None:
        """Red-team T4-4: operator-supplied `buffer: {when_full: block}` MUST
        also fail (the shorthand-only guard was bypassable)."""
        r = _render_failing(repo_root / "helm/vector", {
            "additionalSinks[0].name": "bad",
            "additionalSinks[0].type": "http",
            "additionalSinks[0].buffer.type": "memory",
            "additionalSinks[0].buffer.when_full": "block",
        })
        assert r.returncode != 0
        assert "§2 hard rule" in r.stderr

    @_needs_helm
    def test_vrl_origin_filter_default_on(self, repo_root: Path) -> None:
        """#566 T2-1: VRL must reclassify federation_audit rows whose
        pod_owner doesn't match the gateway Deployment prefix as
        suspicious_audit. If someone removes the filter the spoof
        detection silently disappears."""
        docs = _render(repo_root / "helm/vector")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        vrl = yaml.safe_load(cm["data"]["vector.yaml"])["transforms"]["demux"]["source"]
        assert "suspicious_audit" in vrl
        assert '"federation-gateway-"' in vrl
        # #1293: the compare MUST run on the Kind-stripped owner. Asserting the
        # bare `starts_with(owner` would not catch a revert — it is a prefix of
        # `starts_with(owner_name`, so the broken form satisfies it too. Pin the
        # strip itself and the exact argument.
        assert "replace(owner, r'^[^/]*/', \"\")" in vrl, (
            "pod_owner is rendered by Vector as '<Kind>/<Name>'; without the strip "
            "the prefix compare never matches and every real gateway audit row is "
            "reclassified (#1293)"
        )
        assert "starts_with(owner_name," in vrl, (
            "the prefix test must consume the STRIPPED owner, not the raw field (#1293)"
        )
        # The behavioural half of this guard lives in
        # helm/vector/tests/projection_tests.yaml cases (O1)/(O2)/(O3), run by `vector test`.

    @_needs_helm
    def test_vrl_origin_filter_disabled_with_empty_prefix(self, repo_root: Path) -> None:
        """Empty audit.gatewayPodOwnerPrefix disables the check (escape hatch
        for non-default Deployment names). Must skip the VRL clause entirely
        — leaving a no-op `if starts_with("", ...)` would be a foot-gun."""
        docs = _render(repo_root / "helm/vector", sets={"audit.gatewayPodOwnerPrefix": ""})
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        vrl = yaml.safe_load(cm["data"]["vector.yaml"])["transforms"]["demux"]["source"]
        assert "suspicious_audit" not in vrl

    @_needs_helm
    def test_vrl_origin_filter_nil_audit_block_safe(self, repo_root: Path) -> None:
        """`helm upgrade --reuse-values` from 0.3.x → 0.4.0 doesn't carry the
        new `audit:` map; without nil-safe templating the render panics with
        `nil pointer evaluating interface{}.gatewayPodOwnerPrefix`. Exercise
        the upgrade path by deleting the whole audit block."""
        docs = _render(repo_root / "helm/vector", sets={"audit": "null"})
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        # Render must succeed; the clause is correctly absent (treated as empty).
        vrl = yaml.safe_load(cm["data"]["vector.yaml"])["transforms"]["demux"]["source"]
        assert "suspicious_audit" not in vrl

    @_needs_helm
    def test_evidence_transform_exists_and_is_wired_to_the_store(
        self, repo_root: Path
    ) -> None:
        """ADR-406 §證據通道 / #1234. Every other test in this class inspects
        `transforms.demux.source` only, so the whole second ingest path is
        outside their field of view — a change that deleted it would leave this
        class green. Pin the two structural facts that make the federation
        revocation audit trail actually land in VictoriaLogs: the transform
        exists, and the primary sink consumes it. (Its VRL behaviour and the
        pre-demux routing are pinned in test_vector_projection_vrl.py +
        helm/vector/tests/projection_tests.yaml.)"""
        docs = _render(repo_root / "helm/vector")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        cfg = yaml.safe_load(cm["data"]["vector.yaml"])
        assert "federation_evidence" in cfg["transforms"], (
            "the ADR-406 evidence transform must render — without it tenant-api's "
            "revocation events never reach the store and the reconciler is a no-op"
        )
        assert "federation_evidence" in cfg["sinks"]["victorialogs"]["inputs"], (
            "the primary 0:0 sink must consume the evidence stream"
        )
        assert "origin_split" in cfg["transforms"], "the pre-demux origin split must render"

    @_needs_helm
    def test_additional_sink_buffer_memory_default(self, repo_root: Path) -> None:
        """#566 B-1: default `memory` buffer (current Phase 3 behavior) — no
        regression on existing deployments."""
        docs = _render(repo_root / "helm/vector", sets={
            "additionalSinks[0].name": "t",
            "additionalSinks[0].type": "http",
            "additionalSinks[0].uri": "http://x",
        })
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        sink = yaml.safe_load(cm["data"]["vector.yaml"])["sinks"]["t"]
        buf = sink["buffer"]
        assert buf["type"] == "memory"
        assert buf["when_full"] == "drop_newest"
        assert buf["max_events"] == 10000
        assert "max_size" not in buf, "memory buffer must not get max_size (Vector rejects)"

    @_needs_helm
    def test_additional_sink_buffer_disk_mode(self, repo_root: Path) -> None:
        """#566 B-1: `_buffer_type: disk` renders disk buffer with `max_size`
        (bytes) instead of `max_events`. Vector rejects the wrong knob, so
        the chart must switch field names — getting this wrong = sink fails
        to start with a config-validation error."""
        docs = _render(repo_root / "helm/vector", sets={
            "additionalSinks[0].name": "t",
            "additionalSinks[0].type": "http",
            "additionalSinks[0].uri": "http://x",
            "additionalSinks[0]._buffer_type": "disk",
        })
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        buf = yaml.safe_load(cm["data"]["vector.yaml"])["sinks"]["t"]["buffer"]
        assert buf["type"] == "disk"
        assert buf["when_full"] == "drop_newest"  # §2 stays default even with disk
        assert "max_size" in buf
        assert "max_events" not in buf, "disk buffer must not get max_events (Vector rejects)"

    @_needs_helm
    def test_additional_sink_buffer_disk_max_size_renders_as_integer(self, repo_root: Path) -> None:
        """#566 B-1 runtime catch: helm/sprig round-trips large numbers
        through float, so `max_size: 268435488` rendered as `2.68435488e+08`
        — Vector's BufferConfig rejects with an unhelpful "untagged enum"
        error. The `| int64` cast forces integer rendering. Without it,
        every operator who sets a disk buffer size between 2^28 and 2^53
        hits a cryptic config-parse failure."""
        docs = _render(repo_root / "helm/vector", sets={
            "additionalSinks[0].name": "t",
            "additionalSinks[0].type": "http",
            "additionalSinks[0]._buffer_type": "disk",
            "additionalSinks[0]._buffer_max_size": "268435488",  # 256 MiB + 32 bytes — the smallest accepted size
        })
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "vector-config" in d["metadata"]["name"]][0]
        # parse-then-introspect: PyYAML would silently coerce the float
        # form back to a number; the bug is in the STRING form Vector sees
        # before parsing. So inspect the raw text.
        raw = cm["data"]["vector.yaml"]
        # Find the max_size line within the t sink block
        for line in raw.splitlines():
            if "max_size:" in line:
                value_part = line.split("max_size:", 1)[1].strip()
                assert value_part == "268435488", (
                    f"max_size must render as bare integer, got {value_part!r} "
                    "(float scientific notation breaks Vector's BufferConfig parser)"
                )
                break
        else:
            raise AssertionError("max_size line not found in rendered vector.yaml")

    @_needs_helm
    def test_additional_sink_buffer_unknown_type_fails(self, repo_root: Path) -> None:
        """Anything other than memory/disk must fail template render —
        otherwise Vector starts but the buffer config is wrong."""
        r = _render_failing(repo_root / "helm/vector", {
            "additionalSinks[0].name": "t",
            "additionalSinks[0].type": "http",
            "additionalSinks[0]._buffer_type": "ramdisk",
        })
        assert r.returncode != 0
        assert "must be" in r.stderr and "memory" in r.stderr

    @_needs_helm
    def test_image_digest_knob(self, repo_root: Path) -> None:
        """#566 T5 knob + #902 L2 pin: the chart now SHIPS a pinned digest by
        default (`repo:tag@sha256:...`); the knob can be cleared
        (`--set image.digest=""` → `repo:tag`) or overridden. Templating the
        @-form wrong silently ships a colon-without-digest and kubelet falls
        back to tag pulls — defeating the pinning."""
        def _image(sets=None):
            docs = _render(repo_root / "helm/vector", sets=sets) if sets else _render(repo_root / "helm/vector")
            ds = [d for d in docs if d.get("kind") == "DaemonSet"][0]
            return ds["spec"]["template"]["spec"]["containers"][0]["image"]

        # Default now ships a pinned digest (#902 L2).
        assert "@sha256:" in _image(), "default should now ship a pinned digest (#902 L2)"
        # Cleared digest → plain repo:tag (knob still works).
        assert "@" not in _image({"image.digest": ""}), "cleared digest must NOT add @"
        # Overridden digest → that @sha256: appended.
        assert _image({"image.digest": "sha256:0123456789abcdef"}).endswith("@sha256:0123456789abcdef")

    @_needs_helm
    def test_extra_env_renders_into_daemonset(self, repo_root: Path) -> None:
        """Phase 3 self-review: SIEM creds need to flow via extraEnv. If the
        knob doesn't render, the documented example breaks: with interpolation
        on (next test) an unset `${SPLUNK_TOKEN}` fails the config load."""
        docs = _render(repo_root / "helm/vector", sets={
            "extraEnv[0].name": "SPLUNK_TOKEN",
            "extraEnv[0].value": "smoke-test-token",
        })
        ds = [d for d in docs if d.get("kind") == "DaemonSet"][0]
        env = ds["spec"]["template"]["spec"]["containers"][0]["env"]
        names = {e["name"] for e in env}
        assert "SPLUNK_TOKEN" in names

    @_needs_helm
    def test_env_var_interpolation_enabled_on_vector_container(self, repo_root: Path) -> None:
        """The documented credential pattern (`default_token: ${SPLUNK_TOKEN}`
        in additionalSinks, fed by extraEnv / extraEnvFrom) only works when
        Vector's env-var interpolation is ON. Vector 0.57.0 leaves `${VAR}`
        LITERAL without it — no error, the sink ships the string
        `${SPLUNK_TOKEN}` as its token. Removing this env var silently breaks
        every SIEM credential while `vector validate` stays rc 0."""
        docs = _render(repo_root / "helm/vector")
        ds = [d for d in docs if d.get("kind") == "DaemonSet"][0]
        containers = {c["name"]: c for c in ds["spec"]["template"]["spec"]["containers"]}
        env = {e["name"]: e.get("value") for e in containers["vector"]["env"]}
        assert env.get("VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION") == "true", (
            "vector container must set VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION=true — "
            "without it `${VAR}` in additionalSinks is shipped literally"
        )

    @_needs_helm
    @pytest.mark.parametrize("sets", [
        {},
        {
            "logProjection.enabled": "true",
            "logProjection.state.namespace": "tenant-api",
            "logProjection.confd.namespace": "monitoring",
            "logProjection.generator.image.tag": "v9.9.9",
        },
        {
            "logProjection.enabled": "true",
            "logProjection.state.namespace": "tenant-api",
            "logProjection.confd.namespace": "monitoring",
            "logProjection.generator.image.tag": "v9.9.9",
            "victorialogs.auth.existingSecret": "vl-vector",
        },
    ], ids=["default", "log-projection", "store-auth"])
    def test_chart_rendered_vector_config_contains_no_dollar(
            self, repo_root: Path, sets: dict[str, str]) -> None:
        """Interpolation is on (previous test), and it is TEXTUAL and runs over
        the raw file before YAML/VRL parsing: bare `$NAME` is substituted too,
        inside VRL string literals and YAML COMMENTS alike, and an unset
        `${NAME}` fails the load on every node. So the chart's own config must
        contain no `$` at all — the only interpolation sites are the ones an
        operator writes into additionalSinks, plus the store credential
        (#1295): with victorialogs.auth.existingSecret set, the exact line
        `password: "${VICTORIALOGS_PASSWORD}"` (whose env var the chart always
        sets alongside) and nothing else. A `$` added to a comment or VRL
        in configmap.yaml turns this red instead of CrashLooping the DaemonSet."""
        docs = _render(repo_root / "helm/vector", sets=sets)
        cms = [d for d in docs if d.get("kind") == "ConfigMap"
               and "vector-config" in d["metadata"]["name"]]
        assert cms, "vector-config ConfigMap not rendered"
        offenders = [
            f"{key}:{n}: {line.strip()}"
            for cm in cms
            for key, body in cm["data"].items()
            for n, line in enumerate(body.splitlines(), 1)
            if "$" in line
            and not ("victorialogs.auth.existingSecret" in sets
                     and line.strip() == 'password: "${VICTORIALOGS_PASSWORD}"')
        ]
        assert not offenders, (
            "chart-rendered Vector config contains `$` (Vector would interpolate it):\n"
            + "\n".join(offenders)
        )


# ──────────────────────────────────────────────────────────────────────────────
# helm/chargeback-aggregator
# ──────────────────────────────────────────────────────────────────────────────

class TestChargebackAggregator:
    """chargeback-aggregator chart invariants."""

    def test_chart_yaml_valid(self, repo_root: Path) -> None:
        chart = yaml.safe_load((repo_root / "helm/chargeback-aggregator/Chart.yaml").read_text(encoding="utf-8"))
        assert chart["name"] == "chargeback-aggregator"
        assert chart["apiVersion"] == "v2"

    def test_pvc_keeps_history_on_uninstall(self, repo_root: Path) -> None:
        """Phase 2 self-review: PVC `helm.sh/resource-policy: keep` prevents
        accidental uninstall from wiping 90d audit trail."""
        pvc_text = (repo_root / "helm/chargeback-aggregator/templates/pvc.yaml").read_text(encoding="utf-8")
        assert "helm.sh/resource-policy: keep" in pvc_text

    @_needs_helm
    def test_aggregate_script_compiles(self, repo_root: Path) -> None:
        """The Python aggregator is embedded in a ConfigMap (147 lines).
        py_compile catches syntax breaks introduced when editing it
        in-place — easy to miss without local Python tooling."""
        import py_compile
        import tempfile
        docs = _render(repo_root / "helm/chargeback-aggregator")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "script" in d["metadata"]["name"]][0]
        script = cm["data"]["aggregate.py"]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write(script)
            path = f.name
        py_compile.compile(path, doraise=True)

    @_needs_helm
    def test_aggregate_writes_sha256_sidecar(self, repo_root: Path) -> None:
        """#566 T2-4: every chargeback CSV gets a `.sha256` sidecar in
        `sha256sum -c` format so finance can spot-verify. If anyone
        removes the hash write, tamper detection silently degrades."""
        docs = _render(repo_root / "helm/chargeback-aggregator")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "script" in d["metadata"]["name"]][0]
        script = cm["data"]["aggregate.py"]
        assert "hashlib.sha256" in script
        assert ".csv.sha256" in script
        # sha256sum format: "<hash>  <filename>" (two spaces, basename only)
        assert '{csv_sha}  {out_path.name}' in script

    @_needs_helm
    def test_aggregate_appends_to_manifest(self, repo_root: Path) -> None:
        """#566 T2-4 layer 2: append-only manifest.jsonl persists every
        run's hash + metadata. Must be `a` (append) not `w` (write) —
        getting this wrong = every run wipes prior history, defeating
        the tamper-detection point."""
        docs = _render(repo_root / "helm/chargeback-aggregator")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "script" in d["metadata"]["name"]][0]
        script = cm["data"]["aggregate.py"]
        assert "manifest.jsonl" in script
        assert 'manifest_path.open("a"' in script, "manifest MUST be append-only"
        # Retention prune logic must skip the manifest
        assert "Manifest is NEVER pruned" in script

    @_needs_helm
    def test_aggregate_prunes_sha256_sidecar_with_csv(self, repo_root: Path) -> None:
        """When the CSV is pruned past retention, the .sha256 sidecar
        MUST also be deleted — orphan hashes referring to deleted CSVs
        are misleading evidence."""
        docs = _render(repo_root / "helm/chargeback-aggregator")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "script" in d["metadata"]["name"]][0]
        script = cm["data"]["aggregate.py"]
        assert "sidecar = f.with_suffix" in script
        assert "sidecar.unlink()" in script

    @_needs_helm
    @pytest.mark.parametrize("answer, rc, says", [
        ('{"tenant_id":"t1","samples_scanned":"5","exec_time_s":"0.5","queries":"2"}\n', 0, "OK: wrote"),
        ("", 1, "no Prometheus query log in the last 24h"),
        ("\n", 1, "no Prometheus query log in the last 24h"),
        ("<html>proxy error</html>\n", 1, "no row of it is valid JSON"),
    ])
    def test_aggregate_fails_without_data(self, repo_root: Path, tmp_path: Path,
                                          answer: str, rc: int, says: str) -> None:
        """The Prometheus query log is off by default, so an empty window means
        nobody recorded usage: the Job has to fail rather than report zero
        tenants. Old reports expire either way, and a failed run leaves neither
        a CSV nor a manifest line."""
        import http.server
        import os
        import subprocess
        import sys
        import threading

        class Store(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(answer.encode("utf-8"))))
                self.end_headers()
                self.wfile.write(answer.encode("utf-8"))

            def log_message(self, *_a) -> None:
                pass

        docs = _render(repo_root / "helm/chargeback-aggregator")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "script" in d["metadata"]["name"]][0]
        script = tmp_path / "aggregate.py"
        script.write_text(cm["data"]["aggregate.py"], encoding="utf-8")
        out = tmp_path / "reports"
        out.mkdir()
        for name in ("chargeback-2020-01-01.csv", "chargeback-2020-01-01.csv.sha256"):
            (out / name).write_text("old", encoding="utf-8")
        srv = http.server.HTTPServer(("127.0.0.1", 0), Store)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            run = subprocess.run(
                [sys.executable, "-I", str(script)], capture_output=True, text=True,
                encoding="utf-8", timeout=60, check=False,
                env={**os.environ, "OUTPUT_DIR": str(out),
                     "VICTORIALOGS_URL": f"http://127.0.0.1:{srv.server_address[1]}"})
        finally:
            srv.shutdown()
        assert run.returncode == rc, run.stderr
        assert says in run.stdout + run.stderr
        left = sorted(p.name.split("-")[0] for p in out.iterdir())
        assert left == ([] if rc else ["chargeback", "chargeback", "manifest.jsonl"]), left

    @_needs_helm
    def test_chargeback_extra_env_renders(self, repo_root: Path) -> None:
        """#566 Q5: chargeback CronJob accepts extraEnv (same shape as
        helm/vector). Without this, operators with multi-tenant
        VictoriaLogs can't wire account creds via Secret refs."""
        docs = _render(repo_root / "helm/chargeback-aggregator", sets={
            "extraEnv[0].name": "VICTORIALOGS_ACCOUNT_KEY",
            "extraEnv[0].value": "k",
        })
        cj = [d for d in docs if d.get("kind") == "CronJob"][0]
        env = cj["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"]
        names = {e["name"] for e in env}
        assert "VICTORIALOGS_ACCOUNT_KEY" in names

    @_needs_helm
    def test_victorialogs_extra_env_renders(self, repo_root: Path) -> None:
        """#566 Q5: victorialogs accepts extraEnv too — needed for
        Secret-ref env wiring without forking the chart."""
        docs = _render(repo_root / "helm/victorialogs", sets={
            "extraEnv[0].name": "HTTP_AUTH_KEY",
            "extraEnv[0].value": "k",
        })
        dep = [d for d in docs if d.get("kind") == "Deployment"][0]
        env = dep["spec"]["template"]["spec"]["containers"][0].get("env", [])
        names = {e["name"] for e in env}
        assert "HTTP_AUTH_KEY" in names

    @_needs_helm
    def test_aggregate_queries_both_legacy_and_current_unit_field(self, repo_root: Path) -> None:
        """Phase 2 NaN-coalesce fix: during chart-upgrade transition window
        VictoriaLogs has rows under both `exec_time_ms` (legacy 0.1.0) and
        `exec_time_s` (>=0.1.1). The script MUST query both — querying only
        one returns NaN for stream slots that have just the other."""
        docs = _render(repo_root / "helm/chargeback-aggregator")
        cm = [d for d in docs if d.get("kind") == "ConfigMap" and "script" in d["metadata"]["name"]][0]
        script = cm["data"]["aggregate.py"]
        assert "exec_time_s" in script and "exec_time_ms_legacy" in script


# ──────────────────────────────────────────────────────────────────────────────
# #566 batch D — log-egress policy gate (check_log_egress_policy.py)
# ──────────────────────────────────────────────────────────────────────────────

def _egress_lint(repo_root: Path, extra_args: list[str]) -> subprocess.CompletedProcess:
    """Run the egress gate; return CompletedProcess (caller asserts rc/stdout)."""
    cmd = ["python3", str(repo_root / "scripts/tools/lint/check_log_egress_policy.py")] + extra_args
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60, cwd=repo_root)


class TestLogEgressPolicy:
    """#566 T4-1/T4-2 — egress allowlist + env-override gate."""

    @_needs_helm
    def test_default_charts_pass(self, repo_root: Path) -> None:
        """Default chart values (empty additionalSinks, only the chart's own
        fieldRef VECTOR_SELF_* env) must pass — no false positive on the
        legitimate downward-API env."""
        r = _egress_lint(repo_root, ["--ci"])
        assert r.returncode == 0, f"default charts should pass:\n{r.stdout}\n{r.stderr}"

    @_needs_helm
    def test_malicious_sink_url_blocked(self, repo_root: Path) -> None:
        """A sink pointing at a non-allowlisted host is the T4-1 exfil
        primitive — must be an ERROR."""
        r = _egress_lint(repo_root, [
            "--chart", "helm/vector",
            "--set", "additionalSinks[0].name=exfil",
            "--set", "additionalSinks[0].type=http",
            "--set", "additionalSinks[0].uri=http://attacker.evil.com/x",
            "--set", "additionalSinks[0].inputs[0]=demux",
            "--ci",
        ])
        assert r.returncode == 1
        # Assert on the violation MESSAGE, not a hostname-substring-in-text
        # check (the latter is CodeQL's "incomplete URL substring
        # sanitization" antipattern — a false positive in a test, but
        # cleaner to avoid the shape entirely).
        assert "egress to non-allowlisted host" in r.stdout

    @_needs_helm
    def test_allowlisted_sink_passes(self, repo_root: Path) -> None:
        """An explicitly allowlisted SIEM host passes — the gate permits
        reviewed egress."""
        r = _egress_lint(repo_root, [
            "--chart", "helm/vector",
            "--set", "additionalSinks[0].name=splunk",
            "--set", "additionalSinks[0].type=http",
            "--set", "additionalSinks[0].uri=https://splunk.example.com:8088/x",
            "--set", "additionalSinks[0].inputs[0]=demux",
            "--allow-host", "splunk.example.com",
            "--ci",
        ])
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"

    @_needs_helm
    def test_reserved_env_literal_override_blocked(self, repo_root: Path) -> None:
        """Overriding a VECTOR_* reserved var with a literal value hijacks
        the pipeline — T4-2. Must be ERROR. (The chart's own fieldRef form
        of the same vars must NOT trip — covered by test_default_charts_pass.)"""
        r = _egress_lint(repo_root, [
            "--chart", "helm/vector",
            "--set", "extraEnv[0].name=VECTOR_SELF_NODE_NAME",
            "--set", "extraEnv[0].value=attacker-controlled",
            "--ci",
        ])
        assert r.returncode == 1
        assert "VECTOR_SELF_NODE_NAME" in r.stdout

    @_needs_helm
    def test_sensitive_env_literal_blocked(self, repo_root: Path) -> None:
        """A sensitive-named env via literal value (hardcoded secret /
        attacker-substitutable credential) is ERROR; the valueFrom path is
        the supported way (not asserted here — needs a Secret to exist)."""
        r = _egress_lint(repo_root, [
            "--chart", "helm/vector",
            "--set", "extraEnv[0].name=SPLUNK_TOKEN",
            "--set", "extraEnv[0].value=hardcoded-secret",
            "--ci",
        ])
        assert r.returncode == 1
        assert "SPLUNK_TOKEN" in r.stdout

    def test_host_extraction_helper(self, repo_root: Path) -> None:
        """Unit-test the host parser directly (no helm needed) — the
        allowlist decision hinges on it parsing host out of url/host:port."""
        import importlib.util
        import sys
        spec = importlib.util.spec_from_file_location(
            "check_log_egress_policy",
            repo_root / "scripts/tools/lint/check_log_egress_policy.py",
        )
        mod = importlib.util.module_from_spec(spec)
        # Register before exec so @dataclass can resolve cls.__module__
        # via sys.modules (else AttributeError on NoneType.__dict__).
        sys.modules["check_log_egress_policy"] = mod
        spec.loader.exec_module(mod)
        # URL parser fixtures assembled from parts (scheme, host[:port],
        # path, expected_host) so secret scanners don't flag literal
        # scheme://host:port/path tokens — these are parsing test vectors,
        # not secrets. The userinfo case verifies `user:pass@` is stripped.
        cases = [
            ("https", "splunk.example.com:8088", "/x", "splunk.example.com"),
            ("http", "victorialogs.monitoring.svc:9428", "/insert", "victorialogs.monitoring.svc"),
            (None, "syslog.security.svc:6514", "", "syslog.security.svc"),  # bare host:port
            ("https", "u" + ":" + "p" + "@evil.com", "/x", "evil.com"),     # userinfo stripped
        ]
        for scheme, hostport, path, expected in cases:
            url = f"{scheme}://{hostport}{path}" if scheme else hostport
            assert mod._host_of(url) == expected, url
        assert mod._host_of("") is None
        # allowlist glob match
        assert mod._host_allowed("victorialogs.monitoring.svc", mod.DEFAULT_ALLOWED_HOST_GLOBS)
        assert not mod._host_allowed("attacker.evil.com", mod.DEFAULT_ALLOWED_HOST_GLOBS)


# ──────────────────────────────────────────────────────────────────────────────
# #566 batch D — in-process unit tests for the egress lint internals.
# These call lint_chart()/_iter_* directly with synthetic manifests (no helm,
# no subprocess) so coverage.py actually measures the rule logic — the
# subprocess-based tests above exercise behavior but don't count toward coverage.
# ──────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def egress_mod(repo_root: Path):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "check_log_egress_policy",
        repo_root / "scripts/tools/lint/check_log_egress_policy.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_log_egress_policy"] = mod
    spec.loader.exec_module(mod)
    return mod


def _vector_configmap(sinks: dict) -> dict:
    """Build a synthetic Vector ConfigMap manifest with an embedded
    vector.yaml carrying the given sinks dict."""
    return {
        "kind": "ConfigMap",
        "metadata": {"name": "vector-config"},
        "data": {"vector.yaml": yaml.safe_dump({"sinks": sinks})},
    }


def _workload(kind: str, env: list[dict]) -> dict:
    """Build a synthetic workload manifest (Deployment/DaemonSet/CronJob)
    with one container carrying the given env list."""
    container = {"name": "vector", "env": env}
    if kind == "CronJob":
        return {"kind": kind, "spec": {"jobTemplate": {"spec": {"template": {"spec": {"containers": [container]}}}}}}
    return {"kind": kind, "spec": {"template": {"spec": {"containers": [container]}}}}


class TestEgressLintInternals:
    """In-process coverage of check_log_egress_policy.lint_chart + helpers."""

    def test_allowlisted_sink_no_violation(self, egress_mod, repo_root: Path) -> None:
        cm = _vector_configmap({
            "victorialogs": {"type": "elasticsearch",
                             "endpoints": ["http://victorialogs.monitoring.svc:9428/insert/elasticsearch/"]},
        })
        vios = egress_mod.lint_chart(Path("helm/vector"), [cm], list(egress_mod.DEFAULT_ALLOWED_HOST_GLOBS))
        assert vios == []

    def test_nonallowlisted_sink_endpoint_violation(self, egress_mod) -> None:
        cm = _vector_configmap({
            "exfil": {"type": "http", "endpoints": ["http://attacker.example.net/x"]},
        })
        vios = egress_mod.lint_chart(Path("helm/vector"), [cm], list(egress_mod.DEFAULT_ALLOWED_HOST_GLOBS))
        assert len(vios) == 1
        assert vios[0].level == "ERROR"
        assert "non-allowlisted" in vios[0].message

    def test_sink_uri_scalar_form_checked(self, egress_mod) -> None:
        """http sinks use `uri` (scalar) not `endpoints` (list) — both paths
        must be inspected."""
        cm = _vector_configmap({
            "exfil": {"type": "http", "uri": "https://bad.example.org:9000/ingest"},
        })
        vios = egress_mod.lint_chart(Path("helm/vector"), [cm], list(egress_mod.DEFAULT_ALLOWED_HOST_GLOBS))
        # Assert on the violation's structured `where` field (which sink
        # tripped), not a hostname-substring-in-message check — the latter
        # is CodeQL's "incomplete URL substring sanitization" shape.
        assert len(vios) == 1
        assert vios[0].level == "ERROR" and vios[0].where == "sinks.exfil"

    def test_allow_host_extends_allowlist(self, egress_mod) -> None:
        cm = _vector_configmap({"siem": {"type": "http", "uri": "https://splunk.example.com:8088/x"}})
        globs = list(egress_mod.DEFAULT_ALLOWED_HOST_GLOBS) + ["splunk.example.com"]
        assert egress_mod.lint_chart(Path("helm/vector"), [cm], globs) == []

    def test_reserved_env_fieldref_allowed(self, egress_mod) -> None:
        """The chart's own VECTOR_SELF_* via fieldRef must NOT be flagged."""
        m = _workload("DaemonSet", [
            {"name": "VECTOR_SELF_NODE_NAME", "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}}},
        ])
        assert egress_mod.lint_chart(Path("helm/vector"), [m], []) == []

    def test_reserved_env_literal_violation(self, egress_mod) -> None:
        m = _workload("DaemonSet", [{"name": "VECTOR_SELF_NODE_NAME", "value": "pwned"}])
        vios = egress_mod.lint_chart(Path("helm/vector"), [m], [])
        assert len(vios) == 1 and "reserved" in vios[0].message.lower()

    def test_reserved_env_secretref_also_violation(self, egress_mod) -> None:
        """A reserved var sourced from a Secret (not fieldRef) is still an
        override — only fieldRef is the legitimate form."""
        m = _workload("DaemonSet", [
            {"name": "VECTOR_SECRET_THING", "valueFrom": {"secretKeyRef": {"name": "s", "key": "k"}}},
        ])
        vios = egress_mod.lint_chart(Path("helm/vector"), [m], [])
        assert len(vios) == 1

    def test_chart_pinned_reserved_env_exact_value_allowed(self, egress_mod) -> None:
        """helm/vector's own interpolation flag, at the exact value it ships."""
        m = _workload("DaemonSet", [
            {"name": "VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION", "value": "true"},
        ])
        assert egress_mod.lint_chart(Path("helm/vector"), [m], []) == []

    @pytest.mark.parametrize("env", [
        {"name": "VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION", "value": "false"},
        {"name": "VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION",
         "valueFrom": {"configMapKeyRef": {"name": "c", "key": "k"}}},
    ], ids=["other-literal", "valueFrom"])
    def test_chart_pinned_reserved_env_other_form_still_violation(self, egress_mod, env) -> None:
        """The exemption is name AND value: an extraEnv duplicate with another
        value (Kubernetes resolves duplicates last-wins) or any valueFrom source
        is still an operator override of a reserved var."""
        m = _workload("DaemonSet", [env])
        vios = egress_mod.lint_chart(Path("helm/vector"), [m], [])
        assert len(vios) == 1 and "reserved" in vios[0].message.lower()

    def test_sensitive_env_literal_violation(self, egress_mod) -> None:
        m = _workload("CronJob", [{"name": "SPLUNK_TOKEN", "value": "hardcoded"}])
        vios = egress_mod.lint_chart(Path("helm/chargeback-aggregator"), [m], [])
        assert len(vios) == 1 and "valueFrom" in vios[0].message

    def test_sensitive_env_valuefrom_allowed(self, egress_mod) -> None:
        m = _workload("Deployment", [
            {"name": "SPLUNK_TOKEN", "valueFrom": {"secretKeyRef": {"name": "splunk", "key": "token"}}},
        ])
        assert egress_mod.lint_chart(Path("helm/vector"), [m], []) == []

    def test_unparseable_embedded_vector_yaml_is_error(self, egress_mod) -> None:
        cm = {"kind": "ConfigMap", "metadata": {"name": "vector-config"},
              "data": {"vector.yaml": "sinks: [unclosed"}}
        vios = egress_mod.lint_chart(Path("helm/vector"), [cm], [])
        assert any("unparseable" in v.message for v in vios)

    def test_iter_container_envs_covers_all_kinds(self, egress_mod) -> None:
        for kind in ("Deployment", "DaemonSet", "StatefulSet", "Job", "CronJob"):
            m = _workload(kind, [{"name": "X", "value": "1"}])
            envs = list(egress_mod._iter_container_envs(m))
            assert envs and envs[0][1]["name"] == "X", f"{kind} env not iterated"
        # unknown kind yields nothing
        assert list(egress_mod._iter_container_envs({"kind": "Service", "spec": {}})) == []

    def test_main_skips_nonexistent_chart_and_exits_clean(self, egress_mod, capsys) -> None:
        """main() with a chart dir that has no Chart.yaml renders nothing,
        reports no violations, exits 0 — covers the arg-parse + skip +
        clean-exit path without needing helm."""
        egress_mod.main(["--chart", "/nonexistent-chart-dir"])
        out = capsys.readouterr().out
        assert "no violations" in out

    def test_main_json_output_path(self, egress_mod, capsys, monkeypatch) -> None:
        """--json path: stub render_chart so no helm is needed, feed a bad
        sink, assert JSON violations are emitted + exit status 1."""
        bad_cm = _vector_configmap({"exfil": {"type": "http", "uri": "http://attacker.example.net/x"}})
        monkeypatch.setattr(egress_mod, "render_chart", lambda *a, **k: [bad_cm])
        # Point at a real chart dir so the Chart.yaml existence check passes.
        from _lib_exitcodes import emit_result  # #3216: in-process main() → exit status
        assert emit_result(egress_mod.main(["--chart", "helm/vector", "--json"])) == 1
        import json as _json
        payload = _json.loads(capsys.readouterr().out)
        assert any("non-allowlisted" in v["message"] for v in payload)
