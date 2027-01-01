"""#902 L3 — guard the Renovate config against silent no-op + incomplete coverage.

Renovate cannot run in this PR's own CI (it is owner-activated via
`.github/workflows/renovate.yaml` + a GitHub App). So this test is the
offline safety net: it parses `renovate.json`, applies each customManager's regex to
the ACTUAL repo files, and asserts that every one of the 15 #902 L2-pinned
third-party images is matched with a sane (depName, tag, digest) — and that the
scan-matrix refs and the deploy refs resolve to the SAME depName set (so a Renovate
bump updates both in one PR and the drift-guard stays green).

A custom-manager regex that silently matches NOTHING is the classic failure mode; it
would go unnoticed until an owner runs Renovate weeks later. Here it fails loud, in
the normal Python Tests lane.

#1354 added the built-in github-actions / dockerfile / devcontainer managers. The
tests at the bottom pin their scope: one group per manager, no digest pinning,
majors behind the Dependency Dashboard, and every pin whose other side is NOT a
Renovate dep (Go builder, runs-on, `with:` tool versions, devcontainer language
versions, the amtool COPY custom.regex already owns) disabled — a one-sided bump
would turn a parity guard red in Renovate's own PR.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
import yaml

from _tree import repo_files

REPO = Path(__file__).resolve().parents[2]
RENOVATE_JSON = REPO / "renovate.json"

# The third-party images #902 L2 pinned. depName == the registry/repo path carried
# in the chart values, the k8s manifests, and the scan matrix. Pin a NEW third-party
# image -> add it here AND ensure a customManager matches it (this set is the SSOT the
# coverage test enforces against the config).
# ⚠️ This set only sees refs that ALREADY carry `@sha256:` (every customManager keys
# on it), so it cannot catch a NEW tag-only image. That rule lives in
# test_thirdparty_images_are_digest_pinned.py (#2594); once it holds, the matrix
# manager's extraction makes the new depName mandatory here.
EXPECTED_DEPNAMES = {
    "envoyproxy/envoy",
    "quay.io/oauth2-proxy/oauth2-proxy",
    # docker.io, not quay: upstream never pushed v0.14.0 to quay (#1243).
    "prometheuscommunity/prom-label-proxy",
    "timberio/vector",
    "victoriametrics/victoria-logs",
    "victoriametrics/vmauth",
    # chargeback-aggregator; was `python` (3.14-slim) until #1243 moved it off
    # pip-carrying images. The `python` depName rules still govern Dockerfile FROMs.
    "gcr.io/distroless/python3-debian13",
    "mariadb",
    "prom/mysqld-exporter",
    "grafana/grafana",
    "prom/prometheus",
    "prom/alertmanager",
    "registry.k8s.io/kube-state-metrics/kube-state-metrics",
    # replaced ghcr.io/jimmidyson/configmap-reload (release-dormant; #1243).
    "quay.io/prometheus-operator/prometheus-config-reloader",
    "alpine/git",
    # #1316 store-mount preflight init-container, in BOTH federation consumer
    # charts. Deployed from two values.yaml files with one digest, so Renovate
    # has to bump BOTH. ⛔ The shared-depname invariant below does NOT prove
    # that — it compares depName SETS, and `busybox` is in the set whether one
    # file matches or two, so a manager that saw only one would leave the other
    # pinned to a stale digest with every test here green.
    # test_busybox_is_matched_in_both_consumer_charts is the one that proves it.
    "busybox",
}

# #2442: pins Renovate owns that are NOT deployed images — test infrastructure
# only. Kept out of EXPECTED_DEPNAMES on purpose: that set is also the scan-matrix
# SSOT (test_scan_matrix_and_deploy_refs_share_depnames), and a forge-e2e image is
# neither deployed nor scanned. Each one gets its own customManager and group.
FORGE_E2E_DEPNAMES = {"gitlab/gitlab-ce"}

# #1337 ①: images ONLY the try-local demo stack pulls. They are in the scan
# matrix (so the matrix manager extracts them) but in no deploy file, so they
# sit outside the matrix == deploy depName invariant. Renovate bumps only their
# matrix row; the compose file stays tag-only with no updater, and
# test_every_trylocal_image_is_in_the_scan_matrix goes red on that Renovate PR
# until try-local is moved to the same tag — the accepted cost of A′.
TRY_LOCAL_ONLY_DEPNAMES = {"prom/pushgateway", "curlimages/curl"}
FORGE_E2E_SCRIPT = "scripts/ops/forge_e2e_run.sh"

# #4653: the third-party images `da-tools init` writes into a CUSTOMER's
# pipeline. depName is `delivered/<image>` (packageName the real image), so
# they never share a depName — or a group — with the same image deployed by our
# charts. Each depName -> the files Renovate must move
# together; a file missing here is a pin a Renovate PR would leave behind.
INIT_PINS = "scripts/tools/ops/_init_pins.py"
# What gen_cicd_workflow_json.py renders for the portal's CI/CD wizard (#5209).
WIZARD_WORKFLOW = "tools/portal/src/interactive/tools/_common/data/cicd-workflow.json"
DELIVERED_SITES = {
    "delivered/alpine/kubectl": {
        "scripts/tools/ops/_init_pins.py",
        ".github/workflows/nightly-image-scan.yaml",
    },
    "delivered/alpine/helm": {
        "scripts/tools/ops/_init_pins.py",
        ".github/workflows/nightly-image-scan.yaml",
        # azure/setup-helm takes a version, not an image: the one site without
        # a digest (DELIVERED_VERSION_ONLY_FILES).
        WIZARD_WORKFLOW,
    },
}
DELIVERED_DEPNAMES = set(DELIVERED_SITES)
DELIVERED_VERSION_ONLY_FILES = {WIZARD_WORKFLOW}
NIGHTLY = ".github/workflows/nightly-image-scan.yaml"


# #1354 option B: the built-in managers the owner approved, on top of custom.regex.
# `pyenv` reads .python-version, the Python SSOT (test_toolchain_pin_parity.py).
BUILTIN_MANAGERS = ("github-actions", "dockerfile", "devcontainer", "pyenv")
# #5010: gomod, for the components/** Go modules only (owner ruling, T7). Not in
# BUILTIN_MANAGERS: it is off by default and opted in by path and depType.
GO_MANAGER = "gomod"
ENABLED_MANAGERS = ("custom.regex", *BUILTIN_MANAGERS, GO_MANAGER)


def _load_config() -> dict:
    return json.loads(RENOVATE_JSON.read_text(encoding="utf-8"))


def _py_regex(renovate_pattern: str) -> re.Pattern:
    # Renovate uses RE2 named groups `(?<name>...)`; Python's re wants `(?P<name>...)`.
    # The constructs used in this config (named groups, [\s\S], non-greedy, [ \t]) are
    # otherwise RE2/Python-compatible, so the translation is faithful for validation.
    #
    # ⚠️ RE2 (Renovate's engine) does NOT support lookaround — (?=...) (?!...) (?<=...)
    #    (?<!...) — but Python's `re` DOES. A matchString using them would PASS this
    #    suite yet CRASH Renovate at runtime (false confidence). test_no_re2_lookaround()
    #    forbids them so this offline guard can't lie about a config Renovate can't run.
    translated = re.sub(r"\(\?<([a-zA-Z][a-zA-Z0-9]*)>", r"(?P<\1>", renovate_pattern)
    return re.compile(translated)


def _manager_file_patterns(mgr: dict) -> list[str]:
    return mgr.get("managerFilePatterns", mgr.get("fileMatch", []))


def _files_for_manager(mgr: dict) -> list[Path]:
    """Resolve a manager's regex-form (`/.../`) file patterns to actual repo files."""
    regexes = []
    for p in _manager_file_patterns(mgr):
        assert p.startswith("/") and p.endswith("/"), f"expected regex-form pattern, got {p!r}"
        regexes.append(re.compile(p[1:-1]))
    # The repository's files (tests/_tree.py), which is what Renovate reads —
    # not a walk of the checkout, which also finds build output and caches.
    return [f for f in repo_files()
            if any(rx.search(f.relative_to(REPO).as_posix()) for rx in regexes)]


_TEMPLATE_FIELD = re.compile(r"\{\{\{?\s*(\w+)\s*\}?\}\}")


def _render(template: str, groups: dict) -> str:
    """The `{{{name}}}` / `{{name}}` substitution Renovate's *Template fields
    use, over the regex's named groups. Anything else in a template is not
    modelled and fails the suite rather than rendering wrong."""
    out = _TEMPLATE_FIELD.sub(lambda m: groups[m.group(1)] or "", template)
    assert "{{" not in out and "}}" not in out, f"unmodelled template: {template!r}"
    return out


def _with_templates(mgr: dict, groups: dict) -> dict:
    dep = {k: v for k, v in groups.items() if v is not None}
    for field in ("depName", "packageName"):
        if f"{field}Template" in mgr:
            dep[field] = _render(mgr[f"{field}Template"], groups)
    return dep


def _extract(mgr: dict) -> list[dict]:
    """Apply a customManager's matchStrings to its files; return captured deps.

    `matchStringsStrategy: recursive` (#4653) as Renovate runs it: each string
    searches only inside the matches of the one before it, and a dep comes from
    a match of the LAST one. Any other non-default strategy is not modelled."""
    regexes = [_py_regex(s) for s in mgr["matchStrings"]]
    strategy = mgr.get("matchStringsStrategy", "any")
    assert strategy in ("any", "recursive"), f"unmodelled matchStringsStrategy {strategy!r}"
    found: list[dict] = []
    for f in _files_for_manager(mgr):
        text = f.read_text(encoding="utf-8")
        rel = f.relative_to(REPO).as_posix()
        if strategy == "any":
            hits = [m.groupdict() for rx in regexes for m in rx.finditer(text)]
        else:
            scopes = [text]
            for rx in regexes[:-1]:
                scopes = [m.group(0) for s in scopes for m in rx.finditer(s)]
            hits = [m.groupdict() for s in scopes for m in regexes[-1].finditer(s)]
        found.extend({"file": rel, **_with_templates(mgr, g)} for g in hits)
    return found


def _is_delivered(mgr: dict) -> bool:
    """A #4653 manager: every dep it extracts is a `delivered/` depName."""
    deps = _extract(mgr)
    return bool(deps) and all(d["depName"].startswith("delivered/") for d in deps)


def _delivered_managers(cfg: dict) -> list[dict]:
    return [m for m in cfg["customManagers"] if _is_delivered(m)]


def _matrix_manager(cfg: dict) -> dict:
    """The scan-thirdparty matrix manager (not the delivered one, which reads
    the same file)."""
    (mgr,) = [m for m in cfg["customManagers"]
              if "nightly-image-scan" in "".join(_manager_file_patterns(m))
              and not _is_delivered(m)]
    return mgr


def _forge_manager(cfg: dict) -> dict:
    return next(m for m in cfg["customManagers"]
                if "forge_e2e_run" in "".join(_manager_file_patterns(m)))


def _image_managers(cfg: dict) -> list[dict]:
    """The customManagers that own container image refs (datasource docker).
    TRK-2605 added one that is not: the Grafana plugin version, guarded by
    test_grafana_plugins_are_version_pinned.py."""
    return [m for m in cfg["customManagers"] if m.get("datasourceTemplate") == "docker"]


def _deploy_managers(cfg: dict) -> list[dict]:
    """The customManagers that own DEPLOYED image refs (helm + k8s + da-tools COPY)."""
    skip = (_matrix_manager(cfg), _forge_manager(cfg), *_delivered_managers(cfg))
    return [m for m in _image_managers(cfg) if not any(m is x for x in skip)]


def test_renovate_json_is_strict_json_and_well_formed():
    cfg = _load_config()
    # #1354: exactly these managers. docker-compose stays OFF (the tests/** compose
    # images are held by bindings, not Renovate — see
    # test_federation_e2e_mirrors_deploy_sot.py); gomod is on only for the
    # components/** modules (#5010, the test_gomod_* cases below).
    assert sorted(cfg["enabledManagers"]) == sorted(ENABLED_MANAGERS)
    assert cfg.get("pinDigests") is True
    # 4 for what this repo deploys or tests with (+ the matrix) and #4653's 3
    # for what da-tools init hands to customers.
    assert len(_image_managers(cfg)) == 7
    assert len(_delivered_managers(cfg)) == 3
    # TRK-2605: plus exactly one Grafana plugin manager on the catalog datasource;
    # #3206: two Go-module managers, da-read's alertmanager and prometheus
    # requirements; #5209: the two of the actions a customer runs; #5052: and the
    # toolchain/ manager, whose datasource each pin file's `# renovate:` line names.
    others = [m for m in cfg["customManagers"] if m not in _image_managers(cfg)]
    assert [m.get("datasourceTemplate") for m in others] == [
        "custom.grafana-plugins", "go", "go", "github-tags", "github-tags", None], others
    assert "grafana-plugins" in cfg.get("customDatasources", {})
    assert cfg.get("packageRules"), "expected grouping + major-approval rules"


def test_every_custom_manager_matches_something():
    """The classic custom-manager failure is a regex that matches NOTHING. Assert each
    manager extracts >=1 dep, each with a non-empty tag and, for an image manager, a
    well-formed sha256 (a Grafana plugin version has no digest)."""
    cfg = _load_config()
    for mgr in cfg["customManagers"]:
        deps = _extract(mgr)
        assert deps, f"customManager matched nothing: {mgr.get('description', '')[:70]}"
        for d in deps:
            assert d.get("depName"), f"empty depName in {d['file']}"
            assert d.get("currentValue"), f"empty currentValue ({d.get('depName')} in {d['file']})"
            if mgr.get("datasourceTemplate") != "docker":
                continue
            if d["file"] in DELIVERED_VERSION_ONLY_FILES:
                assert "currentDigest" not in d, d
                continue
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", d.get("currentDigest", "")), \
                f"bad digest for {d.get('depName')} in {d['file']}: {d.get('currentDigest')!r}"


def test_coverage_is_complete_and_exact():
    """Every #902-pinned third-party image is covered — and nothing extra (a stray
    match would mean Renovate touches an unintended ref)."""
    cfg = _load_config()
    seen = {d["depName"] for mgr in _image_managers(cfg) for d in _extract(mgr)}
    expected = EXPECTED_DEPNAMES | FORGE_E2E_DEPNAMES | TRY_LOCAL_ONLY_DEPNAMES | DELIVERED_DEPNAMES
    assert seen == expected, (
        f"\n  missing (pinned but Renovate won't bump): {sorted(expected - seen)}"
        f"\n  unexpected (Renovate would touch):       {sorted(seen - expected)}"
    )


def test_scan_matrix_and_deploy_refs_share_depnames():
    """Grouping invariant: the scan-matrix refs and the deploy refs (helm + k8s) must
    resolve to the SAME depName set, so a Renovate bump updates both in one PR and the
    drift-guard (matrix == deploy refs) stays green."""
    cfg = _load_config()
    matrix_mgr = _matrix_manager(cfg)
    matrix_names = {d["depName"] for d in _extract(matrix_mgr)}
    deploy_names = {d["depName"] for m in _deploy_managers(cfg) for d in _extract(m)}
    assert matrix_names == EXPECTED_DEPNAMES | TRY_LOCAL_ONLY_DEPNAMES, (
        f"matrix missing: {sorted((EXPECTED_DEPNAMES | TRY_LOCAL_ONLY_DEPNAMES) - matrix_names)}; "
        f"unexpected: {sorted(matrix_names - EXPECTED_DEPNAMES - TRY_LOCAL_ONLY_DEPNAMES)}")
    assert deploy_names == EXPECTED_DEPNAMES, f"deploy missing: {sorted(EXPECTED_DEPNAMES - deploy_names)}"


def test_busybox_is_matched_in_both_consumer_charts():
    """#1316 pins ONE image in TWO charts, and a digest refresh has to reach both.

    ⛔ Asserted per FILE, because the set-based invariants cannot see this: they
    compare depName sets, and `busybox` is present whether Renovate matches one
    values.yaml or both. A manager whose file pattern reached only the gateway
    chart would leave the reconciler pinned to a stale digest — with the scan
    matrix, the depname coverage test and the shared-depname test all green.
    """
    cfg = _load_config()
    matrix_mgr = _matrix_manager(cfg)
    files = {d["file"] for m in cfg["customManagers"] if m is not matrix_mgr
             for d in _extract(m) if d.get("depName") == "busybox"}
    assert files == {
        "helm/federation-gateway/values.yaml",
        "helm/federation-reconciler/values.yaml",
    }, f"busybox is not matched in both consumer charts, only: {sorted(files)}"


def test_alertmanager_is_matched_in_manifest_and_da_tools_dockerfile():
    """#2294: the da-tools image bundles amtool via `COPY --from=<the deployed
    Alertmanager ref>`, and test_da_tools_amtool_pin_parity.py requires the two
    refs to be identical. Renovate has to bump BOTH in one PR or every
    Alertmanager bump turns that guard red. Asserted per FILE for the same
    reason as busybox: `prom/alertmanager` is in the depName set either way."""
    cfg = _load_config()
    matrix_mgr = _matrix_manager(cfg)
    hits = [d for m in cfg["customManagers"] if m is not matrix_mgr
            for d in _extract(m) if d.get("depName") == "prom/alertmanager"]
    assert {d["file"] for d in hits} == {
        "k8s/03-monitoring/deployment-alertmanager.yaml",
        "components/da-tools/app/Dockerfile",
    }, f"prom/alertmanager is not matched in both files, only: {sorted(d['file'] for d in hits)}"
    assert len({(d["currentValue"], d["currentDigest"]) for d in hits}) == 1, hits


def test_forge_e2e_gitlab_pin_is_owned_by_its_own_manager():
    """#2442: the forge-e2e GitLab CE pin (a shell default, which no built-in
    manager parses) is matched exactly once, in the script CI actually runs, and
    by no other manager. Asserted per FILE for the same reason as busybox."""
    cfg = _load_config()
    forge = _forge_manager(cfg)
    hits = _extract(forge)
    assert [(d["file"], d["depName"]) for d in hits] == [(FORGE_E2E_SCRIPT, "gitlab/gitlab-ce")], hits
    others = [d for m in cfg["customManagers"] if m is not forge for d in _extract(m)
              if d["depName"] in FORGE_E2E_DEPNAMES]
    assert not others, f"another manager also owns the forge-e2e pin: {others}"


def test_forge_e2e_gitlab_versioning_parses_the_real_tag():
    """GitLab tags are `X.Y.Z-ce.N`. Under `docker` versioning the `-ce.N` part is
    a compatibility suffix, so a regex versioning is used instead — and a regex
    that does not match the CURRENT tag makes Renovate skip the dep silently.
    Parse the tag the script really carries, and reject a floating one."""
    cfg = _load_config()
    forge = _forge_manager(cfg)
    template = forge.get("versioningTemplate", "")
    assert template.startswith("regex:"), template
    rx = _py_regex(template[len("regex:"):])
    (dep,) = _extract(forge)
    m = rx.match(dep["currentValue"])
    assert m and {"major", "minor", "patch"} <= set(k for k, v in m.groupdict().items() if v), (
        f"versioning regex does not parse the pinned tag {dep['currentValue']!r}: {template}")
    assert not rx.match("latest") and not rx.match("nightly"), "versioning regex accepts a floating tag"


def test_forge_e2e_gitlab_has_its_own_group_and_gated_majors():
    """Test infrastructure must not ride the third-party DEPLOY group PR, and a
    GitLab major (config/upgrade-path changes) waits for the Dashboard."""
    cfg = _load_config()
    image_group = _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                           datasource="docker", update="minor").get("groupName")
    for update in ("patch", "minor", "digest"):
        got = _resolve(cfg, manager="custom.regex", dep="gitlab/gitlab-ce",
                       datasource="docker", update=update)
        assert got["enabled"] is True, got
        assert got.get("groupName") and got["groupName"] != image_group, (update, got)
        assert not got.get("dependencyDashboardApproval"), (update, got)
    major = _resolve(cfg, manager="custom.regex", dep="gitlab/gitlab-ce",
                     datasource="docker", update="major")
    assert major.get("dependencyDashboardApproval") is True, major


def _toolchain_manager(cfg: dict) -> dict:
    (mgr,) = [m for m in cfg["customManagers"]
              if any("toolchain/" in p for p in _manager_file_patterns(m))]
    return mgr


def test_toolchain_manager_reads_every_commented_pin_and_only_those():
    """#5052: each toolchain/<tool>.env with a `# renovate:` line is one dep,
    its version the file's _VERSION and, when it has one, its _DIGEST the
    image digest; a pin file without the line (kustomize) is not Renovate's.
    A github-releases pin names how its release tag holds the version
    (extractVersion), or Renovate would compare `v1.2.3` with `1.2.3`."""
    import _lib_toolchain  # noqa: PLC0415  (scripts/tools on sys.path: conftest)
    deps = {d["file"]: d for d in _extract(_toolchain_manager(_load_config()))}
    commented = {f"toolchain/{t}.env": t for t in _lib_toolchain.tools()
                 if "# renovate:" in (REPO / "toolchain" / f"{t}.env").read_text(encoding="utf-8")}
    assert set(deps) == set(commented), (sorted(deps), sorted(commented))
    for rel, tool in commented.items():
        pins = _lib_toolchain.load(tool)
        prefix = tool.upper().replace("-", "_")
        assert deps[rel]["datasource"] in ("docker", "github-releases"), deps[rel]
        if deps[rel]["datasource"] == "github-releases":
            assert deps[rel].get("extractVersion") == "^v(?<version>.+)$", deps[rel]
            assert f"{prefix}_DIGEST" not in pins, deps[rel]
        assert deps[rel]["currentValue"] == pins[f"{prefix}_VERSION"], deps[rel]
        assert deps[rel].get("currentDigest") == pins.get(f"{prefix}_DIGEST"), (
            f"{rel}: put {prefix}_DIGEST right under {prefix}_VERSION, or Renovate "
            f"moves the version without the digest")


def test_toolchain_pins_have_their_own_group_and_gated_majors():
    cfg = _load_config()
    image_group = _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                           datasource="docker", update="minor").get("groupName")
    for d in _extract(_toolchain_manager(cfg)):
        if d["file"] == "toolchain/obi.env":  # its own PR: the next test
            continue
        for update in ("patch", "minor", "digest"):
            got = _resolve(cfg, manager="custom.regex", dep=d["depName"],
                           datasource=d["datasource"], update=update, file=d["file"])
            assert got["groupName"] == "Toolchain binaries" != image_group, (d, update, got)
            assert got["pinDigests"] is False and not got.get("dependencyDashboardApproval"), got
            # prBodyNotes concatenates across rules: only the toolchain note,
            # never the third-party group's `make renovate-fixup` one.
            notes = got.get("prBodyNotes", [])
            assert notes and all("toolchain-fixup" in n for n in notes), (d, update, notes)
            assert not any("renovate-fixup" in n for n in notes), (d, update, notes)
            assert any("make toolchain-fixup" in n for n in got.get("prBodyNotes", [])), got
        major = _resolve(cfg, manager="custom.regex", dep=d["depName"],
                         datasource=d["datasource"], update="major", file=d["file"])
        assert major.get("dependencyDashboardApproval") is True, major


def test_an_obi_bump_is_its_own_pr_and_starts_the_end_to_end_test():
    """OBI's pin lives where Renovate looks (tests/ is under ignorePaths), moves
    alone, and the workflow that runs OBI starts on a PR that changes only it."""
    cfg = _load_config()
    (obi,) = [d for d in _extract(_toolchain_manager(cfg)) if d["file"] == "toolchain/obi.env"]
    assert (obi["depName"], obi["datasource"]) == ("otel/ebpf-instrument", "docker")
    groups = {}
    for update in ("patch", "minor", "digest", "major"):
        got = _resolve(cfg, manager="custom.regex", dep=obi["depName"], datasource="docker",
                       update=update, file=obi["file"])
        groups[update] = got["groupName"]
        assert bool(got.get("dependencyDashboardApproval")) is (update == "major"), (update, got)
        (note,) = got["prBodyNotes"]  # the steps live in the doc; the PR points there
        assert "「Renovate PR 要人補的步驟」 in docs/internal/toolchain-versions.md" in note, (update, got)
    assert set(groups.values()) == {"OBI"}, groups
    doc = (REPO / "docs/internal/toolchain-versions.md").read_text(encoding="utf-8")
    steps = doc.split("\n## Renovate PR 要人補的步驟\n", 1)[1].split("\n## ", 1)[0]
    assert "\n| `OBI` |" in steps, steps
    workflow = yaml.safe_load((REPO / ".github/workflows/obi-e2e.yaml").read_text(encoding="utf-8"))
    assert obi["file"] in workflow[True]["pull_request"]["paths"]  # YAML 1.1 reads `on` as True


def test_vector_has_its_own_group_and_gated_majors():
    """A Vector bump also moves the CI / dev-container Vector CLI and Chart
    appVersion (test_vector_pin_parity.py), so it cannot ride the third-party
    image group PR (#3385); a major waits for the Dashboard."""
    cfg = _load_config()
    image_group = _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                           datasource="docker", update="minor").get("groupName")
    for update in ("patch", "minor", "digest"):
        got = _resolve(cfg, manager="custom.regex", dep="timberio/vector",
                       datasource="docker", update=update)
        assert got["enabled"] is True, got
        assert got.get("groupName") and got["groupName"] != image_group, (update, got)
        assert not got.get("dependencyDashboardApproval"), (update, got)
    major = _resolve(cfg, manager="custom.regex", dep="timberio/vector",
                     datasource="docker", update="major")
    assert major.get("dependencyDashboardApproval") is True, major


def test_prometheus_has_its_own_group_and_gated_majors():
    """A Prometheus bump also moves every promtool pin (test_promtool_pin_parity.py
    binds them to the deployed tag) and the da-read Go module, so it cannot ride
    the third-party image group PR (#4958); a major waits for the Dashboard."""
    cfg = _load_config()
    image_group = _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                           datasource="docker", update="minor").get("groupName")
    for update in ("patch", "minor", "digest"):
        got = _resolve(cfg, manager="custom.regex", dep="prom/prometheus",
                       datasource="docker", update=update)
        assert got["enabled"] is True, got
        assert got.get("groupName") and got["groupName"] != image_group, (update, got)
        assert not got.get("dependencyDashboardApproval"), (update, got)
    for update in ("patch", "minor"):
        go_rule = _resolve(cfg, manager="custom.regex", dep="github.com/prometheus/prometheus",
                           datasource="go", update=update)
        assert go_rule.get("groupName") == _resolve(
            cfg, manager="custom.regex", dep="prom/prometheus", datasource="docker",
            update=update).get("groupName"), (update, go_rule)
    major = _resolve(cfg, manager="custom.regex", dep="prom/prometheus",
                     datasource="docker", update="major")
    assert major.get("dependencyDashboardApproval") is True, major


def test_grafana_plugin_bumps_have_their_own_group_and_gated_majors():
    """TRK-2605: a plugin version is not an image and is not in the scan matrix, so
    it must not ride the third-party image group PR; a major waits for the Dashboard."""
    cfg = _load_config()
    image_group = _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                           datasource="docker", update="minor").get("groupName")
    for update in ("patch", "minor"):
        got = _resolve(cfg, manager="custom.regex", dep="victoriametrics-logs-datasource",
                       datasource="custom.grafana-plugins", update=update)
        assert got["enabled"] is True, got
        assert got.get("groupName") and got["groupName"] != image_group, (update, got)
        assert not got.get("dependencyDashboardApproval"), (update, got)
    major = _resolve(cfg, manager="custom.regex", dep="victoriametrics-logs-datasource",
                     datasource="custom.grafana-plugins", update="major")
    assert major.get("dependencyDashboardApproval") is True, major


def test_renovate_config_validator_if_available():
    """If the official validator is installed, the config must pass its schema check.
    Skipped where renovate isn't available (e.g. the Python Tests CI lane has no node)."""
    validator = shutil.which("renovate-config-validator")
    if not validator:
        pytest.skip("renovate-config-validator not installed (node/renovate absent)")
    res = subprocess.run([validator, str(RENOVATE_JSON)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    assert res.returncode == 0, f"renovate-config-validator failed:\n{res.stdout}\n{res.stderr}"


def test_no_re2_incompatible_lookarounds():
    """Renovate's regex engine is RE2 (linear-time guarantee) — it does NOT support
    lookahead/lookbehind. Python's `re` DOES, so a matchString using them would PASS
    the rest of this suite yet CRASH Renovate at runtime (false confidence). Forbid
    them in the config so this offline guard can never green a config Renovate can't
    parse. (Named groups `(?<name>...)` are fine — only `(?<=`/`(?<!`/`(?=`/`(?!` are
    lookaround.)"""
    cfg = _load_config()
    banned = ["(?=", "(?!", "(?<=", "(?<!"]
    # bumpVersions (#3849) runs its matchStrings through the same engine.
    bump_patterns = [b for r in cfg["packageRules"] for b in r.get("bumpVersions", [])]
    for mgr in [*cfg["customManagers"], *bump_patterns]:
        for s in mgr["matchStrings"]:
            for tok in banned:
                assert tok not in s, (
                    f"RE2 (Renovate) does not support lookaround {tok!r}; it would crash "
                    f"at runtime though Python's re accepts it. Offending matchString: {s[:90]}"
                )


def test_python_minor_bump_requires_dashboard_approval():
    """`python:3.x-slim` numbers its tag by Python FEATURE release, so a 3.13→3.14
    bump is semver-MINOR to Docker but a real language-version jump. Assert a
    packageRule gates python's MINOR updates behind dependencyDashboardApproval (so
    it can't silently auto-flow in the grouped PR), while NOT gating its digest-only
    refresh — the security re-pin must stay automatic."""
    cfg = _load_config()
    gated = [
        r for r in cfg.get("packageRules", [])
        if "python" in r.get("matchDepNames", [])
        and "minor" in r.get("matchUpdateTypes", [])
        and r.get("dependencyDashboardApproval") is True
    ]
    assert gated, "expected a packageRule gating python MINOR bumps behind the Dependency Dashboard"
    for r in gated:
        assert "digest" not in r.get("matchUpdateTypes", []), (
            "python digest-only refresh must stay automatic — only the version (minor) "
            "bump should wait for a Dependency Dashboard tick"
        )


@pytest.mark.parametrize("dep", ["python", "delivered/alpine/kubectl"])
def test_a_gated_minor_does_not_hold_back_the_patches(dep):
    """#5170: one non-major proposal per dependency means 3.15 behind its
    Dashboard tick hid 3.14.11; both are proposed when separateMinorPatch is on."""
    cfg = _load_config()
    got = {u: _resolve(cfg, manager="custom.regex", dep=dep, datasource="docker", update=u)
           for u in ("patch", "minor")}
    assert all(g.get("separateMinorPatch") is True for g in got.values()), got
    assert got["minor"].get("dependencyDashboardApproval") is True
    assert not got["patch"].get("dependencyDashboardApproval")


def test_mariadb_stays_on_the_line_the_chart_runs():
    got = _resolve(_load_config(), manager="custom.regex", dep="mariadb",
                   datasource="docker", update="patch")
    allowed = re.compile(got["allowedVersions"].strip("/"))
    (tag,) = {m for m in re.findall(r"image: mariadb:([0-9.]+)@", (
        REPO / "helm/mariadb-instance/values.yaml").read_text(encoding="utf-8"))}
    assert allowed.match(tag), (tag, allowed.pattern)
    assert not [v for v in ("11.9.1", "12.3.2", "13.0.1") if allowed.match(v)]


# ── #1354: built-in managers ────────────────────────────────────────────────
#
# The assertions below evaluate the packageRules the way Renovate does (every
# `match*` of a rule must hold; later rules override earlier ones) for concrete
# (manager, dep, updateType) cases, instead of grepping for the rule text: a rule
# that is present but shadowed, mis-scoped or mis-spelled reads as "there" to a
# grep and as "not applied" here. The emulator only models exact-string matchers;
# a rule using anything else (glob, /regex/, `!` negation, another match* key)
# FAILS the suite rather than being mis-evaluated. Cross-checked against
# Renovate 44's own applyPackageRules when this was written (#1354).

_EMULATED_MATCHERS = {
    "matchManagers", "matchDatasources", "matchDepTypes",
    "matchDepNames", "matchPackageNames", "matchUpdateTypes",
    # #3849, #5010: only the `<dir>/**` shape, matched against `file`. A case
    # that names no file is never under such a rule (Renovate always has one;
    # the cases below are about rules that do not look at it).
    "matchFileNames",
}


# Renovate's `docker` versioning, ported from
# lib/modules/versioning/docker/index.ts (`_parse`): an optional leading `v` is
# dropped, the text up to the first `-` must be `\d+(.\d+)*\w*`, and a 7-40
# char hex string that is not all digits is a commit hash, not a version.
_DOCKER_VERSION = re.compile(r"\d+(?:\.\d+)*\w*")
_COMMIT_HASH = re.compile(r"[a-f0-9]{7,40}")


def _docker_versioning_parses(tag: str) -> bool:
    if not tag or (_COMMIT_HASH.fullmatch(tag) and not tag.isdigit()):
        return False
    return bool(_DOCKER_VERSION.fullmatch(re.sub(r"^v", "", tag).split("-")[0]))


def _regex_versioning_parses(template: str, tag: str) -> bool:
    m = _py_regex(template[len("regex:"):]).match(tag)
    return bool(m) and {"major", "minor", "patch"} <= {k for k, v in m.groupdict().items() if v}


# Floating tags pinned on purpose: Renovate keeps only their digest fresh, and
# no tag update is wanted. Each entry names the tag it expects, so a re-pin to a
# versioned tag makes the entry stale (and this test says so).
_DIGEST_ONLY_TAGS = {
    # distroless publishes no versioned python3 tags; `nonroot` is the line.
    "gcr.io/distroless/python3-debian13": "nonroot",
}


def test_every_image_tag_parses_under_its_versioning():
    """A tag the effective versioning cannot parse is skipped by Renovate with no
    warning: the dep keeps getting digest refreshes and never a tag update.
    Envoy sat on distroless-v1.38.0 nine patches behind that way (#1243): docker
    versioning reads `distroless-v1.38.0` as no version at all."""
    cfg = _load_config()
    bad, used_floating = [], set()
    for mgr in _image_managers(cfg):
        for dep in _extract(mgr):
            name, tag = dep["depName"], dep.get("currentValue", "")
            got = _resolve(cfg, manager="custom.regex", dep=name, datasource="docker",
                           update="patch", file=dep["file"])
            versioning = got.get("versioning") or mgr.get("versioningTemplate", "")
            if _DIGEST_ONLY_TAGS.get(name) == tag:
                used_floating.add(name)
                continue
            if versioning == "docker":
                ok = _docker_versioning_parses(tag)
            elif versioning.startswith("regex:"):
                ok = _regex_versioning_parses(versioning, tag)
            else:
                ok = False
            if not ok:
                bad.append(f"{dep['file']}: {name}:{tag} under {versioning or 'no versioning'}")
    assert not bad, (
        "Renovate cannot version these tags, so it will never propose a tag update for them; "
        "give the dep a regex versioning in packageRules, or list a floating tag in "
        f"_DIGEST_ONLY_TAGS:\n  " + "\n  ".join(bad))
    assert used_floating == set(_DIGEST_ONLY_TAGS), (
        f"stale _DIGEST_ONLY_TAGS entries (no dep carries that tag any more): "
        f"{sorted(set(_DIGEST_ONLY_TAGS) - used_floating)}")


@pytest.mark.parametrize("tag,ok", [
    ("distroless-v1.38.0", False), ("1.38.0", True), ("v2.56.1", True),
    ("0.64.0-distroless-libc", True), ("nonroot", False), ("abcdef1", False), ("1234567", True),
])
def test_the_docker_versioning_port_agrees_with_renovate(tag, ok):
    """Measured against renovate 43.288.0's docker versioning `isValid`."""
    assert _docker_versioning_parses(tag) is ok


def test_envoy_versioning_takes_only_the_distroless_line():
    cfg = _load_config()
    v = _resolve(cfg, manager="custom.regex", dep="envoyproxy/envoy", datasource="docker",
                 update="patch").get("versioning", "")
    assert v.startswith("regex:"), v
    assert _regex_versioning_parses(v, "distroless-v1.38.9")
    for other in ("v1.38.9", "distroless-dev", "distroless-v1.38.9-dev", "dev-abc"):
        assert not _regex_versioning_parses(v, other), other


def _resolve(cfg: dict, *, manager: str, dep: str, datasource: str,
             update: str, dep_type: str | None = None, file: str | None = None) -> dict:
    facts = {
        "matchManagers": manager, "matchDatasources": datasource,
        "matchDepTypes": dep_type, "matchDepNames": dep,
        "matchPackageNames": dep, "matchUpdateTypes": update,
    }
    out = {"enabled": True, "pinDigests": cfg.get("pinDigests", False)}
    for rule in cfg.get("packageRules", []):
        keys = {k for k in rule if k.startswith(("match", "exclude"))}
        assert keys <= _EMULATED_MATCHERS, (
            f"packageRule uses {sorted(keys - _EMULATED_MATCHERS)}, which this "
            f"emulator does not model — extend _resolve() before relying on it: "
            f"{rule.get('description', '')[:80]}")
        for k in keys:
            if k == "matchFileNames":  # `<dir>/**` or one file, each may be negated
                for v in rule[k]:
                    assert re.fullmatch(r"!?[a-z0-9./-]+/(\*\*|[a-z0-9.-]+)", v), (
                        f"matchFileNames {v!r}: the emulator models only `<dir>/**`, one file "
                        f"and their negation")
                continue
            negated = [v for v in rule[k] if v.startswith("!")]
            # #4653 / #5052: an all-negated `!<prefix>/**` list on matchDepNames
            # (Renovate: matches when the name matches none of the negated globs).
            if negated:
                assert k == "matchDepNames" and negated == rule[k] and all(
                    re.fullmatch(r"![a-z0-9.-]+/\*\*", v) for v in negated), (
                    f"{k} {rule[k]!r}: the emulator models only an all-negated "
                    f"`!<prefix>/**` list on matchDepNames")
                continue
            for v in rule[k]:
                assert not (v.startswith(("/", "!")) or "*" in v), (
                    f"{k} value {v!r} is a pattern; the emulator matches exact strings only")

        def holds(k: str) -> bool:
            if k == "matchFileNames":
                # Renovate: one of the plain patterns (when there are any) and none
                # of the negated ones. A dep with no file (the callers that pass
                # none) matches no pattern.
                plain = [v for v in rule[k] if not v.startswith("!")]
                hit = [v for v in rule[k] if file is not None and fnmatch_path(file, v.lstrip("!"))]
                return (not plain or any(v in hit for v in plain)) and not any(
                    v.startswith("!") for v in hit)
            if rule[k] and all(v.startswith("!") for v in rule[k]):
                return not any(facts[k].startswith(v[1:-2]) for v in rule[k])  # "!x/**" -> "x/"
            return facts[k] in rule[k]

        if all(holds(k) for k in keys):
            for k, v in rule.items():
                if k in keys or k == "description":
                    continue
                # Renovate merges array options marked `mergeable` (prBodyNotes
                # among them) by concatenation, not by the later rule winning.
                if k in _MERGEABLE_ARRAYS and out.get(k):
                    out[k] = out[k] + v
                else:
                    out[k] = v
    return out


#: Array options Renovate concatenates across matching packageRules
#: (`mergeable: true` in its option definitions). Only the one this config uses.
_MERGEABLE_ARRAYS = {"prBodyNotes"}


# (manager, dep, datasource, depType, update) that must NEVER get a Renovate PR,
# each because its counterpart is not a Renovate dep (a one-sided bump is red).
_MUST_BE_DISABLED = [
    # go.mod is the Go SSOT; test_go_toolchain_parity.py binds every builder to it.
    ("dockerfile", "golang", "docker", "stage", "patch"),
    ("dockerfile", "golang", "docker", "stage", "minor"),
    # #3738: da-portal's portal-build stage, bound to the .nvmrc major
    # (test_toolchain_pin_parity.py) — the major only; digest refreshes stay on.
    ("dockerfile", "node", "docker", "stage", "major"),
    # runs-on == dev container base image (test_toolchain_pin_parity.py, runner).
    ("github-actions", "ubuntu", "github-runners", "github-runner", "major"),
    ("devcontainer", "mcr.microsoft.com/devcontainers/base", "docker", "image", "major"),
    ("devcontainer", "mcr.microsoft.com/devcontainers/base", "docker", "image", "minor"),
    # `with:` tool versions, each bound to a devcontainer / Makefile / wrapper pin.
    ("github-actions", "node", "github-releases", "uses-with", "major"),
    ("github-actions", "python", "github-releases", "uses-with", "minor"),
    ("github-actions", "helm", "github-releases", "uses-with", "minor"),
    ("github-actions", "aquasecurity/trivy", "github-releases", "uses-with", "minor"),
    # language versions inside the dev container features, bound to CI / go.mod.
    ("devcontainer", "node", "node-version", None, "major"),
    ("devcontainer", "go", "golang-version", None, "patch"),
]


@pytest.mark.parametrize("manager,dep,datasource,dep_type,update", _MUST_BE_DISABLED)
def test_ci_bound_pins_are_not_renovates(manager, dep, datasource, dep_type, update):
    got = _resolve(_load_config(), manager=manager, dep=dep, datasource=datasource,
                   dep_type=dep_type, update=update)
    assert got["enabled"] is False, (
        f"{manager} would open a PR for {dep} ({dep_type}, {update}); its other side "
        f"is not a Renovate dep, so the bump is one-sided and a parity guard goes red.")


# The three places Renovate can see the Python version. .python-version is the
# source (pyenv manager, docker datasource); the Dockerfile FROMs and the dev
# container feature are literals the parity test binds to it.
_PYTHON_SITES = [
    ("pyenv", "python", "docker", None),
    ("dockerfile", "python", "docker", "final"),
    ("devcontainer", "python", "python-version", None),
]


@pytest.mark.parametrize("update", ["patch", "minor"])
def test_python_moves_as_one_group_across_every_manager(update):
    """A bump that moves one copy of the Python version and not the others is
    red by construction (test_toolchain_pin_parity.py) — so every manager that
    sees `python` must land it in the SAME PR, and minors still wait for a tick."""
    cfg = _load_config()
    got = [_resolve(cfg, manager=m, dep=d, datasource=ds, dep_type=t, update=update)
           for m, d, ds, t in _PYTHON_SITES]
    assert all(g["enabled"] is True for g in got), got
    groups = {g.get("groupName") for g in got}
    assert len(groups) == 1 and None not in groups, f"python splits across groups: {groups}"
    assert all(g["pinDigests"] is False for g in got), got
    assert all(bool(g.get("dependencyDashboardApproval")) is (update == "minor") for g in got), got


@pytest.mark.parametrize("manager,dep,datasource,dep_type", [
    # github-actions is not here: every action is SHA-pinned (#4327) —
    # test_every_action_is_sha_pinned_and_renovate_keeps_it_so.
    ("dockerfile", "alpine", "docker", "final"),
    ("devcontainer", "ghcr.io/devcontainers/features/go", "docker", "feature"),
])
def test_each_builtin_manager_is_one_group_without_digest_pinning(manager, dep, datasource, dep_type):
    """One PR per manager (so every occurrence of a dep moves together — the
    single-version-per-action guard), and no pin-to-digest/SHA side effect."""
    cfg = _load_config()
    got = _resolve(cfg, manager=manager, dep=dep, datasource=datasource,
                   dep_type=dep_type, update="minor")
    assert got["enabled"] is True, f"{manager}/{dep} is disabled"
    assert got.get("groupName"), f"{manager}/{dep} has no groupName — one PR per dep"
    assert got["pinDigests"] is False, (
        f"{manager}/{dep} inherits the global pinDigests=true: Renovate would open a "
        f"pin PR rewriting every ref to a digest/SHA (deliberately out of #1354).")
    assert not got.get("dependencyDashboardApproval"), f"{manager}/{dep} minor is gated"


_WORKFLOW_GLOBS = (".github/workflows/*.yml", ".github/workflows/*.yaml",
                   ".github/actions/**/*.yml", ".github/actions/**/*.yaml")
_USES_LINE = re.compile(r"^\s*-?\s*uses:\s*(?P<ref>[^\s#]+)(?P<rest>.*)$", re.M)
_GITHUB_OWNED = ("actions", "github")


def _action_uses() -> list[tuple[str, str, str]]:
    """(file, `owner/repo[/path]@ref`, trailing text) for every `uses:` of a
    repository action, GitHub-owned ones included (#4327). Raw text on purpose:
    the `# vX.Y.Z` comment is what Renovate reads back as currentValue, and a
    YAML parse would throw it away."""
    out = []
    for pattern in _WORKFLOW_GLOBS:
        for f in sorted(REPO.glob(pattern)):
            for m in _USES_LINE.finditer(f.read_text(encoding="utf-8")):
                ref = m.group("ref").strip("'\"")
                if ref.startswith(("./", "docker://")):
                    continue
                out.append((f.relative_to(REPO).as_posix(), ref, m.group("rest")))
    return out


def test_every_action_is_sha_pinned_and_renovate_keeps_it_so():
    """A tag can be re-pointed upstream; a commit SHA cannot. Every action,
    GitHub-owned ones included (#4327), is `@<40-hex>  # vX.Y.Z` (the comment
    is Renovate's currentValue), and Renovate keeps every one of them pinned:
    one rule for the whole manager, no list to keep in step with the
    workflows."""
    uses = _action_uses()
    owned = [r for _, r, _ in uses if r.split("/")[0] in _GITHUB_OWNED]
    assert len(uses) >= 200 and len(owned) >= 100, (
        f"anti-vacuity: expected every workflow's actions, got {len(uses)} ({len(owned)} GitHub-owned)")
    bad = [(f, r) for f, r, rest in uses
           if not re.fullmatch(r"[^@]+@[0-9a-f]{40}", r)
           or not re.fullmatch(r"\s+#\s+v\d+\.\d+\.\d+\s*", rest)]
    assert not bad, f"actions not pinned as `@<sha> # vX.Y.Z`: {bad}"
    repos = {"/".join(r.split("@")[0].split("/")[:2]) for _, r, _ in uses}
    cfg = _load_config()
    for repo in sorted(repos):
        for update in ("patch", "minor", "major", "digest"):
            got = _resolve(cfg, manager="github-actions", dep=repo, datasource="github-tags",
                           dep_type="action", update=update)
            assert got["pinDigests"] is True, f"{repo} ({update}) is SHA-pinned but Renovate would not keep it pinned"
    listed = [r for r in cfg["packageRules"] if "github-actions" in r.get("matchManagers", [])
              and "pinDigests" in r]
    assert [(r["matchManagers"], r["pinDigests"], r.get("matchDepNames")) for r in listed] == \
        [(["github-actions"], True, None)], (
        f"one rule turns pinDigests on for every action, and no other rule touches it: {listed}")


def test_builtin_manager_groups_are_distinct_and_not_the_image_group():
    cfg = _load_config()
    samples = {
        "github-actions": ("aquasecurity/trivy-action", "github-tags", "action"),
        "dockerfile": ("alpine", "docker", "final"),
        "devcontainer": ("ghcr.io/devcontainers/features/go", "docker", "feature"),
    }
    groups = {m: _resolve(cfg, manager=m, dep=d, datasource=ds, dep_type=t, update="patch").get("groupName")
              for m, (d, ds, t) in samples.items()}
    image_group = _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                           datasource="docker", update="minor").get("groupName")
    assert image_group, "the #902 image group vanished"
    assert len(set(groups.values())) == len(groups) and image_group not in groups.values(), (
        f"built-in managers must each have their own group, separate from the #902 "
        f"image group {image_group!r}: {groups}")


@pytest.mark.parametrize("manager,dep,datasource,dep_type", [
    ("github-actions", "actions/checkout", "github-tags", "action"),
    ("dockerfile", "alpine", "docker", "final"),
    ("devcontainer", "ghcr.io/devcontainers/features/node", "docker", "feature"),
])
def test_builtin_manager_majors_wait_for_the_dashboard(manager, dep, datasource, dep_type):
    got = _resolve(_load_config(), manager=manager, dep=dep, datasource=datasource,
                   dep_type=dep_type, update="major")
    assert got["enabled"] is True and got.get("dependencyDashboardApproval") is True, got


def test_dockerfile_manager_never_co_owns_a_custom_regex_ref():
    """The dockerfile manager also extracts `COPY --from=<image>` refs. Any Dockerfile
    ref custom.regex already owns (today: the da-tools amtool COPY, #2294) must be
    disabled for the dockerfile manager, or the same line has two owners in two
    groups and the pair custom.regex keeps in ONE PR splits. Derived from what
    custom.regex actually extracts, not from a list written here."""
    cfg = _load_config()
    owned = {d["depName"] for m in cfg["customManagers"] for d in _extract(m)
             if Path(d["file"]).name.startswith("Dockerfile")}
    assert "prom/alertmanager" in owned, (
        f"expected custom.regex to own the da-tools amtool COPY; owned={sorted(owned)}")
    co_owned = [dep for dep in sorted(owned)
                if _resolve(cfg, manager="dockerfile", dep=dep, datasource="docker",
                            dep_type="final", update="patch")["enabled"]]
    assert not co_owned, f"dockerfile manager would also bump custom.regex refs: {co_owned}"


def test_tests_tree_is_out_of_renovates_reach():
    """tests/** images (the federation-e2e compose mirrors, the bench Dockerfiles)
    are held by bindings (test_federation_e2e_mirrors_deploy_sot.py, _SCAN_EXEMPT),
    not by Renovate. ignorePaths is spelled out here rather than inherited from
    config:recommended so a preset change cannot silently widen the reach."""
    cfg = _load_config()
    assert "docker-compose" not in cfg["enabledManagers"]
    ignored = set(cfg.get("ignorePaths", []))
    assert {"**/tests/**", "**/test/**"} <= ignored, sorted(ignored)
    anchors = [p for p in repo_files() if p.is_relative_to(REPO / "tests")
               and (p.name == "Dockerfile" or p.name.startswith("docker-compose"))]
    assert anchors, "no Dockerfile / compose under tests/ — re-derive what this guards"


def test_vendored_third_party_tree_is_out_of_renovates_reach():
    """The vendored yaml.v3 tree carries upstream's own workflow, which the
    github-actions manager picks up; any edit there changes the directory's h1:
    hash that test_vendored_yaml_v3.py pins to upstream v3.0.5, so Renovate's own
    "GitHub Actions" PR turned Python Tests red (#3345). The vendored tree is
    refreshed only by re-vendoring upstream, never by a per-file bump."""
    ignored = set(_load_config().get("ignorePaths", []))
    assert "**/third_party/**" in ignored, sorted(ignored)
    anchor = (REPO / "components/threshold-exporter/app/third_party/yaml.v3"
              / ".github/workflows/codeql.yaml")
    assert anchor.is_file(), f"{anchor} gone — re-derive what this guards"


def _go_module_manager(cfg: dict, module: str) -> dict:
    """The ONE go-datasource custom manager whose extraction includes `module`."""
    owners = [m for m in cfg["customManagers"] if m.get("datasourceTemplate") == "go"
              and any(d["depName"] == module for d in _extract(m))]
    assert len(owners) == 1, (module, owners)
    return owners[0]


def _go_module_deps(cfg: dict, module: str) -> list[dict]:
    """What the go manager owning `module` extracts: exactly that require line of
    da-read's go.mod, so it neither misses it nor touches another line."""
    deps = _extract(_go_module_manager(cfg, module))
    assert [(d["file"], d["depName"]) for d in deps] == [
        ("components/da-read/go.mod", module)], deps
    return deps


def test_da_read_alertmanager_requirement_moves_with_the_image_refs():
    """#3206: components/da-read/go.mod links the Alertmanager amtool is
    (test_da_tools_amtool_pin_parity.py holds the version equal to the
    Dockerfile's amtool tag). gomod leaves that line alone (#5010), so one
    custom manager reads it; it must extract exactly it, at the tag the image refs carry,
    and land in the SAME group as those refs — or every Alertmanager bump turns
    the pin test red in Renovate's own PR."""
    cfg = _load_config()
    deps = _go_module_deps(cfg, "github.com/prometheus/alertmanager")
    matrix_mgr = _matrix_manager(cfg)
    image_tags = {d["currentValue"] for m in cfg["customManagers"] if m is not matrix_mgr
                  for d in _extract(m) if d.get("depName") == "prom/alertmanager"}
    assert image_tags == {deps[0]["currentValue"]}, (image_tags, deps)
    for update in ("minor", "patch"):
        image_group = _resolve(cfg, manager="custom.regex", dep="prom/alertmanager",
                               datasource="docker", update=update).get("groupName")
        go_group = _resolve(cfg, manager="custom.regex", dep="github.com/prometheus/alertmanager",
                            datasource="go", update=update).get("groupName")
        assert image_group and go_group == image_group, (update, image_group, go_group)


def test_da_read_prometheus_requirement_moves_with_the_image_refs():
    """#3206: components/da-read/go.mod requires the Go module of the deployed
    Prometheus (test_da_read_prometheus_pin_parity.py: image v3.X.Y is module
    v0.3XX.Y). #3385 bumped the image alone and that pin test went red on main.
    The require line must be extracted, sit at the module version of the tag the
    image refs carry, ride the SAME group PR for minor / patch, and wait for the
    Dashboard on a major like the image does."""
    cfg = _load_config()
    (dep,) = _go_module_deps(cfg, "github.com/prometheus/prometheus")
    matrix_mgr = _matrix_manager(cfg)
    image_tags = {d["currentValue"] for m in cfg["customManagers"] if m is not matrix_mgr
                  for d in _extract(m) if d.get("depName") == "prom/prometheus"}
    assert len(image_tags) == 1, image_tags
    (tag,) = image_tags
    major, minor, patch = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag).groups()
    assert dep["currentValue"] == f"v0.{major}{int(minor):02d}.{patch}", (tag, dep)
    for update in ("minor", "patch"):
        image_group = _resolve(cfg, manager="custom.regex", dep="prom/prometheus",
                               datasource="docker", update=update).get("groupName")
        go_rule = _resolve(cfg, manager="custom.regex", dep="github.com/prometheus/prometheus",
                           datasource="go", update=update)
        assert image_group and go_rule.get("groupName") == image_group, (update, image_group, go_rule)
        assert not go_rule.get("dependencyDashboardApproval"), (update, go_rule)
    major_rule = _resolve(cfg, manager="custom.regex", dep="github.com/prometheus/prometheus",
                          datasource="go", update="major")
    assert major_rule.get("dependencyDashboardApproval") is True, major_rule


def test_da_read_prometheus_versioning_reads_the_module_as_the_image_version():
    """The Go proxy lists github.com/prometheus/prometheus's legacy
    v2.*+incompatible tags beside the v0.3XX.Y ones; under semver
    v2.55.1+incompatible outranks v0.315.1 and Renovate would propose it. The
    regex versioning must read the require as image major/minor/patch, put a
    Prometheus major in the major digit, and refuse legacy, rc and pre-v3 tags."""
    mgr = _go_module_manager(_load_config(), "github.com/prometheus/prometheus")
    template = mgr.get("versioningTemplate", "")
    assert template.startswith("regex:"), template
    rx = _py_regex(template[len("regex:"):])
    for version, want in (("v0.315.1", ("3", "15", "1")), ("v0.305.2", ("3", "05", "2")),
                          ("v0.400.0", ("4", "00", "0"))):
        m = rx.match(version)
        assert m and (m["major"], m["minor"], m["patch"]) == want, (version, m)
    for refused in ("v2.55.1+incompatible", "v2.5.0", "v0.316.0-rc.2", "v0.35.0", "v0.3150.0"):
        assert not rx.match(refused), refused


# ---------------------------------------------------------------------------
# #3849: a Renovate PR that moves an image in a git-only chart must raise that
# chart's `version` too, or chart-version-bump (#1269) holds the PR red. The
# git-only set is not restated here: it is helm/*/Chart.yaml minus the charts a
# release line pushes — the same derivation check_chart_version_bump.py uses.
# ---------------------------------------------------------------------------

def _git_only_charts() -> set[str]:
    """Chart DIRECTORIES whose chart NAME no release line pushes — the guard
    keys on the name (discover_pushed_charts), a rule on the directory."""
    import sys
    import yaml
    for path in (REPO / "scripts" / "tools" / "lint", REPO / "scripts" / "tools"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    from check_chart_ship_surface import discover_pushed_charts
    pushed = set(discover_pushed_charts(REPO))
    names = {c.parent.name: yaml.safe_load(c.read_text(encoding="utf-8"))["name"]
             for c in (REPO / "helm").glob("*/Chart.yaml")}
    return {d for d, name in names.items() if name not in pushed}


def _bump_rules(cfg: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for rule in cfg["packageRules"]:
        if "bumpVersions" not in rule:
            continue
        files = rule.get("matchFileNames", [])
        assert len(files) == 1 and re.fullmatch(r"helm/[a-z0-9-]+/\*\*", files[0]), (
            f"a bumpVersions rule must name exactly one chart directory, got {files}")
        chart = files[0].split("/")[1]
        assert chart not in out, f"two bumpVersions rules for {chart}"
        out[chart] = rule
    return out


def test_bump_rules_cover_exactly_the_git_only_charts():
    """A git-only chart without a rule: its Renovate PRs go red on the bump
    guard. A pushed chart with one: its version is stamped at the release
    (ADR-504), and Renovate would move it between releases."""
    git_only = _git_only_charts()
    assert git_only, "no git-only chart found: the derivation is broken, not the config"
    rules = _bump_rules(_load_config())
    assert set(rules) == git_only, (
        f"missing a rule: {sorted(git_only - set(rules))}; "
        f"rule for a chart a release line pushes (or that does not exist): {sorted(set(rules) - git_only)}")


def test_each_bump_rule_raises_its_own_charts_version():
    """The rule is scoped by PATH only (any manager editing the chart — the
    custom.regex values pins and the dockerfile manager's bundled Dockerfiles
    both change the package) and carries nothing but the bump and its rebase
    policy: an extra key (enabled, groupName, matchDatasources…) would change
    or silently cancel what the chart's updates do. It bumps that chart's
    Chart.yaml `version` — matched once, on the real key (not appVersion, not
    a history comment)."""
    import yaml
    for chart, rule in _bump_rules(_load_config()).items():
        assert set(rule) == {"description", "matchFileNames", "bumpVersions", "rebaseWhen"}, (
            chart, sorted(rule))
        # A second PR bumping the same chart off the same base would land the
        # same version twice; rebasing when behind makes the next run bump anew.
        assert rule["rebaseWhen"] == "behind-base-branch", chart
        assert len(rule["bumpVersions"]) == 1, chart
        bump = rule["bumpVersions"][0]
        assert bump.get("filePatterns") == [f"helm/{chart}/Chart.yaml"], (chart, bump.get("filePatterns"))
        assert bump.get("bumpType") == "patch", chart
        text = (REPO / "helm" / chart / "Chart.yaml").read_text(encoding="utf-8")
        hits = [m.group("version") for s in bump["matchStrings"] for m in _py_regex(s).finditer(text)]
        assert hits == [str(yaml.safe_load(text)["version"])], (
            f"{chart}: matchStrings must hit the `version:` key exactly once, got {hits}")


def test_every_renovate_edit_in_a_git_only_chart_is_under_its_bump_rule():
    """Each file a customManager extracts a dep from inside a git-only chart
    must sit under that chart's rule; a manager that starts editing a file the
    rule does not cover would move the image without the bump."""
    cfg = _load_config()
    rules = _bump_rules(cfg)
    edited = {d["file"] for mgr in cfg["customManagers"] for d in _extract(mgr)}
    # The dockerfile manager's default file names (Renovate 44
    # lib/modules/manager/dockerfile): bundled Dockerfiles ship in the chart.
    dockerfile = re.compile(r"(^|/|\.)([Dd]ocker|[Cc]ontainer)file$|(^|/)([Dd]ocker|[Cc]ontainer)file[^/]*$")
    edited |= {f.relative_to(REPO).as_posix() for f in repo_files()
               if f.is_relative_to(REPO / "helm")
               and dockerfile.search(f.relative_to(REPO).as_posix())}
    for path in sorted(edited):
        parts = path.split("/")
        if parts[0] != "helm" or parts[1] not in rules:
            continue
        assert fnmatch_path(path, rules[parts[1]]["matchFileNames"][0]), (path, rules[parts[1]])
    touched = {p.split("/")[1] for p in edited if p.startswith("helm/")}
    assert touched & set(rules), "no Renovate-managed file in any git-only chart: the walk is broken"


def fnmatch_path(path: str, glob: str) -> bool:
    """Renovate's matchFileNames for the two shapes used here: `dir/**` and one file."""
    return path.startswith(glob[:-2]) if glob.endswith("/**") else path == glob


@pytest.mark.parametrize("manager,dep,datasource,dep_type", [
    ("custom.regex", "busybox", "docker", None),
    ("dockerfile", "alpine", "docker", "final"),
])
def test_an_image_bump_in_a_git_only_chart_carries_that_charts_bump(manager, dep, datasource, dep_type):
    """Resolved the way Renovate applies packageRules, for every git-only
    chart: the chart rule adds its bump and changes nothing else (group,
    enabled, approval stay as before)."""
    cfg = _load_config()
    case = {"manager": manager, "dep": dep, "datasource": datasource, "update": "patch",
            "dep_type": dep_type}
    without = _resolve(cfg, **case)
    for chart in sorted(_git_only_charts()):
        with_file = _resolve(cfg, **case, file=f"helm/{chart}/values.yaml")
        assert [b["name"] for b in with_file.get("bumpVersions", [])] == [f"chart-{chart}"], with_file
        rest = {k: v for k, v in with_file.items() if k not in ("bumpVersions", "rebaseWhen")}
        assert rest == without, chart


def test_a_pushed_chart_gets_no_bump():
    """tenant-api's own pins: its version is stamped at the release (ADR-504)."""
    got = _resolve(_load_config(), manager="custom.regex", dep="alpine/git",
                   datasource="docker", update="patch", file="helm/tenant-api/values.yaml")
    assert "bumpVersions" not in got, got


# ── #4653: the customer-delivered pins ──────────────────────────────────────


def _delivered_pin_table() -> dict[str, tuple[str, str]]:
    """`packageName -> (tag, digest)` for the third-party refs da-tools init
    hands out, read through the same import the nightly drift guard uses."""
    import importlib.util
    path = REPO / "scripts" / "ops" / "check_image_refs_resolve.py"
    spec = importlib.util.spec_from_file_location("_renovate_cirr", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    table = {}
    for ref in mod.delivered_refs(REPO):
        if ref.startswith("ghcr.io/vencil/"):
            continue                    # ours: tag-only, the release flow moves it
        name_tag, _, digest = ref.partition("@")
        name, _, tag = name_tag.rpartition(":")
        table[name] = (tag, digest)
    return table


def test_every_delivered_third_party_pin_is_renovates_with_its_digest():
    """Each third-party pin da-tools init writes is `tag@sha256:<64 hex>` and is
    extracted from _init_pins.py with exactly that tag and digest. A pin that
    loses its anchor, its digest or its order (version line, then digest line)
    drops out of the extraction, and then no Renovate PR will ever move it."""
    cfg = _load_config()
    table = _delivered_pin_table()
    assert len(table) >= 2, f"anti-vacuity: the delivered pin table shrank: {table}"
    for name, (tag, digest) in table.items():
        assert tag and re.fullmatch(r"sha256:[0-9a-f]{64}", digest), (
            f"delivered pin {name}:{tag}@{digest!r} is not tag@sha256 (#4653)")
    extracted = {d["packageName"]: (d["currentValue"], d.get("currentDigest"))
                 for m in _delivered_managers(cfg) for d in _extract(m)
                 if d["file"] == "scripts/tools/ops/_init_pins.py"}
    assert extracted == table, (
        f"\n  pin table : {table}\n  extracted : {extracted}\n"
        "every delivered third-party pin needs its `# renovate:` anchor right "
        "above its version and digest constants (renovate.json, #4653)")


def test_each_delivered_image_moves_every_site_in_one_pr():
    """Same depName at every site, each site at the same version (and digest
    where it carries one), so Renovate's one PR per depName updates them all and
    neither the nightly drift guard nor the portal preview comparison goes red
    in it."""
    cfg = _load_config()
    deps = [d for m in _delivered_managers(cfg) for d in _extract(m)]
    for name, files in DELIVERED_SITES.items():
        mine = [d for d in deps if d["depName"] == name]
        assert {d["file"] for d in mine} == files, (name, sorted(d["file"] for d in mine))
        assert Counter(d["file"] for d in mine) == dict.fromkeys(files, 1), (name, mine)
        assert len({d["currentValue"] for d in mine}) == 1, mine
        assert len({d["currentDigest"] for d in mine if "currentDigest" in d}) == 1, mine
        assert len({d["packageName"] for d in mine}) == 1, mine
    assert {d["depName"] for d in deps} == DELIVERED_DEPNAMES


def _nightly_job_refs(job: str) -> list[str]:
    import yaml
    doc = yaml.safe_load((REPO / NIGHTLY).read_text(encoding="utf-8"))
    return [row["ref"] for row in doc["jobs"][job]["strategy"]["matrix"]["include"]]


def _ref(d: dict, name_key: str) -> str:
    return f"{d[name_key]}:{d['currentValue']}@{d['currentDigest']}"


def test_each_nightly_manager_reads_only_its_own_job():
    """The scan-thirdparty and scan-delivered matrices are both in one file, and
    both carry `ref: "<image>:<tag>@sha256:…"` rows, so a manager scoped by file
    alone would take the other's rows — the delivered kubectl row into the
    third-party group PR, under the chart's depName. Each manager's extraction
    must be EXACTLY its job's digest-pinned rows, read independently through
    YAML."""
    cfg = _load_config()
    thirdparty = sorted(_ref(d, "depName") for d in _extract(_matrix_manager(cfg)))
    assert thirdparty == sorted(r for r in _nightly_job_refs("scan-thirdparty") if "@sha256:" in r)
    delivered = sorted(_ref(d, "packageName") for m in _delivered_managers(cfg)
                       for d in _extract(m) if d["file"] == NIGHTLY)
    assert delivered == sorted(r for r in _nightly_job_refs("scan-delivered") if "@sha256:" in r)
    assert len(delivered) == len(DELIVERED_DEPNAMES), delivered


def test_delivered_images_have_their_own_prs_and_policy():
    """#4653's packageRule: never the third-party deploy group, one PR per image, a 3-day release age, a kubectl
    minor behind the Dashboard, no majors, digests kept."""
    cfg = _load_config()
    chart_image = _resolve(cfg, manager="custom.regex", dep="alpine/git",
                           datasource="docker", update="patch")
    image_group = chart_image.get("groupName")
    assert any("renovate-fixup" in n for n in chart_image.get("prBodyNotes", [])), chart_image
    assert image_group == _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                                   datasource="docker", update="minor").get("groupName")
    groups = set()
    for dep in sorted(DELIVERED_DEPNAMES):
        for update in ("patch", "minor", "digest"):
            got = _resolve(cfg, manager="custom.regex", dep=dep, datasource="docker", update=update)
            assert got["enabled"] is True, (dep, update, got)
            assert got.get("groupName") and got["groupName"] != image_group, (dep, update, got)
            assert got.get("minimumReleaseAge") == "3 days", (dep, update, got)
            assert got["pinDigests"] is True, (dep, update, got)
            assert not any("renovate-fixup" in n for n in got.get("prBodyNotes", [])), (
                f"{dep} {update} inherits the third-party group's renovate-fixup note "
                f"(prBodyNotes concatenates): {got.get('prBodyNotes')}")
            assert any("#4653" in n for n in got.get("prBodyNotes", [])), (dep, update, got)
            gated = bool(got.get("dependencyDashboardApproval"))
            assert gated is (dep == "delivered/alpine/kubectl" and update == "minor"), (dep, update, got)
            groups.add((dep, got["groupName"]))
        major = _resolve(cfg, manager="custom.regex", dep=dep, datasource="docker", update="major")
        assert major["enabled"] is False, (dep, major)
    assert len({g for _, g in groups}) == len(DELIVERED_DEPNAMES), groups


# ---------------------------------------------------------------------------
# #5209: the GitHub Actions a customer runs. _init_pins.py writes each ref once;
# the wizard's workflow is generated from it; the docs quote it.
# ---------------------------------------------------------------------------


def _wizard_lines() -> list[str]:
    """Every line the generated file holds, one deploy method's own included."""
    parts = json.loads((REPO / WIZARD_WORKFLOW).read_text(encoding="utf-8"))["lines"]
    return [ln for part in parts
            for ln in ([part] if isinstance(part, str) else sum(part.values(), []))]


def _action_deps(cfg: dict) -> list[dict]:
    return [d for m in cfg["customManagers"] if m.get("datasourceTemplate") == "github-tags"
            for d in _extract(m)]


def _as_ref(d: dict) -> str:
    """The dep as it is written: `owner/repo@v6`, or `owner/repo@<sha> # v2.9.4`."""
    at = f"{d['currentDigest']} # {d['currentValue']}" if "currentDigest" in d else d["currentValue"]
    return f"{d['depName']}@{at}"


def test_every_delivered_action_is_renovates_wherever_it_is_written():
    """An action ref Renovate does not read stays behind in the PR that moves
    the others: the generated copy goes red, a docs line just goes stale."""
    import _init_pins  # noqa: PLC0415  (scripts/tools/ops on sys.path: conftest)
    deps = _action_deps(_load_config())
    pins = sorted(v for k, v in vars(_init_pins).items() if k.endswith("_ACTION"))
    assert len(pins) >= 3, f"anti-vacuity: the delivered actions shrank: {pins}"
    assert sorted(_as_ref(d) for d in deps if d["file"] == INIT_PINS) == pins

    in_json = [ln.split("uses: ", 1)[1] for ln in _wizard_lines()
               if re.match(r"\s*(?:- )?uses: ", ln)]
    assert set(in_json) == set(pins), (in_json, pins)
    assert Counter(_as_ref(d) for d in deps if d["file"] == WIZARD_WORKFLOW) == Counter(in_json)

    quoted = Counter()
    for f in repo_files(".md"):
        rel = f.relative_to(REPO).as_posix()
        if rel.startswith(("docs/", "changelog.d/")):
            for ref in re.findall(r"uses:[ \t]*([\w.-]+/[\w.-]+@v\d+(?![\w.]))",
                                  f.read_text(encoding="utf-8")):
                quoted[rel, ref] += 1
    # The scan reads something; how many copies the docs hold is theirs to choose.
    assert any(rel.startswith("docs/") for rel, _ in quoted), (
        f"anti-vacuity: `uses:` lines quoted in the docs: {quoted}")
    assert Counter((d["file"], _as_ref(d)) for d in deps
                   if d["file"] not in (INIT_PINS, WIZARD_WORKFLOW)) == quoted


def test_a_delivered_action_moves_in_the_pr_that_moves_the_workflows():
    """The platform's own `uses:` and the delivered ones share a group, a major
    waits for the same tick, and Renovate never turns a major tag into a SHA."""
    cfg = _load_config()
    for d in _action_deps(cfg):
        for update in ("digest", "patch", "minor", "major"):
            ours = _resolve(cfg, manager="github-actions", dep=d["depName"],
                            datasource="github-tags", dep_type="action", update=update)
            theirs = _resolve(cfg, manager="custom.regex", dep=d["depName"],
                              datasource="github-tags", update=update, file=d["file"])
            assert theirs["enabled"] is True and theirs["pinDigests"] is False, (d, theirs)
            assert theirs["groupName"] == ours["groupName"], (d, update, ours, theirs)
            assert bool(theirs.get("dependencyDashboardApproval")) is bool(
                ours.get("dependencyDashboardApproval")), (d, update, ours, theirs)
    (tags,) = [m for m in cfg["customManagers"] if m.get("datasourceTemplate") == "github-tags"
               and any("currentDigest" not in d for d in _extract(m))]
    # docker versioning: `v6` is offered `v7`, not `v7.0.1`.
    assert tags["versioningTemplate"] == "docker"
    # The workflows' own versioning: with another one, a floating `v3` next to
    # `v3.0.0` upstream can be picked here and `v3.0.0` there.
    (shas,) = [m for m in cfg["customManagers"] if m.get("datasourceTemplate") == "github-tags"
               and any("currentDigest" in d for d in _extract(m))]
    assert shas["versioningTemplate"] == "github-actions"


# ---------------------------------------------------------------------------
# #5010: gomod, for the components/** Go modules only (owner ruling, T7). The
# reach is derived from the go.mod files in the tree, and what a local
# `replace` satisfies from the go.mod text, so a new module or replace is
# judged without editing a list here.
# ---------------------------------------------------------------------------

_GO_SCOPE = "components/"
# da-read's requirements are the loader of the deployed Prometheus / amtool
# (#3206): two move with the image refs (custom.regex), the rest follow them.
# The rebuilt amtool / promtool are the deployed release plus named bumps.
_GO_OFF_IN_SCOPE = {"components/da-read/go.mod",
                    "components/da-tools/app/rebuilt/amtool/go.mod",
                    "components/da-tools/app/rebuilt/promtool/go.mod"}
_REPLACE_LINE = re.compile(r"^\s*(?:replace\s+)?(?P<mod>\S+)(?:\s+v\S+)?\s+=>\s+(?P<to>\.\.?/\S*)", re.M)


def _ignored(cfg: dict, path: str) -> bool:
    """Renovate's ignorePaths for the `**/<dir>/**` shape every entry here has."""
    out = False
    for glob in cfg.get("ignorePaths", []):
        assert re.fullmatch(r"\*\*/[a-z_]+/\*\*", glob), glob
        out = out or f"/{glob[3:-3]}/" in f"/{path}"
    return out


def _go_mods_in_reach(cfg: dict) -> list[str]:
    return sorted(rel for rel in (p.relative_to(REPO).as_posix() for p in repo_files()
                                  if p.name == "go.mod") if not _ignored(cfg, rel))


def _gomod(cfg: dict, file: str, dep: str = "github.com/example/dep", *,
           update: str = "minor", dep_type: str = "require", datasource: str = "go") -> dict:
    return _resolve(cfg, manager=GO_MANAGER, dep=dep, datasource=datasource,
                    update=update, dep_type=dep_type, file=file)


def _go_mods_on(cfg: dict) -> list[str]:
    return [m for m in _go_mods_in_reach(cfg) if m.startswith(_GO_SCOPE) and m not in _GO_OFF_IN_SCOPE]


def test_gomod_reaches_only_the_components_modules():
    """A require is Renovate's only in a go.mod under components/** (less
    da-read); the scripts/** bench modules are in reach of the manager but
    left off."""
    cfg = _load_config()
    mods = _go_mods_in_reach(cfg)
    assert _GO_OFF_IN_SCOPE <= set(mods), (_GO_OFF_IN_SCOPE, mods)
    on = [m for m in mods if _gomod(cfg, m)["enabled"]]
    assert on and on == _go_mods_on(cfg), (mods, on)
    off = [m for m in mods if not m.startswith(_GO_SCOPE)]
    assert off, "no go.mod outside components/ in reach — re-derive what this guards"


@pytest.mark.parametrize("dep,datasource,dep_type", [
    # the Go SSOT (test_go_toolchain_parity.py binds every builder to it)
    ("go", "golang-version", "golang"),
    ("go", "golang-version", "toolchain"),
    # extracted as enabled:false; an `enabled: true` rule would switch it back on
    ("github.com/example/dep", "go", "indirect"),
])
def test_gomod_keeps_the_go_line_and_indirect_requirements_off(dep, datasource, dep_type):
    cfg = _load_config()
    for mod in _go_mods_in_reach(cfg):
        got = _gomod(cfg, mod, dep, dep_type=dep_type, datasource=datasource)
        assert got["enabled"] is False, (mod, dep_type, got)


def test_gomod_is_one_monthly_group_behind_the_image_prs():
    cfg = _load_config()
    image = _resolve(cfg, manager="custom.regex", dep="grafana/grafana",
                     datasource="docker", update="minor")
    others = {_resolve(cfg, manager=m, dep=d, datasource=ds, dep_type=t, update="minor").get("groupName")
              for m, d, ds, t in (("github-actions", "actions/checkout", "github-tags", "action"),
                                  ("dockerfile", "alpine", "docker", "final"),
                                  ("devcontainer", "ghcr.io/devcontainers/features/node", "docker", "feature"),
                                  ("pyenv", "python", "docker", None))} | {image.get("groupName")}
    mods = _go_mods_on(cfg)
    seen = set()
    for mod in mods:
        for update in ("minor", "patch", "digest"):
            got = _gomod(cfg, mod, update=update)
            seen.add(got.get("groupName"))
            assert got["pinDigests"] is False, (mod, got)
            assert not got.get("dependencyDashboardApproval"), (mod, update, got)
            # tidy tenant-api through its replace; a major moves the imports too
            assert {"gomodTidyAll", "gomodUpdateImportPaths"} <= set(got.get("postUpdateOptions", [])), (mod, got)
            assert got.get("prPriority", 0) < image.get("prPriority", 0), (mod, got)
        assert _gomod(cfg, mod, update="major").get("dependencyDashboardApproval") is True, mod
    assert len(seen) == 1 and None not in seen and not seen & others, (seen, others)


def _schedules_and_presets(node, where="renovate.json"):
    """Every schedule-like value (schedule, automergeSchedule, ...; list or
    string) and every `extends` preset, at any depth of the config."""
    if isinstance(node, dict):
        for key, val in node.items():
            here = f"{where}.{key}"
            if key == "extends":
                yield from (("preset", here, p) for p in ([val] if isinstance(val, str) else val))
            elif key.lower().endswith("schedule") and isinstance(val, (list, str)):
                yield from (("schedule", here, e) for e in ([val] if isinstance(val, str) else val))
            else:
                yield from _schedules_and_presets(val, here)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            yield from _schedules_and_presets(val, f"{where}[{i}]")


# Closed list: a schedule enters only after a person checks it names no weekday.
_ALLOWED_SCHEDULES = {"* * 1-14 * *"}


def test_every_schedule_is_listed_and_names_no_weekday():
    """Renovate tests a schedule while a run processes each branch, and
    renovate.yaml's scheduled runs start hours after their cron: the Monday
    06:17 cron has started 9-20 hours late, once on a Tuesday (2026-12-15). A
    schedule that names a weekday is then false for that whole week, and a
    group limited to the first two Mondays could miss a month. Schedules come
    in many spellings (cron names and `#`/`L` forms, text, presets whose names
    hide a weekday such as `schedule:weekly`), so the guard is a closed list:
    every schedule value, at any depth, is in _ALLOWED_SCHEDULES, and no
    preset whose name mentions a schedule (`schedule:weekly`,
    `:schedule(...)`, `:automergeSchedule...`) is extended anywhere."""
    found = list(_schedules_and_presets(_load_config()))
    schedules = [(w, e) for kind, w, e in found if kind == "schedule"]
    assert schedules, "renovate.json has no schedule: this guard checks nothing"
    bad = [(w, e) for w, e in schedules if e not in _ALLOWED_SCHEDULES]
    bad += [(w, p) for kind, w, p in found if kind == "preset" and "schedule" in p.lower()]
    assert not bad, bad


def test_schedule_walk_reaches_nested_values_and_presets():
    """The walk above sees what Renovate sees: strings as well as lists,
    automergeSchedule, and `extends` inside a packageRule."""
    cfg = {"extends": ["config:recommended"], "schedule": "* * * * 1",
           "packageRules": [{"automergeSchedule": ["every weekend"], "extends": ["schedule:weekly", ":schedule(weekly)"]}]}
    got = {(kind, e) for kind, _, e in _schedules_and_presets(cfg)}
    assert got == {("preset", "config:recommended"), ("schedule", "* * * * 1"),
                   ("schedule", "every weekend"), ("preset", "schedule:weekly"),
                   ("preset", ":schedule(weekly)")}, got


def test_gomod_schedule_catches_a_weekly_run_every_month():
    """The Go modules group opens once a month from whichever renovate.yaml
    runs land on day 1-14: with a weekly run, two of them, or one when a delay
    pushes a run past day 14. Two, because the branch limit is checked before
    the schedule: a branch not created on the first run gets one more. The
    workflow cron must not limit the day of month or the month, or a month can
    pass with no run inside the window."""
    cfg = _load_config()
    got = _gomod(cfg, "components/tenant-api/go.mod")
    assert got.get("schedule") == ["* * 1-14 * *"], got
    wf = yaml.safe_load((REPO / ".github/workflows/renovate.yaml").read_text(encoding="utf-8"))
    crons = [s["cron"].split() for s in wf[True]["schedule"]]
    assert crons and all(c[2] == "*" and c[3] == "*" for c in crons), crons


def test_gomod_leaves_every_da_read_requirement_alone():
    """#3206: the prometheus / alertmanager lines move in the image refs' PR
    (a gomod bump would be a second, one-sided owner), and the rest of
    da-read's requirements are what those two modules require: a gomod bump
    would decode with a loader the deployed Prometheus was not built with."""
    cfg = _load_config()
    text = (REPO / "components/da-read/go.mod").read_text(encoding="utf-8")
    direct = re.findall(r"^\s+(\S+) v\S+$", text, re.M)
    assert {"github.com/prometheus/common", "go.yaml.in/yaml/v3"} <= set(direct), direct
    for dep in direct:
        assert _gomod(cfg, "components/da-read/go.mod", dep)["enabled"] is False, dep
    for dep in ("github.com/prometheus/alertmanager", "github.com/prometheus/prometheus"):
        _go_module_manager(cfg, dep)  # still owned by exactly one custom manager
    exporter = _gomod(cfg, "components/threshold-exporter/app/go.mod",
                      "github.com/prometheus/prometheus")
    assert exporter["enabled"] is True, exporter


def test_gomod_never_proposes_another_major_of_the_yaml_1_1_reader():
    got = {u: _resolve(_load_config(), manager="gomod", dep="go.yaml.in/yaml/v2",
                       datasource="go", dep_type="require", update=u,
                       file="components/threshold-exporter/app/go.mod")["enabled"]
           for u in ("minor", "major")}
    assert got == {"minor": True, "major": False}


def test_gomod_reads_prometheus_with_the_3206_versioning():
    """Plain semver ranks v2.55.1+incompatible above v0.311.3; the gomod rule
    must use the very versioning the da-read custom manager uses."""
    cfg = _load_config()
    want = _go_module_manager(cfg, "github.com/prometheus/prometheus")["versioningTemplate"]
    got = _gomod(cfg, "components/threshold-exporter/app/go.mod", "github.com/prometheus/prometheus")
    assert got.get("versioning") == want, (got.get("versioning"), want)


def test_gomod_never_bumps_a_module_a_local_replace_satisfies():
    """A require that a `replace … => ./…` satisfies (the vendored yaml.v3,
    this repo's own threshold-exporter) is not upstream's: bumping it changes
    nothing that builds, and the vendored tree is refreshed only by re-vendoring."""
    cfg = _load_config()
    replaced = set()
    for mod in _go_mods_in_reach(cfg):
        if not mod.startswith(_GO_SCOPE):
            continue
        text = (REPO / mod).read_text(encoding="utf-8")
        for m in _REPLACE_LINE.finditer(text):
            replaced.add(m["mod"])
            assert _gomod(cfg, mod, m["mod"])["enabled"] is False, (mod, m["mod"])
    assert {"gopkg.in/yaml.v3", "github.com/vencil/threshold-exporter"} <= replaced, replaced


def test_gomod_pr_names_the_copies_a_person_keeps():
    """Exporter requirements another file restates by hand open the Go PR red
    by design; its body must say which file to edit (like the image PRs)."""
    cfg = _load_config()
    notes = " ".join(_gomod(cfg, "components/threshold-exporter/app/go.mod").get("prBodyNotes", []))
    gomod = (REPO / "components/threshold-exporter/app/go.mod").read_text(encoding="utf-8")
    for dep, copies in (
            ("github.com/prometheus/common", ("tests/shared/am_duration_matrix.json",
                                              "docs/schemas/tenant-config.schema.json")),
            ("github.com/VictoriaMetrics/metricsql",
             ("components/threshold-exporter/app/internal/parser/vm_only_functions.yaml",))):
        assert re.search(rf"^\s+{re.escape(dep)} v\S+$", gomod, re.M), f"{dep} no longer required"
        assert dep in notes, dep
        for copy in copies:
            assert copy in notes and (REPO / copy).is_file(), copy
