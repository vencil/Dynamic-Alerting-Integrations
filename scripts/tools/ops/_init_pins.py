"""Image and chart pins that `da-tools init` writes into a customer's repo.

Every ref here lands in a file the CUSTOMER runs. Renovate reads the
`# renovate:` anchors in this file (renovate.json), the image-ref gate
(scripts/ops/check_image_refs_resolve.py) loads it to resolve every delivered
ref, and `bump_docs.py --exporter` rewrites THRESHOLD_EXPORTER_CHART_VERSION.
So this module imports nothing but `_lib_compat`: it is executed standalone.
"""
from __future__ import annotations

import sys
from typing import Optional

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_compat import read_shipped_da_tools_version  # noqa: E402


# ============================================================
# Customer-delivered container image pins (#1337 ②④)
# ============================================================
# Every ref below is emitted into a file the CUSTOMER runs: the GitLab CI
# apply stage carries `environment: name: production` plus cluster-write
# credentials.
#
# ⛔ The two third-party apply images are pinned as `tag@sha256:<digest>`,
# where the digest is the MULTI-ARCH INDEX digest (what `docker buildx
# imagetools inspect <tag>` prints as `Digest:`), never one platform's
# manifest: a runner on arm64 must resolve the same pin as one on amd64.
# Decided in #4653 (2026-12-10). They used to be tag-only, on the reasoning
# that an upstream rebuild of the SAME tag would carry fixes to existing
# customers with no release from us. Measured against Docker Hub's push times
# that never happens for these two: every alpine/helm (~40) and
# alpine/kubectl (20) version tag was last pushed when that version was
# released, and fixes arrive as a NEW tag (helm 4.3.2 kept its CVEs for weeks;
# 4.3.3 fixed them). So tag-only bought no fixes, only the risk that a tag is
# re-pointed under a job that holds cluster-write credentials. With the
# digest the pull ignores the tag: a re-pointed tag changes nothing for the
# job, and only a deleted digest fails it. Our side of the cost — moving tag and digest together — is
# Renovate's: each pair below carries a `# renovate:` anchor that
# renovate.json reads (depName `delivered/<image>`, its own PR, apart from the
# charts' third-party group), and test_renovate_config.py proves every pair is
# matched.
# ⚠️ The customer's side of the cost: a registry mirror filled with
# `docker pull/tag/push` gets a DIFFERENT index digest, so the pinned ref
# does not resolve there. Copy by digest with `skopeo copy --all
# --preserve-digests <image>@<digest>` (keeps the index), or
# override the variable with the tag alone.
# docs/scenarios/gitops-ci-integration.md says so to the customer.
# Contrast DA_TOOLS_IMAGE: ours, tag-only, moved by the release flow.
#
# ⛔ On a hand bump, read the index digest and confirm the pinned ref
# resolves anonymously BEFORE committing:
#     docker buildx imagetools inspect <image>:<tag>
#     docker manifest inspect <image>:<tag>@<digest>
# A ref that does not resolve is a broken pipeline in someone else's repo.

# Chosen for what it CONTAINS, not only for how it can be pinned. The apply
# stage is a GitLab `script:` block, which the runner executes through a shell
# inside this image, so it needs a shell and `kubectl` — and nothing else:
# the overlay is built with `kubectl kustomize` (kubectl embeds kustomize;
# which kustomize each kubectl version embeds is recorded, measured, in
# _KUBECTL_KUSTOMIZE in tests/ops/test_generated_kustomize_build.py, which
# goes red on a version it has no row for), not with a standalone
# `kustomize` binary.
# `alpine/kubectl` is that and only that (busybox + kubectl). It replaced
# `alpine/k8s`, same publisher, whose fixable HIGH/CRITICAL findings (32 on
# 1.34.12) sat almost entirely in the side tools it bundles — Python, krew,
# eksctl, kubeconform — none of which this job runs. Measured with trivy
# (`--severity CRITICAL,HIGH --ignore-unfixed`, linux/amd64) at the swap:
# alpine/k8s:1.34.12 32, alpine/kubectl:1.36.4 9, alpine/kubectl:1.37.1 0.
# Re-measured 2026-11-01 (#1401, same flags, trivy 0.74.0): 1.37.1 had grown
# to 8 and 1.37.2 carries 2; alpine/helm 3.22.0 13 -> 3.22.1 5 (counted
# per package row, so a CVE in two packages counts twice).
# Re-measured 2026-12-06 (#1401, same flags, trivy 0.74.0): 1.37.2 had grown
# to 10, 1.37.3 carries 3 — all in the upstream kubectl binary's golang.org/x
# modules, which no image bump on our side clears. alpine/helm 3.22.1 carries
# 26 and is still the newest Helm 3 tag; the Helm 4 move is recorded at
# HELM_VERSION (alpine/helm 4.3.2: 7, same date and flags).
# Re-measured 2026-12-10 (same flags, trivy 0.74.0): alpine/helm 4.3.2 7 ->
# 4.3.3 0, which is why HELM_VERSION moved to 4.3.3.
# Re-measured 2026-12-12 (same flags, trivy 0.74.0, linux/amd64 and
# linux/arm64): alpine/kubectl 1.37.3 3 -> 1.37.4 0 on both platforms, which
# is why this default moved to 1.37.4.
# ⛔ Two images were rejected on measurement, not on preference:
#   * `bitnami/kubectl` is no longer pinnable at all — Broadcom moved the
#     versioned catalog behind a subscription and deleted the free version tags
#     on 2025-09-29, leaving only `latest` (their docs call it dev-only).
#   * `registry.k8s.io/kubectl` is the Kubernetes project's own image and has
#     no `latest` tag, which is attractive — but it is distroless-static: NO
#     shell at all, so a GitLab `script:` block cannot run in it under any
#     entrypoint override. Pinnability is worthless if the job cannot start.
# Same publisher as GITLAB_HELM_IMAGE below — one trust decision, not two.
# ⚠️ Version skew: kubectl is supported within ±1 minor of the API server, so
# this default covers clusters 1.36–1.38. `alpine/kubectl`'s 1.34 line stopped
# at 1.34.2, so staying on an older minor would mean an unpatched image. A
# customer whose control plane sits further back overrides DA_KUBECTL_IMAGE
# (e.g. alpine/kubectl:1.36.4 covers 1.35–1.37).
# ⛔ The anchor binds the NEXT TWO lines, in this order (renovate.json).
# renovate: datasource=docker depName=delivered/alpine/kubectl packageName=alpine/kubectl
GITLAB_KUBECTL_VERSION = '1.37.4'
GITLAB_KUBECTL_DIGEST = 'sha256:136244cac5bf940974aaf48ff41e9a97337d1c48414609a0bdabad914f483fba'
GITLAB_KUBECTL_IMAGE = f'alpine/kubectl:{GITLAB_KUBECTL_VERSION}@{GITLAB_KUBECTL_DIGEST}'

# ⛔ The MAJOR is a decision, pinned by `test_helm_image_stays_on_its_major_line`,
# because a comment alone did not stop this: `alpine/helm:latest` once walked
# existing customer pipelines from Helm 3 to 4 with no change on their side, and
# a major ships "backward incompatible changes including to the flags and output
# of the Helm CLI". A future "just bump it" across a major would do the same
# thing deliberately; the test is what makes that a decision instead of an
# accident. The image's own README also says not to use `latest` in production.
# Helm 3 -> 4 was taken on 2026-12-06 (#1401), ahead of Helm 3's security-fix
# end (2027-02-10, helm.sh/blog/helm-v3-end-of-life), against the generated
# `helm upgrade --install … --version … -f … -n … --wait --timeout 5m`:
#   * Helm 4.3.2 accepts every one of those flags (run as emitted, it stops at
#     the cluster connection, while an unknown flag is refused at parse time).
#   * The published threshold-exporter chart, rendered from a generated
#     project's values, is the same manifest under 3.22.1 and 4.3.2 (the only
#     difference is three blank lines).
#   * Bare `--wait` now means the `watcher` strategy (kstatus readiness), not
#     Helm 3's built-in checks; it still waits for the release's resources up
#     to `--timeout`.
#   * `--server-side` defaults to `auto`: per helm.sh/docs/overview, a release
#     Helm 3 installed keeps client-side apply on upgrade, and a fresh install
#     uses server-side apply.
#   * 4.3.2 -> 4.3.3 (2026-12-10): 4.3.3 also accepts every emitted flag (same
#     stop at the cluster connection; an unknown flag is still refused at parse
#     time), and the chart 2.9.0 render is byte-identical between the two.
#   * Per helm.sh/blog/helm-v3-end-of-life, "Helm 4 can manage existing Helm 3
#     releases without any migration steps" (upstream's word, not measured here).
# ⓘ Measured: ships a shell, but `ENTRYPOINT ["helm"]` — see the
# `entrypoint: [""]` override in the emitted job, without which the job dies
# before its first script line.
#: The ONE Helm version a generated project deploys with, on BOTH CI platforms.
#: GitLab runs it as the `alpine/helm` image below; GitHub installs it with
#: `azure/setup-helm` in the apply job (#1269 follow-up). Before that step
#: existed the GitHub workflow used whatever helm the runner image carried, and
#: `ubuntu-latest` moving from 24.04 (Helm 3.22.1) to 26.04 (Helm 4.3.1) between
#: 2026-10-19 and 2026-11-19 (actions/runner-images#14748) walked every GitHub
#: customer across a major boundary while this pin still held Helm 3.
#: ⛔ The anchor binds the NEXT TWO lines, in this order (renovate.json).
#: The version stays its own constant: `azure/setup-helm` takes a version,
#: not an image ref.
# renovate: datasource=docker depName=delivered/alpine/helm packageName=alpine/helm
HELM_VERSION = '4.3.3'
HELM_DIGEST = 'sha256:7a67b35df96f2ebc295072d4748a82853224c8ea70eed5aaddc107482d0589ba'
GITLAB_HELM_IMAGE = f'alpine/helm:{HELM_VERSION}@{HELM_DIGEST}'
#: The GitHub Actions a generated workflow runs: the ONE place each version is
#: written (#5209). The portal wizard shows what this renders, through the
#: generated cicd-workflow.json (`make cicd-workflow-json`). GitHub's and
#: Azure's own actions take a major tag; a third-party action takes a commit SHA
#: with its version, because a tag can be re-pointed. Renovate moves these lines,
#: the generated copy, the `uses:` lines in docs/ and this repository's own
#: workflows in one PR (renovate.json); what they are held to is the ACTION PIN
#: POLICY below.
CHECKOUT_ACTION = 'actions/checkout@v6'
SETUP_HELM_ACTION = 'azure/setup-helm@v5'
STICKY_COMMENT_ACTION = 'marocchino/sticky-pull-request-comment@773744901bac0e8cbb5a0dc842800d45e9b2b405 # v2.9.4'

# ⛔ There is deliberately no ARGOCD_CLI_IMAGE any more. `--deploy argocd` was
# retired (#1351): it scaffolded no ArgoCD Application while its apply stage
# synced one, so the delivered pipeline could not work as generated, and the
# only way to make it work was for us to decide the customer's ArgoCD
# conventions (project, target namespace, syncPolicy, targetRevision) — which
# is not ours to decide. Argo CD remains a supported ENVIRONMENT: point your own
# Application at the tree `--deploy kustomize` writes (see
# docs/scenarios/gitops-ci-integration.md §3.3).
#
# ⚠️ Retiring the pin is part of the point, not a side effect. quay's argocd
# tags are release artifacts rather than re-pushed tags, so an upstream fix
# never reached an existing customer without them re-running this tool — we
# carried that maintenance for a stage that could not run.

# ⛔ ACTION PIN POLICY (issue 1417, owner call: follow the platform). The
# GitHub Actions the delivered workflow uses (CHECKOUT_ACTION and the two after
# it, above) are pinned to the SAME major this repository runs on itself, a
# SHA-pinned one to the very commit, and the tripwire for that is derived rather
# than transcribed: `test_the_delivered_action_pins_track_the_platforms_own`
# reads the refs out of `.github/workflows/**` and compares them to the ones in
# the generated artifact, so the platform moving is what turns this red — no
# list here has to be remembered.
#
# ⚠️ The reason a bare version pin needed a policy at all: a pin makes "somebody
# CHANGED this" red and "this SHOULD have changed and did not" invisible, and
# the second is the one that reaches customers. `actions/checkout@v3` was
# retired by GitHub (runner Node churn), not by us; v4 will go the same way, and
# until this gate existed nothing in this repository would have said so first.
#
# ⚠️ Not verified, and the reason this is a policy and not a fact: whether the
# tracked major runs on every runner a customer may use (GitHub Enterprise
# Server, self-hosted, older `ubuntu-*` images). We measure agreement with the
# platform, not universal availability. A customer on a runner that cannot take
# the tracked major edits the `uses:` lines in their own repository — the
# delivered pipeline is theirs once written.

# The tool image every generated project runs, and the only ref that reaches
# 100% of them: it lands in the GitHub workflow `env`, in the GitLab `variables`
# block, AND in `.pre-commit-config.da.yaml` as a `language: docker_image` entry,
# so it executes on developer workstations as well as in the customer's CI.
#
# ⛔ PINNED TO THE RELEASE THAT GENERATED THE PROJECT (ADR-203 §6, issue 2900).
# This used to be the floating `:latest`, on the theory that a customer should
# get the current tool without re-generating. ADR-203 §6 reversed that: what the
# customer's CI accepts or rejects has to be reproducible, and has to be
# alignable with the da-tools version the tenant-api chart pins — two sides
# judging the same tree with different generator versions disagree, and a
# floating tag makes that disagreement change under them with no edit on either
# side. So the default is `ghcr.io/vencil/da-tools:v<VERSION>`, the release this
# very init ships in (the image carries VERSION beside this file; release.yaml
# holds VERSION equal to the `tools/v*` tag, which publishes `:v<VERSION>`).
#
# ⚠️ The cost, stated: our lever no longer reaches EXISTING customers. A fixed
# da-tools image reaches a generated project only when the customer moves the
# tag — they edit the `DA_TOOLS_IMAGE` line in their workflow / GitLab variables
# / `.pre-commit-config.da.yaml` (the recommended path). Re-running `init` is
# NOT an upgrade path: `_check_existing_init` refuses it on an initialized
# project, and `--force` regenerates every file, discarding hand edits. That is
# the same contract as the third-party pins above, and this ref now falls under
# the same floating-shape guard in the init-project suite instead of being
# exempt from it.
#
# ⛔ A TAG, NOT A DIGEST (#902 rejected first-party digest pinning; ADR-203 §6
# asks for a fixed version, not an immutable reference). `--da-tools-image`
# still overrides it, digest included.
#
# ⛔ NO FALLBACK TO `:latest`. Where VERSION cannot be read (a vendored
# `scripts/` tree with no `components/`), or holds something that is not a
# version (`_lib_compat.SEMVER_PATTERN`, the grammar bump_docs writes,
# pre-release suffix included), DA_TOOLS_IMAGE is None and a run
# without `--da-tools-image` is refused at argument time — the convention of
# `_lib_versions.require_platform_version`: a version written into a file is
# read, never guessed.
#
# ⛔ The repository is spelled once (here) and the tag derived, so the defaults
# dict, the argparse default and `--help` all read this one value.
_DA_TOOLS_REPOSITORY = 'ghcr.io/vencil/da-tools'
# (path, text) of each VERSION that exists but is not a valid version — kept so
# the refusal can say THAT instead of "no VERSION" (two different fixes).
_DA_TOOLS_VERSION_PROBLEMS: list = []
_DA_TOOLS_VERSION = read_shipped_da_tools_version(
    _THIS_DIR, problems=_DA_TOOLS_VERSION_PROBLEMS)
DA_TOOLS_IMAGE: Optional[str] = (
    f'{_DA_TOOLS_REPOSITORY}:v{_DA_TOOLS_VERSION}' if _DA_TOOLS_VERSION else None)

# The threshold-exporter chart the `--deploy helm` apply stage installs, and the
# chart version it is pinned to (issue 2932). Without `--version`, `helm upgrade
# --install oci://…` resolves to whatever the registry holds as newest at the
# moment the job runs — the chart-shaped twin of the `:latest` image #2900
# retired: the customer's deploy changes under them with no edit on their side.
#
# ⛔ The version is the threshold-exporter chart's OWN version line
# (`exporter/v*`), NOT the da-tools VERSION read above (`tools/v*`). The six
# release lines are independent; the chart's SSOT is `version:` in
# helm/threshold-exporter/Chart.yaml, which release.yaml's `Verify Chart.yaml
# version matches tag` gate holds equal to the `exporter/v*` tag that publishes
# the chart (github-release-playbook.md §Step 3 ⛔ box).
#
# ⛔ A LITERAL here, unlike DA_TOOLS_IMAGE, because this module cannot read the
# SSOT where it actually runs: the da-tools image ships `scripts/tools` and
# VERSION, not `helm/`. So the value is rewritten at release by
# `bump_docs.py --exporter` together with Chart.yaml (its rule on this exact
# line), and `bump_docs.py --check` plus the init-project suite fail on a
# literal that disagrees with Chart.yaml. Net effect is the same contract as
# DA_TOOLS_IMAGE: a project is pinned to the chart that was current in the
# release that generated it.
#
# ⚠️ No `--chart-version` flag, deliberately: upgrading the chart is editing the
# one `--version` on the helm line of the generated workflow / pipeline, the
# same path as moving DA_TOOLS_IMAGE; a flag the portal wizard would have to
# pass to an already-published `init` that rejects unknown flags is a cost with
# no matching need yet.
THRESHOLD_EXPORTER_CHART = 'oci://ghcr.io/vencil/charts/threshold-exporter'
THRESHOLD_EXPORTER_CHART_VERSION = '2.9.0'

# deploy method -> (GitLab CI variable name, pinned ref). Single source for
# BOTH the `variables:` block and the apply stage's `image:` line, so the two
# cannot drift apart.
# #4477 (ADR-207): both deploys end in `helm upgrade` (the chart mounts the
# shards a values file names), so both apply with the helm image.
_GITLAB_APPLY_IMAGES = {
    'kustomize': ('DA_HELM_IMAGE', GITLAB_HELM_IMAGE),
    'helm': ('DA_HELM_IMAGE', GITLAB_HELM_IMAGE),
}

# ⛔ Both deploys run a SECOND cluster-writing image: the `apply-shards` job
# applies the ConfigMap shards with kubectl before `apply` runs helm (#4477).
_GITLAB_HELM_SHARD_IMAGE = ('DA_KUBECTL_IMAGE', GITLAB_KUBECTL_IMAGE)


def _gitlab_apply_image(deploy_method: str) -> tuple[str, str]:
    """(variable name, pinned ref) for the apply stage's runner image.

    ⛔ NO FALLBACK, and that is the change #1351 bought. This used to end in
    `.get(deploy_method, _GITLAB_APPLY_IMAGES['argocd'])`, mirroring the apply
    builders' own `else:  # argocd` — so a deploy method added to the
    interactive prompt but not to the builders shipped the argocd branch under
    that method's name, silently. With argocd retired there is no branch left
    that is plausible-by-default, so an unknown method is an error here and in
    both builders.

    ⚠️ The failure mode this prevents is a TOOL/COMMAND MISMATCH, not an
    undeclared variable. Both the `variables:` entry and the job's `image:` read
    this one function, so the name is always declared and always referenced —
    what diverging fallbacks produced was one tool's command running inside
    another tool's image, i.e. a production deploy that starts and then dies on
    a missing binary. `test_apply_image_matches_the_command_it_runs` is the
    guard, and it re-derives the branch from the rendered script text; comparing
    the two sides of this lookup to each other proves nothing.
    """
    try:
        return _GITLAB_APPLY_IMAGES[deploy_method]
    except KeyError:
        raise ValueError(
            f'unknown --deploy method {deploy_method!r}: no apply image is '
            f'pinned for it. Known: {sorted(_GITLAB_APPLY_IMAGES)}. Adding a '
            f'deploy method means adding it HERE and in both '
            f'_build_*_apply_stage — a fallback would ship one tool\'s '
            f'command inside another tool\'s image.') from None


__all__ = [
    'CHECKOUT_ACTION',
    'DA_TOOLS_IMAGE',
    'HELM_VERSION',
    'SETUP_HELM_ACTION',
    'STICKY_COMMENT_ACTION',
    'THRESHOLD_EXPORTER_CHART',
    'THRESHOLD_EXPORTER_CHART_VERSION',
    '_DA_TOOLS_REPOSITORY',
    '_DA_TOOLS_VERSION_PROBLEMS',
    '_GITLAB_HELM_SHARD_IMAGE',
    '_gitlab_apply_image',
]
