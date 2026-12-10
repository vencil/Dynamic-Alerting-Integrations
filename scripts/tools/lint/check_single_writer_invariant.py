#!/usr/bin/env python3
"""Single-writer invariant lint for the tenant-api write plane (ADR-023).

Codifies the first of ADR-023's three defences as a commit/CI-time STATIC
guard (ADR-023 §設定守衛). The other half is the Helm `fail` guard inside the chart template, which
only fires when helm actually renders; this lint catches the same breach
earlier, at commit time, so a drift is a red CI rather than a latent production
foot-gun. The Helm chart (`helm/tenant-api`) is tenant-api's only deployment
source: the raw tenant-api manifests under `k8s/` were removed in #1594.

WHY: tenant-api's write path (`internal/gitops/Writer`) serializes ALL writes
on one in-process `sync.Mutex`, and PR-mode dedup ("one open PR per tenant")
lives in an in-memory tracker (`internal/platform/tracker.go`). Neither
coordinates across pods. So a SECOND replica is not horizontal scaling — it is
two writers racing on one git working tree (emptyDir: dual-writer push race;
RWO PVC: tree corruption / Multi-Attach stall) plus duplicate PRs for one
tenant. The only thing standing between the platform and that breach is that
nobody raises `replicaCount` and nobody drops `strategy: Recreate`. This lint
turns "nobody does that" into "CI won't let you".

WHAT THIS CHECKS (the two halves of the runtime invariant):
  1. `replicaCount` == 1 in the chart's values.yaml.
  2. `strategy.type: Recreate` is present — replicaCount=1 ALONE is not enough:
     the default RollingUpdate surges a second Ready pod during a rollout, a
     phantom-writer window where two pods each hold their own write lock
     (ADR-023 §滾動更新期間的交疊). The Helm template must pin it.
  3. The Helm template still carries the config-guard `fail` check (so removing the
     guard, not just bumping the value, is also caught).
  4. No autoscaler manifest (native HPA or KEDA ScaledObject/ScaledJob) is
     shipped under the chart's templates — it would drive replicas>1 and
     bypass the replicaCount guard.

WHAT THIS DOES **NOT** CHECK (deliberately):
  - Runtime scaling vectors. `kubectl scale --replicas=2`, a hand-patched live
    Deployment, an HPA that a KEDA controller generates at runtime from a
    ScaledObject, a GitOps controller reconciling such a patch, or a Kustomize
    overlay applied by Argo/Flux — all mutate replicas at RUNTIME, outside any
    static/render-time guard. Their only defense is the deferred K8s Lease
    (ADR-023 §Lease). This lint + the Helm `fail` guard close the
    *config-authoring* vector, not the runtime one.
  - Generic Deployments. This is a NAMED invariant about ONE component
    (tenant-api, the sole stateful write plane). Other services scale freely;
    flagging their replica counts would be noise. The target set is an explicit
    allow-list (`_TARGETS`), not a glob.
  - `writeMode`. ADR-023's original config-guard spec gated the guard on
    `writeMode != read-only`, but the binary has NO read-only mode
    (`--write-mode` ∈ {direct, pr-github, pr-gitlab}) and values.yaml has no
    such field — writes are ALWAYS on, so the guard is unconditional on
    replicaCount. (This lint codifies the corrected invariant; ADR-023
    §設定守衛 records the same.)

Exit codes:
    0  The tenant-api chart honors the single-writer invariant
    1  A source violates it (--ci)
    2  Error (a target file is missing / unparseable / no targets)

Usage:
    python scripts/tools/lint/check_single_writer_invariant.py        # report
    python scripts/tools/lint/check_single_writer_invariant.py --ci   # exit 1
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import List

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
import _lib_consumer_read  # noqa: E402  (ADR-036 §12: Helm values read Helm's way)
try:
    from _lib_compat import try_utf8_stdout  # noqa: E402
except Exception:  # pragma: no cover
    def try_utf8_stdout() -> None:  # type: ignore
        pass

# Explicit allow-list: the tenant-api chart files that MUST honor the
# single-writer invariant. NOT a glob — this is a named, single-component
# invariant (see module docstring).
_HELM_VALUES = "helm/tenant-api/values.yaml"
_HELM_TEMPLATE = "helm/tenant-api/templates/deployment.yaml"
_TARGETS = [_HELM_VALUES, _HELM_TEMPLATE]

# `strategy:` block (optionally with a comment line) whose `type:` is Recreate.
# DESIGN INTENT — Recreate MUST be hardcoded as a literal. A parameterized
# `type: {{ .Values.strategyType | default "Recreate" }}` passes Helm and even
# defaults to Recreate, yet deliberately FAILS this literal-match check: we
# forbid making the single-writer-critical strategy overridable via values
# (an operator could then flip it to RollingUpdate and reopen the phantom-writer
# window). The "rigid" regex is the enforcement, not a limitation.
_RECREATE_RE = re.compile(
    r"strategy:\s*\n(?:\s*#[^\n]*\n)*\s*type:\s*Recreate\b"
)
# The layer-1 fail guard: a `gt ... replicaCount ... 1` test that calls `fail`.
# Tolerant of arg order / formatting — just proves a fail-guard keyed on
# replicaCount is present in the template.
_GUARD_RE = re.compile(
    r"\.Values\.replicaCount.*?\bfail\b|\bfail\b.*?\.Values\.replicaCount",
    re.DOTALL,
)
# An autoscaler targeting tenant-api would drive replicas > 1 and BYPASS the
# replicaCount guard (the guard fires on helm render; an autoscaler mutates
# replicas at runtime). The autoscaler MANIFEST is a commit-time artifact, so it
# IS lintable here — both native HPA and KEDA (ScaledObject/ScaledJob, which a
# KEDA controller expands into an HPA). Covered = the committed autoscaler spec.
# OUT OF SCOPE (→ Layer 3 K8s Lease only): runtime mutations no static check can
# see — `kubectl scale`, an HPA a controller generates at runtime, a GitOps
# controller reconciling a hand-patched `replicas`, or a Kustomize overlay
# applied by Argo/Flux.
_AUTOSCALER_SCAN_DIRS = ["helm/tenant-api/templates"]
_AUTOSCALER_RE = re.compile(
    r"kind:\s*(HorizontalPodAutoscaler|ScaledObject|ScaledJob)\b"
)


def check_helm_values(values: dict) -> List[str]:
    """Pure core: violations for parsed helm values (replicaCount==1)."""
    if not isinstance(values, dict):
        return ["values root is not a mapping"]
    rc = values.get("replicaCount")
    if rc != 1:
        return [
            f"replicaCount={rc!r} (MUST be 1 — single-writer; horizontal write "
            f"scaling needs a K8s Lease, ADR-023 §Lease, not a bump)"
        ]
    return []


def template_has_recreate(text: str) -> bool:
    """The Helm Deployment template pins strategy.type: Recreate."""
    return bool(_RECREATE_RE.search(text))


def template_has_guard(text: str) -> bool:
    """The Helm template still carries the layer-1 replicaCount fail guard."""
    return bool(_GUARD_RE.search(text))


def has_autoscaler(text: str) -> bool:
    """A manifest/template declares an autoscaler (HPA or KEDA ScaledObject/Job)."""
    return bool(_AUTOSCALER_RE.search(text))


def find_autoscaler(repo: Path) -> List[str]:
    """Violations for any autoscaler manifest shipped under the tenant-api chart
    templates. An autoscaler would drive replicas>1, bypassing the replicaCount
    guard. Covers committed HPA + KEDA specs; runtime-generated scaling is out of
    scope (→ Layer 3 Lease)."""
    out: List[str] = []
    for d in _AUTOSCALER_SCAN_DIRS:
        base = repo / d
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if f.suffix not in (".yaml", ".yml", ".tpl") or not f.is_file():
                continue
            if has_autoscaler(f.read_text(encoding="utf-8")):
                out.append(
                    f"{f.relative_to(repo).as_posix()}: autoscaler "
                    f"(HPA/ScaledObject) present — tenant-api is single-writer; "
                    f"it would drive replicas>1 and bypass the guard (ADR-023)"
                )
    return out


def check_targets(repo: Path) -> List[str]:
    """Run all checks against the live target files. Returns violation lines
    (each prefixed with the relative path). Raises FileNotFoundError if a
    target is missing (caller-error: the invariant's subject moved)."""
    findings: List[str] = []

    # 1. Helm values — replicaCount == 1
    # ADR-036 §12 (#3206): values.yaml as Helm reads it (da-crdecode
    # --any-shape: a values file is no Kubernetes manifest, #3426).
    vpath = repo / _HELM_VALUES
    docs = _lib_consumer_read.any_yaml_documents(str(vpath))
    values = docs[0] if docs else {}
    for v in check_helm_values(values):
        findings.append(f"{_HELM_VALUES}: {v}")

    # 2. Helm template — strategy Recreate + layer-1 guard present
    tpath = repo / _HELM_TEMPLATE
    ttext = tpath.read_text(encoding="utf-8")
    if not template_has_recreate(ttext):
        findings.append(f"{_HELM_TEMPLATE}: missing `strategy:\\n  type: Recreate`")
    if not template_has_guard(ttext):
        findings.append(
            f"{_HELM_TEMPLATE}: missing the layer-1 `fail` guard on replicaCount>1 "
            f"(a removed guard lets a bad value render silently)"
        )

    # 3. No autoscaler (HPA / KEDA ScaledObject) may target tenant-api
    findings.extend(find_autoscaler(repo))

    return findings


def main() -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Single-writer invariant lint for tenant-api (ADR-023)")
    parser.add_argument("--ci", action="store_true", help="exit 1 on violation")
    args = parser.parse_args()

    repo = require_project_root(_THIS_DIR)  # #2852: never an outer project

    missing = [t for t in _TARGETS if not (repo / t).exists()]
    if missing:
        print(f"ERROR: tenant-api Deployment source(s) not found: {missing} "
              f"(the single-writer invariant's subject moved — update _TARGETS)",
              file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        findings = check_targets(repo)
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: cannot read {_HELM_VALUES} the way Helm does: {exc}", file=sys.stderr)
        for line in exc.stderr_lines:
            print(f"  {line}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if findings:
        print("❌ tenant-api single-writer invariant (ADR-023) violated:",
              file=sys.stderr)
        for f in findings:
            print(f"  ❌ {f}", file=sys.stderr)
        print("\nThe write plane is a single writer with no cross-pod "
              "coordination. Keep replicaCount=1 in values.yaml and strategy: "
              "Recreate in the Deployment template. To scale writes, implement "
              "a K8s Lease "
              "(ADR-023 §Lease).", file=sys.stderr)
        return EXIT_VIOLATION if args.ci else EXIT_OK
    print(f"✅ tenant-api single-writer invariant holds across {len(_TARGETS)} "
          f"chart file(s) (replicaCount=1 + strategy: Recreate + guard).")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
