"""Whether the shared rules, running beside the originals in one Prometheus,
do what the originals do (ADR-112 §5, the last check before switching).

What ``verify-shared-rules --running`` decides. It asks that Prometheus what it
has loaded and what it has stored; nothing stays running and nothing is changed.

First what needs no alert to have fired: both sets are loaded as their files
have them and evaluate, and every tenant's threshold is there. An alert whose
threshold is missing counts as switched off, which looks like a quiet week.

Then what happened. ⛔ ``ALERTS`` only says WHEN to look. Two groups evaluate at
different moments, so the same rule fires on one side alone for several
evaluations when its data moves about the threshold; and the copies of a rule
that drops the namespace write one series between them. So for those times both
loaded expressions are evaluated again at the same instants, each tenant's
original by itself. What ``ALERTS`` is asked after that is whether the shared
rule, its condition being met, did raise the alert.

Compared is only the time the shared rule as loaded now ran for the namespace
(``RUNS``), with the threshold its original has.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import math
import re
from collections import Counter, defaultdict
from typing import Any, Callable, Iterable, NamedTuple

import _lib_consumer_read
from _grar_routes import MIGRATED_LABEL, MIGRATED_VALUE
from _lib_prometheus import (QueryError, label_value, prometheus_instant, prometheus_range, prometheus_rules,
                             row_samples, sample_timestamp, vector_sample)
from _rule_share import ENROLLED, INSTALL, LABEL, OWN_TENANT, RUNS, TENANTS, Plan, Source, _RECORD_PREFIX, version
from _rule_verify import DIFFERENT, New, Result, Row, Shared, _seconds, _Served, _short, paired, told

SAME, QUIET, SKIPPED = "same", "quiet", "not_compared"

#: Instants in one range query. Prometheus answers at most 11,000, and no more
#: samples than it is set to hold: a fleet reaches that first.
_STEPS = 2_000
#: The originals, one query each, sent side by side: half of what Prometheus
#: runs at once by default is left to others.
_SIDE_BY_SIDE = 8
#: So many times an alert of the original alone, each long enough for an
#: evaluation of the shared rule to see its condition, and one in ten of them
#: all, are no coincidence. Fewer are told of.
_SILENT = 3
#: Evaluations a period must have room for: the last two may not be stored yet.
_FEWEST = 4
#: Names in one matcher: a query is sent in a URL.
_NAMES = 50
_TIMEOUT_S = 120
_LOOKBACK_S = 300     # how long a plain selector finds a sample (Prometheus' default)
_TENANTS_OWN = "da_tenant_namespace"


class Running(Result):
    """What was found. *since*: how far back was asked for."""

    def __init__(self, since: float) -> None:
        super().__init__()
        self.since = since
        self.status: "dict[int, str]" = {}     # id(row) → SAME … SKIPPED
        self.covered: "dict[int, float]" = {}  # id(row) → seconds its shared rule ran

    def of(self, row: Row) -> str:
        return DIFFERENT if row.different else self.status.get(id(row), SKIPPED)


class _Fails(QueryError):
    """Prometheus cannot evaluate an expression. Where that is no finding
    about a rule, it ends the run as any query without an answer."""


class _Span(NamedTuple):
    """Instants at which both sides are evaluated."""
    start: float
    step: float
    n: int

    def at(self, k: int) -> float:
        return self.start + k * self.step

    def index(self, t: float) -> int:
        return round((t - self.start) / self.step)


def _value(row: "dict[str, Any]") -> float:
    value = vector_sample(row)
    if value is None:
        raise QueryError(f"a number was expected, and {row.get('metric')} has none")
    return value


class _Prometheus:
    """The Prometheus that runs both sets."""

    def __init__(self, url: str) -> None:
        self.url = url
        rows = self.now("vector(time())")
        if len(rows) != 1:
            raise QueryError(f"`vector(time())` has one value, and the answer {len(rows)}")
        self.time = _value(rows[0])

    def now(self, query: str) -> "list[dict[str, Any]]":
        return prometheus_instant(self.url, query, timeout=_TIMEOUT_S, complete=True)

    def over(self, query: str, span: _Span) -> "list[tuple[dict[str, str], dict[int, float]]]":
        """[(labels, {instant's number: value})]; one series may come in parts."""
        try:
            rows = prometheus_range(self.url, query, span.start, span.at(span.n - 1), span.step,
                                    timeout=_TIMEOUT_S, complete=True)
        except QueryError as e:
            said = e.answer or str(e)
            if span.n > 1 and ("too many samples" in said or "timed out" in said):
                half = span.n // 2
                rest = self.over(query, _Span(span.at(half), span.step, span.n - half))
                return self.over(query, span._replace(n=half)) + [
                    (labels, {k + half: v for k, v in values.items()}) for labels, values in rest]
            if e.http_status == 422:     # it ran, and could not be evaluated
                raise _Fails(said) from e
            raise
        # A native histogram is an answer too: an alert may say nothing of its value.
        return [(r.get("metric") or {}, {
            **{span.index(sample_timestamp(t)): 1.0 for t, _ in r.get("histograms", [])},
            **{span.index(t): v for t, v in row_samples(r)}}) for r in rows]


# ---- what is loaded ----

class _Loaded(NamedTuple):
    """An alert as Prometheus has it."""
    says: "dict[str, Any]"      # what is compared with the file
    interval: float
    error: str
    query: str


def _says(rule: dict, expr: "str | None") -> "dict[str, Any]":
    return {"expression": expr, **{k: float(v) if isinstance(v, (int, float)) else _seconds(v) for k, v in (
                (k, rule.get(k)) for k in ("for", "keep_firing_for"))},
            **{k: {n: str(v) for n, v in (rule.get(k) or {}).items()} for k in ("labels", "annotations")}}


def _canonical(exprs: "Iterable[str]") -> "dict[str, str | None]":
    """Each expression as Prometheus prints it: it reports a rule's so."""
    exprs = list(dict.fromkeys(exprs))
    return {e: None if isinstance(t, _lib_consumer_read.InputRefused) else t["canonical"]
            for e, t in zip(exprs, _lib_consumer_read.promql_shape_each(exprs))}


def _alerts_of(groups: "list[dict]", names: "set[str]") -> "dict[tuple[str, bool], dict[str, list[_Loaded]]]":
    """{(name, whether it is a migrated alert): {``_same_as``: those loaded}}."""
    rules = [(r, g) for g in groups for r in g["rules"] if r.get("type") == "alerting" and r.get("name") in names]
    printed = _canonical(str(r.get("query")) for r, _ in rules)
    out = defaultdict(lambda: defaultdict(list))
    for r, g in rules:
        says = _says({**r, "for": r.get("duration", 0), "keep_firing_for": r.get("keepFiringFor", 0)},
                     printed[str(r.get("query"))])
        out[r["name"], says["labels"].get(MIGRATED_LABEL) == MIGRATED_VALUE][_same_as(says)].append(
            _Loaded(says, float(g.get("interval") or 60), str(r.get("lastError") or "")
                    or ("it does not say why" if r.get("health") == "err" else ""), str(r.get("query"))))
    return out


def _same_as(says: "dict[str, Any]") -> str:
    return repr([(k, sorted(v.items()) if isinstance(v, dict) else v) for k, v in says.items()])


def _find(wants: "dict[str, Any]", interval: float, loaded: "dict[str, list[_Loaded]]",
          files: "set[str]", exprs: "set[str | None]") -> "_Loaded | str":
    """The rule that *wants* says among those *loaded* of its name, or why it
    is not there. *files*, *exprs*: what the files' rules of that name say,
    and their expressions: a loaded one of those is another tenant's."""
    exact = loaded.get(_same_as(wants), [])
    for one in exact:
        if not interval or interval == one.interval:
            return one
    if exact:
        return "is loaded, with another interval"
    nearest: "tuple[int, str] | None" = None
    for says, some in loaded.items():
        one = some[0]
        if says in files or (one.says["expression"] != wants["expression"] and one.says["expression"] in exprs):
            continue
        odd = [k for k in wants if wants[k] != one.says[k]]
        text = f"is loaded, with another {' and another '.join(k.rstrip('s') for k in odd)}"
        if "expression" in odd:
            text += f": {_short(one.query)}"
        if nearest is None or len(odd) < nearest[0]:
            nearest = len(odd), text
    return nearest[1] if nearest else "is not loaded"


def _check_records(files: "list[dict]", groups: "list[dict]", out: Running) -> None:
    """The recording rules beside the shared alerts are loaded as the file has
    them: they say whose an alert is, and hold the thresholds."""
    wants = [r for g in files for r in g["rules"] if r.get("record") in (ENROLLED, RUNS)
             or str(r.get("record")).startswith(_RECORD_PREFIX)]
    loads = [r for g in groups for r in g["rules"] if r.get("type") == "recording"
             and (r.get("name") in (ENROLLED, RUNS) or str(r.get("name")).startswith(_RECORD_PREFIX))]
    printed = _canonical([str(r["expr"]) for r in wants] + [str(r.get("query")) for r in loads])

    def one(name: str, expr: str, labels: "dict | None") -> tuple:
        return name, printed[expr], tuple(sorted((k, str(v)) for k, v in (labels or {}).items()))
    there = {one(str(r["name"]), str(r.get("query")), r.get("labels")): str(r.get("lastError") or "") for r in loads}
    odd, fails = defaultdict(list), {}
    for r in wants:
        key = one(r["record"], str(r["expr"]), r.get("labels"))
        if key not in there:
            odd[r["record"]].append(key[2])
        elif there[key]:
            fails[r["record"]] = there[key]
    wanted = {one(r["record"], str(r["expr"]), r.get("labels")) for r in wants}
    more = Counter(key[0] for key in there.keys() - wanted if key[0] not in odd)
    out.different += [f"{name}: {n} of these recording rules loaded that the file does not have. Unload what "
                      "onboard wrote before" for name, n in sorted(more.items())]
    for name, labels in odd.items():
        says = f", e.g. {_alert_text(labels[0])}" if labels[0] else ""
        out.different.append(f"{name}: {len(labels)} of these recording rules not loaded as the file has "
                             f"them{says}. Load the file onboard wrote last")
    out.different += [f"{name} fails: {_short(error)}" for name, error in fails.items()]


def _check_loaded(rows: "list[Row]", sources: "list[Source]", shared: Shared, groups: "list[dict]",
                  active: "frozenset[str]", out: Running) -> "dict[int, tuple[_Loaded | None, _Loaded]]":
    """{id(row): its original and its shared rule as loaded}, for those that
    can be compared; no original where its tenant is switched."""
    loaded = _alerts_of(groups, {r.alert for r in rows})
    printed = _canonical([str(s.alert.rule["expr"]) for s in sources]
                         + [str(r.new.rule["expr"]) for r in rows])
    found, news, files, exprs = {}, {}, defaultdict(set), defaultdict(set)
    for s in sources:
        says = _says(s.alert.rule, printed[str(s.alert.rule["expr"])])
        files[str(s.alert.rule["alert"])].add(_same_as(says))
        exprs[str(s.alert.rule["alert"])].add(says["expression"])
    for row in rows:
        new, rule = row.new, row.source.alert.rule
        if id(new) not in news:
            news[id(new)] = _find(_says(new.rule, printed[str(new.rule["expr"])]), new.timing["interval"],
                                  loaded[row.alert, True], set(), set())
        now = news[id(new)]
        was = _find(_says(rule, printed[str(rule["expr"])]), new.timing["interval"], loaded[row.alert, False],
                    files[row.alert], exprs[row.alert])
        if isinstance(now, str):
            row.different.append(f"the shared rule {now}")
        elif now.error:
            row.different.append(f"the shared rule fails: {_short(now.error)}")
        elif shared.tenants[row.namespace] in active and isinstance(was, str):
            row.why.append("its tenant is switched already: only the shared rule is checked")
            found[id(row)] = None, now
        elif isinstance(was, str):
            row.different.append(f"the original {was}")
        elif was.error:
            row.why.append(f"the original fails: {_short(was.error)}")
        else:
            found[id(row)] = was, now
    # conf.d says what was asked for, not that the originals may go.
    both = sorted({shared.tenants[r.namespace] for r in rows if found.get(id(r), (None,))[0]} & active)
    if both:
        out.risks.append(f"conf.d has switched {', '.join(both[:5])}" + (f" and {len(both) - 5} more" if len(both) > 5 else "")
                         + ", and their original rules are still loaded: where the routes are applied, both notify")
    return found


# ---- what runs ----

def _matching(label: str, names: "set[str]", rule: str = "") -> str:
    """The matcher of *names*, or none when they are too many to name; of
    ``RUNS``, only *rule*'s."""
    of = f'rule="{rule}",' if rule else ""
    if len(names) > _NAMES:
        return f'{{{of}{label}!=""}}'
    return f'{{{of}{label}=~"{label_value("|".join(re.escape(n) for n in sorted(names)))}"}}'


def _recorded(metric: str, label: str, names: "set[str]", interval: float, *beside: str, rule: str = "") -> str:
    """Which of *names* *metric*, recorded every *interval*, was recorded for,
    with its labels *beside*; *rule* as ``_matching`` takes it.
    Not the plain selector, which finds a sample for five minutes: the group
    may run less often, and may have stopped."""
    return (f"max by ({', '.join((label, *beside))}) (last_over_time({metric}{_matching(label, names, rule)}"
            f"[{math.ceil(1.5 * interval)}s]))")


def _ran(prom: _Prometheus, metric: str, label: str, names: "set[str]", since: float, step: float,
         interval: float, tenants: "dict[str, str]", during: str = "", rule: str = "") -> "dict[str, tuple[float, float]]":
    """{value of *label*: (seconds *metric*, recorded every *interval*, was
    there, seconds since it first was)}, only what was recorded for its tenant
    in *tenants*; *during*, a matching of it with what else has to be there,
    as " and on (tenant) …"; *rule* as ``_matching`` takes it."""
    one = _recorded(metric, label, names, interval, "tenant", rule=rule)
    if during:
        one = f"({one}{during})"
    window = f"[{max(1, round(since))}s:{max(1, round(step))}s]"

    def asked(query: str) -> "dict[str, float]":
        return {r["metric"].get(label, ""): _value(r) for r in prom.now(query)
                if r["metric"].get("tenant") == tenants.get(r["metric"].get(label, ""))}
    counts = {n: v * step for n, v in asked(f"count_over_time({one}{window})").items()}
    firsts = {n: prom.time - v for n, v in asked(f"min_over_time(({one} * 0 + time()){window})").items()}
    out = {n: (min(s, since), firsts.get(n, 0.0)) for n, s in counts.items() if n in names}
    if step > interval:     # what was loaded since the last step, or the one before: seen once is not a step long
        out.update({n: v for n, v in _ran(
            prom, metric, label, names, 2 * step, interval, interval, tenants, during, rule).items()
                    if n not in out or out[n][0] <= step})
    return out


def _tuned_for(prom: _Prometheus, rows: "list[Row]", shared: Shared, rules: "dict[int, str]",
               since: float, step: float, every: "dict[int, float]") -> "dict[int, float]":
    """{id(row): seconds its threshold was not its original's number while its
    shared rule ran for its namespace}, for those whose number can be read."""
    of: "dict[tuple[str, float, int], list[Row]]" = defaultdict(list)
    for r in rows:
        number = r.number
        for name in r.new.thresholds if number is not None else ():
            of[name, number, id(r.new)].append(r)
    out: "dict[int, float]" = defaultdict(float)
    for (name, number, new), some in of.items():
        who = _matching("tenant", {shared.tenants[r.namespace] for r in some})
        got = _ran(prom, RUNS, LABEL, {r.namespace for r in some}, since, step, every[new], shared.tenants,
                   f" and on (tenant) ({name}{who} != {number!r})", rules[new])
        for r in some:
            out[id(r)] += got.get(r.namespace, (0.0, 0.0))[0]
    return out


def _check_runs(prom: _Prometheus, rows: "list[Row]", shared: Shared, found: "dict[int, tuple]",
                tenants_every: float, out: Running) -> "dict[str, float]":
    """How long each row's shared rule ran for its namespace with the
    original's threshold; of a switched tenant, whether it ran. Returned:
    {name of a shared group: seconds since the rules it has now first ran, or
    somewhat more}."""
    if not rows:
        return {}
    # By the rule, not its version: two that differ in their text or interval have one.
    rules = {id(r.new): version(r.new.rule) for r in rows}
    of: "dict[int, list[Row]]" = defaultdict(list)
    for r in rows:
        of[id(r.new)].append(r)
    every = {new: found[id(some[0])][1].interval for new, some in of.items()}
    step = max(out.since / 2000, min(every.values()))

    def times(new: int) -> tuple:
        """(how long it ran for which namespace, and with which threshold)."""
        def had(rows: "list[Row]", more: str = "") -> "dict[str, tuple[float, float]]":
            return _ran(prom, RUNS, LABEL, {r.namespace for r in rows}, out.since, step, every[new],
                        shared.tenants, more, rules[new])
        names = sorted({n for r in of[new] for n in r.new.thresholds})
        return (had(of[new]),
                {n: had(some, " and on (tenant) "
                              f"{_recorded(n, 'tenant', {shared.tenants[r.namespace] for r in some}, tenants_every)}")
                 for n in names for some in [[r for r in of[new] if n in r.new.thresholds]]})
    with concurrent.futures.ThreadPoolExecutor(_SIDE_BY_SIDE) as pool:
        ran = dict(zip(of, pool.map(times, of)))
    lately = {new: {r["metric"].get(LABEL) for r in prom.now(_recorded(
        RUNS, LABEL, {r.namespace for r in some}, max(200.0, 3 * every[new]) + some[0].new.timing["query_offset"],
        "tenant", rule=rules[new]))
                    if r["metric"].get("tenant") == shared.tenants.get(r["metric"].get(LABEL, ""))}
              for new, some in of.items()}      # within five minutes, or four evaluations and a half
    there = _ran(prom, ENROLLED, LABEL, {r.namespace for r in rows}, out.since, step, tenants_every,
                 shared.tenants)
    tuned = _tuned_for(prom, [r for r in rows if found[id(r)][0]], shared, rules, out.since, step, every)
    for row in rows:
        its = every[id(row.new)]
        both, numbers = ran[id(row.new)]
        back = row.new.timing["query_offset"]
        if out.since < _FEWEST * its + back:
            row.why.append(f"its group is evaluated every {_about(its)}" + (f", {_about(back)} back" if back else "")
                           + f": {_about(out.since)} is too short to compare it, ask for {_about(_FEWEST * its + back, math.ceil)} or more")
            continue
        mine = there.get(row.namespace, (0.0, 0.0))[0]
        ran_for = both.get(row.namespace, (0.0, 0.0))[0]
        switched = found[id(row)][0] is None     # no original alerts in its place
        if both and mine and not ran_for and switched:
            row.different.append("its tenant is switched, and the shared rule has not run for this namespace: "
                                 "neither rule alerts for it")
        elif both and mine and not ran_for:
            row.why.append("the shared rule runs for other namespaces, and has not run for this one yet")
        elif not ran_for:
            missing = f"{RUNS}{{rule=\"{rules[id(row.new)]}\"}}" if mine else f"{ENROLLED}"
            row.different.append(f"Prometheus has loaded the shared rule and records no {missing} for it: "
                                 "its group does not run, or is not the one onboard wrote")
        elif row.namespace not in lately[id(row.new)]:
            row.different.append("the shared rule ran for this namespace before and does not now: no shared alert "
                                 "for it" + (", and its tenant is switched" if switched else ""))
        for name in row.new.thresholds:
            lacks = ran_for - numbers[name].get(row.namespace, (0.0, 0.0))[0]
            if lacks > max(5 * step, 0.01 * out.since):
                row.partly.append(f"Prometheus had no threshold for it for about {_about(lacks)}, "
                                  "which switches it off")
        if row.new.thresholds and row.number is None and not switched:
            row.partly.append("which number the original has is not known: whether its threshold was adjusted is not checked")
        less = min(tuned.get(id(row), 0.0), ran_for)
        out.covered[id(row)] = ran_for - less
        if less:
            said = f"its threshold was not {row.number:g} for about {_about(less)}"
            if out.covered[id(row)] <= step:
                row.why.append(f"{said}, all the time the shared rule ran")
            else:
                row.partly.append(f"{said}: that time is not compared")

    def gap(seconds: float, first: float) -> bool:
        return first - seconds > max(5 * step, 0.01 * first)
    missed = {ns: first - seconds for ns, (seconds, first) in there.items() if gap(seconds, first)}
    if missed:
        out.risks.append(f"{ENROLLED} was not recorded for about {_about(max(missed.values()))} of the time since "
                         f"it was loaded, for {len(missed)} namespace(s), e.g. {min(missed)}: no shared rule "
                         "alerts for them then")
    for new, (both, _) in ran.items():
        row = of[new][0]
        # Of those it ran for from the start (one that joined later says nothing of the
        # rule), the one it ran longest for: another may have left for a while.
        start = max((first for _, first in both.values()), default=0.0)
        seconds, first = max(((s + missed.get(ns, 0.0), first) for ns, (s, first) in both.items()
                              if start - first <= 5 * step), default=(0.0, 0.0))     # missed: told already
        first = max(seconds, first - row.new.timing["query_offset"])   # the newest are not written yet
        if gap(seconds, first):
            out.risks.append(f"{row.alert}: the shared rule was not evaluated for about "
                             f"{_about(first - seconds)} of the time since it was loaded")
    began: "dict[str, float]" = defaultdict(float)
    for new, (both, _) in ran.items():
        group = of[new][0].new.group
        began[group] = max(began[group], *(first + 2 * every[new] + step for _, first in both.values()), 0.0)
    began[TENANTS] = max((first + 2 * tenants_every + step for _, first in there.values()), default=0.0)
    return began


def _check_failures(prom: _Prometheus, groups: "set[str]", began: "dict[str, float]", out: Running) -> None:
    """Evaluations of the shared *groups* that failed since they *began*."""
    def failed(which: "set[str]", since: float) -> "list[dict[str, Any]]":
        names = label_value("|".join(re.escape(g) for g in sorted(which)))
        return prom.now('sum by (rule_group) (increase(prometheus_rule_evaluation_failures_total{'
                        f'rule_group=~".*;({names})"}}[{max(1, round(since))}s]))')
    rows = failed(groups, out.since)
    if not rows:
        out.risks.append("this Prometheus does not store its own metrics, so an evaluation that failed "
                         "earlier and works now does not show")
    for r in rows:
        n, group = _value(r), r["metric"].get("rule_group", "").rpartition(";")[2]
        if n > 0 and 0 < began.get(group, 0.0) < out.since:     # not what failed before these rules were there
            n = sum(_value(x) for x in failed({group}, began[group]) if x["metric"] == r["metric"])
        if n > 0:
            out.different.append(f"group {group}: about {math.ceil(n)} evaluation(s) failed in that time; while a shared "
                                 "rule fails, no tenant gets its alert. Once it is put right, ask for the time since")


def _check_thresholds(prom: _Prometheus, rows: "list[Row]", shared: Shared, served: _Served,
                      out: Running) -> None:
    """Every tenant's threshold as Prometheus has it, against conf.d."""
    names = sorted({n for r in rows if r.new for n in r.new.thresholds})
    if not names:
        return
    says = {(labels.get("tenant"), labels.get("metric")): v for labels, v in served.thresholds}
    has = {(n, r["metric"].get("tenant")): _value(r) for n in names for r in prom.now(n)}
    exported = {r["metric"].get("tenant") for r in prom.now(f"count by (tenant) ({_TENANTS_OWN})")}
    tenants = {shared.tenants[r.namespace] for r in rows if r.new.thresholds}
    if not exported:
        out.different.append(f"Prometheus has no {_TENANTS_OWN}: it does not scrape threshold-exporter, and "
                             "the shared rules use the charts' numbers whatever conf.d says")
    elif tenants - exported:
        some = sorted(tenants - exported)
        out.risks.append(f"threshold-exporter does not serve {', '.join(some[:5])}"
                         + (f" and {len(some) - 5} more" if len(some) > 5 else "")
                         + ": their alerts use the chart's number, and cannot be tuned until conf.d has the tenant")
    for row in rows:
        tenant, number = shared.tenants[row.namespace], row.number
        for name in row.new.thresholds:
            metric, got = name[len(_RECORD_PREFIX):], has.get((name, tenant))
            want = says.get((tenant, metric), number)
            if (tenant, metric) in served.off:
                if got is None:
                    row.why.append("conf.d switches it off for this tenant")
                else:
                    row.different.append(f"conf.d switches it off; in Prometheus its threshold is {got:g}")
            elif got is None:
                row.different.append("Prometheus has no threshold for it, so it counts as switched off: "
                                     "deploy conf.d with the thresholds onboard wrote")
            elif tenant in exported and want is not None and got != want:
                row.different.append(f"its threshold in Prometheus is {got:g}; conf.d says {want:g}")


# ---- what happened ----

def _key(labels: "dict[str, str]", *, original: bool) -> "tuple[tuple[str, str], ...]":
    """What tells one alert of a rule from another, the same on both sides."""
    gone = {"__name__", MIGRATED_LABEL} | (set() if original else {LABEL, "tenant", INSTALL})
    return tuple(sorted((OWN_TENANT if original and k == "tenant" else k, v)
                        for k, v in labels.items() if k not in gone))


def _merged(parts: "Iterable[tuple[float, float]]", gap: float) -> "list[tuple[float, float]]":
    """*parts* of time in order, those at most *gap* apart as one."""
    out: "list[tuple[float, float]]" = []
    for a, b in sorted(parts):
        if out and a - out[-1][1] <= gap:
            out[-1] = out[-1][0], max(b, out[-1][1])
        else:
            out.append((a, b))
    return out


_Parts = "list[tuple[float, float]]"


def _alerts(matcher: str, interval: float) -> str:
    """ALERTS as written every *interval*: a plain selector finds a sample
    for five minutes only."""
    window = math.ceil(1.25 * interval)
    return f"ALERTS{matcher}" if window <= _LOOKBACK_S else f"last_over_time(ALERTS{matcher}[{window}s])"


def _times(prom: _Prometheus, names: "set[str]", since: float, step: float) -> "dict[str, dict[str, _Parts]]":
    """{alert: {its `namespace`, "" for none: when it was pending or firing}}
    of those evaluated every *step*."""
    out: "dict[str, dict[str, _Parts]]" = defaultdict(lambda: defaultdict(list))
    end = prom.time - 2 * step
    start, every = max(0.0, prom.time - since), sorted(names)
    while start < end:
        span = _Span(start, step, min(_STEPS, int((end - start) // step) + 1))
        for i in range(0, len(every), _NAMES):
            some = _alerts(_matching("alertname", set(every[i:i + _NAMES])), step)
            for labels, values in prom.over(f"count by (alertname, {LABEL}) ({some})", span):
                out[labels["alertname"]][labels.get(LABEL, "")] += [
                    (span.at(a), span.at(b)) for a, b in _stretches(values)]
        start = span.at(span.n)
    return {alert: {ns: _merged(parts, 10 * step) for ns, parts in of.items()} for alert, of in out.items()}


def _spans(parts: "Iterable[tuple[float, float]]", interval: float, first: float, last: float) -> "list[_Span]":
    """*parts* of time to evaluate, two instants to an evaluation, none
    before *first*: what was put right since is not looked at again."""
    spans, step = [], interval / 2
    for a, b in _merged(parts, 10 * interval):
        a, b = max(a - 2 * interval, first), min(b + interval, last)
        while a < b:
            n = min(_STEPS, int((b - a) // step) + 1)
            spans.append(_Span(a, step, n))
            a += n * step
    return spans


def _with_before(ks: "set[int]") -> "set[int]":
    """Those of *ks* after another: what is recorded beside a series is there
    for certain one instant after the series is."""
    return {k for k in ks if k - 1 in ks}


def _ran_for(prom: _Prometheus, rule: str, names: "set[str]", tenants: "dict[str, str]", span: _Span,
             interval: float) -> "dict[str, set[int]]":
    """{namespace: the instants *rule* had just run for it as its tenant's}:
    what it did as another's says nothing of the one it is now."""
    out: "dict[str, set[int]]" = defaultdict(set)
    every = sorted(names)
    for some in (set(every[i:i + _NAMES]) for i in range(0, len(every), _NAMES)):
        fresh = _recorded(RUNS, LABEL, some, interval, "tenant", rule=rule)
        # One series for them all, and each one's only when some were not there or were another's.
        at, long = span.at(span.n - 1), math.ceil(span.at(span.n - 1) - span.start + 1.5 * interval)
        who = {(r["metric"].get(LABEL), r["metric"].get("tenant")) for r in prom.now(
            f"group by ({LABEL}, tenant) (last_over_time({RUNS}{_matching(LABEL, some, rule)}[{long}s] @ {at:.3f}))")}
        if all(tenants.get(ns) == t for ns, t in who if ns in some):
            full = {k for _, values in prom.over(f"count({fresh}) == {len(some)}", span) for k in values}
            if len(full) == span.n:
                out.update(dict.fromkeys(some, full))
                continue
        for labels, values in prom.over(fresh, span):
            if labels.get("tenant") == tenants.get(labels.get(LABEL, "")):
                out[labels.get(LABEL, "")].update(values)
    return {n: _with_before(ks) for n, ks in out.items()}


def _tuned(prom: _Prometheus, new: New, rows: "list[Row]", shared: Shared, span: _Span) -> "dict[int, set[int]]":
    """{id(row): the instants its threshold was there and not the original's}.
    One that was not there is no such time: its alert was off."""
    out: "dict[int, set[int]]" = defaultdict(set)
    numbers = {id(r): r.number for r in rows}
    rows = [r for r in rows if numbers[id(r)] is not None]
    for name in new.thresholds if rows else ():
        [(usual, _)] = Counter(numbers[id(r)] for r in rows).most_common(1)
        others = prom.over(f"{name} != {usual!r}", span)     # the usual one is not sent
        rare = sorted({shared.tenants[r.namespace] for r in rows if numbers[id(r)] != usual})
        for i in range(0, len(rare), _NAMES):
            others += prom.over(f"{name}{_matching('tenant', set(rare[i:i + _NAMES]))} == {usual!r}", span)
        of: "dict[str, dict[int, float]]" = defaultdict(dict)
        for labels, values in others:
            of[labels.get("tenant", "")].update(values)
        for r in rows:
            out[id(r)] |= {k for k, v in of.get(shared.tenants[r.namespace], {}).items() if v != numbers[id(r)]}
    return out


def _stretches(ks: "Iterable[int]") -> "list[tuple[int, int]]":
    """*ks* as runs [first, last]."""
    out: "list[list[int]]" = []
    for k in sorted(ks):
        if out and k == out[-1][1] + 1:
            out[-1][1] = k
        else:
            out.append([k, k])
    return [(a, b) for a, b in out]


def _not_raised(met: "set[int]", raised: "dict[str, set[int]]", before: "dict[str, set[int]]", waits: float,
                interval: float, step: float) -> "tuple[int, int, str] | None":
    """Instants at which the condition had been *met* long enough, the
    original's alert (*before*) was there and the shared rule's (*raised*) was
    not; None when there are none that timing cannot explain: an evaluation
    may have seen a moment that the instants miss."""
    def there(of: "dict[str, set[int]]", state: str) -> "set[int]":
        return of.get("firing", set()) | (of.get("pending", set()) if state != "firing" else set())
    for state, wait in (("pending or firing", 0.0), ("firing", waits)):
        now, was = there(raised, state), there(before, state)
        slack = math.ceil((wait + 2 * interval) / step)
        for a, b in _stretches(met):
            for c, d in _stretches(k for k in range(a + slack, b + 1) if k not in now):
                if d - c >= slack and sum(k in was for k in range(c, d + 1)) * step > 2 * interval:
                    return c, d, state
    return None


def _raised(prom: _Prometheus, rule: dict, migrated: bool, span: _Span, interval: float, own: "set[str]"
            ) -> "dict[tuple[str, tuple], dict[str, set[int]]]":
    """{(namespace, what tells the alert from others but the labels *own*):
    {its state: when}} of *rule*'s alerts."""
    fixed = {k: str(v) for k, v in (rule.get("labels") or {}).items()
             if str(v) and "{{" not in str(v)}     # an empty one is not stored
    out: "dict[tuple[str, tuple], dict[str, set[int]]]" = defaultdict(lambda: defaultdict(set))
    matcher = (f'{{alertname="{label_value(str(rule["alert"]))}",'
               f'{MIGRATED_LABEL}="{MIGRATED_VALUE if migrated else ""}"}}')
    for labels, values in prom.over(_alerts(matcher, interval), span):
        if fixed.items() <= labels.items():
            out[labels.get(LABEL, ""), _shows(_key(labels, original=not migrated), own)][
                labels.get("alertstate", "")].update(values)
    return out


def _own(rule: dict, *, original: bool) -> "set[str]":
    """The labels a rule gives its alerts, as ``_key`` names them."""
    return {OWN_TENANT if original and k == "tenant" else k for k in rule.get("labels") or {}}


def _shows(key: tuple, own: "Iterable[str]") -> tuple:
    return tuple(x for x in key if x[0] not in own and x[0] not in ("alertname", "alertstate", LABEL))


def _clock(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _about(seconds: float, whole: "Callable[[float], int]" = round) -> str:
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= 2 * size:
            return f"{whole(seconds / size)}{unit}"
    return f"{whole(seconds)}s"


def _alert_text(key: tuple) -> str:
    return "{" + ", ".join(f'{k}="{v}"' for k, v in key) + "}"


class _Seen:
    """What one row's two sides did, over all its spans."""

    def __init__(self) -> None:
        self.compared = 0
        self.odd: "dict[str, list[tuple[float, tuple]]]" = defaultdict(list)
        self.expected = 0
        self.held = 0                    # seconds the original alerted, and neither condition was met
        self.lone: "list[float]" = []    # the original alerted, on no tenant's series that a shared rule alerts on
        self.unsure = 0                  # … as far as is known: a tenant was not in the rule, or had another threshold
        self.heard = 0                   # times the shared rule alerted
        self.silent: "list[float]" = []  # starts of times it should have, and only the original did
        self.neither: "list[tuple[float, float]]" = []   # times both should have, and neither did


_ODD = {"missing": "the original's condition was met and the shared rule's was not",
        "extra": "the shared rule's condition was met and the original's was not"}


def _compare_span(prom: _Prometheus, rows: "list[Row]", peers: "list[Row]", found: dict, shared: Shared,
                  span: _Span, seen: "dict[int, _Seen]") -> None:
    """Both sides of *rows*, which have one shared rule, at the instants of
    *span*. *peers*: every row it has, also those that are not compared."""
    new, (_, loaded) = rows[0].new, found[id(rows[0])]
    interval = loaded.interval
    there = _ran_for(prom, version(new.rule), {r.namespace for r in peers}, shared.tenants, span, interval)
    ran: "set[int]" = set().union(*there.values())
    if not ran:
        return
    tuned = _tuned(prom, new, peers, shared, span)
    try:
        answers = prom.over(loaded.query, span)
    except _Fails as e:
        for row in rows:
            row.different.append("the shared rule could not be evaluated at some time between "
                                 f"{_clock(span.start)} and {_clock(span.at(span.n - 1))}: {_short(str(e))}")
        return
    now: "dict[str, dict[tuple, set[int]]]" = defaultdict(dict)
    for labels, values in answers:
        now[labels.get(LABEL, "")].setdefault(_key(labels, original=False), set()).update(values)
    own = _own(new.rule, original=False)
    raised = _raised(prom, new.rule, True, span, interval, own)

    def original(row: Row) -> "list | _Fails":
        try:
            return prom.over(found[id(row)][0].query, span)
        except _Fails as e:
            return e
    with concurrent.futures.ThreadPoolExecutor(_SIDE_BY_SIDE) as pool:
        befores = list(pool.map(original, rows))
    others: "dict[tuple, set[int]]" = defaultdict(set)     # when the shared rule alerted for anyone
    for of in now.values():
        for key, at in of.items():
            others[key] |= at
    # … but for a tenant whose threshold was another, or whose namespace was another's.
    adjusted = set().union(*(tuned[id(r)] | (ran - there.get(r.namespace, set())) for r in peers))
    for row, was_rows in zip(rows, befores):
        if isinstance(was_rows, _Fails):
            row.why.append(f"the original could not be evaluated at some time: {_short(str(was_rows))}")
            continue
        ks = there.get(row.namespace, set()) - tuned[id(row)]
        loose = not row.source.alert.tenants    # it alerted on every tenant's series
        was: "dict[tuple, set[int]]" = {}
        foreign: "set[tuple]" = set()
        for labels, values in was_rows:
            key = _key(labels, original=True)
            if labels.get(LABEL) == row.namespace:
                key = tuple(x for x in key if x[0] != LABEL)
            elif loose:
                foreign.add(key)
            was.setdefault(key, set()).update(values)
        mine, to = now.get(row.namespace, {}), seen[id(row)]
        for key in was.keys() | mine.keys():
            a, b = was.get(key, set()) & ks, mine.get(key, set()) & ks
            if key in foreign:
                # Another tenant's series, if it says so or the shared rule alerted for another.
                lone = set() if any(k == LABEL for k, _ in key) else a - others[key]
                to.unsure += len(lone & adjusted)
                to.lone += [span.at(k) for k in lone - adjusted]
                to.expected += bool(a - b - lone)
                a &= b
            to.compared += bool(a | b)
            for what, at in (("missing", a - b), ("extra", b - a)):
                to.odd[what] += [(span.at(k), key) for k in at]
        before = None
        if row.source.alert.rule.get("keep_firing_for") and not to.compared:
            before = _raised(prom, row.source.alert.rule, False, span, interval, own | _own(row.source.alert.rule, original=True))
            to.held += span.step * len(ks & {k for (ns, _), states in before.items() if ns in (row.namespace, "")
                                 for at in states.values() for k in at})
        for key, at in mine.items():
            args = _seconds(new.rule.get("for")), interval, span.step
            met, now_there = at & there.get(row.namespace, set()), raised.get(
                (row.namespace, _shows(key, own)), {})
            pad, heard = math.ceil(interval / span.step), set().union(*now_there.values())
            long = [s for s in _stretches(met) if (s[1] - s[0]) * span.step >= interval]
            unheard = [(a, b) for a, b in long if not any(k in heard for k in range(a - pad, b + pad + 1))]
            to.heard += len(long) - len(unheard)
            should = _not_raised(met, now_there, {"firing": met}, *args)
            if not should and not unheard:
                continue
            owns = own | _own(row.source.alert.rule, original=True)
            if before is None:
                before = _raised(prom, row.source.alert.rule, False, span, interval, owns)
            theirs: "dict[str, set[int]]" = defaultdict(set)
            for ns in {row.namespace, ""}:
                for state, at_ in before.get((ns, _shows(key, owns)), {}).items():
                    theirs[state] |= at_
            any_ = set().union(*theirs.values())
            to.silent += [span.at(a) for a, b in unheard if any(k in any_ for k in range(a, b + 1))]
            gap = _not_raised(met, now_there, theirs, *args)
            if should and not gap and not any_ & set(range(should[0], should[1] + 1)):
                to.neither.append((span.at(should[0]), span.at(should[1])))
            if gap:
                row.different.append(f"both conditions were met and the shared rule's alert was not {gap[2]} from "
                                     f"{_clock(span.at(gap[0]))} to {_clock(span.at(gap[1]))}: {_alert_text(key)}")
                break


def _compare_times(prom: _Prometheus, rows: "list[Row]", found: dict, shared: Shared, out: Running,
                   tell: "Callable[[int, int], None]") -> None:
    if not rows:
        return
    evaluated = defaultdict(set)
    for r in rows:
        evaluated[found[id(r)][1].interval].add(r.alert)
    times = {every: _times(prom, names, out.since, every) for every, names in evaluated.items()}
    by_rule = defaultdict(list)
    for row in rows:
        by_rule[id(row.new)].append(row)
    peers = defaultdict(list)
    for row in out.rows:
        peers[id(row.new)].append(row)
    seen: "dict[int, _Seen]" = defaultdict(_Seen)
    for n, of in enumerate(by_rule.values()):
        tell(n, len(by_rule))
        interval = found[id(of[0])][1].interval
        active: "dict[str, _Parts]" = times[interval].get(of[0].alert, {})
        # An original may not say whose its alert is, or say the wrong one.
        everyone = "" in active or any(not r.source.alert.tenants for r in of)
        hit = of if everyone else [r for r in of if r.namespace in active]
        when = [p for parts in (active.values() if everyone else (active[r.namespace] for r in hit)) for p in parts]
        for span in _spans(when, interval, prom.time - out.since, prom.time - 2 * interval):
            a, b = span.start - interval, span.at(span.n) + interval
            left = [r for r in hit if not r.different and not r.why and (everyone or any(
                x <= b and y >= a for x, y in active[r.namespace]))]
            if left:
                _compare_span(prom, left, peers[id(left[0].new)], found, shared, span, seen)
    for row in rows:
        mine = seen[id(row)]
        for what, at in mine.odd.items():
            if at:
                at.sort()
                row.different.append(f"{_ODD[what]} at {len(at)} instant(s) from {_clock(at[0][0])} to "
                                     f"{_clock(at[-1][0])}, e.g. {_alert_text(at[0][1])}")
        if mine.silent and not row.different:
            said = (f"both conditions were met and only the original alerted, {len(mine.silent)} of "
                    f"{len(mine.silent) + mine.heard} time(s), first at {_clock(min(mine.silent))}")
            if len(mine.silent) >= _SILENT and 10 * len(mine.silent) >= mine.heard:
                row.different.append(said)
            else:
                out.risks.append(f"{row.alert} [{row.namespace}]: {said}")
        if mine.neither:
            out.risks.append(f"{row.alert} [{row.namespace}]: both conditions were met from "
                             f"{_clock(mine.neither[0][0])} to {_clock(mine.neither[0][1])} and neither rule alerted with "
                             "the labels it has now")
        if mine.lone:
            row.why.append("the original, whose alerts do not say whose series they are about, alerted when the shared "
                           f"rule did for no tenant, at {len(mine.lone)} instant(s) from {_clock(min(mine.lone))} to "
                           f"{_clock(max(mine.lone))}. Look at what it read then: series without `{LABEL}`, a "
                           "namespace that is not onboarded, or a sum over tenants")
        elif mine.unsure:
            # With nothing else to go by, that is no "neither side alerted".
            (row.partly if mine.compared else row.why).append(
                "the original, whose alerts do not say whose series they are about, alerted when the shared "
                f"rule did for no tenant, at {mine.unsure} instant(s). A tenant was not in the shared rule "
                "yet then, or had another threshold: whether it was that one's series, or series without "
                f"`{LABEL}` that no shared rule can alert on, is not known")
        if mine.held > 2 * found[id(row)][1].interval and not mine.compared and not row.why:
            row.why.append("the original alerted only because of its keep_firing_for: its condition was not met while "
                           "the shared rule ran, so there was nothing to compare")
        out.status[id(row)] = SKIPPED if row.why else SAME if mine.compared else QUIET
    some = sorted({r.alert for r in rows if seen[id(r)].expected})
    if some:
        out.expected.append(f"originals of {', '.join(some)} also alerted on other tenants' series in that time; "
                            "the shared rules do not")


def compare(sources: "list[Source]", groups: "list[dict]", report: "list[dict]",
            tenant_of: "Callable[[str], str | None]", served: _Served, plan: Plan,
            url: str, since: float, active: "frozenset[str]" = frozenset(),
            tell: "Callable[[int, int], None]" = lambda done, of: None) -> Running:
    """*active*: the tenants whose migrated alerts notify already; *since*:
    seconds to look back; the others as ``_rule_verify.verify`` takes them."""
    out = Running(since)
    shared = paired(sources, groups, report, tenant_of, plan, out)
    rows = [r for r in out.rows if r.new is not None and not r.different]
    prom = _Prometheus(url)
    loaded = prometheus_rules(url, timeout=_TIMEOUT_S)
    _check_records(groups, loaded, out)
    found = _check_loaded(rows, sources, shared, loaded, active, out)
    _check_thresholds(prom, [r for r in rows if not r.different], shared, served, out)
    rows = [r for r in rows if id(r) in found and not r.different and (not r.why or not found[id(r)][0])]
    tenants_every = max((float(g.get("interval") or 60) for g in loaded
                         if any(r.get("name") == ENROLLED for r in g["rules"])), default=60.0)
    began = _check_runs(prom, rows, shared, found, tenants_every, out)
    _check_failures(prom, {str(g["name"]) for g in groups}, began, out)
    _compare_times(prom, [r for r in rows if not r.different and not r.why], found, shared, out, tell)
    return out


# ---- what is said ----

def _least(result: Running) -> "float | None":
    """How long the shared rule compared for the shortest time ran."""
    return min((result.covered[id(r)] for r in result.rows if result.of(r) in (SAME, QUIET)), default=None)


def lines(result: Running) -> "list[str]":
    """The result as the summary prints it."""
    by = defaultdict(list)
    for r in result.rows:
        by[result.of(r)].append(r)
    least = _least(result)
    out = [f"Compared {len(result.rows)} original rule(s) with the shared ones running beside them: "
           f"{len(by[SAME])} alerted the same, {len(by[QUIET])} had nothing to alert on, "
           f"{len(by[SKIPPED])} not compared, {len(by[DIFFERENT])} different. {result.kept} kept as they are."]
    if least is not None:
        out.append(f"Time compared: at least {_about(least)} of the {_about(result.since)} asked for.")
    if result.different:
        out += ["", f"DIFFERENT, for every rule ({len(result.different)}):", *(f"  {x}" for x in result.different)]
    out += told("DIFFERENT", by[DIFFERENT], lambda r: r.different)
    out += told("NOT COMPARED", by[SKIPPED], lambda r: r.why + r.partly)
    out += told("Compared for part of the time", [r for r in by[SAME] + by[QUIET] if r.partly], lambda r: r.partly)
    for head, said in (("Expected differences", result.expected), ("To know before switching", result.risks)):
        if said:
            out += ["", f"{head} ({len(said)}):", *(f"  {x}" for x in said)]
    return out


def document(result: Running) -> dict:
    count = Counter(result.of(r) for r in result.rows)
    return {"tool": "verify-shared-rules", "mode": "running", "status": "different" if result.found else "ok",
            "summary": {**{s: count[s] for s in (SAME, QUIET, SKIPPED, DIFFERENT)}, "kept": result.kept},
            "asked_seconds": result.since, "least_compared_seconds": _least(result),
            "different": result.different, "expected_differences": result.expected, "risks": result.risks,
            "rules": [{"alert": r.alert, "namespace": r.namespace, "source": r.source.alert.source,
                       "status": result.of(r), "different": r.different, "why": r.why, "partly": r.partly,
                       "compared_seconds": result.covered.get(id(r))} for r in result.rows]}
