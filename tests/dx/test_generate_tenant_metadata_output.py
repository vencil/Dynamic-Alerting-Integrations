#!/usr/bin/env python3
"""generate_tenant_metadata ``--output`` / ``--check`` on a damaged file (#2082).

The writer used to be ``Path.write_text``: truncate, then write. A run that
died half-way (ENOSPC, a kill, a FUSE drop) left half a JSON document where
the last good one was, and ``--check`` then crashed on it with a traceback at
rc 1 — the same rc as "outdated", so CI read corruption as ordinary drift.

What is pinned here, and the mutant each group was measured against:

* ``TestInterruptedWrite`` — the old file survives a failed write. Red under
  the in-place ``write_text`` it replaced.
* ``TestNoRegressionVsInPlace`` — the shapes the shared
  ``_atomic_write.atomic_write_text`` was measured to break before #2128
  (symlink output, a user's ``<out>.tmp``) plus the fallbacks (unwritable
  directory, hard link, extended attributes) and the 0644 mode. Since #2128
  the #2082 writer IS that shared helper (this tool calls it with
  ``flag="--output"``), so these now pin the helper through this tool; the
  helper's own tests are in ``test_atomic_write.py``. The ``mkstemp`` fault
  injections patch the ``tempfile`` module itself, which is where the helper
  looks it up.
* ``TestCheckOnDamagedOutput`` — every damaged shape is rc 2 "damaged",
  distinct from rc 1 "outdated"; with must-fire controls for ``ok`` and
  ``stale`` so a check that says "damaged" to everything cannot pass.
"""

from __future__ import annotations

import builtins
import errno
import json
import os
import stat
import struct
import sys
import tempfile
from pathlib import Path

import pytest

import generate_tenant_metadata as gtm  # noqa: E402
from _platform_fs import (  # noqa: E402
    DIR_WRITE_STRERROR,
    require_os_attrs,
    require_posix_modes,
    require_symlinks,
    symlink_or_skip,
)

# #2115 0-B/B4: the tool reads the tenants through da-guard served-values.
pytestmark = pytest.mark.usefixtures("da_guard_env")

_TENANT = (
    "tenants:\n"
    "  acme:\n"
    "    mysql_connections: \"70\"\n"
    "    _metadata:\n"
    "      owner: sre\n"
)
_PREVIOUS = '{"previous": "good run"}\n'


@pytest.fixture
def confd(tmp_path: Path) -> Path:
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "acme.yaml").write_text(_TENANT, encoding="utf-8")
    return d


def _run(monkeypatch, confd: Path, out: Path, *extra: str) -> int:
    monkeypatch.setattr(sys, "argv", [
        "generate_tenant_metadata.py", "--config-dir", str(confd),
        "--output", str(out), *extra,
    ])
    try:
        gtm.main()
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    return 0


def _forbid_in_place_write(monkeypatch, out: Path) -> None:
    """Make a truncating write of *out* itself fail, so a test can prove the
    atomic path ran (the tmp beside it is unaffected)."""
    import _lib_atomic_write

    real = Path.write_text
    real_in_place = _lib_atomic_write._write_in_place

    def write_text(self, *a, **k):
        if str(self) == str(out):
            raise AssertionError(f"in-place write of {out}: atomicity was dropped")
        return real(self, *a, **k)

    def in_place(path, *a, **k):
        # #4106: the in-place fallback writes through os.open / os.fdopen,
        # not Path.write_text — guard its entry too, or this is blind to it.
        if str(path) == str(out):
            raise AssertionError(f"in-place write of {out}: atomicity was dropped")
        return real_in_place(path, *a, **k)

    monkeypatch.setattr(Path, "write_text", write_text)
    monkeypatch.setattr(_lib_atomic_write, "_write_in_place", in_place)


def _is_fresh_metadata(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    return isinstance(data, dict) and "acme" in data.get("tenant_metadata", {})


class _HalfThenENOSPC:
    """A text handle whose ``write`` lands half the text, then fails ENOSPC.

    The fault model of the ticket: the byte stream stops part-way. Wrapped
    around every way a writer can get a handle (``open``, ``Path.open``,
    ``os.fdopen``) so the test does not depend on WHICH writer the tool uses
    — that independence is what lets the in-place mutant turn it red.
    """

    def __init__(self, fh):
        self._fh = fh

    def write(self, s):
        self._fh.write(s[: len(s) // 2])
        self._fh.flush()
        raise OSError(errno.ENOSPC, "No space left on device (simulated)")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._fh.close()
        return False

    def __getattr__(self, name):
        return getattr(self._fh, name)


@pytest.fixture
def enospc_on_write(monkeypatch):
    def _is_write(mode) -> bool:
        return isinstance(mode, str) and bool(set(mode) & set("wax+"))

    real_open, real_path_open, real_fdopen = builtins.open, Path.open, os.fdopen

    def fake_open(file, mode="r", *a, **k):
        fh = real_open(file, mode, *a, **k)
        return _HalfThenENOSPC(fh) if _is_write(mode) else fh

    def fake_path_open(self, mode="r", *a, **k):
        fh = real_path_open(self, mode, *a, **k)
        return _HalfThenENOSPC(fh) if _is_write(mode) else fh

    def fake_fdopen(fd, mode="r", *a, **k):
        fh = real_fdopen(fd, mode, *a, **k)
        return _HalfThenENOSPC(fh) if _is_write(mode) else fh

    def arm() -> None:
        monkeypatch.setattr(builtins, "open", fake_open)
        monkeypatch.setattr(Path, "open", fake_path_open)
        monkeypatch.setattr(os, "fdopen", fake_fdopen)

    return arm


class TestInterruptedWrite:
    def test_a_write_that_fails_half_way_leaves_the_previous_file_whole(
        self, monkeypatch, confd, tmp_path, capsys, enospc_on_write,
    ):
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        enospc_on_write()

        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()   # real open() back before reading the result

        assert rc == 2
        assert out.read_text(encoding="utf-8") == _PREVIOUS
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"], \
            "the private tmp file must be cleaned up"

    def test_enospc_does_not_blame_the_value_of_output(
        self, monkeypatch, confd, tmp_path, capsys, enospc_on_write,
    ):
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        enospc_on_write()

        rc = _run(monkeypatch, confd, out)
        err = capsys.readouterr().err

        assert rc == 2
        assert "Traceback" not in err
        assert f"cannot write {out}" in err
        assert "full or over quota" in err
        assert "the file is unchanged" in err
        assert "check the value given to --output" not in err

    def test_a_failing_replace_removes_its_tmp_and_names_output(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")

        def boom(src, dst):
            raise OSError(errno.EIO, "Input/output error", src, None, dst)

        monkeypatch.setattr(gtm.os, "replace", boom)
        rc = _run(monkeypatch, confd, out)
        err = capsys.readouterr().err

        assert rc == 2
        assert out.read_text(encoding="utf-8") == _PREVIOUS
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]
        assert f"ERROR: cannot write {out}:" in err
        assert ".tmp" not in err, "the operator never typed the tmp path"

    @pytest.mark.parametrize("code", [errno.EROFS, errno.ENOSPC, errno.ENAMETOOLONG])
    def test_a_tmp_that_cannot_be_created_falls_back_in_place(
        self, monkeypatch, confd, tmp_path, capsys, code,
    ):
        """EROFS: read-only rootfs with the output as a single-file mount
        (k8s readOnlyRootFilesystem + subPath, docker --read-only -v
        file:file). ENOSPC: out of inodes. ENAMETOOLONG: the tmp name, not
        the output name, is too long. The in-place write worked in all three
        (rc 0), so it still must — with a WARN, since it is not atomic."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")

        def refuse(*a, **k):
            raise OSError(code, os.strerror(code), str(tmp_path / ".meta.json.abc.tmp"))

        monkeypatch.setattr(tempfile, "mkstemp", refuse)
        rc = _run(monkeypatch, confd, out)
        err = capsys.readouterr().err

        assert rc == 0, err
        assert "Traceback" not in err
        assert "WARN:" in err and "cannot create a temporary file beside it" in err
        assert _is_fresh_metadata(out)


class TestNoRegressionVsInPlace:
    def test_must_fire_a_normal_write_is_rc0_and_fresh(self, monkeypatch, confd, tmp_path):
        out = tmp_path / "meta.json"
        assert _run(monkeypatch, confd, out) == 0
        assert _is_fresh_metadata(out)

    def test_a_symlink_output_stays_a_symlink_and_its_target_is_updated(
        self, monkeypatch, confd, tmp_path,
    ):
        (tmp_path / "real").mkdir()
        target = tmp_path / "real" / "t.json"
        target.write_text(_PREVIOUS, encoding="utf-8")
        link = tmp_path / "link.json"
        symlink_or_skip(Path("real") / "t.json", link)

        assert _run(monkeypatch, confd, link) == 0

        assert link.is_symlink()
        assert os.readlink(link) == os.path.join("real", "t.json")
        assert _is_fresh_metadata(target)
        assert stat.S_IMODE(target.stat().st_mode) == 0o644

    def test_a_users_own_dot_tmp_beside_output_is_not_touched(
        self, monkeypatch, confd, tmp_path,
    ):
        out = tmp_path / "meta.json"
        users = tmp_path / "meta.json.tmp"
        users.write_text("precious\n", encoding="utf-8")

        assert _run(monkeypatch, confd, out) == 0

        assert users.read_text(encoding="utf-8") == "precious\n"
        assert _is_fresh_metadata(out)

    def test_an_unwritable_directory_falls_back_in_place_not_traceback(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """Root can write anywhere, so the unwritable directory is simulated
        at the point it bites: ``mkstemp`` refusing with EACCES."""
        require_posix_modes()
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        # The in-place writer chmodded after writing, so a 0600 file came
        # out 0644 (measured). The fallback must keep doing that.
        out.chmod(0o600)

        def denied(*a, **k):
            raise PermissionError(errno.EACCES, "Permission denied",
                                  str(tmp_path / ".meta.json.xyz.tmp"))

        monkeypatch.setattr(tempfile, "mkstemp", denied)
        rc = _run(monkeypatch, confd, out)
        err = capsys.readouterr().err

        assert rc == 0
        assert "Traceback" not in err
        assert "WARN:" in err and "in place" in err
        assert _is_fresh_metadata(out)
        assert stat.S_IMODE(out.stat().st_mode) == 0o644

    @pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                        reason="needs a non-root POSIX user for a real EACCES")
    def test_an_unwritable_directory_for_real(self, monkeypatch, confd, tmp_path, capsys):
        d = tmp_path / "ro"
        d.mkdir()
        out = d / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        d.chmod(0o555)
        try:
            rc = _run(monkeypatch, confd, out)
        finally:
            d.chmod(0o755)
        assert rc == 0
        assert "WARN:" in capsys.readouterr().err
        assert _is_fresh_metadata(out)

    def test_a_hard_linked_output_keeps_every_name_updated(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        out = tmp_path / "h1.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        twin = tmp_path / "h2.json"
        os.link(out, twin)

        assert _run(monkeypatch, confd, out) == 0

        assert os.stat(out).st_ino == os.stat(twin).st_ino
        assert _is_fresh_metadata(twin)
        assert "hard links" in capsys.readouterr().err

    def test_an_output_with_xattrs_keeps_them_and_its_inode(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """A replace makes a new inode and drops every xattr the directory
        does not give it — ACLs and the SELinux label are xattrs too.
        Measured: the in-place writer kept a ``user.*`` xattr, a replace
        lost it. So such a file goes in place."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        if not hasattr(os, "setxattr"):
            pytest.skip("no os.setxattr on this platform")
        try:
            os.setxattr(out, "user.label", b"keep")
        except OSError as exc:
            pytest.skip(f"user xattrs unsupported on the tmp filesystem: {exc}")
        ino = out.stat().st_ino

        assert _run(monkeypatch, confd, out) == 0

        err = capsys.readouterr().err
        assert out.stat().st_ino == ino
        assert os.getxattr(out, "user.label") == b"keep"
        assert _is_fresh_metadata(out)
        assert "WARN" in err and "user.label" in err
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]

    @staticmethod
    def _fake_xattrs(monkeypatch, target: Path, on_path: dict, on_fd: dict):
        """xattrs keyed on path (the target) vs fd (the tmp)."""
        real = os.path.realpath(target)

        def pick(ref):
            if isinstance(ref, int):
                return on_fd
            assert os.fspath(ref) == real, ref
            return on_path

        monkeypatch.setattr(gtm.os, "listxattr",
                            lambda ref, *a, **k: list(pick(ref)), raising=False)
        monkeypatch.setattr(gtm.os, "getxattr",
                            lambda ref, name, *a, **k: pick(ref)[name], raising=False)

    def test_equal_xattrs_on_both_sides_stay_atomic(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """The SELinux host: target and tmp both get the directory's default
        ``security.selinux`` ⇒ nothing is lost ⇒ still atomic."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        ino = out.stat().st_ino
        label = {"security.selinux": b"system_u:object_r:etc_t:s0"}
        self._fake_xattrs(monkeypatch, out, dict(label), dict(label))
        _forbid_in_place_write(monkeypatch, out)
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()

        assert rc == 0
        assert out.stat().st_ino != ino
        assert _is_fresh_metadata(out)
        assert "WARN" not in capsys.readouterr().err

    def test_a_label_the_replacement_would_not_keep_goes_in_place(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """A custom SELinux label on the target, the directory default on the
        tmp ⇒ a replace would change the label ⇒ in place, with a WARN."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        ino = out.stat().st_ino
        self._fake_xattrs(
            monkeypatch, out,
            {"security.selinux": b"system_u:object_r:custom_t:s0"},
            {"security.selinux": b"system_u:object_r:etc_t:s0"},
        )
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()
        err = capsys.readouterr().err

        assert rc == 0
        assert out.stat().st_ino == ino
        assert _is_fresh_metadata(out)
        assert "WARN" in err and "security.selinux" in err
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]

    def test_a_filesystem_without_xattrs_still_gets_an_atomic_write(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """ENOTSUP from listxattr = nothing a replace could drop."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        ino = out.stat().st_ino

        def listxattr(ref, *a, **k):
            raise OSError(errno.ENOTSUP, "Operation not supported")

        monkeypatch.setattr(gtm.os, "listxattr", listxattr, raising=False)
        _forbid_in_place_write(monkeypatch, out)
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()

        assert rc == 0
        assert out.stat().st_ino != ino
        assert _is_fresh_metadata(out)
        assert "WARN" not in capsys.readouterr().err

    def test_xattrs_that_cannot_be_compared_go_in_place_with_a_warn(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """Any other listxattr failure = cannot tell ⇒ conservative."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        ino = out.stat().st_ino

        def listxattr(ref, *a, **k):
            raise PermissionError(errno.EACCES, "Permission denied")

        monkeypatch.setattr(gtm.os, "listxattr", listxattr, raising=False)
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()
        err = capsys.readouterr().err

        assert rc == 0
        assert out.stat().st_ino == ino
        assert _is_fresh_metadata(out)
        assert f"errno {errno.EACCES}" in err and "WARN" in err
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]

    def test_a_default_acl_directory_stays_atomic_on_the_second_run(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """The compare must run AFTER fchmod. In a directory with a default
        ACL the mkstemp 0600 tmp inherits an access ACL whose mask is
        ``---``; only the fchmod to 0644 makes it ``r--`` like the target's.
        Compared before the fchmod, every later run would fall back."""
        if not hasattr(os, "setxattr"):
            pytest.skip("no os.setxattr on this platform")
        d = tmp_path / "acl"
        d.mkdir()
        u_obj, user, g_obj, mask, other, undef = 0x01, 0x02, 0x04, 0x10, 0x20, 0xFFFFFFFF
        blob = struct.pack("<I", 2) + b"".join(
            struct.pack("<HHI", tag, perm, qual) for tag, perm, qual in (
                (u_obj, 6, undef), (user, 6, 1234), (g_obj, 4, undef),
                (mask, 6, undef), (other, 4, undef),
            ))
        try:
            os.setxattr(d, "system.posix_acl_default", blob)
        except OSError as exc:
            pytest.skip(f"POSIX ACL xattrs unsupported on the tmp filesystem: {exc}")
        out = d / "meta.json"

        assert _run(monkeypatch, confd, out) == 0   # creates it
        assert "system.posix_acl_access" in os.listxattr(out)
        ino = out.stat().st_ino
        capsys.readouterr()
        assert _run(monkeypatch, confd, out) == 0

        assert out.stat().st_ino != ino
        assert _is_fresh_metadata(out)
        assert "WARN" not in capsys.readouterr().err

    @staticmethod
    def _atomic_and_quiet(monkeypatch, confd, tmp_path, capsys, listxattr, getxattr):
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        ino = out.stat().st_ino
        monkeypatch.setattr(gtm.os, "listxattr", listxattr, raising=False)
        monkeypatch.setattr(gtm.os, "getxattr", getxattr, raising=False)
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()
        err = capsys.readouterr().err
        assert rc == 0
        assert "WARN" not in err
        assert out.stat().st_ino != ino
        assert _is_fresh_metadata(out)

    def test_an_xattr_that_vanishes_between_list_and_get_is_skipped(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """ENODATA from getxattr = it is gone, not "cannot compare"."""
        def getxattr(ref, name, *a, **k):
            if name == "user.gone":
                raise OSError(errno.ENODATA, "No data available")
            return b"v"

        self._atomic_and_quiet(
            monkeypatch, confd, tmp_path, capsys,
            lambda ref, *a, **k: ["user.kept", "user.gone"], getxattr)

    def test_getxattr_not_supported_reads_as_no_xattrs(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """ENOTSUP from getxattr (not only listxattr) = no xattrs there."""
        def getxattr(ref, name, *a, **k):
            raise OSError(errno.ENOTSUP, "Operation not supported")

        self._atomic_and_quiet(
            monkeypatch, confd, tmp_path, capsys,
            lambda ref, *a, **k: ["user.x"], getxattr)

    def test_ima_and_evm_values_are_not_compared(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """IMA / EVM differ on every new file and the kernel recomputes them
        for the replacement: not a reason to lose atomicity."""
        label = b"system_u:object_r:etc_t:s0"
        on_path = {"security.selinux": label,
                   "security.ima": b"old-hash", "security.evm": b"old-hmac"}
        on_fd = {"security.selinux": label,
                 "security.ima": b"new-hash", "security.evm": b"new-hmac"}

        def pick(ref):
            return on_fd if isinstance(ref, int) else on_path

        self._atomic_and_quiet(
            monkeypatch, confd, tmp_path, capsys,
            lambda ref, *a, **k: list(pick(ref)),
            lambda ref, name, *a, **k: pick(ref)[name])

    @pytest.mark.parametrize("before", [None, 0o600, 0o666])
    def test_the_mode_is_0644_as_before(self, monkeypatch, confd, tmp_path, before):
        """Measured on the in-place writer: a new file AND an existing 0600
        one both came out 0644 (it chmodded after writing). Kept."""
        require_posix_modes()
        out = tmp_path / "meta.json"
        if before is not None:
            out.write_text(_PREVIOUS, encoding="utf-8")
            out.chmod(before)
        old_umask = os.umask(0o077)
        try:
            assert _run(monkeypatch, confd, out) == 0
        finally:
            os.umask(old_umask)
        assert stat.S_IMODE(out.stat().st_mode) == 0o644

    def test_a_missing_parent_directory_is_made(self, monkeypatch, confd, tmp_path):
        """`--output new/dir/meta.json`: the parent is made (`ensure_dir`),
        as the `mkdir -p` before #3982 did."""
        out = tmp_path / "new" / "dir" / "meta.json"
        assert _run(monkeypatch, confd, out) == 0
        assert "acme" in json.loads(out.read_text(encoding="utf-8"))["tenant_metadata"]

    def test_a_directory_as_output_is_still_rc2_named(self, monkeypatch, confd, tmp_path, capsys):
        out = tmp_path / "meta.json"
        out.mkdir()
        assert _run(monkeypatch, confd, out) == 2
        # #3982: the artifact entry refuses it before the write, by kind.
        assert f"ERROR: cannot write {out}: not a regular file — check the value " \
               "given to --output" in capsys.readouterr().err


class TestSameResultAsInPlace:
    """Blind-review round (#2082): wherever the in-place writer succeeded or
    refused, the atomic one must end the same way — falling back to in
    place (with a WARN when that loses atomicity), never a new rc 2."""

    def test_a_read_only_file_is_still_refused(self, monkeypatch, confd, tmp_path, capsys):
        """Non-root shape of 0444: ``os.access`` says no and the kernel
        refuses the in-place open. Simulated so it also runs as root."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        out.chmod(0o444)
        real_access, real_write_text = os.access, Path.write_text

        def access(path, mode, *a, **k):
            if os.fspath(path) == str(out) and mode & os.W_OK:
                return False
            return real_access(path, mode, *a, **k)

        def write_text(self, *a, **k):
            if str(self) == str(out):
                raise PermissionError(errno.EACCES, "Permission denied", str(out))
            return real_write_text(self, *a, **k)

        real_open = os.open

        def open_for_writing(path, flags, *a, **k):
            # #4106: the in-place rewrite opens the file with os.open.
            if os.fspath(path) == str(out) and flags & (os.O_WRONLY | os.O_RDWR):
                raise PermissionError(errno.EACCES, "Permission denied", str(out))
            return real_open(path, flags, *a, **k)

        monkeypatch.setattr(gtm.os, "access", access)
        monkeypatch.setattr(Path, "write_text", write_text)
        monkeypatch.setattr(os, "open", open_for_writing)
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()
        err = capsys.readouterr().err

        assert rc == 2
        assert f"ERROR: cannot write {out}: Permission denied" in err
        assert out.read_text(encoding="utf-8") == _PREVIOUS
        assert stat.S_IMODE(out.stat().st_mode) == 0o444

    @pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                        reason="root ignores 0444; the simulated test covers it")
    def test_a_read_only_file_is_still_refused_for_real(self, monkeypatch, confd, tmp_path):
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        out.chmod(0o444)
        assert _run(monkeypatch, confd, out) == 2
        assert out.read_text(encoding="utf-8") == _PREVIOUS
        assert stat.S_IMODE(out.stat().st_mode) == 0o444

    @pytest.mark.skipif(os.name != "posix" or os.geteuid() != 0,
                        reason="only root can create a file owned by someone else")
    def test_a_root_run_keeps_the_files_owner(self, monkeypatch, confd, tmp_path, capsys):
        """…AND stays atomic: an in-place write of *out* is made to fail, so
        "always fall back in place and quietly drop atomicity" cannot pass."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        os.chown(out, 65534, 65534)
        _forbid_in_place_write(monkeypatch, out)

        assert _run(monkeypatch, confd, out) == 0
        monkeypatch.undo()

        st = out.stat()
        assert (st.st_uid, st.st_gid) == (65534, 65534)
        assert _is_fresh_metadata(out)
        assert "WARN" not in capsys.readouterr().err

    def test_an_owner_that_can_be_restored_stays_atomic(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """The root test above, simulated so it also runs unprivileged: the
        run's euid differs from the file's owner and ``fchown`` succeeds —
        the tmp must be handed to that owner and the replace must happen."""
        require_os_attrs("geteuid", "getegid")
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        st = out.stat()
        calls: list[tuple[int, int]] = []
        monkeypatch.setattr(gtm.os, "geteuid", lambda: st.st_uid + 1)
        monkeypatch.setattr(gtm.os, "fchown", lambda fd, uid, gid: calls.append((uid, gid)))
        _forbid_in_place_write(monkeypatch, out)

        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()

        assert rc == 0
        assert calls == [(st.st_uid, st.st_gid)]
        assert _is_fresh_metadata(out)
        assert "WARN" not in capsys.readouterr().err

    @pytest.mark.parametrize("code", [errno.EPERM, errno.EINVAL])
    def test_a_group_that_cannot_be_set_does_not_cost_atomicity(
        self, monkeypatch, confd, tmp_path, capsys, code,
    ):
        """Owner matches, only the group differs and ``fchown`` refuses —
        EPERM (not in that group) or EINVAL (unmapped gid in a rootless /
        userns container, F1). The owner can still rewrite the file, so the
        replace goes ahead: rc 0, atomic, owner unchanged."""
        require_os_attrs("geteuid", "getegid")
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        st = out.stat()
        monkeypatch.setattr(gtm.os, "getegid", lambda: st.st_gid + 1)

        def fchown(fd, uid, gid):
            raise OSError(code, os.strerror(code))

        monkeypatch.setattr(gtm.os, "fchown", fchown)
        _forbid_in_place_write(monkeypatch, out)
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()

        assert rc == 0
        assert _is_fresh_metadata(out)
        assert out.stat().st_uid == st.st_uid
        assert "WARN" not in capsys.readouterr().err
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]

    def test_an_owner_that_cannot_be_restored_goes_in_place_with_a_warn(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """Someone else's writable file, non-root run: the tmp cannot be
        handed to the owner, so the write goes in place. Before #2128 the
        in-place writer then failed its own chmod (EPERM) and ended rc 2 with
        the content already written — "cannot write" for a write that
        happened. Since #2128 S1 that chmod EPERM is a WARN: rc 0, and the
        lost atomicity is WARNed too (N2)."""
        require_os_attrs("geteuid", "getegid")
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        st = out.stat()
        monkeypatch.setattr(gtm.os, "geteuid", lambda: st.st_uid + 1)

        def fchown(fd, uid, gid):
            raise PermissionError(errno.EPERM, "Operation not permitted")

        real_chmod = os.chmod

        def chmod(path, mode, *a, **k):
            if os.fspath(path) == str(out):
                raise PermissionError(errno.EPERM, "Operation not permitted", str(out))
            return real_chmod(path, mode, *a, **k)

        monkeypatch.setattr(gtm.os, "fchown", fchown)
        monkeypatch.setattr(gtm.os, "chmod", chmod)
        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()
        err = capsys.readouterr().err

        assert rc == 0, err
        assert "ERROR" not in err, err
        assert f"WARN: {out}: it belongs to uid {st.st_uid}" in err, err
        assert "writing it in place" in err, err
        assert _is_fresh_metadata(out)   # written in place
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]

    def test_the_tmp_mode_is_set_on_the_fd_not_through_the_name(
        self, monkeypatch, confd, tmp_path,
    ):
        """F4: between ``mkstemp`` and the chmod, the tmp NAME can be swapped
        for a symlink. A path chmod would then chmod whatever it points at."""
        require_symlinks()  # the swap below runs inside the tool: skip here
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")
        victim = tmp_path / "victim"
        victim.write_text("secret\n", encoding="utf-8")
        victim.chmod(0o600)
        real_mkstemp = tempfile.mkstemp

        def swapped(*a, **k):
            fd, name = real_mkstemp(*a, **k)
            os.unlink(name)
            symlink_or_skip(victim, name)
            return fd, name

        monkeypatch.setattr(tempfile, "mkstemp", swapped)
        _run(monkeypatch, confd, out)
        monkeypatch.undo()

        assert stat.S_IMODE(victim.stat().st_mode) == 0o600
        assert victim.read_text(encoding="utf-8") == "secret\n"

    @pytest.mark.skipif(os.name != "posix" or os.geteuid() != 0,
                        reason="bind mounts need root (CAP_SYS_ADMIN)")
    def test_a_file_mount_on_a_read_only_directory_for_real(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """The measured shape behind the EROFS row above, with real mounts:
        the directory is a read-only bind mount and the output file is a
        read-write bind mount of another file on top of it."""
        import subprocess

        d, src = tmp_path / "ro", tmp_path / "src"
        d.mkdir()
        src.mkdir()
        (src / "real.json").write_text(_PREVIOUS, encoding="utf-8")
        out = d / "meta.json"
        out.write_text("", encoding="utf-8")
        mounted: list[Path] = []

        def mount(*args: str, at: Path) -> bool:
            p = subprocess.run(["mount", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            if p.returncode == 0 and at not in mounted:
                mounted.append(at)
            return p.returncode == 0

        try:
            if not (mount("--bind", str(d), str(d), at=d)
                    and mount("-o", "remount,bind,ro", str(d), at=d)
                    and mount("--bind", str(src / "real.json"), str(out), at=out)):
                pytest.skip("mount(8) refused in this environment (no CAP_SYS_ADMIN)")
            rc = _run(monkeypatch, confd, out)
            err = capsys.readouterr().err
        finally:
            for at in reversed(mounted):
                subprocess.run(["umount", str(at)], capture_output=True, timeout=30)

        assert rc == 0, err
        assert "WARN:" in err
        assert _is_fresh_metadata(src / "real.json")

    def test_a_long_multibyte_name_still_gets_an_atomic_write(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """F3: 62 four-byte characters + ``.json`` is 253 bytes — a legal
        name. A tmp prefix capped at 64 CHARACTERS would be ~264 bytes
        (ENAMETOOLONG); capped at 64 BYTES it fits. The fallback would hide
        a wrong cap, so the in-place write is forbidden here."""
        out = tmp_path / ("\U0001F600" * 62 + ".json")
        assert len(os.fsencode(out.name)) == 253
        out.write_text(_PREVIOUS, encoding="utf-8")
        _forbid_in_place_write(monkeypatch, out)

        rc = _run(monkeypatch, confd, out)
        monkeypatch.undo()

        assert rc == 0
        assert _is_fresh_metadata(out)
        assert "WARN" not in capsys.readouterr().err

    @pytest.mark.parametrize("code", [errno.EBUSY, errno.EXDEV, errno.EPERM, errno.EACCES])
    def test_a_mount_point_target_falls_back_in_place(
        self, monkeypatch, confd, tmp_path, capsys, code,
    ):
        """docker ``-v file:file`` / k8s subPath: rename over a mount point
        is EBUSY, while writing through it worked."""
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")

        def busy(src, dst):
            raise OSError(code, os.strerror(code), src, None, dst)

        monkeypatch.setattr(gtm.os, "replace", busy)
        rc = _run(monkeypatch, confd, out)
        err = capsys.readouterr().err

        assert rc == 0, err
        assert "WARN:" in err and "cannot be replaced" in err
        assert _is_fresh_metadata(out)
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]

    def test_no_file_and_no_writable_dir_is_one_error_line_no_warn(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """Nothing exists to truncate, so a WARN saying so is noise ahead of
        the real ERROR."""
        out = tmp_path / "meta.json"
        real_write_text = Path.write_text

        def denied(*a, **k):
            raise PermissionError(errno.EACCES, "Permission denied",
                                  str(tmp_path / ".meta.json.xyz.tmp"))

        real_open = os.open

        def write_text(self, *a, **k):
            if str(self) == str(out):
                raise PermissionError(errno.EACCES, "Permission denied", str(out))
            return real_write_text(self, *a, **k)

        def create(path, flags, *a, **k):
            # #4106: no file yet ⇒ the fallback creates it exclusively with
            # os.open, in the directory this case cannot write either.
            if os.fspath(path) == os.path.realpath(out) and flags & os.O_CREAT:
                raise PermissionError(errno.EACCES, "Permission denied", str(out))
            return real_open(path, flags, *a, **k)

        monkeypatch.setattr(tempfile, "mkstemp", denied)
        monkeypatch.setattr(Path, "write_text", write_text)
        monkeypatch.setattr(os, "open", create)
        rc = _run(monkeypatch, confd, out)
        err_lines = capsys.readouterr().err.strip().splitlines()

        assert rc == 2
        assert err_lines == [f"ERROR: cannot write {out}: Permission denied "
                             f"(errno 13) — check the value given to --output (the file is unchanged)"]

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs mkfifo")
    @pytest.mark.parametrize("check", [False, True], ids=["write", "check"])
    def test_a_fifo_output_is_refused_before_it_is_opened(
        self, monkeypatch, confd, tmp_path, capsys, check,
    ):
        """#3982 (owner 2026-11-18): `--output` is an artifact — replaced
        whole, so a stream is not one (#2082 wrote into it in place). Refused
        before the write and before `--check` reads it: nothing blocks on a
        FIFO with no reader. Leave --output out to get the JSON on stdout."""
        import threading
        out = tmp_path / "meta.fifo"
        os.mkfifo(out)
        # A guard, not part of the behaviour: if the tool DID open the FIFO
        # (the refusal gone), give it a writer that closes at once, so the
        # run ends and the assertions below fail instead of the test hanging.
        done = threading.Event()

        def unblock():
            # Every read the tool might make (`--check` reads twice). O_RDWR
            # never blocks on a FIFO (Linux); its close is the EOF.
            wait = 10
            while not done.wait(wait):
                os.close(os.open(out, os.O_RDWR))
                wait = 1
        threading.Thread(target=unblock, daemon=True).start()
        try:
            rc = _run(monkeypatch, confd, out, *(["--check"] if check else []))
        finally:
            done.set()
        assert rc == 2
        assert f"ERROR: cannot write {out}: not a regular file — check the value " \
               "given to --output" in capsys.readouterr().err
        assert stat.S_ISFIFO(os.stat(out).st_mode)

    @pytest.mark.parametrize("code", [errno.ENOSPC, errno.EIO])
    def test_a_failing_fsync_does_not_replace(self, monkeypatch, confd, tmp_path, capsys, code):
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")

        def fsync(fd):
            raise OSError(code, os.strerror(code))

        monkeypatch.setattr(gtm.os, "fsync", fsync)
        rc = _run(monkeypatch, confd, out)

        assert rc == 2
        assert out.read_text(encoding="utf-8") == _PREVIOUS
        assert sorted(p.name for p in tmp_path.iterdir()) == ["conf.d", "meta.json"]

    def test_must_fire_an_fsync_the_filesystem_does_not_support_is_fine(
        self, monkeypatch, confd, tmp_path,
    ):
        out = tmp_path / "meta.json"
        out.write_text(_PREVIOUS, encoding="utf-8")

        def fsync(fd):
            raise OSError(errno.EINVAL, "Invalid argument")

        monkeypatch.setattr(gtm.os, "fsync", fsync)
        assert _run(monkeypatch, confd, out) == 0
        assert _is_fresh_metadata(out)


_DAMAGED = {
    "bad_json": b"{bad",
    "truncated": b'{\n  "tenants": {\n    "ac',
    "array": b"[]",
    "scalar": b"5",
    "null": b"null",
    "non_utf8": b"\xff\xfe",
    "nested_too_deep": b"[" * 100_000,   # json raises RecursionError
}


class TestCheckOnDamagedOutput:
    def test_must_fire_an_up_to_date_file_passes(self, monkeypatch, confd, tmp_path, capsys):
        out = tmp_path / "meta.json"
        assert _run(monkeypatch, confd, out) == 0
        capsys.readouterr()
        assert _run(monkeypatch, confd, out, "--check") == 0
        assert "is up to date" in capsys.readouterr().out

    def test_must_fire_a_stale_file_is_still_outdated_rc1(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        out = tmp_path / "meta.json"
        out.write_text('{"tenants": {}}\n', encoding="utf-8")
        assert _run(monkeypatch, confd, out, "--check") == 1
        err = capsys.readouterr().err
        assert "is outdated" in err
        assert "damaged" not in err

    @pytest.mark.parametrize("value", ["NaN", "Infinity"])
    def test_a_value_json_cannot_carry_is_outdated_rc1_not_a_crash(
        self, monkeypatch, confd, tmp_path, capsys, value,
    ):
        """#3216: `json.loads` reads NaN / Infinity, the one encoder refuses
        them; a hand edit holding one is a file the generator did not write
        — outdated (rc 1), as before the encoder, not a crash."""
        out = tmp_path / "meta.json"
        assert _run(monkeypatch, confd, out) == 0
        doc = json.loads(out.read_text(encoding="utf-8"))
        out.write_text(json.dumps({**doc, "x": float(value.lower().replace("infinity", "inf"))}),
                       encoding="utf-8")
        capsys.readouterr()
        assert _run(monkeypatch, confd, out, "--check") == 1
        assert "is outdated" in capsys.readouterr().err

    @pytest.mark.parametrize("kind", sorted(_DAMAGED) + ["directory"])
    def test_a_damaged_file_is_rc2_damaged_not_outdated(
        self, monkeypatch, confd, tmp_path, capsys, kind,
    ):
        out = tmp_path / "meta.json"
        if kind == "directory":
            out.mkdir()
        else:
            out.write_bytes(_DAMAGED[kind])

        rc = _run(monkeypatch, confd, out, "--check")
        err = capsys.readouterr().err

        assert rc == 2, err
        assert "Traceback" not in err
        assert "outdated" not in err
        if kind == "directory":
            # #3982: the artifact entry's precheck, before the read.
            assert f"ERROR: cannot write {out}: not a regular file" in err
            return
        assert f"ERROR: {out} is damaged:" in err
        assert "Regenerate it by re-running without --check" in err

    def test_the_file_a_failed_write_used_to_leave_is_reported_damaged(
        self, monkeypatch, confd, tmp_path, capsys,
    ):
        """End to end on the ticket's shape: a real good output, cut in half
        the way the old in-place writer left it on ENOSPC."""
        out = tmp_path / "meta.json"
        assert _run(monkeypatch, confd, out) == 0
        body = out.read_bytes()
        out.write_bytes(body[: len(body) // 2])
        capsys.readouterr()

        assert _run(monkeypatch, confd, out, "--check") == 2
        assert "not valid JSON" in capsys.readouterr().err
