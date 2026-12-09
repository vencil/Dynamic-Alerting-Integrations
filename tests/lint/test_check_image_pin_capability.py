"""Tests for scripts/tools/lint/check_image_pin_capability.py.

The gate asserts that every `ghcr.io/vencil/da-tools:vX.Y.Z` pin in the k8s /
Helm surface points at a `tools/vX.Y.Z` tag whose tree actually contains the
entry point the workload runs. Each test pins one branch of that contract:

  - the LIVE repo is green, and green for the right reason: no da-tools pin
    is incapable even with an EMPTY registry (TestLiveRepoIsClean);
  - counterfactual — on the frozen v2.9.0 state (the live workloads re-pinned
    to the immutable tools/v2.9.0 tag, with the registry that shipped it),
    de-registering any exemption turns the gate RED, so the gate is
    demonstrably doing the catching, not the registry;
  - a pin on the UNRELEASED da-tools VERSION is read from the working tree,
    any other missing tag is still an error, and --refuse-exemptions turns
    the working-tree read off (TestUnreleasedPin);
  - an exemption licenses ONE TAG: moving a pin to a different, equally
    incapable tag is a violation, not an inherited pass (TestExemptionIsTagScoped);
  - fail-closed — an unfetched tag / an unresolvable workload / an empty
    capability parse / a da-tools chart out of which no container can be
    parsed are errors, never a silent pass;
  - the Helm two-line `repository:` + `tag:` pin is recombined correctly (the
    blind spot that line-oriented scanners have by construction);
  - the text-based capability parsers stay behaviourally identical to
    _lint_helpers.py's file-based ones.
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_image_pin_capability.py"

_spec = importlib.util.spec_from_file_location("check_image_pin_capability", _SCRIPT)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

# The known-incapable workloads, as EXEMPTIONS keys (source, entry, TAG).
_RECONCILER_KEY = ("helm/federation-reconciler",
                   "_federation_revocation_reconciler.py", "v2.9.0")
# #2902: tenant-api's opt-in generator container (generator.enabled=false by
# default, because of exactly this).
_GENERATOR_KEY = ("helm/tenant-api", "generator-service", "v2.9.0")
# #1040: tenant-api's recipe-preview container, whose image no release built
# for v2.9.0 (the image joined the tools/v* release after that tag).
_RECIPE_PREVIEW_KEY = ("helm/tenant-api", "recipe-preview", "v2.9.0")
_KNOWN_KEYS = (_RECONCILER_KEY, _GENERATOR_KEY, _RECIPE_PREVIEW_KEY)
_KNOWN_PAIRS = {(source, entry) for source, entry, _ in _KNOWN_KEYS}

# The registry exactly as it shipped while those three pins sat on v2.9.0.
# v2.10.0 moved the pins to a capable tag and emptied gate.EXEMPTIONS; the
# exemption machinery is exercised against this frozen state instead, which
# is still REAL: tools/v2.9.0 is an immutable tag that lacks all three entry
# points (test_v290_lacks_both_entry_points), so every counterfactual below
# runs the actual capability lookup, not a stub.
_HISTORICAL_EXEMPTIONS = {
    _RECONCILER_KEY: "reconciler script joined TOOL_FILES after tools/v2.9.0. "
                     "EXIT: bump image.tag in the next tools/v* release.",
    _GENERATOR_KEY: "generator-service joined COMMAND_MAP after tools/v2.9.0. "
                    "EXIT: bump generator.image.tag in the next tools/v* release.",
    _RECIPE_PREVIEW_KEY: "recipe-preview image was not built for v2.9.0. "
                         "EXIT: the next tools/v* release builds it.",
}


def _repin_to_v290(workloads):
    """The live workloads with the three known pins moved back to v2.9.0."""
    return [gate.Workload(w.source, w.where, "v2.9.0", w.kind, w.entry)
            if (w.source, w.entry) in _KNOWN_PAIRS else w
            for w in workloads]

# A workload the pinned image CAN run — the positive control. The repo's last
# capable live pin (a CronJob running `maintenance_scheduler.py`) went with
# that CronJob in #3639, so the control is synthetic: the same script against
# `tools/v2.9.0`, an immutable tag whose tree does contain it
# (test_v290_lacks_both_entry_points asserts that ground truth).
_CAPABLE = gate.Workload("k8s/90-synthetic/cronjob.yaml",
                         "k8s/90-synthetic/cronjob.yaml (container c)",
                         "v2.9.0", "script", "maintenance_scheduler.py")


@pytest.fixture(scope="module")
def live_now():
    """(workloads, errors) collected from the real repo, as it is."""
    errors: list[str] = []
    workloads = gate.union_workloads(
        gate.collect_k8s_workloads(errors) + gate.collect_helm_workloads(errors),
        gate.collect_rendered_workloads(errors))
    return workloads, errors


@pytest.fixture(scope="module")
def live(live_now):
    """The live workloads in the frozen v2.9.0 state (see _HISTORICAL_EXEMPTIONS)."""
    workloads, errors = live_now
    return _repin_to_v290(workloads), errors


@pytest.fixture
def v290_repo(monkeypatch):
    """main() sees the frozen v2.9.0 state: re-pinned workloads + old registry."""
    real_union = gate.union_workloads
    monkeypatch.setattr(gate, "union_workloads",
                        lambda *paths: _repin_to_v290(real_union(*paths)))
    monkeypatch.setattr(gate, "EXEMPTIONS", dict(_HISTORICAL_EXEMPTIONS))


# ── live repo ───────────────────────────────────────────────────────────────
class TestLiveRepoIsClean:
    def test_no_collection_errors(self, live_now):
        """Every da-tools pin in the repo is resolvable — nothing is skipped."""
        _, errors = live_now
        assert errors == [], "da-tools pins the gate could not check:\n" + "\n".join(errors)

    def test_the_known_workloads_are_found(self, live_now):
        """The incident workloads are actually in the scanned set.

        Guards the failure mode where the gate passes because it found
        NOTHING — in particular the Helm ones, whose pin is split across
        `repository:` / `tag:` lines.
        """
        workloads, _ = live_now
        assert _KNOWN_PAIRS <= {(w.source, w.entry) for w in workloads}

    def test_no_live_pin_is_incapable(self, live_now):
        """Green with an EMPTY registry: nothing hides behind an exemption."""
        workloads, _ = live_now
        violations, exempted, stale, orphaned = gate.run_check(workloads, exemptions={})
        assert violations == [], "\n".join(violations)
        assert exempted == [] and stale == [] and orphaned == []

    def test_live_repo_passes_with_the_real_registry(self, live_now):
        workloads, _ = live_now
        violations, exempted, stale, orphaned = gate.run_check(
            workloads, gate.EXEMPTIONS)
        assert violations == [] and stale == [] and orphaned == []
        assert len(exempted) == len(gate.EXEMPTIONS)

    def test_a_capable_workload_passes(self):
        """A da-tools workload the image can run passes on its own merits.

        Positive control: without it, "0 violations" could equally mean the
        capability lookup always returns success — and the re-pinned v2.9.0
        workloads failing (test_frozen_state_has_exactly_the_known_incapable_pins)
        is the negative half of the same lookup.
        """
        assert gate.evaluate(_CAPABLE) is None, (
            "a workload tools/v2.9.0 can run was reported incapable — "
            "capability lookup is suspect")

    def test_every_exemption_key_matches_a_real_workload(self, live_now):
        """A registry entry that matches nothing is dead weight (and hides drift)."""
        workloads, _ = live_now
        keys = {w.key for w in workloads}
        assert set(gate.EXEMPTIONS) <= keys

    def test_every_exemption_documents_an_exit_condition(self):
        for key, rationale in {**gate.EXEMPTIONS, **_HISTORICAL_EXEMPTIONS}.items():
            assert "EXIT:" in rationale, f"{key} has no exit condition"

    def test_cli_exits_zero(self):
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(_SCRIPT)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(REPO_ROOT), timeout=180,
        )
        assert result.returncode == 0, result.stdout + result.stderr


def test_frozen_state_has_exactly_the_known_incapable_pins(live):
    """The fixture the exemption tests stand on really is incapable, and only
    in the three known places — else every counterfactual below proves nothing."""
    workloads, _ = live
    violations, _, _, _ = gate.run_check(workloads, exemptions={})
    assert len(violations) == len(_KNOWN_KEYS), "\n".join(violations)


def test_frozen_state_passes_with_its_registry(live):
    workloads, _ = live
    violations, exempted, stale, orphaned = gate.run_check(
        workloads, _HISTORICAL_EXEMPTIONS)
    assert violations == [] and stale == [] and orphaned == []
    assert len(exempted) == len(_KNOWN_KEYS)


# ── counterfactual: the gate, not the registry, does the catching ───────────
@pytest.mark.parametrize("dropped", _KNOWN_KEYS,
                         ids=["federation-reconciler", "tenant-api-generator",
                              "tenant-api-recipe-preview"])
def test_de_registering_an_exemption_turns_the_gate_red(live, dropped):
    workloads, _ = live
    reduced = {k: v for k, v in _HISTORICAL_EXEMPTIONS.items() if k != dropped}
    violations, exempted, stale, orphaned = gate.run_check(workloads, reduced)
    assert len(violations) == 1, violations
    assert len(exempted) == len(_KNOWN_KEYS) - 1
    assert stale == []
    assert orphaned == []
    # The message must name the tag and the mechanism, not just "failed".
    assert "tools/v2.9.0" in violations[0]
    assert dropped[1] in violations[0]


class TestExemptionIsTagScoped:
    """An exemption licenses one IMAGE, not the workload for all time.

    With a (source, entry) key, re-pinning to another equally incapable tag
    inherited the exemption and the gate stayed green — the exact silent pass
    the gate exists to remove. The tag is therefore part of the key.
    """

    def test_same_workload_other_incapable_tag_is_not_exempt(self, live):
        """v2.8.0 lacks the script too — and is NOT covered by the v2.9.0 entry."""
        workloads, _ = live
        pinned = next(w for w in workloads if w.key == _RECONCILER_KEY)
        moved = gate.Workload(pinned.source, f"{pinned.source} (container reconciler)",
                              "v2.8.0", pinned.kind, pinned.entry)
        # Precondition: the other tag really is incapable (else this proves nothing).
        assert gate.evaluate(moved) is not None
        violations, exempted, _, _ = gate.run_check([moved], _HISTORICAL_EXEMPTIONS)
        assert exempted == []
        assert len(violations) == 1
        assert "tools/v2.8.0" in violations[0]

    def test_key_carries_the_tag(self, live):
        workloads, _ = live
        pinned = next(w for w in workloads if w.source == _RECONCILER_KEY[0])
        assert pinned.key == (pinned.source, pinned.entry, pinned.image_tag)
        assert len(pinned.key) == 3

    def test_registry_keys_are_all_tag_qualified(self):
        for key in gate.EXEMPTIONS:
            assert len(key) == 3, key
            assert gate._TAG_RE.match(key[2]), f"{key} third element is not a vX.Y.Z tag"


def test_stale_exemption_is_reported(live):
    """An entry the pinned image now SATISFIES must be flagged for deletion."""
    workloads, _ = live
    capable = _CAPABLE
    assert gate.evaluate(capable) is None
    violations, _, stale, _ = gate.run_check(
        workloads + [capable], {**_HISTORICAL_EXEMPTIONS, capable.key: "bogus — EXIT: never"})
    assert violations == []
    assert len(stale) == 1
    assert capable.source in stale[0]
    assert "delete" in stale[0].lower()


# ── fail-closed ─────────────────────────────────────────────────────────────
def test_unfetched_tag_is_an_error_not_a_pass():
    """A pin whose tag is absent locally must NOT be reported as capable."""
    gate._capability_cache.pop("tools/v99.99.99", None)
    bogus = gate.Workload("k8s/fake.yaml", "k8s/fake.yaml (container c)",
                          "v99.99.99", "subcommand", "threshold-govern")
    with pytest.raises(gate.CapabilityError) as excinfo:
        gate.evaluate(bogus)
    message = str(excinfo.value)
    # Must be ACTIONABLE in both environments.
    assert "fetch-depth: 0" in message
    assert "git fetch --tags" in message


def test_empty_capability_parse_is_an_error(monkeypatch):
    """A tag whose sources parse to nothing must not read as 'contains nothing → violation'.

    That direction would be a *wrong* answer dressed as a finding; the gate
    must say it could not run instead.
    """
    gate._capability_cache.pop("tools/v2.9.0", None)
    monkeypatch.setattr(gate, "parse_command_map_text", lambda _text: {})
    with pytest.raises(gate.CapabilityError) as excinfo:
        gate.capabilities_for_tag("tools/v2.9.0")
    assert "refusing" in str(excinfo.value)
    gate._capability_cache.pop("tools/v2.9.0", None)


def test_unresolvable_workload_is_an_error(tmp_path, monkeypatch):
    """A da-tools container with neither a script path nor a subcommand errors."""
    manifest = tmp_path / "k8s" / "x.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        "apiVersion: v1\n"
        "kind: Pod\n"
        "spec:\n"
        "  containers:\n"
        "    - name: mystery\n"
        "      image: ghcr.io/vencil/da-tools:v2.9.0\n"
        "      args: ['--only-flags']\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_k8s_workloads(errors)
    assert workloads == []
    assert len(errors) == 1
    assert "cannot tell what this da-tools container runs" in errors[0]


def test_digest_pinned_image_is_an_error(tmp_path, monkeypatch):
    manifest = tmp_path / "k8s" / "x.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        "apiVersion: v1\n"
        "kind: Pod\n"
        "spec:\n"
        "  containers:\n"
        "    - name: c\n"
        "      image: ghcr.io/vencil/da-tools:v2.9.0@sha256:" + "a" * 64 + "\n"
        "      args: [threshold-govern]\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_k8s_workloads(errors) == []
    assert any("digest" in e for e in errors)


# ── Helm: the two-line pin ──────────────────────────────────────────────────
_CHART_YAML = "apiVersion: v2\nname: probe\nversion: 0.1.0\n"
_VALUES_YAML = """\
image:
  repository: ghcr.io/vencil/da-tools
  tag: "v2.9.0"
  digest: ""
  pullPolicy: IfNotPresent
"""
_DEPLOYMENT_TMPL = """\
{{- /* a multi-line template comment
       that spans lines, as real charts have */ -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "probe.name" . }}
  labels:
    {{- include "probe.labels" . | nindent 4 }}
spec:
  template:
    spec:
      containers:
        - name: probe
          image: {{ include "probe.image" . | quote }}
          {{- if .Values.enabled }}
          command:
            - python3
            - /opt/da-tools/maintenance_scheduler.py
            - --flag
          {{- end }}
"""


def _write_chart(root: Path, values: str = _VALUES_YAML, template: str = _DEPLOYMENT_TMPL):
    chart = root / "helm" / "probe"
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text(_CHART_YAML, encoding="utf-8")
    (chart / "values.yaml").write_text(values, encoding="utf-8")
    (chart / "templates" / "deployment.yaml").write_text(template, encoding="utf-8")
    return chart


def test_helm_two_line_pin_is_recombined(tmp_path, monkeypatch):
    """`repository:` and `tag:` on separate lines must yield one pin.

    This is the case no line-oriented regex can see — and the reason
    bump_docs.py has never noticed the federation-reconciler pin.
    """
    _write_chart(tmp_path)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    assert errors == []
    assert len(workloads) == 1
    assert workloads[0].image_tag == "v2.9.0"
    assert workloads[0].git_tag == "tools/v2.9.0"
    assert workloads[0].kind == "script"
    assert workloads[0].entry == "maintenance_scheduler.py"
    assert workloads[0].source == "helm/probe"


def test_helm_chart_without_a_da_tools_pin_is_skipped(tmp_path, monkeypatch):
    _write_chart(tmp_path, values=_VALUES_YAML.replace(
        "ghcr.io/vencil/da-tools", "ghcr.io/vencil/tenant-api"))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert errors == []


def test_helm_values_override_pin_is_also_checked(tmp_path, monkeypatch):
    """A `values-<env>.yaml` that re-pins image.tag is a real deployment.

    Reading only the default values.yaml would let an override ship an
    incapable tag with the gate green.
    """
    chart = _write_chart(tmp_path)
    (chart / "values-prod.yaml").write_text(
        'image:\n  repository: ghcr.io/vencil/da-tools\n  tag: "v2.8.0"\n',
        encoding="utf-8")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    assert errors == []
    assert sorted(w.image_tag for w in workloads) == ["v2.8.0", "v2.9.0"]


def test_helm_mixed_image_chart_is_an_error(tmp_path, monkeypatch):
    """Chart-level attribution is only sound while the chart is single-image."""
    chart = _write_chart(tmp_path)
    (chart / "values.yaml").write_text(
        _VALUES_YAML + "sidecar:\n  repository: ghcr.io/vencil/tenant-api\n"
                       '  tag: "v2.9.0"\n',
        encoding="utf-8")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert len(errors) == 1
    assert "ambiguous" in errors[0]


# ── #1316: per-container attribution unblocks the sound mixed-image case ────
# The chart-level refusal above stays for genuinely ambiguous charts. What it
# used to also block is the case where the foreign image is right there in the
# template with an `image:` naming its own values path — a sidecar or an init
# container. That is not ambiguous, and refusing it forced any chart running a
# da-tools workload to be single-image forever.
_SIDECAR_VALUES = _VALUES_YAML + (
    'preflight:\n'
    '  image:\n'
    '    repository: busybox\n'
    '    tag: "1.36"\n'
)
_SIDECAR_TMPL = _DEPLOYMENT_TMPL + """\
      initContainers:
        - name: preflight
          image: "{{ .Values.preflight.image.repository }}:{{ .Values.preflight.image.tag }}"
          command: ["/bin/sh", "-c", "test -e /etc/x"]
"""


def test_a_container_reading_a_foreign_pin_is_attributed_not_refused(tmp_path, monkeypatch):
    """A container whose `image:` reads a NON-da-tools pin is not a da-tools
    container, so neither the mixed-image refusal nor the entry-point demand
    applies to it. Both would fire without attribution: the chart holds two
    repositories, and `/bin/sh -c` resolves to no da-tools entry point."""
    _write_chart(tmp_path, values=_SIDECAR_VALUES, template=_SIDECAR_TMPL)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    assert errors == [], errors
    assert [w.entry for w in workloads] == ["maintenance_scheduler.py"], (
        "the da-tools container must still be checked — attribution may only "
        "SUBTRACT the foreign container, never the workload being guarded"
    )


def _literal_init_tmpl(image: str) -> str:
    return _DEPLOYMENT_TMPL + f"""\
      initContainers:
        - name: git-clone
          image: {image}
          command: ["sh", "-c", "git clone x /conf.d"]
"""


def test_a_literal_foreign_image_is_not_a_da_tools_container(tmp_path, monkeypatch):
    """#2902: a container whose `image:` is a LITERAL non-da-tools reference
    (tenant-api's pinned alpine/git init container) names its repository
    outright, so it is not a da-tools container and owes no da-tools entry
    point. Before #2902 that chart pinned no da-tools image and was never
    scanned; its generator pin made this shape reachable."""
    _write_chart(tmp_path, template=_literal_init_tmpl(
        "alpine/git:v2.54.0@sha256:" + "0" * 64))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    assert errors == [], errors
    assert [w.entry for w in workloads] == ["maintenance_scheduler.py"]


@pytest.mark.parametrize("image", [
    # a literal da-tools reference is still a da-tools container
    "ghcr.io/vencil/da-tools:v2.9.0",
    # …however its registry host is spelled: case and port normalise away
    "GHCR.io/vencil/da-tools:v2.9.0",
    "ghcr.io:443/vencil/da-tools:v2.9.0",
    # a literal the reference grammar rejects is unreadable, not foreign
    "ghcr.io/vencil/da-tools:v2.9.0@sha256:short",
    '"ghcr.io/vencil/da-tools:"',  # quoted: a bare trailing `:` is not YAML
    # an expression that reads no `.Values` is untraceable, not foreign
    '{{ include "probe.gitImage" . | quote }}',
    # …even when the stripped text happens to parse as a reference
    'reg.example.com/x{{ include "probe.suffix" . }}z:v1',
], ids=["literal-da-tools", "host-case", "host-port", "short-digest",
        "empty-tag", "untraceable-expression", "expression-that-parses"])
def test_only_a_literal_foreign_image_is_skipped(tmp_path, monkeypatch, image):
    """⛔ The fail-closed half of the literal skip: it may only subtract a
    container whose literal PARSES as a reference and whose normalised
    repository is not da-tools."""
    _write_chart(tmp_path, template=_literal_init_tmpl(image))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    gate.collect_helm_workloads(errors)
    assert len(errors) == 1, errors
    assert "container git-clone" in errors[0]
    assert "cannot be resolved" in errors[0]


def test_an_unclaimed_foreign_pin_is_still_refused(tmp_path, monkeypatch):
    """⛔ The fail-closed half. A foreign pin that NO container's `image:`
    reads means something in this chart runs an image the gate cannot see —
    the original ambiguity, and it stays fatal. (The pre-existing
    test_helm_mixed_image_chart_is_an_error is the same statement from before
    attribution existed; this one pins that adding a claimed pin alongside does
    not launder the unclaimed one.)"""
    _write_chart(
        tmp_path,
        values=_SIDECAR_VALUES + 'stray:\n  repository: ghcr.io/vencil/tenant-api\n  tag: "v2.9.0"\n',
        template=_SIDECAR_TMPL)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert len(errors) == 1
    assert "ambiguous" in errors[0]
    assert "ghcr.io/vencil/tenant-api" in errors[0]
    assert "busybox" not in errors[0], "the CLAIMED pin must not be reported as ambiguous"


def test_an_expression_reading_the_da_tools_pin_too_is_never_attributed_away(tmp_path, monkeypatch):
    """⛔ THE FAIL-OPEN THIS ASSERTION EXISTS FOR — it survived the first cut of
    `attributed_pin`, which matched only against the FOREIGN pins.

    An `image:` that reads the da-tools repository with another pin's tag then
    looked like a clean foreign hit, so the one container the gate exists to
    check was skipped and the chart passed. Matching against every pin makes it
    ambiguous instead, and an ambiguous container is checked as before.

    ⛔ The foreign pin is named `agent` on purpose. Pin trails are compared as a
    SET, and an implementation that picks one arbitrarily instead of demanding
    exactly one match would sort `image` (da-tools) before `preflight.image` and
    pass this test by pure alphabetical luck. `agent.image` sorts BEFORE `image`,
    so an arbitrary pick lands on the foreign pin and the container is skipped —
    which is the fail-open, and now visible.
    """
    values = _VALUES_YAML + 'agent:\n  image:\n    repository: busybox\n    tag: "1.36"\n'
    template = _DEPLOYMENT_TMPL + """\
      initContainers:
        - name: preflight
          image: "{{ .Values.image.repository }}:{{ .Values.agent.image.tag }}"
          command: ["/bin/sh", "-c", "true"]
"""
    _write_chart(tmp_path, values=values, template=template)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    assert errors, "a container reading the da-tools pin was attributed away and the chart passed"
    assert workloads == [], "an ambiguous chart must yield no verified workloads"


def test_an_image_expression_touching_two_pins_is_not_attributed() -> None:
    """Ambiguity inside ONE expression is refused rather than guessed at.

    ⛔ Asserted on `attributed_pin` DIRECTLY. The end-to-end version of this
    test was green under a mutation that dropped the "exactly one" rule — the
    second pin in that fixture had no container claiming it, so the unclaimed
    branch raised an error either way and `assert errors` proved nothing about
    attribution. A unit assertion has no such back channel.
    """
    trails = ["preflight.image", "other.image"]
    assert gate.attributed_pin({"preflight.image.repository", "other.image.tag"}, trails) is None
    # ...and the single-pin case still resolves, or the guard above would be
    # satisfied by a function that never attributes anything.
    assert gate.attributed_pin({"preflight.image.repository"}, trails) == "preflight.image"


def test_a_trail_that_is_also_a_da_tools_pin_never_grants_a_skip(tmp_path, monkeypatch):
    """⛔ A FAIL-OPEN THIS GATE DID NOT HAVE BEFORE per-container attribution.

    Every `values*.yaml` in the chart is read (see
    test_helm_values_override_pin_is_also_checked), so ONE trail can hold a
    da-tools pin in `values.yaml` and a foreign one in `values-prod.yaml` — a
    mirror, a fork, a local registry. Attributing on the foreign membership
    alone then excused the container the gate exists to check, and the chart
    went green where it used to raise the mixed-image error.

    The chart needs a SECOND, resolvable container: with only one, the
    containers_seen==0 arm catches it anyway (and blames the wrong cause), so a
    single-container fixture would pass against the buggy version too.
    """
    template = _DEPLOYMENT_TMPL + """\
        - name: direct
          image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
          command: ["/bin/sh", "-c", "true"]
"""
    chart = _write_chart(tmp_path, template=template)
    (chart / "values-prod.yaml").write_text(
        'image:\n  repository: mirror.local/da-tools\n  tag: "v2.9.0"\n', encoding="utf-8")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    # ⛔ Anchored on the SPECIFIC error, not just "something failed". `assert
    # errors` alone is satisfied by any unrelated error this fixture might grow,
    # so the fail-open could come back while the test stayed green.
    assert any("mirror.local/da-tools" in e for e in errors), (
        f"the chart failed, but not for the dual-membership trail; errors={errors}")
    assert any("ALSO a da-tools pin" in e for e in errors), (
        f"the message does not say WHY the trail was refused; errors={errors}")
    # ⛔ BOTH findings, not just the chart-level one. A chart can hold two
    # problems at once, and reporting only the ambiguity hid the unresolved
    # entry point until the first was fixed — two CI rounds for one chart.
    assert any("entry point" in e for e in errors), (
        f"the per-container finding was discarded on the way out; errors={errors}")
    assert workloads == [], (
        f"a chart with a vetoed trail must yield no verified workloads, got "
        f"{[w.where for w in workloads]}")


def test_indexed_stripping_parses_to_the_same_structure() -> None:
    """The attribution pass must not see a different document than the original.

    ⛔ Placeholder names are NORMALISED before comparing, and `.yml` is scanned
    as well as `.yaml`. Both matter: the two strippers emit deliberately
    different placeholder text, so a chart writing `name: {{ … }}` would fail
    this on the difference it is designed to have; and the scanner's own
    `_yaml_files` reads both extensions, so a `.yml`-only divergence would sit
    outside an assertion that claims to cover every shipped template.
    """
    import re as _re
    import yaml as _yaml

    def _names(doc) -> list[str]:
        return [_re.sub(r"__helm_(?:template|action_\d+)__", "<tpl>", str(c.get("name")))
                for c in gate.iter_containers(doc)]

    seen = 0
    for chart in sorted((gate.REPO_ROOT / "helm").iterdir()):
        templates = chart / "templates"
        if not templates.is_dir():
            continue
        for template in sorted(p for p in templates.rglob("*") if p.suffix in (".yaml", ".yml")):
            text = template.read_text(encoding="utf-8")
            plain = list(_yaml.safe_load_all(gate.strip_helm_actions(text)))
            indexed_text, _ = gate.strip_helm_actions_indexed(text)
            indexed = list(_yaml.safe_load_all(indexed_text))
            seen += 1
            assert len(plain) == len(indexed), template
            for a, b in zip(plain, indexed):
                assert _names(a) == _names(b), template
    assert seen > 20, f"only {seen} templates compared — the walk stopped finding charts"


def test_yml_extension_is_scanned(tmp_path, monkeypatch):
    """The pre-commit `files:` regex accepts `.yml`; the scanner must too."""
    manifest = tmp_path / "k8s" / "job.yml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        "apiVersion: v1\n"
        "kind: Pod\n"
        "spec:\n"
        "  containers:\n"
        "    - name: c\n"
        "      image: ghcr.io/vencil/da-tools:v2.9.0\n"
        "      args: [threshold-govern]\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_k8s_workloads(errors)
    assert errors == []
    assert [(w.source, w.entry) for w in workloads] == [("k8s/job.yml", "threshold-govern")]


class TestDaToolsChartCannotSilentlyYieldNothing:
    """Four chart shapes that used to report `workloads=0, errors=[]` — i.e. OK.

    Each is an ordinary thing a chart may legitimately do; none of them is a
    reason to declare a da-tools pin verified. The gate must say it could not
    check, not that everything is fine.
    """

    def test_repository_without_a_tag_key_is_an_error(self, tmp_path, monkeypatch):
        """`repository:` with no `tag:` — the template defaults to .Chart.AppVersion."""
        _write_chart(tmp_path, values=(
            "image:\n"
            "  repository: ghcr.io/vencil/da-tools\n"
            "  pullPolicy: IfNotPresent\n"))
        monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
        errors: list[str] = []
        assert gate.collect_helm_workloads(errors) == []
        assert len(errors) == 1
        assert "no `tag:` key" in errors[0].lower() or "no `tag:` key" in errors[0]

    def test_containers_injected_by_a_whole_line_include_is_an_error(
            self, tmp_path, monkeypatch):
        """`{{- include "x.containers" . | nindent 8 }}` is stripped as control flow."""
        _write_chart(tmp_path, template=(
            "apiVersion: apps/v1\n"
            "kind: Deployment\n"
            "spec:\n"
            "  template:\n"
            "    spec:\n"
            '      {{- include "probe.containers" . | nindent 6 }}\n'))
        monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
        errors: list[str] = []
        assert gate.collect_helm_workloads(errors) == []
        assert len(errors) == 1
        assert "NO container could be parsed" in errors[0]

    def test_templates_with_no_yaml_at_all_is_an_error(self, tmp_path, monkeypatch):
        chart = _write_chart(tmp_path)
        (chart / "templates" / "deployment.yaml").unlink()
        (chart / "templates" / "NOTES.txt").write_text("hi\n", encoding="utf-8")
        monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
        errors: list[str] = []
        assert gate.collect_helm_workloads(errors) == []
        assert len(errors) == 1
        assert "NO container could be parsed" in errors[0]

    def test_template_in_a_subdirectory_is_scanned(self, tmp_path, monkeypatch):
        """The pre-commit `files:` regex matches templates/<subdir>/x.yaml.

        A non-recursive glob left the hook firing on a file the scanner never
        opened — and printing OK.
        """
        chart = _write_chart(tmp_path)
        (chart / "templates" / "deployment.yaml").unlink()
        nested = chart / "templates" / "workloads"
        nested.mkdir()
        (nested / "deployment.yaml").write_text(_DEPLOYMENT_TMPL, encoding="utf-8")
        monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
        errors: list[str] = []
        workloads = gate.collect_helm_workloads(errors)
        assert errors == []
        assert [w.entry for w in workloads] == ["maintenance_scheduler.py"]
        assert "workloads/deployment.yaml" in workloads[0].where

    def test_a_chart_the_gate_can_read_stays_clean(self, tmp_path, monkeypatch):
        """Positive control: the zero-container error must not fire on a normal chart."""
        _write_chart(tmp_path)
        monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
        errors: list[str] = []
        assert len(gate.collect_helm_workloads(errors)) == 1
        assert errors == []


def test_helm_digest_pin_is_an_error(tmp_path, monkeypatch):
    _write_chart(tmp_path, values=_VALUES_YAML.replace(
        'digest: ""', 'digest: "sha256:' + "b" * 64 + '"'))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert any("digest" in e for e in errors)


def test_helm_template_actions_are_stripped_to_parseable_yaml():
    stripped = gate.strip_helm_actions(_DEPLOYMENT_TMPL)
    assert "{{" not in stripped and "}}" not in stripped
    import yaml
    doc = yaml.safe_load(stripped)
    containers = list(gate.iter_containers(doc))
    assert len(containers) == 1
    assert containers[0]["command"][1] == "/opt/da-tools/maintenance_scheduler.py"


def test_every_shipped_helm_template_survives_stripping():
    """Regression pin: every real chart template must stay YAML-parseable.

    If one stops parsing, the gate reports an error rather than silently
    missing a container — but the error would be noise, so pin it here.
    """
    import yaml
    for template in sorted(REPO_ROOT.glob("helm/*/templates/*.yaml")):
        stripped = gate.strip_helm_actions(template.read_text(encoding="utf-8"))
        try:
            list(yaml.safe_load_all(stripped))
        except yaml.YAMLError as exc:  # pragma: no cover - failure path
            pytest.fail(f"{template.relative_to(REPO_ROOT).as_posix()}: {exc}")


# ── #1532: the shapes that used to read as a pass ───────────────────────────
# Each test here has a measured counterfactual on the pre-fix gate: the same
# fixture produced `OK, 0 problems`. They are grouped because they share one
# failure mode — the gate stopped being able to SEE something and said nothing.

_SCALAR_PIN_VALUES = 'image: ghcr.io/vencil/da-tools:v2.9.0\n'


def test_helm_one_line_scalar_pin_is_read(tmp_path, monkeypatch):
    """`image: repo:tag` must resolve to the same workload as the split pin.

    Pre-fix, find_image_pins() only recognised a `repository:` mapping, so a
    chart written this way yielded no da-tools pin, was skipped as "not ours",
    and the run printed OK with the chart never scanned.
    """
    _write_chart(tmp_path, values=_SCALAR_PIN_VALUES)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    assert errors == []
    assert len(workloads) == 1
    assert workloads[0].image_tag == "v2.9.0"
    assert workloads[0].entry == "maintenance_scheduler.py"


def test_helm_scalar_pin_without_a_tag_is_an_error(tmp_path, monkeypatch):
    _write_chart(tmp_path, values="image: ghcr.io/vencil/da-tools\n")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert any("NO `tag:` key" in e for e in errors), errors


def test_helm_tag_with_a_trailing_newline_is_not_a_release_tag(tmp_path, monkeypatch):
    """#1788: `tag: |` (a YAML block scalar) yields "v2.9.0\\n"; `$` accepted it
    and the pin went on to be reported as "does not resolve". Red if the shape
    check goes back to `.match`."""
    _write_chart(tmp_path, values=(
        "image:\n  repository: ghcr.io/vencil/da-tools\n  tag: |\n    v2.9.0\n"))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert any("not a vX.Y.Z release tag" in e for e in errors), errors


def test_helm_scalar_pin_with_a_digest_is_an_error(tmp_path, monkeypatch):
    _write_chart(tmp_path, values=(
        "image: ghcr.io/vencil/da-tools:v2.9.0@sha256:" + "d" * 64 + "\n"))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert any("digest" in e for e in errors), errors


def test_a_foreign_scalar_pin_alone_still_skips_the_chart(tmp_path, monkeypatch):
    """Reading the scalar shape must not turn unrelated charts into errors.

    helm/mariadb-instance pins `mariadb:` and `prom/mysqld-exporter:` this way
    and has no da-tools pin at all; it must stay silently out of scope.
    """
    _write_chart(tmp_path, values=(
        "mariadb:\n  image: mariadb:11.8.8\n"
        "exporter:\n  image: prom/mysqld-exporter:v0.19.0\n"))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert errors == []


_VALUES_OVERRIDABLE_COMMAND_TMPL = """\
apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: probe
          image: {{ include "probe.image" . | quote }}
          command:
            {{- toYaml .Values.command | nindent 12 }}
          args:
            - threshold-recommend
            - --json
"""


def test_an_unreadable_command_does_not_fall_through_to_args(tmp_path, monkeypatch):
    """The silent-green shape: `command:` from values, `args[0]` in COMMAND_MAP.

    `threshold-recommend` IS a real subcommand at tools/v2.9.0, so pre-fix this
    chart resolved to a capable workload and the gate printed OK — for a
    container whose actual entry point it never read. It must be a collection
    error instead.
    """
    assert "threshold-recommend" in gate.capabilities_for_tag("tools/v2.9.0")[0], (
        "precondition: args[0] must name a real subcommand, else this proves nothing")
    _write_chart(tmp_path, template=_VALUES_OVERRIDABLE_COMMAND_TMPL)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    assert len(errors) == 1, errors
    assert "cannot be resolved" in errors[0]
    assert "`command:` is set" in errors[0]


_DUPLICATE_CONTAINERS_TMPL = """\
apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      {{- if .Values.legacy }}
      containers:
        - name: legacy
          image: {{ include "probe.image" . | quote }}
          args:
            - a-subcommand-that-does-not-exist
      {{- else }}
      containers:
        - name: modern
          image: {{ include "probe.image" . | quote }}
          command:
            - python3
            - /opt/da-tools/maintenance_scheduler.py
      {{- end }}
"""


def test_two_template_branches_writing_one_key_is_an_error(tmp_path, monkeypatch):
    """Stripping actions leaves a duplicate key; a plain load picks the winner.

    Pre-fix the `legacy` branch simply vanished — yaml.safe_load kept the last
    `containers:` — so the gate reported the surviving container as checked and
    exited OK while an incapable container sat in the same file. The strip
    over-approximates only if the loader refuses to silently de-duplicate.
    """
    _write_chart(tmp_path, template=_DUPLICATE_CONTAINERS_TMPL)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_helm_workloads(errors) == []
    # Two errors, both wanted: the duplicate key names the cause, and the
    # zero-containers arm confirms the chart could not be read as a pass.
    assert any("duplicate key 'containers'" in e for e in errors), errors
    assert any("NO container could be parsed" in e for e in errors), errors


# #3206 (ADR-036 §12, behaviour change): values files and manifests are read
# the way Helm / kubectl read them (da-crdecode), and both keep the LAST of
# two equal keys (measured: helm 4.3.0 `helm template` renders the second
# value; kubectl's YAMLOrJSONDecoder collapses to the second). The strict
# PyYAML reading refused them; the gate now checks what is deployed — the
# last one. Only the STRIPPED templates keep the strict refusal (above).
@pytest.mark.usefixtures("da_crdecode_env")
def test_duplicate_keys_in_values_are_read_as_helm_reads_them(tmp_path, monkeypatch):
    _write_chart(tmp_path, values=(
        'image:\n  repository: ghcr.io/vencil/da-tools\n  tag: "v2.9.0"\n'
        'image:\n  repository: ghcr.io/vencil/da-tools\n  tag: "v2.8.0"\n'))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_helm_workloads(errors)
    assert errors == []
    assert [w.image_tag for w in workloads] == ["v2.8.0"]


@pytest.mark.usefixtures("da_crdecode_env")
def test_duplicate_keys_in_a_k8s_manifest_are_read_as_kubectl_reads_them(tmp_path, monkeypatch):
    (tmp_path / "k8s").mkdir()
    (tmp_path / "k8s" / "probe.yaml").write_text(
        "apiVersion: v1\n"
        "kind: Pod\n"
        "spec:\n"
        "  containers:\n"
        "    - name: a\n"
        "      image: ghcr.io/vencil/da-tools:v2.9.0\n"
        "      args: [lint]\n"
        "  containers:\n"
        "    - name: b\n"
        "      image: ghcr.io/vencil/da-tools:v2.9.0\n"
        "      args: [validate]\n",
        encoding="utf-8")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    workloads = gate.collect_k8s_workloads(errors)
    assert errors == []
    assert [w.entry for w in workloads] == ["validate"]


class TestStrictLoader:
    def test_an_unhashable_key_is_still_refused(self):
        """A complex key cannot be de-duplicated, so the loader must not try.

        The duplicate check skips it and lets SafeConstructor raise its own
        "found unhashable key" — the point being that neither path silently
        keeps one of two mappings.
        """
        with pytest.raises(yaml.YAMLError) as exc:
            gate.load_all_strict("? [a, b]\n: value\n")
        assert "unhashable" in str(exc.value)

    def test_it_matches_safe_load_on_ordinary_documents(self):
        text = "a: 1\nb:\n  - x\n  - y\n"
        assert gate.load_all_strict(text) == [yaml.safe_load(text)]

    def test_load_all_strict_returns_every_document(self):
        text = "a: 1\n---\nb: 2\n"
        assert gate.load_all_strict(text) == [{"a": 1}, {"b": 2}]

    def test_a_duplicate_key_raises_rather_than_picking_one(self):
        with pytest.raises(yaml.YAMLError) as exc:
            gate.load_all_strict("a: 1\na: 2\n")
        assert "duplicate key 'a'" in str(exc.value)

    def test_a_duplicate_key_nested_in_a_list_also_raises(self):
        with pytest.raises(yaml.YAMLError):
            gate.load_all_strict("items:\n  - k: 1\n    k: 2\n")

    def test_an_empty_document_is_no_document_not_an_error(self):
        assert gate.load_all_strict("") == []


# ── main(): the exit-code contract ──────────────────────────────────────────
# The exit CODE is the whole contract with pre-commit. run_check() classifying
# something correctly is worthless if main() still returns 0, and before this
# block nothing exercised main() in-process at all — including the ORPHANED
# EXEMPTION path added with it.
@pytest.fixture
def _bare_argv(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["check_image_pin_capability.py"])


def test_main_on_the_live_repo_exits_zero(_bare_argv):
    assert gate.main() == gate.EXIT_OK


def test_main_reports_an_orphaned_exemption_and_fails(_bare_argv, monkeypatch, capsys):
    ghost = ("helm/deleted-chart", "gone.py", "v2.9.0")
    monkeypatch.setattr(gate, "EXEMPTIONS",
                        {**gate.EXEMPTIONS, ghost: "bogus — EXIT: never"})
    assert gate.main() == gate.EXIT_VIOLATION
    out = capsys.readouterr().out
    assert "ORPHANED EXEMPTION" in out
    assert "helm/deleted-chart" in out


def test_main_turns_a_collection_error_into_a_caller_error(_bare_argv, monkeypatch, capsys):
    """⛔ A pin that could not be checked must not read as a pass."""
    monkeypatch.setattr(gate, "collect_k8s_workloads",
                        lambda errors: errors.append("probe: unreadable") or [])
    assert gate.main() == gate.EXIT_CALLER_ERROR
    assert "NOT a pass" in capsys.readouterr().err


def test_an_exemption_no_workload_matches_is_reported(live):
    """An entry that licenses nothing must be flagged, not silently carried.

    `stale` cannot catch this: it is derived from resolved workloads, so an
    exemption stops being reported the moment its workload stops resolving to
    that key — which is precisely what every silent-pass shape above does on
    its way through.
    """
    workloads, _ = live
    ghost = ("helm/deleted-chart", "gone.py", "v2.9.0")
    violations, _, stale, orphaned = gate.run_check(
        workloads, {**_HISTORICAL_EXEMPTIONS, ghost: "bogus — EXIT: never"})
    assert violations == []
    assert stale == []
    assert len(orphaned) == 1, orphaned
    assert "helm/deleted-chart" in orphaned[0]
    assert "delete" in orphaned[0].lower()


def test_a_re_pinned_workload_orphans_its_exemption(live):
    """The realistic route in: the pin moves, so the tag-qualified key stops
    matching and the registered entry is left licensing nothing."""
    workloads, _ = live
    pinned = next(w for w in workloads if w.key == _RECONCILER_KEY)
    moved = gate.Workload(pinned.source, pinned.where, "v2.8.0",
                          pinned.kind, pinned.entry)
    others = [w for w in workloads if w.key != _RECONCILER_KEY]
    _, _, _, orphaned = gate.run_check(others + [moved], _HISTORICAL_EXEMPTIONS)
    assert len(orphaned) == 1, orphaned
    assert _RECONCILER_KEY[0] in orphaned[0]
    assert "v2.9.0" in orphaned[0]


# ── entry-point resolution ──────────────────────────────────────────────────
@pytest.mark.parametrize("container,expected", [
    ({"args": ["threshold-govern", "--json"]}, ("subcommand", "threshold-govern")),
    ({"command": ["python3", "/opt/da-tools/x.py", "-v"]}, ("script", "x.py")),
    # `command:` REPLACES the image entrypoint, so args[0] is not a subcommand.
    ({"command": ["python3", "/opt/da-tools/x.py"], "args": ["threshold-govern"]},
     ("script", "x.py")),
    ({"args": ["--only-flags"]}, None),
    ({"args": []}, None),
    ({"command": ["/bin/sh", "-c", "echo hi"]}, None),
    ({}, None),
    # #1532 hole ①: a `command:` key that is PRESENT but not a readable list
    # still replaces the image entrypoint, so `args[0]` is NOT what runs.
    # Falling through to it answers with a subcommand nothing executes — and
    # when that name happens to be in COMMAND_MAP the gate prints PASS. The
    # None here is the collection error the caller raises instead.
    ({"command": None, "args": ["threshold-govern"]}, None),
    ({"command": "python3 /opt/da-tools/x.py", "args": ["threshold-govern"]}, None),
    ({"command": {"from": "values"}, "args": ["threshold-govern"]}, None),
    ({"command": [], "args": ["threshold-govern"]}, None),
])
def test_resolve_entry(container, expected):
    assert gate.resolve_entry(container) == expected


def test_unresolved_reason_distinguishes_a_present_command():
    """The message must not claim `args[0]` is missing when it is right there."""
    present = gate.unresolved_reason({"command": None, "args": ["threshold-govern"]})
    assert "`command:` is set" in present
    absent = gate.unresolved_reason({"args": ["--flags-only"]})
    assert "no `command:`" in absent


@pytest.mark.parametrize("image,expected", [
    ("ghcr.io/vencil/da-tools:v2.9.0", ("ghcr.io/vencil/da-tools", "v2.9.0", None)),
    ("ghcr.io/vencil/da-tools", ("ghcr.io/vencil/da-tools", None, None)),
    ("ghcr.io/vencil/da-tools:v2.9.0@sha256:" + "c" * 64,
     ("ghcr.io/vencil/da-tools", "v2.9.0", "sha256:" + "c" * 64)),
])
def test_parse_image_ref(image, expected):
    assert gate.parse_image_ref(image) == expected


# ── capability extraction ───────────────────────────────────────────────────
def test_unknown_command_exit_code_is_read_off_the_tag(monkeypatch):
    """Re-review #1406: the finding names the rc the PINNED image really
    exits with, not "1 or 2". tools/v2.9.0 predates #1406 → 1; an
    entrypoint carrying EXIT_CALLER_ERROR → 2; an unreadable blob → 1 (the
    pre-#1406 code, never a claim of the fix)."""
    assert gate.unknown_command_exit_code("tools/v2.9.0") == 1
    head = (gate.REPO_ROOT / gate.CAPABILITY_SOURCES["entrypoint"]).read_text(
        encoding="utf-8")
    assert "EXIT_CALLER_ERROR" in head
    monkeypatch.setattr(gate, "show_blob", lambda tag, path: head)
    assert gate.unknown_command_exit_code("any/tag") == 2
    monkeypatch.setattr(gate, "show_blob", lambda tag, path: None)
    assert gate.unknown_command_exit_code("any/tag") == 1


def test_missing_subcommand_finding_states_the_exact_exit_code(monkeypatch):
    """The evaluate() message for a missing COMMAND_MAP key carries the
    tag's own rc and no hedge."""
    monkeypatch.setattr(gate, "capabilities_for_tag",
                        lambda tag: ({"other": "other.py"}, {"other.py"}))
    monkeypatch.setattr(gate, "unknown_command_exit_code", lambda tag: 1)
    wl = gate.Workload("k8s/x.yaml", "k8s/x.yaml (container c)", "v2.9.0",
                       "subcommand", "threshold-govern")
    msg = gate.evaluate(wl)
    assert "exits 1 with `Unknown command`" in msg, msg
    assert "before #1406" not in msg and "2 after" not in msg, msg


# ── recipe-preview: was an image built for the tag at all (#1040) ───────────
_RP_WORKLOAD = gate.Workload("k8s/x.yaml", "k8s/x.yaml (container c)", "v2.9.0",
                             "image", gate.RECIPE_PREVIEW_ENTRY)


def test_v290_release_did_not_build_recipe_preview():
    """Ground truth for the registered recipe-preview pin, read off the tag."""
    gate._builds_recipe_preview_cache.pop("tools/v2.9.0", None)
    assert gate.builds_recipe_preview("tools/v2.9.0") is False


def _fake_release(monkeypatch, text):
    tag = "tools/v0.0.1"
    gate._builds_recipe_preview_cache.pop(tag, None)
    monkeypatch.setattr(gate, "tag_exists", lambda _t: True)
    monkeypatch.setattr(gate, "show_blob", lambda _t, path: text if path == gate.RELEASE_WORKFLOW else None)
    return tag


_RP_JOB = ("on:\n  push:\n    tags: [{tags}]\n"
           "jobs:\n  release-recipe-preview:\n    if: {cond}\n    runs-on: x\n")
_TOOLS_IF = "startsWith(github.ref, 'refs/tags/tools/')"


@pytest.mark.parametrize("cond, tags, built", [
    (_TOOLS_IF, '"tools/v*"', True),
    ("startsWith(github.ref, 'refs/tags/recipe-preview/')", '"tools/v*"', False),
    # Contain the right substring, mean the opposite: compared whole.
    ("!" + _TOOLS_IF, '"tools/v*"', False),
    ("false && " + _TOOLS_IF, '"tools/v*"', False),
    # The job is right but no tools tag ever triggers the workflow.
    (_TOOLS_IF, '"exporter/v*"', False),
], ids=["tools-tag", "own-line-only", "negated", "and-false", "not-triggered"])
def test_builds_recipe_preview_reads_the_job_condition(monkeypatch, cond, tags, built):
    tag = _fake_release(monkeypatch, _RP_JOB.format(cond=f'"{cond}"', tags=tags))
    assert gate.builds_recipe_preview(tag) is built
    gate._builds_recipe_preview_cache.pop(tag, None)


def test_a_comment_naming_the_job_is_not_a_job(monkeypatch):
    """Parsed, not grepped: the name and the ref prefix in a comment build nothing."""
    tag = _fake_release(monkeypatch, "# release-recipe-preview on refs/tags/tools/\n"
                                     "jobs:\n  other:\n    if: \"refs/tags/tools/\"\n")
    assert gate.builds_recipe_preview(tag) is False
    gate._builds_recipe_preview_cache.pop(tag, None)


@pytest.mark.parametrize("text", [None, "jobs: [\n", "name: x\n"], ids=["missing", "not-yaml", "no-jobs"])
def test_unreadable_release_workflow_is_an_error_not_a_verdict(monkeypatch, text):
    tag = _fake_release(monkeypatch, text)
    with pytest.raises(gate.CapabilityError):
        gate.builds_recipe_preview(tag)
    gate._builds_recipe_preview_cache.pop(tag, None)


def test_recipe_preview_pin_verdict_names_the_tag_and_the_job():
    gate._builds_recipe_preview_cache.pop("tools/v2.9.0", None)
    defect = gate.evaluate(_RP_WORKLOAD)
    assert defect is not None
    assert "tools/v2.9.0" in defect and gate.RECIPE_PREVIEW_JOB in defect


def test_k8s_recipe_preview_pin_is_an_image_workload(tmp_path, monkeypatch):
    manifest = tmp_path / "k8s" / "x.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        "apiVersion: v1\nkind: Pod\nspec:\n  containers:\n"
        "    - name: c\n      image: ghcr.io/vencil/recipe-preview:v2.9.0\n",
        encoding="utf-8")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    (workload,) = gate.collect_k8s_workloads(errors)
    assert errors == []
    assert (workload.kind, workload.entry, workload.image_tag) == ("image", "recipe-preview", "v2.9.0")


def test_v290_lacks_both_entry_points():
    """Ground truth for the registered workloads, read straight off the tag."""
    command_map, tool_files = gate.capabilities_for_tag("tools/v2.9.0")
    assert "generator-service" not in command_map
    assert "_federation_revocation_reconciler.py" not in tool_files
    # …and the positive control that makes those absences meaningful.
    assert command_map.get("maintenance-scheduler") == "maintenance_scheduler.py"
    assert "maintenance_scheduler.py" in tool_files


def test_text_parsers_match_lib_lint_helpers_on_head():
    """The text-based parsers must not drift from _lint_helpers.py's file-based ones."""
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "lint"))
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools"))
    import _lint_helpers  # noqa: PLC0415

    entrypoint = (REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py")
    build_sh = (REPO_ROOT / "components" / "da-tools" / "app" / "build.sh")
    assert (gate.parse_command_map_text(entrypoint.read_text(encoding="utf-8"))
            == _lint_helpers.parse_command_map())
    assert (gate.parse_tool_files_text(build_sh.read_text(encoding="utf-8"))
            == _lint_helpers.parse_build_sh_tools())


def test_head_would_satisfy_both_workloads():
    """HEAD already contains both entry points — so the ONLY thing missing is a release.

    This is what makes the EXEMPTIONS exit condition ("bump the pin in the
    next tools/v* release") a real, reachable trigger rather than a wish.
    """
    entrypoint = (REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py")
    build_sh = (REPO_ROOT / "components" / "da-tools" / "app" / "build.sh")
    command_map = gate.parse_command_map_text(entrypoint.read_text(encoding="utf-8"))
    tool_files = gate.parse_tool_files_text(build_sh.read_text(encoding="utf-8"))
    assert command_map.get("generator-service") == "generator_service.py"
    assert "generator_service.py" in tool_files
    assert "_federation_revocation_reconciler.py" in tool_files


# ── #3206 12d-3: the strip path and the render path, taken together ─────────
# Two renderable charts (helpers defined, so `helm template` succeeds). Each
# hides one incapable da-tools container from ONE path; the union must catch
# both, and dropping the path that sees it must turn the verdict green — the
# proof that each path carries detection the other does not.
_RENDERABLE_HELPERS = """\
{{- define "probe.image" -}}
{{ .Values.image.repository }}:{{ .Values.image.tag }}
{{- end -}}
{{- define "probe.sidecar" -}}
- name: injected
  image: {{ include "probe.image" . | quote }}
  command:
    - python3
    - /opt/da-tools/no_such_tool_3206.py
{{- end -}}
"""
_GOOD_CONTAINER = """\
        - name: good
          image: {{ include "probe.image" . | quote }}
          command:
            - python3
            - /opt/da-tools/maintenance_scheduler.py
"""
#: (a) an incapable container only in an `if` the default values leave off.
_IF_BRANCH_TMPL = (
    "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: probe\n"
    "spec:\n  template:\n    spec:\n      containers:\n" + _GOOD_CONTAINER
    + "        {{- if .Values.extra }}\n"
    "        - name: off-by-default\n"
    "          image: {{ include \"probe.image\" . | quote }}\n"
    "          command:\n            - python3\n"
    "            - /opt/da-tools/no_such_tool_3206.py\n"
    "        {{- end }}\n")
#: (b) an incapable container a template `include`s (whole-line action).
_INCLUDE_TMPL = (
    "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: probe\n"
    "spec:\n  template:\n    spec:\n      containers:\n" + _GOOD_CONTAINER
    + "        {{- include \"probe.sidecar\" . | nindent 8 }}\n")
_RENDER_VALUES = _VALUES_YAML + "extra: false\n"


def _renderable_chart(root: Path, template: str) -> Path:
    chart = _write_chart(root, values=_RENDER_VALUES, template=template)
    (chart / "templates" / "_helpers.tpl").write_text(_RENDERABLE_HELPERS, encoding="utf-8")
    return chart


def _verdict(tmp_path, monkeypatch, *, strip=True, render=True):
    """(violations, errors) of the gate over the chart under tmp_path, with
    either path optionally dropped. Capabilities are read from this repo's
    tags (REPO_ROOT restored before run_check)."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    stripped = gate.collect_helm_workloads(errors) if strip else []
    rendered = gate.collect_rendered_workloads(errors) if render else []
    monkeypatch.setattr(gate, "REPO_ROOT", REPO_ROOT)
    violations, _ex, _stale, _orph = gate.run_check(
        gate.union_workloads(stripped, rendered), {})
    return violations, errors


# The render path needs helm; where helm is required (CI, a remote session)
# its absence fails `test_helm_present_when_required` elsewhere, so a skip
# here is never the only signal.
_needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="the render path needs helm")


@_needs_helm
@pytest.mark.usefixtures("da_crdecode_env")
def test_an_if_branch_the_defaults_leave_off_is_caught_by_the_strip_path(tmp_path, monkeypatch):
    _renderable_chart(tmp_path, _IF_BRANCH_TMPL)
    violations, errors = _verdict(tmp_path, monkeypatch)
    assert errors == []
    assert any("no_such_tool_3206.py" in v for v in violations), violations
    # the render path alone does not see it: the strip path is what detects it
    violations, errors = _verdict(tmp_path, monkeypatch, strip=False)
    assert errors == [] and violations == []


@_needs_helm
@pytest.mark.usefixtures("da_crdecode_env")
def test_an_included_sidecar_is_caught_by_the_render_path(tmp_path, monkeypatch):
    _renderable_chart(tmp_path, _INCLUDE_TMPL)
    violations, errors = _verdict(tmp_path, monkeypatch)
    assert errors == []
    assert any("no_such_tool_3206.py" in v and "rendered with default values" in v
               for v in violations), violations
    # the strip path alone does not see it: the render path is what detects it
    violations, errors = _verdict(tmp_path, monkeypatch, render=False)
    assert errors == [] and violations == []


@_needs_helm
@pytest.mark.usefixtures("da_crdecode_env")
def test_a_workload_both_paths_find_is_counted_once(tmp_path, monkeypatch):
    _renderable_chart(tmp_path, _IF_BRANCH_TMPL)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    both = gate.union_workloads(gate.collect_helm_workloads(errors),
                                gate.collect_rendered_workloads(errors))
    assert errors == []
    assert sorted(w.entry for w in both) == ["maintenance_scheduler.py", "no_such_tool_3206.py"]


@pytest.mark.usefixtures("da_crdecode_env")
def test_no_helm_is_an_error_not_a_pass(tmp_path, monkeypatch):
    _renderable_chart(tmp_path, _INCLUDE_TMPL)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate.shutil, "which", lambda _name: None)
    errors: list[str] = []
    assert gate.collect_rendered_workloads(errors) == []
    assert len(errors) == 1 and "helm is not on PATH" in errors[0]


@_needs_helm
@pytest.mark.usefixtures("da_crdecode_env")
def test_a_render_helm_refuses_is_an_error(tmp_path, monkeypatch):
    _write_chart(tmp_path, values=_RENDER_VALUES)   # `include "probe.name"` undefined
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    errors: list[str] = []
    assert gate.collect_rendered_workloads(errors) == []
    assert len(errors) == 1 and "helm template exited" in errors[0], errors


def test_no_da_crdecode_is_an_error_not_a_pyyaml_reading(tmp_path, monkeypatch):
    """#3206: values files and manifests are read Helm's / kubectl's way; with
    no da-crdecode they are not read at all — an error, never PyYAML."""
    _write_chart(tmp_path)
    (tmp_path / "k8s").mkdir()
    (tmp_path / "k8s" / "x.yaml").write_text("kind: ConfigMap\n", encoding="utf-8")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setenv("DA_CRDECODE_BINARY", str(tmp_path / "no-such-da-crdecode"))
    errors: list[str] = []
    assert gate.collect_k8s_workloads(errors) == []
    assert gate.collect_helm_workloads(errors) == []
    assert any("k8s/" in e and "the way kubectl does" in e for e in errors), errors
    assert any("values.yaml" in e and "the way Helm reads it" in e for e in errors), errors


# ── #3228: the release gate — one chart, exemptions refused ─────────────────
# release-tenant-api runs `--chart helm/tenant-api --refuse-exemptions` before
# `helm push`: a registered exemption keeps the PR gate green while no
# capable tools tag exists, but it must never let a chart be PUBLISHED whose
# default install crash-loops. Scoped to one chart so an exemption that
# belongs to another chart neither blocks this release nor reads as orphaned.
_TENANT_API_KEYS = (_GENERATOR_KEY, _RECIPE_PREVIEW_KEY)


def _argv(monkeypatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["check_image_pin_capability.py", *args])


def test_refused_exemptions_turn_every_exempted_workload_into_a_violation(live):
    workloads, _ = live
    violations, exempted, stale, orphaned = gate.run_check(
        workloads, _HISTORICAL_EXEMPTIONS, refuse_exemptions=True)
    assert exempted == []
    assert stale == [] and orphaned == []
    assert len(violations) == len(_KNOWN_KEYS), violations
    for source, entry, tag in _KNOWN_KEYS:
        hit = [v for v in violations if f"{source} / {entry} @ {tag}" in v]
        assert len(hit) == 1, (source, entry, tag, violations)
        assert "refused" in hit[0]
        assert f"tools/{tag}" in hit[0]


def test_without_the_flag_exemptions_still_license(live):
    workloads, _ = live
    violations, exempted, _, _ = gate.run_check(workloads, _HISTORICAL_EXEMPTIONS)
    assert violations == []
    assert len(exempted) == len(_KNOWN_KEYS)


def test_release_gate_on_tenant_api_fails_naming_each_refused_exemption(v290_repo, monkeypatch, capsys):
    _argv(monkeypatch, "--chart", "helm/tenant-api", "--refuse-exemptions")
    assert gate.main() == gate.EXIT_VIOLATION
    out = capsys.readouterr().out
    for source, entry, tag in _TENANT_API_KEYS:
        assert f"REFUSED EXEMPTION {source} / {entry} @ {tag}" in out, out
    # Scoped: the reconciler's exemption is another chart's business — it is
    # neither refused here nor reported as orphaned.
    assert "federation-reconciler" not in out
    assert "ORPHANED" not in out
    assert "EXEMPT " not in out


@pytest.mark.parametrize("dropped", [(_GENERATOR_KEY,), _TENANT_API_KEYS])
def test_refuse_mode_never_advises_registering_an_exemption(v290_repo, monkeypatch, capsys, dropped):
    # Workloads whose exemption is dropped become ordinary violations (one
    # beside a refused exemption, or all of them with none refused). Under
    # --refuse-exemptions a new exemption would be refused too, so the advice
    # must not point there.
    monkeypatch.setattr(gate, "EXEMPTIONS",
                        {k: v for k, v in gate.EXEMPTIONS.items() if k not in dropped})
    _argv(monkeypatch, "--chart", "helm/tenant-api", "--refuse-exemptions")
    assert gate.main() == gate.EXIT_VIOLATION
    out = capsys.readouterr().out
    assert ("REFUSED EXEMPTION" in out) == (len(dropped) < len(_TENANT_API_KEYS)), out
    assert "register the workload in EXEMPTIONS" not in out, out
    assert "tools/v*" in out


def test_chart_scope_alone_still_honours_exemptions(v290_repo, monkeypatch, capsys):
    _argv(monkeypatch, "--chart", "helm/tenant-api")
    assert gate.main() == gate.EXIT_OK
    out = capsys.readouterr().out
    assert "federation-reconciler" not in out
    assert out.count("EXEMPT ") == len(_TENANT_API_KEYS)


def test_refusing_exemptions_repo_wide_fails_on_all_of_them(v290_repo, monkeypatch, capsys):
    _argv(monkeypatch, "--refuse-exemptions")
    assert gate.main() == gate.EXIT_VIOLATION
    out = capsys.readouterr().out
    assert out.count("REFUSED EXEMPTION") == len(_KNOWN_KEYS)


@pytest.mark.parametrize("chart", ["helm/no-such-chart", "helm/tenant-api/", "tenant-api"])
def test_an_unknown_chart_is_a_caller_error(monkeypatch, capsys, chart):
    _argv(monkeypatch, "--chart", chart)
    assert gate.main() == gate.EXIT_CALLER_ERROR
    # Named as a bad scope, not as "nothing to check" — a typo'd release
    # step must say it is the typo.
    assert "is not a chart directory" in capsys.readouterr().err


def test_a_chart_with_nothing_to_check_is_a_caller_error_not_a_pass(monkeypatch, capsys):
    """⛔ "0 workloads checked, OK" on the one chart a release asked about is
    the silent pass this gate exists to remove (a chart that stopped pinning
    da-tools, or a typo'd scope, would publish unchecked)."""
    _argv(monkeypatch, "--chart", "helm/da-portal", "--refuse-exemptions")
    assert gate.main() == gate.EXIT_CALLER_ERROR
    assert "no da-tools" in capsys.readouterr().err


# ── the unreleased da-tools VERSION is read from the working tree ───────────
# The wrap-up bumps every pin to tools/v<VERSION> before that tag exists
# (bump_docs.py --tools); the gate must judge it by the source that tag will
# build — and ONLY that version, and never under --refuse-exemptions (the
# release job runs after tools/v* is pushed, so there the real tag must
# resolve). A synthetic version keeps these meaningful after the real tag
# lands (once it does, the live pin takes the ordinary tag path).
_UNRELEASED = "v99.99.98"


class TestUnreleasedPin:
    @pytest.fixture(autouse=True)
    def _unreleased(self, monkeypatch):
        monkeypatch.setattr(gate, "unreleased_tools_tag",
                            lambda: f"{gate.TAG_PREFIX}{_UNRELEASED}")
        monkeypatch.setattr(gate, "ALLOW_UNRELEASED_FROM_WORKTREE", True)
        monkeypatch.setattr(gate, "_capability_cache", {})
        monkeypatch.setattr(gate, "_builds_recipe_preview_cache", {})

    def _workload(self, kind, entry, tag=_UNRELEASED):
        return gate.Workload("k8s/x.yaml", "k8s/x.yaml (container c)", tag, kind, entry)

    def test_precondition_the_synthetic_tag_does_not_exist(self):
        assert not gate.tag_exists(f"{gate.TAG_PREFIX}{_UNRELEASED}")

    def test_judged_by_the_working_tree(self):
        """generator-service is in the tree's COMMAND_MAP (and absent from
        tools/v2.9.0, so this is not a lookup that always says yes)."""
        assert gate.evaluate(self._workload("subcommand", "generator-service")) is None
        assert gate.evaluate(self._workload("subcommand", "generator-service",
                                            "v2.9.0")) is not None

    def test_an_entry_the_tree_lacks_is_still_a_violation(self):
        assert gate.evaluate(self._workload("subcommand", "no-such-subcommand")) is not None

    def test_another_missing_tag_is_still_an_error(self):
        with pytest.raises(gate.CapabilityError):
            gate.evaluate(self._workload("subcommand", "generator-service", "v99.99.97"))

    def test_refuse_exemptions_turns_the_working_tree_read_off(self, monkeypatch):
        monkeypatch.setattr(gate, "ALLOW_UNRELEASED_FROM_WORKTREE", False)
        with pytest.raises(gate.CapabilityError) as excinfo:
            gate.evaluate(self._workload("subcommand", "generator-service"))
        assert "does not resolve" in str(excinfo.value)

    def test_main_with_refuse_exemptions_sets_the_switch_off(self, monkeypatch):
        """The CLI flag, not just the module constant, closes the path."""
        monkeypatch.setattr(sys, "argv", ["check_image_pin_capability.py",
                                          "--chart", "helm/tenant-api",
                                          "--refuse-exemptions"])
        gate.main()
        assert gate.ALLOW_UNRELEASED_FROM_WORKTREE is False
