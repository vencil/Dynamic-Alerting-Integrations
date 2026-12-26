---
title: "Scenario: GitOps CI/CD Integration Guide"
tags: [scenario, gitops, ci-cd, adoption]
audience: [platform-engineer]
version: v2.9.0
lang: en
---
# Scenario: GitOps CI/CD Integration Guide

> **Language / 語言：** **English (Current)** | [中文](./gitops-ci-integration.md)

> **v2.9.0** | Related: [`architecture-and-design.md`](../architecture-and-design.md), [`for-platform-engineers.md`](../getting-started/for-platform-engineers.md), [`cli-reference.md`](../cli-reference.md) · Interactive: [CI/CD Setup Wizard](../assets/jsx-loader.html?component=../interactive/tools/cicd-setup-wizard.jsx)

## Overview

This guide explains how to integrate the Dynamic Alerting platform into your existing CI/CD workflow. Covers the complete path from zero:

- **Quick init**: `da-tools init` generates all integration files in one command
- **Three-stage pipeline**: Validate → Generate → Apply (GitHub Actions; the GitLab artifact has two stages, Validate → Apply — see §1)
- **Deployment modes**: Kustomize, Helm, and ArgoCD pointed at the kustomize tree. GitOps Native (git-sync sidecar) is temporarily unsupported, see §3.4
- **Two CI platforms**: GitHub Actions, GitLab CI

## Prerequisites

- A Git repository for your threshold YAML configurations
- CI environment that can pull `ghcr.io/vencil/da-tools` Docker image
- Target Kubernetes cluster with Prometheus + Alertmanager deployed
- (Recommended) threshold-exporter deployed via [Helm chart](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/components/threshold-exporter)

## Docker Usage Pattern

--8<-- "docs/includes/docker-usage-pattern.en.md"

> For how to obtain the image (including air-gapped `docker load`), see the
> [Migration Toolkit installation guide](../migration-toolkit-installation.en.md).

⚠️ **A problem the mount does not explain, and changing the mount
does not fix**: before v2.10.0 the §2.3 shape `generate-routes ... -o
.output/xxx.yaml --validate` **printed `OK: all configs valid` and exited 0
while the file named by `-o` never appeared** — `--validate` finishes before
`-o` is used ([#1423](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1423)).
**From v2.10.0 the pair is refused outright: exit 2 with a message naming `-o`
and `--validate` and the remedy** ([#1650](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1650)).
With `--validate` dropped, a missing `.output/` is likewise exit 2 with a line
naming `-o`, where it used to be an uncaught `FileNotFoundError` traceback at
exit 1 ([#1617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1617)).
⚠️ If your CI greps the log for `FileNotFoundError` to detect this case, that
string no longer appears. The tool still does not create the directory: to
actually get the file, `mkdir -p .output` first and do not pass `--validate` in
the same run.

## 1. Quick Init

### 1.1 Using da-tools init

The fastest path is running `da-tools init`, which scaffolds the complete integration skeleton in your repo.

**Interactive mode (recommended):**

```bash
# Run via Docker (no install required)
docker run --rm -it \
  --user $(id -u):$(id -g) \
  -v $(pwd):/workspace -w /workspace \
  ghcr.io/vencil/da-tools:latest \
  init
```

The CLI guides you through: CI/CD platform, deployment method, Rule Pack selection, tenant names.

**The generated configuration pins the da-tools version**: `DA_TOOLS_IMAGE` in the GitHub workflow `env`, the GitLab `variables` and `.pre-commit-config.da.yaml` defaults to the version tag of **the da-tools release that ran `init`** (`ghcr.io/vencil/da-tools:v<version>`), not `:latest` — so the same commit is always judged by the same generator in your CI, and that version can be aligned with the da-tools version the tenant-api chart pins ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §6). To upgrade only the image, edit that one `DA_TOOLS_IMAGE` line in the generated files (recommended); re-running `init` on an initialized project is refused unless you pass `--force`, and `--force` overwrites files you edited (it names them in the summary; preview which ones with `--dry-run`, which needs no `--force`; pass `--da-tools-image` at generation time to name a different image). ⚠️ The v2.9.0 image's `init` still writes `:latest`; the version pin starts with the next image. <!-- image-caveat: v2.9.0 -->

**Non-interactive mode (CI-friendly):**

```bash
da-tools init \
  --ci both \
  --tenants prod-mariadb,prod-redis \
  --rule-packs mariadb,redis,kubernetes \
  --deploy kustomize \
  --non-interactive
```

### 1.2 Generated File Structure

```
your-repo/
├── conf.d/
│   ├── _defaults.yaml           # Platform-level settings (thresholds are built into the readers; only overrides and opt-outs go here)
│   ├── prod-mariadb.yaml        # Tenant A overrides
│   └── prod-redis.yaml          # Tenant B overrides
├── .github/workflows/
│   └── dynamic-alerting.yaml    # GitHub Actions pipeline
├── .gitlab-ci.d/
│   └── dynamic-alerting.yml     # GitLab CI pipeline (the real stages / jobs)
├── .gitlab-ci.yml               # GitLab root pipeline shell (one include line)
├── environments/prod/
│   └── values.yaml              # your other chart values (no tenant config)
├── kustomize/
│   ├── base/
│   │   ├── kustomization.yaml   # resources: the shards and custom-alert rules in rendered/
│   │   ├── README.md
│   │   └── rendered/            # conf.d split into ConfigMap shards, committed (§3.1)
│   │       ├── configmaps.yaml
│   │       ├── custom-alert-rules.yaml  # the custom alerts' Prometheus rules (§3.1)
│   │       └── values.yaml      # the shard names, for the chart's thresholdConfig.configMaps
│   └── overlays/
│       ├── dev/
│       └── prod/
├── .pre-commit-config.da.yaml   # Pre-commit hooks snippet
└── .da-init.yaml                # Init marker + file ledger (files init wrote and their sha256; a repeat init refuses unless --force)
```

⚠️ **On a repo that already has a `conf.d/`**: the tree above is a fresh repo. A tenant that may already be declared by one of your files (judged by content, deliberately generously — `db-c.yml`, `DB-C.YAML`, a multi-tenant file and subdirectories all count), and root defaults in another spelling (e.g. `_defaults.yml`), get no `<tenant>.yaml` / `_defaults.yaml` from init: it skips and names them. init does not check whether the exporter can read those files — confirm with `da-tools guard defaults-impact` on your conf.d (usage at the link below). It refuses (rc 1, nothing written) when its own file already sits beside one that concretely names the same tenant. See the [CLI reference for `init`](../cli-reference.en.md#init).

#### Why GitLab gets two files

GitHub Actions auto-loads **every** workflow under `.github/workflows/`, so
dropping that one file in place is enough. GitLab does not: a project auto-loads
exactly one path, the repository-root `.gitlab-ci.yml`. A pipeline file anywhere
else does not run until something `include:`s it — and it fails silently, because
as far as GitLab is concerned it is just a file.

So `da-tools init` also writes a root shell whose entire body is:

```yaml
# .gitlab-ci.yml
include:
  - local: .gitlab-ci.d/dynamic-alerting.yml
```

`stages:` and `variables:` from the included file are merged into this pipeline,
so the shell restates nothing. The real pipeline stays in `.gitlab-ci.d/`, which
keeps it separable from your own CI config and replaceable wholesale on upgrade.

**If your repo already has a root `.gitlab-ci.yml`**, `da-tools init` does **not**
touch it — overwriting would delete every job you run, and appending to a YAML
document the tool never parsed is no safer. It prints what to paste in its closing
summary; paste it into your existing `.gitlab-ci.yml` yourself.
Until you do, the generated pipeline is perfectly valid YAML that never runs once.

⚠️ **Follow what the tool actually prints, not the example below.** This shows
the END STATE your file should reach; it is not a snippet to paste:

```yaml
include:
  - local: .gitlab-ci.d/security.yml           # ← yours, already there
  - local: .gitlab-ci.d/dynamic-alerting.yml   # ← this line is the new one
```

An existing file comes in more than one shape, and the safe edit differs per
shape. `include:` is a top-level key, so a second one is a duplicate key and
YAML keeps only one of them — pasting the whole block would **silently delete
your own includes**. But `include:` also accepts a scalar (`include: 'a.yml'`),
a flow sequence (`include: ['a.yml']`) and a single mapping, and under those
three **adding a list item is a syntax error that stops your entire root
pipeline from loading** — strictly worse than not wiring it at all.

`da-tools init` tells these shapes apart (including "has an `include:` we
cannot safely append to" and "the file does not parse") and prints the
instruction that fits your file: a ready-made block when appending is provably
safe, and otherwise the end-state example above for you to fit to your own
document. The one thing it will not do is hand you paste-ready text for a file
it has not inspected.

#### The GitLab leg's blast radius

The GitLab artifact has a blast-radius step too (the `blast-radius` job in the
`generate` stage), with three differences from the GitHub one:

- **It runs in merge request pipelines only**, against the merge request's
  base commit (`CI_MERGE_REQUEST_DIFF_BASE_SHA`). The job sets
  `GIT_DEPTH: "0"`: a new GitLab project clones only 20 commits by default,
  which leaves the base commit out of any longer merge request. When the base
  commit is not in the clone, or `conf.d` is a submodule or symlink at the
  base, the job fails with an `ERROR:` line instead of comparing against an
  empty directory; only a base with no `conf.d` at all counts as a first
  import, where every tenant is reported as added.
- **The report is not posted as a merge request comment** (that needs a token
  with write access). It is printed to the job log and uploaded as an
  artifact, linked from the merge request page as "blast radius"
  (`artifacts:expose_as`). A failed job uploads no report, so any report you
  can see was computed by that merge request's pipeline.
- **It runs `git` inside `$DA_TOOLS_IMAGE`.** da-tools images carry git from
  issue 1444 on; v2.9.0 and earlier do not, and the GitLab pipeline that
  `da-tools init` generates from those images has no such step. If
  `DA_TOOLS_IMAGE` is still pinned to an image without git, the job fails on
  its first line with an `ERROR:` line saying the image has no git; pin a
  newer version in `DA_TOOLS_IMAGE`.

config-diff compares what each side renders to (the values the exporter
serves and the Alertmanager configuration,
[ADR-204](../adr/204-config-diff-compares-rendered-output.en.md)), so a change
to a platform file such as `conf.d/_defaults.yaml` is reported for the tenants
it reaches. Each key of a `_`-prefixed file whose value changed is also listed
under "Platform Settings"; one neither render reads, or whose renders show no
difference, exits 1 and is reviewed by hand. The GitHub artifact behaves the
same way. ⚠️ The v2.9.0 image
still compares top-level tenant files only: it names platform files without
the tenants they reach. <!-- image-caveat: v2.9.0 -->

## 2. Three-Stage CI/CD Pipeline

### 2.1 Architecture

```mermaid
graph LR
    subgraph "Stage 1: Validate"
        V1["YAML Schema"]
        V2["Routing<br/>Guardrails"]
        V3["Domain<br/>Policy"]
    end
    subgraph "Stage 2: Generate"
        G1["Check<br/>Alertmanager Routes"]
        G2["Blast Radius<br/>Diff"]
        G3["PR Comment"]
    end
    subgraph "Stage 3: Apply"
        A1["Dry-run"]
        A2["kubectl apply<br/>or Helm upgrade"]
        A3["Reload"]
    end
    V1 --> V2 --> V3 --> G1 --> G2 --> G3 --> A1 --> A2 --> A3
```

> ℹ️ The diagram shows the **GitHub Actions** artifact. The GitLab artifact has
> the same three stages, but Stage 2 runs in merge request pipelines only and its
> report is an artifact rather than a comment (see "The GitLab leg's blast
> radius" in §1).

### 2.2 Stage 1: Validate

Runs automatically on every PR and push. GitLab's `validate-config` runs in every default-branch pipeline, and on other branches and merge requests only when a deploy-relevant path such as conf.d changed; the apply jobs always wait for it to pass. ⚠️ The GitLab `apply` generated by the v2.9.0 image's `init` has only `when: manual`: it can be started from any branch or merge request pipeline and does not wait for `validate-config`, which is created only when conf.d or rule-packs changed. One added rule does not close that; re-run `init --force` with a newer image ([#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)). <!-- image-caveat: v2.9.0 -->

Checks:

| Check | Tool | Description | Does a violation block? |
|-------|------|-------------|-------------|
| YAML Schema | `da-tools validate-config` | Tenant key validity | **FAIL, exit 1**: the `routes` row (it reports the shared key verdict) blocks a key no reader reads, e.g. `db-a.yaml: error: unread … (no_row)`; only a `disable` that switches nothing off (a `warning`) and the like are a WARN, exit 0 ([#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)). ⚠️ The v2.9.0 image has no shared key verdict: it reports unknown keys on its `schema` row instead, as a WARN (`check_schema` in the `tools/v2.9.0` source; see Troubleshooting below) <!-- image-caveat: v2.9.0 -->. ⚠️ Separately, a `_`-prefixed spelling that is not a reserved key (`_silense_mode`, a tenant-level `_routing_defaults`): the schema closes the `_` namespace, so the `json_schema` row is a **FAIL, exit 1** (#3016; ⚠️ the v2.9.0 image has no such row <!-- image-caveat: v2.9.0 -->). ⛔ **Values** are checked only for what the exporter cannot read: `mysql_connection_usage_percent: 'not-a-number'` is a **FAIL, exit 1** on the `guard_errors` row (da-guard's `value_not_served`); a readable but unreasonable value (a negative number, say) is still all green. Every other da-guard error is a **FAIL, exit 1** on that row too, e.g. a threshold key a subtree `_defaults.yaml` writes that the root does not declare (`subtree_default_undeliverable`; exit 0 before, [#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)) — this template runs no da-guard of its own, so that row is its Stage 1 gate for them. ⚠️ The v2.9.0 image has no `guard_errors` row, so all of these are green there <!-- image-caveat: v2.9.0 --> |
| Routing Guardrails | `da-tools validate-config` | group_wait 5s–5m, group_interval 5s–5m, repeat_interval 1m–72h | Above-max and below-min are **WARN only**, and the value is **emitted anyway** (3 parameters x 2 = 6 cases exit 0); **a spelling Alertmanager cannot read** (`banana`, `1.5h`, `30m1h`, #2490) is a **FAIL, exit 1** after v2.9.0 — Alertmanager would refuse that whole config. ⚠️ That assumes quoted string values: an unquoted number (e.g. `repeat_interval: 999999`) fails the `yaml_quoting` row and exits 1. ⚠️ The substitute is not one thing but two: above-max and below-min are **clamped to the bound**, while an **unparseable** value (e.g. `repeat_interval: banana`) takes the **platform default** instead (`_apply_timing_params` in `_grar_merge.py`). ⚠️ The v2.9.0 image only WARNs on an unparseable value too, exits 0, reads `1h30m` as unparseable and emits `1.5h` verbatim. ⚠️ **Do not add `--strict` on the strength of this row**: the flag landed in `validate-config` after v2.9.0 and **the image you have rejects it** — measured `rc=2`, `unrecognized arguments: --strict`, zero bytes on stdout. Once an image ships with it this row is unchanged anyway: `--strict` governs domain policy and changes none of these exit codes (measured on source) <!-- image-caveat: v2.9.0 --> |
| Domain Policy | `da-tools evaluate-policy` | Business domain constraints (e.g., finance forbids Slack) | ⚠️ **Neither the pre-commit hooks nor the CI that `da-tools init` generates ever calls this command.** The same engine is embedded in `validate-config` as `policy_dsl`, but it needs a `_policies:` section in `_defaults.yaml` and the one `init` writes has none ⇒ a fresh repo prints `No _policies defined — skipped` |
| Custom Rule Lint | `da-tools lint` | Custom rules deny-list check | ⚠️ Not in the pre-commit hooks. The generated GitHub workflow has the step, but it is wrapped in `if [ -d "rule-packs/custom" ]` and `init` **does not create `rule-packs/`** ⇒ a no-op in a fresh repo until you create that directory yourself |
| Shard dry run | `da-tools guard confd-split` | conf.d deploys as ConfigMap shards (§3.1, §3.2); this runs the same command into a temporary directory and applies nothing. Under `--deploy kustomize` it splits a copy with the pre-commit hook's own command (`--render-config da-render.yaml`) and compares it, file by file, with the shards committed in `kustomize/base/rendered/` (a fixed location, da-guard's convention) | **FAIL, exit 1**: a path that cannot be a ConfigMap key, or one file over 512 KiB, naming the file; under kustomize also committed shards that differ from the re-split (conf.d changed without a re-split, or `rendered/` edited by hand), printing the difference and the command to run. Also a FAIL, exit 1, naming the image, when the da-guard in `DA_TOOLS_IMAGE` has no `confd-split` (the v2.9.0 image has none) <!-- image-caveat: v2.9.0 --> |

⛔ **This table says who is looking, not what gets stopped.** Of the five rows,
only syntax errors, a tenant tree that cannot be read (da-guard missing, say — that
one exits 2), and the cases the table marks "FAIL, exit 1" make validation FAIL; everything else is a WARN, and **WARN does not affect the exit code**. A
clamped threshold or a negative threshold passes commit and CI silently; a misspelled
tenant key no reader reads FAILs the `routes` row (exit 1) — on builds after v2.9.0, see the table.

```bash
# Local validation (same command the pre-commit hooks run; the second one is generate-routes, in §2.3)
# ⚠️ Only a FAIL makes the exit code non-zero. Everything marked "WARN only"
#    above exits 0 — and pre-commit prints a hook's output only when that hook
#    fails, so at `git commit` time you see none of those warnings. Run it
#    yourself to see them:
da-tools validate-config --config-dir conf.d/
```

### 2.3 Stage 2: Generate

Runs only on PRs. Generates the merged Alertmanager config and computes blast radius. ⚠️ The comment below saying the da-tools image bundles da-read does not hold for the v2.9.0 image: it has no `da-read`; the v2.9.0 image also still has the old generator (a fragment when no mode flag is given, and an `--output-configmap` that replaces `route.routes` whole) <!-- image-caveat: v2.9.0 -->

```bash
# Merge the tenant routing into your Alertmanager base, as a complete ConfigMap
# (for an Alertmanager outside K8s use --output-alertmanager: a plain alertmanager.yml)
mkdir -p .output
da-tools generate-routes --config-dir conf.d/ --output-configmap \
  --base-config alertmanager-base.yaml -o .output/alertmanager-configmap.yaml
# ⛔ Always pass a mode flag: -o alone is exit 2 (the fragment mode is gone, #1211).
# ⛔ Do not add --validate to the same call: it returns before -o is used
# (#1423), and the tool now refuses the combination outright (exit 2; #1650).
# Validate in a separate run (--validate does not read --dry-run either — also
# exit 2):
da-tools generate-routes --config-dir conf.d/ --validate
# ⚠️ --validate hands the config, assembled on the BUILT-IN default base (not
#    yours), to Alertmanager's config loader (da-read; #2260, #3689); the
#    --output-configmap --base-config run above
#    checks the one assembled on your own base (#2219). alertmanager-base.yaml
#    is the source (your own config, in git) and .output/ the output; your own
#    routes and receivers in the base stay. Never pass the output as the base:
#    its tenant-* receivers are refused (exit 1).
#    da-read ships in the image, so inside it both checks run by default.

# Compute blast radius (which tenants, which metrics affected)
# In CI, first extract the base branch's conf.d/ into conf.d.base/
#
# ⚠️ config-diff reports whether anything changed through its EXIT CODE:
#    0 = no changes, 1 = changes detected, 2 = error. So a bare call fails the
#    step precisely when the command is **working** (it really found changes) —
#    and a job like this usually only triggers when conf.d changed, so it fails
#    every time.
set +e
da-tools config-diff --old-dir conf.d.base/ --new-dir conf.d/ \
  --format markdown > .output/blast-radius.md
rc=$?
set -e
if [ "$rc" -gt 1 ]; then
  echo "config-diff exited $rc (expected 0 or 1)" >&2
  exit "$rc"
fi
```

Once the step finishes successfully (`rc` of 0 or 1), blast-radius.md is posted
as a PR comment for quick reviewer assessment.

⚠️ **Whether the workflow `da-tools init` produces already carries this handling
depends on the image you ran.** The generated workflow uses the da-tools release
you ran `init` with (see §1.1), and images only ship when the `tools/v*` line is released — this
page updates the moment it merges, the image does not. **Do not go by a version
number; look at the artifact**: check whether the `Config diff (blast radius)`
step in the generated `.github/workflows/dynamic-alerting.yaml` contains
`set +e` / `rc=$?`. If it does not, add the handling above yourself.

For the full exit-code contract, see
[GitOps deployment integration](../integration/gitops-deployment.en.md).

### 2.4 Stage 3: Apply

Manually triggered (`workflow_dispatch`), requires `production` environment approval. See §3 for deployment-specific steps.

**This stage does not deploy routing.** The pipeline only checks that `_routing*` is valid; `generate-routes` writes the whole Alertmanager config, and whether to overwrite the live one is your decision. A routing change takes effect only after you [write the ConfigMap, apply it and reload Alertmanager](../integration/byo-alertmanager-integration.en.md#step-5-merge-into-alertmanager-configmap).

<!-- The CI that da-tools init generates links to this anchor in its notice (_POLICY_DOCS_URL in _init_ci_common.py); rename both together. -->
<a id="deployment-policy"></a>

### 2.5 Bringing in the deployment policy file (`DA_TOOLS_POLICY`)

The deployment policy file's `allowed_domains` limits which domains a webhook URL may point at. It is the SSRF control, and it lives outside the tenant repository on purpose ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §5), so the CI that `da-tools init` generates can only get it from a CI variable. Once it is set, Stage 1's `validate-config` and Stage 2's `generate-routes --validate --strict` both pass `--policy`, and your CI judges webhook domains by the same rules tenant-api does. A webhook domain outside the list makes `generate-routes` exit 1 and the PR goes red.

⚠️ The CI side is **not** a security control: anyone with write access to the repository can edit the workflow anyway. What it buys is seeing tenant-api's answer early, on the PR.

**When it is not set**: both steps run as before without `--policy`, webhook domains are not checked, and a one-line note is printed (`::notice::` on GitHub, `NOTICE:` in the GitLab job log). Nothing fails because of it.

**GitHub Actions**: create a repository- or organization-level **variable** (Settings → Secrets and variables → Actions → Variables) named `DA_TOOLS_POLICY`, whose value is the policy file's **YAML content itself** (not a path), for example:

```yaml
allowed_domains:
  - hooks.example.com
  - "*.chat.example.com"
```

The workflow reads it through the step's `env:` (the value is never expanded into the `run:` script), writes it to `$RUNNER_TEMP/da-tools-policy.yaml` (mode 0644, because the container reads it as a non-root user) and mounts it read-only. A single variable is limited to 48 KB. ⚠️ We have not tested whether pull requests from forks receive `vars`; if they do not, they take the "not set" path: a note, no failure.

**GitLab CI**: under Settings → CI/CD → Variables, create `DA_TOOLS_POLICY` with **Type: File** and paste the policy YAML as its value. The runner writes the content to a temporary file and the variable holds that file's path, which the pipeline passes to `--policy` as is.

- ⛔ **Do not tick Protected**: protected variables are not passed to merge request pipelines from unprotected branches, so those pipelines would fall back to "not set" and only print the note.
- The policy is not a secret and does not need Masked.
- If the variable is non-empty but not a file, both the `validate-config` and `blast-radius` jobs fail and say why. The usual cause is Type set to Variable: the value is then the YAML content rather than a path. Recreate it as a File variable.

**The pre-commit hooks do not pass `--policy`**: a `language: docker_image` hook mounts only the repository and cannot reach a file outside it. The webhook-domain gate is CI.

⚠️ Content that is empty, is not a mapping (for example a path string pasted into the GitHub variable by mistake), or has no `allowed_domains` key makes `generate-routes` exit 2 and fails the job. `allowed_domains: []` means "no restriction", not "block everything". Entries are fnmatch patterns, so `*.chat.example.com` works.

**Minimum generator version (optional)**: a policy file may add `min_generator_version: "X.Y.Z"` (three numbers, quoted), the oldest da-tools generator that may judge under it ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §6, [#2901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2901)). When the da-tools that runs is older (or cannot read its own version), `generate-routes` exits 2 and says how to fix it: raise the da-tools image version to at least that one. A value that is not `X.Y.Z` makes the whole policy unusable (also exit 2). The key is read only from the deployment policy file passed as `--policy`; written in a policy file inside conf.d it has no effect — otherwise anyone who can write to the repo could make tenant-api's generator container refuse every write.

## 3. Deployment Modes

### 3.1 Kustomize (Recommended for Getting Started)

Best for: teams already managing K8s resources with Kustomize, or syncing the repository with Argo CD or Flux.

**Concept**: `conf.d/` is split into immutable ConfigMap shards named by a hash of their content ([ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)), and **the split is committed**: `kustomize/base/rendered/configmaps.yaml` holds the shards, `rendered/custom-alert-rules.yaml` the rules of the same conf.d's custom alerts, `rendered/values.yaml` the list of the shard names (`thresholdConfig.configMaps`). The base's resources are the first two files, so `kustomize build` needs no flag, and a GitOps controller syncs exactly what review saw.

**Re-split after every conf.d change, and commit the result with it:**

```bash
da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml
```

The namespace the shards carry (`namespace`), their name prefix (`name`) and whether the custom alerts' rules are written (`custom_alert_rules`) are set in `da-render.yaml` in the `init` output directory, beside `conf.d/` (the subdirectory itself when `-o` points into one inside a repository) ([#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)). The pre-commit hook, the CI comparison and the apply stage all read that file, and the generated workflow, pipeline and hook write none of these values. Where the split goes is **not a setting**: da-guard always writes it to `kustomize/base/rendered/` under the file's directory, a fixed convention (`--print out_dir` prints it), so the `rendered/` files that `kustomize/base/kustomization.yaml` lists cannot drift from it:

```yaml
namespace: monitoring
name: threshold-config
custom_alert_rules: configmap
```

`namespace` and `name` are required; `custom_alert_rules` is optional, `configmap` or `none` (absent means `none`); no other key is accepted; a missing, unknown or repeated key, or a value that is not a string, is refused by `confd-split` with exit 2, naming the file and the key. An `out_dir` key is refused the same way, the message saying the output directory is a fixed convention. `--render-config` cannot be combined with `--out-dir`, `--namespace`, `--name` or `--custom-alert-rules`.

- The split is deterministic: the same `conf.d/` always gives byte-identical files (a CRLF `conf.d/` splits as its LF copy does); changing one tenant usually replaces only the shard it is in.
- The pre-commit hook `da-render-shards` that `init` writes re-splits on every commit (one that only deletes a conf.d file too: pre-commit's `files:` filter does not see deletions); when the files change, the commit stops — `git add` them and commit again. The split is always written with LF: a clone with both `core.autocrlf=true` and `core.safecrlf=true` refuses to `git add` any LF file (`LF would be replaced by CRLF`) — the split and the other files `init` writes alike — so such a clone turns `core.safecrlf` off (to let only the split through, the `.gitattributes` in `init`'s output directory (beside `da-render.yaml`) gets `/kustomize/base/rendered/** -text` — the leading `/` is relative to the directory that `.gitattributes` is in; a directory pattern ending in `/` does not apply to the files in it).
- The CI validate stage splits once more and compares the result with the committed `rendered/`, failing on any difference (every file under it, one present on one side only included; the CR ending each line of the committed side is dropped first, so a CRLF checkout under `core.autocrlf=true` or `eol=crlf` is not a false difference — the split itself never holds a CR byte; a CR inside a line stays, since YAML reads it as a line break, and is a difference) (see §2.2). So `rendered/` is never edited by hand, and a conf.d change without its re-split does not merge. An EXIT trap removes the check's temporary directories; GitLab runs `before_script` and `script` in one shell, so an EXIT trap of your own set in `before_script` is replaced by it.
- **The namespace guarantee is at apply**: GitHub's apply job and GitLab's `apply-shards`, after `kustomize build`/`kubectl kustomize`, first run a server-side dry run of every built object (`kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml`) and apply for real only if it passes, again with `-n "$DA_RENDER_NAMESPACE"`. kubectl refuses an object whose own `metadata.namespace` differs from `-n` (`the namespace from the provided object ... does not match`), so the dry run fails and nothing is applied — which is what guarantees every shard lands in the namespace the chart mounts from. GitLab's `apply-shards` therefore `needs: render-config` (for the `-n` only).
- No write access to the repository is needed: the author re-splits on their own branch; CI only compares.
- To change the namespace or the name prefix, edit `da-render.yaml` alone, then re-split and commit (the hook does it). `kustomize/base/kustomization.yaml` and the overlays **carry no `namespace:`**: each shard's own `metadata.namespace` is `da-render.yaml`'s value, and kustomize's namespace transformer would overwrite it with a second copy.
- tenant-api re-splits when it writes `conf.d/` ([#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)): the generator container splits the tree it judged with the base commit's `da-render.yaml`, and tenant-api commits the split in the same commit as the conf.d change (direct and PR mode, single writes and batches alike), so its writes do not turn the comparison above red. The chart needs `confDir.configSubdir` set (e.g. `conf.d`), and the generator image needs the `render` capability (without it tenant-api is not ready; see [tenant-api hardening §3.9](../api/tenant-api-hardening.en.md)). A write whose tenant files do not change makes no commit and does not refresh the split.

**Apply in CI** (GitHub in one job; GitLab as `check-chart` → `apply-shards` → `apply`, with the namespace and output directory read from `da-render.yaml` by the `render-config` job and passed on as a dotenv report). The namespace travels as `DA_RENDER_NAMESPACE`, **not `MONITORING_NS`**: a GitLab dotenv variable ranks below project, group and pipeline variables, so a variable of that name you set yourself would silently win over the file. Earlier `init`s wrote `MONITORING_NS` into the generated file's `variables:`/`env:`, which a hand migration can leave behind. Whether it is such a leftover `env:`/`variables:` entry in the generated file or a GitLab project, group or pipeline variable you set, a `MONITORING_NS` that is set and differs from `da-render.yaml`'s namespace fails the job before it applies, naming it; remove that setting. GitHub's `vars.*` (repository and organization variables) never reach the shell environment, so they are outside this check:

```bash
# The namespace and the output directory come from da-render.yaml, not from the pipeline
DA_RENDER_NAMESPACE="$(da-tools guard confd-split --render-config da-render.yaml --print namespace)"
DA_RENDERED_DIR="$(da-tools guard confd-split --render-config da-render.yaml --print out_dir)"
# The pinned chart must know thresholdConfig.configMaps — see the ⛔ in §3.2
kustomize build kustomize/overlays/prod > /tmp/manifests.yaml
# Every object dry-run first; one whose namespace differs from -n fails here, and nothing is applied
kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml
kubectl apply --server-side --force-conflicts -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -f environments/prod/values.yaml \
  -f "$DA_RENDERED_DIR/values.yaml" \
  -n "$DA_RENDER_NAMESPACE" --wait --timeout 5m
```

`--print KEY` (`namespace`, `out_dir`, `name`, `custom_alert_rules`) works only with `--render-config`; it prints that one value on a line and writes nothing; `out_dir` is the fixed `kustomize/base/rendered` joined to the file's directory, resolved against the working directory. The GitHub apply job's `concurrency.group` cannot read a value at run time, so it is now the fixed `dynamic-alerting-apply`, with no namespace in it (one repository has one `da-render.yaml`, so one namespace).

⛔ **The shard names follow their content, so every conf.d change upgrades the chart** to mount the new shards. That is why the kustomize mode now writes `environments/prod/values.yaml` too, and its apply runs `helm upgrade`; the chart renders no ConfigMap of its own, and `thresholdConfig.tenants`, `defaults`, `existingConfigMap` and the other old keys are gone and refused by the schema (migrating old values: [moving from an older chart to shards](../integration/gitops-deployment.en.md#moving-from-an-older-chart-to-shards)). A GitOps controller does the same in two parts:

- **Argo CD**: one Application for `kustomize/overlays/prod` (the shards), and one for the chart whose `valueFiles` are `environments/prod/values.yaml` and `kustomize/base/rendered/values.yaml` (a multi-source Application, `ref: values`), with the destination namespace `da-render.yaml` names.
- **Flux**: a Kustomization for `kustomize/overlays/prod`, and a HelmRelease whose values carry the same two files.

The shards already carry what each controller needs, so the overlays add nothing: server-side apply (a shard can reach 512 KiB, past client-side apply's 256 KiB annotation), Argo CD `Prune=false` and Flux `prune: disabled` (a pod still running the previous release mounts the previous shards; Kubernetes garbage collection removes them once no ReplicaSet references them — see the end of §3.2), and Argo CD sync-wave `-1`. Ordering is not load-bearing: a pod waits for a ConfigMap it mounts until it exists, and the previous pods keep serving.

#### Custom-alert rules

The exporter only serves the thresholds of `_custom_alerts`; an alert fires once Prometheus has loaded its rules. With `custom_alert_rules: configmap` every re-split also compiles the rules from the same conf.d into the ConfigMap `prometheus-rules-custom-alerts` (key `custom-alerts.yml`; one name, updated in place, an empty rule file when there are no custom alerts), so thresholds and rules always change together. ([#5097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5097))

- **What you set up once**: mount this ConfigMap in your Prometheus and have `rule_files` read it. init cannot see your Prometheus and does not do it for you; while the rules are not loaded, the platform pack's `CustomAlertRulesNotLoaded` fires after 15 minutes.
- **Prometheus in another namespace or cluster**: drop `rendered/custom-alert-rules.yaml` from `kustomize/base/kustomization.yaml` and apply that file where Prometheus mounts it (its `metadata.namespace` is the shards' namespace; change it before you apply).
- **With Prometheus Operator**: the Operator reads `PrometheusRule`, not this ConfigMap. Give init `--custom-alert-rules none` (for kustomize and helm alike), and ship the rules with `da-tools compile-custom-alerts` and `da-tools operator-generate`.
- **Switching to `none` later**: change the key and drop the file from the base's `resources` in the same change; with the key alone, CI's comparison passes and `kustomize build` is what fails. An apply does not delete the old ConfigMap from the cluster: remove the mount from Prometheus first, then delete it (Argo CD or Flux with pruning deletes it by itself, so the mount has to go first).
- **When the rules cannot be compiled, the split writes nothing**: CI turns red, and tenant-api refuses every tenant's write (`unshippable`). There are two causes: rules over the 1 MiB one ConfigMap holds (about 360 shapes; a shape is a combination of recipe, metric, comparison, window and so on, and tenants that differ only in the threshold share one), or a tree on which the exporter's `/metrics` fails to collect. The second can happen with no file changed, for example when an override's `expires` passes. A single entry the exporter rejects only loses its own rule, with a warning.
- **Keep the versions the same**: da-guard writes the rule text, and a new version may change it. The hook, CI's `DA_TOOLS_IMAGE` and tenant-api's generator container must be the same version; after an upgrade re-split once and commit, or the comparison turns red.
- **A repository an earlier init wrote**: without the key no rules are written and nothing changes. To turn them on, first upgrade all three to a version that knows the key, then add that line, add `rendered/custom-alert-rules.yaml` to the base's `resources`, re-split, and `git add` the new file before you commit (pre-commit does not stop an untracked file).

### 3.2 Helm

Best for: teams already using the threshold-exporter Helm chart.

**Concept**: tenant config lives in `conf.d/` only. The apply stage splits `conf.d/` into content-hash-named, `immutable: true` ConfigMap shards ([ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md)), applies them, then runs `helm upgrade` with the list of shards; the chart mounts every listed shard and renders no ConfigMap of its own. `environments/prod/values.yaml` holds only your other chart settings (resources, replicas and so on) and is generated as an empty mapping:

```yaml
# environments/prod/values.yaml
{}
```

The generated apply does this, in order (shown with the default `CONFIG_DIR: conf.d` and `MONITORING_NS: monitoring`):

```bash
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config --namespace monitoring --custom-alert-rules configmap
# the pinned chart must mount thresholdConfig.configMaps; see the ⛔ below
kubectl apply --server-side --force-conflicts -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -f environments/prod/values.yaml \
  -f .build/threshold-config/values.yaml \
  -n monitoring --wait --timeout 5m
```

`custom-alert-rules.yaml` holds the Prometheus rules of `_custom_alerts`; how to mount it and its limits are in [Custom-alert rules, §3.1](#custom-alert-rules). Helm mode has no `da-render.yaml`: with Prometheus in another namespace, edit the pipeline step that applies this file; to ship no rules, use `init --deploy helm --custom-alert-rules none`.

The second `-f` is the `thresholdConfig.configMaps` the split wrote. The GitHub workflow does all of it in one apply job (the split step runs `DA_TOOLS_IMAGE` with `docker run`). The GitLab pipeline uses four jobs, because no one image carries da-tools, kubectl and helm: `split-config` (`DA_TOOLS_IMAGE`, no cluster access, runs on its own on the default branch) and `check-chart` (`DA_HELM_IMAGE`, only renders the chart, no cluster access; see the ⛔ below) → `apply-shards` (`DA_KUBECTL_IMAGE`, the one you start by hand, once both have passed) → `apply` (`DA_HELM_IMAGE`, runs once `apply-shards` has). The shards are `split-config`'s artifacts, with `expire_in` set to one week (when the project keeps artifacts from the most recent successful jobs, the latest pipeline on each ref is exempt). `apply-shards` started after they expired does not start: GitLab shows `could not retrieve the needed artifacts`. Run the pipeline again on the default branch and start it from the new one.

The PR (GitLab merge request) validation also runs the same `confd-split` once, into a temporary directory, applying nothing: a conf.d with a path that cannot be a ConfigMap key, or one file over 512 KiB, is refused before merge.

⛔ **The chart the pipeline pins must mount `thresholdConfig.configMaps`.** The published chart 2.9.0 has no values schema and does not know the key: it ignores the list without a word and renders its own ConfigMap from `thresholdConfig.tenants`, which is now empty — every tenant would lose its thresholds, with no error. So before any shard is written it renders the chart with `helm template` (in the apply job on GitHub, in `check-chart` on GitLab), and fails (exit 1, naming the chart version) when the chart does not mount a listed name. Until the next chart release, the pinned 2.9.0 is refused by that step. <!-- image-caveat: v2.9.0 -->

⚠️ When the da-guard in `DA_TOOLS_IMAGE` has no `confd-split` (the v2.9.0 image has none), both the PR-stage dry run and the apply's split fail and name the image. <!-- image-caveat: v2.9.0 -->

Replaced shards are removed by Kubernetes' garbage collector: the exporter chart (`shardOwner.enabled`, on by default) makes each shard owned by the ReplicaSets that mount it, and a shard goes when the last of them is removed by the Deployment's `revisionHistoryLimit`. How long they are kept (not the same as `helm rollback`'s release history), what to do with the shards when deleting or recreating the Deployment, which shards are never collected, and how to clean those up safely: [conf.d shard specification](../design/conf-d-configmap-shards.en.md) §7 and the consequences in [ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md).

**The chart version is pinned**: in the GitHub workflow and GitLab pipeline that `--deploy helm` generates, `helm upgrade --install` always carries `--version`, set to the threshold-exporter chart version that belongs to **the release that ran `init`** (the chart's own `exporter/v*` release line, whose source of truth is `version` in `helm/threshold-exporter/Chart.yaml` — a different number from the da-tools image tag). Without `--version`, helm pulls whatever chart is newest in the registry when the job runs, so your deployment changes version without any change on your side. To upgrade the chart, edit the `--version` on that one line of the generated files (the same path as moving `DA_TOOLS_IMAGE`). ⚠️ The v2.9.0 image's `init` still writes the helm command without `--version`; the pin starts with the next image. For a project generated with it, add `--version` to that line yourself. <!-- image-caveat: v2.9.0 -->

**Helm itself is pinned too**: the GitLab pipeline runs `DA_HELM_IMAGE` (the `alpine/helm` image, at the version `da-tools init` writes into the generated pipeline); the GitHub workflow's apply job installs the same version with `azure/setup-helm` before `helm upgrade`. The helm a runner ships follows the runner image: `ubuntu-latest` is being moved from Ubuntu 24.04 (Helm 3.22.1) to 26.04 (Helm 4.3.1) in stages — started 2026-10-19, scheduled by GitHub to finish 2026-11-19 — and on a runner that has moved, a workflow without that step crosses to Helm 4 with no change on your side. ⚠️ The v2.9.0 image's `init` writes a GitHub workflow without that step; for a project generated with it, add `- uses: azure/setup-helm@v5` with `with: {version: v3.22.1}` after `actions/checkout` in the apply job yourself. <!-- image-caveat: v2.9.0 -->

**The GitLab kubectl and helm images are pinned by digest**: `DA_KUBECTL_IMAGE` and `DA_HELM_IMAGE` are written as `<image>:<tag>@sha256:<digest>`, where the digest is the multi-arch index digest, so amd64 and arm64 runners pull the same image. The pull always goes by the digest and the tag is only a label: if upstream re-points the tag at different content, the pipeline keeps running the pinned image, so a production job never changes image without you noticing; the pull fails only if that digest is deleted from the registry. ⚠️ If you copy the images into your own registry (a mirror, or an air-gapped environment), `docker pull` / `docker tag` / `docker push` produces a **different** index digest, and the pinned ref does not resolve there. Do one of two things: copy by digest, `skopeo copy --all --preserve-digests docker://<image>@<digest> docker://<your registry>/<image>:<tag>` (`--all` keeps the multi-arch index; `--preserve-digests` fails outright when the digest cannot be kept instead of rewriting it), and change the variable's registry prefix to yours; or set the variable to the tag alone (`<your registry>/<image>:<tag>`), which gives up the protection above. ⚠️ The v2.9.0 image's `init` still writes tag-only refs; the digest starts with the next image. <!-- image-caveat: v2.9.0 -->

### 3.3 ArgoCD (your own Application, not a `--deploy` value)

Best for: teams with existing ArgoCD GitOps workflows.

⛔ **`da-tools init` has no `--deploy argocd`.** It used to, and it scaffolded no
ArgoCD Application while its apply stage ran
`argocd app sync dynamic-alerting` — so the delivered pipeline could not work as
generated, and the only way to make it work was for us to decide your ArgoCD
conventions (project, target namespace, `syncPolicy`, `targetRevision`). That is
not ours to decide, so the option was retired
([#1351](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1351)).

**How to do it**: generate the tree to be synced with `--deploy kustomize`, then
point **your own** Application at it. A starting reference follows; fill in
`repoURL` and your ArgoCD conventions. ⚠️ It syncs the shards only; the chart
is deployed by a second Application that carries `rendered/values.yaml` (see §3.1):

```yaml
# You own this file — da-tools init does not generate it
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dynamic-alerting
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/your-org/your-repo.git
    targetRevision: main
    # The overlay `--deploy kustomize` writes. ⚠️ The path printed here before
    # did not exist in a `--deploy argocd` tree (that mode wrote no kustomize
    # tree at all), so anyone copying it got a ComparisonError.
    path: kustomize/overlays/prod
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```

⚠️ With `syncPolicy.automated` above, **ArgoCD does the syncing** and no
`argocd app sync` step is needed in CI — which is also why retiring that mode
took no capability away.

### 3.4 GitOps Native Mode (git-sync sidecar)

⚠️ **Temporarily unsupported** ([#1349](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1349)). `da-tools init --config-source git` now exits 2 and writes no files.

Why it was withdrawn: the `kustomize/overlays/gitops/` it generated patched `Deployment/threshold-exporter`, but the threshold-exporter Deployment is deployed by the Helm chart and the generated kustomize tree contains only the ConfigMap. kustomize treats a patch whose target matches nothing as a no-op, so the old `kubectl apply -k kustomize/overlays/gitops/` step applied only the ConfigMap, with no git-sync container anywhere.

Until it is supported again, use the default `--config-source configmap` with the §3.1 or §3.2 deployment path.

## 4. Shift-Left: Pre-commit Hooks

`da-tools init` generates `.pre-commit-config.da.yaml` to push validation to developer machines.

**Merge into your `.pre-commit-config.yaml`:**

⛔ **"Merge" means copying the `- repo: local` item below INTO the `repos:` list of your existing `.pre-commit-config.yaml`.** The block below is a complete file — its first line is `repos:` — so **appending it whole leaves two top-level `repos:` keys, and YAML keeps only the last one, silently**: measured, `pre-commit validate-config` still exits 0 while every hook you had is gone. Take the block as a whole file only if you do not have a `.pre-commit-config.yaml` yet.

⚠️ The block below is what `init` writes with `--deploy kustomize` and the **default image** (the version tag of the da-tools release that ran `init`; for this page, `ghcr.io/vencil/da-tools:v2.9.0`). ⚠️ The v2.9.0 image's `init` actually writes `ghcr.io/vencil/da-tools:latest`; the version tag below starts with the next image. <!-- image-caveat: v2.9.0 --> If you passed `--da-tools-image`, the first token of every `entry` value is the image you named — **go by the `.pre-commit-config.da.yaml` in your own repo root**, not by the image printed below.

<!-- mirrors-artifact: .pre-commit-config.da.yaml deploy=kustomize -->
<!-- merge-mode: merge-items -->
<!-- ⛔ The line above is machine-read. tests/ops/test_generated_ci_artifacts.py
     takes the file `da-tools init` actually writes and compares it against the
     block below in full, reading BOTH sides from artifacts. Do not hand-edit
     here — change scripts/tools/ops/_init_precommit.py's _gen_precommit_snippet()
     and this block will be required to follow. -->

```yaml
repos:
  - repo: local
    hooks:
      - id: da-validate-config
        name: Validate Dynamic Alerting config
        entry: >-
          ghcr.io/vencil/da-tools:v2.9.0
          validate-config --config-dir "/src/conf.d"
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-generate-routes
        name: Check Alertmanager routes
        entry: >-
          ghcr.io/vencil/da-tools:v2.9.0
          generate-routes --config-dir "/src/conf.d" --validate --strict
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-render-shards
        name: Split conf.d into the committed ConfigMap shards
        entry: >-
          ghcr.io/vencil/da-tools:v2.9.0
          guard confd-split --config-dir "/src/conf.d"
          --render-config "/src/da-render.yaml"
        language: docker_image
        always_run: true
        pass_filenames: false
```

`da-render-shards` is written for `--deploy kustomize` only (§3.1): it re-splits `conf.d/` into `kustomize/base/rendered/` beside `da-render.yaml`, and when that changes anything it stops the commit and leaves the re-split files for you to `git add`. It runs on every commit (`always_run`), so a commit that only edits `da-render.yaml` re-splits too.

⚠️ **`language: docker_image` and the `/src`-relative paths go together — do not split them.** pre-commit splits `entry` with `shlex` and then execs it **without a shell**, so the `language: system` + `docker run -v ${PWD}/conf.d:...` form hands docker the literal string `${PWD}` and fails on every commit that touches `conf.d/`. `docker_image` makes pre-commit build the `docker run` itself and mount your work tree at `/src` (`-v <cwd>:/src:rw,Z --workdir /src`) — which is why `--config-dir` must be `/src`-relative. ⚠️ That path is **quoted**, and the quotes are not decoration: `shlex` splits an unquoted space into two arguments, so an install location with a space in it (`-o "alerting app/"`) would hand `--config-dir` nothing but `/src/alerting`.

Trade-off, stated: that mount is the **whole repo, read-write** — wider than the read-only `conf.d` mount the hand-written form asked for. It is pre-commit's own mechanism, and a hook that cannot run protects nothing.

Every commit touching `conf.d/` files runs local validation (`da-validate-config`) plus a read-only routing validation (`da-generate-routes`, `--validate --strict`).

## 5. End-to-End Workflow Example

Complete GitOps flow for a tenant threshold change:

```bash
# 1. Edit tenant config
vi conf.d/prod-mariadb.yaml
# Change mysql_connection_usage_percent from 80 to 70

# 2. Local validation
da-tools validate-config --config-dir conf.d/

# 3. Commit (pre-commit hook auto-validates)
git add conf.d/prod-mariadb.yaml
git commit -m "feat(db-a): lower connection threshold to 70"

# 4. Push + open PR
git push origin feature/lower-connections
# → CI Stage 1 (Validate) runs automatically
# → CI Stage 2 (Generate) computes blast radius, posts PR comment

# 5. Reviewer checks blast radius → Approve → Merge

# 6. Manually trigger Apply (or ArgoCD auto-syncs)
# → ConfigMap updated → threshold-exporter hot-reloads → Prometheus uses new thresholds
```

> ⚠️ **The validate step above will not tell you what you failed to set.** The platform declares a group of keys it recognises but asserts no value for (the keys with no platform value; the `platform_defaults` row of `validate-config` lists each with how many tenants set it, but that row is always PASS): leave one unset and its alert never fires, while validation and CI stay green with **no error message of any kind** — that is the design, not a missing default (these thresholds can only be calibrated against your own baseline). For a notice at run time, subscribe to `_state_unset_thresholds` (off by default; see [for-tenants](../getting-started/for-tenants.en.md)). To see what a tenant is currently missing:
>
> ```bash
> da-tools diagnose <tenant> --config-dir conf.d/ --show-inheritance
> ```
>
> The `declared` section is the list of protections that tenant is going without. ⚠️ **The image you have (v2.9.0) does not print that section** — measured, its output holds only `chain` / `resolved` / `profile_name`, and it exits 0 without saying anything is missing. It arrives with the next image. Full three-group breakdown in the [Tenant Quick Start Guide](../getting-started/for-tenants.en.md). <!-- image-caveat: v2.9.0 -->

## 6. Multi-Team Sharded Mode

In large organizations, different teams may maintain their own `conf.d/` directories. Merging multiple sources is done with `assemble_config_dir.py`.

⛔ **This section is currently reachable only by maintainers of this project.**
Unlike every other command on this page, `assemble_config_dir.py` has **no
`da-tools` subcommand** and is not packaged into the `ghcr.io/vencil/da-tools`
image — the line below needs a source checkout of this repository, which the
[prerequisites](#prerequisites) do not ask you for. If you need this capability,
please open an issue. Until then the workable substitute is to copy each team's
`conf.d/` into one directory in your own CI and run `da-tools validate-config`
over it. ⚠️ **What you lose is not the whole-tree risk below**: a cross-file
duplicate tenant is still reported (measured: rc 1, `tenant_uniqueness` FAIL).
What you lose is same-FILENAME-across-sources detection — and the copy step
itself silently overwrites one of them, so two teams each shipping a
`db-a.yaml` leave one file behind and `validate-config` exits 0.

From a source checkout of this project, the command is:

```bash
# Merge multi-team conf.d/ into unified output
# (there is no --validate, and none is needed: a file da-guard validation
# names is refused before assembly, exit 2 — #3206)
python3 scripts/tools/ops/assemble_config_dir.py \
  --sources team-dba/conf.d,team-app/conf.d,team-infra/conf.d \
  --output build/merged-config-dir
```

⚠️ **It needs da-guard** ([#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)): the tenant-uniqueness check reads conf.d through `validate-config`, and the sources and the output directory are read through `da-guard parse-tree` too (the exporter's own reading; a path da-guard validation names refuses the run before assembly, #3206). Run `make da-guard-build` and set `DA_GUARD_BINARY=$PWD/.build/da-guard` first (or use `make sharded-assemble`, which builds it); without one the exit code is 2.

With CI pipeline integration, each team only modifies their own conf.d/. The merge stage auto-detects conflicts (same tenant in multiple sources).
⛔ **Detecting one means refusing to assemble**: when two files declare the same tenant id the exporter rejects the **entire** config-dir, so this step exits non-zero and **writes none of this round's output** — deciding which file owns that tenant is yours to make ([#1794](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1794)).

**A source may be hierarchical**: each source's subdirectory files land at the same relative paths in the output, and the root and subdirectory `_defaults.yaml` inherit as they did in the source ([#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)). A root platform file (`_defaults`, `_profiles`) two sources hold: the first source wins (as before); any other path two sources hold with different content (a subdirectory `_defaults.yaml` included) is a conflict, exit 1. The output is a directory; to deploy it as a ConfigMap, run `make configmap-assemble` on it — subdirectory files ship under path-encoded keys, which the exporter decodes (chart value `thresholdConfig.pathEncoded`, on by default) (see [GitOps deployment §3](../integration/gitops-deployment.en.md#3-configmap-assembly)). Do not split one conf.d's subdirectories into several sources: that drops the root `_defaults.yaml`, and a subdirectory `_defaults.yaml` becomes the defaults of every tenant beside it.

⚠️ **This tool does not clear `--output`.** It only copies in, so a CI loop
writing the same directory every round keeps the previous round's carriers —
**and the exporter reads those too**. Two consequences: a shard retired at
source does not disappear from the artifact (the tool lists such leftovers —
in a subdirectory of `--output` too, since the output is a tree and
`configmap-assemble` ships it whole — and counts them in the duplicate-tenant
question, but still assembles and exits 0);
and on a round that refuses, the previous round's complete, appliable artifact
is still sitting there. Clear the output directory each round, or treat it as
append-only.

## 7. Troubleshooting

| Issue | Diagnosis | Solution |
|-------|-----------|----------|
| `da-tools: command not found` (rc 127) | `da-tools` is not an installable executable, only an entry point inside the image | Add the `docker run` prefix or define an alias — see [Docker Usage Pattern](#docker-usage-pattern) on this page; to obtain the image see the [Migration Toolkit installation guide](../migration-toolkit-installation.en.md) |
| CI validate fails | `da-tools validate-config --config-dir conf.d/` | Every non-PASS check prints `-> Suggested action:` and `-> See:`; add `--json` for the machine-readable form of the same thing. ⚠️ **The image you have (v2.9.0)** raises a Python traceback instead of a report (in both modes, with zero bytes on stdout) whenever `conf.d/` holds **any file it cannot get through**. ⛔ **Do not try to read the filename off the traceback**: only the YAML-syntax one ends with a file and line. The others (saved as something other than UTF-8, a top level that is not a mapping, a `tenants:` block whose entries are all commented out, …) end with a codec, a byte offset, or **a path inside our image** — this list is deliberately not exhaustive, because there has been an Nth kind every time. Bisect instead: split `conf.d/` in half, run each half, repeat down to one file. [#1448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1448) fixes this: **from the next image onward** the report is printed as usual and the `yaml_syntax` row names the files it could not read <!-- image-caveat: v2.9.0 --> |
| The report says "Remove unknown keys" for keys I am still using | the `routes` row of `da-tools validate-config --config-dir conf.d/` (the `schema` row on the v2.9.0 image) | ⛔ **Do not delete them.** If your `_defaults.yaml` has **no `defaults:` block**, has `defaults: {}`, **or the tree has no `_defaults.yaml` at all** (that last shape is the common one in practice), and no key is declared under `optional_overrides:` either, then the platform declares no keys at all and **every** tenant override is reported as an `unknown key` — the gap is on the platform side, not a typo in your tenant files. ⚠️ The three shapes above do **not** include a bare `defaults:` key (null value): on the image you have that raises `AttributeError`, rc=1, zero bytes on stdout — it takes the row above and prints no advice at all. (Nor is it the only shape that misses this row: a `_defaults.yaml` saved as non-UTF-8, or with a non-mapping top level, also ends up there.) It is **the three shapes above** that reach this row, and **the advice the image you have (v2.9.0) prints for those three is wrong** (following it deletes thresholds that are in force, and the run exits 0 while doing so). The fix is to add a `defaults:` block — **create `_defaults.yaml` if the tree has none**; "restore" only applies to the case where one was emptied. From the next image onward this row advises instead: fix a misspelt key, declare at the root a key the platform should serve, and remove a key only when it is neither ([#1448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1448)) <!-- image-caveat: v2.9.0 --> |
| Everything PASSes but your change had no effect | `da-tools validate-config --config-dir conf.d/` (run it yourself — do not rely on the green tick at commit time) | Most problems produce only a **WARN**, which does not affect the exit code and is not shown during `git commit` (pre-commit prints a hook's output only when that hook fails). Walk the "Does a violation block?" column in §2.2 |
| ConfigMap updated but exporter unresponsive | Check `reloadInterval` setting, exporter logs | `kubectl logs -l app=threshold-exporter -n monitoring` |
| Alertmanager routes not effective | `da-tools explain-route --tenant <name> --config-dir conf.d/` | Check four-layer merge order |
| CI validate fails: `kustomize/base/rendered is not the split of conf.d` | conf.d changed without a re-split, or `rendered/` was edited by hand; the diff above it is the committed copy (`-`) against the re-split (`+`) | Re-split as the message says and commit: `da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml` (with the pre-commit hook `da-render-shards` installed this does not recur) |
| Config is green but an alert never fires | `da-tools diagnose <tenant> --config-dir conf.d/ --show-inheritance` | If the key appears in the `declared` section the platform recognises it but asserts no value (⚠️ the v2.9.0 image does not print that section — see §5) — **unset means silent, with no error message**. Supply a value calibrated against your own baseline <!-- image-caveat: v2.9.0 --> |

## Related Documents

- [Architecture & Design](../architecture-and-design.md) — Core concepts deep dive
- [CLI Reference](../cli-reference.md) — All da-tools commands
- [BYO Prometheus Integration](../integration/byo-prometheus-integration.md) — Bring your existing Prometheus
- [BYO Alertmanager Integration](../integration/byo-alertmanager-integration.md) — Bring your existing Alertmanager
- [Tenant Lifecycle](tenant-lifecycle.en.md) — Full onboarding to offboarding flow

---

**Document version:** v2.9.0
**Maintainer:** Platform Engineering Team
