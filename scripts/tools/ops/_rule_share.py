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
from typing import Any, Callable, Iterable, Iterator, NamedTuple

import yaml

import _lib_consumer_read
import _rule_checkup
from _grar_routes import MIGRATED_LABEL, MIGRATED_VALUE
from _registry_lib import CRITICAL_SUFFIX
from _lib_validation import is_valid_tenant_id

#: The label that tells the tenants apart: the scrape writes it, an
#: application cannot (ADR-112 §2).
LABEL = "namespace"
ENROLLED = "migrated:tenant_namespace:info"
#: Its label that holds the name the namespace's chart was installed as, where
#: a shared rule needs it.
INSTALL = "migrated_install"
#: Where a series' own `tenant` goes: the alert's `tenant` is the one its
#: namespace belongs to. Overwritten without a copy, it would be lost, and two
#: series that only it tells apart would fail the rule for every tenant. Not
#: `exported_tenant`, which a scrape that writes `tenant` has taken already.
OWN_TENANT = "migrated_tenant"
#: A threshold's conf.d key is ``migrated_<severity>_<alert>``; the exporter
#: serves it as component="migrated", metric=<the rest>. The severity comes
#: first because a key that ends in ``_critical`` means something else there.
KEY_PREFIX = "migrated_"
_RECORD_PREFIX = "migrated:threshold:"
#: One series per shared alert and namespace it answers for, recorded in its
#: group: that the group ran, for whom, and with which rule. Its `rule` is
#: ``version``'s.
RUNS = "migrated:rule:info"
TENANTS = "migrated-tenants"     # the group of those before it

#: A shared rule; an original it replaces; an original alert and a recording
#: rule that stay.
SHARED, REPLACED, KEPT, RECORDING = "shared", "replaced", "kept", "recording"
#: The report's columns (shared-rules.csv), one row per entry of ``rows``.
COLUMNS = ("alert", "severity", "result", "namespaces", "threshold_key", "default", "overrides", "detail",
           "tenant", "namespace", "source", "expr")
_ALERTS = {"ALERTS", "ALERTS_FOR_STATE"}
NAMED = "--keep names it"     # why one of its alerts stays
ANY = "*"

# A comment, or an action, which a `}}` inside a string does not end.
_ACTION = re.compile(r"""\{\{(?:-?\s*/\*.*?\*/\s*-?
    |(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`|[^"'`])*?)\}\}""", re.S | re.X)
# `.Labels` is the alert's only where no action gives `.` another meaning: in
# `range query "x"` it is the sample's, and so is `(…).Labels` or `$x.Labels`.
_ALERTS_TENANT = re.compile(r"(\$labels\.|\$\.Labels\.)tenant\b")
_ALERTS_TENANT_BY_DOT = re.compile(r"(\$labels\.|(?:\$|(?<![\w$)]))\.Labels\.)tenant\b")
_MOVES_DOT = re.compile(r"\b(?:range|with|define|block|template)\b")
_SAYS_TENANT = re.compile(r"(?<!\$)(?<!xternalLabels\.)\btenant\b")
_INSTALL_NAME = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")


class Source(NamedTuple):
    """One rule as read: *alert* (a recording rule too) and the *group* that holds it."""
    alert: "_rule_checkup.Alert"
    group: dict


class Keep(NamedTuple):
    """Alerts --keep leaves with the originals: *namespace* or ``ANY``,
    *severity* None for every one."""
    namespace: str
    alert: str
    severity: "str | None" = None

    def names(self, alert: "_rule_checkup.Alert", namespaces: Iterable[str]) -> bool:
        name, severity = _identity(alert)
        return (self.alert == name and self.severity in (None, severity)
                and (self.namespace == ANY or self.namespace in namespaces))

    def __str__(self) -> str:
        return f"{self.namespace}/{self.alert}" + (f" ({self.severity})" if self.severity else "")


class KeepError(ValueError):
    """A --keep list that does not say which alerts stay."""


def keep_list(document: "list[Any]") -> "list[Keep]":
    """What a --keep file, read, says."""
    out = []
    for n, entry in enumerate(document, 1):
        if not isinstance(entry, dict) or not {"namespace", "alert"} <= set(entry) <= set(Keep._fields):
            raise KeepError(f"entry {n} is not a mapping with `namespace`, `alert` and, if wanted, `severity`")
        wrong = [k for k, v in entry.items() if not isinstance(v, str) or not v]
        if wrong:
            raise KeepError(f"entry {n}: {', '.join(wrong)} must be text")
        out.append(Keep(**entry))
    return out


class Left(NamedTuple):
    """An original that stays: *namespace* and *tenant* as the report has them."""
    source: Source
    namespace: str
    tenant: str
    why: str


class Kind:
    """The copies that become one rule."""

    def __init__(self, rule: dict, answer: dict, interval: "str | None") -> None:
        self.rule, self.answer, self.interval = rule, answer, interval
        self.numbers: "dict[str, float]" = {}   # namespace → its copy's threshold
        self.sources: "dict[str, Source]" = {}  # namespace → the rule it came from
        self.copies: "list[Source]" = []        # all of them: a namespace may have it twice
        self.note = ""
        self.key = ""       # its threshold's conf.d key, "" when it has none
        self.says = ""      # what each of its copies says (`_Copy.says`)

    @property
    def namespaces(self) -> "set[str]":
        return set(self.sources)


class Plan:
    """What a run writes. *tenants* is {namespace: tenant} of the enrolled."""

    def __init__(self) -> None:
        self.kinds: "list[Kind]" = []
        self.kept: "list[Left]" = []
        self.records: "list[Left]" = []        # the recording rules: none is shared
        self.tenants: "dict[str, str]" = {}
        self.installs: "dict[str, str]" = {}   # namespace → its chart's name, where used
        self.thresholds: "dict[str, dict[str, float]]" = {}   # key → tenant → number
        self.defaults: "dict[str, float]" = {}
        self.tenant_of: "Callable[[str], str | None]" = lambda namespace: None

    def left(self, source: Source, why: str, namespaces: Iterable[str]) -> Left:
        names = sorted(namespaces)
        return Left(source, ", ".join(names), ", ".join(sorted({
            t for t in map(self.tenant_of, names) if t is not None})), why)

    def keep(self, source: Source, why: str, namespaces: Iterable[str] = ()) -> None:
        self.kept.append(self.left(source, why, namespaces))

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


def _for_every_tenant(text: str, namespace: str, install: str) -> "str | None":
    """A label's or annotation's *text* with the namespace's name, and the
    *install*'s ("": none), taken from the alert; None when one is where a
    template action cannot be written: inside another, or after a ``{``."""
    said = [(namespace, r"(?![\w-])", LABEL)]
    if install and install != namespace:
        said.append((install, r"(?!\w)", INSTALL))   # `pg-rw` is the install's too
    said.sort(key=lambda x: -len(x[0]))
    names = re.compile(r"(?<![\w.-])(?:%s)" % "|".join(
        f"({re.escape(name)}{end})" for name, end, _ in said))
    if any(names.search(a) for a in _ACTION.findall(text)):
        return None
    if any(text[:m.start()].endswith("{") for m in names.finditer(text)):
        return None
    return names.sub(lambda m: "{{ $labels.%s }}" % said[m.lastindex - 1][2], text)


def _own_tenant(text: str) -> "str | None":
    """*text*, reading the series' own `tenant` where the shared rule puts it;
    None when a template says `tenant` and it is not clear that it means that."""
    moved = any(_MOVES_DOT.search(a) for a in _ACTION.findall(text))
    reads = _ALERTS_TENANT if moved else _ALERTS_TENANT_BY_DOT
    text = _ACTION.sub(lambda m: reads.sub(rf"\g<1>{OWN_TENANT}", m[0]), text)
    unread = _ACTION.sub("", text)     # a `{{` left here is one this could not read
    said = [*_ACTION.findall(text), *([unread] if "{{" in unread else [])]
    return None if any(_SAYS_TENANT.search(a) for a in said) else text


def _texts(rule: dict, namespace: str, tenant: str, install: str = "") -> "tuple[dict, dict] | str":
    """The shared rule's (labels, annotations), or why it cannot have them."""
    labels = dict(rule.get("labels") or {})
    if MIGRATED_LABEL in labels:
        return f"it has the label `{MIGRATED_LABEL}`, which tells a migrated alert from its original"
    for name, own in ((LABEL, namespace), ("tenant", tenant)):
        if name in labels and labels.pop(name) != own:
            return f"its label `{name}` is not its own {name}"
    out = []
    for texts in (labels, rule.get("annotations") or {}):
        new = {k: _for_every_tenant(str(v), namespace, install) for k, v in texts.items()}
        if None in new.values():
            return f"its text names the {LABEL} inside a template, or after a `{{`"
        new = {k: _own_tenant(v) for k, v in new.items()}
        if None in new.values():
            return "its text reads the label `tenant` in a way that cannot be rewritten"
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


def _leading(text: str) -> "list[str]":
    """*text* and what each of its dashes ends: ``pg-alert-rules``,
    ``pg-alert``, ``pg``."""
    parts = text.split("-")
    return ["-".join(parts[:n]) for n in range(len(parts), 0, -1)]


def _install_names(sources: "Iterable[tuple[Source, str]]") -> "dict[str, str]":
    """{namespace: the name its chart was installed as}, for those whose rules
    say it: a name that their object, a group or a label carries, and that
    conditions of theirs are about. The one in the most conditions, then the
    longest (``shop-db`` rather than ``shop``)."""
    said, values = defaultdict(set), defaultdict(list)
    for source, namespace in sources:
        labels = source.alert.rule.get("labels") or {}
        for text in (getattr(source.group, "object_name", ""),
                     *str(source.group.get("name", "")).split("/"),
                     *(str(v) for k, v in labels.items() if k not in (LABEL, "tenant", "severity"))):
            said[namespace].update(_leading(text))
        values[namespace] += [m["value"] for n in _lib_consumer_read.shape_nodes(source.alert.tree)
                              for m in n.get("matchers") or []
                              if m["name"] not in (LABEL, "__name__") and m["type"] in ("=", "=~")]
    out = {}
    for namespace, names in said.items():
        found = {}
        for name in filter(_INSTALL_NAME.fullmatch, names):
            about = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
            n = sum(1 for v in values[namespace] if about.search(v))
            if n:
                found[name] = n
        if found:
            out[namespace] = max(found, key=lambda x: (found[x], len(x), x))
    return out


class _Copy(NamedTuple):
    """One namespace's rule as every tenant's: what it *says*, equal for the
    copies that are one rule, and the parts it is written from."""
    says: str
    rule: dict
    answer: dict
    timing: dict


def _copy(source: Source, texts: "tuple[dict, dict]", answer: dict) -> _Copy:
    alert = source.alert
    rule = {"alert": alert.name,
            **{k: alert.rule[k] for k in ("for", "keep_firing_for") if alert.rule.get(k)},
            "labels": texts[0], "annotations": texts[1]}
    expr = (answer["left"], answer["op"]) if answer.get("number") else answer["expr"]
    timing = {k: source.group.get(k) for k in ("interval", "query_offset")}
    return _Copy(repr(_ordered([rule, expr, answer.get("unlimited"), timing])), rule, answer, timing)


def _without_names(ready: "list[tuple[Source, str, tuple]]", installs: "dict[str, str]",
                   tenant_of: "Callable[[str], str | None]") -> "list[_Copy | None]":
    """Every rule of *ready* with its chart's name taken out as well; None
    where it has none, or one that cannot be."""
    asked = []
    for i, (s, ns, _) in enumerate(ready):
        if ns in installs:
            texts = _texts(s.alert.rule, ns, tenant_of(ns), installs[ns])
            if not isinstance(texts, str):
                asked.append((i, texts))
    answers = _lib_consumer_read.promql_share(
        LABEL, ENROLLED, [(str(ready[i][0].alert.rule["expr"]), ready[i][1], installs[ready[i][1]])
                          for i, _ in asked], INSTALL)
    out: "list[_Copy | None]" = [None] * len(ready)
    for (i, texts), answer in zip(asked, answers):
        if "conflict" not in answer:
            out[i] = _copy(ready[i][0], texts, answer)
    return out


def plan(sources: "list[Source]", recording: "list[Source]",
         tenant_of: "Callable[[str], str | None]", keep: "Iterable[Keep]" = ()) -> Plan:
    """*recording*: the recording rules of the same files; *tenant_of*: the
    tenant a namespace belongs to, None for no tenant's; *keep*: what stays
    with the originals. Raises ``KeepError`` for an entry that names no alert:
    what it was meant to keep would be shared."""
    out, records, unused = Plan(), {str(r.alert.rule["record"]) for r in recording}, set(keep)
    out.tenant_of = tenant_of
    keep = frozenset(unused)
    # The same alert twice in a namespace, from two objects: two installs,
    # which nothing in the data tells apart.
    defined = defaultdict(set)
    about = [_namespace_of(s.alert) for s in sources]
    for s, (namespace, _) in zip(sources, about):
        defined[(namespace, *_identity(s.alert))].add(s.alert.source)

    ready, stay = [], set()     # *stay*: id of those --keep names
    for s, (namespace, why) in zip(sources, about):
        alert = s.alert
        named = {k for k in keep if k.names(alert, [namespace] if namespace else alert.tenants or ())}
        unused -= named
        if named:
            out.keep(s, NAMED, [namespace] if namespace else alert.tenants or ())
            stay.add(id(s))
        tenant = tenant_of(namespace) if namespace else None
        texts: "tuple[dict, dict] | str" = ""
        if namespace:
            own = _reads(s, records)
            if len(defined[(namespace, *_identity(alert))]) > 1:
                why = f"more than one install in the `{LABEL}`"
            elif own:
                why = f"reads the recording rule {', '.join(sorted(own))} of the same files"
            elif _reads(s, _ALERTS):
                why = "reads the alerts themselves, whose labels change when they are shared"
            elif s.group.get("limit"):
                why = "its group has a `limit`, which counts one tenant's alerts"
            elif tenant is None or not is_valid_tenant_id(tenant):
                why = f"its `{LABEL}` belongs to no tenant"
            else:
                texts = _texts(alert.rule, namespace, tenant)
                why = texts if isinstance(texts, str) else ""
        if not why:
            ready.append((s, namespace, texts))
        elif not named:
            out.keep(s, why, [namespace] if namespace else alert.tenants or ())
    if unused:
        said = f"no alert of these rules is {', '.join(sorted(map(str, unused)))}"
        vague = {s.alert.name for s, (ns, _) in zip(sources, about) if not ns and not s.alert.tenants}
        if vague & {k.alert for k in unused}:
            said += (f". {', '.join(sorted(vague & {k.alert for k in unused}))} does not say which `{LABEL}` it is "
                     "about, and stays without --keep")
        raise KeepError(said)

    answers = _lib_consumer_read.promql_share(
        LABEL, ENROLLED, [(str(s.alert.rule["expr"]), ns, "") for s, ns, _ in ready], INSTALL)
    # Those --keep names are read like the others, here and below, and then
    # left out: what is asked for one rule changes no other, nor its key.
    installs = _install_names([(s, ns) for s, ns, _ in ready])
    unnamed = _without_names(ready, installs, tenant_of)
    copies = [None if "conflict" in a else _copy(s, texts, a)
              for (s, _, texts), a in zip(ready, answers)]
    # Where only the name sets rules apart, they are one without it. Reading
    # the name off every series is work, so nothing else is written that way.
    apart = defaultdict(set)
    for copy, other in zip(copies, unnamed):
        if copy and other:
            apart[other.says].add(copy.says)
    kinds: "dict[str, Kind]" = {}
    also: "dict[str, dict[str, set]]" = defaultdict(lambda: defaultdict(set))
    for (s, namespace, _), answer, copy, other in zip(ready, answers, copies, unnamed):
        if copy is None:
            if id(s) not in stay:
                out.keep(s, answer["conflict"], [namespace])
            continue
        if other and len(apart[other.says]) > 1:
            copy = other
            if id(s) not in stay:
                out.installs[namespace] = installs[namespace]
        answer = copy.answer
        if id(s) in stay:
            if answer.get("number"):
                key = threshold_key(s.alert.name, copy.rule["labels"].get("severity"))
                also[key][copy.says].add(tenant_of(namespace))
            continue
        kind = kinds.get(copy.says)
        if kind is None:
            kind = kinds[copy.says] = Kind(copy.rule, answer, copy.timing)
            kind.note, kind.says = _note(s.alert, answer), copy.says
        number = _number(answer["number"]) if answer.get("number") else None
        if kind.numbers.get(namespace, number) != number:
            out.keep(s, "the same alert, with another threshold, is shared already", [namespace])
            continue
        kind.sources[namespace] = s
        kind.copies.append(s)
        if number is not None:
            kind.numbers[namespace] = number
    out.kinds = list(kinds.values())
    _name_thresholds(out, tenant_of, also)
    out.kinds = [k for k in out.kinds if k.namespaces]
    out.tenants = {ns: tenant_of(ns) for ns in sorted(set().union(*(
        k.namespaces for k in out.kinds)))} if out.kinds else {}
    _note_severities(out, sources, about)
    out.records = [_recording(out, r, [x.source for x in out.kept] + recording, sources) for r in recording]
    return out


# [[:alpha:]] is RE2's; Python takes it for another set, without a word.
_BRACKET = re.compile(r"\\.|\[\^?\]?(?:\[:\^?\w+:\]|\\.|[^\]\\])*\]", re.DOTALL)
_CLASS = re.compile(r"\[:(\^?\w+):\]")
_SETS = {"alnum": "0-9A-Za-z", "alpha": "A-Za-z", "digit": "0-9", "lower": "a-z", "upper": "A-Z",
         "word": "0-9A-Za-z_", "xdigit": "0-9A-Fa-f"}


def _python_set(bracket: "re.Match[str]") -> str:
    """A bracket expression with its classes spelt out; KeyError for one of
    punctuation, blanks or what is not in a class."""
    return bracket[0][:1] + _CLASS.sub(lambda m: _SETS[m[1]], bracket[0][1:])


def _takes(matcher: dict, name: str) -> bool:
    """Whether a matcher of ``__name__`` lets *name* through."""
    try:
        same = (name == matcher["value"] if matcher["type"] in ("=", "!=")
                else re.fullmatch(_BRACKET.sub(_python_set, matcher["value"]), name) is not None)
    except (re.error, KeyError):     # RE2's own: not known, so it may
        return True
    return same is (matcher["type"] in ("=", "=~"))


def _reads(source: Source, names: "Iterable[str]") -> "set[str]":
    """Those of *names* that *source* may read, by name or by a pattern of it."""
    tree = source.alert.tree
    if tree is None or isinstance(tree, _lib_consumer_read.InputRefused):
        return set()
    of = [[m for m in n["matchers"] if m["name"] == "__name__"]
          for n in _lib_consumer_read.shape_nodes(tree) if n.get("matchers")]
    return {name for name in names if any(all(_takes(m, name) for m in some) for some in of)}


def _recording(out: Plan, record: Source, stay: "list[Source]", sources: "list[Source]") -> Left:
    """*record*, and which of the rules that *stay* read it, or of all the
    *sources* name it in a text, as `{{ query "…" }}` does."""
    name = record.alert.rule["record"]
    readers = sorted({s.alert.name or str(s.alert.rule["record"]) for s in stay
                      if s.alert.rule.get("record") != name and _reads(s, [name])})
    word = re.compile(rf"(?<![\w:]){re.escape(name)}(?![\w:])")
    texts = sorted({x.alert.name for x in sources for field in ("labels", "annotations")
                    if any(word.search(str(v)) for v in (x.alert.rule.get(field) or {}).values())})
    own = _rule_checkup.label_tenant(record.alert.rule, LABEL)
    said = ([f"read by {', '.join(readers)}, which stay"] if readers else []) + (
        [f"named in the text of {', '.join(texts)}"] if texts else [])
    return out.left(record, "; ".join(said) or "no alert that stays reads it; a dashboard or another file may",
                    record.alert.tenants or ([own] if own else ()))


def _note_severities(out: Plan, sources: "list[Source]", about: "list[tuple[str | None, str]]") -> None:
    """Say of a shared alert that the same one exists at another severity: the
    inhibit rules generate-routes writes take no migrated alert for a source, so
    the critical one stops holding back the warning once the tenant is switched."""
    levels = defaultdict(set)
    for s, (ns, _) in zip(sources, about):
        name, severity = _identity(s.alert)
        levels[name, ns].add(str(severity or "none"))
    for kind in out.kinds:
        name, severity = kind.rule["alert"], str(kind.rule["labels"].get("severity") or "none")
        others = sorted(set().union(*(levels[name, ns] for ns in kind.namespaces)) - {severity})
        if others:
            kind.note = "; ".join(x for x in (kind.note, (
                f"an inhibit rule whose source leaves out {MIGRATED_LABEL}, as generate-routes wants, no longer "
                f"lets this one silence {name} at severity {', '.join(others)} once the tenant is switched: "
                "only one that stays still does")) if x)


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


def _name_thresholds(out: Plan, tenant_of: "Callable[[str], str | None]",
                     also: "dict[str, dict[str, set]]") -> None:
    """Give every kind with a threshold its conf.d key, and take out the
    namespaces whose number no conf.d can hold: one tenant's, that differ.
    *also*: {key: {what it says: tenants}} of the alerts --keep names. They
    count for the name: a tenant's value under it would be read no more."""
    by_key = defaultdict(list)
    for kind in out.kinds:
        if kind.numbers:
            severity = kind.rule["labels"].get("severity")
            by_key[threshold_key(kind.rule["alert"], severity)].append(kind)
    for key, kinds in sorted(by_key.items()):
        # Two versions of a chart share the key: a tenant runs one of them.
        # Where one tenant has both, they are two alerts with a number each.
        has = defaultdict(set, {says: set(of) for says, of in also.get(key, {}).items()})
        for k in kinds:
            has[k.says] |= {tenant_of(ns) for ns in k.namespaces}
        together = Counter(t for of in has.values() for t in of)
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
                        del kind.sources[ns]
                        for s in [s for s in kind.copies if _namespace_of(s.alert)[0] == ns]:
                            kind.copies.remove(s)
                            out.keep(s, "one tenant's namespaces have different thresholds for it", [ns])
            held = {t: next(iter(n)) for t, n in numbers.items() if len(n) == 1}
            if held:
                count = Counter(held.values())
                out.thresholds[name] = held
                out.defaults[name] = min(count, key=lambda n: (-count[n], n))


def _fingerprint(kind: Kind) -> str:
    """Six characters that stay the same for the same shared rule, whatever
    else a later run reads. A rule that gets its install's name taken out,
    because another name joined, is another rule."""
    return hashlib.sha256(kind.says.encode()).hexdigest()[:6]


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


def _tenants_kept(exprs: "list[str]") -> "list[str]":
    """*exprs*, each with the `tenant` its series may come with kept as
    ``OWN_TENANT``. One that proves to yield none stays as it is: the copy is
    work for every series."""
    flows = _lib_consumer_read.promql_label_flow("tenant", exprs, metrics={}, jobs=())
    return [e if flow["presence"] == "never"
            else f'label_replace({e}, "{OWN_TENANT}", "$1", "tenant", "(.+)")'
            for e, flow in zip(exprs, flows)]


def by_timing(plan_: Plan) -> "dict[tuple, list[Kind]]":
    """The kinds as the file has them: {its group's timing: its alerts}."""
    out = defaultdict(list)
    for kind in plan_.kinds:
        out[tuple(sorted((k, str(v)) for k, v in kind.interval.items() if v))].append(kind)
    return out


def rule_groups(plan_: Plan) -> "list[dict]":
    """The shared rule file's groups."""
    tenants = sorted(set(plan_.tenants.values()))
    first = [{"record": ENROLLED, "expr": "vector(1)", "labels": {
        "tenant": t, LABEL: ns, **({INSTALL: plan_.installs[ns]} if ns in plan_.installs else {})}}
             for ns, t in plan_.tenants.items()]
    first += [{"record": _RECORD_PREFIX + key[len(KEY_PREFIX):],
               "expr": _threshold_expr(key, numbers, plan_.defaults[key], tenants)}
              for key, numbers in sorted(plan_.thresholds.items())]
    groups = [{"name": TENANTS, "rules": first}]
    written = {}
    answers = _tenants_kept([k.answer["left"] if k.key else k.answer["expr"] for k in plan_.kinds])
    for kind, answer in zip(plan_.kinds, answers):
        who = ENROLLED + _only(LABEL, kind.namespaces, plan_.tenants)
        texts = [*kind.rule["labels"].values(), *kind.rule["annotations"].values()]
        adds = ", ".join(["tenant"] + [INSTALL] * any(f"$labels.{INSTALL} " in t for t in texts))
        if kind.key:
            expr = (f"({answer})\n{kind.answer['op']} on ({LABEL}) group_left ({adds}) (\n"
                    f"  {who} * on (tenant) group_left () {_RECORD_PREFIX}{kind.key[len(KEY_PREFIX):]}\n)")
        else:
            expr = f"({answer})\n* on ({LABEL}) group_left ({adds}) {who}"
        # Not in `kind.rule`: what names a threshold's key is made from that.
        rule = {"alert": kind.rule["alert"], "expr": expr,
                **{k: v for k, v in kind.rule.items() if k != "alert" and v},
                "labels": {**kind.rule["labels"], MIGRATED_LABEL: MIGRATED_VALUE}}
        written[id(kind)] = rule, {"record": RUNS, "expr": who, "labels": {
            "alertname": rule["alert"], "rule": version(rule)}}
    for timing, kinds in by_timing(plan_).items():
        groups.append({"name": "-".join(["migrated-alerts", *(f"{k}-{v}" for k, v in timing)]),
                       **dict(timing), "rules": [written[id(k)][n] for n in (0, 1) for k in kinds]})
    return groups


#: ``_only``'s matcher of the namespaces a rule answers for.
_WHO = re.compile(re.escape(ENROLLED) + r'\{%s[=!]~"[^"]*"\}' % LABEL)


def version(rule: dict) -> str:
    """Twelve characters that change with what *rule*, as the file has it,
    fires on and with its labels: what its alerts are stored with. Its texts
    do not change them, nor does which namespaces it answers for: one that
    joins or leaves does not restart the others' time (``RUNS`` has each)."""
    says = {k: str(rule[k]) for k in ("alert", "expr", "for", "keep_firing_for") if rule.get(k)}
    says["expr"] = _WHO.sub(ENROLLED, says["expr"])
    says["labels"] = repr(_ordered({k: str(v) for k, v in rule["labels"].items()}))
    return hashlib.sha256(repr(_ordered(says)).encode()).hexdigest()[:12]


class _Dumper(yaml.SafeDumper):
    """Several lines of PromQL or prose are written as lines."""


_Dumper.add_representer(str, lambda d, s: d.represent_scalar(
    "tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))


def render(plan_: Plan) -> str:
    """The shared rule file. Read back by Prometheus' own loader before it is
    returned: a file it refuses is this module's fault, never the output."""
    text = ("# Written by onboard --share-rules (ADR-112). Do not edit: change the source rules\n"
            "# and run it again. Merge the thresholds into conf.d BEFORE loading this file, and\n"
            f"# route {MIGRATED_LABEL}=\"{MIGRATED_VALUE}\" to a receiver that notifies no one: until the\n"
            "# original rules are gone, both would notify.\n"
            + yaml.dump({"groups": rule_groups(plan_)}, Dumper=_Dumper, sort_keys=False,
                        allow_unicode=True, width=1000))
    (read,) = _lib_consumer_read.prometheus_rule_text_results([("shared-rules.yaml", text)])
    if read.problem is not None:
        raise RuntimeError(f"the shared rules do not load: {read.problem}")
    return text


def rows(plan_: Plan) -> "list[dict]":
    """One entry per shared rule, then one per original, with what finds it:
    those replaced, which go once their tenant is switched, and those that stay."""
    out = []
    for kind in plan_.kinds:
        numbers = plan_.thresholds.get(kind.key, {})
        mine = {plan_.tenants[ns] for ns in kind.namespaces}
        out.append({"alert": kind.rule["alert"], "severity": str(kind.rule["labels"].get("severity") or ""),
                    "result": SHARED, "namespaces": len(kind.namespaces),
                    "threshold_key": kind.key, "default": plan_.defaults.get(kind.key),
                    "overrides": sum(1 for t in mine if kind.key
                                     and numbers[t] != plan_.defaults[kind.key]),
                    "detail": kind.note, "tenant": "", "namespace": "", "source": "", "expr": ""})
    replaced = [plan_.left(s, "", [str(_namespace_of(s.alert)[0])]) for k in plan_.kinds for s in k.copies]
    keys = {id(s): k.key for k in plan_.kinds for s in k.copies}
    for result, of in ((REPLACED, replaced), (KEPT, plan_.kept), (RECORDING, plan_.records)):
        for s, namespace, tenant, why in of:
            if result != REPLACED and _reads(s, _ALERTS):
                why += (f'; it reads alerts: give those conditions {MIGRATED_LABEL}="" before the shared rules '
                        "are loaded, and take it out when the originals of the alerts it reads go")
            out.append({"alert": s.alert.name or str(s.alert.rule["record"]), "severity": str(_identity(s.alert)[1] or ""),
                        "result": result, "namespaces": None, "threshold_key": keys.get(id(s), ""),
                        "default": None, "overrides": None, "detail": why,
                        "tenant": tenant, "namespace": namespace, "source": s.alert.source,
                        "expr": str(s.alert.rule.get("expr"))})
    return out


def _each(rows_: "Iterable[dict]") -> "Iterator[tuple[tuple[str, str, str], dict]]":
    """((alert, namespace, severity), its row) of every original alert."""
    for r in rows_:
        if r["result"] in (REPLACED, KEPT):
            for ns in filter(None, r["namespace"].split(", ")):
                yield (r["alert"], ns, r["severity"]), r


def whole(rows_: "list[dict]") -> bool:
    """Whether a report as read has every row: of each shared alert, as many
    originals as it says it has namespaces, and no row cut short."""
    if any(v is None for r in rows_ for v in r.values()):
        return False
    says, has = Counter(), Counter()
    for r in rows_:
        if r["result"] == SHARED:
            says[r["alert"]] += int(r["namespaces"]) if r["namespaces"].isdecimal() else -1
        elif r["result"] == REPLACED:
            has[r["alert"]] += 1
    return all(has[k] >= n >= 0 for k, n in says.items())


def _one_severity(before: "Iterable[dict]", after: "Iterable[dict]") -> "list[dict]":
    """*before*, an entry per alert and namespace, with the severity *after*
    has for it where the chart changed that and not its expression."""
    left = Counter((*key, r["expr"]) for key, r in _each(after))
    out = []
    for key, r in _each(before):
        out.append({**r, "namespace": key[1]})
        if left[*key, r["expr"]] > 0:
            left[*key, r["expr"]] -= 1
            out[-1] = {**out[-1], "same": True}
    for r in out:
        if not r.pop("same", False):
            now = next((k for k, n in left.items() if n > 0 and (k[0], k[1], k[3]) == (
                r["alert"], r["namespace"], r["expr"])), None)
            if now:
                left[now] -= 1
                r["severity"] = now[2]
    return out


def unshared(before: "Iterable[dict]", after: "Iterable[dict]") -> "tuple[list, dict, list]":
    """What ``rows`` *before* has as shared and *after* has not, each as
    (alert, namespace, severity): those --keep now names, those that stay for
    another reason ({…: why}), and those that are in no rule any more.

    Each is followed by its expression. One whose expression is in no rule now
    was changed when there is a new one to be it, and is gone when not."""
    def count(rows_: "Iterable[dict]") -> "tuple[dict, dict]":
        of, why = defaultdict(lambda: defaultdict(Counter)), {}     # {alert: {how: {expression: rules}}}
        for key, r in _each(rows_):
            how = NAMED if r["detail"].startswith(NAMED) else r["result"]
            of[key][how][r["expr"]] += 1
            why[key, r["expr"]] = r["detail"]
        return of, why
    (was, _), (now, why) = count(_one_severity(before, after)), count(after)
    named, stays, gone = [], {}, []
    for key, had in sorted(was.items()):
        has = now[key]
        more = {how: has[how] - had[how] for how in (REPLACED, NAMED, KEPT)}
        new = sum((has[h] for h in more), Counter()) - sum((had[h] for h in more), Counter())
        changed = []
        for expr, n in (had[REPLACED] - has[REPLACED]).items():
            for how in (NAMED, KEPT):       # the same rule, left where it is now
                here = min(n, more[how][expr])
                more[how][expr] -= here
                n -= here
                if here and how == NAMED:
                    named.append(key)
                elif here:
                    stays[key] = why[key, expr]
            changed += [expr] * n
        for _ in changed:
            how, to = next(((h, e) for h in (REPLACED, NAMED, KEPT) for e, n in new.items()
                            if n > 0 and more[h][e] > 0), (None, ""))
            if how is None:
                gone.append(key)
                continue
            new[to] -= 1
            more[how][to] -= 1
            if how == NAMED:
                named.append(key)
            elif how == KEPT:
                stays[key] = why[key, to]
    return sorted(set(named)), stays, sorted(set(gone))


def renamed(before: "Iterable[dict]", after: "Iterable[dict]") -> "dict[tuple[str, str], list[str]]":
    """{(the key a threshold had, the one it has): namespaces} of the alerts
    shared in both: what a tenant set under the first is read no more."""
    was, now = defaultdict(dict), defaultdict(dict)     # {alert: {expression: its key}}
    for of, rows_ in ((was, _one_severity(before, after)), (now, after)):
        for key, r in _each(rows_):
            if r["threshold_key"]:
                of[key][r["expr"]] = r["threshold_key"]
    out = defaultdict(set)
    for key in was.keys() & now.keys():
        one, other = was[key], now[key]
        both = one.keys() & other.keys()
        pairs = {(one[e], other[e]) for e in both}
        # Those whose expression changed too: any of them may be any other.
        pairs |= {(a, b) for a in {one[e] for e in one.keys() - both} - set(other.values())
                  for b in {other[e] for e in other.keys() - both} - set(one.values())}
        for a, b in pairs:
            if a != b:
                out[a, b].add(key[1])
    return {k: sorted(v) for k, v in sorted(out.items())}


def lines(plan_: Plan) -> "list[str]":
    """The plan as the summary prints it."""
    copies = sum(len(k.namespaces) for k in plan_.kinds)
    out = [f"Shared: {copies} rule(s) of {len(plan_.tenants)} {LABEL}(s) became "
           f"{len(plan_.kinds)} alert(s), {len(plan_.defaults)} with a threshold in conf.d"]
    out += [f"  {k.rule['alert']}: {k.note}" for k in plan_.kinds if k.note]
    out.append(f"Kept as they are: {len(plan_.kept)} rule(s)")
    kept = Counter((x.source.alert.name, x.why) for x in plan_.kept)
    out += [f"  {name}: {why} [{n} rule(s)]" for (name, why), n in kept.items()]
    if plan_.records:
        out.append(f"Recording rules, none of them shared: {len(plan_.records)}")
    return out
