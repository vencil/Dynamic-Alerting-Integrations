---
title: "conf.d Shard Specification"
tags: [architecture, config, exporter, helm, deployment, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# conf.d Shard Specification

> **Language / 語言：** [中文](./conf-d-configmap-shards.md) | **English (Current)**

> ← [Back to the main document](../architecture-and-design.en.md)

The details of splitting conf.d into ConfigMaps, mounting them in the exporter, decoding them and collecting the old ones: how the split works, the encoding rules, the permissions, how to handle the alert and how to clean up by hand. **What was decided and why** is in [ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md); the deploy steps are in the [GitOps deployment guide](../integration/gitops-deployment.en.md).

On this page the "assembler" is the command that writes the shards, `da-guard confd-split`, and a "shard" is each immutable ConfigMap it writes.

Section numbers match the items of ADR-207's Decision: where a code comment says "ADR-207 §Decision item 7", the decision is item 7 of the ADR and the details are §7 here. Items 3, 4, 6 and 8 are in the ADR only.

## 1. What is refused, and line endings

The cases refused, their exit codes and the reason for each are in the [GitOps deployment guide](../integration/gitops-deployment.en.md#split-the-configuration-without-init). Two that table does not list: a key repeated in one mapping is a file the exporter cannot decode (exit code 2); a line ending in more than one CR before its LF is exit code 1, for the reason below.

The 512 KiB counts the bytes of the values and is half of Kubernetes' limit on one ConfigMap (1 MiB).

A shard holds the content with each line-ending CRLF turned into LF, and sizes are counted on that. One commit is split in three places: the developer's working tree (the pre-commit hook), the CI's checkout, and the git objects the generator service reads when tenant-api writes. Their line endings can differ (a Windows clone with `core.autocrlf=true` is CRLF); made uniform, the three split to the same result. A line ending in several CRs cannot be treated this way: YAML reads every CR as a line break and git drops one of them on commit, so one file would have several meanings, and it is refused.

## 2. How the split works

With the keys sorted, a group ends after every key whose SHA-256, first 16 bits, is 0 modulo 64: 64 files a group on average. A group over 512 KiB is halved at its middle key, again until every shard fits. So changing one file's content usually renames only the shard it is in (others of its group only when the group was halved for size and the change alters how), and adding or removing a file affects only the shards around it (when the group was halved, its middle key moves and the whole group may be renamed).

## 5. How the log-projection generator reads the shards

The Vector chart's log-projection generator ([ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.en.md)) runs in Vector's namespace, and a projected volume can only reference ConfigMaps in the pod's own namespace, so it reads through the API: with `logProjectionReader` on, the exporter chart also renders a fixed-name index ConfigMap (default `threshold-config-index`; its key `configmaps.json` is a JSON array of the shard names) and a Role with `get` on the index and on exactly those names, bound across namespaces to the generator's service account. Only the chart that mounts the names knows them, so it is the one that grants the read. The generator refuses a key that appears in two shards.

## 7. Collecting old shards

The owners are written by the exporter pod's init container, which runs the exporter's own image and binary (flag `-own-shards`). The chart value `shardOwner.enabled` (on by default) turns the whole mechanism off; old shards are then yours to clean up.

- **How it is written**: with server-side apply, each ReplicaSet under its own field manager (`da-shard-owner-<ReplicaSet uid>`), so owners accumulate, and the deploy step's re-apply of a shard does not clear them.
- **Permissions**: the chart creates a ServiceAccount whose token is mounted into the init container only. Its Role may `get` every ReplicaSet in the namespace (their names carry a hash and cannot be listed in advance), and `patch` and `delete` the listed shards. `delete` is there because the `OwnerReferencesPermissionEnforcement` admission control (on by default in OpenShift) lets only those who can delete an object change its `ownerReferences`. It means the init container can delete those shards; without that admission control, `patch` alone can do it too (by writing an owner that does not exist). The chart's egress NetworkPolicy therefore allows the API server's ports (`shardOwner.apiServerEgress`, 443 and 6443 by default).
- **A failed write does not stop the pod.** Each API call is tried up to three times; after one call has failed all three, the rest are tried once, so that start is not held for minutes; the whole run takes at most two minutes, and a shard not reached by then counts as left without this owner. Each shard that still fails is logged, and the exit code is 0. The exporter serves the number of shards left without this owner as `da_shard_owner_unowned_shards{replicaset}` (-1 when it cannot be read); the platform alert `ConfigShardsNotOwned` (warning) fires when no pod of a ReplicaSet reports 0.

### The alert ConfigShardsNotOwned

Those shards lack this owner and go when their other owners do (one with no owner at all stays for good). Running containers are unaffected; a later rollback to this version, or a new pod of it after older ReplicaSets are removed, may not find a shard and wait in creation. Read the init container's log first (`kubectl logs <pod> -c shard-owner`), fix the cause, then restart the Deployment so new pods write the owner again.

**False alarm after `kubectl rollout undo`**: the Role lists only the current release's shards, so when the version returned to has a shard not among them, its init container is refused and the alert fires. The owner was written when that version first rolled out (if no alert fired then), so the shard does not go early. Restarting the Deployment alone does not help here, and adds a ReplicaSet that really is not an owner. First run `helm upgrade` with that version's shard list, or `helm rollback` to that version's release, so the Role changes back; then restart the Deployment, because Helm replaces no pod when the pod template is unchanged, and the count of unowned shards is read only when a pod starts.

### Deleting or recreating the Deployment

**Deleting or recreating the Deployment takes every shard with it**, the ones in use included: `helm uninstall`, `kubectl delete` and Argo CD's `Replace=true,Force=true` all do. Applied again before that collection finishes, a shard of the same name still carries its vanished owners and can be collected once more. So after deleting the Deployment, delete the shards of its prefix yourself (`kubectl delete configmap -l dynamic-alerting.io/config-shard=<prefix> --wait=true`), then apply the shards again and deploy the chart. Argo CD's `Replace=true,Force=true` applies ConfigMaps before it recreates the Deployment within one sync and cannot avoid that order: if a shard is missing after the sync, sync again (or turn self-heal on).

### Cleaning up shards without an owner by hand

**A shard no pod ever mounted is not collected**, for example the ones applied by a deploy that failed before its rollout. To clean up by hand, find by label the shards with no `ownerReferences`, and check that no ReplicaSet refers to them (`kubectl get replicaset -o jsonpath='{..configMap.name}'` lists every name referred to) before deleting: when the init container's write failed, a shard in use can have no `ownerReferences` either.

## 9. Encoding and decoding subdirectories

- **Encoding rules**: every path segment is non-empty, holds only `[-._a-zA-Z0-9]`, holds no `..`, and neither starts nor ends with `.`; the whole key is at most 253 bytes; no two paths of the set collide when case is ignored. A `..` in a key can then only be a separator, and decoding is unique; what cannot be unique is refused, never guessed.
- **The marker is the only signal.** A mount without it is copied as it is, so a flat file named `a..b.yaml` is never taken for a directory. A flat tree splits into shards without the marker. The marker goes in the first shard only: when two sources of a projected volume hold the same key, one silently overwrites the other.
- **The chart decodes by default** (`thresholdConfig.pathEncoded`, the flag `-config-decode-dir`), and both flat and encoded shards work. The decode directory is an emptyDir whose `sizeLimit` the chart works out from the number of shards, with a floor of 16 Mi. Turned off, the exporter reads the mount directly, refuses a mount carrying the marker by name and keeps its previous config (at startup, it fails), rather than reading `finance..db.yaml` as a flat tenant file.
- **Decoding and reading do not interleave.** The decode directory must be one fixed real directory, because the exporter keeps per-file state by absolute path; only files whose content changed are rewritten. Decoding and reloading share one lock, and when the kubelet updates the mount during a read, the mount is read again, so one load sees one generation. A decode that fails part-way is not followed by a scan; the previous config in memory keeps being served.
- **Python tools do not decode on their own**: on seeing the marker they call the same Go decoder through `da-guard confd-decode`, and `da-guard parse-tree` refuses a directory carrying the marker by name.

Deployed with the chart, the mounted content never changes, so each watch round's decode and scan is wasted work: for 1000 keys of about 800 bytes with nothing changed, one round's decode takes about 10 ms and 4 MB of short-lived allocation (`BenchmarkMaterializeUnchanged`).

## The objects written

The input is a tree of two files: `_defaults.yaml` at the root and `team/t1.yaml`.

```console
$ da-guard confd-split --config-dir conf.d --out-dir out
{"configmaps":["threshold-config-e2d97acbd4"],"files":2,"manifest":"out/configmaps.yaml","values":"out/values.yaml"}
```

`out/configmaps.yaml` (the values' content left out; several shards are separated by `---`) and `out/values.yaml`:

```yaml
apiVersion: v1
data:
  .da-confd-encoding: path-v1
  _defaults.yaml: |
    # ...
  team..t1.yaml: |
    # ...
immutable: true
kind: ConfigMap
metadata:
  annotations:
    argocd.argoproj.io/compare-options: IgnoreExtraneous
    argocd.argoproj.io/sync-options: ServerSideApply=true,Prune=false
    argocd.argoproj.io/sync-wave: "-1"
    kustomize.toolkit.fluxcd.io/prune: disabled
  labels:
    dynamic-alerting.io/config-shard: threshold-config
  name: threshold-config-e2d97acbd4
  namespace: monitoring
```

```yaml
thresholdConfig:
  configMaps:
    - "threshold-config-e2d97acbd4"
```

The volume the chart renders from this list:

```yaml
- name: config
  projected:
    sources:
    - configMap:
        name: "threshold-config-e2d97acbd4"
```

`--name` changes the name prefix (`threshold-config` by default) and `--namespace` the manifest's namespace (`monitoring` by default), which must be the chart release's.

## GitOps tools

With Argo CD or Flux, commit the assembler's output to git; the tool then syncs exactly what review saw. `da-tools init --deploy kustomize` generates this shape: the output sits in `kustomize/base/rendered/`, the namespace and the name prefix are in `da-render.yaml` beside conf.d, and a pre-commit hook re-splits the output; CI re-splits before applying, compares file by file with what is committed, and fails on a difference. When tenant-api writes to such a repo, it puts the shards in the same commit as the conf.d change (the tenant-api chart's `confDir.configSubdir` must point at conf.d). For the steps, see [GitOps deployment](../integration/gitops-deployment.en.md).

These tools render the chart themselves, so items 4 and 7 of the decision are handled by annotations on the shards (see "The objects written"):

- **Order**: Argo CD's `sync-wave: "-1"` syncs the shards before the Deployment. It only saves a wait and is not required (item 4 of the decision). So Flux gets no extra `dependsOn`, which can also only point at the same kind, while the shards and the exporter usually sit in a Kustomization and a HelmRelease.
- **Old shards are not deleted with git**: when an old shard leaves git, a tool with pruning on deletes it at once, and a version that can still be rolled back to no longer finds it. Argo CD's `Prune=false` and Flux's `prune: disabled` stop that and leave collection to §7; `IgnoreExtraneous` keeps Argo CD from showing out of sync for as long as an old shard is still there.

## Implementation

- Splitting and encoding: `components/threshold-exporter/app/cmd/da-guard/confd_split.go`, `components/threshold-exporter/app/pkg/confdmount/`
- The exporter's decoding: `components/threshold-exporter/app/config_decode.go`
- Mounts, permissions and the index: `helm/threshold-exporter/templates/`; the init container's code is `components/threshold-exporter/app/shard_owner.go`
