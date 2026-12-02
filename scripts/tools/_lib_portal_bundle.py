"""The portal files the production bundle ships, as esbuild reports them (#4402).

``tools/portal/build.mjs --inputs`` builds every manifest entry in memory with
a metafile and prints the metafile's input paths (nothing is written). This
module runs it through ``_lib_engine`` (``("node", "bundle-inputs")``) and
returns the inputs that are the portal's own files: under ``tools/portal``,
outside ``node_modules``, virtual modules (``lucide-virtual:...``) dropped.

A lint that scopes "what in the portal reaches a user" by this list scans
exactly what ships: an imported JSON data file is in it, a README or a source
file nothing imports is not.

Fail-closed: no node, a build that fails (esbuild missing, an import that
does not resolve), output that is not a list of paths, or a list with none of
the portal's own files is :class:`PortalBundleUnavailable`, never an empty
set. An empty set would read as "nothing to scan", the clean verdict.
"""
from __future__ import annotations

from pathlib import Path

import _lib_engine

REPO_ROOT = Path(__file__).resolve().parents[2]
PORTAL_DIR = REPO_ROOT / "tools" / "portal"


class PortalBundleUnavailable(Exception):
    """The bundle's inputs could not be listed: no verdict (exit 2)."""


def shipped_files(portal_dir: Path = PORTAL_DIR, *, timeout: float = 180) -> list[Path]:
    """The portal's own files in the production bundle, resolved, sorted.

    Raises :class:`PortalBundleUnavailable` when the inputs cannot be listed
    or none of them is a portal file."""
    portal = portal_dir.resolve()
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
    modules = portal / "node_modules"
    out: set[Path] = set()
    for raw in result.data:
        p = Path(raw)
        if not p.is_absolute():     # a virtual module, e.g. lucide-virtual:lucide-react
            continue
        p = p.resolve()
        if p.is_relative_to(portal) and not p.is_relative_to(modules):
            out.add(p)
    if not out:
        raise PortalBundleUnavailable(
            f"`node build.mjs --inputs` in {portal} listed {len(result.data)} input(s), "
            "none of them a portal file: the bundle's scope is unknown")
    return sorted(out)
