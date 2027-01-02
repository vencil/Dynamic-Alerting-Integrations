# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the elasticsearch pack
# (the contract is in that script's header): the official `elasticsearch`
# image as a two-node cluster with security off, elasticsearch_exporter
# pointed at the first node. Two nodes, because an exporter that reports only
# the node it is connected to looks complete on a cluster of one (#5420).
#
# States:
#   serving   both nodes in the cluster and the cluster green

capture_states() {
  printf '%s\n' serving
}

capture_exporter_port() {
  echo 9114
}

capture_server_up() {
  local image=$1 server="$CAP-srv-serving"
  # Both nodes run in one container with their transport on loopback:
  # Elasticsearch enforces the production bootstrap checks (vm.max_map_count,
  # open files) on a node whose transport is bound to any other address, and a
  # CI runner does not meet them.
  run_container "$server" -e cluster.name=capture -e node.name=capture-1 \
    -e http.host=0.0.0.0 -e http.port=9200 \
    -e transport.host=127.0.0.1 -e transport.port=9300 \
    -e discovery.seed_hosts=127.0.0.1:9300 -e cluster.initial_master_nodes=capture-1 \
    -e xpack.security.enabled=false -e xpack.ml.enabled=false \
    -e ES_JAVA_OPTS="-Xms512m -Xmx512m" "$image"
  _healthy "the first elasticsearch node" 1
  # The second node: the same settings but for these. Its output goes to the
  # container's log, which the runtime prints when something does not come up.
  docker exec -d -e node.name=capture-2 -e http.port=9201 -e transport.port=9301 \
    -e path.data=/tmp/capture-2 -e path.logs=/tmp/capture-2-logs "$server" \
    sh -c 'exec bin/elasticsearch > /proc/1/fd/1 2>&1' \
    || cannot_run "could not start the second elasticsearch node"
  _healthy "the two-node elasticsearch cluster" 2
}

# _healthy <what> <nodes>: wait for a green cluster of that many nodes.
_healthy() {
  wait_until 90 "$1" docker exec "$CAP-srv-serving" \
    curl -fsS "http://127.0.0.1:9200/_cluster/health?wait_for_status=green&wait_for_nodes=$2&timeout=1s"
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
