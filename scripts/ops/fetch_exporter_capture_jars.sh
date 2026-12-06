#!/usr/bin/env bash
# Bring a pack's vendored jars in line with the registry (#4508):
#   fetch_exporter_capture_jars.sh [<pack>…]   (no pack: every pack --list names)
#
# A registry `jars:` entry (rule-packs/threshold-registry.yaml) is a Maven
# coordinate and a sha256; the jar itself lives in the repo, at
# scripts/ops/exporter_capture/<pack>/jars/<sha256>.jar, and
# exporter_capture_runtime.sh reads it only from there — CI never downloads a
# jar. Run this after changing a `jars:` entry, then commit the directory:
# it downloads each jar the directory lacks from Maven Central, keeps it only
# when its sha256 is the registry's, and removes every file the registry no
# longer names. A 429 from Central is a local retry, never a red check.
# tests/ops/test_exporter_capture_runtime_wiring.py holds the directory to the
# registry, both ways.
#
# Needs: curl, sha256sum, python3 with pyyaml + jsonschema.
# Exit: 0 the directories match the registry / 2 could not (a download that
# failed, a jar whose sha256 is not the registry's, a file it cannot write,
# replace or remove — each by name).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PY=${PYTHON:-python3}
CHECK="$ROOT/scripts/tools/lint/check_exporter_capture.py"
CENTRAL=https://repo1.maven.org/maven2

cannot() {
  echo "fetch_exporter_capture_jars: $*" >&2
  exit 2
}

if [[ $# -eq 0 ]]; then
  # Not `mapfile < <(…) || …`: a process substitution's exit code is lost, so
  # a --list that fails would leave no pack and an rc 0 that reads "in line".
  list=$("$PY" "$CHECK" --list) || cannot "cannot list the packs"
  mapfile -t packs <<<"$list"
  [[ -n "${packs[*]}" ]] || cannot "--list named no pack"
else
  packs=("$@")
fi
tmp=$(mktemp -d) || cannot "cannot create a temporary directory"
# || true: under set -e a cleanup that fails would replace the exit code
# (an rc 2 run would end 1, outside the contract — #4610).
trap 'rm -rf "$tmp" || true' EXIT
# Every name in a jars/ directory, dotfiles included (`.[!.]*` misses `..x`),
# and none when it is empty.
shopt -s dotglob nullglob

for pack in "${packs[@]}"; do
  plan=$("$PY" "$CHECK" --plan "$pack") || cannot "cannot read the exporters: entry of $pack"
  dir="$ROOT/scripts/ops/exporter_capture/$pack/jars"
  keep=" "
  while read -r word coords sha; do
    [[ "$word" == jar ]] || continue
    keep+="$sha.jar "
    file="$dir/$sha.jar"
    [[ -f "$file" && "$(sha256sum "$file" | cut -d' ' -f1)" == "$sha" ]] && continue
    IFS=: read -r group artifact version <<<"$coords"
    url="$CENTRAL/${group//.//}/$artifact/$version/$artifact-$version.jar"
    # A file it cannot write is "could not" by name, not 5 downloads read as
    # Central not serving the jar (#4610).
    : > "$tmp/jar" || cannot "cannot write the download of $coords"
    got=
    for n in 1 2 3 4 5; do
      curl -fsSL --max-time 60 -o "$tmp/jar" "$url" && { got=1; break; }
      [[ $n -lt 5 ]] && sleep $((n * 10))
    done
    [[ -n "$got" ]] || cannot "could not download $coords from $url"
    [[ "$(sha256sum "$tmp/jar" | cut -d' ' -f1)" == "$sha" ]] \
      || cannot "$coords from $url is not the registry's (sha256 differs)"
    chmod 644 "$tmp/jar" || cannot "cannot make the download of $coords readable"
    mkdir -p "$dir" || cannot "cannot create ${dir#"$ROOT/"}"
    # Something that is not the jar in its place (a directory): mv would move
    # the download into it and the run would end 0 with no jar (#4610).
    if [[ -e "$file" || -L "$file" ]]; then
      rm -rf "$file" || cannot "cannot replace ${file#"$ROOT/"}"
    fi
    mv "$tmp/jar" "$file" || cannot "cannot write ${file#"$ROOT/"}"
    echo "fetched $coords -> ${file#"$ROOT/"}"
  done <<<"$plan"
  if [[ -d "$dir" ]]; then
    for f in "$dir"/*; do
      [[ "$keep" != *" ${f##*/} "* ]] || continue
      rm -rf "$f" || cannot "cannot remove ${f#"$ROOT/"}"
      echo "removed ${f#"$ROOT/"} (the registry no longer names it)"
    done
    rmdir "$dir" 2>/dev/null || true
  fi
done
