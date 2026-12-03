# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the jvm pack (the
# contract is in that script's header). The pack's metrics come from a library
# inside the application, not from an exporter process: the image is a JDK,
# the registry's jars are the library, and jvm/ holds the application — one
# single-file program per library (CapClientJava.java, CapMicrometer.java)
# that registers the library's JVM metrics, serves them on /metrics and makes
# garbage. jvm/run.sh picks the program by the jars it finds.
#
# State:
#   serving   every collector of G1 has run, its concurrent cycles included

capture_states() {
  echo serving
}

capture_exporter_port() {
  echo 9404
}

capture_jars_args() {
  printf '%s\n' -v "$1:/jars:ro" -v "$ROOT/scripts/ops/exporter_capture/jvm:/cap:ro" \
    --entrypoint /cap/run.sh
}

capture_exporter_args() {
  :
}

# Ready once G1's concurrent cycle has been counted: either library names the
# bean "G1 Concurrent GC" (client_java in jvm_gc_collection_seconds, Micrometer
# in jvm_gc_concurrent_phase_time_seconds), and by then the young and old
# collections have run too.
capture_scrape_ready() {
  grep -qE '^jvm_gc_[a-z_]+_seconds_count\{[^}]*gc="G1 Concurrent GC"[^}]*\} [1-9]' "$1"
}
