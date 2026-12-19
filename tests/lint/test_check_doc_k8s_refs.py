"""Tests for scripts/tools/lint/check_doc_k8s_refs.py.

Pins the L2+L3 doc-staleness defense added after #141 Track B / TB-F4: docs
called Prometheus a StatefulSet, pointed at a non-existent
prometheus-statefulset.yaml, and ran `kubectl edit statefulset prometheus`
(NotFound vs the shipped Deployment). Covers:
  - build_workload_kind_map: filename-convention SOT, multi-resource manifest
  - check_manifest_paths: missing vs existing k8s/ refs, placeholder skip
  - check_workload_kind: wrong kind flagged, correct passes, customer-side
    (<placeholder>, operator prometheus-k8s) skipped, inline ignore
  - check_go_line_refs: every line-number form flagged, symbol references
    and Go-looking non-references pass, the docs tree is clean
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_doc_k8s_refs.py"
_spec = importlib.util.spec_from_file_location("check_doc_k8s_refs", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
sys.modules["check_doc_k8s_refs"] = mod
_spec.loader.exec_module(mod)


def _write(p: Path, body: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


# ---- build_workload_kind_map ------------------------------------------------

class TestKindMap:
    def test_filename_convention_is_sot(self, tmp_path):
        k8s = tmp_path / "k8s"
        _write(k8s / "deployment-prometheus.yaml", "kind: Deployment\n")
        # multi-resource manifest leading with a non-workload kind:
        _write(k8s / "deployment-kube-state-metrics.yaml",
               "kind: ServiceAccount\n---\nkind: Deployment\n")
        _write(k8s / "statefulset-foo.yaml", "kind: StatefulSet\n")
        m = mod.build_workload_kind_map(k8s)
        assert m["prometheus"] == "deployment"
        # filename wins over the leading ServiceAccount kind:
        assert m["kube-state-metrics"] == "deployment"
        assert m["foo"] == "statefulset"


# ---- check_manifest_paths ---------------------------------------------------

class TestManifestPaths:
    def test_flags_missing_k8s_path(self, tmp_path):
        _write(tmp_path / "k8s" / "03-monitoring" / "deployment-prometheus.yaml", "")
        doc = _write(tmp_path / "docs" / "g.md",
                     "see k8s/03-monitoring/prometheus-statefulset.yaml\n")
        issues = mod.check_manifest_paths([doc], tmp_path)
        assert len(issues) == 1
        assert issues[0].check == "k8s-manifest-path"

    def test_passes_existing_k8s_path(self, tmp_path):
        _write(tmp_path / "k8s" / "03-monitoring" / "deployment-prometheus.yaml", "")
        doc = _write(tmp_path / "docs" / "g.md",
                     "see k8s/03-monitoring/deployment-prometheus.yaml\n")
        assert mod.check_manifest_paths([doc], tmp_path) == []

    def test_skips_placeholder_line(self, tmp_path):
        doc = _write(tmp_path / "docs" / "g.md",
                     "see k8s/<ns>/whatever.yaml\n")
        assert mod.check_manifest_paths([doc], tmp_path) == []


# ---- check_workload_kind ----------------------------------------------------

KMAP = {"prometheus": "deployment"}


class TestWorkloadKind:
    def _scan(self, tmp_path, body):
        doc = _write(tmp_path / "docs" / "g.md", body)
        return mod.check_workload_kind([doc], KMAP, tmp_path)

    def test_flags_wrong_kubectl_kind(self, tmp_path):
        issues = self._scan(tmp_path,
                            "kubectl edit statefulset prometheus -n monitoring\n")
        assert len(issues) == 1
        assert issues[0].check == "k8s-workload-kind"
        assert "deployment" in issues[0].message

    def test_flags_wrong_filename_kind(self, tmp_path):
        issues = self._scan(tmp_path, "# k8s/.../prometheus-statefulset.yaml\n")
        assert len(issues) == 1

    def test_passes_correct_kind(self, tmp_path):
        body = ("kubectl edit deployment prometheus -n monitoring\n"
                "# deployment-prometheus.yaml\n")
        assert self._scan(tmp_path, body) == []

    def test_skips_customer_placeholder(self, tmp_path):
        # customer's own Prometheus, namespace placeholder → not our manifest
        body = "kubectl rollout restart statefulset prometheus -n <prom-ns>\n"
        assert self._scan(tmp_path, body) == []

    def test_skips_operator_named_workload(self, tmp_path):
        # prometheus-k8s (prometheus-operator) != our 'prometheus'
        body = "kubectl scale statefulset prometheus-k8s --replicas=0 -n monitoring\n"
        assert self._scan(tmp_path, body) == []

    def test_respects_inline_ignore(self, tmp_path):
        body = "kubectl edit statefulset prometheus  # k8s-ref-ignore: byo example\n"
        assert self._scan(tmp_path, body) == []


# ---- check_go_line_refs -----------------------------------------------------

class TestGoLineRefs:
    def _scan(self, tmp_path, body):
        doc = _write(tmp_path / "docs" / "g.md", body)
        return mod.check_go_line_refs([doc], tmp_path)

    @pytest.mark.parametrize("body", [
        "the buffer is in hub.go:172\n",
        "see `cmd/server/main.go:228-236`\n",
        "(`components/threshold-exporter/app/config.go` L194)\n",
        "`config_debounce.go` L313-318 decides it\n",
        "`hub.go` L172\n",
        "``hub.go`` L172\n",  # a code span of any backtick count
        "[x](https://github.com/o/r/blob/main/app/config_debounce.go#L260-L330)\n",
        "`writer.go` line 12\n",
        "`writer.go` 第 12 行\n",
        "see `hub.go:L40` for <placeholder> callers\n",  # placeholders do not excuse it
    ])
    def test_flags_a_line_number(self, tmp_path, body):
        issues = self._scan(tmp_path, body)
        assert len(issues) == 1
        assert issues[0].check == "go-line-ref"

    @pytest.mark.parametrize("body", [
        "`config_debounce.go` 的 `classifyTenant`\n",
        "`Load` in `components/threshold-exporter/app/config.go`\n",
        "go.mod pins v1.2.3; `//go:embed` reads it\n",
        "[config.go](https://github.com/o/r/blob/main/app/config.go)\n",
        "Go 1.22 and `foo.go` Load()\n",
        "the go:12 directive and algo.gopher:3\n",
    ])
    def test_passes_a_symbol_reference(self, tmp_path, body):
        assert self._scan(tmp_path, body) == []

    def test_the_docs_tree_cites_no_go_line(self):
        assert mod.check_go_line_refs(mod._doc_files(REPO_ROOT / "docs"), REPO_ROOT) == []
