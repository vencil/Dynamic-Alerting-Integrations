"""Which alerts read a threshold key — looked up in the rule packs, not guessed.

``config_diff`` and ``patch_config --diff`` both show, next to a changed key,
the alerts the change reaches. They used to derive that from the key's
spelling (a CamelCase pattern such as ``*MysqlConnections*``), which names no
real alert: the rule pack calls it ``MariaDBHighConnections``, and the CI
blast-radius comment carried the invented pattern to reviewers.

The lookup reads what the packs actually say. An alert reaches a key when its
``expr`` mentions ``tenant:alert_threshold:<key>`` (or the ``tenant_version:``
spelling) — directly, or through recording rules it reads. The indirect path
is not optional: ``container_cpu`` / ``container_cpu_throttle`` /
``container_memory`` are compared inside a recording rule and no alert names
them directly, so a direct-only scan reports them as reaching nothing.

Where the packs live differs by layout, and neither is found by counting
directory levels (issue 1494):

* image — ``build.sh`` ``REPO_DATA_FILES`` ships ``rule-pack-*.yaml`` flat
  beside this module (paired by ``REQUIRED_DATA_FILES`` in
  ``check_build_completeness.py``);
* repo — ``rule-packs/`` under this tree's root (``find_project_root``).

``migrate-rule`` asks the other direction (``alerts_reading_metric``): which
platform alerts read the raw metric a migrated alert reads, and against which
threshold keys — a fact for the report, never a reason to drop the alert
(#4481).

When neither exists the answer is "unknown", never a guess: callers get
``None`` and one line on stderr says why.

The packs are read the way Prometheus' rule loader reads them (#3206,
ADR-036 §12: ``da-read prometheus-rules``, all of them in one run). A pack
the loader refuses, or no da-read to ask, is "unknown" the same way — the
line on stderr names the pack and the loader's reason, or the missing
binary; it is never read some other way.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_compat import find_project_root  # noqa: E402
import _lib_consumer_read  # noqa: E402  (#3206: rule packs as Prometheus reads them)
from _rule_packs_generated import THRESHOLD_PACKS  # noqa: E402

# #3471: which file names are rule packs is the one declaration
# (`_lib_consumer_read.RULE_PACKS`), in both layouts.
_PACKS = _lib_consumer_read.RULE_PACKS

# #4481: the packs whose alerts migrate-rule names as the platform's own —
# the threshold packs the registry declares. Not every rule-packs/ file: the
# custom-alerts pack is tenant-authored (compiled from tenants' _custom_alerts), and the
# image ships only these, so both layouts give one answer.
_METRIC_READER_PACKS = frozenset(
    os.path.basename(pack["rule_pack_file"]) for pack in THRESHOLD_PACKS.values())

_THRESHOLD_RE = re.compile(r"tenant(?:_version)?:alert_threshold:([A-Za-z0-9_]+)")

# Every threshold key the registry declares. A critical tier is its own key
# (``container_cpu_critical``) but may be read as the base key's series with
# ``severity="critical"`` (rule-pack-kubernetes.yaml): that read is the
# critical key's, whose default (or none) is not the base key's (#4481).
_REGISTERED_KEYS = frozenset(
    key for pack in THRESHOLD_PACKS.values() for key in (pack.get("thresholds") or {}))

_INDEX_CACHE = None  # (key index, metric readers) once read; see _build
_INDEX_LOADED = False
_WARNED = False


def find_rule_pack_paths(here: "Path | None" = None) -> "list[Path]":
    """The rule packs this layout carries, flat-first; [] when there are none.

    Flat: the files beside this module named as rule packs
    (``RULE_PACKS.named_in`` — the image puts every tool and its data in one
    directory). Repo: ``rule_pack_files`` of ``rule-packs/``, which names an
    undeclared YAML there (``SourcesUnlisted``) instead of passing over it."""
    here = Path(_THIS_DIR).resolve() if here is None else here
    flat = _PACKS.named_in(here)
    if flat:
        return flat
    # This tree's root, never an enclosing project's (#2845).
    root = find_project_root(here)
    if root is None or not (root / _PACKS.directory).is_dir():
        return []
    return _PACKS.files_under(root)


def build_index(pack_paths) -> "dict[str, tuple[str, ...]]":
    """{threshold key: sorted alert names reaching it} over the given packs,
    each read by Prometheus' rule loader (``RuleFilesRefused`` when it
    refuses one)."""
    return _build(pack_paths)[0]


def _build(pack_paths):
    """One reading of the packs, two indexes: {threshold key: alerts reaching
    it} and {raw metric: {alert: threshold keys that alert reaches}} — a raw
    metric being any name read that is neither a recording rule nor a
    threshold series, followed through recording rules like the keys are.
    The second index holds only alerts of ``_METRIC_READER_PACKS``."""
    rules: "list[tuple[str, str, str]]" = []  # (record | alert, name, expr)
    readable: "set[str]" = set()  # alerts the metric index may name
    for rule_file in _lib_consumer_read.prometheus_rule_files(list(pack_paths)):
        own = os.path.basename(rule_file.path) in _METRIC_READER_PACKS
        for group in rule_file.groups:
            for rule in group.get("rules") or []:
                if isinstance(rule, dict) and ("record" in rule or "alert" in rule):
                    kind = "record" if "record" in rule else "alert"
                    rules.append((kind, str(rule[kind]), str(rule.get("expr", ""))))
                    if kind == "alert" and own:
                        readable.add(str(rule["alert"]))
    # What each rule reads, off its parse tree (#4219), in one da-read run: a
    # name inside a label value is not a reference.
    records: "dict[str, list[list[str]]]" = {}
    alerts: "list[tuple[str, list[str]]]" = []
    for (kind, name, _), tree in zip(rules, _lib_consumer_read.promql_shape_each(
            [expr for _, _, expr in rules], raise_refused=True)):
        names = _read_names(tree)
        if kind == "record":
            records.setdefault(name, []).append(names)
        else:
            alerts.append((name, names))

    def keys_in(names, seen):
        keys = set()
        for name in names:
            m = _THRESHOLD_RE.fullmatch(name)
            if m:
                # A threshold recording rule is the key itself, already
                # counted; its body reads user_threshold, not other keys.
                keys.add(m.group(1))
            elif name in records and name not in seen:
                seen.add(name)
                for body in records[name]:
                    keys |= keys_in(body, seen)
        return keys

    def raw_in(names, seen):
        raw = set()
        for name in names:
            if _THRESHOLD_RE.fullmatch(name):
                continue
            if name in records:
                if name not in seen:
                    seen.add(name)
                    for body in records[name]:
                        raw |= raw_in(body, seen)
            else:
                raw.add(name)
        return raw

    index: "dict[str, set[str]]" = {}
    readers: "dict[str, dict[str, tuple[str, ...]]]" = {}
    for name, names in alerts:
        keys = keys_in(names, set())
        for key in keys:
            index.setdefault(key, set()).add(name)
        for metric in (raw_in(names, set()) if name in readable else ()):
            readers.setdefault(metric, {})[name] = tuple(sorted(keys))
    return ({key: tuple(sorted(names)) for key, names in index.items()},
            {metric: dict(sorted(by.items())) for metric, by in readers.items()})


def _read_names(tree) -> "list[str]":
    """``shape_metric_names`` of *tree*, except that a threshold series
    selected with ``severity="critical"`` reads as its registered
    ``<key>_critical`` series."""
    names: "list[str]" = []
    for node in _lib_consumer_read.shape_nodes(tree):
        matchers = node.get("matchers") or []
        eq = {m["name"]: m["value"] for m in matchers if m["type"] == "="}
        name = eq.get("__name__")
        if name is None:
            continue
        m = _THRESHOLD_RE.fullmatch(name)
        if m and eq.get("severity") == "critical" and f"{m.group(1)}_critical" in _REGISTERED_KEYS:
            name = f"{name}_critical"
        if name not in names:
            names.append(name)
    return names


def _warn_once(reason: str) -> None:
    global _WARNED
    if not _WARNED:
        _WARNED = True
        print(f"WARN: affected alerts unknown — {reason}", file=sys.stderr)


def _indexes():
    global _INDEX_CACHE, _INDEX_LOADED
    if not _INDEX_LOADED:
        _INDEX_LOADED = True
        try:
            paths = find_rule_pack_paths()
            missing = sorted(_METRIC_READER_PACKS - {os.path.basename(p) for p in paths})
            if not paths:
                _warn_once(f"no {' / '.join(_PACKS.rule_files)} beside {_THIS_DIR} "
                           f"or under the project's {_PACKS.directory}/")
            elif missing:
                # Without one of them, "no alert reads it" would be a guess
                # for whatever that pack reads: unknown instead.
                _warn_once("rule packs the threshold registry declares are missing: "
                           + ", ".join(missing))
            else:
                _INDEX_CACHE = _build(paths)
        except _lib_consumer_read.ConsumerReadError as exc:
            _warn_once(f"rule packs unreadable: {exc.detail()}")
    return _INDEX_CACHE


def _index() -> "dict[str, tuple[str, ...]] | None":
    indexes = _indexes()
    return None if indexes is None else indexes[0]


def alerts_reading_metric(metric: str) -> "dict[str, tuple[str, ...]] | None":
    """{platform alert: threshold keys it compares against} for the alerts
    whose expressions read ``metric`` (directly or through recording rules);
    {} for none; None when the rule packs are unknown (one stderr line)."""
    indexes = _indexes()
    return None if indexes is None else indexes[1].get(metric, {})


def alerts_for_key(metric_key: str) -> "tuple[str, ...] | None":
    """Alert names that read ``metric_key``; () for none; None when unknown.

    A dimensional key (``redis_queue_length{queue="tasks"}``) reaches the same
    alerts as its base key.
    """
    index = _index()
    if index is None:
        return None
    return index.get(metric_key.split("{", 1)[0].strip(), ())
