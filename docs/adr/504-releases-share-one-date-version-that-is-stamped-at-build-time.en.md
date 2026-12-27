---
title: "ADR-504: Releases share one date version that is stamped at build time"
tags: [adr, release, versioning]
audience: [platform-engineers]
version: v2.9.0
lang: en
---

# ADR-504: Releases share one date version that is stamped at build time

> **Language / 語言：** [中文](./504-releases-share-one-date-version-that-is-stamped-at-build-time.md) | **English (Current)**

## Status

**Accepted** (2026-12-27)

## Decision in brief

**The 5 images and 3 Helm charts of a release share one date version, `YYYY.M.N`, and are built from one commit. The source names no version: it holds `0.0.0-dev` everywhere, and a release runs `stamp_release.py` to replace it with the real version before anything is built.**

## Terms

| Term | Meaning |
|---|---|
| Placeholder | `0.0.0-dev`, written everywhere in the source that a release version has to go |
| Stamping | Replacing the placeholder with the real version in the checkout a release builds from; the result is not committed |
| Chart installed from git | A chart that is not published to a registry and is installed from a checkout, such as `helm/vector` or `helm/federation-reconciler` |

## Background

When each component has its own version, a user has to know which chart goes with which image, tools and UI, and nothing guarantees that such a table is right.

Writing the real version into the source has a second problem. The same number sits in charts, program constants, install commands and UI data, and every release has to change all of them; one missed place tells users to install a version that does not exist. The program that changes them needs a matching rule per place, and a new place needs somebody to remember a new rule. Between releases it is worse: the source has moved on while the version in it still names the previous release.

## Decision

### The version

The format is `YYYY.M.N`: year, month (no leading zero), and which release of that month it is (from 0). The first release of January 2027 is `2027.1.0`; the second is `2027.1.1`. This is a valid semantic version (SemVer), which Helm requires of a chart; a zero-padded month (`2027.01.0`) is not, hence no padding.

The version says only which release came first. It says nothing about compatibility: breaking changes are in the release notes.

### What is released together

| Kind | Contents |
|---|---|
| Images | `threshold-exporter`, `da-tools`, `da-portal`, `tenant-api`, `recipe-preview` |
| Charts | `threshold-exporter`, `da-portal`, `tenant-api` |

All eight are released every time, changed or not. Charts installed from git are not part of this: nothing publishes them, so they keep their own versions and may refer only to images already released.

The three released charts are supported only when installed from the registry. The chart in the source points at the image `v0.0.0-dev`, which does not exist; local development overrides it with an image built locally.

### Stamping

`stamp_release.py` keeps no list of files: a file tracked by git needs stamping exactly when it holds the placeholder. It matches the whole version, so `10.0.0-dev` and `0.0.0-dev.1` are left alone. Tests, ADRs, internal docs and the changelog talk about the placeholder itself, so those directories are skipped.

The docs site is deployed from main, and its readers need commands they can copy, so the deployment first stamps the version of the latest release with `--last-release`.

### Example

`helm/tenant-api/Chart.yaml` in the source:

```yaml {.quote src="helm/tenant-api/Chart.yaml"}
version: 0.0.0-dev
appVersion: "0.0.0-dev"
```

Stamping and packaging (last line of each output):

```console
$ python3 scripts/tools/dx/stamp_release.py 2027.1.0
stamped 2027.1.0: … place(s) in … file(s)
$ helm package helm/tenant-api
Successfully packaged chart and saved it to: …/tenant-api-2027.1.0.tgz
```

Stamping the same checkout again is refused, so that two versions cannot mix:

```console
$ python3 scripts/tools/dx/stamp_release.py 2027.1.1; echo "rc=$?"
ERROR: no file holds 0.0.0-dev: this tree was stamped already; check out the commit again
rc=1
```

## Consequences and known limitations

- **There is no way back to a smaller major version.** After `2027.x`, `3.0.0` is a downgrade to Helm and to every tool that compares versions.
- **Unchanged components get new versions too.** The release notes say which component really changed; in return there is one version to remember.
- **Docs read on GitHub from main show `0.0.0-dev` in install commands.** To copy commands, use the docs site or the release notes of a tag.
- **Running `da-tools init` from source generates a project that cannot be installed**, because the chart and image versions it writes do not exist. It prints a warning and does not refuse, so that development and tests can still use it.
- **Every release step that produces something has to stamp first.** Without it the files are named `0.0.0-dev`, and the publishing step fails because this version's files are not there; nothing is published.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Staying with semantic versions (`3.0.0`) | Somebody has to judge which digit moves each time; eight artifacts have different users, and one number cannot state compatibility for each of them |
| A version per component | The matching problem from the background: combinations grow with the components, and nobody tests each one |
| A PR before each release that writes the real version into the source | Between that merge and the next release the source holds an old version; and each release needs one more manual merge |
| A list of files to stamp, with a rule per file | A new place needs a new rule; forgetting it raises no error and ships an old version |
| Passing it at build time, such as `helm package --version` | Covers only the chart's own two fields; install commands, program constants and UI data still need something else |

## Related

- Program: `scripts/tools/dx/stamp_release.py`; the placeholder is `DEV_VERSION` in `scripts/tools/_lib_compat.py`
- Tests: `tests/dx/test_stamp_release.py` (names the files that must be stamped)
- Docs site deployment: `.github/workflows/mkdocs-deploy.yaml`
- [ADR-400](400-oci-registry-over-chartmuseum.en.md): where images and charts are published
- [ADR-505](505-releases-are-published-from-main-behind-one-approval.en.md): the release flow, its approval and signatures
