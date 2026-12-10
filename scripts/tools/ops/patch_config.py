#!/usr/bin/env python3
"""patch_config.py — Patch threshold-config ConfigMap for a specific tenant.

Supports both legacy (single config.yaml key) and multi-file (per-tenant YAML keys)
ConfigMap structures: a '_defaults' key (.yaml/.yml, any casing) means
multi-file, else 'config.yaml' means legacy. The tenant's key is the one whose
`tenants:` declares it.

The ConfigMap's keys are read by `da-guard parse-tree` (ADR-036 §2, #2906),
as the exporter mounts them — one flat directory: who declares the tenant,
what its block holds and whether a write changes anything are decided from
that. The new text of the key is Go's too (ADR-036 §2: only Go writes
conf.d; step 10b, #3206): the keys are laid out as files of a private
temporary directory, the change is sent to `da-guard write --dry-run` as an
edit (a new `<tenant>.yaml` as a create) on that copy, and the text it
answers is what the patch carries. Everything outside the change — other
keys, comments, how each scalar is spelled — stays as written; da-guard only
re-lays the key out (2-space indentation, one space before a trailing
comment, blank lines may go). A value typed here is written as a number only
when it is canonical decimal (`50`, `0.5`, or a float as `1.0e+22`); anything else as a double-quoted
string (`"70:critical"`, `"010"`, `"disable"`). A change da-guard refuses
(it does not hold on the key as written) or cannot take writes nothing —
exit 2, `--json` reason `write_refused` (a key parse-tree cannot read:
`configmap_shape`). No usable da-guard (`$DA_GUARD_BINARY`, then `$PATH`) is
exit 2, reason `da_guard_unavailable`.

Usage: patch_config.py <tenant> <metric_key> <value>
       patch_config.py --diff [--json] <tenant> <metric_key> <value>

Three-state logic (for keys `_defaults.yaml` gives a value to, under `defaults:`):
  - Custom value:  patch_config.py db-a mysql_connection_usage_percent 50
  - Default (delete key): patch_config.py db-a mysql_connection_usage_percent default
  - Disable:       patch_config.py db-a mysql_connection_usage_percent disable

  ⚠️ For a key `_defaults.yaml` only DECLARES (its `optional_overrides:` list)
  there is no platform value to fall back to, so `default` does not restore one
  — deleting the key means no value and no series at all (#1321).

Diff preview (terraform plan analogy):
  - patch_config.py --diff db-a mysql_connection_usage_percent 50
  Shows the value to be written and whether apply would write anything,
  without applying. It does not show the current value: that is the
  exporter's to tell, not this tool's (#1950).

Dimensional metrics (Phase 2B):
  - patch_config.py db-a 'redis_connected_clients{instance="redis-orders:6379"}' 500
  - patch_config.py db-a 'redis_evicted_keys_rate{instance="redis-cache:6379"}' disable
  Note: Shell quoting is important — wrap the metric key in single quotes.
  Every label must be declared for its base (the part before `{`) under
  the root _defaults.yaml `dimensions:`; otherwise the key serves no row
  (ADR-038 §11).

Apply is verified by the running exporter pods, then rolled back if it does
not hold (#1950 route E). The details, the exit codes and what this cannot
see are in `VERIFY_HELP` below (also printed by --help).
"""
import argparse
import contextlib
import hashlib
import re
import signal
import time
import sys
import json
import tempfile
import os

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, Report, note_stdout_failure)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_python import positive_seconds  # noqa: E402
import _lib_confedit  # noqa: E402  (ADR-036 §2, #3206: Go writes the key's text)
from _lib_consumer_read import binary_data_bytes  # noqa: E402  (#3461: the one binaryData decode)
import _lib_parse_cache  # noqa: E402  (ADR-036 §2, #2906: parse-tree's selection)
import _lib_parse_tree  # noqa: E402
import _lib_kubectl  # noqa: E402  (the one place that starts kubectl)
from _threshold_alerts import alerts_for_key  # noqa: E402

LEGACY_KEY = "config.yaml"

# Where the ConfigMap and the exporter pods are, by default. The chart puts
# every resource in the release namespace (issue 1425), so NAMESPACE is the
# documented install namespace (helm/threshold-exporter/README.md `-n`), not a
# chart constant; CONFIGMAP is the chart's default name, which
# `thresholdConfig.existingConfigMap` replaces. Both are only the defaults of
# --namespace / --configmap; the pod label and port name are taken from the
# chart templates. tests/ops/test_patch_config_verify.py pins all of them.
NAMESPACE = "monitoring"
CONFIGMAP = "threshold-config"

# The ConfigMap this run reads and patches: --namespace / --configmap, set
# once in main() before any kubectl call. Module state because the three
# kubectl call sites sit in helpers several frames below main().
_CM_NS = NAMESPACE
_CM_NAME = CONFIGMAP
EXPORTER_SELECTOR = "app=threshold-exporter"
EXPORTER_PORT = "http"
RELOAD_TIMEOUT_S = 120.0
POLL_INTERVAL_S = 2.0

# Exit codes of apply (sanctioned >= 3 extension, see _lib_exitcodes.py).
EXIT_VERIFY_FAILED = EXIT_VIOLATION  # the exporter shows another change; rolled back
EXIT_RELOAD_TIMEOUT = 3        # no reload seen on every pod in time; rolled back
EXIT_EXPORTER_UNREACHABLE = 4  # no pod / a pod could not be read
EXIT_ROLLBACK_FAILED = 5       # the rollback patch itself failed
EXIT_ABORTED_ROLLED_BACK = 6   # interrupt / unexpected error after the write; rolled back
EXIT_STATE_UNKNOWN = 7         # what the ConfigMap holds cannot be told

# Rollback attempts when only other keys changed under it (see `_send_rollback`).
ROLLBACK_CONFLICT_ATTEMPTS = 3

# Upper bound on a threshold key's `user_*` changes (see `verify_pod`).
THRESHOLD_KEY_MAX_CHANGES = 4

# The exporter's machine-read identity of the config it serves (#2069; see
# components/threshold-exporter/app/config_identity.go). An exporter older
# than that answers 404 and is verified the older way.
IDENTITY_PATH = "api/v1/config/identity"
IDENTITY_SCHEMA = 1
# identity -> /metrics -> identity reads before a /metrics read counts as the
# served config's (see `Exporter.consistent`).
CONSISTENT_READ_ATTEMPTS = 5

VERIFY_HELP = f"""\
apply (no --diff) is verified by every exporter pod before it succeeds:
  1. the new bytes of the one ConfigMap key equal the old ones -> no-op, exit 0,
     nothing is written or waited for.
  2. list the Running, not-terminating pods (--exporter-selector in
     --exporter-namespace) and read, via `kubectl get --raw
     .../pods/<pod>:<port>/proxy/...` (GET only), each pod's
     /api/v1/config/identity (config_hash: which bytes it serves;
     parse_failed: the keys whose bytes it could not parse), then
     its /metrics, then its identity again.
  3. kubectl patch, conditional on the ConfigMap's resourceVersion as read
     (changed since -> nothing is written, exit {EXIT_CALLER_ERROR}: re-run; if the call fails
     otherwise, the ConfigMap is re-read to tell whether it landed). From
     the ConfigMap as written (computed before the patch is sent: a da-guard
     that cannot answer stops the run with nothing written), the config_hash a
     pod serving exactly that version reports: `da-guard parse-tree` over its
     keys written out as files, as kubelet mounts them — the exporter's own
     walk identity, file names included; for a pod in single-file mode, the
     SHA-256 of {LEGACY_KEY}. A ConfigMap mounted with `items:` that rename
     keys is not what the exporter walks, and never verifies. Poll each pod's identity until it reports that hash;
     --reload-timeout is the deadline that ends the wait, checked between
     polling passes. /metrics is then read between two identity reads and
     kept only if both show the same install (same config_hash and
     last_reload); otherwise it is read again, at most {CONSISTENT_READ_ATTEMPTS} times, then
     it counts as a timeout.
  4. on each pod, compare every `user_*` series (name + labels -> value) with 2.
     Any change on a series whose `tenant` is not <tenant> fails. For a key
     not starting with `_`, more than {THRESHOLD_KEY_MAX_CHANGES} changed series of <tenant> fails
     (unless <tenant> had none before: a new tenant). For a `_` key,
     <tenant>'s own series are not judged, only listed (stderr / --json).
     parse_failed after the write fails if it holds the patched key, or
     another key it did not hold in 2; another key it already held in 2 is
     only a warning. Finally the ConfigMap must still be at the version the
     write produced: if anyone wrote it meanwhile -> fails.
  5. any failure in 3-4, Ctrl-C / SIGTERM or any other error from the write
     call on -> the old bytes are patched back (the key is removed if it did
     not exist) unless the ConfigMap is seen to hold the old bytes, or cannot
     be told apart after a failed write call; pods that reloaded are waited
     for once more (best effort); status and exit code follow what the
     ConfigMap then holds. The rollback is conditional on the version the
     write produced: if only other keys changed, it is retried on the fresh
     version a bounded number of times; if another writer changed the patched
     key itself, it is not rolled back (exit {EXIT_STATE_UNKNOWN}).
older exporters: a pod that answers /api/v1/config/identity with 404 predates
  it; it is named on stderr, marked `"identity": "unavailable (404)"` in
  --json (otherwise "checked"), and verified the older way: 2 reads its
  /api/v1/config `Last reload` and /metrics; 3 waits until `Last reload`
  differs from 2 (one-second resolution, pod clock against pod clock), which
  any reload satisfies - including one of an earlier write's bytes, or none
  seen when it falls in the same second as the previous reload; 4 judges
  parse failures by da_config_parse_failure_total{{file_basename}}: a rise for
  a basename that was absent or 0 before, or for the patched key, fails; a
  rise on another already-failing basename is only a warning. So there a
  write that FIXES a key the exporter could not parse wrongly fails (its
  counter keeps rising until the reload). Any other error reading the
  identity is treated as unreachable.
signals: from the write on, Ctrl-C / SIGTERM is acted on before the next
  exporter call; from the rollback on they are ignored until the process
  ends. SIGKILL cannot be handled: the ConfigMap may stay at the new bytes
  and no document is printed.
exit codes: 0 ok or no-op; {EXIT_VERIFY_FAILED} verification failed, rolled back;
  {EXIT_CALLER_ERROR} caller error, nothing written (also: the change refused by
  `da-guard write`, or no usable da-guard); {EXIT_RELOAD_TIMEOUT} not served in time, rolled back;
  {EXIT_EXPORTER_UNREACHABLE} exporter unreachable (before the write: nothing written; after: rolled
  back); {EXIT_ROLLBACK_FAILED} rollback failed - the ConfigMap may still hold the new bytes;
  {EXIT_ABORTED_ROLLED_BACK} interrupted or an unexpected error after the write, rolled back;
  {EXIT_STATE_UNKNOWN} what the ConfigMap holds cannot be told (not readable, or neither
  version), or another writer changed the patched key after this write (not
  rolled back) - check it by hand. Ctrl-C / SIGTERM before the write ends
  as it normally would.
needs: list pods, get pods/proxy in the exporter namespace (besides get/patch
  on the ConfigMap).
what success proves: every pod listed in 2 serves the whole ConfigMap at the
  version this write produced, byte for byte, and did not leave the patched
  key out as unparseable (older exporters: only that each pod reloaded).
what it does not prove - whether those bytes do what was meant (#1950 route
  E residuals): a value the exporter accepts but does not use as written
  (e.g. a non-numeric value falling back to the default, an unknown key
  ignored); a future `expires:` in the same key rewritten so it no longer
  parses (fail-open) looks identical in /metrics before and after; a change
  of <tenant>'s other series within the bound above; under a `_` key, any
  change of <tenant>'s own series (a wrong `_profile` that drops its
  thresholds is listed, not rolled back).
not seen: a pod that starts after step 2. The legacy `-config` single-file
  mode never installs a file that does not parse, so that only ever ends as a
  timeout.
wrongly failed: another tenant's `expires:` passing while apply waits (its
  series change) - retry.
"""


class ConfigMapShapeError(Exception):
    """The ConfigMap cannot be read unambiguously; refused instead of guessed."""


class _Unparseable(ConfigMapShapeError):
    """Locating skips a key whose read raises this."""


class KubectlError(_lib_kubectl.KubectlError):
    """kubectl could not be run, failed, or printed something that is not
    JSON. ``stderr`` is kubectl's whole stderr when it exited non-zero."""


#: How long one kubectl call may take.
KUBECTL_TIMEOUT_S = 60


def run_cmd(cmd):
    """kubectl's stdout (stripped) once it answered with rc 0, else
    KubectlError. *cmd* is ``["kubectl", <verb>, *args]``; kubectl is
    started by ``_lib_kubectl.kubectl_run``, the one place that starts it
    (#4640). The error's message is kubectl's own words made printable —
    client-go's log lines dropped, control characters replaced
    (``kubectl_message``) — led by the kind of no-answer
    (``environment_failure``) when the cluster gave none; ``stderr`` keeps
    the whole stderr."""
    if not isinstance(cmd, (list, tuple)) or len(cmd) < 2 or cmd[0] != "kubectl":
        raise ValueError(f"run_cmd runs kubectl: {cmd!r}")
    what = "`" + " ".join(cmd) + "`"
    try:
        proc = _lib_kubectl.kubectl_run(cmd[1], cmd[2:], timeout=KUBECTL_TIMEOUT_S,
                                        what=what)
    except _lib_kubectl.KubectlError as exc:
        raise KubectlError(str(exc)) from exc
    if proc.returncode != 0:
        raise kubectl_failed(cmd, proc.returncode, proc.stderr)
    return proc.stdout.strip()


def kubectl_failed(cmd, returncode, stderr):
    """The KubectlError for *cmd* exiting *returncode* with *stderr* (see
    `run_cmd`). A `get` is a read: an unreachable cluster changed nothing."""
    what = "`" + " ".join(cmd) + "`"
    kind = _lib_kubectl.environment_failure(stderr)
    lead = (": " + _lib_kubectl.environment_failure_text(kind, write=cmd[1] != "get")
            if kind else "")
    said = _lib_kubectl.kubectl_message(stderr) or "no message on stderr"
    error = KubectlError(f"{what} failed (exit {returncode}){lead}\n{said}")
    error.stderr = stderr
    return error


def _mountable(key):
    """Whether *key* can be a file of the mounted ConfigMap at all (a
    ConfigMap key never holds a `/` or a NUL and is not `.` / `..`); any
    other entry of malformed data is no file of the mount."""
    return (isinstance(key, str) and key not in ("", ".", "..")
            and "/" not in key and "\0" not in key)


def key_classes(keys):
    """{key: Go's class of that name} for every mountable one of *keys*: what
    the exporter's walk makes of a file of that name — `tenant`, `defaults`,
    `platform`, `hidden`, `not_config_name` — as `da-guard parse-tree
    --list-only --names` answers it (`_lib_parse_tree.classify_names`,
    memoised per name for the process). ⛔ ADR-036 §7 step 9 (#3206): this
    tool never classes a key with name predicates of its own. Raises
    ParseTreeError for no usable da-guard."""
    names = [k for k in keys if _mountable(k)]
    if not names:
        return {}
    return {k: e.cls for k, e in _lib_parse_tree.classify_names(names).items()}


def _cm_keys(cm_data):
    data = cm_data.get("data") if isinstance(cm_data, dict) else cm_data
    if not isinstance(data, (dict, type(None))):
        raise ConfigMapShapeError("threshold-config `data` is not a mapping.")
    return data or {}


class _WriteRefused(ConfigMapShapeError):
    """ADR-036 §2: `da-guard write` refused the change to the key, or
    could not take it (the message is da-guard's reason and words); nothing
    is written."""


class _ConfdView:
    """The ConfigMap's keys as the exporter mounts them — one flat directory
    of files — read by `da-guard parse-tree` (ADR-036 §2, #2906): which keys
    a reader selects and each one's content as yaml.v3 reads it. Every
    decision of this tool (who declares a tenant, what its block holds,
    whether a write changes anything) is taken from this, and the text of a
    rewrite is `da-guard write`'s on this same directory (`_patch_carrier`)."""

    def __init__(self, data):
        # Two keys that differ only in case are two files in the exporter's
        # mount but one file in a temporary directory on a case-insensitive
        # filesystem (macOS, Windows): one would overwrite the other and
        # parse-tree would read a ConfigMap that does not exist. Refused.
        folded = {}
        for key in data:
            if isinstance(key, str):
                folded.setdefault(key.casefold(), []).append(key)
        twins = sorted(sorted(ks) for ks in folded.values() if len(ks) > 1)
        if twins:
            raise ConfigMapShapeError(
                "threshold-config has keys that differ only in case ("
                + "; ".join(", ".join(ks) for ks in twins)
                + "); this tool reads the keys as files, and on a "
                "case-insensitive filesystem they would be one file — rename "
                "one of them.")
        self._tmp = _lib_parse_tree.scratch_dir("patch-config-")
        self.root = self._tmp.name
        for key, text in data.items():
            if not _mountable(key):
                continue  # not a ConfigMap key; the mount has no such file
            path = os.path.join(self.root, key)
            try:
                with open(path, "wb") as fh:
                    # A value that is not a string (malformed data) fails here,
                    # as an unexpected error — never read as an empty key.
                    fh.write(("" if text is None else text).encode(
                        "utf-8", "surrogateescape"))
                os.chmod(path, 0o600)
            except OSError as e:  # #4492: a full disk, a file-size limit
                raise _lib_parse_tree.scratch_failed(
                    _lib_parse_tree.SUBCOMMAND, "write the ConfigMap's keys out", e) from e
        self.tree = _lib_parse_tree.load(self.root, None, PARSE_TREE_TIMEOUT_S)

    def node(self, key):
        """The key's content (parse-tree nodes), None when no reader reads it.
        Raises _Unparseable when parse-tree cannot read it."""
        try:
            return self.tree.node(key)
        except _lib_parse_tree.FileUnreadable as exc:
            raise _Unparseable(f"{key} cannot be read (da-guard parse-tree: "
                               f"{exc.kind}: {exc.message}).") from None
        except KeyError:
            return None


#: The views of the ConfigMaps this run has read, by content.
_VIEWS = {}
PARSE_TREE_TIMEOUT_S = 120


def _view(cm_data):
    data = _cm_keys(cm_data)
    fp = hashlib.sha256(json.dumps(
        sorted((str(k), v if isinstance(v, str) else None) for k, v in data.items()),
        ensure_ascii=False).encode("utf-8", "surrogateescape")).hexdigest()
    view = _VIEWS.get(fp)
    if view is None:
        view = _VIEWS[fp] = _ConfdView(data)
    return view


def _is_null(node):
    return _lib_parse_tree.is_scalar(node) and node["tag"] == "!!null"


def _is_mapping(node):
    return isinstance(node, dict) and not _lib_parse_tree.is_scalar(node)


def _mapping_or_null(node):
    return node is None or _is_null(node) or _is_mapping(node)


def _entries(node):
    """{key text: value node} of a mapping node, {} for any other node."""
    return dict(node) if _is_mapping(node) else {}


def _text(node):
    """Source text of a scalar (None for null and for a collection)."""
    if _lib_parse_tree.is_scalar(node):
        return None if _is_null(node) else node["text"]
    return None


def find_defaults_key(data):
    """The `_defaults` key in any casing / either spelling (Go's class
    `defaults`, `key_classes`), or None; two such keys → refused."""
    hits = sorted(k for k, cls in key_classes(data).items() if cls == "defaults")
    if len(hits) > 1:
        raise ConfigMapShapeError(
            f"threshold-config has {len(hits)} keys that are all the platform "
            f"defaults file ({', '.join(hits)}); keep exactly one.")
    return hits[0] if hits else None


def detect_mode(cm_data):
    """'multi-file' if a `_defaults` key exists, 'legacy' if only `config.yaml`
    does. Refused: neither."""
    data = _cm_keys(cm_data)
    if find_defaults_key(data) is not None:
        return "multi-file"
    if LEGACY_KEY in data:
        return "legacy"
    raise ConfigMapShapeError(
        "threshold-config has neither a _defaults.yaml/.yml key (multi-file "
        f"layout) nor a {LEGACY_KEY} key (legacy layout); refusing to guess "
        f"its schema. Keys present: {sorted(data) or '(none)'}")


def is_carrier_candidate(key):
    """Whether *key* is a name this tool may create as a tenant key: Go's
    class `tenant` (a config file name, not dot-hidden, not `_`-prefixed)."""
    return key_classes([key]).get(key) == "tenant"


def tenant_declarations(cm_data, skipped=None):
    """tenant id → set of keys whose `tenants:` declares it, as `da-guard
    parse-tree` reads the ConfigMap (ADR-036 §2): only the keys a reader
    selects that are not `_`-prefixed, keyed by each tenant key's source
    text. A key parse-tree cannot read is refused, or — given a `skipped`
    list — declares nothing and is added to it."""
    view = _view(cm_data)
    declared = {}
    for key in _lib_parse_cache.tenant_files(view.tree):
        try:
            root = view.node(key)
        except _Unparseable as exc:
            if skipped is None:
                raise
            skipped.append(str(exc))
            continue
        for tenant in _entries(_entries(root).get("tenants")):
            declared.setdefault(tenant, set()).add(key)
    return declared


def locate_tenant_key(cm_data, tenant):
    """The ONE key declaring `tenant`, or None; refused if two keys declare it,
    or if none does and a key could not be read."""
    skipped = []
    keys = sorted(tenant_declarations(cm_data, skipped).get(tenant, ()))
    if len(keys) > 1:
        raise ConfigMapShapeError(
            f"tenant '{tenant}' is declared by {len(keys)} threshold-config "
            f"keys: {', '.join(keys)}. Decide which key owns the tenant and "
            f"remove it from the others before patching.")
    if not keys and skipped:
        raise ConfigMapShapeError(
            f"no readable threshold-config key declares tenant '{tenant}', "
            f"and it cannot be ruled out that one of these declares it: "
            f"{'; '.join(skipped)}")
    return keys[0] if keys else None


def tenant_block(cm_data, tenant):
    """(key, {metric: value node}) of the key declaring `tenant`, (None, {})
    if no key does. A null block is an empty one: still declared."""
    key = locate_tenant_key(cm_data, tenant)
    if key is None:
        return None, {}
    root = _view(cm_data).node(key)
    block = _entries(_entries(root)["tenants"])[tenant]
    if not _mapping_or_null(block):
        raise ConfigMapShapeError(
            f"tenant '{tenant}' in {key} is not a mapping of metric keys; "
            f"refusing to read or overwrite it.")
    return key, _entries(block)


def _is_default(value):
    return str(value).lower() == "default"


def _patch_carrier(cm_data, tenant, metric_key, value, create_key,
                   shared_key=None):
    """Patch the key declaring `tenant`. None = no-op: `default` for a tenant
    no key declares, or a change `da-guard write` finds leaves the key as it
    is. An emptied block is kept: it still declares the tenant. A key
    declaring more than one tenant is refused, except `shared_key`.

    ⛔ Whether anything changes is da-guard's to say, never a shortcut here:
    the key in place after the call must read back clean whether or not it
    changed, so a no-op on a key validation names is refused, not `None`."""
    key, _block = tenant_block(cm_data, tenant)
    if _is_default(value) and key is None:
        return None
    if key is None:
        key = create_key
        if not is_carrier_candidate(key):
            raise ConfigMapShapeError(
                f"patch-config does not create {key}: it only uses YAML keys "
                f"that are not dot-hidden or `_`-prefixed as tenant keys.")
    view = _view(cm_data)
    # The decisions are parse-tree's (ADR-036 §2): which tenants the key
    # declares, whether its `tenants:` is a mapping.
    exists = key in _cm_keys(cm_data)
    old_nodes = view.node(key) if exists else None
    if exists and old_nodes is None:
        raise ConfigMapShapeError(
            f"no reader reads {key} (da-guard parse-tree); patch-config does "
            f"not write it.")
    old_nodes = old_nodes if old_nodes is not None else {}
    old_tenants = old_nodes.get("tenants")
    if not _mapping_or_null(old_tenants):
        raise ConfigMapShapeError(
            f"{key} or its `tenants:` is not a YAML mapping; refusing to "
            f"overwrite it.")
    declared = set(_entries(old_tenants))
    if key != shared_key and len(declared | {tenant}) > 1:
        raise ConfigMapShapeError(
            f"{key} would declare tenants {sorted(declared | {tenant})}; "
            f"patch-config only writes a key that declares one. Edit {key} "
            f"by hand.")
    # The text is Go's (ADR-036 §2, #3206): the change goes to `da-guard
    # write --dry-run` as an edit on the view's directory (the keys as the
    # exporter mounts them), a new key as a create; the answered text is the
    # patch. A typed value is a number only when canonical decimal.
    value_node = _lib_confedit.cli_value(str(value))
    try:
        if not exists:
            content = _lib_confedit.map_value([("tenants", _lib_confedit.map_value(
                [(tenant, _lib_confedit.map_value([(metric_key, value_node)]))]))])
            doc = _lib_confedit.emit(view.root, key, content, dry_run=True,
                                     timeout=PARSE_TREE_TIMEOUT_S)
        else:
            doc = _lib_confedit.edit(
                view.root, key, _edit_ops(old_tenants, tenant, metric_key, value,
                                          value_node),
                dry_run=True, timeout=PARSE_TREE_TIMEOUT_S)
    except _lib_confedit.EditError as exc:
        raise _WriteRefused(str(exc)) from None
    if doc["status"] == _lib_confedit.UNCHANGED:
        return None
    return {"data": {key: doc["content"]}}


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


def patch_legacy(cm_data, tenant, metric_key, value):
    """Legacy mode: a tenant no key declares is added to 'config.yaml'."""
    return _patch_carrier(cm_data, tenant, metric_key, value, LEGACY_KEY,
                          shared_key=LEGACY_KEY)


def patch_multifile(cm_data, tenant, metric_key, value):
    """Multi-file mode: a tenant no key declares gets a new `<tenant>.yaml`."""
    return _patch_carrier(cm_data, tenant, metric_key, value,
                          create_key=f"{tenant}.yaml")


def find_affected_alerts(metric_key):
    """Alert names that read ``metric_key`` in the rule packs.

    [] when no rule-pack alert reads the key; None when the rule packs could
    not be read — none found, a pack Prometheus' rule loader refuses, or no
    da-read (stderr says which) — never a pattern guessed from the key's
    spelling, which named no real alert (``*MysqlConnections*`` for what the
    pack calls ``MariaDBHighConnections``).
    """
    alerts = alerts_for_key(metric_key)
    return None if alerts is None else list(alerts)


CURRENT_VALUE_NOTE = "Current value: not read by this tool (#1950); check the exporter."


def diff_preview(cm_data, mode, tenant, metric_key, value):
    """What apply would do, without doing it.

    `before` is None: the value in effect is not read here. Telling it for
    one key would mean redoing the exporter's key -> series mapping in
    Python, which #1950 ruled out; the exporter is where to look
    (CURRENT_VALUE_NOTE). `after` describes only the requested value, and
    `changed` is apply's own verdict (`build_patch`).
    """
    if _is_default(value):
        # Only what is written; what applies once the key is gone is the
        # exporter's to say, not this tool's.
        new_value, new_state = None, "key removed"
    elif str(value).lower() in ("disable", "disabled", "off", "false"):
        new_value, new_state = value, "disabled"
    else:
        new_value, new_state = value, f"custom: {value}"
    return {
        "tenant": tenant,
        "metric_key": metric_key,
        "configmap_mode": mode,
        "before": None,
        "after": {"value": new_value, "state": new_state},
        # The same patch apply would send: unchanged iff none.
        "changed": build_patch(cm_data, mode, tenant, metric_key,
                               value) is not None,
        "affected_alerts": find_affected_alerts(metric_key),
    }


def print_diff(diff):
    """Print human-readable diff preview."""
    print()
    print("=" * 55)
    print("  Config Change Preview (--diff)")
    print("=" * 55)
    print()
    print(f"  Tenant:   {diff['tenant']}")
    print(f"  Metric:   {diff['metric_key']}")
    print(f"  Mode:     {diff['configmap_mode']}")
    print()

    if diff["changed"]:
        print(f"  + After:  {diff['after']['state']}")
    else:
        print("    No change: apply would write nothing.")
    print(f"  {CURRENT_VALUE_NOTE}")

    alerts = diff["affected_alerts"]
    print()
    if alerts is None:
        print("  Affected alerts: unknown (rule packs not read; stderr says why)")
    elif alerts:
        print(f"  Affected alerts: {', '.join(alerts)}")
    else:
        print("  Affected alerts: none (no rule-pack alert reads this key)")

    print()
    if diff["changed"]:
        print("  To apply: remove --diff flag and re-run.")
    print()


def build_patch(cm_data, mode, tenant, metric_key, value):
    """The merge patch apply sends, or None for a no-op (`da-guard write`'s
    `unchanged`, `_patch_carrier`)."""
    patch = patch_legacy if mode == "legacy" else patch_multifile
    return patch(cm_data, tenant, metric_key, value)


# ---------------------------------------------------------------------------
# Post-write verification by the running exporter (#1950 route E)
# ---------------------------------------------------------------------------
class VerifyFailed(Exception):
    """An exporter pod shows a change other than the one allowed."""


class ConcurrentWrite(VerifyFailed):
    """The ConfigMap changed after our write, before verification ended."""


class ReloadTimeout(Exception):
    """Not every pod's `Last reload` moved within the timeout."""


class ExporterUnreachable(Exception):
    """No exporter pod, or one could not be read through pods/proxy."""


_SAMPLE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(.*)\})?\s+(\S+)(?:\s+-?\d+)?$")
_LABEL = re.compile(r'\s*([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"\s*,?')
PARSE_FAILURE = "da_config_parse_failure_total"


def parse_metrics(text):
    """({(name, labels): value text} of every `user_*` sample,
    {file_basename: float} of da_config_parse_failure_total), from the
    Prometheus text exposition format. An absent basename is 0."""
    series, failures = {}, {}
    for line in text.splitlines():
        if not (line.startswith("user_") or line.startswith(PARSE_FAILURE)):
            continue
        m = _SAMPLE.match(line.strip())
        if not m:
            raise ExporterUnreachable(f"cannot read the /metrics line {line!r}")
        name, body, value = m.groups()
        labels, pos = [], 0
        while body and pos < len(body):
            lm = _LABEL.match(body, pos)
            if not lm:
                raise ExporterUnreachable(
                    f"cannot read the labels of /metrics line {line!r}")
            labels.append(lm.groups())
            pos = lm.end()
        if name == PARSE_FAILURE:
            failures[dict(labels).get("file_basename", "")] = float(value)
        elif name.startswith("user_"):
            series[(name, tuple(sorted(labels)))] = value
    return series, failures


def _http_404(exc):
    """Whether a failed `kubectl get --raw` was the pod answering 404.

    kubectl prints a proxied response that is not an API Status object as
    `Error from server (NotFound): the server could not find the requested
    resource`; the apiserver's own NotFound (e.g. the pod is gone) carries
    a Status message naming the object instead, so it does not match."""
    answer = _lib_kubectl.cluster_answer(exc.stderr or str(exc)) or ""
    return answer.startswith("Error from server (NotFound): the server could "
                             "not find the requested resource")


# #4594: what a failed pods/proxy (or pod list) read most likely means, read
# off kubectl's stderr like `_http_404`, so the unreachable message says what
# to look at. No hint when nothing matches.
#
# The dial buckets are for the apiserver's own dial into the pod, which comes
# back as a server answer ("Error from server ...: error trying to reach
# service: dial tcp ...", or "... error dialing backend: dial tcp ..."):
# apimachinery wraps Go's net error unchanged. kubectl failing to reach the
# apiserver carries the same Go text ("Unable to connect to the server: dial
# tcp <apiserver>:6443: i/o timeout") but no "Error from server", so it gets
# no hint; and a pod list involves no dial into a pod at all, so only the
# RBAC bucket applies there (`proxied=False`). A dial deadline reads "i/o
# timeout" whether it came from the dialer's timeout or a context
# (net.mapErr); a refused SYN reads "connect: connection refused" - which a
# NetworkPolicy that rejects instead of dropping also produces. This tool
# cannot read the policy, so both dial hints say "may".
_DOC = "docs/cross-tenant-configmap-hardening.en.md"
POLICY_DOC = f"{_DOC}#networkpolicy-must-admit-the-apiserver"
RBAC_DOC = f"{_DOC}#22-recommended-narrow-operator-role-least-privilege-template"


def _unreachable_hint(text, namespace, port, proxied=True):
    if "(Forbidden)" in text:
        return (f"hint: RBAC refused this identity; an apply needs `list pods` and "
                f"`get pods/proxy` in namespace {namespace} (see {RBAC_DOC}).")
    if not (proxied and "Error from server" in text and "dial tcp" in text):
        return None
    if "i/o timeout" in text:
        return (f"hint: the apiserver could not connect to the pod on port {port}. "
                "An exporter NetworkPolicy that does not admit the apiserver looks "
                "like this (threshold-exporter chart: networkPolicy.allowExternal: "
                "false); this tool cannot see the policy, so it may be something "
                f"else on the path (see {POLICY_DOC}).")
    if "connection refused" in text:
        return (f"hint: the apiserver's connection to the pod on port {port} was "
                "refused: nothing listens there (the exporter is not up yet, or "
                "--exporter-port names another port), or a NetworkPolicy that "
                f"rejects rather than drops may block the apiserver (see {POLICY_DOC}).")
    return None


def _unreachable(prefix, exc, namespace, port, proxied=True):
    # The cluster's answer only, as for 409 / 404: a credential plugin's
    # stderr in front of client-go's log is not it (#4640 review).
    answer = _lib_kubectl.cluster_answer(getattr(exc, "stderr", "") or str(exc)) or ""
    hint = _unreachable_hint(answer, namespace, port, proxied)
    return ExporterUnreachable(f"{prefix}: {exc}" + (f"\n{hint}" if hint else ""))


def _same_install(a, b):
    return (a["config_hash"], a["last_reload"]) == (b["config_hash"], b["last_reload"])


def configmap_files(cm):
    """{key: bytes} of a ConfigMap object, as kubelet writes them into the
    mounted directory: `data` values UTF-8 encoded, `binaryData` decoded the
    API server's way (`_lib_consumer_read.binary_data_bytes`, #3461: a value
    folded over lines is read)."""
    files = {}
    for key, value in ((cm or {}).get("data") or {}).items():
        files[key] = str(value).encode("utf-8", "surrogatepass")
    for key, value in ((cm or {}).get("binaryData") or {}).items():
        try:
            files[key] = binary_data_bytes(value)
        except ValueError as exc:   # binascii.Error is a ValueError
            raise ConfigMapShapeError(
                f"{_CM_NAME} binaryData key {key} is not base64: {exc}") from exc
    return files


def config_hash(files, mode="directory"):
    """The config_hash an exporter serving exactly `files` ({key: bytes})
    reports in /api/v1/config/identity. Directory mode: `da-guard parse-tree`
    over `files` written out as kubelet writes a mounted ConfigMap (one file
    per mountable key, its bytes as they are), its document's config_hash —
    the exporter's own walk identity (pkg/config treeIdentity, #4042), never
    a rule of this tool's. Single-file mode: the SHA-256 of LEGACY_KEY's bytes
    (None if there is no such key). tests/shared/config_identity_golden.json
    pins both. Raises ParseTreeError for no usable da-guard."""
    if mode == "single-file":
        data = files.get(LEGACY_KEY)
        return None if data is None else hashlib.sha256(data).hexdigest()
    with _lib_parse_tree.scratch_root("patch-config-identity-") as root:
        keys = sorted(k for k in files if _mountable(k))
        for key in keys:
            path = os.path.join(root, key)
            try:
                with open(path, "wb") as fh:
                    fh.write(files[key])
                os.chmod(path, 0o600)
            except OSError as e:  # #4492: a full disk, a file-size limit
                raise _lib_parse_tree.scratch_failed(
                    _lib_parse_tree.SUBCOMMAND, "write the ConfigMap's keys out", e) from e
        # A filesystem that folds case (macOS, Windows) or rewrites a name
        # (a trailing dot) puts two keys in one file, where kubelet's mount
        # has two: its identity would be another tree's, and no pod would
        # ever report it. Refused here, before anything is written. Asked of
        # each key (one file each?), not by listing the directory.
        held = {(st.st_dev, st.st_ino) for st in (os.stat(os.path.join(root, k)) for k in keys)}
        if len(held) != len(keys):
            raise ConfigMapShapeError(
                f"{_CM_NAME}: this filesystem cannot hold its keys as the exporter's "
                "mount does (names that differ only in case, or that it rewrites); "
                "run patch-config where file names are case-sensitive (the da-tools image)")
        return _lib_parse_tree.load(root, None, PARSE_TREE_TIMEOUT_S).config_hash


class Exporter:
    """The exporter pods, read through `kubectl get --raw` on pods/proxy."""

    def __init__(self, namespace=NAMESPACE, selector=EXPORTER_SELECTOR,
                 port=EXPORTER_PORT, timeout=RELOAD_TIMEOUT_S,
                 poll=POLL_INTERVAL_S):
        self.namespace, self.selector, self.port = namespace, selector, port
        self.timeout, self.poll = timeout, poll
        self.pods = {}  # pod name -> port number (text)
        self.has_identity = {}  # pod name -> verified by its identity (`probe`)

    def discover(self):
        """Fill `pods` with the serving ones (phase Running, not being
        deleted); none, or one without the port → unreachable. A pod that
        starts after this is not verified."""
        try:
            out = json.loads(run_cmd([
                "kubectl", "get", "pods", "-n", self.namespace,
                "-l", self.selector, "-o", "json"]))
            items = out["items"]
        except (KubectlError, ValueError, KeyError, TypeError) as exc:
            raise _unreachable("cannot list exporter pods", exc,
                               self.namespace, self.port, proxied=False) from exc
        for pod in items:
            meta = pod.get("metadata") or {}
            if ((pod.get("status") or {}).get("phase") != "Running"
                    or meta.get("deletionTimestamp")):
                continue  # Pending / Failed / Evicted / Terminating: not serving
            self.pods[meta["name"]] = self._port_of(pod, meta["name"])
        if not self.pods:
            raise ExporterUnreachable(
                f"no Running pod matches -l {self.selector} in namespace "
                f"{self.namespace}; nothing can verify the write.")

    def _port_of(self, pod, name):
        # pods/proxy dials <podIP>:<port> as given, so a port NAME has to be
        # resolved to its number here.
        if self.port.isdigit():
            return self.port
        for c in pod.get("spec", {}).get("containers", []):
            for p in c.get("ports", []) or []:
                if p.get("name") == self.port:
                    return str(p["containerPort"])
        raise ExporterUnreachable(
            f"pod {name} has no container port named {self.port!r}.")

    def get(self, pod, path, missing_ok=False):
        """The body of GET <path> on `pod`. With `missing_ok`, None when the
        pod answers 404 (see `_http_404`); any other failure is
        unreachable."""
        SIGNALS.checkpoint()
        try:
            return run_cmd([
                "kubectl", "get", "--raw",
                f"/api/v1/namespaces/{self.namespace}/pods/"
                f"{pod}:{self.pods[pod]}/proxy/{path}"])
        except KubectlError as exc:
            if missing_ok and _http_404(exc):
                return None
            raise _unreachable(f"pod {pod}", exc, self.namespace,
                               self.pods[pod]) from exc

    def probe(self, pod):
        """Decide, once per pod, how it is verified: by its identity, or —
        an exporter that answers 404 there, i.e. older than #2069 — the
        older way. Returns True for identity."""
        self.has_identity[pod] = self.identity(pod, missing_ok=True) is not None
        return self.has_identity[pod]

    def identity(self, pod, missing_ok=False):
        """The pod's /api/v1/config/identity document (schema
        IDENTITY_SCHEMA), checked for shape; None only when `missing_ok`
        and the pod answers 404."""
        text = self.get(pod, IDENTITY_PATH, missing_ok=missing_ok)
        if text is None:
            return None
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise ExporterUnreachable(
                f"pod {pod}: {IDENTITY_PATH} is not JSON: {exc}") from exc
        if not isinstance(doc, dict) or doc.get("schema") != IDENTITY_SCHEMA:
            raise ExporterUnreachable(
                f"pod {pod}: {IDENTITY_PATH} has schema "
                f"{doc.get('schema') if isinstance(doc, dict) else None!r}; "
                f"this tool reads schema {IDENTITY_SCHEMA}.")
        failed = doc.get("parse_failed")
        if not (isinstance(doc.get("config_hash"), str)
                and isinstance(doc.get("last_reload"), str)
                and doc.get("mode") in ("directory", "single-file")
                and isinstance(failed, list)
                and all(isinstance(k, str) for k in failed)):
            raise ExporterUnreachable(
                f"pod {pod}: {IDENTITY_PATH} does not have the schema "
                f"{IDENTITY_SCHEMA} fields: {text[:200]!r}")
        return doc

    def last_reload(self, pod):
        """The pod's reload marker: its identity's `last_reload`, or for an
        older exporter the `Last reload` line of /api/v1/config."""
        if self.has_identity.get(pod):
            return self.identity(pod)["last_reload"]
        for line in self.get(pod, "api/v1/config").splitlines():
            if line.startswith("Last reload:"):
                return line.split(":", 1)[1].strip()
        raise ExporterUnreachable(
            f"pod {pod}: /api/v1/config has no `Last reload:` line.")

    def snapshot(self, pod, unsettled=ReloadTimeout):
        """(reload marker, user_* series, parse failures, identity) of one
        pod; identity is None for an older exporter. For a pod with an
        identity it is the `consistent` read."""
        if self.has_identity.get(pod):
            return self.consistent(pod, unsettled=unsettled)
        return ((self.last_reload(pod),) + parse_metrics(self.get(pod, "metrics"))
                + (None,))

    def consistent(self, pod, want=None, unsettled=ReloadTimeout):
        """identity -> /metrics -> identity, until both identity reads show
        the same install (config_hash and last_reload): only then was that
        /metrics rendered from the config the identity names. None if the
        first read's config_hash is not `want` (when given); `unsettled` is
        raised after CONSISTENT_READ_ATTEMPTS reads that never agreed."""
        for _ in range(CONSISTENT_READ_ATTEMPTS):
            first = self.identity(pod)
            if want is not None and first["config_hash"] != want:
                return None
            metrics = self.get(pod, "metrics")
            second = self.identity(pod)
            if _same_install(first, second):
                return (first["last_reload"],) + parse_metrics(metrics) + (first,)
        raise unsettled(
            f"pod {pod}: its config changed during each of "
            f"{CONSISTENT_READ_ATTEMPTS} identity -> /metrics -> identity "
            f"reads; no /metrics read can be tied to one config.")

    def wait_served(self, before, expected, seen):
        """{pod: snapshot} once each pod serves the bytes the write produced:
        a pod with an identity once it reports config_hash expected[pod]
        (read by `consistent`), an older one once its `Last reload` is not
        the one in before[pod]. `seen` gets the last marker read per pod."""
        start = time.monotonic()
        deadline = start + self.timeout
        done, pending, reported = {}, set(before), {}
        while True:
            for pod in sorted(pending):
                if not self.has_identity.get(pod):
                    seen[pod] = self.last_reload(pod)
                    if seen[pod] != before[pod][0]:
                        done[pod] = self.snapshot(pod)
                        seen[pod] = done[pod][0]
                    continue
                ident = self.identity(pod)
                seen[pod], reported[pod] = ident["last_reload"], ident["config_hash"]
                if ident["config_hash"] == expected[pod]:
                    snap = self.consistent(pod, want=expected[pod])
                    if snap is not None:
                        done[pod] = snap
                        seen[pod] = snap[0]
            pending -= set(done)
            left = deadline - time.monotonic()
            if not pending:
                return done
            if left <= 0:
                raise ReloadTimeout(
                    f"not every pod serves the bytes this write produced "
                    f"before --reload-timeout ({time.monotonic() - start:.1f}s "
                    f"elapsed): " + "; ".join(
                        f"{p} reports config_hash {reported.get(p)}, not "
                        f"{expected[p]} (what the ConfigMap as written gives)"
                        if self.has_identity.get(p) else
                        f"{p} shows no reload (`Last reload` still {before[p][0]})"
                        for p in sorted(pending)) + ".")
            time.sleep(min(self.poll, left))

    def wait_moved(self, since, seen):
        """{pod: snapshot} once each pod of `since` shows a `Last reload`
        other than since[pod]; `seen` gets the last value read per pod."""
        start = time.monotonic()
        deadline = start + self.timeout
        done, pending = {}, set(since)
        while True:
            for pod in sorted(pending):
                seen[pod] = self.last_reload(pod)
                if seen[pod] != since[pod]:
                    done[pod] = self.snapshot(pod)
                    seen[pod] = done[pod][0]
            pending -= set(done)
            left = deadline - time.monotonic()
            if not pending:
                return done
            if left <= 0:
                raise ReloadTimeout(
                    f"no reload seen before --reload-timeout "
                    f"({time.monotonic() - start:.1f}s elapsed) on "
                    f"{', '.join(sorted(pending))} (`Last reload` still "
                    f"{', '.join(since[p] for p in sorted(pending))}).")
            time.sleep(min(self.poll, left))


def verify_pod(pod, before, after, tenant, metric_key, key):
    """(problems, warnings, target changes) of one pod: after vs before
    (`snapshot` shapes). Target changes are `tenant`'s own changed series as
    {"series", "before", "after"} (None = absent), reported whatever the key.

    Parse failures are judged on the identity's parse_failed when both
    snapshots carry one (VERIFY_HELP step 4), else — an older exporter — on
    da_config_parse_failure_total.

    Which `user_*` series a write may change is judged on the exporter's own
    output, not on a Python copy of its key → label mapping:

    * a series whose `tenant` label is not `tenant` must not change at all;
    * for a key not starting with `_`, at most THRESHOLD_KEY_MAX_CHANGES
      series of `tenant` may change (appear, disappear or change value). The
      bound is the exporter's: every threshold phase (base, `_critical`,
      dimensional, declared; pkg/config/resolve.go) emits ONE row per key
      through appendWithLegacyTwin (aliases.go), which adds at most one
      legacy twin → 2 series per key per state, and a change that moves the
      severity label (`70:critical`) replaces both → 2 gone + 2 new = 4. A
      tenant with no series before is a new tenant: all its series are new
      (every platform default row), so the bound does not apply;
    * a `_` key (`_silent_mode`, `_state_*`, `_custom_alerts`, `_profile`,
      ...) has no such bound — one `_custom_alerts` or `_profile` value can
      emit, or remove, any number of series — so `tenant`'s own series are
      not judged at all (owner decision, #1950): they are only listed.

    ⚠️ Residuals: within the bound, a change to ANOTHER key of `tenant` (e.g.
    a same-carrier `expires:` rewritten by the re-serialisation, #1950 row 8)
    passes; under a `_` key ANY change of `tenant`'s own series passes — a
    wrong `_profile` that drops its thresholds is listed, not rolled back; a
    tenant over its cardinality cap may swap which rows are truncated, which
    fails here even when the write itself was fine; so does another tenant
    whose `expires:` passes between the two reads — deliberately not modelled
    here (that would be a second copy of the exporter's expiry rules), the
    message says to retry instead.
    """
    problems, warnings = [], []
    old, old_pf = before[1], before[2]
    new, new_pf = after[1], after[2]
    changed = {s for s in set(old) | set(new) if old.get(s) != new.get(s)}
    ours = {s for s in changed if dict(s[1]).get("tenant") == tenant}
    for s in sorted(changed - ours):
        problems.append(f"{pod}: series of another tenant changed: "
                        f"{_show(s)} {old.get(s)} -> {new.get(s)} (if that "
                        f"tenant has an `expires:` that just passed, retry)")
    had_series = any(dict(s[1]).get("tenant") == tenant for s in old)
    target = [{"series": _show(s), "before": old.get(s), "after": new.get(s)}
              for s in sorted(ours)]
    # A `_` key's own-tenant changes are listed in `target`, not judged.
    if (not metric_key.startswith("_") and had_series
            and len(ours) > THRESHOLD_KEY_MAX_CHANGES):
        problems.append(
            f"{pod}: {len(ours)} series of {tenant} changed; one threshold "
            f"key changes at most {THRESHOLD_KEY_MAX_CHANGES}: "
            + "; ".join(_show(s) for s in sorted(ours)))
    was_id = before[3] if len(before) > 3 else None
    now_id = after[3] if len(after) > 3 else None
    if was_id is not None and now_id is not None:
        # The installed config's own verdict (#2069): which keys the config
        # it serves left out as unparseable. The counter below is not read:
        # every scan of a broken file bumps it, before and without any
        # install, so a write that FIXES a broken key saw it rise (#2132).
        was, now = set(was_id["parse_failed"]), set(now_id["parse_failed"])
        if key in now:
            problems.append(
                f"{pod}: the exporter could not parse the written key {key}: it "
                f"serves the ConfigMap without it (parse_failed "
                f"{sorted(now)}).")
        for other in sorted(now - was - {key}):
            problems.append(f"{pod}: {other} no longer parses after the write "
                            f"(parse_failed; it did before).")
        for other in sorted((now & was) - {key}):
            warnings.append(f"{pod}: {other} does not parse (parse_failed; "
                            f"it already did not before the write).")
        return problems, warnings, target
    for base in sorted(new_pf):
        was, now = old_pf.get(base, 0.0), new_pf[base]
        if now <= was:
            continue
        line = (f"{pod}: {PARSE_FAILURE}{{file_basename=\"{base}\"}} "
                f"{was:g} -> {now:g}")
        if was == 0 or base == key:
            problems.append(line)
        else:
            warnings.append(line + " (was already failing before the write)")
    return problems, warnings, target


def _show(series):
    name, labels = series
    return name + "{" + ",".join(f'{k}="{v}"' for k, v in labels) + "}"


class PatchConflict(KubectlError):
    """The apiserver refused the patch: the ConfigMap's resourceVersion is
    no longer the one the patch was based on (409 Conflict)."""


def _kubectl_patch(patch_data, resource_version):
    """Merge-patch the ConfigMap only if it is still at `resource_version`
    (metadata.resourceVersion in a merge patch is the apiserver's optimistic
    concurrency precondition). Returns the ConfigMap object the patch
    produced, as kubectl printed it (None if it printed no JSON object;
    `_rv_of` reads its resourceVersion); PatchConflict on 409."""
    patch_data = dict(patch_data,
                      metadata={"resourceVersion": resource_version})
    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json',
                                     encoding="utf-8", newline='\n') as temp:
        json.dump(patch_data, temp)
        temp_path = temp.name
    try:
        try:
            out = run_cmd(["kubectl", "patch", "configmap", _CM_NAME,
                           "-n", _CM_NS, "--type", "merge",
                           "--patch-file", temp_path, "-o", "json"])
        except KubectlError as exc:
            answer = _lib_kubectl.cluster_answer(exc.stderr or str(exc)) or ""
            if answer.startswith("Error from server (Conflict)"):
                raise PatchConflict(str(exc)) from exc
            raise
        try:
            obj = json.loads(out)
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None
    finally:
        try:
            os.remove(temp_path)
        except OSError:  # a leftover temp file must not mask the patch's outcome
            pass


def _rv_of(obj):
    """metadata.resourceVersion of a ConfigMap object, or None."""
    try:
        return obj["metadata"]["resourceVersion"]
    except (KeyError, TypeError):
        return None


def written_files(obj, cm_data, key, new):
    """{key: bytes} of the ConfigMap at the version our write produced: the
    object the patch returned, or — when it carried no `data` — the
    ConfigMap as read with `key` set to `new`. The two are the same: the
    patch was conditional on the version read, so nothing else changed in
    between."""
    if isinstance(obj, dict) and isinstance(obj.get("data"), dict):
        return configmap_files(obj)
    files = configmap_files(cm_data)
    files[key] = new.encode("utf-8", "surrogatepass")
    return files


def _say(text, out=False):
    """Output that never changes what apply does or the exit code it ends
    with (W1). A failing stdout is said, not swallowed: its first failure
    goes to ``_lib_exitcodes.note_stdout_failure`` — one stderr line, and
    the run keeps its code (the best-effort delivery, as the --json
    document's ``Report(..., delivery="best_effort")``). A failing stderr
    only loses the text: there is nowhere left to say it."""
    stream = sys.stdout if out else sys.stderr
    if stream is None:
        return
    try:
        stream.write(text + "\n")
        stream.flush()
    except Exception as exc:  # noqa: BLE001 — output is best effort, by contract
        if stream is not sys.stderr:  # stdout's own failure (not a redirect to stderr)
            note_stdout_failure(exc)


def _emit(document=None, status=EXIT_OK, delivery="all"):
    """The one way main answers: SIGINT / SIGTERM to SIG_IGN first, so no
    signal can end the process with an exit code other than the one the
    answer states; then the answer itself, for ``_lib_exitcodes.run`` — the
    exit code, or with a --json document a ``Report`` (run writes it)."""
    _guarded(SIGNALS.ignore)
    if document is None:
        return status
    return Report(document, status, delivery=delivery)


def new_report():
    """Per-pod findings of apply (the --json envelope's `pods`)."""
    return {"pods": {}}


class _Write:
    """What apply has done to the ConfigMap. main() derives every apply
    outcome from this plus what the ConfigMap is observed to hold."""

    def __init__(self):
        self.key = self.old = self.new = None
        self.attempted = False   # the write call was started
        self.returned = False    # ... and returned cleanly
        self.verified = False    # every pod verified it
        self.rv_read = None      # resourceVersion the write is based on
        self.rv_written = None   # resourceVersion the write produced
        self.rollback_sent = False  # a rollback patch may have been sent


def apply_patch(cm_data, mode, tenant, metric_key, value, exporter=None,
                report=None, write=None):
    """Build and apply the ConfigMap patch, then verify it on every exporter
    pod (VERIFY_HELP). Any failure is raised; `write` says how far it got
    and `_conclude` turns that into the rollback and the answer."""
    report = new_report() if report is None else report
    write = _Write() if write is None else write
    patch_data = build_patch(cm_data, mode, tenant, metric_key, value)
    key = old = None
    if patch_data is not None:
        (key, new), = patch_data["data"].items()
        old = _cm_keys(cm_data).get(key)
    if patch_data is None or new == old:  # same bytes: the exporter would not reload
        _say(f"No-op: nothing to change for tenant '{tenant}' key "
             f"'{metric_key}'; nothing was written.")
        return "no-op"
    write.rv_read = (cm_data.get("metadata") or {}).get("resourceVersion")
    if not write.rv_read:
        raise ConfigMapShapeError(
            f"{_CM_NAME} as read has no metadata.resourceVersion; refusing "
            f"to write without a version precondition.")

    exporter = exporter or Exporter()
    exporter.discover()
    before = {}
    for pod in sorted(exporter.pods):
        checked = exporter.probe(pod)
        report["pods"][pod] = {
            "identity": "checked" if checked else "unavailable (404)",
            "problems": [], "warnings": [], "target_changes": []}
        before[pod] = exporter.snapshot(pod, unsettled=ExporterUnreachable)
    older = [p for p in sorted(before) if not exporter.has_identity[p]]
    if older:
        _say(f"WARNING: {', '.join(older)}: no {IDENTITY_PATH} (404: an "
             f"exporter older than this check); verified by `Last reload` "
             f"and da_config_parse_failure_total instead, which cannot tell "
             f"these bytes from an earlier write's (see --help).")
    seen = {pod: snap[0] for pod, snap in before.items()}
    write.key, write.old, write.new = key, old, new
    write.exporter, write.before, write.seen = exporter, before, seen

    # The config_hash each pod must come to report (#4042: da-guard's, over
    # the ConfigMap as this write leaves it), taken now: a da-guard that fails
    # ends the run BEFORE the write, never between the write and its
    # verification. The patch is conditional on the version read, so the
    # ConfigMap it returns is this one.
    predicted = written_files(None, cm_data, key, new)
    hashes = {mode: config_hash(predicted, mode)
              for mode in sorted({snap[3]["mode"] for snap in before.values()
                                  if snap[3] is not None})}
    _say(f"Patching ConfigMap ({mode}) for {tenant}: {metric_key} = {value}...",
         out=True)
    SIGNALS.install()
    if SIGNALS.pending is not None:  # arrived just before the write
        SIGNALS.die()
    write.attempted = True
    written = _kubectl_patch(patch_data, write.rv_read)
    write.rv_written = _rv_of(written)
    write.returned = True
    SIGNALS.armed = True
    files = written_files(written, cm_data, key, new)
    if files != predicted:
        # Not what a conditional patch returns; verified as returned all the
        # same (test_another_key_newly_failing_…). A da-guard failing here
        # ends in the after-the-write path: rolled back, never left unverified.
        hashes = {mode: config_hash(files, mode) for mode in hashes}
    expected = {pod: hashes[snap[3]["mode"]]
                for pod, snap in before.items() if snap[3] is not None}
    _say(f"Waiting for {len(before)} exporter pod(s) to serve the new bytes...",
         out=True)
    after = exporter.wait_served(before, expected, seen)
    problems = []
    for pod in sorted(after):
        found, warned, target = verify_pod(
            pod, before[pod], after[pod], tenant, metric_key, key)
        report["pods"][pod].update({"problems": found, "warnings": warned,
                                    "target_changes": target})
        problems += found
        for w in warned:
            _say(f"WARNING: {w}")
        for t in target:
            _say(f"{pod}: {tenant} series {t['series']}: "
                 f"{t['before'] or '(absent)'} -> {t['after'] or '(absent)'}")
    if problems:
        raise VerifyFailed("\n".join(problems))
    # The reloads seen above can only have loaded our bytes (or later ones)
    # if nobody wrote the ConfigMap after us.
    now = _read_cm()
    if write.rv_written is None or now is _UNREADABLE or now[1] != write.rv_written:
        raise ConcurrentWrite(
            "threshold-config changed while apply was verifying (another "
            "writer), or its version cannot be confirmed; the reloads seen "
            "may not be of these bytes.")
    write.verified = True
    _say(f"Success! Verified on {len(after)} exporter pod(s).", out=True)
    return "applied"


class Interrupted(Exception):
    """SIGINT / SIGTERM arrived after the write; raised only at a checkpoint,
    never from the signal handler."""

    def __init__(self, signum):
        super().__init__(signal.Signals(signum).name)
        self.signum = signum


class _Signals:
    """SIGINT / SIGTERM from the write on. The handler never raises: it only
    records the first signal. The code acts on it at the checkpoint before
    each exporter kubectl call, so no exception
    can land inside subprocess cleanup or an except block. From the rollback
    on (`ignore()`) both are SIG_IGN until the process ends, which the
    kubectl children started from then on inherit.

    Once apply has answered (success or rollback) both are SIG_IGN — not
    the handler, which interpreter shutdown would reset to SIG_DFL. The CLI
    never restores the caller's handlers: the process ends under SIG_IGN. An in-process caller (tests) that
    calls main() more than once calls `reset()` in between."""

    def __init__(self):
        self.pending = None
        self.armed = False
        self._saved = {}

    def _handler(self, signum, _frame):
        if self.pending is None:
            self.pending = signum

    def install(self):
        """Ours from here on; a signal recorded by an earlier in-process
        apply is forgotten. The caller's handlers are saved once, for
        `reset()`."""
        self.pending, self.armed = None, False
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                previous = signal.signal(sig, self._handler)
            except ValueError:  # not the main thread: leave signals alone
                continue
            self._saved.setdefault(sig, previous)

    def reset(self):
        """In-process seam: put the caller's handlers back and forget any
        recorded signal. The CLI path never calls this."""
        for sig, handler in self._saved.items():
            signal.signal(sig, handler)
        self.__init__()

    def ignore(self):
        """From here to the end of the process SIGINT / SIGTERM do nothing —
        also to the kubectl children started from now on, which inherit
        SIG_IGN (a Python handler is not inherited: a Ctrl-C to the group
        would kill the rollback's kubectl). Works whether or not `install()`
        ran; the caller's handlers are kept for `reset()`."""
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                previous = signal.signal(sig, signal.SIG_IGN)
            except ValueError:  # not the main thread
                continue
            self._saved.setdefault(sig, previous)

    def checkpoint(self):
        if self.armed and self.pending is not None:
            raise Interrupted(self.pending)

    def cause(self, exc):
        """A failure that came with (or from) a signal is the signal."""
        if self.pending is not None:
            return Interrupted(self.pending)
        if isinstance(exc, KeyboardInterrupt):
            return Interrupted(signal.SIGINT)
        return exc

    def die(self):
        """Nothing was written: end the way the signal would have."""
        signum = self.pending
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
        sys.exit(EXIT_CALLER_ERROR)  # not reached; still true: nothing written


SIGNALS = _Signals()


_UNREADABLE = object()


def _read_cm():
    """(data, resourceVersion) of the ConfigMap now, or _UNREADABLE."""
    try:
        cm = json.loads(run_cmd([
            "kubectl", "get", "configmap", _CM_NAME, "-n", _CM_NS,
            "-o", "json"]))
        return _cm_keys(cm), cm["metadata"]["resourceVersion"]
    except BaseException:  # noqa: BLE001 — any failure is "cannot tell"
        return _UNREADABLE


def _read_key(key):
    """The ConfigMap's `key` now (None if absent), or _UNREADABLE."""
    now = _read_cm()
    return _UNREADABLE if now is _UNREADABLE else now[0].get(key)


_UNKNOWN = {"status": "state-unknown", "reason": None, "written": None,
            "rolled_back": False, "changed": True,
            "message": "internal error; check the ConfigMap by hand"}


def _outcome(status, message=None, reason=None, written=False,
             rolled_back=False, changed=True):
    return {"status": status, "message": message, "reason": reason,
            "written": written, "rolled_back": rolled_back, "changed": changed}


_PREWRITE_REASONS = ((_WriteRefused, "write_refused"),
                     (ConfigMapShapeError, "configmap_shape"),
                     (_lib_parse_tree.ParseTreeError, "da_guard_unavailable"),
                     (KubectlError, "kubectl_failed"))


def _conclude(exc, write):
    """The ONE place an apply's outcome is decided: from `write` (how far it
    got) and what the ConfigMap is observed to hold — never from where the
    exception came from. A write that may have landed and was not verified
    is rolled back first. Returns an `_outcome` dict, or None for "nothing
    was written and a signal ends the process". main() answers with
    `_observed_fallback` if this itself raises."""
    if exc is None or write.verified:  # success, or failing to say so
        return _outcome("applied", written=True)
    if not write.attempted:
        if isinstance(exc, ExporterUnreachable):
            return _outcome("unreachable", str(exc), changed=False)
        reason = next((r for t, r in _PREWRITE_REASONS if isinstance(exc, t)),
                      "unexpected_error")
        return _outcome("caller_error", f"{type(exc).__name__}: {exc}", reason,
                        changed=False)
    # From here the ConfigMap may hold the new bytes.
    SIGNALS.armed = False  # the rollback and its waits are not interrupted
    _guarded(SIGNALS.ignore)  # the rollback's kubectl inherits SIG_IGN
    if not write.returned and isinstance(exc, PatchConflict):
        # 409: the apiserver refused the write; nothing was written.
        if SIGNALS.pending is not None:
            return None
        return _outcome("caller_error", (
            "threshold-config changed since it was read; nothing was "
            "written — re-run patch-config."), "configmap_changed",
            changed=False)
    if not write.returned:
        now = _read_key(write.key)
        if now == write.old:  # the failed write call did not land
            if SIGNALS.pending is not None:
                return None
            reason = "kubectl_failed" if isinstance(exc, KubectlError) \
                else "unexpected_error"
            return _outcome("caller_error", f"{type(exc).__name__}: {exc}",
                            reason, changed=False)
        if now != write.new:
            return _outcome("state-unknown", (
                "the write call did not return cleanly and the key "
                + ("cannot be re-read" if now is _UNREADABLE else
                   "holds neither the old nor the new bytes")
                + "; check it by hand."), written=None)
    failed = _send_rollback(write)
    cause = SIGNALS.cause(exc)
    if isinstance(failed, Overwritten):
        return _outcome("overwritten-by-another-writer", (
            f"{type(cause).__name__}: {cause}; another writer changed key "
            f"{write.key} after this write, so it was not rolled back (that "
            f"would destroy their change); check it by hand."),
            written=failed.value == write.new)
    now = write.old if failed is None else _read_key(write.key)
    if now == write.new:
        return _outcome("rollback-failed", (
            f"{type(cause).__name__}: {cause}; the rollback failed too "
            f"({failed}), so the ConfigMap still holds the new bytes."),
            written=True)
    if now != write.old:
        return _outcome("state-unknown", (
            f"{type(cause).__name__}: {cause}; the rollback failed ({failed}) "
            f"and its outcome cannot be read back; check it by hand."),
            written=None)
    _wait_rolled_back(write)
    status = ("interrupted-rolled-back" if isinstance(cause, Interrupted) else
              "verify-failed-rolled-back" if isinstance(cause, VerifyFailed) else
              "timeout" if isinstance(cause, ReloadTimeout) else
              "unreachable" if isinstance(cause, ExporterUnreachable) else
              "error-rolled-back")
    return _outcome(status, f"{type(cause).__name__}: {cause}", rolled_back=True)


class Overwritten(Exception):
    """Another writer replaced the patched key after our write: rolling back
    would destroy their change, so it is not rolled back."""

    def __init__(self, value):
        super().__init__("another writer changed the key after this write")
        self.value = value


def _send_rollback(write):
    """Patch the old bytes back (the key removed if it did not exist), only
    over the version our write produced. On a conflict: if the key still
    holds exactly our bytes (another key changed), retry on the fresh
    version, a bounded number of times; if it holds anything else, stop —
    Overwritten. None if a rollback went through, else what stopped it."""
    rv = write.rv_written
    for _ in range(ROLLBACK_CONFLICT_ATTEMPTS):
        try:
            if rv is None:
                raise PatchConflict("the version our write produced is unknown")
            write.rollback_sent = True  # may land even if the call fails
            _kubectl_patch({"data": {write.key: write.old}}, rv)
            return None
        except PatchConflict as exc:
            now = _read_cm()
            if now is _UNREADABLE:
                return exc
            if now[0].get(write.key) != write.new:
                return Overwritten(now[0].get(write.key))
            rv = now[1]
        except BaseException as exc:  # noqa: BLE001 — judged from the ConfigMap
            return exc
    return PatchConflict("the ConfigMap kept changing under the rollback")


def _wait_rolled_back(write):
    """Best effort: pods that reloaded since `before` load the old bytes."""
    _say(f"rolling back {_CM_NAME} key {write.key}: done; waiting for the "
         f"pods that reloaded...")
    moved = {p: write.seen[p] for p in write.before
             if write.seen[p] != write.before[p][0]}
    try:
        if moved:
            write.exporter.wait_moved(moved, dict(write.seen))
        _say("Rolled back.")
    except BaseException as exc:  # noqa: BLE001 — best effort only
        _say(f"WARNING: rolled back, but the reload of the old bytes was "
             f"not seen: {type(exc).__name__}: {exc}")


def _observed_fallback(write):
    """When _conclude itself fails: the answer is decided only by what the
    key is observed to hold (read once; after a rollback it sends, once
    more), plus what this process itself did (`write`). What a rollback
    call returned is never used to infer the state: a call can fail and
    land, and a 409 re-read cannot tell our rollback from another writer."""
    try:
        if not write.attempted:
            return _outcome("caller_error", "internal error before the write",
                            "unexpected_error", changed=False)
        if write.verified:
            return _outcome("applied", written=True)
        now = _read_key(write.key)
        if now is _UNREADABLE:
            pass  # -> state-unknown
        elif now == write.old and write.rollback_sent:
            return _outcome("error-rolled-back", "internal error; the key "
                            "holds the old bytes after the rollback",
                            rolled_back=True)
        elif now == write.old and not write.returned:
            return _outcome("caller_error", "internal error; the write call "
                            "failed and the key holds the old bytes (it did "
                            "not land)", "unexpected_error", changed=False)
        elif now == write.old:
            return _outcome("overwritten-by-another-writer", "internal error; "
                            "the key holds the old bytes, but this process "
                            "wrote the new ones and sent no rollback: another "
                            "writer changed it; check it by hand", written=False)
        elif now == write.new:
            _send_rollback(write)  # its result is not trusted; observe instead
            again = _read_key(write.key)
            if again == write.old:
                return _outcome("error-rolled-back", "internal error; the key "
                                "holds the old bytes after the rollback",
                                rolled_back=True)
            if again == write.new:
                return _outcome("rollback-failed", "internal error; the key "
                                "still holds the new bytes after the rollback",
                                written=True)
        else:
            return _outcome("overwritten-by-another-writer", "internal error; "
                            "the key holds neither the old nor the new bytes: "
                            "another writer changed it, not rolled back",
                            written=False)
    except BaseException:  # noqa: BLE001
        pass
    return _outcome("state-unknown", "internal error; check the ConfigMap "
                    "by hand", written=None)


def _guarded(fn, *args):
    try:
        return fn(*args)
    except BaseException:  # noqa: BLE001 — best effort, never in the way
        return None


def build_parser():
    """The CLI's argument parser."""
    parser = ToolArgumentParser(
        description="Patch threshold-config ConfigMap for a specific tenant",
        epilog=VERIFY_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("tenant", help="Tenant name (e.g., db-a)")
    parser.add_argument("metric_key", help="Metric key to patch")
    parser.add_argument("value", help="New value, 'default', or 'disable'")
    parser.add_argument(
        "--diff", action="store_true",
        help="Preview the change without applying (like terraform plan): "
             "the value to be written and whether apply would write; the "
             "current value is not shown (check the exporter)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Print the result as one JSON document (the preview under "
             "--diff; apply's outcome otherwise); all other output goes to "
             "stderr",
    )
    parser.add_argument(
        "--namespace", default=NAMESPACE, metavar="NS",
        help=f"Namespace of the ConfigMap: the namespace the chart was "
             f"installed in (helm -n), or the kustomize namespace when the "
             f"ConfigMap comes from kustomize (default: {NAMESPACE})")
    parser.add_argument(
        "--configmap", default=CONFIGMAP, metavar="NAME",
        help=f"Name of the ConfigMap: the chart's "
             f"thresholdConfig.existingConfigMap when set (default: "
             f"{CONFIGMAP})")
    parser.add_argument(
        "--exporter-namespace", default=None, metavar="NS",
        help="Namespace of the exporter pods apply verifies on "
             "(default: --namespace; the chart puts them together)")
    parser.add_argument(
        "--exporter-selector", default=EXPORTER_SELECTOR, metavar="LABELS",
        help=f"Label selector of those pods (default: {EXPORTER_SELECTOR})")
    parser.add_argument(
        "--exporter-port", default=EXPORTER_PORT, metavar="PORT",
        help=f"Container port name or number of their HTTP listener "
             f"(default: {EXPORTER_PORT})")
    parser.add_argument(
        "--reload-timeout", type=positive_seconds, default=RELOAD_TIMEOUT_S,
        metavar="SECONDS",
        help=f"Deadline that ends apply's wait for every pod to serve the "
             f"written bytes, checked between polling passes "
             f"(default: {RELOAD_TIMEOUT_S:g})")
    parser.add_argument(
        "--poll-interval", type=positive_seconds, default=POLL_INTERVAL_S,
        metavar="SECONDS",
        help=f"How often it reads each pod's /api/v1/config/identity (an "
             f"older exporter's `Last reload`) meanwhile "
             f"(default: {POLL_INTERVAL_S:g})")
    return parser


def _envelope(status, reason):
    """The diff keys emptied, plus `status`/`reason` (dev-rules §13)."""
    return {
        "tenant": None, "metric_key": None, "configmap_mode": None,
        "before": None, "after": None, "changed": False,
        "affected_alerts": [], "status": status, "reason": reason,
        "written": False}


def _refuse(as_json, reason, message):
    """Caller error: message on stderr, rc 2. #3617: under --json stdout
    stays empty — it was the --diff keys emptied plus `status` / `reason`,
    a document with no answer in it."""
    _say(f"ERROR: {message}")
    return _emit(None, EXIT_CALLER_ERROR)


def _apply_envelope(args, mode, report, outcome, code):
    """apply's --json document: the --diff keys (before/after empty) plus
    `status` (see _status_exit_code), `exit_code`, `written`, `rolled_back`,
    `message` and per-pod `problems` / `warnings` / `target_changes`."""
    if outcome["status"] == "caller_error":
        return None  # #3617: nothing was answered, stdout stays empty
    return {
        "tenant": args.tenant, "metric_key": args.metric_key,
        "configmap_mode": mode, "before": None, "after": None,
        "changed": outcome["changed"], "affected_alerts": [],
        "status": outcome["status"], "reason": None, "exit_code": code,
        "written": outcome["written"], "rolled_back": outcome["rolled_back"],
        "message": outcome["message"], "pods": report["pods"]}


def _status_exit_code(status):
    """Exit code of an apply outcome (VERIFY_HELP)."""
    if status in ("applied", "no-op"):
        return EXIT_OK
    if status == "caller_error":
        return EXIT_CALLER_ERROR
    if status == "verify-failed-rolled-back":
        return EXIT_VIOLATION  # == EXIT_VERIFY_FAILED; spelled so the CLI-contract AST resolves it
    if status == "timeout":
        return EXIT_RELOAD_TIMEOUT
    if status == "unreachable":
        return EXIT_EXPORTER_UNREACHABLE
    if status == "rollback-failed":
        return EXIT_ROLLBACK_FAILED
    if status in ("state-unknown", "overwritten-by-another-writer"):
        return EXIT_STATE_UNKNOWN
    return EXIT_ABORTED_ROLLED_BACK  # interrupted- / error-rolled-back


def main():
    """CLI entry point: Patch threshold-config ConfigMap for a specific tenant.

    Returns the answer for ``_lib_exitcodes.run``: the exit code, or under
    --json a ``Report``. Apply's is delivered best effort (#3558 P2): its
    code says what the ConfigMap holds, which a lost stdout does not change."""
    as_json = any(len(a) > 2 and "--json".startswith(a.split("=", 1)[0])
                  for a in sys.argv[1:])
    try:
        with contextlib.redirect_stdout(sys.stderr if as_json else sys.stdout):
            args = build_parser().parse_args()
    except SystemExit as exc:
        if as_json and not exc.code:  # --help: its text went to stderr
            return _emit(_envelope("help", None))
        if as_json:
            return _refuse(True, "bad_arguments", "arguments rejected (usage above)")
        raise

    global _CM_NS, _CM_NAME
    _CM_NS, _CM_NAME = args.namespace, args.configmap
    mode, report, write = None, new_report(), _Write()
    status, exc = None, None
    try:
        try:
            cm_data = json.loads(run_cmd([
                "kubectl", "get", "configmap", _CM_NAME,
                "-n", _CM_NS, "-o", "json"]))
            if not isinstance(cm_data, dict):
                raise ValueError("not a JSON object")
        except ValueError as err:
            raise KubectlError(f"kubectl did not print JSON: {err}") from err
        mode = detect_mode(cm_data)

        if args.diff:
            # Preview mode: show diff without applying
            diff = diff_preview(cm_data, mode, args.tenant, args.metric_key,
                                args.value)
            if args.json:
                # #3216: run() writes it, through the one encoder; signals
                # are ignored first (_emit). Nothing was written, so its
                # delivery is the default one: a lost stdout is rc 2.
                return _emit(diff)
            print_diff(diff)
            return EXIT_OK
        with contextlib.redirect_stdout(sys.stderr if args.json else sys.stdout):
            _say(f"Detected ConfigMap mode: {mode}", out=True)
            status = apply_patch(
                cm_data, mode, args.tenant, args.metric_key, args.value,
                Exporter(args.exporter_namespace or args.namespace,
                         args.exporter_selector,
                         args.exporter_port, args.reload_timeout,
                         args.poll_interval), report, write)
    except BaseException as caught:  # noqa: BLE001 — every path goes to _conclude
        if not write.attempted and isinstance(caught, (KeyboardInterrupt,
                                                       SystemExit)):
            raise  # nothing written: end the way it normally would
        exc = caught
    try:
        outcome = (_outcome("no-op", changed=False) if status == "no-op"
                   else _conclude(exc, write))
    except BaseException:  # noqa: BLE001 — even _conclude failing is observed
        try:
            outcome = _observed_fallback(write)
        except BaseException:  # noqa: BLE001
            outcome = dict(_UNKNOWN)
    if outcome is None:
        SIGNALS.die()  # nothing written, a signal came: end as it would
    # The exit code is fixed once, here; saying it can fail, changing it cannot.
    try:
        code = _status_exit_code(outcome["status"])
    except BaseException:  # noqa: BLE001
        code = EXIT_STATE_UNKNOWN
    answer = _guarded(_answer, args, mode, report, outcome, code)
    return code if answer is None else answer


def _answer(args, mode, report, outcome, code):
    """Say the outcome (stderr), and return the answer: *code*, or under
    --json the document as a best-effort ``Report`` (#3558 P2)."""
    if outcome["message"] and outcome["status"] != "applied":
        _guarded(_say, f"ERROR: {outcome['message']}")
    doc = (_guarded(_apply_envelope, args, mode, report, outcome, code)
           if args.json else None)
    return _emit(doc, code, delivery="best_effort")


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
