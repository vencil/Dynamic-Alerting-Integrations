"""scripts/ops/install_tool.sh — one pinned tool from its toolchain/<tool>.env (#5052).

Each test runs the real script from a throwaway tree holding it, the checksum
helper and one pin file; `curl` on PATH is a stand-in that serves fixed bytes
or fails, so nothing is downloaded.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_BASH = shutil.which("bash") or "bash"
_BINARY = b"#!/bin/sh\necho stand-in 1.2.3\n"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash script")


def _tarball(member: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(member)
        info.size, info.mode = len(_BINARY), 0o755
        tf.addfile(info, io.BytesIO(_BINARY))
    return buf.getvalue()


def _run(tmp_path: Path, served: "bytes | None", pin: "str | None"):
    tree = tmp_path / "tree"
    (tree / "scripts" / "ops").mkdir(parents=True)
    for name in ("install_tool.sh", "_verify_download.sh"):
        shutil.copy2(_REPO / "scripts" / "ops" / name, tree / "scripts" / "ops" / name)
    (tree / "toolchain").mkdir()
    if pin is not None:
        (tree / "toolchain" / "demo-tool.env").write_text(pin, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "served").write_bytes(served or b"")
    body = ("exit 22\n" if served is None else
            f'while [ $# -gt 0 ]; do [ "$1" = -o ] && cat "{tmp_path / "served"}" > "$2"; shift; done\n')
    (bindir / "curl").write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path / "curl.calls"}"\n{body}',
                                 encoding="utf-8")
    (bindir / "curl").chmod(0o755)
    dest, dl, out = tmp_path / "dest", tmp_path / "dl", tmp_path / "gh-output"
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
           "VIBE_DL_DIR": str(dl), "GITHUB_OUTPUT": str(out)}
    r = subprocess.run([_BASH, str(tree / "scripts" / "ops" / "install_tool.sh"), "demo-tool",
                        str(dest)], env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    return r, dest / "demo-tool", dl, out


def _pin(sha: str, member: bool) -> str:
    return ("DEMO_TOOL_VERSION=1.2.3\n"
            f"DEMO_TOOL_SHA256={sha}\n"
            "DEMO_TOOL_URL=https://example.invalid/v${DEMO_TOOL_VERSION}/demo.tgz\n"
            + ("DEMO_TOOL_MEMBER=dir/demo\n" if member else ""))


@pytest.mark.parametrize("member", [True, False], ids=["tarball", "bare-binary"])
def test_the_verified_asset_is_installed_and_its_version_reported(tmp_path, member):
    served = _tarball("dir/demo") if member else _BINARY
    r, installed, dl, out = _run(tmp_path, served, _pin(hashlib.sha256(served).hexdigest(), member))

    assert r.returncode == 0, r.stdout + r.stderr
    assert installed.read_bytes() == _BINARY and os.access(installed, os.X_OK)
    assert "https://example.invalid/v1.2.3/demo.tgz" in (tmp_path / "curl.calls").read_text()
    assert out.read_text() == "version=1.2.3\n"
    assert [p.name for p in dl.iterdir()] == ["demo-tool-1.2.3-demo.tgz"]


def test_bytes_that_are_not_the_pinned_asset_are_never_installed(tmp_path):
    r, installed, dl, _out = _run(tmp_path, b"tampered", _pin("0" * 64, False))

    assert r.returncode == 1, r.stdout + r.stderr
    assert "SHA-256 mismatch" in r.stderr
    assert not installed.exists()
    assert list(dl.iterdir()) == []  # the helper deleted the bad bytes


def test_a_failed_download_leaves_no_cache_directory(tmp_path):
    """A best-effort caller goes green around this; a cache post-save on a
    directory that does not exist saves nothing."""
    r, installed, dl, _out = _run(tmp_path, None, _pin("0" * 64, False))

    assert r.returncode == 1, r.stdout + r.stderr
    assert not installed.exists() and not dl.exists()


@pytest.mark.parametrize("pin", [None, "DEMO_TOOL_VERSION=1.2.3\n"], ids=["no-file", "no-sha-url"])
def test_a_missing_or_incomplete_pin_is_rc_2_and_fetches_nothing(tmp_path, pin):
    r, installed, _dl, _out = _run(tmp_path, _BINARY, pin)

    assert r.returncode == 2, r.stdout + r.stderr
    assert not (tmp_path / "curl.calls").exists()
    assert not installed.exists()
