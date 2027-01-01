"""The Go binaries the da-tools image bundles are listed once.

THE list is components/da-tools/app/go-binaries.txt, read through
scripts/ops/da_tools_go_binaries.sh by build.sh (builds them), the Makefile's
docker-build-all and the two image-build workflows (stub them) and release.yaml
(cross-compiles the released ones). The Dockerfile cannot run a script before
its COPY lines, so its COPYs are held to the list here; every other consumer
is held to calling the helper rather than spelling the names again.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER = REPO_ROOT / "scripts" / "ops" / "da_tools_go_binaries.sh"
LIST = REPO_ROOT / "components" / "da-tools" / "app" / "go-binaries.txt"
DOCKERFILE = REPO_ROOT / "components" / "da-tools" / "app" / "Dockerfile"

#: Every file that builds, stubs or publishes the bundled binaries.
CONSUMERS = (
    "components/da-tools/app/build.sh",
    "Makefile",
    ".github/workflows/component-docker-build.yaml",
    ".github/workflows/nightly-image-scan.yaml",
    ".github/workflows/release.yaml",
)

pytestmark = pytest.mark.skipif(shutil.which("sh") is None or shutil.which("awk") is None,
                                reason="needs a POSIX sh and awk")


def _run(*args: str, helper: Path = HELPER) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(helper), *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)


def _rows() -> "list[list[str]]":
    return [line.split() for line in LIST.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def test_the_helper_reads_the_list():
    rows = _rows()
    assert rows, "go-binaries.txt lists nothing"
    names = [r[0] for r in rows]
    assert _run().stdout.split() == names
    assert _run("--released").stdout.split() == [r[0] for r in rows if r[4] == "yes"]
    assert [line.split() for line in _run("--rows").stdout.splitlines()] == rows


def test_every_listed_module_and_package_exists():
    for name, module, package, _stamp, _released in _rows():
        gomod = REPO_ROOT / module / "go.mod"
        assert gomod.is_file(), (name, module)
        if package.startswith("."):
            assert (REPO_ROOT / module / package).is_dir(), (name, package)
        else:  # an import path: a `tool` of that module, so go.sum covers it
            assert f"\ntool {package}\n" in gomod.read_text(encoding="utf-8"), (name, package)


def test_the_dockerfile_copies_exactly_the_listed_binaries():
    """Each one, for the build's own arch, to /usr/local/bin under its name."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    copied = re.findall(r"^COPY ([a-z0-9-]+)\.\$\{TARGETARCH\} /usr/local/bin/(\S+)$",
                        text, re.M)
    assert copied, "the Dockerfile COPY shape changed — this parity check reads nothing"
    assert all(src == dst for src, dst in copied), copied
    assert sorted(src for src, _ in copied) == sorted(r[0] for r in _rows())


def _text(rel: str) -> str:
    """A consumer's text; the Makefile's is every file make reads for it (#5021)."""
    if rel == "Makefile":
        return _lib_makefile.text(REPO_ROOT)
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


@pytest.mark.parametrize("rel", CONSUMERS)
def test_each_consumer_asks_the_helper(rel):
    assert "da_tools_go_binaries.sh" in _text(rel)


@pytest.mark.parametrize("rel", CONSUMERS)
def test_no_consumer_loops_over_spelled_out_names(rel):
    """A `for b in da-guard da-parser …` beside the helper call is a second
    list: it is how da-read went missing from the workflow stubs once."""
    text = _text(rel)
    loops = re.findall(r"\bfor\s+\$*\w+\s+in\s+[\"']?(?:da-[a-z]|promtool)", text)
    assert not loops, loops


def test_release_publishes_only_the_released_ones():
    """release.yaml builds and packages the rows marked released; the image's
    internal readers are not published as static binaries."""
    text = (REPO_ROOT / ".github/workflows/release.yaml").read_text(encoding="utf-8")
    calls = re.findall(r"da_tools_go_binaries\.sh\"?\s*(--\w+)?", text)
    assert calls, "release.yaml no longer asks the helper"
    for flag in calls:
        assert flag in ("--released", "--rows"), calls
    # the cross-compile reads --rows (module and package) and skips the rest
    assert '[ "$RELEASED" = yes ] || continue' in text


@pytest.mark.parametrize("body,why", [
    ("da-x  m  ./p  yes\n", "four columns"),
    ("da-x  m  ./p  maybe  no\n", "stamp is not yes/no"),
    ("da-x  m  ./p  yes  sometimes\n", "released is not yes/no"),
    ("# only a comment\n", "names nothing"),
])
def test_a_bad_list_exits_two_and_prints_nothing(tmp_path, body, why):
    """A caller looping over an empty or partial answer would build or stub
    nothing and still pass."""
    helper = tmp_path / "scripts" / "ops" / "da_tools_go_binaries.sh"
    helper.parent.mkdir(parents=True)
    shutil.copy(HELPER, helper)
    lst = tmp_path / "components" / "da-tools" / "app" / "go-binaries.txt"
    lst.parent.mkdir(parents=True)
    lst.write_text(body, encoding="utf-8")
    proc = _run(helper=helper)
    assert proc.returncode == 2, why
    assert proc.stdout == "", why
    assert proc.stderr.strip(), why


def test_a_missing_list_exits_two(tmp_path):
    helper = tmp_path / "scripts" / "ops" / "da_tools_go_binaries.sh"
    helper.parent.mkdir(parents=True)
    shutil.copy(HELPER, helper)
    proc = _run(helper=helper)
    assert (proc.returncode, proc.stdout) == (2, "")
    assert "missing" in proc.stderr


def test_an_unknown_flag_exits_two():
    assert _run("--everything").returncode == 2


def test_a_released_filter_that_matches_nothing_exits_two(tmp_path):
    helper = tmp_path / "scripts" / "ops" / "da_tools_go_binaries.sh"
    helper.parent.mkdir(parents=True)
    shutil.copy(HELPER, helper)
    lst = tmp_path / "components" / "da-tools" / "app" / "go-binaries.txt"
    lst.parent.mkdir(parents=True)
    lst.write_text("da-x  m  ./p  yes  no\n", encoding="utf-8")
    assert _run(helper=helper).stdout.split() == ["da-x"]
    proc = _run("--released", helper=helper)
    assert (proc.returncode, proc.stdout) == (2, "")
