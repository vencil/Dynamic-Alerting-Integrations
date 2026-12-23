---
title: "ADR-400: OCI Registry over ChartMuseum"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: en
---
# ADR-400: OCI Registry over ChartMuseum

> **Language / 語言：** **English (Current)** | [中文](./400-oci-registry-over-chartmuseum.md)

**Decision in brief**: Helm charts and container images live in the same container registry (ghcr.io); charts are published as OCI artifacts, and no separate ChartMuseum is run.

## Status

**Accepted** (2026-03-13)

## Terms

- **OCI artifact**: a file in the Open Container Initiative format that can be stored in a container registry. Container images are one kind; Helm charts can be stored in this format too.
- **ChartMuseum**: a standalone service dedicated to hosting Helm charts; clients connect to it with `helm repo add`.
- **ghcr.io**: the container registry provided by GitHub (GitHub Container Registry).

## Background

The platform publishes two kinds of artifacts:

1. **Helm charts**: deployment configuration for threshold-exporter, da-portal and tenant-api.
2. **Container images**: threshold-exporter, da-tools, recipe-preview, da-portal and tenant-api.

A common setup keeps images in a container registry (such as ghcr.io) and charts in a separate chart repository such as ChartMuseum, which means two pieces of infrastructure to operate.

## Decision

**Use a single OCI container registry (ghcr.io) for both Helm charts and container images, with no dependency on ChartMuseum.**

Helm supports OCI natively from 3.8: charts can be pushed straight into a container registry and versioned and access-controlled as OCI artifacts.

### Example

The publishing side is `release.yaml`. Pushing an `exporter/v<version>` tag makes it take the tag minus its prefix as the version, package the chart, push the image first (tagged `v<version>`), and then push the chart under `charts/` in the same registry (version `<version>`, without the `v`). Before pushing the chart it checks the registry: `helm push` runs only when that version is absent; if it is already there with the same contents nothing is pushed, and if the contents differ the step fails, so a published version is never overwritten. The da-portal and tenant-api charts go through the same steps.

```yaml {.quote src=".github/workflows/release.yaml"}
env:
  REGISTRY: ghcr.io
  IMAGE_OWNER: vencil
# ...
      - name: Extract version from tag
        id: version
        run: echo "VERSION=${GITHUB_REF_NAME#exporter/v}" >> "$GITHUB_OUTPUT"
# ...
      - name: Package Helm chart
        run: |
          mkdir -p .build
          helm package helm/threshold-exporter -d .build/
# ...
      - name: Publish image (#3848)
        id: image_publish
        env:
          IMG: ${{ env.REGISTRY }}/${{ env.IMAGE_OWNER }}/threshold-exporter
# ...
      - name: Publish Helm chart (#3848)
        env:
          VERSION: ${{ steps.version.outputs.VERSION }}
          CHARTS: oci://${{ env.REGISTRY }}/${{ env.IMAGE_OWNER }}/charts
# ...
```

Images and charts sit side by side in the same registry:

| Artifact | Location |
|:--|:--|
| Container image | `ghcr.io/vencil/threshold-exporter:v<version>` |
| Helm chart | `oci://ghcr.io/vencil/charts/threshold-exporter`, version `<version>` |

On the installing side there is no `helm repo add`; the OCI address is given directly (the second values file is the list of config shards `make configmap-assemble` generates, without which the chart refuses to render; the steps, and what goes in `values-override.yaml`, are in the deployment section of the threshold-exporter README):

```bash
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version <version> \
  -n monitoring -f values-override.yaml -f .build/threshold-config/values.yaml
```

In the registry, this chart's manifest has a config media type of `application/vnd.cncf.helm.config.v1+json` and a content layer of `application/vnd.cncf.helm.chart.content.v1.tar+gzip`, i.e. it is stored as an OCI artifact identified as a Helm chart.

## Consequences and Known Limitations

**What we gain**

- One registry to operate: no separate ChartMuseum instance, backups or high-availability setup to look after, and none of that service's infrastructure cost.
- Chart contents don't change for this; only how charts are published and installed does.

**What we take on**

- Installers need Helm 3.8 or later. Organisations still on older Helm have to plan an upgrade.
- Some Helm plugins (for example helm-diff) need their compatibility with OCI charts confirmed separately.

## Alternatives Considered

### Keep ChartMuseum alongside ghcr.io (rejected)

Works with every older Helm version, but means maintaining two pieces of infrastructure and doubles the operational complexity.

### Use Artifactory or Nexus (rejected)

Rich enterprise features, but it has to be self-hosted or paid for, overlaps with ghcr.io, and is one more tool for the team to learn.

## Related

- [Helm documentation: Registries (OCI support)](https://helm.sh/docs/topics/registries/)
- [threshold-exporter README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md) (in Chinese; see the deployment section) — full commands for installing from the OCI chart
