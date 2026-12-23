"""Pieces both generated CI pipelines share: which paths trigger them, the
DA_TOOLS_POLICY variable, the shell lines that check conf.d's split and the
render config, and the chart probe.
"""
from __future__ import annotations

import sys
import textwrap

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _init_pins import THRESHOLD_EXPORTER_CHART, THRESHOLD_EXPORTER_CHART_VERSION  # noqa: E402
from _init_layout import (  # noqa: E402
    _RENDER_CONFIG_REL, _RENDER_NS_VAR, _offset_path,
)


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
    #4570: the render config decides the split's namespace and name, so an
    edit to it alone must run the validate job's comparison."""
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
# the tenant repository on purpose (ADR-203 §5), so the generated CI can only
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

#: The da-tools dispatcher's words when its da-guard predates confd-split.
_SPLIT_UNKNOWN = "unknown guard subcommand 'confd-split'"

#: Go's flag package's words when the image's da-guard predates
#: `--render-config` (not translated: the flag package has no locale).
_RENDER_CONFIG_UNKNOWN = 'flag provided but not defined: -render-config'

#: The same for one that predates `--custom-alert-rules` (#5097), and da-guard's
#: words for the render config key it reads for that flag.
_RULES_FLAG_UNKNOWN = 'flag provided but not defined: -custom-alert-rules'
_RULES_KEY_UNKNOWN = 'unknown key "custom_alert_rules"'

#: `da-tools init --custom-alert-rules` (#5097): whether the pipelines ship the
#: rules of conf.d's custom alerts. `none` is for a Prometheus that gets them
#: another way (the Operator reads PrometheusRule, not this ConfigMap).
RULES_CONFIGMAP = 'configmap'
RULES_NONE = 'none'

#: A name rendered into the chart to ask it whether it mounts
#: `thresholdConfig.configMaps`. Never applied, so it never names a real shard.
_CHART_PROBE_SHARD = 'da-probe-shard'


def _split_too_old_lines(prefix: str, *, rules: bool = False) -> list[str]:
    """The split step's answer to a DA_TOOLS_IMAGE whose da-guard has no
    `confd-split` — the dispatcher's rc 2 naming it — at column 0 of the
    step's script body; with *rules* (#5097), for a step that passes
    `--custom-alert-rules`, to one that does not know the flag too.

    ⛔ Fail-closed, as `_drift_too_old_lines`: only those exact refusals are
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
        *([
            f'if [ "$rc" -eq 2 ] && grep -q -F -- "{_RULES_FLAG_UNKNOWN}" "$err"; then',
            f'  echo "{prefix}DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this '
            'deploy: its da-guard has no confd-split --custom-alert-rules, so the rules of '
            'the custom alerts in CONFIG_DIR would not ship (issue 5097). Pin a da-tools '
            'release that includes issue 5097 in DA_TOOLS_IMAGE, or re-run da-tools init '
            f'with the same da-tools version as the image."{stderr}',
            '  exit 1',
            'fi',
        ] if rules else []),
    ]


def _render_config_too_old_lines(prefix: str, render_config: str) -> list[str]:
    """#4570: the answer to a DA_TOOLS_IMAGE whose da-guard has `confd-split`
    but no `--render-config` — Go's flag error, rc 2 — at column 0 of a
    script body that captured stderr in `$err` and the exit in `$rc`.
    #5097: the same for one that does not know the file's `custom_alert_rules`.
    Fail-closed as `_split_too_old_lines`: only those refusals are re-worded."""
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
        f"if [ \"$rc\" -eq 2 ] && grep -q -F -- '{_RULES_KEY_UNKNOWN}' \"$err\"; then",
        f'  echo "{prefix}DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this '
        f'repository: its da-guard does not know custom_alert_rules, which {render_config} '
        'sets (issue 5097). Pin a da-tools release that includes issue 5097 in '
        'DA_TOOLS_IMAGE, or re-run da-tools init with the same da-tools version as '
        f'the image."{stderr}',
        '  exit 1',
        'fi',
    ]


def _render_copy_lines(render_config: str) -> list[str]:
    """#4570: copy CONFIG_DIR and *render_config* into `$copy` at the same
    repository paths, at column 0 of a script body. The check splits that
    copy with the pre-commit hook's own command, so which namespace and name
    the shards carry are read from the render config by da-guard, and where
    the split goes is da-guard's fixed convention beside it — neither
    restated here — and the checkout itself is
    never written.

    Every temporary path the check makes is made here, `$committed` (the
    comparison's, `_rendered_diff_lines`) too, with the EXIT trap that
    removes them set at once: a run that stops at any later step — a copy
    that fails, a split refused, an image too old — leaves none behind. ⚠️
    In GitLab the job's `before_script` and `script` items are one shell, so
    an EXIT trap of the user's own set there is replaced by this one."""
    render_dir = render_config.rpartition('/')[0] or '.'
    return [
        'copy="$(mktemp -d)"',
        'err="$(mktemp)"',
        'committed="$(mktemp -d)"',
        'trap \'rm -rf "$copy" "$err" "$committed"\' EXIT',
        f'mkdir -p "$copy/$CONFIG_DIR" "$copy/{render_dir}"',
        'cp -R "$CONFIG_DIR/." "$copy/$CONFIG_DIR/"',
        f'cp "{render_config}" "$copy/{render_config}"',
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


def _rendered_diff_lines(render_config: str, prefix: str) -> list[str]:
    """#4477: compare the out-dir of the split just written into `$copy` with
    the committed one, both at `$rendered` (da-guard's fixed out-dir beside
    *render_config*, `--print out_dir`), at column 0 of a script body; any
    difference fails, with the command that fixes it. `diff -r` compares
    every file of both trees and names a file present on one side only.

    The committed side is compared without the CR that ends a line, from a
    copy under `$committed` at the same relative path (so the diff labels
    it as before): a checkout under `core.autocrlf=true` or a `* text=auto
    eol=crlf` attribute has CRLF shards, while confd-split writes LF, and
    the comparison would stay red however often the split is redone. Only
    a line's last CR goes (`sed 's/\\r$//'`), never one inside a line:
    YAML reads a lone CR as a line break, so a committed shard with one
    inside a line ships content conf.d does not have, and it must stay a
    difference. confd-split itself never writes a CR byte (a CR in conf.d
    ships escaped as `\\r` in the YAML; non-UTF-8 as base64). `$committed`
    and its EXIT trap are `_render_copy_lines`'. `sed`, `cp`, `find`, `mv`
    and `diff -r` only: the GitLab job runs in the da-tools image's
    busybox, GitHub's on ubuntu, and GNU diff's `--strip-trailing-cr` is
    not in busybox."""
    stderr = '' if prefix.startswith('::') else ' >&2'
    return [
        '# The committed shards are compared without the CR that ends a line: a',
        '# CRLF checkout (core.autocrlf=true, eol=crlf) holds them with CRLF, and',
        '# the split never writes a CR byte (a CR in conf.d is escaped in the YAML).',
        '# A CR inside a line stays: YAML reads it as a line break. The rewrite',
        '# goes through a file outside the compared tree, so it names no file of it.',
        ': "${committed:?is made by the copy step}"',
        'mkdir -p "$committed/$rendered"',
        'if [ -d "$rendered" ]; then',
        '  cp -R "$rendered/." "$committed/$rendered/"',
        '  find "$committed/$rendered" -type f | while IFS= read -r f; do',
        "    sed 's/\\r$//' <\"$f\" >\"$committed/.lf\" && mv \"$committed/.lf\" \"$f\"",
        '  done',
        'fi',
        'if ! (cd "$committed" && diff -ru "$rendered" "$copy/$rendered"); then',
        f'  echo "{prefix}$rendered is not the split of $CONFIG_DIR (the diff above: '
        '- committed, + what conf.d renders to; CRLF line endings ignored). Re-render and commit it: '
        f'da-tools guard confd-split --config-dir $CONFIG_DIR --render-config {render_config} '
        f'(the pre-commit hook da-render-shards does this)."{stderr}',
        '  exit 1',
        'fi',
    ]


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


__all__ = [
    '_POLICY_DOCS_URL',
    '_POLICY_VAR',
    '_chart_probe_lines',
    '_ci_trigger_files',
    '_ci_trigger_paths_block',
    '_ci_trigger_trees',
    '_monitoring_ns_entry',
    '_render_config_too_old_lines',
    '_render_copy_lines',
    '_render_ns_conflict_lines',
    '_rendered_diff_lines',
    'RULES_CONFIGMAP',
    'RULES_NONE',
    '_split_too_old_lines',
]
