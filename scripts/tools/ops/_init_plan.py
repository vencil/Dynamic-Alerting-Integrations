"""What one `da-tools init` run writes: the conf.d plan, and the preview
list of every path the run writes.

`_preview_files` is that list: `--dry-run` prints it, and the writability
check and the ownership ledger read it. `run_init` (`_init_generate`) writes
the same paths.
"""
from __future__ import annotations

import sys
from typing import Optional

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
import _lib_parse_tree  # noqa: E402
from _init_layout import (  # noqa: E402
    _GH_WORKFLOW_REL, _GL_PIPELINE_REL, _GL_ROOT_SHELL_REL, _HELM_VALUES_REL,
    _RENDERED_REL, _RENDER_CONFIG_REL,
)
from _init_gitlab_root import _gitlab_root_shell_is_needed  # noqa: E402
from _init_confd_tree import (  # noqa: E402
    _ConfdPlan, _ConfdTree, _Conflict, _PARSE_TREE_TIMEOUT_S,
    _case_variants_along,
)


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

# ============================================================
# The preview: every path one run writes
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


__all__ = [
    '_plan_confd',
    '_preview_files',
]
