"""Version SSOT readers for the dx doc-generation tools.

`generate_doc_map.py` and `generate_tool_map.py`
all stamp a `version:` field into the frontmatter of the docs they emit.
Hardcoding that string in the generator source means a release bump has to
patch the Python source by hand — `bump_docs.py --check` cannot see it
because the version lives in a runtime-generated string, not a checked-in
frontmatter field (this bit the v2.8.0 -> v2.8.1 release commit, PR #503).

Centralising the lookup here lets every generator derive the version from the
same source of truth that `bump_docs.py` already maintains, so a
`bump_docs.py --platform` run propagates automatically.
"""
from __future__ import annotations

import re
from pathlib import Path

# scripts/tools/_lib_versions.py -> repo root
REPO_ROOT = Path(__file__).resolve().parents[2]

# Last-resort fallbacks, used only when the SSOT file is missing or
# unparseable. The live path is the read below; bump_docs.py keeps the
# SSOT current on every release.
_PLATFORM_VERSION_FALLBACK = "v2.8.1"

# The file the platform version is declared in: `extra.platform_version` of
# the docs site config, which bump_docs.py already writes on every release.
#
# ⛔ Not AGENTS.md / CLAUDE.md (#5041). The version used to live in the agent
# context file's 專案概覽 sentence, so every release edited an AI file and
# rewording that file turned four version lints red. Product data lives in
# product files; the agent files may point at it but are never read as data.
# Every reader and writer names this constant instead of spelling the file.
PLATFORM_VERSION_DOC = "mkdocs.yml"
_DA_TOOLS_VERSION_FALLBACK = "1.11.0"

# The suffix alphabet matches `_lib_compat.SEMVER_PATTERN` (underscore
# included), so every value `bump_docs --platform` accepts and writes reads back.
_VERSION_TOKEN = r"([0-9]+\.[0-9]+(?:\.[0-9]+)?(?:[-+][0-9A-Za-z._-]+)?)"
# The top-level `extra:` mapping. Must be a line of its own at column 0, so a
# nested `extra:` key or a comment that mentions it cannot move the search.
_EXTRA_BLOCK_RE = re.compile(r"(?m)^extra:[^\S\n]*(?:#[^\n]*)?$")
# The next top-level key ends the block.
_TOP_LEVEL_KEY_RE = re.compile(r"(?m)^[^\s#][^\n]*:")
# The indentation of the block's first key: the depth of its direct children.
_FIRST_CHILD_RE = re.compile(r"(?m)^([^\S\n]+)[^\s#]")
# `  platform_version: "2.9.0"` directly inside the block. Whitespace is
# horizontal-only so the value can never be taken from a later line, and the
# quotes are optional so a hand-edited unquoted value still reads. The
# indentation is filled in per file (see read_platform_version), so a deeper
# `extra.<map>.platform_version` cannot answer for the direct child.
_PLATFORM_VERSION_TAIL = (
    r"platform_version:[^\S\n]*([\"']?)v?"
    + _VERSION_TOKEN + r"\1[^\S\n]*(?:#[^\n]*)?$")


def read_platform_version(
    default: str = _PLATFORM_VERSION_FALLBACK,
    doc: Path | None = None,
) -> str:
    """Return the platform version (e.g. ``v2.9.0``) from PLATFORM_VERSION_DOC.

    Reads ``extra.platform_version`` of the mkdocs config. Returns *default*
    when that file is missing, has no top-level ``extra:`` block, or the block
    has no well-formed ``platform_version``.

    Args:
        default: value returned when the version cannot be read. Pass ``""``
            when the caller needs to *detect* that failure rather than paper
            over it with a stale release string.
        doc: override the file to read. Exists so callers that keep
            their own SSOT-path constant can inject it in tests instead of
            reaching the real repository file.
    """
    path = Path(doc) if doc is not None else REPO_ROOT / PLATFORM_VERSION_DOC
    if not path.exists():
        return default
    text = path.read_text(encoding="utf-8")

    # A regex, not yaml.safe_load: mkdocs.yml carries `!!python/name:` tags
    # that safe_load refuses, and the callers include tools that must not
    # depend on PyYAML being importable.
    anchor = _EXTRA_BLOCK_RE.search(text)
    if anchor is None:
        return default
    block = text[anchor.end():]
    nxt = _TOP_LEVEL_KEY_RE.search(block)
    if nxt is not None:
        block = block[:nxt.start()]
    child = _FIRST_CHILD_RE.search(block)
    if child is None:
        return default
    m = re.search("(?m)^" + re.escape(child.group(1)) + _PLATFORM_VERSION_TAIL,
                  block)
    if m is None:
        return default
    return "v" + m.group(2)


class PlatformVersionUnreadable(RuntimeError):
    """The platform version could not be read from PLATFORM_VERSION_DOC.

    Raised by :func:`require_platform_version` so that callers which *stamp*
    the version into generated artefacts can fail instead of writing a stale
    one. Callers should translate this into their own exit-code contract
    rather than letting it surface as a traceback.
    """


def require_platform_version(doc: "Path | None" = None) -> str:
    """Return the platform version, or raise if it cannot be read.

    ⛔ Use this instead of ``read_platform_version()`` whenever the value is
    written into a file. The default fallback exists for read-only callers
    that can tolerate an approximation; for a generator it is the worst
    possible behaviour — `_PLATFORM_VERSION_FALLBACK` is a hard-coded release
    string that nothing updates, so a broken anchor silently stamps a version
    that was current at some point in the past. #1480: `generate_doc_map` and
    `generate_tool_map` both did exactly that, writing `version:` into the
    frontmatter of `doc-map.md` / `tool-map.md` — the very field the revived
    `check_platform_version` validates.
    """
    version = read_platform_version(default="", doc=doc)
    if not version:
        raise PlatformVersionUnreadable(
            f"could not read the platform version from {PLATFORM_VERSION_DOC}; refusing to "
            "stamp the stale fallback %r into generated output. Fix the "
            "reader in _lib_versions.read_platform_version."
            % _PLATFORM_VERSION_FALLBACK)
    return version


def read_da_tools_version(default: str = _DA_TOOLS_VERSION_FALLBACK) -> str:
    """Return the da-tools version (e.g. ``1.11.0``) from its VERSION file."""
    ver_file = REPO_ROOT / "components" / "da-tools" / "app" / "VERSION"
    if ver_file.exists():
        tv = ver_file.read_text(encoding="utf-8").strip()
        if re.match(r"^[0-9]+\.[0-9]+\.[0-9]+$", tv):
            return tv
    return default
