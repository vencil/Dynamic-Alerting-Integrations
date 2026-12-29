"""Every Trivy waiver stands on committed evidence for the binary actually pinned (#1243).

A waiver register (``.trivyignore.yaml``) hides findings from the nightly
scan. Its governance header says each entry needs govulncheck evidence,
committed next to the register as ``*.openvex.json``, and that the evidence is
re-run whenever the pin moves. Before this test, both halves were prose only:

* an entry could be added with no matching OpenVEX statement at all (the five
  December gosu entries were written that way first, against a 2026-12-10
  OpenVEX file whose vuln DB had never heard of them);
* the mariadb register said it was measured against digest ``73c35e84…`` while
  the nightly matrix had long since pinned ``f9c8e149…`` — a re-pin with no
  re-measurement, and nothing turned red.

So, for every register in the tree:

1. at least one ``*.openvex.json`` sits in the register's directory;
2. every entry whose justification is ``vulnerable_code_not_present`` or
   ``vulnerable_code_not_in_execute_path`` is ``not_affected`` under its CVE
   alias in EVERY OpenVEX file there (one per arch), and no file gives a weaker
   justification than the register claims;
3. a third-party register (``.github/trivy-waivers/<matrix name>/``) names, in
   its header, the exact ref — tag and full digest — that the nightly
   ``scan-thirdparty`` matrix pins for ``<matrix name>``. Moving the pin without
   re-measuring (and rewriting that line) turns this red;
4. the da-tools register does the same for the Alertmanager image its
   Dockerfile copies amtool from. Its evidence was still v0.34.2's when the pin
   was v0.35.1, whose amtool does contain the package the entry said was absent
   (#4702);
5. the recipe-preview register does the same for the promtool tarballs that
   toolchain/promtool.env pins;
6. a ``risk_accepted`` entry is one govulncheck reports ``affected``, and says
   the owner accepted it and when. It is the only way past an ``affected``.

Pure file parsing; the tools that produce the evidence are not run here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
from _tree import repo_files  # noqa: E402  (tests/ on sys.path: conftest)

_NIGHTLY = _REPO / ".github" / "workflows" / "nightly-image-scan.yaml"
_THIRD_PARTY_ROOT = Path(".github") / "trivy-waivers"
# Strongest first: a file may support the claim or a stronger one, not a weaker.
_EVIDENCE_JUSTIFICATIONS = ("vulnerable_code_not_present", "vulnerable_code_not_in_execute_path")
_DA_TOOLS_REGISTER = _REPO / "components" / "da-tools" / ".trivyignore.yaml"
_DA_TOOLS_DOCKERFILE = _REPO / "components" / "da-tools" / "app" / "Dockerfile"
_RECIPE_PREVIEW_REGISTER = _REPO / "components" / "recipe-preview" / ".trivyignore.yaml"
_PROMTOOL_ENV = _REPO / "toolchain" / "promtool.env"
_OWNER_ACCEPTED = re.compile(r"accepted by the owner on \d{4}-\d{2}-\d{2}\b")
_FULL_DIGEST_REF = re.compile(r"\S+@sha256:[0-9a-f]{64}")


def _registers() -> list[Path]:
    return sorted(p for p in repo_files(".yaml") if p.name == ".trivyignore.yaml")


def _rel(p: Path) -> Path:
    return p.relative_to(_REPO)


def _statements(vex: Path, status: str) -> dict[str, str]:
    """CVE / GO id → the justification govulncheck gave, for statements of *status*."""
    doc = json.loads(vex.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for st in doc.get("statements") or []:
        if st.get("status") != status:
            continue
        vuln = st.get("vulnerability") or {}
        for name in (*(vuln.get("aliases") or []), vuln.get("name", "")):
            out[name] = st.get("justification", "")
    return out


def _supported(claimed: str, evidence: str | None) -> bool:
    ranks = _EVIDENCE_JUSTIFICATIONS
    return evidence in ranks and ranks.index(evidence) <= ranks.index(claimed)


def _thirdparty_matrix() -> dict[str, str]:
    wf = yaml.safe_load(_NIGHTLY.read_text(encoding="utf-8"))
    include = wf["jobs"]["scan-thirdparty"]["strategy"]["matrix"]["include"]
    return {e["name"]: e["ref"] for e in include}


def test_the_register_discovery_is_not_vacuous() -> None:
    regs = [_rel(p).as_posix() for p in _registers()]
    # A self-built register (components/<image>/) and a third-party one
    # (.github/trivy-waivers/<name>/) must both be found: each kind has its own
    # path, and a discovery that silently misses one leaves its evidence unchecked.
    assert any(r.startswith("components/") for r in regs), regs
    assert any(Path(r).is_relative_to(_THIRD_PARTY_ROOT) for r in regs), regs


@pytest.mark.parametrize("register", _registers(), ids=lambda p: _rel(p).as_posix())
def test_every_evidence_backed_entry_is_not_affected_in_every_openvex(register: Path) -> None:
    vex_files = sorted(register.parent.glob("*.openvex.json"))
    assert vex_files, (
        f"{_rel(register).as_posix()}: no *.openvex.json next to the register — the waiver "
        "governance requires committed govulncheck evidence")
    entries = yaml.safe_load(register.read_text(encoding="utf-8"))["vulnerabilities"]
    claimed = {e["id"]: e["justification"] for e in entries
               if e.get("justification") in _EVIDENCE_JUSTIFICATIONS}
    unsupported = {
        _rel(vex).as_posix(): {
            cve: f"register {just}, evidence {found.get(cve, 'no not_affected statement')}"
            for cve, just in claimed.items() if not _supported(just, found.get(cve))}
        for vex in vex_files for found in [_statements(vex, "not_affected")]
    }
    unsupported = {k: v for k, v in unsupported.items() if v}
    assert not unsupported, (
        f"{_rel(register).as_posix()}: entries claim more than the committed evidence "
        f"supports: {unsupported}. Regenerate "
        "the OpenVEX file(s) against the pinned binary (the register header gives "
        "the commands); if govulncheck says affected, the CVE is reachable: "
        "only the owner can accept that, as risk_accepted.")


@pytest.mark.parametrize("register", _registers(), ids=lambda p: _rel(p).as_posix())
def test_every_accepted_risk_is_a_measured_one_the_owner_accepted(register: Path) -> None:
    entries = [e for e in yaml.safe_load(register.read_text(encoding="utf-8"))["vulnerabilities"]
               if e.get("justification") not in _EVIDENCE_JUSTIFICATIONS]
    affected: set[str] = set()
    for vex in register.parent.glob("*.openvex.json"):
        affected |= set(_statements(vex, "affected"))
    bad = [f"{e['id']}: {why}" for e in entries for why, wrong in (
        ("justification is not risk_accepted", e.get("justification") != "risk_accepted"),
        ("no OpenVEX file reports it affected", e["id"] not in affected),
        ("the statement does not say 'accepted by the owner on YYYY-MM-DD'",
         not _OWNER_ACCEPTED.search(e.get("statement") or "")),
    ) if wrong]
    assert not bad, f"{_rel(register).as_posix()}: {bad}"


def test_an_acceptance_without_its_date_is_not_one() -> None:
    assert _OWNER_ACCEPTED.search("Risk accepted by the owner on 2026-12-29.")
    assert not _OWNER_ACCEPTED.search("Risk accepted.")


def _header_refs(register: Path) -> set[str]:
    header = "\n".join(
        ln for ln in register.read_text(encoding="utf-8").splitlines() if ln.startswith("#"))
    return set(_FULL_DIGEST_REF.findall(header))


def test_da_tools_register_names_the_amtool_image_it_was_measured_against() -> None:
    pinned = re.findall(r"^COPY --from=(prom/alertmanager:\S+)",
                        _DA_TOOLS_DOCKERFILE.read_text(encoding="utf-8"), re.MULTILINE)
    assert len(pinned) == 1 and _FULL_DIGEST_REF.fullmatch(pinned[0]), pinned
    named = _header_refs(_DA_TOOLS_REGISTER)
    assert pinned[0] in named, (
        f"the da-tools Dockerfile copies amtool from {pinned[0]} but the register's "
        f"header names {sorted(named) or 'no full-digest ref'} as what the evidence "
        "was measured against. Re-run the evidence for the new pin and update the "
        "'Measured … against' line.")


def test_recipe_preview_register_names_the_promtool_it_was_measured_against() -> None:
    pin = dict(re.findall(r"^([A-Z0-9_]+)=(\S+)$",
                          _PROMTOOL_ENV.read_text(encoding="utf-8"), re.MULTILINE))
    want = {f"prometheus-{pin['PROMTOOL_VERSION']}.linux-{arch} sha256:{pin[key]}"
            for arch, key in (("amd64", "PROMTOOL_SHA256"), ("arm64", "PROMTOOL_ARM64_SHA256"))}
    named = set(re.findall(r"^#\s+(prometheus-\S+ sha256:[0-9a-f]{64})$",
                           _RECIPE_PREVIEW_REGISTER.read_text(encoding="utf-8"), re.MULTILINE))
    assert named == want, (
        f"toolchain/promtool.env pins {sorted(want)} but the register was measured "
        f"against {sorted(named)}. Re-run the evidence for the new pin and update the header.")


@pytest.mark.parametrize(
    "register",
    [p for p in _registers() if _rel(p).is_relative_to(_THIRD_PARTY_ROOT)],
    ids=lambda p: _rel(p).parent.name,
)
def test_thirdparty_register_names_the_ref_it_was_measured_against(register: Path) -> None:
    name = _rel(register).parent.name
    matrix = _thirdparty_matrix()
    assert name in matrix, f"{_rel(register).as_posix()}: no scan-thirdparty matrix entry named {name!r}"
    pinned = matrix[name]
    assert _FULL_DIGEST_REF.fullmatch(pinned), f"matrix ref for {name} carries no full digest: {pinned!r}"
    named = _header_refs(register)
    assert pinned in named, (
        f"{_rel(register).as_posix()}: the nightly matrix pins {pinned} but the register's "
        f"header names {sorted(named) or 'no full-digest ref'} as what the evidence "
        "was measured against. Re-run the evidence for the new pin and update the "
        "'Measured … against' line.")
