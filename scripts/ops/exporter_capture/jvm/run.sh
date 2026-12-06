#!/bin/sh
# Entrypoint of the jvm capture (scripts/ops/exporter_capture/jvm.sh): runs the
# single-file program for whichever metrics library the registry's jars put in
# /jars, on port 9404. G1 with explicit GCs as concurrent cycles, so that every
# collector bean — "G1 Concurrent GC" included — has something to report.
set -eu
if ls /jars/micrometer-core-*.jar >/dev/null 2>&1; then
  src=CapMicrometer.java
else
  src=CapClientJava.java
fi
exec java -XX:+UseG1GC -XX:+ExplicitGCInvokesConcurrent -Xmx256m -cp '/jars/*' "/cap/$src" 9404
