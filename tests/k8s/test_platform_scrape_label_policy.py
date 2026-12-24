"""The optional policy on the platform scrape label refuses what the scrape job keeps (#5140).

`k8s/admission/platform-scrape-label.yaml` refuses a Service that
`platform-components` would keep, outside a namespace marked as the platform's.
No CI job applies it, so its whole spec is pinned here, with the label taken
from the scrape gate: a rename there, or any clause that lets a write through,
fails. What the expressions decide was measured on a kube-apiserver.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_ROOT / "scripts" / "tools"), str(_ROOT / "scripts" / "tools" / "lint")]
import check_scrape_reachability as gate  # noqa: E402

_FILE = _ROOT / "k8s" / "admission" / "platform-scrape-label.yaml"
_POLICY, _BINDING = yaml.safe_load_all(_FILE.read_text(encoding="utf-8"))
_MARK = "dynamic-alerting.io/platform"
#: Every key Prometheus reads as gate.PLATFORM_SCRAPE_META.
_KEYS = "^" + re.sub(r"[^a-zA-Z0-9]", "[^a-zA-Z0-9]", gate.PLATFORM_SCRAPE_LABEL) + "$"


def _carries(of: str) -> str:
    return (f"has({of}.metadata.labels) && {of}.metadata.labels.exists(k, "
            f"k.matches('{_KEYS}') && {of}.metadata.labels[k] == '{gate.PLATFORM_SCRAPE_VALUE}')")


def test_the_policy_is_exactly_this():
    assert _POLICY["spec"] == {
        "failurePolicy": "Fail",
        "matchConstraints": {"resourceRules": [{
            "apiGroups": [""], "apiVersions": ["v1"], "operations": ["CREATE", "UPDATE"],
            "resources": ["services", "services/status"]}]},
        "matchConditions": [
            {"name": "carries-the-platform-scrape-label", "expression": _carries("object")},
            {"name": "not-deleting-one-that-had-it", "expression":
                "!(has(object.metadata.deletionTimestamp) && oldObject != null && "
                + _carries("oldObject") + ")"},
        ],
        "validations": [{
            "expression": "has(namespaceObject.metadata.labels) && "
                          f"'{_MARK}' in namespaceObject.metadata.labels && "
                          f"namespaceObject.metadata.labels['{_MARK}'] == 'true'",
            "messageExpression":
                f'"namespace " + object.metadata.namespace + " is not labelled {_MARK}=true: '
                "only a platform namespace may hold a Service labelled "
                f'{gate.PLATFORM_SCRAPE_LABEL}={gate.PLATFORM_SCRAPE_VALUE}"',
            "reason": "Forbidden",
        }],
    }
    assert _BINDING["spec"] == {"policyName": _POLICY["metadata"]["name"],
                                "validationActions": ["Deny"]}


def test_the_platform_namespaces_shipped_here_are_marked_and_the_tenants_are_not():
    marked = {doc["metadata"]["name"]
              for path in (_ROOT / "k8s" / "00-namespaces").glob("*.yaml")
              for doc in yaml.safe_load_all(path.read_text(encoding="utf-8"))
              if doc and (doc["metadata"].get("labels") or {}).get(_MARK) == "true"}
    assert marked == {"monitoring", "tenant-api", "vector"}


def test_the_guide_marks_and_lists_by_the_same_labels():
    listed = gate.PLATFORM_SCRAPE_META.removeprefix("__meta_kubernetes_service_label_")
    for lang in ("", ".en"):
        guide = (_ROOT / "docs" / "integration" / f"byo-prometheus-integration{lang}.md"
                 ).read_text(encoding="utf-8")
        assert f"{_MARK}=true" in guide
        assert f'== "{listed}"' in guide
