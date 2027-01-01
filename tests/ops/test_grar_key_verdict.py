"""ADR-205 §5：路由產生器 `--validate` 報出共用判決（`_lib_key_verdict`）。

- 判到的鍵印在 stderr（validate-config 的 `routes` 列就是這次執行），各是一筆
  `blocks: never` 的 finding；結束碼不變（#3016 之前只報不擋）。
- 產生器在 `_validate_mode` 之前就結束的樹（沒有可產生的路由或抑制規則，
  rc 1）也判。
- 只在 `--validate`；拒收的樹不判。
- 判不出來（da-guard 失敗，或判決丟出任何例外，含 SystemExit）只是一行
  NOTICE，結束碼照產生器的判定（決定 5）。
- 產生器容器以 `key_verdict=False` 呼叫：它自己在子期限內判，不在 `gar.main`
  裡再判一次。

Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _grar_findings_cases as cases  # noqa: E402
import _gsvc_harness as h  # noqa: E402

import _gsvc_child as child  # noqa: E402
import _gsvc_proto as proto  # noqa: E402
import _lib_key_verdict as kv  # noqa: E402
import _lib_tenant_values as tv  # noqa: E402
import generate_alertmanager_routes as gar  # noqa: E402
from _lib_validation import shown_key  # noqa: E402

#: The route generator reads trees Go names paths on as its own findings.
pytestmark = pytest.mark.usefixtures("judging_run")

DEFAULTS = "defaults:\n  mysql_connection_usage_percent: 80\n"
# No `_routing`: only the severity-dedup inhibit rule is rendered.
THRESHOLDS_ONLY = {
    "_defaults.yaml": DEFAULTS,
    "t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: \"70\"\n"
                "    mysql_conections: \"70\"\n    _routng: x\n",
}
# Nothing to render (no `_routing`, dedup off): the generator ends before
# `_validate_mode`, at "No valid routes or inhibit rules generated" (rc 1).
NOTHING_RENDERED = {
    "_defaults.yaml": DEFAULTS,
    "t-a.yaml": "tenants:\n  t-a:\n    mysql_conections: \"70\"\n    _severity_dedup: disable\n",
}
ROUTED = {
    "_defaults.yaml": DEFAULTS,
    "t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: \"70\"\n    mysql_conections: \"70\"\n"
                "    _routing:\n      receiver:\n        type: webhook\n"
                "        url: https://hooks.example.com/t-a\n",
}


def _cli(tmp_path: Path, files: dict[str, str], *argv: str):
    d = h.write_tree(tmp_path / "conf.d", files)
    out = tmp_path / "findings.json"
    res = cases.run_gar(d, list(argv), ["--findings-json", str(out)])
    return res, json.loads(out.read_text(encoding="utf-8"))


def _key_records(doc: dict) -> list[dict]:
    return [r for r in doc["findings"] if r["kind"].startswith("key_")]


@pytest.mark.parametrize("files", [THRESHOLDS_ONLY, NOTHING_RENDERED, ROUTED],
                         ids=["no-routing", "nothing-rendered", "routed"])
def test_validate_fails_on_the_shared_verdicts_errors(tmp_path, files):
    """#3016: an error the shared verdict gives fails `--validate` (rc 1) on
    every path the run ends on — after rendering, and where it ends with
    nothing to render."""
    res, doc = _cli(tmp_path, files, "--validate", "--strict")
    assert res.returncode == 1, res.stderr
    tree = tmp_path / "conf.d"
    want = [kv.finding_line(f, 5) for f in kv.judge_tree(tree).findings]
    assert any("mysql_conections" in w for w in want), want  # the case judges something
    for w in want:
        assert f"key verdict: {w}" in res.stderr, res.stderr
    recs = _key_records(doc)
    assert [r["message"] for r in recs] == [f"ERROR: key verdict: {w}" for w in want]
    for r in recs:
        assert (r["kind"], r["blocks"], r["severity"]) == ("key_unread", "validate", "error"), r
        assert (r["tenant"], r["file"]) == ("t-a", "t-a.yaml"), r
    assert {r["field"] for r in recs} >= {"mysql_conections"}
    assert doc["exit_code"] == 1


def test_a_reserved_keys_schedule_fails_validate(tmp_path):
    """#3834: a reserved key written with a time window in the tenant's own
    file is read as its `default` alone (#3269) — before this, `--validate`
    passed it (`OK: all configs valid`). Now the verdict's schedule_unread
    error fails the run; the same window on a threshold key is read and
    passes."""
    window = "      default: disable\n      overrides:\n        - {window: \"01:00-02:00\", value: all}\n"
    res, doc = _cli(tmp_path, {"_defaults.yaml": DEFAULTS,
                               "t-a.yaml": "tenants:\n  t-a:\n    _silent_mode:\n" + window},
                    "--validate")
    assert res.returncode == 1, res.stderr
    assert [(r["kind"], r["blocks"], r["severity"], r["field"]) for r in _key_records(doc)] == [
        ("key_schedule_unread", "validate", "error", "_silent_mode")], doc
    res, doc = _cli(tmp_path / "threshold", {
        "_defaults.yaml": DEFAULTS,
        "t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent:\n      default: \"70\"\n"
                    "      overrides:\n        - {window: \"01:00-02:00\", value: \"90\"}\n"},
        "--validate")
    assert res.returncode == 0, res.stderr
    assert _key_records(doc) == [], doc


def test_two_keys_of_one_series_fail_validate(tmp_path):
    """#5198: `X: "90:critical"` beside `X_critical` is one /metrics series,
    and the exporter's scrape fails for every tenant (HTTP 500) — before
    this, `--validate` passed it. Either key alone passes."""
    base = '    mysql_connection_usage_percent: "90:critical"\n'
    crit = '    mysql_connection_usage_percent_critical: "95"\n'
    res, doc = _cli(tmp_path, {"_defaults.yaml": DEFAULTS, "t-a.yaml": "tenants:\n  t-a:\n" + base + crit},
                    "--validate")
    assert res.returncode == 1, res.stderr
    assert [(r["kind"], r["blocks"], r["severity"], r["field"], r["tenant"]) for r in _key_records(doc)] == [
        ("key_series_collision", "validate", "error", "mysql_connection_usage_percent", "t-a")], doc
    assert "`mysql_connection_usage_percent_critical`" in res.stderr, res.stderr
    for name, body in {"base": base, "critical": crit}.items():
        res, doc = _cli(tmp_path / name, {"_defaults.yaml": DEFAULTS, "t-a.yaml": "tenants:\n  t-a:\n" + body},
                        "--validate")
        assert res.returncode == 0 and _key_records(doc) == [], (name, res.stderr)


def test_a_warning_alone_does_not_fail_validate(tmp_path):
    """A `disable` that switches nothing off is a warning (decision 8): it is
    reported, `blocks: never`, and the run passes."""
    files = {"_defaults.yaml": DEFAULTS,
             "t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: \"70\"\n    mysql_slave_lagg: disable\n"}
    res, doc = _cli(tmp_path, files, "--validate")
    assert res.returncode == 0, res.stderr
    assert [(r["kind"], r["blocks"], r["severity"]) for r in _key_records(doc)] == [
        ("key_disable_noop", "never", "warning")], doc


def test_without_validate_nothing_is_judged(tmp_path):
    res, doc = _cli(tmp_path, ROUTED, "--dry-run")
    assert "key verdict" not in res.stderr
    assert _key_records(doc) == []


def test_a_refused_tree_is_not_judged(tmp_path):
    files = dict(THRESHOLDS_ONLY, **{"t-b.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: \"1\"\n"})
    res, doc = _cli(tmp_path, files, "--validate")
    assert res.returncode == 1, res.stderr  # a tenant declared twice
    assert "key verdict" not in res.stderr
    assert _key_records(doc) == []


def test_a_tree_with_no_root_platform_file_is_judged(tmp_path):
    """#3832 (ADR-205 §7): a tree with no root platform file is
    judged as any other — the thresholds the platform ships armed are built
    into the readers, so a tenant writing one is read and `--validate`
    passes; no `key_undecidable` line."""
    files = {"t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: \"70\"\n"}
    res, doc = _cli(tmp_path, files, "--validate")
    assert res.returncode == 0, res.stderr
    assert [r for r in _key_records(doc) if r["kind"] == "key_undecidable"] == [], doc


def test_an_error_in_a_tree_with_no_root_platform_file_is_reported_alone(tmp_path):
    """#3832: with no root platform file, an unread key is the one blocking
    line; no undecidable line beside it."""
    files = {"t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: \"70\"\n    _routng: x\n"}
    res, doc = _cli(tmp_path, files, "--validate")
    assert res.returncode == 1, res.stderr
    got = {(r["kind"], r["severity"], r["blocks"]) for r in _key_records(doc)}
    assert got == {("key_unread", "error", "validate")}, doc


def test_a_key_name_with_a_control_character_is_never_printed_raw(tmp_path):
    """#3016 review: a tenant's key name in a blocking key verdict line goes
    through safe_label; a key that is not name-like is not printed at all
    (#1560 ⑤-b: it may be a URL), only its stand-in (#3703). #3996: the line
    is printed once — the FAIL summary counts it, it does not repeat it."""
    files = dict(THRESHOLDS_ONLY, **{"t-a.yaml": "tenants:\n  t-a:\n    \"mysql_conn\\e[2Jx\": \"1\"\n"})
    res, _ = _cli(tmp_path, files, "--validate")
    assert res.returncode == 1, res.stderr
    shown = f"`{shown_key('mysql_conn' + chr(0x1b) + '[2Jx')}`"  # #3703: its stand-in
    assert res.stderr.count(shown) == 1 and "FAIL: 1 error(s) found (listed above)" in res.stderr, \
        res.stderr
    assert "mysql_conn" not in res.stderr
    assert "\x1b" not in res.stderr


def test_a_routing_only_root_defaults_file_passes(tmp_path):
    """#3016: a root `_defaults.yaml` holding only `_routing_defaults` (no
    `defaults:` wrapper, so effective reads the whole document) is valid —
    the route generator reads the key there; the verdict must not call it
    unread now that the gates block."""
    files = {"_defaults.yaml": "_routing_defaults:\n  receiver:\n    type: webhook\n"
                               "    url: https://hooks.example.com/noc\n",
             "t-a.yaml": "tenants:\n  t-a:\n    _routing:\n      receiver:\n        type: webhook\n"
                         "        url: https://hooks.example.com/t-a\n"}
    res, doc = _cli(tmp_path, files, "--validate")
    assert res.returncode == 0, res.stderr
    assert [r for r in _key_records(doc) if r["kind"] == "key_unread"] == [], doc


def test_a_tree_with_only_routing_and_no_root_platform_file_passes(tmp_path):
    """ADR-205 §7: a tree with only routing settings and no root
    platform file passes, rc 0, with no key verdict line."""
    files = {"t-a.yaml": "tenants:\n  t-a:\n    _routing:\n      receiver:\n        type: webhook\n"
                         "        url: https://hooks.example.com/t-a\n"}
    res, doc = _cli(tmp_path, files, "--validate")
    assert res.returncode == 0, res.stderr
    # #3832: no tree is undecidable any more, so no note either.
    assert _key_records(doc) == [], doc


# ── in-process: a verdict that cannot be given, and who asks for one ──────

def _main(tmp_path, monkeypatch, judge, files=THRESHOLDS_ONLY, **kw):
    d = h.write_tree(tmp_path / "conf.d", files)
    monkeypatch.setattr(kv, "judge_tree", judge)
    with pytest.raises(SystemExit) as exc:
        gar.main(["--config-dir", str(d), "--validate"], **kw)
    return gar._exit_code_of(exc.value)


@pytest.mark.parametrize("exc, rc", [
    (tv.ServedValuesError("da-guard served-values exited -6", -6, ""), 1),
    # The binary's own fault is no verdict on the config: rc 2 (#3016 review).
    (tv.DaGuardNotFoundError("no da-guard"), 2),
    (tv.DaGuardError("da-guard key-verdict exited 139", 139, "", broken=True), 2),
    (tv.DaGuardError("da-guard key-verdict: no field blocks", 0, "", stale=True), 2),
    (SystemExit(3), 1),
    (ValueError("anything else"), 1),
], ids=["served-values", "no-da-guard", "broken", "stale", "system-exit", "value-error"])
def test_a_verdict_that_fails_fails_validate(tmp_path, monkeypatch, capsys, exc, rc):
    """#3016: no verdict, no pass — as tenant-api refuses a write it has no
    verdict for (decision 5)."""
    def fail(*_a, **_k):
        raise exc
    assert _main(tmp_path, monkeypatch, fail) == rc
    err = capsys.readouterr().err
    assert "ERROR: key verdict incomplete: the keys no reader reads were not judged" in err, err
    assert type(exc).__name__ in err


def test_key_verdict_false_asks_for_none(tmp_path, monkeypatch, capsys):
    calls = []

    def judge(*a, **k):
        calls.append(a)
        return kv.TreeVerdict({}, [])
    assert _main(tmp_path, monkeypatch, judge, key_verdict=False) == 0
    assert calls == []
    assert "key verdict" not in capsys.readouterr().err
    assert _main(tmp_path, monkeypatch, judge) == 0  # the control: the CLI default asks
    assert len(calls) == 1


@pytest.mark.parametrize("stale_memory_end", [False, True])
def test_the_generator_container_does_not_judge_keys_inside_the_generator(
        tmp_path, monkeypatch, stale_memory_end):
    """The container runs `gar.main` in its judgement process and judges the
    keys itself afterwards (`_gsvc_child.key_verdict`, its own deadline): the
    generator must not judge them a second time, outside it.

    #3961: a program-end record left in this process by anything before the
    judgement (here a memory end, as an earlier test on the same worker left
    one) is not this judgement's: `_judge` starts from no records, so it does
    not answer `memory` for a run that never ran out of memory."""
    if stale_memory_end:
        import _lib_tool_fault as tf
        monkeypatch.setattr(tf, "_RECORDS", [])
        tf.record("da-guard", "served-values", tf.MEMORY_END)
    repo = h.init_repo(tmp_path / "repo")
    base = h.commit_tree(repo, {"_defaults.yaml": DEFAULTS,
                                "t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: \"50\"\n"})
    write = proto.Write("t-a.yaml", h.b64("tenants:\n  t-a:\n    mysql_conections: \"50\"\n"))
    req = proto.ValidateRequest(base, (write,), 20000)
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    job = child.ChildJob(request=req, job_dir=str(job_dir), repo=str(repo), config_subdir="conf.d",
                         git="git", object_format="sha1", memory_limit=0, policy_copy=None,
                         policy_sha256=None, store_entries={}, max_transfer=1 << 20,
                         deadline_at=time.monotonic() + 60)
    calls = []

    def judge(*a, **k):
        calls.append(a)
        return kv.TreeVerdict({}, [])
    monkeypatch.setattr(kv, "judge_tree", judge)
    monkeypatch.setattr(child, "key_verdict", lambda *_a: {"status": "stubbed"})
    r, w = os.pipe()
    try:
        out = child._judge(job, child._Stream(w, 1 << 20))
    finally:
        os.close(w)
        while os.read(r, 1 << 16):
            pass
        os.close(r)
    assert out.get("rc") == 0, out
    assert out.get("key_verdict") == {"status": "stubbed"}, out  # the container's own ran
    assert calls == [], "the generator judged the keys inside the container"


# ── ADR-205 §11: the exporter's key checks, printed as it words them ──────

KEY_CHECKS = {
    "_defaults.yaml": "defaults:\n  container_cpu: 80\n  mysql_threads_running: 30\n",
    "t-a.yaml": "tenants:\n  t-a:\n    mysql_threads_running: \"40\"\n"
                "    container_cpu{version=\"V2!\"}: \"5\"\n",
}


def test_validate_prints_the_exporters_key_checks(tmp_path):
    """A `version` label that fails the exporter's check: the
    exporter's own line (da-guard served-values' key_checks), not a judgement
    of this tool's; reported only (`blocks: never`). The run fails on the
    dimensional key itself, which no row reads (its `version` label is not
    declared under `dimensions:`)."""
    res, doc = _cli(tmp_path, KEY_CHECKS, "--validate")
    assert res.returncode == 1, res.stderr
    recs = {r["kind"]: r for r in _key_records(doc)}
    label = recs.get("key_version_label")
    assert label and "key check version_label_charset: metric container_cpu, key <key:" in label["message"], doc
    assert label["field"] == shown_key('container_cpu{version="V2!"}') in label["message"], label
    assert "V2!" not in res.stderr + json.dumps(doc), res.stderr
    assert label["blocks"] == "never" and label["tenant"] == "t-a", label
    assert label["message"].strip() in res.stderr, res.stderr


def test_the_retired_mysql_cpu_key_fails_the_run_and_names_its_replacement(tmp_path):
    """#1231: `mysql_cpu` is no key any more. The run fails on it, and the
    message says which key to write."""
    res, doc = _cli(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
        "t-a.yaml": "tenants:\n  t-a:\n    mysql_cpu: \"40\"\n"}, "--validate")
    assert res.returncode == 1, res.stderr
    [rec] = [r for r in _key_records(doc) if "mysql_cpu" in r["message"]]
    assert "retired threshold key (#1231): write `mysql_threads_running` instead" in rec["message"], rec


def test_without_validate_no_key_check_is_printed(tmp_path):
    """Render mode judges no key name: the tool no longer warns on keys."""
    d = h.write_tree(tmp_path / "conf.d", KEY_CHECKS)
    res = cases.run_gar(d, [], [])
    assert "version" not in res.stderr, res.stderr
