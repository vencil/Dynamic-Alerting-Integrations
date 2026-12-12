"""Tests for run_chaos_soak.py — v2.8.0 readiness chaos soak harness.

Audit flagged 0% coverage. The pure functions (parse_metrics,
reload_carriers, trigger_reload) are easy to test directly. fetch_metrics needs
urllib.request mocked. main() is the orchestrator (skipped here —
its loop is time-bound and best exercised end-to-end).
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_TOOLS_DIR = os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'tools', 'dx')
sys.path.insert(0, _TOOLS_DIR)

import run_chaos_soak as rcs  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR  # noqa: E402


def _reload(config_dir: Path) -> bool:
    """One soak pass on *config_dir*: its index (taken once per run), then
    the perturbation."""
    return rcs.trigger_reload(rcs.reload_carriers(config_dir))


# ---------------------------------------------------------------------------
# parse_metrics — pure helper
# ---------------------------------------------------------------------------
class TestParseMetrics:
    def test_empty_input_returns_empty_dict(self):
        assert rcs.parse_metrics("") == {}

    def test_extracts_tracked_metrics(self):
        text = (
            "# HELP go_goroutines Number of goroutines\n"
            "# TYPE go_goroutines gauge\n"
            "go_goroutines 42\n"
            "go_memstats_alloc_bytes 1234567\n"
        )
        out = rcs.parse_metrics(text)
        assert out["go_goroutines"] == 42.0
        assert out["go_memstats_alloc_bytes"] == 1234567.0

    def test_skips_comment_lines(self):
        text = "# go_goroutines is a comment line\ngo_goroutines 5\n"
        assert rcs.parse_metrics(text) == {"go_goroutines": 5.0}

    def test_skips_labeled_samples(self):
        # Labeled samples (with `{label=...}`) are skipped — we want
        # process-level singletons.
        text = (
            'go_goroutines 10\n'
            'go_goroutines{tenant="a"} 5\n'
            'go_goroutines{tenant="b"} 5\n'
        )
        out = rcs.parse_metrics(text)
        assert out["go_goroutines"] == 10.0  # only the unlabeled

    def test_ignores_unknown_metric_names(self):
        text = "irrelevant_metric 999\ngo_goroutines 5\n"
        out = rcs.parse_metrics(text)
        assert "irrelevant_metric" not in out
        assert out["go_goroutines"] == 5.0

    def test_skips_invalid_float_values(self):
        text = "go_goroutines NotANumber\ngo_memstats_sys_bytes 1024\n"
        out = rcs.parse_metrics(text)
        assert "go_goroutines" not in out
        assert out["go_memstats_sys_bytes"] == 1024.0

    def test_skips_short_lines(self):
        # Line with only metric name (no value) is skipped.
        text = "go_goroutines\ngo_memstats_sys_bytes 100\n"
        out = rcs.parse_metrics(text)
        assert "go_goroutines" not in out
        assert out["go_memstats_sys_bytes"] == 100.0

    def test_skips_blank_lines(self):
        text = "go_goroutines 5\n\n\ngo_memstats_sys_bytes 100\n"
        out = rcs.parse_metrics(text)
        assert len(out) == 2


# ---------------------------------------------------------------------------
# fetch_metrics — urllib wrapper
# ---------------------------------------------------------------------------
class TestFetchMetrics:
    def test_success_returns_parsed_dict(self, monkeypatch):
        body = b"go_goroutines 7\n"

        class FakeResp:
            def read(self):
                return body
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        monkeypatch.setattr(rcs.urllib.request, "urlopen",
                            lambda url, timeout: FakeResp())
        out = rcs.fetch_metrics("http://localhost:8080")
        assert out == {"go_goroutines": 7.0}

    def test_url_error_returns_none(self, monkeypatch, capsys):
        def boom(*args, **kwargs):
            raise urllib.error.URLError("connection refused")
        monkeypatch.setattr(rcs.urllib.request, "urlopen", boom)
        assert rcs.fetch_metrics("http://localhost:8080") is None
        # Warning should land on stderr.
        err = capsys.readouterr().err
        assert "warn" in err.lower()

    def test_a_failed_fetchs_text_is_cleaned_and_cut(self, monkeypatch, capsys):
        """#4626: the text of a failed fetch is the peer's: one line, cut."""
        from _lib_label import ERROR_TEXT_MAX

        def boom(*args, **kwargs):
            raise OSError("\x1b[2J\n" + "E" * 3000)
        monkeypatch.setattr(rcs.urllib.request, "urlopen", boom)
        assert rcs.fetch_metrics("http://localhost:8080") is None
        err = capsys.readouterr().err
        assert err.count("\n") == 1 and "\x1b" not in err, err
        assert "E" * (ERROR_TEXT_MAX - 10) in err and "E" * (ERROR_TEXT_MAX + 1) not in err

    def test_timeout_returns_none(self, monkeypatch):
        def boom(*args, **kwargs):
            raise TimeoutError("timed out")
        monkeypatch.setattr(rcs.urllib.request, "urlopen", boom)
        assert rcs.fetch_metrics("http://localhost:8080", timeout_sec=1.0) is None

    def test_oserror_returns_none(self, monkeypatch):
        def boom(*args, **kwargs):
            raise OSError("network down")
        monkeypatch.setattr(rcs.urllib.request, "urlopen", boom)
        assert rcs.fetch_metrics("http://localhost:8080") is None

    def test_non_http_scheme_rejected(self, monkeypatch, capsys):
        # SSRF guard (#455): scheme allowlist short-circuits before urlopen.
        # Fail loud if any test calls urlopen — the guard must prevent that.
        monkeypatch.setattr(rcs.urllib.request, "urlopen",
                            lambda *a, **kw: pytest.fail("urlopen called for non-http(s) URL"))
        assert rcs.fetch_metrics("file:///etc/passwd") is None
        err = capsys.readouterr().err
        assert "non-http(s) scheme" in err

    def test_strips_trailing_slash_from_url(self, monkeypatch):
        captured = {}

        class FakeResp:
            def read(self):
                return b""
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(url, timeout):
            captured["url"] = url
            return FakeResp()

        monkeypatch.setattr(rcs.urllib.request, "urlopen", fake_urlopen)
        rcs.fetch_metrics("http://localhost:8080/")
        assert captured["url"] == "http://localhost:8080/metrics"


# ---------------------------------------------------------------------------
# trigger_reload — filesystem mtime/content toggle
# ---------------------------------------------------------------------------
class TestTriggerReload:
    def test_no_carriers_returns_false(self):
        assert rcs.trigger_reload([]) is False

    def test_no_yaml_files_returns_false(self, tmp_path):
        # Directory exists but contains no YAML carrier (`.yaml` / `.yml`,
        # any case — the exporter's rule via `_lib_confd`; #1603).
        (tmp_path / "readme.md").write_text("x", encoding="utf-8")
        assert _reload(tmp_path) is False

    @pytest.mark.parametrize("carrier", ["alpha.yml", "Alpha.YAML"])
    def test_perturbs_a_yml_or_upper_case_carrier_like_yaml(self, tmp_path, carrier):
        """#1603 — a `.yml` / `.YAML` carrier is a reload target like `.yaml`.

        WHY: the exporter hot-reloads both spellings; a soak against a
        `.yml` tree perturbed nothing and reported `reload count: 0` for
        the wrong reason. Measured before the fix: `alpha.yaml` → True,
        `alpha.yml` → False. `test_no_yaml_files_returns_false` above is
        the sensitivity control (a tree with no carrier → False).
        """
        f = tmp_path / carrier
        f.write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is True
        assert "soak-toggle" in f.read_text(encoding="utf-8")

    @pytest.mark.skipif(os.name != "posix", reason="RLIMIT_FSIZE")
    def test_a_write_cut_short_leaves_the_carrier_whole(self, tmp_path):
        """#3981 — the carrier is a file of the INPUT tree; a write that fails
        must leave it as it was, and the pass moves to the next carrier.
        Measured on main before the fix: under `ulimit -f 4` a 12043-byte
        carrier was cut to 4096 bytes and left behind for the exporter."""
        import subprocess
        carrier = tmp_path / "alpha.yaml"
        carrier.write_text("tenants:\n  alpha:\n    max_connections: 100\n"
                           + "# pad\n" * 2000, encoding="utf-8")
        before = carrier.read_bytes()
        assert len(before) > 4096, len(before)
        small = tmp_path / "beta.yaml"
        small.write_text("x: 1\n", encoding="utf-8")
        code = (
            "import resource, signal, sys\n"
            f"sys.path.insert(0, {_TOOLS_DIR!r})\n"
            "from pathlib import Path\n"
            "import run_chaos_soak as rcs\n"
            "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
            "resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))\n"
            f"print(rcs.trigger_reload([Path({str(carrier)!r}), Path({str(small)!r})]))\n")
        # Coverage writes its data at exit and would hit the same limit.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("COV_CORE_", "COVERAGE_"))}
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           encoding="utf-8", timeout=60, env=env)
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == "True", r.stdout
        assert carrier.read_bytes() == before
        assert "soak-toggle" in small.read_text(encoding="utf-8")

    @pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
    def test_the_carrier_keeps_its_mode(self, tmp_path):
        """#3981 — rewritten whole (a new inode), the carrier keeps its own
        permission bits: a 0640 file stays 0640."""
        import stat
        carrier = tmp_path / "alpha.yaml"
        carrier.write_text("x: 1\n", encoding="utf-8")
        carrier.chmod(0o640)
        assert rcs.trigger_reload([carrier]) is True
        assert stat.S_IMODE(carrier.stat().st_mode) == 0o640
        assert "soak-toggle" in carrier.read_text(encoding="utf-8")

    def test_a_hard_linked_carrier_stays_one_file(self, tmp_path):
        """#3981 — not `atomic_only`: a carrier a replacement would detach
        from its other names (or re-own, or that sits in a directory taking no
        new file) is still written in place, as before. With `atomic_only`
        the link split and, as another uid, such carriers were re-owned or
        skipped every pass (independent review)."""
        carrier = tmp_path / "alpha.yaml"
        carrier.write_text("x: 1\n", encoding="utf-8")
        other = tmp_path / "linked.yaml"
        os.link(carrier, other)
        assert rcs.trigger_reload([carrier]) is True
        assert carrier.stat().st_ino == other.stat().st_ino
        assert "soak-toggle" in other.read_text(encoding="utf-8")

    def test_a_non_utf8_carrier_is_skipped(self, tmp_path):
        """#3981 — measured on main: a carrier that is not UTF-8 ended the
        whole soak with `UnicodeDecodeError`; it is skipped for the next."""
        bad = tmp_path / "a.yaml"
        bad.write_bytes(b"x: \xff\n")
        nxt = tmp_path / "b.yaml"
        nxt.write_text("x: 1\n", encoding="utf-8")
        assert rcs.trigger_reload([bad, nxt]) is True
        assert bad.read_bytes() == b"x: \xff\n"
        assert "soak-toggle" in nxt.read_text(encoding="utf-8")

    @pytest.mark.skipif(not hasattr(os, "fchown"), reason="POSIX ownership")
    @pytest.mark.parametrize("mode, keeps_group", [(0o640, True), (0o644, False)])
    def test_a_group_we_cannot_set_is_kept_where_it_decides_access(
            self, tmp_path, monkeypatch, mode, keeps_group):
        """#4456 — a carrier we own whose GROUP we cannot set: with 0640 the
        group decides who reads it, so it is rewritten in place and keeps its
        group (measured before: `nobody:root 0640` became `nobody:nogroup`);
        with 0644 the group decides nothing and the replace takes ours."""
        import _lib_atomic_write
        other = 54321 if os.geteuid() == 0 else next(
            (g for g in os.getgroups() if g != os.getegid()), None)
        if other is None:
            pytest.skip("no second group to give the carrier")
        carrier = tmp_path / "alpha.yaml"
        carrier.write_text("x: 1\n", encoding="utf-8")
        os.chown(carrier, -1, other)
        carrier.chmod(mode)

        def _no_group(*_a, **_k):
            raise PermissionError(1, "Operation not permitted")
        monkeypatch.setattr(_lib_atomic_write.os, "fchown", _no_group)
        assert rcs.trigger_reload([carrier]) is True
        assert carrier.stat().st_gid == (other if keeps_group else os.getegid())
        assert "soak-toggle" in carrier.read_text(encoding="utf-8")

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO")
    def test_a_fifo_carrier_is_skipped_not_read(self, tmp_path):
        """#3981 — judged before the read: a FIFO among the carriers would
        block the read for good; it is skipped for the next one."""
        import signal
        fifo = tmp_path / "a.yaml"
        os.mkfifo(fifo)
        nxt = tmp_path / "b.yaml"
        nxt.write_text("x: 1\n", encoding="utf-8")

        def _hang(*_):
            raise AssertionError("trigger_reload blocked on the FIFO")
        old = signal.signal(signal.SIGALRM, _hang)
        signal.alarm(10)
        try:
            assert rcs.trigger_reload([fifo, nxt]) is True
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)
        assert "soak-toggle" in nxt.read_text(encoding="utf-8")

    def test_hidden_file_is_not_a_reload(self, tmp_path):
        """#1630 — a `.`-prefixed carrier is never read by the exporter.

        WHY: perturbing it fires NO reload, yet this returned True and the
        summary's `reload_count` went up — a soak "surviving N reloads"
        that never reloaded once. Measured before the fix: True.
        """
        defaults = tmp_path / "_defaults.yaml"
        defaults.write_text("baseline: 1\n", encoding="utf-8")
        hidden = tmp_path / ".disabled-tenant.yaml"
        hidden.write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is False
        assert hidden.read_text(encoding="utf-8") == "x: 1\n"
        assert defaults.read_text(encoding="utf-8") == "baseline: 1\n"

    def test_file_under_hidden_dir_is_not_a_reload(self, tmp_path):
        """#1630 — the exporter `SkipDir`s a `.`-prefixed directory, so a
        visible name underneath it is hidden too. Measured before the fix:
        True for `.draft/alpha.yaml`.
        """
        (tmp_path / "_defaults.yaml").write_text("baseline: 1\n", encoding="utf-8")
        draft = tmp_path / ".draft"
        draft.mkdir()
        f = draft / "alpha.yaml"
        f.write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is False
        assert f.read_text(encoding="utf-8") == "x: 1\n"

    def test_visible_carrier_beside_hidden_ones_is_the_one_perturbed(self, tmp_path):
        """Control for the two above: with a visible carrier present the
        soak still fires, and it writes the visible one, never the hidden.
        """
        hidden = tmp_path / ".disabled-tenant.yaml"
        hidden.write_text("x: 1\n", encoding="utf-8")
        (tmp_path / ".draft").mkdir()
        nested = tmp_path / ".draft" / "alpha.yaml"
        nested.write_text("x: 1\n", encoding="utf-8")
        visible = tmp_path / "alpha.yaml"
        visible.write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is True
        assert "soak-toggle" in visible.read_text(encoding="utf-8")
        assert hidden.read_text(encoding="utf-8") == "x: 1\n"
        assert nested.read_text(encoding="utf-8") == "x: 1\n"

    def test_only_underscore_files_returns_false(self, tmp_path):
        # _defaults.yaml is intentionally skipped (platform invariant).
        # If only underscore-prefixed files exist, no eligible target → False.
        (tmp_path / "_defaults.yaml").write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is False

    def test_appends_marker_on_first_call(self, tmp_path):
        f = tmp_path / "tenant-a.yaml"
        f.write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is True
        new = f.read_text(encoding="utf-8")
        assert "soak-toggle: A" in new

    def test_toggles_a_to_b_on_second_call(self, tmp_path):
        f = tmp_path / "tenant-a.yaml"
        f.write_text("x: 1\n# soak-toggle: A\n", encoding="utf-8")
        _reload(tmp_path)
        toggled = f.read_text(encoding="utf-8")
        assert "soak-toggle: B" in toggled
        assert "soak-toggle: A" not in toggled

    def test_toggles_b_to_a(self, tmp_path):
        f = tmp_path / "tenant-a.yaml"
        f.write_text("x: 1\n# soak-toggle: B\n", encoding="utf-8")
        _reload(tmp_path)
        toggled = f.read_text(encoding="utf-8")
        assert "soak-toggle: A" in toggled
        assert "soak-toggle: B" not in toggled

    def test_skips_underscore_files_picks_other(self, tmp_path):
        # _defaults.yaml is skipped; tenant-a.yaml is perturbed.
        defaults = tmp_path / "_defaults.yaml"
        defaults.write_text("baseline: 1\n", encoding="utf-8")
        tenant = tmp_path / "tenant-a.yaml"
        tenant.write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is True
        # _defaults.yaml is unchanged; tenant-a.yaml has the marker.
        assert defaults.read_text(encoding="utf-8") == "baseline: 1\n"
        assert "soak-toggle" in tenant.read_text(encoding="utf-8")

    def test_walks_subdirectories(self, tmp_path):
        # rglob — nested files are eligible.
        sub = tmp_path / "sub"
        sub.mkdir()
        f = sub / "tenant-x.yaml"
        f.write_text("x: 1\n", encoding="utf-8")
        assert _reload(tmp_path) is True
        assert "soak-toggle" in f.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# RunConfig dataclass — smoke
# ---------------------------------------------------------------------------
class TestRunConfig:
    def test_defaults_for_optional_fields(self):
        cfg = rcs.RunConfig(
            target_url="http://x",
            config_dir="/tmp",
            duration_min=1,
            reload_interval_sec=10,
            metrics_poll_sec=5,
            output_dir="/out",
        )
        assert cfg.started_at_utc == ""
        assert cfg.ended_at_utc == ""
        assert cfg.reload_count == 0
        assert cfg.poll_count == 0


# ---------------------------------------------------------------------------
# main — caller-error surfaces (avoids the long soak loop)
# ---------------------------------------------------------------------------
class TestMainCallerErrors:
    def test_missing_config_dir_returns_caller_error(self, monkeypatch, tmp_path, capsys, cli_argv):
        out_dir = tmp_path / "out"
        ghost = tmp_path / "ghost-config"
        cli_argv("run_chaos_soak.py",
            "--target-url", "http://localhost:8080",
            "--config-dir", str(ghost),
            "--output-dir", str(out_dir),
            "--duration-min", "1")
        # main() returns 2 (EXIT_CALLER_ERROR, #452) on missing config dir before the soak loop.
        assert rcs.main() == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "config-dir not found" in err

    def test_unreachable_target_returns_caller_error(self, monkeypatch, tmp_path, capsys, cli_argv):
        config_dir = tmp_path / "conf"
        config_dir.mkdir()
        out_dir = tmp_path / "out"
        # fetch_metrics returns None → "cannot reach" → exit 2 (EXIT_CALLER_ERROR, #452).
        monkeypatch.setattr(rcs, "fetch_metrics", lambda *a, **kw: None)
        cli_argv("run_chaos_soak.py",
            "--target-url", "http://localhost:8080",
            "--config-dir", str(config_dir),
            "--output-dir", str(out_dir),
            "--duration-min", "1")
        assert rcs.main() == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "cannot reach" in err

    def test_first_probe_that_gets_a_non_http_reply_is_named_exit_2(
            self, monkeypatch, tmp_path, capsys, cli_argv):
        """#3519: the first probe ends the run at exit 2 on the "cannot
        reach" path — no traceback, and the peer's bytes one cleaned line."""
        config_dir = tmp_path / "conf"
        config_dir.mkdir()

        def not_http(*a, **kw):
            raise http.client.BadStatusLine("\x1b[31mEVIL\x07\r\nline2 " + "A" * 5000)

        monkeypatch.setattr(rcs.urllib.request, "urlopen", not_http)
        cli_argv("run_chaos_soak.py",
            "--target-url", "http://localhost:8080",
            "--config-dir", str(config_dir),
            "--output-dir", str(tmp_path / "out"),
            "--duration-min", "1")
        assert rcs.main() == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "cannot reach http://localhost:8080/metrics" in err
        assert "BadStatusLine: ?[31mEVIL???line2 AAAA" in err
        assert "\x1b" not in err and "\x07" not in err and "A" * 300 not in err

    def test_a_poll_that_gets_a_non_http_reply_is_not_a_blank_row(self, monkeypatch):
        """#3519: fetch_metrics does not turn a non-HTTP reply into None. In
        the middle of a soak None is a blank CSV row of a run that exits 0;
        the reply must end the run instead (non-zero), as it always did."""
        def not_http(*a, **kw):
            raise http.client.BadStatusLine("GARBAGE NOT HTTP")

        monkeypatch.setattr(rcs.urllib.request, "urlopen", not_http)
        with pytest.raises(http.client.HTTPException):
            rcs.fetch_metrics("http://localhost:8080")

    def test_zero_duration_completes_with_empty_metrics(self, monkeypatch, tmp_path, cli_argv):
        # Empty initial metrics is a WARN, not a hard error. Pair it with
        # `--duration-min 0` so the soak loop exits immediately on the first
        # `time.time() < end_at` check — verifies the harness completes
        # cleanly without fetching/looping.
        config_dir = tmp_path / "conf"
        config_dir.mkdir()
        out_dir = tmp_path / "out"
        monkeypatch.setattr(rcs, "fetch_metrics", lambda *a, **kw: {})
        cli_argv("run_chaos_soak.py",
            "--target-url", "http://localhost:8080",
            "--config-dir", str(config_dir),
            "--output-dir", str(out_dir),
            "--duration-min", "0")
        # `--duration-min 0` → loop never executes → returns 0 cleanly.
        assert rcs.main() == 0
        # Output files were created in the finally block (#3981: the two
        # artifacts `render_soak_diff` reads; the summary is on stderr).
        assert (out_dir / "metrics-timeseries.csv").exists()
        assert (out_dir / "run-config.json").exists()
        assert sorted(p.name for p in out_dir.iterdir()) == [
            "metrics-timeseries.csv", "run-config.json"]
        assert json.loads((out_dir / "run-config.json").read_text(encoding="utf-8"))[
            "interrupted"] is False

    def test_an_interrupted_soak_is_recorded_in_run_config(self, tmp_path, monkeypatch, cli_argv):
        """#3981: SIGINT mid-soak still writes both files, and run-config.json
        says the run was cut short (the summary that said so is gone)."""
        import signal
        config_dir = tmp_path / "conf"
        config_dir.mkdir()
        out_dir = tmp_path / "out"
        polls = []

        def fetch(*a, **kw):
            polls.append(1)
            if len(polls) == 2:          # the first loop poll, after the probe
                os.kill(os.getpid(), signal.SIGINT)
            return {}
        monkeypatch.setattr(rcs, "fetch_metrics", fetch)
        monkeypatch.setattr(rcs.time, "sleep", lambda s: None)
        old = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
        try:
            cli_argv("run_chaos_soak.py",
                "--target-url", "http://localhost:8080",
                "--config-dir", str(config_dir),
                "--output-dir", str(out_dir),
                "--duration-min", "60", "--reload-interval-sec", "9999")
            assert rcs.main() == EXIT_CALLER_ERROR
        finally:
            signal.signal(signal.SIGINT, old[0])
            signal.signal(signal.SIGTERM, old[1])
        cfg = json.loads((out_dir / "run-config.json").read_text(encoding="utf-8"))
        assert cfg["interrupted"] is True
        assert (out_dir / "metrics-timeseries.csv").read_text(encoding="utf-8").count("\n") == 2

    @pytest.mark.parametrize("blocked", ["metrics-timeseries.csv", "run-config.json"])
    def test_a_blocked_output_is_refused_before_the_soak_starts(
            self, tmp_path, monkeypatch, capsys, cli_argv, blocked):
        """#3981: both files are written when the soak ends, so a name that
        cannot take them is judged before the first probe — not after hours
        of samples that would then be lost."""
        config_dir = tmp_path / "conf"
        config_dir.mkdir()
        out_dir = tmp_path / "out"
        (out_dir / blocked).mkdir(parents=True)
        probes = []
        monkeypatch.setattr(rcs, "fetch_metrics", lambda *a, **kw: probes.append(1) or {})
        cli_argv("run_chaos_soak.py",
            "--target-url", "http://localhost:8080",
            "--config-dir", str(config_dir),
            "--output-dir", str(out_dir),
            "--duration-min", "0")
        with pytest.raises(SystemExit) as ei:
            rcs.main()
        assert ei.value.code == 2
        assert probes == [], "the target was probed before the output was judged"
        err = capsys.readouterr().err
        assert blocked in err and "--output-dir" in err and "Traceback" not in err


# ---------------------------------------------------------------------------
# trigger_reload — conf.d spelling parity with the exporter (#1603)
# ---------------------------------------------------------------------------
class TestTriggerReloadAcceptsBothSpellings:
    """A soak whose carriers are `.yml` used to never fire a reload.

    `trigger_reload` returning False on every pass does NOT abort the run:
    `main()` keeps polling and still writes its output, so the exercise
    reads as "hot-reload survived N hours" having never reloaded once. That
    is the same silent-green the `.YAML` case (#1588) produced, one axis
    over — the exporter's scanner takes BOTH spellings, so a `db-b.yml` is
    a carrier it is actively watching.

    Three-sided: LOWER (`.yml` must perturb), CONTROL (`.yaml` must keep
    working — if this row stops firing the fixture is broken), UPPER (a
    name the exporter never loads must NOT be perturbed).
    """

    def test_yml_carrier_is_perturbed(self, tmp_path):
        """LOWER — and the file must really change, not just return True."""
        d = tmp_path / "conf.d"
        d.mkdir()
        carrier = d / "db-b.yml"
        carrier.write_text("mysql_connections: 100\n", encoding="utf-8")

        before = carrier.read_text(encoding="utf-8")
        assert _reload(d) is True
        assert carrier.read_text(encoding="utf-8") != before, (
            "returning True is not enough — the SHA-256 the exporter "
            "watches only moves if the bytes moved"
        )

    def test_yaml_carrier_still_perturbed(self, tmp_path):
        """CONTROL — the spelling that always worked."""
        d = tmp_path / "conf.d"
        d.mkdir()
        carrier = d / "db-a.yaml"
        carrier.write_text("mysql_connections: 100\n", encoding="utf-8")

        before = carrier.read_text(encoding="utf-8")
        assert _reload(d) is True
        assert carrier.read_text(encoding="utf-8") != before

    @pytest.mark.parametrize("name", ["notes.txt", "db-c.json", "db-d.yang", "plain.y"])
    def test_non_config_extensions_are_not_perturbed(self, tmp_path, name):
        """UPPER — widened to both config extensions, not to 'any file'."""
        d = tmp_path / "conf.d"
        d.mkdir()
        victim = d / name
        victim.write_text("mysql_connections: 100\n", encoding="utf-8")

        before = victim.read_text(encoding="utf-8")
        assert _reload(d) is False
        assert victim.read_text(encoding="utf-8") == before

    @pytest.mark.parametrize("hidden", [".hidden.yaml", ".hidden.yml"])
    def test_hidden_carriers_are_never_the_file_it_perturbs(self, tmp_path, hidden):
        """The set must be the EXPORTER's set, and it skips `.`-prefixed entries.

        Widening the spelling without this filter made the tool MORE likely
        to edit a file `config_hierarchy.go` never reads and still return
        True — a soak reporting "reload fired" for a change the exporter
        cannot see. Both spellings are covered because only one of them was
        reachable before #1603.
        """
        d = tmp_path / "conf.d"
        d.mkdir()
        carrier = d / "db-a.yaml"
        carrier.write_text("mysql_connections: 100\n", encoding="utf-8")
        decoy = d / hidden
        decoy.write_text("mysql_connections: 100\n", encoding="utf-8")

        decoy_before = decoy.read_text(encoding="utf-8")
        carrier_before = carrier.read_text(encoding="utf-8")
        assert _reload(d) is True
        assert decoy.read_text(encoding="utf-8") == decoy_before
        assert carrier.read_text(encoding="utf-8") != carrier_before, (
            "the visible carrier is the only thing the exporter watches here"
        )

    @pytest.mark.parametrize("hidden_dir", [".draft", ".git"])
    def test_carriers_under_a_hidden_directory_are_not_perturbed(
        self, tmp_path, hidden_dir
    ):
        """Every path SEGMENT, not just the basename.

        `config_hierarchy.go` answers `fs.SkipDir` for a `.`-prefixed
        directory, and `rglob("*")` walks into one — so a basename-only
        filter would leave `.draft/db.yaml` in the set.
        """
        d = tmp_path / "conf.d"
        (d / hidden_dir).mkdir(parents=True)
        buried = d / hidden_dir / "db-buried.yaml"
        buried.write_text("mysql_connections: 100\n", encoding="utf-8")

        before = buried.read_text(encoding="utf-8")
        # No visible carrier anywhere: nothing the exporter watches, so the
        # honest answer is False rather than "I touched something".
        assert _reload(d) is False
        assert buried.read_text(encoding="utf-8") == before


# ---------------------------------------------------------------------------
# #1789: the deferred write error, and when it has to be said out loud
# ---------------------------------------------------------------------------
class TestDeferredWriteErrorReporting:
    """The time-series / run-config writes sit in a `finally`, so their
    `OutputWriteError` is remembered and re-raised AFTER the block. Whether
    that re-raise is ever reached depends on something this handler cannot
    see from inside itself — whether another exception was already unwinding
    — so the in-flight type is read at the top of the `finally` and passed in.
    """

    @staticmethod
    def _exc():
        from _lib_io import OutputWriteError
        return OutputWriteError("/blocked/summary.txt",
                                IsADirectoryError(21, "Is a directory"),
                                flag="--output-dir")

    def test_nothing_in_flight_stays_quiet(self, capsys):
        """The re-raise below really happens and the decorator prints the
        standard rc=2 line; saying it here too would print it twice.

        A specific break that reddens this: print unconditionally.
        """
        assert rcs._report_deferred_write_error(self._exc(), None) is False
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("in_flight", [KeyboardInterrupt, RuntimeError, SystemExit])
    def test_an_in_flight_exception_makes_it_speak(self, capsys, in_flight):
        """⛔ The case the first version got wrong by staying silent. The
        exception already unwinding wins, `raise pending_write_error` is never
        reached, and without this line the write failure leaves no trace at
        all.

        A specific break that reddens this: drop the `in_flight` argument and
        return False unconditionally.
        """
        assert rcs._report_deferred_write_error(self._exc(), in_flight) is True
        err = capsys.readouterr().err.strip().splitlines()
        assert len(err) == 1, err
        assert err[0].startswith("[warn] output write failed: cannot write ")
        assert "--output-dir" in err[0]

    def test_the_warn_line_is_not_the_standard_error_line(self, capsys):
        """It must not be mistaken for the contract line: rc is unchanged and
        the operator is being told a SECOND thing, not the primary failure."""
        rcs._report_deferred_write_error(self._exc(), KeyboardInterrupt)
        err = capsys.readouterr().err
        assert not err.startswith("ERROR: ")
        assert "\nERROR: " not in err


# ---------------------------------------------------------------------------
# #3981: an interrupted soak is recorded in run-config.json, and the report
# says so (the summary.txt that said "INTERRUPTED" is gone)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("interrupted,word", [(True, "incomplete"), (False, "completed")])
def test_the_report_tells_an_interrupted_soak_from_a_full_one(tmp_path, interrupted, word):
    import render_soak_diff
    cfg = {"target_url": "http://x", "config_dir": "c", "duration_min": 1,
           "reload_interval_sec": 60, "metrics_poll_sec": 30, "output_dir": str(tmp_path),
           "started_at_utc": "2026-11-28T00:00:00+00:00",
           "ended_at_utc": "2026-11-28T00:01:00+00:00",
           "reload_count": 0, "poll_count": 2, "interrupted": interrupted}
    (tmp_path / "run-config.json").write_text(json.dumps(cfg), encoding="utf-8")
    header = ["timestamp_utc", "elapsed_sec", "reload_count_so_far", *rcs.TRACKED_METRICS]
    rows = [",".join(header)] + [
        ",".join(["2026-11-28T00:00:00+00:00", str(t), "0", *["1"] * len(rcs.TRACKED_METRICS)])
        for t in (0, 30)]
    (tmp_path / "metrics-timeseries.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    report, _rc = render_soak_diff.render(tmp_path, warmup_sec_override=0)
    assert f"- **Duration**: 1 min ({word})" in report
