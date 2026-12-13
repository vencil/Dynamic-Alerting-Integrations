"""helm/tenant-api: every image block's values are checked, not just its keys (#4736).

#1337 moved the git init containers' image into ``gitInit.image`` and closed its
key set, but each value was a bare ``string``: ``repository: ""`` rendered
``image: ":v2.56.1@sha256:…"`` and the mistake only surfaced as a pull failure
on the cluster. Three other image blocks (``image``, ``generator.image``,
``oauth2Proxy.image``) had no schema at all.

What these tests pin:

- every mapping in values.yaml that holds a ``repository`` (an image block) has
  a schema at the same path that closes its keys and constrains each value: a
  repository with no ``:tag``/``@digest``/whitespace, a tag in the OCI tag
  grammar (empty only where the template falls back to another tag), a digest
  that is empty or ``sha256:<64 hex>``, and the pullPolicy enum; the keys the
  template cannot do without are ``required`` (a null drops a key, and Helm then
  renders ``image: ":tag"``). ``digest`` is never required: null is how an
  operator says "run by tag". Walking values.yaml, not the schema, means a new
  image block without a schema fails here instead of going unseen;
- the chart, rendered with each bad value, fails on the schema — and with the
  defaults, a partial override and a cleared digest still renders.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _helm_gate import helm_required

_ROOT = Path(__file__).resolve().parents[2]
# ⛔ One literal "helm/tenant-api" string (verify_diff.py maps tests to sources
# by scanning for literal paths).
_CHART = _ROOT / "helm/tenant-api"
from _render_baseline import render_base_file  # noqa: E402
_BASELINE = render_base_file("tenant-api")
_HAS_HELM = shutil.which("helm") is not None
_REQUIRE_HELM = helm_required()

_REPOSITORY = "^([^\\s@/]+/)*[^\\s@:/]+$"
_DIGEST = "^(sha256:[0-9a-f]{64})?$"
_TAG = "[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
_PULL_POLICIES = ["Always", "IfNotPresent", "Never"]
#: Image blocks whose empty tag the template replaces with another tag.
_TAG_MAY_BE_EMPTY = {"image", "recipePreview.image"}
#: Image blocks that pin a release tag pattern of their own.
_OWN_TAG_PATTERN = {"portal.image": "^v[0-9]+\\.[0-9]+\\.[0-9]+(-[0-9A-Za-z.-]+)?$"}
_KNOWN = {"image", "gitInit.image", "generator.image", "recipePreview.image",
          "oauth2Proxy.image", "portal.image"}
_GOOD_DIGEST = "sha256:" + "0" * 64


def _schema() -> dict:
    return json.loads((_CHART / "values.schema.json").read_text(encoding="utf-8"))


def _value_image_blocks(node: object, path: tuple[str, ...] = ()) -> dict[str, dict]:
    found: dict[str, dict] = {}
    if isinstance(node, dict):
        if "repository" in node:
            found[".".join(path)] = node
        for key, child in node.items():
            found |= _value_image_blocks(child, (*path, str(key)))
    return found


def _schema_at(schema: dict, dotted: str) -> dict:
    node = schema
    for key in dotted.split("."):
        node = node.get("properties", {}).get(key)
        assert isinstance(node, dict), f"the schema has no node at {dotted} (stopped at {key})"
    return node


def test_every_image_block_in_values_has_a_closed_constrained_schema() -> None:
    values = yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8"))
    blocks = _value_image_blocks(values)
    assert _KNOWN <= blocks.keys(), f"anti-vacuity: image blocks read {sorted(blocks)}"
    schema = _schema()
    for where, block in blocks.items():
        node = _schema_at(schema, where)
        props = node.get("properties", {})
        assert node.get("additionalProperties") is False, f"{where}: keys not closed"
        assert set(block) <= props.keys(), f"{where}: values keys {sorted(block)} vs schema {sorted(props)}"
        assert props["repository"].get("minLength", 0) >= 1, f"{where}.repository may be empty"
        assert props["repository"].get("pattern") == _REPOSITORY, f"{where}.repository: {props['repository']}"
        if "tag" in props:
            want = _OWN_TAG_PATTERN.get(where) or (
                f"^({_TAG})?$" if where in _TAG_MAY_BE_EMPTY else f"^{_TAG}$")
            assert props["tag"].get("pattern") == want, f"{where}.tag: {props['tag']}"
        if "digest" in props:
            assert props["digest"].get("pattern") == _DIGEST, f"{where}.digest: {props['digest']}"
        assert props["pullPolicy"].get("enum") == _PULL_POLICIES, f"{where}.pullPolicy"
        required = set(node.get("required", []))
        need = {"repository", "pullPolicy"} | (
            set() if where in _TAG_MAY_BE_EMPTY or where in _OWN_TAG_PATTERN else {"tag"})
        assert need <= required, f"{where}: required {sorted(required)} lacks {sorted(need - required)}"
        if where not in _OWN_TAG_PATTERN:
            assert "digest" not in required, f"{where}: digest must stay optional (null = run by tag)"


def _helm_or_skip() -> None:
    if not _HAS_HELM:
        if _REQUIRE_HELM:
            pytest.fail(f"helm is required here ({_REQUIRE_HELM}) but not on PATH")
        pytest.skip("helm CLI not on PATH")


def _render(*sets: str) -> subprocess.CompletedProcess:
    """Each item is `k=v` (sent as --set-string) or `!k=v` (sent as --set, for null)."""
    args = ["helm", "template", "t", str(_CHART), "-f", str(_BASELINE)]
    for kv in sets:
        args += ["--set", kv[1:]] if kv.startswith("!") else ["--set-string", kv]
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          timeout=120, check=False)


def test_the_shipped_defaults_render() -> None:
    _helm_or_skip()
    r = _render()
    assert r.returncode == 0, r.stderr
    assert "alpine/git:" in r.stdout, "anti-vacuity: the git init image did not render"
    ok = _render(f"gitInit.image.digest={_GOOD_DIGEST}", f"recipePreview.image.digest={_GOOD_DIGEST}",
                 "recipePreview.image.tag=v9.9.9", "generator.image.repository=registry.example:5000/mirror/da-tools")
    assert ok.returncode == 0, ok.stderr


@pytest.mark.parametrize(("sets", "image"), [
    (("gitInit.image.repository=example.org/git",), "example.org/git:v2.56.1@sha256:"),
    (("!gitInit.image.digest=null",), 'image: "alpine/git:v2.56.1"\n'),
])
def test_a_partial_override_or_a_cleared_digest_renders(sets: tuple[str, ...], image: str) -> None:
    _helm_or_skip()
    r = _render(*sets)
    assert r.returncode == 0, r.stderr
    assert image in r.stdout, f"{sets}: {image!r} not rendered"


@pytest.mark.parametrize(("kv", "field"), [
    ("gitInit.image.repository=", "repository"),
    ("gitInit.image.repository=alpine/git:v1", "repository"),
    ("gitInit.image.repository=alpine/git@" + _GOOD_DIGEST, "repository"),
    ("gitInit.image.repository= ", "repository"),
    ("!gitInit.image.repository=null", "repository"),
    ("gitInit.image.tag=", "tag"),
    ("!gitInit.image.tag=null", "tag"),
    ("gitInit.image.tag=v2.56.1@" + _GOOD_DIGEST, "tag"),
    ("gitInit.image.tag=latest:v2", "tag"),
    ("gitInit.image.digest=sha256:abc", "digest"),
    ("gitInit.image.digest=sha256:" + "A" * 64, "digest"),
    ("gitInit.image.digest=sha512:" + "0" * 128, "digest"),
    ("gitInit.image.pullPolicy=always", "pullPolicy"),
    ("!gitInit.image.pullPolicy=null", "pullPolicy"),
    ("recipePreview.image.digest=sha256:abc", "digest"),
    ("recipePreview.image.tag=v1@" + _GOOD_DIGEST, "tag"),
    ("!recipePreview.image.repository=null", "repository"),
    ("!recipePreview.image.pullPolicy=null", "pullPolicy"),
    ("!portal.image.pullPolicy=null", "pullPolicy"),
    ("image.repository=", "repository"),
    ("image.digest=" + _GOOD_DIGEST, "digest"),
    ("generator.image.digest=sha256:abc", "digest"),
    ("generator.image.tag=", "tag"),
    ("oauth2Proxy.image.tag=v1@" + _GOOD_DIGEST, "tag"),
    ("oauth2Proxy.image.digest=sha256:abc", "digest"),
])
def test_a_bad_image_value_fails_the_schema(kv: str, field: str) -> None:
    _helm_or_skip()
    r = _render(kv)
    assert r.returncode != 0, f"{kv} rendered"
    assert "values don't meet the specifications of the schema" in r.stderr, r.stderr
    assert field in r.stderr, r.stderr
