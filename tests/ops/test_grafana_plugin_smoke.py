"""scripts/ops/grafana_plugin_smoke.py and its workflow (#4874).

The end-to-end question — does Grafana refuse an incompatible pinned plugin —
needs Grafana and grafana.com, so it is answered by the workflow itself and by
the measurement in the script's docstring. What is checked here is what can
go wrong without either: discovery of the pins, the answer read back from a
Grafana API, and that the workflow is triggered by every manifest the script
would start — the latter now by construction: the workflow has no `paths`
and the script reads the PR's diff itself.
"""
from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/ops"))

import grafana_plugin_smoke as smoke  # noqa: E402
from _workflow_steps import load_workflow  # noqa: E402

WORKFLOW = ROOT / ".github/workflows/grafana-plugin-smoke.yaml"
SCRIPT = "scripts/ops/grafana_plugin_smoke.py"


@pytest.fixture(autouse=True)
def _crdecode(da_crdecode_env):
    """Discovery reads k8s/ through da-crdecode (ADR-203 §12)."""


def _manifest(tmp: Path, env: list[dict], image: str = "grafana/grafana:12.4.16@sha256:" + "0" * 64) -> Path:
    path = tmp / "k8s" / "mon" / "deployment.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "g"}, "spec": {"template": {"spec": {"containers": [
        {"name": "grafana", "image": image, "env": env},
        {"name": "sidecar", "image": "busybox:1", "env": env},
    ]}}}}
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


# ── discovery ────────────────────────────────────────────────────────


def test_the_repo_pins_at_least_one_plugin_to_smoke() -> None:
    """Vacuity floor: the deployed VictoriaLogs datasource is a pinned plugin;
    if discovery finds nothing, the workflow would check nothing."""
    found = smoke.targets()
    assert found, "no Grafana under k8s/ pins a plugin"
    ids = {pid for t in found for pid, _ in t["pins"]}
    assert "victoriametrics-logs-datasource" in ids, found


def test_only_grafana_containers_and_only_plugin_env_are_taken(tmp_path: Path) -> None:
    _manifest(tmp_path, [
        {"name": "GF_PLUGINS_PREINSTALL_SYNC", "value": "a-b-datasource@1.2.3, c-app@0.1.0"},
        {"name": "GF_PLUGINS_DISABLE_PLUGINS", "value": "x-app"},
        {"name": "GF_SECURITY_ADMIN_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "s"}}},
        {"name": "OTHER", "value": "v"},
    ])
    [t] = smoke.targets(tmp_path)
    assert t["pins"] == [("a-b-datasource", "1.2.3"), ("c-app", "0.1.0")]
    assert t["env"] == {"GF_PLUGINS_PREINSTALL_SYNC": "a-b-datasource@1.2.3, c-app@0.1.0",
                        "GF_PLUGINS_DISABLE_PLUGINS": "x-app"}


def test_a_grafana_without_pins_is_not_a_target(tmp_path: Path) -> None:
    _manifest(tmp_path, [{"name": "GF_PLUGINS_DISABLE_PLUGINS", "value": "x-app"}])
    assert smoke.targets(tmp_path) == []


@pytest.mark.parametrize("entry", ["a-datasource", "a-datasource@latest",
                                   "a-datasource@1.2.3@https://x/y.zip"])
def test_an_unpinned_entry_is_refused(tmp_path: Path, entry: str) -> None:
    _manifest(tmp_path, [{"name": "GF_PLUGINS_PREINSTALL_SYNC", "value": entry}])
    with pytest.raises(ValueError, match="is not <id>@<X.Y.Z>"):
        smoke.targets(tmp_path)


def test_no_target_is_exit_2(monkeypatch) -> None:
    monkeypatch.setattr(smoke, "targets", lambda: [])
    assert smoke.main([]) == 2


def test_manifests_are_read_as_kubectl_reads_them(tmp_path: Path) -> None:
    """A k8s/ file kubectl would not apply (here: a document with no `kind`)
    is refused, the way da-crdecode refuses it; a PyYAML reading would have
    walked it and smoked whatever pins it held."""
    _manifest(tmp_path, [{"name": "GF_PLUGINS_PREINSTALL_SYNC", "value": "a-app@1.0.0"}])
    (tmp_path / "k8s" / "mon" / "loose.yaml").write_text(
        "spec:\n  containers:\n  - image: grafana/grafana:12.4.16\n", encoding="utf-8")
    with pytest.raises(smoke._consumer_read().ConsumerReadError, match="loose.yaml"):
        smoke.targets(tmp_path)


def test_no_da_crdecode_is_exit_2_not_a_pyyaml_reading(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("DA_CRDECODE_BINARY", str(tmp_path / "absent"))
    assert smoke.main([]) == 2
    assert "cannot read k8s/ the way kubectl does" in capsys.readouterr().err


# ── reading the answer from Grafana ──────────────────────────────────


@pytest.fixture()
def grafana_api():
    """A stand-in for Grafana's /api/plugins/<id>/settings."""
    plugins: dict[str, dict] = {}
    seen_auth: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen_auth.append(self.headers.get("Authorization", ""))
            if self.path == "/api/health":
                body, code = b"{}", 200
            else:
                pid = self.path.removeprefix("/api/plugins/").removesuffix("/settings")
                if pid in plugins:
                    raw = plugins[pid]
                    body = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
                    code = 200
                else:
                    body, code = b'{"message":"Plugin not found"}', 404
            self.send_response(code)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", plugins, seen_auth
    srv.shutdown()
    srv.server_close()


def test_the_pinned_version_installed_passes(grafana_api) -> None:
    base, plugins, seen = grafana_api
    plugins["a-datasource"] = {"type": "datasource", "enabled": True, "info": {"version": "1.2.3"}}
    assert smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p")) == []
    assert seen[-1].startswith("Basic "), seen


def test_another_version_installed_fails(grafana_api) -> None:
    base, plugins, _ = grafana_api
    plugins["a-datasource"] = {"type": "datasource", "enabled": True, "info": {"version": "1.2.2"}}
    [problem] = smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"))
    assert "'1.2.2'" in problem and "'1.2.3'" in problem, problem


def test_a_missing_plugin_fails(grafana_api) -> None:
    base, _, _ = grafana_api
    [problem] = smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"))
    assert "not installed" in problem and "404" in problem, problem


def test_a_non_json_answer_is_a_problem_not_a_traceback(grafana_api) -> None:
    """Blind review F4: a proxy error page answered with 200."""
    base, plugins, _ = grafana_api
    plugins["a-datasource"] = b"<html>bad gateway</html>"
    [problem] = smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"))
    assert "not JSON" in problem and "bad gateway" in problem, problem


def test_a_json_answer_that_is_not_an_object_is_a_problem(grafana_api) -> None:
    """Gemini review on #4910: `[]` parses but has no .get()."""
    base, plugins, _ = grafana_api
    plugins["a-datasource"] = b"[]"
    [problem] = smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"))
    assert "not an object" in problem, problem


def test_a_dropped_response_reads_as_no_answer(monkeypatch) -> None:
    """Gemini review on #4910: http.client.HTTPException is not an OSError."""
    import http.client

    def boom(*a, **k):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(smoke, "_opener_for", lambda url: types.SimpleNamespace(open=boom))
    assert smoke._get("http://127.0.0.1:9/api/health") == (0, b"")


def _serve(handler_cls):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _fake_clock(monkeypatch) -> None:
    """Deadline tests run on a clock only sleep moves, so a slow runner
    cannot change how many times Grafana is asked (CodeRabbit on #4910)."""
    now = [0.0]

    def sleep(s: float) -> None:
        now[0] += s

    monkeypatch.setattr(smoke, "time", types.SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))


def test_a_plugin_installed_in_the_background_is_waited_for(grafana_api, monkeypatch) -> None:
    """CodeRabbit on #4910: GF_PLUGINS_PREINSTALL installs after /api/health
    answers 200, so the first "not found" is not the verdict while time is left."""
    base, plugins, seen = grafana_api
    monkeypatch.setattr(smoke, "RETRY_S", 0.01)
    real = smoke._check_one

    def appears_on_third_ask(*a, **k):
        if len(seen) == 2:
            plugins["a-datasource"] = {"type": "datasource", "enabled": True,
                                       "info": {"version": "1.2.3"}}
        return real(*a, **k)

    monkeypatch.setattr(smoke, "_check_one", appears_on_third_ask)
    until = smoke.time.monotonic() + 5
    assert smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"), until=until) == []
    assert len(seen) == 3, seen


def test_a_plugin_still_missing_at_the_deadline_fails(grafana_api, monkeypatch) -> None:
    base, _, seen = grafana_api
    _fake_clock(monkeypatch)
    monkeypatch.setattr(smoke, "RETRY_S", 0.3)
    # asked at t=0, 0.3, 0.6, 0.9; the last wait is cut to 0.1 and ends at the deadline
    [problem] = smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"), until=1.0)
    assert "not installed" in problem and len(seen) == 4, (problem, seen)


def test_a_plugin_that_shows_up_after_the_deadline_does_not_count(grafana_api, monkeypatch) -> None:
    """CodeRabbit on #4910 (round 2): the wait between asks must not carry
    the next ask past the deadline."""
    base, plugins, seen = grafana_api
    monkeypatch.setattr(smoke, "RETRY_S", 0.5)
    real = smoke._check_one

    def appears_after_first_ask(*a, **k):
        out = real(*a, **k)
        plugins["a-datasource"] = {"type": "datasource", "enabled": True,
                                   "info": {"version": "1.2.3"}}
        return out

    monkeypatch.setattr(smoke, "_check_one", appears_after_first_ask)
    _fake_clock(monkeypatch)
    until = 0.05
    [problem] = smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"), until=until)
    assert "not installed" in problem and len(seen) == 1, (problem, seen)


def test_a_wrong_version_is_final_without_waiting(grafana_api) -> None:
    base, plugins, seen = grafana_api
    plugins["a-datasource"] = {"type": "datasource", "enabled": True, "info": {"version": "1.2.2"}}
    until = smoke.time.monotonic() + 30
    [problem] = smoke.check_plugins(base, [("a-datasource", "1.2.3")], ("u", "p"), until=until)
    assert "'1.2.2'" in problem and len(seen) == 1, (problem, seen)


def test_a_loopback_grafana_is_reached_without_the_environment_proxy(monkeypatch) -> None:
    """CodeRabbit on #4910: clear text is allowed for loopback only, so a
    proxy from the environment must not carry those credentials away."""
    proxy_saw: list[str] = []

    class Proxy(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            proxy_saw.append(self.headers.get("Authorization", ""))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    proxy, proxy_url = _serve(Proxy)
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(name, proxy_url)
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)

    class Grafana(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"database": "ok"}')

        def log_message(self, *a):
            pass

    grafana, grafana_url = _serve(Grafana)
    try:
        status, _ = smoke._get(grafana_url + "/api/health", ("u", "p"))
    finally:
        proxy.shutdown()
        grafana.shutdown()
    assert status == 200 and proxy_saw == [], proxy_saw


def test_a_redirect_is_not_followed_with_the_credentials() -> None:
    """CodeRabbit on #4910: urllib's default handler carries Authorization
    to another origin."""
    other_saw: list[str] = []

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            other_saw.append(self.headers.get("Authorization", ""))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"enabled": true, "info": {"version": "1.2.3"}}')

        def log_message(self, *a):
            pass

    other, other_url = _serve(Other)

    class Redirector(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(302)
            # A fixed target: the request path never reaches a header.
            self.send_header("Location", other_url + "/api/plugins/a-datasource/settings")
            self.end_headers()

        def log_message(self, *a):
            pass

    first, first_url = _serve(Redirector)
    try:
        [problem] = smoke.check_plugins(first_url, [("a-datasource", "1.2.3")], ("u", "p"))
    finally:
        for srv in (first, other):
            srv.shutdown()
            srv.server_close()
    assert "redirect" in problem and "302" in problem, problem
    assert other_saw == [], other_saw


@pytest.mark.parametrize("url", ["http://grafana.example:3000", "http://10.0.0.5:3000"])
def test_clear_text_credentials_to_a_remote_grafana_are_refused(monkeypatch, url, capsys) -> None:
    """CodeRabbit on #4910: --base-url over http to a non-loopback host."""
    monkeypatch.setattr(smoke, "targets", lambda: [
        {"file": "k8s/x.yaml", "image": "grafana/grafana:1", "env": {},
         "pins": [("a-datasource", "1.2.3")], "mounts": {}}])
    monkeypatch.setattr(smoke, "wait_healthy", lambda *a, **k: pytest.fail("contacted"))
    assert smoke.main(["--base-url", url]) == 2
    assert "clear text" in capsys.readouterr().err


@pytest.mark.parametrize("url", ["http://localhost:3000", "http://127.0.0.1:3000",
                                 "http://[::1]:3000", "https://grafana.example"])
def test_loopback_and_https_base_urls_are_accepted(url) -> None:
    assert smoke.urllib.parse.urlsplit(url).scheme == "https" or smoke._is_loopback(url)


def test_the_container_is_labelled_and_a_failed_removal_is_said(monkeypatch, capsys) -> None:
    """CodeRabbit on #4910: a leftover container must be findable."""
    calls = []

    def fake_docker(*args, check=True):
        calls.append(args)
        if args[0] == "run":
            return "cid"
        if args[0] == "port":
            raise RuntimeError("no public port")
        if args[0] == "inspect":
            return "false"
        if args[0] == "rm" and check:  # as _docker: a failure raises only when checked
            raise RuntimeError("docker rm -f cid: rc 1: daemon gone")
        return ""

    monkeypatch.setattr(smoke, "_docker", fake_docker)
    monkeypatch.setattr(smoke, "_log_tail", lambda cid: "")
    smoke.run_in_docker({"env": {}, "image": "g:1", "pins": [], "mounts": {}}, 1)
    run = calls[0]
    assert run[run.index("--label") + 1] == smoke.LABEL, run
    err = capsys.readouterr().err
    assert "not removed" in err and smoke.LABEL in err, err


def test_only_http_urls_are_opened() -> None:
    with pytest.raises(ValueError):
        smoke._get("file:///etc/passwd")


def test_base_url_mode_end_to_end(grafana_api, monkeypatch) -> None:
    base, plugins, _ = grafana_api
    monkeypatch.setattr(smoke, "targets", lambda: [
        {"file": "k8s/x.yaml", "image": "grafana/grafana:1", "env": {},
         "pins": [("a-datasource", "1.2.3")], "mounts": {}}])
    plugins["a-datasource"] = {"type": "datasource", "enabled": True, "info": {"version": "1.2.3"}}
    assert smoke.main(["--base-url", base, "--deadline", "5"]) == 0
    plugins["a-datasource"]["info"]["version"] = "9.9.9"
    assert smoke.main(["--base-url", base, "--deadline", "5"]) == 1


def test_the_base_url_password_comes_from_the_environment_not_argv(grafana_api, monkeypatch, capsys) -> None:
    """CodeRabbit on #4910: a password in argv is readable by anyone who can
    list processes on the host."""
    import base64

    base, plugins, seen_auth = grafana_api
    monkeypatch.setattr(smoke, "targets", lambda: [
        {"file": "k8s/x.yaml", "image": "grafana/grafana:1", "env": {},
         "pins": [("a-datasource", "1.2.3")], "mounts": {}}])
    plugins["a-datasource"] = {"type": "datasource", "enabled": True, "info": {"version": "1.2.3"}}
    monkeypatch.setenv(smoke.PASSWORD_ENV, "from-env")
    assert smoke.main(["--base-url", base, "--user", "ops", "--deadline", "5"]) == 0
    want = "Basic " + base64.b64encode(b"ops:from-env").decode()
    assert seen_auth and set(seen_auth[1:]) == {want}, seen_auth
    with pytest.raises(SystemExit) as exc:
        smoke.main(["--base-url", base, "--password", "x"])
    assert exc.value.code == 2


def test_a_grafana_that_never_comes_up_fails(monkeypatch) -> None:
    monkeypatch.setattr(smoke, "targets", lambda: [
        {"file": "k8s/x.yaml", "image": "grafana/grafana:1", "env": {},
         "pins": [("a-datasource", "1.2.3")], "mounts": {}}])
    # Port 9 (discard) on loopback: nothing answers.
    assert smoke.main(["--base-url", "http://127.0.0.1:9", "--deadline", "1"]) == 1


# ── what else Grafana has, and what it provisioned ───────────────────


@pytest.fixture()
def answers(monkeypatch):
    """Grafana's answers by path; anything else is a 404."""
    table: dict[str, object] = {}

    def get(url, auth=None, timeout=5):
        path = url.removeprefix("http://g")
        return (200, json.dumps(table[path]).encode()) if path in table else (404, b"{}")

    monkeypatch.setattr(smoke, "_get", get)
    _fake_clock(monkeypatch)
    return table


def _plugins(**versions: str) -> list[dict]:
    return [{"id": i.replace("_", "-"), "info": {"version": v}} for i, v in versions.items()]


def _nothing_else(disabled: str = "") -> list[str]:
    target = {"env": {smoke.DISABLE_ENV: disabled}, "pins": [("a-datasource", "1.2.3")]}
    return smoke.check_nothing_else("http://g", {"prometheus": "13.3.2", "loki": "13.2.6"},
                                    target, ("u", "p"))


def test_the_images_plugins_and_the_pins_are_all_there_is(answers) -> None:
    answers["/api/plugins?core=0"] = _plugins(prometheus="13.3.2", loki="13.2.6", a_datasource="1.2.3")
    assert _nothing_else() == []
    answers["/api/plugins?core=0"] = _plugins(prometheus="13.3.2", a_datasource="1.2.3")
    assert _nothing_else("x-app, loki") == [], "a disabled bundled plugin is not expected"


@pytest.mark.parametrize("got, says", [
    (_plugins(prometheus="13.3.2", loki="13.2.6", a_datasource="1.2.3", new_app="1.0.0"),
     "new-app 1.0.0: installed, but neither pinned"),
    (_plugins(loki="13.2.6", a_datasource="1.2.3"), "prometheus 13.3.2: carried by the image"),
    (_plugins(prometheus="13.4.0", loki="13.2.6", a_datasource="1.2.3"), "Grafana has 13.4.0"),
])
def test_an_extra_a_lost_or_an_updated_plugin_fails(answers, got, says) -> None:
    answers["/api/plugins?core=0"] = got
    [problem] = _nothing_else()
    assert says in problem, problem


def test_no_plugin_list_is_a_problem(answers) -> None:
    assert _nothing_else() == ["GET /api/plugins answered 404"]


_DS = "/etc/grafana/provisioning/datasources/d.yaml"
_DB = "/etc/grafana/provisioning/dashboards/b.json"


def _provisioned(answers, **over) -> list[str]:
    answers.update({
        "/api/plugins": [{"id": i} for i in ("prometheus", "stat", "gauge")],
        "/api/datasources": [{"name": "P", "type": "prometheus"}],
        "/api/dashboards/uid/b": {"dashboard": {"panels": [
            {"type": "stat"}, {"type": "row", "panels": [{"type": "gauge"}]}]}},
    })
    answers.update({k: v for k, v in over.items() if v is not None})
    for k in [k for k, v in over.items() if v is None]:
        del answers[k]
    return smoke.check_provisioned(
        "http://g", {_DS: ("k8s/c.yaml", ""), _DB: ("k8s/c.yaml", '{"uid": "b"}')}, ("u", "p"),
        until=10)


def test_registered_types_pass(answers) -> None:
    assert _provisioned(answers) == []


@pytest.mark.parametrize("over, says", [
    ({"/api/datasources": [{"name": "P", "type": "loki"}]}, "datasource 'P': no plugin 'loki'"),
    ({"/api/datasources": []}, "Grafana has no datasource"),
    ({"/api/plugins": [{"id": "prometheus"}, {"id": "stat"}]}, "panel type(s) ['gauge']"),
    ({"/api/dashboards/uid/b": None}, "not provisioned: GET /api/dashboards/uid/b answered 404"),
    ({"/api/dashboards/uid/b": {"dashboard": {}}}, "Grafana answers no panel"),
])
def test_a_provisioned_type_without_a_plugin_fails(answers, over, says) -> None:
    [problem] = _provisioned(answers, **over)
    assert says in problem, problem


@pytest.mark.parametrize("text, says", [
    ('{"uid": "b",}', "not valid JSON"),
    ('[]', "no `uid`"),
])
def test_an_unreadable_dashboard_is_named(answers, text, says) -> None:
    _provisioned(answers)
    [problem] = smoke.check_provisioned(
        "http://g", {_DS: ("k8s/c.yaml", ""), _DB: ("k8s/c.yaml", text)}, ("u", "p"), until=10)
    assert problem.startswith(_DB) and says in problem, problem


def test_the_mounted_configmaps_are_the_deployed_ones() -> None:
    """Vacuity floor: the repo's Grafana mounts datasources and dashboards."""
    [t] = smoke.targets()
    names = {path.removeprefix(smoke.CONFIG_ROOT + "provisioning/") for path in t["mounts"]}
    assert {"datasources/datasources.yaml", "dashboards/mariadb-overview.json"} <= names, names


def test_a_mount_that_cannot_be_read_is_refused() -> None:
    pod = {"volumes": [{"name": "v", "configMap": {"name": "c"}}, {"name": "s", "secret": {}}]}
    cms = {("m", "c"): ("k8s/c.yaml", {"a.yaml": "A", "b.yaml": "B"})}

    def mounts(**mount):
        return smoke._config_mounts({"volumeMounts": [mount]}, pod, "m", cms, "k8s/d.yaml")

    assert mounts(name="v", mountPath="/etc/grafana/p/x.yaml", subPath="a.yaml") == {
        "/etc/grafana/p/x.yaml": ("k8s/c.yaml", "A")}
    assert mounts(name="v", mountPath="/etc/grafana/p") == {
        "/etc/grafana/p/a.yaml": ("k8s/c.yaml", "A"), "/etc/grafana/p/b.yaml": ("k8s/c.yaml", "B")}
    assert mounts(name="s", mountPath="/tmp") == {}
    with pytest.raises(ValueError, match="not a whole ConfigMap"):
        mounts(name="s", mountPath="/etc/grafana/p")
    with pytest.raises(ValueError, match="does not have"):
        mounts(name="v", mountPath="/etc/grafana/p/x.yaml", subPath="gone.yaml")


def test_the_images_plugin_list_is_read_from_concatenated_json(monkeypatch) -> None:
    text = '{"id": "a", "info": {"version": "1"}}\n{"id": "b",\n"info": {"version": "2"}}'
    monkeypatch.setattr(smoke, "_docker", lambda *a, **k: text)
    assert smoke.bundled_plugins("g:1") == {"a": "1", "b": "2"}


# ── the docker path, without docker ───────────────────────────────


def test_log_excerpt_keeps_plugin_lines() -> None:
    out = smoke.pick_log_lines(["logger=server starting", "logger=plugin.installer error=x",
                                "Error: ✗ plugin.grafanaVersionNotCompatible"])
    assert "starting" not in out and "plugin.installer" in out and out.count("\n") == 2, out


def test_log_excerpt_without_plugin_lines_is_the_whole_tail() -> None:
    """Blind review F3: a Grafana that dies for another reason must not print nothing."""
    out = smoke.pick_log_lines(["mkdir /var/lib/grafana: permission denied", "exit"])
    assert "permission denied" in out and "exit" in out, out


def test_a_grafana_gone_before_its_port_is_read_still_shows_its_log(monkeypatch) -> None:
    """Blind review F2: `docker port` failing (container already exited) must
    still end in a problem carrying the log, not a traceback."""
    calls = []

    def fake_docker(*args, check=True):
        calls.append(args[0])
        if args[0] == "run":
            return "cid"
        if args[0] == "port":
            raise RuntimeError("docker port cid 3000/tcp: rc 1: no public port")
        if args[0] == "inspect":
            return "false"
        return ""

    monkeypatch.setattr(smoke, "_docker", fake_docker)
    monkeypatch.setattr(smoke, "_log_tail", lambda cid: "plugin lines of its log:\nincompatible")
    [problem] = smoke.run_in_docker({"env": {}, "image": "g:1", "pins": [], "mounts": {}}, 1)
    assert "exited: True" in problem and "incompatible" in problem, problem
    assert calls[-1] == "rm", calls


# ── when it runs ─────────────────────────────────────────────────────


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                   timeout=60)


def test_only_a_target_or_the_smoke_itself_makes_it_relevant() -> None:
    found = [{"file": "k8s/mon/grafana.yaml",
              "mounts": {"/etc/grafana/provisioning/x.yaml": ("k8s/mon/cm.yaml", "")}}]
    assert smoke.relevant(found, {"README.md", "k8s/other.yaml"}) == []
    assert smoke.relevant(found, {"README.md", "k8s/mon/grafana.yaml"}) == ["k8s/mon/grafana.yaml"]
    assert smoke.relevant(found, {"k8s/mon/cm.yaml"}) == ["k8s/mon/cm.yaml"]
    for own in smoke.SELF_FILES:
        assert smoke.relevant(found, {own}) == [own]


def test_self_files_are_the_smokes_own_files() -> None:
    for own in smoke.SELF_FILES:
        assert (ROOT / own).is_file(), own
    assert SCRIPT in smoke.SELF_FILES


def test_changed_files_reads_the_diff(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
         "--allow-empty", "-m", "base")
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "c")
    assert smoke.changed_files("HEAD^1", tmp_path) == {"a.txt"}


def test_an_unrelated_pr_ends_without_contacting_grafana(monkeypatch, capsys) -> None:
    monkeypatch.setattr(smoke, "changed_files", lambda since: {"README.md"})

    def boom(*a, **k):
        raise AssertionError("Grafana was contacted for an unrelated PR")

    monkeypatch.setattr(smoke, "run_in_docker", boom)
    monkeypatch.setattr(smoke, "check_plugins", boom)
    assert smoke.main(["--changed-since", "HEAD^1"]) == 0
    assert "nothing to check" in capsys.readouterr().out


def test_a_pin_bump_goes_on_to_grafana(monkeypatch) -> None:
    [t] = smoke.targets()
    monkeypatch.setattr(smoke, "changed_files", lambda since: {t["file"]})
    called = []
    monkeypatch.setattr(smoke, "run_in_docker", lambda target, d: called.append(target) or [])
    assert smoke.main(["--changed-since", "HEAD^1"]) == 0
    assert called == [t]


def test_the_pre_check_is_a_superset_of_relevant() -> None:
    """maybe_relevant() must never drop a file relevant() keeps: if it did, the
    workflow would skip a smoke `--changed-since` would have run (#5052)."""
    found = smoke.targets()
    files = {t["file"] for t in found} | {src for t in found for src, _ in t["mounts"].values()}
    assert files, "vacuous: no target in the repo"
    changed = files | set(smoke.SELF_FILES) | {"README.md", "k8s/README.md",
                                                "docs/k8s/x.yaml", "k8s"}
    assert set(smoke.relevant(found, changed)) <= set(smoke.maybe_relevant(changed))
    # The counterpart: nothing outside TARGET_DIR/**/TARGET_GLOB ∪ SELF_FILES.
    assert smoke.maybe_relevant({"README.md", "k8s/README.md", "docs/k8s/x.yaml", "k8s"}) == []


def test_the_pre_check_needs_no_manifest_reader(monkeypatch, capsys) -> None:
    def boom(*a, **k):
        raise AssertionError("the pre-check read a manifest")

    monkeypatch.setattr(smoke, "targets", boom)
    monkeypatch.setattr(smoke, "changed_files", lambda since: {"README.md"})
    assert smoke.main(["--may-need-run-since", "HEAD^1"]) == 0
    assert capsys.readouterr().out == "run=false\n"
    monkeypatch.setattr(smoke, "changed_files", lambda since: {"k8s/a/b.yml"})
    assert smoke.main(["--may-need-run-since", "HEAD^1"]) == 0
    assert capsys.readouterr().out == "run=true\n"


# ── the workflow ─────────────────────────────────────────────────────


def _workflow() -> dict:
    return load_workflow(WORKFLOW)


def test_the_workflow_starts_on_every_pr() -> None:
    """No `paths`: what counts is decided by the script from the diff, so a new
    plugin-pinning manifest needs no edit here."""
    wf = _workflow()
    on = wf.get("on", wf.get(True))
    assert "pull_request" in on
    assert not (on["pull_request"] or {}).get("paths"), on


def test_the_workflow_runs_the_script_against_the_base_tip() -> None:
    wf = _workflow()
    [job] = wf["jobs"].values()
    checkout = [s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")]
    assert checkout and checkout[0]["with"]["fetch-depth"] == 2, checkout
    runs = "\n".join(s.get("run", "") for s in job["steps"])
    assert f"{SCRIPT} --changed-since HEAD^1" in runs, runs
    assert f"{SCRIPT} --may-need-run-since HEAD^1" in runs, runs


def test_the_go_setup_is_skipped_only_by_the_pre_check() -> None:
    """Go and the smoke run on every dispatch, and on a PR exactly when the
    pre-check said run=true (#5052)."""
    [job] = _workflow()["jobs"].values()
    cond = "github.event_name != 'pull_request' || steps.pre.outputs.run == 'true'"
    go = [s for s in job["steps"] if s.get("uses") == "./.github/actions/go-build-cache"]
    smoke_step = [s for s in job["steps"] if "--changed-since" in s.get("run", "")]
    assert go and smoke_step
    assert go[0].get("if") == cond and smoke_step[0].get("if") == cond
