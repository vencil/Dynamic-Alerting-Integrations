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

## Decision in brief

**One command produces threshold-exporter's configuration for Kubernetes: it reads the whole conf.d and splits it into several ConfigMaps (called shards below), each named after a hash of its content, set to `immutable: true` and holding at most 512 KiB of data, and it writes the helm values that list their names. The exporter's pods mount every listed shard through one volume; when content changes the names change, the pod template changes with them, and the Deployment rolls to the new configuration. The chart itself renders no ConfigMap carrying conf.d, and there is no in-place hot reload on Kubernetes.**

## Background

Kubernetes caps one ConfigMap's data at 1 MiB. The platform supports 2500 tenants: about 2 MB estimated from synthetic tenant files (about 0.8 KB each), about 6 MB from the larger example tenant files in the repo (about 2.5 KB). One ConfigMap holds neither.

Splitting is not enough on its own: the readers must know which ConfigMaps there are this time. kustomize's hash suffix only rewrites references inside the same kustomize tree and never reaches the Deployment helm deploys; a list that misses a shard loses those tenants' thresholds, and Kubernetes reports no error. So the shards and the list of them come from one command.

Also, for a `_defaults.yaml` in a subdirectory to take effect in the cluster, the shards have to carry the whole hierarchical tree, which is where item 9 of the decision comes from.

## Decision

Terms:

- **Assembler**: the command that writes the shards and the values, `da-guard confd-split`. `da-guard` is a Go tool shipped in the da-tools image, in the same Go module as the exporter; `make configmap-assemble` runs it too.
- **Immutable ConfigMap**: a ConfigMap with `immutable: true`; once created its content cannot change, only be deleted.
- **Projected volume**: a Kubernetes volume that mounts several sources (here, several ConfigMaps) into one directory. Rule Packs are mounted this way too ([ADR-403](403-operator-native-integration-path.en.md)).
- **Server-side apply**: `kubectl apply --server-side`, where the API server merges the object and records who wrote each field. A client-side apply copies the whole object into an annotation, and annotations are capped at 256 KiB, too small for a 512 KiB shard.
- **ReplicaSet**: the object a Deployment keeps for each version of its pod template; a rollback goes back to one of them.

It comes down to nine things.

1. **The assembler is the only entry point, and the gate before a deploy.** When part of the tree cannot be read, two files declare the same tenant, a single file is too large or a path cannot become a legal key, it writes nothing and names the files. Listing the files, judging duplicate tenants and forming keys run the code the exporter reads its configuration with, kubectl is not called, and line endings all become LF, so one commit splits to the same result in the developer's working tree, in CI and in tenant-api ([details](../design/conf-d-configmap-shards.en.md#1-what-is-refused-and-line-endings)).
2. **Group boundaries come from the keys; size only decides whether a group is halved.** So changing one file's content usually renames only the shard it is in, and adding or removing a file affects only the shards around it (possibly its whole group, when the group was halved), not the whole sequence ([how](../design/conf-d-configmap-shards.en.md#2-how-the-split-works)).
3. **Names come from the content.** Each shard is named `threshold-config-<hash>`, the hash taken over all of its keys and contents, without the namespace. Unchanged content keeps its name, so a re-run creates no new object.
4. **ConfigMaps first, then the chart.** The assembler writes `configmaps.yaml` (the shards) and `values.yaml` (only the `thresholdConfig.configMaps` list). The deploy step applies the first with server-side apply, then runs `helm upgrade -f` with the second. The other way round, new pods wait in creation and start once the ConfigMaps exist; the risk is `helm upgrade --wait` / `--atomic`, which can time out, and even roll back.
5. **Every reader learns from this list which shards there are, and each shard is required.** The exporter Deployment and the config-validation CronJob (a scheduled job the chart ships, which runs `validate-config` over the mounted configuration) mount a projected volume from the same list, without `optional`: with a shard missing the pod does not start, rather than starting with half the tree. An empty list fails the chart render with a message listing the steps to take.

   The log-projection generator ([ADR-405](405-tenants-query-their-own-logs-on-the-platform.en.md)) runs in another namespace and cannot mount the shards, so it reads through the API: the exporter chart also renders a fixed-name index, and a Role that may read only the index and those shards. Only the chart that mounts the names knows them, so it is the one that grants the read ([details](../design/conf-d-configmap-shards.en.md#5-how-the-log-projection-generator-reads-the-shards)).
6. **What makes the rolling restart safe.** The chart defaults to `replicaCount: 2`, fixes `maxUnavailable: 0` and `maxSurge: 1`, and adds a PodDisruptionBudget (a limit on how many pods maintenance may take down at once) when `replicaCount` is above 1. A new pod whose first load fails exits and is never ready; the old pods keep serving, and the rollout stops without rolling back. A single file that cannot be decoded is skipped by the exporter, which still becomes ready, so that mistake has to be stopped before the deploy, by item 1.
7. **Old shards are removed by Kubernetes' garbage collector, kept until the last ReplicaSet that mounted them is gone.** Each exporter pod has an init container (a container that runs to completion before the main one) that adds the pod's ReplicaSet to the `ownerReferences` of every shard it mounts; Kubernetes deletes an object once all its owners are gone. A Deployment keeps only `revisionHistoryLimit` old ReplicaSets (10 by default), so retention is counted in versions, not days.

   Example: version 1 mounts `a` and `b`, version 2 `b` and `c`, version 3 `c` and `d`, with `revisionHistoryLimit: 1`. Once version 3 is out, version 1's ReplicaSet is removed: `a`, owned by it alone, is collected, and `b`, still owned by version 2, stays.

   - **The cost is an init container that can delete those shards.** Writing an owner needs `patch` on the listed shards, and in environments such as OpenShift `delete` as well. The token is mounted into the init container only.
   - **A failed write does not stop the pod**; the alert `ConfigShardsNotOwned` reports it instead: those shards may go earlier than expected, and a rollback to this version would not find them.

   For the permissions, how it is written, how to handle the alert and the false alarm after `kubectl rollout undo`, see [§7 of the specification](../design/conf-d-configmap-shards.en.md#7-collecting-old-shards).
8. **The other writers and readers.** `da-tools patch-config` edits a file of a local conf.d and does not connect to the cluster; the change goes out through the same deploy flow. When `batch-diagnose` reads the configuration from the API, it reads the list the exporter's Deployment mounts, not the shards a label lists: old shards waiting for collection carry the same label (`dynamic-alerting.io/config-shard`, its value the name prefix), so reading by label would read old values, and the same tenant several times.
9. **Subdirectories travel as path-encoded keys, and the exporter decodes them back into a directory tree when it loads.** conf.d can be hierarchical ([ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)), but a ConfigMap key is flat and cannot hold `/`. So a file in a subdirectory gets its relative path with `/` written as `..` for a key, and a marker key `.da-confd-encoding` (content `path-v1`) is added. Before every scan the exporter decodes the mount's keys into a real directory and reads that; inheritance and hashes come out the same as for the tree read directly.
   - **What does not decode to one unique path is refused, never guessed.** The marker is the only signal: a mount without it is copied as it is, so a flat file named `a..b.yaml` is never taken for a directory.
   - **One load sees one generation.** A decode that fails part-way is not followed by a scan; the previous config in memory keeps being served.
   - **There is one decoder.** On seeing the marker, Python tools call the same Go code.

   For the encoding rules, what happens with decoding turned off and the size of the decode directory, see [§9 of the specification](../design/conf-d-configmap-shards.en.md#9-encoding-and-decoding-subdirectories).

### Example

The input is a tree of two files: `_defaults.yaml` at the root and `team/t1.yaml`.

```console
$ da-guard confd-split --config-dir conf.d --out-dir out
{"configmaps":["threshold-config-e2d97acbd4"],"files":2,"manifest":"out/configmaps.yaml","values":"out/values.yaml"}
```

In the shard, `team/t1.yaml` has the key `team..t1.yaml` (item 9). `out/values.yaml` is the list handed to the chart, which renders the mount from it:

```yaml
thresholdConfig:
  configMaps:
    - "threshold-config-e2d97acbd4"
```

For the full ConfigMap and the mount, see ["The objects written"](../design/conf-d-configmap-shards.en.md#the-objects-written) in the specification.

### GitOps tools

With Argo CD or Flux, commit the assembler's output to git; the tool then syncs exactly what review saw, and CI re-splits it and fails on a difference. When an old shard leaves git, these tools are kept from deleting it with it, or a version that can still be rolled back to would no longer find it; collection stays with item 7. Annotations on the shards do this; see ["GitOps tools"](../design/conf-d-configmap-shards.en.md#gitops-tools) in the specification.

## Consequences and known limitations

- **Changing one tenant restarts every exporter pod.** In return a pod has one configuration for its whole life, and no check that all shards belong to one generation is needed. Stable shard boundaries only reduce how many objects are replaced, not the number of restarts.
- **In-place hot reload is left to deployments that mount a directory or a mutable ConfigMap of their own.** The exporter's directory watch and hash comparison stay for them ([ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md) §7); deployed with the chart, every watch round is wasted work, at a small cost ([measured](../design/conf-d-configmap-shards.en.md#9-encoding-and-decoding-subdirectories)).
- **Tenant configuration cannot go in helm values.** `thresholdConfig` takes only `configMaps` and `pathEncoded`; the values schema refuses `tenants`, `defaults`, `existingConfigMap` and the like. For moving from those keys to conf.d, see [moving from an older chart to shards](../integration/gitops-deployment.en.md#moving-from-an-older-chart-to-shards).
- **A rollback past the retained ReplicaSets stops.** `kubectl rollout undo` can only return to a retained ReplicaSet, whose shards are all there as long as the owner was written at the time. `helm rollback` follows helm's own release history, counted apart from the ReplicaSets (`kubectl rollout restart` adds only a ReplicaSet, an upgrade that leaves the pod template unchanged only a release), so it can return to a version whose shards are already collected: new pods wait in creation while the old ones keep serving. Before going back to such a version, re-run the assembler on that version's conf.d and apply the result.
- **Deleting or recreating the Deployment takes every shard with it**, the ones in use included: `helm uninstall`, `kubectl delete` and Argo CD's `Replace=true,Force=true` all do. Applied again before that collection finishes, a shard of the same name can be collected once more, so follow the order in [§7 of the specification](../design/conf-d-configmap-shards.en.md#deleting-or-recreating-the-deployment).
- **A shard no pod ever mounted is not collected**, for example the ones applied by a deploy that failed before its rollout; [clean it up by hand](../design/conf-d-configmap-shards.en.md#cleaning-up-shards-without-an-owner-by-hand).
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

## Related

- [conf.d shard specification](../design/conf-d-configmap-shards.en.md): how the split works, encoding rules, permissions, handling the alert, cleaning up by hand, and where the code is.
- [ADR-403](403-operator-native-integration-path.en.md): Rule Packs mounted through a projected volume.
- [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md): the conf.d directory hierarchy.
- [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md): `_defaults.yaml` inheritance and the dual hash hot reload uses.
- [GitOps deployment guide](../integration/gitops-deployment.en.md): the actual deploy steps.
