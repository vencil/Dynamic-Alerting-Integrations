"""bench_e2e_run.sh on a fresh checkout: the synthetic fixture tree is absent.

Since #1443 nothing under `tests/e2e-bench/fixture/synthetic-v*/` is tracked,
so a fresh checkout (and every `bench-e2e-record.yaml` dispatch) starts with the
directory missing. Under `set -euo pipefail` a `find` on a missing path used to
fail the tenant-count pipeline and end the script right after its banner, rc 1,
with no message. These tests run the real script from a copied repo layout with
`python3` and `docker` stubs on PATH, so nothing touches the real tree or Docker.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ops" / "bench_e2e_run.sh"
# Resolved, never the bare name: on Windows a bare `bash` is WSL's
# (tests/shared/test_platform_fs.py).
_BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(_BASH is None, reason="bash is not on PATH")

# Records every call; for the fixture generator it also creates the --output
# tree the way the real generator does, so the script can go on to stage it.
_PYTHON_STUB = """#!/bin/sh
echo "$*" >> "$STUB_LOG"
case "$*" in
  *generate_tenant_fixture.py*)
    out=""; prev=""
    for a in "$@"; do
      if [ "$prev" = "--output" ]; then out="$a"; fi
      prev="$a"
    done
    mkdir -p "$out" && printf 'defaults:\\n  bench_trigger: 50\\n' > "$out/_defaults.yaml"
    printf 'tenants:\\n  t0: {}\\n' > "$out/t0.yaml"
    ;;
esac
exit 0
"""
# Docker fails, so the run stops at the first container step after staging.
_DOCKER_STUB = "#!/bin/sh\necho \"docker $*\" >> \"$STUB_LOG\"\nexit 1\n"


def _layout(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    root = tmp_path / "repo"
    (root / "scripts" / "ops").mkdir(parents=True)
    shutil.copy2(SCRIPT, root / "scripts" / "ops" / SCRIPT.name)
    (root / "tests" / "e2e-bench").mkdir(parents=True)
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in (("python3", _PYTHON_STUB), ("docker", _DOCKER_STUB)):
        (stubs / name).write_text(body, encoding="utf-8", newline="\n")
        (stubs / name).chmod(0o755)
    log = tmp_path / "calls.log"
    env = dict(os.environ, PATH=f"{stubs}{os.pathsep}{os.environ['PATH']}",
               STUB_LOG=str(log), COUNT="1", FIXTURE_TENANT_COUNT="1")
    return root, log, env


@pytest.mark.parametrize("kind", ["synthetic-v1", "synthetic-v2"])
def test_a_missing_fixture_tree_is_generated_not_a_silent_exit(tmp_path, kind):
    root, log, env = _layout(tmp_path)
    env["E2E_FIXTURE_KIND"] = kind
    fixture = root / "tests" / "e2e-bench" / "fixture" / kind / "conf.d"
    assert not fixture.exists()

    proc = subprocess.run([_BASH, str(root / "scripts" / "ops" / SCRIPT.name)],
                          env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    calls = log.read_text(encoding="utf-8") if log.exists() else ""

    assert "generate_tenant_fixture.py" in calls, (
        "the script never reached the fixture generator — on a fresh checkout "
        f"it stopped first (rc={proc.returncode}).\nstdout:\n{proc.stdout}\n"
        f"stderr:\n{proc.stderr}")
    assert "[bench-e2e] staging fixture into fixture/active/conf.d/" in proc.stdout
    assert (root / "tests" / "e2e-bench" / "fixture" / "active" / "conf.d"
            / "_defaults.yaml").is_file()


def test_an_existing_tree_with_tenants_is_reused_not_regenerated(tmp_path):
    """Control: the guard must not turn every run into a regeneration."""
    root, log, env = _layout(tmp_path)
    env["E2E_FIXTURE_KIND"] = "synthetic-v1"
    fixture = root / "tests" / "e2e-bench" / "fixture" / "synthetic-v1" / "conf.d"
    fixture.mkdir(parents=True)
    (fixture / "_defaults.yaml").write_text("defaults:\n  bench_trigger: 50\n",
                                            encoding="utf-8")
    (fixture / "t0.yaml").write_text("tenants:\n  t0: {}\n", encoding="utf-8")

    proc = subprocess.run([_BASH, str(root / "scripts" / "ops" / SCRIPT.name)],
                          env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    calls = log.read_text(encoding="utf-8") if log.exists() else ""

    assert "generate_tenant_fixture.py" not in calls, calls
    assert "[bench-e2e] staging fixture into fixture/active/conf.d/" in proc.stdout, (
        proc.returncode, proc.stdout, proc.stderr)


# ── service logs are saved before the teardown that deletes them (#5124) ──

_SERVICES = set(yaml.safe_load(
    (REPO / "tests" / "e2e-bench" / "docker-compose.yml").read_text(encoding="utf-8"))["services"])


def _docker_stub(up_rc: int, down_rc: int = 0) -> str:
    """`logs` answers only while the stack exists, as compose does after `down`."""
    return f"""#!/bin/sh
echo "docker $*" >> "$STUB_LOG"
case "$*" in
  "compose up"*) : > "$STUB_LOG.up"; exit {up_rc} ;;
  "compose down"*) rm -f "$STUB_LOG.up"; exit {down_rc} ;;
  "compose logs"*) [ -e "$STUB_LOG.up" ] && echo "log of $*"; exit 0 ;;
esac
exit 0
"""


@pytest.mark.parametrize(("up_rc", "down_rc", "rc"), [(0, 0, 0), (2, 0, 2), (0, 1, 1)])
def test_every_service_log_is_saved_before_the_teardown(tmp_path, up_rc, down_rc, rc):
    root, log, env = _layout(tmp_path)
    (tmp_path / "stubs" / "docker").write_text(_docker_stub(up_rc, down_rc), encoding="utf-8", newline="\n")

    proc = subprocess.run([_BASH, str(root / "scripts" / "ops" / SCRIPT.name)],
                          env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)

    assert proc.returncode == rc, (proc.stdout, proc.stderr)
    results = root / "tests" / "e2e-bench" / "bench-results"
    saved = {p.stem: p.read_text(encoding="utf-8") for p in results.glob("*.log")}
    assert set(saved) == _SERVICES
    assert all(f"log of compose logs --no-color {name}" in text for name, text in saved.items()), saved
    assert "docker compose down -v" in log.read_text(encoding="utf-8")


def test_save_logs_keeps_the_logs_of_a_stack_left_up(tmp_path):
    """The CI step for a cancelled job: it saves and tears nothing down."""
    root, log, env = _layout(tmp_path)
    (tmp_path / "stubs" / "docker").write_text(_docker_stub(0), encoding="utf-8", newline="\n")
    Path(f"{log}.up").touch()

    proc = subprocess.run([_BASH, str(root / "scripts" / "ops" / SCRIPT.name), "save-logs"],
                          env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)

    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    results = root / "tests" / "e2e-bench" / "bench-results"
    assert {p.stem for p in results.glob("*.log") if p.stat().st_size} == _SERVICES
    assert {line.split()[2] for line in log.read_text(encoding="utf-8").splitlines()} == {"logs"}


def test_save_logs_after_the_teardown_keeps_what_the_run_saved(tmp_path):
    """Cancelled during `down`: the CI step runs with containers already gone."""
    root, _log, env = _layout(tmp_path)
    (tmp_path / "stubs" / "docker").write_text(_docker_stub(0), encoding="utf-8", newline="\n")
    results = root / "tests" / "e2e-bench" / "bench-results"
    results.mkdir(parents=True)
    (results / "driver.log").write_text("saved before the teardown\n", encoding="utf-8")

    proc = subprocess.run([_BASH, str(root / "scripts" / "ops" / SCRIPT.name), "save-logs"],
                          env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)

    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert (results / "driver.log").read_text(encoding="utf-8") == "saved before the teardown\n"


def test_an_earlier_runs_logs_do_not_outlive_a_run_that_never_started_the_stack(tmp_path):
    root, _log, env = _layout(tmp_path)
    env["E2E_FIXTURE_KIND"] = "customer-anon"  # its fixture is absent: rc 1 before compose
    old = root / "tests" / "e2e-bench" / "bench-results" / "driver.log"
    old.parent.mkdir(parents=True)
    old.write_text("an earlier run\n", encoding="utf-8")

    proc = subprocess.run([_BASH, str(root / "scripts" / "ops" / SCRIPT.name)],
                          env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)

    assert proc.returncode == 1, (proc.stdout, proc.stderr)
    assert not old.exists()


def test_the_driver_container_is_given_every_variable_the_driver_reads():
    """A variable compose does not pass is read as unset, whatever the operator set."""
    driver = (REPO / "tests" / "e2e-bench" / "driver" / "driver.py").read_text(encoding="utf-8")
    read = set(re.findall(r'os\.environ(?:\.get\(|\[)\s*"([A-Z0-9_]+)"', driver))
    compose = yaml.safe_load(
        (REPO / "tests" / "e2e-bench" / "docker-compose.yml").read_text(encoding="utf-8"))
    assert read, "the pattern no longer matches how driver.py reads its environment"
    assert read - set(compose["services"]["driver"]["environment"]) == set()
