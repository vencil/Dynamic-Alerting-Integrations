#!/bin/sh
# Rebuild one upstream CLI (amtool / promtool) from its released source, with
# the repo's Go and the patched golang.org/x modules, because upstream's own
# release binary is built with a Go that has known HIGH CVEs and no fixed
# release exists yet.
#
#   build.sh <name> <upstream-binary> <goarch> <output>
#
#   <name>             a directory beside this script: its go.mod requires the
#                      upstream release and the bumped modules, and its `tool`
#                      line names the package to build
#   <upstream-binary>  the official binary of the release the platform deploys.
#                      Never shipped; read to stamp the version and to prove
#                      that what is built here is the same release
#
# It fails unless the result has the deployed release's version and the same
# dependency versions, golang.org/x/* apart. `<name> --version` says
# `branch: rebuilt` and names this repo as the build user.
#
# TEMPORARY. Renovate moves the deployed release, and the parity tests then
# turn its PR red. If that release's binary passes Trivy, delete this directory
# and restore the two Dockerfiles to shipping the upstream binary; if not, move
# the go.mod here (`go get <module>@<new> && go mod tidy`).
#
# POSIX sh: the golang:*-alpine builders run it with busybox ash. Not
# scripts/ops/go_build.sh: that is outside the da-tools image's build context.
# Flags: upstream's (its build tags, CGO_ENABLED=0, symbols kept, which
# govulncheck needs to tell a linked symbol from a present package) plus
# -trimpath, so the same source and Go give the same bytes anywhere.
set -eu
[ "$#" -eq 4 ] || { echo "usage: $0 <name> <upstream-binary> <goarch> <output>" >&2; exit 2; }
abs() { case "$1" in /*) printf '%s\n' "$1" ;; *) printf '%s\n' "$PWD/$1" ;; esac; }
name=$1 upstream=$(abs "$2") arch=$3 out=$(abs "$4")
dir=$(cd "$(dirname "$0")" && pwd)/$name
V=github.com/prometheus/common/version

info=$(go version -m "$upstream")
# The values upstream's own build stamped.
stamped() { printf '%s\n' "$info" | sed -n "s|.*-X $V\.$1=\([^ \"]*\).*|\1|p"; }
version=$(stamped Version)
revision=$(stamped Revision)
tags=$(printf '%s\n' "$info" | sed -n 's/^[[:space:]]*build[[:space:]]*-tags=//p')
if [ -z "$version" ] || [ -z "$revision" ]; then
    echo "$0: $upstream carries no version stamp; cannot tell which release it is" >&2
    exit 1
fi

cd "$dir"
package=$(awk '$1 == "tool" { print $2 }' go.mod)
CGO_ENABLED=0 GOOS=linux GOARCH=$arch go build -mod=readonly -buildvcs=false -trimpath -tags "$tags" \
    -ldflags "-X $V.Version=$version -X $V.Revision=$revision -X $V.Branch=rebuilt -X $V.BuildUser=vencil/Dynamic-Alerting-Integrations" \
    -o "$out" "$package"

# The module this was built from, as the release's own version spells it:
# alertmanager 0.35.1 is v0.35.1, prometheus 3.17.0 is v0.317.0.
built=$(go version -m "$out" | awk '$1 == "mod" { print $3 }')
case "$package" in
    github.com/prometheus/prometheus/*)
        want=$(printf '%s\n' "$version" | awk -F. '{ printf "v0.%d%02d.%s", $1, $2, $3 }') ;;
    *) want=v$version ;;
esac
if [ "$built" != "$want" ]; then
    echo "$0: $name was built from $built, but the deployed release is $version ($want): move $name/go.mod or drop the rebuild (see the header)" >&2
    exit 1
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
deps() { go version -m "$1" | awk '$1 == "dep" && $2 !~ /^golang\.org\/x\// { print $2, $3 }' | sort; }
deps "$upstream" > "$tmp/upstream"
deps "$out" > "$tmp/rebuilt"
if ! [ -s "$tmp/upstream" ] || ! cmp -s "$tmp/upstream" "$tmp/rebuilt"; then
    echo "$0: $name's dependencies are not the deployed release's:" >&2
    diff "$tmp/upstream" "$tmp/rebuilt" | sed 20q >&2
    exit 1
fi
echo "$name $version ($arch): rebuilt with $(go env GOVERSION); $(wc -l < "$tmp/rebuilt" | tr -d ' ') dependencies as released, golang.org/x/* bumped"
