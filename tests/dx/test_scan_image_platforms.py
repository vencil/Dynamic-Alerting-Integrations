"""Tests for scripts/tools/dx/scan_image_platforms.py (#4657).

The registry is the scripted transport of test_check_release_immutable.py and
trivy the recorded fake of test_release_publish.py (no network, no trivy):
each test can say exactly which digests were scanned, with which ignore file,
and what was left in the output directory.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import importlib.util

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# test_release_publish's fakes, loaded the way it loads its own: it registers
# check_release_immutable and release_publish, which the tool then imports —
# one module object each for the fakes and the tool.
trp = _load("_release_publish_fixtures", REPO_ROOT / "tests" / "dx" / "test_release_publish.py")
fx, rp = trp.fx, trp.rp
sip = _load("scan_image_platforms", REPO_ROOT / "scripts" / "tools" / "dx" / "scan_image_platforms.py")
assert sip.rp is rp
HOST = fx.HOST
ARM_V8 = {"os": "linux", "architecture": "arm64", "variant": "v8"}
ARM_V7 = {"os": "linux", "architecture": "arm", "variant": "v7"}
REGISTER = REPO_ROOT / ".github" / "trivy-waivers" / "mariadb" / ".trivyignore.yaml"
#: The real one: run() replaces subprocess.run itself (_lib_engine.subprocess
#: is the module), so a test that runs the summarizer after a scan needs this.
_REAL_RUN = subprocess.run


def index(reg, platforms=(fx.AMD, ARM_V8, ARM_V7), attest=True, tag="v1"):
    """An index tagged *tag*: one image per platform (plus an attestation);
    (its digest, {platform manifest digest: platform})."""
    children, entries = {}, []
    for p in platforms:
        desc = fx._image(reg, None, {"test.platform": "/".join(p.values())})
        children[desc["digest"]] = p
        entries.append((desc, p))
    if attest:
        entries.append((fx._image(reg, None, {"test.attestation": "1"}), fx.ATTEST))
    return fx._index(reg, entries, tag=tag), children


def run(monkeypatch, reg, cmds, ref, out, name="x", bucket="thirdparty"):
    monkeypatch.setattr(rp.immutable, "TRANSPORT", reg)
    monkeypatch.setattr(rp._lib_engine, "locate",
                        lambda engine, **kw: rp._lib_engine.Located(engine, "binary", path=engine))
    monkeypatch.setattr(rp._lib_engine.subprocess, "run", cmds)
    for k in ("REGISTRY_USERNAME", "REGISTRY_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    return sip.main(["--ref", ref, "--name", name, "--bucket", bucket, "--out", str(out)])


def by_platform(children):
    return {"/".join(p.values()): d for d, p in children.items()}


def test_each_platform_we_ship_is_scanned_by_its_own_digest_and_nothing_else(
        monkeypatch, tmp_path, capsys):
    reg = fx.Registry()
    digest, children = index(reg)
    cmds = trp.Commands(platforms=children, findings={d: 2 for d in children})
    out = tmp_path / "trivy-x"
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x:v1@{digest}", out) == 0, capsys.readouterr()
    want = by_platform(children)
    assert cmds.scanned() == [f"{HOST}/o/x@{want['linux/amd64']}",
                              f"{HOST}/o/x@{want['linux/arm64/v8']}"]
    scan = json.loads((out / "scan.json").read_text(encoding="utf-8"))
    assert scan == {"ref": f"{HOST}/o/x:v1@{digest}", "index": digest, "register": None,
                    "platforms": [
                        {"platform": "linux/amd64", "digest": want["linux/amd64"],
                         "report": "linux-amd64.json"},
                        {"platform": "linux/arm64/v8", "digest": want["linux/arm64/v8"],
                         "report": "linux-arm64.json"}]}
    for entry in scan["platforms"]:
        report = json.loads((out / entry["report"]).read_text(encoding="utf-8"))
        assert report["Metadata"]["RepoDigests"] == [f"{HOST}/o/x@{entry['digest']}"]
    assert sorted(p.name for p in out.iterdir()) == ["linux-amd64.json", "linux-arm64.json",
                                                     "scan.json"]


def test_a_tag_only_ref_is_resolved_once_and_scanned_per_platform(monkeypatch, tmp_path, capsys):
    reg = fx.Registry()
    digest, children = index(reg, platforms=(fx.ARM, fx.AMD), attest=False, tag="4.3.3")
    cmds = trp.Commands(platforms=children)
    out = tmp_path / "o"
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x:4.3.3", out, bucket="delivered") == 0
    gets = [u for m, u, _ in reg.asked if m == "GET" and "/manifests/" in u]
    assert gets == [f"https://{HOST}/v2/o/x/manifests/4.3.3"]
    scan = json.loads((out / "scan.json").read_text(encoding="utf-8"))
    assert scan["index"] == digest
    # rp.PLATFORMS order, whatever order the index lists them in.
    assert [p["platform"] for p in scan["platforms"]] == ["linux/amd64", "linux/arm64"]


def test_the_thirdparty_register_is_the_tools_choice_and_delivered_takes_none(
        monkeypatch, tmp_path):
    assert REGISTER.is_file(), "the mariadb register this test leans on has moved"
    for bucket, register in (("thirdparty", REGISTER), ("delivered", None)):
        reg = fx.Registry()
        digest, children = index(reg)
        cmds = trp.Commands(platforms=children)
        out = tmp_path / bucket
        assert run(monkeypatch, reg, cmds, f"{HOST}/o/x@{digest}", out, name="mariadb",
                   bucket=bucket) == 0
        ignorefiles = {c[c.index("--ignorefile") + 1] if "--ignorefile" in c else None
                       for c in cmds.scans if c[1] == "image"}
        assert ignorefiles == {str(register) if register else None}, bucket
        scan = json.loads((out / "scan.json").read_text(encoding="utf-8"))
        assert scan["register"] == (register.relative_to(REPO_ROOT).as_posix() if register else None)


@pytest.mark.parametrize("platforms, needle", [
    ((fx.AMD, ARM_V7), "has no linux/arm64 image"),
    ((ARM_V8,), "has no linux/amd64 image"),
    ((fx.AMD, fx.ARM, ARM_V8), "lists linux/arm64 2 times"),
])
def test_a_platform_missing_or_ambiguous_scans_nothing(monkeypatch, tmp_path, capsys,
                                                       platforms, needle):
    reg = fx.Registry()
    digest, children = index(reg, platforms=platforms)
    cmds = trp.Commands(platforms=children)
    out = tmp_path / "o"
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x@{digest}", out) == 2
    assert needle in capsys.readouterr().err
    assert cmds.scanned() == [] and not (out / "scan.json").exists()


def test_a_single_platform_manifest_is_not_matched_to_a_platform(monkeypatch, tmp_path, capsys):
    reg = fx.Registry()
    desc = fx._image(reg, None)
    reg.manifests["v1"] = reg.manifests[desc["digest"]]
    cmds = trp.Commands()
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x:v1", tmp_path / "o") == 2
    assert "single-platform manifest" in capsys.readouterr().err
    assert cmds.scanned() == []


def test_a_ref_that_does_not_resolve_is_rc_2(monkeypatch, tmp_path, capsys):
    reg = fx.Registry()
    cmds = trp.Commands()
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x:gone", tmp_path / "o") == 2
    assert "does not resolve" in capsys.readouterr().err


def test_a_report_that_proves_nothing_leaves_no_scan_json(monkeypatch, tmp_path, capsys):
    """The index digest in RepoDigests is what Trivy writes when it was given
    the index: no proof the platform was scanned."""
    reg = fx.Registry()
    digest, children = index(reg)
    arm = by_platform(children)["linux/arm64/v8"]
    cmds = trp.Commands(platforms=children, mangle=lambda r, d: d == arm and r["Metadata"].__setitem__(
        "RepoDigests", [f"{HOST}/o/x@{digest}"]))
    out = tmp_path / "o"
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x@{digest}", out) == 2
    assert "linux/arm64/v8" in capsys.readouterr().err
    assert not (out / "scan.json").exists()


def test_a_trivy_other_than_the_pinned_one_scans_nothing(monkeypatch, tmp_path, capsys):
    reg = fx.Registry()
    digest, children = index(reg)
    cmds = trp.Commands(platforms=children, version="0.0.1")
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x@{digest}", tmp_path / "o") == 2
    assert cmds.scanned() == []


def test_a_directory_holding_reports_already_is_refused(monkeypatch, tmp_path, capsys):
    reg = fx.Registry()
    digest, children = index(reg)
    out = tmp_path / "o"
    out.mkdir()
    (out / "linux-arm64.json").write_text("{}", encoding="utf-8")
    cmds = trp.Commands(platforms=children)
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x@{digest}", out) == 2
    assert "not empty" in capsys.readouterr().err and cmds.scanned() == []


def test_a_directory_holding_reports_already_is_refused_before_the_registry_is_asked(
        monkeypatch, tmp_path):
    reg = fx.Registry()
    digest, children = index(reg)
    out = tmp_path / "o"
    out.mkdir()
    (out / "scan.json").write_text("{}", encoding="utf-8")
    assert run(monkeypatch, reg, trp.Commands(platforms=children), f"{HOST}/o/x@{digest}", out) == 2
    assert reg.asked == []


@pytest.mark.parametrize("shape", ["parent_is_file", "out_is_file"])
def test_an_out_that_cannot_be_a_directory_is_rc_2_naming_the_flag_before_any_read(
        monkeypatch, tmp_path, capsys, shape):
    """NO_ROW's reason for this tool (tests/shared/test_output_path_write_failure.py):
    the bad-path half of the write contract, held offline."""
    reg = fx.Registry()
    digest, children = index(reg)
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    out = blocker / "o" if shape == "parent_is_file" else blocker
    cmds = trp.Commands(platforms=children)
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x@{digest}", out) == 2
    err = capsys.readouterr().err
    assert "--out" in err and "Traceback" not in err and len(err.strip().splitlines()) == 1
    assert reg.asked == [] and cmds.scanned() == []


@pytest.mark.parametrize("ref, image", [
    ("mariadb:11.8.10@sha256:" + "a" * 64, "mariadb"),
    ("alpine/helm:4.3.3", "alpine/helm"),
    ("registry.example:5000/o/x:v1@sha256:" + "a" * 64, "registry.example:5000/o/x"),
    ("registry.example:5000/o/x", "registry.example:5000/o/x"),
])
def test_image_of_drops_tag_and_digest_but_not_a_port(ref, image):
    assert sip.image_of(ref) == image


def test_an_unknown_bucket_is_refused(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        sip.main(["--ref", f"{HOST}/o/x:v1", "--name", "x", "--bucket", "selfbuilt",
                  "--out", str(tmp_path / "o")])
    assert exc.value.code == 2 and "invalid choice" in capsys.readouterr().err


def test_a_name_that_is_not_a_matrix_name_is_refused(tmp_path, capsys):
    """The name picks a register path: `../x` must not reach outside it."""
    assert sip.main(["--ref", f"{HOST}/o/x:v1", "--name", "../mariadb", "--bucket", "thirdparty",
                     "--out", str(tmp_path / "o")]) == 2
    assert "not a matrix name" in capsys.readouterr().err


def test_the_summarizer_reads_the_directory_the_scan_writes(monkeypatch, tmp_path):
    """One fragment for the image: a CVE counted once across platforms, with
    the platforms it was found on, and the register scan.json names."""
    bash = shutil.which("bash")
    if bash is None or shutil.which("jq") is None:
        pytest.skip("needs bash and jq")
    reg = fx.Registry()
    digest, children = index(reg)
    want = by_platform(children)
    # amd64: CVE-2026-0, CVE-2026-1; arm64: CVE-2026-0 only.
    cmds = trp.Commands(platforms=children,
                        findings={want["linux/amd64"]: 2, want["linux/arm64/v8"]: 1})
    out = tmp_path / "trivy-mariadb"
    assert run(monkeypatch, reg, cmds, f"{HOST}/o/x@{digest}", out, name="mariadb") == 0
    summarize = [bash, str(REPO_ROOT / "scripts" / "ops" / "summarize_trivy_cve.sh"),
                 "mariadb", str(out)]
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "WAIVER_TODAY": "2026-12-11"}
    # scan.json names the register repo-relative: the workflow runs the
    # summarizer from the checkout root. Run anywhere else, it must fail loud
    # on the register, not drop the waiver line.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    proc = _REAL_RUN(summarize, cwd=elsewhere, capture_output=True, encoding="utf-8",
                          timeout=60, env=env)
    assert proc.returncode != 0 and "waiver register" in proc.stderr
    root = tmp_path / "checkout"
    (root / REGISTER.relative_to(REPO_ROOT)).parent.mkdir(parents=True)
    shutil.copyfile(REGISTER, root / REGISTER.relative_to(REPO_ROOT))
    proc = _REAL_RUN(summarize, cwd=root, capture_output=True, encoding="utf-8",
                          timeout=60, env=env)
    assert proc.returncode == 0, proc.stderr
    frag = (root / "frag-mariadb.txt").read_text(encoding="utf-8")
    assert frag.splitlines()[0] == "mariadb\t2"
    assert "| HIGH | CVE-2026-0 | pkg 1 → 2 | all |" in frag
    assert "| HIGH | CVE-2026-1 | pkg 1 → 2 | linux/amd64 |" in frag
    assert "(scanned linux/amd64, linux/arm64/v8)" in frag
    assert "waived by `.github/trivy-waivers/mariadb/.trivyignore.yaml`" in frag


@pytest.mark.parametrize("ref, hub", [
    ("mariadb:11.8.10", True), ("docker.io/alpine/helm:4.3.3", True),
    ("quay.io/o/x:v1", False), ("ghcr.io/vencil/da-tools:v2.9.0", False),
])
def test_docker_hub_is_read_with_the_account_and_nothing_else_is(monkeypatch, ref, hub):
    """The Docker Hub account goes to Docker Hub only, and first: an
    anonymous read there counts against the shared runner IP's limit."""
    monkeypatch.setenv("DOCKERHUB_USERNAME", "u")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "t")
    repo, _ = sip.repository(ref, 5)
    assert (repo.credentials is not None, repo.credentials_first) == (hub, hub)


def test_a_half_given_docker_hub_account_is_refused(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DOCKERHUB_USERNAME", "u")
    monkeypatch.delenv("DOCKERHUB_TOKEN", raising=False)
    assert sip.main(["--ref", "mariadb:1", "--name", "x", "--bucket", "thirdparty",
                     "--out", str(tmp_path / "o")]) == 2
    assert "DOCKERHUB_TOKEN" in capsys.readouterr().err


def test_without_an_account_docker_hub_is_read_anonymously(monkeypatch):
    for k in ("DOCKERHUB_USERNAME", "DOCKERHUB_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    repo, _ = sip.repository("mariadb:1", 5)
    assert repo.credentials is None and repo.credentials_first is False
