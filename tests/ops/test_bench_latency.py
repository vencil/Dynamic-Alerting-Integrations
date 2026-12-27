"""scripts/ops/bench_latency.py: the published times are the recorded CI runs,
a run that does not hold what the page says is refused, and the prose beside
the tables holds for the numbers in them.
"""
from __future__ import annotations

import importlib.util
import json
import statistics
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "bench_latency", REPO / "scripts" / "ops" / "bench_latency.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


@pytest.fixture(scope="module")
def result() -> dict:
    return json.loads(bench.RESULT.read_text(encoding="utf-8"))


def _go_output(samples: int) -> str:
    lines = ["goos: linux", "cpu: Some  CPU"]
    for name in bench.LOADS.values():
        lines += [f"Benchmark{name}-4 \t 10\t {i}000000 ns/op\t 5 B/op"
                  for i in range(1, samples + 1)]
        # A longer name with the same prefix is another benchmark.
        lines.append(f"Benchmark{name}_Other-4 \t 10\t 900000000 ns/op")
    return "\n".join(lines) + "\n"


def test_the_documents_show_the_recorded_runs(result):
    stale = [p.name for p, old, new in bench.rendered(result) if old != new]
    assert stale == [], "run: python3 scripts/ops/bench_latency.py render"


def test_what_the_documents_say_about_the_tables_holds(result):
    """Five times the tenants, almost the same time to fire; the whole time is
    about one 5 s interval; every run is synthetic data."""
    small, large = sorted(result["e2e"], key=lambda r: r["tenants"])
    assert large["tenants"] == 5 * small["tenants"]
    for q in bench.QUANTILES:
        assert large["fire"][q] == pytest.approx(small["fire"][q], rel=0.05)
        assert 4000 <= small["fire"][q] and large["fire"][q] <= 5500
    assert all(r["fixture"].startswith("synthetic") for r in result["e2e"])


def test_a_nightly_row_is_the_median_of_the_named_benchmarks(tmp_path):
    out = tmp_path / "bench-baseline.txt"
    out.write_text(_go_output(bench.MIN_SAMPLES), encoding="utf-8")
    row = bench.nightly(f"7:2026-01-02:{out}")
    median = statistics.median(range(1, bench.MIN_SAMPLES + 1))
    assert row == {"run": 7, "date": "2026-01-02", "cpu": "Some CPU",
                   "ms": dict.fromkeys(bench.LOADS, median)}


def test_too_few_nightly_samples_are_refused(tmp_path):
    out = tmp_path / "bench-baseline.txt"
    out.write_text(_go_output(bench.MIN_SAMPLES - 1), encoding="utf-8")
    with pytest.raises(bench.BenchError, match="samples"):
        bench.nightly(f"7:2026-01-02:{out}")


@pytest.mark.parametrize("phase", ["fire", "resolve"])
def test_an_end_to_end_run_with_lost_rounds_is_refused(tmp_path, phase):
    half = {"n_valid": 30, "e2e_ms": dict.fromkeys(bench.QUANTILES, 1.0), "stage_ms": {}}
    got = {"generated_at": "2026-01-02T00:00:00Z", "fixture_kind": "synthetic-v2",
           "n_runs_total": 30, "fire": dict(half), "resolve": dict(half)}
    path = tmp_path / "e2e.json"
    path.write_text(json.dumps(got), encoding="utf-8")
    assert bench.e2e(f"1000:7:{path}")["tenants"] == 1000
    got[phase]["n_valid"] = 29
    path.write_text(json.dumps(got), encoding="utf-8")
    with pytest.raises(bench.BenchError, match=phase):
        bench.e2e(f"1000:7:{path}")


def test_a_document_without_the_block_is_refused(tmp_path, monkeypatch, result):
    doc = tmp_path / "benchmarks.md"
    doc.write_text("no block\n", encoding="utf-8")
    monkeypatch.setattr(bench, "DOCS", {"zh": doc})
    with pytest.raises(bench.BenchError, match="has no"):
        bench.rendered(result)
