"""mkdocs hook — materialize repo-root ``rule-packs/*.md`` into ``docs/rule-packs/`` for
the build, symlink-free and cross-platform.

Replaces the former ``docs/rule-packs -> ../rule-packs`` git symlink. That symlink
materialized as a 13-byte text file on Windows (``core.symlinks=false``), so
``mkdocs build`` could not traverse it and emitted ~32 ``rule-packs/* not found``
warnings locally that were green on Linux CI (where the symlink resolved) — forcing
``MKDOCS_STRICT_BYPASS=1`` pushes. Copying the markdown in ``on_pre_build`` (before
mkdocs' file discovery and the static-i18n plugin run) lets the files be processed
natively — including i18n ``.en.md`` pairing — exactly as the symlink used to, on
every platform, so the local strict build now matches CI.

Why a pre-build copy rather than an ``on_files`` File injection: ``hooks:`` run *after*
plugins for a given event, so files appended in ``on_files`` arrive too late for
mkdocs-static-i18n and trip its "Unhandled file case" warning. Seeding them on disk
before discovery avoids that entirely.

``rule-packs/`` stays at the repo root: it is a real artifact dir consumed by da-tools
and the generators (generate_platform_data / generate_rule_pack_readme / …). Only its
markdown docs are surfaced as site pages (nav: ``rule-packs/README.md`` +
``rule-packs/ALERT-REFERENCE.md``); the rule-pack YAMLs stay data, not pages. The
transient ``docs/rule-packs/`` copy is gitignored and removed when the build ends,
whether it succeeds (``on_post_build``) or fails (``on_build_error``, #4251), and
cleared before every build (``on_pre_build``) so a copy a killed build left behind is
never served. The lints that read site pages read ``RULE_PACK_DOCS`` at their source
(``scripts/tools/_lib_site_pages.py``), never the copy.

This hook runs for every mkdocs invocation (local wrapper, docs-ci, and the raw
``mkdocs gh-deploy`` in mkdocs-deploy.yaml), so one mechanism covers all paths.

The copy is read back (by mkdocs), so its writes are the artifact class's
(#3981): the directory through ``ensure_dir``, the pages through
``write_repo_artifacts`` — every page judged writable before the first is
written, ``0644``, the source's mtime; only the links into ``docs/`` are
rewritten (``site_text``). What is at ``docs/rule-packs`` and is not a
directory — the retired ``docs/rule-packs -> ../rule-packs`` symlink, or a
file a Windows checkout made of it — is this hook's own stale output and is
unlinked (a symlink's target is never touched): it used to end the build with
``SameFileError`` (the copy onto itself through the link) or
``FileExistsError``.
"""

import os
import shutil
import sys
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "tools")
sys.path.insert(0, _TOOLS)
from _lib_output import ensure_dir, write_repo_artifacts  # noqa: E402  (#3981)

# Markdown docs surfaced into the site. ALERT-REFERENCE.en.md is the i18n EN pair
# of ALERT-REFERENCE.md (docs_structure: suffix); README.md is ZH-only today.
RULE_PACK_DOCS = ("README.md", "ALERT-REFERENCE.md", "ALERT-REFERENCE.en.md")


def site_text(source: bytes) -> bytes:
    """The page as served from docs/rule-packs/: a link the source writes as a
    repo path (``../docs/X.md``) becomes ``../X.md``. Nothing else changes."""
    return source.replace(b"](../docs/", b"](../")


def _dest_dir(config):
    repo_root = Path(config["config_file_path"]).parent
    return repo_root / "docs" / "rule-packs", repo_root / "rule-packs"


#: The copy ``on_pre_build`` made this run, for ``on_build_error``.
_SEEDED = None


def on_pre_build(config):
    """Seed docs/rule-packs/ from the repo-root rule-packs/ before file discovery."""
    global _SEEDED
    # mkdocs restores sys.path once the hook module is loaded, and
    # `_lib_output` imports its implementation modules at call time: without
    # this, the first page write ends the build with ModuleNotFoundError.
    if _TOOLS not in sys.path:
        sys.path.insert(0, _TOOLS)
    dest, src = _dest_dir(config)
    if os.path.islink(dest) or (os.path.lexists(dest) and not dest.is_dir()):
        os.unlink(dest)  # the retired symlink, or a file in its place (module docstring)
    shutil.rmtree(dest, ignore_errors=True)  # a killed build's copy is never served
    ensure_dir(dest)
    _SEEDED = dest
    names = [name for name in RULE_PACK_DOCS if (src / name).is_file()]
    write_repo_artifacts([(dest / name, site_text((src / name).read_bytes())) for name in names])
    for name in names:
        # The source's mtime, as copy2 kept it: a `--dirty` build rebuilds a
        # page only when its source is newer than its copy.
        st = (src / name).stat()
        os.utime(dest / name, ns=(st.st_atime_ns, st.st_mtime_ns))


def on_post_build(config):
    """Remove the transient copy so the working tree stays clean."""
    dest, _ = _dest_dir(config)
    shutil.rmtree(dest, ignore_errors=True)


def on_build_error(error):
    """Remove the transient copy when the build fails too (#4251): mkdocs runs
    ``on_post_build`` only for a build that got that far, and hands this event
    no config, so the copy's path is the one ``on_pre_build`` seeded."""
    if _SEEDED is not None:
        shutil.rmtree(_SEEDED, ignore_errors=True)
