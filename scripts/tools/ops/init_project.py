#!/usr/bin/env python3
"""
init_project.py — Bootstrap a Dynamic Alerting integration in a customer repo.

Generates:
  1. conf.d/ directory with _defaults.yaml + tenant stubs — except a tenant
     another conf.d file may already declare (or defaults in another
     spelling), which is skipped and named; init refuses (rc 1, nothing
     written) when its own file already sits beside such a carrier (#1942)
  2. CI/CD pipeline (GitHub Actions / GitLab CI / both)
  3. Kustomize overlays for ConfigMap generation — flat: an existing conf.d
     whose subdirectories hold files the exporter reads is refused (rc 1,
     nothing written; #4266)
  4. .pre-commit-config.yaml snippet for shift-left validation
  5. .da-init.yaml marker + ownership ledger (every file init wrote and its
     sha256) — a second `init` in this directory refuses unless given
     --force, which names the files edited since; with NO marker, init owns
     no file, and refuses (rc 1, nothing written) to overwrite one already
     at a path it writes unless given --force (issue 1465)

Usage:
  da-tools init                                   # Interactive mode
  da-tools init --ci github --tenants db-a,db-b   # Non-interactive
  da-tools init --ci both --rule-packs mariadb,redis --deploy kustomize --tenants db-a
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import os
import re
import shlex
import sys
import textwrap
from datetime import datetime, timezone
from typing import NamedTuple, Optional

from pathlib import Path

import yaml

_THIS_DIR = Path(__file__).resolve().parent

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import read_shipped_da_tools_version, try_utf8_stdout  # noqa: E402
sys.path.insert(0, str(_THIS_DIR))  # Docker flat layout
sys.path.insert(0, str(_THIS_DIR.parent))  # Repo subdir layout
from _lib_yaml_strict import (  # noqa: E402  (#4111: duplicate keys refused)
    DuplicateKeyError, strict_safe_load,
)
from _lib_python import (  # noqa: E402
    detect_cli_lang, ensure_dir_or_die, exit_on_output_write_error, output_dir_type,
)
from _lib_io import (  # noqa: E402  (#4085)
    OutputWriteError, check_writable_artifact, write_repo_artifact,
)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, CallerError  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_prompt import prompt_line  # noqa: E402  (#3822: an unreadable stdin is rc 2, named)
from _lib_validation import is_valid_tenant_id  # noqa: E402  (ADR-035)
import _lib_parse_cache  # noqa: E402  (ADR-036 §2, #2906)
import _lib_parse_tree  # noqa: E402
import _lib_write_check  # noqa: E402
import _lib_confedit  # noqa: E402  (ADR-036 §2: conf.d goes to da-guard write)
# #3475: the labels a dimensional key may carry, shared with scaffold_tenant so
# the two `_defaults.yaml` producers declare the same `dimensions:`.
from _registry_lib import shipped_dimensions_for_packs  # noqa: E402

_LANG = detect_cli_lang()

# ============================================================
# Bilingual help strings
# ============================================================
_HELP = {
    'description': {
        # RawDescriptionHelpFormatter: line breaks are ours to place.
        'zh': ('在客戶 repo 中初始化 Dynamic Alerting 整合骨架。\n\n'
               'conf.d/ 裡 init 只寫根目錄的 _defaults.yaml 與 <tenant>.yaml；\n'
               '可能已由你其他檔案宣告的租戶或其他拼法的預設會被跳過並列出\n'
               '（init 不檢查 exporter 能否讀取那些檔，請用 da-tools guard 確認），\n'
               'init 自己的檔案已存在、且另一個檔具體提到同一租戶時，\n'
               '或要重寫的自有檔還宣告了不在 --tenants 裡的租戶時，\n'
               '拒絕執行（rc 1），不寫入任何檔案。'),
        'en': ('Bootstrap a Dynamic Alerting integration in your repository.\n\n'
               'In conf.d/ init writes only _defaults.yaml and <tenant>.yaml at\n'
               'the root. A tenant your other files may already declare, or\n'
               'defaults in another spelling, is skipped and named (init does not\n'
               'check whether the exporter can read those files; verify with\n'
               'da-tools guard). If init\'s own file already exists and another\n'
               'file concretely names the same tenant, or an own file it would\n'
               'rewrite also declares a tenant not in --tenants, init refuses\n'
               '(rc 1) and writes nothing.'),
    },
    'ci': {
        'zh': 'CI/CD 平台: github, gitlab, both (預設: both)',
        'en': 'CI/CD platform: github, gitlab, both (default: both)',
    },
    'tenants': {
        'zh': ('逗號分隔的租戶名稱 (例如 db-a,db-b)。給了 --ci / --rule-packs / '
               '--deploy 卻沒給它（或給了空值）時：在終端機上只詢問租戶名稱，否則 rc 2'),
        'en': ('Comma-separated tenant names (e.g., db-a,db-b). If --ci, '
               '--rule-packs or --deploy is given without it (or it is empty): '
               'asked for on a terminal, otherwise rc 2'),
    },
    'rule_packs': {
        'zh': '逗號分隔的 Rule Pack (例如 mariadb,redis,kubernetes)',
        'en': 'Comma-separated Rule Packs (e.g., mariadb,redis,kubernetes)',
    },
    'deploy': {
        'zh': ('部署方式: kustomize, helm (預設: kustomize)。kustomize 產生的 '
               '把 conf.d 以 `da-tools guard confd-split` 切成的 ConfigMap 分片'
               '提交進 kustomize/base/rendered/，pipeline 重切比對；helm 在 '
               'apply 階段才切。兩者都以分片部署，租戶設定只寫在 conf.d；'
               'conf.d 切不成分片時拒絕執行（rc 1），不寫入任何檔案'),
        'en': ('Deployment method: kustomize, helm (default: kustomize). The '
               'kustomize tree commits conf.d split into ConfigMap shards '
               '(`da-tools guard confd-split`) under kustomize/base/rendered/, '
               'which the pipeline re-splits and compares; helm splits in its '
               'apply stage. Both deploy the shards, and tenant config lives '
               'in conf.d only; when conf.d cannot be split, init refuses '
               '(rc 1) and writes nothing'),
    },
    'output_dir': {
        'zh': '輸出根目錄 (預設: 當前目錄)',
        'en': 'Output root directory (default: current directory)',
    },
    'non_interactive': {
        'zh': '跳過互動提示',
        'en': 'Skip interactive prompts',
    },
    'namespace': {
        'zh': 'Kubernetes monitoring namespace (預設: monitoring)',
        'en': 'Kubernetes monitoring namespace (default: monitoring)',
    },
    'da_tools_image': {
        # `{default}` is filled from DA_TOOLS_IMAGE when the parser is built:
        # the default is this tool's own release tag, so no literal can say it.
        'zh': 'da-tools Docker image (預設: {default}，即產生專案時這一版的 da-tools)',
        'en': 'da-tools Docker image (default: {default}, the da-tools release '
              'running this init)',
    },
    'config_source': {
        'zh': '配置來源: 目前只支援 configmap (預設)；git (GitOps Native Mode) 暫不支援，見 issue 1349',
        'en': 'Config source: only configmap (default) is supported; git (GitOps Native Mode) is temporarily unsupported, see issue 1349',
    },
    'epilog': {
        'zh': '''範例:
  %(prog)s                                                    # 互動模式
  %(prog)s --ci github --tenants db-a,db-b                    # GitHub Actions
  %(prog)s --ci both --rule-packs mariadb,redis --deploy kustomize --tenants db-a
  %(prog)s --ci gitlab --tenants prod-db --deploy helm -o /path/to/repo''',
        'en': '''Examples:
  %(prog)s                                                    # Interactive mode
  %(prog)s --ci github --tenants db-a,db-b                    # GitHub Actions
  %(prog)s --ci both --rule-packs mariadb,redis --deploy kustomize --tenants db-a
  %(prog)s --ci gitlab --tenants prod-db --deploy helm -o /path/to/repo''',
    },
}


# ============================================================
# Bilingual Helper & Validation Functions
# ============================================================

# issue 1349. Delivered to customers, so the ticket is spelled "issue 1349",
# not "#1349" (a bare `#N` in a customer repo links to THEIR issue N).
_GIT_MODE_REFUSAL = (
    "--config-source git (GitOps Native Mode) is temporarily unsupported: "
    "the kustomize overlay it generated patched Deployment/threshold-exporter, "
    "which the generated tree does not contain (the Deployment comes from the "
    "Helm chart), so it deployed only the ConfigMap. Use the default "
    "--config-source configmap. Tracking: issue 1349 in "
    "vencil/Dynamic-Alerting-Integrations."
)

def _h(key: str) -> str:
    return _HELP[key].get(_LANG, _HELP[key]['en'])


# ============================================================
# Customer-delivered container image pins (#1337 ②④)
# ============================================================
# Every ref below is emitted into a file the CUSTOMER runs: the GitLab CI
# apply stage carries `environment: name: production` plus cluster-write
# credentials.
#
# ⛔ Pinned to a concrete VERSION TAG, deliberately NOT a digest. The
# customer's repo has no updater of ours to re-resolve a digest, and an
# un-maintained digest pin inhibits security updates — OpenSSF Scorecard says
# exactly that inside the Pinned-Dependencies check that asks for pinning.
# Every upstream tool that generates config for someone else makes the same
# call: `helm create` emits a tag via `.Chart.AppVersion`, GitLab's own
# shipped CI templates emit `${AUTO_DEPLOY_IMAGE_VERSION}`, Argo CD's
# install.yaml emits `quay.io/argoproj/argocd:vX.Y.Z`. Contrast
# `scripts/tools/lint/check_iac_helm.py`, which DOES pin its fallback images
# by digest — those run in OUR CI, where we own the bump loop and a test
# enforces the digest (tests/lint/test_fallback_image_digest_pin.py).
#
# ⛔ On bump, confirm the ref resolves anonymously BEFORE committing:
#     docker manifest inspect <ref>
# A ref that 404s here is a broken pipeline in someone else's repo.

# Chosen for what it CONTAINS, not only for how it can be pinned. The apply
# stage is a GitLab `script:` block, which the runner executes through a shell
# inside this image, so it needs a shell and `kubectl` — and nothing else:
# the overlay is built with `kubectl kustomize` (kubectl embeds kustomize;
# 1.37.1 through 1.37.3 ship kustomize v5.8.1), not with a standalone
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
GITLAB_KUBECTL_IMAGE = 'alpine/kubectl:1.37.3'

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
HELM_VERSION = '4.3.3'
GITLAB_HELM_IMAGE = f'alpine/helm:{HELM_VERSION}'
#: The action the generated GitHub apply job installs HELM_VERSION with.
#: Renovate cannot see this string; its major follows the `azure/setup-helm`
#: pin in this repo's own workflows, which Renovate does bump —
#: test_the_delivered_action_pins_track_the_platforms_own
#: (tests/ops/test_generated_ci_artifacts.py) reds until this line follows.
SETUP_HELM_ACTION = 'azure/setup-helm@v5'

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
# GitHub Actions the delivered workflow uses are pinned to the SAME major this
# repository runs on itself, and the tripwire for that is derived rather than
# transcribed: `test_the_delivered_action_pins_track_the_platforms_own` reads
# the majors out of `.github/workflows/**` and compares them to the majors in
# the generated artifact, so the platform moving to a new major is what turns
# this red — no list here has to be remembered.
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
# ⛔ PINNED TO THE RELEASE THAT GENERATED THE PROJECT (ADR-036 §6, issue 2900).
# This used to be the floating `:latest`, on the theory that a customer should
# get the current tool without re-generating. ADR-036 §6 reversed that: what the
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
# ⛔ A TAG, NOT A DIGEST (#902 rejected first-party digest pinning; ADR-036 §6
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
# #4477 (ADR-042): both deploys end in `helm upgrade` (the chart mounts the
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


# ============================================================
# Rule Pack catalog (labels and auto-enable)
# ============================================================
# Only what is init-specific: the display label and `auto_enabled`. No
# threshold key lives here, and none is written by this tool (#3924): every
# key of the threshold registry is built into the readers (#3832, #4163) — the
# platform's number for a key it ships armed, off for every other — so the
# generated `_defaults.yaml` names none, and the tenant stub seeds none (it
# used to seed `<base>_critical` keys from a `critical_seeds` list here).
RULE_PACK_CATALOG = {
    'mariadb': {
        'label': 'MariaDB / MySQL',
    },
    'postgresql': {
        'label': 'PostgreSQL',
    },
    'redis': {
        'label': 'Redis',
    },
    'mongodb': {
        'label': 'MongoDB',
    },
    'elasticsearch': {
        'label': 'Elasticsearch',
    },
    'oracle': {
        'label': 'Oracle',
    },
    'db2': {
        'label': 'IBM DB2',
    },
    'clickhouse': {
        'label': 'ClickHouse',
    },
    'kafka': {
        'label': 'Apache Kafka',
    },
    'rabbitmq': {
        'label': 'RabbitMQ',
    },
    'jvm': {
        'label': 'JVM Applications',
    },
    'nginx': {
        'label': 'Nginx',
    },
    'kubernetes': {
        'label': 'Kubernetes',
    },
    'operational': {
        'label': 'Operational (auto-enabled)',
        'auto_enabled': True,
    },
    'platform': {
        'label': 'Platform Self-Monitoring (auto-enabled)',
        'auto_enabled': True,
    },
}

# ============================================================
# Template generators
# ============================================================


def _gen_defaults_yaml(rule_packs: list[str], namespace: str) -> str:
    """The text `da-guard write` writes for `_defaults_file` (a dry run)."""
    return _defaults_file(rule_packs, namespace).preview()


def _defaults_file(rule_packs: list[str], namespace: str) -> "_lib_confedit.NewFile":
    """Generate _defaults.yaml for the selected rule packs, as data and its
    comments; `da-guard write` writes the text (ADR-036 §2, #3206 10c-3).

    #3924: no threshold key of the registry — no value under `defaults:`, no
    name under `optional_overrides:`. Every one is built into the readers
    (#3832, #4163): the platform's number for a key it ships armed (a copy here
    would pin the day's number, #3832 decision 7), off for every other one (a
    copy here would arm, for every tenant, a number only the deployment can
    calibrate). A tenant, subtree or profile that gives an off key a value is
    served without this file declaring it.
    """

    state_filters = {
        'container_crashloop': {
            'reasons': ['CrashLoopBackOff'],
            'severity': 'critical',
        },
        'container_imagepull': {
            'reasons': ['ImagePullBackOff', 'InvalidImageName'],
            'severity': 'warning',
        },
        'maintenance': {
            'reasons': [],
            'severity': 'info',
            'default_state': 'disable',
        },
        # #1200 D-A A3: <Pack>ThresholdNotConfigured, off until enabled.
        'unset_thresholds': {
            'reasons': [],
            'severity': 'info',
            'default_state': 'disable',
        },
    }

    routing_defaults = {
        'receiver': {
            'type': 'webhook',
            'url': 'https://your-webhook-endpoint.example.com/alerts',
        },
        'group_by': ['alertname', 'tenant'],
        'group_wait': '30s',
        'group_interval': '5m',
        'repeat_interval': '4h',
    }

    config: dict = {}
    # #3475: which labels a dimensional key may carry and still be served;
    # on the GitOps topology this file is the only declaration there is.
    dimensions = shipped_dimensions_for_packs(rule_packs)
    if dimensions:
        config['dimensions'] = dimensions
    config['state_filters'] = state_filters
    config['_routing_defaults'] = routing_defaults

    # The built-in paragraph names no key and no number (#3832 decision 7):
    # either would be a copy that goes stale; validate-config answers both
    # from the readers' own table. The header names the packs: a `--rule-packs` name is the caller's input
    # (`run_init` takes a config dict), so a character no comment can carry is
    # refused here, naming the flag, not as the batch's bad_input.
    for rp in rule_packs:
        _lib_confedit.comment_field("the rule pack (--rule-packs)", rp, line=True)
    header = textwrap.dedent("""\
    # _defaults.yaml — Platform global defaults
    # Managed by Platform Team. Tenant files should NOT contain this section.
    #
    # Every threshold of the rule packs is built into the readers (exporter,
    # da-guard, tenant-api), so `defaults:` lists none of them. A key the
    # platform ships armed has the platform's value; every other key has none
    # (only your deployment can calibrate it) and is served once a tenant,
    # subdirectory or profile gives it a value. For any of them, in `defaults:`:
    #   leave it out        -> the platform's value (following its updates),
    #                          or nothing served
    #   <key>: <number>     -> this number for every tenant, pinned
    #   <key>: "disable"    -> off for every tenant; a subdirectory, profile
    #                          or tenant that gives it a value turns it back on
    # Which keys they are, the platform's values, and how many tenants set
    # each: da-tools validate-config --config-dir <this dir>  (platform_defaults)
    #
    # dimensions (if present): per base key, the labels a dimensional key
    # `<base>{{label="v"}}` may carry and still be served (a regex selector
    # serves `<label>_re`). Any other dimensional key is not served. Add a
    # base and label only when your own rules read that dimension.
    #
    # Generated by: da-tools init
    # Rule Packs: {rule_packs}""").format(rule_packs=', '.join(rule_packs))

    return _lib_confedit.NewFile(
        '_defaults.yaml', config, _lib_confedit.comment_block(header))


def _gen_tenant_yaml(tenant: str, rule_packs: list[str]) -> str:
    """The text `da-guard write` writes for `_tenant_file` (a dry run)."""
    return _tenant_file(tenant, rule_packs).preview()


def _tenant_file(tenant: str, rule_packs: list[str]) -> "_lib_confedit.NewFile":
    """Generate a tenant stub, as data and its comments; `da-guard write`
    writes the text (ADR-036 §2, #3206 10c-3).

    #3924: one rule for every threshold key — each is built into the readers
    (#3832, #4163), with the platform's number or off — so the header needs no
    key list, and the stub seeds no threshold (it used to write `<base>_critical`
    values from the registry and list the declared keys in a foot comment).
    """
    _lib_confedit.comment_field("the tenant (--tenants)", tenant, line=True)
    header = textwrap.dedent("""\
    # {tenant}.yaml — Tenant threshold overrides
    # Only the 'tenants' section is allowed in tenant files.
    # Every threshold of the rule packs is built in: omitting a key serves
    # the value _defaults.yaml or the platform gives it, or nothing for a key
    # that has none (only your deployment can calibrate those). Give such a
    # key, or any `<key>_critical`, a value here to serve it for this tenant.
    # Which keys they are, the platform's values, and how many tenants set
    # each: da-tools validate-config --config-dir <conf.d>  (platform_defaults)
    # Set a key to "disable" to suppress that metric.
    #
    # Generated by: da-tools init""").format(tenant=tenant)

    tenant_config = _tenant_override_rows(tenant, rule_packs)
    config = {'tenants': {tenant: tenant_config}}
    return _lib_confedit.NewFile(
        f'{tenant}.yaml', config, _lib_confedit.comment_block(header))


def _tenant_override_rows(tenant: str, rule_packs: list[str]) -> dict:
    """The override mapping `conf.d/<tenant>.yaml` carries for this run.

    Factored out of `_tenant_file` when a second artifact (the helm values
    skeleton, issue 1454 B) named the same keys; since #4477 that file
    carries no tenant config and `conf.d/` is the one reader.

    No threshold key (#3924): the readers build every one in, so a tenant
    line could only copy a value it already inherits or arm a number the
    deployment has not calibrated. *rule_packs* is kept for the callers.
    """
    del rule_packs  # no threshold key is seeded (#3924)
    return {
        '_routing': {
            'receiver': {
                'type': 'webhook',
                'url': f'https://webhook.{tenant}.example.com/alerts',
            },
        },
    }


def _gen_helm_values() -> str:
    """Generate `environments/prod/values.yaml` — the first `-f` of the helm apply.

    ⛔ It carries NO tenant config, and that is the design (#4477, ADR-042).
    The apply stage splits `conf.d/` into ConfigMap shards and passes the
    values file the split wrote (`thresholdConfig.configMaps`) as the SECOND
    `-f`; the chart renders no ConfigMap of its own.
    `conf.d/` is therefore the one place tenant config is written: the file
    CI validates is the file that deploys. Before #4477 this file carried
    `thresholdConfig.tenants` and `conf.d/` was validated but never deployed
    — two copies with nothing comparing them.

    ⛔ The file still exists because both apply stages name it: it is where
    the customer's other chart values go. Its body is an empty mapping, not
    an empty document, so `helm -f` reads it as "no values" on every helm.
    """
    return textwrap.dedent("""\
    # environments/prod/values.yaml — Helm values for threshold-exporter
    # Generated by: da-tools init
    #
    # ⛔ Tenant config does NOT go here: write it in conf.d/. The apply stage
    # splits conf.d/ into ConfigMap shards (`da-tools guard confd-split`),
    # applies them, and passes the values file that split wrote
    # (`thresholdConfig.configMaps`) after this one. The chart renders no
    # ConfigMap of its own, and its values schema refuses
    # `thresholdConfig.tenants`, `thresholdConfig.defaults` and the other
    # conf.d keys.
    #
    # Put your other chart values here (resources, replicas, ...).
    #
    # ⛔ No credentials here, ever. No kubeconfig, no tokens, no webhook
    # secrets — wire receiver credentials through the chart's Secret reference.
    {}
    """)

# ============================================================
# CI/CD Pipeline Generators (GitHub Actions / GitLab CI)
# ============================================================

# ── The subdirectory offset every generated PATH has to carry (issue 1454 C) ──
#
# ⛔ `-o alerting/` used to write content that still named `conf.d/**`,
# `CONFIG_DIR: conf.d`, `/src/conf.d` and `kustomize/overlays/prod` — all of
# which BOTH platforms resolve from the repository root, not from the file's own
# directory. The tool warned and listed them, and a customer who prefixed
# exactly what was printed still had a pre-commit hook that never ran (its
# `files:` regex was not on the list). Warning is not fixing: the content is
# parameterised now, and what remains of that step is a CHECK that nothing was
# missed.
#
# ⚠️ The offset is the output directory relative to the ENCLOSING repository
# root, and it is empty in the two cases that look different but behave the
# same: output IS the repo root, and output is in no repo at all. Both mean
# "repo-root-relative is already correct", which is why `_enclosing_repo_root`
# answers `None` for both (see its own docstring).
def _output_offset(output_dir: str) -> str:
    """The prefix generated content needs so its paths resolve from the root.

    Empty string when no prefix is needed — callers can then pass it through
    `_offset_path` unconditionally instead of branching at every site, which is
    what keeps a new site from quietly forgetting the offset.
    """
    repo_root = _enclosing_repo_root(output_dir)
    if repo_root is None:
        return ''
    try:
        rel = Path(output_dir).resolve().relative_to(repo_root)
    except (OSError, ValueError):
        return ''
    return '' if rel == Path('.') else rel.as_posix()


def _offset_path(offset: str, path: str) -> str:
    """Join `offset` onto a repo-root-relative path. No offset → unchanged."""
    return f'{offset}/{path}' if offset else path


# ── Which trees the CI triggers must watch (SSOT for BOTH legs) ──────────
#
# ⛔ Derived per invocation, never one hard-coded list shared by the three
# `--deploy` values. That sharing is issue 1473, and it failed in BOTH
# directions at once:
#   * `kustomize/**` was listed under `--deploy helm` / `--deploy argocd`
#     (that second method is retired — #1351 — but the record is what it is),
#     which (with the default `--config-source`) write no `kustomize/` tree —
#     a filter entry that can never match. Pure noise to the reader, and it
#     made helm mode look kustomize-related.
#   * `environments/**` was listed on NEITHER leg, while the helm apply step
#     reads `-f environments/prod/values.yaml`. A customer editing the one
#     file that carries their non-threshold deploy config matched no filter,
#     so ZERO jobs were created and the PR/MR went green having validated
#     nothing — issue 1357's failure shape, moved onto the helm trigger.
#
# ⚠️ `kustomize` used to be added for EVERY `--deploy` under GitOps Native Mode
# (`--config-source git`), which wrote `kustomize/overlays/gitops/` regardless
# of method. That mode is refused since issue 1349 (its git-sync patch targeted
# a Deployment the kustomize tree never contains), so the tree set now depends
# on `deploy_method` alone. Bring the branch back WITH the mode, not before.
#
# Membership is "this run writes the tree, or a generated job reads it", never
# "it is one of ours":
#   conf.d       written always; every validate job reads it.
#   rule-packs   never written — the custom-rule governance lint reads
#                `rule-packs/custom/`, which is tenant-authored.
#   kustomize    written by `--deploy kustomize` (base + overlays + the
#                committed split under `kustomize/base/rendered/`, which the
#                validate job compares with conf.d's; the apply step builds
#                `kustomize/overlays/prod`).
#   environments written by both deploys since issue 1454 B / #4477, and both
#                apply steps read `environments/prod/values.yaml`. Being READ
#                is enough: the trigger has to see the file whether or not
#                this tool created it.
#
# ⚠️ There used to be a third case here, and it is worth saying why it is gone
# rather than letting the list look like it shrank by tidying: `--deploy argocd`
# read no repository path at all (its whole body was `argocd app sync`, talking
# to the server with no checkout), so this function deliberately added no tree
# for it. That method is retired (#1351), so the case it carved out is gone with
# it — not relaxed.
def _ci_trigger_trees(deploy_method: str) -> tuple[str, ...]:
    """Top-level trees this invocation's CI triggers must watch."""
    trees = {'conf.d', 'rule-packs'}
    if deploy_method == 'kustomize':
        trees.add('kustomize')
    # #4477: both apply stages read environments/prod/values.yaml.
    trees.add('environments')
    return tuple(sorted(trees))


def _ci_trigger_files(deploy_method: str) -> tuple[str, ...]:
    """Single files (not trees) this invocation's CI triggers must watch.
    #4570: the render config decides the split's out-dir, namespace and
    name, so an edit to it alone must run the validate job's comparison."""
    return (_RENDER_CONFIG_REL,) if deploy_method == 'kustomize' else ()


def _ci_trigger_paths_block(
    trees: tuple[str, ...], suffix: str, indent: str, quote: str = '',
    offset: str = '', files: tuple[str, ...] = (),
) -> str:
    """Render one YAML list of trigger globs, at its FINAL indentation.

    ⛔ The indentation is an argument, not the literal indentation of a
    template. Substitution inside a `textwrap.dedent` block is the issue 1347
    trap twice over: a placeholder at column 0 resets the common prefix and
    un-indents the whole document, while a placeholder carrying the right
    indent for its FIRST line only leaves every later list item at column 0.
    Building the whole block at its final indent — and putting the placeholder
    at the template's own margin — removes both, and the tests parse the
    RESULT rather than trusting any literal.
    """
    return textwrap.indent(
        '\n'.join(
            [f'- {quote}{_offset_path(offset, tree)}{suffix}{quote}'
             for tree in trees]
            + [f'- {quote}{_offset_path(offset, f)}{quote}' for f in files]
        ),
        indent,
    )


# ── Deployment policy file (`--policy`), optional in customer CI (#2900) ──
#
# The policy file (`allowed_domains`) is the SSRF control and lives OUTSIDE
# the tenant repository on purpose (ADR-036 §5), so the generated CI can only
# bring it in from a CI variable. Doing so lets the customer's CI give the
# same webhook-domain answer tenant-api gives; it is not itself a security
# control, since anyone who can write the repository can edit the workflow.
# Unset means "not checked", announced rather than failed: the owner ruling
# for #2900 is a notice, not a red job.
#
# ⛔ The `lint` step/job deliberately gets none of this. `lint --policy` names
# the custom-rule GOVERNANCE policy (denied functions, required labels), a
# different file with different keys; this variable holds the DEPLOYMENT
# policy. Passing it there would read as "linted against your policy" while
# the deny-list in force is still the built-in one.
_POLICY_VAR = 'DA_TOOLS_POLICY'
_POLICY_DOCS_URL = (
    'https://vencil.github.io/Dynamic-Alerting-Integrations/'
    'scenarios/gitops-ci-integration/#deployment-policy'
)


def _github_policy_prelude(indent: str) -> str:
    """Bash lines that turn `DA_TOOLS_POLICY` into docker args, or a notice.

    Returned indented by `indent` on EVERY line, for a placeholder that sits at
    the template's own margin (the `_ci_trigger_paths_block` convention).

    ⛔ The variable arrives through the step's `env:`, never as an Actions
    expression inside `run:`: an expression there is pasted into the script
    text before bash sees it, so a value containing `"` or `$(...)` would
    become shell syntax (script injection). Through `env:` it is data.
    The value is the policy's YAML CONTENT (a repository/organization
    variable has no file form), written to `$RUNNER_TEMP` and mounted
    read-only. 0644 is explicit because the container reads it as a non-root
    user, and a runner umask tighter than 022 would otherwise make the mount
    unreadable.
    """
    lines = [
        f'# Deployment policy (allowed webhook domains), optional: the {_POLICY_VAR}',
        '# repository/organization variable holds the policy YAML itself.',
        'policy_mount=()',
        'policy_args=()',
        f'if [ -n "${{{_POLICY_VAR}:-}}" ]; then',
        '  policy_file="$RUNNER_TEMP/da-tools-policy.yaml"',
        f"  printf '%s\\n' \"${_POLICY_VAR}\" > \"$policy_file\"",
        '  chmod 0644 "$policy_file"',
        '  policy_mount=(-v "$policy_file:/data/policy.yaml:ro")',
        '  policy_args=(--policy /data/policy.yaml)',
        'else',
        f'  echo "::notice::{_POLICY_VAR} is not set, so webhook domains were '
        f'not checked against a deployment policy. See {_POLICY_DOCS_URL}"',
        'fi',
    ]
    return '\n'.join(indent + line for line in lines)


def _gitlab_policy_prelude(indent: str) -> str:
    """POSIX sh lines that set `"$@"` to `--policy <file>`, or announce none.

    The da-tools image is Alpine, so GitLab runs `script:` under busybox `sh`
    (no bash, no arrays) — hence positional parameters instead of an array.
    A File-type CI/CD variable's value is the PATH of a temp file the runner
    wrote; anything else non-empty is refused, because the usual cause is a
    Variable-type variable whose value is the YAML content itself, and passing
    that as a path would surface as a confusing "file not found" from the tool.
    """
    lines = [
        f'# Deployment policy (allowed webhook domains), optional: {_POLICY_VAR}',
        '# must be a File-type CI/CD variable (its value is a path to the file).',
        f'if [ -z "${{{_POLICY_VAR}:-}}" ]; then',
        f'  echo "NOTICE: {_POLICY_VAR} is not set, so webhook domains were '
        f'not checked against a deployment policy. See {_POLICY_DOCS_URL}"',
        '  set --',
        f'elif [ -f "${_POLICY_VAR}" ]; then',
        f'  set -- --policy "${_POLICY_VAR}"',
        'else',
        f'  echo "ERROR: {_POLICY_VAR} is set but is not a path to a file. It must '
        'be a CI/CD variable of type File, whose value the runner turns into a '
        'file path. The usual cause is a Variable-type variable, whose value is '
        'the policy YAML itself: recreate it with type File. '
        f'See {_POLICY_DOCS_URL}" >&2',
        '  exit 1',
        'fi',
    ]
    return '\n'.join(indent + line for line in lines)


# ── `--deploy helm`: conf.d/ ships as ConfigMap shards (#4477, ADR-042) ──
#
# The apply stage splits conf.d/ with `da-tools guard confd-split`, applies the
# shards server-side, then runs `helm upgrade` with the values file the split
# wrote (`thresholdConfig.configMaps`). conf.d/ is the one source the cluster
# gets its tenant config from; `environments/prod/values.yaml` carries no
# tenant config.

#: Where the apply stage writes the shards, relative to the checkout root
#: (GitLab artifacts must sit inside the project directory). Not under
#: CONFIG_DIR: confd-split refuses an out-dir its own walk would read.
_SHARD_OUT_REL = '.build/threshold-config'

#: #4477 (ADR-042): where `--deploy kustomize` keeps conf.d's split, committed.
#: Inside the kustomize base, so the base lists it as a resource with no
#: symlink and kustomize's default load restrictor builds it.
_RENDERED_REL = 'kustomize/base/rendered'

#: The da-tools dispatcher's words when its da-guard predates confd-split.
_SPLIT_UNKNOWN = "unknown guard subcommand 'confd-split'"

#: #4570: `--deploy kustomize`'s render config, beside conf.d/: the one place
#: the repository names the split's out-dir, its namespace and its shard name
#: prefix. The pre-commit hook, the CI check and the apply stage all read it
#: (`confd-split --render-config`, `--print`); none of them carries a copy.
_RENDER_CONFIG_REL = 'da-render.yaml'

#: The shard name prefix init writes into the render config (da-guard's own
#: default for `--name`).
_RENDER_NAME = 'threshold-config'

#: Go's flag package's words when the image's da-guard predates
#: `--render-config` (not translated: the flag package has no locale).
_RENDER_CONFIG_UNKNOWN = 'flag provided but not defined: -render-config'

#: GitLab: the dotenv report the `render-config` job writes (relative to the
#: project directory, where GitLab collects artifacts from).
_RENDER_DOTENV = 'da-render.env'

#: #4570: the variable the kustomize apply jobs read the render config's
#: namespace into. Not `MONITORING_NS`: a GitLab dotenv report ranks below
#: project, group and pipeline variables, so a `MONITORING_NS` set there by
#: the user would silently win over the file. Earlier inits wrote
#: `MONITORING_NS` into the generated file's `variables:`/`env:`, which a hand
#: migration can leave behind. A name no earlier release used cannot be
#: shadowed that way; a leftover `MONITORING_NS` that disagrees is refused by
#: name.
_RENDER_NS_VAR = 'DA_RENDER_NAMESPACE'

#: #4570: the label confd-split puts on every shard (da-guard's `shardLabel`,
#: cmd/da-guard/confd_split.go). The apply stage selects shards by it.
_SHARD_LABEL = 'dynamic-alerting.io/config-shard'

#: #4570: where init writes the kustomize base, relative to the render
#: config's directory. Its kustomization.yaml lists the shards by a path
#: inside `out_dir` — kustomize cannot read the render config — so the CI
#: validate job holds the two together.
_KUSTOMIZE_BASE_REL = 'kustomize/base'

#: A name rendered into the chart to ask it whether it mounts
#: `thresholdConfig.configMaps`. Never applied, so it never names a real shard.
_CHART_PROBE_SHARD = 'da-probe-shard'


def _split_too_old_lines(prefix: str) -> list[str]:
    """The split step's answer to a DA_TOOLS_IMAGE whose da-guard has no
    `confd-split` — the dispatcher's rc 2 naming it — at column 0 of the
    step's script body.

    ⛔ Fail-closed, as `_drift_too_old_lines`: only that exact refusal is
    re-worded; every other exit, 2 included, passes through unchanged.
    """
    stderr = '' if prefix.startswith('::') else ' >&2'
    return [
        f'if [ "$rc" -eq 2 ] && grep -q -F -- "{_SPLIT_UNKNOWN}" "$err"; then',
        f'  echo "{prefix}DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this '
        'deploy: its da-guard has no confd-split, so it cannot turn CONFIG_DIR into '
        'the ConfigMaps the chart mounts (issue 4477). Pin a da-tools release that '
        'includes issue 4477 in DA_TOOLS_IMAGE, or re-run da-tools init with the '
        f'same da-tools version as the image."{stderr}',
        '  exit 1',
        'fi',
    ]


def _render_config_too_old_lines(prefix: str, render_config: str) -> list[str]:
    """#4570: the answer to a DA_TOOLS_IMAGE whose da-guard has `confd-split`
    but no `--render-config` — Go's flag error, rc 2 — at column 0 of a
    script body that captured stderr in `$err` and the exit in `$rc`.
    Fail-closed as `_split_too_old_lines`: only that refusal is re-worded."""
    stderr = '' if prefix.startswith('::') else ' >&2'
    return [
        f'if [ "$rc" -eq 2 ] && grep -q -F -- "{_RENDER_CONFIG_UNKNOWN}" "$err"; then',
        f'  echo "{prefix}DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this '
        f'repository: its da-guard has no confd-split --render-config, so it cannot '
        f'read {render_config} (issue 4570). Pin a da-tools release that includes '
        'issue 4570 in DA_TOOLS_IMAGE, or re-run da-tools init with the same '
        f'da-tools version as the image."{stderr}',
        '  exit 1',
        'fi',
    ]


def _render_copy_lines(render_config: str) -> list[str]:
    """#4570: copy CONFIG_DIR and *render_config* into `$copy` at the same
    repository paths, at column 0 of a script body. The check splits that
    copy with the pre-commit hook's own command, so where the out-dir is,
    and which namespace and name the shards carry, are read from the render
    config by da-guard — never restated here — and the checkout itself is
    never written."""
    render_dir = render_config.rpartition('/')[0] or '.'
    return [
        'copy="$(mktemp -d)"',
        'err="$(mktemp)"',
        f'mkdir -p "$copy/$CONFIG_DIR" "$copy/{render_dir}"',
        'cp -R "$CONFIG_DIR/." "$copy/$CONFIG_DIR/"',
        f'cp "{render_config}" "$copy/{render_config}"',
    ]


def _render_dir_path(render_config: str, path: str) -> str:
    """*path* (relative to the render config's directory) as a
    repository-root path, as `--print out_dir` answers."""
    render_dir = render_config.rpartition('/')[0]
    return f'{render_dir}/{path}' if render_dir else path


def _kustomization_lists_rendered_lines(render_config: str, prefix: str) -> list[str]:
    """#4570: refuse an `out_dir` the kustomize base does not list, at column 0
    of a script body that holds the out-dir in `$rendered` (`--print
    out_dir`). kustomization.yaml names the shards by a path inside out_dir
    — kustomize cannot read *render_config* — so that line is a second copy
    of the out-dir, and a moved out_dir with the line left behind would
    validate green and ship the old shards. ⛔ Fail-closed: the line is
    matched whole (`grep -qxF`), so a reformatted kustomization.yaml is
    refused, never passed.

    ⚠️ An early warning, not the guarantee: it asks whether the line is
    there, not what else `resources:` lists, so an old line kept beside the
    new one passes. Reading that structure from text was tried and is a
    dead end; the guarantee is `_shards_match_values_lines` in the apply
    stage, which compares kustomize's own output with values.yaml."""
    stderr = '' if prefix.startswith('::') else ' >&2'
    base = _render_dir_path(render_config, _KUSTOMIZE_BASE_REL)
    return [
        '# An early warning (issue 4570): the guarantee is the apply stage\'s check',
        '# that the shards kustomize builds are exactly the ones values.yaml lists.',
        f'base="{base}"',
        'case "$rendered" in',
        '  "$base"/*) ;;',
        f'  *) echo "{prefix}{render_config} puts out_dir at $rendered, which is not under '
        '$base: the kustomize base lists the shards from inside it (issue 4570). '
        f'Set out_dir in {render_config} to a directory under $base."{stderr}',
        '     exit 1 ;;',
        'esac',
        'rel=${rendered#"$base"/}',
        'listed="  - $rel/configmaps.yaml"',
        'if ! grep -qxF -- "$listed" "$base/kustomization.yaml"; then',
        f'  echo "{prefix}$base/kustomization.yaml does not list the shards {render_config} '
        'writes: under resources it needs exactly the line \\"$listed\\" (two spaces, a dash, '
        f'the path relative to $base), so that apply ships what out_dir in {render_config} '
        'holds (issue 4570). Edit that line, or out_dir, so the two agree."'
        f'{stderr}',
        '  exit 1',
        'fi',
    ]


def _shards_match_values_lines(prefix: str, render_config: str) -> list[str]:
    """#4570: the apply stage's guarantee that what it ships is exactly the
    shard set the chart will mount, in the namespace the chart is installed
    in, at column 0 of a script body run after the overlay was built into
    /tmp/manifests.yaml and before anything is applied. Replaces the plain
    server-side dry run, which it still is.

    Which objects are shards is read from the objects themselves: every
    ConfigMap carrying confd-split's label `_SHARD_LABEL` (`-l`), whatever its
    name — so an old shard under another name prefix counts, and a user's
    ConfigMap without the label does not. Their names must equal the names
    `$DA_RENDERED_DIR/values.yaml` lists (confd-split writes one
    `    - "<name>"` line per shard), compared as sorted lists with repeats
    kept, so a shard listed twice is a difference too. This is kustomize's
    own output, not a reading of kustomization.yaml: an old out_dir's
    configmaps.yaml left listed beside the new one (which validate's line
    check lets through) is refused here.

    The namespace: the dry run and the apply both pass
    `-n "$DA_RENDER_NAMESPACE"`, and kubectl refuses an object whose own
    `metadata.namespace` differs from `-n` ("the namespace from the provided
    object ... does not match"). That refusal is the guarantee every shard
    lands in the namespace the release mounts from; under `-e` it ends the
    job before anything is applied.

    Fail-closed: a values file with no name in that shape is a failure, never
    an empty set that matches. POSIX sh and busybox tools only (GitLab's
    kubectl image); every value the shell expands is held in a temporary
    file or an unquoted assignment."""
    stderr = '' if prefix.startswith('::') else ' >&2'
    base_kustomization = _render_dir_path(render_config, f'{_KUSTOMIZE_BASE_REL}/kustomization.yaml')
    return [
        '# issue 4570: ship exactly the shards the chart will mount. Every ConfigMap',
        f'# of the built manifests labelled {_SHARD_LABEL} must be one',
        '# $DA_RENDERED_DIR/values.yaml lists, and every listed one must be there',
        '# (kustomize\'s output, so an old out_dir\'s configmaps.yaml still listed in',
        '# kustomization.yaml is caught here). The real guarantee; the validate',
        '# job\'s line check only warns earlier.',
        'want="$(mktemp)"',
        'got="$(mktemp)"',
        'objects="$(mktemp)"',
        'sed -n \'s/^    - "\\(.*\\)"$/\\1/p\' "$DA_RENDERED_DIR/values.yaml" | sort > "$want"',
        'if [ ! -s "$want" ]; then',
        f'  echo "{prefix}$DA_RENDERED_DIR/values.yaml lists no shard (no line of the form    - \\"<name>\\"), '
        'so nothing says which ConfigMaps the chart mounts (issue 4570). Re-render it: '
        f'da-tools guard confd-split --config-dir $CONFIG_DIR --render-config {render_config}"{stderr}',
        '  exit 1',
        'fi',
        '# Server-side: the shards carry up to 512 KiB, past the 256 KiB a',
        '# client-side apply can copy into its annotation. -n: kubectl refuses an',
        '# object whose own namespace differs, so no shard lands outside the',
        '# namespace the chart mounts from.',
        'kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" '
        f'-l {_SHARD_LABEL} -f /tmp/manifests.yaml -o name > "$objects"',
        'awk \'index($0, "configmap/") == 1 { print substr($0, 11) }\' "$objects" | sort > "$got"',
        'if ! cmp -s "$want" "$got"; then',
        '  extra=$(comm -13 "$want" "$got" | tr \'\\n\' \' \')',
        '  missing=$(comm -23 "$want" "$got" | tr \'\\n\' \' \')',
        f'  echo "{prefix}the manifests to apply do not hold exactly the shards '
        '$DA_RENDERED_DIR/values.yaml lists (issue 4570). Only in the manifests: '
        f'[ $extra]; only in values.yaml: [ $missing]. Usually {base_kustomization} '
        'still lists an old out_dir\'s configmaps.yaml: list only '
        f'<out_dir>/configmaps.yaml, out_dir as {render_config} names it."{stderr}',
        '  exit 1',
        'fi',
    ]


def _render_ns_conflict_lines(prefix: str, render_config: str, have: str) -> list[str]:
    """#4570: refuse a leftover `MONITORING_NS` that disagrees with the
    namespace *render_config* names (in the shell variable *have*), at column 0 of a
    script body. Under `--deploy kustomize` nothing reads MONITORING_NS; one
    set anyway — an `env:`/`variables:` entry a hand migration left in the
    generated file, or a GitLab project, group or pipeline variable the user
    set (those outrank the dotenv report) — means someone believes it decides
    the namespace, and it does not. GitHub's `vars.*` never reach the shell's
    environment, so they are out of this check's reach."""
    stderr = '' if prefix.startswith('::') else ' >&2'
    return [
        f'if [ -n "${{MONITORING_NS:-}}" ] && [ "$MONITORING_NS" != "${have}" ]; then',
        f'  echo "{prefix}MONITORING_NS is set to $MONITORING_NS, but {render_config} names '
        f'the namespace ${have}, and that file alone decides it (issue 4570). Remove the '
        'MONITORING_NS setting (an env:/variables: entry left in this pipeline file, or a '
        'GitLab project, group or pipeline variable), or change namespace '
        f'in {render_config} and re-render."{stderr}',
        '  exit 1',
        'fi',
    ]


def _github_split_too_old_lines(indent: str) -> str:
    """`_split_too_old_lines` for a GitHub `run:` body, every line at *indent*
    (the first included: the caller's placeholder sits at the margin)."""
    return '\n'.join(indent + line for line in _split_too_old_lines('::error::'))


def _github_split_check_step(deploy_method: str, indent: str, render_config: str = '') -> str:
    """#4570: the validate job's step that runs `confd-split` on CONFIG_DIR
    into a throwaway directory, or '' for a deploy that ships no shards.

    The helm apply stage is the first to split, and it runs after merge: a
    path that cannot be a ConfigMap key, or a file over 512 KiB, was refused
    only once it had landed. This step asks the same command on every PR, so
    the refusal comes before merge.

    #4477 (ADR-042): `--deploy kustomize` commits the split's output and Argo
    CD or Flux syncs that, so here the step also compares a fresh split with
    the committed one and fails on any difference: conf.d stays the one
    source, the committed shards only its image. The split is deterministic
    (the same tree gives the same bytes), so a difference is always a commit
    that edited conf.d without re-rendering, or edited the rendered files.
    #4570: the fresh split is of a copy, run with the pre-commit hook's own
    `--render-config *render_config*` (repo-root-relative, offset applied by
    the caller), and the committed out-dir is the one that file names
    (`--print out_dir`) — no out-dir, namespace or name is written here.
    A suffix of the line before it (a blank line, then the step with every
    line indented by `indent`), so a deploy without it adds not even an
    empty line to the file.
    """
    if deploy_method == 'kustomize':
        lines = [
            '',
            '- name: Refuse a conf.d whose committed shards are not its split',
            '  run: |',
            '    # The apply stage ships conf.d as ConfigMap shards (issue 4477). A path',
            '    # that cannot be a ConfigMap key, or one file over 512 KiB, is refused',
            '    # here, before merge, by the same command; nothing is applied.',
            f'    # issue 4570: a copy of CONFIG_DIR and {render_config} is split with the',
            '    # pre-commit hook\'s own command, so the out-dir, namespace and name',
            f'    # come from {render_config} alone.',
            *('    ' + line for line in _render_copy_lines(render_config)),
            '    # --user: the image runs as nonroot and must write into $copy.',
            '    # DA_LANG=en: the too-old checks below match da-tools\' English messages.',
            '    rc=0',
            '    docker run --rm --user "$(id -u):$(id -g)" -e DA_LANG=en \\',
            '      -v "$copy:/src" -w /src \\',
            '      ${{ env.DA_TOOLS_IMAGE }} \\',
            f'      guard confd-split --config-dir "$CONFIG_DIR" --render-config "{render_config}" 2>"$err" || rc=$?',
            '    cat "$err" >&2',
            *('    ' + line for line in _split_too_old_lines('::error::')),
            *('    ' + line for line in _render_config_too_old_lines('::error::', render_config)),
            '    [ "$rc" -eq 0 ] || exit "$rc"',
            '    # --user again: $copy is 0700, the runner\'s.',
            '    rendered=$(docker run --rm --user "$(id -u):$(id -g)" -v "$copy:/src:ro" -w /src \\',
            '      ${{ env.DA_TOOLS_IMAGE }} \\',
            f'      guard confd-split --render-config "{render_config}" --print out_dir) || exit 1',
            *('    ' + line for line in _rendered_diff_lines(render_config, '::error::')),
            *('    ' + line for line in _kustomization_lists_rendered_lines(render_config, '::error::')),
        ]
        return '\n' + '\n'.join((indent + line) if line else '' for line in lines)
    if deploy_method != 'helm':
        return ''
    lines = [
        '',
        '- name: Refuse a conf.d the apply stage cannot split into ConfigMaps',
        '  run: |',
        '    # The apply stage ships conf.d as ConfigMap shards (issue 4477). A path',
        '    # that cannot be a ConfigMap key, or one file over 512 KiB, is refused',
        '    # here, before merge, by the same command; nothing is applied.',
        '    out="$(mktemp -d)"',
        '    err="$(mktemp)"',
        '    # --user: the image runs as nonroot and must write into $out.',
        '    # DA_LANG=en: the too-old check below matches da-tools\' English message.',
        '    rc=0',
        '    docker run --rm --user "$(id -u):$(id -g)" -e DA_LANG=en \\',
        '      -v "${{ github.workspace }}/${{ env.CONFIG_DIR }}:/data/conf.d:ro" \\',
        '      -v "$out:/data/out" \\',
        '      ${{ env.DA_TOOLS_IMAGE }} \\',
        '      guard confd-split --config-dir /data/conf.d --out-dir /data/out 2>"$err" || rc=$?',
        '    cat "$err" >&2',
        *('    ' + line for line in _split_too_old_lines('::error::')),
        '    exit "$rc"',
    ]
    return '\n' + '\n'.join((indent + line) if line else '' for line in lines)


def _rendered_diff_lines(render_config: str, prefix: str) -> list[str]:
    """#4477: compare the out-dir of the split just written into `$copy` with
    the committed one, both at `$rendered` (the out-dir *render_config*
    names, #4570), at column 0 of a script body; any difference fails, with
    the command that fixes it. `diff -r` compares both files byte for byte
    and names a file present on one side only."""
    stderr = '' if prefix.startswith('::') else ' >&2'
    return [
        'if ! diff -ru "$rendered" "$copy/$rendered"; then',
        f'  echo "{prefix}$rendered is not the split of $CONFIG_DIR (the diff above: '
        '- committed, + what conf.d renders to). Re-render and commit it: '
        f'da-tools guard confd-split --config-dir $CONFIG_DIR --render-config {render_config} '
        f'(the pre-commit hook da-render-shards does this)."{stderr}',
        '  exit 1',
        'fi',
    ]


def _gitlab_split_check_line(deploy_method: str, indent: str, render_config: str = '') -> str:
    """#4570: the GitLab twin of `_github_split_check_step` — one more
    `script:` item of `validate-config`, or '' for a deploy that ships no
    shards; for `--deploy kustomize` it splits a copy with
    `--render-config *render_config*` and compares the copy's out-dir with
    the committed one (#4477). A suffix of the line before it."""
    if deploy_method == 'kustomize':
        lines = [
            '# The apply stage ships conf.d as ConfigMap shards (issue 4477): refuse a',
            '# path that cannot be a ConfigMap key, or one file over 512 KiB, before merge.',
            '# The committed shards must be exactly conf.d\'s split, as the pre-commit',
            f'# hook makes it: a copy is split with --render-config {render_config} (issue 4570).',
            '- |',
            *('  ' + line for line in _render_copy_lines(render_config)),
            '  set +e',
            '  # DA_LANG=en: the too-old checks below match da-tools\' English messages.',
            '  (cd "$copy" && DA_LANG=en da-tools guard confd-split --config-dir "$CONFIG_DIR" '
            f'--render-config "{render_config}") 2>"$err"',
            '  rc=$?',
            '  set -e',
            '  cat "$err" >&2',
            *('  ' + line for line in _split_too_old_lines('ERROR: ')),
            *('  ' + line for line in _render_config_too_old_lines('ERROR: ', render_config)),
            '  [ "$rc" -eq 0 ] || exit "$rc"',
            f'  rendered=$(da-tools guard confd-split --render-config "{render_config}" --print out_dir) || exit 1',
            *('  ' + line for line in _rendered_diff_lines(render_config, 'ERROR: ')),
            *('  ' + line for line in _kustomization_lists_rendered_lines(render_config, 'ERROR: ')),
        ]
        return '\n' + '\n'.join(indent + line for line in lines)
    if deploy_method != 'helm':
        return ''
    lines = [
        '# The apply stage ships conf.d as ConfigMap shards (issue 4477): refuse a',
        '# path that cannot be a ConfigMap key, or one file over 512 KiB, before merge.',
        '- |',
        '  out="$(mktemp -d)"',
        '  err="$(mktemp)"',
        '  set +e',
        '  # DA_LANG=en: the too-old check below matches da-tools\' English message.',
        '  DA_LANG=en da-tools guard confd-split --config-dir "$CONFIG_DIR" --out-dir "$out" 2>"$err"',
        '  rc=$?',
        '  set -e',
        '  cat "$err" >&2',
        *('  ' + line for line in _split_too_old_lines('ERROR: ')),
        '  exit "$rc"',
    ]
    return '\n' + '\n'.join(indent + line for line in lines)


def _chart_probe_lines(indent: str, github: bool, ns_var: str = 'MONITORING_NS') -> str:
    """Refuse a pinned chart that does not mount `thresholdConfig.configMaps`.

    ⛔ Why this exists: the published threshold-exporter chart 2.9.0 has no
    values schema and no `configMaps`, so it IGNORES the list without a word
    and renders its own ConfigMap from `thresholdConfig.tenants` — which the
    generated values file no longer fills. Every tenant would silently lose
    its thresholds. Asked by rendering, not by reading the chart's values
    text: what matters is whether the Deployment mounts a listed name.

    A render that fails (registry unreachable, a values error) is reported as
    that, not as "the chart is too old".
    """
    prefix = '::error::' if github else 'ERROR: '
    stderr = '' if github else ' >&2'
    lines = [
        '# A chart that predates thresholdConfig.configMaps ignores the list and',
        '# renders its own ConfigMap with no tenants in it (issue 4477).',
        'rendered="$(helm template threshold-exporter \\',
        f'  {THRESHOLD_EXPORTER_CHART} --version {THRESHOLD_EXPORTER_CHART_VERSION} \\',
        f'  -n "${ns_var}" \\',
        f"  --set 'thresholdConfig.configMaps={{{_CHART_PROBE_SHARD}}}')\" || {{",
        f'  echo "{prefix}could not render chart {THRESHOLD_EXPORTER_CHART} '
        f'{THRESHOLD_EXPORTER_CHART_VERSION} to check it mounts '
        f'thresholdConfig.configMaps; see the helm error above."{stderr}',
        '  exit 1',
        '}',
        # ⛔ `case`, not `printf | grep -q`: under `pipefail` (GitHub's bash)
        # grep's early exit can SIGPIPE printf and turn a hit into a miss; and
        # GitLab's helm image runs the script in a POSIX sh with no `<<<`.
        'case "$rendered" in',
        f'  *{_CHART_PROBE_SHARD}*) ;;',
        f'  *) echo "{prefix}chart {THRESHOLD_EXPORTER_CHART} '
        f'{THRESHOLD_EXPORTER_CHART_VERSION} does not mount '
        'thresholdConfig.configMaps, so it would deploy no tenant config. Pin a '
        'threshold-exporter chart that includes issue 4477 in the --version of the '
        f'helm lines, or re-run da-tools init with a matching da-tools release."{stderr}',
        '     exit 1 ;;',
        'esac',
    ]
    return '\n'.join(indent + line for line in lines)


def _github_read_render_step(indent: str, render_config: str) -> str:
    """#4570: the kustomize apply job's step that reads the namespace and the
    out-dir from *render_config* (`--print`) into `$GITHUB_ENV`, as
    `DA_RENDER_NAMESPACE` and `DA_RENDERED_DIR`, every line at *indent* (steps
    sit at column 4 after dedent). Fails the job when it cannot: a too-old
    image is named, any other refusal is da-guard's own message."""
    run = [
        f'# issue 4570: {render_config} is the one place this repository names',
        '# them; a value written into this workflow would be a second copy.',
        'err="$(mktemp)"',
        'rc=0',
        '# --user: the checkout is the runner user\'s; read it as that user.',
        'ns=$(docker run --rm --user "$(id -u):$(id -g)" -e DA_LANG=en \\',
        '  -v "${{ github.workspace }}:/src:ro" -w /src \\',
        '  ${{ env.DA_TOOLS_IMAGE }} \\',
        f'  guard confd-split --render-config "{render_config}" --print namespace 2>"$err") || rc=$?',
        'cat "$err" >&2',
        *_render_config_too_old_lines('::error::', render_config),
        '[ "$rc" -eq 0 ] || exit "$rc"',
        'rendered=$(docker run --rm --user "$(id -u):$(id -g)" \\',
        '  -v "${{ github.workspace }}:/src:ro" -w /src \\',
        '  ${{ env.DA_TOOLS_IMAGE }} \\',
        f'  guard confd-split --render-config "{render_config}" --print out_dir) || exit 1',
        *_render_ns_conflict_lines('::error::', render_config, 'ns'),
        f'echo "{_RENDER_NS_VAR}=$ns" >> "$GITHUB_ENV"',
        'echo "DA_RENDERED_DIR=$rendered" >> "$GITHUB_ENV"',
    ]
    lines = [f'- name: Read the namespace and out-dir from {render_config}',
             '  run: |', *('    ' + line for line in run)]
    return '\n'.join(indent + line for line in lines)


def _build_github_apply_stage(
    deploy_method: str, namespace: str, offset: str = '',
) -> str:
    """Build GitHub Actions apply stage, as a COLUMN-0 block.

    ⛔ Contract with _gen_github_actions: every branch below returns a block
    whose top-level key (``apply:``) sits at column 0 after ``dedent``. It is
    the CALLER that indents it into ``jobs:`` (``textwrap.indent``), never this
    function and never the literal indentation of these templates. Keep the
    branches dedent-to-column-0; if you want the block nested, change the
    caller.

    ⛔ Second contract — ``needs:`` must NOT list ``generate`` (#1356). Every
    branch below runs only on ``workflow_dispatch``, while ``generate`` runs
    only on ``pull_request``. GitHub's rule is "If a job fails or is SKIPPED,
    all jobs that need it are skipped unless the jobs use a conditional
    expression that causes the job to continue" — so on a ``workflow_dispatch``
    run ``generate`` is skipped, and ``apply`` was skipped with it. There is no
    event under which both could run: the shipped ``apply`` had ZERO reachable
    paths. Listing ``validate`` alone is not a weakening — ``generate`` produces
    nothing ``apply`` consumes: it uploads no artifact, its only output is a
    sticky PR comment, and both apply branches check out the working tree
    themselves. (A third branch, ``--deploy argocd``, needed no checkout at all
    because its body talked to the Argo CD server rather than the repository;
    it is retired — #1351.)
    Enforced by the reachability assertion in
    tests/ops/test_generated_ci_artifacts.py.
    """
    if deploy_method == 'kustomize':
        return textwrap.dedent("""\

      # ── Stage 3: Apply (manual trigger only) ──────────────
      # `needs: [validate]` only — `generate` is pull_request-only, and a
      # skipped job skips everything that needs it (issue 1356).
      apply:
        needs: [validate]
        runs-on: ubuntu-latest
        if: github.event_name == 'workflow_dispatch'
        environment: production
        # Wider than the other two: this one talks to a cluster, and a rollout
        # that is merely slow must not be killed halfway.
        timeout-minutes: 30
        concurrency:
          # ⛔ `cancel-in-progress: FALSE`, and the difference from the other two
          # jobs is the whole reason this block is spelled out per job rather
          # than once at workflow level. Cancelling a read-only validate or a
          # superseded diff costs nothing; cancelling this one interrupts
          # `kubectl apply` / `helm upgrade` partway and leaves the cluster in a
          # state no commit describes.
          # ⛔ The group is keyed on the TARGET, not on the ref. This job is
          # workflow_dispatch-only and a dispatch can start from any branch,
          # while every one of them deploys to the same namespace — so a
          # ref-keyed group puts two dispatches in DIFFERENT groups and lets
          # them run `kubectl apply` / `helm upgrade` at the same time, which is
          # the exact interleaving this block exists to prevent. The namespace
          # is read at run time from {render_config} (issue 4570), which a
          # job-level `concurrency` cannot do; one repository has one render
          # config and so one namespace, so a fixed group is that key.
          group: dynamic-alerting-apply
          cancel-in-progress: false
        steps:
          - uses: actions/checkout@v6
      {read_render}
          # issue 4477 (ADR-042): the shards are committed, split from conf.d
          # (the validate job refused any other content), so this job applies
          # what review saw; nothing is rendered here.
          # Pins helm: the runner's own helm follows the runner image, which
          # moves across Helm majors on GitHub's schedule, not ours.
          - uses: {setup_helm}
            with:
              version: v{helm_version}
          - name: Refuse a chart that cannot mount the shards
            run: |
      {chart_probe}
          - name: Apply the shards (dry-run first)
            run: |
              kustomize build "{kustomize_overlay}" > /tmp/manifests.yaml
      {shards_match}
              kubectl apply --server-side --force-conflicts -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml
          - name: Helm upgrade threshold-exporter
            run: |
              # The second -f lists the shards just applied
              # (`thresholdConfig.configMaps`); the first carries your other
              # chart values and no tenant config.
              helm upgrade --install threshold-exporter \\
                {chart} --version {chart_version} \\
                -f "{helm_values}" \\
                -f "$DA_RENDERED_DIR/values.yaml" \\
                -n "$DA_RENDER_NAMESPACE" \\
                --wait --timeout 5m
    """).format(render_config=_offset_path(offset, _RENDER_CONFIG_REL),
                read_render=_github_read_render_step(
                    ' ' * 4, _offset_path(offset, _RENDER_CONFIG_REL)),
                helm_version=HELM_VERSION,
                setup_helm=SETUP_HELM_ACTION,
                chart=THRESHOLD_EXPORTER_CHART,
                chart_version=THRESHOLD_EXPORTER_CHART_VERSION,
                helm_values=_offset_path(offset, _HELM_VALUES_REL.as_posix()),
                chart_probe=_chart_probe_lines(' ' * 8, github=True,
                                               ns_var=_RENDER_NS_VAR),
                shards_match='\n'.join(
                    (' ' * 8 + line) for line in _shards_match_values_lines(
                        '::error::', _offset_path(offset, _RENDER_CONFIG_REL))),
                kustomize_overlay=_offset_path(
                    offset, 'kustomize/overlays/prod'))

    elif deploy_method == 'helm':
        return textwrap.dedent("""\

      # ── Stage 3: Apply via Helm (manual trigger only) ─────
      # `needs: [validate]` only — `generate` is pull_request-only, and a
      # skipped job skips everything that needs it (issue 1356).
      apply:
        needs: [validate]
        runs-on: ubuntu-latest
        if: github.event_name == 'workflow_dispatch'
        environment: production
        # Wider than the other two: this one talks to a cluster, and a rollout
        # that is merely slow must not be killed halfway.
        timeout-minutes: 30
        concurrency:
          # ⛔ `cancel-in-progress: FALSE`, and the difference from the other two
          # jobs is the whole reason this block is spelled out per job rather
          # than once at workflow level. Cancelling a read-only validate or a
          # superseded diff costs nothing; cancelling this one interrupts
          # `kubectl apply` / `helm upgrade` partway and leaves the cluster in a
          # state no commit describes.
          # ⛔ The group is keyed on the TARGET NAMESPACE, not on the ref. This
          # job is workflow_dispatch-only and a dispatch can start from any
          # branch, while every one of them deploys to the same namespace — so a
          # ref-keyed group puts two dispatches in DIFFERENT groups and lets
          # them run `kubectl apply` / `helm upgrade` at the same time, which is
          # the exact interleaving this block exists to prevent. A job-level
          # `concurrency` cannot read `env:`, so the namespace is baked in here
          # at generation time.
          group: dynamic-alerting-apply-{namespace}
          cancel-in-progress: false
        steps:
          - uses: actions/checkout@v6
          # issue 4477 (ADR-042): CONFIG_DIR is what deploys. da-guard splits it into
          # immutable ConfigMap shards plus a values file naming them; the
          # chart mounts exactly the names that file lists.
          - name: Split conf.d into ConfigMap shards
            run: |
              mkdir -p "{shard_out}"
              err="$(mktemp)"
              # --user: the image runs as nonroot, which cannot write into
              # the runner's checkout; the shards are written 0600, so they
              # must be owned by the user the next steps run as. DA_LANG=en:
              # the too-old check below matches da-tools' English message.
              rc=0
              docker run --rm --user "$(id -u):$(id -g)" -e DA_LANG=en \\
                -v "${{{{ github.workspace }}}}/${{{{ env.CONFIG_DIR }}}}:/data/conf.d:ro" \\
                -v "${{{{ github.workspace }}}}/{shard_out}:/data/out" \\
                ${{{{ env.DA_TOOLS_IMAGE }}}} \\
                guard confd-split --config-dir /data/conf.d --out-dir /data/out \\
                --namespace ${{{{ env.MONITORING_NS }}}} 2>"$err" || rc=$?
              cat "$err" >&2
      {too_old}
              exit "$rc"
          # Pins helm: the runner's own helm follows the runner image, which
          # moves across Helm majors on GitHub's schedule, not ours.
          - uses: {setup_helm}
            with:
              version: v{helm_version}
          - name: Refuse a chart that cannot mount the shards
            run: |
      {chart_probe}
          - name: Apply the shards (dry-run first)
            run: |
              # Server-side: the shards carry up to 512 KiB, past the 256 KiB a
              # client-side apply can copy into its annotation.
              kubectl apply --server-side --force-conflicts --dry-run=server -f "{shard_out}/configmaps.yaml"
              kubectl apply --server-side --force-conflicts -f "{shard_out}/configmaps.yaml"
          - name: Helm upgrade threshold-exporter
            run: |
              # The second -f lists the shards just applied
              # (`thresholdConfig.configMaps`); the first carries your other
              # chart values and no tenant config.
              helm upgrade --install threshold-exporter \\
                {chart} --version {chart_version} \\
                -f "{helm_values}" \\
                -f "{shard_out}/values.yaml" \\
                -n ${{{{ env.MONITORING_NS }}}} \\
                --wait --timeout 5m
    """).format(namespace=namespace,
                helm_version=HELM_VERSION,
                setup_helm=SETUP_HELM_ACTION,
                chart=THRESHOLD_EXPORTER_CHART,
                chart_version=THRESHOLD_EXPORTER_CHART_VERSION,
                helm_values=_offset_path(offset, _HELM_VALUES_REL.as_posix()),
                shard_out=_SHARD_OUT_REL,
                too_old=_github_split_too_old_lines(' ' * 8),
                chart_probe=_chart_probe_lines(' ' * 8, github=True))

    else:
        # ⛔ An unknown method is an ERROR, not a branch. This used to be
        # `else:  # argocd`, so a deploy method added to the interactive prompt
        # but not here shipped the argocd stage under that method's name —
        # `_build_parser` and the prompt are two lists, and only one of them was
        # ever checked against these builders. argocd itself is retired (#1351);
        # what stays is the refusal to guess.
        raise ValueError(
            f'unknown --deploy method {deploy_method!r}: no GitHub apply stage '
            f'is defined for it. Adding a deploy method means adding a branch '
            f'here, in _build_gitlab_apply_stage, and in _GITLAB_APPLY_IMAGES.')


def _monitoring_ns_entry(deploy_method: str, namespace: str, offset: str) -> str:
    """The `MONITORING_NS` entry of the pipeline-level variables, as a suffix
    of the line before it, at column 2 (where both pipelines' entries land
    after dedent). #4570: under `--deploy kustomize` the namespace is the
    render config's, so the entry is a comment saying where it is read —
    a value here would be a second copy, free to disagree with the shards."""
    if deploy_method == 'kustomize':
        render_config = _offset_path(offset, _RENDER_CONFIG_REL)
        return ('\n  # No MONITORING_NS: the jobs that need the namespace read it from'
                f'\n  # {render_config} (`da-tools guard confd-split --print namespace`)'
                f'\n  # into {_RENDER_NS_VAR}; a MONITORING_NS set elsewhere that disagrees'
                '\n  # fails the job.')
    return f'\n  MONITORING_NS: {namespace}'


def _gen_github_actions(
    namespace: str,
    da_tools_image: str,
    deploy_method: str,
    *,
    offset: str = '',
) -> str:
    """Generate GitHub Actions workflow for Dynamic Alerting CI/CD.

    `offset` is the subdirectory prefix every repo-root-relative path in the
    OUTPUT needs (issue 1454 C): `on.paths`, `CONFIG_DIR`, the custom-rule
    tree and the apply stage's own paths. Empty means the install is at the
    repository root, which is the shape every path in this template is written
    for. ⛔ Passed through `_offset_path` at every site rather than branched on
    once, because the failure mode of the old code was a site nobody
    remembered — and the remaining ones are graded from the artifact by
    tests/ops/test_generated_ci_artifacts.py, not from this docstring.
    """
    # ⛔ Six spaces, and the arithmetic is stated rather than counted by eye:
    # this template's common margin is 4, so `on:` lands at column 0 after
    # `dedent`, `pull_request:` at 2, `paths:` at 4 and its list items at 6.
    # The `{trigger_paths}` placeholder sits at the template's OWN margin (see
    # `_ci_trigger_paths_block` for why it cannot sit at column 0).
    trigger_paths = _ci_trigger_paths_block(
        _ci_trigger_trees(deploy_method),
        suffix='/**', indent=' ' * 6, quote="'", offset=offset,
        files=_ci_trigger_files(deploy_method),
    )
    # ⛔ Indent the apply block IN CODE, not by hand-matching two templates.
    #
    # This is the #1347 bug, and the reason the fix looks over-engineered for
    # "two spaces". Both templates are `textwrap.dedent`ed, so where the apply
    # block lands depended on the ARITHMETIC of two independent literal
    # indents: the sub-template's common margin (6) vs. the outer template's
    # common margin (4). Because dedent strips each template by ITS OWN margin,
    # the sub-template came back at column 0 and the `{apply_stage}` line was
    # already at column 0 too — so `apply:` was emitted as a TOP-LEVEL workflow
    # key instead of a job, and GitHub refused to load the whole file. All
    # three --deploy variants shipped that way, and the outer template still
    # *looked* correctly nested in the source.
    #
    # That coupling is an implicit contract between two string literals: any
    # future re-indent of either template (a reflow, a wrapping `if`, a linter)
    # silently breaks it again, and nothing in the source says the two must
    # agree. So the nesting is now explicit and mechanical — the sub-template
    # owns a column-0 block, this line owns "put it under `jobs:`" — and
    # tests/ops/test_generated_ci_artifacts.py parses the RESULT rather than
    # trusting either literal.
    #
    # `{apply_stage}` below must therefore stay at the outer template's own
    # margin (i.e. column 0 after dedent); the two spaces added here are the
    # ONLY thing placing `apply:` at the same level as `validate:`/`generate:`.
    apply_stage = textwrap.indent(
        _build_github_apply_stage(deploy_method, namespace, offset), '  ',
    )

    return textwrap.dedent("""\
    # Dynamic Alerting CI/CD Pipeline
    # Generated by: da-tools init
    # Docs: https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/
    #
    # Three stages:
    #   1. Validate: Schema + routing guardrails + domain policy
    #   2. Generate: Alertmanager routes + blast radius diff (PR comment)
    #   3. Apply:    Deploy to cluster (manual trigger only)

    name: Dynamic Alerting

    on:
      pull_request:
        paths:
    {trigger_paths}
      # ⛔ No `branches:` filter, deliberately. `on.push.branches` takes literals
      # only — no expressions — so any value we write here is a guess about the
      # customer's default branch, and `main` is wrong for every `master` /
      # `trunk` / `develop` repo. Enumerating the common names is the same
      # denylist mistake one size larger. Omitting the filter is the only form
      # that is correct for everyone, and it can only ADD runs: a push to the
      # default branch is still a push, so the post-merge re-validation this leg
      # exists for is unchanged. The extra runs are `validate` alone (`generate`
      # is pull_request-only, `apply` is workflow_dispatch-only) — a read-only
      # `docker run validate-config` with no credentials, already narrowed by
      # the paths filter below. The GitLab leg gets portability from
      # `$CI_DEFAULT_BRANCH`; this is the GitHub equivalent.
      # ⛔ The SAME trees as the pull_request leg — one rendered list
      # substituted twice, so the two cannot drift apart by editing one. It used
      # to list `conf.d/**` alone, so a direct push touching only
      # `rule-packs/custom/**` ran nothing — and the custom-rule governance lint
      # inside `validate` is scoped to exactly that tree. A repo that permits
      # direct pushes got no lint at all on tenant-authored PromQL pushed that
      # way.
      # ⛔ WHICH trees depends on this invocation's `--deploy` and
      # `--config-source`, and both directions of getting that wrong are
      # silent (issue 1473): a filter naming a tree nothing here writes and no
      # job reads can never match, while a tree a job DOES read — helm's
      # `environments/prod/values.yaml` — that is absent from the filter means
      # editing it creates no job at all and the pull request goes green having
      # validated nothing.
      push:
        paths:
    {trigger_paths}
      workflow_dispatch:

    # Least-privilege, and `pull-requests: write` is LOAD-BEARING, not
    # boilerplate: the generate job's only output is a sticky PR comment, and
    # GITHUB_TOKEN defaults to read-only on repositories created after 2023-02.
    # Without this, Stage 2's comment step 403s and the customer's blast-radius
    # review never appears. Same declaration this platform's own backtest.yaml
    # carries for the same action.
    #
    # ⛔ SCOPE — on a pull_request from a FORK this block is not enough on its
    # own, and the reason is a repo SETTING rather than a hard platform lock.
    # By default a fork PR's GITHUB_TOKEN is read-only no matter what
    # `permissions:` asks for, so the comment step 403s. The documented
    # exception is the admin toggle "Send write tokens to workflows from pull
    # requests" — which lives under the settings for forks of PRIVATE
    # repositories, i.e. exactly the shape most customers deploy this in. With
    # that toggle on, this `permissions:` block is what grants the write, so it
    # is load-bearing in that configuration too.
    #
    # We deliberately do NOT use `pull_request_target` / `workflow_run` to buy
    # the elevated token, because both run trusted code against untrusted input.
    # So: same-repo branches work as-is; fork PRs need the customer's admin to
    # make that call knowingly. Stated here rather than silently implied either
    # way — the previous wording claimed the platform hard-locks this and that
    # a different design was required, which is not what the docs say.
    #
    # ⛔ The write scope sits on the `generate` job, NOT here. At workflow level
    # every job inherits it, including `apply` — the one carrying
    # `environment: production` and cluster credentials, which posts no comment
    # and needs no PR write. This is the shape this platform uses on itself in
    # 6 workflows / 9 jobs (bench-on-demand.yaml's `gate` job is identical:
    # `contents: read` at the top, `pull-requests: write` on the one job that
    # comments).
    permissions:
      contents: read

    env:
      DA_TOOLS_IMAGE: {da_tools_image}
      CONFIG_DIR: {config_dir}{monitoring_ns_env}

    jobs:
      # ── Stage 1: Validate ─────────────────────────────────
      validate:
        runs-on: ubuntu-latest
        # A job with no timeout gets GitHub's default of 6 hours. Nothing here
        # takes minutes: it is one `docker run` per step. A wedged image pull or
        # a hung container therefore holds a runner for the rest of the working
        # day instead of failing while somebody is still looking at the PR.
        timeout-minutes: 10
        concurrency:
          # Two pushes in a row used to run this twice, in parallel, with no
          # ordering between them. Validation is read-only and idempotent, so
          # the older run has nothing to contribute once a newer commit exists.
          group: dynamic-alerting-validate-${{{{ github.event.pull_request.number || github.ref }}}}
          cancel-in-progress: true
        steps:
          - uses: actions/checkout@v6

          - name: Validate config (schema + routing + policy)
            env:
              # Through `env:`, never as an expression inside `run:` (that
              # would paste the value into the script as shell syntax). Unset
              # variables read as an empty string.
              DA_TOOLS_POLICY: ${{{{ vars.DA_TOOLS_POLICY }}}}
            run: |
              # ⛔ The same guard the config-diff step carries, and for the same
              # reason: `docker -v` CREATES a missing host path instead of
              # failing, so a wrong or moved CONFIG_DIR mounts an EMPTY
              # directory. `validate-config` up to the v2.9.0 image parses zero
              # files and exits 0 on it (later ones FAIL the profiles row, exit
              # 1, naming no file); either way it is not "CONFIG_DIR is wrong".
              # Stage 2 refuses to compare in that case; Stage 1 went green and
              # silent — the worse half, because nothing on the PR hints at it.
              if [ ! -d "${{{{ env.CONFIG_DIR }}}}" ]; then
                echo "::error::CONFIG_DIR is set to '${{{{ env.CONFIG_DIR }}}}', which does not exist in this commit. Refusing to validate, because mounting a path that is not there yields an empty directory and a PASS that checked nothing."
                exit 1
              fi
    {policy_prelude}
              docker run --rm \\
                -v "${{{{ github.workspace }}}}/${{{{ env.CONFIG_DIR }}}}:/data/conf.d:ro" \\
                "${{policy_mount[@]}}" \\
                ${{{{ env.DA_TOOLS_IMAGE }}}} \\
                validate-config --config-dir /data/conf.d "${{policy_args[@]}}"{split_check_step}

          - name: Lint custom rules (if any)
            run: |
              if [ -d "{rule_packs_custom}" ]; then
                docker run --rm \\
                  -v "${{{{ github.workspace }}}}/{rule_packs_custom}:/data/rules:ro" \\
                  ${{{{ env.DA_TOOLS_IMAGE }}}} \\
                  lint /data/rules --ci
              fi

      # ── Stage 2: Generate routes + blast radius ────────────
      generate:
        # ⛔ NO `needs:` — deliberately, and this is a fix rather than an
        # omission. It used to be `needs: validate`, and the `if:` below carries
        # no status function, so an implicit `success()` applied: any red in
        # `validate` skipped this whole job. `validate` lints custom Prometheus
        # rules under the rule-packs tree, which has NO causal relationship to
        # the tenant-config blast radius — so one unrelated lint ERROR anywhere
        # in that tree took the blast-radius comment away from EVERY config pull
        # request in the repository until somebody fixed it, and what reviewers
        # saw meanwhile was the previous run's report, which looks current.
        # This platform's own config-diff-advisory.yml computes its report with
        # no `needs:` at all, for the same reason.
        # ⚠️ This is not "validation no longer gates anything": `apply` still
        # needs `validate`, and that is the edge that protects the cluster.
        runs-on: ubuntu-latest
        if: github.event_name == 'pull_request'
        # ⛔ The OUTER bound, and it has to stay above the sum of the step caps
        # below (6+1+5+5+5+2+2 = 26). If the job cap fires first the run is
        # CANCELLED, and every `!cancelled()` step — the fallback report and the
        # comment — is skipped: the issue 1421 stale comment, reached through a
        # timeout instead of through a failing step. Which is also why EVERY
        # step below carries its own cap, including the cheap ones: an uncapped
        # step has no way to end except by taking the job cap with it. Held by
        # `test_step_timeouts_leave_room_under_the_job_timeout`, which grades
        # both halves — no uncapped step, and the sum under this number.
        timeout-minutes: 30
        concurrency:
          # ⛔ Load-bearing for the COMMENT, not just for runner minutes. The
          # sticky comment is edited in place under a fixed header, so two runs
          # of this job race to overwrite the same comment body and the loser is
          # whichever finishes LAST — not whichever commit is newer. Push twice
          # quickly and the PR can end up showing the older commit's blast
          # radius, with nothing in the comment to say so.
          group: dynamic-alerting-blast-radius-${{{{ github.event.pull_request.number || github.ref }}}}
          cancel-in-progress: true
        # The only job that writes anything back to the PR. A job-level block
        # REPLACES the workflow one rather than merging, so `contents: read` is
        # restated here — dropping it would 403 the checkout.
        permissions:
          contents: read
          pull-requests: write
        steps:
          - uses: actions/checkout@v6
            # The one step here whose honest cap is not small — a full-history
            # clone of a large repository takes minutes. It is still capped:
            # see the job cap above for what an uncapped step costs.
            timeout-minutes: 6
            with:
              # Load-bearing. The blast radius is computed against the PR's
              # base commit, and checkout's default (fetch-depth: 1) does not
              # put that object in the clone — the lookup below then fails and
              # the report silently degrades to "every tenant is new", which
              # docs/internal/lint-policy.md names as pretending to be
              # diff-aware. Same value and same reason as this platform's own
              # config-diff-advisory.yml — but note it reaches for
              # `origin/<base branch>`, which this depth guarantees,
              # while a PR event's base SHA is only reachable while some
              # branch still leads to it. The next step reports that case
              # rather than papering over it.
              fetch-depth: 0

          - name: Prepare output directory
            timeout-minutes: 1
            run: mkdir -p .output

          - name: Generate Alertmanager routes
            id: routes
            # ⛔ Step caps, and the arithmetic is the point: every step in this
            # job is capped and the caps sum to 26, under this job's 30, so a hung
            # computation FAILS AS A STEP and the fallback below still runs. If
            # the JOB cap fired first the run would be CANCELLED, and both the
            # fallback and the comment step carry `!cancelled()` — correct for a
            # superseded run, but it would leave the previous report standing
            # with nothing to say the new run died. Held by
            # `test_step_timeouts_leave_room_under_the_job_timeout`.
            timeout-minutes: 5
            env:
              # Same binding, and the same reason, as the validate step.
              DA_TOOLS_POLICY: ${{{{ vars.DA_TOOLS_POLICY }}}}
            run: |
              # Read-only, deliberately: this step VALIDATES the routes it
              # would generate; nothing downstream consumes a written file.
              # An earlier template mounted `.output` writable and asked for
              # an output file together with `--validate` — but `--validate`
              # returns before any file is written, so nothing ever landed
              # there, and the writable mount was only a permission surface
              # (the image runs as a non-root user, the directory belongs to
              # the runner). The tool now refuses an output path under
              # `--validate` (exit 2), so that pairing cannot come back
              # quietly. With no writable mount there is nothing for a
              # `--user` override to fix; the config-diff step below writes
              # on the HOST via a shell redirect.
    {policy_prelude}
              docker run --rm \\
                -v "${{{{ github.workspace }}}}/${{{{ env.CONFIG_DIR }}}}:/data/conf.d:ro" \\
                "${{policy_mount[@]}}" \\
                ${{{{ env.DA_TOOLS_IMAGE }}}} \\
                generate-routes --config-dir /data/conf.d --validate --strict "${{policy_args[@]}}"

          - name: Resolve base config snapshot
            id: snapshot
            timeout-minutes: 5
            if: github.event_name == 'pull_request'
            env:
              # Passed through env rather than interpolated into the script, so
              # the expression cannot become shell syntax. Same shape as this
              # platform's config-diff-advisory.yml.
              BASE_SHA: ${{{{ github.event.pull_request.base.sha }}}}
            run: |
              # Two DIFFERENT conditions used to collapse into a single
              # `|| mkdir -p` fallback here, and both produced an empty
              # baseline that exits 0:
              #   (a) the base commit is absent from the clone -> a fault; the
              #       comparison is impossible and must not be faked.
              #   (b) the base commit is present but carried no config
              #       directory yet -> a genuine first import, where "every
              #       tenant is new" is the correct answer.
              # Telling them apart is the whole reason this is two lookups
              # instead of one `||` chain.
              # RUNNER_TEMP is a default runner variable, and assignments to
              # those are ignored, so this should be unreachable on a hosted
              # runner — it is a guard for anything replaying these steps
              # elsewhere. Fail loudly rather than fall back:
              # Measured with it unset: as a normal user the step dies on a
              # bare `/base.tar: Permission denied` with no ::error:: to
              # explain it, and as root it SUCCEEDS while writing five stray
              # files into the filesystem root.
              : "${{RUNNER_TEMP:?RUNNER_TEMP is not set; this step writes its intermediate files there}}"
              # Trailing slash matters: `git ls-tree -- conf.d/` lists the
              # directory's CHILDREN, while `-- conf.d` returns the entry
              # itself. Reading a type out of the first form yields the types
              # of the children, so a healthy repository whose CONFIG_DIR was
              # written the natural way ("a directory, so it ends in /") was
              # rejected as "a blob, not a directory".
              config_dir="${{CONFIG_DIR%/}}"
              mkdir -p .output/base/"$config_dir"
              if ! git cat-file -e "$BASE_SHA" 2>/dev/null; then
                echo "::error::base commit $BASE_SHA is not in this clone, so there is nothing to compare against. Two causes: the checkout was narrowed (this workflow sets fetch-depth: 0 — check it is still there), or the base ref was rewritten and that commit no longer exists, which is what a force-push, or re-running an old job whose recorded base commit is gone, looks like."
                exit 1
              fi
              # Read the entry from its PARENT tree rather than asking about
              # the object at that path. `git cat-file -t "$BASE_SHA:$dir"`
              # looks up the object the entry POINTS AT, and for a submodule
              # that is a commit belonging to another repository — absent
              # here, so it fails, and the fault would be filed as "no config
              # directory at the base", i.e. a first import. Measured: a
              # gitlink took the first-import branch and exited 0 with an
              # empty baseline. `ls-tree` reads the entry itself, so it can
              # say "commit" without ever resolving it.
              git ls-tree "$BASE_SHA" -- "$config_dir" > "$RUNNER_TEMP"/entry.txt
              kind=$(cut -d' ' -f2 "$RUNNER_TEMP"/entry.txt)
              if [ -z "$kind" ]; then kind=missing; fi
              if [ "$kind" = tree ]; then
                # ⛔ Extracted through a scratch index, NOT through
                # `git archive`. `export-ignore` is an ARCHIVE-ONLY attribute
                # (git: "won't be added to archive files"), so a
                # .gitattributes rule covering the config directory makes
                # `git archive` emit a partial or empty baseline while every
                # command reports success — and the diff then overstates or
                # invents changes.
                #
                # Three separate attempts to DETECT that after the fact were
                # each falsified by measurement: a file count disagreed with
                # `find` over symlinks; a name set disagreed with the escaping
                # `core.quotePath` applies to non-ASCII, quote and backslash
                # paths; and "did anything arrive at all" was satisfied by a
                # stray README while all three tenant files were missing.
                # Reading the tree into an index and checking it out removes
                # the failure mode instead of watching for it — no comparison,
                # nothing to enumerate, and no pipeline to swallow a failure.
                GIT_INDEX_FILE="$RUNNER_TEMP"/base.idx git read-tree "$BASE_SHA:$config_dir"
                GIT_INDEX_FILE="$RUNNER_TEMP"/base.idx git checkout-index -a -f --prefix=.output/base/"$config_dir"/
              elif [ "$kind" = missing ]; then
                echo "::notice::$config_dir does not exist at $BASE_SHA; treating this as the first import, so every tenant is reported as added"
              else
                echo "::error::$config_dir at $BASE_SHA is a $kind, not a directory, so no baseline can be built from it. A kind of 'commit' means a submodule is mounted there; 'blob' means either a file has that name, or the path is a symlink (git records those as blobs too). Reporting any of those as a first import would hide the fault."
                exit 1
              fi

          - name: Config diff (blast radius)
            id: diff
            timeout-minutes: 5
            env:
              BASE_SHA: ${{{{ github.event.pull_request.base.sha }}}}
            run: |
              # config-diff signals findings through its exit code, so a bare
              # call cannot work: "changed" is exit 1, and this job runs on
              # every pull request that touches ANY tree in this workflow's
              # `on.pull_request.paths` above (not conf.d/ alone) — so both 0
              # and 1 are ordinary outcomes here.
              #   0 = no config change  -> the report says so in words, and the
              #       comment below is refreshed with it. Not skipped: this job
              #       also runs for edits to the other watched trees, which do
              #       not touch tenant config at all, and skipping would leave
              #       the PREVIOUS run's report standing as though it were
              #       still current.
              #       config-diff compares what each side RENDERS to — the
              #       values the exporter serves and the Alertmanager
              #       configuration — so a platform default (conf.d/_defaults.yaml)
              #       is reported for every tenant it reaches. A changed file
              #       whose name starts with `_` still exits 1 and is named
              #       under "Changed Platform Files": a setting neither render
              #       reads is not compared, so review those files too. Images
              #       up to v2.9.0 compared top-level tenant files only.
              #   1 = changes detected  -> the report is the payload.
              #   2 and above           -> the run did not complete; fail, and
              #       the step below replaces the report with an explicit
              #       "NOT COMPUTED" note naming which step failed. It used to
              #       post nothing at all (the comment step inherited an
              #       implicit success()), which left the previous run's report
              #       on the pull request looking current.
              #
              # The head-side directory is checked FIRST because a bind mount
              # creates a missing host path instead of failing, and the
              # message below says why far better than config-diff's own
              # (newer images exit 2, "not computed", on an empty PR side;
              # images up to v2.9.0 did not). Measured, with CONFIG_DIR pointing at
              # a path that is not in the repo: both sides mount as empty
              # directories, the tool exits 0, and it prints a 322-byte
              # "no changes" report — non-empty, so the empty-report guard
              # below passes it too, and the comment is published. That is a
              # blast-radius gate that is green and silent forever, which is
              # the same failure this whole step was rewritten to remove.
              if [ ! -d "${{{{ env.CONFIG_DIR }}}}" ]; then
                echo "::error::CONFIG_DIR is set to '${{{{ env.CONFIG_DIR }}}}', which does not exist in this pull request's head commit. Either the workflow's CONFIG_DIR does not match where this repository actually keeps its tenant config, or this pull request removed that directory. Refusing to compare, because mounting a path that is not there yields an empty directory and a report that says 'no changes' on every future run."
                exit 1
              fi
              # Schedules, silences and maintenance windows are read at ONE
              # instant on both sides: the base commit's time, so a re-run of
              # this job gives the same answer. (Without --at the tool reads
              # them at the time of the run.) Passed only to an image whose
              # config-diff lists --at: images up to v2.9.0 reject it, and
              # DA_TOOLS_IMAGE may name one of those.
              at="$(git show -s --format=%cI "$BASE_SHA")" || {{
                echo "::error::cannot read the time of base commit $BASE_SHA from this clone"
                exit 1
              }}
              at_args=""
              if docker run --rm ${{{{ env.DA_TOOLS_IMAGE }}}} config-diff --help 2>/dev/null | grep -q -- '--at'; then
                at_args="--at $at"
              fi
              set +e
              # Two read-only mounts only: config-diff writes to stdout and the
              # HOST redirect below lands it in .output/. A writable output
              # mount used to ride along here too, unused.
              docker run --rm \\
                -v "${{{{ github.workspace }}}}/.output/base/${{{{ env.CONFIG_DIR }}}}:/data/conf.d.base:ro" \\
                -v "${{{{ github.workspace }}}}/${{{{ env.CONFIG_DIR }}}}:/data/conf.d:ro" \\
                ${{{{ env.DA_TOOLS_IMAGE }}}} \\
                config-diff --old-dir /data/conf.d.base --new-dir /data/conf.d \\
                  $at_args --format markdown > .output/blast-radius.md
              rc=$?
              set -e
              if [ "$rc" -gt 1 ]; then
                echo "::error::config-diff exited $rc (expected 0 or 1) — image pull, mount, or malformed config"
                exit "$rc"
              fi
              # rc alone is not enough. Anything in front of the tool can exit
              # 1 with nothing on stdout — a mistyped or renamed subcommand
              # leaves the entrypoint exiting 1, which is indistinguishable
              # from "changes detected" by exit code alone, and the comment
              # comment action would then fail with "Either message or path
              # input is required" — an error pointing at an input that WAS
              # supplied, which sends the reader to the wrong place. (It
              # refuses to publish an empty body; what it cannot do is say
              # why.) A one-byte file is worse: that publishes. The tool
              # always prints a report on 0 and on 1, so an empty or
              # near-empty file here means the run did not really happen.
              if [ ! -s .output/blast-radius.md ]; then
                echo "::error::config-diff exited $rc but produced an empty report; treating this as a failed run rather than publishing it"
                exit 1
              fi

          - name: Explain a blast radius that could not be computed
            # ⛔ The point of this step is that the comment below has something
            # CURRENT to post on every path, including the failing ones. The
            # sticky comment is edited in place under a fixed header: when a step
            # above exits non-zero, the comment step used to be skipped by its
            # implicit success() and the PREVIOUS run's report stayed on the pull
            # request, timestamped when it was first posted and with no
            # notification that anything changed. Stale is worse than absent
            # here, because stale looks like the answer. There is a red X on the
            # run, but nothing on the comment itself says it is out of date.
            # `!cancelled()` rather than `always()`: a run cancelled by the
            # concurrency group above has been SUPERSEDED, and a superseded run
            # must not overwrite the winner's comment.
            if: ${{{{ !cancelled() }}}}
            timeout-minutes: 2
            env:
              ROUTES_OUTCOME: ${{{{ steps.routes.outcome }}}}
              SNAPSHOT_OUTCOME: ${{{{ steps.snapshot.outcome }}}}
              DIFF_OUTCOME: ${{{{ steps.diff.outcome }}}}
            run: |
              # The diff step writes the report and then refuses to publish an
              # empty one, so "the file is non-empty AND that step succeeded" is
              # the only state in which the report is this run's own work.
              if [ "$DIFF_OUTCOME" = success ] && [ -s .output/blast-radius.md ]; then
                exit 0
              fi
              mkdir -p .output
              {{
                echo "## Blast radius: NOT COMPUTED"
                echo
                echo "This run could not compute the tenant-config blast radius, so this comment replaces the previous run's report. **Nothing here says the change is safe — it says nobody measured it.**"
                echo
                echo "| step | outcome |"
                echo "| --- | --- |"
                echo "| Generate Alertmanager routes | \\`${{ROUTES_OUTCOME:-did not run}}\\` |"
                echo "| Resolve base config snapshot | \\`${{SNAPSHOT_OUTCOME:-did not run}}\\` |"
                echo "| Config diff (blast radius) | \\`${{DIFF_OUTCOME:-did not run}}\\` |"
                echo
                echo "Open the failing step in this run's log: each failure path prints an \\`::error::\\` line naming the cause (base commit missing from the clone, a submodule or symlink where the config directory should be, \\`CONFIG_DIR\\` pointing at a path this commit does not have, or the tool exiting above 1)."
              }} > .output/blast-radius.md

          - name: Post PR comment with blast radius
            # See the step above: skipping this on a failure is what leaves a
            # stale report standing. Both steps share one condition on purpose.
            if: ${{{{ !cancelled() }}}}
            # Capped like the rest: this step talks to the GitHub API, and a
            # hang here is the one that would eat the job cap AFTER the report
            # was written but BEFORE it was posted.
            timeout-minutes: 2
            uses: marocchino/sticky-pull-request-comment@v2
            with:
              path: .output/blast-radius.md
              header: dynamic-alerting-blast-radius
    {apply_stage}
    """).format(
        da_tools_image=da_tools_image,
        namespace=namespace,
        apply_stage=apply_stage,
        # ⛔ issue 1454 C. `CONFIG_DIR` is the ONE value the two docker mounts
        # and the base-commit extraction all read, so offsetting it here moves
        # `-v ${{ github.workspace }}/${{ env.CONFIG_DIR }}`, `git read-tree
        # "$BASE_SHA:$config_dir"` and `--prefix=.output/base/"$config_dir"/`
        # together — three sites, one substitution, no chance of two of them
        # agreeing and the third not.
        config_dir=_offset_path(offset, 'conf.d'),
        # The custom-rule tree is named twice in one step (the `-d` guard and
        # the mount) and they must agree, or the step mounts a path it just
        # proved absent.
        rule_packs_custom=_offset_path(offset, 'rule-packs/custom'),
        # Substituted TWICE (pull_request and push). One value, so
        # `test_the_push_leg_watches_the_same_trees_as_the_pr_leg` holds
        # structurally rather than by two lists happening to agree.
        trigger_paths=trigger_paths,
        # ⛔ Declared only where something reads it — the #1361 class, in `env:`
        # rather than in `workflow_dispatch.inputs`. Both surviving apply
        # branches name a namespace (`kubectl rollout restart -n`, `helm upgrade
        # -n`), so this is now unconditional; the branch that declared nothing
        # was argocd's, retired with it (#1351). Held by the knob-reachability
        # assertion in tests/ops/test_generated_ci_artifacts.py, which is what
        # would red if a future deploy method reads no namespace.
        # #4570: `--deploy kustomize` names its namespace in the render config
        # only; the apply job reads it from there (`--print namespace`). Two
        # spaces: the column `env:` entries land on after dedent.
        monitoring_ns_env=_monitoring_ns_entry(deploy_method, namespace, offset),
        # #2900: both `run:` bodies sit at column 10 after dedent. Substituted
        # twice (validate-config and generate-routes), one rendering.
        policy_prelude=_github_policy_prelude(' ' * 10),
        # #4570: validate's steps sit at column 6 after dedent.
        split_check_step=_github_split_check_step(
            deploy_method, ' ' * 6, _offset_path(offset, _RENDER_CONFIG_REL)),
    )


def _gitlab_read_render_lines(indent: str, render_config: str) -> str:
    """#4570: the `render-config` job's script body — the namespace and the
    out-dir read from *render_config* (`--print`) into the dotenv report,
    every line at *indent*. Fails the job when it cannot: a too-old image
    is named, any other refusal is da-guard's own message."""
    lines = [
        'err="$(mktemp)"',
        'set +e',
        f'ns=$(DA_LANG=en da-tools guard confd-split --render-config "{render_config}" '
        '--print namespace 2>"$err")',
        'rc=$?',
        'set -e',
        'cat "$err" >&2',
        *_render_config_too_old_lines('ERROR: ', render_config),
        '[ "$rc" -eq 0 ] || exit "$rc"',
        f'rendered=$(da-tools guard confd-split --render-config "{render_config}" '
        '--print out_dir) || exit 1',
        f"printf '{_RENDER_NS_VAR}=%s\\nDA_RENDERED_DIR=%s\\n' \"$ns\" \"$rendered\" > {_RENDER_DOTENV}",
    ]
    return '\n'.join(indent + line for line in lines)


def _gitlab_require_render_lines(indent: str, render_config: str) -> str:
    """#4570: refuse to go on without the values `render-config` reports —
    an empty `-n` would deploy into whatever namespace the runner's context
    names. Every line at *indent*."""
    lines = [
        f'if [ -z "${{{_RENDER_NS_VAR}:-}}" ] || [ -z "${{DA_RENDERED_DIR:-}}" ]; then',
        f'  echo "ERROR: {_RENDER_NS_VAR} or DA_RENDERED_DIR is not set: they come from the '
        f'render-config job, which reads {render_config} (issue 4570). Run this job in '
        'a pipeline where render-config ran and passed." >&2',
        '  exit 1',
        'fi',
        *_render_ns_conflict_lines('ERROR: ', render_config, _RENDER_NS_VAR),
    ]
    return '\n'.join(indent + line for line in lines)


def _build_gitlab_apply_stage(
    deploy_method: str, namespace: str, offset: str = '',
) -> str:
    """Build GitLab CI apply stage based on deployment method.

    The runner image is emitted as `$VAR`, never as a literal ref: the pin
    lives once in _GITLAB_APPLY_IMAGES and reaches the customer through the
    `variables:` block, so they can override it without editing generated
    YAML. ⛔ The branching here and in _gitlab_apply_image must stay in step —
    including the `else` fallback (see that function's docstring).
    """
    image_var, _ = _gitlab_apply_image(deploy_method)
    # ⛔ Derived, never literal. This section comment ships INTO the customer's
    # repo, in the same file whose header states how many stages there are.
    # When #1358 dropped the GitLab blast-radius stage, that header became
    # "Two stages: validate → apply" while these banners went on saying
    # "Stage 3" — the same defect class as naming a stage the pipeline no
    # longer declares, which `_GL_STAGES` already exists to prevent.
    stage_no = len(_GL_STAGES)

    if deploy_method == 'kustomize':
        kubectl_var, _ = _GITLAB_HELM_SHARD_IMAGE
        return textwrap.dedent("""\

    # ── Stage {stage_no}: Apply ─────────────────────────────────────
    # issue 4477 (ADR-042): the shards are committed, split from CONFIG_DIR
    # (validate-config refused any other content), so these jobs apply what
    # review saw; nothing is rendered here. `check-chart` asks the pinned
    # chart whether it mounts `thresholdConfig.configMaps` BEFORE any shard is
    # written; `apply-shards` applies the kustomize overlay; `apply` installs
    # the chart with the values file the split wrote. `apply-shards` is the
    # one you start by hand; `apply` follows it.
    # issue 4570: the namespace and the out-dir are {render_config}'s, read by
    # `render-config` into a dotenv report. ⛔ Its own job, not
    # `validate-config`: that one runs only when its `changes:` match, while
    # these jobs run on every default-branch pipeline. `check-chart` has no
    # `needs:` and so takes the reports of every earlier-stage job, this one
    # included; `apply` lists it beside `apply-shards`.
    render-config:
      stage: validate
      image:
        name: $DA_TOOLS_IMAGE
        # ⛔ Load-bearing — see validate-config above (issue 1408).
        entrypoint: [""]
      rules:
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      script:
        - |
    {read_render}
      artifacts:
        reports:
          dotenv: {dotenv}

    check-chart:
      stage: apply
      image:
        name: ${image_var}
        # ⛔ Load-bearing — see `apply` below.
        entrypoint: [""]
      # No cluster credentials: it only renders the chart.
      rules:
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      script:
        - |
    {require_render}
        - |
    {chart_probe}

    apply-shards:
      stage: apply
      image:
        name: ${kubectl_var}
        # ⛔ Load-bearing — see `apply` below.
        entrypoint: [""]
      # `render-config` for DA_RENDERED_DIR: the shards applied are checked
      # against the values file the chart will mount (issue 4570).
      needs: [check-chart, render-config]
      environment:
        name: production
      rules:
        # ⛔ The `if:` is load-bearing, not decoration. A `rules:` entry with no
        # `if:` / `changes:` / `exists:` matches EVERY pipeline, so a bare
        # `- when: manual` attaches this job — which holds `environment:
        # production` and cluster-write credentials — to every push and every
        # merge request, including one opened by any Developer-role contributor
        # against code that was never merged and never passed validate. Pinning
        # it to the default branch is what removes that.
        #
        # ⛔ NOT parity with the GitHub sibling, and it would be wrong to read it
        # that way: `workflow_dispatch` gates the EVENT, not the ref. Whoever
        # dispatches picks the branch in the Run-workflow dialog, so the GitHub
        # `apply` is still dispatchable from an unmerged branch while this one is
        # not. Closing that gap needs `github.ref` in the job's `if:`, which the
        # reachability evaluator cannot parse today — tracked as a stated
        # boundary rather than half-done here. Held by the trigger-scope
        # assertion in tests/ops/test_generated_ci_artifacts.py.
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
          when: manual
      script:
        - |
    {require_render}
        # `kubectl kustomize`, not `kustomize build`: this image ships kubectl
        # only.
        - kubectl kustomize "{kustomize_overlay}" > /tmp/manifests.yaml
        - |
    {shards_match}
        - kubectl apply --server-side --force-conflicts -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml

    apply:
      stage: apply
      image:
        name: ${image_var}
        # ⛔ Load-bearing, not boilerplate. GitLab runs `script:` through a shell
        # INSIDE this image, so an image whose ENTRYPOINT is the tool itself
        # (alpine/helm is `ENTRYPOINT ["helm"]`) turns that shell invocation into
        # arguments to the tool and the job dies before the first script line.
        # Harmless for images that already start a shell.
        entrypoint: [""]
      # Runs once `apply-shards` has: the values file lists the shards it
      # applied, and a pod waits for a listed ConfigMap until it exists.
      # `render-config` for DA_RENDER_NAMESPACE and DA_RENDERED_DIR (issue 4570).
      needs: [render-config, apply-shards]
      environment:
        name: production
      rules:
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      script:
        - |
    {require_render}
        # The second -f lists the shards (`thresholdConfig.configMaps`); the
        # first carries your other chart values and no tenant config.
        - |
          helm upgrade --install threshold-exporter \\
            {chart} --version {chart_version} \\
            -f "{helm_values}" \\
            -f "$DA_RENDERED_DIR/values.yaml" \\
            -n "$DA_RENDER_NAMESPACE" \\
            --wait --timeout 5m
    """).format(image_var=image_var,
                  render_config=_offset_path(offset, _RENDER_CONFIG_REL),
                  dotenv=_RENDER_DOTENV,
                  read_render=_gitlab_read_render_lines(
                      ' ' * 6, _offset_path(offset, _RENDER_CONFIG_REL)),
                  require_render=_gitlab_require_render_lines(
                      ' ' * 6, _offset_path(offset, _RENDER_CONFIG_REL)),
                  kubectl_var=kubectl_var,
                  stage_no=stage_no,
                  chart=THRESHOLD_EXPORTER_CHART,
                  chart_version=THRESHOLD_EXPORTER_CHART_VERSION,
                  helm_values=_offset_path(
                      offset, _HELM_VALUES_REL.as_posix()),
                  chart_probe=_chart_probe_lines(' ' * 6, github=False,
                                                 ns_var=_RENDER_NS_VAR),
                  shards_match='\n'.join(
                      ' ' * 6 + line for line in _shards_match_values_lines(
                          'ERROR: ', _offset_path(offset, _RENDER_CONFIG_REL))),
                  kustomize_overlay=_offset_path(
                      offset, 'kustomize/overlays/prod'))

    elif deploy_method == 'helm':
        kubectl_var, _ = _GITLAB_HELM_SHARD_IMAGE
        return textwrap.dedent("""\

    # ── Stage {stage_no}: Apply via Helm ────────────────────────────
    # issue 4477 (ADR-042): CONFIG_DIR is what deploys. `split-config` turns it into
    # immutable ConfigMap shards and a values file naming them; `apply-shards`
    # applies the shards; `apply` installs the chart, which mounts exactly the
    # names that file lists. `check-chart` asks the pinned chart whether it
    # mounts that list BEFORE any shard is written, so a refused chart leaves
    # nothing behind. Four jobs because no one image carries da-tools, kubectl
    # and helm. `apply-shards` is the one you start by hand; `apply` follows it.
    split-config:
      stage: apply
      image:
        name: $DA_TOOLS_IMAGE
        # ⛔ Load-bearing — see validate-config above (issue 1408).
        entrypoint: [""]
      rules:
        # Read-only (no cluster credentials), so not manual: on the default
        # branch it always shows whether CONFIG_DIR can ship.
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      script:
        - |
          err="$(mktemp)"
          set +e
          # DA_LANG=en: the too-old check below matches da-tools' English message.
          DA_LANG=en da-tools guard confd-split --config-dir "$CONFIG_DIR" --out-dir "{shard_out}" --namespace "$MONITORING_NS" 2>"$err"
          rc=$?
          set -e
          cat "$err" >&2
    {too_old}
          exit "$rc"
      artifacts:
        paths:
          - {shard_out}/
        expire_in: 1 week

    check-chart:
      stage: apply
      image:
        name: ${image_var}
        # ⛔ Load-bearing — see `apply` below.
        entrypoint: [""]
      # No cluster credentials: it only renders the chart.
      rules:
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      script:
        - |
    {chart_probe}

    apply-shards:
      stage: apply
      image:
        name: ${kubectl_var}
        # ⛔ Load-bearing — see `apply` below.
        entrypoint: [""]
      needs: [split-config, check-chart]
      environment:
        name: production
      rules:
        # ⛔ The `if:` is load-bearing, not decoration. A `rules:` entry with no
        # `if:` / `changes:` / `exists:` matches EVERY pipeline, so a bare
        # `- when: manual` attaches this job — which holds `environment:
        # production` and cluster-write credentials — to every push and every
        # merge request, including one opened by any Developer-role contributor
        # against code that was never merged and never passed validate. Pinning
        # it to the default branch is what removes that.
        #
        # ⛔ NOT parity with the GitHub sibling, and it would be wrong to read it
        # that way: `workflow_dispatch` gates the EVENT, not the ref. Whoever
        # dispatches picks the branch in the Run-workflow dialog, so the GitHub
        # `apply` is still dispatchable from an unmerged branch while this one is
        # not. Closing that gap needs `github.ref` in the job's `if:`, which the
        # reachability evaluator cannot parse today — tracked as a stated
        # boundary rather than half-done here. Held by the trigger-scope
        # assertion in tests/ops/test_generated_ci_artifacts.py.
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
          when: manual
      script:
        # Server-side: the shards carry up to 512 KiB, past the 256 KiB a
        # client-side apply can copy into its annotation.
        - kubectl apply --server-side --force-conflicts --dry-run=server -f "{shard_out}/configmaps.yaml"
        - kubectl apply --server-side --force-conflicts -f "{shard_out}/configmaps.yaml"

    apply:
      stage: apply
      image:
        name: ${image_var}
        # ⛔ Load-bearing, not boilerplate. GitLab runs `script:` through a shell
        # INSIDE this image, so an image whose ENTRYPOINT is the tool itself
        # (alpine/helm is `ENTRYPOINT ["helm"]`) turns that shell invocation into
        # arguments to the tool and the job dies before the first script line.
        # Harmless for images that already start a shell.
        entrypoint: [""]
      # Runs once `apply-shards` has: the values file lists the shards it
      # applied, and a pod waits for a listed ConfigMap until it exists.
      needs: [split-config, apply-shards]
      environment:
        name: production
      rules:
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      script:
        # The second -f lists the shards (`thresholdConfig.configMaps`); the
        # first carries your other chart values and no tenant config.
        - |
          helm upgrade --install threshold-exporter \\
            {chart} --version {chart_version} \\
            -f "{helm_values}" \\
            -f "{shard_out}/values.yaml" \\
            -n $MONITORING_NS \\
            --wait --timeout 5m
    """).format(namespace=namespace, image_var=image_var,
                  kubectl_var=kubectl_var,
                  stage_no=stage_no,
                  chart=THRESHOLD_EXPORTER_CHART,
                  chart_version=THRESHOLD_EXPORTER_CHART_VERSION,
                  helm_values=_offset_path(
                      offset, _HELM_VALUES_REL.as_posix()),
                  shard_out=_SHARD_OUT_REL,
                  too_old='\n'.join(' ' * 6 + line for line in
                                     _split_too_old_lines('ERROR: ')),
                  chart_probe=_chart_probe_lines(' ' * 6, github=False))

    else:
        # ⛔ Same refusal as the GitHub sibling, and the two must stay in step:
        # `_gitlab_apply_image` raises for the same input, so an unknown method
        # cannot reach a rendered job through either door.
        raise ValueError(
            f'unknown --deploy method {deploy_method!r}: no GitLab apply stage '
            f'is defined for it. Adding a deploy method means adding a branch '
            f'here, in _build_github_apply_stage, and in _GITLAB_APPLY_IMAGES.')


# ── Where each CI artifact lands (SSOT for run_init / _preview_files /
# ── _print_summary) ──────────────────────────────────────────────────────
#
# ⛔ These used to be three hand-copied literals: `run_init` wrote them,
# `_preview_files` re-spelled them for the dry run, and `_print_summary` said
# nothing about them at all. A path typo in one of the first two is a dry run
# that lies; naming them once removes that whole class.
_GH_WORKFLOW_REL = Path('.github') / 'workflows' / 'dynamic-alerting.yaml'
_GL_PIPELINE_REL = Path('.gitlab-ci.d') / 'dynamic-alerting.yml'

# ⛔ Named here rather than spelled in three places, for the same reason the CI
# paths are: BOTH apply stages already hard-code this path in their `helm
# upgrade -f` line, `_preview_files` has to promise it, and `run_init` has to
# write it. Issue 1454 B was the gap between the first of those and the other
# two. `--deploy helm` only.
_HELM_VALUES_REL = Path('environments') / 'prod' / 'values.yaml'

# ⛔ #1357. GitLab auto-loads exactly ONE path per project — the repository
# root `.gitlab-ci.yml`. Everything else, including our
# `.gitlab-ci.d/dynamic-alerting.yml`, is inert until something `include:`s it.
# We therefore emit a root shell whose whole body is that include. The pipeline
# itself stays where it was: keeping it out of the root file is what lets a
# customer who already has a root pipeline paste ONE line instead of merging
# two documents.
_GL_ROOT_SHELL_REL = Path('.gitlab-ci.yml')

# ⛔ The GitLab pipeline's stage list.
#
# The root shell's hand-editing note — which ships into the customer's repo
# and tells them which `stage:` values their own jobs may use — is DERIVED
# from this tuple. It previously retyped the list, and when #1358 removed the
# `generate` stage the note went on naming it; a customer following it gets a
# pipeline GitLab refuses to build, so nothing runs, validation included.
#
# ⚠️ Stated precisely, because the honest scope is narrower than "SSOT": the
# pipeline template still carries its own literal `stages:` block and each
# job its own literal `stage:` — `textwrap.dedent` runs before `.format()`,
# so a multi-line placeholder at column 0 flattens the whole template. What
# ties them is a TEST
# (`test_root_shell_only_names_stages_the_pipeline_declares`), not a
# derivation. That is a tripwire, not an invariant: it
# catches drift, it does not prevent it.
_GL_STAGES = ('validate', 'generate', 'apply')

# The exact wiring the customer must have, in the two SHAPES it is needed.
#
# ⛔ These are not interchangeable, and printing the wrong one is destructive.
# `include:` is a top-level mapping key: pasting the whole block into a root
# file that ALREADY has an `include:` produces a duplicate key, and YAML keeps
# exactly one of them — so the customer's own includes (SAST, security
# templates, their `.gitlab-ci.d/` split) silently vanish because they did
# what we told them to. When their file already has the key, the thing to
# hand them is the list ITEM to append underneath it.
# ⛔ There is deliberately NO paste-ready "just this line" fragment any more.
#
# Three independent reviews found three different ways one destroys a
# customer's root pipeline, and they share a root cause: a fragment carries
# indentation and block/flow style, and we control neither.
#   * `include:` as a scalar, a single mapping, or empty — a block item
#     underneath any of them is a syntax error.
#   * `include: ['a.yml']` (flow) or `include: *anchor` (alias) — both parse
#     to a Python list, so a type check calls them safe, yet the value is on
#     the key's own line and a block item under it is the same syntax error.
#   * a genuine block list indented 0 or 4 spaces — our fixed 2-space item
#     does not join it.
# In every case the customer follows our instruction and their ENTIRE
# pipeline stops loading — strictly worse than the #1357 bug we set out to
# fix, which only left OUR pipeline inert.
#
# So for any file we did not write we show the END STATE and let the customer
# fit it to their own document. It is a sentence more to read and it cannot
# be wrong.
def _gl_block_for(want: str) -> str:
    """A ready-made `include:` block wiring in `want`."""
    return f"include:\n  - local: {want}\n"


def _gl_example_for(want: str) -> str:
    """The end-state example for `want` — never a paste-ready fragment."""
    return ("include:\n"
            "  - <keep your existing entries here>\n"
            f"  - local: {want}\n")


# ⛔ Derived from the helpers, never re-spelled. Both constants and both
# helpers render wiring for the SAME repository — the root branch returns the
# constants while the subdirectory branch calls the helpers — so a literal copy
# that drifts by one space makes the two paths print different instructions for
# the same file, and only one of them would be pasteable. Defining them from
# the helpers makes that drift unrepresentable rather than merely discouraged.
_GL_INCLUDE_SNIPPET = _gl_block_for(_GL_PIPELINE_REL.as_posix())
_GL_WIRING_EXAMPLE = _gl_example_for(_GL_PIPELINE_REL.as_posix())


# Root-shell outcomes. "There is already a root file" is not one case but
# four, because the sentence we print and the snippet we hand over both
# depend on what is in it — and one of those sentences is an all-clear.
_GL_ROOT_CREATE = 'create'            # no root file — we write the shell
_GL_ROOT_ALREADY_WIRED = 'wired'      # their root file already includes ours
_GL_ROOT_NEEDS_INCLUDE = 'needs-include'  # their root file, no `include:` key
_GL_ROOT_NEEDS_APPEND = 'needs-append'    # `include:` is a LIST — append an item
_GL_ROOT_NEEDS_CONVERT = 'needs-convert'  # `include:` exists but is NOT a list
_GL_ROOT_UNPARSEABLE = 'unparseable'      # their root file did not parse
# #4111: their root file repeats a key in one mapping. Its own state, never
# UNPARSEABLE or a NEEDS_* one: those hand over a wiring snippet, and on a
# file GitLab reads with the last of a repeated key winning, any verdict on
# `include:` is a verdict on a block GitLab may never see.
_GL_ROOT_DUPLICATE_KEY = 'duplicate-key'


def _gitlab_include_path(raw: str) -> str:
    """Normalise a `local:` include path the way GitLab itself does.

    ⛔ GitLab strips leading slashes (`Gitlab::Utils.remove_leading_slashes`),
    and every `include:local` example in its documentation uses one — so
    `/.gitlab-ci.d/dynamic-alerting.yml` and `.gitlab-ci.d/dynamic-alerting.yml`
    are the SAME file to GitLab. Comparing the raw strings made a correctly
    wired repo read as unwired, and we then asked for a second include of the
    file it already loads.
    """
    return raw.lstrip('/').removeprefix('./')


def _gitlab_declared_includes(doc: object) -> list[str]:
    """Local include paths declared by a parsed `.gitlab-ci.yml`.

    `include:` accepts a bare string, a single mapping, or a list of either,
    so all three shapes are normalised here rather than at each call site.
    """
    raw = doc.get('include') if isinstance(doc, dict) else None
    if raw is None:
        return []
    entries = raw if isinstance(raw, list) else [raw]
    found: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            found.append(_gitlab_include_path(entry))
        elif isinstance(entry, dict) and isinstance(entry.get('local'), str):
            found.append(_gitlab_include_path(entry['local']))
    return found


def _enclosing_repo_root(output_dir: str) -> Optional[Path]:
    """The git work-tree root above `output_dir`, if it is not `output_dir`.

    ⛔ Every claim this tool makes about GitLab wiring is really a claim about
    the REPOSITORY root, because that is the only path GitLab auto-loads —
    but the whole five-state classification reads `--output-dir`. Those are
    the same directory only when the customer runs it at the top of their
    repo. `-o` defaults to `.` and its help calls it the "output root", while
    sibling scaffolders in this same family default to a subdirectory, so
    `-o alerting/` is a trained habit rather than an exotic case.

    Run that way, the tool writes an inert `.gitlab-ci.yml` one level down,
    never reads the real root file, and prints "GitLab wiring done" — #1357
    re-created and then certified, which is precisely the outcome
    `_gitlab_root_shell_status` exists to prevent. Returning the enclosing
    root lets the caller downgrade the claim instead of asserting it.
    """
    try:
        here = Path(output_dir).resolve()
    except OSError:
        return None
    for candidate in (here, *here.parents):
        if (candidate / '.git').exists():
            return None if candidate == here else candidate
    return None


# Top-level directories this generator creates in the customer's repo. Used to
# recognise a root-relative path INSIDE a shell body, where no key names it.
_GENERATED_TREES = ('conf.d', 'rule-packs', 'kustomize', 'environments')

# Keys whose values BOTH platforms resolve from the repository root, never
# from the CI file's own directory.
#   GitLab — "Paths are relative to the project directory (`$CI_PROJECT_DIR`)"
#            for both `rules:changes` and `rules:exists`.
#   GitHub — `on.<event>.paths` globs are matched against repository-relative
#            changed-file paths.
# `CONFIG_DIR` joins them because the job scripts run from the checkout root.
_ROOT_RELATIVE_CI_KEYS = ('paths', 'changes', 'exists', 'CONFIG_DIR')


def _tree_prefixes(offset: str) -> tuple[str, ...]:
    """Prefixes that mark a bare token inside a shell body as a repo path.

    ⛔ Both forms, deliberately: the offset-prefixed spelling (what a
    subdirectory install now emits) AND the bare one. Recognising only the
    offset form would make a leftover root-relative path invisible to the
    extractor, and the summary's check would then report "nothing left to fix"
    because it could not SEE the thing that is broken — the failure mode issue
    1454 C exists to remove, reappearing one level up.
    """
    if not offset:
        return _GENERATED_TREES
    return _GENERATED_TREES + tuple(
        _offset_path(offset, tree) for tree in _GENERATED_TREES)


def _root_relative_ci_paths(path: Path, offset: str = '') -> list[str]:
    """Every repo-root-relative path a generated CI file resolves.

    TWO sources, because the structured keys are only half of it:
      * `paths` / `changes` / `exists` / `CONFIG_DIR` — the platform resolves
        these from the repository root by definition;
      * bare paths inside `script:` / `run:` bodies — `kustomize build
        kustomize/overlays/prod`, `helm … -f environments/prod/values.yaml`.
        The job's working directory is the checkout root, so these are
        root-relative too, and NOTHING names them as paths.

    ⛔ The first version walked the four keys only, while its docstring and the
    summary step that consumes it both claimed the list was everything left to
    fix. A customer who prefixed exactly what was printed got jobs that finally
    ran and an apply step that died on a path never mentioned.

    ⛔ Derived from the file we just wrote, never a hand-kept list. The
    generated pipelines are authored for an install AT the repository root:
    their path filters and `CONFIG_DIR` name repo-root trees — `conf.d/**`
    plus whatever else this invocation's `--deploy` / `--config-source` puts in
    the filter (`_ci_trigger_trees`); enumerating them here would be a fourth
    hand-kept copy of a list that is now derived. Written into `-o alerting/`
    and then wired up exactly as this tool instructs, every one of those
    resolves against the repository root and matches nothing — no job is ever created, so the repo goes
    permanently green having validated nothing. That is #1357's outcome
    reached by obeying our own remedy, which is why the remedy has to say it.

    Walking the parsed document (rather than listing keys per platform) means
    a job added later cannot quietly acquire a filter this warning omits.
    """
    try:
        doc = strict_safe_load(path.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError):
        return []
    found: list[str] = []

    def _collect(value) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, list):
            for item in value:
                _collect(item)
        elif isinstance(value, dict):
            # `changes:` also takes the long form {paths: [...], compare_to: …}
            _collect(value.get('paths'))

    def _walk(node) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                # ⛔ `artifacts:` names files the job's OWN script wrote, from
                # its working directory (the checkout root) — `.output/…`
                # scratch output, not a tree in the customer's repository. It
                # is root-relative on both sides of the write, so it is right
                # at any install offset; prefixing it would point the upload
                # at a directory nothing writes to.
                if key == 'artifacts':
                    continue
                if key in _ROOT_RELATIVE_CI_KEYS:
                    _collect(value)
                else:
                    _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    def _walk_scripts(node) -> None:
        """Bare `<tree>/...` tokens inside shell bodies."""
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ('script', 'run', 'before_script', 'after_script'):
                    body = value if isinstance(value, list) else [value]
                    for chunk in body:
                        if not isinstance(chunk, str):
                            continue
                        # ⚠️ A `run: |` block scalar carries the step's shell
                        # COMMENTS inside the string, and those comments are
                        # prose about paths. Tokenising them yielded entries
                        # like `conf.d/_defaults.yaml.` and ``conf.d/` `` —
                        # the customer would try to prefix a sentence.
                        for line in chunk.splitlines():
                            for tok in (line.replace('"', ' ')
                                            .replace("'", ' ').split()):
                                if tok.startswith('#'):
                                    break
                                tok = tok.strip(',;()`.')
                                if tok.startswith(_tree_prefixes(offset)) \
                                        and '/' in tok:
                                    found.append(tok)
                else:
                    _walk_scripts(value)
        elif isinstance(node, list):
            for item in node:
                _walk_scripts(item)

    _walk(doc)
    _walk_scripts(doc)
    return sorted(dict.fromkeys(found))


def _precommit_root_relative_paths(path: Path) -> list[str]:
    """Repo-root-relative paths the generated pre-commit snippet resolves.

    ⛔ This artifact exists in this function because it was MISSING from the
    subdirectory summary (issue 1454 C, and the comment on that issue found
    it). The old step enumerated "the CI files", so a customer who prefixed
    every path it printed got working CI and a commit-time hook that stayed
    `Skipped` forever at rc 0 — the same "green having validated nothing"
    shape, one layer left of CI.

    Two faces, and they resolve from different roots:
      * `files:` is a regex matched against repository-root-relative paths, so
        the anchored literal prefix is the repo path;
      * `--config-dir` is /src-relative, because `language: docker_image` makes
        pre-commit mount the repo root at `/src`
        (`_PRECOMMIT_REPO_MOUNT`). Stripping that mount turns it back into a
        repo path, which is the only form comparable with the other face.

    ⚠️ The regex reader handles the one shape this generator emits — `^<literal
    prefix>/` with `re.escape`-style backslashes — and returns nothing for
    anything else rather than guessing. A future `files:` this cannot read is
    reported as "no paths", so the caller sees nothing to fix; that is the
    fail-open direction, and it is why the shape is also pinned by a test
    against the generator's own output rather than left to this reader alone.
    """
    try:
        doc = strict_safe_load(path.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError):
        return []
    found: list[str] = []
    for repo_entry in (doc or {}).get('repos') or []:
        for hook in (repo_entry or {}).get('hooks') or []:
            regex = str((hook or {}).get('files') or '')
            # The LITERAL run after `^`, up to the first regex metacharacter.
            # `\.` counts as a literal dot (that is how `conf.d` is spelled
            # once `re.escape` has been through it), and a bare `.` ends the
            # run. An earlier version stopped at the first `/` instead and
            # reported `alerting` for `^alerting/conf\.d/...` — the offset
            # itself, which is always prefixed and therefore always looked
            # clean. A reader that cannot fail is not a check.
            match = re.match(r'^\^((?:[^\\.*+?()\[\]{}|^$]|\\.)+)', regex)
            if match:
                literal = re.sub(r'\\(.)', r'\1', match.group(1))
                if '/' in literal:
                    found.append(literal.rstrip('/'))
            entry = str((hook or {}).get('entry') or '')
            tokens = entry.split()
            for i, token in enumerate(tokens):
                if token == '--config-dir' and i + 1 < len(tokens):
                    value = tokens[i + 1]
                    mount = f'{_PRECOMMIT_REPO_MOUNT}/'
                    if value.startswith(mount):
                        found.append(value[len(mount):])
    return sorted(dict.fromkeys(found))


def _gitlab_root_includes(repo_root: Path, output_dir: Path) -> bool:
    """Does the REPOSITORY-root pipeline already include our subdir pipeline?

    Only meaningful when `output_dir` is below `repo_root`. Everything else
    in this module reads `<output_dir>/.gitlab-ci.yml`; this is the one place
    that has to look at the real root, because that is the file GitLab reads
    and the one the subdirectory warning talks about.
    """
    root_ci = repo_root / _GL_ROOT_SHELL_REL
    try:
        body = root_ci.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return False
    try:
        # #4111: strict. A file that repeats a key is not "wired" whichever
        # copy carries the include; `_classify_root_file` names the key.
        doc = strict_safe_load(body)
    except yaml.YAMLError:
        return False
    try:
        want = (output_dir.relative_to(repo_root) / _GL_PIPELINE_REL).as_posix()
    except ValueError:
        return False
    return want in _gitlab_declared_includes(doc)


def _gitlab_root_shell_status(output_dir: str) -> str:
    """Decide what to do about the repository-root `.gitlab-ci.yml`.

    ⛔ Existence check, not a `--force` check. `--force` means "rewrite the
    files this tool generated"; a root `.gitlab-ci.yml` in a customer repo is
    usually not one of ours — it is their entire pipeline. Overwriting it would
    delete every job they run, and appending to it would edit a document whose
    structure we have not parsed. So we never touch an existing one.

    ⛔ The wired/not-wired split PARSES the document; it used to be a substring
    test on the include path. That test was justified as costing "a missing
    reminder, never a modified file", which was wrong in the one direction
    that matters: a root file merely MENTIONING the path in a comment read as
    wired, and the wired branch does not stay silent — it prints "nothing to
    do" and the closing line reverts to "GitLab CI will automatically validate
    your config". A false positive is therefore an affirmative all-clear on a
    pipeline GitLab never loads, i.e. #1357 re-created and then certified. The
    tool also refuses to rewrite an existing root file under `--force`, so
    there is no in-tool route back from that lie.

    ⚠️ `is_symlink()` is checked alongside `exists()`: `exists()` follows
    symlinks, so a DANGLING symlink at the root path reads as "no file here"
    and the writer then follows it, planting our shell outside `--output-dir`
    entirely. Every other generated file follows symlinks too, but this is the
    one existence check that exists to protect a customer-owned file, so it
    must fail closed.
    """
    return _classify_root_file(Path(output_dir) / _GL_ROOT_SHELL_REL,
                               _GL_PIPELINE_REL.as_posix())


def _classify_root_file(root: Path, want: str) -> str:
    """Classify ANY root pipeline against the include path we need in it.

    ⛔ Parameterised because there are two such files, not one. When
    `--output-dir` is below the repository root, the file the customer
    must edit is the REPO-ROOT one and the path it must carry is
    `<subdir>/.gitlab-ci.d/...`. That leg used to print an unconditional
    bare list item without inspecting anything — reintroducing, for the
    subdirectory case, the exact destructive fragment the rest of this
    module was rewritten twice to eliminate.
    """
    if not root.exists() and not root.is_symlink():
        return _GL_ROOT_CREATE
    try:
        body = root.read_text(encoding='utf-8', errors='replace')
    except OSError:
        # Unreadable, a directory, or a broken symlink. Hands off, and say so.
        return _GL_ROOT_UNPARSEABLE
    # ⛔ The strict safe reading (#4111), deliberately, even though it costs us
    # a case. A stranger's
    # pipeline may use GitLab's own tags (`!reference` is ordinary), and
    # SafeLoader raises on an unknown tag — so such a file lands in
    # UNPARSEABLE and its owner is told to check the include rather than being
    # told "nothing to do". A tag-tolerant SafeLoader subclass would recover
    # that case, but it can only be installed through `yaml.load(...,
    # Loader=...)`, which the repo's SAST rule rejects because it cannot see
    # that the subclass is safe. Widening a security lint to win back a nicer
    # sentence is the wrong trade: every path out of here that is not
    # ALREADY_WIRED prints the wiring instructions, so the loss is one
    # redundant reminder, never a false all-clear.
    try:
        doc = strict_safe_load(body)
    except DuplicateKeyError:
        # ⛔ #4111: before the generic branch below, which would turn this
        # into NEEDS_APPEND (an `include:` line is there) or UNPARSEABLE and
        # hand over a snippet. GitLab keeps the LAST of a repeated key, so the
        # file it runs is not the file the customer reads top to bottom: they
        # must fix it first (`_gl_duplicate_key_text` names the key and line).
        # The duplicate check runs on the composed tree, before any tag is
        # constructed, so a file that also uses `!reference` lands here too.
        return _GL_ROOT_DUPLICATE_KEY
    except yaml.YAMLError:
        # ⛔ Do not fall through to the block-shaped snippet. `!reference` is
        # the ordinary route into this branch, and a pipeline sophisticated
        # enough to use it almost certainly already has an `include:` — the
        # exact repo for which a second `include:` key silently deletes the
        # customer's own entries. We cannot parse, but we can still see
        # whether the key is there, so the shape decision is made on a line
        # scan rather than on a guess.
        return (_GL_ROOT_NEEDS_APPEND if _GL_INCLUDE_KEY_RE.search(body)
                else _GL_ROOT_UNPARSEABLE)
    includes = _gitlab_declared_includes(doc)
    if want in includes:
        return _GL_ROOT_ALREADY_WIRED
    if not (isinstance(doc, dict) and 'include' in doc):
        # ⛔ POST-CONDITION, not a premise. The carve-out for "no `include:`
        # key" was justified as "adding a brand-new top-level key at the end
        # of a document is the one edit whose correctness does not depend on
        # the rest of the file's style". That is false for at least two
        # shapes GitLab accepts: a document closed with `...`, and a
        # JSON/flow-style root (what jsonnet, CUE and `json.dumps` pipelines
        # commit). Appending a block mapping to either is a parse error that
        # takes the customer's whole pipeline down.
        #
        # So do not reason about style — apply the edit and check. Anything
        # the ready-made block would break falls back to the worked example,
        # which asks the customer to fit it to their own document.
        # ⚠️ This validates ONE paste position — append at EOF — so the
        # instruction that unlocks it must name that position. GitLab's own
        # docs put `include:` at the TOP of the file, and for a document that
        # opens with `---` a top paste is a parse error while an EOF append
        # is fine. The message says "at the end" for this reason.
        try:
            pasted = strict_safe_load(body + '\n' + _gl_block_for(want))
        except yaml.YAMLError:
            return _GL_ROOT_NEEDS_CONVERT
        if not (isinstance(pasted, dict)
                and want in _gitlab_declared_includes(pasted)):
            return _GL_ROOT_NEEDS_CONVERT
        return _GL_ROOT_NEEDS_INCLUDE
    # ⛔ LIST-ness, not mere presence. `include:` also accepts a bare string
    # (`include: 'a.yml'`) and a single mapping (`include:\n  template: …`),
    # both documented GitLab forms. Telling the owner of one of those to
    # "append this list item under your existing include:" produces a block
    # sequence under a scalar or a mapping — a YAML syntax error that stops
    # their ENTIRE root pipeline from loading, not just ours. Measured: the
    # bare-string, single-mapping and empty-`[]` shapes all fail to parse
    # after following that instruction; only the true list survives.
    return (_GL_ROOT_NEEDS_APPEND if isinstance(doc['include'], list)
            and doc['include'] else _GL_ROOT_NEEDS_CONVERT)


# A top-level `include:` key, seen without parsing. Used only when the
# document did not parse — enough to choose a snippet SHAPE, never enough to
# claim the pipeline is wired.
_GL_INCLUDE_KEY_RE = re.compile(r'^include\s*:', re.MULTILINE)


def _duplicate_key_in(path: Path) -> Optional[DuplicateKeyError]:
    """The repeated key in *path* as the strict reading reports it, or None
    (no file, unreadable, no duplicate, or another parse error)."""
    try:
        strict_safe_load(path.read_text(encoding='utf-8', errors='replace'))
    except DuplicateKeyError as exc:
        return exc
    except (OSError, yaml.YAMLError):
        return None
    return None


def _duplicate_key_where(exc: Optional[DuplicateKeyError], is_zh: bool) -> str:
    """`repeats the key `k` at line N (first defined at line M)`.

    A key written as an alias carries the anchor's marks, not a line the key
    is on (`DuplicateKeyError.through_alias`), so no line is claimed then."""
    if exc is None:
        return '重複了某個鍵' if is_zh else 'repeats a key'
    if exc.through_alias or exc.problem_mark is None:
        return (f'重複了鍵 `{exc.key}`（以 alias 寫成，沒有可靠的行號）' if is_zh
                else f'repeats the key `{exc.key}` (written through an alias, '
                     f'so there is no reliable line)')
    line = exc.problem_mark.line + 1
    return (f'第 {line} 行重複了鍵 `{exc.key}`（第一次出現在第 {exc.first_line} 行）'
            if is_zh else
            f'repeats the key `{exc.key}` at line {line} (first defined at '
            f'line {exc.first_line})')


def _gl_duplicate_key_text(root: Path, is_zh: bool) -> str:
    """What to say about a root pipeline in `_GL_ROOT_DUPLICATE_KEY` (#4111).

    No snippet goes with it: every snippet is a statement about the file's
    `include:`, and with a repeated key the block GitLab runs is the last
    copy, not necessarily the one the customer would edit."""
    where = _duplicate_key_where(_duplicate_key_in(root), is_zh)
    name = _GL_ROOT_SHELL_REL.as_posix()
    if is_zh:
        return (f"你的 repo 根目錄 {name} {where} — 未修改。YAML 不允許同一個 "
                f"mapping 裡有重複的鍵；GitLab 讀它時會靜默只取最後一個，前面"
                f"那段設定等於不存在。init 不替你猜哪一段才對，所以這次無法判斷 "
                f"include 該怎麼接：請先刪掉或合併重複的鍵，再重跑 init。")
    return (f"Your repo's root {name} {where} — left untouched. YAML does not "
            f"allow a key twice in one mapping, and GitLab silently keeps only "
            f"the last one, so the earlier block is ignored. init will not "
            f"guess which one you meant, so it cannot tell how the include "
            f"should be wired: remove or merge the duplicate key, then re-run "
            f"init.")


def _gitlab_root_snippet_for(status: str) -> str:
    """What to show for a given root-file status.

    Only NEEDS_INCLUDE gets a paste-ready block, and only because
    `_classify_root_file` reached that status by APPLYING the block and
    re-parsing — see the post-condition there. Every other state shows the end
    state instead — see `_GL_WIRING_EXAMPLE`.

    ⚠️ It is not "appending a top-level key is style-independent". That was the
    original justification and it is false for at least two shapes GitLab
    accepts (a `...` document-end marker, a JSON/flow root); restating it here
    is how someone returns NEEDS_INCLUDE from a path that never ran the check.
    """
    return (_GL_INCLUDE_SNIPPET if status == _GL_ROOT_NEEDS_INCLUDE
            else _GL_WIRING_EXAMPLE)


def _gitlab_root_shell_is_needed(output_dir: str) -> bool:
    """True when we may create the root `.gitlab-ci.yml` ourselves.

    ⛔ Also false when `output_dir` is BELOW the repository root. GitLab reads
    only the repo-root file, so a shell planted in a subdirectory is inert —
    and worse, its `local:` path is resolved from the repo root, so it is
    wrong the moment the customer does the obvious `git mv` to rescue it.
    Writing a file that is both unread and mis-pathed is not a partial fix;
    the summary tells them what to add at the root instead.
    """
    return (_gitlab_root_shell_status(output_dir) == _GL_ROOT_CREATE
            and _enclosing_repo_root(output_dir) is None)


def _gen_gitlab_root_shell() -> str:
    """Generate the root `.gitlab-ci.yml` whose only job is to be found."""
    return textwrap.dedent("""\
    # Dynamic Alerting CI/CD — root pipeline shell
    # Generated by: da-tools init
    # Docs: https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/
    #
    # GitLab auto-loads a pipeline from THIS path only — the repository root
    # `.gitlab-ci.yml`. The real pipeline (stages, jobs, variables) lives in
    # the included file; this shell exists so that GitLab finds it.
    #
    # Safe to hand-edit — keep the `local:` line, or the Dynamic Alerting
    # pipeline stops running. Add further `include:` entries as list items
    # under the existing key (a second `include:` key would replace this one).
    #
    # `stages:` and `variables:` come from the included file, so do not
    # restate them here: a `stages:` in THIS file overrides the included one
    # and breaks every generated job. For the same reason, a job you add here
    # needs an explicit `stage:` drawn from that list ({stage_names}) —
    # without one it defaults to `test`, which is not a declared stage, and
    # the whole pipeline fails to build.

    {include_snippet}""").format(
        include_snippet=_GL_INCLUDE_SNIPPET,
        stage_names=", ".join(_GL_STAGES),
    )


def _gen_gitlab_ci(
    namespace: str,
    da_tools_image: str,
    deploy_method: str,
    *,
    offset: str = '',
) -> str:
    """Generate GitLab CI pipeline for Dynamic Alerting CI/CD.

    Same `_ci_trigger_trees` call as `_gen_github_actions`, so the two legs
    cannot name different trees.

    `offset` (issue 1454 C) prefixes every repo-root-relative path in the
    output. GitLab's own docs say it of both keys this file gates on: "Paths
    are relative to the project directory (`$CI_PROJECT_DIR`)" — for
    `rules:changes` AND `rules:exists` — so a subdirectory install without the
    prefix creates no job and the merge request is green having validated
    nothing.
    """
    apply_stage = _build_gitlab_apply_stage(deploy_method, namespace, offset)
    apply_image_var, apply_image_ref = _gitlab_apply_image(deploy_method)
    # ⛔ Eight spaces: this template's common margin is 4, so `validate-config:`
    # lands at column 0 after `dedent`, `rules:` at 2, `- changes:` at 4 and its
    # list items at 8. ⛔ `/**/*`, not `/**`, and the reason is recursion rather
    # than emptiness: GitLab matches `rules:changes` with Ruby's `File.fnmatch?`
    # under `FNM_PATHNAME`, where only a `**/` segment recurses. Measured on
    # ruby 3.3.6 with GitLab's three flags: `conf.d/**` DOES match
    # `conf.d/db-a.yaml` (so the bare form is not inert — an earlier version of
    # this comment claimed it matched no file, which is wrong), but it does NOT
    # match `conf.d/nested/x.yaml`. A tenant tree with any subdirectory would
    # therefore be half-watched. The spelling differs per platform — GitHub's
    # `**` crosses `/` and GitLab's does not — while the tree set does not.
    trigger_changes = _ci_trigger_paths_block(
        _ci_trigger_trees(deploy_method),
        suffix='/**/*', indent=' ' * 8, offset=offset,
        files=_ci_trigger_files(deploy_method),
    )

    return textwrap.dedent("""\
    # Dynamic Alerting CI/CD Pipeline (GitLab CI)
    # Generated by: da-tools init
    # Docs: https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/
    #
    # Three stages: validate → generate (blast radius, merge requests only) → apply

    stages:
      - validate
      - generate
      - apply

    variables:
      DA_TOOLS_IMAGE: {da_tools_image}
      # Apply-stage runner image. Pinned to a version tag we verified resolves;
      # override it here (not in the job) to track your own cluster / Helm line.
      {apply_image_var}: {apply_image_ref}{shard_image_line}
      CONFIG_DIR: {config_dir}{monitoring_ns_var}

    # ── Stage 1: Validate ────────────────────────────────────
    validate-config:
      stage: validate
      image:
        name: $DA_TOOLS_IMAGE
        # ⛔ Load-bearing, not boilerplate. GitLab runs `script:` through a shell
        # INSIDE this image, so an image whose ENTRYPOINT is the tool itself
        # (da-tools is `ENTRYPOINT ["python3", "/opt/da-tools/entrypoint.py"]`)
        # turns that shell invocation into arguments to the tool and the job dies
        # before the first script line. Harmless for images that already start a
        # shell. (issue 1408 — the apply stage below carried this from the start; the
        # three da-tools jobs were emitted as a bare scalar and did not.)
        entrypoint: [""]
      rules:
        # ⛔ The same tree set as the GitHub leg's `on.paths`, rendered from the
        # one SSOT (`_ci_trigger_trees`) in GitLab's own `**/*` spelling. The
        # two legs used to be hand-written and had drifted: GitHub listed
        # `kustomize/**` under every `--deploy`, this leg listed it under none,
        # and NEITHER listed `environments/**` while the helm apply stage below
        # reads `environments/prod/values.yaml` (issue 1473). An edit that
        # matches nothing here creates no job, and a merge request with no jobs
        # is green — so a missing entry is invisible, not loud.
        - changes:
    {trigger_changes}
      script:
        - |
    {policy_prelude}
          da-tools validate-config --config-dir $CONFIG_DIR "$@"{split_check_line}

    lint-custom-rules:
      stage: validate
      image:
        name: $DA_TOOLS_IMAGE
        # ⛔ Load-bearing, not boilerplate — see validate-config above (issue 1408).
        entrypoint: [""]
      rules:
        # ⛔ `exists:` takes FILE globs. It used to say `rule-packs/custom/`
        # — a bare directory with a trailing slash — and GitLab resolves that
        # form with a `bsearch` over the sorted worktree path list, i.e. a
        # binary search against a predicate that is not monotonic. Whether it
        # finds the directory then depends on where the search happens to
        # land: with the bare generated layout it hits, and adding any tree
        # that sorts after `rule-packs/` makes it miss. A missed `exists:` is
        # ANDed with `changes:`, so the job is simply never created — no
        # error, no red, just a governance gate that quietly is not there.
        # A pattern glob is matched with fnmatch over every path instead.
        - changes:
            - {custom_rules_glob}
          exists:
            - {custom_rules_glob}
      # ⛔ NO `allow_failure:`. `da-tools lint --ci` exits non-zero on ERROR
      # only (lint_custom_rules.py: `if args.ci and errors`), and its ERRORs are
      # the governance deny-list on tenant-authored raw PromQL — denied
      # functions, results that drop tenant, and missing required labels, the last of
      # which is what four-layer routing keys on. WARN-level naming nits do not
      # affect the exit code at all, so the tool has already made the
      # severity call and `allow_failure` was overriding it.
      #
      # The GitHub artifact runs the identical check as a step inside `validate`
      # with no exemption, and this platform gates ITSELF on the same script
      # (ci.yml + validate.yaml, both `--ci`, neither `continue-on-error`).
      # Swallowing it here made one leg of a pair, and the customer's own repo,
      # weaker than the platform holds itself to.
      script:
        - da-tools lint "{rule_packs_custom}/" --ci

    # ── Stage 2: Blast radius (merge requests only) ─────────
    blast-radius:
      stage: generate
      image:
        name: $DA_TOOLS_IMAGE
        # ⛔ Load-bearing, not boilerplate — see validate-config above (issue 1408).
        entrypoint: [""]
      # ⛔ NO dependency on the validate stage, deliberately: the custom-rule
      # lint has no causal relationship to the tenant-config blast radius, and
      # letting a lint ERROR anywhere under rule-packs/ skip this job would take
      # the report away from every merge request until somebody fixed it. The
      # GitHub artifact's `generate` job has no `needs:` for the same reason.
      needs: []
      rules:
        # Merge-request pipelines only: the baseline is the merge request's
        # base commit, and a branch pipeline has none. Same trees as
        # validate-config above.
        - if: $CI_PIPELINE_SOURCE == "merge_request_event"
          changes:
    {trigger_changes}
      variables:
        # ⛔ Load-bearing. GitLab's default clone depth for a new project is 20,
        # so on any longer merge request the base commit is not in the clone
        # and the lookup below (correctly) fails the job on a repository where
        # nothing is wrong. "0" disables shallow cloning for this job only.
        # Same value and reason as the GitHub artifact's `fetch-depth: 0`.
        GIT_DEPTH: "0"
      script:
        # ⛔ Images before issue 1444 carry no `git` at all. Without this check
        # the first lookup below fails with a bare `git: not found`, which
        # reads like a broken repository instead of an outdated image pin.
        - |
          if ! command -v git >/dev/null 2>&1; then
            echo "ERROR: this job needs git inside the da-tools image ($DA_TOOLS_IMAGE), and that image has none. da-tools images published before issue 1444 do not carry git; pin a newer da-tools release in DA_TOOLS_IMAGE." >&2
            exit 1
          fi
        # ⛔ The image runs as a non-root user while the runner checked the
        # repository out as another one, and git refuses to read a repository
        # owned by someone else ("detected dubious ownership", exit 128). The
        # image's HOME is /nonexistent, so `git config --global` cannot record
        # the exception; configuration through the environment can.
        - export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$CI_PROJECT_DIR"
        - |
          : "${{CI_MERGE_REQUEST_DIFF_BASE_SHA:?not a merge request pipeline, so there is no base commit to compare against}}"
          base_sha="$CI_MERGE_REQUEST_DIFF_BASE_SHA"
          # Trailing slash matters: `git ls-tree -- conf.d/` lists the
          # directory's CHILDREN, while `-- conf.d` returns the entry itself.
          config_dir="${{CONFIG_DIR%/}}"
          # Checked FIRST: comparing against a head directory that does not
          # exist yields a report that says "no changes" forever.
          if [ ! -d "$config_dir" ]; then
            echo "ERROR: CONFIG_DIR is set to '$CONFIG_DIR', which does not exist in this merge request's head commit. Either CONFIG_DIR does not match where this repository keeps its tenant config, or this merge request removed that directory. Refusing to compare against a directory that is not there." >&2
            exit 1
          fi
          scratch="$(mktemp -d)"
          mkdir -p .output/base/"$config_dir"
          # Two DIFFERENT conditions, told apart by two lookups instead of one
          # `||` chain:
          #   (a) the base commit is absent from the clone -> a fault; the
          #       comparison is impossible and must not be faked.
          #   (b) the base commit is present but carried no config directory
          #       yet -> a genuine first import, where "every tenant is new" is
          #       the correct answer.
          # ⛔ Asked FIRST and with stderr left alone. The lookup below
          # silences git (a missing object is an expected answer there), so a
          # checkout git refuses to read at all — "dubious ownership" when the
          # safe.directory export above does not match — would otherwise be
          # reported as "base commit not in this clone" and send the reader
          # to the clone depth. Measured in a busybox image as a non-root user.
          if ! git rev-parse --git-dir >/dev/null; then
            echo "ERROR: git cannot read the checkout in $(pwd); the line above is git's own reason. If it says 'dubious ownership', the safe.directory export at the top of this job does not match this directory." >&2
            exit 1
          fi
          if ! git cat-file -e "$base_sha" 2>/dev/null; then
            echo "ERROR: base commit $base_sha is not in this clone, so there is nothing to compare against. Two causes: the clone was narrowed (this job sets GIT_DEPTH to 0; check that a project or runner setting does not override it), or the target branch was rewritten and that commit no longer exists." >&2
            exit 1
          fi
          # Read the entry from its PARENT tree, so a submodule reads as
          # "commit" instead of failing like a missing directory.
          git ls-tree "$base_sha" -- "$config_dir" > "$scratch"/entry.txt
          kind=$(cut -d' ' -f2 "$scratch"/entry.txt)
          if [ -z "$kind" ]; then kind=missing; fi
          if [ "$kind" = tree ]; then
            # ⛔ Through a scratch index, NOT `git archive`: `export-ignore` in
            # .gitattributes makes `git archive` drop files while every command
            # reports success, and the diff then invents changes.
            GIT_INDEX_FILE="$scratch"/base.idx git read-tree "$base_sha:$config_dir"
            GIT_INDEX_FILE="$scratch"/base.idx git checkout-index -a -f --prefix=.output/base/"$config_dir"/
          elif [ "$kind" = missing ]; then
            echo "NOTE: $config_dir does not exist at $base_sha; treating this as the first import, so every tenant is reported as added"
          else
            echo "ERROR: $config_dir at $base_sha is a $kind, not a directory, so no baseline can be built from it. A kind of 'commit' means a submodule is mounted there; 'blob' means either a file has that name, or the path is a symlink. Reporting any of those as a first import would hide the fault." >&2
            exit 1
          fi
        - |
    {policy_prelude}
          da-tools generate-routes --config-dir "$CONFIG_DIR" --validate --strict "$@"
        # config-diff signals findings through its exit code: 0 = no config
        # change, 1 = changes detected (the ordinary answer on a merge request
        # that edits tenants), 2 and above = the run did not complete. A bare
        # call would fail this job on every merge request that changes a tenant.
        # It compares what each side RENDERS to (the values the exporter serves
        # and the Alertmanager configuration), so a platform default such as
        # conf.d/_defaults.yaml is reported for every tenant it reaches. A
        # changed `_`-prefixed file still exits 1 and is named under "Changed
        # Platform Files": a setting neither render reads is not compared.
        # Images up to v2.9.0 compared top-level tenant files only.
        # --at: schedules, silences and maintenance windows are read at the
        # base commit's time on both sides, so a re-run gives the same answer.
        # Passed only when this image's config-diff lists it: images up to
        # v2.9.0 reject it.
        - |
          at="$(git show -s --format=%cI "$CI_MERGE_REQUEST_DIFF_BASE_SHA")" || {{
            echo "ERROR: cannot read the time of base commit $CI_MERGE_REQUEST_DIFF_BASE_SHA from this clone" >&2
            exit 1
          }}
          at_args=""
          if da-tools config-diff --help 2>/dev/null | grep -q -- '--at'; then
            at_args="--at $at"
          fi
          set +e
          da-tools config-diff --old-dir .output/base/"${{CONFIG_DIR%/}}" --new-dir "$CONFIG_DIR" $at_args --format markdown > .output/blast-radius.md
          rc=$?
          set -e
          if [ "$rc" -gt 1 ]; then
            echo "ERROR: config-diff exited $rc (expected 0 or 1): a malformed config directory, or the tool itself failed" >&2
            exit "$rc"
          fi
          if [ ! -s .output/blast-radius.md ]; then
            echo "ERROR: config-diff exited $rc but produced an empty report; treating this as a failed run rather than publishing it" >&2
            exit 1
          fi
          cat .output/blast-radius.md
      # The report is published as an artifact linked from the merge request
      # (`expose_as`), and printed to the job log above. Default `when:
      # on_success` is deliberate: a failed run uploads NO report, so nothing
      # stale or half-written can be read as this merge request's answer —
      # the red job and its ERROR line are the answer.
      artifacts:
        expose_as: blast radius
        paths:
          - .output/blast-radius.md
        expire_in: 7 days
    {apply_stage}
    """).format(
        da_tools_image=da_tools_image,
        namespace=namespace,
        trigger_changes=trigger_changes,
        # issue 1454 C — same three values as the GitHub leg, in GitLab's own
        # spellings. `custom_rules_glob` is substituted TWICE (`changes:` and
        # `exists:`): one value, because a miss on `exists:` is ANDed with
        # `changes:` and makes the governance job simply not exist.
        config_dir=_offset_path(offset, 'conf.d'),
        rule_packs_custom=_offset_path(offset, 'rule-packs/custom'),
        custom_rules_glob=_offset_path(offset, 'rule-packs/custom/**/*'),
        apply_image_var=apply_image_var,
        apply_image_ref=apply_image_ref,
        # #4477: both deploys also run `apply-shards` (kubectl). Two
        # spaces: the column `variables:` entries land on after dedent.
        shard_image_line='\n  {}: {}'.format(*_GITLAB_HELM_SHARD_IMAGE),
        # Same rule as the GitHub leg: declare the knob only where a script
        # reads it. Both surviving branches read it (`kubectl rollout restart
        # -n`, `helm upgrade -n`), so it is unconditional; the branch that read
        # no namespace was argocd's, retired with it (#1351). This leg once
        # shipped `MONITORING_NS` in all three branches while every script
        # hardcoded `-n monitoring` — the #1361 class, live, on the generator
        # whose sibling had already been fixed.
        # #4570: as the GitHub leg — not under `--deploy kustomize`, whose
        # `render-config` job reads it from the render config.
        monitoring_ns_var=_monitoring_ns_entry(deploy_method, namespace, offset),
        apply_stage=apply_stage,
        # #2900: both `- |` bodies sit at column 6 after dedent. Substituted
        # twice (validate-config and blast-radius), one rendering.
        policy_prelude=_gitlab_policy_prelude(' ' * 6),
        # #4570: `script:` items sit at column 4 after dedent.
        split_check_line=_gitlab_split_check_line(
            deploy_method, ' ' * 4, _offset_path(offset, _RENDER_CONFIG_REL)),
    )


# ============================================================
# Configuration File Generators (YAML templates & Kustomize)
# ============================================================

def _gen_kustomize_base() -> str:
    """Generate kustomize/base/kustomization.yaml (#4477, ADR-042).

    The base lists one resource, the ConfigMap shards `da-guard confd-split`
    wrote into `rendered/` beside it — committed, so Argo CD or Flux syncs
    exactly what review saw. No `configMapGenerator`: the split names every
    conf.d file itself (subdirectories included), so there is no file list
    here to fall behind conf.d, no symlink and no load-restrictor flag.
    `rendered/values.yaml` is not a resource: it is the helm values file the
    chart takes (`thresholdConfig.configMaps`).

    #4570: no `namespace:`. Each shard carries the render config's namespace
    in its own metadata, and kustomize's namespace transformer would
    overwrite it with a second copy that can disagree."""
    return (
        "# kustomization.yaml — Dynamic Alerting ConfigMap shards\n"
        "# Generated by: da-tools init\n"
        "#\n"
        "# rendered/ is conf.d split into immutable ConfigMaps (ADR-042), written\n"
        "# by `da-tools guard confd-split` (the pre-commit hook da-render-shards)\n"
        "# and committed. Do not edit rendered/: the CI validate job re-splits\n"
        "# conf.d and fails on any difference. See README.md.\n"
        "#\n"
        f"# No `namespace:` here: every shard carries the namespace {_RENDER_CONFIG_REL}\n"
        "# names, and a `namespace:` would overwrite it with a second copy.\n"
        f"# rendered/ is the `out_dir` {_RENDER_CONFIG_REL} names (kustomize cannot read\n"
        "# that file, so the path is said here too): moving out_dir means editing\n"
        "# the line below as well. The CI validate job warns early when the line\n"
        "# is not exactly `  - <out_dir, relative to this directory>/configmaps.yaml`;\n"
        "# the apply stage refuses to ship unless the shards built from here are\n"
        "# exactly the ones out_dir's values.yaml lists.\n"
        "\n"
        "apiVersion: kustomize.config.k8s.io/v1beta1\n"
        "kind: Kustomization\n"
        "\n"
        "resources:\n"
        "  - rendered/configmaps.yaml\n"
    )


def _gen_kustomize_base_readme() -> str:
    """Generate kustomize/base/README.md (#4477, ADR-042). #4570: names no
    namespace, out-dir or name prefix as a value — the command it gives takes
    all three from the render config."""
    return textwrap.dedent("""\
    # Kustomize Base

    The directory `out_dir` in `{render_config}` (beside `conf.d/`) names —
    `rendered/` as init writes it — holds `conf.d/` split into immutable
    ConfigMap shards (ADR-042):

    - `configmaps.yaml` — the shards, each named `<name>-<content hash>`, at
      most 512 KiB of values each. This base lists it as its one resource.
    - `values.yaml` — the helm values naming those shards
      (`thresholdConfig.configMaps`), for the threshold-exporter chart.

    Where the split is written (`out_dir`), the namespace every shard carries
    (`namespace`) and the name prefix (`name`) are set in `{render_config}`.
    The pre-commit hook, the CI validate job and the apply stage all read
    them from that file. One copy remains: `kustomization.yaml` here lists
    `<out_dir>/configmaps.yaml` by path, because kustomize cannot read
    `{render_config}`, so moving `out_dir` means editing the line as well.
    The CI validate job warns early when it does not list `out_dir`; the
    guarantee is the apply stage's: before applying, it refuses unless the
    shards `kustomize` builds from here are exactly the ones `out_dir`'s
    `values.yaml` lists (an old `configmaps.yaml` still listed beside the
    new one is caught there).

    ## ⛔ Re-render after every conf.d change, and commit the result

    ```bash
    da-tools guard confd-split --config-dir conf.d --render-config {render_config}
    ```

    The pre-commit hook `da-render-shards` (`.pre-commit-config.da.yaml`) runs
    it on every commit. The split is deterministic: the
    same `conf.d/` and `{render_config}` always give the same bytes. The CI
    validate job splits them again and fails on any difference, naming it — so
    the split is never edited by hand, and a change to `conf.d/` without it
    does not merge.

    ## Deploying

    The pipeline's apply stage applies `kustomize/overlays/prod` (the shards)
    server-side, then upgrades the chart release, pinned to the version below,
    in the namespace `{render_config}` names, with `environments/prod/values.yaml`
    (your other chart values) and the split's `values.yaml`. A GitOps
    controller does the same in two parts:

    - **Argo CD**: one Application for `kustomize/overlays/prod`, and one for
      the chart (`{chart}`, version {chart_version}) whose `valueFiles` are
      `environments/prod/values.yaml` and the split's `values.yaml`
      (`rendered/values.yaml` here unless `out_dir` moved; a multi-source
      Application, `ref: values`), with the destination namespace
      `{render_config}` names. Neither is read from `{render_config}` by the
      controller: a moved `out_dir` or namespace means editing the
      Application too.
    - **Flux**: a Kustomization for `kustomize/overlays/prod`, and a
      HelmRelease whose values carry the same two files.

    The shards carry what each controller needs: server-side apply (they are
    larger than client-side apply's 256 KiB annotation), `Prune=false` and
    Flux `prune: disabled` (a pod still running the previous release mounts
    the previous shards; they are removed once no ReplicaSet references them),
    and Argo CD sync-wave `-1`. Ordering is not load-bearing: a pod waits for
    a ConfigMap it mounts until it exists, and the previous pods keep serving.
    """).format(render_config=_RENDER_CONFIG_REL,
                chart=THRESHOLD_EXPORTER_CHART,
                chart_version=THRESHOLD_EXPORTER_CHART_VERSION)


def _render_kustomize_shards(confd: Path, namespace: str
                             ) -> "tuple[dict[str, str], str | None]":
    """#4477: split *confd* as the pre-commit hook and the CI check do, into
    a scratch directory. Returns ({file name: text} of `configmaps.yaml` and
    `values.yaml}, None), or ({}, the reason in da-guard's words: the tree
    cannot ship as shards, or no da-guard). The caller writes the texts
    through `_write_file`, so they enter the ledger as every file init
    writes. Called after conf.d is written — a refusal is a notice, never a
    different exit code (the rest of the tree is already written; the CI
    validate job fails on the same tree, naming it)."""
    try:
        with _lib_parse_tree.scratch_dir("da-init-shards-", _lib_parse_tree.CONFD_SPLIT) as tmp:
            _lib_parse_tree.confd_split(confd, tmp, namespace, None, _PARSE_TREE_TIMEOUT_S)
            return ({n: (Path(tmp) / n).read_text(encoding="utf-8")
                     for n in ("configmaps.yaml", "values.yaml")}, None)
    except _lib_parse_tree.ParseTreeError as exc:
        return {}, str(exc)
    except OSError as exc:
        return {}, f"cannot read the split back: {exc}"


def _gen_kustomize_overlay(env_name: str) -> str:
    """Generate kustomize/overlays/<env>/kustomization.yaml.

    #4570: no `namespace:`, as the base: the overlay's only resource is the
    base's shards, which carry the render config's namespace themselves."""
    return (
        f"# kustomization.yaml — {env_name} overlay\n"
        "# Generated by: da-tools init\n"
        "#\n"
        f"# No `namespace:`: the shards carry the one {_RENDER_CONFIG_REL} names. A\n"
        "# resource you add here sets its own `metadata.namespace`.\n"
        "\n"
        "apiVersion: kustomize.config.k8s.io/v1beta1\n"
        "kind: Kustomization\n"
        "\n"
        "resources:\n"
        "  - ../../base\n"
    )


def _gen_render_config(namespace: str) -> str:
    """#4570: `da-render.yaml`, beside conf.d — the split's out-dir, the
    namespace its shards carry and their name prefix, each said once here.
    Values go through `yaml.safe_dump`, which quotes a namespace spelled
    like a YAML number or boolean (`123`, `true`): it stays a string, which
    da-guard requires."""
    return (
        f"# {_RENDER_CONFIG_REL} — where conf.d's ConfigMap shards go, and what they are\n"
        "# Generated by: da-tools init\n"
        "#\n"
        "# The one place this repository names these three values (ADR-042, issue\n"
        "# 4570). The pre-commit hook da-render-shards, the CI validate job and the\n"
        "# apply stage all read them from here, through\n"
        f"#   da-tools guard confd-split --config-dir conf.d --render-config {_RENDER_CONFIG_REL}\n"
        "# so changing one is an edit here and a re-split (the hook does it).\n"
        "# Every key is required and no other key is accepted.\n"
        "#\n"
        "# out_dir:   where the split is written, relative to this file's directory\n"
        "#            (an absolute path or a `..` out of it is refused; checked as\n"
        "#            text, symlinks are not followed). It must lie under\n"
        "#            kustomize/base, whose kustomization.yaml lists\n"
        "#            <out_dir>/configmaps.yaml, so moving out_dir means editing that\n"
        "#            line too (the CI validate job warns early; the apply stage\n"
        "#            refuses shards other than out_dir's values.yaml lists).\n"
        "# namespace: the namespace every shard carries (and the chart release's).\n"
        "# name:      the shard name prefix, also the dynamic-alerting.io/config-shard\n"
        "#            label value.\n"
        "\n"
    ) + yaml.safe_dump(
        # safe_dump quotes whatever YAML would read as something other than a
        # string (`123`, `true`, `null`), so every value stays a string, the
        # one type the reader accepts.
        {'out_dir': _RENDERED_REL, 'namespace': namespace, 'name': _RENDER_NAME},
        default_flow_style=False,
        sort_keys=False,
    )


# Where pre-commit mounts the repository for a `language: docker_image` hook.
# Not a choice of ours: `pre_commit/languages/docker.py` builds the `docker run`
# itself with `-v <cwd>:/src:rw,Z --workdir /src`, and its cwd is the repository
# root. Named here so the generated `--config-dir` and this module's docstrings
# spell it once.
_PRECOMMIT_REPO_MOUNT = '/src'


def _gen_precommit_snippet(da_tools_image: str, offset: str = '',
                           render_config: bool = False) -> str:
    # ⛔ RAW docstring: it quotes `^conf\.d/` and `\.` twice below, and a plain
    # docstring makes those invalid escape sequences — a DeprecationWarning
    # today, a SyntaxError in a future Python. Found while bumping this file for
    # issue 1417; it pre-dates that work.
    r"""Generate .pre-commit-config.yaml snippet.

    ⛔ Takes the image as an argument. It used to hardcode
    `ghcr.io/vencil/da-tools:latest`, so a customer who ran
    `--da-tools-image registry.internal/da-tools:v2.9.0` still got a snippet
    pointing back at ghcr.io — silently ignoring the flag on the one artifact
    that runs on every developer's laptop (#1337 ④).

    ⛔ `offset` (issue 1454 C). This was the artifact the subdirectory remedy
    FORGOT: the summary listed the two CI files' paths and told the customer to
    prefix "each of them", and this file was not among them — so someone who
    obeyed the remedy exactly got CI running and a commit-time hook that stayed
    `Skipped` forever, rc 0. Both halves need the prefix:
      * `files:` is matched against repository-root-relative paths (pre-commit
        runs at the repo root), so `^conf\.d/` matches nothing under
        `alerting/`;
      * `--config-dir` is /src-relative because `language: docker_image` makes
        pre-commit mount the repo — its own cwd — at `/src`, so the config
        directory inside the container is `/src/<offset>/conf.d`.
    ⚠️ The `files:` half is measured (the regex against a real path); the
    `/src` half is read off pre-commit's documented mount
    (`pre_commit/languages/docker.py`), not from a container run — there is no
    registry egress here to pull the image with.

    `render_config` (`--deploy kustomize`, #4477/#4570) adds the hook that
    re-splits conf.d with `--render-config`.
    """
    config_dir = _offset_path(offset, 'conf.d')
    # Built from the same value the entry uses, so the two cannot disagree
    # about where the config lives. `re.escape` leaves `/` alone and turns the
    # dot of `conf.d` into `\.`, which is the escaping the original literal
    # spelled by hand.
    files_regex = rf"^{re.escape(config_dir)}/.*\.ya?ml$"
    return (
        "# Dynamic Alerting pre-commit hooks\n"
        "# Generated by: da-tools init\n"
        "#\n"
        # ⛔ Machine-read by tests/ops/test_generated_ci_artifacts.py, which
        # derives the correct value from this file's own top-level shape rather
        # than trusting this line. A top-level mapping cannot be appended to
        # another one without the later copy winning, so the value is
        # `merge-items` for as long as this file starts with `repos:`.
        "# merge-mode: merge-items\n"
        "#\n"
        "# HOW TO MERGE: copy the `- repo: local` item below INTO the `repos:`\n"
        "# list of your existing .pre-commit-config.yaml.\n"
        "# ⛔ Do NOT append this file whole. That leaves two top-level `repos:`\n"
        "# keys, and YAML keeps only the last one — silently, with no error:\n"
        "# `pre-commit validate-config` still exits 0 while every hook you had is\n"
        "# gone. Take the file as-is only if you have no config yet.\n"
        "#\n"
        "# Validates tenant YAML on every commit (shift-left).\n"
        "#\n"
        "# NOTE: language is docker_image, not system. pre-commit splits `entry`\n"
        "# with shlex and execs it WITHOUT a shell (pre_commit/lang_base.py), so an\n"
        "# earlier `docker run -v ${PWD}/conf.d:...` form passed the literal string\n"
        "# ${PWD} to docker and failed on every commit with an invalid-volume error.\n"
        "# docker_image makes pre-commit build the `docker run` itself and mount the\n"
        "# repo at /src (pre_commit/languages/docker.py: `-v <cwd>:/src:rw,Z\n"
        "# --workdir /src`), which is why the paths below are /src-relative.\n"
        "# Trade-off, stated: that mount is the whole repo read-WRITE, wider than the\n"
        "# read-only conf.d mount the broken form asked for — but it is pre-commit's\n"
        "# own mechanism, and a hook that cannot run protects nothing.\n"
        "#\n"
        "# Webhook domains are NOT checked here: no hook passes `--policy`.\n"
        "# The deployment policy file lives outside this repository on purpose,\n"
        "# and a docker_image hook mounts only the repository, so it cannot reach\n"
        "# that file. CI is the gate: set DA_TOOLS_POLICY there (see the\n"
        "# generated CI files).\n"
        "\n"
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: da-validate-config\n"
        "        name: Validate Dynamic Alerting config\n"
        "        entry: >-\n"
        f"          {da_tools_image}\n"
        f'          validate-config --config-dir "{_PRECOMMIT_REPO_MOUNT}/{config_dir}"\n'
        "        language: docker_image\n"
        f"        files: {files_regex}\n"
        "        pass_filenames: false\n"
        "\n"
        "      - id: da-generate-routes\n"
        "        name: Generate Alertmanager routes (validate)\n"
        "        entry: >-\n"
        f"          {da_tools_image}\n"
        # #1650: `--dry-run` is never read under `--validate` (the validate
        # path returns before the render step) and the tool now exits 2 on
        # that combination rather than ignoring half of it.
        f'          generate-routes --config-dir "{_PRECOMMIT_REPO_MOUNT}/{config_dir}" --validate --strict\n'
        "        language: docker_image\n"
        f"        files: {files_regex}\n"
        "        pass_filenames: false\n"
        + (_precommit_render_hook(da_tools_image, offset, config_dir)
           if render_config else '')
    )


def _precommit_render_hook(da_tools_image: str, offset: str, config_dir: str) -> str:
    """#4477 (`--deploy kustomize`): the hook that re-splits conf.d into the
    committed out-dir. It runs on every commit
    (`always_run`): a `files:` filter cannot see a commit that only deletes a
    conf.d file — pre-commit selects staged files with
    `--diff-filter=ACMRTUXB` — and that commit must re-split too; a commit
    that only edits the render config runs it the same way. When the
    split changes the files, pre-commit fails the
    commit with them modified, to be added — the CI validate job refuses the
    same difference. `language: docker_image` runs it as the committing
    user (pre-commit passes `-u uid:gid`), so the files it writes are theirs.
    #4570: the out-dir, namespace and name are the render config's
    (`--render-config`), not literals here.
    """
    render_config = _offset_path(offset, _RENDER_CONFIG_REL)
    return (
        "\n"
        f"      # Keeps the out-dir {render_config} names the split of conf.d\n"
        "      # (ADR-042): a commit that changes conf.d or that file without it\n"
        "      # is stopped here, with the re-split files left modified for you\n"
        "      # to add. It runs on every commit: a `files:` filter misses a\n"
        "      # commit that only deletes a conf.d file.\n"
        "      - id: da-render-shards\n"
        "        name: Split conf.d into the committed ConfigMap shards\n"
        "        entry: >-\n"
        f"          {da_tools_image}\n"
        f'          guard confd-split --config-dir "{_PRECOMMIT_REPO_MOUNT}/{config_dir}"\n'
        f'          --render-config "{_PRECOMMIT_REPO_MOUNT}/{render_config}"\n'
        "        language: docker_image\n"
        "        always_run: true\n"
        "        pass_filenames: false\n"
    )


def _gen_da_init_marker(
    ci_platform: str,
    deploy_method: str,
    rule_packs: list[str],
    tenants: list[str],
    declared_elsewhere: Optional[dict[str, list[str]]] = None,
    files: Optional[dict[str, str]] = None,
) -> str:
    """Generate .da-init.yaml marker file.

    `tenants` is the full `--tenants` list: after the run every one of them
    is declared in conf.d/, whoever wrote the carrier. The ones init did NOT
    write (#1942) are recorded under `tenants_declared_by_existing_files`,
    with the customer's files, so nothing later reads `conf.d/<t>.yaml` as
    init's for them. The key is absent when there are none, so a marker from
    a fresh tree is unchanged.

    `files` is the ownership ledger (issue 1465): output-relative POSIX path
    → sha256 of the bytes this run left on disk. `run_init` always passes it;
    it is optional only so the settings half can be rendered on its own.
    """
    marker = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'ci_platform': ci_platform,
        'deploy_method': deploy_method,
        'config_source': 'configmap',
        'rule_packs': rule_packs,
        'tenants': tenants,
    }
    if declared_elsewhere:
        marker['tenants_declared_by_existing_files'] = {
            t: list(carriers) for t, carriers in declared_elsewhere.items()}
    if files is not None:
        marker[_LEDGER_KEY] = dict(sorted(files.items()))
    header = textwrap.dedent("""\
    # .da-init.yaml — Dynamic Alerting project marker
    # Do not edit manually. While this file exists, `da-tools init` refuses to
    # run here again unless given --force (which overwrites every file).
    # `files:` lists the files init wrote and their sha256; a file it does
    # not list is yours, and a listed file whose bytes changed is named as
    # edited before --force replaces it.
    """)
    return header + yaml.dump(marker, default_flow_style=False, sort_keys=False)


# ============================================================
# Interactive prompts
# ============================================================

# #3822: what an interactive run that cannot read stdin is told to do instead.
_NO_PROMPT_REMEDY = {
    'zh': '不經提示執行：--non-interactive --tenants <name>[,<name>...]'
          '（可再加 --ci / --deploy / --rule-packs）。',
    'en': 'To run without prompts: --non-interactive --tenants <name>[,<name>...] '
          '(plus --ci / --deploy / --rule-packs as needed).',
}


def _ask(prompt: str) -> str:
    """One interactive answer (#3822): `prompt_line`, naming --non-interactive."""
    lang = 'zh' if _LANG == 'zh' else 'en'
    return prompt_line(prompt, remedy=_NO_PROMPT_REMEDY[lang], lang=lang)


def _prompt_choice(prompt_text: str, choices: list[str], default: str) -> str:
    """Prompt user to choose from a list."""
    while True:
        print(f"\n{prompt_text}")
        for i, c in enumerate(choices, 1):
            marker = ' (default)' if c == default else ''
            print(f"  {i}. {c}{marker}")
        raw = _ask(f"\n> ").strip()
        if not raw:
            return default
        if raw in choices:
            return raw
        try:
            idx = int(raw)
            if 1 <= idx <= len(choices):
                return choices[idx - 1]
        except ValueError:
            pass
        print(f"  Invalid choice. Please enter 1-{len(choices)} or a value from the list.")


def _selectable_rule_packs() -> list[str]:
    """Return rule packs that users can select (excludes auto-enabled)."""
    return [k for k, v in RULE_PACK_CATALOG.items() if not v.get('auto_enabled')]


def _auto_enabled_rule_packs() -> list[str]:
    """Return rule packs that are always auto-enabled."""
    return [k for k, v in RULE_PACK_CATALOG.items() if v.get('auto_enabled')]


def _prompt_multi(prompt_text: str, choices: list[str], defaults: Optional[list[str]] = None) -> list[str]:
    """Prompt user to select multiple items."""
    is_zh = _LANG == 'zh'
    print(f"\n{prompt_text}")
    for idx, c in enumerate(choices, 1):
        label = RULE_PACK_CATALOG.get(c, {}).get('label', c)
        marker = ' *' if defaults and c in defaults else ''
        print(f"  {idx:2d}. {c:20s} ({label}){marker}")

    # Show auto-enabled packs as info
    auto = _auto_enabled_rule_packs()
    if auto:
        tag = "自動啟用，無需選擇" if is_zh else "auto-enabled, no selection needed"
        print(f"\n  [{tag}]")
        for a in auto:
            label = RULE_PACK_CATALOG[a]['label']
            print(f"   ✓ {a:20s} ({label})")

    if defaults:
        default_str = ','.join(defaults)
        hint = f" (default: {default_str})" if _LANG == 'en' else f" (預設: {default_str})"
    else:
        hint = ""

    raw = _ask(f"\nEnter numbers or names, comma-separated{hint}\n> ").strip()
    if not raw and defaults:
        return defaults

    selected = []
    for token in raw.split(','):
        token = token.strip()
        if token in choices:
            selected.append(token)
        else:
            try:
                num = int(token)
                if 1 <= num <= len(choices):
                    selected.append(choices[num - 1])
            except ValueError:
                pass
    return selected or (defaults or [])


def _prompt_text(prompt_text: str, default: str = '') -> str:
    """Prompt for free-text input."""
    hint = f" [{default}]" if default else ""
    raw = _ask(f"\n{prompt_text}{hint}\n> ").strip()
    return raw or default


#: A Kubernetes namespace name (RFC 1123 label): what the API server, and
#: da-guard's `namespace` in da-render.yaml, accept.
_DNS1123_LABEL = re.compile(r'[a-z0-9]([-a-z0-9]*[a-z0-9])?')


def _namespace_problem(namespace: str) -> str:
    """Why *namespace* cannot be a Kubernetes namespace, or '' when it can."""
    if not isinstance(namespace, str) or not namespace:
        return 'it is empty'
    if len(namespace) > 63:
        return f'it is {len(namespace)} characters, over 63'
    if not _DNS1123_LABEL.fullmatch(namespace):
        return ('it is not a DNS-1123 label: lowercase letters, digits and "-" only, '
                'starting and ending with a letter or digit')
    return ''


def _validate_tenant_name(name: str) -> bool:
    """Validate tenant name against the one tenant-id rule (ADR-035)."""
    return is_valid_tenant_id(name)


def _interactive_flow() -> dict:
    """Run interactive prompts and return config dict."""
    is_zh = _LANG == 'zh'

    print("=" * 60)
    print("  da-tools init — Dynamic Alerting 整合初始化" if is_zh
          else "  da-tools init — Dynamic Alerting Integration Setup")
    print("=" * 60)

    ci = _prompt_choice(
        "選擇 CI/CD 平台:" if is_zh else "Select CI/CD platform:",
        _parser_choices('--ci'),
        'both',
    )

    deploy = _prompt_choice(
        "選擇部署方式:" if is_zh else "Select deployment method:",
        _parser_choices('--deploy'),
        'kustomize',
    )

    rule_packs = _prompt_multi(
        "選擇 Rule Packs (你的監控對象):" if is_zh else "Select Rule Packs (what you're monitoring):",
        _selectable_rule_packs(),
        ['mariadb', 'kubernetes'],
    )

    tenant_str = _prompt_text(
        "輸入租戶名稱 (逗號分隔):" if is_zh else "Enter tenant names (comma-separated):",
        'db-a,db-b',
    )
    tenants = [t.strip() for t in tenant_str.split(',') if t.strip()]

    # Validate tenant names
    invalid_names = [t for t in tenants if not _validate_tenant_name(t)]
    if invalid_names:
        warn = "⚠️  以下租戶名稱不符合 K8s 命名規範" if is_zh else "⚠️  Invalid tenant names (K8s convention: lowercase, alphanumeric, hyphens)"
        print(f"\n  {warn}: {', '.join(invalid_names)}")

    namespace = _prompt_text(
        "Kubernetes monitoring namespace:" if is_zh else "Kubernetes monitoring namespace:",
        'monitoring',
    )

    return {
        'ci': ci,
        'deploy': deploy,
        'rule_packs': rule_packs,
        'tenants': tenants,
        'namespace': namespace,
        'da_tools_image': DA_TOOLS_IMAGE,
    }


# ============================================================
# File writer
# ============================================================

def _ensure_dir(path: str) -> None:
    # #1641: every directory here descends from -o/--output-dir; an unusable
    # one is rc=2 + one line naming the flag, not a traceback at rc=1.
    ensure_dir_or_die(path, flag="-o/--output-dir")


@exit_on_output_write_error  # a path the writer refuses: rc 2, one line, at the write
def _write_file(path: str, content: str, created_files: list[str]) -> None:
    """Write one scaffold file through the artifact entry, track it in the list.

    #4085: `-o/--output-dir` is an ARTIFACT by the read-back rule — a
    `--force` run reads the `.da-init.yaml` ledger and the files the last run
    wrote — so each file is replaced whole (`write_repo_artifact`): the file a
    re-run stops at keeps its previous content, never a prefix of the new one
    (where the entry can replace it — a hard-linked file, someone else's, one
    in a directory that takes no new file is written in place, with a WARN).
    Per file only — `run_init` has no rollback, so the files written before
    the failure are already the new ones.
    No `mode=`: nothing init generates holds a secret (flags in, YAML out),
    and these are files the customer commits, so they get what a checkout
    would give them (0644).

    ⛔ Exactly one trailing newline, normalised here rather than in each
    generator. Two of the ten templates ended with a blank line, so the two CI
    files a customer gets are the ones `end-of-file-fixer` rewrites — that hook
    is in nearly every `.pre-commit-config.yaml`, and it is what the customer
    is being told to add ours to on the very next step. Their first commit
    after `da-tools init` failed on our own artifacts. Doing it at the single
    write path means a future generator cannot reintroduce it.
    """
    _ensure_dir(str(Path(path).parent))
    write_repo_artifact(path, content.rstrip('\n') + '\n', flag="-o/--output-dir")
    created_files.append(path)


@exit_on_output_write_error
def _refuse_unwritable_targets(config: dict, output_dir: str,
                               plan: "Optional[_ConfdPlan]") -> None:
    """#4085: the artifact entry's preconditions, for EVERY file Python will
    write, before the first write of the run (conf.d's batch included).

    The entry refuses a path that is a device, a FIFO, a directory or one of
    this process's standard streams. Met at the write, that refusal came
    after the files before it were already rewritten and before the ledger
    was — the next run then called init's own files "edited since init wrote
    it". Met here, the run ends at rc 2 with the tree as it was. #4250: a
    file this process may not write (a read-only `.da-init.yaml`) or a
    directory that takes no new file is judged here too
    (`check_writable_artifact`, a directory still to be made by the one it
    is made in) — before, conf.d and the files before it were already
    written when the write met it. What can only fail DURING a write (a
    full disk) still stops part-way: a replaced file is whole, the run is
    not rolled back. Not one `write_repo_artifacts` batch: the marker is
    written last, from the digests of what the writes before it left.
    """
    conf_d = (Path(output_dir) / 'conf.d').as_posix() + '/'
    for path in _preview_files(config, output_dir, plan):
        if path.startswith(conf_d):
            continue  # `da-guard write` judges its own batch
        try:
            check_writable_artifact(path, flag="-o/--output-dir", make_dirs=True)
        except OutputWriteError as exc:
            # A parent that is a file: `ensure_dir` names it, at the write.
            if exc.errno != errno.ENOTDIR:
                raise


# ============================================================
# conf.d ownership (#1942)
# ============================================================
#
# ⛔ init owns exactly two kinds of conf.d path: `conf.d/_defaults.yaml` and
# `conf.d/<tenant>.yaml`, both at the conf.d ROOT, spelled exactly so. Before
# #1942 it wrote them without looking at what else conf.d held, and the only
# gate was the `.da-init.yaml` marker — which a repo that was never initialised
# does not have. So on an existing conf.d a customer's `db-c.yml`, `DB-C.YAML`
# or a multi-tenant `team.yaml` got a second carrier for the same tenant beside
# it, rc 0, zero stderr lines, and the exporter then refused the WHOLE tree
# (`duplicate tenant ID "db-c"`, tenants=0). A customer `_defaults.yml` got a
# `_defaults.yaml` beside it, which the exporter reads instead — the
# customer's defaults went dead in silence.
#
# The rule (owner ruling C on #1942, option 3 after three rounds of blind
# review), same shape as #1357's root `.gitlab-ci.yml`: a carrier init did not
# write is never rewritten.
#   * a tenant some OTHER file POSSIBLY mentions → skip it, say so, rc 0;
#   * a root defaults carrier in another spelling → skip `_defaults.yaml`, same;
#   * init's own path already exists while another file CONCRETELY mentions
#     the same tenant (a key or token, not "cannot read it through"), init
#     would overwrite a file that mentions another requested tenant, or a
#     path it would write has a case-only twin → refuse, rc 1, nothing
#     written. A file init cannot read through beside an existing own path
#     is named, not refused (see `_plan_confd`).
#
# ⛔ init does NOT decide in Python how a YAML file reads. Two rounds tried a
# mirror of the exporter's decode and then a strict whitelist around it, and
# each blind review found new inputs where PyYAML and yaml.v3 disagree; a text
# search for the id over every decoding replaced them. Since ADR-036 §2
# (#2906) the question "which tenants does this file declare" is `da-guard
# parse-tree`'s (`_ConfdTree`, `_mentions`): yaml.v3 itself reads the file,
# so the answer is the exporter's reading, not an approximation of it. A tree
# with a file parse-tree cannot read (its closed list: a syntax error, a
# duplicate key, a disallowed tag, a non-UTF-8 encoding …), or any other path
# Go names, is refused before any write (#3206: `_ConfdTree`, every such path
# named, exit 2) — it used to be "(d)": a file that may name anyone, every
# requested tenant left alone. `_mentions` keeps the (d) answer for one file
# read on its own (file mode), outside a tree.
#
# ⛔ The mention is decided by CONTENT, never by the filename: `team.yaml`
# declares db-c while named nothing like it.


class _ConfdTree:
    """conf.d as `da-guard parse-tree` reads it (ADR-036 §2, #2906): which
    files a reader selects, and each one's content as yaml.v3 reads it —
    the only source of "who declares which tenant" for init. An absent
    conf.d is an empty tree (nothing to read, no da-guard asked)."""

    def __init__(self, conf_dir: Path) -> None:
        self.conf_dir = conf_dir
        # The run's index, through the reader: a tree Go names paths on ends
        # the run here, before init writes anything (#3206).
        self.tree = (_lib_parse_cache.ConfdReader(conf_dir, timeout=_PARSE_TREE_TIMEOUT_S).tree()
                     if conf_dir.is_dir() else None)

    def listing(self) -> "Optional[_lib_parse_tree.Listing]":
        """This document's per-path index (Go's `role`), None for an absent
        conf.d — the snapshot every question about which files there are is
        asked of (#3206: no second walk)."""
        return (None if self.tree is None
                else _lib_parse_tree.listing_of(self.tree, self.conf_dir))

    def files(self) -> list[str]:
        """Every file parse-tree selects, conf.d-relative, sorted."""
        return sorted(self.tree.selected) if self.tree is not None else []

    def tenant_scope(self) -> "_lib_parse_tree.TenantScope":
        """The tenant files and what may hide one, from this document's
        entries (`_lib_parse_tree.tenant_scope`); empty for an absent conf.d."""
        if self.tree is None:
            return _lib_parse_tree.TenantScope((), ())
        return _lib_parse_tree.tenant_scope(self.tree.entries, None, _PARSE_TREE_TIMEOUT_S)

    def root_defaults(self) -> list[str]:
        """The root's defaults carriers in every spelling parse-tree saw —
        the one it selects and any it does not (`not_read`): the root's
        config files Go classes `defaults` (#3206)."""
        if self.tree is None:
            return []
        return sorted(e.path for e in self.tree.entries
                      if "/" not in e.path and e.config_file and e.cls == "defaults")

    def declared(self, rel: str) -> "set[str]":
        """The tenants rel's `tenants:` mapping declares. Every file of the
        tree is one parse-tree read: a tree with one it cannot read refused
        the run in `__init__` (#3206)."""
        tenants = self.tree.node(rel).get("tenants")
        if isinstance(tenants, dict) and not _lib_parse_tree.is_scalar(tenants):
            return set(tenants)
        return set()


_PARSE_TREE_TIMEOUT_S = 600


def _possible_mentions(path: Path, requested: list[str],
                       root: Optional[Path] = None) -> set[str]:
    """The requested tenants `path` could declare (#1942); `_mentions` with
    the (d) reason dropped."""
    return _mentions(path, requested, root)[0]


def _mentions(path: Path, requested: list[str],
              root: Optional[Path] = None) -> tuple[set[str], str]:
    """(the requested tenants `path` declares, why it is (d)).

    ADR-036 §2 (#2906): what a file declares is `da-guard parse-tree`'s
    answer — the keys of its `tenants:` mapping as yaml.v3 reads them, the
    very reading the exporter's tenant scan makes — never a PyYAML parse or
    a text search. The file's bytes are read in parse-tree's file mode as
    the file at its path under *root* (default: its own directory).

    The second element is '' for that CONCRETE answer and the reason when
    parse-tree cannot read the file (a closed-list kind, a file that cannot
    be read at all): then the answer is (d), "every requested tenant" —
    every doubt counts as a mention, the cost is a tenant init leaves to the
    customer. The two are kept apart because they license different things:
    see the coexistence rule in `_plan_confd`.
    """
    root = path.parent if root is None else root
    rel = path.relative_to(root).as_posix()
    try:
        data = path.read_bytes()
    except OSError as exc:
        return set(requested), f'it cannot be read: {exc.strerror or exc}'
    try:
        tree = _lib_parse_tree.load_file(root, rel, data, None, _PARSE_TREE_TIMEOUT_S)
        node = tree.node(rel)
    except _lib_parse_tree.FileUnreadable as exc:
        return set(requested), (f"da-guard parse-tree cannot read it "
                                f"({exc.kind}: {exc.message})")
    tenants = node.get("tenants")
    if isinstance(tenants, dict) and not _lib_parse_tree.is_scalar(tenants):
        return set(tenants) & set(requested), ''
    return set(), ''



def _case_variants_along(out: Path, target: Path) -> list[tuple[str, str]]:
    """(planned, existing) for every level of `target` below `out` whose name
    has a case-only twin already on disk (#1942 F4).

    Walks from the output directory down: at each EXISTING directory on the
    way it asks whether an entry there differs from the next path component
    only in case — `Conf.D/` for `conf.d/`, `DB-C.YAML` for `db-c.yaml`.
    Descends only through components that exist under their exact name.
    ⛔ `next(os.walk(d))` is one directory's own listing (files, directories
    and dangling links alike), not a conf.d tenant scan. On a
    case-insensitive filesystem (macOS, Windows) the twin IS the path init
    would write — or write into — so the run is refused on every
    filesystem, which keeps the behaviour the same wherever it runs.
    """
    found: list[tuple[str, str]] = []
    here = out
    for part in target.relative_to(out).parts:
        if not here.is_dir():
            break
        try:
            _, dirnames, filenames = next(os.walk(here))
        except StopIteration:
            break
        want = part.lower()
        for name in sorted((*dirnames, *filenames)):
            if name != part and name.lower() == want:
                found.append(((here / part).relative_to(out).as_posix(),
                              (here / name).relative_to(out).as_posix()))
        here = here / part
    return found


class _Conflict(NamedTuple):
    """One reason the run is refused (rendered by `_conflict_message`)."""

    kind: str
    """'duplicate' | 'defaults' | 'clobber' | 'drops' | 'case' | 'shards'."""

    tenant: str
    """The tenant concerned ('' for defaults / case)."""

    files: list[str]
    """Output-relative POSIX paths, the first one init's own when relevant."""

    detail: str = ''
    """'clobber': the tenant whose init path would be overwritten; 'drops':
    the unrequested tenants it declares, comma-joined (never empty);
    'shards': da-guard confd-split's reasons, one per line."""


class _ConfdPlan(NamedTuple):
    """What this run will do to conf.d/, decided BEFORE any write."""

    generate: list[str]
    """Tenants whose `conf.d/<t>.yaml` this run writes, in `--tenants` order."""

    skipped: dict[str, list[str]]
    """Tenant -> the customer's files (output-relative POSIX) that possibly
    mention it."""

    defaults_carriers: list[str]
    """The customer's root defaults carriers in another spelling; non-empty
    means `_defaults.yaml` is NOT written."""

    conflicts: list[_Conflict]
    """Non-empty means the run is refused, before any write."""

    mentions: dict[str, list[str]]
    """Every tenant file (output-relative POSIX) -> the requested tenants it
    possibly mentions. The parity matrix asserts it covers what the
    exporter reads."""

    @property
    def write_defaults(self) -> bool:
        return not self.defaults_carriers


def _plan_confd(config: dict, output_dir: str) -> _ConfdPlan:
    """Decide which conf.d carriers this run may write (#1942).

    One `da-guard parse-tree` document of conf.d (`_ConfdTree`, ADR-036 §2):
    the files a reader selects — the exporter's walk (both spellings, any
    case, dot-entries skipped, subdirectories included) — so a file in
    `conf.d/prod/` counts as the exporter counts it. Which files are tenant
    files, and which entries may hide one, is Go's (`_lib_parse_tree.
    TenantScope`, #3206): a `_` file is a control file and declares no
    tenant. What each tenant file declares is its `tenants:` keys as
    parse-tree reads them. ⛔ A tree with a path Go names — a file it cannot
    read or decode, a directory it could not list, a link it does not
    follow — never gets a plan: reading it is the run's fail-closed exit
    (`_ConfdTree`, #3206), every such path named, exit 2, before any write.
    (Such a file used to be "(d)", read as naming every requested tenant.)

    ⛔ Paths are compared exactly, never case-folded: `DB-C.YAML` is not init's
    `db-c.yaml`. And because the two ARE one file on a case-insensitive
    filesystem, the run is refused — on every filesystem — when any path it
    would write has, at ANY level below the output directory, an existing
    entry whose name differs only in case (`Conf.D/` for `conf.d/`,
    `DB-C.YAML` for `db-c.yaml`; `_case_variants_along`).
    ⛔ "Exactly" is why every file below is identified by its output-relative
    POSIX STRING (`_rel`) and never by a `Path`: `Path` equality and hashing
    fold case on Windows, so `Path('conf.d/DB-C.YAML')` was init's own
    `conf.d/db-c.yaml` there — the customer's file stopped counting as
    "another file", its tenant was generated instead of skipped, and the
    case check then refused a run every other platform completes (#2558).

    ⛔ Rewriting init's own `conf.d/<t>.yaml` keeps only t, so every other
    tenant that file declares would lose its declaration. Two refusals cover
    that, one per kind of tenant:
      * 'clobber' — another REQUESTED tenant (it was skipped because of this
        very file, so after the rewrite it would be declared nowhere);
      * 'drops' — tenants this run was NOT asked for (owner ruling on #1942,
        round-1 F2: refuse, do not overwrite; `--force` included). Found by
        parse-tree's `tenants:` keys, so every 'drops' names the tenants it
        would lose.
    """
    out = Path(output_dir)
    conf_dir = out / 'conf.d'
    requested = list(config['tenants'])
    confd = _ConfdTree(conf_dir)
    # Tenant files and `mentions` are keyed by `_rel(p)` — a str, compared
    # exactly on every platform (see the docstring).
    tenant_files: list[str] = []
    mentions: dict[str, set[str]] = {}
    conflicts: list[_Conflict] = []

    def _rel(p: Path) -> str:
        return p.relative_to(out).as_posix()

    def _own(t: str) -> str:
        """init's own path for tenant t, in the same spelling as the keys."""
        return _rel(conf_dir / f'{t}.yaml')

    root_defaults = [conf_dir / n for n in confd.root_defaults()]
    # #3206: the tenant files of Go's answer (`_lib_parse_tree.TenantScope`),
    # never a `_` name rule here. Its other half, the entries that may hide a
    # tenant file (a directory Go could not list, a link it does not
    # follow), is empty by construction: each carries a problem, so a verdict,
    # and `_ConfdTree` refused such a tree before this line.
    scope = confd.tenant_scope()
    for rel in scope.files:
        f = _rel(conf_dir / rel)
        tenant_files.append(f)
        mentions[f] = confd.declared(rel) & set(requested)

    generate: list[str] = []
    skipped: dict[str, list[str]] = {}
    for t in requested:
        own = _own(t)
        others = [f for f in tenant_files if f != own and t in mentions[f]]
        if not others:
            generate.append(t)
        elif own in mentions:
            conflicts.append(_Conflict(
                'duplicate', t, [own] + others))
        else:
            skipped[t] = others
    # ⛔ A requested tenant skipped BECAUSE of a file this run is about to
    # overwrite (init's `db-a.yaml` path, holding a file that also mentions
    # db-z, with both requested): the run would report "db-z may be declared
    # by conf.d/db-a.yaml" and then replace that very file.
    generated_paths = {_own(t): t for t in generate}
    for t, files in list(skipped.items()):
        for f in files:
            if f in generated_paths:
                del skipped[t]
                conflicts.append(_Conflict('clobber', t, [f],
                                           generated_paths[f]))
                break
    # 'drops': the unrequested half of the same loss (see the docstring).
    for t in generate:
        own = _own(t)
        if own not in mentions:
            continue
        lost = sorted(confd.declared(f'{t}.yaml') - set(requested))
        if lost:
            conflicts.append(_Conflict('drops', t, [own], ', '.join(lost)))

    own_defaults = [p for p in root_defaults if p.name == '_defaults.yaml']
    other_defaults = [p for p in root_defaults if p.name != '_defaults.yaml']
    defaults_carriers = [_rel(p) for p in other_defaults]
    if other_defaults and own_defaults:
        conflicts.append(_Conflict(
            'defaults', '', [_rel(p) for p in own_defaults + other_defaults]))

    if config.get('deploy') == 'kustomize' and confd.files():
        # #4477: kustomize commits conf.d's split, so a tree that cannot ship
        # as shards (a path that cannot be a ConfigMap key, a file over
        # 512 KiB) is refused now, before any write — every one named. The
        # files init adds are its own names, which always can. Any other
        # failure of the split is left to the post-write render, which
        # names it.
        try:
            with _lib_parse_tree.scratch_dir("da-init-plan-", _lib_parse_tree.CONFD_SPLIT) as tmp:
                _lib_parse_tree.confd_split(conf_dir, tmp, config.get('namespace') or 'monitoring',
                                            None, _PARSE_TREE_TIMEOUT_S)
        except _lib_parse_tree.InputRefused as exc:
            conflicts.append(_Conflict('shards', '', [], exc.reasons))
        except _lib_parse_tree.ParseTreeError:
            pass
    plan = _ConfdPlan(generate, skipped, defaults_carriers, conflicts,
                      {f: sorted(ts) for f, ts in mentions.items()})
    # F4: every path this run would write, not only conf.d's — the preview is
    # the one list of them (`test_dry_run_preview_matches_what_run_init_writes`
    # pins it equal to the writes).
    seen: set[tuple[str, str]] = set()
    for f in _preview_files(config, output_dir, plan):
        for pair in _case_variants_along(out, Path(f)):
            if pair not in seen:
                seen.add(pair)
                conflicts.append(_Conflict('case', '', list(pair)))
    return plan


def _plan_notice_lines(plan: _ConfdPlan, is_zh: bool,
                       conf_dir: str = 'conf.d') -> list[str]:
    """One line per carrier this run leaves alone, in the run's language."""
    lines: list[str] = []
    if plan.defaults_carriers:
        carriers = ', '.join(plan.defaults_carriers)
        lines.append(
            f"平台預設已由 {carriers} 承載，未產生 conf.d/_defaults.yaml"
            if is_zh else
            f"platform defaults are already carried by {carriers} — "
            f"conf.d/_defaults.yaml was not generated")
    for t, files in plan.skipped.items():
        carriers = ', '.join(files)
        lines.append(
            f"{t} 可能已由 {carriers} 宣告，未產生 conf.d/{t}.yaml；init 不檢查 "
            f"exporter 能否讀取該檔——請用 `da-tools guard defaults-impact "
            f"--config-dir {conf_dir}` 確認（它以 exporter 的讀法掃描；該檔"
            f"應出現在 Scanned files 裡；exit 4 表示樹上有路由，交給 "
            f"`da-tools generate-routes --config-dir {conf_dir} --validate --strict` 判）"
            if is_zh else
            f"{t} may already be declared by {carriers} — conf.d/{t}.yaml was "
            f"not generated; init does not check whether the exporter can "
            f"read that file. Verify with `da-tools guard defaults-impact "
            f"--config-dir {conf_dir}` (it reads the tree the way the "
            f"exporter does; the file should be listed under Scanned files; "
            f"exit 4 means the tree holds routing, which "
            f"`da-tools generate-routes --config-dir {conf_dir} --validate --strict` judges)")
    return lines


def _report_plan(plan: _ConfdPlan, config: dict, conf_dir: str) -> None:
    """Name every carrier init left alone, on stderr. A customer file that
    mentions no requested tenant gets no line: init is not a validator."""
    is_zh = _LANG == 'zh'
    notices = _plan_notice_lines(plan, is_zh, conf_dir)
    for line in notices:
        print(f"NOTE: init_project: {line}", file=sys.stderr)
    if notices:
        print("NOTE: init_project: " + (
            "init 不改寫非它產生的載體，上列檔案原封不動。" if is_zh else
            "init never rewrites a carrier it did not generate; the files "
            "above are left untouched."), file=sys.stderr)


def _conflict_row(c: _Conflict, is_zh: bool) -> str:
    """One refusal reason, with what to do about it."""
    if c.kind == 'duplicate':
        own, *others = c.files
        return (f"{own}（init 會寫入的路徑）已存在，而 {', '.join(others)} "
                f"可能也宣告了租戶 {c.tenant}；exporter 對同一租戶的兩份宣告"
                f"會拒收整棵樹。請只留一份（合併成一個檔案）後重跑。"
                if is_zh else
                f"{own} (a path init writes) already exists, and "
                f"{', '.join(others)} may also declare tenant {c.tenant}; the "
                f"exporter rejects a tree that declares a tenant twice. Keep "
                f"one of them (merge into one file) and re-run.")
    if c.kind == 'defaults':
        own, *others = c.files
        return (f"{own}（init 會寫入的路徑）與 {', '.join(others)} 並存於 "
                f"conf.d 根目錄；同一目錄只會讀其中一個預設載體。請合併成一個"
                f"檔案後重跑。"
                if is_zh else
                f"{own} (a path init writes) sits beside {', '.join(others)} "
                f"at the conf.d root; only one defaults carrier per directory "
                f"is read. Merge them into one file and re-run.")
    if c.kind == 'clobber':
        f = c.files[0]
        return (f"init 會覆寫 {f}（它是租戶 {c.detail} 的 init 路徑），但這個"
                f"檔可能也宣告了這次要求的租戶 {c.tenant}；覆寫後 {c.tenant} "
                f"將無處宣告。請把 {c.tenant} 的設定移到它自己的檔案，或從 "
                f"--tenants 拿掉 {c.detail}（init 就不會改寫 {f}），然後重跑。"
                if is_zh else
                f"init would overwrite {f} (its own path for tenant "
                f"{c.detail}), but that file may also declare {c.tenant}, "
                f"which this run was asked for; after the overwrite "
                f"{c.tenant} would be declared nowhere. Move {c.tenant}'s "
                f"entry into a file of its own, or leave {c.detail} out of "
                f"--tenants (so init does not rewrite {f}), then re-run.")
    if c.kind == 'drops':
        f = c.files[0]
        first = c.detail.split(', ')[0]
        return (f"init 會重寫 {f}（租戶 {c.tenant} 的 init 路徑），但它也宣告了"
                f"這次沒要求的 {c.detail}；重寫會讓 {c.detail} 的宣告消失。請把 "
                f"{c.detail} 移到各自的檔案（例如 conf.d/{first}.yaml）後再跑，"
                f"或把 {c.detail} 也加進 --tenants（若它本來就該由 init 產生）。"
                if is_zh else
                f"init would rewrite {f} (its own path for tenant {c.tenant}), "
                f"but that file also declares {c.detail}, which this run was "
                f"not asked for; the rewrite would make {c.detail}'s "
                f"declaration disappear. Move {c.detail} into a file of its own "
                f"(e.g. conf.d/{first}.yaml) and re-run, or add {c.detail} to "
                f"--tenants too (if init should generate it).")
    if c.kind == 'shards':
        # The reasons are da-guard confd-split's — not re-worded here.
        return (("`--deploy kustomize` 提交的是 conf.d 切成的 ConfigMap 分片"
                 "（子目錄的檔以路徑編碼的 key 放進分片，`/` 寫成 `..`）；"
                 "da-guard confd-split 不能切分這棵樹，請先修正下列項目：\n"
                 if is_zh else
                 "`--deploy kustomize` commits conf.d split into ConfigMap "
                 "shards (a file in a subdirectory under a path-encoded key, "
                 "`/` written `..`); da-guard confd-split cannot split this "
                 "tree — fix these first:\n")
                + c.detail)
    # 'case'
    own, existing = c.files
    return (f"init 會寫入 {own}，但同一層已有只差大小寫的 {existing}；在不分"
            f"大小寫的檔案系統（macOS、Windows）上兩者是同一個路徑，寫入會"
            f"落到（或覆蓋）它。請改名或移除 {existing} 後重跑。"
            if is_zh else
            f"init would write {own}, but {existing} already exists at that "
            f"level — a name that differs only in case. On a case-insensitive "
            f"filesystem (macOS, Windows) they are the same path, so the "
            f"write would land in (or overwrite) it. Rename or remove "
            f"{existing}, then re-run.")


def _conflict_message(plan: _ConfdPlan, is_zh: bool) -> str:
    """The refusal text: every reason, then what was (not) written."""
    head = ("⛔ init 拒絕執行：" if is_zh else "⛔ init refused:")
    rows = [f"  - {_conflict_row(c, is_zh)}" for c in plan.conflicts]
    tail = ("   未寫入任何檔案（含 .da-init.yaml）。" if is_zh else
            "   Nothing was written (including .da-init.yaml).")
    return '\n'.join([head, *rows, tail])


def _refuse_conflicts(plan: _ConfdPlan) -> None:
    """Exit EXIT_VIOLATION before any write when the plan has conflicts."""
    if not plan.conflicts:
        return
    print(_conflict_message(plan, _LANG == 'zh'), file=sys.stderr)
    sys.exit(EXIT_VIOLATION)

# ============================================================
# Main orchestration
# ============================================================

def _preview_files(config: dict, output_dir: str,
                   plan: Optional[_ConfdPlan] = None) -> list[str]:
    """Return list of file paths that would be created (without writing).

    The conf.d half follows `_plan_confd` (#1942), exactly as `run_init` does:
    a carrier the run leaves to the customer is not listed.

    Paths use POSIX separators (forward-slash) regardless of OS, since
    these strings are shown to the user as "what will be created" preview
    output — cross-platform consistent display matters more than native
    separator. Same rationale as _snapshot_mtimes (PR #319).
    """
    out = Path(output_dir)
    paths: list[str] = []
    ci, deploy = config['ci'], config['deploy']
    if plan is None:
        plan = _plan_confd(config, output_dir)

    def _add(p: Path) -> None:
        paths.append(p.as_posix())

    if plan.write_defaults:
        _add(out / 'conf.d' / '_defaults.yaml')
    for t in plan.generate:
        _add(out / 'conf.d' / f'{t}.yaml')
    if ci in ('github', 'both'):
        _add(out / _GH_WORKFLOW_REL)
    if ci in ('gitlab', 'both'):
        _add(out / _GL_PIPELINE_REL)
        # Conditional, and it has to be: the root shell is the one artifact
        # whose existence depends on the target repo rather than on the flags.
        # Listing it unconditionally would tell a customer who already has a
        # root pipeline that we are about to write over it — the exact fear
        # `--dry-run` exists to settle.
        if _gitlab_root_shell_is_needed(output_dir):
            _add(out / _GL_ROOT_SHELL_REL)
    # issue 1454 B; #4477: both apply stages end in `helm upgrade -f` it.
    _add(out / _HELM_VALUES_REL)
    if deploy == 'kustomize':
        _add(out / _RENDER_CONFIG_REL)
        _add(out / 'kustomize' / 'base' / 'kustomization.yaml')
        _add(out / 'kustomize' / 'base' / 'README.md')
        _add(out / _RENDERED_REL / 'configmaps.yaml')
        _add(out / _RENDERED_REL / 'values.yaml')
        _add(out / 'kustomize' / 'overlays' / 'dev' / 'kustomization.yaml')
        _add(out / 'kustomize' / 'overlays' / 'prod' / 'kustomization.yaml')
    _add(out / '.pre-commit-config.da.yaml')
    _add(out / '.da-init.yaml')
    return paths


def _existing_files(output_dir: str) -> set[str]:
    """Absolute paths of files present before generation starts.

    #1447: `init` writes unconditionally, and the only warning it had lived
    behind `.da-init.yaml` — so the person it warns is the one who already
    knows they ran `init` here. Someone with a hand-written `conf.d/` and no
    marker got a screen of green ticks and "Initialization complete!" while
    their thresholds were replaced.

    ⚠️ Naming the overwrite costs nothing and covers both paths, but be
    honest about when it arrives: `_print_summary` runs after every write, so
    that notice is a receipt, not a chance to stop. `--dry-run` is where it
    is still actionable, which is why the preview carries it too.
    """
    root = Path(output_dir)
    if not root.is_dir():
        return set()
    return {str(p.resolve()) for p in root.rglob("*") if p.is_file()}


# ============================================================
# Ownership ledger (issue 1465)
# ============================================================
# `.da-init.yaml` records `files:` — every path this run wrote (output-relative,
# POSIX) and the sha256 of its bytes on disk. It is the ONLY answer to "which
# files are init's": a file at an init path that the ledger does not list is
# the customer's, however much it looks like init output. Before the ledger
# the marker held settings only, so an absent marker meant "no gate at all"
# and a hand-written `_defaults.yaml` was replaced with rc 0 (issue 1465), and
# a `--force` re-run could not tell a hand-tuned threshold from its own output.

_MARKER_REL = '.da-init.yaml'
_LEDGER_KEY = 'files'

# What `_read_ownership` found. `ledger` is the only state whose `files` says
# anything; the other three are three different ways of knowing nothing, kept
# apart so no reader mistakes "cannot tell" for "nothing is edited".
_OWN_ABSENT = 'absent'          # no marker: init owns no file here
_OWN_NO_LEDGER = 'no-ledger'    # marker from before issue 1465
_OWN_UNREADABLE = 'unreadable'  # marker present, `files:` not a str→str map
# #4111: the marker repeats a key in one mapping (`files:` twice, say). It
# supports no claim, like `unreadable`, but is told apart so the run names
# the key instead of saying "no readable ledger" about a file that reads.
_OWN_DUPLICATE_KEY = 'duplicate-key'
_OWN_LEDGER = 'ledger'

# Classification of a file that already sits at a path this run writes.
_EXIST_UNCHANGED = 'unchanged'  # in the ledger, bytes match: init's own output
_EXIST_EDITED = 'edited'        # in the ledger, bytes differ: edited since
_EXIST_UNOWNED = 'unowned'      # ledger does not list it (or there is none)
_EXIST_UNKNOWN = 'unknown'      # a marker exists but its ledger cannot answer
_EXIST_LEDGER_DUPLICATE = 'ledger-duplicate'  # #4111: the marker repeats a key
_EXIST_UNREADABLE = 'unreadable'  # listed, but its bytes cannot be read
_EXIST_NOT_FILE = 'not-a-file'  # a directory or a dangling symlink sits there
_EXIST_OUTSIDE = 'outside'      # its directory resolves outside --output-dir
_EXIST_UNREMOVABLE = 'unremovable'  # stale and unchanged, but unlink failed


class _Ownership(NamedTuple):
    state: str
    files: dict
    #: the repeated key, for `_OWN_DUPLICATE_KEY`
    dup: Optional[DuplicateKeyError] = None


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_ownership(output_dir: str) -> _Ownership:
    """What `.da-init.yaml` says this directory's init owns.

    Never raises: a marker that does not parse is `unreadable`, not a crash
    and not an empty ledger — an empty ledger would read as "init owns
    nothing", which is a claim, while an unparsable one supports no claim.
    """
    marker = Path(output_dir) / _MARKER_REL
    if not marker.is_file():
        return _Ownership(_OWN_ABSENT, {})
    try:
        doc = strict_safe_load(marker.read_text(encoding='utf-8'))
    except DuplicateKeyError as exc:
        # #4111: before the generic branch. PyYAML's default reading kept the
        # LAST copy, so a second `files:` silently replaced the first ledger;
        # which copy is right is not init's to guess.
        return _Ownership(_OWN_DUPLICATE_KEY, {}, exc)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return _Ownership(_OWN_UNREADABLE, {})
    if not isinstance(doc, dict):
        return _Ownership(_OWN_UNREADABLE, {})
    if _LEDGER_KEY not in doc:
        return _Ownership(_OWN_NO_LEDGER, {})
    files = doc[_LEDGER_KEY]
    if not isinstance(files, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and _is_safe_ledger_key(k)
            for k, v in files.items()):
        return _Ownership(_OWN_UNREADABLE, {})
    return _Ownership(_OWN_LEDGER, dict(files))


def _is_safe_ledger_key(rel: str) -> bool:
    """A ledger path init could have written: relative, POSIX, no `..`.

    `.da-init.yaml` is committed to the customer repo, so its keys are input:
    `../x` or `/x` would have issue 1462's removal delete outside --output-dir.
    One such key makes the whole ledger unreadable ("cannot tell"), not a
    smaller ledger — a marker that names it was not written by init.
    """
    if not rel or '\\' in rel or rel.startswith('/') or ':' in rel:
        return False
    return all(part not in ('', '.', '..') for part in rel.split('/'))


def _inside(out: Path, path: Path) -> bool:
    """Whether `path`, symlinks in its directories resolved, is under `out`."""
    try:
        Path(os.path.realpath(path.parent)).relative_to(Path(os.path.realpath(out)))
        return True
    except ValueError:
        return False


def _classify_existing(paths: list[str], output_dir: str,
                       own: _Ownership) -> dict[str, str]:
    """{output-relative POSIX path: _EXIST_*} for each of `paths` already on disk.

    `paths` are the ones this run would write (`_preview_files`); the marker
    itself is not classified — init rewrites it on every run by definition.
    """
    out = Path(output_dir)
    found: dict[str, str] = {}
    for p in paths:
        path = Path(p)
        rel = path.relative_to(out).as_posix()
        if rel == _MARKER_REL:
            continue
        if not path.is_file():
            # Something occupies the path that is not a regular file — a
            # directory, or a symlink to nowhere that a write would follow
            # out of --output-dir. It is not init's whatever the ledger says.
            if path.exists() or path.is_symlink():
                found[rel] = _EXIST_NOT_FILE
            continue
        if own.state == _OWN_LEDGER:
            recorded = own.files.get(rel)
            if recorded is None:
                found[rel] = _EXIST_UNOWNED
                continue
            try:
                digest = _sha256_file(path)
            except OSError:
                # Unreadable is "cannot tell", never "unchanged".
                found[rel] = _EXIST_UNREADABLE
                continue
            found[rel] = _EXIST_UNCHANGED if digest == recorded else _EXIST_EDITED
        elif own.state == _OWN_ABSENT:
            found[rel] = _EXIST_UNOWNED
        elif own.state == _OWN_DUPLICATE_KEY:
            found[rel] = _EXIST_LEDGER_DUPLICATE
        else:
            found[rel] = _EXIST_UNKNOWN
    return found


def _existing_tag(kind: str, is_zh: bool) -> str:
    """The parenthesised note printed after a path that is already on disk."""
    if is_zh:
        return {
            _EXIST_UNCHANGED: '（init 上次產生、未改過）',
            _EXIST_EDITED: '（init 上次產生後被改過）',
            _EXIST_UNOWNED: '（不是 init 產生的）',
            _EXIST_UNKNOWN: '（.da-init.yaml 沒有可讀的檔案清冊，無法判斷是否改過）',
            _EXIST_LEDGER_DUPLICATE: '（.da-init.yaml 有重複的鍵，清冊不能作答，無法判斷是否改過）',
            _EXIST_UNREADABLE: '（讀不到內容，無法判斷是否改過）',
            _EXIST_NOT_FILE: '（不是一般檔案：目錄或懸空的符號連結）',
            _EXIST_OUTSIDE: '（所在目錄經符號連結指到輸出目錄之外）',
            _EXIST_UNREMOVABLE: '（刪除失敗）',
        }[kind]
    return {
        _EXIST_UNCHANGED: ' (init wrote it last time, unchanged)',
        _EXIST_EDITED: ' (edited since init wrote it)',
        _EXIST_UNOWNED: ' (not written by init)',
        _EXIST_UNKNOWN: (' (.da-init.yaml has no readable file ledger: '
                         'cannot tell whether it was edited)'),
        _EXIST_LEDGER_DUPLICATE: (' (.da-init.yaml repeats a key, so its ledger '
                                  'cannot answer: cannot tell whether it was edited)'),
        _EXIST_UNREADABLE: (' (cannot be read: cannot tell whether it was '
                            'edited)'),
        _EXIST_NOT_FILE: ' (not a regular file: a directory or a dangling symlink)',
        _EXIST_OUTSIDE: ' (its directory resolves outside --output-dir through a symlink)',
        _EXIST_UNREMOVABLE: ' (could not be removed)',
    }[kind]


class _Stale(NamedTuple):
    """Files init wrote on an earlier run that this run does not write.

    `known` is False when the marker has no usable ledger: then nothing can
    be said about what init wrote before, and nothing is removed — which is
    not the same as "nothing is stale". `remove` (unchanged since init wrote
    them) are deleted by a run that has --force; `keep` maps the rest to why
    they stay (`_EXIST_EDITED`, `_EXIST_UNREADABLE`, `_EXIST_NOT_FILE`).
    """
    known: bool
    remove: list
    keep: dict
    #: #4111: why it is not known, when the marker repeats a key
    dup: Optional[DuplicateKeyError] = None


def _still_generated(config: dict, output_dir: str,
                     plan: '_ConfdPlan') -> set[str]:
    """Output-relative paths this configuration generates (marker excluded).

    The preview set, plus the root `.gitlab-ci.yml` whenever the GitLab leg
    is selected: init writes that shell only when there is none yet, so a
    re-run with the same --ci does not list it, yet still needs it.
    """
    out = Path(output_dir)
    paths = {Path(p).relative_to(out).as_posix()
             for p in _preview_files(config, output_dir, plan)}
    if config['ci'] in ('gitlab', 'both'):
        paths.add(_GL_ROOT_SHELL_REL.as_posix())
    paths.discard(_MARKER_REL)
    return paths


def _stale_files(config: dict, output_dir: str, plan: '_ConfdPlan',
                 own: _Ownership) -> Optional[_Stale]:
    """Issue 1462: what the previous run's ledger lists and this run drops.

    None when there is no marker (init owns nothing, so nothing of it can be
    stale). A ledger path whose file is already gone is not stale.
    """
    if own.state == _OWN_ABSENT:
        return None
    if own.state != _OWN_LEDGER:
        return _Stale(False, [], {}, own.dup)
    out = Path(output_dir)
    keep_now = _still_generated(config, output_dir, plan)
    remove: list = []
    keep: dict = {}
    for rel in sorted(set(own.files) - keep_now):
        path = out / rel
        if not _inside(out, path):
            keep[rel] = _EXIST_OUTSIDE
            continue
        if not path.is_file():
            if path.exists() or path.is_symlink():
                keep[rel] = _EXIST_NOT_FILE
            continue
        try:
            digest = _sha256_file(path)
        except OSError:
            keep[rel] = _EXIST_UNREADABLE
            continue
        if digest == own.files[rel]:
            remove.append(rel)
        else:
            keep[rel] = _EXIST_EDITED
    return _Stale(True, remove, keep)


def _marker_duplicate_key_text(exc: DuplicateKeyError, is_zh: bool, *,
                               done: bool = False) -> str:
    """#4111: what a run says when `.da-init.yaml` repeats a key.

    Before any write (the refusal, the preview: `done=False`) it asks for the
    key to be merged and the run repeated. After a `--force` run (`done=True`)
    the marker has been rewritten — the repeated key is gone and the new
    ledger lists only this run's files — so "merge and re-run" would point at
    nothing; it says instead that what init generated before can no longer
    be traced, and what to check by hand.
    """
    where = _duplicate_key_where(exc, is_zh)
    if done:
        if is_zh:
            return (f"⚠️ {_MARKER_REL} 原本{where}，init 無法採信其中任何一段清冊："
                    f"先前產生、這次不再產生的檔量不到，一個都沒刪。{_MARKER_REL} "
                    f"已依這次的結果重寫，新清冊只記這次寫的檔，所以那些檔從此無法"
                    f"追溯，之後的執行也找不到——請自行檢查 conf.d/ 與 CI、"
                    f"kustomize 檔裡有沒有已不需要的。")
        return (f"⚠️ {_MARKER_REL} {where}, so init could trust neither copy of "
                f"its file ledger: files it generated before and no longer "
                f"generates cannot be found, and none was removed. "
                f"{_MARKER_REL} has been rewritten from this run, and the new "
                f"ledger lists only what this run wrote, so those files can no "
                f"longer be traced and later runs cannot find them either: check "
                f"conf.d/ and the CI and kustomize files for ones you no longer "
                f"need.")
    if is_zh:
        return (f"⚠️ {_MARKER_REL} {where}。YAML 不允許同一個 mapping 裡有重複"
                f"的鍵（寬鬆的讀法會靜默只取後者，前一段等於消失）；init 不猜"
                f"哪一段才對，把檔案清冊當成讀不到：不據它刪任何檔，也無法點名"
                f"改過的檔。請先把重複的鍵合併成一個，再重跑。")
    return (f"⚠️ {_MARKER_REL} {where}. YAML does not allow a key twice in one "
            f"mapping (a lax reader silently keeps the last one and the earlier "
            f"block vanishes). init will not guess which one is right and "
            f"treats the file ledger as unreadable: what init generated before "
            f"cannot be known, none is removed, and edited files cannot be "
            f"named. Merge the duplicate into one key, then re-run.")


def _stale_lines(stale: Optional[_Stale], is_zh: bool, *,
                 done: bool) -> list[str]:
    """What the preview (`done=False`) or the summary (`done=True`) says."""
    if stale is None:
        return []
    if not stale.known and stale.dup is not None:
        return [_marker_duplicate_key_text(stale.dup, is_zh, done=done)]
    if not stale.known:
        return [("⚠️ .da-init.yaml 沒有可讀的檔案清冊：無法得知 init 先前產生過"
                 "哪些檔，這次不再產生的檔量不到，一個都不刪。之後的執行也"
                 "找不到它們（新清冊只記這次寫的檔）——請自行檢查 conf.d/ 與 "
                 "CI、kustomize 檔裡有沒有已不需要的。") if is_zh else
                ("⚠️ .da-init.yaml has no readable file ledger: what init "
                 "generated before cannot be known, so files it no longer "
                 "generates cannot be found, and none is removed. Later runs "
                 "cannot find them either (the new ledger lists only what "
                 "this run writes): check conf.d/ and the CI and kustomize "
                 "files for ones you no longer need.")]
    lines = []
    for rel in stale.remove:
        if is_zh:
            lines.append(f"{rel}（stale：不再產生；init 上次產生、未改過 → "
                         + ("已刪除）" if done else "會刪除）"))
        else:
            lines.append(f"{rel} (stale: no longer generated; unchanged since "
                         "init wrote it → " + ("removed)" if done
                                               else "would be removed)"))
    for rel, kind in sorted(stale.keep.items()):
        why = _existing_tag(kind, is_zh).strip()
        if is_zh:
            lines.append(f"{rel}（stale：不再產生）{why} → 保留，請自行處理")
        else:
            lines.append(f"{rel} (stale: no longer generated) {why} → kept; "
                         "remove it yourself if it is no longer needed")
    return lines


def _remove_stale_outside_confd(out: Path, rels: list,
                                failed: Optional[dict] = None) -> list[str]:
    """Unlink init-owned, unchanged files outside conf.d/ and the directories
    that empties, never at or above `out`. conf.d/ deletions go through the
    da-guard batch instead (ADR-036 §2). Returns the removed paths.

    Never raises: a file that cannot be removed goes into `failed` ({rel:
    reason}) and the run goes on to write the marker — stopping here would
    leave conf.d already changed and the ledger describing the old tree.
    """
    removed = []
    root = Path(os.path.realpath(out))
    for rel in rels:
        path = out / rel
        if not _inside(out, path):
            (failed if failed is not None else {})[rel] = 'outside --output-dir'
            continue
        try:
            path.unlink()
        except OSError as exc:
            (failed if failed is not None else {})[rel] = exc.strerror or str(exc)
            continue
        removed.append(str(path))
        parent = path.parent
        while True:
            if parent.is_symlink() or not parent.is_dir():
                break
            real = Path(os.path.realpath(parent))
            if real == root or root not in real.parents:
                break
            # rmdir removes only an EMPTY directory (ENOTEMPTY otherwise):
            # trying it is the emptiness test, with no listing to race and
            # no conf.d-style flat scan for the enumeration contract to flag.
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return removed


def _refuse_unowned(existing: dict[str, str]) -> None:
    """Issue 1465: with no marker, init owns no file, so it overwrites none.

    Called only when there is no `.da-init.yaml` and no `--force`: a marker
    without `--force` is refused earlier by `_check_existing_init`. Exits
    EXIT_VIOLATION before any write.
    """
    unowned = sorted(r for r, k in existing.items()
                     if k in (_EXIST_UNOWNED, _EXIST_NOT_FILE))
    if not unowned:
        return
    is_zh = _LANG == 'zh'
    if is_zh:
        print("⚠️  這個目錄沒有 .da-init.yaml，但下列 init 會寫的路徑已經有檔案：",
              file=sys.stderr)
    else:
        print("⚠️  There is no .da-init.yaml here, but these paths init "
              "writes already hold files:", file=sys.stderr)
    for rel in unowned:
        print(f"     {rel}", file=sys.stderr)
    if is_zh:
        print("   沒有 .da-init.yaml 就表示這些檔不是 init 的，init 不覆寫它們。"
              "加上 --force 會把它們全部取代（手調的閾值會遺失，沒有備份）；"
              "先用 --dry-run 看清楚。未寫入任何檔案。", file=sys.stderr)
    else:
        print("   Without .da-init.yaml these files are not init's, and init "
              "does not overwrite them. --force replaces all of them "
              "(hand-tuned thresholds are lost, with no backup); preview with "
              "--dry-run first. Nothing was written.", file=sys.stderr)
    sys.exit(EXIT_VIOLATION)


class _ConfdWriteRefused(ValueError):
    """A conf.d file of this run that cannot be sent to `da-guard write`: an
    input no comment can carry, a value with no edit-contract type; raised
    before any file of the run is written."""


def _write_confd(conf_dir: Path, files: list,
                 delete: Optional[list] = None) -> None:
    """`files` (`_lib_confedit.NewFile`) in one `da-guard write` batch under
    *conf_dir*, each replacing what is at its path. Raises _ConfdWriteRefused
    for a file that cannot be sent; a batch da-guard does not write ends the
    run in `_lib_confedit.write_all_or_exit` (every refused file named, exit
    2; a write stopped part-way names the files left)."""
    entries = []
    for f in files:
        try:
            entries.append(f.entry(replace=True))
        except ValueError as exc:
            raise _ConfdWriteRefused(f"conf.d/{f.rel}: {exc}; nothing was written") from None
    # A conf.d that is already not servable is not written into (#3206; the
    # plan read it first, so this holds for the tree as it is now).
    _lib_write_check.require_output_tree(conf_dir)
    # Issue 1462: init-owned stale conf.d files, deleted in the SAME batch —
    # judged with the writes, all or none — each on the precondition that it
    # still declares exactly its tenant.
    entries.extend(delete or [])
    if not entries:
        return
    # da-guard's --config-dir: made only when the batch is sent, and removed
    # again (left empty) when it is not written — a failed run leaves no
    # output directory behind (#3206).
    _lib_confedit.write_all_or_exit(
        conf_dir, entries, tool="init_project",
        make_root=lambda: ensure_dir_or_die(conf_dir, flag="-o/--output-dir"))


def run_init(config: dict, output_dir: str,
             plan: Optional[_ConfdPlan] = None,
             prune: Optional[list] = None,
             prune_failed: Optional[dict] = None) -> list[str]:
    """Generate all files based on config. Returns list of created file paths.

    `prune` (issue 1462) is `_stale_files(...).remove`: output-relative paths
    init wrote earlier, unchanged since, that this configuration no longer
    generates. They are deleted — conf.d/ ones in the same da-guard batch as
    the writes, the rest after them. Only the CLI passes it (with --force);
    a direct caller that passes nothing deletes nothing.

    `plan` is `_plan_confd(config, output_dir)`, taken before any write; the
    CLI passes the one it already reported. A plan with conflicts raises
    `ValueError` here before the first write, so a caller passing a config
    dict cannot get the half-written tree the CLI refuses (#1942).
    """
    created: list[str] = []

    ci = config['ci']
    deploy = config['deploy']
    rule_packs = config['rule_packs']
    tenants = config['tenants']
    namespace = config['namespace']
    da_tools_image = config['da_tools_image']
    # issue 1349: GitOps Native Mode is refused, not silently ignored. Its
    # overlay patched `Deployment/threshold-exporter`, which the kustomize tree
    # never contains (the Deployment is the Helm chart's), so it applied only
    # the ConfigMap. Refuse here too, not only in the CLI, so a caller passing a
    # config dict cannot get the old no-op tree.
    if config.get('config_source', 'configmap') != 'configmap':
        raise ValueError(_GIT_MODE_REFUSAL)
    # issue 1454 C. Computed ONCE per run and threaded into every generator
    # that emits a repo-root-relative path. Empty for a root install, which is
    # every path in those templates' native shape.
    offset = _output_offset(output_dir)
    if plan is None:
        plan = _plan_confd(config, output_dir)
    if plan.conflicts:
        raise ValueError(_conflict_message(plan, is_zh=False))
    # Issue 1465: read before step 1 — the marker is rewritten in step 5.
    previous = _read_ownership(output_dir)
    _refuse_unwritable_targets(config, output_dir, plan)

    # ── 1. conf.d/ ─────────────────────────────────────────
    # #1942: only the carriers the plan leaves to init. A tenant another file
    # already declares, and `_defaults.yaml` when the customer's defaults are
    # in another spelling, are never written — see `_plan_confd`.
    out = Path(output_dir)
    conf_dir = out / 'conf.d'

    confd_files: list = []
    try:
        if plan.write_defaults:
            confd_files.append(_defaults_file(rule_packs, namespace))
        for tenant in plan.generate:
            confd_files.append(_tenant_file(tenant, rule_packs))
    except ValueError as exc:  # an input no conf.d comment can carry
        raise _ConfdWriteRefused(f"{exc}; nothing was written") from None
    # ADR-036 §2 (#2906, #3206 10c-3): Go writes conf.d. Every conf.d file of
    # this run goes to ONE `da-guard write` batch, before any other file of
    # the run is written: the tree is judged once with all of them in place
    # and all or none are written. Each replaces what is at its path, as init
    # always has (`--force` rewrites both files; a fresh path is a create).
    # A value with no edit-contract type raises _ConfdWriteRefused (the CLI:
    # rc 2, nothing written); a batch da-guard does not write — refused, a
    # caller error, no usable da-guard, a write stopped part-way (the files
    # left named) — exits 2 in `_lib_confedit.write_all_or_exit`.
    prune = list(prune or [])
    confd_prune = [r for r in prune if r.startswith('conf.d/')]
    _write_confd(conf_dir, confd_files, delete=[
        _lib_confedit.delete_entry(r[len('conf.d/'):],
                                   tenants=[Path(r).stem])
        for r in confd_prune])
    for f in confd_files:
        created.append(str(conf_dir / f.rel))

    # ── 2. CI/CD pipelines ─────────────────────────────────
    if ci in ('github', 'both'):
        _write_file(
            str(out / _GH_WORKFLOW_REL),
            _gen_github_actions(
                namespace, da_tools_image, deploy,
                offset=offset,
            ),
            created,
        )

    if ci in ('gitlab', 'both'):
        _write_file(
            str(out / _GL_PIPELINE_REL),
            _gen_gitlab_ci(
                namespace, da_tools_image, deploy,
                offset=offset,
            ),
            created,
        )
        # #1357 — the pipeline above is inert on its own. Give GitLab the one
        # path it looks at, unless the customer already has one, in which case
        # `_print_summary` prints the include for them to paste. ⛔ The
        # skip must stay silent HERE and loud THERE: appending `created` for a
        # file we did not write would make the summary, the dry run and
        # `--force`'s blast radius all overstate what happened.
        if _gitlab_root_shell_is_needed(output_dir):
            _write_file(
                str(out / _GL_ROOT_SHELL_REL),
                _gen_gitlab_root_shell(),
                created,
            )

    # ── 3. Kustomize overlays ──────────────────────────────
    # ── 2b. environments/prod/values.yaml (--deploy helm) ──
    # issue 1454 B: both apply stages already passed `-f
    # environments/prod/values.yaml` and no code path created it, so the
    # customer's first manual deploy died on `no such file or directory`.
    # #4477: both deploys end in `helm upgrade -f` this file (the kustomize
    # one with the committed shards' values beside it).
    _write_file(
        str(out / _HELM_VALUES_REL),
        _gen_helm_values(),
        created,
    )

    if deploy == 'kustomize':
        # #4570: the one place the namespace, out-dir and name are said.
        _write_file(
            str(out / _RENDER_CONFIG_REL),
            _gen_render_config(namespace),
            created,
        )
        kust_base = out / 'kustomize' / 'base'
        _write_file(
            str(kust_base / 'kustomization.yaml'),
            _gen_kustomize_base(),
            created,
        )
        _write_file(
            str(kust_base / 'README.md'),
            _gen_kustomize_base_readme(),
            created,
        )

        for env_name in ('dev', 'prod'):
            _write_file(
                str(out / 'kustomize' / 'overlays' / env_name / 'kustomization.yaml'),
                _gen_kustomize_overlay(env_name),
                created,
            )

    # ── 3b. conf.d's split, committed (--deploy kustomize, #4477) ──
    # After conf.d/ is final: the split is of the tree as written.
    render_problem = None
    if deploy == 'kustomize':
        rendered, render_problem = _render_kustomize_shards(out / 'conf.d', namespace)
        if rendered:  # both or neither; each target was judged writable up front
            _write_file(str(out / _RENDERED_REL / 'configmaps.yaml'),
                        rendered['configmaps.yaml'], created)
            _write_file(str(out / _RENDERED_REL / 'values.yaml'),
                        rendered['values.yaml'], created)
        if render_problem is not None:
            print(f"WARN: init_project: conf.d/ could not be split into ConfigMap "
                  f"shards, so {_RENDERED_REL}/ was not written; the CI validate "
                  f"job fails on the same tree until it can. Fix conf.d/, then run "
                  f"`da-tools guard confd-split --config-dir conf.d --render-config "
                  f"{_RENDER_CONFIG_REL}` and "
                  f"commit the result. da-guard: {render_problem}", file=sys.stderr)

    # ── 4. Pre-commit config ───────────────────────────────
    _write_file(
        str(out / '.pre-commit-config.da.yaml'),
        _gen_precommit_snippet(da_tools_image, offset, deploy == 'kustomize'),
        created,
    )

    # ── 4b. Stale files (issue 1462) ───────────────────────
    # After every write, so a run stopped part-way never removed anything it
    # was replacing; before the marker, so the ledger below no longer lists
    # them (the carry-over keeps only files still on disk).
    _remove_stale_outside_confd(
        out, [r for r in prune if not r.startswith('conf.d/')], prune_failed)

    # ── 5. Marker file ─────────────────────────────────────
    # issue 1465: the ledger hashes what is ON DISK after the writes, not the
    # strings handed to them — conf.d goes through `da-guard write`, and the
    # bytes a later run compares against are the bytes that landed.
    #
    # An entry the previous ledger holds for a file this run did NOT write but
    # that is still on disk is carried over with its ORIGINAL digest: init
    # wrote it, and a later run must still name it edited (a tenant dropped
    # from --tenants, the root .gitlab-ci.yml written only on the first run).
    # Dropping it would turn init's own file into "not written by init".
    ledger = {rel: digest for rel, digest in previous.files.items()
              if (out / rel).is_file()} if previous.state == _OWN_LEDGER else {}
    ledger.update({Path(p).relative_to(out).as_posix(): _sha256_file(Path(p))
                   for p in created})
    _write_file(
        str(out / _MARKER_REL),
        _gen_da_init_marker(ci, deploy, rule_packs, tenants,
                            declared_elsewhere=plan.skipped, files=ledger),
        created,
    )

    return created


def _as_typed_here(output_dir: str, rel: str) -> str:
    """`rel` (output-relative POSIX) spelled for a reader standing where init ran.

    ⛔ The next steps used to print output-relative paths. From `-o alerting`
    the reader is still at the repository root, so the copied
    `validate-config --config-dir conf.d/` answered `config-dir not found`,
    rc=2, and "Edit conf.d/t1.yaml" opened a new, empty file. The guide's
    docker prefix mounts the current directory (`-v $(pwd):/workspace -w
    /workspace`), so the current directory is the base every printed path must
    use. Without `-o` both bases coincide and the spelling is unchanged.

    ⛔ `abspath`, not `resolve()`: a symlinked `-o alerting` must print as the
    reader typed it, not as the link's target. ⛔ Never raise: this runs after
    every file is written, so a failure here turned a finished init into rc=1.
    A deleted cwd (`getcwd` → FileNotFoundError) or a Windows cross-drive
    `-o D:\\x` from C: (`relpath` → ValueError) falls back to the `-o`
    spelling. ⚠️ A result that climbs out of the cwd (`../elsewhere/…`) is
    right for a bare invocation but is not inside the docker prefix's
    `$(pwd)` mount; that case is left as printed, not rewritten.
    """
    trail = '/' if rel.endswith('/') else ''
    target = os.path.join(output_dir, rel)
    try:
        here = os.path.relpath(os.path.abspath(target), os.getcwd())
    except (OSError, ValueError):
        here = target
    return Path(here).as_posix() + trail


def _print_summary(created: list[str], output_dir: str, config: dict,
                   pre_existing: set[str] | None = None,
                   plan: Optional[_ConfdPlan] = None,
                   existing: Optional[dict[str, str]] = None,
                   stale: Optional[_Stale] = None) -> None:
    """Print post-init summary.

    `plan` is the `_plan_confd` result the run wrote from; `None` means the
    run left nothing to the customer (every tenant and `_defaults.yaml`
    generated). It is never re-derived here: after the writes the tree no
    longer shows what the run found (#1942).
    """
    is_zh = _LANG == 'zh'
    if plan is None:
        plan = _ConfdPlan(list(config['tenants']), {}, [], [], {})

    print()
    print("=" * 60)
    print("  初始化完成！" if is_zh else "  Initialization complete!")
    print("=" * 60)
    print()
    print(f"  {'產生的檔案' if is_zh else 'Generated files'}: {len(created)}")
    print(f"  {'輸出目錄' if is_zh else 'Output directory'}: {output_dir}")
    print()

    overwritten = []
    for f in created:
        # POSIX separators, like every other path this summary prints.
        rel = Path(f).relative_to(output_dir).as_posix()
        if pre_existing and str(Path(f).resolve()) in pre_existing:
            overwritten.append(rel)
            # Issue 1465: the ledger class, taken before the writes.
            tag = _existing_tag(existing[rel], is_zh) if existing and rel in existing else ''
            print(f"  ✓ {rel}" + ("（已覆寫）" if is_zh else " (overwritten)") + tag)
        else:
            print(f"  ✓ {rel}")

    if overwritten:
        print()
        if is_zh:
            print(f"  ⚠️  上列 {len(overwritten)} 個檔案在此之前就存在，"
                  f"內容已被取代，沒有備份。")
            print("     若其中有你手動調整過的閾值，請從版本控制取回"
                  f"（例如 git checkout -- {_as_typed_here(output_dir, 'conf.d/')}）。")
        else:
            print(f"  ⚠️  {len(overwritten)} of the files above already "
                  f"existed and were replaced. No backup was made.")
            print("     If any held hand-tuned thresholds, recover them from "
                  f"version control (e.g. git checkout -- "
                  f"{_as_typed_here(output_dir, 'conf.d/')}).")
        edited = sorted(r for r in overwritten
                        if existing and existing.get(r) == _EXIST_EDITED)
        if edited:
            print("     " + ("其中這些是 init 上次產生後被改過的：" if is_zh else
                             "Of those, edited since init wrote them:")
                  + " " + ", ".join(edited))

    # Issue 1462: what init wrote before and this run no longer generates.
    stale_lines = _stale_lines(stale, is_zh, done=True)
    if stale_lines:
        print()
        print("  " + ("上次由 init 產生、這次不再產生：" if is_zh else
                      "Generated by init before, no longer generated:"))
        for line in stale_lines:
            print(f"  ✗ {line}")

    # #1942: what the run did NOT write, and why — the receipt for the skip
    # notices already printed on stderr.
    skip_lines = _plan_notice_lines(plan, is_zh,
                                    str(Path(output_dir) / 'conf.d'))
    if skip_lines:
        print()
        print("  " + ("未產生（可能已由你既有的檔案宣告，原封不動）：" if is_zh else
                      "Not generated (possibly declared by your own files, "
                      "left untouched):"))
        for line in skip_lines:
            print(f"  ↷ {line}")

    # Show auto-enabled packs
    auto = _auto_enabled_rule_packs()
    if auto:
        print()
        tag = "自動啟用的 Rule Pack" if is_zh else "Auto-enabled Rule Packs"
        print(f"  {tag}: {', '.join(auto)}")

    print()
    print("─" * 60)
    print("  " + ("下一步：" if is_zh else "Next steps:"))
    print()

    step = 1
    if config['deploy'] == 'kustomize':
        # #4477 (ADR-042): rendered/ is conf.d's split, committed; the CI
        # validate job fails when it is not.
        rendered_rel = _as_typed_here(output_dir, _RENDERED_REL + '/')
        if is_zh:
            print(f"  {step}. 每次改完 conf.d/ 都重新切片並把 {rendered_rel} 一起 commit"
                  f"（pre-commit hook da-render-shards 會自動做；CI 會重切並比對，"
                  f"不一致就擋）：")
        else:
            print(f"  {step}. After every conf.d/ change, re-split it and commit "
                  f"{rendered_rel} with it (the pre-commit hook da-render-shards "
                  f"does this; CI re-splits and fails on any difference):")
        print(f"     da-tools guard confd-split --config-dir "
              f"{shlex.quote(_as_typed_here(output_dir, 'conf.d'))} --render-config "
              f"{shlex.quote(_as_typed_here(output_dir, _RENDER_CONFIG_REL))}")
        step += 1

    # ⛔ Point at the file that carries the defaults. When the run skipped
    # `_defaults.yaml` (#1942) that is the customer's own carrier; naming the
    # init spelling would send them to a file that does not exist — or,
    # created by hand, one that silently shadows theirs.
    defaults_rel = _as_typed_here(
        output_dir, plan.defaults_carriers[0] if plan.defaults_carriers
        else 'conf.d/_defaults.yaml')
    if is_zh:
        print(f"  {step}. 編輯 {defaults_rel} — 調整平台預設閾值")
    else:
        print(f"  {step}. Edit {defaults_rel} — adjust platform default thresholds")
    step += 1

    # Only the tenants this run generated: a skipped tenant's carrier is the
    # customer's own file, already listed above.
    for t in plan.generate:
        tenant_rel = _as_typed_here(output_dir, f'conf.d/{t}.yaml')
        if is_zh:
            print(f"  {step}. 編輯 {tenant_rel} — 設定租戶覆寫閾值與路由")
        else:
            print(f"  {step}. Edit {tenant_rel} — set tenant override thresholds and routing")
        step += 1

    precommit_rel = _as_typed_here(output_dir, '.pre-commit-config.da.yaml')
    if is_zh:
        print(f"  {step}. 把 {precommit_rel} 裡的 `- repo: local` 這一項，"
              f"接進你既有 .pre-commit-config.yaml 的 repos: 清單（整份貼上會覆蓋掉原有 hook）")
    else:
        print(f"  {step}. Copy the `- repo: local` item from {precommit_rel} "
              f"into your existing repos: list (pasting the file whole drops your hooks)")
    step += 1

    # ⛔ The apply stage cannot succeed as delivered and NOTHING said so. Every
    # deploy method's apply job talks to a cluster (or to an Argo CD server),
    # and the generator emits no `KUBECONFIG`, no secret reference, no login
    # step — by design, because those are the customer's own credentials. But
    # "by design" was only ever true inside this file: the summary listed
    # thresholds, pre-commit and CI wiring, then said "commit and push",
    # leaving the first manual deploy to fail with `connection refused` (or
    # `argocd: not logged in`) and nothing to connect that to a missing step.
    #
    # ⚠️ Deliberately named as a step rather than half-wired: a guessed secret
    # name is a wrong answer that looks like an answer, and credentials are the
    # one thing this tool must not invent.
    # ⛔ The third element exists because the first version of this step said
    # "or the first manual deploy fails on connection" — asserting credentials
    # were the LAST thing missing. For `--deploy helm` the first failure was
    # `open environments/prod/values.yaml: no such file` (a file this generator
    # now writes as a skeleton, #1454 B), i.e. BEFORE any connection is
    # attempted. `--deploy argocd` was the extreme case — the prerequisite was
    # an ArgoCD Application this generator never created — and it is why that
    # method is retired rather than patched (#1351).
    _apply_needs = {
        'kustomize': ('kubectl / helm', 'KUBECONFIG',
                      f'pipeline 裡釘的 threshold-exporter chart（{THRESHOLD_EXPORTER_CHART_VERSION}）'
                      '認得 thresholdConfig.configMaps（含 issue 4477 的版本）；'
                      '不認得時 apply 階段會直接拒絕',
                      f'the threshold-exporter chart the pipeline pins '
                      f'({THRESHOLD_EXPORTER_CHART_VERSION}) to mount '
                      'thresholdConfig.configMaps (a release that includes issue '
                      '4477); the apply stage refuses one that does not'),
        # #4477: conf.d/ deploys as ConfigMap shards, so the target needs a
        # chart that mounts them — the pinned one, until the next release
        # cuts one that does, does not; the apply stage refuses it by name.
        'helm': ('kubectl / helm', 'KUBECONFIG',
                 f'pipeline 裡釘的 threshold-exporter chart（{THRESHOLD_EXPORTER_CHART_VERSION}）'
                 '認得 thresholdConfig.configMaps（含 issue 4477 的版本）；'
                 '不認得時 apply 階段會直接拒絕',
                 f'the threshold-exporter chart the pipeline pins '
                 f'({THRESHOLD_EXPORTER_CHART_VERSION}) to mount '
                 'thresholdConfig.configMaps (a release that includes issue '
                 '4477); the apply stage refuses one that does not'),
    }.get(config.get('deploy'),
          ('kubectl', 'KUBECONFIG', '目標叢集可連線', 'a reachable cluster'))
    if is_zh:
        print(f"  {step}. ⚠️ Apply 階段需要你自己提供叢集憑證——產生出來的 "
              f"pipeline 刻意不含任何憑證。請在你的 CI 設定 "
              f"{_apply_needs[1]}（{_apply_needs[0]} 會用到）。"
              f"⚠️ 憑證是**必要條件之一**，不保證 apply 就能跑：這一步還需要"
              f"目標端已備妥（{_apply_needs[2]}）")
    else:
        print(f"  {step}. ⚠️ The apply stage needs cluster credentials you "
              f"supply — the generated pipeline deliberately contains none. "
              f"Set {_apply_needs[1]} in your CI (that is what "
              f"{_apply_needs[0]} uses). ⚠️ Credentials are ONE prerequisite, "
              f"not a guarantee the apply runs: it also needs "
              f"{_apply_needs[3]}")
    step += 1

    # ── CI wiring (#1357) ──────────────────────────────────
    # ⛔ "Did we write it" comes from `created`, never from the disk: by the
    # time this runs the file exists either way, so a second existence check
    # here would report our own shell as the customer's pre-existing pipeline.
    # Only the remaining question — is a file we did NOT write already wired —
    # is answered by reading, and then only to choose a sentence.
    ci_sel = config.get('ci', 'both')
    gl_root_written = str(Path(output_dir) / _GL_ROOT_SHELL_REL) in created
    gl_status = (_GL_ROOT_CREATE if gl_root_written
                 else _gitlab_root_shell_status(output_dir))
    # Does the customer's root file actually carry an `include:` key? Only
    # used to choose a sentence — never to claim the pipeline is wired.
    gl_has_key = False
    if not gl_root_written:
        try:
            _body = (Path(output_dir) / _GL_ROOT_SHELL_REL).read_text(
                encoding='utf-8', errors='replace')
        except OSError:
            _body = ''
        gl_has_key = bool(_GL_INCLUDE_KEY_RE.search(_body))
    # ⛔ Every state except "we wrote it" and "already wired" leaves the
    # customer with work to do, so this list must be the complement of those
    # two — enumerating the needs-work states instead is how NEEDS_CONVERT got
    # added later and silently inherited "CI will automatically validate".
    # ⛔ Complement, not an enumeration of needs-work states — enumerating is
    # how NEEDS_CONVERT silently inherited "CI will automatically validate".
    # The subdirectory case is unfinished work too: whatever we wrote, the
    # repository root does not include it yet.
    repo_root = _enclosing_repo_root(output_dir)
    gl_in_subdir = repo_root is not None
    gl_subdir_wired = (gl_in_subdir and _gitlab_root_includes(
        repo_root, Path(output_dir).resolve()))
    # ⛔ In a subdirectory the LOCAL status is meaningless — `gl_status` reads
    # `<output_dir>/.gitlab-ci.yml`, a path GitLab never looks at. The only
    # question that matters there is whether the REPOSITORY root includes us.
    # Mixing the two made a correctly-wired subdir repo get "nothing to do"
    # on one line and "you still have work" on the next.
    if gl_in_subdir:
        # ⛔ GitHub is unconditionally unfinished in a subdirectory: its
        # workflow must be MOVED to the repository root and there is no
        # `include:` indirection to rescue it. Deriving this solely from the
        # GitLab question meant a run could warn "GitHub is NOT wired" and
        # then close with "will automatically validate your config" — the
        # contradiction the non-subdir path was fixed for, still live here.
        gh_selected = ci_sel in ('github', 'both')
        gl_selected = ci_sel in ('gitlab', 'both')
        gl_needs_manual = gh_selected or (gl_selected and not gl_subdir_wired)
    else:
        gl_needs_manual = (ci_sel in ('gitlab', 'both')
                           and not gl_root_written
                           and gl_status != _GL_ROOT_ALREADY_WIRED)

    if ci_sel in ('github', 'both'):
        # ⛔ GitHub needs this warning MORE than GitLab, not less. GitLab at
        # least has `include:`, so a pipeline in a subdirectory can be
        # rescued from the root; GitHub Actions loads
        # `<repo-root>/.github/workflows/` and nothing else, with no
        # indirection to recover it. A workflow written one level down is
        # simply inert, so "GitHub wiring done" there is a clean bill of
        # health for something that will never run — #1357's shape, on the
        # leg that has no remedy.
        if repo_root is not None:
            rel = Path(output_dir).resolve().relative_to(repo_root)
            if is_zh:
                print(f"  {step}. ⚠️ GitHub 尚未接線：workflow 產在 "
                      f"`{rel.as_posix()}/` 底下，而 GitHub Actions 只會載入 "
                      f"**repo 根目錄**的 `.github/workflows/`。請把 "
                      f"`{(rel / _GH_WORKFLOW_REL).as_posix()}` 移到 "
                      f"`{_GH_WORKFLOW_REL.as_posix()}`"
                      f"（GitHub 沒有 include 機制可以繞過這件事）")
            else:
                print(f"  {step}. ⚠️ GitHub is NOT wired: the workflow was "
                      f"written under `{rel.as_posix()}/`, and GitHub Actions "
                      f"loads only the **repository root** "
                      f"`.github/workflows/`. Move "
                      f"`{(rel / _GH_WORKFLOW_REL).as_posix()}` to "
                      f"`{_GH_WORKFLOW_REL.as_posix()}` — GitHub has no "
                      f"`include:` mechanism to work around this.")
        elif is_zh:
            print(f"  {step}. GitHub 接線已完成：{_GH_WORKFLOW_REL.as_posix()} "
                  f"位於 GitHub Actions 會自動載入的目錄")
        else:
            print(f"  {step}. GitHub wiring done: {_GH_WORKFLOW_REL.as_posix()} "
                  f"sits where GitHub Actions auto-loads it")
        step += 1

    if ci_sel in ('gitlab', 'both'):
        # ⛔ Every GitLab claim below is about the REPOSITORY root, which is
        # the only path GitLab auto-loads. If we were pointed at a
        # subdirectory, none of them is true of the repo — say so instead of
        # asserting wiring we did not do.
        if repo_root is not None and _gitlab_root_includes(
                repo_root, Path(output_dir).resolve()):
            # ⛔ Check the REAL root file before instructing. The subdir
            # branch used to take precedence over every other state and
            # never looked at the repository root at all, so a customer who
            # had already wired the subdirectory path correctly was told to
            # add a line their file already contains.
            rel = Path(output_dir).resolve().relative_to(repo_root)
            if is_zh:
                print(f"  {step}. GitLab 接線已就緒：repo 根目錄的 "
                      f"{_GL_ROOT_SHELL_REL.as_posix()} 已經 include 了 "
                      f"`{(rel / _GL_PIPELINE_REL).as_posix()}`（未修改），"
                      f"無需額外動作")
            else:
                print(f"  {step}. GitLab wiring already in place: the "
                      f"repository-root {_GL_ROOT_SHELL_REL.as_posix()} "
                      f"already includes "
                      f"`{(rel / _GL_PIPELINE_REL).as_posix()}` "
                      f"(left untouched) — nothing to do")
        elif repo_root is not None:
            rel = Path(output_dir).resolve().relative_to(repo_root)
            want = (rel / _GL_PIPELINE_REL).as_posix()
            # ⛔ Same machinery as the non-subdir leg. This branch used to
            # print an unconditional bare list item without looking at the
            # file at all — which is the destructive fragment this module was
            # rewritten twice to eliminate, reintroduced for the subdirectory
            # case. Measured: on a repo with NO root pipeline it produced a
            # top-level sequence (GitLab requires a hash, so the pipeline
            # still never ran), and on a root file whose `include:` is a
            # scalar / flow list / single mapping it was a syntax error that
            # took the customer's ENTIRE root pipeline down.
            root_status = _classify_root_file(
                repo_root / _GL_ROOT_SHELL_REL, want)
            if root_status == _GL_ROOT_DUPLICATE_KEY:
                # #4111: no snippet for a file GitLab reads differently from
                # how it looks — say where the output went, name the key, stop.
                lead = (f"這次的輸出目錄是 `{rel.as_posix()}/`，要由 repo 根目錄的 "
                        f"`.gitlab-ci.yml` include 它，但" if is_zh else
                        f"This run wrote into `{rel.as_posix()}/`, which the "
                        f"repository-root `.gitlab-ci.yml` has to include, but: ")
                print(f"  {step}. ⚠️ {lead}"
                      + _gl_duplicate_key_text(repo_root / _GL_ROOT_SHELL_REL, is_zh))
            else:
                # CREATE (there is no repo-root pipeline at all) takes the block
                # too: the customer is writing a brand-new file whose entire
                # content is what we print, so there is no existing style to
                # collide with. NEEDS_INCLUDE is the append-at-EOF case the
                # post-condition already proved safe.
                snippet = (_gl_block_for(want)
                           if root_status in (_GL_ROOT_CREATE,
                                              _GL_ROOT_NEEDS_INCLUDE)
                           else _gl_example_for(want))
                if is_zh:
                    print(f"  {step}. ⚠️ 這次的輸出目錄是 `{rel.as_posix()}/`，"
                          f"不是 repo 根目錄。GitLab 只會自動載入 **repo 根目錄** 的 "
                          f"`.gitlab-ci.yml`，所以產在這個子目錄裡的那一份不會被讀到。"
                          f"請讓 repo 根目錄的 `.gitlab-ci.yml` 最後長成這樣"
                          f"（保留你原本的項目，照你檔案既有的縮排）：")
                else:
                    print(f"  {step}. ⚠️ This run wrote into `{rel.as_posix()}/`, "
                          f"not the repository root. GitLab auto-loads only the "
                          f"**repository root** `.gitlab-ci.yml`, so the one "
                          f"generated here is not read. Make your "
                          f"repository-root `.gitlab-ci.yml` end up like this "
                          f"(keep your own entries, match its indentation):")
                print()
                for line in snippet.rstrip('\n').splitlines():
                    print(f"       {line}")
                print()
        elif gl_root_written:
            if is_zh:
                print(f"  {step}. GitLab 接線已完成：已產生根目錄 "
                      f"{_GL_ROOT_SHELL_REL.as_posix()}（GitLab 只會自動載入這個路徑），"
                      f"它 include 了 {_GL_PIPELINE_REL.as_posix()}")
            else:
                print(f"  {step}. GitLab wiring done: generated "
                      f"{_GL_ROOT_SHELL_REL.as_posix()} (the only path GitLab "
                      f"auto-loads), which includes {_GL_PIPELINE_REL.as_posix()}")
        elif gl_status == _GL_ROOT_ALREADY_WIRED:
            if is_zh:
                print(f"  {step}. GitLab 接線已就緒：你既有的根目錄 "
                      f"{_GL_ROOT_SHELL_REL.as_posix()} 已經 include "
                      f"{_GL_PIPELINE_REL.as_posix()}（未修改），無需額外動作")
            else:
                print(f"  {step}. GitLab wiring already in place: your existing "
                      f"root {_GL_ROOT_SHELL_REL.as_posix()} already includes "
                      f"{_GL_PIPELINE_REL.as_posix()} (left untouched) — "
                      f"nothing to do")
        else:
            # ⛔ The one place this tool asks the customer to edit a file
            # itself refused to touch. Print the literal snippet: "add an
            # include" is an instruction they have to translate, and this is
            # the point at which a wrong translation leaves the whole pipeline
            # inert with nothing red anywhere.
            # ⛔ Three states, one safe instruction. NEEDS_APPEND,
            # NEEDS_CONVERT and UNPARSEABLE differ in what we know about
            # their file, but not in what we can safely tell them: show the
            # end state, never a fragment whose indentation and block/flow
            # style we cannot see. (An earlier version printed a ready-made
            # list item for NEEDS_APPEND; flow sequences, aliases and
            # non-2-space indentation all made that a syntax error that took
            # the customer's whole pipeline down.)
            if gl_status == _GL_ROOT_DUPLICATE_KEY:
                # #4111: no snippet — see `_gl_duplicate_key_text`.
                print(f"  {step}. ⚠️ " + _gl_duplicate_key_text(
                    Path(output_dir) / _GL_ROOT_SHELL_REL, is_zh))
            elif gl_status == _GL_ROOT_NEEDS_INCLUDE:
                if is_zh:
                    print(f"  {step}. ⚠️ 你的 repo 已有根目錄 "
                          f"{_GL_ROOT_SHELL_REL.as_posix()}，但裡面沒有 "
                          f"`include:` — 未修改。請把下列這段**加在檔案最後**，"
                          f"否則產生的 pipeline 不會執行：")
                else:
                    print(f"  {step}. ⚠️ Your repo has a root "
                          f"{_GL_ROOT_SHELL_REL.as_posix()} with no "
                          f"`include:` — left untouched. Append the block below "
                          f"AT THE END of that file, or the generated "
                          f"pipeline never runs:")
            else:
                if gl_status == _GL_ROOT_UNPARSEABLE:
                    lead_zh = (f"你的 repo 已有根目錄 "
                               f"{_GL_ROOT_SHELL_REL.as_posix()}，但無法解析它")
                    lead_en = (f"Your repo has a root "
                               f"{_GL_ROOT_SHELL_REL.as_posix()} that could "
                               f"not be parsed")
                elif gl_status == _GL_ROOT_NEEDS_CONVERT and not gl_has_key:
                    # ⛔ NEEDS_CONVERT has TWO causes and only one of them
                    # involves an existing `include:`. The other is a file
                    # whose SHAPE (a `...` document-end marker, a JSON/flow
                    # root) makes the append post-condition fail even though
                    # there is no `include:` key at all. Telling that owner
                    # their file "already has an `include:`" — and warning
                    # them not to add a second one — sends them looking for a
                    # key that is not there, and the likeliest reaction is to
                    # doubt the tool rather than follow the example below.
                    lead_zh = (f"你的 repo 已有根目錄 "
                               f"{_GL_ROOT_SHELL_REL.as_posix()}，"
                               f"而它的格式讓我們無法安全地直接附加")
                    lead_en = (f"Your repo's root "
                               f"{_GL_ROOT_SHELL_REL.as_posix()} has a shape "
                               f"we cannot safely append to")
                else:
                    lead_zh = (f"你的 repo 已有根目錄 "
                               f"{_GL_ROOT_SHELL_REL.as_posix()}，且已經有 "
                               f"`include:`")
                    lead_en = (f"Your repo's root "
                               f"{_GL_ROOT_SHELL_REL.as_posix()} already has "
                               f"an `include:`")
                if is_zh:
                    print(f"  {step}. ⚠️ {lead_zh} — 未修改。請自行編輯它，"
                          f"讓 `include:` 最後長成下面這樣（保留你原本的項目，"
                          f"照你檔案既有的縮排來寫；不要另外再開一個 "
                          f"`include:`，那會蓋掉你原本的）：")
                else:
                    print(f"  {step}. ⚠️ {lead_en} — left untouched. Edit it "
                          f"so the `include:` ends up like this (keep your "
                          f"own entries, and match your file's existing "
                          f"indentation; do not add a second `include:` key "
                          f"— it would drop what you have):")
            if gl_status != _GL_ROOT_DUPLICATE_KEY:
                print()
                for line in _gitlab_root_snippet_for(gl_status).rstrip('\n').splitlines():
                    print(f"       {line}")
                print()
        step += 1

    # ⛔ Placement is not wiring. The two steps above say where to PUT the
    # generated files; they say nothing about what is INSIDE them, and the
    # contents are authored for an install at the repository root. Follow the
    # instructions to the letter from `-o alerting/` and the result is a
    # pipeline that is loaded, valid, and matches nothing — no job is ever
    # created, so the repo goes permanently green having validated nothing.
    # That is #1357's outcome reached by obeying our own remedy, so the remedy
    # has to carry this half too.
    #
    # ⛔ issue 1454 C CHANGED WHAT THIS STEP IS. The contents are parameterised
    # on the offset now, so the honest step is no longer "here is your
    # homework" but "here is the check". It lists the paths that are STILL
    # root-relative — which should be none — and says so in one line when the
    # list is empty. Keeping the step rather than deleting it is the point: a
    # future site that forgets `_offset_path` shows up here instead of shipping
    # a filter that matches nothing, and `_tree_prefixes` recognises BOTH
    # spellings precisely so a missed one stays visible.
    #
    # ⚠️ Still not a paste-ready patch for anything it does find: rewriting a
    # customer's own edits is the class of change the `include:` work spent
    # three rounds learning not to hand out blind. What this tool wrote, it
    # now writes correctly; what it finds beyond that, it names.
    # ⛔ Whether this step PRINTED is the only honest input to the closing
    # line. `gl_needs_manual` answers "is the include still to be pasted",
    # which is a different question: on `--ci gitlab` into a subdirectory of
    # an already-wired repo the include is done, so it is False — and the
    # closing line then promised "GitLab CI will automatically validate your
    # config" two lines under a step that says "otherwise no job is ever
    # created, and the pipeline stays green forever having validated
    # nothing". Derived from what was actually emitted rather than by adding
    # another term to the boolean, so a future step that also leaves work
    # behind cannot forget to enrol itself.
    subdir_work_pending = False
    if gl_in_subdir:
        rel = Path(output_dir).resolve().relative_to(repo_root)
        offset = rel.as_posix()
        targets = []
        if ci_sel in ('github', 'both'):
            targets.append(_GH_WORKFLOW_REL)
        if ci_sel in ('gitlab', 'both'):
            targets.append(_GL_PIPELINE_REL)
        # The generated artifacts are not the only ones carrying repo-root
        # paths — `.pre-commit-config.da.yaml` was the one the old enumeration
        # missed, and the whole reason that summary could be obeyed to the
        # letter and still leave a hook permanently Skipped. It is derived here
        # from its own file rather than re-listed, same as the CI pair.
        precommit_paths = _precommit_root_relative_paths(
            Path(output_dir) / '.pre-commit-config.da.yaml')
        listed = []
        for rel_path in targets:
            values = [
                v for v in _root_relative_ci_paths(
                    Path(output_dir) / rel_path, offset)
                if not v.startswith(f'{offset}/')
            ]
            if values:
                listed.append(((rel / rel_path).as_posix(), values))
        stale_precommit = [
            v for v in precommit_paths if not v.startswith(f'{offset}/')
        ]
        if stale_precommit:
            listed.append((
                (rel / '.pre-commit-config.da.yaml').as_posix(),
                stale_precommit,
            ))
        if not listed:
            if is_zh:
                print(f"  {step}. ✅ 產生出來的內容已經以 `{offset}/` 為基準"
                      f"寫好了（path filter、`CONFIG_DIR`、docker mount、"
                      f"apply 路徑、pre-commit 的 `files:` 與 `--config-dir`"
                      f"），沒有需要你自己補前綴的路徑。")
            else:
                print(f"  {step}. ✅ The generated CONTENTS are already written "
                      f"relative to `{offset}/` (path filters, `CONFIG_DIR`, "
                      f"the docker mounts, the apply paths, and pre-commit's "
                      f"`files:` / `--config-dir`). Nothing left for you to "
                      f"prefix.")
            print()
            step += 1
        if listed:
            if is_zh:
                print(f"  {step}. ⚠️ 還沒完：產生出來的 pipeline **內容**是以 "
                      f"repo 根目錄為基準寫的，而這次寫到 `{rel.as_posix()}/`。"
                      f"接好線之後，下列路徑仍指向 repo 根目錄下不存在的位置，"
                      f"每一個都要自己補上 `{rel.as_posix()}/` 前綴 —— 否則 "
                      f"job 根本不會被建立，pipeline 會永遠是綠的、而且什麼都"
                      f"沒驗到：")
            else:
                print(f"  {step}. ⚠️ Not done yet: the generated pipeline's "
                      f"CONTENTS are written relative to the repository root, "
                      f"but this run wrote into `{rel.as_posix()}/`. Once "
                      f"wired, the paths below still point at places that do "
                      f"not exist at the repository root. Prefix each of them "
                      f"with `{rel.as_posix()}/` yourself — otherwise no job "
                      f"is ever created, and the pipeline stays green forever "
                      f"having validated nothing:")
            print()
            for shown, values in listed:
                print(f"       {shown}")
                for value in values:
                    print(f"         {value}  →  {rel.as_posix()}/{value}")
            print()
            step += 1
            subdir_work_pending = True

    # ⛔ Was an unconditional "CI will automatically validate your config".
    # False on every `--ci gitlab` run — nothing loaded the pipeline — and it
    # is still false on the brownfield GitLab path until the include is
    # pasted. The claim now names the platform it is true for.
    #
    # ⛔ `gl_needs_manual` is a GitLab-only condition, so on `--ci both` it must
    # not be spoken over the combined platform name: GitHub Actions auto-loads
    # `.github/workflows/` and validates on push no matter what the customer
    # does about the GitLab include. Saying "only then does GitHub Actions +
    # GitLab CI validate" contradicts the GitHub wiring line printed two steps
    # earlier, and teaches the reader that the two legs are coupled.
    platform = {
        'github': 'GitHub Actions',
        'gitlab': 'GitLab CI',
        'both': 'GitHub Actions + GitLab CI',
    }.get(ci_sel, 'CI')
    if gl_needs_manual or subdir_work_pending:
        if gl_in_subdir:
            # ⛔ In a subdirectory the hardcoded `both` sentence is backwards:
            # it says GitHub validates automatically, but GitHub is the leg
            # that cannot be rescued from the root. Say the generic thing.
            if is_zh:
                print(f"  {step}. 依上面的說明處理完之後提交並推送 — "
                      f"CI 才會讀到這些設定")
            else:
                print(f"  {step}. Complete the step(s) above, then commit and "
                      f"push — only then does CI see this config")
        elif ci_sel == 'both':
            if is_zh:
                print(f"  {step}. 提交並推送 — GitHub Actions 會自動驗證；"
                      f"GitLab CI 要等你依上面的說明處理完之後才會")
            else:
                print(f"  {step}. Commit and push — GitHub Actions validates "
                      f"automatically; GitLab CI only after you complete the "
                      f"step above")
        elif is_zh:
            print(f"  {step}. 依上面的說明處理完之後提交並推送 — "
                  f"{platform} 才會驗證你的配置")
        else:
            print(f"  {step}. Complete the step above, then commit and push — "
                  f"only then does {platform} validate your config")
    else:
        if is_zh:
            print(f"  {step}. 提交並推送 — {platform} 會自動驗證你的配置")
        else:
            print(f"  {step}. Commit and push — {platform} will automatically "
                  f"validate your config")
    step += 1

    # shlex.quote: this line is a command, so `-o "alerting app"` must not
    # split into two arguments (rc=2) when copied. Plain paths stay unquoted.
    confd_rel = shlex.quote(_as_typed_here(output_dir, 'conf.d/'))
    print()
    if is_zh:
        print("  📖 完整指南: https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/")
        print(f"  🛠️  驗證: da-tools validate-config --config-dir {confd_rel}")
        # #1447: `da-tools` is the entry point *inside the image*; there is no
        # binary of that name to install, so a bare copy-paste ends in
        # `command not found`. The guide declares the docker prefix once — say
        # here that one is needed, rather than leaving the reader to find out.
        print("     （`da-tools` 是映像裡的進入點，不是可安裝的執行檔；"
              "本機執行請加上指南裡的 docker run 前綴）")
    else:
        print("  📖 Full guide: https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/")
        print(f"  🛠️  Validate: da-tools validate-config --config-dir {confd_rel}")
        print("     (`da-tools` is the entry point inside the image, not an "
              "installable binary — prefix it with the docker run line from "
              "the guide)")
    print()


# ============================================================
# CLI entry point
# ============================================================

# ============================================================
# Initialization & CLI Validation
# ============================================================

def _check_existing_init(output_dir: str, force: bool, parser: argparse.ArgumentParser,
                         dry_run: bool = False) -> None:
    """Check if directory is already initialized.

    #1447: this message is the only warning most people ever read — `--help`
    spells out the blast radius, but nobody opens `--help` after the CLI has
    just told them what to type.  The old two lines recommended `--force`
    with no mention of what it destroys, and offered "or remove
    .da-init.yaml manually" as an alternative — which is not an alternative
    at all: the marker is the *entire* gate, so deleting it reproduces the
    same overwrite **without** `--force` and without even this warning.

    Issue 1465 closed the hole that sentence described: deleting the marker
    now leaves init owning nothing, and `_refuse_unowned` refuses to overwrite
    any file at its paths without `--force`. `--force` stays destructive
    (`test_force_really_discards_hand_edits_in_both_files` pins that on
    purpose); what changed is that the files edited since init wrote them are
    named from the ledger. `dry_run` skips the refusal: the preview is how a
    reader sees what `--force` would replace, so it must not need `--force`.
    """
    marker_path = str(Path(output_dir) / '.da-init.yaml')
    # ⛔ Exists but is not a regular file — a directory, a fifo, a dangling
    # symlink. `.is_file()` alone answers False for all of those, so the run
    # proceeded, wrote ELEVEN files, and then died on the marker write with a
    # raw `IsADirectoryError` traceback. Half a scaffold plus a stack trace is
    # the worst of the three possible outcomes: `--force` cannot help (the
    # write fails either way), and nothing names the path that is in the way.
    #
    # ⚠️ Checked before `force`, deliberately. `--force` means "overwrite the
    # marker I wrote last time", not "unlink whatever occupies that name" —
    # this tool does not remove a directory the customer put there.
    marker = Path(marker_path)
    # ⚠️ `.exists()` FOLLOWS symlinks and answers False for a dangling one, so
    # this predicate needs `is_symlink()` beside it — otherwise a
    # `.da-init.yaml -> /tmp/elsewhere.yaml` whose target does not exist falls
    # through both branches and the writer follows the link, planting
    # the marker OUTSIDE `--output-dir` while the run reports success. The
    # sibling guard in `_classify_root_file` already spells this out; this one
    # named the case in its own docstring and then did not test for it.
    if (marker.exists() or marker.is_symlink()) and not marker.is_file():
        if _LANG == 'zh':
            print(f"⚠️  {marker_path} 存在，但不是一般檔案（目錄？符號連結？），"
                  f"無法寫入初始化標記。", file=sys.stderr)
            print("   請自行移除或改名該路徑後再執行；--force 不會刪除它。",
                  file=sys.stderr)
        else:
            print(f"⚠️  {marker_path} exists but is not a regular file "
                  f"(a directory? a symlink?), so the init marker cannot be "
                  f"written.", file=sys.stderr)
            print("   Remove or rename that path yourself and re-run; "
                  "--force will not delete it.", file=sys.stderr)
        sys.exit(EXIT_VIOLATION)
    if marker.is_file() and not force and not dry_run:
        own = _read_ownership(output_dir)
        if own.state == _OWN_DUPLICATE_KEY:
            # #4111: the refusal is the first thing read; name the key here.
            print(_marker_duplicate_key_text(own.dup, _LANG == 'zh'),
                  file=sys.stderr)
        if _LANG == 'zh':
            print(f"⚠️  此目錄已初始化 ({marker_path})。", file=sys.stderr)
            print("   加上 --force 會**重新產生每一個檔案並覆寫**——包含"
                  "conf.d/_defaults.yaml 與每一份 conf.d/<tenant>.yaml，"
                  "你手動調整過的閾值會遺失，且不會有備份；.da-init.yaml 有"
                  "檔案清冊時，init 上次產生後被改過的檔會逐一點名。先用 "
                  "--dry-run 看（不需 --force）。",
                  file=sys.stderr)
            print("   先備份（或先 commit）再重跑；只想改設定的話，"
                  "直接編輯既有檔案即可，不需要重跑 init。", file=sys.stderr)
            print("   刪掉 .da-init.yaml 繞不過這道檢查：沒有它，init 就"
                  "不擁有這裡任何檔，會拒絕覆寫（rc 1），除非加 --force。",
                  file=sys.stderr)
        else:
            print(f"⚠️  This directory is already initialized ({marker_path}).", file=sys.stderr)
            print("   Adding --force REWRITES every generated file, including "
                  "conf.d/_defaults.yaml and each conf.d/<tenant>.yaml: "
                  "hand-tuned thresholds are lost, with no backup. If "
                  ".da-init.yaml has a file ledger, files edited since init "
                  "wrote them are named; preview with --dry-run (no --force "
                  "needed).",
                  file=sys.stderr)
            print("   Back up (or commit) first. To change settings you do "
                  "not need to re-run init at all — edit the existing files.",
                  file=sys.stderr)
            print("   Deleting .da-init.yaml does not get around this: "
                  "without it init owns no file here and refuses to "
                  "overwrite any (rc 1) unless given --force.",
                  file=sys.stderr)
        sys.exit(EXIT_VIOLATION)


def _stdin_is_tty() -> bool:
    """Whether stdin is an interactive terminal — the seam tests monkeypatch.

    Only stdin is asked, because stdin is what the supplementary tenant prompt
    reads (#1426); whether stdout is redirected does not change whether a
    person can answer. A closed or replaced stdin (None, a pseudo-file without
    a real fd) counts as "not a terminal" rather than raising.
    """
    try:
        return bool(sys.stdin is not None and sys.stdin.isatty())
    except (AttributeError, ValueError, OSError):
        return False


# The flags that make a run non-interactive by themselves (#1426). `--tenants`
# is one too, but it is the one this gate asks for, so it is not listed.
_GENERATING_FLAGS = (('--ci', 'ci'), ('--rule-packs', 'rule_packs'),
                     ('--deploy', 'deploy'))


def _missing_tenants_refusal(given: list[str], empty: bool = False) -> str:
    """The rc-2 message for a run with no tenant names off a TTY.

    `empty`: `--tenants` was given but names no tenant (`''`, `' , '`), which
    is said as such rather than as "without --tenants" — the reader did type
    the flag.
    """
    if empty:
        if _LANG == 'zh':
            return ("--tenants 是空的（沒有任何租戶名稱），而 stdin 不是終端機，"
                    "無法詢問租戶名稱（未寫入任何檔案）。請寫成 --tenants "
                    "<name>[,<name>...]；init 不會自行填入範例租戶。")
        return ("--tenants is empty (it names no tenant), and stdin is not a "
                "terminal, so the tenant names cannot be asked for (nothing "
                "was written). Use --tenants <name>[,<name>...]; init does "
                "not fill in example tenants.")
    flags = ', '.join(given)
    if _LANG == 'zh':
        return (f"給了 {flags} 但沒有 --tenants，而 stdin 不是終端機，無法詢問"
                f"租戶名稱（未寫入任何檔案）。請加上 --tenants <name>[,<name>...]"
                f"；init 不會再自行填入範例租戶。")
    return (f"{flags} given without --tenants, and stdin is not a terminal, so "
            f"the tenant names cannot be asked for (nothing was written). Add "
            f"--tenants <name>[,<name>...]; init no longer fills in example "
            f"tenants.")


def _prompt_missing_tenants(parser: argparse.ArgumentParser) -> list[str]:
    """Ask for the tenant names only — the one input a flagged run lacks (#1426).

    ⛔ No default, on purpose: the bug this replaces was a silent
    `db-a,db-b` landing in the customer's conf.d/ as if it were theirs. An
    empty answer yields `[]`, which `_validate_config` refuses (rc 2, "at
    least one tenant name is required") — no loop. EOF / Ctrl-C is rc 2 too;
    nothing has been written at this point.

    The answer is split exactly like `--tenants`: an answer that names no
    tenant is empty, but one with SOME names keeps its blanks, so `a,,b` is
    refused by `_validate_config` here as it is on the flag — one pre-write
    contract for both inputs, not a prompt that quietly repairs what the flag
    rejects.
    """
    if _LANG == 'zh':
        text = "輸入租戶名稱（逗號分隔；下次可直接用 --tenants 帶入）:"
    else:
        text = "Enter tenant names (comma-separated; you can pass --tenants next time):"
    try:
        raw = prompt_line(f"\n{text}\n> ", remedy="pass --tenants")
    except (CallerError, KeyboardInterrupt):
        # #3822: the read is `prompt_line`'s; the message stays this prompt's
        # own, which names the one flag a flagged run lacks.
        print(file=sys.stderr)
        parser.error("未讀到租戶名稱；請用 --tenants 帶入（未寫入任何檔案）"
                     if _LANG == 'zh' else
                     "no tenant names were read; pass --tenants "
                     "(nothing was written)")
    named = [t.strip() for t in raw.split(',')]
    return named if any(named) else []


# #2900: printed when DA_TOOLS_IMAGE is None (no readable VERSION — a vendored
# `scripts/` tree). Operator-facing, so English like the rest of this tool.
_NO_DA_TOOLS_VERSION_HELP = 'none: no readable da-tools VERSION, so this flag is required'
_NO_DEFAULT_IMAGE_TAIL = (
    'so there is no pinned default image to write, and init does not fall back '
    'to a floating :latest. Pass --da-tools-image <ref>, e.g. '
    f'--da-tools-image {_DA_TOOLS_REPOSITORY}:vX.Y.Z')
_EMPTY_DA_TOOLS_IMAGE_REFUSAL = (
    '--da-tools-image must not be empty: name the image the generated CI and '
    'pre-commit hooks should run, or omit the flag to use the default '
    f'({DA_TOOLS_IMAGE or "none available here"})')


def _no_da_tools_version_refusal() -> str:
    """Why there is no default image: no VERSION, or a VERSION that is not one."""
    if _DA_TOOLS_VERSION_PROBLEMS:
        found = '; '.join(f'{path} contains {text!r}'
                          for path, text in _DA_TOOLS_VERSION_PROBLEMS)
        return (f'the da-tools VERSION file is not a valid version ({found}; '
                f'expected X.Y.Z or X.Y.Z-<pre-release>), '
                + _NO_DEFAULT_IMAGE_TAIL)
    return ('cannot tell which da-tools release this is (no VERSION beside '
            'init_project.py or at components/da-tools/app/VERSION), '
            + _NO_DEFAULT_IMAGE_TAIL)


def _build_config_from_args(args, parser: argparse.ArgumentParser) -> dict:
    """Build configuration from CLI args or interactive flow.

    #1426: a generating flag (`--ci` / `--rule-packs` / `--deploy`) without
    `--tenants` used to be filled in with the demo tenants `db-a,db-b`, which
    then landed in conf.d/ and in "Next steps" as the customer's own. Now:
    on a terminal only the tenant names are asked for (every other flag is
    used as given); off a terminal it is rc 2 before anything is written —
    `--dry-run` included, since its preview would show the invented tenants.
    `--non-interactive` without `--tenants` stays rc 2 as before, and a run
    with no flags at all is still the full interactive flow.
    """
    if args.config_source == 'git' or any(
            getattr(args, a) is not None
            for a in ('git_repo', 'git_branch', 'git_path', 'git_period')):
        parser.error(_GIT_MODE_REFUSAL)

    # #2900: the default image is this release's own tag; without a readable
    # VERSION there is no default to write, and `:latest` is not one.
    # Two different mistakes, two different messages: None is "no default
    # exists here" (VERSION), a blank string is "you passed an empty flag".
    if args.da_tools_image is None:
        parser.error(_no_da_tools_version_refusal())
    if not args.da_tools_image.strip():
        parser.error(_EMPTY_DA_TOOLS_IMAGE_REFUSAL)

    # ⛔ `is not None`, not truthiness: `--tenants ''` is a flag the caller
    # GAVE. Read as falsy it fell through to the full interactive flow, where
    # Enter-Enter-Enter wrote the demo `db-a,db-b` on a terminal and a closed
    # stdin died on an EOFError traceback (rc 1).
    tenants_given = args.tenants is not None
    has_cli_args = args.ci or tenants_given or args.rule_packs or args.deploy
    if args.non_interactive or has_cli_args:
        named = [t.strip() for t in (args.tenants or '').split(',')]
        # "No tenant named" = nothing left once the blanks are dropped: `''`
        # and `' , '` alike. A list with SOME names keeps its blanks, so
        # `a,,b` still reaches `_validate_config` and is refused there.
        if not any(named):
            if args.non_interactive:
                parser.error("--non-interactive requires --tenants")
            if _stdin_is_tty():
                named = _prompt_missing_tenants(parser)
            else:
                parser.error(_missing_tenants_refusal(
                    [f for f, a in _GENERATING_FLAGS if getattr(args, a)],
                    empty=tenants_given))
        tenants = named
        return {
            'ci': args.ci or 'both',
            'deploy': args.deploy or 'kustomize',
            'rule_packs': [r.strip() for r in (args.rule_packs or 'mariadb,kubernetes').split(',')],
            'tenants': tenants,
            'namespace': args.namespace,
            'da_tools_image': args.da_tools_image,
        }
    else:
        config = _interactive_flow()
        config['da_tools_image'] = args.da_tools_image
        return config


def _validate_config(config: dict) -> None:
    """Validate tenant names and rule packs in config."""
    # Validate tenant names (K8s naming conventions)
    invalid_tenants = [t for t in config['tenants']
                       if not _validate_tenant_name(t)]
    if invalid_tenants:
        if _LANG == 'zh':
            print(f"⚠️  以下租戶名稱不符合 K8s 命名規範: "
                  f"{', '.join(invalid_tenants)}", file=sys.stderr)
            print("   規則: 小寫英數 + 連字號, 最長 63 字元", file=sys.stderr)
        else:
            print(f"⚠️  Invalid tenant names (K8s convention): "
                  f"{', '.join(invalid_tenants)}", file=sys.stderr)
            print("   Rules: lowercase alphanumeric + hyphens, max 63 chars",
                  file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # #4570: the namespace lands in generated files (da-render.yaml, the
    # pipelines, the shards) and every one of them would be refused later by
    # the cluster or by da-guard; refused here, before anything is written,
    # under every deploy method.
    ns_problem = _namespace_problem(config.get('namespace'))
    if ns_problem:
        if _LANG == 'zh':
            print(f"⚠️  --namespace {config.get('namespace')!r} 不是合法的 Kubernetes namespace："
                  f"{ns_problem}", file=sys.stderr)
        else:
            print(f"⚠️  --namespace {config.get('namespace')!r} is not a valid Kubernetes "
                  f"namespace: {ns_problem}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Reject empty tenant list
    if not config['tenants']:
        if _LANG == 'zh':
            print("⚠️  至少需要一個租戶名稱", file=sys.stderr)
        else:
            print("⚠️  At least one tenant name is required", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Filter out auto-enabled packs and validate remaining ones
    selectable = set(_selectable_rule_packs())
    auto = set(_auto_enabled_rule_packs())
    config['rule_packs'] = [r for r in config['rule_packs'] if r not in auto]

    invalid = [r for r in config['rule_packs'] if r not in selectable]
    if invalid:
        if _LANG == 'zh':
            print(f"⚠️  未知的 Rule Pack: {', '.join(invalid)}", file=sys.stderr)
            print(f"   可用的: {', '.join(sorted(selectable))}", file=sys.stderr)
        else:
            print(f"⚠️  Unknown Rule Packs: {', '.join(invalid)}", file=sys.stderr)
            print(f"   Available: {', '.join(sorted(selectable))}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)


def _handle_dry_run(config: dict, output_dir: str,
                    plan: Optional[_ConfdPlan] = None,
                    existing: Optional[dict[str, str]] = None,
                    force: bool = False,
                    own: Optional[_Ownership] = None,
                    stale: Optional[_Stale] = None) -> None:
    """Handle --dry-run mode: preview files without writing.

    #1447: this is the only non-destructive way to see what `init` will do,
    so it is the one place where "this file already exists and will be
    replaced" is still actionable — everywhere else the reader is told after
    the write. It listed the paths and nothing else, which meant
    `--dry-run --force` printed a screen of files about to be overwritten
    with no hint that any of them existed.

    #1942: the preview follows the same `_plan_confd` the real run writes
    from — a tree the real run refuses exits EXIT_VIOLATION here too, and a
    carrier left to the customer is not listed but named, with the reason.

    Issue 1465: each existing file carries its ledger classification, and a
    refusal the real run would make without `--force` (initialized directory,
    or files that are not init's) is SAID, not enacted — that refusal is
    lifted by `--force`, and seeing what `--force` would replace is the
    reason to run the preview. The #1942 conflicts above stay a hard exit:
    `--force` does not lift them either.
    """
    is_zh = _LANG == 'zh'
    if plan is None:
        plan = _plan_confd(config, output_dir)
    _refuse_conflicts(plan)
    if own is None:
        own = _read_ownership(output_dir)
    if existing is None:
        existing = _classify_existing(_preview_files(config, output_dir, plan),
                                      output_dir, own)
    print("DRY RUN — " + ("以下檔案會被產生：" if is_zh else "The following files would be created:"))
    print()
    on_disk = _existing_files(output_dir)
    files = _preview_files(config, output_dir, plan)
    overwritten = 0
    for f in files:
        # ⛔ `as_posix()`: the skip notices below spell paths with `/` on every
        # platform, and a bare `Path` printed `conf.d\db-a.yaml` on Windows —
        # two spellings of one tree in one preview (#2558).
        rel = Path(f).relative_to(output_dir).as_posix()
        if rel in existing:
            overwritten += 1
            print(f"  {rel}" + ("（已存在，會被覆寫）" if is_zh
                                else " (exists — would be overwritten)")
                  + _existing_tag(existing[rel], is_zh))
        elif str(Path(f).resolve()) in on_disk:
            # The marker: init rewrites it on every run by definition.
            overwritten += 1
            print(f"  {rel}" + ("（已存在，會被覆寫）" if is_zh
                                else " (exists — would be overwritten)"))
        else:
            print(f"  {rel}")
    print(f"\n  {'總計' if is_zh else 'Total'}: {len(files)}")
    if overwritten:
        if is_zh:
            print(f"  ⚠️  其中 {overwritten} 個已經存在，內容會被取代且沒有備份。")
        else:
            print(f"  ⚠️  {overwritten} of them already exist and would be "
                  f"replaced, with no backup.")
    if not force:
        if own.state != _OWN_ABSENT:
            print("  ⛔ " + ("此目錄已初始化：實際執行不加 --force 會拒絕（rc 1）。"
                            if is_zh else
                            "This directory is already initialized: the real "
                            "run refuses without --force (rc 1)."))
        elif any(k in (_EXIST_UNOWNED, _EXIST_NOT_FILE)
                 for k in existing.values()):
            print("  ⛔ " + ("上列標「不是 init 產生的」或「不是一般檔案」的路徑：實際執行不加 "
                            "--force 會拒絕（rc 1），不寫任何檔。" if is_zh else
                            "Paths marked \"not written by init\" or \"not a "
                            "regular file\": the real "
                            "run refuses without --force (rc 1) and writes "
                            "nothing."))
    stale_lines = _stale_lines(stale, is_zh, done=False)
    if stale_lines:
        print()
        print("  " + ("上次由 init 產生、這次不再產生（加 --force 執行時處理）："
                      if is_zh else
                      "Generated by init before, no longer generated (handled "
                      "by a run with --force):"))
        for line in stale_lines:
            print(f"  ✗ {line}")
    skip_lines = _plan_notice_lines(plan, is_zh,
                                    str(Path(output_dir) / 'conf.d'))
    if skip_lines:
        print()
        print("  " + ("不會產生（可能已由你既有的檔案宣告，原封不動）：" if is_zh
                      else "Would NOT be generated (possibly declared by your "
                           "own files, left untouched):"))
        for line in skip_lines:
            print(f"  ↷ {line}")

    # ⛔ `--dry-run` is the flag people use to answer "what will this do to my
    # repo", and it exits before `_print_summary` — which is the only place
    # the manual-wiring instruction lives. So on a repo that already has a
    # root `.gitlab-ci.yml` the ONLY signal was an absent filename, and the
    # reader had no way to learn the GitLab leg would be inert until they
    # hand-edit their own file.
    # ⛔ The subdirectory case first: `_gitlab_root_shell_status` reads
    # `<output_dir>/.gitlab-ci.yml`, so with `-o sub/` it reports `create`
    # and this whole block stayed silent — while the REAL run warned. The
    # flag whose job is "what will this do to my repo" must not be the one
    # that hides it.
    repo_root = _enclosing_repo_root(output_dir)
    ci_sel = config.get('ci', 'both')
    # ⛔ Same question the real run asks. Warning unconditionally told a
    # customer with a correctly wired split-pipeline repo that their config
    # would not be loaded, and promised a remedy the real run never prints —
    # from the flag whose entire job is "what will this do to my repo".
    _gl_ok = (repo_root is not None
              and ci_sel in ('gitlab', 'both')
              and _gitlab_root_includes(repo_root,
                                        Path(output_dir).resolve()))
    _gh_pending = repo_root is not None and ci_sel in ('github', 'both')
    if repo_root is not None and (_gh_pending or not _gl_ok):
        rel = Path(output_dir).resolve().relative_to(repo_root)
        print()
        # ⛔ Name only the platforms this run actually selected. The text was
        # unconditionally "Both GitHub Actions and GitLab", so `--ci github`
        # — which writes no GitLab config at all — was told its
        # (non-existent) GitLab config would not load, and vice versa. The
        # real run already branches correctly; this is the one flag whose job
        # is answering "what will this do to my repo", so it must not be the
        # one that describes a platform the run never touched.
        affected = []
        if ci_sel in ('github', 'both'):
            affected.append('GitHub Actions')
        if ci_sel in ('gitlab', 'both'):
            affected.append('GitLab')
        names = ' 與 '.join(affected)
        names_en = ' and '.join(affected)
        if is_zh:
            print(f"  ⚠️ 輸出目錄是 `{rel.as_posix()}/`，不是 repo 根目錄。"
                  f"{names} 只讀 repo 根目錄，"
                  f"所以產在這裡的 CI 設定不會被載入（實跑時會印出補救步驟）。")
        else:
            print(f"  ⚠️ The output directory is `{rel.as_posix()}/`, not the "
                  f"repository root. {names_en} read"
                  f"{'' if len(affected) > 1 else 's'} only "
                  f"the repository root, so CI config generated here is not "
                  f"loaded (the real run prints the remedy).")
        if ci_sel in ('gitlab', 'both') and _duplicate_key_in(
                repo_root / _GL_ROOT_SHELL_REL) is not None:
            # #4111: the remedy the real run prints is "fix this first".
            print("  ⚠️ " + _gl_duplicate_key_text(
                repo_root / _GL_ROOT_SHELL_REL, is_zh))
    elif repo_root is not None:
        # ⛔ Subdirectory, and the include is already in place — so the block
        # above (whose text is "not loaded") would be false here and stayed
        # silent instead. Silent is worse: being wired is not being done. The
        # generated CONTENTS are still written relative to the repository
        # root, so every path filter in them misses the real files and the
        # pipeline goes green having created no jobs — #1357's outcome, from
        # the one flag whose entire job is "what will this do to my repo".
        # The real run enumerates the paths (it can read what it wrote); a
        # preview has nothing to read, so it names the work without faking a
        # list.
        rel = Path(output_dir).resolve().relative_to(repo_root)
        print()
        if is_zh:
            print(f"  ⚠️ 根目錄的 .gitlab-ci.yml 已經 include 了這次的輸出，"
                  f"所以 pipeline 會被載入 —— 但輸出目錄是 "
                  f"`{rel.as_posix()}/`，產生出來的**內容**仍以 repo 根目錄"
                  f"為基準，路徑過濾器一個都對不上，於是不會建立任何 job、"
                  f"pipeline 永遠是綠的而且什麼都沒驗到"
                  f"（實跑時會逐條列出要補 `{rel.as_posix()}/` 前綴的路徑）。")
        else:
            print(f"  ⚠️ The repository-root .gitlab-ci.yml already includes "
                  f"this output, so the pipeline IS loaded — but the output "
                  f"directory is `{rel.as_posix()}/` and the generated "
                  f"CONTENTS are still written relative to the repository "
                  f"root. Every path filter in them misses the real files, so "
                  f"no job is created and the pipeline stays green having "
                  f"validated nothing (the real run lists each path needing a "
                  f"`{rel.as_posix()}/` prefix).")
    elif ci_sel in ('gitlab', 'both'):
        status = _gitlab_root_shell_status(output_dir)
        if status == _GL_ROOT_DUPLICATE_KEY:
            # #4111: the real run prints no snippet for it either.
            print()
            print("  ⚠️ " + _gl_duplicate_key_text(
                Path(output_dir) / _GL_ROOT_SHELL_REL, is_zh))
        elif status not in (_GL_ROOT_CREATE, _GL_ROOT_ALREADY_WIRED):
            print()
            if is_zh:
                print(f"  ⚠️ 你的 repo 已有根目錄 {_GL_ROOT_SHELL_REL.as_posix()}，"
                      f"本工具不會修改它。實際執行後仍須自行接上 include:，"
                      f"否則產生的 GitLab pipeline 不會執行"
                      f"（實跑時會印出該貼的內容）。")
            else:
                print(f"  ⚠️ Your repo already has a root "
                      f"{_GL_ROOT_SHELL_REL.as_posix()}; this tool will not "
                      f"modify it. You will still have to wire in the "
                      f"include: yourself or the generated GitLab pipeline "
                      f"never runs (the real run prints what to add).")
    sys.exit(EXIT_OK)



def _parser_choices(flag: str) -> list[str]:
    """The CLI's own `choices` for a flag, so the interactive path cannot drift.

    ⛔ These lists used to be a second, unbound copy. Nothing tied them to
    `_build_parser()`, so a deploy method added interactively-only never
    appeared in the validated `--ci` x `--deploy` matrix, while one added to
    `--deploy` only was never offered on the path this tool calls its default.
    Reading the parser makes "validated the moment it is added to the CLI" true
    instead of aspirational.

    ⚠️ It used to be worse than a missing matrix cell: both `_build_*_apply_stage`
    ended in `else:  # argocd`, so an interactively-added method shipped the
    argocd stage under that method's name. Those builders now raise for an
    unknown method (#1351), so the two failure modes are separate: this function
    keeps the lists from drifting, and the builders refuse to guess.
    """
    for action in _build_parser()._actions:
        if flag in (action.option_strings or []):
            return list(action.choices or [])
    raise SystemExit(f"init_project: no parser choices for {flag}")


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser.

    Split out of ``main()`` so the `--ci` × `--deploy` choice sets are
    readable as DATA. tests/ops/test_generated_ci_artifacts.py derives the
    combination matrix from these `choices` instead of hand-listing it, so a
    fourth deploy method is structurally validated the moment it is added
    rather than whenever someone remembers to extend a test list.
    """
    parser = ToolArgumentParser(
        description=_h('description'),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_h('epilog'),
    )
    parser.add_argument('--ci', choices=['github', 'gitlab', 'both'],
                        default=None, help=_h('ci'))
    parser.add_argument('--tenants', default=None, help=_h('tenants'))
    parser.add_argument('--rule-packs', default=None, help=_h('rule_packs'))
    parser.add_argument('--deploy', choices=['kustomize', 'helm'],
                        default=None, help=_h('deploy'))
    parser.add_argument('-o', '--output-dir', default='.', type=output_dir_type(),
                        help=_h('output_dir'))
    parser.add_argument('--non-interactive', action='store_true',
                        help=_h('non_interactive'))
    # ⛔ The help text used to say only ".da-init.yaml", which is the marker
    # file this flag lets you past — not the blast radius. `_write_file` has no
    # existence check, so a forced re-run rewrites conf.d/_defaults.yaml AND
    # every conf.d/<tenant>.yaml, discarding hand-tuned thresholds. That
    # understatement got worse with #1218: re-running is now the only in-tool
    # route to the corrected `_defaults.yaml`, so someone WILL reach for it.
    # ⚠️ #1357 carved out one exception, so "every generated file" is no longer
    # true: the root `.gitlab-ci.yml` is never rewritten once it exists, on any
    # run, forced or not — it is the one artifact that may be the customer's
    # own pipeline. That also means there is no in-tool route to regenerate it.
    # ⚠️ #1942 carved out the second: a tenant (or the defaults) that another
    # conf.d file already declares is skipped and named, never given a second
    # carrier — and init's own path already sitting beside such a file is
    # refused, rc 1, before any write. `--force` does not lift either.
    parser.add_argument('--force', action='store_true',
                        help='Re-run in an initialised directory: REWRITES every '
                             'generated file, including conf.d/_defaults.yaml and '
                             'each conf.d/<tenant>.yaml (hand edits are lost). '
                             'Does NOT rewrite an existing root .gitlab-ci.yml, '
                             'nor any other conf.d file: a tenant your own files '
                             'may already declare (db-c.yml, a multi-tenant '
                             'file), or defaults in another spelling '
                             '(_defaults.yml), is skipped and named; if init\'s '
                             'own file already exists and another file '
                             'declares the same tenant (a tenants: key as '
                             'da-guard parse-tree reads it), or if a '
                             'conf.d/<tenant>.yaml '
                             'it would rewrite also declares a tenant not in '
                             '--tenants, the run is refused (rc 1) and nothing '
                             'is written. With no .da-init.yaml, a file '
                             'already at a path init writes is not init\'s: '
                             'the run is refused (rc 1, nothing written) '
                             'unless given --force. --force names the files '
                             'edited since init wrote them (from the '
                             '.da-init.yaml file ledger). A file init wrote '
                             'before that this run no longer generates (a '
                             'dropped tenant, CI leg or deploy method) is '
                             'removed if unchanged, and kept and named if '
                             'edited'
                        if _LANG == 'en'
                        # ⚠️ 大寫「重寫所有產生的檔案」而非 markdown `**`：這是
                        # argparse help，會**原樣**印到終端機（實測 `--help` 輸出
                        # 帶著星號）。en 分支用大寫 REWRITES 正是為此，zh 分支卻
                        # 用了 markdown 語法——全 repo 唯一一處，不是慣例。
                        else '在已初始化的目錄重跑：會「重寫所有產生的檔案」，'
                             '含 conf.d/_defaults.yaml 與每一份 conf.d/<tenant>.yaml'
                             '（手動調整會遺失）。不會重寫已存在的根目錄 '
                             '.gitlab-ci.yml，也不會改寫 conf.d 裡的其他檔案：'
                             '可能已由你自己的檔案宣告的租戶（db-c.yml、多租戶'
                             '檔）或其他拼法的預設（_defaults.yml）會被跳過並'
                             '列出；若 init 自己的檔已存在、且另一個檔宣告了'
                             '同一個租戶（da-guard parse-tree 讀到的 tenants: '
                             'key），'
                             '或它要重寫的 conf.d/<tenant>.yaml 還宣告了不在 '
                             '--tenants 裡的租戶，則拒絕執行（rc 1），'
                             '不寫入任何檔案。沒有 .da-init.yaml 時，init '
                             '要寫的路徑上已有的檔不屬於 init：不加 --force '
                             '就拒絕（rc 1，不寫入任何檔案）。--force 會依 '
                             '.da-init.yaml 的檔案清冊點名 init 產生後被改過的檔。'
                             'init 先前產生、這次不再產生的檔（拿掉的租戶、CI '
                             '或部署方式）未改過就刪除，改過則保留並點名')
    parser.add_argument('--dry-run', action='store_true',
                        help='Show what files would be created without '
                             'writing, and for each existing one whether init '
                             'wrote it and whether it was edited since. Needs '
                             'no --force, also in an initialized directory'
                        if _LANG == 'en' else
                        '顯示會產生的檔案但不寫入，並標出既有檔是否為 init '
                        '產生、產生後是否被改過。不需 --force，已初始化的'
                        '目錄也可直接跑')
    parser.add_argument('--namespace', default='monitoring', help=_h('namespace'))
    parser.add_argument('--da-tools-image',
                        default=DA_TOOLS_IMAGE,
                        help=_h('da_tools_image').format(
                            default=DA_TOOLS_IMAGE or _NO_DA_TOOLS_VERSION_HELP))
    parser.add_argument('--config-source',
                        choices=['configmap', 'git'], default='configmap',
                        help=_h('config_source'))
    # issue 1349: the GitOps Native Mode flags are still PARSED (hidden from
    # --help) only so that a command copied from the old docs gets the refusal
    # below instead of argparse's bare "unrecognized arguments".
    # Literal flag names, one call each: the conf.d population walk
    # (test_confd_case_parity_across_tools) reads `add_argument` statically.
    parser.add_argument('--git-repo', default=None, help=argparse.SUPPRESS)
    parser.add_argument('--git-branch', default=None, help=argparse.SUPPRESS)
    parser.add_argument('--git-path', default=None, help=argparse.SUPPRESS)
    parser.add_argument('--git-period', default=None, help=argparse.SUPPRESS)

    return parser


@_lib_parse_cache.exit_on_parse_tree_error  # ADR-036 §2: no usable da-guard → rc 2
def main():
    try_utf8_stdout()
    parser = _build_parser()

    args = parser.parse_args()

    _check_existing_init(args.output_dir, args.force, parser,
                         dry_run=args.dry_run)
    config = _build_config_from_args(args, parser)
    _validate_config(config)

    output_dir = str(Path(args.output_dir).resolve())

    # #1942: decide what conf.d/ carriers this run may write BEFORE anything is
    # written — the refusal below must leave the tree byte-identical, marker
    # and CI files included — and use that one answer for the preview, the
    # writes and the summary alike.
    plan = _plan_confd(config, output_dir)
    _report_plan(plan, config, str(Path(output_dir) / 'conf.d'))
    _refuse_conflicts(plan)

    # Issue 1465: classify, BEFORE any write, every file already at a path
    # this run writes — against the ledger the previous run left. The preview,
    # the refusal and the summary all print this one answer.
    own = _read_ownership(output_dir)
    existing = _classify_existing(_preview_files(config, output_dir, plan),
                                  output_dir, own)
    stale = _stale_files(config, output_dir, plan, own)
    if args.dry_run:
        _handle_dry_run(config, output_dir, plan, existing=existing,
                        force=args.force, own=own, stale=stale)
    if not args.force and own.state == _OWN_ABSENT:
        _refuse_unowned(existing)

    # Snapshot before generation: after the writes there is no way to tell an
    # overwrite from a fresh file (#1447).
    pre_existing = _existing_files(output_dir)
    try:
        prune_failed: dict = {}
        created = run_init(config, output_dir, plan,
                           prune=stale.remove if stale and args.force else None,
                           prune_failed=prune_failed)
        if stale and prune_failed:
            stale = stale._replace(
                remove=[r for r in stale.remove if r not in prune_failed],
                keep={**stale.keep,
                      **{r: _EXIST_UNREMOVABLE for r in prune_failed}})
            for rel, why in sorted(prune_failed.items()):
                print(f"WARN: init_project: could not remove {rel}: {why}",
                      file=sys.stderr)
    except _ConfdWriteRefused as exc:
        # ADR-036 §2 (#3206 10c-3): a conf.d file that cannot be sent to
        # `da-guard write` — rc 2, as every refusal of the batch; nothing
        # written.
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    _print_summary(created, output_dir, config, pre_existing, plan,
                   existing=existing, stale=stale)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
