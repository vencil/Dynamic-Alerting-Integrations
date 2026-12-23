"""What one `da-tools init` run writes: the table of generated artifacts, the
conf.d plan, and the preview list built from both.

`_preview_files` is the one list of paths a run writes: `--dry-run` prints
it, the writability check and the ownership ledger read it, and `run_init`
writes the same `ARTIFACTS` rows in the same order.
"""
from __future__ import annotations

import sys
from typing import Callable, NamedTuple, Optional

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
import _lib_parse_tree  # noqa: E402
from _init_layout import (  # noqa: E402
    _GH_WORKFLOW_REL, _GL_PIPELINE_REL, _GL_ROOT_SHELL_REL, _HELM_VALUES_REL,
    _KUSTOMIZE_BASE_REL, _MARKER_REL, _PRECOMMIT_SNIPPET_REL, _RENDERED_REL,
    _RENDER_CONFIG_REL,
)
from _init_ci_common import RULES_CONFIGMAP  # noqa: E402
from _init_ci_github import _gen_github_actions  # noqa: E402
from _init_ci_gitlab import _gen_gitlab_ci, _gen_gitlab_root_shell  # noqa: E402
from _init_deploy import (  # noqa: E402
    _RULES_FILE, _SHARD_FILES, _gen_helm_values, _gen_kustomize_base,
    _gen_kustomize_base_readme, _gen_kustomize_overlay, _gen_render_config,
)
from _init_precommit import _gen_precommit_snippet  # noqa: E402
from _init_gitlab_root import _gitlab_root_shell_is_needed  # noqa: E402
from _init_confd_tree import (  # noqa: E402
    _ConfdPlan, _ConfdTree, _Conflict, _PARSE_TREE_TIMEOUT_S,
    _case_variants_along,
)


def _plan_confd(config: dict, output_dir: str) -> _ConfdPlan:
    """Decide which conf.d carriers this run may write (#1942).

    One `da-guard parse-tree` document of conf.d (`_ConfdTree`, ADR-203 §2):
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
                                            None, _PARSE_TREE_TIMEOUT_S, rules=_rules(config))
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

# ============================================================
# ARTIFACTS: every file a run generates, other than conf.d's
# ============================================================
#
# ⛔ One row per file, read by BOTH sides: `_preview_files` lists the rows
# (`--dry-run`, the writability check before any write, the ownership ledger's
# "still generated" set) and `run_init` writes them. They used to be two
# hand-kept lists — the preview re-spelled every path and condition `run_init`
# wrote — held equal only by `test_dry_run_preview_matches_what_run_init_writes`.
# A new generated file is a new row here, and nothing else.
#
# conf.d's files are not rows: which of them a run writes is `_plan_confd`'s
# answer, and they go to `da-guard write` in one batch before any row.

#: `step` — when `run_init` writes a row. Rows of one step are written in
#: table order; the table order is also the preview's order.
_STEP_FILES = 'files'    # rendered from the config, in the first pass
_STEP_SPLIT = 'split'    # conf.d's split (#4477): one da-guard call after the
                         # first pass writes all of these, or none and a WARN
_STEP_AFTER_SPLIT = 'after-split'  # rendered from the config, after the split
                         # (only so the summary keeps the order it always had)
_STEP_MARKER = 'marker'  # the marker, last: its ledger hashes every file above


class _Artifact(NamedTuple):
    """One generated file (see ARTIFACTS)."""
    #: Output-relative POSIX path.
    rel: str
    #: (config, output_dir) -> whether this run writes the file.
    when: Callable[[dict, str], bool]
    #: (config, offset) -> the file's content; None for a row `run_init`
    #: writes from its own step (`_STEP_SPLIT`, `_STEP_MARKER`).
    render: Optional[Callable[[dict, str], str]]
    step: str = _STEP_FILES


def _always(config: dict, output_dir: str) -> bool:
    return True


def _github(config: dict, output_dir: str) -> bool:
    return config['ci'] in ('github', 'both')


def _gitlab(config: dict, output_dir: str) -> bool:
    return config['ci'] in ('gitlab', 'both')


def _gitlab_root_shell(config: dict, output_dir: str) -> bool:
    # #1357: the one artifact whose existence depends on the target repo
    # rather than on the flags. Listing it unconditionally would tell a
    # customer who already has a root pipeline that we are about to write over
    # it — the exact fear `--dry-run` exists to settle. `run_init` asks after
    # writing the pipeline above it, and never writes it over an existing file.
    return _gitlab(config, output_dir) and _gitlab_root_shell_is_needed(output_dir)


def _rules(config: dict) -> str:
    """`--custom-alert-rules` (#5097), of a config that may predate it."""
    return config.get('custom_alert_rules') or RULES_CONFIGMAP


def _ships(name: str) -> Callable[[dict, str], bool]:
    """Whether --deploy kustomize commits the split's file *name*."""
    return lambda config, output_dir: _kustomize(config, output_dir) and (
        name != _RULES_FILE or _rules(config) == RULES_CONFIGMAP)


def _kustomize(config: dict, output_dir: str) -> bool:
    return config['deploy'] == 'kustomize'


def _base(name: str) -> str:
    return f'{_KUSTOMIZE_BASE_REL}/{name}'


ARTIFACTS: tuple[_Artifact, ...] = (
    _Artifact(_GH_WORKFLOW_REL.as_posix(), _github,
              lambda c, offset: _gen_github_actions(
                  c['namespace'], c['da_tools_image'], c['deploy'],
                  offset=offset, rules=_rules(c))),
    _Artifact(_GL_PIPELINE_REL.as_posix(), _gitlab,
              lambda c, offset: _gen_gitlab_ci(
                  c['namespace'], c['da_tools_image'], c['deploy'],
                  offset=offset, rules=_rules(c))),
    # #1357 — the pipeline above is inert on its own: GitLab auto-loads only
    # the root file. When the customer already has one, `_print_summary`
    # prints the include for them to paste instead.
    _Artifact(_GL_ROOT_SHELL_REL.as_posix(), _gitlab_root_shell,
              lambda c, offset: _gen_gitlab_root_shell()),
    # issue 1454 B: both apply stages pass `-f environments/prod/values.yaml`;
    # #4477: both deploys end in `helm upgrade -f` this file (the kustomize
    # one with the committed shards' values beside it).
    _Artifact(_HELM_VALUES_REL.as_posix(), _always,
              lambda c, offset: _gen_helm_values()),
    # #4570: the one place the namespace and the shard name prefix are said.
    _Artifact(_RENDER_CONFIG_REL, _kustomize,
              lambda c, offset: _gen_render_config(c['namespace'], _rules(c))),
    _Artifact(_base('kustomization.yaml'), _kustomize,
              lambda c, offset: _gen_kustomize_base(_rules(c))),
    _Artifact(_base('README.md'), _kustomize,
              lambda c, offset: _gen_kustomize_base_readme()),
    # #4477: conf.d's split, committed — after conf.d/ is final, so it is the
    # split of the tree as written. Named by da-guard (`_render_kustomize_shards`).
    *(_Artifact(f'{_RENDERED_REL}/{name}', _ships(name), None, _STEP_SPLIT)
      for name in _SHARD_FILES),
    *(_Artifact(f'kustomize/overlays/{env}/kustomization.yaml', _kustomize,
                lambda c, offset, env=env: _gen_kustomize_overlay(env))
      for env in ('dev', 'prod')),
    _Artifact(_PRECOMMIT_SNIPPET_REL, _always,
              lambda c, offset: _gen_precommit_snippet(
                  c['da_tools_image'], offset, c['deploy'] == 'kustomize'),
              _STEP_AFTER_SPLIT),
    _Artifact(_MARKER_REL, _always, None, _STEP_MARKER),
)


def _preview_files(config: dict, output_dir: str,
                   plan: Optional[_ConfdPlan] = None) -> list[str]:
    """Return list of file paths that would be created (without writing).

    The conf.d half follows `_plan_confd` (#1942), exactly as `run_init` does:
    a carrier the run leaves to the customer is not listed. The rest is every
    `ARTIFACTS` row this configuration writes, in table order.

    Paths use POSIX separators (forward-slash) regardless of OS, since
    these strings are shown to the user as "what will be created" preview
    output — cross-platform consistent display matters more than native
    separator. Same rationale as _snapshot_mtimes (PR #319).
    """
    out = Path(output_dir)
    paths: list[str] = []
    if plan is None:
        plan = _plan_confd(config, output_dir)

    def _add(p: Path) -> None:
        paths.append(p.as_posix())

    if plan.write_defaults:
        _add(out / 'conf.d' / '_defaults.yaml')
    for t in plan.generate:
        _add(out / 'conf.d' / f'{t}.yaml')
    for artifact in ARTIFACTS:
        if artifact.when(config, output_dir):
            _add(out / artifact.rel)
    return paths

__all__ = [
    'ARTIFACTS',
    '_STEP_AFTER_SPLIT',
    '_STEP_FILES',
    '_STEP_SPLIT',
    '_plan_confd',
    '_preview_files',
    '_rules',
]
