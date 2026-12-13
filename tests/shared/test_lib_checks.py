"""`_lib_checks`：checklist 工具共用的結束碼規則與呈現。

五支工具（byo-check / federation-check / shadow-verify / grafana-import /
operator-check）的端到端行為由各自的測試守；這裡釘住規則本身。
"""
from __future__ import annotations

import pytest

import _lib_checks as lc


def _row(status, caller_error=None, name="x"):
    r = {"check": name, "status": status, "detail": "d"}
    if caller_error is not None:
        r["caller_error"] = caller_error
    return r


@pytest.mark.parametrize("rows, gate, want", [
    ([], True, 0),
    ([_row("pass"), _row("warn"), _row("skip")], True, 0),
    ([_row("pass"), _row("fail")], True, 1),
    ([_row("fail"), _row("fail", True)], True, 2),
    ([_row("fail", True)], False, 2),     # 沒讀到答案不受 gate 影響
    ([_row("fail")], False, 0),           # operator-check 無 --ci：發現不擋
    ([_row("warn", True)], True, 0),      # caller_error 只對 fail 有意義
])
def test_exit_code(rows, gate, want):
    assert lc.exit_code(rows, findings_gate=gate) == want


def test_overall_and_unanswered():
    rows = [_row("pass", name="a"), _row("fail", True, name="b"), _row("fail", name="c")]
    assert lc.overall(rows) == "fail"
    assert lc.overall(rows[:1]) == "pass"
    assert lc.unanswered(rows, lambda r: r["check"]) == ["b"]


def test_row_line_and_section(capsys):
    assert lc.row_line(_row("skip"), 5) == "  ⊘ x     d"
    assert lc.row_line({"action": "a", "status": "odd", "detail": "d"}, 2,
                       name_key="action", symbols={}) == "  ? a  d"
    lc.print_section("edge", [_row("pass"), _row("fail")], 3)
    lc.print_overall(True)
    rule = "=" * 60
    assert capsys.readouterr().out == (
        f"\n{rule}\n  EDGE (1/2 passed)\n{rule}\n  ✓ x   d\n  ✗ x   d\n"
        f"\n{rule}\n  Overall: FAIL\n{rule}\n\n")
