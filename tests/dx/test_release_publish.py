"""Tests for scripts/tools/dx/release_publish.py (ADR-505).

The registry is scripted (_fake_registry, no network); docker / cosign / helm /
gh / git are a recorded fake of `subprocess.run`. For `publish` the fake keeps
what each command did (World), so a test can stop the job anywhere, run it
again, and read the result.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import _fake_registry as fx
import release_publish as rp

REPO_ROOT = Path(__file__).resolve().parents[2]
SHA, HOST = fx.SHA, fx.HOST
IMAGE = "da-portal"
REPO = f"vencil/{IMAGE}"
IMG = f"{HOST}/{REPO}"


class Commands:
    """Fake subprocess.run: records argv; answers `imagetools inspect` with
    the digest last written to that tag; `fail` maps argv[:2] → rc.

    `trivy` is faked too, and recorded apart (`scans`, with its keyword
    arguments in `trivy_kw`) so `calls` stays the list of publishing
    commands: `trivy image … <ref>` writes a JSON report for the digest in
    <ref>, naming it and the os/arch `platforms` maps it to, with
    `findings[digest]` HIGH vulnerabilities, and exits 1 iff there are any —
    `trivy_rc` overrides the rc, `mangle(report, digest)` edits the report."""

    def __init__(self, fail=None, inspect=None, platforms=None, findings=None, trivy_rc=None, mangle=None, version=None):
        self.calls: list[list[str]] = []
        self.order: list[str] = []          # argv[0] of every command, trivy included
        self.scans: list[list[str]] = []
        self.trivy_kw: list[dict] = []
        self.tags: dict[str, str] = {}
        self.fail = fail or {}
        self.inspect = inspect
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
        return subprocess.CompletedProcess(argv, rc, out + "\n", "boom" if rc else "")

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
def _no_credentials(monkeypatch):
    for k in ("REGISTRY_USERNAME", "REGISTRY_PASSWORD"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def env(tmp_path):
    return tmp_path / "digests"


# ── the scan: every platform, by its own digest (#3898) ──────────────────────

def _publishable(**kw):
    """A registry holding a candidate index; its digest; a Commands that knows
    the candidate's platforms."""
    reg = fx.Registry(REPO)
    digest, children = candidate(reg)
    return reg, digest, Commands(platforms=children, **kw)


def _use(monkeypatch, reg, cmds):
    monkeypatch.setattr(rp, "TRANSPORT", reg)
    monkeypatch.setattr(rp, "RUN", cmds)
    # trivy runs through _lib_engine (a registered engine, #3898): found on
    # PATH as `trivy`, started with _lib_engine's own subprocess.run.
    monkeypatch.setattr(rp._lib_engine, "locate",
                        lambda engine, **kw: rp._lib_engine.Located(engine, "binary", path=engine))
    monkeypatch.setattr(rp._lib_engine.subprocess, "run", cmds)


def _scan_run(monkeypatch, capsys, reg, digest, cmds, env, image=IMAGE):
    """Run `scan` as the build job does. Whatever the outcome, the digest file
    exists iff it was 0: that file is how an image reaches publish."""
    _use(monkeypatch, reg, cmds)
    rc = rp.main(["scan", "--image", image, "--digest", digest, "--out", str(env)])
    if rc == 0:
        assert (env / image).read_text(encoding="utf-8") == digest + "\n"
    else:
        assert not (env / image).exists(), "an unproven candidate was handed on"
    return rc, capsys.readouterr()


def test_every_platform_is_scanned_by_its_own_digest_and_the_attestation_is_not(
        env, monkeypatch, capsys):
    reg, digest, cmds = _publishable()
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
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
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
    assert rc == 1
    assert cmds.calls == [], "a finding signs nothing and writes no tag"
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
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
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
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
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
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
    assert rc == 2 and cmds.calls == []
    assert "no readable report" in out.err and "DENIED: denied" in out.err


def test_no_trivy_on_path_is_rc_2(env, monkeypatch, capsys):
    """The real _lib_engine.locate, on a PATH without trivy."""
    reg, digest, cmds = _publishable()
    monkeypatch.setattr(rp, "TRANSPORT", reg)
    monkeypatch.setattr(rp, "RUN", cmds)
    monkeypatch.setattr(rp._lib_engine.shutil, "which", lambda name: None)
    monkeypatch.setattr(rp._lib_engine, "_on_path_not_executable", lambda name: None)
    rc = rp.main(["scan", "--image", IMAGE, "--digest", digest, "--out", str(env)])
    out = capsys.readouterr()
    assert rc == 2 and cmds.calls == [] and "trivy is not available" in out.err


@pytest.mark.parametrize("blocked", ["directory", "digest"])
def test_an_out_that_cannot_be_written_is_rc_2_one_line(env, monkeypatch, capsys, blocked):
    reg, digest, cmds = _publishable()
    _use(monkeypatch, reg, cmds)
    if blocked == "directory":
        env.write_text("a file", encoding="utf-8")
    else:
        (env / IMAGE).mkdir(parents=True)
    rc = rp.main(["scan", "--image", IMAGE, "--digest", digest, "--out", str(env)])
    err = capsys.readouterr().err.strip().splitlines()
    assert rc == 2 and len(err) == 1 and "--out" in err[0], err


def test_a_chart_that_cannot_be_written_is_rc_2_one_line(monkeypatch, tmp_path, capsys):
    from _lib_output import OutputWriteError

    def refused(items):
        raise OutputWriteError(items[0][0], OSError(30, "Read-only file system"))
    monkeypatch.setattr(rp, "write_repo_artifacts", refused)
    for name in rp.IMAGES:
        (tmp_path / name).write_text("sha256:" + "a" * 64 + "\n", encoding="utf-8")
    rc = rp.main(["pin-charts", "--digests", str(tmp_path)])
    err = capsys.readouterr().err.strip().splitlines()
    assert rc == 2 and len(err) == 1 and "Chart.yaml" in err[0]


def test_a_trivy_other_than_the_pinned_one_scans_nothing(env, monkeypatch, capsys):
    reg, digest, cmds = _publishable(version="0.69.3")
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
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
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
    assert rc == 0
    for kw in cmds.trivy_kw:
        assert not [k for k in kw["env"] if k.upper().startswith("TRIVY_")]
        assert not {"GITHUB_TOKEN", "GH_TOKEN"} & set(kw["env"]), \
            "trivy sends $GITHUB_TOKEN to ghcr.io as credentials (measured)"
        assert Path(kw["cwd"]).resolve() != REPO_ROOT.resolve()
    assert cmds.trivy_kw[0]["workdir_files"] == [], "the working directory starts empty"


def test_the_scan_filter_is_passed_as_flags(env, monkeypatch, capsys):
    reg, digest, cmds = _publishable()
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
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
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
    assert rc == 2 and cmds.scanned() == [] and "has no trivy flag" in out.err


def test_an_image_reads_its_own_waiver_register_and_no_other(env, monkeypatch, capsys):
    """components/<image>/.trivyignore.yaml, derived from the image name —
    nothing the workflow passes can point the gate at another register."""
    reg = fx.Registry("vencil/da-tools")
    digest, children = candidate(reg)
    cmds = Commands(platforms=children)
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds, env, image="da-tools")
    assert rc == 0
    want = str(REPO_ROOT / "components" / "da-tools" / ".trivyignore.yaml")
    for argv in (c for c in cmds.scans if c[1] == "image"):
        assert argv[argv.index("--ignorefile") + 1] == want
    reg, digest, cmds = _publishable()          # da-portal has no register
    rc, _ = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
    assert rc == 0 and not any("--ignorefile" in c for c in cmds.scans)


def test_a_single_platform_candidate_is_scanned_as_itself(env, monkeypatch, capsys):
    reg = fx.Registry(REPO)
    desc = fx._image(reg, SHA)
    cmds = Commands()
    rc, _ = _scan_run(monkeypatch, capsys, reg, desc["digest"], cmds, env)
    assert rc == 0 and cmds.scanned() == [f"{IMG}@{desc['digest']}"]


@pytest.mark.parametrize("build, needle", [
    (lambda reg: ("sha256:" + "d" * 64, {}), "not in the registry"),
    (lambda reg: candidate(reg, platforms=()), "lists no platform image"),
    (lambda reg: (fx._index(reg, [({"digest": "sha256:" + "1" * 64, "size": 1}, {"os": "linux"})],
                            tag=None), {}), "no os/architecture"),
], ids=["absent", "only-attestation", "entry-without-arch"])
def test_a_candidate_with_nothing_provable_to_scan_is_rc_2(env, monkeypatch, capsys, build, needle):
    reg = fx.Registry(REPO)
    digest, children = build(reg)
    cmds = Commands(platforms=children)
    rc, out = _scan_run(monkeypatch, capsys, reg, digest, cmds, env)
    assert rc == 2 and cmds.calls == [] and needle in out.err


# ── publish ─────────────────────────────────────────────────────────────────

VERSION = "2027.1.0"
OTHER = "b" * 40


class Stop(Exception):
    """The runner went away."""


class World:
    """ghcr.io, GitHub and git, as far as `publish` can see them. Both a
    registry transport (`transport`) and a `subprocess.run` (calling it)."""

    def __init__(self):
        self.repos: "dict[str, fx.Registry]" = {}
        self.releases: "list[dict]" = []
        self.tags: "dict[str, str]" = {}
        self.signed: "list[str]" = []
        self.log: "list[str]" = []           # every change, in order
        self.fail: "str | None" = None       # a prefix of argv: that command exits 1
        self.stop_after: "int | None" = None  # raise after this many changes
        self.immutable = True
        self.head = SHA                      # what main is on
        self.workflows: "dict[str, str]" = {}  # commit → tree, where it is not "same"
        self.private: "set[str]" = set()
        self.files: "dict[str, bytes]" = {}

    def repo(self, name: str) -> fx.Registry:
        return self.repos.setdefault(name, fx.Registry(name))

    def transport(self, method, url, headers, timeout):
        name = url.split("/v2/", 1)[1].rsplit("/", 2)[0]
        if name in self.private:
            return 403, fx._headers(), fx._errors("DENIED")
        return self.repo(name)(method, url, headers, timeout)

    def change(self, what: str) -> None:
        self.log.append(what)
        if self.stop_after is not None and len(self.log) >= self.stop_after:
            raise Stop(what)

    def helm_push(self, tgz: Path) -> str:
        name, body = tgz.name.removesuffix(f"-{VERSION}.tgz"), tgz.read_bytes()
        repo = self.repo(f"vencil/charts/{name}")
        repo.put_manifest({"schemaVersion": 2, "layers": [
            {"mediaType": rp.CHART_LAYER, **repo.put_blob(body)}]}, fx.OCI_MANIFEST, VERSION)
        self.change(f"push {name}")
        return "Pushed"

    def __call__(self, argv, **kw):
        assert kw.get("timeout"), "every command needs a timeout"
        line, out, rc = " ".join(argv), "", 0
        if self.fail and line.startswith(self.fail):
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        if line.startswith("cosign sign --yes"):
            self.signed.append(argv[-1])
            self.change(f"sign {argv[-1].split('@')[0]}")
        elif line.startswith("cosign sign-blob"):
            Path(argv[argv.index("--bundle") + 1]).write_text("{}", encoding="utf-8")
        elif line.startswith("cosign verify"):
            assert rp.IDENTITY in argv
        elif line.startswith("docker buildx imagetools create"):
            ref, _, tag = argv[5].rpartition(":")
            repo = self.repo(ref.split("/", 1)[1])
            repo.manifests[tag] = repo.manifests[argv[6].split("@")[1]]
            self.change(f"tag {ref.rsplit('/', 1)[1]}:{tag}")
        elif line.startswith("docker buildx imagetools inspect"):
            ref, _, tag = argv[4].rpartition(":")
            out = fx._digest(self.repo(ref.split("/", 1)[1]).manifests[tag][1])
        elif line == f"git ls-remote origin {rp.RELEASE_REF}":
            out = f"{self.head}\t{rp.RELEASE_REF}\n"
        elif "/contents/.github?ref=" in line:
            out = json.dumps([{"name": "workflows", "type": "dir",
                               "sha": self.workflows.get(line.rsplit("=", 1)[1], "same")}])
        elif line.startswith("git ls-remote"):
            out = "".join(f"{sha}\trefs/tags/{t}\n" for t, sha in self.tags.items())
        elif "--method DELETE" in line:
            self.releases = [r for r in self.releases if str(r["id"]) != line.rsplit("/", 1)[1]]
        elif line.startswith("gh release create"):
            assert "--draft" in argv and argv[argv.index("--target") + 1] == SHA
            self.text = Path(argv[argv.index("--notes-file") + 1]).read_text(encoding="utf-8")
            self.files = {Path(f).name: Path(f).read_bytes()
                          for f in argv[argv.index("--notes-file") + 2:]}
            self.releases.append({"id": len(self.log) + 100, "tag_name": argv[3], "draft": True})
            self.change("draft")
        elif line.startswith("gh release edit"):
            (one,) = [r for r in self.releases if r["tag_name"] == argv[3]]
            one["draft"] = False
            self.tags[argv[3]] = SHA
            self.change("release")
        elif "/releases/tags/" in line:
            out = json.dumps({"immutable": self.immutable})
        elif line.startswith("gh api") and "/releases?" in line:
            out = json.dumps(self.releases)
        else:
            raise AssertionError(line)
        return subprocess.CompletedProcess(argv, rc, out, "")


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(rp, "TRANSPORT", w.transport)
    monkeypatch.setattr(rp, "RUN", w)
    monkeypatch.setattr(rp, "HELM_PUSH", w.helm_push)
    monkeypatch.setenv("GITHUB_REF", rp.RELEASE_REF)
    return w


@pytest.fixture
def built(world, tmp_path):
    """What the earlier jobs hand over: candidates in the registry, and files."""
    root = tmp_path / "release"
    for d in ("digests", "charts", "assets"):
        (root / d).mkdir(parents=True)
    for name in rp.IMAGES:
        digest, _ = candidate(world.repo(f"vencil/{name}"))
        (root / "digests" / name).write_text(digest + "\n", encoding="utf-8")
    for name in rp.CHARTS:
        (root / "charts" / f"{name}-{VERSION}.tgz").write_bytes(f"chart {name}".encode())
    (root / "assets" / "da-guard-linux-amd64.tar.gz").write_bytes(b"x")
    (root / "notes").mkdir()
    (root / "notes" / "notes.md").write_text("## 不相容的變更（1）\n\n- **x**\n", encoding="utf-8")
    (root / "notes" / rp.CHANGES).write_text("# every change\n", encoding="utf-8")
    return root


def _publish(root: Path, version: str = VERSION, revision: str = SHA) -> int:
    return rp.main(["publish", "--version", version, "--revision", revision, "--dir", str(root)])


def _all_there(world: World) -> None:
    for ref in rp.published_names(VERSION).values():
        assert rp.manifest_at(ref, 5) is not None, ref
    assert world.tags == {f"v{VERSION}": SHA}
    assert [(r["tag_name"], r["draft"]) for r in world.releases] == [(f"v{VERSION}", False)]
    assert world.log[-1] == "release", "the git tag must be the last thing written"


def test_a_release_signs_before_it_names_and_makes_the_git_tag_last(world, built, capsys):
    assert _publish(built) == 0, capsys.readouterr().err
    _all_there(world)
    for name in rp.IMAGES:
        order = [world.log.index(x) for x in (
            f"sign {rp.REGISTRY}/{name}", f"tag {name}:v{VERSION}", f"tag {name}:latest")]
        assert order == sorted(order), name
        assert world.log.index("draft") < order[2], "latest moves only once everything exists"
    for name in rp.CHARTS:
        found = rp.manifest_at(f"{rp.CHART_REGISTRY}/{name}:{VERSION}", 5)
        assert f"{rp.CHART_REGISTRY}/{name}@{found.digest}" in world.signed
    assert set(world.files) == {"da-guard-linux-amd64.tar.gz", rp.CHANGES, rp.MANIFEST, rp.CHECKSUMS,
                                rp.BUNDLE}
    assert world.text.startswith("## 不相容的變更（1）")
    doc = json.loads(world.files[rp.MANIFEST])
    assert doc["version"] == VERSION and doc["commit"] == SHA
    assert set(doc["images"]) == set(rp.IMAGES) and set(doc["charts"]) == set(rp.CHARTS)
    listed = {ln.split("  ")[1] for ln in world.files[rp.CHECKSUMS].decode().splitlines()}
    assert listed == {"da-guard-linux-amd64.tar.gz", rp.CHANGES, rp.MANIFEST}


def test_stopped_anywhere_a_rerun_of_the_job_finishes_the_same_release(world, built, capsys):
    steps = 0
    while True:                      # stop after 1, 2, 3 … changes, then run it again
        fresh = World()
        for name in rp.IMAGES:
            candidate(fresh.repo(f"vencil/{name}"))
        world.__dict__.update(fresh.__dict__)
        steps += 1
        world.stop_after = steps
        try:
            _publish(built)
        except Stop:
            pass
        else:
            break
        world.stop_after = None
        assert _publish(built) == 0, f"after {steps}: {capsys.readouterr().err}"
        assert world.tags == {f"v{VERSION}": SHA}
        assert [r["draft"] for r in world.releases] == [False]
        for ref in rp.published_names(VERSION).values():
            assert rp.manifest_at(ref, 5) is not None, ref
    assert steps > 20, "the sweep did not cover the release"
    capsys.readouterr()


def test_a_released_version_is_left_alone(world, built, capsys):
    assert _publish(built) == 0
    before = list(world.log)
    assert _publish(built) == 0 and world.log == before
    assert _publish(built, revision=OTHER) == 1 and world.log == before
    assert "already released" in capsys.readouterr().err


def test_a_number_overtaken_by_a_newer_release_is_over(world, built, capsys):
    """Otherwise approving an old run late would move `latest` back."""
    world.tags["v2027.1.10"] = OTHER
    assert _publish(built) == 1 and world.log == []
    assert "v2027.1.10 is already released" in capsys.readouterr().err


@pytest.mark.parametrize("name", [*rp.IMAGES, *(f"charts/{c}" for c in rp.CHARTS)])
def test_a_name_holding_other_bytes_stops_it_before_anything_is_written(world, built, capsys, name):
    repo = world.repo(f"vencil/{name}")
    if name.startswith("charts/"):
        repo.put_manifest({"schemaVersion": 2, "layers": [
            {"mediaType": rp.CHART_LAYER, **repo.put_blob(b"other")}]}, fx.OCI_MANIFEST, VERSION)
    else:
        repo.put_manifest({"schemaVersion": 2, "other": True}, fx.OCI_MANIFEST, f"v{VERSION}")
    assert _publish(built) == 1 and world.log == []
    assert "never changes" in capsys.readouterr().err


@pytest.mark.parametrize("gone", ["digests/da-tools", f"charts/tenant-api-{VERSION}.tgz",
                                  "assets/da-guard-linux-amd64.tar.gz",
                                  "notes/notes.md", "notes/CHANGES.md"])
def test_an_incomplete_set_is_not_published(world, built, capsys, gone):
    (built / gone).unlink()
    assert _publish(built) == 1 and world.log == []
    capsys.readouterr()


@pytest.mark.parametrize("command", ["cosign sign-blob", "cosign verify-blob"])
def test_broken_signing_stops_it_before_anything_is_written(world, built, capsys, command):
    world.fail = command
    assert _publish(built) == 2 and world.log == []
    capsys.readouterr()


@pytest.mark.parametrize("command", ["cosign verify --cert", "docker buildx imagetools create",
                                     "docker buildx imagetools inspect", "gh release create"])
def test_a_command_that_fails_is_rc_2_and_no_release(world, built, capsys, command):
    world.fail = command
    assert _publish(built) == 2 and world.tags == {}
    capsys.readouterr()


def test_a_push_that_does_not_land_is_rc_2(world, built, monkeypatch, capsys):
    monkeypatch.setattr(rp, "HELM_PUSH", lambda tgz: "Pushed")
    assert _publish(built) == 2 and world.tags == {}
    assert "does not read back" in capsys.readouterr().err


def test_a_registry_without_an_answer_publishes_nothing(world, built, capsys):
    world.repo("vencil/tenant-api").override[f"/manifests/v{VERSION}"] = (503, fx._headers(), b"")
    assert _publish(built) == 2 and world.log == []
    capsys.readouterr()


@pytest.mark.parametrize("ref", ["", "refs/heads/x", "refs/tags/v2027.1.0"])
def test_only_main_publishes(world, built, monkeypatch, capsys, ref):
    monkeypatch.setenv("GITHUB_REF", ref)
    assert _publish(built) == 2 and world.log == []
    capsys.readouterr()


@pytest.mark.parametrize("version", ["v2027.1.0", "2027.01.0", "3.0.0", "0.0.0-dev"])
def test_a_version_that_is_not_a_date_version_is_rc_2(world, built, capsys, version):
    assert _publish(built, version=version) == 2 and world.log == []
    capsys.readouterr()


def test_what_only_the_owner_can_fix_is_a_warning(world, built, monkeypatch, capsys):
    """A new GHCR package starts private, and immutability is a repository
    setting: both are found after the release, neither undoes it."""
    monkeypatch.setattr(rp, "not_public", lambda version, timeout: ["ghcr.io/vencil/x:v1"])
    world.immutable = False
    assert _publish(built) == 0
    out = capsys.readouterr().out
    assert "::warning::ghcr.io/vencil/x:v1 is not readable" in out
    assert "is not immutable" in out


def test_not_public_reads_without_credentials(world, built, monkeypatch, capsys):
    assert _publish(built) == 0
    monkeypatch.setenv("REGISTRY_USERNAME", "u")
    monkeypatch.setenv("REGISTRY_PASSWORD", "p")
    world.private = {"vencil/recipe-preview"}
    assert rp.not_public(VERSION, 5) == [f"{rp.REGISTRY}/recipe-preview:v{VERSION}"]
    capsys.readouterr()


# ── signing ─────────────────────────────────────────────────────────────────

def test_the_pinned_cosign_signs_and_verifies_a_checksum_list(tmp_path, monkeypatch):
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
    files = []
    for name in ("b.zip", "a.tar.gz"):
        (tmp_path / name).write_bytes(name.encode())
        files.append(tmp_path / name)
    sums, bundle = tmp_path / rp.CHECKSUMS, tmp_path / rp.BUNDLE
    rp.write_checksums(files, sums)
    assert [ln.split("  ")[1] for ln in sums.read_text(encoding="utf-8").splitlines()] == [
        "a.tar.gz", "b.zip"]
    verify = ("--key", "cosign.pub", "--insecure-ignore-tlog")
    rp.sign_file(sums, bundle, ("--key", "cosign.key", "--signing-config", "offline.json"), verify)

    sums.write_text(sums.read_text(encoding="utf-8").replace("a.tar.gz", "c.tar.gz"), encoding="utf-8")
    with pytest.raises(rp.CallerError):
        rp._run(["cosign", "verify-blob", *verify, "--bundle", str(bundle), str(sums)], timeout=60)


def test_a_workflow_changed_on_main_stops_it_before_anything_is_written(world, built, capsys):
    """GitHub would refuse the Release at the very end. Other changes on main are fine."""
    world.head = "f" * 40
    world.workflows[world.head] = "other"
    assert _publish(built) == 1 and world.log == []
    assert "start a new run" in "".join(capsys.readouterr())
    del world.workflows[world.head]
    assert _publish(built) == 0
