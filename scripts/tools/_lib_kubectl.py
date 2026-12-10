"""Run kubectl: the one place that starts it, for reads and writes (#3207, #3210, #3539).

kubectl is an engine of ``_lib_engine`` (``ENGINES``, a proof per verb in
``PROOFS``): ``kubectl_run`` locates it and runs it there, so whether it
started at all is decided once, for every tool. It returns kubectl's
``CompletedProcess`` when kubectl ran to an exit status of its own, and
raises ``KubectlError`` when there is none to read:

* kubectl is not on PATH, or is there and cannot be started (no execute
  permission, a file the kernel cannot execute, a ``#!`` interpreter that
  does not exist) — nothing was sent to the cluster;
* kubectl does not finish within the timeout, or is killed by a signal. ⛔
  For a write (``apply``, ``patch``, ``replace``, ``label``, ``delete``) that says nothing
  about the cluster: the request may have been sent and applied.

kubectl's stdin is the caller's manifest when one is given; otherwise the
tool's own stdin (an exec credential plugin that prompts on the terminal
can), except for the readers below, which give it ``/dev/null`` unless
asked (``inherit_stdin``).

What a non-zero exit status means is the caller's to say (a write the
cluster refused, ``create --dry-run=client`` refusing a key name); the
readers below say it for reads.

One reader for the ops tools that ask a cluster whether something exists.
Its rule is the one #3133 set for Prometheus: a query that got no answer is
never "no data". ``kubectl_list`` returns the listed objects only when
kubectl answered (rc 0, a JSON list); every other outcome raises
``KubectlError``:

* no exit status of kubectl's own (above);
* kubectl exits non-zero — the cluster cannot be reached, the caller may not
  list the kind (forbidden), or the kind does not exist (a CRD that is not
  installed). Measured on kubectl 1.37.1 against a real kube-apiserver: a
  forbidden list exits 1 **and still prints an empty List on stdout**, so the
  exit code is read first and stdout never on its own;
* rc 0 with stdout that is not a JSON object whose ``items`` is a list of
  objects.

An empty list therefore means one thing: kubectl answered, and nothing
matched.

A single named object is read with ``kubectl_get`` — ``kubectl get <kind>
<name> --ignore-not-found -o json``: rc 0 with the object, or rc 0 with
empty stdout when it does not exist; every failure is still rc≠0. It needs
only the ``get`` verb, which a Role restricted by ``resourceNames`` grants
(a ``--field-selector`` list needs ``list``, which such a Role refuses —
measured on kubectl 1.37.1: get rc 0, field-selector list rc 1 Forbidden).

A container's log is read with ``kubectl_logs`` — ``kubectl logs``, the
one read here that is not a ``get``: its text when kubectl answered, else
``KubectlError`` on the same terms (#3349).

``KubectlError`` is a named caller error (reason ``kubectl_error``):
uncaught, ``run()`` ends the process at rc 2 with one ``ERROR:`` line.

A write that exits non-zero is the caller's to judge, but not every such
exit is the cluster refusing the change: ``environment_failure`` tells,
from kubectl's own message (``kubectl_message``), an answer the cluster gave
(``Error from server …``, or a 422's ``The … is invalid``) from no answer at
all — not reached, not authenticated, no usable kubeconfig — or an RBAC
refusal: the caller's environment, a caller error (rc 2) (#4621).
"""
from __future__ import annotations

import json
import re
import subprocess
from typing import Any, Optional, Sequence

import _lib_engine
from _lib_exitcodes import CallerError
# #4626: the one cut for a child's text kept in lines lives with peer_text;
# re-exported here for kubectl's callers.
from _lib_label import UNPRINTABLE_KEEP_LINES as _UNPRINTABLE
from _lib_label import printable_stderr  # noqa: F401


#: What a ConfigMap's `data` (with `binaryData`) may total: k8s core
#: validation (`ValidateConfigMap`: the VALUES summed — `data` as UTF-8,
#: `binaryData` decoded — keys and metadata not counted,
#: `> core.MaxSecretSize` -> "may not exceed 1048576 bytes"). A
#: Secret has the same ceiling. The one copy every tool that writes a
#: ConfigMap checks against (#3900).
CONFIGMAP_DATA_LIMIT_BYTES = 1024 * 1024

#: What an object's annotations may total (apimachinery
#: `TotalAnnotationSizeLimitB`, checked before the `data` rule): a
#: client-side `kubectl apply` stores the whole object in the
#: `last-applied-configuration` annotation, so an object over this fails
#: there with `metadata.annotations: Too long`; `--server-side` and
#: `kubectl replace` store no such annotation (#3900).
ANNOTATION_TOTAL_LIMIT_BYTES = 256 * 1024

#: The per-object annotation that makes Argo CD sync an object with
#: server-side apply (its `ServerSideApply=true` sync option, set on the
#: object rather than on the Application). #4477: `threshold-config` is
#: applied server-side only — a client-side apply stores the whole object in
#: `last-applied-configuration` and fails at ANNOTATION_TOTAL_LIMIT_BYTES,
#: a quarter of the data limit — so both producers of it (`make
#: configmap-assemble`, i.e. `da-guard confd-split`, and the kustomize base
#: `da-tools init --deploy kustomize` writes) put `ServerSideApply=true` among
#: that annotation's comma-separated options (confd-split adds `Prune=false`
#: for its shards, ADR-042), and `gitops-check --kustomize-base` refuses a
#: base without it.
#: #4477: how the threshold-config ConfigMap is applied, the one form every
#: remedy prints. Server-side, so no last-applied annotation (256 KiB) caps
#: it; --force-conflicts keeps the overwrite the client-side apply it
#: replaces always did (git wins over a break-glass `kubectl patch`).
SERVER_SIDE_APPLY = "kubectl apply --server-side --force-conflicts"
ARGOCD_SSA_ANNOTATION = ("argocd.argoproj.io/sync-options", "ServerSideApply=true")

#: How many of the largest values a size refusal names.
OVERFLOW_NAMED = 5


def configmap_data_overflow(sizes: "dict[str, int]") -> "list[tuple[str, int]] | None":
    """The ConfigMap size rule (CONFIGMAP_DATA_LIMIT_BYTES) for values of
    *sizes* bytes, by key: None when their sum is within it, else the
    largest OVERFLOW_NAMED (key, bytes), largest first — what a refusal
    names, since the API server's own refusal names no key. Asked by
    `gitops-check --kustomize-base` (#4477); `make configmap-assemble` is
    `da-guard confd-split`, whose shards stop at 512 KiB each (ADR-042)."""
    if sum(sizes.values()) <= CONFIGMAP_DATA_LIMIT_BYTES:
        return None
    return sorted(sizes.items(), key=lambda kv: (-kv[1], kv[0]))[:OVERFLOW_NAMED]


class KubectlError(CallerError):
    """kubectl gave no exit status of its own, or no usable answer to a read
    (see the module docstring). ``stderr`` is kubectl's whole stderr when it
    exited non-zero on a read (the message names its last line only)."""

    reason = "kubectl_error"
    stderr: str = ""


def _last_line(text: str) -> str:
    """kubectl's own message is its last stderr line: before it, client-go
    may log (``E1024 … memcache.go … Couldn't get current server API group
    list``) on an unreachable cluster. It goes into an error message, so its
    control characters are replaced like ``printable_stderr``'s: a last line
    of ``failed\x1b[2J`` must not clear the operator's screen."""
    for line in reversed((text or "").splitlines()):
        if line.strip():
            return line.strip().translate(_UNPRINTABLE)[:300]
    return ""


#: #4621: the cluster's answer, in kubectl's words — `Error from server
#: (<Reason>): <message>` or `Error from server: <message>` — or, for a 422,
#: `The <Kind> "<name>" is invalid: …` / `The request is invalid…`, which
#: kubectl's checkErr prints without that prefix (#4640). A kubectl that exited non-zero with no such
#: line got no answer from the cluster about the change: everything else it
#: writes is about the caller's side — measured on kubectl v1.37.1: a closed
#: port, a name that does not resolve, a TLS error, a credential plugin that
#: failed or is not installed (client-go prints the plugin's own stderr before
#: kubectl's message), a 401, a kubeconfig that does not load, names no
#: context, holds a bad certificate, URL or token file, or still uses a
#: removed `auth-provider`. Classifying the answer, not the failures, is what
#: keeps an unlisted failure out of exit 1.
_CLUSTER_ANSWER = re.compile(
    # #4621 review: a group-version's discovery that fails with a 5xx/403
    # reads as a resource type the server does not have — its answer too
    r'Error from server\b|error: the server doesn\'t have a resource type ')

#: #4640: a 422 is printed by kubectl's checkErr without "Error from server" —
#: `The request is invalid[: <message>]`, or `The <Kind> "<name>" is invalid:
#: <causes>` (kubectl pkg/cmd/util/helpers.go checkErr). Plain English, so it
#: is the answer only as the first line of kubectl's own message (checkErr
#: prints one message, last; the server's `Warning:` lines may come first)
#: with no other answer or no-answer message after it: not a line of a
#: plugin's prose in front, or of an install hint.
_INVALID_ANSWER = re.compile(r'The request is invalid\b|The \S* "(?:[^"\\]|\\.)*" is invalid\b')

#: The one answer from the cluster that is the caller's environment: RBAC, in
#: the authorizer's own words, `Error from server (Forbidden): <resource>[
#: "<name>"] is forbidden: User "<user>" cannot <verb> ...`. A 403 is also what
#: an admission webhook (Gatekeeper's `admission webhook "..." denied the
#: request: ...`) or a ValidatingAdmissionPolicy (`... is forbidden:
#: ValidatingAdmissionPolicy '...' ... denied request: ...`) answers with: the
#: cluster refusing the change, as a 400 webhook denial or a 5xx is.
_RBAC_REFUSAL = re.compile(
    r'Error from server \(Forbidden\): [\w.-]+(?: "[^"]*")? is forbidden: User "[^"]*" cannot ')

#: Which kind of no-answer kubectl's own message names, for the operator; a
#: message none of these match is still no answer (`no_answer`).
ENVIRONMENT_FAILURES: "tuple[tuple[str, re.Pattern[str]], ...]" = (
    ("unauthenticated", re.compile(r"Unable to connect to the server: getting credentials: ")),
    ("refused", re.compile(r"The connection to the server \S+ was refused")),
    ("unreachable", re.compile(r"Unable to connect to the server: ")),
    ("unauthenticated", re.compile(r"error: You must be logged in to the server\b")),
    ("misconfigured", re.compile(r"Error in configuration: ")),
    ("misconfigured", re.compile(r"error: error loading config file ")),
)

#: What each kind of `environment_failure` says, before kubectl's own words.
ENVIRONMENT_FAILURE_TEXT = {
    "refused": "kubectl could not connect to the cluster",
    # Not "nothing was sent": a request sent and then timed out, or whose
    # connection closed before the answer (`... : EOF`), reads the same.
    "unreachable": ("kubectl got no answer from the cluster (if the connection broke after "
                    "the request was sent, the step may have been applied)"),
    "unauthenticated": "the cluster did not accept kubectl's credentials, or kubectl could not get them",
    "misconfigured": "kubectl's configuration (kubeconfig) could not be used",
    "forbidden": "RBAC refused this identity",
    "no_answer": "kubectl got no answer from the cluster about this step",
}

def environment_failure_text(kind: str, *, write: bool) -> str:
    """What *kind* says before kubectl's own words. ``unreachable`` warns that
    a step may have been applied only for a write: a read changes nothing
    (#4640 review)."""
    if kind == "unreachable" and not write:
        return "kubectl got no answer from the cluster"
    return ENVIRONMENT_FAILURE_TEXT[kind]


#: client-go's log line (klog's header: severity, MMDD, time, pid, file:line]).
#: A value with a line break is logged as `key=<`, its lines indented by a
#: tab, closed by a line ` >` — a value is over at the first line that is
#: neither: one never closed must not take kubectl's own message with it.
_KLOG_LINE = re.compile(r"[IWEF]\d{4} \d{2}:\d{2}:\d{2}\.\d+\s+\d+ \S+:\d+\] ")


def _split_lines(stderr: str) -> "tuple[list[str], int]":
    """*stderr* without client-go's log lines, multi-line values included,
    and how many of those lines came before the last log line."""
    lines, in_value, before_last_log = [], False, 0
    for line in (stderr or "").replace("\r\n", "\n").split("\n"):
        if in_value:
            if line == " >":
                in_value = False
                continue
            if line.startswith("\t"):
                continue
            in_value = False
        if _KLOG_LINE.match(line):
            in_value = line.endswith("=<")
            before_last_log = len(lines)
        else:
            lines.append(line)
    return lines, before_last_log


def _own_lines(stderr: str) -> "list[str]":
    """*stderr* without client-go's log lines, multi-line values included."""
    return _split_lines(stderr)[0]


#: kubectl's own failure line (``error: …``, ``Error: …``), which a hint
#: line may follow (``ensure CRDs are installed first``).
_ERROR_LINE = re.compile(r"(?:error|Error): ")


def kubectl_reason(stderr: str) -> str:
    """kubectl's failure in one line, for a table cell or a JSON detail.

    Read as ``environment_failure`` reads it: after client-go's last log
    line (a credential plugin's stderr may stand before it, #4621 review)
    and past any ``Warning:`` line. In order: the cluster's answer
    (``cluster_answer``); kubectl's last line naming an environment failure
    (``ENVIRONMENT_FAILURES``: kubectl writes it last, after an object's
    error); its first ``error:`` line (a hint may follow it); its last line.
    Printable, at most 300 characters, as ``_last_line`` (#4626 review).
    Residual, as ``environment_failure``'s: a plugin that succeeds writes no
    log line, so its own ``error:`` line can stand in front of kubectl's."""
    lines, start = _split_lines(stderr)
    own = [line.strip() for line in lines[start:]
           if line.strip() and not _WARNING_LINE.match(line)]
    said = (cluster_answer(stderr)
            or next((line for line in reversed(own)
                     for _, p in ENVIRONMENT_FAILURES if p.match(line)), None)
            or next((line for line in own if _ERROR_LINE.match(line)), None)
            or (own[-1] if own else None))
    if said:
        return said.strip().translate(_UNPRINTABLE)[:300]
    return ("no message of kubectl's own on stderr" if (stderr or "").strip()
            else "no message on stderr")


def kubectl_message(stderr: str, limit: int = 4000) -> str:
    """kubectl's own message on *stderr*: every line but client-go's log
    (``E1206 … memcache.go:381] …``, written before it on an unreachable
    cluster, a value with a line break over several lines), whole — a
    cluster's message can take several lines (Gatekeeper lists one violation
    a line) — and printable (``printable_stderr``)."""
    return printable_stderr("\n".join(_own_lines(stderr)).strip(), limit)


#: A warning the server sent with its answer, as client-go's warning writer
#: prints it before kubectl's message (rest/warnings.go: `Warning: <msg>`,
#: the word in bold yellow on a terminal) — not the first line of the message.
_WARNING_LINE = re.compile(r"(?:\x1b\[33;1m)?Warning:(?:\x1b\[0m)? ")


def _first_answer(lines: "list[str]") -> Optional[str]:
    own = [line for line in lines if line.strip() and not _WARNING_LINE.match(line)]
    if (own and _INVALID_ANSWER.match(own[0])
            and not any(p.match(line) for line in own[1:]
                        for p in (_CLUSTER_ANSWER, *(p for _, p in ENVIRONMENT_FAILURES)))):
        return own[0]
    return next((line for line in lines if _CLUSTER_ANSWER.match(line)), None)


def cluster_answer(stderr: str) -> Optional[str]:
    """The cluster's answer on *stderr* (``Error from server …``, its first
    line), read after client-go's last log line as ``environment_failure``
    reads it — a credential plugin's stderr before that line is not the
    cluster's (#4621 review) — else None. Its reason (``(Conflict)``,
    ``(NotFound)``) is read here, not anywhere in the text."""
    lines, start = _split_lines(stderr)
    return _first_answer(lines[start:])


def environment_failure(stderr: str) -> Optional[str]:
    """The kind of caller-environment failure a kubectl that exited non-zero
    names — None when the cluster answered and refused (`_CLUSTER_ANSWER`,
    not RBAC). Otherwise ``forbidden`` (RBAC), the kind kubectl's own
    message names (`ENVIRONMENT_FAILURES`, its last line matching first:
    kubectl writes it last) or ``no_answer``. For a command whose only
    answers from the cluster are API statuses, as `kubectl delete` is.

    Read after client-go's last log line: before it, a credential plugin's
    own stderr may stand, which client-go prints before each attempt — a
    plugin that runs `kubectl` itself may print `Error from server …` there
    (#4621 review). Residual: a plugin that succeeds writes no log line, so
    its stderr stays in front of kubectl's message."""
    lines, start = _split_lines(stderr)
    lines = lines[start:]
    answer = _first_answer(lines)
    if answer is not None:
        return "forbidden" if _RBAC_REFUSAL.match(answer) else None
    for line in reversed(lines):
        for kind, pattern in ENVIRONMENT_FAILURES:
            if pattern.match(line):
                return kind
    return "no_answer"



def kubectl_run(verb: str, args: Sequence[str], *, timeout: float,
                stdin_text: Optional[str] = None,
                kubeconfig: Optional[str] = None, context: Optional[str] = None,
                what: Optional[str] = None,
                inherit_stdin: bool = True) -> subprocess.CompletedProcess:
    """``kubectl <verb> <args>`` once it has exited by itself — whatever its
    exit status, which the caller reads — else ``KubectlError``: not on
    PATH, not startable, no exit within *timeout*, killed by a signal. The
    one place that starts kubectl, reads and writes alike (#3539); *verb*
    is one ``_lib_engine.PROOFS`` registers for kubectl.

    Both streams go to files, not pipes (``_lib_engine.run`` with
    ``capture="file"``): the answer is read once kubectl itself has exited,
    not when a process it leaves behind (an exec credential plugin's helper)
    lets go of a pipe (#3349 review). stdin is *stdin_text* when given, else
    the tool's own stdin — ``/dev/null`` with *inherit_stdin* False. *what*
    names the call in the error (default ``kubectl <verb>`` in backticks)."""
    what = what or f"`kubectl {verb}`"
    located = _lib_engine.locate("kubectl")
    if isinstance(located, _lib_engine.NoVerdict):
        raise KubectlError(f"{what}: {located.reason}")
    flags = (["--kubeconfig", kubeconfig] if kubeconfig else []) + (
        ["--context", context] if context else [])
    result = _lib_engine.run(located, verb, [*flags, verb, *args], timeout=timeout,
                             stdin_text=stdin_text, capture="file",
                             no_stdin=not inherit_stdin)
    if isinstance(result, _lib_engine.NoVerdict):
        raise KubectlError(f"{what}: {result.reason}")
    return result.proc


def _answer(verb: str, args: Sequence[str], what: str, timeout: float, *,
            kubeconfig: Optional[str], context: Optional[str] = None,
            inherit_stdin: bool = False) -> str:
    """kubectl's stdout when it answered a read (rc 0), else ``KubectlError``:
    no exit status of its own (``kubectl_run``), or a non-zero one (named by
    kubectl's own last stderr line; the whole stderr is on the error)."""
    proc = kubectl_run(verb, args, timeout=timeout, kubeconfig=kubeconfig,
                       context=context, what=what, inherit_stdin=inherit_stdin)
    if proc.returncode != 0:
        why = _last_line(proc.stderr) or "no message on stderr"
        error = KubectlError(f"{what} failed (exit {proc.returncode}): {why}")
        error.stderr = proc.stderr
        raise error
    return proc.stdout


def kubectl_list(kind: str, *, namespace: Optional[str] = None,
                 selector: Optional[str] = None,
                 field_selector: Optional[str] = None,
                 kubeconfig: Optional[str] = None,
                 context: Optional[str] = None,
                 timeout: float = 10,
                 inherit_stdin: bool = False) -> list[dict[str, Any]]:
    """The objects of *kind* kubectl lists, or ``KubectlError``.

    *selector* is a label selector (``-l``), *field_selector* a field
    selector; *namespace* None lists in kubectl's current namespace;
    *context* is kubectl's ``--context``; *inherit_stdin* gives kubectl the
    tool's own stdin instead of ``/dev/null``.
    """
    args = [kind]
    if namespace is not None:
        args += ["-n", namespace]
    if selector:
        args += ["-l", selector]
    if field_selector:
        args += ["--field-selector", field_selector]
    args += ["-o", "json"]
    what = f"`kubectl get {kind}`" + (f" in namespace {namespace!r}" if namespace is not None else "")
    out = _answer("get", args, what, timeout, kubeconfig=kubeconfig, context=context,
                  inherit_stdin=inherit_stdin)
    try:
        doc = json.loads(out)
    except ValueError as exc:
        raise KubectlError(f"{what}: output is not JSON ({exc})") from exc
    items = doc.get("items") if isinstance(doc, dict) else None
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise KubectlError(f"{what}: output is not a list of objects")
    return items


def kubectl_get(kind: str, name: str, *, namespace: Optional[str] = None,
                kubeconfig: Optional[str] = None,
                timeout: float = 10) -> Optional[dict[str, Any]]:
    """The object *kind*/*name*, None when it does not exist, or
    ``KubectlError`` when kubectl does not answer (see the module docstring).
    Needs only ``get`` on that object."""
    args = [kind, name]
    if namespace is not None:
        args += ["-n", namespace]
    args += ["--ignore-not-found", "-o", "json"]
    what = f"`kubectl get {kind} {name}`" + (f" in namespace {namespace!r}" if namespace is not None else "")
    out = _answer("get", args, what, timeout, kubeconfig=kubeconfig)
    if not out.strip():
        return None
    try:
        doc = json.loads(out)
    except ValueError as exc:
        raise KubectlError(f"{what}: output is not JSON ({exc})") from exc
    if not isinstance(doc, dict):
        raise KubectlError(f"{what}: output is not an object")
    return doc


def kubectl_logs(namespace: str, target: str, *, container: Optional[str] = None,
                 tail: Optional[int] = None, kubeconfig: Optional[str] = None,
                 timeout: float = 10) -> str:
    """The log text of *target* (``pod/x``, ``deploy/x``) in *namespace*, or
    ``KubectlError`` when kubectl does not answer (see the module docstring)."""
    args = ["-n", namespace, target]
    if container:
        args += ["-c", container]
    if tail is not None:
        args += [f"--tail={tail}"]
    return _answer("logs", args, f"`kubectl logs {target}` in namespace {namespace!r}",
                   timeout, kubeconfig=kubeconfig)
