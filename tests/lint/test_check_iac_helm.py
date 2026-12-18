"""Tests for check_iac_helm.py — Container SAST Layer 2 (#448 / TRK-312).

Pinned contracts (exercised without invoking helm / kube-linter / docker —
engine integration is covered by the CI "Container SAST L2 (Helm)" job):

1. **Severity classification**: privileged/host-*/docker-sock => CRITICAL;
   run-as-non-root / no-read-only-root-fs / unset-*-requirements /
   capabilities-add => HIGH; everything else => LOW.
2. **Mode A source scan**: ALLOW_EMPTY_PASSWORD / ALLOW_EMPTY_* / INSECURE_*
   true/yes patterns flagged; benign lines not.
3. **capabilities.add detection** (rendered YAML): inline + block form found;
   drop-only / empty-add not.
4. **Central EXEMPTIONS**: registered (chart,check) HIGH => baseline-WARN;
   unregistered HIGH => BLOCK; CRITICAL => BLOCK regardless.
5. **main() exit codes**: 0 clean / 1 block (--ci) / 3 engines-required-missing.
6. **Render set** (#4734): kube-linter renders every render_variants() entry
   with its own `--set`s, and that set reaches tenant-api's `git-gc-off`
   (the one test here that runs helm; see TestRenderVariants).
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint"
)
sys.path.insert(0, _TOOLS_DIR)

import check_iac_helm as helm  # noqa: E402


# ---------------------------------------------------------------------------
# Severity classification
# ---------------------------------------------------------------------------
class TestClassify:
    @pytest.mark.parametrize("check", [
        "privileged-container", "privilege-escalation-container",
        "host-network", "host-pid", "host-ipc", "docker-sock",
    ])
    def test_critical(self, check):
        assert helm.classify_check(check) == "CRITICAL"

    @pytest.mark.parametrize("check", [
        "run-as-non-root", "no-read-only-root-fs",
        "unset-cpu-requirements", "unset-memory-requirements",
        "capabilities-add",
    ])
    def test_high(self, check):
        assert helm.classify_check(check) == "HIGH"

    @pytest.mark.parametrize("check", [
        "pdb-unhealthy-pod-eviction-policy", "dangling-service",
        "deprecated-service-account-field", "anything-else",
    ])
    def test_low(self, check):
        assert helm.classify_check(check) == "LOW"


# ---------------------------------------------------------------------------
# Mode A — dangerous source patterns
# ---------------------------------------------------------------------------
class TestModeA:
    @pytest.mark.parametrize("line", [
        'MARIADB_ALLOW_EMPTY_ROOT_PASSWORD: "yes"',
        '  ALLOW_EMPTY_PASSWORD: "yes"',
        'FOO_ALLOW_EMPTY_BAR: "true"',
        'INSECURE_SKIP_VERIFY: "true"',
        '  INSECURE_TLS: true',
    ])
    def test_flagged(self, line):
        assert helm.scan_source_line(line) != []

    @pytest.mark.parametrize("line", [
        'password: "hunter2"',
        'ALLOW_EMPTY_PASSWORD: "no"',
        'name: my-secure-app',
        'INSECURE_NOTES: "this is a doc string"',  # not =true
        '# comment about ALLOW_EMPTY_PASSWORD',     # not an assignment value
    ])
    def test_not_flagged(self, line):
        assert helm.scan_source_line(line) == []


# ---------------------------------------------------------------------------
# capabilities.add detection (rendered YAML)
# ---------------------------------------------------------------------------
class TestCapabilitiesAdd:
    def test_inline_form(self):
        y = "securityContext:\n  capabilities:\n    drop: [ALL]\n    add: [\"DAC_READ_SEARCH\"]\n"
        out = helm.find_capabilities_add(y)
        assert out and "DAC_READ_SEARCH" in out[0]

    def test_block_form(self):
        y = "    capabilities:\n      add:\n        - NET_ADMIN\n        - SYS_TIME\n"
        out = helm.find_capabilities_add(y)
        assert out and "NET_ADMIN" in out[0]

    def test_drop_only_not_flagged(self):
        y = "    capabilities:\n      drop: [\"ALL\"]\n"
        assert helm.find_capabilities_add(y) == []

    def test_empty_add_not_flagged(self):
        y = "    capabilities:\n      add: []\n"
        assert helm.find_capabilities_add(y) == []


# ---------------------------------------------------------------------------
# Discovery + registry
# ---------------------------------------------------------------------------
class TestDiscovery:
    def test_finds_known_charts(self):
        charts = {helm.chart_name(c) for c in helm.find_charts()}
        for expected in {"mariadb-instance", "vector", "da-portal", "tenant-api"}:
            assert expected in charts

    def test_overlay_variants_are_discovered(self):
        variants = helm.values_variants("helm/vector")
        names = {v.rsplit("/", 1)[-1] if v else "values.yaml" for v in variants}
        assert "values.yaml" in names  # default (None)
        assert "values-projection.yaml" in names

    def test_single_values_chart(self):
        assert helm.values_variants("helm/mariadb-instance") == [None]

    def test_exemptions_cover_known_high(self):
        assert ("vector", "run-as-non-root") in helm.EXEMPTIONS
        assert ("vector", "capabilities-add") in helm.EXEMPTIONS
        assert ("mariadb-instance", "no-read-only-root-fs") in helm.EXEMPTIONS


# ---------------------------------------------------------------------------
# Engine location (monkeypatched)
# ---------------------------------------------------------------------------
class TestEngineLocate:
    def test_helm_binary(self, monkeypatch):
        monkeypatch.setattr(helm._lib_engine.shutil, "which",
                            lambda n: "/usr/bin/helm" if n == "helm" else None)
        loc = helm.locate_helm()
        assert (loc.mode, loc.path) == ("binary", "/usr/bin/helm")

    def test_helm_docker_fallback_uses_the_pinned_image(self, monkeypatch):
        monkeypatch.setattr(helm._lib_engine.shutil, "which",
                            lambda n: "/usr/bin/docker" if n == "docker" else None)
        loc = helm.locate_helm()
        assert (loc.mode, loc.image) == ("docker", helm.HELM_IMAGE)
        assert helm.locate_kube_linter().image == helm.KUBE_LINTER_IMAGE

    def test_none(self, monkeypatch):
        monkeypatch.setattr(helm._lib_engine.shutil, "which", lambda n: None)
        assert isinstance(helm.locate_helm(), helm._lib_engine.NoVerdict)
        assert isinstance(helm.locate_kube_linter(), helm._lib_engine.NoVerdict)


# ---------------------------------------------------------------------------
# collect_findings orchestration (helm/kube-linter stubbed)
# ---------------------------------------------------------------------------
_E = helm._lib_engine
_LOCATED = _E.Located("stub", "binary", path="/stub")


def _ran(data):
    return _E.Ran(data, None)


def _no_verdict(why="did not run: stub"):
    return _E.NoVerdict(why)


def _engines_present(monkeypatch):
    monkeypatch.setattr(helm, "locate_helm", lambda: _LOCATED)
    monkeypatch.setattr(helm, "locate_kube_linter", lambda: _LOCATED)


def _engines_missing(monkeypatch):
    monkeypatch.setattr(helm, "helm_source_files", lambda: [])
    monkeypatch.setattr(helm, "locate_helm", lambda: _LOCATED)
    monkeypatch.setattr(helm, "locate_kube_linter",
                        lambda: _no_verdict("kube-linter is not available (stub)"))


def _stub_engines(monkeypatch, reports, rendered="kind: Deployment\n"):
    """helm rendered *rendered* and kube-linter ran with *reports*; ``None``
    reports is a kube-linter run without a verdict."""
    monkeypatch.setattr(helm, "helm_source_files", lambda: [])  # skip Mode A
    _engines_present(monkeypatch)
    monkeypatch.setattr(helm, "helm_render", lambda c, v, s=(): _ran(rendered))
    monkeypatch.setattr(helm, "kube_linter_lint",
                        lambda r: _no_verdict() if reports is None else _ran(reports))


class TestCollectFindings:
    def test_critical_blocks(self, monkeypatch):
        _stub_engines(monkeypatch, [
            {"Check": "host-network", "Diagnostic": {"Message": "uses host network"}}])
        f = helm.collect_findings(["helm/anychart"])
        assert any("host-network" in x and "CRITICAL" in x for x in f["BLOCK"])

    def test_registered_high_is_baseline(self, monkeypatch):
        _stub_engines(monkeypatch, [
            {"Check": "run-as-non-root", "Diagnostic": {"Message": "not runAsNonRoot"}}])
        f = helm.collect_findings(["helm/vector"])
        assert any("run-as-non-root" in x and "baseline-exempt" in x for x in f["WARN"])
        assert f["BLOCK"] == []

    def test_unregistered_high_blocks(self, monkeypatch):
        _stub_engines(monkeypatch, [
            {"Check": "run-as-non-root", "Diagnostic": {"Message": "x"}}])
        f = helm.collect_findings(["helm/some-new-chart"])
        assert any("UNREGISTERED" in x for x in f["BLOCK"])

    def test_low_is_info(self, monkeypatch):
        _stub_engines(monkeypatch, [
            {"Check": "pdb-unhealthy-pod-eviction-policy", "Diagnostic": {"Message": "x"}}])
        f = helm.collect_findings(["helm/anychart"])
        assert any("pdb-unhealthy" in x for x in f["INFO"])
        assert f["BLOCK"] == []

    @pytest.mark.parametrize("container,bucket", [
        ("tenant-api", "WARN"),   # the container the exemption names
        ("git-clone", "BLOCK"),   # a sibling in the same chart (#4734)
        ("git-gc-off", "BLOCK"),
    ])
    def test_a_container_scoped_exemption_covers_only_that_container(
            self, monkeypatch, container, bucket):
        _stub_engines(monkeypatch, [{"Check": "no-read-only-root-fs", "Diagnostic": {
            "Message": f'container "{container}" does not have a read-only root file system'}}])
        f = helm.collect_findings(["helm/tenant-api"])
        assert any(f"[no-read-only-root-fs] [{container}]" in x for x in f[bucket]), f
        other = "BLOCK" if bucket == "WARN" else "WARN"
        assert not any("no-read-only-root-fs" in x for x in f[other]), f

    def test_each_container_failing_a_check_is_its_own_finding(self, monkeypatch):
        # The exempt main container first: before #4734 the (chart, check)
        # de-dupe key dropped the init container's finding behind it.
        _stub_engines(monkeypatch, [
            {"Check": "no-read-only-root-fs", "Diagnostic": {
                "Message": 'container "tenant-api" does not have a read-only root file system'}},
            {"Check": "no-read-only-root-fs", "Diagnostic": {
                "Message": 'container "git-gc-off" does not have a read-only root file system'}}])
        f = helm.collect_findings(["helm/tenant-api"])
        n = len(helm.render_variants("helm/tenant-api"))  # one of each per render
        assert len(f["WARN"]) == n and len(f["BLOCK"]) == n, f
        assert all("git-gc-off" in x for x in f["BLOCK"]), f

    def test_capabilities_add_detected(self, monkeypatch):
        rendered = "spec:\n  capabilities:\n    add: [\"NET_ADMIN\"]\n"
        _stub_engines(monkeypatch, [], rendered=rendered)
        # unregistered chart + caps.add => BLOCK (HIGH unregistered)
        f = helm.collect_findings(["helm/newchart"])
        assert any("capabilities-add" in x for x in f["BLOCK"])

    def test_engine_unavailable_sets_sentinel_and_never_skips(self, monkeypatch):
        _engines_missing(monkeypatch)
        f = helm.collect_findings(["helm/x"])
        assert "__engine_error__" in f
        assert any("not available" in x for x in f["CALLER_ERROR"])
        assert not any("skipped" in x for x in f["WARN"])


class TestRenderVariants:
    """#4734: the render base forced tenant-api's gitRepoUrl (as `--set`s,
    which beat every `-f`), so no render kube-linter judged reached the
    deployment without it, and its `git-gc-off` init container was never
    linted. Since #4735 the base is the direct shape and the PR mode is a
    RENDER_EXTRA_SHAPES entry: both shapes are judged."""

    def test_tenant_api_renders_both_the_direct_and_the_pr_shape(self):
        import yaml

        variants = helm.render_variants("helm/tenant-api")
        assert (None, ()) in variants
        base = yaml.safe_load(
            (helm.REPO_ROOT / helm.RENDER_BASE_VALUES["tenant-api"]).read_text(encoding="utf-8"))
        assert base["writeBack"]["mode"] == "direct" and not base.get("gitRepoUrl"), base
        assert any(v is None and "writeBack.mode=pr-github" in sets
                   and any(kv.startswith("gitRepoUrl=https://") for kv in sets)
                   for v, sets in variants), variants

    def test_collect_findings_renders_each_variant_with_its_sets(self, monkeypatch):
        calls = []

        def _render(chart_dir, values_rel, extra_sets=()):
            calls.append((values_rel, tuple(extra_sets)))
            return _ran("kind: Deployment\n")

        monkeypatch.setattr(helm, "helm_source_files", lambda: [])
        _engines_present(monkeypatch)
        monkeypatch.setattr(helm, "helm_render", _render)
        monkeypatch.setattr(helm, "kube_linter_lint", lambda r: _ran([
            {"Check": "pdb-unhealthy-pod-eviction-policy", "Diagnostic": {"Message": "x"}}]))
        f = helm.collect_findings(["helm/tenant-api"])
        assert calls == helm.render_variants("helm/tenant-api")
        assert any("--set gitRepoUrl=" in x for x in f["INFO"]), f["INFO"]

    def test_the_renders_kube_linter_judges_reach_git_gc_off(self):
        import shutil

        import yaml

        sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        from _helm_gate import helm_required

        if shutil.which("helm") is None:
            reason = helm_required()
            assert reason is None, f"helm is required here ({reason}) but not on PATH"
            pytest.skip("helm CLI not on PATH")
        names = set()
        for values_rel, sets in helm.render_variants("helm/tenant-api"):
            got = helm.helm_render("helm/tenant-api", values_rel, sets)
            assert isinstance(got, helm._lib_engine.Ran), (values_rel, sets, got)
            for doc in yaml.safe_load_all(got.data):
                spec = ((doc or {}).get("spec") or {}).get("template", {}).get("spec") or {}
                for key in ("initContainers", "containers"):
                    names |= {c.get("name") for c in spec.get(key) or []}
        assert {"git-gc-off", "git-clone"} <= names, sorted(names)

    def test_values_variants_reads_both_yaml_extensions(self, tmp_path):
        """#4735 review: a `values-*.yml` is a variant too (the hooks' `files:`
        accept it); globbing `.yaml` alone renders nothing for it."""
        chart = tmp_path / "helm" / "demo"
        chart.mkdir(parents=True)
        for name in ("values.yaml", "values.yml", "values-a.yaml", "values-b.yml"):
            (chart / name).write_text("{}\n", encoding="utf-8")
        # Helm reads only values.yaml as the defaults; values.yml is -f'd.
        assert helm.values_variants("helm/demo", tmp_path) == [
            None, "helm/demo/values-a.yaml", "helm/demo/values-b.yml", "helm/demo/values.yml"]

    def test_the_pr_shape_is_the_chart_defaults_plus_the_pr_settings(self):
        """#4735: the PR shape renders on the direct-mode base, so its `--set`s
        restore what the base changed. Held by render, not by key: a key the
        base gains, or a chart default that moves, makes the PR shape drift
        from "defaults + PR settings" and this turns red — when it changes the
        render; a key the PR mode ignores renders the same either way."""
        import shutil
        import subprocess

        sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        from _helm_gate import helm_required

        if shutil.which("helm") is None:
            reason = helm_required()
            assert reason is None, f"helm is required here ({reason}) but not on PATH"
            pytest.skip("helm CLI not on PATH")
        (shape,) = helm.RENDER_EXTRA_SHAPES["tenant-api"]
        # writeBack.mode is a key of the base and a PR setting; every other
        # base key the shape sets is a restore of the chart default.
        import yaml

        def keys(node, prefix=""):
            for k, v in node.items():
                yield from keys(v, f"{prefix}{k}.") if isinstance(v, dict) else [f"{prefix}{k}"]
        base_keys = set(keys(yaml.safe_load(
            (helm.REPO_ROOT / helm.RENDER_BASE_VALUES["tenant-api"]).read_text(encoding="utf-8"))))
        assert "writeBack.mode" in base_keys, base_keys
        pr_only = [kv for kv in shape if kv.split("=", 1)[0] not in base_keys
                   or kv.startswith("writeBack.mode=")]
        assert len(pr_only) < len(shape), shape
        chart = str(helm.REPO_ROOT / "helm/tenant-api")

        def render(*args: str) -> str:
            proc = subprocess.run(["helm", "template", "r", chart, *args], capture_output=True,
                                  text=True, encoding="utf-8", timeout=120, check=False)
            assert proc.returncode == 0, proc.stderr
            return proc.stdout

        on_base = render(*helm.render_args("helm/tenant-api", None, shape))
        on_defaults = render(*[a for kv in pr_only for a in ("--set", kv)])
        assert on_base == on_defaults


# ---------------------------------------------------------------------------
# main() exit codes
# ---------------------------------------------------------------------------
class TestStaleExemptions:
    """#4941: an EXEMPTIONS entry no finding used — on a chart whose every
    variant was judged, or naming a chart that is gone — BLOCKS."""

    REG = {("vector", "run-as-non-root"): "why",
           ("vector", "no-read-only-root-fs", "vector"): "why"}

    def _run(self, monkeypatch, reports, charts=("helm/vector",)):
        _stub_engines(monkeypatch, reports)
        monkeypatch.setattr(helm, "EXEMPTIONS", dict(self.REG))
        return helm.collect_findings(list(charts))

    def test_unused_entries_on_a_judged_chart_are_stale(self, monkeypatch):
        f = self._run(monkeypatch, [])
        assert len(f["STALE"]) == 2

    def test_used_entries_are_not_stale(self, monkeypatch):
        f = self._run(monkeypatch, [
            {"Check": "run-as-non-root", "Diagnostic": {"Message": "root"}},
            {"Check": "no-read-only-root-fs", "Diagnostic": {
                "Message": 'container "vector" does not have a read-only root file system'}}])
        assert f["STALE"] == []
        assert f["WARN"] and not f["BLOCK"]

    def test_a_sibling_container_does_not_use_the_scoped_entry(self, monkeypatch):
        f = self._run(monkeypatch, [
            {"Check": "run-as-non-root", "Diagnostic": {"Message": "root"}},
            {"Check": "no-read-only-root-fs", "Diagnostic": {
                "Message": 'container "init" does not have a read-only root file system'}}])
        assert len(f["STALE"]) == 1 and "no-read-only-root-fs" in f["STALE"][0]

    def test_entry_for_a_gone_chart_is_stale(self, monkeypatch):
        f = self._run(monkeypatch, [], charts=("helm/other",))
        assert len(f["STALE"]) == 2

    def test_unjudged_chart_is_not_called_stale(self, monkeypatch):
        # render failed => nothing was judged; silence is not evidence.
        monkeypatch.setattr(helm, "helm_source_files", lambda: [])
        _engines_present(monkeypatch)
        monkeypatch.setattr(helm, "helm_render", lambda c, v, s=(): _no_verdict("boom"))
        monkeypatch.setattr(helm, "EXEMPTIONS", dict(self.REG))
        assert helm.collect_findings(["helm/vector"])["STALE"] == []

    def test_kube_linter_without_verdict_is_not_called_stale(self, monkeypatch):
        f = self._run(monkeypatch, None)
        assert f["STALE"] == []

    def test_one_failed_variant_keeps_the_chart_unjudged(self, monkeypatch):
        # values.yaml lints clean but values-projection.yaml failed to render:
        # the finding may live in the variant that did not run.
        _stub_engines(monkeypatch, [])
        monkeypatch.setattr(helm, "EXEMPTIONS", dict(self.REG))
        monkeypatch.setattr(helm, "helm_render", lambda c, v, s=(): (
            _no_verdict("boom") if v and v.endswith("values-projection.yaml")
            else _ran("kind: Deployment\n")))
        assert len(helm.render_variants("helm/vector")) > 1
        assert helm.collect_findings(["helm/vector"])["STALE"] == []

    def test_main_blocks_on_stale(self, monkeypatch, capsys):
        _stub_engines(monkeypatch, [])
        monkeypatch.setattr(helm, "EXEMPTIONS", dict(self.REG))
        monkeypatch.setattr(helm, "find_charts", lambda: ["helm/vector"])
        monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
        assert helm.main() == 1
        assert "covered no finding" in capsys.readouterr().out


class TestMainExitCodes:
    def test_list(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["prog", "--list"])
        assert helm.main() == 0

    def test_clean_zero(self, monkeypatch):
        _stub_engines(monkeypatch, [])
        monkeypatch.setattr(helm, "EXEMPTIONS", {})
        monkeypatch.setattr(helm, "find_charts", lambda: ["helm/vector"])
        monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
        assert helm.main() == 0

    def test_block_one(self, monkeypatch):
        _stub_engines(monkeypatch, [
            {"Check": "privileged-container", "Diagnostic": {"Message": "priv"}}])
        monkeypatch.setattr(helm, "find_charts", lambda: ["helm/anychart"])
        monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
        assert helm.main() == 1

    @pytest.mark.parametrize("argv", [["prog", "--ci"], ["prog"]])
    def test_engine_missing_is_a_caller_error_with_or_without_ci(self, monkeypatch, argv):
        # #3611 Q1 (owner 2026-11-06): Mode B did not run — the contract's 2
        # whether or not --ci was passed; it used to be a WARN and rc 0.
        _engines_missing(monkeypatch)
        monkeypatch.setattr(helm, "find_charts", lambda: ["helm/x"])
        monkeypatch.setattr(sys, "argv", argv)
        assert helm.main() == 2

    def test_render_failure_is_caller_error(self, monkeypatch):
        # helm render failing is "couldn't run the check" => caller-error (2),
        # NOT a non-compliant-chart finding (1). (#452 / CodeRabbit #737)
        monkeypatch.setattr(helm, "helm_source_files", lambda: [])
        _engines_present(monkeypatch)
        monkeypatch.setattr(helm, "helm_render", lambda c, v, s=(): _no_verdict("boom"))
        monkeypatch.setattr(helm, "find_charts", lambda: ["helm/x"])
        monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
        assert helm.main() == 2

    def test_kube_linter_unparseable_is_caller_error(self, monkeypatch):
        # kube-linter failing/unparseable is "couldn't run" => caller-error (2).
        _stub_engines(monkeypatch, None, rendered="kind: x\n")
        monkeypatch.setattr(helm, "find_charts", lambda: ["helm/x"])
        monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
        assert helm.main() == 2

    def test_render_failure_caller_error_wins_over_block(self, monkeypatch):
        # If BOTH a real CRITICAL finding AND a render failure are present,
        # the caller-error (couldn't fully run) wins over the violation exit.
        def _render(chart_dir, values_rel, extra_sets=()):
            return _no_verdict("boom") if "broken" in chart_dir else _ran("kind: x\n")

        monkeypatch.setattr(helm, "helm_source_files", lambda: [])
        _engines_present(monkeypatch)
        monkeypatch.setattr(helm, "helm_render", _render)
        monkeypatch.setattr(helm, "kube_linter_lint", lambda r: _ran([
            {"Check": "privileged-container", "Diagnostic": {"Message": "p"}}]))
        monkeypatch.setattr(helm, "find_charts",
                            lambda: ["helm/ok", "helm/broken"])
        monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
        assert helm.main() == 2
