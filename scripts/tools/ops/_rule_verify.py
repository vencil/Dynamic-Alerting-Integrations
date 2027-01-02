"""Whether the shared rules answer as the original ones do (ADR-112 §5).

What ``verify-shared-rules`` decides.

⛔ It judges the FILES ``onboard --share-rules`` wrote, never its plan: a fault
of that compiler has to show here. The plan only says which shared rule to
hold against which original. So the list of rules to answer for comes
from the original files, and a shared rule that is missing, renamed or for
other namespaces is a mismatch, not a rule nobody asks about.

First, they have to be what onboard writes from those originals: a stale or
edited file is a mismatch, whatever it says (``_check_written``). That cannot
show a fault of the compiler, so what they say is compared too.

Two comparisons. What can be read is read: name, ``for``, labels, texts, whose
namespace is whose. What cannot is run: each original and its shared rule in
one real Prometheus (promtool), on data worked out to make the original fire
and to keep it quiet, compared at every minute. The thresholds are evaluated
on their own, with the exporter there, just gone, and gone for over an hour.

What no data showed is never counted as the same: see ``PROVED`` / ``ASSUMED``
/ ``UNPROVED``. A mismatch is ``DIFFERENT``.
"""
from __future__ import annotations

import functools
import itertools
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Iterable, NamedTuple

import _lib_consumer_read
import _lib_engine
import _rule_checkup
import _rule_share
from _grar_routes import MIGRATED_LABEL, MIGRATED_VALUE
from _lib_exitcodes import encode_json
from _lib_validation import am_duration_seconds
from _rule_share import (ENROLLED, INSTALL, KEPT, KEY_PREFIX, LABEL, OWN_TENANT, RUNS, SHARED, Source,
                         _ACTION, _RECORD_PREFIX, _namespace_of)

PROVED, ASSUMED, UNPROVED, DIFFERENT = "proved", "assumed", "unproved", "different"

#: Namespaces tried together: at least two, so that one reading another's
#: data shows, and few enough that a run stays short.
_TOGETHER = 8
#: Tenants whose thresholds are evaluated at once: promtool's tests read at
#: most 10,000 samples in a query.
_AT_ONCE = 500
#: Runs at the same time, each over 100 MB: a container may have less memory
#: than the machine's processors suggest.
_MOST_JOBS = 16
#: The one with data and no shared rules.
_STRANGER = "verify-not-enrolled"
_FIRES, _QUIETS = 12, 6      # cases tried for each answer
_RETRIES = 8                # data a run may have to give up before it is given up
_TIMEOUT = 300.0
#: `for` is compared by reading it. Where both sides have the same, a longer
#: one is tried as this: a week of minutes would show nothing more.
_LONGEST_FOR = 600.0
#: Minutes of data in one run: cases are left out above the first, and the run
#: is not made above the second.
_MINUTES, _MOST_MINUTES = 30_000, 60_000
#: When a run begins: a day's start, late enough that `time()` is over any
#: age a rule asks about from the first minute.
_BEGINS = 20_000 * 86_400
_TESTED = "tested"           # both alerts' name: it shows in a text that fails
_SRC, _NS, _WHAT = "verify_src", "verify_ns", "verify_what"
_COMPARISONS = ("==", "!=", ">", "<", ">=", "<=")


class CannotVerify(Exception):
    """The comparison could not be made: no verdict on the rules."""


class _NotRun(CannotVerify):
    """One run could not be made: no verdict on its rules. *fewer*: one with
    fewer tenants may be."""

    def __init__(self, text: str, fewer: bool = False) -> None:
        super().__init__(text)
        self.fewer = fewer


class New:
    """One alert of the shared file."""

    def __init__(self, rule: dict, group: dict, tree: dict, tenants: "dict[str, str]") -> None:
        self.rule, self.tree = rule, tree
        self.timing = _timing(group)
        nodes = [n for n in _lib_consumer_read.shape_nodes(tree) if n["kind"] == "selector"]
        self.reads = {n["name"] for n in nodes}
        who = [n["matchers"] for n in nodes if n["name"] == ENROLLED]
        self.namespaces = {ns for ns, tenant in tenants.items() if who and all(
            _matches(m, {LABEL: ns, "tenant": tenant}) for ms in who for m in ms)}
        self.thresholds = sorted(n for n in self.reads if n.startswith(_RECORD_PREFIX))


class Row:
    """What is known about one original rule."""

    def __init__(self, source: Source, namespace: str) -> None:
        self.source, self.namespace = source, namespace
        self.alert: str = source.alert.name
        self.install = ""                  # what the shared file says its chart is called
        self.new: "New | None" = None
        self.different: "list[str]" = []
        self.why: "list[str]" = []         # it is not proved
        self.assumed: "list[str]" = []     # series made up for it
        self.untested: "list[str]" = []    # sides of an `or` that never fired alone
        self.fired = self.quiet = False
        self.listed: "set[str]" = set()    # what it did on listed series alone
        self.partly: "list[str]" = []      # not all of its series were tried

    @property
    def status(self) -> str:
        if self.different:
            return DIFFERENT
        if self.why or not (self.fired and self.quiet):
            return UNPROVED
        return ASSUMED if self.assumed else PROVED

    def document(self) -> dict:
        return {"alert": self.alert, "namespace": self.namespace, "source": self.source.alert.source,
                "status": self.status, "different": self.different, "why": self.why,
                "assumed_series": self.assumed, "untested_branches": self.untested,
                "partly_tried": self.partly}


class Result:
    def __init__(self) -> None:
        self.rows: "list[Row]" = []
        self.different: "list[str]" = []   # about the shared file, no one rule
        self.kept = 0
        self.series = 0                    # listed of the tenants' own, used or not
        self.expected: "list[str]" = []    # differences the report announces
        self.risks: "list[str]" = []

    @property
    def found(self) -> bool:
        return bool(self.different) or any(r.status == DIFFERENT for r in self.rows)


def _matches(matcher: dict, labels: "dict[str, str]") -> bool:
    if matcher["name"] not in labels:
        return True
    value, want = labels[matcher["name"]], matcher["value"]
    same = value == want if matcher["type"] in ("=", "!=") else bool(re.fullmatch(want, value))
    return same if matcher["type"] in ("=", "=~") else not same


def _seconds(value: Any) -> float:
    return (am_duration_seconds(str(value)) or 0.0) if value else 0.0


def _timing(group: dict) -> "dict[str, float]":
    return {k: _seconds(group.get(k)) for k in ("interval", "query_offset")}


# ---- what can be read ----

class Shared:
    """The shared rule file, as Prometheus loads it."""

    def __init__(self, groups: "list[dict]", out: Result) -> None:
        rules = [(r, g) for g in groups for r in g.get("rules") or []]
        self.enrolled = [r for r, _ in rules if r.get("record") == ENROLLED]
        self.records = {r["record"]: r for r, _ in rules if "record" in r and r["record"] not in (ENROLLED, RUNS)}
        self.tenants: "dict[str, str]" = {}
        self.installs: "dict[str, str]" = {}
        for r in self.enrolled:
            labels = r.get("labels") or {}
            ns = str(labels.get(LABEL, ""))
            if ns in self.tenants:
                out.different.append(f"{ENROLLED} lists `{ns}` more than once")
            self.tenants[ns] = str(labels.get("tenant", ""))
            self.installs[ns] = str(labels.get(INSTALL, ""))
        alerts = [(r, g) for r, g in rules if "alert" in r]
        trees = _lib_consumer_read.promql_shape_each([str(r["expr"]) for r, _ in alerts],
                                                     raise_refused=True)
        self.alerts = [New(r, g, t, self.tenants) for (r, g), t in zip(alerts, trees)]


def _restored(text: Any, namespace: str, install: str) -> str:
    """A text with what the shared rule takes from the alert put back."""
    text = str(text).replace("{{ $labels.%s }}" % LABEL, namespace)
    if install:
        text = text.replace("{{ $labels.%s }}" % INSTALL, install)
    return _ACTION.sub(lambda m: re.sub(rf"(?<=abels\.){OWN_TENANT}\b", "tenant", m[0]), text)


def _said(rule: dict, what: str, namespace: str, tenant: str, install: str) -> "dict[str, str]":
    texts = {k: _restored(v, namespace, install) for k, v in (rule.get(what) or {}).items()}
    if what == "labels":    # the shared rule's come from the data and the list
        texts = {k: v for k, v in texts.items() if (k, v) not in ((LABEL, namespace), ("tenant", tenant))}
    return texts


def _differences(row: Row, new: New, tenant: str, install: str) -> "list[str]":
    old, out = row.source.alert.rule, []
    for k in ("for", "keep_firing_for"):
        if _seconds(old.get(k)) != _seconds(new.rule.get(k)):
            out.append(f"`{k}` is {new.rule.get(k) or 0}, was {old.get(k) or 0}")
    for k, was in _timing(row.source.group).items():
        if was != new.timing[k]:
            out.append(f"its group's `{k}` is {new.timing[k]:g}s, was {was:g}s")
    for what in ("labels", "annotations"):
        was, now = (_said(r, what, row.namespace, tenant, install) for r in (old, new.rule))
        if what == "labels":
            was[MIGRATED_LABEL] = MIGRATED_VALUE    # without it, both notify
        for k in sorted(was.keys() | now.keys()):
            if was.get(k) != now.get(k):
                out.append(f"{what[:-1]} `{k}` is {_short(now.get(k))}, was {_short(was.get(k))}")
    return out


def _short(text: "str | None") -> str:
    return "not there" if text is None else repr(text if len(text) < 80 else text[:77] + "...")


def _unparen(node: dict) -> dict:
    while node["kind"] == "paren":
        node = node["expr"]
    return node


def _number(alert: "_rule_checkup.Alert") -> "float | None":
    """The number an original rule compares with, where it is one comparison."""
    top = _unparen(alert.tree)
    if top["kind"] != "binary" or top["op"] not in _COMPARISONS:
        return None
    expr = str(alert.rule["expr"]).encode("utf-8")
    for side in (top["rhs"], top["lhs"]):
        text = expr[side["start"]:side["end"]].decode("utf-8").strip("() \n").replace(" ", "")
        if re.fullmatch(r"[+-]?0[xX][0-9a-fA-F]+", text):
            return float(int(text, 16))
        try:
            return float(text)
        except ValueError:
            seconds = am_duration_seconds(text)     # `> 1h` is 3600
        if seconds is not None:
            return seconds
    return None


class _Planned(NamedTuple):
    """The shared rule onboard has for an original today."""
    rule: dict
    place: int                           # among the file's alerts of its name


def _pair(rows: "list[Row]", shared: Shared, tenant_of: "Callable[[str], str | None]",
          planned: "dict[int, _Planned]", out: Result) -> None:
    """Give every original the shared rule onboard has for it, *planned*, as
    the file has it, or say what is wrong with it. The plan only says which
    two to compare: where it is wrong, they do not answer the same."""
    named, used = defaultdict(list), set()
    for i, new in enumerate(shared.alerts):
        named[new.rule["alert"]].append((i, new))
    for row in rows:
        ns, tenant = row.namespace, tenant_of(row.namespace)
        if ns not in shared.tenants:
            row.different.append(f"`{ns}` is not in {ENROLLED}: no shared rule answers for it")
            continue
        if shared.tenants[ns] != tenant:
            row.different.append(f"`{ns}` is listed as the tenant {shared.tenants[ns]!r}, and belongs to "
                                 f"{tenant!r}" + ("" if tenant == ns else " in conf.d"))
        row.install = shared.installs[ns]
        mine = planned.get(id(row.source))
        others = [p.rule for p in planned.values() if mine is None or p.rule != mine.rule]
        found = []
        for place, (i, new) in enumerate(named[row.alert]):
            if ns in new.namespaces and new.rule not in others:
                said = _differences(row, new, tenant or "", shared.installs[ns])
                # Two groups may have it in the same words: its timing tells them apart.
                found.append((mine is None or new.rule != mine.rule, len(said),
                              mine is None or place != mine.place, i, new, said))
        if not found:
            row.different.append("no shared rule of this name answers for the namespace")
            continue
        *_, i, row.new, said = min(found, key=lambda x: x[:4])
        used.add((ns, i))
        row.different += said
    about = {row.namespace for row in rows}
    for ns in sorted(set(shared.tenants) - about):
        out.different.append(f"{ENROLLED} lists `{ns}`, which no original rule to replace is about")
    for i, new in enumerate(shared.alerts):
        extra = sorted(ns for ns in new.namespaces & about if (ns, i) not in used)
        if extra:
            out.different.append(f"the shared {new.rule['alert']} answers for {', '.join(extra)}, "
                                 "which has no such rule of its own")


def _of_report(row: dict) -> "tuple[str, ...]":
    """What tells a kept rule from the others. Of the source only the file's
    name: onboard may have been given the path from another directory."""
    return (row["alert"], row["expr"].replace("\r\n", "\n").strip(), row["namespace"],
            PureWindowsPath(row["source"]).name)    # which takes either slash


def _check_written(sources: "list[Source]", records: "list[str]",
                   tenant_of: "Callable[[str], str | None]", groups: "list[dict]",
                   report: "list[dict]", out: Result) -> "dict[int, _Planned]":
    """The files against what onboard writes from the originals today;
    → {id(original): the shared rule it has for it}."""
    plan = _rule_share.plan(sources, records, tenant_of)
    (read,) = _lib_consumer_read.prometheus_rule_text_results(
        [("shared-rules.yaml", _rule_share.render(plan) if plan.kinds else "groups: []\n")])
    for what, now, then in (
            ("shared-rules.yaml", read.groups, groups),
            ("shared-rules.csv", _rule_share.rows(plan), report)):
        names = sorted({n for n, _ in _entries(now) ^ _entries(then)})
        if names:
            some = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
            out.different.append(f"{what} is not what onboard --share-rules writes from these rules: "
                                 f"{some}. Run it again with the same inputs")
    alerts = [r for g in read.groups for r in g.get("rules") or [] if "alert" in r]
    planned, places = {}, Counter()
    for kind, rule in zip((k for of in _rule_share.by_timing(plan).values() for k in of), alerts):
        for source in kind.copies:
            planned[id(source)] = _Planned(rule, places[rule["alert"]])
        places[rule["alert"]] += 1
    return planned


def _entries(of: "list[dict]") -> "set[tuple[str, str]]":
    """{(what to call it, all it says)} of a rule file's groups or a report's
    rows, without their order but for the rules of one group and name."""
    out, seen = set(), Counter()
    for x in of:
        if "result" in x:
            says = {k: "" if v is None else str(v).replace("\r\n", "\n") for k, v in x.items()}
            says["source"] = _of_report(says)[-1]
            entries = [(x["alert"], says)]
        else:
            group = {k: v for k, v in x.items() if k != "rules"}
            # A record is read by the rules after it: one moved is another group.
            group["order"] = [name for name, _ in itertools.groupby(r.get("record") or "" for r in x["rules"])]
            entries = [(f"group {x['name']}", group)]
            entries += [(r.get("alert") or r.get("record"), {**r, "group": x["name"]}) for r in x["rules"]]
        for name, says in entries:
            text = repr(_rule_share._ordered(says))
            seen[(name, text)] += 1
            out.add((name, f"{text}#{seen[(name, text)]}"))
    return out


def _to_replace(sources: "list[Source]", report: "list[dict]", out: Result) -> "list[Row]":
    """The originals the report does not keep."""
    kept = Counter(_of_report(r) for r in report if r["result"] == KEPT)
    rows, seen = [], set()
    for s in sources:
        namespace, why = _namespace_of(s.alert)
        name = _of_report({"alert": s.alert.name, "expr": str(s.alert.rule.get("expr")),
                           "source": s.alert.source,
                           "namespace": namespace or ", ".join(sorted(s.alert.tenants or ()))})
        if kept[name]:
            kept[name] -= 1
            out.kept += 1
            continue
        twice = (namespace, encode_json(s.alert.rule), repr(_timing(s.group)))
        if namespace and twice in seen:
            continue    # the very same alert again: to Alertmanager, they are one
        seen.add(twice)
        row = Row(s, namespace or "")
        if namespace is None:
            row.different.append(f"neither shared nor listed as kept, and it {why}")
        rows.append(row)
    lost = sorted({name for (name, *_), n in kept.items() if n > 0})
    if lost:
        raise CannotVerify(f"the report keeps {', '.join(lost)}, which the original rules do not have: "
                           "give the files the shared rules were made from")
    return rows


# ---- what is run ----

class _Run:
    """One promtool test: the rules, the data on a line of minutes, and what
    is asked when."""

    def __init__(self, where: str) -> None:
        self.where = where

    @functools.cached_property
    def promtool(self) -> "_lib_engine.Located":
        found = _lib_engine.locate("promtool")
        if isinstance(found, _lib_engine.NoVerdict):
            raise CannotVerify(found.message())
        return found

    def ask(self, name: str, groups: "list[dict]", series: "list[tuple[dict, str]]",
            queries: "list[tuple[str, int]]", step: int = 1
            ) -> "tuple[dict[tuple[str, int], list[tuple[dict, float]]], list[tuple[str, int, str]]]":
        """({(query, minute): [(labels, value)]}, [(rule, minute, error)])."""
        with tempfile.TemporaryDirectory(prefix=name, dir=self.where) as work:
            return self._ask(Path(work), name, groups, series, queries, step)

    def _ask(self, work: Path, name: str, groups: "list[dict]", series: "list[tuple[dict, str]]",
             queries: "list[tuple[str, int]]", step: int
             ) -> "tuple[dict[tuple[str, int], list[tuple[dict, float]]], list[tuple[str, int, str]]]":
        loaded = {"name": "verify-loaded", "rules": [{"record": "verify:loaded", "expr": "vector(1)"}]}
        groups = [*groups, loaded]
        # An empty answer is no failure, so nothing says it was asked: this does.
        queries = [*queries, ("verify:loaded", 0)]
        (work / "rules.json").write_text(encode_json({"groups": groups}), encoding="utf-8", newline="\n")
        (work / "test.json").write_text(encode_json({
            "rule_files": ["rules.json"], "evaluation_interval": f"{step}m",
            "group_eval_order": [g["name"] for g in groups],
            "tests": [{"name": name, "interval": "1m", "start_timestamp": _BEGINS,
                       "input_series": [{"series": _selector(labels), "values": values}
                                        for labels, values in series],
                       "promql_expr_test": [{"expr": q, "eval_time": f"{at}m", "exp_samples": []}
                                            for q, at in queries]}]}), encoding="utf-8", newline="\n")
        ran = _lib_engine.run(self.promtool, "test-rules-read",
                              ["test", "rules", "--junit", "junit.xml", "test.json"],
                              cwd=str(work), timeout=_TIMEOUT, no_stdin=True,
                              expect={"junit": str(work / "junit.xml"), "cases": [name]})
        if isinstance(ran, _lib_engine.NoVerdict):
            raise _NotRun(ran.message())
        answers, errors = {}, []
        for text in ran.data[name]:
            error = re.match(r'\s*rule: (\S+), time: (\S+), err: (.*)', text, re.S)
            asked = re.match(r'\s*expr: ("(?:\\.|[^"\\])*"), time: (\S+),.*?\n\s*got:(.*)', text, re.S)
            if error:
                # an error's time counts from 1970, a query's from the run's start
                errors.append((error[1], _minute(error[2]) - _BEGINS // 60, " ".join(error[3].split())))
            elif asked:
                answers[(_plain(asked[1]), _minute(asked[2]))] = _printed(asked[3])
            else:
                raise _NotRun(f"promtool could not run the comparison: {' '.join(text.split())[:300]}")
        if any("too many samples" in text for _, _, text in errors):
            raise _NotRun("it reads more samples at once than promtool's tests allow (10,000)", fewer=True)
        if not errors and ("verify:loaded", 0) not in answers:
            raise CannotVerify("promtool did not load the rules it was given")
        return answers, errors


_QUOTED = r'"(?:\\.|[^"\\])*"'
_LABEL_SET = re.compile(rf'\s*\{{((?:{_QUOTED}|[^"{{}}])*)\}} ([-+]?(?:NaN|Inf|[\d.]+(?:[eE][-+]?\d+)?))(?:,(?=\s)|\s*$)')


def _plain(x: str) -> str:
    """What promtool printed, out of its quotes if it has them."""
    try:
        return json.loads(x, strict=False) if x.startswith('"') else x
    except ValueError:    # one of Go's own escapes: as it is printed
        return x[1:-1]


def _printed(text: str) -> "list[tuple[dict, float]]":
    """promtool's `{label="value", ...} value, ...`. A label's value may hold
    a brace, a quote or a comma; what does not read to its end is no answer."""
    out, at = [], 0
    while text[at:].strip() not in ("", "nil"):
        sample = _LABEL_SET.match(text, at)
        if sample is None:
            raise _NotRun(f"promtool's answer does not read: {' '.join(text[at:].split())[:300]}")
        out.append(({_plain(k): _plain(v) for k, v in re.findall(rf"({_QUOTED}|\w+)=({_QUOTED})", sample[1])},
                    float(sample[2])))
        at = sample.end()
    return out


def _minute(text: str) -> int:
    return int(_seconds(text) // 60)


def _quoted(value: str) -> str:
    return encode_json(value)


def _selector(labels: "dict[str, str]") -> str:
    return "{" + ",".join(f"{_quoted(k) if k != '__name__' else k}={_quoted(v)}"
                          for k, v in labels.items()) + "}"


class _Served(NamedTuple):
    """What the exporter serves from conf.d, as ``served`` gives it: the
    tenants' ``migrated`` thresholds and their namespaces."""
    thresholds: "list[tuple[dict, float]]"
    namespaces: "list[dict]"
    off: "set[tuple[str, str]]" = frozenset()   # (tenant, metric) that conf.d says `disable` of

    def only(self, tenants: "set[str]", metrics: "set[str]") -> "_Served":
        """What one run needs: every series is in memory for all its minutes."""
        return _Served([t for t in self.thresholds if t[0].get("tenant") in tenants
                        and t[0].get("metric") in metrics],
                       [n for n in self.namespaces if n["tenant"] in tenants])

    def series(self, minutes: int) -> "list[tuple[dict, str]]":
        return [(labels, f"{value!r}+0x{minutes}") for labels, value in
                [*self.thresholds, *((n, 1.0) for n in self.namespaces)]]


#: (minute, what the exporter is doing then): it stops after minute 10.
_PHASES = ((10, "conf.d says"), (30, "with the exporter just gone it is"),
           (80, "with the exporter gone for over an hour it is"))


def _check_thresholds(run: _Run, rows: "list[Row]", shared: Shared, served: _Served,
                      out: Result) -> None:
    """Every threshold of every tenant, against the original rule's number."""
    rows = [r for r in rows if r.new and r.new.thresholds]
    if not rows:
        return
    tenants = sorted({shared.tenants[r.namespace] for r in rows})
    half = max(1, _AT_ONCE // 2)
    parts = [set(tenants[i:i + half]) for i in range(0, len(tenants), half)]
    # Every two parts together once: a tenant that gets another's number has
    # to be seen beside each of the others.
    for some in [a | b for a, b in itertools.combinations(parts, 2)] or parts:
        asked = [r for r in rows if shared.tenants[r.namespace] in some and not r.different]
        if asked:
            _check_some(run, asked, some, shared, served, out)


def _check_some(run: _Run, rows: "list[Row]", tenants: "set[str]", shared: Shared, served: _Served,
                out: Result) -> None:
    names = sorted({n for r in rows for n in r.new.thresholds})
    groups = [{"name": "thresholds", "rules": [
        *(r for r in shared.enrolled if (r.get("labels") or {}).get("tenant") in tenants),
        *(shared.records[n] for n in names if n in shared.records)]}]
    answers, errors = run.ask("thresholds", groups,
                              served.only(tenants, {n[len(_RECORD_PREFIX):] for n in names}).series(10),
                              [(n, at) for n in names for at, _ in _PHASES], step=5)
    for name, _, error in errors:
        out.different.append(f"{name} fails: {error}")
    if errors:
        return
    for row in rows:
        number, tenant = _number(row.source.alert), shared.tenants[row.namespace]
        if number is None:
            _once(row.why, "its threshold is not one number to compare with")
            continue
        if any((tenant, n[len(_RECORD_PREFIX):]) in served.off for n in row.new.thresholds):
            _once(row.why, "conf.d switches it off for this tenant")
            continue
        for name in row.new.thresholds:
            for at, when in _PHASES:
                got = [v for labels, v in answers.get((name, at), ()) if labels.get("tenant") == tenant]
                if got != [number]:
                    row.different.append(f"its threshold is {number:g}; {when} "
                                         + (", ".join(f"{v:g}" for v in got) or "nothing"))
                    if not got and at == _PHASES[0][0]:
                        _once(out.risks, "a threshold conf.d says nothing of is not in it, or its tenant has "
                                         "more than max_metrics_per_tenant allows; `guard defaults-impact` "
                                         "tells which")


class _Slot(NamedTuple):
    at: int
    minutes: int                         # with data
    until: int                           # the next one starts
    cases: "dict[str, dict]"             # namespace → its case
    alone: bool                          # nobody else has data


def _chosen(cases: "list[dict]") -> "list[dict]":
    """The cases tried: each side of an `or` at least once, then the nearest."""
    fires = [c for c in cases if c["want"] == "fire"]
    first = list({c["branch"]: c for c in reversed(fires) if c["branch"] != "?"}.values())
    fires = (first + [c for c in fires if c not in first])[:max(_FIRES, len(first))]
    quiet = [c for c in cases if c["want"] == "quiet"]
    return (fires + [c for c in quiet if _has_data(c)][:_QUIETS]
            + [c for c in quiet if not _has_data(c)][:1])


def _with_others(cases: "list[dict]", beside: "list[dict[str, str]]") -> "list[dict]":
    """*cases*, and some of them again with data on *beside*, the listed series
    that only the shared rule reads, once far up and once at 0. The original
    cannot tell, so the shared rule must not either."""
    if not beside:
        return cases
    first = {(c["want"], _has_data(c)): c for c in reversed(cases)}
    return cases + [{**c, "series": c["series"] + [{"labels": labels, **gen} for labels in beside]}
                    for (want, data), c in first.items() if want == "fire" or data
                    for gen in ({"kind": "slope", "v": 1e6}, {"kind": "const", "v": 0.0})]


def _samples(s: dict, minutes: int, at: int) -> str:
    kind, v = s["kind"], float(s["v"])
    if kind == "slope":
        return f"0{'-' if v < 0 else '+'}{abs(v)!r}x{minutes - 1}"
    if kind == "toggle":
        step = max(1, int(s.get("w", 1) // max(1.0, v))) if v else minutes
        return " ".join(str(m // step % 2) for m in range(minutes))
    if kind == "clock":    # a time *v* seconds ago, and as long ago in every minute
        return f"{_BEGINS + at * 60 - v!r}+60x{minutes - 1}"
    if kind == "stuck":    # the same time all along: *v* seconds ago when the run is asked
        return f"{_BEGINS + (at + minutes - 1) * 60 - v!r}+0x{minutes - 1}"
    return f"{v!r}+0x{minutes - 1}"


def _series_of(slots: "list[_Slot]") -> "list[tuple[dict, str]]":
    """Every slot's data, one line per series. The first namespace's goes to
    one that is not enrolled, too, unless it has to be the only one."""
    parts, names = defaultdict(list), {}
    for slot in slots:
        cases = [s for c in slot.cases.values() for s in c["series"]]
        if not slot.alone:
            first = next(iter(slot.cases.values()))["series"]
            cases += [{**s, "labels": {**s["labels"], LABEL: _STRANGER}} for s in first]
        for s in cases:
            name = _selector(dict(sorted(s["labels"].items())))
            names[name] = s["labels"]
            parts[name].append((slot, _samples(s, slot.minutes, slot.at)))
    out = []
    for name, of in parts.items():
        at, text = 0, []
        for slot, values in of:
            if slot.at > at:
                if at:
                    text.append("stale")
                    at += 1
                if slot.at > at:
                    text.append(f"_x{slot.at - at}")
            text.append(values)
            at = slot.at + slot.minutes
        out.append((names[name], " ".join([*text, "stale"])))
    return out


def _held(rule: dict) -> "dict[str, str]":
    """How long *rule* waits and stays, in the run."""
    return {k: f"{min(_seconds(rule[k]), _LONGEST_FOR):g}s" for k in ("for", "keep_firing_for") if rule.get(k)}


def _rules_of(rows: "list[Row]", everyone: "list[Row]", new: New, shared: Shared) -> "list[dict]":
    """The originals *rows*, the shared rule and what compares them, with
    *everyone* enrolled."""
    mine = {r.namespace: shared.tenants[r.namespace] for r in everyone}
    first = [r for r in shared.enrolled if (r.get("labels") or {}).get(LABEL) in mine]
    first += [r for n, r in shared.records.items() if n in new.reads]
    olds, compare = [], []
    for row in rows:
        ns, rule = row.namespace, row.source.alert.rule
        labels = {k: str(v) for k, v in (rule.get("labels") or {}).items()}
        olds += [{"alert": _TESTED, "expr": str(rule["expr"]), "labels": {**labels, _SRC: "old", _NS: ns},
                  **_held(rule)},
                 {"record": "verify:old", "expr": str(rule["expr"]), "labels": {_NS: ns}}]
        # The data's own `tenant` is OWN_TENANT in the shared rule. One the
        # original writes itself covers it, in the original only.
        covered = "tenant" in labels
        apart = ", ".join(["alertname", _SRC, _NS, LABEL, "tenant", INSTALL, MIGRATED_LABEL] + [OWN_TENANT] * covered)
        own = (lambda v: v) if covered else (
            lambda v: f'label_replace(label_replace({v}, "{OWN_TENANT}", "$1", "tenant", "(.+)"), '
                      '"tenant", "", "", "")')
        is_ns = f'{LABEL}=~"|{re.escape(ns)}"'.replace("\\", "\\\\")
        was = own(f'ALERTS{{{_SRC}="old",{_NS}="{ns}",{is_ns}}}')
        now = f'ALERTS{{{_SRC}="new",{LABEL}="{ns}",tenant="{mine[ns]}"}}'
        said = {"missing": f"count({was} unless ignoring({apart}) {now})",
                "extra": f"count({now} unless ignoring({apart}) {was})"}
        if not covered:
            a = own(f'verify:old{{{_NS}="{ns}",{is_ns}}}')
            b = f'verify:new{{{LABEL}="{ns}"}}'
            said["value"] = (f"count(abs({a} - ignoring({apart}) {b}) "
                             f"> ignoring({apart}) (1e-9 * abs({b}) + 1e-12))")
        compare += [{"record": "verify:diff", "expr": e, "labels": {_NS: ns, _WHAT: what}}
                    for what, e in said.items()]
    others = " unless ".join([f'ALERTS{{{_SRC}="new"}}', *(
        f'ALERTS{{{_SRC}="new",{LABEL}="{ns}",tenant="{t}"}}' for ns, t in mine.items())])
    compare.append({"record": "verify:diff", "expr": f"count({others})",
                    "labels": {_NS: "", _WHAT: "stray"}})
    news = [{"alert": _TESTED, "expr": str(new.rule["expr"]),
             "labels": {**{k: str(v) for k, v in (new.rule.get("labels") or {}).items()}, _SRC: "new"},
             **_held(new.rule)},
            {"record": "verify:new", "expr": str(new.rule["expr"])}]
    return [{"name": n, "rules": rules} for n, rules in
            (("first", first), ("old", olds), ("new", news), ("compare", compare)) if rules]


def _sides(rows: "list[Row]", answers: "list[dict]") -> "list[dict]":
    """What each side of an `or` has in the originals' data."""
    return [{"record": "verify:side", "expr": f"count({b['expr']})", "labels": {_NS: r.namespace, _WHAT: b["id"]}}
            for r, a in zip(rows, answers) if len(a["branches"]) > 1 for b in a["branches"]]


_OLD = f'count by ({_NS}, alertstate) (ALERTS{{{_SRC}="old"}})'
_NEW = (f'ALERTS{{{_SRC}="new"}}', "verify:new")
_SIDE = "verify:side"
_SAYS = {"missing": "the shared rule does not raise an alert the original raises",
         "extra": "the shared rule raises an alert the original does not",
         "value": "the shared rule's `$value` is not the original's"}


def _diff_query(slot: _Slot) -> "tuple[str, int]":
    return (f"sum by ({_NS}, {_WHAT}) (count_over_time(verify:diff[{slot.until - slot.at}m]))",
            slot.until - 1)


def _states(answers: dict, query: str, slot: _Slot, label: str) -> "dict[str, dict[str, float]]":
    """{namespace: {state: how many of its alerts}} at the end of *slot*."""
    out = defaultdict(dict)
    for labels, n in answers.get((query, slot.at + slot.minutes - 1), ()):
        out[labels.get(label, "")][labels["alertstate"]] = n
    return out


def _all_it_says(answers: dict, slot: _Slot) -> "dict[str, list[tuple[list, float]]]":
    """{namespace: the shared rule's alerts and values, with every label}."""
    out = defaultdict(list)
    for q in _NEW:
        for labels, v in answers.get((q, slot.at + slot.minutes - 1), ()):
            out[labels.get(LABEL, "")].append((sorted(labels.items()), v))
    return {ns: sorted(of, key=lambda x: x[0]) for ns, of in out.items()}


def _spans(rule: dict, window: float) -> "tuple[int, int]":
    """(minutes a case has data, minutes to the next one): long enough to
    fire, and far enough apart that none is still seen in the next."""
    wait, stay = (min(_seconds(rule.get(k)), _LONGEST_FOR) / 60 for k in ("for", "keep_firing_for"))
    minutes = math.ceil(wait + window + 4)
    return minutes, minutes + math.ceil(window + stay) + 2


def _fewer(cases: "list[dict]", n: int) -> "list[dict]":
    """*n* of *cases*, those that fire and those that do not in turn."""
    if len(cases) <= n:
        return cases
    fires = [c for c in cases if c["want"] == "fire"]
    quiet = sorted((c for c in cases if c["want"] != "fire"), key=lambda c: not _has_data(c))
    turn = [c for i in range(len(cases)) for of in (fires, quiet) for c in of[i:i + 1]]
    return turn[:n]


def _slots(rows: "list[Row]", each: "list[dict[str, dict]]", window: float, alone: bool) -> "list[_Slot]":
    """*each*, {namespace: its case}, one after another."""
    minutes, step = _spans(rows[0].source.alert.rule, window)
    return [_Slot(i * step, minutes, (i + 1) * step, of, alone) for i, of in enumerate(each)]


class _Tried(NamedTuple):
    slots: "list[_Slot]"            # those that ran
    got: dict
    refused: "dict[str, str]"       # namespace → why Prometheus refused data of its
    fault: str                      # what fails in the shared rule alone


def _try(run: _Run, rules: "list[dict]", slots: "list[_Slot]", served: _Served,
         apart: bool) -> _Tried:
    """Run *slots*, without those an original fails on: such data says
    nothing about the shared rule. Data only the shared one fails on does.
    *apart*: everything the shared rule says is asked for, to hold two runs together."""
    refused: "dict[str, str]" = {}
    for _ in range(_RETRIES):
        if not slots:
            break
        ends = [(s, s.at + s.minutes - 1) for s in slots]
        asked = [q for s, at in ends for q in ((_OLD, at), (_SIDE, at), _diff_query(s),
                                              *((n, at) for n in _NEW if apart))]
        got, errors = run.ask("rule", rules, [*_series_of(slots), *served.series(slots[-1].until)],
                              asked)
        if not errors:
            return _Tried(slots, got, refused, "")
        bad = set()
        for s in slots:
            names = {name for name, at, _ in errors if s.at <= at < s.until}
            if "verify:new" in names and "verify:old" not in names:
                return _Tried([], {}, refused, next(e for n, at, e in errors if n == "verify:new"
                                                    and s.at <= at < s.until))
            if names:
                bad.add(s.at)
        for s in slots:
            if s.at in bad:
                refused.update({ns: errors[0][2] for ns in s.cases})
        if not bad:
            raise _NotRun(f"promtool could not run the comparison: {errors[0][2]}")
        slots = [s for s in slots if s.at not in bad]
    return _Tried([], {}, refused, "")


def _try_rule(run: _Run, rows: "list[Row]", answers: "list[dict]", shared: Shared,
              served: _Served) -> "list[str]":
    """Try *rows*, the originals one shared rule stands for, on their cases;
    → what is wrong with the shared rule itself."""
    new = rows[0].new
    cases = {r.namespace: _with_others(_chosen(a["cases"]), a["beside"]) for r, a in zip(rows, answers)}
    window = max(a["window"] for a in answers)
    # An original with no condition on the namespace reads everyone's data:
    # it is judged while the others have none, and the shared rule's answer
    # must then be the same with everyone's.
    loose = any(_rule_checkup.unscoped_metrics(r.source.alert.tree, LABEL) for r in rows)
    _, step = _spans(rows[0].source.alert.rule, window)
    most = max(3, _MINUTES // step)
    if min(most, max(map(len, cases.values()))) * step > _MOST_MINUTES:
        raise _NotRun(f"it looks back {window / 60:g} hours: too long a run for the data it takes")
    cases = {ns: _fewer(c, most) for ns, c in cases.items()}
    told = [ns for ns, c in cases.items() if c]
    # Everyone's at once, and not the same one: reading another's data shows.
    together = [{ns: cases[ns][(i + t * (len(cases[ns]) // 2) + t // 2) % len(cases[ns])]
                 for t, ns in enumerate(told)}
                for i in range(max((len(cases[ns]) for ns in told), default=0))]

    def tried_on(of: "list[tuple[Row, dict]]", each: "list[dict[str, dict]]", alone: bool,
                 only: "tuple[str, ...]" = ("first", "old", "new", "compare", "sides")) -> _Tried:
        mine = [r for r, _ in of]
        rules = [*_rules_of(mine, rows, new, shared), {"name": "sides", "rules": _sides(mine, [a for _, a in of])}]
        return _try(run, [g for g in rules if g["rules"] and g["name"] in only],
                    _slots(mine, each, window, alone), served, loose)

    served = served.only({shared.tenants[r.namespace] for r in rows},
                         {n[len(_RECORD_PREFIX):] for n in new.thresholds})
    pairs = list(zip(rows, answers))
    if loose:
        # A run each: an original is evaluated on its own data only, not in
        # every minute of everyone's.
        own = {r.namespace: tried_on([(r, a)], [{r.namespace: c} for c in cases[r.namespace]], True)
               for r, a in pairs}
        both = tried_on(pairs, together, False, ("first", "new"))
        tried = [*own.values(), both]
    else:
        tried = [tried_on(pairs, together, False)]
        own = dict.fromkeys(cases, tried[0])
    faults = [f"the shared {new.rule['alert']} fails where the original does not: {t.fault}"
              for t in tried if t.fault]
    if faults:
        for row in rows:
            row.why.append("the shared rule fails on its data")
        return faults[:1]
    found = []
    for of, t in ([([r], own[r.namespace]) for r in rows] if loose else [(rows, tried[0])]):
        for text in _read(of, t):
            _once(found, text)
    if loose:
        _read_together(rows, own, both)
    for row, a in zip(rows, answers):
        ns = row.namespace
        fired = _sides_fired(own[ns], ns)
        row.assumed = a["synth"]
        if row.listed != {"fire", "quiet"}:
            row.assumed = row.assumed + sorted({x for c in cases[ns] for x in c["extra"]})
        row.partly = a["partly"]
        row.untested = [b["expr"] for b in a["branches"] if b["id"] not in fired] \
            if row.fired and len(a["branches"]) > 1 else []
        if row.fired and row.quiet:
            continue
        row.why += ["no data was there and kept it quiet" if row.fired else "no data made it fire",
                    *a["why"], *(f"the series list has none for {x}" for x in a["no_data"])]
        if ns in own[ns].refused:
            row.why.append(f"Prometheus cannot run it on data worked out for it: {own[ns].refused[ns]}")
    return found


def _try_batch(run: _Run, rows: "list[Row]", answers: "list[dict]", shared: Shared,
               served: _Served) -> "tuple[list[str], int]":
    """``_try_rule``, in smaller runs where one is too much; what cannot be
    run is not proved, and stops no other. → (what is wrong, rules run)."""
    try:
        return _try_rule(run, rows, answers, shared, served), len(rows)
    except _NotRun as e:
        if e.fewer and len(rows) > 1:
            half = (len(rows) + 1) // 2
            parts = [_try_batch(run, rows[i], answers[i], shared, served)
                     for i in (slice(half), slice(half, None))]
            return [x for found, _ in parts for x in found], sum(n for _, n in parts)
        for row in rows:
            row.why.append(str(e))
        return [], 0


def _answer(run: _Run, listed: "dict[str, list[dict[str, str]]]", shared: Shared, served: _Served,
            rows: "list[Row]") -> "tuple[list[str], int]":
    """Work out data for *rows* and try them: what they need is let go after."""
    answers = _lib_consumer_read.promql_cases(
        LABEL, [s for r in rows for s in listed.get(r.namespace, ())],
        [(str(r.source.alert.rule["expr"]), r.namespace, str(r.new.rule["expr"])) for r in rows], synth=True)
    return _try_batch(run, rows, answers, shared, served)


def _sides_fired(tried: _Tried, ns: str) -> "set[str]":
    """The sides of an `or` that made *ns*'s original fire alone: it did, and
    no other had data. What the case was made for says nothing of it."""
    out = set()
    for s in tried.slots:
        sides = [labels.get(_WHAT, "") for labels, _ in tried.got.get((_SIDE, s.at + s.minutes - 1), ())
                 if labels[_NS] == ns]
        if ns in s.cases and len(sides) == 1 and "firing" in _states(tried.got, _OLD, s, _NS)[ns]:
            out.update(sides)
    return out


def _read(rows: "list[Row]", tried: _Tried) -> "list[str]":
    """What the originals did, and where the shared rule did something else."""
    found = []
    for s in tried.slots:
        old = _states(tried.got, _OLD, s, _NS)
        diffs = {(d.get(_NS, ""), d[_WHAT]) for d, _ in tried.got.get(_diff_query(s), ())}
        if ("", "stray") in diffs:
            _once(found, f"the shared {rows[0].new.rule['alert']} raises an alert for a namespace or "
                         "tenant that is not its own")
        for row in rows:
            ns, case = row.namespace, s.cases.get(row.namespace)
            for what, said in _SAYS.items():
                if (ns, what) in diffs:
                    _once(row.different, said)
            if case is not None:
                row.fired |= case["want"] == "fire" and "firing" in old[ns]
                row.quiet |= case["want"] == "quiet" and _has_data(case) and not old[ns]
                if not case["extra"] and (case["want"] == "fire" and "firing" in old[ns]
                                          or case["want"] == "quiet" and _has_data(case) and not old[ns]):
                    row.listed.add(case["want"])
    return found


def _has_data(case: dict) -> bool:
    return bool(case["series"]) and not case["absent"]


def _read_together(rows: "list[Row]", own: "dict[str, _Tried]", together: _Tried) -> None:
    """The shared rule on one tenant's data, and on the same with the others'."""
    was = {(ns, id(c)): _all_it_says(t.got, s).get(ns, []) for ns, t in own.items() for s in t.slots
           for c in s.cases.values()}
    for s in together.slots:
        now = _all_it_says(together.got, s)
        for row in rows:
            key = (row.namespace, id(s.cases.get(row.namespace)))
            if key in was and not _same(was[key], now.get(row.namespace, [])):
                _once(row.different, "what the shared rule says depends on other tenants' data")
        if now.keys() - {row.namespace for row in rows}:
            _once(rows[0].different, "the shared rule raises an alert for a namespace that is not enrolled")


def _same(a: "list[tuple[list, float]]", b: "list[tuple[list, float]]") -> bool:
    return [x for x, _ in a] == [x for x, _ in b] and all(
        v == w or math.isnan(v) and math.isnan(w) or math.isclose(v, w, rel_tol=1e-9, abs_tol=1e-12)
        for (_, v), (_, w) in zip(a, b))


def _once(to: "list[str]", text: str) -> None:
    if text not in to:
        to.append(text)


def _batches(rows: "list[Row]") -> "list[list[Row]]":
    """*rows* in runs of about ``_TOGETHER``, none of them a lone one."""
    n = max(1, math.ceil(len(rows) / _TOGETHER))
    if len(rows) // n < 2:
        n = max(1, len(rows) // 2)
    return [rows[i::n] for i in range(n)]


# ---- what the reader is told besides ----

def _risks(shared: Shared, rows: "list[Row]") -> "list[str]":
    out, seen = [], set()
    for row in rows:
        if row.new is None or id(row.new) in seen:
            continue
        seen.add(id(row.new))
        alert, name = row.source.alert, row.alert
        fragile = _rule_checkup.fragile_matchings(alert.tree)
        if fragile:
            out.append(f"{name}: if one tenant has two series for one match of {', '.join(fragile)}, "
                       "the rule fails for every tenant")
        if any(n["kind"] == "selector" and not n["name"]
               for n in _lib_consumer_read.shape_nodes(alert.tree)):
            out.append(f"{name}: picks metrics by a pattern on their name; if one tenant has two that "
                       "differ in nothing else, the rule fails for every tenant")
        texts = " ".join(str(v) for k in ("labels", "annotations") for v in (alert.rule.get(k) or {}).values())
        if "__name__" in texts:
            out.append(f"{name}: its text reads `__name__`, which the shared rule may not have")
        if re.search(r"\{\{-?\s*(range\s[^}]*)?(\$labels|\$?\.Labels)\s*-?\}\}", texts):
            out.append(f"{name}: its text prints every label, and the shared rule has more")
    same = defaultdict(list)
    for new in shared.alerts:
        labels = frozenset((k, str(v)) for k, v in (new.rule.get("labels") or {}).items())
        for ns in new.namespaces:
            same[(new.rule["alert"], labels, ns)].append(new)
    for name in sorted({name for (name, _, _), of in same.items() if len(of) > 1}):
        out.append(f"{name}: a namespace has more than one shared alert of this name with the same "
                   "labels; Alertmanager takes them for one where their data has the same labels too")
    return out


def tenants_own(series: "list[dict[str, str]]") -> "list[dict[str, str]]":
    """*series* without what the shared rules themselves record, which is
    there for a tenant that has nothing else."""
    return [s for s in series if not s.get("__name__", "").startswith("migrated:")]


def _metrics_read(rows: "list[Row]") -> "set[str] | None":
    """The metrics the originals and their shared rules name; None: one
    picks them by a pattern, so every metric counts."""
    out: "set[str]" = set()
    for tree in {id(t): t for r in rows if r.new for t in (r.source.alert.tree, r.new.tree)}.values():
        for node in _lib_consumer_read.shape_nodes(tree):
            if node["kind"] == "selector":
                names = _lib_consumer_read.shape_metric_names(node)
                if not names:
                    return None
                out.update(names)
    return out


def _listed(series: "Iterable[list[dict[str, str]]]", rows: "list[Row]", out: Result
            ) -> "dict[str, list[dict[str, str]]]":
    """{namespace: its series} of *rows*' namespaces. Of a metric no rule
    reads, one: a series made up for a metric that is not there takes its
    ``pod`` and the like from the metric nearest in name. A condition that
    only another of its series meets makes the rule unproved, never proved.
    Each text is kept once: a fleet repeats them."""
    names, found = _metrics_read(rows), {}
    wanted = {r.namespace for r in rows}
    for part in series:
        first: "dict[tuple, dict[str, str]]" = {}
        for s in tenants_own(part):
            out.series += 1
            ns, name = s.get(LABEL), s.get("__name__")
            if ns not in wanted:
                continue
            kept = {sys.intern(k): sys.intern(v) for k, v in s.items()}
            if names is None or name in names:
                found.setdefault(ns, []).append(kept)
            elif (ns, name) not in first or sorted(kept.items()) < sorted(first[ns, name].items()):
                first[ns, name] = kept    # the first of them, as da-read takes
        for (ns, _), s in first.items():
            found.setdefault(ns, []).append(s)
    return found


def paired(sources: "list[Source]", groups: "list[dict]", report: "list[dict]",
           tenant_of: "Callable[[str], str | None]", records: "list[str]", out: Result) -> Shared:
    """Give *out* the originals to replace, each with its shared rule, and what
    reading the files says of them."""
    rows = out.rows = _to_replace(sources, report, out)
    planned = _check_written(sources, records, tenant_of, groups, report, out)
    shared = Shared(groups, out)
    _pair([r for r in rows if r.namespace], shared, tenant_of, planned, out)
    return shared


def verify(sources: "list[Source]", groups: "list[dict]", report: "list[dict]",
           series: "Iterable[list[dict[str, str]]]", tenant_of: "Callable[[str], str | None]",
           served: _Served, records: "list[str]",
           tell: "Callable[[int, int], None]" = lambda done, of: None) -> Result:
    """*sources*: the original alerts, *records* the recording rules of the
    same files; *groups* and *report*: what onboard
    wrote; *series*: the labels of the tenants' series, a namespace never in two parts;
    *served*: conf.d; *tell* is called with how many alerts are compared, of how many."""
    out = Result()
    shared = paired(sources, groups, report, tenant_of, records, out)
    rows = out.rows
    out.expected = [f"{r['alert']}: {part}" for r in report if r["result"] == SHARED
                    for part in re.split(r"; (?=if one tenant|a tenant has)", r["detail"]) if part.startswith("changed: ")]
    out.risks = _risks(shared, rows)
    listed = _listed(series, rows, out)
    with tempfile.TemporaryDirectory(prefix="verify-shared-rules-") as where:
        run = _Run(where)
        _check_thresholds(run, rows, shared, served, out)
        ready, nth = defaultdict(list), Counter()
        for row in rows:
            if row.new is not None and not row.different and not row.why:
                key = (id(row.new), row.namespace)
                ready[(id(row.new), nth[key])].append(row)    # one namespace once in a run
                nth[key] += 1
        batches = [b for of in ready.values() for b in _batches(of)]
        every = [r for b in batches for r in b]
        bare = sorted({r.namespace for r in every} - listed.keys())
        if bare:
            out.risks.append(f"no series is listed of {', '.join(bare)}: nothing of theirs was compared "
                             "on real labels; is the name right, and is it the right Prometheus?")
        ran = done = 0
        with ThreadPoolExecutor(max_workers=min(os.cpu_count() or 1, _MOST_JOBS)) as pool:
            for batch, (found, n) in zip(batches, pool.map(
                    functools.partial(_answer, run, listed, shared, served), batches)):
                out.different += found
                ran += n
                before, done = done, done + len(batch)
                if before * 50 // len(every) < done * 50 // len(every):    # at most 50 times
                    tell(done, len(every))
        if every and not ran:
            raise CannotVerify(next(x for r in every for x in r.why))
    out.different = list(dict.fromkeys(out.different))
    return out


def told(head: str, rows: "list[Row]", says: "Callable[[Row], list[str]]") -> "list[str]":
    """*rows* under *head*, those that say the same together."""
    if not rows:
        return []
    out, of = ["", f"{head} ({len(rows)}):"], defaultdict(list)
    for r in rows:
        of[(r.alert, tuple(_anyones(x, r) for x in says(r)))].append(r.namespace or "?")
    for (alert, said), names in of.items():
        some = ", ".join(sorted(names)[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        out.append(f"  {alert} [{some}]")
        out.extend(f"    {x}" for x in said)
    return out


def lines(result: Result) -> "list[str]":
    """The result as the summary prints it."""
    by = defaultdict(list)
    for r in result.rows:
        by[r.status].append(r)
    out = [f"Compared {len(result.rows)} original rule(s) with the shared ones: {len(by[PROVED])} proved, "
           f"{len(by[ASSUMED])} proved on assumed labels, {len(by[UNPROVED])} not proved, "
           f"{len(by[DIFFERENT])} different. {result.kept} kept as they are."
           + (f" {len(result.different)} more difference(s) in the shared files themselves."
              if result.different else ""),
           f"Series listed: {result.series}."]

    def part(*of: Any) -> None:
        out.extend(told(*of))

    if result.different:
        out += ["", f"DIFFERENT, in the shared file itself ({len(result.different)}):",
                *(f"  {x}" for x in result.different)]
    part("DIFFERENT", by[DIFFERENT], lambda r: r.different)
    part("NOT PROVED, never counted as the same", by[UNPROVED], lambda r: r.why)
    part("PROVED ON ASSUMED LABELS: confirm that these series look like this before switching",
         by[ASSUMED], lambda r: _label_names(r.assumed))
    part("An `or` with a side that never fired alone",
         [r for r in by[PROVED] + by[ASSUMED] if r.untested], lambda r: r.untested)
    part("Not every series was tried", [r for r in by[PROVED] + by[ASSUMED] if r.partly],
         lambda r: r.partly)
    for head, said in (("Expected differences", result.expected), ("To know before switching", result.risks)):
        if said:
            out += ["", f"{head} ({len(said)}):", *(f"  {x}" for x in said)]
    return out


def _label_names(series: "list[str]") -> "list[str]":
    """Made-up series as the reader checks them: each metric with its labels'
    names. The values are in the document."""
    out = defaultdict(set)
    for s in series:
        labels = dict(re.findall(r'(\w+)="((?:\\.|[^"\\])*)"', s))
        metric = labels.pop("__name__", "?")
        out[metric] |= labels.keys() - {"verify_series"}
    return [f"{metric}{{{', '.join(sorted(names))}}}" for metric, names in sorted(out.items())]


def _anyones(text: str, row: Row) -> str:
    """*text* without what is only this namespace's, so that equal ones show once."""
    if row.namespace:
        text = re.sub(rf"(?<![\w-]){re.escape(row.namespace)}(?![\w-])", "<namespace>", text)
    if row.install and row.install != row.namespace:
        text = re.sub(rf"(?<![\w-]){re.escape(row.install)}(?!\w)", "<install>", text)
    return text


def document(result: Result) -> dict:
    count = Counter(r.status for r in result.rows)
    return {"tool": "verify-shared-rules", "status": "different" if result.found else "ok",
            "summary": {**{s: count[s] for s in (PROVED, ASSUMED, UNPROVED, DIFFERENT)},
                        "kept": result.kept},
            "series": result.series,
            "different": result.different, "expected_differences": result.expected,
            "risks": result.risks, "rules": [r.document() for r in result.rows]}
