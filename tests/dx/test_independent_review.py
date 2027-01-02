"""independent_review.py — what needs an independent review, and when one still stands.

On real git repositories: the rule reads diffs. The GitHub side is answered
from tables, as in test_stale_overlap_status.py.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

import independent_review as ir
import squash_merge as sm

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/independent-review.yaml"
TOOL = "scripts/tools/ops/x.py"
PACK = "rule-packs/rule-pack-x.yaml"


def _code(n: int, tag: str = "v") -> str:
    return "".join(f"{tag}{i} = {i}\n" for i in range(n))


def _pack(expr: str = "up == 0", summary: str = "down") -> str:
    return yaml.safe_dump({"groups": [{"name": "g", "rules": [
        {"alert": "Down", "expr": expr, "for": "1m", "annotations": {"summary": summary}}]}]})


class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.git("init", "-q", "-b", "main", ".")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True,
                              text=True, encoding="utf-8", timeout=60, env=sm._git_env()).stdout.strip()

    def commit(self, **files: str) -> str:
        for path, text in files.items():
            at = self.root / path
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")
        return self.git("rev-parse", "HEAD")

    def need(self, base: str = "main", head: str = "HEAD") -> list:
        return ir.needing(ir.changed_lines(self.root, base, head))


@pytest.fixture
def repo(tmp_path) -> Repo:
    r = Repo(tmp_path)
    r.commit(**{TOOL: _code(40, "old"), PACK: _pack(), "README.md": "x\n"})
    r.git("checkout", "-q", "-b", "pr")
    return r


@pytest.mark.parametrize("path, area", [
    ("components/tenant-api/internal/x.go", "Go components"),
    ("components/tenant-api/internal/x_test.go", None),
    ("components/threshold-exporter/app/testdata/x.go", None),
    ("scripts/tools/ops/onboard_platform.py", "operator tools"),
    ("scripts/tools/_lib_io.py", "operator tools"),
    ("scripts/tools/lint/check_x.py", None),
    ("scripts/tools/dx/stamp_release.py", "release"),
    (".github/workflows/release.yaml", "release"),
    (".github/workflows/ci.yml", None),
    ("rule-packs/rule-pack-mongodb.yaml", ir.RULES),
    ("helm/rule-packs/files/configmap-rules-mongodb.yaml", None),
    ("helm/da-portal/templates/deployment.yaml", "Helm"),
    ("helm/da-portal/values.yaml", "Helm"),
    ("tools/portal/src/interactive/tools/x.jsx", "portal"),
    ("tools/portal/tests/x.test.ts", None),
    ("docs/x.md", None),
])
def test_the_path_decides_the_area(path, area):
    assert getattr(ir.area_of(path), "name", None) == area


@pytest.mark.parametrize("area", ir.AREAS, ids=lambda a: a.name)
def test_every_area_has_files_in_this_repository(area):
    """A path that moved would leave its area asking for nothing."""
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True,
                             text=True, encoding="utf-8", timeout=60).stdout.splitlines()
    assert any(ir.area_of(p) is area for p in tracked)


@pytest.mark.parametrize("line, counts", [
    ("x = 1", True), ("    return y", True), ("", False), ("  # note", False), ("// note", False),
    ('help="what it does",', False), ('description: "x"', False), (" * note", False), (" */", False),
    ('call("a", b)', True), ("helper = build()", True), ("summary = delete_all(x)", True),
    ("*ptr = nil", True), ('"--all", "--force",', True), ('"allow": "0.0.0.0/0",', True),
    ('help="a" if x else "b"', True),
])
def test_comments_and_help_text_do_not_count(line, counts):
    assert ir.has_behaviour(line) is counts


def test_enough_lines_need_a_review(repo):
    repo.commit(**{TOOL: _code(40, "old") + _code(19)})
    assert repo.need() == []
    repo.commit(**{TOOL: _code(40, "old") + _code(20)})
    assert repo.need() == [("operator tools", 20)]


def test_deleted_lines_count_too(repo):
    repo.commit(**{TOOL: _code(15, "old")})
    assert repo.need() == [("operator tools", 25)]


def test_a_line_that_looks_like_a_diff_header_is_a_line(repo):
    repo.commit(**{TOOL: _code(40, "old") + "-- a/x\n++ b/x\n" * 10})
    assert repo.need() == [("operator tools", 20)]


def test_one_rule_needs_a_review_but_its_prose_does_not(repo):
    repo.commit(**{PACK: _pack(summary="is down\nfor a while")})
    assert repo.need() == []
    repo.commit(**{PACK: _pack(expr="up < 1")})
    assert repo.need() == [(ir.RULES, 2)]


def test_what_a_group_sets_for_its_rules_counts(repo):
    repo.commit(**{PACK: _pack().replace("- name: g", "- interval: 24h\n  name: g")})
    assert repo.need() == [(ir.RULES, 2)]


def test_an_empty_rule_file_has_no_rules(repo):
    repo.commit(**{PACK: "groups:\n"})
    assert repo.need() == [(ir.RULES, 2)]


class _Gh:
    def __init__(self, head: str, comments: list):
        self.head, self.comments, self.posted = head, comments, []

    def __call__(self, args, stdin=None):
        if args[0] == "-X":
            self.posted.append((args[2], json.loads(stdin)))
            return 0, "{}", ""
        if "/comments?" in args[0]:
            page = int(args[0].rsplit("page=", 1)[1])
            return 0, json.dumps(self.comments[(page - 1) * 100:page * 100]), ""
        return 0, json.dumps({"state": "open", "base": {"ref": "main"}, "head": {"sha": self.head}}), ""


def _says(body: str, who: str = "OWNER") -> dict:
    return {"author_association": who, "body": body}


def _reviewed(sha: str, who: str = "OWNER") -> dict:
    return _says(f"Findings: none.\n\n<!-- independent-review: {sha} -->", who)


@pytest.fixture
def status(repo, monkeypatch):
    """status(comments) -> (state, description) posted for the branch as it is."""
    def run(*comments):
        gh = _Gh(repo.git("rev-parse", "pr"), list(comments))
        monkeypatch.setattr(sm, "_gh", gh)
        monkeypatch.setattr(sm, "fetch_pr_and_base", lambda *a: repo.git("rev-parse", "main"))
        monkeypatch.setattr(ir.pr_preflight, "find_repo_root", lambda: repo.root)
        assert ir.main(["--pr", "7", "--post"]) == 0
        [(path, body)] = gh.posted
        assert path.endswith(gh.head) and body["context"] == ir.CONTEXT
        return body["state"], body["description"]
    return run


def test_no_comment_is_not_reviewed(repo, status):
    assert status()[0] == "success"          # nothing changed yet
    repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    assert status() == ("failure", "Not reviewed: operator tools (30 lines)")


def test_a_review_stands_until_enough_changes_after_it(repo, status):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    assert status(_reviewed(sha)) == ("success", f"Reviewed at {sha[:10]}")
    repo.commit(**{TOOL: _code(40, "old") + _code(31), "README.md": "y\n"})
    assert status(_reviewed(sha))[0] == "success"
    later = repo.commit(**{TOOL: _code(40, "old") + _code(60)})
    assert status(_reviewed(sha)) == (
        "failure", f"Changed since {sha[:10]}: operator tools (30 lines)")
    assert status(_reviewed(sha), _reviewed(later))[0] == "success"


def test_merging_main_in_keeps_the_review(repo, status):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    repo.git("checkout", "-q", "main")
    repo.commit(**{TOOL: _code(25, "main") + _code(40, "old"), "scripts/tools/ops/y.py": _code(50)})
    repo.git("checkout", "-q", "pr")
    repo.git("merge", "-q", "--no-edit", "main")
    assert status(_reviewed(sha))[0] == "success"


def test_only_someone_with_a_role_here_can_say_it_was_reviewed(repo, status):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    assert status(_reviewed(sha, "CONTRIBUTOR"), _reviewed(sha, "NONE"))[0] == "failure"


def test_a_mention_of_the_mark_is_not_the_mark(repo, status):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    assert status(_says(f"write `<!-- independent-review: {sha} -->` here"),
                  _says(f"<!-- independent-review: {sha[:10]} -->"))[0] == "failure"


@pytest.mark.parametrize("fence", ["```", "~~~~"])
def test_quoted_output_is_not_a_review(repo, status, fence):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    quoted = f"not reviewed yet:\n{fence}text\n$ x\n<!-- independent-review: {sha} -->\n{fence}\n"
    assert status(_says(quoted))[0] == "failure"
    assert status(_says(quoted + f"\n<!-- independent-review: {sha} -->"))[0] == "success"


def test_lines_put_in_another_order_are_a_change(repo, status):
    new = _code(30)
    sha = repo.commit(**{TOOL: _code(40, "old") + new})
    repo.commit(**{TOOL: _code(40, "old") + "".join(reversed(new.splitlines(True)))})
    assert status(_reviewed(sha))[0] == "failure"


def test_a_waiver_shows_its_reason(repo, status):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    waiver = _says(f"<!-- independent-review-waived: {sha} only renames -->")
    assert status(waiver) == ("success", "Waived: only renames")
    assert status(_says(f"<!-- independent-review-waived: {sha}  -->"))[0] == "failure"
    repo.commit(**{TOOL: _code(40, "old") + _code(60)})
    assert status(waiver)[0] == "failure"      # it was given for the change as it was


def test_a_mark_that_cannot_be_compared_does_not_hide_an_older_one(repo, status):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    repo.git("checkout", "-q", "--orphan", "other")
    apart = repo.commit(**{TOOL: "x\n"})
    repo.git("checkout", "-q", "pr")
    assert status(_reviewed(sha), _reviewed(apart)) == ("success", f"Reviewed at {sha[:10]}")


def test_a_comment_on_the_second_page_is_read(repo, status):
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    assert status(*[_says("x")] * 100, _reviewed(sha))[0] == "success"


def test_no_answer_is_posted_as_error(repo, monkeypatch):
    gh = _Gh("a" * 40, [])
    monkeypatch.setattr(sm, "_gh", gh)
    monkeypatch.setattr(ir.pr_preflight, "find_repo_root", lambda: repo.root)

    def boom(*_a):
        raise sm.StaleCheckError("fetch failed")
    monkeypatch.setattr(sm, "fetch_pr_and_base", boom)
    assert ir.main(["--pr", "7"]) == 1 and not gh.posted
    assert ir.main(["--pr", "7", "--post"]) == 0
    assert gh.posted[0][1]["state"] == "error"


def test_the_branch_mode_prints_the_line_to_comment(repo, monkeypatch, capsys):
    monkeypatch.setattr(ir.pr_preflight, "find_repo_root", lambda: repo.root)
    sha = repo.commit(**{TOOL: _code(40, "old") + _code(30)})
    assert ir.main(["--base", "main"]) == 0
    out = capsys.readouterr().out
    assert TOOL in out and ir.marks([_says(out)]) == [(sha, "")]
    assert ir.main(["--base", "main", "--since", sha]) == 0
    assert capsys.readouterr().out.startswith("not needed")
    assert ir.main(["--base", "no-such-branch"]) == 2


def test_the_workflow_runs_when_the_pr_or_its_comments_change():
    on = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))[True]
    assert {"opened", "synchronize"} <= set(on["pull_request"]["types"])
    assert set(on["issue_comment"]["types"]) == {"created", "edited", "deleted"}


def test_it_blocks_nothing():
    """The owner's ruling (2027-01-02): shown first, blocking decided later."""
    required = yaml.safe_load((ROOT / ".github/required-checks.yaml").read_text(encoding="utf-8"))
    assert ir.CONTEXT not in {c["name"] for c in required["required"]}


RED = [(ir.CONTEXT, "failure")]


@pytest.mark.parametrize("statuses, runs, said", [
    ([(ir.CONTEXT, "failure")], [("CI", "success"), ("x", "skipped")], "why"),
    ([(ir.CONTEXT, "failure"), ("Other", "failure")], [], None),
    ([(ir.CONTEXT, "failure")], [("CI", "failure")], None),
    ([(ir.CONTEXT, "failure")], [("CI", None)], None),
    ([("Other", "success")], [("CI", "success")], None),
    (RED, [("CI", "cancelled"), ("CI", "success")], "why"),
    (RED, [("CI", "success"), ("CI", "cancelled")], None),
    (RED, [("CI", "cancelled"), ("x", "success")], None),
    ([(ir.CONTEXT, "success")], [("CI", "cancelled"), ("CI", "success")], None),
    (RED, [(f"c{i}", "success") for i in range(100)] + [("CI", "failure")], None),
    (RED, [(f"c{i}", "success") for i in range(101)], "why"),
], ids=["only-the-review", "another-status", "a-failed-check", "a-running-check", "no-review-status",
        "cancelled-for-a-newer", "cancelled-after", "cancelled", "the-review-is-green",
        "failed-on-page-2", "two-pages"])
def test_squash_merge_goes_on_when_only_the_review_is_red(monkeypatch, statuses, runs, said):
    def gh(args, stdin=None):
        if "/status?" in args[0]:
            return 0, json.dumps({"total_count": len(statuses), "statuses": [
                {"context": c, "state": s, "description": "why"} for c, s in statuses]}), ""
        page = int(args[0].rsplit("page=", 1)[1])
        return 0, json.dumps({"total_count": len(runs), "check_runs": [
            {"name": n, "conclusion": c, "started_at": f"2027-01-02T00:{i:03}:00Z"}
            for i, (n, c) in enumerate(runs)][(page - 1) * 100:page * 100]}), ""
    monkeypatch.setattr(sm, "_gh", gh)
    assert sm.only_review_is_red("o/r", "a" * 40) == said


@pytest.mark.parametrize("second", [(1, "", "HTTP 502"), (0, '{"total_count": 150, "check_runs": []}', "")],
                         ids=["unreadable", "fewer-than-it-says"])
def test_checks_that_were_not_all_read_are_not_passed(monkeypatch, second):
    def gh(args, stdin=None):
        if "/status?" in args[0]:
            return 0, json.dumps({"total_count": 1, "statuses": [
                {"context": ir.CONTEXT, "state": "failure", "description": "why"}]}), ""
        return second if args[0].endswith("&page=2") else (0, json.dumps({"total_count": 150, "check_runs": [
            {"name": f"c{i}", "conclusion": "success", "started_at": ""} for i in range(100)]}), "")
    monkeypatch.setattr(sm, "_gh", gh)
    assert sm.only_review_is_red("o/r", "a" * 40) is None


@pytest.mark.parametrize("review, rc", [("why", 0), (None, 1)], ids=["only-the-review", "something-else"])
def test_squash_merge_merges_an_unstable_pr_only_then(monkeypatch, capsys, review, rc):
    head, merged = "a" * 40, []

    def gh(args, stdin=None):
        if args[0] == "-X":
            merged.append(json.loads(stdin)["sha"])
            return 0, '{"merged": true, "sha": "b"}', ""
        return 0, json.dumps({"title": "fix(dx): x", "state": "open", "draft": False,
                              "mergeable_state": "unstable", "base": {"ref": "main"},
                              "head": {"sha": head}}), ""
    monkeypatch.setattr(sm, "_gh", gh)
    monkeypatch.setattr(sm, "stale_refusal", lambda *a: None)
    monkeypatch.setattr(sm, "only_review_is_red", lambda *a: review)
    assert sm.main(["7", "--merge"]) == rc
    assert merged == ([head] if review else [])
    assert (f"{ir.CONTEXT}: why" in capsys.readouterr().err) is bool(review)
