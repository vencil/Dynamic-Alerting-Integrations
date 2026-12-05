"""vendor_download.sh pins every file it downloads (#4528).

The script fetches third-party JavaScript that the portal image ships for
offline use. Two ways it used to go wrong silently:

* ``curl`` without ``-f`` saves an HTTP error page as the file and exits 0, so
  a 404 became ``react.production.min.js`` containing HTML.
* Nothing checked the bytes, so a CDN serving different content went straight
  into the release image.

What is downloaded is read from the script's own ``RESOURCES`` table, never
from a list written here: a row without a sha256 is a red test, and so is a
literal URL anywhere in the script that is not a table row. A URL assembled
at runtime (from variables) is not seen by that check.

The behavioural tests put a fake ``curl`` first on PATH, so they run offline.
The real sha256 values are checked only by an actual download
(``make vendor-download``), which these tests do not do.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "tools" / "vendor_download.sh"
_TABLE = re.compile(r"<<'RESOURCES'\n(.*?)\nRESOURCES\n", re.S)
_SHA = re.compile(r"[0-9a-f]{64}")

_FAKE_CURL = r"""#!/usr/bin/env bash
# Stand-in for curl: honours -o and -f the way curl does, never touches the network.
out=""; fail=0; url=""
while (( $# )); do
  case "$1" in
    -o) out="$2"; shift ;;
    --proto|--proto-redir) shift ;;
    --fail|--fail-with-body) fail=1 ;;
    --*) ;;
    -*) if [[ "$1" == *f* ]]; then fail=1; fi ;;
    *) url="$1" ;;
  esac
  shift
done
case "$FAKE_CURL_MODE" in
  junk) printf 'not the pinned bytes\n' > "$out" ;;
  http_error)
    # curl -f exits 22 on an HTTP error and writes no body; without -f it
    # saves the error page and exits 0.
    if (( fail )); then exit 22; fi
    printf '<html>404 Not Found</html>\n' > "$out" ;;
  serve) printf 'content of %s\n' "${url##*/}" > "$out" ;;
  *) echo "fake curl: unknown FAKE_CURL_MODE" >&2; exit 99 ;;
esac
"""


def _script_text(path: Path = _SCRIPT) -> str:
    return path.read_text(encoding="utf-8")


def _rows(text: str) -> list[list[str]]:
    m = _TABLE.search(text)
    assert m, "vendor_download.sh has no <<'RESOURCES' ... RESOURCES table"
    rows = [line.split() for line in m.group(1).splitlines() if line.strip()]
    assert rows, "the RESOURCES table is empty"
    return rows


def _served(url: str) -> bytes:
    """What the fake curl writes in ``serve`` mode for ``url``."""
    return f"content of {url.rsplit('/', 1)[-1]}\n".encode()


def _bash() -> str:
    return shutil.which("bash") or pytest.skip("bash is not on PATH")


def _run(script: Path, vendor: Path, tmp_path: Path, mode: str, *argv: str
         ) -> subprocess.CompletedProcess[str]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(exist_ok=True)
    curl = fake_bin / "curl"
    curl.write_text(_FAKE_CURL, encoding="utf-8")
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PATH=f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
               DA_VENDOR_DIR=str(vendor), FAKE_CURL_MODE=mode)
    return subprocess.run([_bash(), str(script), *argv], cwd=tmp_path, env=env,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=60, check=False)


def _served_copy(tmp_path: Path) -> Path:
    """The real script with each row's sha256 replaced by the sha256 of what
    the fake curl serves for that URL. Everything else, including the
    download and verify code, is the script as committed."""
    text = _script_text()
    table = _TABLE.search(text)
    assert table
    lines = []
    for line in table.group(1).splitlines():
        file, sha, url = line.split()
        lines.append(line.replace(sha, hashlib.sha256(_served(url)).hexdigest()))
    copy = tmp_path / "vendor_download.sh"
    copy.write_text(text[:table.start(1)] + "\n".join(lines) + text[table.end(1):],
                    encoding="utf-8")
    return copy


def _leftovers(vendor: Path) -> list[str]:
    return sorted(p.name for p in vendor.iterdir()) if vendor.exists() else []


# ── static: derived from the script text ────────────────────────────────────


def test_every_resource_row_pins_a_sha256() -> None:
    bad = [row for row in _rows(_script_text())
           if len(row) != 3 or not _SHA.fullmatch(row[1]) or not row[2].startswith("https://")]
    assert not bad, f"rows not of the form '<file> <sha256> <https url>': {bad}"


def test_every_url_in_the_script_is_a_pinned_row() -> None:
    """A URL outside the table would be a download with no sha256 next to it."""
    text = _script_text()
    pinned = {row[2] for row in _rows(text)}
    stray = sorted(set(re.findall(r"https?://[^\s'\"]+", text)) - pinned)
    assert not stray, f"URLs in vendor_download.sh that are not RESOURCES rows: {stray}"


def _curl_calls(text: str) -> list[list[str]]:
    calls = []
    for line in text.splitlines():
        if not re.search(r"\bcurl\b", line):
            continue
        tokens = shlex.split(line, comments=True)
        for i, tok in enumerate(tokens):
            if tok == "curl":
                args = []
                for arg in tokens[i + 1:]:
                    if arg in {";", "&&", "||", "|", "then"}:
                        break
                    args.append(arg)
                calls.append(args)
    return calls


def _has_fail_flag(args: list[str]) -> bool:
    return any(a in {"-f", "--fail", "--fail-with-body"}
               or (re.fullmatch(r"-[A-Za-z]+", a) and "f" in a) for a in args)


def test_every_curl_call_fails_on_http_errors() -> None:
    calls = _curl_calls(_script_text())
    assert calls, "found no curl call in vendor_download.sh — the parser no longer sees it"
    other = [line for line in _script_text().splitlines()
             if re.search(r"\b(wget|aria2c)\b", line.split("#", 1)[0])]
    assert not other, f"a downloader this test does not inspect: {other}"
    missing = [c for c in calls if not _has_fail_flag(c)]
    assert not missing, f"curl without -f/--fail (an HTTP error page would be saved): {missing}"


def test_fail_flag_detector_sees_the_old_call() -> None:
    """The pre-#4528 call: the detector must call it unprotected."""
    assert _curl_calls('  curl -sL "$url" -o "$VENDOR_DIR/$file"') == [["-sL", "$url", "-o", "$VENDOR_DIR/$file"]]
    assert not _has_fail_flag(["-sL", "$url", "-o", "x"])
    assert _has_fail_flag(["-fsSL", "$url"])


def test_print_urls_reads_the_same_table() -> None:
    proc = subprocess.run([_bash(), str(_SCRIPT), "--print-urls"], cwd=_REPO,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=30, check=True)
    printed = sorted(proc.stdout.splitlines())
    assert printed == sorted(f"{row[0]} {row[2]}" for row in _rows(_script_text()))


# ── behavioural: fake curl on PATH, offline ─────────────────────────────────


def test_wrong_bytes_fail_and_leave_nothing(tmp_path: Path) -> None:
    vendor = tmp_path / "vendor"
    proc = _run(_SCRIPT, vendor, tmp_path, "junk")
    assert proc.returncode != 0, proc.stdout
    assert "sha256 mismatch" in proc.stderr, proc.stderr
    assert _leftovers(vendor) == [], "a file that failed its sha256 check was left behind"


def test_http_error_fails_as_a_download_error(tmp_path: Path) -> None:
    """With -f, curl itself fails; without it the error page would reach the
    sha256 check instead, so the message tells the two apart."""
    vendor = tmp_path / "vendor"
    proc = _run(_SCRIPT, vendor, tmp_path, "http_error")
    assert proc.returncode != 0, proc.stdout
    assert "download failed" in proc.stderr, proc.stderr
    assert _leftovers(vendor) == []


def test_matching_bytes_are_installed_and_checked(tmp_path: Path) -> None:
    script = _served_copy(tmp_path)
    vendor = tmp_path / "vendor"
    proc = _run(script, vendor, tmp_path, "serve")
    assert proc.returncode == 0, proc.stderr
    rows = _rows(_script_text(script))
    assert _leftovers(vendor) == sorted([".gitignore", *(row[0] for row in rows)])
    for file, _sha, url in rows:
        assert (vendor / file).read_bytes() == _served(url)

    check = _run(script, vendor, tmp_path, "serve", "--check")
    assert check.returncode == 0, check.stdout

    (vendor / rows[0][0]).write_bytes(b"tampered\n")
    check = _run(script, vendor, tmp_path, "serve", "--check")
    assert check.returncode == 1, check.stdout
    assert "does not match" in check.stdout, check.stdout


def test_a_bad_download_does_not_replace_a_good_file(tmp_path: Path) -> None:
    script = _served_copy(tmp_path)
    vendor = tmp_path / "vendor"
    assert _run(script, vendor, tmp_path, "serve").returncode == 0
    before = {p.name: p.read_bytes() for p in vendor.iterdir()}
    proc = _run(script, vendor, tmp_path, "junk")
    assert proc.returncode != 0
    assert {p.name: p.read_bytes() for p in vendor.iterdir()} == before


def test_a_vendor_path_with_a_backslash_still_verifies(tmp_path: Path) -> None:
    r"""GNU sha256sum, given a file name containing ``\``, prefixes its output
    with ``\``; hashing stdin keeps the digest clean for any path."""
    script = _served_copy(tmp_path)
    vendor = tmp_path / "vendor\\dir"
    proc = _run(script, vendor, tmp_path, "serve")
    assert proc.returncode == 0, proc.stderr
    check = _run(script, vendor, tmp_path, "serve", "--check")
    assert check.returncode == 0, check.stdout


def test_a_stray_vendor_dir_in_the_environment_is_ignored(tmp_path: Path) -> None:
    """Only the namespaced DA_VENDOR_DIR redirects the script; a VENDOR_DIR
    left in a developer's shell must not."""
    stray = tmp_path / "stray"
    stray.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "DA_VENDOR_DIR"}
    env["VENDOR_DIR"] = str(stray)
    proc = subprocess.run([_bash(), str(_SCRIPT), "--check"], cwd=tmp_path, env=env,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=30, check=False)
    assert str(stray) not in proc.stdout, proc.stdout
    assert "docs/assets/vendor" in proc.stdout, proc.stdout
