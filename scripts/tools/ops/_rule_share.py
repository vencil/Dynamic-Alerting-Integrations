"""Per-tenant copies of alert rules turned into one shared set (ADR-112,
step 2): what ``onboard --share-rules`` writes, decided and rendered here.

``plan`` takes the alerts ``onboard_platform.analyze_rule_files`` read. Each
is rewritten on Prometheus' own parse tree (``_lib_consumer_read.promql_share``)
into the expression that answers for every tenant; the copies that come out
the same become one rule. One that cannot be rewritten stays where it is and is
listed with the reason: it never stops the others.

A namespace is what tells the tenants apart in the data; the tenant it belongs
to is joined on from ``ENROLLED``, one series per namespace, which is also the
list of who uses the shared rules.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from typing import Any, Callable, Iterable, NamedTuple

import yaml

import _lib_consumer_read
import _rule_checkup
from _registry_lib import CRITICAL_SUFFIX
from _lib_validation import is_valid_tenant_id

#: The label that tells the tenants apart: the scrape writes it, an
#: application cannot (ADR-112 §2).
LABEL = "namespace"
ENROLLED = "migrated:tenant_namespace:info"
#: A threshold's conf.d key is ``migrated_<severity>_<alert>``; the exporter
#: serves it as component="migrated", metric=<the rest>. The severity comes
#: first because a key that ends in ``_critical`` means something else there.
KEY_PREFIX = "migrated_"
_RECORD_PREFIX = "migrated:threshold:"

SHARED, KEPT = "shared", "kept"

_ACTION = re.compile(r"\{\{.*?\}\}", re.S)


class Source(NamedTuple):
    """One alert as read: *alert* and the *group* that holds it."""
    alert: "_rule_checkup.Alert"
    group: dict


class Kind:
    """The copies that become one rule."""

    def __init__(self, rule: dict, answer: dict, interval: "str | None") -> None:
        self.rule, self.answer, self.interval = rule, answer, interval
        self.numbers: "dict[str, float]" = {}   # namespace → its copy's threshold
        self.sources: "dict[str, Source]" = {}  # namespace → the rule it came from
        self.note = ""
        self.key = ""       # its threshold's conf.d key, "" when it has none

    @property
    def namespaces(self) -> "set[str]":
        return set(self.sources)


class Plan:
    """What a run writes. *tenants* is {namespace: tenant} of the enrolled."""

    def __init__(self) -> None:
        self.kinds: "list[Kind]" = []
        self.kept: "list[tuple[Source, str, str]]" = []   # (rule, its namespace, why)
        self.tenants: "dict[str, str]" = {}
        self.thresholds: "dict[str, dict[str, float]]" = {}   # key → tenant → number
        self.defaults: "dict[str, float]" = {}

    def keep(self, source: Source, why: str, namespaces: Iterable[str] = ()) -> None:
        self.kept.append((source, ", ".join(sorted(namespaces)), why))

    def overrides(self) -> "dict[str, dict[str, float]]":
        """{tenant: {key: number}} where a tenant's chart had another number
        than the default."""
        out: "dict[str, dict[str, float]]" = defaultdict(dict)
        for key, numbers in sorted(self.thresholds.items()):
            for tenant, number in sorted(numbers.items()):
                if number != self.defaults[key]:
                    out[tenant][key] = number
        return dict(sorted(out.items()))


def _number(text: str) -> float:
    value = float(text)
    return int(value) if value.is_integer() else value


def _snake(name: str) -> str:
    name = re.sub(r"([a-z0-9])([A-Z])|([A-Z])([A-Z][a-z])", r"\1\3_\2\4", name)
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def threshold_key(alert: str, severity: Any) -> str:
    """The conf.d key of an alert's threshold: ``CNPGHighConnectionsWarning``,
    ``warning`` → ``migrated_warning_cnpg_high_connections``."""
    level = _snake(severity) if isinstance(severity, str) and "{{" not in severity else ""
    name = _snake(alert)
    if level and name.endswith("_" + level):
        name = name[:-len(level) - 1]
    key = KEY_PREFIX + "_".join(x for x in (level, name) if x)
    # The exporter reads `<key>_critical` as the critical tier of `<key>`.
    return key + "_alert" if key.endswith(CRITICAL_SUFFIX) else key


def _for_every_tenant(text: str, namespace: str) -> "str | None":
    """A label's or annotation's *text* with the namespace's name taken from
    the alert; None when the name is inside a template action, where the
    text cannot be replaced."""
    name = re.compile(rf"(?<![\w.-]){re.escape(namespace)}(?![\w-])")
    if any(name.search(a) for a in _ACTION.findall(text)):
        return None
    return name.sub("{{ $labels.%s }}" % LABEL, text)


def _texts(rule: dict, namespace: str, tenant: str) -> "tuple[dict, dict] | str":
    """The shared rule's (labels, annotations), or why it cannot have them."""
    labels = dict(rule.get("labels") or {})
    for name, own in ((LABEL, namespace), ("tenant", tenant)):
        if name in labels and labels.pop(name) != own:
            return f"its label `{name}` is not its own {name}"
    out = []
    for texts in (labels, rule.get("annotations") or {}):
        new = {k: _for_every_tenant(str(v), namespace) for k, v in texts.items()}
        if None in new.values():
            return f"a template in its text names the {LABEL}"
        out.append(new)
    return out[0], out[1]


def _namespace_of(alert: "_rule_checkup.Alert") -> "tuple[str | None, str]":
    """(the namespace *alert* is about, "") or (None, why there is none)."""
    if isinstance(alert.tree, _lib_consumer_read.InputRefused) or alert.tree is None:
        return None, "Prometheus refuses its expression"
    if alert.pattern == _rule_checkup.MANY_TENANTS or len(alert.tenants or ()) > 1:
        return None, "names several tenants, or their total"
    if alert.tenants:
        loose = _rule_checkup.unscoped_metrics(alert.tree, LABEL)
        if loose:
            return None, f"reads {', '.join(loose)} without `{LABEL}`"
        return next(iter(alert.tenants)), ""
    own = _rule_checkup.label_tenant(alert.rule, LABEL)
    if own and _rule_checkup.reads_everyone(alert, LABEL):
        return own, ""
    return None, f"does not say which `{LABEL}` it is about"


def plan(sources: "list[Source]", records: Iterable[str],
         tenant_of: "Callable[[str], str | None]") -> Plan:
    """*records*: the recording rules of the same files; *tenant_of*: the
    tenant a namespace belongs to, None for no tenant's."""
    out, records = Plan(), set(records)
    # The same alert twice in a namespace, from two objects: two installs,
    # which nothing in the data tells apart.
    defined = defaultdict(set)
    about = [_namespace_of(s.alert) for s in sources]
    for s, (namespace, _) in zip(sources, about):
        defined[(namespace, *_identity(s.alert))].add(s.alert.source)

    ready = []
    for s, (namespace, why) in zip(sources, about):
        alert = s.alert
        tenant = tenant_of(namespace) if namespace else None
        texts: "tuple[dict, dict] | str" = ""
        if namespace:
            own = set(_lib_consumer_read.shape_metric_names(alert.tree)) & records
            if len(defined[(namespace, *_identity(alert))]) > 1:
                why = f"more than one install in the `{LABEL}`"
            elif own:
                why = f"reads the recording rule {', '.join(sorted(own))} of the same files"
            elif s.group.get("limit"):
                why = "its group has a `limit`, which counts one tenant's alerts"
            elif tenant is None or not is_valid_tenant_id(tenant):
                why = f"its `{LABEL}` belongs to no tenant"
            else:
                texts = _texts(alert.rule, namespace, tenant)
                why = texts if isinstance(texts, str) else ""
        if why:
            out.keep(s, why, [namespace] if namespace else alert.tenants or ())
        else:
            ready.append((s, namespace, texts))

    answers = _lib_consumer_read.promql_share(
        LABEL, ENROLLED, [(str(s.alert.rule["expr"]), ns) for s, ns, _ in ready])
    kinds: "dict[str, Kind]" = {}
    for (s, namespace, (labels, annotations)), answer in zip(ready, answers):
        alert = s.alert
        if "conflict" in answer:
            out.keep(s, answer["conflict"], [namespace])
            continue
        rule = {"alert": alert.name,
                **{k: alert.rule[k] for k in ("for", "keep_firing_for") if alert.rule.get(k)},
                "labels": labels, "annotations": annotations}
        expr = (answer["left"], answer["op"]) if answer.get("number") else answer["expr"]
        group = {k: s.group.get(k) for k in ("interval", "query_offset")}
        same = repr(_ordered([rule, expr, answer.get("unlimited"), group]))
        kind = kinds.get(same)
        if kind is None:
            kind = kinds[same] = Kind(rule, answer, group)
            kind.note = _note(alert, answer)
        number = _number(answer["number"]) if answer.get("number") else None
        if kind.numbers.get(namespace, number) != number:
            out.keep(s, "the same alert, with another threshold, is shared already", [namespace])
            continue
        kind.sources[namespace] = s
        if number is not None:
            kind.numbers[namespace] = number
    out.kinds = list(kinds.values())
    _name_thresholds(out, tenant_of)
    out.kinds = [k for k in out.kinds if k.namespaces]
    out.tenants = {ns: tenant_of(ns) for ns in sorted(set().union(*(
        k.namespaces for k in out.kinds)))} if out.kinds else {}
    return out


def _ordered(value: Any) -> Any:
    """*value* with its mappings in key order, so equal ones print the same."""
    if isinstance(value, dict):
        return sorted((k, _ordered(v)) for k, v in value.items())
    return [_ordered(v) for v in value] if isinstance(value, (list, tuple)) else value


def _identity(alert: "_rule_checkup.Alert") -> tuple:
    return alert.name, (alert.rule.get("labels") or {}).get("severity")


def _note(alert: "_rule_checkup.Alert", answer: dict) -> str:
    """What the reader has to know before the shared rule replaces the copies."""
    notes = []
    if answer.get("unlimited"):
        notes.append(f"changed: {', '.join(answer['unlimited'])} had no condition on `{LABEL}`, "
                     "so each copy alerted on every tenant's series; now each tenant's own")
    fragile = _rule_checkup.fragile_matchings(alert.tree)
    if fragile:
        notes.append("if one tenant has two series for one match of "
                     f"{', '.join(fragile)}, the rule fails for every tenant")
    return "; ".join(notes)


def _name_thresholds(out: Plan, tenant_of: "Callable[[str], str | None]") -> None:
    """Give every kind with a threshold its conf.d key, and take out the
    namespaces whose number no conf.d can hold: one tenant's, that differ."""
    by_key = defaultdict(list)
    for kind in out.kinds:
        if kind.numbers:
            severity = kind.rule["labels"].get("severity")
            by_key[threshold_key(kind.rule["alert"], severity)].append(kind)
    for key, kinds in sorted(by_key.items()):
        # Two versions of a chart share the key: a tenant runs one of them.
        # Where one tenant has both, they are two alerts with a number each.
        together = Counter(t for k in kinds for t in {tenant_of(ns) for ns in k.namespaces})
        apart = max(together.values()) > 1
        for kind in kinds:
            kind.key = key
            if apart:
                kind.key = f"{key}_{_fingerprint(kind)}"
                # A threshold tuned under the plain key is not read any more.
                kind.note = "; ".join(x for x in (kind.note, (
                    f"a tenant has more than one alert of this name, so the threshold key is not {key}"
                    )) if x)
        named = defaultdict(list)
        for kind in kinds:
            named[kind.key].append(kind)
        for name, of in named.items():
            numbers = defaultdict(set)
            for kind in of:
                for ns, number in kind.numbers.items():
                    numbers[tenant_of(ns)].add(number)
            for kind in of:
                for ns in sorted(kind.namespaces):
                    if len(numbers[tenant_of(ns)]) > 1:
                        out.keep(kind.sources.pop(ns), "one tenant's namespaces have different "
                                 "thresholds for it", [ns])
            held = {t: next(iter(n)) for t, n in numbers.items() if len(n) == 1}
            if held:
                count = Counter(held.values())
                out.thresholds[name] = held
                out.defaults[name] = min(count, key=lambda n: (-count[n], n))


def _fingerprint(kind: Kind) -> str:
    """Six characters that stay the same for the same rule, whatever else a
    later run reads."""
    said = [kind.answer["left"], kind.answer["op"], kind.rule, kind.interval]
    return hashlib.sha256(repr(_ordered(said)).encode()).hexdigest()[:6]


# ---- what is written ----

def _only(label: str, names: Iterable[str], every: Iterable[str]) -> str:
    """The matcher that keeps *label* to *names* of *every*, "" for all."""
    names, rest = sorted(set(names)), sorted(set(every) - set(names))
    if not rest:
        return ""
    # both are DNS labels: nothing in them is a regex operator
    return (f'{{{label}=~"{"|".join(names)}"}}' if len(names) <= len(rest)
            else f'{{{label}!~"{"|".join(rest)}"}}')


def _threshold_expr(key: str, numbers: "dict[str, float]", default: float,
                    tenants: Iterable[str]) -> str:
    """The threshold of every tenant (ADR-112 §4): the live value; when the
    exporter is gone, its last one for an hour, then the chart's number."""
    live = (f'user_threshold{{component="{KEY_PREFIX[:-1]}",metric="{key[len(KEY_PREFIX):]}",'
            'severity="warning"}')
    by_number = defaultdict(list)
    for tenant in tenants:
        by_number[numbers.get(tenant, default)].append(tenant)
    chart = " or ".join(f"max by (tenant) (0 * {ENROLLED}{_only('tenant', of, tenants)} + {n})"
                        for n, of in sorted(by_number.items()))
    return (f"max by (tenant) ({live})\n"
            f"or on (tenant) (\n  max by (tenant) (last_over_time({live}[1h]))\n"
            "  unless on (tenant) da_tenant_namespace\n)\n"
            f"or on (tenant) (\n  ({chart})\n"
            "  unless on (tenant) last_over_time(da_tenant_namespace[1h])\n)")


def rule_groups(plan_: Plan) -> "list[dict]":
    """The shared rule file's groups."""
    tenants = sorted(set(plan_.tenants.values()))
    first = [{"record": ENROLLED, "expr": "vector(1)", "labels": {"tenant": t, LABEL: ns}}
             for ns, t in plan_.tenants.items()]
    first += [{"record": _RECORD_PREFIX + key[len(KEY_PREFIX):],
               "expr": _threshold_expr(key, numbers, plan_.defaults[key], tenants)}
              for key, numbers in sorted(plan_.thresholds.items())]
    groups = [{"name": "migrated-tenants", "rules": first}]
    of_timing = defaultdict(list)
    for kind in plan_.kinds:
        who = ENROLLED + _only(LABEL, kind.namespaces, plan_.tenants)
        if kind.key:
            expr = (f"({kind.answer['left']})\n{kind.answer['op']} on ({LABEL}) group_left (tenant) (\n"
                    f"  {who} * on (tenant) group_left () {_RECORD_PREFIX}{kind.key[len(KEY_PREFIX):]}\n)")
        else:
            expr = f"({kind.answer['expr']})\n* on ({LABEL}) group_left (tenant) {who}"
        rule = {"alert": kind.rule["alert"], "expr": expr,
                **{k: v for k, v in kind.rule.items() if k != "alert" and v}}
        of_timing[tuple(sorted((k, str(v)) for k, v in kind.interval.items() if v))].append(rule)
    for timing, rules in of_timing.items():
        groups.append({"name": "-".join(["migrated-alerts", *(f"{k}-{v}" for k, v in timing)]),
                       **dict(timing), "rules": rules})
    return groups


class _Dumper(yaml.SafeDumper):
    """Several lines of PromQL or prose are written as lines."""


_Dumper.add_representer(str, lambda d, s: d.represent_scalar(
    "tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))


def render(plan_: Plan) -> str:
    """The shared rule file. Read back by Prometheus' own loader before it is
    returned: a file it refuses is this module's fault, never the output."""
    text = ("# Written by onboard --share-rules (ADR-112). Do not edit: change the source rules\n"
            "# and run it again. Merge the thresholds into conf.d BEFORE loading this file, and\n"
            "# do not load it beside the original rules yet: both would notify.\n"
            + yaml.dump({"groups": rule_groups(plan_)}, Dumper=_Dumper, sort_keys=False,
                        allow_unicode=True, width=1000))
    (read,) = _lib_consumer_read.prometheus_rule_text_results([("shared-rules.yaml", text)])
    if read.problem is not None:
        raise RuntimeError(f"the shared rules do not load: {read.problem}")
    return text


def rows(plan_: Plan) -> "list[dict]":
    """One entry per shared rule, then one per original rule left as it was,
    with what finds it: every other original is replaced."""
    out = []
    for kind in plan_.kinds:
        numbers = plan_.thresholds.get(kind.key, {})
        mine = {plan_.tenants[ns] for ns in kind.namespaces}
        out.append({"alert": kind.rule["alert"], "result": SHARED, "namespaces": len(kind.namespaces),
                    "threshold_key": kind.key, "default": plan_.defaults.get(kind.key),
                    "overrides": sum(1 for t in mine if kind.key
                                     and numbers[t] != plan_.defaults[kind.key]),
                    "detail": kind.note, "namespace": "", "source": "", "expr": ""})
    out += [{"alert": s.alert.name, "result": KEPT, "namespaces": None, "threshold_key": "",
             "default": None, "overrides": None, "detail": why, "namespace": namespace,
             "source": s.alert.source, "expr": str(s.alert.rule.get("expr"))}
            for s, namespace, why in plan_.kept]
    return out


def lines(plan_: Plan) -> "list[str]":
    """The plan as the summary prints it."""
    copies = sum(len(k.namespaces) for k in plan_.kinds)
    out = [f"Shared: {copies} rule(s) of {len(plan_.tenants)} {LABEL}(s) became "
           f"{len(plan_.kinds)} alert(s), {len(plan_.defaults)} with a threshold in conf.d"]
    out += [f"  {k.rule['alert']}: {k.note}" for k in plan_.kinds if k.note]
    out.append(f"Kept as they are: {len(plan_.kept)} rule(s)")
    kept = Counter((s.alert.name, why) for s, _, why in plan_.kept)
    out += [f"  {name}: {why} [{n} rule(s)]" for (name, why), n in kept.items()]
    return out
