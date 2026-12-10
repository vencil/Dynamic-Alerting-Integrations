# ADR-042 point 7 (values.yaml shardOwner): add this pod's ReplicaSet to the
# ownerReferences of every shard it mounts, so the garbage collector removes a
# shard once no retained ReplicaSet owns it. Server-side apply with one field
# manager per ReplicaSet: owners accumulate, the same ReplicaSet twice is one
# owner, and the deploy step's re-apply of a shard keeps them.
# Never fails the pod. A shard this ReplicaSet failed to own is not kept on
# its account: it stays while another ReplicaSet owns it (for good if none
# does) and goes with the last of them. Then a rollback to this ReplicaSet,
# or a new pod of it if older ReplicaSets are pruned while it is current
# (revisionHistoryLimit lowered), finds it missing; running containers keep
# their files. A rerun for an older ReplicaSet (kubectl rollout undo) is
# refused for shards the current Role no longer lists; its first run wrote
# them.
set -u
rs="${DEPLOYMENT}-${POD_TEMPLATE_HASH:-}"
uid=""
if [ -n "${POD_TEMPLATE_HASH:-}" ]; then
  uid=$(kubectl --request-timeout=10s get replicaset "$rs" -o 'jsonpath={.metadata.uid}') || uid=""
fi
if [ -z "$uid" ]; then
  echo "shard-owner: cannot read ReplicaSet $rs; it does not own this pod's shards, so a rollback to it may find one missing" >&2
  exit 0
fi
failed=""
for cm in $SHARDS; do
  printf '{"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"%s","ownerReferences":[{"apiVersion":"apps/v1","kind":"ReplicaSet","name":"%s","uid":"%s"}]}}' "$cm" "$rs" "$uid" \
    | kubectl --request-timeout=10s apply --server-side --field-manager="da-shard-owner-$uid" -f - >/dev/null \
    || failed="$failed $cm"
done
if [ -n "$failed" ]; then
  echo "shard-owner: could not add owner $rs to:$failed; a rollback to it may find them missing" >&2
else
  echo "shard-owner: $rs owns every listed shard"
fi
exit 0
