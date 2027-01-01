---
title: "ADR-505: Releases are published from main behind one approval"
tags: [adr, release, security]
audience: [platform-engineers]
lang: en
---

# ADR-505: Releases are published from main behind one approval

> **Language / 語言：** [中文](./505-releases-are-published-from-main-behind-one-approval.md) | **English (Current)**

## Status

**Accepted** (2026-12-27)

## Decision in brief

**There is one way to release: start `release.yaml` by hand on main. It checks main, computes the version, builds, scans and really installs the result, and when all of that has passed it stops and waits for the owner's one approval before it writes anything official. What is published is fixed for its users: the charts carry the images' digests, and every digest is listed in one signed file.**

## Terms

| Term | Meaning |
|---|---|
| Digest | The hash of an image's content; other content has another digest. A tag is only a name that can be pointed elsewhere |
| Candidate tag | The only tag written to the registry before the approval, of the form `candidate-<run>-<attempt>` |
| Rehearsal | The same flow, ending at "it installs" and publishing nothing; it runs by itself every week |
| Keyless signature | Signing with the short-lived identity GitHub gives this workflow run, so there is no long-lived key to keep; a verifier compares which workflow of which repo, on which branch |

## Background

A release produces a set of images and charts, and a set of downloads (the scope is in [ADR-504](504-releases-share-one-date-version-that-is-stamped-at-build-time.en.md)). When a person starts it by pushing git tags, with one flow per kind of thing:

- The order, and which flows to run this time, have to be remembered.
- Half of the quality checks run on somebody's computer, and nothing makes sure they ran.
- Each flow publishes before the next one starts, so when one fails, versions that do not fit each other are left outside.
- The publishing steps run only on the day of a release, so that is the day a broken one is found.
- Any person or token that can push a tag can publish, and nobody looks a second time.

## Decision

### The flow

| Stage | What it does | What it writes |
|---|---|---|
| `plan` | Checks that this is main, that every required check is green, that the approval setting is still there and that no doc carries an outdated "the image does not do this yet" note; computes the version and puts the release notes together | Nothing |
| `build` | Stamps the version, builds the 5 images, scans every platform for vulnerabilities | Candidate tags |
| `charts` | Writes the digests that passed the scan into every chart and packages them; checks that every image a default install uses can be pulled without a login | Nothing |
| `assets` | Command-line tools, software bills of materials, the image file for offline sites | Nothing |
| `install` | Installs the chart files to be published on a new kind cluster and waits until every Pod is ready | Nothing |
| `publish` | **Waits for the owner's approval**; signs, writes the official tags, publishes the charts and the GitHub Release | Everything official |

Only `publish` has the permission to publish and to sign. It makes the GitHub Release public last, and GitHub creates the git tag at that moment, so a visible tag means the whole set is there.

After a failure half way, `publish` can be re-run in the same run and recognizes what is already written. A code change needs a new run; the old number is void and is not used again.

### What was scanned is what gets installed

The only way for an image to reach `publish` is the digest the scan step writes down once every platform has passed; the digest the build step reports is not taken.

A published chart keeps these digests in the annotations of `Chart.yaml`. When the user has set no digest, the image location is the official one and the tag is that version's default, the Pod pulls by digest, so a tag changed later does not affect it. With another tag or the user's own mirror it does not apply, because the digest there may differ.

### Release notes

The notes are put together from the fragment files (`changelog.d/`) that every change adds. The changes of a release are the fragments the previous release's commit does not have. After a release, one command deletes the fragments it took: their full text is attached to that release, and keeping them only invites edits to text that will not be published again. A change that makes users act when they upgrade is marked `breaking: true` by its author and comes first in the notes. Every change in full is in the attached `CHANGES.md`, signed with the other files.

A release whose direction is worth telling gets a section in `CHANGELOG.md`: what matters in this release, and what to do before upgrading. It is reviewed in an ordinary PR before the release, and its text opens the release notes as it is, so it is written once. The notes then add only the number of changes of each kind, and the headlines of the breaking changes move to the start of `CHANGES.md`, so a change the section leaves out can still be found. The heading of a section is its version; when it names a version that is not released yet and is not the one being released, the flow stops, so the text is not left behind. A small release of mostly fixes needs no section.

Either way, what the approver sees before approving is the text that will be published.

### Verification

Every image, every chart and the checksum list of the downloads carry a keyless signature, always by this identity:

```text
https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main
```

The identity holds no version, so a signature alone cannot tell "this is 2027.1.1" from "2027.1.0 under another name". Each release therefore comes with a `release.json` that lists the version and every digest and is covered by the same signature. `verify_release.sh` compares its version.

### Example

In the checkout a release builds from, `release_publish.py pin-charts` adds this to a stamped chart:

```yaml
annotations:
  release.dynamic-alerting.io/threshold-exporter: sha256:<64 hexadecimal characters>
```

The Pod that chart renders:

| Install parameters | Image |
|---|---|
| (defaults) | `ghcr.io/vencil/threshold-exporter:v<the chart's version>@sha256:…` |
| `--set image.tag=<another tag>` | `ghcr.io/vencil/threshold-exporter:<another tag>` |
| `--set image.repository=registry.example.com/te` | `registry.example.com/te:v<the chart's version>` |

## Consequences and known limitations

- **The approval stops a mistaken release, not a malicious writer.** GitHub's package permission does not distinguish tags, so whoever can push a branch can write a workflow that overwrites a tag in the registry. Such content has no signature by `release.yaml` on main, and no digest in a chart points at it; but somebody who uses only the tag and verifies nothing is not protected.
- **The approval and "a published release cannot be changed" are repo settings, not code.** `plan` checks the approval setting every time and stops without it; a GitHub Release that is not immutable only gets a warning.
- **Unchanged components have to pass too.** A fixable high-severity vulnerability in any one image holds back the whole release.
- **"Breaking" is the author's judgement.** A fragment that mentions breaking or removes something without setting `breaking` is refused; one that says nothing about it is not caught.
- **No check notices an important change missing from the `CHANGELOG.md` section.** The program only guarantees that the number and the headlines of the breaking changes are listed; whether the section is right is up to its reviewer.
- **Numbers can have gaps.** A number voided half way is skipped.
- **The first release of an image stops at `charts`.** GitHub makes a new package private, and it has to be made public by hand first.
- **If main's workflow files change while a run waits for approval, a new run is needed.** GitHub does not let the flow's token create a Release for such a commit; `publish` checks this before it writes anything, so it does not stop half way.
- **There is no flow for patching an old version.** Releases come from main only; fixing a released problem means releasing again.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Starting by pushing a tag | A person has to choose the version and type it right; the tag exists before the checks, so a failure leaves a tag that points at nothing |
| Publishing when a "release PR" is merged | Building, scanning and installing start only after the merge, so there is no result to look at when approving |
| Publishing on every merge | Users cannot tell which version is worth an upgrade, and somebody has to decide when a security advisory becomes public |
| One flow per kind of thing, each publishing by itself | See the background: a failure leaves versions outside that do not fit each other |
| A long-lived signing key | It has to be kept, rotated and handled when it leaks; a short-lived identity leaves nothing to leak |
| A person condensing the changes into notes for every release | With few changes the fragments are readable as they are, and a rewrite only adds a chance to leave something out |
| Listing digests only in the release notes, with charts still using tags | Whoever installs with the defaults gets no protection |

## Related

- Flow: `.github/workflows/release.yaml`; the publisher is `scripts/tools/dx/release_publish.py`, the checks and the version `scripts/tools/dx/release_plan.py`, the notes `scripts/tools/dx/release_notes.py`
- Tests: `tests/ops/test_release_workflow.py` (who can publish, whether a gate can be bypassed), `tests/dx/test_release_publish.py` (re-running after an interruption), `tests/helm/test_release_digest_pin.py` (the table above)
- [ADR-504](504-releases-share-one-date-version-that-is-stamped-at-build-time.en.md): the version and what is released together
- [ADR-400](400-oci-registry-over-chartmuseum.en.md): where images and charts are published
