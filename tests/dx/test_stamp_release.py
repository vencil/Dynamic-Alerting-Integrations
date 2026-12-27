"""Tests for scripts/tools/dx/stamp_release.py (ADR-504)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

import stamp_release as sr
from _lib_compat import DEV_VERSION, SEMVER_PATTERN

REPO_ROOT = Path(__file__).resolve().parents[2]

VERSION = "2027.1.0"

#: What a release must fill in. The tool finds files by the placeholder, so a
#: file that lost it would drop out in silence; these are the ones a wrong
#: version in which breaks an install.
MUST_BE_STAMPED = {
    "components/da-tools/app/VERSION": f"{VERSION}\n",
    "helm/threshold-exporter/Chart.yaml": f'appVersion: "{VERSION}"',
    "helm/da-portal/Chart.yaml": f'appVersion: "{VERSION}"',
    "helm/tenant-api/Chart.yaml": f'appVersion: "{VERSION}"',
    "helm/tenant-api/values.yaml": f'tag: "v{VERSION}"',
    "helm/threshold-exporter/values.yaml": f'tag: "v{VERSION}"',
    "scripts/tools/ops/_init_pins.py": f"THRESHOLD_EXPORTER_CHART_VERSION = '{VERSION}'",
    "docs/assets/platform-data.json": f"ghcr.io/vencil/tenant-api:v{VERSION}",
    "tools/portal/src/interactive/tools/_common/data/charts.js": f"'tenant-api': '{VERSION}'",
    "tools/portal/src/interactive/tools/_common/data/images.js": f"tenant-api:v{VERSION}",
    "tools/portal/src/interactive/tools/_common/data/cicd-workflow.json":
        f"ghcr.io/vencil/da-tools:v{VERSION}",
}


@pytest.fixture(scope="module")
def real_plan():
    return sr.plan(REPO_ROOT, VERSION)


@pytest.mark.parametrize("rel", sorted(MUST_BE_STAMPED))
def test_every_place_a_release_needs_is_stamped(real_plan, rel):
    assert rel in real_plan, f"{rel} no longer holds {DEV_VERSION}"
    assert MUST_BE_STAMPED[rel] in real_plan[rel][0]


def test_both_images_the_tenant_api_chart_runs_beside_its_own_are_stamped(real_plan):
    assert real_plan["helm/tenant-api/values.yaml"][0].count(f'tag: "v{VERSION}"') == 2


def test_nothing_that_ships_keeps_the_placeholder(real_plan):
    """Also catches a spelling the token rule skips, e.g. a longer suffix."""
    left = [rel for rel, (text, _n) in real_plan.items() if DEV_VERSION in text]
    unplanned = [
        rel for rel in sr.tracked_files(REPO_ROOT)
        if rel not in real_plan and (REPO_ROOT / rel).is_file()
        and not (REPO_ROOT / rel).is_symlink()
        and DEV_VERSION.encode() in (REPO_ROOT / rel).read_bytes()]
    assert left == [] and unplanned == []


_README_NAME = re.compile(r"(?:components|helm)/.*(?:README|QUICKSTART)(?:\.en)?\.md")


def _unexplained(text: str) -> bool:
    """A copyable placeholder with no line sending the reader to Releases."""
    copyable = any(sr.PLACEHOLDER_RE.search(line) for line in text.splitlines()
                   if not line.startswith("#"))
    return copyable and not any("/releases)" in line and "`-dev`" in line
                                for line in text.splitlines())


def test_a_readme_with_the_placeholder_says_where_the_version_comes_from():
    """The docs site is stamped, these files are not: read on GitHub, a command
    copied from one names an image the registry does not have."""
    missing = [rel for rel in sr.tracked_files(REPO_ROOT)
               if _README_NAME.fullmatch(rel)
               and _unexplained((REPO_ROOT / rel).read_text(encoding="utf-8"))]
    assert missing == [], (
        f"{missing}: say that the version to fill in is on the Releases page and "
        "that one ending in `-dev` is a placeholder (components/da-tools/README.md does)")


def test_the_readme_scan_sees_a_missing_and_a_present_explanation():
    command = f"docker pull ghcr.io/vencil/da-tools:v{DEV_VERSION}\n"
    note = "See [Releases](https://github.com/x/y/releases); `-dev` is a placeholder.\n"
    assert _unexplained(command)
    assert not _unexplained(command + note)
    assert not _unexplained(f"# da-tools (v{DEV_VERSION})\n")
    assert _README_NAME.fullmatch("components/da-tools/app/QUICKSTART.md")
    assert _README_NAME.fullmatch("helm/da-portal/README.en.md")


_FIRST_PARTY = r"(?:threshold-exporter|da-tools|da-portal|tenant-api|recipe-preview)"
_RELEASED_REF = re.compile(
    r"ghcr\.io/vencil/(?:charts/)?" + _FIRST_PARTY + r"(?::| --version )v?[0-9]+\.[0-9]+\.[0-9]+")


def test_no_shipped_file_names_a_released_version_of_ours():
    """A real version typed in is what stamping cannot see: it stays as it is
    and tells the reader to install the previous release."""
    hits = [
        f"{rel}:{n}: {line.strip()[:120]}"
        for rel in sr.tracked_files(REPO_ROOT)
        # The lint and dx tools quote such refs in explanations; none ships one.
        if not rel.startswith(("scripts/tools/lint/", "scripts/tools/dx/"))
        and (REPO_ROOT / rel).is_file()
        for n, line in enumerate(
            (REPO_ROOT / rel).read_bytes().decode("utf-8", "replace").splitlines(), 1)
        if _RELEASED_REF.search(line.replace(DEV_VERSION, ""))]
    assert hits == [], "write 0.0.0-dev instead (ADR-504):\n" + "\n".join(hits)


def test_the_released_version_scan_sees_both_shapes():
    assert _RELEASED_REF.search("docker pull ghcr.io/vencil/da-tools:v2.9.0")
    assert _RELEASED_REF.search("oci://ghcr.io/vencil/charts/tenant-api --version 2027.1.0 -n x")
    assert not _RELEASED_REF.search("ghcr.io/vencil/da-tools:latest")


def test_the_constant_itself_survives_stamping(real_plan):
    """_lib_compat ships in the da-tools image; a stamped constant would make
    a released tool take its own version for the placeholder."""
    assert "scripts/tools/_lib_compat.py" not in real_plan


@pytest.mark.parametrize("text, want", [
    ("v0.0.0-dev", "v2027.1.0"),
    ("img:v0.0.0-dev@sha256:x", "img:v2027.1.0@sha256:x"),
    ("--version 0.0.0-dev \\", "--version 2027.1.0 \\"),
    ("tools/v0.0.0-dev/x", "tools/v2027.1.0/x"),
    ("10.0.0-dev", "10.0.0-dev"),
    ("0.0.0-dev.1", "0.0.0-dev.1"),
    ("0.0.0-developer", "0.0.0-developer"),
])
def test_only_the_whole_token_is_replaced(text, want):
    assert sr.stamped(text, VERSION)[0] == want


@pytest.mark.parametrize("version", ["2027.1.0", "2027.12.31", "2026.10.2"])
def test_a_release_version_is_accepted_and_is_what_the_tools_read(version):
    assert sr.VERSION_RE.fullmatch(version)
    assert re.fullmatch(SEMVER_PATTERN, version)


@pytest.mark.parametrize("version", [
    "v2027.1.0", "2027.01.0", "2027.13.0", "2027.0.0", "2027.1.01", "2027.1",
    "3.0.0", "2027.1.0-rc1", "0.0.0-dev", "2027.1.0\n"])
def test_any_other_version_is_refused_before_a_file_is_touched(version, capsys):
    assert sr.main([version, "--dry-run"]) == 2
    assert "YYYY.M.N" in capsys.readouterr().err


@pytest.fixture
def tree(tmp_path, monkeypatch):
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": __import__("os").environ["PATH"]}
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "Chart.yaml").write_text("version: 0.0.0-dev\n", encoding="utf-8")
    (tmp_path / "docs" / "adr" / "x.md").write_text("0.0.0-dev\n", encoding="utf-8")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\xff\xfe")
    for cmd in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *cmd], cwd=tmp_path, check=True, env=env, timeout=60)
    (tmp_path / "untracked").write_text("0.0.0-dev\n", encoding="utf-8")
    monkeypatch.setattr(sr, "require_git_project_root", lambda _start: tmp_path)
    return tmp_path


def test_stamping_writes_tracked_files_only_and_a_second_run_is_refused(tree, capsys):
    assert sr.main([VERSION, "--dry-run"]) == 0
    assert (tree / "Chart.yaml").read_text(encoding="utf-8") == "version: 0.0.0-dev\n"
    assert sr.main([VERSION]) == 0
    assert (tree / "Chart.yaml").read_text(encoding="utf-8") == f"version: {VERSION}\n"
    assert (tree / "docs/adr/x.md").read_text(encoding="utf-8") == "0.0.0-dev\n"
    assert (tree / "untracked").read_text(encoding="utf-8") == "0.0.0-dev\n"
    capsys.readouterr()
    assert sr.main(["2027.1.1"]) == 1
    assert "stamped already" in capsys.readouterr().err


@pytest.mark.parametrize("tags, want", [
    ([], sr.LAST_SEMVER_RELEASE),
    (["v2.9.1", "v2027.2.0", "v2027.10.1", "v2027.10.0", "v2028.01.0"], "2027.10.1"),
])
def test_the_docs_site_names_the_newest_release(tree, tags, want):
    import os
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    for cmd in (["commit", "-qm", "x", "--no-verify"], *(["tag", t] for t in tags)):
        subprocess.run(["git", *cmd], cwd=tree, check=True, env=env, timeout=60)
    assert sr.main(["--last-release"]) == 0
    assert (tree / "Chart.yaml").read_text(encoding="utf-8") == f"version: {want}\n"


def test_before_the_first_date_release_tenant_api_keeps_its_own_last_version():
    """charts/tenant-api 2.9.0 was never published; 2.9.8 was."""
    old = sr.plan(REPO_ROOT, sr.LAST_SEMVER_RELEASE)
    data = "tools/portal/src/interactive/tools/_common/data/"
    assert "'tenant-api': '2.9.8'" in old[data + "charts.js"][0]
    assert "'threshold-exporter': '2.9.0'" in old[data + "charts.js"][0]
    assert "tenant-api:v2.9.8" in old[data + "images.js"][0]
    assert '"tenant-api": "2.9.8"' in old["docs/assets/platform-data.json"][0]
    wrong = [rel for rel, (text, _n) in old.items()
             if re.search(r"(?:charts|vencil)/tenant-api(?::v?| --version )2\.9\.0", text)]
    assert wrong == []


def test_before_the_first_date_release_the_download_tag_is_the_one_with_the_files():
    old = sr.plan(REPO_ROOT, sr.LAST_SEMVER_RELEASE)
    new = sr.plan(REPO_ROOT, VERSION)
    tag = r'^\$?TAG ?= ?"?([\w./-]*\d)'  # sh and PowerShell
    for page in ("docs/migration-toolkit-installation.md", "docs/migration-toolkit-installation.en.md"):
        assert re.findall(tag, old[page][0], re.M) == ["tools/v2.9.0"] * 4
        assert re.findall(tag, new[page][0], re.M) == [f"v{VERSION}"] * 4


def test_a_version_and_last_release_together_are_refused():
    with pytest.raises(SystemExit) as ei:
        sr.main([VERSION, "--last-release"])
    assert ei.value.code == 2


def test_a_write_that_cannot_land_is_rc_2(tree, monkeypatch, capsys):
    from _lib_output import OutputWriteError

    def refused(items):
        raise OutputWriteError(items[0][0], OSError(30, "Read-only file system"))
    monkeypatch.setattr(sr, "write_repo_artifacts", refused)
    assert sr.main([VERSION]) == 2
    assert "Chart.yaml" in capsys.readouterr().err
