#!/usr/bin/env python3
"""cutover_tenant.py — 切換一個租戶的 migrated 規則。

在 validate_migration.py --auto-detect-convergence 產出 cutover-readiness.json
（連續多輪兩邊響的告警都一致）後執行。前後要做的事見 docs/shadow-monitoring-sop.md：

  1. 停止 Shadow Monitor Job
  2. 在 conf.d 的租戶檔寫入 `tenants.<tenant>._routing_migrated: active`
  3. 印出接下來要由人依序做的事：套用重新產生的路由、確認新告警送達、
     移除這個租戶的舊規則
  4. 驗證租戶的閾值仍在 Prometheus

舊規則由人移除、排在最後（#5234）：路由套用之前，migrated 告警送往不通知的
receiver，先刪舊規則就沒有任何一邊會通知。舊規則放在哪裡、是否與其他租戶共用
同一個 ConfigMap，本工具不知道，所以也不代刪。

第 2 步（#4227、#4277）：migrated 告警的切換是 conf.d 的 `_routing_migrated:
active` 加上重新產生的路由——不再是 ConfigMap 上的 `migration_status` label。
寫入走 `da-guard write`（`_lib_confedit`，ADR-203 §2：只有 Go 寫 conf.d），
寫進宣告該租戶的那一個租戶檔（產生器先合併根目錄平台檔的 `tenants:`、再以租戶
自己的檔覆蓋，所以寫租戶檔一定生效）。沒有任何租戶檔宣告它、有兩個以上的檔宣告
它、或有 parse-tree 讀不了而可能宣告它的路徑時是呼叫端錯誤（rc 2，點名），在
任何步驟之前就結束、什麼都不寫；寫入被 da-guard 拒絕也一樣（先以 --dry-run 判過
一次，才動叢集）。租戶檔裡已經是 `active` 時不寫（不論引號寫法），照樣成功。
重新產生路由之前，該租戶的 migrated 告警仍送往
`migrated-alerts-shadow`。

用法:
  # 正常切換（需 cutover-readiness.json 顯示 ready: true）
  python3 cutover_tenant.py \\
    --readiness-json validation_output/cutover-readiness.json \\
    --tenant db-a --config-dir conf.d \\
    --prometheus http://localhost:9090

  # 預覽模式（印出步驟與會改的檔，不執行、不寫檔）
  python3 cutover_tenant.py \\
    --readiness-json validation_output/cutover-readiness.json \\
    --tenant db-a --config-dir conf.d --dry-run

  # 強制切換（忽略 readiness 狀態）
  python3 cutover_tenant.py \\
    --readiness-json validation_output/cutover-readiness.json \\
    --tenant db-a --config-dir conf.d --force

需求:
  - kubectl 已配置且可存取目標叢集
  - da-guard（`$DA_GUARD_BINARY`，否則 `$PATH`）：讀寫 --config-dir
  - cutover-readiness.json 由 validate_migration.py --auto-detect-convergence 產出
  - Prometheus Query API 可存取（用於 health check）
"""

import sys
import os
import argparse
import datetime
import shlex

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, partial_answer)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402
import _lib_input  # noqa: E402  (#3445: --readiness-json is read by the lib)
from _lib_shadow_report import READINESS_FIELDS  # noqa: E402  (#4227: the one definition)
from _lib_kubectl import (  # noqa: E402  (#3539)
    KubectlError, environment_failure, environment_failure_text, kubectl_message, kubectl_run)
import _lib_confedit  # noqa: E402  (ADR-203 §2: only Go writes conf.d)
from _grar_routes import MIGRATED_SHADOW_RECEIVER  # noqa: E402  (#4277: the one spelling)
import _lib_exitcodes  # noqa: E402
import _lib_parse_cache  # noqa: E402  (#4227: --config-dir is a declared conf.d)
from _lib_confd import printable_name  # noqa: E402
from _lib_parse_tree import ParseTreeError  # noqa: E402
from _lib_prometheus import (  # noqa: E402
    QueryError, collapse_replicas, prometheus_instant, vector_count,
)


def threshold_rows_query(tenant: str) -> str:
    """How many user_threshold rows the exporter serves for *tenant*, counted
    once however many exporter replicas serve them (#3483)."""
    selector = 'user_threshold{tenant="' + tenant + '"}'
    return f"count({collapse_replicas(selector)})"


# ---------------------------------------------------------------------------
# Readiness JSON
# ---------------------------------------------------------------------------

#: #4227: the fields `validate --auto-detect-convergence` writes, one
#: definition (`_lib_shadow_report.READINESS_FIELDS`). A readiness of the
#: numeric comparison (convergence_percentage …) lacks them: rc 2, named.
REQUIRED_READINESS_FIELDS = frozenset(READINESS_FIELDS)

# #452/#737: machine-readable marker prefix for caller-error-class step
# failures (transport to Prometheus, env precondition) so the orchestrator
# can map them to EXIT_CALLER_ERROR (2) instead of EXIT_VIOLATION (1)
# without fragile free-text matching.
CALLER_ERROR_PREFIX = "[caller-error] "


#: --readiness-json: a JSON object. A path or content that cannot be read,
#: or a top level that is no object, is a caller error named by the lib
#: (#3415 / #3445) before any step runs.
READINESS_DOCUMENT = _lib_input.Document("json", dict)


def load_cutover_readiness(data, tenant=None):
    """Validate a parsed cutover-readiness.json (`READINESS_DOCUMENT`): every
    field there, ``ready`` a boolean, and — given *tenant* — the readiness
    of that tenant (#4227: one tenant's readiness cut another over).

    Returns *data*, which holds at least every field of
    ``_lib_shadow_report.READINESS_FIELDS``.
    Raises ValueError on schema violation.
    """
    missing = REQUIRED_READINESS_FIELDS - set(data.keys())
    if missing:
        raise ValueError(f"Missing required fields: {sorted(missing)}")
    if not isinstance(data["ready"], bool):
        raise ValueError(f"'ready' is not a boolean (got {data['ready']!r})")
    if tenant is not None and data["tenant"] != tenant:
        raise ValueError(f"the readiness is tenant {data['tenant']!r}'s, not {tenant!r}'s: "
                         "run validate --auto-detect-convergence for this tenant")
    return data


# ---------------------------------------------------------------------------
# Kubectl helpers
# ---------------------------------------------------------------------------

#: kubectl verbs that change nothing in the cluster.
_READ_VERBS = frozenset({"get", "describe", "logs", "version", "auth", "api-resources"})


def _run_kubectl(args, dry_run=False):
    """Run a kubectl command (list form, no shell).

    Returns (success: bool, output: str).
    In dry_run mode, prints the command and returns success.
    """
    if dry_run:
        print(f"  [dry-run] kubectl {' '.join(args)}", file=sys.stderr)
        return True, "(dry-run)"
    try:
        # #3539: started in one place (_lib_kubectl), every step a write.
        result = kubectl_run(args[0], args[1:], timeout=30,
                             what=f"`kubectl {' '.join(args[:3])}`")
    except KubectlError as exc:
        # #452/#737: kubectl not on PATH, not startable, or no exit within
        # 30s = env/transport failure = caller-error (exit 2). ⛔ The message
        # says which: a step that did not finish in time may have been sent.
        return False, f"{CALLER_ERROR_PREFIX}{exc}"
    output = result.stdout.strip()
    if result.returncode != 0:
        # kubectl's own message, whole and printable (client-go's log lines
        # above it are not part of it).
        why = kubectl_message(result.stderr) or f"exit code {result.returncode}"
        # #4621: no answer about the change — the cluster not reached, the
        # credentials, the kubeconfig or RBAC refused — is the caller's
        # environment (exit 2),
        # as an unreachable Prometheus is; a refusal the cluster gave is 1.
        kind = environment_failure(result.stderr)
        if kind:
            # "May have been applied" is said only of a step that changes
            # something: a read that got no answer changed nothing.
            text = environment_failure_text(kind, write=args[0] not in _READ_VERBS)
            return False, f"{CALLER_ERROR_PREFIX}{text}: {why}"
        return False, why
    return True, output


# ---------------------------------------------------------------------------
# Cutover step functions
# ---------------------------------------------------------------------------

def stop_shadow_job(namespace="monitoring", dry_run=False):
    """Step 1: Stop Shadow Monitor Job."""
    ok, msg = _run_kubectl(
        ["delete", "job", "shadow-monitor", "-n", namespace,
         "--ignore-not-found=true"],
        dry_run=dry_run,
    )
    if ok and not msg:
        # --ignore-not-found prints nothing when there is no such Job.
        msg = f"no Job named shadow-monitor in namespace {namespace}: nothing to stop"
    return ok, msg


#: #4277: the conf.d key whose `active` ends the tenant's shadow routing. The
#: receiver its migrated alerts go to until the routes are regenerated is the
#: route generator's (`_grar_routes`, the one spelling).
ROUTING_MIGRATED_KEY = "_routing_migrated"
ROUTING_MIGRATED_ACTIVE = "active"


#: Step 3's name: it prints what is left to do, it does none of it.
REMAINING_STEP = "Print the remaining manual steps"


class TenantFileError(Exception):
    """The tenant file step 2 writes cannot be chosen: a caller error (rc 2),
    before any step runs."""


class WriteJudgementError(TenantFileError):
    """The file is chosen, but da-guard refuses the write step 2 makes when
    judged (`--dry-run`): a caller error (rc 2), before any step runs."""


def _routing_migrated_ops(tenant):
    return [_lib_confedit.set_op(["tenants", tenant, ROUTING_MIGRATED_KEY],
                                 _lib_confedit.str_value(ROUTING_MIGRATED_ACTIVE))]


def tenant_file(config_dir, tenant):
    """The one tenant file of *config_dir* (root-relative, '/') that declares
    *tenant* (`_lib_parse_cache.declared_tenants`: tenant files only — a root
    platform file's `tenants:` cannot create a tenant, and the tenant's own
    file overrides it). Raises TenantFileError when no file declares it, two
    or more do, or a path parse-tree cannot read may (the tenant set is
    unknown); ParseTreeError for no usable da-guard."""
    declared, unknown = _lib_parse_cache.declared_tenants(
        _lib_parse_cache.reader_for(config_dir))
    shown = printable_name(tenant)
    if unknown:
        raise TenantFileError(
            f"--config-dir {printable_name(str(config_dir))}: cannot tell which file declares "
            f"tenant '{shown}': da-guard parse-tree cannot read {len(unknown)} path(s) that are "
            "or may hide a tenant file: " + "; ".join(
                f"{printable_name(u.file)} ({printable_name(u.kind)})" for u in unknown)
            + "; nothing was written")
    files = declared.get(tenant, [])
    if not files:
        raise TenantFileError(
            f"--config-dir {printable_name(str(config_dir))}: no tenant file declares tenant "
            f"'{shown}' — {ROUTING_MIGRATED_KEY} is written "
            "into the tenant's own file (a root platform file's tenants: cannot declare one); "
            "nothing was written")
    if len(files) > 1:
        raise TenantFileError(
            f"--config-dir {printable_name(str(config_dir))}: tenant '{shown}' is declared in "
            f"{len(files)} files ({', '.join(printable_name(f) for f in files)}) — "
            "threshold-exporter rejects such a tree; keep the tenant in one file; "
            "nothing was written")
    return files[0]


def _edit_failure(exc):
    """The message of a `da-guard write` that did not write *exc*'s file."""
    if isinstance(exc, _lib_confedit.PartialWrite):
        return (f"the write stopped part-way: {exc.cause}; may have been written, not rolled "
                f"back: {', '.join(printable_name(p) for p in (*exc.written, *exc.maybe_written)) or '(none)'}")
    if isinstance(exc, ParseTreeError):
        return (f"cannot write the conf.d file through `da-guard write` (ADR-203 §2): {exc}; "
                "nothing was written")
    return f"{exc} — nothing was written"


_EDIT_ERRORS = (_lib_confedit.EditError, _lib_confedit.PartialWrite, ParseTreeError,
                _lib_exitcodes.CallerError)


def plan_routing_migrated(config_dir, tenant):
    """Before any step: the tenant file step 2 writes, and da-guard's
    judgement of that write (`--dry-run`, nothing written): `(rel, result)`.
    Raises TenantFileError (rc 2)."""
    rel = tenant_file(config_dir, tenant)
    # Already `active` in the tenant's own file (the value that wins): no
    # write at all. da-guard would answer `unchanged` only for the very text
    # it writes (`"active"`), and rewrite a plain `active` to it.
    block = (_lib_parse_cache.reader_for(config_dir).read(rel).get("tenants") or {}).get(tenant)
    if isinstance(block, dict) and block.get(ROUTING_MIGRATED_KEY) == ROUTING_MIGRATED_ACTIVE:
        return rel, {"path": rel, "status": _lib_confedit.UNCHANGED}
    try:
        result = _lib_confedit.edit(config_dir, rel, _routing_migrated_ops(tenant), dry_run=True)
    except _EDIT_ERRORS as exc:
        raise WriteJudgementError(
            f"--config-dir {printable_name(str(config_dir))}: {printable_name(rel)}: "
            f"da-guard write: {_edit_failure(exc)}") from exc
    return rel, result


def mark_routing_migrated(config_dir, rel, tenant, dry_run=False, planned=None):
    """Step 2: `tenants.<tenant>._routing_migrated: active` in the tenant file
    *rel* of *config_dir*, through `da-guard write` (ADR-203 §2). A dry run
    writes nothing: it names the file (*planned*: `plan_routing_migrated`'s
    judgement, else judged now). Already `active` (*planned* `unchanged`):
    nothing written, a success — once the tree is confirmed the one judged
    (a `--dry-run` that carries its identity: step 1 ran in between, and
    the file may have been changed since).

    The tree changed after its judgement (da-guard `tree_changed`,
    `InputChanged`): nothing written, a caller-error failure of this step,
    so the steps already run are reported (`InputChanged` is caught only
    to owe that report, as its docstring allows)."""
    shown = printable_name(os.path.join(str(config_dir), rel))
    where = f"{shown}: tenants.{printable_name(tenant)}.{ROUTING_MIGRATED_KEY}"
    try:
        if planned is not None and dry_run:
            result = planned
        elif planned is not None and planned["status"] == _lib_confedit.UNCHANGED:
            # The judgement still holds only for the tree it was made on.
            _lib_confedit.edit(config_dir, rel, _routing_migrated_ops(tenant), dry_run=True)
            result = planned
        elif dry_run:
            result = _lib_confedit.edit(config_dir, rel, _routing_migrated_ops(tenant),
                                        dry_run=True)
        else:
            result = _lib_confedit.edit(config_dir, rel, _routing_migrated_ops(tenant))
    except _lib_exitcodes.InputChanged as exc:
        return False, (f"{CALLER_ERROR_PREFIX}{shown}: da-guard write: {exc}; "
                       "nothing was written")
    except _EDIT_ERRORS as exc:
        return False, f"{CALLER_ERROR_PREFIX}{shown}: da-guard write: {_edit_failure(exc)}"
    for warning in result.get("warnings") or []:
        print(f"  ⚠ {printable_name(rel)}: {printable_name(str(warning))}", file=sys.stderr)
    if result["status"] == _lib_confedit.UNCHANGED:
        return True, f"{where} is already {ROUTING_MIGRATED_ACTIVE} (unchanged)"
    if dry_run:
        print(f"  [dry-run] would write {where}: {ROUTING_MIGRATED_ACTIVE}", file=sys.stderr)
        return True, "(dry-run)"
    return True, f"{where}: {ROUTING_MIGRATED_ACTIVE} written"


def remaining_steps(config_dir, tenant, namespace="monitoring"):
    """Step 3: what the operator does next, in the order that leaves no gap
    without notifications (#5234): the routes first, the old rules last. The
    two route commands (cluster or GitOps), on stderr, each argument shell-quoted
    (a path with a space or a `$` pastes as one word). Always a success:
    nothing in the cluster changed."""
    shown = shlex.quote(printable_name(str(config_dir)))
    ns = shlex.quote(printable_name(str(namespace)))
    print(f"  a. Re-generate the Alertmanager routes from the same conf.d root; until then "
          f"the tenant's migrated alerts still go to {MIGRATED_SHADOW_RECEIVER}:",
          file=sys.stderr)
    print(f"    da-tools generate-routes --config-dir {shown} --apply --namespace {ns}",
          file=sys.stderr)
    print(f"    # GitOps: da-tools generate-routes --config-dir {shown} --output-configmap "
          f"--namespace {ns} --base-config <your-alertmanager.yml> -o <file>, "
          "then commit and apply it", file=sys.stderr)
    print("  b. Check that a migrated alert reaches the tenant's receiver.", file=sys.stderr)
    print(f"  c. Only then remove the old rules of tenant {printable_name(tenant)}. Until you "
          "do, both sides notify; if you do it before a and b, nobody is notified. Rules of "
          "tenants not yet cut over must stay.", file=sys.stderr)
    return True, "NOT done by this tool: a, b and c above"


def verify_health(tenant, prometheus_url, dry_run=False):
    """Step 4: Post-cutover health verification.

    Queries Prometheus to check that the tenant's threshold metrics
    are present and no critical alerts are unexpectedly missing.
    """
    if dry_run:
        print(f"  [dry-run] query {prometheus_url} for tenant={tenant} health",
              file=sys.stderr)
        return True, "(dry-run)"

    # Check threshold metrics exist for tenant
    # Distinct rows, not samples: each exporter replica serves every row (#3483).
    query = threshold_rows_query(tenant)
    try:
        count = vector_count(prometheus_instant(prometheus_url, query))
    except QueryError as exc:
        # #452/#737: cannot reach Prometheus = caller-error (transport), not a
        # cutover finding. #3133: nor is an answer that could not be read —
        # it used to read as "no threshold metrics" (exit 1).
        return False, f"{CALLER_ERROR_PREFIX}Prometheus query failed: {exc}"
    if count is None:
        return False, f"No threshold metrics found for tenant={tenant}"
    return True, f"tenant={tenant}: {count} threshold metrics active"


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def apply_cutover(readiness_doc, tenant, prometheus_url, *, config_dir,
                  namespace="monitoring", dry_run=False, force=False):
    """Execute all cutover steps in sequence. *readiness_doc* is the parsed
    --readiness-json (``_lib_input.document``: read and judged before this);
    *config_dir* the conf.d root (--config-dir, judged before this). The
    tenant file step 2 writes, and that write, are judged before any step
    (`plan_routing_migrated`): a caller error stops the run there.

    Returns dict: {success, steps_completed, failed_step, message, timestamp}
    """
    report = {
        "success": False,
        "steps_completed": [],
        "failed_step": None,
        "message": "",
        # #452/#737: True when the failure was caller-error class
        # (load/transport/env precondition) → maps to EXIT_CALLER_ERROR (2).
        "caller_error": False,
        "timestamp": datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat(),
    }

    # ── Check readiness ───────────────────────────────────────────────
    try:
        readiness = load_cutover_readiness(readiness_doc, tenant)
    except ValueError as exc:
        # #452/#737: a readiness JSON without its fields = input precondition
        # failure = caller-error (exit 2), not a cutover finding (exit 1).
        report["failed_step"] = "load_readiness"
        report["message"] = str(exc)
        report["caller_error"] = True
        return report

    if not readiness.get("ready") and not force:
        report["failed_step"] = "readiness_check"
        report["message"] = (
            f"Not ready for cutover ({readiness.get('clean_rounds', '?')}/"
            f"{readiness.get('stability_window', '?')} consecutive clean rounds). "
            "Use --force to override."
        )
        return report

    if not readiness.get("ready") and force:
        print("⚠️  WARNING: Readiness check shows NOT READY — "
              "proceeding due to --force", file=sys.stderr)

    # ── The conf.d write of step 2, judged before any step (#4227) ────
    try:
        rel, planned = plan_routing_migrated(config_dir, tenant)
    except WriteJudgementError as exc:
        report["failed_step"] = "judge_confd_write"
        report["message"] = str(exc)
        report["caller_error"] = True
        return report
    except TenantFileError as exc:
        report["failed_step"] = "locate_tenant_file"
        report["message"] = str(exc)
        report["caller_error"] = True
        return report

    # ── Execute steps ─────────────────────────────────────────────────
    steps = [
        ("Stop Shadow Monitor Job",
         lambda: stop_shadow_job(namespace=namespace, dry_run=dry_run)),
        ("Set _routing_migrated: active in conf.d",
         lambda: mark_routing_migrated(config_dir, rel, tenant, dry_run=dry_run,
                                       planned=planned)),
        (REMAINING_STEP,
         lambda: remaining_steps(config_dir, tenant, namespace=namespace)),
        ("Verify tenant health",
         lambda: verify_health(tenant, prometheus_url, dry_run=dry_run)),
    ]

    for name, step_fn in steps:
        print(f"▸ {name}...", file=sys.stderr)
        ok, msg = step_fn()
        if ok:
            print(f"  ✓ {msg}", file=sys.stderr)
            report["steps_completed"].append(name)
        else:
            # #452/#737: a step may flag a caller-error-class failure
            # (transport/env) via CALLER_ERROR_PREFIX; strip it for display.
            if msg.startswith(CALLER_ERROR_PREFIX):
                report["caller_error"] = True
                msg = msg[len(CALLER_ERROR_PREFIX):]
            print(f"  ✗ {msg}", file=sys.stderr)
            report["failed_step"] = name
            report["message"] = msg
            return report

    report["success"] = True
    report["message"] = ("All cutover steps completed successfully; the Alertmanager routes "
                         "are not switched until they are re-generated, and the old rules "
                         "are still loaded (step 3)")
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    """Build argparse parser."""
    parser = ToolArgumentParser(
        description=i18n_text(
            "比對一致後切換一個租戶，讓搬過來的告警開始通知",
            "Cut one tenant over once the comparison agrees, so migrated alerts notify"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _lib_input.add_input(
        parser, "--readiness-json", decode=READINESS_DOCUMENT, required=True,
        metavar="FILE",
        help=i18n_text("validate 產出的 cutover-readiness.json",
                       "The cutover-readiness.json validate wrote"),
    )
    parser.add_argument(
        "--tenant", required=True, metavar="ID",
        help=i18n_text("要切換的租戶", "The tenant to cut over"),
    )
    # #4227: the conf.d root step 2 writes `_routing_migrated: active` into,
    # judged once before any step (`declared_trees`): the path, a root
    # da-guard cannot list and a tree with no config file are refused
    # naming the flag (rc 2).
    _lib_input.add_input(
        parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
        empty=_lib_input.EMPTY_REFUSED, required=True, metavar="DIR",
        help=i18n_text("conf.d 的根目錄，會寫入租戶的檔案",
                       "The root of conf.d; the tenant's file is written"),
    )
    add_prometheus_arg(
        parser,
        help_text=i18n_text(
        "Prometheus 的位址（預設：$PROMETHEUS_URL，否則 http://localhost:9090）",
        "Prometheus address (default: $PROMETHEUS_URL, else http://localhost:9090)"),
    )
    parser.add_argument(
        "--namespace", default="monitoring", metavar="NS",
        help=i18n_text("比對 Job 與 Alertmanager 所在的 namespace（預設：monitoring）",
                       "The namespace of the comparison Job and Alertmanager "
                       "(default: monitoring)"),
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help=i18n_text("只印出會執行的指令與會寫入的檔案",
                       "Print the commands and the file that would be written, and do nothing"),
    )
    parser.add_argument(
        "--force", action="store_true",
        help=i18n_text("還沒一致也照樣切換",
                       "Cut over even if the comparison does not agree yet"),
    )
    parser.add_argument(
        "--json-output", action="store_true",
        help=i18n_text("另外印出 JSON 報告", "Also print a JSON report"),
    )
    return parser


@_lib_parse_cache.exit_on_parse_tree_error  # ADR-203 §2: no usable da-guard → rc 2
def main():
    """CLI entrypoint."""
    try_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args()
    with _lib_parse_cache.session():  # one parse-tree document for the run
        return _run(args)


def _run(args):
    # #3415 / #3445: missing, unreadable, not JSON, not an object — rc 2,
    # named, before any step runs.
    readiness_doc = _lib_input.document(args, "readiness_json", lang="en")
    # #4227: judged once, before any step (rc 2 naming --config-dir).
    [config_dir] = (str(r) for r in _lib_parse_cache.declared_trees(args, "config_dir",
                                                                    lang="en"))
    report = apply_cutover(
        readiness_doc=readiness_doc,
        tenant=args.tenant,
        # #3528: a dry run sends nothing — the URL it would use, env not judged
        prometheus_url=prometheus_url(args.prometheus, judge=not args.dry_run),
        config_dir=config_dir,
        namespace=args.namespace,
        dry_run=args.dry_run,
        force=args.force,
    )

    if report["success"]:
        print("\n✅ Cutover steps completed.", file=sys.stderr)
        print(f"⚠️  The tenant's migrated alerts still go to {MIGRATED_SHADOW_RECEIVER} until "
              "the routes are re-generated, and the old rules are still loaded: do a, b and c "
              "of step 3, in that order.",
              file=sys.stderr)
        print("Next: run 'da-tools batch-diagnose' for full health report.",
              file=sys.stderr)
    else:
        step = report.get("failed_step", "unknown")
        msg = report.get("message", "")
        print(f"\n❌ Cutover failed at step: {step}", file=sys.stderr)
        print(f"   Reason: {msg}", file=sys.stderr)
        print("   See the rollback section of docs/shadow-monitoring-sop.md.",
              file=sys.stderr)

    # #452/#737: caller-error (bad/missing readiness JSON, unreachable
    # Prometheus, missing kubectl, a conf.d write that cannot be made) → exit 2; genuine cutover-step failure
    # (rollback-worthy finding) → exit 1.
    if args.json_output:
        # #3216: run() encodes it, after the stderr summary above.
        # #3617: the steps completed are the partial answer, the one that
        # failed is named (none completed: rc 2, stdout empty).
        return partial_answer(report, EXIT_OK if report["success"]
                              else EXIT_CALLER_ERROR if report.get("caller_error")
                              else EXIT_VIOLATION,
                              unanswered=[f"{report.get('failed_step') or 'unknown'}: "
                                          f"{report.get('message', '')}"],
                              of=len(report.get("steps_completed") or []) + 1)
    if not report["success"]:
        if report.get("caller_error"):
            sys.exit(EXIT_CALLER_ERROR)
        sys.exit(EXIT_VIOLATION)
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
