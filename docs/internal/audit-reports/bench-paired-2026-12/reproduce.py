#!/usr/bin/env python3
"""Reproduce the numbers ADR-502 §待決 5 quotes for the nightly threshold.

    python3 -I docs/internal/audit-reports/bench-paired-2026-12/reproduce.py

Reads `nights.json` next to this file; no arguments, no network.

THE MODEL. Work in log ratios, one series per benchmark.
  1. CPU effect: how far a CPU model sits from the running level, estimated by
     alternating an 11-night running median with a per-model median.
  2. Residual: what is left of a night after the CPU effect, against the median
     of its 6 nearest nights. This drops permanent steps, real ones included.
  3. Noise series = residual + CPU effect. It has no regression in it, so every
     time the rule fires on it is a false alarm.
Detection adds one permanent slowdown to the noise series and asks whether the
rule is met within 14 nights, over every benchmark and start night. It is
measured from the series' own level, i.e. for a benchmark that sits at 1.000.
"""
import itertools
import json
import math
import statistics as st
from pathlib import Path

CANARY = "BenchmarkControlCanaryCPU"
RULES = ((5, 2), (5, 3), (10, 2), (10, 3))
WINDOW = 14

nights = json.loads((Path(__file__).resolve().parent / "nights.json")
                    .read_text(encoding="utf-8"))["nights"]
n = len(nights)
cpu = [x["cpu_model"] for x in nights]
canary = [abs(x["ratios_pct"][CANARY]) for x in nights]
benches = sorted({b for x in nights for b in x["ratios_pct"] if "Canary" not in b})
raw = [[math.log1p(x["ratios_pct"][b] / 100) for x in nights] for b in benches]


def cpu_effect(series, half=5, rounds=8):
    effect = dict.fromkeys(cpu, 0.0)
    for _ in range(rounds):
        flat = [series[i] - effect[cpu[i]] for i in range(n)]
        level = [st.median(flat[max(0, i - half):i + half + 1]) for i in range(n)]
        for model in effect:
            seen = [series[i] - level[i] for i in range(n) if cpu[i] == model]
            if len(seen) > 3:
                effect[model] = st.median(seen)
        mean = st.mean(effect[c] for c in cpu)
        effect = {model: e - mean for model, e in effect.items()}
    return effect


def noise(series):
    effect = cpu_effect(series)
    flat = [series[i] - effect[cpu[i]] for i in range(n)]
    out = []
    for i in range(n):
        near = sorted((j for j in range(n) if j != i), key=lambda j: abs(j - i))[:6]
        out.append(flat[i] - st.median(flat[j] for j in near) + effect[cpu[i]])
    return out


def episodes(series, pct, k, gate=1.0, span=None, add=0.0, two_cpus=False):
    """How many separate runs of K consecutive counted nights over the threshold.

    two_cpus: the run must also cover two CPU models (a variant ADR-502 rejects).
    """
    limit, run, found, fired = math.log1p(pct / 100), [], 0, False
    for i in span or range(n):
        if canary[i] > gate or series[i] + add <= limit:
            run, fired = [], False
            continue
        run.append(cpu[i])
        if not fired and len(run) >= k and (not two_cpus or len(set(run)) > 1):
            found, fired = found + 1, True
    return found


def detected(series, pct, k, slow, two_cpus=False):
    """Share of start nights from which a permanent `slow`% slowdown is found."""
    return st.mean(episodes(series, pct, k, span=range(a, a + WINDOW),
                            add=math.log1p(slow / 100), two_cpus=two_cpus) > 0
                   for a in range(n - WINDOW + 1))


noisy = [noise(s) for s in raw]
print(f"{n} nights {nights[0]['night_utc']}..{nights[-1]['night_utc']}, "
      f"{len(benches)} benchmarks, {len(set(cpu))} CPU models")

print("\nsame product code on two nights, |difference| median")
pairs = [(i, j) for i, j in itertools.combinations(range(n), 2)
         if nights[i]["app_tree"] == nights[j]["app_tree"]]
for label, same in (("same CPU model", True), ("different CPU model", False)):
    picked = [(i, j) for i, j in pairs if (cpu[i] == cpu[j]) is same]
    gaps = [100 * math.expm1(abs(s[i] - s[j])) for s in raw for i, j in picked]
    print(f"  {label}: {st.median(gaps):.2f}% ({len(picked)} pairs)")

print("\nfalse alarms, by canary gate")
for pct, k in RULES:
    print(f"  >{pct}% x {k} nights: " + ", ".join(
        f"gate {g}% -> {sum(episodes(s, pct, k, g) for s in noisy)}"
        for g in (0.5, 1.0, 2.0)))

print(f"\npermanent slowdown found within {WINDOW} nights (gate 1.0%; +0% is noise alone)")
for pct, k in RULES:
    print(f"  >{pct}% x {k} nights: " + ", ".join(
        f"+{slow}% -> {100 * st.mean(detected(s, pct, k, slow) for s in noisy):.0f}%"
        for slow in (0, 5, 10, 15, 20)))
each = [100 * detected(s, 10, 3, 10) for s in noisy]
print(f"  >10% x 3 nights, +10%, per benchmark: {min(each):.0f}% to {max(each):.0f}%")
print("  >10% x 3 nights covering two CPU models: "
      f"{sum(episodes(s, 10, 3, two_cpus=True) for s in noisy)} false alarms, +10% -> "
      f"{100 * st.mean(detected(s, 10, 3, 10, True) for s in noisy):.0f}%")

print(f"\nmeasured ratios, last {WINDOW} nights: benchmarks meeting >10% x 3 nights")
last = range(n - WINDOW, n)
for bench, s in zip(benches, raw):
    if episodes(s, 10, 3, span=last):
        print(f"  {bench}: {100 * math.expm1(st.median(s[i] for i in last)):+.0f}%")
print("slowdown needed before the ratio passes +10%, where it is over 1.5x")
for bench, s in zip(benches, raw):
    need = 1.1 / math.exp(st.median(s[i] for i in last))
    if need > 1.5:
        print(f"  {bench}: {need:.1f}x")
