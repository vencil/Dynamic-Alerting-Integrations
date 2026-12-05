#!/usr/bin/env bash
# vendor_download.sh — Download CDN dependencies for offline/air-gapped usage
# Usage: ./scripts/tools/vendor_download.sh [--check | --print-urls]
#   --check       report which vendor files are present and match their pinned
#                 sha256; download nothing
#   --print-urls  print "<file> <url>" for each resource; download nothing
#
# Every download is fetched with `curl -f` (an HTTP error is a failure, not a
# saved error page) into a temp file, checked against the sha256 pinned in
# RESOURCES below, and only then moved into place. A mismatch fails the run
# and leaves nothing behind.
set -euo pipefail

# DA_VENDOR_DIR exists for tests only; the namespaced name keeps a stray
# VENDOR_DIR in a developer's shell from redirecting make vendor-download.
VENDOR_DIR="${DA_VENDOR_DIR:-docs/assets/vendor}"
MODE=download

# The modes are exclusive: a second argument is an error, never silently dropped.
if (( $# > 1 )); then
  echo "usage: $0 [--check | --print-urls]" >&2; exit 2
fi
case "${1:-}" in
  --check) MODE=check ;;
  --print-urls) MODE=print ;;
  "") ;;
  *) echo "usage: $0 [--check | --print-urls]" >&2; exit 2 ;;
esac

# Runtime globals loaded by jsx-loader.html (vendor probe → local, else CDN).
# Babel-standalone was dropped: tools are pre-built ESM bundles (esbuild), so
# there is no in-browser transpile and babel.min.js is no longer loaded.
# Tailwind is not here either: its CSS is generated at build time into
# docs/assets/dist/tailwind.css (ADR-015), so offline needs nothing extra.
#
# The single source of what is downloaded: one row per file, "<file> <sha256>
# <url>". The version lives in the URL and the sha256 sits on the same row, so
# bumping one without the other is a checksum failure on the next download.
# To bump: change the URL, download it, and paste `sha256sum` of the new file.
RESOURCES=$(cat <<'RESOURCES'
react.production.min.js      d949f1c3687aedadcedac85261865f29b17cd273997e7f6b2bfc53b2f9d4c4dd https://cdnjs.cloudflare.com/ajax/libs/react/18.3.1/umd/react.production.min.js
react-dom.production.min.js  35f4f974f4b2bcd44da73963347f8952e341f83909e4498227d4e26b98f66f0d https://cdnjs.cloudflare.com/ajax/libs/react-dom/18.3.1/umd/react-dom.production.min.js
lucide-react.min.js          3997dc0459ff3dbcbc6ce576a53ce9b24889351cb8bccf80dc3c93396a326dfe https://unpkg.com/lucide-react@0.436.0/dist/umd/lucide-react.min.js
RESOURCES
)

# Reject a malformed row up front rather than downloading something unpinned.
while read -r file sha url extra; do
  if [[ -z "$file" || -n "$extra" || ! "$sha" =~ ^[0-9a-f]{64}$ || ! "$url" =~ ^https:// ]]; then
    echo "vendor_download.sh: malformed RESOURCES row: $file $sha $url $extra" >&2
    exit 2
  fi
done <<< "$RESOURCES"

# Hash from stdin: given a path containing `\` or a newline, GNU sha256sum
# prefixes its output with `\`, which would make a good file read as a mismatch.
sha256_of() {
  if command -v sha256sum > /dev/null 2>&1; then
    sha256sum < "$1" | cut -d' ' -f1
  else
    shasum -a 256 < "$1" | cut -d' ' -f1
  fi
}

if [[ "$MODE" == print ]]; then
  while read -r file _sha url; do
    echo "$file $url"
  done <<< "$RESOURCES" | sort
  exit 0
fi

if [[ "$MODE" == check ]]; then
  echo "Checking vendor files in $VENDOR_DIR ..."
  bad=0
  while read -r file sha _url; do
    if [[ ! -f "$VENDOR_DIR/$file" ]]; then
      echo "  ❌ $file — MISSING"
      bad=$((bad + 1))
    elif [[ "$(sha256_of "$VENDOR_DIR/$file")" != "$sha" ]]; then
      echo "  ❌ $file — sha256 does not match the pinned $sha"
      bad=$((bad + 1))
    else
      size=$(wc -c < "$VENDOR_DIR/$file")
      echo "  ✅ $file (${size} bytes, sha256 ok)"
    fi
  done <<< "$RESOURCES"
  if [[ $bad -gt 0 ]]; then
    echo ""
    echo "$bad file(s) missing or not matching their pinned sha256. Run: make vendor-download"
    exit 1
  else
    echo ""
    echo "All vendor files present and verified."
    exit 0
  fi
fi

echo "Downloading vendor files to $VENDOR_DIR ..."
mkdir -p "$VENDOR_DIR"

tmp=""
cleanup() { if [[ -n "$tmp" ]]; then rm -f "$tmp"; fi; }
trap cleanup EXIT

while read -r file sha url; do
  echo "  ↓ $file"
  tmp=$(mktemp "$VENDOR_DIR/.download.XXXXXX")
  if ! curl -fsSL --proto '=https' --proto-redir '=https' "$url" -o "$tmp" < /dev/null; then
    echo "    ❌ download failed: $url" >&2
    exit 1
  fi
  actual=$(sha256_of "$tmp")
  if [[ "$actual" != "$sha" ]]; then
    echo "    ❌ sha256 mismatch for $file" >&2
    echo "       expected $sha" >&2
    echo "       got      $actual" >&2
    exit 1
  fi
  mv -f "$tmp" "$VENDOR_DIR/$file"
  tmp=""
  size=$(wc -c < "$VENDOR_DIR/$file")
  echo "    ✅ ${size} bytes, sha256 ok"
done <<< "$RESOURCES"

# Create .gitignore so vendor files are not committed (they're large)
cat > "$VENDOR_DIR/.gitignore" << 'GITIGNORE'
# Vendor files are downloaded on demand — do not commit
*.js
!.gitignore
GITIGNORE

echo ""
echo "Done! $VENDOR_DIR/ is ready for offline use."
echo "jsx-loader.html will automatically detect local vendor files."
