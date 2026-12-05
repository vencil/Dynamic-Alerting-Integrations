#!/usr/bin/env bash
# vendor_download.sh — Download CDN dependencies for offline/air-gapped usage
# Usage: ./scripts/tools/vendor_download.sh [--check | --print-urls]
#   --check       report which vendor files are present; download nothing
#   --print-urls  print "<file> <url>" for each resource; download nothing
set -euo pipefail

VENDOR_DIR="docs/assets/vendor"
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
declare -A RESOURCES=(
  ["react.production.min.js"]="https://cdnjs.cloudflare.com/ajax/libs/react/18.3.1/umd/react.production.min.js"
  ["react-dom.production.min.js"]="https://cdnjs.cloudflare.com/ajax/libs/react-dom/18.3.1/umd/react-dom.production.min.js"
  ["lucide-react.min.js"]="https://unpkg.com/lucide-react@0.436.0/dist/umd/lucide-react.min.js"
)

if [[ "$MODE" == print ]]; then
  for file in "${!RESOURCES[@]}"; do
    echo "$file ${RESOURCES[$file]}"
  done | sort
  exit 0
fi

if [[ "$MODE" == check ]]; then
  echo "Checking vendor files in $VENDOR_DIR ..."
  missing=0
  for file in "${!RESOURCES[@]}"; do
    if [[ -f "$VENDOR_DIR/$file" ]]; then
      size=$(wc -c < "$VENDOR_DIR/$file")
      echo "  ✅ $file (${size} bytes)"
    else
      echo "  ❌ $file — MISSING"
      missing=$((missing + 1))
    fi
  done
  if [[ $missing -gt 0 ]]; then
    echo ""
    echo "$missing file(s) missing. Run: make vendor-download"
    exit 1
  else
    echo ""
    echo "All vendor files present."
    exit 0
  fi
fi

echo "Downloading vendor files to $VENDOR_DIR ..."
mkdir -p "$VENDOR_DIR"

for file in "${!RESOURCES[@]}"; do
  url="${RESOURCES[$file]}"
  echo "  ↓ $file"
  curl -sL "$url" -o "$VENDOR_DIR/$file"
  size=$(wc -c < "$VENDOR_DIR/$file")
  echo "    ✅ ${size} bytes"
done

# Create .gitignore so vendor files are not committed (they're large)
cat > "$VENDOR_DIR/.gitignore" << 'GITIGNORE'
# Vendor files are downloaded on demand — do not commit
*.js
!.gitignore
GITIGNORE

echo ""
echo "Done! $VENDOR_DIR/ is ready for offline use."
echo "jsx-loader.html will automatically detect local vendor files."
