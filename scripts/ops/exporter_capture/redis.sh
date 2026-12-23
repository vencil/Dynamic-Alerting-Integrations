# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the redis pack (the
# contract is in that script's header): the official `redis` image as a
# master/replica pair, redis_exporter pointed at one node of it.
#
# States:
#   primary   the exporter on the master, with the replica attached and online
#             (redis_connected_slave_lag_seconds is reported per replica here)
#   replica   the exporter on the replica, its link to the master up
#   cluster   the exporter on a one-node Redis Cluster that serves every slot
#             (redis_cluster_* exists only on a server started in cluster mode)
#   sentinel  the exporter on a Sentinel that watches the primary
#             (redis_sentinel_* exists only there)

capture_states() {
  printf '%s\n' primary replica cluster sentinel
}

capture_exporter_port() {
  echo 9121
}

capture_server_up() {
  local image=$1 primary="$CAP-srv-primary" replica="$CAP-srv-replica" cluster="$CAP-srv-cluster" sentinel="$CAP-srv-sentinel"
  run_container "$primary" "$image"
  wait_until 60 "the redis primary" docker exec "$primary" redis-cli ping
  run_container "$replica" "$image" redis-server --replicaof "$primary" 6379
  wait_until 60 "the redis replica's link to the primary" \
    sh_in "$replica" 'redis-cli info replication | grep -q "^master_link_status:up"'
  wait_until 30 "the replica as seen by the redis primary" \
    sh_in "$primary" 'redis-cli info replication | grep -q "^slave0:.*state=online"'
  # One write refused for OOM on the primary, so errorstats serves err="OOM"
  # (redis_errors_total{err="OOM"}, which RedisOOMRejectingWrites reads): a
  # 1-byte maxmemory under the default noeviction refuses the SET, then the
  # limit goes back to 0. The count stays until a restart or CONFIG RESETSTAT.
  sh_in "$primary" 'redis-cli config set maxmemory 1 >/dev/null &&
    redis-cli set capture-oom-probe x | grep -q "^OOM" &&
    redis-cli config set maxmemory 0 >/dev/null' \
    || cannot_run "could not make the redis primary refuse one write for OOM"
  run_container "$cluster" "$image" redis-server --cluster-enabled yes
  wait_until 60 "the redis cluster node" docker exec "$cluster" redis-cli ping
  sh_in "$cluster" 'redis-cli cluster addslotsrange 0 16383 | grep -q "^OK"' \
    || cannot_run "could not assign the slots to the redis cluster node"
  wait_until 30 "the redis cluster to be ok" \
    sh_in "$cluster" 'redis-cli cluster info | grep -q "^cluster_state:ok"'
  # A Sentinel rewrites its own configuration file, so it needs one to start.
  run_container "$sentinel" "$image" sh -c "printf '%s\n' \
    'sentinel resolve-hostnames yes' \
    'sentinel monitor capture $primary 6379 1' > /tmp/sentinel.conf &&
    exec redis-server /tmp/sentinel.conf --sentinel"
  wait_until 60 "the redis sentinel" \
    sh_in "$sentinel" 'redis-cli -p 26379 info sentinel | grep -q "^sentinel_masters:1"'
}

# sh_in <container> <script>: a shell pipeline inside the container.
sh_in() {
  docker exec "$1" sh -c "$2"
}

capture_exporter_args() {
  local port=6379
  [ "$1" = sentinel ] && port=26379
  printf '%s\n' -e "REDIS_ADDR=redis://$CAP-srv-$1:$port"
}

capture_scrape_ready() {
  grep -q '^redis_up 1$' "$1"
}
