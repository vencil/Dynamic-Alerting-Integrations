"""squash_merge.py — the merge path composes and checks the landed message
(#4224 A6). Pure composition is tested with git's real trailer parser; the
GitHub calls are stubbed at `_gh`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
import squash_merge as sm  # noqa: E402

TRAILERS_A = ("Refs: #10\n"
              "Self-Review-Pass-2: mutant A turned red\n"
              "Co-Authored-By: Bot <bot@example.com>")
TRAILERS_B = ("Refs: #10\n"
              "Self-Review-Pass-2: mutant B turned red\n"
              "Co-Authored-By: Bot <bot@example.com>")


def _msg(header: str, body: str = "", trailers: str = "") -> str:
    parts = [header] + [p for p in (body, trailers) if p]
    return "\n\n".join(parts) + "\n"


def _trailer_block(message: str) -> list[str]:
    return [f"{k}: {v}" for k, v in sm.parse_trailers(message)]


class TestCompose:
    def test_one_commit_keeps_its_body_and_trailers(self):
        out = sm.compose("feat(dx): x", 7, [_msg("feat(dx): x", "why it changed", TRAILERS_A)])
        assert out.splitlines()[0] == "feat(dx): x (#7)"
        assert "why it changed" in out
        assert _trailer_block(out) == TRAILERS_A.splitlines()

    def test_trailers_of_every_commit_land_in_one_block(self):
        """#4333's shape: the landed message must still carry the trailer,
        and git must read every line of the merged block as a trailer."""
        out = sm.compose("feat(dx): x", 7, [
            _msg("fix(dx): a", "body a", TRAILERS_A),
            _msg("fix(dx): b", "body b", TRAILERS_B),
        ])
        assert _trailer_block(out) == [
            "Refs: #10",
            "Self-Review-Pass-2: mutant A turned red",
            "Co-Authored-By: Bot <bot@example.com>",
            "Self-Review-Pass-2: mutant B turned red",
        ]
        assert "* fix(dx): a\n\nbody a" in out and "* fix(dx): b\n\nbody b" in out

    def test_merge_commits_contribute_nothing(self):
        out = sm.compose("feat(dx): x", 7, [
            _msg("fix(dx): a", "body a", TRAILERS_A),
            _msg("Merge branch 'main' into feature", "conflict notes"),
        ])
        assert "conflict notes" not in out and "Merge branch" not in out
        assert "* " not in out  # one kept commit: no per-commit bullets

    def test_a_skipped_commit_still_gives_its_trailers(self):
        """The PR gate accepts a trailer on a fixup commit; main must get it."""
        out = sm.compose("feat(dx): x", 7, [
            _msg("feat(dx): x", "body a"),
            _msg("fixup! feat(dx): x", "", "Self-Review-Pass-2: mutant turned red"),
        ])
        assert _trailer_block(out) == ["Self-Review-Pass-2: mutant turned red"]
        assert "fixup!" not in out

    def test_a_merge_line_in_a_body_does_not_drop_the_commit(self):
        """Only the header decides a skip; the engine's multiline merge
        patterns would otherwise match this ordinary commit's body."""
        out = sm.compose("feat(dx): x", 7, [_msg(
            "feat(dx): x", "Merge branch 'main' into feature was needed first.", TRAILERS_A)])
        assert "was needed first" in out
        assert "Self-Review-Pass-2: mutant A turned red" in out

    def test_prose_sharing_the_trailer_paragraph_is_kept(self):
        """Git parses a known trailer out of a mixed last paragraph; only the
        trailer line moves to the block, the prose stays in the body."""
        msg = "feat(dx): x\n\nMigration needs a restart.\nSigned-off-by: A <a@example.com>\n"
        out = sm.compose("feat(dx): x", 7, [msg])
        assert "Migration needs a restart." in out
        assert _trailer_block(out) == ["Signed-off-by: A <a@example.com>"]

    @pytest.mark.parametrize("raw", [
        "Signed-off-by:A <a@example.com>",           # no space after the colon
        "Signed-off-by:  A <a@example.com>",          # extra space
        "Signed-off-by: A\n <a@example.com>",        # value folded onto the next line
    ], ids=["no-space", "extra-space", "folded"])
    def test_a_trailer_git_normalises_lands_once(self, raw):
        """Git parses each of these to `Signed-off-by: A <a@example.com>`; the
        raw line must leave the body so the block does not carry it twice."""
        out = sm.compose("feat(dx): x", 7, [f"feat(dx): x\n\nwhy\n\n{raw}\n"])
        assert out.count("a@example.com") == 1, out
        assert _trailer_block(out) == ["Signed-off-by: A <a@example.com>"]
        assert "why" in out

    @pytest.mark.parametrize("msg", [
        "fix(dx): a\n\nwhy\n---\nmore\n\nSelf-Review-Pass-2: ok\n",
        "fix(dx): a\n\nwhy\n\nRefs: #1\n\n---\nmore prose\n",
    ], ids=["trailer-below-divider", "divider-below-trailer"])
    def test_trailers_are_read_as_the_gate_reads_them(self, tmp_path, msg):
        """The gate reads `git log %(trailers)`, which does not treat `---` as
        a patch divider: whatever it sees as a trailer must land once, in the
        bottom block, and nowhere else."""
        repo = tmp_path / "r"
        repo.mkdir()
        env = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x.invalid"}
        def git(*a):
            return subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True,
                                  text=True, encoding="utf-8", timeout=30,
                                  env={**os.environ, **env}).stdout
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", msg)
        gate = [ln for ln in git("log", "-1", "--format=%(trailers:only)").splitlines() if ln]
        out = sm.compose("fix(dx): a", 7, [msg, _msg("fix(dx): b", "body b")])
        for t in gate:
            assert out.count(t) == 1, (t, out)
        assert _trailer_block(out) == gate

    def test_a_body_without_trailers_is_kept_whole(self):
        out = sm.compose("docs: x", 7, [_msg("docs: x", "line one\n\nline two")])
        assert "line one\n\nline two" in out
        assert sm.parse_trailers(out) == []


class TestProblems:
    def test_a_composed_message_from_a_clean_pr_passes(self):
        out = sm.compose("feat(dx): x", 4439, [_msg("feat(dx): x", "b", TRAILERS_A)])
        assert sm.problems(out, ROOT) == []

    def test_a_divider_line_in_a_body_is_not_refused(self):
        """The gates read `git log %(trailers)` and accept this; the engine's
        placement check must read it the same way, or the merge path refuses
        a message both gates pass."""
        msg = "fix(dx): a\n\nwhy\n---\nmore\n\nSelf-Review-Pass-2: ok\n"
        assert sm.problems(sm.compose("fix(dx): a", 7, [msg]), ROOT) == []

    def test_the_suffix_can_push_the_header_over(self):
        """92 chars of title + ` (#4439)` = 100 passes; 93 does not."""
        ok = sm.compose("feat: " + "x" * 86, 4439, [_msg("feat: y")])
        over = sm.compose("feat: " + "x" * 87, 4439, [_msg("feat: y")])
        assert sm.problems(ok, ROOT) == []
        assert any("header too long" in p for p in sm.problems(over, ROOT))


class _FakeGh:
    def __init__(self, pr: dict, commits: list[str], merge_rc: int = 0):
        self.pr, self.commits, self.merge_rc = pr, commits, merge_rc
        self.calls: list[tuple] = []

    def __call__(self, args, stdin=None):
        self.calls.append((tuple(args), stdin))
        if args[0] == "-X":
            self.merge_attempted = True
            return self.merge_rc, json.dumps({"sha": "abc"}), "409 head moved"
        if "/commits" in args[0]:
            return 0, json.dumps(_linear(self.commits, self.pr["head"]["sha"])), ""
        pr = dict(self.pr)
        pr.setdefault("commits", len(self.commits))
        if getattr(self, "merge_attempted", False):
            pr["merged"] = self.merged_after
            pr["merge_commit_sha"] = "beef"
        return 0, json.dumps(pr), ""

    merged_after = False


def _linear(messages: list[str], head_sha: str) -> list[dict]:
    """Commit objects as GitHub lists them: a straight first-parent line
    ending at `head_sha`, oldest first."""
    shas = [f"{i:040x}" for i in range(1, len(messages))] + [head_sha]
    return [{"sha": s, "parents": [{"sha": shas[i - 1]}] if i else [{"sha": "0" * 40}],
             "commit": {"message": m}} for i, (s, m) in enumerate(zip(shas, messages))]


class TestBranchMessages:
    def test_a_second_parent_line_is_not_the_branchs_work(self):
        """#4464's shape: `merge -s ours <old tip>` joins commits whose squash
        is already on main. They are in GitHub's list, not on the branch's
        first-parent line, and must not reach the message."""
        def c(sha, msg, *parents):
            return {"sha": sha, "parents": [{"sha": p} for p in parents],
                    "commit": {"message": msg}}
        commits = [
            c("o1", "fix: old, already squashed onto main", "base"),
            c("a1", "feat: own work", "base"),
            c("m1", "Merge remote-tracking branch 'origin/x' into x", "a1", "o1"),
            c("a2", "fix: more own work", "m1"),
        ]
        assert sm.branch_messages(commits, "a2") == [
            "feat: own work",
            "Merge remote-tracking branch 'origin/x' into x",
            "fix: more own work",
        ]

    def test_a_straight_line_keeps_every_commit_in_order(self):
        msgs = ["feat: a", "fix: b", "test: c"]
        assert sm.branch_messages(_linear(msgs, "h" * 40), "h" * 40) == msgs


def _pr(state="clean", **kw):
    base = {"title": "feat(dx): x", "state": "open", "draft": False,
            "mergeable_state": state, "head": {"sha": "f00d" * 10}}
    base.update(kw)
    return base


class TestMain:
    @pytest.fixture(autouse=True)
    def _not_stale(self, monkeypatch):
        """These tests are about the message and GitHub's answers; the stale
        check has its own class below and is switched off here."""
        monkeypatch.setattr(sm, "stale_refusal", lambda *a: None)

    def test_print_only_by_default(self, monkeypatch, capsys):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x", "b", TRAILERS_A)])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7"]) == 0
        assert not any(a[0] == "-X" for a, _ in gh.calls)
        assert "feat(dx): x (#7)" in capsys.readouterr().out

    def test_merge_is_pinned_to_the_head_it_read(self, monkeypatch):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x", "b", TRAILERS_A)])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 0
        (args, stdin), = [c for c in gh.calls if c[0][0] == "-X"]
        sent = json.loads(stdin)
        assert sent["sha"] == "f00d" * 10 and sent["merge_method"] == "squash"
        assert sent["commit_title"] == "feat(dx): x (#7)"
        assert "Self-Review-Pass-2: mutant A turned red" in sent["commit_message"]

    @pytest.mark.parametrize("state", ["blocked", "behind", "dirty", "unstable", "unknown"])
    def test_refuses_unless_clean(self, monkeypatch, state):
        gh = _FakeGh(_pr(state), [_msg("feat(dx): x")])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 1
        assert not any(a[0] == "-X" for a, _ in gh.calls)

    def test_refuses_a_message_that_breaks_the_rules(self, monkeypatch):
        gh = _FakeGh(_pr(title="feat(nosuchscope): x"), [_msg("feat(dx): x")])
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 1
        assert not any(a[0] == "-X" for a, _ in gh.calls)

    def test_a_refused_merge_is_reported_not_swallowed(self, monkeypatch):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x")], merge_rc=1)
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == 1

    def test_refuses_when_github_listed_fewer_commits_than_the_pr_has(self, monkeypatch):
        """GitHub lists at most 250 commits per PR, silently: a message from a
        partial list would drop the rest."""
        gh = _FakeGh(_pr(commits=300), [_msg("feat(dx): x")])
        monkeypatch.setattr(sm, "_gh", gh)
        composed = []
        monkeypatch.setattr(sm, "compose", lambda *a, **k: composed.append(a) or "x\n")
        assert sm.main(["7", "--merge"]) == 1
        assert not any(a[0] == "-X" for a, _ in gh.calls)
        assert composed == []  # nothing is composed from a partial list

    @pytest.mark.parametrize("merged, want", [(True, 0), (False, 1)],
                             ids=["merged-after-all", "unknown"])
    def test_a_timed_out_merge_is_asked_about_not_assumed(self, monkeypatch, capsys,
                                                          merged, want):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x")], merge_rc=124)
        gh.merged_after = merged
        monkeypatch.setattr(sm, "_gh", gh)
        assert sm.main(["7", "--merge"]) == want
        err = capsys.readouterr().err
        if not merged:
            assert "outcome is unknown" in err and "refused" not in err

    def test_gh_failure_is_a_caller_error(self, monkeypatch):
        monkeypatch.setattr(sm, "_gh", lambda args, stdin=None: (127, "", "gh not found"))
        assert sm.main(["7"]) == 2


# Strip inherited GIT_* (a git hook running pytest sets GIT_DIR / GIT_INDEX_FILE:
# init and commit would land in the real repository), then pin a clean config.
_GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
_GIT_ENV |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x.invalid"}

CHART = "helm/federation-gateway/Chart.yaml"
BASELINE = "tools/portal/eslint-directive-baseline.json"


class _Repo:
    """A throwaway repository: `main` and a PR branch cut from it."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.write({CHART: "version: 0.12.0\n", BASELINE: "{}\n", "README.md": "a\n"})
        self.git("commit", "-q", "-m", "base")

    def git(self, *a: str) -> str:
        return subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True,
                              text=True, encoding="utf-8", timeout=30,
                              env=_GIT_ENV).stdout.strip()

    def write(self, files: dict) -> None:
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", "-A")

    def commit_on(self, branch: str, files: dict, start: str = "main") -> str:
        if branch not in self.git("branch", "--format=%(refname:short)").split():
            self.git("branch", branch, start)
        self.git("checkout", "-q", branch)
        self.write(files)
        self.git("commit", "-q", "-m", f"change on {branch}")
        self.git("checkout", "-q", "main")
        return self.git("rev-parse", branch)


@pytest.fixture
def repo(tmp_path):
    return _Repo(tmp_path / "r")


class TestStaleOverlap:
    """#4930's acceptance: each incident is a test. Behind main AND a file
    changed on both sides -> refuse; not behind, or no shared file -> allow."""

    @pytest.mark.parametrize("path, main_text, pr_text", [
        (CHART, "version: 0.12.1\n", "version: 0.12.1\n"),           # #4913 / #4915
        (BASELINE, '{"a.jsx": 1}\n', '{"b.jsx": 1}\n'),               # ESLint baseline
    ], ids=["same-chart-version", "eslint-baseline"])
    def test_behind_and_both_changed_the_file_is_refused(self, repo, path, main_text,
                                                         pr_text):
        head = repo.commit_on("pr", {path: pr_text})
        base = repo.commit_on("main", {path: main_text})
        behind, both = sm.stale_overlap(repo.root, base, head)
        assert behind == 1 and both == [path]

    def test_not_behind_is_allowed(self, repo):
        repo.commit_on("main", {CHART: "version: 0.12.1\n"})
        head = repo.commit_on("pr", {CHART: "version: 0.12.2\n"})
        assert sm.stale_overlap(repo.root, repo.git("rev-parse", "main"), head) == (0, [])

    def test_behind_without_a_shared_file_is_allowed(self, repo):
        head = repo.commit_on("pr", {CHART: "version: 0.12.1\n"})
        base = repo.commit_on("main", {"README.md": "b\n"})
        assert sm.stale_overlap(repo.root, base, head) == (1, [])

    def test_a_branch_that_already_took_main_in_is_not_behind(self, repo):
        repo.commit_on("main", {CHART: "version: 0.12.1\n"})
        repo.commit_on("pr", {"README.md": "c\n"}, start="main~1")
        repo.git("checkout", "-q", "pr")
        repo.git("merge", "-q", "--no-edit", "main")
        repo.git("checkout", "-q", "main")
        head = repo.commit_on("pr", {CHART: "version: 0.12.2\n"})
        assert sm.stale_overlap(repo.root, repo.git("rev-parse", "main"), head) == (0, [])

    def test_a_rename_on_one_side_overlaps_an_edit_on_the_other(self, repo):
        head = repo.commit_on("pr", {"README.md": "edited\n"})
        repo.git("mv", "README.md", "README.txt")
        base = repo.commit_on("main", {})
        behind, both = sm.stale_overlap(repo.root, base, head)
        assert behind == 1 and both == ["README.md"]

    def test_a_copy_on_one_side_overlaps_an_edit_of_its_source(self, repo):
        text = "".join(f"line {i}\n" for i in range(40))
        repo.commit_on("main", {"src.txt": text})
        head = repo.commit_on("pr", {"copy.txt": text})
        base = repo.commit_on("main", {"src.txt": text + "more\n"})
        behind, both = sm.stale_overlap(repo.root, base, head)
        assert behind == 1 and both == ["src.txt"]

    def test_no_merge_base_is_no_verdict(self, repo):
        repo.git("checkout", "-q", "--orphan", "other")
        repo.git("commit", "-q", "-m", "unrelated")
        other = repo.git("rev-parse", "HEAD")
        repo.git("checkout", "-q", "-f", "main")
        with pytest.raises(sm.StaleCheckError):
            sm.stale_overlap(repo.root, repo.git("rev-parse", "main"), other)


class TestFetchPrAndBase:
    """Against a real origin: a bare repository with a `refs/pull/7/head`,
    cloned shallow as a remote session's checkout is."""

    @pytest.fixture
    def clone(self, repo, tmp_path):
        head = repo.commit_on("pr", {CHART: "version: 0.12.1\n"})
        for i in range(3):
            repo.commit_on("main", {f"m{i}.txt": "x\n"})
        base = repo.commit_on("main", {CHART: "version: 0.12.1\n"})
        origin = tmp_path / "t" / "origin.git"
        repo.git("clone", "-q", "--bare", str(repo.root), str(origin))
        repo.git("--git-dir", str(origin), "update-ref", "refs/pull/7/head", head)
        work = tmp_path / "work"
        repo.git("clone", "-q", "--depth=1", f"file://{origin}", str(work))
        return work, base, head

    def test_fetches_deepens_and_finds_the_overlap(self, clone):
        work, base, head = clone
        assert sm.fetch_pr_and_base(work, "T/Origin", 7, "main", head) == base
        assert sm.stale_overlap(work, base, head) == (4, [CHART])
        assert sm.stale_refusal(work, "t/origin", 7, "main", head) is not None
        # the run's own refs are gone afterwards
        assert subprocess.run(["git", "for-each-ref", "refs/squash-merge"], cwd=work,
                              capture_output=True, text=True, encoding="utf-8",
                              timeout=30, env=_GIT_ENV).stdout == ""

    def test_reads_the_remote_of_repo_not_origin(self, clone, repo):
        work, base, head = clone
        repo.git("-C", str(work), "remote", "rename", "origin", "upstream")
        repo.git("-C", str(work), "remote", "add", "origin", "https://example.invalid/fork/x")
        assert sm.fetch_pr_and_base(work, "t/origin", 7, "main", head) == base
        why = sm.stale_refusal(work, "other/repo", 7, "main", head)
        assert why and "no git remote fetches other/repo" in why

    def test_a_head_that_moved_is_refused(self, clone):
        work, _, _ = clone
        why = sm.stale_refusal(work, "t/origin", 7, "main", "0" * 40)
        assert why and "head moved" in why

    def test_an_inherited_git_dir_does_not_redirect_it(self, clone, monkeypatch, repo):
        work, base, head = clone
        monkeypatch.setenv("GIT_DIR", str(repo.root / ".git"))
        assert sm.fetch_pr_and_base(work, "t/origin", 7, "main", head) == base


class TestStaleRefusal:
    def test_failing_to_decide_refuses(self, monkeypatch):
        def boom(*a):
            raise sm.StaleCheckError("fetch failed")
        monkeypatch.setattr(sm, "fetch_pr_and_base", boom)
        why = sm.stale_refusal(ROOT, "o/r", 7, "main", "f00d" * 10)
        assert why and "cannot tell" in why

    def test_names_the_shared_files(self, monkeypatch):
        monkeypatch.setattr(sm, "fetch_pr_and_base", lambda *a: "b" * 40)
        monkeypatch.setattr(sm, "stale_overlap", lambda *a: (3, [CHART]))
        why = sm.stale_refusal(ROOT, "o/r", 7, "main", "f00d" * 10)
        assert why and CHART in why and "3 commit(s) behind" in why

    def test_no_shared_file_is_no_refusal(self, monkeypatch):
        monkeypatch.setattr(sm, "fetch_pr_and_base", lambda *a: "b" * 40)
        monkeypatch.setattr(sm, "stale_overlap", lambda *a: (3, []))
        assert sm.stale_refusal(ROOT, "o/r", 7, "main", "f00d" * 10) is None

    def test_print_only_warns_but_does_not_fail(self, monkeypatch, capsys):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x", "b", TRAILERS_A)])
        monkeypatch.setattr(sm, "_gh", gh)
        monkeypatch.setattr(sm, "stale_refusal", lambda *a: "stale: " + CHART)
        assert sm.main(["7"]) == 0
        assert "--merge would refuse" in capsys.readouterr().err

    @pytest.mark.parametrize("change", [{"base": {"ref": "release"}},
                                        {"head": {"sha": "beef" * 10}}],
                             ids=["retargeted", "pushed"])
    def test_a_pr_changed_after_the_check_is_not_merged(self, monkeypatch, change):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x", "b", TRAILERS_A)])
        reads = []
        def gh_changing(args, stdin=None):
            if args[0].endswith("/pulls/7"):
                reads.append(1)
                if len(reads) > 1:
                    return 0, json.dumps({**_pr(), **change}), ""
            return gh(args, stdin)
        monkeypatch.setattr(sm, "_gh", gh_changing)
        monkeypatch.setattr(sm, "stale_refusal", lambda *a: None)
        assert sm.main(["7", "--merge"]) == 1
        assert not any(a[0] == "-X" for a, _ in gh.calls)

    def test_main_does_not_merge_a_stale_pr(self, monkeypatch, capsys):
        gh = _FakeGh(_pr(), [_msg("feat(dx): x", "b", TRAILERS_A)])
        monkeypatch.setattr(sm, "_gh", gh)
        monkeypatch.setattr(sm, "stale_refusal", lambda *a: "stale: " + CHART)
        assert sm.main(["7", "--merge"]) == 1
        assert not any(a[0] == "-X" for a, _ in gh.calls)
        assert CHART in capsys.readouterr().err


def test_the_cli_runs_as_a_script():
    proc = subprocess.run([sys.executable, str(ROOT / "scripts/tools/dx/squash_merge.py"),
                           "--help"], capture_output=True, text=True, encoding="utf-8",
                          timeout=60)
    assert proc.returncode == 0 and "--merge" in proc.stdout
