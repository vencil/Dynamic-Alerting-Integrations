"""The session's Go binaries (da-guard, da-crdecode, da-read), built once before any test runs.

tests/conftest.py's ``pytest_configure`` calls ``provide_session_go_binaries``
and its ``pytest_unconfigure`` calls ``remove_session_go_binaries``; the code
moved here from conftest unchanged. ⛔ The builds stay UP FRONT, not lazy: the
reason is the comment on ``_GO_BINARIES_ENV`` below, and two guards hold it
(tests/lint/test_workflow_pytest_declares_go_binaries.py,
tests/shared/test_session_go_binaries_opt_out.py).
"""
import os
import shutil
import tempfile

import pytest

from _go_build import go_build_argv

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_SESSION_DA_GUARD_ENV = "VIBE_TEST_DA_GUARD_BINARY"
_SESSION_DA_GUARD_DIR: "str | None" = None

#: A session that runs no test needing a Go binary declares it with
#: `VIBE_TEST_GO_BINARIES=skip`: nothing below is built and no `*_BINARY`
#: variable is set (one inherited from the environment is left alone). A test
#: that reads the session's binary then fails with the tool's "binary
#: missing" error; a few resolve one themselves (the `da_guard_binary`
#: fixture builds it, a tool may find one on PATH, a test may skip), so
#: `skip` is for jobs that run none of them. The builds are up front,
#: not lazy, on purpose: tests call these tools under short subprocess
#: timeouts and the generator calls da-guard under RLIMIT_DATA within a
#: judgement deadline, so a build inside the first call would fail them.
#: Cold-cache CI pays minutes for it, so every CI step that runs pytest
#: declares `build` or `skip` (tests/lint/test_workflow_pytest_declares_go_binaries.py;
#: behaviour: tests/shared/test_session_go_binaries_opt_out.py).
_GO_BINARIES_ENV = "VIBE_TEST_GO_BINARIES"


def _session_go_binaries_skipped() -> bool:
    value = os.environ.get(_GO_BINARIES_ENV, "")
    if value == "" and os.environ.get("GITHUB_ACTIONS") == "true":
        # In CI the choice is written down. The workflow lint sees the steps
        # that run pytest themselves; a pytest started by a script it cannot
        # see (the mutation pilot, the federation E2E driver) is caught here.
        raise pytest.UsageError(
            f"{_GO_BINARIES_ENV} is not set: in CI every pytest session declares "
            "'build' or 'skip' (step, job or workflow env)")
    if value in ("", "build"):
        return False
    if value == "skip":
        return True
    raise pytest.UsageError(
        f"{_GO_BINARIES_ENV}={value!r}: 'build' (or unset / empty) builds the Go "
        "binaries up front, 'skip' builds none for this session")


def _provide_session_da_guard() -> None:
    """ADR-203 步驟 4（#2906）：路由產生器與經它讀 conf.d 的工具（validate-config、
    policy-engine、explain-route、notification-tester、check_routing_profiles、產生器
    容器）都經 `da-guard parse-tree` 讀 conf.d，沒有 da-guard 就是結束碼 2。呼叫它們
    的測試遍布各處，還有在收集期（模組層）就讀 conf.d 的，fixture 管不到——所以在
    pytest_configure 從本 checkout 建一次，設進 `$DA_GUARD_BINARY`（子行程與 xdist
    worker 都繼承）。沒有 go 就不設：要它的測試照樣以 da-guard 缺失失敗，不 skip。
    要量「沒有 da-guard」的測試自己 `monkeypatch.delenv`。"""
    global _SESSION_DA_GUARD_DIR
    if _session_go_binaries_skipped():
        return
    built = os.environ.get(_SESSION_DA_GUARD_ENV, "")
    if built and os.path.isfile(built):  # an xdist worker: the controller built it
        os.environ["DA_GUARD_BINARY"] = built
        return
    import subprocess
    go = shutil.which("go")
    if go is None:
        return
    d = tempfile.mkdtemp(prefix="vibe-da-guard-")
    out = os.path.join(d, "da-guard")
    proc = subprocess.run(
        go_build_argv(os.path.join(REPO_ROOT, "components", "threshold-exporter", "app"),
                      "./cmd/da-guard", out),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=600)
    if proc.returncode != 0:
        shutil.rmtree(d, ignore_errors=True)
        return  # da_guard_binary fails with go's message where it is asked for
    # #3178: tests that run as root drop to `nobody` (`setpriv --reuid=65534`)
    # so a chmod-000 directory really is unreadable, and the tool they run
    # reaches this da-guard. `mkdtemp` makes the directory 0700 and `go build`
    # follows the umask, so `nobody` could not execute it and the child died
    # with PermissionError before reading conf.d. Open both to read + execute
    # for every uid — never write: in /tmp that would let another uid swap
    # the binary the whole session executes.
    os.chmod(d, 0o755)
    os.chmod(out, 0o755)
    _SESSION_DA_GUARD_DIR = d
    os.environ[_SESSION_DA_GUARD_ENV] = out
    os.environ["DA_GUARD_BINARY"] = out


#: #3206（ADR-203 §12）：conf.d 以外的檔案以消費者的讀法讀——Kubernetes manifest
#: 經 da-crdecode、Alertmanager 設定經 da-read。讀它們的工具（onboard_platform、
#: check_retire_drift）同樣遍布各處的測試在呼叫，理由與做法同 da-guard：
#: (binary 名, 環境變數, 給 xdist worker 的 session 變數, 模組目錄, go build 的套件)。
#: 清單與來源取自 `_lib_consumer_read.READER_BUILD_SOURCES`（唯一一份；da-guard
#: 由上面的 `_provide_session_da_guard` 另外處理），不在這裡另寫（#3343）。
def _consumer_binaries() -> "tuple[tuple[str, str, str, tuple[str, ...], str], ...]":
    from _lib_consumer_read import DA_GUARD_ENV, READER_BUILD_SOURCES
    return tuple(
        (name, env, "VIBE_TEST_" + env, tuple(module.split("/")), pkg)
        for env, (module, pkg, name) in READER_BUILD_SOURCES.items()
        if env != DA_GUARD_ENV)


_SESSION_CONSUMER_BINARIES = _consumer_binaries()
_SESSION_CONSUMER_DIRS: "list[str]" = []


def _provide_session_consumer_binaries() -> None:
    """da-crdecode 與 da-read，比照 `_provide_session_da_guard`：從本 checkout 建一次
    （經 scripts/ops/go_build.sh，與出貨同形：產生器的判定在 RLIMIT_DATA 下也跑它們，
    CGO_ENABLED=0 的理由見該腳本頂部）、
    設進環境變數（子行程與 xdist worker 繼承）；沒有 go 或建不起來就不設，要它的
    測試照樣以缺失失敗、不 skip。要量「沒有它」的測試自己 `monkeypatch.delenv`。"""
    if _session_go_binaries_skipped():
        return
    import subprocess
    go = shutil.which("go")
    for name, env, session_env, module, pkg in _SESSION_CONSUMER_BINARIES:
        built = os.environ.get(session_env, "")
        if built and os.path.isfile(built):  # an xdist worker
            os.environ[env] = built
            continue
        if go is None:
            continue
        d = tempfile.mkdtemp(prefix=f"vibe-{name}-")
        out = os.path.join(d, name)
        proc = subprocess.run(
            go_build_argv(os.path.join(REPO_ROOT, *module), pkg, out),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False, timeout=600)
        if proc.returncode != 0:
            shutil.rmtree(d, ignore_errors=True)
            continue  # the session fixtures fail with go's message where asked for
        # Same permissions reasoning as da-guard's (#3178).
        os.chmod(d, 0o755)
        os.chmod(out, 0o755)
        _SESSION_CONSUMER_DIRS.append(d)
        os.environ[session_env] = out
        os.environ[env] = out


def provide_session_go_binaries() -> None:
    """Build da-guard and the other Go readers for this session, unless
    ``VIBE_TEST_GO_BINARIES=skip``."""
    _provide_session_da_guard()
    _provide_session_consumer_binaries()


def remove_session_go_binaries() -> None:
    """Delete what `provide_session_go_binaries` built (tests/conftest.py's
    `pytest_unconfigure`)."""
    if _SESSION_DA_GUARD_DIR is not None:
        shutil.rmtree(_SESSION_DA_GUARD_DIR, ignore_errors=True)
    for d in _SESSION_CONSUMER_DIRS:
        shutil.rmtree(d, ignore_errors=True)
