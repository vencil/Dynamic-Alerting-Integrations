#!/usr/bin/env python3
"""test_bump_playbook_versions — playbook verified-at-version 寫入工具測試。

覆蓋：
  1. 正常 bump（UPDATED / OK / MISSING 三種狀態）
  2. --check 模式：exit code + 不寫檔
  3. --dry-run 模式：不寫檔 + 列印
  4. Idempotent：重跑無變化
  5. Front-matter 其他欄位保留不動
  6. CRLF / LF line ending 保留
"""

from __future__ import annotations

from pathlib import Path

import os

import pytest

import bump_playbook_versions as bpv  # noqa: E402


# ── helpers ────────────────────────────────────────────────────────────

FRONTMATTER_TEMPLATE = """---
title: "Sample Playbook"
tags: [documentation]
audience: [all]
version: v2.7.0
verified-at-version: {verified}
lang: zh
---
# Sample

Body.
"""


def _make_playbook_tree(tmp_path: Path, verified_by_name: dict) -> Path:
    """Create a fake repo root with the 4 canonical playbooks under
    `docs/internal/` using the provided verified-at-version values.
    """
    (tmp_path / ".git").mkdir()
    internal = tmp_path / "docs" / "internal"
    internal.mkdir(parents=True)
    for rel in bpv.PLAYBOOK_PATHS:
        name = Path(rel).name
        verified = verified_by_name.get(name, "v2.7.0")
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(
            FRONTMATTER_TEMPLATE.format(verified=verified),
            encoding="utf-8",
            newline="",
        )
    return tmp_path


def _run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    repo_root: Path,
    *args: str,
) -> tuple[int, str, str]:
    """Invoke main() in-process so coverage.py captures execution.

    Returns (exit_code, stdout, stderr). SystemExit from argparse is
    handled transparently.
    """
    monkeypatch.chdir(repo_root)
    # #2852: the root is the tool's own tree, not the cwd's; point it here.
    monkeypatch.setattr(bpv, "find_repo_root", lambda: repo_root)
    monkeypatch.setattr(
        bpv.sys, "argv",
        ["bump_playbook_versions.py", *args],
    )
    try:
        exit_code = bpv.main()
    except SystemExit as exc:
        exit_code = int(exc.code) if exc.code is not None else 0
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err


# ── TestApplyBump ──────────────────────────────────────────────────────


class TestApplyBump:
    """Unit tests for bpv.apply_bump() — the per-file writer."""

    def test_updates_stale_version(self, tmp_path):
        f = tmp_path / "pb.md"
        f.write_text(
            FRONTMATTER_TEMPLATE.format(verified="v2.7.0"),
            encoding="utf-8",
            newline="",
        )
        status, detail = bpv.apply_bump(f, "v2.8.0", write=True)
        assert status == "UPDATED"
        assert "v2.7.0" in detail and "v2.8.0" in detail
        assert "verified-at-version: v2.8.0" in f.read_text(encoding="utf-8")

    def test_ok_when_already_at_target(self, tmp_path):
        f = tmp_path / "pb.md"
        f.write_text(
            FRONTMATTER_TEMPLATE.format(verified="v2.8.0"),
            encoding="utf-8",
            newline="",
        )
        status, _ = bpv.apply_bump(f, "v2.8.0", write=True)
        assert status == "OK"

    def test_check_mode_does_not_write(self, tmp_path):
        f = tmp_path / "pb.md"
        original = FRONTMATTER_TEMPLATE.format(verified="v2.7.0")
        f.write_text(original, encoding="utf-8", newline="")
        status, _ = bpv.apply_bump(f, "v2.8.0", write=False)
        assert status == "UPDATED"
        assert f.read_text(encoding="utf-8") == original

    def test_missing_field_reported(self, tmp_path):
        f = tmp_path / "pb.md"
        f.write_text(
            "---\ntitle: x\nversion: v2.7.0\n---\nbody\n",
            encoding="utf-8",
            newline="",
        )
        status, _ = bpv.apply_bump(f, "v2.8.0", write=True)
        assert status == "MISSING"

    def test_no_frontmatter_reported(self, tmp_path):
        f = tmp_path / "pb.md"
        f.write_text("# Heading\n\nbody\n", encoding="utf-8", newline="")
        status, _ = bpv.apply_bump(f, "v2.8.0", write=True)
        assert status == "MISSING"

    def test_preserves_other_frontmatter_keys(self, tmp_path):
        f = tmp_path / "pb.md"
        f.write_text(
            FRONTMATTER_TEMPLATE.format(verified="v2.7.0"),
            encoding="utf-8",
            newline="",
        )
        bpv.apply_bump(f, "v2.8.0", write=True)
        text = f.read_text(encoding="utf-8")
        assert "title: \"Sample Playbook\"" in text
        assert "version: v2.7.0" in text
        assert "lang: zh" in text

    def test_preserves_lf_line_endings(self, tmp_path):
        f = tmp_path / "pb.md"
        content = FRONTMATTER_TEMPLATE.format(verified="v2.7.0")
        f.write_text(content, encoding="utf-8", newline="")
        bpv.apply_bump(f, "v2.8.0", write=True)
        raw = f.read_bytes()
        assert b"\r\n" not in raw
        assert b"\n" in raw

    def test_preserves_crlf_line_endings(self, tmp_path):
        f = tmp_path / "pb.md"
        content = FRONTMATTER_TEMPLATE.format(verified="v2.7.0").replace(
            "\n", "\r\n"
        )
        f.write_bytes(content.encode("utf-8"))
        bpv.apply_bump(f, "v2.8.0", write=True)
        raw = f.read_bytes()
        # The updated verified-at-version line must end with CRLF as well.
        assert b"verified-at-version: v2.8.0\r\n" in raw

    def test_idempotent(self, tmp_path):
        f = tmp_path / "pb.md"
        f.write_text(
            FRONTMATTER_TEMPLATE.format(verified="v2.7.0"),
            encoding="utf-8",
            newline="",
        )
        bpv.apply_bump(f, "v2.8.0", write=True)
        status, _ = bpv.apply_bump(f, "v2.8.0", write=True)
        assert status == "OK"


# ── TestCLI ────────────────────────────────────────────────────────────


class TestCLI:
    """In-process main() exercises — covers CLI surface + argparse branches."""

    def test_bumps_all_four_playbooks(self, tmp_path, monkeypatch, capsys):
        repo = _make_playbook_tree(tmp_path, {})
        exit_code, stdout, _ = _run_cli(
            monkeypatch, capsys, repo, "--to", "v2.8.0"
        )
        assert exit_code == 0
        assert "Bumped 4 playbook(s)" in stdout
        for rel in bpv.PLAYBOOK_PATHS:
            text = (repo / rel).read_text(encoding="utf-8")
            assert "verified-at-version: v2.8.0" in text

    def test_check_passes_when_clean(self, tmp_path, monkeypatch, capsys):
        repo = _make_playbook_tree(
            tmp_path,
            {Path(rel).name: "v2.8.0" for rel in bpv.PLAYBOOK_PATHS},
        )
        exit_code, stdout, _ = _run_cli(
            monkeypatch, capsys, repo, "--to", "v2.8.0", "--check"
        )
        assert exit_code == 0
        assert "All 4 playbooks at v2.8.0" in stdout

    def test_check_fails_when_stale(self, tmp_path, monkeypatch, capsys):
        repo = _make_playbook_tree(
            tmp_path,
            {Path(rel).name: "v2.7.0" for rel in bpv.PLAYBOOK_PATHS},
        )
        exit_code, _, stderr = _run_cli(
            monkeypatch, capsys, repo, "--to", "v2.8.0", "--check"
        )
        assert exit_code == 1
        assert "4 playbook(s) need bump" in stderr

    def test_check_fails_when_file_missing_field(
        self, tmp_path, monkeypatch, capsys
    ):
        """--check should exit 1 not only on stale but also on missing
        verified-at-version field (maintainer visibility).
        """
        repo = _make_playbook_tree(tmp_path, {})
        # Strip the field from one playbook to simulate a rot state.
        target = repo / bpv.PLAYBOOK_PATHS[0]
        target.write_text(
            "---\ntitle: x\nversion: v2.7.0\n---\nbody\n",
            encoding="utf-8",
            newline="",
        )
        exit_code, _, stderr = _run_cli(
            monkeypatch, capsys, repo, "--to", "v2.7.0", "--check"
        )
        assert exit_code == 1
        assert "missing field" in stderr

    def test_dry_run_no_write(self, tmp_path, monkeypatch, capsys):
        repo = _make_playbook_tree(
            tmp_path,
            {Path(rel).name: "v2.7.0" for rel in bpv.PLAYBOOK_PATHS},
        )
        before = (repo / bpv.PLAYBOOK_PATHS[0]).read_text(encoding="utf-8")
        exit_code, stdout, _ = _run_cli(
            monkeypatch, capsys, repo, "--to", "v2.8.0", "--dry-run"
        )
        assert exit_code == 0
        assert "would update" in stdout
        after = (repo / bpv.PLAYBOOK_PATHS[0]).read_text(encoding="utf-8")
        assert before == after

    def test_rejects_bad_version_format(
        self, tmp_path, monkeypatch, capsys
    ):
        repo = _make_playbook_tree(tmp_path, {})
        exit_code, _, stderr = _run_cli(
            monkeypatch, capsys, repo, "--to", "2.8", "--check"
        )
        assert exit_code == 2
        assert "must match vX.Y.Z" in stderr

    def test_accepts_version_without_v_prefix(
        self, tmp_path, monkeypatch, capsys
    ):
        repo = _make_playbook_tree(
            tmp_path,
            {Path(rel).name: "v2.7.0" for rel in bpv.PLAYBOOK_PATHS},
        )
        exit_code, _, _ = _run_cli(
            monkeypatch, capsys, repo, "--to", "2.8.0"
        )
        assert exit_code == 0
        text = (repo / bpv.PLAYBOOK_PATHS[0]).read_text(encoding="utf-8")
        assert "verified-at-version: v2.8.0" in text

    def test_reports_missing_file(self, tmp_path, monkeypatch, capsys):
        """Unknown playbook path should be reported as MISSING (file not
        found) without crashing the tool."""
        (tmp_path / ".git").mkdir()
        (tmp_path / "docs" / "internal").mkdir(parents=True)
        # Deliberately skip creating playbook files.
        exit_code, stdout, stderr = _run_cli(
            monkeypatch, capsys, tmp_path, "--to", "v2.8.0"
        )
        assert exit_code == 0
        # All 4 paths missing → one MISSING row each in stdout summary.
        assert stdout.count("MISSING") == 4
        assert "4 playbook(s) lack" in stderr


# ── TestApplyBumpEdgeCases ─────────────────────────────────────────────


class TestApplyBumpEdgeCases:
    """Cover defensive branches in apply_bump()."""

    def test_handles_read_oserror(self, tmp_path, monkeypatch):
        """read_bytes() raising OSError is a caller-error (unreadable file),
        not a propagated exception. #452/#737: CALLER_ERROR, not MISSING."""
        target = tmp_path / "missing.md"
        # File does not exist → read_bytes raises FileNotFoundError.
        status, detail = bpv.apply_bump(target, "v2.8.0", write=True)
        assert status == "CALLER_ERROR"
        assert "read error" in detail

    def test_handles_undecodable_bytes(self, tmp_path):
        """Non-UTF-8 bytes are a caller-error (malformed input), not a
        UnicodeDecodeError crash. #452/#737: CALLER_ERROR, not MISSING."""
        f = tmp_path / "binary.md"
        f.write_bytes(b"\xff\xfe\x00binary garbage")
        status, detail = bpv.apply_bump(f, "v2.8.0", write=True)
        assert status == "CALLER_ERROR"
        assert "decode error" in detail

    def test_unterminated_frontmatter_reported(self, tmp_path):
        """`---` at top but no closing `---` → MISSING."""
        f = tmp_path / "pb.md"
        f.write_text(
            "---\ntitle: x\nverified-at-version: v2.7.0\n\n# no end marker\n",
            encoding="utf-8",
            newline="",
        )
        status, _ = bpv.apply_bump(f, "v2.8.0", write=True)
        assert status == "MISSING"


# ── TestFindRepoRoot ───────────────────────────────────────────────────


class TestFindRepoRoot:
    """#2852: the root is this tool's own tree, never the cwd's `.git`."""

    def test_a_cwd_inside_another_repo_does_not_move_it(self, tmp_path, monkeypatch):
        (tmp_path / ".git").mkdir()
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)
        monkeypatch.chdir(nested)
        assert bpv.find_repo_root() == Path(bpv.__file__).resolve().parents[3]


# ── TestNormalizeVersion ───────────────────────────────────────────────


class TestNormalizeVersion:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("v2.8.0", "v2.8.0"),
            ("2.8.0", "v2.8.0"),
            ("  v2.8.0  ", "v2.8.0"),
        ],
    )
    def test_normalizes(self, raw, expected):
        assert bpv._normalize_version(raw) == expected


# ── #3981: every playbook is judged before the first is written ────────

def test_a_refused_playbook_leaves_the_others_alone(tmp_path, monkeypatch, capsys):
    """The entry refuses the last playbook at the write (a refusal injected at
    `check_repo_artifact`: a directory or FIFO is already a CALLER_ERROR at
    the read): rc 2, one line, and the playbooks ahead of it keep their text
    — the bare loop wrote each as it went. #4250: the judgement is
    `write_repo_artifacts`' now, so it is refused there."""
    import _lib_output
    from _lib_output import OutputWriteError
    root = _make_playbook_tree(tmp_path, {})
    before = {rel: (root / rel).read_bytes() for rel in bpv.PLAYBOOK_PATHS}
    last = root / bpv.PLAYBOOK_PATHS[-1]
    real_check = _lib_output.check_repo_artifact

    def refuse_last(path, **kw):
        if Path(path) == last:
            raise OutputWriteError(path, OSError(13, "Permission denied"))
        return real_check(path, **kw)
    monkeypatch.setattr(_lib_output, "check_repo_artifact", refuse_last)
    rc, _out, err = _run_cli(monkeypatch, capsys, root, "--to", "v2.8.0")
    assert rc == 2, err
    assert err.strip().splitlines() == [
        f"ERROR: cannot write {last}: Permission denied (errno 13)"
        " — internal output path, this is a bug or an unwritable workspace"], err
    assert {rel: (root / rel).read_bytes() for rel in bpv.PLAYBOOK_PATHS} == before


def test_a_playbook_that_is_a_fifo_is_a_caller_error_and_nothing_is_written(
        tmp_path, monkeypatch, capsys):
    """A FIFO among the playbooks blocked the read forever, the playbooks
    ahead of it already rewritten."""
    import signal
    if not hasattr(os, "mkfifo") or not hasattr(signal, "SIGALRM"):
        pytest.skip("no FIFO / SIGALRM on this platform")
    root = _make_playbook_tree(tmp_path, {})
    last = root / bpv.PLAYBOOK_PATHS[-1]
    last.unlink()
    os.mkfifo(last)
    first = root / bpv.PLAYBOOK_PATHS[0]
    before = first.read_bytes()

    def hung(signum, frame):
        raise AssertionError("blocked on the FIFO")
    prev = signal.signal(signal.SIGALRM, hung)
    signal.alarm(20)
    try:
        rc, _out, err = _run_cli(monkeypatch, capsys, root, "--to", "v2.8.0")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)
    assert rc == 2, err
    assert first.read_bytes() == before


def test_crlf_survives_the_bump(tmp_path):
    """Bytes go through the entry as given: a CRLF playbook stays CRLF."""
    f = tmp_path / "p.md"
    f.write_bytes(FRONTMATTER_TEMPLATE.format(verified="v2.7.0").replace("\n", "\r\n").encode())
    assert bpv.apply_bump(f, "v2.8.0", write=True)[0] == "UPDATED"
    data = f.read_bytes()
    assert b"verified-at-version: v2.8.0\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")


def test_playbooks_written_before_a_refusal_are_named(tmp_path, monkeypatch, capsys):
    """#4312 review: a refusal at the second write (one that passed the
    judgement — a full disk) leaves the first bumped — and named, in the
    error line (#4250: the `wrote` lines are printed once all are written)."""
    import _lib_output
    from _lib_output import OutputWriteError
    root = _make_playbook_tree(tmp_path, {})
    second = root / bpv.PLAYBOOK_PATHS[1]
    real = _lib_output.write_repo_artifact

    def refuse_second(path, data, **kw):
        if Path(path) == second:
            raise OutputWriteError(path, OSError(13, "Permission denied"))
        return real(path, data, **kw)
    monkeypatch.setattr(_lib_output, "write_repo_artifact", refuse_second)
    rc, _out, err = _run_cli(monkeypatch, capsys, root, "--to", "v2.8.0")
    assert rc == 2
    assert f"already written, not rolled back: {root / bpv.PLAYBOOK_PATHS[0]}" in err
