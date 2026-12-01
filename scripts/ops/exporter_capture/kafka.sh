# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the kafka pack (the
# contract is in that script's header): the official `apache/kafka` image as a
# single KRaft node, a topic with a consumer group that has committed an offset,
# kafka_exporter pointed at it.
#
# States:
#   serving   the node up, the topic `capture-probe` written once and read once
#             by the group `capture-group` — the consumer-group lag the pack
#             reads exists only for a group with a committed offset.

capture_states() {
  printf '%s\n' serving
}

capture_exporter_port() {
  echo 9308
}

# _kafka <container> <tool> <args…>: one of the image's CLI tools.
_kafka() {
  local c=$1 tool=$2
  shift 2
  docker exec "$c" "/opt/kafka/bin/$tool" --bootstrap-server 127.0.0.1:9092 "$@"
}

capture_server_up() {
  local image=$1 server="$CAP-srv-serving"
  # Any KAFKA_* variable replaces the image's whole default config, so the
  # node's KRaft settings are all spelled out; the advertised listener is the
  # container's name, the one address the exporter can reach it by.
  run_container "$server" \
    -e KAFKA_NODE_ID=1 \
    -e KAFKA_PROCESS_ROLES=broker,controller \
    -e KAFKA_LISTENERS=PLAINTEXT://:9092,CONTROLLER://:9093 \
    -e KAFKA_ADVERTISED_LISTENERS="PLAINTEXT://$server:9092" \
    -e KAFKA_CONTROLLER_LISTENER_NAMES=CONTROLLER \
    -e KAFKA_LISTENER_SECURITY_PROTOCOL_MAP=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT \
    -e KAFKA_CONTROLLER_QUORUM_VOTERS=1@localhost:9093 \
    -e KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR=1 \
    -e KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR=1 \
    -e KAFKA_TRANSACTION_STATE_LOG_MIN_ISR=1 \
    -e KAFKA_HEAP_OPTS="-Xmx512m -Xms256m" \
    "$image"
  wait_until 90 "the kafka node" _kafka "$server" kafka-topics.sh --list
  _kafka "$server" kafka-topics.sh --create --topic capture-probe --partitions 2 --replication-factor 1 \
    >/dev/null || cannot_run "could not create the kafka topic"
  echo probe | docker exec -i "$server" /opt/kafka/bin/kafka-console-producer.sh \
    --bootstrap-server 127.0.0.1:9092 --topic capture-probe >/dev/null \
    || cannot_run "could not write to the kafka topic"
  # Reading it as a group commits the group's offset.
  _kafka "$server" kafka-console-consumer.sh --topic capture-probe --group capture-group \
    --from-beginning --max-messages 1 --timeout-ms 60000 >/dev/null \
    || cannot_run "the kafka consumer group could not read the topic"
}

capture_exporter_args() {
  :
}

# The value of the registry's address_flag (--kafka.server): kafka_exporter
# v1.11.0 takes the broker only as that flag (no environment variable), and
# exits at startup when its default `kafka:9092` does not resolve.
capture_server_address() {
  echo "$CAP-srv-$1:9092"
}

capture_scrape_ready() {
  grep -q '^kafka_brokers 1$' "$1"
}
