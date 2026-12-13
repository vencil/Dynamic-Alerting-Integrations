"""Reading the customer's own root `.gitlab-ci.yml` (#1357): whether it already
includes the generated pipeline, and what to tell the customer when it does
not. init never rewrites a root pipeline it did not write.
"""
from __future__ import annotations

import re
import sys

from pathlib import Path

import yaml

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_yaml_strict import DuplicateKeyError, strict_safe_load  # noqa: E402
from _init_layout import _GL_PIPELINE_REL, _GL_ROOT_SHELL_REL, _enclosing_repo_root  # noqa: E402
from _init_dupkey import _duplicate_key_in, _duplicate_key_where  # noqa: E402
from _init_ci_gitlab import _GL_INCLUDE_SNIPPET, _GL_WIRING_EXAMPLE, _gl_block_for  # noqa: E402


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


__all__ = [
    '_GL_INCLUDE_KEY_RE',
    '_GL_ROOT_ALREADY_WIRED',
    '_GL_ROOT_CREATE',
    '_GL_ROOT_DUPLICATE_KEY',
    '_GL_ROOT_NEEDS_CONVERT',
    '_GL_ROOT_NEEDS_INCLUDE',
    '_GL_ROOT_UNPARSEABLE',
    '_classify_root_file',
    '_gitlab_root_includes',
    '_gitlab_root_shell_is_needed',
    '_gitlab_root_shell_status',
    '_gitlab_root_snippet_for',
    '_gl_duplicate_key_text',
]
