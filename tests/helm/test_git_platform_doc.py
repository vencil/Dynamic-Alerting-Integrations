"""docs/integration/tenant-api-git-platform{,.en}.md: its values render with the chart.

The page is a set of ```yaml blocks to copy into one values file for
helm/tenant-api. Each sign-in platform is rendered with each write-back
platform, together with every other block, the way the page tells the reader
to. The chart's schema closes ``oauth2Proxy``, ``writeBack`` and ``rbac``, so a
renamed or misspelled key fails here; ``ingress`` is not closed, so the host is
looked up in the output. The two languages must give the same values.

NOT COVERED: the prose, and whether the platforms accept the settings.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
import _helm

_REPO = Path(__file__).resolve().parents[2]
_CHART = "helm/tenant-api"
_DOCS = ("docs/integration/tenant-api-git-platform.md",
         "docs/integration/tenant-api-git-platform.en.md")


def _blocks(doc: str) -> list[dict]:
    text = (_REPO / doc).read_text(encoding="utf-8")
    return [yaml.safe_load(b) for b in re.findall(r"^```yaml\n(.*?)^```", text, re.M | re.S)]


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _values(doc: str, provider: str, mode: str) -> dict:
    values: dict = {}
    for b in _blocks(doc):
        if b.get("oauth2Proxy", {}).get("provider", provider) != provider:
            continue
        if b.get("writeBack", {}).get("mode", mode) != mode:
            continue
        values = _merge(values, b)
    assert values["oauth2Proxy"]["provider"] == provider
    assert values["writeBack"]["mode"] == mode
    return values


def test_both_languages_give_the_same_values() -> None:
    zh, en = (_blocks(d) for d in _DOCS)
    assert zh and zh == en


@pytest.mark.needs_helm
@pytest.mark.parametrize("mode", ["pr-github", "pr-gitlab"])
@pytest.mark.parametrize("provider", ["github", "gitlab"])
def test_the_pages_values_render(provider: str, mode: str, tmp_path) -> None:
    f = tmp_path / "values.yaml"
    f.write_text(yaml.safe_dump(_values(_DOCS[0], provider, mode)), encoding="utf-8")
    out = _helm.render(_REPO / _CHART, "-f", str(f))
    assert out.returncode == 0, out.stderr
    docs = [d for d in yaml.safe_load_all(out.stdout) if isinstance(d, dict)]
    ingress = [d for d in docs if d["kind"] == "Ingress"]
    assert [r["host"] for i in ingress for r in i["spec"]["rules"]] == ["portal.example.com"]
    deploy = next(d for d in docs if d["kind"] == "Deployment")
    env = {e["name"]: e.get("value") for c in deploy["spec"]["template"]["spec"]["containers"]
           if c["name"] == "tenant-api" for e in c["env"]}
    assert env["TA_WRITE_MODE"] == mode
    # createSecret: false on the page: the reader's Secret is not replaced by a placeholder.
    assert not [d for d in docs if d["kind"] == "Secret"]
