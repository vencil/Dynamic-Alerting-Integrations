# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the mongodb pack (the
# contract is in that script's header): the official `mongo` image as a
# two-member replica set, percona/mongodb_exporter pointed at one member.
#
# States:
#   primary     the exporter on the primary: replSetGetStatus lists every
#               member, and the compatible-mode lag series of each secondary
#   secondary   the exporter on the secondary, which has replicated a write
#
# The exporter reads its server from $MONGODB_URI (directConnection, so it
# scrapes that member, not whichever the driver would route to). No auth: the
# pack reads nothing a role would change.

capture_states() {
  printf '%s\n' primary secondary
}

capture_exporter_port() {
  echo 9216
}

# _js <container> <javascript>: mongosh against the member's own mongod.
_js() {
  docker exec "$1" mongosh --quiet --eval "$2"
}

capture_server_up() {
  local image=$1 primary="$CAP-srv-primary" secondary="$CAP-srv-secondary"
  run_container "$primary" "$image" --replSet rs0 --bind_ip_all
  run_container "$secondary" "$image" --replSet rs0 --bind_ip_all
  wait_until 90 "the mongodb primary" _js "$primary" "db.runCommand({ping: 1}).ok"
  wait_until 90 "the mongodb secondary" _js "$secondary" "db.runCommand({ping: 1}).ok"
  # The higher priority makes the first member the one elected.
  _js "$primary" "rs.initiate({_id: 'rs0', members: [
      {_id: 0, host: '$primary:27017', priority: 2},
      {_id: 1, host: '$secondary:27017', priority: 1}]}).ok" >/dev/null \
    || cannot_run "could not initiate the mongodb replica set"
  # Inside the container: the runtime runs with pipefail, and a grep -q that
  # stops reading early would fail the pipe.
  wait_until 60 "the mongodb primary elected" docker exec "$primary" sh -c \
    "mongosh --quiet --eval 'db.hello().isWritablePrimary' | grep -qx true"
  # wtimeout bounds the wait for the secondary (a hang would run into the
  # job's timeout and read as cancelled, not as could-not-run).
  _js "$primary" "db.getSiblingDB('capture_probe').t.insertOne({i: 1}, {writeConcern: {w: 2, wtimeout: 60000}}).acknowledged" >/dev/null \
    || cannot_run "could not write to the mongodb primary with w:2"
  wait_until 60 "the mongodb secondary in SECONDARY state" docker exec "$secondary" sh -c \
    "mongosh --quiet --eval 'rs.status().myState' | grep -qx 2"
}

capture_exporter_args() {
  printf '%s\n' -e "MONGODB_URI=mongodb://$CAP-srv-$1:27017/?directConnection=true"
}

# The exporter answers its first scrape before its collectors have read the
# server (mongodb_up and its own families only). mongodb_rs_myState is the
# replicasetstatus collector's own name (not a --compatible-mode one), there
# once the collectors have run with or without that flag; its value is the
# member's state code, ready at 1 (PRIMARY) or 2 (SECONDARY) — 0 is STARTUP.
capture_scrape_ready() {
  grep -qE '^mongodb_rs_myState(\{[^}]*\})? [12]$' "$1"
}
