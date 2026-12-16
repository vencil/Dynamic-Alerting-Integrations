"""test_trylocal_socket_topology_parity.py — try-local ↔ tenant-api chart: the Unix sockets (#1011)

tenant-api reaches its sidecars, and oauth2-proxy reaches tenant-api, only
over Unix sockets in a shared directory (ADR-027 §2, §5; ADR-036 §3). The
chart and try-local/docker-compose.yaml each build that topology by hand, so
this test parses both — the `helm template` render and the compose file
(with the oauth2-proxy config each one mounts) — into one model per socket
and asserts the two models are equal. Nothing in the expected value is
written here: the chart is the reference, read from its render.

Per socket path, the model holds:

  * which container serves it and which ones dial it — read from where each
    one is told the path (the key tables below say which keys serve and which
    dial; a `.sock` value under a key in neither table fails the test, so a
    new socket has to be classified before it can drift);
  * every container that mounts the socket's directory, and whether its
    mount is read-only (the mount is the boundary: the services admit any
    peer of their own uid, and the human socket is protected by file mode);
  * whether the directory is in memory (emptyDir medium Memory / tmpfs);
  * whether the server and every client run as one uid. The uid NUMBERS
    differ on purpose (the chart's pod uid, try-local's 10001), so only the
    relation is compared. try-local must say `user:` on every socket service:
    an image's USER is not read here.

Not compared, on purpose: the Service name, namespace, port and the compose
network aliases. tenant-api's API is served only on the socket, the chart's
Service port 8080 is the probe port while try-local's :8080 is oauth2-proxy,
and the aliases exist only for the pinned portal image (see the comment on
them in docker-compose.yaml) — there is no shared contract to hold.

Helm-gated like its siblings; CI installs helm via setup-helm.
"""
from __future__ import annotations

import posixpath
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _helm_gate import helm_required
from _render_baseline import baseline_args

_REPO_ROOT = Path(__file__).resolve().parents[2]
# ⛔ One literal path string per chart (verify_diff.py text_map, #1313).
_CHART = _REPO_ROOT / "helm/tenant-api"
_COMPOSE = _REPO_ROOT / "try-local" / "docker-compose.yaml"

_HAS_HELM = shutil.which("helm") is not None
_needs_helm = pytest.mark.skipif(not _HAS_HELM, reason="helm CLI not on PATH")
_REQUIRE_HELM = helm_required()  # tests/_helm_gate.py: CI or a remote session

#: Where a container is told a socket path, by role. `--socket` is a flag (Go's
#: and argparse's spellings alike: `-socket=<path>`, `--socket <path>` — every
#: flag is keyed as `--<name>`); UPSTREAM is a `unix://` upstream in the oauth2-proxy
#: config named by `--alpha-config=`; every other key is an environment variable.
UPSTREAM = "oauth2-proxy unix:// upstream"
SERVES = frozenset({"TA_HUMAN_SOCKET", "PREVIEW_SOCKET", "--socket"})
DIALS = frozenset({"TA_GENERATOR_SOCKET", "TA_RECIPE_PREVIEW_SOCKET", UPSTREAM})


# ── one container, either side ───────────────────────────────────────────────
class Unit:
    """A container (chart) or a service (compose), reduced to what matters here."""

    def __init__(self, name: str, env: dict[str, str], argv: list[str],
                 mounts: list[tuple[str, str, bool]], uid: str | None,
                 read_mounted) -> None:
        self.name = name
        self.env = env
        self.argv = argv
        self.mounts = mounts  # (volume, mount path, read-only)
        self.uid = uid
        self._read_mounted = read_mounted  # mount-relative file reader

    def declarations(self) -> list[tuple[str, str]]:
        """(key, socket path) for every socket this unit is told about."""
        found = [(k, v) for k, v in self.env.items() if v.endswith(".sock")]
        # Every argv token that is a socket path is accounted for: as a
        # `-name=path` flag, as the value after a `-name` flag, or the test
        # fails — a flag overrides the environment, so an unread one could
        # point the process elsewhere while the env still matches.
        for i, a in enumerate(self.argv):
            if not a.endswith(".sock"):
                continue
            if a.startswith("-") and "=" in a:
                flag, value = a.split("=", 1)
                found.append(("--" + flag.lstrip("-"), value))
            elif i and self.argv[i - 1].startswith("-") and "=" not in self.argv[i - 1]:
                found.append(("--" + self.argv[i - 1].lstrip("-"), a))
            else:
                raise AssertionError(f"{self.name}: argv token {a!r} is a socket path "
                                     "under no flag this test can read")
        for a in self.argv:
            if a.startswith("--alpha-config="):
                cfg = yaml.safe_load(self._read_mounted(self, a.split("=", 1)[1]))
                for up in (cfg.get("upstreamConfig") or {}).get("upstreams") or []:
                    uri = up.get("uri", "")
                    if uri.startswith("unix://"):
                        found.append((UPSTREAM, uri[len("unix://"):]))
        return found

    def mount_of(self, directory: str) -> tuple[str, str, bool] | None:
        hits = [m for m in self.mounts if m[1].rstrip("/") == directory]
        assert len(hits) <= 1, f"{self.name}: {len(hits)} mounts at {directory}"
        return hits[0] if hits else None


def _model(units: list[Unit], in_memory, side: str) -> dict[str, dict]:
    by_path: dict[str, dict] = {}
    for u in units:
        for key, path in u.declarations():
            assert key in SERVES | DIALS, (
                f"{side}: {u.name} is given the socket {path} under {key!r}, which "
                f"is in neither SERVES nor DIALS — classify it in {__file__}")
            role = "server" if key in SERVES else "clients"
            entry = by_path.setdefault(path, {"server": [], "clients": []})
            entry[role].append(u)
    assert by_path, f"{side}: no socket found — the parse no longer matches the file"
    model = {}
    for path, entry in sorted(by_path.items()):
        assert len(entry["server"]) == 1, (
            f"{side}: {path} has servers {[u.name for u in entry['server']]}")
        assert entry["clients"], f"{side}: nothing dials {path}"
        server = entry["server"][0]
        directory = posixpath.dirname(path)
        smount = server.mount_of(directory)
        assert smount, f"{side}: {server.name} serves {path} but mounts nothing at {directory}"
        volume = smount[0]
        for c in entry["clients"]:
            cm = c.mount_of(directory)
            assert cm and cm[0] == volume, (
                f"{side}: {c.name} dials {path} but does not mount {volume!r} at {directory}")
        mounters = {u.name: m[2] for u in units for m in u.mounts if m[0] == volume}
        uids = {u.name: u.uid for u in [server, *entry["clients"]]}
        model[path] = {
            "server": server.name,
            "clients": sorted(c.name for c in entry["clients"]),
            "mounters (name: read-only)": dict(sorted(mounters.items())),
            "directory in memory": in_memory(volume),
            "server and clients share one uid": len(set(uids.values())) == 1,
        }
    return model


# ── the chart ────────────────────────────────────────────────────────────────
def _chart_model() -> dict[str, dict]:
    out = subprocess.run(["helm", "template", "t", str(_CHART), *baseline_args(_CHART)],
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert out.returncode == 0, out.stderr
    docs = [d for d in yaml.safe_load_all(out.stdout) if d]
    configmaps = {d["metadata"]["name"]: d.get("data") or {}
                  for d in docs if d["kind"] == "ConfigMap"}
    pods = [d["spec"]["template"]["spec"] for d in docs
            if d["kind"] in ("Deployment", "StatefulSet", "DaemonSet")]
    units, volumes = [], {}
    for n, pod in enumerate(pods):
        pod_uid = (pod.get("securityContext") or {}).get("runAsUser")
        vols = {v["name"]: v for v in pod.get("volumes") or []}
        # A volume is its pod's: the same name in two pods is two directories.
        volumes.update({(n, name): v for name, v in vols.items()})

        def read_mounted(u: Unit, path: str, vols=vols) -> str:
            for (_pod, vol), mpath, _ in u.mounts:
                if path.startswith(mpath.rstrip("/") + "/") and "configMap" in vols[vol]:
                    key = path[len(mpath.rstrip("/")) + 1:]
                    return configmaps[vols[vol]["configMap"]["name"]][key]
            raise AssertionError(f"chart: {u.name}: no ConfigMap mounted holds {path}")

        for c in (pod.get("initContainers") or []) + pod["containers"]:
            env = {e["name"]: e["value"] for e in c.get("env") or [] if "value" in e}
            mounts = [((n, m["name"]), m["mountPath"], bool(m.get("readOnly")))
                      for m in c.get("volumeMounts") or []]
            uid = (c.get("securityContext") or {}).get("runAsUser", pod_uid)
            units.append(Unit(c["name"], env, [*(c.get("command") or []), *(c.get("args") or [])],
                              mounts, None if uid is None else str(uid), read_mounted))
    return _model(units, lambda v: (volumes[v].get("emptyDir") or {}).get("medium") == "Memory",
                  "chart")


# ── try-local ────────────────────────────────────────────────────────────────
def _compose_volume(entry) -> tuple[str, str, bool]:
    if isinstance(entry, dict):  # long syntax
        return entry["source"], entry["target"], bool(entry.get("read_only"))
    parts = entry.split(":")
    return parts[0], parts[1], len(parts) > 2 and "ro" in parts[2].split(",")


def _compose_model() -> dict[str, dict]:
    compose = yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))
    top_volumes = compose.get("volumes") or {}

    def read_mounted(u: Unit, path: str) -> str:
        for src, mpath, _ in u.mounts:
            if path.startswith(mpath.rstrip("/") + "/") and src.startswith("."):
                return (_COMPOSE.parent / src / path[len(mpath.rstrip("/")) + 1:]).read_text(
                    encoding="utf-8")
        raise AssertionError(f"try-local: {u.name}: no bind mount holds {path}")

    units = []
    for name, svc in (compose.get("services") or {}).items():
        inherited = sorted({"volumes_from", "extends"} & set(svc))
        assert not inherited, (
            f"try-local: {name} uses {inherited}: mounts it inherits are not read here, "
            "so a socket directory could reach it unseen — list its volumes itself")
        env = svc.get("environment") or {}
        if isinstance(env, list):
            env = dict(e.split("=", 1) for e in env if "=" in e)
        argv = []
        for part in ("entrypoint", "command"):  # the process gets both
            val = svc.get(part) or []
            argv += shlex.split(val) if isinstance(val, str) else list(val)
        mounts = [_compose_volume(v) for v in svc.get("volumes") or []]
        user = svc.get("user")
        units.append(Unit(name, {k: str(v) for k, v in env.items()}, argv, mounts,
                          None if user is None else str(user).split(":")[0], read_mounted))
    model = _model(units, lambda v: ((top_volumes.get(v) or {}).get("driver_opts") or {})
                   .get("type") == "tmpfs", "try-local")
    socket_units = {n for m in model.values() for n in [m["server"], *m["clients"]]}
    no_user = sorted(u.name for u in units if u.name in socket_units and u.uid is None)
    assert not no_user, (
        f"try-local: {no_user} serve or dial a socket without `user:` — say the uid "
        "in the compose file (an image's USER is not read here)")
    return model


# ── tests ────────────────────────────────────────────────────────────────────
def test_helm_present_when_required() -> None:
    if _REQUIRE_HELM:
        assert _HAS_HELM, (
            f"{_REQUIRE_HELM}: but no `helm` on PATH — the parity check below "
            "would have skipped silently")


@_needs_helm
def test_trylocal_builds_the_chart_socket_topology() -> None:
    chart, local = _chart_model(), _compose_model()
    assert local == chart, (
        "try-local/docker-compose.yaml no longer builds the Unix-socket topology the "
        "tenant-api chart renders (#1011). Change compose to match the chart, or "
        "change both.\n"
        f"chart:     {yaml.safe_dump(chart, sort_keys=True)}\n"
        f"try-local: {yaml.safe_dump(local, sort_keys=True)}")
