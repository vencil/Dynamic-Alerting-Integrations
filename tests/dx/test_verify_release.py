#!/usr/bin/env python3
"""Tests for scripts/tools/dx/verify_release.sh.

Customer-facing helper that wraps cosign keyless verification + sha256
check. We can't easily call the REAL sigstore infrastructure in CI
(needs network + actual signed artefacts), so these tests cover the
script's testable surface:

  - arg parsing (--tag / --artefact required, --download-dir optional,
    --quiet / --help)
  - error paths (missing tools, missing flags, unknown flags)
  - mock-cosign happy path (verify command actually invoked correctly)
  - mock-cosign failure path (cosign exit non-zero → script exit 1)
  - sha256 mismatch path (using a tampered local file vs SHA256SUMS)

We exercise the script end-to-end via subprocess + a mock cosign on
PATH that records its arguments and returns the desired exit code.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import release_publish

# On Windows, `bash` is provided by Git Bash / WSL but doesn't translate
# Windows-style paths (`C:\...`) to its POSIX-style namespace correctly
# when given as a positional argument. Every test in this file invokes
# `bash <script-as-Windows-path>`, so the whole module is effectively
# Linux/macOS-only — Linux CI is the production target. Skip cleanly
# instead of letting "bash: C:Usersvencs...sh: No such file" failures
# accumulate in local Windows pytest runs.
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="verify_release.sh tests need POSIX bash path translation; "
           "Git Bash on Windows mangles 'C:\\path\\file' arguments. "
           "Verified to pass on Linux CI runners.",
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "tools" / "dx" / "verify_release.sh"
# Resolved on PATH, not passed bare (#2560, same as #2328): on Windows
# CreateProcess searches System32 before PATH, so a bare "bash" is WSL's.
_BASH = shutil.which("bash") or "bash"


def run_script(args, env=None, cwd=None):
    """Invoke the script with bash, capture stdout / stderr / exit."""
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(  # subprocess-timeout: ignore
        [_BASH, str(SCRIPT), *args],
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        env=full_env,
        cwd=str(cwd) if cwd else None,
        check=False,
    )


@pytest.fixture
def fake_cosign_dir(tmp_path):
    """Create a directory with a stub `cosign` that succeeds.

    Returns the directory path (caller prepends to PATH). The stub
    records every invocation to <dir>/cosign-args.log so tests can
    assert on the exact command line cosign saw.
    """
    cosign = tmp_path / "cosign"
    log = tmp_path / "cosign-args.log"
    cosign.write_text(textwrap.dedent(f"""\
        #!/usr/bin/env bash
        echo "$@" >> '{log}'
        # mimic cosign's exit semantics: non-zero on `verify-blob` if
        # an env var asks us to fail (used by the failure-path test).
        if [ "${{MOCK_COSIGN_FAIL:-0}}" = "1" ]; then
            echo "stub cosign: simulated verification failure" >&2
            exit 1
        fi
        echo "Verified OK"
        exit 0
    """))
    cosign.chmod(0o755)
    return tmp_path


# ─── help / usage ───────────────────────────────────────────────────


def test_help_short_flag_returns_zero():
    r = run_script(["-h"])
    assert r.returncode == 0
    assert "verify-release" in r.stdout.lower() or "verify_release" in r.stdout
    assert "--tag" in r.stdout
    assert "--artefact" in r.stdout


def test_help_long_flag_returns_zero():
    r = run_script(["--help"])
    assert r.returncode == 0
    assert "Exit codes" in r.stdout


def test_no_args_returns_caller_error():
    r = run_script([])
    assert r.returncode == 2
    assert "required" in r.stderr.lower()


def test_missing_artefact_flag_returns_caller_error():
    r = run_script(["--tag", "tools/v2.8.0"])
    assert r.returncode == 2
    assert "required" in r.stderr.lower()


def test_missing_tag_flag_returns_caller_error():
    r = run_script(["--artefact", "foo.tar.gz"])
    assert r.returncode == 2
    assert "required" in r.stderr.lower()


def test_unknown_flag_returns_caller_error():
    r = run_script(["--frobnicate"])
    assert r.returncode == 2
    assert "unknown" in r.stderr.lower()


def test_flag_value_missing_returns_caller_error():
    r = run_script(["--tag"])  # bare --tag without value
    assert r.returncode == 2
    assert "needs a value" in r.stderr.lower()


# ─── tool resolution ────────────────────────────────────────────────


def _path_without_cosign(tmp_path):
    """Build a PATH that has bash + standard tools but NO cosign.

    We can't just use a single tmp_path because subprocess.run needs
    `bash` itself on PATH. Instead, keep system bin paths but skip any
    directory whose listing contains a cosign binary.
    """
    keep = []
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        candidate = os.path.join(d, "cosign")
        if os.path.exists(candidate):
            continue  # exclude any directory that has cosign
        keep.append(d)
    return os.pathsep.join(keep)


def test_cosign_missing_returns_caller_error(tmp_path):
    """When cosign isn't on PATH, friendly install hint + exit 2."""
    pruned_path = _path_without_cosign(tmp_path)
    r = run_script(
        ["--tag", "tools/v2.8.0", "--artefact", "foo.tar.gz"],
        env={"PATH": pruned_path},
    )
    assert r.returncode == 2
    assert "cosign" in r.stderr.lower()
    assert "install" in r.stderr.lower()


# ─── happy path with mock cosign ────────────────────────────────────


def _stage_local_artefact(workdir: Path, fake_cosign: Path):
    """Pre-populate the download dir so the script doesn't try to
    fetch from GitHub (no network in test). Returns the download dir
    path the script was told to use.
    """
    dl = workdir / "verify-tmp"
    dl.mkdir()
    # Minimal artefact + sig + cert. Content doesn't matter for arg-
    # plumbing tests — the mock cosign ignores file contents.
    (dl / "foo.tar.gz").write_bytes(b"fake-tarball-content")
    (dl / "foo.tar.gz.sig").write_text("fake-signature")
    (dl / "foo.tar.gz.cert").write_text("fake-certificate")
    return dl


def test_happy_path_invokes_cosign_with_pinned_identity(tmp_path, fake_cosign_dir):
    """Mock cosign succeeds → script exits 0 + invokes cosign with the
    expected --certificate-identity (pinned to release.yaml @ tag)."""
    dl = _stage_local_artefact(tmp_path, fake_cosign_dir)
    # Prepend mock cosign to PATH so `command -v cosign` finds it.
    env = {"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"}
    r = run_script(
        ["--tag", "tools/v2.8.0", "--artefact", "foo.tar.gz",
         "--download-dir", str(dl)],
        env=env,
    )
    assert r.returncode == 0, f"stderr: {r.stderr}\nstdout: {r.stdout}"
    # The mock recorded the cosign invocation; assert on the cmdline.
    log = (fake_cosign_dir / "cosign-args.log").read_text()
    assert "verify-blob" in log
    assert "--certificate-identity" in log
    # Identity must reference our repo + workflow + tag exactly.
    assert "vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml" in log
    assert "refs/tags/tools/v2.8.0" in log
    assert "https://token.actions.githubusercontent.com" in log
    # The artefact file path is the last arg cosign sees.
    assert "foo.tar.gz" in log


def test_happy_path_uses_repo_overrides(tmp_path, fake_cosign_dir):
    """REPO_OWNER / REPO_NAME overrides flow into the certificate-
    identity. Forks need this to verify their own re-released
    artefacts."""
    dl = _stage_local_artefact(tmp_path, fake_cosign_dir)
    env = {
        "PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}",
        "REPO_OWNER": "alice",
        "REPO_NAME": "MyFork",
    }
    r = run_script(
        ["--tag", "tools/v9.9.9", "--artefact", "foo.tar.gz",
         "--download-dir", str(dl)],
        env=env,
    )
    assert r.returncode == 0
    log = (fake_cosign_dir / "cosign-args.log").read_text()
    assert "alice/MyFork" in log
    assert "refs/tags/tools/v9.9.9" in log


# ─── failure path with mock cosign ──────────────────────────────────


def test_cosign_failure_returns_one(tmp_path, fake_cosign_dir):
    """Mock cosign exits non-zero → script reports failure + exits 1."""
    dl = _stage_local_artefact(tmp_path, fake_cosign_dir)
    env = {
        "PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}",
        "MOCK_COSIGN_FAIL": "1",
    }
    r = run_script(
        ["--tag", "tools/v2.8.0", "--artefact", "foo.tar.gz",
         "--download-dir", str(dl)],
        env=env,
    )
    assert r.returncode == 1, f"stderr: {r.stderr}\nstdout: {r.stdout}"
    assert "cosign verification failed" in r.stderr.lower()


# ─── sha256 path ────────────────────────────────────────────────────


def test_sha256_mismatch_returns_one(tmp_path, fake_cosign_dir):
    """If SHA256SUMS lists a hash that doesn't match the local file,
    the script catches the mismatch BEFORE calling cosign and exits 1."""
    dl = _stage_local_artefact(tmp_path, fake_cosign_dir)
    # Plant a SHA256SUMS entry with a hash that intentionally doesn't
    # match foo.tar.gz's bytes.
    bogus_hash = "0" * 64
    (dl / "SHA256SUMS").write_text(f"{bogus_hash}  foo.tar.gz\n")
    env = {"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"}
    r = run_script(
        ["--tag", "tools/v2.8.0", "--artefact", "foo.tar.gz",
         "--download-dir", str(dl)],
        env=env,
    )
    assert r.returncode == 1
    assert "sha256 mismatch" in r.stderr.lower()


def test_sha256_match_passes_to_cosign(tmp_path, fake_cosign_dir):
    """Correct SHA256SUMS entry → script confirms hash + proceeds to
    cosign verify. (Tests that the hash branch doesn't accidentally
    skip cosign verification.)"""
    dl = _stage_local_artefact(tmp_path, fake_cosign_dir)
    # Compute the actual sha256 of foo.tar.gz's bytes and write
    # SHA256SUMS with the matching hash.
    actual = subprocess.check_output(  # subprocess-timeout: ignore
        ["sha256sum", str(dl / "foo.tar.gz")], text=True, encoding="utf-8", errors="replace"
    ).split()[0]
    (dl / "SHA256SUMS").write_text(f"{actual}  foo.tar.gz\n")
    env = {"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"}
    r = run_script(
        ["--tag", "tools/v2.8.0", "--artefact", "foo.tar.gz",
         "--download-dir", str(dl)],
        env=env,
    )
    assert r.returncode == 0, f"stderr: {r.stderr}"
    # Both hash + signature steps must have run.
    log = (fake_cosign_dir / "cosign-args.log").read_text()
    assert "verify-blob" in log


@pytest.mark.parametrize("twin, rc", [("same", 0), ("other", 1)])
@pytest.mark.parametrize("line", ["{}  {}\n", "{} *{}\n", "{}  {}\r\n"], ids=["text", "binary", "crlf"])
def test_only_this_files_own_lines_count(tmp_path, fake_cosign_dir, line, twin, rc):
    """tools/v2.9.0's SHA256SUMS lists every archive twice. The same hash twice
    is one hash; two that differ fail; a name that only contains this one's is
    another file."""
    dl = _stage_local_artefact(tmp_path, fake_cosign_dir)
    actual = hashlib.sha256((dl / "foo.tar.gz").read_bytes()).hexdigest()
    second = actual if twin == "same" else "0" * 64
    (dl / "SHA256SUMS").write_text(
        "".join(line.format(h, n) for h, n in [
            ("1" * 64, "foo.tar.gz.old"), ("2" * 64, "old-foo.tar.gz"),
            (actual, "foo.tar.gz"), (second, "foo.tar.gz")]), newline="")
    r = run_script(
        ["--tag", "tools/v2.9.0", "--artefact", "foo.tar.gz", "--download-dir", str(dl)],
        env={"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"},
    )
    assert r.returncode == rc, f"stderr: {r.stderr}\nstdout: {r.stdout}"
    assert ("sha256: matched" in r.stdout) == (rc == 0)


# ─── one signed SHA256SUMS (date-versioned releases) ────────────────


def _stage_signed_list(workdir: Path, listed: str = "foo.tar.gz") -> Path:
    dl = workdir / "verify-tmp"
    dl.mkdir()
    (dl / "foo.tar.gz").write_bytes(b"fake-tarball-content")
    digest = hashlib.sha256(b"fake-tarball-content").hexdigest()
    manifest = release_publish.release_document(
        "2027.1.0", "c" * 40, dict.fromkeys(release_publish.IMAGES, "sha256:" + "a" * 64),
        dict.fromkeys(release_publish.CHARTS, "sha256:" + "b" * 64))
    (dl / "release.json").write_text(manifest)
    (dl / "SHA256SUMS").write_text(
        f"{digest}  {listed}\n{hashlib.sha256(manifest.encode()).hexdigest()}  release.json\n")
    (dl / "SHA256SUMS.sigstore.json").write_text("{}")
    return dl


@pytest.mark.parametrize("artefact", ["foo.tar.gz", "SHA256SUMS"])
def test_the_signature_checked_is_the_lists(tmp_path, fake_cosign_dir, artefact):
    dl = _stage_signed_list(tmp_path)
    r = run_script(["--tag", "v2027.1.0", "--artefact", artefact, "--download-dir", str(dl)],
                   env={"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"})
    assert r.returncode == 0, r.stderr
    (call,) = (fake_cosign_dir / "cosign-args.log").read_text().splitlines()
    assert call.endswith(f"--bundle {dl}/SHA256SUMS.sigstore.json {dl}/SHA256SUMS")
    assert ".github/workflows/release.yaml@refs/heads/main" in call


@pytest.mark.parametrize("break_it, says", [
    (lambda dl, env: env.update(MOCK_COSIGN_FAIL="1"), "cosign verification of SHA256SUMS failed"),
    (lambda dl, env: (dl / "foo.tar.gz").write_bytes(b"other"), "sha256 mismatch"),
    (lambda dl, env: (dl / "SHA256SUMS").write_text(
        (dl / "SHA256SUMS").read_text().replace("  foo.tar.gz\n", "  foo.tar.gz.old\n")),
     "does not list foo.tar.gz"),
], ids=["signature", "hash", "unlisted"])
def test_a_signed_list_that_does_not_vouch_for_the_file_is_rc_1(
        tmp_path, fake_cosign_dir, break_it, says):
    dl = _stage_signed_list(tmp_path)
    env = {"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"}
    break_it(dl, env)
    r = run_script(["--tag", "v2027.1.0", "--artefact", "foo.tar.gz", "--download-dir", str(dl)],
                   env=env)
    assert r.returncode == 1 and says in r.stderr, r.stderr
    assert "Verified: foo" not in r.stdout


def test_another_releases_genuine_files_do_not_pass_as_the_requested_one(tmp_path, fake_cosign_dir):
    """Every release is signed as release.yaml on main, so the signature alone
    cannot tell two releases apart; the signed release.json does."""
    dl = _stage_signed_list(tmp_path)
    r = run_script(["--tag", "v2027.1.1", "--artefact", "foo.tar.gz", "--download-dir", str(dl)],
                   env={"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"})
    assert r.returncode == 1 and "these files are release v2027.1.0, not v2027.1.1" in r.stderr
    assert "Verified: foo" not in r.stdout


def test_an_edited_release_json_is_rc_1(tmp_path, fake_cosign_dir):
    dl = _stage_signed_list(tmp_path)
    text = (dl / "release.json").read_text()
    (dl / "release.json").write_text(text.replace("2027.1.0", "2027.1.1"))
    r = run_script(["--tag", "v2027.1.1", "--artefact", "foo.tar.gz", "--download-dir", str(dl)],
                   env={"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"})
    assert r.returncode == 1 and "release.json sha256 mismatch" in r.stderr


def test_an_unlisted_file_is_not_reported_as_matched(tmp_path, fake_cosign_dir):
    dl = _stage_local_artefact(tmp_path, fake_cosign_dir)
    (dl / "SHA256SUMS").write_text(f"{'1' * 64}  other.tar.gz\n")
    r = run_script(
        ["--tag", "tools/v2.9.0", "--artefact", "foo.tar.gz", "--download-dir", str(dl)],
        env={"PATH": f"{fake_cosign_dir}:{os.environ.get('PATH', '')}"},
    )
    assert r.returncode == 0, r.stderr
    assert "sha256: not checked" in r.stdout and "sha256: matched" not in r.stdout


# ─── quiet mode ─────────────────────────────────────────────────────


def test_quiet_mode_suppresses_info_keeps_errors(tmp_path):
    """--quiet hides info-level output but errors still go to stderr."""
    pruned_path = _path_without_cosign(tmp_path)
    r = run_script(
        ["--tag", "tools/v2.8.0", "--artefact", "foo.tar.gz", "--quiet"],
        env={"PATH": pruned_path},
    )
    # Should still exit 2 (cosign missing) and still print the error.
    assert r.returncode == 2
    assert r.stdout.strip() == "", "quiet mode should not produce stdout output before error"
    assert "cosign" in r.stderr.lower()
