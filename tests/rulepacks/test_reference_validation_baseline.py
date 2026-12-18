"""Reference validation (ADR-030): every library's outcome, pinned whole (#1182).

Each waveform library under ``tests/rulepacks/reference-validation/`` is
injected into a real vmsingle and its engine's candidate rules replayed over
it (``inject_waveform.py``, seed 1); must_detect cases are scored
(``waveform_score.py``). ``outcome-baseline.yaml`` records the outcome of
every injected series:

* whether anything fired, which alerts, and for each alert name: its first
  fire offset (``first``), how many separate firing stretches it has
  (``runs``: resolved and fired again ``runs - 1`` times) and the longest
  stretch in seconds (``longest``);
* for must_detect series, hit or false negative (and why).

Any difference from the record is red — a new or vanished alert, a fire
earlier or later, an alert that starts or stops resolving between fires, a
stretch that gets longer or shorter, a case healed or broken — and the
message names each case. A catch rate cannot do this: it is diluted as cases
are added and says nothing about which case changed.

The stretches are read back on the injection grid (30s, ``_waveform_lib.STEP``):
a stretch runs from its first firing sample to its last plus one step, and two
stretches are separate when at least one sample between them is not firing.
Every candidate group evaluates on that same 30s (asserted below), so a
resolve lasting one evaluation is seen. An alert name raised by several
instances of one series counts the union of their stretches.

Not recorded, so not compared: an alert's labels, how many instances of one
alert name a series raises, and when each stretch starts and ends past the
first fire.

Alongside the outcomes the record declares what is known and why:

* ``known_false_negatives``: every must_detect miss, with its reason — a miss
  without one is red, and so is an entry no miss needs any more;
* ``inert_alerts``: candidate alerts that fire in none of their engine's
  libraries, with a reason — the same two ways.

The record is keyed by what a case IS (library, fault class, occurrence in
that class, variant, series), not by its position in the library file, and
the waveform's random streams are keyed the same way (``_waveform_lib``):
adding or moving a signature of another fault class leaves a case's record
alone. One of the same class placed before it shifts its occurrence, and so
its key and samples.

The candidates have no recording rules (asserted below), so vmalert's
``-replay.rulesDelay`` only paces the replay: 1s gives the same outcomes as
30s (measured, every library).

Provisioning: a vmsingle with ``-retentionPeriod=100y`` at ``$REFVAL_VM_URL``
(default http://localhost:8428) and ``vmalert`` (``$VMALERT`` → PATH →
/tmp/vm). Without them the module skips; ``REFVAL_REQUIRE=1`` turns that
into a failure (CI). To refresh the record after a deliberate change, set
``REFVAL_BASELINE_OUT=<path>``: a failing run writes the regenerated record
there (reasons carried over; a new one reads ``TODO``) — review the diff,
fill the reasons, copy it over ``outcome-baseline.yaml``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from vm_harness import VMClient, find_vmalert

_REPO = Path(__file__).resolve().parents[2]
_DIR = _REPO / "tests" / "rulepacks" / "reference-validation"
_BASELINE = _DIR / "outcome-baseline.yaml"
_TOOLS = _REPO / "scripts" / "tools" / "dx"
_VM_URL = os.environ.get("REFVAL_VM_URL", "http://localhost:8428")
_REQUIRE = os.environ.get("REFVAL_REQUIRE") == "1"
_SEED = 1
_RULES_DELAY_S = 1
_TODO = "TODO"

_VMALERT = find_vmalert()
_missing = ("no VictoriaMetrics at " + _VM_URL if not VMClient(_VM_URL).reachable() else
            "no vmalert binary" if _VMALERT is None else None)


def _load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _baseline() -> dict:
    return _load(_BASELINE)


def _libraries_on_disk() -> "list[str]":
    return sorted(p.name for p in _DIR.glob("*.yaml")
                  if isinstance(d := _load(p), dict) and "signatures" in d)


# ── what holds without a VM ──────────────────────────────────────────────

def test_every_library_on_disk_is_in_the_record():
    # A new library: add `<file>: {rules: candidate-<engine>.rules.yaml, cases: []}`
    # to the record, then regenerate (README) — its cases arrive as new ones.
    assert sorted(_baseline()["libraries"]) == _libraries_on_disk()


def test_the_candidates_have_no_recording_rules():
    """Why 1s rulesDelay is enough: it delays rules that read recording rules,
    and there are none. A candidate that adds one needs the delay re-measured."""
    for rules in sorted({lib["rules"] for lib in _baseline()["libraries"].values()}):
        records = [r["record"] for g in _load(_DIR / rules)["groups"]
                   for r in g.get("rules") or [] if "record" in r]
        assert records == [], f"{rules}: {records}"


def test_the_candidates_evaluate_on_the_readback_grid():
    """Why a one-evaluation resolve shows as two stretches: the candidates are
    evaluated every 30s and read back every 30s. A group on another interval
    would hide short resolves (slower) or split stretches on grid jitter."""
    sys.path.insert(0, str(_TOOLS))
    try:
        import _waveform_lib as wf
    finally:
        sys.path.remove(str(_TOOLS))
    for rules in sorted({lib["rules"] for lib in _baseline()["libraries"].values()}):
        intervals = {g["name"]: g.get("interval") for g in _load(_DIR / rules)["groups"]}
        assert set(intervals.values()) == {f"{wf.STEP}s"}, f"{rules}: {intervals}"


def test_the_record_is_in_the_form_the_test_writes():
    """A hand edit that reflows the file would make the next regenerated
    diff unreadable; what the test writes is the only form."""
    assert _BASELINE.read_text(encoding="utf-8") == _header() + _dump(_baseline())


def test_every_declared_reason_is_written():
    record = _baseline()
    for entry in record["known_false_negatives"] + record["inert_alerts"]:
        reason = str(entry.get("reason") or "").strip()
        assert reason and _TODO not in reason, entry


# ── the comparison, on the record itself ─────────────────────────────────

def _cases(library: str) -> "list[dict]":
    import copy
    return copy.deepcopy(_baseline()["libraries"][library]["cases"])


def _one_firing(cases):
    return next(c for c in cases if c["alerts"] and c.get("status") == "hit")


def test_the_record_compared_with_itself_differs_nowhere():
    record = _baseline()
    libs = {lib: v["cases"] for lib, v in record["libraries"].items()}
    assert [ln for lib, cases in libs.items() for ln in _differences(lib, cases, cases)] == []
    assert _declared(record, libs) == []


def _each_alert(c, field, delta):
    for a in c["alerts"].values():
        a[field] += delta


@pytest.mark.parametrize("change, word", [
    (lambda c: _each_alert(c, "first", 30), "slower"),
    (lambda c: _each_alert(c, "first", -30), "faster"),
    (lambda c: _each_alert(c, "runs", 1), "fires again more"),
    (lambda c: _each_alert(c, "runs", -1), "fires again less"),
    (lambda c: _each_alert(c, "longest", 30), "longest stretch"),
    (lambda c: _each_alert(c, "longest", -30), "longest stretch"),
    (lambda c: c["alerts"].clear(), "vanished"),
    (lambda c: c["alerts"].update({"SomethingElse": {"first": 60, "runs": 1, "longest": 30}}),
     "new"),
    (lambda c: c.update(status="fn", fn_reason="no_fire"), "broken"),
    (lambda c: c.update(status="indeterminate"), "broken"),
])
def test_each_change_of_a_case_is_named(change, word):
    lib = "oracle-reference.yaml"
    was, now = _cases(lib), _cases(lib)
    change(_one_firing(now))
    lines = _differences(lib, was, now)
    assert len(lines) >= 1 and all(lib in ln for ln in lines), lines
    assert any(word in ln for ln in lines), lines


def test_a_case_added_or_no_longer_injected_is_named():
    lib = "oracle-reference.yaml"
    was = _cases(lib)
    extra = dict(_one_firing(_cases(lib)), occurrence=99)
    assert any("new case" in ln for ln in _differences(lib, was, was + [extra]))
    assert any("no longer injected" in ln for ln in _differences(lib, was + [extra], was))


def test_a_healed_miss_is_named_and_its_reason_goes_stale():
    record = _baseline()
    libs = {lib: v["cases"] for lib, v in record["libraries"].items()}
    lib = record["known_false_negatives"][0]["library"]
    fc = record["known_false_negatives"][0]["fault_class"]
    healed = _cases(lib)
    for c in healed:
        if c["fault_class"] == fc and c.get("status") == "fn":
            c.update(status="hit")
            c.pop("fn_reason")
    assert any("healed" in ln for ln in _differences(lib, libs[lib], healed))
    assert any("no miss any more" in ln for ln in _declared(record, dict(libs, **{lib: healed})))


def test_a_miss_that_becomes_indeterminate_is_neither_healed_nor_broken():
    lib = _baseline()["known_false_negatives"][0]["library"]
    was, now = _cases(lib), _cases(lib)
    miss = next(c for c in now if c.get("status") == "fn")
    miss.update(status="indeterminate")
    lines = [ln for ln in _differences(lib, was, now) if "→ indeterminate" in ln]
    assert lines and all(": changed (" in ln for ln in lines), lines


def test_a_miss_without_a_reason_and_a_stale_inert_entry_are_named():
    import copy
    record = copy.deepcopy(_baseline())
    libs = {lib: v["cases"] for lib, v in record["libraries"].items()}
    record["known_false_negatives"].pop(0)
    record["inert_alerts"].append({"rules": "candidate-db2.rules.yaml",
                                   "alert": "DB2HighDeadlockRate", "reason": "x"})
    lines = _declared(record, libs)
    assert any("without a known_false_negatives reason" in ln for ln in lines), lines
    assert any("it fires now" in ln for ln in lines), lines


def test_an_alert_that_stops_firing_everywhere_must_be_declared_inert():
    record = _baseline()
    libs = {lib: [dict(c, alerts={n: a for n, a in c["alerts"].items()
                                  if n != "DB2HighDeadlockRate"}) for c in v["cases"]]
            for lib, v in record["libraries"].items()}
    assert any("DB2HighDeadlockRate: fires in no library" in ln
               for ln in _declared(record, libs))


# ── the run ──────────────────────────────────────────────────────────────

def _run_library(name: str, rules: str, tmp: Path) -> "tuple[dict, dict | None]":
    out = tmp / f"{name}-inject.json"
    proc = subprocess.run(
        [sys.executable, str(_TOOLS / "inject_waveform.py"), "--vm-url", _VM_URL,
         "--vmalert", _VMALERT, "--rules", str(_DIR / rules), "--seed", str(_SEED),
         "--rules-delay-s", str(_RULES_DELAY_S), "--out", str(out), str(_DIR / name)],
        capture_output=True, text=True, encoding="utf-8", timeout=900)
    assert proc.returncode == 0, f"inject {name}: rc {proc.returncode}\n{proc.stderr[-2000:]}"
    report = json.loads(out.read_text(encoding="utf-8"))
    if not any(r["expects"] == "must_detect" for r in report["records"]):
        return report, None
    proc = subprocess.run(
        [sys.executable, str(_TOOLS / "waveform_score.py"), str(out),
         "--tolerances", str(_DIR / "tolerances.yaml"), "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=300)
    # rc 1 is a FAIL verdict (any false negative): the record judges, not the verdict.
    assert proc.returncode in (0, 1), f"score {name}: rc {proc.returncode}\n{proc.stderr[-2000:]}"
    return report, json.loads(proc.stdout)


def _summary(runs: "list[list[int]]") -> dict:
    """The firing stretches of one alert name, its instances' merged:
    first fire, how many stretches, the longest (seconds)."""
    merged: "list[list[int]]" = []
    for start, end in sorted(runs):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return {"first": merged[0][0], "runs": len(merged),
            "longest": max(end - start for start, end in merged)}


def _case_key(rec: dict, occurrence: "dict[int, int]") -> tuple:
    return (rec["fault_class"], occurrence[rec["signature_index"]], rec["variant"],
            rec.get("series"))


def _outcomes(report: dict, score: "dict | None") -> "list[dict]":
    # Occurrence of each signature among its fault class, in library order.
    occurrence: "dict[int, int]" = {}
    seen: "dict[str, int]" = {}
    for rec in sorted(report["records"], key=lambda r: r["signature_index"]):
        if rec["signature_index"] not in occurrence:
            occurrence[rec["signature_index"]] = seen.get(rec["fault_class"], 0)
            seen[rec["fault_class"]] = occurrence[rec["signature_index"]] + 1
    scored = {}
    for case in (score or {}).get("cases", []):
        scored[_case_key(case, occurrence)] = case
    out = []
    for rec in report["records"]:
        key = _case_key(rec, occurrence)
        stretches: "dict[str, list[list[int]]]" = {}
        for alert in rec["alerts"]:
            stretches.setdefault(alert["alertname"], []).extend(alert["firing_runs"])
        entry = {"fault_class": key[0], "occurrence": key[1], "variant": key[2],
                 "series": key[3], "expects": rec["expects"], "fired": bool(rec["fired"]),
                 "alerts": {name: _summary(runs) for name, runs in sorted(stretches.items())}}
        if rec["expects"] == "must_detect":
            case = scored.get(key)
            assert case is not None, f"no score for must_detect case {key}"
            entry["status"] = case["status"]
            if case["status"] == "fn":
                entry["fn_reason"] = case["fn_reason"]
        out.append(entry)
    return sorted(out, key=lambda e: (e["fault_class"], e["occurrence"], e["variant"],
                                      e["series"] or ""))


def _key(e: dict) -> tuple:
    return (e["fault_class"], e["occurrence"], e["variant"], e["series"])


def _differences(library: str, was: "list[dict]", now: "list[dict]") -> "list[str]":
    old, new = {_key(e): e for e in was}, {_key(e): e for e in now}
    lines = []
    for k in sorted(old.keys() - new.keys(), key=str):
        lines.append(f"{library} {k}: case no longer injected")
    for k in sorted(new.keys() - old.keys(), key=str):
        lines.append(f"{library} {k}: new case {new[k]}")
    for k in sorted(old.keys() & new.keys(), key=str):
        a, b = old[k], new[k]
        if a.get("status") != b.get("status"):
            word = ("healed" if b.get("status") == "hit"
                    else "broken" if a.get("status") == "hit" else "changed")
            lines.append(f"{library} {k}: {word} ({a.get('status')} → {b.get('status')}"
                         f"{', ' + b['fn_reason'] if b.get('fn_reason') else ''})")
        elif a.get("fn_reason") != b.get("fn_reason"):
            lines.append(f"{library} {k}: miss reason {a.get('fn_reason')} → {b.get('fn_reason')}")
        for name in sorted(a["alerts"].keys() - b["alerts"].keys()):
            lines.append(f"{library} {k}: {name} vanished "
                         f"(fired at {a['alerts'][name]['first']}s)")
        for name in sorted(b["alerts"].keys() - a["alerts"].keys()):
            lines.append(f"{library} {k}: {name} new (fires at {b['alerts'][name]['first']}s)")
        for name in sorted(a["alerts"].keys() & b["alerts"].keys()):
            x, y = a["alerts"][name], b["alerts"][name]
            if x["first"] != y["first"]:
                word = "slower" if y["first"] > x["first"] else "faster"
                lines.append(f"{library} {k}: {name} {word} ({x['first']}s → {y['first']}s)")
            if x["runs"] != y["runs"]:
                word = "more" if y["runs"] > x["runs"] else "less"
                lines.append(f"{library} {k}: {name} fires again {word} often "
                             f"({x['runs']} → {y['runs']} firing stretches)")
            if x["longest"] != y["longest"]:
                lines.append(f"{library} {k}: {name} longest stretch "
                             f"{x['longest']}s → {y['longest']}s")
        if a["fired"] != b["fired"] or a["expects"] != b["expects"]:
            lines.append(f"{library} {k}: fired/expects {a['fired']}/{a['expects']} → "
                         f"{b['fired']}/{b['expects']}")
    return lines


def _declared(record: dict, libraries: "dict[str, list[dict]]") -> "list[str]":
    """The two declarations against the outcomes: every miss and every inert
    alert has a reason, and every reason still has its miss / inert alert."""
    lines = []
    misses = {(lib, e["fault_class"]) for lib, cases in libraries.items()
              for e in cases if e.get("status") == "fn"}
    known = {(e["library"], e["fault_class"]) for e in record["known_false_negatives"]}
    lines += [f"{lib} {fc}: must_detect miss without a known_false_negatives reason"
              for lib, fc in sorted(misses - known)]
    lines += [f"{lib} {fc}: known_false_negatives entry, but no miss any more — delete it"
              for lib, fc in sorted(known - misses)]
    by_rules: "dict[str, set[str]]" = {}
    for lib, cases in libraries.items():
        fired = by_rules.setdefault(record["libraries"][lib]["rules"], set())
        fired |= {name for e in cases for name in e["alerts"]}
    inert = set()
    for rules, fired in by_rules.items():
        alerts = {r["alert"] for g in _load(_DIR / rules)["groups"]
                  for r in g.get("rules") or [] if "alert" in r}
        inert |= {(rules, a) for a in alerts - fired}
    listed = {(e["rules"], e["alert"]) for e in record["inert_alerts"]}
    lines += [f"{rules} {a}: fires in no library and has no inert_alerts reason"
              for rules, a in sorted(inert - listed)]
    lines += [f"{rules} {a}: inert_alerts entry, but it fires now — delete it"
              for rules, a in sorted(listed - inert)]
    return lines


def _regenerated(record: dict, libraries: "dict[str, list[dict]]") -> dict:
    misses = sorted({(lib, e["fault_class"]) for lib, cases in libraries.items()
                     for e in cases if e.get("status") == "fn"})
    reasons = {(e["library"], e["fault_class"]): e["reason"]
               for e in record["known_false_negatives"]}
    inert_reasons = {(e["rules"], e["alert"]): e["reason"] for e in record["inert_alerts"]}
    by_rules: "dict[str, set[str]]" = {}
    for lib, cases in libraries.items():
        by_rules.setdefault(record["libraries"][lib]["rules"], set()).update(
            name for e in cases for name in e["alerts"])
    inert = sorted((rules, a) for rules, fired in by_rules.items()
                   for a in {r["alert"] for g in _load(_DIR / rules)["groups"]
                             for r in g.get("rules") or [] if "alert" in r} - fired)
    return {
        "libraries": {lib: {"rules": record["libraries"][lib]["rules"], "cases": cases}
                      for lib, cases in sorted(libraries.items())},
        "known_false_negatives": [
            {"library": lib, "fault_class": fc, "reason": reasons.get((lib, fc), _TODO)}
            for lib, fc in misses],
        "inert_alerts": [{"rules": rules, "alert": a,
                          "reason": inert_reasons.get((rules, a), _TODO)}
                         for rules, a in inert],
    }


def _dump(record: dict) -> str:
    """The record as YAML, one case per line (a diff then reads per case)."""
    class _Flow(dict):
        pass

    class _Dumper(yaml.SafeDumper):
        pass

    _Dumper.add_representer(_Flow, lambda d, v: d.represent_mapping(
        "tag:yaml.org,2002:map", v.items(), flow_style=True))
    flowed = dict(record, libraries={
        lib: {"rules": v["rules"], "cases": [_Flow(c) for c in v["cases"]]}
        for lib, v in record["libraries"].items()})
    return yaml.dump(flowed, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=1000)


def _header() -> str:
    lines = []
    for line in _BASELINE.read_text(encoding="utf-8").splitlines(keepends=True):
        if not line.startswith("#"):
            break
        lines.append(line)
    return "".join(lines)


@pytest.mark.skipif(not _REQUIRE and _missing is not None,
                    reason=f"{_missing} (REFVAL_REQUIRE=1 to make this a failure)")
def test_every_outcome_is_the_recorded_one(tmp_path):
    if _missing is not None:
        pytest.fail(f"REFVAL_REQUIRE=1 but {_missing}: the reference validation must not "
                    "skip to green")
    record = _baseline()
    libraries, lines = {}, []
    for name, entry in sorted(record["libraries"].items()):
        report, score = _run_library(name, entry["rules"], tmp_path)
        assert report["unattributed_alerts"] == [], (
            f"{name}: alerts no injected series explains: {report['unattributed_alerts']}")
        libraries[name] = _outcomes(report, score)
        lines += _differences(name, entry["cases"], libraries[name])
    lines += _declared(record, libraries)
    if lines:
        out = os.environ.get("REFVAL_BASELINE_OUT")
        if out:
            Path(out).write_text(_header() + _dump(_regenerated(record, libraries)),
                                 encoding="utf-8")
        pytest.fail(f"{len(lines)} difference(s) from {_BASELINE.name}"
                    f"{' (regenerated record: ' + out + ')' if out else ''}:\n  "
                    + "\n  ".join(lines))
