"""First lines are taken without `| head` where pipefail is on (#4897).

Under `set -o pipefail` a pipeline `writer | head -N` fails with rc 141
whenever the writer is still writing after head has read enough and exited:
the next write is a SIGPIPE. bash's built-in printf writes once per line, so
`printf … | head -n1` lost that race now and then (#4889, fixed in
bench-workload-effect by #4894). Whether another writer can lose it depends on
how often it calls write(2), which these tools do not promise; the sites below
therefore take their first line without a pipe into head at all.

The race cannot be forced, so each test does what #4894's did: it puts a
`head` on PATH that always exits 141 and runs the real script or step with
stubs for everything else. A site that still pipes into head fails the run
(or, where errexit is off, loses the value), and the stub's call log shows it.

Paths are spelled out in full, one literal each: verify_diff.py maps a changed
file to the tests that cover it by scanning test sources for repo paths.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _workflow_steps import effective_shell, run_step

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

INSTALL_TRIVY = ROOT / ".devcontainer/install-trivy.sh"
INSTALL_VECTOR = ROOT / ".devcontainer/install-vector.sh"
INSTALL_PROMTOOL = ROOT / ".devcontainer/install-promtool.sh"
DOCS_CI = ROOT / ".github/workflows/docs-ci.yaml"
BENCH_ATTRIB = ROOT / ".github/workflows/bench-attrib-main.yaml"
FORGE_E2E = ROOT / "scripts/ops/forge_e2e_run.sh"
OAUTH2_IMAGE_TEST = ROOT / "tests/oauth2-proxy/image_config_test.sh"
OAUTH2_GOMOD = ROOT / "tests/oauth2-proxy/go.mod"
AM_DEPLOYMENT = ROOT / "k8s/03-monitoring/deployment-alertmanager.yaml"

_HEAD_141 = "exit 141\n"


class _Bin:
    """A PATH directory of stubs that log their argv to calls.log."""

    def __init__(self, tmp: Path) -> None:
        self.dir = tmp / "bin"
        self.dir.mkdir()
        self.log = tmp / "calls.log"
        self.log.touch()
        self.add("head", _HEAD_141)

    def add(self, tool: str, body: str) -> None:
        stub = self.dir / tool
        stub.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "{tool} $*" >> "{self.log}"\n' + body,
            encoding="utf-8",
        )
        stub.chmod(0o755)

    def env(self, **extra: str) -> dict:
        env = dict(os.environ)
        env["PATH"] = f"{self.dir}{os.pathsep}{env['PATH']}"
        env.update(extra)
        return env

    def calls(self) -> str:
        return self.log.read_text(encoding="utf-8")


def _run(argv: list[str], bins: _Bin, cwd: Path, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(argv, cwd=cwd, env=bins.env(**env), capture_output=True,
                          text=True, encoding="utf-8", timeout=60)


def _run_workflow_step(workflow: Path, job: str, name: str, bins: _Bin, cwd: Path,
                       **env: str) -> subprocess.CompletedProcess:
    """The step's whole `run:` under its effective `shell:` (tests/_workflow_steps.py),
    with the stubs of `bins` first on PATH."""
    doc = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    steps = [s for s in doc["jobs"][job]["steps"] if s.get("name") == name]
    assert len(steps) == 1, f"expected one step {name!r} in {workflow.name}:{job}"
    step = steps[0]
    return run_step(step["run"], effective_shell(doc, doc["jobs"][job], step),
                    bins.dir.parent, bins.env(**env), cwd=cwd)


def _assert_no_head(proc: subprocess.CompletedProcess, bins: _Bin) -> None:
    assert proc.returncode == 0, f"rc={proc.returncode}\n{proc.stdout}\n{proc.stderr}\n{bins.calls()}"
    assert not re.search(r"^(head|grep) ", bins.calls(), re.M), bins.calls()


# ── .devcontainer installers ─────────────────────────────────────────


def _installer_bins(tmp: Path, tool: str, version_out: str) -> _Bin:
    bins = _Bin(tmp)
    # The installers use grep only to test an installed version, where
    # grep -q exits at its first match exactly like head: the same stub.
    bins.add("grep", _HEAD_141)
    # curl writes the -o target; the digest check, extraction and the sudo
    # install are no-ops. The tool itself answers --version over two lines.
    bins.add("curl", 'while [ $# -gt 0 ]; do [ "$1" = -o ] && : > "$2"; shift; done\n')
    bins.add("sha256sum", "cat >/dev/null; exit 0\n")
    bins.add("tar", "exit 0\n")
    bins.add("sudo", "exit 0\n")
    bins.add("uname", 'echo x86_64\n')
    bins.add(tool, f"printf '%s\\n' {version_out}\n")
    return bins


def test_install_trivy_prints_its_version_without_head(tmp_path: Path) -> None:
    bins = _installer_bins(tmp_path, "trivy", "'Version: 0.0.0-stub' 'Vulnerability DB:'")
    proc = _run([BASH, str(INSTALL_TRIVY)], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert proc.stdout.rstrip().splitlines()[-1] == "Version: 0.0.0-stub", proc.stdout


def _pin(script: Path, var: str) -> str:
    m = re.search(rf'^{var}="?([^"\s]+)', script.read_text(encoding="utf-8"), re.M)
    assert m, f"{script.name}: no {var}="
    return m.group(1)


def test_install_trivy_already_installed_check_without_grep(tmp_path: Path) -> None:
    pinned = _pin(INSTALL_TRIVY, "TRIVY_VERSION")
    bins = _installer_bins(tmp_path, "trivy", f"'Version: {pinned}' 'Vulnerability DB:'")
    proc = _run([BASH, str(INSTALL_TRIVY)], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert "already installed" in proc.stdout, proc.stdout
    assert "curl " not in bins.calls(), bins.calls()


def test_install_promtool_prints_its_version_without_head(tmp_path: Path) -> None:
    bins = _installer_bins(tmp_path, "promtool", "'promtool, version 0.0.0-stub' '  build user: x'")
    proc = _run([BASH, str(INSTALL_PROMTOOL)], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert proc.stdout.rstrip().splitlines()[-1] == "promtool, version 0.0.0-stub", proc.stdout


def test_install_promtool_already_installed_check_without_head(tmp_path: Path) -> None:
    pinned = _pin(INSTALL_PROMTOOL, "PROM_VERSION")
    bins = _installer_bins(tmp_path, "promtool", f"'promtool, version {pinned} (branch: x)' 'y'")
    proc = _run([BASH, str(INSTALL_PROMTOOL)], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert "already installed" in proc.stdout, proc.stdout
    assert "curl " not in bins.calls(), bins.calls()


def test_install_vector_prints_its_version_without_head(tmp_path: Path) -> None:
    bins = _installer_bins(tmp_path, "vector", "'vector 0.0.0-stub (x86_64)' 'second line'")
    proc = _run([BASH, str(INSTALL_VECTOR)], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert proc.stdout.rstrip().splitlines()[-1] == "vector 0.0.0-stub (x86_64)", proc.stdout


def test_install_vector_already_installed_check_without_head(tmp_path: Path) -> None:
    pinned = _pin(INSTALL_VECTOR, "VECTOR_VERSION")
    bins = _installer_bins(tmp_path, "vector", f"'vector {pinned} (x86_64)' 'second line'")
    proc = _run([BASH, str(INSTALL_VECTOR)], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert "already installed" in proc.stdout, proc.stdout
    assert "curl " not in bins.calls(), bins.calls()


# ── workflow steps ───────────────────────────────────────────────────


def test_docs_ci_tool_versions_without_head(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "k8s/03-monitoring").mkdir(parents=True)
    shutil.copy(AM_DEPLOYMENT, work / "k8s/03-monitoring/deployment-alertmanager.yaml")
    (work / "scripts/ops").mkdir(parents=True)
    (work / "scripts/ops/_verify_download.sh").write_text("exit 0\n", encoding="utf-8")
    bins = _Bin(tmp_path)
    bins.add("docker", 'case "$1" in create) echo cid ;; cp) : > "$3" ;; esac\n')
    bins.add("curl", 'while [ $# -gt 0 ]; do [ "$1" = -o ] && : > "$2"; shift; done\n')
    bins.add("tar", "exit 0\n")
    bins.add("sudo", "exit 0\n")
    bins.add("jq", "echo jq-stub\n")
    bins.add("yq", "echo yq-stub\n")
    bins.add("amtool", "printf '%s\\n' 'amtool, version 0.0.0-stub' '  build user: x'\n")
    bins.add("promtool", "printf '%s\\n' 'promtool, version 3.0.0-stub' '  build user: x'\n")
    proc = _run_workflow_step(DOCS_CI, "i4-runbook-smoke-test",
                              "Install amtool / promtool / yq", bins, work)
    _assert_no_head(proc, bins)
    tail = proc.stdout.rstrip().splitlines()[-2:]
    assert tail == ["amtool, version 0.0.0-stub", "promtool, version 3.0.0-stub"], proc.stdout


def _attrib_env(**over: str) -> dict:
    env = dict(REPO="o/r", HEAD_SHA="c" * 40, REGRESSION="false", INCONCLUSIVE="false",
               INCONCLUSIVE_REASON="", REGRESSIONS_LIST="", REGRESSION_BASIS="",
               UNREPLICATED="", ACCEPTED="", OVER_BOUND="", RUN_URL="u", SERVER_URL="s")
    env.update(over)
    return env


def test_bench_attrib_takes_the_first_open_issue_without_head(tmp_path: Path) -> None:
    """Two open issues carry the marker: the first is the one closed."""
    bins = _Bin(tmp_path)
    bins.add("gh", 'if [ "$1 $2" = "issue list" ]; then printf "%s\\n" 12 34; fi\n')
    proc = _run_workflow_step(BENCH_ATTRIB, "attrib",
                              "Manage attribution issue (open / update / auto-close)",
                              bins, tmp_path, **_attrib_env())
    _assert_no_head(proc, bins)
    assert re.search(r"^gh issue close 12 ", bins.calls(), re.M), bins.calls()
    assert "close 34" not in bins.calls(), bins.calls()


# ── scripts ──────────────────────────────────────────────────────────


def _function(script: Path, name: str) -> str:
    text = script.read_text(encoding="utf-8")
    m = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, re.M | re.S)
    assert m, f"{script.name}: no function {name}"
    return m.group(0)


def test_forge_mint_token_picks_the_token_without_head(tmp_path: Path) -> None:
    bins = _Bin(tmp_path)
    # rails runner noise, the token twice (CRLF), then more output.
    bins.add("docker", "printf 'warming up\\r\\nglpat-abc\\r\\nglpat-def\\r\\ntrailer\\r\\n'\n")
    bins.add("sleep", "exit 0\n")
    script = ("set -euo pipefail\nCONTAINER=c\n" + _function(FORGE_E2E, "mint_token")
              + 'dump_logs_and_die() { echo DIED; exit 1; }\n'
              + 'tok="$(mint_token api n)"\nprintf "TOKEN=[%s]\\n" "$tok"\n')
    proc = _run([BASH, "-c", script], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert "TOKEN=[glpat-abc]" in proc.stdout, proc.stdout


def test_forge_mint_token_retries_when_no_token_is_printed(tmp_path: Path) -> None:
    bins = _Bin(tmp_path)
    bins.add("docker", "echo not-yet\n")
    bins.add("sleep", "exit 0\n")
    script = ("set -euo pipefail\nCONTAINER=c\n" + _function(FORGE_E2E, "mint_token")
              + 'dump_logs_and_die() { echo DIED; exit 1; }\nmint_token api n\n')
    proc = _run([BASH, "-c", script], bins, tmp_path)
    assert proc.returncode == 1 and "DIED" in proc.stdout, proc.stdout + proc.stderr
    assert bins.calls().count("docker exec") == 5, bins.calls()


def test_oauth2_image_config_test_without_head(tmp_path: Path) -> None:
    want = re.search(r"github.com/oauth2-proxy/oauth2-proxy/v7 (v\S+)$",
                     OAUTH2_GOMOD.read_text(encoding="utf-8"), re.M)
    assert want, "go.mod: no oauth2-proxy require"
    variant = tmp_path / "render" / "github"
    variant.mkdir(parents=True)
    (variant / "image").write_text("quay.io/o/p:v@sha256:" + "0" * 64 + "\n", encoding="utf-8")
    (variant / "args.json").write_text('["--alpha-config=/etc/o/cfg.yaml"]', encoding="utf-8")
    (variant / "oauth2-proxy.yaml").write_text(
        "providers:\n- provider: github\n  clientSecretFile: /etc/o/secret\n", encoding="utf-8")
    bins = _Bin(tmp_path)
    bins.add("docker", f"""case "$1" in
  run) case " $* " in
         *" --version "*) printf '%s\\n' 'oauth2-proxy {want.group(1)} (built with go)' 'x' ;;
         *" -d "*) echo cid ;;
       esac ;;
  port) printf '%s\\n' '0.0.0.0:32768' '[::]:32768' ;;
esac
""")
    bins.add("curl", """for a in "$@"; do last="$a"; done
case "$last" in */api/v1/me) printf 401 ;; */ping) ;; */) printf 403 ;; esac
""")
    proc = _run([BASH, str(OAUTH2_IMAGE_TEST), str(tmp_path / "render")], bins, tmp_path)
    _assert_no_head(proc, bins)
    assert "checked 1 variant(s), started 1" in proc.stdout, proc.stdout
    assert re.search(r"^curl .*127\.0\.0\.1:32768/ping", bins.calls(), re.M), bins.calls()
