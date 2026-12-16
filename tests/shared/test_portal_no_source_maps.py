"""test_portal_no_source_maps.py — the built portal ships no source map (#4868).

The one-shot build (``npm run build``) is what every consumer ships: the
da-portal image copies ``docs/assets/dist/`` whole, and the Pages deploy
publishes it. A source map there publishes the portal source, comments
included, so the owner ruled (2026-12-15) that none ships: ``build.mjs``
writes maps only in watch mode.

Checked on the build output, not on ``build.mjs``'s text: every esbuild
setting that emits a map leaves one of two traces, and this reads both —
a ``*.map`` file (``linked``, ``external``, ``both``) or a
``sourceMappingURL`` comment in a bundle (``linked``, ``inline``, ``both``;
``inline`` carries the whole map as a data: URL and writes no file).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_DIST = _REPO / "docs" / "assets" / "dist"
_MARKER = "sourceMappingURL"


def source_map_traces(dist: Path) -> list[str]:
    """Every source map trace under *dist*, as ``<relative path>: <why>``."""
    out = []
    for p in sorted(dist.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(dist).as_posix()
        if p.suffix == ".map":
            out.append(f"{rel}: a source map file")
        elif p.suffix in (".js", ".css") and _MARKER in p.read_text(encoding="utf-8", errors="replace"):
            out.append(f"{rel}: links a source map ({_MARKER})")
    return out


def test_the_built_bundles_ship_no_source_map() -> None:
    """Runs in the Portal Tests job, which builds first and sets
    PORTAL_DIST_REQUIRED=1: there a missing dist fails instead of skipping."""
    if not (_DIST.is_dir() and any(_DIST.glob("*.js"))):
        if os.environ.get("PORTAL_DIST_REQUIRED") == "1":
            pytest.fail("docs/assets/dist has no bundles, but PORTAL_DIST_REQUIRED=1")
        pytest.skip("docs/assets/dist is not built (make portal-build); CI checks it in Portal Tests")
    traces = source_map_traces(_DIST)
    assert not traces, (
        "the one-shot build ships source maps (build.mjs: maps are for --watch only, #4868):\n  "
        + "\n  ".join(traces))


# (files to write, the traces that must be reported): each esbuild sourcemap
# mode's output shape, and what is not a trace.
@pytest.mark.parametrize("files, want", [
    ({"a.js": "x();\n"}, []),
    ({"a.js": "x();\n//# sourceMappingURL=a.js.map\n", "a.js.map": "{}"},
     ["a.js: links a source map (sourceMappingURL)", "a.js.map: a source map file"]),
    ({"a.js": "x();\n", "a.js.map": "{}"}, ["a.js.map: a source map file"]),
    ({"a.js": "x();\n//# sourceMappingURL=data:application/json;base64,e30=\n"},
     ["a.js: links a source map (sourceMappingURL)"]),
    ({"t.css": "a{}\n/*# sourceMappingURL=t.css.map */\n"},
     ["t.css: links a source map (sourceMappingURL)"]),
    ({"sub/c.js.map": "{}"}, ["sub/c.js.map: a source map file"]),
    ({"tool-registry.json": '{"sourceMappingURL": 1}'}, []),
], ids=["clean", "linked", "external", "inline", "css", "subdir", "json-not-read"])
def test_every_source_map_shape_is_reported(tmp_path: Path, files: dict[str, str], want: list[str]) -> None:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert source_map_traces(tmp_path) == want
