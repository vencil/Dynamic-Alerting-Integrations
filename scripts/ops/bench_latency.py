#!/usr/bin/env python3
"""bench_latency.py — the config-load and end-to-end alert times docs/benchmarks shows.

CI measures both on main: bench-record.yaml every night (Go benchmarks) and
bench-e2e-record.yaml on demand and monthly. Their artifacts expire after 90
days, so the runs the page quotes are kept in docs/assets/latency-bench.json,
the only source of these numbers in docs/benchmarks{,.en}.md: `render` writes
the tables from it, and tests/ops/test_bench_latency.py fails when they differ.

Usage (FILE comes from the run's downloaded artifact):
  bench_latency.py record --nightly RUN:DATE:bench-baseline.txt [--nightly ...]
                          --e2e TENANTS:RUN:e2e-*.json [--e2e ...]
  bench_latency.py render [--check]     # tables from the recorded runs
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_REPO / "scripts" / "ops"), str(_REPO / "scripts" / "tools")]
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, ToolArgumentParser)
from _lib_output import exit_on_output_write_error, write_repo_artifacts  # noqa: E402
from bench_rule_scale import DOCS, BenchError, with_block  # noqa: E402

RESULT = _REPO / "docs" / "assets" / "latency-bench.json"
LOAD_MARKS = ("<!-- CONFIG_LOAD_BENCH_START -->", "<!-- CONFIG_LOAD_BENCH_END -->")
E2E_MARKS = ("<!-- E2E_LATENCY_BENCH_START -->", "<!-- E2E_LATENCY_BENCH_END -->")
RUN_URL = "https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/"

# Table row -> the Go benchmark it shows, all at 1000 tenants.
LOADS = {
    "start": "FullDirLoad_1000",
    "idle": "IncrementalLoad_1000_NoChange_MtimeGuard",
    "one_file": "IncrementalLoad_1000_OneFileChanged",
}
MIN_SAMPLES = 5
QUANTILES = ("p50", "p95", "p99")


def nightly(spec: str) -> dict:
    run, date, path = _split(spec, "RUN:DATE:FILE")
    text = Path(path).read_text(encoding="utf-8")
    cpu = re.search(r"^cpu: (.+)$", text, re.M)
    if not cpu:
        raise BenchError(f"{path}: no cpu line, not a Go benchmark output")
    row = {"run": int(run), "date": date, "cpu": " ".join(cpu[1].split()), "ms": {}}
    for key, name in LOADS.items():
        ns = [float(v) for v in re.findall(
            rf"^Benchmark{name}(?:-\d+)?\s+\d+\s+([\d.]+) ns/op", text, re.M)]
        if len(ns) < MIN_SAMPLES:
            raise BenchError(f"{path}: Benchmark{name} has {len(ns)} samples, needs {MIN_SAMPLES}")
        row["ms"][key] = round(statistics.median(ns) / 1e6, 2)
    return row


def e2e(spec: str) -> dict:
    tenants, run, path = _split(spec, "TENANTS:RUN:FILE")
    got = json.loads(Path(path).read_text(encoding="utf-8"))
    row = {"tenants": int(tenants), "run": int(run), "date": got["generated_at"][:10],
           "fixture": got["fixture_kind"], "rounds": got["n_runs_total"]}
    for phase in ("fire", "resolve"):
        if got[phase]["n_valid"] != row["rounds"]:
            raise BenchError(f"{path}: {phase} has {got[phase]['n_valid']} valid rounds "
                             f"of {row['rounds']}")
        row[phase] = {q: got[phase]["e2e_ms"][q] for q in QUANTILES}
    row["fire_stage_p95"] = {s: v["p95"] for s, v in got["fire"]["stage_ms"].items()}
    return row


def _split(spec: str, shape: str) -> list[str]:
    parts = spec.split(":", 2)
    if len(parts) != 3 or not all(parts):
        raise BenchError(f"{spec!r} is not {shape}")
    return parts


TEXT = {
    "zh": {
        "load": "| 1,000 個租戶 | 時間 | 什麼時候發生 |",
        "start": "載入整個設定目錄 | {t} | Pod 啟動時一次",
        "idle": "輪詢一次，設定沒變 | {t} | 每次輪詢（預設 30 秒一次）",
        "one_file": "改一個租戶檔後重新載入 | {t} | 直接掛載設定目錄時，每次變更",
        "load_how": "{first} 到 {last} 共 {n} 次夜間 CI 的中位數，取最低到最高。"
                    "CI 每晚分到的機器不同，所以是範圍。",
        "e2e": "| 從事情發生到收到通知 | 一半的情況 | 95% 的情況 | 99% 的情況 |",
        "fire": "{n} 租戶：改了設定，告警觸發", "resolve": "{n} 租戶：指標恢復，告警解除",
        "e2e_how": "{date} 在 GitHub Actions 各量 {rounds} 輪（{runs}）。",
        "comma": "、",
    },
    "en": {
        "load": "| 1,000 tenants | Time | When it happens |",
        "start": "Load the whole config directory | {t} | Once, when the pod starts",
        "idle": "One poll, nothing changed | {t} | Every poll (every 30 s by default)",
        "one_file": "Reload after one tenant file changed | {t} | Every change, when the config directory is mounted directly",
        "load_how": "Medians of {n} nightly CI runs from {first} to {last}, lowest to highest. "
                    "It is a range because CI gets a different machine each night.",
        "e2e": "| From the event to receiving the notification | Half of the time | 95% of the time | 99% of the time |",
        "fire": "{n} tenants: config changed, alert fires", "resolve": "{n} tenants: metric recovers, alert resolves",
        "e2e_how": "Measured {date} on GitHub Actions, {rounds} rounds each ({runs}).",
        "comma": ", ",
    },
}


def load_table(result: dict, lang: str) -> str:
    t, nights = TEXT[lang], sorted(result["nightly"], key=lambda r: r["date"])

    def span(key):
        values = [n["ms"][key] for n in nights]
        low, high = (f"{v:.0f}" if min(values) >= 10 else f"{v:.1f}"
                     for v in (min(values), max(values)))
        return f"{low} ms" if low == high else f"{low}–{high} ms"
    lines = [t["load"], "|---|---:|---|"]
    lines += [f"| {t[key].format(t=span(key))} |" for key in LOADS]
    lines += ["", t["load_how"].format(
        first=nights[0]["date"], last=nights[-1]["date"], n=len(nights))]
    return "\n".join(lines) + "\n"


def e2e_table(result: dict, lang: str) -> str:
    t, rows = TEXT[lang], sorted(result["e2e"], key=lambda r: r["tenants"])
    lines = [t["e2e"], "|---|---:|---:|---:|"]
    for phase in ("fire", "resolve"):
        for r in rows:
            cells = " | ".join(f"{r[phase][q] / 1e3:.1f} s" for q in QUANTILES)
            lines.append(f"| {t[phase].format(n=format(r['tenants'], ','))} | {cells} |")
    runs = t["comma"].join(f"[{r['tenants']:,}]({RUN_URL}{r['run']})" for r in rows)
    lines += ["", t["e2e_how"].format(
        date=t["comma"].join(sorted({r["date"] for r in rows})),
        rounds=t["comma"].join(sorted({str(r["rounds"]) for r in rows})), runs=runs)]
    return "\n".join(lines) + "\n"


def rendered(result: dict) -> list[tuple[Path, str, str]]:
    """(document, its text now, its text with both tables)."""
    out = []
    for lang, path in DOCS.items():
        old = path.read_text(encoding="utf-8")
        new = with_block(path.name, old, *LOAD_MARKS, load_table(result, lang))
        out.append((path, old, with_block(
            path.name, new, *E2E_MARKS, e2e_table(result, lang))))
    return out


@exit_on_output_write_error
def main() -> int:
    parser = ToolArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="keep these CI runs and render the tables")
    rec.add_argument("--nightly", action="append", required=True, metavar="RUN:DATE:FILE")
    rec.add_argument("--e2e", action="append", required=True, metavar="TENANTS:RUN:FILE")
    ren = sub.add_parser("render", help="render the tables from the recorded runs")
    ren.add_argument("--check", action="store_true", help="exit 1 if a table is out of date")
    args = parser.parse_args()
    try:
        writes = []
        if args.cmd == "record":
            result = {"nightly": [nightly(s) for s in args.nightly],
                      "e2e": [e2e(s) for s in args.e2e]}
            writes.append((RESULT, json.dumps(result, indent=2) + "\n"))
        else:
            result = json.loads(RESULT.read_text(encoding="utf-8"))
        docs = rendered(result)
    except (BenchError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    stale = [(path, new) for path, old, new in docs if old != new]
    if args.cmd == "render" and args.check:
        for path, _new in stale:
            print(f"{path.name} is out of date: run bench_latency.py render")
        return EXIT_VIOLATION if stale else EXIT_OK
    write_repo_artifacts(writes + stale)
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
