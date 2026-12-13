"""scaffold 印給 operator 的每一行都跟著 DA_LANG 走（dev-rules §9c：整支工具一起換語言）。

`test_bilingual_help_contract.py` 只量 ``--help``；這裡量**執行時**的輸出：互動流程
（經 stdin 餵答案，含重問、閾值逐項、維護／靜音／去重／路由各段）、非互動模式、
``--from-onboard``、``--catalog`` 與幾條拒收路徑，以子行程真跑。

* ``DA_LANG=en``：stdout 與 stderr 都不得有 CJK——用的是 ENGLISH_ONLY 那一桶同一個
  述詞（``CJK_RE``，從該檔 import，不另抄一份）。
* ``DA_LANG=zh``：同一組輸入照樣跑完（rc 相同），而且輸出確實是中文（不然 en 那邊
  「沒有 CJK」可能只是什麼都沒印）。

⛔ 寫出的檔案（``scaffold-report.txt``、conf.d 檔頭註解）**不在**量測範圍：產出物不
跟著 locale 變（GitOps 可重現，與 ``da-tools init`` 的產出物同一條），所以這裡只讀
兩條串流，不讀檔。

da-guard：寫 conf.d 要它，``tests/conftest.py`` 在 session 起手時把
``$DA_GUARD_BINARY`` 設進環境，子行程繼承。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from test_bilingual_help_contract import CJK_RE

import scaffold_tenant

TOOL = scaffold_tenant.__file__
TIMEOUT_S = 120
LANGS = {"en": "en_US.UTF-8", "zh": "zh_TW.UTF-8"}


def _threshold_count(dbs: list[str]) -> int:
    """How many threshold prompts `prompt_tenant_overrides` asks for *dbs*."""
    return sum(len(scaffold_tenant.RULE_PACKS[db].get("thresholds", {})) for db in dbs)


def _interactive_answers(receiver: list[str]) -> str:
    """One whole interactive run's stdin: every prompt the flow asks, in order.

    The DB question is answered wrong three ways first (empty, separators
    only, an unknown name) so each re-ask line is printed; thresholds are
    customised (every `prompt_value` line, the counter-example ⚠ line of
    oracle included); maintenance and silent mode take an expiry and a reason.
    """
    dbs = ["kubernetes", "postgresql", "oracle"]
    lines = [
        "lang-probe",            # tenant
        "", ",,", "zz",          # DB pick: said and asked again, three times
        "1,oracle",              # postgresql (by number), oracle (by name)
        "y",                     # customise thresholds
        "ns1,ns2",               # namespaces (N:1)
        "",                      # profile: none (one not defined is refused by da-guard)
        *[""] * _threshold_count(dbs),
        "y", "2026-04-01T00:00:00Z", "maintenance window",   # maintenance
        "2", "2026-04-01T00:00:00Z", "",                     # silent: warning
        "2",                                                 # dedup: disable
        *receiver,
    ]
    return "\n".join(lines) + "\n"


_EMAIL = ["email", "ops@example.com", "smtp.example.com:587", "", "", "", ""]
_UNKNOWN_RECEIVER = ["carrier-pigeon"]


def _run(lang: str, args: list[str], tmp_path, stdin: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["DA_LANG"] = LANGS[lang]
    env["PYTHONIOENCODING"] = "utf-8"
    out = tmp_path / "out"
    return subprocess.run(
        [sys.executable, TOOL, *args, "-o", str(out)],
        input=stdin.encode("utf-8"), capture_output=True, timeout=TIMEOUT_S, env=env,
        cwd=str(tmp_path),
    )


def _onboard_hints(tmp_path, body: dict) -> str:
    path = tmp_path / "onboard-hints.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return str(path)


#: name → (args, stdin, expected rc). Each is run once per language.
CASES = {
    "interactive_email": ([], _interactive_answers(_EMAIL), 0),
    "interactive_unknown_receiver": ([], _interactive_answers(_UNKNOWN_RECEIVER), 0),
    "interactive_empty_tenant": ([], "\n", 2),
    "interactive_invalid_tenant": ([], "Bad_Id\n", 2),
    "non_interactive": (["--tenant", "lang-probe", "--db", "mariadb,oracle",
                         "--topology", "N:1", "--silent-mode", "warning",
                         "--routing-receiver", "https://hooks.example.com/x"], "", 0),
    "non_interactive_unsupported_db": (["--tenant", "lang-probe", "--db", "nosuchdb"], "", 2),
    "non_interactive_missing_db": (["--non-interactive", "--tenant", "lang-probe"], "", 2),
    "catalog": (["--catalog"], "", 0),
    "from_onboard": (["--from-onboard", "{hints}"], "", 0),
    "from_onboard_no_tenants": (["--from-onboard", "{empty_hints}"], "", 2),
}


def _materialise(args: list[str], tmp_path) -> list[str]:
    hints = {
        "{hints}": lambda: _onboard_hints(tmp_path, {
            "tenants": ["lang-a", "lang-b"],
            "db_types": {"lang-a": ["redis"], "lang-b": ["mariadb"]},
            "routing_hints": {"lang-a": {"receiver_type": "webhook", "group_wait": "10s"}},
        }),
        "{empty_hints}": lambda: _onboard_hints(tmp_path, {"tenants": []}),
    }
    return [hints[a]() if a in hints else a for a in args]


def _first_cjk(text: str) -> str:
    m = CJK_RE.search(text)
    return text[max(0, m.start() - 60):m.start() + 60] if m else ""


@pytest.mark.parametrize("case", sorted(CASES))
def test_en_run_prints_no_cjk_and_zh_run_completes(case, tmp_path):
    args, stdin, want_rc = CASES[case]
    runs = {}
    for lang in LANGS:
        where = tmp_path / lang
        where.mkdir()
        p = _run(lang, _materialise(args, where), where, stdin)
        out = p.stdout.decode("utf-8", "replace")
        err = p.stderr.decode("utf-8", "replace")
        assert p.returncode == want_rc, (lang, p.returncode, out[-2000:], err[-2000:])
        assert "Traceback" not in err, (lang, err)
        runs[lang] = (out, err)

    en_out, en_err = runs["en"]
    assert en_out or en_err, "the en run printed nothing — the check below would be vacuous"
    for stream, text in (("stdout", en_out), ("stderr", en_err)):
        assert not CJK_RE.search(text), (
            f"{case}: DA_LANG=en {stream} carries CJK — an operator line that does "
            f"not follow DA_LANG (dev-rules §9c: the whole tool). First CJK context: "
            f"{_first_cjk(text)!r}")

    zh_out, zh_err = runs["zh"]
    assert CJK_RE.search(zh_out + zh_err), (
        f"{case}: DA_LANG=zh printed no CJK — the zh text is gone, or the run "
        f"never reached the lines this case is for:\n{zh_out[-1500:]}{zh_err[-1500:]}")


def test_interactive_answers_reach_the_last_question(tmp_path):
    """Non-vacuity of the interactive case: the stdin above answers every
    question (a short stdin would end the run as rc 2 at `prompt_line`, a
    long one would leave answers unread — both make the en check measure a
    different flow). The run ends written, and the email receiver it was
    given is in the tenant file."""
    p = _run("en", [], tmp_path, _interactive_answers(_EMAIL))
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0, out[-2000:] + p.stderr.decode("utf-8", "replace")
    assert out.count("Pick at least 1") == 2 and "Not a choice: zz" in out, out
    assert "Repeat interval" in out and "Tenant config generated" in out, out
    tenant = tmp_path / "out" / scaffold_tenant.CONFD_DIR / "lang-probe.yaml"
    assert "ops@example.com" in tenant.read_text(encoding="utf-8")
