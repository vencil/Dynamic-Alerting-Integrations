"""
tests/shared/test_lib_helpers.py — pytest style unit tests for Python snippets used in scripts/_lib.sh
Tests the pure-Python logic embedded in shell functions:
  - url_encode (urllib.parse.quote via stdin)
"""

import os
import subprocess
import sys
import urllib.parse

import pytest


# ---------------------------------------------------------------------------
# Helper: run an inline Python snippet the same way _lib.sh does
# ---------------------------------------------------------------------------
def run_python_snippet(code: str, stdin_data: str = "") -> str:
    """Execute a Python3 snippet and return stripped stdout."""
    result = subprocess.run(
        [sys.executable, "-c", code],
        input=stdin_data,
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        timeout=5,
    )
    return result.stdout.strip()


# ===================================================================
# 1. url_encode — urllib.parse.quote via stdin
# ===================================================================

_URL_ENCODE_SNIPPET = (
    "import sys, urllib.parse; "
    "print(urllib.parse.quote(sys.stdin.read().strip()))"
)

def _encode(text: str) -> str:
    """編碼文字使用 URL encode。"""
    return run_python_snippet(_URL_ENCODE_SNIPPET, text)

def test_simple_metric():
    """測試簡單的 metric 名稱。"""
    assert _encode("mysql_up") == "mysql_up"

def test_spaces():
    """測試空格編碼。"""
    assert _encode("a b") == "a%20b"

def test_curly_braces():
    """測試大括號編碼和往返。"""
    expr = 'mysql_up{job="foo"}'
    encoded = _encode(expr)
    assert "%7B" in encoded
    assert "%7D" in encoded
    # round-trip
    assert urllib.parse.unquote(encoded) == expr

def test_single_quote_safe():
    """確保單引號不會導致問題（A1 發現）。"""
    expr = "rate(m{l='v'}[5m])"
    encoded = _encode(expr)
    assert urllib.parse.unquote(encoded) == expr

def test_empty_string():
    """測試空字串。"""
    assert _encode("") == ""

def test_complex_promql():
    """測試複雜 PromQL 表達式。"""
    expr = 'sum(rate(http_requests_total{method="GET"}[5m])) by (status)'
    encoded = _encode(expr)
    assert urllib.parse.unquote(encoded) == expr


# ===================================================================
# 2. Structural checks
# ===================================================================

@pytest.fixture(scope="module")
def lib_sh_path():
    """提供 _lib.sh 檔案路徑。"""
    repo_root = os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)
    return os.path.join(repo_root, "scripts", "_lib.sh")

def test_lib_file_exists(lib_sh_path):
    """驗證 _lib.sh 檔案存在。"""
    assert os.path.isfile(lib_sh_path)

def test_lib_shebang(lib_sh_path):
    """驗證 shebang 行。"""
    with open(lib_sh_path, encoding="utf-8") as f:
        first_line = f.readline().strip()
    assert first_line == "#!/bin/bash"

def test_lib_exported_functions_present(lib_sh_path):
    """驗證所有文件化的函數存在於 _lib.sh 中。"""
    with open(lib_sh_path, encoding="utf-8") as f:
        content = f.read()
    expected_functions = [
        "log", "warn", "err", "info",
        "url_encode", "kill_port",
        "ensure_kubeconfig", "preflight_check",
    ]
    for fn in expected_functions:
        assert f"{fn}()" in content, f"Function {fn}() not found in _lib.sh"

def test_lib_url_encode_uses_stdin(lib_sh_path):
    """驗證 url_encode 通過 stdin 傳遞輸入（A1 修復）。"""
    with open(lib_sh_path, encoding="utf-8") as f:
        content = f.read()
    # Should use stdin pattern, not inline $1
    assert "sys.stdin.read()" in content
