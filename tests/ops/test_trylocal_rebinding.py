"""#4843: nothing in try-local may hand a DNS-rebinding page the dev identity.

tenant-api's dev bypass gives every request through oauth2-proxy an admin
identity, and holds back only for a Host that is not this machine (ADR-303
layer 5). That holds only while nothing that can reach the API forwards a Host
of its own choosing. Measured before this change: try-local's Grafana ran
anonymous Admin, a rebinding page created a graphite datasource with a custom
`Host: localhost:8080` header, and Grafana's datasource proxy forwarded any
method, path and body to oauth2-proxy — tenant-api answered as `dev@local`.

So this module pins who can reach the API at all, derived from the files
docker compose and oauth2-proxy read, not from a list of service names:

* the API socket volume — found from oauth2-proxy's own `unix://` upstream —
  is mounted by exactly tenant-api (binds it) and oauth2-proxy (dials it);
* only da-portal shares a network with oauth2-proxy, and no service joins
  another's namespace (`network_mode`), which `networks:` would not show;
* that network still publishes ports (`internal: true` would drop them);
* the services a rebinding page can reach on their own loopback ports cannot
  be made to act for it: Grafana is anonymous Viewer and redirects any Host
  but localhost, Prometheus has no lifecycle API.

⛔ SCOPE: this reads configuration. Whether the running stack behaves so is
`try-local/smoke.sh` (2d, 2e), run nightly; Alertmanager's silences and
Pushgateway's writes have no switch and stay open (README, limitations).
"""
from __future__ import annotations

import posixpath
from pathlib import Path

import pytest

from _lib_yaml_strict import strict_safe_load

TRY_LOCAL = Path(__file__).resolve().parents[2] / "try-local"
COMPOSE = TRY_LOCAL / "docker-compose.yaml"
OAUTH2_PROXY_CONFIG = TRY_LOCAL / "oauth2-proxy" / "oauth2-proxy.yaml"

PROXY = "oauth2-proxy"
SOCKET_OWNER = "tenant-api"
PORTAL = "da-portal"


def _compose() -> dict:
    return strict_safe_load(COMPOSE.read_text(encoding="utf-8"))


def _services(compose: dict) -> dict:
    return compose["services"]


def _networks(service: dict) -> set[str]:
    """The networks a service joins: list or mapping form; none means
    compose's `default`."""
    nets = service.get("networks")
    if nets is None:
        return {"default"}
    return set(nets)


def _volume_mounts(service: dict) -> list[tuple[str, str]]:
    """(source, target) of every volume, short (`src:dst[:mode]`) or long form."""
    out = []
    for v in service.get("volumes") or []:
        if isinstance(v, str):
            parts = v.split(":", 2)
            # No colon: an anonymous volume, mounted at that path.
            out.append((parts[0], parts[1]) if len(parts) > 1 else ("", parts[0]))
        else:
            out.append((v.get("source", ""), v["target"]))
    return out


def _api_socket_volume(compose: dict) -> str:
    """The volume oauth2-proxy dials the API through: the one it mounts at the
    directory of its `unix://` upstream."""
    cfg = strict_safe_load(OAUTH2_PROXY_CONFIG.read_text(encoding="utf-8"))
    uris = [u["uri"] for u in cfg["upstreamConfig"]["upstreams"]
            if u["uri"].startswith("unix://")]
    assert len(uris) == 1, f"want one unix:// upstream in {OAUTH2_PROXY_CONFIG.name}, got {uris}"
    sock_dir = posixpath.dirname(uris[0][len("unix://"):])
    vols = [src for src, dst in _volume_mounts(_services(compose)[PROXY])
            if dst.rstrip("/") == sock_dir]
    assert len(vols) == 1, f"{PROXY} mounts no single volume at {sock_dir}: {vols}"
    return vols[0]


def test_only_tenant_api_and_oauth2_proxy_mount_the_api_socket():
    """The dev bypass sits on the socket's router: whoever can dial the socket
    sends any Host it likes, past every network rule below."""
    compose = _compose()
    vol = _api_socket_volume(compose)
    mounters = {name for name, svc in _services(compose).items()
                if any(src == vol for src, _ in _volume_mounts(svc))}
    assert mounters == {SOCKET_OWNER, PROXY}, (
        f"volume {vol!r} (the API socket) is mounted by {sorted(mounters)}; "
        f"only {SOCKET_OWNER} and {PROXY} may — any other service can reach the "
        "dev bypass with a Host of its choosing (ADR-303 layer 5)")


def test_only_the_portal_shares_a_network_with_oauth2_proxy():
    services = _services(_compose())
    proxy_nets = _networks(services[PROXY])
    peers = {name for name, svc in services.items()
             if name != PROXY and _networks(svc) & proxy_nets}
    assert peers == {PORTAL}, (
        f"services sharing a network with {PROXY} ({sorted(proxy_nets)}): "
        f"{sorted(peers)}; only {PORTAL} may. A peer that forwards a Host of its "
        "choosing hands any web page the dev identity (#4843: Grafana did).")


@pytest.mark.parametrize("key", ["network_mode", "volumes_from", "env_file"])
def test_no_service_reaches_past_what_this_module_reads(key):
    """Each key hands a service something the checks here do not see:
    `network_mode: service:x` shares x's network without `networks:` (and
    `host` reaches every published loopback port); `volumes_from` mounts
    another service's volumes, the API socket included, without `volumes:`;
    `env_file` sets variables (Grafana's anonymous role) outside
    `environment:`."""
    used = {name: svc[key] for name, svc in _services(_compose()).items() if key in svc}
    assert not used, f"{key} is not allowed in try-local: {used}"


def test_networks_are_named_only_by_their_key():
    """`name:` or `external:` lets two keys mean one Docker network, so a
    service on `api2: {name: <api's name>}` would share oauth2-proxy's network
    while the peer check above compares keys."""
    declared = _compose().get("networks") or {}
    renamed = {k: v for k, v in declared.items()
               if isinstance(v, dict) and ({"name", "external"} & set(v))}
    assert not renamed, f"networks with name:/external: are not allowed in try-local: {renamed}"


def test_the_api_network_still_publishes_its_ports():
    compose = _compose()
    declared = compose.get("networks") or {}
    for net in _networks(_services(compose)[PROXY]):
        cfg = declared.get(net) or {}
        assert not cfg.get("internal"), (
            f"network {net!r} is internal: Docker publishes no port from it, so "
            f"{PROXY} vanishes from 127.0.0.1")


def test_the_portal_is_reached_only_through_oauth2_proxy():
    """The portal image forwards nothing (ADR-305 §5): opened on a port of its
    own it has no API, and Tenant Manager shows demo data without saying so."""
    cfg = strict_safe_load(OAUTH2_PROXY_CONFIG.read_text(encoding="utf-8"))
    upstreams = {u["path"]: u["uri"] for u in cfg["upstreamConfig"]["upstreams"]}
    assert upstreams.get("/") == f"http://{PORTAL}:80", upstreams
    assert "ports" not in _services(_compose())[PORTAL]


def _env(service: dict) -> dict:
    env = service.get("environment") or {}
    if isinstance(env, list):
        # `- NAME` alone inherits the host's value, which this cannot see:
        # read as empty, so a check that wants a value fails.
        env = dict((e.split("=", 1) + [""])[:2] for e in env)
    return {k: "" if v is None else str(v) for k, v in env.items()}


def test_grafana_is_anonymous_viewer_and_answers_only_localhost():
    grafana = _services(_compose())["grafana"]
    env = _env(grafana)
    if env.get("GF_AUTH_ANONYMOUS_ENABLED", "").lower() == "true":
        role = env.get("GF_AUTH_ANONYMOUS_ORG_ROLE", "Viewer")
        assert role == "Viewer", (
            f"anonymous Grafana role is {role!r}: an Editor or Admin can create a "
            "datasource that forwards any request with a Host of its choosing")
    # A mounted grafana.ini could set the role where this cannot see it.
    targets = [dst for _, dst in _volume_mounts(grafana)]
    assert not [t for t in targets if t.endswith(".ini")], targets
    assert env.get("GF_SERVER_ENFORCE_DOMAIN", "").lower() == "true"
    assert env.get("GF_SERVER_DOMAIN") == "localhost"
    # The redirect target must carry the port users browse; the one published.
    (published,) = [p for p in grafana["ports"] if p.endswith(":3000")]
    assert published.startswith("127.0.0.1:"), (
        f"grafana publishes {published!r}: bind it to 127.0.0.1 like the rest of the stack")
    # Not split on ":": the port is `${EXPOSE_GRAFANA_PORT:-3000}`, colon included.
    host_port = published[len("127.0.0.1:"):-len(":3000")]
    assert env.get("GF_SERVER_ROOT_URL") == f"http://localhost:{host_port}/", (
        f"GF_SERVER_ROOT_URL must be http://localhost:{host_port}/: enforce_domain "
        "redirects there, and without it to the container's :3000")


@pytest.mark.parametrize("service", ["prometheus", "pushgateway"])
@pytest.mark.parametrize("flag", ["--web.enable-lifecycle", "--web.enable-admin-api"])
def test_no_unauthenticated_control_api(service, flag):
    command = _services(_compose())[service].get("command") or []
    # A string command is one shell-split line; iterating it would read
    # characters and find nothing.
    assert isinstance(command, list), f"{service}: write command as a list, got {command!r}"
    assert not any(str(c).split("=", 1)[0] == flag for c in command), (
        f"{flag} opens unauthenticated control endpoints a rebinding page can "
        "call (Prometheus reloads with `docker compose kill -s SIGHUP prometheus`)")
