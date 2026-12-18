"""#4927：`alert_source` 的 matcher 還照 #1273 以前的租戶告警寫時，`generate-routes` 印 WARN。

#1273 之後每條出貨的租戶告警都帶 `alert_source="tenant"`；以前不帶（matcher 讀成 `""`）。
兩種舊寫法因此不報錯、靜靜失效：

- `alert_source=""`（只收租戶）——一則租戶告警都收不到（`tenant_dropped`）；
- `alert_source!=""`／`=~".+"`（只收平台）——連租戶告警也收，NOC 雙送（`tenant_doubled`）。

兩個位置各有一個 finding，都是 WARN、`blocks: never`，產出照寫：

- 生效中的 `_routing_enforced.match[i]`：`routing_enforced_match_alert_source`（解析樹時判，
  與 #4368 的 `routing_enforced_match_migrated` 同一處）；
- 組好的設定（`--base-config`，或 `--apply` 時叢集裡的來源）裡 route 與 inhibit rule 的
  matcher：`alert_source_matcher_stale`。enforced route 不在這裡重判。

租戶 id 都是 fixture 名稱（CLAUDE.md #9）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "tools"))
sys.path.insert(0, str(REPO / "scripts" / "tools" / "ops"))
from _grar_parse import load_tenant_tree  # noqa: E402
from _grar_render import stale_alert_source_findings  # noqa: E402
from _grar_routes import enforced_match_alert_source  # noqa: E402
from _grar_validate import stale_alert_source_matcher  # noqa: E402

pytestmark = pytest.mark.usefixtures("da_guard_env")

_GAR = REPO / "scripts" / "tools" / "ops" / "generate_alertmanager_routes.py"
_ENFORCED_KIND = "routing_enforced_match_alert_source"
_BASE_KIND = "alert_source_matcher_stale"

_TENANT = ("tenants:\n  t-a:\n    cpu_usage_percent: '85'\n    _routing:\n"
           "      receiver: {type: webhook, url: \"https://t-a.example.com/h\"}\n")

# (op, value) → verdict. The two old spellings of each meaning, and the ones the
# migration note recommends (#1273 changelog, BYO guide §11), which must stay quiet.
_VERDICTS = [
    ("=", "", "tenant_dropped"),
    ("!~", ".+", "tenant_dropped"),
    ("=~", "platform|", "tenant_dropped"),
    ("!=", "", "tenant_doubled"),
    ("=~", ".+", "tenant_doubled"),
    ("=", "tenant", None),
    ("!=", "platform", None),
    ("=", "platform", None),
    ("!=", "tenant", None),
    ("=~", ".*", None),
    ("=~", "tenant|platform", None),
]


@pytest.mark.parametrize("op,value,want", _VERDICTS)
def test_the_verdict(op, value, want):
    assert stale_alert_source_matcher(("alert_source", op, value)) == want


@pytest.mark.parametrize("name", ["severity", "alert_sourcex", "tenant"])
def test_another_label_is_not_judged(name):
    assert stale_alert_source_matcher((name, "=", "")) is None


# ── _routing_enforced.match ──────────────────────────────────────────────

def _enforced(match: str, enabled: str = "true") -> str:
    return (f"_routing_enforced:\n  enabled: {enabled}\n  match: {match}\n"
            "  receiver: {type: webhook, url: \"https://noc.example.com/h\"}\n")


def _tree(tmp_path: Path, noc: str) -> Path:
    d = tmp_path / "conf.d"
    d.mkdir(parents=True)
    (d / "_defaults.yaml").write_text("defaults:\n  cpu_usage_percent: 80\n", encoding="utf-8")
    (d / "_noc.yaml").write_text(noc, encoding="utf-8")
    (d / "t-a.yaml").write_text(_TENANT, encoding="utf-8")
    return d


def _gar(d: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(_GAR), "--config-dir", str(d), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=300, check=False)


def _enforced_rows(d: Path) -> list[tuple]:
    got = load_tenant_tree(str(d))
    return [(w.kind, w.severity, w.blocks, w.file, w.field) for w in got.schema_warnings
            if getattr(w, "kind", None) == _ENFORCED_KIND]


_ENFORCED_STALE = [
    ("['alert_source=\"\"']", [(0, "=", "", "tenant_dropped")]),
    ("['severity=\"critical\"', 'alert_source!=\"\"']", [(1, "!=", "", "tenant_doubled")]),
    ("['{severity=\"critical\", alert_source=~\".+\"}']", [(0, "=~", ".+", "tenant_doubled")]),
    ("['alert_source=\"\"', 'alert_source!=\"\"']",
     [(0, "=", "", "tenant_dropped"), (1, "!=", "", "tenant_doubled")]),
]
_ENFORCED_CLEAN = [
    "['alert_source=\"tenant\"']", "['alert_source!=\"platform\"']",
    "['alert_source=\"platform\"']", "['severity=\"critical\"']",
    "['alertname=\"alert_source\"']",
]


class TestEnforcedMatch:
    @pytest.mark.parametrize("match,want", _ENFORCED_STALE, ids=[m for m, _ in _ENFORCED_STALE])
    def test_stale_matcher_is_named(self, tmp_path, match, want):
        assert enforced_match_alert_source(
            yaml.safe_load(_enforced(match))["_routing_enforced"]) == want
        assert _enforced_rows(_tree(tmp_path, _enforced(match))) == [
            (_ENFORCED_KIND, "warning", "never", "_noc.yaml", f"_routing_enforced.match[{i}]")
            for i, *_ in want]

    @pytest.mark.parametrize("match", _ENFORCED_CLEAN)
    def test_clean_matcher_is_not(self, tmp_path, match):
        assert _enforced_rows(_tree(tmp_path, _enforced(match))) == []

    def test_disabled_block_is_not_judged(self, tmp_path):
        assert _enforced_rows(_tree(tmp_path, _enforced("['alert_source=\"\"']",
                                                        enabled="false"))) == []

    def test_never_blocks_and_says_the_fix(self, tmp_path):
        d = _tree(tmp_path, _enforced("['alert_source!=\"\"']"))
        p = _gar(d, "--validate", "--strict")
        assert p.returncode == 0, p.stdout + p.stderr
        out = p.stdout + p.stderr
        assert "_routing_enforced in _noc.yaml: match[0] (alert_source!=\"\")" in out, out
        assert 'alert_source!="platform"' in out and "(#4927)" in out, out


# ── the assembled config (--base-config) ─────────────────────────────────

_BASE = {
    "route": {"receiver": "default", "routes": [
        {"receiver": "noc", "matchers": ['alert_source!=""'], "continue": True},
        {"receiver": "ops", "matchers": ['severity="critical"'], "routes": [
            {"receiver": "ops-tenant", "match": {"alert_source": ""}}]},
        {"receiver": "fine", "matchers": ['alert_source="tenant"']},
    ]},
    "receivers": [{"name": n} for n in ("default", "noc", "ops", "ops-tenant", "fine")]
    + [{"name": "watchdog-heartbeat",
        "webhook_configs": [{"url": "https://deadman.example.com/h"}]}],
    "inhibit_rules": [
        {"source_matchers": ['alertname="TenantSilentWarning"', 'tenant=~".+"',
                             'da_migrated=""'],
         "target_matchers": ['severity="warning"', 'alert_source=""', 'tenant=~".+"'],
         "equal": ["tenant"]},
        {"source_matchers": ['alertname="NocMaintenance"', 'da_migrated=""'],
         "target_match_re": {"alert_source": ".+"}},
    ],
}
_BASE_WANT = [
    "route.routes[0].matchers[0]",
    "route.routes[1].routes[0].match.alert_source",
    "inhibit_rules[0].target_matchers[1]",
    "inhibit_rules[1].target_match_re.alert_source",
]


def test_the_base_matchers_are_named():
    assert [f.field for f in stale_alert_source_findings(_BASE)] == _BASE_WANT
    assert {(f.kind, f.blocks) for f in stale_alert_source_findings(_BASE)} \
        == {(_BASE_KIND, "never")}


def test_a_clean_base_says_nothing():
    clean = json.loads(json.dumps(_BASE)
                       .replace('alert_source!=\\"\\"', 'alert_source=\\"platform\\"')
                       .replace('"alert_source": ""', '"alert_source": "tenant"')
                       .replace('alert_source=\\"\\"', 'alert_source!=\\"platform\\"')
                       .replace('"alert_source": ".+"', '"alert_source": "platform"'))
    assert stale_alert_source_findings(clean) == []


def test_the_enforced_route_is_not_judged_twice():
    """The generator's enforced NOC route carries the operator's
    `_routing_enforced.match` — judged where it is read, not again here."""
    am = {"route": {"receiver": "default", "routes": [
        {"receiver": "platform-enforced", "matchers": ['alert_source=""']},
        {"receiver": "platform-enforced-t-a", "matchers": ['alert_source=""']}]}}
    assert stale_alert_source_findings(am) == []


def test_written_as_is_with_a_warning(tmp_path):
    """End to end: rc 0 under --strict, the config keeps the matchers, the
    findings document carries each one with kind / field / blocks."""
    d = _tree(tmp_path, _enforced("['alert_source=\"\"']"))
    base = tmp_path / "base.yml"
    base.write_text(yaml.safe_dump(_BASE, sort_keys=False), encoding="utf-8")
    out, doc_path = tmp_path / "am.yml", tmp_path / "findings.json"
    p = _gar(d, "--output-alertmanager", "--base-config", str(base), "--strict",
             "-o", str(out), "--findings-json", str(doc_path))
    assert p.returncode == 0, p.stdout + p.stderr
    assert 'alert_source!=""' in out.read_text(encoding="utf-8")
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    rows = [(r["kind"], r["blocks"]) for r in doc["findings"]
            if r["kind"] in (_BASE_KIND, _ENFORCED_KIND)]
    # The four base matchers, and the enforced one once (not again from the
    # rendered enforced route).
    assert sorted(rows) == sorted([(_BASE_KIND, "never")] * 4 + [(_ENFORCED_KIND, "never")]), rows
    assert p.stderr.count("(#4927)") == 5, p.stderr


def test_one_element_with_two_stale_matchers_is_one_finding():
    am = {"route": {"receiver": "default", "routes": [
        {"receiver": "noc", "matchers": ['alert_source="", alert_source!=""']}]}}
    assert [f.field for f in stale_alert_source_findings(am)] == ["route.routes[0].matchers[0]"]


def test_the_doubled_text_does_not_promise_a_second_delivery():
    """An inhibit rule delivers nothing, and a route without `continue: true`
    takes the alerts ahead of the tenants' own routes: the line says both."""
    am = {"route": {"receiver": "default"}, "inhibit_rules": [
        {"source_matchers": ['alertname="X"'], "target_matchers": ['alert_source=~".+"']}]}
    (line,) = [str(f) for f in stale_alert_source_findings(am)]
    assert "continue: true" in line and "inhibit rule suppresses" in line, line


@pytest.mark.parametrize("am", [
    None,
    ["not", "a", "mapping"],
    {"route": "not a mapping"},
    {"route": {"receiver": "default", "routes": ["not a route"]}},
    {"route": {"receiver": "default"}, "inhibit_rules": ["not a rule"]},
], ids=["none", "list", "route-str", "child-str", "rule-str"])
def test_a_misshapen_base_is_skipped_not_raised(am):
    """A base config of the wrong shape is the loader's to refuse, not this
    reader's: it judges what it can read and says nothing about the rest."""
    assert stale_alert_source_findings(am) == []
