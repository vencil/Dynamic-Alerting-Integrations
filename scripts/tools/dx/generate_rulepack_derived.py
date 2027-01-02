#!/usr/bin/env python3
"""Write the parts of a tenant rule-pack alert that are derived from its labels (#3309).

One property, one human-written spelling: every tenant rule-pack alert carries a
required label ``maintenance: mute | page``, and that label is the only place the
decision is written. Everything that follows from it is written here:

  * ``mute`` -> the alert's expr ends in the maintenance clause, spelled exactly as
    the custom-alert compiler spells it (``MAINTENANCE_TAIL``; the Go constant
    ``maintenanceTail`` in custom_alert_compile.go, pinned equal by a test). While
    ``_state_maintenance`` is enabled for the tenant the rule does not fire at all.
  * ``page`` -> no maintenance clause anywhere in the alert or the recording rules
    it reads: the alert fires in a maintenance window.

A recurring window (``_state_maintenance.recurring``) is evaluated by the exporter
itself and turns the same tenant state on (#3639), so a one-shot and a recurring
window mute the same alerts — through this clause, not Alertmanager silences.

The clause a ``mute`` alert needs lives at the alert, where the label is: the
writer puts it there, so entering a maintenance window mutes the alert at once.
A recording rule may carry the clause too, as its last operator, when an alert
holds what the record says over time (``max_over_time(record[30m])``): the
alert's clause mutes the alert, but only the record's keeps what happened in the
window out of the hold, so the alert does not fire on it once the window ends
(#5014). The writer neither adds nor removes a record's clause — it only puts
it in the canonical spelling — and the check refuses one that a ``page`` alert
reads. (The compiled custom-alert example, rule-packs/recipes/examples/rule-pack-custom-alerts.yaml, is the Go
compiler's output: its ``:core`` records carry the tail, its alerts do not, and
every alert is ``mute``. It is checked here, never written.)

Writing
-------
The rule packs are edited as text so comments and layout survive. Only an expr
whose derived form differs is rewritten; it becomes a ``|`` block holding the
body (the expr without its maintenance clause, dedented) and, for ``mute``, the
two-line tail. A body whose top level has an ``or`` is parenthesised first:
PromQL's ``or`` binds looser than ``unless``, so ``A or B unless M`` would mute
only ``B``. A clause wrapped in one pair of parentheses together with the rest
of the expr (``( (X) unless M )``) has that pair removed with it.

How a tenant exporter's series is read IS derived (ADR-402): an author writes
the metric alone (``rate(redis_x[5m])``), in an alert or a recording rule, and
the read that puts the right ``tenant`` on it is written in its place
(``_lib_tenant_read.py``). A pack that reads one any other way is drift, so
there is no second way to decide whose a series is.

The label is not derived: an alert without it, or with another value, is an
error the author has to decide (rc 1), in both modes.

``alert_source: tenant`` IS derived (#1273): which side of the tree an alert is
on is the pack's declaration (``_lib_consumer_read.PLATFORM_PACKS``), not a
per-alert decision, so every alert of a hand-written tenant pack gets the line
right after its ``maintenance`` label, and a missing or different value is
drift. The platform pack carries ``alert_source: platform`` (its own contract);
the compiled custom-alert pack gets it from the Go compiler and is checked here.

Checking (``--check``)
----------------------
  1. Nothing would be rewritten (a hand-edited or missing tail is drift).
  2. Read the way Prometheus' rule loader reads the files (``da-read
     prometheus-rules``, ADR-203 §12), every tenant alert carries
     ``alert_source: tenant``, its label is ``mute`` or ``page``, and the alert plus the recording rules it reads (transitively)
     hold at least one canonical clause for ``mute`` and none for ``page``.
     A record's clause is its last operator, like an alert's.
     When a record carries one, a ``page`` alert (or a record it reads) whose
     selector names no metric (``{__name__=~...}``) is refused: it may read it.
  3. Every ``filter="maintenance"`` spelling is the canonical clause: a variant
     (``=~``, ``== bool 1``, another join) is refused instead of being missed.
  4. Every selector that could select the maintenance series sits inside a
     canonical clause. Which selectors could is Prometheus' answer, not this
     file's (``da-read promql-selectors``): a regex or negative matcher
     (``filter=~"main.*"``), an escaped or single-quoted value, a
     ``{__name__=~"user_state_.*"}`` selector or one with no metric name all
     reach the series without spelling it, and in a ``page`` alert would mute
     it in a maintenance window (#1200). No list of the other filters' names
     is kept: a selector that cannot match the series is not reported.
  5. No selector could select ``ALERTS`` or ``ALERTS_FOR_STATE`` (#3678 F1).
     Those series exist only while an alert fires, and a ``mute`` alert stops
     firing in a maintenance window: a ``page`` alert that reads them is
     muted with it, through no clause any check here follows. Prometheus
     decides which selectors could (``da-read promql-selectors``).
  6. The left side of every maintenance clause keeps ``tenant`` (#3678 F2):
     ``sum without(tenant) (X) unless on(tenant) (…)`` never matches the
     maintenance series, so the clause is there only in its spelling and
     the alert fires through the window. Prometheus' parse tree decides
     (``da-read promql-label-flow``), following the recording rules the left
     side reads — a record that aggregated ``tenant`` away hides nothing. A
     left side whose label flow that reading cannot prove (a ``label_replace``
     writing ``tenant``, a ``__name__`` regex that could read a record) is
     refused too, not assumed.

Exit codes: 0 ok / wrote, 1 drift or a violation, 2 caller error (a pack the
loader refuses, an expr shape this tool does not understand).

Usage:
  generate_rulepack_derived.py            # rewrite what is stale
  generate_rulepack_derived.py --check    # verify only
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import textwrap
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
import _lib_consumer_read  # noqa: E402  (#3206: rule files as Prometheus reads them)
import _lib_exporter_presence  # noqa: E402  (which series are an exporter's)
import _lib_metric_sources  # noqa: E402  (#4137: what the scrape says about tenant)
import _lib_tenant_read  # noqa: E402  (ADR-402: how a tenant exporter's series is read)
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "lint"))
# The metadata annotation templates have one spelling (#3483).
from check_metadata_annotations import METADATA_ANNOTATIONS  # noqa: E402

# sync_metadata writes each template between double quotes, unescaped.
assert not any('"' in v or "\\" in v for v in METADATA_ANNOTATIONS.values())
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    exit_on_output_write_error, write_repo_artifacts)
from _lib_compat import require_project_root  # noqa: E402  (#2852)

try:
    from _lib_compat import try_utf8_stdout  # noqa: E402
except Exception:  # pragma: no cover
    def try_utf8_stdout() -> None:  # type: ignore
        pass

#: The label that carries the decision, and its values.
MAINTENANCE_LABEL = "maintenance"
MUTE = "mute"
PAGE = "page"
VALUES = (MUTE, PAGE)

#: The routing discriminator every tenant alert carries (#1273): the platform
#: pack's alerts carry ``platform`` (rule-pack-platform.yaml, hand-written and
#: pinned by tests/ops/test_generate_routes_orchestration.py), every tenant
#: pack's alerts ``tenant`` — written here, never by hand.
ALERT_SOURCE_LABEL = "alert_source"
ALERT_SOURCE_TENANT = "tenant"

#: The series the maintenance clause reads, as a selector (check 4).
MAINTENANCE_SERIES = 'user_state_filter{filter="maintenance"}'

#: The series Prometheus derives from firing alerts (check 5).
ALERT_SERIES = ("ALERTS", "ALERTS_FOR_STATE")

#: The one spelling of the maintenance clause (= Go's maintenanceTail).
MAINTENANCE_TAIL = 'unless on(tenant)\n(user_state_filter{filter="maintenance"} == 1)'

_ITEM = re.compile(r'^(\s*)- (alert|record):\s*(\S.*?)\s*$')
_KEY = re.compile(r'^(\s*)([A-Za-z_][\w-]*):(.*)$')
#: An annotation key, plain or quoted (a quoted `"tier":` is the same key).
_ANN_KEY = re.compile(r"""^(\s*)(?:"([^"]+)"|'([^']+)'|([A-Za-z_][\w-]*))\s*:(.*)$""")

class ShapeError(ValueError):
    """An expr this tool cannot rewrite safely; a human has to look."""


# ── PromQL, on Prometheus' parse tree (#4264) ────────────────────────────────
#
# No regex reads an expr here: the clause is an `unless` node of the tree as
# Prometheus' parser builds it (da-read promql-shape), its right-hand side is
# the canonical one when Prometheus prints it the same, and a rewrite cuts
# the text at the tree's own byte offsets. The trees are read in batches
# (``prefetch``) and kept for the run, keyed by the expr text.

_TREES: "dict[str, object]" = {}
_PRINTED: "dict[str, str]" = {}


def _bytes_at(expr: str, start: int, end: int) -> str:
    return expr.encode("utf-8")[start:end].decode("utf-8")


def _unless_on_tenant(tree: dict) -> "list[dict]":
    return [n for n in _lib_consumer_read.shape_nodes(tree)
            if n["kind"] == "binary" and n["op"] == "unless" and n["matching"] is not None
            and n["matching"]["on"] and n["matching"]["labels"] == ["tenant"]]


def prefetch(exprs: "list[str]") -> None:
    """Read the trees of *exprs* not read yet, and print the right-hand side
    of each of their `unless on(tenant)` nodes, in two da-read runs."""
    new = [e for e in dict.fromkeys(exprs) if e not in _TREES]
    if not new:
        return
    for e, tree in zip(new, _lib_consumer_read.promql_shape_each(new)):
        _TREES[e] = tree
    rhs = [_bytes_at(e, n["rhs"]["start"], n["rhs"]["end"]) for e in new
           if isinstance(_TREES[e], dict) for n in _unless_on_tenant(_TREES[e])]
    want = [t for t in dict.fromkeys(rhs + [_CLAUSE_RHS]) if t not in _PRINTED]
    for t, printed in zip(want, _lib_consumer_read.promql_canonical(want) if want else []):
        _PRINTED[t] = printed


def _tree(expr: str) -> dict:
    prefetch([expr])
    tree = _TREES[expr]
    if not isinstance(tree, dict):
        raise ShapeError(f"Prometheus' parser refuses the expr: {tree}")
    return tree


#: The right-hand side of the clause in MAINTENANCE_TAIL.
_CLAUSE_RHS = MAINTENANCE_TAIL.split("\n", 1)[1]


def _clauses(expr: str) -> "list[dict]":
    """The canonical clauses of *expr*: each `unless on(tenant)` node whose
    right-hand side Prometheus prints as MAINTENANCE_TAIL's."""
    return [n for n in _unless_on_tenant(_tree(expr))
            if _PRINTED[_bytes_at(expr, n["rhs"]["start"], n["rhs"]["end"])] == _PRINTED[_CLAUSE_RHS]]


def clause_count(expr: str) -> int:
    """Canonical clauses in *expr*; raises ShapeError on a non-canonical
    spelling: a selector with a `filter` matcher naming maintenance outside a
    canonical clause."""
    clauses = _clauses(expr)
    for n in _lib_consumer_read.shape_nodes(_tree(expr)):
        if n["kind"] != "selector" or not any(
                m["name"] == "filter" and "mainten" in m["value"] for m in n["matchers"]):
            continue
        if not any(c["rhs"]["start"] <= n["start"] and n["end"] <= c["rhs"]["end"] for c in clauses):
            raise ShapeError(f"non-canonical maintenance reference "
                             f"{_bytes_at(expr, n['start'], n['end'])!r} — spell it as the "
                             f"tail: {MAINTENANCE_TAIL!r}")
    return len(clauses)


def _body(expr: str) -> "tuple[str, dict]":
    """(*expr* without its maintenance clause, the tree node that text is).
    The clause is the root, or the root is one pair of parentheses around
    it; anywhere else is refused — inside an `or` it mutes one side only."""
    tree = _tree(expr)
    n = clause_count(expr)
    if n == 0:
        return expr, tree
    if n > 1:
        raise ShapeError(f"{n} maintenance clauses; one rule holds at most one")
    [clause] = _clauses(expr)
    if tree is clause:
        return _bytes_at(expr, 0, clause["lhs"]["end"]), clause["lhs"]
    if tree["kind"] == "paren" and tree["expr"] is clause:
        return _bytes_at(expr, tree["start"] + 1, clause["lhs"]["end"]), clause["lhs"]
    raise ShapeError("the maintenance clause is not the whole expr's last operator "
                     "(nor wrapped together with the whole expr in one pair of parentheses)")


def strip_clause(expr: str) -> str:
    """*expr* without its (at most one) maintenance clause, cleaned."""
    return _clean(_body(expr)[0])


def _clean(text: str) -> str:
    lines = [ln.rstrip() for ln in textwrap.dedent(text).split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _node_children(node: dict) -> "list[dict]":
    return [node[k] for k in ("expr", "param", "lhs", "rhs") if isinstance(node.get(k), dict)] \
        + list(node.get("args") or [])


def _ranged(node: dict) -> "dict | None":
    """The selector *node* reads: itself, or a range function's argument."""
    if node["kind"] == "selector":
        return None if node["range"] else node
    if node["kind"] == "call":
        ranged = [a for a in node["args"] if a["kind"] == "selector" and a["range"]]
        return ranged[0] if len(ranged) == 1 else None
    return None


def _platform_matchers(selector: dict) -> "list[dict]":
    return [m for m in selector["matchers"]
            if (m["name"], m["type"], m["value"]) in (
                ("job", "=", _lib_metric_sources.TENANT_EXPORTER_JOB), (_lib_tenant_read.TENANT_LABEL, "!=", ""))]


def _unnamed(selector: dict) -> bool:
    """Whether *selector* asks for the series no scrape named a tenant for:
    the author's own question, not a value of a tenant's."""
    return any((m["name"], m["type"], m["value"]) == (_lib_tenant_read.TENANT_LABEL, "=", "")
               for m in selector["matchers"])


def is_read(node: dict) -> bool:
    """Whether *node* is the ``or`` of a written read."""
    if node["kind"] != "binary" or node["op"] != "or" or node["matching"] is None:
        return False
    m, lhs, rhs = node["matching"], _ranged(node["lhs"]), node["rhs"]
    return (m["on"] and m["labels"] == [_lib_tenant_read.NAMESPACE_LABEL, _lib_tenant_read.CLUSTER_LABEL]
            and lhs is not None and len(_platform_matchers(lhs)) == 2
            and rhs["kind"] == "binary" and rhs["op"] == "*"
            and rhs["rhs"]["kind"] == "selector" and rhs["rhs"]["name"] == _lib_tenant_read.NAMESPACE_RECORD)


def _read_sites(node: dict, parent: "dict | None" = None):
    """(node to replace, node holding the selector, the selector, whether the
    place has parentheses of its own) for every exporter series the tree
    reads, a written read counting once."""
    # A pair of parentheses around the series alone becomes the read's own.
    whole = parent if parent is not None and parent["kind"] == "paren" else node
    enclosed = whole is node and parent is not None and (
        parent["kind"] == "aggregate" and node is parent["expr"] and parent["param"] is None)
    if is_read(node):
        yield whole, node["lhs"], _ranged(node["lhs"]), enclosed
        return
    sel = _ranged(node)
    if sel is not None:
        for other in node["args"] if node["kind"] == "call" else ():
            if other is not sel and next(_read_sites(other, node), None):
                raise ShapeError(f"{sel['name']}: another exporter series in the function that ranges over it")
        if _lib_exporter_presence.is_exporter_series(sel["name"]) and not _unnamed(sel):
            yield whole, node, sel, enclosed
        return
    if node["kind"] == "selector" and _lib_exporter_presence.is_exporter_series(node["name"]):
        raise ShapeError(f"{node['name']}: a range outside a range function")
    for child in _node_children(node):
        yield from _read_sites(child, node)


def _plain_selector(raw: bytes, sel: dict) -> "tuple[str, int]":
    """(*sel* without the platform's matchers, where its range or offset
    starts)."""
    name = next((m for m in sel["matchers"] if m["name"] == "__name__"), None)
    if not sel["name"] or name is None or name["start"] != sel["start"]:
        raise ShapeError("an exporter series selected without its name")
    drop = _platform_matchers(sel)
    others = [m for m in sel["matchers"] if m is not name]
    for m in others:
        if m not in drop and m["name"] in (_lib_tenant_read.TENANT_LABEL, "job"):
            raise ShapeError(f"{sel['name']}: a matcher on {m['name']} beside the tenant read")
    if not others:
        return sel["name"], name["end"]
    close = raw.index(b"}", max(m["end"] for m in others)) + 1
    # A matcher's span is its value's, as written (quotes and escapes stay).
    kept = [f'{m["name"]}{m["type"]}{raw[m["start"]:m["end"]].decode()}' for m in others if m not in drop]
    return sel["name"] + (f"{{{', '.join(kept)}}}" if kept else ""), close


def expand_reads(expr: str) -> str:
    """*expr* with every exporter series it reads written as
    :func:`_lib_tenant_read.read`. Writing twice changes nothing."""
    raw = expr.encode("utf-8")
    for whole, holder, sel, enclosed in sorted(_read_sites(_tree(expr)), key=lambda s: -s[0]["start"]):
        plain, tail = _plain_selector(raw, sel)
        before = raw[holder["start"]:sel["start"]].decode()
        after = raw[tail:holder["end"]].decode()
        write = _lib_tenant_read.operands if enclosed else _lib_tenant_read.read
        spelled = write(plain, lambda s: before + s + after)
        raw = raw[:whole["start"]] + spelled.encode() + raw[whole["end"]:]
    return raw.decode("utf-8")


def derive_expr(expr: str, mute: bool) -> str:
    """The expr as the label says it must be (see the module docstring)."""
    expr = expand_reads(_clean(expr))
    text, node = _body(expr)
    body = _clean(text)
    if not mute:
        return body
    if node["kind"] == "binary" and node["op"] == "or":
        body = "(\n" + textwrap.indent(body, "  ") + "\n)"
    return body + "\n" + MAINTENANCE_TAIL


# ── rule-pack text model ─────────────────────────────────────────────────────

class Item:
    """One ``- alert:`` / ``- record:`` entry located in a file's lines."""

    def __init__(self, kind: str, name: str, start: int, end: int, indent: int):
        self.kind, self.name, self.start, self.end, self.indent = kind, name, start, end, indent
        self.expr_line: int | None = None
        self.expr_end: int | None = None      # exclusive
        self.expr_text: str | None = None
        self.label: str | None = None
        self.label_line: int | None = None
        self.label_keys: dict[str, str] = {}   # label key -> value, as written
        self.label_key_lines: dict[str, int] = {}  # label key -> its line
        self.ann_line: int | None = None       # the `annotations:` line
        self.ann_end: int | None = None        # exclusive: after its last child line
        self.ann_indent: int | None = None     # its children's indent
        # metadata key -> (its lines, value; None when spelled over several lines)
        self.ann_keys: dict[str, tuple[list[int], str | None]] = {}


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def parse_items(lines: list[str]) -> list[Item]:
    items: list[Item] = []
    starts = [(i, _ITEM.match(ln)) for i, ln in enumerate(lines)]
    starts = [(i, m) for i, m in starts if m]
    for n, (i, m) in enumerate(starts):
        indent = len(m.group(1))
        end = len(lines)
        for j in range(i + 1, len(lines)):
            s = lines[j]
            if s.strip() and not s.lstrip().startswith("#") and _indent(s) <= indent:
                end = j
                break
        if n + 1 < len(starts) and starts[n + 1][0] < end:
            end = starts[n + 1][0]
        it = Item(m.group(2), _unquote(m.group(3)), i, end, indent)
        _locate_fields(lines, it)
        items.append(it)
    return items


def _locate_fields(lines: list[str], it: Item) -> None:
    key_indent = it.indent + 2
    j = it.start
    first = lines[j][it.indent + 2:]          # text after "- "
    rows = [(j, " " * key_indent + first)] + [(k, lines[k]) for k in range(j + 1, it.end)]
    for k, text in rows:
        km = _KEY.match(text)
        if not km or len(km.group(1)) != key_indent:
            continue
        key, rest = km.group(2), km.group(3).strip()
        if key == "expr":
            it.expr_line = k
            if rest in ("|", "|-", "|+"):
                end = k + 1
                last = k + 1
                while end < it.end:
                    s = lines[end]
                    if s.strip() and _indent(s) <= key_indent:
                        break
                    if s.strip():
                        last = end + 1
                    end += 1
                it.expr_end = last
                it.expr_text = "\n".join(lines[k + 1:last])
            elif rest and rest[0] not in "\"'>&*!|":
                # A plain scalar may continue on more-indented lines; editing
                # only the first line would splice the tail into the middle.
                for k2 in range(k + 1, it.end):
                    s2 = lines[k2]
                    if not s2.strip() or s2.lstrip().startswith("#"):
                        continue
                    if _indent(s2) > key_indent:
                        raise ShapeError(f"{it.name}: expr is a multi-line plain scalar; write it as a '|' block")
                    break
                it.expr_end = k + 1
                it.expr_text = rest
            else:
                raise ShapeError(f"{it.name}: expr written as {rest[:2]!r}; use a plain one-line or a '|' block scalar")
        elif key == "labels":
            if rest and not rest.startswith("#"):
                raise ShapeError(f"{it.name}: labels written inline ({rest[:20]!r}); use a block mapping")
            child = None
            for k2 in range(k + 1, it.end):
                s = lines[k2]
                if not s.strip() or s.lstrip().startswith("#"):
                    continue
                if _indent(s) <= key_indent:
                    break
                if child is None:
                    child = _indent(s)
                if _indent(s) != child:
                    continue  # a continuation line, not a label key
                lm = _KEY.match(s)
                if lm:
                    it.label_keys[lm.group(2)] = _unquote(lm.group(3).split(" #")[0])
                    it.label_key_lines[lm.group(2)] = k2
                if lm and lm.group(2) == MAINTENANCE_LABEL:
                    it.label = _unquote(lm.group(3).split(" #")[0])
                    it.label_line = k2
        elif key == "annotations":
            if rest and not rest.startswith("#"):
                raise ShapeError(f"{it.name}: annotations written inline ({rest[:20]!r}); use a block mapping")
            it.ann_line = k
            it.ann_end = k + 1
            current: str | None = None   # the metadata key whose lines are being collected
            for k2 in range(k + 1, it.end):
                s = lines[k2]
                if not s.strip() or s.lstrip().startswith("#"):
                    continue
                if _indent(s) <= key_indent:
                    break
                it.ann_end = k2 + 1
                if it.ann_indent is None:
                    it.ann_indent = _indent(s)
                if _indent(s) != it.ann_indent:
                    # A continuation line belongs to the key above it: a metadata
                    # key spelled over several lines is rewritten whole.
                    if current is not None:
                        lns, _ = it.ann_keys[current]
                        it.ann_keys[current] = (lns + [k2], None)
                    continue
                am = _ANN_KEY.match(s)
                key2 = next((g for g in am.group(2, 3, 4) if g is not None), None) if am else None
                current = key2 if key2 in METADATA_ANNOTATIONS else None
                if current is not None:
                    if current in it.ann_keys:
                        raise ShapeError(f"{it.name}: annotation {current} written twice")
                    if am.group(5).strip()[:1] in ("|", ">"):
                        raise ShapeError(f"{it.name}: annotation {current} is a block scalar; "
                                         "write it on one line")
                    it.ann_keys[current] = ([k2], _unquote(am.group(5)))


def render_expr(lines: list[str], it: Item, new_expr: str) -> list[str]:
    pad = " " * (it.indent + 2)
    body = [pad + "  " + ln if ln else "" for ln in new_expr.split("\n")]
    return lines[:it.expr_line] + [pad + "expr: |"] + body + lines[it.expr_end:]


# ── per-file work ────────────────────────────────────────────────────────────

def sync_text(text: str, path: str) -> tuple[str, list[str]]:
    """Return (*text* with derived exprs rewritten, problems needing a human)."""
    lines = text.split("\n")
    problems: list[str] = []
    items = parse_items(lines)
    prefetch([it.expr_text for it in items if it.expr_text is not None])
    # Rewrite bottom-up so earlier line numbers stay valid.
    for it in reversed(items):
        if it.expr_text is None:
            problems.append(f"{path}: {it.kind} {it.name}: no expr found")
            continue
        current = _clean(it.expr_text)
        if it.kind == "record":
            # A record keeps the clause it was written with (module docstring).
            try:
                mute = clause_count(it.expr_text) > 0
            except ShapeError as exc:
                problems.append(f"{path}: record {it.name}: {exc}")
                continue
        elif it.label is None:
            problems.append(f"{path}: alert {it.name}: missing label "
                            f"`{MAINTENANCE_LABEL}: {MUTE}|{PAGE}` — decide whether "
                            f"_state_maintenance mutes it")
            continue
        elif it.label not in VALUES:
            problems.append(f"{path}: alert {it.name}: {MAINTENANCE_LABEL}={it.label!r}, "
                            f"want one of {VALUES}")
            continue
        else:
            mute = it.label == MUTE
        try:
            wanted = derive_expr(it.expr_text, mute)
        except ShapeError as exc:
            problems.append(f"{path}: {it.kind} {it.name}: {exc}")
            continue
        if wanted != current:
            lines = render_expr(lines, it, wanted)
    # Second pass, on the rewritten text: the alert_source label (#1273).
    # Only an alert whose maintenance label was found gets it — the others
    # are a problem above. Before the metadata pass, which reads it.
    for it in reversed(parse_items(lines)):
        if it.kind == "alert" and it.label_line is not None:
            lines = sync_alert_source(lines, it)
    # Third pass: the metadata annotations (C-gen).
    for it in reversed(parse_items(lines)):
        if it.kind == "alert":
            lines = sync_metadata(lines, it)
    return "\n".join(lines), problems


def sync_alert_source(lines: list[str], it: Item) -> list[str]:
    """*lines* with *it* carrying ``alert_source: tenant`` (#1273): the line is
    written right after the ``maintenance`` label, at its indent; a wrong value
    is rewritten in place. Every alert this tool writes is in a tenant pack,
    so the value is not a decision — the pack's side of the tree is."""
    if it.label_keys.get(ALERT_SOURCE_LABEL) == ALERT_SOURCE_TENANT:
        return lines
    at = it.label_key_lines.get(ALERT_SOURCE_LABEL)
    ref = it.label_line if at is None else at
    pad = " " * _indent(lines[ref])
    line = f"{pad}{ALERT_SOURCE_LABEL}: {ALERT_SOURCE_TENANT}"
    if at is not None:
        return lines[:at] + [line] + lines[at + 1:]
    return lines[:ref + 1] + [line] + lines[ref + 1:]


def wants_metadata(labels: dict) -> bool:
    """C-gen (#2566, #1200 D-C): an alert that declares a `tenant` label and is
    not a platform alert shows its tenant's metadata; no other alert does."""
    return "tenant" in labels and labels.get("alert_source") != "platform"


def sync_metadata(lines: list[str], it: Item) -> list[str]:
    """*lines* with *it*'s metadata annotations as wants_metadata says: all of
    METADATA_ANNOTATIONS, spelled exactly, or none of them. Lines already
    right are left where they are."""
    want = wants_metadata(it.label_keys)
    have = {k: v for k, (_, v) in it.ann_keys.items()}
    if want and have == METADATA_ANNOTATIONS:
        return lines
    if not want and not have:
        return lines
    drop = {ln for lns, _ in it.ann_keys.values() for ln in lns}
    if not want:
        return [s for i, s in enumerate(lines) if i not in drop]
    pad = " " * (it.ann_indent if it.ann_indent is not None else it.indent + 4)
    new = [f'{pad}{k}: "{v}"' for k, v in METADATA_ANNOTATIONS.items()]
    if it.ann_line is None:
        # No annotations block: add one at the end of the item.
        end = it.end
        while end > it.start + 1 and not lines[end - 1].strip():
            end -= 1
        block = [" " * (it.indent + 2) + "annotations:"] + new
        return lines[:end] + block + lines[end:]
    at = it.ann_end
    out = lines[:at] + new + lines[at:]
    return [s for i, s in enumerate(out) if i not in drop]


def _references(expr: str) -> set[str]:
    """The metrics and records *expr* reads, off its parse tree."""
    return set(_lib_consumer_read.shape_metric_names(_tree(expr)))


def _unnamed_selectors(expr: str) -> "list[str]":
    """The selectors of *expr* with no ``__name__`` equality matcher (a regex
    ``{__name__=~...}``, a negative one, none at all): which records they read
    is not provable off the tree, so ``_references`` does not follow them."""
    return [_bytes_at(expr, n["start"], n["end"])
            for n in _lib_consumer_read.shape_nodes(_tree(expr))
            if n["kind"] == "selector" and not any(
                m["name"] == "__name__" and m["type"] == "=" for m in n.get("matchers") or [])]


def stray_selector_problems(rules: "list[tuple[str, str, str]]", selectors_of=None) -> list[str]:
    """Check 4 of the module docstring. *rules* are (path, name, expr);
    *selectors_of* (default: Prometheus' reading, ``da-read
    promql-selectors``) maps a list of exprs to, per expr, the selectors that
    could select MAINTENANCE_SERIES."""
    if selectors_of is None:
        selectors_of = lambda exprs: _lib_consumer_read.promql_selectors(MAINTENANCE_SERIES, exprs)  # noqa: E731
    exprs = [e for _, _, e in rules]
    hits = selectors_of(exprs) if exprs else []
    problems: list[str] = []
    prefetch(exprs)
    for (path, name, expr), found in zip(rules, hits):
        clauses = _clauses(expr)
        for h in found:
            if not any(c["rhs"]["start"] <= h["start"] and h["end"] <= c["rhs"]["end"]
                       for c in clauses):
                problems.append(
                    f"{path}: {name}: selector {h['selector']} could select the maintenance "
                    f"series outside the maintenance clause — a regex, negative or "
                    f"differently quoted matcher mutes the rule in a maintenance window "
                    f"without the label saying so; write the clause as the tail "
                    f"{MAINTENANCE_TAIL!r} or select another filter by its exact name")
    return problems


def alert_series_problems(rules: "list[tuple[str, str, str]]", selectors_of=None) -> list[str]:
    """Check 5 of the module docstring. *rules* are (path, name, expr);
    *selectors_of* (default: ``da-read promql-selectors``) maps a series and
    a list of exprs to, per expr, the selectors that could select it."""
    if selectors_of is None:
        selectors_of = _lib_consumer_read.promql_selectors
    exprs = [e for _, _, e in rules]
    problems: list[str] = []
    if not exprs:
        return problems
    for series in ALERT_SERIES:
        for (path, name, _), found in zip(rules, selectors_of(series, exprs)):
            for h in found:
                problems.append(
                    f"{path}: {name}: selector {h['selector']} could select {series} — the "
                    f"series of firing alerts; a mute alert stops firing in a maintenance "
                    f"window, so a rule reading it is muted with it without the label "
                    f"saying so (#3678)")
    return problems


def clause_flow_problems(rules: "list[tuple[str, str, str]]", flow_of=None,
                         records: "dict[str, list[dict]] | None" = None) -> list[str]:
    """Check 6 of the module docstring. *rules* are (path, name, expr);
    *records* the recording rules they may read ({name: [{"expr", "labels"}, …]}, followed
    so a record cannot hide a dropped ``tenant``); *flow_of* (default: ``da-read
    promql-label-flow tenant``) maps a list of exprs to, per expr, its
    ``and``/``unless on(tenant)`` matches."""
    if flow_of is None:
        flow_of = lambda exprs: [e["set_matches"] for e in  # noqa: E731
                                 _lib_metric_sources.label_flow("tenant", exprs, records)]
    prefetch([e for _, _, e in rules])
    with_clause = [(p, n, e) for p, n, e in rules if _clauses(e)]
    if not with_clause:
        return []
    problems: list[str] = []
    for (path, name, expr), hits in zip(with_clause, flow_of([e for _, _, e in with_clause])):
        ends = {h["end"]: h for h in hits if h.get("op") == "unless"}
        for clause in _clauses(expr):
            h = ends.get(clause["end"])
            if h is None:
                problems.append(f"{path}: {name}: Prometheus' parse tree has no `unless on(tenant)` "
                                f"ending where the maintenance clause ends — the clause is not "
                                f"the operator it reads as")
            elif h["lhs"] == "dropped":
                problems.append(f"{path}: {name}: the left side of the maintenance clause drops "
                                f"`tenant` (an aggregation without it, a `without(tenant)`, a "
                                f"one-to-one match not on it), so `unless on(tenant)` never "
                                f"matches and the rule fires through a maintenance window (#3678)")
            elif h["lhs"] != "kept":
                problems.append(f"{path}: {name}: cannot prove the left side of the maintenance "
                                f"clause keeps `tenant` ({h['lhs']}: e.g. a label_replace that "
                                f"writes it); keep `tenant` from the series it was read from")
    return problems


def semantic_problems(rule_files: list, selectors_of=None, alert_selectors_of=None,
                      flow_of=None) -> list[str]:
    """Checks 2, 4, 5 and 6 of the module docstring, on the files as Prometheus reads them."""
    records: dict[str, list[str]] = {}
    record_defs: dict[str, list[dict]] = {}
    alerts: list[tuple[str, dict]] = []
    every: list[tuple[str, str, str]] = []
    for rf in rule_files:
        for doc in rf.documents:
            for g in (doc or {}).get("groups") or []:
                for r in g.get("rules") or []:
                    if "record" in r:
                        records.setdefault(r["record"], []).append(r.get("expr", ""))
                        # The labels Prometheus writes on the record's series:
                        # the group's `labels:`, then the rule's (which win).
                        record_defs.setdefault(r["record"], []).append(
                            {"expr": r.get("expr", ""),
                             "labels": {**(g.get("labels") or {}), **(r.get("labels") or {})}})
                        every.append((rf.path, f"record {r['record']}", r.get("expr", "")))
                    elif "alert" in r:
                        alerts.append((rf.path, r))
                        every.append((rf.path, f"alert {r['alert']}", r.get("expr", "")))
    prefetch([e for _, _, e in every])
    problems: list[str] = stray_selector_problems(every, selectors_of)
    problems += alert_series_problems(every, alert_selectors_of)
    problems += clause_flow_problems(every, flow_of, record_defs)

    clause_records = sorted(r for r, es in records.items() if any(_clauses(e) for e in es))

    def unnamed(expr: str, seen: frozenset[str]) -> "list[str]":
        """Selectors with no literal name in *expr* and the records it reads."""
        out = _unnamed_selectors(expr)
        for tok in _references(expr):
            if tok in records and tok not in seen:
                for e in records[tok]:
                    out += unnamed(e, seen | {tok})
        return out

    def count(expr: str, seen: frozenset[str]) -> int:
        n = clause_count(expr)
        for tok in _references(expr):
            if tok in records and tok not in seen:
                n += sum(count(e, seen | {tok}) for e in records[tok])
        return n

    for path, name, expr in every:
        if name.startswith("record ") and _clauses(expr):
            try:
                _body(expr)
            except ShapeError as exc:
                problems.append(f"{path}: {name}: {exc}")

    for path, r in alerts:
        name = r["alert"]
        ann = r.get("annotations") or {}
        shown = {k: ann[k] for k in METADATA_ANNOTATIONS if k in ann}
        if wants_metadata(r.get("labels") or {}):
            if shown != METADATA_ANNOTATIONS:
                problems.append(f"{path}: alert {name}: declares a tenant label, so it shows the "
                                f"tenant's metadata: annotations {', '.join(METADATA_ANNOTATIONS)} "
                                f"exactly as check_metadata_annotations.METADATA_ANNOTATIONS "
                                f"spells them (missing or different: "
                                f"{sorted(k for k in METADATA_ANNOTATIONS if shown.get(k) != METADATA_ANNOTATIONS[k])})")
        elif shown:
            problems.append(f"{path}: alert {name}: has no tenant label (or is a platform alert) but "
                            f"carries tenant metadata annotations {sorted(shown)}")
        source = (r.get("labels") or {}).get(ALERT_SOURCE_LABEL)
        if source != ALERT_SOURCE_TENANT:
            problems.append(f"{path}: alert {name}: {ALERT_SOURCE_LABEL}={source!r}, want "
                            f"{ALERT_SOURCE_TENANT!r} — every tenant pack alert carries it, so an "
                            f"operator selects tenant alerts with a positive matcher (#1273)")
        value = (r.get("labels") or {}).get(MAINTENANCE_LABEL)
        if value not in VALUES:
            problems.append(f"{path}: alert {name}: {MAINTENANCE_LABEL}={value!r}, want one of {VALUES}")
            continue
        try:
            n = count(r.get("expr", ""), frozenset())
        except ShapeError as exc:
            problems.append(f"{path}: alert {name}: {exc}")
            continue
        if value == PAGE and clause_records:
            # A record carries the clause: a page alert must provably not read
            # it, and a selector with no literal name may (#5014 review).
            hidden = unnamed(r.get("expr", ""), frozenset())
            if hidden:
                problems.append(f"{path}: alert {name}: {MAINTENANCE_LABEL}={PAGE} but selector(s) "
                                f"{sorted(set(hidden))} name no metric, so they may read a recording "
                                f"rule that carries the maintenance clause ({', '.join(clause_records)}) "
                                f"and mute the alert in a maintenance window; name the metric")
                continue
        if (n >= 1) != (value == MUTE):
            want = "at least 1" if value == MUTE else "0"
            problems.append(f"{path}: alert {name}: {MAINTENANCE_LABEL}={value} but its expr and the "
                            f"recording rules it reads hold {n} maintenance clause(s), want {want}")
    return problems


def _underived(rule: dict) -> dict:
    """*rule* without what this tool derives: the maintenance clause, the
    spelling of the exporter reads, the metadata annotations and the
    alert_source label."""
    r = dict(rule)
    if isinstance(r.get("labels"), dict) and "alert" in r:
        r["labels"] = {k: v for k, v in r["labels"].items() if k != ALERT_SOURCE_LABEL}
    if isinstance(r.get("annotations"), dict):
        r["annotations"] = {k: v for k, v in r["annotations"].items() if k not in METADATA_ANNOTATIONS}
    try:
        # Both sides in one spelling of the reads, then as Prometheus prints
        # them: what is left to differ is what no derived part explains.
        r["expr"] = _lib_consumer_read.promql_canonical(
            [expand_reads(strip_clause(r.get("expr", "")))])[0]
    except ShapeError:
        pass
    return r


def rewrite_problems(old: str, new: str, name: str) -> list[str]:
    """What a rewrite of the rule file *old* into *new* changed besides the
    derived parts, both read the way Prometheus reads them. The writer edits
    text; this is the net under it: a value spliced into a neighbour, a
    keep-chomp scalar losing its trailing newline, a duplicate key — anything
    but the clause and the three annotations — is refused before it is
    written (#2566 adversarial review)."""
    with tempfile.TemporaryDirectory() as d:
        a, b = Path(d) / "old" / name, Path(d) / "new" / name
        for f, text in ((a, old), (b, new)):
            f.parent.mkdir()
            f.write_text(text, encoding="utf-8", newline="\n")
        try:
            before, after = _lib_consumer_read.prometheus_rule_files([a, b])
        except _lib_consumer_read.ConsumerReadError as exc:
            return [f"the rewritten file would not load: {_lib_consumer_read.error_text(exc)}"]

    prefetch([str(r.get("expr", "")) for rf in (before, after) for doc in rf.documents
              for g in (doc or {}).get("groups") or [] for r in g.get("rules") or []])

    def documents(rf) -> list:
        # The whole reading — group keys (name, interval, labels, limit, …)
        # included — with only each rule's derived parts taken out.
        out = []
        for doc in rf.documents:
            doc = dict(doc or {})
            doc["groups"] = [{**g, "rules": [_underived(r) for r in g.get("rules") or []]}
                             for g in doc.get("groups") or []]
            out.append(doc)
        return out

    x, y = documents(before), documents(after)
    if x == y:
        return []
    gx = [g for d in x for g in d.get("groups") or []]
    gy = [g for d in y for g in d.get("groups") or []]
    diffs = [f"group {g1.get('name')}: {g1} -> {g2}" for g1, g2 in zip(gx, gy) if g1 != g2]
    return [f"the rewrite changed more than the derived parts: {d}"
            for d in diffs or [f"{len(gx)} -> {len(gy)} groups"]]


def _pack(path: Path) -> str | None:
    return _lib_consumer_read.RULE_PACKS.member(path)


@exit_on_output_write_error
def main(argv: list[str] | None = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Write the maintenance clause of tenant rule-pack alerts from their "
                    "`maintenance: mute|page` label (#3309).")
    parser.add_argument("--check", action="store_true",
                        help="verify only; exit 1 when a pack is stale or an alert violates the contract")
    parser.add_argument("--rule-packs-dir", default=None,
                        help="rule packs directory (default: the repo's rule-packs/)")
    args = parser.parse_args(argv)

    if args.rule_packs_dir:
        rp_dir = Path(args.rule_packs_dir)
    else:
        rp_dir = require_project_root(_THIS_DIR) / _lib_consumer_read.RULE_PACKS.directory
    try:
        packs = _lib_consumer_read.tenant_rule_pack_files(rp_dir)
        if not args.rule_packs_dir:
            packs += _lib_consumer_read.COMPILED_EXAMPLES.files_under(rp_dir.parent)
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: {_lib_consumer_read.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if not packs:
        print(f"ERROR: no tenant rule packs under {rp_dir}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    problems: list[str] = []
    stale: list[Path] = []
    pending: list[tuple[Path, str]] = []
    # The packs come from --rule-packs-dir when it was given (#3981).
    flag = "--rule-packs-dir" if args.rule_packs_dir else None
    for p in packs:
        if _pack(p) in _lib_consumer_read.COMPILED_PACKS:
            continue  # a compiler's output: checked below, never written
        text = p.read_text(encoding="utf-8")
        try:
            new, probs = sync_text(text, str(p))
        except ShapeError as exc:
            print(f"ERROR: {p}: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        problems += probs
        if new != text:
            stale.append(p)
            if not args.check:
                bad = rewrite_problems(text, new, p.name)
                if bad:
                    for msg in bad:
                        print(f"ERROR: {p}: {msg} — not written; this layout needs a hand edit",
                              file=sys.stderr)
                    return EXIT_CALLER_ERROR
                pending.append((p, new))
    # #3981: every rewrite was checked above and every target is judged here
    # before the first is written — a later pack that cannot be rewritten no
    # longer leaves the earlier ones changed. #4250: neither does one this
    # process may not write (a read-only pack): only the changed packs are
    # in *pending*, and the batch judges each writable before the first.
    write_repo_artifacts(pending, flag=flag)

    # Always judge the result as Prometheus reads it — after a write too, so a
    # rewrite this tool got wrong cannot exit 0.
    try:
        read = _lib_consumer_read.prometheus_rule_files(packs)
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: {_lib_consumer_read.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    problems += semantic_problems(read)

    for msg in problems:
        print(f"ERROR: {msg}", file=sys.stderr)
    if args.check and stale:
        for p in stale:
            print(f"ERROR: {p}: derived parts (maintenance clause, exporter reads, metadata annotations, alert_source) are stale — run "
                  f"`python3 scripts/tools/dx/generate_rulepack_derived.py`", file=sys.stderr)
    if problems or (args.check and stale):
        return EXIT_VIOLATION
    if stale:
        print(f"wrote {len(stale)} rule pack(s): {', '.join(p.name for p in stale)}")
    else:
        print(f"OK — {len(packs)} tenant rule pack(s): every alert's maintenance clause follows its label")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
