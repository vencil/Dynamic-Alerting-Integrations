#!/usr/bin/env bash
# Summarize a Trivy JSON scan into a fragment file (frag-<name>.txt) for the
# nightly-image-scan `report` job to aggregate. Extracted from the inline
# "Summarize findings" step so the self-built (`scan`) and third-party
# (`scan-thirdparty`) jobs share ONE fail-loud implementation (#902 L1-A).
#
# Usage: summarize_trivy_cve.sh <name> [trivy-json | scan-dir]
#   <name>       label for this image (becomes the fragment key + report table row)
#   [trivy-json] path to the Trivy JSON (default: trivy-<name>.json)
#   [scan-dir]   a directory scan_image_platforms.py wrote (#4657): one Trivy
#                JSON per platform plus scan.json naming them and the waiver
#                register the scan applied. Every platform's report is read;
#                a CVE counts once, with the platform(s) it was found on.
#                scan.json is written last, so its absence (an incomplete
#                scan) aborts. TRIVY_WAIVER_REGISTER must not be set with a
#                directory: the register is the one scan.json names.
#
# Env:   FINDING_SEVERITIES — the Trivy severities that count, comma-separated
#                              (default HIGH,CRITICAL: the image scans' filter).
#                              The dependency report (#5009) passes the list
#                              scan_dep_manifests.py --print-severity prints.
#
# Emits: frag-<name>.txt  — line 1 = "<name>\t<count>" (machine-readable),
#                           rest = human markdown (details block or clean line).
# Also appends the human markdown to $GITHUB_STEP_SUMMARY when that var is set
# (a no-op locally / in tests, where it is unset).
#
# Fail-LOUD: a malformed / schema-drifted Trivy JSON aborts (set -e) instead of
# silently degrading to COUNT=0 ("clean"). That fail-open — reporting "all clear"
# while Trivy is actually broken (schema change / OOM-truncated output) — is the
# exact thing this nightly scan exists to prevent.
set -euo pipefail

NAME="${1:?usage: summarize_trivy_cve.sh <name> [trivy-json | scan-dir]}"
TARGET="${2:-trivy-${NAME}.json}"
SEVERITIES="${FINDING_SEVERITIES:-HIGH,CRITICAL}"
SEV_LABEL="${SEVERITIES//,//}"

# JSONS[i] is one Trivy report, LABELS[i] the platform it is of ("" for a
# single report, which has no platform column).
REGISTER="${TRIVY_WAIVER_REGISTER:-}"
if [ -d "$TARGET" ]; then
  if [ -n "$REGISTER" ]; then
    echo "ERROR: TRIVY_WAIVER_REGISTER is set but ${TARGET}/scan.json names the register the scan applied" >&2
    exit 1
  fi
  MANIFEST="${TARGET}/scan.json"
  jq -e '(.platforms | type == "array" and length > 0)
         and all(.platforms[]; (.platform | type == "string") and (.report | type == "string")
                               and (.report | test("^[a-z0-9-]+\\.json$")))
         and ((.register == null) or (.register | type == "string" and length > 0))' \
    "$MANIFEST" >/dev/null || { echo "ERROR: ${MANIFEST} is missing or not a complete scan" >&2; exit 1; }
  REGISTER="$(jq -r '.register // ""' "$MANIFEST")"
  PAIRS="$(jq -r '.platforms[] | "\(.platform)\t\(.report)"' "$MANIFEST")"
  JSONS=(); LABELS=()
  while IFS=$'\t' read -r plat report; do
    LABELS+=("$plat"); JSONS+=("${TARGET}/${report}")
  done <<< "$PAIRS"
else
  JSONS=("$TARGET"); LABELS=("")
fi
PLATFORMS="$(IFS=,; printf '%s' "${LABELS[*]}" | sed 's/,/, /g')"

# A static-binary image (busybox) has no OS release file and no language
# packages, so Trivy omits `Results` entirely — the same shape as schema drift.
# Only an image the matrix explicitly marks `no_inventory: true` (passed in as
# TRIVY_ALLOW_NO_INVENTORY=true) may take this path, and only when the report is
# otherwise a well-formed Trivy report. It is reported as "no inventory", never
# as clean: Trivy had nothing to check, which is not the same as finding nothing.
# Across platforms it is all or none: one platform with an inventory and one
# without is not a shape this has an answer for, so it aborts.
NO_INV=0
for JSON in "${JSONS[@]}"; do
  jq empty "$JSON"                          # malformed / truncated / missing → abort
  if ! jq -e 'has("Results")' "$JSON" >/dev/null; then
    if [ "${TRIVY_ALLOW_NO_INVENTORY:-}" != "true" ]; then
      echo "ERROR: ${JSON} has no Results key (schema drift?) and ${NAME} is not marked no_inventory" >&2
      exit 1
    fi
    # Well-formed report check: without it, a drifted schema on a no_inventory
    # image would still slip through.
    jq -e 'has("SchemaVersion") and has("ArtifactName") and (.Metadata | type == "object")' "$JSON" >/dev/null
    NO_INV=$((NO_INV + 1))
  fi
done
if [ "$NO_INV" -gt 0 ]; then
  if [ "$NO_INV" -ne "${#JSONS[@]}" ]; then
    echo "ERROR: ${NAME}: ${NO_INV} of ${#JSONS[@]} platform reports have no Results — the platforms disagree" >&2
    exit 1
  fi
  FRAG="frag-${NAME}.txt"
  printf '%s\t%s\n' "$NAME" 0 > "$FRAG"
  printf '⚪ **%s** — no package inventory (Trivy found no OS/language packages to check; static binary image) — NOT a clean result%s\n' \
    "$NAME" "${PLATFORMS:+ (${PLATFORMS})}" >> "$FRAG"
  { tail -n +2 "$FRAG"; echo; } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
  echo "scanned ${NAME}: no package inventory"
  exit 0
fi

# One line per UNIQUE CVE (dedup by VulnerabilityID across all packages and
# platforms). Each report is read by its own $() so a jq runtime error
# propagates (set -e) — NOT a loop inside one $(), whose status is only the
# last command's, nor a process substitution whose failure mapfile ignores.
ALL="[]"
for i in "${!JSONS[@]}"; do
  PART="$(jq -c --arg p "${LABELS[$i]}" --arg sev "$SEVERITIES" '
    ($sev | split(",")) as $counted
    | [
      .Results[]?.Vulnerabilities[]?
      # Defensive: only fixable findings of the counted severities, regardless
      # of the workflow Trivy flags — keeps this script self-consistent with its
      # "fixable <severities>" label if the severity/ignore-unfixed flags ever
      # drift (CodeRabbit #907).
      | select((.Severity as $s | $counted | index($s))
               and ((.FixedVersion // "") != ""))
      | {s: .Severity, id: .VulnerabilityID,
         pkg: "\(.PkgName) \(.InstalledVersion) → \(.FixedVersion // "?")", p: $p}
    ]' "${JSONS[$i]}")"
  # Through stdin, not --argjson: a report's findings can outgrow the kernel's
  # per-argument limit (128 KiB), and jq then cannot start at all (rc 126).
  ALL="$(printf '%s\n%s\n' "$ALL" "$PART" | jq -cs '.[0] + .[1]')"
done
RAW="$(jq -r --argjson n "${#JSONS[@]}" '
  group_by(.id)[]
  | (map(.p) | unique) as $ps
  # A severity the platforms disagree on is reported at its highest: a CVE
  # CRITICAL on one platform is not shown as HIGH because another came first.
  | (["UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL"]) as $rank
  | (max_by(.s as $x | $rank | index($x)) | .s) as $s
  | "\($s)|\(.[0].id)|\(.[0].pkg)|\(if ($ps | length) == $n then "all" else ($ps | join(", ")) end)"
' <<< "$ALL")"
if [ -n "$RAW" ]; then mapfile -t LINES <<< "$RAW"; else LINES=(); fi
COUNT="${#LINES[@]}"

FRAG="frag-${NAME}.txt"
# Line 1 = machine-readable "name<TAB>count"; the rest = human markdown.
printf '%s\t%s\n' "$NAME" "$COUNT" > "$FRAG"
if [ "$COUNT" -gt 0 ]; then
  {
    printf '<details><summary><b>%s</b> — %s fixable %s%s</summary>\n\n' \
      "$NAME" "$COUNT" "$SEV_LABEL" "${PLATFORMS:+ (scanned ${PLATFORMS})}"
    if [ -n "$PLATFORMS" ]; then
      printf '| Severity | CVE | Package (installed → fixed) | Platforms |\n|---|---|---|---|\n'
    else
      printf '| Severity | CVE | Package (installed → fixed) |\n|---|---|---|\n'
    fi
    for l in "${LINES[@]}"; do
      IFS='|' read -r sev cve pkg plats <<< "$l"
      if [ -n "$PLATFORMS" ]; then
        printf '| %s | %s | %s | %s |\n' "$sev" "$cve" "$pkg" "$plats"
      else
        printf '| %s | %s | %s |\n' "$sev" "$cve" "$pkg"
      fi
    done
    printf '\n</details>\n'
  } >> "$FRAG"
else
  printf '✅ **%s** — clean (0 fixable %s)%s\n' "$NAME" "$SEV_LABEL" "${PLATFORMS:+ on ${PLATFORMS}}" >> "$FRAG"
fi

# A waiver register hides its entries from the JSON above, so without this line
# a waived finding would vanish from the report. REGISTER is, for a scan
# directory, the register scan.json says the scan applied; for a single report,
# TRIVY_WAIVER_REGISTER, the same expression the Trivy step passed as
# `trivyignores:` (the drift guard pins the two equal). Empty means this image
# has no register. Counted from the
# register itself, the one source, and fail-loud if it is named but unreadable.
# One `expired_at:` per entry (the drift guard requires it, and checks that this
# count equals a YAML parse of every register). An entry past its date is no
# longer waived — Trivy reports it again above — so it is counted apart.
if [ -n "$REGISTER" ]; then
  [ -f "$REGISTER" ] || { echo "ERROR: waiver register ${REGISTER} not found" >&2; exit 1; }
  TODAY="${WAIVER_TODAY:-$(date -u +%F)}"
  DATES="$(grep -E '^[[:space:]]+expired_at:' "$REGISTER" | awk '{print $2}' | tr -d "\"'" || true)"
  # `vulnerabilities: []`, in that spelling, is a register that waives nothing.
  # Any other register without a date is one this grep cannot read.
  if [ -z "$DATES" ] && ! grep -qxE 'vulnerabilities: \[\]' "$REGISTER"; then
    echo "ERROR: waiver register ${REGISTER} has no entries" >&2
    exit 1
  fi
  ACTIVE="$(printf '%s\n' "$DATES" | awk -v t="$TODAY" '$1 >= t' | sort)"
  EXPIRED="$(printf '%s\n' "$DATES" | awk -v t="$TODAY" '$1 < t' | grep -c . || true)"
  if [ -n "$ACTIVE" ]; then
    # First line by expansion, not `| head -n 1` (#4889): under pipefail that
    # pipe can lose a race and end in SIGPIPE.
    printf '🔕 **%s** — %s CVE ID(s) waived by `%s`, earliest expiry %s (not counted above; the register states the evidence per ID)\n' \
      "$NAME" "$(printf '%s\n' "$ACTIVE" | grep -c .)" "$REGISTER" "${ACTIVE%%$'\n'*}" >> "$FRAG"
  fi
  if [ "$EXPIRED" -gt 0 ]; then
    printf '⏰ **%s** — %s waiver entr(y/ies) in `%s` past expired_at: no longer waived, re-validate or remove them\n' \
      "$NAME" "$EXPIRED" "$REGISTER" >> "$FRAG"
  fi
fi

# Mirror into the job's Step Summary too (no-op when GITHUB_STEP_SUMMARY unset).
{ tail -n +2 "$FRAG"; echo; } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
echo "scanned ${NAME}: ${COUNT} fixable ${SEV_LABEL}"
