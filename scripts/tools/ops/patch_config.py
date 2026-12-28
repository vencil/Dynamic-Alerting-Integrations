#!/usr/bin/env python3
"""patch_config.py — Patch one tenant's threshold in a local conf.d.

⚠️ #4477 (ADR-207 §Decision item 8): this tool edits the conf.d tree in a checkout
(`--config-dir`), not the cluster. The change reaches the exporter the way
every other conf.d change does — committed, reviewed, assembled into the
ConfigMap(s) and deployed (docs/integration/gitops-deployment.md). The
live-cluster editor it replaces patched one ConfigMap: with ADR-207's
immutable shards there is no one ConfigMap to patch, and a cluster-side edit
is overwritten by the next deployment of the tree anyway.

The tenant's file is the one tenant file whose `tenants:` declares it, as
`da-guard parse-tree` reads the tree (ADR-203 §2, #2906; subdirectories
included). The new text is Go's too (ADR-203 §2: only Go writes conf.d):
the change goes to `da-guard write` as an edit of that file (a new
`<tenant>.yaml` at the root as a create when no file declares the tenant),
judged with the whole tree in place. Everything outside the change — other
keys, other tenants of the same file, comments, how each scalar is spelled —
stays as written; da-guard only re-lays the file out (2-space indentation,
one space before a trailing comment, blank lines may go). A threshold typed
here is written as a double-quoted string (`"50"`, `"70:critical"`,
`"disable"`), the spelling validate-config's yaml_quoting requires (#5235).
Only the value of a `_`-prefixed key keeps its type when it is canonical
decimal (`50`, `0.5`). A change da-guard refuses (it does
not hold on the file as written, or it would worsen the tree) writes
nothing — exit 2, `--json` reason `write_refused`. No usable da-guard
(`$DA_GUARD_BINARY`, then `$PATH`) is exit 2.

Usage: patch_config.py --config-dir DIR <tenant> <metric_key> <value>
       patch_config.py --config-dir DIR --diff [--json] <tenant> <metric_key> <value>

Three-state logic (for keys `_defaults.yaml` gives a value to, under `defaults:`):
  - Custom value:  patch_config.py --config-dir conf.d db-a mysql_connection_usage_percent 50
  - Default (delete key): ... db-a mysql_connection_usage_percent default
  - Disable:       ... db-a mysql_connection_usage_percent disable

  ⚠️ For a key `_defaults.yaml` only DECLARES (its `optional_overrides:` list)
  there is no platform value to fall back to, so `default` does not restore one
  — deleting the key means no value and no series at all (#1321).

Diff preview (terraform plan analogy):
  - patch_config.py --config-dir conf.d --diff db-a mysql_connection_usage_percent 50
  Shows the file, the value to be written and whether apply would write
  anything, without writing (`da-guard write --dry-run`). It does not show
  the value in effect now: that is the exporter's to tell (#1950).

Dimensional metrics (Phase 2B):
  - ... db-a 'redis_connected_clients{instance="redis-orders:6379"}' 500
  Note: Shell quoting is important — wrap the metric key in single quotes.
  Every label must be declared for its base (the part before `{`) under
  the root _defaults.yaml `dimensions:`; otherwise the key serves no row
  (ADR-205 §11) and da-guard refuses the write.
"""
import argparse
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, CallerError, Report)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_confedit  # noqa: E402  (ADR-203 §2, #3206: Go writes the file's text)
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_confd import printable_name  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
import _lib_input  # noqa: E402  (--config-dir is a declared conf.d)
import _lib_parse_cache  # noqa: E402  (ADR-203 §2, #2906: parse-tree's selection)
import _lib_parse_tree  # noqa: E402
from _threshold_alerts import alerts_for_key  # noqa: E402
from _lib_validation import is_valid_tenant_id, tenant_id_rule  # noqa: E402  (ADR-202)

HELP_EPILOG = """\
where the change goes: the tenant's file in --config-dir, as a checkout of
  the conf.d repository. Review it (`git diff`), commit, and deploy the tree
  the way it is deployed (docs/integration/gitops-deployment.md: assembled into
  the ConfigMap shards by CI or `make configmap-assemble`). Nothing is sent to
  a cluster: this tool needs no kubectl and no credentials.
which file: the one tenant file whose `tenants:` declares <tenant>
  (subdirectories included). Two files declaring it, or a file da-guard cannot
  read that may declare it: refused, nothing written. No file declaring it:
  `<tenant>.yaml` is created at the root (`default` then changes nothing).
exit codes: 0 written, or nothing to change (`--json` status `no-op`), or
  the --diff preview; 2 caller error: the tree or the change refused by
  da-guard, or no usable da-guard — nothing written, except a write that
  stopped half-way (`partial_write`) or a report that could not be printed
  after the write: check `git diff`.
"""


class PatchRefused(CallerError):
    """The change cannot be written as asked; nothing was written."""
    reason = "write_refused"


def _is_null(node):
    return _lib_parse_tree.is_scalar(node) and node["tag"] == "!!null"


def _is_mapping(node):
    return isinstance(node, dict) and not _lib_parse_tree.is_scalar(node)


def _mapping_or_null(node):
    return node is None or _is_null(node) or _is_mapping(node)


def _entries(node):
    """{key text: value node} of a mapping node, {} for any other node."""
    return dict(node) if _is_mapping(node) else {}


def _is_default(value):
    return str(value).lower() == "default"



def _edit_ops(old_tenants, tenant, metric_key, value, value_node):
    """The `da-guard write` operations of this change, from the key as
    parse-tree reads it (*old_tenants*: its `tenants:` node, None when
    absent). An emptied block is kept (it still declares the tenant); a null
    `tenants:` or tenant block becomes a mapping."""
    path = ["tenants", tenant, metric_key]
    if _is_default(value):
        return [_lib_confedit.unset_op(path)]
    m = _lib_confedit.map_value
    if old_tenants is not None and _is_null(old_tenants):
        return [_lib_confedit.set_op(["tenants"], m(
            [(tenant, m([(metric_key, value_node)]))]))]
    block = _entries(old_tenants).get(tenant)
    if block is not None and _is_null(block):
        return [_lib_confedit.set_op(["tenants", tenant], m([(metric_key, value_node)]))]
    ops = [_lib_confedit.ensure_map_op(["tenants", tenant])]
    current = _entries(block).get(metric_key)
    if (_lib_parse_tree.is_scalar(current) and not _is_null(current)
            and current["text"] == str(value)):
        # The value typed is the one written (`cpu: '50'`, typed `50`): the
        # node is left as it is — its type (a string stays a string) and its
        # spelling (`'50'`, `050`) — so the edit is a no-op, not a change of
        # type; da-guard still judges the key in place (`unchanged`, or a
        # refusal when validation names it). A null (`cpu: null`) is no
        # text: typing `null` writes the string, so it is a change.
        return ops
    return ops + [_lib_confedit.set_op(path, value_node)]



def find_affected_alerts(metric_key):
    """Alert names that read ``metric_key`` in the rule packs.

    [] when no rule-pack alert reads the key; None when the rule packs could
    not be read — none found, a pack Prometheus' rule loader refuses, or no
    da-read (stderr says which) — never a pattern guessed from the key's
    spelling, which named no real alert (``*MysqlConnections*`` for what the
    pack calls ``MariaDBHighConnections``).
    """
    if is_reserved_key(metric_key):
        # The lookup indexes threshold keys only (tenant:alert_threshold:<key>);
        # a reserved key such as `_silent_mode` reaches alerts through its own
        # metric, so "none" would be wrong — it is not looked up at all.
        return None
    alerts = alerts_for_key(metric_key)
    return None if alerts is None else list(alerts)


def is_reserved_key(metric_key):
    """A `_`-prefixed key (`_silent_mode`, `_routing`, …): not a threshold."""
    return str(metric_key).startswith("_")


CURRENT_VALUE_NOTE = "Current value: not read by this tool (#1950); check the exporter."


def tenant_file(config_dir, tenant):
    """The one tenant file of *config_dir* (root-relative, '/') declaring
    *tenant*, or None when none does. Refused (CallerError): two or more
    declare it, or a path parse-tree cannot read may (the tenant set is
    unknown)."""
    declared, unknown = _lib_parse_cache.declared_tenants(
        _lib_parse_cache.reader_for(config_dir))
    shown = printable_name(tenant)
    files = declared.get(tenant, [])
    if len(files) > 1:
        raise CallerError(
            f"tenant '{shown}' is declared in {len(files)} files "
            f"({', '.join(printable_name(f) for f in files)}) — threshold-exporter rejects "
            "such a tree; keep the tenant in one file; nothing was written",
            reason="tenant_declared_twice")
    # Unknown paths refuse even when one file is found: any of them may
    # declare the tenant too, so that file is not known to be the only one.
    if unknown:
        raise CallerError(
            f"cannot tell which file declares tenant '{shown}': da-guard parse-tree cannot "
            f"read {len(unknown)} path(s) that are or may hide a tenant file: " + "; ".join(
                f"{printable_name(u.file)} ({printable_name(u.kind)})" for u in unknown)
            + "; nothing was written", reason="tree_unreadable")
    return files[0] if files else None


def new_file_name(tenant):
    """The file created for a tenant no file declares: `<tenant>.yaml` at
    the root, refused unless the tenant is a valid tenant id (ADR-202: the
    route generator refuses any other, and the name could hold a space, a
    newline or a path) and Go classes that name a tenant file."""
    if not is_valid_tenant_id(tenant):
        raise PatchRefused(
            f"no file declares tenant '{printable_name(tenant)}', and it is not a valid "
            f"tenant id ({tenant_id_rule()[1]}), so patch-config does not create a file "
            "for it. Check the spelling, or create the tenant first (da-tools scaffold)")
    rel = f"{tenant}.yaml"
    entry = (None if "/" in rel or "\0" in rel
             else _lib_parse_tree.classify_names([rel]).get(rel))
    if entry is None or entry.cls != "tenant":
        raise PatchRefused(
            f"no file declares tenant '{printable_name(tenant)}', and patch-config does not "
            f"create {printable_name(rel)}: it creates only a root file whose name "
            "threshold-exporter reads as a tenant file (not dot-hidden or `_`-prefixed). "
            "Create the tenant's file first (da-tools scaffold)")
    return rel


def value_to_write(metric_key, value):
    """The typed value written for *metric_key*: a threshold is a string in
    conf.d (`yaml_quoting` refuses a bare number), a reserved key's number is
    a number."""
    text = str(value)
    return (_lib_confedit.cli_value(text) if is_reserved_key(metric_key)
            else _lib_confedit.str_value(text))


def plan(config_dir, tenant, metric_key, value):
    """``(rel, entry)``: the file the change goes to and the `da-guard
    write` entry making it (an edit, or a create of a new file), or
    ``(None, None)`` when there is nothing to write (`default` for a tenant
    no file declares)."""
    rel = tenant_file(config_dir, tenant)
    value_node = value_to_write(metric_key, value)
    if rel is None:
        if _is_default(value):
            return None, None
        rel = new_file_name(tenant)
        m = _lib_confedit.map_value
        return rel, _lib_confedit.create_entry(
            rel, m([("tenants", m([(tenant, m([(metric_key, value_node)]))]))]))
    root = _lib_parse_cache.reader_for(config_dir).node(rel)
    old_tenants = _entries(root).get("tenants")
    if not _mapping_or_null(old_tenants):
        raise PatchRefused(f"{printable_name(rel)}: `tenants:` is not a YAML mapping; "
                           "refusing to overwrite it")
    block = _entries(old_tenants).get(tenant)
    if not _mapping_or_null(block):
        raise PatchRefused(f"tenant '{printable_name(tenant)}' in {printable_name(rel)} is not "
                           "a mapping of metric keys; refusing to overwrite it")
    return rel, _lib_confedit.edit_entry(
        rel, _edit_ops(old_tenants, tenant, metric_key, value, value_node))


def write(config_dir, entry, dry_run):
    """`da-guard write` of *entry*: True when it changes (or, dry run,
    would change) the file. Refused or not taken: PatchRefused, nothing
    written."""
    try:
        [result] = _lib_confedit.write_all(config_dir, [entry], dry_run=dry_run)
    except _lib_confedit.TreeWorsened as exc:
        raise PatchRefused(f"da-guard write refused the change: it would worsen the tree: "
                           f"{exc}; nothing was written") from None
    except _lib_confedit.EditsRefused as exc:
        raise PatchRefused(f"da-guard write refused the change: {exc}; nothing was "
                           "written") from None
    except _lib_confedit.EditError as exc:
        raise PatchRefused(f"da-guard write did not take the change: {exc}; nothing was "
                           "written") from None
    except _lib_confedit.PartialWrite as exc:
        raise CallerError(f"the write of {printable_name(entry['path'])} stopped part-way: "
                          f"{exc.cause}; it may have been written — check it with git diff",
                          reason="partial_write") from None
    return result["status"] != _lib_confedit.UNCHANGED


def _state(value, metric_key=""):
    if _is_default(value):
        # Only what is written; what applies once the key is gone is the
        # exporter's to say, not this tool's.
        return {"value": None, "state": "key removed"}
    if str(value).lower() in ("disable", "disabled", "off", "false"):
        return {"value": value, "state": "disabled"}
    if is_reserved_key(metric_key):
        return {"value": value, "state": f"set: {value}"}
    return {"value": value, "state": f"custom: {value}"}


def patch(config_dir, tenant, metric_key, value, dry_run):
    """The change, made (or, *dry_run*, previewed): the --json document."""
    rel, entry = plan(config_dir, tenant, metric_key, value)
    changed = entry is not None and write(config_dir, entry, dry_run)
    return {
        "tenant": tenant, "metric_key": metric_key, "file": rel,
        "after": _state(value, metric_key), "changed": changed,
        "status": "dry_run" if dry_run else "applied" if changed else "no-op",
        "written": changed and not dry_run,
        "affected_alerts": find_affected_alerts(metric_key)}


CURRENT_VALUE_NOTE = "Current value: not read by this tool (#1950); check the exporter."


def print_result(doc):
    """The human-readable answer (stdout)."""
    print()
    print("=" * 55)
    print("  Config Change Preview (--diff)" if doc["status"] == "dry_run"
          else "  Config Change")
    print("=" * 55)
    print()
    print(f"  Tenant:   {printable_name(doc['tenant'])}")
    print(f"  Metric:   {printable_name(doc['metric_key'])}")
    print(f"  File:     {printable_name(doc['file']) if doc['file'] else '(none)'}")
    print()
    if not doc["changed"]:
        print("    No change: nothing " + ("would be " if doc["status"] == "dry_run" else "")
              + "written.")
    elif doc["status"] == "dry_run":
        print(f"  + After:  {doc['after']['state']}")
    else:
        print(f"  Written:  {doc['after']['state']}")
    print(f"  {CURRENT_VALUE_NOTE}")
    alerts = doc["affected_alerts"]
    print()
    if alerts is None and is_reserved_key(doc["metric_key"]):
        print("  Affected alerts: not looked up (a reserved key, not a threshold; "
              "this tool maps threshold keys to alerts only)")
    elif alerts is None:
        print("  Affected alerts: unknown (rule packs not read; stderr says why)")
    elif alerts:
        print(f"  Affected alerts: {', '.join(alerts)}")
    else:
        print("  Affected alerts: none (no rule-pack alert reads this key)")
    print()
    if doc["changed"] and doc["status"] == "dry_run":
        print("  To apply: remove --diff and re-run.")
    elif doc["written"]:
        print("  Next: review it (git diff), commit, and deploy the tree.")
    print()


def build_parser():
    """The CLI's argument parser."""
    parser = ToolArgumentParser(
        description=i18n_text(
            "改本機 conf.d 裡一個租戶的一個 key，不連叢集",
            "Change one key of one tenant in a local conf.d; nothing is sent to a cluster"),
        epilog=HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("tenant", help=i18n_text("租戶 ID", "Tenant ID"))
    parser.add_argument("metric_key", help=i18n_text(
        "要改的 key，例如 mysql_connection_usage_percent",
        "The key to change, e.g. mysql_connection_usage_percent"))
    parser.add_argument("value", help=i18n_text(
        "新的值；`default` 刪掉租戶自己寫的值，`disable` 停用這個告警",
        "The new value; `default` removes the tenant's own value, `disable` turns the alert off"))
    _lib_input.add_input(
        parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
        empty=_lib_input.EMPTY_REFUSED, required=True, metavar="DIR",
        help=i18n_text("conf.d 根目錄，含子目錄", "The conf.d root, subdirectories included"))
    parser.add_argument(
        "--diff", action="store_true",
        help=i18n_text("只預覽會改哪個檔、寫入什麼，不寫檔",
                       "Only preview which file would change and what would be written"))
    add_json_arg(parser, i18n_text("stdout 只印一份 JSON，其他訊息走 stderr",
                                   "Print one JSON document on stdout; everything else goes to stderr"))
    return parser


@_lib_parse_cache.exit_on_parse_tree_error
def main():
    """CLI entry point: the exit code, or under --json a ``Report``."""
    args = build_parser().parse_args()
    with _lib_parse_cache.session():  # one parse-tree document for the run
        [config_dir] = (str(r) for r in _lib_parse_cache.declared_trees(
            args, "config_dir", lang="en"))
        doc = patch(config_dir, args.tenant, args.metric_key, args.value, args.diff)
    if args.json:
        return Report(doc, EXIT_OK)
    print_result(doc)
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
