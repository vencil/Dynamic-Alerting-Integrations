"""check_git_only_first_party_pins.py — a chart installed from the repo pins only released first-party images (#4483)."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools"))

import check_git_only_first_party_pins as gate  # noqa: E402
from check_chart_pull_surface import GIT_ONLY  # noqa: E402

_needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not on PATH")

RELEASED = {"tenant-api/v2.9.8", "tools/v2.9.0"}


def released(tag: str) -> bool:
    return tag in RELEASED


def _chart(root: Path, values: str, *, app_version: str = "v2.9.8",
           template: str | None = None, name: str = "demo") -> Path:
    chart = root / "helm" / name
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text(
        f"apiVersion: v2\nname: {name}\nversion: 0.1.0\nappVersion: \"{app_version}\"\n",
        encoding="utf-8")
    (chart / "values.yaml").write_text(values, encoding="utf-8")
    (chart / "templates" / "deploy.yaml").write_text(template or (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: demo}\n"
        "spec:\n  selector: {matchLabels: {a: b}}\n  template:\n"
        "    metadata: {labels: {a: b}}\n    spec:\n      containers:\n"
        "        - name: app\n"
        "          image: \"{{ .Values.image.repository }}:"
        "{{ .Values.image.tag | default .Chart.AppVersion }}\"\n"), encoding="utf-8")
    return chart


def _values(repo: str, tag: str, digest: str = "") -> str:
    return f"image:\n  repository: {repo}\n  tag: \"{tag}\"\n  digest: \"{digest}\"\n"


def test_an_unreleased_tag_in_values_is_refused(tmp_path):
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v2.9.25"))
    findings, errors = gate.check(tmp_path, ["demo"], released, render=False)
    assert errors == []
    assert len(findings) == 1 and "tenant-api/v2.9.25" in findings[0], findings


def test_a_released_tag_passes(tmp_path):
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v2.9.8"))
    assert gate.check(tmp_path, ["demo"], released, render=False) == ([], [])


def test_a_pin_of_a_feature_the_defaults_leave_off_is_still_seen(tmp_path):
    # The values path reads pins the render never reaches.
    _chart(tmp_path, "extra:\n  enabled: false\n  image:\n    repository: ghcr.io/vencil/da-tools\n"
                     "    tag: \"v9.9.9\"\n" + _values("ghcr.io/vencil/tenant-api", "v2.9.8"))
    findings, _ = gate.check(tmp_path, ["demo"], released, render=False)
    assert [f for f in findings if "tools/v9.9.9" in f and "extra.image" in f], findings


def test_a_digest_or_an_empty_tag_is_no_pin_on_the_values_path(tmp_path):
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v0.0.1", "sha256:" + "a" * 64)
           + "other:\n  image:\n    repository: ghcr.io/vencil/da-tools\n    tag: \"\"\n")
    assert gate.check(tmp_path, ["demo"], released, render=False) == ([], [])


def test_an_unknown_first_party_image_is_refused_and_third_party_is_not_judged(tmp_path):
    _chart(tmp_path, _values("ghcr.io/vencil/brand-new", "v1.0.0")
           + "third:\n  image:\n    repository: docker.io/library/busybox\n    tag: \"1.0\"\n")
    findings, _ = gate.check(tmp_path, ["demo"], released, render=False)
    assert len(findings) == 1 and "no known release line" in findings[0], findings


def test_a_tag_that_is_no_release_tag_is_refused(tmp_path):
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "latest"))
    findings, _ = gate.check(tmp_path, ["demo"], released, render=False)
    assert len(findings) == 1 and "not a vX.Y.Z release tag" in findings[0], findings


@_needs_helm
def test_the_render_path_sees_a_tag_the_template_derives(tmp_path):
    # tag "" is no pin on the values path; the template defaults it to
    # appVersion, an unreleased version: only the render sees it.
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", ""), app_version="v2.9.25")
    findings, errors = gate.check(tmp_path, ["demo"], released)
    assert errors == []
    assert len(findings) == 1 and "rendered with default values" in findings[0], findings


@_needs_helm
def test_a_chart_helm_refuses_is_an_error_not_a_pass(tmp_path):
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v2.9.8"),
           template="{{ fail \"no\" }}\n")
    findings, errors = gate.check(tmp_path, ["demo"], released)
    assert findings == [] and len(errors) == 1 and "helm template gave no render" in errors[0], errors


def test_a_listed_chart_that_does_not_exist_is_an_error(tmp_path):
    assert gate.check(tmp_path, ["gone"], released, render=False)[1] != []


@_needs_helm
def test_the_repo_charts_render_and_name_only_known_lines():
    # Tag existence is the hook's job (it may ask origin); here every chart
    # renders and every first-party image belongs to a known line.
    findings, errors = gate.check(_REPO_ROOT, GIT_ONLY, lambda tag: True)
    assert (findings, errors) == ([], [])


def test_vector_pins_no_unreleased_generator_image():
    """#4483: the vector chart pinned tenant-api:v2.9.25 before it existed."""
    findings, errors = gate.check(_REPO_ROOT, ["vector"], lambda tag: False, render=False)
    assert errors == [] and findings == [], findings


# ── the line's in-tree version (the tag the wrap-up merge is about to push) ──
def _version_sources(root: Path, tools: str = "2.10.0", tenant_api: str = "2.10.0") -> None:
    (root / "components" / "da-tools" / "app").mkdir(parents=True)
    (root / "components" / "da-tools" / "app" / "VERSION").write_text(tools + "\n", encoding="utf-8")
    (root / "helm" / "tenant-api").mkdir(parents=True)
    (root / "helm" / "tenant-api" / "Chart.yaml").write_text(
        f"apiVersion: v2\nname: tenant-api\nversion: {tenant_api}\nappVersion: \"v{tenant_api}\"\n",
        encoding="utf-8")


def test_pending_release_tags_read_each_lines_own_source(tmp_path):
    _version_sources(tmp_path)
    assert gate.pending_release_tags(tmp_path) == {"tools/v2.10.0", "tenant-api/v2.10.0"}


def test_the_in_tree_version_is_accepted_untagged(tmp_path):
    _version_sources(tmp_path)
    _chart(tmp_path, _values("ghcr.io/vencil/da-tools", "v2.10.0"))
    notes: list[str] = []
    exists = gate.with_pending_release(released, gate.pending_release_tags(tmp_path), notes)
    assert gate.check(tmp_path, ["demo"], exists, render=False) == ([], [])
    assert notes == ["tools/v2.10.0"]
    # Counterfactual: without the in-tree version the same pin is refused.
    findings, _ = gate.check(tmp_path, ["demo"], released, render=False)
    assert len(findings) == 1 and "tools/v2.10.0" in findings[0], findings


def test_a_version_no_release_will_cut_is_still_refused(tmp_path):
    """The #4483 shape: a pin on a version that is neither tagged nor this
    tree's own release version stays a finding."""
    _version_sources(tmp_path)
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v2.9.25"))
    exists = gate.with_pending_release(released, gate.pending_release_tags(tmp_path))
    findings, _ = gate.check(tmp_path, ["demo"], exists, render=False)
    assert len(findings) == 1 and "tenant-api/v2.9.25" in findings[0], findings


def test_the_in_tree_version_of_one_line_licenses_no_other(tmp_path):
    _version_sources(tmp_path, tools="2.10.0", tenant_api="2.9.8")
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v2.10.0"))
    exists = gate.with_pending_release(released, gate.pending_release_tags(tmp_path))
    findings, _ = gate.check(tmp_path, ["demo"], exists, render=False)
    assert len(findings) == 1 and "tenant-api/v2.10.0" in findings[0], findings
