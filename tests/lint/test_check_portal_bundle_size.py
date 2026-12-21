"""`check_portal_bundle_size.py` 的上限比對守衛 (#1884)。

⛔ **這支閘門正在服役，但「它到底有沒有在比對上限」一直沒有測試。** 呼叫點是
`ci.yml` 的「Enforce portal bundle size budget (TRK-232a)」與 `make
portal-bundle-budget`，兩者都帶 `--ci`。#1884 量到的核心事實是：

    同一個超標狀態，帶 `--ci` 是 rc 1，不帶是 rc 0。

⇒ 任何只看 rc 又不帶 `--ci` 的測試，**結構上打不到違規分支**。一支照樣走
`DIST_DIR.glob("*.js")` 算出正確檔數與位元組數、卻完全不比對三條上限的實作，
會通過本檔以外的全部既有測試。

⚠️ **每一格都先斷言 fixture 真的造出它宣稱的狀態**（位元組數 vs 上限），再問結論。
少了這半，斷言會平凡為真——例如「未超標 ⇒ 無 violation」在一支永遠回空的實作上
也是綠的，所以它的孿生格「超標 ⇒ 有 violation」才是那一格的意義所在。

⚠️ 注入方式是 monkeypatch 模組層的 `DIST_DIR`：它是由 `__file__` 推出來的常數，
但 `run_check()` 在**呼叫時**才讀它，所以不需要改生產碼加 `--dist-dir`。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

import check_portal_bundle_size as cpbs  # noqa: E402  (path via conftest)
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

EXIT_OK = 0
EXIT_VIOLATION = 1


@pytest.fixture
def argv(monkeypatch):
    """設定 `sys.argv`——`main()` 不收 argv 參數。"""
    def _set(*args: str) -> None:
        monkeypatch.setattr(sys, "argv", ["check_portal_bundle_size", *args])
    return _set


@pytest.fixture
def pages(tmp_path, monkeypatch):
    """合成的頁面樹（`PAGES_ROOT`）：一個不載入任何樣式表的 portal 頁。

    ⚠️ 不能讓它沿用真 repo：真的 jsx-loader 載入 `/assets/dist/tailwind.css`，
    而合成 dist 裡沒有它，每一格都會多出一條 `stylesheet-missing`。
    """
    root = tmp_path / "pages"
    (root / "docs" / "assets").mkdir(parents=True)
    (root / "docs" / "assets" / "shell.html").write_text("<html></html>\n")
    monkeypatch.setattr(cpbs, "PAGES_ROOT", root)
    return root


@pytest.fixture
def dist(tmp_path, monkeypatch, pages):
    """把模組層的 `DIST_DIR` 指向一個空的合成 dist 目錄，並回傳它。"""
    d = tmp_path / "dist"
    d.mkdir()
    monkeypatch.setattr(cpbs, "DIST_DIR", d)
    return d


def _write(dist_dir: Path, name: str, size: int) -> Path:
    p = dist_dir / name
    p.write_bytes(b"x" * size)
    assert p.stat().st_size == size, "fixture 沒有寫出宣稱的位元組數"
    return p


def _kinds(violations) -> list[str]:
    return sorted({v["kind"] for v in violations})


# ---------------------------------------------------------------------------
# #1884 的頭條：rc 通道只有在 --ci 下才承載「有沒有違規」
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flags, expected_rc", [
    ((), EXIT_OK),                      # 不帶 --ci：超標照樣 rc 0
    (("--ci",), EXIT_VIOLATION),        # 帶 --ci：同一個狀態才變 rc 1
])
def test_only_ci_turns_a_violation_into_a_nonzero_rc(dist, argv, capsys, flags, expected_rc):
    """⛔ 同一個超標狀態，兩種 argv 下 rc 不同——這就是 #1884 說的「通道不承載資訊」。

    ⇒ 這一格同時是本檔其餘各格的前提：它們都必須帶 `--ci` 才問得到 rc。
    """
    _write(dist, "tool.js", cpbs.PER_TOOL_LIMIT + 1)
    violations, _ = cpbs.run_check()
    assert _kinds(violations) == ["per-tool-exceeded"], (
        f"前置條件：fixture 必須真的違規，實得 {_kinds(violations)}"
    )

    argv(*flags)
    rc = cpbs.main()
    capsys.readouterr()
    assert rc == expected_rc, f"argv={flags} 期待 rc={expected_rc}，實得 {rc}"


# ---------------------------------------------------------------------------
# 三條上限各自要有一格，而且都要雙向
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("delta, expected", [
    (0, []),                        # 剛好在上限：判定是 `>`，不違規
    (1, ["per-tool-exceeded"]),     # 多一個 byte 就違規
])
def test_per_tool_limit_is_actually_compared(dist, delta, expected):
    """`PER_TOOL_LIMIT` 有沒有真的被比對。邊界取在上限本身，因為判定是嚴格大於。"""
    size = cpbs.PER_TOOL_LIMIT + delta
    _write(dist, "tool.js", size)
    assert (size > cpbs.PER_TOOL_LIMIT) is bool(expected), (
        f"前置條件不成立：{size} vs 上限 {cpbs.PER_TOOL_LIMIT}"
    )
    violations, stats = cpbs.run_check()
    assert _kinds(violations) == expected
    assert stats["file_count"] == 1, "反空轉：它必須真的掃到那個檔"


@pytest.mark.parametrize("delta, expected", [
    (0, []),
    (1, ["shared-chunk-exceeded"]),
])
def test_shared_chunk_limit_is_actually_compared(dist, delta, expected):
    """`SHARED_CHUNK_LIMIT` 有沒有真的被比對（`chunk-` 前綴的檔走這條）。"""
    size = cpbs.SHARED_CHUNK_LIMIT + delta
    _write(dist, "chunk-vendor.js", size)
    assert (size > cpbs.SHARED_CHUNK_LIMIT) is bool(expected)
    violations, stats = cpbs.run_check()
    assert _kinds(violations) == expected
    assert stats["largest_chunk"]["name"] == "chunk-vendor.js", (
        "反空轉：它必須把這個檔認成 chunk 而不是 tool"
    )


@pytest.mark.parametrize("n_files, expected", [
    (cpbs.TOTAL_LIMIT // cpbs.PER_TOOL_LIMIT, []),          # 40 檔：總和未超
    (cpbs.TOTAL_LIMIT // cpbs.PER_TOOL_LIMIT + 1, ["total-exceeded"]),
])
def test_total_limit_is_actually_compared(dist, n_files, expected):
    """`TOTAL_LIMIT` 有沒有真的被比對。

    ⚠️ 每個檔都寫成**剛好等於** `PER_TOOL_LIMIT`，所以沒有任何一個單檔違規——
    這樣 `total-exceeded` 才是被隔離出來的那一條，不會被 per-tool 的噪音蓋住。
    """
    for i in range(n_files):
        _write(dist, f"tool{i}.js", cpbs.PER_TOOL_LIMIT)
    violations, stats = cpbs.run_check()
    assert stats["total_bytes"] == n_files * cpbs.PER_TOOL_LIMIT
    assert (stats["total_bytes"] > cpbs.TOTAL_LIMIT) is bool(expected), (
        f"前置條件不成立：{stats['total_bytes']} vs 上限 {cpbs.TOTAL_LIMIT}"
    )
    assert _kinds(violations) == expected


# ---------------------------------------------------------------------------
# classify() 的 `chunk-` 前綴——用行為驗，不是直接呼叫它
# ---------------------------------------------------------------------------


def test_the_chunk_prefix_routes_a_file_to_the_other_limit(dist):
    """⛔ **同樣的位元組數、只差檔名前綴，結論必須相反。**

    `PER_TOOL_LIMIT + 1` 對 tool 是違規，對 chunk 遠在 `SHARED_CHUNK_LIMIT` 之下。
    ⇒ 這一格直接驗行為而不是單獨呼叫 `classify()`：一支 `classify()` 正確、但
    上限套錯邊的實作，單元測 `classify()` 照樣全綠。
    """
    size = cpbs.PER_TOOL_LIMIT + 1
    assert size > cpbs.PER_TOOL_LIMIT and size < cpbs.SHARED_CHUNK_LIMIT, (
        "前置條件：這個尺寸必須只越過 tool 上限，不越過 chunk 上限"
    )

    _write(dist, "tool.js", size)
    assert _kinds(cpbs.run_check()[0]) == ["per-tool-exceeded"]

    (dist / "tool.js").unlink()
    _write(dist, "chunk-tool.js", size)
    assert _kinds(cpbs.run_check()[0]) == [], (
        "`chunk-` 前綴的檔套的應是 SHARED_CHUNK_LIMIT，不該報 per-tool 違規"
    )


# ---------------------------------------------------------------------------
# dist 不存在：回 violation 而不是丟例外
# ---------------------------------------------------------------------------


def test_a_missing_dist_dir_is_a_violation_not_a_crash(tmp_path, monkeypatch, argv, capsys):
    """`DIST_DIR` 不存在時回 `dist-missing` violation。

    ⚠️ 容易被漏掉，因為它不走 glob 那條路。而且它**必須**是 violation 而非例外：
    CI 要的是「沒 build 就擋下來並說人話」，不是 traceback。
    """
    missing = tmp_path / "never-built"
    assert not missing.exists(), "前置條件：這個目錄必須真的不存在"
    monkeypatch.setattr(cpbs, "DIST_DIR", missing)

    violations, stats = cpbs.run_check()
    assert _kinds(violations) == ["dist-missing"]
    assert stats["file_count"] == 0

    argv("--ci")
    assert cpbs.main() == EXIT_VIOLATION, "沒 build 也要擋下 CI"
    out = capsys.readouterr().out
    assert "dist-missing" in out, "訊息要指名是哪一類問題，否則 CI log 讀不出所以然"


# ---------------------------------------------------------------------------
# #4530：出貨的 CSS 也有預算，清單由產物與頁面推出
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("delta, expected", [
    (0, []),
    (1, ["stylesheet-exceeded"]),
])
def test_a_built_stylesheet_is_held_to_the_css_limit(dist, delta, expected):
    """dist 裡建置寫出的 `*.css`（tailwind.css）有沒有真的被比對 `CSS_LIMIT`。"""
    size = cpbs.CSS_LIMIT + delta
    _write(dist, "tailwind.css", size)
    assert (size > cpbs.CSS_LIMIT) is bool(expected)
    violations, stats = cpbs.run_check()
    assert _kinds(violations) == expected
    assert stats["largest_css"]["name"] == "/assets/dist/tailwind.css", "反空轉：它必須真的量到這個檔"
    assert stats["total_bytes"] == size, "CSS 要計入總量"


def test_a_stylesheet_a_page_loads_outside_dist_is_budgeted_too(dist, pages):
    """頁面 `<link>` 的 CSS 不在 dist 裡（design-tokens.css 那一型），一樣要量。

    ⇒ 清單來自頁面的讀取，不是 dist 的 glob；只 glob dist 的實作這格紅。
    """
    assets = pages / "docs" / "assets"
    (assets / "shell.html").write_text('<link rel="stylesheet" href="tokens.css">\n')
    _write(assets, "tokens.css", cpbs.CSS_LIMIT + 1)
    violations, stats = cpbs.run_check()
    assert _kinds(violations) == ["stylesheet-exceeded"]
    assert stats["css_count"] == 1


def test_a_stylesheet_a_page_loads_but_the_build_did_not_write_is_a_violation(dist, pages):
    """頁面載入 `../assets/dist/tailwind.css` 而 dist 裡沒有它：不能因為沒東西可量就綠。"""
    assets = pages / "docs" / "assets"
    (assets / "shell.html").write_text(
        "<link rel='stylesheet' href='../assets/dist/tailwind.css'>\n")
    _write(dist, "tool.js", 10)
    violations, _ = cpbs.run_check()
    assert _kinds(violations) == ["stylesheet-missing"]
    assert violations[0]["file"] == "/assets/dist/tailwind.css"
    _write(dist, "tailwind.css", 10)
    assert cpbs.run_check()[0] == []


def test_a_stylesheet_both_globbed_and_linked_is_counted_once(dist, pages):
    """dist 的 glob 與頁面的 `<link>` 指到同一個檔時只算一次（否則總量灌水）。"""
    (pages / "docs" / "assets" / "shell.html").write_text(
        '<link rel="stylesheet" href="dist/tailwind.css">\n')
    _write(dist, "tailwind.css", 100)
    _, stats = cpbs.run_check()
    assert stats["css_count"] == 1
    assert stats["total_bytes"] == 100


def test_an_empty_pages_tree_fails_closed(dist, pages, argv, capsys):
    """讀不到任何頁面時不是「沒有 CSS 要量」，是版面搬家了：rc 2，不是放行。"""
    (pages / "docs" / "assets" / "shell.html").unlink()
    with pytest.raises(cpbs.NoPortalPages, match="no portal pages"):
        cpbs.run_check()
    argv("--ci")
    assert cpbs.main() == 2
    assert "no portal pages" in capsys.readouterr().err


def test_the_real_portal_shells_stylesheets_are_found():
    """真 repo 上：兩個 portal 外殼載入的樣式表都進了清單。

    錨點只取兩個：建置產物 `tailwind.css` 與手寫的 `design-tokens.css`——
    兩種來源各一個，任一種讀不到這格就紅。
    """
    urls = cpbs.loaded_stylesheet_urls(cpbs.REPO_ROOT)
    assert "/assets/dist/tailwind.css" in urls
    assert "/assets/design-tokens.css" in urls


@pytest.mark.parametrize("href", ["tokens.css?v=2", "tokens.css#x", "TOKENS.CSS"])
def test_a_query_fragment_or_case_does_not_hide_a_stylesheet(dist, pages, href):
    """`x.css?v=2` 這種 cache-busting 寫法、或大寫副檔名，不能讓樣式表悄悄出預算。"""
    assets = pages / "docs" / "assets"
    (assets / "shell.html").write_text(f'<link rel="stylesheet" href="{href}">\n')
    name = href.split("?")[0].split("#")[0]
    _write(assets, name, cpbs.CSS_LIMIT + 1)
    violations, _ = cpbs.run_check()
    assert _kinds(violations) == ["stylesheet-exceeded"]
    assert violations[0]["file"] == "/assets/" + name


def test_an_upper_case_css_suffix_in_dist_is_still_budgeted(dist):
    """建置寫出 `X.CSS`（大寫副檔名）時，dist 的掃描一樣要量到它。

    ⇒ 把 `p.suffix.lower() == ".css"` 改成大小寫敏感，這格紅。
    """
    _write(dist, "X.CSS", cpbs.CSS_LIMIT + 1)
    violations, stats = cpbs.run_check()
    assert _kinds(violations) == ["stylesheet-exceeded"]
    assert stats["css_count"] == 1


def test_a_missing_hand_written_stylesheet_is_not_blamed_on_the_build(dist, pages):
    """不是建置產物的樣式表不在磁碟上：訊息不能叫人跑 `make portal-build`。"""
    (pages / "docs" / "assets" / "shell.html").write_text('<link rel="stylesheet" href="gone.css">\n')
    violations, _ = cpbs.run_check()
    assert _kinds(violations) == ["stylesheet-missing"]
    assert "portal-build" not in violations[0]["message"]


def test_an_unfit_html_tokenizer_fails_closed(dist, pages, argv, capsys, monkeypatch):
    """頁面讀取器拒用這版 Python 的 html.parser 時（#4867），是 rc 2，不是放行。"""
    monkeypatch.setattr(cpbs._shipping, "_tokenizer_ok", False)
    argv("--ci")
    assert cpbs.main() == 2
    assert "html.parser" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 上限只寫在常數一處（#4868 P3）
# ---------------------------------------------------------------------------

_REPO = Path(cpbs.__file__).resolve().parents[3]
_LIMITS = {
    "PER_TOOL_LIMIT": cpbs.PER_TOOL_LIMIT,
    "SHARED_CHUNK_LIMIT": cpbs.SHARED_CHUNK_LIMIT,
    "CSS_LIMIT": cpbs.CSS_LIMIT,
    "TOTAL_LIMIT": cpbs.TOTAL_LIMIT,
}


def _limit_pattern(limit: int) -> re.Pattern[str]:
    """一個上限的常見寫法：`150 KB`、`150KiB`、`150 kB`、`4 MB`、`4MiB`（含 NBSP）。"""
    alts = [rf"{limit // 1024}\s*K(?:i?B)?"]
    if limit % (1024 * 1024) == 0:
        alts.append(rf"{limit // (1024 * 1024)}\s*M(?:i?B)?")
    return re.compile(rf"(?<![\d.])(?:{'|'.join(alts)})\b", re.I)


def _block(lines: list[str], start: str, stop: re.Pattern[str]) -> list[tuple[int, str]]:
    """從含 *start* 的那行起，到 *stop* 比中的下一行前為止（不含）。"""
    first = next((i for i, ln in enumerate(lines) if start in ln), None)
    if first is None:
        return []
    out = [(first + 1, lines[first])]
    for i in range(first + 1, len(lines)):
        if stop.match(lines[i]):
            break
        out.append((i + 1, lines[i]))
    return out


# 呼叫點：ci.yml 的那個 step（到下一個 step 為止）、Makefile 的那個 target
# （到空行為止）。整塊比對，不靠逐行關鍵字：註解換行拆開也抓得到，與預算無關
# 的行也不會誤報。
_CALLERS = {
    ".github/workflows/ci.yml": ("- name: Enforce portal bundle size budget", re.compile(r"\s*- (?:name|uses):")),
    "Makefile": (".PHONY: portal-bundle-budget", re.compile(r"\s*$")),
}


def _repeated_limits(rel: str, block: list[tuple[int, str]]) -> list[str]:
    text = "\n".join(ln for _, ln in block)
    return [f"{rel}: {name} ({m.group(0)!r})"
            for name, limit in _LIMITS.items()
            for m in _limit_pattern(limit).finditer(text)]


@pytest.mark.parametrize("rel", sorted(_CALLERS))
def test_callers_do_not_repeat_the_limits(rel: str) -> None:
    """呼叫點不抄上限：抄下來的那份改常數時不會跟著改（P3 之前 ci.yml 與
    Makefile 各抄一份）。"""
    start, stop = _CALLERS[rel]
    # the Makefile is every file make reads for it (#5021)
    text = _lib_makefile.text(_REPO) if rel == "Makefile" \
        else (_REPO / rel).read_text(encoding="utf-8")
    block = _block(text.splitlines(), start, stop)
    assert len(block) > 1, f"{rel}: the block starting at {start!r} is empty: has it moved?"
    hits = _repeated_limits(rel, block)
    assert not hits, "limits are written once, in check_portal_bundle_size.py:\n  " + "\n  ".join(hits)


@pytest.mark.parametrize("text", [
    "# stylesheet 150 KB", "# stylesheet 150 kB", "# stylesheet 150KiB", "# budget 150\u00a0KB",
    "# Each stylesheet is capped at\n# 150 KB; the total at 4 MB.", "# per tool 100 KB",
    "# the total at 4 MiB", "# chunk 200KB",
])
def test_repeated_limit_shapes_are_caught(text: str) -> None:
    lines = text.splitlines()
    assert _repeated_limits("x", list(enumerate(lines, 1)))


@pytest.mark.parametrize("text", ["# 1150 KB", "# 2.150 KB", "# 4 MBps", "# python 3.13", "# limit in the script"])
def test_other_numbers_are_not_limits(text: str) -> None:
    assert not _repeated_limits("x", [(1, text)])


_CURRENT_SIZE = re.compile(r"\d+(?:\.\d+)?\s*(?:[KM]i?B|bytes)\b", re.I)


def test_the_docstring_writes_no_current_size() -> None:
    """模組說明不寫「現值」：#4530 寫下的 94.7 KB／48 KB 早已不是現值。每次執行
    都會印出現值，寫死的那份只會過時。"""
    doc = cpbs.__doc__ or ""
    assert not _CURRENT_SIZE.search(doc), _CURRENT_SIZE.findall(doc)


@pytest.mark.parametrize("text", ["tailwind.css = 48 kB", "48KiB", "44265 bytes", "total 1.16 MB", "react chunk 142KB"])
def test_current_size_shapes_are_caught(text: str) -> None:
    assert _CURRENT_SIZE.search(text)


def test_text_output_names_every_limit(argv, capsys, dist) -> None:
    """文字輸出把四個上限都印出來：docstring 說每次執行都會印現值與上限。"""
    _write(dist, "tool.js", 10)
    _write(dist, "chunk-A.js", 10)
    _write(dist, "tailwind.css", 10)
    argv()
    cpbs.main()
    out = capsys.readouterr().out
    for limit in (cpbs.PER_TOOL_LIMIT, cpbs.SHARED_CHUNK_LIMIT, cpbs.CSS_LIMIT):
        assert f"limit {cpbs.fmt_kb(limit)}" in out, out
    assert f"limit {cpbs.fmt_mb(cpbs.TOTAL_LIMIT)}" in out, out
