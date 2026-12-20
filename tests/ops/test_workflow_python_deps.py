"""setup-python gives a bare interpreter: a job that runs repo Python needing a
third-party package must `pip install` it first (#5052 B2).

`bench-record`'s paired-trend job and `bench-e2e-record` ran
`scripts/tools/...` (which import PyYAML through `_lib_io`) right after
setup-python and failed with ModuleNotFoundError night after night, hidden by
`continue-on-error` and a schedule nobody read.

Predicate, per job of every workflow, from the first `actions/setup-python`
step on, until a later step's `run:` has `pip install` (any install ends the
check for the job: which packages it installs is not compared):
  * `python[3] <path>.py` on a file in this checkout: red when the module-level
    import closure of that file (repo-local modules followed, stdlib dropped,
    `try: ... except ImportError` (or bare `except:`) guarded imports
    dropped, local packages followed through `__init__.py`) reaches a
    third-party module. Imports inside functions are not followed: a script
    that is stdlib-only at import time may still reach one lazily.
  * `python[3] -m pytest` and `make <target>`: red (what they run is not read
    here; install first).
`python -c` one-liners are not read.

Also: every pip cache (`actions/cache` key or setup-python `cache: pip`) hashes a path under
`requirements/`, where the lock lives (`**/requirements*.txt` alone misses
`requirements/ci-constraints.txt`).
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from _pysource import parse_py
from _workflow_steps import REPO_ROOT, WORKFLOW_DIR, load_workflow

_PYTHON = re.compile(r"python3?")
_OPT_WITH_ARG = {"-X", "-W"}  # `-X utf8`, `-W error`


def _scripts(run: str) -> list[str]:
    """Script paths run as `python[3] [options] <path>.py` in *run*: a word
    scan, not one regex (a repeated option group next to a path pattern
    backtracks, CodeQL py/redos). Options before the script are skipped,
    with their argument for -X / -W (`python3 -X utf8 scripts/...` is this
    repo's usual shape); -m / -c end the scan (not a file)."""
    words, out = [w for w in re.split(r"[\s;&|()]+", run) if w], []
    for i, w in enumerate(words):
        if not _PYTHON.fullmatch(w.rsplit("/", 1)[-1]):
            continue
        j = i + 1
        while j < len(words) and words[j].startswith("-"):
            if words[j] in ("-m", "-c"):
                break
            j += 2 if words[j] in _OPT_WITH_ARG else 1
        else:
            if j < len(words) and words[j].endswith(".py"):
                out.append(words[j].removeprefix("./"))
    return out


_OPAQUE = re.compile(r"\bpython3?\s+-m\s+pytest\b|(?:^|[\s;&|(])make\s+(?!-)[\w-]+")
_INSTALL = re.compile(r"\b(?:pip3?|python3?\s+-m\s+pip|uv\s+pip)\s+install\b")
_SEARCH = [REPO_ROOT / "scripts/tools",
           *sorted(p for p in (REPO_ROOT / "scripts/tools").iterdir() if p.is_dir()),
           REPO_ROOT / "scripts/ops", REPO_ROOT / "scripts"]


def _guarded(node: ast.Try) -> bool:
    names = set()
    for h in node.handlers:
        if h.type is None:  # bare `except:` catches ImportError too
            return True
        for t in (h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]):
            if isinstance(t, ast.Name):
                names.add(t.id)
    return bool(names & {"ImportError", "ModuleNotFoundError"})


def _module_imports(nodes: list[ast.stmt]):
    """Imports executed at module level: every statement block is walked
    (if/try/with/for/while/match), function and class bodies are not."""
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Import):
            yield from (a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                yield node.module.split(".")[0]
        elif isinstance(node, ast.Try) and _guarded(node):
            continue
        else:
            yield from _module_imports(
                [c for c in ast.iter_child_nodes(node) if isinstance(c, ast.stmt)]
                + [s for c in ast.iter_child_nodes(node)
                   if isinstance(c, (ast.ExceptHandler, ast.match_case))
                   for s in c.body])


def third_party(path: Path, _seen: set[Path] | None = None) -> set[str]:
    """Third-party modules *path* imports at module level, through repo-local
    modules it imports."""
    seen = _seen if _seen is not None else set()
    if path in seen:
        return set()
    seen.add(path)
    found: set[str] = set()
    for name in _module_imports(parse_py(path).body):
        if name in sys.stdlib_module_names or name == "__future__":
            continue
        local = next((f for d in [path.parent, *_SEARCH]
                      for f in (d / f"{name}.py", d / name / "__init__.py")
                      if f.is_file()), None)
        if local is None:
            found.add(name)
        else:
            found |= third_party(local, seen)
    return found


def missing_install(steps: list[dict], root: Path = REPO_ROOT) -> list[str]:
    """Steps that run Python needing packages after setup-python, before any
    `pip install`."""
    out, armed = [], False
    for index, step in enumerate(steps):
        if str(step.get("uses", "")).startswith("actions/setup-python"):
            armed = True
            continue
        if not armed:
            continue
        run = str(step.get("run", ""))
        if _INSTALL.search(run):
            return out
        label = step.get("name") or f"#{index}"
        for rel in _scripts(run):
            path = root / rel
            if path.is_file() and (mods := third_party(path)):
                out.append(f"{label}: {rel} imports {sorted(mods)}")
        if m := _OPAQUE.search(run):
            out.append(f"{label}: `{m.group(0).strip()}`")
    return out


def _jobs():
    for path in sorted(WORKFLOW_DIR.glob("*.y*ml")):
        for job_id, job in (load_workflow(path).get("jobs") or {}).items():
            yield f"{path.name}::{job_id}", (job or {}).get("steps") or []


def test_jobs_install_what_their_python_imports() -> None:
    scanned = [steps for _, steps in _jobs()
               if any(str(s.get("uses", "")).startswith("actions/setup-python")
                      for s in steps)]
    assert scanned, "no job uses setup-python — the walker lost its sites"
    bad = [f"{where}: {hit}" for where, steps in _jobs()
           for hit in missing_install(steps)]
    assert not bad, (
        "run after setup-python with no `pip install ... -c "
        "requirements/ci-constraints.txt` before it:\n  " + "\n  ".join(bad))


def test_the_predicate_catches_the_shapes_it_names(tmp_path: Path) -> None:
    (tmp_path / "s").mkdir()
    (tmp_path / "s/needs.py").write_text("import yaml\n", encoding="utf-8")
    (tmp_path / "s/lazy.py").write_text(
        "import os\ntry:\n    import yaml\nexcept ImportError:\n    yaml = None\n"
        "def f():\n    import jsonschema\n", encoding="utf-8")
    setup = {"uses": "actions/setup-python@x"}
    install = {"run": "pip install pyyaml -c requirements/ci-constraints.txt"}
    for bad in ({"run": "python3 s/needs.py --x"}, {"run": "make bench-e2e"},
                {"run": "python3 -X utf8 s/needs.py"},
                {"run": "python -m pytest tests -q"}):
        assert missing_install([setup, bad], tmp_path), bad
        assert not missing_install([setup, install, bad], tmp_path), bad
        assert not missing_install([bad, setup], tmp_path), bad
        # an install before setup-python went to another interpreter
        assert missing_install([install, setup, bad], tmp_path), bad
    assert not missing_install([setup, {"run": "python3 s/lazy.py"}], tmp_path)
    (tmp_path / "s/bare.py").write_text(
        "try:\n    import yaml\nexcept:\n    yaml = None\n", encoding="utf-8")
    assert not missing_install([setup, {"run": "python3 s/bare.py"}], tmp_path)
    (tmp_path / "s/nested.py").write_text(
        "import os\nwith open(os.devnull):\n    import yaml\n", encoding="utf-8")
    assert missing_install([setup, {"run": "python3 s/nested.py"}], tmp_path)
    (tmp_path / "s/pkg").mkdir()
    (tmp_path / "s/pkg/__init__.py").write_text("import yaml\n", encoding="utf-8")
    (tmp_path / "s/viapkg.py").write_text("import pkg\n", encoding="utf-8")
    assert missing_install([setup, {"run": "python3 s/viapkg.py"}], tmp_path)
    # A real repo module: _lib_io imports PyYAML at module level.
    assert "yaml" in third_party(REPO_ROOT / "scripts/tools/dx/paired_trend_watch.py")


def _pip_cache_keys():
    """(where, hashed text) of every pip cache: an `actions/cache` step on a
    pip path (its `key`), or setup-python's `cache: pip` (its
    `cache-dependency-path`, whose default `**/requirements.txt` misses the
    lock), the latter as a `hashFiles(...)` so one predicate reads both."""
    for where, steps in _jobs():
        for step in steps:
            uses, w = str(step.get("uses", "")), step.get("with") or {}
            if uses.startswith("actions/cache") and "pip" in str(w.get("path", "")):
                yield where, str(w.get("key", ""))
            elif uses.startswith("actions/setup-python") and w.get("cache") == "pip":
                dep = str(w.get("cache-dependency-path", "**/requirements.txt"))
                yield where, f"hashFiles('{dep}')"


def test_pip_cache_keys_hash_the_lock() -> None:
    keys = list(_pip_cache_keys())
    assert keys, "no pip actions/cache step parsed — the walker lost its sites"
    bad = [f"{where}: {key}" for where, key in keys
           if not re.search(r"""hashFiles\([^)]*['"]requirements/""", key)]
    assert not bad, ("pip cache keys that do not hash requirements/ (the "
                     "lock):\n  " + "\n  ".join(bad))
