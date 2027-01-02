#!/usr/bin/env python3
"""Partition ownership of a shared database: the join the rule packs are written with (#4391, #4581, ADR-110).

One database can serve several tenants. Its exporters are scraped under the
tenant that owns them (the namespace tenant); the tenant whose data lives in
a partition (an Oracle or DB2 tablespace) gets the partition's series only
through a declaration the OWNER writes in its own tenant file
(``_partition_owners``). The threshold-exporter serves each entry as

    da_partition_owner{tenant=<owner>, db_name, tablespace, partition_tenant} 1

``db_name`` is the database's own name, which the exporter's queries read
from the database itself (rule-packs/exporters/<pack>.yaml): every instance
of a RAC database, every member of a pureScale one, serves the same value,
so one entry moves all of their series and a node added later needs none.
Every partition-level recording rule of :data:`PARTITION_METRICS` reads its
raw metric through :func:`record_expr`:

* a series whose ``(tenant, db_name, <label>)`` matches a row is multiplied
  by that row (value 1), takes ``partition_tenant`` (``group_left``), keeps
  its owner in ``partition_owner``, and has ``partition_tenant`` written over
  ``tenant``. ``tenant`` is part of the key, so a row can
  only move series already attributed to the owner that wrote it.
* a series no row matches is kept as it is (``or … unless``): an undeclared
  partition stays with the owner, and so does a series with no ``db_name``
  (an exporter still on a queries file from before #4581).
* the right side is reduced to ONE row per ``(tenant, db_name, <label>)``
  first — ``topk by(<key>) (1, max by(<key>, partition_tenant) (…))``. Two
  rows for one partition (two exporter replicas disagreeing for a moment
  during a reload — the chart runs two —, or the same declaration arriving
  from two clusters) would otherwise be a many-to-many match: the rule fails
  to evaluate and every tablespace alert of every tenant goes silent. With
  the reduction one of them wins (which one is not specified) and
  PartitionOwnerConflict names the partition. The left side may hold many
  series per key (one per instance of the database); ``group_left`` takes
  them all.
* ``max by`` drops the threshold-exporter replica's own labels
  (``instance``, ``pod``, ``da_cluster``).
* ``da_cluster`` (ADR-401) is not in the key. A declaration is the tenant's,
  like a threshold (ADR-401 §Contract item 3): one per owner, whichever cluster the
  threshold-exporter runs in; ``max by`` drops the cluster of the copy it came
  through, and the raw series keep their own ``da_cluster`` through the join.

Four alerts (rule-packs/rule-pack-liveness.yaml) watch the declarations, all
to the owner (their ``tenant`` is the owner):

* PartitionOwnerConflict — two rows for one partition (:func:`conflict_expr`).
* PartitionOwnerUnmatched — the declared database serves the owner's series
  of the partition label, but none with the declared partition
  (:func:`unmatched_expr`): a dropped or mistyped partition.
* PartitionOwnerDatabaseUnseen — no series of a partition metric of the
  owner carries the declared ``db_name`` (:func:`database_unseen_expr`): a
  mistyped name, a renamed database, an exporter still on a queries file
  without ``db_name``. It looks back one hour at most, so the Prometheus
  retention does not matter. Two cases hold back only the declarations of the databases an
  exporter of the owner served within the last hour (read from
  :data:`DATABASES_RECORD`); the owner's other declarations still fire.
  One: that exporter's database does not answer — its DatabaseDown says
  so. The exporters are told by the liveness series the platform's
  presence registry declares (:func:`liveness_selectors`); a database
  answers while its liveness query's ``query_timestamp`` moves. Two: that
  exporter's target is down (``up == 0``), a liveness series of that pack
  was seen at its address within the last hour, and the owner declares
  that same pack in ``_expected_exporters``: TenantExporterAbsent (or,
  with another target of the owner up, TenantExporterReplicaDown) names
  that exporter — both read that declaration, so an owner without one
  keeps this alert. A down target that never served the liveness series
  (a port pointing at another kind of exporter) does not hold anything
  back, and neither does an outage longer than the hour, once the 30m
  ``for:`` has passed (1h30m after the last sample).
* PartitionOwnerDatabaseAmbiguous — a declared ``db_name`` served with more
  than one value of the database's id (:data:`DATABASE_ID_LABELS`; Oracle's
  DBID): two databases of the owner share the name, and one entry moves
  both (:func:`ambiguous_expr`). A clone keeps its source's DBID and is not
  seen; two databases are seen only while both answer.

Regenerate after editing :data:`PARTITION_METRICS` or a template::

    python3 scripts/tools/_lib_partition_owner.py --write

``tests/rulepacks/test_partition_owner.py`` holds every rule's ``expr`` equal
to what this module renders, the labels equal to the exporter's
(``config.PartitionLabels``), and each metric to a label its exporter serves.

Standard library only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import _lib_metric_sources  # noqa: E402  (the up of every exporter target)
import _lib_exitcodes  # noqa: E402  (the one exit path: tests/shared/test_single_exit_path.py)
from _lib_consumer_read import RULE_PACKS  # noqa: E402  (#3471: the rule-pack file names)
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    exit_on_output_write_error, is_special_file, write_repo_artifacts)
from _lib_i18n import detect_cli_lang  # noqa: E402  (dev-rules §9: CLI help 語言)

#: The series threshold-exporter serves per `_partition_owners` entry
#: (internal/scrape/collector.go partitionOwnerDesc).
INFO_METRIC = "da_partition_owner"
#: Its label carrying the declared database — the label the raw partition
#: metrics carry the database's own name in (rule-packs/exporters/<pack>.yaml).
DATABASE_LABEL = "db_name"
#: Its label carrying the tenant the partition is handed to.
TARGET_LABEL = "partition_tenant"
#: The label a moved series keeps its owner in before ``tenant`` is
#: overwritten: two owners' series that differ only in ``tenant`` (one scrape
#: address under two tenants — static or DNS targets) handing one partition
#: to one tenant would otherwise become one label set, and Prometheus fails
#: the whole rule ("vector cannot contain metrics with the same labelset")
#: for every tenant. The outer ``max by`` drops it.
OWNER_LABEL = "partition_owner"

#: pack → the partition-level recording rules: (record, raw metric, partition
#: label). The first version: Oracle and DB2 tablespace usage. A rule is
#: listed here only when the label is one its exporter serves on the metric
#: (rule-packs/exporters/<pack>.yaml) and one the exporter may be handed
#: (config.PartitionLabels).
PARTITION_METRICS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "oracle": (("tenant:oracle_tablespace_used_percent:max", "oracledb_tablespace_used_percent", "tablespace"),),
    "db2": (("tenant:db2_tablespace_used_percent:max", "db2_tablespace_used_percent", "tablespace"),),
}

#: pack → the label its partition metrics carry the database's id in, for a
#: pack whose database has one: two databases that share a db_name differ
#: there (PartitionOwnerDatabaseAmbiguous). DB2 has none.
DATABASE_ID_LABELS: dict[str, str] = {"oracle": "dbid"}

#: The series threshold-exporter serves per `_expected_exporters` entry; the
#: exporter alerts (TenantExporterAbsent, TenantExporterReplicaDown) read it.
EXPECTED_METRIC = "tenant_expected_exporter"

LIVENESS_PACK = Path(RULE_PACKS.directory) / RULE_PACKS.file_name("liveness")

#: The maintenance clause all the alerts end in (they are `maintenance: mute`),
#: spelled as dx/generate_rulepack_derived.py MAINTENANCE_TAIL spells it —
#: tests/rulepacks/test_partition_owner.py holds the two equal.
_MAINTENANCE_TAIL = 'unless on(tenant)\n(user_state_filter{filter="maintenance"} == 1)'

_PAD = "  "


def _indent(text: str, depth: int) -> str:
    return "\n".join(_PAD * depth + line for line in text.split("\n"))


def partition_labels() -> list[str]:
    """Every partition label a rule joins on, sorted."""
    return sorted({label for rows in PARTITION_METRICS.values() for _r, _m, label in rows})


def _owner_rows(label: str) -> str:
    """The declarations of *label*, one row per (owner, database, partition,
    target), the replica's labels dropped."""
    return (f"max by(tenant, {DATABASE_LABEL}, {label}, {TARGET_LABEL}) "
            f"({INFO_METRIC}{{{label}!=\"\"}})")


def record_expr(metric: str, label: str) -> str:
    """The expr of a partition-level recording rule over *metric*: per
    (tenant, da_cluster), the max — each series first moved to the tenant a
    declaration hands its partition to."""
    key = f"tenant, {DATABASE_LABEL}, {label}"
    moved = "\n".join([
        "label_replace(",
        "  label_replace(",
        f"    {metric}",
        f"    * on({key}) group_left({TARGET_LABEL})",
        f"    topk by({key}) (1,",
        _indent(_owner_rows(label), 3),
        "    ),",
        f'    "{OWNER_LABEL}", "$1", "tenant", "(.*)"),',
        f'  "tenant", "$1", "{TARGET_LABEL}", "(.+)")',
    ])
    kept = "\n".join([
        "(",
        f"  {metric}",
        f"  unless on({key})",
        _indent(_owner_rows(label), 1),
        ")",
    ])
    return "\n".join([
        "max by(tenant, da_cluster) (",
        _indent(moved, 1),
        "  or",
        _indent(kept, 1),
        ")",
    ])


def _all_rows() -> str:
    """Every declaration once per (owner, database, partition, target)."""
    labels = ", ".join(partition_labels())
    return f"max by(tenant, {DATABASE_LABEL}, {labels}, {TARGET_LABEL}) ({INFO_METRIC})"


def conflict_expr() -> str:
    """PartitionOwnerConflict: a partition of an owner handed to more than
    one tenant at once, outside the owner's maintenance."""
    labels = ", ".join(partition_labels())
    return "\n".join([
        f"count by(tenant, {DATABASE_LABEL}, {labels}) (",
        f"  {_all_rows()}",
        ") > 1",
        _MAINTENANCE_TAIL,
    ])


def _label_metrics(label: str) -> str:
    """The raw partition metrics that carry *label*, ``or``-ed."""
    return " or ".join(m for rows in PARTITION_METRICS.values()
                       for _r, m, lab in rows if lab == label)


def _all_metrics() -> str:
    """Every raw partition metric, ``or``-ed."""
    return " or ".join(m for rows in PARTITION_METRICS.values() for _r, m, _l in rows)


def _declared_databases() -> str:
    """Every declared (owner, database) once."""
    return "\nor\n".join(
        f"max by(tenant, {DATABASE_LABEL}) ({INFO_METRIC}{{{label}!=\"\"}})"
        for label in partition_labels())


def liveness_selectors() -> list[str]:
    """The presence selectors of every pack in :data:`PARTITION_METRICS`, as
    the platform's presence registry declares them
    (rule-packs/threshold-registry.yaml ``presence:``, read through
    _lib_exporter_presence): one series per exporter that is scraped and
    answers, whether or not its database does."""
    return [sel for sels in liveness_by_pack().values() for sel in sels]


def liveness_by_pack() -> dict[str, list[str]]:
    """:func:`liveness_selectors`, kept apart per pack."""
    import _lib_exporter_presence as presence  # noqa: PLC0415  (scripts/tools)
    table = presence.presence_table()
    out: dict[str, list[str]] = {}
    for pack in PARTITION_METRICS:
        entries = table.get(pack, ())
        if not entries:
            raise ValueError(f"pack {pack!r} has partition metrics but no presence entry")
        out[pack] = list(entries)
    return out


#: The query-exporter built-in a presence selector reads (served whenever the
#: exporter runs) and the one that moves only when that query succeeds.
_PRESENCE_METRIC = "query_interval"
_SUCCESS_METRIC = "query_timestamp"
#: How long a database may go without its liveness query succeeding before it
#: reads as down: the window OracleDatabaseDown / DB2DatabaseDown use.
_ANSWER_WINDOW = "90s"


def database_down_expr() -> str:
    """The owners' exporters whose database does not answer: a liveness
    series (the exporter runs) whose query's ``query_timestamp`` has not
    moved in :data:`_ANSWER_WINDOW`."""
    terms = []
    for sel in liveness_selectors():
        if not sel.startswith(_PRESENCE_METRIC + "{"):
            raise ValueError(f"presence selector {sel!r} is not query-exporter's {_PRESENCE_METRIC}: "
                             "cannot tell whether its database answers")
        ok = _SUCCESS_METRIC + sel[len(_PRESENCE_METRIC):]
        terms.append(f"({sel} unless on(tenant, instance, da_cluster) "
                     f"(changes({ok}[{_ANSWER_WINDOW}]) > 0))")
    return "\nor\n".join(terms)


def exporter_down_expr() -> str:
    """The owners with an Oracle or DB2 exporter down that an exporter alert
    names: a target of the owner with ``up == 0`` at whose address a
    liveness series of a pack was seen within the lookback, the owner
    declaring that same pack in ``_expected_exporters``."""
    import _lib_exporter_presence as presence  # noqa: PLC0415  (scripts/tools)
    # Per pack: an exporter of the pack was seen at the address within the
    # lookback AND the owner declares that same pack, so the exporter alert
    # that names the outage is about that exporter (not about another kind
    # the owner declares). The pack's selectors are grouped before the join:
    # `and` binds tighter than `or`, so ungrouped, every selector but the last
    # would be excused with no declaration.
    recent = " or ".join(
        "((" + " or ".join(f"max_over_time({sel}[{presence.UNDECLARED_LOOKBACK}])" for sel in sels)
        + f") and on(tenant) group by(tenant) ({EXPECTED_METRIC}{{{presence.KIND_LABEL}=\"{pack}\"}}))"
        for pack, sels in liveness_by_pack().items())
    return (f"max by(tenant, instance) ({_lib_metric_sources.TENANT_TARGET_UP_RECORD} == 0)"
            f" and on(tenant, instance) max by(tenant, instance) ({recent})")


def unmatched_expr() -> str:
    """PartitionOwnerUnmatched: a declaration no raw series of a partition
    metric of its label matches, while the declared database does serve
    series of that label under the owner (a database with none is
    PartitionOwnerDatabaseUnseen's), outside the owner's maintenance."""
    branches = []
    for label in partition_labels():
        metrics = _label_metrics(label)
        branches.append("\n".join([
            "(",
            f"  {_owner_rows(label)}",
            f"  unless on(tenant, {DATABASE_LABEL}, {label})",
            f"  ({metrics})",
            ")",
            f"and on(tenant, {DATABASE_LABEL})",
            f"max by(tenant, {DATABASE_LABEL}) ({metrics})",
        ]))
    return "\n".join([
        "(",
        _indent("\nor\n".join(f"(\n{_indent(b, 1)}\n)" for b in branches), 1),
        ")",
        _MAINTENANCE_TAIL,
    ])


#: The recording rule that keeps which databases each exporter serves: one
#: series per (tenant, instance, da_cluster, db_name) a partition metric
#: carries, so "which databases did this exporter serve within the lookback"
#: reads a handful of series, not every tablespace series' samples.
DATABASES_RECORD = "tenant_instance:partition_db_name:present"


def databases_record_expr() -> str:
    """:data:`DATABASES_RECORD`: every database a partition metric carries
    now, per exporter. A series with no ``db_name`` names no database."""
    metrics = " or ".join(f"{m}{{{DATABASE_LABEL}!=\"\"}}"
                          for rows in PARTITION_METRICS.values() for _r, m, _l in rows)
    return f"group by(tenant, instance, da_cluster, {DATABASE_LABEL}) ({metrics})"


def _databases_at(instances: str) -> str:
    """(tenant, db_name) of every database :data:`DATABASES_RECORD` saw at
    one of *instances* ((tenant, instance) rows) within the lookback."""
    import _lib_exporter_presence as presence  # noqa: PLC0415  (scripts/tools)
    return "\n".join([
        f"max by(tenant, {DATABASE_LABEL}) (",
        _indent(f"max_over_time({DATABASES_RECORD}[{presence.UNDECLARED_LOOKBACK}])", 1),
        _indent("and on(tenant, instance)", 1),
        _indent("(", 1),
        _indent(instances, 2),
        _indent(")", 1),
        ")",
    ])


def database_unseen_expr() -> str:
    """PartitionOwnerDatabaseUnseen: a declared database no raw partition
    series of the owner carries, outside the owner's maintenance. Not for a
    database an exporter of the owner served within the lookback when that
    exporter's database does not answer, or when the exporter is down and an
    exporter alert names it (:func:`exporter_down_expr`): DatabaseDown or the
    exporter alert says so. Only those databases' declarations wait; the
    owner's others still fire."""
    down = "max by(tenant, instance) (\n" + _indent(database_down_expr(), 1) + "\n)"
    return "\n".join([
        "(",
        _indent(_declared_databases(), 1),
        ")",
        f"unless on(tenant, {DATABASE_LABEL})",
        f"max by(tenant, {DATABASE_LABEL}) ({_all_metrics()})",
        # Grouped: `unless` and `and` bind alike, left to right, so ungrouped
        # an inner `and` would apply to everything before it.
        f"unless on(tenant, {DATABASE_LABEL})",
        "(",
        _indent(_databases_at(down), 1),
        ")",
        f"unless on(tenant, {DATABASE_LABEL})",
        "(",
        _indent(_databases_at(exporter_down_expr()), 1),
        ")",
        _MAINTENANCE_TAIL,
    ])


def ambiguous_expr() -> str:
    """PartitionOwnerDatabaseAmbiguous: a declared database whose name the
    owner's partition series carry with more than one database id, outside
    the owner's maintenance."""
    terms = []
    for pack, id_label in DATABASE_ID_LABELS.items():
        for _r, metric, _l in PARTITION_METRICS[pack]:
            terms.append(f"max by(tenant, {DATABASE_LABEL}, {id_label}) ({metric})")
    ids = sorted(set(DATABASE_ID_LABELS.values()))
    if len(ids) != 1:
        raise ValueError(f"database id labels {ids}: the alert counts one label")
    return "\n".join([
        f"count by(tenant, {DATABASE_LABEL}) (",
        _indent("\nor\n".join(terms), 1),
        ") > 1",
        f"and on(tenant, {DATABASE_LABEL})",
        "(",
        _indent(_declared_databases(), 1),
        ")",
        _MAINTENANCE_TAIL,
    ])


def rule_exprs() -> dict[tuple[Path, str, str], str]:
    """(pack, "record" | "alert", name) → the rule's whole ``expr`` (no
    trailing newline), every exporter series read as ``_lib_tenant_read``
    says: the functions above name the metric alone, as a pack's author does."""
    out: dict[tuple[Path, str, str], str] = {}
    for pack, rows in PARTITION_METRICS.items():
        path = Path(RULE_PACKS.directory) / RULE_PACKS.file_name(pack)
        for record, metric, label in rows:
            out[(path, "record", record)] = record_expr(metric, label)
    out[(LIVENESS_PACK, "record", DATABASES_RECORD)] = databases_record_expr()
    out[(LIVENESS_PACK, "alert", "PartitionOwnerConflict")] = conflict_expr()
    out[(LIVENESS_PACK, "alert", "PartitionOwnerUnmatched")] = unmatched_expr()
    out[(LIVENESS_PACK, "alert", "PartitionOwnerDatabaseUnseen")] = database_unseen_expr()
    out[(LIVENESS_PACK, "alert", "PartitionOwnerDatabaseAmbiguous")] = ambiguous_expr()
    dx_dir = os.path.join(_HERE, "dx")
    if dx_dir not in sys.path:
        sys.path.insert(0, dx_dir)
    import generate_rulepack_derived  # noqa: PLC0415  (scripts/tools/dx: writes that read into every pack)
    generate_rulepack_derived.prefetch(list(out.values()))
    return {key: generate_rulepack_derived.expand_reads(expr) for key, expr in out.items()}


def _expr_span(text: str, kind: str, name: str) -> tuple[int, int, str]:
    """(start, stop, indent) of the ``expr: |`` block scalar body of the rule
    ``- <kind>: <name>``; ValueError when it or a block-scalar expr is not there."""
    lines = text.split("\n")
    offsets, pos = [], 0
    for line in lines:
        offsets.append(pos)
        pos += len(line) + 1
    heads = [i for i, line in enumerate(lines) if line.strip() == f"- {kind}: {name}"]
    if len(heads) != 1:
        raise ValueError(f"{kind} {name}: found {len(heads)} times, want 1")
    i = heads[0] + 1
    key_indent = len(lines[heads[0]]) - len(lines[heads[0]].lstrip()) + 2
    if lines[i].strip() != "expr: |" or len(lines[i]) - len(lines[i].lstrip()) != key_indent:
        raise ValueError(f"{kind} {name}: the line after it is not `expr: |`")
    j = i + 1
    while j < len(lines) and (lines[j].strip() == "" or
                              len(lines[j]) - len(lines[j].lstrip()) > key_indent):
        j += 1
    # Trailing blank lines belong to what follows, not to the expr.
    while j - 1 > i and lines[j - 1].strip() == "":
        j -= 1
    return offsets[i + 1], offsets[j], " " * (key_indent + 2)


def rewrite(text: str, kind: str, name: str, expr: str) -> str:
    """*text* with the expr body of ``- <kind>: <name>`` replaced by *expr*."""
    start, stop, pad = _expr_span(text, kind, name)
    body = "".join(pad + line + "\n" for line in expr.split("\n"))
    return text[:start] + body + text[stop:]


@exit_on_output_write_error
def main(argv: list[str] | None = None) -> int:
    zh = detect_cli_lang() == "zh"
    parser = _lib_exitcodes.ToolArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help=("依分區表改寫各規則的 expr" if zh
                              else "rewrite the rules' expr from the partition table"))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]),
                        help=("改寫哪棵樹的規則包，presence 登錄也讀那棵樹的（預設：本工作樹）" if zh
                              else "the tree whose rule packs are rewritten and whose presence "
                                   "registry is read (default: this tree's)"))
    args = parser.parse_args(argv)
    stale = []
    texts: dict[Path, str] = {}
    originals: dict[Path, str] = {}
    try:
        import _lib_exporter_presence as presence  # noqa: PLC0415  (scripts/tools)
        with presence.registry_of(args.root):
            exprs = rule_exprs()
        for (pack, kind, name), expr in exprs.items():
            path = Path(args.root) / pack
            text = texts.get(path)
            if text is None:
                if is_special_file(path):
                    raise ValueError(f"{path}: not a regular file")
                text = originals[path] = path.read_text(encoding="utf-8")
            new = rewrite(text, kind, name, expr)
            if new != text:
                stale.append(f"{pack}: {kind} {name}")
            texts[path] = new
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not stale:
        print("partition-owner expressions up to date")
        return 0
    if not args.write:
        for item in stale:
            print(f"{item}: expr is stale; run with --write", file=sys.stderr)
        return 1
    write_repo_artifacts([(path, text) for path, text in texts.items()
                          if text != originals[path]])
    for item in stale:
        print(f"{item}: expr rewritten")
    return 0


if __name__ == "__main__":
    _lib_exitcodes.run(main)
