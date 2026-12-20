"""`score_cluster` reads the clock once and scores each pair as the
per-pair function it replaced did (da-tools refactor W4).

The pair loop used to call `compute_correlation_score` — and through
`_time_overlap`, `datetime.now()` — once per pair of a cluster's k alerts.
That function is now the pair loop's body, with the name prefix cut once
per alert. These pin that every pair's value, and the pairs kept, are what
the old function gave at the same instant (its body is kept below as the
oracle, with only the instant passed in), and that a run reads the clock
once however many pairs there are.

Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).
"""
from __future__ import annotations

import random
from datetime import datetime, timezone

import pytest

import alert_correlate as ac  # noqa: E402

_NOW = 1_780_000_000.0


def _old_score(a, b, now):
    """`compute_correlation_score` as it was before W4, verbatim but for
    *now* handed to `_time_overlap` instead of the clock."""
    score = 0.0
    overlap = ac._time_overlap(a.starts_at, a.ends_at, b.starts_at, b.ends_at, now)
    score += 0.4 * overlap
    if a.namespace and b.namespace and a.namespace == b.namespace:
        score += 0.3
    a_prefix = a.alertname.split("_")[0] if "_" in a.alertname else a.alertname[:6]
    b_prefix = b.alertname.split("_")[0] if "_" in b.alertname else b.alertname[:6]
    if a_prefix == b_prefix and len(a_prefix) >= 3:
        score += 0.2
    if a.severity == b.severity:
        score += 0.1
    return round(min(1.0, score), 3)


def _alerts(k: int, seed: int) -> list:
    rnd = random.Random(seed)
    names = ["MariaDB_HighConnections", "MariaDB_SlowQueries", "Redis_Mem", "PGLag", "ab"]
    out = []
    for i in range(k):
        start = rnd.choice([0.0, _NOW - 3600, _NOW - 3600 + 30 * rnd.randrange(4),
                            _NOW - rnd.uniform(1, 7200)])
        end = rnd.choice([0.0, start, start - 5, start + rnd.uniform(1, 5400), _NOW + 60])
        out.append(ac.AlertEvent(alertname=rnd.choice(names), tenant=f"t{i}",
                                 severity=rnd.choice(["warning", "critical", "info"]),
                                 namespace=rnd.choice(["", "ns-a", "ns-b", f"ns-{i}"]),
                                 starts_at=start, ends_at=end))
    return out


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("min_score", [0.0, 0.3, 0.55, 0.9])
def test_every_pair_is_the_old_functions_score(seed, min_score):
    alerts = _alerts(40, seed)
    cluster = ac.CorrelationCluster(cluster_id=0, window_start=0, window_end=0, alerts=alerts)
    ac.score_cluster(cluster, min_score, now=_NOW)
    want = {}
    for i in range(len(alerts)):
        for j in range(i + 1, len(alerts)):
            s = _old_score(alerts[i], alerts[j], _NOW)
            if s >= min_score:
                want[f"{i}-{j}"] = s
    assert list(cluster.correlation_scores.items()) == list(want.items())


def test_the_clock_is_read_once_per_run(monkeypatch):
    reads = []

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            reads.append(tz)
            return datetime.fromtimestamp(_NOW, timezone.utc)
    monkeypatch.setattr(ac, "datetime", _Clock)
    firing = [ac.AlertEvent(alertname=f"A_{i % 3}", tenant=f"t{i}", namespace="ns",
                            starts_at=_NOW - 600 + i, ends_at=0.0) for i in range(60)]
    clusters = ac.analyze_alerts(firing, window_secs=300)
    assert clusters and sum(len(c.correlation_scores) for c in clusters) == 60 * 59 // 2
    # 1770 pairs, each of which used to read the clock: one read for the run.
    assert len(reads) == 1
