"""Render both sides of a config change and compare what they render to (ADR-037).

config-diff compares the rendered output of the base and PR conf.d trees, not
the YAML: each side is rendered by the two programs that turn conf.d into what
runs — `da-guard served-values` (what the exporter's /metrics serves per
tenant) and the route generator's `--output-configmap` (the whole Alertmanager
configuration). Nothing here reads conf.d itself, beyond asking
`_lib_confd.iter_config_files` whether a side has any config file at all.

`compare(base_dir, pr_dir, at)` returns a `RenderDiff` with one `ViewResult`
per view (`served` and `routes`), each `computed` (with its changes),
`not_computed` (the PR side, or the tool, failed: no result) or `not_compared`
(the base side's configuration is broken, so there is nothing sound to compare
against). `RenderDiff.exit_code` maps that to 0 / 1 / 2 as ADR-037 decision 4
lays down:

* a view that is `not_computed` → 2;
* otherwise a change, or a view that is `not_compared` → 1;
* otherwise 0.

A failure is the configuration's (`kind="config"`) only when it is one of:
served-values exits 3 (a file does not decode or cannot be read), da-guard
accepts the arguments but exits 2 without a Go panic (a tree the exporter's
load rejects, e.g. a tenant declared twice), or the route generator rejects the
tree (exit 1 without a traceback, or exit 2 with its routing-tree refusal).
Anything else is the tool's (`kind="tool"`) and is never downgraded. A side
with no conf.d, or no config file in it, is not rendered: as the base it is an
empty configuration (first import), as the PR side it is `not_computed`.

The route tree is compared node by node. A node's identity is the path of
matchers from the root to it, so a receiver renamed by the generator does not
read as a moved route; siblings with identical matchers are paired in order
(`#1`, `#2`, …). A node belongs to the tenant of the first `tenant="X"`
matcher on its path, else to `PLATFORM`. A receiver whose definition changed
belongs to every tenant whose route (on either side) points at it; fields that
may carry credentials are reported as changed with both values masked — in a
receiver and in served-values alike (`routing` carries the tenant's
receiver, compared as the key `_routing`; `unserved` may carry a routing key
as written).
`RenderDiff.secrets` holds what the credential fields of every render held
(both sides, both views, whichever rendered), so a report can mask the same
string where it shows up in a field not named like a credential — a YAML
alias or a copy puts it there, and the renders cannot tell (#2865).
Inhibit rules are compared as a multiset, each belonging to the tenant its
`tenant="X"` matcher names. The severity dedup rules name no tenant (#3899:
the same rules for every tenant; #4097: two of them); when one changes only in its target's
`tenant!~"a|b"` exclusion list, the change belongs to each tenant that list
gained or lost — one removed / added pair per such tenant — not to the
platform.

served-values is compared per tenant and per field (`values`, `severities`,
`state_filters`, `unserved`, `dropped`, `schedules`): one `ValueChange` per
key whose reading differs, with the readings of both sides.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, NamedTuple

_TOOLS = Path(__file__).resolve().parent
for _p in (_TOOLS, _TOOLS.parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _lib_confd  # noqa: E402
import _lib_consumer_read  # noqa: E402  (ADR-036 §12: the generator's ConfigMap, read its consumers' way)
import _lib_tenant_values as tv  # noqa: E402
from _lib_label import child_line, peer_text  # noqa: E402  (#4774: one line of a child's text)
import _lib_key_verdict as kv  # noqa: E402  (#4600: what the base side has that this version refuses)
from _lib_redact import REDACTED, Secrets, credential_values, is_secret_field  # noqa: E402

PLATFORM = "(platform)"
MASKED = REDACTED
VIEW_SERVED = "served"
VIEW_ROUTES = "routes"
# The route generator ships beside this module: in the repo both live in
# scripts/tools/ops/, in the da-tools image every tool sits in one directory.
GENERATOR = _TOOLS / "generate_alertmanager_routes.py"
#: Run by path, not imported, so declared for the da-tools image
#: (scripts/tools/lint/_shipped_set.py reads it).
SHIPS_WITH = ("scripts/tools/ops/generate_alertmanager_routes.py",)
DEFAULT_TIMEOUT = 600
# What the route generator renders for a tree with no tenant: it writes no
# file at all, so there is no route, receiver or inhibit rule.
EMPTY_ROUTES: dict[str, Any] = {"route": {}, "receivers": [], "inhibit_rules": []}

# The reserved keys whose value is (or carries) a receiver: written as text
# the exporter does not serve, the whole text is taken as a credential.
ROUTING_TEXT_KEYS = frozenset({"_routing", "_routing_defaults", "_routing_enforced"})
ROUTE_ATTRS = ("receiver", "group_by", "group_wait", "group_interval", "repeat_interval", "continue")
SERVED_FIELDS = ("values", "routing", "severities", "state_filters", "time_boxes", "unserved", "dropped",
                 "schedules")
_TENANT_MATCHER = re.compile(r'^\s*tenant\s*=\s*"?(.*?)"?\s*$')
# One Alertmanager matcher: name, operator, value (quoted or not).
_MATCHER = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(=~|!~|!=|=)\s*(?:"((?:[^"\\]|\\.)*)"|(.*?))\s*$')
# The route generator's refusal of a tree's shape (exit 2, ADR-017 Decision 9).
GENERATOR_TREE_REFUSAL = "routing-tree error(s)"


class RenderFailure(NamedTuple):
    kind: str    # "config" | "tool"
    reason: str  # one line, for the report


class RenderError(Exception):
    def __init__(self, failure: RenderFailure) -> None:
        super().__init__(failure.reason)
        self.failure = failure


class RouteChange(NamedTuple):
    tenant: str
    path: tuple[str, ...]          # matcher path, each step "m1, m2" (sorted) plus "#n" for a repeat
    kind: str                      # "added" | "removed" | "changed"
    changes: dict[str, tuple[Any, Any]]  # attribute -> (base, pr); for added / removed the node's attributes


class ReceiverChange(NamedTuple):
    name: str
    tenants: tuple[str, ...]       # sorted; PLATFORM when only platform routes point at it
    kind: str                      # "added" | "removed" | "changed"
    changes: dict[str, tuple[Any, Any]]  # dotted field path -> (base, pr), credentials MASKED


class InhibitChange(NamedTuple):
    tenant: str
    kind: str                      # "added" | "removed"
    rule: dict[str, Any]


class ValueChange(NamedTuple):
    tenant: str
    field: str                     # one of SERVED_FIELDS, or "tenant" for a tenant added / removed
    key: str
    base: Any                      # None when absent on that side
    pr: Any


class ViewResult(NamedTuple):
    status: str                    # "computed" | "not_computed" | "not_compared"
    reason: str                    # "" when computed
    changes: tuple = ()
    # What `compare`'s `served_report` made of the two renders, when computed.
    # The renders themselves are not kept: they hold credentials unmasked.
    report: Any = None


class RefusedSetting(NamedTuple):
    """A setting on the base side that this version's whole-tree gates refuse
    (`base_verdict`). `key` is "" and `tenants` () when the refusal names no key."""
    file: str | None
    key: str
    tenants: tuple[str, ...]
    line: str                      # one line, as the gates print it


class RenderDiff(NamedTuple):
    at: str
    served: ViewResult
    routes: ViewResult
    # The values the renders' credential fields hold, for masking them where
    # else they occur (`_lib_redact.mask_values`); its repr hides them.
    secrets: Secrets = Secrets()
    # `base_verdict` of the base side (its `changes` are `RefusedSetting`s);
    # None when not asked: a first import, or no view rendered the base side.
    base_verdict: ViewResult | None = None

    @property
    def exit_code(self) -> int:
        views = (self.served, self.routes)
        # The base verdict's settings are named, not counted (#4600): only
        # its not being had is no result.
        verdict = self.base_verdict
        if any(v.status == "not_computed" for v in views) or (
                verdict is not None and verdict.status == "not_computed"):
            return 2
        if any(v.status == "not_compared" or v.changes for v in views):
            return 1
        return 0


# ── rendering ───────────────────────────────────────────────────────────


def has_config(conf_d: str | os.PathLike[str]) -> bool:
    """Whether `conf_d` is a directory holding any config file — an entry
    whose role is `config` in `da-guard parse-tree --list-only`'s listing
    (#3206). Raises `_lib_parse_tree.ParseTreeError` (no usable da-guard)."""
    return next(iter(_lib_confd.iter_config_files(conf_d)), None) is not None


def render_served(conf_d: str | os.PathLike[str], at: str, *, binary: str | None = None,
                  timeout: float = DEFAULT_TIMEOUT) -> dict[str, tv.TenantValues]:
    """served-values for every tenant at `at`, with the whole day's schedules
    and what each `disable` does (ADR-038 decision 8).
    Raises `RenderError` classified as described in the module docstring."""
    try:
        return tv.load_served_tree(conf_d, at=at, binary=binary, timeout=timeout,
                                   schedules=True, disable_effects=True).tenants
    except tv.ParseFailedError as e:
        # The exporter's own reason for each file it skips (da-guard's
        # stderr), not only that it skipped one: the reader has to fix it.
        files = e.parse_failed or [os.path.basename(e.path)]
        why = [peer_text(ln, keep_end=True) for ln in e.stderr_lines if any(f in ln for f in files)]
        raise RenderError(RenderFailure(
            "config", "; ".join([f"served-values: {e}"] + why))) from e
    except tv.DaGuardNotFoundError as e:
        raise RenderError(RenderFailure("tool", f"served-values: {e}")) from e
    except tv.DaGuardError as e:
        raise RenderError(_da_guard_failure(e, "served-values")) from e


def _da_guard_failure(e: tv.DaGuardError, what: str) -> RenderFailure:
    """A da-guard subcommand's failure, classified as the module docstring
    lays down: exit 2 from a da-guard that accepts the arguments is the
    tree's (#2725); a timeout, a signal or a panic carries no code we can trust."""
    panic = "goroutine " in e.stderr and any(
        ln.startswith("panic:") for ln in e.stderr.splitlines())
    tree = not e.binary_fault and e.returncode == 2 and not panic
    # da-guard's own last word (e.g. which tenant is declared twice): the
    # reader has to know what to fix, not only that it exited 2.
    # da-guard names the file to fix at the end of its line: the end is kept.
    last = child_line(e.stderr, last=True, keep_end=True)
    return RenderFailure("config" if tree else "tool",
                         "; ".join(x for x in (f"{what}: {e.message}", last) if x))


def base_verdict(conf_d: str | os.PathLike[str], at: str, *, binary: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT, reader: Any = None) -> ViewResult:
    """What on the base side this version's whole-tree gates refuse (#4600):
    `da-guard key-verdict`'s blocking findings — Go's one rule, which
    validate-config and the route generator's `--validate` read too — as
    `RefusedSetting`s in a `computed` result (none: the gates take the tree).

    Such a setting renders as if it were not written: the renders do not read
    it. Both sides are rendered by this version, so a change it takes part in
    is what this version renders; the report names these settings beside the
    changes, because a live exporter that is older may still read them (a
    removed field rewritten in its new form reads like a new declaration).
    Asked of the base side only: the PR side's refusal is validate-config's.

    `not_computed` when the verdict cannot be had (the tool's failure).
    *reader*: the caller's `_lib_parse_cache.ConfdReader` of `conf_d`, so the
    rules check does not index the tree a second time (#3206)."""
    from _lib_parse_tree import ParseTreeError  # lazy, as compare's
    from _lib_validation import ShapeError
    from policy_engine import InvalidPolicyRules

    def rel(path):
        # Root-relative slash paths, as the verdict's own findings name files.
        try:
            r = os.path.relpath(path, conf_d)
        except ValueError:
            return str(path)
        return str(path) if r.startswith("..") else r.replace(os.sep, "/")

    def whole(entries):
        return ViewResult("computed", "", tuple(RefusedSetting(f, k, (), ln) for f, k, ln in entries))

    try:
        verdict = kv.judge_tree(conf_d, at=at, binary=binary, timeout=timeout, reader=reader)
    except tv.DaGuardNotFoundError as e:
        return ViewResult("not_computed", f"key-verdict: {e}")
    except tv.ParseFailedError as e:
        # Every file the load skips, named as the verdict names files. The
        # verdict of the rest is not read: served-values skips the same files
        # first, so a compared base never gets here.
        files = e.parse_failed or [rel(e.path)]
        return whole((f, "", f"{f}: does not decode (da-guard key-verdict: parse_failed)")
                     for f in files)
    except tv.DaGuardError as e:
        # Any other exit is no result: the tree's own refusals (a non-UTF-8
        # name, a tenant declared twice) stop served-values first, so on a
        # base it rendered there is nothing sound to name — when in doubt,
        # block (ADR-037 decision 4).
        return ViewResult("not_computed", _da_guard_failure(e, "key-verdict").reason)
    except InvalidPolicyRules as e:
        # The rules a whole-tree gate loads first do not read: it refuses the tree.
        return whole([(rel(e.source), "_policies",
                       f"{rel(e.source)}: `_policies` does not read: " + "; ".join(e.problems))])
    except tv.YamlFileError as e:
        # The policy rules' carrier does not read as a file (its parse-tree
        # entry is unreadable): the tree's, as a file served-values skips is.
        return whole([(rel(e.path), "_policies", f"{rel(e.path)}: `_policies` does not read: {e.cause}")])
    except (ParseTreeError, ShapeError) as e:
        return ViewResult("not_computed", f"key-verdict: {' '.join(str(e).split())}")
    return ViewResult("computed", "", tuple(
        RefusedSetting(f.file, f.key, tuple(f.tenants), kv.finding_line(f, 5))
        for f in verdict.findings if f.blocks))


def render_routes(conf_d: str | os.PathLike[str], *,
                  timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """The Alertmanager configuration the route generator writes for `conf_d`.
    Raises `RenderError` classified as described in the module docstring."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "alertmanager-configmap.yaml"
        cmd = [sys.executable, str(GENERATOR), "--config-dir", str(conf_d),
               "--output-configmap", "-o", str(out)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", check=False, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise RenderError(RenderFailure("tool", f"route generator did not finish within {timeout}s")) from e
        except OSError as e:
            raise RenderError(RenderFailure("tool", f"route generator could not be run: {e}")) from e
        if proc.returncode != 0:
            # Its refusal is on stderr (`FAIL:` and the files it names), or on
            # stdout ("No valid routes or inhibit rules generated."), its last
            # stderr line then being any WARN / INFO: both, when there is no FAIL.
            last = _refusal(proc.stderr) or "; ".join(
                x for x in (child_line(proc.stdout, last=True, keep_end=True),
                            child_line(proc.stderr, last=True, keep_end=True)) if x)
            crashed = "Traceback (most recent call last)" in proc.stderr
            refused = (proc.returncode == 1
                       or (proc.returncode == 2 and GENERATOR_TREE_REFUSAL in proc.stderr))
            kind = "config" if refused and not crashed else "tool"
            said = f"route generator exited {proc.returncode}: {last}"
            # #3724: a tree a declared input named that changed since its
            # judgement (the child saw it gone) is the run's refusal — never
            # one part of the diff left "not computed".
            import _lib_parse_cache  # lazy, as the other readers here
            _lib_parse_cache.refuse_changed(conf_d, said)
            raise RenderError(RenderFailure(kind, said))
        if not out.exists():
            # Nothing written at rc 0. Since #1211 gap 2 a tree with no tenant
            # is still written (the base and the platform routes), so this is
            # only reached if the generator stops writing one again.
            return dict(EMPTY_ROUTES)
        # ADR-036 §12 (#3206): the ConfigMap as kubectl reads it (da-crdecode),
        # its alertmanager.yml as Alertmanager loads it (da-read alertmanager).
        # The generator already put that text past Alertmanager's loader, so
        # any failure here is the tool's, never the configuration's.
        try:
            docs = _lib_consumer_read.kubernetes_documents(str(out))
            data = docs[0].get("data") if len(docs) == 1 else None   # objects (#3426)
            inner = data.get("alertmanager.yml") if isinstance(data, dict) else None
            if not isinstance(inner, str):
                raise ValueError("no string data.alertmanager.yml in one ConfigMap")
            cfg = _lib_consumer_read.alertmanager_config(inner)
            if not isinstance(cfg.get("route"), dict):
                raise ValueError("no route tree")
        except _lib_consumer_read.ConsumerReadError as e:
            raise RenderError(RenderFailure(
                "tool", "route generator output could not be read its consumers' way ("
                + e.detail() + ")")) from e
        except ValueError as e:
            raise RenderError(RenderFailure(
                "tool", f"route generator output is not an Alertmanager ConfigMap ({e})")) from e
        return cfg


def _refusal(stderr: str) -> str:
    """The generator's `FAIL:` line and the lines under it that name a file
    (`  db-a.yaml: is a directory, ...`), joined: its last line is a generic
    warning that names none, and a reviewer has to know which file to fix."""
    lines = stderr.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("FAIL:"):
            named = []
            for x in lines[i + 1:]:
                if not x.startswith("  "):
                    break
                if not x.strip().startswith("\u26d4"):
                    named.append(x.strip())
            return "; ".join([ln.strip()] + named)
    return ""


# ── comparing ───────────────────────────────────────────────────────────


def compare(base_dir: str | os.PathLike[str], pr_dir: str | os.PathLike[str], at: str, *,
            binary: str | None = None, timeout: float = DEFAULT_TIMEOUT,
            served_report: Callable[[dict, dict], Any] | None = None,
            has: "tuple[bool, bool] | None" = None, base_reader: Any = None) -> RenderDiff:
    """Render both sides and compare them (see the module docstring).

    `has` is `(base has a config file, PR side has one)` when the caller
    already read both sides' parse-tree documents (#3206: from those
    documents' entries, so no second listing); None asks `has_config`.

    `served_report(base, pr)`, given, is called with the two sides' served
    tenants when that view is computed, and its result kept as the view's
    `report` — for a report that reads the renders itself without rendering
    them again. It must mask what it keeps: the renders are not masked.

    `base_reader`, given, is the caller's `_lib_parse_cache.ConfdReader` of
    the base side, for `base_verdict` (#3206: no second parse-tree run)."""
    from _lib_parse_tree import ParseTreeError, use_da_guard  # lazy: runs da-guard
    try:
        with use_da_guard(binary, timeout):
            base_has, pr_has = has if has is not None else (has_config(base_dir),
                                                             has_config(pr_dir))
    except ParseTreeError as e:
        miss = ViewResult("not_computed", f"cannot list the conf.d through `da-guard "
                                          f"parse-tree --list-only`: {' '.join(str(e).split())}")
        return RenderDiff(at, miss, miss)
    if not pr_has:
        reason = f"PR side: {pr_dir} has no config file"
        miss = ViewResult("not_computed", reason)
        return RenderDiff(at, miss, miss)
    first_import = not base_has
    secrets: set[str] = set()
    def view(render_side, empty, diff, report=None) -> ViewResult:
        def render(d):
            out = render_side(d)
            secrets.update(credentials(out))
            return out

        try:
            pr = render(pr_dir)
        except RenderError as e:
            return ViewResult("not_computed", f"PR side: {e.failure.reason}")
        if first_import:
            base = empty()
        else:
            try:
                base = render(base_dir)
            except RenderError as e:
                if e.failure.kind == "tool":
                    return ViewResult("not_computed", f"base side: {e.failure.reason}")
                return ViewResult("not_compared", f"base side does not render: {e.failure.reason}")
        return ViewResult("computed", "", tuple(diff(base, pr)),
                          report(base, pr) if report else None)

    served = view(lambda d: render_served(d, at, binary=binary, timeout=timeout),
                  dict, diff_served, served_report)
    routes = view(lambda d: render_routes(d, timeout=timeout),
                  lambda: dict(EMPTY_ROUTES), diff_routes)
    # #4600: asked once, and only of a base side some view compared against.
    verdict = None
    if not first_import and "computed" in (served.status, routes.status):
        verdict = base_verdict(base_dir, at, binary=binary, timeout=timeout, reader=base_reader)
    return RenderDiff(at, served, routes, Secrets(secrets), verdict)


def credentials(render: Any) -> set[str]:
    """What the credential fields of one render (served tenants, or an
    Alertmanager configuration) hold; a routing key's text as written
    whole when it is one of ROUTING_TEXT_KEYS (`_routing_profile` names a
    profile, it holds no receiver). A `TenantValues` is a tuple, walked into
    like a list: its own field names name no credential."""
    return credential_values(render, text_key=ROUTING_TEXT_KEYS.__contains__)


def _served_field(t: tv.TenantValues, field: str) -> dict[str, Any]:
    """One field of a tenant's served values, keyed: `routing` is the one
    value of the key `_routing`, so its changes read `_routing.<leaf>`."""
    if field == "routing":
        return {} if t.routing is None else {"_routing": t.routing}
    return getattr(t, field) or {}


def diff_served(base: dict[str, tv.TenantValues], pr: dict[str, tv.TenantValues]) -> list[ValueChange]:
    out: list[ValueChange] = []
    for tenant in sorted(set(base) | set(pr)):
        b, p = base.get(tenant), pr.get(tenant)
        if b is None or p is None:
            out.append(ValueChange(tenant, "tenant", tenant, b is not None or None, p is not None or None))
            continue
        for field in SERVED_FIELDS:
            bm, pm = _served_field(b, field), _served_field(p, field)
            for key in sorted(set(bm) | set(pm), key=str):
                bv, pv = bm.get(key), pm.get(key)
                if _canon(bv) == _canon(pv):
                    continue
                if isinstance(bv, dict) or isinstance(pv, dict):
                    # Leaf by leaf, so a credential inside (the receiver of
                    # `_routing`) is masked like a receiver's.
                    for leaf, (lb, lp) in _field_changes(bv if isinstance(bv, dict) else {},
                                                         pv if isinstance(pv, dict) else {}).items():
                        out.append(ValueChange(tenant, field, f"{key}.{leaf}", lb, lp))
                elif _secret_key(str(key)) or (
                        # A reserved key the exporter does not serve arrives
                        # as the text written; whatever its name, a receiver
                        # in it is text no key-name rule can see into.
                        field == "unserved" and str(key).startswith("_")
                        and (isinstance(bv, str) or isinstance(pv, str))):
                    out.append(ValueChange(tenant, field, key, _mask(bv), _mask(pv)))
                else:
                    out.append(ValueChange(tenant, field, key, bv, pv))
    return out


def diff_routes(base: dict[str, Any], pr: dict[str, Any]) -> list:
    """Route nodes, then receivers, then inhibit rules."""
    out: list = []
    bn, pn = flatten_routes(base), flatten_routes(pr)
    for path in sorted(set(bn) | set(pn)):
        b, p = bn.get(path), pn.get(path)
        tenant = tenant_of_path(path)
        if b is None:
            out.append(RouteChange(tenant, path, "added", {a: (None, v) for a, v in p.items()}))
        elif p is None:
            out.append(RouteChange(tenant, path, "removed", {a: (v, None) for a, v in b.items()}))
        else:
            changed = {a: (b.get(a), p.get(a)) for a in ROUTE_ATTRS if _canon(b.get(a)) != _canon(p.get(a))}
            if changed:
                out.append(RouteChange(tenant, path, "changed", changed))

    users: dict[str, set[str]] = {}
    for nodes in (bn, pn):
        for path, attrs in nodes.items():
            if attrs.get("receiver"):
                users.setdefault(attrs["receiver"], set()).add(tenant_of_path(path))
    br, pr_ = _receivers(base), _receivers(pr)
    for name in sorted(set(br) | set(pr_)):
        b, p = br.get(name), pr_.get(name)
        if _canon(b) == _canon(p):
            continue
        tenants = tuple(sorted(users.get(name) or {PLATFORM}))
        kind = "added" if b is None else "removed" if p is None else "changed"
        out.append(ReceiverChange(name, tenants, kind, _field_changes(b or {}, p or {})))

    bi, pi = _inhibit_counts(base), _inhibit_counts(pr)
    removed: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    for key in sorted(set(bi) | set(pi)):
        n = pi.get(key, 0) - bi.get(key, 0)
        (added if n > 0 else removed).extend(json.loads(key) for _ in range(abs(n)))
    for old, new in _exclusion_pairs(removed, added):
        # #3899: the same dedup rules for every tenant, a tenant set to `disable`
        # in their `tenant!~` list — the change belongs to the tenants that list
        # gained or lost, not to the platform.
        for tenant in sorted(_excluded_tenants(old) ^ _excluded_tenants(new)):
            out.append(InhibitChange(tenant, "removed", old))
            out.append(InhibitChange(tenant, "added", new))
    out.extend(InhibitChange(_tenant_of_rule(r), "removed", r) for r in removed)
    out.extend(InhibitChange(_tenant_of_rule(r), "added", r) for r in added)
    return out


#: A target matcher excluding tenants: `tenant!~"<alternation>"`, the
#: value in matcher quoting (``\\`` / ``\"``) — the generator's exclusion list.
_TENANT_EXCLUSION = re.compile(r'^\s*tenant\s*!~\s*"((?:[^"\\]|\\.)*)"\s*$')


def _exclusion_parts(rule: dict[str, Any]) -> tuple[str, set[str]] | None:
    """*rule* without its target's ``tenant!~`` matcher (canonical JSON), and
    the tenants that matcher excludes — None when its value is not an
    alternation of literal tenant ids (then it is not attributed)."""
    targets = rule.get("target_matchers")
    if not isinstance(targets, list):
        return None
    rest, excluded = [], set()
    for m in targets:
        hit = _TENANT_EXCLUSION.match(m) if isinstance(m, str) else None
        if hit is None:
            rest.append(m)
            continue
        value = re.sub(r'\\(.)', r'\1', hit.group(1))  # matcher quoting
        for alt in value.split("|"):
            literal = re.sub(r"\\(.)", r"\1", alt)       # regex escaping
            if not literal or re.escape(literal).replace("\\-", "-") != alt:
                return None
            excluded.add(literal)
    return _canon({**rule, "target_matchers": rest}), excluded


def _excluded_tenants(rule: dict[str, Any]) -> set[str]:
    parts = _exclusion_parts(rule)
    return parts[1] if parts else set()


def _exclusion_pairs(removed: list[dict[str, Any]], added: list[dict[str, Any]]
                     ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Pop from *removed* / *added* each pair of rules that differ only in
    their ``tenant!~`` exclusion list (in place), and return the pairs."""
    pairs = []
    for new in list(added):
        np = _exclusion_parts(new)
        if np is None:
            continue
        for old in removed:
            op = _exclusion_parts(old)
            if op is not None and op[0] == np[0] and op[1] != np[1]:
                pairs.append((old, new))
                removed.remove(old)
                added.remove(new)
                break
    return pairs


def flatten_routes(cfg: dict[str, Any]) -> dict[tuple[str, ...], dict[str, Any]]:
    """Every route node keyed by its matcher path (the root is `()`)."""
    out: dict[tuple[str, ...], dict[str, Any]] = {}

    def children(node: dict[str, Any]) -> list[dict[str, Any]]:
        # #2519: with per-tenant enforced routing the merge puts the routes
        # below the enforced ones under one matcher-less route to the SAME
        # receiver, standing in for the root. It is not a level of its own:
        # its children are the node's children (the same routes, not moved).
        # Only the LAST child: an earlier matcher-less route without
        # `continue` takes every alert before its later siblings, a real
        # difference the comparison must keep.
        out_: list[dict[str, Any]] = []
        kids = node.get("routes") or []
        for i, child in enumerate(kids):
            if (i == len(kids) - 1 and not _matchers(child) and not child.get("continue")
                    and child.get("receiver") in (None, node.get("receiver"))
                    and set(child) <= {"receiver", "routes"}):
                out_.extend(children(child))
            else:
                out_.append(child)
        return out_

    def walk(node: dict[str, Any], path: tuple[str, ...]) -> None:
        out[path] = {a: node[a] for a in ROUTE_ATTRS if a in node}
        seen: dict[str, int] = {}
        for child in children(node):
            step = ", ".join(_matchers(child))
            n = seen.get(step, 0)
            seen[step] = n + 1
            walk(child, path + ((f"{step} #{n + 1}" if n else step),))

    walk(cfg.get("route") or {}, ())
    return out


def _matchers(node: dict[str, Any]) -> list[str]:
    out = [_normal_matcher(str(m)) for m in node.get("matchers") or []]
    out += [f'{k}="{v}"' for k, v in (node.get("match") or {}).items()]
    out += [f'{k}=~"{v}"' for k, v in (node.get("match_re") or {}).items()]
    return sorted(out)


def _normal_matcher(m: str) -> str:
    """`name op "value"`: the spellings Alertmanager reads as one matcher
    (spaces, an unquoted value) compare equal."""
    hit = _MATCHER.match(m)
    if not hit:
        return m.strip()
    name, op, quoted, bare = hit.groups()
    value = quoted if quoted is not None else (bare or "").replace('"', '\\"')
    return f'{name}{op}"{value}"'


def tenant_of_path(path: tuple[str, ...]) -> str:
    for step in path:
        for m in step.split(", "):
            t = _tenant_of_matcher(m.split(" #")[0])
            if t is not None:
                return t
    return PLATFORM


def _tenant_of_matcher(m: str) -> str | None:
    if "=~" in m or "!=" in m or "!~" in m:
        return None
    hit = _TENANT_MATCHER.match(m)
    return hit.group(1) if hit else None


def _tenant_of_rule(rule: dict[str, Any]) -> str:
    for side in ("source_matchers", "target_matchers"):
        for m in rule.get(side) or []:
            t = _tenant_of_matcher(str(m))
            if t is not None:
                return t
    for side in ("source_match", "target_match"):
        t = (rule.get(side) or {}).get("tenant")
        if t is not None:
            return str(t)
    return PLATFORM


def _receivers(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(r.get("name")): r for r in cfg.get("receivers") or [] if isinstance(r, dict)}


def _inhibit_counts(cfg: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rule in cfg.get("inhibit_rules") or []:
        key = _canon(rule)
        counts[key] = counts.get(key, 0) + 1
    return counts


def _field_changes(base: dict[str, Any], pr: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    """Leaf-by-leaf changes of a receiver; a credential-shaped field is masked."""
    bl, pl = _leaves(base), _leaves(pr)
    out: dict[str, tuple[Any, Any]] = {}
    for path in sorted(set(bl) | set(pl)):
        b, p = bl.get(path), pl.get(path)
        if _canon(b) == _canon(p):
            continue
        if any(_secret_key(part) for part in path.split(".") if not part.isdigit()):
            b, p = _mask(b), _mask(p)
        out[path] = (b, p)
    return out


def _secret_key(name: str) -> bool:
    """A field that may hold a credential: by its name, or a routing key as a
    whole (its value as written may be a receiver with a URL in it)."""
    return is_secret_field(name) or name.startswith("_routing")


def _mask(v: Any) -> Any:
    return None if v is None else MASKED


def _leaves(node: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            out.update(_leaves(v, f"{prefix}.{k}" if prefix else str(k)))
        return out
    if isinstance(node, list) and any(isinstance(x, (dict, list)) for x in node):
        out = {}
        for i, v in enumerate(node):
            out.update(_leaves(v, f"{prefix}.{i}"))
        return out
    return {prefix: node}


def _canon(v: Any) -> str:
    return json.dumps(v, sort_keys=True, default=_jsonable)


def _jsonable(v: Any) -> Any:
    if hasattr(v, "_asdict"):
        return v._asdict()
    if isinstance(v, (tuple, set)):
        return list(v)
    return str(v)
