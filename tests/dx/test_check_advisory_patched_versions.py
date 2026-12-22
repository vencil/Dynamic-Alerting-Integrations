"""Tests for scripts/tools/dx/check_advisory_patched_versions.py (#1269).

Registry spaces are injected (no network); the git-only space runs against a
throwaway repo; the platform space against that repo's tags. The live API path
is exercised by `make advisory-patched-check`, not here.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import subprocess
import sys
from pathlib import Path

import pytest
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "dx" / "check_advisory_patched_versions.py"
_spec = importlib.util.spec_from_file_location("check_advisory_patched_versions", _SCRIPT)
gate = importlib.util.module_from_spec(_spec)
sys.modules["check_advisory_patched_versions"] = gate
assert _spec.loader is not None
_spec.loader.exec_module(gate)

IMAGE = "tenant-api (container image: ghcr.io/vencil/tenant-api)"
OCI = "tenant-api (Helm chart: oci://ghcr.io/vencil/charts/tenant-api)"
GIT_ONLY = "demo (Helm chart, git-only: helm/demo)"
PLATFORM = "Dynamic Alerting (platform release: git tag v*)"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, timeout=60)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    chart = tmp_path / "helm" / "demo" / "Chart.yaml"
    chart.parent.mkdir(parents=True)
    for v in ("0.3.0", "0.3.1", "0.4.0"):
        chart.write_text(f"apiVersion: v2\nname: demo\n# 0.9.9 — a history line, not a version\nversion: {v}\n",
                         encoding="utf-8")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-q", "-m", v)
    _git(tmp_path, "tag", "v2.9.0")
    return tmp_path


def _spaces(repo: Path, registry: dict | None = None) -> "gate.Spaces":
    reg = registry if registry is not None else {
        "ghcr.io/vencil/tenant-api": {"v2.9.7", "v2.9.8", "latest", "candidate-1-1"},
        "oci://ghcr.io/vencil/charts/tenant-api": {"2.9.7", "2.9.8"},
    }
    return gate.Spaces(repo, registry=lambda where: reg[where])


def _adv(name: str, vulnerable: str, patched: str, state: str = "draft") -> dict:
    return {"ghsa_id": "GHSA-test", "state": state, "vulnerabilities": [
        {"package": {"ecosystem": "other", "name": name},
         "vulnerable_version_range": vulnerable, "patched_versions": patched}]}


@pytest.mark.parametrize("name, vulnerable, patched", [
    (IMAGE, "<= 2.9.7", "2.9.8"),        # image tags carry a `v`; the row need not
    (IMAGE, "<= 2.9.7", "v2.9.8"),
    (OCI, "< 2.9.8", "2.9.8"),
    (GIT_ONLY, "= 0.3.1", "0.4.0"),
    (PLATFORM, "< 2.9.0", "2.9.0"),
])
def test_a_patched_version_that_exists_passes(repo, name, vulnerable, patched) -> None:
    violations, _ = gate.run([_adv(name, vulnerable, patched)], _spaces(repo))
    assert violations == []


@pytest.mark.parametrize("name, vulnerable, patched", [
    (IMAGE, "<= 2.9.8", "2.9.9"),        # not published
    (OCI, "< 2.9.8", "2.9.80"),
    (GIT_ONLY, "= 0.3.1", "0.9.9"),      # only in a Chart.yaml COMMENT, never a version
    (PLATFORM, "< 2.9.0", "2.9.1"),
])
def test_a_patched_version_that_does_not_exist_is_refused(repo, name, vulnerable, patched) -> None:
    violations, _ = gate.run([_adv(name, vulnerable, patched)], _spaces(repo))
    assert len(violations) == 1 and "does not exist in" in violations[0], violations


@pytest.mark.parametrize("patched", ["2.9.7", "2.9.8, 2.9.7", "2.4.0"])
def test_a_patched_version_inside_the_vulnerable_range_is_refused(repo, patched) -> None:
    """Exists, but is affected — the likeliest slip is naming the last vulnerable version."""
    registry = {"oci://ghcr.io/vencil/charts/tenant-api": {"2.4.0", "2.9.7", "2.9.8"}}
    violations, _ = gate.run([_adv(OCI, "< 2.9.8", patched)], _spaces(repo, registry))
    assert len(violations) == 1 and "inside the vulnerable range" in violations[0], violations


def test_a_git_only_patched_equal_to_the_affected_version_is_refused(repo) -> None:
    violations, _ = gate.run([_adv(GIT_ONLY, "= 0.3.1", "0.3.1")], _spaces(repo))
    assert violations and "inside the vulnerable range" in violations[0], violations


def test_a_row_without_a_vulnerable_range_is_refused(repo) -> None:
    violations, _ = gate.run([_adv(OCI, "", "2.9.8")], _spaces(repo))
    assert len(violations) == 1 and "no vulnerable version range" in violations[0], violations


@pytest.mark.parametrize("patched", ["2.9.8", "9.9.9", ">= 2.9.8"],
                         ids=["exists", "does-not-exist", "operator"])
def test_an_unreadable_range_is_a_caller_error_whatever_patched_says(repo, patched) -> None:
    """Read before anything else: an unreadable range is 'could not judge'
    (rc 2), not a violation about the patched field that happened to fire first."""
    with pytest.raises(gate.CallerError):
        gate.run([_adv(OCI, "garbage", patched)], _spaces(repo))


@pytest.mark.parametrize("state", ["", None, "accepted"], ids=["empty", "missing", "unknown"])
def test_an_unknown_state_is_a_caller_error(repo, state) -> None:
    adv = _adv(OCI, "< 2.9.8", "2.9.8")
    adv["state"] = state
    with pytest.raises(gate.CallerError, match="unknown advisory state"):
        gate.run([adv], _spaces(repo))


def test_a_pre_release_is_not_the_fix(repo) -> None:
    registry = {"ghcr.io/vencil/tenant-api": {"v2.9.7", "v2.9.8-rc1"}}
    violations, notes = gate.run([_adv(IMAGE, "<= 2.9.7", "")], _spaces(repo, registry))
    assert violations == [] and notes, (violations, notes)


def test_the_range_bound_itself_can_be_the_fix(repo) -> None:
    """`< 2.9.8` with only 2.9.8 published: no affected version is known, and
    the bound is the fix — an empty row must be refused."""
    registry = {"ghcr.io/vencil/tenant-api": {"v2.9.8"}}
    violations, _ = gate.run([_adv(IMAGE, "< 2.9.8", "")], _spaces(repo, registry))
    assert len(violations) == 1 and "earliest: 2.9.8" in violations[0], violations


def test_published_advisories_are_checked_too(repo) -> None:
    violations, _ = gate.run([_adv(OCI, "< 2.9.8", "2.9.9", state="published")], _spaces(repo))
    assert violations, "a published advisory naming an unpublished version passed"


def test_patched_must_be_concrete_versions(repo) -> None:
    violations, _ = gate.run([_adv(OCI, "< 2.9.8", ">= 2.9.8")], _spaces(repo))
    assert len(violations) == 1 and "concrete versions" in violations[0], violations


def test_empty_patched_after_a_fix_was_published_is_refused(repo) -> None:
    violations, _ = gate.run([_adv(IMAGE, "<= 2.9.7", "")], _spaces(repo))
    assert len(violations) == 1 and "earliest: 2.9.8" in violations[0], violations


def test_empty_patched_before_any_fix_is_only_listed(repo) -> None:
    violations, notes = gate.run([_adv(IMAGE, "<= 2.9.8", "")], _spaces(repo))
    assert violations == [] and len(notes) == 1 and "not yet patched" in notes[0]


def test_an_older_version_outside_an_exact_range_is_no_fix(repo) -> None:
    """`= 0.3.1` with 0.3.0 published and nothing after: 0.3.0 is outside the
    range but it is not a fix, so an empty row is only listed."""
    registry = {"ghcr.io/vencil/tenant-api": {"0.3.0", "0.3.1"}}
    violations, notes = gate.run([_adv(IMAGE, "= 0.3.1", "")], _spaces(repo, registry))
    assert violations == [] and notes, (violations, notes)


def test_a_package_name_without_a_space_is_refused(repo) -> None:
    violations, _ = gate.run([_adv("tenant-api", "<= 2.9.8", "")], _spaces(repo))
    assert len(violations) == 1 and "which version space" in violations[0], violations


@pytest.mark.parametrize("name", [
    "x (platform release: v2.9.0)",           # platform must say `git tag v*`
    "x (Helm chart, git-only: charts/demo)",  # git-only must be helm/<dir>
    "x (docker image: ghcr.io/vencil/x)",
])
def test_malformed_spaces_are_refused(repo, name) -> None:
    violations, _ = gate.run([_adv(name, "<= 1.0.0", "")], _spaces(repo))
    assert violations, name


def test_an_advisory_with_no_rows_is_refused(repo) -> None:
    violations, _ = gate.run([{"ghsa_id": "GHSA-x", "state": "draft", "vulnerabilities": []}], _spaces(repo))
    assert violations


def test_closed_advisories_are_skipped(repo) -> None:
    violations, _ = gate.run([_adv("free text", "", "", state="closed")], _spaces(repo))
    assert violations == []


def test_a_shallow_clone_cannot_answer_a_git_only_row(repo, tmp_path_factory) -> None:
    shallow = tmp_path_factory.mktemp("shallow")
    subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{repo}", str(shallow)],
                   check=True, capture_output=True, timeout=60)
    with pytest.raises(gate.CallerError, match="shallow"):
        gate.run([_adv(GIT_ONLY, "= 0.3.1", "0.4.0")], _spaces(shallow))


def test_an_unreadable_range_cannot_be_answered(repo) -> None:
    with pytest.raises(gate.CallerError):
        gate.run([_adv(IMAGE, "~> 2.9", "")], _spaces(repo))


def test_semver_range_semantics() -> None:
    assert gate.in_range("2.9.8", "<= 2.9.8") and not gate.in_range("2.9.9", "<= 2.9.8")
    assert gate.in_range("1.5.0", ">= 1.0.0, < 2.0.0") and not gate.in_range("2.0.0", ">= 1.0.0, < 2.0.0")
    assert gate.in_range("0.3.1", "= 0.3.1") and not gate.in_range("0.10.0", "= 0.3.1")


#: A row as a credential with access gets it; without access GitHub nulls the field.
_SEEN = {"ghsa_id": "GHSA-seen", "state": "published", "collaborating_users": []}
_MASKED = {**_SEEN, "ghsa_id": "GHSA-masked", "collaborating_users": None}


def _response(items: list, after: str | None) -> str:
    link = (f'Link: <https://api.github.com/repositories/1/security-advisories?per_page=100&after={after}>; '
            'rel="next"\r\n') if after else ""
    return f"HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n{link}\r\n" + json.dumps(items)


def test_api_pages_follow_the_cursor_on_the_repos_path() -> None:
    """The endpoint pages by `after=` cursor (page= is ignored); the cursor is
    re-sent on repos/<owner>/<repo>/…, not the repositories/{id} Link."""
    calls = []

    def runner(argv, **_kw):
        assert argv[:4] == ["gh", "api", "--hostname", "github.com"], argv
        calls.append(argv[-1])
        out = _response([_SEEN] * 100, "CUR1") if len(calls) == 1 else _response([_SEEN] * 3, None)
        return subprocess.CompletedProcess(argv, 0, out, "")

    assert len(gate.fetch_advisories(runner)) == 103
    assert calls == [f"repos/{gate.GITHUB_REPO}/security-advisories?per_page=100",
                     f"repos/{gate.GITHUB_REPO}/security-advisories?per_page=100&after=CUR1"], calls


def test_api_paging_cannot_loop_forever(monkeypatch) -> None:
    monkeypatch.setattr(gate, "_MAX_PAGES", 3)

    def runner(argv, **_kw):
        return subprocess.CompletedProcess(argv, 0, _response([{}], "SAME"), "")

    with pytest.raises(gate.CallerError, match="more than 3 pages"):
        gate.fetch_advisories(runner)


def test_an_api_failure_is_a_caller_error() -> None:
    def runner(argv, **_kw):
        return subprocess.CompletedProcess(argv, 1, "", "HTTP 403")
    with pytest.raises(gate.CallerError, match="403"):
        gate.fetch_advisories(runner)


def _answers(monkeypatch, items: list) -> None:
    def runner(argv, **_kw):
        return subprocess.CompletedProcess(argv, 0, _response(items, None), "")
    real = gate.fetch_advisories
    monkeypatch.setattr(gate, "fetch_advisories", lambda: real(runner))


@pytest.mark.parametrize("items", [
    [_MASKED], [_SEEN, _MASKED], [], [{k: v for k, v in _SEEN.items() if k != "collaborating_users"}],
], ids=["masked", "one-masked", "empty", "field-gone"])
@pytest.mark.parametrize("mode", [[], ["--drafts"]], ids=["patched", "drafts"])
@pytest.mark.parametrize("ack", ["", "1"])
def test_a_credential_that_cannot_see_drafts_is_rc_2(monkeypatch, capsys, items, mode, ack) -> None:
    """GitHub answers it 200 without the drafts; ADVISORY_ACK does not excuse that."""
    monkeypatch.setenv("ADVISORY_ACK", ack)
    _answers(monkeypatch, items)
    assert gate.main(mode) == 2
    assert "cannot see unpublished advisories" in capsys.readouterr().err


@pytest.mark.parametrize("states, ack, rc", [
    (["published"], "", 0),
    (["published", "draft"], "", 1),
    (["published", "draft"], "1", 0),
    (["published", "draft"], "0", 1),
    (["published"], "1", 0),
])
def test_drafts_mode(monkeypatch, capsys, states, ack, rc) -> None:
    monkeypatch.setenv("ADVISORY_ACK", ack)
    _answers(monkeypatch, [{**_SEEN, "ghsa_id": f"GHSA-{s}", "state": s} for s in states])
    assert gate.main(["--drafts"]) == rc
    cap = capsys.readouterr()
    assert ("GHSA-draft" in cap.out + cap.err) == ("draft" in states), cap


def test_every_draft_is_listed(monkeypatch, capsys) -> None:
    monkeypatch.delenv("ADVISORY_ACK", raising=False)
    _answers(monkeypatch, [{**_SEEN, "ghsa_id": g, "state": "draft"} for g in ("GHSA-a", "GHSA-b")])
    assert gate.main(["--drafts"]) == 1
    err = capsys.readouterr().err
    assert "GHSA-a" in err and "GHSA-b" in err


def test_a_masked_row_on_an_earlier_page_is_refused() -> None:
    pages = iter([_response([_MASKED], "CUR1"), _response([_SEEN], None)])

    def runner(argv, **_kw):
        return subprocess.CompletedProcess(argv, 0, next(pages), "")
    with pytest.raises(gate.CallerError, match="GHSA-masked"):
        gate.fetch_advisories(runner)


@pytest.mark.parametrize("payload", [
    [{**_SEEN, "state": "Draft"}], [{"ghsa_id": "GHSA-x", "collaborating_users": []}], ["text"], {},
], ids=["unknown-state", "no-state", "row-not-an-object", "not-a-list"])
@pytest.mark.parametrize("mode", [[], ["--drafts"]], ids=["patched", "drafts"])
def test_an_answer_that_cannot_be_read_is_rc_2(tmp_path, capsys, payload, mode) -> None:
    f = tmp_path / "a.json"
    f.write_text(json.dumps(payload), encoding="utf-8")
    assert gate.main([*mode, "--advisories-json", str(f)]) == 2
    capsys.readouterr()


def test_main_exit_codes(repo, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", repo)
    monkeypatch.setattr(gate, "ghcr_tags", lambda where: {"v2.9.8", "2.9.8"})
    f = tmp_path / "a.json"
    f.write_text(json.dumps([_adv(IMAGE, "<= 2.9.7", "2.9.8")]), encoding="utf-8")
    assert gate.main(["--advisories-json", str(f)]) == 0
    f.write_text(json.dumps([_adv(IMAGE, "<= 2.9.7", "")]), encoding="utf-8")
    assert gate.main(["--advisories-json", str(f)]) == 1
    f.write_text("{not json", encoding="utf-8")
    assert gate.main(["--advisories-json", str(f)]) == 2
    capsys.readouterr()


_RUN = "@python3 scripts/tools/dx/check_advisory_patched_versions.py"


def _recipe(makefile: str, target: str) -> list[str]:
    """The recipe's lines, whole: `|| true` or a `-` prefix would unhook the gate."""
    after = makefile.split(f"\n{target}: ##", 1)[1].splitlines()[1:]
    return [line.strip() for line in itertools.takewhile(lambda s: s.startswith("\t"), after)]


def test_pre_tag_runs_the_draft_check() -> None:
    makefile = _lib_makefile.text(REPO_ROOT)
    pre_tag = next(line for line in makefile.splitlines() if line.startswith("pre-tag:"))
    assert " draft-advisory-check " in pre_tag, pre_tag
    assert _recipe(makefile, "draft-advisory-check") == [f"{_RUN} --drafts"]


def test_pre_tag_runs_the_check() -> None:
    """Wired into `make pre-tag`, and not behind ADVISORY_ACK."""
    makefile = _lib_makefile.text(REPO_ROOT)
    pre_tag = next(line for line in makefile.splitlines() if line.startswith("pre-tag:"))
    assert " advisory-patched-check " in pre_tag, pre_tag
    assert _recipe(makefile, "advisory-patched-check") == [_RUN]


# ── #3848: the registry is asked through _lib_registry (one client) ─────────

def _reply(status: int, payload, link: str | None = None):
    import email.message
    headers = email.message.Message()
    if link:
        headers["Link"] = link
    return status, headers, json.dumps(payload).encode() if not isinstance(payload, bytes) else payload


def test_ghcr_tags_pages_through_the_registry_client() -> None:
    asked = []

    def transport(method, url, headers, timeout):
        asked.append(url)
        if "last=" not in url:
            return _reply(200, {"tags": ["v2.9.7"]}, '</v2/vencil/tenant-api/tags/list?last=v2.9.7&n=1000>; rel="next"')
        return _reply(200, {"tags": ["v2.9.8"]})

    assert gate.ghcr_tags("ghcr.io/vencil/tenant-api", transport) == {"v2.9.7", "v2.9.8"}
    assert asked[0] == "https://ghcr.io/v2/vencil/tenant-api/tags/list?n=1000"


@pytest.mark.parametrize("reply", [
    (401, {"errors": [{"code": "UNAUTHORIZED"}]}),     # a repository that does not exist, or private
    (404, {"errors": [{"code": "NAME_UNKNOWN"}]}),
    (503, b""), (429, b""), (200, b"<html>"),
], ids=["401", "404", "503", "429", "not-json"])
def test_ghcr_tags_that_cannot_be_read_are_a_caller_error(reply) -> None:
    with pytest.raises(gate.CallerError, match="cannot list the tags"):
        gate.ghcr_tags("oci://ghcr.io/vencil/charts/tenant-api", lambda *a: _reply(*reply))


def test_ghcr_tags_without_a_connection_is_a_caller_error() -> None:
    def transport(*_a):
        raise OSError("connection reset")
    with pytest.raises(gate.CallerError, match="OSError"):
        gate.ghcr_tags("ghcr.io/vencil/tenant-api", transport)


def test_main_is_rc_2_when_the_registry_cannot_be_read(repo, tmp_path, monkeypatch, capsys) -> None:
    """Fail closed end to end: a 503 from the registry is rc 2, not "no such version"."""
    real = gate.ghcr_tags
    monkeypatch.setattr(gate, "REPO_ROOT", repo)
    monkeypatch.setattr(gate, "ghcr_tags", lambda where: real(where, lambda *a: _reply(503, b"")))
    f = tmp_path / "a.json"
    f.write_text(json.dumps([_adv(IMAGE, "<= 2.9.7", "2.9.8")]), encoding="utf-8")
    assert gate.main(["--advisories-json", str(f)]) == 2
    assert "could not run" in capsys.readouterr().err
