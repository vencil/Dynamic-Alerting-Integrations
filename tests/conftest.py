"""Shared test fixtures and sys.path setup for da-tools test suite.

This conftest.py is loaded automatically by pytest before any test module.
It sets up sys.path so every test can ``import scaffold_tenant``, ``import
_lib_io``, ``import bump_docs``, etc. without per-file boilerplate.

Factory helpers are defined in ``tests/factories.py``.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# ── sys.path: scripts/tools + all subdirs, and the da-tools entrypoint ──
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TOOLS_DIR = os.path.join(REPO_ROOT, "scripts", "tools")
_DA_TOOLS_DIR = os.path.join(
    REPO_ROOT, "components", "da-tools", "app",
)  # for test_entrypoint.py

#: Every directory this file puts on sys.path, in insertion order. A test
#: module inserting one of them again is a second copy of this list
#: (tests/lint/test_test_source_shapes.py reads it).
SYS_PATH_DIRS = (
    _TOOLS_DIR,
    os.path.join(_TOOLS_DIR, "ops"),
    os.path.join(_TOOLS_DIR, "dx"),
    os.path.join(_TOOLS_DIR, "lint"),
    os.path.abspath(_DA_TOOLS_DIR),
)
for _path in SYS_PATH_DIRS:
    if _path not in sys.path:
        sys.path.insert(0, _path)

# ── Local imports (factories helper) ──────────────────────────────────
from factories import populate_routing_dir  # noqa: E402
from _go_build import go_build_argv  # noqa: E402  (#3425: 建置旗標的單一來源，與出貨同形)
from _go_binaries import (  # noqa: E402
    _SESSION_DA_GUARD_ENV,
    provide_session_go_binaries,
    remove_session_go_binaries,
)
from _crash_exit_code import (  # noqa: E402
    REAL_CRASH_MARKER,
    TEST_CRASH_EXIT_CODE_ENV,
    arm_test_crash_exit_code,
)

# ── Runtime encoding gate (#2005): see tests/_encoding_gate.py ─────────
pytest_plugins = ["_encoding_gate", "_hypothesis_profile"]

# ── Moved out of this file (#4966), behaviour unchanged ──────────────
#   tests/_hypothesis_profile.py — the repo-wide Hypothesis profile (plugin)
#   tests/_crash_exit_code.py    — crash code off 2 + Popen shim (#3092)
#   tests/_go_binaries.py        — the session's Go builds, up front (#2906)


# ── Session-scoped subprocess UTF-8 setup ────────────────────────────
#
# When tests use `subprocess.run([sys.executable, ...], capture_output=True,
# text=True, encoding='utf-8')`, the parent decodes child output as UTF-8
# but the CHILD Python's `sys.stdout.encoding` defaults to the host
# console codepage. On zh-TW Windows that's cp950 (Big5) and CJK
# characters in script output (e.g., `print("中文錯誤")`) become un-
# decodable bytes once they reach the parent's UTF-8 decoder, surfacing
# as `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xa1 …`.
#
# Setting `PYTHONIOENCODING=utf-8` in the test process environment
# propagates to every spawned child Python (since `subprocess.run` without
# an explicit `env=` kwarg inherits the parent env). The child then
# emits UTF-8 bytes, matching what the parent expects.
#
# Linux CI runners default to UTF-8 anyway so this is a no-op there;
# the session scope means it runs once per pytest run, not per test.
@pytest.fixture(scope="session", autouse=True)
def _force_utf8_subprocess_io():
    """Force UTF-8 IO for subprocess'd Python children (cross-platform parity)."""
    old = os.environ.get("PYTHONIOENCODING")
    os.environ["PYTHONIOENCODING"] = "utf-8"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PYTHONIOENCODING", None)
        else:
            os.environ["PYTHONIOENCODING"] = old


# ── Session-scoped git config: the host's, signing off (#3896) ───────
#
# Every git process the tests start (directly, through a tool, in a temp
# repo) reads a copy of the host's system + global config with
# commit.gpgsign / tag.gpgsign forced false, so no test commit calls the
# host's signer. Why, and why GIT_CONFIG_GLOBAL: tests/_git_isolation.py.
#
# Ordering: pytest sets fixtures of a wider scope up before narrower ones,
# whatever their names, and this one takes no function-scoped fixture (it
# cannot take `monkeypatch`), so the name-order reasoning of
# `_no_cwd_change_outlives_its_test` below is untouched. Under xdist it runs
# once per worker, each with its own mkdtemp directory. A copy that cannot
# be made fails the session's tests rather than running them against the
# host's signing settings; no git on PATH means no test can commit, so
# there is nothing to isolate.
@pytest.fixture(scope="session", autouse=True)
def _git_config_without_host_signing():
    """GIT_CONFIG_GLOBAL → the host's git config with signing off, and
    GIT_CONFIG_NOSYSTEM=1, for the whole session (#3896)."""
    if shutil.which("git") is None:
        yield None
        return
    import _git_isolation
    d = tempfile.mkdtemp(prefix="vibe-test-gitconfig-")
    try:
        path = _git_isolation.write_config_copy(d)
    except _git_isolation.GitConfigCopyError as exc:
        shutil.rmtree(d, ignore_errors=True)
        pytest.fail(f"cannot isolate the tests from the host's git signing (#3896): {exc}",
                    pytrace=False)
    names = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")
    old = {n: os.environ.get(n) for n in names}
    os.environ["GIT_CONFIG_GLOBAL"] = path
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    try:
        yield path
    finally:
        for n, v in old.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _no_ignored_signal_outlives_its_test():
    """A test that leaves SIGINT / SIGTERM at SIG_IGN fails (#3249): the
    disposition is the worker's, every later test's children inherit it, and
    a `killpg(SIGTERM)` there does nothing — a later test times out for a
    reason that says nothing about it. Only SIG_IGN: a Python handler is
    reset to default across exec, so it reaches no child. The disposition is
    put back either way, so the leak is reported once, where it happened."""
    import signal
    names = ("SIGINT", "SIGTERM")
    before = {n: signal.getsignal(getattr(signal, n)) for n in names}
    yield
    leaked = []
    for n in names:
        now = signal.getsignal(getattr(signal, n))
        if now is signal.SIG_IGN and before[n] is not signal.SIG_IGN:
            leaked.append(n)
            signal.signal(getattr(signal, n), before[n])
    if leaked:
        pytest.fail(f"left {', '.join(leaked)} at SIG_IGN for the rest of the "
                    "worker (#3249); restore it in the test (patch_config: "
                    "SIGNALS.reset())", pytrace=False)


@pytest.fixture(autouse=True)
def _no_cwd_change_outlives_its_test():
    """A test that leaves the working directory changed fails (#3481): the
    cwd is the worker's, and every later test that reads a default relative
    path (`rule-packs/`, `conf.d/`) fails there instead, in an order xdist
    decides. Put back either way, so the leak is reported once, where it
    happened. `monkeypatch.chdir` is undone before this check runs — because
    pytest sets autouse fixtures of one conftest up in name order, and every
    one above this name leaves `monkeypatch` alone. An autouse fixture named
    before it that takes `monkeypatch` would turn that around (every test
    that only `monkeypatch.chdir`s, test_validate_all's 304 among them, then
    errors at teardown — loud, not silent). Not seen either: a module-scope
    fixture that chdirs, fetched mid-test with `request.getfixturevalue`
    (none in tests/)."""
    before = os.getcwd()
    yield
    leak = _cwd_put_back(before)
    if leak:
        pytest.fail(leak, pytrace=False)


def _cwd_put_back(before):
    """The working directory back at *before*; the failure message when it
    had moved, else None."""
    try:
        now = os.getcwd()
    except FileNotFoundError:  # the directory it moved to is gone
        now = None
    if now == before:
        return None
    os.chdir(before)
    return (f"left the working directory at {now!r}, not {before!r} "
            "(#3481); use monkeypatch.chdir, or restore it in the test")


#: `_lib_parse_cache.JUDGED_TREES_ENV`, spelled here so that conftest does
#: not import the tools (test_the_env_name_is_the_tools pins the two equal).
_JUDGED_TREES_ENV = "DA_JUDGED_TREES"


@pytest.fixture(autouse=True)
def _no_judged_tree_outlives_its_test():
    """What a test's judgements hand down to child processes ends with the
    test. A tool that judges a conf.d tree records it in `DA_JUDGED_TREES`
    for the children it starts, and adds to what its own process already
    wrote there. In a pytest worker "its own process" is every test before
    it: the variable only grew, one temp tree per test, until the worker's
    environment was too large to start any process — every later test that
    runs a subprocess (python, git, da-guard) failed with E2BIG, on whichever
    worker xdist happened to give enough tree-judging tests. Put back to what
    it was before the test, silently: judging a tree is what these tests are
    for, not a leak to report."""
    before = os.environ.get(_JUDGED_TREES_ENV)
    yield
    _judged_trees_put_back(before)


def _judged_trees_put_back(before):
    """`DA_JUDGED_TREES` back at *before* (None: unset)."""
    if before is None:
        os.environ.pop(_JUDGED_TREES_ENV, None)
    else:
        os.environ[_JUDGED_TREES_ENV] = before


@pytest.fixture(autouse=True)
def _reset_exit_state():
    """A tool run in-process may leave `_lib_exitcodes`' process-global exit
    state behind: the caller-error and crash codes it set (no tool does
    since #3393; tenant_verify set 1 until then), a stdout failure it said
    (#3124: the next test's would go unsaid), a Report's own failure line
    (#3450: the next test's stdout failure would be worded by this tool),
    its stdout owner (#3107). None
    of it may outlive that test. Idempotent reset of every piece, not
    save-then-restore (see test-map.md)."""
    yield
    ec = sys.modules.get("_lib_exitcodes")
    if ec is not None:
        ec.reset_exit_state()


@pytest.fixture
def unlistable_dir(monkeypatch):
    """`deny(root, target)`: from now on, every da-guard document (any mode)
    whose root is *target* or a directory above it says *target* cannot be
    listed — one entry, role `unlistable_dir`, class `directory`, problem
    `read_failure`, nothing under it ("." when the document is of *target*
    itself) — exactly the entry `parse-tree` writes for a walk error (#3206).

    For an in-process test of a Python reader: the walk is da-guard's, so a
    `chmod 000` is invisible to uid 0 and patching `os.scandir` no longer
    reaches it. What the walk itself does with an unlistable directory is
    pinned in Go (pkg/config role tests) and run for real as uid 65534
    (`tests/shared/test_lib_parse_tree_entries.py`); this stands in only for
    its verdict. The document is rewritten BEFORE the reader checks it, so
    the reader's own whole-document checks still run."""
    import json as _json
    import _lib_parse_tree as pt
    real = pt.read_document
    real_run = pt._run
    targets: list[str] = []

    def _run(args, binary, timeout, stdin=None, *, check=None, what=pt.SUBCOMMAND):
        out = real_run(args, binary, timeout, stdin, check=lambda d: None, what=what)
        if "--config-dir" in args and "--path" not in args:
            root = os.path.realpath(args[args.index("--config-dir") + 1])
            for target in targets:
                rel = os.path.relpath(target, root).replace(os.sep, "/")
                if rel == os.pardir or rel.startswith(os.pardir + "/"):
                    continue
                under = (lambda p, rel=rel: rel == "." or p == rel or p.startswith(rel + "/"))
                out["entries"] = [e for e in out["entries"] if not under(e["path"])]
                if "files" in out:
                    out["files"] = {f: c for f, c in out["files"].items() if not under(f)}
                    out["rendered_by"] = {f: c for f, c in out["rendered_by"].items()
                                          if not under(f)}
                out["defaults_carriers"] = {d: c for d, c in out["defaults_carriers"].items()
                                            if not under(c)}
                out["entries"].append({
                    "path": rel, "depth": 0 if rel == "." else rel.count("/"),
                    "class": "directory", "tenant_named": None, "defaults_document": False,
                    "config_extension": rel.rsplit("/", 1)[-1].lower().endswith((".yaml", ".yml")),
                    "readers": [], "not_read": None,
                    "role": "unlistable_dir",
                    "problem": {"kind": "read_failure",
                                "message": "the directory cannot be listed; nothing under "
                                           "it is read (walk_error)"},
                    "verdict": "unservable"})
                out["entries"].sort(key=lambda e: e["path"])
        return real(_json.dumps(out).encode("utf-8"), check=check, what=what)

    def deny(root, target):
        del root  # every document above *target* is rewritten, the root's too
        targets.append(os.path.realpath(target))
        monkeypatch.setattr(pt, "_run", _run)

    return deny


# ── Session-scoped constant fixtures ──────────────────────────────────

@pytest.fixture(scope="session")
def da_guard_binary(tmp_path_factory):
    """從本 repo 的 Go 原始碼建出的 da-guard（#2115）。

    讀取端改接 `da-guard served-values` 後，值來自 Go；建不起來（含沒有 go）
    一律 fail、不 skip——量不到 Go 的綠燈等於沒測。每個 xdist worker 建一次。
    """
    import subprocess
    built = os.environ.get(_SESSION_DA_GUARD_ENV, "")
    if built and os.path.isfile(built):
        return built  # pytest_configure built it from this checkout already
    go = shutil.which("go")
    if go is None:
        pytest.fail("`go` is not on PATH: da-guard cannot be built, so the readers that "
                    "take their values from it cannot be measured")
    out = tmp_path_factory.mktemp("da-guard-bin") / "da-guard"
    proc = subprocess.run(
        go_build_argv(os.path.join(REPO_ROOT, "components", "threshold-exporter", "app"),
                      "./cmd/da-guard", str(out)),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=600)
    if proc.returncode != 0:
        pytest.fail(f"go build da-guard failed (rc={proc.returncode}):\n{proc.stderr}")
    return str(out)


@pytest.fixture
def da_guard_env(monkeypatch, da_guard_binary):
    """`$DA_GUARD_BINARY` 指向 `da_guard_binary`，只在本測試期間（子行程繼承）。"""
    monkeypatch.setenv("DA_GUARD_BINARY", da_guard_binary)
    return da_guard_binary


@pytest.fixture
def judging_run():
    """The test runs as a judge (`_lib_parse_cache.judging`, #3206): the
    reader's fail-closed exit on a tree Go names paths on stands aside, as
    it does for `validate_config` and the route generator. For tests of the
    library mechanics those judges use on such trees (the unusable-entry
    wording, a partial served-values read); a tool's own behaviour on such a
    tree is the shared refusal (`test_confd_behaviour_matrix`)."""
    import _lib_parse_cache
    with _lib_parse_cache.judging():
        yield


@pytest.fixture(scope="session")
def da_crdecode_binary(tmp_path_factory):
    """從本 repo 的 Go 原始碼建出的 da-crdecode（#2476）。

    `da_assembler --render-cr` 以它解碼 CR；建不起來（含沒有 go）一律 fail、
    不 skip，理由同 `da_guard_binary`。每個 xdist worker 建一次。
    """
    import subprocess
    go = shutil.which("go")
    if go is None:
        pytest.fail("`go` is not on PATH: da-crdecode cannot be built, so "
                    "`da_assembler --render-cr` cannot be measured")
    out = tmp_path_factory.mktemp("da-crdecode-bin") / "da-crdecode"
    proc = subprocess.run(
        go_build_argv(os.path.join(REPO_ROOT, "components", "threshold-exporter", "app"),
                      "./cmd/da-crdecode", str(out)),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=600)
    if proc.returncode != 0:
        pytest.fail(f"go build da-crdecode failed (rc={proc.returncode}):\n{proc.stderr}")
    return str(out)


@pytest.fixture
def da_crdecode_env(monkeypatch, da_crdecode_binary):
    """`$DA_CRDECODE_BINARY` 指向 `da_crdecode_binary`，只在本測試期間。"""
    monkeypatch.setenv("DA_CRDECODE_BINARY", da_crdecode_binary)
    return da_crdecode_binary


@pytest.fixture(scope="session")
def da_read_binary(tmp_path_factory):
    """從本 repo 的 Go 原始碼（獨立 module components/da-read）建出的 da-read（#3206）。

    `onboard_platform` 以 `da-read alertmanager` 讀 Alertmanager 設定；建不起來
    （含沒有 go）一律 fail、不 skip，理由同 `da_guard_binary`。每個 xdist worker 建一次。
    """
    import subprocess
    go = shutil.which("go")
    if go is None:
        pytest.fail("`go` is not on PATH: da-read cannot be built, so the readers "
                    "that take an Alertmanager config from it cannot be measured")
    out = tmp_path_factory.mktemp("da-read-bin") / "da-read"
    proc = subprocess.run(
        go_build_argv(os.path.join(REPO_ROOT, "components", "da-read"), ".", str(out)),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=600)
    if proc.returncode != 0:
        pytest.fail(f"go build da-read failed (rc={proc.returncode}):\n{proc.stderr}")
    return str(out)


@pytest.fixture
def da_read_env(monkeypatch, da_read_binary, da_crdecode_binary):
    """`$DA_READ_BINARY` 與 `$DA_CRDECODE_BINARY` 指向本 repo 建出的兩支，只在本測試期間
    （onboard_platform 讀 Alertmanager 設定兩支都要：外層 ConfigMap、內層設定）。"""
    monkeypatch.setenv("DA_READ_BINARY", da_read_binary)
    monkeypatch.setenv("DA_CRDECODE_BINARY", da_crdecode_binary)
    return da_read_binary


@pytest.fixture(scope="session")
def tenant_api_binary(tmp_path_factory):
    """從本 repo 的 Go 原始碼建出的 tenant-api（ADR-203 §12）。

    `_lib_tenant_state` 讀 `tenant-api state show` 的 JSON，`check_admin_config_schema`
    經 `tenant-api config check` 判定；建不起來（含沒有 go）一律 fail、不 skip，
    理由同 `da_guard_binary`。每個 xdist worker 建一次。
    """
    import subprocess
    go = shutil.which("go")
    if go is None:
        pytest.fail("`go` is not on PATH: tenant-api cannot be built, so `state show` / "
                    "`config check` (the readers of tenant-api's own records) cannot be measured")
    out = tmp_path_factory.mktemp("tenant-api-bin") / "tenant-api"
    proc = subprocess.run(
        go_build_argv(os.path.join(REPO_ROOT, "components", "tenant-api"),
                      "./cmd/server", str(out)),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=900)
    if proc.returncode != 0:
        pytest.fail(f"go build tenant-api failed (rc={proc.returncode}):\n{proc.stderr}")
    return str(out)


@pytest.fixture
def tenant_api_env(monkeypatch, tenant_api_binary):
    """`$TENANT_API_BINARY` 指向 `tenant_api_binary`，只在本測試期間。"""
    monkeypatch.setenv("TENANT_API_BINARY", tenant_api_binary)
    return tenant_api_binary


@pytest.fixture
def state_show(tenant_api_binary, tmp_path_factory):
    """`state_show(records)`: the `tenant-api state show --from <dir>` JSON for
    a state directory holding *records* (key → YAML text), written to a file;
    its path is returned. The JSON is tenant-api's, never hand-written."""
    import subprocess

    def make(records: "dict[str, str]") -> str:
        d = tmp_path_factory.mktemp("state-dir")
        for k, v in records.items():
            (d / k).write_text(v, encoding="utf-8")
        proc = subprocess.run([tenant_api_binary, "state", "show", "--from", str(d)],
                              capture_output=True, check=False, timeout=60)
        if proc.returncode != 0:
            pytest.fail(f"tenant-api state show exited {proc.returncode}:\n"
                        f"{proc.stderr.decode('utf-8', 'replace')}")
        out = tmp_path_factory.mktemp("state-json") / "state.json"
        out.write_bytes(proc.stdout)
        return str(out)
    return make


# ── Function-scoped fixtures ──────────────────────────────────────────

@pytest.fixture
def config_dir():
    """Provide a temporary directory for config files, cleaned up after test."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield tmpdir


@pytest.fixture
def routing_dir():
    """預載兩個 tenant routing YAML 的暫存目錄。

    提供 db-a（webhook）+ db-b（slack）兩個 tenant 的標準 config，
    適用於 integration test 中 scaffold → generate_routes 管線。

    Yields:
        str — 含 db-a.yaml + db-b.yaml 的暫存目錄路徑。
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        populate_routing_dir(tmpdir)
        yield tmpdir


@pytest.fixture
def cli_argv(monkeypatch):
    """Replace `sys.argv` with the given args. Auto-restored after test.

    Convenience over the repeated
    `monkeypatch.setattr(sys, "argv", [...])` pattern (195 sites across
    the suite as of audit verification). Variadic API — pass the
    program name as the first positional arg, then flags + values:

        def test_x(cli_argv):
            cli_argv("script.py", "--input", str(tmp_path / "in.yaml"))
            ...

    Same semantics as monkeypatch.setattr — the fixture's monkeypatch
    dependency means the override is automatically reverted at end of
    test. Tests that ALSO patch other things keep their monkeypatch
    arg alongside cli_argv.
    """
    def _set(*args):
        monkeypatch.setattr(sys, "argv", list(args))
    return _set


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """``@pytest.mark.needs_helm``: helm on PATH, or a skip — a FAILURE where
    helm is required (CI with ``VIBE_REQUIRE_HELM=1``, a remote session;
    tests/_helm_gate.py). Use it instead of a bare skipif.

    ⛔ A mark read here, not a fixture: this runs before ANY fixture of the
    test is set up. A function-scope fixture runs after the module- and
    session-scope ones, so a module-scope ``helm template`` fixture (or the
    session-scope Go builds) ran first and turned the skip into an ERROR."""
    if item.get_closest_marker("needs_helm") is not None:
        from _helm_gate import skip_or_fail_without_helm
        skip_or_fail_without_helm()


@pytest.fixture
def amtool_required():
    """A test whose verdict comes from Alertmanager's own ``amtool`` (#2293).

    No ``amtool`` on PATH → skip, EXCEPT under ``VIBE_REQUIRE_AMTOOL=1`` (the
    CI Python Tests jobs, which install it): there a missing binary means the
    install step regressed, so the test FAILS instead of turning into a quiet
    skip — same fail-closed pattern as ``VIBE_REQUIRE_VECTOR``. Use it as
    ``pytest.mark.usefixtures("amtool_required")``.
    """
    if shutil.which("amtool") is None:
        if os.environ.get("VIBE_REQUIRE_AMTOOL") == "1":
            pytest.fail("VIBE_REQUIRE_AMTOOL=1 but `amtool` is not on PATH — "
                        "the CI 'Install amtool' step is missing or broke")
        pytest.skip("amtool not on PATH")


# ── Subprocess coverage (TRK-379) ────────────────────────────────────
#
# Much of this suite drives tools as `subprocess.run([sys.executable, tool,
# ...])`. Those children are invisible to coverage by default, so a module
# reached ONLY that way reports exactly like a module no test reaches at all:
# "could not measure" and "measured, nothing wrong" become the same reading.
#
# The mechanism is coverage's own `a1_coverage.pth`, which every interpreter
# runs at startup: it calls `coverage.process_startup()` when
# COVERAGE_PROCESS_START is set. Exporting it in the parent is therefore
# enough -- a hand-written sitecustomize.py (what #1746 originally prescribed)
# is NOT needed and would be a second copy of a mechanism coverage ships.
#
# There is no alternative route: pytest-cov 7.x removed its own subprocess
# support entirely (the package no longer contains the string COV_CORE), so
# COVERAGE_PROCESS_START is the only thing that makes these children visible.
#
# The coverage context the child measurement is tagged with. ⛔ The tool that
# reads it (scripts/tools/dx/list_subprocess_only_modules.py) holds the same
# string; test_the_child_config_carries_the_context_the_tool_reads binds the two.
SUBPROCESS_CONTEXT = "subprocess"


# ⛔ The child config is DERIVED FROM THE PARENT's live Coverage config, not
# re-read from pyproject.toml. Three CodeRabbit findings on #1885 shared this
# one root cause, and all three were reproduced before this rewrite:
#
#   * data_file — pytest-cov builds its parent Coverage in an earlier hook, so
#     setting COVERAGE_FILE here cannot move the parent. Forcing the child to
#     REPO_ROOT/.coverage while the parent honoured an externally-set
#     COVERAGE_FILE left the children orphaned: measured with
#     `COVERAGE_FILE=<elsewhere> pytest --cov`, the parent wrote 1 file and
#     **31 child data files piled up in the repo root**, never combined. Every
#     subprocess measurement silently vanished — the exact shape this wiring
#     exists to abolish.
#   * source — `coverage_gap_analysis.py` runs pytest with a source-VALUED
#     `--cov=<paths>`, which overrides coverage's own source list. A child built
#     from pyproject.toml would then measure a wider scope than the parent, so
#     the two sides of the context comparison would not be the same population.
#   * --no-cov — pytest-cov still registers `_cov` and sets `_disabled` when
#     `--no-cov` is passed, so keying only on "is the plugin registered" exported
#     the child config against an explicit request not to measure.
#
# Deriving from the parent closes all three at once and deletes the second copy
# of the configuration rather than keeping it in step by hand. `serialize()`
# absolutises paths, so a child started in another cwd still writes beside the
# parent.
def pytest_addoption(parser):
    parser.addoption(
        "--shard",
        default=None,
        metavar="K/N",
        help="Run only the tests tests/_shard.py assigns to shard K of N "
             "(1-based). CI's python-tests-run matrix uses it.",
    )
    parser.addoption(
        "--shard-timings",
        default=None,
        metavar="FILE",
        help="With --shard: split whole test files by the {file: seconds} "
             "in FILE (longest first); an empty object means the nodeid "
             "hash. Unreadable FILE is a usage error (tests/_shard.py).",
    )
    parser.addoption(
        "--shard-timings-out",
        default=None,
        metavar="FILE",
        help="Write this run's {test file: seconds} (setup + call + "
             "teardown of every test) to FILE at the end of the session.",
    )


_SHARD_PLAN = pytest.StashKey[tuple]()      # (k, n, timings or None, timings sha256)
_SHARD_FOREIGN = pytest.StashKey[frozenset]()   # timed files other shards own
_SHARD_FINGERPRINT_KEY = pytest.StashKey[dict]()   # without xdist: this process's
_SHARD_FINGERPRINT = "vibe_shard_fingerprint"      # under xdist: the workeroutput key


def pytest_ignore_collect(collection_path, config):
    """Skip the timed files other shards own before importing them (#5085):
    collecting all of tests/ in each of a shard's xdist workers was 88-160 s
    per shard, for tests it then dropped. A file with no timing is collected
    everywhere and decided in ``pytest_collection_modifyitems``."""
    foreign = config.stash.get(_SHARD_FOREIGN, None)
    if not foreign:
        return None
    try:
        rel = collection_path.relative_to(config.rootpath).as_posix()
    except ValueError:
        return None
    return True if rel in foreign else None     # None: the other hooks decide


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Keep only this shard's tests when ``--shard=K/N`` is given.

    Before selecting, record what the split was computed FROM — the timings
    bytes and the set of collected files they do not name (#5052). The
    python-tests gate's merge refuses to combine shards whose fingerprints
    differ: tests would run twice or nowhere with every shard green. Nothing
    in this process can see that; only a comparison across the shards can.
    """
    plan = config.stash.get(_SHARD_PLAN, None)
    if plan is None:
        return
    from _shard import collection_fingerprint, file_of, select

    k, n, timings, timings_sha = plan
    untimed = (i.nodeid for i in items if file_of(i.nodeid) not in (timings or {}))
    fingerprint = {"untimed_files_sha256": collection_fingerprint(untimed),
                   "timings_sha256": timings_sha, "shards": n}
    if hasattr(config, "workeroutput"):     # an xdist worker: hand it to the controller
        config.workeroutput[_SHARD_FINGERPRINT] = fingerprint
    else:
        config.stash[_SHARD_FINGERPRINT_KEY] = fingerprint
    keep, drop = [], []
    for item, kept in zip(items, select((i.nodeid for i in items), k, n, timings)):
        (keep if kept else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    """Read --shard / --shard-timings once, before any worker starts, so a
    bad value is a usage error (rc 4) under xdist too — raised in a
    worker's collection it was an INTERNALERROR (rc 3). Then arm
    `--shard-timings-out` (#5052) in the controlling process only."""
    config = session.config
    spec = config.getoption("--shard")
    timings_path = config.getoption("--shard-timings")
    # `is None`, not falsiness: an explicit `--shard=` is a malformed spec and
    # must be a usage error, not a silent full run.
    if spec is None:
        if timings_path is not None:
            raise pytest.UsageError("--shard-timings needs --shard=K/N")
    else:
        import hashlib

        from _shard import assign_files, load_timings, parse_shard_spec

        try:
            k, n = parse_shard_spec(spec)
            if timings_path is None:
                timings, timings_sha = None, None
            else:
                timings = load_timings(Path(timings_path))
                timings_sha = hashlib.sha256(Path(timings_path).read_bytes()).hexdigest()
        except (ValueError, OSError) as exc:
            raise pytest.UsageError(str(exc)) from None
        config.stash[_SHARD_PLAN] = (k, n, timings, timings_sha)
        if timings:
            owner = assign_files(timings, timings, n)
            config.stash[_SHARD_FOREIGN] = frozenset(f for f in timings if owner[f] != k)
    timings_out = config.getoption("--shard-timings-out")
    if timings_out is not None and not hasattr(config, "workerinput"):
        config.pluginmanager.register(_FileTimings(Path(timings_out)), "vibe-file-timings")


class _FileTimings:
    """Sum each test file's setup + call + teardown seconds and write them,
    with this shard's number and fingerprint, as JSON at session end (#5052: the input
    of the next run's --shard-timings, and of the gate's cross-shard check).

    Registered only in the controlling process: under xdist the workers'
    reports reach the controller's ``pytest_runtest_logreport`` too, so a
    worker writing its own share would only race the controller for FILE.
    The fingerprint is computed where collection happens — in each xdist
    worker — and arrives through ``workeroutput``; workers that disagree
    are recorded as such, never as one of them.
    """

    def __init__(self, path: Path):
        self.path = path
        self.seconds: dict[str, float] = {}
        self.worker_fingerprints: list[dict] = []

    def pytest_runtest_logreport(self, report):
        from _shard import file_of

        f = file_of(report.nodeid)
        self.seconds[f] = self.seconds.get(f, 0.0) + float(report.duration or 0.0)

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        fp = getattr(node, "workeroutput", {}).get(_SHARD_FINGERPRINT)
        if fp is not None:
            self.worker_fingerprints.append(fp)

    def pytest_sessionfinish(self, session):
        import json

        local = session.config.stash.get(_SHARD_FINGERPRINT_KEY, None)
        seen = ([local] if local is not None else []) + self.worker_fingerprints
        distinct = {json.dumps(fp, sort_keys=True) for fp in seen}
        if len(distinct) == 1:
            fingerprint = seen[0]
        elif distinct:
            fingerprint = {"inconsistent": sorted(distinct)}
        else:
            fingerprint = None
        plan = session.config.stash.get(_SHARD_PLAN, None)
        doc = {"shard": plan[0] if plan else None,    # K; N is in the fingerprint
               "fingerprint": fingerprint,
               "seconds": {f: round(s, 3) for f, s in sorted(self.seconds.items())}}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def _real_crash_exit_code(request, monkeypatch):
    """`@pytest.mark.real_crash_exit_code`: no test crash code for this test
    (os.environ, so its children and the Popen shim see none either)."""
    if request.node.get_closest_marker(REAL_CRASH_MARKER) is not None:
        monkeypatch.delenv(TEST_CRASH_EXIT_CODE_ENV, raising=False)


def pytest_unconfigure(config):
    remove_session_go_binaries()


def pytest_configure(config):
    """Build the session's da-guard and the other Go readers, unless
    `VIBE_TEST_GO_BINARIES=skip` (tests/_go_binaries.py); move the crash code
    off 2 (tests/_crash_exit_code.py); make subprocess-invoked
    tools visible to coverage, when coverage is on."""
    provide_session_go_binaries()
    arm_test_crash_exit_code()
    plugin = config.pluginmanager.get_plugin("_cov")
    if plugin is None or getattr(plugin, "_disabled", False):
        return
    parent = getattr(getattr(plugin, "cov_controller", None), "cov", None)
    if parent is None:          # coverage plugin present but never started
        return

    from coverage.config import CoverageConfig

    # ⚠️ Copy via serialize/deserialize: mutating `parent.config` would change
    # what the PARENT measures. `deserialize` is a classmethod returning a new
    # config, not an in-place load.
    child = CoverageConfig.deserialize(parent.config.serialize())
    child.context = SUBPROCESS_CONTEXT
    os.environ["COVERAGE_PROCESS_CONFIG"] = child.serialize()
    os.environ.pop("COVERAGE_PROCESS_START", None)
