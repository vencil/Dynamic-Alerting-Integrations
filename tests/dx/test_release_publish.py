"""Tests for scripts/tools/dx/release_publish.py (#3848).

The registry is the scripted transport of test_check_release_immutable.py
(no network); docker / cosign / helm / gh are a recorded fake of
`subprocess.run`, so every test can assert exactly which commands a decision
led to — above all, that a skip or a violation runs none of them.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# The fakes first: loading them registers check_release_immutable, which the
# wrapper then imports — one module object for both.
fx = _load("_immutable_fixtures", REPO_ROOT / "tests" / "dx" / "test_check_release_immutable.py")
rp = _load("release_publish", REPO_ROOT / "scripts" / "tools" / "dx" / "release_publish.py")

SHA, OTHER, CANDIDATE, HOST = fx.SHA, fx.OTHER, fx.CANDIDATE, fx.HOST
IMG = f"{HOST}/o/x"


class Commands:
    """Fake subprocess.run: records argv; answers `imagetools inspect` with
    the digest last written to that tag; `fail` maps argv[:2] → rc.

    `trivy` is faked too, and recorded apart (`scans`, with its keyword
    arguments in `trivy_kw`) so `calls` stays the list of publishing
    commands: `trivy image … <ref>` writes a JSON report for the digest in
    <ref>, naming it and the os/arch `platforms` maps it to, with
    `findings[digest]` HIGH vulnerabilities, and exits 1 iff there are any —
    `trivy_rc` overrides the rc, `mangle(report, digest)` edits the report."""

    def __init__(self, fail=None, inspect=None, releases=None, assets=None, list_rc=0,
                 platforms=None, findings=None, trivy_rc=None, mangle=None, version=None):
        self.calls: list[list[str]] = []
        self.order: list[str] = []          # argv[0] of every command, trivy included
        self.scans: list[list[str]] = []
        self.trivy_kw: list[dict] = []
        self.tags: dict[str, str] = {}
        self.fail = fail or {}
        self.inspect = inspect
        self.releases = releases if releases is not None else []
        self.assets = assets
        self.list_rc = list_rc
        self.platforms = platforms or {}
        self.findings = findings or {}
        self.trivy_rc = trivy_rc or {}
        self.mangle = mangle
        self.version = version or rp.trivy_pin()
        self.stderr = ""
        self.no_report = set()                  # digests trivy writes no report for

    def _trivy(self, argv, kw):
        self.scans.append(list(argv))
        self.trivy_kw.append(dict(kw, workdir_files=sorted(os.listdir(kw["cwd"]))))
        if argv[1:] == ["--version"]:
            return 0, f"Version: {self.version}\nVulnerability DB:\n  Version: 2\n"
        ref = argv[-1]
        digest = ref.split("@", 1)[1]
        p = self.platforms.get(digest, {})
        n = self.findings.get(digest, 0)
        report = {"SchemaVersion": 2, "ArtifactName": ref,
                  "Metadata": {"RepoDigests": [ref],
                               "ImageConfig": {"os": p.get("os"), "architecture": p.get("architecture")}},
                  "Results": [{"Target": "x", "Vulnerabilities": [
                      {"VulnerabilityID": f"CVE-2026-{i}", "Severity": "HIGH", "PkgName": "pkg",
                       "InstalledVersion": "1", "FixedVersion": "2"} for i in range(n)] or None}]}
        if self.mangle:
            self.mangle(report, digest)
        if digest not in self.no_report:
            Path(argv[argv.index("--output") + 1]).write_text(json.dumps(report), encoding="utf-8")
        return self.trivy_rc.get(digest, 1 if n else 0), ""

    def __call__(self, argv, **kw):
        assert kw.get("timeout"), "every command needs a timeout"
        self.order.append(argv[0])
        if argv[0] == "trivy":
            rc, out = self._trivy(argv, kw)
            return subprocess.CompletedProcess(argv, rc, out, self.stderr)
        self.calls.append(list(argv))
        out = ""
        rc = self.fail.get(tuple(argv[:2]), 0)
        if argv[:4] == ["docker", "buildx", "imagetools", "create"]:
            self.tags[argv[5]] = argv[6].split("@", 1)[1]
        elif argv[:4] == ["docker", "buildx", "imagetools", "inspect"]:
            out = self.inspect if self.inspect is not None else self.tags.get(argv[4], "")
        elif argv[:3] == ["gh", "release", "list"]:
            rc, out = self.list_rc, json.dumps([{"tagName": t} for t in self.releases])
        elif argv[:3] == ["gh", "release", "view"]:
            out = json.dumps({"assets": [a if isinstance(a, dict) else {"name": a, "state": "uploaded"}
                                         for a in self.assets or []]})
        return subprocess.CompletedProcess(argv, rc, out + "\n", "boom" if rc else "")

    def verbs(self) -> list[str]:
        return [" ".join(c[:4]) for c in self.calls]

    def scanned(self) -> list[str]:
        """The refs `trivy image` was given, in order."""
        return [c[-1] for c in self.scans if c[1] == "image"]


def candidate(reg, platforms=(fx.AMD, fx.ARM), attest=True):
    """Put a candidate index (one image per platform, plus an attestation)
    into *reg*, untagged, as the build step leaves it; (its digest,
    {platform manifest digest: platform})."""
    children, entries = {}, []
    for p in platforms:
        desc = fx._image(reg, SHA, {"test.platform": "/".join(p.values())})
        children[desc["digest"]] = p
        entries.append((desc, p))
    if attest:
        entries.append((fx._image(reg, None, {"test.attestation": "1"}), fx.ATTEST))
    return fx._index(reg, entries, tag=None), children


@pytest.fixture(autouse=True)
def _fake_helm(monkeypatch):
    monkeypatch.setattr(rp.immutable, "HELM_SHOW_CHART", fx.fake_helm_show_chart)


@pytest.fixture
def env(tmp_path, monkeypatch):
    out = tmp_path / "github_output"
    out.write_text("", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_REF", "refs/tags/tools/v1.0.0")
    for k in ("REGISTRY_USERNAME", "REGISTRY_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    return out


def _run_image(monkeypatch, reg, cmds, *extra, tags=("v1.0.0", "latest"), digest=CANDIDATE,
               image=IMG):
    monkeypatch.setattr(rp.immutable, "TRANSPORT", reg)
    monkeypatch.setattr(rp, "RUN", cmds)
    # trivy runs through _lib_engine (a registered engine, #3898): found on
    # PATH as `trivy`, started with _lib_engine's own subprocess.run.
    monkeypatch.setattr(rp._lib_engine, "locate",
                        lambda engine, **kw: rp._lib_engine.Located(engine, "binary", path=engine))
    monkeypatch.setattr(rp._lib_engine.subprocess, "run", cmds)
    argv = ["image", "--image", image, "--digest", digest, "--revision", SHA]
    for t in tags:
        argv += ["--tag", t]
    return rp.main(argv + list(extra))


# ── image ───────────────────────────────────────────────────────────────────

def _publishable(**kw):
    """A registry holding an unpublished version and its candidate index; the
    candidate's digest; a Commands that knows the candidate's platforms."""
    reg = fx.Registry()
    digest, children = candidate(reg)
    return reg, digest, Commands(platforms=children, **kw)


def test_first_publish_scans_signs_then_writes_latest_first_and_the_version_last(
        env, monkeypatch, capsys):
    reg, digest, cmds = _publishable()
    assert _run_image(monkeypatch, reg, cmds, "--sign", digest=digest) == 0
    assert cmds.calls[0] == ["cosign", "sign", "--yes", f"{IMG}@{digest}"]
    assert cmds.calls[1][:3] == ["cosign", "verify", "--certificate-identity"]
    assert cmds.calls[1][-1] == f"{IMG}@{digest}"
    first_publish = cmds.order.index("cosign")
    assert set(cmds.order[:first_publish]) == {"trivy"} and len(cmds.scanned()) == 2, \
        "every platform is scanned before anything is signed"
    creates = [c[5] for c in cmds.calls if c[3:4] == ["create"]]
    assert creates == [f"{IMG}:latest", f"{IMG}:v1.0.0"], "the version must be written last"
    assert sum(c[3:4] == ["inspect"] for c in cmds.calls) == 2, "each tag is read back"
    assert env.read_text(encoding="utf-8") == f"publish=true\ndigest={digest}\n"
    capsys.readouterr()


def test_without_sign_nothing_is_signed(env, monkeypatch, capsys):
    reg, digest, cmds = _publishable()
    assert _run_image(monkeypatch, reg, cmds, digest=digest) == 0
    assert not any(c[0] == "cosign" for c in cmds.calls)
    capsys.readouterr()


def test_already_published_from_this_commit_writes_nothing_and_leaves_latest(env, monkeypatch, capsys):
    reg = fx.Registry()
    index = fx._index(reg, [(fx._image(reg, SHA), fx.AMD)])
    cmds = Commands()
    assert _run_image(monkeypatch, reg, cmds, "--sign") == 0
    assert cmds.calls == [], "a skip must not sign, promote or touch latest"
    assert cmds.scans == [], "nothing is published, so nothing is scanned"
    assert env.read_text(encoding="utf-8") == f"publish=false\ndigest={index}\n"
    capsys.readouterr()


@pytest.mark.parametrize("revision", [OTHER, None], ids=["other-commit", "no-label"])
def test_published_from_anything_else_is_rc_1_and_writes_nothing(env, monkeypatch, capsys, revision):
    reg = fx.Registry()
    fx._index(reg, [(fx._image(reg, revision), fx.AMD)])
    cmds = Commands()
    assert _run_image(monkeypatch, reg, cmds, "--sign") == 1
    assert cmds.calls == [] and env.read_text(encoding="utf-8") == ""
    capsys.readouterr()


def test_a_version_published_under_one_tag_but_not_another_is_rc_1(env, monkeypatch, capsys):
    reg = fx.Registry()
    fx._index(reg, [(fx._image(reg, SHA), fx.AMD)], tag="v1.0.0")
    cmds = Commands()
    assert _run_image(monkeypatch, reg, cmds, tags=("v1.0.0", "v1.0", "latest")) == 1
    assert cmds.calls == []
    capsys.readouterr()


def test_every_versioned_tag_is_checked_not_only_the_first(env, monkeypatch, capsys):
    reg = fx.Registry()
    fx._index(reg, [(fx._image(reg, OTHER), fx.AMD)], tag="v1")
    cmds = Commands()
    assert _run_image(monkeypatch, reg, cmds, tags=("v1.0.0", "v1", "latest")) == 1
    assert cmds.calls == []
    capsys.readouterr()


@pytest.mark.parametrize("cmds, why", [
    (dict(fail={("cosign", "sign"): 1}), "sign fails"),
    (dict(fail={("cosign", "verify"): 1}), "the signature does not verify"),
    (dict(fail={("docker", "buildx"): 1}), "imagetools fails"),
    (dict(inspect="sha256:" + "f" * 64), "read-back differs"),
], ids=["sign", "verify", "imagetools", "read-back"])
def test_a_failing_or_unverified_publish_is_rc_2(env, monkeypatch, capsys, cmds, why):
    reg, digest, c = _publishable(**cmds)
    assert _run_image(monkeypatch, reg, c, "--sign", digest=digest) == 2, why
    assert env.read_text(encoding="utf-8") == ""
    if "sign" in why:
        assert not any(x[:2] == ["docker", "buildx"] for x in c.calls), "promoted unsigned"
    capsys.readouterr()


def test_a_registry_without_an_answer_publishes_nothing(env, monkeypatch, capsys):
    reg = fx.Registry()
    reg.override["/manifests/v1.0.0"] = (503, fx._headers(), b"")
    cmds = Commands()
    assert _run_image(monkeypatch, reg, cmds) == 2 and cmds.calls == []
    capsys.readouterr()


@pytest.mark.parametrize("argv", [
    ["--tag", "latest"],                                   # no version at all
    ["--tag", "v1", "--tag", "v1"],
    ["--tag", "bad tag"],
], ids=["only-latest", "duplicate", "bad-tag"])
def test_unusable_tags_are_rc_2(env, monkeypatch, capsys, argv):
    monkeypatch.setattr(rp, "RUN", Commands())
    monkeypatch.setattr(rp.immutable, "TRANSPORT", fx.Registry())
    assert rp.main(["image", "--image", IMG, "--digest", CANDIDATE, "--revision", SHA, *argv]) == 2
    assert rp.main(["image", "--image", IMG + ":v1", "--digest", CANDIDATE, "--revision", SHA,
                    "--tag", "v1"]) == 2
    assert rp.main(["image", "--image", IMG, "--digest", "sha256:x", "--revision", SHA,
                    "--tag", "v1"]) == 2
    capsys.readouterr()


def test_a_new_repository_answered_as_measured_on_ghcr_is_a_first_publish(env, monkeypatch, capsys):
    """Measured 2026-11-13 (Actions run 43448765258, GITHUB_TOKEN with
    packages: write): for a repository that does not exist, the credentialed
    token request is 200 and the manifest 404 MANIFEST_UNKNOWN (not
    NAME_UNKNOWN). Anonymously the token service refuses (403 DENIED)."""
    monkeypatch.setenv("REGISTRY_USERNAME", "actor")
    monkeypatch.setenv("REGISTRY_PASSWORD", "token")
    reg = fx.Registry()
    digest, children = candidate(reg)
    cmds = Commands(platforms=children)
    new_repo = fx._ghcr_new_repository(reg, code="MANIFEST_UNKNOWN")

    def transport(method, url, headers, timeout):
        # The build step has pushed the candidate (by digest) into the new
        # repository; its version tags are still unknown.
        if "/manifests/sha256:" in url or "/blobs/" in url:
            return reg(method, url, headers, timeout)
        return new_repo(method, url, headers, timeout)

    assert _run_image(monkeypatch, transport, cmds, digest=digest) == 0
    assert env.read_text(encoding="utf-8").startswith("publish=true\n")
    capsys.readouterr()


# ── the scan: every platform, by its own digest (#3898) ──────────────────────

def _scan_run(monkeypatch, capsys, reg, digest, cmds, image=IMG):
    rc = _run_image(monkeypatch, reg, cmds, "--sign", digest=digest, image=image)
    return rc, capsys.readouterr()


def test_every_platform_is_scanned_by_its_own_digest_and_the_attestation_is_not(
        env, monkeypatch, capsys):
    reg, digest, cmds = _publishable()
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 0
    assert sorted(cmds.scanned()) == sorted(f"{IMG}@{d}" for d in cmds.platforms), \
        "each platform manifest, by its digest — not the index, not the attestation"


@pytest.mark.parametrize("arch", ["amd64", "arm64"])
def test_a_finding_on_one_platform_only_blocks_the_whole_release(env, monkeypatch, capsys, arch):
    """The #3898 shape: Trivy given the index saw amd64 only, so an
    arm64-only finding shipped. Either platform alone must stop it."""
    reg, digest, cmds = _publishable()
    (child,) = [d for d, p in cmds.platforms.items() if p["architecture"] == arch]
    cmds.findings[child] = 2
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 1
    assert cmds.calls == [], "a finding signs nothing and writes no tag"
    assert env.read_text(encoding="utf-8") == ""
    assert f"linux/{arch}" in out.err and "CVE-2026-1" in out.out
    assert len(cmds.scanned()) == 2, "the other platform is still scanned and reported"


@pytest.mark.parametrize("mangle, needle", [
    (lambda r, d: r["Metadata"].__setitem__("RepoDigests", [f"{IMG}@sha256:" + "e" * 64]),
     "the report names"),
    (lambda r, d: r["Metadata"].__setitem__("RepoDigests", []), "the report names"),
    (lambda r, d: r["Metadata"]["ImageConfig"].__setitem__("architecture", "amd64"),
     "was asked for"),
    (lambda r, d: r.pop("Metadata"), "has no Metadata"),
    (lambda r, d: r.__setitem__("Results", ["x"]), "not an object"),
], ids=["other-digest", "no-digest", "other-arch", "no-metadata", "bad-results"])
def test_a_report_that_does_not_prove_what_was_scanned_is_rc_2(env, monkeypatch, capsys,
                                                              mangle, needle):
    """Trivy handed an index with --platform names the INDEX digest in its
    report (measured, v0.74.0): a report must name the platform digest and
    its os/arch, or it proves nothing about that platform."""
    reg, digest, cmds = _publishable(mangle=mangle)
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 2 and cmds.calls == [], out.err
    assert needle in out.err


@pytest.mark.parametrize("rc_for, findings, needle", [
    (0, 1, "disagree"),          # findings, yet rc 0: the exit code no longer gates
    (1, 0, "disagree"),          # rc 1 and a clean report
    (2, 0, "trivy exited 2"),
], ids=["findings-rc0", "clean-rc1", "rc2"])
def test_an_exit_code_that_is_not_the_reports_verdict_is_rc_2(env, monkeypatch, capsys,
                                                              rc_for, findings, needle):
    reg, digest, cmds = _publishable()
    child = next(iter(cmds.platforms))
    cmds.findings[child], cmds.trivy_rc[child] = findings, rc_for
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 2 and cmds.calls == [] and needle in out.err


def test_a_fatal_trivy_error_is_rc_2_and_says_why(env, monkeypatch, capsys):
    """Measured, v0.74.0: a fatal error (registry DENIED, DB download failed,
    image not found) exits 1 — the finding code — and writes no report. That
    is no verdict, and the operator must see trivy's own reason."""
    reg, digest, cmds = _publishable()
    child = next(iter(cmds.platforms))
    cmds.no_report.add(child)
    cmds.trivy_rc[child] = 1
    cmds.stderr = "FATAL\tFatal error\trun error: remote error: DENIED: denied"
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 2 and cmds.calls == []
    assert "no readable report" in out.err and "DENIED: denied" in out.err


def test_no_trivy_on_path_is_rc_2(env, monkeypatch, capsys):
    """The real _lib_engine.locate, on a PATH without trivy."""
    reg, digest, cmds = _publishable()
    monkeypatch.setattr(rp.immutable, "TRANSPORT", reg)
    monkeypatch.setattr(rp, "RUN", cmds)
    monkeypatch.setattr(rp._lib_engine.shutil, "which", lambda name: None)
    monkeypatch.setattr(rp._lib_engine, "_on_path_not_executable", lambda name: None)
    rc = rp.main(["image", "--image", IMG, "--digest", digest, "--revision", SHA,
                  "--tag", "v1.0.0", "--sign"])
    out = capsys.readouterr()
    assert rc == 2 and cmds.calls == [] and "trivy is not available" in out.err


def test_a_trivy_other_than_the_pinned_one_scans_nothing(env, monkeypatch, capsys):
    reg, digest, cmds = _publishable(version="0.69.3")
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 2 and cmds.scanned() == [] and cmds.calls == []
    assert f"not the pinned {rp.trivy_pin()}" in out.err


def test_the_scan_cannot_be_configured_from_outside(env, monkeypatch, capsys):
    """No TRIVY_* variable reaches trivy (TRIVY_SEVERITY=LOW, TRIVY_EXIT_CODE=0
    or a TRIVY_IGNOREFILE would each move the gate), and it runs in an empty
    directory, so a trivy.yaml / trivy-secret.yaml / .trivyignore in the
    checkout it was started from is never read."""
    for k, v in {"TRIVY_SEVERITY": "LOW", "TRIVY_EXIT_CODE": "0", "trivy_scanners": "secret",
                 "TRIVY_IGNOREFILE": "/x", "GITHUB_TOKEN": "t", "GH_TOKEN": "t"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(REPO_ROOT)
    reg, digest, cmds = _publishable()
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 0
    for kw in cmds.trivy_kw:
        assert not [k for k in kw["env"] if k.upper().startswith("TRIVY_")]
        assert not {"GITHUB_TOKEN", "GH_TOKEN"} & set(kw["env"]), \
            "trivy sends $GITHUB_TOKEN to ghcr.io as credentials (measured)"
        assert Path(kw["cwd"]).resolve() != REPO_ROOT.resolve()
    assert cmds.trivy_kw[0]["workdir_files"] == [], "the working directory starts empty"


def test_the_scan_filter_is_passed_as_flags(env, monkeypatch, capsys):
    reg, digest, cmds = _publishable()
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 0
    for argv in (c for c in cmds.scans if c[1] == "image"):
        assert argv[argv.index("--exit-code") + 1] == "1"
        assert argv[argv.index("--severity") + 1] == rp.SCAN_FILTER["severity"] == "CRITICAL,HIGH"
        assert "--ignore-unfixed" in argv
        assert argv[argv.index("--image-src") + 1] == "remote", \
            "the registry's manifest, never a daemon's copy"
        assert not [a for a in argv if a.startswith("--scanners") or a.startswith("--skip")]


def test_a_filter_key_the_scan_cannot_express_refuses_to_scan(env, monkeypatch, capsys):
    monkeypatch.setitem(rp.SCAN_FILTER, "scanners", "vuln")
    reg, digest, cmds = _publishable()
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 2 and cmds.scanned() == [] and "has no trivy flag" in out.err


def test_an_image_reads_its_own_waiver_register_and_no_other(env, monkeypatch, capsys):
    """components/<image>/.trivyignore.yaml, derived from the image name —
    nothing the workflow passes can point the gate at another register."""
    reg = fx.Registry(repo="o/da-tools")
    digest, children = candidate(reg)
    cmds = Commands(platforms=children)
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds, image=f"{HOST}/o/da-tools")
    assert rc == 0
    want = str(REPO_ROOT / "components" / "da-tools" / ".trivyignore.yaml")
    for argv in (c for c in cmds.scans if c[1] == "image"):
        assert argv[argv.index("--ignorefile") + 1] == want
    reg, digest, cmds = _publishable()          # image `x`: no register of its own
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 0 and not any("--ignorefile" in c for c in cmds.scans)


def test_a_single_platform_candidate_is_scanned_as_itself(env, monkeypatch, capsys):
    reg = fx.Registry()
    desc = fx._image(reg, SHA)
    cmds = Commands()
    rc, _ = _scan_run(monkeypatch, capsys, reg, desc["digest"], cmds)
    assert rc == 0 and cmds.scanned() == [f"{IMG}@{desc['digest']}"]


@pytest.mark.parametrize("build, needle", [
    (lambda reg: ("sha256:" + "d" * 64, {}), "not in the registry"),
    (lambda reg: candidate(reg, platforms=()), "lists no platform image"),
    (lambda reg: (fx._index(reg, [({"digest": "sha256:" + "1" * 64, "size": 1}, {"os": "linux"})],
                            tag=None), {}), "no os/architecture"),
], ids=["absent", "only-attestation", "entry-without-arch"])
def test_a_candidate_with_nothing_provable_to_scan_is_rc_2(env, monkeypatch, capsys, build, needle):
    reg = fx.Registry()
    digest, children = build(reg)
    cmds = Commands(platforms=children)
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds)
    assert rc == 2 and cmds.calls == [] and needle in out.err


# ── chart ───────────────────────────────────────────────────────────────────

class Push:
    """Fake `helm push`: records the call and, unless *lands* is False,
    puts the archive into the fake registry the way a real push would."""

    def __init__(self, reg, lands=True):
        self.reg, self.lands, self.calls = reg, lands, []

    def __call__(self, tgz, oci_registry):
        self.calls.append([tgz, oci_registry])
        if self.lands:
            files = rp.immutable.chart_files(Path(tgz).read_bytes())
            fx._publish_chart(self.reg, files)
        return "Pushed\n"


def _run_chart(monkeypatch, tmp_path, reg, files, lands=True):
    monkeypatch.setattr(rp.immutable, "TRANSPORT", reg)
    push = Push(reg, lands)
    monkeypatch.setattr(rp, "HELM_PUSH", push)
    tgz = tmp_path / "demo-1.2.3+build.1.tgz"
    tgz.write_bytes(fx._tgz(files))
    return rp.main(["chart", "--tgz", str(tgz), "--registry", f"oci://{HOST}/o/charts"]), tgz, push


def test_chart_absent_is_pushed_and_read_back(env, monkeypatch, tmp_path, capsys):
    rc, tgz, push = _run_chart(monkeypatch, tmp_path, fx.Registry("o/charts/demo"), fx.BASE)
    assert rc == 0 and push.calls == [[str(tgz), f"oci://{HOST}/o/charts"]]
    assert env.read_text(encoding="utf-8") == "publish=true\n"
    assert "read back" in capsys.readouterr().out


def test_a_push_that_does_not_land_is_rc_2(env, monkeypatch, tmp_path, capsys):
    """helm exiting 0 is not the proof: the registry must hold the package after."""
    rc, _, push = _run_chart(monkeypatch, tmp_path, fx.Registry("o/charts/demo"), fx.BASE, lands=False)
    assert rc == 2 and len(push.calls) == 1 and env.read_text(encoding="utf-8") == ""
    capsys.readouterr()


def test_chart_already_published_the_same_is_not_pushed(env, monkeypatch, tmp_path, capsys):
    reg = fx.Registry("o/charts/demo")
    fx._publish_chart(reg, fx.BASE)
    rc, _, push = _run_chart(monkeypatch, tmp_path, reg, fx.BASE)
    assert rc == 0 and push.calls == [] and env.read_text(encoding="utf-8") == "publish=false\n"
    capsys.readouterr()


def test_chart_already_published_different_is_rc_1_and_not_pushed(env, monkeypatch, tmp_path, capsys):
    reg = fx.Registry("o/charts/demo")
    fx._publish_chart(reg, fx.BASE)
    rc, _, push = _run_chart(monkeypatch, tmp_path, reg, {**fx.BASE, "demo/values.yaml": b"x: 2\n"})
    assert rc == 1 and push.calls == []
    capsys.readouterr()


# ── Release assets ──────────────────────────────────────────────────────────

@pytest.fixture
def files(tmp_path):
    out = []
    for name in ("b.zip", "a.tar.gz"):
        p = tmp_path / name
        p.write_bytes(name.encode())
        out.append(str(p))
    return out


_SIGNED = ("SHA256SUMS", "SHA256SUMS.sigstore.json")


def _assets(monkeypatch, cmds, files):
    monkeypatch.setattr(rp, "RUN", cmds)
    return rp.main(["assets", "--tag", "tools/v1.0.0", "--title", "t", *files])


def test_no_release_creates_it_and_uploads_everything_without_clobber(env, monkeypatch, files, capsys):
    cmds = Commands(releases=[])
    assert _assets(monkeypatch, cmds, files) == 0
    # The list is signed and verified before the Release exists.
    assert [c[:3] for c in cmds.calls[:4]] == [
        ["gh", "release", "list"], ["cosign", "sign-blob", "--yes"],
        ["cosign", "verify-blob", "--certificate-identity"], ["gh", "release", "create"]]
    upload = cmds.calls[4]
    assert upload[:6] == ["gh", "release", "upload", "tools/v1.0.0", *files]
    assert [Path(f).name for f in upload[6:]] == ["SHA256SUMS", "SHA256SUMS.sigstore.json"]
    assert not any("--clobber" in c for c in cmds.calls)
    capsys.readouterr()


def test_a_release_with_none_of_the_assets_gets_them_all(env, monkeypatch, files, capsys):
    cmds = Commands(releases=["tools/v1.0.0"], assets=["notes.md"])
    assert _assets(monkeypatch, cmds, files) == 0
    assert cmds.calls[-1][:3] == ["gh", "release", "upload"]
    assert not any(c[:3] == ["gh", "release", "create"] for c in cmds.calls)
    capsys.readouterr()


def test_a_release_with_all_assets_is_left_alone(env, monkeypatch, files, capsys):
    cmds = Commands(releases=["tools/v1.0.0"], assets=["a.tar.gz", "b.zip", *_SIGNED, "x"])
    assert _assets(monkeypatch, cmds, files) == 0
    assert [c[:3] for c in cmds.calls] == [["gh", "release", "list"], ["gh", "release", "view"]]
    assert env.read_text(encoding="utf-8") == "publish=false\n"
    capsys.readouterr()


def test_a_partial_asset_set_is_rc_1_and_uploads_nothing(env, monkeypatch, files, capsys):
    cmds = Commands(releases=["tools/v1.0.0"], assets=["a.tar.gz"])
    assert _assets(monkeypatch, cmds, files) == 1
    assert not any(c[:3] == ["gh", "release", "upload"] for c in cmds.calls)
    assert "delete-asset" in capsys.readouterr().err


def test_assets_that_cannot_be_listed_or_read_are_rc_2(env, monkeypatch, files, capsys):
    assert _assets(monkeypatch, Commands(list_rc=1), files) == 2
    assert _assets(monkeypatch, Commands(releases=[f"t{i}" for i in range(1000)]), files) == 2
    assert _assets(monkeypatch, Commands(), [*files, files[0] + ".missing"]) == 2
    assert _assets(monkeypatch, Commands(), [*files, files[0]]) == 2   # a name twice
    capsys.readouterr()


def test_an_asset_whose_upload_did_not_complete_is_not_present(env, monkeypatch, files, capsys):
    """gh lists an interrupted upload with a state other than `uploaded`."""
    cmds = Commands(releases=["tools/v1.0.0"],
                    assets=["a.tar.gz", *_SIGNED, {"name": "b.zip", "state": "starter"}])
    assert _assets(monkeypatch, cmds, files) == 1
    assert not any(c[:3] == ["gh", "release", "upload"] for c in cmds.calls)
    assert "not fully uploaded" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["sign-blob", "verify-blob"])
def test_a_list_that_cannot_be_signed_or_verified_publishes_nothing(
        env, monkeypatch, files, capsys, command):
    cmds = Commands(fail={("cosign", command): 1})
    assert _assets(monkeypatch, cmds, files) == 2
    assert not any(c[2] in ("create", "upload") for c in cmds.calls if c[0] == "gh")
    capsys.readouterr()


# ── signing ─────────────────────────────────────────────────────────────────

def test_signing_check_signs_and_verifies_as_a_customer_would(env, monkeypatch, capsys):
    cmds = Commands()
    monkeypatch.setattr(rp, "RUN", cmds)
    assert rp.main(["signing-check"]) == 0
    sign, verify = cmds.calls
    assert sign[:4] == ["cosign", "sign-blob", "--yes", "--bundle"]
    assert verify[:6] == [
        "cosign", "verify-blob", "--certificate-identity",
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml"
        "@refs/tags/tools/v1.0.0",
        "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com"]
    assert verify[7:] == sign[4:]
    capsys.readouterr()


@pytest.mark.parametrize("ref", ["", "refs/heads/main"])
def test_signing_outside_a_tag_run_is_rc_2(env, monkeypatch, capsys, ref):
    monkeypatch.setenv("GITHUB_REF", ref)
    cmds = Commands()
    monkeypatch.setattr(rp, "RUN", cmds)
    assert rp.main(["signing-check"]) == 2 and cmds.calls == []
    assert "GITHUB_REF" in capsys.readouterr().err


def test_the_pinned_cosign_signs_and_verifies_a_checksum_list(tmp_path, monkeypatch, files):
    """The real cosign, with the calls a release makes, a local key in place of
    the GitHub identity and no transparency log (nothing leaves this machine).
    CI installs toolchain/cosign.env's cosign and sets VIBE_REQUIRE_COSIGN."""
    if shutil.which("cosign") is None:
        assert os.environ.get("VIBE_REQUIRE_COSIGN") != "1", "VIBE_REQUIRE_COSIGN=1 but no cosign on PATH"
        pytest.skip("no cosign (bash scripts/ops/install_tool.sh cosign)")
    monkeypatch.setattr(rp, "RUN", subprocess.run)
    monkeypatch.setenv("COSIGN_PASSWORD", "")
    monkeypatch.setenv("HOME", str(tmp_path))
    for proxy in ("HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(proxy, "http://127.0.0.1:9")
    monkeypatch.chdir(tmp_path)
    rp._run(["cosign", "generate-key-pair"], timeout=60)
    rp._run(["cosign", "signing-config", "create", "--out", "offline.json"], timeout=60)
    sums, bundle = tmp_path / rp.CHECKSUMS, tmp_path / rp.BUNDLE
    rp.write_checksums([Path(f) for f in files], sums)
    assert [ln.split("  ")[1] for ln in sums.read_text(encoding="utf-8").splitlines()] == [
        "a.tar.gz", "b.zip"]
    verify = ("--key", "cosign.pub", "--insecure-ignore-tlog")
    rp.sign_file(sums, bundle, ("--key", "cosign.key", "--signing-config", "offline.json"), verify)

    sums.write_text(sums.read_text(encoding="utf-8").replace("a.tar.gz", "c.tar.gz"), encoding="utf-8")
    with pytest.raises(rp.CallerError):
        rp._run(["cosign", "verify-blob", *verify, "--bundle", str(bundle), str(sums)], timeout=60)


# ── $GITHUB_OUTPUT through the operator entry (#3981) ────────────────────────

def test_an_unwritable_github_output_is_rc2_one_line(env, tmp_path, monkeypatch, capsys):
    """The write comes after the publish, through check_release_immutable's
    write_output: was a traceback ('unexpected internal error'). A directory
    stands in for the unwritable file."""
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path))
    with pytest.raises(SystemExit) as caught:
        reg, digest, cmds = _publishable()
        _run_image(monkeypatch, reg, cmds, digest=digest)
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert f"cannot write {tmp_path}" in err and "Traceback" not in err
