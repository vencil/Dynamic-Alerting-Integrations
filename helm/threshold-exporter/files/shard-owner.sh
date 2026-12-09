# ADR-042 point 7 (values.yaml shardOwner): add this pod's ReplicaSet to the
# ownerReferences of every shard it mounts, so the garbage collector removes a
# shard once no retained ReplicaSet owns it. Server-side apply with one field
# manager per ReplicaSet: owners accumulate, the same ReplicaSet twice is one
# owner, and the deploy step's re-apply of a shard keeps them.
# Never fails the pod: a shard this ReplicaSet failed to own stays while any
# other ReplicaSet owns it (and for good if none does), so the cost of a miss
# is that a later rollback to this ReplicaSet may find it collected, not that
# the running exporter loses its configuration.
set -u
rs="${DEPLOYMENT}-${POD_TEMPLATE_HASH:-}"
uid=""
if [ -n "${POD_TEMPLATE_HASH:-}" ]; then
  uid=$(kubectl get replicaset "$rs" -o 'jsonpath={.metadata.uid}') || uid=""
fi
if [ -z "$uid" ]; then
  echo "shard-owner: cannot read ReplicaSet $rs; it does not own this pod's shards, so a rollback to it may find one collected" >&2
  exit 0
fi
failed=""
for cm in $SHARDS; do
  printf '{"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"%s","ownerReferences":[{"apiVersion":"apps/v1","kind":"ReplicaSet","name":"%s","uid":"%s"}]}}' "$cm" "$rs" "$uid" \
    | kubectl apply --server-side --field-manager="da-shard-owner-$uid" -f - >/dev/null \
    || failed="$failed $cm"
done
if [ -n "$failed" ]; then
  echo "shard-owner: could not add owner $rs to:$failed; a rollback to it may find them collected" >&2
else
  echo "shard-owner: $rs owns every listed shard"
fi
exit 0
