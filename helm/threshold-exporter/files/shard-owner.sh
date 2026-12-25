# ADR-207 §Decision item 7 (values.yaml shardOwner): add this pod's ReplicaSet to the
# ownerReferences of every shard it mounts, so the garbage collector removes a
# shard once no retained ReplicaSet owns it. Server-side apply with one field
# manager per ReplicaSet: owners accumulate, the same ReplicaSet twice is one
# owner, and the deploy step's re-apply of a shard keeps them.
# Never fails the pod: each API call is tried up to three times (once, after
# one has failed them all), and what
# still failed is written to $STATUS_FILE as one line `<N> <ReplicaSet>` —
# N the number of listed shards this ReplicaSet does not own, all of them
# when it could not be read — which the exporter serves as
# da_shard_owner_unowned_shards{replicaset} (the platform rule pack alerts
# on it).
# A shard this ReplicaSet failed to own is not kept on
# its account: it stays while another ReplicaSet owns it (for good if none
# does) and goes with the last of them. Then a rollback to this ReplicaSet,
# or a new pod of it if older ReplicaSets are pruned while it is current
# (revisionHistoryLimit lowered), finds it missing; running containers keep
# their files. A rerun for an older ReplicaSet (kubectl rollout undo) is
# refused for shards the current Role no longer lists; its first run wrote
# them.
set -u
# try CMD...: run CMD up to $tries times, ${RETRY_DELAY:-2}s apart; its
# status is the last run's. Three tries until one call has failed all of
# them, then one: a failure that outlasts the retries (a refusal by the Role
# or an admission controller, an API server out of reach) is not transient,
# and retrying every shard would hold pod start for minutes (each call can
# wait 10s) while the rollout waits on it.
tries=3
try() {
  n=1
  while :; do
    "$@" && return 0
    [ "$n" -ge "$tries" ] && break
    n=$((n + 1))
    sleep "${RETRY_DELAY:-2}"
  done
  tries=1
  return 1
}
# status N: write `N <ReplicaSet>` to $STATUS_FILE whole (a temporary file
# renamed over it).
status() {
  [ -n "${STATUS_FILE:-}" ] || return 0
  printf '%s %s\n' "$1" "$rs" > "$STATUS_FILE.tmp" && mv -f "$STATUS_FILE.tmp" "$STATUS_FILE" \
    || echo "shard-owner: could not write $STATUS_FILE; the exporter reads -1" >&2
}
# api ARG...: kubectl, given up after 10s (busybox reports that as 143, GNU as
# 124). ⛔ Not by --request-timeout: with it kubectl skips the pod's service
# account and asks localhost:8080 instead.
api() {
  rc=0
  timeout 10 kubectl "$@" || rc=$?
  case $rc in 124 | 143) echo "shard-owner: kubectl $1 got no answer from the API server in 10s" >&2 ;; esac
  return $rc
}
total=0
for cm in $SHARDS; do total=$((total + 1)); done
rs="${DEPLOYMENT}-${POD_TEMPLATE_HASH:-}"
uid=""
if [ -n "${POD_TEMPLATE_HASH:-}" ]; then
  uid=$(try api get replicaset "$rs" -o 'jsonpath={.metadata.uid}') || uid=""
fi
if [ -z "$uid" ]; then
  echo "shard-owner: cannot read ReplicaSet $rs; it does not own this pod's shards, so a rollback to it may find one missing" >&2
  status "$total"
  exit 0
fi
own() {
  printf '{"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"%s","ownerReferences":[{"apiVersion":"apps/v1","kind":"ReplicaSet","name":"%s","uid":"%s"}]}}' "$1" "$rs" "$uid" \
    | api apply --server-side --field-manager="da-shard-owner-$uid" -f - >/dev/null
}
failed=""
unowned=0
for cm in $SHARDS; do
  try own "$cm" || { failed="$failed $cm"; unowned=$((unowned + 1)); }
done
if [ -n "$failed" ]; then
  echo "shard-owner: could not add owner $rs to:$failed; a rollback to it may find them missing" >&2
else
  echo "shard-owner: $rs owns every listed shard"
fi
status "$unowned"
exit 0
