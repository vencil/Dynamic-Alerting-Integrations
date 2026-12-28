#!/usr/bin/env python3
"""analyze_rule_pack_gaps.py — Rule Pack gap analysis for custom rules.

For each ``custom_<metric>`` threshold key in tenant configs (what the
pre-#4481 migrate engine wrote), report which platform alerts read
``<metric>`` and the threshold keys they compare against — derived from the
rule packs themselves (``_threshold_alerts.alerts_reading_metric``), with
each key's unit and platform default from the threshold registry. There is
no hand-written metric dictionary (#4519): the rule packs answer the same
question and cannot drift from themselves. A metric no alert reads is still
placed in its pack when its prefix is one of the pack's ``metric_prefixes``.

The report states facts, not a verdict: the tenant's value is in the raw
metric's unit, and the platform key may measure the same thing another way
(a count vs a percentage), so moving to it is a person's decision.

Usage:
  # Analyze a single tenant config
  python3 analyze_rule_pack_gaps.py --tenant-config conf.d/db-a.yaml

  # Analyze all tenant configs in a directory
  python3 analyze_rule_pack_gaps.py --config-dir conf.d/

  # JSON output
  python3 analyze_rule_pack_gaps.py --config-dir conf.d/ --json

需求:
  - Tenant config YAML files: a local conf.d/ (or one --tenant-config file);
    this tool does not read the cluster
  - the rule packs (bundled in da-tools container) and da-read: unreadable
    rule packs are rc 2, never "no platform alert reads it"
  - da-guard ($DA_GUARD_BINARY or PATH): --config-dir reads `served-values`,
    --tenant-config reads the file with `parse-tree` (#2906)
"""
import os
import sys

import yaml

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_io import safe_label  # noqa: E402  (#1538 output-layer escaping)
from _lib_io import YamlFileError  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
import _lib_input  # noqa: E402  (#3445: declared inputs are read by the lib)
import _threshold_alerts  # noqa: E402  (#4519: which platform alerts read a metric)
import _registry_lib  # noqa: E402  (#4270: a metric's pack, from the registry's metric_prefixes)
import _rule_packs_generated  # noqa: E402  (#4519: a key's unit and default, from the registry)
import _lib_parse_cache  # noqa: E402  (#2906: the single file through parse-tree)
from _lib_parse_tree import FileUnreadable, Timestamp  # noqa: E402
from _lib_io import exit_on_yaml_file_error  # noqa: E402
from _lib_io import write_operator_output_or_die  # noqa: E402  (#3107 ③b)
from _lib_validation import operator_file_type  # noqa: E402  (#3107 ③b)
from _lib_tenant_values import (  # noqa: E402  (#2115)
    KeySchedule,
    ServedValuesError,
    exit_on_served_values_error,
    load_served_schedules,
    print_load_warnings,
    ungathered_refusal,
)
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, Report, json_file_text  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import i18n_text  # noqa: E402


#: The kind of a top level da-guard reports as not a mapping (its message:
#: "the top level is a sequence" / "a scalar (!!int)"), as `_lib_input`
#: words it.
_PARSE_TREE_KIND = (("sequence", list), ("(!!int)", int), ("(!!float)", float),
                    ("(!!bool)", bool), ("(!!str)", str))


#: --tenant-config as a declared input reads it (#3797): the file's text,
#: read once by `_lib_input.document`, then parse-tree's reading of it.
TENANT_CONFIG_DOCUMENT = _lib_input.Document("text", str)


def _read_tenant_file(path, text):
    """*text*, the content of *path* (--tenant-config, read once by
    `_lib_input.document`), as `da-guard parse-tree` reads a file alone
    (#2906) — an empty or null document reads as ``{}``. A top
    level that is not a mapping is refused (#3445: it was read as a tenant
    with no keys, rc 0) — `_lib_input.refuse_top`, the wording every input
    file's wrong top level has, a CallerError (rc 2). Any other file
    parse-tree cannot read raises YamlFileError (``cause`` is the
    `FileUnreadable`), so it exits 2 named, as bad syntax always did."""
    try:
        return _lib_parse_cache.read_text_alone(text, _lib_parse_cache.VALUES,
                                                label=str(path))
    except FileUnreadable as exc:
        if exc.kind == "top_level_not_mapping":
            got = next((kind for word, kind in _PARSE_TREE_KIND if word in exc.message),
                       "scalar")
            raise _lib_input.refuse_top(f"--tenant-config {safe_label(path)}", got, dict,
                                        lang="en") from exc
        raise YamlFileError(str(path), exc) from exc


def _jsonable(value):
    """*value* with every `!!timestamp` (`Timestamp`) as its source text: the
    report is JSON, and a date is written back as it was written."""
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, Timestamp):
        return value.text
    return value


def load_tenant_configs(config_dir=None, tenant_config=None, tenant_text=None, at=None):
    """Load tenant configs from directory or single file.

    - Directory branch (#2115, #4027): the threshold keys the exporter's
      /metrics serves per tenant over the whole UTC day, each a
      `KeySchedule` (``da-guard served-values --schedules-only``), never the
      value of the one instant the tool runs at — the same tree answers the
      same at any hour. *at* (RFC3339; None = now) is the instant an
      ``expires:`` is judged at, the one input that depends on it (ADR-205).
      Which keys count is da-guard's answer, taken as given: a key served
      in some part of the day, or time-boxed by an ``expires:`` (served
      once it expires, perhaps — the answer holds until then). A value inherited from ``defaults:``, a
      platform ``tenants:`` block or a subtree counts, and a nested tenant
      is seen; a key switched off (``disable``) all day or with no row on
      /metrics (e.g. no default for it) does not. A part of the day /metrics
      cannot be gathered in raises `ServedValuesError` naming it
      (`ungathered_refusal`): what a key is there is not known. A file the load serves no tenant from (no ``tenants:`` mapping)
      is named on stderr, not read as a tenant; whatever da-guard prints on
      stderr is passed on line by line, each behind ``DA_GUARD_PREFIX``.
      da-guard missing or failing, or a file the load cannot decode, raises
      (the CLI exits 2).
    - Single-file branch (*tenant_config* the path, *tenant_text* its
      content as `_lib_input.document` read it once, #3797): the file as written — nothing inherited, since one
      file is not a tree /metrics serves (owner, #2115) — read the way the
      exporter reads YAML (#2906): ``da-guard parse-tree`` in file mode
      (`_lib_parse_cache.read_text_alone`, VALUES), so an unquoted ``yes``
      is the string "yes", a tenant id is its source text (``010`` →
      "010") and a date is a `_lib_parse_tree.Timestamp`. It unwraps the
      ``tenants:`` wrapper, and derives the flat-format tenant name via
      ``splitext`` (so ``x.yml`` → ``x``); a top level that is not a
      mapping (a list, a scalar) is a CallerError naming the flag and the
      file (#3445: it was that name with no keys, rc 0). A file
      parse-tree cannot read (bad syntax, a key written twice — ``123`` and
      ``"123"`` are one key —, more than one document, not UTF-8) raises
      YamlFileError naming it; no usable da-guard raises
      `_lib_parse_tree.ParseTreeError` (the CLI exits 2 either way).

    Returns dict: {tenant_name: {metric_key: value, ...}}, a value a
    `KeySchedule` in the directory branch and the value as written in the
    single-file branch.
    """
    configs = {}

    if tenant_config:
        if tenant_text is None:
            raise TypeError("tenant_config needs tenant_text: the file is read once, by "
                            "its declaration (#3797)")
        data = _read_tenant_file(tenant_config, tenant_text)
        if isinstance(data, dict) and isinstance(data.get("tenants"), dict):
            # Multi-tenant wrapper format: one entry per mapping under `tenants:`
            for t_name, t_data in data["tenants"].items():
                if isinstance(t_data, dict):
                    configs[t_name] = t_data
        else:
            name = os.path.splitext(os.path.basename(tenant_config))[0]
            configs[name] = data
    elif config_dir:
        tree = load_served_schedules(config_dir, at=at)
        print_load_warnings(tree)
        refusal = ungathered_refusal(tree.ungathered)
        if refusal is not None:
            raise ServedValuesError(f"da-guard served-values: {refusal}", None, "")
        configs = {t: dict(days) for t, days in tree.tenants.items()}

    return configs


def extract_custom_metrics(configs):
    """Extract metrics with custom_ prefix from tenant configs.

    Returns list of dicts: [{tenant, metric_key, value, original_metric,
    tier}, ...]. The raw metric is the key without ``custom_``, without a
    dimension selector (``{queue="tasks"}``) and without the critical tier's
    ``_critical`` suffix (#4519): ``custom_X_critical`` is the critical
    threshold of metric X, not a metric of its own.
    """
    custom_metrics = []
    for tenant, data in configs.items():
        for key, value in data.items():
            if key.startswith("_"):
                continue  # Skip reserved keys
            if key.startswith("custom_"):
                original = key.removeprefix("custom_").split("{", 1)[0]
                critical = original.endswith(_registry_lib.CRITICAL_SUFFIX)
                if critical:
                    original = original.removesuffix(_registry_lib.CRITICAL_SUFFIX)
                custom_metrics.append({
                    "tenant": tenant,
                    "metric_key": key,
                    "value": value,
                    "original_metric": original,
                    "tier": "critical" if critical else "warning",
                })
    return custom_metrics


class RulePacksUnknown(RuntimeError):
    """The rule packs could not be read: which platform alerts read a metric
    is unknown — rc 2, never "no platform alert reads it"."""


def key_facts(key):
    """{key, unit, default} of threshold key *key* from the registry: its
    unit, and its platform default (None when the key ships off — no
    alert compares against it until the tenant sets it)."""
    spec = next((pack["thresholds"][key]
                 for pack in _rule_packs_generated.THRESHOLD_PACKS.values()
                 if key in (pack.get("thresholds") or {})), None)
    default = (spec.get("value") if spec is not None
               and key in _rule_packs_generated.BUILTIN_DEFAULT_KEYS else None)
    return {"key": key, "unit": spec.get("unit") if spec else None, "default": default}


def metric_pack(metric_name):
    """The pack whose registry ``metric_prefixes`` claim *metric_name*, or
    None. Case is ignored, so an older exporter's lowercase ``clickhouse_*``
    still lands in the ClickHouse pack."""
    return _registry_lib.pack_of_metric(metric_name, ignore_case=True)


#: How a custom_ metric relates to the rule packs.
COVERAGE_READ = "read"        # a platform alert reads the metric
COVERAGE_PACK = "pack-only"   # under a pack's metric_prefixes; no alert reads it
COVERAGE_NONE = "none"        # no pack claims the metric


def analyze_gaps(custom_metrics, readers=None):
    """Each custom metric against the rule packs. *readers* (metric name →
    {platform alert: threshold keys} or None = unknown; default
    ``_threshold_alerts.alerts_reading_metric``) is injected by tests.
    Raises `RulePacksUnknown` when it answers None.

    Returns list of results, one per custom metric.
    """
    readers = readers or _threshold_alerts.alerts_reading_metric
    results = []
    for cm in custom_metrics:
        original = cm["original_metric"]
        by = readers(original)
        if by is None:
            raise RulePacksUnknown(original)
        alerts = [{"alert": alert, "keys": [key_facts(k) for k in keys]}
                  for alert, keys in sorted(by.items())]
        pack = metric_pack(original)
        coverage = COVERAGE_READ if alerts else COVERAGE_PACK if pack else COVERAGE_NONE
        results.append({
            "tenant": cm["tenant"],
            "custom_metric": cm["metric_key"],
            "original_metric": original,
            "tier": cm.get("tier", "warning"),
            **_value_fields(cm["value"]),
            "pack": pack,
            "coverage": coverage,
            "platform_alerts": alerts,
        })
    return results


def _value_fields(value):
    """The value fields of a result (#4027), named by where the value comes
    from: `served`, the key's whole day as /metrics serves it
    (`KeySchedule.as_json`), from --config-dir — with `expires` and
    `expired` (da-guard's verdict at --at) beside it when an ``expires:``
    time-boxes it; `written`, the value as the file writes it, from
    --tenant-config."""
    if isinstance(value, KeySchedule):
        out = {"served": value.as_json()}
        if value.expires is not None:
            out["expires"] = value.expires
            out["expired"] = value.expired
        return out
    return {"written": _jsonable(value)}


def _segment_text(seg):
    """One segment of the day in the text report: its value as served (a
    whole number without a fraction, `:critical` when it is that tier), or
    why it has no row (da-guard's `reason`: `disabled`, `value_unparsed`,
    …; `no row` when it gives none)."""
    if seg.get("value") is None:
        return seg.get("reason") or "no row"
    value = seg["value"]
    text = str(int(value)) if float(value).is_integer() else repr(value)
    return text + ("" if seg.get("severity") == "warning" else f":{seg.get('severity')}")


def _day_note(item):
    """The text report's note (#4027): a served value that is not one value
    all day, segment by segment; an ``expires:`` not yet past, the answer
    holding until then (one past is history: its fallback holds on).
    "" otherwise."""
    notes = []
    if len(item.get("served", ())) > 1:
        notes.append("scheduled: " + ", ".join(
            f"{seg['from']}-{seg['to']} {safe_label(_segment_text(seg))}"
            for seg in item["served"]))
    if item.get("expires") and item.get("expired") is False:
        notes.append(f"until {safe_label(item['expires'])}")
    return f" [{'; '.join(notes)}]" if notes else ""


def _key_text(facts):
    """One threshold key in the text report: its unit and platform default."""
    unit = facts["unit"] or "no unit"
    default = (f"platform default {facts['default']}" if facts["default"] is not None
               else "no platform default: off until the tenant sets it")
    return f"{safe_label(facts['key'])} ({safe_label(unit)}; {safe_label(default)})"


def print_report(results):
    """Print human-readable gap analysis report."""
    if not results:
        print("No custom_ metrics found in tenant configs.")
        return

    count = {c: sum(1 for r in results if r["coverage"] == c)
             for c in (COVERAGE_READ, COVERAGE_PACK, COVERAGE_NONE)}
    print()
    print("=" * 60)
    print("  Rule Pack Gap Analysis")
    print("=" * 60)
    print()
    print(f"  Total custom_ metrics: {len(results)}")
    print(f"    Read by a platform alert:          {count[COVERAGE_READ]}")
    print(f"    In a pack, no platform alert reads: {count[COVERAGE_PACK]}")
    print(f"    In no pack:                         {count[COVERAGE_NONE]}")
    print()
    for r in results:
        print(f"  {safe_label(r['tenant'])}: {safe_label(r['custom_metric'])}{_day_note(r)}")
        if r["coverage"] == COVERAGE_READ:
            for a in r["platform_alerts"]:
                keys = "; ".join(_key_text(k) for k in a["keys"]) or "compares no threshold key"
                print(f"    read by {safe_label(a['alert'])} — {keys}")
        elif r["coverage"] == COVERAGE_PACK:
            print(f"    under pack '{safe_label(r['pack'])}' (its metric_prefixes); "
                  "no platform alert reads it")
        else:
            print("    no pack claims this metric — keep it as a custom rule")
    print()
    if count[COVERAGE_READ]:
        print("  The custom_ value is in the raw metric's unit; a platform key may measure")
        print("  the same thing another way (a count vs a percentage). Compare before moving.")
    print()


@exit_on_yaml_file_error  # #1654: unreadable tenant file → rc 2, named
@exit_on_served_values_error  # #2115: da-guard missing or failing → rc 2, named
@_lib_parse_cache.exit_on_parse_tree_error  # #2906 / #3751: no usable parse-tree → rc 2
def main():
    """CLI entry point: Rule Pack gap analysis for custom rules."""
    parser = ToolArgumentParser(
        description=i18n_text(
            "逐一列出租戶的 custom_ 指標，以及哪些平台告警讀它",
            "List each custom_ metric of the tenants and the platform alerts "
            "that read it"),
    )
    # #3751: an empty conf.d is refused naming the flag (it was da-guard's
    # "no .yaml files found in <path>", rc 2, the flag unnamed).
    _lib_input.add_input(
        parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
        empty=_lib_input.EMPTY_REFUSED,
        metavar="DIR", help=i18n_text(
            "conf.d 根目錄。與 --tenant-config 擇一",
            "The conf.d root. Either this or --tenant-config"),
    )
    _lib_input.add_input(
        parser, "--tenant-config", decode=TENANT_CONFIG_DOCUMENT,
        metavar="FILE", help=i18n_text(
            "單一租戶檔。只讀這個檔寫的值，不套用繼承",
            "One tenant file. Reads only what the file says, without "
            "inheritance"),
    )
    parser.add_argument(
        "--output", "-o",
        # #3107 ③b: the report (or --json) owns stdout, so `-` is refused.
        type=operator_file_type(stdout="this tool prints its report there "
                                       "(--json prints this JSON document)"),
        metavar="FILE", help=i18n_text(
            "另外把 JSON 報告寫到這個檔",
            "Also write the JSON report to this file"),
    )
    add_json_arg(parser, i18n_text(
        "stdout 只印 JSON",
        "Print only JSON on stdout"))
    parser.add_argument(
        "--at", default=None, metavar="RFC3339",
        help=i18n_text(
            "以這個時間判斷 expires 過期了沒，RFC 3339 格式。只"
            "用在 --config-dir（預設：現在）",
            "Judge whether an expires has passed at this time, RFC 3339. Only "
            "with --config-dir (default: now)"),
    )
    args = parser.parse_args()
    # One reader of --config-dir for the run: the one `declared_trees` judged.
    with _lib_parse_cache.session():
        return _main(args)


def _main(args):
    if args.config_dir is None and args.tenant_config is None:   # '' is given (#1616)
        print("ERROR: Specify --config-dir or --tenant-config", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    # A path that does not exist used to read as "no custom_ metrics found"
    # at rc=0 — indistinguishable from a real, clean scan (issue 1513).
    # #3276: judged by the shared caller-path check — under a parent the
    # caller cannot enter it is named as such, not "no such directory".
    # #3797: --tenant-config judged and read once (`_lib_input.document`:
    # the path, strict UTF-8) — a CallerError naming the flag; its text is
    # what the single-file branch reads, never the file again.
    tenant_text = _lib_input.document(args, "tenant_config", lang="en")
    # #3751: --config-dir judged once — the path, a root da-guard cannot
    # list, a tree with no config file — each refusal naming the flag.
    config_dir = None
    if args.config_dir is not None:
        [config_dir] = _lib_parse_cache.declared_trees(args, "config_dir", lang="en")
    # Load data
    # #4027: --at judges an `expires:` of what /metrics serves; a single file
    # is read as written, so it has nothing to judge — and with both inputs
    # the single file is the one read. '' is given, refused (#1616), not
    # passed on as "now".
    if args.at is not None and (args.at == "" or config_dir is None
                                or args.tenant_config is not None):
        print("ERROR: --at applies to --config-dir only and takes an RFC3339 instant "
              "(e.g. 2026-10-10T03:00:00Z)", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    configs = load_tenant_configs(
        config_dir=config_dir,
        tenant_config=args.tenant_config,
        tenant_text=tenant_text,
        at=args.at,
    )
    custom_metrics = extract_custom_metrics(configs)

    # Analyze
    try:
        results = analyze_gaps(custom_metrics)
    except RulePacksUnknown as exc:
        # #4519: the reason is already on stderr (one line from _threshold_alerts).
        print(f"ERROR: the rule packs could not be read, so which platform alerts read "
              f"{safe_label(str(exc))} is unknown", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Output
    if not args.json:
        print_report(results)

    if args.output:
        # #1641: an unwritable -o is rc=2 + one line, not a traceback at rc=1.
        # Under --json it is written before the document goes out (#3216):
        # an unwritable -o is then rc 2 with stdout empty, not a document
        # beside rc 2.
        # #3107 ③b: the operator entry (0600, kernel open) and the one
        # encoder — byte for byte what --json prints. A document JSON cannot
        # carry (a conf.d .nan): under --json no file, run() names it.
        text = json_file_text(results, flag="-o/--output", under_json=args.json)
        if text is not None:
            write_operator_output_or_die(args.output, text, flag="-o/--output")
        if not args.json:
            print(f"  JSON report: {args.output}")
    if args.json:
        return Report(results)  # #3216: run() encodes it
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
