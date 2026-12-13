"""Every engine call outside ``_lib_engine`` is counted, and the count only falls (#3611).

``_lib_engine`` decides whether an external engine actually gave a verdict
(``Ran`` / ``NoVerdict``). It helps only where it is used, and "who still
calls an engine directly" must not be a hand-kept list: hand lists are how
#3611's surveys kept missing sites (promtool in ``_recipe_preview``, helm
``package``, ``drift_detect``'s kubectl). So the sites are computed from the
AST of the gated trees, with ``_lib_engine.ENGINES`` as the vocabulary. A
direct call site, in any module but ``_lib_engine``, is:

* a call of ``which("<engine>")`` — ``shutil.which``, ``sh.which`` after
  ``import shutil as sh``, or a bare ``which`` after ``from shutil import which``;
* a list / tuple literal whose first element is ``"<engine>"`` or a path
  ending in ``/<engine>`` (an argv: ``["promtool", "test", "rules", ...]``);
* a string ``"<engine> ..."`` passed to ``subprocess.*`` (``shell=True``),
  an f-string included when its first word is literal (``f"helm {args}"``).

A module-level ``NAME = "<literal>"`` is resolved where a name stands in for
the literal (``[HELM, "template"]``).

The sites are counted per (module, engine). :data:`BASELINE` is the count
when the gate landed, frozen by digest; :data:`MIGRATED` records how many of
a key's sites moved to ``_lib_engine``. The live count must equal
``BASELINE − MIGRATED`` exactly: a new site, or one more in a listed module,
is red (route it through ``_lib_engine``); a migration not recorded in
MIGRATED is red too. A module split or renamed since keeps its sites:
:data:`MOVED` re-keys them, and the count at the new key is held to the old
key's expectation. Some baseline sites are not calls (a directory list
headed ``"helm"``); :data:`NOT_CALLS` names them and why.

Completeness of the vocabulary: every ``which("<literal>")`` and every
literal argv head passed to ``subprocess.*`` must name an engine or an entry
of :data:`NOT_ENGINES`, so a new engine cannot be adopted unseen.

One way to start a process: the shell-string and classification checks
know a launch only as a call ``subprocess.<run|Popen|check_output|
check_call|call>(...)``, so every other reference to a function that starts
one is red in the gated trees (#4638), in the spellings Python code uses
plainly: another
``subprocess`` function (``getoutput``), ``os`` / ``posix`` ``system``,
``popen``, ``exec*``, ``spawn*``, ``posix_spawn*``, ``asyncio.
create_subprocess_*`` and ``asyncio.subprocess``, ``pty.spawn``, a loop's ``subprocess_exec`` /
``subprocess_shell`` — called, imported by name, or taken as a value
(``f = os.system``, ``runner=subprocess.run``, ``getattr(os, "system")``);
and any of those modules under another name (``import os as o``, ``sp =
subprocess``, passed as an argument) or star-imported. Importing anything
else by name (``from subprocess import PIPE``), a type annotation and
``getattr(os, "O_NOFOLLOW")``, ``hasattr``, and the type given to
``isinstance`` / ``issubclass`` / ``cast`` (never the value ``cast`` passes
on) are fine. An injection seam kept on purpose is listed in
:data:`LAUNCH_SEAMS` with how many references and why; in its module every
literal argv passed to any call must name a classified binary. Route
anything else through ``_lib_engine`` or the call above.

Known blind spots (by construction, not oversights): a binary name reaching
``which`` / argv through a function argument, an attribute or another module
(``which(cmd[0])``); a shell string or f-string whose first word is not a
literal (``f"{tool} x"``, ``f"{HELM!r} x"``, ``f"{HELM:>4} x"``, ``cmd``
built elsewhere); a launch module bound under a local name never imported
as it (a parameter called ``os``); an engine run inside ``docker run <image>`` (the image,
not the argv head, names it); ``.sh`` wrappers; a launch through another
module's helper (``_lib_engine.run``, ``multiprocessing``,
``webbrowser``); a module or function reached without naming it
(``__import__``, ``importlib``, ``sys.modules``, ``os.__dict__[...]``) or
through an attribute of the function (``subprocess.run.__call__`` — the
exemption that lets ``Popen.__init__`` be patched); a launch module's
function bound to another name inside a seam's module beyond its count. Those are left to the tools' own tests.
"""
from __future__ import annotations

import ast
import collections
import hashlib
import sys
from pathlib import Path

import pytest

from _tree import REPO_ROOT, repo_files
from test_single_exit_path import GATED_TREES

sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools"))
import _lib_engine  # noqa: E402

LIB = "scripts/tools/_lib_engine.py"

#: Binaries found by ``which`` or at an argv head that are not verdict
#: engines, each with why.
NOT_ENGINES: dict[str, str] = {
    "bash": "runs repo shell scripts; their own exit status is the contract",
    "docker": "the containerised fallback runner, located by _lib_engine; "
              "dx_run uses it as a transport",
    "gh": "GitHub API transport for dx reports, not a lint verdict",
    "git": "repository plumbing; its exit status is the answer asked for",
    "go": "toolchain lookup (go env GOROOT) to find gofmt",
    "da-guard": "first-party binary with the same 0/1/2 contract (_lib_godispatch)",
    "da-crdecode": "first-party binary with the same 0/1/2 contract (_lib_consumer_read)",
    "npm": "package installer, not a verdict engine (lint_jsx_babel installed "
           "@babel/standalone with it until #3669; no caller left)",
    "openssl": "key generation (federation_keygen), not a lint verdict",
    "cosign": "image signing in release_publish (run through its RUN seam), not a "
              "lint verdict",
    "pre-commit": "fuse_plumbing_commit only probes `--version` to know git's hook can "
                  "start; the hooks' output is never parsed and any failure is 2 (#3634)",
    "notify-send": "desktop notification (validate_all --notify)",
    "osascript": "desktop notification (validate_all --notify)",
    "powershell": "desktop notification (validate_all --notify)",
}

Key = tuple[str, str]   # (repo-relative module, engine)

#: ⛔ Frozen: the direct sites when the gate landed (#3611, 2026-11-06),
#: (module, engine) → count. Never edited — its digest is pinned in
#: test_the_baseline_is_frozen. A migrated site is recorded in MIGRATED.
BASELINE: dict[Key, int] = {
    ("scripts/ops/bench_synth_tenants.py", "kubectl"): 1,
    ("scripts/ops/check_image_refs_resolve.py", "skopeo"): 2,
    ("scripts/ops/configmap_assemble.py", "kubectl"): 1,
    ("scripts/tools/_lib_kubectl.py", "kubectl"): 2,
    ("scripts/tools/dx/_recipe_preview.py", "promtool"): 1,
    ("scripts/tools/dx/measure_judgement_budget.py", "amtool"): 1,
    ("scripts/tools/dx/measure_judgement_budget.py", "helm"): 2,
    ("scripts/tools/lint/check_chart_package_contents.py", "helm"): 1,
    ("scripts/tools/lint/check_cli_contract.py", "node"): 1,
    ("scripts/tools/lint/check_codename_leak.py", "helm"): 1,
    ("scripts/tools/lint/check_dev_bypass_manifest.py", "helm"): 1,
    ("scripts/tools/lint/check_go_fmt.py", "gofmt"): 1,
    ("scripts/tools/lint/check_image_pin_capability.py", "helm"): 1,
    ("scripts/tools/lint/check_log_egress_policy.py", "helm"): 1,
    ("scripts/tools/lint/lint_jsx_babel.py", "node"): 2,
    ("scripts/tools/lint/validate_mermaid.py", "mmdc"): 2,
    ("scripts/tools/ops/_grar_render.py", "amtool"): 1,
    ("scripts/tools/ops/_grar_render.py", "kubectl"): 3,
    ("scripts/tools/ops/cutover_tenant.py", "kubectl"): 1,
    ("scripts/tools/ops/drift_detect.py", "kubectl"): 1,
    ("scripts/tools/ops/explain_route.py", "amtool"): 1,
    ("scripts/tools/ops/generator_service.py", "amtool"): 2,
    ("scripts/tools/ops/grafana_import.py", "kubectl"): 4,
    ("scripts/tools/ops/init_project.py", "helm"): 1,
    ("scripts/tools/ops/init_project.py", "kubectl"): 1,
    ("scripts/tools/ops/patch_config.py", "kubectl"): 5,
}
_BASELINE_SHA256 = "4da9dcc811bcbef20b216905935b50ef7890886b1ac8512cba835a3aeac4d592"

#: Sites moved to _lib_engine since the baseline: key → how many.
MIGRATED: dict[Key, int] = {
    # #3611 PR 2: node / mmdc
    ("scripts/tools/lint/check_cli_contract.py", "node"): 1,
    ("scripts/tools/lint/lint_jsx_babel.py", "node"): 2,
    ("scripts/tools/lint/validate_mermaid.py", "mmdc"): 2,
    # #3611 PR 4: off the subprocess path altogether — the registry is asked
    # over its v2 API (_lib_registry), so skopeo has no caller left
    ("scripts/ops/check_image_refs_resolve.py", "skopeo"): 2,
    # #3611 PR 5: recipe-preview's promtool — check rules / test rules --junit
    ("scripts/tools/dx/_recipe_preview.py", "promtool"): 1,
    # #3793: off the subprocess path altogether — Alertmanager's gate asks
    # its loader (da-read) only, so `amtool check-config` has no caller left
    ("scripts/tools/ops/_grar_render.py", "amtool"): 1,
    ("scripts/tools/dx/measure_judgement_budget.py", "amtool"): 1,
    # #3839: the generator service's readiness asks for da-read, the binary
    # that gate runs — its two `which("amtool")` are gone
    ("scripts/tools/ops/generator_service.py", "amtool"): 2,
    # #3539: kubectl is started in one place — `_lib_kubectl.kubectl_run`,
    # which locates and runs it here (a proof per verb) — for reads and
    # writes alike. patch_config's argv lists are NOT_CALLS since #4640.
    ("scripts/tools/_lib_kubectl.py", "kubectl"): 2,
    ("scripts/ops/bench_synth_tenants.py", "kubectl"): 1,
    ("scripts/ops/configmap_assemble.py", "kubectl"): 1,
    ("scripts/tools/ops/_grar_render.py", "kubectl"): 3,
    ("scripts/tools/ops/cutover_tenant.py", "kubectl"): 1,
    ("scripts/tools/ops/drift_detect.py", "kubectl"): 1,
    ("scripts/tools/ops/grafana_import.py", "kubectl"): 4,
    # #4477: not a migration to _lib_engine — the site was never a call (it
    # sat in NOT_CALLS: a prerequisite tuple headed "helm"). The helm row now
    # names "kubectl / helm", so the literal the scanner counted is gone.
    ("scripts/tools/ops/init_project.py", "helm"): 1,
    # #4477: not a migration either — patch-config became a local conf.d
    # editor and starts no kubectl at all (its argv lists were NOT_CALLS).
    ("scripts/tools/ops/patch_config.py", "kubectl"): 5,
}

#: Baseline keys whose code moved to another module since (a split or a
#: rename, no site added or removed): old key → new key, same engine. The
#: count at the new key must equal what the old key's would be. Not a
#: migration: MIGRATED and NOT_CALLS stay keyed by the BASELINE key.
MOVED: dict[Key, Key] = {
    # init_project.py was split into `_init_*` siblings; the prerequisite
    # tuple (NOT_CALLS) moved with `_print_summary`.
    ("scripts/tools/ops/init_project.py", "kubectl"):
        ("scripts/tools/ops/_init_summary.py", "kubectl"),
}

#: Baseline sites the scanner counts that are not engine calls. They stay in
#: the count (the scanner cannot tell them apart); naming them here keeps a
#: reader from "migrating" them, and from reading the key as all-calls.
NOT_CALLS: dict[Key, str] = {
    ("scripts/tools/lint/check_codename_leak.py", "helm"):
        "a list of directory names to scan, headed by helm/",
    ("scripts/tools/lint/check_dev_bypass_manifest.py", "helm"):
        "a tuple of directory names to scan, headed by helm/",
    ("scripts/tools/ops/init_project.py", "kubectl"):
        "a data tuple (prerequisite name, env var, description), not argv",
}


def _consts(tree: ast.Module) -> dict[str, str]:
    """Module-level ``NAME = "literal"`` assignments."""
    out: dict[str, str] = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            out[node.targets[0].id] = node.value.value
    return out


def _str(node: ast.AST, consts: dict[str, str], *, prefix: bool = False) -> str | None:
    """The literal *node* stands for. An f-string resolves when every part
    is literal or a module constant; with *prefix*, its literal start does
    too once that start holds a whole first word (``f"helm {x}"`` → ``"helm "``)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            plain = (isinstance(v, ast.FormattedValue) and v.format_spec is None
                     and v.conversion in (-1, ord("s")))   # `{X}` and `{X!s}` are str(X)
            text = _str(v.value if plain else v, consts)
            if text is None:
                head = "".join(parts)
                words = head.split()
                whole = len(words) > 1 or (words and head != head.rstrip())
                return head if prefix and whole else None
            parts.append(text)
        return "".join(parts)
    return None


def _binary(text: str | None) -> str | None:
    """The binary a literal names: its basename (``/usr/bin/helm`` → helm)."""
    if not text or "/" in text.rstrip("/") and not text.startswith(("/", "./")):
        return text
    return text.rstrip("/").rsplit("/", 1)[-1]


def _is_which(call: ast.Call) -> bool:
    f = call.func
    return ((isinstance(f, ast.Attribute) and f.attr == "which")
            or (isinstance(f, ast.Name) and f.id == "which"))


_SUBPROCESS = {"run", "Popen", "check_output", "check_call", "call"}


def _is_subprocess(call: ast.Call) -> bool:
    f = call.func
    return (isinstance(f, ast.Attribute) and f.attr in _SUBPROCESS
            and isinstance(f.value, ast.Name) and f.value.id == "subprocess")


def scan(tree: ast.Module) -> tuple[collections.Counter, set[str]]:
    """(engine → direct sites, binaries named at a which / subprocess argv
    head that are neither engines nor NOT_ENGINES)."""
    engines = set(_lib_engine.ENGINES.values())
    consts = _consts(tree)
    found: collections.Counter = collections.Counter()
    unknown: set[str] = set()

    def classify(name: str | None) -> None:
        if name and name not in engines and name not in NOT_ENGINES:
            unknown.add(name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_which(node) and node.args:
            name = _binary(_str(node.args[0], consts))
            if name in engines:
                found[name] += 1
            classify(name)
        elif isinstance(node, (ast.List, ast.Tuple)) and node.elts:
            name = _binary(_str(node.elts[0], consts))
            if name in engines:
                found[name] += 1
        if isinstance(node, ast.Call) and _is_subprocess(node) and node.args:
            head = node.args[0]
            if isinstance(head, (ast.List, ast.Tuple)) and head.elts:
                classify(_binary(_str(head.elts[0], consts)))
            else:
                text = _str(head, consts, prefix=True)
                if text and text.split():
                    name = _binary(text.split()[0])
                    if name in engines:
                        found[name] += 1
                    classify(name)
    return found, unknown


_EXEC_PREFIXES = ("exec", "spawn", "posix_spawn")


def _starts_process(module: str, name: str) -> bool:
    """Whether ``<module>.<name>`` is a function that starts a process."""
    if module == "subprocess":
        return name in _SUBPROCESS or name in ("getoutput", "getstatusoutput")
    if module in ("os", "posix"):
        return name in ("system", "popen") or name.startswith(_EXEC_PREFIXES)
    if module == "asyncio":
        return name in ("create_subprocess_exec", "create_subprocess_shell")
    if module == "pty":
        return name == "spawn"
    return False


_LAUNCH_MODULES = ("subprocess", "os", "posix", "asyncio", "pty")
_LOOP_LAUNCH = ("subprocess_exec", "subprocess_shell")


def launch_shapes(tree: ast.Module) -> list[str]:
    """Each reference in *tree* to a function that starts a process, other
    than a call ``subprocess.<attr>(...)`` :func:`scan` reads, as ``line:
    shape`` (#4638). By reference, not by call: a function taken as a
    value, or its module under another name, starts processes all the same.

    Not a reference that starts one: a type annotation (``proc:
    subprocess.Popen``); an attribute of the function (``subprocess.Popen.
    __init__``); ``getattr`` / ``hasattr`` of an imported module with a
    literal name that starts nothing (``getattr(os, "O_NOFOLLOW", 0)``)."""
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)
                for a in n.names if a.asname is None or a.asname == a.name}
    imported &= set(_LAUNCH_MODULES)   # `import os.path` binds `os` too
    seen_calls = {id(n.func) for n in ast.walk(tree)
                  if isinstance(n, ast.Call) and _is_subprocess(n)}
    in_annotation: set[int] = set()
    for n in ast.walk(tree):
        notes = []
        if isinstance(n, ast.arg) and n.annotation is not None:
            notes.append(n.annotation)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.returns is not None:
            notes.append(n.returns)
        elif isinstance(n, ast.AnnAssign):
            notes.append(n.annotation)
        for note in notes:
            called = {id(m) for c in ast.walk(note) if isinstance(c, ast.Call)
                      for m in ast.walk(c)}   # a call in an annotation runs
            in_annotation |= {id(m) for m in ast.walk(note)} - called
    attr_values = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    probed: dict[int, str] = {}   # id(Name) → the literal getattr / hasattr asks for
    for n in ast.walk(tree):     # hasattr only asks: a feature probe starts nothing
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "hasattr" and len(n.args) >= 2
                and isinstance(n.args[0], ast.Name)):
            probed[id(n.args[0])] = ""
    typed: set[int] = set()       # a type asked about: isinstance(p, subprocess.Popen)
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name) and f.id in ("isinstance", "issubclass") and len(n.args) == 2:
            kind = n.args[1]          # the type, never the value
        elif ((isinstance(f, ast.Name) and f.id == "cast")
              or (isinstance(f, ast.Attribute) and f.attr == "cast"
                  and isinstance(f.value, ast.Name) and f.value.id == "typing")) and n.args:
            kind = n.args[0]          # cast(type, value): the value goes on as it is
        else:
            continue
        typed |= {id(kind)} | {id(e) for e in getattr(kind, "elts", [])}
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "getattr" and len(n.args) >= 2
                and isinstance(n.args[0], ast.Name) and isinstance(n.args[1], ast.Constant)
                and isinstance(n.args[1].value, str)):
            probed[id(n.args[0])] = n.args[1].value
    out: list[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if id(node) in in_annotation:
            continue
        if isinstance(node, ast.Import):
            out += [f"{line}: import {a.name} as {a.asname}" for a in node.names
                    if a.name in (*_LAUNCH_MODULES, "asyncio.subprocess")
                    and a.asname not in (None, a.name)]   # `os.path as osp` binds no launch
            out += [f"{line}: import {a.name}" for a in node.names
                    if a.name == "asyncio.subprocess"]
        elif isinstance(node, ast.ImportFrom) and node.module == "asyncio.subprocess":
            out.append(f"{line}: from asyncio.subprocess import "
                       + ", ".join(a.name for a in node.names))
        elif isinstance(node, ast.ImportFrom) and node.module in _LAUNCH_MODULES:
            out += [f"{line}: from {node.module} import {a.name}" for a in node.names
                    if a.name == "*" or _starts_process(node.module, a.name)
                    or (node.module, a.name) == ("asyncio", "subprocess")]
        elif isinstance(node, ast.Attribute):
            v = node.value
            if (isinstance(v, ast.Name) and v.id in imported and _starts_process(v.id, node.attr)
                    and id(node) not in seen_calls and id(node) not in attr_values
                    and id(node) not in typed):
                out.append(f"{line}: {v.id}.{node.attr}")
            elif node.attr in _LOOP_LAUNCH:
                out.append(f"{line}: .{node.attr}")
            elif (node.attr == "subprocess" and isinstance(v, ast.Name)
                    and v.id == "asyncio" and "asyncio" in imported):
                out.append(f"{line}: asyncio.subprocess")
        elif (isinstance(node, ast.Name) and node.id in imported
                and isinstance(node.ctx, ast.Load) and id(node) not in attr_values):
            asked = probed.get(id(node))
            if asked is None:
                out.append(f"{line}: {node.id} used as a value")
            elif _starts_process(node.id, asked):
                out.append(f"{line}: getattr({node.id}, {asked!r})")
    return out


#: Functions that start processes taken as a value on purpose — an
#: injection seam whose calls ``scan`` cannot read: (module, shape) →
#: (references, why). Exact: one more reference, or one gone, is red.
LAUNCH_SEAMS: dict[tuple[str, str], tuple[int, str]] = {
    ("scripts/tools/dx/check_advisory_patched_versions.py", "subprocess.run"): (1,
        "fetch_advisories(runner=subprocess.run) test seam"),
    ("scripts/tools/dx/release_publish.py", "subprocess.run"): (1,
        "RUN = subprocess.run test seam"),
}
#: What a seam's calls run cannot be read off the call, so in a seam's
#: module every literal argv passed to any call has its head classified.


def seam_heads(tree: ast.Module) -> set[str]:
    """Binaries at the head of a literal argv passed to any call in *tree*
    that are neither engines nor NOT_ENGINES — for a seam's module."""
    engines = set(_lib_engine.ENGINES.values())
    consts = _consts(tree)
    out = set()
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and n.args and isinstance(n.args[0], (ast.List, ast.Tuple))
                and n.args[0].elts):
            name = _binary(_str(n.args[0].elts[0], consts))
            if name and name not in engines and name not in NOT_ENGINES:
                out.add(name)
    return out


def _gated_modules() -> list[Path]:
    return [p for p in repo_files(".py")
            if p.relative_to(REPO_ROOT).as_posix().startswith(GATED_TREES)]


def _survey() -> tuple[dict[Key, int], dict[str, set[str]]]:
    sites: dict[Key, int] = {}
    unknown: dict[str, set[str]] = {}
    for path in _gated_modules():
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel == LIB:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        found, unk = scan(tree)
        if any(m == rel for m, _shape in LAUNCH_SEAMS):
            unk |= seam_heads(tree)
        for engine, n in found.items():
            sites[(rel, engine)] = n
        if unk:
            unknown[rel] = unk
    return sites, unknown


def _expected() -> dict[Key, int]:
    out = {MOVED.get(k, k): n - MIGRATED.get(k, 0) for k, n in BASELINE.items()}
    return {k: n for k, n in out.items() if n}


def test_engine_call_sites_equal_baseline_minus_migrated():
    sites, _ = _survey()
    expected = _expected()
    more = {f"{m} [{e}]": f"{n} > {expected.get((m, e), 0)}"
            for (m, e), n in sites.items() if n > expected.get((m, e), 0)}
    fewer = {f"{m} [{e}]": f"{sites.get((m, e), 0)} < {n}"
             for (m, e), n in expected.items() if sites.get((m, e), 0) < n}
    assert not more, (
        "direct engine calls outside _lib_engine — route them through "
        f"_lib_engine.locate()/run() (#3611): {more}")
    assert not fewer, (
        "engine sites migrated but not recorded — add them to MIGRATED "
        f"(BASELINE is frozen): {fewer}")


def _digest(baseline: dict[Key, int]) -> str:
    lines = sorted(f"{m}\t{e}\t{n}" for (m, e), n in baseline.items())
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def test_the_baseline_is_frozen():
    """BASELINE is the count as it stood when the gate landed; it is never
    edited. A changed digest means a site was added — put it back, and route
    the new call through _lib_engine instead."""
    assert _digest(BASELINE) == _BASELINE_SHA256


def test_migrated_and_not_calls_name_baseline_keys():
    assert set(MIGRATED) <= set(BASELINE), sorted(set(MIGRATED) - set(BASELINE))
    assert all(0 < n <= BASELINE[k] for k, n in MIGRATED.items())
    assert set(NOT_CALLS) <= set(BASELINE), sorted(set(NOT_CALLS) - set(BASELINE))
    assert not set(NOT_CALLS) & set(MIGRATED)
    assert set(MOVED) <= set(BASELINE), sorted(set(MOVED) - set(BASELINE))
    assert all(old[1] == new[1] for old, new in MOVED.items()), MOVED
    # A move onto a key BASELINE already has would merge two counts.
    assert not set(MOVED.values()) & set(BASELINE), MOVED


def test_every_named_binary_is_classified():
    _, unknown = _survey()
    assert not unknown, (
        "which() or a subprocess argv head names a binary that is neither in "
        "_lib_engine.ENGINES nor in NOT_ENGINES — if its output decides a "
        "verdict it is an engine (add it to ENGINES); otherwise add it to "
        f"NOT_ENGINES with why: {unknown}")


def _judge_launches(live: dict[str, list[str]],
                    seams: dict[tuple[str, str], tuple[int, str]]
                    ) -> tuple[dict[str, list[str]], list[tuple[str, str]]]:
    """(shapes past what a seam excuses, by module; seams with fewer live
    references than listed)."""
    found: dict[str, list[str]] = {}
    used: collections.Counter = collections.Counter()
    for rel, shapes in live.items():
        for shape in shapes:
            key = (rel, shape.split(": ", 1)[1])
            if key in seams and used[key] < seams[key][0]:
                used[key] += 1
            else:
                found.setdefault(rel, []).append(shape)
    return found, sorted(k for k, (n, _why) in seams.items() if used[k] < n)


def test_a_seam_module_classifies_every_literal_argv_head():
    tree = ast.parse("RUN = run\ndef f(): RUN(['cosign-x', 'y']); g(['gh', 'z'])")
    assert seam_heads(tree) == {"cosign-x"}


def test_a_seam_module_has_its_argv_heads_classified_in_the_survey(monkeypatch):
    """The live survey reads a seam module's argv heads: cosign, run only
    through release_publish's RUN seam, is unclassified without its entry."""
    monkeypatch.delitem(NOT_ENGINES, "cosign")
    assert _survey()[1].get("scripts/tools/dx/release_publish.py") == {"cosign"}


def test_a_seam_excuses_its_own_shape_only_and_goes_when_its_site_does():
    seams = {("m.py", "subprocess.run"): (1, "why")}
    found, stale = _judge_launches({"m.py": ["3: subprocess.run", "9: os.system"]}, seams)
    assert found == {"m.py": ["9: os.system"]} and stale == []
    assert _judge_launches({}, seams) == ({}, [("m.py", "subprocess.run")])
    # One more reference of the same shape is not excused.
    found, _ = _judge_launches({"m.py": ["3: subprocess.run", "7: subprocess.run"]}, seams)
    assert found == {"m.py": ["7: subprocess.run"]}


def test_processes_start_only_through_subprocess_attr():
    """The scanner knows a launch only as ``subprocess.<attr>``: any other
    way would pass both checks above unseen (#4638)."""
    live = {}
    for path in _gated_modules():
        rel = path.relative_to(REPO_ROOT).as_posix()
        shapes = launch_shapes(ast.parse(path.read_text(encoding="utf-8"), filename=rel))
        if shapes:
            live[rel] = shapes
    found, stale = _judge_launches(live, LAUNCH_SEAMS)
    assert not stale, (
        f"LAUNCH_SEAMS names a seam that is gone — take it out: {stale}")
    assert not found, (
        "a process started other than through subprocess.<run|Popen|check_output|"
        "check_call|call>(...) — the engine-site and classification checks cannot see "
        "it; route it through _lib_engine or that call (an injection seam on purpose: "
        f"LAUNCH_SEAMS with why): {found}")


def test_not_engines_and_engines_are_disjoint():
    assert not set(NOT_ENGINES) & set(_lib_engine.ENGINES.values())


def test_every_engine_has_a_proof_or_a_pending_site():
    """An engine in the vocabulary is there because something calls it: a
    proof registered in _lib_engine, or a not-yet-migrated site. One with
    neither is a dead vocabulary entry."""
    proved = {engine for engine, _sub in _lib_engine.PROOFS}
    not_calls = {MOVED.get(k, k) for k in NOT_CALLS}
    pending = {e for (_m, e), n in _expected().items()
               if (_m, e) not in not_calls}
    dead = set(_lib_engine.ENGINES.values()) - proved - pending
    assert not dead, dead


# ── the scanner itself: each shape it claims, red when the shape is removed ──

def _found(src: str) -> dict[str, int]:
    return dict(scan(ast.parse(src))[0])


def test_scan_sees_which_in_every_import_shape():
    assert _found('import shutil\nshutil.which("pint")') == {"pint": 1}
    assert _found('import shutil as sh\nsh.which("pint")') == {"pint": 1}
    assert _found('from shutil import which\nwhich("pint")') == {"pint": 1}


def test_scan_sees_an_argv_literal_headed_by_an_engine():
    assert _found('cmd = ["promtool", "test", "rules", f]') == {"promtool": 1}
    assert _found('cmd = ("amtool", "check-config")') == {"amtool": 1}
    assert _found('cmd = ["/usr/local/bin/helm", "template"]') == {"helm": 1}
    assert _found('HELM = "helm"\ncmd = [HELM, "template"]') == {"helm": 1}


def test_scan_sees_a_shell_string():
    src = 'import subprocess\nsubprocess.run("helm template x", shell=True)'
    assert _found(src) == {"helm": 1}


def test_scan_counts_each_site():
    assert _found('a = ["helm", "x"]\nb = ["helm", "y"]') == {"helm": 2}


def test_scan_ignores_an_engine_name_not_at_argv_head():
    assert _found('x = ["docker", "run", "img", "helm"]') == {}
    assert _found('print("helm")') == {}
    assert _found('x = ["helm/charts", "y"]') == {}


def test_scan_reports_an_unclassified_binary():
    assert scan(ast.parse('shutil.which("brand-new-linter")'))[1] == {"brand-new-linter"}
    assert scan(ast.parse('import subprocess\nsubprocess.run(["grype", "dir:."])'))[1] == {"grype"}
    assert scan(ast.parse('shutil.which("gh")'))[1] == set()
    assert scan(ast.parse('gh.run(["api", "x"])'))[1] == set()   # not subprocess


def test_scan_sees_an_f_string_shell_command():
    assert _found('import subprocess\nsubprocess.run(f"helm template {x}", shell=True)') \
        == {"helm": 1}
    assert _found('HELM = "helm"\nimport subprocess\n'
                  'subprocess.run(f"{HELM} template {x}", shell=True)') == {"helm": 1}
    assert scan(ast.parse('import subprocess\nsubprocess.run(f"grype dir:{d}", shell=True)'))[1] \
        == {"grype"}


def test_scan_takes_no_half_word_from_an_f_string():
    # The first word is not whole: no binary is named, not a wrong one.
    assert scan(ast.parse('import subprocess\nsubprocess.run(f"helm{v} x", shell=True)')) \
        == (collections.Counter(), set())
    assert scan(ast.parse('import subprocess\nsubprocess.run(f"{tool} x", shell=True)')) \
        == (collections.Counter(), set())
    # At an argv head an f-string counts only when wholly literal.
    assert _found('cmd = [f"helm{v}", "x"]') == {}
    assert _found('cmd = [f"helm", "x"]') == {"helm": 1}


@pytest.mark.parametrize("src", [
    "import subprocess as sp\nsp.run(['helm', 'x'])",
    "import subprocess\nsp = subprocess\nsp.run('helm x', shell=True)",
    "import subprocess\nrunner(subprocess)",
    "from subprocess import run\nrun('helm template x', shell=True)",
    "from subprocess import *\nrun('helm x', shell=True)",
    "import subprocess\nsubprocess.getoutput('helm template x')",
    "import subprocess\nsubprocess.getstatusoutput('helm template x')",
    "import subprocess\nr = subprocess.run",
    "import os\nos.system('helm template x')",
    "import os\nos.popen('helm template x')",
    "import os\nos.execvp('helm', args)",
    "import os\nos.spawnlp(os.P_WAIT, 'helm', 'helm')",
    "import os\nos.posix_spawnp('helm', args, env)",
    "import os\nf = os.system",
    "import os as o\no.system('helm template x')",
    "from os import system\nsystem('helm template x')",
    "from os import *\nsystem('helm template x')",
    "import posix\nposix.system('helm template x')",
    "import asyncio\nasyncio.create_subprocess_exec('helm', 'x')",
    "import asyncio\nasyncio.create_subprocess_shell('helm x')",
    "from asyncio import create_subprocess_exec\ncreate_subprocess_exec('helm', 'x')",
    "loop.subprocess_exec(proto, 'helm', 'x')",
    "loop.subprocess_shell(proto, 'helm x')",
    "import pty\npty.spawn(['helm', 'x'])",
    "import os\ngetattr(os, 'system')('helm x')",
    "import os\ngetattr(os, name)('helm x')",
    "import subprocess\ndef f(runner=subprocess.run): ...",
    "import os.path\nos.system('helm x')",
    "import asyncio.subprocess",
    "from asyncio.subprocess import create_subprocess_exec",
    "from asyncio import subprocess as asp",
    "import asyncio\nasyncio.subprocess.create_subprocess_exec('helm')",
    "import os\ndef f(x: os.system('helm x')): pass",
    "import subprocess\nx: subprocess.getoutput('helm x') = 1",
    "import subprocess, typing\nr = typing.cast(Any, subprocess.getoutput)",
    "import os\nf = cast('Callable', os.system)",
    "import os\nf = conv.cast(os.system)",
    "import subprocess\nisinstance(subprocess.getoutput, object)",
    "import os.path as osp, os\nos.system('x')",
])
def test_launch_shapes_names_every_other_way_to_start_a_process(src):
    assert launch_shapes(ast.parse(src))


def test_launch_shapes_leaves_the_seen_shape_and_lookalikes_alone():
    assert launch_shapes(ast.parse(
        "import subprocess, os, asyncio\nsubprocess.run(['helm'])\n"
        "subprocess.check_output(['git', 'x'], stderr=subprocess.PIPE)\n"
        "from subprocess import CalledProcessError, PIPE, DEVNULL, TimeoutExpired\n"
        "os.environ.get('X')\nfrom os import path, environ\nos.path.join('a')\n"
        "asyncio.run(main())\nimport os as os\n"
        "def f(proc: subprocess.Popen) -> subprocess.Popen: ...\nx: subprocess.Popen = y\n"
        "orig = subprocess.Popen.__init__\n"
        "flags = getattr(os, 'O_NOFOLLOW', 0) | hasattr(os, 'geteuid')\n"
        "if hasattr(os, 'posix_spawn'): pass\n"
        "isinstance(p, subprocess.Popen) or isinstance(p, (subprocess.Popen, int))\n"
        "import typing\ntyping.cast(subprocess.Popen, p)\n"
        "subprocess = None\n"
        "import os.path as osp\n"
        "def g(p: Annotated[subprocess.Popen, Doc('x')]): ...\n"
        "posix = 'a/b'\nreturn_value = posix\n")) == []


def test_scan_reads_an_f_string_like_the_str_it_makes():
    assert _found('import subprocess\nsubprocess.run(f" helm {x}", shell=True)') == {"helm": 1}
    assert _found('HELM = "helm"\nimport subprocess\n'
                  'subprocess.run(f"{HELM!s} template {x}", shell=True)') == {"helm": 1}
    # The first word is whole even when the literal stops mid-way through the next.
    assert scan(ast.parse('import subprocess\nsubprocess.run(f"he lm{x}", shell=True)'))[1] \
        == {"he"}
    # `!r` / a format spec change the text: no word is taken from them.
    assert _found('HELM = "helm"\nimport subprocess\n'
                  'subprocess.run(f"{HELM!r} template {x}", shell=True)') == {}
    assert _found('HELM = "helm"\nimport subprocess\n'
                  'subprocess.run(f"{HELM:>6} template {x}", shell=True)') == {}
