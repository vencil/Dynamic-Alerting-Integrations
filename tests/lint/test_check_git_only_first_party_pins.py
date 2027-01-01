"""check_git_only_first_party_pins.py — a chart installed from the repo pins only released first-party images (#4483)."""
from __future__ import annotations

from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]

import check_git_only_first_party_pins as gate  # noqa: E402
from check_chart_pull_surface import GIT_ONLY  # noqa: E402

_needs_helm = pytest.mark.needs_helm

RELEASED = {"tenant-api/v2.9.8", "tools/v2.9.0", "v2027.1.0"}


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
    assert len(findings) == 1 and "nothing releases" in findings[0], findings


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
    """#4483: the vector chart pinned tenant-api:v2.9.25 before it existed.
    Asked of the real tags, so a pin no release has cut is red here too."""
    findings, errors = gate.check(
        _REPO_ROOT, ["vector"], gate.tag_exists_here_or_on_origin(_REPO_ROOT), render=False)
    assert errors == [] and findings == [], findings


def test_a_date_versioned_image_is_judged_by_the_tag_of_its_own_name(tmp_path):
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v2027.1.0"))
    assert gate.check(tmp_path, ["demo"], released, render=False) == ([], [])
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v2027.1.1"), name="next")
    findings, _ = gate.check(tmp_path, ["next"], released, render=False)
    assert len(findings) == 1 and "git tag v2027.1.1 exists" in findings[0], findings


def test_the_trees_placeholder_is_no_released_image(tmp_path):
    """A GIT_ONLY chart is installed from the repo as it is: nothing stamps it."""
    _chart(tmp_path, _values("ghcr.io/vencil/tenant-api", "v0.0.0-dev"))
    findings, _ = gate.check(tmp_path, ["demo"], lambda tag: True, render=False)
    assert len(findings) == 1 and "not a vX.Y.Z release tag" in findings[0], findings
