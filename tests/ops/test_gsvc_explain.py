"""產生器容器回答一個租戶的路由由什麼組成（`explain: <tenant>`，ADR-203 §10）。

- `final` 就是產生器用來產出該租戶路由的那份合併結果；`inherited`／`profiles[].inherited`
  是不寫 `_routing` 時的合併結果（沒有 profile、或引用該 profile）。
- 只列租戶看得到的 profile：子目錄的 profile 不外流到別的子樹。
- 憑證一律遮罩，複製到別的欄位的同一個值也遮。
- 讀的是 `base_commit`，不是工作樹；讀不了的樹、不存在的租戶回 null。
- 解釋不是判定：不計入判定次數，也不能和 writes／render 一起送。

Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _gsvc_harness as h  # noqa: E402

import _gsvc_proto as proto  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="fork + pidfd + /proc: Linux only")

TOKEN = "https://hooks.example.com/T0/very-secret-token"
FILES = {
    "_defaults.yaml": ("_routing_defaults:\n  group_wait: 30s\n  repeat_interval: 4h\n"
                       "  receiver:\n    type: webhook\n"
                       f"    url: {TOKEN}\n"),
    "_routing_profiles.yaml": ("routing_profiles:\n  team-root:\n    group_wait: 45s\n"
                               "    receiver: {type: slack, api_url: {secret: {shared: s, key: k}},"
                               " channel: \"#{{tenant}}\"}\n"),
    "sub/_routing_profiles.yaml": "routing_profiles:\n  team-sub:\n    group_wait: 50s\n",
    "t-a.yaml": ("tenants:\n  t-a:\n    _routing_profile: team-root\n    _routing:\n"
                 f"      repeat_interval: 2h\n      group_by: [alertname, \"{TOKEN}\"]\n"),
    "t-b.yaml": "tenants:\n  t-b:\n    _routing: disable\n",
    "sub/t-c.yaml": "tenants:\n  t-c: {}\n",
}


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("gsvc-explain")
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    h.provide_da_guard(bin_dir)
    repo = h.init_repo(tmp / "repo")
    base = h.commit_tree(repo, FILES)
    broken = h.commit_tree(repo, {**FILES, "t-b.yaml": "tenants: {t-b: [\n"})
    svc = h.Service(tmp / "svc", repo, bin_dir=bin_dir)
    yield {"base": base, "broken": broken, "svc": svc}
    svc.stop()


def _explain(world, tenant: str, commit: str = "base") -> "dict | None":
    status, doc = world["svc"].validate(world[commit], explain=tenant)
    assert status == 200 and doc["result"] == "explained", doc
    assert proto.validate_answer_problem(status, doc) is None
    assert "very-secret-token" not in json.dumps(doc)
    return doc["explained"]


def test_the_layers_are_the_generators_own_merge(world):
    got = _explain(world, "t-a")
    assert got["final"]["group_wait"] == "45s"         # the profile's
    assert got["final"]["repeat_interval"] == "2h"     # the tenant's
    assert got["final"]["receiver"]["type"] == "slack"
    assert got["inherited"]["group_wait"] == "30s"
    assert got["inherited"]["receiver"]["type"] == "webhook"
    [prof] = got["profiles"]
    assert prof["name"] == "team-root"
    assert (prof["inherited"]["group_wait"], prof["inherited"]["repeat_interval"]) == ("45s", "4h")
    assert prof["inherited"]["receiver"]["channel"] == "#t-a"


def test_a_profile_is_listed_only_where_it_can_be_referenced(world):
    assert [p["name"] for p in _explain(world, "t-c")["profiles"]] == ["team-root", "team-sub"]


def test_a_disabled_tenant_has_no_final(world):
    got = _explain(world, "t-b")
    assert got["final"] is None and got["inherited"]["group_wait"] == "30s"


def test_no_such_tenant_and_an_unreadable_file_are_null_or_the_rest_of_the_tree(world):
    assert _explain(world, "no-such") is None
    assert _explain(world, "t-b", "broken") is None


def test_the_names_in_a_secret_reference_mask_nothing(world, tmp_path):
    """參照只有名稱、沒有憑證：同名的 receiver 型別、profile 名不能因此被遮。"""
    from _grar_merge import explained_routing
    ref = {"secret": {"key": "slack", "shared": "payments"}}
    parsed = {"all_tenants": ["t-a"], "routing_defaults": {"receiver": {"type": "slack", "api_url": ref}},
              "routing_profiles": {"payments-oncall": {"receiver": {"type": "webhook", "url": TOKEN, "title": TOKEN}}}}
    got = explained_routing(parsed, {}, "t-a")
    assert got["inherited"]["receiver"]["type"] == "slack"
    [prof] = got["profiles"]
    assert prof["name"] == "payments-oncall"
    assert TOKEN not in json.dumps(got)


def test_an_explanation_is_no_judgement(world):
    before = world["svc"].metrics()
    _explain(world, "t-a")
    after = world["svc"].metrics()
    moved = {k for k in after if k.startswith(("da_generator_judgements_total",
                                               "da_generator_judgement_runs_total"))
             and after[k] != before[k]}
    assert moved == set()


def test_explain_with_a_write_or_render_is_a_bad_request(world):
    w = [{"path": "t-b.yaml", "content_b64": h.b64("tenants: {t-b: {}}\n")}]
    assert world["svc"].validate(world["base"], w, explain="t-a")[0] == 400
    assert world["svc"].validate(world["base"], render=True, explain="t-a")[0] == 400
