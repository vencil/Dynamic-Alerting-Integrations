"""A crash is not a named rc 2 (#3092): the test session moves the crash exit code off 2.

tests/conftest.py's ``pytest_configure`` calls ``arm_test_crash_exit_code``
and its autouse ``_real_crash_exit_code`` fixture reads ``REAL_CRASH_MARKER``
(the fixture stays in conftest: an autouse fixture from a plugin is set up
before conftest's own, which moves the ``monkeypatch`` teardown after the cwd
guard's check). The code moved here from conftest unchanged;
tests/shared/test_crash_code_under_tests.py is its gate.
"""
import os

# ── A crash is not a named rc 2 (#3092) ──────────────────────────────
#
# A crash ends at rc 2 (#3090), like every named caller error, so a test that
# only checks `returncode == 2` stays green when the tool's own error handler
# is gone and it crashes instead. For the whole run the crash code is moved
# off 2: `_lib_exitcodes` and the da-tools entrypoint read
# DA_TEST_CRASH_EXIT_CODE at every crash and end there (production never
# sets it). Every child inherits it — and a child given its own `env=`
# gets it too, through the Popen shim below, unless that env names the
# variable itself.
#
# A test that pins the REAL crash code (2, or a tool's own) opts out with
# `@pytest.mark.real_crash_exit_code`: the variable is removed from
# os.environ for that test, and the shim then removes it from an explicit
# `env=` as well (a module-level `dict(os.environ)` copied it at import).
# Gate: tests/shared/test_crash_code_under_tests.py.
TEST_CRASH_EXIT_CODE_ENV = "DA_TEST_CRASH_EXIT_CODE"  # = _lib_exitcodes' (pinned)
TEST_CRASH_EXIT_CODE = "70"
REAL_CRASH_MARKER = "real_crash_exit_code"


def _with_test_crash_exit_code(env):
    """*env* as the child should get it — a new mapping when it changes, the
    caller's is never touched: plus DA_TEST_CRASH_EXIT_CODE from os.environ
    unless *env* names it; without it when the test opted out (os.environ
    has none)."""
    value = os.environ.get(TEST_CRASH_EXIT_CODE_ENV)
    as_bytes = any(isinstance(k, bytes) for k in env)
    key = TEST_CRASH_EXIT_CODE_ENV.encode() if as_bytes else TEST_CRASH_EXIT_CODE_ENV
    if value is None:
        if key not in env:
            return env
        return {k: v for k, v in env.items() if k != key}
    if key in env:
        return env
    out = dict(env)
    out[key] = value.encode() if as_bytes else value
    return out


# Popen(args, bufsize, executable, stdin, stdout, stderr, preexec_fn,
# close_fds, shell, cwd, env, ...): env's position, for a positional call.
_POPEN_ENV_INDEX = 10


def _install_popen_env_shim():
    """Wrap ``subprocess.Popen.__init__`` (once per process) so an explicit
    ``env=`` carries the test crash code. ``__init__``, not the name
    ``subprocess.Popen``: ``subprocess.run`` / ``check_output`` and a module
    that did ``from subprocess import Popen`` all end up there."""
    import functools
    import subprocess
    inner = subprocess.Popen.__init__
    if getattr(inner, "_da_test_crash_exit_code_shim", False):
        return

    @functools.wraps(inner)
    def __init__(self, *args, **kwargs):
        if kwargs.get("env") is not None:
            kwargs["env"] = _with_test_crash_exit_code(kwargs["env"])
        elif len(args) > _POPEN_ENV_INDEX and args[_POPEN_ENV_INDEX] is not None:
            args = (*args[:_POPEN_ENV_INDEX],
                    _with_test_crash_exit_code(args[_POPEN_ENV_INDEX]),
                    *args[_POPEN_ENV_INDEX + 1:])
        return inner(self, *args, **kwargs)

    __init__._da_test_crash_exit_code_shim = True
    subprocess.Popen.__init__ = __init__


def arm_test_crash_exit_code():
    """Move the session's crash code off 2 and install the Popen shim
    (tests/conftest.py's ``pytest_configure``)."""
    # The marker itself is registered in pyproject.toml with the others.
    os.environ[TEST_CRASH_EXIT_CODE_ENV] = TEST_CRASH_EXIT_CODE
    _install_popen_env_shim()
