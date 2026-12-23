"""#2883 / ADR-203 §12: offboard_tenant and generate_tenant_metadata read
tenant-api's state records (groups, views, federation subsets, the AccountID
registry) as tenant-api reads them — the JSON `tenant-api state show` prints —
not the `_groups.yaml` & co. tenant-api stopped reading from conf.d in #2856,
and not the records' YAML read again in Python.

Every state document here is printed by a tenant-api built from this checkout
(`state_show` fixture, tests/conftest.py), never hand-written, except where a
test feeds a malformed document on purpose."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
for sub in ("scripts/tools", "scripts/tools/ops", "scripts/tools/dx"):
    sys.path.insert(0, str(_ROOT / sub))

import _lib_tenant_state as lts  # noqa: E402
import offboard_tenant as ot  # noqa: E402
import generate_tenant_metadata as gtm  # noqa: E402

OFFBOARD = _ROOT / "scripts" / "tools" / "ops" / "offboard_tenant.py"

RECORDS = {
    "_groups.yaml": "groups:\n  g-fin:\n    label: Finance\n    members:\n      - db-a\n      - db-b\n"
                    "  g-other:\n    label: Other\n    members: [db-b]\n",
    "_views.yaml": "views:\n  v-a:\n    label: A only\n    filters:\n      tenant: db-a\n"
                   "  v-prod:\n    label: Prod\n    filters:\n      environment: prod\n",
    "_federation.db-a.yaml": "metrics:\n  - up\n",
    "_account_registry.yaml": "schema_version: v1\nnext_account_id: 1001\nallocations:\n  db-a: 1000\n",
}

#: Records tenant-api refuses, by the record they break.
BAD = {
    "_groups.yaml": "groups:\n  g-fin:\n    members: abc\n",
    "_views.yaml": "views:\n  v: {label: a, label: b}\n",
    "_federation.db-a.yaml": "metrics: up\n",
    "_federation_policy.yaml": "whitelist: up\n",
    "_account_registry.yaml": "schema_version: v1\nnext_account_id: 1000\nallocations:\n  db-a: 1000\n",
}


def _load(path, *, lang):
    """``--state <path>`` through its declaration (#3797)."""
    return lts.load_state_file(path, lang=lang)


def _confd(root: Path, extra: dict[str, str] | None = None) -> Path:
    d = root / "conf.d"
    d.mkdir()
    (d / "db-a.yaml").write_text("tenants:\n  db-a:\n    mysql_connections: '70'\n", encoding="utf-8")
    for k, v in (extra or {}).items():
        (d / k).write_text(v, encoding="utf-8")
    return d


def test_state_show_document_is_read(state_show):
    st = _load(state_show(RECORDS), lang="en")
    assert st.keys == sorted(RECORDS)
    assert sorted(st.groups()) == ["g-fin", "g-other"]
    assert st.views()["v-a"]["filters"] == {"tenant": "db-a"}
    assert st.account_id("db-a") == 1000
    assert st.tenant_api_version


def test_state_from_stdin(state_show, monkeypatch):
    import io
    raw = Path(state_show(RECORDS)).read_bytes()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    assert _load("-", lang="en").keys == sorted(RECORDS)


@pytest.mark.parametrize("key", sorted(BAD))
def test_a_problem_never_reads_as_empty(state_show, key):
    st = _load(state_show({**RECORDS, key: BAD[key]}), lang="en")
    prob = st.problem(key)
    assert prob is not None and prob.kind in lts.PROBLEM_KINDS and prob.message
    assert st.has(key)
    with pytest.raises(lts.RecordProblem, match=key.replace(".", r"\.")):
        st.record(key)
    if key == "_groups.yaml":
        with pytest.raises(lts.RecordProblem):
            st.groups()
    if key == "_views.yaml":
        assert prob.kind == "unreadable"  # a key written twice: parse-tree's verdict
        with pytest.raises(lts.RecordProblem):
            st.views()


# ── the old inputs and other documents are refused, naming the commands ──

def _cm_yaml(root: Path) -> Path:
    lines = ["apiVersion: v1", "kind: ConfigMap", "metadata:", "  name: tenant-api-state", "data:"]
    for k, v in RECORDS.items():
        lines.append(f"  {k}: |")
        lines += [f"    {ln}" for ln in v.rstrip("\n").split("\n")]
    p = root / "state.yaml"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _assert_names_the_commands(msg: str, lang: str = "en") -> None:
    assert "kubectl exec deploy/tenant-api -c tenant-api -- tenant-api state show" in msg, msg
    assert "docker run -i --rm" in msg and "state show --from -" in msg, msg
    assert {"en": "a tenant-api that has `state show`",
            "zh": "需要有 `state show` 的 tenant-api"}[lang] in msg, msg


@pytest.mark.parametrize("form", ["configmap-yaml", "configmap-json", "state-dir"])
def test_old_inputs_are_refused_with_the_commands(tmp_path, form):
    if form == "configmap-yaml":
        path = _cm_yaml(tmp_path)
    elif form == "configmap-json":
        path = tmp_path / "cm.json"
        path.write_text(json.dumps({"apiVersion": "v1", "kind": "ConfigMap", "data": RECORDS}),
                        encoding="utf-8")
    else:
        path = tmp_path / "state"
        path.mkdir()
        for k, v in RECORDS.items():
            (path / k).write_text(v, encoding="utf-8")
        # #3797: a directory is refused by the declaration (a document is a
        # regular file), naming the flag — before any content is read.
        from _lib_exitcodes import CallerError
        with pytest.raises(CallerError) as e:
            _load(path, lang="en")
        assert str(e.value) == f"--state {path}: not a regular file"
        return
    with pytest.raises(lts.StateInputError) as e:
        _load(path, lang="en")
    _assert_names_the_commands(str(e.value))


@pytest.mark.parametrize("doc", [
    {"schema": "tenant-api.state-show/v2", "records": []},
    {"records": [{"key": "_groups.yaml", "record": {"groups": {}}, "problem": None}]},
    [],
])
def test_unknown_schema_is_refused(tmp_path, doc):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(lts.StateInputError) as e:
        _load(p, lang="en")
    _assert_names_the_commands(str(e.value))


@pytest.mark.parametrize("records", [
    [{"key": "_groups.yaml", "record": None, "problem": None}],
    [{"key": "_groups.yaml", "record": {"groups": {}}, "problem": {"kind": "rejected", "message": "x"}}],
    [{"key": "_groups.yaml", "record": None, "problem": {"kind": "other", "message": "x"}}],
    [{"key": "db-a.yaml", "record": {}, "problem": None}],
    [{"key": "_groups.yaml", "record": {}, "problem": None}] * 2,
])
def test_malformed_entries_are_refused(tmp_path, records):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"schema": lts.STATE_SHOW_SCHEMA, "records": records}), encoding="utf-8")
    with pytest.raises(lts.StateInputError):
        _load(p, lang="en")


def test_empty_records_are_refused(tmp_path, tenant_api_binary):
    # An empty store (a backup with no records is refused by tenant-api itself).
    store = tmp_path / "state"
    store.mkdir()
    proc = subprocess.run([tenant_api_binary, "state", "show", "--state-store", "dir",
                           "--state-dir", str(store), "--config-dir", str(tmp_path / "conf.d")],
                          capture_output=True, check=False, timeout=60)
    assert proc.returncode == 0, proc.stderr
    p = tmp_path / "state.json"
    p.write_bytes(proc.stdout)
    assert json.loads(proc.stdout)["records"] == []
    with pytest.raises(lts.StateInputError, match="no records"):
        _load(p, lang="en")


def test_missing_file_is_refused(tmp_path):
    from _lib_exitcodes import CallerError
    with pytest.raises(CallerError) as e:  # #3797: the declaration's refusal
        _load(tmp_path / "missing.json", lang="en")
    assert e.value.reason == "file_not_found"


# ── #3512: one language per line, the caller's ──────────────────────────

def test_every_language_says_every_refusal():
    """The table's languages hold the same keys and the same fields: a
    refusal one language can say and another cannot is a KeyError in the
    other's tool."""
    import string
    fields = {lang: {k: sorted((f, c) for _, f, _, c in string.Formatter().parse(v) if f)
                     for k, v in table.items()}
              for lang, table in lts._MSG.items()}
    assert fields["zh"] == fields["en"]


#: Words the Chinese table may keep in ASCII: names of things (formats,
#: fields, the store), not sentences.
_ZH_KEEPS = {"JSON", "ConfigMap", "state", "store", "tenant", "api", "records", "record",
             "problem", "schema", "key", "list", "kind", "message", "unreadable", "rejected",
             "skip", "check"}


@pytest.mark.parametrize("name", sorted(lts._MSG["zh"]))
def test_the_chinese_table_says_it_in_chinese(name):
    """#3512: an English sentence left in a zh slot is a mixed line in a
    Chinese tool. Code spans, fields and <placeholders> are not prose."""
    import re
    prose = re.sub(r"`[^`]*`|\{[^}]*\}|<[^>]*>", " ", lts._MSG["zh"][name])
    words = set(re.findall(r"[A-Za-z]{2,}", prose)) - _ZH_KEEPS
    assert not words, (name, words)


@pytest.mark.parametrize("records", [
    [{"key": "_groups.yaml", "record": None, "problem": None}],
    [{"key": "_groups.yaml", "record": None, "problem": {"kind": "other", "message": "x"}}],
    [{"key": "db-a.yaml", "record": {}, "problem": None}],
    [{"key": "_groups.yaml", "record": {}, "problem": None}] * 2,
    [{"key": "_groups.yaml", "record": [], "problem": None}],
    ["x"],
])
def test_every_malformed_entry_is_refused_in_the_callers_language(tmp_path, records):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"schema": lts.STATE_SHOW_SCHEMA, "records": records}), encoding="utf-8")
    with pytest.raises(lts.StateInputError) as e:
        _load(p, lang="zh")
    assert "records[" in str(e.value) and lts.how_to_get_state("zh") in str(e.value)
    assert lts._MSG["zh"]["sep"] in str(e.value)


def test_the_language_is_the_callers_and_has_no_default(tmp_path):
    with pytest.raises(TypeError):
        lts.load_state(tmp_path / "x.json")  # noqa — no lang
    with pytest.raises(ValueError):
        _load(tmp_path / "x.json", lang="fr")


def _with_a_name_twice(state: str, where: str) -> str:
    """tenant-api's *state* document, rewritten with one name given twice:
    ``top`` — ``records`` again after the real one, holding the views only;
    ``nested`` — ``g-fin`` again inside the groups record, with no members.
    Either way the value kept last drops db-a's group membership (#4693)."""
    doc = json.loads(Path(state).read_text(encoding="utf-8"))
    if where == "top":
        views = [r for r in doc["records"] if r["key"] == "_views.yaml"]
        text = json.dumps(doc)[:-1] + ', "records": ' + json.dumps(views) + "}"
    else:
        rec = next(r for r in doc["records"] if r["key"] == "_groups.yaml")
        groups = rec["record"]["groups"]
        assert "db-a" in groups["g-fin"]["members"]
        rec["record"]["groups"] = "@GROUPS@"
        again = json.dumps(groups)[:-1] + ', "g-fin": {"label": "Finance", "members": []}}'
        text = json.dumps(doc).replace('"@GROUPS@"', again)
    out = Path(state).with_name(f"dup-{where}.json")
    out.write_text(text, encoding="utf-8")
    return str(out)


@pytest.mark.parametrize("where", ["top", "nested"])
@pytest.mark.parametrize("lang", ["en", "zh"])
def test_a_name_given_twice_is_refused(state_show, where, lang):
    """#4693 (#3445, #4064): ``--state`` is decoded as every caller file is
    (`_lib_input.decode_bytes`). A name given twice in one object, at any
    depth, is refused, naming it — never kept last, which dropped the first
    value (db-a's group membership) without a word."""
    path = _with_a_name_twice(state_show(RECORDS), where)
    with pytest.raises(lts.StateInputError) as e:
        _load(path, lang=lang)
    msg = str(e.value)
    name = "records" if where == "top" else "g-fin"
    assert msg.startswith(f"--state {path}: ") and repr(name) in msg, msg
    assert lts._say(lang, "dup_name", name=name) in msg and lts.how_to_get_state(lang) in msg


def test_a_document_nested_too_deeply_is_refused(tmp_path, monkeypatch):
    """#4693: a document deeper than the parser's recursion limit is a
    refusal of --state, not a RecursionError past it. Whether a given depth
    is one is the Python build's business (3.13 raised it at 100 000; CI's
    3.14 did not), so the error is forced, as test_lib_input.py does."""
    import json

    def deep(*_a, **_k):
        raise RecursionError("maximum recursion depth exceeded")
    monkeypatch.setattr(json, "loads", deep)
    p = tmp_path / "deep.json"
    p.write_text("[[1]]", encoding="utf-8")
    with pytest.raises(lts.StateInputError) as e:
        _load(p, lang="en")
    assert lts._say("en", "too_deep") in str(e.value)


def test_offboard_execute_refused_on_a_name_given_twice(tmp_path, state_show):
    """#4693, end to end: db-a is a member of g-fin, and the document gives
    g-fin again with no members. Kept last, the reference check found nothing
    and --execute deleted db-a's file; now the state is refused, rc 2, and
    nothing is deleted."""
    conf = _confd(tmp_path)
    state = _with_a_name_twice(state_show(RECORDS), "nested")
    r = _run_offboard(conf, "--state", state, "--execute")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "'g-fin'" in r.stderr
    assert (conf / "db-a.yaml").exists()


@pytest.mark.parametrize("make", ["not-json", "missing", "empty", "dup-name"])
def test_offboard_says_its_state_refusal_in_chinese(tmp_path, make):
    """offboard-tenant is a Chinese tool: its --state refusal is one Chinese
    line (it used to be the module's English, with a Chinese hint after it)."""
    p = tmp_path / "s.json"
    if make == "not-json":
        p.write_text("{", encoding="utf-8")
    elif make == "empty":
        p.write_text(json.dumps({"schema": lts.STATE_SHOW_SCHEMA, "records": []}),
                     encoding="utf-8")
    elif make == "dup-name":
        p.write_text('{"schema": "x", "schema": "y"}', encoding="utf-8")
    proc = subprocess.run([sys.executable, str(OFFBOARD), "db-x", "--state", str(p)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 2, proc.stderr
    line = [ln for ln in proc.stderr.splitlines() if ln.startswith("ERROR:")][-1]
    ascii_words = [w for w in line.replace("`", " ").split()
                   if w.isascii() and w.isalpha() and w.lower() not in {
                       "error", "state", "show", "json", "records", "schema", "kubectl", "exec",
                       "deploy", "tenant", "api", "docker", "run", "rm", "from", "c", "i"}]
    assert not any(w in {"not", "no", "such", "file", "directory", "holds", "takes",
                         "the", "is", "nothing"} for w in ascii_words), line
    if make == "dup-name":   # #4693: the refusal is the repeated name's, not not_json's
        assert lts._say("zh", "dup_name", name="schema") in line, line


# ── offboard_tenant ─────────────────────────────────────────────────────

def test_offboard_lists_every_state_reference(tmp_path, state_show):
    conf = _confd(tmp_path)
    can_proceed, report = ot.run_precheck("db-a", str(conf), _load(state_show(RECORDS), lang="en"))
    text = "\n".join(report)
    # #4839: the member is removed through its own route, not a whole-group PUT.
    assert "群組 g-fin 的成員" in text and "DELETE /api/v1/groups/g-fin/members/db-a" in text
    assert "PUT /api/v1/groups" not in text
    assert "g-other" not in text
    assert "view v-a 的 filters（tenant）" in text and "v-prod" not in text
    assert "federation 子集紀錄 _federation.db-a.yaml" in text
    assert "AccountID 配發 1000" in text
    assert "未判定" not in text
    assert can_proceed  # references are warnings: cleaned through the API after the file goes


def test_offboard_points_a_sole_member_to_deleting_the_group(tmp_path, state_show):
    """#4839: a group's only member cannot be removed (409 GROUP_LAST_MEMBER),
    so for it the call named is the group's own DELETE."""
    conf = _confd(tmp_path)
    records = {**RECORDS, "_groups.yaml": "groups:\n  g-solo:\n    label: Solo\n    members: [db-a]\n"}
    _, report = ot.run_precheck("db-a", str(conf), _load(state_show(records), lang="en"))
    line = next(ln for ln in report if "群組 g-solo 的成員" in ln)
    assert "DELETE /api/v1/groups/g-solo" in line and "/members/" not in line, line
    assert "唯一成員" in line, line


def test_offboard_without_state_is_undetermined(tmp_path):
    conf = _confd(tmp_path)
    _, report = ot.run_precheck("db-a", str(conf), None)
    assert any("state store 引用：未判定" in ln for ln in report)


@pytest.mark.parametrize("key", ["_groups.yaml", "_views.yaml", "_federation.db-a.yaml"])
def test_offboard_names_a_used_record_with_a_problem(tmp_path, state_show, key):
    conf = _confd(tmp_path)
    st = _load(state_show({**RECORDS, key: BAD[key]}), lang="en")
    assert [k for k, _ in ot.undetermined_state_records("db-a", st)] == [key]
    _, report = ot.run_precheck("db-a", str(conf), st)
    lines = [ln for ln in report if "未判定" in ln]
    assert len(lines) == 1 and key in lines[0] and st.problem(key).kind in lines[0], report


@pytest.mark.parametrize("key", ["_federation_policy.yaml", "_account_registry.yaml"])
def test_offboard_does_not_block_on_records_it_does_not_use(tmp_path, state_show, key):
    st = _load(state_show({**RECORDS, key: BAD[key]}), lang="en")
    assert ot.undetermined_state_records("db-a", st) == []
    if key == "_account_registry.yaml":
        _, info = ot.check_state_references("db-a", st)
        assert any("AccountID 帳本 tenant-api 無法使用" in ln for ln in info), info


def _run_offboard(conf: Path, *a: str):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, str(OFFBOARD), "db-a", "--config-dir", str(conf), *a],
        capture_output=True, encoding="utf-8", timeout=120, env=env)


def test_offboard_execute_needs_state_or_explicit_skip(tmp_path):
    conf = _confd(tmp_path)
    r = _run_offboard(conf, "--execute")
    assert r.returncode == 2, r.stdout + r.stderr
    assert (conf / "db-a.yaml").exists()
    r = _run_offboard(conf, "--execute", "--skip-state-check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (conf / "db-a.yaml").exists()


def test_offboard_execute_refused_on_an_undetermined_record(tmp_path, state_show):
    conf = _confd(tmp_path)
    state = state_show({**RECORDS, "_groups.yaml": BAD["_groups.yaml"]})
    r = _run_offboard(conf, "--state", state, "--execute")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "_groups.yaml" in r.stdout and "--skip-state-check" in r.stdout
    assert (conf / "db-a.yaml").exists()
    r = _run_offboard(conf, "--state", state, "--execute", "--skip-state-check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (conf / "db-a.yaml").exists()


def test_offboard_execute_not_blocked_by_an_unused_record(tmp_path, state_show):
    conf = _confd(tmp_path)
    state = state_show({**RECORDS, "_federation_policy.yaml": BAD["_federation_policy.yaml"]})
    r = _run_offboard(conf, "--state", state, "--execute")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (conf / "db-a.yaml").exists()


def test_offboard_does_not_answer_from_legacy_confd_groups(tmp_path):
    conf = _confd(tmp_path, {"_groups.yaml": "groups:\n  g: {members: [db-a]}\n"})
    configs = ot.load_all_configs(str(conf))
    assert "_groups.yaml" not in configs
    assert ot.check_cross_references("db-a", configs) == []


def _main(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["offboard_tenant.py", *argv])
    ot.main()


def test_offboard_main_with_state_executes(tmp_path, monkeypatch, capsys, state_show):
    conf = _confd(tmp_path)
    _main(monkeypatch, ["db-a", "--config-dir", str(conf), "--state", state_show(RECORDS), "--execute"])
    out = capsys.readouterr().out
    assert "群組 g-fin 的成員" in out and "已刪除" in out
    assert not (conf / "db-a.yaml").exists()


def test_offboard_main_refuses_execute_without_state(tmp_path, monkeypatch):
    conf = _confd(tmp_path)
    with pytest.raises(SystemExit) as e:
        _main(monkeypatch, ["db-a", "--config-dir", str(conf), "--execute"])
    assert e.value.code == 2
    assert (conf / "db-a.yaml").exists()


def test_offboard_main_old_input_is_a_caller_error(tmp_path, monkeypatch, capsys):
    conf = _confd(tmp_path)
    with pytest.raises(SystemExit) as e:
        _main(monkeypatch, ["db-a", "--config-dir", str(conf), "--state", str(_cm_yaml(tmp_path)),
                            "--execute"])
    assert e.value.code == 2
    _assert_names_the_commands(capsys.readouterr().err, "zh")  # #3512: offboard is a Chinese tool
    assert (conf / "db-a.yaml").exists()


# F2: tenant-api imports conf.d's legacy files at startup while the store has
# no such record, so a reference there comes back after the next restart.
def test_offboard_reports_legacy_files_the_store_lacks(tmp_path, state_show):
    conf = _confd(tmp_path, {"_groups.yaml": "groups:\n  old: {members: [db-a]}\n"})
    (conf / "_federation").mkdir()
    (conf / "_federation" / "db-a.yaml").write_text("metrics: [up]\n", encoding="utf-8")
    st = _load(state_show({"_views.yaml": "views: {}\n"}), lang="en")
    refs, _ = ot.check_state_references("db-a", st, str(conf))
    whats = [w for w, _ in refs]
    assert any("_groups.yaml" in w and "下次開機會匯入" in w for w in whats), whats
    assert any("_federation/db-a.yaml" in w for w in whats), whats


def test_offboard_legacy_files_match_the_id_as_a_token_not_a_substring(tmp_path, state_show):
    """重構 W2：以前子字串比對，`t-1` 會把只列 `t-10` 的 _groups.yaml 報成引用。"""
    conf = _confd(tmp_path, {"_groups.yaml": "groups:\n  old: {members: [t-10]}\n"})
    st = _load(state_show({"_views.yaml": "views: {}\n"}), lang="en")
    refs, _ = ot.check_state_references("t-1", st, str(conf))
    assert not any("_groups.yaml" in w for w, _ in refs), refs


def test_offboard_ignores_legacy_files_the_store_already_holds(tmp_path, state_show):
    conf = _confd(tmp_path, {"_groups.yaml": "groups:\n  old: {members: [db-a]}\n"})
    st = _load(state_show({"_groups.yaml": "groups: {}\n"}), lang="en")
    refs, _ = ot.check_state_references("db-a", st, str(conf))
    assert refs == []


# ── generate_tenant_metadata ────────────────────────────────────────────

def test_metadata_custom_groups_from_state(tmp_path, capsys, state_show):
    conf = _confd(tmp_path, {"_groups.yaml": "groups:\n  stale: {members: [db-a]}\n"})
    groups = gtm._load_custom_groups(_load(state_show(RECORDS), lang="en"), conf)
    assert sorted(groups) == ["g-fin", "g-other"]
    assert groups["g-fin"]["members"] == ["db-a", "db-b"]
    assert "is not read here" in capsys.readouterr().err
    assert gtm._load_custom_groups(None, conf) == {}


def _metadata_main(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["generate_tenant_metadata.py", *argv])
    gtm.main()


def test_metadata_groups_problem_exits_nonzero(tmp_path, monkeypatch, capsys, state_show):
    conf = _confd(tmp_path)
    state = state_show({**RECORDS, "_groups.yaml": BAD["_groups.yaml"]})
    with pytest.raises(SystemExit) as e:
        _metadata_main(monkeypatch, ["--config-dir", str(conf), "--state", state, "--dry-run"])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "_groups.yaml" in err and "rejected" in err


def test_metadata_old_input_exits_nonzero(tmp_path, monkeypatch, capsys):
    conf = _confd(tmp_path)
    with pytest.raises(SystemExit) as e:
        _metadata_main(monkeypatch, ["--config-dir", str(conf), "--state", str(_cm_yaml(tmp_path))])
    assert e.value.code == 2
    _assert_names_the_commands(capsys.readouterr().err)


def _empty_state_json(tmp_path, tenant_api_binary) -> Path:
    store = tmp_path / "empty-store"
    store.mkdir()
    proc = subprocess.run([tenant_api_binary, "state", "show", "--state-store", "dir",
                           "--state-dir", str(store), "--config-dir", str(tmp_path / "nowhere")],
                          capture_output=True, check=False, timeout=60)
    assert proc.returncode == 0, proc.stderr
    p = tmp_path / "empty.json"
    p.write_bytes(proc.stdout)
    return p


def test_empty_state_hint_is_each_tools_own(tmp_path, monkeypatch, capsys, tenant_api_binary):
    # Only offboard_tenant has --skip-state-check; generate_tenant_metadata must
    # not suggest a flag it does not have.
    state = str(_empty_state_json(tmp_path, tenant_api_binary))
    conf = _confd(tmp_path)
    with pytest.raises(SystemExit) as e:
        _metadata_main(monkeypatch, ["--config-dir", str(conf), "--state", state, "--dry-run"])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "no records" in err and "--skip-state-check" not in err, err
    with pytest.raises(SystemExit) as e:
        _main(monkeypatch, ["db-a", "--config-dir", str(conf), "--state", state])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "沒有任何紀錄" in err and "--skip-state-check" in err, err  # #3512: in offboard's language


def test_offboard_reads_state_from_stdin_once(tmp_path, state_show):
    """#3797: `--state -` is the declaration's standard input (read once,
    as a file is); two flags cannot share it."""
    conf = _confd(tmp_path)
    raw = Path(state_show(RECORDS)).read_bytes()
    proc = subprocess.run([sys.executable, str(OFFBOARD), "db-a", "--config-dir", str(conf),
                           "--state", "-"], input=raw, capture_output=True, timeout=120)
    out = proc.stdout.decode("utf-8") + proc.stderr.decode("utf-8")
    assert proc.returncode in (0, 1), out
    assert "g-fin" in out, out
