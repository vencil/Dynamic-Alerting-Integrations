"""One run writes each output file once, and a file a tool names under an
output directory is never this run's stdout (#3798, #4057).

WHAT THIS IS FOR
----------------
The output entries (``_lib_output``) used to take every write on its own:

* #3798: ``scaffold --from-onboard`` with two tenants wrote
  ``scaffold-report.txt`` once per tenant; the last one won, the stdout
  listed the path twice, rc 0.
* #4057: ``waveform_compile --compile --out D … > D/<id>.vm.txt`` — the file
  the tool named under ``--out`` was this run's stdout, so the entry wrote
  it through stdout (its rule for a file the OPERATOR named that way), and
  the tool's summary line landed in it. rc 0, the output broken.

The run's record of what it wrote lives with the rest of its exit state
(``_lib_exitcodes``; ``run()`` and ``reset_exit_state`` clear it). A regular
file already written this run — under that name or another — is refused
before a byte is written (rc 2 through the caller's usual
``OutputWriteError`` path, the path named). A directory flag
(``output_dir_type``) notes its directory at parse time; a file under it
that is this run's stdout is refused the same way.

WHAT IT DOES NOT SEE
--------------------
* Writes that bypass the output entries (a raw ``open``; da-guard's own
  conf.d batch, written by Go).
* A file written twice through ``append=True``: appending is the point.
* Files that are no regular file (``/dev/null``, a pipe): nothing to lose.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "scripts" / "tools"
sys.path.insert(0, str(TOOLS))

import _lib_exitcodes  # noqa: E402
import _lib_output  # noqa: E402
from _lib_output import OutputWriteError  # noqa: E402
from _lib_validation import output_dir_type  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_run():
    _lib_exitcodes.reset_exit_state()
    with _lib_exitcodes.output_round():
        yield
    _lib_exitcodes.reset_exit_state()


def test_a_second_operator_write_of_one_file_is_refused(tmp_path):
    out = tmp_path / "report.txt"
    _lib_output.write_operator_output(str(out), "first\n", flag="-o")
    with pytest.raises(OutputWriteError, match="already written by this run") as exc:
        _lib_output.write_operator_output(str(out), "second\n", flag="-o")
    assert exc.value.path == str(out)
    assert out.read_text() == "first\n"


def test_another_name_of_the_same_file_is_the_same_file(tmp_path):
    out = tmp_path / "a.txt"
    _lib_output.write_operator_output(str(out), "first\n", flag="-o")
    link = tmp_path / "b.txt"
    os.link(out, link)
    with pytest.raises(OutputWriteError, match="already written by this run"):
        _lib_output.write_operator_output(str(link), "second\n", flag="--other")
    assert out.read_text() == "first\n"


def test_an_artifact_written_twice_is_refused(tmp_path):
    out = tmp_path / "a.yaml"
    _lib_output.write_repo_artifact(out, "x: 1\n", flag="--output")
    with pytest.raises(OutputWriteError, match="already written by this run"):
        _lib_output.write_repo_artifact(out, "x: 2\n", flag="--output")
    with pytest.raises(OutputWriteError, match="already written by this run"):
        _lib_output.write_operator_output(str(out), "x: 3\n", flag="-o")
    assert out.read_text() == "x: 1\n"


def test_one_batch_naming_one_file_twice_writes_nothing(tmp_path):
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    with pytest.raises(OutputWriteError, match="named twice"):
        _lib_output.write_repo_artifacts([(a, "1\n"), (b, "2\n"), (tmp_path / "." / "a.yaml", "3\n")],
                                         flag="--output")
    assert not a.exists() and not b.exists()


def test_appending_twice_is_allowed(tmp_path):
    out = tmp_path / "log.txt"
    _lib_output.write_operator_output(str(out), "1\n", flag="--log", append=True)
    _lib_output.write_operator_output(str(out), "2\n", flag="--log", append=True)
    assert out.read_text() == "1\n2\n"


def test_a_new_run_starts_with_nothing_written(tmp_path):
    out = tmp_path / "report.txt"
    _lib_output.write_operator_output(str(out), "first\n", flag="-o")
    with _lib_exitcodes.output_round():
        _lib_output.write_operator_output(str(out), "second\n", flag="-o")
    assert out.read_text() == "second\n"


def test_outside_a_run_nothing_is_recorded(tmp_path):
    # A library caller (a test, a service loop) writing again and again in
    # one process is not one run.
    _lib_exitcodes.reset_exit_state()
    out = tmp_path / "report.txt"
    _lib_output.write_operator_output(str(out), "first\n", flag="-o")
    _lib_output.write_operator_output(str(out), "second\n", flag="-o")
    assert out.read_text() == "second\n"


def test_run_opens_a_round(tmp_path):
    out = tmp_path / "report.txt"

    def entry():
        _lib_output.write_operator_output(str(out), "first\n", flag="-o")
        _lib_output.write_operator_output_or_die(str(out), "second\n", flag="-o")
        return 0

    _lib_exitcodes.reset_exit_state()
    with pytest.raises(SystemExit) as exc:
        _lib_exitcodes.run(entry)
    assert exc.value.code == 2
    assert out.read_text() == "first\n"


def test_two_different_files_are_fine(tmp_path):
    _lib_output.write_operator_output(str(tmp_path / "a"), "a\n", flag="-o")
    _lib_output.write_operator_output(str(tmp_path / "b"), "b\n", flag="-o")


# -- #4057: a file under an output directory that is this run's stdout --------

_SNIPPET = """
import sys
sys.path.insert(0, sys.argv[1])
import _lib_output
from _lib_validation import output_dir_type
d = output_dir_type()(sys.argv[2])
try:
    _lib_output.write_operator_output(sys.argv[3], "the file\\n", flag="--out")
except _lib_output.OutputWriteError as exc:
    print(exc, file=sys.stderr)
    sys.exit(2)
print("the tool's own summary")
"""


def _write_under(d: Path, target: Path, *, note_dir: bool = True):
    with open(target, "w", encoding="utf-8") as stdout:
        return subprocess.run(
            [sys.executable, "-c", _SNIPPET if note_dir
             else _SNIPPET.replace("d = output_dir_type()(sys.argv[2])", ""),
             str(TOOLS), str(d), str(target)],
            stdout=stdout, stderr=subprocess.PIPE, text=True, encoding="utf-8", timeout=60, check=False)


def test_a_file_under_an_output_directory_that_is_stdout_is_refused(tmp_path):
    d = tmp_path / "out"
    d.mkdir()
    target = d / "x.txt"
    r = _write_under(d, target)
    assert r.returncode == 2, r.stderr
    assert "standard output" in r.stderr and str(target) in r.stderr, r.stderr


def test_a_file_the_operator_named_as_stdout_is_still_stdout(tmp_path):
    # The single-file rule (#3107 v2) is unchanged: `-o F > F` is `-`.
    target = tmp_path / "x.txt"
    r = _write_under(tmp_path / "unrelated", target, note_dir=False)
    assert r.returncode == 0, r.stderr
    assert target.read_text(encoding="utf-8") == "the file\nthe tool's own summary\n"


def test_output_dir_type_notes_its_directory(tmp_path):
    output_dir_type()(str(tmp_path / "d"))
    assert os.path.realpath(tmp_path / "d") in _lib_exitcodes.output_dirs()


# -- the reported tools ----------------------------------------------------------

_FIXDIR = REPO_ROOT / "tests" / "dx" / "fixtures" / "waveform"


def test_waveform_compile_into_its_own_stdout_is_refused(tmp_path):
    pytest.importorskip("jsonschema")
    pack = _FIXDIR / "selftest_service_up.yaml"
    d = tmp_path / "E"
    d.mkdir()
    target = d / "selftest-service-up.vm.txt"
    with open(target, "w", encoding="utf-8") as stdout:
        r = subprocess.run(
            [sys.executable, str(TOOLS / "dx" / "waveform_compile.py"), "--compile",
             "--out", str(d), "--allow-selftest", str(pack)],
            stdout=stdout, stderr=subprocess.PIPE, text=True, encoding="utf-8", timeout=120, check=False)
    assert r.returncode == 2, r.stderr
    assert str(target) in r.stderr, r.stderr
    assert "OK:" not in target.read_text(encoding="utf-8")


def test_scaffold_from_onboard_keeps_every_tenants_report(tmp_path, da_guard_env):
    fixture = REPO_ROOT / "tests/shared/_fault_injection/fixtures/scaffold-from-onboard/live.json"
    out = tmp_path / "scaffold_output"
    r = subprocess.run(
        [sys.executable, str(TOOLS / "ops" / "scaffold_tenant.py"), "--from-onboard",
         str(fixture), "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=120, check=False, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    report = (out / "scaffold-report.txt").read_text(encoding="utf-8")
    assert "# Scaffold Report — tenant-x" in report, report
    assert "# Scaffold Report — tenant-y" in report, report
    assert r.stdout.count("scaffold-report.txt") == 1, r.stdout
