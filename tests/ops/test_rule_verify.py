"""``verify-shared-rules`` (ADR-112 §5): the shared rules against the originals.

What it must not do is say "the same" of a shared rule that is not. So one
set of files that is right is compared without a false alarm, and then one
fault at a time is put into the files, each of which must be seen.
"""
from __future__ import annotations

import contextlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

import pytest
import yaml

OPS = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "ops"
SHOPS = ("shop-1", "shop-2", "shop-3")
RULES, REPORT = "phase2-rules/shared-rules.yaml", "phase2-rules/shared-rules.csv"
DEFAULTS = ".onboard/conf.d/_defaults.yaml"


def _rule(alert, expr, **more):
    return {"alert": alert, "expr": expr, "labels": {"severity": "warning"}, **more}


def _chart(ns, connections="80"):
    return [
        _rule("HighConnections", f'max by (pod) (conn{{namespace="{ns}"}}) > {connections}',
              **{"for": "1m", "annotations": {"summary": f"{ns}/db has {{{{ $value }}}}"}}),
        _rule("Offline", f'(count(up_db{{namespace="{ns}"}}) or on() vector(0)) == 0'),
        # no series of it is listed, and it reads every tenant's
        _rule("Lagging", "max by (namespace, pod) (lag) > 5", labels={"severity": "critical", "namespace": ns}),
    ]


def _write(where, tenants):
    """*tenants*: {namespace: its rules, or its groups}."""
    where.mkdir()
    for name, of in tenants.items():
        groups = of if "rules" in of[0] else [{"name": name, "rules": of}]
        (where / f"{name}.yaml").write_text(yaml.safe_dump({"groups": groups}), encoding="utf-8")
    return where


def _tool(name, *args):
    return subprocess.run([sys.executable, str(OPS / name), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", timeout=300)


def _needs_promtool():
    if shutil.which("promtool"):
        return
    if os.environ.get("RULE_SHARE_PROMTOOL_REQUIRE") == "1" or os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        pytest.fail("promtool is not on PATH")
    pytest.skip("promtool is not on PATH")


def _made(where, tenants, series=None, *more):
    """onboard's output for *tenants*, and the list of their series."""
    _needs_promtool()
    made = _tool("onboard_platform.py", "--rule-files", _write(where / "rules", tenants),
                 "--tenant-label", "namespace", "--share-rules", "-o", where / "out", *more)
    assert made.returncode == 0, made.stderr
    if series is None:
        series = [{"__name__": m, "namespace": ns, "pod": pod}
                  for m in ("conn", "up_db") for ns in tenants for pod in ("db-1", "db-2")]
    (where / "series.json").write_text(json.dumps(series), encoding="utf-8")
    return where


def _verify(where, *more, out=None):
    return _tool("verify_shared_rules.py", "--rule-files", where / "rules", "--onboard-dir",
                 out or where / "out", "--series", where / "series.json", *more)


def _document(proc, rc):
    assert proc.returncode == rc, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def _by_alert(document):
    """{alert: its status}, and every status where the tenants' are not one."""
    out = {}
    for r in document["rules"]:
        out.setdefault(r["alert"], set()).add(r["status"])
    return {alert: " or ".join(sorted(of)) for alert, of in out.items()}


@pytest.fixture(scope="module")
def right(tmp_path_factory):
    """Files that are right: shop-2 has its own number, 95."""
    return _made(tmp_path_factory.mktemp("right"),
                 {ns: _chart(ns, "95" if ns == "shop-2" else "80") for ns in SHOPS})


def test_right_files_raise_no_alarm(right):
    got = _document(_verify(right, "--json"), 0)
    assert got["summary"] == {"proved": 6, "assumed": 3, "unproved": 0, "different": 0, "kept": 0}
    assert _by_alert(got) == {"HighConnections": "proved", "Offline": "proved", "Lagging": "assumed"}
    lagging = [r for r in got["rules"] if r["alert"] == "Lagging"]
    assert all(len(r["assumed_series"]) == 2 for r in lagging)     # one cannot tell max() from sum()
    assert [e.split(":")[0] for e in got["expected_differences"]] == ["Lagging"]
    text = _verify(right)
    assert text.returncode == 0
    assert "6 proved, 3 proved on assumed labels, 0 not proved, 0 different" in text.stdout
    assert "lag{namespace" in text.stdout


#: (what, the file, its text, the fault, what is said of it)
FAULTS = [
    ("a tenant is missing", RULES, "namespace: shop-2\n", "namespace: shop-9\n", "`shop-2` is not in"),
    ("two tenants are swapped", RULES, "tenant: shop-1\n", "tenant: shop-3\n", "listed as the tenant 'shop-3'"),
    ("the threshold", DEFAULTS, ": 80", ": 70", "conf.d says 70"),
    ("a tenant's own threshold", ".onboard/conf.d/shop-2.yaml", '"95"', '"80"', "threshold is 95; conf.d says 80"),
    ("the threshold metric's name", RULES, 'metric="warning_high_connections"',
     'metric="warning_high_conections"', "conf.d says nothing"),
    ("the chart's number for an exporter that is gone", RULES, "+ 95", "+ 90", "over an hour it is 90"),
    ("for", RULES, "for: 1m", "for: 2m", "`for` is 2m"),
    ("the severity", RULES, "severity: warning\n      da_migrated", "severity: critical\n      da_migrated",
     "label `severity`"),
    ("the label that keeps it from notifying", RULES, "      da_migrated: 'true'\n", "", "label `da_migrated`"),
    ("a text", RULES, "{{ $labels.namespace }}/db", "{{ $labels.pod }}/db", "annotation `summary`"),
    ("the name", RULES, "alert: Offline", "alert: Online", "no shared rule of this name"),
    # one pod in each of its groups: no data of theirs tells max() from sum()
    ("the aggregation", RULES, "max by (pod, namespace) (conn", "sum by (pod, namespace) (conn",
     "shared-rules.yaml is not what onboard --share-rules writes from these rules: HighConnections."),
    ("another aggregation, on assumed labels", RULES, "max by (namespace, pod) (lag",
     "max by (namespace) (lag", "the original raises"),
    ("the comparison", RULES, ") == 0", ") < 0", "does not raise an alert the original raises"),
    ("the tenants' data is not told apart", RULES, 'conn{namespace!=""}', 'conn{namespace="shop-1"}',
     "does not raise an alert the original raises"),
    ("the switched off tenants' condition", RULES, "unless on (tenant) da_tenant_namespace", "",
     "writes from these rules: migrated:threshold:"),
    ("a limit on everyone's alerts", RULES, "- name: migrated-alerts\n", "- name: migrated-alerts\n  limit: 1\n",
     "writes from these rules: group migrated-alerts"),
    ("an alert nobody had", RULES, "- name: migrated-alerts\n  rules:\n",
     "- name: migrated-alerts\n  rules:\n  - alert: Boom\n    expr: vector(1)\n", "writes from these rules: Boom"),
    ("a change that is not announced", REPORT, "changed: lag had", "lag had",
     "shared-rules.csv is not what onboard --share-rules writes from these rules: Lagging"),
]


@pytest.mark.parametrize("name, text, fault, says", [f[1:] for f in FAULTS], ids=[f[0] for f in FAULTS])
def test_one_fault_is_seen(right, tmp_path, name, text, fault, says):
    out = tmp_path / "out"
    shutil.copytree(right / "out", out)
    before = (out / name).read_text(encoding="utf-8")
    assert text in before
    (out / name).write_text(before.replace(text, fault), encoding="utf-8")
    proc = _verify(right, "--json", out=out)
    got = _document(proc, 1)
    assert says in proc.stdout
    assert got["status"] == "different" and (got["different"] or got["summary"]["different"])


#: (the original, a listed series it does not read, what the shared rule says, the fault)
WIDER = [
    ('max by (pod) (conn{NS,state="active"}) > 80', {"state": "idle"}, ',state="active"', ""),
    ('(count(conn{NS,state="active"}) or on() vector(0)) == 0', {"state": "idle"}, 'state="active"', 'state=~".+"'),
    ('sum by (pod) (conn{NS,state="active"}) > 80', {"state": "idle"}, 'state="active"', 'state=~"active|idle"'),
    ('max by (pod) (conn{NS}) > 80', {"__name__": "off"}, '(conn{namespace!=""})',
     '(conn{namespace!=""}) unless on (namespace) off'),
]


@pytest.mark.parametrize("expr, other, text, fault", WIDER)
def test_a_listed_series_only_the_shared_rule_reads_is_given_data(tmp_path, expr, other, text, fault):
    """The fault a compiler would make: the row itself is different, not only
    the file another than the one written."""
    base = [{"__name__": "conn", "namespace": ns, "pod": pod, "state": "active"}
            for ns in SHOPS for pod in ("db-1", "db-2")]
    where = _made(tmp_path, {ns: [_rule("R", expr.replace("NS", f'namespace="{ns}"'))] for ns in SHOPS},
                  base + [{**s, **other} for s in base])
    assert _document(_verify(where, "--json"), 0)["summary"]["proved"] == 3
    shared = where / "out" / RULES
    before = shared.read_text(encoding="utf-8")
    assert text in before, before
    shared.write_text(before.replace(text, fault), encoding="utf-8")
    assert _document(_verify(where, "--json"), 1)["summary"]["different"] == 3


def test_what_was_not_listed_or_not_tried_is_told(tmp_path):
    """More pods than there are, for count(); more series than are tried."""
    where = _made(tmp_path, {ns: [
        _rule("Many", f'count(up_db{{namespace="{ns}"}}) > 5'),
        _rule("High", f'conn{{namespace="{ns}"}} > 5')] for ns in SHOPS},
        [{"__name__": "up_db", "namespace": ns, "pod": "db-1"} for ns in SHOPS]
        + [{"__name__": "conn", "namespace": ns, "pod": f"db-{i}"} for ns in SHOPS for i in range(45)])
    got = _document(_verify(where, "--json"), 0)
    assert _by_alert(got) == {"Many": "assumed", "High": "proved"}
    assert all(r["assumed_series"] for r in got["rules"] if r["alert"] == "Many")
    assert all("40 of the 45 series" in r["partly_tried"][0] for r in got["rules"] if r["alert"] == "High")


def test_a_kept_rule_is_known_by_its_file(tmp_path):
    """The same expression in every tenant's file, one of which is kept."""
    everyone = {ns: [_rule("Lag", "max by (namespace, pod) (conn) > 5", labels={"severity": "x", "namespace": ns})]
                for ns in SHOPS}
    everyone["shop-3"][0]["labels"]["tenant"] = "{{ $labels.pod }}"
    where = _made(tmp_path, everyone)
    got = _document(_verify(where, "--json"), 0)
    assert got["summary"]["kept"] == 1 and {r["namespace"] for r in got["rules"]} == {"shop-1", "shop-2"}


def test_a_shared_rule_that_fails_where_the_originals_do_not(right, tmp_path):
    out = tmp_path / "out"
    shutil.copytree(right / "out", out)
    doc = yaml.safe_load((out / RULES).read_text(encoding="utf-8"))
    (rule,) = [r for g in doc["groups"] for r in g["rules"] if r.get("alert") == "Offline"]
    rule["expr"] = f"({rule['expr']}) * on () group_left () up_db"
    (out / RULES).write_text(yaml.safe_dump(doc), encoding="utf-8")
    got = _document(_verify(right, "--json", out=out), 1)
    assert any("fails where the original does not" in d for d in got["different"]), got["different"]


def test_an_extra_shared_rule_is_seen(right, tmp_path):
    """The original files lost a tenant's rule that the shared ones answer for."""
    rules = tmp_path / "rules"
    shutil.copytree(right / "rules", rules)
    only = _chart("shop-3")[:2]
    (rules / "shop-3.yaml").write_text(yaml.safe_dump({"groups": [{"name": "g", "rules": only}]}),
                                       encoding="utf-8")
    proc = _tool("verify_shared_rules.py", "--rule-files", rules, "--onboard-dir", right / "out",
                 "--series", right / "series.json", "--json")
    got = _document(proc, 1)
    assert any("Lagging answers for shop-3" in d for d in got["different"])


def test_what_cannot_be_tried_is_not_proved(tmp_path):
    """Nothing says how to make these fire; and no rule is called the same."""
    where = _made(tmp_path, {ns: [
        _rule("Odd", f'stddev(conn{{namespace="{ns}"}}) > 3'),
        _rule("Never", f'conn{{namespace="{ns}"}} > 5 and conn{{namespace="{ns}"}} < 3'),
        _rule("Everyone", 'count(node) > 1')] for ns in SHOPS})
    proc = _verify(where)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 proved, 0 proved on assumed labels, 6 not proved, 0 different. 3 kept" in proc.stdout
    assert "aggregation stddev" in proc.stdout and "no data made it fire" in proc.stdout


def test_each_side_of_an_or_is_told_and_the_risks(tmp_path):
    where = _made(tmp_path, {ns: [
        _rule("Either", f'conn{{namespace="{ns}"}} > 5 or up_db{{namespace="{ns}",pod=~"a$b"}} > 7'),
        _rule("Ratio", f'conn{{namespace="{ns}"}} / on (pod) up_db{{namespace="{ns}"}} > 2'),
        _rule("ByName", f'{{__name__=~"conn|up_db",namespace="{ns}"}} > 9',
              annotations={"summary": "{{ $labels.__name__ }}"}),
    ] for ns in SHOPS})
    got = _document(_verify(where, "--json"), 0)
    either = [r for r in got["rules"] if r["alert"] == "Either"]
    assert all(len(r["untested_branches"]) == 1 and "up_db" in r["untested_branches"][0] for r in either)
    risks = "\n".join(got["risks"])
    for said in ("Ratio: if one tenant has two series", "ByName: picks metrics by a pattern",
                 "ByName: its text reads `__name__`"):
        assert said in risks, risks


def test_conf_d_says_whose_a_namespace_is(tmp_path):
    """With --config-dir the thresholds are the ones served there, once merged."""
    conf = tmp_path / "conf.d"
    conf.mkdir()
    for ns in SHOPS:
        (conf / f"team-{ns}.yaml").write_text(f"tenants:\n  team-{ns}: {{}}\n", encoding="utf-8")
    owners = "namespace_tenants:\n" + "".join(f"  {ns}: team-{ns}\n" for ns in SHOPS)
    (conf / "_defaults.yaml").write_text(owners, encoding="utf-8")
    where = _made(tmp_path, {ns: _chart(ns)[:1] for ns in SHOPS}, None, "--config-dir", conf)
    off = _document(_verify(where, "--json", "--config-dir", conf), 1)
    assert "max_metrics_per_tenant" in json.dumps(off["risks"])
    assert "conf.d says nothing" in json.dumps(off)       # served, and the key is not there: off
    draft = (where / "out" / DEFAULTS).read_text(encoding="utf-8")
    (conf / "_defaults.yaml").write_text(draft + owners, encoding="utf-8")
    assert _document(_verify(where, "--json", "--config-dir", conf), 0)["summary"]["proved"] == 3
    without = _document(_verify(where, "--json"), 1)
    assert "listed as the tenant 'team-shop-1'" in json.dumps(without)


def test_the_answer_of_prometheus_is_read(right, tmp_path):
    series = json.loads((right / "series.json").read_text(encoding="utf-8"))
    answer = tmp_path / "series.json"
    answer.write_text(json.dumps({"status": "success", "data": series}), encoding="utf-8")
    args = ("verify_shared_rules.py", "--rule-files", right / "rules", "--onboard-dir", right / "out",
            "--series", answer, "--json")
    assert _document(_tool(*args), 0)["summary"]["proved"] == 6
    asked = {"resultType": "vector", "result": [{"metric": s, "value": [0, "1"]} for s in series]}
    answer.write_text(json.dumps({"status": "success", "data": asked}), encoding="utf-8")
    assert _document(_tool(*args), 0)["summary"]["proved"] == 6
    for wrong in ({"status": "error", "error": "x"}, [{"__name__": 1}], {"status": "success"},
                  {"status": "success", "data": {"resultType": "vector", "result": [1]}},
                  {"status": "success", "data": {"resultType": "matrix", "result": []}},
                  {"status": "success", "warnings": ["partial response"], "data": series},
                  {"status": "success", "isPartial": True, "data": series}):
        answer.write_text(json.dumps(wrong), encoding="utf-8")
        proc = _tool(*args)
        assert proc.returncode == 2 and proc.stdout == "" and "--series" in proc.stderr


@contextlib.contextmanager
def _prometheus(series, asked, **says):
    """One that answers `{namespace="…"}` from *series*, and notes each query."""
    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):    # noqa: N802
            at = urllib.parse.urlsplit(self.path)
            [query] = urllib.parse.parse_qs(at.query)["query"]
            asked.append((at.path, query))
            rows = [{"metric": s, "value": [0, "1"]} for s in series
                    if query == f'{{namespace="{s["namespace"]}"}}']
            body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": rows}, **says})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_the_series_are_read_from_prometheus(right, monkeypatch):
    series = json.loads((right / "series.json").read_text(encoding="utf-8"))
    args = ("verify_shared_rules.py", "--rule-files", right / "rules", "--onboard-dir", right / "out")
    asked = []
    with _prometheus([*series, {"__name__": "conn", "namespace": "other"}], asked) as url:
        got = _document(_tool(*args, "--json", "--prometheus", url), 0)
        assert (got["summary"]["proved"], got["series"]) == (6, len(series))
        assert asked == [("/api/v1/query", f'{{namespace="{ns}"}}') for ns in sorted(
            {s["namespace"] for s in series})]
        monkeypatch.setenv("PROMETHEUS_URL", url)
        assert _document(_tool(*args, "--json"), 0)["summary"]["proved"] == 6
        nowhere = _tool(*args, "--config-dir", right / "nowhere", "--prometheus", "http://127.0.0.1:1")
        assert nowhere.returncode == 2 and "nowhere" in nowhere.stderr and "127.0.0.1" not in nowhere.stderr
        both = _tool(*args, "--prometheus", url, "--series", right / "series.json")
        assert both.returncode == 2 and "not allowed with" in both.stderr
    gone = _tool(*args, "--prometheus", url)
    assert gone.returncode == 2 and gone.stdout == "" and url in gone.stderr and "--series" in gone.stderr
    ours = {"__name__": "migrated:tenant_namespace:info", "namespace": "shop-3"}
    with _prometheus([s for s in series if s["namespace"] != "shop-3"] + [ours], []) as url:
        some = _document(_tool(*args, "--json", "--prometheus", url), 0)
        assert any(r.startswith("no series is listed of shop-3:") for r in some["risks"]), some["risks"]
    with _prometheus(series, [], warnings=["partial response" * 999]) as url:
        part = _tool(*args, "--prometheus", url)
        assert part.returncode == 2 and part.stdout == "" and "may lack series" in part.stderr
        assert len(part.stderr) < 2000
    for at in ("s3cret@127.0.0.1:1", "s3cret@127.0.0.1", "a@s3cret@127.0.0.1:1"):
        login = _tool(*args, "--prometheus", f"http://someone:{at}")  # trufflehog:ignore
        assert login.returncode == 2 and "--series" in login.stderr and "s3cret" not in login.stderr
    with _prometheus([ours], []) as url:
        empty = _tool(*args, "--prometheus", url)
        assert empty.returncode == 2 and empty.stdout == "" and "has no series" in empty.stderr


def test_a_fleet_is_compared_in_parts_and_says_the_same(tmp_path):
    """Few namespaces at once: what is found, and what is said of it, is what
    one part finds; a fault in the last part is seen too."""
    shops = [f"shop-{i}" for i in range(1, 8)]
    where = _made(tmp_path, {ns: _chart(ns, "95" if ns == "shop-2" else "80") for ns in shops})
    parts = ("import sys; sys.path[:0] = [sys.argv.pop(1)]; import verify_shared_rules as t, _rule_verify as v; "
             "import _lib_exitcodes; v._AT_ONCE, v._TOGETHER = 3, 3; _lib_exitcodes.run(t.main)")

    def in_parts(out):
        return subprocess.run([sys.executable, "-c", parts, str(OPS), "--rule-files", str(where / "rules"),
                               "--onboard-dir", str(out), "--series", str(where / "series.json"), "--json"],
                              capture_output=True, text=True, encoding="utf-8", timeout=300)
    whole, some = _verify(where, "--json"), in_parts(where / "out")
    assert _document(some, 0) == _document(whole, 0)
    assert "compared 3 of 21 alerts" in some.stderr
    draft = where / "out" / DEFAULTS
    draft.write_text(draft.read_text(encoding="utf-8").replace(": 80", ": 70"), encoding="utf-8")
    said = {r["namespace"]: r["status"] for r in _document(in_parts(where / "out"), 1)["rules"]
            if r["alert"] == "HighConnections"}
    assert said == {ns: "proved" if ns == "shop-2" else "different" for ns in shops}


def test_a_threshold_taken_from_a_tenant_of_another_part_shows(tmp_path):
    """Only shop-4's number is another, and everyone gets it once the exporter
    is gone. Two tenants at once: each of the others is seen beside it."""
    shops = ["shop-1", "shop-2", "shop-3", "shop-4"]
    where = _made(tmp_path, {ns: _chart(ns, "95" if ns == "shop-4" else "80") for ns in shops})
    shared = where / "out" / RULES
    text = shared.read_text(encoding="utf-8")
    last = ('last_over_time(user_threshold{component="migrated",metric="warning_high_connections",'
            'severity="warning"}[1h])')
    each = f"max by (tenant) ({last})"
    assert each in text
    shared.write_text(text.replace(each, f"0 * {each} + scalar(max({last}))"), encoding="utf-8")
    run = subprocess.run([sys.executable, "-c", "import sys; sys.path[:0] = [sys.argv.pop(1)]; import "
                          "verify_shared_rules as t, _rule_verify as v, _lib_exitcodes; v._AT_ONCE = 2; "
                          "_lib_exitcodes.run(t.main)", str(OPS), "--rule-files", str(where / "rules"),
                          "--onboard-dir", str(where / "out"), "--series", str(where / "series.json"), "--json"],
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    wrong = [r for r in _document(run, 1)["rules"] if r["alert"] == "HighConnections" and r["different"]]
    assert [r["namespace"] for r in wrong] == shops[:3]
    assert all("just gone it is 95" in r["different"][0] for r in wrong)


SHOPS = ("shop-1", "shop-2", "shop-3")


@pytest.mark.parametrize("expr, labels, listed, edit", [
    # `lag` is not listed: what is made up for it looks like the metrics no rule reads.
    ('lag{{namespace="{ns}"}} > 5', {}, None,
     lambda expr: expr.replace('(lag{namespace!=""}', '(max without (pod) (lag{namespace!=""})')),
    # Only wrong while the others are enrolled and have no data, and not in a case's last minute.
    ("max by (namespace, pod) (lag) > 5", {"namespace": "{ns}"},
     [{"__name__": "lag", "namespace": ns, "pod": p} for ns in SHOPS for p in ("a", "b")],
     lambda expr: f"({expr}) and on () (count(migrated:tenant_namespace:info) == 1 "
                  "or on () count(count_over_time(lag[10m]) > 3))"),
], ids=["pods of an unread metric", "others enrolled"])
def test_what_a_small_run_leaves_out_still_shows(tmp_path, expr, labels, listed, edit):
    where = _made(tmp_path, {ns: [_rule("Lag", expr.format(ns=ns), labels={
        "severity": "critical", **{k: v.format(ns=ns) for k, v in labels.items()}})] for ns in SHOPS}, listed)
    assert not any(r["different"] for r in _document(_verify(where, "--json"), 0)["rules"])
    shared = where / "out" / RULES
    doc = yaml.safe_load(shared.read_text(encoding="utf-8"))
    for rule in (r for g in doc["groups"] for r in g["rules"] if "alert" in r):
        was, rule["expr"] = rule["expr"], edit(rule["expr"])
        assert rule["expr"] != was
    shared.write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert [r["status"] for r in _document(_verify(where, "--json"), 1)["rules"]] == ["different"] * 3


def test_the_rules_keep_names_are_read_from_its_file(tmp_path):
    """The list the rules were made with, not the one the report repeats."""
    (tmp_path / "made").mkdir()
    keep = tmp_path / "keep.yaml"
    keep.write_text("- {namespace: shop-3, alert: HighConnections}\n", encoding="utf-8")
    where = _made(tmp_path / "made", {ns: _chart(ns) for ns in ("shop-1", "shop-2", "shop-3")}, None, "--keep", str(keep))
    got = _document(_verify(where, "--json", "--keep", keep), 0)
    assert got["summary"]["kept"] == 1 and got["different"] == []
    got = _document(_verify(where, "--json"), 1)
    assert any("the same --keep" in d for d in got["different"])


def test_the_one_severity_that_is_kept_is_told_from_the_other(tmp_path):
    """They say the same but for how long it has to last."""
    def two(ns):
        return [{"alert": "Two", "expr": f'conn{{namespace="{ns}"}} > 80', "for": wait, "labels": {"severity": severity}}
                for severity, wait in (("warning", "1m"), ("critical", "5m"))]
    (tmp_path / "made").mkdir()
    keep = tmp_path / "keep.yaml"
    keep.write_text("- {namespace: shop-3, alert: Two, severity: critical}\n", encoding="utf-8")
    where = _made(tmp_path / "made", {ns: two(ns) for ns in SHOPS}, None, "--keep", str(keep))
    assert _document(_verify(where, "--json", "--keep", keep), 0)["summary"]["kept"] == 1


def test_it_says_when_it_cannot_compare(right, tmp_path):
    out = tmp_path / "out"
    shutil.copytree(right / "out", out)
    report = out / REPORT
    report.write_text(report.read_text(encoding="utf-8")
                      + "Gone,,kept,,,,,why,shop-1,shop-1,x.yaml,up == 0\n", encoding="utf-8")
    proc = _verify(right, out=out)
    assert proc.returncode == 2 and "keeps Gone" in proc.stderr
    report.unlink()
    proc = _verify(right, out=out)
    assert proc.returncode == 2 and "shared-rules.csv" in proc.stderr
    bare = {**os.environ, "PATH": str(tmp_path)}
    proc = subprocess.run([sys.executable, str(OPS / "verify_shared_rules.py"), "--rule-files",
                           str(right / "rules"), "--onboard-dir", str(right / "out"), "--series",
                           str(right / "series.json")], capture_output=True, text=True,
                          encoding="utf-8", timeout=120, env=bare)
    assert proc.returncode == 2 and proc.stdout == "" and "promtool" in proc.stderr


def _listed(metric, pods=2, **more):
    return [{"__name__": metric, "namespace": ns, "pod": f"db-{i}", **more} for ns in SHOPS for i in range(pods)]


#: (what, a tenant's rules, the series, the statuses): right files, each once called different or
#: the end of the whole run.
RIGHT = [
    ("names of series that need quotes", lambda ns: [
        _rule("Dash", f'conn{{namespace="{ns}"}} > 5'),
        _rule("Set", f'{{__name__=~"pg_settings_.*",namespace="{ns}"}} > 5')],
     _listed("conn", **{"k8s-pod": "x", "a b": 'q"\\'}), {"Dash": "proved", "Set": "assumed"}),
    ("a label's text that fails", lambda ns: [
        _rule("Text", f'conn{{namespace="{ns}"}} > 5', labels={"team": "{{ $labels.pod | humanize }}"})],
     _listed("conn"), {"Text": "proved"}),
    ("a week's wait", lambda ns: [_rule("Slow", f'conn{{namespace="{ns}"}} > 5', **{"for": "1w"})],
     _listed("conn"), {"Slow": "proved"}),
    ("a rule too long to run beside one that is not", lambda ns: [
        _rule("Week", f'avg_over_time(conn{{namespace="{ns}"}}[7d]) > 5'),
        _rule("Now", f'conn{{namespace="{ns}"}} > 5')], _listed("conn"), {"Week": "unproved", "Now": "proved"}),
    ("more samples than promtool takes", lambda ns: [
        _rule("Many", f'max_over_time(rate(conn{{namespace="{ns}"}}[5m])[2h:1m]) > 3'),
        _rule("Now", f'conn{{namespace="{ns}"}} > 5')],
     _listed("conn", 30), {"Many": "proved", "Now": "proved"}),
    ("a long sum", lambda ns: [
        _rule("Sum", " + ".join(f'sum(m{i}{{namespace="{ns}"}})' for i in range(24)) + " > 5")],
     [s for i in range(24) for s in _listed(f"m{i}")], {"Sum": "proved"}),
    ("two alerts of one name, in another order", lambda ns: [
        _rule("Range", f'conn{{namespace="{ns}"}} {x}') for x in (("> 80", "< 10") if ns == "shop-2" else ("< 10", "> 80"))],
     _listed("conn"), {"Range": "proved"}),
    ("two alerts of one name on other series, in another order", lambda ns: [
        _rule("Role", f'conn{{namespace="{ns}",role="{r}"}} > 80')
        for r in (("replica", "primary") if ns == "shop-2" else ("primary", "replica"))],
     _listed("conn", role="primary") + _listed("conn", role="replica"), {"Role": "proved"}),
    ("two alerts of one name that differ in their order alone", lambda ns: [
        _rule("Gap", f'{x}{{namespace="{ns}"}} - {y}{{namespace="{ns}"}} > 5')
        for x, y in ((("b", "a"), ("a", "b")) if ns == "shop-2" else (("a", "b"), ("b", "a")))],
     _listed("a") + _listed("b"), {"Gap": "proved"}),
    ("one with what the other lost", lambda ns: [
        _rule("R", f'a{{namespace=~"{ns}"}} > 5'), _rule("R", f'a{{namespace="{ns}",job=~"j.*"}} > 5')],
     _listed("a", job="j1") + _listed("a", job="k"), {"R": "proved"}),
    ("one rule written in two ways", lambda ns: [
        _rule("Same", f'conn{{namespace="{ns}"}} > 5'), _rule("Same", f'(conn{{namespace="{ns}"}}) > 5')],
     _listed("conn"), {"Same": "proved"}),
    ("an age with a second condition on the same time", lambda ns: [
        _rule("Backup", f'(time() - last{{namespace="{ns}"}} > 86400) and last{{namespace="{ns}"}} > 0'),
        _rule("All", "max by (namespace, pod) ((time() - last > 3600) and last > 0)",
              labels={"severity": "x", "namespace": ns})],
     _listed("last"), {"Backup": "proved", "All": "proved"}),
    ("an age shorter than a run", lambda ns: [
        _rule("Peer", f'time() - last{{namespace="{ns}"}} > 300 and last{{namespace="{ns}"}} > 0', **{"for": "2m"})],
     _listed("last"), {"Peer": "proved"}),
    ("an age of what does not move", lambda ns: [
        _rule("Stuck", f'time() - last{{namespace="{ns}"}} > 3600 and changes(last{{namespace="{ns}"}}[30m]) == 0')],
     _listed("last"), {"Stuck": "proved"}),
    ("one rule twice", lambda ns: [_rule("Twice", f'conn{{namespace="{ns}"}} > 5')] * 2,
     _listed("conn"), {"Twice": "proved"}),
]


@pytest.mark.parametrize("rules, series, want", [r[1:] for r in RIGHT], ids=[r[0] for r in RIGHT])
def test_right_files_once_mistaken(tmp_path, rules, series, want):
    where = _made(tmp_path, {ns: rules(ns) for ns in SHOPS}, series)
    got = _document(_verify(where, "--json"), 0)
    assert _by_alert(got) == want, json.dumps(got["rules"], indent=1)
    assert all(r["why"] for r in got["rules"] if r["status"] == "unproved")


def test_a_rule_conf_d_switches_off_is_told(right, tmp_path):
    conf = tmp_path / "conf.d"
    shutil.copytree(right / "out" / ".onboard" / "conf.d", conf)
    for ns in ("shop-1", "shop-3"):
        (conf / f"{ns}.yaml").write_text(
            f"tenants:\n  {ns}: {{{'migrated_warning_high_connections: disable' if ns == 'shop-1' else ''}}}\n",
            encoding="utf-8")
    got = _document(_verify(right, "--json", "--config-dir", conf), 0)
    (off,) = [r for r in got["rules"] if r["status"] == "unproved"]
    assert (off["alert"], off["namespace"]) == ("HighConnections", "shop-1") and "switches it off" in off["why"][0]


def test_nothing_shared_is_nothing_to_compare(tmp_path):
    where = _made(tmp_path, {"shop-1": [_rule("Gone", 'absent(up{namespace="shop-1"})')]})
    proc = _verify(where)
    assert proc.returncode == 2 and "onboard shared no rule" in proc.stderr


def test_a_side_of_an_or_that_cannot_fire_is_told(tmp_path):
    """Data made for the right side makes the left one fire instead."""
    where = _made(tmp_path, {ns: [_rule(
        "Either", 'X > 5 or (X > 10 and X < 0)'.replace("X", f'conn{{namespace="{ns}"}}'))] for ns in SHOPS})
    got = _document(_verify(where, "--json"), 0)
    assert all(len(r["untested_branches"]) == 1 and "> 10" in r["untested_branches"][0] for r in got["rules"]), got


def _tampered(where, out, change):
    """onboard's output with *change* made to the shared rules."""
    shutil.copytree(where / "out", out)
    doc = yaml.safe_load((out / RULES).read_text(encoding="utf-8"))
    change(doc["groups"])
    (out / RULES).write_text(yaml.safe_dump(doc), encoding="utf-8")
    return out


def test_rules_in_another_order_are_not_what_was_written(right, tmp_path):
    """A threshold before the list of tenants that it reads is a minute late."""
    out = _tampered(right, tmp_path / "out", lambda groups: groups[0]["rules"].reverse())
    got = _document(_verify(right, "--json", out=out), 1)
    assert any("group migrated-tenants" in d for d in got["different"]), got["different"]


@pytest.mark.parametrize("bad", [
    "({E}) or (max by (namespace, tenant) ({E}) and {MORE})",
    "({E}) and {ONE} or (label_replace({E}, \"pod\", \"no-$1\", \"pod\", \"(.*)\") and {MORE})",
], ids=["one more", "another pod"])
def test_other_alerts_beside_other_tenants_are_seen(tmp_path, bad):
    """It fires either way: with the others' data, not the same ones."""
    where = _made(tmp_path, {ns: [_rule("Lag", "max by (namespace, pod) (conn) > 5",
                                        labels={"severity": "x", "namespace": ns})] for ns in SHOPS})
    (where / "series.json").write_text(json.dumps([
        {"__name__": "conn", "namespace": ns, "pod": pod} for ns in SHOPS for pod in ("/u/{id}", 'a "b", {c="d"} 1')]),
        encoding="utf-8")

    def more(groups):
        (rule,) = [r for g in groups for r in g["rules"] if "alert" in r]
        count = "on () count(count by (namespace) (conn))"
        rule["expr"] = bad.format(E=f"({rule['expr']})", MORE=f"{count} > 1", ONE=f"{count} == 1")
    got = _document(_verify(where, "--json", out=_tampered(where, tmp_path / "bad", more)), 1)
    assert any("depends on other tenants" in d for r in got["rules"] for d in r["different"]), got["rules"]


def test_groups_in_another_order_are_the_same_rules(tmp_path):
    """One alert in the same words, in two groups of another interval."""
    def groups(ns):
        rule = _rule("Both", f'a{{namespace="{ns}"}} > 5 and b{{namespace="{ns}"}} > 1')
        return [{"name": every, "interval": every, "rules": [rule]} for every in ("30s", "2m")]
    where = _made(tmp_path, {ns: groups(ns) for ns in SHOPS}, _listed("a") + _listed("b"))
    got = _document(_verify(where, "--json", out=_tampered(where, tmp_path / "turned", list.reverse)), 0)
    assert {r["status"] for r in got["rules"]} == {"proved"} and len(got["rules"]) == 2 * len(SHOPS)


def test_every_copy_of_a_rule_that_stays_is_reported(tmp_path):
    """One tenant's namespaces have another number; one has its rule twice."""
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "_defaults.yaml").write_text(yaml.safe_dump(
        {"defaults": {}, "namespace_tenants": {"shop-1": "one", "shop-2": "one", "shop-3": "three"}}), encoding="utf-8")
    for tenant in ("one", "three"):
        (conf / f"{tenant}.yaml").write_text(yaml.safe_dump({"tenants": {tenant: {}}}), encoding="utf-8")
    where = _made(tmp_path, {ns: [_rule("R", f'conn{{namespace="{ns}"}} > {n}')] * times
                             for ns, n, times in (("shop-1", 5, 2), ("shop-2", 6, 1), ("shop-3", 5, 1))},
                  _listed("conn"), "--config-dir", conf)
    # its thresholds are not in this conf.d yet, which is said of shop-3 alone
    got = _document(_verify(where, "--json", "--config-dir", conf), 1)
    assert [r["namespace"] for r in got["rules"]] == ["shop-3"] and got["summary"]["kept"] == 3


@pytest.mark.parametrize("text", ['{a="b} 1', '{a="b"} x y', "junk"])
def test_an_answer_that_does_not_read_is_no_empty_answer(text):
    import _rule_verify
    with pytest.raises(_rule_verify._NotRun):
        _rule_verify._printed(text)


def test_a_name_no_tenant_can_have_writes_no_file(right, tmp_path, monkeypatch):
    import argparse

    import verify_shared_rules
    (tmp_path / "t").mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "t"))
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: None)     # what was written stays
    monkeypatch.setattr(verify_shared_rules, "_served", lambda tree: sorted(p.name for p in tree.iterdir()))
    got = verify_shared_rules._served_draft(argparse.Namespace(onboard_dir=str(right / "out")),
                                            {"shop-9", "../../../escaped", str(tmp_path / "absolute")})
    assert "shop-9.yaml" in got
    assert not [p for p in tmp_path.rglob("*") if p.stem in ("escaped", "absolute")]


@pytest.mark.parametrize("bad", [{"synth": None}, {"cases": None}, {"branches": [None]}, {"why": [1]},
                                 {"beside": None}, {"cases": [None]}, {"window": True},
                                 *({"cases": [{"want": "fire", "absent": False, "branch": "", "extra": extra,
                                               "series": [{"labels": labels, "kind": "const", "v": v}]}]}
                                   for extra, labels, v in (([None], {}, 1), ([], None, 1), ([], {}, "1")))])
def test_an_answer_of_another_shape_is_refused(bad):
    import _lib_consumer_read
    good = {"cases": [], "branches": [], "window": 5, "beside": [], "synth": [], "no_data": [], "why": [],
            "partly": []}
    assert _lib_consumer_read._cases_answer_ok(good)
    assert not _lib_consumer_read._cases_answer_ok({**good, **bad})
