"""test_portal_image_nginx_conf.py — da-portal image 的 nginx.conf

驗證 components/da-portal/nginx.conf 是純靜態設定（不轉送任何請求、不碰身分
header；ADR-027 §5、§9 第 3 項），以及安全標頭、健康檢查與 SPA fallback（快取見 test_portal_cache_policy.py）。
讀的是 nginx 實際讀到的內容：它 include 的檔案（安全標頭，#4984）已展開在原處，
且 Dockerfile 確實把那些檔案 COPY 到 include 的路徑。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import _nginx_conf as nc


# ── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Repository root directory."""
    return Path(__file__).parent.parent.parent


@pytest.fixture(scope="session")
def nginx_conf_path(repo_root: Path) -> Path:
    """Path to nginx.conf file."""
    return repo_root / "components" / "da-portal" / "nginx.conf"


@pytest.fixture(scope="session")
def nginx_conf_content(nginx_conf_path: Path) -> str:
    """nginx.conf as nginx reads it: the files it includes expanded in place."""
    assert nginx_conf_path.exists(), f"nginx.conf not found at {nginx_conf_path}"
    return nc.shipped_config(nc.SHIPPED_IDS[0])


# ──────────────────────────────────────────────────────────────────────────────
# include 的檔案確實在映像裡
# ──────────────────────────────────────────────────────────────────────────────

_COPY = re.compile(r"^COPY\s+(?:--\S+\s+)*(?P<src>\S+)\s+(?P<dest>\S+)\s*$", re.M)


def test_every_included_file_is_copied_to_the_path_included(repo_root: Path) -> None:
    """An include whose file the image lacks fails `nginx -t` at start (CI's
    portal_nginx_load_check.sh says so too, but only after a docker build)."""
    text = (repo_root / "components/da-portal/Dockerfile").read_text(encoding="utf-8")
    # Only the final stage is the image; a COPY in a build stage ships nothing.
    final = text[[m.start() for m in re.finditer(r"^FROM\b", text, re.M)][-1]:]
    copies = {m["dest"]: m["src"] for m in _COPY.finditer(final)}
    for path, rel in nc.IMAGE_INCLUDES.items():
        assert copies.get(path) == rel, f"Dockerfile does not COPY {rel} to {path} (it COPYs {copies.get(path)!r})"
        assert (repo_root / rel).is_file(), rel


def test_the_image_includes_only_what_is_modelled(nginx_conf_path: Path) -> None:
    raw = nginx_conf_path.read_text(encoding="utf-8")
    includes = re.findall(r"^\s*include\s+([^\s;]+)\s*;", raw, re.M)
    assert includes and set(includes) <= set(nc.IMAGE_INCLUDES), includes
    assert not re.search(r"^\s*include\b", nc.shipped_config(nc.SHIPPED_IDS[0]), re.M)


# ──────────────────────────────────────────────────────────────────────────────
# 檔案存在性驗證
# ──────────────────────────────────────────────────────────────────────────────

class TestNginxConfExists:
    """驗證 nginx.conf 檔案存在。"""

    def test_nginx_conf_file_exists(self, nginx_conf_path: Path) -> None:
        """驗證 nginx.conf 檔案存在於預期路徑。"""
        assert nginx_conf_path.exists(), (
            f"nginx.conf 應存在於 {nginx_conf_path}"
        )
        assert nginx_conf_path.is_file(), (
            f"{nginx_conf_path} 應為檔案"
        )

    def test_nginx_conf_not_empty(self, nginx_conf_content: str) -> None:
        """驗證 nginx.conf 不為空。"""
        assert len(nginx_conf_content) > 0, (
            "nginx.conf 應包含設定內容"
        )

    def test_nginx_conf_is_valid_format(self, nginx_conf_content: str) -> None:
        """驗證 nginx.conf 包含基本的 nginx 指令語法。"""
        # Check for server block
        assert "server {" in nginx_conf_content or "server{" in nginx_conf_content, (
            "nginx.conf 應包含 server 區塊"
        )


# ──────────────────────────────────────────────────────────────────────────────
# 不轉送任何東西（ADR-027 §5、§9 第 3 項）
# ──────────────────────────────────────────────────────────────────────────────

class TestNoForwarding:
    """image 的 nginx.conf 是純靜態設定：沒有 proxy_pass、不碰身分 header。

    登入後的 portal 在 tenant-api 的 pod 裡、用 chart 自帶的設定；da-portal
    chart 也掛自己的 conf.d 蓋過它。這份檔案是 `docker run` 用到的，它轉送
    任何請求都會讓「身分只經 oauth2-proxy → UDS 一跳」不成立。
    """

    def test_no_proxy_directive(self, nginx_conf_content: str) -> None:
        # 去掉註解再比，避免說明文字裡的字樣誤判。
        code = "\n".join(l.split("#", 1)[0] for l in nginx_conf_content.splitlines())
        assert "server {" in code  # 讀到的是設定本身
        for directive in ("proxy_pass", "fastcgi_pass", "uwsgi_pass", "grpc_pass",
                          "scgi_pass", "proxy_set_header", "js_import", "js_set"):
            assert directive not in code, directive

    def test_no_identity_header(self, nginx_conf_content: str) -> None:
        code = "\n".join(l.split("#", 1)[0] for l in nginx_conf_content.splitlines())
        assert "x_forwarded_" not in code.lower()
        assert "x-forwarded-" not in code.lower()


# ──────────────────────────────────────────────────────────────────────────────
# 安全標頭驗證
# ──────────────────────────────────────────────────────────────────────────────

class TestSecurityHeaders:
    """驗證安全相關的 HTTP 標頭。"""

    def test_x_frame_options_header(self, nginx_conf_content: str) -> None:
        """驗證 X-Frame-Options 標頭存在。"""
        assert re.search(
            r"add_header\s+X-Frame-Options",
            nginx_conf_content,
            re.IGNORECASE
        ), (
            "nginx.conf 應設定 X-Frame-Options 標頭"
        )

    def test_x_content_type_options_header(self, nginx_conf_content: str) -> None:
        """驗證 X-Content-Type-Options 標頭存在。"""
        assert re.search(
            r"add_header\s+X-Content-Type-Options",
            nginx_conf_content,
            re.IGNORECASE
        ), (
            "nginx.conf 應設定 X-Content-Type-Options 標頭"
        )

    def test_content_security_policy_header(self, nginx_conf_content: str) -> None:
        """驗證 Content-Security-Policy 標頭存在。"""
        assert re.search(
            r"add_header\s+(?:Content-Security-Policy|X-Content-Security-Policy)",
            nginx_conf_content,
            re.IGNORECASE
        ), (
            "nginx.conf 應設定 Content-Security-Policy 標頭"
        )

    def test_hsts_header(self, nginx_conf_content: str) -> None:
        """驗證 HSTS（Strict-Transport-Security）標頭存在。"""
        assert re.search(
            r"add_header\s+Strict-Transport-Security",
            nginx_conf_content,
            re.IGNORECASE
        ), (
            "nginx.conf 應設定 Strict-Transport-Security 標頭"
        )

    def test_referrer_policy_header(self, nginx_conf_content: str) -> None:
        """驗證 Referrer-Policy 標頭存在。"""
        assert re.search(
            r"add_header\s+Referrer-Policy",
            nginx_conf_content,
            re.IGNORECASE
        ), (
            "nginx.conf 應設定 Referrer-Policy 標頭"
        )


# ──────────────────────────────────────────────────────────────────────────────
# 健康檢查端點驗證
# ──────────────────────────────────────────────────────────────────────────────

class TestHealthzEndpoint:
    """驗證 /healthz 健康檢查端點。"""

    def test_healthz_location_block(self, nginx_conf_content: str) -> None:
        """驗證 /healthz location 區塊存在。"""
        assert re.search(
            r"location\s*(?:=\s*)?/healthz",
            nginx_conf_content,
            re.IGNORECASE
        ), (
            "nginx.conf 應定義 /healthz location 區塊"
        )

    def test_healthz_returns_200(self, nginx_conf_content: str) -> None:
        """驗證 /healthz 返回 HTTP 200。"""
        match = re.search(
            r"location\s*(?:=\s*)?/healthz\s*\{([^}]+)\}",
            nginx_conf_content,
            re.DOTALL
        )
        assert match is not None, (
            "無法解析 /healthz location 區塊"
        )

        healthz_block = match.group(1)
        assert re.search(r"return\s+200", healthz_block), (
            "/healthz 應返回 200 狀態碼"
        )

    def test_healthz_access_log_disabled(self, nginx_conf_content: str) -> None:
        """驗證 /healthz 禁用存取日誌。"""
        match = re.search(
            r"location\s*(?:=\s*)?/healthz\s*\{([^}]+)\}",
            nginx_conf_content,
            re.DOTALL
        )
        assert match is not None

        healthz_block = match.group(1)
        assert "access_log off" in healthz_block or "access_log /dev/null" in healthz_block, (
            "/healthz 應禁用 access_log"
        )


# ──────────────────────────────────────────────────────────────────────────────
# SPA 後備路由驗證
# ──────────────────────────────────────────────────────────────────────────────

class TestSpaFallback:
    """驗證單頁應用（SPA）後備路由。"""

    def test_try_files_fallback_exists(self, nginx_conf_content: str) -> None:
        """驗證 try_files 指令存在用於 SPA 路由。"""
        assert "try_files" in nginx_conf_content, (
            "nginx.conf 應包含 try_files 指令以支援 SPA 路由"
        )

    def test_try_files_fallback_to_index(self, nginx_conf_content: str) -> None:
        """驗證 try_files 後備至 index.html。"""
        assert re.search(
            r"try_files\s+[^;]*index\.html",
            nginx_conf_content
        ), (
            "try_files 應後備至 index.html 以支援 SPA 路由"
        )

    def test_root_directory_configured(self, nginx_conf_content: str) -> None:
        """驗證根目錄配置為靜態檔案位置。"""
        assert "root" in nginx_conf_content or "server_name" in nginx_conf_content, (
            "nginx.conf 應設定 root 目錄或 server_name"
        )


# 快取策略不在這裡以字串比對：tests/shared/test_portal_cache_policy.py 以 nginx
# 的 location 選擇與繼承規則逐 URL 讀出三份出貨設定實際生效的 expires／
# Cache-Control，並要求三份一致。
