"""check_blocker_tracking_open.py（#4534、#4887）：blocker／default_exception 與暫時豁免的 tracking
必須是本 repo 開著的 issue。GitHub 呼叫一律以 monkeypatch 換掉，不連網。"""
from __future__ import annotations

import importlib.util
import json
import sys
import urllib.error
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_blocker_tracking_open.py"
_spec = importlib.util.spec_from_file_location("check_blocker_tracking_open", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
sys.modules["check_blocker_tracking_open"] = mod
_spec.loader.exec_module(mod)

OWNER, REPO = "vencil", "dynamic-alerting-integrations"
REPO_URL = f"https://api.github.com/repos/{OWNER}/{REPO}"


def issue(state="open", reason=None, repo_url=REPO_URL, pr=False):
    body = {"state": state, "state_reason": reason, "repository_url": repo_url}
    if pr:
        body["pull_request"] = {"url": "x"}
    return body


@pytest.mark.parametrize("status,body,ok", [
    (200, issue(), True),
    (200, issue("closed", "completed"), False),
    # 「永遠不拿掉」要改條目，不是讓它指向關掉的票
    (200, issue("closed", "not_planned"), False),
    (200, issue(pr=True), False),
    # 票被轉移：GitHub 轉址到別的 repo，那邊開著也不算
    (200, issue(repo_url="https://api.github.com/repos/other/repo"), False),
    (404, None, False),
    (410, None, False),
    # GitHub 回的是正式大小寫（Dynamic-Alerting-Integrations），--gh-repo 預設全小寫
    (200, issue(repo_url="https://api.github.com/repos/vencil/Dynamic-Alerting-Integrations"), True),
], ids=["open", "closed-completed", "closed-not-planned", "pull-request",
        "transferred", "404", "410", "repo-name-case"])
def test_verdict(status, body, ok):
    assert (mod.verdict(7, status, body, OWNER, REPO) is None) == ok


@pytest.mark.parametrize("status,body", [
    (500, None), (403, None), (200, []), (200, {"x": 1}),
    # 判不了的回應不能讀成「已轉移」或「已關閉」
    (200, {"state": "open"}), (200, {"state": "open", "repository_url": ""}),
    (200, {"state": "pending", "repository_url": REPO_URL}),
], ids=["500", "403", "not-object", "no-state", "no-repository-url",
        "empty-repository-url", "unknown-state"])
def test_verdict_unmeasured(status, body):
    """量不到不是通過，也不是違規。"""
    with pytest.raises(mod.Unmeasured):
        mod.verdict(7, status, body, OWNER, REPO)


DOC = {
    "keys": {
        "a": {"blocker": {"kind": "unmeasured", "tracking": 11}},
        "b": {"default_exception": {"tracking": 12}},
        "c": {"blocker": {"kind": "unwired", "tracking": 11}},
        "d": {},
    },
    # 出處，不是承接的票：指向已關的票是正常的
    "retired_keys": {"old": {"replaced_by": None, "tracking": 13}},
}


def test_owned_tracking_skips_retired_keys():
    assert mod.owned_tracking(DOC) == {11: ["a.blocker", "c.blocker"],
                                       12: ["b.default_exception"]}


def test_the_committed_registry_has_owned_tracking():
    """守衛的對象真的在：registry 讀得到 blocker，否則本工具恆綠。"""
    doc = mod._registry_lib.load_registry()
    assert mod.owned_tracking(doc)


@pytest.fixture
def run(monkeypatch, capsys):
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.setattr(mod._registry_lib, "load_registry", lambda _p=None: DOC)
    # The committed lint-exemptions.toml is not this fixture's input: an entry
    # with tracking there must not change what these tests ask GitHub about.
    monkeypatch.setattr(mod._lint_exemptions, "load_exemptions", lambda: ())

    def _run(answers, *argv):
        def fetch(n, owner, repo, token):
            a = answers[n]
            if isinstance(a, BaseException):
                raise a
            return a
        monkeypatch.setattr(mod, "fetch_issue", fetch)
        rc = mod.main(["--ci", *argv])
        if isinstance(rc, mod.Report):
            return rc.status, json.loads(json.dumps(rc.document))
        return rc, capsys.readouterr()
    return _run


def test_all_open_is_rc0(run):
    rc, _ = run({11: (200, issue()), 12: (200, issue())})
    assert rc == 0


def test_closed_tracking_is_rc1_and_names_the_keys(run):
    rc, doc = run({11: (200, issue("closed", "completed")), 12: (200, issue())}, "--json")
    assert rc == 1
    assert doc["problems"] == [{"issue": 11, "reason": doc["problems"][0]["reason"],
                                "referenced_by": ["a.blocker", "c.blocker"]}]


def test_transport_error_is_rc2(run):
    rc, _ = run({11: urllib.error.URLError("down"), 12: (200, issue())})
    assert rc == 2


def test_unexpected_status_is_rc2(run):
    rc, _ = run({11: (502, None), 12: (200, issue())})
    assert rc == 2


@pytest.mark.parametrize("text", ["keys: {}\nkeys: {}\n", "keys: [\n"],
                         ids=["duplicate-key", "broken-yaml"])
def test_unreadable_registry_is_rc2_with_one_line(tmp_path, monkeypatch, capsys, text):
    """讀不了的 registry 走工具自己的「量不到」，不是 crash 路徑的 traceback。"""
    monkeypatch.setenv("GH_TOKEN", "t")
    f = tmp_path / "r.yaml"
    f.write_text(text, encoding="utf-8")
    assert mod.main(["--ci", "--registry", str(f)]) == 2
    assert "registry 讀不了" in capsys.readouterr().err


def test_no_token_is_rc2(run, monkeypatch):
    monkeypatch.delenv("GH_TOKEN")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    rc, _ = run({})
    assert rc == 2


# --- lint-exemptions.toml 的 tracking（#4887）-------------------------------

_EXEMPTIONS = mod._lint_exemptions.parse_exemptions('''
[[exemption]]
lint = "codename-gate"
path = "docs/a.md"
reason = "temporary, until the rename lands"
tracking = 12

[[exemption]]
lint = "codename-gate"
path = "docs/b.md"
reason = "permanent: no tracking issue"
''')


def test_a_closed_exemption_tracking_issue_is_rc1_and_names_the_entry(run, monkeypatch):
    monkeypatch.setattr(mod._lint_exemptions, "load_exemptions", lambda: _EXEMPTIONS)
    rc, doc = run({11: (200, issue()), 12: (200, issue("closed", "completed"))}, "--json")
    assert rc == 1
    assert doc["problems"][0]["issue"] == 12
    assert doc["problems"][0]["referenced_by"] == [
        "b.default_exception", "lint-exemptions.toml: [codename-gate] docs/a.md"]


def test_an_unreadable_exemption_file_is_rc2(run, monkeypatch, capsys):
    def broken():
        raise mod._lint_exemptions.ExemptionFileError("lint-exemptions.toml: not valid TOML")
    monkeypatch.setattr(mod._lint_exemptions, "load_exemptions", broken)
    rc, out = run({11: (200, issue()), 12: (200, issue())})
    assert rc == 2
    assert "not valid TOML" in out.err
