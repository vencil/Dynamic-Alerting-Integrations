"""A pinned tool's version and checksum are written once: in toolchain/<tool>.env.

The pin files are read in place — CI through .github/actions/install-tool
(scripts/ops/install_tool.sh), the lint wrappers through
scripts/tools/_lib_toolchain.py, .claude/hooks/session-start.sh with its
``tool_pin``, scripts by sourcing them — so a bump is one file. This module
replaces the per-tool parity tests that bound hand-kept copies to each other:
with no copy there is nothing to bind, and what it asserts is that none comes
back.

* Each pin file is in the one format bash, make and Python all read the same
  way, and they do read it the same way.
* No tracked file outside toolchain/ carries a pin's sha256 or digest, and no
  non-test file assigns a pin key a literal (``KEY=v1.2.3``, ``KEY: "1.2.3"``).
* The one permitted second copy per tool is a file that cannot read a pin file
  (``_lib_toolchain.MIRRORS``), and it equals the pin.
* No action input and no dev container feature option is set to a pin's
  version (``version: v0.74.0`` beside a trivy-action, say): it reads the pin
  (a step output) or is a permitted mirror.
* What a missing line would hide is asserted directly: every trivy-action has
  ``version:`` from a step output (without it the action's own default runs),
  and the dev container installs exactly ``_DEV_CONTAINER_TOOLS``.
* Scope: the copy scan catches a pin's sha256/digest anywhere and a literal
  assigned to a pin's own key name; a bare version under another name (an image
  tag, a ``go install …@vX``, a URL without the sha) is not matched.
* Every ``vibe-dl-*`` download-cache key is derived from the pin file
  (``hashFiles('toolchain/…')``), not a version typed into the key; the keys
  not migrated yet are listed in ``_NOT_YET`` and the list only shrinks.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import _lib_toolchain  # noqa: E402  (scripts/tools on sys.path: conftest)
from _tree import repo_files  # noqa: E402  (tests/ on sys.path: conftest)

_REPO = Path(__file__).resolve().parents[2]
_TOOLS = _lib_toolchain.tools()
_PINS = {tool: _lib_toolchain.load(tool) for tool in _TOOLS}

_SHA = re.compile(r"[0-9a-f]{64}")
#: Download caches whose key is not derived from toolchain/ yet: the cache's
#: name (the `vibe-dl-<name>-` segment of its key, matched exactly) -> why.
#: Shrinks only: test_each_not_yet_entry_still_exists fails on an entry no key
#: has, and test_not_yet_only_shrinks pins the count — lower it as entries go.
_NOT_YET = {
    "vmutils": "tests/rulepacks/vm_engine_version: one release, several binaries and an image "
               "digest; already copy-free (tests/shared/test_vm_engine_pin.py) — #5052 follow-up",
    "vmsingle": "same pin file as vmutils",
}
_NOT_YET_COUNT = 2
#: `vibe-dl-<name>-` followed by an expression or a version: <name> is the cache.
_CACHE_NAME = re.compile(r"vibe-dl-([a-z][a-z0-9-]*?)-(?:\$\{\{|\d)")


def _prefix(tool: str) -> str:
    return tool.upper().replace("-", "_")


def _hashes() -> "dict[str, str]":
    """Every sha256 a pin holds (a file checksum or an image digest) -> its key."""
    out = {}
    for tool, pins in _PINS.items():
        for key, value in pins.items():
            for h in _SHA.findall(value):
                out[h] = f"toolchain/{tool}.env {key}"
    return out


_KEYS = sorted({key for pins in _PINS.values() for key in pins}, key=len, reverse=True)
# A pin key given a literal: a value that is not a reference ($VAR, ${{ }},
# _PIN["…"], a call) — what a hand-kept copy looks like in a script, a
# workflow `env:` or a Python constant.
_ASSIGN = re.compile(r"\b(%s)\b[ \t]*(?:[:?+]?=|:)[ \t]*[\"']?(?=[A-Za-z0-9])(?![A-Za-z_][A-Za-z_]*[\[(.])"
                     % "|".join(map(re.escape, _KEYS)))


def _is_test_or_prose(rel: str) -> bool:
    return (rel.startswith(("tests/", "changelog.d/")) or rel.endswith((".md", "_test.go"))
            or rel == "CHANGELOG.md")


def problems(text: str, rel: str) -> "list[str]":
    """What *text* (the file at *rel*) does that only a pin file may: empty when nothing."""
    found = []
    lowered = text.lower()
    found += [f"carries {where}'s sha256 {h[:12]}…" for h, where in _hashes().items() if h in lowered]
    if not _is_test_or_prose(rel):
        found += [f"assigns {m.group(0)!r} — read toolchain/ instead" for m in _ASSIGN.finditer(text)]
    return found


def _tracked_text() -> "list[tuple[str, str]]":
    out = []
    for path in repo_files():
        rel = path.relative_to(_REPO).as_posix()
        if rel.startswith("toolchain/") or rel == "tests/shared/test_toolchain_single_source.py":
            continue
        try:
            out.append((rel, path.read_text(encoding="utf-8")))
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
    return out


# ── the pin files ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("tool", _TOOLS)
def test_each_pin_file_is_in_the_shared_format(tool):
    pins = _PINS[tool]
    assert pins, f"toolchain/{tool}.env sets nothing"
    for key, value in pins.items():
        assert key.startswith(_prefix(tool)), f"toolchain/{tool}.env: {key} lacks the {_prefix(tool)} prefix"
        if key.endswith("_SHA256"):
            assert re.fullmatch(r"[0-9a-f]{64}", value), (key, value)
        if key.endswith("_DIGEST"):
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", value), (key, value)
        if key.endswith("_URL"):
            assert value.startswith("https://"), (key, value)
        if key.endswith("_VERSION"):
            # install_tool.sh accepts a binary whose --version output contains the
            # pin: a `2.12` pin would pass a 2.12.2 binary, so a pin is whole.
            assert re.fullmatch(r"v?\d+\.\d+\.\d+", value), (key, value)
    if f"{_prefix(tool)}_URL" in pins:
        # What install_tool.sh needs; a URL without a checksum is never fetched.
        assert {f"{_prefix(tool)}_VERSION", f"{_prefix(tool)}_SHA256"} <= set(pins), pins


@pytest.mark.parametrize("tool", _TOOLS)
def test_bash_reads_a_pin_file_as_python_does(tool):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("no bash")
    pins = _PINS[tool]
    script = '. "$1"; ' + "; ".join(f'printf "%s\\n" "${{{k}}}"' for k in pins)
    out = subprocess.run([bash, "-c", script, "-", str(_REPO / "toolchain" / f"{tool}.env")],
                         capture_output=True, text=True, encoding="utf-8", timeout=30, check=True).stdout
    assert out.splitlines() == list(pins.values())


@pytest.mark.parametrize("tool", _TOOLS)
def test_make_includes_a_pin_file_as_python_does(tool, tmp_path):
    make = shutil.which("make")
    if make is None:
        pytest.skip("no make")
    pins = _PINS[tool]
    mk = tmp_path / "Makefile"
    mk.write_text(f"include {_REPO / 'toolchain' / f'{tool}.env'}\nall:\n"
                  + "".join(f"\t@printf '%s\\n' '$({k})'\n" for k in pins), encoding="utf-8")
    out = subprocess.run([make, "-s", "-f", str(mk)], capture_output=True, text=True, encoding="utf-8",
                         timeout=30, check=True).stdout
    assert out.splitlines() == list(pins.values())


def test_the_reader_refuses_what_the_three_readers_would_disagree_on():
    for bad in ('A_VERSION="1.0"', "A_VERSION=1.0\nA_VERSION=1.1", "A_URL=https://x/${A_VERSION}",
                "A_VERSION = 1.0", "export A_VERSION=1.0"):
        with pytest.raises(_lib_toolchain.ToolchainError):
            _lib_toolchain.parse(bad)
    assert _lib_toolchain.parse("# c\nA_VERSION=1.0\nA_URL=https://x/${A_VERSION}/a") == {
        "A_VERSION": "1.0", "A_URL": "https://x/1.0/a"}


# ── no second copy ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "HADOLINT_SHA256=" + _PINS["hadolint"]["HADOLINT_SHA256"],
    "  digest: " + _PINS["pint"]["PINT_DIGEST"].upper(),
    "          KUSTOMIZE_VERSION=5.8.1",
    "env:\n  TRUFFLEHOG_VERSION: \"3.95.3\"",
    'PINT_VERSION = "0.86.0"',
    "export OPA_VERSION=v9.9.9",
    "YQ_VERSION := 4.53.6",
    "PINT_VERSION ?= 0.86.0",
    "ACTIONLINT_VERSION += 1.7.12",
], ids=["sha", "digest-upper", "shell", "yaml-env", "python", "export", "make-immediate",
        "make-conditional", "make-append"])
def test_each_way_of_writing_a_copy_is_named(text):
    assert problems(text, ".github/workflows/x.yml")


def test_the_spellings_the_consumers_use_pass():
    assert not problems('HADOLINT_VERSION = _PIN["HADOLINT_VERSION"]\n'
                        "TRUFFLEHOG_VERSION: ${{ steps.trufflehog.outputs.version }}\n"
                        'echo "$KUSTOMIZE_VERSION"\nHADOLINT_VERSION="$(tool_pin hadolint VERSION)"\n',
                        "scripts/x.py")


def test_no_file_outside_toolchain_carries_a_pin():
    bad = {rel: p for rel, text in _tracked_text() if (p := problems(text, rel))}
    assert not bad, "a pin value outside toolchain/ (move it, or read the pin file):\n" + "\n".join(
        f"  {rel}: {p}" for rel, p in sorted(bad.items()))


@pytest.mark.parametrize("tool", sorted(_lib_toolchain.MIRRORS))
def test_each_permitted_mirror_equals_its_pin(tool):
    for rel, pattern, key, prefix in _lib_toolchain.MIRRORS[tool]:
        found = re.findall(pattern, (_REPO / rel).read_text(encoding="utf-8"))
        assert len(found) == 1, f"{rel}: expected one {tool} mirror, found {found}"
        assert prefix + found[0] == prefix + _PINS[tool][key], (
            f"{rel} has {tool} {found[0]}, toolchain/{tool}.env {key}={_PINS[tool][key]}: "
            "run `make toolchain-fixup`")


def _versions() -> "dict[str, str]":
    """Each pin's version, without a leading `v` -> the tool."""
    return {pins[f"{_prefix(tool)}_VERSION"].removeprefix("v"): tool
            for tool, pins in _PINS.items() if f"{_prefix(tool)}_VERSION" in pins}


def version_inputs(doc: dict, rel: str) -> "list[str]":
    """The action inputs in *doc* (a workflow or composite action) set to a
    pin's version, with or without `v`."""
    versions = _versions()
    steps = list(doc["runs"].get("steps") or []) if "runs" in doc else [
        step for job in (doc.get("jobs") or {}).values() for step in job.get("steps") or []]
    return [f"{rel}: {step.get('uses')} with {key}: {value} (toolchain/{versions[str(value).removeprefix('v')]}.env)"
            for step in steps for key, value in (step.get("with") or {}).items()
            if str(value).removeprefix("v") in versions]


def test_an_action_input_that_restates_a_pin_is_named():
    doc = {"jobs": {"scan": {"steps": [{"uses": "aquasecurity/trivy-action@x",
                                        "with": {"version": "v" + _PINS["trivy"]["TRIVY_VERSION"]}}]}}}
    assert version_inputs(doc, "x.yml")
    doc["jobs"]["scan"]["steps"][0]["with"]["version"] = "v${{ steps.trivy-pin.outputs.version }}"
    assert not version_inputs(doc, "x.yml")


def test_no_action_input_restates_a_pin_version():
    """An action that takes `with: version:` gets it from the pin (a step
    output), never a literal: a literal is a copy the pin's bump leaves behind."""
    bad = []
    for path in _workflow_files():
        bad += version_inputs(yaml.safe_load(path.read_text(encoding="utf-8")) or {},
                              path.relative_to(_REPO).as_posix())
    assert not bad, "read the pin instead (a step output):\n  " + "\n  ".join(bad)


def test_no_dev_container_feature_option_restates_a_pin_version():
    """A feature option equal to a pin's version is a copy, unless it is the
    tool's permitted mirror (MIRRORS: golangciLintVersion)."""
    import json  # noqa: PLC0415
    rel = ".devcontainer/devcontainer.json"
    text = (_REPO / rel).read_text(encoding="utf-8")
    doc = json.loads(re.sub(r"(?m)^\s*//.*$", "", text))
    versions = _versions()
    mirrored = {tool for tool, entries in _lib_toolchain.MIRRORS.items()
                for mrel, *_ in entries if mrel == rel}
    bad = [f"{feature}: {opt}={val} (toolchain/{versions[str(val).removeprefix('v')]}.env)"
           for feature, opts in (doc.get("features") or {}).items()
           for opt, val in (opts or {}).items()
           if str(val).removeprefix("v") in versions
           and versions[str(val).removeprefix("v")] not in mirrored]
    assert not bad, "a feature option restates a pin; mirror it through MIRRORS or drop it:\n  " \
        + "\n  ".join(bad)


def _trivy_action_steps() -> "list[tuple[str, dict]]":
    return [(path.relative_to(_REPO).as_posix(), step) for path in _workflow_files()
            for step in _steps(path) if str(step.get("uses", "")).startswith("aquasecurity/trivy-action@")]


def test_every_trivy_action_runs_the_pinned_trivy():
    """Without `version:` trivy-action runs its own default trivy, which moves
    with every action bump — no literal to catch, so the input's absence is."""
    steps = _trivy_action_steps()
    assert steps, "no trivy-action step found — the scan broke, not the repo"
    bad = [f"{rel}: {step.get('name')}: version={(step.get('with') or {}).get('version')!r}"
           for rel, step in steps
           if not re.fullmatch(r"v\$\{\{\s*steps\.[a-z0-9_-]+\.outputs\.version\s*\}\}",
                               str((step.get("with") or {}).get("version", "")))]
    assert not bad, ("give trivy-action `version: v${{ steps.<id>.outputs.version }}` read "
                     "from toolchain/trivy.env:\n  " + "\n  ".join(bad))


#: What the dev container installs from toolchain/ (postCreateCommand's
#: install-tools.sh): each replaced a local copy that drifted from CI or was
#: missing, and its absence is silent — the tests that need it skip.
_DEV_CONTAINER_TOOLS = {
    "kind": "the local E2E cluster",
    "promtool": "rule-pack tests; a 2.x local promtool against CI's 3.x (#1134)",
    "vector": "VRL tests skipped locally without it (#1293)",
    "trivy": "`make pre-tag` scanned with whatever the host had (#1337)",
    "actionlint": "the workflow lint hook",
}


def test_the_dev_container_installs_its_pinned_tools():
    import json  # noqa: PLC0415
    text = (_REPO / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
    cmd = json.loads(re.sub(r"(?m)^\s*//.*$", "", text))["postCreateCommand"]
    m = re.search(r"\binstall-tools\.sh((?:[ \t]+[a-z][a-z0-9-]*)+)", cmd)
    assert m, f"postCreateCommand no longer runs .devcontainer/install-tools.sh: {cmd!r}"
    installed = set(m.group(1).split())
    assert installed == set(_DEV_CONTAINER_TOOLS), (
        f"install-tools.sh installs {sorted(installed)}, _DEV_CONTAINER_TOOLS says "
        f"{sorted(_DEV_CONTAINER_TOOLS)}: a dropped tool is silent (its tests skip); "
        "change both together")
    assert installed <= set(_TOOLS), f"no toolchain/<tool>.env for {sorted(installed - set(_TOOLS))}"


# ── download caches and installs ────────────────────────────────────────────

def _workflow_files() -> "list[Path]":
    return sorted([*(_REPO / ".github" / "workflows").glob("*.y*ml"),
                   *(_REPO / ".github" / "actions").glob("*/action.y*ml")])


def _steps(path: Path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if "runs" in doc:
        yield from doc["runs"].get("steps") or []
        return
    for job in (doc.get("jobs") or {}).values():
        yield from job.get("steps") or []


def _vibe_dl_keys() -> "list[tuple[str, str]]":
    out = []
    for path in _workflow_files():
        for step in _steps(path):
            key = str((step.get("with") or {}).get("key", ""))
            if "vibe-dl-" in key:
                out.append((path.relative_to(_REPO).as_posix(), key))
    return out


def test_every_download_cache_key_is_derived_from_its_pin_file():
    keys = _vibe_dl_keys()
    assert keys, "no vibe-dl cache key found — the scan broke, not the repo"
    bad = []
    for rel, key in keys:
        if _cache_name(key) in _NOT_YET:
            continue
        sources = re.findall(r"hashFiles\((.*?)\)\s*\}\}", key)
        if not sources or not all("'toolchain/" in s for s in sources):
            bad.append(f"{rel}: {key}")
    assert not bad, "key the cache on hashFiles('toolchain/<tool>.env'), not a typed version:\n  " \
        + "\n  ".join(bad)


def _cache_name(key: str) -> "str | None":
    m = _CACHE_NAME.search(key)
    return m.group(1) if m else None


@pytest.mark.parametrize("name", sorted(_NOT_YET))
def test_each_not_yet_entry_still_exists(name):
    assert any(_cache_name(key) == name for _rel, key in _vibe_dl_keys()), (
        f"{name!r} is migrated or gone: delete it from _NOT_YET and lower _NOT_YET_COUNT")


def test_not_yet_only_shrinks():
    assert len(_NOT_YET) == _NOT_YET_COUNT, (
        "_NOT_YET changed size: an entry that migrated lowers _NOT_YET_COUNT with it; "
        "a new download cache is keyed on hashFiles('toolchain/<tool>.env') instead of "
        "joining the list")


def test_every_install_tool_use_names_a_pin_file():
    uses = [(path.relative_to(_REPO).as_posix(), (step.get("with") or {}).get("tool"))
            for path in _workflow_files() for step in _steps(path)
            if step.get("uses") == "./.github/actions/install-tool"]
    assert uses, "no install-tool use found — the scan broke, not the repo"
    missing = [f"{rel}: {tool}" for rel, tool in uses if tool not in _TOOLS]
    assert not missing, f"install-tool names a tool with no toolchain/<tool>.env: {missing}"
