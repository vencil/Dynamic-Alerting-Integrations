"""Contract tests for scripts/tools/dx/generate_alert_coverage.py (#5089).

The data file is checked against the shipped alerts before anything is
rendered; these tests pin each refusal, the score arithmetic, and that
--check goes red on a hand edit and green after --generate.
"""
import copy
import shutil
import sys

import pytest

import _lib_consumer_read
import generate_alert_coverage as gen

DATA = {
    "sources": [{"name": "S", "url": "https://example.com"}],
    "classes": {
        "up": {"weight": 3, "target": 95, "zh": "可用性", "en": "Availability",
               "desc_zh": "甲", "desc_en": "A"},
        "slow": {"weight": 1, "zh": "效能", "en": "Performance", "desc_zh": "乙", "desc_en": "B"},
    },
    "packs": {
        "db": {"modes": [
            {"id": "down", "class": "up", "zh": "斷線", "en": "Down", "alerts": ["DbDown"]},
            {"id": "lag", "class": "up", "zh": "落後", "en": "Lag", "planned": "db_lag"},
            {"id": "slow", "class": "slow", "zh": "慢", "en": "Slow",
             "deferred": {"zh": "理由", "en": "why"}},
        ], "extra": ["DbNoise"]},
        "later": {"label": {"zh": "之後", "en": "Later"}, "modes": [
            {"id": "x", "class": "slow", "zh": "某", "en": "X", "planned": "m"}]},
    },
}
ALERTS = {
    "db": {"DbDown": "warning", "DbDownCritical": "critical", "DbNoise": "warning",
           "DbInfo": "info", "DbThresholdNotConfigured": "warning"},
    "liveness": {"ExporterAbsent": "critical"},
}


def _mode(data, n):
    return data["packs"]["db"]["modes"][n]


def test_a_complete_table_has_no_problem():
    assert gen.problems(DATA, ALERTS) == []


def test_a_liveness_alert_may_cover_a_mode():
    data = copy.deepcopy(DATA)
    _mode(data, 0)["alerts"].append("ExporterAbsent")
    assert gen.problems(data, ALERTS) == []


@pytest.mark.parametrize("edit, says", [
    (lambda d: _mode(d, 0)["alerts"].append("Gone"), "沒有告警 Gone"),
    (lambda d: d["packs"]["db"].pop("extra"), "告警 DbNoise 沒有寫進"),
    (lambda d: _mode(d, 0).update(planned="m"), "其中之一"),
    (lambda d: d["packs"]["db"]["extra"].append("DbDown"), "同時寫在 alerts 與 extra：['DbDown']"),
    (lambda d: _mode(d, 1).pop("planned"), "其中之一"),
    (lambda d: _mode(d, 1).update(id="down"), "id 重複"),
    (lambda d: _mode(d, 1).update({"class": "nope"}), "沒有 class 'nope'"),
    (lambda d: _mode(d, 1).pop("en"), "缺 zh 或 en"),
    (lambda d: _mode(d, 2)["deferred"].pop("en"), "deferred 要寫 zh 與 en"),
    (lambda d: d["packs"].pop("db"), "沒有這些 pack 的失效模式：['db']"),
    (lambda d: d["packs"]["db"].update(label={"zh": "a", "en": "b"}), "db: label"),
    (lambda d: d["packs"]["later"].pop("label"), "later: label"),
])
def test_each_defect_is_named(edit, says):
    data = copy.deepcopy(DATA)
    edit(data)
    found = gen.problems(data, ALERTS)
    assert len(found) == 1 and says in found[0], found


def test_alerts_written_as_a_bare_name_is_told_as_such():
    data = copy.deepcopy(DATA)
    _mode(data, 0)["alerts"] = "DbDown"
    data["packs"]["db"]["extra"] = "DbNoise"
    found = gen.problems(data, ALERTS)
    assert [p for p in found if "要是清單" in p] == ["db/down: alerts 要是清單", "db: extra 要是清單"]
    assert not [p for p in found if "沒有告警" in p], found


def test_a_critical_alert_without_its_warning_twin_needs_its_own_place():
    found = gen.problems(DATA, {**ALERTS, "db": {**ALERTS["db"], "OtherCritical": "critical"}})
    assert len(found) == 1 and "OtherCritical" in found[0]


def test_the_score_counts_gaps_and_weighs_by_class():
    assert gen.score(DATA) == {"up": (1, 2), "slow": (0, 2)}
    assert gen.weighted(DATA) == pytest.approx(100 * 3 / 8)


def test_a_percentage_is_never_rounded_up_to_a_target():
    assert gen._percent(94.9) == "94%"


def test_the_scope_table_names_the_carved_out_prefix():
    for lang in ("zh", "en"):
        row = next(ln for ln in gen.render_scope(lang).splitlines() if "`kubelet_*`" in ln)
        assert "`kubelet_volume_stats_*`" in row


@pytest.mark.parametrize("text", ["", "{s}\n{s}\n{e}\n", "{s}\n"])
def test_inject_wants_exactly_one_pair_of_markers(text):
    text = text.format(s="<!-- ALERT_COVERAGE_X_START -->", e="<!-- ALERT_COVERAGE_X_END -->")
    with pytest.raises(ValueError, match="恰好一組"):
        gen.inject(text, {"X": "b\n"}, "d.md")


def test_inject_refuses_markers_in_the_wrong_order():
    with pytest.raises(ValueError, match="之前"):
        gen.inject("<!-- ALERT_COVERAGE_X_END -->\n<!-- ALERT_COVERAGE_X_START -->\n", {"X": "b\n"}, "d.md")


def test_check_and_generate_together_are_a_caller_error(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["generate_alert_coverage.py", "--check", "--generate"])
    with pytest.raises(SystemExit) as exit_:
        gen.main()
    assert exit_.value.code == 2


@pytest.fixture
def repo_copy(tmp_path, monkeypatch):
    """Both documents copied out, the module pointed at the copies; the packs
    and the data stay the committed ones."""
    docs = {}
    for lang, src in gen.DOCS.items():
        docs[lang] = tmp_path / src.name
        shutil.copy(src, docs[lang])
    data = tmp_path / gen.DATA.name
    shutil.copy(gen.DATA, data)
    alerts = gen.shipped_alerts()
    monkeypatch.setattr(gen, "shipped_alerts", lambda: alerts)
    monkeypatch.setattr(gen, "DOCS", docs)
    monkeypatch.setattr(gen, "DATA", data)
    monkeypatch.setattr(gen, "REPO_ROOT", tmp_path)
    return docs


def _main(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["generate_alert_coverage.py", *argv])
    return gen.main()


def test_committed_documents_are_current(repo_copy, monkeypatch, capsys):
    assert _main(monkeypatch, "--check") == 0


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_a_hand_edit_is_red_and_generate_makes_it_green(repo_copy, monkeypatch, capsys, lang):
    doc = repo_copy[lang]
    text = doc.read_text(encoding="utf-8")
    doc.write_text(text.replace("`MariaDBDown`", "`MariaDBGone`", 1), encoding="utf-8")
    assert _main(monkeypatch, "--check") == 1
    assert "make alert-coverage" in capsys.readouterr().out
    assert _main(monkeypatch, "--generate") == 0
    assert doc.read_text(encoding="utf-8") == text


def test_a_document_without_markers_is_a_caller_error_and_writes_nothing(repo_copy, monkeypatch, capsys):
    zh, en = repo_copy["zh"], repo_copy["en"]
    stale = zh.read_text(encoding="utf-8").replace("`MariaDBDown`", "`X`", 1)
    zh.write_text(stale, encoding="utf-8")
    en.write_text("no markers\n", encoding="utf-8")
    assert _main(monkeypatch, "--generate") == 2
    assert "恰好一組" in capsys.readouterr().err
    assert zh.read_text(encoding="utf-8") == stale


def test_bad_data_is_a_caller_error_naming_the_file(repo_copy, monkeypatch, capsys):
    gen.DATA.write_text(gen.DATA.read_text(encoding="utf-8").replace("MariaDBDown", "Gone", 1),
                        encoding="utf-8")
    assert _main(monkeypatch, "--check") == 2
    assert "alert-coverage.yaml: mariadb" in capsys.readouterr().err


def test_unreadable_rule_files_are_a_caller_error(repo_copy, monkeypatch, capsys):
    def fail():
        raise _lib_consumer_read.ConsumerReadError("boom")
    monkeypatch.setattr(gen, "shipped_alerts", fail)
    assert _main(monkeypatch, "--check") == 2
    assert "boom" in capsys.readouterr().err
