"""scripts/ops/bench_rule_scale.py: the published tables are the recorded run,
and the synthetic fleet really gives the rules something to compute.

The measurement itself starts a Prometheus and takes minutes, so it is not run
here; what is checked is everything around it.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "bench_rule_scale", REPO / "scripts" / "ops" / "bench_rule_scale.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


@pytest.fixture(scope="module")
def result() -> dict:
    return json.loads(bench.RESULT.read_text(encoding="utf-8"))


def test_the_documents_show_the_recorded_run(result):
    stale = [p.name for p, old, new in bench.rendered(result) if old != new]
    assert stale == [], "run: python3 scripts/ops/bench_rule_scale.py render"


def test_the_record_holds_every_scenario(result):
    assert list(result["scenarios"]) == [name for name, *_ in bench.SCENARIOS]


def test_the_supported_size_was_measured_at_the_deployed_interval(result, da_read_env):
    """The support claim and the interval live elsewhere; when either moves,
    the recorded run no longer speaks for it."""
    measured = {(r["tenants"], r["outage"]) for r in result["scenarios"].values()}
    assert {(bench.SUPPORTED_TENANTS, False), (bench.SUPPORTED_TENANTS, True)} <= measured
    assert result["interval_s"] == bench.deployed_interval()
    for path in bench.DOCS.values():  # the short answers name the size in prose
        assert f"{bench.SUPPORTED_TENANTS:,}" in path.read_text(encoding="utf-8").split("\n---\n")[1]


def test_what_the_documents_say_about_the_tables_holds(result):
    """The prose beside the tables: the rule count does not follow the tenants,
    the time does, and one shared set beats a copy per tenant."""
    rows = result["scenarios"]
    fleet = [rows[n] for n, layout, _t, outage in bench.SCENARIOS
             if layout == "all" and not outage]
    assert len({r["rules"] for r in fleet}) == 1
    assert [r["eval_ms"] for r in fleet] == sorted(r["eval_ms"] for r in fleet)
    assert all(r["slowest_group_ms"] < result["interval_s"] * 1e3 for r in rows.values())
    shared, copied = rows["shared-100"], rows["copied-100"]
    assert copied["rules"] == shared["rules"] * shared["tenants"]
    assert copied["eval_ms"] > 2 * shared["eval_ms"]
    assert copied["prometheus_rss_mib"] > shared["prometheus_rss_mib"]


def test_a_document_without_the_block_is_refused(tmp_path, monkeypatch, result):
    doc = tmp_path / "benchmarks.md"
    doc.write_text("no block\n", encoding="utf-8")
    monkeypatch.setattr(bench, "DOCS", {"zh": doc})
    with pytest.raises(bench.BenchError, match="has no"):
        bench.rendered(result)


def test_the_value_page_refuses_to_claim_a_group_that_overran(result):
    """for-decision-makers says no evaluation was missed; a run whose typical
    round outlasts the interval must stop the render, not publish the sentence."""
    slow = json.loads(json.dumps(result))
    slow["scenarios"]["all-2"]["slowest_group_ms"] = slow["interval_s"] * 1e3
    with pytest.raises(bench.BenchError, match="all-2"):
        bench.value_table(slow, "zh")


def test_every_tenant_gets_the_same_series_on_both_pages():
    metrics = {"mysql_up": {}, "kube_pod_status_phase": {"phase": {"Running", "Failed"}}}
    db, k8s, n = bench.exposition(metrics, ["t-0", "t-1"], outage=False)
    assert db.decode().splitlines()[0] == 'mysql_up{tenant="t-0",instance="t-0-0:9104"} 1'
    assert len(db.splitlines()) == 2 * bench.DB_INSTANCES
    assert len(k8s.splitlines()) == 2 * bench.PODS * 2
    assert n == len(db.splitlines()) + len(k8s.splitlines())


def test_an_outage_takes_the_databases_down():
    db, _k8s, _n = bench.exposition({"mysql_up": {}}, ["t-0"], outage=True)
    assert {line.split()[-1] for line in db.decode().splitlines()} == {"0"}


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not on PATH")
def test_an_outage_fires_every_cluster_down(tmp_path, da_read_env):
    """The shipped rules, on the series an outage run is scraped for. A Redis
    that also sent redis_sentinel_* read as a Sentinel, so RedisClusterDown
    never fired and the run was short one alert per tenant."""
    packs, tenants = bench.load_packs(), ["t-0", "t-1"]
    db, _k8s, _n = bench.exposition(bench.input_metrics(packs), tenants, outage=True)
    series = [line.rsplit(" ", 1) for line in db.decode().splitlines()]
    rules = {r["alert"]: r for r in bench.rules_of(packs, bench.DB_PACKS) if "alert" in r}
    (tmp_path / "rules.yaml").write_text(json.dumps({"groups": [{"name": "g", "rules": [
        {"alert": a, "expr": rules[a]["expr"]} for a in bench.OUTAGE_ALERTS]}]}), encoding="utf-8")
    (tmp_path / "test.yaml").write_text(json.dumps({"rule_files": ["rules.yaml"], "tests": [{
        "interval": "15s",
        "input_series": [{"series": name.replace("{", '{job="tenant-exporters",'), "values": value}
                         for name, value in series],
        "promql_expr_test": [{
            "expr": f'count by(tenant) (ALERTS{{alertname="{a}"}})', "eval_time": "0m",
            "exp_samples": [{"labels": f'{{tenant="{t}"}}', "value": 1} for t in tenants]}
            for a in bench.OUTAGE_ALERTS]}]}), encoding="utf-8")
    ran = subprocess.run(["promtool", "test", "rules", str(tmp_path / "test.yaml")],
                         capture_output=True, encoding="utf-8", timeout=120)
    assert ran.returncode == 0, ran.stdout + ran.stderr


TWO = ["t-0", "t-1"]
ALL_FIRE = {a: 2 for a in bench.OUTAGE_ALERTS}
ALL_TOLD = {(t, a) for t in TWO for a in bench.OUTAGE_ALERTS}


def test_an_outage_that_reached_every_tenant_is_recorded():
    assert bench.outage_problem(ALL_FIRE, ALL_TOLD, TWO) is None


@pytest.mark.parametrize("alert", bench.OUTAGE_ALERTS)
def test_an_outage_short_of_an_alert_or_a_notification_is_refused(alert):
    for firing in ({**ALL_FIRE, alert: 1}, {a: 2 for a in ALL_FIRE if a != alert}):
        assert f"{alert} fires for" in bench.outage_problem(firing, ALL_TOLD, TWO)
    assert f"{alert}: 1 of 2" in bench.outage_problem(ALL_FIRE, ALL_TOLD - {("t-1", alert)}, TWO)


def test_the_first_sample_waits_for_the_longest_window(da_read_env):
    """Of the windows the rules read this fleet's data over."""
    packs = bench.load_packs()
    sent = bench.input_metrics(packs)
    windows = [sel["window_ms"] for reads in bench._lib_consumer_read.promql_reads(
                   [r["expr"] for r in bench.rules_of(packs, packs)])
               for sel in reads["selectors"]
               if sel["selector"].partition("{")[0].partition("[")[0] in sent]
    assert max(windows) <= bench.WARMUP_S * 1000


def test_the_recorded_run_waited_as_long_as_the_tool_does_now(result):
    """A shorter wait reads rules whose windows are not full, so changing it
    asks for a new run."""
    assert result["warmup_s"] == bench.WARMUP_S
    for name, *_, outage in bench.SCENARIOS:
        assert ("alertmanager_peak_rss_mib" in result["scenarios"][name]) == outage, name
    for lang, minutes in (("zh", "分鐘後才取樣"), ("en", "minutes after start")):
        assert f"{result['warmup_s'] // 60} {minutes}" in bench.tables(result, lang)


@pytest.mark.parametrize("repeat, zh, en", [
    (1, "每個情境只跑 1 次", "a single run per scenario"),
    (3, "每個情境跑 3 次取中位數", "the median of 3 runs per scenario")])
def test_both_pages_say_how_many_runs_stand_behind_the_numbers(result, repeat, zh, en):
    for lang, said in (("zh", zh), ("en", en)):
        for render in (bench.tables, bench.value_table):
            assert said in render({**result, "repeat": repeat}, lang)


def test_an_outage_at_the_supported_size_needs_more_than_two_cpus(result):
    """The pages say 2 CPUs are not enough for it, on the strength of this."""
    assert result["scenarios"][f"outage-{bench.SUPPORTED_TENANTS}"]["prometheus_cpu_cores"] > 2


def test_every_scenario_records_the_cpu_and_the_tables_show_it(result):
    for name, row in result["scenarios"].items():
        assert 0 < row["prometheus_cpu_cores"] <= result["cpus"], name
        assert f"| {row['prometheus_cpu_cores']:.2f} CPUs |" in bench.tables(result, "en"), name


def test_sampling_covers_whole_rounds_of_every_group(da_read_env):
    """A group on a longer interval than the sampled time would weigh in the
    CPU figure by chance."""
    seconds = {int(g["interval"][:-1]) * {"s": 1, "m": 60}[g["interval"][-1]]
               for pack in bench.load_packs().values()
               for g in pack["groups"] if "interval" in g}
    assert max(seconds) > bench.deployed_interval()
    assert [s for s in seconds if bench.SAMPLED_S % s] == []


def test_sampling_covers_one_round_of_chunks():
    """Prometheus plans a block's chunks once one holds 30 samples, for four
    times their span (computeChunkEndTime in tsdb/head_append.go)."""
    chunks = bench.BLOCK_S // (29 * bench.deployed_interval() * 4)
    assert bench.BLOCK_S / chunks == bench.SAMPLED_S


@pytest.mark.parametrize("minute", range(0, 120, 7))
def test_a_block_ends_while_a_run_warms_up(minute):
    """Before the first block end a round is as long as the start time has it."""
    start = minute * 60 + bench.start_delay(minute * 60)
    assert start < bench.BLOCK_S <= start + bench.WARMUP_S


def test_what_runs_side_by_side_leaves_the_machine_idle(result):
    """Every scenario runs once a round, and those started together take too
    little CPU to slow each other down."""
    assert sorted(n for names in bench.TOGETHER for n in names) == sorted(
        n for n, *_ in bench.SCENARIOS)
    for names in bench.TOGETHER:
        used = sum(result["scenarios"][n]["prometheus_cpu_cores"] for n in names)
        assert len(names) == 1 or used < 0.1 * result["cpus"], (names, used)


def test_a_port_is_handed_out_once():
    """Runs side by side bind theirs only after all of them asked."""
    assert len({bench._free_port() for _ in range(200)}) == 200


def test_cpu_cores_is_the_counter_over_its_own_scrape_times():
    assert bench.cpu_cores([[100.0, "10"], [115.0, "11"], [130.0, "25"]]) == 0.5


@pytest.mark.parametrize("samples", [[], [[100.0, "10"]], [[100.0, "10"], [115.0, "3"]]])
def test_cpu_cores_refuses_what_it_cannot_divide(samples):
    with pytest.raises(bench.BenchError):
        bench.cpu_cores(samples)
