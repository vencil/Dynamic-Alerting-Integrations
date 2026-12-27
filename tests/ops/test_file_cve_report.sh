#!/usr/bin/env bash
# Offline unit test for scripts/ops/file_cve_report.sh (#902 L1-A.1).
# Uses DRY_RUN=1 so the gh create/edit/close actions are echoed, not run —
# a schedule-only workflow can't exercise this in PR CI. Requires bash 4.
#
#   bash tests/ops/test_file_cve_report.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$HERE/../../scripts/ops/file_cve_report.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

# Helper: write a fragment as the summarizer would (line1 = name<TAB>count).
mkfrag() { # <dir> <name> <count>
  printf '%s\t%s\n' "$2" "$3" > "$1/frag-$2.txt"
  if [ "$3" -gt 0 ]; then echo "<details>... $3 ...</details>" >> "$1/frag-$2.txt"
  else echo "clean" >> "$1/frag-$2.txt"; fi
}

# --- Case 1: CVEs present, all scanned → file (create path under DRY_RUN) ---
d1="$WORK/d1"; mkdir -p "$d1"; mkfrag "$d1" alpha 3; mkfrag "$d1" beta 0
sum1="$WORK/sum1"; : > "$sum1"
out1="$(GITHUB_STEP_SUMMARY="$sum1" DO_FILE=true DRY_RUN=1 REPO=o/r RUN_URL=http://run \
  bash "$SCRIPT" "$d1" nightly-cve "Self-built CVEs" 2 "self-built component" "Release gate note." 2>&1)"
echo "$out1" | grep -q "filing new nightly-cve" || fail "case1 expected create path; got: $out1"
echo "$out1" | grep -q "DRY_RUN gh issue create" || fail "case1 expected DRY_RUN create"
grep -q "across 2/2 self-built component images: \*\*3\*\*" "$sum1" || fail "case1 summary total wrong: $(cat "$sum1")"
echo "ok: case1 (CVEs present → create, total=3)"

# --- Case 2: all clean, all scanned → no issue (no create) ---
d2="$WORK/d2"; mkdir -p "$d2"; mkfrag "$d2" alpha 0; mkfrag "$d2" beta 0
out2="$(GITHUB_STEP_SUMMARY=/dev/null DO_FILE=true DRY_RUN=1 REPO=o/r RUN_URL=http://run \
  bash "$SCRIPT" "$d2" nightly-cve "T" 2 "self-built component" 2>&1)"
echo "$out2" | grep -q "all clean, no open issue" || fail "case2 expected clean path; got: $out2"
echo "$out2" | grep -q "DRY_RUN gh issue create" && fail "case2 must NOT create"
echo "ok: case2 (all clean → no issue)"

# --- Case 3: missing frag (present < expected) → degraded + file ---
d3="$WORK/d3"; mkdir -p "$d3"; mkfrag "$d3" alpha 0   # 1 present, expected 3
out3="$(GITHUB_STEP_SUMMARY=/dev/null DO_FILE=true DRY_RUN=1 REPO=o/r RUN_URL=http://run \
  bash "$SCRIPT" "$d3" nightly-cve-thirdparty "TP" 3 "third-party upstream image" 2>&1)"
echo "$out3" | grep -q "filing new nightly-cve-thirdparty" || fail "case3 expected file (missing→problem); got: $out3"
echo "$out3" | grep -q "Scan degraded" || fail "case3 expected degraded note in body"
echo "ok: case3 (missing → degraded + file)"

# --- Case 4: DO_FILE unset → summary-only, no gh at all ---
d4="$WORK/d4"; mkdir -p "$d4"; mkfrag "$d4" alpha 5
out4="$(GITHUB_STEP_SUMMARY=/dev/null DRY_RUN=1 REPO=o/r \
  bash "$SCRIPT" "$d4" nightly-cve "T" 1 "self-built component" 2>&1)"
echo "$out4" | grep -q "summary-only" || fail "case4 expected summary-only; got: $out4"
echo "$out4" | grep -q "DRY_RUN gh" && fail "case4 must not touch gh"
echo "ok: case4 (DO_FILE unset → summary-only)"

# ── Delta-notification cases (the reshaped alerting model) ────────────────────
# An always-open issue that comments every night gets muted; one that never
# comments is not an alert. The rule under test: comment ONLY when the posture
# worsens, and comment when the baseline is unreadable (fail OPEN).
# DRY_RUN_ISSUE_NUM / DRY_RUN_PREV_BODY are the offline seams for "issue exists".

# Helper: fragment carrying REAL CVE ids so the token set is exercised.
mkfrag_cve() { # <dir> <name> <cve...>
  local d="$1" n="$2"; shift 2
  printf '%s\t%s\n' "$n" "$#" > "$d/frag-$n.txt"
  for c in "$@"; do printf '| HIGH | %s | pkg 1.0 → 1.1 |\n' "$c" >> "$d/frag-$n.txt"; done
}
# Helper: an issue body carrying the state marker the script writes back.
mkbody() { # <file> <missing> <tokens...>
  local f="$1" m="$2"; shift 2
  printf 'previous body\n\n<!-- cve-state: missing=%s tokens=[%s] -->\n' "$m" "$*" > "$f"
}

run_delta() { # <dir> <prev_body_or_-> ; echoes script output
  local d="$1" prev="$2"
  DRY_RUN_ISSUE_NUM=42 DRY_RUN_PREV_BODY="$prev" \
  GITHUB_STEP_SUMMARY=/dev/null DO_FILE=true DRY_RUN=1 REPO=o/r RUN_URL=http://run \
    bash "$SCRIPT" "$d" nightly-cve "T" 1 "self-built component" 2>&1
}

# Only the COMMENT is the notification. Assertions about what the user is told
# must read this slice, not the whole output — the refreshed BODY legitimately
# restates every known CVE, so a whole-output grep would pass on findings that
# were never actually announced.
# The body edit may follow the comment (#5024), so the slice ends there.
comment_of() { awk '/DRY_RUN gh issue edit/{p=0} /DRY_RUN gh issue comment/{p=1} p'; }

# --- Case 5: identical finding set → silent refresh, NO comment ---
d5="$WORK/d5"; mkdir -p "$d5"; mkfrag_cve "$d5" alpha CVE-2026-1111 CVE-2026-2222
b5="$WORK/b5"; mkbody "$b5" 0 "alpha/CVE-2026-1111" "alpha/CVE-2026-2222"
out5="$(run_delta "$d5" "$b5")"
echo "$out5" | grep -q "DRY_RUN gh issue edit" || fail "case5 expected a body refresh; got: $out5"
echo "$out5" | grep -q "DRY_RUN gh issue comment" && fail "case5 must NOT comment (nothing worsened)"
echo "$out5" | grep -q "no new findings" || fail "case5 expected the silent-refresh message; got: $out5"
echo "ok: case5 (same findings → silent refresh, no notification)"

# --- Case 6: one NEW CVE → comment naming it ---
d6="$WORK/d6"; mkdir -p "$d6"; mkfrag_cve "$d6" alpha CVE-2026-1111 CVE-2026-9999
b6="$WORK/b6"; mkbody "$b6" 0 "alpha/CVE-2026-1111"
out6="$(run_delta "$d6" "$b6")"
echo "$out6" | grep -q "DRY_RUN gh issue comment" || fail "case6 expected a comment; got: $out6"
cmt6="$(echo "$out6" | comment_of)"
echo "$cmt6" | grep -q "alpha/CVE-2026-9999" || fail "case6 comment must name the new CVE; got: $cmt6"
echo "$cmt6" | grep -q "alpha/CVE-2026-1111" && fail "case6 comment must not re-report the known CVE; got: $cmt6"
echo "ok: case6 (new CVE → comment naming only the new one)"

# --- Case 7: same CVE, but now in a SECOND image → comment ---
# Image-scoped tokens exist for exactly this: a bare CVE-id set would call this
# "already known" and stay silent while the blast radius grew.
d7="$WORK/d7"; mkdir -p "$d7"; mkfrag_cve "$d7" alpha CVE-2026-1111; mkfrag_cve "$d7" beta CVE-2026-1111
b7="$WORK/b7"; mkbody "$b7" 0 "alpha/CVE-2026-1111"
out7="$(run_delta "$d7" "$b7")"
echo "$out7" | comment_of | grep -q "beta/CVE-2026-1111" \
  || fail "case7 expected the second image flagged in the comment; got: $out7"
echo "ok: case7 (same CVE spreading to another image → comment)"

# --- Case 8: body with NO state marker → fail OPEN (comment) ---
d8="$WORK/d8"; mkdir -p "$d8"; mkfrag_cve "$d8" alpha CVE-2026-1111
b8="$WORK/b8"; printf 'a human rewrote this body and dropped the marker\n' > "$b8"
out8="$(run_delta "$d8" "$b8")"
echo "$out8" | grep -q "DRY_RUN gh issue comment" || fail "case8 must fail OPEN and comment; got: $out8"
echo "$out8" | grep -q "No readable previous snapshot" || fail "case8 expected the fail-open note; got: $out8"
echo "ok: case8 (unreadable baseline → notify, fail open)"

# --- Case 9: findings unchanged but MORE images failed to scan → comment ---
d9="$WORK/d9"; mkdir -p "$d9"; mkfrag_cve "$d9" alpha CVE-2026-1111   # 1 present, expected 3
b9="$WORK/b9"; mkbody "$b9" 0 "alpha/CVE-2026-1111"
out9="$(DRY_RUN_ISSUE_NUM=42 DRY_RUN_PREV_BODY="$b9" GITHUB_STEP_SUMMARY=/dev/null \
  DO_FILE=true DRY_RUN=1 REPO=o/r RUN_URL=http://run \
  bash "$SCRIPT" "$d9" nightly-cve "T" 3 "self-built component" 2>&1)"
echo "$out9" | grep -q "DRY_RUN gh issue comment" || fail "case9 expected a comment; got: $out9"
echo "$out9" | grep -q "Images failing to scan: 0 → 2" || fail "case9 expected the scan-coverage delta; got: $out9"
echo "ok: case9 (coverage regression → comment even with no new CVE)"

# --- Case 10: the live count reaches the issue TITLE (passive visibility) ---
echo "$out6" | grep -q 'issue edit 42 --repo o/r --title T — 2 fixable' \
  || fail "case10 expected the count in the edited title; got: $out6"
echo "ok: case10 (title carries the live count)"

# ── Message-truth cases (#1246 follow-up) ─────────────────────────────────────
# The notification's WORDING must be true for every combination of (coverage
# direction) x (total direction) x (new ids present) x (baseline readable).
# The 2026-07-27 run proved the cost of getting this wrong: the bucket fell
# 120 -> 62 and the alert announced a worsening, because a renamed image mints
# ids the previous snapshot never had.

# Body carrying the CURRENT marker format (with the stored total).
mkbody_t() { # <file> <missing> <total> <tokens...>
  local f="$1" m="$2" t="$3"; shift 3
  printf 'previous body\n\n<!-- cve-state: missing=%s total=%s tokens=[%s] -->\n' "$m" "$t" "$*" > "$f"
}
# run_delta with a caller-chosen EXPECTED so coverage changes can be exercised.
run_exp() { # <dir> <prev_body> <expected>
  DRY_RUN_ISSUE_NUM=42 DRY_RUN_PREV_BODY="$2" GITHUB_STEP_SUMMARY=/dev/null \
  DO_FILE=true DRY_RUN=1 REPO=o/r RUN_URL=http://run \
    bash "$SCRIPT" "$1" nightly-cve "T" "$3" "self-built component" 2>&1
}
# The `issue edit` argv up to --body: lets a test assert the TITLE specifically
# rather than matching text that the refreshed BODY also happens to contain.
edit_title_of() { sed -n 's/.*DRY_RUN gh issue edit [0-9]* --repo [^ ]* --title \(.*\) --body.*/\1/p'; }

# --- Case 11: coverage collapsed → must NOT be reported as an improvement ---
# An unscanned image contributes zero findings, so the total falls BECAUSE the
# scan broke. Calling that "not an aggregate regression" turns a degradation
# alert into an all-clear — the worst failure this path can have.
d11="$WORK/d11"; mkdir -p "$d11"          # zero fragments: every image failed
b11="$WORK/b11"; mkbody_t "$b11" 0 3 "a/CVE-2026-0001 a/CVE-2026-0002 b/CVE-2026-0003"
cmt11="$(run_exp "$d11" "$b11" 3 | comment_of)"
echo "$cmt11" | grep -q "SCAN COVERAGE REGRESSED" || fail "case11 must lead with the coverage regression; got: $cmt11"
echo "$cmt11" | grep -q "Not an aggregate regression" && fail "case11 must NOT call a coverage collapse an improvement; got: $cmt11"
echo "$cmt11" | grep -q "New finding id" && fail "case11 must not claim new ids when there are none; got: $cmt11"
echo "ok: case11 (coverage collapse → regression wording, no false all-clear)"

# --- Case 12: total DOWN with a new id (the rename shape) → informational ---
d12="$WORK/d12"; mkdir -p "$d12"; mkfrag_cve "$d12" newname CVE-2026-1111
b12="$WORK/b12"; mkbody_t "$b12" 0 3 "oldname/CVE-2026-1111 oldname/CVE-2026-2222 oldname/CVE-2026-3333"
cmt12="$(run_exp "$d12" "$b12" 1 | comment_of)"
echo "$cmt12" | grep -q "Posture worsened" && fail "case12 must not call a 3 → 1 drop a worsening; got: $cmt12"
echo "$cmt12" | grep -q "TOTAL went DOWN: 3 → 1" || fail "case12 expected both totals; got: $cmt12"
echo "ok: case12 (total down + new id → informational, both numbers shown)"

# --- Case 13: total UP → still a worsening, now quantified ---
d13="$WORK/d13"; mkdir -p "$d13"; mkfrag_cve "$d13" alpha CVE-2026-1111 CVE-2026-4444
b13="$WORK/b13"; mkbody_t "$b13" 0 1 "alpha/CVE-2026-1111"
cmt13="$(run_exp "$d13" "$b13" 1 | comment_of)"
echo "$cmt13" | grep -q "Posture worsened" || fail "case13 expected a worsening; got: $cmt13"
echo "$cmt13" | grep -q "Total: 1 → 2" || fail "case13 must quantify the rise; got: $cmt13"
echo "ok: case13 (total up → worsened + delta)"

# --- Case 14: total UP but coverage RECOVERED → say so ---
# Findings that were merely invisible now count. Calling that "worsened" with no
# caveat reads as new exposure.
d14="$WORK/d14"; mkdir -p "$d14"; mkfrag_cve "$d14" alpha CVE-2026-1111; mkfrag_cve "$d14" beta CVE-2026-5555
b14="$WORK/b14"; mkbody_t "$b14" 1 1 "alpha/CVE-2026-1111"
cmt14="$(run_exp "$d14" "$b14" 2 | comment_of)"
echo "$cmt14" | grep -q "coverage also recovered" || fail "case14 must flag recovered coverage; got: $cmt14"
echo "ok: case14 (total up via recovered coverage → newly visible, not newly introduced)"

# --- Case 15: total UNCHANGED with different ids → not a worsening ---
d15="$WORK/d15"; mkdir -p "$d15"; mkfrag_cve "$d15" newname CVE-2026-1111
b15="$WORK/b15"; mkbody_t "$b15" 0 1 "oldname/CVE-2026-1111"
cmt15="$(run_exp "$d15" "$b15" 1 | comment_of)"
echo "$cmt15" | grep -q "Posture worsened" && fail "case15 must not call a like-for-like swap a worsening; got: $cmt15"
echo "$cmt15" | grep -q "TOTAL UNCHANGED at 1" || fail "case15 expected the unchanged-total wording; got: $cmt15"
echo "ok: case15 (equal totals, swapped ids → informational)"

# --- Case 16: id set does not account for every finding → withhold arithmetic ---
# `total` counts EVERY Trivy id; tokens only capture CVE-/GHSA- shapes. If a
# finding arrives in another namespace the derived numbers would be wrong, so
# the alert must still fire but must not do arithmetic it cannot stand behind.
d16="$WORK/d16"; mkdir -p "$d16"
printf 'alpha\t2\n| HIGH | CVE-2026-1111 | pkg |\n| HIGH | ALAS2-2026-9999 | pkg |\n' > "$d16/frag-alpha.txt"
b16="$WORK/b16"; mkbody_t "$b16" 0 1 "alpha/CVE-2026-0000"
cmt16="$(run_exp "$d16" "$b16" 1 | comment_of)"
echo "$cmt16" | grep -q "Totals withheld" || fail "case16 expected withheld arithmetic; got: $cmt16"
echo "$cmt16" | grep -q "Total: " && fail "case16 must not emit a before/after it cannot compute; got: $cmt16"
echo "ok: case16 (unaccounted id shape → alert without arithmetic)"

# --- Case 17: all clean → refresh title/body BEFORE closing ---
# #1058 closed still titled "— 5 fixable" over yesterday's table, contradicting
# its own "all clean" comment. Order matters: a title fixed AFTER the close is
# still wrong at the moment the reader clicks the notification.
d17="$WORK/d17"; mkdir -p "$d17"; mkfrag "$d17" alpha 0; mkfrag "$d17" beta 0
b17="$WORK/b17"; mkbody_t "$b17" 0 5 "alpha/CVE-2026-1111"
out17="$(run_exp "$d17" "$b17" 2)"
echo "$out17" | edit_title_of | grep -q "0 fixable" || fail "case17 the EDITED TITLE must carry the live 0; got: $(echo "$out17" | edit_title_of)"
echo "$out17" | grep -q "DRY_RUN gh issue close" || fail "case17 expected the close; got: $out17"
[ "$(echo "$out17" | grep -n 'issue edit' | head -1 | cut -d: -f1)" -lt \
  "$(echo "$out17" | grep -n 'issue close' | head -1 | cut -d: -f1)" ] \
  || fail "case17 must edit BEFORE closing; got: $out17"
echo "$out17" | grep -q "cve-state: missing=0 total=0 tokens=\[\]" \
  || fail "case17 the closed body needs an EMPTY baseline, else a reopen under-notifies; got: $out17"
echo "ok: case17 (all clean → title/body refreshed before close, empty baseline)"

# --- Case 18: pre-#1246 marker (no total=) still compares ---
# mkbody writes the OLD format. The fallback counts ids, which can only
# under-count, so the worst case is under-claiming a rise — never inventing one.
d18="$WORK/d18"; mkdir -p "$d18"; mkfrag_cve "$d18" alpha CVE-2026-1111 CVE-2026-4444
b18="$WORK/b18"; mkbody "$b18" 0 "alpha/CVE-2026-1111"
cmt18="$(run_exp "$d18" "$b18" 1 | comment_of)"
echo "$cmt18" | grep -q "Total: 1 → 2" || fail "case18 old-format marker must still yield a delta; got: $cmt18"
echo "ok: case18 (marker without total= → derived fallback still works)"

# ── Existence verdict: the customer-delivered bucket (#1400) ──────────────────
# A failed pull is ambiguous on its own: an unresolvable tag and an anonymous
# Docker Hub rate limit produce the same missing fragment. The report job now
# feeds the authoritative existence check (check_image_refs_resolve.py --scope
# delivered) in through EXISTENCE_REPORT / EXISTENCE_RC. Replayed as consecutive
# nights, each night's baseline being the marker the previous night would write.
#
# The checker's real per-ref line shapes (see its main()):
#   "  ok       <ref>" / "  FAIL     <ref>  (reason)" / "  NO-ANSWER <ref>  (reason)"
# Its exit codes under _lib_exitcodes.run: 0 all resolve / 1 some FAIL (also a
# failed top-level import) / 2 some NO-ANSWER (also a refusal or a crash).
mkexist() { # <file> <line...>
  local f="$1"; shift
  { echo "Resolving 3 concrete image ref(s) [scope=delivered] via the registry v2 API..."
    printf '%s\n' "$@"; } > "$f"
}
# The marker an existence-mode night writes (it carries unresolved=).
mkbody_y() { # <file> <missing> <total> <unresolved> <tokens...>
  local f="$1" m="$2" t="$3" y="$4"; shift 4
  printf 'previous body\n\n<!-- cve-state: missing=%s total=%s unresolved=%s tokens=[%s] -->\n' \
    "$m" "$t" "$y" "$*" > "$f"
}
run_dl() { # <frags_dir> <prev_body> <existence_file> <existence_rc>
  DRY_RUN_ISSUE_NUM=77 DRY_RUN_PREV_BODY="$2" EXISTENCE_REPORT="$3" EXISTENCE_RC="$4" \
  GITHUB_STEP_SUMMARY=/dev/null DO_FILE=true DRY_RUN=1 REPO=o/r RUN_URL=http://run \
    bash "$SCRIPT" "$1" nightly-cve-delivered "DL" 3 "customer-delivered image" 2>&1
}
# Two of three legs report (kubectl's pull failed), both clean.
ddl="$WORK/ddl"; mkdir -p "$ddl"; mkfrag "$ddl" delivered-helm 0; mkfrag "$ddl" delivered-da-tools 0
ex_yank="$WORK/ex_yank"; mkexist "$ex_yank" \
  "  FAIL     alpine/kubectl:1.37.2  (manifest unknown)" \
  "  ok       alpine/helm:3.22.1" \
  "  ok       ghcr.io/vencil/da-tools:v2.9.0"

# --- Night 1: kubectl does not resolve, first night → comment, ref + reason ---
bn1="$WORK/bn1"; mkbody_t "$bn1" 0 0 ""
outn1="$(run_dl "$ddl" "$bn1" "$ex_yank" 1)"
cmtn1="$(echo "$outn1" | comment_of)"
echo "$cmtn1" | grep -q "1 REF(S) DO NOT RESOLVE" || fail "night1 must announce the unresolvable ref; got: $cmtn1"
echo "$cmtn1" | grep -q "alpine/kubectl:1.37.2 (manifest unknown)" \
  || fail "night1 must name the ref WITH the checker's reason; got: $cmtn1"
echo "$cmtn1" | grep -q "removed upstream, not yet published, renamed, or private" \
  || fail "night1 wording must stay neutral about the cause; got: $cmtn1"
echo "$cmtn1" | grep -q "bump the pin" || fail "night1 third-party lever is bump the pin; got: $cmtn1"
echo "$cmtn1" | grep -qF "(OURS): publish that version" && fail "night1 a third-party ref must not get our publish lever; got: $cmtn1"
echo "$cmtn1" | grep -q "rate limit or a transient" && fail "night1 must not call it a rate limit; got: $cmtn1"
echo "$outn1" | edit_title_of | grep -q "1 unresolvable" \
  || fail "night1 title must carry the count; got: $(echo "$outn1" | edit_title_of)"
echo "$outn1" | edit_title_of | grep -q "removed" && fail "night1 title must not claim a removal"
echo "$outn1" | grep -q "cve-state: missing=1 total=0 unresolved=1 tokens=\[\]" \
  || fail "night1 must record unresolved=1 in the marker; got: $outn1"
echo "ok: night1 (unresolvable ref → comment with ref + reason, neutral wording, title count)"

# --- Night 2: STILL unresolvable, nothing else changed → must STILL be seen ---
# Under the pure delta rule (missing 1 → 1, no new ids) this night was silent:
# it notified once and then never again. That is the #1400 defect.
bn2="$WORK/bn2"; mkbody_y "$bn2" 1 0 1 ""
outn2="$(run_dl "$ddl" "$bn2" "$ex_yank" 1)"
echo "$outn2" | grep -q "DRY_RUN gh issue comment" \
  || fail "night2 an unresolvable ref that persists must notify again; got: $outn2"
cmtn2="$(echo "$outn2" | comment_of)"
echo "$cmtn2" | grep -q "STILL UNRESOLVABLE" || fail "night2 expected the persisting wording; got: $cmtn2"
echo "$cmtn2" | grep -q "SCAN COVERAGE REGRESSED" && fail "night2 coverage did not change, must not claim it did; got: $cmtn2"
echo "$cmtn2" | grep -q "TOTAL UNCHANGED" && fail "night2 must not invent a CVE delta; got: $cmtn2"
echo "ok: night2 (still unresolvable → notified again, no invented delta)"

# --- Release gap: OUR da-tools tag not yet published → publish lever, every night ---
ex_gap="$WORK/ex_gap"; mkexist "$ex_gap" \
  "  ok       alpine/helm:3.22.1" \
  "  ok       alpine/kubectl:1.37.2" \
  "  FAIL     ghcr.io/vencil/da-tools:v3.0.0  (manifest unknown)"
bgap="$WORK/bgap"; mkbody_y "$bgap" 1 0 1 ""
cmtg="$(run_dl "$ddl" "$bgap" "$ex_gap" 1 | comment_of)"
echo "$cmtg" | grep -qF "da-tools:v3.0.0 (OURS): publish that version" \
  || fail "gap our own ref needs the publish-that-version lever; got: $cmtg"
echo "$cmtg" | grep -q "bump the pin" && fail "gap no third-party ref failed, bump-the-pin is wrong advice; got: $cmtg"
echo "ok: release-gap (ghcr.io/vencil ref → publish tools/<tag>, not suppressed)"

# --- Night 3: pull failed but the ref RESOLVES (rate limit) → different wording ---
ex_ok="$WORK/ex_ok"; mkexist "$ex_ok" \
  "  ok       alpine/helm:3.22.1" \
  "  ok       alpine/kubectl:1.37.2" \
  "  ok       ghcr.io/vencil/da-tools:v2.9.0"
bn3="$WORK/bn3"; mkbody_y "$bn3" 0 0 0 ""
outn3="$(run_dl "$ddl" "$bn3" "$ex_ok" 0)"
cmtn3="$(echo "$outn3" | comment_of)"
echo "$cmtn3" | grep -q "SCAN COVERAGE REGRESSED" || fail "night3 still a coverage drop; got: $cmtn3"
echo "$cmtn3" | grep -q "rate limit or a transient error" || fail "night3 expected the rate-limit wording; got: $cmtn3"
echo "$cmtn3" | grep -q "DO NOT RESOLVE\|UNRESOLVABLE" && fail "night3 must NOT be reported as unresolvable; got: $cmtn3"
echo "$outn3" | edit_title_of | grep -q "unresolvable" && fail "night3 title must not claim an unresolvable ref"
# …and a rate limit that merely persists stays on the delta rule: silent.
bn3b="$WORK/bn3b"; mkbody_y "$bn3b" 1 0 0 ""
outn3b="$(run_dl "$ddl" "$bn3b" "$ex_ok" 0)"
echo "$outn3b" | grep -q "DRY_RUN gh issue comment" && fail "night3b a persisting rate limit must stay silent; got: $outn3b"
echo "$outn3b" | grep -q "rate limit or a transient error" || fail "night3b the BODY must still explain the gap; got: $outn3b"
echo "ok: night3 (ref resolves → rate-limit wording, not unresolvable; persisting → silent)"

# --- Night 4: the existence check itself failed → say "cannot tell" ---
# Both exit codes the checker gives without a per-ref verdict: rc 1 (a failed
# top-level import / pip install) and rc 2 (a refusal or a crash under
# _lib_exitcodes.run). Reading either code alone would invent a verdict.
ex_broken="$WORK/ex_broken"
printf 'Traceback (most recent call last):\nModuleNotFoundError: No module named %s\n' "'yaml'" > "$ex_broken"
for rc4 in 1 2; do
  outn4="$(run_dl "$ddl" "$bn3" "$ex_broken" "$rc4")"
  cmtn4="$(echo "$outn4" | comment_of)"
  echo "$cmtn4" | grep -q "Existence NOT determined" || fail "night4 rc=$rc4 must say existence is undetermined; got: $cmtn4"
  echo "$cmtn4" | grep -q "Existence NOT determined for" && fail "night4 rc=$rc4 is not a per-ref partial; got: $cmtn4"
  echo "$cmtn4" | grep -q "DO NOT RESOLVE\|UNRESOLVABLE" && fail "night4 rc=$rc4 must not read a broken check as unresolvable; got: $cmtn4"
  echo "$cmtn4" | grep -q "rate limit or a transient" && fail "night4 rc=$rc4 must not read a broken check as present; got: $cmtn4"
  echo "$outn4" | edit_title_of | grep -q "existence unknown" \
    || fail "night4 rc=$rc4 title must flag the unknown; got: $(echo "$outn4" | edit_title_of)"
done
# The step did not run at all (EXISTENCE_RC empty) is the same verdict.
outn4b="$(run_dl "$ddl" "$bn3" "$WORK/does-not-exist" "")"
echo "$outn4b" | comment_of | grep -q "Existence NOT determined" \
  || fail "night4b an existence step that never ran must read as undetermined; got: $outn4b"
echo "ok: night4 (check failed rc 1 / rc 2 / did not run → undetermined, never present or absent)"

# --- Refusal: rc 2 with NO per-ref line at all (empty pin table) → undetermined ---
ex_refused="$WORK/ex_refused"
printf 'check_image_refs_resolve: the customer-delivered pin table in x is missing or EMPTY\n' > "$ex_refused"
cmtr="$(run_dl "$ddl" "$bn3" "$ex_refused" 2 | comment_of)"
echo "$cmtr" | grep -q "Existence NOT determined" || fail "refusal rc 2 must read as undetermined; got: $cmtr"
echo "$cmtr" | grep -q "Existence NOT determined for" && fail "refusal rc 2 is not a partial verdict; got: $cmtr"
echo "ok: refusal (rc 2, no per-ref line → undetermined, not partial)"

# --- Inconsistent: a FAIL line but an exit code that does not explain it ---
# rc 0 cannot coexist with a FAIL; rc 2 without NO-ANSWER is a crash mid-run.
# Lines we cannot reconcile are not evidence: no unresolvable claim anywhere.
for rcx in 0 2; do
  outx="$(run_dl "$ddl" "$bn3" "$ex_yank" "$rcx")"
  echo "$outx" | edit_title_of | grep -q "unresolvable\|removed" \
    && fail "inconsistent rc=$rcx title must not claim an unresolvable ref; got: $(echo "$outx" | edit_title_of)"
  echo "$outx" | comment_of | grep -q "Existence NOT determined" \
    || fail "inconsistent rc=$rcx must read as undetermined; got: $outx"
done
echo "ok: inconsistent (FAIL line + rc 0 / rc 2 → undetermined, no unresolvable claim)"

# --- Undetermined with every leg scanned: no "0 unscanned leg(s)" sentence ---
dfull="$WORK/dfull"; mkdir -p "$dfull"
mkfrag_cve "$dfull" delivered-helm CVE-2026-7777; mkfrag "$dfull" delivered-kubectl 0; mkfrag "$dfull" delivered-da-tools 0
outf="$(run_dl "$dfull" "$bn3" "$ex_broken" 2)"
echo "$outf" | grep -q "Existence NOT determined" || fail "full-scan undetermined must still say so; got: $outf"
echo "$outf" | grep -q "0 unscanned leg" && fail "full-scan undetermined must not talk about 0 unscanned legs; got: $outf"
echo "ok: undetermined-full (missing=0 → only says the check reached no verdict)"

# --- Partial: one ref got NO answer → only that ref is undetermined ---
ex_part="$WORK/ex_part"; mkexist "$ex_part" \
  "  ok       alpine/helm:3.22.1" \
  "  NO-ANSWER alpine/kubectl:1.37.2  (HTTP 429)" \
  "  ok       ghcr.io/vencil/da-tools:v2.9.0"
cmtp="$(run_dl "$ddl" "$bn3" "$ex_part" 2 | comment_of)"
echo "$cmtp" | grep -q "Existence NOT determined for 1 ref(s)" || fail "partial expected per-ref undetermined; got: $cmtp"
echo "$cmtp" | grep -q "DO NOT RESOLVE\|UNRESOLVABLE" && fail "partial: no answer is not unresolvable; got: $cmtp"
echo "ok: partial (NO-ANSWER ref → undetermined for that ref only)"

# --- Opt-in: without EXISTENCE_REPORT the other buckets' marker is unchanged ---
echo "$out17" | grep -q "unresolved=" && fail "a bucket without EXISTENCE_REPORT must not grow an unresolved= field"
echo "ok: opt-in (no EXISTENCE_REPORT → marker and wording as before)"

# ── A comment that fails is delivered by the next run (#5024) ─────────────────
# DRY_RUN cannot express a failing call, so this drives the real path against a
# stub `gh` whose issue body persists between runs, as GitHub's does.
stub="$WORK/stub"; mkdir -p "$stub/bin"
cat > "$stub/bin/gh" <<'STUB'
#!/usr/bin/env bash
case "$1 $2" in
  "issue list") echo 42 ;;
  "issue view") cat "$STUB_DIR/body" ;;
  "issue edit"|"issue comment")
    verb="$2"; body=""
    while [ $# -gt 0 ]; do [ "$1" = "--body" ] && body="$2"; shift; done
    if [ "$verb" = comment ]; then
      [ "${STUB_COMMENT_FAILS:-0}" = 1 ] && { echo "HTTP 502" >&2; exit 1; }
      printf '%s\n' "$body" >> "$STUB_DIR/comments"
    else
      printf '%s\n' "$body" > "$STUB_DIR/body"
    fi ;;
esac
STUB
chmod +x "$stub/bin/gh"
run_stub() { # <frags_dir> <comment_fails 0|1>
  PATH="$stub/bin:$PATH" STUB_DIR="$stub" STUB_COMMENT_FAILS="$2" GITHUB_STEP_SUMMARY=/dev/null \
  DO_FILE=true REPO=o/r RUN_URL=http://run \
    bash "$SCRIPT" "$1" nightly-cve "T" 1 "self-built component" >"$stub/out" 2>&1
}
for baseline in marker none; do
  if [ "$baseline" = marker ]; then mkbody_t "$stub/body" 0 1 "alpha/CVE-2026-1111"
  else echo "a body without a marker" > "$stub/body"; fi
  : > "$stub/comments"
  run_stub "$d6" 1 && fail "undelivered/$baseline: a failed comment must turn the run red; got: $(cat "$stub/out")"
  [ -s "$stub/comments" ] && fail "undelivered/$baseline: the stub must have refused the comment"
  grep -q "CVE-2026-9999" "$stub/body" || fail "undelivered/$baseline: the body must still be refreshed; got: $(cat "$stub/body")"
  run_stub "$d6" 0 || fail "undelivered/$baseline: the retry must be green; got: $(cat "$stub/out")"
  grep -q "alpha/CVE-2026-9999" "$stub/comments" \
    || fail "undelivered/$baseline: the retry must deliver the lost notification; got: $(cat "$stub/out")"
  # With a readable baseline the retry reports the same delta, not everything as new.
  [ "$baseline" = marker ] && grep -q "alpha/CVE-2026-1111\|without a comparable baseline" "$stub/comments" \
    && fail "undelivered/marker: the previous marker must survive the failed comment; got: $(cat "$stub/comments")"
  : > "$stub/comments"
  run_stub "$d6" 0 || fail "undelivered/$baseline: the third run must be green; got: $(cat "$stub/out")"
  [ -s "$stub/comments" ] && fail "undelivered/$baseline: once delivered it must stay silent; got: $(cat "$stub/comments")"
  echo "ok: undelivered/$baseline (failed comment → red, body refreshed, next run notifies, then silent)"
done

echo "PASS: all file_cve_report.sh cases"
