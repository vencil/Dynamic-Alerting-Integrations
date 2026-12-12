"""`run_init`: write every file of one run, conf.d/ first in one da-guard
batch, then the generated files, then the marker.
"""
from __future__ import annotations

import errno
import sys
from typing import Optional

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_python import ensure_dir_or_die, exit_on_output_write_error  # noqa: E402
from _lib_io import OutputWriteError, check_writable_artifact, write_repo_artifact  # noqa: E402
import _lib_write_check  # noqa: E402
import _lib_confedit  # noqa: E402
from _init_confd_content import _defaults_file, _tenant_file  # noqa: E402
from _init_layout import (  # noqa: E402
    _GH_WORKFLOW_REL, _GL_PIPELINE_REL, _GL_ROOT_SHELL_REL, _HELM_VALUES_REL,
    _MARKER_REL, _RENDERED_REL, _RENDER_CONFIG_REL, _output_offset,
)
from _init_ci_github import _gen_github_actions  # noqa: E402
from _init_ci_gitlab import _gen_gitlab_ci, _gen_gitlab_root_shell  # noqa: E402
from _init_gitlab_root import _gitlab_root_shell_is_needed  # noqa: E402
from _init_deploy import (  # noqa: E402
    _gen_helm_values, _gen_kustomize_base, _gen_kustomize_base_readme,
    _gen_kustomize_overlay, _gen_render_config, _render_kustomize_shards,
)
from _init_precommit import _gen_precommit_snippet  # noqa: E402
from _init_validate import _GIT_MODE_REFUSAL  # noqa: E402
from _init_confd_tree import _ConfdPlan, _conflict_message  # noqa: E402
from _init_plan import _plan_confd, _preview_files  # noqa: E402
from _init_ownership import (  # noqa: E402
    _OWN_LEDGER, _gen_da_init_marker, _read_ownership,
    _remove_stale_outside_confd, _sha256_file,
)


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
        # #4570: the one place the namespace and name are said.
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


__all__ = [
    '_ConfdWriteRefused',
    'run_init',
]
