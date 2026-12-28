"""The GitHub Actions workflow `da-tools init --ci github|both` writes
(`.github/workflows/dynamic-alerting.yaml`).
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
    CHECKOUT_ACTION, HELM_VERSION, SETUP_HELM_ACTION, STICKY_COMMENT_ACTION,
    THRESHOLD_EXPORTER_CHART, THRESHOLD_EXPORTER_CHART_VERSION,
)
from _init_layout import (  # noqa: E402
    _HELM_VALUES_REL, _RENDER_CONFIG_REL, _RENDER_NS_VAR, _SHARD_OUT_REL,
    _offset_path,
)
from _init_ci_common import (  # noqa: E402
    RULES_CONFIGMAP,
    _POLICY_DOCS_URL, _POLICY_VAR, _chart_probe_lines, _ci_trigger_files,
    _ci_trigger_paths_block, _ci_trigger_trees, _monitoring_ns_entry,
    _render_config_too_old_lines, _render_copy_lines,
    _render_ns_conflict_lines, _rendered_diff_lines, _split_too_old_lines,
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


def _github_split_too_old_lines(indent: str, *, rules: bool) -> str:
    """`_split_too_old_lines` for a GitHub `run:` body, every line at *indent*
    (the first included: the caller's placeholder sits at the margin)."""
    return '\n'.join(indent + line for line in _split_too_old_lines('::error::', rules=rules))


def _github_split_check_step(deploy_method: str, indent: str, render_config: str = '',
                             *, rules: str = RULES_CONFIGMAP) -> str:
    """#4570: the validate job's step that runs `confd-split` on CONFIG_DIR
    into a throwaway directory, or '' for a deploy that ships no shards.

    The helm apply stage is the first to split, and it runs after merge: a
    path that cannot be a ConfigMap key, or a file over 512 KiB, was refused
    only once it had landed. This step asks the same command on every PR, so
    the refusal comes before merge.

    #4477 (ADR-207): `--deploy kustomize` commits the split's output and Argo
    CD or Flux syncs that, so here the step also compares a fresh split with
    the committed one and fails on any difference: conf.d stays the one
    source, the committed shards only its image. The split is deterministic
    (the same tree gives the same bytes), so a difference is always a commit
    that edited conf.d without re-rendering, or edited the rendered files.
    #4570: the fresh split is of a copy, run with the pre-commit hook's own
    `--render-config *render_config*` (repo-root-relative, offset applied by
    the caller), and the committed out-dir is da-guard's fixed one beside
    that file (`--print out_dir`) — no out-dir, namespace or name is written
    here.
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
            '    # pre-commit hook\'s own command, so the namespace and name come from',
            f'    # {render_config} alone; where the split goes is da-guard\'s convention.',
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
        ]
        return '\n' + '\n'.join((indent + line) if line else '' for line in lines)
    if deploy_method != 'helm':
        return ''
    ships_rules = rules == RULES_CONFIGMAP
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
        '      guard confd-split --config-dir /data/conf.d --out-dir /data/out'
        + (' --custom-alert-rules configmap' if ships_rules else '') + ' 2>"$err" || rc=$?',
        '    cat "$err" >&2',
        *('    ' + line for line in _split_too_old_lines('::error::', rules=ships_rules)),
        '    exit "$rc"',
    ]
    return '\n' + '\n'.join((indent + line) if line else '' for line in lines)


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
    *, rules: str = RULES_CONFIGMAP,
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
    ships_rules = rules == RULES_CONFIGMAP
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
          - uses: {checkout}
      {read_render}
          # issue 4477 (ADR-207): the shards are committed, split from conf.d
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
              # Server-side: the shards carry up to 512 KiB, past the 256 KiB a
              # client-side apply can copy into its annotation. -n (issue 4570):
              # kubectl refuses an object whose own namespace differs, so the
              # dry run fails, and nothing is applied, if any object would land
              # outside the namespace the chart mounts from.
              kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml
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
                checkout=CHECKOUT_ACTION,
                chart=THRESHOLD_EXPORTER_CHART,
                chart_version=THRESHOLD_EXPORTER_CHART_VERSION,
                helm_values=_offset_path(offset, _HELM_VALUES_REL.as_posix()),
                chart_probe=_chart_probe_lines(' ' * 8, github=True,
                                               ns_var=_RENDER_NS_VAR),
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
          - uses: {checkout}
          # issue 4477 (ADR-207): CONFIG_DIR is what deploys. da-guard splits it into
          # immutable ConfigMap shards plus a values file naming them; the
          # chart mounts exactly the names that file lists.{rules_note}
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
                --namespace ${{{{ env.MONITORING_NS }}}}{rules_flag} 2>"$err" || rc=$?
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
              kubectl apply --server-side --force-conflicts --dry-run=server -f "{shard_out}/configmaps.yaml"{rules_file}
              kubectl apply --server-side --force-conflicts -f "{shard_out}/configmaps.yaml"{rules_file}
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
                checkout=CHECKOUT_ACTION,
                chart=THRESHOLD_EXPORTER_CHART,
                chart_version=THRESHOLD_EXPORTER_CHART_VERSION,
                helm_values=_offset_path(offset, _HELM_VALUES_REL.as_posix()),
                shard_out=_SHARD_OUT_REL,
                too_old=_github_split_too_old_lines(' ' * 8, rules=ships_rules),
                rules_note=(" issue 5097: it also\n"
                            "    # compiles CONFIG_DIR's _custom_alerts into the rules ConfigMap your\n"
                            "    # Prometheus mounts (prometheus-rules-custom-alerts)."
                            if ships_rules else ''),
                rules_flag=(' \\\n' + ' ' * 10 + '--custom-alert-rules configmap'
                            if ships_rules else ''),
                rules_file=(f' -f "{_SHARD_OUT_REL}/custom-alert-rules.yaml"'
                            if ships_rules else ''),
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


def _gen_github_actions(
    namespace: str,
    da_tools_image: str,
    deploy_method: str,
    *,
    offset: str = '',
    rules: str = RULES_CONFIGMAP,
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
        _build_github_apply_stage(deploy_method, namespace, offset, rules=rules), '  ',
    )

    return textwrap.dedent("""\
    # Dynamic Alerting CI/CD Pipeline
    # Generated by: da-tools init
    # Docs: https://vencil.github.io/Dynamic-Alerting-Integrations/integration/gitops-deployment/
    #
    # Three stages:
    #   1. Validate: Schema + routing guardrails + domain policy
    #   2. Generate: Check Alertmanager routes + blast radius diff (PR comment)
    #   3. Apply:    Deploy to cluster (manual trigger only)
    # Routing (_routing*) is only checked: no stage loads it into
    # Alertmanager. How to: "Stage 3: Apply" on the Docs page.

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
          - uses: {checkout}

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
                  -v "${{{{ github.workspace }}}}/${{{{ env.CONFIG_DIR }}}}:/data/conf.d:ro" \\
                  ${{{{ env.DA_TOOLS_IMAGE }}}} \\
                  lint /data/rules --config-dir /data/conf.d --ci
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
          - uses: {checkout}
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

          - name: Check Alertmanager routes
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
                echo "| Check Alertmanager routes | \\`${{ROUTES_OUTCOME:-did not run}}\\` |"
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
            uses: {sticky}
            with:
              path: .output/blast-radius.md
              header: dynamic-alerting-blast-radius
    {apply_stage}
    """).format(
        checkout=CHECKOUT_ACTION,
        sticky=STICKY_COMMENT_ACTION,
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
            deploy_method, ' ' * 6, _offset_path(offset, _RENDER_CONFIG_REL), rules=rules),
    )


__all__ = [
    '_gen_github_actions',
]
