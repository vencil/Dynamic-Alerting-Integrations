"""helm/tenant-api: every image block's values are checked, not just its keys (#4736).

#1337 moved the git init containers' image into ``gitInit.image`` and closed its
key set, but each value was a bare ``string``: ``repository: ""`` rendered
``image: ":v2.56.1@sha256:…"`` and the mistake only surfaced as a pull failure
on the cluster. ``recipePreview.image.digest`` took any string the same way.

What these tests pin:

- every object in the schema that declares ``repository`` + ``tag`` + ``digest``
  (an image block) constrains each one: a non-empty repository, a tag in the OCI
  tag grammar (empty allowed only where the template falls back to another tag),
  a digest that is empty or ``sha256:<64 hex>``, and the pullPolicy enum
  Kubernetes accepts;
- the chart, rendered with each bad value, fails on the schema — and with the
  defaults still renders, so the patterns do not reject the shipped pins.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from _helm_gate import helm_required

_ROOT = Path(__file__).resolve().parents[2]
# ⛔ One literal "helm/tenant-api" string (verify_diff.py maps tests to sources
# by scanning for literal paths).
_CHART = _ROOT / "helm/tenant-api"
_BASELINE = _ROOT / "tests/helm/tenant_api_render_baseline.yaml"
_HAS_HELM = shutil.which("helm") is not None
_REQUIRE_HELM = helm_required()

_DIGEST = "^(sha256:[0-9a-f]{64})?$"
_TAG = "[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
_PULL_POLICIES = ["Always", "IfNotPresent", "Never"]
#: Image blocks whose empty tag the template replaces with another tag.
_TAG_MAY_BE_EMPTY = {"recipePreview.image"}
_GOOD_DIGEST = "sha256:" + "0" * 64


def _schema() -> dict:
    return json.loads((_CHART / "values.schema.json").read_text(encoding="utf-8"))


def _image_blocks(node: object, path: tuple[str, ...] = ()) -> dict[str, dict]:
    found: dict[str, dict] = {}
    if isinstance(node, dict):
        props = node.get("properties", {})
        if {"repository", "tag", "digest"} <= props.keys():
            found[".".join(path)] = props
        for key, child in props.items():
            found |= _image_blocks(child, (*path, key))
    return found


def test_every_image_block_constrains_its_values() -> None:
    blocks = _image_blocks(_schema())
    assert {"gitInit.image", "recipePreview.image", "portal.image"} <= blocks.keys(), (
        f"anti-vacuity: image blocks read {sorted(blocks)}")
    for where, props in blocks.items():
        assert props["repository"].get("minLength", 0) >= 1, f"{where}.repository may be empty"
        tag = props["tag"].get("pattern")
        assert tag is not None, f"{where}.tag takes any string"
        if where in _TAG_MAY_BE_EMPTY:
            assert tag == f"^({_TAG})?$", f"{where}.tag: {tag}"
        elif where != "portal.image":        # portal pins a v-semver release tag
            assert tag == f"^{_TAG}$", f"{where}.tag: {tag}"
        assert props["digest"].get("pattern") == _DIGEST, f"{where}.digest: {props['digest']}"
        assert props["pullPolicy"].get("enum") == _PULL_POLICIES, f"{where}.pullPolicy"


def _helm_or_skip() -> None:
    if not _HAS_HELM:
        if _REQUIRE_HELM:
            pytest.fail(f"helm is required here ({_REQUIRE_HELM}) but not on PATH")
        pytest.skip("helm CLI not on PATH")


def _render(*sets: str) -> subprocess.CompletedProcess:
    args = ["helm", "template", "t", str(_CHART), "-f", str(_BASELINE)]
    for kv in sets:
        args += ["--set-string", kv]
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          timeout=120, check=False)


def test_the_shipped_defaults_render() -> None:
    _helm_or_skip()
    r = _render()
    assert r.returncode == 0, r.stderr
    assert "alpine/git:" in r.stdout, "anti-vacuity: the git init image did not render"
    ok = _render(f"gitInit.image.digest={_GOOD_DIGEST}", "gitInit.image.digest=",
                 f"recipePreview.image.digest={_GOOD_DIGEST}", "recipePreview.image.tag=v9.9.9")
    assert ok.returncode == 0, ok.stderr


@pytest.mark.parametrize(("kv", "field"), [
    ("gitInit.image.repository=", "repository"),
    ("gitInit.image.tag=", "tag"),
    ("gitInit.image.tag=v2.56.1@" + _GOOD_DIGEST, "tag"),
    ("gitInit.image.tag=latest:v2", "tag"),
    ("gitInit.image.digest=sha256:abc", "digest"),
    ("gitInit.image.digest=sha256:" + "A" * 64, "digest"),
    ("gitInit.image.digest=sha512:" + "0" * 128, "digest"),
    ("gitInit.image.pullPolicy=always", "pullPolicy"),
    ("recipePreview.image.digest=sha256:abc", "digest"),
    ("recipePreview.image.tag=v1@" + _GOOD_DIGEST, "tag"),
])
def test_a_bad_image_value_fails_the_schema(kv: str, field: str) -> None:
    _helm_or_skip()
    r = _render(kv)
    assert r.returncode != 0, f"{kv} rendered"
    assert "values don't meet the specifications of the schema" in r.stderr, r.stderr
    assert field in r.stderr, r.stderr
