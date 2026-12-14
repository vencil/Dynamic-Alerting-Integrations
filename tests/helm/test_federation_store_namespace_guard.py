"""test_federation_store_namespace_guard.py — #1313 store/consumer namespace drift

The federation token store is a ConfigMap that **three** workloads have to agree
on the location of: tenant-api writes it through the API, while
federation-gateway and federation-reconciler each mount it as a projected
VOLUME. A volume can only ever resolve a ConfigMap in the mounting pod's OWN
namespace — mounting is not an API read that can cross namespaces.

Under the documented install paths those namespaces did NOT agree
(`helm install tenant-api … -n tenant-api` in
docs/getting-started/for-platform-engineers.md vs "install the chart in the
`monitoring` namespace" in helm/federation-gateway/README.md), and the failure
was completely silent: the gateway's volume is `optional: true`, so its pod
started Ready with **no** revoked.txt, the Lua filter loaded an EMPTY revoked
set, and every revoked token was honoured until its TTL. Kubernetes emits no
event for a missing optional ConfigMap (verified on a live cluster), and the
Lua's missing-file branch emits no log either (#1236), so nothing anywhere said
so.

`federation.store.namespace` fixes it by letting the store live where its
consumers are. That value now feeds FOUR places, and this file exists because
every one of them is a chance to re-derive it independently:

  * the ConfigMap's own ``metadata.namespace``
  * the Role (a Role only grants access to objects in ITS namespace, so it has
    to follow the ConfigMap)
  * the RoleBinding
  * the ``--federation-namespace`` setting the binary reads (passed as
    ``TA_FEDERATION_NAMESPACE``, ADR-036 §12)

The assertions below are deliberately **equality between the rendered places**
rather than each place against a literal. A literal-per-place test passes when
three of them drift together, which is exactly the shape of the bug: every
individual file looked locally correct, and only the *relationship* between
them was wrong.

The ServiceAccount subject is asserted separately and in the OPPOSITE
direction: it must stay in the release namespace. It is the one thing that must
NOT follow the store — the pod still runs where it always did, and a subject
that "helpfully" moved with the Role would grant nothing at all.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _helm_gate import helm_required
from _render_baseline import baseline_args

_REPO_ROOT = Path(__file__).resolve().parents[2]
# ⛔ Keep this as ONE literal "helm/tenant-api" string, not `/ "helm" / "tenant-api"`.
# scripts/tools/dx/verify_diff.py builds its text_map by scanning test files for
# literal path strings, so the split form registers this guard against NOTHING —
# a change to the chart would not select it, and the gate would exist without
# ever running on the thing it guards (caught by review on #1313).
_CHART = _REPO_ROOT / "helm/tenant-api"

_RELEASE_NS = "tenant-api"
_CONSUMER_NS = "monitoring"

_HAS_HELM = shutil.which("helm") is not None
_needs_helm = pytest.mark.skipif(not _HAS_HELM, reason="helm CLI not on PATH")
# Set to "1" by the CI job that installs helm (ci.yml python-tests-run ``env:``).
# When set, a missing binary is a FAILURE, not a skip — a broken setup-helm step
# would otherwise turn every assertion here into a green no-op (#1300 precedent).
_REQUIRE_HELM = helm_required()  # tests/_helm_gate.py: CI or a remote session


def test_helm_present_when_required() -> None:
    """Fail-closed guard against silent disarmament."""
    if _REQUIRE_HELM:
        assert _HAS_HELM, (
            f"{_REQUIRE_HELM}: but no `helm` on PATH — the render assertions in "
            "this file would have skipped silently"
        )


def _render(*, store_namespace: str | None) -> list[dict]:
    cmd = [
        "helm", "template", "ta", str(_CHART), *baseline_args(_CHART), "-n", _RELEASE_NS,
        "--set", "federation.enabled=true",
    ]
    if store_namespace is not None:
        cmd += ["--set", f"federation.store.namespace={store_namespace}"]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=60)
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def _store_places(docs: list[dict]) -> dict[str, str]:
    """The namespaces that must agree, keyed by where they were read from."""
    places: dict[str, str] = {}
    for d in docs:
        kind, meta = d.get("kind"), d["metadata"]
        name = meta.get("name", "")
        if kind == "ConfigMap" and name == "tenant-federation-store":
            places["configmap"] = meta["namespace"]
        elif kind == "ConfigMap" and name == "tenant-federation-history":
            # #4828: the token history rides on the same Role, so it must sit
            # where the Role grants — a history left in another namespace is
            # a 403 that silently turns the feature off.
            places["history_configmap"] = meta["namespace"]
        elif kind in ("Role", "RoleBinding") and name.endswith("-federation"):
            places[kind.lower()] = meta["namespace"]
        elif kind == "Deployment":
            for c in d["spec"]["template"]["spec"]["containers"]:
                # ADR-036 §12: passed as TA_FEDERATION_NAMESPACE, not an arg.
                for e in c.get("env") or []:
                    if e.get("name") == "TA_FEDERATION_NAMESPACE":
                        places["flag"] = e["value"]
    return places


def _subject_namespaces(docs: list[dict]) -> list[str]:
    return [
        s["namespace"]
        for d in docs
        if d.get("kind") == "RoleBinding" and d["metadata"]["name"].endswith("-federation")
        for s in d.get("subjects", [])
    ]


@_needs_helm
@pytest.mark.parametrize("store_ns", [None, ""])
def test_default_keeps_everything_in_the_release_namespace(store_ns: str | None) -> None:
    """Unset and explicitly-empty are the historical behaviour — existing
    installs must not move when they upgrade onto this chart."""
    places = _store_places(_render(store_namespace=store_ns))
    assert set(places) == {"configmap", "history_configmap", "role", "rolebinding", "flag"}, (
        f"a place stopped being rendered: {sorted(places)}"
    )
    assert set(places.values()) == {_RELEASE_NS}, places


@_needs_helm
def test_store_namespace_moves_all_four_places_together() -> None:
    """The relationship, not the literal: one value, four consumers of it."""
    places = _store_places(_render(store_namespace=_CONSUMER_NS))
    assert set(places) == {"configmap", "history_configmap", "role", "rolebinding", "flag"}, (
        f"a place stopped being rendered: {sorted(places)}"
    )
    assert set(places.values()) == {_CONSUMER_NS}, (
        "the store namespace did not reach every place that needs it — a place "
        f"left behind renders the control silently inert: {places}"
    )


@_needs_helm
def test_service_account_subject_stays_in_the_release_namespace() -> None:
    """The subject must NOT follow the store: the pod still runs in the release
    namespace, and a subject that moved with the Role would bind to a
    ServiceAccount that does not exist."""
    subjects = _subject_namespaces(_render(store_namespace=_CONSUMER_NS))
    assert subjects == [_RELEASE_NS], (
        f"RoleBinding subject namespace(s) {subjects} — must stay {_RELEASE_NS!r} "
        "so the grant reaches the ServiceAccount the pod actually uses"
    )


def test_data_move_guard_is_wired_and_defaults_to_refusing() -> None:
    """The #1313 data-move guard: moving the store strands the existing
    revocation set, so the chart refuses to render that move while the old
    object still holds data.

    ⚠️ COVERAGE HONESTY — the guard's actual firing CANNOT be tested here.
    Helm's ``lookup`` returns empty under ``helm template`` AND under
    ``--dry-run``, by design, so it only evaluates during a real
    ``helm install/upgrade``. Verified out-of-band on a live kind cluster
    across four cases: (1) no cluster → renders, (2) real install with an empty
    old namespace → not blocked, (3) old namespace holding a store.json →
    refused, naming the byte count and the escape hatch, (4) with the flag →
    passes.

    What IS mechanically pinned here is the part that would silently disarm it:
    the escape hatch defaulting to off, and the template still performing the
    lookup at all. A guard whose bypass ships as `true`, or whose lookup was
    dropped in a refactor, renders identically to no guard.
    """
    values = yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8"))
    store = values["federation"]["store"]
    assert "acknowledgeDataMove" in store, (
        "the data-move escape hatch is gone — the guard either no longer exists "
        "or can no longer be bypassed deliberately"
    )
    assert store["acknowledgeDataMove"] is False, (
        f"escape hatch ships as {store['acknowledgeDataMove']!r}; shipping it on "
        "is indistinguishable from having no guard"
    )
    tmpl = (_CHART / "templates/configmap-federation-store.yaml").read_text(encoding="utf-8")
    assert "lookup" in tmpl and "fail" in tmpl, (
        "the store template no longer looks up the old ConfigMap / no longer "
        "fails — the guard is inert while values.yaml still advertises it"
    )


@_needs_helm
def test_role_moves_rather_than_being_duplicated() -> None:
    """Exactly one Role/RoleBinding pair, in the store's namespace. A copy left
    in the release namespace would keep granting access to an object that is no
    longer there, and read as if the permission model were unchanged."""
    docs = _render(store_namespace=_CONSUMER_NS)
    for kind in ("Role", "RoleBinding"):
        found = [
            d["metadata"]["namespace"]
            for d in docs
            if d.get("kind") == kind and d["metadata"]["name"].endswith("-federation")
        ]
        assert found == [_CONSUMER_NS], f"{kind} rendered {found}, expected exactly [{_CONSUMER_NS!r}]"


def test_data_move_guard_also_counts_the_account_id_high_water_mark() -> None:
    """#2928: the store ConfigMap also carries the AccountID high-water mark as
    an annotation. A store with no live tokens can still hold it, so the guard
    must count it as data — and look for it under the exact name tenant-api
    writes, or the check is inert while reading as present.

    Like the guard above, its firing needs a real cluster (``lookup``); what is
    pinned here is the name agreeing across the Go constant and the template.
    """
    go_src = (_REPO_ROOT / "components/tenant-api/internal/federation/token/highwater.go").read_text(encoding="utf-8")
    m = re.search(r'^const HighWaterAnnotation = "([^"]+)"$', go_src, re.MULTILINE)
    assert m, "token.HighWaterAnnotation is gone or no longer a plain string constant"
    name = m.group(1)
    tmpl = (_CHART / "templates/configmap-federation-store.yaml").read_text(encoding="utf-8")
    assert f'$old.metadata.annotations | default dict) "{name}"' in tmpl, (
        f"the data-move guard does not read the {name!r} annotation off the old "
        "store — moving the namespace would strand the AccountID high-water mark"
    )
    assert "(or $stranded $highWater)" in tmpl, (
        "the guard reads the high-water mark but no longer refuses on it"
    )


@_needs_helm
@pytest.mark.parametrize("store_ns", [None, _CONSUMER_NS])
def test_the_one_role_grants_the_history_configmap(store_ns: str | None) -> None:
    """#4828: the token history gets no Role of its own — the existing
    federation Role names it beside the store, get+update only, and that Role
    lives in the namespace the history ConfigMap is rendered into."""
    docs = _render(store_namespace=store_ns)
    roles = [d for d in docs if d.get("kind") == "Role" and d["metadata"]["name"].endswith("-federation")]
    assert len(roles) == 1, f"expected exactly one federation Role, got {len(roles)}"
    (rule,) = roles[0]["rules"]
    assert sorted(rule["resourceNames"]) == ["tenant-federation-history", "tenant-federation-store"], rule
    assert sorted(rule["verbs"]) == ["get", "update"], rule
    hist = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "tenant-federation-history"]
    assert len(hist) == 1, "the history ConfigMap is not rendered"
    assert hist[0]["metadata"]["namespace"] == roles[0]["metadata"]["namespace"]
    assert hist[0]["metadata"]["annotations"].get("helm.sh/resource-policy") == "keep"
    assert not hist[0].get("data"), (
        "the chart templates data into the history ConfigMap — a runtime key there "
        "would be overwritten on every `helm upgrade`"
    )
