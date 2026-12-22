#!/usr/bin/env python3
"""dx_run.py — Dev Container exec wrapper for Windows MCP / PowerShell shells.

Motivation:
  docker exec's stdout is unreliable under PowerShell/MCP shells (the
  "docker exec stdout is empty" trap — see windows-mcp-playbook §核心原則).
  The only reliable pattern is:

      docker exec <c> bash -c "<cmd> > /workspaces/...<file> 2>&1"
      # then cat the file back

  This wrapper codifies that pattern so ad-hoc sessions don't forget to
  redirect. Every invocation goes through capture-to-file + tee-to-stdout.

Modes (default: --run):
  --run   <cmd...>   Default. Exec <cmd> in container, capture to
                     <workspace>/_dx_out.txt, tee to stdout,
                     return container exit code.
  --detach <cmd...>  `docker exec -d` for long-running ops. The wrapper
                     writes a small shell script that runs <cmd> with
                     `exec > file 2>&1` (required — `-d` drops stdout).
                     Prints the output file path; caller reads it later.
  --status           Print container name + running state.
  --up               Start container if stopped. Idempotent.


Container + workspace come from .devcontainer/devcontainer.json — the
`--name` in `runArgs` and `workspaceFolder` (#5021 PR-4: one source, not a
default restated here). Env overrides them:
  DX_CONTAINER   — the container name
  DX_WORKSPACE   — the workspace folder inside the container

Called from scripts/ops/dx-run.{sh,bat} and Makefile dc-* targets.
"""
from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# #3579: the run() exit (_lib_exitcodes, with _lib_compat) lives in scripts/tools/.
# Appended, so a copy beside this file (one directory holding all three) wins.
sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))

#: dx-run's own failures (no docker, the container not running, the doctor's
#: missing set, docker exec failing, an exit status that cannot be read back)
#: are the contract's caller error (scripts/tools/_lib_exitcodes.py; #3577,
#: #3611). `--run` passes the wrapped command's own code through (the
#: registry's PASSTHROUGH row), so a 2 there may be either: the `dx-run:` or
#: `docker:` line on stderr says which.
EXIT_ENV = 2

DEVCONTAINER_JSON = Path(__file__).resolve().parents[2] / ".devcontainer" / "devcontainer.json"
OUT_FILE = "_dx_out.txt"


class DevcontainerError(Exception):
    """devcontainer.json does not say what dx-run needs. Never a silent default."""


def _devcontainer(path: Path) -> dict:
    lint_dir = Path(__file__).resolve().parents[1] / "tools" / "lint"
    if str(lint_dir) not in sys.path:
        sys.path.insert(0, str(lint_dir))
    import check_devcontainer_dep_parity as parity  # noqa: PLC0415

    try:
        return parity.load_devcontainer(path)
    except parity.ParityError as exc:
        raise DevcontainerError(str(exc)) from exc


def devcontainer_container_name(path: Path = DEVCONTAINER_JSON) -> str:
    """The value after `--name` in devcontainer.json's `runArgs`. Required: a
    guessed default is how the literal used to live in three places (#5021 PR-4)."""
    args = _devcontainer(path).get("runArgs") or []
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise DevcontainerError(f"{path.name}: `runArgs` must be a list of strings, got {args!r}")
    names = [args[i + 1] for i, a in enumerate(args[:-1]) if a == "--name"]
    names += [a.split("=", 1)[1] for a in args if isinstance(a, str) and a.startswith("--name=")]
    if len(names) != 1 or not isinstance(names[0], str) or not names[0]:
        raise DevcontainerError(
            f"{path.name}: expected exactly one `--name <container>` in runArgs, got {names}")
    return names[0]


def devcontainer_workspace(path: Path = DEVCONTAINER_JSON) -> str:
    """devcontainer.json's `workspaceFolder`, absolute, without a trailing `/`
    (but `/` itself stays `/`)."""
    ws = _devcontainer(path).get("workspaceFolder")
    if not isinstance(ws, str) or not ws.startswith("/"):
        raise DevcontainerError(
            f"{path.name}: `workspaceFolder` must be an absolute path, got {ws!r}")
    return ws.rstrip("/") or "/"


def devcontainer_settings(path: Path = DEVCONTAINER_JSON) -> tuple[str, str]:
    """(container name, workspace folder) as devcontainer.json declares them."""
    return devcontainer_container_name(path), devcontainer_workspace(path)

# ── Live dependency doctor (#1254 follow-up) ─────────────────────────
#
# check_devcontainer_dep_parity.py proves the DECLARATION is right. It cannot
# prove the RUNNING container matches, because `postCreateCommand` only ever
# runs at container CREATE — an existing container silently keeps whatever it
# was built with. That gap is not theoretical: a clean rebuild moved the
# packages from root to vscode and `make dc-test` died with
# `ModuleNotFoundError: No module named 'yaml'` while every gate stayed green.
#
# So assert it live, for the user we are ABOUT TO exec as, and fail loudly
# with the rebuild instruction instead of letting the command produce a
# greener-than-CI result.
#
# The expected set is PARSED FROM the declaration (single SoT) rather than
# hand-listed here — a second hand-maintained list is exactly the drift #1254
# was about. Distribution names are checked via importlib.metadata, so no
# fragile dist-name → import-name mapping is needed (pyyaml → yaml etc.).
DOCTOR_SKIP_ENV = "VIBE_SKIP_DC_DOCTOR"
_DOCTOR_STAMP_DIR = "/tmp"  # nosec B108  # a path inside the dev container, tested with `docker exec test -f`


def _declared_packages() -> set[str] | None:
    """Parse the declared pip set from devcontainer.json. None if unavailable.

    Returns None (doctor degrades to a no-op) rather than raising: dx-run must
    keep working from a checkout where the lint module or the config moved.
    That is a deliberate fail-OPEN, and it is safe because the parity lint
    fails CLOSED on the same inputs in CI — this is a convenience tripwire,
    not the enforcement point.
    """
    repo_root = Path(__file__).resolve().parents[2]
    lint_dir = repo_root / "scripts" / "tools" / "lint"
    try:
        sys.path.insert(0, str(lint_dir))
        import check_devcontainer_dep_parity as parity  # noqa: PLC0415

        return parity.devcontainer_packages(
            repo_root / ".devcontainer" / "devcontainer.json"
        )
    except Exception:  # noqa: BLE001 - any failure → doctor is a no-op
        return None


def _doctor_probe_src(packages: list[str]) -> str:
    """Python source run INSIDE the container to verify the packages resolve."""
    return (
        "import importlib.metadata as m,sys\n"
        f"pkgs={sorted(packages)!r}\n"
        "bad=[]\n"
        "for p in pkgs:\n"
        "    try: m.version(p)\n"
        "    except Exception: bad.append(p)\n"
        "print('MISSING=' + ','.join(bad))\n"
        "sys.exit(1 if bad else 0)\n"
    )


def _run_dep_doctor(name: str, ws: str) -> int:
    """Verify the running container has the declared packages. 0 = ok."""
    if os.environ.get(DOCTOR_SKIP_ENV):
        return 0
    packages = _declared_packages()
    if not packages:
        return 0

    # Stamp keyed by the declaration itself: re-checks only when the declared
    # set changes, so the common path costs nothing after the first run.
    import hashlib  # noqa: PLC0415

    digest = hashlib.sha256(
        ",".join(sorted(packages)).encode("utf-8")
    ).hexdigest()[:16]
    stamp = f"{_DOCTOR_STAMP_DIR}/.vibe-dep-doctor-{digest}"
    seen = subprocess.run(
        ["docker", "exec", name, "test", "-f", stamp],
        capture_output=True, check=False, timeout=60,
    )
    if seen.returncode == 0:
        return 0

    probe = subprocess.run(
        ["docker", "exec", "-w", ws, name, "python3", "-c",
         _doctor_probe_src(sorted(packages))],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=120,
    )
    if probe.returncode == 0:
        subprocess.run(
            ["docker", "exec", name, "touch", stamp],
            capture_output=True, check=False, timeout=60,
        )
        return 0

    missing = ""
    for line in (probe.stdout or "").splitlines():
        if line.startswith("MISSING="):
            missing = line.split("=", 1)[1]
    print(
        f"\n{name}: declared Python dependencies are MISSING from the running "
        f"container:\n    {missing or '<probe failed>'}\n\n"
        "The container predates the current .devcontainer/devcontainer.json — "
        "postCreateCommand only runs at container CREATE, so an existing "
        "container never picks up a changed dependency set.\n"
        "Running anyway would report a GREENER result than CI (missing "
        "packages make tests skip themselves rather than fail).\n\n"
        "Fix — rebuild the container:\n"
        "    npx -y @devcontainers/cli up --workspace-folder <repo> "
        "--remove-existing-container\n"
        "or, to unblock without a rebuild, install the declared set inside it.\n"
        f"Set {DOCTOR_SKIP_ENV}=1 to bypass this check.\n",
        file=sys.stderr,
    )
    return EXIT_ENV


def _container() -> str:
    # Each override stands in for its own field only: the other field is not
    # read, so a devcontainer.json missing it does not block (#5021 PR-4 review).
    return os.environ.get("DX_CONTAINER") or devcontainer_container_name(DEVCONTAINER_JSON)


def _workspace() -> str:
    return os.environ.get("DX_WORKSPACE") or devcontainer_workspace(DEVCONTAINER_JSON)


def _docker_exists() -> bool:
    try:
        r = subprocess.run(
            ["docker", "version", "--format", "{{.Client.Version}}"],
            capture_output=True, check=False, timeout=10,
        )
        return r.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _container_running(name: str) -> bool:
    r = subprocess.run(
        ["docker", "ps", "--filter", f"name=^{name}$", "--format", "{{.Names}}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=30,
    )
    return name in r.stdout.split()


def _container_exists(name: str) -> bool:
    r = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=^{name}$", "--format", "{{.Names}}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=30,
    )
    return name in r.stdout.split()


def cmd_status() -> int:
    name = _container()
    if not _docker_exists():
        print(f"docker: not available on PATH", file=sys.stderr)
        return EXIT_ENV
    if not _container_exists(name):
        print(f"{name}: container does not exist (create it from .devcontainer/, e.g. VS Code 'Reopen in Container')")
        return 2
    if _container_running(name):
        print(f"{name}: running")
        return 0
    print(f"{name}: stopped (run: scripts/ops/dx-run.sh --up)")
    return EXIT_ENV


def cmd_up() -> int:
    name = _container()
    if not _docker_exists():
        print("docker: not available on PATH", file=sys.stderr)
        return EXIT_ENV
    if not _container_exists(name):
        print(f"{name}: container does not exist — create it first", file=sys.stderr)
        return 2
    if _container_running(name):
        print(f"{name}: already running")
        return 0
    r = subprocess.run(["docker", "start", name], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if r.returncode != 0:
        print(f"{name}: failed to start (docker rc {r.returncode}) — {r.stderr.strip()}",
              file=sys.stderr)
        return EXIT_ENV
    # Brief sanity wait for exec readiness.
    time.sleep(1)
    print(f"{name}: started")
    return 0


def cmd_run(cmd: list[str], detach: bool = False) -> int:
    """Exec <cmd> in container with stdout captured to _dx_out.txt."""
    if not cmd:
        print("dx-run: no command provided", file=sys.stderr)
        return 2
    name = _container()
    ws = _workspace()
    if not _docker_exists():
        print("docker: not available on PATH", file=sys.stderr)
        return EXIT_ENV
    if not _container_running(name):
        print(
            f"{name}: not running. Start with: scripts/ops/dx-run.sh --up",
            file=sys.stderr,
        )
        return EXIT_ENV

    # Live dependency check before we hand the command to the container —
    # see _run_dep_doctor. Cheap after the first run (stamped), skippable via
    # VIBE_SKIP_DC_DOCTOR=1.
    rc_doctor = _run_dep_doctor(name, ws)
    if rc_doctor != 0:
        return rc_doctor

    # Build the in-container shell command: run user cmd, capture to
    # workspace file so host can cat it even when docker exec drops stdout.
    out_path_in_container = f"{ws}/{OUT_FILE}"
    quoted = " ".join(shlex.quote(a) for a in cmd)
    if detach:
        # -d mode: script must self-redirect (the `-d` flag discards stdout).
        inner = f"exec > {shlex.quote(out_path_in_container)} 2>&1; {quoted}"
        args = ["docker", "exec", "-d", "-w", ws, name, "bash", "-c", inner]
        # Detached docker exec returns immediately; user command runs in
        # background and may take arbitrarily long (test/build/long-running).
        # Ignore lint: timeout governs the *exec dispatch* not the inner cmd.
        rc_detach = subprocess.run(args, check=False).returncode  # subprocess-timeout: ignore
        if rc_detach != 0:
            # The command was never started: the wrapper's own failure (#3577).
            print(f"docker exec -d failed with rc={rc_detach}", file=sys.stderr)
            return EXIT_ENV
        print(f"[detached] output will be at (host path): {OUT_FILE} inside workspace")
        return 0

    inner = f"{quoted} > {shlex.quote(out_path_in_container)} 2>&1; echo $? > {shlex.quote(out_path_in_container + '.rc')}"
    args = ["docker", "exec", "-w", ws, name, "bash", "-c", inner]
    # We ignore docker exec's stdout here; the real output is in the file.
    # User command may legitimately run for tens of minutes (test/build),
    # so no timeout — that's the contract of `make dc-run CMD="..."`.
    rc_exec = subprocess.run(args, check=False).returncode  # subprocess-timeout: ignore
    if rc_exec != 0:
        # docker exec itself failed (not the user command).
        print(f"docker exec failed with rc={rc_exec}", file=sys.stderr)
        return EXIT_ENV

    # Read captured output back via `docker exec cat`.
    cat = subprocess.run(
        ["docker", "exec", name, "cat", out_path_in_container],
        capture_output=True, check=False, timeout=60,
    )
    if cat.returncode != 0:
        # The command ran but its output is lost: the caller did not get what
        # it asked for — the wrapper's own failure, not the command's (#3577).
        err = cat.stderr.decode("utf-8", "replace").strip() or "unknown error"
        print(f"dx-run: could not read the command's output back "
              f"({out_path_in_container}: {err})", file=sys.stderr)
        return EXIT_ENV
    # The command's own bytes, through the output filter (#4626): its escape
    # sequences (colour included) print as `?`.
    import _lib_compat  # #4626; loaded already by _lib_exitcodes, which installed the filter
    _lib_compat.write_output_bytes(cat.stdout)
    rc_cat = subprocess.run(
        ["docker", "exec", name, "cat", out_path_in_container + ".rc"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=30,
    )
    # The wrapped command's own code, passed through (the registry's
    # PASSTHROUGH row). No code read back is no verdict, never a success (#3609).
    text = rc_cat.stdout.strip() if rc_cat.returncode == 0 else ""
    try:
        return int(text)
    except ValueError:
        print(f"dx-run: could not read the command's exit status back "
              f"({out_path_in_container}.rc: {text or rc_cat.stderr.strip() or 'empty'!r})",
              file=sys.stderr)
        return EXIT_ENV


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dx-run",
        description="Dev Container exec wrapper (stdout-capture safe).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="Show container status.")
    mode.add_argument("--up", action="store_true", help="Start container if stopped.")
    mode.add_argument("--detach", action="store_true", help="docker exec -d mode.")
    parser.add_argument(
        "cmd", nargs=argparse.REMAINDER,
        help="Command to run inside container (prefix with -- to disambiguate).",
    )
    args = parser.parse_args(argv)

    try:
        if args.status:
            return cmd_status()
        if args.up:
            return cmd_up()

        cmd = list(args.cmd)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        return cmd_run(cmd, detach=args.detach)
    except DevcontainerError as exc:
        print(f"dx-run: {exc} (or set DX_CONTAINER / DX_WORKSPACE)", file=sys.stderr)
        return EXIT_ENV


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
