#!/usr/bin/env bash
# A rule pack's raw selectors, checked against its real exporter (#3833):
#   exporter_capture_runtime.sh <pack>     capture and check one pack
#   exporter_capture_runtime.sh --list     the packs this script can run
#   exporter_capture_runtime.sh --all      every pack --list names, one after
#                                          another (CI's Exporter Capture job)
#
# What to start is the registry's, not this script's: the pack's `exporters:`
# entry in rule-packs/threshold-registry.yaml names the exporter image (tag +
# digest), the flags it is started with, the server image — none when the
# image is the server, serving /metrics itself — and the server states. Per
# entry this script starts the server, then per state the exporter
# with exactly those flags, scrapes /metrics (or the driver's path) once the
# exporter reports the server up, and hands the scrapes to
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
#   capture_scrape_path <state>    print, on one line, the path to scrape when it
#                                  is not /metrics (blackbox_exporter serves a
#                                  probe's series on /probe?…)
#   capture_exporter_started <name>  called once the exporter's container
#                                  <name> is up, for what can only be done to a
#                                  running one
#   capture_jars_args <dir>        print the `docker run` arguments (one a line)
#                                  that run the image with the jars in <dir>
#                                  on its classpath — exactly when the registry
#                                  entry has `jars:`. <dir> holds those jars,
#                                  copied from the repo and checked against the
#                                  registry's sha256 here (as copy_jar says).
# and may call cannot_run, run_container and wait_until; $CAP prefixes every
# container name and $NET is the network.
# Every command in a driver function that can fail ends in `|| cannot_run …`:
# a function that prints runs in $(…), where set -e does not hold, so only
# its last command's failure reaches here; capture_server_up runs under set
# -e, whose rc (1 from most commands) would read as a finding (#4610).
#
# Needs: docker, curl (scrapes only), sha256sum, python3 with pyyaml + jsonschema; da-read and
# da-crdecode for reading the rule pack (CI: scripts/ops/with_da_binaries.sh).
# Exit: 0 ok / 1 finding / 2 could not run (docker missing, an image that
# cannot be pulled, a jar the repo lacks or holds with another sha256, a file
# it cannot write in its work directory, a server
# that never becomes ready, an exporter that never reports it up — each by
# name, never as a finding).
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

# --all (#5052): every pack --list names, in one job instead of a runner per
# pack (owner ruling 2026-12-20: each runner restored ~1.1 GB of Go cache for a
# capture of 15–50 s). The list is --list's, never written here. Each pack is
# a run of this script of its own — its own containers, network and work
# directory, all removed before the next starts — and one that fails does not
# stop the rest: the summary names every pack and its exit code. Exit: 1 when
# any pack has a finding, else the first other non-zero (2: could not run),
# else 0.
if [[ "$PACK" == "--all" && "$#" -eq 1 ]]; then
  packs=$("$PY" "$CHECK" --list) || cannot_run "check_exporter_capture.py --list failed"
  read -r -a packs <<<"${packs//$'\n'/ }"
  [[ ${#packs[@]} -gt 0 ]] || cannot_run "no registry pack has exporters:"
  summary=() worst=0
  for p in "${packs[@]}"; do
    echo "::group::Exporter Capture: $p"
    began=$SECONDS
    if "$BASH" "${BASH_SOURCE[0]}" "$p"; then rc=0; else rc=$?; fi
    echo "::endgroup::"
    summary+=("$(printf '%-16s rc=%s  %ss' "$p" "$rc" "$((SECONDS - began))")")
    if [[ $rc -ne 0 ]]; then
      echo "::error title=Exporter Capture ($p)::exporter_capture_runtime.sh $p exited $rc" \
        "(1: a selector the pack reads is not served; 2: could not run) — its log is in the group above"
      if [[ $rc -eq 1 || $worst -eq 0 ]]; then worst=$rc; fi
    fi
  done
  echo "exporter capture, ${#packs[@]} packs:"
  printf '  %s\n' "${summary[@]}"
  exit "$worst"
fi
DRIVER="$ROOT/scripts/ops/exporter_capture/$PACK.sh"
if [[ -z "$PACK" || "$#" -ne 1 || ! -f "$DRIVER" ]]; then
  echo "usage: exporter_capture_runtime.sh <pack> | --list | --all   (packs: $("$PY" "$CHECK" --list | tr '\n' ' '))" >&2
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
# In CI, each image's GHCR mirror copy (the same digest; #4917): pulled, started
# and named in the log as that ref.
if [[ -n "${CI_IMAGE_MIRROR:-}" ]]; then
  for i in "${!IMAGES[@]}"; do
    IMAGES[i]=$(python3 "$ROOT/scripts/ops/ci_image_mirror.py" mirror-ref "${IMAGES[i]}") \
      || cannot_run "ci_image_mirror.py mirror-ref ${IMAGES[i]} failed"
    [[ -z "${SERVERS[i]}" ]] && continue
    SERVERS[i]=$(python3 "$ROOT/scripts/ops/ci_image_mirror.py" mirror-ref "${SERVERS[i]}") \
      || cannot_run "ci_image_mirror.py mirror-ref ${SERVERS[i]} failed"
  done
fi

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
# driver_lines <array> <driver function> <args…>: what the function prints,
# one element a line. Not `mapfile < <(fn)`: a process substitution's exit
# code is lost, so a driver function that fails would run on with what it
# printed before it failed, and the run would end on another reason (#4610).
driver_lines() {
  local -n _lines=$1
  local _out
  shift
  _out=$("$@") || cannot_run "$* failed"
  mapfile -t _lines < <(printf '%s' "$_out")
}

driver_lines CAN capture_states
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
WORK=$(mktemp -d) || cannot_run "could not create a work directory"
cleanup() {
  [[ ${#CONTAINERS[@]} -gt 0 ]] && docker rm -f -v "${CONTAINERS[@]}" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  # || true: a cleanup that fails must not replace the exit code — under set -e
  # it would end an rc 2 (or 0) run as 1, which reads as a finding (#4610).
  rm -rf "$WORK" || true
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

# A pack's jars are in the repo (#4508): scripts/ops/exporter_capture/<pack>/
# jars/<sha256>.jar, one file per registry `jars:` entry. Nothing here
# downloads: Maven Central rate-limits a CI runner's shared egress, and a
# required check must not turn red for that. After a `jars:` change,
# scripts/ops/fetch_exporter_capture_jars.sh (make exporter-capture-jars)
# brings the directory in line; tests/ops/test_exporter_capture_runtime_wiring.py
# holds it to the registry.
JAR_DIR="$ROOT/scripts/ops/exporter_capture/$PACK/jars"

# copy_jar <dir> <group:artifact:version> <sha256>: the repo's jar into <dir>
# as <artifact>-<version>.jar, only when its sha256 is the registry's. A jar
# the repo lacks, or one that is not the registry's, is "could not run" by
# name. Two entries that save as one file (another group, or foo:1-2.0 beside
# foo-1:2.0) are refused: the second would replace the first on the classpath.
copy_jar() {
  local dir=$1 coords=$2 want=$3 group artifact version file src
  IFS=: read -r group artifact version <<<"$coords"
  file="$dir/$artifact-$version.jar"
  [[ -e "$file" ]] \
    && cannot_run "$coords and an earlier jars: entry both save as $artifact-$version.jar"
  src="$JAR_DIR/$want.jar"
  [[ -f "$src" ]] \
    || cannot_run "${src#"$ROOT/"} ($coords) is not in the repo: run make exporter-capture-jars PACK=$PACK"
  [[ "$(sha256sum "$src" | cut -d' ' -f1)" == "$want" ]] \
    || cannot_run "${src#"$ROOT/"} ($coords) is not the registry's (sha256 differs)"
  # A copy that fails is "could not run" by name, never set -e's rc 1, which
  # reads as a finding (#4610).
  cp "$src" "$file" || cannot_run "could not copy ${src#"$ROOT/"} ($coords) to $file"
  chmod 644 "$file" || cannot_run "could not make $file readable"
}

docker network create "$NET" >/dev/null || cannot_run "could not create the docker network"
PORT_IN=$(capture_exporter_port) || cannot_run "capture_exporter_port failed"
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
    printf '%s' "${CONFIGS[$i]}" > "$WORK/$i.registry.conf" \
      || cannot_run "could not write $WORK/$i.registry.conf"
    chmod 644 "$WORK/$i.registry.conf" || cannot_run "could not make $WORK/$i.registry.conf readable"
    driver_lines config capture_config_args "$WORK/$i.registry.conf"
  fi
  jars=()
  if [[ -n "${JARS[$i]}" ]]; then
    mkdir -p "$WORK/$i.jars" || cannot_run "could not create $WORK/$i.jars"
    chmod 755 "$WORK" "$WORK/$i.jars" || cannot_run "could not make $WORK and $WORK/$i.jars readable"
    while read -r coords sha; do
      [[ -n "$coords" ]] && copy_jar "$WORK/$i.jars" "$coords" "$sha"
    done <<<"${JARS[$i]}"
    driver_lines jars capture_jars_args "$WORK/$i.jars"
  fi
  while read -r state; do
    [[ -z "$state" ]] && continue
    exp="$CAP-exp-$i-$state"
    scrape="$WORK/$i.$state.prom"
    # Written once here so that a file it cannot write is "could not run" by
    # name, not 60 scrapes read as an exporter that never reports up (#4610).
    : > "$scrape" || cannot_run "could not write $scrape"
    driver_lines args capture_exporter_args "$state"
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
    if declare -F capture_exporter_started >/dev/null; then
      capture_exporter_started "$exp" || cannot_run "capture_exporter_started $exp failed"
    fi
    path=/metrics
    if declare -F capture_scrape_path >/dev/null; then
      path=$(capture_scrape_path "$state") || cannot_run "capture_scrape_path $state failed"
      [[ "$path" == /* && "$path" != *$'\n'* ]] \
        || cannot_run "capture_scrape_path $state printed no path or more than one line"
    fi
    # --max-time: an exporter that accepts the connection and never answers is
    # "never reported the server up", not a job that hangs until its timeout.
    ready=
    for _ in $(seq 1 60); do
      if curl -fsS --max-time 5 "http://127.0.0.1:$port$path" > "$scrape" 2>/dev/null \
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
