# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the rabbitmq pack
# (the contract is in that script's header). The registry entry has no
# server: the rabbitmq image's own rabbitmq_prometheus plugin serves /metrics,
# so the "exporter" the runtime starts with the entry's flags is the broker.
#
# States:
#   serving   a single broker with one durable queue, declared at boot from a
#             definitions file. The pack's queue rules read per-queue series
#             (`queue!=""`), which exist only for a queue that exists; a broker
#             with no queue serves none, and an empty queue serves them at 0.
#             A second Erlang node is connected to it: the broker lists the
#             nodes it is connected to (erlang_vm_dist_node_state), and a
#             single one lists none.

capture_states() {
  printf '%s\n' serving
}

capture_exporter_port() {
  echo 15692
}

# The registry's `config:` lines (prometheus.return_per_object_metrics), in a
# file the runtime writes: mounted into the image's conf.d, which rabbitmq.conf
# includes. Read before the capture's own file below (lexical order).
capture_config_args() {
  printf '%s\n' -v "$1:/etc/rabbitmq/conf.d/80-registry.conf:ro"
}

# The queue: a definitions file the broker loads at boot, named by one line in
# its conf.d — rabbitmq.conf syntax, so no shell or Erlang quoting is involved.
# The distribution cookie is set explicitly: the image otherwise reads it from
# /var/lib/rabbitmq/.erlang.cookie, which some storage drivers leave
# unreadable (eacces at boot); nothing here talks to the broker over Erlang
# distribution.
capture_exporter_args() {
  local defs="$WORK/rabbitmq.definitions.json" conf="$WORK/rabbitmq.capture.conf"
  printf '%s\n' '{"vhosts":[{"name":"/"}],"queues":[{"name":"capture-probe","vhost":"/","durable":true,"auto_delete":false,"arguments":{}}]}' > "$defs" \
    || cannot_run "could not write $defs"
  printf '%s\n' 'load_definitions = /capture/definitions.json' > "$conf" \
    || cannot_run "could not write $conf"
  chmod 644 "$defs" "$conf" || cannot_run "could not make $defs and $conf readable"
  printf '%s\n' -v "$defs:/capture/definitions.json:ro" \
    -v "$conf:/etc/rabbitmq/conf.d/90-capture.conf:ro" \
    -e "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=-setcookie capture"
}

# The second node: a bare Erlang node in the broker's container, where the
# cookie and the host name resolve without a second broker to cluster. The
# series is about the connection, which is the same one a clustered broker has.
# It retries: the broker takes connections only some seconds after its start.
capture_exporter_started() {
  docker exec -d "$1" sh -c 'exec erl -noinput -sname capture-peer -setcookie capture -eval "
    F = fun(F) -> net_kernel:connect_node(list_to_atom(\"rabbit@$(hostname -s)\")), timer:sleep(1000), F(F) end, F(F)."' \
    || cannot_run "could not start the second erlang node"
}

# Ready once the second node is listed and the declared queue is served per
# queue: that is the definitions loaded and the registry's flag in effect
# (without it the queue families have no `queue` label).
capture_scrape_ready() {
  grep -q '^rabbitmq_queue_messages_ready{.*queue="capture-probe"' "$1" \
    && grep -q '^erlang_vm_dist_node_state{peer="capture-peer@' "$1"
}
