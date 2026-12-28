"""The GitLab CI pipeline `da-tools init --ci gitlab|both` writes
(`.gitlab-ci.d/dynamic-alerting.yml`), and the root `.gitlab-ci.yml` shell
that includes it.
"""
from __future__ import annotations

import sys
import textwrap

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _init_pins import (  # noqa: E402
    THRESHOLD_EXPORTER_CHART, THRESHOLD_EXPORTER_CHART_VERSION,
    _GITLAB_HELM_SHARD_IMAGE, _gitlab_apply_image,
)
from _init_layout import (  # noqa: E402
    _GL_PIPELINE_REL, _HELM_VALUES_REL, _RENDER_CONFIG_REL, _RENDER_DOTENV,
    _RENDER_NS_VAR, _SHARD_OUT_REL, _offset_path,
)
from _init_ci_common import (  # noqa: E402
    RULES_CONFIGMAP,
    _POLICY_DOCS_URL, _POLICY_VAR, _chart_probe_lines, _ci_trigger_files,
    _ci_trigger_paths_block, _ci_trigger_trees, _monitoring_ns_entry,
    _render_config_too_old_lines, _render_copy_lines,
    _render_ns_conflict_lines, _rendered_diff_lines, _split_too_old_lines,
)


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


def _gitlab_split_check_line(deploy_method: str, indent: str, render_config: str = '',
                             *, rules: str = RULES_CONFIGMAP) -> str:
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
        ]
        return '\n' + '\n'.join(indent + line for line in lines)
    if deploy_method != 'helm':
        return ''
    ships_rules = rules == RULES_CONFIGMAP
    lines = [
        '# The apply stage ships conf.d as ConfigMap shards (issue 4477): refuse a',
        '# path that cannot be a ConfigMap key, or one file over 512 KiB, before merge.',
        '- |',
        '  out="$(mktemp -d)"',
        '  err="$(mktemp)"',
        '  set +e',
        '  # DA_LANG=en: the too-old check below matches da-tools\' English message.',
        '  DA_LANG=en da-tools guard confd-split --config-dir "$CONFIG_DIR" --out-dir "$out"'
        + (' --custom-alert-rules configmap' if ships_rules else '') + ' 2>"$err"',
        '  rc=$?',
        '  set -e',
        '  cat "$err" >&2',
        *('  ' + line for line in _split_too_old_lines('ERROR: ', rules=ships_rules)),
        '  exit "$rc"',
    ]
    return '\n' + '\n'.join(indent + line for line in lines)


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


def _gitlab_require_render_lines(indent: str, render_config: str,
                                 rendered_dir: bool = True) -> str:
    """#4570: refuse to go on without the values `render-config` reports —
    an empty `-n` would deploy into whatever namespace the runner's context
    names. *rendered_dir* False: the job reads only the namespace, so only
    that is required. Every line at *indent*."""
    if rendered_dir:
        missing = (f'[ -z "${{{_RENDER_NS_VAR}:-}}" ] || [ -z "${{DA_RENDERED_DIR:-}}" ]',
                   f'{_RENDER_NS_VAR} or DA_RENDERED_DIR is not set: they come')
    else:
        missing = (f'[ -z "${{{_RENDER_NS_VAR}:-}}" ]',
                   f'{_RENDER_NS_VAR} is not set: it comes')
    lines = [
        f'if {missing[0]}; then',
        f'  echo "ERROR: {missing[1]} from the '
        f'render-config job, which reads {render_config} (issue 4570). Run this job in '
        'a pipeline where render-config ran and passed." >&2',
        '  exit 1',
        'fi',
        *_render_ns_conflict_lines('ERROR: ', render_config, _RENDER_NS_VAR),
    ]
    return '\n'.join(indent + line for line in lines)


def _build_gitlab_apply_stage(
    deploy_method: str, namespace: str, offset: str = '',
    *, rules: str = RULES_CONFIGMAP,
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

    ships_rules = rules == RULES_CONFIGMAP
    if deploy_method == 'kustomize':
        kubectl_var, _ = _GITLAB_HELM_SHARD_IMAGE
        return textwrap.dedent("""\

    # ── Stage {stage_no}: Apply ─────────────────────────────────────
    # issue 4477 (ADR-207): the shards are committed, split from CONFIG_DIR
    # (validate-config refused any other content), so these jobs apply what
    # review saw; nothing is rendered here. `check-chart` asks the pinned
    # chart whether it mounts `thresholdConfig.configMaps` BEFORE any shard is
    # written; `apply-shards` applies the kustomize overlay; `apply` installs
    # the chart with the values file the split wrote. `apply-shards` is the
    # one you start by hand; `apply` follows it.
    # issue 4570: the namespace is {render_config}'s and the out-dir is
    # da-guard's fixed one beside it; `render-config` reads both (--print) into
    # a dotenv report. Its own job, not a step of `validate-config`: that
    # job also runs on merge requests and other branches, where nothing reads
    # the report. `check-chart` has no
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
      # `render-config` for DA_RENDER_NAMESPACE, the `-n` every object is
      # applied under (issue 4570).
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
    {require_render_ns}
        # `kubectl kustomize`, not `kustomize build`: this image ships kubectl
        # only.
        - kubectl kustomize "{kustomize_overlay}" > /tmp/manifests.yaml
        # Server-side: the shards carry up to 512 KiB, past the 256 KiB a
        # client-side apply can copy into its annotation. -n (issue 4570):
        # kubectl refuses an object whose own namespace differs, so the dry
        # run fails, and nothing is applied, if any object would land outside
        # the namespace the chart mounts from.
        - kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml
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
                  require_render_ns=_gitlab_require_render_lines(
                      ' ' * 6, _offset_path(offset, _RENDER_CONFIG_REL),
                      rendered_dir=False),
                  kubectl_var=kubectl_var,
                  stage_no=stage_no,
                  chart=THRESHOLD_EXPORTER_CHART,
                  chart_version=THRESHOLD_EXPORTER_CHART_VERSION,
                  helm_values=_offset_path(
                      offset, _HELM_VALUES_REL.as_posix()),
                  chart_probe=_chart_probe_lines(' ' * 6, github=False,
                                                 ns_var=_RENDER_NS_VAR),
                  kustomize_overlay=_offset_path(
                      offset, 'kustomize/overlays/prod'))

    elif deploy_method == 'helm':
        kubectl_var, _ = _GITLAB_HELM_SHARD_IMAGE
        return textwrap.dedent("""\

    # ── Stage {stage_no}: Apply via Helm ────────────────────────────
    # issue 4477 (ADR-207): CONFIG_DIR is what deploys. `split-config` turns it into
    # immutable ConfigMap shards and a values file naming them; `apply-shards`
    # applies the shards; `apply` installs the chart, which mounts exactly the
    # names that file lists. `check-chart` asks the pinned chart whether it
    # mounts that list BEFORE any shard is written, so a refused chart leaves
    # nothing behind. Four jobs because no one image carries da-tools, kubectl
    # and helm. `apply-shards` is the one you start by hand; `apply` follows it.
    {rules_note}split-config:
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
          DA_LANG=en da-tools guard confd-split --config-dir "$CONFIG_DIR" --out-dir "{shard_out}" --namespace "$MONITORING_NS"{rules_flag} 2>"$err"
          rc=$?
          set -e
          cat "$err" >&2
    {too_old}
          [ "$rc" -eq 0 ] || exit "$rc"
          # confd-split writes 0600, and an artifact is restored with the owner and
          # mode it had here: apply-shards and apply may run as another user.
          chmod -R a+rX "{shard_out}"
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
        - kubectl apply --server-side --force-conflicts --dry-run=server -f "{shard_out}/configmaps.yaml"{rules_file}
        - kubectl apply --server-side --force-conflicts -f "{shard_out}/configmaps.yaml"{rules_file}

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
                                     _split_too_old_lines('ERROR: ', rules=ships_rules)),
                  rules_note=("# issue 5097: the split also compiles CONFIG_DIR's _custom_alerts into the rules\n"
                              "# ConfigMap your Prometheus mounts (prometheus-rules-custom-alerts).\n"
                              if ships_rules else ''),
                  rules_flag=' --custom-alert-rules configmap' if ships_rules else '',
                  rules_file=(f' -f "{_SHARD_OUT_REL}/custom-alert-rules.yaml"'
                              if ships_rules else ''),
                  chart_probe=_chart_probe_lines(' ' * 6, github=False))

    else:
        # ⛔ Same refusal as the GitHub sibling, and the two must stay in step:
        # `_gitlab_apply_image` raises for the same input, so an unknown method
        # cannot reach a rendered job through either door.
        raise ValueError(
            f'unknown --deploy method {deploy_method!r}: no GitLab apply stage '
            f'is defined for it. Adding a deploy method means adding a branch '
            f'here, in _build_github_apply_stage, and in _GITLAB_APPLY_IMAGES.')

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


def _gen_gitlab_root_shell() -> str:
    """Generate the root `.gitlab-ci.yml` whose only job is to be found."""
    return textwrap.dedent("""\
    # Dynamic Alerting CI/CD — root pipeline shell
    # Generated by: da-tools init
    # Docs: https://vencil.github.io/Dynamic-Alerting-Integrations/integration/gitops-deployment/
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
    rules: str = RULES_CONFIGMAP,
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
    apply_stage = _build_gitlab_apply_stage(deploy_method, namespace, offset, rules=rules)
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
    # Docs: https://vencil.github.io/Dynamic-Alerting-Integrations/integration/gitops-deployment/
    #
    # Three stages: validate → generate (blast radius, merge requests only) → apply
    # Routing (_routing*) is only checked: no stage loads it into
    # Alertmanager. How to: "Stage 3: Apply" on the Docs page.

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
        #
        # ⛔ The default-branch entry comes first and has no `changes:`. On a
        # branch pipeline `changes:` compares against the previous push, so a
        # push that touches only other files created no validate-config while
        # the apply stage, gated on the branch alone, still ran — deploying a
        # tree whose last validation was never re-run on this commit (issue
        # 4570). The apply jobs reach this job through `check-chart`, which has
        # no `needs:` and so waits for every earlier-stage job. Held by the
        # deploy-gate invariant in tests/ops/test_generated_ci_artifacts.py.
        - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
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
        # The root _defaults.yaml says which namespaces are whose: moving one
        # changes what a rule may read without touching the rule.
        - changes:
            - {custom_rules_glob}
            - {config_dir}/_defaults.y*ml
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
        # --config-dir: which namespaces are whose (`namespace_tenants:`).
        - da-tools lint "{rule_packs_custom}/" --config-dir "$CONFIG_DIR" --ci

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
            deploy_method, ' ' * 4, _offset_path(offset, _RENDER_CONFIG_REL), rules=rules),
    )


__all__ = [
    '_GL_INCLUDE_SNIPPET',
    '_GL_WIRING_EXAMPLE',
    '_gen_gitlab_ci',
    '_gen_gitlab_root_shell',
    '_gl_block_for',
    '_gl_example_for',
]
