#!/usr/bin/env python3
"""check_cross_ns_url_consistency.py — cross-namespace service-URL consistency lint (#1004)

Locks in the #1004 namespace ruling: every governed service has ONE canonical
namespace — `tenant-api` lives in its dedicated `tenant-api` namespace (raw
v2.4.0 intent + GHSA blast-radius isolation) — and every service URL in Helm values, raw k8s manifests, the
portal nginx proxy and try-local must agree with it.

WHY: the past drift this lint prevents happened twice, in two shapes:
  - Helm charts / docs hardcoded `tenant-api.monitoring.svc.cluster.local`
    while the raw manifests deployed tenant-api into the `tenant-api` ns —
    the FQDN resolved to NOTHING on a raw-manifest cluster.
  - recipe-preview called bare `http://tenant-api:8080` from the `monitoring`
    ns — a bare service name only resolves inside the CALLER's own namespace,
    so the cross-ns call was unresolvable. (recipe-preview has since become a
    socket-only container in the tenant-api pod, #1040, and is no longer
    governed: it has no Service.)
All instances are fixed in the #1004 ns-hardening PR; this lint turns "fixed
once" into "CI won't let it drift back". kube-linter cannot express this
semantic check (verified: .kube-linter.yaml carries only built-in checks), so
per the hybrid lint policy this is a Vibe wrapper with NO open-source engine
— same class as check_helm_values_secrets.py (L3).

WHAT THIS CHECKS (two rules, applied to string scalars — PARSE, not grep, so
YAML comments never false-positive):
  R1 wrong-namespace FQDN: any scalar containing `<svc>.<ns>.svc[.cluster.
     local]` where svc is governed and ns != its canonical namespace.
     Context-free — a wrong-ns FQDN is wrong everywhere (incl. try-local).
  R2 bare-name cross-ns: a URL-ish bare host — `http(s)://<svc>[:port]` or
     `<svc>:<port>` — where svc is governed and the scan context's namespace
     is NOT the canonical one (or is unknown → conservative violation). A
     bare name in its canonical namespace is legitimate same-ns DNS.

Scan targets + deploy-contract context (CHART_CONTEXT_NS / per-doc
metadata.namespace):
  1. helm/*/values*.yaml       R1+R2, context = the chart's deploy contract
  2. k8s/**/*.yaml             R1+R2, context = each doc's metadata.namespace
  3. components/da-portal/nginx.conf  R1+R2, context = monitoring (da-portal)
  4. try-local/docker-compose.yaml    R1 ONLY — bare names are legitimate
     inside compose's single network; only FQDN-form drift matters there.

WHAT THIS DOES **NOT** CHECK (deliberately):
  - A scalar that is EXACTLY the bare service name with no scheme/port
    (`name: tenant-api`, `app: tenant-api` labels, the chart name itself,
    `tenant-api-netpol`) — those are object names / selectors, not hosts.
    Only URL-ish shapes (`://host`, `host:port`, dotted `.svc`) are flagged.
  - Host+port split across two YAML keys (`host: tenant-api` + `port: 8080`)
    — accepted residual; no such pattern exists in the tree today.
  - Helm templates / docs prose — values*.yaml are the URL SSOT in this repo
    (templates reference `.Values.*`); doc drift is cheap to fix and noisy to
    gate. An unmapped NEW chart gets context None → R2 fires conservatively,
    forcing a deliberate CHART_CONTEXT_NS entry.

DATA vs POLICY (#1004, Option D — "separate policy from data"): the governed
services and chart deploy-contract namespaces are DATA
and live in an external YAML file (cross_ns_url_lint.config.yaml, co-located
with this script). A non-Python contributor edits the YAML, never this code;
the LOGIC (regexes, scan, verdict) stays here. The config is loaded at import
and FAILS CLOSED — a missing / unparseable / schema-invalid config is a
caller-error (exit 2), never a silent pass (this is a security control). The
config file is co-located under scripts/tools/lint/ specifically so it is
OUTSIDE every scan glob (helm/*/values*.yaml, k8s/**/*.yaml) and both fixed
targets — the lint never scans its own data.

EXEMPTIONS: a legitimate hit is excused in lint-exemptions.toml (lint
"cross-ns-url"; `match` = a literal piece of the offending scalar, unique in
its file; a temporary one carries `tracking` = the open issue that removes it;
docs/internal/lint-policy.md §5). A matched hit is reported as INFO, not a
violation; an entry that excused no finding this run is a violation (stale).
Until #4941 the registry lived in the config file with a required
exit_condition; a config that still has an `exemptions` key is refused.

Exit codes:
    0  every service URL agrees with the canonical namespaces
    1  violations present (--ci)
    2  caller error (a fixed scan target is missing / YAML unparseable /
       the config file is missing, unparseable, or schema-invalid)

Usage:
    python3 scripts/tools/lint/check_cross_ns_url_consistency.py        # report
    python3 scripts/tools/lint/check_cross_ns_url_consistency.py --ci   # exit 1
    python3 scripts/tools/lint/check_cross_ns_url_consistency.py \
        --config path/to/alt.config.yaml   # override data file (testing)
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import sys
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

import yaml

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_yaml_strict import strict_safe_load, strict_safe_load_all  # noqa: E402  (#4111: duplicate keys refused)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
from _lint_exemptions import (  # noqa: E402  (#4941)
    ExemptionFileError, LintExemptions, stale_message,
)
# ADR-036 §12 (#3206): values files and manifests, read Helm's / kubectl's way.
import _lib_consumer_read  # noqa: E402

SKIP_DIR_PARTS = {".claude", ".git", "node_modules", ".venv", "venv"}

# --- Config DATA file (Option D: policy here, data external) ------------------
# Co-located with this script *on purpose*: scripts/tools/lint/ is OUTSIDE every
# scan glob (helm/*/values*.yaml, k8s/**/*.yaml) and both fixed targets, so the
# governed strings the config carries can never be flagged as the lint's own
# data (self-scan guard; proven by test).
DEFAULT_CONFIG_PATH = os.path.join(_THIS_DIR, "cross_ns_url_lint.config.yaml")

# Fixed (non-glob) scan targets — missing means the lint's subject moved
# (caller-error, like check_single_writer_invariant's _TARGETS contract).
_NGINX_CONF = "components/da-portal/nginx.conf"
_COMPOSE = "try-local/docker-compose.yaml"
_FIXED_TARGETS = [_NGINX_CONF, _COMPOSE]


class ConfigError(Exception):
    """Raised when the config DATA file is missing, unparseable, or fails
    schema validation. main() turns this into EXIT_CALLER_ERROR (2) — this is
    a security control, so a config problem FAILS CLOSED, never a silent 0."""


def load_config(path: str = DEFAULT_CONFIG_PATH):
    """Read + validate the external config YAML; return the three internal
    structures the rest of the module uses:

        (GOVERNED_SERVICES: dict[str, str],
         CHART_CONTEXT_NS:   dict[str, Optional[str]])

    FAILS CLOSED: any missing file / parse error / schema violation raises
    ConfigError (never returns partial data), which main() reports as
    EXIT_CALLER_ERROR. Exposed as a function so tests can point it at a temp
    fixture file."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(
            f"config data file not found: {path} — the lint FAILS CLOSED on a "
            f"missing config (it cannot know the canonical namespaces)."
        ) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read config data file {path}: {exc}") from exc

    try:
        data = strict_safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"config data file {path} is not valid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(
            f"config data file {path} must be a YAML mapping at top level, "
            f"got {type(data).__name__}."
        )

    if "exemptions" in data:
        raise ConfigError(
            f"config {path}: `exemptions` no longer lives here — excuse a hit "
            f"in lint-exemptions.toml (lint = \"cross-ns-url\"; #4941)."
        )
    unknown = sorted(set(data) - {"governed_services", "chart_context_ns"})
    if unknown:
        raise ConfigError(
            f"config {path}: unknown top-level key(s) {unknown}."
        )
    for key in ("governed_services", "chart_context_ns"):
        if key not in data:
            raise ConfigError(
                f"config data file {path} is missing required top-level key "
                f"`{key}`."
            )

    # governed_services: non-empty dict[str, str]
    gov = data["governed_services"]
    if not isinstance(gov, dict) or not gov:
        raise ConfigError(
            f"config {path}: `governed_services` must be a non-empty mapping."
        )
    for svc, ns in gov.items():
        if not isinstance(svc, str) or not svc:
            raise ConfigError(
                f"config {path}: `governed_services` has a non-string / empty "
                f"service key ({svc!r})."
            )
        if not isinstance(ns, str) or not ns:
            raise ConfigError(
                f"config {path}: `governed_services[{svc}]` must be a non-empty "
                f"string namespace, got {ns!r}."
            )
    governed_services: dict[str, str] = dict(gov)

    # chart_context_ns: dict[str, str | None]
    charts = data["chart_context_ns"]
    if not isinstance(charts, dict):
        raise ConfigError(
            f"config {path}: `chart_context_ns` must be a mapping."
        )
    for chart, ns in charts.items():
        if not isinstance(chart, str) or not chart:
            raise ConfigError(
                f"config {path}: `chart_context_ns` has a non-string / empty "
                f"chart key ({chart!r})."
            )
        if ns is not None and (not isinstance(ns, str) or not ns):
            raise ConfigError(
                f"config {path}: `chart_context_ns[{chart}]` must be a "
                f"non-empty string or null (tenant-scoped), got {ns!r}."
            )
    chart_context_ns: dict[str, Optional[str]] = dict(charts)

    return governed_services, chart_context_ns


def _build_matchers(governed_services: dict[str, str]):
    """Compile the R1/R2 regexes from the governed-service alternation. Kept a
    function so the module-level constants AND any test using an alternate
    config are built the same way — all matchers derive from GOVERNED_SERVICES,
    so they MUST be built after the config loads."""
    svc_alt = "|".join(sorted(governed_services))
    # R1: `<svc>.<ns>.svc` (also matches the `.svc.cluster.local` long form).
    # Lookbehind rejects `x-tenant-api.…` / `foo.tenant-api.…` (different host);
    # lookahead rejects `….svcx`. `/` is allowed before (URL `://<svc>.…`).
    fqdn_re = re.compile(
        rf"(?<![\w.-])(?P<svc>{svc_alt})\."
        rf"(?P<ns>[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)\.svc(?![\w-])"
    )
    # R2a: scheme + bare host. Lookahead rejects FQDNs (`http://tenant-api.…`)
    # and longer names (`http://tenant-api-canary`).
    bare_scheme_re = re.compile(rf"https?://(?P<svc>{svc_alt})(?![\w.-])")
    # R2b: `<svc>:<port>` host:port shape. Lookbehind additionally rejects `/`
    # so `http://tenant-api:8080` isn't double-counted (R2a owns it) and an
    # image ref `registry/tenant-api:1234` isn't a host. Lookahead keeps YAML
    # keys (`tenant-api:` + space/EOL) and label-ish values out: a port must
    # follow the colon immediately.
    bare_hostport_re = re.compile(rf"(?<![\w.\-/])(?P<svc>{svc_alt}):\d+(?!\w)")
    return svc_alt, fqdn_re, bare_scheme_re, bare_hostport_re


# --- Import-time load from the default config --------------------------------
# The module-level constants + regexes below are DERIVED from the config, so
# they are built AFTER load_config() succeeds — every downstream function and
# every existing test references these names, so they must exist at import.
# The load is GUARDED: a config problem is stashed as _CONFIG_LOAD_ERROR (a
# ConfigError) rather than crashing import with a raw traceback, and main()
# reports it as EXIT_CALLER_ERROR. GOVERNED_SERVICES etc. fall back to empty so
# the names exist; the guard in main() ensures we never run a scan on empty
# data and silently pass.
GOVERNED_SERVICES: dict[str, str] = {}
CHART_CONTEXT_NS: dict[str, Optional[str]] = {}
_CONFIG_LOAD_ERROR: Optional[ConfigError] = None
try:
    GOVERNED_SERVICES, CHART_CONTEXT_NS = load_config()
except ConfigError as _exc:  # pragma: no cover - exercised via reload in tests
    _CONFIG_LOAD_ERROR = _exc

_SVC_ALT, _FQDN_RE, _BARE_SCHEME_RE, _BARE_HOSTPORT_RE = _build_matchers(
    GOVERNED_SERVICES
)

# A finding: (rel_path, line_or_None, keypath_or_None, matched_fragment,
#             containing_scalar, message)
Finding = Tuple[str, Optional[int], Optional[str], str, str, str]


def _expected(svc: str) -> str:
    return f"{svc}.{GOVERNED_SERVICES[svc]}.svc.cluster.local"


def scan_scalar(value: str, context_ns: Optional[str],
                apply_bare: bool = True) -> List[Tuple[str, str]]:
    """Pure core: (matched_fragment, message) per R1/R2 hit in one string.

    `context_ns` is the namespace the surrounding manifest deploys into
    (None = unknown → R2 fires conservatively). `apply_bare=False` runs R1
    only (the docker-compose mode — bare names are fine on one network)."""
    out: List[Tuple[str, str]] = []
    for m in _FQDN_RE.finditer(value):
        svc, ns = m.group("svc"), m.group("ns")
        if ns != GOVERNED_SERVICES[svc]:
            out.append((m.group(0),
                        f"FQDN pins `{svc}` to WRONG namespace `{ns}` "
                        f"(expected {_expected(svc)})"))
    if not apply_bare:
        return out
    for rx in (_BARE_SCHEME_RE, _BARE_HOSTPORT_RE):
        for m in rx.finditer(value):
            svc = m.group("svc")
            if context_ns == GOVERNED_SERVICES[svc]:
                continue  # same-ns bare DNS is legitimate
            ctx = context_ns if context_ns is not None else "unknown"
            out.append((m.group(0),
                        f"bare host `{svc}` outside its canonical namespace "
                        f"(context ns={ctx}; a bare service name only "
                        f"resolves same-ns) (expected {_expected(svc)})"))
    return out


def iter_string_scalars(node, keypath: str = "") -> Iterator[Tuple[str, str]]:
    """Yield (keypath, value) for every string scalar in a parsed YAML doc.

    Walks VALUES only — mapping keys (`tenant-api:` as a YAML key) are names,
    not hosts, and must not be scanned (word-boundary care, module docstring)."""
    if isinstance(node, dict):
        for k, v in node.items():
            kp = f"{keypath}.{k}" if keypath else str(k)
            yield from iter_string_scalars(v, kp)
    elif isinstance(node, (list, tuple)):
        for i, v in enumerate(node):
            yield from iter_string_scalars(v, f"{keypath}[{i}]")
    elif isinstance(node, str):
        yield (keypath, node)


def _find_line(text: str, fragment: str) -> Optional[int]:
    """Best-effort 1-based line of a matched fragment in the raw file text."""
    for i, line in enumerate(text.splitlines(), 1):
        if fragment in line:
            return i
    return None


def _scan_docs(text: str, docs: list, rel: str, context_for_doc,
               apply_bare: bool) -> List[Finding]:
    """Scan every document's string scalars. `context_for_doc(doc)` supplies
    the R2 namespace context per document (fixed for values files, per-doc
    metadata.namespace for raw k8s manifests); *text* is the file, for the
    line a fragment sits on."""
    findings: List[Finding] = []
    for doc in docs:
        if doc is None:
            continue
        ctx = context_for_doc(doc)
        for keypath, scalar in iter_string_scalars(doc):
            for frag, msg in scan_scalar(scalar, ctx, apply_bare):
                findings.append(
                    (rel, _find_line(text, frag), keypath, frag, scalar, msg))
    return findings


def _values_docs(path: Path, docs: Optional[list]) -> list:
    """*docs* when the caller already read *path*, else Helm's reading of the
    values file (``da-crdecode --any-shape``, ADR-036 §12: a values file is
    no Kubernetes manifest, #3426). Raises ConsumerReadError."""
    if docs is not None:
        return docs
    return _lib_consumer_read.any_yaml_documents(str(path))


def _manifest_docs(path: Path, docs: Optional[list]) -> list:
    """*docs* when the caller already read *path*, else kubectl's reading of
    the manifest (da-crdecode, ADR-036 §12): every document a Kubernetes
    object (#3426). Raises ConsumerReadError."""
    if docs is not None:
        return docs
    return _lib_consumer_read.kubernetes_documents(str(path))


def scan_helm_values(path: Path, rel: str, chart: str,
                     docs: Optional[list] = None) -> List[Finding]:
    ctx = CHART_CONTEXT_NS.get(chart)  # unmapped chart -> None (conservative)
    return _scan_docs(path.read_text(encoding="utf-8"), _values_docs(path, docs),
                      rel, lambda _doc: ctx, apply_bare=True)


def scan_k8s_manifest(path: Path, rel: str, docs: Optional[list] = None) -> List[Finding]:
    def ctx(doc):   # a Kubernetes object: the manifest reading's guarantee
        # (#3426), whose `metadata` is a mapping or null and whose
        # `namespace` is a string or null (#3490)
        meta = doc.get("metadata")
        return meta.get("namespace") if isinstance(meta, dict) else None
    return _scan_docs(path.read_text(encoding="utf-8"), _manifest_docs(path, docs),
                      rel, ctx, apply_bare=True)


def scan_compose(path: Path, rel: str) -> List[Finding]:
    # R1 only: inside compose's single network every bare service name
    # resolves, so R2 has nothing to say there (module docstring, target 4).
    # ⚠️ Still PyYAML: docker compose (compose-go) has no reading da-tools
    # ships; registered in the reader baseline's ALLOWED with that reason.
    text = path.read_text(encoding="utf-8")
    return _scan_docs(text, list(strict_safe_load_all(text)), rel, lambda _doc: None,
                      apply_bare=False)


def scan_nginx_conf(path: Path, rel: str,
                    context_ns: str = "monitoring") -> List[Finding]:
    """Plain-text line scan (nginx.conf is not YAML); comment lines skipped
    so prose like `# … to tenant-api …` can't false-positive."""
    findings: List[Finding] = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for frag, msg in scan_scalar(line, context_ns, apply_bare=True):
            findings.append((rel, i, None, frag, line, msg))
    return findings


_VALUES_GLOBS = ("helm/*/values*.yaml", "helm/*/values*.yml")
_MANIFEST_GLOBS = ("k8s/**/*.yaml", "k8s/**/*.yml")


def in_exemption_scope(rel: str) -> bool:
    """Whether this lint scans *rel* (lint-exemptions.toml's scope question):
    the same globs and fixed targets check_repo reads."""
    if any(part in SKIP_DIR_PARTS for part in Path(rel).parts):
        return False
    if rel in _FIXED_TARGETS:
        return True
    parts = Path(rel).parts
    if len(parts) == 3 and parts[0] == "helm":
        return any(fnmatch.fnmatchcase(parts[2], g.rsplit("/", 1)[1])
                   for g in _VALUES_GLOBS)
    return parts[:1] == ("k8s",) and rel.endswith((".yaml", ".yml"))


def check_repo(repo: Path, exemptions: Optional[LintExemptions] = None,
               scanned: Optional[List[str]] = None) -> Tuple[List[str], List[str], int]:
    """Run all scans. Returns (violation_lines, exempt_info_lines, n_files).
    A finding *exemptions* covers (lint-exemptions.toml) is an INFO line; the
    repo-relative paths read are appended to *scanned* (for the stale check).
    Raises ConsumerReadError when a values file or manifest cannot be read
    the way Helm / kubectl read it, yaml.YAMLError on an unparseable compose
    file (both caller-error in main)."""
    findings: List[Finding] = []

    def _targets(patterns, files_only: bool) -> List[Tuple[Path, str]]:
        out = []
        for pattern in patterns:
            for p in sorted(repo.glob(pattern)):
                if files_only and not p.is_file():
                    continue
                rel = p.relative_to(repo).as_posix()
                if any(part in SKIP_DIR_PARTS for part in Path(rel).parts):
                    continue
                out.append((p, rel))
        return out

    # 1. helm/*/values*.yaml (+ .yml for hook-scope parity, cf. L3)
    values = _targets(_VALUES_GLOBS, files_only=False)
    # 2. k8s/**/*.yaml — raw manifests, per-doc metadata.namespace context
    manifests = _targets(_MANIFEST_GLOBS, files_only=True)
    # ADR-036 §12 (#3206): read as Helm / kubectl read them (da-crdecode), all
    # files of a kind in one batch so the per-file runs overlap; a values
    # file with no object shape, a manifest as kubectl applies it (#3426).
    read = {**_lib_consumer_read.any_yaml_documents_of(p for p, _ in values),
            **_lib_consumer_read.kubernetes_documents_of(p for p, _ in manifests)}
    n_files = len(values) + len(manifests)
    for p, rel in values:
        findings.extend(scan_helm_values(p, rel, chart=p.parent.name, docs=read[str(p)]))
    for p, rel in manifests:
        findings.extend(scan_k8s_manifest(p, rel, docs=read[str(p)]))

    # 3 + 4. fixed targets (existence pre-checked in main)
    read_rels = [rel for _, rel in values] + [rel for _, rel in manifests]
    nginx = repo / _NGINX_CONF
    if nginx.exists():
        n_files += 1
        read_rels.append(_NGINX_CONF)
        findings.extend(scan_nginx_conf(nginx, _NGINX_CONF))
    compose = repo / _COMPOSE
    if compose.exists():
        n_files += 1
        read_rels.append(_COMPOSE)
        findings.extend(scan_compose(compose, _COMPOSE))
    if scanned is not None:
        scanned.extend(read_rels)

    violations: List[str] = []
    infos: List[str] = []
    for rel, line, keypath, frag, scalar, msg in findings:
        loc = f"{rel}:{line}" if line is not None else f"{rel} ({keypath})"
        what = f"{keypath}: {msg}" if keypath else msg
        ex = exemptions.exempt(rel, scalar) if exemptions is not None else None
        if ex:
            track = f" (tracking #{ex.tracking})" if ex.tracking else ""
            infos.append(f"{loc} — exempt `{frag}` — {ex.reason}{track}")
        else:
            violations.append(f"{loc} — {what}")
    return violations, infos, n_files


def _apply_config(path: str) -> None:
    """Load *path* and rebind the module-level constants + regexes so the pure
    functions (scan_scalar / _expected) pick up this data.
    Raises ConfigError (fail-closed) on any problem."""
    global GOVERNED_SERVICES, CHART_CONTEXT_NS
    global _SVC_ALT, _FQDN_RE, _BARE_SCHEME_RE, _BARE_HOSTPORT_RE
    GOVERNED_SERVICES, CHART_CONTEXT_NS = load_config(path)
    _SVC_ALT, _FQDN_RE, _BARE_SCHEME_RE, _BARE_HOSTPORT_RE = _build_matchers(
        GOVERNED_SERVICES
    )


def main() -> int:
    parser = ToolArgumentParser(
        description=__doc__.strip().splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ci", action="store_true",
                        help="exit 1 on violation")
    parser.add_argument(
        "--config", default=None,
        help="path to the config DATA file (default: co-located "
             "cross_ns_url_lint.config.yaml); handy for testing fail-closed "
             "behaviour")
    args = parser.parse_args()

    # Fail closed on config: a --config override reloads deliberately; with no
    # override, surface any import-time load error (missing/malformed default
    # config) as caller-error rather than scanning on empty data → silent pass.
    try:
        if args.config is not None:
            _apply_config(args.config)
        elif _CONFIG_LOAD_ERROR is not None:
            raise _CONFIG_LOAD_ERROR
    except ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    repo = require_project_root(_THIS_DIR)  # #2852: never an outer project

    missing = [t for t in _FIXED_TARGETS if not (repo / t).exists()]
    if missing:
        print(f"ERROR: fixed scan target(s) not found: {missing} "
              f"(the lint's subject moved — update _FIXED_TARGETS)",
              file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        exemptions = LintExemptions("cross-ns-url", scope="full", root=repo)
    except ExemptionFileError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    scanned: List[str] = []
    try:
        violations, infos, n_files = check_repo(repo, exemptions, scanned)
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: cannot read a values file or manifest the way Helm / kubectl "
              f"do: {exc}", file=sys.stderr)
        for line in exc.stderr_lines:
            print(f"  {line}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except yaml.YAMLError as exc:
        print(f"ERROR: YAML parse failure: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    stale = exemptions.unmatched(scanned)
    for line in violations:
        print(f"  [VIOLATION] {line}")
    for line in infos:
        print(f"  [INFO] {line}")
    if stale:
        print(stale_message(stale))

    if not violations and not stale:
        print(
            f"OK cross-namespace service-URL consistency (#1004) — "
            f"0 violations / {len(infos)} exempt-INFO across {n_files} "
            f"file(s).\n"
            f"   服務 URL namespace 一致：tenant-api → 專屬 `tenant-api` ns"
            f"（受管清單見 cross_ns_url_lint.config.yaml）；FQDN 與 bare-name 皆符合 "
            f"canonical（豁免登記於 lint-exemptions.toml）。"
        )
        return EXIT_OK

    print(
        f"\nFAIL cross-namespace service-URL consistency (#1004) — "
        f"{len(violations)} violation(s) / {len(stale)} stale exemption(s) / "
        f"{len(infos)} exempt-INFO.\n"
        f"   修法：tenant-api 一律 `tenant-api.tenant-api.svc.cluster.local`"
        f"（其餘受管服務見 cross_ns_url_lint.config.yaml）；\n"
        f"   跨 namespace 呼叫禁用 bare service name"
        f"（`http://tenant-api:8080` 只在 canonical ns 內可解析）。\n"
        f"   合法例外寫進 lint-exemptions.toml（lint = \"cross-ns-url\"，"
        f"暫時性的填 tracking；docs/internal/lint-policy.md §5）；"
        f"沒用到的條目請刪掉。"
    )
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
