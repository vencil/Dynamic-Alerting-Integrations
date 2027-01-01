#!/usr/bin/env python3
"""verify_shared_rules.py — do the shared alert rules answer as the original ones do?

Reads the original rule files and what ``onboard --share-rules`` wrote from
them, and compares the two (ADR-112 §5). Nothing is changed and no Prometheus
is asked: promtool runs both sets of rules on data made for them.

Usage:
  da-tools verify-shared-rules --rule-files rules/ --onboard-dir onboard_output \\
    --series series.json
"""
import argparse
import os
import shutil
import sys
import tempfile
import textwrap
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, CallerError, Report, ToolArgumentParser, add_json_arg,
    encode_json)
from _lib_io import exit_on_yaml_file_error  # noqa: E402
from _lib_label import safe_label  # noqa: E402
from _lib_validation import is_valid_tenant_id  # noqa: E402
import _lib_consumer_read  # noqa: E402
import _lib_input  # noqa: E402
import _lib_parse_cache  # noqa: E402
import _lib_tenant_values  # noqa: E402
import _rule_share  # noqa: E402
import _rule_verify  # noqa: E402
import onboard_platform  # noqa: E402

_ONBOARD_FLAG = "--onboard-dir"
_RULES, _REPORT = "shared-rules.yaml", "shared-rules.csv"
_DRAFT = os.path.join(".onboard", "conf.d")


def _series_list(document):
    """The label sets of --series: a list of them, or the answer of
    Prometheus' ``/api/v1/series``."""
    found = document
    if isinstance(document, dict):
        if document.get("status") != "success":
            raise CallerError("--series: not a list of series, nor a successful answer of /api/v1/series",
                              "file_unreadable")
        found = document.get("data")
    if not isinstance(found, list) or not all(
            isinstance(s, dict) and all(isinstance(v, str) for v in s.values()) for s in found):
        raise CallerError("--series: every series must be a mapping of label names to strings",
                          "file_unreadable")
    return found


def _onboard_files(args):
    """(the shared rule file's text, the report's rows) of --onboard-dir."""
    [phase2] = _lib_input.selected(args, "onboard_dir", lang="en")
    if (phase2 / _REPORT).is_file() and not (phase2 / _RULES).exists():
        raise CallerError(f"{_ONBOARD_FLAG} {safe_label(str(phase2))}: onboard shared no rule, so there "
                          "is nothing to compare", "file_unreadable")
    text, report = (_lib_input.read_bytes(phase2 / name, flag=_ONBOARD_FLAG, lang="en")
                    for name in (_RULES, _REPORT))
    path = safe_label(str(phase2 / _REPORT))
    try:
        rows = _lib_input.decode_bytes(report, fmt="csv", name=str(phase2 / _REPORT))
    except _lib_input.DocumentError as e:
        raise CallerError(f"{_ONBOARD_FLAG} {path}: {safe_label(str(e))}", "file_unreadable") from e
    rows = [r for r in rows if r]
    if not rows or tuple(rows[0]) != _rule_share.COLUMNS or any(len(r) != len(rows[0]) for r in rows):
        raise CallerError(f"{_ONBOARD_FLAG} {path}: not the report onboard --share-rules writes",
                          "file_unreadable")
    (read,) = _lib_consumer_read.prometheus_rule_text_results([(str(phase2 / _RULES), text)])
    if read.problem is not None:
        raise CallerError(f"{_ONBOARD_FLAG} {safe_label(read.path)}: {safe_label(read.problem)}",
                          "file_unreadable")
    return read.groups, [dict(zip(rows[0], r)) for r in rows[1:]]


def _served(config_dir):
    """What the exporter serves from *config_dir*: its ``migrated`` thresholds
    and each tenant's namespaces."""
    tree = _lib_tenant_values.load_served_tree(config_dir)
    facts = _lib_tenant_values.load_served_facts(config_dir).tenants
    off = {(tenant, key[len(_rule_share.KEY_PREFIX):]) for tenant, values in tree.tenants.items()
           for key, said in values.keys.items()
           if key.startswith(_rule_share.KEY_PREFIX) and said.reason == "disabled"}
    return _rule_verify._Served(
        [({"__name__": s.name, **s.labels}, float(values.values[key]))
         for values in tree.tenants.values() for key, rows in values.series.items()
         if key.startswith(_rule_share.KEY_PREFIX) for s in rows],
        [{"__name__": "da_tenant_namespace", "tenant": tenant, "namespace": ns}
         for tenant, f in facts.items() for ns in f.namespaces], off)


def _served_draft(args, tenants):
    """The same of the draft conf.d onboard wrote, once its defaults reach
    every one of *tenants*: the draft has a file only for those that differ."""
    draft = Path(args.onboard_dir) / _DRAFT
    if not draft.is_dir():
        return _rule_verify._Served([], [])   # no rule has a threshold
    with tempfile.TemporaryDirectory(prefix="verify-conf.d-") as tmp:
        tree = shutil.copytree(draft, Path(tmp) / "conf.d")
        # A name no tenant can have is never served, so it gets no file.
        named = {t for t in tenants if is_valid_tenant_id(t)}
        for tenant in sorted(named - set(_lib_tenant_values.load_served_facts(tree).tenants)):
            (tree / f"{tenant}.yaml").write_text(
                encode_json({"tenants": {tenant: {}}}), encoding="utf-8", newline="\n")
        return _served(tree)


def _originals(args):
    """(every alert of --rule-files, the names of their recording rules), as
    onboard reads them."""
    sources = []
    files = _lib_input.selected(args, "rule_files", lang="en", exclude=args.exclude)
    _, records, summary = onboard_platform.analyze_rule_files(files, _rule_share.LABEL, sources_out=sources)
    if summary["errors"]:
        raise CallerError("every rule file must be read: " + safe_label("; ".join(summary["errors"])),
                          "file_unreadable")
    return sources, [r["name"] for r in records]


def _parser():
    parser = ToolArgumentParser(
        description=i18n_text(
            "比對共用告警規則與原本各租戶的規則，確認告警結果相同",
            "Compare the shared alert rules with the original per-tenant ones and check that "
            "they raise the same alerts"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            Examples:
              %(prog)s --rule-files rules/ --onboard-dir onboard_output --series series.json
        """))
    _lib_input.add_input(parser, "--rule-files", select=_lib_consumer_read.FILES_TO_READ, many=True,
                         required=True, empty=_lib_input.EMPTY_REFUSED, metavar="PATH",
                         help=i18n_text("原本的告警規則檔或目錄，與 onboard 讀的相同，可給多個",
                                        "The original rule files or directories, the ones onboard read; "
                                        "several values"))
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                        help=i18n_text("略過符合的規則檔，可重複給，與 onboard 的 --exclude 相同",
                                       "Skip matching rule files; repeatable, as in onboard"))
    _lib_input.add_input(parser, "--onboard-dir", select=_lib_input.TopLevel("phase2-rules"),
                         empty=_lib_input.EMPTY_REFUSED, required=True, metavar="DIR",
                         help=i18n_text("onboard --share-rules 的輸出目錄（它的 -o）",
                                        "The directory onboard --share-rules wrote to (its -o)"))
    _lib_input.add_input(parser, "--series", decode=_lib_input.Document("json", (list, dict)),
                         required=True, metavar="FILE",
                         help=i18n_text("各租戶序列的標籤清單（JSON），或 Prometheus /api/v1/series 的回應",
                                        "The labels of the tenants' series as a JSON list, or the answer "
                                        "of Prometheus' /api/v1/series"))
    _lib_input.add_input(parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
                         empty=_lib_input.EMPTY_REFUSED, metavar="DIR",
                         help=i18n_text(
                             "已併入閾值的 conf.d 目錄，namespace 與租戶不同名就要給（預設：onboard 寫的草稿）",
                             "The conf.d directory with the thresholds merged in; needed when a namespace "
                             "is not named like its tenant (default: the draft onboard wrote)"))
    add_json_arg(parser)
    return parser


@exit_on_yaml_file_error
@_lib_tenant_values.exit_on_served_values_error
@_lib_parse_cache.exit_on_parse_tree_error
def main():
    """CLI entry point: compare the shared rules with the originals."""
    try_utf8_stdout()
    args = _parser().parse_args()
    series = _series_list(_lib_input.document(args, "series", lang="en"))
    try:
        groups, report = _onboard_files(args)
        sources, records = _originals(args)
        with _lib_parse_cache.session():
            tenant_of = onboard_platform._tenant_of_namespace(args)
            if args.config_dir is not None:
                served = _served(Path(args.config_dir))
            else:
                about = {_rule_share._namespace_of(s.alert)[0] for s in sources} - {None}
                served = _served_draft(args, about)
        result = _rule_verify.verify(sources, groups, report, series, tenant_of, served, records)
    except (_rule_verify.CannotVerify, _lib_consumer_read.ConsumerReadError) as e:
        said = _lib_consumer_read.error_text(e) if isinstance(
            e, _lib_consumer_read.ConsumerReadError) else str(e)
        raise CallerError(f"cannot compare the rules: {safe_label(said)}", "not_compared") from e
    status = EXIT_VIOLATION if result.found else EXIT_OK
    if args.json:
        return Report(_rule_verify.document(result), status)
    print("\n".join(safe_label(line) for line in _rule_verify.lines(result)))
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
