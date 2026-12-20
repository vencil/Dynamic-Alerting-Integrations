#!/usr/bin/env python3
"""diagnose.py — Quick health check for a tenant's MariaDB and monitoring stack.

Usage:
  # 本地開發 (透過 port-forward)
  kubectl port-forward svc/prometheus 9090:9090 -n monitoring &
  python3 diagnose.py db-a

  # 叢集內執行 (K8s Job / Pod)
  python3 diagnose.py db-a \
    --prometheus http://prometheus.monitoring.svc.cluster.local:9090

  # 多叢集 (Thanos / VictoriaMetrics)
  python3 diagnose.py db-a \
    --prometheus http://thanos-query.monitoring.svc:9090

Returns JSON: {"status": "healthy"|"error", "tenant", ...}

需求:
  - Prometheus Query API 必須可從腳本執行位置存取
    * 叢集內: K8s Service (http://prometheus.monitoring.svc.cluster.local:9090)
    * 叢集外: port-forward 或 Ingress
    * 多叢集: Thanos Query / VictoriaMetrics 等統一查詢端點亦可
"""
from __future__ import annotations

import argparse
import contextlib
import contextvars
import inspect
import os
import sys
import time
from pathlib import Path
from typing import NamedTuple

# Add script dir to path for lib imports
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_i18n import lookup  # noqa: E402  (the one text-table lookup)
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
# #3133: the lib's raising reader (shape checked, samples read once).
from _lib_prometheus import QueryError, label_value, prometheus_instant  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, CallerError, Report)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_paths import require_dir  # noqa: E402  (#3276 / #3392)
import _lib_input  # noqa: E402
from _lib_io import safe_label  # noqa: E402  (#1538 output-layer escaping)
from _lib_metric_sources import TENANT_EXPORTER_JOB  # noqa: E402  (#3720)
# ADR-006 (#1200): the label that says which cluster a series came from.
from _lib_cluster_identity import CLUSTER_IDENTITY_LABEL  # noqa: E402
from _lib_kubectl import KubectlError, kubectl_list, kubectl_logs  # noqa: E402  (#3349)
# #2526 / #2547: the tenant's resolution is threshold-exporter's own
# (`da-guard effective`); see resolve_inheritance_chain.
from _lib_parse_tree import KeySpellings  # noqa: E402
from _lib_tenant_values import (  # noqa: E402
    EffectiveTree,
    ServedTree,
    ServedValuesError,
    exit_on_served_values_error,
    key_spellings,
    load_effective_tree,
    load_served_tree,
)
from _lib_io import exit_on_yaml_file_error  # noqa: E402  (#1654)
# ADR-036 step 4 (#2906): `optional_overrides` through `da-guard parse-tree`.
import _lib_parse_cache  # noqa: E402
import _lib_parse_tree  # noqa: E402
from _lib_parse_tree import FileUnreadable  # noqa: E402

# Language detection for bilingual help
_LANG = detect_cli_lang()

# Bilingual help strings
_HELP = {
    'description': {
        'zh': '租戶的 MariaDB 和監控堆棧的快速健康檢查',
        'en': "Quick health check for a tenant's MariaDB and monitoring stack"
    },
    'tenant': {
        'zh': '租戶 ID (例如 db-a)',
        'en': 'Tenant ID (e.g. db-a)'
    },
    'prometheus': {
        'zh': 'Prometheus Query API URL (預設: $PROMETHEUS_URL，否則 http://localhost:9090; 叢集內建議用 http://prometheus.monitoring.svc.cluster.local:9090)',
        'en': 'Prometheus Query API URL (default: $PROMETHEUS_URL, else http://localhost:9090; for in-cluster, use http://prometheus.monitoring.svc.cluster.local:9090)'
    },
    'config_dir': {
        'zh': '租戶配置目錄路徑 (conf.d/)，用於設定檔查詢',
        'en': 'Path to tenant config directory (conf.d/) for profile lookup'
    },
    'show_inheritance': {
        'zh': '顯示詳細的三層繼承鏈解析 (需要 --config-dir)',
        'en': 'Show detailed three-layer inheritance chain resolution (requires --config-dir)'
    },
    'cluster': {
        'zh': '目前 kubectl context 是哪個叢集（da_cluster 值）。跨多個叢集的租戶只有指定它才做 Pod 檢查；mariadb 租戶的值要是它 exporter 序列或宣告裡的叢集，否則結束碼 2',
        'en': 'The cluster (da_cluster value) the current kubectl context is. A tenant in several clusters gets a Pod check only with it; for a mariadb tenant the value must be a cluster of its exporter series or declaration, else exit 2'
    }
}


def _h(key: str) -> str:
    """Get help text in detected language."""
    return lookup(_HELP, key, _LANG)


class CommandTimeoutError(OSError):
    """The caller's deadline had passed before kubectl could be started.

    An environment failure like `KubectlError` (rc 2), not a finding about
    the tenant (#2968): the CLI prints one line, batch_diagnose marks the
    tenant `_environment_error`. Deliberately NOT a FileNotFoundError
    subclass, so batch_diagnose has to name it rather than let it fall into
    its generic OSError branch (rc 1). A kubectl that was started and gave no
    answer in its budget is `KubectlError` (#3349).
    """


# #2968: the time budget a caller (batch_diagnose) puts on everything check()
# runs: `(at, grace)`, `at` a time.monotonic() value. None — the default, and
# what a lone `da-tools diagnose` runs with — leaves each call at its own cap.
#
# ⚠️ A ContextVar rather than a parameter, so check()'s signature and every
# test double of it stay as they are. The price is that it is implicit:
#   - A new thread does NOT inherit it (each thread starts from an empty
#     context on the Pythons this supports), which is why batch_diagnose sets
#     it INSIDE the tenant's own thread. Should check() ever start a thread of
#     its own, run that thread's target under contextvars.copy_context(), or
#     the deadline silently stops applying there.
#   - Only the direct child is killed when its budget runs out
#     (subprocess's own timeout). A process kubectl itself starts — an exec
#     credential plugin such as `aws eks get-token`, gke-gcloud-auth-plugin,
#     kubelogin — is not, and may outlive the run. Killing the whole process
#     group (start_new_session + killpg) is deferred until a plugin orphan is
#     actually reported: detaching the child from the foreground group makes
#     Ctrl-C leave it running instead.
_DEADLINE: contextvars.ContextVar[tuple[float, float] | None] = contextvars.ContextVar(
    "diagnose_deadline", default=None)
# How long before the caller's deadline a subprocess is made to give up, so
# subprocess kills and reaps it while the caller is still waiting on the
# thread. A conservative margin, not a measured threshold: 0 left no orphan
# kubectl in 35 stressed runs either. batch_diagnose shrinks it for a
# --timeout too short to leave the subprocess any time (min(this, timeout/4)).
# ⚠️ No guarantee below that: with a --timeout under about 0.5s, or a heavily
# loaded machine, the shrunken grace can be too short for fork/exec plus the
# kill, and a kubectl may still outlive the run (measured under 8 busy loops
# on 4 cores: --timeout 0.05 left 10 of 80, 0.3 left 3 of 80, 0.5+ none).
DEADLINE_GRACE_S = 0.5
KUBECTL_TIMEOUT_S = 120
PROMETHEUS_TIMEOUT_S = inspect.signature(
    prometheus_instant).parameters["timeout"].default


@contextlib.contextmanager
def deadline(at: float, *, grace: float = DEADLINE_GRACE_S):
    """Bound every kubectl read / query_prometheus in this context (this thread
    only — see _DEADLINE) by `at`, a time.monotonic() value; a subprocess is
    given up to `grace` seconds less."""
    token = _DEADLINE.set((at, grace))
    try:
        yield
    finally:
        _DEADLINE.reset(token)


def _time_left(with_grace: bool) -> float | None:
    """Seconds before the deadline (minus its grace when asked), or None."""
    bound = _DEADLINE.get()
    if bound is None:
        return None
    at, grace = bound
    return at - time.monotonic() - (grace if with_grace else 0.0)


def kubectl_budget() -> float:
    """The timeout for the next kubectl read: its own cap, or less under a
    caller's deadline (minus its grace). Raises CommandTimeoutError when the
    deadline has passed: never start a process the caller stopped waiting for."""
    left = _time_left(with_grace=True)
    if left is not None and left <= 0:
        raise CommandTimeoutError("kubectl not run: the deadline has passed")
    return KUBECTL_TIMEOUT_S if left is None else min(KUBECTL_TIMEOUT_S, left)


class Answers(NamedTuple):
    """What `check` would ask Prometheus and kubectl, read once for many
    tenants (batch-diagnose, `prefetch_answers`).

    *rows*: a per-tenant PromQL of `check` (`expected_query` …) → the rows
    Prometheus answers it with, split out of one query without the tenant
    matcher. *pods*: namespace → its MariaDB Pods from one list across
    namespaces (every namespace listed, not only those named like a
    tenant: #4763), None when that list was not taken. A PromQL not in *rows*
    (its batched query failed, or was not needed) is queried as before, and
    so are the Pods when *pods* is None: a failure is the per-tenant one."""

    rows: dict[str, list]
    pods: "dict[str, list] | None" = None


#: The `Answers` `check` reads in this context (this thread only — set by
#: `answering`, as `_DEADLINE` is: a new thread does not inherit it).
_ANSWERS: contextvars.ContextVar[Answers | None] = contextvars.ContextVar(
    "diagnose_answers", default=None)


@contextlib.contextmanager
def answering(answers: Answers | None):
    """Answer `check`'s queries and Pod read from *answers* (None: ask)."""
    token = _ANSWERS.set(answers)
    try:
        yield
    finally:
        _ANSWERS.reset(token)


#: The app label of the Pods the Pod check reads.
_POD_SELECTOR = "app=mariadb"


#: `pod_locations`' word for namespaces the tenant's name was assumed for.
NAMESPACE_ASSUMED = "tenant name (no namespace label on the exporter's series)"

def rows_in_cluster(rows: "list | None", cluster: str) -> "tuple[list | None, list[dict]]":
    """*rows* (the answer of `up_query`) split by `da_cluster` (#4884): those
    of *cluster* — and those without one, which no Prometheus of another
    cluster wrote (ADR-006 gives every Prometheus `da_cluster`) — and, of the
    others, each (`da_cluster`, `namespace`) once, sorted: where the tenant's
    exporters are in clusters the current kubectl context is not (#4891).
    None stays None (not answered)."""
    if rows is None:
        return None, []
    here, elsewhere = [], set()
    for r in rows:
        labels = r.get("metric") or {}
        c = labels.get("da_cluster") or ""
        if c in ("", cluster):
            here.append(r)
        else:
            elsewhere.add((c, labels.get("namespace") or ""))
    return here, [{"da_cluster": c, "namespace": ns or None} for c, ns in sorted(elsewhere)]


def pod_locations(tenant: str, rows: "list | None") -> "tuple[dict, str | None]":
    """Where the tenant's MariaDB Pods are looked for — namespace → the Pods
    its exporters were scraped from there (the `pod` label; empty when not
    named; None for the tenant's own name when only assumed, below) — and
    what the document says of it (#4763): None when that is only the
    tenant's own name, as it always was.

    *rows*: the answer of `up_query` (None: not answered). The
    tenant-exporters job writes `namespace` from the target's namespace
    (the scrape contract, TENANT-NAMESPACE) and `pod`, so the rows are where
    the alerts found the tenant's exporters — an N:1 tenant's several
    namespaces, a shared namespace its own Pods in it. With no row (no
    exporter scraped now, or the query not answered), or a row without
    `namespace` (a scrape job written before the contract named it), the
    tenant's own name is looked in too, as before — said
    (`NAMESPACE_ASSUMED`) only for a row without `namespace`: a tenant with
    no exporter scraped is looked for where it always was."""
    where: "dict[str, set]" = {}
    unlabelled = False
    for r in rows or []:
        labels = r.get("metric") or {}
        ns = labels.get("namespace")
        if not ns:
            unlabelled = True
            continue
        names = where.setdefault(ns, set())
        if labels.get("pod"):
            names.add(labels["pod"])
    if not where or unlabelled:
        where.setdefault(tenant, None)
    found = {ns: None if names is None else tuple(sorted(names))
             for ns, names in sorted(where.items())}
    if unlabelled:
        return found, NAMESPACE_ASSUMED
    return found, None if list(found) == [tenant] else "scrape"


def _listed(ns: str) -> list:
    """The MariaDB Pods of namespace *ns*: from the run's one list, or read."""
    answers = _ANSWERS.get()
    if answers is not None and answers.pods is not None:
        return answers.pods.get(ns, [])
    return kubectl_list("pods", namespace=ns, selector=_POD_SELECTOR,
                        timeout=kubectl_budget())


def _tenant_pods(tenant: str, where: "dict | None") -> "dict[str, list]":
    """namespace → the tenant's MariaDB Pods in it, for each namespace of
    *where* (default: the tenant's name, assumed).

    A Pod is the tenant's only on evidence of it: its exporters named it
    (the `pod` label — the exporter is the MariaDB Pod's sidecar), or it is
    in the namespace of the tenant's own name, where every MariaDB Pod is
    the tenant's (an exporter of its own Deployment names none). In any
    other namespace, which may be shared, a Pod its exporters did not name
    is not taken: a sidecar's Pod gone since the scrape, an exporter that
    names no Pod (no `pod` label, or its own Deployment) — nothing there
    says which MariaDB Pod is the tenant's, and another tenant's never
    stands in for it."""
    out = {}
    for ns, names in (where or {tenant: None}).items():
        pods = _listed(ns)
        mine = [p for p in pods if (p.get("metadata") or {}).get("name") in (names or ())]
        out[ns] = mine or (pods if ns == tenant else [])
    return out


def pod_phase(tenant: str, where: "dict | None" = None) -> str | None:
    """The phase of the tenant's MariaDB Pods (`_tenant_pods`): the first
    one not "Running" wherever it is; else None when kubectl answered and
    lists none, or none in a namespace its exporters were scraped from (a
    namespace with its Pods does not hide another without — an N:1
    tenant; only the tenant's own name when assumed, None in *where*, may
    list none beside others); else "Running". A phase seen is never
    dropped for a namespace without Pods. *where* holds only namespaces of
    the current kubectl context's cluster (`rows_in_cluster`, #4884), so a
    namespace without Pods is one. #3349: a read that got no answer
    (forbidden, unreachable, no kubectl, its budget out) is `KubectlError`
    (rc 2) — never "not found"."""
    found = _tenant_pods(tenant, where)
    phases = [(p.get("status") or {}).get("phase") or "Unknown"
              for pods in found.values() for p in pods]
    other = next((ph for ph in phases if ph != "Running"), None)
    if other:
        return other
    if not phases or any(
            not pods for ns, pods in found.items()
            if (where or {tenant: None}).get(ns) is not None):
        return None
    return "Running"


def mariadb_logs(tenant: str, where: "dict | None" = None) -> str:
    """The last 20 lines of the MariaDB container's log, or `KubectlError`:
    of each Pod its exporters name and kubectl lists; where they name none
    listed, of `deploy/mariadb` — but only in the namespace of the tenant's
    own name (`_tenant_pods`: elsewhere it may be another tenant's, and no
    log is read there)."""
    texts = []
    for ns, names in (where or {tenant: None}).items():
        names = names or ()
        listed = {(p.get("metadata") or {}).get("name") for p in _listed(ns)} if names else set()
        targets = ([f"pod/{n}" for n in names if n in listed]
                   or (["deploy/mariadb"] if ns == tenant else []))
        texts += [kubectl_logs(ns, t, container="mariadb", tail=20, timeout=kubectl_budget())
                  for t in targets]
    return "\n".join(texts)


# The Pod and exporter checks below are written for MariaDB (`app=mariadb`,
# `mysql_up`). Every other tenant used to get `Pod not found`, so
# batch-diagnose reported all of them as errors (issue 1513, 本輪決策 N2).
MARIADB_KIND = "mariadb"
PROMETHEUS_FAILURE = "Prometheus query failed"
# The label of `tenant_expected_exporter` that carries the cluster of a
# `kind@cluster` entry, and the metric whose presence means a mariadb exporter
# answers — TenantExporterAbsent's own (_lib_exporter_presence, which the
# da-tools image does not ship; tests/ops/test_diagnose_per_cluster.py holds
# both equal to it).
EXPECTED_CLUSTER_LABEL = "expected_cluster"
MARIADB_PRESENCE_METRIC = "mysql_up"
EXPORTER_DOWN = f"Exporter reports DOWN ({MARIADB_PRESENCE_METRIC}!=1)"
# The exporter issues that name clusters (see issue_clusters).
EXPORTER_DOWN_IN = "Exporter reports DOWN in "
EXPORTER_ABSENT_IN = "Exporter absent in "
# The job matcher of the health query — the whole matcher the alert's presence
# selectors carry (_lib_exporter_presence.JOB_SELECTOR; held equal by the same
# test file).
EXPORTER_JOB_MATCHER = f'job="{TENANT_EXPORTER_JOB}"'
# What the Pod check can see: kubectl's current context, one cluster.
POD_CHECK_SCOPE = "current kubectl context only"
#: #4884: a tenant in several clusters, run without --cluster. Which of them
#: the current kubectl context is cannot be told (a context's name is each
#: machine's own), so no Pod is taken for the tenant's: a same-named Pod in a
#: same-named namespace may be another tenant's in this cluster.
POD_CLUSTER_UNKNOWN = (
    "the tenant is in several clusters and which one the current kubectl context "
    "is was not given; pass --cluster <da_cluster> to check its Pods there")


class UnknownClusterError(CallerError):
    """#4884: --cluster names no cluster of the tenant — none of its
    exporter series carries that `da_cluster` and its declaration names no
    such cluster (a typo, or the wrong tenant): the Pod check would look
    for the tenant where it is not."""

    reason = "unknown_cluster"


# The four queries of `check`, each for one tenant (the tenant escaped as a
# label value: unescaped, a `"` in it ended the string and added matchers),
# beside the same query without the tenant matcher (`_BATCHED`): its rows
# are every tenant's rows of the per-tenant one, each carrying `tenant`.
def expected_query(tenant: str) -> str:
    return f'tenant_expected_exporter{{tenant="{label_value(tenant)}"}}'


#: The grouping of the exporter health query: by `tenant`, not `instance`
#: — since #3680 the tenant-exporters job keeps the real instance (<pod
#: IP>:<port>), one series per pod, healthy when every pod is (`min`), and
#: the job is the one name the rule packs select (#3720). By cluster
#: (ADR-006, #1200): `min by(tenant)` let one cluster's 1 stand for a
#: cluster with no series at all, and named no cluster for a 0 (a
#: Prometheus that scraped the exporters itself has no `da_cluster` on
#: them: one row a Pod). And by `namespace` and `pod` (#4763): where the
#: tenant's exporters are, as the scrape says it — the Pod check looks
#: there (`pod_locations`).
_UP_BY = f"min by(tenant, namespace, pod, {CLUSTER_IDENTITY_LABEL})"


def up_query(tenant: str) -> str:
    return (f'{_UP_BY} ({MARIADB_PRESENCE_METRIC}{{{EXPORTER_JOB_MATCHER},'
            f'tenant="{label_value(tenant)}"}})')


def maintenance_query(tenant: str) -> str:
    return f'user_state_filter{{tenant="{label_value(tenant)}",filter="maintenance"}}'


def silent_query(tenant: str) -> str:
    return f'user_silent_mode{{tenant="{label_value(tenant)}"}}'


_BATCHED = {
    expected_query: "tenant_expected_exporter",
    up_query: f'{_UP_BY} ({MARIADB_PRESENCE_METRIC}{{{EXPORTER_JOB_MATCHER}}})',
    maintenance_query: 'user_state_filter{filter="maintenance"}',
    silent_query: "user_silent_mode",
}


def _by_tenant(rows: list, tenants: "list[str]", key) -> "dict[str, list] | None":
    """*rows* split by `key(row)` (the tenant a row is of) into each of
    *tenants*' rows, in their order; None when a row names no tenant (a
    shape the per-tenant answer would not have: ask per tenant instead)."""
    wanted = set(tenants)
    out: "dict[str, list]" = {t: [] for t in tenants}
    for row in rows:
        tenant = key(row)
        if not isinstance(tenant, str):
            return None
        if tenant in wanted:
            out[tenant].append(row)
    return out


def _row_tenant(row):
    return (row.get("metric") or {}).get("tenant") if isinstance(row, dict) else None


def prefetch_answers(tenants: "list[str]", prom_url: str) -> Answers:
    """`check`'s queries of every one of *tenants* as one query each without
    the tenant matcher, and its Pod read as one list across namespaces
    (batch-diagnose). Only what `check` would ask for some tenant is read:
    the exporter query and the Pods when some tenant declares MariaDB, the
    silent-mode query when some tenant is not in maintenance.

    ⛔ Fetching only: every value is still judged per tenant by `check`,
    from the rows the per-tenant query would have had. A batched read that
    fails, or whose rows do not each name a tenant, answers nothing — those
    tenants are asked one by one, so a failure reads as it always did."""
    rows: dict[str, list] = {}
    # A batched read that errors (a timeout, Prometheus down) stops the rest:
    # each would wait out the same budget, and every tenant is asked on its
    # own afterwards anyway, so the run is not held up twice.
    failed = False

    def fetch(build) -> "dict[str, list] | None":
        nonlocal failed
        if failed:
            return None
        got, err = query_prometheus(prom_url, _BATCHED[build])
        failed = bool(err)
        split = None if err else _by_tenant(got or [], tenants, _row_tenant)
        if split is not None:
            rows.update((build(t), split[t]) for t in tenants)
        return split

    expected = fetch(expected_query)
    mariadb = expected is not None and any(
        (r.get("metric") or {}).get("pack") == MARIADB_KIND
        for rs in expected.values() for r in rs)
    pods = None
    if mariadb and not failed:
        fetch(up_query)
    if mariadb and not failed:
        try:
            listed = kubectl_list("pods", all_namespaces=True, selector=_POD_SELECTOR,
                                  timeout=kubectl_budget())
        except (KubectlError, CommandTimeoutError):
            listed = None   # each tenant's own read, and its own failure
        if listed is not None:
            # Every namespace (#4763): a tenant's Pods are where its
            # exporters' `namespace` says, not only in one named after it.
            pods = {}
            for p in listed:
                ns = (p.get("metadata") or {}).get("namespace")
                if isinstance(ns, str):
                    pods.setdefault(ns, []).append(p)
    maintenance = fetch(maintenance_query)
    if maintenance is None or not all(maintenance.values()):
        fetch(silent_query)
    return Answers(rows, pods)


def tenant_expected_kind(tenant: str, prom_url: str,
                         declared: set[str] | None = None) -> tuple[str | None, str | None]:
    """Return (kind, error) from `tenant_expected_exporter{tenant=...}`'s
    `pack` label.

    Read from Prometheus rather than conf.d: batch-diagnose calls check()
    without a config dir. The exporter emits the series only for a tenant that
    declares `_expected_exporters` (#869, #4097), so an empty result means
    "not declared", which is distinct from a failed query.

    #3771: a tenant may declare several kinds (one series each). The checks
    below are MariaDB's, so a tenant declaring mariadb among others reads as
    mariadb; otherwise the kinds are returned joined by "," (sorted).
    #4097: a kind declared per cluster (`mariadb@east`, `mariadb@west`) is
    one series per cluster, each with the same `pack` and the cluster in
    `expected_cluster`; the kind is `pack` either way, named once.

    *declared*, when given, receives where the tenant declares MariaDB (#1200):
    each `expected_cluster` of a `mariadb@cluster` row, and "" for a row with
    none (the kind alone: one cluster answering is enough). An out-parameter
    so the return stays the pair every caller and test double already has.
    """
    results, err = query_prometheus(prom_url, expected_query(tenant))
    if err:
        return None, err
    if declared is not None:
        declared.update(item.get("metric", {}).get(EXPECTED_CLUSTER_LABEL) or ""
                        for item in results or []
                        if item.get("metric", {}).get("pack") == MARIADB_KIND)
    kinds = sorted({item.get("metric", {}).get("pack") for item in results or []} - {None, ""})
    if not kinds:
        return None, None
    if MARIADB_KIND in kinds:
        return MARIADB_KIND, None
    return ",".join(kinds), None


def exporter_states(rows: list[dict]) -> dict[str, bool]:
    """cluster → "every exporter there reports mysql_up 1", from the rows of
    the per-cluster health query; the key "" is the row with no `da_cluster`
    (a Prometheus that scraped the exporters itself cannot say which cluster
    it is in)."""
    states: dict[str, bool] = {}
    for row in rows or []:
        cluster = (row.get("metric") or {}).get(CLUSTER_IDENTITY_LABEL) or ""
        up = row.get("value", [None, None])[1] == "1"
        states[cluster] = states.get(cluster, True) and up
    return states


def exporter_issues(states: dict[str, bool], declared: set[str]) -> list[str]:
    """The issues of the exporter check, judged as TenantExporterAbsent judges
    presence (rule-pack-liveness; _lib_exporter_presence.absent_expr) — for
    MariaDB only, the one kind this tool checks:

    * declared for a cluster (`mariadb@east`): absent there unless a
      `mysql_up` row carries that `da_cluster`, or one carries NO `da_cluster`
      — such a row counts as present for every declared cluster;
    * declared alone (or *declared* names no cluster): a row from any cluster
      is presence, and none at all is the DOWN verdict this tool always gave.

    A row that is there with a value other than 1 is DOWN, named by its
    cluster when it has one.
    """
    named = sorted(declared - {""})
    issues = []
    if "" in states:
        if not states[""]:
            issues.append(EXPORTER_DOWN)
    elif not states and ("" in declared or not named):
        issues.append(EXPORTER_DOWN)
    down = sorted(c for c, up in states.items() if c and not up)
    if down:
        issues.append(f"{EXPORTER_DOWN_IN}{', '.join(down)} "
                      f"({MARIADB_PRESENCE_METRIC}!=1)")
    if "" not in states:
        issues.extend(f"{EXPORTER_ABSENT_IN}{c}" for c in named if c not in states)
    return issues


def issue_clusters(issue: str) -> list[str]:
    """The clusters an exporter issue of exporter_issues names; [] for any
    other issue. batch-diagnose's suggestion for such an issue has to point
    at those clusters, not at kubectl's current context."""
    if issue.startswith(EXPORTER_ABSENT_IN):
        return [issue[len(EXPORTER_ABSENT_IN):]]
    if issue.startswith(EXPORTER_DOWN_IN):
        return issue[len(EXPORTER_DOWN_IN):].rsplit(" (", 1)[0].split(", ")
    return []


def exporter_clusters(states: dict[str, bool], declared: set[str]) -> list[dict] | None:
    """The per-cluster detail of the document, or None when there is nothing
    per cluster to say (rows from at most one cluster and no `kind@cluster`
    declaration). One entry per cluster seen or declared, `cluster` null for
    the row with no `da_cluster`; `state` is `up`, `down`, `absent`, or
    `unlabelled` — a declared cluster with no row of its own that the
    unlabelled row counts as present for."""
    named = declared - {""}
    if not named and len(states) <= 1:
        return None
    detail = []
    if "" in states:
        detail.append({"cluster": None, "declared": False,
                       "state": "up" if states[""] else "down"})
    for cluster in sorted((set(states) | named) - {""}):
        if cluster in states:
            state = "up" if states[cluster] else "down"
        else:
            state = "unlabelled" if "" in states else "absent"
        detail.append({"cluster": cluster, "declared": cluster in named, "state": state})
    return detail


def exit_code(result: dict) -> int:
    """0 healthy or unchecked; 2 when a Prometheus query failed (the caller's
    environment, as validate / shadow-verify classify it); 1 for any other issue."""
    if result.get("status") != "error":
        return EXIT_OK
    if any(str(i).startswith(PROMETHEUS_FAILURE) for i in result.get("issues", [])):
        return EXIT_CALLER_ERROR
    return EXIT_VIOLATION


def query_prometheus(prom_url: str, promql: str):
    """``(rows, None)`` from ``prometheus_instant``, or ``(None, error)`` when
    the query was not answered (#3133: the lib's QueryError — a refused
    connection, an error status or a malformed answer alike; every caller
    below turns it into PROMETHEUS_FAILURE). Its timeout is bounded by the
    caller's deadline (#2968; see _DEADLINE). No grace: an abandoned query
    leaves no process behind. Past the deadline nothing is sent, and the
    result is a failed query. A query the context's `Answers` holds is
    answered from them (batch-diagnose), nothing sent."""
    answers = _ANSWERS.get()
    if answers is not None and promql in answers.rows:
        return answers.rows[promql], None
    left = _time_left(with_grace=False)
    if left is not None and left <= 0:
        return None, "not queried: the deadline has passed"
    try:
        if left is None:
            return prometheus_instant(prom_url, promql), None
        return prometheus_instant(prom_url, promql,
                                  timeout=min(PROMETHEUS_TIMEOUT_S, left)), None
    except QueryError as exc:
        return None, str(exc)


# #2526 / #2547 (step 0): the tenant's resolution — which tenants exist, the
# profile each is bound to, the layer that supplied each key — is Go's answer
# (`da-guard effective`, tenant-api's /effective), and every value is what
# /metrics serves (`da-guard served-values`), never a Python reading of the
# YAML. This file used to re-read conf.d with its own PyYAML
# loaders and so diverged from the exporter wherever PyYAML and yaml.v3
# disagree: `2024-02-30` ended the run with a traceback, `!foo 70` dropped
# the whole tenant file, `tenants: !!set {tx}` declared no tenant.
#
# The order in which `chain` lists the layers, lowest first.
# "builtin" (#3832): the platform's default-armed values, built into the
# readers below the root `defaults:`; it has no file.
_LAYER_ORDER = ("builtin", "defaults", "platform", "profile", "tenant")


class TenantNotFoundError(CallerError):
    """#1524: the tree at `--config-dir` has no such tenant — the question
    names something that is not there, as tenant-api's `/effective` answers
    404 `tenant not found`; not a finding about the tenant (rc 1)."""

    reason = "tenant_not_found"


def require_config_dir(config_dir: str) -> None:
    """`config_dir` as an importer gives it must be a directory
    (`_lib_paths`, #3276): else `CallerError`, rc 2 — what
    `resolve_inheritance_chain`, `check` and `load_chain_source` make for an
    importer. ⛔ Not the CLI's judgement: `main` judges `--config-dir` once
    as a declared input (`_lib_parse_cache.declared_trees`, #3751) and
    reads the judged tree without coming back here (`_resolve_chain`,
    `_check`)."""
    require_dir(config_dir, lang="en", flag="--config-dir")


def lookup_tenant_profile(tenant: str, config_dir: str | None) -> str | None:
    """The profile `tenant` is bound to under `config_dir`, or None.

    A thin view over `resolve_inheritance_chain` (#1522: one reader, not
    two); raises what it raises — an unusable `config_dir` or a tenant the
    tree does not have included (#1524).
    """
    inheritance = resolve_inheritance_chain(tenant, config_dir)
    return inheritance["profile_name"] if inheritance else None


def _declared_keys(base: Path, defaults_chain: list[str]) -> list[str]:
    """`optional_overrides:` of the root defaults carrier: key NAMES the
    platform recognises but assigns no value to (#1310).

    ⛔ The one thing still read from a file here, because `da-guard
    effective` does not report it. Read through `da-guard parse-tree`
    (ADR-036 step 4, #2906) as the exporter reads the list (`[]string`):
    each non-null entry's source text — nothing is interpreted, so `yes`
    is the name "yes" and `010` the name "010". Called only after `da-guard
    effective` loaded the tree, so the file decodes for the exporter; a file
    parse-tree still cannot read is answered with [] and one WARN naming
    why. No usable parse-tree raises ParseTreeError (exit 2 in `main`).

    WHICH file is the exporter's choice too: the root entry of the tenant's
    `defaults_chain` (/effective), not a carrier this file selects — so no
    Python walk of the tree (and no "read FLAT" warning) happens here.
    """
    if not defaults_chain or "/" in defaults_chain[0]:
        return []   # no root defaults carrier on this tenant's path
    try:
        root = _lib_parse_cache.reader_for(base).node(defaults_chain[0])
    except FileUnreadable as e:
        print(f"  WARN: {safe_label(defaults_chain[0])}: optional_overrides not read "
              f"(declared left empty): {safe_label(e.kind)}", file=sys.stderr)
        return []
    value = root.get("optional_overrides")
    if not isinstance(value, list):
        return []
    return [_lib_parse_tree.scalar_text(item) for item in value
            if _lib_parse_tree.is_scalar(item) and item["tag"] != "!!null"]


def resolve_inheritance_chain(tenant: str, config_dir: str | None) -> dict[str, object] | None:
    """Resolve the inheritance chain for a tenant from threshold-exporter's own
    answers (#2526 / #2547): which keys the tenant has, its profile and each
    key's layer from `da-guard effective` (/effective); each value from
    `da-guard served-values` (/metrics).

    Returns None when no `config_dir` was given (None), else a dict with:
      - chain: one entry per layer file that supplies a value the tenant
        ends up with, lowest first — `defaults` (each `_defaults.yaml` on the
        tenant's path, root first), `platform` (a root platform file's
        `tenants:` entry), `profile`, `tenant` (the tenant's own file); each
        `{layer, source, keys}`, `keys` the values as that layer wrote them
        (the winning layer per key)
      - resolved: every threshold (non-`_`) key of the tenant's
        `effective_config`, keyed as written, with the value /metrics serves
        for it; a key /metrics serves no row for (served-values' `unserved`:
        switched off, or not declared at the root) keeps /effective's value,
        and one with neither is left out
      - profile_name: the profile the tenant is bound to, or None
      - declared: key NAMES the platform recognises but assigns no value to
        (`optional_overrides:`, #1310; see `_declared_keys`), and the keys the
        built-in layer values off that the tenant has no value for (#4163)

    ⛔ Two answers, side by side, never reconciled here: `resolved` is what
    /metrics serves (#2421 — a value it cannot read as a number, or whose
    `expires:` has passed, is served as the default), `chain` is where each
    value was WRITTEN and what was written (/effective). When they differ the
    output does not say why — `da-guard served-values`' stderr does. Telling
    "60:critical served as 60" from "unservable, default served" would need
    Go's value parsing re-done in Python, which this tool does not do.
    `chain` lists a key once, in the layer that supplies it, so a default
    the tenant overrides is not listed.

    ⛔ `declared` is deliberately NOT merged into `resolved`, and is not a chain
    layer: a declared key has no value until the tenant writes one.

    Raises `DaGuardNotFoundError`, `ParseFailedError` (a file the exporter's
    load drops or cannot read) or `DaGuardError` (`_lib_tenant_values`;
    served-values refusing the tree, or having no entry for a tenant
    effective resolves, included): the chain is never answered
    from a partial read.

    #1524: a `config_dir` that was given is a question, never a no-op. One
    that is not a directory (`''` included) raises `CallerError` with
    `_lib_paths`' reason (`dir_not_found` / `dir_not_accessible`), and a
    tree without `tenant` raises `TenantNotFoundError` — both rc 2 under
    `run()`. Either used to be None, which the CLI printed as an error
    object and exited 0 on, and `check()` answered as if no `--config-dir`
    had been given.
    """
    if config_dir is None:
        return None
    require_config_dir(config_dir)
    return _resolve_chain(tenant, Path(config_dir))


def _resolve_chain(tenant: str, base: Path) -> dict[str, object]:
    """`resolve_inheritance_chain` of a tree already judged: *base* is a
    directory `main` judged (#3751) or `require_config_dir` passed."""
    tree = _load_effective(base)
    _tenant_entry(tree, tenant, str(base))
    return chain_for(tenant, _chain_source(base, tree, load_served_tree(base)))


class ChainSource(NamedTuple):
    """One read of a tree for many chains (#1525): `da-guard effective`,
    `served-values` and `key-spellings` (#3556) once, then `chain_for` per
    tenant."""

    base: Path
    effective: EffectiveTree
    served: ServedTree
    spellings: KeySpellings
    """The #1231 spellings of every tenant's threshold keys."""
    where: str = ""
    """How a missing tenant names the tree (default: `base`)."""


def _chain_source(base: Path, tree: EffectiveTree, served: ServedTree, where: str = "") -> ChainSource:
    """`ChainSource` with one `key-spellings` run over every tenant's keys."""
    spellings = key_spellings(k for te in tree.tenants.values() for k in te.key_sources
                              if not k.startswith("_"))
    return ChainSource(base, tree, served, spellings, where)


def load_chain_source(config_dir: str | Path, *, where: str = "") -> ChainSource:
    """`ChainSource` for `config_dir`: the same checks and reads as
    `resolve_inheritance_chain`, made once — what batch-diagnose resolves
    every tenant from (#1525). Raises as `resolve_inheritance_chain` does."""
    require_config_dir(str(config_dir))
    base = Path(config_dir)
    tree = _load_effective(base)
    return _chain_source(base, tree, load_served_tree(base), where)


def _load_effective(base: Path) -> EffectiveTree:
    tree = load_effective_tree(base)
    for s in tree.skipped:
        print(f"  WARN: {safe_label(s.file)}: {safe_label(s.reason)}", file=sys.stderr)
    return tree


def _tenant_entry(tree: EffectiveTree, tenant: str, where: str):
    te = tree.tenants.get(tenant)
    if te is None:
        raise TenantNotFoundError(
            f"no tenant '{safe_label(tenant)}' in {safe_label(where)}: "
            f"threshold-exporter reads {len(tree.tenants)} tenant(s) there")
    return te


def chain_for(tenant: str, source: ChainSource) -> dict[str, object]:
    """`tenant`'s chain from an already-read tree — the dict
    `resolve_inheritance_chain` documents; `TenantNotFoundError` when the
    tree has no such tenant."""
    base, tree, served_tree = source.base, source.effective, source.served
    te = _tenant_entry(tree, tenant, source.where or str(base))
    for w in te.warnings:
        print(f"  WARN: {safe_label(w)}", file=sys.stderr)
    # `profile_name` is the profile the exporter binds; a reference that
    # binds none (an unknown name, or one the exporter does not read from a
    # defaults file) used to be reported as if it did.
    written = te.effective_config.get("_profile")
    if te.profile is None and isinstance(written, str) and written.strip():
        src = te.key_sources.get("_profile")
        print(f"  WARN: {safe_label(src.file if src else te.source_file)}: _profile "
              f"'{safe_label(written)}' binds no profile for tenant "
              f"'{safe_label(tenant)}' (threshold-exporter applies none)", file=sys.stderr)

    served = served_tree.tenants.get(tenant)
    if served is None:
        # The two Go answers disagree on which tenants exist: no answer.
        raise ServedValuesError(
            f"da-guard served-values has no tenant '{tenant}', which da-guard effective "
            f"reports in {base}", 0, "")
    resolved: dict[str, object] = {}
    groups: dict[tuple[str, str], dict[str, object]] = {}
    # /effective keeps one spelling per threshold (it drops the shadowed
    # one), so each key below maps to its own canonical row — the exporter's
    # spelling, asked of it (#3556).
    spellings = source.spellings
    for key, src in te.key_sources.items():
        if key.startswith("_"):
            continue
        canon = spellings.canonical(key)
        written = te.effective_config[key]
        if canon in served.severities:
            value = served.values[canon]
            if isinstance(value, float) and value.is_integer():
                value = int(value)   # the JSON number Go wrote
        elif key in served.unserved and written is not None:
            # No /metrics row (switched off, not declared at the root): the
            # value as /effective decodes it.
            value = written
        else:
            continue
        resolved[key] = value
        groups.setdefault((src.layer, src.file), {})[key] = written

    def _order(item: tuple[tuple[str, str], dict[str, object]]) -> tuple[int, int, str]:
        (layer, file), _ = item
        level = (te.defaults_chain.index(file)
                 if layer == "defaults" and file in te.defaults_chain else 0)
        return (_LAYER_ORDER.index(layer), level, file)

    chain = []
    for (layer, file), keys in sorted(groups.items(), key=_order):
        if layer == "builtin":
            source = "(built-in)"
        else:
            source = f"{file} → {te.profile}" if layer == "profile" and te.profile else file
        chain.append({"layer": layer, "source": source, "keys": keys})

    return {
        "chain": chain,
        "resolved": resolved,
        "profile_name": te.profile,
        # settable, but with no platform value — see the docstring
        "declared": _declared_with_builtin_off(_declared_keys(base, te.defaults_chain),
                                               tree, resolved),
    }


def _declared_with_builtin_off(listed: list[str], tree, resolved: dict[str, object]) -> list[str]:
    """*listed* (the root's `optional_overrides:`), then every key the
    built-in layer values off (#4163: settable with no listing, no platform
    value) that this tenant has no value for and the root neither lists nor
    gives a number or `disable` — `da-guard effective`'s
    `builtin_defaults.off`, state `off`. Empty for the off part when the
    build gave no answer (builtin_defaults null)."""
    out = list(listed)
    seen = set(listed)
    builtin = getattr(tree, "builtin_defaults", None)
    for key, off in sorted(((builtin.off or {}) if builtin else {}).items()):
        if off.state == "off" and key not in seen and key not in resolved:
            out.append(key)
            seen.add(key)
    return out


def _format_chain_summary(inheritance):
    """Format inheritance chain for JSON output (token-efficient).

    Returns a compact summary: {layers: [...], resolved_count: N}
    """
    layers = []
    for c in inheritance.get("chain", []):
        layers.append({
            "layer": c["layer"],
            "source": c["source"],
            "key_count": len(c["keys"]),
        })
    summary = {
        "layers": layers,
        "resolved_count": len(inheritance.get("resolved", {})),
        # settable-but-unvalued keys are counted separately, never folded into
        # resolved_count — they carry no value to resolve (#1310)
        "declared_count": len(inheritance.get("declared", []) or []),
        "profile": inheritance.get("profile_name"),
    }
    # #1468's `skipped_unusable_files` is gone (#2526): a file the exporter's
    # load drops or cannot read now fails the run (resolve_inheritance_chain
    # raises), so there is no truncated chain left to caveat.
    return summary


def check(tenant: str, prom_url: str, config_dir: str | None = None,
          *, chain: dict | None = None, cluster: str | None = None) -> dict:
    """The JSON health document for `tenant`.

    `chain` is the tenant's chain already resolved (`chain_for`), in place of
    `config_dir`: batch-diagnose reads its tree once for every tenant (#1525).
    Giving both is a programming error (`TypeError`).

    `cluster` is the `da_cluster` of kubectl's current context (#4884): a
    tenant in several clusters gets a Pod check only with it, and a value
    that is no cluster of the tenant raises `UnknownClusterError` (rc 2).

    ⛔ Returned, never printed (#3216): the CLI hands it to run() to encode,
    batch-diagnose takes it as it is. Nothing here writes stdout, so a caller
    on a worker thread needs no capture — `contextlib.redirect_stdout`
    rebinds the PROCESS-GLOBAL `sys.stdout`, and two threads capturing
    concurrently left the real stdout replaced for good (the process exited
    0 having written nothing; batch_diagnose.py ran exactly that shape).
    test_check_writes_nothing_to_stdout pins it.
    """
    if chain is not None and config_dir is not None:
        raise TypeError("check(): pass config_dir or chain, not both")
    if config_dir is not None:
        # #1524: an importer gets the path refusal before any query too, not
        # after up to four Prometheus queries and a kubectl call (step 4).
        require_config_dir(config_dir)
    return _check(tenant, prom_url, base=None if config_dir is None else Path(config_dir),
                  chain=chain, cluster=cluster)


def _check(tenant: str, prom_url: str, *, base: Path | None, chain: dict | None,
           cluster: str | None = None) -> dict:
    """`check` of a tree already judged (*base*: see `_resolve_chain`), or
    of none."""
    errors = []
    skipped = []

    # 0. 資料庫類型：Pod 與 exporter 兩項只為 MariaDB 寫（本輪決策 N2）
    declared: set[str] = set()   # where MariaDB is declared; see tenant_expected_kind
    kind, kind_err = tenant_expected_kind(tenant, prom_url, declared)
    if kind_err:
        errors.append(f"{PROMETHEUS_FAILURE} ({prom_url})")
        reason = "expected exporters unknown: the Prometheus query for tenant_expected_exporter failed"
    elif kind is None:
        reason = ("no exporter declared in _expected_exporters (no tenant_expected_exporter "
                  "series for this tenant); the Pod and exporter checks are written for MariaDB")
    else:
        reason = (f"expected exporters={kind}; the Pod and exporter checks are written for "
                  "MariaDB (app=mariadb, mysql_up)")
    is_mariadb = kind == MARIADB_KIND and not kind_err
    if not is_mariadb:
        skipped = [{"check": "pod", "reason": reason},
                   {"check": "exporter", "reason": reason}]

    per_cluster = None   # the document's `exporter_clusters`
    pod_check = None     # the document's `pod_check`
    where = None         # where the Pod check looked (#4763)
    said = None          # what the document says of them
    if is_mariadb:
        # 1. 檢查 Exporter (透過 Prometheus API)：它的列也說出 Pod 在哪個
        #    namespace（#4763），所以先查
        states = None
        up_results = None
        try:
            up_results, up_err = query_prometheus(prom_url, up_query(tenant))
            if up_err:
                up_results, exporter_found = None, [f"{PROMETHEUS_FAILURE} ({prom_url})"]
            else:
                states = exporter_states(up_results)
                exporter_found = []
        except Exception:
            up_results, states, exporter_found = None, None, ["Metrics check failed"]

        if states is not None:
            exporter_found = exporter_issues(states, declared)
            per_cluster = exporter_clusters(states, declared)

        # 2. 檢查 Pod 狀態，在 exporter 所在的 namespace
        # The Pod check asks kubectl's current context — one cluster (#4884).
        # The tenant's clusters: those its rows carry and those it declares.
        # --cluster names the current context's; a value that is none of
        # them is refused. For a tenant demonstrably in several (two or more
        # clusters declared, or rows carrying two or more `da_cluster`
        # values) and no --cluster, which rows are this cluster's cannot be
        # told, so no Pod is taken for the tenant's: the document says so
        # and the Pod check is not made. ⛔ One declared cluster, one
        # labelled row or the unlabelled row says nothing of another
        # cluster: the check runs as it always did.
        clusters = (declared | set(states or {})) - {""}
        if cluster is not None and cluster not in clusters and (
                clusters or up_results is not None):
            raise UnknownClusterError(
                f"--cluster {cluster!r} is no cluster of tenant {tenant!r}: its exporter "
                f"series and declaration name {sorted(clusters) or 'none'}")
        several = len(declared - {""}) > 1 or len(set(states or {}) - {""}) > 1
        if several and cluster is None:
            pod_check = {"scope": POD_CHECK_SCOPE, "cluster": None, "phase": None,
                         "clusters": sorted(clusters), "note": POD_CLUSTER_UNKNOWN}
            where = {}
        else:
            rows, elsewhere = (rows_in_cluster(up_results, cluster) if cluster is not None
                               else (up_results, []))
            where, said = pod_locations(tenant, rows)
            pod_status = pod_phase(tenant, where)
            if cluster is not None:
                pod_check = {"scope": POD_CHECK_SCOPE, "cluster": cluster, "phase": pod_status}
                if elsewhere:
                    # #4891: where the tenant's exporters are in the clusters
                    # the current context is not — not looked at.
                    pod_check["not_looked_at"] = elsewhere
            if not pod_status:
                errors.append("Pod not found")
            elif pod_status != "Running":
                errors.append(f"Pod status is {pod_status}")
        errors.extend(exporter_found)

    # 3. 查詢運營模式 (Silent Mode / Maintenance)
    # #3133: a mode query not answered is not "normal" — the mode is unknown
    # and the run names the failed query (rc 2), as for the checks above.
    operational_mode = "normal"
    maint_results, maint_err = query_prometheus(prom_url, maintenance_query(tenant))
    if maint_err:
        operational_mode = "unknown"
        errors.append(f"{PROMETHEUS_FAILURE} ({prom_url})")
    elif maint_results:
        operational_mode = "maintenance"

    if operational_mode == "normal":
        silent_results, silent_err = query_prometheus(prom_url, silent_query(tenant))
        if silent_err:
            operational_mode = "unknown"
            errors.append(f"{PROMETHEUS_FAILURE} ({prom_url})")
        elif silent_results:
            severities = [r.get("metric", {}).get("target_severity", "") for r in silent_results]
            if "warning" in severities and "critical" in severities:
                operational_mode = "silent:all"
            elif severities:
                operational_mode = f"silent:{severities[0]}"

    # 4. Profile lookup + inheritance chain (v1.12.0, optional — requires --config-dir)
    # #1522: ONE read of config_dir. The profile is the chain's own
    # `profile_name`. #2526: that read is `da-guard effective`; when it
    # cannot be made, this raises (the CLI exits 2) rather than answer
    # without the chain.
    inheritance = (chain if chain is not None
                   else _resolve_chain(tenant, base) if base is not None else None)
    profile_name = inheritance["profile_name"] if inheritance else None

    # 5. 輸出結果 (Token Saving 核心：正常時只回傳極簡 JSON)
    if not errors:
        # Skipped checks are not a pass: a tenant whose Pod and exporter were
        # never looked at must not read as healthy (issue 1513). `unchecked`
        # still exits 0 — nothing was found wrong — and batch-diagnose counts
        # it apart from healthy.
        result = {"status": "unchecked" if skipped else "healthy", "tenant": tenant}
        if operational_mode != "normal":
            result["operational_mode"] = operational_mode
        if profile_name:
            result["profile"] = profile_name
        if inheritance:
            result["inheritance_chain"] = _format_chain_summary(inheritance)
        if skipped:
            result["skipped"] = skipped
    else:
        # 只有異常時，嘗試抓取最近的 error log（MariaDB 的 deploy 名稱）
        # #2968: an extra the findings above do not depend on — a log read that
        # got no answer is recorded beside them, never raised over them (that
        # turned a finding, rc 1, into an environment error, rc 2). #3349: any
        # such read, not only a timeout — it used to read as "no log" unnamed.
        logs_error = None
        try:
            # #4884: the Pods the Pod check took, no others — none for a
            # tenant in several clusters without --cluster.
            logs = mariadb_logs(tenant, where) if is_mariadb and where != {} else None
        except (KubectlError, CommandTimeoutError) as exc:
            logs, logs_error = None, str(exc)
        error_logs = [line for line in (logs or "").split('\n') if 'ERROR' in line]

        result = {
            "status": "error",
            "tenant": tenant,
            "issues": errors,
            "recent_logs": error_logs[:3],  # 只回傳最後 3 行錯誤
        }
        if logs_error:
            # Empty recent_logs because they could not be fetched, not
            # because there were none.
            result["recent_logs_error"] = logs_error
        if operational_mode != "normal":
            result["operational_mode"] = operational_mode
        if profile_name:
            result["profile"] = profile_name
        if inheritance:
            result["inheritance_chain"] = _format_chain_summary(inheritance)
        if skipped:
            result["skipped"] = skipped
        if said:
            # #4763: where the Pod check and the logs looked, when that is
            # not just the tenant's name — the scrape's namespaces, or the
            # name assumed beside them for a series without one.
            result["pod_namespaces"] = {"namespaces": list(where), "from": said}
    # #1200 / #4884: for a tenant in several clusters, or a run given
    # --cluster — otherwise the document is what it was.
    if pod_check:
        result["pod_check"] = pod_check
    if per_cluster:
        result["exporter_clusters"] = per_cluster
    return result


@exit_on_yaml_file_error  # #1654: a file that does not decode → rc 2, named
@exit_on_served_values_error  # #2526: da-guard missing or failing → rc 2, named
@_lib_parse_cache.exit_on_parse_tree_error  # #2906: no usable parse-tree → rc 2
def main() -> Report:
    parser = ToolArgumentParser(
        description=_h('description'),
    )
    parser.add_argument("tenant", help=_h('tenant'))
    add_prometheus_arg(parser, help_text=_h('prometheus'))
    # #3751: an empty conf.d is refused naming the flag (it was da-guard's
    # "no .yaml files found in <path>", rc 2, the flag unnamed).
    _lib_input.add_input(parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
                         empty=_lib_input.EMPTY_REFUSED, help=_h('config_dir'))
    parser.add_argument("--show-inheritance", action="store_true",
                        help=_h('show_inheritance'))
    parser.add_argument("--cluster", metavar="DA_CLUSTER", default=None, help=_h('cluster'))
    # #452: diagnose emits JSON by design (consumers parse its
    # stdout as JSON). --json is
    # the default, accepted explicitly so the documented
    # `da-tools diagnose ... --json | jq` idiom works and matches the
    # convention required of new subcommands (see dev-rules.md).
    add_json_arg(parser, "Emit machine-readable JSON to stdout (default).", default=True)
    args = parser.parse_args()
    # One reader of --config-dir for the run: the one `declared_trees` judged.
    with _lib_parse_cache.session():
        return _main(args)


def _main(args: argparse.Namespace) -> Report:
    if args.show_inheritance and args.config_dir is None:
        print("ERROR: --show-inheritance requires --config-dir",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)  # #452: missing required arg
    conf_d = None
    if args.config_dir is not None:
        # #1524: before any query — a run told to read a tree it cannot
        # read stops here (rc 2), not after the cluster checks. #3751:
        # judged once — the path, a root da-guard cannot list, a tree with
        # no config file — each refusal naming --config-dir.
        [conf_d] = _lib_parse_cache.declared_trees(args, "config_dir", lang="en")

    if args.show_inheritance:
        # #2526: fail closed — da-guard missing or failing, or a file the
        # exporter's load drops, exits 2 through the decorators on main();
        # #1524: so does a tree without the tenant (TenantNotFoundError).
        inheritance = _resolve_chain(args.tenant, conf_d)
        return Report(inheritance, EXIT_OK)  # #3216: run() encodes it

    try:
        result = _check(args.tenant, prometheus_url(args.prometheus), base=conf_d, chain=None,
                        cluster=args.cluster)
    except KubectlError as exc:
        # issue 1513 / #2968 / #3349: no answer from the cluster — kubectl
        # missing (the da-tools image ships none), forbidden, unreachable or
        # out of time — is the environment: rc 2 and one stderr line (stdout
        # empty under --json, #3558); never "Pod not found" (rc 1).
        raise KubectlError(f"{exc}; the MariaDB Pod check needs kubectl and a cluster "
                           "that answers") from None
    except CommandTimeoutError as exc:
        # #2968: the caller's deadline passed before kubectl could start.
        print(f"ERROR: {exc}; the MariaDB Pod check needs kubectl and a cluster "
              "that answers", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    # issue 1513: `status: error` used to exit 0, so `da-tools diagnose t && …`
    # passed on an unhealthy tenant. #3216: run() encodes the document.
    # #3617: rc 2 (a Prometheus query not answered) is a partial answer —
    # the rest of the check, the queries not answered named.
    # The parts: each Prometheus query failed, plus the Pod check (answered:
    # a kubectl that did not answer ended the run above).
    failed = [str(i) for i in result.get("issues", []) if str(i).startswith(PROMETHEUS_FAILURE)]
    if exit_code(result) != EXIT_CALLER_ERROR:
        return Report(result, exit_code(result))
    return Report(result, EXIT_CALLER_ERROR, unanswered=failed, of=len(failed) + 1)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
