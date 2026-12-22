#!/usr/bin/env python3
"""check_devcontainer_dep_parity.py — one list per Python package set, and the dev container has CI's.

Lint class & scope (lint-policy.md §3)
--------------------------------------
Repo-invariant, whole-surface (not diff-scoped). Pure static parse: builds no
container and runs no pip.

Why this exists (#1254)
-----------------------
AGENTS.md makes the dev container the MAIN PATH for running tests
(`make dc-test`). But its `postCreateCommand` declared a SMALLER package set
than the CI job that runs the same suite, and the missing packages do not
fail — the affected tests `pytest.importorskip`/skip themselves. Measured on
the same commit, same three modules:

    dev container : 133 passed, 42 skipped
    Windows host  : 161 passed, 14 skipped

i.e. 28 tests silently did not run in the main-path environment, with no
signal. `croniter` and `promql-parser` were never declared; `hypothesis` was
never declared either (an ad-hoc install happened to be present, at a version
that had already drifted from the pin). Worse, `pytest-benchmark` WAS declared
and yet absent — proof that the declaration and the live container can diverge
with nothing noticing.

This is the same "silent skip = toothless" failure mode the repo already
fails CLOSED on elsewhere (`VIBE_REQUIRE_VECTOR=1`, `WAVEFORM_PROMTOOL_REQUIRE=1`,
the vmalert-tool provisioning step). This gate applies that discipline to the
dev container's declared Python dependencies.

What it checks
--------------
1. One list per set (#5085). The package names of a set are written in
   requirements/sets/<set>.txt and nowhere else: every file in SET_USERS
   installs its set with `-r` (ci.yml: in the job that runs the suite), every
   set file is in SET_USERS, and COPY_THRESHOLD or more of a set's names never
   appear together in: a workflow or action step that runs `pip install`, an
   `env:` value, the dev container's postCreateCommand, or one line of
   session-start.sh whose words reach a `pip install`.
2. CI ⊆ dev container, `-r` files read:

    {packages pip-installed by the ci.yml job that runs the full pytest suite}
        ⊆ {packages pip-installed by devcontainer.json postCreateCommand}

   so a package added beside the set in ci.yml is still caught. Extra packages
   in the dev container (mkdocs-*, pytest-benchmark, …) are fine.

HONEST BOUNDARY — what this gate does NOT do
--------------------------------------------
A set copied into a Dockerfile, a make file or another script, or split over
several steps, is not seen.

It verifies the DECLARATION only. It cannot tell you whether an ALREADY-BUILT
container actually has those packages: an existing container predates any edit
to `postCreateCommand`, and nothing re-runs provisioning on an existing
container. After this gate goes green you may still need to rebuild the
container (or `pip install` by hand) for the packages to exist. Verify a live
container with:

    docker exec <dev container> bash -lc 'python -m pip show <pkg>'

Exit codes (dev-rules #13)
--------------------------
  0  both hold
  1  drift: CI installs something the dev container never declares, a user of
     a set does not install it with `-r`, or a set is spelled out inline
  2  caller/config error (file missing, unparseable, or the ci.yml job that
     runs the suite could not be located) — fail-closed, NOT a pass
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path


_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DEVCONTAINER = REPO_ROOT / ".devcontainer" / "devcontainer.json"
DEFAULT_CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"

SETS_DIR = "requirements/sets"
CI_WORKFLOW = ".github/workflows/ci.yml"
SESSION_START = ".claude/hooks/session-start.sh"
# set -> the files that must install it with `-r`.
SET_USERS = {
    "test": (CI_WORKFLOW, ".github/workflows/nightly-slow-tests.yaml",
             ".github/workflows/nightly-mutation-pilot.yaml",
             ".devcontainer/devcontainer.json", SESSION_START),
    "docs": (".github/workflows/mkdocs-deploy.yaml", ".github/workflows/docs-ci.yaml",
             ".github/actions/docs-inventory-python/action.yml",
             ".devcontainer/devcontainer.json", SESSION_START),
}
# A text naming this many of a set's packages is a copy of the set; the
# small ad-hoc installs (`pre-commit pyyaml pytest`) stay below it.
COPY_THRESHOLD = 4
_PIP_INSTALL_RE = re.compile(r"(?:\S*python3?\s+-m\s+)?\bpip3?\s+(?:-\S+\s+)*install\b")

# The ci.yml job we demand parity with: the one that runs the FULL pytest
# suite. Identified by a step whose `run` invokes pytest over `tests/` with
# coverage — matching on the job NAME would break the moment someone renames
# it, and matching the aggregation gate ("Python Tests") would be wrong
# because that job runs no tests at all.
_FULL_SUITE_RUN_RE = re.compile(r"\bpytest\s+tests/.*--cov\b", re.DOTALL)

# pip flags that take a value we must not mistake for a package name.
_FLAGS_WITH_VALUE = {"-c", "--constraint", "-r", "--requirement", "--index-url",
                     "-i", "--extra-index-url", "--find-links", "-f",
                     "--target", "-t", "--python-version", "--platform"}


class ParityError(Exception):
    """Configuration/parse failure — always fail-closed (exit 2)."""


def normalize(pkg: str) -> str:
    """Normalize a pip requirement to a comparable distribution name.

    pip treats names case-insensitively and `-`/`_`/`.` as equivalent
    (PEP 503), so `PyYAML`, `pyyaml` and `py_yaml` are one package. Version
    specifiers and extras are stripped: we compare WHICH packages are
    declared, not which versions (versions are pinned centrally by
    `requirements/ci-constraints.txt`).
    """
    name = re.split(r"[<>=!~\[;]", pkg, maxsplit=1)[0].strip()
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_names(path: Path) -> set[str]:
    """The packages a requirements file names; its option lines are skipped."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise ParityError(f"cannot read {path}: {exc}") from exc
    names = {normalize(ln) for ln in (raw.split("#", 1)[0].strip() for raw in lines)
             if ln and not ln.startswith("-")}
    if not names:
        raise ParityError(f"{path} names no package")
    return names


def _shell_lines(text: str) -> list[str]:
    """Shell text as logical lines: continuations joined, comments dropped."""
    joined = re.sub(r"\\\n\s*", " ", text)
    return [ln for ln in (re.sub(r"(^|\s)#.*", "", raw) for raw in joined.splitlines())
            if ln.strip()]


def _load_yaml(path: Path, name: str):
    """The parsed workflow or action; ParityError when it cannot be read."""
    # PyYAML only here: dx_run.py imports this module on the host for
    # load_devcontainer(), where pyyaml may be missing (#5021 PR-4).
    import yaml  # noqa: PLC0415
    from _lib_yaml_strict import strict_safe_load  # noqa: PLC0415  (#4111: duplicate keys refused)

    try:
        return strict_safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ParityError(f"cannot read {name}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ParityError(f"cannot parse {name}: {exc}") from exc


def _yaml_shell(data) -> tuple[list[list[str]], list[str]]:
    """(the shell lines of each `run:`, every `env:` value) of a workflow or action."""
    runs: list[list[str]] = []
    envs: list[str] = []

    def walk(node) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            if isinstance(node.get("run"), str):
                runs.append(_shell_lines(node["run"]))
            if isinstance(node.get("env"), dict):
                envs.extend(str(v) for v in node["env"].values())
            for value in node.values():
                walk(value)

    walk(data)
    return runs, envs


def _installs_set(lines: list[str], source: str) -> bool:
    """Whether a command (not an `echo` of one) pip-installs `-r <source>`."""
    for line in lines:
        for command in re.split(r"&&|\|\||[;|]", line):
            args = command.split()
            if (_PIP_INSTALL_RE.match(command.strip())
                    and any(a in ("-r", "--requirement") and b == source
                            for a, b in zip(args, args[1:]))):
                return True
    return False


def _install_lines(lines: list[str]) -> list[str]:
    """The `pip install` lines, and the assignments and `for … in` lines whose
    variable reaches one: not session-start's import check, which loops over
    module names on purpose."""
    wanted = {i for i, ln in enumerate(lines) if _PIP_INSTALL_RE.search(ln)}
    while True:
        used = {v for i in wanted for v in re.findall(r"\$\{?(\w+)", lines[i])}
        more = {i for i, ln in enumerate(lines)
                if (m := re.match(r"\s*(?:(\w+)\+?=|for\s+(\w+)\s+in\b)", ln))
                and (m[1] or m[2]) in used} - wanted
        if not more:
            return [lines[i] for i in sorted(wanted)]
        wanted |= more


def set_problems(root: Path) -> list[str]:
    """Where a package set is not installed from its one list, or is copied."""
    out = [f"{SETS_DIR}/{p.name}: not in SET_USERS ({Path(__file__).name})"
           for p in sorted((root / SETS_DIR).glob("*.txt")) if p.stem not in SET_USERS]
    sets = {name: requirement_names(root / SETS_DIR / f"{name}.txt") for name in SET_USERS}
    users = {rel for rels in SET_USERS.values() for rel in rels}
    scanned = users | {p.relative_to(root).as_posix() for pattern in
                       (".github/workflows/*.y*ml", ".github/actions/*/action.y*ml")
                       for p in root.glob(pattern)}
    for rel in sorted(scanned):
        # `units`: the texts one of which would hold a whole copy of a set.
        if rel == SESSION_START:
            try:
                lines = _shell_lines((root / rel).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError) as exc:
                raise ParityError(f"cannot read {rel}: {exc}") from exc
            units = _install_lines(lines)
        elif rel.endswith(".json"):
            lines = units = _shell_lines(_post_create(load_devcontainer(root / rel), rel))
        else:
            runs, envs = _yaml_shell(_load_yaml(root / rel, rel))
            lines = [ln for run in runs for ln in run]
            units = envs + ["\n".join(run) for run in runs
                            if any(_PIP_INSTALL_RE.search(ln) for ln in run)]
        for name, packages in sets.items():
            if rel not in SET_USERS[name]:
                continue
            source = f"{SETS_DIR}/{name}.txt"
            if rel == CI_WORKFLOW and name == "test":
                # The job that runs the suite, not just any job of the file.
                installed = packages <= ci_packages(root / rel)
            elif rel == SESSION_START:
                # The hook builds its `-r` arguments from this one variable; that
                # they reach pip is tests/dx/test_session_start.py's to hold.
                m = re.search(r'^PY_SETS="([^"]*)"', "\n".join(lines), re.M)
                installed = bool(m) and source in m[1].split()
            else:
                installed = _installs_set(lines, source)
            if not installed:
                out.append(f"{rel}: does not install -r {source}")
        for unit in units:
            words = {normalize(w) for w in re.findall(r"[A-Za-z0-9][\w.-]*", unit)}
            # The sets overlap: of those copied, name the one it covers most of.
            hit = [n for n in sets if len(words & sets[n]) >= COPY_THRESHOLD]
            if hit:
                name = max(hit, key=lambda n: len(words & sets[n]) / len(sets[n]))
                copied = sorted(words & sets[name])
                out.append(f"{rel}: spells out {', '.join(copied)}; use -r {SETS_DIR}/{name}.txt")
    return out


def packages_from_pip_command(command: str) -> set[str]:
    """Extract package names from every `pip install` in a shell command.

    Handles `&&`-chained commands, `pip`/`pip3`/`python -m pip`, reads the
    names of a `-r` file (relative to the repo root, where every caller runs),
    and skips other flags (plus the values of flags that take one, so `-c constraints.txt`
    never yields a bogus "constraints.txt" package).
    """
    try:
        tokens = shlex.split(command)
    except ValueError as exc:  # unbalanced quotes
        raise ParityError(f"cannot tokenize command: {exc}") from exc

    packages: set[str] = set()
    i = 0
    while i < len(tokens):
        # Find `pip install` / `pip3 install` / `python -m pip install`
        is_pip = tokens[i] in ("pip", "pip3") or (
            tokens[i] in ("python", "python3")
            and tokens[i + 1:i + 3] == ["-m", "pip"]
        )
        if not (is_pip and "install" in tokens[i:i + 4]):
            i += 1
            continue
        i = tokens.index("install", i) + 1
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("&&", "||", ";", "|"):
                break
            if tok in ("-r", "--requirement") and i + 1 < len(tokens):
                packages |= requirement_names(REPO_ROOT / tokens[i + 1])
                i += 2
                continue
            if tok in _FLAGS_WITH_VALUE:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            packages.add(normalize(tok))
            i += 1
    return packages


def _strip_jsonc_comments(text: str) -> str:
    """Drop `//` and `/* */` comments so devcontainer.json (JSONC) parses as JSON.

    Scans string state, so a `//` inside a value (`https://...`) stays and a
    comment after a value on the same line goes (#5021 PR-4 review). Line
    breaks inside a block comment are kept, so json's error positions still
    point at the right line."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
        elif c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                # Dropping the rest would let a truncated file parse as the
                # object before it; JSON itself would reject it.
                raise ParityError(f"unterminated /* comment at offset {i}")
            end = j + 2
            out.append("\n" * text.count("\n", i, end))
            i = end
        else:
            out.append(c)
            i += 1
    return "".join(out)


def load_devcontainer(path: Path) -> dict:
    """devcontainer.json (JSONC) as a dict. ParityError when it cannot be read.

    The one reader: dx_run.py takes the container name and workspace folder
    from it (#5021 PR-4), this lint the declared packages."""
    if not path.is_file():
        raise ParityError(f"devcontainer.json not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ParityError(f"cannot read {path.name}: {exc}") from exc
    try:
        data = json.loads(_strip_jsonc_comments(text))
    except json.JSONDecodeError as exc:
        raise ParityError(f"cannot parse {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ParityError(f"{path.name} is not a JSON object")
    return data


def _post_create(data: dict, name: str) -> str:
    """devcontainer.json's postCreateCommand as one shell command."""
    command = data.get("postCreateCommand")
    if command is None:
        raise ParityError(f"{name} has no postCreateCommand")
    if isinstance(command, list):
        command = " ".join(command)
    if not isinstance(command, str):
        raise ParityError(
            f"{name} postCreateCommand is {type(command).__name__}, "
            "expected string or list"
        )
    return command


def devcontainer_packages(path: Path) -> set[str]:
    """Packages declared by devcontainer.json's postCreateCommand."""
    return packages_from_pip_command(_post_create(load_devcontainer(path), path.name))


def ci_packages(path: Path) -> set[str]:
    """Packages installed by the ci.yml job that runs the full pytest suite."""
    if not path.is_file():
        raise ParityError(f"ci.yml not found: {path}")
    data = _load_yaml(path, path.name)

    jobs = (data or {}).get("jobs")
    if not isinstance(jobs, dict):
        raise ParityError(f"{path.name} has no `jobs:` mapping")

    for job_id, job in jobs.items():
        steps = (job or {}).get("steps") or []
        runs = [s.get("run", "") for s in steps if isinstance(s, dict)]
        if not any(_FULL_SUITE_RUN_RE.search(r or "") for r in runs):
            continue
        packages: set[str] = set()
        for run in runs:
            packages |= packages_from_pip_command(run or "")
        if not packages:
            raise ParityError(
                f"job {job_id!r} runs the full suite but installs no pip "
                "packages — the parse is wrong, refusing to pass vacuously"
            )
        return packages

    raise ParityError(
        f"no job in {path.name} runs the full pytest suite "
        f"(looked for a `run:` matching {_FULL_SUITE_RUN_RE.pattern!r}). "
        "If the command changed, update this gate — do not delete it."
    )


def main(argv: list[str] | None = None) -> "int | Report":
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=i18n_text(
            "斷言 dev container 宣告安裝的 Python 套件集，涵蓋 CI 跑全套測試"
            "那個 job 所安裝的套件——缺的套件會讓測試靜默跳過而非失敗。",
            "Assert the dev container declares every Python package the CI "
            "job that runs the full test suite installs — a missing package "
            "makes tests skip silently instead of failing.",
        ),
    )
    parser.add_argument(
        "--devcontainer", default=str(DEFAULT_DEVCONTAINER),
        help=i18n_text("devcontainer.json 路徑", "Path to devcontainer.json"),
    )
    parser.add_argument(
        "--ci", dest="ci_workflow", default=str(DEFAULT_CI),
        help=i18n_text("CI workflow YAML 路徑", "Path to the CI workflow YAML"),
    )
    parser.add_argument(
        "--json", action="store_true",
        help=i18n_text("以 JSON 輸出結果", "Emit the result as JSON"),
    )
    args = parser.parse_args(argv)

    try:
        declared = devcontainer_packages(Path(args.devcontainer))
        required = ci_packages(Path(args.ci_workflow))
        copies = set_problems(REPO_ROOT)
    except ParityError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    missing = sorted(required - declared)

    if args.json:
        return Report(
            {
                "status": "drift" if missing or copies else "ok",
                "missing": missing,
                "set_problems": copies,
                "declared": sorted(declared),
                "required": sorted(required),
            },
            EXIT_VIOLATION if missing or copies else EXIT_OK,
        )  # #3216: run() encodes it

    for problem in copies:
        print(f"package set: {problem}", file=sys.stderr)
    if missing:
        print(
            f"devcontainer dep parity FAILED: {len(missing)} package(s) "
            f"installed by CI but never declared in devcontainer.json:",
            file=sys.stderr,
        )
        for pkg in missing:
            print(f"  - {pkg}", file=sys.stderr)
        print(
            "\nWhy this matters: the dev container is the main path for "
            "`make dc-test`, and a missing package does NOT fail the suite — "
            "the affected tests skip themselves, so the container reports a "
            "GREENER result than CI.\n"
            "Fix: add them to requirements/sets/test.txt, which both install.\n"
            "Note: this gate checks the DECLARATION only — an already-built "
            "container still needs a rebuild for the change to take effect.",
            file=sys.stderr,
        )
    if missing or copies:
        return EXIT_VIOLATION

    print(
        f"devcontainer dep parity OK: all {len(required)} CI package(s) "
        f"are declared ({len(declared)} declared in total)."
    )
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
