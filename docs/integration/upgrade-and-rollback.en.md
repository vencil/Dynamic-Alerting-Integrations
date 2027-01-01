---
title: "Upgrade the platform and roll back config"
tags: [integration, upgrade, rollback, operations]
audience: [platform-engineer, sre]
lang: en
---

# Upgrade the platform and roll back config

> **Language / 語言：** [中文](./upgrade-and-rollback.md) | **English (Current)**

| What you are doing | Section |
|---|---|
| Upgrading da-tools, threshold-exporter, the rule packs or tenant-api | [Checks before upgrading the platform](#checks-before-upgrading-the-platform) |
| Upgrading from v2.9.0 or earlier | Do the checks above first, then see [Upgrade order for the built-in thresholds](#upgrade-order-for-the-built-in-thresholds) |
| A batch of merged config changes caused trouble and all of it must go back | [Roll back a batch of config changes](#roll-back-a-batch-of-config-changes) |

## Checks before upgrading the platform

A new version may read `conf.d/` differently. An unquoted `yes`, for example, was a boolean in the old version and is a string in the new one. Run the first four checks on your own `conf.d/` in CI before you upgrade; if you use tenant-api, run the fifth too.

### 1. Does the new version accept your config

Run with the **new** da-tools image:

```bash
{ da-tools guard defaults-impact --config-dir conf.d/ || [ $? -eq 4 ]; } &&
  da-tools generate-routes --config-dir conf.d/ --validate --strict
```

Upgrade only when both pass. Exit codes of `guard`:

| Exit code | Meaning | What to do |
|---|---|---|
| 0 | No problems | Continue |
| 1 | The config has errors | Fix what the report lists |
| 3 | The new version cannot read some files; the report lists them | Fix or move them, or nothing in those files takes effect after the upgrade |
| 4 | Notification routes have to be checked by `generate-routes` | Continue; the second command above checks them |

### 2. Did the notification routes change

Generate once with each image and compare:

```bash
rm -f routes-current.yaml routes-new.yaml   # do not compare files left from last time
# the current version's image
da-tools generate-routes --config-dir conf.d/ --output-configmap -o routes-current.yaml
# the new version's image
da-tools generate-routes --config-dir conf.d/ --output-configmap -o routes-new.yaml

diff -u routes-current.yaml routes-new.yaml
```

Both files must exist. If one is missing, that version produced no output, which does not mean "no change".

⚠️ The output may contain webhook URLs. In CI, use `diff -q` to see only whether they differ, look at the full diff somewhere with access control, and do not upload the two files as public artifacts.

### 3. Did the thresholds change

Have the old and new threshold-exporter each read the same config:

```bash
docker run -d --name exp-current -p 18080:8080 -v "$PWD/conf.d:/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:<current version> -config-dir /conf.d
docker run -d --name exp-new -p 18081:8080 -v "$PWD/conf.d:/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:<new version> -config-dir /conf.d

thresholds() {
  curl -sf --retry 30 --retry-delay 1 --retry-all-errors "http://127.0.0.1:$1/metrics" -o "$2.prom" \
    || { echo "no answer from the $2 exporter"; return 1; }
  grep '^user_threshold{' "$2.prom" | sort > "$2.txt"
  [ -s "$2.txt" ] || { echo "no thresholds from the $2 exporter"; return 1; }
}
if thresholds 18080 current && thresholds 18081 new && diff current.txt new.txt; then
  echo "thresholds unchanged"
fi
docker rm -f exp-current exp-new
```

Only `thresholds unchanged` means nothing changed; `no answer from …` means the exporter did not start, so look at `docker logs`; `no thresholds from …` means it read none at all, so check that `conf.d` is mounted correctly. Lines starting with `>` are thresholds the new version adds or changes; `<` marks those removed or their value before. An extra threshold does not always mean an extra alert: the matching rule pack and metric must exist too.

### 4. Do your silences still match

When an alert is renamed or its labels change, existing silences stop matching and the silenced alerts start notifying again:

```bash
amtool silence query --alertmanager.url=http://localhost:9093 -o json > silences.json
da-tools silencer-drift-check --silences-file silences.json --rule-source new-rule-packs/
```

Recreate the listed silences with the new names or labels; see [`silencer-drift-check`](../cli-reference.en.md#silencer-drift-check).

### 5. Does your tenant-api access config still work

The new tenant-api refuses an access config (`_rbac.yaml`) it cannot read, and it leaves a tenant without an `environment` or `domain` label out of every rule that restricts that field. Before upgrading, render the config that will be deployed from your values and the **new** chart, then check it with the **new** image:

```bash
check() {
  docker run --rm -v "$PWD:/work:ro" -w /work \
    ghcr.io/vencil/tenant-api:<new version> config check "$@"
}
helm template tenant-api oci://ghcr.io/vencil/charts/tenant-api --version <new version> \
  -n tenant-api -f values.yaml --show-only templates/configmap-rbac.yaml \
  --show-only templates/configmap-oauth2-proxy.yaml > rendered.yaml &&
  yq -r '.data["_rbac.yaml"] | select(. != null)' rendered.yaml > new-rbac.yaml &&
  yq -r '.data["oauth2-proxy.yaml"] | select(. != null)' rendered.yaml > new-oauth2-proxy.yaml &&
  check --kind rbac --oauth2-proxy-config new-oauth2-proxy.yaml new-rbac.yaml &&
  check --kind scope --config-dir conf.d --rbac new-rbac.yaml --oauth2-proxy-config new-oauth2-proxy.yaml
```

Upgrade only when both return 0. Otherwise read the output:

| Output | Meaning | What to do |
|---|---|---|
| `problem` from the first command | The new version cannot read the access config | Fix `rbac._rbacYaml` in your values as the message says |
| `findings` with `reason` `unlabeled` | This rule will no longer see this tenant | When `axis` is `environment` or `domain`, add the label in the tenant's file. When it is `org`, add the tenant's organization to `conf.d/_tenant_orgs.yaml` |
| `findings` with `reason` `metadata_unknown` | The tenant's labels cannot be read | Fix the tenant's file, or the root platform files first when those cannot be read |
| `config_problems` | The new version cannot read the access config, the organization mapping or the tenant list; `findings` is then empty | Fix what `source` names, as the message says |
| Only an error message, exit code 2 | A file cannot be opened or an argument is wrong; nothing was checked | Fix it and run again |

For how to write rules, see [RBAC](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md) (in Chinese).

## Upgrade order for the built-in thresholds

Exporters after v2.9.0 have the platform's default thresholds built in, so keys missing from `conf.d/` take effect too. When upgrading from v2.9.0 or earlier, follow this order:

**Step 1: see what will be added.** Do check 3 above, then preview with the new da-tools:

```bash
da-tools migrate-builtin-defaults --config-dir conf.d
```

It lists the keys you currently turn off the old way (`null` at the root, or `optional_overrides:`), which come back into effect after the upgrade.

**Step 2: upgrade and edit the config in one change.** Deploy these three together:

- Upgrade threshold-exporter, the platform rule pack and tenant-api. If one `conf.d/` serves several clusters, upgrade all of them together.
- Move CI to the new da-tools.
- Turn off unwanted thresholds with `disable`: under `defaults:` in the root `_defaults.yaml` for the whole platform, or in a tenant's own file for that tenant only.

⚠️ **Do not split this step.** An old exporter that reads `disable` at the root drops the whole `_defaults.yaml`, and every tenant loses its default thresholds. The other way round, upgrading first and editing later makes unwanted alerts fire in between.

With shards, as in [GitOps deployment](gitops-deployment.en.md#how-the-split-works), changing the image and the shard list in the same upgrade is enough: old pods that are still running keep reading the old shards. If you mount a ConfigMap yourself, **do not edit the existing one**, because an old pod may read the new content before it is replaced. Put the new config in a ConfigMap with another name and switch to it in the same rollout as the new image.

**Step 3: delete the duplicated defaults only after everything is upgraded.** Keys in `conf.d/` that equal the built-in values can now go. First confirm that the exporter in every cluster is upgraded, and get its digest:

```promql
da_config_builtin_defaults_info
```

Then run this, giving every cluster's `digest` in the same command:

```bash
da-tools migrate-builtin-defaults --config-dir conf.d --apply \
  --exporter-digest <DIGEST_A> --exporter-digest <DIGEST_B>
```

⚠️ **Do not do this early.** An old exporter has no built-in values, so those keys simply have no threshold: the alerts stay silent with no error. `BuiltinDefaultsDigestMismatch` in the platform rule pack tells you when an exporter was left behind.

**To go back to the old version**, do three things in one change: restore the old images, put back the keys step 3 deleted, and turn `disable` at the root back into the old form.

## Roll back a batch of config changes

For this situation: you merged several PRs that change `conf.d/`, false alarms flooded in after the deployment, and you want to return to the state before them.

**1. Roll everything back in one PR.** `<good commit>` is the last commit before that batch was merged. This command restores the whole `conf.d/` to that point and touches nothing else:

```bash
git switch -c rollback-confd
git restore --source <good commit> --staged --worktree -- conf.d
git commit -m "roll back conf.d"
```

⚠️ Do not press Revert on GitHub PR by PR. Each merge is a deployment, and a state in between, such as defaults rolled back but tenant config not yet, can cause another wave of false alarms.

**2. See whether you rolled back too much.** Other config changes made after that batch go back as well. List them first:

```bash
git log --oneline <good commit>..origin/main -- conf.d
```

Put back the ones to keep in the same PR. Then check which tenants' config differs from before; it should only be the ones you kept:

```bash
git worktree add ../conf-before <good commit>
da-tools tenant-verify --all --json --conf-d ../conf-before/conf.d > ../before.json
da-tools tenant-verify --all --json --conf-d conf.d > ../after.json
diff ../before.json ../after.json || true   # differences are expected
git worktree remove ../conf-before
```

If `tenant-verify` exits with anything but 0, fix what it reports first (for example, one tenant written in two files); see [`tenant-verify`](../cli-reference.en.md#tenant-verify).

**3. Merge, deploy, and confirm it took effect**, as in [GitOps deployment](gitops-deployment.en.md#3-deploy). Finally, check Alertmanager and remove any silences you added while handling this.

To roll back one tenant only, first check whether its file holds other tenants. If not, use that file path instead of `conf.d` above. If it does, do not restore the whole file: edit only this tenant's section back by hand, or the other tenants go back too. When an incident cannot wait for review, see [emergency change](gitops-deployment.en.md#emergency-change).
