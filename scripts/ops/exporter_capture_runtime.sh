#!/usr/bin/env bash
# A rule pack's raw selectors, checked against its real exporter (#3833):
#   exporter_capture_runtime.sh <pack>     capture and check one pack
#   exporter_capture_runtime.sh --list     the packs this script can run
#
# What to start is the registry's, not this script's: the pack's `exporters:`
# entry in rule-packs/threshold-registry.yaml names the exporter image (tag +
# digest), the flags it is started with, the server image — none when the
# image is the server, serving /metrics itself — and the server states. Per
# entry this script starts the server, then per state the exporter
# with exactly those flags, scrapes /metrics once the exporter reports the
# server up, and hands the scrapes to
#   check_exporter_capture.py --pack <pack> --capture <index>:<state>=<scrape> …
# which fails when a raw selector the pack's rules read selects no series of
# any capture.
#
# What is NOT the registry's — how this server is started, how it is put in a
# state, what the exporter is told to connect to, what "up" looks like in a
# scrape — is the pack's driver, scripts/ops/exporter_capture/<pack>.sh,
# sourced below. A driver defines:
#   capture_states                 print the states it can produce, one a line
#   capture_server_up <image>      start the server(s) with run_container and
#                                  return when every state can be scraped
#                                  (called only for an entry with a server)
#   capture_exporter_args <state>  print the `docker run` arguments (one a
#                                  line) that point the exporter at that state
#   capture_exporter_port          print the port the exporter listens on
#   capture_scrape_ready <file>    succeed when the scrape in <file> shows the
#                                  exporter reached the server
# and may define
#   capture_server_address <state> print, on one line, the address of the
#                                  server in that state — exactly when the
#                                  registry entry has `address_flag:` (an
#                                  exporter that takes its server only as a
#                                  flag); the exporter gets
#                                  `<address_flag>=<address>` after the flags.
#                                  The flag's name is the registry's, not the
#                                  driver's: a driver hands over a value, never
#                                  an argument of its own.
#   capture_config_args <file>     print the `docker run` arguments (one a line)
#                                  that mount <file> where the server reads its
#                                  configuration — exactly when the registry
#                                  entry has `config:`. <file> holds those lines
#                                  and nothing else, written here: the driver
#                                  says where, never what.
#   capture_jars_args <dir>        print the `docker run` arguments (one a line)
#                                  that run the image with the jars in <dir>
#                                  on its classpath — exactly when the registry
#                                  entry has `jars:`. <dir> holds those jars,
#                                  checked against the registry's sha256 here
#                                  (fetched as fetch_jar says).
# and may call cannot_run, run_container and wait_until; $CAP prefixes every
# container name and $NET is the network.
#
# Needs: docker, curl, sha256sum, python3 with pyyaml + jsonschema; da-read and
# da-crdecode for reading the rule pack (CI: scripts/ops/with_da_binaries.sh).
# Exit: 0 ok / 1 finding / 2 could not run (docker missing, an image that
# cannot be pulled, a server that never becomes ready, an exporter that never
# reports it up — each by name, never as a finding).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PY=${PYTHON:-python3}
CHECK="$ROOT/scripts/tools/lint/check_exporter_capture.py"
PACK=${1:-}

cannot_run() {
  echo "exporter_capture_runtime: $*" >&2
  exit 2
}

if [[ "$PACK" == "--list" ]]; then
  exec "$PY" "$CHECK" --list
fi
DRIVER="$ROOT/scripts/ops/exporter_capture/$PACK.sh"
if [[ -z "$PACK" || "$#" -ne 1 || ! -f "$DRIVER" ]]; then
  echo "usage: exporter_capture_runtime.sh <pack> | --list   (packs: $("$PY" "$CHECK" --list | tr '\n' ' '))" >&2
  exit 2
fi

# The plan: `<word> <value>` lines, an `exporter <index>` line opening each entry.
PLAN=$("$PY" "$CHECK" --plan "$PACK") || cannot_run "cannot read the exporters: entry of $PACK"
IMAGES=() SERVERS=() FLAGS=() ADDRESS_FLAGS=() CONFIGS=() JARS=() STATES=()
while read -r word value; do
  case "$word" in
    exporter) IMAGES+=("") SERVERS+=("") FLAGS+=("") ADDRESS_FLAGS+=("") CONFIGS+=("") JARS+=("") STATES+=("") ;;
    image)    IMAGES[-1]=$value ;;
    server)   SERVERS[-1]=$value ;;
    flag)     FLAGS[-1]+="$value"$'\n' ;;
    address_flag) ADDRESS_FLAGS[-1]=$value ;;
    config)   CONFIGS[-1]+="$value"$'\n' ;;
    jar)      JARS[-1]+="$value"$'\n' ;;
    state)    STATES[-1]+="$value"$'\n' ;;
    name)     ;;
    *)        cannot_run "unknown line in the plan of $PACK: $word $value" ;;
  esac
done <<<"$PLAN"
[[ ${#IMAGES[@]} -gt 0 ]] || cannot_run "the plan of $PACK names no exporter"

# shellcheck source=/dev/null
source "$DRIVER"
# capture_server_address exactly when an entry names the flag it goes to: an
# address no flag carries, or a flag with no address, is a wiring mistake.
# go_together <registry field> <driver function> <the field's values…>
go_together() {
  local field=$1 fn=$2 wants=no has=no v
  shift 2
  for v in "$@"; do [[ -n "$v" ]] && wants=yes; done
  declare -F "$fn" >/dev/null && has=yes
  [[ "$wants" == "$has" ]] || cannot_run "the registry entry of $PACK names $field: $wants," \
    "${DRIVER#"$ROOT/"} defines $fn: $has — the two go together"
}
go_together address_flag capture_server_address "${ADDRESS_FLAGS[@]}"
go_together config capture_config_args "${CONFIGS[@]}"
go_together jars capture_jars_args "${JARS[@]}"
# A server to start needs the driver that starts it; an image that is its own
# server has nothing for one to do.
go_together server capture_server_up "${SERVERS[@]}"
mapfile -t CAN < <(capture_states)
for i in "${!IMAGES[@]}"; do
  while read -r state; do
    [[ -z "$state" ]] && continue
    [[ " ${CAN[*]} " == *" $state "* ]] \
      || cannot_run "the registry asks for the state '$state', which ${DRIVER#"$ROOT/"} cannot produce (${CAN[*]})"
  done <<<"${STATES[$i]}"
done

command -v docker >/dev/null 2>&1 || cannot_run "docker is not installed"
docker info >/dev/null 2>&1 || cannot_run "the docker daemon is not reachable"

CAP="cap-$$"
NET="$CAP-net"
CONTAINERS=()
WORK=$(mktemp -d)
cleanup() {
  [[ ${#CONTAINERS[@]} -gt 0 ]] && docker rm -f -v "${CONTAINERS[@]}" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# The last lines of every container's log, for the reader of a failure. Never
# the reason this script ends: with the daemon gone `docker logs` fails too.
show_logs() {
  local name
  for name in "${CONTAINERS[@]}"; do
    echo "── $name ──" >&2
    docker logs "$name" 2>&1 | tail -n 20 >&2 || true
  done
}
# run_container <name> <docker run arguments…>: detached, on $NET, removed at exit.
run_container() {
  local name=$1
  shift
  CONTAINERS+=("$name")
  docker run -d --name "$name" --network "$NET" "$@" >/dev/null \
    || cannot_run "could not start the container $name"
}
# wait_until <tries> <what> <command…>: the command every 2s until it succeeds.
wait_until() {
  local tries=$1 what=$2 _
  shift 2
  for _ in $(seq 1 "$tries"); do
    "$@" >/dev/null 2>&1 && return 0
    sleep 2
  done
  show_logs
  cannot_run "$what did not become ready"
}
# Pulled apart from `run`, with retries: a registry hiccup is "could not run".
pull() {
  local n
  for n in 1 2 3; do
    docker pull -q "$1" >/dev/null && return 0
    [[ $n -lt 3 ]] && sleep $((n * 15))
  done
  cannot_run "could not pull $1 (image pull failed 3 times)"
}

# The jar cache (#4508): one file per jar, named by its sha256, so a stale CI
# cache key costs a download, never a wrong jar. CI restores and saves this
# directory with actions/cache (the exporter-capture job in ci.yml; a test
# holds that path to this one). Only this pack's jars stay in it. The cache is
# an optimisation and never decides the exit code: with no $HOME it is off,
# and a cache that cannot be written is a warning.
JAR_CACHE=${HOME:+$HOME/.cache/da-exporter-capture/$PACK/jars}
# Where a jar is fetched from, in order, when the cache does not hold it.
# Maven Central limits the heaviest consumers, and a CI runner's shared egress
# is one: its 429s came on a job's FIRST request, so retrying harder does not
# help (Sonatype asks for less traffic, not more tries). The GCS mirror of
# Central (not an officially supported Google product, by its own page; no
# SLA) comes first, Central last. Neither is
# trusted: every byte is checked against the registry's sha256.
JAR_SOURCES=("https://maven-central.storage-download.googleapis.com/maven2"
             "https://repo1.maven.org/maven2")

# fetch_jar <dir> <group:artifact:version> <sha256>: the jar into <dir>, from
# the cache or else the first source that serves it, kept only when its sha256
# is the registry's. A jar that no source serves is "could not run"; one a
# source serves with another sha256 is too, by the source's name — that is not
# a download to retry elsewhere. Two entries that save as one file (another
# group, or foo:1-2.0 beside foo-1:2.0) are refused: the second would replace
# the first on the classpath.
fetch_jar() {
  local dir=$1 coords=$2 want=$3 group artifact version file path src n
  IFS=: read -r group artifact version <<<"$coords"
  file="$dir/$artifact-$version.jar"
  [[ -e "$file" ]] \
    && cannot_run "$coords and an earlier jars: entry both save as $artifact-$version.jar"
  if [[ -n "$JAR_CACHE" && -f "$JAR_CACHE/$want" && "$(sha256sum "$JAR_CACHE/$want" | cut -d' ' -f1)" == "$want" ]]; then
    cp "$JAR_CACHE/$want" "$file"
  else
    path="${group//.//}/$artifact/$version/$artifact-$version.jar"
    for src in "${JAR_SOURCES[@]}"; do
      for n in 1 2; do
        curl -fsSL --max-time 60 -o "$file" "$src/$path" && break 2
        [[ $n -lt 2 ]] && sleep 10
      done
      rm -f "$file"
    done
    [[ -e "$file" ]] || cannot_run "could not download $coords from ${JAR_SOURCES[*]}"
    [[ "$(sha256sum "$file" | cut -d' ' -f1)" == "$want" ]] \
      || cannot_run "$coords from $src is not the registry's (sha256 differs)"
    if [[ -n "$JAR_CACHE" ]]; then
      { mkdir -p "$JAR_CACHE" && cp "$file" "$JAR_CACHE/$want"; } 2>/dev/null \
        || echo "exporter_capture_runtime: warning: could not cache $coords in $JAR_CACHE" >&2
    fi
  fi
  chmod 644 "$file"
}
# Drop cached jars this pack no longer names (a version bump): the cache is
# saved whole, so it would otherwise only grow.
prune_jar_cache() {
  local f keep
  keep=" $(printf '%s' "${JARS[@]}" | awk '{print $2}' | tr '\n' ' ') "
  [[ -n "$JAR_CACHE" && -d "$JAR_CACHE" ]] || return 0
  for f in "$JAR_CACHE"/*; do
    if [[ -f "$f" && "$keep" != *" ${f##*/} "* ]]; then
      rm -f "$f" || true
    fi
  done
  return 0
}
prune_jar_cache

docker network create "$NET" >/dev/null || cannot_run "could not create the docker network"
PORT_IN=$(capture_exporter_port)
CAPTURES=()
for i in "${!IMAGES[@]}"; do
  # No server: the image is the server, serving /metrics itself (ClickHouse).
  [[ -n "${SERVERS[$i]}" ]] && pull "${SERVERS[$i]}"
  pull "${IMAGES[$i]}"
  mapfile -t flags < <(printf '%s' "${FLAGS[$i]}")
  echo "starting ${SERVERS[$i]:+${SERVERS[$i]%@*} for }${IMAGES[$i]%@*} ${flags[*]}"
  [[ -n "${SERVERS[$i]}" ]] && capture_server_up "${SERVERS[$i]}"
  config=()
  if [[ -n "${CONFIGS[$i]}" ]]; then
    printf '%s' "${CONFIGS[$i]}" > "$WORK/$i.registry.conf"
    chmod 644 "$WORK/$i.registry.conf"
    mapfile -t config < <(capture_config_args "$WORK/$i.registry.conf")
  fi
  jars=()
  if [[ -n "${JARS[$i]}" ]]; then
    mkdir -p "$WORK/$i.jars"
    chmod 755 "$WORK" "$WORK/$i.jars"
    while read -r coords sha; do
      [[ -n "$coords" ]] && fetch_jar "$WORK/$i.jars" "$coords" "$sha"
    done <<<"${JARS[$i]}"
    mapfile -t jars < <(capture_jars_args "$WORK/$i.jars")
  fi
  while read -r state; do
    [[ -z "$state" ]] && continue
    exp="$CAP-exp-$i-$state"
    scrape="$WORK/$i.$state.prom"
    mapfile -t args < <(capture_exporter_args "$state")
    connect=()
    if [[ -n "${ADDRESS_FLAGS[$i]}" ]]; then
      # Under set -e a failing driver function would end the run with its own
      # rc — 1, which reads as a finding — and no word of why.
      address=$(capture_server_address "$state") || cannot_run "capture_server_address $state failed"
      [[ -n "$address" && "$address" != *$'\n'* ]] \
        || cannot_run "capture_server_address $state printed no address or more than one line"
      connect=("${ADDRESS_FLAGS[$i]}=$address")
    fi
    run_container "$exp" -p "127.0.0.1::$PORT_IN" "${config[@]}" "${jars[@]}" "${args[@]}" "${IMAGES[$i]}" "${flags[@]}" "${connect[@]}"
    # An exporter that exits at startup (a flag it refuses) has no port to report.
    port=$(docker port "$exp" "$PORT_IN/tcp" 2>/dev/null | head -n1 | sed 's/.*://') || true
    if [[ -z "$port" ]]; then
      show_logs
      cannot_run "the exporter for the state '$state' is not listening (it exited at startup?)"
    fi
    # --max-time: an exporter that accepts the connection and never answers is
    # "never reported the server up", not a job that hangs until its timeout.
    ready=
    for _ in $(seq 1 60); do
      if curl -fsS --max-time 5 "http://127.0.0.1:$port/metrics" > "$scrape" 2>/dev/null \
          && capture_scrape_ready "$scrape"; then
        ready=1
        break
      fi
      sleep 2
    done
    if [[ -z "$ready" ]]; then
      show_logs
      cannot_run "the exporter for the state '$state' never reported the server up"
    fi
    echo "captured $i:$state ($(grep -vc '^#' "$scrape" || true) samples)"
    CAPTURES+=(--capture "$i:$state=$scrape")
  done <<<"${STATES[$i]}"
  docker rm -f -v "${CONTAINERS[@]}" >/dev/null 2>&1 || true
  CONTAINERS=()
done

set +e
"$PY" "$CHECK" --pack "$PACK" "${CAPTURES[@]}"
rc=$?
set -e
exit $rc
