#!/usr/bin/env bash
# Bring scripts/ops/exporter_capture/jars/ in line with the registry (#4508):
#   fetch_exporter_capture_jars.sh        (make exporter-capture-jars)
#
# The jars a capture runs with (the `jars:` of an `exporters:` entry in
# rule-packs/threshold-registry.yaml) are committed, one file per jar, named
# <sha256>.jar after its content, so CI never downloads one: Maven Central
# rate-limits a runner's shared egress, and a required check must not turn red
# for a third party's traffic. This is the one step that downloads them, run
# by a developer whose registry change names a jar the directory lacks.
#
# Every jar a pack names that the directory lacks is downloaded from Maven
# Central and kept only when its sha256 is the registry's; a file the
# registry no longer names is removed. A complete directory is left as it is
# and nothing is downloaded. tests/ops/test_exporter_capture_runtime_wiring.py
# holds the directory to the registry, file for file.
#
# Needs: curl, sha256sum, python3 with pyyaml + jsonschema; da-read and
# da-crdecode for reading the rule pack (scripts/ops/with_da_binaries.sh).
# Exit: 0 ok / 2 could not (a download that fails, or that is not the
# registry's jar — by its coordinates, nothing written for it; a file it
# cannot write, replace or remove — by its name).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PY=${PYTHON:-python3}
CHECK="$ROOT/scripts/tools/lint/check_exporter_capture.py"
DIR="$ROOT/scripts/ops/exporter_capture/jars"
CENTRAL="https://repo1.maven.org/maven2"

cannot() {
  echo "fetch_exporter_capture_jars: $*" >&2
  exit 2
}

[[ $# -eq 0 ]] || { echo "usage: fetch_exporter_capture_jars.sh" >&2; exit 2; }

packs=$("$PY" "$CHECK" --list) || cannot "cannot list the packs with exporters:"
want=()
coords_of=()
declare -A named=()
for pack in $packs; do
  plan=$("$PY" "$CHECK" --plan "$pack") || cannot "cannot read the exporters: entry of $pack"
  while read -r word coords sha; do
    [[ "$word" == jar ]] || continue
    want+=("$sha")
    coords_of+=("$coords")
    named["$sha.jar"]=1
  done <<<"$plan"
done

mkdir -p "$DIR" || cannot "cannot create ${DIR#"$ROOT/"}"
# A download lands in the directory (one filesystem, so mv is a rename)
# under a name no registry jar has, made only for a jar that is fetched and
# gone once it is moved into place: a run that ends 0 leaves none. One a
# killed run leaves (SIGKILL skips the trap) is not the registry's, so the
# next run removes it below. || true: under set -e a cleanup that fails would
# replace the exit code (it runs only on a run that is already 2).
tmp=
trap '[[ -z "$tmp" ]] || rm -f "$tmp" 2>/dev/null || true' EXIT
fetched=0
for i in "${!want[@]}"; do
  sha=${want[$i]} coords=${coords_of[$i]}
  file="$DIR/$sha.jar"
  [[ -f "$file" && "$(sha256sum "$file" | cut -d' ' -f1)" == "$sha" ]] && continue
  IFS=: read -r group artifact version <<<"$coords"
  url="$CENTRAL/${group//.//}/$artifact/$version/$artifact-$version.jar"
  tmp=$(mktemp "$DIR/.download.XXXXXX") || cannot "cannot write in ${DIR#"$ROOT/"}"
  ok=
  for n in 1 2 3; do
    curl -fsSL --max-time 60 -o "$tmp" "$url" && { ok=1; break; }
    [[ $n -lt 3 ]] && sleep $((n * 10))
  done
  [[ -n "$ok" ]] || cannot "could not download $coords from $CENTRAL"
  [[ "$(sha256sum "$tmp" | cut -d' ' -f1)" == "$sha" ]] \
    || cannot "$coords from $CENTRAL is not the registry's (sha256 differs)"
  chmod 644 "$tmp" || cannot "cannot make the download of $coords readable"
  # Something that is not a file in its place (a directory): mv would move
  # the download into it.
  if [[ -e "$file" || -L "$file" ]]; then
    rm -rf "$file" || cannot "cannot replace ${file#"$ROOT/"}"
  fi
  mv "$tmp" "$file" || cannot "cannot write ${file#"$ROOT/"}"
  tmp=
  echo "fetched $coords -> ${file#"$ROOT/"}"
  fetched=$((fetched + 1))
done

removed=0
shopt -s dotglob nullglob   # .DS_Store and the like are not the registry's either
for f in "$DIR"/*; do
  name=${f##*/}
  if [[ -z "${named[$name]:-}" ]]; then
    rm -rf "$f" || cannot "cannot remove ${f#"$ROOT/"}"
    echo "removed ${f#"$ROOT/"} (no registry jars: entry names it)"
    removed=$((removed + 1))
  fi
done
echo "exporter capture jars: $(printf '%s\n' "${want[@]}" | sort -u | grep -c .) named, $fetched fetched, $removed removed"
