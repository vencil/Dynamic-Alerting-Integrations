"""One render base per chart, and every renderer reads it from one place (#4735).

A chart that refuses to render under bare defaults (tenant-api needs
writeBack.mode and a git conf.d, threshold-exporter needs the ConfigMaps it
mounts, victorialogs needs a Secret per consumer) needs values to render at
all. Before #4735 there were three copies of those values: `--set`s in
check_iac_helm (RENDER_BASE_SETS), a different values file in tests/helm, and
a dict per lint or test that rendered one of the charts. They disagreed — the
lints rendered tenant-api's PR mode, the tests its direct mode — so two guards
over "the same chart" judged two different manifests.

The one list is now scripts/tools/lint/check_iac_helm.py RENDER_BASE_VALUES.
Lints build their helm arguments with ``render_args`` (or read the list);
tests with tests/helm/_render_baseline.py (``baseline_args`` /
``render_base_file``). These tests turn red when a renderer writes its own
copy again.

⛔ What is searched for is derived, not written here: the file names and values
come from RENDER_BASE_VALUES itself, the files scanned are what git tracks,
and a lint "renders a chart" when its AST holds a `helm template` argument
list. The value-by-value scan matches the `--set` spelling only (see its test). Each
walker asserts it found something, so a refactor that moves the sites out of
reach is a failure here, not a silent pass.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(_REPO / "tests"))
from check_iac_helm import RENDER_BASE_VALUES  # noqa: E402
from _tree import REPO_ROOT, repo_files  # noqa: E402

#: Files that may name a render-base file by its path. Each holds a reason.
_MAY_NAME_A_BASE_FILE = {
    # The one list.
    "scripts/tools/lint/check_iac_helm.py",
    # Go cannot import the Python list; it renders tenant-api the way the
    # chart's own Go tests do, on the same file.
    "tests/oauth2-proxy/chart_test.go",
}
#: Files that are code or configuration a renderer could hold a copy in.
_CODE_SUFFIXES = (".py", ".go", ".sh", ".mk", ".yml", ".yaml", ".json", ".toml", ".cfg")
#: Files that may spell every value of a render base. Each holds a reason.
_MAY_RESTATE_A_BASE: set[str] = set()
#: Names the copies had before #4735; none may come back.
_RETIRED_NAMES = ("RENDER_BASE_SETS", "_RENDER_BASELINES", "RENDER_BASELINES")


def _files(prefix: str = "", suffix: str = "") -> list[str]:
    """Repo-relative POSIX paths under *prefix* ending in *suffix*: tracked
    files and untracked ones git does not ignore (tests/_tree.repo_files), so
    a new file is judged before it is added."""
    files = [p.relative_to(REPO_ROOT).as_posix() for p in repo_files()]
    files = [f for f in files if f.startswith(prefix) and f.endswith(suffix)]
    assert files, f"no file under {prefix!r} ending in {suffix!r}: the scan would pass vacuously"
    return files


def _base_files() -> set[str]:
    return set(RENDER_BASE_VALUES.values())


def test_every_base_file_exists_and_every_base_like_file_is_listed() -> None:
    """RENDER_BASE_VALUES names files that exist; a `*_render_baseline.yaml`
    under tests/helm/ that it does not name is a second base nothing applies."""
    assert RENDER_BASE_VALUES, "RENDER_BASE_VALUES is empty"
    for chart, rel in RENDER_BASE_VALUES.items():
        assert (_REPO / "helm" / chart / "Chart.yaml").is_file(), f"{chart}: no such chart"
        assert (_REPO / rel).is_file(), f"{chart}: render base {rel} does not exist"
    on_disk = {f for f in _files("tests/helm/") if f.endswith("_render_baseline.yaml")}
    assert on_disk == _base_files(), (
        f"render-base files not in RENDER_BASE_VALUES: {sorted(on_disk - _base_files())}; "
        f"listed but missing: {sorted(_base_files() - on_disk)}")


def test_no_file_names_a_base_file_but_the_list() -> None:
    """A renderer that spells a base file's path has its own copy of which file
    a chart renders on: it goes stale the day the list changes."""
    names = {Path(rel).name for rel in _base_files()}
    offenders = []
    for f in _files():
        if f in _base_files() or f in _MAY_NAME_A_BASE_FILE:
            continue
        if not (f.endswith(_CODE_SUFFIXES) or Path(f).name in ("Makefile", "Dockerfile")):
            continue
        try:
            text = (_REPO / f).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        offenders += [f"{f}: {n}" for n in sorted(names) if n in text]
    assert not offenders, (
        "a render base is named outside check_iac_helm.RENDER_BASE_VALUES — use "
        "render_args / RENDER_BASE_VALUES (lints) or _render_baseline.baseline_args / "
        f"render_base_file (tests):\n  " + "\n  ".join(offenders))


def _base_tokens(rel: str) -> list[str]:
    """How a render base is spelled as `--set`s: `a.b=c` per scalar leaf
    (booleans as helm writes them), each list item as itself."""
    out: list[str] = []

    def walk(node, prefix: str) -> None:
        for key, value in node.items():
            path = f"{prefix}{key}"
            if isinstance(value, dict):
                walk(value, path + ".")
            elif isinstance(value, list):
                out.extend(str(item) for item in value)
            else:
                out.append(f"{path}={str(value).lower() if isinstance(value, bool) else value}")

    walk(yaml.safe_load((_REPO / rel).read_text(encoding="utf-8")), "")
    assert out, f"{rel}: no values read: the copy scan would pass vacuously"
    return out


def test_no_file_restates_a_render_base_value_by_value() -> None:
    """A copy need not name the file: `--set`s that spell every value of a
    base are a second base too (#4735 review: test_numeric_env_render held
    tenant-api's as `_DIRECT_ACK`). ⛔ This one matches a spelling — the
    `--set a.b=c` form (and, for list items, the item). A `--set-json` or
    YAML copy is not caught; a chart's ci/*.yaml must render on its own for
    chart-testing, so it legitimately restates a base."""
    tokens = {rel: _base_tokens(rel) for rel in _base_files()}
    offenders = []
    for f in _files():
        if f in _base_files() or f in _MAY_NAME_A_BASE_FILE or f in _MAY_RESTATE_A_BASE:
            continue
        if not (f.endswith(_CODE_SUFFIXES) or Path(f).name in ("Makefile", "Dockerfile")):
            continue
        try:
            text = (_REPO / f).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        offenders += [f"{f}: restates {rel}" for rel, toks in tokens.items()
                      if all(t in text for t in toks)]
    assert not offenders, (
        "a render base restated outside RENDER_BASE_VALUES — use baseline_args (tests) "
        "or render_args (lints), and override only what differs:\n  " + "\n  ".join(offenders))


def test_the_retired_copies_do_not_come_back() -> None:
    hits = []
    for f in _files(suffix=".py"):
        text = (_REPO / f).read_text(encoding="utf-8")
        if f == "tests/shared/test_render_base_single_source.py":
            continue
        tree = ast.parse(text, filename=f)
        used = {getattr(n, "id", None) or getattr(n, "attr", None) for n in ast.walk(tree)}
        hits += [f"{f}: {n}" for n in _RETIRED_NAMES if n in used]
    assert not hits, "a pre-#4735 render-base copy is back:\n  " + "\n  ".join(hits)


def _helm_template_lists(tree: ast.AST) -> list[int]:
    """Lines of list or tuple literals of three or more elements holding the
    string "template" — a `helm template` argv wherever the binary and its
    flags put it. A pair is not an argv (_lib_engine keys its proofs by
    `("helm", "template")`)."""
    return [n.lineno for n in ast.walk(tree) if isinstance(n, (ast.List, ast.Tuple))
            and len(n.elts) >= 3 and any(
                isinstance(e, ast.Constant) and e.value == "template" for e in n.elts)]


def test_every_lint_that_renders_a_chart_takes_the_base_from_the_list() -> None:
    """A module under scripts/ that builds a `helm template` argv uses
    render_args (or reads RENDER_BASE_VALUES): it cannot apply a base of its
    own, or none, to a chart that needs one."""
    renderers, missing = [], []
    for f in _files("scripts/", ".py"):
        tree = ast.parse((_REPO / f).read_text(encoding="utf-8"), filename=f)
        if not _helm_template_lists(tree):
            continue
        renderers.append(f)
        used = {getattr(n, "id", None) or getattr(n, "attr", None) for n in ast.walk(tree)}
        used |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                 for a in n.names}
        if not used & {"render_args", "RENDER_BASE_VALUES"}:
            missing.append(f)
    assert "scripts/tools/lint/check_iac_helm.py" in renderers, (
        f"the argv walker found no renderer it must find: {renderers}")
    assert not missing, (
        "these render a chart without the render base (use check_iac_helm.render_args):"
        f"\n  " + "\n  ".join(missing))
