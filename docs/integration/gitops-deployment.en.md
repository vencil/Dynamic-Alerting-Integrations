---
title: "Manage configuration in Git and deploy it automatically"
tags: [gitops, deployment, ci-cd]
audience: [platform-engineer, devops]
lang: en
---
# Manage configuration in Git and deploy it automatically

> **Language / 語言：** **English (Current)** | [中文](./gitops-deployment.md)

Keep tenant configuration (`conf.d/`) in Git, check every pull request automatically, and deploy after the merge. The program that reads the configuration and serves the thresholds to Prometheus is threshold-exporter, called the exporter on this page. Follow the four steps in order; `da-tools init` writes most of the files.

```text
edit conf.d/ → open a PR → CI checks it and posts what changes → merge → deploy → the exporter runs the new configuration
```

With the Prometheus Operator, handle `conf.d/` as described here, and follow [Prometheus Operator integration](prometheus-operator-integration.en.md) for alert rules and routes.

## Before you start

- A Git repository for the configuration, with GitHub Actions or GitLab CI.
- CI can pull `ghcr.io/vencil/da-tools` and reach the cluster.
- Prometheus and Alertmanager already run in the cluster.

Every `da-tools` command on this page runs from the image, as shown below. To get the image without internet access, see the [installation guide](../migration-toolkit-installation.en.md).

--8<-- "docs/includes/docker-usage-pattern.en.md"

## 1. Generate the files

Run this in the repository root and answer the prompts for CI platform, deploy method, rule packs (ready-made alert rules for each kind of database) and tenants:

```bash
da-tools init
```

To skip the prompts, pass the choices as options:

```bash
da-tools init --ci github --deploy kustomize \
  --tenants prod-mariadb,prod-redis --rule-packs mariadb,redis,kubernetes \
  --non-interactive
```

Not sure what to pick? Answer a few questions in the [CI/CD setup wizard](../assets/jsx-loader.html?component=../interactive/tools/cicd-setup-wizard.jsx), and it builds this command.

The two `--deploy` methods differ in where the split configuration lives:

| `--deploy` | Split configuration | Choose it when |
|---|---|---|
| `kustomize` | Committed to the repository, visible to reviewers | You sync with Argo CD or Flux, or already use Kustomize |
| `helm` | Produced at deploy time, not in the repository | CI deploys directly |

The generated files:

```text
conf.d/                                  configuration: _defaults.yaml and one file per tenant
environments/prod/values.yaml            other chart settings (resources, replicas); no tenant configuration
.github/workflows/dynamic-alerting.yaml  the GitHub pipeline
.gitlab-ci.yml, .gitlab-ci.d/            the GitLab pipeline
.pre-commit-config.da.yaml               snippet for checks before each commit, see step 2
.da-init.yaml                            init's record; do not delete it

only with --deploy kustomize:
da-render.yaml                           namespace and name prefix used for the split
kustomize/base/rendered/                 the split configuration; do not edit it
kustomize/overlays/prod/                 the directory you apply
```

For every option, see [`init` in the CLI reference](../cli-reference.en.md#init).

### The repository already has configuration or CI

- **You already have `conf.d/`**: if a file of the same name exists (such as `_defaults.yaml`), init refuses to run and writes nothing. ⛔ Do not add `--force`: it overwrites your configuration without a backup. Run the same command in an empty Git directory instead, then copy over everything except `conf.d/`. If the copied files include `da-render.yaml`, [split again](#kustomize) with your own `conf.d/` before you commit.
- **`conf.d/` is not in the repository root**: add `-o <parent directory of conf.d>`, then follow the steps init prints at the end to move the workflow to `.github/workflows/` in the root.
- **You already have `.gitlab-ci.yml`**: GitLab only loads that file, in the root. Init does not change it; it prints what to add. ⛔ Until you add it, the pipeline never runs, and nothing reports an error.

### Upgrade the versions

The generated files pin the da-tools image (`DA_TOOLS_IMAGE`) and the chart version. They never change by themselves. To upgrade, edit those lines, and set the image in `.pre-commit-config.yaml` to the same version. In kustomize mode, split again afterwards and commit the result.

Before changing the version, do the [checks before upgrading the platform](upgrade-and-rollback.en.md#checks-before-upgrading-the-platform). Do not upgrade with `init --force`; it overwrites the files you edited.

## 2. Check pull requests

The generated pipeline does this on every PR (MR in GitLab):

| Check | If it fails |
|---|---|
| Files are readable, keys are used, routes are valid (`validate-config`, `generate-routes --validate --strict`) | Blocks |
| The configuration can be split; in kustomize mode, the committed result is also up to date | Blocks |
| Custom rules in `rule-packs/custom/` (only if that directory exists) | Blocks |
| What changes: which thresholds and routes, for which tenants (`config-diff`) | Information only |

GitHub shows what changes as a PR comment. GitLab prints it in the job log and adds a "blast radius" link to the MR page. Credential fields only show that they changed, never their content.

⚠️ **Passing every check does not mean the configuration makes sense.** These cases only warn, or say nothing at all:

- A route's timing is out of range: the limit is used instead.
- A threshold is negative or clearly unreasonable.
- A metric has no platform default and you did not set one: that alert never fires.

Checks before a commit do not show warnings when they pass either. To see them, run:

```bash
da-tools validate-config --config-dir conf.d/
da-tools diagnose <tenant> --config-dir conf.d/ --show-inheritance    # "declared" lists the keys with no value
```

### Make the checks required

The pipeline only runs the checks. To block merging, set up two things on the Git platform:

1. Make the checks required for merging. ⚠️ On GitHub the workflow only runs when a PR touches the configuration. If the repository holds anything else, first delete `paths` under `pull_request` in the workflow. Otherwise a PR that does not touch the configuration waits for the check forever. GitLab behaves the same way: with "Pipelines must succeed" on, an MR without a pipeline cannot merge, so delete `changes:` from the generated jobs first.
2. Use `CODEOWNERS` to say who can approve which file, and require their approval:

```text
conf.d/_defaults.yaml   @<org>/platform-team
conf.d/db-a.yaml        @<org>/team-db-a
```

Teams in `CODEOWNERS` need write access to the repository, or they are not assigned. Write `@<org>/<team>`; `@team-db-a` alone is read as a personal account.

<!-- The CI that da-tools init writes links to this anchor (_POLICY_DOCS_URL in _init_ci_common.py); rename both together. -->
<a id="deployment-policy"></a>

### Restrict webhook domains

You can limit which domains alerts may be sent to. Write the list as YAML and store it in the CI variable `DA_TOOLS_POLICY`, not in a repository that tenants can edit:

```yaml
allowed_domains:
  - hooks.example.com
  - "*.chat.example.com"
```

| Platform | How to set it |
|---|---|
| GitHub | Settings → Secrets and variables → Actions → **Variables**; paste the YAML as the value, 48 KB at most |
| GitLab | Settings → CI/CD → Variables, **Type: File**; paste the YAML as the value. ⛔ Do not tick Protected, or MR pipelines cannot read it |

- When it is not set, domains are not checked and one line says so.
- When it is empty, malformed or has no `allowed_domains`, the check fails. `allowed_domains: []` means "no restriction", not "block everything".
- Add `min_generator_version: "X.Y.Z"` to require at least that da-tools version.
- This only shows the answer early, in the PR. Anyone who can edit the workflow can bypass it. The real control is in tenant-api (the backend tenants use when they edit configuration in the Portal); use the same list in both places.

### Check before each commit

Add the content of `.pre-commit-config.da.yaml` to your `.pre-commit-config.yaml`, and every commit is checked locally first.

⛔ Copy only the `- repo: local` item, under your existing `repos:`. Pasting the whole file gives you two `repos:` keys, and all of your own hooks stop working without an error. Use the whole file only if you have no `.pre-commit-config.yaml` yet.

`--deploy kustomize` generates the following (the file in your repository is the one that counts):

<!-- mirrors-artifact: .pre-commit-config.da.yaml deploy=kustomize -->
<!-- merge-mode: merge-items -->
<!-- ⛔ The line above is read by a machine. tests/ops/test_generated_ci_artifacts.py
     compares the file `da-tools init` really writes with the block below, as a whole.
     Do not edit it here: change _gen_precommit_snippet() in
     scripts/tools/ops/_init_precommit.py, and the test asks for this block to follow. -->

```yaml
repos:
  - repo: local
    hooks:
      - id: da-validate-config
        name: Validate Dynamic Alerting config
        entry: >-
          ghcr.io/vencil/da-tools:v0.0.0-dev
          validate-config --config-dir "/src/conf.d"
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-generate-routes
        name: Check Alertmanager routes
        entry: >-
          ghcr.io/vencil/da-tools:v0.0.0-dev
          generate-routes --config-dir "/src/conf.d" --validate --strict
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-render-shards
        name: Split conf.d into the committed ConfigMap shards
        entry: >-
          ghcr.io/vencil/da-tools:v0.0.0-dev
          guard confd-split --config-dir "/src/conf.d"
          --render-config "/src/da-render.yaml"
        language: docker_image
        always_run: true
        pass_filenames: false
```

When the configuration changed, `da-render-shards` splits it again and stops the commit. `git add` the files it updated and commit once more.

`language: docker_image` mounts the repository at `/src`, so the paths must start with `/src`. Do not change one without the other.

## 3. Deploy

### How the split works

A ConfigMap has a size limit, so `conf.d/` is split into several ConfigMaps, called shards. A shard's name contains a hash of its content, and a shard never changes once created. New configuration means shards with new names; the chart mounts the new ones, and the Pods restart one by one to pick them up.

Every deployment is therefore two steps, in this order:

1. Apply the shards.
2. Upgrade the chart with the new list of shards.

⛔ If you skip step 2, the exporter keeps the old configuration and nothing reports an error.

Old shards are cleaned up for you. For how shards are built and how long old ones stay, see the [conf.d shard specification](../design/conf-d-configmap-shards.en.md).

### Kustomize

Split again after every change to `conf.d/`, and commit both together (the check before each commit does this for you):

```bash
da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml
git add conf.d kustomize/base/rendered
```

After the merge, let [Argo CD](#argo-cd) or [Flux](#flux) sync it, or start the pipeline's deployment by hand: run the `apply` job on GitHub (`workflow_dispatch`, in the `production` environment), or press `apply-shards` on GitLab. The generated pipeline contains no cluster credentials, so add them yourself:

- **GitHub**: saving a secret alone does nothing. Before the deploy steps of the `apply` job, add a step that writes your kubeconfig to a file and sets `KUBECONFIG`.
- **GitLab**: add a CI/CD variable `KUBECONFIG` of type File.

⛔ Give the `production` environment required reviewers and limit it to your default branch. Without that, anyone with write access can deploy a branch that is not merged.

To run it yourself, use the commands below. ⛔ `--version` must be newer than 2.9.0. Otherwise the commands succeed but every tenant's thresholds disappear.

```bash
kubectl apply --server-side --force-conflicts -n monitoring -k kustomize/overlays/prod
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 0.0.0-dev \
  -f environments/prod/values.yaml \
  -f kustomize/base/rendered/values.yaml \
  -n monitoring --wait --timeout 5m
```

⛔ Always use `--server-side`. A shard can be larger than a plain `kubectl apply` can handle.

⛔ The shards and the chart must be in the same namespace. In kustomize mode it is set in `da-render.yaml`; after changing it, split again and commit, and change the `-n` in the commands above, `destination.namespace` for Argo CD, and every `monitoring` in the Flux example. In helm mode, change `MONITORING_NS` in the pipeline.

### Helm

The generated pipeline splits the configuration while it deploys. Start it by hand, as in the previous section. To run it yourself, use the commands below. ⛔ Here too, `--version` must be newer than 2.9.0.

```bash
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config \
  --namespace monitoring --custom-alert-rules configmap
kubectl apply --server-side --force-conflicts \
  -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 0.0.0-dev \
  -f environments/prod/values.yaml \
  -f .build/threshold-config/values.yaml \
  -n monitoring --wait --timeout 5m
```

⛔ Run each step only after the previous one succeeded. When the split fails, `.build/` still holds the files from last time, and deploying them would bring back old configuration.

### Argo CD

Use `--deploy kustomize` and two Applications. The first syncs the shards:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dynamic-alerting-config
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/your-org/your-repo.git
    targetRevision: main
    path: kustomize/overlays/prod
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated: {prune: true, selfHeal: true}
```

The second deploys the chart and reads the list of shards from the same repository:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: threshold-exporter
  namespace: argocd
spec:
  project: default
  sources:
    - repoURL: ghcr.io/vencil/charts
      chart: threshold-exporter
      targetRevision: 0.0.0-dev        # use a version newer than 2.9.0
      helm:
        valueFiles:
          - $values/environments/prod/values.yaml
          - $values/kustomize/base/rendered/values.yaml
    - repoURL: https://github.com/your-org/your-repo.git
      targetRevision: main
      ref: values
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated: {prune: true, selfHeal: true}
```

The two Applications need no ordering. New Pods wait until their shards exist, and the old Pods keep serving in the meantime. The shards already carry the annotations Argo CD needs, so you do not have to configure server-side apply or keep old shards yourself.

### Flux

Also use `--deploy kustomize`, with one Kustomization for the shards and one HelmRelease for the chart:

```yaml {.k8s}
apiVersion: source.toolkit.fluxcd.io/v1
kind: GitRepository
metadata:
  name: dynamic-alerting
  namespace: flux-system
spec:
  interval: 1m
  url: https://github.com/your-org/your-repo.git
  ref:
    branch: main
---
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: dynamic-alerting-config
  namespace: flux-system
spec:
  interval: 5m
  sourceRef:
    kind: GitRepository
    name: dynamic-alerting
  path: ./kustomize/overlays/prod
  prune: true
---
apiVersion: source.toolkit.fluxcd.io/v1
kind: OCIRepository
metadata:
  name: threshold-exporter
  namespace: monitoring
spec:
  interval: 10m
  url: oci://ghcr.io/vencil/charts/threshold-exporter
  layerSelector:
    mediaType: application/vnd.cncf.helm.chart.content.v1.tar+gzip
    operation: copy
  ref:
    tag: 0.0.0-dev        # use a version newer than 2.9.0
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: threshold-exporter
  namespace: monitoring
spec:
  interval: 10m
  chartRef:
    kind: OCIRepository
    name: threshold-exporter
  valuesFrom:
    - kind: ConfigMap
      name: threshold-exporter-shards
  values: {}          # put the content of environments/prod/values.yaml here
```

A HelmRelease cannot read a values file from Git, so turn the list of shards into a ConfigMap. Add this at the end of `kustomize/base/kustomization.yaml`:

```yaml
configMapGenerator:
  - name: threshold-exporter-shards
    namespace: monitoring
    files:
      - values.yaml=rendered/values.yaml
    options:
      disableNameSuffixHash: true
      labels:
        reconcile.fluxcd.io/watch: Enabled    # upgrade the chart as soon as the list changes
```

### Make custom alerts work

Custom alerts written by tenants (`_custom_alerts`) are compiled into rules in the ConfigMap `prometheus-rules-custom-alerts`, applied together with the shards. ⛔ You have to mount it in Prometheus, add it to `rule_files`, and make Prometheus reload when it changes (for example with a config-reloader sidecar). You set this up once. Until then custom alerts never fire; if the platform rule pack is loaded, you get `CustomAlertRulesNotLoaded` after 15 minutes.

- **Prometheus runs in another namespace or cluster**: first remove `rendered/custom-alert-rules.yaml` from `kustomize/base/kustomization.yaml`. Then, each time the rules change, apply them there with the namespace replaced. Do not edit the file in `rendered/`; CI refuses that. In helm mode, change the pipeline step that applies this file.

    ```bash
    sed 's/^  namespace: .*/  namespace: <namespace>/' kustomize/base/rendered/custom-alert-rules.yaml \
      | kubectl apply --server-side -f -
    ```

- **You use the Prometheus Operator**: pass `--custom-alert-rules none` to init, and produce the rules as in [Prometheus Operator integration](prometheus-operator-integration.en.md#3-load-the-rules).

### Deploy the alert routes

⚠️ The generated pipeline deploys thresholds only, not Alertmanager routes. When a tenant changes `_routing`, generate and apply the routes separately:

```bash
da-tools generate-routes --config-dir conf.d/ --output-configmap \
  --base-config alertmanager-base.yaml -o alertmanager-configmap.yaml
kubectl apply --server-side -f alertmanager-configmap.yaml
```

`alertmanager-base.yaml` is your own complete Alertmanager configuration and belongs in Git. For how to prepare it and how to reload Alertmanager, see [Connect your own Alertmanager](byo-alertmanager-integration.en.md).

## 4. Check that it works

```bash
kubectl rollout status deployment/threshold-exporter -n monitoring
kubectl get configmap -n monitoring -l dynamic-alerting.io/config-shard
kubectl port-forward -n monitoring svc/threshold-exporter 8080    # leave it open and run the next line in another terminal
curl -s localhost:8080/metrics | grep 'user_threshold.*tenant="<tenant>"'
```

The last command must show the value you just changed.

## Day-to-day tasks

### Add a tenant

1. Run `da-tools scaffold --tenant <name> --db <type>` and copy `scaffold_output/.scaffold/conf.d/<name>.yaml` to `conf.d/`. Do not copy the `_defaults.yaml` beside it.
2. Add the owning team to `CODEOWNERS`.
3. Open a PR, merge it and deploy.

For the whole process, including removal, see [tenant lifecycle](tenant-lifecycle.en.md). For what a tenant can change, see [getting started for tenants](../getting-started/for-tenants.en.md).

### Emergency change

When an incident cannot wait for review, you can skip the PR and deploy directly. With Argo CD or Flux, pause automatic sync first, or your change is overwritten right away.

Change the value in a clean checkout and commit. In helm mode, skip the `confd-split` line and leave out `kustomize/`:

```bash
git status --porcelain        # must print nothing
da-tools patch-config <tenant> <key> <value> --config-dir conf.d/
da-tools validate-config --config-dir conf.d/ &&
da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml &&
git add conf.d kustomize/base/rendered && git commit -m "break-glass: <tenant> <key>"
```

A FAIL stops there and nothing is committed: fix it and run again.

Then deploy with the commands in [step 3](#3-deploy). `patch-config` only edits the file; it does not contact the cluster. This path skips CI and nothing in the cluster checks the configuration, so do not leave out `validate-config`.

⛔ Afterwards, open a PR to merge that commit, or the next deployment overwrites it. Turn automatic sync back on after the merge.

## Moving from an older chart to shards

For charts 2.9.0 and older. Newer charts no longer build configuration from values: `thresholdConfig` accepts only `configMaps` and `pathEncoded`, and refuses `tenants`, `defaults` and `existingConfigMap`.

⛔ Upgrade to a version newer than 2.9.0. Chart 2.9.0 ignores the list of shards, and with the old keys gone, every tenant's thresholds disappear.

⛔ Upgrade the rule packs at the same time. Some thresholds have new names; old rule packs still read the old names, so those alerts stop firing, with no error. Newer versions also have built-in platform thresholds, which apply to keys missing from `conf.d/`. Before you start, read [the upgrade order for the built-in thresholds](upgrade-and-rollback.en.md#upgrade-order-for-the-built-in-thresholds).

1. Save the current values, then delete these three things and keep everything else:

    - The old keys under `thresholdConfig`.
    - `ruleLabels`, `receiverTemplate` and `secretRef` under `rules.operator`. The new chart has none of them and refuses the upgrade.
    - An `image.tag` pinned to the old version. The old image does not know the new chart's flags, so the new pods do not start.

    ```bash
    helm get values threshold-exporter -n monitoring -o yaml > release-values.yaml
    ```

2. If you have no `conf.d/`, export it from the cluster and put it in Git. From now on, edit only that:

    ```bash
    mkdir conf.d
    kubectl get configmap threshold-config -n monitoring -o json > threshold-config.json
    python3 -c 'import json, pathlib; [pathlib.Path("conf.d", k).write_text(v) for k, v in json.load(open("threshold-config.json"))["data"].items()]'
    ```

3. Check the configuration and fix every FAIL. ⛔ Some old keys changed name and unit: `mysql_connections` was a number of connections, the new `mysql_connection_usage_percent` is a percentage. Convert the value; do not copy it. If you skip this, the split reports no error, but that threshold disappears. <!-- retired-key-mention: mysql_connections -->

    ```bash
    da-tools validate-config --config-dir conf.d/
    ```

4. Move the content of `release-values.yaml` into `environments/prod/values.yaml`, so that later deployments keep your image and resource settings.
5. Split and deploy as in [step 3](#3-deploy).

## Split the configuration without init

`da-tools guard confd-split` works on its own in any pipeline. It writes three files:

| File | Content |
|---|---|
| `configmaps.yaml` | The shards |
| `values.yaml` | The list of shards; pass it with `-f` when you deploy the chart |
| `custom-alert-rules.yaml` | The rules of the custom alerts; only with `--custom-alert-rules configmap` |

Exit code 0 means success. When it fails, it writes no new configuration and names the file at fault. Common reasons:

| Reason | Exit code | What to do |
|---|---|---|
| A file cannot be read: YAML syntax error, broken link | 2 | Fix it. Skipping it would leave that tenant without alerts |
| One tenant is in two files | 1 | Keep one. The exporter refuses the whole directory when it finds a duplicate |
| A file name cannot be a ConfigMap key, such as one with a space | 1 | Rename it |
| One file is larger than 512 KiB | 1 | Split it, or move repeated parts into `_defaults.yaml` |
| Settings contradict each other, such as `70:critical` and `_critical` for the same key | 1 | Keep one form. Checked only when custom alert rules are produced too |
| The custom alert rules are larger than 1 MiB | 1 | Merge alerts that differ only in their threshold |
| The directory has no configuration files | 1 | Usually the path is wrong |
| Bad arguments | 2 | Correct them as the message says |

`conf.d/` can have subdirectories; the split keeps their paths, and the chart reads them by default. For every option and the path rules, see the [conf.d shard specification](../design/conf-d-configmap-shards.en.md).

With a checkout of this project you can also run `make configmap-assemble CONFDIR=<your conf.d>`. ⛔ Always pass `CONFDIR`: the default is this project's sample configuration, which is refused. Through `make`, every failure exits with code 2; to tell the reasons apart, call `confd-split` directly.

## Troubleshooting

| What you see | What to do |
|---|---|
| `da-tools: command not found` | `da-tools` lives in the image and is not installed locally; see [Before you start](#before-you-start) |
| A check fails | Run `da-tools validate-config --config-dir conf.d/` locally; every item comes with a suggested fix |
| A key is reported as `unread` | Check the spelling first. If it says `retired`, use the new name in the message and convert the unit. Declare your own metrics under `defaults:` or `optional_overrides:` in `_defaults.yaml` |
| `kustomize/base/rendered is not the split of conf.d` | The configuration changed without a new split, or `rendered/` was edited. [Split again](#kustomize) and commit |
| Deployment fails first, saying the chart does not mount the shards | The chart version pinned in the pipeline is too old; use one newer than 2.9.0 |
| Pods stay in `ContainerCreating` | The shards are not applied yet, or went to another namespace |
| Deployment succeeds but the value did not change | Check that `helm upgrade` used the `values.yaml` from **this** split |
| Every check passes but the alert never fires | Use `da-tools diagnose` to see whether the key has a value; see [step 2](#2-check-pull-requests) |
| A notification goes to the wrong place | `da-tools explain-route --tenant <name> --config-dir conf.d/` shows how the route was put together |
| No notification arrives at all | The routes were generated without `--base-config`, so the built-in sample `global:` replaced yours. If the path is wrong, fix the path; do not drop the option |
| The shards are gone after deleting the Deployment | They are cleaned up with it. Apply the shards again and deploy |
| GitLab's `apply-shards` cannot find its artifacts | The split is kept for one week. Run the pipeline again on the default branch and start from that one |
| GitLab cannot pull the kubectl or helm image from your own registry | The images are pinned by digest. Copy them with `skopeo copy --all --preserve-digests` so that the digest stays the same |

Pipelines generated by version 2.9.0 or older of da-tools have known problems: the image is `:latest`, the chart version is not pinned, and GitLab deploys without waiting for the checks. Generate them again in an empty directory with a newer image and merge your changes. On GitHub, also add `- uses: azure/setup-helm@v5` with `with: {version: v3.22.1}` after the checkout of the deploy job, so that helm does not change when the runner does.

## Related documents

- [CLI reference](../cli-reference.en.md): every option of `init`, `validate-config` and `config-diff`
- [conf.d shard specification](../design/conf-d-configmap-shards.en.md): how shards are built, how long they stay, manual cleanup
- [Split conf.d into directories](conf-d-directories.en.md): different defaults for different teams or regions
