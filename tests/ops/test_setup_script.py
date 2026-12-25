"""`make setup` (scripts/setup.sh), run whole against recorded docker / kind / helm / kubectl.

The stand-ins refuse what the real ones refused on a real cluster: `kubectl apply
-f <directory>` exits 1 on a Grafana dashboard, and an image imported without its
full name is not found by digest. Whether the cluster then serves is not measured
here.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

_DIGEST = "sha256:" + "a" * 64

_DOCKER = r"""
case "$1 $2" in
  "info "*) echo "$FAKE_CGROUP" ;;
  "version "*) echo linux/amd64 ;;
  "exec "*crictl*|"exec "*) case "$*" in
      *" crictl inspecti "*) for a in "$@"; do last="$a"; done; grep -qxF "$last" "$FAKE/node-images" ;;
      *" ctr "*) want="$(cat)"
        while [ $# -gt 0 ]; do [ "$1" = --base-name ] && base="$2"; shift; done
        echo "$want" >> "$FAKE/imported"
        full="${want%@*}"; tag="${full##*/}"; case "$tag" in *:*) full="${full%:*}" ;; esac
        case "$full" in */*) case "${full%%/*}" in *.*) ;; *) full="docker.io/$full" ;; esac ;;
          *) full="docker.io/library/$full" ;; esac
        [ "$base" = "$full" ] && [ -z "$FAKE_DROPS_DIGEST" ] && echo "$want" >> "$FAKE/node-images"
        exit 0 ;;
    esac ;;
  "save "*) echo "$2" ;;
esac
"""

_KIND = r"""
case "$1 $2" in
  "get clusters") [ -z "$FAKE_CLUSTER" ] || echo dynamic-alerting-cluster ;;
  "create cluster") while [ $# -gt 0 ]; do [ "$1" = --config ] && cat "$2" > "$FAKE/kind-config"; shift; done ;;
esac
"""

_HELM = r"""
prev=""; for a in "$@"; do  # like helm: a values file that is not there is an error
  [ "$prev" = -f ] && [ "$a" != - ] && [ ! -f "$a" ] && { echo "open $a: no such file" >&2; exit 1; }
  prev="$a"
done
case "$1" in
  template) printf 'image: "registry.example.com:5000/a/%s:1@%s"\nimage: busybox:1@%s\nimage: prom/x:v1@%s\nimage: built-here:dev\n' "${2##*/}" "$DIGEST" "$DIGEST" "$DIGEST" ;;
  upgrade) case " $* " in *" -f - "*) cat > "$FAKE/values-$3" ;; esac ;;
esac
"""

_KUBECTL = r"""
case "$1" in
  get) case "$*" in  # one stored value per instance and key; nothing under another name
      "get secret mariadb-credentials -n db-"[ab]" "*'index .data "MARIADB_ROOT_PASSWORD"'*) key=root ;;
      "get secret mariadb-credentials -n db-"[ab]" "*'index .data "MARIADB_PASSWORD"'*) key=exporter
        [ -z "$FAKE_READ_FAILS" ] || { echo EOF >&2; exit 1; } ;;
      *) exit 0 ;;
    esac
    [ -z "$FAKE_SECRET" ] || case "$*" in *"| base64decode}}") printf '%s' "$5-$key" ;; *) echo bm8= ;; esac ;;
  apply) if [ "$3" = - ]; then cat >> "$FAKE/applied"
    elif [ -d "$3" ] && ls "$3"/*.json >/dev/null 2>&1; then echo "error validating $3" >&2; exit 1; fi ;;
esac
"""


def _setup(tmp_path: Path, **env: str) -> tuple[subprocess.CompletedProcess, Path]:
    fake = tmp_path / "fake"
    fake.mkdir(exist_ok=True)
    (fake / "node-images").touch()
    for name, body in (("docker", _DOCKER), ("kind", _KIND), ("helm", _HELM), ("kubectl", _KUBECTL)):
        stub = fake / name
        stub.write_text(f'#!/bin/bash\necho "{name} $*" >> "$FAKE/calls"\n{body}', encoding="utf-8")
        stub.chmod(0o755)
    base = {k: v for k, v in os.environ.items() if k.lower() != "https_proxy"}
    done = subprocess.run(
        [BASH, str(REPO / "scripts" / "setup.sh")],
        env={**base, "PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(tmp_path), "FAKE": str(fake),
             "DIGEST": _DIGEST, "FAKE_CGROUP": "2", "FAKE_CLUSTER": "", "FAKE_SECRET": "",
             "FAKE_DROPS_DIGEST": "", "FAKE_READ_FAILS": "", **env},
        capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    return done, fake


def _calls(fake: Path) -> str:
    return (fake / "calls").read_text(encoding="utf-8")


def _passwords(fake: Path, inst: str) -> dict:
    return yaml.safe_load((fake / f"values-mariadb-{inst}").read_text(encoding="utf-8"))["mariadb"]


def test_it_applies_every_monitoring_manifest_and_no_dashboard(tmp_path):
    done, fake = _setup(tmp_path)
    assert done.returncode == 0, done.stderr
    applied = [d for d in yaml.safe_load_all((fake / "applied").read_text(encoding="utf-8")) if d]
    on_disk = [d for f in sorted((REPO / "k8s" / "03-monitoring").glob("*.yaml"))
               for d in yaml.safe_load_all(f.read_text(encoding="utf-8")) if d]
    assert on_disk and applied == on_disk


def test_each_instance_gets_its_own_passwords(tmp_path):
    done, fake = _setup(tmp_path)
    assert done.returncode == 0, done.stderr
    found = [v for inst in ("db-a", "db-b") for v in _passwords(fake, inst).values()]
    assert len(set(found)) == 4 and all(re.fullmatch(r"[0-9a-f]{32}", v) for v in found), found


def test_a_second_run_keeps_the_passwords_in_the_data_volume(tmp_path):
    done, fake = _setup(tmp_path, FAKE_CLUSTER="1", FAKE_SECRET="1")
    assert done.returncode == 0, done.stderr
    for inst in ("db-a", "db-b"):
        assert _passwords(fake, inst) == {
            "rootPassword": f"{inst}-root", "exporterPassword": f"{inst}-exporter"}
    assert "kind create" not in _calls(fake)


def test_the_secret_it_reads_is_the_one_the_chart_writes():
    secret = yaml.safe_load(re.sub(r"\{\{.*?\}\}", "x", (
        REPO / "helm" / "mariadb-instance" / "templates" / "secret.yaml").read_text(encoding="utf-8")))
    assert secret["metadata"]["name"] == "mariadb-credentials"
    assert {"MARIADB_ROOT_PASSWORD", "MARIADB_PASSWORD"} <= set(secret["stringData"])


def test_a_failed_password_read_stops_before_helm(tmp_path):
    done, fake = _setup(tmp_path, FAKE_CLUSTER="1", FAKE_SECRET="1", FAKE_READ_FAILS="1")
    assert done.returncode != 0
    assert "helm upgrade" not in _calls(fake)


@pytest.mark.parametrize("cgroup", ["1", "2"])
def test_only_cgroup_v1_changes_the_cluster(tmp_path, cgroup):
    done, fake = _setup(tmp_path, FAKE_CGROUP=cgroup)
    assert done.returncode == 0, done.stderr
    config = yaml.safe_load((fake / "kind-config").read_text(encoding="utf-8"))
    assert config.pop("kind") == "Cluster" and config.pop("apiVersion") == "kind.x-k8s.io/v1alpha4"
    if cgroup == "2":
        assert config == {}
        return
    assert yaml.safe_load(config["kubeadmConfigPatches"][0]) == {
        "kind": "KubeletConfiguration", "failCgroupV1": False}
    assert "restrict_oom_score_adj = true" in config["containerdConfigPatches"][0]


@pytest.mark.parametrize("proxy", ["", "http://proxy.example.com:3128", "http://localhost.example.com:1",
                                   "http://127.example.com:1"])
def test_a_proxy_the_node_can_reach_changes_nothing(tmp_path, proxy):
    done, fake = _setup(tmp_path, HTTPS_PROXY=proxy)
    assert done.returncode == 0, done.stderr
    assert not (fake / "imported").exists()
    assert "--network host" not in _calls(fake) and "set env" not in _calls(fake)


@pytest.mark.parametrize("proxy", ["http://127.0.0.1:3128", "http://u:p@localhost:3128", "http://[::1]:3128"])
def test_behind_a_loopback_proxy_this_host_pulls_for_the_node(tmp_path, proxy):
    done, fake = _setup(tmp_path, HTTPS_PROXY=proxy)
    assert done.returncode == 0, done.stderr
    on_node = set((fake / "node-images").read_text(encoding="utf-8").split())
    assert {f"registry.example.com:5000/a/mariadb-instance:1@{_DIGEST}",
            f"registry.example.com:5000/a/threshold-exporter:1@{_DIGEST}", f"busybox:1@{_DIGEST}", f"prom/x:v1@{_DIGEST}"} <= on_node
    monitoring = "".join(f.read_text(encoding="utf-8") for f in (REPO / "k8s" / "03-monitoring").glob("*.yaml"))
    wanted = set(re.findall(r'^\s*(?:- )?image: *"?([^\s"]+@sha256:[0-9a-f]{64})', monitoring, re.M))
    assert wanted and wanted <= on_node
    calls = _calls(fake)
    assert "--network host --build-arg HTTPS_PROXY " in calls and proxy not in calls  # it may hold a password
    assert "kubectl set env deploy/grafana -n monitoring GF_PLUGINS_PREINSTALL_SYNC-" in calls
    assert "kind load docker-image threshold-exporter:dev " in calls


def test_an_image_the_node_cannot_find_by_digest_stops_the_setup(tmp_path):
    done, _ = _setup(tmp_path, HTTPS_PROXY="http://127.0.0.1:3128", FAKE_DROPS_DIGEST="1")
    assert done.returncode != 0
    assert "does not find it by digest" in done.stderr
