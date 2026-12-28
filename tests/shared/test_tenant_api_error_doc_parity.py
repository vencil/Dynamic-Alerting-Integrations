"""docs/api/tenant-api-hardening 的錯誤碼表與 tenant-api 的錯誤契約一致。

那一頁依「收到之後該做什麼」把錯誤碼分組，每張表前面有一行
`<!-- remedy: <名稱> -->`。契約檔 tenant-api-errors.json 由 `make error-contract` 從
tenant-api 的原始碼產生；這裡比對每個碼都在頁上恰好一次、分在契約說的那一組、狀態碼相同。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CONTRACT = REPO / "tools/portal/src/interactive/tools/_common/data/tenant-api-errors.json"
DOCS = ("docs/api/tenant-api-hardening.md", "docs/api/tenant-api-hardening.en.md")
_MARK = re.compile(r"<!-- remedy: (\w+) -->\n")
_ROW = re.compile(r"^\| `([A-Z_]+)` \| ([\d、, ]+) \|", re.M)


def _rows(text: str) -> list[tuple[str, str, tuple[int, ...]]]:
    """(code, remedy, statuses) of every table under a remedy marker."""
    out = []
    parts = _MARK.split(text)
    for remedy, body in zip(parts[1::2], parts[2::2]):
        table = re.match(r"\s*((?:\|.*\n)+)", body)
        assert table, f"no table right after <!-- remedy: {remedy} -->"
        out += [(code, remedy, tuple(int(s) for s in re.findall(r"\d+", statuses)))
                for code, statuses in _ROW.findall(table.group(1))]
    return out


def _contract() -> list[tuple[str, str, tuple[int, ...]]]:
    codes = json.loads(CONTRACT.read_text(encoding="utf-8"))["codes"]
    return [(c["code"], c["remedy"], tuple(c["statuses"])) for c in codes]


@pytest.mark.parametrize("doc", DOCS)
def test_every_error_code_is_listed_under_its_remedy(doc):
    listed = _rows((REPO / doc).read_text(encoding="utf-8"))
    assert sorted(listed) == sorted(_contract()), (
        f"{doc} lists other error codes, statuses or groups than "
        f"{CONTRACT.relative_to(REPO)}: add, remove or move the rows. "
        f"Only in one of them: {sorted(set(listed) ^ set(_contract()))}")


def test_a_row_under_another_remedy_is_told_apart():
    text = "<!-- remedy: refresh -->\n\n| `code` | s | w |\n|---|---|---|\n| `X_Y` | 502、503 | z |\n"
    assert _rows(text) == [("X_Y", "refresh", (502, 503))]
