---
title: "ADR-042: Configuration split into immutable ConfigMaps, changed by a rolling restart"
tags: [adr, architecture, exporter, helm, deployment, conf.d]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-042: Configuration split into immutable ConfigMaps, changed by a rolling restart

> **Language / 語言：** [中文](./042-immutable-configmap-shards.md) | **English (Current)**

## Status

✅ **Accepted** (2026-12-06); revised 2026-12-07: the assembler is a subcommand, `confd-split`, of the Go tool `da-guard`, and the Python `configmap_assemble.py` retires together with the single-ConfigMap output. Revised 2026-12-09: Vector's log-projection generator does not mount the shards; it reads them through an index ConfigMap the exporter chart renders (see item 5); old shards are not kept for a number of days and then deleted by the deploy step, but owned by the ReplicaSets that mount them and removed by Kubernetes' garbage collector (see item 7). Revised 2026-12-10: readers read the list the exporter's Deployment mounts, not the shards a label lists (see item 8). Revised 2026-12-11: GitOps shards are not ordered with Flux `dependsOn`, since a pod waits for the ConfigMaps it mounts (see the Argo CD and Flux paragraph below); the `--deploy kustomize` base commits the assembler's output. Revised 2026-12-12: the chart no longer renders a ConfigMap of its own, and the list is required (see item 5 and the "breaking" paragraph). Revised 2026-12-13: a shard holds the bytes with line endings normalized, and the per-file cap is on the normalized size (see item 1). Revised 2026-12-13: a failure to add the owner has a metric and an alert (item 7). Implemented: every part of this record is merged to main; the threshold-exporter chart, `da-tools`, the exporter image and the tenant-api image (item 5's log-projection generator) still await a release cut together. [ADR-016](016-conf-d-directory-hierarchy-mixed-mode.en.md) §Decision item 5 and [ADR-017](017-defaults-yaml-inheritance-dual-hash.en.md) have been revised to match where they describe hot reload on Kubernetes.

## Decision

**threshold-exporter's configuration on Kubernetes is produced by one entry point, the assembler: it reads the whole conf.d and splits it into several ConfigMaps named by a hash of their content, each set `immutable: true` and holding at most 512 KiB of data, and it writes a helm values fragment listing those names. Every in-cluster component that reads the configuration mounts all listed ConfigMaps through one projected volume; a new name changes the pod spec, and the Deployment's rolling restart brings in the new configuration. The kustomize `configMapGenerator` and the chart's ConfigMap rendered from values are retired.**

Terms:

- **Assembler**: the command that writes the shards and the values fragment, `da-guard confd-split`. `da-guard` is a Go tool shipped in the da-tools image, in the same Go module as the exporter.
- **Immutable ConfigMap**: a ConfigMap with `immutable: true`. Once created its content cannot change, only be deleted; the kubelet stops tracking it.
- **Projected volume**: a Kubernetes volume that mounts several sources (here, several ConfigMaps) into one directory. The platform's Rule Packs are mounted this way already ([ADR-008](008-operator-native-integration-path.en.md)).
- **Rolling restart**: once a Deployment's pod template changes, Kubernetes replaces the old pods with new ones, one by one.
- **Server-side apply**: `kubectl apply --server-side`, where the API server merges the object and records who owns each field.
- **PodDisruptionBudget**: an object that limits how many pods may be taken down for maintenance at once.
- **config-validation CronJob**: the scheduled job the chart ships, which runs `validate-config` over the mounted configuration.

It comes down to eight things.

1. **The assembler is the only entry point, and the parse gate.** It reads the whole conf.d and forms keys with the path encoding of [ADR-016](016-conf-d-directory-hierarchy-mixed-mode.en.md) §Decision item 5. A file the exporter cannot read (a YAML syntax error, a key written twice in one mapping) is exit 2 naming that file, and nothing is written: the refusal every conf.d tool shares. Two files declaring the same tenant, or a single file over 512 KiB, is exit 1 naming them, again with nothing written. Listing the files, judging duplicate tenants and forming keys all run the code the exporter reads its configuration with; names, labels and keys are checked with Kubernetes' own validation (`k8s.io/apimachinery`); the manifest is serialized with the library kubectl writes YAML with (`sigs.k8s.io/yaml`), and kubectl is not called. So what a shard holds depends on conf.d alone, not on which kubectl the machine running it has. The 512 KiB counts the bytes of the values, the way Kubernetes validates a ConfigMap's size. A value is the bytes read with their line endings normalized: a CRLF becomes LF, and a CR not followed by LF stays; a file with a line that ends in more than one CR before its LF is exit 1, naming it, nothing written — YAML reads every CR as a line break, and git drops one CR before an LF when it commits a text file, so the file says one thing in the working tree and another in the commit, and one LF would be a third (two distinct tenant IDs can become one); it is stopped at the source; the 512 KiB is measured on the normalized size too, the error message says so, and it also gives the size as read when that differs. Why: one commit is split in three places — the developer's working tree (the pre-commit hook), the CI's checkout, and the git objects the generator service reads for a judgement request that asks for `render`, which is how tenant-api puts the split in the same commit as each write's conf.d change (not item 5's log-projection generator) — and their line endings can differ (a Windows clone with `core.autocrlf=true` is CRLF); normalized, the three split to the same shards.
2. **Group boundaries come from the keys; size only decides whether a group is halved.** With the keys sorted, a group ends after every key whose SHA-256, first 16 bits, is 0 modulo 64: 64 files a group on average. A group over 512 KiB is split in two at its middle key, again until no shard is. Because a group boundary depends only on keys, changing one file's content renames only shards in the same group of keys: usually just the one it is in, and the group's others only when the group was halved for exceeding 512 KiB and the change alters how it is halved. Adding or removing a file touches only the shards around it. The path encoding's marker key (`.da-confd-encoding`) goes in the first shard only: when two sources of a projected volume hold the same key, one silently overwrites the other.
3. **Names come from the content.** Each shard is named `threshold-config-<hash>`, the hash taken over all of the shard's keys and contents, sorted. A shard whose content did not change keeps its name, so re-running the assembler creates no new object.
4. **A helm values fragment; ConfigMaps first, then the upgrade.** The assembler also writes a values file holding only `thresholdConfig.configMaps: [<name>, …]`. The deploy step creates those ConfigMaps with server-side apply first, then runs `helm upgrade -f <that file>`. The other way round, new pods wait in creation and start once the ConfigMaps exist; the risk is `helm upgrade --wait` / `--atomic`, which can time out, and roll back.
5. **Every reader mounts the same projected volume, and every source is required.** The exporter Deployment and the config-validation CronJob both mount a projected volume from this list, one source per name, none `optional`. With a shard missing the pod does not start, rather than starting with half the tree. An empty list fails the chart render with a message naming the three steps: assemble, apply, upgrade; the chart itself renders no ConfigMap carrying conf.d. The `checksum/config` annotation goes: the names carry the hash. The Vector chart's log-projection generator runs in Vector's namespace, and a projected volume can only reference ConfigMaps in the pod's own namespace, so it does not mount them; it reads them through the API. With `logProjectionReader` on, the exporter chart also renders a fixed-name index ConfigMap (default `threshold-config-index`; its key `configmaps.json` is a JSON array of the mounted names, in mount order) and a Role with `get` on the index and on exactly those names, bound across namespaces to the generator's service account. The generator reads the index, then each listed ConfigMap, and refuses a key present in two of them. Only the chart that mounts the names can write them, so it is the one that grants the read. The emptyDir the exporter decodes into gets a `sizeLimit` the chart works out from the list's length, with a floor of 16 Mi.
6. **What makes the rolling restart safe.** The chart's default `replicaCount: 2`, the template's fixed `maxUnavailable: 0` and `maxSurge: 1`, and the PodDisruptionBudget rendered when `replicaCount > 1` stay. A new pod whose first load fails exits, restarts over and over and is never ready; the old pods stay, because of `maxUnavailable: 0`, and keep serving, and the rollout stops there until its deadline, without rolling back. A single file that fails to parse is skipped by the exporter, which still becomes ready; item 1 stops that before the deploy.
7. **Old shards are removed by Kubernetes' garbage collector, kept as long as the ReplicaSets that mount them.** The assembler labels every shard `dynamic-alerting.io/config-shard`, its value the name prefix (`threshold-config` by default). Each exporter pod has an init container (a container that runs to completion before the main one) that adds the pod's ReplicaSet (the object a Deployment keeps for each version of its pod template) to the `ownerReferences` of every shard the pod mounts. The garbage collector deletes an object once all its owners are gone, so a shard goes when the last ReplicaSet that mounted it is removed by the Deployment's `revisionHistoryLimit` (10 by default). `kubectl rollout undo` can only return to a retained ReplicaSet, so every rollback it can do finds its shards. `helm rollback` (the Deployment is helm's, so this is the main way to roll back) follows helm's own release history (`--history-max`, 10 by default), which is counted apart from the ReplicaSets: `kubectl rollout restart` adds a ReplicaSet and no release, and an upgrade that leaves the pod template unchanged adds a release and no ReplicaSet. Before going back to a release whose ReplicaSet is gone, re-run that version's assembler and apply its shards again (see the consequences below). Retention is counted in versions, not days.

   How: the owner is written with server-side apply, each ReplicaSet under its own field manager (`da-shard-owner-<ReplicaSet uid>`), so owners accumulate; pods of the same ReplicaSet rewrite the same entry; the deploy step's re-apply of a shard carries no `ownerReferences` and does not clear them. Permissions: the chart creates a ServiceAccount whose Role may only `get` ReplicaSets (a ReplicaSet's name carries a hash and cannot be listed in advance, so this covers every ReplicaSet in the namespace and can read their pod templates) and `patch` and `delete` the listed names. `delete` is what Kubernetes' `OwnerReferencesPermissionEnforcement` admission control (on by default in OpenShift) requires for a change to `ownerReferences`, and without it every write is refused. It lets the init container delete those shards directly; on a cluster without that admission control, `patch` alone can already get them deleted, by naming an owner that does not exist. Its token is mounted into the init container only, never into the exporter. The chart's egress NetworkPolicy also allows the API server's ports (`shardOwner.apiServerEgress`, 443 and 6443 by default). The init container tries each API call up to three times (once, after one call has failed all three: that failure is not transient, and pod start is not held for minutes); on an error that remains it logs a line and exits 0, so the pod still starts, and writes the number of shards it could not own and the ReplicaSet to an emptyDir it shares with the exporter, which reads it at start and serves `da_shard_owner_unowned_shards{replicaset}` (-1 when it cannot be read); the platform alert `ConfigShardsNotOwned` (warning) fires when no pod of a ReplicaSet reports 0. What a missing owner means: those shards lack this owner and stay while other owners keep them (for good if none does) and go with the last of them; then a later rollback to this version, or a new pod of it if older ReplicaSets are pruned while it is current (for example by lowering `revisionHistoryLimit`), finds them missing, while running containers are unaffected. The chart value `shardOwner.enabled` (on by default) turns it off; it acts only with a shard list.

   Example: version 1 mounts `a` and `b`, version 2 `b` and `c`, version 3 `c` and `d`, with `revisionHistoryLimit: 1`. Once version 3 is out, version 1's ReplicaSet is removed: `a`, owned by it alone, is collected, and `b`, still owned by version 2, stays. Lowering the limit to 0 removes version 2 and collects `b`; deleting the Deployment collects the rest.

8. **The other writers and readers.** `da-tools patch-config` does not patch the ConfigMap (it is immutable and its name is not fixed); it changes the conf.d file, which goes out through the same deploy flow. The command-line tool that reads the configuration from the API (`batch_diagnose`) does not read the fixed name `threshold-config`: it reads the list of ConfigMaps that the exporter's Deployment mounts as its `config` volume, not the shards item 7's label lists. Old shards waiting for garbage collection carry the same label, so reading by label would read old values, and the same tenant several times. It reads the pod template, so during a rollout it reads the new version's list. `analyze_rule_pack_gaps` and `gitops-check` read only local files and are not affected.

Writing the shards (a tree of two files, the name following their content; `out/configmaps.yaml` holds each shard's manifest, separated by `---` when there are several):

```console
$ da-guard confd-split --config-dir conf.d --out-dir out
{"configmaps":["threshold-config-e2d97acbd4"],"files":2,"manifest":"out/configmaps.yaml","values":"out/values.yaml"}
```

`--name` changes the name prefix (`threshold-config` by default) and `--namespace` the manifest's namespace (`monitoring` by default); the namespace is not hashed, so changing it keeps the names.

The shape of the deploy step (the values fragment is the format the assembler writes, and the volume is the shape the chart renders from it; the shard names are made up):

```yaml
# the values fragment the assembler writes
thresholdConfig:
  configMaps:
    - "threshold-config-3f9a1c2b7d"
    - "threshold-config-8e04d6a1f2"

# the volume the chart renders
volumes:
  - name: config
    projected:
      sources:
        - configMap: {name: threshold-config-3f9a1c2b7d}
        - configMap: {name: threshold-config-8e04d6a1f2}
```

### GitOps tools

Users of Argo CD or Flux commit the assembler's output (each shard's manifest and the values fragment) to git; CI re-runs the assembler and blocks when the output and conf.d disagree. `da-tools init --deploy kustomize` generates this shape: the output sits in `kustomize/base/rendered/`, the base lists only its `configmaps.yaml`, and a pre-commit hook re-splits it. These tools render the chart themselves and run no `helm upgrade`, so items 4 and 7 are done this way:

- **ConfigMaps first.** The assembler gives the shards Argo CD's `argocd.argoproj.io/sync-wave: "-1"`, so they sync before the Deployment. That order only saves a wait and is not required: a new pod from a Deployment that arrives first stays in creation until the ConfigMaps exist and then starts on its own, while the old pods keep serving (item 4). So Flux gets no extra `dependsOn`: it can only point at the same kind (a Kustomization at a Kustomization, a HelmRelease at a HelmRelease), and the shards and the exporter usually sit in a Kustomization and a HelmRelease.
- **Old shards are not pruned at once.** When an old shard leaves git, a tool with pruning on deletes it at once, and with pruning off never does. The assembler gives the shards Argo CD's `argocd.argoproj.io/sync-options: ServerSideApply=true,Prune=false` (several options are comma-separated in one annotation) with `argocd.argoproj.io/compare-options: IgnoreExtraneous` (with `Prune=false` alone, Argo CD shows the application out of sync for as long as an old shard is still in the cluster), and Flux's `kustomize.toolkit.fluxcd.io/prune: disabled`; item 7's garbage collection removes them.

## Context

Kubernetes caps one ConfigMap's data at 1 MiB. Before the shards, the whole conf.d went into a single ConfigMap:

- `make configmap-assemble` wrote one ConfigMap and refused when the total exceeded 1 MiB.
- The kustomize base `da-tools init --deploy kustomize` wrote had one `configMapGenerator` (`disableNameSuffixHash: true`, so the name was always `threshold-config`); the exporter's Deployment came from the helm chart, which pointed at that name through `thresholdConfig.existingConfigMap`.
- Deployed with helm, the chart rendered its own `threshold-config` from values.

At the size of the synthetic tenant configuration, about 0.8 KB a tenant, 1 MiB holds about 1300 tenants; the platform's capacity target is 2500 tenants, about 2 MB. Estimated from the repo's example files, 2500 tenants come to about 6 MB. One ConfigMap cannot hold that.

Splitting one ConfigMap into several is not enough on its own. kustomize's hash suffix only rewrites references inside the same kustomize tree, so it never reaches the Deployment helm deploys; and one `configMapGenerator` makes one object, never split by size. The shards and "the readers know which shards there are" must therefore come from one place, which is why items 1 and 4 have the assembler produce both.

## Consequences and known limitations

- **No in-place hot reload on Kubernetes.** A configuration change is a rolling restart. The exporter's directory watch and SHA-256 comparison stay: a local directory mount still hot-reloads; on Kubernetes a pod's configuration does not change during its life, and each watch round's decode and scan is wasted work there.
- **A pod never reads two generations of configuration.** Immutable shards do not change during the pod's life, so no separate check that all shards belong to one generation is needed.
- **Changing one tenant still restarts every pod.** Stable shard boundaries only save objects and collection; the number of rolling restarts is the same.
- **Breaking.** Who is affected:
  - Users who keep tenant configuration in helm values (`thresholdConfig.defaults` and the like): write it in conf.d's `_defaults.yaml` and tenant files instead. `thresholdConfig.defaults`, `dimensions`, `state_filters`, `optional_overrides`, `max_metrics_per_tenant` and `tenants` are removed from the chart, and the values schema refuses them by name; the `threshold-config` the old chart rendered in the cluster is itself a conf.d and can be dumped as the starting point ([migration guide](../migration-guide.en.md), "The chart no longer renders the ConfigMap").
  - Users of `thresholdConfig.existingConfigMap` or the kustomize base: use the list the assembler writes; `existingConfigMap` is removed too.
  - Users who change the ConfigMap in place with `patch-config`: change the conf.d file instead.
  - Users with Vector's log-projection on: `logProjection.confd.configMapName` is replaced by `logProjection.confd.indexName`, and the threshold-exporter chart needs `logProjectionReader.enabled` with `logProjectionReader.namespace` set to the Vector release's namespace.
- **`gitops-check --kustomize-base` is removed.** It checked for conf.d files missing from kustomize's `files:` list; the assembler reads the whole tree, so that drift no longer exists. Committed output that disagrees with conf.d is blocked by CI re-splitting and comparing instead.
- **A rollback past the retained ReplicaSets fails.** Helm's release history can reach further than the ReplicaSets. Rolled back to a version whose ReplicaSet is gone, its shards may have been collected and the new pods wait in creation; the old pods stay, because of `maxUnavailable: 0`, so service continues, but the rollout stops. To roll back further, re-run that version's assembler to recreate its ConfigMaps first. Lowering `revisionHistoryLimit` shortens this reach as well.
- **Deleting or recreating the Deployment takes every shard with it.** `helm uninstall`, `kubectl delete` and Argo CD's `Replace=true,Force=true` (delete, then create) all delete the Deployment and its ReplicaSets, and the shards are collected, the current version's included. Applied again before that collection finishes, a shard of the same name still carries its vanished owners and can be collected before a new pod writes its owner; so after deleting the Deployment, delete all shards of its prefix yourself (`kubectl delete configmap -l dynamic-alerting.io/config-shard=<prefix> --wait=true`, prefix `threshold-config` by default; this also clears never-mounted leftovers), then apply them again and bring the Deployment back. Argo CD's `Replace=true,Force=true` applies ConfigMaps before it recreates the Deployment within one sync (Argo CD orders resources by kind) and cannot avoid that order: if a shard is missing after the sync, a second sync (or self-heal) creates it again.
- **A shard no pod ever mounted is never collected.** When a deploy fails before its rollout, the shards it applied have no owner and stay; find the ones with the label `dynamic-alerting.io/config-shard` and no `ownerReferences`, check that no ReplicaSet refers to them (`kubectl get replicaset -o jsonpath='{..configMap.name}'` lists every name referred to), and delete them by hand: when the init container's write failed, a shard in use can have no `ownerReferences` either. An init container error shows only in its own log; there is no metric.
- **A 512 KiB cap per file (the size with line endings normalized).** The assembler refuses a tenant file larger than that; at today's under 3 KB a tenant, that is a configuration mistake, not a capacity limit.
- **GitOps users carry one more artifact.** Output in git adds a generated file's diff to every configuration change; in exchange Argo CD and Flux need no plugin, only standard annotations, and they sync exactly what review saw.

## Alternatives considered

| Option | Why not |
|---|---|
| A fixed number of shard slots, updated in place, plus a check that all shards belong to one generation | The kubelet swaps a projected volume atomically, but reads each source from its own cache, so one swap can mix old and new and the check is mandatory; the slot count must agree across the assembler, the chart and the CronJob, one more way to fail |
| Fill 512 KiB in order, then start the next shard | One file growing or shrinking moves every later boundary and renames every later shard |
| Assign shards by `hash(path) mod N` | Changing N moves almost every file to another shard; the diff stops being readable |
| Drop kustomize's `disableNameSuffixHash` and move the Deployment into the same kustomize tree | Still a single ConfigMap, capped at 1 MiB |
| Compress the whole tree into `binaryData` | The example conf.d compresses only about 2.4×, which puts a 6 MB tree at the edge; the diff becomes an unreadable binary |
| The exporter reads the ConfigMaps from the API server | One more read path and another set of RBAC permissions, and "do all objects belong to one generation" still needs its own answer when the configuration changes |
| git-sync, an OCI image volume, an HTTP config bundle | One more component or credential, and a configuration change still restarts the pod; image volumes also need a newer Kubernetes |
| An in-cluster controller splits for us (what prometheus-operator does) | One more component to deploy and run; the platform has no operator today |
| The assembler in Python, producing the manifest with `kubectl create configmap --dry-run=client -o yaml` and adding the label and annotation line by line | Listing files, judging duplicate tenants and the key rules each get a Python copy kept in step with the exporter's; the output depends on the kubectl version on the customer's machine, so it can only be read back and checked after the fact. Calling a pinned kubectl removes only the version difference; the first two remain |
| kustomize's `configMapGenerator` | Its `files:` list is written by hand and drifts from conf.d; it does not split by size; the hash suffix does not reach the Deployment helm deploys |
| The log-projection generator mounts the shards too | A projected volume can only reference ConfigMaps in the pod's own namespace; the generator would have to move into the exporter's namespace, and the Vector chart would own a workload in someone else's namespace |
| The generator's Role grants by label, or grants `list` | RBAC `resourceNames` cannot hold names that change, and RBAC has no label conditions; `list` reads every ConfigMap in that namespace |
| The Vector chart's values carry the shard list too | Every configuration change would need a Vector upgrade as well; miss one and the generator keeps reading the previous generation, and nothing at all once the old shards are collected |
| The chart renders the shards from values | The whole tenant configuration goes into values, and the Secret helm stores a release in is under the same 1 MiB limit |
| Keep old shards a fixed number of days, then delete them in the deploy step | Applying an object that exists does not update its `creationTimestamp`, so there is nothing to count the days from; even with a recorded time, days do not match what a rollback needs (how far a rollback reaches is counted in versions, not time); and the deploy step would delete by label, while RBAC cannot limit `deletecollection` with `resourceNames`, which amounts to deleting any ConfigMap in the namespace |
| The deploy step (CI) writes the `ownerReferences` | An owner is written with the ReplicaSet's uid, and the Deployment creates the ReplicaSet only after `helm upgrade`; CI would have to wait for the rollout to write it, and Argo CD and Flux deploys have no such step |
| An in-cluster CronJob that compares and deletes unreferenced shards | One more resident component; it needs a delete right and must work out for itself which versions can still be rolled back to, repeating a judgement the Deployment controller already makes |

## Related

- [ADR-008](008-operator-native-integration-path.en.md): Rule Packs mounted through a projected volume.
- [ADR-016](016-conf-d-directory-hierarchy-mixed-mode.en.md): the conf.d hierarchy and the ConfigMap path encoding (decision 5).
- [ADR-017](017-defaults-yaml-inheritance-dual-hash.en.md): `_defaults.yaml` inheritance and the dual hash hot reload uses.
- Tracking: [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477).
