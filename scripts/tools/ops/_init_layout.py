"""Where `da-tools init` puts things: every output-relative path it writes or
reads back, and the offset of the output directory inside the enclosing
repository (issue 1454 C).
"""
from __future__ import annotations

from typing import Optional

from pathlib import Path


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

#: #4477 (ADR-042): where `--deploy kustomize` keeps conf.d's split, committed,
#: relative to the render config's directory. Inside the kustomize base, so
#: the base lists it as a resource with no symlink and kustomize's default
#: load restrictor builds it. ⛔ Not a choice of init's: da-guard fixes it
#: (`renderOutDirRel`, cmd/da-guard/confd_split.go; `--print out_dir` prints
#: it), and the render config has no key for it.
#: test_init_rendered_shards.py holds the two equal.
_RENDERED_REL = 'kustomize/base/rendered'

#: #4570: `--deploy kustomize`'s render config, beside conf.d/: the one place
#: the repository names the shards' namespace and name prefix. The pre-commit
#: hook, the CI check and the apply stage all read it (`confd-split
#: --render-config`, `--print`); none of them carries a copy.
_RENDER_CONFIG_REL = 'da-render.yaml'

#: #4570: `--deploy kustomize`'s attributes file, beside the render config.
#: The generator service splits conf.d's git objects; the CI and the
#: pre-commit hook split a checkout and compare it with the committed split.
#: The two agree only when every checkout has the objects' bytes, and with no
#: attribute a checkout converts line endings by its own `core.autocrlf` (a
#: Windows clone: CRLF). So conf.d (every file, nested too), the render
#: config and the split are pinned `-text`: never converted, on commit or on
#: checkout, so the working tree the pre-commit hook splits, the object the
#: service splits and every checkout the CI splits are the same bytes
#: (`text eol=lf` would normalize a CRLF working tree on commit: the hook's
#: split would then differ from every checkout's). The service refuses a
#: render of a base commit that does not pin them (`render_config`).
#: ⛔ init never writes over an existing file here: it writes one only when
#: there is none, and otherwise prints the lines to add
#: (`_gitattributes_status`).
_GITATTRIBUTES_REL = '.gitattributes'

#: conf.d, relative to the output directory (the `CONFIG_DIR` of the
#: generated CI is this behind the output's offset).
_CONFD_REL = 'conf.d'

#: The shard name prefix init writes into the render config (da-guard's own
#: default for `--name`).
_RENDER_NAME = 'threshold-config'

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

#: #4570: where init writes the kustomize base, relative to the render
#: config's directory. Its kustomization.yaml lists the shards by their path
#: relative to it (`_RENDERED_IN_BASE`).
_KUSTOMIZE_BASE_REL = 'kustomize/base'

#: `_RENDERED_REL` as the base's kustomization.yaml names it.
_RENDERED_IN_BASE = _RENDERED_REL.removeprefix(_KUSTOMIZE_BASE_REL + '/')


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


#: The marker and its ownership ledger (issue 1465; `_init_ownership`).
_MARKER_REL = '.da-init.yaml'

#: The pre-commit snippet (`_init_precommit`); the customer merges it into
#: their own `.pre-commit-config.yaml`.
_PRECOMMIT_SNIPPET_REL = '.pre-commit-config.da.yaml'


__all__ = [
    '_CONFD_REL',
    '_GITATTRIBUTES_REL',
    '_GH_WORKFLOW_REL',
    '_GL_PIPELINE_REL',
    '_GL_ROOT_SHELL_REL',
    '_HELM_VALUES_REL',
    '_MARKER_REL',
    '_PRECOMMIT_SNIPPET_REL',
    '_RENDERED_IN_BASE',
    '_RENDERED_REL',
    '_RENDER_CONFIG_REL',
    '_RENDER_DOTENV',
    '_RENDER_NAME',
    '_RENDER_NS_VAR',
    '_SHARD_OUT_REL',
    '_enclosing_repo_root',
    '_offset_path',
    '_output_offset',
]
