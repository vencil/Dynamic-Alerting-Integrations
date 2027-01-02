"""``verify_shared_rules.py --running`` (ADR-112 §5) against a real Prometheus.

An hour of data is written for it beforehand, with what both sets of rules
would have recorded from it; each fault changes what one tenant's rules did, and
must be told of that tenant alone.

The server is the one promtool comes with. ci.yml (Lint Rule Packs) unpacks it
beside promtool and sets ``RULE_RUNNING_PROMETHEUS_REQUIRE=1``; elsewhere this
module runs when ``prometheus`` is on PATH.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
import yaml

import _lib_prometheus
import _rule_running

OPS = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "ops"
SHOPS = [f"shop-{i}" for i in range(1, 7)]
STEP, STEPS = 15, 240
POD, BARE, LOOSE = "PodBusy", "AllBusy", "Lagging"
WARNING = {"severity": "warning"}


@pytest.fixture(scope="module", autouse=True)
def _binaries():
    missing = [b for b in ("prometheus", "promtool") if not shutil.which(b)]
    if missing and os.environ.get("RULE_RUNNING_PROMETHEUS_REQUIRE") == "1":
        pytest.fail(f"{', '.join(missing)} not on PATH")
    if missing:
        pytest.skip(f"{', '.join(missing)} not on PATH")


def _tool(name, *args):
    return subprocess.run([sys.executable, str(OPS / name), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def _originals(ns):
    return [
        {"alert": POD, "expr": f'max by (namespace, pod) (conn{{namespace="{ns}"}}) > 80', "for": "1m",
         "labels": WARNING},
        # its alerts do not say whose they are: every tenant's is one series
        {"alert": BARE, "expr": f'sum(conn{{namespace="{ns}"}}) > 150', "labels": WARNING},
        # it reads every tenant's series; the shared rule reads the tenant's
        {"alert": LOOSE, "expr": "max(lag) > 5", "labels": {**WARNING, "namespace": ns}},
    ]


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """onboard's output for the shops, and a conf.d that has them all."""
    where = tmp_path_factory.mktemp("made")
    (where / "rules").mkdir()
    for ns in SHOPS:
        (where / "rules" / f"{ns}.yaml").write_text(yaml.safe_dump(
            {"groups": [{"name": ns, "interval": "15s", "rules": _originals(ns)}]}), encoding="utf-8")
    proc = _tool("onboard_platform.py", "--rule-files", where / "rules", "--tenant-label", "namespace",
                 "--share-rules", "-o", where / "out")
    assert proc.returncode == 0, proc.stderr
    shutil.copytree(where / "out" / ".onboard" / "conf.d", where / "conf.d")
    for ns in SHOPS:
        _conf(where / "conf.d", ns)
    return where


def _conf(conf_d, ns, **says):
    (conf_d / f"{ns}.yaml").write_text(yaml.safe_dump({"tenants": {ns: says}}), encoding="utf-8")


class _Hour:
    """An hour of what Prometheus stored. Set what a tenant's rules did, then ``write``."""

    def __init__(self, rules):
        self.start = (int(time.time()) // STEP - STEPS) * STEP
        self.number = {(ns, a): [n] * STEPS for ns in SHOPS for a, n in ((POD, 80), (BARE, 150), (LOOSE, 5))}
        self.silent = set()                   # (tenant, alert): met, and no alert was written
        self.short = False                   # every condition lasts two evaluations
        self.original_silent = set()          # the same of the original
        self.tenant_of = {ns: ns for ns in SHOPS}   # as the shared rules had it
        self.ran = set(range(STEPS))          # when the shared rules were evaluated
        self.tenants_ran = None               # … and the tenants' group, when not the same
        self.every = 1                       # instants to an evaluation of the alerts
        self.steady = False                   # what LOOSE reads is bad all the time
        self.calm = False                     # … or never
        self.until = {}                       # {(tenant, alert): when its shared alerts stop}
        self.says = {}                        # {tenant: labels its original of POD gives}
        self.no_namespace = False             # the series LOOSE reads do not say whose they are
        self.before = {}                      # {tenant: (who had its namespace, when)}
        self.joined = {}                      # {(tenant, alert): since when the shared rule answers for it}
        self.failed = set()                   # when an evaluation of the alerts' group failed
        self.failed_group = "migrated-alerts-interval-15s"     # … or of another
        self.older = set()                    # … and when those were another version, with other labels
        self.version = {r["labels"]["alertname"]: r["labels"]["rule"] for g in rules["groups"]
                        for r in g["rules"] if r.get("record") == "migrated:rule:info"}
        self.series = []

    def _add(self, name, labels, values):
        self.series.append((name, labels, values))

    def _alerts(self, name, labels, met, waits=0):
        since, state = None, {}
        for k in range(0, STEPS, self.every):
            since = None if not met[k] else k if since is None else since
            if since is not None:
                state[k] = "firing" if (k - since) * STEP >= waits else "pending"
        for one in ("pending", "firing"):
            self._add("ALERTS", {"alertname": name, "alertstate": one, **labels},
                      [1 if state.get(k) == one else None for k in range(STEPS)])

    def write(self, where):
        everyone = range(STEPS)
        conn = {(i, p): [round(78 + 6 * math.sin(k / 9 + i + 2 * p), 2) for k in everyone]
                for i in range(len(SHOPS)) for p in range(2)}
        if self.short:
            conn = {(i, p): [90 if (k + 7 * i) % 20 < 3 else 10 for k in everyone] for i, p in conn}
        bare = [False] * STEPS
        for i, ns in enumerate(SHOPS):
            mine = {"namespace": ns, "tenant": self.tenant_of[ns], "da_migrated": "true", **WARNING}
            n = {a: self.number[ns, a] for a in (POD, BARE, LOOSE)}
            lag = [6 if self.steady or (k // 20 + i) % 4 == 0 and not self.calm else 1 for k in everyone]

            def shared(alert, met, waits=0, **labels):
                if (ns, alert) not in self.silent:
                    hit = [k in self.ran and n[alert][k] is not None and met(k) > n[alert][k]
                           and k < self.until.get((ns, alert), STEPS) for k in everyone]
                    for old in (False, True) if self.older else (False,):
                        self._alerts(alert, {**mine, **labels, **({"severity": "info"} if old else {})},
                                     [h and (k in self.older) == old for k, h in enumerate(hit)], waits)
            for p in range(2):
                pod = {"pod": f"db-{p}"}
                self._add("conn", {"namespace": ns, **pod}, conn[i, p])
                if not {(ns, POD), (ns, POD, p)} & self.original_silent:
                    self._alerts(POD, {"namespace": ns, **pod, **WARNING, **self.says.get(ns, {})}, [v > 80 for v in conn[i, p]], 60)
                if (ns, POD, p) not in self.silent:
                    shared(POD, conn[i, p].__getitem__, 60, **pod)
            both = [a + b for a, b in zip(conn[i, 0], conn[i, 1])]
            bare = [a or b > 150 for a, b in zip(bare, both)]
            shared(BARE, both.__getitem__)
            self._add("lag", {"host": ns} if self.no_namespace else {"namespace": ns}, lag)
            self._alerts(LOOSE, {"namespace": ns, **WARNING}, [True] * STEPS)
            if not self.no_namespace:
                shared(LOOSE, lag.__getitem__)
            there = self.ran if self.tenants_ran is None else self.tenants_ran
            self._add("da_tenant_namespace", {"tenant": ns, "namespace": ns}, [1] * STEPS)
            other, then = self.before.get(ns, ("", ()))
            for who, at in ((ns, set(there) - set(then)), (other, set(there) & set(then))):
                if who:
                    self._add("migrated:tenant_namespace:info", {"tenant": who, "namespace": ns},
                              [1 if k in at else None for k in everyone])
                    # which the group of the alerts reads, and says for whom it ran
                    for alert, version in self.version.items():
                        ran = self.ran & at - self.older - set(range(self.joined.get((ns, alert), 0)))
                        self._add("migrated:rule:info", {"alertname": alert, "rule": version, "tenant": who,
                                                         "namespace": ns}, [1 if k in ran else None for k in everyone])
            for alert, key in ((POD, "pod_busy"), (BARE, "all_busy"), (LOOSE, "lagging")):
                self._add(f"migrated:threshold:warning_{key}", {"tenant": ns}, n[alert])
                self._add("user_threshold", {"tenant": ns, "component": "migrated", **WARNING,
                                             "metric": f"warning_{key}"}, n[alert])
        self._alerts(BARE, WARNING, bare)
        if self.failed:
            self._add("prometheus_rule_evaluation_failures_total", {"rule_group": f"/x.yaml;{self.failed_group}"},
                      [sum(f <= k for f in self.failed) for k in everyone])
        text, last = [], None
        for name, labels, values in sorted(self.series, key=lambda s: s[0]):
            if name != last:
                text.append(f"# TYPE {name} gauge")
                last = name
            said = ",".join(f'{k}="{v}"' for k, v in labels.items())
            text += [f"{name}{{{said}}} {v} {self.start + k * STEP}" for k, v in enumerate(values) if v is not None]
        (where / "hour.txt").write_text("\n".join([*text, "# EOF", ""]), encoding="utf-8")
        subprocess.run(["promtool", "tsdb", "create-blocks-from", "openmetrics", str(where / "hour.txt"),
                        str(where / "data")], check=True, capture_output=True, timeout=60)


@contextlib.contextmanager
def _prometheus(where, rule_files, flags=()):
    """One that has the hour of *where* and has loaded *rule_files*."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        at = f"127.0.0.1:{s.getsockname()[1]}"
    (where / "prom.yaml").write_text(yaml.safe_dump(
        {"global": {"evaluation_interval": "15s"}, "rule_files": [str(f) for f in rule_files]}), encoding="utf-8")
    with (where / "log").open("wb") as log:
        proc = subprocess.Popen(
            ["prometheus", f"--config.file={where / 'prom.yaml'}", f"--storage.tsdb.path={where / 'data'}",
             f"--web.listen-address={at}", *flags], stdout=log, stderr=log)
    try:
        for _ in range(100):
            with contextlib.suppress(OSError):
                urllib.request.urlopen(f"http://{at}/-/ready", timeout=5).close()
                break
            assert proc.poll() is None, (where / "log").read_text(encoding="utf-8")
            time.sleep(0.1)
        yield f"http://{at}"
    finally:
        proc.terminate()
        proc.wait(30)


def _verify(made, url, *more, conf_d=None):
    return _tool("verify_shared_rules.py", "--rule-files", made / "rules", "--onboard-dir", made / "out",
                 "--config-dir", conf_d or made / "conf.d", "--prometheus", url, "--running", "55m", *more)


def _document(proc, rc):
    assert proc.returncode == rc, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def _said(document):
    """{(tenant, alert): what is said} of the rules that are not simply the same."""
    return {(r["namespace"], r["alert"]): (r["status"], " ".join(r["different"] + r["why"] + r["partly"]))
            for r in document["rules"] if r["status"] not in ("same", "quiet") or r["partly"]}


def _shared(made):
    return made / "out" / "phase2-rules" / "shared-rules.yaml"


def _ran(made, where, url_args=(), rules=None, conf_d=None, flags=(), **sets):
    hour = _Hour(yaml.safe_load(_shared(made).read_text(encoding="utf-8")))
    for name, value in sets.items():
        setattr(hour, name, value)
    hour.write(where)
    with _prometheus(where, rules or [made / "rules" / "*.yaml", _shared(made)], flags) as url:
        return _verify(made, url, *(url_args or ("--json",)), conf_d=conf_d)


def _ran_alone(made, where, **sets):
    """``_ran`` for an hour in which the shared rules do not run at its end:
    again when this Prometheus evaluated them itself before the answer."""
    for i in range(8):
        (where / str(i)).mkdir()
        hour = _Hour(yaml.safe_load(_shared(made).read_text(encoding="utf-8")))
        rules, conf_d = sets["rules"], sets["conf_d"]
        for name, value in sets.items():
            setattr(hour, name, value)
        hour.write(where / str(i))
        with _prometheus(where / str(i), rules) as url:
            proc = _verify(made, url, "--json", conf_d=conf_d)
            with urllib.request.urlopen(f"{url}/api/v1/rules", timeout=10) as r:
                groups = json.load(r)["data"]["groups"]
        mine = [g["lastEvaluation"] for g in groups if g["file"] == str(_shared(made))]
        assert mine
        if all(at.startswith("0001-") for at in mine):
            return proc
    raise AssertionError("it evaluated the shared rules each time")


def _numbers(**of):
    """The thresholds of an hour: (tenant, alert) → {instant: number}."""
    out = {(ns, a): [n] * STEPS for ns in SHOPS for a, n in ((POD, 80), (BARE, 150), (LOOSE, 5))}
    for (ns, alert), at in of["of"].items():
        for k, v in at.items():
            out[ns, alert][k] = v
    return out


def test_right_rules_raise_no_alarm(made, tmp_path):
    got = _document(_ran(made, tmp_path), 0)
    assert got["status"] == "ok" and got["different"] == [] and _said(got) == {}
    assert got["summary"] == {"same": 18, "quiet": 0, "not_compared": 0, "different": 0, "kept": 0}
    assert got["least_compared_seconds"] > 3000
    assert [e.split(" also")[0] for e in got["expected_differences"]] == [f"originals of {LOOSE}"]


def test_what_a_tenants_rules_did_is_told_of_that_tenant(made, tmp_path):
    early = range(60, 140)
    conf_d = shutil.copytree(made / "conf.d", tmp_path / "conf.d")
    _conf(conf_d, "shop-4", migrated_warning_pod_busy="82")
    _conf(conf_d, "shop-5", _routing_migrated="active")
    _conf(conf_d, "shop-6", migrated_warning_pod_busy="disable")
    loaded = shutil.copytree(made / "rules", tmp_path / "rules")
    (loaded / "shop-5.yaml").unlink()
    got = _document(_ran(
        made, tmp_path, conf_d=conf_d, rules=[loaded / "*.yaml", _shared(made)], silent={("shop-1", POD)},
        number=_numbers(of={
            ("shop-2", POD): dict.fromkeys(early, None),                        # it had none for a time
            ("shop-3", BARE): dict.fromkeys(early, 200),                        # tuned, and set back
            ("shop-4", POD): dict.fromkeys(range(120, STEPS), 82),              # tuned, and is so now
            ("shop-5", POD): dict.fromkeys(early, None),                        # it is switched
            ("shop-6", POD): dict.fromkeys(range(STEPS), None)})), 1)           # switched off in conf.d
    said = _said(got)
    status, text = said.pop(("shop-1", POD))
    assert status == "different" and "alert was not pending or firing from" in text and 'pod="db-' in text
    status, text = said.pop(("shop-2", POD))
    assert status == "different" and "the original's condition was met and the shared rule's was not" in text
    status, text = said.pop(("shop-4", POD))
    assert status == "same" and text == "its threshold was not 80 for about 30m: that time is not compared"
    status, text = said.pop(("shop-3", BARE))
    assert status == "same" and "was not 150 for about 20m" in text
    assert said.pop(("shop-6", POD)) == ("not_compared", "conf.d switches it off for this tenant")
    assert {k: v[0] for k, v in said.items()} == {("shop-5", a): "not_compared" for a in (POD, BARE, LOOSE)}


@pytest.mark.parametrize("fault", ["late", "gap", "stopped", "tenants"])
def test_only_the_time_the_shared_rules_ran_is_compared(made, tmp_path, fault):
    ran = {"late": set(range(160, STEPS)), "gap": set(range(STEPS)) - set(range(100, 140)),
           "stopped": set(), "tenants": set(range(STEPS))}[fault]
    got = _document(_ran(made, tmp_path, ran=ran, tenants_ran={"tenants": set(), "late": None}.get(fault, set(range(STEPS)))),
                    1 if fault in ("stopped", "tenants") else 0)
    risks = [r for r in got["risks"] if "was not evaluated for about" in r]
    if fault in ("stopped", "tenants"):
        assert got["summary"]["different"] == 18
        text = _said(got)["shop-1", POD][1]
        assert ("migrated:rule:info" if fault == "stopped" else "migrated:tenant_namespace:info") in text
    elif fault == "late":
        assert 900 < got["least_compared_seconds"] < 1500 and risks == []
    else:
        assert len(risks) == 3 and "10m" in risks[0]


def test_what_is_loaded_is_told(made, tmp_path):
    """Nothing of it shows in an hour without an alert."""
    rules = shutil.copytree(made / "rules", tmp_path / "rules")
    (rules / "shop-1.yaml").unlink()
    other = (rules / "shop-2.yaml").read_text(encoding="utf-8")
    (rules / "shop-2.yaml").write_text(other.replace("for: 1m", "for: 2m"), encoding="utf-8")
    shared = yaml.safe_load(_shared(made).read_text(encoding="utf-8"))
    for g in shared["groups"]:
        g["rules"] = [r for r in g["rules"] if r.get("alert") != BARE]
        for r in g["rules"]:
            if r.get("alert") == LOOSE:
                r["expr"] = r["expr"].replace('namespace!=""', 'namespace=~"shop-.*"')
    (tmp_path / "shared.yaml").write_text(yaml.safe_dump(shared), encoding="utf-8")
    proc = _ran(made, tmp_path, rules=[rules / "*.yaml", tmp_path / "shared.yaml"])
    said = _said(_document(proc, 1))
    assert said["shop-1", POD] == ("different", "the original is not loaded")
    assert said["shop-2", POD] == ("different", "the original is loaded, with another for")
    assert ("shop-3", POD) not in said
    assert {said[ns, BARE] for ns in SHOPS} == {("different", "the shared rule is not loaded")}
    assert all("the shared rule is loaded, with another expression: " in said[ns, LOOSE][1] for ns in SHOPS)


def test_a_threshold_that_is_not_there_is_told(made, tmp_path):
    """To the shared rule it is an alert switched off, which looks like a quiet week."""
    gone = {k: None for k in range(200, STEPS)}
    proc = _ran(made, tmp_path, ("--json",), number=_numbers(of={("shop-3", POD): gone}))
    said = _said(_document(proc, 1))
    assert list(said) == [("shop-3", POD)] and "counts as switched off" in said["shop-3", POD][1]


def test_a_recording_rule_of_another_version_is_told(made, tmp_path):
    """The tenants' list of another version routes an alert to someone else,
    and the alerting rules, which are the same, do not show it."""
    text = _shared(made).read_text(encoding="utf-8")
    for a, b in (("tenant: shop-1\n", "tenant: x\n"), ("tenant: shop-2\n", "tenant: shop-1\n"),
                 ("tenant: x\n", "tenant: shop-2\n")):
        text = text.replace(a, b)
    (tmp_path / "shared.yaml").write_text(text.replace("info + 5)", "info + 50)"), encoding="utf-8")
    tenants = {ns: ns for ns in SHOPS} | {"shop-1": "shop-2", "shop-2": "shop-1"}
    got = _document(_ran(made, tmp_path, rules=[made / "rules" / "*.yaml", tmp_path / "shared.yaml"],
                         tenant_of=tenants), 1)
    assert [d.split(" of")[0] for d in got["different"]] == [
        "migrated:tenant_namespace:info: 2", "migrated:threshold:warning_lagging: 1"]


def test_short_alerts_that_never_came_are_told(made, tmp_path):
    """Each too short to tell a silent rule from one evaluated at another moment."""
    got = _document(_ran(made, tmp_path, silent={("shop-3", BARE)}, short=True), 1)
    said = _said(got)
    assert list(said) == [("shop-3", BARE)] and "only the original alerted, 11 of 11" in said["shop-3", BARE][1]


def test_an_alert_neither_side_raised_is_no_difference(made, tmp_path):
    """A restart holds back both. It is told of: to look for the alerts under
    the wrong labels would look the same."""
    both = {("shop-1", POD, 0)}
    got = _document(_ran(made, tmp_path, silent=both, original_silent=both), 0)
    assert _said(got) == {}
    assert [r for r in got["risks"] if f"{POD} [shop-1]: both conditions were met from" in r]


@pytest.mark.parametrize("seen", [False, True])
def test_what_was_loaded_just_now_has_run(made, tmp_path, seen):
    """Between two of the instants a long --running looks at, or at one of
    them, which are multiples of what it is told apart by."""
    at = time.time()
    # The length whose one instant was two minutes ago, or was before the rules ran.
    step = next(s for s in range(1200, 2400) if (110 < at % s < 130 if seen else 300 < at % s < s - 60))
    got = _document(_ran(made, tmp_path, ("--json", "--running", f"{2000 * step}s"),
                         ran=set(range(STEPS - 12, STEPS))), 0)
    assert got["summary"]["different"] == 0 and got["least_compared_seconds"] < 400


def test_what_was_loaded_just_now_with_another_threshold_is_not_compared(made, tmp_path):
    """How long it was another is read as finely as how long the rule ran."""
    at = time.time()
    step = next(s for s in range(1200, 2400) if 300 < at % s < s - 60)
    got = _document(_ran(made, tmp_path, ("--json", "--running", f"{2000 * step}s"), ran=set(range(STEPS - 12, STEPS)),
                         number=_numbers(of={("shop-3", BARE): dict.fromkeys(range(STEPS - 2), 200)})), 0)
    assert "its threshold was not" in _said(got)["shop-3", BARE][1]


def test_an_alert_that_only_keep_firing_for_holds_is_not_quiet(made, tmp_path):
    """It started before the shared rules ran: they have nothing to alert on."""
    where = _made_of(made, tmp_path, f"alert: {LOOSE}", f"alert: {LOOSE}\n    keep_firing_for: 2h")
    got = _document(_ran(where, tmp_path / "hour", calm=True), 0)
    for ns in SHOPS:
        status, text = _said(got)[ns, LOOSE]
        assert status == "not_compared" and "keep_firing_for" in text


@pytest.mark.parametrize("says, whole", [
    ({"warnings": ["remote_read: connection refused"]}, False), ({"isPartial": True}, False),
    ({"warnings": ["PromQL warning: encountered a mix of histograms and floats"]}, True)])
def test_an_answer_that_lacks_series_is_not_no_alerts(monkeypatch, says, whole):
    """What PromQL notes about an expression takes nothing from its answer."""
    def answer(url, **_):
        rows = [{"metric": {}, "value": [1000, "1000"]}] if "/query?" in url else []
        return {"status": "success", "data": {"resultType": "vector" if rows else "matrix", "result": rows},
                **({} if rows else says)}, None
    monkeypatch.setattr(_lib_prometheus, "http_get_json", answer)
    prom = _rule_running._Prometheus("http://x")
    with contextlib.nullcontext() if whole else pytest.raises(_lib_prometheus.QueryError, match="may lack series"):
        assert prom.over("ALERTS", _rule_running._Span(0, 15, 3)) == []


def test_a_threshold_adjusted_before_this_version_ran_is_not_taken_off(made, tmp_path):
    """Half an hour tuned, then a new version for twenty minutes: those twenty are compared."""
    got = _document(_ran(made, tmp_path, silent={("shop-3", BARE)}, ran=set(range(160, STEPS)),
                         tenants_ran=set(range(STEPS)),
                         number=_numbers(of={("shop-3", BARE): dict.fromkeys(range(130), 200)})), 1)
    status, text = _said(got)["shop-3", BARE]
    assert status == "different" and "its threshold was not" not in text


def test_what_was_put_right_before_the_period_is_not_told(made, tmp_path):
    """A shorter --running is how to look at the time since a fix."""
    gone = {("shop-3", POD): dict.fromkeys(range(STEPS - 40), None)}   # its threshold came ten minutes ago
    got = _document(_ran(made, tmp_path, ("--json", "--running", "10m"), number=_numbers(of=gone)), 0)
    assert _said(got) == {} and got["summary"]["same"] > 0


def test_a_period_too_short_for_the_group_is_not_called_quiet(made, tmp_path):
    where = _made_of(made, tmp_path, "interval: 15s", "interval: 10m")
    got = _document(_ran(where, tmp_path / "hour", ("--json", "--running", "20m"), ran=set(range(0, STEPS, 40)),
                         every=40, tenants_ran=set(range(STEPS))), 0)
    assert got["summary"]["not_compared"] == 18
    assert "every 10m" in _said(got)["shop-1", POD][1]


def test_a_native_histogram_is_an_answer(monkeypatch):
    """An alert may say nothing of its value, and a histogram is one."""
    prom = object.__new__(_rule_running._Prometheus)
    prom.url = "http://x"
    monkeypatch.setattr(_rule_running, "prometheus_range", lambda *a, **k: [
        {"metric": {"a": "b"}, "histograms": [[100, {"count": "1", "sum": "1"}], [110, {"count": "1", "sum": "1"}]]}])
    [(labels, values)] = prom.over("h", _rule_running._Span(100, 10, 3))
    assert labels == {"a": "b"} and set(values) == {0, 1}


def test_a_switched_tenant_whose_originals_still_run_is_compared(made, tmp_path):
    """conf.d says what was asked for, not that its originals may go: the
    routes may not be applied, or it was switched with rules moved before."""
    conf_d = shutil.copytree(made / "conf.d", tmp_path / "conf.d")
    for ns in ("shop-4", "shop-5"):
        _conf(conf_d, ns, _routing_migrated="active")
    got = _document(_ran(made, tmp_path, conf_d=conf_d, silent={("shop-5", POD)}), 1)
    assert list(_said(got)) == [("shop-5", POD)] and got["summary"]["same"] == 17
    assert [r for r in got["risks"] if "shop-4, shop-5" in r and "both notify" in r]


def test_the_time_a_namespace_was_another_tenants_is_not_compared(made, tmp_path):
    then = range(160)
    got = _document(_ran(made, tmp_path, before={"shop-3": ("shop-9", then)},
                         number=_numbers(of={("shop-3", POD): dict.fromkeys(then, None)})), 0)
    # Whose series an original of all of them read then cannot be known.
    assert {key[1] for key in _said(got)} == {LOOSE} and not any(r["why"] for r in got["rules"])
    for r in got["rules"]:
        assert (900 < r["compared_seconds"] < 1500) if r["namespace"] == "shop-3" else r["compared_seconds"] > 3000


def test_an_evaluation_that_failed_and_works_again_is_told(made, tmp_path):
    got = _document(_ran(made, tmp_path, failed={100}), 1)
    assert [d.split(":")[0] for d in got["different"]] == ["group migrated-alerts-interval-15s"]
    assert _said(got) == {}


def test_an_evaluation_that_failed_before_these_rules_ran_is_not_theirs(made, tmp_path):
    got = _document(_ran(made, tmp_path, failed={20, 40}, ran=set(range(160, STEPS))), 0)
    assert got["different"] == []


def test_those_that_failed_right_after_they_were_loaded_are_told(made, tmp_path):
    """When that was is known to a 2000th of the time asked for: five minutes."""
    got = _document(_ran(made, tmp_path, ["--json", "--running", "7d"], failed=set(range(161, 166)),
                         ran=set(range(160, STEPS))), 1)
    assert "evaluation(s) failed" in " ".join(got["different"])


@pytest.mark.parametrize("switched", [True, False])
def test_a_shared_rule_that_stopped_is_told(made, tmp_path, switched):
    conf_d = shutil.copytree(made / "conf.d", tmp_path / "conf.d")
    loaded = shutil.copytree(made / "rules", tmp_path / "rules")
    for ns in SHOPS if switched else ():
        _conf(conf_d, ns, _routing_migrated="active")
        (loaded / f"{ns}.yaml").unlink()
    got = _document(_ran_alone(made, tmp_path, conf_d=conf_d, rules=[loaded / "*.yaml", _shared(made)],
                               ran=set(range(120)), tenants_ran=set(range(STEPS))), 1)
    assert len(got["rules"]) == 18 and all("does not now" in " ".join(r["different"]) for r in got["rules"])


def test_a_shared_rule_that_runs_for_another_tenant_now_is_told(made, tmp_path):
    """Its namespace is recorded as another's since half an hour."""
    conf_d = shutil.copytree(made / "conf.d", tmp_path / "conf.d")
    got = _document(_ran_alone(made, tmp_path, conf_d=conf_d, rules=[made / "rules" / "*.yaml", _shared(made)],
                               before={"shop-1": ("other", set(range(120, STEPS)))}), 1)
    assert {r["namespace"] for r in got["rules"] if "does not now" in " ".join(r["different"])} == {"shop-1"}


def test_what_migrate_rule_wrote_is_not_onboards(made, tmp_path):
    """It records under `migrated:<tenant>:`, and has a group of its own."""
    (tmp_path / "moved.yaml").write_text(yaml.safe_dump({"groups": [{"name": "migrated-expiry", "rules": [
        {"record": "migrated:db_z:conn_total", "expr": "vector(1)", "labels": {"tenant": "db-z"}}]}]}), encoding="utf-8")
    got = _document(_ran(made, tmp_path, rules=[made / "rules" / "*.yaml", _shared(made), tmp_path / "moved.yaml"],
                         failed={100}, failed_group="migrated-expiry"), 0)
    assert got["different"] == []


@pytest.mark.parametrize("who", [SHOPS, SHOPS[2:3]])
def test_a_shared_rule_that_never_ran_for_a_switched_tenant_is_told(made, tmp_path, who):
    """Its originals are gone: nothing alerts."""
    conf_d = shutil.copytree(made / "conf.d", tmp_path / "conf.d")
    loaded = shutil.copytree(made / "rules", tmp_path / "rules")
    for ns in who:
        _conf(conf_d, ns, _routing_migrated="active")
        (loaded / f"{ns}.yaml").unlink()
    sets = {"ran": set(), "tenants_ran": set(range(STEPS))} if who == SHOPS else {
        "joined": {(ns, a): STEPS for ns in who for a in (POD, BARE, LOOSE)}}
    got = _document(_ran_alone(made, tmp_path, conf_d=conf_d, rules=[loaded / "*.yaml", _shared(made)], **sets), 1)
    assert {(r["namespace"], r["alert"]) for r in got["rules"] if r["different"]} == {
        (ns, a) for ns in who for a in (POD, BARE, LOOSE)}


@pytest.mark.parametrize("most", [5000, 7000, 9000])
def test_a_query_with_more_samples_than_prometheus_holds_is_asked_in_parts(made, tmp_path, most):
    got = _document(_ran(made, tmp_path, flags=[f"--query.max-samples={most}"]), 0)
    assert got["summary"]["same"] == 18


def test_a_query_that_cannot_be_made_smaller_ends_as_one_without_an_answer(made, tmp_path):
    proc = _ran(made, tmp_path, flags=["--query.max-samples=300"])
    assert proc.returncode == 2 and "too many samples" in proc.stderr, proc.stderr


def test_a_tenant_tuned_all_the_time_leaves_open_whose_alert_it_was(made, tmp_path, monkeypatch):
    """Its series still fires every original that reads them all, and those
    alerts do not say whose it is."""
    class High(_Hour):
        def _add(self, name, labels, values):
            if name == "lag" and labels["namespace"] == "shop-6":
                values = [8] * STEPS     # above the originals' 5, below its own 10
            super()._add(name, labels, values)
    monkeypatch.setattr(sys.modules[__name__], "_Hour", High)
    conf_d = shutil.copytree(made / "conf.d", tmp_path / "conf.d")
    _conf(conf_d, "shop-6", migrated_warning_lagging="10")
    got = _document(_ran(made, tmp_path, conf_d=conf_d, calm=True, number=_numbers(
        of={("shop-6", LOOSE): dict.fromkeys(range(STEPS), 10)})), 0)
    status = {r["namespace"]: r["status"] for r in got["rules"] if r["alert"] == LOOSE}
    assert status == dict.fromkeys(SHOPS, "not_compared")     # "quiet" would say that nothing alerted
    assert all("had another threshold" in _said(got)[ns, LOOSE][1] for ns in SHOPS if ns != "shop-6")
    assert not [x for x in got["expected_differences"] if LOOSE in x]


def test_time_the_rule_and_the_tenants_list_did_not_share_is_no_time_it_ran(made, tmp_path):
    """Each was there for a good while, and never both: it answered for no one."""
    got = _document(_ran(made, tmp_path, ran=set(range(30, 110)), tenants_ran=set(range(130, 210))), 1)
    assert got["summary"]["different"] == 18 and got["least_compared_seconds"] is None
    assert "records no migrated:rule:info" in _said(got)["shop-1", POD][1]


def test_a_tenant_that_joins_an_alert_does_not_restart_the_others(made, tmp_path):
    """Its own time starts when it joined; before that it is not compared."""
    got = _document(_ran(made, tmp_path, joined={("shop-3", POD): 160, ("shop-4", POD): STEPS},
                         silent={("shop-4", POD)}), 0)
    assert _said(got) == {("shop-4", POD): (
        "not_compared", "the shared rule runs for other namespaces, and has not run for this one yet")}
    for r in got["rules"]:
        if (r["namespace"], r["alert"]) == ("shop-3", POD):
            assert 900 < r["compared_seconds"] < 1500
        elif (r["namespace"], r["alert"]) != ("shop-4", POD):
            assert r["compared_seconds"] > 3000
    assert not [x for x in got["risks"] if "was not evaluated" in x]


def test_results_written_back_in_time_are_waited_for(made, tmp_path):
    """A group with a query_offset stores them that long ago."""
    where = _made_of(made, tmp_path, "interval: 15s", "interval: 15s\n  query_offset: 10m")
    loaded = []     # without it: what this Prometheus evaluates itself cannot be written where the hour already is
    for path in [*sorted((where / "rules").glob("*.yaml")), _shared(where)]:
        text = path.read_text(encoding="utf-8")
        assert "query_offset: 10m" in text
        loaded.append(tmp_path / path.name)
        loaded[-1].write_text(text.replace("query_offset: 10m", ""), encoding="utf-8")
    got = _document(_ran(where, tmp_path / "hour", ("--json", "--running", "5m"), loaded, ran=set(range(STEPS - 40))), 0)
    assert got["summary"]["not_compared"] == 18 and "10m back" in _said(got)["shop-1", POD][1]
    got = _document(_ran(where, tmp_path / "hour", ("--json", "--running", "1h"), loaded, ran=set(range(STEPS - 40))), 0)
    assert got["summary"]["same"] == 18 and not [r for r in got["risks"] if "was not evaluated" in r]


def test_a_threshold_missing_since_the_last_version_is_told(made, tmp_path):
    """That it was there while an older version ran does not make up for it."""
    gone = {k: None for k in range(120, STEPS) if 5 <= k % 20 < 19}
    got = _document(_ran(made, tmp_path, short=True, older=set(range(120)), number=_numbers(of={("shop-1", POD): gone})), 0)
    assert "had no threshold" in _said(got)["shop-1", POD][1]


def test_a_slow_group_does_not_hide_that_another_stopped(made, tmp_path):
    """How long a rule ran is read at its own group's interval."""
    where = shutil.copytree(made, tmp_path / "made")
    for ns in SHOPS:
        path = where / "rules" / f"{ns}.yaml"
        group = yaml.safe_load(path.read_text(encoding="utf-8"))["groups"][0]
        slow = {"name": f"{ns}-slow", "interval": "10m", "rules": [r for r in group["rules"] if r["alert"] == LOOSE]}
        group["rules"] = [r for r in group["rules"] if r["alert"] != LOOSE]
        path.write_text(yaml.safe_dump({"groups": [group, slow]}), encoding="utf-8")
    _share_again(where)
    (tmp_path / "hour").mkdir()
    got = _document(_ran(where, tmp_path / "hour", ran=set(range(STEPS)) - set(range(100, 140)),
                         tenants_ran=set(range(STEPS))), 0)
    assert [r for r in got["risks"] if r.startswith(f"{POD}: the shared rule was not evaluated for about 10m")]


@pytest.mark.parametrize("seconds, says", [(60, "60s"), (150, "3m"), (380, "7m"), (600, "10m"), (15000, "5h")])
def test_the_period_to_ask_for_is_never_too_short(seconds, says):
    assert _rule_running._about(seconds, math.ceil) == says


def _share_again(where):
    shutil.rmtree(where / "out")
    assert _tool("onboard_platform.py", "--rule-files", where / "rules", "--tenant-label", "namespace",
                 "--share-rules", "-o", where / "out").returncode == 0


def _made_of(made, tmp_path, old, new, shops=SHOPS):
    """*made* again, with *new* for *old* in the original rules of *shops*."""
    where = shutil.copytree(made, tmp_path / "made")
    for ns in shops:
        path = where / "rules" / f"{ns}.yaml"
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8")
    _share_again(where)
    (tmp_path / "hour").mkdir()
    return where


def test_a_group_evaluated_every_ten_minutes_is_compared(made, tmp_path):
    """Longer than what an instant query looks back."""
    where = _made_of(made, tmp_path, "interval: 15s", "interval: 10m")
    got = _document(_ran(where, tmp_path / "hour", ran=set(range(0, STEPS, 40)), every=40,
                         tenants_ran=set(range(STEPS))), 0)   # its group has no interval of its own
    assert got["least_compared_seconds"] > 2400 and got["summary"]["same"] == 18


def test_a_silent_rule_of_a_slow_group_is_told(made, tmp_path):
    """Its alerts are written every ten minutes, and a plain selector finds
    them for five."""
    where = _made_of(made, tmp_path, "interval: 15s", "interval: 10m")
    got = _document(_ran(where, tmp_path / "hour", ran=set(range(0, STEPS, 40)), every=40, steady=True,
                         tenants_ran=set(range(STEPS)), silent={("shop-2", LOOSE)}), 0)   # an hour is few of them
    assert [r.split(",")[0] for r in got["risks"] if LOOSE in r] == [
        f"{LOOSE} [shop-2]: both conditions were met and only the original alerted"]


def test_two_rules_that_differ_in_their_interval_are_told_apart(made, tmp_path, monkeypatch):
    """They are one version: what the one ran says nothing of the other."""
    where = shutil.copytree(made, tmp_path / "made")
    path = where / "rules" / "shop-6.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("interval: 15s", "interval: 30s"), encoding="utf-8")
    _share_again(where)

    class Stopped(_Hour):
        def _add(self, name, labels, values):
            if name == "migrated:rule:info" and labels["namespace"] == "shop-6":
                values = [None] * len(values)
            super()._add(name, labels, values)
    monkeypatch.setattr(sys.modules[__name__], "_Hour", Stopped)
    got = _document(_ran(where, tmp_path), 1)
    assert {r["namespace"] for r in got["rules"] if r["different"]} == {"shop-6"}
    assert not [r for r in got["rules"] if r["why"]]


def test_an_alert_on_no_tenants_series_is_told_of_when_a_tenant_joined(made, tmp_path, monkeypatch):
    """It may be that one's: it is not known, and not passed over."""
    class Later(_Hour):
        def _add(self, name, labels, values):
            if name == "lag":
                values = [v if k < 200 else 1 for k, v in enumerate(values)]
            super()._add(name, labels, values)
    monkeypatch.setattr(sys.modules[__name__], "_Hour", Later)
    got = _document(_ran(made, tmp_path, no_namespace=True, joined={("shop-3", LOOSE): 210}), 0)
    said = [r for r in got["rules"] if r["alert"] == LOOSE and r["namespace"] != "shop-3"]
    assert said and all("whose series" in " ".join(r["why"] + r["partly"]) for r in said)


def test_alerts_of_the_version_before_are_not_compared(made, tmp_path):
    """They have its labels, not those of the file."""
    got = _document(_ran(made, tmp_path, older=set(range(120))), 0)
    assert _said(got) == {} and 1500 < got["least_compared_seconds"] < 2100


def test_a_kept_rule_of_the_same_name_is_not_the_original(made, tmp_path):
    where = shutil.copytree(made, tmp_path / "made")
    (where / "rules" / "all.yaml").write_text(yaml.safe_dump({"groups": [{"name": "all", "rules": [
        {"alert": BARE, "expr": "sum(conn) > 9999", "labels": WARNING}]}]}), encoding="utf-8")
    _share_again(where)
    loaded = shutil.copytree(where / "rules", tmp_path / "loaded")
    (loaded / "shop-3.yaml").unlink()
    got = _document(_ran(where, tmp_path, rules=[loaded / "*.yaml", _shared(where)]), 1)
    assert _said(got) == {("shop-3", a): ("different", "the original is not loaded") for a in (POD, BARE, LOOSE)}


def test_an_original_that_names_its_tenant_itself(made, tmp_path):
    where = _made_of(made, tmp_path, "", "")
    for ns in SHOPS:
        path = where / "rules" / f"{ns}.yaml"
        rules = yaml.safe_load(path.read_text(encoding="utf-8"))
        rules["groups"][0]["rules"][0]["labels"] = {**WARNING, "tenant": ns}
        path.write_text(yaml.safe_dump(rules), encoding="utf-8")
    _share_again(where)
    got = _document(_ran(where, tmp_path / "hour", says={ns: {"tenant": ns} for ns in SHOPS},
                         silent={("shop-2", POD)}), 1)
    said = _said(got)
    assert list(said) == [("shop-2", POD)] and "alert was not pending or firing" in said["shop-2", POD][1]


def test_an_alert_on_series_of_no_tenant_is_not_put_down_to_another(made, tmp_path):
    """No shared rule can alert on what has no namespace."""
    said = _said(_document(_ran(made, tmp_path, no_namespace=True), 0))
    assert set(said) == {(ns, LOOSE) for ns in SHOPS}
    assert all(s == "not_compared" and "the shared rule did for no tenant" in text for s, text in said.values())


def test_short_alerts_lost_after_one_that_came_are_told(made, tmp_path):
    """One that came says nothing of those after it."""
    hour = {"short": True, "until": {("shop-3", BARE): 30}}
    said = _said(_document(_ran(made, tmp_path, **hour), 1))
    assert list(said) == [("shop-3", BARE)] and "only the original alerted, 9 of 11" in said["shop-3", BARE][1]


def test_what_onboard_wrote_before_and_is_still_loaded_is_told(made, tmp_path):
    old = {"groups": [{"name": "old", "rules": [
        {"record": "migrated:tenant_namespace:info", "expr": "vector(1)",
         "labels": {"tenant": "shop-9", "namespace": "shop-1"}}]}]}
    (tmp_path / "old.yaml").write_text(yaml.safe_dump(old), encoding="utf-8")
    got = _document(_ran(made, tmp_path, rules=[made / "rules" / "*.yaml", _shared(made), tmp_path / "old.yaml"]), 1)
    assert any("1 of these recording rules loaded that the file does not have" in d for d in got["different"])


def test_a_time_without_the_tenants_list_is_told(made, tmp_path):
    got = _document(_ran(made, tmp_path, tenants_ran=set(range(STEPS)) - set(range(100, 160))), 0)
    assert any("was not recorded for about 1" in r and "6 namespace(s)" in r for r in got["risks"])


def test_a_tuned_threshold_is_seen_however_the_number_is_written(made, tmp_path):
    where = _made_of(made, tmp_path, "> 80", "> 0x50")
    tuned = {("shop-1", POD): dict.fromkeys(range(60, 140), 82)}
    said = _said(_document(_ran(where, tmp_path / "hour", number=_numbers(of=tuned)), 0))
    assert said == {("shop-1", POD): ("same", "its threshold was not 80 for about 20m: that time is not compared")}


def test_an_empty_label_is_none(made, tmp_path):
    """Prometheus stores no such label."""
    where = _made_of(made, tmp_path, "severity: warning", "severity: warning\n      team: ''")
    assert _said(_document(_ran(where, tmp_path / "hour"), 0)) == {}


def test_a_threshold_that_was_missing_is_no_tuned_one(made, tmp_path):
    """Whichever number the tenant has: shop-2's is not the usual one."""
    where = _made_of(made, tmp_path, "> 80", "> 79", ["shop-2"])
    _conf(where / "conf.d", "shop-2", migrated_warning_pod_busy="79")
    numbers = {("shop-2", POD): {k: 79 if k > 120 else None for k in range(STEPS)}}
    said = _said(_document(_ran(where, tmp_path / "hour", number=_numbers(of=numbers)), 1))
    assert list(said) == [("shop-2", POD)] and "the shared rule's was not at" in said["shop-2", POD][1]


def test_only_what_an_instant_has_is_asked_for():
    """A stretch of alerts is few queries, and only of the tenants in it."""
    spans = _rule_running._spans([(1000.0, 2000.0), (2100.0, 2200.0), (90000.0, 90010.0)], 30.0, 0.0, 1e6)
    assert [(s.start, s.at(s.n - 1) >= end) for s, end in zip(spans, (2200.0, 90010.0))] == [
        (940.0, True), (89940.0, True)]


def test_the_command_says_what_it_cannot_do(made, tmp_path):
    nowhere = _verify(made, "http://127.0.0.1:1")
    assert nowhere.returncode == 2 and nowhere.stdout == "" and "did not answer" in nowhere.stderr
    login = _verify(made, "http://someone:s3cret@127.0.0.1:1")  # trufflehog:ignore
    assert login.returncode == 2 and "user name or password" in login.stderr and "s3cret" not in login.stderr
    for more in (("--series", tmp_path / "s.json"), ("--running", "soon"), ("--running", "5s")):
        args = [a for a in ("--rule-files", made / "rules", "--onboard-dir", made / "out", "--running", "1h")]
        proc = _tool("verify_shared_rules.py", *args, *more)
        assert proc.returncode == 2 and proc.stdout == "" and more[0] in proc.stderr
