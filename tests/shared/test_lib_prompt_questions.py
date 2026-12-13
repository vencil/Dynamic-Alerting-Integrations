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


def test_prompt_choice_speaks_zh(capsys):
    """`lang="zh"`：預設標記與重問句都說中文（init 在 DA_LANG=zh 下曾印英文）。"""
    ask, _ = _asker("9", "")
    assert lp.prompt_choice(ask, "Q", ["a", "b"], "b", lang="zh") == "b"
    out = capsys.readouterr().out
    assert "  2. b (預設)" in out and "(default)" not in out
    assert "無效的選擇，請輸入 1-2 或清單中的值。" in out and "Invalid choice" not in out


@pytest.mark.parametrize("answers", [["", "a"], [",,", "a"], [" , ", "a"]])
def test_prompt_multi_min_picks_says_and_reasks(answers, capsys):
    """min_picks=1、沒有預設：空白或只有分隔符要說出來再問，不回傳空清單。"""
    ask, asked = _asker(*answers)
    assert lp.prompt_multi(ask, "> ", ["a", "b"], min_picks=1) == ["a"]
    assert len(asked) == 2
    assert capsys.readouterr().out == "  Pick at least 1; try again.\n"


def test_prompt_multi_min_picks_zh_names_all_word(capsys):
    ask, _ = _asker("", "b")
    assert lp.prompt_multi(ask, "> ", ["a", "b"], lang="zh", min_picks=1, all_word=True) == ["b"]
    assert capsys.readouterr().out == "  至少要選 1 項（或輸入 all 全選），請重新輸入。\n"


def test_prompt_multi_min_picks_defaults_still_count():
    """有預設值、數量夠：空白就是預設值（min_picks 不改這條）。"""
    ask, _ = _asker("")
    assert lp.prompt_multi(ask, "> ", ["a", "b"], ["b"], min_picks=1) == ["b"]


@pytest.mark.parametrize("word, all_word, want", [
    ("all", True, ["a", "b", "c"]),
    (" All ", True, ["a", "b", "c"]),
])
def test_prompt_multi_all_word(word, all_word, want):
    ask, _ = _asker(word)
    assert lp.prompt_multi(ask, "> ", ["a", "b", "c"], all_word=all_word) == want


def test_prompt_multi_all_is_not_taken_unless_offered(capsys):
    """沒開 all_word 的工具（init）：`all` 是認不得的項目，照舊點名重問。"""
    ask, _ = _asker("all", "a")
    assert lp.prompt_multi(ask, "> ", ["a", "b"]) == ["a"]
    assert "Not a choice: all" in capsys.readouterr().out


def test_prompt_text():
    ask, asked = _asker("  hi  ", "")
    assert lp.prompt_text(ask, "Name", "d") == "hi"
    assert lp.prompt_text(ask, "Name", "d") == "d"
    assert asked == ["\nName [d]\n> "] * 2
