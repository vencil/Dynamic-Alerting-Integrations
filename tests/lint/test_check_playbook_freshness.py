"""check_playbook_freshness.py: a playbook is stale by the age of its `verified-at` date."""
from __future__ import annotations

import datetime

import check_playbook_freshness as cpf
import pytest

TODAY = datetime.date(2027, 1, 1)


@pytest.fixture
def one(tmp_path, monkeypatch):
    monkeypatch.setattr(cpf, "PLAYBOOK_PATHS", ["p.md"])

    def run(front):
        (tmp_path / "p.md").write_text(f"---\ntitle: p\n{front}---\n", encoding="utf-8")
        return cpf.check_playbooks(tmp_path, TODAY)
    return run


@pytest.mark.parametrize("days,expected", [(0, (0, 0)), (cpf.MAX_AGE_DAYS, (0, 0)),
                                           (cpf.MAX_AGE_DAYS + 1, (1, 0))])
def test_age_decides(one, days, expected):
    assert one(f"verified-at: {TODAY - datetime.timedelta(days=days)}\n") == expected


@pytest.mark.parametrize("front", ["", "verified-at: v2.9.0\n", "verified-at:\n"])
def test_a_date_it_cannot_read_is_counted_not_passed(one, front):
    assert one(front) == (0, 1)


def test_a_missing_playbook_is_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(cpf, "PLAYBOOK_PATHS", ["gone.md"])
    assert cpf.check_playbooks(tmp_path, TODAY) == (0, 1)


def test_every_listed_playbook_carries_a_date():
    _stale, missing = cpf.check_playbooks(cpf.find_repo_root(), datetime.date.today())
    assert missing == 0
