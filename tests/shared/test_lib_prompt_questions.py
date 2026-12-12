"""`_lib_prompt` 的 choice／multi／text 問題（init 經這裡問；端到端由
tests/ops/test_init_project.py 守）。這裡釘答案規則本身。"""
from __future__ import annotations

import pytest

import _lib_prompt as lp


def _asker(*answers):
    it = iter(answers)
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return next(it)
    return ask, asked


@pytest.mark.parametrize("answers, want", [
    (["", ], "b"),            # 空白 = 預設
    (["c"], "c"),             # 名稱
    (["1"], "a"),             # 編號
    (["9", "x", "2"], "b"),   # 超出範圍、認不得：重問
])
def test_prompt_choice(answers, want, capsys):
    ask, _ = _asker(*answers)
    assert lp.prompt_choice(ask, "Q", ["a", "b", "c"], "b") == want
    assert capsys.readouterr().out.count("Invalid choice") == len(answers) - 1


@pytest.mark.parametrize("answers, defaults, want", [
    ([""], ["b"], ["b"]),
    ([""], None, []),
    (["2, a ,2"], None, ["b", "a"]),      # 去重、保留首次出現的順序
    (["a,zz", "c"], None, ["c"]),          # 認不得：點名後重問，不丟掉
    (["٣", "+1", "1"], None, ["a"]),       # 只認 ASCII 數字
    ([",,", "b"], ["a"], ["b"]),           # 只有分隔符：重問
])
def test_prompt_multi(answers, defaults, want):
    ask, asked = _asker(*answers)
    assert lp.prompt_multi(ask, "> ", ["a", "b", "c"], defaults) == want
    assert len(asked) == len(answers)


def test_prompt_multi_names_the_unknown_in_its_language(capsys):
    ask, _ = _asker("zz", "a")
    lp.prompt_multi(ask, "> ", ["a"], lang="zh")
    assert capsys.readouterr().out == "  無法辨識: zz，請重新輸入。\n"


def test_prompt_text():
    ask, asked = _asker("  hi  ", "")
    assert lp.prompt_text(ask, "Name", "d") == "hi"
    assert lp.prompt_text(ask, "Name", "d") == "d"
    assert asked == ["\nName [d]\n> "] * 2
