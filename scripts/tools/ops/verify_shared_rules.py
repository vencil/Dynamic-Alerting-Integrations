#!/usr/bin/env python3
"""verify_shared_rules.py — do the shared alert rules answer as the original ones do?

Reads the original rule files and what ``onboard --share-rules`` wrote from
them, and compares the two (ADR-112 §5): promtool runs both sets of rules on
data made for them. Prometheus is only asked which series the tenants have, and
not even that with ``--series``. Nothing is changed.

``--running 7d`` compares them where both run instead, once the shared rules are
loaded beside the originals: what Prometheus has loaded, and what the two did in
that time. It is asked once; nothing stays running.

Usage:
  da-tools verify-shared-rules --rule-files rules/ --onboard-dir onboard_output \\
    --prometheus http://prometheus:9090
  da-tools verify-shared-rules --rule-files rules/ --onboard-dir onboard_output \\
    --config-dir conf.d/ --prometheus http://prometheus:9090 --running 7d
"""
import argparse
import os
import shutil
import sys
import tempfile
import textwrap
import urllib.parse
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, CallerError, Report, ToolArgumentParser, add_json_arg,
    encode_json)
from _lib_io import (  # noqa: E402
    PROMETHEUS_DEFAULT_URL, PROMETHEUS_ENV, add_prometheus_arg, exit_on_yaml_file_error, prometheus_url)
from _lib_label import safe_label  # noqa: E402
from _lib_prometheus import QueryError, label_value, partial_answer, prometheus_instant  # noqa: E402
from _lib_validation import am_duration_seconds, is_valid_tenant_id  # noqa: E402
import _lib_consumer_read  # noqa: E402
import _lib_input  # noqa: E402
import _lib_parse_cache  # noqa: E402
import _lib_tenant_values  # noqa: E402
import _grar_parse  # noqa: E402
import _rule_running  # noqa: E402
import _rule_share  # noqa: E402
import _rule_verify  # noqa: E402
import onboard_platform  # noqa: E402

_ONBOARD_FLAG = "--onboard-dir"
_RULES, _REPORT = "shared-rules.yaml", "shared-rules.csv"
_DRAFT = os.path.join(".onboard", "conf.d")
_QUERY_TIMEOUT_S = 60    # one namespace's every series


def _series_list(document):
    """The label sets of --series: a list of them, or Prometheus' answer to an
    instant query (``/api/v1/query``) or to ``/api/v1/series``."""
    found = document
    if isinstance(document, dict):
        if document.get("status") != "success":
            raise CallerError("--series: not a list of series, nor a successful answer of Prometheus",
                              "file_unreadable")
        if partial_answer(document):
            # a series that is not there cannot show that a shared rule reads too much
            raise CallerError("--series: the answer may lack series: "
                              f"{partial_answer(document)}", "file_unreadable")
        found = document.get("data")
        if isinstance(found, dict) and found.get("resultType") == "vector" and isinstance(found.get("result"), list):
            found = [row.get("metric") if isinstance(row, dict) else None for row in found["result"]]
    if not isinstance(found, list) or not all(
            isinstance(s, dict) and all(isinstance(v, str) for v in s.values()) for s in found):
        raise CallerError("--series: every series must be a mapping of label names to strings",
                          "file_unreadable")
    return found


def _refuse_login(url, instead):
    if "@" in urllib.parse.urlsplit(url).netloc:    # never sent, and every message would print it
        raise CallerError("the Prometheus URL holds a user name or password, which is not supported: "
                          + instead, "url_userinfo")


def _series_now(url, namespaces):
    """The labels of every series Prometheus has of *namespaces* now. Not its
    ``/api/v1/series``: that also lists series that ended within the time asked
    for, and a comparison would take a pod that is gone for one more.
    One namespace's at a time: a fleet's are too many to hold."""
    _refuse_login(url, "save the answer with a client that logs in, and give it with --series")
    where, found = safe_label(url), False
    for ns in sorted(namespaces):
        try:
            rows = prometheus_instant(url, f'{{{_rule_share.LABEL}="{label_value(ns)}"}}',
                                      timeout=_QUERY_TIMEOUT_S, complete=True)
        except QueryError as e:
            raise CallerError(f"cannot read the tenants' series from {where}: {safe_label(str(e))}. Name "
                              "another with --prometheus, or give a saved answer with --series",
                              "prometheus_unreachable") from e
        series = [row.get("metric") or {} for row in rows]
        found = found or bool(_rule_verify.tenants_own(series))
        yield series
    if namespaces and not found:
        raise CallerError(f"{where} has no series of any of the rules' "
                          f"{len(namespaces)} namespaces: is it the Prometheus that runs them?",
                          "no_series")


def _tell(done, of):
    """Say on stderr how far a long comparison is."""
    if done < of:
        print(f"compared {done} of {of} alerts", file=sys.stderr, flush=True)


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
    """(every alert of --rule-files, their recording rules), as onboard reads them."""
    sources, records = [], []
    files = _lib_input.selected(args, "rule_files", lang="en", exclude=args.exclude)
    *_, summary = onboard_platform.analyze_rule_files(files, _rule_share.LABEL, sources_out=sources,
                                                      records_out=records)
    if summary["errors"]:
        raise CallerError("every rule file must be read: " + safe_label("; ".join(summary["errors"])),
                          "file_unreadable")
    return sources, records


def _period(text):
    """argparse ``type=`` of --running."""
    seconds = am_duration_seconds(text)
    if not seconds or seconds < 60:
        raise argparse.ArgumentTypeError("not a duration of at least a minute, such as 7d or 12h")
    return seconds


def _running(args, sources, groups, report, tenant_of, served, plan):
    """What --running found."""
    url = prometheus_url(args.prometheus)
    _refuse_login(url, "give one that needs none")
    active = frozenset() if args.config_dir is None else _grar_parse.load_tenant_tree(args.config_dir).migrated_active
    try:
        return _rule_running.compare(sources, groups, report, tenant_of, served, plan, url, args.running,
                                     active, tell=_tell)
    except QueryError as e:
        raise CallerError(f"{safe_label(url)} did not answer: {safe_label(e.answer or str(e))}", "prometheus_unreachable") from e


def _parser():
    parser = ToolArgumentParser(
        description=i18n_text(
            "比對共用告警規則與原本各租戶的規則，確認告警結果相同",
            "Compare the shared alert rules with the original per-tenant ones and check that "
            "they raise the same alerts"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            Examples:
              %(prog)s --rule-files rules/ --onboard-dir onboard_output --prometheus http://prometheus:9090
              %(prog)s --rule-files rules/ --onboard-dir onboard_output --config-dir conf.d/ \\
                --prometheus http://prometheus:9090 --running 7d
        """))
    _lib_input.add_input(parser, "--rule-files", select=_lib_consumer_read.FILES_TO_READ, many=True,
                         required=True, empty=_lib_input.EMPTY_REFUSED, metavar="PATH",
                         help=i18n_text("原本的告警規則檔或目錄，與 onboard 讀的相同，可給多個",
                                        "The original rule files or directories, the ones onboard read; "
                                        "several values"))
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                        help=i18n_text("略過符合的規則檔，可重複給，與 onboard 的 --exclude 相同",
                                       "Skip matching rule files; repeatable, as in onboard"))
    onboard_platform.add_keep_arg(parser)
    _lib_input.add_input(parser, "--onboard-dir", select=_lib_input.TopLevel("phase2-rules"),
                         empty=_lib_input.EMPTY_REFUSED, required=True, metavar="DIR",
                         help=i18n_text("onboard --share-rules 的輸出目錄（它的 -o）",
                                        "The directory onboard --share-rules wrote to (its -o)"))
    source = parser.add_mutually_exclusive_group()
    _lib_input.add_input(source, "--series", decode=_lib_input.Document("json", (list, dict)),
                         metavar="FILE",
                         help=i18n_text("改從檔案讀各租戶的序列，不連 Prometheus：Prometheus 即時查詢的回應，或標籤清單（JSON）",
                                        "Read the tenants' series from a file and ask no Prometheus: its answer "
                                        "to an instant query, or a JSON list of labels"))
    add_prometheus_arg(source, help_text=i18n_text(
        f"從哪個 Prometheus 讀各租戶現有的序列（預設：${PROMETHEUS_ENV}，否則 {PROMETHEUS_DEFAULT_URL}）",
        f"The Prometheus to read the tenants' present series from (default: ${PROMETHEUS_ENV}, "
        f"else {PROMETHEUS_DEFAULT_URL})"))
    _lib_input.add_input(parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
                         empty=_lib_input.EMPTY_REFUSED, metavar="DIR",
                         help=i18n_text(
                             "已併入閾值的 conf.d 目錄，namespace 與租戶不同名就要給（預設：onboard 寫的草稿）",
                             "The conf.d directory with the thresholds merged in; needed when a namespace "
                             "is not named like its tenant (default: the draft onboard wrote)"))
    parser.add_argument("--running", type=_period, metavar="DURATION", help=i18n_text(
        "共用規則已與原本的規則一起載入時，改為比對兩者在 Prometheus 裡最近這段時間的表現，例如 7d",
        "Once the shared rules are loaded beside the originals: compare what the two did in Prometheus "
        "in the last DURATION instead, such as 7d"))
    add_json_arg(parser)
    return parser


@exit_on_yaml_file_error
@_lib_tenant_values.exit_on_served_values_error
@_lib_parse_cache.exit_on_parse_tree_error
def main():
    """CLI entry point: compare the shared rules with the originals."""
    try_utf8_stdout()
    parser = _parser()
    args = parser.parse_args()
    if args.running is not None and args.series is not None:
        parser.error("argument --series: not allowed with argument --running")
    compared = _rule_verify if args.running is None else _rule_running
    series = None if args.series is None else iter([
        _series_list(_lib_input.document(args, "series", lang="en"))])
    try:
        groups, report = _onboard_files(args)
        sources, records = _originals(args)
        about = {_rule_share._namespace_of(s.alert)[0] for s in sources} - {None}
        with _lib_parse_cache.session():
            tenant_of = onboard_platform._tenant_of_namespace(args)
            plan = onboard_platform.shared_plan(args, sources, records, tenant_of)
            if args.config_dir is not None:
                served = _served(Path(args.config_dir))
            else:
                served = _served_draft(args, about)
        if args.running is None and series is None:    # last: the files' faults are told without it
            series = _series_now(prometheus_url(args.prometheus), about)
        if args.running is None:
            result = _rule_verify.verify(sources, groups, report, series, tenant_of, served, plan,
                                         tell=_tell)
        else:
            result = _running(args, sources, groups, report, tenant_of, served, plan)
    except (_rule_verify.CannotVerify, _lib_consumer_read.ConsumerReadError) as e:
        said = _lib_consumer_read.error_text(e) if isinstance(
            e, _lib_consumer_read.ConsumerReadError) else str(e)
        raise CallerError(f"cannot compare the rules: {safe_label(said)}", "not_compared") from e
    status = EXIT_VIOLATION if result.found else EXIT_OK
    if args.json:
        return Report(compared.document(result), status)
    print("\n".join(safe_label(line) for line in compared.lines(result)))
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
