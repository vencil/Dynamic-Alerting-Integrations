#!/usr/bin/env bash
# Runtime half of check_exporter_queries.py (#3833):
#   exporter_queries_runtime.sh <pack>     run the pack's queries file for real
#   exporter_queries_runtime.sh --list     the packs this script can run
#   exporter_queries_runtime.sh --images   the images it pulls (ci_image_mirror.py)
#
# Starts the pack's database in a container and albertodonato/query-exporter
# (images pinned by digest below; the query-exporter tag is the version
# requirements/ci-constraints.txt pins), runs rule-packs/exporters/<pack>.yaml against it as a monitor user,
# scrapes /metrics once every query has run, and hands the scrape to
#   check_exporter_queries.py --pack <pack> --compare-served <scrape>
# which fails when a query did not succeed or a derived name is not served.
#
# The monitor user is created here and given the grants the queries file's own
# header documents — every `#   GRANT …` line there is executed, and this
# script grants nothing else. A query that needs a privilege the header does
# not list therefore fails here (queries_total{status="error"}), not at a
# customer's. (What the database gives every user is still there: a new DB2
# database lets PUBLIC connect and read the catalog.)
#
# Packs:
#   oracle  Oracle Database Free (gvenzl/oracle-free), the FREEPDB1 PDB, then the
#           CDB root as the common user the header describes (its
#           `#   ALTER USER …` line is executed too).
#   db2     Db2 Community Edition 11.5.9 (icr.io/db2_community/db2). Needs a
#           privileged container and ~4 minutes to set up; x86_64 only (so is
#           the DB2 driver in the query-exporter image).
# tests/ops/test_exporter_queries_runtime_wiring.py holds this list equal to
# the registry packs that name a `queries:` file, and each to a CI step.
#
# Needs: docker, curl, and a python3 with pyyaml + query-exporter installed
# (CI installs query-exporter with `-c requirements/ci-constraints.txt`);
# da-read for reading the rule pack.
# Exit: 0 ok / 1 finding / 2 could not run.
set -euo pipefail

PACKS=(oracle db2)
PACK=${1:-}
if [[ "$PACK" == "--list" ]]; then
  printf '%s\n' "${PACKS[@]}"
  exit 0
fi

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)

# Every image this script pulls, pinned by digest: scripts/ops/ci_image_mirror.py
# reads them with --images, so CI pulls them from its GHCR mirror (#4917).
# The query-exporter tag is the requirements/ci-constraints.txt pin of the
# Python package (tests/ops/test_exporter_queries_runtime_wiring.py holds the two
# equal): bumping one bumps the other, and the digest with them.
ORACLE_IMAGE="gvenzl/oracle-free:23-slim@sha256:6d61d267a3b978c24c5ac1790e62e927416a0aec446bd86e4b3a1527562757bd"
# The linux/amd64 image of the 11.5.9.0 tag.
DB2_IMAGE="icr.io/db2_community/db2:11.5.9.0@sha256:652e99aef2898fe85fa76b61a9a0ac1b2466cc68a8e3e9ea9f089a3421f25272"
QE_IMAGE="adonato/query-exporter:5.2.3@sha256:c8cb232170edfaa6892bcebb6f117dc5cbf5b5853ffdc13fcf0b2cb3d4f30740"
if [[ "$PACK" == "--images" ]]; then
  printf '%s\n' "$ORACLE_IMAGE" "$DB2_IMAGE" "$QE_IMAGE"
  exit 0
fi
QUERIES="$ROOT/rule-packs/exporters/$PACK.yaml"
MONITOR_PW=Ci_monitor_pw1
DB="qe-db-$$"
EXP="qe-exp-$$"
NET="qe-net-$$"

case "$PACK" in
  oracle)
    DB_IMAGE=$ORACLE_IMAGE
    # No APP_USER: the image would create it with DB_DEVELOPER_ROLE, more than
    # the header documents. The monitor user is created below.
    DB_RUN=(-e ORACLE_PASSWORD=Ci_only_pw1)
    READY='DATABASE IS READY TO USE'
    DSN="oracle+oracledb://monitor:$MONITOR_PW@$DB:1521/?service_name=FREEPDB1"
    ROOT_DSN="oracle+oracledb://c%23%23monitor:$MONITOR_PW@$DB:1521/?service_name=FREE"
    ;;
  db2)
    DB_IMAGE=$DB2_IMAGE
    DB_RUN=(--privileged -e LICENSE=accept -e DB2INSTANCE=db2inst1 -e DB2INST1_PASSWORD=Ci_only_pw1
            -e DBNAME=CIDB -e SAMPLEDB=false -e PERSISTENT_HOME=false -e HADR_ENABLED=false)
    READY='Setup has completed'
    DSN="db2+ibm_db://monitor:$MONITOR_PW@$DB:50000/CIDB"
    ;;
  *)
    echo "usage: exporter_queries_runtime.sh $(IFS='|'; echo "${PACKS[*]}") | --list | --images" >&2
    exit 2
    ;;
esac

cannot_run() {
  echo "exporter_queries_runtime: $*" >&2
  exit 2
}
# The last lines of a container's log, for the reader of a failure. Never the
# reason this script ends: with the docker daemon gone `docker logs` fails too,
# and under errexit + pipefail that would replace the exit code being reported.
show_logs() {
  docker logs "$1" 2>&1 | tail -n "$2" >&2 || true
}

# In CI, each image's GHCR mirror copy (the same digest; #4917).
if [[ -n "${CI_IMAGE_MIRROR:-}" ]]; then
  DB_IMAGE=$(python3 "$ROOT/scripts/ops/ci_image_mirror.py" mirror-ref "$DB_IMAGE") \
    || cannot_run "ci_image_mirror.py mirror-ref $DB_IMAGE failed"
  QE_IMAGE=$(python3 "$ROOT/scripts/ops/ci_image_mirror.py" mirror-ref "$QE_IMAGE") \
    || cannot_run "ci_image_mirror.py mirror-ref $QE_IMAGE failed"
fi
PY=${PYTHON:-python3}

# The grants the queries file documents for the monitor user. None found is a
# header that stopped spelling them as `#   GRANT …` lines, not "none needed".
mapfile -t GRANTS < <(sed -n 's/^#   \(GRANT [^;]*\)$/\1/p' "$QUERIES")
[[ ${#GRANTS[@]} -gt 0 ]] || cannot_run "no '#   GRANT …' line in the header of $QUERIES"
# A GRANT comment in another spelling (a trailing `;`, other indentation) would
# be skipped and surface as a failed query; say so here instead.
spelled=$(grep -cE '^#[[:space:]]*GRANT[[:space:]]' "$QUERIES" || true)
[[ "$spelled" -eq ${#GRANTS[@]} ]] \
  || cannot_run "$QUERIES has $spelled GRANT comment lines, ${#GRANTS[@]} spelled '#   GRANT … ' with no ';'"
# What the CDB root's common user needs besides (oracle only).
if [[ "$PACK" == oracle ]]; then
  mapfile -t ROOT_ALTERS < <(sed -n 's/^#   \(ALTER USER [^;]*\)$/\1/p' "$QUERIES")
  [[ ${#ROOT_ALTERS[@]} -gt 0 ]] || cannot_run "no '#   ALTER USER …' line in the header of $QUERIES"
fi
# Query names, read the way query-exporter reads them (a YAML mapping).
want=$("$PY" -c 'import sys; sys.path.insert(0, sys.argv[2]); from _lib_yaml_strict import strict_safe_load as L; print(len(L(open(sys.argv[1], encoding="utf-8"))["queries"]))' "$QUERIES" "$ROOT/scripts/tools") \
  || cannot_run "cannot read the queries of $QUERIES"

WORK=$(mktemp -d)
cleanup() {
  # -v: the DB2 image keeps its database in anonymous volumes, and CI runs the
  # next pack on the same disk.
  docker rm -f -v "$DB" "$EXP" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# Pulled apart from `run`, with retries: a registry hiccup is "could not run"
# (exit 2, named), never a finding.
pull() {
  local n
  for n in 1 2 3; do
    docker pull -q "$1" >/dev/null && return 0
    [[ $n -lt 3 ]] && sleep $((n * 15))
  done
  cannot_run "could not pull $1 (image pull failed 3 times)"
}
pull "$DB_IMAGE"
pull "$QE_IMAGE"

# Starting containers is infrastructure: a failure is "could not run", by name.
docker network create "$NET" >/dev/null || cannot_run "could not create the docker network"
docker run -d --name "$DB" --network "$NET" "${DB_RUN[@]}" "$DB_IMAGE" >/dev/null \
  || cannot_run "could not start the $PACK container"

echo "waiting for $PACK (up to 15 min)…"
ready=
for _ in $(seq 1 180); do
  # Into a variable, not `| grep -q`: under pipefail a grep that exits on its
  # match makes `docker logs` die of SIGPIPE and the pipeline read as "no match".
  logs=$(docker logs "$DB" 2>&1 || true)
  if [[ "$logs" == *"$READY"* ]]; then ready=1; break; fi
  if [[ "$(docker inspect -f '{{.State.Running}}' "$DB" 2>/dev/null)" != true ]]; then break; fi
  sleep 5
done
if [[ -z "$ready" ]]; then
  show_logs "$DB" 20
  cannot_run "$PACK did not become ready"
fi

echo "granting the monitor user what the header of ${QUERIES#"$ROOT/"} documents:"
printf '  %s\n' "${GRANTS[@]}"
if [[ "$PACK" == oracle ]]; then
  {
    printf 'WHENEVER SQLERROR EXIT FAILURE\n'
    printf 'CREATE USER monitor IDENTIFIED BY "%s";\n' "$MONITOR_PW"
    printf '%s;\n' "${GRANTS[@]}"
    printf 'exit\n'
  } | docker exec -i "$DB" sqlplus -s system/Ci_only_pw1@localhost/FREEPDB1 >"$WORK/setup.log" 2>&1 \
    || { cat "$WORK/setup.log" >&2; cannot_run "could not set up the oracle monitor user"; }
  {
    printf 'WHENEVER SQLERROR EXIT FAILURE\n'
    printf 'CREATE USER c##monitor IDENTIFIED BY "%s" CONTAINER=ALL;\n' "$MONITOR_PW"
    printf '%s;\n' "${GRANTS[@]/%TO monitor/TO c##monitor}" "${ROOT_ALTERS[@]}"
    printf 'exit\n'
  } | docker exec -i "$DB" sqlplus -s system/Ci_only_pw1@localhost/FREE >"$WORK/setup.log" 2>&1 \
    || { cat "$WORK/setup.log" >&2; cannot_run "could not set up the oracle root user"; }
elif [[ "$PACK" == db2 ]]; then
  # DB2 authenticates against the operating system: the monitor user is an OS
  # user of the container, with no instance authority (not SYSMON).
  # One tablespace per shape db2_tablespace serves (#4533), beside the new
  # database's own automatic-storage ones (MAXSIZE NONE, bounded by the file
  # system): auto-resize with a maximum, a fixed-size DMS one, and an
  # auto-resizing DMS one with two FILE containers on one file system (its free
  # bytes must count once). Their values are checked after the scrape against
  # what `df` gives (the facts script below).
  # Last, each monitoring table function is called once as the instance owner:
  # the first call on a database that has just been created is slow, and the
  # queries' 8s timeouts would turn that into a finding about the SQL.
  {
    printf 'set -e\n'
    printf 'db2 connect to CIDB\n'
    printf 'db2 "%s"\n' "${GRANTS[@]}"
    printf 'db2 "%s"\n' \
      "CREATE TABLESPACE CI_TS_MAX MANAGED BY AUTOMATIC STORAGE AUTORESIZE YES MAXSIZE 64 M" \
      "CREATE TABLESPACE CI_TS_FIX MANAGED BY DATABASE USING (FILE '/database/data/ci_ts_fix.dat' 2000) AUTORESIZE NO" \
      "CREATE TABLESPACE CI_TS_TWO MANAGED BY DATABASE USING (FILE '/database/data/ci_ts_two_a.dat' 2000, FILE '/database/data/ci_ts_two_b.dat' 2000) AUTORESIZE YES MAXSIZE NONE" \
      "SELECT COUNT(*) FROM TABLE(MON_GET_DATABASE(-1))" \
      "SELECT COUNT(*) FROM TABLE(MON_GET_TRANSACTION_LOG(-1))" \
      "SELECT COUNT(*) FROM TABLE(MON_GET_TABLESPACE(NULL, -1))" \
      "SELECT COUNT(*) FROM TABLE(MON_GET_CONTAINER(NULL, -1))" \
      "SELECT COUNT(*) FROM TABLE(ADMIN_GET_STORAGE_PATHS(NULL, -1))"
  } >"$WORK/setup.sh"
  # What check_exporter_queries.py --db2-facts reads, measured after the scrape:
  # each tablespace's bytes (MON_GET_TABLESPACE) and the free bytes of the one
  # file system every container above is on, from df — not from Db2.
  {
    printf 'set -e\n'
    printf 'db2 connect to CIDB >/dev/null\n'
    printf 'db2 -x "%s"\n' "SELECT 'TS', tbsp_name, tbsp_used_pages * tbsp_page_size, tbsp_total_pages * tbsp_page_size, tbsp_usable_pages * tbsp_page_size, COALESCE(tbsp_max_size, -1), tbsp_page_size, tbsp_content_type, tbsp_auto_resize_enabled FROM TABLE(MON_GET_TABLESPACE(NULL, -1)) WHERE tbsp_type = 'DMS' AND tbsp_content_type NOT IN ('SYSTEMP', 'USRTEMP')"
    printf "df -B1 --output=size,used /database/data | awk 'NR == 2 { print \"FS\", \$1, \$2 }'\n"
  } >"$WORK/facts.sh"
  docker cp "$WORK/setup.sh" "$DB:/tmp/ci_setup.sh" >/dev/null \
    || cannot_run "could not copy the setup script into the db2 container"
  docker cp "$WORK/facts.sh" "$DB:/tmp/ci_facts.sh" >/dev/null \
    || cannot_run "could not copy the facts script into the db2 container"
  {
    docker exec "$DB" bash -c "useradd monitor && echo 'monitor:$MONITOR_PW' | chpasswd && chmod 644 /tmp/ci_setup.sh /tmp/ci_facts.sh" \
      && docker exec "$DB" su - db2inst1 -c "bash /tmp/ci_setup.sh"
  } >"$WORK/setup.log" 2>&1 \
    || { cat "$WORK/setup.log" >&2; cannot_run "could not set up the db2 monitor user and tablespaces"; }
fi

exporter_gone() {
  show_logs "$EXP" 30
  cannot_run "$1"
}

# check_served <dsn>: run the queries file over this connection and compare what
# it serves. 0 ok / 1 finding; exits 2 when it could not run.
check_served() {
  local DSN=$1 PORT got rc FACTS=()
  docker rm -f -v "$EXP" >/dev/null 2>&1 || true
  rm -f "$WORK/scrape.txt"
  # The liveness query has a database entry of its own (rule-packs/exporters/<pack>.yaml).
  cat > "$WORK/databases.yaml" <<YAML
databases:
  $PACK:
    dsn: $DSN
  ${PACK}_liveness:
    dsn: $DSN
YAML
  docker run -d --name "$EXP" --network "$NET" -p 127.0.0.1::9560 \
    -v "$WORK/databases.yaml:/config/databases.yaml:ro" \
    -v "$QUERIES:/config/queries.yaml:ro" \
    "$QE_IMAGE" --config /config/databases.yaml --config /config/queries.yaml >/dev/null \
    || cannot_run "could not start query-exporter"
  # An exporter that exits at startup (a config it refuses) has no port to report.
  PORT=$(docker port "$EXP" 9560/tcp 2>/dev/null | head -n1 | sed 's/.*://') || true
  [[ -n "$PORT" ]] || exporter_gone "query-exporter is not listening (it exited at startup?)"

  # Every query has run once when each has a queries_total sample; the longest
  # interval in a file is 60s, so allow a few. A query that never reports is
  # left to --compare-served below, which names it.
  # --max-time 5 per poll: 60 polls of an exporter that accepts the connection and
  # never answers are 10 minutes, inside the CI job's timeout with the database's
  # setup in front, so the named error below is still reached.
  echo "waiting for $want queries to run…"
  for _ in $(seq 1 60); do
    curl -fsS --max-time 5 "http://127.0.0.1:$PORT/metrics" > "$WORK/scrape.txt" 2>/dev/null || true
    got=$(grep -E '^queries_total\{' "$WORK/scrape.txt" | grep -oE 'query="[^"]+"' | sort -u | wc -l || true)
    [[ "$got" -ge "$want" ]] && break
    sleep 5
  done
  sleep 20   # one more round of the 15s queries, so a counter has moved once
  # --max-time: an exporter that accepts the connection and never answers is
  # "did not answer", not a job that hangs until its timeout.
  curl -fsS --max-time 20 "http://127.0.0.1:$PORT/metrics" > "$WORK/scrape.txt" \
    || exporter_gone "query-exporter did not answer /metrics"

  if [[ "$PACK" == db2 ]]; then
    docker exec "$DB" su - db2inst1 -c "bash /tmp/ci_facts.sh" >"$WORK/facts.txt" 2>"$WORK/facts.err" \
      || { cat "$WORK/facts.err" >&2; cannot_run "could not read the db2 tablespace facts"; }
    FACTS=(--db2-facts "$WORK/facts.txt")
  fi

  set +e
  "$PY" "$ROOT/scripts/tools/lint/check_exporter_queries.py" --pack "$PACK" --compare-served "$WORK/scrape.txt" "${FACTS[@]}"
  rc=$?
  set -e
  if [[ $rc -ne 0 ]]; then
    show_logs "$EXP" 30
  fi
  return $rc
}

rc=0
check_served "$DSN" || rc=$?
if [[ "$PACK" == oracle ]]; then
  echo "the same file, connected to the CDB root:"
  check_served "$ROOT_DSN" || rc=$?
fi
exit $rc
