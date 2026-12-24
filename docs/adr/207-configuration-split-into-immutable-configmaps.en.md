---
title: "ADR-207: Configuration split into immutable ConfigMaps, changed by a rolling restart"
tags: [adr, architecture, exporter, helm, deployment, conf.d]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-207: Configuration split into immutable ConfigMaps, changed by a rolling restart

> **Language / 語言：** [中文](./207-configuration-split-into-immutable-configmaps.md) | **English (Current)**

## Status

**Accepted** (2026-12-06)

## Decision

**One command produces threshold-exporter's configuration for Kubernetes: it reads the whole conf.d and splits it into several ConfigMaps (called shards below), each named after a hash of its content, set to `immutable: true` and holding at most 512 KiB of data, and it writes the helm values that list their names. The exporter's pods mount every listed shard through one volume; when content changes the names change, the pod template changes with them, and the Deployment rolls to the new configuration. The chart itself renders no ConfigMap carrying conf.d, and there is no in-place hot reload on Kubernetes.**

Terms:

- **Assembler**: the command that writes the shards and the values, `da-guard confd-split`. `da-guard` is a Go tool shipped in the da-tools image, in the same Go module as the exporter; `make configmap-assemble` runs it too.
- **Immutable ConfigMap**: a ConfigMap with `immutable: true`; once created its content cannot change, only be deleted.
- **Projected volume**: a Kubernetes volume that mounts several sources (here, several ConfigMaps) into one directory. Rule Packs are mounted this way too ([ADR-403](403-operator-native-integration-path.en.md)).
- **Server-side apply**: `kubectl apply --server-side`, where the API server merges the object and records who wrote each field. A client-side apply copies the whole object into an annotation, and annotations are capped at 256 KiB, too small for a 512 KiB shard.
- **ReplicaSet**: the object a Deployment keeps for each version of its pod template; a rollback goes back to one of them.

It comes down to nine things.

1. **The assembler is the only entry point, and the gate before a deploy.** In these cases it writes nothing and names the files:
   - Exit code 2: a file cannot be read, or the exporter cannot decode it (a YAML syntax error, a key repeated in one mapping).
   - Exit code 1: two files declare the same tenant, a single file is over 512 KiB, a path cannot become a legal key (item 9), the tree holds no config file, or a line ends in more than one CR before its LF.

   Listing the files, judging duplicate tenants and forming keys run the code the exporter reads its configuration with, and kubectl is not called, so what a shard holds depends on conf.d alone, not on the machine that runs it. The 512 KiB counts the bytes of the values and is half of Kubernetes' limit on one ConfigMap (1 MiB).

   A shard holds the content with each line-ending CRLF turned into LF, and sizes are counted on that. One commit is split in three places: the developer's working tree (the pre-commit hook), the CI's checkout, and the git objects the generator service reads when tenant-api writes. Their line endings can differ (a Windows clone with `core.autocrlf=true` is CRLF); made uniform, the three split to the same result. A line ending in several CRs cannot be treated this way: YAML reads every CR as a line break and git drops one of them on commit, so one file would have several meanings, and it is refused.
2. **Group boundaries come from the keys; size only decides whether a group is halved.** With the keys sorted, a group ends after every key whose SHA-256, first 16 bits, is 0 modulo 64: 64 files a group on average. A group over 512 KiB is halved at its middle key, again until every shard fits. So changing one file's content usually renames only the shard it is in (others of its group only when the group was halved for size and the change alters how), and adding or removing a file affects only the shards around it.
3. **Names come from the content.** Each shard is named `threshold-config-<hash>`, the hash taken over all of its keys and contents, without the namespace. Unchanged content keeps its name, so a re-run creates no new object.
4. **ConfigMaps first, then the chart.** The assembler writes `configmaps.yaml` (the shards) and `values.yaml` (only the `thresholdConfig.configMaps` list). The deploy step applies the first with server-side apply, then runs `helm upgrade -f` with the second. The other way round, new pods wait in creation and start once the ConfigMaps exist; the risk is `helm upgrade --wait` / `--atomic`, which can time out, and even roll back.
5. **Every reader learns from this list which shards there are, and each shard is required.** The exporter Deployment and the config-validation CronJob (a scheduled job the chart ships, which runs `validate-config` over the mounted configuration) mount a projected volume from the same list, without `optional`: with a shard missing the pod does not start, rather than starting with half the tree. An empty list fails the chart render with a message listing the steps to take.

   The Vector chart's log-projection generator ([ADR-405](405-tenants-query-their-own-logs-on-the-platform.en.md)) runs in Vector's namespace, and a projected volume can only reference ConfigMaps in the pod's own namespace, so it reads through the API: with `logProjectionReader` on, the exporter chart also renders a fixed-name index ConfigMap (default `threshold-config-index`; its key `configmaps.json` is a JSON array of the shard names) and a Role with `get` on the index and on exactly those names, bound across namespaces to the generator's service account. Only the chart that mounts the names knows them, so it is the one that grants the read. The generator refuses a key that appears in two shards.
6. **What makes the rolling restart safe.** The chart defaults to `replicaCount: 2`, fixes `maxUnavailable: 0` and `maxSurge: 1`, and adds a PodDisruptionBudget (a limit on how many pods maintenance may take down at once) when `replicaCount` is above 1. A new pod whose first load fails exits and is never ready; the old pods keep serving, and the rollout stops without rolling back. A single file that cannot be decoded is skipped by the exporter, which still becomes ready, so that mistake has to be stopped before the deploy, by item 1.
7. **Old shards are removed by Kubernetes' garbage collector, kept until the last ReplicaSet that mounted them is gone.** Each exporter pod has an init container (a container that runs to completion before the main one) that adds the pod's ReplicaSet to the `ownerReferences` of every shard it mounts; Kubernetes deletes an object once all its owners are gone. A Deployment keeps only `revisionHistoryLimit` old ReplicaSets (10 by default), so retention is counted in versions, not days.

   Example: version 1 mounts `a` and `b`, version 2 `b` and `c`, version 3 `c` and `d`, with `revisionHistoryLimit: 1`. Once version 3 is out, version 1's ReplicaSet is removed: `a`, owned by it alone, is collected, and `b`, still owned by version 2, stays.

   - **How it is written**: with server-side apply, each ReplicaSet under its own field manager (`da-shard-owner-<ReplicaSet uid>`), so owners accumulate, and the deploy step's re-apply of a shard does not clear them.
   - **Permissions**: the chart creates a ServiceAccount whose token is mounted into the init container only. Its Role may `get` every ReplicaSet in the namespace (their names carry a hash and cannot be listed in advance), and `patch` and `delete` the listed shards. `delete` is there because the `OwnerReferencesPermissionEnforcement` admission control (on by default in OpenShift) lets only those who can delete an object change its `ownerReferences`. It means the init container can delete those shards; without that admission control, `patch` alone can do it too (by writing an owner that does not exist). The chart's egress NetworkPolicy therefore allows the API server's ports (`shardOwner.apiServerEgress`, 443 and 6443 by default).
   - **A failed write does not stop the pod.** Each API call is tried up to three times; after one call has failed all three, the rest are tried once, so that start is not held for minutes. What still fails is logged on one line, and the exit code is 0. The exporter serves the number of shards left without this owner as `da_shard_owner_unowned_shards{replicaset}` (-1 when it cannot be read); the platform alert `ConfigShardsNotOwned` (warning) fires when no pod of a ReplicaSet reports 0.
   - **What the alert means**: those shards lack this owner and go when their other owners do (one with no owner at all stays for good). Running containers are unaffected; a later rollback to this version, or a new pod of it after older ReplicaSets are removed, may not find a shard and wait in creation. Read the init container's log first (`kubectl logs <pod> -c shard-owner`), fix the cause, then restart the Deployment so new pods write the owner again.
   - **False alarm after `kubectl rollout undo`**: the Role lists only the current release's shards, so when the version returned to has a shard not among them, its init container is refused and the alert fires. The owner was written when that version first rolled out (if no alert fired then), so the shard does not go early. Restarting the Deployment alone does not help here, and adds a ReplicaSet that really is not an owner. First run `helm upgrade` with that version's shard list, or `helm rollback` to that version's release, so the Role changes back; then restart the Deployment, because Helm replaces no pod when the pod template is unchanged, and the count of unowned shards is read only when a pod starts.

   The chart value `shardOwner.enabled` (on by default) turns the whole mechanism off; old shards are then yours to clean up.
8. **The other writers and readers.** `da-tools patch-config` edits a file of a local conf.d and does not connect to the cluster; the change goes out through the same deploy flow. When `batch-diagnose` reads the configuration from the API, it reads the list the exporter's Deployment mounts, not the shards a label lists: old shards waiting for collection carry the same label (`dynamic-alerting.io/config-shard`, its value the name prefix), so reading by label would read old values, and the same tenant several times.
9. **Subdirectories travel as path-encoded keys, and the exporter decodes them back into a directory tree when it loads.** conf.d can be hierarchical ([ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)), but a ConfigMap key is flat and cannot hold `/`. So a file in a subdirectory gets its relative path with `/` written as `..` for a key, and a marker key `.da-confd-encoding` (content `path-v1`) is added. Before every scan the exporter decodes the mount's keys into a real directory and reads that; inheritance and hashes come out the same as for the tree read directly.
   - **Encoding rules**: every path segment is non-empty, holds only `[-._a-zA-Z0-9]`, holds no `..`, and neither starts nor ends with `.`; the whole key is at most 253 bytes; no two paths of the set collide when case is ignored. A `..` in a key can then only be a separator, and decoding is unique; what cannot be unique is refused, never guessed.
   - **The marker is the only signal.** A mount without it is copied as it is, so a flat file named `a..b.yaml` is never taken for a directory. A flat tree splits into shards without the marker. The marker goes in the first shard only: when two sources of a projected volume hold the same key, one silently overwrites the other.
   - **The chart decodes by default** (`thresholdConfig.pathEncoded`, the flag `-config-decode-dir`), and both flat and encoded shards work. The decode directory is an emptyDir whose `sizeLimit` the chart works out from the number of shards, with a floor of 16 Mi. Turned off, the exporter reads the mount directly, refuses a mount carrying the marker by name and keeps its previous config (at startup, it fails), rather than reading `finance..db.yaml` as a flat tenant file.
   - **Decoding and reading do not interleave.** The decode directory must be one fixed real directory, because the exporter keeps per-file state by absolute path; only files whose content changed are rewritten. Decoding and reloading share one lock, and when the kubelet updates the mount during a read, the mount is read again, so one load sees one generation. A decode that fails part-way is not followed by a scan; the previous config in memory keeps being served.
   - **Python tools do not decode on their own**: on seeing the marker they call the same Go decoder through `da-guard confd-decode`, and `da-guard parse-tree` refuses a directory carrying the marker by name.

### Example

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

### GitOps tools

With Argo CD or Flux, commit the assembler's output to git; the tool then syncs exactly what review saw. `da-tools init --deploy kustomize` generates this shape: the output sits in `kustomize/base/rendered/`, the namespace and the name prefix are in `da-render.yaml` beside conf.d, and a pre-commit hook re-splits the output; CI re-splits before applying, compares file by file with what is committed, and fails on a difference. When tenant-api writes to such a repo, it puts the shards in the same commit as the conf.d change (the tenant-api chart's `confDir.configSubdir` must point at conf.d). For the steps, see [GitOps CI integration](../scenarios/gitops-ci-integration.en.md) §3.1.

These tools render the chart themselves, so items 4 and 7 are handled by annotations on the shards (see the example above):

- **Order**: Argo CD's `sync-wave: "-1"` syncs the shards before the Deployment. It only saves a wait and is not required (item 4). So Flux gets no extra `dependsOn`, which can also only point at the same kind, while the shards and the exporter usually sit in a Kustomization and a HelmRelease.
- **Old shards are not deleted with git**: when an old shard leaves git, a tool with pruning on deletes it at once, and a version that can still be rolled back to no longer finds it. Argo CD's `Prune=false` and Flux's `prune: disabled` stop that and leave collection to item 7; `IgnoreExtraneous` keeps Argo CD from showing out of sync for as long as an old shard is still there.

## Context

Kubernetes caps one ConfigMap's data at 1 MiB. The platform supports 2500 tenants: about 2 MB estimated from synthetic tenant files (about 0.8 KB each), about 6 MB from the larger example tenant files in the repo (about 2.5 KB). One ConfigMap holds neither.

Splitting is not enough on its own: the readers must know which ConfigMaps there are this time. kustomize's hash suffix only rewrites references inside the same kustomize tree and never reaches the Deployment helm deploys; a list that misses a shard loses those tenants' thresholds, and Kubernetes reports no error. So the shards and the list of them come from one command.

Also, for a `_defaults.yaml` in a subdirectory to take effect in the cluster, the shards have to carry the whole hierarchical tree, which is where item 9 comes from.

## Consequences and known limitations

- **Changing one tenant restarts every exporter pod.** In return a pod has one configuration for its whole life, and no check that all shards belong to one generation is needed. Stable shard boundaries only reduce how many objects are replaced, not the number of restarts.
- **In-place hot reload is left to deployments that mount a directory or a mutable ConfigMap of their own.** The exporter's directory watch and hash comparison stay for them ([ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md) §7); deployed with the chart, each watch round's decode and scan is wasted work: for 1000 keys of about 800 bytes with nothing changed, one round's decode takes about 10 ms and 4 MB of short-lived allocation (`BenchmarkMaterializeUnchanged`).
- **Tenant configuration cannot go in helm values.** `thresholdConfig` takes only `configMaps` and `pathEncoded`; the values schema refuses `tenants`, `defaults`, `existingConfigMap` and the like. For moving from those keys to conf.d, see the [migration guide](../migration-guide.en.md), "The chart no longer renders the ConfigMap".
- **A rollback past the retained ReplicaSets stops.** `kubectl rollout undo` can only return to a retained ReplicaSet, whose shards are all there as long as the owner was written at the time. `helm rollback` follows helm's own release history, counted apart from the ReplicaSets (`kubectl rollout restart` adds only a ReplicaSet, an upgrade that leaves the pod template unchanged only a release), so it can return to a version whose shards are already collected: new pods wait in creation while the old ones keep serving. Before going back to such a version, re-run the assembler on that version's conf.d and apply the result.
- **Deleting or recreating the Deployment takes every shard with it**, the ones in use included: `helm uninstall`, `kubectl delete` and Argo CD's `Replace=true,Force=true` all do. Applied again before that collection finishes, a shard of the same name still carries its vanished owners and can be collected once more. So after deleting the Deployment, delete the shards of its prefix yourself (`kubectl delete configmap -l dynamic-alerting.io/config-shard=<prefix> --wait=true`), then apply the shards again and deploy the chart. Argo CD's `Replace=true,Force=true` applies ConfigMaps before it recreates the Deployment within one sync and cannot avoid that order: if a shard is missing after the sync, sync again (or turn self-heal on).
- **A shard no pod ever mounted is not collected**, for example the ones applied by a deploy that failed before its rollout. To clean up by hand, find by label the shards with no `ownerReferences`, and check that no ReplicaSet refers to them (`kubectl get replicaset -o jsonpath='{..configMap.name}'` lists every name referred to) before deleting: when the init container's write failed, a shard in use can have no `ownerReferences` either.
- **A single file cannot exceed 512 KiB.** The repo's example tenant files are all under 3 KB, so reaching the cap is usually a configuration mistake, not a capacity problem.
- **A GitOps repo carries one more artifact.** Every conf.d change is committed with the re-split output; in return Argo CD and Flux need no plugin.
- **`make sharded-assemble` is something else**: it merges several sources into one conf.d directory and produces no ConfigMap; to deploy the result, run the assembler on that directory.

## Alternatives considered

How to split and how to change the configuration:

| Option | Why not |
|---|---|
| A fixed number of shards updated in place, plus a check that all belong to one generation | The kubelet reads each source from its own cache, so one update can mix old and new and the check is mandatory; the number of shards must also agree across the assembler, the chart and the CronJob |
| Fill 512 KiB in order, then start the next shard | One file growing or shrinking renames every later shard |
| Assign by `hash(path) mod N` | Changing N moves almost every file to another shard; the diff stops being readable |
| Compress the whole tree into `binaryData` | The example conf.d compresses only about 2.5× with gzip; at that ratio a 6 MB tree is still over 1 MiB, and the diff becomes an unreadable binary |
| The exporter reads the ConfigMaps from the API server | One more read path and another set of permissions, and "do all objects belong to one generation" still needs its own answer |
| git-sync, an OCI image volume, an HTTP config bundle | One more component, credential or repository access; image volumes also need a newer Kubernetes |
| An in-cluster controller splits for us (what prometheus-operator does) | One more component to deploy and run; the platform has no operator |

Who produces the shards:

| Option | Why not |
|---|---|
| kustomize's `configMapGenerator` | Its `files:` list is written by hand and drifts from conf.d; it does not split by size; the hash suffix does not reach the Deployment helm deploys, and moving the Deployment into kustomize too still leaves a single ConfigMap under 1 MiB |
| The chart renders the shards from values | The whole tenant configuration goes into values, and the Secret helm stores a release in is under the same 1 MiB limit |
| Python plus `kubectl create configmap` | Listing files, judging duplicate tenants and the key rules each get an implementation parallel to the exporter's; the output format changes with the kubectl version on the customer's machine |

How to carry subdirectories:

| Option | Why not |
|---|---|
| Flatten each tenant's effective config into top-level files at deployment | The cluster no longer reads the files in the repo, and inheritance and hashing need a second implementation on the assembly side, diverging from the exporter's |
| Refuse a hierarchical tree at deployment | It declares the hierarchy undeployable |
| Mount subdirectories through the `path` of ConfigMap `items` | A subdirectory mounted that way is a symlink, and the exporter's scan does not follow directory symlinks |
| Treat the keys as a virtual directory in memory | The reload reads files back from disk by absolute path in several places after the scan, each of which would need rewriting; writing a real directory changes only the step before the scan |

Collecting old shards:

| Option | Why not |
|---|---|
| Keep them a fixed number of days, then delete them in the deploy step | Applying again does not update `creationTimestamp`, so there is nothing to count the days from; how far a rollback reaches is also counted in versions, not time; and the permission to delete by label (`deletecollection`) cannot be limited to names, which amounts to deleting any ConfigMap in the namespace |
| The deploy step (CI) writes the `ownerReferences` | It needs the ReplicaSet's uid, and the ReplicaSet is created only after `helm upgrade`; Argo CD and Flux deploys have no such step either |
| An in-cluster CronJob deletes unreferenced shards | One more resident component with a delete right, which must work out for itself which versions can still be rolled back to, repeating what the Deployment controller already does |

How the log-projection generator reads:

| Option | Why not |
|---|---|
| It mounts the shards too | The generator would have to move into the exporter's namespace, and the Vector chart would own a workload in someone else's namespace |
| Its Role grants by label, or grants `list` | RBAC has no label conditions, and `resourceNames` cannot hold names that change; `list` reads every ConfigMap in that namespace |
| The Vector chart's values carry the shard list too | Every configuration change would need a Vector upgrade as well; miss one and it keeps reading the old one, and nothing at all once the old shards are collected |

## Implementation

- Splitting and encoding: `components/threshold-exporter/app/cmd/da-guard/confd_split.go`, `components/threshold-exporter/app/pkg/confdmount/`
- The exporter's decoding: `components/threshold-exporter/app/config_decode.go`
- Mounts, permissions and the index: `helm/threshold-exporter/templates/`; the init container's script is `helm/threshold-exporter/files/shard-owner.sh`

## Related

- [ADR-403](403-operator-native-integration-path.en.md): Rule Packs mounted through a projected volume.
- [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md): the conf.d directory hierarchy.
- [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md): `_defaults.yaml` inheritance and the dual hash hot reload uses.
- [GitOps deployment guide](../integration/gitops-deployment.en.md): the actual deploy steps.
