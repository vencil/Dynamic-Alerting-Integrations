# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the clickhouse pack
# (the contract is in that script's header). The registry entry has no
# server: the clickhouse/clickhouse-server image serves /metrics itself, so
# the "exporter" the runtime starts with the entry's flags is the server.
#
# States:
#   serving   a single server, no tables. Every name the pack reads is a
#             server-wide metric, served at 0 before there is anything to count.

capture_states() {
  printf '%s\n' serving
}

capture_exporter_port() {
  echo 9363
}

capture_exporter_args() {
  :
}

# /metrics answers only once the server has loaded its configuration; any
# server-wide metric line means the endpoint is the server's.
capture_scrape_ready() {
  grep -q '^ClickHouseMetrics_TCPConnection ' "$1"
}
