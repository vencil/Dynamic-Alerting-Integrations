"""What stands in the way of turning per-tenant copies of alert rules into one
shared set (ADR-112, step 1): read-only, no file is changed.

``checkup`` takes the alerts ``onboard_platform.analyze_rule_files`` read and
says, per kind of alert, whether one shared rule can stand for the copies, and
what is wrong in the rules themselves. Every reading of an expression is a
``_lib_consumer_read.promql_shape`` tree; nothing here reads PromQL off text.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Iterable, NamedTuple

import _lib_consumer_read

#: Verdicts on one kind of alert.
SHARED = "yes"           # one rule grouped by the tenant label does the same
CHECK = "check"          # it does if something about the data holds; said with it
BY_HAND = "by-hand"      # part of it loses the tenant; needs another form
FIX_FIRST = "fix-first"  # it reads every tenant's series today

#: What is wrong (``check`` column of rule-checkup.csv).
READS_EVERY_TENANT = "reads-every-tenant"
MIXED_SCOPE = "metric-without-tenant"
DEAD_REGEX = "regex-never-matches"
DUPLICATE = "duplicate-alert"
SEVERAL_INSTALLS = "several-installs"
SEVERAL_KINDS = "several-kinds"
HONOR_LABELS = "honor-labels"

#: The ``pattern`` of an alert that mixes tenants.
MANY_TENANTS = "many-tenants"

_ABSENT = frozenset({"absent", "absent_over_time"})
#: Without an argument these read the clock: one sample with no labels.
_CLOCK = frozenset({"day_of_month", "day_of_week", "day_of_year", "days_in_month",
                    "hour", "minute", "month", "year"})
_TENANTS_SHOWN = 3


class Alert(NamedTuple):
    """One alert rule: *tenants* is the frozenset of tenants its expression
    names, else None; *pattern* the kind it is of, "" when it names no tenant,
    ``MANY_TENANTS`` when it cannot be put down to one;
    *source* the object (or file) that defines it."""
    rule: dict
    tree: Any
    tenants: "frozenset[str] | None"
    pattern: str
    source: str

    @property
    def name(self) -> str:
        return str(self.rule.get("alert", ""))


def _bare(node: dict) -> dict:
    while node["kind"] == "paren":
        node = node["expr"]
    return node


def _names_tenant(selector: dict, label: str) -> bool:
    return any(m["name"] == label and m["type"] in ("=", "=~") and m["value"]
               for m in selector["matchers"])


def _metric(selector: dict) -> str:
    names = _lib_consumer_read.shape_metric_names(selector)
    return names[0] if names else "a selector without a metric name"


def _keeps(node: dict, label: str) -> bool:
    """Whether every series *node* returns still carries *label*, when the
    series it reads do. False when that is not certain."""
    for n in _lib_consumer_read.shape_nodes(node):
        if n["kind"] == "aggregate" and (label in n["labels"]) is n["without"]:
            return False
        if n["kind"] == "binary" and n["matching"] and n["op"] not in ("and", "unless"):
            if (label in n["matching"]["labels"]) is not n["matching"]["on"]:
                return False
        if n["kind"] == "call" and (n["name"] in _ABSENT | {"scalar", "vector"}
                                    or not n["args"]):
            return False
    return True


def unscoped_metrics(node: dict, label: str) -> "list[str]":
    """The metrics *node* reads without a condition on *label*, each once. One
    joined on *label* to a side that has the condition is limited by the join
    and left out."""
    if node["kind"] == "selector":
        return [] if _names_tenant(node, label) else [_metric(node)]
    if node["kind"] == "binary":
        left, right = (unscoped_metrics(node[k], label) for k in ("lhs", "rhs"))
        m = node["matching"]
        if m and node["op"] != "or" and (
                label in m["labels"] if m["on"] else
                label not in m["labels"] and _keeps(node["lhs"], label)
                and _keeps(node["rhs"], label)):
            if not left:
                right = []
            elif not right and node["op"] != "unless":
                left = []
        found = left + right
    else:
        children = [node[k] for k in ("expr", "param") if isinstance(node.get(k), dict)]
        found = [x for c in children + list(node.get("args") or [])
                 for x in unscoped_metrics(c, label)]
    return list(dict.fromkeys(found))


def by_hand_reasons(tree: dict, label: str) -> "list[str]":
    """The parts of an expression that lose *label*, or set it, so that adding
    it to the groupings and matchings is not enough."""
    out, defaults = [], []
    for n in _lib_consumer_read.shape_nodes(tree):
        if n["kind"] == "aggregate" and n["without"] and label in n["labels"]:
            out.append(f"`without ({label})` drops the tenant")
        elif (n["kind"] == "aggregate" and n["op"] == "count_values" and n["param"]
              and _bare(n["param"]).get("value") == label):
            out.append(f"`count_values()` writes `{label}`")
        elif n["kind"] == "binary" and n["matching"]:
            m = n["matching"]
            if n["op"] == "or" and _bare(n["rhs"])["kind"] == "call" \
                    and _bare(n["rhs"])["name"] == "vector":
                defaults.append(_bare(n["rhs"])["start"])  # `or vector(0)`: a default per tenant
            if label in m["include"] or (not m["on"] and label in m["labels"]):
                out.append(f"a matching leaves out or copies `{label}`")
        elif n["kind"] == "call":
            if n["name"] in _ABSENT:
                out.append(f"`{n['name']}()` does not say which tenant is missing")
            elif n["name"] == "scalar":
                out.append("`scalar()` drops every label")
            elif n["name"] in ("label_replace", "label_join") and any(
                    a["kind"] == "string" and a["value"] == label for a in n["args"][1:2]):
                out.append(f"`{n['name']}()` writes `{label}`")
            elif (n["name"] == "vector" and n["start"] not in defaults) or (
                    n["name"] in _CLOCK and not n["args"]):
                out.append(f"`{n['name']}()` returns a sample without labels")
    return list(dict.fromkeys(out))


def _one_per_match(side: dict, matching: dict) -> bool:
    """Whether *side* cannot hold two series for one match: it is matched on
    all its labels, or aggregated by no label the match does not use."""
    while True:
        if side["kind"] in ("paren", "unary"):
            side = side["expr"]
        elif side["kind"] == "binary" and side["matching"] is None:   # with a number
            side = side["lhs"] if side["lhs"]["kind"] != "number" else side["rhs"]
        else:
            break
    if not matching["on"]:
        return not matching["labels"]
    return (side["kind"] == "aggregate" and not side["without"]
            and side["op"] not in ("topk", "bottomk", "limitk", "limit_ratio", "count_values")
            and set(side["labels"]) <= set(matching["labels"]))


def fragile_matchings(tree: dict) -> "list[str]":
    """The labels of every matching that fails when one tenant's data has two
    series for one match. Prometheus then fails the whole rule: in a copy that
    is one tenant's alert, in a shared rule every tenant's."""
    out = []
    for n in _lib_consumer_read.shape_nodes(tree):
        m = n["matching"] if n["kind"] == "binary" else None
        if not m or n["op"] in ("and", "or", "unless"):
            continue
        ones = {"many-to-one": ("rhs",), "one-to-many": ("lhs",)}.get(m["card"], ("lhs", "rhs"))
        if not all(_one_per_match(n[k], m) for k in ones):
            out.append(f"{'on' if m['on'] else 'ignoring'}({', '.join(m['labels'])})")
    return list(dict.fromkeys(out))


def dead_regex(value: str) -> bool:
    """Whether a label regex has an unescaped ``$`` with a character it needs
    right after it: Prometheus' ``$`` is the end of the value, so that branch
    matches nothing. Anything less plain (a group, an optional character) is
    not judged."""
    in_class, i = False, 0
    while i < len(value):
        c = value[i]
        if c == "\\":
            i += 2
            continue
        if in_class:
            in_class = c != "]"
        elif c == "[":
            in_class = True
            i += 1 if value[i + 1:i + 2] != "^" else 2
            if value[i:i + 1] == "]":   # `[]a]`: the first one is a member
                i += 1
            continue
        elif c == "$" and re.match(r"(?:\\[^zZbBAQE]|[^\\^$|()\[\]?*+{}])(?![?*{])", value[i + 1:]):
            return True
        i += 1
    return False


def _severity(alert: Alert) -> Any:
    return (alert.rule.get("labels") or {}).get("severity")


def _label_tenant(rule: dict, label: str) -> "str | None":
    value = (rule.get("labels") or {}).get(label)
    return value if isinstance(value, str) and value and "{{" not in value else None


def _reads_everyone(alert: Alert, label: str) -> bool:
    """Whether an alert that names no tenant reads series of all of them: no
    condition on *label*, or, when the alert says it is one tenant's, only
    conditions that take any (``!=""``, ``=~".*"``)."""
    nodes = [n for n in _lib_consumer_read.shape_nodes(alert.tree) if n["kind"] == "selector"]
    limits = [m for n in nodes for m in n["matchers"] if m["name"] == label]
    if not limits:
        return bool(nodes)   # `vector(1)` reads none
    return _label_tenant(alert.rule, label) is not None and all(
        (m["type"], m["value"]) in (("!=", ""), ("=~", ".*"), ("=~", ".+")) for m in limits)


def _some(names: Iterable[str]) -> str:
    names = sorted(set(names))
    return ", ".join(names[:_TENANTS_SHOWN]) + (
        f" and {len(names) - _TENANTS_SHOWN} more" if len(names) > _TENANTS_SHOWN else "")


def _verdict(alert: Alert, label: str) -> "tuple[str, str]":
    reasons = by_hand_reasons(alert.tree, label)
    if reasons:
        return BY_HAND, "; ".join(reasons)
    loose, fragile = unscoped_metrics(alert.tree, label), fragile_matchings(alert.tree)
    checks = ([f"make sure {', '.join(loose)} carries no `{label}`"] if loose else []) + (
        [f"if one tenant has two series for one match of {', '.join(fragile)}, the rule fails "
         "for every tenant"] if fragile else [])
    return (CHECK, "; ".join(checks)) if checks else (SHARED, "")


def _duplicates(alerts: "list[Alert]", label: str) -> "dict[tuple[str, str], set[str]]":
    """{(the alerts' names, detail): tenants} of alerts that are the same
    for one tenant: expression, severity, ``for`` and ``keep_firing_for``."""
    same = defaultdict(list)
    for a in alerts:
        about = a.tenants or _label_tenant(a.rule, label)
        labels = a.rule.get("labels") or {}
        same[(a.tree["canonical"], labels.get("severity"), a.rule.get("for") or "0s",
              a.rule.get("keep_firing_for") or "0s", about)].append(a)
    out = defaultdict(set)
    for (*_, about), members in same.items():
        names = sorted({a.name for a in members})
        # One name in a rule that names no tenant: its copies are counted already.
        if len(members) > 1 and (len(names) > 1 or members[0].tenants):
            out[(" = ".join(names), "same expression, severity and `for`"
                 + ("" if len(names) > 1 else f", defined {len(members)} times"))] |= (
                about if isinstance(about, frozenset) else {about} if about else set())
    return out


def _what_differs(trees: "list[dict]", label: str) -> str:
    """What sets the kinds of one alert apart: the labels whose conditions
    have other values, when that is all."""
    built, values = set(), []
    for tree in trees:
        nodes = list(_lib_consumer_read.shape_nodes(tree))
        built.add(tuple((n["kind"], n.get("op"), n.get("name"), tuple(
            (m["name"], m["type"]) for m in n.get("matchers") or [])) for n in nodes))
        values.append([(m["name"], m["value"]) for n in nodes for m in n.get("matchers") or []
                       if m["name"] != label])
    differ = {one[0] for column in zip(*values) if len(set(column)) > 1 for one in column}
    if len(built) == 1 and differ:
        return f"the value of {', '.join(f'`{n}`' for n in sorted(differ))} differs between tenants"
    return "the expression, a number in it or `for` differs between tenants"


def checkup(alerts: "list[Alert]", label: str,
            honoring: Iterable[str] = ()) -> dict:
    """The report: ``kinds`` (one entry per kind of alert) and ``findings``
    (one entry per problem, the copies that have it counted, not repeated).

    *honoring*: the scrape objects that let the scraped application set the
    labels, so that its series can name another tenant (``honor_labels_in``)."""
    alerts = [a for a in alerts
              if a.tree is not None and not isinstance(a.tree, _lib_consumer_read.InputRefused)]
    kinds: "dict[str, dict]" = {}
    problems: "dict[tuple[str, str, str], tuple[list, set]]" = defaultdict(lambda: ([], set()))

    def found(check: str, alert: str, detail: str, tenants: Iterable[str], count: int = 1) -> None:
        copies, about = problems[(check, alert, detail)]
        copies.append(count)
        about.update(tenants)

    mixed = []
    example = {}   # a regex holds the install's name: one line per alert, not per tenant
    everywhere = defaultdict(list)   # rules that name no tenant, by what they say
    for a in alerts:
        if a.pattern == MANY_TENANTS:
            mixed.append({"kind": "", "alerts": [a.name], "rules": 1, "tenants": (),
                          "shared": BY_HAND, "reason": "names several tenants, or their total"})
        elif a.pattern:
            kind = kinds.setdefault(a.pattern, {"kind": a.pattern, "alerts": [], "rules": 0,
                                                "tenants": set(), "of": a})
            kind["rules"] += 1
            kind["tenants"] |= a.tenants or set()
            if a.name not in kind["alerts"]:
                kind["alerts"].append(a.name)
            loose = unscoped_metrics(a.tree, label)
            if loose:
                found(MIXED_SCOPE, a.name, f"reads {', '.join(loose)} without `{label}`, beside "
                      "metrics that have it; other tenants' series count too if they carry it",
                      a.tenants or ())
        elif a.tenants is None and _reads_everyone(a, label):
            labels = a.rule.get("labels") or {}
            everywhere[(a.name, a.tree["canonical"], labels.get("severity"),
                        a.rule.get("for") or "0s", a.rule.get("keep_firing_for") or "0s")].append(a)
        dead = dict.fromkeys((m["name"], f'{m["name"]}{m["type"]}"{m["value"]}"')
                             for n in _lib_consumer_read.shape_nodes(a.tree)
                             for m in n.get("matchers") or []
                             if m["type"] in ("=~", "!~") and dead_regex(m["value"]))
        if dead:
            shown = example.setdefault((a.name, tuple(n for n, _said in dead)),
                                       ", ".join(said for _n, said in dead))
            found(DEAD_REGEX, a.name, f"{shown}: `$` is the end of the value, so the "
                  "text after it never matches", a.tenants or ())

    unscoped = []
    for (name, *_), copies in everywhere.items():
        about = {t for t in (_label_tenant(a.rule, label) for a in copies) if t}
        if not about and len({a.source for a in copies}) < 2:
            continue   # one rule for everyone, and it does not say otherwise
        found(READS_EVERY_TENANT, name, f"nothing limits `{label}`: each copy alerts on every "
              "tenant's series" + (" and labels them as its own" if about else ""), about,
              len(copies))
        unscoped.append({"kind": "", "alerts": [name], "rules": len(copies), "tenants": about,
                         "shared": FIX_FIRST, "reason": f"nothing limits `{label}`"})

    for (names, detail), tenants in _duplicates(alerts, label).items():
        found(DUPLICATE, names, detail, tenants, max(1, len(tenants)))

    # (tenant, alert name, severity) → the objects defining it; a chart may put
    # each severity of an alert in an object of its own.
    installs = defaultdict(set)
    for a in alerts:
        for t in a.tenants or ():
            installs[(t, a.name, _severity(a))].add(a.source)
    crowded = {t for (t, *_), sources in installs.items() if len(sources) > 1}
    if crowded:
        found(SEVERAL_INSTALLS, "", "more than one object defines the same alert for the same "
              f"`{label}`; a shared rule cannot tell the installs apart", crowded, len(crowded))
    named = defaultdict(dict)        # (alert name, severity) → pattern → one of its alerts
    for a in alerts:
        if a.pattern in kinds:
            named[(a.name, _severity(a))].setdefault(a.pattern, a)
    for (name, _), of_kind in named.items():
        tenants = set().union(*(kinds[p]["tenants"] for p in of_kind))
        if len(of_kind) > 1 and len(tenants) > 1:
            found(SEVERAL_KINDS, name, f"{len(of_kind)} kinds, not one: "
                  + _what_differs([a.tree for a in of_kind.values()], label), tenants,
                  sum(kinds[p]["rules"] for p in of_kind))
    for name in honoring:
        found(HONOR_LABELS, "", f"{name} keeps the labels the application sets, so it can name "
              f"another `{label}`; leave its metrics out of shared rules", ())

    rows = []
    for kind in kinds.values():
        of = kind.pop("of")
        shared, reason = _verdict(of, label)
        if all(len(installs[(t, of.name, _severity(of))]) > 1 for t in kind["tenants"]):
            shared, reason = BY_HAND, f"every `{label}` that has it has more than one install"
        rows.append({**kind, "shared": shared, "reason": reason})
    return {
        "kinds": [{**k, "tenants": len(k["tenants"])} for k in rows + mixed + unscoped],
        "findings": [{"check": check, "alert": alert, "copies": sum(copies),
                      "tenants": _some(about), "detail": detail}
                     for (check, alert, detail), (copies, about) in problems.items()],
    }


def honor_labels_in(documents: Iterable[Any]) -> "list[str]":
    """The PodMonitors, ServiceMonitors and ScrapeConfigs among *documents*
    with ``honorLabels: true``, as ``<kind> <namespace>/<name>``."""
    out = []
    for doc in documents:
        if not isinstance(doc, dict) or not isinstance(doc.get("spec"), dict):
            continue
        spec, kind = doc["spec"], doc.get("kind")
        points = {"PodMonitor": spec.get("podMetricsEndpoints"),
                  "ServiceMonitor": spec.get("endpoints"),
                  "ScrapeConfig": [spec]}.get(kind)
        if any(isinstance(p, dict) and p.get("honorLabels") is True for p in points or []):
            meta = doc.get("metadata") or {}
            out.append(f"{kind} " + "/".join(
                str(meta[k]) for k in ("namespace", "name") if meta.get(k)))
    return out


def lines(report: dict) -> "list[str]":
    """The report as the summary prints it."""
    said = {SHARED: "can be one shared rule each",
            CHECK: "can, once this is checked",
            BY_HAND: "need another form first",
            FIX_FIRST: "read every tenant's series today: fix first"}
    if not report["kinds"] and not report["findings"]:
        return []
    out = ["Shared rules:"]
    for verdict, words in said.items():
        of = [k for k in report["kinds"] if k["shared"] == verdict]
        if of:
            out.append(f"  {len(of)} kind(s) ({sum(k['rules'] for k in of)} rule(s)) {words}")
        if verdict in (CHECK, BY_HAND):
            out += [f"    {', '.join(k['alerts'])}: {k['reason']}" for k in of]
    out.append(f"Problems in the rules: {len(report['findings'])}")
    for f in report["findings"]:
        copies = f"{f['copies']} cop{'y' if f['copies'] == 1 else 'ies'}" if f["alert"] else ""
        where = ": ".join(x for x in (copies, f["tenants"]) if x)
        where = f" [{where}]" if where else ""
        out.append(f"  {f['check']}: {f['alert'] + ': ' if f['alert'] else ''}{f['detail']}{where}")
    return out
