#!/usr/bin/env python3
"""Start the Grafana the k8s manifests pin, with the plugins they pin, and ask
it whether each plugin is installed at that version (#4874).

Why Grafana and not a compatibility table: a plugin version declares the
Grafana versions it runs on (`grafanaDependency` in its plugin.json), and
grafana.com answers each version's `isCompatible` for the `grafana-version`
header the installer sends. Grafana 12.4.16 refuses to install a pinned
version grafana.com marks incompatible, and with `GF_PLUGINS_PREINSTALL_SYNC`
it then refuses to start. Measured 2026-12-16 with the 12.4.16 linux-amd64
release:

  * grafana-assistant-app@2.2.1 (>=13.1.0-0; no version of it is compatible)
    -> `[plugin.grafanaVersionNotCompatible]`, server exits;
  * consensys-asko11y-app@0.3.30 (>=13.0.0; 0.2.x is compatible)
    -> `[plugin.versionNotFound]`, server exits;
  * victoriametrics-logs-datasource@0.34.0 (>=10.4.0) -> installed, enabled.

So this script writes no rule of its own: a plugin bump (Renovate's
`grafana plugins` group) or a Grafana bump that leaves the pair incompatible
fails here because Grafana itself says no. Inputs are read from the same
manifests that deploy them, so there is no second copy of either pin.

Every Grafana container under k8s/** that sets GF_PLUGINS_PREINSTALL[_SYNC]
is started, with its plugin env (PASSED_ENVS) as written and the ConfigMaps
its pod mounts under /etc/grafana. Other env (credentials, datasource
passwords) is not copied. Then Grafana is asked three things:

  * each pinned plugin is installed at its version;
  * nothing else is: its non-core plugins are the ones the image carries, at
    the image's versions, plus the pins. A Grafana release that installs one
    more plugin by default (13.4 added two), or that updates the ones it
    carries, fails here without this repo having to know its list;
  * every datasource it provisioned, and every panel of every dashboard it
    provisioned, is of a type it has. Since Grafana 13 `prometheus` is a
    plugin like any other, so it can go missing.

The container also gets GF_PLUGINS_PREINSTALL_ASYNC=false: Grafana's own
defaults are otherwise installed in the background after /api/health answers,
with no sign of when that is over. This way all installs end before it serves.

When it runs: every pull request starts the job, and the job asks
`--changed-since` first. Only a PR whose diff touches a manifest this script
would start (both Renovate groups do: the plugin pin and the grafana/grafana
image) or the smoke itself goes on to Grafana and grafana.com; any other PR
ends here with rc 0 and never depends on grafana.com. The set is this
script's own discovery, so a new plugin-pinning manifest is covered without
a second list to keep in step (a workflow `paths` filter would be one).

The workflow asks `--may-need-run-since` before even that: whether the diff
touches any file that could be a target (TARGET_DIR/**/TARGET_GLOB, the same
glob discovery walks) or the smoke. It reads no manifest, so a PR that touches
none of them skips the Go setup that discovery's da-crdecode needs.

Usage:
  python3 scripts/ops/grafana_plugin_smoke.py            # docker run each
  python3 scripts/ops/grafana_plugin_smoke.py --changed-since HEAD^1
      # the same, only if HEAD^1..HEAD touches a target or the smoke itself
  python3 scripts/ops/grafana_plugin_smoke.py --base-url http://127.0.0.1:3000
      # check a Grafana already started with the manifest's plugin env and
      # ConfigMaps; not whether anything else is installed, which needs the
      # image and the setting above
      # (user admin unless --user; password from $GRAFANA_SMOKE_PASSWORD,
      # admin if unset: never on the command line, where ps shows it)

Exit: 0 all of the above holds; 1 Grafana did not come up, or one of them does
not hold; 2 usage, or no Grafana in
k8s/** pins a plugin (nothing would be checked).
Needs network to grafana.com (the install itself), and docker unless
--base-url is given.
"""
from __future__ import annotations

import argparse
import base64
import fnmatch
import http.client
import importlib.util
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[2]
# #3579: the one exit (_lib_exitcodes.run) lives in scripts/tools/; appended,
# so it shadows nothing.
sys.path.append(str(REPO / "scripts" / "tools"))

from _lib_compat import workflow_command  # noqa: E402  (#4626: escapes the data)
# The smoke's own files: a change to either is a change to what is checked.
SELF_FILES = ("scripts/ops/grafana_plugin_smoke.py",
              ".github/workflows/grafana-plugin-smoke.yaml")
# Where targets() looks: every file under TARGET_DIR whose name matches
# TARGET_GLOB. maybe_relevant() reads the same two, so the cheap pre-check and
# the discovery cannot disagree about which files could be a target.
TARGET_DIR = "k8s"
TARGET_GLOB = "*.y*ml"
PREINSTALL_ENVS = ("GF_PLUGINS_PREINSTALL", "GF_PLUGINS_PREINSTALL_SYNC")
DISABLE_ENV = "GF_PLUGINS_DISABLE_PLUGINS"
PASSED_ENVS = PREINSTALL_ENVS + (DISABLE_ENV, "GF_PLUGINS_PREINSTALL_AUTO_UPDATE")
CONFIG_ROOT = "/etc/grafana/"
DASHBOARD_DIR = CONFIG_ROOT + "provisioning/dashboards/"
_GRAFANA_REPO = re.compile(r"(?:^|/)grafana/grafana(?:-oss|-enterprise)?$")
_PIN = re.compile(r"^([a-z0-9][a-z0-9-]*)@([0-9]+\.[0-9]+\.[0-9]+)$")
ADMIN = ("admin", "smoke-admin-password")


def _containers(node):
    """(container, the pod spec it is in) for every container under node."""
    if isinstance(node, dict):
        for key in ("containers", "initContainers"):
            for c in node.get(key) or []:
                if isinstance(c, dict):
                    yield c, node
        for v in node.values():
            yield from _containers(v)
    elif isinstance(node, list):
        for v in node:
            yield from _containers(v)


def _namespaced_name(doc) -> tuple[str, str]:
    meta = doc.get("metadata") or {}
    return meta.get("namespace") or "default", meta.get("name") or ""


def _config_mounts(container: dict, pod: dict, namespace: str, configmaps: dict,
                   where: str) -> dict[str, tuple[str, str]]:
    """{path in the container: (k8s file, text)} for what the pod mounts under
    CONFIG_ROOT. Raises on a source it cannot read: leaving it out would smoke
    a Grafana with less in it than the deployed one."""
    volumes = {v.get("name"): v for v in pod.get("volumes") or []}
    out = {}
    for m in container.get("volumeMounts") or []:
        path = m.get("mountPath") or ""
        if not (path.rstrip("/") + "/").startswith(CONFIG_ROOT):
            continue
        ref = (volumes.get(m.get("name")) or {}).get("configMap") or {}
        found = configmaps.get((namespace, ref.get("name")))
        if found is None or ref.get("items"):
            raise ValueError(f"{where}: {path} is not a whole ConfigMap found under {TARGET_DIR}/")
        file, data = found
        key = m.get("subPath")
        if key and key not in data:
            raise ValueError(f"{where}: {path} mounts key {key!r}, which {file} does not have")
        if key:
            out[path] = (file, data[key])
        else:
            out.update({f"{path.rstrip('/')}/{k}": (file, text) for k, text in data.items()})
    return out


def _is_grafana(image) -> bool:
    if not isinstance(image, str):
        return False
    repo = image.split("@")[0]
    if ":" in repo.rsplit("/", 1)[-1]:
        repo = repo[:repo.rfind(":")]
    return bool(_GRAFANA_REPO.search(repo))


def _consumer_read():
    """scripts/tools/_lib_consumer_read.py (stdlib only), loaded by file so
    that this script adds nothing to sys.path."""
    name = "_gps_lib_consumer_read"
    if name in sys.modules:
        return sys.modules[name]
    path = REPO / "scripts" / "tools" / "_lib_consumer_read.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"grafana_plugin_smoke: cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def targets(root: Path = REPO) -> list[dict]:
    """Grafana containers under root/k8s that pin plugins:
    {file, image, env (the PASSED_ENVS it sets literally), pins [(id, ver)],
    mounts (_config_mounts)}.
    The manifests are read as kubectl reads them (da-crdecode, ADR-203 §12;
    $DA_CRDECODE_BINARY or .build/da-crdecode): a file it refuses, or no
    da-crdecode, raises ConsumerReadError, never a PyYAML reading."""
    out = []
    paths = sorted((root / TARGET_DIR).rglob(TARGET_GLOB))
    read = _consumer_read().kubernetes_documents_of(paths)
    configmaps = {_namespaced_name(doc): (path.relative_to(root).as_posix(), doc.get("data") or {})
                  for path in paths for doc in read[str(path)]
                  if isinstance(doc, dict) and doc.get("kind") == "ConfigMap"}
    for path in paths:
        for doc in read[str(path)]:
            for c, pod in _containers(doc):
                if not _is_grafana(c.get("image")):
                    continue
                env = {e["name"]: e["value"] for e in c.get("env") or []
                       if isinstance(e, dict) and e.get("name") in PASSED_ENVS
                       and isinstance(e.get("value"), str)}
                pins = []
                for name in PREINSTALL_ENVS:
                    for entry in filter(None, (s.strip() for s in env.get(name, "").split(","))):
                        m = _PIN.match(entry)
                        if not m:
                            raise ValueError(f"{path.relative_to(root)}: {name} entry "
                                             f"{entry!r} is not <id>@<X.Y.Z>")
                        pins.append((m.group(1), m.group(2)))
                if pins:
                    file = path.relative_to(root).as_posix()
                    out.append({"file": file, "image": c["image"], "env": env, "pins": pins,
                                "mounts": _config_mounts(c, pod, _namespaced_name(doc)[0],
                                                         configmaps, file)})
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Grafana's API answers in place. urllib's default handler would carry
    the Basic `Authorization` header to wherever a redirect points, another
    origin included; here a 3xx is an answer, not an instruction."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener_for(url: str) -> urllib.request.OpenerDirector:
    """No redirects either way; and a loopback URL is reached directly, never
    through a proxy from the environment: the clear-text exception for
    loopback only holds if the request really stays on this host."""
    proxies = {} if _is_loopback(url) else None
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies), _NoRedirect)


LABEL = "da.grafana-plugin-smoke=1"
# The --base-url password: read from the environment, never from argv,
# which other users and process collectors on the host can read.
PASSWORD_ENV = "GRAFANA_SMOKE_PASSWORD"
RETRY_S = 2.0


def _get(url: str, auth: tuple[str, str] | None = None, timeout: float = 5) -> tuple[int, bytes]:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"not an http(s) URL: {url!r}")
    req = urllib.request.Request(url)
    if auth:
        token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    try:
        with _opener_for(url).open(req, timeout=timeout) as resp:  # nosec B310  # http(s) only, checked above
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        # HTTPException (e.g. IncompleteRead, RemoteDisconnected's base) is not an
        # OSError; a Grafana restarting mid-response must read as "no answer".
        return 0, b""


def _check_one(base_url: str, plugin_id: str, want: str,
               auth: tuple[str, str]) -> tuple[str | None, bool]:
    """(problem or None, whether the plugin is simply not there yet)."""
    status, body = _get(f"{base_url}/api/plugins/{plugin_id}/settings", auth)
    if 300 <= status < 400:
        return (f"{plugin_id}: GET /api/plugins/{plugin_id}/settings answered a redirect "
                f"({status}); not followed, the credentials stay with --base-url"), False
    if status != 200:
        return (f"{plugin_id}: not installed (GET /api/plugins/{plugin_id}"
                f"/settings answered {status})"), status == 404
    try:
        info = json.loads(body)
    except ValueError:
        return (f"{plugin_id}: GET /api/plugins/{plugin_id}/settings answered 200 "
                f"with a body that is not JSON: {body[:200]!r}"), False
    if not isinstance(info, dict):
        return (f"{plugin_id}: GET /api/plugins/{plugin_id}/settings answered 200 "
                f"with JSON that is not an object: {body[:200]!r}"), False
    got = (info.get("info") or {}).get("version")
    if got != want:
        return f"{plugin_id}: installed {got!r}, the manifest pins {want!r}", False
    if not info.get("enabled", False) and info.get("type") == "app":
        return f"{plugin_id}: installed {got} but not enabled", False
    print(f"  ok: {plugin_id} {got}")
    return None, False


def check_plugins(base_url: str, pins: list[tuple[str, str]],
                  auth: tuple[str, str], until: float | None = None) -> list[str]:
    """Problems found asking a running Grafana about each pinned plugin.

    With `until` (a time.monotonic() value), a plugin Grafana does not know
    yet is asked again until then: `GF_PLUGINS_PREINSTALL` installs in the
    background, after /api/health already answers 200. Any other answer is
    final at once."""
    problems: list[str] = []
    pending = list(pins)
    while pending:
        retry = []
        for plugin_id, want in pending:
            problem, absent = _check_one(base_url, plugin_id, want, auth)
            if problem is None:
                continue
            if absent and until is not None and time.monotonic() < until:
                retry.append(((plugin_id, want), problem))
            else:
                problems.append(problem)
        if not retry:
            break
        time.sleep(max(0.0, min(RETRY_S, until - time.monotonic())))
        if time.monotonic() >= until:
            # The deadline bounds the answer, not only the asking: a plugin
            # that shows up after it does not count.
            problems.extend(problem for _, problem in retry)
            break
        pending = [pin for pin, _ in retry]
    return problems


def _get_json(url: str, auth: tuple[str, str], kind: type) -> tuple[object, str | None]:
    """(the parsed answer, None) or (None, what was wrong with it)."""
    status, body = _get(url, auth)
    path = urllib.parse.urlsplit(url).path
    if status != 200:
        return None, f"GET {path} answered {status}"
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, kind):
        return None, f"GET {path} answered 200, not with a JSON {kind.__name__}: {body[:200]!r}"
    return data, None


def check_nothing_else(base_url: str, bundled: dict[str, str], target: dict,
                       auth: tuple[str, str]) -> list[str]:
    """Problems if Grafana's non-core plugins are not exactly the image's own
    (`bundled`, id -> version) less the disabled ones, plus the pins."""
    data, problem = _get_json(f"{base_url}/api/plugins?core=0", auth, list)
    if problem:
        return [problem]
    disabled = {p.strip() for p in target["env"].get(DISABLE_ENV, "").split(",")}
    want = {**{i: v for i, v in bundled.items() if i not in disabled}, **dict(target["pins"])}
    got = {p["id"]: (p.get("info") or {}).get("version") for p in data}
    problems = [f"{i} {got[i]}: installed, but neither pinned nor carried by the image; "
                f"add it to {DISABLE_ENV}, or pin it" for i in sorted(got.keys() - want.keys())]
    problems += [f"{i} {want[i]}: carried by the image or pinned, but Grafana does not have it"
                 for i in sorted(want.keys() - got.keys())]
    problems += [f"{i}: Grafana has {got[i]}, the image or the pin says {want[i]}"
                 for i in sorted(got.keys() & want.keys()) if got[i] != want[i]]
    if not problems:
        print(f"  ok: {len(got)} non-core plugins, all pinned or carried by the image")
    return problems


def _panel_types(panels) -> set[str]:
    """Types of all panels, those inside collapsed rows included; a row itself
    is not a plugin."""
    out: set[str] = set()
    for p in panels or []:
        if p.get("type") and p["type"] != "row":
            out.add(p["type"])
        out |= _panel_types(p.get("panels"))
    return out


def check_provisioned(base_url: str, mounts: dict, auth: tuple[str, str],
                      until: float) -> list[str]:
    """Problems with what Grafana made of the mounted provisioning files."""
    plugins, problem = _get_json(f"{base_url}/api/plugins", auth, list)
    if problem:
        return [problem]
    known = {p["id"] for p in plugins}
    problems = []
    if any(path.startswith(CONFIG_ROOT + "provisioning/datasources/") for path in mounts):
        sources, problem = _get_json(f"{base_url}/api/datasources", auth, list)
        if problem or not sources:
            problems.append(problem or "a datasource file is mounted, but Grafana has no datasource")
        for d in sources or []:
            if d["type"] not in known:
                problems.append(f"datasource {d['name']!r}: no plugin {d['type']!r}")
            else:
                print(f"  ok: datasource {d['name']} ({d['type']})")
    for path, (_, text) in sorted(mounts.items()):
        if not (path.startswith(DASHBOARD_DIR) and path.endswith(".json")):
            continue
        try:
            dashboard = json.loads(text)
        except ValueError as exc:
            problems.append(f"{path}: not valid JSON: {exc}")
            continue
        uid = dashboard.get("uid") if isinstance(dashboard, dict) else None
        if not uid:
            problems.append(f"{path}: no `uid`, so Grafana cannot be asked about it")
            continue
        # Dashboards are read after /api/health already answers.
        url = f"{base_url}/api/dashboards/uid/{urllib.parse.quote(uid, safe='')}"
        data, problem = _get_json(url, auth, dict)
        while problem and time.monotonic() < until:
            time.sleep(RETRY_S)
            data, problem = _get_json(url, auth, dict)
        if problem:
            problems.append(f"{path}: not provisioned: {problem}")
            continue
        types = _panel_types((data.get("dashboard") or {}).get("panels"))
        if not types:
            problems.append(f"dashboard {uid}: Grafana answers no panel")
        elif types - known:
            problems.append(f"dashboard {uid}: no plugin for panel type(s) {sorted(types - known)}")
        else:
            print(f"  ok: dashboard {uid} ({', '.join(sorted(types))})")
    return problems


def _is_loopback(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def wait_healthy(base_url: str, deadline_s: float, alive=lambda: True) -> bool:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if _get(f"{base_url}/api/health")[0] == 200:
            return True
        if not alive():
            return False
        time.sleep(2)
    return False


def _docker(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["docker", *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=600)
    if check and proc.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args)}: rc {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def bundled_plugins(image: str) -> dict[str, str]:
    """{id: version} of the plugins the image carries outside its binary, read
    from a container that never starts Grafana (which may change them)."""
    text = _docker("run", "--rm", "--label", LABEL, "--entrypoint", "sh", image, "-c",
                   'for f in "$GF_PATHS_HOME"/data/plugins-bundled/*/plugin.json; do '
                   '[ ! -f "$f" ] || cat "$f"; done')
    out, decoder = {}, json.JSONDecoder()
    while text := text.lstrip():
        doc, end = decoder.raw_decode(text)
        out[doc["id"]] = doc["info"]["version"]
        text = text[end:]
    return out


def run_in_docker(target: dict, deadline_s: float) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="grafana-smoke-") as tmp:
        volumes = []
        for n, (path, (_, text)) in enumerate(sorted(target["mounts"].items())):
            src = Path(tmp) / str(n)
            src.write_text(text, encoding="utf-8", newline="\n")
            src.chmod(0o644)  # read by the image's user, not ours
            volumes += ["-v", f"{src}:{path}:ro"]
        return _run_in_docker(target, deadline_s, volumes)


def _run_in_docker(target: dict, deadline_s: float, volumes: list[str]) -> list[str]:
    envs = []
    for k, v in {**target["env"], "GF_PLUGINS_PREINSTALL_ASYNC": "false",
                 "GF_SECURITY_ADMIN_PASSWORD": ADMIN[1]}.items():
        envs += ["-e", f"{k}={v}"]
    end = time.monotonic() + deadline_s
    # The label finds what an interrupted run left: docker ps -a --filter label=…
    cid = _docker("run", "-d", "--label", LABEL, "-p", "127.0.0.1::3000", *envs,
                  *volumes, target["image"])
    try:
        def alive() -> bool:
            return _docker("inspect", "-f", "{{.State.Running}}", cid, check=False) == "true"

        try:
            port = _docker("port", cid, "3000/tcp").splitlines()[0].rsplit(":", 1)[1]
        except (RuntimeError, IndexError) as exc:
            # A Grafana that refuses an incompatible plugin can exit before the
            # port is published; the reason is in its log, not in this error.
            return [f"could not read Grafana's published port ({exc}); "
                    f"exited: {not alive()}\n{_log_tail(cid)}"]
        base = f"http://127.0.0.1:{port}"
        if not wait_healthy(base, deadline_s, alive):
            return [f"Grafana did not become healthy within {deadline_s:.0f}s "
                    f"(exited: {not alive()})\n{_log_tail(cid)}"]
        return (check_plugins(base, target["pins"], ADMIN, until=end)
                + check_nothing_else(base, bundled_plugins(target["image"]), target, ADMIN)
                + check_provisioned(base, target["mounts"], ADMIN, until=end))
    finally:
        try:
            _docker("rm", "-f", cid)
        except RuntimeError as exc:
            workflow_command("warning", f"Grafana container {cid} was not removed ({exc}); "
                             f"find leftovers with docker ps -a --filter label={LABEL}",
                             file=sys.stderr)


def _log_tail(cid: str) -> str:
    logs = subprocess.run(["docker", "logs", "--tail", "40", cid], capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    return pick_log_lines((logs.stdout + logs.stderr).splitlines())


def pick_log_lines(lines: list[str]) -> str:
    """The plugin lines of Grafana's log tail, or the whole tail if none mention one.

    A Grafana that dies for a reason unrelated to plugins (permissions, database)
    must not come out as an empty excerpt.
    """
    hits = [line for line in lines if "plugin" in line.lower() or line.startswith("Error")]
    if hits:
        return "plugin lines of its log:\n" + "\n".join(hits)
    return "last lines of its log:\n" + "\n".join(lines)


def changed_files(since: str, root: Path = REPO) -> set[str]:
    proc = subprocess.run(["git", "-C", str(root), "diff", "--name-only", since, "HEAD"],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"git diff --name-only {since} HEAD: rc {proc.returncode}: "
                           f"{proc.stderr.strip()}")
    return set(proc.stdout.split())


def relevant(found: list[dict], changed: set[str]) -> list[str]:
    """The changed files that make this smoke worth running."""
    sources = {src for t in found for src, _ in t["mounts"].values()}
    return sorted(changed & ({t["file"] for t in found} | sources | set(SELF_FILES)))


def maybe_relevant(changed: set[str]) -> list[str]:
    """The changed files that COULD make it worth running, without reading any
    manifest: every target is a TARGET_DIR/**/TARGET_GLOB file, so a diff with
    none of those and no SELF_FILES cannot be relevant(). A superset of
    relevant()'s answer, needing neither da-crdecode nor go (#5052: the
    workflow skips its Go setup when this is empty)."""
    def could_be_target(path: str) -> bool:
        p = PurePosixPath(path)
        return (len(p.parts) > 1 and p.parts[0] == TARGET_DIR
                and fnmatch.fnmatchcase(p.name, TARGET_GLOB))
    return sorted(f for f in changed if f in SELF_FILES or could_be_target(f))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", help="check this running Grafana instead of starting one")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--deadline", type=float, default=240,
                    help="seconds for /api/health, then for a pinned plugin Grafana "
                         "is still installing (default 240, one budget for both)")
    ap.add_argument("--changed-since", metavar="REF",
                    help="run only if `git diff REF HEAD` touches a target or the smoke")
    ap.add_argument("--may-need-run-since", metavar="REF",
                    help="print `run=true|false`: whether `git diff REF HEAD` touches a file "
                         "that could be a target or the smoke; reads no manifest, needs no "
                         "da-crdecode (a GITHUB_OUTPUT line for skipping the setup)")
    args = ap.parse_args(argv)

    if args.may_need_run_since:
        why = maybe_relevant(changed_files(args.may_need_run_since))
        print(f"run={'true' if why else 'false'}")
        print(f"could matter since {args.may_need_run_since}: {', '.join(why) or 'nothing'}",
              file=sys.stderr)
        return 0

    try:
        found = targets()
    except _consumer_read().ConsumerReadError as exc:
        workflow_command("error", f"cannot read k8s/ the way kubectl does: {exc}", file=sys.stderr)
        for line in exc.stderr_lines:
            print(f"  {line}", file=sys.stderr)
        return 2
    if not found:
        workflow_command("error", "no Grafana under k8s/ pins a plugin "
                         "(GF_PLUGINS_PREINSTALL[_SYNC]); nothing to check", file=sys.stderr)
        return 2
    if args.changed_since:
        why = relevant(found, changed_files(args.changed_since))
        if not why:
            print(f"no Grafana manifest or ConfigMap of it, and no smoke file, changed since "
                  f"{args.changed_since}; nothing to check")
            return 0
        print(f"changed since {args.changed_since}: {', '.join(why)}")
    if (args.base_url and urllib.parse.urlsplit(args.base_url).scheme == "http"
            and not _is_loopback(args.base_url)):
        workflow_command("error", f"--base-url {args.base_url} would send the Grafana credentials "
                         "in clear text: use https, or a loopback address (port-forward)",
                         file=sys.stderr)
        return 2
    if args.base_url and len(found) != 1:
        workflow_command("error", f"--base-url checks one Grafana; k8s/ has {len(found)}",
                         file=sys.stderr)
        return 2

    failed = False
    for t in found:
        pins = ", ".join(f"{i}@{v}" for i, v in t["pins"])
        print(f"== {t['file']}: {t['image']} with {pins}")
        if args.base_url:
            base = args.base_url.rstrip("/")
            end = time.monotonic() + args.deadline
            auth = (args.user, os.environ.get(PASSWORD_ENV, "admin"))
            if wait_healthy(base, args.deadline):
                problems = check_plugins(base, t["pins"], auth, until=end)
                if t["mounts"]:
                    problems += check_provisioned(base, t["mounts"], auth, until=end)
            else:
                problems = [f"{base}/api/health did not answer 200 within {args.deadline:.0f}s"]
        else:
            problems = run_in_docker(t, args.deadline)
        for p in problems:
            workflow_command("error", f"{t['file']}: {p}", file=sys.stderr)
        failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
