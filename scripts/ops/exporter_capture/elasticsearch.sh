# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the elasticsearch pack
# (the contract is in that script's header): the official `elasticsearch`
# image as a single-node cluster with security off, elasticsearch_exporter
# pointed at it.
#
# States:
#   serving   the single node up and the cluster green

capture_states() {
  printf '%s\n' serving
}

capture_exporter_port() {
  echo 9114
}

capture_server_up() {
  local image=$1 server="$CAP-srv-serving"
  # single-node discovery skips the production bootstrap checks
  # (vm.max_map_count and the like), which a CI runner does not meet.
  run_container "$server" -e discovery.type=single-node -e xpack.security.enabled=false \
    -e ES_JAVA_OPTS="-Xms512m -Xmx512m" "$image"
  wait_until 90 "the elasticsearch node" docker exec "$server" \
    curl -fsS "http://127.0.0.1:9200/_cluster/health?wait_for_status=green&timeout=1s"
}

capture_exporter_args() {
  :
}

# The value of the registry's address_flag (--es.uri): elasticsearch_exporter
# v1.11.0 takes the node only as that flag, which defaults to empty.
capture_server_address() {
  echo "http://$CAP-srv-$1:9200"
}

capture_scrape_ready() {
  grep -q '^elasticsearch_clusterinfo_up{.*} 1$' "$1"
}
