#!/usr/bin/env python3
"""把 `da-tools init` 產出的 kustomize 樹餵給**真的** `kustomize build`（#1349）。

WHY THIS FILE EXISTS
--------------------
`--deploy kustomize` 是 init 的預設 deploy。它產出的樹曾經 `kustomize build`
直接失敗，而全 repo 對這棵樹的斷言只有 `yaml.safe_load` 與子字串——檔案是合法
YAML、字串也在，每一條都成立，產物卻不能用。

這個檔把「建得起來、建出來的是對的東西」變成閘門。判準是 **rc 與 ConfigMap 的
內容**，不是字串：

* 兩份 pipeline 裡的 `kustomize build`／`kubectl kustomize` 那一行是**從產物裡
  讀出來**再跑的，不是在這裡另寫一份。
* ADR-207（#4477）：base 列 `rendered/` 的兩份檔，都由 `da-tools guard
  confd-split` 寫出並提交：`configmaps.yaml`（`conf.d/` 切成的不可變分片）與
  `custom-alert-rules.yaml`（自訂告警的規則，固定名稱、可變）。建出來的
  ConfigMap 必須逐一等於那兩份檔；分片的名稱集合等於 `rendered/values.yaml`
  要 chart 掛載的那張清單，資料鍵的聯集等於 `conf.d/` 的檔案集合——任一漂移都紅。
* 產物在 `-o alerting/` 子目錄、在真的 git repo 裡產生：non-repo 的 tmp 目錄會讓
  路徑 offset 為空，量到的是另一種產物。

⛔ SKIP ≠ PASS
--------------
本機沒有 `kustomize` 時整個模組 skip，而 skip 什麼都沒驗。CI 的
`lint-rule-packs` job 以 `toolchain/kustomize.env` 的釘版與 SHA-256 安裝它，並以
``KUSTOMIZE_REQUIRE=1`` 跑本模組——那裡缺 binary 或版本不符是**失敗**，不是
skip。``test_ci_runs_this_module_with_the_pinned_kustomize`` 從 ci.yml 解析出那個
安裝步驟與執行步驟，免得「閘門存在」與「閘門有在跑」被混為一談。

誠實邊界
--------
* 只驗到 `kustomize build`，不驗 `kubectl apply`（沒有 cluster）。
* 「提交的分片等於 conf.d 的切分」是 pipeline 的 validate 步驟在驗，不在這裡；
  見 ``tests/ops/test_init_rendered_shards.py``。
* gitops overlay（``--config-source git``）已撤下（issue #1349）：它的 git-sync
  patch 以 ``Deployment/threshold-exporter`` 為目標，而這棵樹只有 ConfigMap，
  kustomize 把它當成 no-op。拒絕行為由 ``tests/ops/test_init_project.py`` 釘。
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from _workflow_steps import load_workflow
import _lib_toolchain  # noqa: E402  (scripts/tools on sys.path: conftest)

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT = REPO_ROOT / "scripts" / "tools" / "ops" / "init_project.py"
PINS = REPO_ROOT / "scripts" / "tools" / "ops" / "_init_pins.py"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
THIS_MODULE = "tests/ops/test_generated_kustomize_build.py"
# Every module whose kustomize tests depend on the `kustomize` fixture below.
# test_ci_runs_this_module_with_the_pinned_kustomize requires ci.yml's
# KUSTOMIZE_REQUIRE=1 step to run ALL of them — a module missing from that step
# would skip-as-green in CI (#2542).
KUSTOMIZE_MODULES = (
    THIS_MODULE,
    "tests/ops/test_init_customer_instructions.py",
)

# 唯一的釘版在 toolchain/kustomize.env；ci.yml 的 `Install kustomize` 步驟從同一個檔安裝。
KUSTOMIZE_PIN = _lib_toolchain.get("kustomize", "KUSTOMIZE_VERSION")

TENANTS = ("tenant-one", "tenant-two")
TIMEOUT_S = 120

# ═══════════════════════════════════════════════════════════════════════════
# kustomize binary
# ═══════════════════════════════════════════════════════════════════════════
def _require() -> bool:
    return os.environ.get("KUSTOMIZE_REQUIRE") == "1"


@pytest.fixture(scope="module")
def kustomize() -> str:
    exe = os.environ.get("KUSTOMIZE_BIN") or shutil.which("kustomize")
    if not exe:
        msg = ("kustomize not found (PATH / $KUSTOMIZE_BIN) — this module "
               "verified NOTHING; a skip here is not a pass")
        if _require():
            pytest.fail(msg + " (KUSTOMIZE_REQUIRE=1)")
        pytest.skip(msg)
    out = subprocess.run([exe, "version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=TIMEOUT_S).stdout.strip()
    if out.lstrip("v") != KUSTOMIZE_PIN:
        msg = f"kustomize reports {out!r}, pin is v{KUSTOMIZE_PIN}"
        if _require():
            pytest.fail(msg + " (KUSTOMIZE_REQUIRE=1)")
        pytest.skip(msg + " — results would not describe the pinned version")
    return exe


# ═══════════════════════════════════════════════════════════════════════════
# Generated project
# ═══════════════════════════════════════════════════════════════════════════
#: #4266 D′: a conf.d with files in subdirectories (a subtree
#: `_defaults.yaml` and a tenant), present before init runs. They ship under
#: path-encoded keys (`/` written `..`) beside the encoding marker.
NESTED = {
    "team/_defaults.yaml": "defaults:\n  mysql_connections: 70\n",
    "team/eu/t-deep.yaml": "tenants:\n  t-deep: {}\n",
}


def _generate(tmp: Path, *extra: str, nested: bool = False) -> tuple[Path, Path]:
    """`da-tools init` into `<tmp>/repo/alerting` inside a real git repo;
    *nested*: with the files of NESTED already in its conf.d."""
    root = tmp / "repo"
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True,
                   timeout=TIMEOUT_S)
    out = root / "alerting"
    for rel, body in (NESTED.items() if nested else ()):
        p = out / "conf.d" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", "kustomize",
         "--tenants", ",".join(TENANTS), "--rule-packs", "mariadb",
         "--non-interactive", "-o", str(out), *extra],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S,
    )
    assert proc.returncode == 0, f"init failed: {proc.stderr[-800:]}"
    return root, out


def _base(out: Path) -> Path:
    return out / "kustomize" / "base"


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", timeout=TIMEOUT_S)


# `kustomize build …` (GitHub leg: the runner ships kustomize) or
# `kubectl kustomize …` (GitLab leg: its apply image, GITLAB_KUBECTL_IMAGE, is
# alpine/kubectl and ships kubectl only — #1401 D2). Both are the same build.
_BUILD_RE = re.compile(r"\b(?:kustomize build|kubectl kustomize)\b[^\n>|]*")

# The standalone `kustomize` this module runs stands in for `kubectl kustomize`.
# ⛔ That substitution is only honest while the two are the SAME kustomize:
# the kubectl in GITLAB_KUBECTL_IMAGE must embed KUSTOMIZE_PIN.
# 1.37.1 embeds v5.8.1 (measured with `kubectl version --client` on the
# checksum-verified upstream binary). Bumping the image's kubectl minor must re-check this.
# 1.37.2 (#1401): read from the `sigs.k8s.io/kustomize/kustomize/v5` require
# in kubernetes' staging/src/k8s.io/kubectl/go.mod at tag v1.37.2 — the same
# v5.8.1 as at v1.37.1 — not from running the binary. 1.37.3 the same way
# (tag v1.37.3, still v5.8.1). 1.37.4 measured again by running the binary:
# `kubectl version --client` on the sha256-verified dl.k8s.io v1.37.4
# linux/amd64 kubectl prints `Kustomize Version: v5.8.1`. 1.38.0 the same
# way: `Kustomize Version: v5.8.3`.
_KUBECTL_KUSTOMIZE = {"1.37.1": "5.8.1", "1.37.2": "5.8.1", "1.37.3": "5.8.1",
                      "1.37.4": "5.8.1", "1.38.0": "5.8.3"}


def _build_args(argv: list[str]) -> list[str]:
    """Arguments after the verb, i.e. what `kustomize build` would receive."""
    if argv[:2] == ["kustomize", "build"]:
        return argv[2:]
    if argv[:2] == ["kubectl", "kustomize"]:
        return argv[2:]
    raise AssertionError(f"not a kustomize build invocation: {argv}")


def _workflow_build_commands(out: Path) -> dict[str, list[str]]:
    """The build invocation each generated pipeline runs (`kustomize build …`
    on GitHub, `kubectl kustomize …` on GitLab).

    Parsed from the YAML (step `run:` bodies / job `script:` lists), then cut
    at the first `>`/`|` so the shell redirection is not part of argv.
    """
    found: dict[str, list[list[str]]] = {"github": [], "gitlab": []}
    gh = load_workflow(out / ".github" / "workflows" / "dynamic-alerting.yaml")
    for job in (gh.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            for m in _BUILD_RE.finditer(str(step.get("run") or "")):
                found["github"].append(shlex.split(m.group(0)))
    gl = yaml.safe_load((out / ".gitlab-ci.d" /
                         "dynamic-alerting.yml").read_text(encoding="utf-8"))
    for job in gl.values():
        if not isinstance(job, dict):
            continue
        for line in job.get("script") or []:
            for m in _BUILD_RE.finditer(str(line)):
                found["gitlab"].append(shlex.split(m.group(0)))
    for leg, cmds in found.items():
        assert len(cmds) == 1, (
            f"expected exactly one kustomize build invocation in the {leg} pipeline, "
            f"found {cmds}")
    return {leg: cmds[0] for leg, cmds in found.items()}


def _docs(text: str) -> list[dict]:
    return [d for d in yaml.safe_load_all(text) if d]


def _conf_keys(out: Path) -> set[str]:
    """The keys of conf.d/ (a file in a subdirectory under its path with `/`
    written `..`, `.`-prefixed entries skipped)."""
    conf_root = out / "conf.d"
    conf = set()
    for dirpath, dirnames, filenames in os.walk(conf_root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith(".") or Path(name).suffix not in (".yaml", ".yml"):
                continue
            rel = Path(dirpath, name).relative_to(conf_root).as_posix()
            conf.add(rel.replace("/", ".."))
    assert {f"{t}.yaml" for t in TENANTS} <= conf, conf
    return conf


def _assert_built(proc: subprocess.CompletedProcess, out: Path) -> None:
    assert proc.returncode == 0, f"kustomize build rc={proc.returncode}: {proc.stderr[-800:]}"
    built = {d["metadata"]["name"]: d for d in _docs(proc.stdout)}
    assert built and all(d.get("kind") == "ConfigMap" for d in built.values()), built
    rendered = _base(out) / "rendered"
    shards, rules = ({d["metadata"]["name"]: d
                      for d in _docs((rendered / name).read_text(encoding="utf-8"))}
                     for name in ("configmaps.yaml", "custom-alert-rules.yaml"))
    assert len(rules) == 1, rules
    committed = {**shards, **rules}
    assert set(built) == set(committed), (
        f"built {sorted(built)} != committed rendered/ {sorted(committed)}")
    for name, cm in built.items():
        assert cm["data"] == committed[name]["data"], f"{name}: data differs from rendered/"
        # The rules keep one name and are updated in place; a shard never is.
        assert (cm.get("immutable") is True) == (name in shards), name
        assert cm["metadata"].get("namespace") == "monitoring", cm["metadata"]
    mounted = yaml.safe_load((rendered / "values.yaml").read_text(
        encoding="utf-8"))["thresholdConfig"]["configMaps"]
    assert sorted(mounted) == sorted(shards), (
        f"values.yaml mounts {mounted}, the shards are {sorted(shards)}")
    keys = set().union(*(cm["data"] for cm in (built[n] for n in shards)))
    want = _conf_keys(out)
    if any(".." in k for k in want):  # #4266: the decoder's marker beside them
        want |= {".da-confd-encoding"}
    assert keys == want, f"ConfigMap keys {sorted(keys)} != conf.d/ files {sorted(want)}"


# ═══════════════════════════════════════════════════════════════════════════
# The gate
# ═══════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])
@pytest.mark.parametrize("leg", ["github", "gitlab"])
def test_pipeline_build_command_builds_the_committed_shards(leg, nested, kustomize, tmp_path):
    """產出 pipeline 的那一行 build（從 repo 根、不需任何 setup）建出的正是
    提交的分片。#4266：conf.d 有子目錄時，子目錄檔以路徑編碼的 key 進分片。"""
    root, out = _generate(tmp_path, nested=nested)
    argv = _workflow_build_commands(out)[leg]
    _assert_built(_run([kustomize, "build", *_build_args(argv)], root), out)


def test_the_build_reads_the_rendered_shards(kustomize, tmp_path):
    """對照組：拿掉 `rendered/configmaps.yaml`，同一行 pipeline 指令必須失敗。

    否則上面那條說明不了建出來的分片是從提交的檔來的。
    """
    root, out = _generate(tmp_path)
    (_base(out) / "rendered" / "configmaps.yaml").unlink()
    argv = _workflow_build_commands(out)["github"]
    proc = _run([kustomize, "build", *_build_args(argv)], root)
    assert proc.returncode != 0, "the base builds without rendered/configmaps.yaml"


OVERLAYS = ("dev", "prod")


def test_the_overlays_under_test_are_all_the_overlays_init_writes(tmp_path):
    """下面那條只 build ``OVERLAYS``；init 若多產一個 overlay 而沒人補上 build
    驗收，它就會像 gitops overlay 那樣帶著 no-op patch 出貨（issue #1349）。"""
    _root, out = _generate(tmp_path)
    written = {d.name for d in (out / "kustomize" / "overlays").iterdir() if d.is_dir()}
    assert written == set(OVERLAYS), written


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_every_generated_overlay_builds(overlay, kustomize, tmp_path):
    root, out = _generate(tmp_path)
    overlay_dir = out / "kustomize" / "overlays" / overlay
    assert overlay_dir.is_dir(), f"init did not generate overlays/{overlay}"
    _assert_built(_run([kustomize, "build", str(overlay_dir)], root), out)



# ═══════════════════════════════════════════════════════════════════════════
# The gate runs (not just exists)
# ═══════════════════════════════════════════════════════════════════════════
def test_ci_runs_this_module_with_the_pinned_kustomize():
    """ci.yml 必須以釘住版本安裝 kustomize，並以 KUSTOMIZE_REQUIRE=1 跑本模組
    與 ``KUSTOMIZE_MODULES`` 裡其他借用 ``kustomize`` fixture 的模組。

    不需要 kustomize binary——這條在任何地方都跑，保證上面那些 skip 在 CI
    上不會發生。
    """
    for module in KUSTOMIZE_MODULES:
        assert (REPO_ROOT / module).is_file(), f"{module} listed but missing"
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    hits = []
    for name, job in (ci.get("jobs") or {}).items():
        steps = job.get("steps") or []
        installs = [s for s in steps
                    if s.get("uses") == "./.github/actions/install-tool"
                    and (s.get("with") or {}).get("tool") == "kustomize"]
        runs = [s for s in steps
                if all(m in str(s.get("run") or "").split()
                       for m in KUSTOMIZE_MODULES)
                and str((s.get("env") or {}).get("KUSTOMIZE_REQUIRE")) == "1"]
        if installs and runs:
            assert steps.index(installs[0]) < steps.index(runs[0]), (
                f"job {name}: the module runs before kustomize is installed")
            assert not job.get("if"), (
                f"job {name} is conditional (`if:`) — the gate must run on every PR")
            hits.append(name)
    assert hits, (
        f"no ci.yml job installs kustomize v{KUSTOMIZE_PIN} (sha-verified) and "
        f"then runs all of {list(KUSTOMIZE_MODULES)} with KUSTOMIZE_REQUIRE=1 "
        "in one step — without that every kustomize test is a skip in CI")


def test_kubectl_kustomize_stand_in_matches_the_delivered_image():
    """The GitLab leg is built here with standalone kustomize standing in for
    `kubectl kustomize`. Pin that the delivered kubectl is one whose embedded
    kustomize is known to equal KUSTOMIZE_PIN — otherwise this gate would be
    certifying a different kustomize than the customer's pipeline runs."""
    src = PINS.read_text(encoding="utf-8")
    # #4653: the image is `alpine/kubectl:{GITLAB_KUBECTL_VERSION}@{digest}`;
    # the version is its own constant, the one Renovate moves.
    m = re.search(r"^GITLAB_KUBECTL_VERSION = '([^']+)'$", src, re.MULTILINE)
    assert m, "GITLAB_KUBECTL_VERSION not found in _init_pins.py"
    assert re.search(r"^GITLAB_KUBECTL_IMAGE = f'alpine/kubectl:\{GITLAB_KUBECTL_VERSION\}@",
                     src, re.MULTILINE), "GITLAB_KUBECTL_IMAGE no longer built from GITLAB_KUBECTL_VERSION"
    kubectl = m.group(1)
    assert kubectl in _KUBECTL_KUSTOMIZE, (
        f"GITLAB_KUBECTL_IMAGE moved to kubectl {kubectl}; measure its embedded "
        f"kustomize (`kubectl version --client` on the sha256-verified dl.k8s.io "
        f"binary of that version) and record it in _KUBECTL_KUSTOMIZE. On a "
        f"Renovate PR (#4653) this red is expected: it is the one step Renovate "
        f"cannot do.")
    assert _KUBECTL_KUSTOMIZE[kubectl] == KUSTOMIZE_PIN, (
        f"kubectl {kubectl} embeds kustomize {_KUBECTL_KUSTOMIZE[kubectl]}, but this "
        f"module builds with {KUSTOMIZE_PIN} — bump toolchain/kustomize.env "
        f"to match, or the GitLab leg tests the wrong build")
