"""The repo files the portal's production bundle ships, as esbuild reports them (#4402).

``tools/portal/build.mjs --inputs`` builds every registry tool's entry in memory with
a metafile and prints the metafile's input paths (nothing is written). This
module runs it through ``_lib_engine`` (``("node", "bundle-inputs")``) and
returns every input that is a file of this repo, outside the portal's
``node_modules``: the portal's own sources and data files, and also a file
elsewhere in the repo that the portal imports (``../../docs/assets/x.json``)
or that a symlink under the portal points at (the metafile records the real
path). What ships is what a user can read, wherever it lives.

A lint that scopes "what the portal shows a user" by this list scans exactly
what ships: an imported JSON data file is in it, a README or a source file
nothing imports is not.

Fail-closed — each of these is :class:`PortalBundleUnavailable`, never an
empty or a partial set, which would read as "nothing (more) to scan":

* no node, a build that fails (esbuild missing, an import that does not
  resolve), output that is not a non-empty list of paths;
* an input outside the repo (other than the portal's ``node_modules``): its
  text ships, and this repo's lints have no say over it;
* an input that is not a regular file: an import with a ``?`` / ``#``
  suffix, a ``data:`` URL, a path that is gone — there is no file whose text
  is what ships;
* a virtual module from a namespace the build does not define
  (:data:`VIRTUAL_NAMESPACES`), whose content no file holds;
* no input under the portal at all.
"""
from __future__ import annotations

import re
from pathlib import Path

import _lib_engine

REPO_ROOT = Path(__file__).resolve().parents[2]
PORTAL_DIR = REPO_ROOT / "tools" / "portal"

#: The build's own virtual modules (build.mjs's plugins), generated code with
#: no user text. ``portal-entry``: one entry per docs/assets/tool-registry.yaml
#: tool (tools/portal/registry-entries.mjs entrySource), a fixed template that
#: imports the tool's ``file:`` and entries/mount-tool.jsx (both inputs, so
#: scanned) and passes the tool's key and ``shell:`` to mountTool.
#: ``registry-roles``: the getting-started wizard's roles (#4839,
#: registry-entries.mjs rolesModuleSource), ``export default`` of the
#: role/icon/title/desc of docs/assets/tool-registry.yaml's ``roles:`` — the
#: same text the Hub already ships in dist/tool-registry.json, which the
#: codename lints do not scan either (check_codename_leak PORTAL_BUNDLE_URL_DIR).
#: Any other namespace is refused.
VIRTUAL_NAMESPACES: tuple[str, ...] = ("portal-entry", "registry-roles")

_NAMESPACED = re.compile(r"^([\w-]+):")


class PortalBundleUnavailable(Exception):
    """The bundle's inputs could not be listed: no verdict (exit 2)."""


def shipped_files(portal_dir: Path = PORTAL_DIR, *, repo_root: Path = REPO_ROOT,
                  timeout: float = 180) -> list[Path]:
    """The repo files in the portal's production bundle, resolved, sorted.

    Raises :class:`PortalBundleUnavailable` when the inputs cannot be listed,
    one of them is not a repo file this module can name (see the module
    docstring), or none of them is under the portal."""
    portal = portal_dir.resolve()
    repo = repo_root.resolve()
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise PortalBundleUnavailable(
            f"{node.reason}; the files the portal bundle ships could not be listed")
    result = _lib_engine.run(node, "bundle-inputs", ["build.mjs", "--inputs"],
                             cwd=str(portal), timeout=timeout, no_stdin=True)
    if isinstance(result, _lib_engine.NoVerdict):
        raise PortalBundleUnavailable(
            f"{result.message()}\n`node build.mjs --inputs` in {portal} listed no inputs"
            " (run `make portal-deps` if esbuild is missing)")
    # The modules the build resolves through (a symlink in a test fixture):
    # the metafile records their real paths.
    modules = (portal / "node_modules").resolve()
    out: set[Path] = set()
    refused: list[str] = []
    for raw in result.data:
        m = _NAMESPACED.match(raw)
        if m and not Path(raw).is_absolute():
            if m.group(1) not in VIRTUAL_NAMESPACES:
                refused.append(f"{raw} (a virtual module the build does not define)")
            continue
        p = Path(raw)
        if not p.is_absolute():
            refused.append(f"{raw} (not an absolute path)")
            continue
        if not p.is_file():     # `x.js?.json`, `<data:...>`, gone
            refused.append(f"{raw} (not a regular file: a `?`/`#` suffix, a data: URL, "
                           "or a path that is not there)")
            continue
        p = p.resolve()
        if p.is_relative_to(modules):
            continue
        if not p.is_relative_to(repo):
            refused.append(f"{raw} (outside the repo {repo})")
            continue
        out.add(p)
    if refused:
        raise PortalBundleUnavailable(
            f"`node build.mjs --inputs` in {portal} lists input(s) whose shipped text "
            "cannot be scanned: " + "; ".join(refused))
    if not any(p.is_relative_to(portal) for p in out):
        raise PortalBundleUnavailable(
            f"`node build.mjs --inputs` in {portal} listed {len(result.data)} input(s), "
            "none of them a portal file: the bundle's scope is unknown")
    return sorted(out)
