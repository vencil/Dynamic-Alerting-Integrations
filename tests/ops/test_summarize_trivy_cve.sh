#!/usr/bin/env bash
# Offline unit test for scripts/ops/summarize_trivy_cve.sh (#902 L1-A).
# A schedule/dispatch-only workflow (nightly-image-scan.yaml) can't exercise its
# own bash in PR CI, so the extracted summarizer is validated offline here with
# real-shaped Trivy JSON. Requires jq + bash 4 (run in the dev container).
#
#   bash tests/ops/test_summarize_trivy_cve.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$HERE/../../scripts/ops/summarize_trivy_cve.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"

fail() { echo "FAIL: $1" >&2; exit 1; }

# --- Case 1: CVEs present, dedup by VulnerabilityID (3 vulns, 1 dup → 2 unique) ---
cat > trivy-imgA.json <<'JSON'
{
  "Results": [
    {
      "Target": "imgA (debian 13)",
      "Vulnerabilities": [
        {"Severity": "HIGH", "VulnerabilityID": "CVE-2026-1111", "PkgName": "libfoo", "InstalledVersion": "1.0", "FixedVersion": "1.1"},
        {"Severity": "CRITICAL", "VulnerabilityID": "CVE-2026-2222", "PkgName": "libbar", "InstalledVersion": "2.0", "FixedVersion": "2.1"},
        {"Severity": "HIGH", "VulnerabilityID": "CVE-2026-1111", "PkgName": "libfoo-extra", "InstalledVersion": "1.0", "FixedVersion": "1.1"}
      ]
    }
  ]
}
JSON
bash "$SCRIPT" imgA
head1="$(head -n1 frag-imgA.txt)"
[ "$head1" = "$(printf 'imgA\t2')" ] || fail "case1 header expected 'imgA<TAB>2', got '$head1'"
grep -q "CVE-2026-1111" frag-imgA.txt || fail "case1 missing CVE-2026-1111"
grep -q "CVE-2026-2222" frag-imgA.txt || fail "case1 missing CVE-2026-2222"
grep -q "fixable HIGH/CRITICAL</summary>" frag-imgA.txt || fail "case1 missing details summary"
echo "ok: case1 (dedup → count=2)"

# --- Case 2: no vulnerabilities → clean line, count 0 ---
cat > trivy-imgB.json <<'JSON'
{ "Results": [ { "Target": "imgB", "Vulnerabilities": [] } ] }
JSON
bash "$SCRIPT" imgB
head1="$(head -n1 frag-imgB.txt)"
[ "$head1" = "$(printf 'imgB\t0')" ] || fail "case2 header expected 'imgB<TAB>0', got '$head1'"
grep -q "clean (0 fixable HIGH/CRITICAL)" frag-imgB.txt || fail "case2 missing clean line"
echo "ok: case2 (clean → count=0)"

# --- Case 3: Results key absent (schema drift) → MUST abort (fail-loud) ---
echo '{"Foo": 1}' > trivy-imgC.json
if bash "$SCRIPT" imgC >/dev/null 2>&1; then
  fail "case3 schema-drift JSON should abort, but exited 0"
fi
echo "ok: case3 (schema drift → abort)"

# --- Case 4: malformed/truncated JSON → MUST abort (fail-loud) ---
printf '{"Results": [ {"Vuln' > trivy-imgD.json   # truncated
if bash "$SCRIPT" imgD >/dev/null 2>&1; then
  fail "case4 malformed JSON should abort, but exited 0"
fi
echo "ok: case4 (malformed → abort)"

# --- Case 5: defensive filter — LOW + unfixed are excluded even if Trivy emits them ---
cat > trivy-imgE.json <<'JSON'
{ "Results": [ { "Vulnerabilities": [
  {"Severity":"LOW","VulnerabilityID":"CVE-2026-9001","PkgName":"a","InstalledVersion":"1","FixedVersion":"2"},
  {"Severity":"HIGH","VulnerabilityID":"CVE-2026-9002","PkgName":"b","InstalledVersion":"1","FixedVersion":""},
  {"Severity":"CRITICAL","VulnerabilityID":"CVE-2026-9003","PkgName":"c","InstalledVersion":"1","FixedVersion":"2"}
] } ] }
JSON
bash "$SCRIPT" imgE
head1="$(head -n1 frag-imgE.txt)"
[ "$head1" = "$(printf 'imgE\t1')" ] || fail "case5 expected 'imgE<TAB>1' (only fixable HIGH/CRITICAL), got '$head1'"
grep -q "CVE-2026-9003" frag-imgE.txt || fail "case5 missing the fixable CRITICAL"
grep -q "CVE-2026-9001" frag-imgE.txt && fail "case5 LOW must be excluded"
grep -q "CVE-2026-9002" frag-imgE.txt && fail "case5 unfixed HIGH must be excluded"
echo "ok: case5 (defensive filter excludes LOW + unfixed)"

# --- Case 6: no Results on a marked static-binary image → "no inventory", not clean ---
cat > trivy-imgF.json <<'JSON'
{ "SchemaVersion": 2, "ArtifactName": "busybox:1.36", "ArtifactType": "container_image",
  "Metadata": { "ImageID": "sha256:abc" } }
JSON
TRIVY_ALLOW_NO_INVENTORY=true bash "$SCRIPT" imgF
head1="$(head -n1 frag-imgF.txt)"
[ "$head1" = "$(printf 'imgF\t0')" ] || fail "case6 header expected 'imgF<TAB>0', got '$head1'"
grep -q "no package inventory" frag-imgF.txt || fail "case6 missing no-inventory line"
grep -q "clean (0 fixable" frag-imgF.txt && fail "case6 must NOT be reported as clean"
echo "ok: case6 (marked static image → no inventory)"

# --- Case 7: same report WITHOUT the marker → still aborts (no fail-open) ---
if bash "$SCRIPT" imgF >/dev/null 2>&1; then
  fail "case7 unmarked image without Results should abort, but exited 0"
fi
echo "ok: case7 (unmarked → abort)"

# --- Case 8: marker set but report not a Trivy report → still aborts ---
if TRIVY_ALLOW_NO_INVENTORY=true bash "$SCRIPT" imgC >/dev/null 2>&1; then
  fail "case8 marked image with drifted schema should abort, but exited 0"
fi
echo "ok: case8 (marked + drifted schema → abort)"

# --- Case 9: a waiver register is named → one line with its count and earliest expiry,
#     carrying no CVE id (file_cve_report.sh greps ids from the body as new-finding tokens) ---
cat > reg.yaml <<'YAML'
vulnerabilities:
  - id: CVE-2026-3333
    paths:
      - usr/local/bin/gosu
    expired_at: 2027-06-08
  - id: CVE-2026-4444
    paths:
      - usr/local/bin/gosu
    expired_at: 2027-03-01
YAML
TRIVY_WAIVER_REGISTER=reg.yaml bash "$SCRIPT" imgA >/dev/null
[ "$(head -n1 frag-imgA.txt)" = "$(printf 'imgA\t2')" ] || fail "case9 a register must not change the count header"
grep -q '^🔕 \*\*imgA\*\* — 2 CVE ID(s) waived by `reg.yaml`, earliest expiry 2027-03-01' frag-imgA.txt \
  || fail "case9 missing or wrong waiver line: $(grep '🔕' frag-imgA.txt || echo none)"
if grep '🔕' frag-imgA.txt | grep -qE 'CVE-[0-9]{4}-[0-9]+'; then
  fail "case9 waiver line carries a CVE id"
fi
echo "ok: case9 (register → waiver line, count unchanged)"

# --- Case 10: register named but missing, or with no entries → abort (no silent hide) ---
if TRIVY_WAIVER_REGISTER=nope.yaml bash "$SCRIPT" imgA >/dev/null 2>&1; then
  fail "case10 missing register should abort, but exited 0"
fi
printf 'vulnerabilities: []\n' > empty.yaml
if TRIVY_WAIVER_REGISTER=empty.yaml bash "$SCRIPT" imgA >/dev/null 2>&1; then
  fail "case10 empty register should abort, but exited 0"
fi
echo "ok: case10 (missing / empty register → abort)"

# --- Case 11: no register → no waiver line ---
bash "$SCRIPT" imgA >/dev/null
if grep -q '🔕' frag-imgA.txt; then fail "case11 waiver line without a register"; fi
echo "ok: case11 (no register → no line)"

# --- Case 12: an entry past expired_at is no longer waived (Trivy reports it again),
#     so it must not be counted as waived; quoted dates count the same ---
TRIVY_WAIVER_REGISTER=reg.yaml WAIVER_TODAY=2027-04-01 bash "$SCRIPT" imgA >/dev/null
grep -q '^🔕 \*\*imgA\*\* — 1 CVE ID(s) waived by `reg.yaml`, earliest expiry 2027-06-08' frag-imgA.txt \
  || fail "case12 expired entry still counted as waived: $(grep '🔕' frag-imgA.txt || echo none)"
grep -q '^⏰ \*\*imgA\*\* — 1 waiver entr(y/ies) in `reg.yaml` past expired_at' frag-imgA.txt \
  || fail "case12 missing expired line"
TRIVY_WAIVER_REGISTER=reg.yaml WAIVER_TODAY=2028-01-01 bash "$SCRIPT" imgA >/dev/null
if grep -q '🔕' frag-imgA.txt; then fail "case12 all-expired register still claims a waiver"; fi
sed "s/expired_at: 2027-03-01/expired_at: '2027-03-01'/" reg.yaml > regq.yaml
TRIVY_WAIVER_REGISTER=regq.yaml bash "$SCRIPT" imgA >/dev/null
grep -q 'earliest expiry 2027-03-01' frag-imgA.txt || fail "case12 quoted date not read"
echo "ok: case12 (expired split out, quoted date read)"

echo "PASS: all summarize_trivy_cve.sh cases"
