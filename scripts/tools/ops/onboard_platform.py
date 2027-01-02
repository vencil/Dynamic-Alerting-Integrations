#!/usr/bin/env python3
"""
onboard_platform.py — Reverse-analyze existing configs for Dynamic Alerting onboarding.

Three-phase analysis for enterprises migrating to the Dynamic Alerting platform:

  Phase 1: Alertmanager config → per-tenant _routing YAML
  Phase 2: Prometheus rule files → migration plan CSV + _defaults.yaml + tenant overlays
  Phase 3: Prometheus scrape config → relabel_configs suggestions

The conf.d files among the outputs (Phase 1's `<tenant>.yaml`, Phase 2's
suggested `_defaults.yaml`) are a draft conf.d at `-o/.onboard/conf.d/` (#4014: a
dot-directory no conf.d reader reads, so `-o` inside a served conf.d serves
none of it), written by Go (ADR-203 §2, #3206): their data (typed values,
comments) goes to ONE `da-guard write` batch before any other output is
written — Go writes the text, judges the draft once and writes all of them or
none (a file already there is replaced whole, as a rerun into the same -o
always overwrote; a draft holding a tenant this run does not write is refused).
Phase 3's YAML goes to `-o/.onboard/`; the CSVs and `onboard-hints.json` stay
where they were. A refusal, or no usable da-guard ($DA_GUARD_BINARY / PATH), is
exit 2 and nothing written.

Usage:
  # Phase 1 only — Alertmanager reverse analysis
  python3 onboard_platform.py --alertmanager-config alertmanager.yml -o output/

  # Phase 2 only — Rule file analysis
  python3 onboard_platform.py --rule-files rules/ -o output/

  # Phase 3 only — Scrape config analysis
  python3 onboard_platform.py --scrape-config prometheus.yml -o output/

  # All three phases
  python3 onboard_platform.py --alertmanager-config am.yml --rule-files rules/ \\
      --scrape-config prom.yml -o output/

  # Custom tenant label (for enterprises using non-standard label names)
  python3 onboard_platform.py --alertmanager-config am.yml --tenant-label instance -o output/
"""
import argparse
import csv
import io
import itertools
from collections import Counter, defaultdict
import math
import os
import re
import sys
import textwrap
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# Import shared utilities
# ---------------------------------------------------------------------------
_THIS_DIR = Path(__file__).resolve().parent

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
sys.path.insert(0, str(_THIS_DIR))  # Docker flat layout
sys.path.insert(0, str(_THIS_DIR.parent))  # Repo subdir layout

from _lib_constants import RECEIVER_TYPES  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import (  # noqa: E402
    YamlFileError,
    exit_on_yaml_file_error,
    safe_label,
    write_onboard_hints,
    OutputWriteError,
    ensure_dir_or_die,
    write_operator_output_or_die,
    write_repo_artifact,
)
from _lib_validation import threshold_number_text, validate_and_clamp, output_dir_type  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, CallerError, Report, die_caller_error)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_consumer_read  # noqa: E402  (ADR-203 §12: the Alertmanager config as its consumers read it)
from _lib_label import printable_lines  # noqa: E402  (#4774: a child's lines as shown)
from _lib_validation import is_valid_tenant_id, tenant_id_rule  # noqa: E402  (ADR-202)
import _lib_confedit  # noqa: E402  (ADR-203 §2: Go writes conf.d, #3206)
import _lib_write_check  # noqa: E402  (the draft conf.d's name and layout check, #4014)
import _lib_input  # noqa: E402  (#3463: the one wording of "selected nothing")
import _lib_metric_sources  # noqa: E402  (#4434: `tenant` among the external labels)
import _rule_checkup  # noqa: E402  (ADR-112: can the copies be one shared rule)
import _rule_share  # noqa: E402  (ADR-112: make them one, --share-rules)
import _lib_parse_cache  # noqa: E402  (--config-dir)
import _lib_tenant_values  # noqa: E402  (--config-dir)
# #4097: the one reading of a Prometheus' cluster identity (federation_check's
# and byo_check's) — judged here on the document Phase 3 already parsed.
from _lib_cluster_identity import (  # noqa: E402
    CLUSTER_IDENTITY_LABEL, CLUSTER_IDENTITY_UNSET, cluster_identity, config_external_labels)

# #1641: every path this tool writes descends from -o/--output-dir, so every
# writer names that flag; an unusable path is rc=2 + one line, not a
# traceback at rc=1 (which reads as "your config file is invalid").
_OUTPUT_FLAG = "-o/--output-dir"
# The `<base>_critical` suffix, from the module that owns it for every other
# `_defaults.yaml` producer (#1218). Re-spelling the literal here is how this
# file came to route the critical tier into the wrong section in the first place.
from _registry_lib import CRITICAL_SUFFIX, pack_of_metric  # noqa: E402
import _threshold_alerts  # noqa: E402  (#4519: which platform alerts read a metric)

# Conditionally import migrate_rule AST functions
try:
    from migrate_rule import (  # noqa: E402
        parse_expr,
        guess_aggregation,
    )
    HAS_MIGRATE = True
except ImportError:
    HAS_MIGRATE = False


# ============================================================
# Constants
# ============================================================
DEFAULT_TENANT_LABEL = "tenant"

# Build reverse map: am_key → (receiver_type, spec)
_AM_KEY_TO_TYPE = {}
for _rtype, _spec in RECEIVER_TYPES.items():
    ak = _spec["am_key"]
    if ak not in _AM_KEY_TO_TYPE:
        _AM_KEY_TO_TYPE[ak] = []
    _AM_KEY_TO_TYPE[ak].append((_rtype, _spec))


# ============================================================
# Phase 1: Alertmanager Config Reverse Analysis
# ============================================================

class ConsumerConfigError(Exception):
    """A config file cannot be read the way its consumer reads it.
    ``detail_lines`` is the reader's own reason (its stderr), and ``str()`` is
    one line that carries it. ``refused_by_reader`` is true when a reader
    looked at the file and refused it, false when there was no reader to ask
    (no binary) or the file could not be opened."""

    def __init__(self, message, detail_lines=None, refused_by_reader=False):
        self.detail_lines = list(detail_lines or [])
        self.refused_by_reader = refused_by_reader
        if self.detail_lines:
            message = f"{message}: " + " | ".join(self.detail_lines)
        super().__init__(message)


class AlertmanagerConfigError(ConsumerConfigError):
    """The Alertmanager config (Phase 1) cannot be read."""


class PrometheusConfigError(ConsumerConfigError):
    """The Prometheus config (Phase 3) cannot be read."""


#: The ConfigMap key Alertmanager's config is mounted from.
_AM_CONFIGMAP_KEY = "alertmanager.yml"
#: The ConfigMap key Prometheus' config is mounted from.
_PROM_CONFIGMAP_KEY = "prometheus.yml"


def _configmap_inner(documents, path, key=_AM_CONFIGMAP_KEY, error=AlertmanagerConfigError,
                     mounter="Alertmanager"):
    """The *key* string of the ConfigMap among *documents* (Kubernetes'
    reading of the file), or None when no document is a ConfigMap — then the
    file is the config itself."""
    holders = []
    configmaps = 0
    for doc in documents:   # a Kubernetes object: the manifest reading's guarantee (#3426)
        data = doc.get("data")
        if doc.get("kind") == "ConfigMap":
            configmaps += 1
        if isinstance(data, dict) and key in data:
            holders.append(data[key])
    if len(holders) > 1:
        raise error(
            f"{path}: {len(holders)} documents hold `data.{key}`; "
            f"pass the one {mounter} mounts", refused_by_reader=True)
    if holders:
        inner = holders[0]
        if not isinstance(inner, str):
            # kubectl refuses a ConfigMap whose data value is not a string.
            raise error(
                f"{path}: `data.{key}` is not a string in "
                "Kubernetes' reading of the file (kubectl refuses such a ConfigMap); "
                f"write it as a block string (`{key}: |`)", refused_by_reader=True)
        return inner
    if configmaps:
        raise error(f"{path}: the ConfigMap has no `data.{key}` key", refused_by_reader=True)
    return None


#: --alertmanager-config / --scrape-config as declared inputs read them
#: (#3797): the file's text, read once by `_lib_input.document`; both
#: readers below (da-crdecode, then the consumer's loader) get that text.
CONFIG_DOCUMENT = _lib_input.Document("text", str)


def _config_text(path, raw, crdecode_binary, key, error, mounter):
    """The config text of *raw*, the content of the file *path*: the
    ConfigMap's *key* string when Kubernetes' reading of it (``da-crdecode``,
    on the text — the file is not read again, #3797) is a ConfigMap, else the
    whole of it. *raw* None: read *path* here (a library caller's; the CLI
    hands the declared document's text). Returns ``(text, inner,
    k8s_refusal)``: *inner* is True when the text came out of a ConfigMap,
    *k8s_refusal* the ConsumerReadError Kubernetes' reading refused a plain
    file with."""
    if raw is None:
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError as e:
            raise error(f"cannot read {path}: {e}") from e
    elif isinstance(raw, str):
        raw = raw.encode("utf-8")
    try:
        documents = _lib_consumer_read.kubernetes_text_documents(raw, binary=crdecode_binary)
    except _lib_consumer_read.ConsumerReadError as e:
        if not isinstance(e, _lib_consumer_read.InputRefused):
            # The binary is missing or broken — not an answer about the file.
            raise error(str(e)) from e
        # Kubernetes' reading refuses the file. A ConfigMap it refuses is
        # refused by kubectl too; a plain config file is not Kubernetes' to
        # read, and the consumer's loader gives the verdict. A ConfigMap never
        # passes that loader (apiVersion / kind / data are not its fields),
        # so nothing is taken that should not be.
        return raw, False, e
    inner = _configmap_inner(documents, path, key, error, mounter)
    return (raw, False, None) if inner is None else (inner, True, None)


def parse_alertmanager_config(path, tenant_label=DEFAULT_TENANT_LABEL,
                              crdecode_binary=None, da_read_binary=None, *, text=None):
    """The Alertmanager config at *path* as Alertmanager loads it.

    ADR-203 §12 (#3206): the file is first read the way Kubernetes reads a
    manifest (``da-crdecode``) to tell whether it is a ConfigMap; if it is,
    its ``data["alertmanager.yml"]`` string is the config, otherwise the whole
    file is. The config goes to ``da-read alertmanager`` — Alertmanager's own
    loader — which returns only the keys the text writes, each value as
    Alertmanager reads it: ``match: {tenant: 010}`` is tenant "010" (the field
    is a string to Alertmanager), a duration is Alertmanager's spelling of it,
    a secret is its value. A config Alertmanager refuses (no ``route``, an
    undefined receiver, an unknown key) is refused here.

    *tenant_label* is not used to read the file (every matcher value is
    Alertmanager's reading, whatever the label); it is kept for callers.

    *text*: the file's content as the CLI read it once (#3797); None reads
    *path* here.

    Raises :class:`AlertmanagerConfigError` when the config cannot be read —
    never returns "nothing" for it.
    """
    del tenant_label  # the reading does not depend on it
    path = str(path)
    text, inner, k8s_refusal = _config_text(path, text, crdecode_binary, _AM_CONFIGMAP_KEY,
                                            AlertmanagerConfigError, "Alertmanager")
    try:
        return _lib_consumer_read.alertmanager_config(text, binary=da_read_binary)
    except _lib_consumer_read.ConsumerReadError as e:
        where = f"{path} (data.{_AM_CONFIGMAP_KEY})" if inner else path
        detail = printable_lines(e.stderr_lines)
        if k8s_refusal is not None:
            detail += [f"(read as a Kubernetes manifest it was refused too: {k8s_refusal})",
                       *printable_lines(k8s_refusal.stderr_lines)]
        raise AlertmanagerConfigError(
            f"Alertmanager's config loader cannot read {where}: {e}", detail,
            refused_by_reader=isinstance(e, _lib_consumer_read.InputRefused)) from e


def _excluded_tenants(target_matchers, tenant_label):
    """The tenants a ``<label>!~"a|b"`` target matcher excludes — the
    generator's severity dedup exclusion list (#3899) — as a set; an empty
    set when there is no such matcher; None when its value is not an
    alternation of literal names (then nothing is inferred from it)."""
    out = set()
    for m in target_matchers or []:
        if not isinstance(m, str):
            continue
        hit = re.match(r'^\s*(\w+)\s*!~\s*"((?:[^"\\]|\\.)*)"\s*$', m)
        if not hit or hit.group(1) != tenant_label:
            continue
        names = _literal_alternatives(re.sub(r'\\(.)', r'\1', hit.group(2)))  # matcher quoting
        if names is None:
            return None
        out |= names
    return out


def _literal_alternatives(pattern):
    """The names a regex matches when it is an alternation of literal,
    non-empty names (``a|b``), as a set; None for any other regex."""
    out = set()
    for alt in pattern.split("|"):
        literal = re.sub(r"\\(.)", r"\1", alt)       # regex escaping
        if not literal or re.escape(literal).replace("\\-", "-") != alt:
            return None
        out.add(literal)
    return out


def _extract_tenant_from_matchers(matchers, tenant_label):
    """Extract tenant name from a list of matcher strings.

    Supports both forms:
      - tenant="value"
      - tenant=~"value"  (treated as exact if no regex chars)

    Returns tenant name string or None.
    """
    if not matchers or not isinstance(matchers, list):
        return None

    for m in matchers:
        if not isinstance(m, str):
            continue
        # Pattern: label="value" or label=~"value" or label!="value"
        match = re.match(
            r'^(\w+)\s*(!?=~?)\s*["\']([^"\']*)["\']$', m.strip())
        if not match:
            continue
        label, op, value = match.groups()
        if label == tenant_label and op in ("=", "=~"):
            # For regex matcher, only accept if it looks like exact match
            if op == "=~" and re.search(r'[.*+?|\\()\[\]{}^$]', value):
                continue  # Skip true regex patterns
            return value
    return None


def flatten_route_tree(route, parent_matchers=None, tenant_label=DEFAULT_TENANT_LABEL):
    """Recursively flatten a nested Alertmanager route tree.

    Returns list of dicts:
      [{tenant, receiver, group_by, group_wait, group_interval,
        repeat_interval, matchers, continue_flag}]
    """
    if parent_matchers is None:
        parent_matchers = []

    results = []

    if not isinstance(route, dict):
        return results

    # Current route matchers (merge with parent)
    matchers = list(parent_matchers)
    if "matchers" in route and isinstance(route["matchers"], list):
        matchers.extend(route["matchers"])
    # Legacy match/match_re format
    if "match" in route and isinstance(route["match"], dict):
        for k, v in route["match"].items():
            matchers.append(f'{k}="{v}"')
    if "match_re" in route and isinstance(route["match_re"], dict):
        for k, v in route["match_re"].items():
            matchers.append(f'{k}=~"{v}"')

    tenant = _extract_tenant_from_matchers(matchers, tenant_label)
    continue_flag = route.get("continue", False)

    entry = {
        "tenant": tenant,
        "receiver": route.get("receiver"),
        "group_by": route.get("group_by"),
        "group_wait": route.get("group_wait"),
        "group_interval": route.get("group_interval"),
        "repeat_interval": route.get("repeat_interval"),
        "matchers": matchers,
        "continue_flag": continue_flag,
    }

    # Only add if this route has a receiver (leaf or meaningful node)
    if entry["receiver"]:
        results.append(entry)

    # Recurse into child routes
    for child in route.get("routes", []):
        results.extend(flatten_route_tree(child, matchers, tenant_label))

    return results


def reverse_map_receiver(am_receivers, receiver_name):
    """Map an Alertmanager receiver back to a structured receiver object.

    Args:
        am_receivers: list of receiver dicts from Alertmanager config.
        receiver_name: name to look up.

    Returns:
        dict with {type, ...fields} or None if not found.
    """
    if not am_receivers or not receiver_name:
        return None

    receiver = None
    for r in am_receivers:
        if r.get("name") == receiver_name:
            receiver = r
            break

    if not receiver:
        return None

    # Try each AM config key to identify receiver type
    for am_key, type_list in _AM_KEY_TO_TYPE.items():
        configs = receiver.get(am_key)
        if not configs or not isinstance(configs, list) or len(configs) == 0:
            continue

        cfg = configs[0]  # Take first config entry
        rtype, spec = type_list[0]

        # Disambiguate: rocketchat vs webhook (both use webhook_configs)
        # Heuristic: if receiver name contains "rocket" or has channel metadata
        if am_key == "webhook_configs" and len(type_list) > 1:
            for t, s in type_list:
                if t == "rocketchat" and ("rocket" in receiver_name.lower()
                                          or "channel" in cfg):
                    rtype, spec = t, s
                    break

        result = {"type": rtype}
        # Copy all fields from config
        for field in spec["required"] + spec.get("optional", []):
            if field in cfg:
                result[field] = cfg[field]
        # Also copy metadata fields if present
        for field in spec.get("metadata", []):
            if field in cfg:
                result[field] = cfg[field]

        return result

    return None


def _check_timing_guardrails(timing_value, param_name):
    """Check if a timing value is within platform guardrails.

    Thin wrapper around validate_and_clamp() for onboard analysis context.
    Returns (value_str, warning_or_None).
    """
    if not timing_value:
        return None, None

    val_str = str(timing_value)
    _clamped, warnings = validate_and_clamp(param_name, val_str, "onboard-analysis")
    if warnings:
        # Extract the core message (strip "  WARN: onboard-analysis: " prefix)
        msg = warnings[0]
        prefix = "  WARN: onboard-analysis: "
        if msg.startswith(prefix):
            msg = msg[len(prefix):]
        return val_str, msg
    return val_str, None


def analyze_alertmanager(am_config, tenant_label=DEFAULT_TENANT_LABEL):
    """Analyze Alertmanager config and extract per-tenant routing.

    Returns:
        (tenant_routings, summary)
        tenant_routings: {tenant_name: {_routing dict}}
        summary: dict with stats and warnings
    """
    tenant_routings = {}
    warnings = []
    skipped_routes = []

    receivers = am_config.get("receivers", [])
    root_route = am_config.get("route", {})

    # Flatten route tree
    flat_routes = flatten_route_tree(root_route, tenant_label=tenant_label)

    # A tenant can own several routes (per-alert sub-routes). Its default
    # routing is the most general one: a route without `continue: true`
    # (a continue route is a side copy such as enforced routing, never the
    # tenant's own delivery) before one with it, then fewest accumulated
    # matchers, a later route winning a tie. Tree order alone cannot decide
    # it — a child is flattened AFTER its parent, so "last wins" would pick a
    # sub-route's receiver whenever sub-routes are nested under the tenant
    # route, which is how generate_alertmanager_routes renders
    # _routing.overrides (#2252).
    def _default_rank(entry):
        return (bool(entry.get("continue_flag")), len(entry["matchers"]))

    default_idx = {}
    for idx, entry in enumerate(flat_routes):
        tenant = entry["tenant"]
        if not tenant:
            continue
        prev = default_idx.get(tenant)
        if (prev is None or _default_rank(entry)
                <= _default_rank(flat_routes[prev])):
            default_idx[tenant] = idx

    for idx, entry in enumerate(flat_routes):
        tenant = entry["tenant"]

        if tenant and default_idx[tenant] != idx:
            skipped_routes.append({
                "receiver": entry["receiver"],
                "reason": (
                    "platform/continue route (likely enforced routing)"
                    if entry.get("continue_flag") else
                    f"narrower route of {tenant_label} '{tenant}' "
                    f"(per-alert routing is not reverse-mapped)"),
            })
            continue

        if not tenant:
            # Non-tenant route (e.g., default, platform enforced)
            if entry.get("continue_flag"):
                skipped_routes.append({
                    "receiver": entry["receiver"],
                    "reason": "platform/continue route (likely enforced routing)",
                })
            else:
                skipped_routes.append({
                    "receiver": entry["receiver"],
                    "reason": f"no {tenant_label} matcher found",
                })
            continue

        # Reverse-map receiver
        receiver_obj = reverse_map_receiver(receivers, entry["receiver"])
        if not receiver_obj:
            warnings.append(
                f"{tenant}: receiver '{entry['receiver']}' not found in receivers list")
            continue

        # Build _routing section
        routing = {"receiver": receiver_obj}

        # Group by
        if entry["group_by"]:
            routing["group_by"] = entry["group_by"]

        # Timing parameters with guardrail checks
        for param in ("group_wait", "group_interval", "repeat_interval"):
            val = entry.get(param)
            if val:
                val_str, warning = _check_timing_guardrails(val, param)
                if val_str:
                    routing[param] = val_str
                if warning:
                    warnings.append(f"{tenant}: {warning}")

        tenant_routings[tenant] = routing

    # Analyze inhibit_rules for severity dedup
    dedup_info = {}
    global_dedup_excluded = None
    for rule in am_config.get("inhibit_rules", []):
        source = rule.get("source_matchers", [])
        target = rule.get("target_matchers", [])
        equal = rule.get("equal", [])

        # Check if this is a severity dedup rule
        has_severity_source = any("severity" in m and "critical" in m for m in source)
        has_severity_target = any("severity" in m and "warning" in m for m in target)
        has_metric_group = "metric_group" in equal

        if has_severity_source and has_severity_target and has_metric_group:
            tenant = _extract_tenant_from_matchers(source, tenant_label)
            if tenant:
                # The per-tenant shape (before #3899): a rule for each tenant
                # that dedups. A tenant with no such rule is left unset, as
                # before — nothing in the config says it was turned off.
                dedup_info[tenant] = "enable"
            elif tenant_label in equal:
                # #3899: the same rules for every tenant (`equal` carries the
                # tenant label, no tenant pinned) — one before #4097, two
                # since (with / without the cluster label), each read here;
                # the tenants a rule leaves out are in its target's
                # `<label>!~"a|b"` list — those set `disable`.
                excluded = _excluded_tenants(target, tenant_label)
                if excluded is not None:
                    global_dedup_excluded = excluded

    if global_dedup_excluded is not None:
        for tenant in tenant_routings:
            dedup_info.setdefault(
                tenant, "disable" if tenant in global_dedup_excluded else "enable")

    summary = {
        "total_routes": len(flat_routes),
        "tenant_routes": len(tenant_routings),
        "skipped_routes": skipped_routes,
        "dedup_tenants": dedup_info,
        "warnings": warnings,
    }

    return tenant_routings, summary


def generate_tenant_routing_yamls(tenant_routings, dedup_info=None):
    """Generate per-tenant YAML content from routing analysis.

    Returns dict: {tenant_name: yaml_content_string} — the text Go writes for
    each tenant's document (`da-guard write --dry-run` in an empty private
    directory: nothing is written; needs a usable da-guard, ADR-203 §2).
    """
    import _lib_parse_tree  # noqa: PLC0415

    docs = _tenant_routing_docs(tenant_routings, dedup_info)
    if not docs:
        return {}
    entries = [_lib_confedit.create_entry(f"{tenant}.yaml", _lib_confedit.data_value(content))
               for tenant, content in docs.items()]
    with _lib_parse_tree.scratch_root("onboard-routing-", _lib_confedit.COMMAND) as tmp:
        results = _lib_confedit.write_all(tmp, entries, dry_run=True)
    return {tenant: r["content"] for tenant, r in zip(docs, results)}


def _tenant_routing_docs(tenant_routings, dedup_info=None):
    """``{tenant: the conf.d document its Phase 1 file holds}``, in tenant
    order — the data `generate_tenant_routing_yamls` dumps, and what that
    text must read back as (ADR-203 §2)."""
    results = {}
    if dedup_info is None:
        dedup_info = {}

    for tenant in sorted(tenant_routings.keys()):
        routing = tenant_routings[tenant]
        content = {"tenants": {tenant: {"_routing": routing}}}

        # Add severity dedup info if detected
        if tenant in dedup_info:
            content["tenants"][tenant]["_severity_dedup"] = dedup_info[tenant]

        results[tenant] = content

    return results


# ============================================================
# Phase 2: Prometheus Rule File Analysis
# ============================================================

def scan_rule_files(targets, exclude=()):
    """The rule files `--rule-files` names: `_lib_consumer_read.files_to_read`
    (#3426) of the *targets* as given — a file as given, a directory's
    *.yaml / *.yml recursively — less the ones an *exclude* pattern matches
    (`--exclude`, the same meaning as in `lint` and `silencer-drift-check`).
    ⛔ No glob is expanded (#3463): a target is a path, as in those two;
    expanding a pattern is the shell's job.

    Returns list of file paths.
    """
    return _lib_consumer_read.files_to_read(targets, exclude)


def classify_rule(rule):
    """Classify a Prometheus rule as recording/alert/unknown.

    Returns: "recording" | "alert" | "unknown"
    """
    if "record" in rule:
        return "recording"
    if "alert" in rule:
        return "alert"
    return "unknown"


def _reads_only_user_state_filter(tree):
    """右邊每一個 selector 都只讀 user_state_filter：無名 selector（``{job="db"}``）
    也是別的排除條件，不算。"""
    selectors = [n for n in _lib_consumer_read.shape_nodes(tree) if n["kind"] == "selector"]
    return bool(selectors) and all(
        _lib_consumer_read.shape_metric_names(n) == ["user_state_filter"] for n in selectors)


def _alert_core(tree):
    """告警運算式語法樹裡要切門檻的那一段：剝掉外層括號與維護模式子句
    （``… unless on(…) (user_state_filter{…} == N)``，右邊只讀 user_state_filter
    的 ``unless``；右邊還讀別的指標或有無名 selector，就是另一個排除條件，保留）。在語法樹上剝，不改寫文字（#4215）：子樹的 offset 仍指向
    原式，換行、註解、label 值裡的括號都不影響。"""
    node = tree
    while True:
        if node["kind"] == "paren":
            node = node["expr"]
        elif (node["kind"] == "binary" and node["op"] == "unless"
              and _reads_only_user_state_filter(node["rhs"])):
            node = node["lhs"]
        else:
            return node


def _enrich_parsed_result(result, parsed, readers):
    """從 parse_expr 結果填充閾值候選資訊（aggregation、platform_alerts）。

    就地修改 *result* dict。
    """
    result["metric_key"] = parsed["base_key"]
    result["threshold_value"] = parsed["val"]
    result["operator"] = parsed["op"]
    result["status"] = "complex" if parsed["is_complex"] else "perfect"

    # 推測 aggregation 方式
    agg, reason = guess_aggregation(parsed["base_key"], parsed["lhs_tree"])
    result["aggregation"] = agg
    result["agg_reason"] = reason

    # #4519: which platform alerts read this metric, from the rule packs
    # themselves (no hand-written dictionary); None = the packs are unknown.
    result["platform_alerts"] = readers(parsed["base_key"])


def extract_threshold_candidates(alert_rule, readers=None, tree=None):
    """Extract threshold candidates from an alert rule expression.

    *tree* 是運算式的語法樹（省略時讀一次）；:func:`_alert_core` 取出要切門檻
    的那一段，再由 :func:`_enrich_parsed_result` 填充解析結果。*readers*
    （指標名 → {平台告警: 門檻鍵} 或 None＝未知；預設
    ``_threshold_alerts.alerts_reading_metric``）由測試注入。

    Returns dict:
      {metric_key, threshold_value, operator, severity, aggregation,
       agg_reason, platform_alerts, status}
    """
    if readers is None:
        readers = _threshold_alerts.alerts_reading_metric

    alert_name = alert_rule.get("alert", "unknown")
    labels = alert_rule.get("labels", {})
    severity = labels.get("severity", "warning")

    result = {
        "alert_name": alert_name,
        "metric_key": None,
        "threshold_value": None,
        "operator": None,
        "severity": severity,
        "aggregation": None,
        "agg_reason": None,
        "status": "unparseable",
        "metric_group": labels.get("metric_group"),
    }

    if not HAS_MIGRATE:
        return result

    expr = str(alert_rule.get("expr", ""))
    if tree is None:
        (tree,) = _lib_consumer_read.promql_shape_each([expr])
    if isinstance(tree, _lib_consumer_read.InputRefused):
        return result
    parsed = parse_expr(expr, _alert_core(tree))
    if parsed is None:
        return result

    _enrich_parsed_result(result, parsed, readers)
    return result


class _Group(dict):
    """A rule group, the rule file (or Kubernetes object) it is from, and that
    object's name ("" for a plain rule file)."""

    def __init__(self, group, source, object_name):
        super().__init__(group)
        self.source = source
        self.object_name = object_name or ""


def _read_rule_files(file_paths):
    """[(path, groups | None, error | None)] for every path, in order, each
    read the way Prometheus loads it (#3206, ADR-203 §12).

    Which rule files a file holds is `_lib_consumer_read.rule_files_in`'s
    answer (#3426): a manifest's ConfigMap data values that set out to be
    rule files and its PrometheusRules' `spec` (a `kind: List` read as its
    items), else the file itself when it is a plain rule file. A ConfigMap
    value no reading reads as a rule file (an alertmanager.yml, a markdown
    template) is not read and not reported. A file that holds no rule file
    is an error naming it ("No 'groups' found"); so is one no reader reads
    (its readers' reason, and the `--exclude` hint: which files are read is
    the caller's choice by path) and a rule file the loader refuses (the
    loader's reason). Raises `_lib_consumer_read.ConsumerReadError` when a
    binary cannot be had."""
    found = _lib_consumer_read.rule_files_in(file_paths, keep_refusals=True)
    out = []
    for fpath in file_paths:
        groups, failed = [], False
        for rf in found[os.fspath(fpath)]:
            if rf.unread:
                out.append((fpath, None, f"Failed to load: {fpath}: {rf.problem} "
                                         f"({_lib_consumer_read.EXCLUDE_HINT})"))
                failed = True
            elif rf.problem is not None:
                where = rf.path if rf.kind is not None else fpath
                out.append((fpath, None, f"Failed to load: {where}: {rf.problem}"))
                failed = True
            else:
                source = f"{fpath}#{rf.document}" if rf.kind == "PrometheusRule" else rf.path
                groups.extend(_Group(g, source, rf.object_name) if isinstance(g, dict) else g for g in rf.groups)
        if groups:
            out.append((fpath, groups, None))
        elif not failed:
            out.append((fpath, None, f"No 'groups' found in: {fpath}"))
    return out


def analyze_rule_files(file_paths, tenant_label=DEFAULT_TENANT_LABEL, readers=None,
                       sources_out=None, records_out=None):
    """Analyze Prometheus rule files and generate migration plan.

    Returns:
        (candidates, recording_rules, summary)
        candidates: list of threshold candidate dicts
        recording_rules: list of recording rule info dicts
        summary: dict with stats

    *readers*: as `extract_threshold_candidates` takes it. *sources_out*: a
    list that receives every alert with its group (`_rule_share.Source`), and
    *records_out* the same of the recording rules.
    """

    candidates = []
    recording_rules = []
    alerts = []
    sources = []  # where each of `alerts` is defined
    records = []  # (rule, where it is defined, its group) of the recording rules
    errors = []
    total_groups = 0
    total_rules = 0

    for fpath, groups, problem in _read_rule_files(file_paths):
        # #1654 blind review: this loop already isolates per file; the
        # entry-level rc-2 wrapper must not make its `errors` branch
        # unreachable for an unreadable / refused rule file.
        if problem is not None:
            errors.append(problem)
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            total_groups += 1
            group_name = group.get("name", "unnamed")

            for rule in group.get("rules", []):
                total_rules += 1
                if group.get("labels"):  # Prometheus adds them; the rule's own win
                    rule = {**rule, "labels": {**group["labels"], **(rule.get("labels") or {})}}
                rtype = classify_rule(rule)

                if rtype == "recording":
                    recording_rules.append({
                        "name": rule.get("record", ""),
                        "expr": rule.get("expr", ""),
                        "group": group_name,
                        "file": Path(fpath).name,
                    })
                    records.append((rule, getattr(group, "source", fpath), group))
                elif rtype == "alert":
                    alerts.append((rule, group_name, Path(fpath).name))
                    sources.append((getattr(group, "source", fpath), group))

    # Every alert's expression read into its parse tree in one run (#4215).
    trees = (_lib_consumer_read.promql_shape_each([str(r.get("expr", "")) for r, _g, _f in alerts])
             if HAS_MIGRATE and alerts else [None] * len(alerts))
    for (rule, group_name, fname), tree in zip(alerts, trees):
        candidate = extract_threshold_candidates(rule, readers, tree)
        candidate["group"] = group_name
        candidate["file"] = fname
        candidates.append(candidate)
    patterns = group_alert_patterns(
        [(rule, tree, c) for (rule, _g, _f), tree, c in zip(alerts, trees, candidates)],
        tenant_label)
    read = [_rule_checkup.Alert(rule, tree, *_kind_of(tree, c, tenant_label), source)
            for (rule, _g, _f), tree, c, (source, _) in zip(alerts, trees, candidates, sources)]
    checkup = _rule_checkup.checkup(read, tenant_label, _honoring(file_paths))
    if sources_out is not None:
        sources_out += [_rule_share.Source(a, group) for a, (_, group) in zip(read, sources)]
    if records_out is not None and records:
        for (rule, source, group), tree in zip(records, _lib_consumer_read.promql_shape_each(
                [str(r.get("expr", "")) for r, _, _ in records])):
            names = (None if isinstance(tree, _lib_consumer_read.InputRefused)
                     else _tenants_named(tree, tenant_label))
            records_out.append(_rule_share.Source(_rule_checkup.Alert(
                rule, tree, names if isinstance(names, frozenset) else None, "", source), group))

    summary = {
        "files_scanned": len(file_paths),
        "total_groups": total_groups,
        "total_rules": total_rules,
        "alert_rules": len(candidates),
        "recording_rules": len(recording_rules),
        "parseable": sum(1 for c in candidates if c["status"] != "unparseable"),
        "unparseable": sum(1 for c in candidates if c["status"] == "unparseable"),
        "alert_patterns": patterns,
        "checkup": checkup,
        "errors": errors,
    }

    return candidates, recording_rules, summary


def _kind_of(tree, candidate, tenant_label):
    """(tenants, pattern) of an alert as `_rule_checkup.Alert` takes them."""
    if candidate["pattern"] == NO_TENANT:
        return None, ""
    if candidate["pattern"] == NOT_COMPARED:
        return None, _rule_checkup.MANY_TENANTS
    return _tenants_named(tree, tenant_label), candidate["pattern"]


def _honoring(file_paths):
    """The scrape objects beside the rules that keep the application's labels.
    A file kubectl's reading refuses (a plain rule file) holds none."""
    docs = _lib_consumer_read.kubernetes_documents_of(file_paths, keep_refusals=True)
    return [name for found in docs.values() if isinstance(found, list)
            for name in _rule_checkup.honor_labels_in(found)]


#: Why a rule is in no pattern (its ``pattern`` cell in migration-plan.csv).
NO_TENANT, NOT_COMPARED = "no-tenant", "not-compared"
#: What a tenant matcher's value is spelled as while two rules are compared.
_ANY_TENANT = "__any_tenant__"


def _tenants_named(tree, tenant_label):
    """The tenants an alert's expression is about: a frozenset of names,
    NO_TENANT when no selector names any (no matcher on *tenant_label*, a
    negated one, ``=""``, or a regex that is not a list of names), or
    NOT_COMPARED when its selectors disagree, or when it names several tenants
    and aggregates: ``sum(x{tenant=~"a|b"}) > 5`` is about their total, which
    no per-tenant threshold expresses."""
    said = set()
    for node in _lib_consumer_read.shape_nodes(tree):
        for m in node.get("matchers") or []:
            if m["name"] != tenant_label:
                continue
            names = (({m["value"]} if m["value"] else None) if m["type"] == "="
                     else _literal_alternatives(m["value"]) if m["type"] == "=~" else None)
            said.add(frozenset(names) if names else None)
    if said <= {None}:
        return NO_TENANT
    if len(said) > 1:
        return NOT_COMPARED
    (names,) = said
    if len(names) > 1 and any(n["kind"] == "aggregate"
                              for n in _lib_consumer_read.shape_nodes(tree)):
        return NOT_COMPARED
    return names


def _without_tenant_and_threshold(expr, tree, tenant_label):
    """*expr* with every tenant matcher's value and the threshold replaced by
    fixed ones, spliced at the parser's own offsets. ``==`` / ``!=`` compare
    with a state, not a threshold: that number stays. So does every number of
    an expression that does not end in one comparison (``a > 1 or b > 2``)."""
    core = _alert_core(tree)
    edits = [(m["start"], m["end"], f'"{_ANY_TENANT}"')
             for node in _lib_consumer_read.shape_nodes(tree)
             for m in node.get("matchers") or [] if m["name"] == tenant_label]
    if (core["kind"] == "binary" and core["op"] in (">", ">=", "<", "<=")
            and core["rhs"]["kind"] == "number"):
        edits.append((core["rhs"]["start"], core["rhs"]["end"], "0"))
    src = expr.encode("utf-8")
    for start, end, text in sorted(edits, reverse=True):
        src = src[:start] + text.encode("utf-8") + src[end:]
    return src.decode("utf-8")


def group_alert_patterns(alerts, tenant_label=DEFAULT_TENANT_LABEL):
    """How many distinct alerts the per-tenant copies among *alerts* are.

    *alerts*: ``[(rule, tree, candidate)]``, the rule's labels already holding
    its group's. Two rules follow one pattern when their expression (as the
    parser prints it), severity, ``for`` and ``keep_firing_for`` are the same
    and only the tenant and the threshold differ — what makes one shared rule
    of them possible (ADR-105 draws a shape the same way). A tenant with k such
    rules needs k, so they are k patterns.

    Sets each candidate's ``pattern`` and returns the counts. Only rules that
    name tenants are compared; the others are counted apart, never dropped."""
    compared = []
    for rule, tree, candidate in alerts:
        tenants = (NOT_COMPARED if tree is None or isinstance(tree, _lib_consumer_read.InputRefused)
                   else _tenants_named(tree, tenant_label))
        candidate["pattern"] = tenants
        if isinstance(tenants, frozenset):
            compared.append((rule, tree, candidate, tenants))
    blanked = _lib_consumer_read.promql_shape_each([
        _without_tenant_and_threshold(str(rule.get("expr", "")), tree, tenant_label)
        for rule, tree, _c, _t in compared]) if compared else []

    patterns, taken = {}, set()
    for (rule, _tree, candidate, tenants), shape in zip(compared, blanked):
        if isinstance(shape, _lib_consumer_read.InputRefused):
            candidate["pattern"] = NOT_COMPARED
            continue
        labels = rule.get("labels") or {}
        # `=~"a"` and `="b"` each name one tenant. The printer quotes a label
        # name that is not a legacy one (`"tenant.id"`).
        expr = shape["canonical"]
        for name in (tenant_label, f'"{tenant_label}"'):
            expr = expr.replace(f'{name}=~"{_ANY_TENANT}"', f'{name}="{_ANY_TENANT}"')
        key = (expr, labels.get("severity"), rule.get("for") or "0s",
               rule.get("keep_firing_for") or "0s")
        nth = next(i for i in itertools.count() if all((key, t, i) not in taken for t in tenants))
        taken |= {(key, t, nth) for t in tenants}
        number, members = patterns.setdefault((key, nth), (len(patterns) + 1, []))
        members.append((labels, candidate))
        candidate["pattern"] = str(number)

    differing = Counter()
    for _number, members in patterns.values():
        names = {n for labels, _c in members for n in labels} - {"severity", tenant_label}
        differing.update(n for n in names if len({labels.get(n) for labels, _c in members}) > 1)
    firsts = [members[0][1] for _number, members in patterns.values()]
    said = Counter(c["pattern"] for _r, _t, c in alerts)
    return {
        "naming_a_tenant": len(alerts) - said[NO_TENANT] - said[NOT_COMPARED],
        "patterns": len(patterns),
        "naming_no_tenant": said[NO_TENANT],
        "not_compared": said[NOT_COMPARED],
        "patterns_on_a_platform_alert_metric": sum(1 for c in firsts if c.get("platform_alerts")),
        "patterns_platform_unknown": sum(
            1 for c in firsts if c["status"] != "unparseable" and c["platform_alerts"] is None),
        "patterns_to_check_by_hand": sum(1 for c in firsts if c["status"] != "perfect"),
        "patterns_by_differing_label": dict(sorted(differing.items())),
    }


def alert_pattern_lines(counts, tenant_label=DEFAULT_TENANT_LABEL):
    """What the summary says about *counts*: the four numbers always together,
    so that a reduction is never read without what was left out of it."""
    named, patterns = counts["naming_a_tenant"], counts["patterns"]
    lines = [f"Per-tenant copies: {named} alert rule(s) name a tenant and follow {patterns} "
             f"distinct pattern(s); {counts['naming_no_tenant']} name no tenant; "
             f"{counts['not_compared']} could not be compared"]
    if not named:
        if counts["naming_no_tenant"] and not counts["not_compared"]:  # those may name one
            lines.append(f"  No rule names a tenant by the label '{safe_label(tenant_label)}'. "
                         "If yours use another label, pass --tenant-label")
        return lines
    known = ("the rule packs could not be read, so which metrics platform alerts read is unknown"
             if counts["patterns_platform_unknown"] else
             f"{counts['patterns_on_a_platform_alert_metric']} read a metric that a platform "
             "alert reads too")
    lines.append(f"  Of the {patterns}: {known}; {counts['patterns_to_check_by_hand']} have an "
                 "expression to check by hand")
    if counts["patterns_by_differing_label"]:
        lines.append("  Labels that differ inside a pattern: " + ", ".join(
            f"{safe_label(n)} ({k})" for n, k in counts["patterns_by_differing_label"].items()))
    return lines


def generate_defaults_from_candidates(candidates):
    """Generate _defaults.yaml content from threshold candidates.

    Groups candidates by metric_key, uses most common threshold as default.

    Returns ``{"defaults": {...}, "critical_overrides": {...}}`` — TWO tiers,
    and the split is load-bearing rather than cosmetic (#1218 / TRK-344).

    ⛔ Every critical-severity rule this tool reverse-engineers becomes a
    ``<key>_critical``, and until #1218 all of them were emitted under
    ``defaults:`` in a file whose own header says "Review and merge into
    conf.d/_defaults.yaml". A customer who followed that instruction lost their
    entire critical tier on the spot: ``resolveCriticalRows`` iterates TENANT
    OVERRIDES, so a ``_critical`` key under ``defaults:`` produces no critical
    threshold at all — it falls through to the base resolver and emits a
    ``severity="warning"`` series in which the ``_critical`` text lands inside
    the component/metric LABELS instead of becoming a severity
    (``parseMetricKey`` splits on the FIRST underscore: ``cpu_critical`` →
    ``{component="cpu", metric="critical"}``; a key with no underscore →
    ``component="default"``). ⛔ Spelling it ``metric="<whole key>"`` names a
    series that does not exist — that is the #731 shape
    ``app/rulepack_contract_test.go`` exists to prevent. No recording
    rule joins it, ``tenant:alert_threshold:<key>_critical`` stays empty and the
    ``*Critical`` alert cannot fire. Measured both directions in
    ``components/threshold-exporter/app/pkg/config/critical_tier_placement_test.go``.
    Carrying the critical tier across was the entire reason to run ``onboard``.

    The critical tier is returned separately so ``_write_phase2_outputs`` can
    render it where it actually works (a ``<tenant>.yaml`` override) instead of
    where it is silently inert. (No ``write_onboard_outputs`` symbol exists in
    this module — an earlier draft of this docstring named one, which is the
    same class of unverified claim the rest of this change is about.)
    """
    metric_values = {}  # metric_key → [threshold_values]

    for c in candidates:
        if c["status"] == "unparseable" or not c["metric_key"]:
            continue
        key = c["metric_key"]
        if c["severity"] == "critical":
            key = f"{key}{CRITICAL_SUFFIX}"
        if key not in metric_values:
            metric_values[key] = []
        metric_values[key].append(c["threshold_value"])

    defaults = {}
    critical = {}
    for key in sorted(metric_values.keys()):
        values = metric_values[key]
        # Use most common value as default
        counts = Counter(values)
        default_val = counts.most_common(1)[0][0]
        if key.endswith(CRITICAL_SUFFIX):
            critical[key] = default_val
        else:
            defaults[key] = default_val

    out = {}
    if defaults:
        out["defaults"] = defaults
    if critical:
        out["critical_overrides"] = critical
    return out


def _render_critical_suggestion(critical, defaults=None):
    """Render the critical tier as a COMMENTED tenant-override block (#1218).

    Commented, and in the same file rather than a second one, on purpose. This
    artifact's whole instruction is "review and merge into
    conf.d/_defaults.yaml"; a live `critical_overrides:` mapping sitting next to
    `defaults:` would be merged straight into that file by anyone following it,
    and `_defaults.yaml` has no such section — the loader would ignore it and
    the tier would be silent again, one step further from where anyone would
    look. A commented block cannot be merged by accident and still carries the
    numbers this tool went to the trouble of recovering.

    ⛔ TWO groups, split on whether `<base>` is in the SAME suggestion's
    `defaults:` (blind review, #1218). The single-group version handed every
    recovered key the same instruction — "copy each line into the `tenants:`
    block" — and its only caveat described the wrong consequence: "takes effect
    while `<base>` has a value" reads as "that line stays quiet", when the
    measured behaviour is that `ValidateTenantKeys` puts a dangling
    `<base>_critical` on the BLOCKING `Errors` channel and tenant-api refuses
    the WHOLE tenant file (#1227). An estate whose rules are critical-severity
    only — page, never warn, which is common — makes 100% of the recovered keys
    dangling, so following the instruction verbatim breaks every subsequent
    write of that file.

    Dropped rather than rendered was the other candidate and is wrong HERE, even
    though it is what `init_project` did for its fresh stubs until #3924 (it
    no longer pre-fills any `_critical`). That one was seeding a fresh stub,
    where a key nobody asked for is pure liability;
    this one is REPORTING what the customer's own Alertmanager already had, and
    silently discarding a threshold they are relying on today is the one thing a
    migration tool must not do. So the numbers stay, under an instruction that
    matches what will actually happen to them.

    Empty tier renders nothing at all, so the file never carries a heading with
    no rows under it.
    """
    if not critical:
        return ""
    defaults = defaults or {}
    ready, blocked = [], []
    for key in sorted(critical):
        # A suffix guard, as the CLASS rather than the cited instance: slicing a
        # key that does not end in `_critical` removes nine arbitrary characters
        # and the membership test below then answers about a string that is not
        # a base key. The CLI path filters on `endswith` upstream (`:644`), but
        # both callers in the test suite build the mapping by hand, which is
        # exactly the surface the guard protects.
        if not key.endswith(CRITICAL_SUFFIX):
            continue
        base = key[: -len(CRITICAL_SUFFIX)]
        (ready if base in defaults else blocked).append((key, base))

    # ⛔ "the `defaults:` above" is only true when there IS one. A
    # critical-severity-only estate produces no base tier, so `_write_phase2_outputs`
    # omits the `defaults:` mapping entirely (emitting `defaults: {}` would empty
    # the customer's platform tier on merge) — and the BLOCKED paragraph would
    # then point at an absent section. Rule: an empty tier renders nothing at
    # all, so the file never points at an absent section.
    blocked_opener = ([
        "# ⛔ BLOCKED — no `<base>` in the `defaults:` block above (and possibly",
        "# none in your deployed conf.d/_defaults.yaml either — unchecked). Copying",
    ] if defaults else [
        "# ⛔ BLOCKED — this suggestion has NO `defaults:` block at all (no",
        "# warning-tier threshold was recovered), so every line below needs a",
        "# `<base>` that must come from your deployed conf.d/_defaults.yaml,",
        "# which this tool never read. Copying",
    ])
    lines = [
        "",
        "# ── Critical tier — do NOT put these under `defaults:` ──────────────",
        "# The platform's critical layer resolves from TENANT overrides only",
        "# (resolveCriticalRows admits on defaults[<base>]), so a `<base>_critical`",
        "# key written under `defaults:` produces no critical threshold — it falls",
        "# through to the base resolver and emits a severity=\"warning\" series in",
        "# which the `_critical` text lands inside the component/metric labels",
        "# instead of becoming a severity (parseMetricKey splits on the first",
        "# underscore: cpu_critical -> {component=\"cpu\", metric=\"critical\"}),",
        "# which no recording rule consumes, so the *Critical alert can never fire.",
    ]
    if ready:
        lines += [
            "#",
            "# READY — but read the condition: `<base>` is in the `defaults:` block",
            "# ABOVE, i.e. in this suggestion. This tool never looked at your",
            "# deployed conf.d/_defaults.yaml. These lines are safe to copy only",
            "# once you have actually merged the matching `<base>` into that file;",
            "# merge the suggestion selectively and a READY line becomes a BLOCKED",
            "# one without changing here. Then copy each into the `tenants:` block",
            "# of `conf.d/<tenant>.yaml` — the tenant's OWN file, NOT",
            "# conf.d/_defaults.yaml. ⛔ Naming the destination matters more here",
            "# than anywhere else in this file: until this line existed, the only",
            "# filename it ever mentioned was conf.d/_defaults.yaml (in its own",
            "# header instruction), which is precisely the file where these keys",
            "# do nothing.",
        ]
        lines += [f"#     {key}: \"{critical[key]}\"" for key, _ in ready]
    if blocked:
        lines += [
            "#",
            *blocked_opener,
            "# one of these as-is does NOT merely leave it silent: a",
            "# `<base>_critical` whose base is absent is a BLOCKING validation",
            "# error, and the tenant-api write path rejects the WHOLE tenant file",
            "# (not just this key), including every other change in the same save.",
            "#",
            "# ⚠️ The obvious remedy is not free. Giving `<base>` a value under",
            "# `defaults:` arms a platform-chosen warning threshold for EVERY",
            "# tenant, not only the one you are migrating — measured: one such key",
            "# on a 3-tenant fleet produces a warning row for all three, and the",
            "# `_defaults.yaml` this platform ships says in its own header not to",
            "# do it to 'fix' a silence. There is no tenant-scoped alternative:",
            "# `resolveCriticalRows` admits on `defaults[<base>]` only, so a base",
            "# written as a tenant override does not enable the critical tier.",
            "# So: either accept the fleet-wide warning tier for `<base>`, or",
            "# leave this key out and keep paging from your existing rule.",
            "# The numbers are kept here because they are yours — they are what your",
            "# existing rules use today.",
        ]
        lines += [f"#     {key}: \"{critical[key]}\"   # needs `{base}` in defaults:"
                  for key, base in blocked]
    return "\n".join(lines) + "\n"


#: A candidate never looked up (its expression did not parse): no metric.
NOT_LOOKED_UP = object()


def platform_alerts_cell(by=NOT_LOOKED_UP):
    """The ``platform_alerts`` cell (#4519): each platform alert that reads the
    rule's metric with the threshold keys it compares, ``Alert(key key)``
    joined by ``; ``; ``none`` when none does; ``unknown`` when the rule packs
    could not be read (a reason is on stderr); empty when the rule was not
    looked up (unparseable, no metric) — the three stay apart."""
    if by is NOT_LOOKED_UP:
        return ""
    if by is None:
        return "unknown"
    if not by:
        return "none"
    return "; ".join(f"{alert}({' '.join(keys)})" for alert, keys in sorted(by.items()))


def write_checkup_csv(checkup, output_path):
    """rule-checkup.csv: a row per kind of alert (``check`` is ``kind``), then
    one per problem."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["check", "alert", "shared", "rules", "tenants", "detail", "pattern"])
    for k in checkup["kinds"]:
        writer.writerow(["kind", " | ".join(k["alerts"]), k["shared"], k["rules"], k["tenants"],
                         k["reason"], k["kind"]])
    for f in checkup["findings"]:
        writer.writerow([f["check"], f["alert"], "", f["copies"], f["tenants"], f["detail"], ""])
    write_operator_output_or_die(output_path, buf.getvalue(), flag=_OUTPUT_FLAG)


def write_shared_csv(rows, output_path):
    """shared-rules.csv: a row per shared rule, then per original rule. Whole
    or not at all: the next run reads what was shared from it."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_rule_share.COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    try:
        write_repo_artifact(output_path, buf.getvalue(), flag=_OUTPUT_FLAG, mode=0o600, atomic_only=True)
    except OutputWriteError as exc:
        die_caller_error(f"ERROR: {safe_label(str(exc))}", reason="output_unwritable")


def write_migration_csv(candidates, output_path):
    """Write migration plan CSV from candidates."""
    fieldnames = [
        "alert_name", "file", "group", "status", "severity",
        "metric_key", "threshold_value", "operator",
        "aggregation", "agg_reason", "metric_group", "platform_alerts", "pattern",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for c in candidates:
        row = dict(c)
        row["platform_alerts"] = platform_alerts_cell(c.get("platform_alerts", NOT_LOOKED_UP))
        writer.writerow(row)
    write_operator_output_or_die(output_path, buf.getvalue(), flag=_OUTPUT_FLAG)


# ============================================================
# Phase 3: Prometheus Scrape Config Analysis
# ============================================================

def parse_prometheus_config(path, crdecode_binary=None, da_read_binary=None, *, text=None):
    """The Prometheus config at *path*, as Prometheus loads it — the one
    parsed document every Phase 3 judgement reads (the scrape jobs, and
    `global.external_labels` for the cluster identity, #4097).

    ADR-203 §12 (#3206), as Phase 1 reads the Alertmanager config: the file is
    first read the way Kubernetes reads a manifest (``da-crdecode``) to tell
    whether it is a ConfigMap; if it is, its ``data["prometheus.yml"]`` string
    is the config, otherwise the whole file is. The config goes to ``da-read
    prometheus`` — Prometheus' own loader, every service discovery registered —
    which returns only the keys the text writes, each value Prometheus'
    reading (a relabel ``action`` lower-cased, a duration in Prometheus'
    spelling, a secret as its value). A config Prometheus refuses (an unknown
    key, a duplicate job name, an invalid regex) is refused here.

    Returns the config as a dict (``{}`` for an empty file). Raises
    :class:`PrometheusConfigError` when the config cannot be read — never
    returns "nothing" for it. *text*: the file's content as the CLI read it
    once (#3797); None reads *path* here.
    """
    path = str(path)
    text, inner, k8s_refusal = _config_text(path, text, crdecode_binary, _PROM_CONFIGMAP_KEY,
                                            PrometheusConfigError, "Prometheus")
    try:
        config = _lib_consumer_read.prometheus_config(text, binary=da_read_binary)
    except _lib_consumer_read.ConsumerReadError as e:
        where = f"{path} (data.{_PROM_CONFIGMAP_KEY})" if inner else path
        detail = printable_lines(e.stderr_lines)
        if k8s_refusal is not None:
            detail += [f"(read as a Kubernetes manifest it was refused too: {k8s_refusal})",
                       *printable_lines(k8s_refusal.stderr_lines)]
        raise PrometheusConfigError(
            f"Prometheus' config loader cannot read {where}: {e}", detail,
            refused_by_reader=isinstance(e, _lib_consumer_read.InputRefused)) from e
    return config


def parse_scrape_configs(path, crdecode_binary=None, da_read_binary=None, *, text=None):
    """The ``scrape_configs`` of the Prometheus config at *path*
    (:func:`parse_prometheus_config`): ``[]`` when the config has none, an
    empty file among them."""
    return scrape_configs_of(parse_prometheus_config(
        path, crdecode_binary=crdecode_binary, da_read_binary=da_read_binary, text=text))


def scrape_configs_of(config):
    """The scrape jobs of the parsed Prometheus *config*."""
    return config.get("scrape_configs") or []


#: `da-tools byo-check prometheus` reads the running Prometheus' own config.
_CLUSTER_IDENTITY_UNKNOWN = (
    "this file has no `global` section, so it cannot tell whether "
    f"external_labels.{CLUSTER_IDENTITY_LABEL} is set — check the running Prometheus "
    "with `da-tools byo-check prometheus --prometheus <url>`")


def analyze_cluster_identity(config):
    """Whether the parsed Prometheus *config* says which cluster it is in —
    `global.external_labels.da_cluster` (ADR-401 §Contract items 1 and 7, #4097).
    The label comes from the external labels alone: no relabelling writes it,
    so the suggested ``relabel_configs`` never carry it.

    Returns ``{"status", "value", "detail"}``; *status* is one of

    - ``set`` — *value* is the cluster id;
    - ``missing`` — the file has a `global` section and no value for the
      label: a finding, the operator adds it;
    - ``unknown`` — the file has no `global` section (a ``scrape_configs``
      fragment, a piece of a ConfigMap): it cannot say, and that is not
      reported as missing.
    """
    labels = config_external_labels(config)
    if labels is None:
        return {"status": "unknown", "value": None, "detail": _CLUSTER_IDENTITY_UNKNOWN}
    identity = cluster_identity(labels)
    if identity:
        return {"status": "set", "value": identity,
                "detail": f"external_labels.{CLUSTER_IDENTITY_LABEL} = {identity}"}
    return {"status": "missing", "value": None, "detail": CLUSTER_IDENTITY_UNSET}


def analyze_relabel_configs(scrape_config, tenant_label=DEFAULT_TENANT_LABEL):
    """Analyze a single scrape_config's relabel_configs for tenant mapping patterns.

    Returns dict:
      {job_name, has_tenant_mapping, mapping_type, source_labels,
       regex, replacement, suggestions}
    """
    job_name = scrape_config.get("job_name", "unknown")
    relabels = scrape_config.get("relabel_configs", [])
    metric_relabels = scrape_config.get("metric_relabel_configs", [])

    result = {
        "job_name": job_name,
        "has_tenant_mapping": False,
        "mapping_type": None,
        "source_labels": None,
        "regex": None,
        "replacement": None,
        "suggestions": [],
    }

    all_relabels = relabels + metric_relabels

    for relabel in all_relabels:
        if not isinstance(relabel, dict):
            continue
        target = relabel.get("target_label", "")
        if target == tenant_label:
            result["has_tenant_mapping"] = True
            source = relabel.get("source_labels", [])
            result["source_labels"] = source

            if "__meta_kubernetes_namespace" in source:
                result["mapping_type"] = "namespace"
            elif any("__meta_kubernetes_service_label" in s for s in source):
                result["mapping_type"] = "service_label"
            elif any("__meta_kubernetes_pod_label" in s for s in source):
                result["mapping_type"] = "pod_label"
            else:
                result["mapping_type"] = "custom"

            result["regex"] = relabel.get("regex")
            result["replacement"] = relabel.get("replacement")
            break

    # Suggestions for jobs without tenant mapping
    if not result["has_tenant_mapping"]:
        result["suggestions"].append({
            "type": "namespace_mapping",
            "description": f"Add relabel_configs to map namespace → {tenant_label}",
            "snippet": {
                "relabel_configs": [
                    {
                        "source_labels": ["__meta_kubernetes_namespace"],
                        "target_label": tenant_label,
                    }
                ]
            },
        })

    return result


def analyze_scrape_configs(scrape_configs, tenant_label=DEFAULT_TENANT_LABEL):
    """Analyze all scrape configs for tenant mapping patterns.

    Returns (job_analyses, summary).
    """
    job_analyses = []
    for sc in scrape_configs:
        if not isinstance(sc, dict):
            continue
        analysis = analyze_relabel_configs(sc, tenant_label)
        job_analyses.append(analysis)

    summary = {
        "total_jobs": len(job_analyses),
        "with_tenant_mapping": sum(1 for j in job_analyses if j["has_tenant_mapping"]),
        "without_tenant_mapping": sum(1 for j in job_analyses if not j["has_tenant_mapping"]),
        "mapping_types": {},
        # The scraped application's own labels win: it can name another tenant.
        "honor_labels_jobs": [str(sc.get("job_name", "unknown")) for sc in scrape_configs
                              if isinstance(sc, dict) and sc.get("honor_labels") is True],
    }

    for j in job_analyses:
        if j["mapping_type"]:
            mt = j["mapping_type"]
            summary["mapping_types"][mt] = summary["mapping_types"].get(mt, 0) + 1

    return job_analyses, summary


# ============================================================
# Output Generation
# ============================================================

#: #4014: this tool's own dot-directory under `-o`
#: (`_lib_write_check.DRAFT_ROOTS`, where why it is dot-prefixed and one per
#: tool is said, once). Phase 3's YAML (relabel suggestions, the scrape
#: analysis) goes here; it is not a conf.d file.
_ARTIFACT_DIR = _lib_write_check.DRAFT_ROOTS["onboard_platform"]
#: The conf.d files of a run (Phase 1's tenant files, Phase 2's suggested
#: `_defaults.yaml`), under `_ARTIFACT_DIR`: a draft, never served wherever
#: `-o` lands, and a tree of its own that `validate-config --config-dir`
#: judges whole. Before, they were in `phase1-routing/` and `phase2-rules/`,
#: which the exporter's walk read: `-o` at a served conf.d served the draft
#: tenants, every check green.
_CONFD_DIR = _lib_write_check.draft_confd_rel("onboard_platform")
#: The CSVs — no conf.d reader reads a `.csv` — stay where an operator looks.
_PHASE1_DIR = "phase1-routing"
_PHASE2_DIR = "phase2-rules"
_PHASE2_DEFAULTS = "_defaults.yaml"


def _uncomment(rendered):
    """The comment lines of *rendered* (text of `# <line>` / `#` lines) as
    the text a `da-guard write` comment takes (it writes `# ` back)."""
    out = []
    for line in rendered.splitlines():
        if line.startswith("# "):
            out.append(line[2:])
        elif line in ("#", ""):
            out.append("")
        else:
            raise ValueError(f"not a comment line: {line!r}")
    return "\n".join(out)


def _phase1_confd(phase1_results):
    """Phase 1's conf.d files as `da-guard write` entries (ADR-203 §2): one
    `<tenant>.yaml` per tenant, a conf.d tenant document under its header
    comment, replacing a file already there. ValueError for a value with no
    edit-contract type or a tenant id a comment cannot carry, naming it."""
    field = _lib_confedit.comment_field  # an outside value put into a comment
    tenant_routings, summary = phase1_results
    docs = _tenant_routing_docs(tenant_routings, summary.get("dedup_tenants", {}))
    entries = []
    for tenant, content in docs.items():
        try:
            value = _lib_confedit.data_value(content)
        except ValueError as exc:
            raise ValueError(f"{_CONFD_DIR}/{tenant}.yaml: {exc}") from None
        head = ("Generated by onboard_platform.py — Phase 1\n"
                "Source: Alertmanager config reverse analysis\n"
                f"Review and merge into conf.d/{field('the tenant id', tenant)}.yaml")
        entries.append(_lib_confedit.create_entry(
            f"{tenant}.yaml", value, head_comment=head, replace=True))
    return entries


def _phase2_confd(phase2_results):
    """Phase 2's conf.d files as `da-guard write` entries: the suggested
    `_defaults.yaml` content, or none when no threshold was recovered
    (ADR-203 §2), replacing a file already there."""
    field = _lib_confedit.comment_field  # an outside value put into a comment
    candidates, _recording_rules, _summary = phase2_results
    suggestion = generate_defaults_from_candidates(candidates)
    if not suggestion:
        return []
    # The exporter decodes `defaults:` into float64: a quoted '80' is a
    # !!str it cannot decode, and the WHOLE block of the `_defaults.yaml` it
    # is merged into is dropped. So the suggestion holds numbers; a threshold
    # text that is not one is left out, named in a comment.
    suggested_defaults, not_numbers = {}, {}
    for key, raw in (suggestion.get("defaults") or {}).items():
        number = _defaults_number(raw)
        if number is None:
            not_numbers[key] = raw
        else:
            suggested_defaults[key] = number
    # ⛔ An EMPTY `defaults:` is omitted, not written as `defaults: {}` (blind
    # review, #1218). The guard above widened from `if defaults` to
    # `if suggestion`, so a critical-severity-only estate now reaches here
    # with nothing in the base tier — and this file's own instruction is
    # "merge into conf.d/_defaults.yaml". Merging a literal `defaults: {}`
    # over a populated `_defaults.yaml` empties the platform's entire base
    # tier; the same edit is harmless as an absent key. The critical block
    # below still carries the recovered numbers, which is why the file is
    # worth writing at all in that case. (Go writes such a file's empty top
    # level as `{}`: a document with no key, nothing to merge.)
    head = ("Generated by onboard_platform.py — Phase 2\n"
            "Suggested platform defaults from rule analysis\n"
            "Review and merge into conf.d/_defaults.yaml")
    # Everything after `defaults:` is the file's foot comment, in order.
    foot = []
    if not suggested_defaults:
        foot += ["(no warning-tier threshold was recovered — nothing to merge into",
                 " `defaults:`; see the critical tier below)"]
    foot += [f"⚠️ {field('the metric key', key)}: threshold "
             f"{field(f'the threshold of {key}', repr(raw))} is not a number — left out of "
             f"`defaults:` (the exporter reads only numbers there)"
             for key, raw in not_numbers.items()]
    critical = suggestion.get("critical_overrides", {})
    for key, raw in critical.items():
        field("the metric key", key)
        field(f"the threshold of {key}", raw)
    rendered = _render_critical_suggestion(critical, suggested_defaults)
    if rendered:
        lines = _uncomment(rendered).split("\n")
        if not foot and lines and lines[0] == "":
            lines = lines[1:]  # Go sets the foot off by a blank line itself
        foot += lines
    content = _lib_confedit.map_value(
        [("defaults", _lib_confedit.map_value(
            (k, _lib_confedit.number_value(v, at=("defaults", k)))
            for k, v in suggested_defaults.items()))]
        if suggested_defaults else [])
    return [_lib_confedit.create_entry(
        _PHASE2_DEFAULTS, content, head_comment=head,
        foot_comment="\n".join(foot) if foot else None, replace=True)]


def _shared_confd(plan):
    """The conf.d files the shared rules need: every threshold's default, and
    a file per tenant whose chart had another number."""
    if not plan.defaults:
        return []
    head = ("Generated by onboard_platform.py --share-rules\n"
            "Merge into conf.d/%s BEFORE loading shared-rules.yaml: a tenant the exporter\n"
            "serves without one of these keys counts as having switched that alert off")
    entries = [_lib_confedit.create_entry(
        _PHASE2_DEFAULTS, _lib_confedit.map_value([("defaults", _lib_confedit.map_value(
            (k, _lib_confedit.number_value(v, at=("defaults", k)))
            for k, v in sorted(plan.defaults.items())))]),
        head_comment=head % _PHASE2_DEFAULTS, replace=True)]
    for tenant, keys in plan.overrides().items():
        entries.append(_lib_confedit.create_entry(
            f"{tenant}.yaml", _lib_confedit.data_value(
                {"tenants": {tenant: {k: str(v) if isinstance(v, int) and abs(v) < 10**15
                                       else threshold_number_text(v) for k, v in keys.items()}}}),
            head_comment=head % f"{tenant}.yaml", replace=True))
    return entries


def _defaults_number(raw):
    """A threshold text as the number a `defaults:` value is (an ``int`` when
    it is whole, else a ``float``), or None when it is not a finite number."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return int(value) if value.is_integer() else value


def _confd_or_die(output_dir, build, made_later, owns_tenants=False):
    """*build()*'s entries; a ValueError (a value or a comment `da-guard
    write` cannot carry) is rc 2 naming it, nothing written. Before them,
    an existing -o passes the shared conf.d refusal
    (`_lib_write_check.require_output_tree`, #3206); after, the draft's
    layout (`_lib_write_check.refuse_draft_layout`) with *made_later*, the
    CSV directories of the phases this run writes. *owns_tenants*: the draft's
    tenant files are this run's even when it writes none."""
    import _lib_parse_tree  # noqa: PLC0415
    try:
        _lib_write_check.require_output_tree(output_dir)
    except _lib_parse_tree.ParseTreeError as exc:
        print(f"ERROR: cannot judge the existing output directory through "
              f"`da-guard parse-tree` (ADR-203): {exc}; nothing was written",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    try:
        built = build()
    except ValueError as exc:
        print(f"ERROR: {exc} — nothing was written", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    entries = built if isinstance(built, list) else [e for part in built for e in part]
    # #4014: before anything is written or made — a draft holding an
    # earlier run's tenant this run does not write, or a directory this run
    # makes after the batch (the draft's, the CSVs') that is a file, ends the
    # run with nothing written. A run with no
    # Phase 1 writes no tenant, so it leaves the draft's tenants alone.
    paths = [e["path"] for e in entries]
    try:
        refusal = _lib_write_check.refuse_draft_layout(
            output_dir, "onboard_platform", paths, made_later=made_later,
            why="an earlier run's tenant file is another tenant in the draft, #4014",
            writes_tenants=owns_tenants or any(p != _PHASE2_DEFAULTS for p in paths))
    except _lib_parse_tree.ParseTreeError as exc:
        print(f"ERROR: cannot judge the draft conf.d through `da-guard parse-tree` "
              f"(ADR-203): {exc}; nothing was written", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    if refusal:
        print(f"ERROR: {refusal} — nothing was written", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    return built


def _write_draft(output_dir, entries):
    """*entries* (conf.d files) through ONE `da-guard write` batch into the
    draft conf.d under *output_dir* (#4014) — all or none, rc 2 otherwise;
    no batch, and no draft directory, when there is none."""
    if not entries:
        return
    conf_dir = Path(output_dir) / _CONFD_DIR
    _lib_confedit.write_all_or_exit(
        conf_dir, entries, tool="onboard_platform",
        make_root=lambda: ensure_dir_or_die(conf_dir, flag=_OUTPUT_FLAG))


def _write_phase1_outputs(output_dir, phase1_results, report, confd=None):
    """寫入 Phase 1（Alertmanager 逆向分析）輸出檔案。

    Args:
        output_dir: 輸出目錄路徑。
        phase1_results: ``(tenant_routings, summary)`` 二元組。
        report: 報告 dict，會被就地更新。
        confd: `_phase1_confd` 的項目，已由 `_lib_confedit.write_all_or_exit` 寫入；None 時
            在寫任何檔之前自行產生並一批寫入（ADR-203 §2）。
    """
    tenant_routings, summary = phase1_results
    dedup_info = summary.get("dedup_tenants", {})
    if confd is None:
        confd = _confd_or_die(output_dir, lambda: _phase1_confd(phase1_results),
                              (_PHASE1_DIR,))
        _write_draft(output_dir, confd)

    p1 = Path(output_dir) / _PHASE1_DIR
    ensure_dir_or_die(p1, flag=_OUTPUT_FLAG)

    for entry in confd:
        report["files_written"].append(str(Path(output_dir) / _CONFD_DIR / entry["path"]))

    # Summary CSV
    csv_path = str(p1 / "routing-summary.csv")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["tenant", "receiver_type", "group_wait",
                     "group_interval", "repeat_interval", "severity_dedup"])
    for tenant in sorted(tenant_routings.keys()):
        r = tenant_routings[tenant]
        recv = r.get("receiver", {})
        writer.writerow([
            tenant,
            recv.get("type", "unknown"),
            r.get("group_wait", ""),
            r.get("group_interval", ""),
            r.get("repeat_interval", ""),
            dedup_info.get(tenant, "unknown"),
        ])
    write_operator_output_or_die(csv_path, buf.getvalue(), flag=_OUTPUT_FLAG)
    report["files_written"].append(csv_path)

    report["phases"]["phase1"] = {
        "tenant_count": len(tenant_routings),
        "tenants": sorted(tenant_routings.keys()),
        "summary": summary,
    }


def _write_phase2_outputs(output_dir, phase2_results, report, confd=None, shared=None):
    """寫入 Phase 2（Prometheus rule 分析）輸出檔案。

    Args:
        output_dir: 輸出目錄路徑。
        phase2_results: ``(candidates, recording_rules, summary)`` 三元組。
        report: 報告 dict，會被就地更新。
        confd: `_phase2_confd` 的項目，已由 `_lib_confedit.write_all_or_exit` 寫入；None 時
            在寫任何檔之前自行產生並一批寫入（ADR-203 §2）。
        shared: ``--share-rules`` 的 `_rule_share.Plan`；None 是沒有要求。
    """
    candidates, recording_rules, summary = phase2_results
    if confd is None:
        confd = _confd_or_die(output_dir, lambda: _phase2_confd(phase2_results),
                              (_PHASE2_DIR,))
        _write_draft(output_dir, confd)

    p2 = Path(output_dir) / _PHASE2_DIR
    ensure_dir_or_die(p2, flag=_OUTPUT_FLAG)

    # Migration plan CSV
    csv_path = str(p2 / "migration-plan.csv")
    write_migration_csv(candidates, csv_path)
    report["files_written"].append(csv_path)
    if summary.get("checkup"):
        checkup_path = str(p2 / "rule-checkup.csv")
        write_checkup_csv(summary["checkup"], checkup_path)
        report["files_written"].append(checkup_path)
    if shared is not None:
        shared_csv = str(p2 / "shared-rules.csv")
        write_shared_csv(summary["shared_rules"], shared_csv)
        report["files_written"].append(shared_csv)
        rules_path = p2 / "shared-rules.yaml"
        if shared.kinds:
            write_operator_output_or_die(str(rules_path), _rule_share.render(shared),
                                         flag=_OUTPUT_FLAG)
            report["files_written"].append(str(rules_path))
        elif rules_path.exists():
            print(f"WARN: {rules_path} is an earlier run's: this one shared no rule; remove it",
                  file=sys.stderr)

    # Suggested _defaults.yaml (`_phase2_confd`, written by da-guard)
    for entry in confd:
        report["files_written"].append(str(Path(output_dir) / _CONFD_DIR / entry["path"]))

    report["phases"]["phase2"] = {
        "candidates": len(candidates),
        "recording_rules": len(recording_rules),
        "summary": summary,
    }


def _write_phase3_outputs(output_dir, phase3_results, report, cluster_identity=None):
    """寫入 Phase 3（Scrape config 分析）輸出檔案。

    Args:
        output_dir: 輸出目錄路徑。
        phase3_results: ``(job_analyses, summary)`` 二元組；None 表示設定檔沒有
            scrape job（Phase 3 沒有結果），此時只寫叢集身分。
        report: 報告 dict，會被就地更新。
        cluster_identity: 同一份設定的叢集身分判定（#4097）；有給就寫進
            scrape-analysis.yaml 的頂層 ``cluster_identity``。
    """
    job_analyses, summary = phase3_results or ([], None)

    p3 = Path(output_dir) / _ARTIFACT_DIR
    ensure_dir_or_die(p3, flag=_OUTPUT_FLAG)

    # Per-job analysis + suggestions
    for analysis in job_analyses:
        if not analysis["suggestions"]:
            continue
        job_name = analysis["job_name"].replace("/", "_")
        fpath = str(p3 / f"{job_name}-relabel-suggestion.yaml")
        buf = io.StringIO()
        buf.write("# Generated by onboard_platform.py — Phase 3\n")
        buf.write(f"# Suggested relabel_configs for job: {analysis['job_name']}\n")
        buf.write("# Add to scrape_configs[].relabel_configs\n\n")
        for suggestion in analysis["suggestions"]:
            buf.write(f"# {suggestion['description']}\n")
            buf.write(yaml.dump(suggestion["snippet"], default_flow_style=False,
                                allow_unicode=True, sort_keys=False))
            buf.write("\n")
        write_operator_output_or_die(fpath, buf.getvalue(), flag=_OUTPUT_FLAG)
        report["files_written"].append(fpath)

    # Summary
    summary_path = str(p3 / "scrape-analysis.yaml")
    summary_content = (
        "# Generated by onboard_platform.py — Phase 3\n"
        "# Scrape config analysis summary\n\n"
        + yaml.dump({
            **({"cluster_identity": cluster_identity} if cluster_identity is not None else {}),
            # No scrape jobs: Phase 3 has no result, the identity is all there is.
            **({"summary": summary,
                "jobs": [
                    {
                        "job_name": j["job_name"],
                        "has_tenant_mapping": j["has_tenant_mapping"],
                        "mapping_type": j["mapping_type"],
                    }
                    for j in job_analyses
                ]} if phase3_results else {}),
        }, default_flow_style=False, allow_unicode=True, sort_keys=False)
    )
    write_operator_output_or_die(summary_path, summary_content, flag=_OUTPUT_FLAG)
    report["files_written"].append(summary_path)

    if phase3_results:
        report["phases"]["phase3"] = {
            "jobs_analyzed": len(job_analyses),
            "summary": summary,
        }


def write_outputs(output_dir, phase1_results=None, phase2_results=None,
                  phase3_results=None, dry_run=False, json_output=False, cluster_identity=None,
                  shared=None):
    """Write all analysis outputs to the output directory.

    委派至 :func:`_write_phase1_outputs`、:func:`_write_phase2_outputs`、
    :func:`_write_phase3_outputs` 分別處理各階段輸出。*shared*：`--share-rules`
    的計畫，它的 conf.d 檔取代 Phase 2 推測的 `_defaults.yaml`。

    Returns report dict summarizing what was generated.
    """
    report = {"phases": {}, "files_written": [], "warnings": []}
    # #4097: the Prometheus config's cluster identity, at report level — one
    # place, there whenever `--scrape-config` was read, with or without scrape
    # jobs (Phase 3 has a result only with jobs). The hints read it from here.
    if cluster_identity is not None:
        report["cluster_identity"] = cluster_identity

    if dry_run:
        # Collect all output for display
        if phase1_results:
            tenant_routings, summary = phase1_results
            report["phases"]["phase1"] = {
                "tenant_count": len(tenant_routings),
                "tenants": sorted(tenant_routings.keys()),
                "summary": summary,
            }
        if phase2_results:
            candidates, recording_rules, summary = phase2_results
            report["phases"]["phase2"] = {
                "candidates": len(candidates),
                "recording_rules": len(recording_rules),
                "summary": summary,
            }
        if phase3_results:
            job_analyses, summary = phase3_results
            report["phases"]["phase3"] = {
                "jobs_analyzed": len(job_analyses),
                "summary": summary,
            }
        return report

    # ADR-203 §2 (#3206 step 10c): every conf.d file of this run (Phase 1's
    # tenant files, Phase 2's `_defaults` suggestion) goes to ONE `da-guard
    # write` batch into the draft conf.d (`_CONFD_DIR`, #4014) before ANY
    # other file is written — all or none, rc 2 otherwise. Phase 3's relabel
    # snippets and every report / CSV / hints file are not conf.d files:
    # written by this tool after the batch.
    confd1, confd2 = _confd_or_die(output_dir, lambda: (
        _phase1_confd(phase1_results) if phase1_results else [],
        _shared_confd(shared) if shared is not None else
        _phase2_confd(phase2_results) if phase2_results else []),
        tuple(d for d, ran in ((_PHASE1_DIR, phase1_results), (_PHASE2_DIR, phase2_results))
              if ran), owns_tenants=shared is not None)

    _write_draft(output_dir, confd1 + confd2)

    if phase1_results:
        _write_phase1_outputs(output_dir, phase1_results, report, confd=confd1)

    if phase2_results:
        _write_phase2_outputs(output_dir, phase2_results, report, confd=confd2, shared=shared)

    if phase3_results or cluster_identity is not None:
        _write_phase3_outputs(output_dir, phase3_results, report, cluster_identity)

    # Write onboard hints for scaffold pipeline (--auto-scaffold)
    if not dry_run and not json_output:
        hints = _build_onboard_hints(phase1_results, phase2_results, phase3_results,
                                     report.get("cluster_identity"))
        if hints.get("tenants"):
            # Library writer: RAISES OutputWriteError; main() catches it (#1641).
            hints_path = write_onboard_hints(output_dir, hints, flag=_OUTPUT_FLAG)
            report["files_written"].append(hints_path)
            report["onboard_hints"] = hints

    return report


def _build_onboard_hints(phase1_results, phase2_results, phase3_results, cluster_identity=None):
    """Build onboard hints dict from analysis results for scaffold consumption.

    *cluster_identity*: the report's (#4097) — whether the Prometheus config
    says which cluster it is in; absent when no Prometheus config was read."""
    hints = {"tenants": [], "db_types": {}, "routing_hints": {}}
    if cluster_identity is not None:
        hints["cluster_identity"] = cluster_identity

    # From Phase 1: tenant names + routing info
    if phase1_results:
        tenant_routings, _ = phase1_results
        for tenant, routing in tenant_routings.items():
            if tenant not in hints["tenants"]:
                hints["tenants"].append(tenant)
            recv = routing.get("receiver", {})
            hints["routing_hints"][tenant] = {
                "receiver_type": recv.get("type", "webhook"),
                "group_wait": routing.get("group_wait"),
                "group_interval": routing.get("group_interval"),
                "repeat_interval": routing.get("repeat_interval"),
            }

    # From Phase 2: DB types inferred from rule metric prefixes
    if phase2_results:
        candidates, _, summary = phase2_results
        for c in candidates:
            # Candidates come from extract_threshold_candidates(): the metric
            # is `metric_key` (None when unparseable). Reading "alert"/"record"
            # here — keys a candidate never has — left db_types always empty
            # (issue 1381). The kind is the exporter kind whose registry
            # `metric_prefixes` the metric is under (#4270), case aside.
            db_type = pack_of_metric(c.get("metric_key") or "", ignore_case=True,
                                     kinds_only=True)
            if db_type:
                # Associate with all known tenants
                for t in hints["tenants"]:
                    hints["db_types"].setdefault(t, set()).add(db_type)

        # Convert sets to lists for JSON serialization
        for t in hints["db_types"]:
            hints["db_types"][t] = sorted(hints["db_types"][t])

    hints["tenants"] = sorted(hints["tenants"])
    return hints


# ============================================================
# CLI
# ============================================================


def _tenant_of_namespace(args):
    """→ a function: namespace → the tenant it belongs to (ADR-402), None for
    no tenant's. Without --config-dir, the tenant named like it."""
    if args.config_dir is None:
        return lambda namespace: namespace
    import _lib_parse_tree  # noqa: PLC0415
    with _lib_parse_cache.session():
        [config_dir] = _lib_parse_cache.declared_trees(args, "config_dir", lang="en")
        facts = _lib_tenant_values.load_served_facts(config_dir).tenants
        tree = _lib_parse_cache.reader_for(config_dir).tree()
        carrier = _lib_parse_cache.root_defaults_carrier(tree)
        written = tree.node(carrier).get("namespace_tenants") if carrier else None
        if not isinstance(written, dict) or _lib_parse_tree.is_scalar(written):
            written = {}
    owner = {ns: tenant for tenant, f in facts.items() for ns in f.namespaces}
    # Only a name conf.d says nothing about is a tenant still to be added. One
    # an entry holds that the exporter does not read (its tenant is not
    # declared) is no tenant's, and a tenant that has other namespaces does
    # not have the one named like it.
    spoken_for = {*facts, *written, 
                  *(_lib_parse_tree.scalar_text(t) for t in written.values()
                    if _lib_parse_tree.is_scalar(t))}
    return lambda namespace: owner.get(namespace, None if namespace in spoken_for else namespace)


#: --keep's file: the alerts that stay with the original rules.
KEEP_DOCUMENT = _lib_input.Document("yaml", list, empty_is=list)


def add_keep_arg(parser):
    """--keep, of the tools that make or compare the shared rules."""
    _lib_input.add_input(parser, "--keep", decode=KEEP_DOCUMENT, metavar="FILE",
                         help=i18n_text(
                             "留在原規則、不共用的告警清單（YAML），每項有 namespace 與 alert，"
                             "可加 severity；namespace 寫 * 代表全部",
                             "The alerts that stay with the original rules (YAML): a list of "
                             "namespace and alert, with severity if wanted; namespace * is every one"))


def shared_plan(args, sources, records, tenant_of):
    """The plan of *args*' rules and --keep."""
    try:
        keep = [] if args.keep is None else _rule_share.keep_list(
            _lib_input.document(args, "keep", lang="en"))
        return _rule_share.plan(sources, records, tenant_of, keep)
    except _rule_share.KeepError as e:
        raise CallerError(f"--keep {safe_label(args.keep)}: {safe_label(str(e))}", "keep_list") from e


def _names(alerts):
    """(alert, namespace, severity) as a message has them."""
    of = defaultdict(list)
    for name, ns, severity in alerts:
        of[f"{name} ({severity})" if severity else name].append(ns)
    return safe_label("; ".join(f"{name} of {', '.join(ns[:5])}" + (f" and {len(ns) - 5} more" if len(ns) > 5 else "")
                                for name, ns in sorted(of.items())))


def _refuse_lost(args, rows):
    """End the run when an alert that the last run in -o shared is not shared
    in *rows*, and neither --keep nor --drop says so. Its tenant may be
    switched and its original gone from the chart: loading the new file would
    end the alert without a word."""
    drop = {tuple(d.partition("/")[::2]) for d in args.drop if not d.endswith("/")}
    if len(drop) < len(set(args.drop)):
        raise CallerError("--drop takes NAMESPACE or NAMESPACE/ALERT; one has nothing after its `/`", "drop")
    where = Path(args.output_dir) / _PHASE2_DIR
    path, used, before = where / "shared-rules.csv", set(), []
    if path.exists() or (where / "shared-rules.yaml").exists():
        text = _lib_input.read_bytes(path, flag=_OUTPUT_FLAG, lang="en").decode("utf-8", "replace")
        reader = csv.DictReader(io.StringIO(text))
        csv.field_size_limit(max(csv.field_size_limit(), len(text)))      # an expression can be longer
        before = list(reader)
        if (reader.fieldnames != list(_rule_share.COLUMNS) or not _rule_share.whole(before)
                or not before and (where / "shared-rules.yaml").exists()):
            raise CallerError(f"{_OUTPUT_FLAG} {safe_label(str(path))} is not as onboard wrote it, so which alerts are "
                              "shared already is not known. Restore it; if none is in use, use another "
                              f"{_OUTPUT_FLAG}", "earlier_output")

    def dropped(alert):
        by = {d for d in drop if d[0] in (alert[1], _rule_share.ANY) and d[1] in ("", alert[0])}
        used.update(by)
        return bool(by)
    named, stays, gone = _rule_share.unshared(before, rows)
    stays = {a: why for a, why in stays.items() if not dropped(a)}
    gone = [a for a in gone if not dropped(a)]
    for d in sorted(drop - used):
        print(f"WARN: --drop {safe_label('/'.join(filter(None, d)))} names nothing that would be lost",
              file=sys.stderr)
    said = []
    if gone:
        said.append(f"these rules do not have {_names(gone)}. Give the original rules again, also those of tenants "
                    "already switched; for what is meant to end, give --drop NAMESPACE or --drop NAMESPACE/ALERT")
    if stays:
        said.append(f"{_names(stays)} can no longer be shared ({safe_label('; '.join(sorted(set(stays.values()))))}). "
                    "Undo that, or name them in --keep and load their originals first")
    if said:
        raise CallerError(f"{safe_label(str(path))} has {len(gone) + len(stays)} shared alert(s) that would end: "
                          f"{'. And '.join(said)}. Nothing was written", "shared_rules_lost")
    if named:
        print(f"WARN: {_names(named)}: shared until now, and --keep names them. Load their originals again and let "
              "each run for its `for` before you load the new shared-rules.yaml", file=sys.stderr)
    for (was, now), names in _rule_share.renamed(before, rows).items():
        print(f"WARN: the threshold key {safe_label(was)} is {safe_label(now)} now, for {len(names)} namespace(s), "
              f"e.g. {safe_label(names[0])}: a value a tenant set under the old key is read no more. Move it in "
              "conf.d before you load the new shared-rules.yaml", file=sys.stderr)


def _share_or_die(args, sources, records, summary):
    """The `--share-rules` plan of the rule files read. A file that was not
    read ends the run: its tenants would be missing from the shared rules and
    from the defaults."""
    if summary["errors"]:
        print("ERROR: --share-rules needs every rule file read; fix or --exclude the ones "
              "above — nothing was written", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    try:
        plan = shared_plan(args, sources, records, _tenant_of_namespace(args))
        rows = _rule_share.rows(plan)
        _refuse_lost(args, rows)
    except _lib_consumer_read.ConsumerReadError as e:
        print(f"ERROR: --share-rules: {safe_label(_lib_consumer_read.error_text(e))}",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    summary["shared_rules"] = rows
    return plan


@exit_on_yaml_file_error  # #1654: unreadable AM / rule / scrape file → rc 2, named
@_lib_tenant_values.exit_on_served_values_error  # --config-dir: da-guard missing or failing → rc 2
@_lib_parse_cache.exit_on_parse_tree_error  # --config-dir: no usable parse-tree → rc 2
def main():
    """CLI entry point: Reverse-analyze existing configs for Dynamic Alerting onboarding."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=i18n_text(
            "分析現有的 Alertmanager、告警規則與抓取設定，產出遷移建議檔",
            "Analyze existing Alertmanager, alerting-rule and scrape configs and write "
            "suggested files for the migration"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            Examples:
              %(prog)s --alertmanager-config alertmanager.yml -o output/
              %(prog)s --rule-files rules/ -o output/
              %(prog)s --scrape-config prometheus.yml -o output/
              %(prog)s --alertmanager-config am.yml --rule-files rules/ -o output/
              %(prog)s --alertmanager-config am.yml --tenant-label instance -o output/
              %(prog)s --rule-files rules/ --tenant-label namespace --share-rules -o output/
        """),
    )
    _lib_input.add_input(parser, "--alertmanager-config", decode=CONFIG_DOCUMENT,  # #3797
                         metavar="FILE",
                         help=i18n_text("Alertmanager 設定檔，或含有它的 ConfigMap",
                                        "The Alertmanager config, or a ConfigMap holding it"))
    # #3901: a declared input — each value a rule file or a directory of
    # them, judged once (`_lib_input.selected`, below) before any phase runs
    # or anything is written (#3392: a value that selected nothing was a
    # WARN, an empty output tree and rc 1). Each value is a path the caller
    # wrote out (#3463: `rules/b[1].yaml` is that file, never a pattern).
    _lib_input.add_input(parser, "--rule-files", select=_lib_consumer_read.FILES_TO_READ,
                         many=True, empty=_lib_input.EMPTY_REFUSED, metavar="PATH",
                         help=i18n_text("告警規則檔或目錄，可給多個，也可重複給",
                                        "Rule files or directories; several values, repeatable"))
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                        help=i18n_text(
                            "略過符合的規則檔，可重複給。樣式不含 / 時比對檔名；含 / 時比對"
                            "相對於所給目錄的路徑，直接給的檔則比對所給的路徑",
                            "Skip matching rule files; repeatable. A pattern without / matches "
                            "the file name; one with / matches the path relative to the given "
                            "directory, or the path as given for a file"))
    _lib_input.add_input(parser, "--scrape-config", decode=CONFIG_DOCUMENT,  # #3797
                         metavar="FILE",
                         help=i18n_text("Prometheus 設定檔，或含有它的 ConfigMap",
                                        "The Prometheus config, or a ConfigMap holding it"))
    parser.add_argument("--da-crdecode-binary", default=None, metavar="PATH",
                        help=i18n_text("da-crdecode 執行檔（預設：$DA_CRDECODE_BINARY，否則 PATH）",
                                       "The da-crdecode binary (default: $DA_CRDECODE_BINARY, else PATH)"))
    parser.add_argument("--da-read-binary", default=None, metavar="PATH",
                        help=i18n_text("da-read 執行檔（預設：$DA_READ_BINARY，否則 PATH）",
                                       "The da-read binary (default: $DA_READ_BINARY, else PATH)"))
    parser.add_argument("--tenant-label", default=DEFAULT_TENANT_LABEL, metavar="NAME",
                        help=i18n_text(f"現有設定用哪個 label 分辨租戶（預設：{DEFAULT_TENANT_LABEL}）",
                                       "The label your configs use to tell tenants apart "
                                       f"(default: {DEFAULT_TENANT_LABEL})"))
    parser.add_argument("--share-rules", action="store_true",
                        help=i18n_text(
                            "把各租戶相同的告警規則合成一套共用規則，閾值移到 conf.d，"
                            f"要搭配 --rule-files 與 --tenant-label {_rule_share.LABEL}",
                            "Turn the alert rules every tenant has a copy of into one shared set, "
                            "with the thresholds in conf.d. Needs --rule-files and "
                            f"--tenant-label {_rule_share.LABEL}"))
    _lib_input.add_input(parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
                         empty=_lib_input.EMPTY_REFUSED, metavar="DIR",
                         help=i18n_text(
                             "conf.d 目錄，--share-rules 用來查 namespace 屬於哪個租戶，"
                             "兩者不同名就要給（預設：同名）",
                             "The conf.d directory, where --share-rules looks up whose a "
                             "namespace is; needed when its name is not the tenant ID "
                             "(default: the same name)"))
    add_keep_arg(parser)
    parser.add_argument("--drop", action="append", default=[], metavar="NAMESPACE[/ALERT]",
                        help=i18n_text(
                            "-o 上次共用、這次的規則裡已經沒有的告警，確定要結束時才給，可重複給；"
                            "namespace 寫 * 代表全部",
                            "End an alert that the shared rules in -o have and these rules do not; "
                            "repeatable. NAMESPACE * is every one"))
    parser.add_argument("-o", "--output-dir", default="onboard_output", type=output_dir_type(),
                        metavar="DIR",
                        help=i18n_text("輸出目錄（預設：onboard_output）",
                                       "Output directory (default: onboard_output)"))
    parser.add_argument("--dry-run", action="store_true",
                        help=i18n_text("只印出摘要，不寫檔",
                                       "Print the summary only, write no files"))
    add_json_arg(parser, i18n_text(
        "把報告以 JSON 印到標準輸出；其他檔照寫，但不寫 onboard-hints.json",
        "Print the report as JSON on standard output; other files are still written, "
        "except onboard-hints.json"))

    args = parser.parse_args()

    # ⛔ `is not None`: '' is given (an unset variable), and its declaration
    # refuses it — it used to skip the phase in silence.
    if (args.alertmanager_config is None and args.rule_files is None
            and args.scrape_config is None):
        # --json: stdout is the document's alone (#3115); the help is prose.
        parser.print_help(sys.stderr if args.json else None)
        print("\nERROR: At least one phase input is required.", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    wrong = (
        "--config-dir is read by --share-rules only"
        if args.config_dir is not None and not args.share_rules else
        "--keep and --drop are read by --share-rules only"
        if (args.keep is not None or args.drop) and not args.share_rules else
        None if not args.share_rules else
        "--share-rules needs --rule-files" if args.rule_files is None else
        f"--share-rules needs --tenant-label {_rule_share.LABEL}: the scrape writes that label, "
        "so no application can name another tenant (ADR-112)"
        if args.tenant_label != _rule_share.LABEL else
        "--share-rules and --alertmanager-config both write tenant files: run them apart, each "
        "with its own -o" if args.alertmanager_config is not None else None)
    if wrong:
        print(f"ERROR: {wrong}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    # #3392: judged before any phase runs or anything is written. #3797: the
    # two config files are declared documents, judged and read once here;
    # every phase reads the text, never the file again.
    am_text = _lib_input.document(args, "alertmanager_config", lang="en")
    scrape_text = _lib_input.document(args, "scrape_config", lang="en")
    rule_files = _lib_input.selected(args, "rule_files", lang="en", exclude=args.exclude)

    phase1_results = None
    phase2_results = None
    phase3_results = None
    shared = None    # --share-rules' plan
    identity = None  # #4097: set whenever --scrape-config was read

    # Phase 1: Alertmanager
    # #1112: all phase progress lines go to stderr — stdout is reserved for the
    # one JSON document `--json` promises (and for the text summary otherwise).
    if am_text is not None:
        print(f"Phase 1: Analyzing Alertmanager config: {args.alertmanager_config}",
              file=sys.stderr)
        try:
            am_config = parse_alertmanager_config(
                args.alertmanager_config, args.tenant_label,
                crdecode_binary=args.da_crdecode_binary,
                da_read_binary=args.da_read_binary, text=am_text)
        except AlertmanagerConfigError as e:
            if e.refused_by_reader:
                # The file is there and a reader refused it: the same
                # "cannot read <file>" exit as an unreadable rule or scrape
                # file (#1654; `yaml_file_unreadable` under --json), with the
                # reader's own reason in the message.
                raise YamlFileError(args.alertmanager_config, e) from e
            print(f"ERROR: {safe_label(str(e))}", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)

        tenant_routings, summary = analyze_alertmanager(am_config, args.tenant_label)
        # ADR-202: every tenant here becomes a conf.d key and a file name, and
        # generate-routes refuses a conf.d that declares an invalid id in
        # every mode — so refuse it here, before anything is written (rc 2:
        # the input config cannot be onboarded as it is).
        invalid = sorted((t for t in tenant_routings if not is_valid_tenant_id(t)), key=str)
        if invalid:
            for t in invalid:
                print(f"ERROR: tenant id {safe_label(repr(t))} from the Alertmanager "
                      f"config is not a valid tenant id ({tenant_id_rule()[1]})",
                      file=sys.stderr)
            print(f"ERROR: {len(invalid)} invalid tenant id(s) — nothing was written; "
                  "rename the tenant label values (or map them) and re-run",
                  file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        phase1_results = (tenant_routings, summary)

        print(f"  Found {summary['tenant_routes']} tenant route(s) "
              f"(of {summary['total_routes']} total)", file=sys.stderr)
        for w in summary["warnings"]:
            print(f"  WARN: {w}", file=sys.stderr)
        for s in summary["skipped_routes"]:
            print(f"  SKIP: receiver='{s['receiver']}' — {s['reason']}",
                  file=sys.stderr)

    # Phase 2: Rule files
    if rule_files:
        print("Phase 2: Analyzing rule files: " + ", ".join(safe_label(t) for t in args.rule_files),
              file=sys.stderr)
        if not HAS_MIGRATE:
            print("  WARN: migrate_rule.py not available, Phase 2 will have limited analysis",
                  file=sys.stderr)

        sources, records = [], []
        try:
            candidates, recording_rules, summary = analyze_rule_files(
                rule_files, args.tenant_label, sources_out=sources,
                records_out=records if args.share_rules else None)
        except _lib_consumer_read.ConsumerReadError as e:
            # #3206: no da-read / da-crdecode to read the rule files
            # with; never another reading.
            print(f"ERROR: rule files: {safe_label(_lib_consumer_read.error_text(e))}",
                  file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        # #3901: the readers took the files by path — one gone or unreadable
        # since the judgement is a refusal naming it, before anything of
        # this phase is printed or written.
        _lib_input.confirm_read(rule_files, flag="--rule-files", lang="en")
        phase2_results = (candidates, recording_rules, summary)

        print(f"  Scanned {summary['files_scanned']} file(s), "
              f"{summary['total_rules']} rule(s) in {summary['total_groups']} group(s)",
              file=sys.stderr)
        print(f"  Alert rules: {summary['alert_rules']} "
              f"(parseable: {summary['parseable']}, unparseable: {summary['unparseable']})",
              file=sys.stderr)
        for line in alert_pattern_lines(summary["alert_patterns"], args.tenant_label):
            print(f"  {line}", file=sys.stderr)
        for line in _rule_checkup.lines(summary["checkup"]):
            print(f"  {safe_label(line)}", file=sys.stderr)
        print(f"  Recording rules: {summary['recording_rules']}", file=sys.stderr)
        for e in summary["errors"]:
            print(f"  ERROR: {e}", file=sys.stderr)
        if args.share_rules:
            shared = _share_or_die(args, sources, records, summary)
            for line in _rule_share.lines(shared):
                print(f"  {safe_label(line)}", file=sys.stderr)

    # Phase 3: Scrape config
    if scrape_text is not None:
        print(f"Phase 3: Analyzing scrape config: {args.scrape_config}", file=sys.stderr)
        try:
            prom_config = parse_prometheus_config(
                args.scrape_config, crdecode_binary=args.da_crdecode_binary,
                da_read_binary=args.da_read_binary, text=scrape_text)
        except PrometheusConfigError as e:
            if e.refused_by_reader:
                # As Phase 1: the file is there and Prometheus' loader (or
                # kubectl's reading of the ConfigMap) refused it.
                raise YamlFileError(args.scrape_config, e) from e
            print(f"ERROR: {safe_label(str(e))}", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        # The scrape jobs and the cluster identity come from the one parsed
        # document (#4097): the file is not read a second way.
        scrape_configs = scrape_configs_of(prom_config)
        identity = analyze_cluster_identity(prom_config)
        if not scrape_configs:
            print(f"  WARN: No scrape_configs found in: {args.scrape_config}",
                  file=sys.stderr)
        else:
            job_analyses, summary = analyze_scrape_configs(
                scrape_configs, args.tenant_label)
            phase3_results = (job_analyses, summary)

            print(f"  Found {summary['total_jobs']} job(s): "
                  f"{summary['with_tenant_mapping']} with tenant mapping, "
                  f"{summary['without_tenant_mapping']} without", file=sys.stderr)
            if summary["honor_labels_jobs"]:
                print("  WARN: honor_labels: true in "
                      + ", ".join(safe_label(j) for j in summary["honor_labels_jobs"])
                      + ": the application sets the labels, so it can name another "
                      f"'{safe_label(args.tenant_label)}'", file=sys.stderr)
        # Said whether or not the file has jobs. A finding like a job without
        # a tenant mapping: reported, the exit code unchanged.
        print("  " + {"set": "Cluster identity: ", "missing": "WARN: cluster identity: ",
                      "unknown": "NOTE: cluster identity: "}[identity["status"]]
              + safe_label(identity["detail"]), file=sys.stderr)
        tenant_problem = _lib_metric_sources.external_tenant_problem(
            config_external_labels(prom_config))
        if tenant_problem:
            print(f"  WARN: {safe_label(tenant_problem)}", file=sys.stderr)

    # Generate outputs. #1641: the phase writers exit on their own via the
    # _or_die sisters; the shared write_onboard_hints raises instead, so the
    # one handler for it is here — rc=2 + one line, not a traceback at rc=1.
    try:
        report = write_outputs(
            args.output_dir,
            phase1_results=phase1_results,
            phase2_results=phase2_results,
            phase3_results=phase3_results,
            dry_run=args.dry_run,
            json_output=args.json,
            cluster_identity=identity,
            shared=shared,
        )
    except OutputWriteError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Under --json the document is run()'s to write, with the rc below (#3216).
    if args.json:
        pass  # nothing printed here
    elif args.dry_run:
        print("\n--- DRY RUN SUMMARY ---")
        for phase, info in report["phases"].items():
            print(f"\n{phase}:")
            for k, v in info.items():
                if k != "summary":
                    print(f"  {k}: {v}")
        if "cluster_identity" in report:
            print(f"\ncluster_identity: {report['cluster_identity']['status']} — "
                  f"{safe_label(report['cluster_identity']['detail'])}")
    else:
        print(f"\nOutputs written to: {args.output_dir}")
        for f in report["files_written"]:
            print(f"  {f}")

    # #1654 re-review: Phase 2 isolates per rule file so EVERY unreadable one
    # is named in a single run and the readable ones still feed the plan —
    # but a run that could not read an input is a caller error (the
    # cli-reference `onboard` row says 2), not a success with a thinner plan.
    # Measured before this: an all-bad rule set exited 0 and wrote a
    # header-only migration-plan.csv. Outputs are written first (above) so
    # the operator keeps what the readable files yielded; the rc comes last.
    # Under --json the document already carries
    # `phases.phase2.summary.errors[]`.
    rule_errors = phase2_results[2]["errors"] if phase2_results else []
    if rule_errors:
        print(f"ERROR: {len(rule_errors)} rule file(s) could not be read: "
              + "; ".join(safe_label(e) for e in rule_errors), file=sys.stderr)
        status = EXIT_CALLER_ERROR
    else:
        # Exit code: 0 if at least one phase produced results
        has_results = any(report["phases"].values())
        status = EXIT_OK if has_results else EXIT_VIOLATION
    if args.json:
        # #3617: the rule files not read are named; the phases' results are
        # the partial answer.
        # The parts: each rule file scanned, and every other phase that ran
        # (all rule files unread and no other phase: rc 2, stdout empty).
        scanned = phase2_results[2].get("files_scanned", len(rule_errors)) if phase2_results else 0
        return Report(report, status,  # #3216: run() encodes it
                      unanswered=[str(e) for e in rule_errors] or None,
                      of=max(scanned, len(rule_errors)) + sum(
                          1 for name, v in report["phases"].items() if v and name != "phase2"))
    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
