"""test_portal_no_source_maps.py — the built portal ships no source map (#4868).

The one-shot build (``npm run build``) is what every consumer ships: the
da-portal image copies ``docs/assets/dist/`` whole, and the Pages deploy
publishes it. A source map there publishes the portal source, comments
included, so the owner ruled (2026-12-15) that none ships: ``build.mjs``
writes maps only in watch mode or on ``--sourcemap`` (a debug rebuild from
a tag, never shipped).

Checked on the build output, not on ``build.mjs``'s text: every esbuild
setting that emits a map leaves one of two traces, and this reads both —
a ``*.map`` file (``linked``, ``external``, ``both``) or a
``sourceMappingURL`` comment in a bundle (``linked``, ``inline``, ``both``;
``inline`` carries the whole map as a data: URL and writes no file).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

_REPO = Path(__file__).resolve().parents[2]
_DIST = _REPO / "docs" / "assets" / "dist"
_MARKER = "sourceMappingURL"
_CI = _REPO / ".github" / "workflows" / "ci.yml"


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
        "the one-shot build ships source maps (build.mjs: maps are for --watch and --sourcemap only, #4868):\n  "
        + "\n  ".join(traces))


def test_portal_tests_runs_the_guard_on_its_build() -> None:
    """The guard only bites where dist was just built: the Portal Tests job.
    That step picks tests by name (``-k``), so a rename would drop the guard
    from CI with the step still green; pin that the selection still names it."""
    job = yaml.safe_load(_CI.read_text(encoding="utf-8"))["jobs"]["portal-tests-run"]
    runs = [(i, st) for i, st in enumerate(job["steps"])
            if "test_portal_no_source_maps.py" in st.get("run", "")]
    assert len(runs) == 1, "Portal Tests must run tests/shared/test_portal_no_source_maps.py exactly once"
    i, step = runs[0]
    assert step.get("env", {}).get("PORTAL_DIST_REQUIRED") == "1", "a missing dist must fail there, not skip"
    assert any(st.get("run", "").strip() == "npm run build" for st in job["steps"][:i]), (
        "the step must come after the portal build")
    # A failure that cannot fail the job is no guard.
    for where, body in (("job", job), ("step", step)):
        assert "continue-on-error" not in body and "if" not in body, (
            f"the {where} must not carry continue-on-error or if:")
    # `|| true` swallows the exit code; so does a pipe (`| tee`), since the
    # step's shell has no pipefail.
    assert "|" not in step["run"], "the step must not pipe or `||` the pytest exit code away"
    # pytest uses the last -k; read every spelling (-k x, -k=x, -kx, quoted).
    # Only a single keyword is read: an expression (`a or b`, `not x`) would
    # need pytest's own evaluation, so it is refused rather than half-read.
    sel = [q1 or q2 or bare for q1, q2, bare in re.findall(
        r"""(?<!\S)-k(?:\s+|=)?(?:'([^']*)'|"([^"]*)"|(\S+))""", step["run"])]
    assert "--deselect" not in step["run"], "the step must not deselect tests"
    if sel:
        assert re.fullmatch(r"\w+", sel[-1]), (
            f"-k {sel[-1]!r}: give one keyword, not an expression, so this check can read it")
        assert sel[-1] in test_the_built_bundles_ship_no_source_map.__name__, (
            f"-k {sel[-1]} no longer selects test_the_built_bundles_ship_no_source_map")


# What builds the dist that ships, and the files that could pass it a flag.
# The Makefile is read as every file make reads for it (#5021), so it is not
# in the tuple of single files.
_SHIPPING_BUILDS = ("components/da-portal/Dockerfile", ".github/workflows/mkdocs-deploy.yaml",
                    "tools/portal/package.json")


def _shipping_build_lines():
    """(file, line number, line) of every shipping build file."""
    for rel in _SHIPPING_BUILDS:
        for n, line in enumerate((_REPO / rel).read_text(encoding="utf-8").splitlines(), 1):
            yield rel, n, line
    for src in _lib_makefile.lines(_REPO):
        yield src.path, src.lineno, src.text


def test_no_shipping_build_asks_for_source_maps() -> None:
    """``--sourcemap`` is for a debug rebuild from a tag. The dist guard reads
    only the Portal Tests build, so a consumer that passed the flag
    (``npm run build -- --sourcemap``, or a package.json script that does)
    would ship maps with CI green."""
    bad = [f"{rel}:{n}: {line.strip()}" for rel, n, line in _shipping_build_lines()
           if "--sourcemap" in line]
    assert not bad, "a shipping build passes --sourcemap:\n  " + "\n  ".join(bad)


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
