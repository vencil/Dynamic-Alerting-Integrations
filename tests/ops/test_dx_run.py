"""Tests for scripts/ops/dx_run.py — Dev Container exec wrapper."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO_ROOT / "scripts" / "ops" / "dx_run.py"


def _load():
    spec = importlib.util.spec_from_file_location("dx_run", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake_run_factory(docker_version_ok=True, ps_names=(), ps_a_names=(),
                     start_ok=True, exec_rc=0, cat_stdout=b"", cat_rc="0",
                     cat_out_returncode=0, cat_rc_returncode=0, detach_rc=0):
    """Build a side_effect callable for subprocess.run that mimics docker calls.

    Recognizes these command shapes:
      ['docker', 'version', ...]              -> rc=0 (or 1 if docker_version_ok=False)
      ['docker', 'ps', '--filter', ...]       -> stdout = ps_names joined by \n
      ['docker', 'ps', '-a', ...]             -> stdout = ps_a_names joined
      ['docker', 'start', <name>]             -> rc=0 (or 1)
      ['docker', 'exec', ..., 'bash', '-c', _]-> rc=exec_rc
      ['docker', 'exec', <name>, 'cat', path] -> stdout=cat_stdout (or rc text)
    """
    def fake(cmd, *args, **kwargs):
        out = MagicMock()
        out.returncode = 0
        out.stdout = ""
        out.stderr = ""
        if cmd[:2] == ["docker", "version"]:
            out.returncode = 0 if docker_version_ok else 1
            out.stdout = b"24.0.0" if kwargs.get("capture_output") else ""
            return out
        if cmd[:3] == ["docker", "ps", "-a"]:
            out.stdout = "\n".join(ps_a_names)
            return out
        if cmd[:2] == ["docker", "ps"]:
            out.stdout = "\n".join(ps_names)
            return out
        if cmd[:2] == ["docker", "start"]:
            out.returncode = 0 if start_ok else 1
            out.stderr = "" if start_ok else "no such container"
            return out
        if cmd[:3] == ["docker", "exec", "-d"]:
            out.returncode = detach_rc
            return out
        if cmd[:2] == ["docker", "exec"]:
            if "cat" in cmd and cmd[-1].endswith(".rc"):
                out.stdout = cat_rc
                out.returncode = cat_rc_returncode
                return out
            if "cat" in cmd:
                out.stdout = cat_stdout
                out.returncode = cat_out_returncode
                out.stderr = b"cat: no such file" if cat_out_returncode else b""
                return out
            out.returncode = exec_rc
            return out
        return out
    return fake


class TestStatus:
    def test_running_returns_0(self, capsys):
        mod = _load()
        with patch.object(
            mod.subprocess, "run",
            side_effect=_fake_run_factory(ps_names=("vibe-dev-container",),
                                          ps_a_names=("vibe-dev-container",)),
        ):
            assert mod.cmd_status() == 0
        assert "running" in capsys.readouterr().out

    def test_stopped_is_a_caller_error(self, capsys):  # #3577: was 3
        mod = _load()
        with patch.object(
            mod.subprocess, "run",
            side_effect=_fake_run_factory(
                ps_names=(),  # not running
                ps_a_names=("vibe-dev-container",),  # exists
            ),
        ):
            assert mod.cmd_status() == 2
        out = capsys.readouterr().out
        assert "stopped" in out
        assert "--up" in out

    def test_container_missing_returns_2(self, capsys):
        mod = _load()
        with patch.object(
            mod.subprocess, "run",
            side_effect=_fake_run_factory(ps_names=(), ps_a_names=()),
        ):
            assert mod.cmd_status() == 2
        assert "does not exist" in capsys.readouterr().out

    def test_docker_missing_is_a_caller_error(self, capsys):  # #3577: was 1
        mod = _load()
        with patch.object(
            mod.subprocess, "run",
            side_effect=_fake_run_factory(docker_version_ok=False),
        ):
            assert mod.cmd_status() == 2
        assert "not available" in capsys.readouterr().err


class TestUp:
    def test_already_running(self, capsys):
        mod = _load()
        with patch.object(
            mod.subprocess, "run",
            side_effect=_fake_run_factory(
                ps_names=("vibe-dev-container",),
                ps_a_names=("vibe-dev-container",),
            ),
        ):
            assert mod.cmd_up() == 0
        assert "already running" in capsys.readouterr().out

    def test_start_success(self, capsys):
        mod = _load()
        with patch.object(
            mod.subprocess, "run",
            side_effect=_fake_run_factory(
                ps_names=(),  # not running
                ps_a_names=("vibe-dev-container",),
                start_ok=True,
            ),
        ), patch.object(mod.time, "sleep"):  # skip sleep
            assert mod.cmd_up() == 0
        assert "started" in capsys.readouterr().out


class TestRun:
    def test_no_cmd_returns_2(self, capsys):
        mod = _load()
        assert mod.cmd_run([]) == 2
        assert "no command" in capsys.readouterr().err

    def test_container_not_running_returns_3(self, capsys):
        mod = _load()
        with patch.object(
            mod.subprocess, "run",
            side_effect=_fake_run_factory(
                ps_names=(), ps_a_names=("vibe-dev-container",)
            ),
        ):
            assert mod.cmd_run(["pytest"]) == 2
        assert "--up" in capsys.readouterr().err

    def test_happy_path_invokes_bash_c_with_redirect(self, capsys):
        mod = _load()
        cat_payload = b"all tests passed\n"
        fake = _fake_run_factory(
            ps_names=("vibe-dev-container",),
            ps_a_names=("vibe-dev-container",),
            exec_rc=0,
            cat_stdout=cat_payload,
            cat_rc="0",
        )
        with patch.object(mod.subprocess, "run", side_effect=fake) as mock_run:
            rc = mod.cmd_run(["pytest", "tests/"])
        assert rc == 0
        # Find the main exec call (not cat, not ps, not version)
        exec_calls = [
            c for c in mock_run.call_args_list
            if (len(c.args) > 0 and isinstance(c.args[0], list)
                and c.args[0][:2] == ["docker", "exec"]
                and "bash" in c.args[0] and "cat" not in c.args[0])
        ]
        assert exec_calls, "no docker exec bash -c call found"
        inner = exec_calls[0].args[0][-1]  # the bash -c command string
        assert "pytest tests/" in inner
        assert "> /workspaces/vibe-k8s-lab/_dx_out.txt 2>&1" in inner

    def test_propagates_container_exit_code(self):
        mod = _load()
        fake = _fake_run_factory(
            ps_names=("vibe-dev-container",),
            ps_a_names=("vibe-dev-container",),
            exec_rc=0,
            cat_stdout=b"test failed\n",
            cat_rc="1",  # the user command returned 1
        )
        with patch.object(mod.subprocess, "run", side_effect=fake):
            rc = mod.cmd_run(["pytest"])
        assert rc == 1

    @pytest.mark.parametrize("cat_rc", ["", "  ", "garbage"])
    def test_an_unreadable_exit_status_is_no_verdict(self, capsys, cat_rc):
        """#3609: the wrapped command's code could not be read back — no
        verdict, the contract's 2, never a success (it was 0)."""
        mod = _load()
        fake = _fake_run_factory(
            ps_names=("vibe-dev-container",),
            ps_a_names=("vibe-dev-container",),
            exec_rc=0,
            cat_stdout=b"output\n",
            cat_rc=cat_rc,
        )
        with patch.object(mod.subprocess, "run", side_effect=fake):
            rc = mod.cmd_run(["pytest"])
        assert rc == 2
        assert "could not read the command's exit status back" in capsys.readouterr().err

    def test_a_failed_status_read_is_no_verdict_even_if_it_printed_0(self, capsys):
        """The `.rc` read failing while its stdout says 0 must not be read as
        the command's 0 (#3609; review on #3626)."""
        mod = _load()
        fake = _fake_run_factory(
            ps_names=("vibe-dev-container",), ps_a_names=("vibe-dev-container",),
            cat_stdout=b"output\n", cat_rc="0", cat_rc_returncode=1)
        with patch.object(mod.subprocess, "run", side_effect=fake):
            assert mod.cmd_run(["pytest"]) == 2

    def test_lost_output_is_the_wrappers_failure(self, capsys):
        """The command ran but its output could not be read back: the caller
        did not get what it asked for — 2, whatever the command's own code."""
        mod = _load()
        fake = _fake_run_factory(
            ps_names=("vibe-dev-container",), ps_a_names=("vibe-dev-container",),
            cat_rc="0", cat_out_returncode=1)
        with patch.object(mod.subprocess, "run", side_effect=fake):
            assert mod.cmd_run(["pytest"]) == 2
        assert "could not read the command's output back" in capsys.readouterr().err

    def test_a_detach_that_did_not_start_is_the_wrappers_failure(self, capsys):
        mod = _load()
        fake = _fake_run_factory(
            ps_names=("vibe-dev-container",), ps_a_names=("vibe-dev-container",),
            detach_rc=1)
        with patch.object(mod.subprocess, "run", side_effect=fake):
            assert mod.cmd_run(["long_task.sh"], detach=True) == 2
        assert "docker exec -d failed" in capsys.readouterr().err

    def test_detach_uses_docker_exec_dash_d(self):
        mod = _load()
        fake = _fake_run_factory(
            ps_names=("vibe-dev-container",),
            ps_a_names=("vibe-dev-container",),
        )
        with patch.object(mod.subprocess, "run", side_effect=fake) as mock_run:
            rc = mod.cmd_run(["long_task.sh"], detach=True)
        assert rc == 0
        detach_calls = [
            c for c in mock_run.call_args_list
            if (len(c.args) > 0 and isinstance(c.args[0], list)
                and c.args[0][:3] == ["docker", "exec", "-d"])
        ]
        assert detach_calls, "no docker exec -d call found"
        inner = detach_calls[0].args[0][-1]
        assert "exec > /workspaces/vibe-k8s-lab/_dx_out.txt 2>&1" in inner


class TestCLI:
    def test_help(self):
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        assert result.returncode == 0
        assert "--status" in result.stdout
        assert "--up" in result.stdout

    def test_status_flag_parses(self, tmp_path):
        """Smoke test: --status must parse even without docker.

        Hermetic: the child's PATH is one empty directory, so `docker` cannot
        be found and no daemon is ever asked. Run against the machine's real
        docker, this test waited on `docker version` / `docker ps` (up to 70s
        inside the tool) behind a 15s timeout, and had to accept any rc. The
        rc for each real docker state is pinned by TestStatus with mocks.
        """
        empty = tmp_path / "no-docker-here"
        empty.mkdir()
        env = dict(os.environ)
        # Windows spells it `Path`; drop every casing before setting ours.
        for key in [k for k in env if k.upper() == "PATH"]:
            del env[key]
        env["PATH"] = str(empty)
        # cwd too: Windows looks for a bare `docker` in the working directory
        # (and in the interpreter's and the system directories, which a test
        # cannot empty) before it looks at PATH.
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), "--status"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, env=env, cwd=empty,
        )
        assert result.returncode == 2, result.stderr
        assert "docker: not available on PATH" in result.stderr
        assert "Traceback" not in result.stderr


class TestEnvOverride:
    def test_container_name_from_env(self, monkeypatch):
        mod = _load()
        monkeypatch.setenv("DX_CONTAINER", "custom-dev")
        assert mod._container() == "custom-dev"

    def test_workspace_from_env(self, monkeypatch):
        mod = _load()
        monkeypatch.setenv("DX_WORKSPACE", "/elsewhere/ws")
        assert mod._workspace() == "/elsewhere/ws"


class TestDepDoctor:
    """Live dependency doctor (#1254 follow-up).

    check_devcontainer_dep_parity.py proves only the DECLARATION.
    postCreateCommand never re-runs on an existing container, so a stale
    container silently reports greener-than-CI results — a clean rebuild moved
    the packages from root to vscode and `make dc-test` died with
    `ModuleNotFoundError: No module named 'yaml'` while every gate stayed
    green. These tests pin what matters: it BLOCKS on a real gap, it is
    skippable, and it degrades to a no-op rather than breaking dx-run.
    """

    @pytest.fixture(autouse=True)
    def _hermetic_skip_env(self, monkeypatch):
        """Clear the doctor's bypass env for EVERY test in this class.

        Without this, a developer or CI runner that exports
        `VIBE_SKIP_DC_DOCTOR=1` turns the doctor into an early `return 0` and
        these tests stop testing anything —
        `test_stamp_short_circuits_second_run` in particular would pass
        VACUOUSLY, with zero subprocess calls, which is precisely the
        silent-green failure mode this whole change exists to prevent
        (verified: with the var exported it passed while asserting nothing).
        Autouse rather than per-test `delenv` so tests added later inherit the
        guarantee instead of re-introducing the hole.
        Tests that need the bypass ON set it themselves afterwards.
        """
        monkeypatch.delenv(_load().DOCTOR_SKIP_ENV, raising=False)

    def test_declared_packages_parses_real_devcontainer(self):
        """SoT check: the expected set is PARSED, never hand-listed here."""
        mod = _load()
        pkgs = mod._declared_packages()
        assert pkgs, "should parse the repo's real devcontainer.json"
        # Spot-check the ones whose absence silently skipped 28 tests (#1254).
        assert {"hypothesis", "pytest", "pyyaml"} <= pkgs

    def test_probe_exits_nonzero_and_names_missing_packages(self):
        """The in-container probe must FAIL loudly on an absent package."""
        mod = _load()
        src = mod._doctor_probe_src(["pytest", "definitely-not-installed-xyz"])
        r = subprocess.run(
            [sys.executable, "-c", src],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        assert r.returncode == 1
        assert "MISSING=definitely-not-installed-xyz" in r.stdout

    def test_probe_exits_zero_when_all_present(self):
        mod = _load()
        src = mod._doctor_probe_src(["pytest"])
        r = subprocess.run(
            [sys.executable, "-c", src],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        assert r.returncode == 0
        assert r.stdout.strip() == "MISSING="

    def test_skip_env_makes_doctor_a_noop(self, monkeypatch):
        mod = _load()
        monkeypatch.setenv(mod.DOCTOR_SKIP_ENV, "1")
        with patch("subprocess.run", side_effect=AssertionError("must not exec")):
            assert mod._run_dep_doctor("c", "/ws") == 0

    def test_missing_packages_block_the_run_with_rc4(self, capsys):
        """A stale container must NOT be allowed to produce a green result."""
        mod = _load()
        missing_line = "MISSING=hypothesis,pyyaml"

        def fake(cmd, *a, **kw):
            out = MagicMock()
            out.returncode = 0
            out.stdout = ""
            out.stderr = ""
            if cmd[:2] == ["docker", "exec"] and "test" in cmd:
                out.returncode = 1        # no stamp yet
            elif cmd[:2] == ["docker", "exec"] and "python3" in cmd:
                out.returncode = 1        # probe reports a gap
                out.stdout = missing_line
            return out

        with patch("subprocess.run", side_effect=fake):
            rc = mod._run_dep_doctor("c", "/ws")
        assert rc == 2  # #3577: was 4
        err = capsys.readouterr().err
        assert "hypothesis,pyyaml" in err
        assert "rebuild" in err.lower()

    def test_stamp_short_circuits_second_run(self):
        """Once verified, it must not re-probe (keeps the common path cheap)."""
        mod = _load()
        calls = []

        def fake(cmd, *a, **kw):
            calls.append(cmd)
            out = MagicMock()
            out.returncode = 0            # stamp present
            out.stdout = ""
            return out

        with patch("subprocess.run", side_effect=fake):
            assert mod._run_dep_doctor("c", "/ws") == 0
        assert not any("python3" in c for c in calls), "should not run the probe"

    def test_unparseable_declaration_degrades_to_noop(self):
        """dx-run must keep working from a checkout where parsing fails.

        Deliberate fail-OPEN: the parity lint fails CLOSED on the same inputs
        in CI, so this is a convenience tripwire, not the enforcement point.
        """
        mod = _load()
        with patch.object(mod, "_declared_packages", return_value=None):
            with patch("subprocess.run",
                       side_effect=AssertionError("must not exec")):
                assert mod._run_dep_doctor("c", "/ws") == 0


# ── devcontainer.json is the one source of the name and the folder (#5021 PR-4)


def test_settings_come_from_devcontainer_json():
    mod = _load()
    name, ws = mod.devcontainer_settings()
    assert (name, ws) == ("vibe-dev-container", "/workspaces/vibe-k8s-lab")


def test_workspace_mount_targets_the_workspace_folder():
    """Without workspaceMount the folder is /workspaces/<host clone name>, so
    `workspaceFolder` would name a path that only exists on some machines."""
    mod = _load()
    _name, ws = mod.devcontainer_settings()  # also puts the lint dir on sys.path
    import check_devcontainer_dep_parity as parity  # noqa: PLC0415
    data = parity.load_devcontainer(mod.DEVCONTAINER_JSON)
    mount = dict(kv.split("=", 1) for kv in data["workspaceMount"].split(","))
    assert mount.get("target") == ws, (mount, ws)


@pytest.mark.parametrize("text,match", [
    ('{"runArgs": ["--privileged"], "workspaceFolder": "/w"}', "--name"),
    ('{"runArgs": ["--name", "a", "--name", "b"], "workspaceFolder": "/w"}', "--name"),
    ('{"runArgs": ["--name", "a"]}', "workspaceFolder"),
    ('{"runArgs": ["--name", "a"], "workspaceFolder": "w"}', "workspaceFolder"),
    ("not json", "cannot parse"),
])
def test_settings_fail_closed(tmp_path, text, match):
    mod = _load()
    p = tmp_path / "devcontainer.json"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(mod.DevcontainerError, match=match):
        mod.devcontainer_settings(p)


def test_env_overrides_devcontainer(monkeypatch):
    mod = _load()
    monkeypatch.setenv("DX_CONTAINER", "other")
    monkeypatch.setenv("DX_WORKSPACE", "/elsewhere")
    assert (mod._container(), mod._workspace()) == ("other", "/elsewhere")


#: Files that may spell the literals, each with why. Everything else under
#: _LITERAL_SCOPE reads devcontainer.json (through dx_run.py) instead.
_LITERAL_ALLOWED = {
    ".devcontainer/devcontainer.json": "the source",
    "scripts/tools/lint/check_repo_name.py":
        "exempts the container path from the wrong-repo-name lint (a path shape, not a use)",
    "scripts/session-guards/preflight_bash.py":
        "recognises a `sed -i` target on the container mount by its path shape (#5022 owns it)",
}
_LITERAL_SCOPE = ("scripts/", "components/", ".github/", ".devcontainer/", "try-local/", "helm/")


def literal_restatements(files: dict[str, str]) -> list[str]:
    """`path:line` for every copy of the name or folder outside the allowlist. PURE."""
    mod = _load()
    name, ws = mod.devcontainer_settings()
    out = []
    for rel, text in sorted(files.items()):
        if rel in _LITERAL_ALLOWED or rel.endswith(".md"):
            continue
        if not (rel == "Makefile" or rel.endswith(".mk") or rel.startswith(_LITERAL_SCOPE)):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if ws in line or name in line:
                out.append(f"{rel}:{n}: {line.strip()}")
    return out


def test_no_copy_of_the_container_name_or_workspace_folder():
    """The literals used to live in dx_run.py's defaults, the Makefile's
    contract-test and comments that had drifted from both. Docs (*.md) and
    tests may show them; code reads devcontainer.json."""
    sys.path.insert(0, str(_REPO_ROOT / "tests"))
    from _tree import repo_files  # noqa: PLC0415  (tracked AND new untracked files)

    files = {}
    for p in repo_files():
        rel = p.relative_to(_REPO_ROOT).as_posix()
        if not p.is_symlink():
            try:
                files[rel] = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
    assert "Makefile" in files and "scripts/ops/dx_run.py" in files, "population empty"
    found = literal_restatements(files)
    assert not found, ("the dev container's name / workspace folder restated — read "
                       "them through scripts/ops/dx_run.py (devcontainer.json):\n  "
                       + "\n  ".join(found))
    stale = [rel for rel in _LITERAL_ALLOWED if rel not in files]
    assert not stale, f"allowlist names files that are gone: {stale}"


def test_literal_guard_sees_a_planted_copy():
    planted = {"Makefile": "x:\n\tdocker exec vibe-dev-container true\n",
               "scripts/ops/a.sh": "cd /workspaces/vibe-k8s-lab\n",
               "docs/a.md": "cd /workspaces/vibe-k8s-lab\n",
               "tests/a.py": "'vibe-dev-container'\n"}
    assert [f.split(":")[0] for f in literal_restatements(planted)] == ["Makefile", "scripts/ops/a.sh"]


def test_settings_are_read_without_pyyaml(tmp_path):
    """dx_run runs on the host, where pyyaml may be missing: reading
    devcontainer.json (plain JSONC) must not import it (#5021 PR-4 review)."""
    (tmp_path / "yaml.py").write_text('raise ImportError("no yaml (simulated)")\n', encoding="utf-8")
    code = ("import importlib.util, sys; "
            f"spec = importlib.util.spec_from_file_location('dx_run', {str(_SCRIPT)!r}); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
            "print(m.devcontainer_settings())")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          encoding="utf-8", timeout=60,
                          env={**os.environ, "PYTHONPATH": str(tmp_path)}, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "vibe-dev-container" in proc.stdout, proc.stdout


@pytest.mark.parametrize("folder,want", [("/", "/"), ("/w/", "/w"), ("/w", "/w")])
def test_workspace_root_stays_root(tmp_path, folder, want):
    """`rstrip("/")` alone turns `/` into "" — passed to `docker exec -w` as nothing."""
    mod = _load()
    p = tmp_path / "devcontainer.json"
    p.write_text('{"runArgs": ["--name", "a"], "workspaceFolder": "%s"}' % folder, encoding="utf-8")
    assert mod.devcontainer_workspace(p) == want


@pytest.mark.parametrize("env,text,call,want", [
    # DX_WORKSPACE set: the name is still read, a missing workspaceFolder is not.
    ({"DX_WORKSPACE": "/x"}, '{"runArgs": ["--name", "a"]}', "_container", "a"),
    ({"DX_WORKSPACE": "/x"}, '{"runArgs": ["--name", "a"]}', "_workspace", "/x"),
    # DX_CONTAINER set: a missing --name does not block the workspace.
    ({"DX_CONTAINER": "c"}, '{"workspaceFolder": "/w"}', "_workspace", "/w"),
    ({"DX_CONTAINER": "c"}, '{"workspaceFolder": "/w"}', "_container", "c"),
])
def test_an_override_stands_in_for_its_own_field_only(tmp_path, monkeypatch, env, text, call, want):
    mod = _load()
    p = tmp_path / "devcontainer.json"
    p.write_text(text, encoding="utf-8")
    monkeypatch.setattr(mod, "DEVCONTAINER_JSON", p)
    for k in ("DX_CONTAINER", "DX_WORKSPACE"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert getattr(mod, call)() == want


def test_jsonc_comments_outside_strings_are_dropped(tmp_path):
    """Dev Container tooling reads JSONC: a comment after a value, a block
    comment, and a `//` inside a string value must all be handled."""
    mod = _load()
    p = tmp_path / "devcontainer.json"
    p.write_text(
        '{\n'
        '  // whole-line comment\n'
        '  "runArgs": ["--name", "a"], // trailing comment\n'
        '  /* block\n     comment */ "workspaceFolder": "/w", /* inline */\n'
        '  "image": "https://example.invalid/x//y"\n'
        '}\n', encoding="utf-8")
    assert mod.devcontainer_settings(p) == ("a", "/w")
    import check_devcontainer_dep_parity as parity  # noqa: PLC0415  (on sys.path via _load)
    assert parity.load_devcontainer(p)["image"] == "https://example.invalid/x//y"


@pytest.mark.parametrize("raw", [
    pytest.param(b'{"runArgs": true, "workspaceFolder": "/w"}', id="runArgs-not-a-list"),
    pytest.param(b'{"runArgs": ["--name", 3], "workspaceFolder": "/w"}', id="runArgs-not-strings"),
    pytest.param(b'{"runArgs": ["--name", "a"], "workspaceFolder": "/w"}/*', id="unterminated-comment"),
    pytest.param(b'{"runArgs": ["--name", "\xff"], "workspaceFolder": "/w"}', id="not-utf-8"),
])
def test_a_malformed_devcontainer_is_a_devcontainer_error(tmp_path, raw):
    """Each of these used to escape as a traceback (or, for the unterminated
    comment, be accepted); main() only turns DevcontainerError into EXIT_ENV
    with the override hint (#5036 review)."""
    mod = _load()
    p = tmp_path / "devcontainer.json"
    p.write_bytes(raw)
    with pytest.raises(mod.DevcontainerError):
        mod.devcontainer_settings(p)


def test_an_unreadable_devcontainer_is_a_devcontainer_error(tmp_path):
    mod = _load()
    p = tmp_path / "devcontainer.json"
    p.write_text("{}", encoding="utf-8")
    with patch.object(Path, "read_text", side_effect=PermissionError("denied")):
        with pytest.raises(mod.DevcontainerError):
            mod.devcontainer_settings(p)
